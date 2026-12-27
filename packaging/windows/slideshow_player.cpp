// Native Windows slideshow / screen saver. Exported media follows the PE image.
// OBSLIDEE footer + uint64 size. Body: count, interval, titleBytes, audioBytes,
// effect, transitionMs, flags (uint32 LE); bgARGB, borderARGB, borderWidth,
// layoutFlags (center=1, scale=2, aspect=4), bgMode, bgBytes (uint32 LE);
// UTF-8 title; PCM WAV music queue; optional background PNG;
// then [uint32 interval, effect, transitionMs, mode, step, delay, exact, size; PNG] per slide.
// mode 0: interval includes transition; mode 1: original percent ticks then interval hold.
// bgMode: tile, center, contain, cover, stretch. OBSLIDE1..9/A/B/C remain readable.
// Flags: bit 0 image loop, bit 1 music loop.
// Effects: cut, fade, wipe-left/right, slide-left/right, wipe-up/down, slide-up/down.
// IDs 10..13: reveal-horizontal, close-horizontal, reveal-vertical, close-vertical.
// IDs 14..21: cover left/right/up/down/northwest/southwest/southeast/northeast.
// IDs 22..27: reveal/close box, reveal/close ellipse, reveal/close diamond.
// IDs 28..31: wipe from northwest/southwest/southeast/northeast.
// IDs 32..33: reveal from four corners, slide four quarters.
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif
#include <windows.h>
#include <gdiplus.h>
#include <mmsystem.h>
#include <shellapi.h>
#include <stdint.h>
#include <string>
#include <vector>
#include <memory>
#include <cwctype>
#include <cstddef>
#include <cmath>
#include "slideshow_rules.h"

