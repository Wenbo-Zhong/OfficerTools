"""Lightweight cards for fast thumb drags, with incremental native handoff."""
from officertools.icons import tool_icon
from . import theme
from .surfaces import rounded_box


class CatalogMotion:
    def __init__(self, app):
        self.app = app
        self.area = app.area
        self.canvas = app.canvas
        self.area.on_drag_end = self.finish
        self.drawn = set()
        self.timer = None
        self._last_top = 0
        self.canvas.bind("<Destroy>", self._destroy, add="+")
        app.root.bind("<KeyPress>", self._key, add="+")

    def _key(self, event):
        if self.drawn and event.keysym in ("Tab", "ISO_Left_Tab", "Escape", "Return", "space"):
            self.restore()

    def _measure(self, slot):
        # Use actual label positions so a change of DPI, font, column count or
        # theme does not introduce a jump when the native cards are restored.
        x, y = slot.winfo_rootx(), slot.winfo_rooty()
        self.left = slot.name.winfo_rootx() - x
        edge = sum(slot.winfo_pixels(slot.name.cget(k)) for k in ("borderwidth", "highlightthickness"))
        self.pad = edge + slot.winfo_pixels(slot.name.cget("padx"))
        vertical_pad = edge + slot.winfo_pixels(slot.name.cget("pady"))
        self.top = slot.icon.winfo_rooty() - y
        self.name_y = slot.name.winfo_rooty() - y + vertical_pad
        self.summary_y = slot.summary.winfo_rooty() - y + vertical_pad
        self.footer = slot.h - (slot.category.winfo_rooty() - y) - vertical_pad
        self.icon_center = slot.icon.winfo_width() // 2, slot.icon.winfo_height() // 2
        self.star_w, self.star_h = slot.mark.winfo_width(), slot.mark.winfo_height()
        self.arrow = slot.arrow.cget("text")
        self.radius = slot.surface.radius

    def draw(self):
        page = self.app.cards
        top = self.canvas.canvasy(0)
        delta = abs(top - self._last_top)
        self._last_top = top
        if not self.area.dragging or not page._visible:
            if self.timer is not None and not delta:
                return True
            if self.drawn or self.timer is not None:
                self.clear()
            return False
        # Small moves already reuse the native controls one at a time.
        # Switch only if we'd otherwise need several replacements per frame.
        if not self.drawn:
            if delta * page._cols <= page._min_row:
                return False
            sample = next((s for s in page._visible if s.winfo_ismapped()
                           and s.winfo_width() == s.w and s.winfo_height() == s.h), None)
            if sample is None:
                return False
            self._measure(sample)

        bottom = top + self.canvas.winfo_height()
        for slot in page._slots:
            if slot.y >= bottom:
                break
            if slot.y + slot.h > top and slot not in self.drawn and slot not in page._visible:
                if slot.surface is not None:
                    page._show_card(slot)
                    page._visible.add(slot)
                else:
                    self._draw_card(slot)
                    self.drawn.add(slot)
        return True

    def _draw_card(self, slot):
        c, app = slot, self.app
        slot.place(x=slot.x, y=slot.y, width=slot.w, height=slot.h)
        if not hasattr(slot, "click_id"):
            slot.click_id = slot.bind("<Button-1>", self._click)
        w, h = slot.w, slot.h
        tool = slot.tool
        left, right = self.left, w - self.left
        tag = "moving-card"
        c.create_polygon(*rounded_box(0, 0, w, h, self.radius), smooth=True, splinesteps=24,
                         fill=theme.CARD, outline=theme.LINE, tags=tag)
        c.create_image(left + self.icon_center[0], self.top + self.icon_center[1],
                       image=tool_icon(app, tool), tags=tag)
        favorite = tool.id in app.state["favorites"]
        c.create_text(right - self.star_w // 2, self.top + self.star_h // 2,
                      text="★" if favorite else "☆", font=app.font_card,
                      fill=theme.ACCENT if favorite else theme.MUTED, tags=tag)
        left += self.pad
        c.create_text(left, self.name_y, anchor="nw", text=tool.name,
                      fill=theme.INK, font=app.font_card, tags=tag)
        c.create_text(left, self.summary_y, anchor="nw", text=tool.summary,
                      width=app.cards._wrap, fill=theme.MUTED, font=app.font_small, tags=tag)
        c.create_text(left, h - self.footer, anchor="nw", text=tool.category,
                      fill=theme.MUTED, font=app.font_small, tags=tag)
        c.create_text(right - self.pad, h - self.footer, anchor="ne", text=self.arrow,
                      fill=theme.ACCENT, font=app.font_small, tags=tag)

    def discard(self, slot):
        if slot in self.drawn:
            self.drawn.remove(slot)
            slot.place_forget()
            slot.delete("moving-card")

    def _cancel_timer(self):
        if self.timer is not None:
            self.canvas.after_cancel(self.timer)
            self.timer = None

    def _destroy(self, _event):
        self._cancel_timer()
        self.drawn.clear()

    def clear(self):
        self._cancel_timer()
        for slot in list(self.drawn):
            self.discard(slot)

    def restore(self):
        if self.drawn or self.timer is not None:
            self.clear()
            self.app.cards.show_rows()

    def finish(self):
        # ttk can deliver the last Motion and Release before yscrollcommand.
        # Paint the actual drop position while drag mode is still active.
        self.draw()
        if self.drawn and self.timer is None:
            self.timer = self.canvas.after(12, self._step)

    def _step(self):
        self.timer = None
        if self.area.dragging:
            return
        if self.app.cards.show_rows(incremental=True):
            self.clear()
        else:
            self.timer = self.canvas.after(8, self._step)

    def _click(self, event):
        slot = event.widget
        if slot not in self.drawn:
            return
        tool = slot.tool
        star = (slot.w - self.left - self.star_w <= event.x < slot.w - self.left
                and self.top <= event.y < self.top + self.star_h)
        self.restore()
        if star:
            self.app.toggle_fav(tool)
        else:
            self.app.open_tool(tool)
