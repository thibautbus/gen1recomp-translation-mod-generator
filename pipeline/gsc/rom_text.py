"""Gen 2 engine text the runtime reads by cart label (the `rom_text` registry).

Since gen1recomp v0.4.0 the Gen 2 engine prints the cart's own text, looked
up by pokegold/pokecrystal label in data.text (src/core/RomText.lua), instead
of a `Strings()` literal: the battle messages first, then (v0.4.6) nearly
every menu, prompt and field message.  `mod.content.rom_text:override(label,
value)` is the only public route to data.text on Gen 2 (`content.text`
targets gen2Text, the script text keyed by bank:address), so a translation
ships these lines as a separate catalog.

The scope is every label of the extracted rom_text catalog
(tools/gsc/extract.lua's gs_rom_text.tsv), not only the labels the engine
code names: many readers build the label at run time
(``"DecorationNames#" .. index``, ``("MailEntry_%s#%d"):format(...)``), and
data.text is read by label only, so a translated label no screen reads is
inert.  Each label carries a policy:

``exact``
    the translation keeps the English line's {MARKERS} in the same order.
    RomText fills them positionally for most callers, and a call whose
    argument count no longer fits the line raises an error.
``named``
    every reference to the label in the engine sits on a line calling one
    of the configured named readers (``Battle:romText``), which fill
    {USER}/{TARGET}/{STRBUF}/{NUM} by name: the translation may reorder or
    drop them, or name a battler the English line does not.
``lines``
    a single cart string (manifest ``text.strings``) that readers split into
    lines (the option names, the stat box): the translation keeps the
    English line count and its markers.
``entry``
    one entry (``Label#k``) of a cart string table: joined from the k-th
    ``@``-separated piece of the label's corpus row, or the label's own
    per-entry row, and only when the row has as many pieces as the cart.

A label joins the corpus row of the same name (``gs.<file>.<label>`` on
Gold/Silver, ``c.<file>.<label>`` on Crystal; a local ``.label`` may also
be filed under its last component) only when that row's English, converted
to the engine's form, is the line the cart prints, unless the language
anchors it elsewhere in config/gsc/rom_text_scope.json.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Iterable, Mapping

from ..shared.tokens import corpus_to_engine


ROM_TEXT_SCOPE_SCHEMA = "gen1recomp-translation-mods/gs-rom-text-scope"
POLICIES = frozenset({"named", "exact", "lines", "entry"})
# Separators a piece the engine concatenates keeps at its edges.
_EDGE_SEPARATORS = (" ", "\n", "\v", "\f", "\u3000")
# Battle:romText always passes both battlers, so a `named` translation may
# name either one even where the English line does not.
NAMED_BATTLER_TOKENS = frozenset({"{USER}", "{TARGET}"})
# What RomText treats as a slot: every {...} marker but the two endings.
_MARKER_RE = re.compile(r"\{[^{}]*\}")
_ENDINGS = frozenset({"{DONE}", "{PROMPT}"})
# What the box does at the end of a line ({PROMPT}: wait for A; {DONE}: close,
# after a final paragraph break on some lines).  The translation keeps the
# English line's ending verbatim, so every reader behaves as without a mod.
_ENDING_RE = re.compile(r"[\n\v\f]*\{(?:PROMPT|DONE)\}$")
_LUA_BLOCK_COMMENT_RE = re.compile(r"--\[(=*)\[.*?\]\1\]", re.S)
_LUA_LINE_COMMENT_RE = re.compile(r"--[^\n]*")
_REFERENCE_RE = re.compile(r"\"([^\"\n]+)\"|'([^'\n]+)'|([A-Za-z_][A-Za-z0-9_]*)")
# A pret control code corpus_to_engine has no expansion for.
_UNCONVERTED_RE = re.compile(r"<[A-Z_!?#]+>|\{text_|@|\\x[0-9A-Fa-f]{2}")
# How a corpus row ends a message.
_TERMINATOR_RE = re.compile(r"<(?:PROMPT|DONE)>")
# The two Gen 2 text commands the extractor spells differently from the
# shared corpus conversion: TX_SCROLL is kept as "\r" and TX_DAY as {DAY}
# (src/import/RomExtractorGen2.lua decodeGen2Text).
_ROM_TEXT_SPELLINGS = (("<SCROLL>", "\r"), ("{text_today}", "{DAY}"))
# The control codes a cart string keeps undecoded (the two halves of the
# POKé glyph, printed by the menu font as they are).
_RAW_STRING_CODES = ("<PK>", "<MN>", "<PO>", "<KE>")


def default_scope_path() -> Path:
    return Path(__file__).resolve().parents[2] / "config" / "gsc" / "rom_text_scope.json"


@dataclass(frozen=True)
class RomTextScope:
    named_readers: dict[str, str]
    excluded: frozenset[str]
    anchors: dict[str, dict[str, str]]


def load_rom_text_scope(path: str | Path | None = None) -> RomTextScope:
    data = json.loads(Path(path or default_scope_path()).read_text(encoding="utf-8"))
    if data.get("schema") != ROM_TEXT_SCOPE_SCHEMA or data.get("version") != 2:
        raise ValueError("unsupported rom_text scope schema")
    readers = data.get("named_readers")
    if not isinstance(readers, dict) or not readers:
        raise ValueError("rom_text scope requires a non-empty named_readers object")
    named: dict[str, str] = {}
    for reader, row in readers.items():
        if (not isinstance(reader, str) or not reader.startswith("src/")
                or not isinstance(row, dict) or not isinstance(row.get("call"), str)
                or not row["call"] or not isinstance(row.get("why"), str) or not row["why"]):
            raise ValueError(f"invalid rom_text named reader {reader!r}")
        named[reader] = row["call"]
    excluded = data.get("excluded")
    if not isinstance(excluded, dict):
        raise ValueError("rom_text scope requires an excluded object")
    for label, row in excluded.items():
        if not isinstance(row, dict) or not isinstance(row.get("why"), str) or not row["why"]:
            raise ValueError(f"invalid rom_text exclusion {label!r}")
    anchors: dict[str, dict[str, str]] = {}
    for language, rows in (data.get("anchors") or {}).items():
        if not isinstance(rows, dict):
            raise ValueError(f"invalid rom_text anchors for {language!r}")
        for label, row in rows.items():
            if (not isinstance(row, dict) or not isinstance(row.get("qid"), str)
                    or not row["qid"].rsplit(".", 1)[-1]
                    or not isinstance(row.get("why"), str) or not row["why"]):
                raise ValueError(f"invalid rom_text anchor {language}/{label}")
            anchors.setdefault(language, {})[label] = row["qid"]
    return RomTextScope(named, frozenset(excluded), anchors)


def parse_rom_text_catalog(path: str | Path) -> dict[str, str]:
    """Parse ``label<TAB>escaped text`` emitted by ``tools/gsc/extract.lua``."""
    result: dict[str, str] = {}
    for line in Path(path).read_text(encoding="utf-8").split("\n"):
        line = line.rstrip("\r")
        if not line:
            continue
        fields = line.split("\t", 1)
        if len(fields) != 2 or not fields[0] or fields[0] in result:
            raise ValueError(f"malformed ROM-text catalog row: {line!r}")
        escaped = fields[1]
        out: list[str] = []
        index = 0
        while index < len(escaped):
            if escaped[index] != "\\":
                out.append(escaped[index])
                index += 1
                continue
            if index + 1 >= len(escaped) or escaped[index + 1] not in {"\\", "n", "r", "t"}:
                raise ValueError(f"invalid escape in ROM-text row for {fields[0]!r}")
            out.append({"\\": "\\", "n": "\n", "r": "\r", "t": "\t"}[escaped[index + 1]])
            index += 2
        result[fields[0]] = "".join(out)
    return result


def _checkout_root(source: Path) -> Path:
    return source.parent if source.name == "src" else source


def _string_labels(root: Path, edition: str) -> set[str]:
    """The single-entry cart strings (manifest ``text.strings``) of an edition."""
    path = root / "tools" / f"rom_manifest_{edition}.json"
    if not path.is_file():
        raise ValueError(f"the engine checkout has no {path.name}")
    strings = json.loads(path.read_text(encoding="utf-8")).get("text", {}).get("strings", {})
    return {
        label for label, ops in strings.items()
        if sum(1 for op in ops if not isinstance(op, int)) == 1
    }


def _references(root: Path) -> dict[str, list[tuple[str, str]]]:
    """{name: [(engine file, code line)]} for every quoted string or identifier."""
    found: dict[str, list[tuple[str, str]]] = {}
    for path in sorted((root / "src").rglob("*.lua")):
        relative = path.relative_to(root).as_posix()
        code = _LUA_BLOCK_COMMENT_RE.sub("", path.read_text(encoding="utf-8"))
        for line in code.split("\n"):
            line = _LUA_LINE_COMMENT_RE.sub("", line)
            for match in _REFERENCE_RE.finditer(line):
                name = match.group(1) or match.group(2) or match.group(3)
                found.setdefault(name, []).append((relative, line))
    return found


def _excluded(label: str, excluded: frozenset[str]) -> bool:
    return label.partition("#")[0] in excluded


_LOCAL_ALIAS_RE = re.compile(r'\blocal\s+([A-Za-z_]\w*)\s*=\s*"([^"]+)"')
_QUOTED_NAME_RE = re.compile(r'"([^"]+)"')


def joined_labels(source: str | Path, labels: Iterable[str]) -> frozenset[str]:
    """The labels the engine concatenates (``..``) on the line it reads them.

    A label counts when it is quoted on such a line or held in a local
    the line names (``local GOT_MON = "PCString_Got"`` ...
    ``self:rom(GOT_MON) .. name``): the engine then prints it against
    a name in the English order.
    """
    root = _checkout_root(Path(source))
    labels = set(labels)
    joined: set[str] = set()
    for path in sorted((root / "src").rglob("*.lua")):
        code = _LUA_BLOCK_COMMENT_RE.sub("", path.read_text(encoding="utf-8"))
        lines = [_LUA_LINE_COMMENT_RE.sub("", line) for line in code.split("\n")]
        aliases = {
            match.group(1): match.group(2)
            for line in lines for match in _LOCAL_ALIAS_RE.finditer(line)
            if match.group(2) in labels
        }
        for index, line in enumerate(lines):
            # A concatenation may continue on the next line ("..." .. at its start).
            following = lines[index + 1].lstrip() if index + 1 < len(lines) else ""
            if ".." not in line and not following.startswith(".."):
                continue
            joined.update(m.group(1) for m in _QUOTED_NAME_RE.finditer(line) if m.group(1) in labels)
            joined.update(label for name, label in aliases.items()
                          if re.search(rf"\b{re.escape(name)}\b", line))
    return frozenset(joined)


def rom_text_scope(
    source: str | Path, labels: Iterable[str], scope: RomTextScope | None = None,
    edition: str = "gold",
) -> dict[str, str]:
    """{label: policy} for every extracted label the scope does not exclude.

    ``source`` is the engine checkout (or its ``src`` directory); ``edition``
    names the ROM manifest whose single-entry strings get the ``lines``
    policy.  Comments are stripped before the references are read: the
    engine cites pret labels in comments.
    """
    scope = scope or load_rom_text_scope()
    root = _checkout_root(Path(source))
    labels = sorted(labels)
    strings = _string_labels(root, edition)
    references = _references(root)
    result: dict[str, str] = {}
    for label in labels:
        if _excluded(label, scope.excluded):
            continue
        if "#" in label:
            result[label] = "entry"
        elif label in strings:
            result[label] = "lines"
        else:
            sites = references.get(label, [])
            named = bool(sites) and all(
                any(path.startswith(reader) and call in line
                    for reader, call in scope.named_readers.items())
                for path, line in sites
            )
            result[label] = "named" if named else "exact"
    return result


def _split_ending(text: str) -> tuple[str, str]:
    match = _ENDING_RE.search(text)
    if not match:
        return text, ""
    return text[:match.start()], match.group(0)


def _slots(text: str) -> list[str]:
    return [token for token in _MARKER_RE.findall(text) if token not in _ENDINGS]


def _slots_fit(source: str, target: str, policy: str) -> bool:
    source_slots, target_slots = _slots(source), _slots(target)
    if policy == "named":
        return set(target_slots) <= set(source_slots) | NAMED_BATTLER_TOKENS
    return source_slots == target_slots


def _convert(text: str) -> str:
    for token, value in _ROM_TEXT_SPELLINGS:
        text = text.replace(token, value)
    return corpus_to_engine(text, bare_dynamic_tokens=True)


def _convert_entry(piece: str, english: str) -> str:
    """A string-table piece in the engine's form: decoded like a line, but
    keeping the glyph codes the cart's own English entry keeps."""
    kept: list[str] = [code for code in _RAW_STRING_CODES if code in english]
    for index, code in enumerate(kept):
        piece = piece.replace(code, f"\x00{index}\x00")
    piece = _convert(piece)
    for index, code in enumerate(kept):
        piece = piece.replace(f"\x00{index}\x00", code)
    return piece


