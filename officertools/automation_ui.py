"""GUI entry points for the shared folder automation queue."""
import json
from pathlib import Path
import queue
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from officertools.catalog import BY_ID
from officertools.engine.automation import AUTOMATABLE, BATCH_TOOLS, AutomationQueue
from officertools.engine.common import open_folder
from officertools.state import state_dir


def app_queue(app):
    if not hasattr(app, "automation"):
        app.automation_events = queue.Queue()
        app.automation = AutomationQueue(state_dir() / "automation.sqlite3", app.automation_events.put)
        app.root.bind("<Destroy>", lambda e: app.automation.stop() if e.widget == app.root else None, add="+")
    return app.automation


def save_rule(host):
    engine = app_queue(host.app)
    dialog = tk.Toplevel(host.win)
    dialog.title("保存目录自动化规则")
    dialog.transient(host.win)
    dialog.grab_set()
    frame = ttk.Frame(dialog, padding=16)
    frame.pack(fill="both", expand=True)
    ttk.Label(frame, text="沿用当前工具参数。支持单文件处理，组合工具可按文件夹或整个目录组批。").pack(anchor="w", pady=(0, 10))
    values = {}
    patterns = ("*.pdf;*.tif;*.tiff" if host.tool.id in ("pdf-deskew", "pdf-bw")
                else "*.pdf" if host.tool.id.startswith("pdf-") or host.tool.id == "ocr-pdf"
                else "*.zip" if host.tool.id == "unzip-batch"
                else "*.png;*.jpg;*.jpeg;*.tif;*.tiff;*.webp" if host.tool.category == "图片"
                else "*")
    for key, label, default in (
        ("name", "规则名称", host.tool.name),
        ("source", "监控来源目录", ""),
        ("target", "输出目录", str(host.outdir())),
        ("patterns", "文件名规则（分号分隔，含子目录）", patterns),
    ):
        ttk.Label(frame, text=label).pack(anchor="w", pady=(8, 3))
        row = ttk.Frame(frame)
        row.pack(fill="x")
        values[key] = tk.StringVar(master=dialog, value=default)
        ttk.Entry(row, textvariable=values[key], width=60).pack(side="left", fill="x", expand=True)
        if key in ("source", "target"):
            def browse(var=values[key]):
                selected = filedialog.askdirectory(parent=dialog)
                if selected:
                    var.set(selected)
            ttk.Button(row, text="浏览", command=browse).pack(side="left", padx=(5, 0))

    group_modes = {"每个文件单独处理": "single"}
    if host.tool.id in BATCH_TOOLS:
        group_modes.update({"同一文件夹合并一组": "folder", "所有匹配文件合并一组": "all"})
    ttk.Label(frame, text="处理分组（组内按文件名自然顺序，例如 2 在 10 前）").pack(anchor="w", pady=(8, 3))
    grouping = tk.StringVar(master=dialog, value=list(group_modes)[-1] if host.tool.id in ("pdf-merge", "img-splice", "slideshow", "tiff-merge") else list(group_modes)[0])
    ttk.Combobox(frame, textvariable=grouping, values=list(group_modes), state="readonly").pack(fill="x")
    ttk.Label(frame, text="组批等待文件列表稳定的秒数").pack(anchor="w", pady=(8, 3))
    quiet = tk.StringVar(master=dialog, value="3")
    ttk.Entry(frame, textvariable=quiet).pack(fill="x")

    def save():
        try:
            options = dict(host.values(), **{"queue-group": group_modes[grouping.get()], "queue-settle": quiet.get()})
            engine.add_rule(values["name"].get(), host.tool.id, values["source"].get(),
                            values["target"].get(), values["patterns"].get(), options)
        except (ValueError, OSError) as exc:
            messagebox.showerror("目录规则", str(exc), parent=dialog)
            return
        dialog.destroy()
        host.write("规则已保存。打开「目录自动化」，点击「开始/继续」即可执行。")
        from officertools.ui import ToolWindow
        ToolWindow(host.app, BY_ID["folder-automation"])

    ttk.Button(frame, text="保存并打开目录自动化", command=save).pack(anchor="e", pady=(16, 0))
    return dialog


