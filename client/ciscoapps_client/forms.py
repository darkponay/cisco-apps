"""What a page is made of: groups of fields, of facts and of small tables. The kit's templates draw them; read() turns the
posted form back into values.

    NAME = Field("name", "Name", required=True, longest=64)
    PORT = Field("sip.port", "SIP Port", "int", low=1024, high=65535, default=5060, help="Where ...")

    groups = [Group("SIP Trunk Information", [Row(NAME, trunk.name), Row(PORT, "5060"), Fact("Status", "Registered")])]
    self.page("ciscoapps/form.html", session, title="SIP Trunk Configuration", groups=groups, save="/trunks/12/save", ...)

    typed = read([NAME, PORT], form)        # typed.values, typed.texts, typed.errors

A field is described once: its label, its length, required or not, its limits, what the online help says of it. No text of a
page is written under a field, except when nobody could type the value without it (`note`, `after`).
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from ciscoapps_client import texts

LONGEST = 255  # characters of a text field, unless it says otherwise
LONGEST_LIST = 100  # values of a list field
SHOWN_MAX = 128 * 1024  # what was typed in a refused field, shown again
SECRETS = ("password", "secret")  # never sent back to a page
LISTS = ("lines", "words")
HIDDEN = ("action", "csrf", "digest", "form")  # the kit's own hidden fields: no field may have these names
NO_DEFAULT = object()


class FieldProblem(Exception):
    """A value cannot be used: `message` is the whole sentence, with the field's label."""

    def __init__(self, key: str, message: str) -> None:
        super().__init__(message)
        self.key = key
        self.message = message


@dataclass(frozen=True)
class Field:
    """One field of a form. Its kinds:

    text                one line
    int, optint         a number (optint: or nothing: None)
    lines, words        several values: one per line; or between spaces, commas and lines
    choice              a drop-down
    bool                yes or no: a check box; True / False in a drop-down on a page of parameters
    switch              a function that is on or off: Enabled / Disabled in a drop-down
    checks              several choices, a check box each
    password            two fields, the second one "Confirm ..." (confirm=False: one, for a token that is pasted)
    secret              a secret of several lines, as a private key
    pem                 a certificate: several lines, in a fixed-width font
    """

    key: str  # "name", or "section.name" as in a configuration
    label: str
    kind: str = "text"
    choices: tuple[tuple[str, Any], ...] = ()  # (value, word); or (a title, ((value, word), ...)) for choices in groups
    required: bool = False
    size: int = 50  # characters wide
    longest: int = LONGEST  # characters; for a list, of one value
    low: int | None = None  # the limits of a number
    high: int | None = None
    default: Any = NO_DEFAULT  # the "Suggested Value" of a page of parameters
    suggested: str = ""  # its words, when the default needs some ("the server's time zone")
    unit: str = ""  # right after the field: "seconds"
    after: str = ""  # a few words after the field: "(one per line)"
    note: str = ""  # a sentence under it, only when nobody could type the value without it
    error: str = ""  # what the field takes: a sentence, said when a value is refused
    help: str = ""  # its description in the online help (HTML of the application's own, never something typed)
    confirm: bool = True  # a password: typed twice

    def __post_init__(self) -> None:
        if self.name in HIDDEN:
            raise ValueError(f"{self.key}: this name is the kit's own")

    @property
    def name(self) -> str:
        """The name in the form, and its id: "sip.gateway_ip" -> "sip-gateway-ip"."""
        return self.key.replace(".", "-").replace("_", "-")

    @property
    def options(self) -> tuple[tuple[str, tuple[tuple[str, str], ...]], ...]:
        """The choices of the drop-down, in groups: (title or "", ((value, word), ...))."""
        if self.kind == "bool":
            return (("", (("1", "True"), ("0", "False"))),)
        if self.kind == "switch":
            return (("", (("1", "Enabled"), ("0", "Disabled"))),)
        if self.choices and not isinstance(self.choices[0][1], str):
            return tuple((title, tuple(inside)) for title, inside in self.choices)
        return (("", self.choices),)

    @property
    def offered(self) -> dict[str, str]:
        return {value: word for _title, inside in self.options for value, word in inside}

    @property
    def has_default(self) -> bool:
        return self.default is not NO_DEFAULT