def _affix_side(text: str) -> str | None:
    """Which side of a name a cart string attaches to, if it is an affix.

    The engine always joins it on the English side ("Enemy " .. name,
    name .. "'s PC"); a language whose cart attaches it on the other side
    (" ennemi", "PC DE ") cannot be printed in that order.
    """
    # One space or an apostrophe: a wider margin is layout padding.
    before = text[:1] == "'" or (text[:1] == " " and text[1:2] != " ")
    after = text[-1:] == " " and text[-2:-1] != " " and text[:1] != " "
    if before and not after:
        return "suffix"
    if after and not before:
        return "prefix"
    return None


def _joins_on(value: str) -> str | None:
    """The side a translated affix leaves open for the name.

    Besides a space: a trailing hyphen or ideographic space keeps a prefix
    open ("GEGNER-" .. "NAME?"), and a Japanese or Korean particle opens a
    suffix by itself ("の　パソコン").
    """
    side = _affix_side(value)
    if side:
        return side
    if value[-1:] in ("-", "\u3000") and value[:1] != " ":
        return "prefix"
    if value[:1] >= "\u3000":
        return "suffix"
    return None


def _affix_fits(source_body: str, value: str, joined: bool) -> bool:
    side = _affix_side(source_body)
    if not side:
        return True
    # A possessive ("'s PC", "'s Hi-Score") always follows the name, and a
    # string the engine concatenates is printed in the English order; any
    # other margin space may be layout padding, so only a contrary side counts.
    if joined or source_body.startswith("'"):
        return _joins_on(value) == side
    return _affix_side(value) in (None, side)


