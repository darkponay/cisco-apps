"""System menu: the settings pages (web/settings.py), the lists, About and the help."""

import asyncio
import re
from types import SimpleNamespace

import httpx
import pytest
from voiceapps_client import pages, texts
from voiceapps_client.reading import read

import voiceapps
from tests.fakes import (
    API_PASSWORD,
    API_USER,
    APP_USER,
    BASE,
    END_USER,
    ORIGIN,
    OTHER_GROUP,
    PUBLISHER,
    SECRETS,
    SITE,
    SUPER,
    text_of,
)
from voiceapps import config, server
from voiceapps.web import certs, fields
from voiceapps.web.settings import LOCKOUT, PAGES, PASSWORD_AGAIN, RENEWED

CUCM, ACCESS, GENERAL = ("/voice-apps/settings/" + name for name in ("cucm", "access", "general"))


FETCH = "Use the Certificate Presented by CUCM"


def show(web, path):
    return read(web.browser.get(path))


def press(web, path, word, **typed):
    """This button of the page as it is now, with these fields typed and the others as the page shows them."""
    return show(web, path).press(web.browser, word, headers=ORIGIN, **typed)


def save(web, path, **typed):
    return press(web, path, "Save", **typed)


def twice(password):
    return {"password": password, "password_confirm": password}


@pytest.fixture
def admin(web):
    web.login()
    return web


def test_each_page_shows_its_settings(admin):
    for path, values in ((CUCM, {"CUCM Publisher": PUBLISHER, "AXL Version": "15.0", "AXL Account": API_USER,
                                 "AXL Account Password": "", "Confirm AXL Account Password": "", "CUCM Certificate": ""}),
                         (ACCESS, {"Administration Groups": SUPER, "Administrator Accounts": "",
                                   "Administrator Refresh": "60"}),
                         (GENERAL, {"Time Zone": ""})):
        page = show(admin, path)
        assert page.values == values and page.status == [("info", "Status: Ready")] and not page.problems, path
        names = {name for name, _value in page.form()[2]}
        assert {fields.FIELDS[key].name for key in PAGES[path.rsplit("/", 1)[1]].keys} <= names
    text = show(admin, CUCM).groups["AXL Account Information"].text
    assert re.search(r"Set on \d{4}-\d\d-\d\d .+ by installer\. Leave both fields empty to keep it\.", text)


def test_a_browsers_whole_form_is_within_the_limits(admin):
    """The most fields each page can send, the warning's and the button's included."""
    warned = save(admin, ACCESS, **{"web-admin-groups": "", "web-admin-users": APP_USER})
    for page in (show(admin, CUCM), warned, show(admin, GENERAL)):
        assert len(page.form()[2]) + 1 <= 30
    long = {"web-admin-users": "\n".join("a" * 50 for _ in range(200))}
    assert press(admin, ACCESS, "Set to Default", **long).status_code == 200


def test_the_password_is_never_in_a_page(admin):
    for path in (CUCM, ACCESS, GENERAL, "/voice-apps/about", "/voice-apps/admins"):
        assert API_PASSWORD not in admin.browser.get(path).text
    typed = twice("Typed-0nce!")
    for page in (show(admin, CUCM), press(admin, CUCM, "Test Connection", **typed),
                 save(admin, CUCM, **{"cucm-publisher": ""}, **typed)):
        assert "Typed-0nce!" not in page.html
        for tag in page.root.all("input", type="password"):
            assert not tag.attrs.get("value") and tag.attrs["autocomplete"] == "new-password"


def test_a_change_is_in_service_at_once_and_nobody_is_logged_out(admin):
    before = admin.store.settings_version()
    assert save(admin, GENERAL, **{"web-timezone": "Asia/Tokyo"}).status_code == 303
    assert admin.state.cfg.web.timezone == "Asia/Tokyo" and admin.store.settings_version() == before + 1
    page = show(admin, GENERAL)
    assert page.status == [("info", texts.UPDATED)] and page.values == {"Time Zone": "Asia/Tokyo"}
    assert "JST" in admin.browser.get("/voice-apps/admins").text
    assert show(admin, GENERAL).status == [("info", "Status: Ready")]  # said once
    assert save(admin, GENERAL).status_code == 303 and show(admin, GENERAL).status == [("info", texts.NO_CHANGE)]
    assert admin.store.settings_version() == before + 1


