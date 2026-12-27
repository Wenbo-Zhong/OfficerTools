"""Offline Tesseract OCR with explicit model discovery and isolated work files."""
import re
import csv
import io
import tempfile
import contextlib
import json
from pathlib import Path
from PIL import Image
from pypdf import PdfReader, PdfWriter

from .common import Job, Result, find_tool, run_cmd, safe_stem
from .image_frames import displayed_frame
from .pdf.document import open_pdf, page_image
from .pdf import parse_ranges, _write


class MissingLanguage(RuntimeError):
    pass


LANGUAGES={"中文":"chi_sim","简体中文":"chi_sim","zh":"chi_sim","zh-cn":"chi_sim","繁体中文":"chi_tra","zh-tw":"chi_tra",
    "英文":"eng","英语":"eng","en":"eng","日语":"jpn","ja":"jpn","韩语":"kor","ko":"kor","法语":"fra","fr":"fra",
    "德语":"deu","de":"deu","俄语":"rus","ru":"rus","西班牙语":"spa","es":"spa","阿拉伯语":"ara","ar":"ara",
    "泰语":"tha","th":"tha","越南语":"vie","vi":"vie","印地语":"hin","hi":"hin","自动识别":"auto"}


def language(job):
    return "+".join(LANGUAGES.get(item.strip().lower(),item.strip().lower()) for item in job.opt("lang","chi_sim+eng").split("+"))


def select_engine(job):
    requested=job.opt("engine","auto")
    requested={"自动选择":"auto","Qwen3.5-2B":"qwen","Tesseract":"tesseract"}.get(requested,requested)
    if requested not in ("auto","tesseract","qwen"): raise RuntimeError("请选择有效的 OCR 引擎。")
    if job.opt("reading-order", "auto") != "auto":
        from .ocr_vertical import detectors
        if requested == "qwen":
            raise ValueError("中文竖排请使用自动或 Tesseract 引擎，或将阅读顺序改为 auto。")
        detectors(job)
        return "tesseract"
    if requested == "auto" and job.opt("qwen-transcription") == "columns":
        requested = "qwen"
    if requested!="qwen":
        try:
            engine(job)
            return "tesseract"
        except MissingLanguage:
            if requested=="tesseract": raise
    from .vlm import model_files
    model_files()
    job.checkpoint(0,"使用 Qwen3.5-2B 多语言识别（"+language(job)+"）")
    return "qwen"


def engine(job):
    executable=find_tool(["tesseract"])
    if not executable: raise MissingLanguage("未找到 Tesseract OCR 引擎。")
    lang=language(job)
    if lang=="auto": raise MissingLanguage("自动判断语言需要使用 Qwen 引擎。")
    if not re.fullmatch(r"[A-Za-z0-9_-]+(?:\+[A-Za-z0-9_-]+)*",lang):
        raise RuntimeError("语言格式应为 chi_sim+eng、chi_sim 或 eng。")
    data=Path(executable).parent.parent/"tessdata"
    if not data.is_dir(): data=Path(executable).parent/"tessdata"
    args=[]
    if data.is_dir():
        missing=[item for item in lang.split("+") if not (data/(item+".traineddata")).is_file()]
        if missing: raise MissingLanguage("缺少 OCR 语言模型："+", ".join(missing)+"。可选择自动引擎，使用 Qwen 备用识别。")
        args=["--tessdata-dir",str(data)]
    else:
        installed=run_cmd([executable,"--list-langs"]).splitlines()
        if any(item not in [line.strip() for line in installed] for item in lang.split("+")):
            raise MissingLanguage("本机 Tesseract 未安装所选语言模型。")
    psm=job.opt("psm","3")
    if psm not in ("3","4","6","7","11","12","13"):
        raise RuntimeError("不支持的页面分割方式。")
    return executable,args+["-l",lang,"--oem","1","--psm",psm]


def qwen_pdf(path,dest,dpi,text):
    """Search/copy layer; VLM transcription does not expose glyph coordinates."""
    import fitz
    from html import escape
    with Image.open(path) as image:
        w,h=image.size
    document=fitz.open()
    try:
        page=document.new_page(width=w*72/dpi,height=h*72/dpi)
        page.insert_image(page.rect,filename=str(path))
        if text.strip():
            rectangle=fitz.Rect(4,4,max(5,page.rect.width-4),max(5,page.rect.height-4))
            html='<div style="font-family:sans-serif;font-size:10pt">'+escape(text).replace("\n","<br>")+"</div>"
            page.insert_htmlbox(rectangle,html,opacity=0)
        document.save(str(dest),garbage=4,deflate=True)
    finally: document.close()