def _without_kept_codes(value: str, english: str) -> str:
    for code in _RAW_STRING_CODES:
        if code in english:
            value = value.replace(code, "")
    return value


def _run_on(target: str, qid: str, ordered: list[tuple[str, str, str]],
            position: Mapping[str, int]) -> str:
    """A row with no end of message runs on into the next row of its file.

    The Japanese carts print some battle lines as a "しかし　" (but) row
    with no prompt, which the cart's text runs straight into the row after
    it (AttackMissedText into AttackMissed2Text, ButItFailedText into
    ItFailedText): the line it shows is the two rows together.  Only a row
    whose English ends the message runs on: a cart string ends at its "@".
    Rows that stop short like it are its siblings, joined to the same tail
    by the battle code ("ゆけっ！", "いってこい！"… then the nickname row;
    "もういい！", "いいぞ！"… then "もどれ！"): the run skips them.  The
    row it ends on must be part of the English line; otherwise the row is a
    whole line of its own ("¡Oye! ¡Mira qué {STRBUF}!") and stays alone.
    """
    file = qid.rsplit(".", 1)[0]
    index = position[qid]
    if not target.endswith("@") or _TERMINATOR_RE.search(target):
        return target
    while index + 1 < len(ordered):
        index += 1
        following = ordered[index]
        if following[0].rsplit(".", 1)[0] != file:
            break
        if following[2].endswith("@") and not _TERMINATOR_RE.search(following[2]):
            continue
        if _flat(following[1]) not in _flat(ordered[position[qid]][1]):
            break
        return target.rstrip("@") + following[2].removeprefix("{text_start}")
    return target


