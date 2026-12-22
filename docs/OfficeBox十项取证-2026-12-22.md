# OfficeBox 十项原版核验 · 2026-12-21 至 22 日

基线为 main 的 27592b6。以下区分原版前端、组件独立执行、旧测、静态推断。仅“组件实测”证明指定输入走过该组件。尚未覆盖的分支保持未知。

## 版本与证据入口

- [F000–F053 文件清单](evidence-1221/identity.csv)列出 Officebox.exe 和相关目录的程序、DLL、SCR、语言数据。app 为所在目录 appinfo.json 版本，FileVersion 为 PE 固定版本，空栏表示未取得。SHA-256 由 Python 计算，再以 PowerShell 逐个复核，54 项一致。文件在目录内不说明它参与执行。F000 未取得固定版本。原件范围为用户指定的离线包，不代表官网其他版本。
- [Craft Anything Deep 的十个概览 ID](evidence-1221/craft.csv)逐项按哈希、入口 VA 对照，均为 x86。概览只证明文件和结构。REA 也打开了 F032、F049，解析 F031 的托管证据为 ev_a9f1ec2bd408c4929ede66e5229352ee0634a5a2f1c8b3b1d0b484509f18bb1a。OneDrive 路径重读曾报 ESTALE，已交叉检查副本与源文件。下文地址为本地 objdump Intel VA，标“偏移”的是文件内位置。字母数字短号为本文证据索引。
- [样本与记录](evidence-1221/)只含测试文件和记录，不附原程序。原始 OCR 字节按扩展名区分。测试脚本用于复核，依赖原版目录的隔离副本，勿在原安装目录运行。

## 1–5 详查

|入口及身份|链路、输入输出和边界|证据|
|---|---|---|
|1 播放 F038|配置 → 同步循环或 WinMM 周期回调 → 进度消息及停表。仅静态，不能推定倒拖、销毁竞态、位图句柄和合成顺序。|[SL1–3](取证12-21-幻灯片.md)|
|2 工程 F037，模板 F038/039|Music 保存字段 → 重开未到达。原版编辑器提示修改版并禁用主窗，未绕过，未取得带音乐工程、EXE 或 SCR。|[SL4–5](取证12-21-幻灯片.md)|
|3 纠偏 F005|旧样本 → 灰度及阈值 → 投票 → 旋转或裁剪。候选画布复算相差 0.2° 可产生两组尺寸，尚不能归因于估角、设置或解码。|[S01–04](取证12-21-扫描照片.md)|
|4 DICOM F007 → F006|控制台直调 → BMP。三帧从 1 开始，十二帧从 01 开始。RLE 与 JPEG 2000 探针在静默模式弹窗。|[D0–7](取证12-21-DICOM.md)|
|5 相似照片 F008|扫描入口 → 四种方式及两组配置。95 和 60 是空文本回填值，尚不能作为实际视觉阈值。未得原版分组。|[P01–04](取证12-21-扫描照片.md)|

## 6 PDF 转 Word 和 PowerPoint

**W1 静态。** F032 的格式列表位于偏移 118F28、118F35，显示 WORD (.doc) 与 PowerPoint (.ppt)，D58E8 引用 pdflib.dll。F031 是有 Main 的托管 PE。界面后缀不能决定实际文件格式。未捕获 GUI 创建的进程命令行。

**W2 组件实测。** 在 32 位 Windows PowerShell 加载 F031 1.0.0.0，以[脚本](evidence-1221/convert.ps1)传入绝对输入、输出路径。变量 w 指样本目录，工作目录为 PDFtoWord 副本，第二次将 probe 换为 mask。PdfConvertor.PDFToDoc.Convert、ConvertToDOCX、PdfToPPT.Convert 分别生成 DOC、DOCX、PPTX，六次返回 0。AppDomain 确认加载 F030 Aspose.Pdf 17.8.0.0。直接调用保留 Evaluation Only 提示，不能推广到前端。

