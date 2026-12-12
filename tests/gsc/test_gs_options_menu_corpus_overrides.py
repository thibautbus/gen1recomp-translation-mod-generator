import json
import unittest
from pathlib import Path

from pipeline.shared.engine import load_engine_overrides


def load_engine_no_op_entries(language):
    report = json.loads(
        (Path(__file__).resolve().parents[2] / "config" / "gsc" / "engine_fallbacks.json").read_text(
            encoding="utf-8",
        ),
    )
    return report["languages"][language].get("no_op_entries", {})


# gs.options_menu.StringOptions (the OPTION screen's combined label text) and
# its per-row value ladders (gs.options_menu.Options_*), poke-corpus
# GoldSilver. Verified directly against en/fr/de/es/it_msg.txt line 1093
# onward: the engine's Strings() literals (src/ui/gen2/OptionsMenu.lua,
# fixed on gen1recomp branch fix/translate-gold-options-menu) match the
# ROM's own English source character-for-character, padding included, so
# these are exact corpus values, not adaptations.
LABELS = {
    "fr": {
        "TEXT SPEED": "VIT. TEXTE", "BATTLE SCENE": "ANIMATION COMBAT",
        "BATTLE STYLE": "STYLE COMBAT", "SOUND": "SON", "PRINT": "IMPRIMER",
        "MENU ACCOUNT": "COMPTE MENU", "FRAME": "FENETRE", "CANCEL": "RETOUR",
    },
    "de": {
        "TEXT SPEED": "TEXT-TEMPO", "BATTLE SCENE": "KAMPFANIMATION",
        "BATTLE STYLE": "KAMPFSTIL", "SOUND": "SOUND", "PRINT": "DRUCKEN",
        "MENU ACCOUNT": "MENÜ-STEUERUNG", "FRAME": "RAHMEN",
        "CANCEL": "ZURÜCK",
    },
    "es": {
        "TEXT SPEED": "VELOCIDAD TEXTO", "BATTLE SCENE": "ANIMACIÓN BATALLA",
        "BATTLE STYLE": "ESTILO BATALLA", "SOUND": "SONIDO",
        "PRINT": "IMPRIMIR", "MENU ACCOUNT": "DESCRIPCIÓN MENÚ",
        "FRAME": "IMAGEN", "CANCEL": "SALIR",
    },
    "it": {
        "TEXT SPEED": "VELOC. TESTO", "BATTLE SCENE": "ANIMAZIONE LOTTA",
        "BATTLE STYLE": "STILE LOTTA", "SOUND": "SUONO", "PRINT": "STAMPA",
        "MENU ACCOUNT": "GUIDA MENU", "FRAME": "CORNICE", "CANCEL": "ESCI",
    },
}

VALUES = {
    "fr": {
        "FAST": "3", "SLOW": "1", "OFF": "NON",
        "SHIFT": "CHOIX ",
    },
    "de": {
        "FAST": "3", "SLOW": "1", "OFF": "AUS",
        "SHIFT": "WECHSEL",
    },
    "es": {
        "FAST": "3", "SLOW": "1", "OFF": "NO",
        "SHIFT": "CAMBIAR ",
    },
    "it": {
        "FAST": "3", "SLOW": "1", "OFF": "NO",
        "SHIFT": "SCEGLI",
    },
}

class GoldOptionsMenuCorpusOverrideTests(unittest.TestCase):
    def test_all_languages_have_the_expected_corpus_values(self):
        for language in LABELS:
            path = Path("overrides") / language / "gsc" / "engine.json"
            overrides = load_engine_overrides(path)
            no_op = load_engine_no_op_entries(language)
            expected = {**LABELS[language], **VALUES[language]}
            for source, override in expected.items():
                row = overrides.get(source, no_op.get(source))
                self.assertIsNotNone(row, (language, source))
                self.assertEqual(row["override"], override, (language, source))
                if source in overrides:
                    self.assertEqual(row["reason"], "engine-original", (language, source))
                    self.assertIn("Corpus-confirmed", row["provenance"], (language, source))
                    self.assertIn(
                        "gs.options_menu", row["provenance"], (language, source),
                    )
                else:
                    self.assertEqual(row["reason"], "engine-fallback", (language, source))
                    self.assertIn("Corpus-confirmed", row["original_provenance"], (language, source))
                    self.assertIn("gs.options_menu", row["original_provenance"], (language, source))


if __name__ == "__main__":
    unittest.main()
