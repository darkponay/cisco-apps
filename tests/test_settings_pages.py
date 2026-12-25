"""System menu: the settings pages (web/settings.py), the lists, About and the help."""

import asyncio
import re
from types import SimpleNamespace

import httpx
import pytest

import ciscoapps
from ciscoapps import config, server
from ciscoapps.web import certs, fields, onlinehelp
from ciscoapps.web.settings import PAGES, RENEWED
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
    hidden,
    text_of,
)

CUCM, ACCESS, GENERAL = ("/cisco-apps/settings/" + name for name in ("cucm", "access", "general"))


def save(web, path, **data):
    """“Save” on the page as it is now, with these fields typed."""
    page = web.browser.get(path)
    return web.browser.post(path + "/save", headers=ORIGIN, data={
        **{n: hidden(page, n) for n in ("csrf", "form", "digest")}, "action": "save", **data})


def cucm_fields(**more):
    return {"cucm-publisher": PUBLISHER, "cucm-api-user": API_USER, "cucm-axl-version": "15.0", "cucm-ca-pem": "", **more}


@pytest.fixture
def admin(web):
    web.login()
    return web


def test_each_page_shows_its_settings_and_where_they_come_from(admin):
    for name, page in PAGES.items():
        response = admin.browser.get(f"/cisco-apps{page.path}")
        assert response.status_code == 200 and f"<h2>{page.title}</h2>" in response.text
        for key in page.keys:
            assert f'name="{fields.FIELDS[key].name}"' in response.text
        assert ("Test Connection" in response.text) == (name == "cucm")
    text = text_of(admin.browser.get(CUCM))
    assert "by installer" in text and "Value: default" in text and "set in the database on" in text


def test_the_password_is_never_in_a_page(admin):
    for path in (CUCM, ACCESS, GENERAL, "/cisco-apps/about", "/cisco-apps/admins"):
        assert API_PASSWORD not in admin.browser.get(path).text
    tag = re.search(r'<input id="password"[^>]*>', admin.browser.get(CUCM).text).group(0)
    assert "value" not in tag and 'autocomplete="new-password"' in tag


def test_a_change_is_in_service_at_once_and_nobody_is_logged_out(admin):
    before = admin.store.settings_version()
    done = save(admin, GENERAL, **{"web-timezone": "Asia/Tokyo"})
    assert done.status_code == 303 and done.headers["location"] == BASE + "/settings/general"
    assert admin.state.cfg.web.timezone == "Asia/Tokyo" and admin.store.settings_version() == before + 1
    page = admin.browser.get(GENERAL)
    assert "Update successful" in page.text and "In service here now, and within 30 seconds in every application of this server." in page.text
    assert "JST" in admin.browser.get("/cisco-apps/admins").text
    assert "Update successful" not in admin.browser.get(GENERAL).text
    nothing = save(admin, GENERAL, **{"web-timezone": "Asia/Tokyo"})
    assert nothing.status_code == 303 and "Nothing changed." in admin.browser.get(GENERAL).text
    assert admin.store.settings_version() == before + 1


def test_values_that_cannot_work_are_refused_under_their_field(admin):
    bad = save(admin, GENERAL, **{"web-timezone": "Mars/Base"})
    assert bad.status_code == 400 and "An IANA time zone like Europe/Paris" in bad.text and 'value="Mars/Base"' in bad.text
    for name, value in (("cucm-publisher", "https://cucm"), ("cucm-publisher", ""), ("cucm-axl-version", "x"),
                        ("cucm-api-user", "a:b"), ("cucm-ca-pem", "not a certificate")):
        refused = save(admin, CUCM, **cucm_fields(**{name: value}))
        assert refused.status_code == 400 and "1 value to correct" in refused.text, name
    assert save(admin, ACCESS, **{"web-admin-refresh-seconds": "5"}).status_code == 400
    empty = save(admin, ACCESS, **{"web-admin-groups": "", "web-admin-users": ""})
    assert empty.status_code == 400 and fields.NOBODY_CHOSEN in empty.text
    assert admin.cucm.sent() == [("uds", "user", END_USER, PUBLISHER)]  # the login: nothing was tested


def test_another_publisher_or_account_needs_the_password_typed(admin):
    refused = save(admin, CUCM, **cucm_fields(**{"cucm-publisher": "evil.example.test"}))
    assert refused.status_code == 400 and "type the password again" in refused.text
    assert not [r for r in admin.cucm.requests if r[3] == "evil.example.test"]
    done = save(admin, CUCM, **cucm_fields(**{"cucm-publisher": "cucm2.example.test"}), password=API_PASSWORD)
    assert done.status_code == 303
    assert admin.state.clients.axl.url == "https://cucm2.example.test:8443/axl/"
    assert admin.state.cfg.cucm.publisher == "cucm2.example.test"
    assert admin.browser.get("/cisco-apps/about").status_code == 200


