# OfficerTools

跨平台办公工具箱。功能按常见办公套件来组织：PDF、格式转换、图片、OCR、录屏截屏、文件和系统小工具。界面按显示器的真实 DPI 绘制，Windows 安装包声明了 Per-Monitor DPI，系统不会把窗口当位图放大。

本项目以 GNU AGPL v3 或更新版本授权，见 [LICENSE](LICENSE)。第三方授权和源码材料见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

界面提供深色和浅色两套配色，启动时跟随系统，并每 3 秒检查主题变化；无法读取系统设置时默认浅色。切换主题会保留已打开工具的输入、日志和滚动位置。Windows 读取应用主题设置，macOS 读取系统外观，Linux 读取 GNOME 的颜色方案设置，其他环境使用浅色。

## 运行

需要 Python 3.10 到 3.13。Windows 发布包要求 64 位 Windows 10 或更新版本；使用 Python 3.12 构建。

```text
pip install -r requirements.txt
python -m officertools
python -m officertools pdf-merge
python -m officertools pdf-merge --run files=a.pdf|b.pdf
```

## 打包

推送到 `main` 后，[GitHub Actions](https://github.com/Wenbo-Zhong/OfficerTools/actions/workflows/build-binaries.yml) 会并行打包 Windows x64、macOS Apple Silicon 和 Ubuntu x86_64。也可以在该页面点击 **Run workflow** 手动构建。进入某次运行的 **Artifacts**，选择对应平台；下载后解开 GitHub 的外层 ZIP，里面是正式构建包和对应的 `.sha256` 校验文件。产物保留 14 天。

| 平台 | 解包后如何启动 |
| --- | --- |
| Windows x64 | 解压 `OfficerTools-Windows-x64.zip`，打开 `OfficerTools/办公工具箱.exe`；保留完整目录。 |
| macOS Apple Silicon | 解压 `OfficerTools-macOS-arm64.zip`，打开 `OfficerTools.app`。应用使用临时签名，未经 Apple 公证。 |
| Ubuntu x86_64 | 执行 `tar -xzf OfficerTools-Ubuntu-x64.tar.gz`，再运行 `./OfficerTools`。 |

流水线用各平台构建出的程序实际完成一次 ZIP 转换，再上传产物。该检查不包含图形界面、录屏权限或 Windows 屏保的实机验收。

Windows：最低支持 64 位 Windows 10。执行 `powershell -ExecutionPolicy Bypass -File build_windows.ps1`，需要 64 位 Python 3.12 和 MinGW-w64 GCC/G++。每次构建先清理旧输出，最终只保留 `dist/OfficerTools-release/`，内含 `OfficerTools/` 和完整发布包 `OfficerTools-Windows-x64.zip`；`build/` 只保留当前构建目录。重新构建前请关闭正在运行的旧版程序。`办公工具箱.exe` 保存共用运行环境，各工具 EXE 是仅依赖 Windows 系统 DLL 的原生启动器，不再重复打包 Python 或转换依赖。请保留完整目录结构，各工具启动器需要根目录的主程序；使用内置组件时还需要 `vendor` 文件夹。对外分发时请保留完整的 `sources` 和 `licenses`。发布包内置 Ghostscript、Poppler、FFmpeg、Tesseract 和 llama.cpp，优先使用内置组件，无需配置 PATH。应用和扩展组件均以现代 64 位 Windows 为目标，不支持 Windows 7/8/8.1。

构建脚本会按 `officertools_build/locks/windows/vendor-lock.json` 下载并校验组件及对应源码，收集许可证、补丁和构建材料。首次构建需要网络和足够的磁盘空间；组件缓存位于 `.toolchain/`。Python 构建工具统一位于 `officertools_build`，平台脚本使用 `python -m` 启动；`packaging` 保留原生源码、manifest、spec、许可证和 Linux 环境配置。

程序目录根部仅保留总入口，独立工具按 `tools/类别/工具名.exe` 整理，例如 `tools/PDF/PDF合并.exe`。分类目录中的工具会自动查找根目录共享的组件、许可证和源码文件夹。

macOS：在 Apple Silicon Mac 上安装 Xcode Command Line Tools、OpenCL headers、Tesseract 和 MinGW-w64（`brew install opencl-headers tesseract mingw-w64`）后执行 `sh build_macos.sh`，得到内置 Qwen3.5-2B、Tesseract 英文及简体中文模型，以及 llama.cpp Metal、OpenCL、CPU 后端的 `dist/OfficerTools.app`。首次构建会下载约 2 GB Qwen 模型并本机编译 llama.cpp；Qwen 自动按 Metal、OpenCL、CPU 顺序回退，支持没有传统 OCR 语言包的语言离线识别。传统模型固定为英文 `eng` 和简体中文 `chi_sim`，默认组合识别中英文。MinGW-w64 用于构建随包的 Windows 幻灯片导出组件。

Ubuntu x86_64：先安装 Conda，以及 `build-essential`、`pkg-config`、`g++-mingw-w64-x86-64-posix`、`fonts-noto-cjk`，再执行 `sh build_linux.sh`，得到可双击启动的单文件 `dist/OfficerTools`。脚本会在 `.toolchain/` 下创建 Conda 构建环境和 Ubuntu 原生运行环境，并预置 FFmpeg、Poppler、Ghostscript、Tesseract 英文/简中模型、llama.cpp CPU 运行时，以及与 Windows 版相同哈希的 Qwen3.5-2B 模型。CPU 后端按运行机器的指令集自动选择，不使用构建机器的 `-march=native`。界面会读取 Ubuntu 的 Xft DPI，并打包 Xft 版 Tk 与 Noto CJK 普通/粗体中文字体，支持高分辨率屏幕及没有预装中文字体的系统。单文件约 2 GB；首次启动会解压运行资源，需要额外约 2.5 GB 临时磁盘空间。Qwen 在 Ubuntu 使用 CPU 推理；有 Tesseract 语言模型时优先使用 Tesseract。

三平台发布均携带 EXE/SCR 幻灯片导出组件；Ubuntu 构建机需先安装 `g++-mingw-w64-x86-64`。源码运行时执行 `python -m officertools_build.prepare_slideshow` 即可生成组件到 `.toolchain/slideshow/`，首次构建会下载并校验运行库许可。导出的播放器仅在 Windows x64 上运行。

## 需要另外安装的程序

这些工具在对应程序存在时才会做完整转换：

- Ghostscript 或 Poppler：Windows 完整包已内置；其他平台需安装，用于 PDF 转图片、转黑白、纠偏、PDF OCR
- Tesseract：Windows 完整包已内置引擎及简体中文、英文模型；其他平台需安装
- FFmpeg：Windows 完整包已内置；其他平台需安装，用于音视频转换、屏幕录像、GIF、录音
- LibreOffice：带版式的办公文档转换，可自动发现标准安装位置，或在「文档转换程序」中选择 `soffice`
- 7-Zip：CHM 解包

图片转 PDF 默认按 300 DPI 嵌入原始像素。截屏和放大镜在完成 DPI 感知后按物理像素取样。

## 功能对齐与新增入口

当前有 79 个工具。PDF 页面工作台可直接拖拽排序、复制、插空白页、删除、裁剪和切分，并支持撤销重做。选择「斜向切线」后拖动确定直线方向；选择「自由切线」后从页面边界拖到另一处边界，可画曲折线。导出保留文字和矢量；裁剪改变可见区域，不是删除敏感内容的涂销工具。PDF 链接可在画布上框选区域，设置网页或页内跳转，以及边框样式。水印支持文字、图片、矢量 PDF 和形状；「PDF 图片水印移除」支持按样板查找，再移除匹配的独立图片。

PDF 转 Word 可选择连续编辑的 `flow`（按页面间隙识别二至六栏，跨栏标题前后重新分栏）或按原位置放置对象的 `positioned`。按位置 Word 和可编辑 PPT 支持独立文字、图片、直线、矩形、四边形、三次曲线、矢量裁剪、奇偶填充镂空及带偏移的虚线，保留颜色与透明度。需要几何运算的曲线按 0.04 点容差转为折线；轴向渐变保留为可编辑的 DrawingML 渐变，支持半透明、斜向、仿射变换和采样色点；不透明嵌套圆形径向渐变支持同心、偏心及半径递减，仍为 256 级矢量色带，并遵守两端是否延伸的设置。圆形/曲线、矩形及镂空裁剪图片按所选 DPI 单独重建透明外观，保留图片复用与变换，其他图形仍可编辑。软蒙版、透明度组、特殊渐变、文字裁剪/描边及 Word 部分遮挡文字使用原 PDF 指令单独重建透明图片，保留嵌入字体、文字间距、嵌套 Form 和复用变换；原文字另存为 Word 隐藏文本或 PPT 透明文本，修改该文本不会自动改变图片外观。完全被后续不透明填充遮住的文字保留为可编辑隐藏文字。依赖背景颜色的混合模式、批注/表单及未知结构仍可能保留整页外观，并在转换结果中明确提示。普通文字位置、复杂重叠版面和原版同样本输出仍需继续校对。

PDF Type 0 单输入、线性插值的采样颜色函数已支持全部八种标准位深、Domain/Encode/Decode 与输出 Range，也支持三个独立 RGB 函数。Type 4 支持标准规定的受限计算语法与运算；Type 2 输出 Range 偏色已修复。Office 渐变先检查受支持的函数，再读取 MuPDF 实际使用的 256 项颜色表，保留大数值读取、运算精度和条件分支产生的源颜色；变化过快或不连续的对象保留局部图片并说明原因，其余对象仍可编辑。三次样条及会改变源渲染外观的 Type 3 父级 Range 仍使用局部图片；高频径向图片在 Office 回转 PDF 时的坐标取整与显示重采样仍有差距，详见[函数渐变核验](docs/PDF函数渐变核验-2026-12-04.md)。

文字按原 PDF 基线放置；Word/PPT 的水平中英文样本及 PPT 的斜向、竖向、倒置样本已通过 LibreOffice 往返位置检查。额外字距、词距及负向字偶调整按实测字符起点保留；Word 在间隔变化处拆分文本框，PPT 对这些特殊字距文本按单字定位，普通文本保留整段文本框。Word 仍保留原生旋转文本框，但 LibreOffice 会忽略框内文字旋转，转换结果会列出相关页码，需在 Microsoft Word 中验收。LibreOffice 也未实现 PPT 的禁用字偶调整属性，普通文本的部分字偶仍可能偏移。

按位置 Word 还会从 PDF 实测字形四角恢复真实字高及横向比例，以原生字符缩放保留拉宽、压窄和拉高。整数百分比带来的字距误差通过字符间距抵消；中文与相邻英数在实测边界拆框，避免 LibreOffice 额外加入间距或换行。字体大小仍受 Word 半磅精度限制，字形宽度受整数百分比限制。剪切、镜像、竖排字体及 PPT 非等比文字按对象保留为透明图片，原文另行保留，不能据此称为原生可编辑变形字形；Office 回转还会重新采样图像边缘。

Word/PPT 默认勾选「嵌入源 PDF 字体（允许编辑时）」，按字体权限嵌入可编辑的 TrueType/OpenType，并从 PDF 实测字形恢复 Unicode 映射；Word 使用 ODTTF，PPT 使用 EOT。未嵌入、仅允许预览或无法匹配的字体会列出原因。源 PDF 只有字体子集时，新增其他文字仍可能缺字。HTML 的 `visual` 模式保留矢量外观并支持选中文字。Word/Excel 的「表格识别方式」默认 `auto`，结合表格线与列对齐的数据表；`text` 可主动推断全文字无边框表格，结果需校对。扫描页需先 OCR，复杂重叠版面与字体替代需校对。

办公文档转换默认使用 LibreOffice 保留版式，支持 DOC/DOCX/ODT/RTF、XLS/XLSX/ODS、PPT/PPTX/ODP 各自的兼容格式互转及 PDF/HTML 等输出。只有主动选择 `text` 模式才提取纯文字。CHM 使用 7-Zip 或 Windows `hh.exe` 解包，保留中文、图片、表格、书签及跨章节锚点链接；无法找到目标的链接会列出。需要现代 CSS 时，在「网页渲染方式」选择 `chromium`；程序自动查找已安装的 Chrome/Edge/Chromium，也可填写程序路径。脚本生成的正文须勾选「执行章节脚本」并设置等待秒数。ActiveX、IE 专属 API 和需要交互的页面仍不等效。

「DICOM 转图片」支持批量、多帧、1/8/16/32 位整数灰度、32/64 位浮点灰度、8/16/32 位 RGB、YBR 与普通/分段调色板；整数像素可解码 RLE、JPEG、JPEG-LS 和 JPEG 2000，部分编码需 FFmpeg，浮点像素使用原生未压缩编码。默认导出显示用 8 位 PNG，可改选 JPEG，并在「JPEG 质量（5～95）」输入整数（默认 80），不保留原始高位深像素。PNG 忽略质量参数。标准显示方式 `auto` 优先使用文件 VOI 查找表，其次窗宽窗位；`window` 或 `lut` 可配合从 1 开始的预设序号选择文件中的另一套显示设置；`range` 按有效像素范围显示，忽略填充值。浮点 NaN、无穷或变换溢出以黑色显示并报告数量，不参与有效范围计算；小于 1 的范围仍使用完整灰阶。手动窗宽大于 0 时覆盖这些预设，窗位可输入负数和小数。支持 LINEAR、LINEAR_EXACT、SIGMOID、模态查找表、Presentation LUT 序列/灰度反转及增强型多帧的逐帧显示参数。单通道整数 MONOCHROME2 的补充调色板按原始像素分流，窗口只作用于灰度值，彩色索引直接查文件 RGB 表；MR/CT 的 `MIXED` 按逐帧/共享设置处理。勾选「显示覆盖层（标注/ROI）」可叠加独立数据或未压缩整数闲置位中的旧式覆盖层，支持指定颜色、原点裁剪和逐帧对应；嵌入覆盖限相同行列与完整帧范围。独立显示状态文件、增强型调色板的多数据帧混合、浮点补充调色板与设备校准尚未覆盖，其他原版显示路径仍需更多样本。详见[补充调色板核验](docs/DICOM补充调色板核验-2026-12-05.md)。

要使用原版灰度兼容，在「显示兼容方式」选择 `original-gray`，再选 PNG 或 JPEG。已核实未压缩单帧 MONOCHROME2、16 位容器、斜率 1 与整数截距范围；不支持的原版路径会说明原因。源码已有八份 PNG 对原版 BMP 的像素一致；macOS/Linux 各十五份 JPEG 与原版文件字节完全一致，覆盖质量 5/50/80/85/95 及 50%/75%/100%/125%/150%/200% 的已核实组合，不能推断全部组合。JPEG 使用 `.jpg`，边长最多 65,500；原始 DICOM 不变，详见[DICOM 原版核验](docs/DICOM原版输出核验-2026-12-05.md)。

扫描纠偏支持批量 PDF/TIFF、页范围、保留文字或重建扫描页、裁白边与自动朝向。保留文字时扩展画布并同步链接区域；「预览处理前后」可选队列文件和页码。勾选「处理成功后覆盖原文件并备份」才会替换原件，预览不会替换。自动朝向需要 Tesseract 的 `osd` 模型，三平台构建脚本均已包含该模型。大幅缩小后置信度不足的页面会用更高分辨率复核，只有方向一致且达到原阈值才校正；文字不足、证据不足或方向冲突会保留原朝向并报告原因。

「重复图片」会按 EXIF 显示朝向比较画面，并核对颜色、亮度、比例及动画/多页文件的每一帧和播放时长。同组任意两张都须满足相似条件。选择文件夹后打开对比窗口，用左右下拉框选择图片，查看结构相似度，再点击需要处理的一侧「移到可恢复备份」；窗口中的「恢复备份」可放回原路径，已有同名文件时不会覆盖。清理前和复制后都会复核两张图片，至少保留一张；Windows 另有「移入回收站」。距离阈值为 0～256，默认 6；颜色和比例仍单独校验，阈值 0 也不代表文件字节完全相同。大幅调色、过曝、裁剪或不同构图可能漏匹配，缩略图比较也可能忽略细小差异，处理前仍需人工查看；要求字节相同请用「重复文件」。

ZIP 压缩可填写密码，使用 AES-256 加密。图片幻灯片的「导出格式」可选 `html`、`mp4`、`exe`、`scr`。MP4 可设置尺寸与帧率；EXE/SCR 内嵌图片和音乐，Windows 上无需 Python 或浏览器即可播放，EXE 有翻页、暂停、全屏和退出按钮，SCR 支持 `/s` 播放、`/p` 预览、`/c` 设置说明。MP4 编码和原生播放器的音乐转换需要 FFmpeg。分享 EXE/SCR 时请同时提供生成的源码与许可 ZIP。

四种幻灯片格式共用172种「转场效果」，包含四向/对角擦除与推出、中央展开/收缩、单图滑入、分区、百叶窗、矩形/交叉条带、不规则条带、定向散点、随机方块/像素/通道、33种缩放、23种多边形、圆角、旋转扫掠、支点旋转及卷页。「逐张时长与转场 / 全部应用」可选择效果并动画预览、重播、暂停、继续及拖动进度；预览包含编辑、压缩、背景和边框。可多选应用，也可全部应用；独立设置跟随图片路径，队列调序后保留。计时可选“按转场时长”或“按原版百分比步进”：时长模式包含转场且要求转场小于该张时长，不规则条带和散点统一采样原连续1%序列；步进模式可设置步长、间隔和精确计时，转场结束后再完整停留。首张直接显示，循环返回首张时应用其转场；MP4按帧率取整、按理想回调采样。原生组件更新后，源码运行需重新执行 `python -m officertools_build.prepare_slideshow`。原函数表/菜单为172项，XML174条含重复；当前接入171个原版ID及直接切换，原168像素化仍待累计状态实现。原位图行指针、参数及独立GDI兼容像素有明确样本证据，Windows原版像素尚待实机确认；当前验证结果与剩余项见[功能对齐状态](docs/OfficeBox功能对齐状态.md)、[扫描行](docs/位图扫描行核验-2026-12-08.md)、[支点](docs/支点旋转转场核验-2026-12-08.md)、[卷页](docs/卷页转场核验-2026-12-08.md)与[原版核验](docs/原版资源核验-2026-12-03.md)。

「图片编辑、裁剪与纠偏」可在预览中拖选裁剪，也可填写原像素坐标；支持双向翻转、90°/自定义旋转、边缘柔化、批量自动纠偏、亮度/对比度/锐化、灰度、边缘检测及阈值/有序抖动黑白处理。先在左侧选图片，再点对应操作按钮；Ctrl / ⌘ / Shift 可多选，裁剪只作用于当前预览图片。支持缩放预览、撤销/重做、恢复原图和取消批量处理。操作顺序按图片路径保存到工程，打开工程后仍可撤销；导出共用编辑后的图片，原文件不会被修改。纠偏适合有水平文字行的扫描图；原版编辑算法与效果仍待同样本对测。

「图片压缩与尺寸」可选择屏幕 1024×768、DVD 720P（1280×720）或自定义最大宽高。压缩发生在裁剪、旋转等编辑之后，按比例缩小，较小图片保持原尺寸；透明通道保留，HTML/EXE/SCR 的 PNG 另做无损编码优化。窗口显示首张图片处理前后的实际尺寸，背景布局预览与四种导出使用相同结果。该设置不改变 MP4 画布宽高，不修改源文件；工程保存设置，旧工程默认关闭压缩。

背景音乐可添加多首，并用「排序/移除」调整顺序；「验证音乐队列」完整解码检查音轨。图片和音乐分别有循环开关；不循环时图片停在末张，音乐播完队列后停止。MP4 保存一次完整图片播放，播放循环由视频播放器控制。MP4/EXE/SCR 音乐队列转为 PCM 后嵌入或编码，当前总时长上限一小时；HTML 使用浏览器支持的音频格式。

「背景、边框与图片位置」提供背景颜色/图片（平铺、居中、等比完整显示、等比铺满、拉伸）、图片边框与居中/缩放/保留纵横比开关，带实际视频尺寸预览。四种导出共用这些设置；HTML、EXE、SCR 随窗口尺寸重新布局。透明图片保留透明度；不同播放器的缩放插值可能存在边缘色值差异。

「保存幻灯片工程」记录图片顺序、逐张时长和转场、背景与布局、音乐队列、循环及导出设置，「打开幻灯片工程」恢复这些内容并兼容旧版工程；工程使用相对路径引用素材，移动工程时请同时保留图片、背景与音乐。「PDF 转 SWF」可设置页码、分辨率和每页时长，按页嵌入画面并循环播放，需使用 Ruffle 等兼容播放器；不保留可编辑文字或 PDF 链接。

导入原版工程时，点击「打开幻灯片工程」，选择 `.psk`；在弹窗中为每个原版效果选择本项目转场，填写每张总时长与转场时长，然后点击「选择保存位置并导入」。素材、图片顺序、循环和已支持的布局/压缩参数会恢复到新目录中的 `project.json`，原始 XML 和参数另行保留；同一素材重复出现时仍分别保留顺序与转场。导入期间可取消，失败不会替换当前图片队列。原版精确计时、线程及叠绘尚未复现，不能自动还原原版全部效果。

导出 PSK 时，点击「导出原版 PSK」，选一份原版样板；为当前转场明确选择样板中的原版效果，核对 Windows 解包目录和原版显示间隔/步长/步进间隔，点击「选择位置并导出 PSK」。包内包含编辑、压缩后的透明 PNG、音乐原文件和背景；循环、布局及样板其他参数一起保存。本项目的每张秒数不自动换算成原版计时。取消或失败保留已有目标文件。格式与本项目往返已验证，Windows 原版载入、音乐播放及全部效果/计时仍待验收，详见[PSK 核验记录](docs/PSK工程核验-2026-12-04.md)。

目录自动化的操作：

1. 打开需要的转换、压缩或解压工具，设置处理参数，点击「保存为目录规则」。
2. 填写监控来源、输出目录和文件名规则，例如 `*.pdf` 或 `*.png;*.jpg`，点击「保存并打开目录自动化」。
3. 在统一窗口点击「开始/继续」。可暂停、停止、重试失败项或打开输出；处理记录自动保存，重新打开后可继续去重。暂停会挂起正在执行的 FFmpeg、LibreOffice 等转换命令，继续后恢复；停止会结束该命令及受管理的子进程。内部处理在检查点暂停，退出程序后未完成任务可在下次启动恢复。Windows 的进程控制与播放器实跑仍待验收。

批量输入框旁的「+清单」可导入 TXT 文件，每行一个路径。支持 UTF-8、带 BOM 的 UTF-16 和 GB18030；相对路径以清单所在文件夹为基准，保留顺序并忽略重复路径。清单含无效路径时会指出行号，原队列保持不变。DICOM 标准显示可设置导出缩放百分比（100 为原尺寸、200 为宽高各两倍）及 nearest/bilinear/bicubic/lanczos 插值；输出宽高四舍五入，至少保留 1 像素，PNG 单边上限 65,535 像素、总计一亿像素。`original-gray` 使用已核实的整数百分比尺寸取整与定点取样；范围及边缘规则见[DICOM 核验](docs/DICOM原版输出核验-2026-12-05.md)。

当前能力、样本验证与剩余差距见 [OfficeBox 功能对齐状态](docs/OfficeBox功能对齐状态.md)；[2026-10-18 补齐记录](docs/非OCR功能对齐-2026-10-18.md)保留为历史资料。复杂版式与扫描样本的还原精度、原版输出对测、EXE/SCR 的 Windows 运行验收及 Windows/Linux 整包重建仍未完成。

Windows 完整包的图片、PDF、屏幕 OCR 可离线运行，无需安装识别程序或设置 PATH。默认语言 `chi_sim+eng`，也可填 `chi_sim` 或 `eng`；支持自动版面、整块文字、单行或零散文字。PDF OCR 支持密码、页码范围、批量任务，默认同时输出 UTF-8 文本及可搜索 PDF；图片支持多页 TIFF，屏幕支持框选区域。还可输出 hOCR/TSV 文字位置信息。可搜索 PDF 以页面图像加识别文字层组成，识别文字应校对。模型及许可材料在 `vendor/tesseract/tessdata/`，引擎与依赖源码在 `sources/ocr/`。

## Qwen 多语言备用 OCR

Windows 完整包另带 llama.cpp 的 Vulkan/CPU 运行时，以及 Qwen3.5-2B Q4_K_M 和 F16 视觉投影文件，运行时不下载模型、不上传文档。两份模型合计约 1.95 GB，集中放在 `models/Qwen3.5-2B/`，各工具 EXE 不重复携带。构建时按 `officertools_build/locks/llama-lock.json` 下载并校验；模型、缓存和发布文件不提交到 Git。

- `engine=auto`：有对应的 Tesseract 语言模型就使用它，缺少时自动使用 Qwen。
- 语言填 `日语` / `jpn`、`俄语` / `rus` 等可触发相应判断；填 `auto` 表示不确定语言，直接由 Qwen 识别。默认 `chi_sim+eng` 仍走已安装的中英文模型，并不会先检测图片的实际语言。
- `engine=qwen` 可强制使用 Qwen；`engine=tesseract` 不会回退。
- Windows 上使用 Qwen 时，将运行方式保留为 `auto` 即可优先通过 Vulkan 使用独立显卡。多显卡机器优先选择 NVIDIA，语言模型与视觉投影使用同一设备。显卡不可用或识别失败时自动尝试 CPU，完成提示显示实际使用的设备及回退原因。手动指定 `vulkan` 或 `cpu` 时只使用所选后端。首次使用 Vulkan 可能比后续运行耗时更长。
- `backend=auto` 优先 Vulkan，无法完成时回退 CPU；也可指定 `vulkan` 或 `cpu`。Vulkan 需要可用显卡驱动；实际速度因硬件与驱动而异，CPU 也可运行。本 Windows 包不含主要面向 Adreno 的 OpenCL 后端。
- Qwen 默认 `aligned` 将同一份转写匹配到 Tesseract 的词框和字符框。中文及相邻标点再按原图笔画间隙提取候选区域，用所选中文模型独立识别确认，支持分离偏旁和反色文字；英文相邻框重叠时也核对独立笔画。孤立字符识别有歧义时，最多用三个字符的裁图与已确认邻字核对；重复英文还可核对同页已确认字符的完全相同笔画像素，不缩放或平均切框。常规定位为空时重试关闭噪声行过滤，并在报告中记录。定位粒度默认 `character`，逐字生成 PDF/hOCR；TSV 保留标准词行，逐字坐标在配套 JSON。每页 `.alignment.json` 包含词/字覆盖率、原文位置、纠错关系和未定位文字。PDF 选择框包含实测字间距；修正框存于 `box`，原框保存在 `original_box`，并记录确认来源。完整转写保留在 `ocr.txt`。请填写已安装的「Tesseract 定位语言」；识别语言为 `auto` 时须明确填写，如 `chi_sim+eng`。还可选择 `word` 词级定位、`approximate` 近似检索层或 `tesseract` 独立生成另一份定位文字。

推理服务只监听本机回环地址，按任务启动并在完成、取消或正常退出时关闭。Qwen 使用当前页面图像作为文档内容，识别结果需校对；语言覆盖不代表所有语种与版面的准确率相同。详见 `docs/Qwen备用OCR.md`。

三平台构建在 `vendor/tesseract/confirmation/` 附带固定版本的 `tessdata_best` 中英模型，仅追加确认未通过原检测器核验的中文裁图。既有确认字框、主检测模型与完整转写保留，新增确认记录模型版本；缺少或校验不符时保持明确拒绝。该目录有模型来源、哈希与 Apache-2.0 许可证。

## 许可

Copyright (C) 2026 Wenbo Zhong

This program is free software: you can redistribute it and/or modify it under the terms of the GNU Affero General Public License as published by the Free Software Foundation, either version 3 of the License, or (at your option) any later version.