using namespace Gdiplus;
static std::vector<BYTE> payload;
static std::vector<std::pair<const BYTE*, UINT>> frames;
struct Timing { UINT interval, effect, transition; UINT mode=0, step=3, delay=30, exact=1; };
static std::vector<Timing> timings;
static std::unique_ptr<Bitmap> bitmap;
static std::unique_ptr<Bitmap> previousBitmap;
static std::unique_ptr<Bitmap> backgroundBitmap;
static std::pair<const BYTE*, UINT> backgroundData = {nullptr, 0};
static IStream* backgroundStream = nullptr;
static UINT backgroundARGB = 0xff000000, borderARGB = 0xff000000;
static UINT borderWidth = 0, layoutFlags = 7, backgroundMode = 0;
static IStream* imageStream = nullptr;
static IStream* previousStream = nullptr;
static ULONG_PTR gdiplusToken;
static std::wstring title, audioPath;
static UINT intervalMs, current = 0;
static UINT effect = 0, transitionMs = 0;
static ULONGLONG transitionStarted = 0, pauseStarted = 0;
static ULONGLONG transitionLast = 0, transitionNextTick = 0;
static int transitionPercent = 0;
static TransitionRandomPlan randomPlan;
static TransitionUnevenPlan unevenPlan;
static TransitionPixelatePlan pixelatePlan;
static std::unique_ptr<Bitmap> pixelateIncoming;
static ULONGLONG nextSlide = 0;
static UINT remainingMs = 0;
static bool loopSlides = true, loopMusic = true, finished = false, musicFinished = false;
static bool paused = false, saver = false, preview = false, fullscreen = false, audioOpen = false;
static POINT startMouse;
static ULONGLONG started;
static RECT oldRect;
static HWND buttons[5];
static uint32_t read32(const BYTE* p) {
    return uint32_t(p[0]) | (uint32_t(p[1]) << 8) | (uint32_t(p[2]) << 16) | (uint32_t(p[3]) << 24);
}
static bool readExact(HANDLE file, void* dest, DWORD size) {
    DWORD count = 0;
    return ReadFile(file, dest, size, &count, nullptr) && count == size;
}
static bool loadPayload(const wchar_t* exe) {
    HANDLE file = CreateFileW(exe, GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING, 0, nullptr);
    if (file == INVALID_HANDLE_VALUE) return false;
    LARGE_INTEGER size, at;
    BYTE footer[16];
    bool ok = GetFileSizeEx(file, &size) && size.QuadPart >= 32;
    at.QuadPart = -16;
    ok = ok && SetFilePointerEx(file, at, nullptr, FILE_END) && readExact(file, footer, 16);
    uint64_t length = ok ? uint64_t(read32(footer + 8)) | (uint64_t(read32(footer + 12)) << 32) : 0;
    bool version4 = ok && !memcmp(footer, "OBSLIDE4", 8);
    bool version5 = ok && !memcmp(footer, "OBSLIDE5", 8);
    bool version6 = ok && !memcmp(footer, "OBSLIDE6", 8);
    bool version7 = ok && !memcmp(footer, "OBSLIDE7", 8);
    bool version8 = ok && !memcmp(footer, "OBSLIDE8", 8);
    bool version9 = ok && !memcmp(footer, "OBSLIDE9", 8);
    bool versionA = ok && !memcmp(footer, "OBSLIDEA", 8);
    bool versionB = ok && !memcmp(footer, "OBSLIDEB", 8);
    bool versionC = ok && !memcmp(footer, "OBSLIDEC", 8);
    bool versionD = ok && !memcmp(footer, "OBSLIDED", 8);
    bool versionCurrent = ok && !memcmp(footer, transitionPayloadTag, 8);
    bool version3 = ok && !memcmp(footer, "OBSLIDE3", 8);
    bool version2 = ok && !memcmp(footer, "OBSLIDE2", 8);
    bool layout = version4 || version5 || version6 || version7 || version8 || version9 || versionA || versionB || versionC || versionD || versionCurrent;
    bool timed = version8 || version9 || versionA || versionB || versionC || versionD || versionCurrent;
    UINT maxEffect = versionCurrent ? transitionMaxEffect : versionD ? 171U : versionC ? 167U : versionB ? 163U : versionA ? 158U : version9 ? 149U : version8 ? 128U : version7 ? 33U : version6 ? 27U : version5 ? 13U : 9U;
    bool individual = version3 || layout;
    ok = ok && (individual || version2 || !memcmp(footer, "OBSLIDE1", 8)) &&
         length >= (layout ? 52U : version3 ? 28U : version2 ? 24U : 16U) && length <= 1024ULL*1024*1024 &&
         length <= uint64_t(size.QuadPart - 16);
    if (ok) {
        payload.resize(size_t(length));
        at.QuadPart = -16 - LONGLONG(length);
        ok = SetFilePointerEx(file, at, nullptr, FILE_END) && readExact(file, payload.data(), DWORD(length));
    }
    CloseHandle(file);
    if (!ok) return false;
    const BYTE* p = payload.data();
    UINT count = read32(p), titleSize = read32(p+8), audioSize = read32(p+12);
    intervalMs = read32(p+4);
    UINT header = layout ? 52 : version3 ? 28 : version2 ? 24 : 16;
    UINT backgroundSize = 0;
    if (version2 || individual) { effect = read32(p+16); transitionMs = read32(p+20); }
    if (individual) {
        UINT flags = read32(p+24);
        if (flags & ~3U) return false;
        loopSlides = (flags & 1) != 0; loopMusic = (flags & 2) != 0;
    }
    if (layout) {
        backgroundARGB = read32(p+28); borderARGB = read32(p+32); borderWidth = read32(p+36);
        layoutFlags = read32(p+40); backgroundMode = read32(p+44); backgroundSize = read32(p+48);
        if (borderWidth > 1000 || layoutFlags & ~7U || backgroundMode > 4 ||
            (backgroundARGB >> 24) != 255 || (borderARGB >> 24) != 255) return false;
    }
    if (!count || count > 10000 || intervalMs < 200 || intervalMs > 3600000 || titleSize > 4096 ||
        effect > maxEffect || (effect && (!transitionMs || (!timed && transitionMs >= intervalMs))) ||
        uint64_t(titleSize) + audioSize + backgroundSize + header > length) return false;
    p += header;
    int chars = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, (LPCCH)p, titleSize, nullptr, 0);
    if (chars <= 0) return false;
    title.resize(chars);
    MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, (LPCCH)p, titleSize, &title[0], chars);
    p += titleSize;
    const BYTE* audio = p;
    p += audioSize;
    if (backgroundSize) {
        if (backgroundSize < 8 || memcmp(p, "\x89PNG\r\n\x1a\n", 8)) return false;
        backgroundData = {p, backgroundSize}; p += backgroundSize;
    }
    const BYTE* end = payload.data() + length;
    for (UINT i = 0; i < count; ++i) {
        if (end - p < (timed ? 32 : individual ? 16 : 4)) return false;
        Timing timing = {intervalMs, effect, transitionMs};
        if (individual) {
            timing = {read32(p), read32(p+4), read32(p+8)}; p += 12;
            if (timed) {
                timing.mode=read32(p); timing.step=read32(p+4);
                timing.delay=read32(p+8); timing.exact=read32(p+12); p+=16;
                if (timing.mode > 1 || timing.step < 1 || timing.step > 25 ||
                    timing.delay < 5 || timing.delay > 5000 || timing.exact > 1) return false;
            }
            if (timing.interval < 200 || timing.interval > 3600000 || timing.effect > maxEffect ||
                (timing.effect && (!timing.transition || (!timing.mode && timing.transition >= timing.interval)))) return false;
            if (timing.mode && timing.transition != (timing.effect ?
                    ((100U+timing.step-1)/timing.step)*timing.delay : 0U)) return false;
        }
        timings.push_back(timing);
        UINT n = read32(p); p += 4;
        if (n < 8 || uint64_t(end-p) < n || memcmp(p, "\x89PNG\r\n\x1a\n", 8)) return false;
        frames.push_back({p,n}); p += n;
    }
    if (p != end) return false;
    if (audioSize && !preview) {
        wchar_t temp[MAX_PATH], name[MAX_PATH];
        if (!GetTempPathW(MAX_PATH, temp) || !GetTempFileNameW(temp, L"OBS", 0, name)) return false;
        HANDLE out = CreateFileW(name, GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS, FILE_ATTRIBUTE_TEMPORARY, nullptr);
        DWORD written = 0;
        ok = out != INVALID_HANDLE_VALUE && WriteFile(out, audio, audioSize, &written, nullptr) && written == audioSize;
        if (out != INVALID_HANDLE_VALUE) CloseHandle(out);
        if (!ok) { DeleteFileW(name); return false; }
        audioPath = name;
    }
    return true;
}
static bool decodeImage(std::pair<const BYTE*, UINT> data, std::unique_ptr<Bitmap>& result, IStream*& stream) {
    result.reset();
    if (stream) { stream->Release(); stream = nullptr; }
    HGLOBAL memory = GlobalAlloc(GMEM_MOVEABLE, data.second);
    if (!memory) return false;
    void* bytes = GlobalLock(memory);
    if (!bytes) { GlobalFree(memory); return false; }
    memcpy(bytes, data.first, data.second); GlobalUnlock(memory);
    if (CreateStreamOnHGlobal(memory, TRUE, &stream) != S_OK) { GlobalFree(memory); return false; }
    result.reset(Bitmap::FromStream(stream));
    return result && result->GetLastStatus() == Ok && result->GetWidth() && result->GetHeight() &&
           result->GetWidth() <= 16384 && result->GetHeight() <= 16384;
}
static bool loadFrame() {
    intervalMs = timings[current].interval; effect = timings[current].effect;
    transitionMs = timings[current].transition; remainingMs = intervalMs;
    return decodeImage(frames[current], bitmap, imageStream);
}
// MCI can deliver a completion posted just before Pause after the button
// handler has run. Remember that the next play starts at zero, not at EOF.
static bool deferredMusicLoop = false;
static void playAudio(HWND hwnd) {
    if (preview || !audioOpen || paused || musicFinished) return;
    deferredMusicLoop = false;
    mciSendStringW(L"play officebox_music from 0 notify", nullptr, 0, hwnd);
}
static void schedule(HWND hwnd) {
    if (timings[current].mode && previousBitmap) return;
    nextSlide = GetTickCount64() + remainingMs;
    SetTimer(hwnd, 1, std::max(1U, remainingMs), nullptr);
}
static void scheduleTransition(HWND hwnd) {
    UINT delay = timings[current].mode ?
        UINT(std::max(1LL, LONGLONG(transitionNextTick)-LONGLONG(GetTickCount64()))) : 16U;
    SetTimer(hwnd, 2, delay, nullptr);
}
static void updateTitle(HWND hwnd) {
    std::wstring label = title + L" — " + std::to_wstring(current+1) + L"/" + std::to_wstring(frames.size());
    SetWindowTextW(hwnd, label.c_str());
}
static void toggle(HWND hwnd) {
    if (finished) {
        current = 0; finished = false;
        if (!loadFrame()) { DestroyWindow(hwnd); return; }
        musicFinished = false; paused = false;
        schedule(hwnd); playAudio(hwnd); updateTitle(hwnd);
        if (buttons[1]) SetWindowTextW(buttons[1], L"暂停");
        InvalidateRect(hwnd, nullptr, FALSE); return;
    }
    paused = !paused;
    if (paused) {
        pauseStarted = GetTickCount64();
        if (!(timings[current].mode && previousBitmap))
            remainingMs = nextSlide > pauseStarted ? UINT(nextSlide - pauseStarted) : 1;
        KillTimer(hwnd, 1); KillTimer(hwnd, 2);
    } else {
        ULONGLONG elapsed = GetTickCount64()-pauseStarted;
        transitionStarted += elapsed; transitionLast += elapsed; transitionNextTick += elapsed;
        schedule(hwnd);
        if (previousBitmap) scheduleTransition(hwnd);
    }
    if (buttons[1]) SetWindowTextW(buttons[1], paused ? L"播放" : L"暂停");
    if (audioOpen && !musicFinished) {
        if (paused) mciSendStringW(L"pause officebox_music", nullptr, 0, nullptr);
        else if (deferredMusicLoop) playAudio(hwnd);
        else mciSendStringW(L"resume officebox_music notify", nullptr, 0, hwnd);
    }
}
static void step(HWND hwnd, int direction, bool automatic = false) {
    int next = int(current) + direction;
    if (!loopSlides && (next < 0 || next >= int(frames.size()))) {
        if (automatic && next >= int(frames.size())) {
            if (!paused) toggle(hwnd);
            finished = true;
            if (buttons[1]) SetWindowTextW(buttons[1], L"重新播放");
        }
        return;
    }
    previousBitmap.reset();
    randomPlan = {};
    pixelatePlan = {}; pixelateIncoming.reset();
    unevenPlan = {};
    KillTimer(hwnd, 1); KillTimer(hwnd, 2);
    if (previousStream) { previousStream->Release(); previousStream = nullptr; }
    previousBitmap = std::move(bitmap);
    previousStream = imageStream; imageStream = nullptr;
    current = UINT((next + int(frames.size())) % int(frames.size())); finished = false;
    if (!loadFrame()) { MessageBoxW(hwnd, L"无法解码幻灯片图片。", L"幻灯片", MB_ICONERROR); DestroyWindow(hwnd); return; }
    transitionStarted = GetTickCount64();
    transitionLast = transitionStarted; transitionPercent = 0;
    transitionNextTick = transitionStarted + timings[current].delay;
    // A manual page change while paused finishes immediately.
    if (effect && !paused) scheduleTransition(hwnd);
    else {
        previousBitmap.reset();
        if (previousStream) { previousStream->Release(); previousStream = nullptr; }
    }
    updateTitle(hwnd);
    if (paused && buttons[1]) SetWindowTextW(buttons[1], L"播放");
    InvalidateRect(hwnd, nullptr, FALSE);
    if (!paused) schedule(hwnd);
}
static void drawFrame(Graphics& drawing, Bitmap* frame, int width, int height) {
    drawing.Clear(Color(backgroundARGB));
    drawing.SetInterpolationMode(InterpolationModeHighQualityBicubic);
    if (backgroundBitmap) {
        Bitmap* bg = backgroundBitmap.get();
        if (backgroundMode == 0) {
            TextureBrush brush(bg, WrapModeTile);
            drawing.FillRectangle(&brush,0,0,width,height);
        } else {
            int w = bg->GetWidth(), h = bg->GetHeight();
            if (backgroundMode == 4) { w = width; h = height; }
            else if (backgroundMode == 2 || backgroundMode == 3) {
                double scale = backgroundMode == 2 ? std::min(double(width)/w,double(height)/h) :
                                                    std::max(double(width)/w,double(height)/h);
                w = std::max(1,int(std::floor(w*scale+.5))); h = std::max(1,int(std::floor(h*scale+.5)));
            }
            drawing.DrawImage(bg,int(std::floor((width-w)/2.0)),int(std::floor((height-h)/2.0)),w,h);
        }
    }
    if (!frame) return;
    int border = std::min(int(borderWidth),std::max(0,(std::min(width,height)-1)/2));
    int w = frame->GetWidth(), h = frame->GetHeight();
    if (layoutFlags & 2) {
        int aw = std::max(1,width-2*border), ah = std::max(1,height-2*border);
        if (layoutFlags & 4) {
            double scale = std::min(double(aw)/w,double(ah)/h);
            w = std::max(1,int(std::floor(w*scale+.5))); h = std::max(1,int(std::floor(h*scale+.5)));
        } else { w = aw; h = ah; }
    }
    int x = layoutFlags & 1 ? int(std::floor((width-w-2*border)/2.0)) : 0;
    int y = layoutFlags & 1 ? int(std::floor((height-h-2*border)/2.0)) : 0;
    if (border) {
        SolidBrush brush{Color(borderARGB)};
        drawing.FillRectangle(&brush,x,y,w+2*border,border);
        drawing.FillRectangle(&brush,x,y+h+border,w+2*border,border);
        drawing.FillRectangle(&brush,x,y+border,border,h);
        drawing.FillRectangle(&brush,x+w+border,y+border,border,h);
    }
    drawing.DrawImage(frame,x+border,y+border,w,h);
}
static bool blendFrame(Bitmap& before, Bitmap& after, int width, int height, int weight) {
    Rect area(0,0,width,height);
    BitmapData destination{}, source{};
    if (before.LockBits(&area,ImageLockModeRead|ImageLockModeWrite,PixelFormat32bppRGB,&destination) != Ok)
        return false;
    if (after.LockBits(&area,ImageLockModeRead,PixelFormat32bppRGB,&source) != Ok) {
        before.UnlockBits(&destination);
        return false;
    }
    for (int y=0; y<height; ++y) {
        BYTE* dst = static_cast<BYTE*>(destination.Scan0)+std::ptrdiff_t(y)*destination.Stride;
        const BYTE* src = static_cast<const BYTE*>(source.Scan0)+std::ptrdiff_t(y)*source.Stride;
        for (int x=0; x<width; ++x)
            for (int channel=0; channel<3; ++channel)
                dst[x*4+channel] = BYTE(transitionFadeChannel(dst[x*4+channel],src[x*4+channel],weight));
    }
    Status sourceStatus = after.UnlockBits(&source);
    Status destinationStatus = before.UnlockBits(&destination);
    return sourceStatus == Ok && destinationStatus == Ok;
}