@dataclass(frozen=True)
class Row:
    """A field in a group, with what it shows."""

    field: Field
    text: Any = ""  # as_text(field, value); for "checks", the values that are ticked
    error: str = ""  # what is wrong: the whole sentence
    set_info: str = ""  # a password that is kept: "set on 2026-11-19 17:30 CET by bjones"; "" when there is none
    button: Any = None  # pages.Button: an action on this field, right after it
    note: str = ""  # instead of the field's

    @property
    def star(self) -> bool:
        """The star of a required field; not for a password that is kept when nothing is typed."""
        return self.field.required and not self.set_info


@dataclass(frozen=True)
class Fact:
    """A value that cannot be changed here: plain text at the place of a field."""

    label: str
    text: Any = ""
    icon: str = ""  # "info", "warning", "error": before the text
    to: str = ""  # a page of the application that says more
    file: bool = False  # `to` gives a file: the page stays, no "Loading, please wait."
    fixed: bool = False  # a fingerprint, a DNS record: fixed-width, cut anywhere
    more: Any = ""  # the next line, or a tuple of them: texts or Cells
    button: Any = None  # pages.Button, after the text


@dataclass(frozen=True)
class Cell:
    """A cell of a list or of a small table; a line of the Status box, or a sentence of a group, that is a link."""

    text: Any = ""
    to: str = ""  # a page of the application
    file: bool = False  # `to` gives a file
    icon: str = ""  # "line": a directory number
    fixed: bool = False
    more: Any = ""  # the next line, or a tuple of them: texts or Cells


@dataclass(frozen=True)
class Grid:
    """A small table inside a group (CUCM's content-grid)."""

    columns: Sequence[str]
    rows: Sequence[Sequence[Any]]  # texts or Cells
    empty: str = ""  # said when there is no row


@dataclass(frozen=True)
class Group:
    """A frame with a name, and what is in it, in this order. `parameters`: drawn as CUCM's Service Parameters, in three
    columns, each name opening its description in the online help."""

    legend: str
    rows: Sequence[Row | Fact] = ()
    grid: Grid | None = None
    text: Sequence[Any] = ()  # sentences (or Cells), each a paragraph
    log: str | None = None  # a text that stays on its last line
    parameters: bool = False
    id: str = ""


# ----- values and texts ---------------------------------------------------------------------------------------------


def as_text(f: Field, value: Any) -> Any:
    """A value as its field shows it. Never a secret."""
    if f.kind in SECRETS:
        return ""
    if f.kind == "checks":
        return tuple(str(v) for v in value or ())
    if f.kind in LISTS:
        return "\n".join(str(v) for v in value or ())
    if f.kind in ("bool", "switch"):
        return "1" if value else "0"
    return "" if value is None else str(value)


def in_words(f: Field, value: Any) -> str:
    """A value as a sentence, or the column "Suggested Value", says it."""
    if value is NO_DEFAULT:
        return ""
    text = as_text(f, value)
    if f.kind in ("choice", "bool", "switch"):
        return f.offered.get(text, text)
    if f.kind == "checks":
        return ", ".join(f.offered.get(v, v) for v in text)
    return text.replace("\n", ", ")


def suggested(f: Field) -> str:
    return f.suggested or in_words(f, f.default)


def _clean(text: str) -> str:
    """One value as typed: no control characters, none that is invisible, no white space at its ends."""
    return "".join(" " if c == "\t" else c for c in text
                   if c == "\t" or unicodedata.category(c) not in ("Cc", "Cf", "Cs", "Zl", "Zp")).strip()


