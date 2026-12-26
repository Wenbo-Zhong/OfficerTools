# Windows 全量回归与剩余差异

2026-12-26，基于 `d340105` 加本地修改。范围为本项目 Windows x64 源码与独立测试构建。使用合成文件及仓库固定语料，未运行第三方闭源原版。原版历史结论仍以[原有证据](OfficeBox十项取证-2026-12-22.md)为准。

**后续更新**　下列数据保留自修复前。两项 OCR 失败的根因、坐标对照及后续测试见[OCR 混排与四栏回归](OCR混排与四栏回归.md)。

## 修复前回归结果

|轮次|执行方法|通过|有失败或错误的方法|跳过|FAIL 记录|ERROR 记录|
|---|---:|---:|---:|---:|---:|---:|
|[上一轮首次全量](PDF转Office隔离挖空组Multiply核验.md)|666|582|81|3|145|56|
|本轮第一次分组运行|673|666|4|3|4|0|
|本轮最终分组核对|674|669|2|3|2|0|

- 每轮 108 个模块。一个方法可能有多个失败子项，也可能在清理时报错。首轮的 56 条错误含一次类初始化失败，未执行的 4 个方法不计入 666。最终多出的 8 项由这 4 项、上一轮后补的 1 项 Multiply 和本轮新增的 3 项组成。
- 本轮第一次跑完各组时还遇到预览暂停时序、混排、重复字母和四栏 4 个失败。最终取每个模块最近一次完整运行，逐方法与独立 `unittest discover` 清单核对，无重计、无缺失。基础组 258 通过、3 跳过，媒体与扫描 192 通过，PDF 与文档转换 148 通过，OCR 71 通过、2 失败。专项成绩不重复相加。
- 3 项跳过全部沿用已有 macOS 条件，涉及 Pillow 动态库、Darwin 僵尸进程组及原生导航。没有增加平台跳过。Windows 未执行这些 macOS 行为。
- [机器可读记录](assets/windows-regression.json)含组日志哈希、测试清单摘要、跳过与失败的完整名称、样本和程序摘要。原始分组日志保存在本机 `.toolchain/red-full/final/`，上轮和本轮中间失败记录也保留。

## 当时失败的两个 OCR 用例

|输入和入口|原要求|实测与处理|
|---|---|---|
|[中英混排](../tests/test_ocr_alignment.py)，微软雅黑 48 像素，给定转写，真实中文与英文版面检测|37 个非空白字符全部定位|确认 33 个，覆盖率 89.19%。检测器多读出“人”，把“金额”两字框压到“额”上，另有 Total 的 T 和 o 水平交叠 3 像素。4 个框仍被拒绝，未推算坐标。|
|[四栏固定语料](../tests/test_ocr_layout.py)，`8071_093.3B.tif`，300 DPI，PSM 3 再用 11 补行|新增 70 框、21 词，偏移 1424 的核验上下文为 `ust,`|实测新增 85 框、25 词、7 行，上下文为 `st,`。测试在 85 与 70 比较时失败。后续差异由独立检查得到，只计一次失败。|

四栏页原有 2,702 框无移动、无删除。补后 2,787 框无交叠，PDF 底图 3312×2550 像素与输入一致，忽略空白回读 2,787 个字符顺序一致。相同 TSV 和 hOCR 分别输入旧提交 `ccc848f` 与当前补行逻辑，均新增 25 词，偏移一致。取消线程限制或改用通用点积实现也得到相同 TSV。缺少建立原期望时的逐字原始输出，暂不能将差异唯一归因于平台或引擎版本。未删去额外框来凑数，也未调整期望值。

## 根因与修复依据

上一轮的 86 条 PDF 内容断言及 86 条非 PDF 失败或错误记录，在 RC01 源码快照中都能复现。PDF 文件占用的次数随回收时序变化。以下分开记录产品行为与测试环境。

