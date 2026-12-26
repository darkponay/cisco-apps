"""For the applications' tests: a page read as its reader sees it, and its forms sent as a browser sends them.

    page = read(browser.get("/ui/trunks/12"))
    assert page.title == "SIP Trunk Configuration" and page.status == [("info", "Status: Ready")]
    assert page.toolbar == page.bottom == ["Save", "Delete", "Add New"]
    answer = page.press(browser, "Save", name="Another name")          # with every other field as the page shows it

Tests that look at the words, the buttons and the fields do not change when the kit's HTML does.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlencode, urljoin, urlsplit

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"}
KINDS = {"Error Message": "error", "Warning Message": "warning", "Informational Message": "info"}


@dataclass
class Node:
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    inside: list[Any] = field(default_factory=list)  # Nodes and texts
    parent: Node | None = field(default=None, repr=False)

    def all(self, tag: str = "", **attrs: Any) -> list[Node]:
        """Every element inside with this tag and these attributes (class_="...": one of its classes; True: present)."""
        out = []
        for one in self.inside:
            if isinstance(one, Node):
                if (not tag or one.tag == tag) and all(one.has(k.rstrip("_").replace("_", "-"), v) for k, v in attrs.items()):
                    out.append(one)
                out += one.all(tag, **attrs)
        return out

    def first(self, tag: str = "", **attrs: Any) -> Node | None:
        return next(iter(self.all(tag, **attrs)), None)

    def has(self, name: str, wanted: Any) -> bool:
        if name == "class" and wanted is not True:
            return wanted in self.attrs.get("class", "").split()
        return name in self.attrs if wanted is True else self.attrs.get(name) == wanted

    @property
    def text(self) -> str:
        """What is read, with single spaces."""
        return " ".join("".join(
            one if isinstance(one, str) else f" {one.text} " if one.tag in ("br", "td", "div", "p", "li") else one.text_as_is
            for one in self.inside).split())

    @property
    def text_as_is(self) -> str:
        if self.tag == "img":
            return self.attrs.get("alt", "")
        return "".join(one if isinstance(one, str) else one.text_as_is for one in self.inside)


class _Tree(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = self.here = Node("")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = Node(tag, {k: v or "" for k, v in attrs}, parent=self.here)
        self.here.inside.append(node)
        if tag not in VOID:
            self.here = node

    def handle_endtag(self, tag: str) -> None:
        node: Node | None = self.here
        while node is not None and node.tag != tag:
            node = node.parent
        if node is None or node.parent is None:
            raise AssertionError(f"</{tag}> closes nothing (inside <{self.here.tag}>)")
        if node is not self.here:
            raise AssertionError(f"</{tag}> closes <{self.here.tag}> too")
        self.here = node.parent

    def handle_data(self, data: str) -> None:
        self.here.inside.append(data)


def tree(html: str) -> Node:
    """The page as a tree. A tag that is closed in the wrong order, or never, is a mistake (AssertionError)."""
    parser = _Tree()
    parser.feed(html)
    parser.close()
    if parser.here is not parser.root:
        raise AssertionError(f"<{parser.here.tag}> is never closed")
    return parser.root


class Page:
    def __init__(self, html: str, url: str = "", status_code: int = 200) -> None:
        self.root = tree(html)
        self.html = html
        self.url = url
        self.status_code = status_code

    # ----- the frame ---------------------------------------------------------------------------------------------------

    @property
    def title(self) -> str:
        node = self.root.first("h2", class_="titlebar-title")
        return node.text if node else ""

    @property
    def tab(self) -> str:
        return self.root.first("title").text

    @property
    def status(self) -> list[tuple[str, str]]:
        """The lines of the Status box: [(kind, text)]; [] on a page without one."""
        for group in self.root.all("fieldset"):
            if (legend := group.first("legend")) and legend.text == "Status":
                return [(KINDS[row.first("span", role="img").attrs["aria-label"]], row.all("td")[1].text)
                        for row in group.all("tr")]
        return []

    @property
    def menus(self) -> dict[str, list[tuple[str, str]]]:
        """{the menu: [(entry, address)]}"""
        bar = self.root.first("ul", id="udm")
        return {} if bar is None else {
            item.first("a", class_="navButton").text: [(a.text, a.attrs["href"]) for a in item.first("ul").all("a")]
            for item in bar.inside if isinstance(item, Node) and item.tag == "li"}

    @property
    def related(self) -> list[tuple[str, str]]:
        """Related Links: [(the name that Go sends, its word)]."""
        menu = self.root.first("select", id="menu1")
        return [] if menu is None else [(o.attrs["value"], o.text) for o in menu.all("option")]

    @staticmethod
    def _words(part: Node | None, look: str) -> list[str]:
        return [] if part is None else [n.text for n in part.all(class_=look)]

    @property
    def toolbar(self) -> list[str]:
        return self._words(self.root.first("div", class_="toolbar"), "toolbarLink")

    @property
    def bottom(self) -> list[str]:
        part = self.root.first("fieldset", class_="content-buttonbar") or self.root.first("div", class_="cuesTableButtonArea")
        return self._words(part, "cuesButton")

    # ----- the content -------------------------------------------------------------------------------------------------

    @property
    def groups(self) -> dict[str, Node]:
        """{the name of a group: the group}, without the Status box."""
        return {legend.text: group for group in self.root.all("fieldset")
                if (legend := group.first("legend")) and legend.text != "Status"}

    @property
    def values(self) -> dict[str, str]:
        """What stands beside each label: a value as text, a field as it is, a check box as "Yes" or "No", several of them as
        the words of those that are ticked. {label: text}"""
        out = {}
        for group in self.groups.values():
            for row in group.all("tr"):
                cells = [c for c in row.inside if isinstance(c, Node) and c.tag == "td"]
                boxes = [n for n in row.all("input", type="checkbox")]
                if len(cells) == 1 and boxes:
                    out.setdefault(cells[0].first("label").text, "Yes" if "checked" in boxes[0].attrs else "No")
                elif len(cells) >= 2 and boxes:
                    out.setdefault(cells[0].text, ", ".join(n.parent.text for n in boxes if "checked" in n.attrs))
                elif len(cells) >= 2:
                    entry = next((n for n in cells[1].all() if n.tag in ("input", "select", "textarea")
                                  and n.attrs.get("type") != "hidden"), None)
                    out.setdefault(cells[0].text, cells[1].text if entry is None else self._shown(entry))
        return out

    @staticmethod
    def _shown(entry: Node) -> str:
        if entry.tag == "select":
            chosen = entry.first("option", selected=True) or entry.first("option")
            return chosen.text if chosen else ""
        if entry.tag == "textarea":
            return entry.text_as_is.removeprefix("\n")
        return entry.attrs.get("value", "")

    @property
    def problems(self) -> dict[str, str]:
        """{the name of a field: what is wrong with it}"""
        return {n.attrs["id"].removesuffix("-problem"): n.text for n in self.root.all(class_="problems") if "id" in n.attrs}

    @property
    def focus(self) -> str:
        """The name of the field that has the cursor."""
        node = self.root.first(autofocus=True)
        return node.attrs.get("name", "") if node else ""

    @property
    def headings(self) -> list[str]:
        """The columns of a list."""
        table = self.root.first("table", class_="cuesTableBg")
        return [th.text for th in table.all("th") if not th.has("class", "check") and th.attrs.get("id") != "message"]

    @property
    def rows(self) -> list[list[str]]:
        """The rows of a list, as texts (without the check boxes)."""
        table = self.root.first("table", class_="cuesTableBg")
        return [[td.text for td in tr.all("td") if not td.has("class", "check")] for tr in table.all("tr") if tr.all("td")]

    @property
    def empty(self) -> str:
        """What a list without a row says."""
        node = self.root.first("th", id="message")
        return node.text if node else ""

    def link(self, word: str) -> str:
        """The address of the link with this word."""
        return next(a.attrs["href"] for a in self.root.all("a", href=True) if a.text == word)

    # ----- the forms ---------------------------------------------------------------------------------------------------

    def form(self, form_id: str = "pageform") -> tuple[str, str, list[tuple[str, str]]]:
        """(its method, its address, its fields as a browser sends them, without a button)."""
        form = self.root.first("form", id=form_id)
        assert form is not None, f"no form {form_id}"
        mine = {id(n) for n in form.all()}
        out: list[tuple[str, str]] = []
        for n in self.root.all():
            if n.tag not in ("input", "select", "textarea") or "name" not in n.attrs or "disabled" in n.attrs:
                continue
            if n.attrs.get("form", form_id if id(n) in mine else None) != form_id:
                continue
            kind = n.attrs.get("type", "")
            if n.tag == "select":
                chosen = [o for o in n.all("option") if "selected" in o.attrs] or n.all("option")[:1]
                out += [(n.attrs["name"], o.attrs.get("value", o.text)) for o in chosen]
            elif n.tag == "textarea":
                out.append((n.attrs["name"], n.text_as_is.removeprefix("\n").replace("\n", "\r\n")))
            elif kind in ("checkbox", "radio"):
                if "checked" in n.attrs:
                    out.append((n.attrs["name"], n.attrs.get("value", "on")))
            elif kind not in ("submit", "button", "reset", "file", "image"):
                out.append((n.attrs["name"], n.attrs.get("value", "")))
        return form.attrs.get("method", "get").lower(), form.attrs["action"], out

    def press(self, browser: Any, word: str, *, headers: dict[str, str] | None = None, tick: list[str] = (),  # type: ignore[assignment]
              **typed: Any) -> Page:
        """Presses the button with this word, after typing `typed` ({name: text}; "_" for "-" in a name; a list for several
        check boxes; None: the box is not ticked). `tick`: the rows to tick. `browser`: a TestClient; the page's public
        addresses are turned into its own by browser.path (a function), if it has one. Returns the page that comes."""
        button = next((n for n in self.root.all() if n.tag in ("button", "a") and n.text == word and (
            n.has("class", "toolbarLink") or n.has("class", "cuesButton") or n.has("class", "content-form-button"))), None)
        assert button is not None, f"no button {word}: {self.toolbar} {self.bottom}"
        path = getattr(browser, "path", lambda url: urlsplit(url)._replace(scheme="", netloc="", fragment="").geturl())
        if button.tag == "a":
            return read(browser.get(path(urljoin(self.url, button.attrs["href"])), headers=headers))
        method, address, fields = self.form(button.attrs.get("form", "pageform"))
        for name, value in typed.items():
            names = {n for n, _v in fields} | {n.attrs["name"] for n in self.root.all() if "name" in n.attrs}
            real = name if name in names else name.replace("_", "-")
            assert real in names, f"no field {real}: {sorted(names)}"
            box = self.root.first("input", type="checkbox", name=real)
            first = next((v for n, v in fields if n == real and box is not None), None)
            fields = [(n, v) for n, v in fields if n != real]
            if box is not None and first in ("0", ""):  # the field that says that the box was there
                fields.append((real, first))
            if value is not None:
                fields += [(real, str(v)) for v in (value if isinstance(value, (list, tuple)) else [value])]
        fields += [("selected", key) for key in tick]
        if "name" in button.attrs:
            fields.append((button.attrs["name"], button.attrs.get("value", "")))
        if method == "get":
            return read(browser.get(f"{path(address)}?{urlencode(fields)}", headers=headers))
        body = urlencode(fields)
        return read(browser.post(path(address), content=body, headers={
            "content-type": "application/x-www-form-urlencoded", **(headers or {})}))


def read(response: Any) -> Page:
    """A response of a TestClient, or the HTML of a page."""
    if isinstance(response, str):
        return Page(response)
    return Page(response.text, str(response.url), response.status_code)
