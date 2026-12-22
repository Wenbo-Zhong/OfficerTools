import threading,http.server as h,subprocess as s,pymupdf as f,sys,shutil
from pathlib import Path
dest=Path(sys.argv[1]); seen=[]
class Handler(h.BaseHTTPRequestHandler):
 def do_GET(self):
  seen.append(self.path); self.send_response(200); self.send_header('Content-Type','image/png');self.end_headers();self.wfile.write((dest.parent/'ocr'/'columns.png').read_bytes())
server=h.HTTPServer(('127.0.0.1',0),Handler)
threading.Thread(target=server.serve_forever,daemon=True).start()
try:
 Path('a.htm').write_text(f'<html><body>Network probe<img width="320" src="http://127.0.0.1:{server.server_port}/fixture.png"><script>document.body.appendChild(document.createTextNode(" Scripted"))</script></body></html>')
 Path('net.ini').write_text(Path('tmp.ini').read_text().replace('out.pdf','net.pdf'))
 a=s.run([str(Path.cwd()/'pdf.dll'),str(Path.cwd()/'net.ini')],capture_output=True,timeout=8);print(a.returncode,seen)
 d=f.open('net.pdf');print(d[0].get_text(),d[0].get_images());shutil.copy('net.pdf',dest)
finally:server.shutdown();shutil.copy(dest/'a.htm','a.htm')