def measured_layout(path, base, detector, dpi):
    """Retry an empty layout without Tesseract's row-noise heuristic."""
    executable, options = detector
    formats = ["--dpi", str(dpi), "-c", "hocr_char_boxes=1", "tsv", "hocr"]
    run_cmd([executable, str(path), str(base)]+options+formats)
    tsv = base.with_suffix(".tsv").read_text("utf-8")
    hocr = base.with_suffix(".hocr").read_text("utf-8")
    rows = csv.DictReader(io.StringIO(tsv), delimiter="\t")
    if any(row.get("level") == "5" and row.get("text", "").strip() for row in rows):
        return tsv, hocr, None
    recovered = base.with_name(base.name+"-recovered")
    run_cmd([executable, str(path), str(recovered)]+options+
            ["-c", "textord_noise_rejrows=0"]+formats)
    retry = recovered.with_suffix(".tsv").read_text("utf-8")
    rows = csv.DictReader(io.StringIO(retry), delimiter="\t")
    confident = any(row.get("level") == "5" and row.get("text", "").strip()
                    and float(row.get("conf", -1)) >= 50 for row in rows)
    if not confident:
        return tsv, hocr, None
    return (retry, recovered.with_suffix(".hocr").read_text("utf-8"),
            {"reason": "standard-layout-empty", "textord_noise_rejrows": 0})


