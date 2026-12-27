# -*- coding: utf-8 -*-
"""Tool catalog aligned with the OfficeBox suites."""
from __future__ import annotations

from typing import Dict, List, NamedTuple
from officertools.platform_support import platform_profile
from officertools.engine.slideshow_rules import EFFECTS as SLIDESHOW_EFFECTS
from officertools.engine.media.recording_devices import AUDIO_MODES


class Field(NamedTuple):
    key: str
    label: str
    kind: str  # files, file, dir, text, number, choice, check, multiline
    default: str = ""
    options: tuple = ()
    help: str = ""


class Tool(NamedTuple):
    id: str
    name: str
    category: str
    summary: str
    fields: tuple
    exe: str


def F(key, label, kind, default="", options=(), help=""):
    return Field(key, label, kind, default, tuple(options), help)


ORIENTATION_FIELDS = (
    F("auto-orient", "自动识别并校正 90° / 180° / 270° 朝向", "check", "0"),
    F("orientation-confidence", "朝向最低置信度", "number", "5", (),
      "依赖 Tesseract osd；大幅缩小后低置信度会用高分辨率复核，方向冲突或依据不足时保留原朝向，并输出原因。"),
)


TOOLS: List[Tool] = [
    Tool("pdf-merge", "PDF 合并", "PDF", "按顺序把多个 PDF 合成一个。", (F("files", "PDF 文件", "files"),), "PDF合并"),
    Tool("pdf-split", "PDF 分割", "PDF", "按固定页数、页码区间或书签层级分割。", (
        F("file", "PDF 文件", "file"),
        F("span", "每份页数（和区间二选一）", "number", "1"),
        F("ranges", "页码区间", "text", "", (), "例如 1-3,5,8-10"),
        F("bookmark-level", "书签层级", "number", "0", (), "0 表示使用页数或区间。1 表示一级书签，2 表示二级书签。"),
    ), "PDF分割"),
    Tool("pdf-extract", "PDF 提取页面", "PDF", "把选中的页另存为一个 PDF。", (
        F("file", "PDF 文件", "file"),
        F("ranges", "页码", "text", "1", (), "例如 1-3,5"),
    ), "PDF提取页面"),
    Tool("pdf-delete", "PDF 删除页面", "PDF", "删掉指定页后保存。", (
        F("file", "PDF 文件", "file"),
        F("ranges", "要删除的页", "text", "", (), "例如 2,4-6"),
    ), "PDF删除页面"),
    Tool("pdf-rotate", "PDF 旋转", "PDF", "顺时针旋转选中页面。", (
        F("file", "PDF 文件", "file"),
        F("angle", "角度", "choice", "90", ("90", "180", "270")),
        F("ranges", "页码，空表示全部", "text"),
    ), "PDF旋转"),
    Tool("pdf-crop", "PDF 页面裁剪", "PDF", "按边距缩小页面可见区域，单位是点（1 点 = 1/72 英寸）。", (
        F("file", "PDF 文件", "file"),
        F("top", "上", "number", "36"),
        F("right", "右", "number", "36"),
        F("bottom", "下", "number", "36"),
        F("left", "左", "number", "36"),
        F("ranges", "页码，空表示全部", "text"),
    ), "PDF页面裁剪"),
    Tool("pdf-nup", "PDF 多页合一", "PDF", "把多页缩排到一张纸上。", (
        F("file", "PDF 文件", "file"),
        F("cols", "列", "number", "2"),
        F("rows", "行", "number", "2"),
    ), "PDF多页合一"),
    Tool("pdf-pagenum", "PDF 加页码", "PDF", "在页面底部写上页码。", (
        F("file", "PDF 文件", "file"),
        F("start", "起始编号", "number", "1"),
        F("fmt", "格式", "text", "{n} / {total}"),
    ), "PDF加页码"),
    Tool("pdf-watermark", "PDF 加水印", "PDF", "给页面加上文字水印。", (
        F("file", "PDF 文件", "file"),
        F("text", "水印文字", "text", "内部资料"),
        F("size", "字号（点）", "number", "48"),
        F("opacity", "不透明度 0-1", "text", "0.18"),
    ), "PDF加水印"),
    Tool("pdf-unlock", "PDF 解密", "PDF", "用打开密码生成一份未加密的 PDF。", (
        F("file", "PDF 文件", "file"),
        F("password", "打开密码", "text"),
    ), "PDF解密"),
    Tool("pdf-lock", "PDF 加密", "PDF", "设置打开密码。", (
        F("file", "PDF 文件", "file"),
        F("password", "打开密码", "text"),
    ), "PDF加密"),
    Tool("pdf-optimize", "PDF 压缩", "PDF", "压缩内容流。扫描件体积要明显变小，需要本机装有 Ghostscript。", (
        F("file", "PDF 文件", "file"),
        F("gs", "尝试 Ghostscript", "check", "1"),
    ), "PDF压缩"),
    Tool("pdf-bw", "PDF 转黑白", "PDF", "把页面渲染成灰度后再组成 PDF。需要 Ghostscript 或 pdftoppm。", (
        F("file", "PDF 文件", "file"),
        F("dpi", "渲染分辨率", "choice", "200", ("150", "200", "300", "400")),
    ), "PDF转黑白"),
    Tool("pdf-deskew", "PDF 纠偏", "PDF", "检测页面倾斜并转正。需要 Ghostscript 或 pdftoppm。", (
        F("file", "PDF 文件", "file"),
        F("dpi", "渲染分辨率", "choice", "200", ("150", "200", "300")),
    ), "PDF纠偏"),
    Tool("pdf-images", "PDF 提取图片", "PDF", "导出内嵌图片，保留原始像素。", (F("file", "PDF 文件", "file"),), "PDF提取图片"),
    Tool("pdf-to-image", "PDF 转图片", "PDF", "按真实 DPI 把每一页导出为 PNG。需要 Ghostscript 或 pdftoppm。", (
        F("file", "PDF 文件", "file"),
        F("dpi", "分辨率", "choice", "200", ("72", "150", "200", "300", "400", "600")),
    ), "PDF转图片"),
    Tool("pdf-to-text", "PDF 转文本", "PDF", "提取可选中文字。扫描件请用 OCR。", (F("file", "PDF 文件", "file"),), "PDF转文本"),
    Tool("pdf-to-swf", "PDF 转 SWF", "PDF", "生成按页循环播放的 SWF，保留页面外观，文字转为图片。需使用兼容 SWF 的播放器。", (
        F("file", "PDF 文件", "file"),
        F("dpi", "画面分辨率", "choice", "96", ("72", "96", "150", "200")),
        F("interval", "每页时长（秒）", "number", "4"),
    ), "PDF转SWF"),
    Tool("pdf-to-html", "PDF 转 HTML", "PDF", "把文本按页写成 HTML。", (F("file", "PDF 文件", "file"),), "PDF转HTML"),
    Tool("pdf-to-word", "PDF 转 Word", "PDF", "提取 PDF 文字并按段落生成 DOCX，不保留原始版式。扫描件请先进行 OCR 识别。", (
        F("file", "PDF 文件", "file"),
    ), "PDF转Word"),
    Tool("pdf-to-excel", "PDF 转 Excel", "PDF", "提取表格到 XLSX，保留合并单元格；表格外正文按行保存，扫描页需先 OCR。", (
        F("file", "PDF 文件", "file"),
        F("table-strategy", "表格识别方式", "choice", "auto", ("auto", "lines", "text"),
          "auto：表格线及对齐数据表；lines：仅表格线；text：文字推断，结果需校对。"),
    ), "PDF转Excel"),
    Tool("pdf-to-ppt", "PDF 转 PowerPoint", "PDF", "每页生成一张幻灯片，可保留原貌或导出可编辑文字、常见矢量路径与独立图片。", (
        F("file", "PDF 文件", "file"),
        F("ppt-mode", "输出方式", "choice", "visual", ("visual", "editable"),
          "visual：保留原貌；editable：文字可编辑，字体和位置需校对。"),
        F("extended-edit", "增强编辑（透明图形与蒙版）", "check", "0", (),
          "仅 editable 生效。尝试将更多叠加效果转换为可改色的图形。部分图形会按可见区域拆分，无法确认时保留原貌。"),
        F("ppt-tables", "转换为可编辑表格", "check", "0", (),
          "仅 editable 生效。识别带实线边框的表格和合并单元格。边框或文字位置无法核对时保留原有线条和文本框。"),
        F("dpi", "图形分辨率", "choice", "150", ("96", "150", "200", "300")),
        F("embed-fonts", "嵌入源 PDF 字体（允许编辑时）", "check", "1"),
    ), "PDF转PowerPoint"),
    Tool("pdf-info", "PDF 信息", "PDF", "查看页数、页面尺寸和元数据。", (F("file", "PDF 文件", "file"),), "PDF信息"),
    Tool("pdf-rename", "PDF 批量重命名", "PDF", "用标题或页数给 PDF 重新命名。", (
        F("files", "PDF 文件", "files"),
        F("pattern", "名称模板", "text", "{title}", (), "{title} {pages} {name} {n}"),
    ), "PDF重命名"),
    Tool("img-to-pdf", "图片转 PDF", "PDF", "按图片原始像素嵌入，默认 300 DPI，避免发糊。", (
        F("files", "图片", "files"),
        F("dpi", "PDF 分辨率标记", "choice", "300", ("150", "200", "300", "600")),
    ), "图片转PDF"),
    Tool("tiff-merge", "TIFF 合并分割", "PDF", "多页 TIFF 合并，或按页拆开。", (
        F("files", "TIFF 文件", "files"),
        F("mode", "操作", "choice", "merge", ("merge", "split")),
    ), "TIFF合并分割"),
    Tool("chm-to-pdf", "CHM 转 PDF", "格式转换", "解出 HTML 后按目录生成含书签的 PDF，保留正文、图片和表格。", (
        F("file", "CHM 文件", "file"),
        F("chm-toc", "在正文前插入可点击的目录页", "check", "0"),
        F("chm-toc-title", "目录标题", "text", "目录"),
        F("chm-keep-missing", "目录中的章节文件缺失时保留空白页和书签", "check", "0"),
        F("chm-renderer", "网页渲染方式", "choice", "builtin", ("builtin", "chromium"),
          "builtin：内置静态渲染；chromium：使用已安装的 Chrome/Edge/Chromium，支持现代 CSS。"),
        F("browser-path", "浏览器程序路径，可空", "file"),
        F("chm-scripts", "执行章节脚本（仅 Chromium）", "check", "0"),
        F("script-wait", "脚本等待秒数（0～30）", "number", "1"),
    ), "CHM转PDF"),
    Tool("img-convert", "图片格式转换", "图片", "批量转换为 PNG、JPEG、WEBP、BMP、TIFF 或 GIF。", (
        F("files", "图片", "files"),
        F("fmt", "目标格式", "choice", "png", ("png", "jpeg", "webp", "bmp", "tiff", "gif")),
        F("quality", "JPEG/WEBP 质量", "number", "92"),
    ), "图片格式转换"),
    Tool("img-resize", "图片改尺寸", "图片", "按像素或百分比缩放，使用高质量重采样。", (
        F("files", "图片", "files"),
        F("mode", "方式", "choice", "pixel", ("pixel", "percent", "width", "height")),
        F("width", "宽", "number", "1920"),
        F("height", "高", "number", "1080"),
        F("percent", "百分比", "number", "50"),
    ), "图片改尺寸"),
    Tool("img-compress", "图片压缩", "图片", "缩小 JPEG/WEBP 体积，可选限制长边。", (
        F("files", "图片", "files"),
        F("quality", "质量", "number", "80"),
        F("max-edge", "长边上限，0 表示不限制", "number", "0"),
    ), "图片压缩"),
    Tool("img-crop", "图片裁剪", "图片", "按像素边距或中心尺寸裁剪。", (
        F("files", "图片", "files"),
        F("mode", "方式", "choice", "margin", ("margin", "center")),
        F("top", "上 / 中心高", "number", "0"),
        F("right", "右 / 中心宽", "number", "0"),
        F("bottom", "下", "number", "0"),
        F("left", "左", "number", "0"),
    ), "图片裁剪"),
    Tool("img-watermark", "图片水印", "图片", "平铺或居中文字水印。", (
        F("files", "图片", "files"),
        F("text", "文字", "text", "草稿"),
        F("opacity", "不透明度 0-255", "number", "80"),
        F("watermark-mode", "排列方式", "choice", "tile", ("tile", "single"), "tile：平铺；single：单点定位。"),
        F("watermark-x", "水平位置（%）", "number", "50"),
        F("watermark-y", "垂直位置（%）", "number", "50"),
    ), "图片水印"),
    Tool("img-splice", "图片拼接", "图片", "横向或纵向拼成一张图，不缩放原图像素。", (
        F("files", "图片（按顺序）", "files"),
        F("direction", "方向", "choice", "vertical", ("vertical", "horizontal")),
        F("gap", "间距像素", "number", "0"),
    ), "图片拼接"),
    Tool("img-stamp", "图片时间戳", "图片", "把日期时间画到图片上。", (
        F("files", "图片", "files"),
        F("text", "文字，空则用当前时间", "text"),
        F("corner", "位置", "choice", "bottom-right", ("bottom-right", "bottom-left", "top-right", "top-left")),
    ), "图片时间戳"),
    Tool("img-exif", "图片 EXIF", "图片", "查看或清除拍摄信息。", (
        F("files", "图片", "files"),
        F("action", "操作", "choice", "view", ("view", "strip")),
    ), "图片EXIF"),
    Tool("img-effect", "图片效果", "图片", "亮度、对比度、锐化和灰度。", (
        F("files", "图片", "files"),
        F("brightness", "亮度 1 为原图", "text", "1"),
        F("contrast", "对比度 1 为原图", "text", "1"),
        F("sharpness", "锐度 1 为原图", "text", "1"),
        F("gray", "转为灰度", "check", "0"),
    ), "图片效果"),
    Tool("png-to-ico", "PNG 转图标", "图片", "生成含 16 到 256 像素的 ICO，大屏上图标保持清晰。", (
        F("file", "PNG 文件", "file"),
    ), "PNG转图标"),
    Tool("slideshow", "图片幻灯片", "图片", "生成可离线打开的 HTML 幻灯片，图片以原始分辨率嵌入显示。", (
        F("files", "图片", "files"),
        F("title", "标题", "text", "幻灯片"),
    ), "图片幻灯片"),
    Tool("qrcode", "二维码", "图片", "生成高分辨率 PNG 二维码。", (
        F("text", "内容", "multiline", "https://"),
        F("box", "单块像素", "number", "12"),
    ), "二维码"),
    Tool("barcode", "一维码", "图片", "生成 Code128 条码。", (
        F("text", "内容", "text", "1234567890"),
        F("module", "模块宽度", "number", "2"),
    ), "一维码"),
    Tool("pdf417", "PDF417 码", "图片", "生成 PDF417 二维条码。", (
        F("text", "内容", "multiline", "HELLO"),
    ), "PDF417"),
    Tool("pick-color", "屏幕拾色", "图片", "在图片上点选，读取原始像素颜色。", (F("file", "图片", "file"),), "拾色器"),
    Tool("dicom-preview", "DICOM 转图片", "格式转换", "按窗宽窗位或调色板导出 8 位 PNG/JPEG；增强超声按空间、时间组合数据帧。", (
        F("file", "DICOM 文件", "file"),
    ), "DICOM转图片"),
    Tool("ocr-image", "图片 OCR", "识别", "调用本机 Tesseract 识别图片文字。", (
        F("files", "图片", "files"),
        F("lang", "语言", "text", "chi_sim+eng"),
    ), "图片OCR"),
    Tool("ocr-pdf", "PDF OCR", "识别", "先把页面渲染成图再识别。需要 Tesseract，以及 Ghostscript 或 pdftoppm。", (
        F("file", "PDF 文件", "file"),
        F("lang", "语言", "text", "chi_sim+eng"),
        F("dpi", "分辨率", "choice", "300", ("200", "300", "400")),
    ), "PDFOCR"),
    Tool("ocr-screen", "屏幕 OCR", "识别", "截取全屏后识别文字。需要 Tesseract。", (
        F("lang", "语言", "text", "chi_sim+eng"),
    ), "屏幕OCR"),
    Tool("screenshot", "截屏", "录屏截屏", "按显示器真实像素截取全屏。", (), "截屏"),
    Tool("screen-record", "屏幕录像", "录屏截屏", "录制屏幕，可选择麦克风、系统声音或两路混音。", (
        F("seconds", "录制秒数，0 表示手动停止", "number", "15"),
        F("fps", "帧率", "number", "30"),
    ), "屏幕录像"),
    Tool("gif-record", "GIF 录制", "录屏截屏", "用 FFmpeg 把屏幕录成 GIF。", (
        F("seconds", "秒数", "number", "5"),
        F("fps", "帧率", "number", "12"),
    ), "GIF录制"),
    Tool("voice-record", "录音", "录屏截屏", "用 FFmpeg 录制麦克风。", (
        F("seconds", "秒数", "number", "10"),
        F("audio-device", "麦克风", "text"),
    ), "录音"),
    Tool("audio-mix", "两路音频混合", "录屏截屏", "按原版 16 位非线性公式混合两路音频，保留第二路延迟。", (
        F("first", "第一路音频", "file"), F("second", "第二路音频", "file"),
        F("second-delay", "第二路延迟（秒）", "number", "0"),
    ), "两路音频混合"),
    Tool("annotate", "截图标注", "录屏截屏", "在截图上画线、矩形和文字，按原始像素保存。", (), "截图标注"),
    Tool("magnifier", "放大镜", "录屏截屏", "放大屏幕上的一块区域，按真实像素取样。", (
        F("factor", "倍数", "choice", "2", ("2", "3", "4")),
    ), "放大镜"),
    Tool("audio-convert", "音频转换", "格式转换", "用 FFmpeg 批量转换音频。", (
        F("files", "音频文件", "files"),
        F("fmt", "格式", "choice", "mp3", ("mp3", "wav", "flac", "aac", "ogg", "m4a")),
    ), "音频转换"),
    Tool("video-convert", "视频转换", "格式转换", "用 FFmpeg 批量转换视频。", (
        F("files", "视频文件", "files"),
        F("fmt", "格式", "choice", "mp4", ("mp4", "mkv", "webm", "mov", "avi")),
    ), "视频转换"),
    Tool("office-convert", "办公文档转换", "格式转换", "使用本地文档组件保留版式，文档、表格和演示文稿需选择兼容的目标类型。", (
        F("files", "文档", "files"),
        F("fmt", "目标", "choice", "pdf", ("pdf", "txt", "html", "docx", "doc", "odt", "rtf", "xlsx", "xls", "ods", "pptx", "ppt", "odp", "epub")),
        F("layout", "转换方式", "choice", "preserve", ("preserve", "text"), "preserve 保留版式，text 仅提取文字（txt/docx/html）。"),
    ), "办公文档转换"),
    Tool("office-to-image", "文档转图片", "格式转换", "先将文档转成 PDF，再导出 PNG 图片。需要本机文档转换组件。", (
        F("files", "文档", "files"),
        F("dpi", "分辨率", "choice", "150", ("72", "150", "200", "300")),
    ), "文档转图片"),
    Tool("office-to-text", "文档转文本", "格式转换", "从 DOCX、XLSX、PPTX、HTML、TXT 提取文字。", (
        F("files", "文档", "files"),
    ), "文档转文本"),
    Tool("speech", "文字转语音", "格式转换", "Windows 使用系统语音，macOS 使用 say，Linux 使用 espeak。", (
        F("text", "文字", "multiline", "你好"),
        F("rate", "语速", "number", "0"),
    ), "文字转语音"),
    Tool("dup-files", "重复文件", "文件", "按内容哈希查找完全相同的文件。", (
        F("dir", "文件夹", "dir"),
    ), "重复文件"),
    Tool("dup-photos", "重复图片", "文件", "按显示朝向、画面、颜色和比例查找相似图片；并排对比后可移到可恢复备份。", (
        F("dir", "文件夹", "dir"),
        F("comparison", "比较方式", "choice", "safe", ("safe", "original-pixels"),
          "safe 逐帧核对画面与透明度，透明图须同尺寸且透明度一致。original-pixels 按原版亮度差评分，长边超过 200 时采样为 200×200。限采样后同尺寸的单帧 RGB 或灰度图。"),
        F("threshold", "安全筛选距离阈值（0～256）", "number", "6", (),
          "仅用于 safe，越小越严格。"),
        F("similarity", "原版最低评分（1～100%）", "number", "95", (),
          "仅用于 original-pixels。按首张未入组图片作代表，评分按 0.1% 舍入后达到阈值即匹配，清理前仍须核对画面。"),
    ), "重复图片"),
    Tool("dup-audio", "重复音频", "文件", "按文件内容查找重复音频。", (
        F("dir", "文件夹", "dir"),
    ), "重复音频"),
    Tool("rename", "批量重命名", "文件", "支持 {n} {name} {ext} {date}。", (
        F("files", "文件", "files"),
        F("pattern", "新名称", "text", "{n}_{name}{ext}"),
    ), "批量重命名"),
    Tool("filetime", "修改文件时间", "文件", "设置访问时间和修改时间。", (
        F("files", "文件", "files"),
        F("when", "时间", "text", "", (), "YYYY-MM-DD HH:MM:SS，空表示现在"),
    ), "修改文件时间"),
    Tool("zip-batch", "批量压缩", "文件", "每个文件单独打包，或打成一个压缩包。", (
        F("files", "文件", "files"),
        F("mode", "方式", "choice", "one", ("one", "each")),
        F("password", "ZIP 密码，留空不加密", "text", "", (), "填写后使用 AES-256 加密，解压软件需支持 AES ZIP。"),
    ), "批量压缩"),
    Tool("unzip-batch", "批量解压", "文件", "把 ZIP 解到同名文件夹。", (F("files", "ZIP 文件", "files"),), "批量解压"),
    Tool("mkdir-batch", "批量建文件夹", "文件", "一行一个文件夹名。", (
        F("dir", "放在这个目录下", "dir"),
        F("names", "名称列表", "multiline", "文件夹1\n文件夹2"),
    ), "批量建文件夹"),
    Tool("autocopy", "文件复制", "文件", "把文件复制到目标文件夹，同名时可选覆盖。", (
        F("files", "文件", "files"),
        F("dir", "目标文件夹", "dir"),
        F("overwrite", "覆盖同名", "check", "0"),
        F("watch-source", "监控来源目录，可空", "dir", "", (), "填写后持续监控该目录，复制稳定写入的文件，保留子目录结构。"),
        F("watch-pattern", "监控文件名规则", "text", "*", (), "支持 *.pdf、*.png 等，可用分号分隔多条规则。"),
        F("watch-preview", "只预览监控规则", "check", "1"),
    ), "文件复制"),
    Tool("checksum", "文件校验", "文件", "计算 MD5 和 SHA256。", (F("files", "文件", "files"),), "文件校验"),
    Tool("textdiff", "文本比较", "文件", "按行比较两段文字或两个文本文件。", (
        F("file-a", "文件 A，可空", "file"),
        F("file-b", "文件 B，可空", "file"),
        F("text-a", "文本 A", "multiline"),
        F("text-b", "文本 B", "multiline"),
    ), "文本比较"),
    Tool("calc", "计算器", "系统", "四则运算、乘方和百分数。表达式在本地计算。", (
        F("expr", "表达式", "text", "1+2*3"),
    ), "计算器"),
    Tool("shutdown", "定时关机", "系统", "到时间后关机、重启或休眠。", (
        F("minutes", "延迟分钟", "number", "30"),
        F("action", "动作", "choice", "shutdown", ("shutdown", "restart", "sleep", "cancel")),
        F("confirm", "我确认执行", "check", "0"),
    ), "定时关机"),
    Tool("disk-bench", "磁盘测速", "系统", "对所选文件夹做顺序写入和读取。", (
        F("dir", "测试目录", "dir"),
        F("mb", "测试大小 MB", "number", "256"),
    ), "磁盘测速"),
    Tool("pdf-reader", "PDF 阅读", "阅读", "分页显示提取出的文字，并可以用系统程序打开原文件。", (
        F("file", "PDF 文件", "file"),
    ), "PDF阅读"),
    Tool("image-viewer", "图片查看", "阅读", "按原始像素查看图片，可放大到 100% 以上。", (
        F("file", "图片", "file"),
    ), "图片查看"),
]