|类别|独立复现|本轮修改和验收|
|---|---|---|
|PDF 文件占用，产品|合成渐变页只读绘图后可改名，运行渐变遍历后关闭文件仍锁定。停用自动循环回收时，正常路径和混合模式回退都留下原生文档引用。|[遍历退出时解除递归闭包自引用](../officertools/engine/pdf_shading.py)，[测试](../tests/test_pdf_shading_sampling.py)检查弱引用及立即改名。上轮 27 个方法共 29 次 WinError 32，本轮为 0。产品不调用强制回收。|
|扫描旋转，产品|17×23 的 RGB 和 RGBA 图旋转 45°，Windows 正弦末位差 1 ULP，两图各 78 个像素受影响，最大通道差 1。|[每幅图只计算一次正余弦](../officertools/engine/scan_rotation.py)。对 −90° 至 90° 每 0.1° 的 1,801 组值做独立有理数区间核对，原两项像素摘要通过。|
|PDF 径向渐变与网格，产品|同一变换 3,721 点中 676 点受单精度乘加顺序影响。四种求值顺序中，仅先舍入 y 乘积再累加 x 乘积、最后平移与原摘要完全一致。|[固定变换顺序](../officertools/engine/pdf_mesh_decode.py)，[径向采样共用](../officertools/engine/pdf_radial.py)。96 组径向、24 组网格摘要全部一致，原 64 和 12 个失败子项归零。|
|PDF 字体，产品|同一子集只加版本字段仍被 Windows 拒绝，只补 name ID 3 即能加载。缺失时 DOCX 和 PPTX 重开均替换字体。|为[嵌入字体](../officertools/engine/pdf_fonts.py)和[变形字体](../officertools/engine/pdf_font_geometry.py)写入按字体区分的唯一标识。原位置、剪切、缩放、竖排及像素要求通过。未安装全局字体。|
|OCR 裁片及重复字母，产品|20×20 纯白裁片被单页、批量识别为下划线。另一合成页中 `III` 被读成 `II`，最后一个框覆盖两根竖笔。|[纯白裁片](../officertools/engine/ocr_geometry/crops.py)保留页序，非纯白仍走识别结果。[重复字母](../officertools/engine/ocr_geometry/latin.py)要求同一行两侧锚点、独立来源词、相同二值笔画与原框吻合。保留检测范围，另记转写范围。单像素差、同形异标签、缺来源、缺锚点、位置占用均不补。|
|命令行及进程，测试|重定向使用本机路径和换行。管道 655,360 字节及摘要正确，仅子进程打印多出 CR。子进程已被作业对象终止后再次按 PID 终止，报 WinError 87。|逐字节比对本机 UTF-8 输出。管道夹具明确输出 LF。进程测试提前持有子进程句柄并检查实际退出，保留暂停、恢复、取消与停止写入断言。|
|幻灯片，测试与环境|独立 C++ 探针在默认搜索顺序加载了不匹配的 MinGW 运行库，二进制输出还会插入 CR。另有两处编译警告转错误和 Node 长命令行 WinError 206。|[Windows 测试程序静态链接并使用二进制输出](../tests/slideshow_cpp.py)，保留 `-Werror`，Node 从标准输入接收脚本。默认 PATH 独立跑幻灯片 124 项全过。Tk 在慢重绘时一次 update 可处理 25% 和 50% 两帧。测试逐个处理事件，25% 暂停及恢复断言连续 3 次通过，未改播放计时。|
|OCR 语料和字体，测试与环境|3 份 Git 文本检出时被转换为 CRLF。微软雅黑 48 像素金额行第一次已正确识别 9 字，旧测试却要求触发空布局重试。|仅为这 3 份固定语料指定 LF，原 SHA-256 通过。保留微软雅黑首轮 9 字核验，另用黑体 38 像素实际触发空布局重试并核验 9 字和标点。无黑体时仍用原默认字体与重试要求，字体或识别器版本差异仍可能影响该测试。|

## 打包入口与像素

独立测试构建未替换默认输出或 RC01。RC01 专项 184 通过、1 项 macOS 跳过，隔离 RGB 挖空 Multiply 新增 3 项通过。通过两个真实 Windows 工具的 `--run` 入口导出，用独立配置的开源办公套件重开并回转 PDF。本轮未重新点击窗口，也未使用微软 Office。

