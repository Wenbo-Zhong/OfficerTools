"""Public entry points for independently measured OCR glyph geometry."""
from .cjk_anchored import recover_cjk_anchored_gaps
from .cjk_edges import refine_cjk_contrast, refine_cjk_word_edges
from .measured import recover_measured_line_gaps
from .cjk_refine import refine_cjk, recover_cjk_line_gaps
from .ink import cjk
from .latin import refine_latin
from .symbols import refine_symbols

__all__ = [
    "cjk",
    "refine_symbols",
    "refine_cjk",
    "refine_cjk_contrast",
    "refine_cjk_word_edges",
    "refine_latin",
    "recover_cjk_line_gaps",
    "recover_measured_line_gaps",
    "recover_cjk_anchored_gaps",
]
