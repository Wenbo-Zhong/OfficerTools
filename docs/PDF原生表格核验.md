# PDF 转 PowerPoint 原生表格核验

2026-12-27，Windows。使用项目自建 PDF 和临时冻结程序，基线为 [6cfaea8](https://github.com/Wenbo-Zhong/OfficerTools/commit/6cfaea84c416e0a7af42c9517a4c008e696ac7d2)。只核验本项目的转换和开源办公组件实际重开结果，未运行 OfficeBox 或 Microsoft Office。

## 使用方式

1. 在「PDF 转 PowerPoint」选择 `editable`，勾选「转换为可编辑表格」。命令行可传入 `ppt-mode=editable ppt-tables=1`。
2. 查看结果中的表格数量。在演示文稿中点击表格，可以直接选择、修改单元格。形如 `00123` 和 `=1+1` 的内容原样作为文本保留。
3. 未通过核对的表格沿用原有线条、图片与文本框。旧任务默认关闭该选项，`visual` 模式下控件不可用。「增强编辑」开关可以独立使用。

## 如何避免错误合并

- [表格识别](../officertools/engine/pdf_ruled_tables.py)沿用 PyMuPDF 的线框检测和项目的合并单元格还原。核对每个网格位置恰好属于一个矩形单元格，并把边线按行列交点拆成短边，逐一核对原始 PDF 笔画。允许的端点差不超过 0.02 磅。支持独立直线、多个单元格矩形及同一绘图对象中的多条实线。
- 只在直接提取对象且无特殊外观回退的页面尝试。需有 2 至 64 列、2 至 256 行，最多 1,024 个网格位置，行高和列宽至少 8 磅。要求不透明、同色同宽的连续实线，线宽 0.25 至 4 磅。至少两个且不少于一半的锚定单元格有文字。保留空白格。只接受能完整放入单元格、文字内容与提取结果一致的单段水平文字。
- 两张候选表互相接触、格内有图片或填色、出现斜线或额外装饰、虚线、局部缺边、文字跨格、特殊字距、多行或旋转文字时，保留原对象。表外粗线按实际绘制范围判断。只检查中心线会遗漏覆盖到表内的粗线，转换后的绘制次序可能把第一列文字盖住。
- [原生表格写入](../officertools/engine/pdf_ppt_table.py)复用 python-pptx，按缩放后的边界坐标计算列宽和行高，先合并再写入文字和四边样式。先完成整个表格，成功后才移除原文字和线条。拒绝整行都由前行合并延续而来的结构，实测这类表格重开时可能跳到左上角并丢失后续内容。
- 字体许可、字形映射或原始字距可能限制编辑。实际重开时，文件中精确写入的 1 磅线条可能显示为约 0.85 磅。修改内容后如超出格宽，仍需手动调整列宽或字号。

## 验收结果

[集成测试](../tests/test_pdf_ruled_tables.py)和[写入测试](../tests/test_pdf_ppt_table_writer.py)覆盖实际 Tk 开关及其工作线程、旧模式、不同合并方向、空格、文本格式、透明背景以及出错回滚。正式验收使用源码 CLI 和 `tools/PDF/PDF转PowerPoint.exe` 两个入口。7 页包含普通线框、横向及纵向合并、矩形边框、空白格、同一对象多段描边、同页两表、中文表头。

| 检查 | 结果 |
| --- | --- |
| 上版和本轮默认可编辑模式 | 每页对象树相同，均无原生表格 |
| 开启表格选项 | 7 页共 8 个原生表格，原始格线和文字无重复，同时保留表外独立标题和装饰线 |
| 再次编辑 | 逐表把 `=1+1` 改为 `9001`，独立生成同样改值后的 PDF 参照。原件和改后副本均重开并转回 PDF |
| 17 页反例 | 与关闭选项的输出逐页比较，所有形状树 XML 均一致 |

沿用既有字形几何测试的 300 DPI 和阈值。每页对照全部非空白字符及其顺序，并用原 PDF 的完整着墨范围对比像素。两次验收使用相同参照，不重复累计。这里的原点偏差是二维距离，像素差按最差通道计算。

| 版本 | 可见字符数 | 原点最大偏差，磅 | 最大平均绝对差 | 最大双向单像素邻域差 |
| --- | ---: | ---: | ---: | ---: |
| 原件回转 | 305 | 0.08701 | 1.60827 | 0.16728 |
| 改值回转 | 305 | 0.08701 | 1.51886 | 0.07104 |
| 通过条件 | 字符及顺序一致 | < 0.4 | < 6 | < 1.5 |

## 缺字的单独修复

有些 PDF 引用的字符没有对应字形，提取结果可能含 XML 1.0 无法写入的字符。用只含 123 的嵌入字体写出 1234，原输入经提取得到 123 和一个 U+0000。上版连续排版和按位置 Word 均会中断。现在仅在写入 Office 时用 U+FFFD 标记该位置并提示校对，不补猜原字。合法的制表符、换行、中文及增补字符保留。

[缺字测试](../tests/test_pdf_unmapped_text.py)检查两种 Word 模式及可编辑 PPT，分别开关增强编辑。冻结入口的六种组合均写入 `123�`。按位置 Word 与可编辑 PPT 各保留一处局部图片，对应文字分别隐藏或全透明。连续排版 Word 直接显示替代字符。源 PDF 哈希保持不变。

## 复验

在 Windows 项目根目录使用项目 Python 3.12 测试环境和本地开源办公组件。每次运行另建目录留存输入、输出、改值副本及回转结果。

```powershell
$env:PYTHONPATH = "$PWD;$PWD/tests"
$Previous = Join-Path $PWD ".toolchain/parity-office/ci/frozen/OfficerTools"
$Current = Join-Path $PWD ".toolchain/parity-native/ci/final/frozen/OfficerTools"
python -B -m unittest -v test_pdf_ruled_tables test_pdf_ppt_table_writer test_pdf_unmapped_text
foreach ($Target in @("-", $Current)) {
    python -B -m tools.verify_pdf_ppt_tables $Target .toolchain/parity-native/recheck --previous $Previous
    if ($LASTEXITCODE) { throw "核验失败 $Target" }
}
```

| 输入 | SHA-256 |
| --- | --- |
| 7 页表格 | `84df37f33d3569313a75b3bece683f6728e5297872495d06f1eee7aeb6ded00a` |
| 17 页反例 | `77de2297dc2649dab0f550f6d4eef37be7b14b6f05df6f55e30d40b4af317526` |
| 改值参照 | `ed8ebd313d83353b1dc43fdb74f5fc14bdc743986b97f07e65cad64b0667c8e7` |
| 缺字样本 | `305d1c4fa3ae736c05d167488f5ad4ef85327db9e3d212c717ad3519d1517e9b` |
