$a=[reflection.assembly]::LoadFrom("$pwd\pdflib.dll")
foreach($pair in "PDFToDoc Convert doc","PDFToDoc ConvertToDOCX docx","PdfToPPT Convert pptx"){
 $c,$m,$e=$pair.Split(" "); $method=$a.GetType("PdfConvertor.$c").GetMethod($m);$e
 $method.Invoke($null,@("$w\probe.pdf","$w\probe.$e"))
}
[appdomain]::CurrentDomain.GetAssemblies()|Where-Object FullName -Match 'Aspose'|ForEach-Object FullName
