$a=[reflection.assembly]::LoadFrom("$pwd\pdflib.dll")
foreach($name in "PDFToDoc","PdfToPPT"){
foreach($m in $a.GetType("PdfConvertor.$name").GetMethods(26)){
 if ($m.Name -notlike "Convert*"){continue}
 "$name $($m.Name)"
 $b=$m.GetMethodBody().GetILAsByteArray()
 [BitConverter]::ToString($b)
 for($i=0;$i -lt $b.Length-4;$i++){
 if($b[$i] -in 0x28,0x6f,0x73){try{"$i "+$m.Module.ResolveMethod([BitConverter]::ToInt32($b,$i+1)).ToString()}catch{}}
 }
}}
