"""TaskActions for shared tool windows."""
from __future__ import annotations

import queue
import sys
import threading
import tkinter as tk
from officertools.engine.common import Job
from officertools.engine.dispatch import run

class TaskActions:
    def cancel_window_job(self, event):
        if event.widget == self.win:
            self.cancel_event.set()
            if self._poll_id is not None:
                self.win.after_cancel(self._poll_id)
                self._poll_id = None
            self.app.tool_windows.discard(self)

    def close_window(self, close):
        if self.worker and self.worker.is_alive() and self.tool.id in (
                "screen-record", "gif-record", "voice-record", "autocopy"):
            self.cancel_event.set()
            self.write("正在保存输出，请稍候。")
            self.win.after(100, lambda: self.close_window_when_idle(close))
        else:
            close()

    def close_window_when_idle(self, close):
        if self.worker and self.worker.is_alive():
            self.win.after(100, lambda: self.close_window_when_idle(close))
        else:
            close()

    def toggle_pause(self):
        job = self.active_job
        if job is None or job.cancel.is_set() or str(self.pause_button["state"]) == "disabled":
            return
        if job.pause.is_set():
            job.pause.clear()
            self.pause_button.configure(text="暂停")
            self.write("已继续。")
            if self.pointer_highlight:
                self.pointer_highlight.window.deiconify()
        else:
            job.pause.set()
            self.pause_button.configure(text="继续")
            self.write("正在暂停。")
            if self.pointer_highlight:
                self.pointer_highlight.window.withdraw()

    def finish_task_controls(self):
        self.active_job = None
        if hasattr(self, "pause_button"):
            self.pause_button.configure(state="disabled", text="暂停")
        if self.record_hotkeys:
            self.cancel_event.set()
            self.record_hotkeys.join(timeout=.2)
            self.record_hotkeys = None
        if self.pointer_highlight:
            self.pointer_highlight.close()
            self.pointer_highlight = None

    def execute(self):
        # A finished worker can still have pending log batches and a result.
        if self.active_job is not None or (self.worker and self.worker.is_alive()):
            self.write("正在处理，请等待完成或取消。")
            return
        if self._poll_id is not None:
            self.win.after_cancel(self._poll_id)
            self._poll_id = None
        self.log.delete("1.0", "end")
        self.cancel_event.clear()
        job = Job(self.tool.id, self.values(), self.outdir(),
                  progress=lambda value, text: self.events.put(("progress", (value, text))),
                  cancel=self.cancel_event)
        if job.tool in ("screen-record", "gif-record") and sys.platform == "win32":
            job.selected_layout = getattr(self, "selected_layout", None)
        self.active_job = job
        if job.tool == "screen-record" or (job.tool == "autocopy" and job.opt("watch-source")
                                            and not job.flag("watch-preview")):
            self.pause_button.configure(state="normal", text="暂停")
        if job.tool == "screen-record" and sys.platform == "win32":
            from officertools.recording_controls import PointerHighlight, start_hotkeys
            self.record_hotkeys = start_hotkeys(job, self.events)
            if job.flag("highlight-pointer"):
                try:
                    self.pointer_highlight = PointerHighlight(self.win)
                except (OSError, tk.TclError) as exc:
                    self.write("无法显示鼠标高亮：" + str(exc))
        def work():
            try:
                self.events.put(("result", run(job)))
            except Exception as exc:
                self.events.put(("error", str(exc)))
        self.worker = threading.Thread(target=work, daemon=True)
        def start_worker():
            self.worker.start()
            self.poll_task()
        if self.tool.id in ("ocr-screen","screenshot"):
            self.capture_visibility=self.app.root.state()!="withdrawn"
            self.win.withdraw()
            self.app.root.withdraw()
            self.win.after(200,start_worker)
        else:
            start_worker()

    def restore_capture_windows(self):
        if hasattr(self,"capture_visibility"):
            if self.capture_visibility: self.app.root.deiconify()
            self.win.deiconify()
            del self.capture_visibility

    def poll_task(self):
        self._poll_id = None
        if not self.win.winfo_exists():
            self.cancel_event.set()
            return
        # Text.see() can force a layout pass. Keep every line, but scroll
        # once per batch and let Tk handle input between bursts of messages.
        lines = []
        value = None

        def flush():
            nonlocal value
            if value is not None:
                self.progress.configure(value=value)
                value = None
            if lines:
                self.write("\n".join(lines))
                lines.clear()

        for _ in range(256):
            try:
                kind, data = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "progress":
                value = data[0]
                if data[1] == "屏幕截图已完成":
                    self.restore_capture_windows()
                if data[1]:
                    lines.append(data[1])
            elif kind == "notice":
                lines.append(data)
            elif kind == "toggle-pause":
                flush()  # toggle_pause writes its own status line.
                self.toggle_pause()
            else:
                self.finish_task_controls()
                self.restore_capture_windows()
                if kind == "error":
                    lines.append(data)
                else:
                    value = 100
                    lines.append(data.message)
                    lines.extend(map(str, data.files))
        flush()
        if self.worker.is_alive() or not self.events.empty():
            self._poll_id = self.win.after(80 if self.events.empty() else 1, self.poll_task)