|输入|原版组件输出|本机 Office 16.0 只读重开|
|---|---|---|
|[渐变、网格、旋转字](evidence-1221/probe.pdf)|[DOC](evidence-1221/probe.doc) · [DOCX](evidence-1221/probe.docx) · [PPTX](evidence-1221/probe.pptx)|[W3](evidence-1221/office.txt) 两份 Word 都为一页、零表格、一张浮动图片。输入绘字顺序左上、右上、左下、右下，正文先左列再右列。PPT 一页，左列两行同框，右列两框。|
|[透明软蒙版、图下文字和中文逐字竖排](evidence-1221/mask.pdf)|[DOC](evidence-1221/mask.doc) · [DOCX](evidence-1221/mask.docx) · [PPTX](evidence-1221/mask.pptx)|[W4](evidence-1221/mask-office.txt) 两份 Word 正文均读到 Outside mask 和分行的本、文，未读到 Text under mask。PPT 中后者有独立文本框。Rotated ABC 未在这些文本记录中出现。|

**W5 解包核对。** [内嵌图预览](evidence-1221/media-preview.png)从左到右为 mask DOCX、PPTX、probe DOCX、PPTX。前两者只含局部圆形图，JPEG 819² 和 PNG 521²。后两者各有一张整页比例的图，JPEG 1694×2007 和 PNG 1080×1280，含渐变、表格线与 Vertical。两例可编辑文字与栅格图并存，不能把网格算成原生表格。四个 OOXML 包媒体目录均未见 EMF。未确定复杂剪切组、混合模式、真正竖排字体或选用局部图的通用条件。

## 7 OCR 与字符坐标

**O1 静态。** F029 偏移 36C348 有 ocr.exe -i"…" -t"…" -l… -c…，English.lng 列出文本和 ZIP 保存入口。F011 的 4CE6CB、4CE6DD 解析 TessBaseAPIGetUTF8Text、TessBaseAPIGetHOCRText，函数指针存 501450、501454。4EB0C7、4EB121 分别调用，结果转入对象 +38、+3C。4F302C → 4EB238 取 +38 → 4F303A 写文件。仅有 GetBoxText 导入名不足以认定调用。

**O2 实测。** [运行记录](evidence-1221/ocr/run.log)由[生成与采样脚本](evidence-1221/ocr/test.py)取得。F011 直调时实际映射 F012–020，F012 为 Leptonica 1.74.4，F013 的 [TessVersion](evidence-1221/ocr/version.ps1) 返回 4.00.00alpha。F021/022 是随包简中及英语数据。这里确认了本地路径，未验证 F010、F041 的全部模式及网络回退。无 DPI 时日志提示按 70 处理。

**O3 实测。** 在副本目录将 [GDB 模板](evidence-1221/ocr/capture.gdb) 中 NAME、LANG 替换为下表主名、语言。在两个返回点 4EB0C9、4EB123 从 EAX 读取到首个零字节前，分别保留 .utf8 与 .hocr。另存无调试时原版写出的 .txt，中文按 CP936 可读。四例均得到行和词框，未见 ocrx_cinfo。单汉字可以单独成词，不能据此认定有逐字框。

