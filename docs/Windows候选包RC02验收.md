# Windows x64 候选包 RC02 验收

基线为 `d340105` 加工作树修改。构建使用 CPython 3.12.10、PyInstaller 6.14.2、仓库 Windows spec 和已核对源文件的 RC01 原生启动器模板。重新生成图标和主程序，80 个工具入口共用一个运行环境。构建目录与 RC01、默认 `dist` 和 `build` 分开。

包内源码快照在 ZIP 生成前写入。最终 ZIP 的 SHA-256、解压验收结果与运行日志另存于 ZIP 旁的验收记录。复验时以当前 ZIP 的哈希匹配相应记录。

## 源码基线与定位边界

[源码全量回归](OCR混排与四栏回归.md)覆盖 681 项，678 通过，0 失败，0 错误。沿用 3 项 macOS 专用跳过，涉及动态库、僵尸进程组和导航。OCR 的 80 项全部执行。打包测试单列，不计入这 681 项。

|检查|依据与通过条件|
|---|---|
|真实 CPU 识别|在原样解压目录启动图片 OCR，使用内置的 llama.cpp、Qwen3.5-2B、Tesseract 和确认模型。混排样本正文逐字相同，含标题的文本文件完整，37 个非空白字符全部定位。检查 JSON、文字层和原底图。|
|固定转写对照|在独立测试副本中保留主程序、图片入口和 Tesseract 文件的哈希。仅用本机回环响应器提供已知转写，不改变原 ZIP 或解压目录。核对输入图、字符、偏移、墨迹框、选择框和输出 PDF。此项不衡量模型转写能力。|
|混排|1000×400 合成图，37/37。特别检查“金”“额”和 `Total` 的前两个字母。|
|四栏|仓库固定图文 `8071_093.3B`。主布局 2717 框，补行新增 70 框、21 词、6 行。原有 2787 个最终框均须保留，无相交墨迹框。全文 3144 个非空白字符中有 357 个没有独立定位，仍应保留在转写中。|
|五项入口|按 [RC01 验收](Windows候选包RC01验收.md)复跑水印预览、取消及旧任务，CHM 目录，PSK 导入导出，重复照片分组和 DICOM 彩色边界。核对启动器与主程序哈希、控件日志、输出和原输入哈希。|
|Word、PowerPoint|用两页合成 PDF 核对隔离 RGB 挖空组内的 Multiply。每种格式要求 8 个原生图形、0 张图片，Screen 反例保留外观。用开源办公套件修改前后重开回转，比较 144 DPI 像素及历史结果。|
|包结构与归档|检查路径唯一性、ZIP 校验、逐文件 SHA-256、应用源码清单、依赖来源、模型和许可文件。安装目录保持完整，主程序和工具入口不能单独移走。|

## 独立复验

先校验旁附的 `SHA256.txt`，在新目录解压完整 ZIP，再单独解开 `sources/OfficerTools-source.zip`。以源码内的 `OfficerTools` 为工作目录，使用已安装项目依赖及 PyInstaller 的 64 位 Python 3.12。测试仅使用合成输入与仓库语料，需要 Windows 交互桌面、与基准相同的微软雅黑及开源 7-Zip。以下目录按本机位置调整，记录目录使用新路径。

```powershell
$pkg = 'D:\RC02\OfficerTools'
$qa = 'D:\RC02\evidence'
python -X utf8 -m tools.candidate_windows $pkg "$qa\ui" --seven 'D:\7-Zip\7z.exe'
python -X utf8 -m tools.candidate_ocr --root $pkg --evidence "$qa\ocr"
python -X utf8 -m tools.verify_pdf_multiply_knockout $pkg "$qa\multiply" --previous 'D:\RC01\OfficerTools' --pdftoppm "$pkg\vendor\Library\bin\pdftoppm.exe"
```

在固定转写测试生成的混排 PNG 上，另从原样解压包启动完整 CPU 路径。下例用 `$image` 指定这份图片。比对 `*.alignment.json` 的 `transcript` 及 `characters`。汇总文件 `ocr.txt` 首行还含文件名标题。

```powershell
$image = (Get-ChildItem -LiteralPath "$qa\ocr\mixed" -Filter '*.png' -File | Select-Object -First 1).FullName
$process = Start-Process -FilePath "$pkg\tools\识别\图片OCR.exe" -ArgumentList @('--run', "files=`"$image`"", 'engine=qwen', 'backend=cpu', 'lang=auto', 'layout-lang=chi_sim+eng', 'psm=6', 'output=both', 'dpi=300', 'qwen-layer=aligned', 'qwen-granularity=character', "--out=`"$qa\cpu`"") -Wait -PassThru -WindowStyle Hidden
if ($process.ExitCode -ne 0) { throw "OCR exit $($process.ExitCode)" }
```

本轮不验证 GPU、四栏全文自由转写、第三方闭源原版、微软 Office、真实音频播放或录制。测试响应器只在独立验收目录构建，不进入成品运行目录。
