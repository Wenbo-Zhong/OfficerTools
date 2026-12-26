# DICOM 原版彩色对照

“DICOM 转图片”中的显示兼容方式增加 `original-color`。选择原尺寸 PNG、auto 和第一个文件预设，关闭覆盖层。默认的 `standard` 继续按标准颜色解释显示，`original-gray` 仍用于灰度。原版兼容结果用于比对旧版导出效果。

## 实测对象

本轮直接执行 [D0、D4 记录](取证12-21-DICOM.md) 中的 Windows x86 控制台程序 `dicomconverter/dcm.dll`。它的固定版本为空，自报 DCM2JPG vers 11/02，SHA-256 为 `806c1ccab72445b317cca951c9635141d208bf8f1ff17c15cd53d68e86c4e650`。原版命令为 `dcm.dll -s y -f b 输入绝对路径`。测试比较原版 BMP 和本项目 PNG 解码后的 RGB 像素，不比较两种容器的编码。

[生成器与核验脚本](../tools/verify_original_dicom_color.py) 基于 [D4 夹具](assets/dcm1221.zip) 制作显式小端、未压缩、无符号 8 位合成样本。[逐帧记录](assets/dicom-original-color.csv) 保存输入 DCM、原版 BMP 和逐行交错 RGB 字节三份 SHA-256。没有附带第三方可执行文件。

|样本名|输入数|原版 BMP 数|核对内容|
|---|---:|---:|---|
|y、yp、rgb|3|3|同一随机三通道阵列，YBR_FULL 的交错与分平面，以及 RGB|
|ties127、ties128|2|2|每张 256×256，穷举全部 Cb/Cr，检查奇偶亮度及半值舍入|
|dual 系列、reversepalette|5|10|两帧 RGB、分平面 RGB、YBR_FULL、普通调色板与倒序调色板|
|combo2–7、random0–9|16|16|16 位随机表、非零最小索引、恒定索引、文件窗位窗宽|
|span2–255|254|254|逐一验证 2 到 255 的索引跨度和定点边界|

**280 个输入，285 张原版 BMP，共 399,360 个像素，全部 RGB 一致。** 以上数量不包括另行回归的四个 D4 归档原图，也不包括探索中发现的未支持格式。

## 兼容规则

- **RGB 和 YBR_FULL** 按帧、按通道排列读取。以 Cb、Cr 分别减 128 后的值记为 b、r。原版虚拟地址 0x480C60–0x480CBE 的三个结果为 `round(Y + 1.4022r)`、`Y + round(−0.3456b − 0.7145r)`、`round(Y + 1.771b)`，限幅至 0…255。绿色先对色差取最近整数，半值取偶，再加亮度。将亮度移入舍入会改变部分奇数亮度像素。
- **普通调色板** 要求三个通道描述符一致、从 0 起、最多 256 项，每项 16 位。每个分量只取高八位，索引 0 的分量在显示变换前置零。若有文件窗口，用首个顶层窗位和窗宽。无窗口时用首帧索引最大值与最小值的差作宽度，两者平均值向下取整作中心。原版 0x47FDFE–0x47FEE6 的增益为 `round(2²⁴ / 宽度)`，逐分量计算 `128 + trunc((分量 − 中心) × 增益 / 65536)` 后限幅。自动范围宽度为 0 时沿用通道值。后续帧沿用首帧的表。原版把首帧范围从 0…7 换成 0…3 后，两帧低通道值都从 19 变成 43。
- **限制** 当前未将 8 位、分段或增强调色板纳入此模式。D4 的增强探针在原版中变成灰度，仅凭该输出无法确认完整增强对象的渲染语义。含 ICC、模态变换、逐帧功能组、压缩像素、YBR_FULL_422、JPEG 导出、手动窗宽或缩放等情况请用标准显示。原版定点运算会溢出的窗口组合也会明确拒绝。

## 复跑

本机核验环境使用 Windows、Python 3.12、pydicom 2.4.4、Pillow 10.4.0、NumPy 2.5.5。NumPy 只用于生成这组对照输入，产品的原版彩色 PNG 路径不依赖它。脚本在临时目录生成样本，默认只比较归档哈希。可在已安装项目依赖的环境中从仓库根目录执行。

```powershell
python -m unittest discover -s tests -p test_dicom_original_color.py
python tools/verify_original_dicom_color.py
```

在 Windows 上需要重跑原版时，将已核实的原版文件路径传给 `--original`。脚本先校验程序 SHA-256，再复制到临时目录运行，并逐帧对照原版 BMP 哈希。

```powershell
python tools/verify_original_dicom_color.py --original 'D:\测试副本\dicomconverter\dcm.dll'
```
