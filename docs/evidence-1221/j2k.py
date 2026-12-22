import io,pydicom as d
from PIL import Image
from pydicom.encaps import encapsulate
a=d.dcmread("rle.dcm")
im=Image.frombytes("L",(16,16),bytes(range(256)))
s=io.BytesIO();im.save(s,format="JPEG2000",no_jp2=True,irreversible=False)
assert Image.open(io.BytesIO(s.getvalue())).tobytes()==im.tobytes()
a.file_meta.TransferSyntaxUID=d.uid.JPEG2000Lossless
a.BitsAllocated=a.BitsStored=8;a.HighBit=7;a.PixelRepresentation=0
a.PixelData=encapsulate([s.getvalue()]);a.save_as("j2k.dcm")
