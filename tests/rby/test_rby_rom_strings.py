import tempfile
import unittest
from pathlib import Path

from pipeline.rby.rom_strings import (
    compose, engine_text_reads, guard_slots, join_rom_strings, load_compositions,
)


COMPOSITIONS = [{"suffix": "NameText", "prefixes": ["YourText", "RivalText"], "why": "fixture"}]


class JoinRomStringsTests(unittest.TestCase):
    def test_lines_entries_and_prompted_lines_join_their_rows(self):
        extracted = {
            "MenuText": "FIGHT <PK><MN>\nITEM  RUN",
            "StatNames.1": "ATTACK",
            "StatNames.2": "DEFENSE",
            "EmptyPartyText": "You don't have\nany POKéMON!{PROMPT}",
        }
        rows = [
            ("rb.boxes.MenuText", "FIGHT <PK><MN><NEXT>ITEM  RUN@", "LUTTE  <PK><MN><NEXT>BESACE FILE@"),
            ("rb.stats.StatNames.0", "ATTACK@", "FORCE@"),
            ("rb.stats.StatNames.1", "DEFENSE@", "DEFENSE@"),
            ("rb.items.EmptyPartyText", "{text_start}You don't have<LINE>any #MON!<PROMPT>",
             "{text_start}Aucun<LINE>#MON!<PROMPT>"),
        ]
        catalog, report = join_rom_strings(extracted, rows, "fr", "rb.", COMPOSITIONS)
        self.assertEqual(catalog, {
            "MenuText": "LUTTE  <PK><MN>\nBESACE FILE",
            "StatNames.1": "FORCE",
            "EmptyPartyText": "Aucun\nPOKéMON!{PROMPT}",
        })
        self.assertEqual((report["translated"], report["total"]), (4, 4))
        self.assertEqual(report["details"]["StatNames.1"], "rb.stats.StatNames.0")

    def test_an_affix_on_the_other_side_of_the_name_keeps_the_english(self):
        extracted = {"EnemyText": "Enemy ", "PCText": "'s PC"}
        rows = [("rb.text.EnemyText", "Enemy @", " ennemi@"), ("rb.pc.PCText", "'s PC@", "PC A @")]
        catalog, report = join_rom_strings(extracted, rows, "fr", "rb.", COMPOSITIONS)
        self.assertEqual(catalog, {})
        self.assertEqual(report["unmatched"], ["EnemyText", "PCText"])
        self.assertEqual(report["details"]["EnemyText"], "affix_mismatch")

    def test_a_possessive_follows_the_name_in_every_target(self):
        extracted = {"HiScoreText": "'s Hi-Score"}
        rows = [("y.printer.HiScoreText", "'s Hi-Score@", "Record de@")]
        catalog, report = join_rom_strings(extracted, rows, "fr", "y.", COMPOSITIONS)
        self.assertEqual((catalog, report["details"]["HiScoreText"]), ({}, "affix_mismatch"))
        rows = [("y.printer.HiScoreText", "'s Hi-Score@", "のさいこうてん@")]
        catalog, _report = join_rom_strings(extracted, rows, "ja-Hrkt", "y.", COMPOSITIONS)
        self.assertEqual(catalog, {"HiScoreText": "のさいこうてん"})


class ComposeTests(unittest.TestCase):
    def test_whole_titles_are_split_before_their_closing_mark(self):
        catalog = {"YourText": "TON NOM?", "RivalText": "NOM ADVERSE?", "NameText": "NOM?"}
        self.assertEqual(compose(catalog, COMPOSITIONS),
                         {"YourText": "TON NOM", "RivalText": "NOM ADVERSE", "NameText": "?"})

    def test_prefixes_that_compose_like_the_english_are_kept(self):
        catalog = {"YourText": "きみ", "RivalText": "あいて", "NameText": "のよびなは？"}
        self.assertEqual(compose(catalog, COMPOSITIONS), catalog)
        # A whole title that cannot be split would print before the suffix
        # ("TON NOM?NAME?"): the English pieces stay instead.
        self.assertEqual(compose({"YourText": "TON NOM?", "NameText": "NOM?"}, COMPOSITIONS), {})
        self.assertEqual(compose({"YourText": "DEIN ", "NameText": "NAME?"}, COMPOSITIONS),
                         {"YourText": "DEIN ", "NameText": "NAME?"})

    def test_the_repository_config_is_valid(self):
        self.assertEqual(load_compositions()[0]["suffix"], "NameTextString")


class SlotGuardTests(unittest.TestCase):
    def test_reads_find_every_label_the_engine_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            battle = Path(tmp) / "src" / "battle"
            battle.mkdir(parents=True)
            (battle / "Status.lua").write_text(
                'local CURE_TEXT = { [1] = "_AntidoteText" }\n'
                'local a = romLine(data, CURE_TEXT[id], mon.name)\n'
                "local b = damageOverTime(b, '_HurtByPoisonText')\n"
                'local c = "not a label"\n',
                encoding="utf-8",
            )
            gen2 = Path(tmp) / "src" / "battle" / "gen2"
            gen2.mkdir()
            (gen2 / "Battle.lua").write_text('romLine(data, "_Gen2Text", x)\n', encoding="utf-8")
            referenced = engine_text_reads(
                tmp, {"_AntidoteText", "_HurtByPoisonText", "_Gen2Text", "_BooksText"},
            )
        self.assertEqual(referenced, {"_AntidoteText", "_HurtByPoisonText"})

    def test_every_line_keeps_its_value_slots_and_an_engine_read_line_every_slot(self):
        english = {
            "_StatRoseText": "{USER}'s\n{RAM:wStringBuffer} rose!",
            "_AntidoteText": "{RAM:wNameBuffer} was\ncured of poison!",
            "_BagFullText": "{PLAYER} found\n{RAM:wStringBuffer}!",
            "_ScriptText": "{RIVAL}: Hi\n{PLAYER}!",
            "_ScriptBufferText": "Got {RAM:wStringBuffer}\nand {RAM:wNameBuffer}!",
        }
        catalog = {
            "_StatRoseText": "{RAM:wStringBuffer} de\n{USER} monte!",
            "_AntidoteText": "Die Vergiftung\nwurde geheilt!",
            "_BagFullText": "{RAM:wStringBuffer}\ntrouvé!",
            "_ScriptText": "{RIVAL}: Salut!",
            "_ScriptBufferText": "Reçu {RAM:wNameBuffer}\net {RAM:wStringBuffer}!",
        }
        kept, dropped = guard_slots(catalog, english, {"_StatRoseText", "_AntidoteText", "_BagFullText"})
        # A script line the engine never names may drop {PLAYER}: the text
        # box fills it by name; its values still keep their order.
        self.assertEqual(kept, {"_ScriptText": catalog["_ScriptText"]})
        self.assertEqual(set(dropped), {"_StatRoseText", "_AntidoteText", "_BagFullText",
                                        "_ScriptBufferText"})

    def test_the_pinned_engine_names_the_lines_it_fills_through_tables(self):
        checkout = Path(".cache/dependencies/gen1recomp")
        if not (checkout / "src").is_dir():
            self.skipTest("pinned gen1recomp checkout unavailable")
        labels = {"_AntidoteText", "_HurtByPoisonText", "_MonsStatsRoseText", "_ViridianCityYoungster1Text"}
        self.assertEqual(engine_text_reads(checkout, labels),
                         {"_AntidoteText", "_HurtByPoisonText", "_MonsStatsRoseText"})

if __name__ == "__main__":
    unittest.main()