def test_a_refused_password_saves_nothing_and_counts(admin):
    for _ in range(2):
        refused = save(admin, CUCM, **cucm_fields(), password="Wr0ng!")
        assert refused.status_code == 400 and "CUCM refuses the account cisco-apps-api" in refused.text
        assert "Wr0ng!" not in refused.text
    stopped = save(admin, CUCM, **cucm_fields(), password=API_PASSWORD)
    assert stopped.status_code == 429 and "CUCM locks an account after 5 failures" in stopped.text
    assert admin.store.secret(server.CUCM_PASSWORD) == API_PASSWORD and len(admin.cucm.sent(user=API_USER)) == 2


def test_a_new_password_is_tested_then_used(admin, caplog):
    caplog.set_level("INFO", logger="ciscoapps")
    admin.cucm.apps[API_USER] = "N3w-Pa55word!"
    assert save(admin, CUCM, **cucm_fields(), password="N3w-Pa55word!").status_code == 303
    assert admin.store.secret(server.CUCM_PASSWORD) == "N3w-Pa55word!"
    asyncio.run(admin.read_admins())  # with the new clients
    assert "a new AXL Account Password" in caplog.text and "N3w-Pa55word!" not in caplog.text


@pytest.mark.parametrize("fail, text", [
    ({"axl": httpx.ConnectError("no route")}, "cannot reach"), ({"axl": httpx.ReadTimeout("x")}, "does not answer"),
    ({"axl": 403}, "refuses AXL"), ({"axl": 404}, "Cisco AXL Web Service"), ({"axl": "fault"}, "AXL version"),
    ({"sql": "fault"}, "Standard AXL API Access"), ({"axl": 503}, "limiting requests")])
def test_a_connection_that_does_not_work_is_not_saved(admin, fail, text):
    admin.cucm.fail = fail
    refused = save(admin, CUCM, **cucm_fields(**{"cucm-axl-version": "14.0"}))
    assert refused.status_code == 400 and text in text_of(refused) and "Nothing was saved." in refused.text
    assert admin.state.cfg.cucm.axl_version == "15.0"


def test_test_connection_saves_nothing(admin):
    shown = save(admin, CUCM, **cucm_fields(**{"cucm-axl-version": "14.0"}), action="test")
    text = text_of(shown)
    assert "Connection to CUCM successful" in text and "2 accounts can log in. Nothing was saved." in text
    assert admin.state.cfg.cucm.axl_version == "15.0" and 'value="14.0"' in shown.text


def test_a_page_saved_over_newer_settings_is_refused(admin):
    page = admin.browser.get(GENERAL)
    admin.store.set_settings({"web.timezone": "Europe/Paris"}, by="axluser")
    late = admin.browser.post(GENERAL + "/save", headers=ORIGIN, data={
        **{n: hidden(page, n) for n in ("csrf", "form", "digest")}, "web-timezone": "Asia/Tokyo"})
    assert late.status_code == 409 and "changed meanwhile by axluser" in late.text and 'value="Europe/Paris"' in late.text


def test_a_setting_goes_back_to_its_default(admin):
    save(admin, GENERAL, **{"web-timezone": "Asia/Tokyo"})
    save(admin, GENERAL, **{"web-timezone": "Asia/Tokyo", "revert": "web.timezone"})
    assert admin.state.cfg.web.timezone == "" and "web.timezone" not in admin.store.settings()


def test_who_may_log_in_is_read_before_it_is_saved(admin):
    nobody = save(admin, ACCESS, **{"web-admin-groups": "No Such Group", "web-admin-users": "",
                                    "web-admin-refresh-seconds": "60"})
    assert nobody.status_code == 400 and "Nobody could log in" in nobody.text
    done = save(admin, ACCESS, **{"web-admin-groups": OTHER_GROUP, "web-admin-users": APP_USER,
                                  "web-admin-refresh-seconds": "90"})
    assert done.status_code == 303
    assert [a.userid for a in admin.state.admins] == [APP_USER, END_USER]  # in service now, not at the next read
    assert admin.state.cfg.web.admin_groups == (OTHER_GROUP,) and admin.state.cfg.web.admin_refresh_seconds == 90


