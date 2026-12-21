"""Resizable rounded Tk surfaces; content remains regular native widgets."""
import tkinter as tk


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
        width, height = event.width - 1, event.height - 1
        r = min(self.radius, width / 2, height / 2)
        self.coords(self.shape, r, 1, width-r, 1, width, 1, width, r,
                    width, height-r, width, height, width-r, height, r, height,
                    1, height, 1, height-r, 1, r, 1, 1)
        self.itemconfigure(self.window, width=max(1, event.width - 2*self.inset),
                           height=max(1, event.height - 2*self.inset))

    def set_border(self, color):
        self.border = color
        self.itemconfigure(self.shape, outline=color)

    def recolor_surface(self, replacements):
        self.fill = replacements.get(self.fill, self.fill)
        self.border = replacements.get(self.border, self.border)
        self.itemconfigure(self.shape, fill=self.fill, outline=self.border)
