"""Application launcher and tool catalog."""
from __future__ import annotations

import tkinter as tk
from officertools.catalog import BY_ID, CATEGORIES, TOOLS, Tool
from officertools.dpi import apply_tk_scaling
from officertools.engine.common import open_folder
from officertools.icons import navigation_icon
from officertools.theme import palette, system_theme
from officertools.paths import application_root
from officertools.platform_support import platform_profile
from officertools.state import load_state, save_state
from . import theme
from .theme import ThemeSupport
from .tool_window import ToolWindow
from .widgets import ScrollArea, install_wheel, pill
from .surfaces import RoundedSurface
from .catalog_grid import CatalogPage
from .catalog_motion import CatalogMotion


class App(ThemeSupport):
    def __init__(self, root, initial=None):
        self.root = root
        self.theme = system_theme()
        theme.set_theme(self.theme)
        self.colors = palette(self.theme)
        self.dpi = apply_tk_scaling(root)
        self.scale = self.dpi / 96.0
        self.state = load_state()
        self.tool_windows = set()
        self._closing = False
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.category = tk.StringVar(master=root, value="全部")
        self.query = tk.StringVar(master=root)
        root.title("OfficerTools")
        root.configure(bg=theme.PAGE)
        root.geometry(self._geo(1180, 760))
        root.minsize(self.px(920), self.px(600))
        self._fonts()
        self._style_ttk()
        install_wheel(root)
        self.bucket = "全部"
        self._cols = 0
        self._refresh_job = None
        self._theme_job = self.root.after(3000, self._watch_theme)
        self.root.bind("<Destroy>", self._on_destroy, add="+")
        if initial:
            root.withdraw()
            window = ToolWindow(self, BY_ID[initial])
            window.win.protocol("WM_DELETE_WINDOW", self.close)
            return
        self._build()

    def close(self):
        if self._closing:
            return
        self._closing = True
        for window in tuple(self.tool_windows):
            window.cancel_event.set()
            if window.worker and window.worker.is_alive():
                window.write("正在停止并保存输出，请稍候。")
        self._close_when_idle()

    def _close_when_idle(self):
        if any(window.worker and window.worker.is_alive() for window in self.tool_windows):
            self.root.after(100, self._close_when_idle)
        else:
            self.root.destroy()

    def px(self, value):
        return max(1, int(round(value * self.scale)))

    def _geo(self, w, h):
        return "{}x{}".format(self.px(w), self.px(h))

    def _build(self):
        side = tk.Frame(self.root, bg=theme.SIDE, width=self.px(224))
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        tk.Label(side, text="OfficerTools", font=self.font_card, bg=theme.SIDE, fg=theme.SIDE_TITLE).pack(anchor="w", padx=self.px(24), pady=(self.px(28), 0))
        tk.Label(side, text="你的文件工作台", font=self.font_small, bg=theme.SIDE, fg=theme.SIDE_MUTED).pack(anchor="w", padx=self.px(24), pady=(self.px(6), self.px(28)))
        about = tk.Label(side, text="关于与开源许可", font=self.font_small, bg=theme.SIDE, fg=theme.SIDE_MUTED,
                         cursor="hand2", padx=8, pady=8, takefocus=True)
        about.bind("<Button-1>", lambda _event: self.show_about())
        about.bind("<Return>", lambda _event: self.show_about())
        about.bind("<space>", lambda _event: self.show_about())
        about.bind("<FocusIn>", lambda _event: about.configure(fg=theme.ACCENT))
        about.bind("<FocusOut>", lambda _event: about.configure(fg=theme.SIDE_MUTED))
        about.bind("<Enter>", lambda _event: about.configure(fg=theme.SIDE_SELECTED))
        about.bind("<Leave>", lambda _event: about.configure(fg=theme.SIDE_MUTED))
        about.pack(side="bottom", pady=self.px(20))
        nav_host = tk.Frame(side, bg=theme.SIDE)
        nav_host.pack(fill="both", expand=True)
        self.nav_area = ScrollArea(nav_host, theme.SIDE)
        self.nav_buttons = {}
        for name in ["全部", "收藏", "最近"] + CATEGORIES:
            if name in ("全部", CATEGORIES[0]):
                tk.Label(self.nav_area.inner, text="工作空间" if name == "全部" else "工具分类",
                         font=self.font_small, bg=theme.SIDE, fg=theme.SIDE_MUTED,
                         anchor="w").pack(fill="x", padx=self.px(24),
                                          pady=(self.px(12) if name != "全部" else 0, self.px(8)))
            btn = tk.Frame(self.nav_area.inner, bg=theme.SIDE, cursor="hand2", takefocus=True,
                           highlightthickness=1, highlightbackground=theme.SIDE,
                           highlightcolor=theme.ACCENT)
            btn.pack(fill="x", padx=self.px(12), pady=self.px(2))
            icon = tk.Label(btn, image=navigation_icon(self, name, theme.SIDE_INK), bg=theme.SIDE)
            icon.pack(side="left", padx=(self.px(12), self.px(10)), pady=self.px(8))
            label = tk.Label(btn, text=name, font=self.font, bg=theme.SIDE, fg=theme.SIDE_INK, anchor="w")
            label.pack(side="left", fill="x", expand=True, padx=(0, self.px(14)))
            for widget in (btn, icon, label):
                widget.bind("<Button-1>", lambda e, n=name: self.pick_bucket(n))
                widget.bind("<Enter>", lambda e, n=name: self._hover_nav(n, True))
                widget.bind("<Leave>", lambda e, n=name: self._hover_nav(n, False))
            btn.bind("<Return>", lambda e, n=name: self.pick_bucket(n))
            btn.bind("<space>", lambda e, n=name: self.pick_bucket(n))
            self.nav_buttons[name] = btn
        self._paint_nav()

        main = tk.Frame(self.root, bg=theme.PAGE)
        main.pack(side="left", fill="both", expand=True)
        top = tk.Frame(main, bg=theme.PAGE)
        top.pack(fill="x", padx=self.px(32), pady=(self.px(28), self.px(10)))
        tk.Label(top, text="全部工具", font=self.font_title, bg=theme.PAGE, fg=theme.INK).pack(side="left")
        self.heading = top.winfo_children()[0]
        search_surface = RoundedSurface(top, background=theme.PAGE, fill=theme.CARD,
                                        border=theme.LINE, radius=self.px(10), inset=self.px(6),
                                        width=self.px(280))
        search_surface.pack(side="right")
        search_wrap = search_surface.inner
        icon_slot = tk.Frame(search_wrap, bg=theme.CARD, width=self.px(36), height=self.px(38))
        icon_slot.pack(side="left", fill="y")
        icon_slot.pack_propagate(False)
        search_icon = tk.Label(icon_slot, text="⌕", font=(self.family, 18), bg=theme.CARD, fg=theme.MUTED)
        search_icon.place(relx=0.5, rely=0.5, anchor="center", y=-self.px(3))
        search_text = self.query
        entry = tk.Entry(search_wrap, textvariable=search_text, font=self.font, bg=theme.CARD, fg=theme.INK,
                         relief="flat", width=14, insertbackground=theme.INK, highlightthickness=0,
                         borderwidth=0)
        entry.pack(side="left", fill="both", expand=True, padx=(0, self.px(4)), pady=self.px(4))
        self.search_entry = entry
        hint = tk.Label(entry, text="搜索工具", font=self.font, bg=theme.CARD, fg=theme.MUTED,
                        cursor="xterm")
        hint.bind("<Button-1>", lambda _event: entry.focus_set())
        def update_search_hint(*_):
            if not search_text.get() and self.root.focus_get() is not entry:
                hint.place(x=0, rely=0.5, anchor="w")
            else:
                hint.place_forget()
        search_text.trace_add("write", update_search_hint)
        self.query.trace_add("write", self._queue_refresh)
        entry.bind("<FocusIn>", lambda _event: (search_surface.set_border(theme.ACCENT), update_search_hint()))
        entry.bind("<FocusOut>", lambda _event: (search_surface.set_border(theme.LINE), update_search_hint()))
        update_search_hint()
        for binding in platform_profile().shortcuts("f"):
            self.root.bind(binding, lambda e: (entry.focus_set(), "break"))
        entry.bind("<Escape>", lambda e: (search_text.set(""), "break"))
        clear_slot = tk.Frame(search_wrap, bg=theme.CARD, width=self.px(34), height=self.px(38))
        clear_slot.pack(side="left", fill="y", padx=(0, self.px(3)))
        clear_slot.pack_propagate(False)
        clear = tk.Label(clear_slot, text="×", font=(self.family, 18), bg=theme.CARD, fg=theme.MUTED,
                         cursor="hand2", takefocus=True)
        clear.place(relx=0.5, rely=0.5, anchor="center", y=-self.px(3))
        clear.bind("<Button-1>", lambda _event: (search_text.set(""), entry.focus_set()))
        clear.bind("<Return>", lambda _event: (search_text.set(""), entry.focus_set()))
        clear.bind("<space>", lambda _event: (search_text.set(""), entry.focus_set()))
        clear.bind("<FocusIn>", lambda _event: clear.configure(fg=theme.ACCENT))
        clear.bind("<FocusOut>", lambda _event: clear.configure(fg=theme.MUTED))
        clear.bind("<Enter>", lambda _event: clear.configure(fg=theme.INK))
        clear.bind("<Leave>", lambda _event: clear.configure(fg=theme.MUTED))

        info = tk.Frame(main, bg=theme.PAGE)
        info.pack(fill="x", padx=self.px(32), pady=(0, self.px(20)))
        self.result_label = tk.Label(info, font=self.font_small, bg=theme.PAGE, fg=theme.MUTED)
        self.result_label.pack(side="left")
        shortcut = platform_profile().shortcut_label("f") + " 搜索"
        tk.Label(info, text=shortcut + "  ·  ☆ 收藏常用工具", font=self.font_small, bg=theme.PAGE, fg=theme.MUTED).pack(side="right")

        list_host = tk.Frame(main, bg=theme.PAGE)
        list_host.pack(fill="both", expand=True, padx=self.px(24), pady=(0, self.px(20)))
        self.area = ScrollArea(list_host, theme.PAGE)
        self.canvas = self.area.canvas
        # Keep the full catalog available while typing into a second page.
        self._catalog_page = self.cards = CatalogPage(self)
        self._search_page = CatalogPage(self)
        self.cards.pack(fill="x")
        self.motion = CatalogMotion(self)
        self.canvas.configure(yscrollcommand=self._on_view)
        self.canvas.bind("<Configure>", self._on_canvas_configure, add="+")

    def show_about(self):
        win = tk.Toplevel(self.root)
        win.title("关于 OfficerTools")
        win.configure(bg=theme.PAGE)
        win.geometry(self._geo(600, 400))
        tk.Label(win, text="OfficerTools", font=self.font_title, bg=theme.PAGE, fg=theme.INK).pack(anchor="w", padx=self.px(24), pady=(self.px(24), self.px(12)))
        tk.Label(win, text="Copyright © 2026 Wenbo Zhong\n本项目采用 AGPL-3.0-or-later 许可证。\n\nWindows 完整包包含 Ghostscript、Poppler 和 FFmpeg。\n各组件的版权与许可证归其作者所有。\n许可证、对应源码和构建材料随完整发布包提供。",
                 font=self.font, bg=theme.PAGE, fg=theme.MUTED, justify="left", wraplength=self.px(550)).pack(anchor="w", padx=self.px(24))
        root = application_root()
        bar = tk.Frame(win, bg=theme.PAGE)
        bar.pack(anchor="w", padx=self.px(24), pady=self.px(20))
        pill(bar, "查看许可证", lambda: open_folder(root / "licenses" if (root / "licenses").is_dir() else root), self).pack(side="left")
        pill(bar, "查看源码", lambda: open_folder(root / "sources" if (root / "sources").is_dir() else root), self).pack(side="left", padx=self.px(10))

    def _on_canvas_configure(self, event):
        self.motion.clear()
        self._cols = 3 if event.width >= self.px(760) else (2 if event.width >= self.px(520) else 1)
        self._queue_refresh()

    def _queue_refresh(self, *_):
        if self._refresh_job is None:
            self._refresh_job = self.root.after_idle(self.refresh)

    def _on_destroy(self, event):
        if event.widget is self.root and self._refresh_job is not None:
            self.root.after_cancel(self._refresh_job)
            self._refresh_job = None
        super()._on_destroy(event)

    def _on_view(self, first, last):
        self.area.bar.set(first, last)
        if not self.motion.draw():
            self.cards.show_rows()

    def _paint_nav(self):
        for name, btn in self.nav_buttons.items():
            active = name == self.bucket
            bg = theme.SIDE_ACTIVE if active else theme.SIDE
            fg = theme.SIDE_SELECTED if active else theme.SIDE_INK
            btn.configure(bg=bg)
            btn.configure(highlightbackground=bg)
            icon, label = btn.winfo_children()
            icon.configure(bg=bg, image=navigation_icon(self, name, fg))
            label.configure(bg=bg, fg=fg)

    def _hover_nav(self, name, active):
        btn = self.nav_buttons[name]
        bg = theme.SIDE_ACTIVE if name == self.bucket else (theme.BUTTON_HOVER if active else theme.SIDE)
        btn.configure(bg=bg, highlightbackground=bg)
        for child in btn.winfo_children():
            child.configure(bg=bg)

    def pick_bucket(self, name):
        self.bucket = name
        self.heading.configure(text={"全部": "全部工具", "收藏": "收藏", "最近": "最近使用"}.get(name, name))
        self._paint_nav()
        self.refresh()

    def selected_bucket(self):
        return getattr(self, "bucket", "全部")

    def refresh(self):
        if not hasattr(self, "cards"):
            return
        if self._refresh_job is not None:
            self.root.after_cancel(self._refresh_job)
            self._refresh_job = None
        result_key = (self.selected_bucket(), self.query.get().strip().lower())
        self.motion.clear()
        if result_key != getattr(self, "_result_key", None):
            self._result_key = result_key
            self.area.reset()
        bucket, query = result_key
        tools = []
        for tool in TOOLS:
            if bucket == "收藏" and tool.id not in self.state["favorites"]:
                continue
            if bucket == "最近" and tool.id not in self.state["recent"]:
                continue
            if bucket not in ("全部", "收藏", "最近") and tool.category != bucket:
                continue
            blob = (tool.name + tool.summary + tool.category).lower()
            if query and query not in blob:
                continue
            tools.append(tool)
        if bucket == "最近":
            order = {tid: i for i, tid in enumerate(self.state["recent"])}
            tools.sort(key=lambda t: order.get(t.id, 999))
        self.result_label.configure(text="{} 个工具{}".format(len(tools), "  ·  搜索结果" if query else "  ·  选择工具即可开始"))
        page = self._search_page if query else self._catalog_page
        if page is not self.cards:
            self.cards.pack_forget()
            self.cards = page
            page.pack(fill="x")
        self.cards.display(tools, result_key, self._cols or 3)

    def toggle_fav(self, tool: Tool):
        fav = self.state["favorites"]
        if tool.id in fav:
            fav.remove(tool.id)
        else:
            fav.append(tool.id)
        save_state(self.state)
        if self.bucket == "收藏":
            self.refresh()
        else:
            self.cards.paint_favorites()

    def open_tool(self, tool: Tool):
        recent = [tool.id] + [i for i in self.state["recent"] if i != tool.id]
        self.state["recent"] = recent[:30]
        save_state(self.state)
        if self.bucket == "最近":
            self.refresh()
        ToolWindow(self, tool)
