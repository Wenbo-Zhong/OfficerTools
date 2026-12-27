# 重叠路径软蒙版的 Word 与 PowerPoint 验证

2026-12-27，Windows x64。对比 [6697b19](https://github.com/Wenbo-Zhong/OfficerTools/commit/6697b1977910e7bd1fe9f1326bae67436abc6345) 对应的[上一轮独立包](Windows后续对齐验收.md)和本轮源码 CLI。旧包主程序 SHA-256 为 `176cf36049599f470c2c01305f281461811eb7e1d684b76a399a01c6ee0dd148`。全部样本用代码合成，未调用 OfficeBox 或 Microsoft Office。

## 原先的回退

原来只要多层蒙版出现彩色分组、轮廓、剪裁或传递函数，就可能将整个蒙版对象保留成图片。10 页输入在旧包的 DOCX 和 PPTX 中各有 **10 处图片**。若干页面外观相同，压缩包实际各有 7 个图片文件。

新实现沿用 pypdf 4.3.1、PyMuPDF 1.24.11 和 pyclipper 1.4.0。每种格式现在都保留 **52 个可编辑图形、0 张图片**。20 个图形来自原本可编辑的背景与标记，新增 32 个带透明度的可见区域。可以改变这些区域的填充颜色。原始蒙版、被覆盖的图层和传递函数没有变为 Office 控件。

## 适用范围和核验

1. [蒙版解析](../officertools/engine/pdf_masks.py)只处理隔离、非挖空的组。多层 Alpha 蒙版须显式声明 DeviceGray、DeviceRGB 或 DeviceCMYK。允许实色填充的矩形、直线和三次曲线构成的闭合轮廓、奇偶镂空、变换和剪裁。沿用 2～32 个绘制对象和 1024 条指令的上限。
2. [区域合成](../officertools/engine/pdf_group_composite.py)先拆分空间交叠，再合成覆盖率。以 60% 和 80% 为例，交叠部分的覆盖率为 80% + 60% × 20% = 92%。Alpha 蒙版只依赖覆盖率，黑色和有色填充均可参与计算。亮度蒙版仍只对黑色背景上的白色灰度矩形使用这一规则。
3. 多层蒙版现在允许零输入映射到零的平滑传递函数。先合成各区域，再按 8 位覆盖率查询[已有的传递表](../officertools/engine/pdf_mask_transfer.py)。平方函数作用于合成值时，单层与交叠部分分别得到 91、163、214 三档透明度字节。先把两层各自平方再合成会算错重叠部分。
4. 在隔离的原对象上多点检查预乘 RGBA。同一连通区取样不一致、任一通道偏差超过 2 级、交集过窄或无法证明覆盖率时仍保留局部图片。

## 对照结果

[合成用例](../tests/test_pdf_path_masks.py)覆盖 RGB、CMYK、奇偶镂空、斜边、变换后剪裁、两类平方传递、三层重叠、曲线与镂空叠加平方传递。把原生图形的 32 处红色填充改为洋红，改写 10 个标题，再用本地开源办公组件分别重开原件及修改副本并转回 PDF。各页检查两层的单独区域、交叠区域、背景以及孔洞。输入 PDF 独立交给 MuPDF 与 Poppler 在 144 DPI 下渲染。

| 每种格式 10 页 | 最大通道平均绝对差 | 双向一像素邻域误差 | 内部最大通道差 |
| --- | ---: | ---: | ---: |
| DOCX | 1.03763 | 0.84447 | 3 |
| PPTX | 1.00084 | 0.85168 | 3 |
| 通过条件 | < 6 | < 2 | ≤ 3 |

覆盖率随斜边和曲线变化。每个内部像素须在参照图的 9×9 像素邻域内颜色恒定。由参照图独立划分，导出结果不能影响取样范围。每页至少检查 102,797 个内部像素，整块区域含边缘的误差仍计算。Poppler 提示找不到 Symbol 和 ArialUnicode 显示字体。字体排版不计入图形区域误差。

负例逐页要求保留标题和两个原生图形，仅把不可靠对象保留为图片。包括非零传递背景、彩色亮度蒙版、描边、源图形额外透明度、0.25 磅窄交叠、陡变传递、33 层和缺少组颜色空间。渐变混合路径、嵌套对象仍需单独判断，本轮没有扩大这些场景的支持范围。

## 复验命令

在项目根目录执行，Python 使用项目环境，`$Previous` 为上一轮解压出的 OfficerTools 目录。传入 `-` 走本轮源码，替换为新的 OfficerTools 目录可验证新启动器。每次生成独立证据目录，保留输入、输出、修改副本、回转 PDF、渲染图、日志和 results.json。

```powershell
$env:PYTHONPATH = "$PWD;$PWD/tests"
$Poppler = Join-Path $Previous "vendor/Library/bin/pdftoppm.exe"
python -B -m unittest -v test_pdf_path_masks test_pdf_masks
python -B -m tools.verify_pdf_path_masks - .toolchain/pdf-path-replay --previous $Previous --pdftoppm $Poppler
```