def _flat(row: str) -> str:
    """A corpus row's words, for comparing a line with a piece of it."""
    row = re.sub(r"\{text_start\}|<(?:LINE|CONT|PARA|SCROLL)>", " ", row)
    return " ".join(row.split()).casefold()


def _pieces(row: str) -> list[str]:
    """A string-table row's entries: its ``@``-terminated pieces."""
    pieces = row.split("@")
    if pieces and pieces[-1] == "":
        pieces.pop()
    return pieces


class _Corpus:
    def __init__(self, rows: Iterable[tuple[str, str, str]], qid_prefix: str):
        self.ordered = [row for row in rows if row[0].startswith(qid_prefix)]
        self.position: dict[str, int] = {}
        self.by_label: dict[str, list[int]] = {}
        self.by_tail: dict[str, list[int]] = {}
        for index, row in enumerate(self.ordered):
            self.position[row[0]] = index
            parts = row[0].split(".", 2)
            label = parts[2] if len(parts) == 3 else parts[-1]
            self.by_label.setdefault(label, []).append(index)
            self.by_tail.setdefault(label.rsplit(".", 1)[-1], []).append(index)

    def named(self, label: str) -> list[int]:
        bare = label.lstrip("_")
        return (self.by_label.get(label) or self.by_label.get(bare)
                or self.by_tail.get(bare.rsplit(".", 1)[-1]) or [])

    def exact(self, label: str) -> list[int]:
        return self.by_label.get(label) or self.by_label.get(label.lstrip("_")) or []