def test_who_would_lose_access_is_warned_first(admin):
    typed = {"web-admin-groups": "", "web-admin-users": APP_USER, "web-admin-refresh-seconds": "60"}
    warned = save(admin, ACCESS, **typed)
    assert warned.status_code == 200 and "bjones is no longer an administrator" in warned.text
    assert hidden(warned, "confirm_lockout") == "1" and admin.state.cfg.web.admin_users == ()
    assert save(admin, ACCESS, **typed, confirm_lockout="1").status_code == 303
    assert admin.browser.get("/cisco-apps/about").headers["location"] == SITE + "/?app=cisco-apps&ended=1"


def test_cucms_certificate_is_put_in_the_field_for_the_administrator_to_compare(admin, certificate, monkeypatch):
    made = certificate()

    async def chain(host, port=8443, timeout=10):
        assert host == PUBLISHER
        return certs.describe(certs.ssl.PEM_cert_to_DER_cert(made.pem)),

    known = []

    async def trusted(host):
        return host in known

    monkeypatch.setattr(certs, "presented_chain", chain)
    monkeypatch.setattr(certs, "trusted_already", trusted)
    shown = save(admin, CUCM, **cucm_fields(), action="fetch")
    assert shown.status_code == 200 and made.sha256 in shown.text and "To Compare" in shown.text
    assert re.search(r'name="cucm-ca-pem"[^>]*>-----BEGIN CERTIFICATE-----', shown.text)
    assert admin.state.cfg.cucm.ca_pem == ""  # nothing saved
    # The system's authorities trust it: pasted, it would be the only one trusted, and the next renewal refused.
    known.append(PUBLISHER)
    shown = save(admin, CUCM, **cucm_fields(**{"cucm-ca-pem": made.pem}), action="fetch")
    assert "already trust the certificate" in shown.text and made.sha256 not in shown.text
    assert "BEGIN CERTIFICATE" not in shown.text


def test_another_certificate_replaces_the_renewed_one(admin, certificate):
    old, renewed = certificate(), certificate()
    admin.store.set_settings({"cucm.ca_pem": old.pem, RENEWED: renewed.pem}, by="cisco-clm")
    asyncio.run(admin.state.apply())
    assert save(admin, CUCM, **cucm_fields(**{"cucm-ca-pem": old.pem, "cucm-axl-version": "14.0"})).status_code == 303
    assert admin.state.cfg.cucm.renewed_pem == renewed.pem  # the certificate did not change
    assert save(admin, CUCM, **cucm_fields(**{"cucm-ca-pem": renewed.pem, "cucm-axl-version": "14.0"})).status_code == 303
    assert admin.state.cfg.cucm.renewed_pem == "" and RENEWED not in admin.store.settings()


def test_forms_need_their_session_origin_and_tokens(admin):
    data = {"csrf": admin.session.csrf, "form": "x", "digest": "x", "web-timezone": "Asia/Tokyo"}
    assert admin.browser.post(GENERAL + "/save", data=data, headers={"Origin": "https://x.test"}).status_code == 403
    assert admin.browser.post(GENERAL + "/save", data={**data, "csrf": "x"}, headers=ORIGIN).status_code == 403
    assert admin.browser.post(GENERAL + "/save", data=data, headers=ORIGIN).status_code == 303  # an old form: nothing done
    assert "already sent" in admin.browser.get(GENERAL).text and admin.state.cfg.web.timezone == ""
    assert admin.new_browser().post(GENERAL + "/save", data=data, headers=ORIGIN).headers["location"].startswith(SITE + "/?")
    huge = admin.browser.post(GENERAL + "/save", data={**data, "web-timezone": "x" * 200_000}, headers=ORIGIN)
    assert huge.status_code == 413


def test_the_reads_pause_when_cucm_refuses_the_password_and_a_new_one_resumes_them(admin):
    async def scenario():
        admin.cucm.apps[API_USER] = "N3w-Pa55word!"
        job = asyncio.create_task(admin.state.run())
        await asyncio.sleep(0.05)
        assert admin.state.paused and len(admin.cucm.sent("axl", API_USER)) == 1
        page = await asyncio.to_thread(admin.browser.get, "/cisco-apps/about")
        assert "CUCM refuses the password of Cisco Apps' account" in text_of(page)
        admin.store.set_settings({}, by="x", secrets={server.CUCM_PASSWORD: "N3w-Pa55word!"})
        await admin.state.apply()
        await asyncio.sleep(0.05)
        assert not admin.state.paused and admin.state.problem is None and admin.state.health()["ready"]
        job.cancel()

    admin.cucm.requests.clear()
    asyncio.run(scenario())


