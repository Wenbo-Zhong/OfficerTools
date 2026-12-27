# DICOM 原始值 16 位 PNG 导出

2026-12-27，Windows 源码入口。样本全部由项目测试代码生成，未使用患者数据。本轮为标准模式增加可选输出。原版兼容配置、默认显示 PNG 和 JPEG 的转换方法保持不变。本轮未运行原版程序。

## 操作

在「DICOM 转图片」中选择 `standard`、`png`、100% 原尺寸，保留其他默认项，勾选「按原始数值导出 16 位 PNG」。若已修改显示设置，请先恢复默认值。命令行示例使用独立的输出目录。

```powershell
python -B -m officertools dicom-preview --run "file=$InputFile" stored-png16=1 "--out=$OutputFolder"
```

按存储顺序每帧生成一张图片，文件名形如 `sample_stored16_001.png`。同名文件保留，新输出自动加序号。若后续帧解码失败，本次文件中已编码的前几帧不会先行写入正式输出。

**这是一份样本值副本。** 有效精度为 12 位时，数值 1、256、4095 分别保存为 16 位通道中的 1、256、4095。不会把 4095 拉伸成 65535，因此在普通图片查看器中可能偏暗。需要与常规显示相近的图片时，请取消勾选，使用默认的 8 位输出。

## 支持范围

| 输入 | 支持条件 |
| --- | --- |
| 原生 MONOCHROME1、MONOCHROME2 或 RGB | 无符号 16 位容器，有效精度 9～16 位，大端或小端，交错或平面 RGB |
| RLE | 同样的无符号整数灰度或 RGB，解包后按通道和位序还原 |
| 无损彩色 JPEG 2000 | 仅可逆传输语法，按[既有解码边界](DICOM后续核验.md)核对 RGB 或 YBR_RCT。后者保存逆变换后的 RGB |

不应用窗宽、窗位、斜率、截距、查找表、颜色管理、MONOCHROME1 反转或覆盖层。填充值仍作为像素保留。文件不携带原 DICOM 元数据或定量换算参数。未支持有符号数、浮点、调色板、混合数据帧、其他压缩语法及灰度 JPEG 2000。原版兼容、手动窗口、缩放、显示覆盖层及其他非默认显示设置会触发错误提示。

## 实现与复验

[编码入口](../officertools/engine/dicom_stored.py)复用既有 DICOM 解包和 HighBit 处理，以每块最多 32768 像素重排通道和字序。向已内置的 FFmpeg 输入大端无符号字，灰度用 gray16be，彩色用 rgb48be。检查 PNG 文件头的宽高、16 位精度与通道类型，再由 Pillow 验证文件。没有增加运行库。

[七项测试](../tests/test_dicom_stored.py)覆盖高位偏移、带填充值的 MONOCHROME1、原尺寸与同名输出、跨块大端平面 RGB、RLE 分段、双帧 JPEG 2000、多种冲突设置、解码中断、缺少编码器、得到 8 位结果与取消。DICOM 系列 104 项通过。使用包含 FFmpeg 的环境运行。

```powershell
$env:PYTHONPATH = "$PWD;$PWD/tests"
python -B -m unittest -v test_dicom_stored
python -B -m unittest discover -s tests -p "test_dicom*.py"
python -B -m unittest -v test_compressed_dicom
```

另用[独立 OpenJPEG 样本](DICOM后续核验.md)逐份通过命令行导出。9～16 位各两种颜色解释，每份 2 帧，每帧 64×48，每通道从有效范围取值，特意包含相邻的最低位。16 个输入共生成 32 张 16 位 PNG。用测试中的 `read_samples` 直接解压 IDAT 并按大端读取通道，不经过常见的 8 位 RGB 显示路径。与 `sample(bits, 113)`、`sample(bits, 223)` 逐个比较，294,912 个通道值全部一致，输入文件的字节保持不变。

## Windows 独立包复验

在[既有导出复验](Windows后续对齐验收.md)命令后加 `--stored-png16`。程序先执行全部原检查，包括 8 位显示结果的 294,912 个字节，再用同一批输入额外比较 16 位结果的 294,912 个样本值。省略开关仍可验证旧包。此命令仅适用于已有完整独立包的环境。

```powershell
python -B -m tools.verify_windows_exports $Package $Evidence --component $Converter --encoder $OpenJPEG --stored-png16
```

其中 `$Package` 为解压后的 OfficerTools 目录，`$Evidence` 为包外的独立测试目录，`$Converter` 为文档转换程序可执行文件，`$OpenJPEG` 为 opj_compress.exe。查看新生成的 verified.json，`dicom_channels` 与 `dicom_stored_channels` 各为 294912。以上实测统计来自源码命令行，未在本专项中另行打包。
