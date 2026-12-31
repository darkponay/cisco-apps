"""What the pages of Voice Apps Administration have in common. The page kit that draws them has its own tests
(test_page_kit.py); here: that each page is whole, says where it is, and has what the kit cannot know."""

import ast
import re
from pathlib import Path

import pytest
from voiceapps_client.reading import read

from tests.fakes import BASE, PRODUCTS, hidden
from voiceapps.plural import plural
from voiceapps.web import onlinehelp
from voiceapps.web.views import RELATED

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "voiceapps"
SHEET = (ROOT / "client" / "voiceapps_client" / "static" / "voiceapps.css").read_text(encoding="utf-8")

# Each page: (its address, its title, its topic of the online help, its buttons).
PAGES = (
    ("/about", "", "about", []),  # CUCM's has an empty title bar
    ("/admins", "Find and List Administrators", "administrators", []),
    ("/applications", "Installed Applications", "applications", ["Check for Upgrades"]),
    ("/settings/cucm", "CUCM Settings", "cucm-settings", ["Save", "Test Connection"]),
    ("/systems", "Find and List Connected Systems", "systems", ["Add New"]),
    ("/systems/new", "Add a New Connected System", "systems", ["Next"]),
    ("/systems/new?kind=http", "Connected System Configuration", "systems", ["Save", "Test Connection"]),
    ("/settings/access", "Administrator Access", "access", ["Save", "Set to Default"]),
    ("/settings/users", "User Access", "user-access", ["Save"]),
    ("/settings/general", "General Settings", "general", ["Save", "Set to Default"]),
    ("/software", "Software Installation/Upgrade", "software", ["Cancel", "Next"]),
)


def unstyled(page) -> set[str]:
    """The classes of a page that the kit's sheet does not know."""
    known = set(re.findall(r"\.([A-Za-z][\w-]*)", re.sub(r"/\*.*?\*/", "", SHEET, flags=re.S)))
    return {name for node in page.root.all(class_=True) for name in node.attrs["class"].split()} - known


@pytest.mark.parametrize(("path", "title", "topic", "buttons"), PAGES)
def test_each_page_has_the_frame_of_cucms(web, path, title, topic, buttons):
    web.login()
    page = read(web.browser.get(f"/voice-apps{path}"))  # well-formed: read() refuses a wrong tag
    assert page.status_code == 200 and page.title == title and page.tab == (title or "Voice Apps Administration")
    assert page.toolbar == page.bottom == buttons
    assert list(page.menus) == ["System", "Software Upgrades", "Help"]
    assert page.menus["System"] == [
        ("Administrators", f"{BASE}/admins"), ("Installed Applications", f"{BASE}/applications"),
        ("CUCM Settings", f"{BASE}/settings/cucm"), ("Connected Systems", f"{BASE}/systems"),
        ("Administrator Access", f"{BASE}/settings/access"), ("User Access", f"{BASE}/settings/users"),
        ("General Settings", f"{BASE}/settings/general")]
    assert page.menus["Software Upgrades"] == [("Install/Upgrade", f"{BASE}/software")]
    assert page.menus["Help"][1] == ("This Page", f"{BASE}/help/{topic}") and topic in onlinehelp.HELP.topics
    assert {key for key, _word in page.related} <= set(RELATED)
    assert not unstyled(page) and not page.root.all(style=True) and not page.root.all("style")
    assert all(script.attrs.get("src") and not script.text for script in page.root.all("script"))


def test_the_pages_without_a_session_have_the_frame_too(web, fresh):
    for service, path in ((web, "/"), (web, "/voice-apps/setup"), (fresh, "/voice-apps/setup")):
        page = read(service.browser.get(path))
        assert page.status_code == 200 and page.menus == {} and not unstyled(page), path
        assert "Logout" not in page.root.text and page.root.first(id="topnavbar") is not None


def test_a_wrong_address_and_a_refused_form_are_pages_for_a_person(web):
    person = {"Accept": "text/html"}
    web.login()
    page = read(web.browser.get("/voice-apps/nothing", headers=person))
    assert page.status_code == 404 and page.root.first("h2").text == "The requested page does not exist."
    assert page.link("click here") == f"{BASE}/about" and not unstyled(page)
    refused = web.browser.post("/voice-apps/settings/general/save", headers=person, data={})  # no Origin
    assert refused.status_code == 403 and "Form refused (wrong origin)." in read(refused).root.text
    assert web.browser.get("/voice-apps/nothing").text == "Not Found"  # a program: one line
    assert web.browser.get("/", headers={**person, "X-Voice-Apps-Https": ""}).text == "HTTPS only."


