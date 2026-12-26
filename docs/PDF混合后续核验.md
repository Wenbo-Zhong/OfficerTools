# PDF 转 Word 和 PowerPoint 的组内混合与重叠软蒙版

Windows 源码的按位置 Word 和可编辑 PowerPoint 新增两类可编辑区域。继续使用 pypdf 4.3.1、PyMuPDF 1.24.11 和 pyclipper 1.4.0，没有增加运行时依赖。**可修改的是最终可见的色块。** 移动色块不会恢复被覆盖的原图，也不能在 Office 中切换原 PDF 的混合模式或修改原蒙版。

## 哪些对象可以编辑

1. 隔离挖空组显式指定 DeviceRGB、组外 Normal、组内纯 RGB 矩形填充。每个填充的起始背景透明，后绘制的矩形替代先前矩形的对应区域。只拆开渲染器为单个填充产生的包装，且模式必须在源操作中出现。覆盖 Multiply、Screen、Overlay、Darken、Lighten、ColorDodge、ColorBurn、HardLight、SoftLight、Difference、Exclusion、Hue、Saturation、Color 和 Luminosity。保留源填充不透明度与组不透明度的乘积。
2. 单一不透明填充使用隔离、非挖空、DeviceGray 空间的矩形软蒙版。允许 2 至 32 个矩形重叠。Alpha 蒙版使用覆盖率，亮度蒙版仅接受黑色背景上的白色填充。两次半透明填充重叠时，覆盖率按后一次覆盖率加上前一次未被遮挡的份额计算，例如 50% 与 50% 得到 75%。再用 8 位覆盖率裁出原图形的可见区。新规则不处理带传递函数的多层蒙版。

两条路径均将几何交叠分开，在隔离的原绘制对象上取样核验。每个连通区内的多个预乘 RGBA 样本必须一致，且与估算值逐通道相差不超过 2 级。过窄区域、无法证明的几何、颜色或透明度不符时沿用局部图片。组内带软蒙版的混合填充、混合数组、嵌套 Form、描边等没有放开。已有单层蒙版和渐变规则保留。

## 实测

以仓库合成样本运行 Python 命令行入口，用 LibreOffice 26.8.1.1 重开 DOCX、PPTX 并回转为 PDF。输入分别由 MuPDF 与 Poppler 在 144 DPI 下渲染。每页检查透明区域及周边，排除距矩形边界 2 磅以内的部分后，再检查 99,524 个内部像素。下表取各页、两种格式和两套参照中的最大值。

|样本|页数|每种格式自定义图形|图片部件|最大通道平均绝对差|双向一像素邻域误差|内部最大通道差|
|---|---:|---:|---:|---:|---:|---:|
|15 种组内混合，每种两档透明度|30|120|0|0.84930|0.70644|1|
|两种矩形软蒙版，每种四组透明度|8|36|0|1.43026|1.34610|2|
|通过条件||||小于 6|小于 2|不超过 3|

在独立副本里修改图形填充和标题，再次重开。混合样本每种格式各修改 30 个红色色块和 30 个标题，交叠区仍是蓝色。蒙版样本修改 20 个红色区域和 8 个标题。核对标题内容、改色前后指定区域的颜色变化和不受影响的区域。输入采用 Helvetica，渲染器报告 Symbol 和 ArialUnicode 显示字体缺失，字体排版不计入上述图形误差。

[前一轮](PDF转Office隔离挖空组Multiply核验.md)把 Screen 作为回退案例。此次将相同的裸 `/G Do` 输入提升为图形、透明度、文字、无图片和回转像素均须通过的正例。新增 Screen 窄交叠、混合数组和软蒙版回退测试。命令行反例改为 DeviceGray 组内 Screen，两种格式各保留 2 个图片部件。此次未运行 OfficeBox、Microsoft Office 或新冻结包。

## 复验

在 Windows 项目根目录使用项目 Python 环境。程序目录参数为 `-` 时使用源码 CLI，换成完整独立包目录可测试其两个启动器。每次使用独立输出目录，保留输入、输出、编辑副本、回转 PDF、日志和 results.json。

```powershell
$env:PYTHONPATH = "$PWD;$PWD/tests"
$poppler = (Get-Command pdftoppm.exe).Source
python -m unittest -v test_pdf_groups test_pdf_masks
python -m tools.verify_pdf_multiply_knockout - .toolchain/pdf-check --pdftoppm $poppler --all-blends
python -m tools.verify_pdf_multiply_knockout - .toolchain/pdf-check --pdftoppm $poppler --solid-masks
```
