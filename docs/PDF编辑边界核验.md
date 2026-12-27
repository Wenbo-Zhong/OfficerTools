# PDF 转 Word 与 PowerPoint 的纯灰度亮度蒙版

## 改变了什么

同一份 12 页合成 PDF 分别交给上一轮 Windows 冻结版和本轮源码 CLI。定位版 DOCX、可编辑版 PPTX 都从 12 个局部图片位置降到 0 个，原生图形从 24 个增至 46 个，12 个标题仍可选中、修改。新增 22 个图形的填充色和透明度可以在 Office 文件里直接编辑。原 PDF 的路径裁剪与蒙版已经合并，无法再单独拖动原蒙版。

| 每种格式分别计数 | 局部图片位置 | 去重后媒体 | 原生路径 | 可编辑标题 |
| --- | ---: | ---: | ---: | ---: |
| 上一版 12 页正例 | 12 | 9 | 24 | 12 |
| 本轮 12 页正例 | 0 | 0 | 46 | 12 |
| 本轮 14 页负例 | 14 | 11 | 28 | 14 |

## 何时可以保留编辑

入口为 `pdf-to-word` 的 `word-mode=positioned` 和 `pdf-to-ppt` 的 `ppt-mode=editable`。两者都经 `page_objects` → `editable_mask` → `_solid_mask_regions` 处理。此次在 `officertools/engine/pdf_masks.py` 增加 `_gray_mask_fields`，对隔离、非挖空、黑底的 DeviceGray 亮度软蒙版做以下检查。

1. 用 pypdf 读取 `g` 的原始灰度并跟踪 `q`、`Q` 对图形状态的保存和恢复。用显示 RGB 反推灰度会引入颜色转换误差。例如合成样本的 `.6 g` 在 PyMuPDF 绘图列表中显示为约 0.664 的红色分量，但蒙版亮度取 0.6。
2. 由 PyMuPDF 提供填充透明度和路径，逐次检查颜色与路径数量一致。用 pyclipper 对实际裁剪轮廓判交，按填充规则保留孔洞。即使两个外接矩形相交，孔内独立图形仍能导出。混合灰度的实际填充区一旦重叠就回退。原来可处理的白色矩形重叠仍走已有透明度分区。
3. 各区域没有重叠时，黑底上的覆盖率为灰度乘以填充不透明度。按原有 8 位规则取值，再应用合格的传递函数。例如 `.8 g` 的平方传递得到 163，`.6 g` 得到 91。然后与单一纯色源填充求交。由已有 `native_region_colors(..., verify_fill=True)` 在各连通区域核对原生预乘颜色和透明度。区域不足以取两个内部点、颜色不符或运算超限时保留局部图片。

正例覆盖单路径、两处不同灰度、开孔、斜边、曲线、孔内独立填充、两级填充透明度、平方传递、剪裁、坐标变换、嵌套状态恢复和半透明白色矩形。另用空资源字典下的 1、32、33 条分离色带检查数量边界，前两种保留原生图形，第 33 条触发整个蒙版对象回退。这三页属于源码单元测试，未计入上表。

负例包括普通重叠、仅 0.25 磅的重叠、穿出孔洞、过窄区域、变换后重叠、描边、彩色绘制、RGB 组、额外源透明度、Multiply 混合、挖空、非黑背景、陡变传递和 33 次绘制。这 14 页逐页检查保留 1 个图片位置、2 个原生图形和标题。没有扩大混合灰度交叠、彩色亮度组或任意混合模式的支持范围。

## 重开与像素对照

检查所有红色图形在 OOXML 中写入的透明度，另存副本时把这些实色填充改为洋红色并改写标题。由开源办公程序分别打开原输出和修改副本，转回 PDF。逐页检查两个标题版本、改色位置、背景和孔洞。对未改色回转 PDF 与输入的 MuPDF、Poppler 渲染逐一比较，合计 48 组。

| 输出与输入参照 | 最大通道平均绝对差 | 双向一像素邻域误差 | 内部最大通道差 | 每页最少内部像素 |
| --- | ---: | ---: | ---: | ---: |
| DOCX 对 MuPDF | 0.82778 | 0.73879 | 2 | 104,036 |
| DOCX 对 Poppler | 0.50058 | 0.37055 | 1 | 103,591 |
| PPTX 对 MuPDF | 0.83506 | 0.73385 | 2 | 104,036 |
| PPTX 对 Poppler | 0.51510 | 0.37055 | 1 | 103,591 |
| 沿用的通过条件 | < 6 | < 2 | ≤ 3 | ≥ 99,524 |

复用 `tools.verify_pdf_path_masks.compare`。每页以 144 DPI 检查 390 × 310 像素区域。前两项包括边缘，内部取样只由参照图的 9 × 9 恒色邻域确定。Poppler 提示未找到 Symbol 和 ArialUnicode 显示字体。标题在图形对照区外，以文本重开和改写单独核对。未测试 Microsoft Office 和原版 OfficeBox。

## 复验记录

本轮 4 个新增测试和 7 个既有测试全部通过，含前两轮的 20 个渐变负例、8 个路径负例和白色矩形交叠回转。先对照上轮冻结版和本轮源码 CLI，再对照新旧 Windows 冻结程序。两轮的输入哈希、DOCX 和 PPTX 结构计数、透明度、负例与回转比较记录逐项相同。全量结果见[功能对齐状态](OfficeBox功能对齐状态.md)。

| 文件 | SHA-256 |
| --- | --- |
| 本轮办公工具箱.exe | `7395c9c3f5ecd13b72ace1cdc3461dc01eab6b7e4095aeb3c5d044ffb0736538` |
| 上轮办公工具箱.exe | `57D153CB29AAD739E11DCFFC6546B8BA2F036E6F4D665F0BE7B739C28B1CF4DA` |
| 上轮 PDF转Word.exe | `7F5604A5558E3E9FDE43512523E6336593E538CB530394DDEB9B53A9D49B95B3` |
| 上轮 PDF转PowerPoint.exe | `60687CC63A37B1289A0321E830EC6C476A43BF3AEAA0D84EBC4C5DAAA21BC80E` |
| gray.pdf | `9BC08BB31BD1BFB9618F4D7E33EBD21553E651726B804503F1F385719143325D` |
| negative.pdf | `90378744AC55138FF9138CB1B8E472746862552CE13928B5AFAA39628D2B428C` |

在项目根目录使用安装了测试依赖的 Windows Python，并确保开源办公程序可用。脚本每次创建独立的 `gray-masks-*` 目录，保留输入、参照、输出、改色副本、回转 PDF、日志及 `results.json`。将参数 `-` 换成另一版解压目录可测试冻结入口。

```powershell
$Previous = Join-Path $PWD ".toolchain/parity-next/ci/cli/OfficerTools"
$Poppler = Join-Path $Previous "vendor/Library/bin/pdftoppm.exe"
$env:PYTHONPATH = "$PWD;$PWD/tests"
python -B -m unittest -v test_pdf_gray_masks test_pdf_stacked_masks test_pdf_path_masks test_pdf_masks.PdfMaskTests.test_unverified_multiple_masks_stay_local test_pdf_masks.PdfMaskTests.test_overlapping_rectangular_soft_masks_keep_editable_alpha_regions
python -B -m tools.verify_pdf_gray_masks - .toolchain/parity-third/pdf --previous $Previous --pdftoppm $Poppler
python -B -m tools.verify_pdf_gray_masks $Current $Evidence --previous $Previous --pdftoppm $Poppler
```