def test_values_that_cannot_work_are_refused_under_their_field(admin):
    for path, name, value, label in (
            (GENERAL, "web-timezone", "Mars/Base", "Time Zone"), (CUCM, "cucm-publisher", "https://cucm", "CUCM Publisher"),
            (CUCM, "cucm-publisher", "", "CUCM Publisher"), (CUCM, "cucm-axl-version", "x", "AXL Version"),
            (CUCM, "cucm-api-user", "a:b", "AXL Account"), (CUCM, "cucm-ca-pem", "not a certificate", "CUCM Certificate"),
            (ACCESS, "web-admin-refresh-seconds", "5", "Administrator Refresh"),
            (ACCESS, "web-admin-users", 'a"b', "Administrator Accounts")):
        page = save(admin, path, **{name: value})
        assert page.status_code == 400 and list(page.problems) == [name] and label in page.problems[name], name
        assert len(page.status) == 1 and page.status[0][0] == "error" and "Update failed." in page.status[0][1]
        assert dict(page.form()[2])[name] == value and page.focus == name  # as it was typed
    empty = save(admin, ACCESS, **{"web-admin-groups": "", "web-admin-users": ""})
    assert empty.status_code == 400 and empty.problems == {"web-admin-groups": fields.NOBODY_CHOSEN}
    assert admin.cucm.sent() == [("uds", "user", END_USER, PUBLISHER)]  # the login: nothing was tested


def test_another_publisher_or_account_needs_the_password_typed(admin):
    for word, name in (("Save", "cucm-publisher"), ("Test Connection", "cucm-publisher"), ("Save", "cucm-api-user")):
        refused = press(admin, CUCM, word, **{name: "evil.example.test"})
        assert refused.status_code == 400 and refused.problems == {"password": PASSWORD_AGAIN}, (word, name)
    assert len(admin.cucm.requests) == 1  # the login
    done = save(admin, CUCM, **{"cucm-publisher": "cucm2.example.test"}, **twice(API_PASSWORD))
    assert done.status_code == 303
    assert admin.state.clients.axl.url == "https://cucm2.example.test:8443/axl/"
    assert admin.state.cfg.cucm.publisher == "cucm2.example.test"
    assert admin.browser.get("/voice-apps/about").status_code == 200


@pytest.mark.parametrize("word", ["Save", "Test Connection"])
@pytest.mark.parametrize("typed", [("One-Pa55word!", "Other-Pa55word!"), ("One-Pa55word!", ""), ("", "One-Pa55word!")])
def test_two_different_passwords_are_never_sent_to_cucm(admin, word, typed):
    """CUCM would count a failure, and lock the account of every application."""
    before = len(admin.cucm.requests)
    page = press(admin, CUCM, word, password=typed[0], password_confirm=typed[1])
    assert page.status_code == 400 and list(page.problems) == ["password"]
    assert page.problems["password"] == texts.not_the_same("AXL Account Password")
    assert len(admin.cucm.requests) == before and admin.store.secret(server.CUCM_PASSWORD) == API_PASSWORD
    assert "Pa55word!" not in page.html


def test_a_form_that_is_not_complete_is_refused(admin):
    """A forged one, or one of the version before, still open in a browser."""
    for path in (CUCM, ACCESS, GENERAL):
        names = [name for name, _value in show(admin, path).form()[2] if name not in ("csrf", "form", "digest")]
        for missing in names:
            typed = {**dict(show(admin, path).form()[2]), **({"password": "One-Pa55word!", "password-confirm": "One-Pa55word!"}
                                                              if path == CUCM else {})}
            answer = admin.browser.post(path + "/save", headers=ORIGIN, data={
                **{name: value for name, value in typed.items() if name != missing}, "action": "save"})
            assert answer.status_code == 400, missing
            assert missing == "password-confirm" or answer.text == fields.INCOMPLETE, missing
    assert len(admin.cucm.requests) == 1 and admin.store.secret(server.CUCM_PASSWORD) == API_PASSWORD


