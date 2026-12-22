from pathlib import Path
import subprocess as sp
Path("a.htm").write_text('<html><body>Initial <a href="b.htm#end">Jump</a><script>document.write(" Immediate");setTimeout(function(){document.body.innerHTML+=" Delayed";},2000);</script></body></html>')
Path("b.htm").write_text('<html><body><p id="end">Second</p></body></html>')
Path("a.hhc").write_text('<HTML><BODY><UL>\n'+''.join(f'<LI> <OBJECT type="text/sitemap">\n<param name="Name" value="Chapter{x}">\n<param name="Local" value="{x}.htm">\n</OBJECT>\n' for x in 'ab')+'</UL></BODY></HTML>')
p=Path.cwd()
Path('tmp.ini').write_text(f'hhcfile={p}\\a.hhc\nsourcepath={p}\\\npdffile={p}\\out.pdf\nchmtitle=QA\npagesize=A4\norient=Portrait\nleft=20\nright=20\ntop=20\nbottom=20\nprint_toc=0\nprint_outline=1\nprint_header=0\nprint_footer=0\nversiontype=1\n')
a=sp.run([str(p/'pdf.dll'),str(p/'tmp.ini')],timeout=14,capture_output=True);print(a.returncode,a.stdout[:400],a.stderr[:300])