def _lines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def parse(f: Field, text: str) -> Any:
    """What was typed, as a value; as_text() of it gives the same text back. Raises FieldProblem. An empty required field
    is not refused here: check_required()."""
    text = _lines(text)
    if f.kind in (*SECRETS, "pem"):
        longest = f.longest if f.kind == "password" else SHOWN_MAX
        if len(text) > longest:
            raise FieldProblem(f.key, texts.too_long(f.label, longest))
    if f.kind in SECRETS:
        return text.strip() if f.kind == "secret" else text
    if f.kind == "pem":
        return "\n".join(line.rstrip() for line in text.split("\n")).strip()
    if f.kind in LISTS:
        parts = (_clean(part) for part in (text.split("\n") if f.kind == "lines" else re.split(r"[\s,;]+", text)))
        once: dict[str, str] = {}
        for part in parts:
            if part:
                once.setdefault(part.casefold(), part)
        values = list(once.values())
        if any(len(v) > f.longest for v in values):
            raise FieldProblem(f.key, texts.too_long(f.label, f.longest))
        if len(values) > LONGEST_LIST:
            raise FieldProblem(f.key, texts.not_valid(f.label, f"{LONGEST_LIST} values at most."))
        return values
    value = _clean(text)
    if len(value) > f.longest:
        raise FieldProblem(f.key, texts.too_long(f.label, f.longest))
    if f.kind == "optint" and not value:
        return None
    if f.kind in ("int", "optint"):
        if not value and f.required:
            raise FieldProblem(f.key, texts.required(f.label))
        if not re.fullmatch(r"-?[0-9]{1,9}", value):
            raise FieldProblem(f.key, texts.not_a_number(f.label))
        number = int(value)
        low, high = f.low if f.low is not None else 0, f.high if f.high is not None else 999_999_999
        if number < low and f.low is not None and f.high is None:
            raise FieldProblem(f.key, texts.not_valid(f.label, f.error or f"{low} at least."))
        if not low <= number <= high:
            raise FieldProblem(f.key, texts.out_of_range(f.label, low, high))
        return number
    if f.kind in ("choice", "bool", "switch"):
        if value not in f.offered:
            raise FieldProblem(f.key, texts.required(f.label) if f.required and not value else
                               texts.not_valid(f.label, f.error or "Choose one of the values offered."))
        if f.required and not value:  # the choice "-- Not Selected --"
            raise FieldProblem(f.key, texts.required(f.label))
        return value == "1" if f.kind in ("bool", "switch") else value
    return value


def as_typed(f: Field, text: str) -> Any:
    """What was typed in a refused field, to show it again."""
    return "" if f.kind in SECRETS else _lines(text)[:SHOWN_MAX]


def check_required(f: Field, value: Any) -> None:
    if f.required and value in ("", [], (), None):
        raise FieldProblem(f.key, texts.required(f.label))


@dataclass
class Typed:
    """What a posted form holds."""

    values: dict[str, Any] = field(default_factory=dict)  # by the field's key; without the refused ones
    texts: dict[str, Any] = field(default_factory=dict)  # as typed, to show them again; no secret
    errors: dict[str, str] = field(default_factory=dict)  # what is wrong
    absent: set[str] = field(default_factory=set)  # fields that the page did not have


def read(wanted: Iterable[Field], form: Any, *, kept: Iterable[str] = (),
         check: Callable[[Field, Any], str | None] | None = None) -> Typed:
    """The fields `wanted` of a posted form. One that the form did not have is in `absent` only: a view looks there before it
    counts on `values` and `texts`.

    `kept`: the passwords that are set already: an empty field keeps them, and is no mistake; their value is then "".
    `check(field, value)`: the application's own rule; what it returns is said after "Value entered for ... is not valid."
    (a whole sentence that begins with the field's label is said alone)."""
    kept = set(kept)
    out = Typed()
    for f in wanted:
        raw = form.getlist(f.name)
        if not raw:
            out.absent.add(f.key)
            continue
        try:
            if f.kind == "checks":
                value: Any = tuple(v for v in f.offered if v in raw)
                out.texts[f.key] = value
            else:
                out.texts[f.key] = as_typed(f, str(raw[-1]))
                value = parse(f, str(raw[-1]))
            if f.kind == "password" and f.confirm and value != _lines(str(form.get(f"{f.name}-confirm") or "")):
                raise FieldProblem(f.key, texts.not_the_same(f.label))
            if not (f.key in kept and value == ""):
                check_required(f, value)
                why = check(f, value) if check is not None and value not in ("", [], (), None) else None
                if why:
                    raise FieldProblem(f.key, why if why.startswith(f.label) else texts.not_valid(f.label, why))
        except FieldProblem as problem:
            out.errors[f.key] = problem.message
            continue
        out.values[f.key] = value
    return out


