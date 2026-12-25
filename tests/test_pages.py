"""What the pages have in common: the lists (web/findlist.py), the toolbar's icons, English texts."""

import ast
import re
from pathlib import Path

from ciscoapps.plural import plural
from ciscoapps.web import findlist

SRC = Path(__file__).resolve().parents[1] / "src" / "ciscoapps"
TEMPLATES = SRC / "web" / "templates"
CSS = SRC / "web" / "static" / "cisco-apps.css"


def test_a_listing_reads_only_its_own_values():
    memory = {}
    state = findlist.listing({"field": "x", "op": "y", "q": " a\x00b ", "sort": "z", "dir": "up", "rows": "99"},
                             memory, "l", path="/l", fields=("f",), default_field="f", sorts=("s",), default_sort="s")
    assert (state.field, state.op, state.sort, state.dir, state.rows) == ("f", "begins", "s", "asc", 50)
    assert memory["l"]["q"] == state.query and "\x00" not in state.query
    kept = findlist.listing({}, memory, "l", path="/l", fields=("f",), default_field="f", sorts=("s",),
                            default_sort="s")
    assert kept.query == state.query and kept.searched and kept.page == 1
    huge = findlist.listing({"rows": "9" * 5000, "p": "9" * 5000}, {}, "l", path="/l", fields=("f",),
                            default_field="f", sorts=("s",), default_sort="s")
    assert huge.rows == 50 and huge.page == 1


def test_the_search_operators_are_cucms():
    assert list(findlist.SEARCH_OPS) == ["begins", "contains", "ends", "exact", "empty", "notempty"]
    assert findlist.matches(["Bob Jones"], "begins", "bo") and not findlist.matches(["x"], "ends", "y")
    assert findlist.matches(["", "b"], "notempty", "ignored") and findlist.matches([""], "empty", "ignored")
    assert findlist.matches(["Abc"], "exact", "ABC") and findlist.matches(["anything"], "contains", "")
    assert findlist.page_number("²") == 1 and findlist.page_number("3") == 3
    assert findlist.page_of(list(range(5)), 9, 2) == ([4], 3, 3)


def test_every_toolbar_item_has_an_icon():
    items = []
    for path in TEMPLATES.glob("*.html"):
        for match in re.finditer(r'class="tb-item">(.*?)</(?:a|button)>', path.read_text(encoding="utf-8")):
            items.append((path.name, match.group(1)))
    assert items
    missing = [(name, item) for name, item in items if not item.startswith('<span class="ci24 ci-')]
    assert not missing, missing
    css = CSS.read_text(encoding="utf-8")
    for name in ("cancel", "next", "test", "refresh"):
        assert re.search(rf"\.ci-{name} \{{\s*background-image: url\(", css), name


def test_every_image_is_one_cisco_apps_update_fetches():
    """cucm/<name>: CUCM's own, from the publisher (cisco-apps-update, CUCM_IMAGES)."""
    fetched = (SRC.parents[1] / "bin" / "cisco-apps-update").read_text(encoding="utf-8")
    images = set(re.findall(r'url\("cucm/([^"]+)"\)', CSS.read_text(encoding="utf-8")))
    assert "Next24.gif" in images and "Back24.gif" not in images
    assert not [name for name in images if f'"{name}"' not in fetched]


def test_the_texts_are_in_english_without_a_translation_layer():
    for path in SRC.rglob("*.py"):
        calls = {n.func.id for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                 if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        assert not calls & {"_", "N_", "gettext", "ngettext"}, path
    for path in [*SRC.rglob("*.html"), *SRC.rglob("*.py")]:
        assert not re.search(r"[àâçèêëîïôùûœ]", path.read_text(encoding="utf-8")), path


def test_english_plurals():
    assert [plural("{n} entry", "{n} entries", n).format(n=n) for n in (0, 1, 2)] == [
        "0 entries", "1 entry", "2 entries"]
