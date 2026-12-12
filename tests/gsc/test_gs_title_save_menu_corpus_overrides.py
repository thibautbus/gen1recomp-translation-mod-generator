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


# gs.main_menu.MainMenu.Strings, gs.intro_menu.Continue_LoadMenuHeader.
# MenuData_Dex, gs.menu.YesNoMenuHeader.MenuData, gs.common_2.
# WouldYouLikeToSaveTheGameText/SavingDontTurnOffThePowerText/
# SavedTheGameText/AlreadyASaveFileText, poke-corpus GoldSilver. Verified
# directly against en/fr/de/es/it_msg.txt: the engine's Strings()/
# Strings.source() literals (src/ui/gen2/MainMenu.lua, SaveMenu.lua, fixed
# on gen1recomp branch fix/translate-gold-title-and-save-menus) match the
# ROM's English source, so the "engine-original" entries are real official
# localized phrasing, not compromises. "engine-contract-gap" entries are
# either a port-added row with no cart equivalent at all (EXIT GAME, NO
# SAVE FILE, Could not save.) or an adaptation this port's own call-site
# shape forces (PLAYER %s folds the name into one Chrome.print call rather
# than drawing it separately like the real cart does; the overwrite prompt's
# English source itself is the real cart's full three-line text as of
# v0.2.55 (no longer truncated), so fr/es carry the full quote too -- de/it
# still drop the real quote's opening clause and keep only its last three
# lines, since their own cart text runs one line longer than the engine's
# fixed three-line budget allows).
ENGINE_ORIGINAL = {
    "fr": {
        "CONTINUE": "CONTINUER", "NEW GAME": "NOUVEAU JEU", "OPTION": "OPTIONS",
        "TIME": "DUREE JEU", "YES": "OUI", "NO": "NON", "BADGES": "BADGES",
    },
    "de": {
        "CONTINUE": "WEITER", "NEW GAME": "NEUES SPIEL", "OPTION": "OPTIONEN",
        "TIME": "SPIELZEIT", "YES": "JA", "NO": "NEIN", "BADGES": "ORDEN",
    },
    "es": {
        "CONTINUE": "CONTINUAR", "NEW GAME": "JUEGO NUEVO", "OPTION": "OPCIÓN",
        "TIME": "TIEMPO J.", "YES": "SÍ", "NO": "NO", "BADGES": "MEDALLAS",
    },
    "it": {
        "CONTINUE": "CONTINUA", "NEW GAME": "NUOVO GIOCO", "OPTION": "OPZIONI",
        "TIME": "DURATA", "YES": "SÌ", "NO": "NO", "BADGES": "MEDAGLIE",
    },
}

ENGINE_CONTRACT_GAP = {
    "fr": {
        "EXIT GAME": "QUITTER", "NO SAVE FILE": "PAS DE SAUVEGARDE",
        "Could not save.": "Sauvegarde impossible.",
    },
    "de": {
        "EXIT GAME": "SPIEL BEENDEN", "NO SAVE FILE": "KEIN SPIELSTAND",
        "Could not save.": "Speichern fehlgeschlagen.",
    },
    "es": {
        "EXIT GAME": "SALIR", "NO SAVE FILE": "SIN GUARDAR",
        "Could not save.": "No se pudo guardar.",
    },
    "it": {
        "EXIT GAME": "ESCI", "NO SAVE FILE": "NESSUN SALVATAGGIO",
        "Could not save.": "Salvataggio fallito.",
    },
}

# POKéDEX (#DEX) is identical to the English source in every
# language poke-corpus covers here, so it carries no override at all.
# Identical runtime values such as fr's BADGES and es/it's NO are tracked in
# engine_fallbacks.json's no-op policy rather than emitted as overrides.
NO_OP_KEYS = {
    "fr": {"POKéDEX"},
    "de": {"POKéDEX"},
    "es": {"POKéDEX"},
    "it": {"POKéDEX"},
}


class GoldTitleSaveMenuCorpusOverrideTests(unittest.TestCase):
    def test_engine_original_languages_have_the_expected_corpus_values(self):
        for language, expected in ENGINE_ORIGINAL.items():
            path = Path("overrides") / language / "gsc" / "engine.json"
            overrides = load_engine_overrides(path)
            no_op = load_engine_no_op_entries(language)
            for source, override in expected.items():
                row = overrides.get(source, no_op.get(source))
                self.assertIsNotNone(row, (language, source))
                self.assertEqual(row["override"], override, (language, source))
                if source in overrides:
                    self.assertEqual(row["reason"], "engine-original", (language, source))
                    self.assertIn("Corpus-confirmed", row["provenance"], (language, source))
                else:
                    self.assertEqual(row["reason"], "engine-fallback", (language, source))
                    self.assertIn("Corpus-confirmed", row["original_provenance"], (language, source))

    def test_engine_contract_gap_languages_have_the_expected_values(self):
        for language, expected in ENGINE_CONTRACT_GAP.items():
            path = Path("overrides") / language / "gsc" / "engine.json"
            overrides = load_engine_overrides(path)
            for source, override in expected.items():
                self.assertIn(source, overrides, (language, source))
                row = overrides[source]
                self.assertEqual(row["override"], override, (language, source))
                self.assertEqual(row["reason"], "engine-contract-gap", (language, source))

    def test_identical_to_source_values_carry_no_pointless_override(self):
        for language, keys in NO_OP_KEYS.items():
            path = Path("overrides") / language / "gsc" / "engine.json"
            overrides = load_engine_overrides(path)
            no_op = load_engine_no_op_entries(language)
            for key in keys:
                self.assertNotIn(key, overrides, (language, key))
                if key in no_op:
                    self.assertEqual(no_op[key]["override"], key, (language, key))
                    self.assertTrue(no_op[key]["original_provenance"], (language, key))


if __name__ == "__main__":
    unittest.main()
