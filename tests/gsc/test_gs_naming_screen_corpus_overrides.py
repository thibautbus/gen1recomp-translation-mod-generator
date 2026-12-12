import unittest
from pathlib import Path

from pipeline.shared.engine import load_engine_overrides


# gs.name_input_chars.NameInputLower/NameInputUpper, poke-corpus GoldSilver:
# the keyboard's case-switch label, the one naming-screen literal the engine
# still prints through Strings() (src/ui/gen2/NamingScreen.lua). Its prompts,
# DEL, END and lower read the cart by label since gen1recomp v0.4.6
# (pipeline.gsc.rom_text).
BOTTOM = {
    "fr": {"UPPER": "MAJ"},
    "de": {"UPPER": "GROß"},
    "es": {"UPPER": "MAYÚS"},
    "it": {"UPPER": "MAIUS"},
}


class GoldNamingScreenCorpusOverrideTests(unittest.TestCase):
    def test_all_languages_have_the_expected_corpus_values(self):
        for language in BOTTOM:
            path = Path("overrides") / language / "gsc" / "engine.json"
            overrides = load_engine_overrides(path)
            expected = BOTTOM[language]
            for source, override in expected.items():
                self.assertIn(source, overrides, (language, source))
                row = overrides[source]
                self.assertEqual(row["override"], override, (language, source))
                self.assertEqual(row["reason"], "engine-original", (language, source))
                self.assertIn("Corpus-confirmed", row["provenance"], (language, source))


if __name__ == "__main__":
    unittest.main()
