from pypdf import PdfWriter
from pypdf.generic import *
import io
wr=PdfWriter();page=wr.add_blank_page(540,640)
def obj(s):return read_object(io.BytesIO(s.encode()),wr)
page[NameObject('/Resources')]=obj('<< /Font << /F << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >> /Shading << /G << /ShadingType 2 /ColorSpace /DeviceRGB /Coords [20 0 500 0] /Function << /FunctionType 2 /Domain [0 1] /C0 [1 1 1] /C1 [0 0 1] /N 1 >> /Extend [true true] >> >> >>')
s=DecodedStreamObject();s.set_data(b"""q 20 500 500 100 re W n /G sh Q
20 300 400 120 re 20 360 m 420 360 l 220 300 m 220 420 l S
BT /F 18 Tf 40 390 Td (Left First) Tj 220 0 Td (Right Second) Tj -220 -60 Td (Three) Tj 220 0 Td (Four) Tj 0 1 -1 0 470 310 Tm (Vertical) Tj ET""")
page[NameObject('/Contents')]=wr._add_object(s);wr.write('probe.pdf')