static bool randomFrame(Bitmap& before, Bitmap& after, int width, int height, int mode, double progress) {
    Rect area(0,0,width,height);
    BitmapData destination{}, source{};
    if (before.LockBits(&area,ImageLockModeRead|ImageLockModeWrite,PixelFormat32bppRGB,&destination) != Ok)
        return false;
    if (after.LockBits(&area,ImageLockModeRead,PixelFormat32bppRGB,&source) != Ok) {
        before.UnlockBits(&destination);
        return false;
    }
    const auto* incoming = static_cast<const BYTE*>(source.Scan0);
    auto* outgoing = static_cast<BYTE*>(destination.Scan0);
    if (randomPlan.mode != mode || randomPlan.w != width || randomPlan.h != height) {
        randomPlan = transitionPrepareRandom(mode,width,height,
            transitionRandomSeed(incoming,width,height,source.Stride,2));
    }
    transitionRandomPaint(randomPlan,outgoing,destination.Stride,incoming,source.Stride,
                          outgoing,destination.Stride,progress,2);
    Status sourceStatus = after.UnlockBits(&source);
    Status destinationStatus = before.UnlockBits(&destination);
    return sourceStatus == Ok && destinationStatus == Ok;
}

static bool stretchFrame(Bitmap& before, Bitmap& after, int width, int height, int id, double progress) {
    Rect area(0,0,width,height);
    BitmapData destination{}, source{};
    if (before.LockBits(&area,ImageLockModeRead|ImageLockModeWrite,PixelFormat32bppRGB,&destination) != Ok)
        return false;
    if (after.LockBits(&area,ImageLockModeRead,PixelFormat32bppRGB,&source) != Ok) {
        before.UnlockBits(&destination);
        return false;
    }
    auto* outgoing = static_cast<BYTE*>(destination.Scan0);
    const auto* incoming = static_cast<const BYTE*>(source.Scan0);
    std::vector<BYTE> snapshot;
    const BYTE* old = outgoing;
    int oldStride = destination.Stride;
    for (const auto& command:transitionStretches(id,width,height,progress)) {
        if (!command.old) continue;
        snapshot.resize(size_t(width)*height*4);
        for (int y=0; y<height; ++y)
            std::copy_n(outgoing+std::ptrdiff_t(y)*destination.Stride,width*4,
                        snapshot.data()+size_t(y)*width*4);
        old=snapshot.data(); oldStride=width*4;
        break;
    }
    transitionStretchPaint(id,width,height,progress,outgoing,destination.Stride,
                           old,oldStride,incoming,source.Stride);
    Status sourceStatus = after.UnlockBits(&source);
    Status destinationStatus = before.UnlockBits(&destination);
    return sourceStatus == Ok && destinationStatus == Ok;
}