def test_a_refused_password_saves_nothing_and_counts(admin):
    for _ in range(2):
        refused = save(admin, CUCM, **twice("Wr0ng!"))
        assert refused.status_code == 400 and "CUCM refuses the account voice-apps-api" in refused.status[0][1]
        assert "Wr0ng!" not in refused.html and texts.NOT_KEPT in refused.root.text
    stopped = save(admin, CUCM, **twice(API_PASSWORD))
    assert stopped.status_code == 429 and "CUCM locks an account after 5 failures" in stopped.status[0][1]
    assert admin.store.secret(server.CUCM_PASSWORD) == API_PASSWORD and len(admin.cucm.sent(user=API_USER)) == 2


def test_a_new_password_is_tested_then_used(admin, caplog):
    caplog.set_level("INFO", logger="voiceapps")
    admin.cucm.apps[API_USER] = "N3w-Pa55word!"
    assert save(admin, CUCM, **twice("N3w-Pa55word!")).status_code == 303
    assert admin.store.secret(server.CUCM_PASSWORD) == "N3w-Pa55word!"
    asyncio.run(admin.read_admins())  # with the new clients
    assert "a new AXL Account Password" in caplog.text and "N3w-Pa55word!" not in caplog.text
    assert f"by {END_USER}. Leave both fields empty" in show(admin, CUCM).root.text


@pytest.mark.parametrize("fail, text", [
    ({"axl": httpx.ConnectError("no route")}, "cannot reach"), ({"axl": httpx.ReadTimeout("x")}, "does not answer"),
    ({"axl": 403}, "refuses AXL"), ({"axl": 404}, "Cisco AXL Web Service"), ({"axl": "fault"}, "AXL version"),
    ({"sql": "fault"}, "Standard AXL API Access"), ({"axl": 503}, "limiting requests")])
def test_a_connection_that_does_not_work_is_not_saved(admin, fail, text):
    admin.cucm.fail = fail
    refused = save(admin, CUCM, **{"cucm-axl-version": "14.0"})
    assert refused.status_code == 400 and refused.status[0][0] == "error" and text in refused.status[0][1]
    assert refused.status[0][1].startswith("Update failed.") and refused.values["AXL Version"] == "14.0"
    assert admin.state.cfg.cucm.axl_version == "15.0" and "cucm.axl_version" not in admin.store.settings()


def test_test_connection_saves_nothing(admin):
    before = admin.store.settings_version()
    shown = press(admin, CUCM, "Test Connection", **{"cucm-axl-version": "14.0"}, **twice(API_PASSWORD))
    [(kind, text)] = shown.status
    assert kind == "info" and text.startswith("Connection to CUCM successful")
    assert text.endswith("2 accounts can log in. Nothing was saved.")
    assert "Accounts That Will Be Able to Log In" in shown.groups and texts.NOT_KEPT in shown.root.text
    assert admin.state.cfg.cucm.axl_version == "15.0" and shown.values["AXL Version"] == "14.0"
    assert admin.store.settings_version() == before


def test_a_page_saved_over_newer_settings_is_refused(admin):
    page = show(admin, GENERAL)
    admin.store.set_settings({"web.timezone": "Europe/Paris"}, by="axluser")
    late = page.press(admin.browser, "Save", headers=ORIGIN, web_timezone="Asia/Tokyo")
    assert late.status_code == 409 and late.values == {"Time Zone": "Europe/Paris"}
    assert late.status == [("error", texts.changed_meanwhile("This configuration"))]
    assert late.press(admin.browser, "Save", headers=ORIGIN, web_timezone="Asia/Tokyo").status_code == 303


def test_a_page_that_is_too_old_sends_no_password_to_cucm(admin):
    page = show(admin, CUCM)
    admin.store.set_settings({"cucm.axl_version": "12.5"}, by="axluser")
    before = len(admin.cucm.requests)
    late = page.press(admin.browser, "Save", headers=ORIGIN, **{"cucm-axl-version": "14.0"}, **twice(API_PASSWORD))
    assert late.status_code == 409 and late.values["AXL Version"] == "12.5" and API_PASSWORD not in late.html
    assert len(admin.cucm.requests) == before and admin.store.settings()["cucm.axl_version"] == "12.5"