def _same_line(english_row: str, source_body: str) -> bool:
    converted = _convert(english_row)
    return _split_ending(converted)[0].rstrip("\n\v\f") == source_body.rstrip("\n\v\f")


def _join_line(label, english, policy, corpus, anchors, joined=False):
    """(value or None, detail) for a prose line or a single cart string."""
    source_body, ending = _split_ending(english)
    if label in anchors:
        index = corpus.position.get(anchors[label])
        candidates = [] if index is None else [index]
    else:
        candidates = [i for i in corpus.named(label)
                      if _same_line(corpus.ordered[i][1], source_body)]
        if not corpus.named(label):
            return None, "no_row"
        if not candidates:
            return None, "english_mismatch"
        targets = {corpus.ordered[i][2] for i in candidates}
        if len(targets) > 1:
            return None, "ambiguous"
    if not candidates:
        return None, "no_row"
    qid, english_row, target = corpus.ordered[candidates[0]]
    if _TERMINATOR_RE.search(english_row):
        target = _run_on(target, qid, corpus.ordered, corpus.position)
    value = _convert_entry(target, english)
    if ending or not joined:
        # The English line's own ending (its breaks before {PROMPT}
        # included) is appended below, so the row's trailing breaks go;
        # a piece the engine joins to the next keeps them.
        value = value.rstrip("\n\v\f")
    if not value.strip():
        return None, "empty"
    if _UNCONVERTED_RE.search(_without_kept_codes(value, english)):
        return None, "unconverted"
    if not _slots_fit(source_body, value, policy):
        return None, "slots_mismatch"
    if joined and not ending and (
            source_body.startswith(_EDGE_SEPARATORS) and not value.startswith(_EDGE_SEPARATORS)
            or source_body.endswith(_EDGE_SEPARATORS) and not value.endswith(_EDGE_SEPARATORS)):
        # "\nused " .. move: a piece the engine joins to another keeps a
        # separator where the English has one ("¡Adelante," would glue the
        # name to it), unless a hyphen or a particle joins it instead.
        if not _joins_on(value) or _joins_on(value) != _affix_side(source_body):
            return None, "affix_mismatch"
    if policy == "lines":
        if value.count("\n") != source_body.rstrip("\n").count("\n"):
            return None, "layout_mismatch"
        # A row that breaks its last word ("Herzlichen Glück-") continues
        # in a row this label does not print.
        if value.endswith("-") and not source_body.endswith("-") \
                and _affix_side(source_body) != "prefix":
            return None, "layout_mismatch"
        if not _affix_fits(source_body, value, joined):
            return None, "affix_mismatch"
    return value + ending, qid


def _checked_entry(piece: str, english: str, qid: str):
    value = _convert_entry(piece, english)
    if english.strip() and not value.strip():
        return None, "empty"
    if _UNCONVERTED_RE.search(_without_kept_codes(value, english)):
        return None, "unconverted"
    if not _slots_fit(english, value, "exact"):
        return None, "slots_mismatch"
    return value, qid


def _join_entry(label, english, corpus):
    """(value or None, detail) for one entry ``Table#k`` of a cart string table."""
    table, _, number = label.partition("#")
    k = int(number)
    # The whole table in one row, its entries @-terminated...
    for index in corpus.exact(table):
        qid, english_row, target_row = corpus.ordered[index]
        english_pieces, target_pieces = _pieces(english_row), _pieces(target_row)
        if k > len(english_pieces) or _convert_entry(english_pieces[k - 1], english) != english:
            continue
        if len(target_pieces) != len(english_pieces):
            return None, "layout_mismatch"
        return _checked_entry(target_pieces[k - 1], english, f"{qid}#{k}")
    # ...or one row per entry, numbered from 0 or from 1.
    for entry in (f"{table}.{k}", f"{table}.{k - 1}"):
        for index in corpus.exact(entry):
            qid, english_row, target_row = corpus.ordered[index]
            pieces = _pieces(english_row)
            if len(pieces) != 1 or _convert_entry(pieces[0], english) != english:
                continue
            target_pieces = _pieces(target_row)
            if len(target_pieces) != 1:
                return None, "layout_mismatch"
            return _checked_entry(target_pieces[0], english, qid)
    return None, "no_row" if not (corpus.exact(table) or corpus.exact(f"{table}.{k}")) else "english_mismatch"