static bool regionFrame(Bitmap& before, Bitmap& after, int width, int height, int id, double progress) {
    Rect area(0,0,width,height);
    BitmapData destination{}, source{};
    if (before.LockBits(&area,ImageLockModeRead|ImageLockModeWrite,PixelFormat32bppRGB,&destination) != Ok)
        return false;
    if (after.LockBits(&area,ImageLockModeRead,PixelFormat32bppRGB,&source) != Ok) {
        before.UnlockBits(&destination);
        return false;
    }
    transitionRegionPaint(id,width,height,progress,static_cast<BYTE*>(destination.Scan0),destination.Stride,
                           static_cast<const BYTE*>(source.Scan0),source.Stride,4,3,2);
    Status sourceStatus = after.UnlockBits(&source);
    Status destinationStatus = before.UnlockBits(&destination);
    return sourceStatus == Ok && destinationStatus == Ok;
}

static bool updateUnevenFrame(HWND hwnd, double progress) {
    const auto axes = transitionUnevenAxes(effect);
    if (!axes[0] && !axes[1]) return true;
    RECT area; GetClientRect(hwnd,&area);
    int width=area.right, height=area.bottom-((!saver&&!preview)?46:0);
    if (width<=0 || height<=0) return false;
    if (unevenPlan.id!=int(effect) || unevenPlan.w!=width || unevenPlan.h!=height) {
        Bitmap after(width,height,PixelFormat32bppRGB);
        { Graphics drawing(&after); drawFrame(drawing,bitmap.get(),width,height); }
        Rect bounds(0,0,width,height);
        BitmapData data{};
        if (after.LockBits(&bounds,ImageLockModeRead,PixelFormat32bppRGB,&data)!=Ok) return false;
        uint32_t seed=transitionRandomSeed(static_cast<const BYTE*>(data.Scan0),width,height,data.Stride,2);
        Status status=after.UnlockBits(&data);
        if (status!=Ok) return false;
        unevenPlan=transitionPrepareUneven(effect,width,height,seed);
    }
    if (timings[current].mode) transitionUpdateUneven(unevenPlan,progress);
    else transitionUpdateUnevenDuration(unevenPlan,progress);
    return true;
}

