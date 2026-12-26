"""Resizable rounded Tk surfaces; content remains regular native widgets."""
import tkinter as tk


def rounded_box(x, y, width, height, radius):
    right, bottom = x + width - 1, y + height - 1
    r = min(radius, (width-1) / 2, (height-1) / 2)
    return (x+r, y+1, right-r, y+1, right, y+1, right, y+r,
            right, bottom-r, right, bottom, right-r, bottom, x+r, bottom,
            x+1, bottom, x+1, bottom-r, x+1, y+r, x+1, y+1)


class RoundedSurface(tk.Canvas):
    def __init__(self, parent, *, background, fill, border, radius=12, inset=12, **options):
        super().__init__(parent, bg=background, bd=0, highlightthickness=0, **options)
        self.fill, self.border = fill, border
        self.radius, self.inset = radius, inset
        self._requested_height = 0
        self.shape = self.create_polygon(0, 0, 1, 1, smooth=True, splinesteps=24,
                                         fill=fill, outline=border, width=1)
        self.inner = tk.Frame(self, bg=fill)
        self.window = self.create_window(inset, inset, window=self.inner, anchor="nw")
        self.bind("<Configure>", self._layout)
        self.inner.bind("<Configure>", self._content_size)

    def _content_size(self, _event=None):
        height = self.inner.winfo_reqheight() + 2 * self.inset
        if self._requested_height != height:
            self._requested_height = height
            self.configure(height=height)

    def _layout(self, event):
        self.coords(self.shape, *rounded_box(0, 0, event.width, event.height, self.radius))
        self.itemconfigure(self.window, width=max(1, event.width - 2*self.inset),
                           height=max(1, event.height - 2*self.inset))

    def set_border(self, color):
        if self.border == color:
            return
        self.border = color
        self.itemconfigure(self.shape, outline=color)

    def recolor_surface(self, replacements):
        self.fill = replacements.get(self.fill, self.fill)
        self.border = replacements.get(self.border, self.border)
        self.itemconfigure(self.shape, fill=self.fill, outline=self.border)
