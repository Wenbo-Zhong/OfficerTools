"""Use running parent/child processes to verify pause, resume and cancellation."""
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from officertools.engine import common
from officertools.engine.process_control import PosixProcessTree


class ProcessControlTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "darwin", "Darwin zombie-group signaling")
    def test_signal_reaps_exited_zombie_leader_without_masking_cancellation(self):
        process = subprocess.Popen([sys.executable, "-c", "pass"],
                                   **PosixProcessTree.spawn_options)
        controller = PosixProcessTree(process)
        try:
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                state = subprocess.run(["ps", "-p", str(process.pid), "-o", "stat="],
                                       capture_output=True, text=True)
                if state.stdout.strip().startswith("Z"):
                    break
                time.sleep(.02)
            else:
                self.fail("The exited child did not reach zombie state before signaling")
            self.assertIsNone(process.returncode, "The leader must not already be reaped")
            controller.resume()
            self.assertEqual(process.returncode, 0)
            controller.kill()
        finally:
            process.wait(timeout=3)
            controller.close()

    @unittest.skipUnless(common.find_tool(["ffmpeg"]), "FFmpeg unavailable")
    def test_pause_resume_real_ffmpeg_conversion(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            progress = root/"ffmpeg-progress.txt"
            job = common.Job("ffmpeg-test", {}, root)
            job.cooperative_pause = True
            errors = []
            def worker():
                common._current.job = job
                try:
                    common.run_cmd([common.find_tool(["ffmpeg"]), "-nostdin", "-loglevel", "error",
                                    "-re", "-f", "lavfi", "-i", "color=c=red:s=64x64:r=10",
                                    "-t", "3", "-progress", str(progress), "-f", "null", "-"])
                except BaseException as error:
                    errors.append(error)
                finally:
                    del common._current.job
            thread = threading.Thread(target=worker)
            thread.start()
            try:
                deadline = time.monotonic()+4
                while (not progress.exists() or not progress.stat().st_size) and time.monotonic() < deadline:
                    time.sleep(.02)
                self.assertTrue(progress.exists() and progress.stat().st_size > 0)
                job.pause.set()
                time.sleep(.3)
                paused = progress.read_bytes()
                time.sleep(.7)
                self.assertTrue(thread.is_alive())
                self.assertEqual(progress.read_bytes(), paused)
                job.pause.clear()
                thread.join(5)
                self.assertFalse(thread.is_alive())
                self.assertFalse(errors)
                self.assertIn("progress=end", progress.read_text())
            finally:
                job.cancel.set()
                job.pause.clear()
                thread.join(4)

    def test_pause_resume_and_cancel_control_the_owned_process_tree(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            script = root/"worker.py"
            script.write_text(
                "import os,pathlib,subprocess,sys,time\n"
                "root=pathlib.Path(sys.argv[1])\n"
                "if len(sys.argv)==2:\n"
                " subprocess.Popen([sys.executable,__file__,str(root),'child'])\n"
                "name='parent' if len(sys.argv)==2 else 'child'\n"
                "(root/(name+'.pid')).write_text(str(os.getpid()))\n"
                "while True:\n"
                " with (root/name).open('a') as stream: stream.write('tick\\n')\n"
                " time.sleep(.02)\n", encoding="utf-8")
            job = common.Job("process-test", {}, root)
            job.cooperative_pause = True
            errors, finished = [], threading.Event()
            def worker():
                common._current.job = job
                try:
                    common.run_cmd([sys.executable, str(script), str(root)])
                except BaseException as error:
                    errors.append(error)
                finally:
                    del common._current.job
                    finished.set()
            thread = threading.Thread(target=worker)
            thread.start()
            def sizes():
                return tuple((root/name).stat().st_size if (root/name).is_file() else 0
                             for name in ("parent", "child"))
            child = None
            try:
                deadline = time.monotonic()+3
                while min(sizes()) < 20 and time.monotonic() < deadline:
                    time.sleep(.02)
                self.assertGreaterEqual(min(sizes()), 20)
                if os.name == "nt":
                    import _winapi
                    # Keep a handle to the live child. After job cancellation its
                    # PID may no longer exist or may belong to another process.
                    child = _winapi.OpenProcess(_winapi.SYNCHRONIZE, False, int((root/"child.pid").read_text()))
                job.pause.set()
                time.sleep(.35)
                paused = sizes()
                time.sleep(.2)
                self.assertEqual(sizes(), paused, "暂停后父进程或子进程仍在写入")
                job.pause.clear()
                deadline = time.monotonic()+2
                while min(a-b for a, b in zip(sizes(), paused)) < 10 and time.monotonic() < deadline:
                    time.sleep(.02)
                self.assertTrue(all(a > b for a, b in zip(sizes(), paused)))
                # Cancelling a suspended process must not strand its child.
                job.pause.set()
                time.sleep(.3)
                job.cancel.set()
                self.assertTrue(finished.wait(3))
                self.assertEqual(len(errors), 1)
                self.assertIsInstance(errors[0], common.Cancelled)
                stopped = sizes()
                time.sleep(.15)
                self.assertEqual(sizes(), stopped, "取消后子进程仍在写入")
                if child is not None:
                    self.assertEqual(_winapi.WaitForSingleObject(child, 1000), _winapi.WAIT_OBJECT_0)
            finally:
                job.cancel.set()
                job.pause.clear()
                thread.join(4)
                if child is not None:
                    _winapi.CloseHandle(child)
                if os.name != "nt" and (root/"child.pid").is_file():
                    try:
                        os.kill(int((root/"child.pid").read_text()), signal.SIGTERM)
                    except ProcessLookupError:
                        pass


if __name__ == "__main__":
    unittest.main()
