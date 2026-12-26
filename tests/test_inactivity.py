"""The inactivity box, copied from CUCM 15 (“Your Session is about to expire.”), with one deliberate fix: “Continue”
really extends the session. The server stays the authority (web/views.py): GET /voice-apps/session tells the time left
without refreshing it, POST /voice-apps/session/keepalive refreshes it (Origin, CSRF token), the 8 hours are never
extended."""

import hashlib
import html
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.fakes import BASE, ORIGIN, PUBLISHER, SITE
from voiceapps.web.sessions import IDLE_SECONDS, MAX_AGE_SECONDS, SessionStore
from voiceapps.web.views import COOKIE, WARNING_SECONDS, csp_path

ROOT = Path(__file__).resolve().parents[1]
IDLE_JS = ROOT / "client" / "voiceapps_client" / "static" / "idle.js"  # the one of every application
LOGIN = SITE + "/?app=voice-apps"
ASK, KEEP = "/voice-apps/session", "/voice-apps/session/keepalive"


@pytest.fixture
def clocked(web):
    """Logged in, with a clock to move: web.now[0]."""
    web.login()
    web.now = [web.session.seen]
    web.state.sessions._clock = lambda: web.now[0]
    return web


def keepalive(web, csrf, headers=ORIGIN):
    return web.browser.post(KEEP, headers={**headers, "X-CSRF-Token": csrf})


def test_peek_tells_the_time_left_without_refreshing():
    now = [100.0]
    store = SessionStore(clock=lambda: now[0])
    session = store.create("bjones", "G")
    now[0] += 600
    assert store.peek(session.id) == (IDLE_SECONDS - 600, MAX_AGE_SECONDS - 600)
    assert session.seen == 100.0  # asking is no activity
    assert store.get(session.id) is session and session.seen == 700.0  # a request is
    now[0] += IDLE_SECONDS + 1
    assert store.peek(session.id) is None and store.peek(None) is None
    assert session.id not in store._sessions  # ended, as get() ends it


def test_asking_the_time_left_does_not_extend_the_session(clocked):
    browser, now = clocked.browser, clocked.now
    now[0] += 600
    response = browser.get(ASK)
    assert response.json() == {"idle_left": IDLE_SECONDS - 600, "max_left": MAX_AGE_SECONDS - 600}
    assert response.headers["cache-control"] == "no-store"
    assert browser.get("/voice-apps/admins").status_code == 200  # a page is activity
    now[0] += IDLE_SECONDS - 1  # however often it is asked, the session still ends on time
    for _ in range(3):
        assert browser.get(ASK).json()["idle_left"] == 1
    now[0] += 2
    gone = browser.get(ASK)
    assert gone.status_code == 401 and gone.json() == {"login": LOGIN + "&expired=1"}
    assert f'{COOKIE}=""' in gone.headers["set-cookie"]  # the dead cookie is deleted
    assert browser.get(ASK).json() == {"login": LOGIN}  # no cookie any more