def test_a_program_error_is_a_page_and_says_nothing_of_it(web, monkeypatch, caplog):
    web.login()

    def broken():
        raise RuntimeError("the reason")

    monkeypatch.setattr(web.installed, "products", broken)
    client = web.new_browser()
    client.cookies = web.browser.cookies
    client._transport.raise_server_exceptions = False
    answer = client.get("/voice-apps/applications", headers={"Accept": "text/html"})
    assert answer.status_code == 500 and "the reason" not in answer.text


def test_the_navigation_menu_and_the_related_links_open_fixed_addresses_only(web):
    web.login()

    def go(name):
        return web.browser.get("/voice-apps/go", params={"to": name}).headers["location"]

    page = read(web.browser.get("/voice-apps/about"))
    names = [option.attrs["value"] for option in page.root.first(id="appNav").all("option")]
    assert names == [*PRODUCTS, "voice-apps", "ccmadmin"]
    assert go("voice-pdm") == "https://svc.example.test/pdm/about" and go("admins") == f"{BASE}/admins"
    for wrong in ("", "nothing", "https://elsewhere.example.test/", "//elsewhere.example.test", "/admins"):
        assert go(wrong) == f"{BASE}/about", wrong


def test_the_online_help_has_every_topic_and_no_other(web):
    web.login()
    folder = SRC / "web" / "templates" / "help"
    assert {path.stem for path in folder.glob("*.html")} == set(onlinehelp.HELP.topics)
    for topic, one in onlinehelp.HELP.topics.items():
        page = read(web.browser.get(f"/voice-apps/help/{topic}"))
        assert page.status_code == 200 and page.root.first("main").first("h2").text == one.title and not unstyled(page)
        for link in page.root.first("main").all("a", href=True):
            asked = link.attrs["href"]
            assert asked.startswith(f"{BASE}/help/") and asked.rsplit("/", 1)[1] in onlinehelp.HELP.topics, (topic, asked)
    assert web.browser.get("/voice-apps/help/login.html").status_code == 404


def test_the_texts_are_in_english_without_a_translation_layer():
    for path in SRC.rglob("*.py"):
        calls = {n.func.id for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                 if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
        assert not calls & {"_", "N_", "gettext", "ngettext"}, path
    for path in [*SRC.rglob("*.html"), *SRC.rglob("*.py")]:
        assert not re.search(r"[àâçèêëîïôùûœ]", path.read_text(encoding="utf-8")), path


def test_the_style_sheet_gives_its_colors_in_one_place_and_they_are_cucms():
    named = re.findall(r"^  --([\w-]+): (#[0-9a-f]{3,6});", SHEET, re.M)
    assert len(named) >= 14 and len({name for name, _ in named}) == len(named)
    rules = SHEET.split("\n}\n", 1)[1]
    assert set(re.findall(r"var\(--([\w-]+)\)", rules)) == {name for name, _ in named}
    # A color is written again only in a gradient, under the image that the gradient stands for.
    assert not re.findall(r"#[0-9a-f]{3,6}\b", re.sub(r"linear-gradient\((?:[^()]|\([^()]*\))*\)", "", rules))
    # The rule book gives them all, but for a button, drawn as the browser does, and the lines of the online help.
    book = (ROOT / "docs" / "developers" / "pages.md").read_text(encoding="utf-8").upper()
    ours = {"control", "control-line", "control-over", "rule"}
    cucms = {value if len(value) == 7 else "#" + "".join(2 * digit for digit in value[1:])
             for name, value in named if name not in ours}
    assert {value for value in cucms if f"`{value.upper()}`" not in book} == set()


def test_english_plurals():
    assert [plural("{n} entry", "{n} entries", n).format(n=n) for n in (0, 1, 2)] == [
        "0 entries", "1 entry", "2 entries"]


def test_a_page_opened_twice_has_two_tokens(web):
    """Two tabs: each one can save once."""
    web.login()
    first, second = (web.browser.get("/voice-apps/settings/general") for _ in range(2))
    assert hidden(first, "form") != hidden(second, "form") and hidden(first, "csrf") == hidden(second, "csrf")