|输入及语言|行 / 词|原始返回和文件|观察|
|---|---:|---|---|
|[columns](evidence-1221/ocr/columns.png) eng|2 / 9|[UTF-8](evidence-1221/ocr/columns.utf8) · [hOCR](evidence-1221/ocr/columns.hocr) · [TXT](evidence-1221/ocr/columns.txt)|跨栏按行。office, 连标点共用 bbox 122 49 238 89，置信度 95。|
|[small](evidence-1221/ocr/small.png) eng|1 / 3|[UTF-8](evidence-1221/ocr/small.utf8) · [hOCR](evidence-1221/ocr/small.hocr) · [TXT](evidence-1221/ocr/small.txt)|相同画面缩至 210×96，结果 uae is noose。|
|[vertical](evidence-1221/ocr/vertical.png) chi_sim|4 / 9|[UTF-8](evidence-1221/ocr/vertical.utf8) · [hOCR](evidence-1221/ocr/vertical.hocr) · [TXT](evidence-1221/ocr/vertical.txt)|两竖列被横向配对，第一行第、第，漏掉一、二，出现引号。|
|[mixed](evidence-1221/ocr/mixed.png) chi_sim+eng|1 / 11|[UTF-8](evidence-1221/ocr/mixed.utf8) · [hOCR](evidence-1221/ocr/mixed.hocr) · [TXT](evidence-1221/ocr/mixed.txt)|全角字母数字输出分隔的半角字符，叹号位置读成 1。不能归纳为固定全半角转换。|

**未决。** 未取得原版可搜索 PDF，不能把 hOCR 坐标当作 PDF 文字层。连笔拆分、缺字补位、字框插值、前端坐标变换均未证实。

## 8 水印匹配与移除

**M1 静态。** F033 资源偏移 35FE15 为样本 PDF 图片水印区，36051C 绑定 btnAddClick → 6BD568，先取选中项，调用 6BD404。3622E3 的 sbtDelimgClick → 6BE2A4 属于列表操作。btnremoveallClick 6C1648 和 btnremoveandsaveasClick 6C183C 都调用 6C043C。后者所在批处理内 6C0884 调 6639F0、6C0930 调 6C2204，随后有 6790A8 调用。偏移 2743D7–27445F 可见页图像枚举、属性和数据接口，33AB9B、33ABB8 有内容流处理器和图像解码单元。未确认以上接口都在匹配分支执行。

**M2 样本检查。** 随包 Demo-Sample.pdf 共 7 页。用 PyMuPDF get_images(full=True) 查看，前四页依次为对象 28、无枚举项、43 和 44、49（软蒙版 48）。这是输入结构，尚无原版移除输出。控件支持挑选图片，无法凭此确定是压缩字节、解码图、对象身份、位置或内容流匹配。也未确认嵌套 Form、透明度、再压缩、与扫描底图合成、背景修补和误删恢复。测试应将相同像素不同对象、同对象不同矩阵和扁平扫描页分别比较，避免把删整张底图误记为修复。

## 9 CHM 兼容

**H1 静态。** F001 偏移 D6000–D625C 指向 -decompile、hh.dll、HHC 和临时 INI、pdf.dll。F002 有 hhctrl.ocx 字符串。F003 含 QWebPage（AF5E00）、WebKit 资源、html2pdf.cpp:481 的 loadFinished(bool) 信号与槽（C422D8–C42314）和 printingNewPage。渲染链指向 Qt WebKit。解包与打印为不同阶段，无法据此证明 IE 接口或 ActiveX 行为。F004 ptk.exe 未确认执行。

**H2 组件实测。** F002 -decompile 输出目录 demo.chm，输入 SHA-256 为 BB7A092AB70872736B5C5903D2FB7703DC33859AC95AA1FD0CB95DCA7545F989，返回 0，解出 54 个文件，含 pdfctpdoc.hhc。以下改用自制 HHC 和 HTML，单独执行 F003 加 INI 绝对路径。未把两段拼成一次 GUI 实测。

**H3 组件实测。** 在含 F003 副本的测试目录先用 [check.py](evidence-1221/chm/check.py) 生成 A4 纵向、四边 20、关闭页眉页脚的 INI，再运行 [variants.py](evidence-1221/chm/variants.py) 与 [network.py](evidence-1221/chm/network.py)，后两者参数为证据 chm 目录绝对路径。[原始日志](evidence-1221/chm/runs.log)含 Qt 的 Windows 版本提示。