def recognize(job, inputs, workspace, pdf_mode=False, selected=None):
    # Leptonica rewrites literal /tmp paths to TMPDIR on macOS. Canonicalize
    # both input and output paths so real files in /private/tmp remain usable.
    workspace = Path(workspace).resolve()
    inputs = [(Path(path).resolve(), label) for path, label in inputs]
    selected=selected or select_engine(job)
    vertical = job.opt("reading-order", "auto") != "auto"
    if vertical:
        from .ocr_vertical import detectors, recognize_columns
        if selected != "tesseract":
            raise ValueError("中文竖排请使用自动或 Tesseract 引擎。")
        column_models = detectors(job)
    executable,options=engine(job) if selected=="tesseract" and not vertical else (None,None)
    output=job.opt("output","both" if pdf_mode else "text")
    if output not in ("text","searchable","both","hocr","tsv"):
        raise RuntimeError("不支持的 OCR 输出格式。")
    layer = job.opt("qwen-layer", "aligned")
    if layer not in ("approximate", "tesseract", "aligned"):
        raise RuntimeError("请选择有效的 Qwen 文字定位方式。")
    positional = output in ("searchable", "both", "hocr", "tsv")
    hybrid = selected=="qwen" and positional and layer=="tesseract"
    aligned = selected=="qwen" and positional and layer=="aligned"
    transcription = job.opt("qwen-transcription", "page")
    if transcription not in ("page", "lines", "columns"):
        raise RuntimeError("请选择整页、逐行或英文分栏的 Qwen 识别方式。")
    line_mode = selected=="qwen" and transcription=="lines"
    columns = selected=="qwen" and transcription=="columns"
    if columns and language(job) != "eng":
        raise ValueError("英文分栏请将识别语言设为 eng。")
    english = job.flag("english-review")
    if english and (vertical or selected == "tesseract" and "eng" not in language(job).split("+")):
        raise ValueError("英文增强复核需要含 eng 的识别语言和普通阅读顺序。")
    if english and selected == "qwen" and (not aligned or job.opt("qwen-granularity","character") != "character"):
        raise ValueError("Qwen 英文增强复核请选同文逐字定位和带位置的输出格式。")
    if hybrid or aligned or line_mode or columns:
        options_job = Job(job.tool, dict(job.opts, lang=job.opt("layout-lang") or language(job)), job.outdir,
                          progress=job.progress, cancel=job.cancel)
        try:
            executable, options = engine(options_job)
        except MissingLanguage as exc:
            raise MissingLanguage("词框定位模式、分栏或逐行识别需要对应语言的 Tesseract 模型；请填写定位语言并安装模型，或使用整页识别与近似文字层。\n" + str(exc)) from exc
        if (columns or english) and "eng" not in language(options_job).split("+"):
            raise ValueError("英文分栏及英文增强复核需要包含 eng 的定位语言。")
    if selected=="qwen" and output in ("hocr","tsv") and not (hybrid or aligned):
        raise RuntimeError("Qwen 不提供可靠的逐字坐标，暂不导出 hOCR/TSV；请选择 text 或 both。")
    configs=["txt"]
    if output in ("searchable","both"): configs.append("pdf")
    if output in ("hocr","tsv"): configs.append(output)
    granularity = job.opt("qwen-granularity", "character")
    if granularity not in ("character", "word"):
        raise RuntimeError("请选择字符或词的定位粒度。")
    parts=[];outputs=[];writer=PdfWriter();alignment_totals=[0, 0];character_count=0
    orientations = []
    column_totals = [0, 0]
    paragraph_breaks, shared_gaps = 0, []
    reviews = []
    reviewer = None
    drafts, checked, changes, skipped, fallbacks = [], 0, 0, 0, []
    with contextlib.ExitStack() as stack:
        if selected=="qwen":
            from .vlm import Recognizer
            recognizer=stack.enter_context(Recognizer(job))
        elif english:
            from .ocr_english_review import EnglishReview
            reviewer = EnglishReview(job, stack, (executable, options))
            if "tsv" not in configs:
                configs.append("tsv")
        for n,(path,label) in enumerate(inputs):
            job.checkpoint(n*100/len(inputs),"识别 {} / {}：{}".format(n+1,len(inputs),label))
            base=workspace/("result-{:04d}".format(n+1))
            if job.flag("auto-orient"):
                from .ocr_orientation import prepare
                path, orientation = prepare(job, path, workspace/("oriented-{:04d}.png".format(n+1)), label)
                orientations.append(orientation)
                dest = job.outdir/("{:03d}_{}".format(n+1, safe_stem(Path(label)))+".orientation.json")
                dest.write_text(json.dumps(orientation, ensure_ascii=False, indent=2), encoding="utf-8")
                outputs.append(dest)
            if vertical:
                report = recognize_columns(job, path, base, output, column_models)
                text = report["transcript"]
                column_totals[0] += len(report["characters"])
                column_totals[1] += report["total_characters"]
                paragraph_breaks += sum(c.get("segment", 1) > 1 for c in report["columns"])
                if report.get("segmentation") == "shared-gap-kept-original-columns":
                    shared_gaps.append(str(n+1))
                dest = job.outdir/("{:03d}_{}".format(n+1, safe_stem(Path(label)))+".vertical.json")
                dest.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                outputs.append(dest)
            elif selected=="tesseract":
                args=[executable,str(path),str(base)]+options+["--dpi",str(int(job.number("dpi",300)))]+configs
                run_cmd(args)
                text=base.with_suffix(".txt").read_text("utf-8")
                if reviewer:
                    draft, review = reviewer.page(path, base, text, base.with_suffix(".tsv").read_text("utf-8"))
                    drafts.append("===== {} =====\n{}".format(label, draft))
                    dest = job.outdir/("{:03d}_{}".format(n+1, safe_stem(Path(label)))+".review.json")
                    dest.write_text(json.dumps(review, ensure_ascii=False, indent=2), encoding="utf-8")
                    outputs.append(dest)
                    checked += len(review["lines"])
                    changes += len(review["changes"])
                    skipped += len(review["skipped"])
                    if review.get("reason") not in (None, "no-safe-line"):
                        fallbacks.append(f"第 {n+1} 个结果未完成全部复核，详见 review.json。")
            else:
                text=recognizer.transcribe(path,language(job))
                layout = None
                recognition = None
                if line_mode or columns:
                    if columns:
                        from .ocr_columns import transcribe_columns as transcribe
                    else:
                        from .ocr_lines import transcribe_rows as transcribe
                    layout = measured_layout(path, base, (executable, options), int(job.number("dpi", 300)))
                    text, recognition = transcribe(job, recognizer, path, base, layout[0], text)
                    if columns and not recognition["regions"]:
                        fallbacks.append(f"第 {n+1} 个结果保留整页识别。"+recognition["reason"]+"。")
                    if layout[2]:
                        recognition["layout_recovery"] = layout[2]
                    dest = job.outdir/("{:03d}_{}".format(n+1, safe_stem(Path(label)))+".recognition.json")
                    dest.write_text(json.dumps(recognition, ensure_ascii=False, indent=2), encoding="utf-8")
                    outputs.append(dest)
                    dest = dest.with_name(dest.name.removesuffix(".recognition.json")+".page.txt")
                    dest.write_text(recognition["page_transcript"], encoding="utf-8")
                    outputs.append(dest)
                if hybrid:
                    run_cmd([executable,str(path),str(base)]+options+["--dpi",str(int(job.number("dpi",300)))]+configs)
                elif aligned:
                    from .ocr_alignment import write_outputs
                    dpi = int(job.number("dpi", 300))
                    tsv, hocr, recovery = layout or measured_layout(path, base, (executable, options), dpi)
                    extra = english or job.flag("qwen-extra-review")
                    regions = recognition.get("regions", recognition.get("lines")) if recognition else None
                    report = write_outputs(path, base, text, tsv, dpi, output, hocr=hocr,
                                           granularity=granularity, detector=(executable, options),
                                           layout_recovery=recovery, extra_review=extra, context_review=extra,
                                           edge_review=english, transcription_regions=regions)
                    alignment_totals[0] += report["matched_characters"]
                    alignment_totals[1] += report["total_characters"]
                    character_count += len(report["characters"])
                    if report.get("extra_review"):
                        reviews.append(report["extra_review"])
                    dest = job.outdir/("{:03d}_{}".format(n+1, safe_stem(Path(label)))+".alignment.json")
                    dest.write_bytes(base.with_suffix(".alignment.json").read_bytes())
                    outputs.append(dest)
                elif output in ("searchable","both"):
                    qwen_pdf(path,base.with_suffix(".pdf"),int(job.number("dpi",300)),text)
            parts.append("===== {} =====\n{}".format(label,text))
            if output in ("searchable","both"):
                reader=PdfReader(str(base.with_suffix(".pdf")))
                writer.append(reader)
            if output in ("hocr","tsv"):
                dest=job.outdir/("{:03d}_{}".format(n+1,safe_stem(Path(label)))+"."+output)
                dest.write_bytes(base.with_suffix("."+output).read_bytes())
                outputs.append(dest)
    text="\n\n".join(parts)
    dest=job.outdir/"ocr.txt";dest.write_text(text,encoding="utf-8");outputs.insert(0,dest)
    if reviewer:
        dest = job.outdir/"ocr-reviewed.txt"
        dest.write_text("\n\n".join(drafts), encoding="utf-8")
        outputs.insert(1, dest)
    if output in ("searchable","both"):
        dest=job.outdir/((safe_stem(job.file()) if pdf_mode else "ocr")+"_searchable.pdf")
        _write(writer,dest);outputs.append(dest)
    job.checkpoint(100,"识别完成")
    message="已使用 {} 离线识别 {} 页/张。".format("Qwen3.5-2B" if selected=="qwen" else "Tesseract",len(inputs))
    if selected == "qwen":
        runtime = getattr(recognizer, "runtime_summary", "")
        if isinstance(runtime, str) and runtime:
            message += runtime
    if orientations:
        message += "已先检查页面朝向，输出和定位坐标使用校正后的图像；原文件保留。"
        message += "\n"+"\n".join("{}：{}".format(record["source"], record["message"]) for record in orientations)
    if vertical:
        direction = "从右向左" if job.opt("reading-order") == "vertical-rtl" else "从左向右"
        message += f"中文竖排{direction}，已复核 {column_totals[0]} / {column_totals[1]} 个字框。"
        if paragraph_breaks:
            message += f"已按同列上下段的空白分隔换行 {paragraph_breaks} 处。"
        if shared_gaps:
            message += "第 " + "、".join(shared_gaps) + " 个识别结果出现跨列留白，已保留原列顺序，请核对分段。"
        message += "未确认的文字只保留在正文和竖排报告中，请核对漏列、异读和标点。"
    if output in ("searchable","both"):
        if vertical and not column_totals[0]:
            message += "本次没有确认的竖排字框，PDF 仅保留原图。"
        else:
            message+="已生成带文字层的 PDF（识别结果可能有误，请校对）。"
        if selected=="qwen" and not (hybrid or aligned): message+="Qwen 文字层位置为估计，仅用于检索与复制，不提供精确字框。"
    if hybrid:
        message+="文本由 Qwen 识别；PDF/hOCR/TSV 的文字及坐标由 Tesseract 独立识别，两份结果可能不同，请分别校对。"
    if line_mode:
        message+="逐行识别使用实测行裁图及检测器阅读顺序；整页参考正文另存 .page.txt，裁图范围与两份正文差异另存 .recognition.json，请核对遗漏和顺序。"
    if columns:
        message += "英文分栏按从左到右的栏序复读，整页参考另存 .page.txt。请核对分栏报告 .recognition.json。"
    if reviewer:
        message += f"Qwen 复读 {checked} 行，跳过 {skipped} 行。校对稿 ocr-reviewed.txt 有 {changes} 处建议改动，请对照原图。原始识别和文字层不变。"
        if reviewer.recognizer:
            message += reviewer.recognizer.runtime_summary
        if reviewer.disabled:
            message += "Qwen 不可用或复读失败，未复核的行保留原文。"
    message += "".join(fallbacks)
    if aligned:
        message+="实测词框覆盖 {} / {} 个非空白字符。".format(*alignment_totals)
        message+=f"独立确认的字符框共 {character_count} 个，包含未能整词定位的单字。"
        message+="PDF/hOCR 按{}定位，TSV 保留词行，逐字坐标在 alignment.json。".format(
            "字符" if granularity == "character" else "词")
        message+="未匹配文字保留在 ocr.txt 和 alignment.json，不写入猜测坐标。"
    if reviews:
        added = sum(item["added_characters"] for item in reviews)
        message += f"英文二次复核共补回 {added} 个字框。"
        if any(item.get("limited") for item in reviews):
            message += "部分页面已达到复核上限。"
        for reason in dict.fromkeys(item.get("reason") for item in reviews):
            if reason:
                message += str(reason) + "。"
    return Result(message+"\n\n"+text[:8000],outputs)


