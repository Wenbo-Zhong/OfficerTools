import unittest

from officertools.engine.ocr_geometry.latin_words import latin_run, measured_partition, plain_word


class LatinWordTests(unittest.TestCase):
    def test_precomposed_latin_is_eligible_without_accepting_unrelated_scripts(self):
        for text in ("Dabelié", "über", "déjà,", "España.", "Œuvre", "Ångström", "Corp.,"):
            self.assertTrue(latin_run(text), text)
            self.assertTrue(plain_word(text), text)
        for text in ("Москва", "Ελλάδα", "漢字", "e\u0301", "Dabeli~~", "a b"):
            self.assertFalse(plain_word(text), text)
        for text in ("Москва", "Ελλάδα", "漢字", "e\u0301", "a b"):
            self.assertFalse(latin_run(text), text)

    def test_partial_mapping_requires_unique_measured_identity_and_original_box(self):
        raw = [dict(detected=char, box=[i*10, 0, i*10+8, 12]) for i, char in enumerate("café")]
        match = dict(detected="café", box=[0, 0, 38, 12])
        measured = {tuple(match["box"]): raw}
        chars = [dict(row, text=row["detected"], word_index=0) for row in raw[:3]]
        partition, indices = measured_partition(match, chars, measured)
        self.assertEqual(indices, [0, 1, 2])
        self.assertEqual("".join(char["detected"] for char in partition), "café")
        self.assertIs(partition[1], chars[1])
        chars[1]["original_box"] = chars[1]["box"]
        chars[1]["box"] = [9, 0, 19, 12]
        self.assertEqual(measured_partition(match, chars, measured)[1], indices)
        raw[3] = dict(raw[1])
        match["detected"] = "cafa"
        self.assertEqual(measured_partition(match, chars, measured), ([], []))
