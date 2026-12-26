import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw

from officertools.engine.ocr_geometry import cjk_edges as ocr_geometry
from officertools.engine.ocr_geometry import cjk_anchored, cjk_refine


class CjkWordEdgeTests(unittest.TestCase):
    def test_split_initial_needs_continuous_ink_and_both_readings(self):
        # The raw word holds two labels on the second glyph. An earlier,
        # unmatched box ends inside the first connected stroke.
        for case in ("valid", "separate", "extra", "occupied", "missing-model", "corrected", "blank", "outside",
                     "wrong-glyph", "weak-glyph", "wrong-word", "weak-word", "not-line-start"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as folder:
                image = Image.new("L", (40, 20), 255)
                draw = ImageDraw.Draw(image)
                draw.rectangle((4, 4, 13, 13), fill=0)
                draw.rectangle((16, 4, 25, 13), fill=0)
                if case == "separate":
                    draw.line((9, 4, 9, 13), fill=255)
                if case == "extra":
                    draw.line((6, 4, 6, 13), fill=255)
                path = Path(folder)/"initial.png"
                image.save(path)
                line, bounds = (1, 1, 1), (4, 2, 26, 16)
                word = (16, 4, 26, 14)
                text = "中方" if case == "corrected" else "中文"
                prefix = "前" if case == "not-line-start" else ""
                report = {"transcript": prefix+text, "matches": [
                    dict(line=line, box=list(word), detected="中文", text=text)]}
                chars = [dict(detected=ch, text=text[i], text_start=i+len(prefix),
                              text_end=i+len(prefix)+1, word_index=0, box=[16+5*i, 4, 26, 14])
                         for i, ch in enumerate("中文")]
                if case == "occupied":
                    report["matches"].append(dict(line=(2, 1, 1), box=[4, 4, 9, 14]))
                    chars.append(dict(word_index=1, text_start=2, text_end=3, box=[4, 4, 9, 14], detected="x"))
                before = copy.deepcopy(chars)
                primary = ("primary", ["-l", "chi_sim", "--psm", "6"])
                companion = (("alternate", primary[1]), "second model")

                def recognize(gray, box, tool, workspace, mode, languages):
                    token = ("中" if box[0] == 0 else "文") if mode == 10 else "中文"
                    suffix = "glyph" if mode == 10 else "word"
                    if case == "wrong-"+suffix and tool == companion[0]:
                        token = "错"
                    weak = case == "weak-"+suffix and tool == primary
                    return dict(detected=token, confidence=79.99 if weak else 95)

                with patch.object(cjk_refine, "_confirmation_detector",
                                  return_value=None if case == "missing-model" else companion), \
                        patch.object(cjk_refine, "_confirmed_partition", return_value=None), \
                        patch.object(cjk_refine, "_alternate_partition", return_value=None), \
                        patch.object(cjk_anchored, "_crop_recognition", side_effect=recognize), \
                        patch.object(cjk_refine, "_crop_recognition", side_effect=recognize):
                    earlier = {"blank": (4, 2, 9, 4), "outside": (4, 100, 9, 110)}.get(case, (4, 4, 9, 14))
                    cjk_refine.refine_cjk(path, report, chars, {line: bounds}, primary, {bounds: [earlier, word]})
                if case == "valid":
                    self.assertEqual([ch["box"] for ch in chars], [[4, 4, 14, 14], list(word)])
                    for old, char in zip(before, chars):
                        self.assertEqual(char["original_box"], old["box"])
                        self.assertEqual(char["geometry_verification"]["detected"], char["text"])
                        self.assertEqual(char["geometry_verification"]["confirmation_confidence"], 95)
                else:
                    self.assertEqual([ch["box"] for ch in chars], [ch["box"] for ch in before])
                    self.assertTrue(all("geometry_rejection" in ch for ch in chars[:2]))

    def test_complete_radical_group_rejects_ambiguity_and_preserves_other_glyphs(self):
        for invalid in ("", "low-primary", "low-companion", "wrong-character", "ambiguous",
                        "missing-model", "overlapping-neighbor", "other-line", "corrected-text",
                        "nan-confidence", "infinite-confidence"):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                image = Image.new("L", (110, 40), 255)
                draw = ImageDraw.Draw(image)
                for box in ((10, 10, 19, 29), (23, 10, 34, 29), (60, 10, 79, 29)):
                    draw.rectangle(box, fill=0)
                image.save(root / "source.png")
                report = {"matches": [{"line": [1, 1, 1]}]}
                chars = [dict(detected="的", text="的", text_start=0, text_end=1, word_index=0,
                              box=[23, 10, 35, 30], coordinate_source="image-ink-confirmed",
                              geometry_verification={"fragment_scope": "measured-word"}),
                         dict(detected="套", text="套", text_start=1, text_end=2, word_index=0,
                              box=[60, 10, 80, 30], coordinate_source="image-ink-confirmed",
                              geometry_verification={"fragment_scope": "measured-word"})]
                if invalid == "overlapping-neighbor":
                    chars[1]["box"] = [10, 10, 20, 30]
                elif invalid == "other-line":
                    report["matches"][0]["line"] = [1, 1, 2]
                elif invalid == "corrected-text":
                    chars[0]["text"] = "勺"
                before = copy.deepcopy(chars)
                primary = ("primary", ["-l", "chi_sim+eng", "--psm", "6"])
                secondary = ("companion", list(primary[1]))

                def recognize(gray, box, detector, workspace, mode, languages):
                    character, confidence = "", -1
                    if box == [10, 10, 35, 30]:
                        character, confidence = "的", 96
                    elif box == [60, 10, 80, 30]:
                        character, confidence = "套", 96
                    elif invalid == "ambiguous" and box == [23, 10, 35, 30]:
                        character, confidence = "的", 96
                    if box == [10, 10, 35, 30]:
                        if invalid == "low-primary" and detector[0] == "primary":
                            confidence = 79.99
                        if invalid == "low-companion" and detector[0] == "companion":
                            confidence = 79.99
                        if invalid == "wrong-character":
                            character = "和"
                        if invalid == "nan-confidence":
                            confidence = float("nan")
                        if invalid == "infinite-confidence":
                            confidence = float("inf")
                    return dict(detected=character, confidence=confidence)

                with patch.object(ocr_geometry, "_confirmation_detector",
                                  return_value=None if invalid == "missing-model"
                                  else (secondary, "fixed companion")), \
                        patch.object(ocr_geometry, "_crop_recognition", side_effect=recognize):
                    ocr_geometry.refine_cjk_word_edges(
                        root / "source.png", report, chars, {(1, 1, 1): [0, 0, 110, 40]}, primary)
                self.assertEqual(chars[1], before[1])
                if invalid:
                    self.assertEqual(chars, before)
                else:
                    self.assertEqual(chars[0]["box"], [10, 10, 35, 30])
                    self.assertEqual(chars[0]["geometry_verification"]["confirmation_confidence"], 96)
                    self.assertEqual(chars[0]["original_box"], before[0]["box"])


if __name__ == "__main__":
    unittest.main()
