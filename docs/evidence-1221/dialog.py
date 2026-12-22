import subprocess,psutil,ctypes as c,time,pathlib
u=c.windll.user32
p=subprocess.Popen([str(pathlib.Path('dcm.dll').resolve()),'-s','y','-f','b',str(pathlib.Path('rle.dcm').resolve())],stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
def window(h,_):
 pid=c.c_ulong();u.GetWindowThreadProcessId(h,c.byref(pid))
 if pid.value==p.pid:
  b=c.create_unicode_buffer(512);u.GetClassNameW(h,b,512);print(b.value,end=' ');u.GetWindowTextW(h,b,512);print(b.value)
  if b.value=="dcm":
   import ctypes.wintypes as wt
   from PIL import Image
   u.SetThreadDpiAwarenessContext(-4);r=wt.RECT();u.GetWindowRect(h,c.byref(r));w=r.right-r.left;t=r.bottom-r.top
   g=c.windll.gdi32;dc=u.GetDC(h);mem=g.CreateCompatibleDC(dc);bm=g.CreateCompatibleBitmap(dc,w,t);g.SelectObject(mem,bm);u.PrintWindow(h,mem,2);buf=c.create_string_buffer(w*t*4);g.GetBitmapBits(bm,len(buf),buf)
   Image.frombytes("RGB",(w,t),buf.raw,"raw","BGRX").save("dlg.png")
  if not _:u.EnumChildWindows(h,cb,1)
 return 1
cb=c.WINFUNCTYPE(c.c_bool,c.c_void_p,c.c_long)(window)
time.sleep(2)
if p.poll()==None:
 print([pathlib.Path(m.path).name for m in psutil.Process(p.pid).memory_maps() if m.path.lower().endswith(('.dll','.exe'))])
 u.EnumWindows(cb,0);p.terminate()
print(p.communicate()[0][:800])
