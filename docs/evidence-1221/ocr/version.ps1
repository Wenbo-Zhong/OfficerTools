Add-Type -TypeDefinition 'using System;using System.Runtime.InteropServices;public class TessProbe{[DllImport("pvt.cppan.demo.google.tesseract.libtesseract-master.dll",CallingConvention=CallingConvention.Cdecl)] public static extern IntPtr TessVersion();}'
[Runtime.InteropServices.Marshal]::PtrToStringAnsi([TessProbe]::TessVersion())