def refused(errors: Mapping[str, str], wanted: Iterable[Field], *, new: bool = False) -> str:
    """The line of the Status box for a refused form: CUCM's words, then the mistake; or the fields to correct."""
    start = "Add failed." if new else "Update failed."
    if len(errors) == 1:
        return f"{start} {next(iter(errors.values()))}"
    labels = [f.label for f in wanted if f.key in errors]
    return f"{start} Please correct the values of these fields: {', '.join(labels)}."


def with_defaults(wanted: Iterable[Field], values: Mapping[str, Any]) -> dict[str, Any]:
    """"Set to Default": the values with each declared default in its place. The page shows them; only Save keeps them.
    What has no default (an address, an account, a password) stays. For a form that was sent, take the defaults alone
    (`values` {}), as texts, over Typed.texts: what is typed in the other fields stays, its mistakes too."""
    return {**values, **{f.key: f.default for f in wanted if f.has_default}}


def _same(one: Any, other: Any) -> bool:
    """The same value once in the database (JSON): a tuple is a list there, but 1 is not true, nor 25.0 25: the program that
    reads the settings may refuse one of them."""
    return json.dumps(one, sort_keys=True, default=str) == json.dumps(other, sort_keys=True, default=str)


def to_write(values: Mapping[str, Any], stored: Mapping[str, Any], defaults: Mapping[str, Any]) -> dict[str, Any]:
    """What "Save" of a page of settings writes: the `values` typed that the database does not hold yet. None for a default:
    it leaves the database, and the default applies, a later version's too."""
    wanted = {key: None if key in defaults and _same(value, defaults[key]) else value for key, value in values.items()}
    return {key: value for key, value in wanted.items() if not _same(value, stored.get(key))}


def unusable(wanted: Iterable[Field], stored: Mapping[str, Any], used: Mapping[str, Any]) -> list[Group]:
    """For a page of settings, when the ones saved cannot be used (the database was changed by hand) and its fields show the
    values in use instead: the saved values that they do not show. "Save" replaces them, never without a word."""
    rows = []
    for f in wanted:
        saved = stored.get(f.key)
        if saved is None or _same(saved, used[f.key]):
            continue
        shown = in_words(f, used[f.key])
        try:
            words = saved if isinstance(saved, str) and f.kind in LISTS else in_words(f, saved)
        except (TypeError, ValueError, AttributeError):  # not even a value of this setting
            words = str(saved)
        if words == shown:  # 0 for False: as it is written in the database
            words = json.dumps(saved, ensure_ascii=False)
        rows.append((f.label, shown or "(empty)", words or "(empty)"))
    grid = Grid(("Setting", "Value in Use", "Saved Value"), rows)
    return [Group(texts.UNUSABLE_LEGEND, text=[texts.UNUSABLE], grid=grid)] if rows else []


def digest(*parts: object) -> str:
    """A short digest of what a page shows: a save over a newer one is refused (the hidden field "digest")."""
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()[:20]


def fields_of(groups: Iterable[Group]) -> list[Field]:
    return [row.field for group in groups for row in group.rows if isinstance(row, Row)]


def first_to_correct(groups: Iterable[Group]) -> str:
    """The name of the first field with a mistake, for the cursor; "" when there is none."""
    return next((row.field.name for group in groups for row in group.rows if isinstance(row, Row) and row.error), "")
