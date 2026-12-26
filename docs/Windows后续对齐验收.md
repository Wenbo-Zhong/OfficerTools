# Windows 后续对齐的复验方法

以 `d840d6a` 为源码基线。各专项的样本和原版差异见[对齐状态](OfficeBox功能对齐状态.md)。全部新增能力复用现有组件，未引入新的必装运行库。以下命令从仓库根目录运行，产物和复验目录应分别使用独立的新目录。

## 独立候选包实测

2026-12-26，Windows x64，Python 3.12.10，PyInstaller 6.14.2。未修改默认包、RC01 或 RC02。候选包使用新编译的主程序和播放器。直接重编启动器后发现 80 个文件的 PE 时间戳和校验和各有两个字节改变，其他字节相同。用此前验证的启动器模板与本轮图标生成入口，80 项 SHA-256 全部与 RC02 相同。

| 检查项 | 结果 |
| --- | --- |
| ZIP | 2,833,061,188 字节，SHA-256 为 `8e302b05a0ca6707a5324383c4c0d21299d76db4f00328fe33e7f0f653670eaf` |
| 解压复核 | 3,008 个文件共 3,252,538,100 字节。除校验清单自身外均逐项比对，随附源码 ZIP 内 773 个文件逐一核对。 |
| 主程序 | SHA-256 为 `176cf36049599f470c2c01305f281461811eb7e1d684b76a399a01c6ee0dd148` |
| EXE/SCR 模板 | SHA-256 为 `ec8feed5a33680ef82e15bebb3cb57fdab4cbdcaadd6e56cc52d03e74ea4bd0e`。与源码包内的编译记录、当前 C++ 源文件和转场规则一致。 |
| 包内界面与入口 | 水印、CHM、照片、PSK、DICOM 五项全部通过。空 PATH 下水印修补保留未选页和区外像素。PSK 默认计时和 7%、51 毫秒、关闭精确计时两组都可回读。 |
| PDF 导出 | Word、PPT 各 38 页，每种格式含 120 个混合色块和 36 个蒙版色块，正例内嵌图片为 0，反例各保留 2 张。改色重开后可见变化。对照 MuPDF 和 Poppler，内部通道最大差分别为 1 和 2。Poppler 提示缺 Symbol 和 ArialUnicode 字体，像素统计仅涵盖指定图形区域。 |
| 冻结版 OCR | 自动选择 Vulkan 和 RTX 4070 Laptop GPU。实跑 Qwen 混排得到 37/37，逐字、选择框、文字层及 300 DPI 像素均符合基线。另以固定转写核对四栏 2717 + 70 = 2787 框、21 个新增词和 6 个新增行，仍缺 357 框。 |
| 解压后再测 | 纠偏的五组输入全部通过。两种 DOC 布局均可重新导入并保留选页。OpenJPEG 独立生成 16 个双帧 DICOM，经随包解码后导出的 32 张 PNG 共 294,912 个通道值逐个符合预期。 |

实际重开 Word 和 PPT 用的是本地开源文档组件，未测试 Microsoft Office。各专项只证明列出的样本。生成 ZIP 后仅更新仓库里的验收记录、README 效果计数、警告文案测试和独立复验脚本。应用程序、打包代码和播放器源码与包内版本一致。

## 源码回归结果

Windows 下分组覆盖全部 119 个测试模块。751 项按测试名去重后，**748 通过、0 失败、0 错误、3 跳过**。三个跳过项仅适用于 macOS，分别检查动态排版库的安装名称与许可、已退出进程组的信号处理，以及原生搜索与 PDF 翻页快捷键。

| 组别 | 通过 | 跳过 |
| --- | ---: | ---: |
| OCR | 83 | 0 |
| PDF 与文档 | 158 | 0 |
| 幻灯片 | 129 | 0 |
| 录屏、桌面与跨工具对照 | 36 | 0 |
| 扫描 | 51 | 0 |
| DICOM | 97 | 0 |
| 相似照片 | 27 | 0 |
| CHM 独立模块 | 11 | 0 |
| 界面、自动化与水印 | 71 | 1 |
| 构建、组件与其余模块 | 85 | 2 |

PDF 与文档组首轮 157 通过、1 失败。失败项要求旋转文本警告显示第三方组件名称，与当前界面文案冲突。更新测试以核对完整的页码、旋转文本框兼容提示和核对建议，并断言不显示组件名。文字、旋转角度、无嵌入图片与回转像素断言保留。重跑完整 test_pdf_text_layout 模块的 4 项全部通过，按相同测试名替换首轮结果，其他 154 项沿用首轮。上表不重复计算专项、二次运行或候选包验证。

## 扫描纠偏

在 `pdf-deskew` 中，`page-rotations` 表示顺时针转向，`page-skew` 表示逆时针为正的纠偏角。两者可叠加，显式值分别覆盖自动方向与估角。格式例如 `1:90,3-4:0` 和 `1:4.9,2:-5.1`。页码按原文件从 1 开始。重复指定、越界、纠偏角绝对值超过 90° 或小数超过一位会报错。