- [两章 HHC](evidence-1221/chm/a.hhc) → [首章](evidence-1221/chm/a.htm)链接到[次章](evidence-1221/chm/b.htm)的 #end → [普通输出](evidence-1221/chm/normal.pdf)。两个书签指向 1、2，Jump 文本可提取，两页 get_links() 均为空。立即写入的 Immediate 与延时 2 秒的 Delayed 都未提取到，不能分辨脚本禁用、执行失败或等待策略。
- print_toc=1 → [目录输出](evidence-1221/chm/toc.pdf)三页，书签目标随目录移至 2、3。第二章改为不存在的文件 → [缺章输出](evidence-1221/chm/missing.pdf)，仍返回 0、保留第二书签和无可提取文字的第二页。仅检查退出码会漏报。
- [回环 HTTP 测试](evidence-1221/chm/network.log)只监听 127.0.0.1，收到 GET /fixture.png，返回 200。[输出](evidence-1221/chm/net.pdf)含 1200×550 的 JPEG 图像对象，未提取到 Scripted。不能推广至公网、HTTPS、离线缓存或超时处理。

## 10 录屏、系统音频和双屏

**A1 静态。** F049 → 405FAD 用 (1,0) 初始化 4809B4，405FFF 用 (0,0x20000) 初始化 4809B0。404F90 → 默认端点（角色 0）→ Activate → GetMixFormat → 404EE0 → Initialize（共享、时长参数 10000000 个 100 ns、周期 0）→ GetBufferSize → GetService。与 WASAPI 默认采集端点和渲染端点回环录制相符。1 秒为请求的缓冲时长，不能等同实际延迟。

**A2 静态。** 405E91 比较两个对象的 +2C，B4 计数加 4 仍小于 B0 时调用 405110 再检查。405EE6 附近双路选择较小计数。406335 → 4059E0 检查两路通道数，小于 2 时第一路复制 1024 个双字节样本，第二路的 405A60 循环按字节成对复制 2048 字节，不能假定两路等价。405A82 → 4058B0 处理 2048 个有符号 16 位值，双负用 x+y+xy/D，其余用 x+y−xy/D，向零截断并夹到 −32768…32767。D 由 44F210 输入 2、15 的结果减 1，推测为 32767，未动态读取。时间戳和该计数的单位未核实。

**A3 静态。** 41AD50 尝试 WIN8_API.dll（DXGI），加载失败进入 41AE30 尝试 WIN7_API.dll（D3D9），加载失败时 41AE71 传 0 给 41AD20 → 41AF20 的 BITBLT.dll。仅证实加载失败路径。F049 导入 avcodec-57、avformat-57 等。40AD94、40B062 → 4010A0 → av_interleaved_write_frame，408239、40B0C0、40F25E → 401098 → av_write_trailer。GetCursorPos 和鼠标光圈配置不能定位合成层。

**运行边界。** 未录制实际桌面或私人音频，未取得媒体文件及当时加载的后端。混合 DPI、负坐标、暂停续录 PTS、断开设备及退出时是否都能写尾仍未确定。可用受控测试桌面、两路独立短音及跨屏标尺记录各帧位置、音频时间和最后一包，再与封装尾对照。

## 第二轮复核 · 2026-12-22

以下结论更新上文未决项。复核用同一批哈希，见 [Craft Anything 函数证据 ID](evidence-1221/functions.txt) 和[证据文件校验表](evidence-1221/sha256.txt)。指令仿真直接运行指定范围的 x86 指令，只能验证被执行的分支，不代表 Windows 前端已经运行。

### 1–5 更新

