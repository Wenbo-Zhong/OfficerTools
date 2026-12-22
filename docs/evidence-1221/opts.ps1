$a=[reflection.assembly]::LoadFrom("$pwd\Aspose.Pdf.dll")
[enum]::GetName($a.GetType("Aspose.Pdf.SaveFormat"),1)
[enum]::GetName($a.GetType("Aspose.Pdf.DocSaveOptions+DocFormat"),1)
foreach($n in 'DocSaveOptions','PptxSaveOptions'){
 $c=[Activator]::CreateInstance($a.GetType("Aspose.Pdf.$n"))
 $c | Format-List Mode,Format,RecognitionMode,RecognizeBullets,RelativeHorizontalProximity,ImageResolutionX,ImageResolutionY,SlidesAsImages,SaveFormat
}
