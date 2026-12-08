import io
import struct
import tempfile
import unittest
import wave
import zipfile
import zlib
from pathlib import Path
from unittest.mock import patch

import fitz
from PIL import Image, ImageDraw

from officertools.engine import ocr, slideshow_native
from officertools.engine.common import Job, find_tool, run_cmd
from officertools.engine.dispatch import run
from officertools.engine.slideshow_rules import PLAYER_FORMAT


def swf_tags(path):
    data = path.read_bytes()
    body = zlib.decompress(data[8:]) if data[:3] == b"CWS" else data[8:]
    if len(body) + 8 != struct.unpack_from("<I", data, 4)[0]:
        raise ValueError("SWF length mismatch")
    rect_bytes = (5 + 4 * (body[0] >> 3) + 7) // 8
    rate, count = struct.unpack_from("<HH", body, rect_bytes)
    offset = rect_bytes + 4
    tags = []
    while offset < len(body):
        header = struct.unpack_from("<H", body, offset)[0]
        offset += 2
        code, size = header >> 6, header & 63
        if size == 63:
            size = struct.unpack_from("<I", body, offset)[0]
            offset += 4
        value = body[offset:offset + size]
        if len(value) != size:
            raise ValueError("Truncated tag")
        tags.append((code, value))
        offset += size
    return rate / 256, count, tags


class LegacyExportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_swf_page_selection_and_real_decoder(self):
        source = self.root / "slides.pdf"
        with fitz.open() as doc:
            for width, color in ((160, (1, 0, 0)), (100, (0, 0, 1)), (160, (0, 1, 0))):
                page = doc.new_page(width=width, height=90)
                page.draw_rect(page.rect, fill=color, color=color)
            doc.save(source)
        result = run(Job("pdf-to-swf", {"file": str(source), "dpi": "72", "interval": ".5",
                                      "ranges": "1-2"}, self.root / "out"))
        rate, count, tags = swf_tags(result.files[0])
        self.assertEqual((rate, count), (10, 10))
        self.assertEqual(sum(code == 1 for code, _ in tags), 10)
        self.assertEqual([code for code, _ in tags if code in (21, 32, 26)], [21, 32, 26] * 2)
        self.assertEqual(tags[-1], (0, b""))
        bitmaps = [Image.open(io.BytesIO(data[2:])).convert("RGB") for code, data in tags if code == 21]
        self.assertEqual(len(bitmaps), 2)
        self.assertEqual([im.size for im in bitmaps], [(160, 90)] * 2)
        self.assertGreater(bitmaps[0].getpixel((80, 45))[0], 245)
        self.assertGreater(bitmaps[1].getpixel((80, 45))[2], 245)
        self.assertGreater(min(bitmaps[1].getpixel((5, 45))), 245)
        if find_tool(["ffmpeg"]):
            # Independent SWF demuxer and MJPEG decoder, not our writer.
            frames = self.root / "decoded-%02d.png"
            run_cmd([find_tool(["ffmpeg"]), "-v", "error", "-i", str(result.files[0]),
                     "-fps_mode", "passthrough", str(frames)])
            decoded = sorted(self.root.glob("decoded-*.png"))
            self.assertEqual(len(decoded), 2)
            with Image.open(decoded[1]) as image:
                self.assertGreater(image.getpixel((80, 45))[2], 245)
        with self.assertRaisesRegex(ValueError, "65535"):
            run(Job("pdf-to-swf", {"file": str(source), "interval": "3600"}, self.root / "long"))

    def test_native_pe_and_embedded_images_music_roundtrip(self):
        try:
            template = slideshow_native.player_template()
        except RuntimeError:
            self.skipTest("Native slideshow player not staged")
        first, second = self.root / "红.png", self.root / "透明.png"
        Image.new("RGB", (100, 60), "red").save(first)
        Image.new("RGBA", (40, 60), (0, 0, 255, 128)).save(second)
        music = self.root / "music.wav"
        with wave.open(str(music), "wb") as audio:
            audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(8000)
            audio.writeframes(b"\0\0" * 2000)
        opts = {"files": str(first) + "|" + str(second), "title": "测试幻灯片", "interval": ".5",
                "transition": "slide-left", "transition-duration": ".2"}
        if find_tool(["ffmpeg"]):
            opts["music"] = str(music)
        for fmt in ("exe", "scr"):
            result = run(Job("slideshow", dict(opts, format=fmt), self.root / fmt))
            with zipfile.ZipFile(result.files[1]) as source:
                self.assertIsNone(source.testzip())
                self.assertIn("packaging/windows/slideshow_player.cpp", source.namelist())
                self.assertIn("licenses/GCC-RUNTIME-EXCEPTION", source.namelist())
            data = result.files[0].read_bytes()
            pe_offset = struct.unpack_from("<I", data, 0x3c)[0]
            self.assertEqual(data[pe_offset:pe_offset+4], b"PE\0\0")
            self.assertEqual(struct.unpack_from("<H", data, pe_offset+4)[0], 0x8664)
            self.assertEqual(data[-16:-8], PLAYER_FORMAT)
            size = struct.unpack_from("<Q", data, len(data)-8)[0]
            start = len(data)-16-size
            self.assertEqual(data[:start], template.read_bytes())
            count, interval, title_size, audio_size, effect, transition, flags = struct.unpack_from("<IIIIIII", data, start)
            self.assertEqual((count, interval), (2, 500))
            self.assertEqual((effect, transition), (4, 200))
            self.assertEqual(flags, 3)
            self.assertEqual(struct.unpack_from("<6I", data, start + 28),
                             (0xff000000, 0xff000000, 0, 7, 0, 0))
            offset = start + 52
            self.assertEqual(data[offset:offset+title_size].decode("utf-8"), "测试幻灯片")
            offset += title_size
            if "music" in opts:
                with wave.open(io.BytesIO(data[offset:offset+audio_size])) as audio:
                    self.assertEqual((audio.getnchannels(), audio.getframerate()), (2, 44100))
                    self.assertGreater(audio.getnframes(), 10000)
            offset += audio_size
            pictures = []
            for _ in range(count):
                hold, fx, ms, mode, step, delay, exact, n = struct.unpack_from("<8I", data, offset); offset += 32
                self.assertEqual((mode, step, delay, exact), (0, 3, 30, 1))
                self.assertEqual((hold, fx, ms), (500, 4, 200))
                pictures.append(Image.open(io.BytesIO(data[offset:offset+n])).copy())
                offset += n
            self.assertEqual(offset, len(data)-16)
            self.assertEqual(pictures[0].getpixel((10,10)), (255,0,0,255))
            self.assertEqual(pictures[1].getpixel((10,10)), (0,0,255,128))
        # Cancellation cannot leave a partial executable exposed as a finished file.
        import threading
        cancel = threading.Event(); cancel.set()
        from officertools.engine.common import Cancelled
        with self.assertRaises(Cancelled):
            run(Job("slideshow", dict(opts, format="exe"), self.root / "cancelled", cancel=cancel))
        self.assertEqual(list((self.root / "cancelled").iterdir()), [])

    @unittest.skipUnless(find_tool(["tesseract"]), "Tesseract not installed")
    def test_qwen_hybrid_uses_actual_ocr_coordinates_and_distinct_transcript(self):
        image = self.root / "words.png"
        canvas = Image.new("RGB", (900, 400), "white")
        draw = ImageDraw.Draw(canvas)
        from officertools.engine.pdf import _cjk_font
        draw.text((100, 180), "OFFLINE OCR 123456", font=_cjk_font(44), fill="black")
        canvas.save(image)
        opts = {"engine": "qwen", "lang": "auto", "layout-lang": "eng",
                "qwen-layer": "tesseract", "output": "both", "psm": "6"}
        with patch("officertools.engine.vlm.Recognizer") as recognizer:
            recognizer.return_value.__enter__.return_value.transcribe.return_value = "Separate Qwen text"
            result = ocr.recognize(Job("ocr-image", opts, self.root / "hybrid"),
                                   [(image, "sample")], self.root, selected="qwen")
        self.assertIn("Separate Qwen text", result.files[0].read_text())
        self.assertIn("独立识别", result.message)
        with fitz.open(result.files[1]) as doc:
            words = doc[0].get_text("words")
            offline = next(word for word in words if word[4] == "OFFLINE")
            self.assertGreater(offline[1], 35)  # Actual input y=180, PDF scale=72/300.
            self.assertLess(offline[1], 60)
            self.assertNotIn("Separate Qwen", doc[0].get_text())
        with patch("officertools.engine.ocr.engine", side_effect=ocr.MissingLanguage("missing")):
            with self.assertRaisesRegex(ocr.MissingLanguage, "定位模式"):
                ocr.recognize(Job("ocr-image", opts, self.root / "missing"), [], self.root, selected="qwen")


if __name__ == "__main__":
    unittest.main()