def test_a_page_corrected_after_a_mistake_is_still_the_one_first_shown(admin):
    """What someone else saved between the two is not written over unseen."""
    page = save(admin, GENERAL, web_timezone="Mars/Base")
    admin.store.set_settings({"web.timezone": "Europe/Paris"}, by="axluser")
    assert page.press(admin.browser, "Save", headers=ORIGIN, web_timezone="Asia/Tokyo").status_code == 409
    assert admin.store.settings()["web.timezone"] == "Europe/Paris"


def test_settings_changed_during_the_live_test_are_not_written_over(admin, monkeypatch):
    """The test in CUCM takes seconds: the digest is checked again right before writing."""
    live = admin.views._live_check

    async def slow(*args, **more):
        result = await live(*args, **more)
        admin.store.set_settings({"cucm.axl_version": "12.5"}, by="axluser")
        return result

    monkeypatch.setattr(admin.views, "_live_check", slow)
    late = save(admin, CUCM, **{"cucm-axl-version": "14.0"})
    assert late.status_code == 409 and "while this page was open" in late.status[0][1] and late.values["AXL Version"] == "12.5"
    assert admin.store.settings()["cucm.axl_version"] == "12.5"


def test_a_value_equal_to_its_default_is_not_kept(admin):
    """A later version's default then applies."""
    save(admin, GENERAL, web_timezone="Asia/Tokyo")
    assert admin.store.settings()["web.timezone"] == "Asia/Tokyo"
    save(admin, GENERAL, web_timezone="")
    assert admin.state.cfg.web.timezone == "" and "web.timezone" not in admin.store.settings()
    save(admin, ACCESS, web_admin_refresh_seconds="90")
    save(admin, ACCESS, web_admin_refresh_seconds="60")
    assert "web.admin_refresh_seconds" not in admin.store.settings()
    # Nor one that an older version kept.
    admin.store.set_settings({"web.admin_groups": [SUPER], "web.admin_refresh_seconds": 60}, "setup")
    assert press(admin, ACCESS, "Set to Default").press(admin.browser, "Save", headers=ORIGIN).status_code == 303
    assert not {"web.admin_groups", "web.admin_refresh_seconds"} & set(admin.store.settings())


def test_set_to_default_puts_the_defaults_on_the_page_and_saves_nothing(admin):
    save(admin, ACCESS, web_admin_refresh_seconds="90")
    before, read_in_cucm = admin.store.settings(), len(admin.cucm.requests)
    page = press(admin, ACCESS, "Set to Default", web_admin_groups="Typed", web_admin_users="typed",
                 web_admin_refresh_seconds="not a number")
    assert page.status_code == 200 and page.status == [("warning", texts.SUGGESTED)] and not page.problems
    assert page.values == {"Administration Groups": SUPER, "Administrator Accounts": "", "Administrator Refresh": "60"}
    assert admin.store.settings() == before and len(admin.cucm.requests) == read_in_cucm
    assert page.press(admin.browser, "Save", headers=ORIGIN).status_code == 303
    assert "web.admin_refresh_seconds" not in admin.store.settings()
    # The connection to CUCM has no default to go back to: the button is not there, and the action is “Save”.
    assert "Set to Default" not in show(admin, CUCM).toolbar


def test_who_may_log_in_is_read_before_it_is_saved(admin):
    nobody = save(admin, ACCESS, web_admin_groups="No Such Group")
    assert nobody.status_code == 400 and "Nobody could log in" in nobody.status[0][1]
    done = save(admin, ACCESS, web_admin_groups=OTHER_GROUP, web_admin_users=APP_USER, web_admin_refresh_seconds="90")
    assert done.status_code == 303
    assert [a.userid for a in admin.state.admins] == [APP_USER, END_USER]  # in service now, not at the next read
    assert admin.state.cfg.web.admin_groups == (OTHER_GROUP,) and admin.state.cfg.web.admin_refresh_seconds == 90


