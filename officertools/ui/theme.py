"""Shared palette state and in-place Tk theme updates."""
from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk
from officertools.catalog import BY_ID
from officertools.icons import category_colors, tool_icon
from officertools.theme import palette, system_theme
from officertools.platform_support import platform_profile
globals().update(palette("light"))
CURRENT_THEME = "light"


def set_theme(name):
    global CURRENT_THEME
    CURRENT_THEME = "dark" if name == "dark" else "light"
    globals().update(palette(CURRENT_THEME))

class ThemeSupport:
    def _watch_theme(self):
        if self._theme_job is not None:
            self.root.after_cancel(self._theme_job)
        self.apply_theme(system_theme())
        self._theme_job = self.root.after(3000, self._watch_theme)

    def _on_destroy(self, event):
        if event.widget is self.root and self._theme_job is not None:
            self.root.after_cancel(self._theme_job)
            self._theme_job = None

    def apply_theme(self, name):
        """Recolor in place so open forms, logs, focus and scroll positions survive."""
        name = "dark" if name == "dark" else "light"
        if name == self.theme:
            return
        if hasattr(self, "motion"):
            self.motion.restore()
        previous = self.colors
        old_categories = category_colors(self.theme == "dark")
        self.theme = name
        set_theme(name)
        self.colors = palette(name)
        replacements = {previous[key]: value for key, value in self.colors.items()}
        new_categories = category_colors(name == "dark")
        for category, pair in old_categories.items():
            replacements.update(zip(pair, new_categories[category]))
        images = {}
        for (tool_id, pixels, dark), photo in list(getattr(self, "_icon_cache", {}).items()):
            if dark != (name == "dark"):
                size = round(pixels / self.scale)
                images[str(photo)] = tool_icon(self, BY_ID[tool_id], size)
        self._style_ttk()

        def recolor(widget):
            options = widget.keys()
            changes = {}
            for option in ("background", "foreground", "activebackground", "activeforeground",
                           "highlightbackground", "highlightcolor", "insertbackground",
                           "selectbackground", "selectforeground", "disabledforeground"):
                if option in options:
                    current = str(widget.cget(option))
                    if current in replacements:
                        changes[option] = replacements[current]
            if "image" in options:
                photo = images.get(str(widget.cget("image")))
                if photo is not None:
                    changes["image"] = photo
            if changes:
                widget.configure(**changes)
            if hasattr(widget, "recolor_surface"):
                widget.recolor_surface(replacements)
            if isinstance(widget, ttk.Scrollbar):
                prefix = "Side" if str(widget.cget("style")).startswith("Side") else "Page"
                widget.configure(style="{}.{}.Vertical.TScrollbar".format(prefix, self.theme))
            elif isinstance(widget, tk.Scrollbar):
                widget.configure(bg=self.colors["SCROLL"], activebackground=self.colors["SCROLL_HOVER"],
                                 troughcolor=self.colors["CARD"])
            for child in widget.winfo_children():
                recolor(child)

        recolor(self.root)
        if hasattr(self, "nav_buttons"):
            self._paint_nav()

    def _fonts(self):
        family = platform_profile().font_family
        available = set(tkfont.families(self.root))
        if family not in available:
            family = "TkDefaultFont"
        self.family = family
        self.font = tkfont.Font(family=family, size=12)
        self.font_small = tkfont.Font(family=family, size=11)
        self.font_title = tkfont.Font(family=family, size=24, weight="bold")
        self.font_card = tkfont.Font(family=family, size=13, weight="bold")

    def _style_ttk(self):
        style = ttk.Style(self.root)
        try:
            style.theme_use(platform_profile().ttk_theme)
        except tk.TclError:
            pass
        colors = self.colors
        style.configure(".", background=colors["PAGE"], foreground=colors["INK"], font=self.font)
        style.configure("TFrame", background=colors["PAGE"])
        style.configure("TLabel", background=colors["PAGE"], foreground=colors["INK"])
        style.configure("Treeview", background=colors["CARD"], fieldbackground=colors["CARD"],
                        foreground=colors["INK"])
        style.map("Treeview", background=[("selected", colors["ACCENT"])],
                  foreground=[("selected", colors["ON_ACCENT"]), ("disabled", colors["MUTED"])])
        style.map("Treeview.Heading", background=[("pressed", colors["SIDE_ACTIVE"]),
                                                 ("active", colors["BUTTON_HOVER"])])
        style.configure("TEntry", fieldbackground=colors["CARD"], foreground=colors["INK"],
                        bordercolor=colors["LINE"], lightcolor=colors["LINE"], darkcolor=colors["LINE"])
        style.configure("TCombobox", fieldbackground=colors["CARD"], background=colors["CARD"],
                        foreground=colors["INK"], arrowcolor=colors["INK"])
        style.map("TCombobox", fieldbackground=[("readonly", colors["CARD"])])
        style.map("TCombobox", foreground=[("readonly", colors["INK"])],
                  selectbackground=[("readonly", colors["CARD"])], selectforeground=[("readonly", colors["INK"])])
        style.configure("TCombobox", selectbackground=colors["ACCENT"], selectforeground=colors["ON_ACCENT"])
        style.configure("TCheckbutton", background=colors["PAGE"], foreground=colors["INK"])
        style.map("TCheckbutton", background=[("active", colors["PAGE"])], foreground=[("active", colors["INK"])],
                  indicatorbackground=[("selected", colors["ACCENT"]), ("!selected", colors["CARD"])])
        if platform_profile().native_buttons:
            style.configure("TButton", font=self.font, padding=(10, 4))
        else:
            style.configure("Pill.TButton", background=colors["CARD"], foreground=colors["INK"],
                            bordercolor=colors["LINE"], focuscolor=colors["ACCENT"], borderwidth=1,
                            relief="flat", padding=(12, 6), font=self.font)
            style.map("Pill.TButton", background=[("pressed", colors["BUTTON_HOVER"]), ("active", colors["BUTTON_HOVER"])],
                      foreground=[("disabled", colors["MUTED"])])
            style.configure("Primary.Pill.TButton", background=colors["ACCENT"], foreground=colors["ON_ACCENT"],
                            bordercolor=colors["ACCENT"], focuscolor=colors["ACCENT_ACTIVE"], borderwidth=1,
                            relief="flat", padding=(12, 6), font=self.font)
            style.map("Primary.Pill.TButton", background=[("pressed", colors["ACCENT_ACTIVE"]), ("active", colors["ACCENT_ACTIVE"])],
                      foreground=[("disabled", colors["ON_ACCENT"])])
        style.configure("App.Horizontal.TProgressbar", thickness=self.px(6),
                        background=colors["ACCENT"], troughcolor=colors["CARD"], bordercolor=colors["LINE"],
                        lightcolor=colors["ACCENT"], darkcolor=colors["ACCENT"], borderwidth=0, relief="flat")
        self.root.option_add("*selectBackground", colors["ACCENT"])
        self.root.option_add("*selectForeground", colors["ON_ACCENT"])
        self.root.option_add("*TCombobox*Listbox.background", colors["CARD"])
        self.root.option_add("*TCombobox*Listbox.foreground", colors["INK"])
        self._style_scrollbars(style)

    def _style_scrollbars(self, style):
        """Rounded image elements avoid platform arrows and raised native borders."""
        from PIL import Image, ImageDraw, ImageTk

        colors = self.colors
        if not hasattr(self, "_scroll_images"):
            self._scroll_images = []
        for name, track, normal, hover in (
            ("Page", colors["PAGE"], colors["SCROLL"], colors["SCROLL_HOVER"]),
            ("Side", colors["SIDE"], colors["SIDE_SCROLL"], colors["SIDE_SCROLL_HOVER"]),
        ):
            element = name + "." + self.theme + ".Scrollbar.thumb"
            scrollbar = "{}.{}.Vertical.TScrollbar".format(name, self.theme)
            if element in style.element_names():
                continue
            images = []
            for color in (normal, hover, colors["ACCENT"], track):
                width, height = self.px(10), self.px(32)
                image = Image.new("RGB", (width * 3, height * 3), track)
                ImageDraw.Draw(image).rounded_rectangle(
                    (self.px(2) * 3, 0, (width - self.px(2)) * 3 - 1, height * 3 - 1),
                    radius=self.px(3) * 3, fill=color,
                )
                photo = ImageTk.PhotoImage(
                    image.resize((width, height), Image.Resampling.LANCZOS), master=self.root,
                )
                images.append(photo)
            self._scroll_images.extend(images)
            # Reuse element names if another App is constructed on the same Tcl interpreter.
            if element not in style.element_names():
                style.element_create(
                    element, "image", images[0], ("disabled", images[3]),
                    ("pressed", images[2]), ("active", images[1]),
                    border=self.px(5), sticky="nsew",
                )
            style.layout(scrollbar, [
                ("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
                    (element, {"expand": "1", "sticky": "nsew"}),
                ]}),
            ])
            style.configure(
                scrollbar, troughcolor=track, background=track, bordercolor=track,
                lightcolor=track, darkcolor=track, borderwidth=0, relief="flat",
                gripcount=0, arrowsize=0,
            )