# Shared options keep the form and command-line parameter names in one place.
_extra = {
    "ocr-pdf": (F("password","PDF 打开密码，可空","text"),F("ranges","识别页码范围，留空全部","text")),
    "ocr-screen": (F("bbox","识别区域：左,上,宽,高；留空全屏","text"),),
    "office-convert": (F("component","文档转换程序，可空以自动检测","file"),),
    "office-to-image": (F("component","文档转换程序，可空以自动检测","file"),),
    "dicom-preview": (
        F("fmt","输出格式","choice","png",("png","jpeg"),
          "PNG 无损保存显示像素；JPEG 默认质量 80。选择 original-gray 时，JPEG 使用已核实的原版灰度编码。"),
        F("stored-png16", "按原始数值导出 16 位 PNG", "check", "0", (),
          "仅 standard、PNG、100% 的无符号 9～16 位灰度或 RGB。按存储值保存，不拉伸、不反转，不使用窗宽窗位、色彩校正或覆盖层。较低有效位数会显得偏暗，不保留 DICOM 元数据。"),
        F("jpeg-quality","JPEG 质量（5～95）","number","80",(),
          "JPEG 接受 5～95 的整数，较低质量生成更小文件。8 位 PNG 忽略此项，原始值 16 位 PNG 请保持默认 80。"),
        F("display-profile","显示兼容方式","choice","standard",("standard","original-gray","original-color"),
          "standard 使用标准显示。original-gray 用于未压缩 16 位灰度。有符号或低位深限单帧，全 16 位无符号支持正斜率、顶层窗口和 MONOCHROME1/2 多帧，限 100% 且不反转，不使用逐帧窗口或查找表。"
          "original-color 支持显式小端 8 位 RGB、YBR_FULL 或 16 位普通调色板，限原尺寸 PNG，请保留 auto 并关闭覆盖层。"),
        F("scale","导出缩放比例（%）","text","100",(),"100 为原尺寸，200 为宽高各两倍；可输入小数。"),
        F("scale-filter","缩放插值","choice","lanczos",("nearest","bilinear","bicubic","lanczos"),
          "仅标准显示使用此选项：nearest 保留离散像素，其余方式平滑缩放；原版灰度兼容固定使用原版取样。"),
        F("voi-mode","显示方式","choice","auto",("auto","window","lut","range"),
          "auto 优先文件 VOI 查找表，其次窗宽窗位；window 使用文件窗口；lut 使用查找表；range 按像素范围。补充调色板仅调整灰度；增强调色板使用各路径的文件预设，不支持 range。"),
        F("voi-preset","文件显示预设序号（从 1 开始）","number","1"),
        F("window-width","手动窗宽，0 使用上方设置","text","0",(),
          "大于 0 时覆盖文件显示预设，使用 LINEAR 窗宽；可输入小数，至少为 1。"),
        F("window-center","手动窗位（指定窗宽时生效）","text","0"),
        F("show-overlays","显示覆盖层（标注/ROI）","check","0",(),
          "支持独立数据及未压缩整数像素闲置位中的旧式覆盖层，按原点与帧号叠加。"),
        F("overlay-color","覆盖层颜色","text","#FFFF00"),
        F("overlay-origin","覆盖层原点：行,列；留空按文件","text","",(),
          "手动填写时作用于全部覆盖层，坐标从 1 开始，允许负数；仅在显示覆盖层时生效。"),
        F("acr-nema","兼容 ACR-NEMA 1.0/2.0 旧灰度影像","check","0",(),
          "仅识别明确的旧格式标识；缺少通道数时使用 1，缺少颜色解释时使用 MONOCHROME2，并报告补用参数。"),
        F("big-endian-32","32 位大端像素排列","choice","ow",("ow","integer"),
          "ow：标准 16 位低位字在前；integer：兼容按整 32 位大端写入的文件。仅影响原生 32 位大端整数像素及其覆盖层。"),
    ),
    "pdf-optimize": (F("preset","压缩级别","choice","ebook",("screen","ebook","printer","prepress","default")),F("dpi","图片目标分辨率","number","150")),
    "pdf-crop": (F("auto","自动检测并裁白边（忽略手动边距）","check","0"),F("padding","自动裁剪保留边距（点）","number","8")),
    "pdf-nup": (F("margin","纸张外边距（点）","number","12"),F("gap","格子间距（点）","number","6"),F("paper","输出纸张","choice","original",("original","A4","A4-landscape","A3","A3-landscape"))),
    "pdf-lock": (F("owner-password","权限管理密码，可空","text"),F("allow-print","允许打印","check","1"),F("allow-copy","允许复制文字与图片","check","1"),F("allow-modify","允许修改","check","1")),
    "pdf-pagenum": (F("size","字号（点）","number","11"),F("color","颜色","text","#000000"),F("position","页码位置","choice","bottom-center",("bottom-center","bottom-left","bottom-right","top-center","top-left","top-right")),F("ranges","页码范围，可空","text")),
    "pdf-images": (F("min-width","最小图片宽度（像素）","number","0"),F("min-height","最小图片高度（像素）","number","0"),F("fmt","输出格式","choice","original",("original","png","jpeg","tiff","bmp","webp"))),
    "pdf-to-image": (F("ranges","页码范围，可空","text"),F("fmt","输出格式","choice","png",("png","jpeg","tiff","bmp","webp"))),
    "screenshot": (F("bbox","截取区域：左,上,宽,高；留空为全屏","text"),),
    "screen-record": (F("bbox","录制区域：左,上,宽,高；留空为全屏","text"),
        F("display", "显示器编号（Mac，从 0 开始）", "number", "0"),
        F("audio-mode", "录制声音", "choice", "静音", AUDIO_MODES),
        F("audio-device","麦克风","text"),
        F("system-audio-device", "系统声音源", "text", "", (),
          "Mac 使用原生 ScreenCaptureKit；Windows 需系统提供回环设备；Linux 选择 .monitor 声音源。"),
        F("highlight-pointer", "录制时高亮鼠标（Windows）", "check", "0")),
    "gif-record": (F("bbox","录制区域：左,上,宽,高；留空为全屏","text"),
                   F("display", "显示器编号（Mac，从 0 开始）", "number", "0")),
    "audio-convert": (F("bitrate","音频码率 kbps，0 自动","number","0"),F("sample-rate","采样率 Hz，0 自动","number","0"),F("channels","声道数，0 保持","choice","0",("0","1","2")),F("start","起始秒","number","0"),F("duration","截取秒数，0 至结尾","number","0")),
    "video-convert": (F("width","输出宽度（偶数），0 保持","number","0"),F("fps","帧率，0 保持","number","0"),F("crf","画质 CRF，越小越清晰（0–51）","number","23"),F("start","起始秒","number","0"),F("duration","截取秒数，0 至结尾","number","0")),
    "pdf-deskew": (F("max-angle", "最大倾斜角度（0.2–90°）", "number", "10"),
        F("deskew-method", "估角算法", "choice", "hough", ("hough", "projection", "hough-vertical", "mixed-projection"),
          "横排用 hough 或 projection，竖排用 hough-vertical。mixed-projection 同时检查横纵投影及被明显留白分隔的栏或页。最大校正 44.9°，检测到强信号角度冲突时保留原角度，可逐页指定。"),
        F("midline", "从中线纠偏（Deskew by midline）", "check", "0", (), "从右半幅估计倾斜角，随后旋转完整图像。"),
        F("crop-pages", "旋转后裁剪页面（Crop pages）", "check", "0", (), "按原宽高搜索居中取景尺寸；无解时保留普通旋转。"),
        F("interpolation", "扫描重建旋转插值（fast 为原版快速）", "choice", "bicubic", ("fast", "nearest", "bilinear", "bicubic"),
          "RGB：fast 为原版快速，nearest 为最近邻，bilinear 为双线性，bicubic 为双三次。原生 8 位灰度在四个选项下均使用原版灰度取样。fast 暂不支持透明、调色板或黑白图。"),
        F("rotation-fill", "旋转填充颜色", "text", "#FFFFFF", help="使用 #RRGGBB，例如 #FFFFFF 白色或 #F5F5F5 浅灰色。"),
        F("scan-jpeg", "扫描图片 JPEG 方式", "choice", "standard", ("standard", "original"), "images 模式可选 original 原版兼容编码；透明与黑白图片保留标准方式。"),
        *ORIENTATION_FIELDS,
        F("orientation-rotate", "指定选中页顺时针转向", "choice", "0", ("0", "90", "180", "270"),
          "非 0 时优先于自动朝向；用于文字过少、竖排或图文混排的扫描页。"),
        F("page-rotations", "逐页顺时针转向（可空）", "text", "", (),
          "例如 1:90,3-5:0,7:270。指定页优先，0 表示保留朝向，其余页沿用上面的设置。"),
        F("page-skew", "逐页纠偏角度（可空）", "text", "", (),
          "转向后再纠偏，正数逆时针。例如 1:4.9,2:-5.1,3-4:0。0 跳过估角，未列出的页自动估角。"),
        F("mode", "输出方式", "choice", "preserve", ("preserve", "images", "raster"), "preserve：整页旋转并保留文字、矢量和链接；images：分别旋转扫描图片，保持原页尺寸、图片位置及其他对象；raster：重建扫描页。"),
        F("trim", "裁去页面白边", "check", "0"), F("margin", "裁白边后保留像素", "number", "12"),
        F("scan-color", "纠偏后色彩", "choice", "original", ("original", "mono", "gray"), "images 模式仅改变图片色彩；其他模式的黑白或灰度会重建处理页。"),
        F("drop-blank", "跳过空白扫描页", "check", "0"),
        F("min-edge", "忽略短边小于此像素的页面", "number", "0"), F("quality", "重建扫描页 JPEG 质量", "number", "92"),
        F("replace-original", "处理成功后覆盖原文件并备份", "check", "0"),
        F("backup-dir", "备份目录，可空", "dir", "", (), "留空时备份到原文件旁的 OfficerTools备份 文件夹。预览不会覆盖原件。")),
    "pdf-bw": (F("bw-mode", "转换方式", "choice", "auto", ("auto", "threshold", "dither", "gray"), "auto：自动二值化；threshold：指定阈值；dither：抖动黑白；gray：灰度。"),
        F("threshold", "黑白阈值（0–255）", "number", "160")),
    "pdf-to-html": (F("html-mode", "输出方式", "choice", "text", ("text", "visual"), "text：文字与图片排版；visual：保留矢量外观，并叠加可选文字。"),),
    "pdf-to-word": (F("word-format", "输出格式", "choice", "docx", ("docx", "doc"),
                      "docx 可直接导出。旧版 doc 需要本地文档转换组件，复杂图形和排版可能变化。"),
        F("word-mode", "排版方式", "choice", "flow", ("flow", "positioned"),
                      "flow：段落、多栏与表格，可连续编辑；positioned：按原位置放置文本框和浮动图片。"),
        F("extended-edit", "增强编辑（透明图形、蒙版与竖排文字）", "check", "0", (),
          "仅 positioned 生效。按可见区域拆分部分透明图形，尝试保留竖排文字的位置和阅读顺序。无法确认时保留原貌。"),
        F("table-strategy", "表格识别方式", "choice", "auto", ("auto", "lines", "text"),
          "auto：表格线及对齐数据表；lines：仅表格线；text：文字推断，结果需校对。"),
        F("embed-fonts", "嵌入源 PDF 字体（允许编辑时）", "check", "1"),
        F("component", "文档转换程序（仅 DOC，可留空自动检测）", "file")),
    "pdf-watermark": (F("image", "图片水印，留空用文字", "file"), F("width", "图片水印宽度（点）", "number", "180"),
        F("watermark-type", "水印类型", "choice", "auto", ("auto", "text", "image", "pdf", "shape"), "auto：有图片时用图片，否则使用文字。"),
        F("pdf", "PDF 水印文件", "file"), F("pdf-page", "PDF 水印页码", "number", "1"),
        F("pdf-password", "PDF 水印打开密码，可空", "text"),
        F("shape", "形状", "choice", "rectangle", ("rectangle", "ellipse", "triangle")),
        F("height", "形状水印高度（点）", "number", "100"),
        F("angle", "旋转角度", "number", "0"), F("color", "文字颜色", "text", "#505050"),
        F("position", "位置", "choice", "center", ("center","top-left","top-right","bottom-left","bottom-right")),
        F("tile", "平铺水印", "check", "0"), F("parity", "页面奇偶", "choice", "all", ("all","odd","even"))),
    "img-compress": (F("fmt", "输出格式", "choice", "auto", ("auto","jpeg","png","webp")),),
    "pdf417": (F("columns", "数据列数（1–30）", "number", "6"), F("security", "纠错级别（0–8）", "number", "2")),
    "barcode": (F("barcode-format", "条码类型", "choice", "code128", ("code128","code39","ean13","ean8","upca","isbn13","itf")),),
    "slideshow": (F("interval", "默认每张时长 / 停留（秒）", "number", "4",
                   help="按时长时包含转场；原版步进时从转场结束后计算停留。"), F("music", "背景音乐队列，可空", "files"),
        F("loop", "循环播放图片（HTML / EXE / SCR）", "check", "1"),
        F("music-loop", "循环播放音乐队列", "check", "1"),
        F("transition", "默认转场效果", "choice", "fade", SLIDESHOW_EFFECTS,
          "直接切换、淡化、四向与四角擦除、单图与四分区滑入、推出及中央几何展开/收缩。下方“逐张时长与转场”可预览并覆盖每张设置；四种格式共用。"),
        F("transition-duration", "转场时长（秒，小于每张时长）", "number", "0.7"),
        F("transition-timing", "转场计时", "choice", "duration", ("duration", "step"),
          "按时长：使用上方转场时长；原版步进：使用下方步长和间隔，转场结束后再停留。"),
        F("transition-step", "百分比步长（1～25，步进模式）", "number", "3"),
        F("transition-delay", "步进间隔（5～5000 毫秒）", "number", "30"),
        F("transition-exact", "精确计时（按实际回调间隔调整步长）", "check", "1"),
        F("format", "导出格式", "choice", "html", ("html", "mp4", "exe", "scr"), "EXE/SCR 是嵌入图片和音乐的 Windows x64 程序。"),
        F("width", "视频宽度（偶数像素）", "number", "1920"),
        F("height", "视频高度（偶数像素）", "number", "1080"),
        F("fps", "视频帧率", "number", "25")),
    "rename": (F("preview", "只预览，不修改文件", "check", "1"),),
    "filetime": (F("offset", "在原时间上偏移秒数，0 表示设置时间", "number", "0"),
        F("access", "修改访问时间", "check", "1"), F("modified", "修改最后修改时间", "check", "1"), F("created", "修改创建时间（Windows）", "check", "0")),
    "unzip-batch": (F("password", "解压密码，可空", "text"),),
}
_summaries = {
    "ocr-image": "离线识别图片或多页 TIFF。优先使用已安装的语言包，缺少时自动改用 Qwen 多语言识别。",
    "ocr-pdf": "离线识别扫描 PDF，支持密码和页码范围。缺少语言包时可用 Qwen 备用识别。",
    "ocr-screen": "框选屏幕区域后离线识别。支持 Tesseract 和 Qwen 多语言备用引擎。",
    "dicom-preview": "批量导出 8 位 PNG/JPEG，另可按原始数值导出 16 位 PNG。支持整数/浮点灰度、高位深 RGB、普通/分段及 MONOCHROME2 补充调色板、多帧预设和覆盖层。增强超声可按空间、时间组合增强调色板数据帧，并用 ICC 转为 sRGB。压缩支持 RLE/JPEG/JPEG-LS/JPEG 2000，部分编码依赖内置 FFmpeg。original-gray 提供原版灰度与 JPEG 编码，original-color 可按原版彩色规则导出 PNG。",
    "screen-record": "支持暂停续录、麦克风和系统声音混音。Windows 可框选跨屏区域，也可选择主屏幕或全部屏幕。Mac 需按屏分别录制，录屏需 macOS 13，区域预览需 14，麦克风需 15。",
    "screenshot": "截取全屏或自选区域，按真实像素保存。",
    "pdf-deskew": "批量校正 PDF / TIFF 扫描页。支持密码、页码范围和裁白边，另存输出，保留原件。",
    "pdf-bw": "批量将 PDF / TIFF 转为真正的黑白二值图、抖动黑白或灰度，保留未选中的页面。",
    "pdf-watermark": "添加文字、图片、PDF 或形状水印，支持多图层方案、角度、位置、透明度、平铺与奇偶页。",
    "slideshow": "导出 HTML、MP4、Windows EXE 或 SCR 屏保，支持图片排序、每张时长及背景音乐。",
    "pdf-to-word": "导出可编辑文字、图片及检测到的表格、多栏和重复页眉页脚。按位置模式保留支持的矢量图形。扫描页需先 OCR。",
    "pdf-to-html": "导出带有文字位置、字体与内嵌图片的 HTML 页面。",
    "pdf-reader": "查看 PDF 实际页面，支持翻页、缩放、跳页和文字查找。",
    "pdf-optimize": "选择图片分辨率和压缩级别，或仅压缩 PDF 内容流。",
    "img-compress": "批量压缩 JPEG / PNG / WEBP，可保留透明通道并限制长边。",
    "rename": "预览批量重命名，支持 {n} {name} {ext} {date} {size} {folder} {mtime}。",
    "filetime": "分别设置创建、访问、修改时间，或按秒偏移原时间。",
    "calc": "四则运算、乘方、百分数及 sin、cos、sqrt、log 等科学函数（角度采用弧度）。",
}
_updated = []
for _tool in TOOLS:
    _fields = list(_tool.fields) + list(_extra.get(_tool.id, ()))
    if _tool.id.startswith("ocr-"):
        _fields=[f._replace(label="识别语言",help="默认 chi_sim+eng；也可填日语、jpn、俄语、rus 等。填 auto 自动判断语言，将直接使用 Qwen。") if f.key=="lang" else f for f in _fields]
        backends=platform_profile().qwen_choices
        backend_help=platform_profile().qwen_help
        _fields += [F("engine","识别引擎","choice","auto",("auto","tesseract","qwen"),"auto：已安装的语言用 Tesseract，缺少语言包时用 Qwen；也可手动指定。"),
                    F("reading-order", "阅读顺序", "choice", "auto", ("auto", "vertical-rtl", "vertical-ltr"),
                      "auto 沿用普通识别。中文竖排每列自上而下，vertical-rtl 从右向左，vertical-ltr 从左向右。请选择自动或 Tesseract，简体用 chi_sim，繁体用 chi_tra。竖排使用独立分栏，适用于白底、直立、分列清晰的印刷字。"),
                    F("backend","Qwen 运行方式","choice","auto",backends,backend_help),
                    F("qwen-transcription", "Qwen 识别方式", "choice", "page", ("page", "lines", "columns"),
                      "page 整页识别。lines 按水平单栏逐行复读。columns 适合从左向右的英文多栏，语言选 eng，自动引擎会调用 Qwen。后两项另存整页参考和裁图报告。"),
                    F("english-review", "英文增强复核（耗时较长）", "check", "0", (),
                      "语言须包含 eng。Tesseract 识别时用 Qwen 复读低分英文行，另存校对稿，原文和文字层不变。Qwen 同文逐字定位时增加连笔旁的字框复核，须选带位置的输出。"),
                    F("qwen-layer","Qwen 文字定位","choice","aligned",("aligned","approximate","tesseract"),
                      "aligned：将 Qwen 原文对应到实测词框，另列未匹配文字；approximate：近似文字层；tesseract：独立识别另一份定位文字。"),
                    F("qwen-granularity", "Qwen 同文定位粒度", "choice", "character", ("character", "word"),
                      "character：使用实际测得的字符框，缺框文字留在报告；word：按实测词框放置整词。"),
                    F("qwen-extra-review", "对未定位的英文印刷字再复核一次", "check", "0", (),
                      "仅用于 Qwen 同文逐字定位。用两套模型复读词和单字，耗时较长。"),
                    F("layout-lang","Tesseract 定位语言，可空","text","",(),
                      "用于 Qwen 定位或逐行裁图；留空沿用识别语言，须已安装对应模型。识别语言为 auto 时需填写，如 chi_sim+eng。"),
                    F("psm","Tesseract 页面分割方式","choice","3",("3","4","6","7","11"),"3：自动版面；4：单栏；6：整块文字；7：单行；11：零散文字。"),
                    F("output","输出格式","choice","both" if _tool.id=="ocr-pdf" else "text",("text","both","searchable","hocr","tsv"),"text：文字；both/searchable：另生成可搜索 PDF；hocr/tsv：文字位置与识别信息。"),
                    ORIENTATION_FIELDS[0]._replace(help="先校正页面朝向再识别。输出和定位坐标使用校正后的图像，原文件保留；角度与置信度原因另存 orientation.json。"),
                    ORIENTATION_FIELDS[1]]
        if _tool.id=="ocr-pdf": _fields=[f._replace(kind="files") if f.key=="file" else f for f in _fields]
    if _tool.id in ("dicom-preview","png-to-ico"):
        _fields=[f._replace(kind="files") if f.key=="file" else f for f in _fields]
    if _tool.id == "screen-record":
        _fields=[f._replace(label="录制秒数，0 表示手动停止") if f.key=="seconds" else f for f in _fields]
    if _tool.id.startswith("pdf-") and _tool.id != "pdf-reader":
        _fields = [f._replace(kind="files", label="输入文件（可多选，按列表顺序）") if f.key == "file" else f for f in _fields]
        if not any(f.key == "password" for f in _fields):
            _fields.append(F("password", "PDF 打开密码，可空", "text"))
        if _tool.id in ("pdf-deskew","pdf-bw","pdf-watermark","pdf-to-word","pdf-to-html","pdf-to-excel","pdf-to-ppt","pdf-to-swf"):
            _fields.append(F("ranges", "页码范围，留空处理全部", "text", "", (), "例如 1-3,5；PDF/TIFF 均从第 1 页计数。"))
    _updated.append(_tool._replace(fields=tuple(_fields), summary=_summaries.get(_tool.id,_tool.summary)))
