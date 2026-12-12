import json
import tempfile
import unittest
from pathlib import Path

from pipeline.gsc.rom_text import (
    RomTextScope, joined_labels, rom_text_edition_layer, join_rom_text, load_rom_text_scope,
    parse_rom_text_catalog, rom_text_scope,
)


ENGINE_ROOT = Path(".cache/dependencies/gen1recomp")
SCOPE = RomTextScope(
    named_readers={"src/battle/gen2/": ":romText("},
    excluded=frozenset({"KeyboardRows"}),
    anchors={"xx": {"SwappedText": "gs.battle.NextText"}},
)


def _rows(*rows):
    return list(rows)


class RomTextParserTests(unittest.TestCase):
    def test_decodes_only_the_extractor_escape_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "gs_rom_text.tsv"
            path.write_text("_One\tLine\\nTwo\\tX\\\\Y\n", encoding="utf-8")
            self.assertEqual(parse_rom_text_catalog(path), {"_One": "Line\nTwo\tX\\Y"})
            path.write_text("_One\tbad\\q\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "invalid escape"):
                parse_rom_text_catalog(path)


class RomTextScopeTests(unittest.TestCase):
    def _engine(self, root: Path) -> Path:
        engine = root / "engine"
        (engine / "src/battle/gen2").mkdir(parents=True)
        (engine / "src/ui/gen2").mkdir(parents=True)
        (engine / "tools").mkdir()
        (engine / "src/battle/gen2/Battle.lua").write_text(
            'self:romText("ZapText", a, b)\n'
            'self:romText("SharedText", a)\n'
            '-- self:romLine("ZapText") is only cited\n'
            "--[[ ZapText ]]\n"
            'self:romLine("LineText", a)\n',
            encoding="utf-8",
        )
        (engine / "src/ui/gen2/Quiz.lua").write_text(
            'local line = RomText(data, "SharedText", nil, name)\n', encoding="utf-8",
        )
        (engine / "tools/rom_manifest_gold.json").write_text(json.dumps({"text": {
            "labels": ["ZapText"],
            "strings": {"OptionLines": ["@"], "MenuData": [1, 1, "@", "@"], "KeyboardRows": ["#3", "#3"]},
        }}), encoding="utf-8")
        return engine

    def test_every_extracted_label_is_in_scope_with_its_slot_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = self._engine(Path(tmp))
            labels = ["ZapText", "SharedText", "LineText", "UnreadText", "OptionLines",
                      "MenuData#1", "MenuData#2", "KeyboardRows#1", "KeyboardRows#2"]
            expected = {
                # Only Battle:romText fills the markers by name...
                "ZapText": "named",
                # ...a label another reader fills in order keeps them in order,
                "SharedText": "exact", "LineText": "exact",
                # as does a label no code names (its reader builds the name).
                "UnreadText": "exact",
                "OptionLines": "lines",
                "MenuData#1": "entry", "MenuData#2": "entry",
            }
            self.assertEqual(rom_text_scope(engine, labels, SCOPE), expected)
            # The engine's src directory works as well as its root.
            self.assertEqual(rom_text_scope(engine / "src", labels, SCOPE), expected)

    def test_the_edition_names_the_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = self._engine(Path(tmp))
            with self.assertRaisesRegex(ValueError, "rom_manifest_crystal.json"):
                rom_text_scope(engine, ["ZapText"], SCOPE, edition="crystal")


class JoinRomTextTests(unittest.TestCase):
    def test_joins_the_row_of_the_same_name_and_keeps_the_line_ending(self):
        extracted = {
            "ZapText": "{USER}\nwas zapped!{PROMPT}",
            "_QuizText": "Ready for the\nquiz?\f{DONE}",
        }
        rows = _rows(
            ("gs.battle.ZapText", "{text_start}<USER><LINE>was zapped!<PROMPT>",
             "{text_start}<USER><LINE>est zappé!<LINE><PROMPT>"),
            ("gs.common_1.QuizText", "{text_start}Ready for the<LINE>quiz?<DONE>",
             "{text_start}Prêt pour<LINE>le quiz?<DONE>"),
            ("c.battle.ZapText", "{text_start}<USER><LINE>was zapped!<PROMPT>", "{text_start}Autre<PROMPT>"),
        )
        catalog, report = join_rom_text(
            extracted, {"ZapText": "named", "_QuizText": "exact"}, rows, "fr", "gs.", SCOPE,
        )
        self.assertEqual(catalog, {
            "ZapText": "{USER}\nest zappé!{PROMPT}",
            "_QuizText": "Prêt pour\nle quiz?\f{DONE}",
        })
        self.assertEqual((report["translated"], report["total"], report["shipped"]), (2, 2, 2))
        self.assertEqual(report["details"]["ZapText"], "gs.battle.ZapText")

    def test_a_local_label_joins_the_row_filed_under_its_last_component(self):
        extracted = {"BattleCommand_Charge.DugText": "\ndug a hole!{PROMPT}"}
        rows = _rows(("gs.effect_commands.DugText", "{text_start}<LINE>dug a hole!<PROMPT>",
                      "{text_start}<LINE>fait un tunnel!<PROMPT>"))
        catalog, _report = join_rom_text(extracted, {"BattleCommand_Charge.DugText": "exact"},
                                         rows, "fr", "gs.", SCOPE)
        self.assertEqual(catalog, {"BattleCommand_Charge.DugText": "\nfait un tunnel!{PROMPT}"})

    def test_a_row_whose_english_is_not_the_cart_line_is_not_joined(self):
        extracted = {"MailEggText": "An EGG doesn't\nknow any moves!{DONE}"}
        rows = _rows(("gs.move_deleter.MailEggText", "{text_start}An EGG can't hold<LINE>any MAIL.<PROMPT>",
                      "{text_start}Un OEUF ne garde<LINE>aucun COURRIER.<PROMPT>"))
        catalog, report = join_rom_text(extracted, {"MailEggText": "exact"}, rows, "fr", "gs.", SCOPE)
        self.assertEqual(catalog, {})
        self.assertEqual(report["details"]["MailEggText"], "english_mismatch")

    def test_the_cart_spells_scroll_and_day_its_own_way(self):
        extracted = {"FellText": "\rsharply fell!{PROMPT}", "TodayText": "\nToday's {DAY},{DONE}"}
        rows = _rows(
            ("gs.battle.FellText", "{text_pause}{text_start}<SCROLL>sharply fell!<PROMPT>",
             "{text_pause}{text_start}<SCROLL>chute fortement!<PROMPT>"),
            ("gs.radio.TodayText", "{text_start}<LINE>Today's @{text_today}{text_start},<DONE>",
             "{text_start}<LINE>Nous sommes @{text_today}{text_start},<DONE>"),
        )
        catalog, _report = join_rom_text(extracted, {"FellText": "exact", "TodayText": "exact"},
                                         rows, "fr", "gs.", SCOPE)
        self.assertEqual(catalog, {"FellText": "\rchute fortement!{PROMPT}",
                                   "TodayText": "\nNous sommes {DAY},{DONE}"})

    def test_a_language_anchor_replaces_the_row_of_the_same_name(self):
        extracted = {"SwappedText": "{USER}\nis swapped!{PROMPT}"}
        rows = _rows(
            ("gs.battle.SwappedText", "{text_start}<USER><LINE>is swapped!<PROMPT>",
             "{text_start}<USER><LINE>wrong line<PROMPT>"),
            ("gs.battle.NextText", "{text_start}<USER><LINE>is next!<PROMPT>",
             "{text_start}<USER><LINE>right line<PROMPT>"),
        )
        catalog, report = join_rom_text(extracted, {"SwappedText": "named"}, rows, "xx", "gs.", SCOPE)
        self.assertEqual(catalog, {"SwappedText": "{USER}\nright line{PROMPT}"})
        self.assertEqual(report["details"]["SwappedText"], "gs.battle.NextText")
        catalog, _report = join_rom_text(extracted, {"SwappedText": "named"}, rows, "yy", "gs.", SCOPE)
        self.assertEqual(catalog, {"SwappedText": "{USER}\nwrong line{PROMPT}"})

    def test_a_label_in_two_files_takes_the_row_whose_english_the_cart_prints(self):
        extracted = {"ThawText": "{USER}\nthawed!{PROMPT}"}
        rows = _rows(
            ("gs.battle.ThawText", "{text_start}<USER><LINE>thawed!<PROMPT>",
             "{text_start}<USER><LINE>dégèle!<PROMPT>"),
            ("gs.field.ThawText", "{text_start}@{text_ram wStringBuffer1}{text_start}<LINE>thawed.<DONE>",
             "{text_start}@{text_ram wStringBuffer1}{text_start}<LINE>dégelé.<DONE>"),
        )
        catalog, _report = join_rom_text(extracted, {"ThawText": "named"}, rows, "fr", "gs.", SCOPE)
        self.assertEqual(catalog, {"ThawText": "{USER}\ndégèle!{PROMPT}"})

    def test_named_slots_may_move_drop_or_name_a_battler_but_not_add_a_value(self):
        extracted = {
            "HitText": "{USER} hit\n{TARGET}!{PROMPT}",
            "UseText": "{USER}\nused it!{PROMPT}",
            "ItemText": "{USER}\nis ready!{PROMPT}",
        }
        rows = _rows(
            ("gs.battle.HitText", "{text_start}<USER> hit<LINE><TARGET>!<PROMPT>",
             "{text_start}Touché!<PROMPT>"),
            ("gs.battle.UseText", "{text_start}<USER><LINE>used it!<PROMPT>",
             "{text_start}<TARGET> subit<LINE><USER>!<PROMPT>"),
            ("gs.battle.ItemText", "{text_start}<USER><LINE>is ready!<PROMPT>",
             "{text_start}<USER><LINE>a @{text_ram wStringBuffer1}{text_start}!<PROMPT>"),
        )
        policies = {"HitText": "named", "UseText": "named", "ItemText": "named"}
        catalog, report = join_rom_text(extracted, policies, rows, "fr", "gs.", SCOPE)
        self.assertEqual(set(catalog), {"HitText", "UseText"})
        self.assertEqual(report["details"]["ItemText"], "slots_mismatch")
        self.assertEqual(report["unmatched"], ["ItemText"])

    def test_exact_slots_keep_the_english_markers_in_order(self):
        extracted = {
            "RuleText": "The {STRBUF} must\nmatch.\f{DONE}",
            "OwnText": "{USER}'s\n{STRBUF}{PROMPT}",
        }
        rows = _rows(
            ("gs.common_3.RuleText", "{text_start}The @{text_ram wStringBuffer2}{text_start} must<LINE>match.<DONE>",
             "{text_start}Il faut<LINE>accorder.<DONE>"),
            ("gs.battle.OwnText", "{text_start}<USER>'s<LINE>@{text_ram wStringBuffer2}{text_start}<PROMPT>",
             "{text_start}@{text_ram wStringBuffer2}{text_start}<LINE>de <USER><PROMPT>"),
        )
        catalog, report = join_rom_text(extracted, {"RuleText": "exact", "OwnText": "exact"},
                                        rows, "fr", "gs.", SCOPE)
        self.assertEqual(catalog, {})
        self.assertEqual(report["details"]["RuleText"], "slots_mismatch")
        self.assertEqual(report["details"]["OwnText"], "slots_mismatch")

    def test_a_cart_string_keeps_its_line_count_and_its_glyph_codes(self):
        extracted = {
            "OptionLines": "TEXT SPEED\n        :\nSOUND",
            "ChooseString": "Choose a <PK><MN>.",
        }
        rows = _rows(
            ("gs.options.OptionLines", "TEXT SPEED<LF>        :<LF>SOUND@",
             "もじの　はやさ<NEXT>おと@"),
            ("gs.bills_pc.ChooseString", "Choose a <PK><MN>.@", "Prends un <PK><MN>.@"),
        )
        policies = {"OptionLines": "lines", "ChooseString": "lines"}
        catalog, report = join_rom_text(extracted, policies, rows, "ja-Hrkt", "gs.", SCOPE)
        self.assertEqual(catalog, {"ChooseString": "Prends un <PK><MN>."})
        self.assertEqual(report["details"]["OptionLines"], "layout_mismatch")

    def test_a_table_entry_joins_its_piece_of_the_row_or_its_own_row(self):
        extracted = {
            "MenuData#1": "GET", "MenuData#2": "SAVE", "MenuData#3": "CANCEL",
            "StatNames#2": "DEFENSE",
            "ShortMenu#1": "YES", "ShortMenu#2": "NO",
        }
        rows = _rows(
            ("gs.mom.MenuData", "GET@SAVE@CANCEL@", "PRENDRE@GARDER@FERMER@"),
            ("gs.stats.StatNames.1", "ATTACK@", "ATTAQUE@"),
            ("gs.stats.StatNames.2", "DEFENSE@", "DEFENSE@"),
            ("gs.menu.ShortMenu", "YES@NO@", "OUI@"),
        )
        policies = {label: "entry" for label in extracted}
        catalog, report = join_rom_text(extracted, policies, rows, "fr", "gs.", SCOPE)
        self.assertEqual(catalog, {"MenuData#1": "PRENDRE", "MenuData#2": "GARDER",
                                   "MenuData#3": "FERMER"})
        self.assertEqual(report["details"]["MenuData#2"], "gs.mom.MenuData#2")
        # Identical to the English: translated, nothing to ship.
        self.assertEqual(report["details"]["StatNames#2"], "gs.stats.StatNames.2")
        self.assertEqual(report["details"]["ShortMenu#1"], "layout_mismatch")

    def test_an_empty_or_undecodable_row_keeps_the_english(self):
        extracted = {"LinkText": "Closing link.{DONE}", "CreditsText": "STAFF"}
        rows = _rows(
            ("c.mobile.LinkText", "{text_start}Closing link.<DONE>", "{text_start}<DONE>"),
            ("c.credits.CreditsText", "STAFF@", "EQUIPE\\x60\\x61@"),
        )
        catalog, report = join_rom_text(extracted, {"LinkText": "exact", "CreditsText": "lines"},
                                        rows, "fr", "c.", SCOPE)
        self.assertEqual(catalog, {})
        self.assertEqual(report["details"]["LinkText"], "empty")
        self.assertEqual(report["details"]["CreditsText"], "unconverted")

    def test_identical_rows_count_as_translated_but_are_not_shipped(self):
        extracted = {"OkText": "OK!{PROMPT}"}
        rows = _rows(("gs.battle.OkText", "{text_start}OK!<PROMPT>", "{text_start}OK!<PROMPT>"))
        catalog, report = join_rom_text(extracted, {"OkText": "named"}, rows, "de", "gs.", SCOPE)
        self.assertEqual(catalog, {})
        self.assertEqual((report["translated"], report["shipped"], report["fallback_english"]), (1, 0, 0))

    def test_a_row_with_no_end_of_message_runs_on_into_the_next_row_of_its_file(self):
        extracted = {
            "MissText": "{USER}'s\nmove missed!{PROMPT}",
            "Miss2Text": "{USER}'s\nmove missed!{PROMPT}",
        }
        rows = _rows(
            ("gs.battle.MissText", "{text_start}<USER>'s<LINE>move missed!<PROMPT>",
             "{text_start}でも　@"),
            ("gs.battle.Miss2Text", "{text_start}<USER>'s<LINE>move missed!<PROMPT>",
             "{text_start}<USER>の<LINE>わざは　それた<PROMPT>"),
            ("gs.field.NextText", "{text_start}Next.<DONE>", "{text_start}つぎ<DONE>"),
        )
        policies = {"MissText": "named", "Miss2Text": "named"}
        catalog, _report = join_rom_text(extracted, policies, rows, "ja-Hrkt", "gs.", SCOPE)
        self.assertEqual(catalog["MissText"], "でも　{USER}の\nわざは　それた{PROMPT}")
        self.assertEqual(catalog["Miss2Text"], "{USER}の\nわざは　それた{PROMPT}")

    def test_a_run_on_skips_sibling_rows_and_stays_within_the_english_line(self):
        extracted = {
            "GoText": "Go! {STRBUF}!{DONE}",
            "DoItText": "Do it! {STRBUF}!{DONE}",
            "HeyText": "Hey! It's\n{STRBUF}!{DONE}",
        }
        rows = _rows(
            ("gs.battle.GoText", "{text_start}Go! @{text_ram wMon}{text_start}!<DONE>",
             "{text_start}すすめ！　@"),
            ("gs.battle.DoItText", "{text_start}Do it! @{text_ram wMon}{text_start}!<DONE>",
             "{text_start}とびだせ！　@"),
            ("gs.battle.NickText", "{text_ram wMon}{text_start}!<DONE>",
             "{text_ram wMon}{text_start}！<DONE>"),
            ("gs.field.HeyText", "{text_start}Hey! It's<LINE>@{text_ram wBuf}{text_start}!<DONE>",
             "{text_start}¡Eh! ¡Es un<LINE>@{text_ram wBuf}{text_start}!@"),
            ("gs.field.GotText", "{text_start}Got<LINE>@{text_ram wBuf}{text_start}!<DONE>",
             "{text_start}¡Recibió<LINE>@{text_ram wBuf}{text_start}!@"),
            ("gs.field.FullText", "{text_start}But the PACK is<LINE>full…<DONE>",
             "{text_start}Pero el SACO<LINE>no cabe más…<DONE>"),
        )
        policies = {"GoText": "exact", "DoItText": "exact", "HeyText": "exact"}
        catalog, _report = join_rom_text(extracted, policies, rows, "ja-Hrkt", "gs.", SCOPE)
        self.assertEqual(catalog["GoText"], "すすめ！　{STRBUF}！{DONE}")
        self.assertEqual(catalog["DoItText"], "とびだせ！　{STRBUF}！{DONE}")
        self.assertEqual(catalog["HeyText"], "¡Eh! ¡Es un\n{STRBUF}!{DONE}")

    def test_a_cart_string_never_runs_on(self):
        extracted = {"EnemyText": "Enemy "}
        rows = _rows(
            ("gs.text.EnemyText", "Enemy @", "Feind @"),
            ("gs.text.NextText", "{text_start}Next.<DONE>", "{text_start}Weiter.<DONE>"),
        )
        catalog, _report = join_rom_text(extracted, {"EnemyText": "lines"}, rows, "de", "gs.", SCOPE)
        self.assertEqual(catalog, {"EnemyText": "Feind "})

    def test_an_affix_keeps_its_side_of_the_name(self):
        # The engine prints "Enemy " .. name: a cart that prints the
        # qualifier after the name cannot be printed in that order.
        extracted = {"EnemyText": "Enemy ", "DrawText": "  DRAW"}
        rows = _rows(("gs.text.EnemyText", "Enemy @", " ennemi@"),
                     ("gs.link.DrawText", "  DRAW@", "PARTIE NULLE@"))
        catalog, report = join_rom_text(extracted, {"EnemyText": "lines", "DrawText": "lines"},
                                        rows, "fr", "gs.", SCOPE)
        self.assertEqual(catalog, {"DrawText": "PARTIE NULLE"})
        self.assertEqual(report["details"]["EnemyText"], "affix_mismatch")

    def test_a_string_the_engine_concatenates_keeps_the_english_side(self):
        # "Got " .. name: a Korean postposition with no space would print
        # before the name; a German compound hyphen or a Japanese particle
        # leaves the name its side.
        extracted = {"GotText": "Got ", "RivalText": "RIVAL's ", "PCText": "'s PC", "OnText": "ON "}
        policies = {"GotText": "lines", "RivalText": "lines", "PCText": "lines", "OnText": "lines"}
        rows = _rows(("gs.pc.GotText", "Got @", "를(을) 얻었다!@"),
                     ("gs.naming.RivalText", "RIVAL's @", "WIDERSACHER-@"),
                     ("gs.pc.PCText", "'s PC@", "の　きかい@"),
                     ("gs.options.OnText", "ON @", "OUI@"))
        catalog, report = join_rom_text(extracted, policies, rows, "ko", "gs.", SCOPE,
                                        joined={"GotText", "RivalText", "PCText"})
        self.assertEqual(catalog, {"RivalText": "WIDERSACHER-", "PCText": "の　きかい", "OnText": "OUI"})
        self.assertEqual(report["details"]["GotText"], "affix_mismatch")

    def test_a_piece_the_engine_joins_keeps_its_separators(self):
        # "\nused " .. move name: the break the row ends on separates the
        # move; a row with no separator would glue it to the next piece.
        extracted = {"UsedText": "\nused ", "GoText": "Go! "}
        rows = _rows(("gs.battle.UsedText", "<LINE>used @", "<LINE>emploie<CONT>@"),
                     ("c.battle.GoText", "Go! @", "¡Vamos,@"))
        catalog, report = join_rom_text(extracted, {"UsedText": "exact", "GoText": "exact"}, rows,
                                        "fr", "", SCOPE, joined={"UsedText", "GoText"})
        self.assertEqual(catalog, {"UsedText": "\nemploie\v"})
        self.assertEqual(report["details"]["GoText"], "affix_mismatch")

    def test_a_row_that_breaks_its_last_word_is_not_a_whole_line(self):
        extracted = {"PlayerText": "Player"}
        rows = _rows(("y.diploma.PlayerText", "Player@", "Vielen Gruß-@"))
        catalog, report = join_rom_text(extracted, {"PlayerText": "lines"}, rows, "de", "y.", SCOPE)
        self.assertEqual((catalog, report["details"]["PlayerText"]), ({}, "layout_mismatch"))

    def test_joined_labels_follow_concatenations_and_their_locals(self):
        with tempfile.TemporaryDirectory() as tmp:
            ui = Path(tmp) / "src" / "ui"
            ui.mkdir(parents=True)
            (ui / "Box.lua").write_text(
                'local GOT = "GotText"\n'
                'local OPTIONS = "OnText"\n'
                'say(self:rom(GOT) .. name .. "!")\n'
                'say(rom("EnemyText") .. name) -- "CommentText" .. x\n'
                'draw(rom(OPTIONS))\n'
                'title = (rom("YourText")\n'
                '  .. rom("NameText"))\n',
                encoding="utf-8",
            )
            joined = joined_labels(
                tmp, {"GotText", "OnText", "EnemyText", "CommentText", "YourText", "NameText"},
            )
        self.assertEqual(joined, {"GotText", "EnemyText", "YourText", "NameText"})

    def test_without_a_corpus_every_label_keeps_its_english(self):
        catalog, report = join_rom_text({"OkText": "OK!"}, {"OkText": "named"}, None, "ko", "c.", SCOPE)
        self.assertEqual(catalog, {})
        self.assertEqual((report["translated"], report["total"], report["shipped"]), (0, 1, 0))
        self.assertEqual(report["unmatched"], ["OkText"])


class CrystalLayerTests(unittest.TestCase):
    def test_crystal_ships_its_own_lines_and_masks_gold_lines_that_do_not_fit(self):
        gold_extracted = {"GoText": "Go! {STRBUF}!{DONE}", "OkText": "OK!", "SameText": "Same",
                          "NameText": "NINTENDO64"}
        crystal_extracted = {"GoText": "Go! ", "OkText": "OK!", "SameText": "Same",
                             "NameText": "NINTENDO 64", "OwnText": "Crystal only"}
        gold = {"GoText": "Vas-y! {STRBUF}!{DONE}", "OkText": "D'accord!", "SameText": "Pareil",
                "NameText": "NINTENDO64"}
        crystal = {"OkText": "OK, d'accord!", "SameText": "Pareil", "OwnText": "Cristal seul"}
        self.assertEqual(rom_text_edition_layer(gold, gold_extracted, crystal, crystal_extracted), {
            # Crystal's own wording, and only where it differs from Gold's...
            "OkText": "OK, d'accord!", "OwnText": "Cristal seul",
            # ...and Crystal's English where Gold's line is another line.
            "GoText": "Go! ", "NameText": "NINTENDO 64",
        })

    def test_a_line_that_only_ends_differently_keeps_gold_s_translation(self):
        gold_extracted = {"CantBuyText": "You can't buy\nthat.{DONE}", "CountText": "Coins:{DONE}"}
        crystal_extracted = {"CantBuyText": "You can't buy\nthat.{PROMPT}", "CountText": "Coins:"}
        gold = {"CantBuyText": "Achat\nimpossible.{DONE}", "CountText": "Jetons:{DONE}"}
        self.assertEqual(rom_text_edition_layer(gold, gold_extracted, {}, crystal_extracted), {
            "CantBuyText": "Achat\nimpossible.{PROMPT}", "CountText": "Jetons:",
        })


class RepositoryScopeTests(unittest.TestCase):
    def test_the_repository_scope_is_valid(self):
        scope = load_rom_text_scope()
        self.assertEqual(scope.named_readers, {"src/battle/gen2/": ":romText("})
        self.assertIn("MailEntry_Uppercase", scope.excluded)
        for language, anchors in scope.anchors.items():
            for label, qid in anchors.items():
                self.assertTrue(qid.startswith("gs.") or qid.startswith("c."), (language, label))

    def test_only_labels_the_battle_alone_reads_by_name_are_named(self):
        if not (ENGINE_ROOT / "src").is_dir():
            self.skipTest("cached Gen1Recomp checkout is unavailable")
        scope = load_rom_text_scope()
        policies = rom_text_scope(
            ENGINE_ROOT, ["HungOnText", "SpiteEffectText", "StringOptions", "MonMenuOptionStrings#1",
                          "MailEntry_Uppercase#1"], scope,
        )
        self.assertEqual(policies, {"HungOnText": "named", "SpiteEffectText": "exact",
                                    "StringOptions": "lines",
                                    "MonMenuOptionStrings#1": "entry"})


if __name__ == "__main__":
    unittest.main()
