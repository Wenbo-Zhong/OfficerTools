"""Eligibility and exact source mapping for measured Latin words."""
import unicodedata


def latin_letter(char):
    return char.isalpha() and "LATIN" in unicodedata.name(char, "")


def latin_run(text):
    return (all(char.isprintable() and not char.isspace()
                and (char.isascii() or latin_letter(char)
                     or unicodedata.category(char).startswith("P")) for char in text)
            and any(char.isascii() and char.isalnum() or latin_letter(char) for char in text))


def plain_word(text):
    core = text.rstrip(".,")
    return bool(core) and all(char.isascii() and char.isalnum() or latin_letter(char) for char in core)


def measured_partition(match, chars, measured):
    """Keep the entire observed word even when some transcript slots are absent."""
    text = "".join(char["detected"] for char in chars)
    if text == match["detected"]:
        return chars, list(range(len(chars)))
    raw = (measured or {}).get(tuple(match.get("original_box", match["box"])), [])
    if "".join(char["detected"] for char in raw) != match["detected"]:
        return [], []
    indices = []
    for char in chars:
        key = char["detected"], char.get("original_box", char["box"])
        slots = [index for index, source in enumerate(raw)
                 if (source["detected"], source["box"]) == key]
        if len(slots) != 1:
            return [], []
        indices.append(slots[0])
    if len(set(indices)) != len(indices):
        return [], []
    mapped = dict(zip(indices, chars))
    return [mapped.get(index, dict(source, text=source["detected"],
                                  word_index=chars[0]["word_index"]))
            for index, source in enumerate(raw)], indices
