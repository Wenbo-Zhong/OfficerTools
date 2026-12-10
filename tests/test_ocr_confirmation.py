import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw

from officertools.engine.ocr_geometry import cjk_refine, confirmation
from officertools_build.prepare_ocr_confirmation import prepare_confirmation


class ConfirmationTests(unittest.TestCase):
    def test_gap_candidates_require_two_pinned_distinct_models_and_selected_source(self):
        for invalid in ("", "primary-corrupt", "secondary-corrupt", "primary-missing",
                        "secondary-missing", "same-model", "wrong-source", "missing-version"):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                for directory, data in (("tessdata", b"fast test model"), ("confirmation", b"best test model")):
                    (root / directory).mkdir()
                    (root / directory / "chi_tra.traineddata").write_bytes(data)
                primary_path = root / "tessdata/chi_tra.traineddata"
                secondary_path = root / "confirmation/chi_tra.traineddata"
                if invalid == "same-model":
                    secondary_path.write_bytes(primary_path.read_bytes())

                def record(path):
                    return dict(bytes=path.stat().st_size, sha256=hashlib.sha256(path.read_bytes()).hexdigest())

                metadata = dict(
                    version="fixed best", primary_version="fixed fast",
                    gap_candidates=[dict(source="chi_sim", language="chi_tra")],
                    models={"chi_tra": record(secondary_path)},
                    primary_models={"chi_tra": record(primary_path)})
                if invalid == "missing-version":
                    metadata.pop("primary_version")
                for kind, path in (("primary", primary_path), ("secondary", secondary_path)):
                    if invalid == kind+"-corrupt":
                        path.write_bytes(b"x"*path.stat().st_size)
                    if invalid == kind+"-missing":
                        path.unlink()
                (root / "confirmation/MODELS.json").write_text(json.dumps(metadata))
                detector = ("tesseract", ["--tessdata-dir", str(root / "tessdata"),
                                         "-l", "eng" if invalid == "wrong-source" else "chi_sim+eng",
                                         "--oem", "1", "--psm", "6"])
                before = list(detector[1])
                candidates = confirmation._gap_confirmation_candidates(detector)
                self.assertEqual(detector[1], before)
                if invalid:
                    self.assertEqual(candidates, [])
                else:
                    self.assertEqual(len(candidates), 1)
                    primary, (secondary, version), primary_version = candidates[0]
                    self.assertEqual(primary[1][primary[1].index("-l")+1], "chi_tra")
                    self.assertEqual(secondary[1][secondary[1].index("-l")+1], "chi_tra")
                    self.assertEqual(secondary[1][1], str(root / "confirmation"))
                    self.assertEqual((version, primary_version), ("fixed best", "fixed fast"))

    def test_prepared_manifest_carries_gap_rules_and_both_model_hashes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            files = {}
            for name, data in (("chi_sim", b"best simplified"), ("chi_tra", b"best traditional"),
                               ("LICENSE", b"test license")):
                files[name] = root / (name+".upstream")
                files[name].write_bytes(data)

            def item(name):
                data = files[name].read_bytes()
                return dict(url=name, sha256=hashlib.sha256(data).hexdigest(), bytes=len(data))

            primary = dict(url="fast traditional", bytes=5, sha256=hashlib.sha256(b"fast!").hexdigest())
            lock = dict(version="fixed fast", models={"chi_tra": primary}, confirmation=dict(
                version="fixed best", revision="test revision", models={name: item(name) for name in
                                                                       ("chi_sim", "chi_tra")},
                license=item("LICENSE"), gap_candidates=[dict(source="chi_sim", language="chi_tra")]))
            target = prepare_confirmation(lock, root / "runtime", root / "cache",
                                          lambda url, path, checksum: files[url])
            metadata = json.loads((target / "MODELS.json").read_text())
            self.assertEqual(metadata["primary_models"], {"chi_tra": primary})
            self.assertEqual(metadata["gap_candidates"], lock["confirmation"]["gap_candidates"])
            self.assertEqual(metadata["primary_version"], "fixed fast")
            self.assertEqual((target / "chi_tra.traineddata").read_bytes(), files["chi_tra"].read_bytes())

    def test_companion_requires_selected_data_and_matching_model_hash(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            companion = root / "confirmation"
            companion.mkdir()
            data = b"independent test model"
            model = companion / "chi_sim.traineddata"
            model.write_bytes(data)
            (companion / "MODELS.json").write_text(json.dumps({
                "version": "test revision",
                "models": {"chi_sim": {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}}
            }))
            detector = ("tesseract", ["--tessdata-dir", str(root / "tessdata"),
                                     "-l", "chi_sim", "--oem", "1", "--psm", "6"])
            selected, version = confirmation._confirmation_detector(detector)
            self.assertEqual(version, "test revision")
            self.assertEqual(selected[1][1], str(companion))
            self.assertEqual(detector[1][1], str(root / "tessdata"))
            self.assertIsNone(confirmation._confirmation_detector(
                ("tesseract", ["-l", "chi_sim", "--psm", "6"])))
            model.write_bytes(b"x" * len(data))
            self.assertIsNone(confirmation._confirmation_detector(detector))

    def test_whole_fragment_confirmation_preserves_primary_word_and_rejects_overlap(self):
        for overlaps in (False, True):
            with self.subTest(overlaps=overlaps), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "ink.png"
                image = Image.new("L", (100, 40), 255)
                draw = ImageDraw.Draw(image)
                draw.rectangle((10, 10, 19, 29), fill=0)
                draw.rectangle((40, 10, 49, 29), fill=0)
                image.save(path)
                report = {"matches": [{"line": [1, 1, 1], "box": [10, 10, 20, 30]},
                                      {"line": [1, 1, 1], "box": [40, 10, 50, 30]}]}
                characters = [{"detected": char, "text_start": n, "text_end": n+1, "word_index": n,
                               "box": list(report["matches"][n]["box"])} for n, char in enumerate("中文")]
                primary = ("primary", ["-l", "chi_sim", "--psm", "6"])
                companion = (("alternate", primary[1]), "fixed revision")

                def partition(crop, expected, detector, workspace):
                    if detector[0] == "primary" and expected == "中":
                        return [{"box": [10, 10, 20, 30], "detected": "中", "confidence": 91}]
                    if detector[0] == "alternate" and expected == "中文":
                        return [{"box": [1, 10, 11, 30], "detected": "中", "confidence": 95},
                                {"box": [15 if overlaps else 40, 10, 50, 30],
                                 "detected": "文", "confidence": 95}]
                    return None

                with patch.object(cjk_refine, "_confirmation_detector", return_value=companion), \
                        patch.object(cjk_refine, "_confirmed_partition", side_effect=partition), \
                        patch.object(confirmation, "_confirmed_partition", side_effect=partition):
                    cjk_refine.refine_cjk(
                        path, report, characters, {(1, 1, 1): [0, 0, 100, 40]}, primary,
                        {(0, 0, 100, 40): [item["box"] for item in report["matches"]]})
                self.assertEqual(characters[0]["box"], [10, 10, 20, 30])
                self.assertNotIn("confirmation_model", characters[0]["geometry_verification"])
                if overlaps:
                    self.assertTrue(characters[1]["reject_word_geometry"])
                else:
                    self.assertEqual(characters[1]["box"], [40, 10, 50, 30])
                    self.assertEqual(characters[1]["geometry_verification"]["confirmation_model"], "fixed revision")
