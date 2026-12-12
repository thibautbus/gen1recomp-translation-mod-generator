"""Compare the pinned gen1recomp source with a newer one: what moved away
from the text the mods translate.

Run daily by .github/workflows/engine-drift.yml on the latest release, which
turns the report into an issue.  It reads both checkouts as text (no ROM, no
corpus, no engine code executed), so it cannot see what an importer change
does to the extracted text, nor how a line fits on screen.

A ``Strings()`` key counts as translated when a release measures it (Red/Blue
eligible, Gen 2, a generation-3 scope) or an override names it: the releases
keep those scopes at or near 100 %.  New keys count only when a game prints
them: the mods leave most of the launcher's own text in English.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import sys
from typing import Iterable, Mapping

from .engine_manifest import is_gen2_path, iter_callsites
from .project import resource_root
from .strings_harvest import _literal_argument, _lua_call_arguments, _strip_lua_comments


# The importer manifests that list the cart labels a Gen 1 or Gen 2 mod keys
# its text by.  Generation 3 has no such list: its labels come from pret.
MANIFESTS = {
    "Red/Blue": "rom_manifest.json",
    "Yellow": "rom_manifest_yellow.json",
    "Gold/Silver": "rom_manifest_gold.json",
    "Crystal": "rom_manifest_crystal.json",
}
GEN3_SCOPES = (
    "config/frlg/engine_scope.json", "config/rse/engine_scope.json",
    "config/rse/emerald_engine_scope.json",
)
GAMES = ("Gen 1 and shared", "Gen 2", "Gen 3")

# Every helper that prints cart text by label: RomText(data, "L", fallback, ...),
# self:romText("L", ...), romLine(data, "L", ...), RomText.plain("L").
_LABEL_CALL_RE = re.compile(r"(?<![\w.:])((?:[A-Za-z_]\w*[.:])*(?:[Rr]omText|romLines?)(?:\.\w+)?)\s*\(")
_QUOTED_RE = re.compile(r"""["']([A-Za-z_][\w.#\[\]]*)["']""")
_TAG_RE = re.compile(r"v\d+(?:\.\d+)*")

# GitHub refuses an issue body over 65536 characters.
MAX_BODY = 60000


@dataclass
class EngineText:
    """What one gen1recomp checkout prints, read from its source."""

    strings: dict[str, set[str]] = field(default_factory=dict)  # Strings() key -> files
    callsites: list[dict] = field(default_factory=list)
    labels: dict[str, set[str]] = field(default_factory=dict)   # edition -> cart labels
    reads: dict[str, set[str]] = field(default_factory=dict)    # label -> files that print it
    fills: dict[str, set[str]] = field(default_factory=dict)    # label -> values its calls pass
    quoted: set[str] = field(default_factory=set)               # every quoted identifier


def game_of(path: str) -> str:
    parts = Path(path).parts
    if "gen2" in parts:
        return GAMES[1]
    if "game3" in parts or "gba" in parts:
        return GAMES[2]
    return GAMES[0]


def _fill(callee: str, arguments: list[str]) -> str:
    """What a call passes after its label: a value count, or named values."""
    if callee.rsplit(".", 1)[-1].rsplit(":", 1)[-1] == "RomText":
        arguments = arguments[1:]  # the English fallback
    while arguments and arguments[-1] == "nil":
        arguments = arguments[:-1]
    if len(arguments) == 1 and arguments[0].startswith("{"):
        return "named"
    return "..." if "..." in arguments else str(len(arguments))


def read_engine_text(checkout: str | Path) -> EngineText:
    root = Path(checkout)
    result = EngineText(callsites=iter_callsites(root))
    for row in result.callsites:
        if isinstance(row.get("source"), str) and row["source"]:
            result.strings.setdefault(row["source"], set()).add(f"src/{row['path']}")
    for edition, name in MANIFESTS.items():
        path = root / "tools" / name
        if not path.is_file():
            raise FileNotFoundError(f"gen1recomp checkout has no tools/{name}")
        text = json.loads(path.read_text(encoding="utf-8")).get("text", {})
        result.labels[edition] = set(text.get("labels", ())) | set(text.get("strings", ()))
    for path in sorted((root / "src").rglob("*.lua")):
        raw = path.read_text(encoding="utf-8", errors="replace")
        cleaned = _strip_lua_comments(raw)
        relative = path.relative_to(root).as_posix()
        result.quoted.update(
            match.group(1) for match in _QUOTED_RE.finditer(raw)
            if cleaned[match.start()] == raw[match.start()]
        )
        for match in _LABEL_CALL_RE.finditer(cleaned):
            parsed = _lua_call_arguments(raw, cleaned, match.end())
            if parsed is None or re.search(r"\bfunction\s+$", cleaned[:match.start()][-16:]):
                continue
            spans = parsed[0]
            # The label comes first, or second after the dataset.
            for index, span in enumerate(spans[:2]):
                label = _literal_argument(raw, cleaned, span)
                if label is not None:
                    break
            else:
                continue
            rest = [raw[start:end].strip() for start, end in spans[index + 1:]]
            result.reads.setdefault(label, set()).add(relative)
            if game_of(relative) != GAMES[2]:
                result.fills.setdefault(label, set()).add(_fill(match.group(1), rest))
    return result


def game_keys(engine: EngineText) -> set[str]:
    """The ``Strings()`` keys a game prints, by the scopes the releases measure."""
    from ..rby.engine_scope import classify_catalog

    keys = {
        key for key, info in classify_catalog(engine.strings, engine.callsites).items()
        if info["eligibility"] == "eligible"
    }
    return keys & set(engine.strings) | {
        key for key, paths in engine.strings.items()
        if any(is_gen2_path(path) or game_of(path) == GAMES[2] for path in paths)
    }


def translated_keys(pinned: EngineText, root: str | Path | None = None) -> set[str]:
    """The pinned ``Strings()`` keys the mods translate (see the module docstring)."""
    root = Path(root or resource_root())
    keys = {key for key, paths in pinned.strings.items() if any(map(is_gen2_path, paths))}
    keys |= {key for key in game_keys(pinned) if any(game_of(p) != GAMES[2] for p in pinned.strings[key])}
    for name in GEN3_SCOPES:
        keys |= set(json.loads((root / name).read_text(encoding="utf-8"))["keys"])
    for path in (root / "overrides").glob("*/*/*engine.json"):
        keys |= set(json.loads(path.read_text(encoding="utf-8"))["entries"])
    return keys & set(pinned.strings)


@dataclass
class Drift:
    lost_strings: dict[str, set[str]]        # translated key -> files that printed it
    lost_labels: dict[str, set[str]]         # edition -> labels the importer dropped
    lost_reads: dict[str, set[str]]          # label -> files that printed it
    changed_fills: dict[str, tuple[set[str], set[str]]]
    other_lost_strings: int
    new_strings: dict[str, set[str]]         # key a game prints -> files
    new_labels: dict[str, set[str]]
    other_new_strings: int = 0

    @property
    def breaks(self) -> bool:
        return bool(self.lost_strings or any(self.lost_labels.values())
                    or self.lost_reads or self.changed_fills)

    @property
    def status(self) -> str:
        if self.breaks:
            return "action"
        return "info" if self.new_strings or any(self.new_labels.values()) else "none"


def compare(pinned: EngineText, latest: EngineText, translated: Iterable[str]) -> Drift:
    lost = set(pinned.strings) - set(latest.strings)
    ours = lost & set(translated)
    known = set().union(*pinned.labels.values())
    changed = {}
    for label, after in latest.fills.items():
        before = pinned.fills.get(label)
        if before is None:
            # A cart line the engine now fills itself: its translation was not
            # checked against the values the engine passes.
            if label in known and label not in pinned.quoted and after - {"0"}:
                changed[label] = (set(), after)
        elif after - before:
            changed[label] = (before, after)
    new = set(latest.strings) - set(pinned.strings)
    printed = new & game_keys(latest)
    return Drift(
        lost_strings={key: pinned.strings[key] for key in ours},
        lost_labels={name: labels - latest.labels.get(name, set())
                     for name, labels in pinned.labels.items()},
        lost_reads={label: paths for label, paths in pinned.reads.items()
                    if label not in latest.quoted},
        changed_fills=changed,
        other_lost_strings=len(lost - ours),
        new_strings={key: latest.strings[key] for key in printed},
        other_new_strings=len(new - printed),
        new_labels={name: labels - pinned.labels.get(name, set())
                    for name, labels in latest.labels.items()},
    )


def _count(number: int, one: str, many: str) -> str:
    return f"{number} {one if number == 1 else many}"


def _by_game(entries: Mapping[str, set[str]]) -> str:
    count = Counter(game for paths in entries.values() for game in {game_of(p) for p in paths})
    return ", ".join(f"{game}: {count[game]}" for game in GAMES if count[game])


def _details(title: str, lines: list[str], limit: int) -> list[str]:
    """A folded list.  Engine text stays in a code block: it is not ours, so
    it must neither format the issue nor mention anyone."""
    shown, size = [], 0
    for line in lines:
        line = line.replace("~", "\\u007e")
        size += len(line) + 1
        if size > limit:
            break
        shown.append(line)
    if len(shown) < len(lines):
        shown.append(f"... and {len(lines) - len(shown)} more")
    return [f"<details><summary>{title}</summary>", "", "~~~text", *shown, "~~~", "", "</details>", ""]


def _quoted(entries: Mapping[str, set[str]]) -> list[str]:
    rows = sorted((min(paths), key) for key, paths in entries.items())
    return [f"{path}: {json.dumps(key, ensure_ascii=False)}" for path, key in rows]


def _editions(labels: Mapping[str, set[str]]) -> list[str]:
    return [f"{name}: {label}" for name, values in labels.items() for label in sorted(values)]


def render(drift: Drift, pinned: str, tag: str) -> tuple[str, str]:
    """(issue title, issue body) in Markdown."""
    lost_labels, new_labels = _editions(drift.lost_labels), _editions(drift.new_labels)
    if drift.breaks:
        title = f"gen1recomp {tag}: translated text moved"
        intro = (f"gen1recomp {tag} no longer prints some of the text the mods translate the way "
                 f"the pinned revision does: with the current mods it can read English.")
        if drift.changed_fills:
            intro += (" Lines that receive other values can also print them in the wrong place, or "
                      "stop the game when their number no longer fits.")
    else:
        title = f"gen1recomp {tag}: new text to translate"
        intro = f"gen1recomp {tag} adds text and moves nothing the mods translate."
    lines = [intro, "", f"Compared with the pinned revision `{pinned}`.", ""]
    sections: list[tuple[str, list[str]]] = []

    def section(summary: str, title_: str, rows: list[str]) -> None:
        if rows:
            lines.append(f"- {summary}")
            sections.append((title_, rows))

    section(f"**{_count(len(drift.lost_strings), 'translated `Strings()` key is', 'translated `Strings()` keys are')} gone** "
            f"({_by_game(drift.lost_strings)})",
            "Translated keys that are gone", _quoted(drift.lost_strings))
    if drift.lost_strings:
        files = Counter(path for paths in drift.lost_strings.values() for path in paths)
        top = ", ".join(f"`{path}` ({count})" for path, count in files.most_common(5))
        lines.append(f"  - most affected files: {top}")
    section(f"**{_count(len(lost_labels), 'cart label is', 'cart labels are')} no longer extracted**",
            "Cart labels that are gone", lost_labels)
    section(f"**{_count(len(drift.lost_reads), 'cart label is', 'cart labels are')} no longer printed by name** "
            f"({_by_game(drift.lost_reads)})",
            "Cart labels no longer printed by name", _quoted(drift.lost_reads))
    section(f"**{_count(len(drift.changed_fills), 'cart line receives', 'cart lines receive')} different values**",
            "Cart lines that receive different values (values before -> after)",
            [f"{label}: {'/'.join(sorted(before)) or 'not filled by the engine'} -> {'/'.join(sorted(after))}"
             for label, (before, after) in sorted(drift.changed_fills.items())])
    section(f"{_count(len(drift.new_strings), 'new `Strings()` key', 'new `Strings()` keys')} "
            f"({_by_game(drift.new_strings)})",
            "New keys", _quoted(drift.new_strings))
    section(_count(len(new_labels), "new cart label", "new cart labels"), "New cart labels", new_labels)
    if drift.other_lost_strings:
        lines.append(f"- other keys gone, which the mods do not translate: {drift.other_lost_strings}")
    if drift.other_new_strings:
        lines.append(f"- other new keys, which no game prints: {drift.other_new_strings}")
    lines.append("")
    budget = (MAX_BODY - 4000) // max(1, len(sections))
    for title_, rows in sections:
        lines += _details(title_, rows, budget)
    lines += ["This report reads the engine's source only: a change in the ROM extraction or in the "
              "layout of a screen does not show here.", ""]
    return title, "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--pinned", required=True, type=Path, help="checkout of the pinned revision")
    parser.add_argument("--latest", required=True, type=Path, help="checkout to compare it with")
    parser.add_argument("--pinned-name", required=True, help="how the report names the pinned revision")
    parser.add_argument("--tag", required=True, help="release tag of --latest")
    parser.add_argument("--output", required=True, type=Path, help="where to write the issue body")
    args = parser.parse_args(argv)
    if not _TAG_RE.fullmatch(args.tag):
        parser.error(f"not a release tag: {args.tag!r}")
    pinned, latest = read_engine_text(args.pinned), read_engine_text(args.latest)
    drift = compare(pinned, latest, translated_keys(pinned))
    title, body = render(drift, args.pinned_name, args.tag)
    args.output.write_text(body, encoding="utf-8")
    json.dump({"status": drift.status, "title": title}, sys.stdout)
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