- **播放与工程 SL6–10**　[原分册](取证12-21-幻灯片.md)补齐了单字节字段名。保存和加载三个属性的对象偏移一致，加载时取属性的节点却和取文本的节点不同。播放器按 Musics 子项依次建表。169 号效果在每次调用时保存、重设并恢复种子。150–152 取入口 EDX 位图的句柄最低位。仍缺重开、混音播放、倒拖与销毁时的真实时序。
- **纠偏 S05**　[扫描与照片分册](取证12-21-扫描照片.md)追加了解码器候选。未找回旧任务的输入流和逐级位图，不能把差两个投票格直接归因为某个解码器。
- **DICOM D8–10**　[分册](取证12-21-DICOM.md)和[第二批样本](assets/dcm1222.zip)记录 82 次原版调用。79 张单帧图的 20,224 个像素与分册的窗位、窗宽、斜率、截距模型一致。反转标签在所测输入下未改变 BMP。三帧按存储顺序导出，递减帧号与逐帧窗口未改变这一输出。该拟合不唯一，不能把它当作指令顺序。
- **照片 P05–09**　视觉分支对同位置的加权灰度做平均绝对差。原指令仿真中 JPEG 重压缩、调色、增亮、裁剪、镜像分数分别为 99.65%、99.92%、85.88%、93.73%、49.80%。[原始分数](evidence-1221/photo.txt)尚未经过界面舍入。阈值为 95% 时灰度 100、110、120 的两组相邻图均匹配，首尾不匹配。外层与内层跳过已入组项，支持按代表图分组的解释，仍缺换序扫描的 GUI 输出。

### 6 转换选项 W6

REA 对 F031 副本的 inspect_managed_members 证据为 ev_17c9491315388ac220c90d3e6ce1bb1fbf4272a54d39fa76319e31f948e1e371。[方法检查脚本](evidence-1221/il.ps1)与[方法记录](evidence-1221/methods.log)按反射解析三个入口。另以同一副本目录为工作目录，用 32 位 Windows PowerShell 实例化 F030 默认选项，见[脚本](evidence-1221/opts.ps1)和[结果](evidence-1221/options.log)。

|入口|方法体可见的设置|可验证边界|
|---|---|---|
|PDFToDoc.Convert|Document(输入) → Save(输出, SaveFormat 枚举 1 即 Doc)|未显式传 DocSaveOptions|
|PDFToDoc.ConvertToDOCX|新建 DocSaveOptions → Format 设为 1 即 DocX → Save|新实例默认 Mode=Textbox，RecognizeBullets=False，RelativeHorizontalProximity=1.5，双轴 300 DPI。方法体只显式改 Format|
|PdfToPPT.Convert|新建 PptxSaveOptions → Save|没有逐页自行绘制的循环|

三个方法均有异常分支写消息、返回 −1。结合 W2–5，具体文字识别与图片保留主要应继续查 F030，不能根据这三个封装方法推出复杂蒙版判定阈值。

### 7 连字与缺口 O4

[输入](evidence-1221/ocr/joined.png)由 [joined.py](evidence-1221/ocr/joined.py) 以 Times 72 像素、300 DPI 生成。O3 模板将 NAME 换为 joined、LANG 换为 eng、observed.txt 换为 joined.txt。保存[调试记录](evidence-1221/ocr/joined.log)、[UTF-8](evidence-1221/ocr/joined.utf8)、[hOCR](evidence-1221/ocr/joined.hocr)和[落盘文本](evidence-1221/ocr/joined.txt)。

原版返回 3 行、10 个词。office 与 ofﬁce（U+FB01）都读成 office，框分别为 (52,50,215,101)、(309,50,469,101)。ﬁle 与 file 都读成 file。AB D 被读为一个 ABD，框 (337,186,503,235)，没有为缺口补 C。Hello,、world!、(123.45) 各自连标点共用词框。由这些结果不能反推每个字符独立边界，也不能证明手写连笔按同一规则处理。

### 8 水印匹配 M3–M5

