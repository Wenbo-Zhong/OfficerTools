"""Aligned line-by-line text comparison."""
from difflib import SequenceMatcher
from itertools import zip_longest
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, ttk

from officertools.engine.common import Job
from officertools.engine.files import comparison_lines


def show_comparison(parent, options):
    try:
        left, right = comparison_lines(Job("textdiff", options, Path(".")))
    except OSError as exc:
        messagebox.showerror("读取文本失败", str(exc), parent=parent)
        return
    window = tk.Toplevel(parent)
    window.title("并排文本比较")
    window.geometry("960x620")
    body = ttk.Frame(window, padding=8)
    body.pack(fill="both", expand=True)
    body.rowconfigure(1, weight=1)
    panes = []
    for column, side in enumerate(("a", "b")):
        body.columnconfigure(column, weight=1, uniform="comparison")
        name = options.get("file-" + side, "")
        ttk.Label(body, text=Path(name).name if name else side.upper()).grid(row=0, column=column, sticky="w")
        pane = tk.Text(body, wrap="none", width=1)
        pane.grid(row=1, column=column, sticky="nsew", padx=2)
        horizontal = ttk.Scrollbar(body, orient="horizontal", command=pane.xview)
        horizontal.grid(row=2, column=column, sticky="ew")
        pane.configure(xscrollcommand=horizontal.set)
        panes.append(pane)
    panes[0].tag_configure("changed", background="#ffe1e1", foreground="#482227")
    panes[1].tag_configure("changed", background="#def4e6", foreground="#173927")
    for kind, a0, a1, b0, b1 in SequenceMatcher(None, left, right).get_opcodes():
        tag = "changed" if kind != "equal" else ""
        for a, b in zip_longest(left[a0:a1], right[b0:b1], fillvalue=""):
            panes[0].insert("end", a + "\n", tag)
            panes[1].insert("end", b + "\n", tag)

    def scroll_both(*args):
        for pane in panes:
            pane.yview(*args)

    scrollbar = ttk.Scrollbar(body, orient="vertical", command=scroll_both)
    scrollbar.grid(row=1, column=2, sticky="ns")
    for pane, peer in zip(panes, reversed(panes)):
        def sync(first, last, other=peer):
            scrollbar.set(first, last)
            if abs(other.yview()[0] - float(first)) > 1e-8:
                other.yview_moveto(first)
        pane.configure(yscrollcommand=sync, state="disabled")