def join_rom_text(
    extracted: Mapping[str, str],
    policies: Mapping[str, str],
    corpus_rows: Iterable[tuple[str, str, str]] | None,
    language: str,
    qid_prefix: str,
    scope: RomTextScope | None = None,
    joined: Iterable[str] = (),
) -> tuple[dict[str, str], dict]:
    """Translate the in-scope labels from the corpus rows of the same name.

    ``joined`` names the labels the engine concatenates (``joined_labels``):
    their translation keeps the English edges and affix side.

    ``qid_prefix`` is the corpus namespace (``gs.`` or ``c.``).  A label
    whose row reads the same as the English, or that no usable row
    translates, keeps the cart's English and is not shipped.
    """
    scope = scope or load_rom_text_scope()
    joined = frozenset(joined)
    anchors = scope.anchors.get(language, {})
    total = len(policies)
    if corpus_rows is None:
        return {}, {
            "translated": 0, "total": total, "percent": 0.0, "shipped": 0,
            "fallback_english": total, "unmatched": sorted(policies),
            "details": {label: "no_corpus" for label in policies},
            "policy": "english-fallback",
        }
    corpus = _Corpus(corpus_rows, qid_prefix)
    catalog: dict[str, str] = {}
    details: dict[str, str] = {}
    identical = 0
    for label, policy in policies.items():
        if policy not in POLICIES:
            raise ValueError(f"unknown rom_text policy {policy!r} for {label!r}")
        english = extracted[label]
        if policy == "entry":
            value, detail = _join_entry(label, english, corpus)
        else:
            value, detail = _join_line(label, english, policy, corpus, anchors, label in joined)
        details[label] = detail
        if value is None:
            continue
        if value == english:
            identical += 1
            continue
        catalog[label] = value
    translated = len(catalog) + identical
    failures = {"no_row", "ambiguous", "empty", "unconverted", "slots_mismatch",
                "english_mismatch", "layout_mismatch", "affix_mismatch"}
    return catalog, {
        "translated": translated,
        "total": total,
        "percent": round(100.0 * translated / total, 2) if total else 100.0,
        "shipped": len(catalog),
        "fallback_english": total - translated,
        "unmatched": sorted(label for label, detail in details.items() if detail in failures),
        "details": details,
        "policy": "english-fallback",
    }


def rom_text_edition_layer(
    gold_catalog: Mapping[str, str],
    gold_extracted: Mapping[str, str],
    crystal_catalog: Mapping[str, str],
    crystal_extracted: Mapping[str, str],
) -> dict[str, str]:
    """What an edition's own catalog applies on top of the shared one.

    Every edition applies the shared catalog (Gold/Silver's, Red/Blue's), so
    the later edition (Crystal, Yellow) only ships the lines it translates
    differently.  Where the edition's English differs from the shared
    edition's and it has no line of its own, the shared translation is
    another line (Crystal prints "Go! " and the nickname separately, Gold
    "Go! {STRBUF}!"; Gold's item 129 is "?", Crystal's EGG TICKET): the
    layer puts the edition's English back, or, when only the ending differs
    ({DONE} against {PROMPT}), the shared translation with the edition's
    ending.
    """
    layer = {label: value for label, value in crystal_catalog.items()
             if gold_catalog.get(label) != value}
    for label, value in gold_catalog.items():
        if label in crystal_catalog or label not in crystal_extracted:
            continue
        gold, crystal = gold_extracted[label], crystal_extracted[label]
        if gold == crystal:
            continue
        gold_body, _gold_ending = _split_ending(gold)
        crystal_body, crystal_ending = _split_ending(crystal)
        if gold_body == crystal_body:
            layer[label] = _split_ending(value)[0] + crystal_ending
        else:
            layer[label] = crystal
    return layer
