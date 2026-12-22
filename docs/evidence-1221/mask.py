import pymupdf as f, io
from PIL import Image, ImageDraw
im=Image.new('RGBA',(300,300),(0,0,0,0));d=ImageDraw.Draw(im)
for j in range(140,0,-1):d.ellipse((150-j,150-j,150+j,150+j),fill=(240,10,10,210-j))
b=io.BytesIO();im.save(b,format='PNG')
doc=f.open();p=doc.new_page(width=520,height=620);p.insert_text((50,70),'Outside mask',fontsize=22);p.insert_text((50,200),'Text under mask',fontsize=22);p.insert_image((40,80,300,340),stream=b.getvalue());p.insert_text((400,380),'Rotated ABC',fontsize=20,rotate=90)
p.insert_text((60,455),'本',fontname='china-s',fontsize=22);p.insert_text((60,485),'文',fontname='china-s',fontsize=22)
doc.save('mask.pdf')