- 合成 1000×1300 TIFF 在 4.9° 和 5.1° 下分别输出 1107×1380、1111×1383。说明只改变角度就能出现这两组尺寸，无法确定原版当时读入的角度、配置或解码状态。
- 逐页指定 ±45° 时方形逆推裁剪存在多解，旧搜索可能只保留 1 像素宽。此时保留完整旋转画布，并提示原因。自动估角与历史尺寸搜索测试不变。
- 在独立图片模式下，原图 120×160 中直径 80 的圆，原地旋转 90° 后曾显示成 60×106。修复后在原放置框内等比居中，72 DPI 下为 60×60，288 DPI 下为 240×240。共用底图的几个页面可独立处理。保留既有 PDF 绘制矩阵，不纠正文件本身的拉伸。
- 竖排估角只转动采样图。向量化前后的 Hough 投票在 44 组合成输入上一致，单次投票基准约 2.42 秒降至 0.44 秒，不能外推为整份文档的加速比。

## 图像和文档

- PDF 里的独立图片可使用 `stream-md5` 比原始流、`pdf-exact` 比解码像素，或 `pdf-similar` 复用相似评分。独立软蒙版核对可选。默认预览。
- `scan-repair` 只处理整页单张、无旋转和翻转、无蒙版的 8 位 DeviceGray 或 DeviceRGB 底图。工具拒绝不符合条件的页面。拖动选择按第一份文件的首个所选页换算原始像素。其余所选页共用坐标。矩形不能碰边，不能覆盖完整的 128×128 实心区。更大范围可用同尺寸纯黑白蒙版精确标出笔画。
- FFmpeg 的 removelogo 在局部补背景。只将选区内像素粘回，避免 YUV 色度转换影响周围内容。对照图左为原图、右为近似修补。正式导出另存 PDF，对共用图片的未选页保持原引用。无法还原文字，嵌入对象也可能仍存在，不可用于脱敏。
- PDF 转 Word 的 `word-format=doc` 用临时 DOCX 经本地转换程序另存为旧版 Word 二进制，检查文件签名。两种布局都使用含中文路径的选页样本，并回转到 PDF 核对文字。DOCX 仍为默认值。取消、无效输出和同名文件有独立测试。

## Windows 屏幕几何

模拟主屏 3840×2400、副屏 1920×1080 位于左上方，合并区域为 `-1920,-320,5760,2720`。框选遮罩使用 Tk 绝对位置，避免把负号解释为距右边或下边的距离。跨屏区域使用一个 gdigrab 输入。只将生成的合成图送入 FFmpeg 滤镜，131×63 补到 132×64，原范围和接缝像素不变。用模拟进程验证选取后、暂停恢复前和录制中改变布局。未启动真实屏幕采集或录音，真实跨 DPI、设备断开、混音和文件尾部仍需多设备验证。

## 复验入口

在 Windows Python 3.12、项目依赖和开源组件就绪的环境运行。专项采用 `python -B -m unittest -v` 加模块名，需把 `tests` 加入 PYTHONPATH。全量可使用 `python -B -m unittest discover -v -s tests`。本轮分模块组运行，按模块去重统计。

```powershell
python -B -m unittest -v test_scan_page_overrides test_scan_pdf_images test_desktop_regions test_recording_alignment
python -B -m unittest -v test_scan_watermark_repair test_watermark_matching test_original_alignment_ui test_word_legacy
python -B -m unittest -v test_dicom_j2k_color test_photo_transparency test_slideshow_html_playback test_build_support
python -B -m tools.verify_ocr_display_lines $OcrEvidence
python -B -m tools.candidate_windows $Package $Evidence --seven $SevenZip
python -B -m tools.verify_windows_exports $Package $Evidence --component $Converter --encoder $OpenJPEG
python -B -m tools.candidate_ocr --root $Package --evidence $FixedOcr
python -B -m tools.verify_pdf_multiply_knockout $Package $Blends --pdftoppm $Poppler --all-blends
python -B -m tools.verify_pdf_multiply_knockout $Package $Masks --pdftoppm $Poppler --solid-masks
```

其中 `$Package` 是解压后的 OfficerTools 文件夹，`$SevenZip` 仅用于测试 CHM 输入，发布包为 ZIP。`$Converter` 为本地 soffice.exe，`$OpenJPEG` 为测试用 opj_compress.exe，`$Poppler` 为 pdftoppm.exe。运行长页专项前将 `OFFICERTOOLS_OCR_STAGE` 指向含 vendor/tesseract 的目录。各证据目录须位于包外。打包前重编播放器，验证 source.zip 内的 C++、生成规则头文件和播放器 SHA-256。旧模板和新源码不配对时停止打包。
