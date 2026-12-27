# 内置 OCR

Windows ZIP 包内置 Tesseract 5.5.0（Apache-2.0）及 tessdata_fast 4.1.0 的繁体中文、简体中文 `chi_sim`、英文 `eng` 模型，无需另外安装、配置 PATH 或联网下载。另带扫描朝向检测所需的 `osd` 模型及运行时实际使用的 DLL，不带全部语言模型。

Apple Silicon macOS `.app` 同样内置 Tesseract、tessdata_fast 4.1.0 的 `chi_sim` 和 `eng` 模型，以及 Qwen3.5-2B。macOS 版 llama.cpp 在构建机器本地编译；自动后端按 Metal、OpenCL、CPU 顺序尝试。Apple 的 OpenCL 环境若未被 llama.cpp 识别为兼容设备，会跳过并继续回退。

三平台构建另带约 28.5 MB 的中英文 `tessdata_best` 附加模型，固定到提交 `e12c65a915945e4c28e237a9b52bc4a8f39a0cec`，放在 `vendor/tesseract/confirmation/`。它们仅用于 Qwen 同文定位中未被原检测器确认的中文字形裁图；保留已确认字框、原版面检测及完整转写。模型和许可证按 SHA256 校验，版本/来源见该目录 `MODELS.json` 与 `sources/ocr/CONFIRMATION-MODELS.json`。附加模型缺失或校验不符时保留原有拒绝结果，不生成猜测框；普通 Tesseract 输出继续使用 `tessdata_fast`。代码已接入构建流程，完整包重建结果须按最新验收记录确认。

中文竖排使用独立的 chi_sim_vert 和 chi_tra_vert 模型。三个平台的构建脚本都把竖排模型放入 vendor/tesseract/vertical/，普通横排识别保持原有模型搜索路径。指定竖排列序需要相应的简体或繁体横排模型复核，模型缺失时会提示。见[竖排和扫描](竖排与扫描增量核验.md)。Qwen 字符定位还可开启[英文缺框二次复核](OCR四栏补充核验.md)，默认关闭。单字复核后，满足条件的未定位字符会和已确认的邻字一起做[双模型局部复读](OCR定位续验.md)。

## 使用

- 图片 OCR：多选图片或添加文件夹，支持多页 TIFF。默认导出 UTF-8 文字。
- PDF OCR：支持批量、打开密码及页码范围，默认同时导出文字和可搜索 PDF。可搜索 PDF 使用页面图像加识别文字层，不还原 Word 版式。
- 屏幕 OCR：点击“在屏幕上选择区域”，拖动框选后开始识别；留空区域识别全屏。
- 语言默认 `chi_sim+eng`；只识别英文可填 `eng`，简体中文可填 `chi_sim`。
- 页面分割 3 为自动版面、4 为单栏、6 为整块文字、7 为单行、11 为零散文字。
- `text` 导出文字；`both` / `searchable` 同时导出文字与可搜索 PDF；`hocr` / `tsv` 另外导出文字位置等结构化信息。

识别在本机进行，不向服务上传图片。识别结果可能有错，尤其是手写、低分辨率图片、复杂表格及版面，请校对。更多语言需自行添加兼容模型到 `vendor/tesseract/tessdata/`。

## 发布与验证

运行时放在 `vendor/tesseract/`；每个工具仍使用小型原生入口及共享主程序。引擎与依赖包版本、下载地址和哈希锁定于 `officertools_build/locks/windows/ocr-lock.json`。许可证和原始构建材料随包位于 `licenses/ocr/`；对应引擎、库源码位于 `sources/ocr/` 或共享 `sources/`；模型版本、哈希及上游链接位于 `sources/ocr/MODELS.json`。

自动测试在空 PATH、错误的全局模型路径下验证真实中英文识别、搜索 PDF 的文字层、加密扫描 PDF、页码选择、屏幕区域调用、hOCR/TSV 和缺少语言提示。屏幕测试使用生成的样本图，未采集用户屏幕内容。

2026-12-02 在 macOS 暂存本机 Tesseract 和锁定哈希的中英文模型、configs、pdf.ttf 后，上述 4 项真实 OCR 测试全部通过。测试支持通过 `OFFICERTOOLS_OCR_STAGE` 指向暂存目录；这是本机原生运行验证，不代替 Windows 发布包重建验收。另验证了 Qwen＋Tesseract 模式的实际 PDF 字框，Qwen 转写在该专项测试中使用固定文本，未将其计作 Qwen 模型准确率验证。

同日追加真实 Qwen Metal 验证：英文、中英混排、不同字宽三张清晰生成样本的转写均正确。当轮两张英文字框覆盖率 100%，中英混排为 91.9%；后续逐框核对发现部分已接受框也有偏移，不能把覆盖率当作坐标精度。当轮源码回归为 108 项通过、0 跳过。

2026-12-03 补充中文原图笔画分割及独立裁图确认。同一中英混排样本重新运行真实 Qwen Metal 后，定位 37/37 个字符，13 个中文字框与独立渲染的笔画边界一致，相关完整中文短语可连续检索；分离偏旁和反色样本通过。无法完整确认的中文片段保留在原文和报告中，词级及字级输出均不填猜测坐标。详细口径及剩余限制见 [Qwen 说明](Qwen备用OCR.md)，此验证仍不代替完整发布包与真实业务样本验收。

2026-12-05 Linux Noto 重复大写 I 样本由 24/30 经参考字核验提高到 27/30，再经有双侧实测词锚点的缺词恢复达到 30/30。恢复只复用同页已独立确认、尺寸与像素完全一致的字形，不缩放、不模糊匹配、不放宽普通词对齐；原确认框均保留且坐标不变，新增六框与独立逐字绘制边界完全一致。错误笔画、错误字符、缺少锚点的负对照仍拒绝。Linux 金额行仍为 3/9，中英连字样本仍有缺口；以上使用已有 Qwen 留档正文，不算新模型准确率验收。详见[跨平台核验](整包与跨平台核验-2026-12-05.md)。

同日新增 `aligned` 同文定位，并进一步补齐字符粒度：Qwen 转写先匹配 Tesseract 实测词框，再用真实字符框逐字回贴，PDF/hOCR 保留有依据的一对一纠错；TSV 保留标准词行，字符坐标另存逐页 JSON。未匹配内容保留在完整文本与报告，不均分词框、不为插删字猜坐标。专项测试使用真实 Tesseract 和固定 Qwen 转写，验证不同字宽、同文输出及 PDF 单字选择位置；不计作本轮 Qwen 模型精度测试。全套回归已扩展到 104 项通过、0 跳过。

官方说明：https://tesseract-ocr.github.io/tessdoc/Installation.html
模型说明：https://tesseract-ocr.github.io/tessdoc/Data-Files.html