class AutomationPanel:
    def __init__(self, host, parent):
        self.host = host
        self.engine = app_queue(host.app)
        self.parent = parent
        self.status = tk.StringVar(master=parent, value="已停止。点击开始后监控目录并执行队列。")
        ttk.Label(parent, textvariable=self.status, wraplength=650).pack(fill="x", pady=6)
        ttk.Label(parent, text="关闭本窗口后继续运行；退出程序时停止，未完成任务下次可恢复。").pack(anchor="w")
        bar = ttk.Frame(parent)
        bar.pack(fill="x", pady=8)
        for text, callback in (("开始/继续", self.start), ("暂停", self.pause),
                               ("停止", self.engine.stop)):
            ttk.Button(bar, text=text, command=callback).pack(side="left", padx=3)
        tools = sorted((BY_ID[key] for key in AUTOMATABLE), key=lambda tool: (tool.category, tool.name))
        self.tool_ids = {tool.name: tool.id for tool in tools}
        choices = ttk.Frame(parent)
        choices.pack(fill="x", pady=6)
        self.tool_name = tk.StringVar(master=parent, value=tools[0].name)
        ttk.Combobox(choices, textvariable=self.tool_name, values=list(self.tool_ids), state="readonly",
                     width=30).pack(side="left")
        ttk.Button(choices, text="设置工具参数 / 新建规则", command=self.new_rule).pack(side="left", padx=5)
        self.rules = ttk.Treeview(parent, columns=("name", "tool", "state", "patterns"), show="headings", height=4)
        for key, text, width in (("name", "规则", 160), ("tool", "工具", 150),
                                  ("state", "状态", 65), ("patterns", "文件名规则", 200)):
            self.rules.heading(key, text=text)
            self.rules.column(key, width=width)
        self.rules.pack(fill="x")
        rule_actions = ttk.Frame(parent)
        rule_actions.pack(fill="x", pady=5)
        ttk.Button(rule_actions, text="启用/停用选中规则", command=self.toggle_rule).pack(side="left")
        ttk.Button(rule_actions, text="查看规则与参数", command=self.show_rule).pack(side="left", padx=5)
        box = ttk.Frame(parent)
        box.pack(fill="x", pady=(8, 0))
        self.jobs = ttk.Treeview(box, columns=("rule", "path", "state", "detail"), show="headings", height=8)
        for key, text, width in (("rule", "规则", 120), ("path", "输入文件", 180),
                                  ("state", "状态", 65), ("detail", "结果", 290)):
            self.jobs.heading(key, text=text)
            self.jobs.column(key, width=width)
        scrollbar = ttk.Scrollbar(box, orient="vertical", command=self.jobs.yview)
        self.jobs.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.jobs.pack(fill="x", expand=True)
        actions = ttk.Frame(parent)
        actions.pack(fill="x", pady=6)
        for text, callback in (("重试选中失败项", self.retry_selected),
                               ("重试全部失败项", lambda: self.engine.retry()),
                               ("打开选中输出", self.open_output),
                               ("查看完整结果", self.show_job)):
            ttk.Button(actions, text=text, command=callback).pack(side="left", padx=3)
        self.refresh_id = self.host.win.after(0, self._poll)
        self.host.win.bind("<Destroy>", self.destroy, add="+")

    def destroy(self, event):
        if event.widget == self.host.win and self.refresh_id is not None:
            self.host.win.after_cancel(self.refresh_id)
            self.refresh_id = None

    def new_rule(self):
        from officertools.ui import ToolWindow
        window = ToolWindow(self.host.app, BY_ID[self.tool_ids[self.tool_name.get()]])
        window.write("设置需要的处理参数，再点击「保存为目录规则」。输入文件将由监控目录提供。")
        return window

    def start(self):
        self.engine.start()

    def pause(self):
        self.engine.pause.set()

    def toggle_rule(self):
        selected = self.rules.selection()
        if selected:
            rule = next(row for row in self.engine.rules() if str(row["id"]) == selected[0])
            self.engine.enable(rule["id"], not rule["enabled"])

    def retry_selected(self):
        self.engine.retry(self.jobs.selection()) if self.jobs.selection() else None

    def show_text(self, title, text):
        from tkinter.scrolledtext import ScrolledText
        dialog = tk.Toplevel(self.host.win)
        dialog.title(title)
        widget = ScrolledText(dialog, width=85, height=22, wrap="word")
        widget.pack(fill="both", expand=True)
        widget.insert("1.0", text)
        widget.configure(state="disabled")

    def show_rule(self):
        selected = self.rules.selection()
        if not selected:
            return
        rule = next(row for row in self.engine.rules() if str(row["id"]) == selected[0])
        fields = {field.key: field.label for field in BY_ID[rule["tool"]].fields}
        fields.update({"queue-group": "处理分组", "queue-settle": "组批等待秒数"})
        parameters = "\n".join("{}：{}".format(fields.get(key, key), "••••" if "password" in key and value else value)
                               for key, value in json.loads(rule["options"]).items())
        self.show_text(rule["name"], "监控目录：{}\n输出目录：{}\n文件名规则：{}\n\n{}".format(
            rule["source"], rule["target"], rule["patterns"], parameters))

    def selected_job(self):
        selected = self.jobs.selection()
        return next((row for row in self.engine.jobs() if selected and str(row["id"]) == selected[0]), None)

    def show_job(self):
        row = self.selected_job()
        if row:
            self.show_text(row["path"], row["detail"] + "\n\n" + "\n".join(json.loads(row["outputs"])))

    def open_output(self):
        row = self.selected_job()
        if row:
            outputs = [Path(path) for path in json.loads(row["outputs"]) if Path(path).exists()]
            if outputs:
                open_folder(outputs[0] if outputs[0].is_dir() else outputs[0].parent)

    @staticmethod
    def fill(tree, records):
        wanted = set()
        for key, values in records:
            key = str(key)
            wanted.add(key)
            if tree.exists(key):
                tree.item(key, values=values)
            else:
                tree.insert("", "end", iid=key, values=values)
            tree.move(key, "", "end")
        for key in tree.get_children():
            if key not in wanted:
                tree.delete(key)

    def _poll(self):
        # Manual refreshes must not create a second timer that outlives the window.
        self.refresh()
        self.refresh_id = self.host.win.after(600, self._poll)

    def refresh(self):
        states = {"queued": "待处理", "running": "处理中", "done": "已完成",
                  "failed": "失败", "superseded": "已更新"}
        self.fill(self.rules, ((row["id"], (row["name"], BY_ID[row["tool"]].name,
                                            "启用" if row["enabled"] else "停用", row["patterns"]))
                              for row in self.engine.rules()))
        jobs = self.engine.jobs()
        self.fill(self.jobs, ((row["id"], (row["name"], row["path"], states.get(row["status"], row["status"]),
                                          row["detail"])) for row in jobs))
        running = self.engine.thread and self.engine.thread.is_alive()
        prefix = "正在停止" if running and self.engine.cancel.is_set() else "已暂停" if running and self.engine.pause.is_set() else "运行中" if running else "已停止"
        self.status.set("{} · 显示最近 {} 项，失败 {} 项".format(prefix, len(jobs),
                                                           sum(row["status"] == "failed" for row in jobs)))
        while not self.host.app.automation_events.empty():
            self.host.write(self.host.app.automation_events.get_nowait())
