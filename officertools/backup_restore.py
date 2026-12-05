"""Shared recovery dialog for reviewed duplicate files and photos."""
import json
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk

from officertools.engine.duplicate_cleanup import restore


def open_restore_dialog(parent, backup, on_restored=lambda: None):
    window = tk.Toplevel(parent)
    window.title("恢复备份")
    window.geometry("850x380")
    tree = ttk.Treeview(window, columns=("path", "state"), show="headings", selectmode="extended")
    for key, title, width in (("path", "原始路径", 640), ("state", "状态", 100)):
        tree.heading(key, text=title)
        tree.column(key, width=width)
    tree.pack(fill="both", expand=True, padx=10, pady=10)
    records = {}
    states = {"moving": "移动未完成", "quarantined": "已备份"}
    for manifest in sorted(Path(backup).glob("*/manifest.json")):
        try:
            data = json.loads(manifest.read_text("utf-8"))
            if data.get("state") != "restored":
                key = str(len(records))
                records[key] = manifest
                tree.insert("", "end", iid=key, values=(data.get("original"),
                            states.get(data.get("state"), data.get("state"))))
        except (OSError, ValueError):
            continue

    def recover():
        for key in tree.selection():
            try:
                restore(records[key])
                tree.delete(key)
            except (OSError, ValueError) as exc:
                messagebox.showerror("恢复失败", str(exc), parent=window)
        on_restored()

    ttk.Button(window, text="恢复选中项到原路径", command=recover).pack(pady=10)
    return window
