// Acquisition only: retain independent PCM tracks on ScreenCaptureKit's clock.
// Mixing, pause/resume, normalization and final export belong to shared Python.
import Foundation
import AVFoundation
import ScreenCaptureKit
import CoreMedia
import CoreGraphics
import ImageIO

struct CaptureError: Error, CustomStringConvertible {
    let description: String
    init(_ description: String) { self.description = description }
}

func activeDisplays() throws -> [CGDirectDisplayID] {
    var count: UInt32 = 0
    guard CGGetActiveDisplayList(0, nil, &count) == .success else {
        throw CaptureError("无法读取显示器。")
    }
    var ids = [CGDirectDisplayID](repeating: 0, count: Int(count))
    guard CGGetActiveDisplayList(count, &ids, &count) == .success else {
        throw CaptureError("无法读取显示器。")
    }
    return ids.prefix(Int(count)).sorted {
        if $0 == $1 { return false }
        if $0 == CGMainDisplayID() { return true }
        if $1 == CGMainDisplayID() { return false }
        return $0 < $1
    }
}

func microphones() -> [AVCaptureDevice] {
    let types: [AVCaptureDevice.DeviceType]
    if #available(macOS 14.0, *) { types = [.microphone, .external] }
    else { types = [.builtInMicrophone, .externalUnknown] }
    return AVCaptureDevice.DiscoverySession(deviceTypes: types, mediaType: .audio,
                                           position: .unspecified).devices
}

final class StopFlag: @unchecked Sendable {
    private let lock = NSLock()
    private var stopped = false
    func stop() { lock.lock(); stopped = true; lock.unlock() }
    func isStopped() -> Bool { lock.lock(); defer { lock.unlock() }; return stopped }
}

@available(macOS 13.0, *)
final class Recorder: NSObject, SCStreamOutput, SCStreamDelegate {
    let queue = DispatchQueue(label: "officertools.capture.samples")
    let writer: AVAssetWriter
    let video: AVAssetWriterInput?
    let audio: AVAssetWriterInput?
    let microphone: AVAssetWriterInput?
    private var origin: CMTime?
    private var failure: Error?
    private var counts = [Int: Int]()
    private var lastVideo: CMSampleBuffer?
    private var microphoneArrival: TimeInterval?
    private var microphoneFirstPTS: Double?
    private var microphoneLastPTS: Double?
    private var microphoneSampleCount = 0