def test_the_time_left_is_refused_to_other_sites_and_over_http(clocked):
    assert clocked.browser.get(ASK, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert clocked.browser.get(ASK, headers={"X-Voice-Apps-Https": ""}).status_code == 403
    assert clocked.browser.get(ASK, headers={"Sec-Fetch-Site": "same-origin"}).status_code == 200


def test_continue_extends_the_session_but_never_its_8_hours(clocked):
    session, now = clocked.session, clocked.now
    now[0] += IDLE_SECONDS - WARNING_SECONDS  # the box is open
    response = keepalive(clocked, session.csrf)
    assert response.json() == {"idle_left": IDLE_SECONDS, "max_left": MAX_AGE_SECONDS - (IDLE_SECONDS - WARNING_SECONDS)}
    now[0] += IDLE_SECONDS - 1  # past the first end: still alive, thanks to “Continue”
    assert clocked.browser.get(ASK).status_code == 200
    session.created = now[0] - (MAX_AGE_SECONDS - 100)  # logged in nearly 8 hours ago
    assert keepalive(clocked, session.csrf).json() == {"idle_left": IDLE_SECONDS, "max_left": 100}
    now[0] += 101
    assert keepalive(clocked, session.csrf).status_code == 401


def test_continue_needs_the_csrf_token_and_this_sites_origin(clocked):
    session = clocked.session
    seen, csrf = session.seen, session.csrf
    clocked.now[0] += 600
    refused = [
        clocked.browser.post(KEEP, headers=ORIGIN),  # no token
        keepalive(clocked, "forged"),
        keepalive(clocked, csrf, headers={}),  # no Origin
        keepalive(clocked, csrf, headers={"Origin": "https://evil.example"}),
        keepalive(clocked, csrf, headers={**ORIGIN, "Sec-Fetch-Site": "same-site"}),
        clocked.browser.post(KEEP, data={"csrf": csrf}, headers=ORIGIN),  # a form field is not the header
    ]
    assert [r.status_code for r in refused] == [403] * len(refused)
    assert session.seen == seen  # a refused “Continue” extends nothing
    assert clocked.browser.get(KEEP).status_code == 405


def test_the_box_is_on_the_pages_of_a_session_only(clocked):
    page = clocked.browser.get("/voice-apps/admins").text
    text = html.unescape(page)
    assert text.count('class="timeoutWarningDialog"') == 1 and 'role="alertdialog"' in text
    assert "Your Session is about to expire." in text and 'id="logoutForm"' in page  # “Sign Out” is the header's Logout
    for attribute in (f'data-idle-left="{IDLE_SECONDS}"', f'data-warning="{WARNING_SECONDS}"',
                      f'data-session="{BASE}/session"',
                      f'data-keepalive="{BASE}/session/keepalive"', f'data-login="{LOGIN}"',
                      f'data-expired="{LOGIN}&expired=1"'):
        assert attribute in text, attribute
    # Without scripts, the page still leaves once the session has ended.
    assert f'<noscript><meta http-equiv="refresh" content="{IDLE_SECONDS + 2};url={LOGIN}&expired=1">' in text
    login = clocked.new_browser().get("/").text
    assert "timeoutWarningDialog" not in login and "idle.js" not in login


def test_the_csp_allows_exactly_the_scripts_and_their_addresses(clocked):
    """The box's, and the page kit's, which reads “Installation Status” again."""
    expected = (f"default-src 'none'; style-src 'self'; img-src 'self' data:; form-action 'self' https://{PUBLISHER}:8443; "
                f"frame-ancestors 'none'; base-uri 'none'; script-src {BASE}/idle.js {BASE}/voiceapps.js; "
                f"connect-src {BASE}/session {BASE}/session/keepalive {BASE}/software/status")
    for path in ("/voice-apps/admins", "/", ASK):
        assert clocked.browser.get(path).headers["content-security-policy"] == expected, path
    assert csp_path("/a;b,c d'e") == "/a%3Bb%2Cc%20d%27e"  # browsers compare CSP paths percent-decoded


def test_a_new_version_of_the_script_is_fetched_at_once(clocked):
    digest = hashlib.sha256(IDLE_JS.read_bytes()).hexdigest()[:12]
    assert re.search(rf'<script src="{BASE}/idle\.js\?v={digest}"', clocked.browser.get("/voice-apps/admins").text)
    assert clocked.browser.get("/voice-apps/idle.js").content == IDLE_JS.read_bytes()
    script = IDLE_JS.read_text(encoding="utf-8")
    for forbidden in ("eval(", "new Function", "innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert forbidden not in script, forbidden


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_script_behaves_as_cucms_box_with_a_real_continue():
    """tests/idle_js_sim.js: opens 5 minutes before the end with the focus on “Continue”; at the end it asks the server
    first (used in another tab, or in another application: closes and waits); never goes to another address."""
    sim = Path(__file__).with_name("idle_js_sim.js")
    result = subprocess.run([shutil.which("node"), str(sim), str(IDLE_JS)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0 and "all scenarios ok" in result.stdout, result.stderr + result.stdout


def test_the_noscript_refresh_never_counts_as_activity(clocked):
    """With scripts off, the idle page loads the login page at its end: a session still alive (used in another tab) gets a
    waiting page, and is not refreshed."""
    clocked.now[0] += 600
    page = clocked.browser.get("/?app=voice-apps&expired=1")
    assert page.status_code == 200 and 'http-equiv="refresh"' in page.text
    assert clocked.session.seen == clocked.now[0] - 600
    clocked.now[0] += IDLE_SECONDS
    assert "Your session has expired" in clocked.browser.get("/?app=voice-apps&expired=1").text


def test_a_page_of_an_earlier_session_neither_extends_nor_ends_the_new_one(clocked):
    old = clocked.session.csrf
    clocked.state.sessions._sessions.clear()  # logged out elsewhere, then in again: a new session, a new token
    clocked.login()
    seen = clocked.session.seen
    clocked.now[0] += 600
    assert keepalive(clocked, old).status_code == 403 and clocked.session.seen == seen
    assert clocked.browser.post("/voice-apps/logout", data={"csrf": old}, headers=ORIGIN).status_code == 403
    assert len(clocked.state.sessions._sessions) == 1
