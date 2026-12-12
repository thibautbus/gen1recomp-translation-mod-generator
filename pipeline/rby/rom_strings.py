"""Gen 1 cart strings the engine reads by label beside the dialogue.

Since gen1recomp v0.4.6 the Gen 1 importer (src/import/RomExtractor.lua
extractText) adds about forty cart strings to data.text next to the
manifest's dialogue labels: the battle and Safari menus, the stat box, the
PC names, the naming-screen titles, the link results, Yellow's diploma and
printer labels.  The engine prints them through RomText instead of a
`Strings()` literal, so a translation overrides them like the dialogue, with
`mod.content.text:override(label, value)`.

The repository's Gen 1 extraction (tools/build_rom_data.py) only writes the
manifest labels, so tools/rby/extract_strings.lua runs the engine's own Lua
extractor to list these strings and their English; each joins the corpus
row of the same name with the Gen 2 rom_text rules (pipeline.gsc.rom_text):
the row's English must be the cart's, a multi-line string keeps its line
count, an affix keeps its side, and ``Label.k`` is entry k of a table.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import tempfile
from typing import Callable, Iterable, Mapping

from ..gsc.rom_text import join_rom_text, load_rom_text_scope, parse_rom_text_catalog
from ..shared.project import resource_root, which_luajit
from ..shared.subprocess_run import run_streamed


MANIFESTS = {
    "red": "rom_manifest.json",
    "blue": "rom_manifest_blue.json",
    "yellow": "rom_manifest_yellow.json",
}
_ENDED_RE = re.compile(r"\{(?:PROMPT|DONE)\}$")
_ENTRY_RE = re.compile(r"^(.+)\.(\d+)$")
ROM_STRINGS_SCHEMA = "gen1recomp-translation-mods/rby-rom-strings"
# The marks a whole naming-screen title ends with.
_CLOSING_MARKS = ("?", "？")


def load_compositions(path: str | Path | None = None) -> list[dict]:
    path = Path(path or resource_root() / "config" / "rby" / "rom_strings.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema") != ROM_STRINGS_SCHEMA or data.get("version") != 1:
        raise ValueError("unsupported Gen 1 cart strings config")
    compositions = data.get("compositions")
    if not isinstance(compositions, list):
        raise ValueError("Gen 1 cart strings config requires a compositions list")
    for row in compositions:
        if (not isinstance(row, dict) or not isinstance(row.get("suffix"), str)
                or not isinstance(row.get("prefixes"), list) or not row["prefixes"]
                or not all(isinstance(prefix, str) for prefix in row["prefixes"])
                or not isinstance(row.get("why"), str) or not row["why"]):
            raise ValueError(f"invalid Gen 1 cart strings composition {row!r}")
    return compositions


def compose(catalog: dict[str, str], compositions: Iterable[Mapping]) -> dict[str, str]:
    """Split whole titles where the engine prints a prefix and a suffix.

    When every prefix's translation is a whole title closed by the same
    mark as the suffix's ("VOTRE NOM?", "NOM DU RIVAL?" and "NOM?"), the
    prefixes lose that mark and the suffix becomes the mark alone, so the
    engine's prefix .. suffix prints each title once.
    """
    result = dict(catalog)
    for row in compositions:
        suffix = catalog.get(row["suffix"])
        prefixes = [catalog.get(prefix) for prefix in row["prefixes"]]
        if not suffix or not all(prefixes) or not all(
                prefix.endswith(suffix[-1:]) for prefix in prefixes):
            if _whole_titles(catalog, row):
                # A whole title the engine would print before a suffix:
                # the composition keeps the English pieces instead.
                for name in (row["suffix"], *row["prefixes"]):
                    result.pop(name, None)
            continue
        mark = suffix[-1:]
        if mark in _CLOSING_MARKS and all(prefix.endswith(mark) for prefix in prefixes):
            for name, prefix in zip(row["prefixes"], prefixes):
                result[name] = prefix[:-1]
            result[row["suffix"]] = mark
    return result


def _whole_titles(catalog: Mapping[str, str], row: Mapping) -> bool:
    """Whether a prefix translation is a whole title (closes on "?")."""
    return any((catalog.get(prefix) or "")[-1:] in _CLOSING_MARKS for prefix in row["prefixes"])


_SLOT_RE = re.compile(r"\{(?!DONE\}|PROMPT\})[^{}]*\}")
_VALUE_SLOT_RE = re.compile(r"\{(?:USER|TARGET|RAM:[^{}]*|NUM:[^{}]*|BCD:[^{}]*)\}")
_QUOTED_RE = re.compile(r"""["']([A-Za-z_][\w.#]*)["']""")


def engine_text_reads(engine_root: str | Path, labels: Iterable[str]) -> frozenset[str]:
    """The cart labels the Gen 1 engine names in its own code.

    The engine reads them through RomText (src/core/RomText.lua), often
    through a variable or a table (CURE_TEXT[itemId], a hurt-by-status
    helper), so any quoted occurrence of a label under src/ counts.
    """
    labels = set(labels)
    found: set[str] = set()
    for path in sorted((Path(engine_root) / "src").rglob("*.lua")):
        if {"gen2", "game3"} & set(path.parts):
            continue
        found.update(
            match.group(1)
            for match in _QUOTED_RE.finditer(path.read_text(encoding="utf-8"))
            if match.group(1) in labels
        )
    return frozenset(found)


def _value_slots(text: str) -> list[str]:
    return [re.sub(r"\s+", "", slot) for slot in _SLOT_RE.findall(text)
            if _VALUE_SLOT_RE.fullmatch(slot)]


def _all_slots(text: str) -> list[str]:
    return [re.sub(r"\s+", "", slot) for slot in _SLOT_RE.findall(text)]


def guard_slots(
    catalog: Mapping[str, str],
    english: Mapping[str, str],
    referenced: Iterable[str],
) -> tuple[dict[str, str], dict[str, str]]:
    """Drop the translations RomText would fill wrongly or refuse.

    RomText fills a line's slots in the order its caller passes the values
    and raises when their count does not fit, so every line keeps the
    English value slots ({USER}, {TARGET}, {RAM:...}, {NUM:...}) in order,
    and a line the engine names in its code keeps every slot ({PLAYER},
    {RIVAL} and the layout codes count when a caller passes values for
    them).  Returns (kept, dropped), dropped mapping each label to
    "slots_mismatch".
    """
    referenced = set(referenced)
    kept: dict[str, str] = {}
    dropped: dict[str, str] = {}
    for label, value in catalog.items():
        source = english.get(label)
        slots = _all_slots if label in referenced else _value_slots
        if source is None or slots(value) == slots(source):
            kept[label] = value
        else:
            dropped[label] = "slots_mismatch"
    return kept, dropped


def extract_rom_strings(
    version: str, rom: str | Path, gen1recomp: str | Path,
    log_fn: Callable[[str], None] | None = None,
) -> dict[str, str]:
    """{label: English} of the cart strings the engine adds to data.text."""
    luajit = which_luajit()
    if luajit is None:
        raise RuntimeError("LuaJIT is required to read the Gen 1 cart strings; see MODKIT_LUAJIT")
    script = resource_root() / "tools" / "rby" / "extract_strings.lua"
    with tempfile.TemporaryDirectory(prefix="rby-rom-strings-") as tmp:
        out = Path(tmp) / "rom_strings.tsv"
        run_streamed(
            [luajit, str(script), str(Path(gen1recomp).resolve()), str(Path(rom).resolve()),
             MANIFESTS[version], str(out)],
            log_fn=log_fn,
        )
        return parse_rom_text_catalog(out)


def _policy(label: str, english: str) -> tuple[str, str]:
    """(label as the join reads it, policy) for one cart string."""
    match = _ENTRY_RE.match(label)
    if match:
        return f"{match.group(1)}#{match.group(2)}", "entry"
    return label, "exact" if _ENDED_RE.search(english) else "lines"


def join_rom_strings(
    extracted: Mapping[str, str],
    corpus_rows: Iterable[tuple[str, str, str]] | None,
    language: str,
    qid_prefix: str,
    compositions: Iterable[Mapping] | None = None,
    joined: Iterable[str] = (),
) -> tuple[dict[str, str], dict]:
    """Translate the cart strings from the corpus rows of the same name.

    ``joined`` names the strings the engine concatenates to a name
    (pipeline.gsc.rom_text.joined_labels): they keep the English affix side.
    """
    joined = frozenset(joined)
    keyed: dict[str, str] = {}
    english: dict[str, str] = {}
    policies: dict[str, str] = {}
    for label, text in extracted.items():
        key, policy = _policy(label, text)
        keyed[key] = label
        english[key] = text
        policies[key] = policy
    catalog, report = join_rom_text(
        english, policies, corpus_rows, language, qid_prefix, load_rom_text_scope(),
        joined={key for key, label in keyed.items() if label in joined},
    )
    report["details"] = {keyed[key]: detail for key, detail in report["details"].items()}
    report["unmatched"] = sorted(keyed[key] for key in report["unmatched"])
    catalog = compose({keyed[key]: value for key, value in catalog.items()},
                      load_compositions() if compositions is None else compositions)
    return catalog, report