    init(url: URL, width: Int, height: Int, system: Bool, mic: Bool, audioOnly: Bool) throws {
        writer = try AVAssetWriter(outputURL: url, fileType: .mov)
        video = audioOnly ? nil : AVAssetWriterInput(mediaType: .video, outputSettings: [
            AVVideoCodecKey: AVVideoCodecType.h264,
            AVVideoWidthKey: width, AVVideoHeightKey: height,
            AVVideoCompressionPropertiesKey: [AVVideoAllowFrameReorderingKey: false],
            AVVideoColorPropertiesKey: [
                AVVideoColorPrimariesKey: AVVideoColorPrimaries_ITU_R_709_2,
                AVVideoTransferFunctionKey: AVVideoTransferFunction_ITU_R_709_2,
                AVVideoYCbCrMatrixKey: AVVideoYCbCrMatrix_ITU_R_709_2,
            ],
        ])
        let settings: [String: Any] = [
            AVFormatIDKey: kAudioFormatLinearPCM, AVSampleRateKey: 48000,
            AVNumberOfChannelsKey: 2, AVLinearPCMBitDepthKey: 16,
            AVLinearPCMIsFloatKey: false, AVLinearPCMIsBigEndianKey: false,
            AVLinearPCMIsNonInterleaved: false,
        ]
        audio = system ? AVAssetWriterInput(mediaType: .audio, outputSettings: settings) : nil
        microphone = mic ? AVAssetWriterInput(mediaType: .audio, outputSettings: settings) : nil
        super.init()
        for input in [video, audio, microphone].compactMap({ $0 }) {
            input.expectsMediaDataInRealTime = true
            guard writer.canAdd(input) else { throw CaptureError("无法创建独立录制音轨。") }
            writer.add(input)
        }
        guard writer.startWriting() else {
            throw writer.error ?? CaptureError("无法打开录制输出文件。")
        }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        queue.async { self.failure = error }
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sample: CMSampleBuffer,
                of type: SCStreamOutputType) {
        guard CMSampleBufferIsValid(sample), CMSampleBufferDataIsReady(sample),
              failure == nil else { return }
        let input: AVAssetWriterInput?
        switch type {
        case .screen:
            if let list = CMSampleBufferGetSampleAttachmentsArray(sample, createIfNecessary: false)
                    as? [[SCStreamFrameInfo: Any]],
               let status = list.first?[.status] as? Int,
               status != SCFrameStatus.complete.rawValue { return }
            input = video
        case .audio: input = audio
        default: input = microphone
        }
        guard let input else { return }
        let pts = CMSampleBufferGetPresentationTimeStamp(sample)
        if origin == nil {
            origin = pts
            writer.startSession(atSourceTime: pts)
        }
        guard let origin, pts >= origin else { return }
        // Never silently omit samples when the encoder falls behind.
        guard input.isReadyForMoreMediaData else {
            failure = CaptureError("编码器来不及保存采样，录制已停止；已录片段会保留。")
            return
        }
        if !input.append(sample) {
            failure = writer.error ?? CaptureError("录制设备采样写入失败。")
        } else {
            counts[type.rawValue, default: 0] += 1
            if type == .screen { lastVideo = sample }
            if #available(macOS 15.0, *), type == .microphone {
                microphoneArrival = ProcessInfo.processInfo.systemUptime
                if microphoneFirstPTS == nil { microphoneFirstPTS = (pts - origin).seconds }
                microphoneLastPTS = (pts - origin).seconds
                microphoneSampleCount += CMSampleBufferGetNumSamples(sample)
            }
        }
    }

    func currentError() -> Error? {
        queue.sync {
            // Microphone PCM continues during silence. Monitor callback
            // arrival separately from media PTS to diagnose source stalls.
            if failure == nil, let last = microphoneArrival,
               ProcessInfo.processInfo.systemUptime - last > 2 {
                failure = CaptureError("麦克风采样回调已中断超过 2 秒，录制已停止；原始片段会保留。")
            }
            return failure
        }
    }

    func finish() async throws {
        let error: Error? = queue.sync {
            if let first = microphoneFirstPTS, let last = microphoneLastPTS {
                let age = ProcessInfo.processInfo.systemUptime - (microphoneArrival ?? 0)
                let message = "MIC_TIMING firstPTS=\(first) lastPTS=\(last) sampleCount=\(microphoneSampleCount) callbackAge=\(age)\n"
                FileHandle.standardError.write(Data(message.utf8))
            }
            if let sample = lastVideo, let video, video.isReadyForMoreMediaData {
                // Static desktop streams can omit unchanged frames. Repeat the
                // last actual frame at stop time so audio and video share a tail.
                let end = CMClockGetTime(CMClockGetHostTimeClock())
                var timing = CMSampleTimingInfo(duration: .invalid,
                                               presentationTimeStamp: end,
                                               decodeTimeStamp: .invalid)
                var copy: CMSampleBuffer?
                if end > CMSampleBufferGetPresentationTimeStamp(sample),
                   CMSampleBufferCreateCopyWithNewTiming(allocator: kCFAllocatorDefault,
                       sampleBuffer: sample, sampleTimingEntryCount: 1,
                       sampleTimingArray: &timing, sampleBufferOut: &copy) == noErr,
                   let copy {
                    if !video.append(copy) { failure = writer.error ?? CaptureError("录像尾帧写入失败。") }
                }
            }
            for input in [video, audio, microphone].compactMap({ $0 }) { input.markAsFinished() }
            return failure
        }
        await writer.finishWriting()
        if let error { throw error }
        guard writer.status == .completed else {
            throw writer.error ?? CaptureError("录制文件封装失败。")
        }
        let counts = queue.sync { self.counts }
        if video != nil && counts[SCStreamOutputType.screen.rawValue, default: 0] == 0 {
            throw CaptureError("没有取得屏幕画面，请检查录屏权限。")
        }
        if audio != nil && counts[SCStreamOutputType.audio.rawValue, default: 0] == 0 {
            throw CaptureError("没有取得系统声音采样，请播放测试声音并检查录屏权限。")
        }
        if #available(macOS 15.0, *), microphone != nil,
           counts[SCStreamOutputType.microphone.rawValue, default: 0] == 0 {
            throw CaptureError("没有取得麦克风采样，请检查设备连接与麦克风权限。")
        }
    }
}