TOOLS = _updated + [
    Tool("pdf-page-master", "PDF 页面编排", "PDF", "按指定顺序重排、复制页面，并插入空白页。", (
        F("file","PDF 文件","files"), F("order","页面顺序","text","",(),"例如 3,1-2,blank,4；blank 或 0 表示空白页，留空保持原顺序。"), F("password","打开密码，可空","text")), "PDF页面编排"),
    Tool("pdf-page-cut", "PDF 单页切分", "PDF", "按行列把一张大页面切成多张小页面，保留文字和矢量。", (
        F("file","PDF 文件","files"), F("rows","行数","number","2"), F("cols","列数","number","1"), F("ranges","页码范围，可空","text"), F("password","打开密码，可空","text")), "PDF单页切分"),
    Tool("pdf-links", "PDF 添加链接", "PDF", "在指定页面区域添加可点击的网页链接。", (
        F("file","PDF 文件","files"), F("url","链接地址","text","https://"), F("rect","区域：左,上,右,下（点）","text","36,36,250,90"), F("ranges","页码范围，可空","text"), F("password","打开密码，可空","text"),
        F("link-kind", "链接目标类型", "choice", "url", ("url", "page")),
        F("target-page", "PDF 内跳转目标页码", "number", "1"),
        F("border-width", "链接边框宽度（点），0 隐藏", "number", "0"),
        F("border-color", "链接边框颜色", "text", "#0000ff"),
        F("border-style", "链接边框样式", "choice", "solid", ("solid", "dashed", "underline", "inset", "beveled"))), "PDF添加链接"),
    Tool("pdf-remove-watermark", "PDF 图片水印移除", "PDF", "按样板移除独立图片。水印已合入扫描底图时可选 scan-repair 手动近似修补，无法还原被遮挡文字。", (
        F("file", "PDF 文件", "files"), F("sample", "图片水印样板（像素匹配）", "file"),
        F("match", "处理方式", "choice", "exact", ("exact", "similar", "stream-md5", "pdf-exact", "pdf-similar", "scan-repair"),
          "外部图片用 exact 或 similar。看图勾选时，stream-md5 比较原始流，pdf-exact 比较像素，pdf-similar 可匹配重压缩或缩放的图片。请先预览确认。"),
        F("sample-pdf", "样本 PDF（留空时看图勾选使用队列首份 PDF）", "file"),
        F("sample-password", "样本 PDF 打开密码，可空", "text"),
        F("sample-page", "样本 PDF 默认页码", "number", "1"),
        F("sample-index", "水印样本序号（可多选）", "text", "1", (),
          "可直接看图勾选。手动输入 1,3 表示默认页的第 1、3 张，2:4 表示第 2 页第 4 张。"),
        F("match-mask", "使用 PDF 样本时也核对独立软蒙版（透明度）", "check", "0"),
        F("similarity", "相似匹配最低分数（80～100）", "number", "97"),
        F("ranges", "页码范围，留空全部", "text"), F("password", "打开密码，可空", "text"),
        F("repair-color", "扫描修补范围", "choice", "all", ("all", "red", "blue"),
          "all 修补整个选区。red 或 blue 仅修补选区内明显偏红或偏蓝的像素，灰黑色文字保持原样。请先检查对照图与黑白蒙版，同色正文也可能被选中。"),
        F("repair-rect", "扫描修补矩形（左,上,宽,高）", "text", "", (),
          "仅 scan-repair 使用。四个数字为所有选定页共用的原始像素矩形。逐页框选按显示方向填写，如 1:30,20,12,8;3:120,50,18,10，未指定的页保持原样。队列共用设置，请先预览。"),
        F("repair-mask", "扫描修补蒙版（纯黑白，白色区域修补）", "file"),
        F("preview", "仅预览匹配报告或修补前后对照", "check", "1")), "PDF图片水印移除"),
    Tool("folder-automation", "目录自动化", "文件", "集中管理压缩、解压和转换工具的目录规则与持久队列，支持直接开始、暂停、恢复和失败重试。", (), "目录自动化"),
]

BY_ID: Dict[str, Tool] = {t.id: t for t in TOOLS}
BY_EXE: Dict[str, Tool] = {t.exe: t for t in TOOLS}
CATEGORIES: List[str] = []
for _t in TOOLS:
    if _t.category not in CATEGORIES:
        CATEGORIES.append(_t.category)
