from PIL import Image,ImageFont,ImageDraw
i=Image.new('RGB',(1420,540),'white')
d=ImageDraw.Draw(i)
for j,s in enumerate(['office     ofﬁce     ﬁle     file','ABCD     AB D      AB?D','Hello,   world!   (123.45)']):
 d.text((50,35+j*135),s,font=ImageFont.truetype('times.ttf',72),fill='black')
i.save('joined.png',dpi=(300,300))
