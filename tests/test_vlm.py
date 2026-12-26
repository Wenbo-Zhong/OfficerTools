import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import fitz
from PIL import Image

from officertools.engine import ocr,vlm
from officertools.engine.common import Job,Cancelled


WINDOWS_DEVICES = """Available devices:
  Vulkan0: AMD Radeon(TM) 890M Graphics (48713 MiB, 46278 MiB free)
  Vulkan1: NVIDIA GeForce RTX 4070 Laptop GPU (7948 MiB, 7180 MiB free)
"""


class VlmTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)

    def tearDown(self): self.temp.cleanup()

    def job(self,**opts): return Job("ocr-image",opts,self.root/"out")

    def test_installed_language_stays_on_tesseract(self):
        with patch.object(ocr,"engine",return_value=("tesseract",[])),patch.object(vlm,"model_files") as models:
            self.assertEqual(ocr.select_engine(self.job()),"tesseract")
            models.assert_not_called()

    def test_missing_language_falls_back_but_forced_tesseract_does_not(self):
        with patch.object(ocr,"engine",side_effect=ocr.MissingLanguage("missing")),patch.object(vlm,"model_files"):
            self.assertEqual(ocr.select_engine(self.job(lang="日语")),"qwen")
            with self.assertRaises(ocr.MissingLanguage): ocr.select_engine(self.job(engine="tesseract"))
        with patch.object(ocr,"engine",side_effect=RuntimeError("bad setting")),patch.object(vlm,"model_files") as models:
            with self.assertRaisesRegex(RuntimeError,"bad setting"):ocr.select_engine(self.job())
            models.assert_not_called()

    def test_language_aliases_and_content_parts(self):
        self.assertEqual(ocr.language(self.job(lang="日语+en")),"jpn+eng")
        self.assertEqual(ocr.language(self.job(lang="自动识别")),"auto")
        self.assertEqual(vlm.response_text([{"type":"reasoning","text":"skip"},{"type":"text","text":"日本語"}]),"日本語")
        self.assertEqual(vlm.response_text("hello"),"hello")
        self.assertEqual(vlm.response_text(None),"")

    def test_gpu_failure_retries_cpu_and_reuses_it_for_next_page(self):
        sessions=[]
        class FakeSession:
            def __init__(self,job,backend):self.backend=backend;self.closed=False;sessions.append(self)
            def start(self):
                if self.backend=="vulkan":raise RuntimeError("no GPU")
            def transcribe(self,path,language):return "日本語"
            def close(self):self.closed=True
        with patch.object(vlm,"model_files"),patch.object(vlm,"Session",FakeSession),patch.object(vlm,"backend_order",return_value=["vulkan","cpu"]):
            with vlm.Recognizer(self.job()) as recognizer:
                self.assertEqual(recognizer.transcribe(self.root/"page.png","jpn"),"日本語")
                self.assertEqual(recognizer.transcribe(self.root/"page2.png","jpn"),"日本語")
            self.assertEqual([s.backend for s in sessions],["vulkan","cpu"])
            self.assertTrue(all(s.closed for s in sessions))

    def test_device_selection_ignores_shared_memory_size_and_other_backends(self):
        self.assertEqual(vlm.select_device("vulkan", WINDOWS_DEVICES),
                         ("Vulkan1", "NVIDIA GeForce RTX 4070 Laptop GPU"))
        for card in ("AMD Radeon RX 7800 XT", "Intel(R) Arc(TM) A770 Graphics"):
            listing = "Vulkan0: Intel(R) Arc(TM) Graphics\r\n  Vulkan1: "+card
            self.assertEqual(vlm.select_device("vulkan", listing), ("Vulkan1", card))
        self.assertEqual(vlm.select_device("vulkan", "Vulkan0: AMD Radeon(TM) 890M Graphics"),
                         ("Vulkan0", "AMD Radeon(TM) 890M Graphics"))
        self.assertEqual(vlm.select_device("metal", WINDOWS_DEVICES+"MTL0: Apple M3"),
                         ("MTL0", "Apple M3"))
        self.assertEqual(vlm.select_device("opencl", "OpenCL0: Intel Iris Xe"),
                         ("OpenCL0", "Intel Iris Xe"))
        with self.assertRaisesRegex(RuntimeError, "未检测到"):
            vlm.select_device("vulkan", "Available devices:\n  (none)\n")

    def test_session_pins_both_gpu_devices_and_cpu_does_not_probe(self):
        for backend in ("vulkan", "cpu"):
            with self.subTest(backend=backend):
                exe = self.root/"vendor/llama.cpp"/backend/("llama-server.exe" if os.name=="nt" else "llama-server")
                exe.parent.mkdir(parents=True)
                exe.touch()
                session = vlm.Session(self.job(), backend)
                with patch.object(vlm, "model_files", return_value=(self.root, "model", "visual")), \
                        patch.object(vlm.subprocess, "run") as probe, \
                        patch.object(vlm.subprocess, "Popen") as launch, \
                        patch.object(session.opener, "open") as ready:
                    ready.return_value.__enter__.return_value.status = 200
                    launch.return_value.poll.return_value = None
                    probe.return_value.stdout = WINDOWS_DEVICES
                    probe.return_value.returncode = 0
                    try:
                        session.start()
                    finally:
                        session.close()
                    args = launch.call_args.args[0]
                    option = lambda name: args[args.index(name)+1]
                    if backend == "vulkan":
                        self.assertEqual(probe.call_args.args[0], [str(exe), "--list-devices"])
                        self.assertEqual(option("--device"), "Vulkan1")
                        self.assertEqual(option("--mmproj-device"), "Vulkan1")
                        self.assertEqual(option("--gpu-layers"), "99")
                    else:
                        probe.assert_not_called()
                        self.assertEqual(option("--device"), "none")
                        self.assertEqual(option("--gpu-layers"), "0")
                        self.assertIn("--no-mmproj-offload", args)
                        self.assertIn("--no-op-offload", args)

    def test_final_message_reports_successful_devices_and_safe_page_fallback(self):
        sessions = []
        class Session:
            def __init__(self, job, backend):
                self.backend = backend
                self.device = vlm.select_device("vulkan", WINDOWS_DEVICES) if backend=="vulkan" else None
                sessions.append(backend)
            def start(self):
                pass
            def close(self):
                pass
            def transcribe(self, path, language):
                if path.name=="second.png" and self.backend=="vulkan":
                    raise RuntimeError("--api-key synthetic-private-key")
                return "正文"
        inputs = [(self.root/(name+".png"), name) for name in ("first", "second", "third")]
        job = self.job(backend="auto", output="text")
        updates = []
        job.progress = lambda _, message: updates.append(message)
        with patch.object(vlm, "model_files"), patch.object(vlm, "Session", Session), \
                patch.object(vlm, "backend_order", return_value=["vulkan", "cpu"]):
            result = ocr.recognize(job, inputs, self.root, selected="qwen")
        self.assertEqual(sessions, ["vulkan", "cpu"])
        self.assertIn("Vulkan1 · NVIDIA GeForce RTX 4070 Laptop GPU", result.message)
        self.assertIn("Vulkan 识别失败，已回退到 CPU", result.message)
        self.assertNotIn("synthetic-private-key", result.message+"".join(updates))
        self.assertEqual(result.files[0].read_text("utf-8"),
                         "===== first =====\n正文\n\n===== second =====\n正文\n\n===== third =====\n正文")

    def test_no_gpu_auto_falls_back_but_explicit_gpu_raises(self):
        with patch.object(vlm, "model_files"), patch.object(vlm, "Session") as factory, \
                patch.object(vlm, "backend_order", return_value=["vulkan", "cpu"]), \
                patch.object(vlm, "platform_profile", return_value=vlm.platform_profile("win32")):
            factory.return_value.device = None
            factory.return_value.start.side_effect = [
                vlm._BackendUnavailable("未检测到可用的 Vulkan 设备", "PRIVATE"), None,
                vlm._BackendUnavailable("未检测到可用的 Vulkan 设备")]
            factory.return_value.transcribe.return_value = "识别"
            with vlm.Recognizer(self.job()) as recognizer:
                self.assertEqual(recognizer.transcribe("image", "auto"), "识别")
                self.assertIn("Qwen 推理使用 CPU", recognizer.runtime_summary)
                self.assertIn("未检测到可用的 Vulkan 设备", recognizer.runtime_summary)
                self.assertNotIn("PRIVATE", recognizer.runtime_summary)
            with vlm.Recognizer(self.job(backend="vulkan")) as forced:
                with self.assertRaisesRegex(RuntimeError, "未检测到"):
                    forced.transcribe("image", "auto")
            self.assertEqual([call.args[1] for call in factory.call_args_list], ["vulkan", "cpu", "vulkan"])

    def test_cancellation_does_not_retry_another_backend(self):
        sessions=[]
        class FakeSession:
            def __init__(self,job,backend):self.backend=backend;self.closed=False;sessions.append(self)
            def start(self):raise Cancelled("cancel")
            def close(self):self.closed=True
        with patch.object(vlm,"model_files"),patch.object(vlm,"Session",FakeSession):
            with self.assertRaises(Cancelled):
                with vlm.Recognizer(self.job()) as recognizer:recognizer.transcribe(self.root/"page.png","auto")
            self.assertEqual(len(sessions),1)
            self.assertTrue(sessions[0].closed)

    def test_searchable_pdf_keeps_image_and_unicode(self):
        image=self.root/"page.png"
        Image.new("RGB",(600,300),"#eeccaa").save(image)
        dest=self.root/"result.pdf"
        ocr.qwen_pdf(image,dest,150,"日本語のテスト\nПривет мир\n12345")
        with fitz.open(str(dest)) as doc:
            self.assertEqual(len(doc),1)
            text=doc[0].get_text()
            self.assertIn("日本語",text)
            self.assertIn("Привет",text)
            self.assertIn("12345",text)
            pix=doc[0].get_pixmap()
            self.assertEqual(pix.pixel(100,100),(238,204,170))

    def test_qwen_rejects_unreliable_word_position_exports(self):
        with self.assertRaisesRegex(RuntimeError,"逐字坐标"):
            ocr.recognize(self.job(output="tsv", **{"qwen-layer": "approximate"}),[],self.root,selected="qwen")


if __name__=="__main__":unittest.main()