**M3 静态，匹配条件。** F033 的 6C0884 调用 6639F0 时 EDX=6BCB2C、ECX=6BCB94。后者保存至栈帧 −24h。663EB4 之后将候选流定位至开头，间接调用 −24h。6BCB94 按流长度分配空间，回到起点后读取全流 → 6BCC07 调 5B6240 产生 16 字节摘要 → 6BCC12 调 5B62B0 将每字节写成两位十六进制 → 在 713D7C 指向的列表用虚表 +54h 查找。返回负数判未命中。5B6E47、5B6E4F、5B6E7D 的常量与 MD5 一致。另一路 6BCE04、6BCE0F 也调用这对函数。Craft 识别到 6639F0，未单独识别两个 Delphi 事件入口，回调地址由 objdump 交叉检查。

**M4 静态，命中动作。** 6C05CD 初始化 713D78，随后设置宽高各 1、像素格式参数 6，在 (0,0) 写 FFFFFF 并保存到流。命中后 6BCC28 取此流，写入返回槽并回卷。调用者还要求 EBX 为 1 或 3 才继续处理，6640 附近另有 1×1 分支。因而不能将命中直接等同于最终 PDF 保留白块。

**M5 推论和边界。** 此回调比较候选流内容的摘要，没有直接比较页面坐标、旋转矩阵、PDF 对象号或视觉距离。相同候选字节换位置仍应命中，但上游可能筛选对象。663E 段既可取 +68h，也可调用 5FDBB8 生成数据，还不能断言比较的总是原始压缩流。若重压缩改变传入字节，预计不会命中。透明度改动是否影响流取决于软蒙版是否独立。未取得嵌套 Form 或合成底图的处理后文件，不将 1×1 替换解释为底图修复或可撤销操作。

### 9 脚本和资源等待 H4

[测试脚本](evidence-1221/chm/wait_test.py)沿用 H3 的工作目录和参数。页面含 noscript、同步 document.write、100 ms 后追加正文、同章锚点与外部链接。仅图片访问本机回环服务器。[实测日志](evidence-1221/chm/wait.log)如下。

|条件|原版结果|
|---|---|
|[图片延迟 1.5 秒后成功](evidence-1221/chm/slow.pdf)|进程耗时 1.787 秒，返回 0，嵌入 1200×550 图片|
|[图片返回 404](evidence-1221/chm/missingImg.pdf)|耗时 0.176 秒，返回 0，未枚举到图片|

两份均出现 NoJS，未提取到 Written 或 Later，链接文字还在，第一页 get_links() 为空。此配置下呈现脚本禁用时的后备正文，同时能等候延迟图片。不能将其归结为统一固定等待时长，也没有证明所有脚本、IE 接口或 ActiveX 的行为。

### 10 混音与鼠标绘制 A4–A5

**A4 原指令仿真。** [mixer.py](evidence-1221/mixer.py) 接收 F049 完整路径，校验哈希后用 Unicorn 运行 4058B0，仅把分配器替换成固定缓冲区，保留 44F210 原计算。405930 实读 XMM2 低双精度为 **32767.0**。[结果](evidence-1221/mixer.log)含 8×8 边界矩阵，其余 1984 对按固定种子生成。2048 对全部符合 A2 公式。例如两路 30000 得 32533，两路 −32768 得 −32766，−30000 与 30000 得 27466。异号时也有乘积项，不能按简单相加实现。

**A5 静态。** DXGI、D3D9 初始化处 41ADE8、41AEC0 传入 41A600。回调取 4815D8 开始的矩形，将中心 480E80/84 加减 480E8C/90 得图像边界。41A640–41A666 按有符号坐标判断相交，恰好贴边不画。相交时对传入 HDC 建 GDI+ Graphics，绘制起点为中心减半尺寸。第二参数低字节非零时再减矩形左上角。状态 480E88 为 0、1 分别选 480E94、480E98，其他状态跳过。41A6EC → 41A510 → GdipDrawImageI，最后销毁 Graphics。与录制后端在 HDC 上叠加两种光圈图一致。该路径存在原点平移，尚未确认上游是否已进行 DPI 换算。未验证硬件双屏、录制暂停和拔出设备后的实际封装行为。