def test_the_groups_are_not_saved_while_cucm_does_not_answer(admin, monkeypatch):
    async def never(*args):
        await asyncio.sleep(10)

    monkeypatch.setattr("voiceapps.web.settings.load_admins", never)
    monkeypatch.setattr(pages, "WAIT_SECONDS", 0.05)
    page = save(admin, ACCESS, web_admin_groups=OTHER_GROUP)
    assert page.status_code == 503 and "CUCM is not answering yet" in page.status[0][1]
    assert admin.state.cfg.web.admin_groups == (SUPER,)


def test_who_would_lose_access_is_warned_first(admin):
    warned = save(admin, ACCESS, web_admin_groups="", web_admin_users=APP_USER)
    assert warned.status_code == 200 and warned.status == [("warning", LOCKOUT.format(user=END_USER))]
    assert "Check the list below" in warned.status[0][1]  # which is on the same page
    accounts = warned.groups["Accounts That Will Be Able to Log In"].text
    assert APP_USER in accounts and END_USER not in accounts
    assert admin.state.cfg.web.admin_users == ()
    assert "confirmed" in dict(warned.form()[2])  # for this list only: test_user_access.py
    assert warned.press(admin.browser, "Save", headers=ORIGIN).status_code == 303
    assert admin.browser.get("/voice-apps/about").headers["location"] == SITE + "/?app=voice-apps&ended=1"


@pytest.fixture
def presented(certificate, monkeypatch):
    """CUCM presents two certificates, its own first; the system's authorities trust the hosts of `known`."""
    chain, known = (certificate(), certificate("Example Issuing CA")), []

    async def presented_chain(host, port=8443, timeout=10):
        assert host == PUBLISHER
        return tuple(certs.describe(certs.ssl.PEM_cert_to_DER_cert(one.pem)) for one in chain)

    async def trusted(host):
        return host in known

    monkeypatch.setattr(certs, "presented_chain", presented_chain)
    monkeypatch.setattr(certs, "trusted_already", trusted)
    return SimpleNamespace(own=chain[0], authority=chain[1], known=known)


def test_cucms_certificate_is_put_in_the_field_for_the_administrator_to_compare(admin, presented):
    shown = press(admin, CUCM, FETCH)
    assert shown.status_code == 200 and shown.status[0][0] == "warning"
    assert "fingerprint of the first line below" in shown.status[0][1] and "nothing is saved" in shown.status[0][1]
    # Only the server's own certificate goes in the field, and it is the first line: the one to compare.
    assert shown.values["CUCM Certificate"].split() == presented.own.pem.split()
    lines = [tr.text for tr in shown.groups[f"Certificates Presented by {PUBLISHER} (Not Yet Trusted)"].all("tr")][1:]
    assert lines[0].startswith("To compare") and presented.own.sha256 in lines[0]
    assert lines[1].startswith("For information, not trusted") and presented.authority.sha256 in lines[1]
    assert admin.state.cfg.cucm.ca_pem == "" and "cucm.ca_pem" not in admin.store.settings()  # nothing saved


def test_a_certificate_the_system_trusts_is_not_pasted(admin, presented):
    """Pasted, it would be the only one trusted, and the next renewal refused."""
    presented.known.append(PUBLISHER)
    shown = press(admin, CUCM, FETCH, cucm_ca_pem=presented.own.pem)
    assert "already trust the certificate" in shown.status[0][1] and shown.values["CUCM Certificate"] == ""
    assert presented.own.sha256 not in shown.html and "BEGIN CERTIFICATE" not in shown.html


def test_reading_the_certificate_needs_only_the_publisher(admin, presented):
    shown = press(admin, CUCM, FETCH, cucm_api_user="", cucm_axl_version="x", **twice("Typed-0nce!"))
    assert shown.status_code == 200 and presented.own.sha256 in shown.html and "Typed-0nce!" not in shown.html
    refused = press(admin, CUCM, FETCH, cucm_publisher="https://x/")
    assert refused.status_code == 400 and list(refused.problems) == ["cucm-publisher"]