@main
struct CaptureMain {
    static func main() async {
        do {
            let args = Array(CommandLine.arguments.dropFirst())
            if args.contains("--list") {
                let displays = try activeDisplays().enumerated().map { index, id -> [String: Any] in
                    let frame = CGDisplayBounds(id)
                    return ["index": index, "id": id, "x": frame.minX, "y": frame.minY,
                            "width": frame.width, "height": frame.height,
                            "scale": Double(CGDisplayPixelsWide(id)) / frame.width]
                }
                let devices = microphones().map { ["id": $0.uniqueID, "name": $0.localizedName] }
                let data = try JSONSerialization.data(withJSONObject: ["displays": displays, "audio": devices])
                FileHandle.standardOutput.write(data)
                return
            }
            guard #available(macOS 13.0, *) else {
                throw CaptureError("原生屏幕与系统声音采集需要 macOS 13 或更新版本。")
            }
            try await capture(args)
        } catch {
            FileHandle.standardError.write(Data(("录制失败：" + String(describing: error) + "\n").utf8))
            exit(1)
        }
    }

    @available(macOS 13.0, *)
    static func capture(_ args: [String]) async throws {
        func value(_ name: String, _ fallback: String = "") -> String {
            guard let index = args.firstIndex(of: name), index + 1 < args.count else { return fallback }
            return args[index + 1]
        }
        guard !value("--output").isEmpty else { throw CaptureError("未指定录制文件。") }
        let system = args.contains("--system-audio")
        let micName = value("--microphone")
        let mic = !micName.isEmpty
        if mic {
            guard #available(macOS 15.0, *) else {
                throw CaptureError("同一时钟采集麦克风需要 macOS 15 或更新版本。")
            }
            if AVCaptureDevice.authorizationStatus(for: .audio) == .notDetermined {
                _ = await AVCaptureDevice.requestAccess(for: .audio)
            }
            guard AVCaptureDevice.authorizationStatus(for: .audio) == .authorized else {
                throw CaptureError("请在系统设置 → 隐私与安全性 → 麦克风中允许本应用。")
            }
        }
        guard CGPreflightScreenCaptureAccess() || CGRequestScreenCaptureAccess() else {
            throw CaptureError("请在系统设置 → 隐私与安全性 → 屏幕与系统音频录制中允许本应用，然后重试。")
        }
        let ids = try activeDisplays()
        let displayID: CGDirectDisplayID
        if let id = UInt32(value("--display-id")), ids.contains(id) { displayID = id }
        else if !value("--display-id").isEmpty {
            throw CaptureError("所选显示器已断开，请重新检测；不会改录另一块屏幕。")
        } else if let index = Int(value("--display", "0")), ids.indices.contains(index) { displayID = ids[index] }
        else { throw CaptureError("显示器已断开，请重新检测并选择显示器。") }
        let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
        guard let display = content.displays.first(where: { $0.displayID == displayID }) else {
            throw CaptureError("无法取得所选显示器。")
        }
        let bounds = CGDisplayBounds(display.displayID)
        var region = bounds
        let bbox = value("--bbox")
        if !bbox.isEmpty {
            let fields = bbox.split(separator: ",").compactMap { Double($0.trimmingCharacters(in: .whitespaces)) }
            guard fields.count == 4, fields[2] > 0, fields[3] > 0 else {
                throw CaptureError("区域格式：左,上,宽,高；使用桌面全局坐标。")
            }
            region = CGRect(x: fields[0], y: fields[1], width: fields[2], height: fields[3])
            guard bounds.contains(region) else {
                throw CaptureError("录制区域不在所选显示器内；请选择对应显示器，跨屏区域需分别录制。")
            }
        }
        let scale = Double(CGDisplayPixelsWide(display.displayID)) / bounds.width
        let configuration = SCStreamConfiguration()
        configuration.sourceRect = region.offsetBy(dx: -bounds.minX, dy: -bounds.minY)
        configuration.width = max(2, Int(region.width * scale) / 2 * 2)
        configuration.height = max(2, Int(region.height * scale) / 2 * 2)
        configuration.minimumFrameInterval = CMTime(value: 1, timescale: Int32(value("--fps", "30")) ?? 30)
        configuration.pixelFormat = kCVPixelFormatType_32BGRA
        configuration.colorSpaceName = CGColorSpace.sRGB
        configuration.queueDepth = 4
        configuration.showsCursor = true
        configuration.capturesAudio = system
        configuration.sampleRate = 48000
        configuration.channelCount = 2
        configuration.excludesCurrentProcessAudio = false
        if #available(macOS 15.0, *), mic {
            let matches = microphones().filter {
                $0.uniqueID == micName || $0.localizedName + " [" + $0.uniqueID + "]" == micName
            }
            guard matches.count == 1 else { throw CaptureError("麦克风已断开或设备名称不唯一，请重新检测。") }
            configuration.captureMicrophone = true
            configuration.microphoneCaptureDeviceID = matches[0].uniqueID
        }
        let filter = SCContentFilter(display: display, excludingWindows: [])
        if args.contains("--snapshot") {
            guard #available(macOS 14.0, *) else {
                throw CaptureError("区域预览需要 macOS 14；macOS 13 可手动填写桌面全局区域坐标。")
            }
            let image = try await SCScreenshotManager.captureImage(contentFilter: filter,
                                                                   configuration: configuration)
            guard let destination = CGImageDestinationCreateWithURL(
                URL(fileURLWithPath: value("--output")) as CFURL, "public.png" as CFString, 1, nil) else {
                throw CaptureError("无法保存区域预览。")
            }
            CGImageDestinationAddImage(destination, image, nil)
            guard CGImageDestinationFinalize(destination) else { throw CaptureError("区域预览保存失败。") }
            return
        }
        let recorder = try Recorder(url: URL(fileURLWithPath: value("--output")),
                                    width: configuration.width, height: configuration.height,
                                    system: system, mic: mic, audioOnly: args.contains("--audio-only"))
        let stream = SCStream(filter: filter, configuration: configuration, delegate: recorder)
        if !args.contains("--audio-only") {
            try stream.addStreamOutput(recorder, type: .screen, sampleHandlerQueue: recorder.queue)
        }
        if system { try stream.addStreamOutput(recorder, type: .audio, sampleHandlerQueue: recorder.queue) }
        if #available(macOS 15.0, *), mic {
            try stream.addStreamOutput(recorder, type: .microphone, sampleHandlerQueue: recorder.queue)
        }
        try await stream.startCapture()
        FileHandle.standardError.write(Data("READY\n".utf8))
        let stop = StopFlag()
        DispatchQueue.global().async {
            while let line = readLine() {
                if line == "q" { break }
            }
            stop.stop()
        }
        let seconds = Double(value("--seconds", "0")) ?? 0
        let deadline = seconds > 0 ? Date().addingTimeInterval(seconds) : nil
        while !stop.isStopped() {
            if recorder.currentError() != nil { break }
            if let deadline, Date() >= deadline { break }
            try await Task.sleep(nanoseconds: 100_000_000)
        }
        var stopError: Error?
        do { try await stream.stopCapture() } catch { stopError = error }
        try await recorder.finish()
        if let stopError { throw stopError }
    }
}
