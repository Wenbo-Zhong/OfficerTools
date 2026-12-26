# OCR 长页的图注和带字间空格的页眉

2026-12-26，Windows x64，基线 `d840d6a`。使用仓库内 Tesseract 官方测试图文 `8087_054.3B`，随包 Tesseract 5.5.0 主模型和确认模型，英文 PSM 3。固定原文只用于测定位和文字层，不能据此推算 Qwen 转写准确率。

同一 Windows 环境中，**3145 → 3183 / 3444**，新增 38 个独立框，仍缺 261 个。12 月 25 日在 Mac 得到的 3151 属于另一环境，本次没有跨平台逐框比较。旧版 3145 个字符的原文偏移、字形、墨迹框和选择框全部保持不变。新结果的墨迹矩形相交 0 对，输出 PDF 在 300 DPI 下与 2560 × 3300 的 RGB 原图逐字节一致。提取文字去空白后与 3183 个已定位字符按顺序完全相同。

## 实测依据

原页面的图注第一行和页眉开头存在误读。Tesseract 在 hOCR 中将这两行标为 `ocr_caption` 和 `ocr_header`。新增的[定位逻辑](../officertools/engine/ocr_layout.py)只处理尚未占用的物理行。候选行尾至少有 10 个英文字母，要求在页面识别文本和原文中均唯一。字符必须与原文逐字一致，允许保留原文的字间空白。每个 hOCR 字框需与原图独立墨迹的投影边界完全相同，逐字置信度至少 95，重叠、截断、重复词框和相连笔画均拒绝。保留原始 TSV 分数和裁片证据。

|新增文字|新增框|主模型裁片置信度|确认模型裁片置信度|
|---|---:|---:|---:|
|TERRA-COTTA|11|90.44|89.38|
|TRAVEL|6|96.12|95.45|
|&|1|91.23|91.25|
|LEISURE|7|96.10|95.52|
|SEPTEMBER|9|96.13|96.04|
|1993|4|95.35|96.09|

普通词要求 TSV 和两套模型单词复读均至少 85。带间距的复合标题若有一个独立分隔符，两侧各至少 3 个字符，则直接取已经确认的独立笔画分别复读两侧和分隔符。三部分都需两套模型完全一致且各自至少 90。此例 `TRAVEL&LEISURE` 的整词 TSV 为 66.08，整词裁片主模型把 & 读成 G，整词结果不作为独立复读通过的证据。原文中的 `THE` 与识别出的 `Tue` 不一致，页码与装饰符也不能独立核实，这些字符保持缺框。四栏样本在新分支未命中新候选，旧验收标准不变。

## 复验

按[既有 OCR 验收环境](OCR混排与四栏回归.md)设置 `OFFICERTOOLS_OCR_STAGE`、`PYTHONPATH`、`PATH`、`TESSDATA_PREFIX`、`OMP_THREAD_LIMIT` 和 `$py`。输出目录使用尚未创建的路径。

```powershell
& $py -m unittest -v test_ocr_display_lines test_ocr_primary_captions
& $py -m tools.verify_ocr_display_lines .toolchain/ocr-display-replay
```

专项 7 项通过。两次完整长页定位均通过[源码核验工具](../tools/verify_ocr_display_lines.py)的结果检查，含旧数据摘要、全部新增偏移、交叠、底图与文字层。第二轮还增加了对重复 hOCR 词框等异常输入的拒绝检查。两轮 `after.alignment.json` 的 SHA-256 同为 `e90666a4d3dc63e4149114852e5b6e07611fa046f258bbb901f4cbbabdaf3cbc`。本机原始验收目录为 `.toolchain/ocr-next/` 下的 `baseline`、`final`、`recheck`。尚未验证新打包入口及其他平台。