static bool updatePixelateFrame(HWND hwnd, double progress) {
    if (!transitionHasPixelate(effect)) return true;
    RECT area; GetClientRect(hwnd,&area);
    int width=area.right,height=area.bottom-((!saver&&!preview)?46:0);
    if (width<4 || height<4) return false;
    if (pixelatePlan.w!=width || pixelatePlan.h!=height || !pixelateIncoming) {
        Bitmap before(width,height,PixelFormat32bppRGB);
        auto incoming=std::make_unique<Bitmap>(width,height,PixelFormat32bppRGB);
        { Graphics a(&before),b(incoming.get());
          drawFrame(a,previousBitmap.get(),width,height);drawFrame(b,bitmap.get(),width,height); }
        Rect bounds(0,0,width,height);BitmapData data{};
        if (before.LockBits(&bounds,ImageLockModeRead,PixelFormat32bppRGB,&data)!=Ok) return false;
        bool prepared=transitionPreparePixelate(pixelatePlan,width,height,
            static_cast<const BYTE*>(data.Scan0),data.Stride);
        Status unlocked=before.UnlockBits(&data);
        if (!prepared || unlocked!=Ok) { pixelatePlan={};return false; }
        pixelateIncoming=std::move(incoming);
    }
    Rect bounds(0,0,width,height);BitmapData data{};
    if (pixelateIncoming->LockBits(&bounds,ImageLockModeRead,PixelFormat32bppRGB,&data)!=Ok) return false;
    bool updated=transitionUpdatePixelate(pixelatePlan,static_cast<const BYTE*>(data.Scan0),
        data.Stride,progress,!timings[current].mode);
    Status unlocked=pixelateIncoming->UnlockBits(&data);
    return updated && unlocked==Ok;
}

static bool pixelateFrame(Bitmap& target,int width,int height) {
    if (pixelatePlan.w!=width || pixelatePlan.h!=height || pixelatePlan.current.empty()) return false;
    Rect bounds(0,0,width,height);BitmapData data{};
    if (target.LockBits(&bounds,ImageLockModeWrite,PixelFormat32bppRGB,&data)!=Ok) return false;
    for(int y=0;y<height;++y)std::copy_n(pixelatePlan.current.data()+size_t(y)*width*4,width*4,
        static_cast<BYTE*>(data.Scan0)+std::ptrdiff_t(y)*data.Stride);
    return target.UnlockBits(&data)==Ok;
}

