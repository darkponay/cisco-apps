"""CUCM's Find and List pages: the search, the sort by a heading, "Rows per Page", the pages, the check boxes, and the
session's memory of all of them. The template is "ciscoapps/findlist.html".

    columns = (Column("name", "Name"), Column("status", "Status"), Column("calls", "Calls", sort=False))

    listing = lists.listing(request.query_params, session.lists, "trunks", path="/trunks", columns=columns,
                            search=("name", "number"))
    shown = listing.show(trunks, {"name": lambda t: t.name, ...})
    rows = [ListRow([Cell(t.name, to=f"/trunks/{t.id}"), status, t.calls], key=t.id) for t in shown]

As CUCM's:
- one to ten search rows, all of which must match; without case; + and - add and remove a row;
- a click on a heading sorts by this column, ascending; a second click turns the order; both go back to the first page;
- 25 to 250 rows per page, 50 at first;
- the last search, sort and rows per page are kept for the session: "Back To Find/List" shows them again.

No script is needed: every choice is a link, or a button of the search form.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode

from ciscoapps_client import texts

PAGE_ROWS = 50
ROWS_PER_PAGE = (25, 50, 100, 150, 200, 250)
CONDITIONS = {
    "begins": "begins with",
    "contains": "contains",
    "ends": "ends with",
    "exact": "is exactly",
    "empty": "is empty",
    "notempty": "is not empty",
}
SEARCH_KEYS = ("field", "op", "q")
KEYS = (*SEARCH_KEYS, "conditions", "sort", "dir", "rows", "p", "select")  # a list's parameters in its address
MOST_CONDITIONS = 10  # search rows
LONGEST_SEARCH = 64
SELECTED = "selected"  # the name of the rows' check boxes
MOST_SELECTED = max(ROWS_PER_PAGE)


@dataclass(frozen=True)
class Column:
    key: str
    word: str
    sort: bool = True


@dataclass(frozen=True)
class ListRow:
    """A row: its cells (texts or forms.Cell), in the order of the columns. `key`: the value of its check box, "" for a row
    that cannot be deleted. An id alone may name another record after a deletion: see key_of() and split_key()."""

    cells: Sequence[Any]
    key: str = ""


@dataclass(frozen=True)
class Condition:
    field: str
    op: str
    text: str = ""


@dataclass
class Listing:
    """A list as its page shows it. show() counts the rows."""

    path: str  # the list's address, under the application's: "/trunks"
    columns: tuple[Column, ...]
    search: tuple[str, ...]  # the columns, or the other keys, that can be searched; none: no search area
    words: Mapping[str, str]  # the name of each one
    conditions: list[Condition] = field(default_factory=list)
    searched: bool = False  # Find was used; else the whole list
    sort: str = ""
    dir: str = "asc"
    rows: int = PAGE_ROWS
    page: int = 1
    select: bool = False  # "Select All" without a script
    default_sort: str = ""
    default_dir: str = "asc"
    cursor: str = ""  # where the cursor goes: "search" after + and -, "sort" after a click on a heading
    pages: int = 1
    total: int = 0  # before the search
    found: int = 0  # after it
    first: int = 0  # the first row shown, from 1; 0: none
    last: int = 0

    # ----- addresses ------------------------------------------------------------------------------------------------

    def _choices(self, search: bool = True) -> list[tuple[str, str]]:
        """What this list shows, without its page: the parameters that are not as when it opens."""
        params = [(k, v) for c in self.conditions for k, v in (("field", c.field), ("op", c.op), ("q", c.text))]
        params = params if search and self.searched else []
        if self.sort != self.default_sort or self.dir != self.default_dir:
            params += [("sort", self.sort), ("dir", self.dir)]
        if self.rows != PAGE_ROWS:
            params.append(("rows", str(self.rows)))
        return params

    def hidden(self) -> list[tuple[str, str]]:
        """The hidden fields beside the number of a page."""
        return self._choices()

    def _address(self, *, search: bool = True, page: int | None = None, **more: str) -> str:
        """This list with another choice. Each address names one of KEYS: it is never "the list as last seen"."""
        params = self._choices(search)
        params = [(k, v) for k, v in params if k not in more]
        if page is not None:
            params.append(("p", str(page)))
        params += more.items()
        return f"{self.path}?{urlencode(params)}"

    def page_url(self, page: int) -> str:
        return self._address(page=min(max(1, page), self.pages))

    def sort_url(self, column: str) -> str:
        turned = column == self.sort and self.dir == "asc"
        return self._address(sort=column, dir="desc" if turned else "asc", at="sort")

    def clear_url(self) -> str:
        """"Clear Filter": the whole list, in the same order."""
        return self._address(search=False, q="")

    def select_url(self, all_rows: bool) -> str:
        """"Select All" and "Clear All" without a script: the same page, with its boxes ticked or not."""
        return self._address(page=self.page, select="all" if all_rows else "none")

    # ----- rows -----------------------------------------------------------------------------------------------------

    def show(self, rows: Iterable[Any], values: Mapping[str, Callable[[Any], Any]],
             sorts: Mapping[str, Callable[[Any], Any]] | None = None) -> list[Any]:
        """The rows of the page: those that the search keeps, sorted, then cut. `values`: the text of each searched or
        sorted key for a row (or several texts: one that matches is enough); `sorts`: another sort key for some of them (a
        number, a date). Rows that are equal keep their order."""
        rows = list(rows)
        self.total = len(rows)
        found = [r for r in rows if all(_matches(values[c.field](r), c) for c in self.conditions)] if self.searched else rows
        key = (sorts or {}).get(self.sort) or (_text_key(values[self.sort]) if self.sort in values else None)
        if key is not None:
            found = sorted(found, key=key, reverse=self.dir == "desc")
        self.found = len(found)
        self.pages = max(1, -(-len(found) // self.rows))
        self.page = min(max(1, self.page), self.pages)
        shown = found[(self.page - 1) * self.rows: self.page * self.rows]
        self.first = (self.page - 1) * self.rows + 1 if shown else 0
        self.last = self.first + len(shown) - 1 if shown else 0
        return shown

    @property
    def result(self) -> list[tuple[str, str]]:
        """The line of the Status box after a search."""
        return [("info", texts.records_found(self.found))] if self.searched else []

    @property
    def counts(self) -> str:
        """"(1 - 50 of 137)", or nothing."""
        return f"({self.first} - {self.last} of {self.found})" if self.first else ""


def listing(params: Any, memory: MutableMapping[str, dict[str, Any]], name: str, *, path: str, columns: Sequence[Column],
            search: Sequence[str] = (), words: Mapping[str, str] | None = None, sort: str = "", desc: bool = False) -> Listing:
    """A list for this request: as its address says (kept in `memory`, the session's, under `name`); else as it was last
    seen; else whole, sorted by `sort` (the first column when none is given; `desc`: the latest first).

    `params`: request.query_params. `search`: what can be searched, the first one first; `words`: the names of those that
    are no column."""
    columns, search = tuple(columns), tuple(search)
    names = {**{c.key: c.word for c in columns}, **(words or {})}
    sorts = [c.key for c in columns if c.sort]
    default_sort = sort or (sorts[0] if sorts else "")
    given = any(k in params for k in KEYS)
    out = Listing(path, columns, search, names, default_sort=default_sort, default_dir="desc" if desc else "asc")
    if given:
        several = {k: params.getlist(k) if hasattr(params, "getlist") else [params[k]] if k in params else []
                   for k in SEARCH_KEYS}
        # "Clear Filter" sends an empty text alone: no search.
        out.searched = bool(search) and bool(several["field"] or several["op"] or any(several["q"]))
        count = max([1, *(len(v) for v in several.values())])
        wanted = _number(params.get("conditions"), count)  # the buttons + and -
        if wanted != count and search:
            out.searched = True
        for i in range(min(max(1, wanted), MOST_CONDITIONS)):
            f, op, q = (several[k][i] if i < len(several[k]) else "" for k in SEARCH_KEYS)
            out.conditions.append(_condition(search, f, op, q))
        source: Mapping[str, Any] = params
        out.page = _number(params.get("p"), 1)
        out.cursor = "search" if "conditions" in params else "sort" if params.get("at") == "sort" else ""
        out.select = params.get("select") == "all"
    else:
        source = memory.get(name, {})
        out.searched = bool(search) and bool(source.get("searched"))
        out.conditions = [_condition(search, *c) for c in source.get("conditions", ())] or [_condition(search, "", "", "")]
    out.sort = source.get("sort") if source.get("sort") in sorts else default_sort
    out.dir = source.get("dir") if source.get("dir") in ("asc", "desc") else out.default_dir
    out.rows = next((n for n in ROWS_PER_PAGE if str(source.get("rows")) == str(n)), PAGE_ROWS)
    if given:
        memory[name] = {"searched": out.searched, "conditions": [(c.field, c.op, c.text) for c in out.conditions],
                        "sort": out.sort, "dir": out.dir, "rows": out.rows}
    return out


def _condition(search: tuple[str, ...], f: str, op: str, text: str) -> Condition:
    return Condition(f if f in search else (search[0] if search else ""), op if op in CONDITIONS else "begins",
                     texts.clean_text(str(text))[:LONGEST_SEARCH])


def _number(text: Any, otherwise: int) -> int:
    """ASCII digits only: str.isdigit() also takes "²", which int() refuses."""
    return int(text) if re.fullmatch(r"[0-9]{1,9}", str(text or "")) else otherwise


def _text_key(value: Callable[[Any], Any]) -> Callable[[Any], Any]:
    """Sorts without case; an empty cell after the others."""
    def key(row: Any) -> tuple[bool, str]:
        found = value(row)
        several = [found] if isinstance(found, str) or not isinstance(found, Iterable) else found
        text = ", ".join(str(v) for v in several if v is not None)
        return not text, text.casefold()
    return key


def _matches(value: Any, condition: Condition) -> bool:
    """CUCM's conditions, without case."""
    several = [value] if isinstance(value, str) or not isinstance(value, Iterable) else value
    values = [str(v if v is not None else "").casefold() for v in several]
    if condition.op == "empty":
        return not any(values)
    if condition.op == "notempty":
        return any(values)
    text = condition.text.casefold()
    if not text:  # an empty text finds everything; "is exactly" too, as an empty search row asks nothing
        return True
    test = {"begins": str.startswith, "contains": str.__contains__, "ends": str.endswith, "exact": str.__eq__}[condition.op]
    return any(test(v, text) for v in values)


# ----- the rows that are ticked -------------------------------------------------------------------------------------


def key_of(record: object, *parts: object) -> str:
    """A check box's value: the record's id, and a digest of what makes it this record and no other. A database may give
    the id of a deleted record to a new one: without the digest, a page left open could delete the new one."""
    from ciscoapps_client.forms import digest
    return f"{record}.{digest(*parts)}"


def split_key(key: str) -> tuple[str, str]:
    """(the id, the digest) of key_of()."""
    record, _dot, proof = key.rpartition(".")
    return (record, proof) if _dot else (key, "")


def selected(form: Any) -> list[str]:
    """The keys of the rows ticked on the page, each once."""
    return list(dict.fromkeys(str(k) for k in form.getlist(SELECTED)))[:MOST_SELECTED]


