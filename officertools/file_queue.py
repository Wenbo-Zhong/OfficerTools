"""Read plain-text file queues without interpreting shell syntax."""
from pathlib import Path


def read_file_list(source):
    source = Path(source)
    data = source.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        encodings = ("utf-16",)
    else:
        encodings = ("utf-8-sig", "gb18030")
    text = None
    for encoding in encodings:
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None or "\0" in text:
        raise ValueError("无法读取文件清单，请保存为 UTF-8、带 BOM 的 UTF-16 或 GB18030 文本。")
    paths, errors = [], []
    for number, line in enumerate(text.splitlines(), 1):
        entry = line.strip()
        if not entry:
            continue
        if len(entry) >= 2 and entry[0] == entry[-1] and entry[0] in ('"', "'"):
            entry = entry[1:-1]
        if not entry or "|" in entry:
            errors.append("第 {} 行：路径为空或含有队列分隔符 |。".format(number))
            continue
        try:
            path = Path(entry).expanduser()
            if not path.is_absolute():
                path = source.parent / path
            if not path.is_file():
                errors.append("第 {} 行：找不到文件 {}".format(number, path))
                continue
            paths.append(str(path.resolve()))
        except (OSError, ValueError, RuntimeError) as exc:
            errors.append("第 {} 行：无法读取路径 {}（{}）".format(number, entry, exc))
    if errors:
        raise ValueError("文件清单未导入，原队列已保留。\n" + "\n".join(errors[:20]) +
                         ("\n另有 {} 行错误。".format(len(errors) - 20) if len(errors) > 20 else ""))
    if not paths:
        raise ValueError("文件清单为空；请每行填写一个文件路径。")
    return paths


def merge_paths(current, additions):
    paths = list(current)
    seen = {str(Path(path).expanduser().resolve()) for path in paths}
    for path in additions:
        key = str(Path(path).expanduser().resolve())
        if key not in seen:
            paths.append(path)
            seen.add(key)
    return paths