def test_another_certificate_replaces_the_renewed_one(admin, certificate):
    old, renewed = certificate(), certificate()
    admin.store.set_settings({"cucm.ca_pem": old.pem, RENEWED: renewed.pem}, by="voice-clm")
    asyncio.run(admin.state.apply())
    text = show(admin, CUCM).groups["CUCM Certificate Information"].text
    assert "Also Trusted" in text and "by voice-clm" in text and renewed.sha256 in text
    assert save(admin, CUCM, cucm_axl_version="14.0").status_code == 303
    assert admin.state.cfg.cucm.renewed_pem == renewed.pem  # the certificate did not change
    assert save(admin, CUCM, cucm_ca_pem=renewed.pem).status_code == 303
    assert admin.state.cfg.cucm.renewed_pem == "" and RENEWED not in admin.store.settings()


def test_forms_need_their_session_origin_and_tokens(admin):
    data = {"csrf": admin.session.csrf, "form": "x", "digest": "x", "web-timezone": "Asia/Tokyo"}
    assert admin.browser.post(GENERAL + "/save", data=data, headers={"Origin": "https://x.test"}).status_code == 403
    assert admin.browser.post(GENERAL + "/save", data={**data, "csrf": "x"}, headers=ORIGIN).status_code == 403
    assert admin.browser.post(GENERAL + "/save", data=data, headers=ORIGIN).status_code == 303  # an old form: nothing done
    assert "already sent" in show(admin, GENERAL).status[0][1] and admin.state.cfg.web.timezone == ""
    assert admin.new_browser().post(GENERAL + "/save", data=data, headers=ORIGIN).headers["location"].startswith(SITE + "/?")
    huge = admin.browser.post(GENERAL + "/save", data={**data, "web-timezone": "x" * 200_000}, headers={
        **ORIGIN, "Accept": "text/html"})
    assert huge.status_code == 413 and read(huge).root.first("h2").text == "The request is too large."


def test_the_longest_certificate_chain_can_be_pasted(admin, certificate, monkeypatch):
    chain = (certificate().pem.strip() + "\n") * 200
    chain = chain[:chain.rfind("-----BEGIN", 0, config.MAX_PEM)].strip()
    assert len(chain) > config.MAX_PEM - 1500
    page = press(admin, CUCM, "Test Connection", cucm_ca_pem=chain.replace("\n", "\r\n"))
    assert page.status_code == 200, page.status


def test_a_form_works_once(admin):
    page = show(admin, GENERAL)
    assert page.press(admin.browser, "Save", headers=ORIGIN, web_timezone="Asia/Tokyo").status_code == 303
    assert page.press(admin.browser, "Save", headers=ORIGIN, web_timezone="Europe/Paris").status_code == 303
    assert admin.state.cfg.web.timezone == "Asia/Tokyo"


def test_the_reads_pause_when_cucm_refuses_the_password_and_a_new_one_resumes_them(admin):
    async def scenario():
        admin.cucm.apps[API_USER] = "N3w-Pa55word!"
        job = asyncio.create_task(admin.state.run())
        await asyncio.sleep(0.05)
        assert admin.state.paused and len(admin.cucm.sent("axl", API_USER)) == 1
        page = await asyncio.to_thread(admin.browser.get, "/voice-apps/about")
        assert "CUCM refuses the password of Voice Apps' account" in text_of(page)
        admin.store.set_settings({}, by="x", secrets={server.CUCM_PASSWORD: "N3w-Pa55word!"})
        await admin.state.apply()
        await asyncio.sleep(0.05)
        assert not admin.state.paused and admin.state.problem is None and admin.state.health()["ready"]
        job.cancel()

    admin.cucm.requests.clear()
    asyncio.run(scenario())


# ----- the lists, About, the help -------------------------------------------------------------------


def test_administrators(admin):
    page = show(admin, "/voice-apps/admins")
    assert page.headings == ["User ID", "Name", "Account Type", "Administrator Through", "Password Checked By"]
    assert page.rows == [[APP_USER, "", "Application User", SUPER, "AXL"], [END_USER, "Bob Jones", "End User", SUPER, "UDS"]]
    assert page.status[-1][0] == "info" and page.status[-1][1].startswith("Administrators read in CUCM on ")
    assert page.values == {"Administration Groups": SUPER, "Administrator Accounts": "None"}
    assert page.link(SUPER) == f"{BASE}/settings/access"
    found = show(admin, "/voice-apps/admins?field=userid&op=begins&q=axl")
    assert [row[0] for row in found.rows] == [APP_USER] and ("info", "1 records found") in found.status
    assert show(admin, "/voice-apps/admins?field=userid&op=begins&q=zz").rows == []
    assert show(admin, "/voice-apps/admins?field=nothing&op=x&q=axl&page=99&sort=x").status_code == 200


