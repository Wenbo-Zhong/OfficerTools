"""Bounded one-channel soft-mask transfers from the source renderer."""
import io
import math
import struct

import fitz
from pypdf import PdfWriter
from pypdf.generic import DictionaryObject, NameObject

from .pdf_functions import compile_function


def transfer_table(source, *, allow_background=False):
    """Copy MuPDF's 256 byte outputs, without retaining a native PDF object.

    The draw device applies TR after converting the mask to an alpha byte.
    It evaluates at i/255 in float32 and truncates a float32 multiplication
    by 255. A Python double-precision re-evaluation changes some entries.
    """
    if source == "/Identity":
        return None
    function = compile_function(source)
    if function.outputs != 1:
        raise ValueError("Soft-mask transfer needs one input and one output")
    for i in range(256):
        function.color(i/255, office=True)
    writer = PdfWriter()
    page = writer.add_blank_page(1, 1)
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/OfficeTransfer"): source.clone(writer)})
    stream = io.BytesIO()
    writer.write(stream)
    with fitz.open(stream=stream.getvalue(), filetype="pdf") as document:
        native = fitz.mupdf.pdf_document_from_fz_document(document.this)
        current = fitz.mupdf.pdf_lookup_page_obj(native, 0)
        resources = fitz.mupdf.pdf_dict_get_inheritable(
            current, fitz.mupdf.pdf_new_name("Resources"))
        reference = fitz.mupdf.pdf_dict_gets(resources, "OfficeTransfer")
        compiled = fitz.mupdf.pdf_load_function(reference, 1, 1)
        pointer = fitz.mupdf.new_floats(1)
        table = []
        try:
            for i in range(256):
                fitz.mupdf.floats_setitem(pointer, 0, i/255)
                value = fitz.mupdf.pdf_eval_function(compiled, pointer, 1, 1)
                if not math.isfinite(value):
                    raise ValueError("Non-finite soft-mask transfer")
                product = struct.unpack("f", struct.pack("f", value*255))[0]
                table.append(min(255, max(0, int(product)))/255)
        finally:
            fitz.mupdf.delete_floats(pointer)
    # A nonzero background exposes source geometry outside the mask's paint.
    # Large jumps cannot be retained by the supported smooth Office fill.
    if (table[0] != 0 and not allow_background
            or any(abs(a-b) > 8/255+1e-9 for a, b in zip(table, table[1:]))):
        raise ValueError("Soft-mask transfer needs its original appearance")
    return tuple(table)


def transferred(alpha, table):
    """Apply the source byte transfer after the mask's internal/group alpha."""
    return table[min(255, max(0, int(alpha*255)))]