- 两个格式各两页。RC01 各含 2 张图片，当前各含 8 个可编辑形状、0 张图片，Screen 反例仍各保留 2 张。分别修改两个形状、两个标题后复验。
- 与 MuPDF 和 Poppler 的标准渲染对照，每页内部 99,524 个像素，最大通道差 1。Poppler 仍提示缺少 Symbol 与 ArialUnicode 显示字体，标准渲染比较范围限于图形区域。
- 与上轮已通过的 Multiply 实测输出比较，两种格式、编辑前后各两页共 8 页，在 144 DPI 下整页 600×800 RGB 字节全部一致。该项衡量两次回归间的稳定性。
- 单独用中英文子集样本走两个新 EXE，重开均使用内嵌字体，回读“字体子集中文排版 Hgjy”完整，未生成图片。

## 复跑入口

Windows x64，CPython 3.12.10，依赖按 `requirements.txt`。本轮使用 PyMuPDF 1.24.11、Tesseract 5.5.0、MinGW GCC 16.2.0、Node 24.19.0、LibreOffice 26.8.1.1、Poppler 26.09.0。先将开源 Chromium、7-Zip、FFmpeg、编译器、Node 和办公转换程序放入 PATH。OCR 根目录含 `vendor/tesseract/bin` 和 `vendor/tesseract/tessdata`。以下从项目根目录执行。每次创建独立配置目录。完整发现命令等价于本轮按模块分组的测试清单，修复前返回非零。

```powershell
$env:PYTHONUTF8 = '1'
$env:PYTHONPATH = "$PWD;$PWD\tests;$PWD\.toolchain\parity-env"
$py = "$PWD\.toolchain\py312\python.exe"
$env:OFFICERTOOLS_OCR_STAGE = "$PWD\.toolchain\candidate-stage\.toolchain\release-ocr"
$env:TESSDATA_PREFIX = "$env:OFFICERTOOLS_OCR_STAGE\vendor\tesseract\tessdata"
$env:PATH = "$env:OFFICERTOOLS_OCR_STAGE\vendor\tesseract\bin;$PWD\.toolchain\candidate-chm-lab\bin;$PWD\.toolchain\rc01\chromium-qa\unpacked\chrome-win;$PWD\.toolchain\ocr-env\Library\bin;$env:PATH"
$env:OMP_THREAD_LIMIT = '1'
$env:OPENBLAS_NUM_THREADS = '1'
$work = Join-Path "$PWD\.toolchain" ("retest-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $work | Out-Null
$env:APPDATA = "$work\profile"
$env:LOCALAPPDATA = "$work\local"
$env:HOME = "$work\home"
& $py -c "from pathlib import Path; from officertools.engine.chm import browser_executable; assert Path(browser_executable()).name.lower()=='chromium.exe'"
if ($LASTEXITCODE) { throw 'Chromium required' }
& $py -X utf8 -m unittest discover -s tests -p 'test_*.py' -v
```

单独复跑两个红项、专项和实际入口可使用同一环境。下列路径沿用本机独立构建目录。

```powershell
& $py -m unittest -v test_ocr_alignment.AlignmentTests.test_mixed_chinese_layer_confirms_individual_ink_bounds test_ocr_layout.RealSupplementalLayoutTests.test_four_columns_recover_missing_lines_without_moving_existing_characters
$tests = (Get-ChildItem tests/test_*.py | Where-Object BaseName -Match '^test_(photo|slideshow_psk|watermark|chm|dicom|original|ui_catalog|alignment|build_support|automation)').BaseName
& $py -m unittest -v @tests test_document_conversion.DocumentConversionTests.test_chm_chapters_keep_order_images_tables_unicode_and_long_text test_document_conversion.DocumentConversionTests.test_builtin_chm_cross_chapter_anchors_and_missing_destinations test_document_conversion.DocumentConversionTests.test_chromium_chm_modern_css_script_and_cross_chapter_links
& $py -m unittest -v test_pdf_groups.PdfGroupTests.test_isolated_rgb_knockout_multiply_rectangles_are_editable test_pdf_groups.PdfGroupTests.test_inner_multiply_requires_verified_geometry_and_color test_pdf_groups.PdfGroupTests.test_unconfirmed_multiply_alpha_falls_back_without_editability_claim
& $py -X utf8 -m tools.verify_pdf_multiply_knockout "$PWD/.toolchain/red-full/frozen/out/OfficerTools" "$work/verification" --previous "$PWD/.toolchain/rc01/verified/OfficerTools" --pdftoppm "$PWD/.toolchain/candidate-stage/.toolchain/release-vendor/vendor/Library/bin/pdftoppm.exe"
```