def test_installed_applications(admin, monkeypatch, tmp_path):
    info = tmp_path / "opt/voice-pdm/venv/lib/python3.13/site-packages/voice_pdm-1.2.3.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: voice-pdm\nVersion: 1.2.3\n")

    def systemctl(command, **more):
        assert command == ["systemctl", "is-active", "voice-pdm.service", "voice-clm.service", "voice-old.service"]
        return SimpleNamespace(stdout="active\nfailed\ninactive\n")

    monkeypatch.setattr("voiceapps.installed.subprocess.run", systemctl)
    page = show(admin, "/voice-apps/applications")
    assert page.headings == ["Name", "Address", "Installed Version", "Available Upgrade", "Service"]
    assert page.rows == [
        ["Voice Apps Administration", "/voice-apps/about", voiceapps.__version__, "Not checked", "Running"],
        ["PDM Administration", "/pdm/about", "1.2.3", "Not checked", "Running"],
        ["CLM Administration", "/clm/ui/about", "Unknown", "Not checked", "Not running"],
        ["Old Administration", "/old/", "Unknown", "Not checked", "Not running"]]
    assert page.link("PDM Administration") == SITE + "/pdm/about"
    assert page.values == {"Version": voiceapps.__version__, "Level": str(voiceapps.LEVEL)}
    monkeypatch.setattr("voiceapps.installed.subprocess.run", lambda *a, **k: SimpleNamespace(stdout=""))
    assert show(admin, "/voice-apps/applications").rows[1][2:] == ["1.2.3", "Not checked", "Unknown"]


def test_an_unusable_product_file_leaves_the_others(admin, caplog):
    (admin.installed.folder / "voice-bad.toml").write_text('name = "Bad"\nurl = "https://evil.test/"\n')
    admin.clock[0] += 60
    assert [p.key for p in admin.installed.products()] == ["voice-pdm", "voice-clm", "voice-old"]
    admin.clock[0] += 60
    admin.installed.products()
    assert caplog.text.count("voice-bad.toml is left out") == 1


def test_about(admin):
    text = text_of(admin.browser.get("/voice-apps/about"))
    assert f"System version: {voiceapps.__version__}" in text and "Installed Applications: 4" in text
    assert "Last Successful CUCM Read: 0 minutes ago" in text


def test_no_page_needs_what_is_not_there(admin):
    """Every page is for administrators only, but the files of the login page."""
    outside = admin.new_browser()
    for path in ("/about", "/admins", "/applications", "/settings/cucm", "/software", "/software/status", "/help/",
                 "/help/login"):
        assert outside.get("/voice-apps" + path).headers["location"] == SITE + "/?app=voice-apps", path
    css = outside.get("/voice-apps/voiceapps.css")
    assert css.status_code == 200 and css.headers["content-type"].startswith("text/css")
    assert outside.get("/voice-apps/voice-apps.css").status_code == 404
    assert outside.get("/voice-apps/idle.js").headers["x-content-type-options"] == "nosniff"


def test_every_setting_has_one_page_and_the_shared_ones_a_version(web):
    assert sorted(k for p in PAGES.values() for k in p.keys) == sorted(config.PAGE_SETTINGS)
    before = web.store.settings_version()
    web.store.set_settings({"web.admin_refresh_seconds": 120, "web.admin_groups": [SUPER]})
    assert web.store.settings_version() == before
    web.store.set_settings({"cucm.axl_version": "14.0"})
    web.store.set_settings({}, secrets={server.CUCM_PASSWORD: "x"})
    assert web.store.settings_version() == before + 2


def test_nothing_secret_is_in_the_pages(admin):
    for path in ("/about", "/admins", "/applications", "/settings/cucm", "/settings/access", "/settings/general"):
        page = admin.browser.get("/voice-apps" + path).text
        assert not any(s in page for s in SECRETS)