# ----- the lists, About, the help -------------------------------------------------------------------


def test_administrators(admin):
    text = text_of(admin.browser.get("/cisco-apps/admins"))
    assert "2 administrators, list read in CUCM on" in text
    assert "axluser Application User Standard CCM Super Users AXL" in text and "bjones Bob Jones End User" in text
    found = text_of(admin.browser.get("/cisco-apps/admins?field=userid&op=begins&q=axl"))
    assert "bjones" not in found.split("Password Checked By")[1].split("Where This List")[0]


def test_installed_applications(admin, monkeypatch, tmp_path):
    info = tmp_path / "opt/cisco-pdm/venv/lib/python3.13/site-packages/cisco_pdm-1.2.3.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text("Metadata-Version: 2.1\nName: cisco-pdm\nVersion: 1.2.3\n")

    def systemctl(command, **more):
        assert command == ["systemctl", "is-active", "cisco-pdm.service", "cisco-clm.service", "cisco-old.service"]
        return SimpleNamespace(stdout="active\nfailed\ninactive\n")

    monkeypatch.setattr("ciscoapps.installed.subprocess.run", systemctl)
    text = text_of(admin.browser.get("/cisco-apps/applications"))
    assert "Cisco PDM Administration /pdm/about 1.2.3 Running This server's login" in text
    assert "Cisco CLM Administration /clm/ui/about unknown Not running This server's login" in text
    assert "Cisco Old Administration /old/ unknown Not running Its own login page" in text
    monkeypatch.setattr("ciscoapps.installed.subprocess.run", lambda *a, **k: SimpleNamespace(stdout=""))
    assert "1.2.3 unknown" in text_of(admin.browser.get("/cisco-apps/applications"))


def test_an_unusable_product_file_leaves_the_others(admin, caplog):
    (admin.installed.folder / "cisco-bad.toml").write_text('name = "Bad"\nurl = "https://evil.test/"\n')
    admin.clock[0] += 60
    assert [p.key for p in admin.installed.products()] == ["cisco-pdm", "cisco-clm", "cisco-old"]
    admin.clock[0] += 60
    admin.installed.products()
    assert caplog.text.count("cisco-bad.toml is left out") == 1


def test_about(admin):
    text = text_of(admin.browser.get("/cisco-apps/about"))
    assert f"System version: {ciscoapps.__version__}" in text and "Installed Applications: 3" in text
    assert "Last Successful CUCM Read: 0 minutes ago" in text


@pytest.mark.parametrize("topic", sorted(onlinehelp.TOPICS))
def test_each_help_topic_opens(admin, topic):
    page = admin.browser.get(f"/cisco-apps/help/{topic}")
    assert page.status_code == 200 and "<h2>" in page.text
    for link in re.findall(rf'href="{BASE}/help/([^"]*)"', page.text):
        assert not link or link in onlinehelp.TOPICS


def test_every_page_opens_its_own_help_and_a_menu_item_its_page(admin):
    menu = re.findall(r'<li><a href="([^"]+)"', admin.browser.get("/cisco-apps/about").text)
    pages = [m for m in menu if "/help/" not in m]
    assert [p.removeprefix(BASE) for p in pages] == ["/admins", "/applications", "/settings/cucm", "/settings/access",
                                                     "/settings/general", "/software", "/about"]
    topics = set()
    for page in pages:
        text = admin.browser.get(page.removeprefix(SITE)).text
        assert "style=" not in text and text.count("<script") == 1
        topics.add(re.search(r'/help/([^"]*)" target="HelpSystem" class="help-this-page"', text).group(1))
    assert topics == {"administrators", "applications", "cucm-settings", "access", "general", "software", "about"}
    assert admin.browser.get("/cisco-apps/help/nothing").status_code == 404
    assert admin.browser.get("/cisco-apps/help/../about").status_code != 500


def test_no_page_needs_what_is_not_there(admin):
    """Every page is for administrators only, but the files of the login page."""
    outside = admin.new_browser()
    for path in ("/about", "/admins", "/applications", "/settings/cucm", "/software", "/software/status", "/help/",
                 "/help/login"):
        assert outside.get("/cisco-apps" + path).headers["location"] == SITE + "/?app=cisco-apps", path
    css = outside.get("/cisco-apps/cisco-apps.css")
    assert css.status_code == 200 and css.headers["content-type"].startswith("text/css")
    assert outside.get("/cisco-apps/idle.js").headers["x-content-type-options"] == "nosniff"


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
        page = admin.browser.get("/cisco-apps" + path).text
        assert not any(s in page for s in SECRETS)
