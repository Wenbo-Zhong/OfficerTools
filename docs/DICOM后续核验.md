# DICOM 标准显示的高位深彩色 JPEG 2000

本次只验证 OfficerTools 的 Windows 源码。所有输入由脚本生成，没有使用患者数据，也没有运行原版或重新打包。新增能力仅适用于标准显示。原版彩色兼容模式仍拒绝这类压缩输入。

## 解码边界

旧实现通过 Pillow 读取压缩彩色图，要求通道为 8 位。对于有效精度更高的 RGB，提前转为 8 位会丢失低位。新路径在转换前使用已随项目提供的 FFmpeg 9.0.2 解码，再交给既有的像素读取和显示流程。没有增加运行时组件。

1. `dicom-preview` → `dicom.convert` → `decoded_frames`。pydicom 2.4.4 按封装顺序重组各帧。每帧独立检查，允许结束标记后有一个用于偶数字节对齐的零。
2. `decode_image` → `_high_depth_rgb`。限定为 JPEG 2000 传输语法尾号 .90 或 .91，16 位容器，9 至 16 位无符号通道，HighBit 等于 BitsStored 减一，PlanarConfiguration 为零。由 pydicom 读取第一分量，再核对三个 SIZ 分量的精度、采样间距与图像尺寸。主头 COD 必须指示可逆小波，RGB 不开启多分量变换，YBR_RCT 开启。颜色与位深组合参考 [DICOM PS3.5 §8.2.4 表 8.2.4-1](https://dicom.nema.org/Medical/dicom/2023a/output/html/part05.html#sect_8.2.4)。
3. `_ffmpeg_frame` 强制使用 j2k_pipe，启用解码错误即停止，得到小端交错 rgb48le。校验每像素六字节，再右移 16 减 BitsStored 位恢复原始整数。YBR_RCT 已由解码器还原为 RGB，避免再次转色。`stored_values` → `color_image` 沿用现有 8 位显示规则。导出 PNG 每通道为 8 位。

尚未核验有损编码、YBR_ICT、分量或瓦片级变换覆盖、多精度混合、HTJ2K 以及诊断用途。主头检查不能证明码流的每个瓦片都使用相同参数，也不能证明 .91 码流没有经过有损截断。

## 合成对照

|输入与入口|核对结果|
|---|---|
|FFmpeg 原生 JPEG 2000 可逆编码，RGB 9、10、12、14、16 位，每档两帧，每帧两个片段|十帧逐通道原始整数和显示字节完全一致，输出按序编号。14 位使用 .91 封装，其余使用 .90。兼容模式拒绝，源文件逐字节不变。|
|OpenJPEG 2.5.4 独立编码，RGB 和 YBR_RCT 分别覆盖 9 至 16 位，.90，每档两帧，每帧两个片段|源码 CLI 处理 16 份中文名文件，输出 32 张 64×48 RGB PNG，帧号从 001 开始。解码前后 294,912 个通道整数零差异，PNG 同数量的显示字节与按完整有效位范围缩放并取整的期望值一致，输入未变。|
|尺寸、采样、精度、符号、通道数、颜色变换、结束标记、通道排列错误，或缺少解码器|分别明确失败，未启动外部解码。|

## 复验

在项目 Python 环境中将 FFmpeg 放到 PATH。专项测试保留了独立编码的 13 位 YBR_RCT 六像素样本及其原始整数，无需安装 OpenJPEG 即可复验。此次 DICOM 回归共 97 项通过。

```powershell
$env:PYTHONPATH = "$PWD;$PWD/tests"
python -m unittest -v test_dicom_j2k_color test_compressed_dicom test_dicom_original_color test_dicom_rendering test_dicom_enhanced test_dicom_supplemental test_dicom_original test_dicom_jpeg test_dicom_presentation test_dicom_scaling test_dicom_float test_dicom_overlay
```

扩展对照使用测试文件的 `sample(bits, seed)`，依次取种子 113 和 223。把 RGB 拆成 R、G、B 三个连续平面，按小端无符号 16 位写入 .rawl。用 `opj_compress -i input.rawl -o frame.j2k -F 64,48,3,BITS,u@1x1:1x1:1x1 -mct MCT -n 4`，其中 BITS 为有效位数，MCT 对 RGB 取 0、对 YBR_RCT 取 1。用测试中相同的 pydicom 封装，设置相应颜色声明，再运行 `python -m officertools dicom-preview --run file=sample.dcm --out=output`。本轮完整对照样本留在本地工作区，未纳入仓库。
