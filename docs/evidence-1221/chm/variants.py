from pathlib import Path
import subprocess as sp,sys,shutil,pymupdf as f
dest=Path(sys.argv[1])
for test in ['normal','missing','toc']:
 if test=='missing':Path('a.hhc').write_text((dest/'a.hhc').read_text().replace('b.htm','absent.htm'))
 else:shutil.copy(dest/'a.hhc','a.hhc')
 Path('test.ini').write_text(Path('tmp.ini').read_text().replace('out.pdf',test+'.pdf').replace('print_toc=0','print_toc='+str(int(test=='toc'))))
 try:
  a=sp.run([str(Path.cwd()/'pdf.dll'),str(Path.cwd()/'test.ini')],timeout=6,capture_output=True)
  print(test,a.returncode,a.stdout,a.stderr)
  if Path(test+'.pdf').exists():
   shutil.copy(test+'.pdf',dest);d=f.open(test+'.pdf');print(d.get_toc(),[(p.get_text(),p.get_links()) for p in d])
 except sp.TimeoutExpired: print(test,'timeout')
