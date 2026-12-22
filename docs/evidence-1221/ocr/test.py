from PIL import Image,ImageDraw,ImageFont
from pathlib import Path
import subprocess,psutil,sys,time,shutil
dest=Path(sys.argv[1])
for name,lang in [('columns','eng'),('small','eng'),('vertical','chi_sim'),('mixed','chi_sim+eng')]:
 im=Image.new('RGB',(1200,550),'white');d=ImageDraw.Draw(im);f=ImageFont.truetype('arial.ttf',46)
 if lang=='eng':
  for x,y,s in [(30,40,'Left office, 123!'),(30,130,'Line two.'),(700,40,'Right ABC'),(700,130,'Next 456')]: d.text((x,y),s,font=f,fill='black')
  if name=='small':im=im.resize((210,96))
 else:
  f=ImageFont.truetype('msyh.ttc',60)
  if name=='vertical':
   for x,s in [(900,'第一列中文'),(760,'第二列测试')]:
    for j,c in enumerate(s):d.text((x,40+j*80),c,font=f,fill='black')
  else:d.text((30,50),'中文，ＡＢＣ１２３！ ABC,123! office',font=f,fill='black')
 im.save(name+'.png')
 cmd=f'ocr.exe -i"{name}.png" -t"{name}.txt" -l{lang} -c'
 p=subprocess.Popen(cmd,stderr=subprocess.PIPE); seen=set()
 while p.poll()==None:
  try: seen.update(Path(m.path).name for m in psutil.Process(p.pid).memory_maps() if 'cppan' in m.path)
  except psutil.Error:break
  time.sleep(.04)
 print(cmd,p.wait(timeout=10),p.stderr.read(),sorted(seen))
 for ext in ['png','txt']:shutil.copy(name+'.'+ext,dest)