static void toggleFullscreen(HWND hwnd) {
    fullscreen = !fullscreen;
    if (fullscreen) {
        GetWindowRect(hwnd, &oldRect);
        MONITORINFO monitor = {}; monitor.cbSize = sizeof(monitor);
        GetMonitorInfoW(MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST), &monitor);
        SetWindowLongPtrW(hwnd, GWL_STYLE, WS_POPUP | WS_VISIBLE);
        SetWindowPos(hwnd, HWND_TOP, monitor.rcMonitor.left, monitor.rcMonitor.top,
                     monitor.rcMonitor.right-monitor.rcMonitor.left, monitor.rcMonitor.bottom-monitor.rcMonitor.top,
                     SWP_FRAMECHANGED);
    } else {
        SetWindowLongPtrW(hwnd, GWL_STYLE, WS_OVERLAPPEDWINDOW | WS_VISIBLE);
        SetWindowPos(hwnd, HWND_NOTOPMOST, oldRect.left, oldRect.top, oldRect.right-oldRect.left,
                     oldRect.bottom-oldRect.top, SWP_FRAMECHANGED);
    }
}
static LRESULT CALLBACK windowProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    switch (msg) {
    case WM_CREATE:
        if (!saver && !preview) {
            const wchar_t* labels[] = {L"上一张", L"暂停", L"下一张", L"全屏", L"退出"};
            for (int i=0; i<5; ++i) {
                buttons[i] = CreateWindowW(L"BUTTON", labels[i], WS_CHILD|WS_VISIBLE|BS_PUSHBUTTON,
                    0,0,0,0,hwnd,(HMENU)(INT_PTR)(100+i),nullptr,nullptr);
                SendMessageW(buttons[i], WM_SETFONT, (WPARAM)GetStockObject(DEFAULT_GUI_FONT), TRUE);
            }
        }
        schedule(hwnd); return 0;
    case WM_SIZE:
        for (int i=0; i<5; ++i) if (buttons[i])
            MoveWindow(buttons[i], 8+i*88, HIWORD(lp)-38, 80,30,TRUE);
        InvalidateRect(hwnd,nullptr,FALSE); return 0;
    case WM_ERASEBKGND: return 1;
    case WM_PAINT: {
        PAINTSTRUCT paint; HDC dc=BeginPaint(hwnd,&paint);
        RECT area; GetClientRect(hwnd,&area);
        int width=area.right, height=area.bottom-((!saver&&!preview)?46:0);
        if (width > 0 && height > 0) {
            Bitmap buffer(width, area.bottom, PixelFormat32bppRGB);
            Graphics drawing(&buffer); drawing.Clear(Color::Black);
            const auto unevenAxes=transitionUnevenAxes(effect);
            bool uneven=unevenAxes[0] || unevenAxes[1];
            double progress = timings[current].mode || uneven || transitionHasPixelate(effect) ? transitionPercent/100.0 :
                transitionMs ? std::min(1.0, double((paused ? pauseStarted : GetTickCount64())-transitionStarted)/transitionMs) : 1;
            int percent = transitionQuantizedProgress(progress);
            if (!previousBitmap || percent >= 100 || !effect) {
                drawFrame(drawing, bitmap.get(), width, height);
            } else if (percent <= 0) {
                drawFrame(drawing, previousBitmap.get(), width, height);
            } else if (transitionHasPixelate(effect)) {
                Bitmap target(width,height,PixelFormat32bppRGB);
                if (updatePixelateFrame(hwnd,progress) && pixelateFrame(target,width,height)) {
                    drawing.DrawImage(&target,0,0);
                } else {
                    Font font(L"Segoe UI",14);SolidBrush brush(Color::White);
                    drawing.DrawString(L"像素化处理失败，画布宽、高须至少为4像素，请调整窗口或重新打开幻灯片。",
                                       -1,&font,PointF(16,16),&brush);
                }
            } else {
                Bitmap before(width,height,PixelFormat32bppRGB), after(width,height,PixelFormat32bppRGB);
                {
                    Graphics a(&before), b(&after);
                    drawFrame(a,previousBitmap.get(),width,height); drawFrame(b,bitmap.get(),width,height);
                }
                if (effect == 1) {
                    if (blendFrame(before,after,width,height,transitionFadeWeight(progress))) {
                        drawing.DrawImage(&before,0,0);
                    } else {
                        Font font(L"Segoe UI",14);
                        SolidBrush brush(Color::White);
                        drawing.DrawString(L"淡化帧处理失败，请缩小窗口或重新打开幻灯片。",
                                           -1,&font,PointF(16,16),&brush);
                    }
                } else if (int mode = transitionRandomMode(effect)) {
                    if (randomFrame(before,after,width,height,mode,progress)) {
                        drawing.DrawImage(&before,0,0);
                    } else {
                        Font font(L"Segoe UI",14);
                        SolidBrush brush(Color::White);
                        drawing.DrawString(L"随机转场帧处理失败，请缩小窗口或重新打开幻灯片。",
                                           -1,&font,PointF(16,16),&brush);
                    }
                } else if (transitionHasRegion(effect)) {
                    if (regionFrame(before,after,width,height,effect,progress)) {
                        drawing.DrawImage(&before,0,0);
                    } else {
                        Font font(L"Segoe UI",14);
                        SolidBrush brush(Color::White);
                        drawing.DrawString(L"区域转场帧处理失败，请缩小窗口或重新打开幻灯片。",
                                           -1,&font,PointF(16,16),&brush);
                    }
                } else if (transitionHasStretch(effect)) {
                    if (stretchFrame(before,after,width,height,effect,progress)) {
                        drawing.DrawImage(&before,0,0);
                    } else {
                        Font font(L"Segoe UI",14);
                        SolidBrush brush(Color::White);
                        drawing.DrawString(L"缩放转场帧处理失败，请缩小窗口或重新打开幻灯片。",
                                           -1,&font,PointF(16,16),&brush);
                    }
                } else if (uneven) {
                    drawing.DrawImage(&before,0,0);
                    if (updateUnevenFrame(hwnd,progress)) {
                        Region visible; visible.MakeEmpty();
                        for (const auto& copy:unevenPlan.copies) {
                            if (copy.left>=copy.right || copy.top>=copy.bottom) continue;
                            visible.Union(Rect(int(copy.left),int(copy.top),
                                               int(copy.right-copy.left),int(copy.bottom-copy.top)));
                        }
                        GraphicsState state=drawing.Save();
                        drawing.SetClip(&visible,CombineModeIntersect);
                        drawing.DrawImage(&after,0,0);
                        drawing.Restore(state);
                    } else {
                        Font font(L"Segoe UI",14);
                        SolidBrush brush(Color::White);
                        drawing.DrawString(L"不规则条带处理失败，请缩小窗口或重新打开幻灯片。",
                                           -1,&font,PointF(16,16),&brush);
                    }
                } else {
                    auto geometry = transitionGeometry(effect,width,height,progress);
                    drawing.DrawImage(geometry.closing ? &after : &before,int(geometry.bx),int(geometry.by));
                    auto copies = transitionCopies(effect,width,height,progress);
                    if (geometry.multiple) {
                        for (const auto& area:copies) {
                            if (area.left>=area.right || area.top>=area.bottom) continue;
                            drawing.SetClip(Rect(int(area.left),int(area.top),
                                                 int(area.right-area.left),int(area.bottom-area.top)));
                            drawing.DrawImage(&after,int(area.ax),int(area.ay));
                        }
                        drawing.ResetClip();
                    } else {
                        drawing.SetClip(Rect(int(geometry.left),int(geometry.top),
                                             int(geometry.right-geometry.left),int(geometry.bottom-geometry.top)));
                        drawing.DrawImage(geometry.closing ? &before : &after,int(geometry.ax),int(geometry.ay));
                        drawing.ResetClip();
                    }
                }
            }
            Graphics screen(dc); screen.DrawImage(&buffer,0,0);
        }
        EndPaint(hwnd,&paint); return 0;
    }
    case WM_TIMER:
        if (paused) return 0;
        if (wp==1 && !(timings[current].mode && previousBitmap)) {
            // KillTimer cannot retire a message already in the queue. A page
            // change or Resume may have since installed a later deadline.
            const ULONGLONG now = GetTickCount64();
            if (now < nextSlide)
                SetTimer(hwnd, 1, UINT(nextSlide-now), nullptr);
            else
                step(hwnd,1,true);
        }
        if (wp==2 && previousBitmap) {
            const auto& timing = timings[current];
            if (timing.mode) {
                ULONGLONG callbackTime = GetTickCount64();
                if (callbackTime < transitionNextTick) return 0;
                transitionPercent = transitionAdvance(transitionPercent,timing.step,timing.delay,
                    uint32_t(callbackTime-transitionLast),timing.exact != 0);
                transitionLast = timing.exact ? GetTickCount64() : callbackTime;
                transitionNextTick = transitionLast + timing.delay;
            }
            const auto unevenAxes=transitionUnevenAxes(effect);
            if (unevenAxes[0] || unevenAxes[1] || transitionHasPixelate(effect)) {
                if (!timing.mode) transitionPercent=int(std::min(100.0,
                    std::floor(double(GetTickCount64()-transitionStarted)*100/transitionMs+.5)));
                // Advance at each progress callback, including callbacks whose
                // invalidations are coalesced before Windows sends WM_PAINT.
                updateUnevenFrame(hwnd,transitionPercent/100.0);
                updatePixelateFrame(hwnd,transitionPercent/100.0);
            }
            if (timing.mode ? transitionPercent >= 100 : GetTickCount64()-transitionStarted >= transitionMs) {
                KillTimer(hwnd,2); previousBitmap.reset(); randomPlan = {}; unevenPlan = {};
                pixelatePlan = {}; pixelateIncoming.reset();
                if (previousStream) { previousStream->Release(); previousStream=nullptr; }
                if (timing.mode) schedule(hwnd);
            } else if (timing.mode) scheduleTransition(hwnd);
            InvalidateRect(hwnd,nullptr,FALSE);
        } return 0;
    case MM_MCINOTIFY:
        if (wp==MCI_NOTIFY_SUCCESSFUL && audioOpen && !preview) {
            musicFinished = !loopMusic;
            deferredMusicLoop = paused && loopMusic;
            if (loopMusic && !paused) playAudio(hwnd);
        }
        return 0;
    case WM_COMMAND:
        switch (LOWORD(wp)) {
        case 100: step(hwnd,-1); break;
        case 101: toggle(hwnd); break;
        case 102: step(hwnd,1); break;
        case 103: toggleFullscreen(hwnd); break;
        case 104: DestroyWindow(hwnd); break;
        } SetFocus(hwnd); return 0;
    case WM_KEYDOWN:
        if (preview) return 0;
        if (saver || wp==VK_ESCAPE) { DestroyWindow(hwnd); return 0; }
        if (wp==VK_RIGHT || wp==VK_DOWN) step(hwnd,1);
        if (wp==VK_LEFT || wp==VK_UP) step(hwnd,-1);
        if (wp==VK_SPACE) toggle(hwnd);
        if (wp==VK_F11) toggleFullscreen(hwnd);
        return 0;
    case WM_MOUSEMOVE:
        if (saver && !preview && GetTickCount64()-started>1500) {
            POINT now; GetCursorPos(&now);
            if (abs(now.x-startMouse.x)>3 || abs(now.y-startMouse.y)>3) DestroyWindow(hwnd);
        } return 0;
    case WM_LBUTTONDOWN: case WM_RBUTTONDOWN:
        if (saver && !preview) DestroyWindow(hwnd);
        return 0;
    case WM_SETCURSOR:
        if (saver && !preview) { SetCursor(nullptr); return TRUE; } break;
    case WM_ACTIVATE:
        if (saver && !preview && LOWORD(wp)==WA_INACTIVE) DestroyWindow(hwnd);
        break;
    case WM_SYSCOMMAND:
        if ((wp&0xfff0)==SC_SCREENSAVE || (wp&0xfff0)==SC_MONITORPOWER) return 0;
        break;
    case WM_DESTROY:
        KillTimer(hwnd,1); KillTimer(hwnd,2);
        pixelatePlan={}; pixelateIncoming.reset();
        PostQuitMessage(0); return 0;
    }
    return DefWindowProcW(hwnd,msg,wp,lp);
}
int WINAPI wWinMain(HINSTANCE instance, HINSTANCE, PWSTR command, int show) {
    wchar_t exe[32768];
    if (!GetModuleFileNameW(nullptr,exe,32768)) return 1;
    std::wstring name(exe); for (auto& c:name) c=towlower(c);
    saver = name.size()>=4 && name.substr(name.size()-4)==L".scr";
    while (iswspace(*command)) ++command;
    wchar_t mode = (*command==L'/' || *command==L'-') ? towlower(command[1]) : 0;
    if (mode==L'c' || (saver && !*command)) {
        MessageBoxW(nullptr,L"时长、图片顺序与音乐已保存在此屏保中。\n如需调整，请在办公工具箱的“图片幻灯片”中重新导出。",L"幻灯片屏保设置",MB_OK);
        return 0;
    }
    HWND parent = nullptr;
    if (mode==L'p') {
        preview=true; command+=2;
        while (*command==L':' || iswspace(*command)) ++command;
        parent=(HWND)(UINT_PTR)wcstoull(command,nullptr,10);
        if (!parent || !IsWindow(parent)) return 1;
    } else if (mode==L's') saver=true;
    else if (*command) return 1;
    SetProcessDPIAware();
    if (!loadPayload(exe)) { MessageBoxW(nullptr,L"幻灯片数据缺失或损坏，请重新导出。",L"幻灯片",MB_ICONERROR); return 1; }
    CoInitializeEx(nullptr,COINIT_APARTMENTTHREADED);
    GdiplusStartupInput startup;
    if (GdiplusStartup(&gdiplusToken,&startup,nullptr)!=Ok || !loadFrame() ||
        (backgroundData.second && !decodeImage(backgroundData,backgroundBitmap,backgroundStream))) {
        if (!audioPath.empty()) DeleteFileW(audioPath.c_str());
        MessageBoxW(nullptr,L"无法初始化图片播放器。",L"幻灯片",MB_ICONERROR); return 1;
    }
    WNDCLASSW wc={}; wc.lpfnWndProc=windowProc; wc.hInstance=instance;
    wc.lpszClassName=transitionWindowClass; wc.hCursor=LoadCursor(nullptr,IDC_ARROW);
    RegisterClassW(&wc);
    RECT r={100,100,1060,800}; DWORD style=WS_OVERLAPPEDWINDOW;
    if (preview) { GetClientRect(parent,&r); style=WS_CHILD; }
    else if (saver) {
        r.left=GetSystemMetrics(SM_XVIRTUALSCREEN); r.top=GetSystemMetrics(SM_YVIRTUALSCREEN);
        r.right=r.left+GetSystemMetrics(SM_CXVIRTUALSCREEN); r.bottom=r.top+GetSystemMetrics(SM_CYVIRTUALSCREEN);
        style=WS_POPUP;
    }
    started=GetTickCount64(); GetCursorPos(&startMouse);
    HWND hwnd=CreateWindowExW(saver&&!preview?WS_EX_TOPMOST:0,wc.lpszClassName,title.c_str(),
        style|WS_CLIPCHILDREN,r.left,r.top,r.right-r.left,r.bottom-r.top,parent,nullptr,instance,nullptr);
    if (hwnd) {
        if (!audioPath.empty()) {
            std::wstring open=L"open \""+audioPath+L"\" type waveaudio alias officebox_music";
            audioOpen=mciSendStringW(open.c_str(),nullptr,0,nullptr)==0;
            if (!audioOpen) MessageBoxW(hwnd,L"背景音乐无法打开，图片仍可播放。",L"幻灯片",MB_OK);
            playAudio(hwnd);
        }
        updateTitle(hwnd); ShowWindow(hwnd,preview||saver?SW_SHOW:show);
        MSG msg; while (GetMessageW(&msg,nullptr,0,0)>0) {
            // Buttons may have focus; keep playback keys available.
            if (msg.message==WM_KEYDOWN && msg.hwnd!=hwnd) SendMessageW(hwnd,msg.message,msg.wParam,msg.lParam);
            else { TranslateMessage(&msg); DispatchMessageW(&msg); }
        }
    }
    if (audioOpen) mciSendStringW(L"close officebox_music",nullptr,0,nullptr);
    if (!audioPath.empty()) DeleteFileW(audioPath.c_str());
    bitmap.reset(); if (imageStream) imageStream->Release();
    previousBitmap.reset(); if (previousStream) previousStream->Release();
    backgroundBitmap.reset(); if (backgroundStream) backgroundStream->Release();
    GdiplusShutdown(gdiplusToken); CoUninitialize();
    return hwnd?0:1;
}
