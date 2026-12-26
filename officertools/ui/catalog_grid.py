"""Measured Tk card pages with a bounded set of visible controls."""
import math
import tkinter as tk

from officertools.icons import tool_icon
from . import theme
from .surfaces import RoundedSurface


class _CardSlot(tk.Canvas):
    """A result with a measured location and an optional reusable card body."""

    def __init__(self, parent):
        super().__init__(parent, bg=theme.PAGE, highlightthickness=0, bd=0, cursor="hand2")
        self.surface = self.drawn = self.favorite = self.wrap = None

    @property
    def cell(self):
        return self.index, self.tool, self.x, self.y, self.w, self.h

    @cell.setter
    def cell(self, value):
        self.index, self.tool, self.x, self.y, self.w, self.h = value


class CatalogPage(tk.Frame):
    """Reuse native controls within a page while retaining logical focus order."""

    def __init__(self, app):
        super().__init__(app.area.inner, bg=theme.PAGE)
        self.app = app
        self.area = app.area
        self.canvas = app.canvas
        self.px = app.px
        self._slots = []
        self._visible = set()
        self._layout_key = self._empty = None
        self._measure = tk.Label(app.root, font=app.font_small, justify="left")

    def display(self, tools, result_key, cols):
        bucket, query = result_key
        self._cols = cols
        width = self.canvas.winfo_width()
        key = (width, cols, result_key, tuple(t.id for t in tools))
        if self._layout_key == key:
            self.paint_favorites()
            self.show_rows()
            return
        self._layout_key = key
        if self._empty is not None:
            self._empty.destroy()
            self._empty = None
        while len(self._slots) > len(tools):
            slot = self._slots.pop()
            self._visible.discard(slot)
            slot.destroy()
        if not tools:
            message = "没有找到匹配的工具\n试试工具名称、类别或功能关键词。" if query else ("还没有收藏工具\n点击工具卡片右上角的 ☆，把常用工具放在这里。" if bucket == "收藏" else "还没有使用记录\n打开一个工具后，就能在这里快速找到它。")
            self._empty = tk.Label(self, text=message, font=self.app.font, bg=theme.PAGE,
                                   fg=theme.MUTED, justify="center", pady=self.px(64))
            self._empty.place(x=0, y=0, relwidth=1)
            self.configure(height=self._empty.winfo_reqheight())
            return
        while len(self._slots) < len(tools):
            self._slots.append(_CardSlot(self))
        gap = self._gap = self.px(8)
        inset = self.px(12)
        self._wrap = max(self.px(80), width // cols - 4*gap - 2*inset)
        # Measure with the same Tk label/font as the displayed summary. Native
        # line breaking (including CJK) determines every row's height.
        self._measure.configure(wraplength=self._wrap)
        # Font metrics alone omit theme/DPI-dependent label borders and padding.
        first_slot = self._slots[0]
        if first_slot.surface is None:
            first_slot.cell = (0, tools[0], 0, 0, 1, 1)
            self._card(first_slot)
        fixed = (2*inset + max(first_slot.icon.winfo_reqheight(), first_slot.mark.winfo_reqheight())
                 + first_slot.name.winfo_reqheight() + first_slot.category.winfo_reqheight()
                 + sum(self.px(n) for n in (8, 16, 8, 20, 6)))
        y = gap
        for first in range(0, len(tools), cols):
            height = 0
            for tool in tools[first:first+cols]:
                self._measure.configure(text=tool.summary)
                height = max(height, fixed + self._measure.winfo_reqheight())
            for col, tool in enumerate(tools[first:first+cols]):
                slot = self._slots[first+col]
                x = width*col//cols + gap
                slot.cell = (first+col, tool, x, y, max(1, width*(col+1)//cols - x - gap), height)
            y += height + 2*gap
        self._page_height = y - gap
        self._min_row = min(slot.h for slot in self._slots) + 2*gap
        self.configure(height=self._page_height)
        self.show_rows(reflow=True)

    def _card(self, shell):
        tool = shell.tool
        surface = RoundedSurface(shell, background=theme.PAGE, fill=theme.CARD, border=theme.LINE,
                                 radius=self.px(16), inset=self.px(12), cursor="hand2",
                                 takefocus=True, width=self.px(240))
        surface.pack(fill="both", expand=True)
        frame = surface.inner
        head = tk.Frame(frame, bg=theme.CARD)
        head.pack(fill="x", padx=self.px(8), pady=(self.px(8), 0))
        icon = tk.Label(head, image=tool_icon(self.app, tool), bg=theme.CARD)
        icon.pack(side="left")
        star = "★" if tool.id in self.app.state["favorites"] else "☆"
        mark = tk.Label(head, text=star, font=self.app.font_card, bg=theme.CARD, fg=theme.ACCENT if star == "★" else theme.MUTED,
                        cursor="hand2", padx=self.px(8), pady=self.px(6), takefocus=True)
        for sequence in ("<Button-1>", "<Return>", "<space>"):
            mark.bind(sequence, lambda _event: self.app.toggle_fav(shell.tool))
        mark.bind("<Tab>", lambda _event: self._focus_neighbor(shell, 1))
        surface.bind("<Shift-Tab>", lambda _event: self._focus_neighbor(shell, -1))
        if self.app.root.tk.call("tk", "windowingsystem") == "x11":
            surface.bind("<ISO_Left_Tab>", lambda _event: self._focus_neighbor(shell, -1))
        mark.bind("<FocusIn>", lambda _event: surface.set_border(theme.ACCENT))
        mark.bind("<FocusOut>", lambda _event: surface.set_border(theme.LINE))
        mark.pack(side="right", anchor="n")
        name = tk.Label(frame, text=tool.name, font=self.app.font_card, bg=theme.CARD, fg=theme.INK, anchor="w")
        name.pack(fill="x", padx=self.px(8), pady=(self.px(16), 0))
        summary = tk.Label(frame, text=tool.summary, font=self.app.font_small, bg=theme.CARD, fg=theme.MUTED, anchor="w", justify="left", wraplength=self.px(280))
        summary.pack(fill="x", padx=self.px(8), pady=(self.px(8), self.px(20)))
        footer = tk.Frame(frame, bg=theme.CARD)
        footer.pack(side="bottom", fill="x", padx=self.px(8), pady=(0, self.px(6)))
        category = tk.Label(footer, text=tool.category, font=self.app.font_small, bg=theme.CARD, fg=theme.MUTED)
        category.pack(side="left")
        arrow = tk.Label(footer, text="打开  →", font=self.app.font_small, bg=theme.CARD, fg=theme.ACCENT)
        arrow.pack(side="right")
        shell.surface, shell.name, shell.summary = surface, name, summary
        shell.icon, shell.category, shell.mark, shell.arrow = icon, category, mark, arrow
        shell.drawn, shell.favorite = tool, star == "★"

        def open_tool(_event=None):
            self.app.open_tool(shell.tool)

        def hover(_event=None, on=True):
            focused = self.app.root.focus_get() in (surface, mark)
            surface.set_border(theme.ACCENT if on or focused else theme.LINE)

        surface.bind("<Return>", open_tool)
        surface.bind("<space>", open_tool)
        surface.bind("<FocusIn>", lambda e: hover(on=True))
        surface.bind("<FocusOut>", lambda e: hover(on=False))
        for widget in (surface, frame, head, icon, name, summary, footer, category, arrow):
            widget.bind("<Button-1>", open_tool)
            widget.bind("<Enter>", lambda e: hover(on=True))
            widget.bind("<Leave>", lambda e: hover(on=False))

    def paint_favorites(self):
        for slot in self._visible:
            self._paint_star(slot)

    def show_rows(self, reflow=False, incremental=False):
        if not self._slots:
            return True
        # Stagger the cards in the two overscan rows so normal wheel scrolling
        # only needs to populate one new card per step, not an entire row.
        cols = self._cols
        top = max(0, self.canvas.canvasy(0))
        count = (math.ceil(self.canvas.winfo_height()/self._min_row) + 2) * cols
        start = 0
        for row in self._slots[::cols]:
            offset = top - row.y + self._gap
            if offset < 0:
                break
            start = row.index - cols + int(cols * offset / (row.h + 2*self._gap))
        start = max(0, min(start, len(self._slots)-count))
        visible = self._slots[start:start+count]
        if not reflow and len(visible) == len(self._visible) and self._visible.issuperset(visible):
            return True
        # A Tk window cannot change parent. Exchange the positions of whole
        # card frames so scrolling keeps reusing the same native controls.
        free = [s for s in self._slots if s.surface is not None and s not in visible]
        free.sort(key=self._visible.__contains__)
        focused = self.app.root.focus_get()
        if focused:
            free = [s for s in free if focused not in (s.surface, s.mark)]
        for i, slot in enumerate(visible):
            if not reflow and slot in self._visible:
                continue
            self.app.motion.discard(slot)
            if slot.surface is None and free:
                other = free.pop()
                self._slots[slot.index], self._slots[other.index] = other, slot
                slot.cell, other.cell = other.cell, slot.cell
                visible[i] = slot = other
            self._show_card(slot)
            if incremental:
                self._visible.add(slot)
                return False
        for slot in self._visible.difference(visible):
            slot.place_forget()
        self._visible = set(visible)
        return True

    def _show_card(self, slot):
        if slot.surface is None:
            self._card(slot)
        if slot.drawn != slot.tool:
            tool = slot.tool
            slot.surface.set_border(theme.LINE)
            slot.icon.configure(image=tool_icon(self.app, tool))
            slot.name.configure(text=tool.name)
            slot.summary.configure(text=tool.summary)
            if slot.drawn.category != tool.category:
                slot.category.configure(text=tool.category)
            slot.drawn = tool
        self._paint_star(slot)
        if slot.wrap != self._wrap:
            slot.summary.configure(wraplength=self._wrap)
            slot.wrap = self._wrap
        slot.place(x=slot.x, y=slot.y, width=slot.w, height=slot.h)

    def _paint_star(self, slot):
        favorite = slot.tool.id in self.app.state["favorites"]
        if favorite != slot.favorite:
            slot.mark.configure(text="★" if favorite else "☆", fg=theme.ACCENT if favorite else theme.MUTED)
            slot.favorite = favorite

    def _focus_neighbor(self, slot, delta):
        self.app.motion.restore()
        target = slot.index + delta
        if not 0 <= target < len(self._slots):
            return None
        item = self._slots[target]
        top = self.canvas.canvasy(0)
        height = self.canvas.winfo_height()
        if item.y < top or item.y + item.h > top + height:
            y = item.y if item.y < top else item.y + item.h - height
            self.area._scrollbar("moveto", y / self._page_height)
            self.show_rows()
            item = self._slots[target]
        (item.surface if delta > 0 else item.mark).focus_set()
        return "break"