def image(job):
    selected=select_engine(job)
    with tempfile.TemporaryDirectory(prefix="ocr-",dir=str(job.outdir)) as temp:
        workspace=Path(temp);inputs=[]
        for source in job.files():
            with Image.open(source) as original:
                for n in range(getattr(original,"n_frames",1)):
                    job.checkpoint()
                    prepared=displayed_frame(original,n).convert("RGBA")
                    white=Image.new("RGBA",prepared.size,"white")
                    white.alpha_composite(prepared)
                    path=workspace/("input-{:04d}.png".format(len(inputs)+1))
                    white.convert("RGB").save(path,dpi=(300,300))
                    inputs.append((path,source.name+(" / 第 {} 页".format(n+1) if getattr(original,"n_frames",1)>1 else "")))
        if not inputs: raise RuntimeError("请选择要识别的图片。")
        return recognize(job,inputs,workspace,selected=selected)


def pdf(job):
    selected=select_engine(job)
    dpi=int(job.number("dpi",300))
    if not 72<=dpi<=600: raise RuntimeError("OCR 分辨率应为 72–600 DPI。")
    with tempfile.TemporaryDirectory(prefix="ocr-",dir=str(job.outdir)) as temp:
        workspace=Path(temp);inputs=[]
        with open_pdf(job) as doc:
            indexes=parse_ranges(job.opt("ranges"),len(doc))
            for k,n in enumerate(indexes):
                job.checkpoint(k*30/len(indexes),"准备第 {} 页".format(n+1))
                path=workspace/("page-{:04d}.png".format(n+1))
                page_image(doc[n],dpi).save(path,dpi=(dpi,dpi))
                inputs.append((path,"第 {} 页".format(n+1)))
        if not inputs: raise RuntimeError("PDF 没有可识别页面。")
        return recognize(job,inputs,workspace,pdf_mode=True,selected=selected)


def screen(job):
    from .capture import screenshot
    select_engine(job)
    shot=screenshot(job)
    job.checkpoint(0,"屏幕截图已完成")
    child=Job(job.tool,dict(job.opts,files=str(shot.files[0])),job.outdir,progress=job.progress,cancel=job.cancel)
    return image(child)
