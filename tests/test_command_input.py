"""Exercise streaming commands with real pipes, failures and an owned child."""
import hashlib
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from officertools.engine import common


class CommandInputTests(unittest.TestCase):
    def test_binary_chunks_and_simultaneous_large_output(self):
        chunks = [bytes(range(256)) * 128 for _ in range(20)]
        script = (
            "import hashlib,sys\n"
            "sys.stdout.reconfigure(encoding='utf-8', newline='\\n')\n"
            "h=hashlib.sha256();n=0\n"
            "while True:\n"
            " b=sys.stdin.buffer.read(32768)\n"
            " if not b:break\n"
            " h.update(b);n+=len(b)\n"
            " sys.stdout.write('x'*32768);sys.stdout.flush()\n"
            "print('\\n完成',n,h.hexdigest())\n"
        )
        output = common.run_cmd([sys.executable, "-c", script], input_chunks=iter(chunks))
        self.assertTrue(output.endswith("完成 {} {}\n".format(
            sum(map(len, chunks)), hashlib.sha256(b"".join(chunks)).hexdigest())))

    def test_producer_error_kills_consumer_and_preserves_original_exception(self):
        def broken():
            yield b"one frame"
            raise ValueError("source image failed")
        started = time.monotonic()
        with self.assertRaisesRegex(ValueError, "source image failed"):
            common.run_cmd([sys.executable, "-c",
                            "import sys,time;sys.stdin.buffer.read();time.sleep(30)"],
                           input_chunks=broken())
        self.assertLess(time.monotonic() - started, 3)

    def test_encoder_exit_preserves_its_error_and_successful_early_exit_is_rejected(self):
        for status in (0, 7):
            with self.subTest(status=status):
                def chunks():
                    for _ in range(100):
                        yield bytes(1024 * 1024)
                with self.assertRaises(RuntimeError) as caught:
                    common.run_cmd([sys.executable, "-c",
                                    "import sys;print('encoder closed');sys.exit({})".format(status)],
                                   input_chunks=chunks())
                self.assertIn("encoder closed", str(caught.exception))

    def test_pause_resume_cancel_streaming_parent_and_child(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            script = root / "consumer.py"
            script.write_text(
                "import pathlib,subprocess,sys,time\n"
                "root=pathlib.Path(sys.argv[1]);child=len(sys.argv)>2\n"
                "if not child:subprocess.Popen([sys.executable,__file__,str(root),'child'])\n"
                "path=root/('child' if child else 'parent')\n"
                "while True:\n"
                " if not child and not sys.stdin.buffer.read(4096):break\n"
                " with path.open('a') as f:f.write('tick\\n')\n"
                " time.sleep(.02)\n")
            job = common.Job("stream-test", {}, root)
            job.cooperative_pause = True
            errors, generated = [], []

            def chunks():
                while True:
                    generated.append(1)
                    yield bytes(4096)

            def worker():
                common._current.job = job
                try:
                    common.run_cmd([sys.executable, str(script), str(root)], input_chunks=chunks())
                except BaseException as error:
                    errors.append(error)
                finally:
                    del common._current.job

            def state():
                return tuple((root / name).stat().st_size if (root / name).exists() else 0
                             for name in ("parent", "child")) + (len(generated),)

            thread = threading.Thread(target=worker)
            thread.start()
            try:
                deadline = time.monotonic() + 3
                while min(state()[:2]) < 20 and time.monotonic() < deadline:
                    time.sleep(.02)
                self.assertGreaterEqual(min(state()[:2]), 20)
                job.pause.set()
                time.sleep(.35)
                paused = state()
                time.sleep(.2)
                self.assertEqual(state(), paused)
                job.pause.clear()
                deadline = time.monotonic() + 2
                while not all(a > b for a, b in zip(state(), paused)) and time.monotonic() < deadline:
                    time.sleep(.02)
                self.assertTrue(all(a > b for a, b in zip(state(), paused)))
                job.pause.set()
                time.sleep(.3)
                job.cancel.set()
                thread.join(3)
                self.assertFalse(thread.is_alive())
                self.assertEqual(len(errors), 1)
                self.assertIsInstance(errors[0], common.Cancelled)
                final = state()
                time.sleep(.15)
                self.assertEqual(state(), final)
                self.assertFalse(any(t.name == "conversion-input" for t in threading.enumerate()))
            finally:
                job.cancel.set()
                job.pause.clear()
                thread.join(4)
