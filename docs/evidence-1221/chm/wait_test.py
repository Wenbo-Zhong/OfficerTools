from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import time,subprocess,threading,sys,shutil,pymupdf
out=Path(sys.argv[1])
class HTTP(BaseHTTPRequestHandler):
 def do_GET(self):
  print('GET',self.path)
  if self.path=='/slow':
   time.sleep(1.5)
   self.send_response(200)
   self.send_header('Content-Type','image/png')
   self.end_headers()
   self.wfile.write((out.parent/'ocr'/'columns.png').read_bytes())
  else:self.send_error(404)
server=ThreadingHTTPServer(('127.0.0.1',0),HTTP)
threading.Thread(target=server.serve_forever,daemon=True).start()
try:
 for case in ['slow','missingImg']:
  Path('a.htm').write_text(f"""<html><body>Static <noscript>NoJS</noscript>
  <script>document.write('Written'); setTimeout(function(){{document.body.appendChild(document.createTextNode(' Later'));}},100)</script>
  <img width="300" src="http://127.0.0.1:{server.server_port}/{case}"><a href="#dest">Inner</a>
  <a href="https://example.invalid/path">Link</a><p id="dest">Target</p></body></html>""")
  Path('qa.ini').write_text(Path('tmp.ini').read_text().replace('out.pdf',case+'.pdf'))
  start=time.monotonic()
  r=subprocess.run([str(Path.cwd()/'pdf.dll'),str(Path.cwd()/'qa.ini')],timeout=12,capture_output=True)
  print(case,r.returncode,round(time.monotonic()-start,3))
  with pymupdf.open(case+'.pdf') as d:print(d[0].get_text(),d[0].get_images(),d[0].get_links())
  shutil.copy(case+'.pdf',out)
finally:
 server.shutdown()
 shutil.copy(out/'a.htm','a.htm')
