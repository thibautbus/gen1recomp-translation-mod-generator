import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from pipeline.shared import engine_drift
from pipeline.shared.engine_drift import compare, game_of, read_engine_text, render


def checkout(root: Path, files: dict[str, str], labels=("HelloText", "ByeText")) -> Path:
    (root / ".git").mkdir(parents=True)
    (root / "tools").mkdir()
    for name in engine_drift.MANIFESTS.values():
        (root / "tools" / name).write_text(
            json.dumps({"text": {"labels": list(labels), "strings": {}}}), encoding="utf-8")
    for name, source in files.items():
        path = root / "src" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    return root


class EngineDriftTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def drift(self, before, after, translated=(), labels_before=("HelloText", "ByeText"),
              labels_after=("HelloText", "ByeText")):
        pinned = read_engine_text(checkout(self.root / "pinned", before, labels_before))
        latest = read_engine_text(checkout(self.root / "latest", after, labels_after))
        return compare(pinned, latest, translated)

    def test_the_same_source_reports_nothing(self):
        files = {"ui/Menu.lua": 'Strings("OPEN")\nromLine(data, "HelloText", name)\n'}
        drift = self.drift(files, files, {"OPEN"})
        self.assertEqual((drift.status, drift.breaks), ("none", False))

    def test_a_translated_key_that_leaves_strings_needs_action(self):
        drift = self.drift(
            {"ui/gen2/Pack.lua": 'Strings("OPEN")\n', "ui/Launcher.lua": 'Strings("UPDATE")\n'},
            {"ui/gen2/Pack.lua": 'RomText(data, "HelloText", nil)\n'},
            {"OPEN"},
        )
        self.assertEqual(drift.status, "action")
        self.assertEqual(drift.lost_strings, {"OPEN": {"src/ui/gen2/Pack.lua"}})
        # A key no mod translates is only counted.
        self.assertEqual(drift.other_lost_strings, 1)

    def test_losing_only_untranslated_keys_is_not_an_alert(self):
        drift = self.drift({"ui/Launcher.lua": 'Strings("UPDATE")\n'}, {"ui/Launcher.lua": ""})
        self.assertEqual(drift.status, "none")

    def test_new_text_alone_is_information(self):
        drift = self.drift({"ui/Menu.lua": ""}, {"ui/gen2/Menu.lua": 'Strings("NEW")\n'},
                           labels_after=("HelloText", "ByeText", "ThirdText"))
        self.assertEqual(drift.status, "info")
        self.assertEqual(set(drift.new_strings), {"NEW"})
        self.assertEqual(drift.new_labels["Crystal"], {"ThirdText"})

    def test_new_launcher_text_is_only_counted(self):
        drift = self.drift({"ui/Menu.lua": ""}, {"import/LauncherView.lua": 'Strings("NEW")\n'})
        self.assertEqual((drift.status, drift.new_strings, drift.other_new_strings), ("none", {}, 1))

    def test_a_label_the_importer_drops_needs_action(self):
        drift = self.drift({"ui/Menu.lua": ""}, {"ui/Menu.lua": ""}, labels_after=("HelloText",))
        self.assertEqual(drift.lost_labels["Gold/Silver"], {"ByeText"})
        self.assertEqual(drift.status, "action")

    def test_a_label_still_named_through_a_table_is_still_printed(self):
        before = {"ui/game3/a.lua": 'RomText.plain("gText_Kept")\nRomText.plain("gText_Gone")\n'}
        after = {"ui/game3/a.lua": 'local T = { "gText_Kept" } -- "gText_Gone"\n'}
        self.assertEqual(self.drift(before, after).lost_reads, {"gText_Gone": {"src/ui/game3/a.lua"}})

    def test_a_line_filled_with_other_values_needs_action(self):
        drift = self.drift(
            {"battle/B.lua": 'self:romLine("HelloText", name)\n'},
            {"battle/B.lua": 'self:romLine("HelloText", name, item)\nromLine(data, "ByeText", name)\n'},
        )
        self.assertEqual(drift.changed_fills, {"HelloText": ({"1"}, {"2"}), "ByeText": (set(), {"1"})})

    def test_the_fallback_and_trailing_nils_are_not_values(self):
        drift = self.drift(
            {"battle/B.lua": 'RomText(data, "HelloText", "Hi %s", name)\nromLine(data, "ByeText")\n'},
            {"battle/B.lua": 'romLine(data, "HelloText", name)\nself:romText("ByeText", nil, nil)\n'},
            {"Hi %s"},
        )
        self.assertEqual(drift.changed_fills, {})

    def test_named_values_are_told_apart_from_positional_ones(self):
        drift = self.drift({"battle/B.lua": 'romLine(data, "HelloText", { USER = name })\n'},
                           {"battle/B.lua": 'romLine(data, "HelloText", name)\n'})
        self.assertEqual(drift.changed_fills, {"HelloText": ({"named"}, {"1"})})

    def test_the_report_keeps_engine_text_in_code_blocks_and_under_the_limit(self):
        lines = "".join(f'Strings("@someone ~~~ <b>{n}</b> {"x" * 80}")\n' for n in range(2000))
        drift = self.drift({"ui/gen2/Pack.lua": lines}, {"ui/gen2/Pack.lua": ""},
                           translated=read_engine_text(checkout(self.root / "again", {"a.lua": lines})).strings)
        title, body = render(drift, "f857204b", "v9.9.9")
        self.assertEqual(title, "gen1recomp v9.9.9: translated text moved")
        self.assertLessEqual(len(body), engine_drift.MAX_BODY)
        self.assertIn("2000 translated", body)
        self.assertRegex(body, r"\.\.\. and \d+ more")
        outside = "".join(body.split("~~~")[0::2])
        self.assertNotIn("@someone", outside)
        self.assertNotIn("<b>", outside)

    def test_the_command_writes_the_issue_and_refuses_other_tags(self):
        pinned = checkout(self.root / "pinned", {"ui/Menu.lua": ""})
        latest = checkout(self.root / "latest", {"ui/gen2/Menu.lua": 'Strings("NEW")\n'})
        arguments = ["--pinned", str(pinned), "--latest", str(latest), "--pinned-name", "f857204b",
                     "--output", str(self.root / "body.md"), "--tag"]
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            self.assertEqual(engine_drift.main([*arguments, "v9.9.9"]), 0)
        self.assertEqual(json.loads(output.getvalue()),
                         {"status": "info", "title": "gen1recomp v9.9.9: new text to translate"})
        self.assertIn('src/ui/gen2/Menu.lua: "NEW"', (self.root / "body.md").read_text(encoding="utf-8"))
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            engine_drift.main([*arguments, "v1; rm"])

    def test_games_follow_the_source_tree(self):
        self.assertEqual([game_of(path) for path in (
            "src/battle/MoveEffects.lua", "src/ui/gen2/PackMenu.lua", "src/ui/game3/boot.lua")],
            ["Gen 1 and shared", "Gen 2", "Gen 3"])


if __name__ == "__main__":
    unittest.main()
