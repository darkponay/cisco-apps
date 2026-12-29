"""Who may log in: read from CUCM's access control groups (cucm/admins.py), kept by the service (server.py)."""

import asyncio
import logging

import pytest

from voiceapps import config
from voiceapps.cucm import admins as adm
from voiceapps.cucm import soap
from voiceapps.server import ADMIN_MAX_AGE, CUCM_PASSWORD, Clients, State
from voiceapps.store import Store

SUPER = "Standard CCM Super Users"

APP_ROWS = [
    {"mapid": "1", "userid": "axluser", "groupname": SUPER},
    {"mapid": "2", "userid": "svcAXL", "groupname": SUPER},
    {"mapid": "3", "userid": "axluser", "groupname": "Voice Admins"},
]
END_ROWS = [
    {"mapid": "4", "userid": "JDupont@Example.net", "firstname": "Jean", "lastname": "Dupont",
     "displayname": None, "groupname": "Voice Admins"},
]


class AdminAxl:
    """Answers the admin queries; records every query it is asked."""

    def __init__(self, app=APP_ROWS, end=END_ROWS, groups=(SUPER, "Voice Admins"), named_app=(), named_end=(),
                 roles=(), error=None):
        self.app, self.end, self.groups = list(app), list(end), list(groups)
        self.named_app, self.named_end, self.roles = list(named_app), list(named_end), list(roles)
        self.error = error
        self.queries = []

    async def sql_all(self, query, page_size=2000, *, key=None):
        self.queries.append(query)
        await asyncio.sleep(0)  # like a real request: other tasks run meanwhile
        if self.error is not None:
            raise self.error
        if "functionrole" in query:  # rows may say which query returns them ("_kind")
            kind = "application" if "FROM applicationuserdirgroupmap m" in query else "end"
            return [r for r in self.roles if r.get("_kind", kind) == kind]
        if "FROM applicationuserdirgroupmap" in query:
            return self.app
        if "FROM enduserdirgroupmap" in query:
            return self.end
        if "FROM dirgroup" in query:
            return [{"pk": str(i), "groupname": g} for i, g in enumerate(self.groups)]
        if "FROM applicationuser" in query:
            return self.named_app
        if "FROM enduser" in query:
            return self.named_end
        raise AssertionError(query)


# ----- names in the configuration and in SQL ------------------------------------


def test_sql_names_are_lower_cased_quoted_and_checked_again():
    assert adm.sql_names(["Standard CCM Super Users", "Voice Admins"]) == (
        "'standard ccm super users', 'voice admins'"
    )
    for bad in ("x' OR '1'='1", 'a"b', "a\\b", "a\nb", "a\x7fb", "", "x" * 129):
        with pytest.raises(ValueError):
            adm.sql_names([bad])
    with pytest.raises(ValueError):
        adm.sql_names([])


def test_queries_are_paged_ordered_by_a_unique_key_and_never_formatted():
    for query in (adm.APP_ADMINS_SQL, adm.END_ADMINS_SQL, adm.APP_NAMED_SQL, adm.END_NAMED_SQL, adm.GROUPS_SQL,
                  adm.APP_ROLES_SQL, adm.END_ROLES_SQL):
        assert "SELECT {paging}" in query
        assert "pkid" in query.strip().splitlines()[-1] and "ORDER BY" in query
    assert "eu.status = 1" in adm.END_ADMINS_SQL and "eu.status = 1" in adm.END_NAMED_SQL  # active users only
    filled = adm._sql(adm.APP_ADMINS_SQL, "{groups}", [SUPER])
    assert "{paging}" in filled and "IN ('standard ccm super users')" in filled


def test_config_defaults_and_checks():
    web = config.build({}).web
    assert web.admin_groups == (SUPER,) and web.admin_users == () and web.admin_refresh_seconds == 60
    web = config.build({"web.admin_groups": ["A", "a", " B "], "web.admin_users": ["axluser"]}).web
    assert web.admin_groups == ("A", "B") and web.admin_users == ("axluser",)  # duplicates ignoring case
    for key, value in (("web.admin_groups", ["x' OR 1=1 --"]), ("web.admin_users", ["a\\b"])):
        with pytest.raises(config.ConfigError, match="quotes"):
            config.build({key: value})
    with pytest.raises(config.ConfigError, match="from 30 to 300"):
        config.build({"web.admin_refresh_seconds": 10})
    with pytest.raises(config.ConfigError, match="from 30 to 300"):  # the list would go stale between reads
        config.build({"web.admin_refresh_seconds": 301})


# ----- building the list ----------------------------------------------------------


def test_rows_become_admins_of_both_kinds_with_their_groups():
    admins = adm.admins_from_rows(APP_ROWS, END_ROWS, groups=[SUPER, "Voice Admins"], now=0)
    assert [(a.kind, a.userid) for a in admins] == [
        ("application", "axluser"), ("application", "svcAXL"), ("end", "JDupont@Example.net")]
    axluser = admins.get("AXLUSER")
    assert axluser.groups == ("Standard CCM Super Users", "Voice Admins") and axluser.check == "AXL"
    jdupont = admins.get("jdupont@example.net")
    assert jdupont.userid == "JDupont@Example.net"  # CUCM's spelling is kept
    assert jdupont.display_name == "Jean Dupont" and jdupont.check == "UDS"
    assert admins.notes == ()


def test_an_id_of_both_kinds_is_left_out_and_noted():
    end = [*END_ROWS, {"mapid": "9", "userid": "AxlUser", "displayname": "Faux", "groupname": SUPER}]
    admins = adm.admins_from_rows(APP_ROWS, end, now=0)
    assert admins.get("axluser") is None and admins.get("svcaxl") is not None
    assert "axluser: exists as both an application user and an end user" in admins.notes[0]


def test_a_login_name_is_the_full_cucm_user_id():
    """As on Cisco Unified CM Administration: the user ID in full (case aside), no domain ever added."""
    admins = adm.admins_from_rows(APP_ROWS, END_ROWS, now=0)
    assert admins.get("AxlUser").userid == "axluser"
    assert admins.get("jdupont@example.net").userid == "JDupont@Example.net"
    assert admins.get("jdupont") is None and admins.get("jdupont@example") is None
    assert not hasattr(admins, "find")


def test_named_accounts_and_missing_groups_are_reported():
    named_app = [{"pk": "1", "userid": "ccmadministrator"}]
    named_end = [{"pk": "2", "userid": "JDupont@Example.net", "displayname": "Jean Dupont"}]
    admins = adm.admins_from_rows(
        APP_ROWS, END_ROWS, named_app, named_end,
        groups=[SUPER, "Typo Group"], users=["CCMAdministrator", "JDupont@example.net", "gone"],
        group_rows=[{"groupname": SUPER}], now=0,
    )
    assert admins.get("ccmadministrator").named and admins.get("ccmadministrator").groups == ()
    both = admins.get("jdupont@example.net")
    assert both.named and both.groups == ("Voice Admins",)  # named AND in a group: one entry
    assert admins.notes == (
        "web.admin_users: 'gone' is not an active CUCM user",
        "web.admin_groups: CUCM has no access control group 'Typo Group': nobody can log in through it",
    )


def test_load_skips_queries_it_does_not_need():
    axl = AdminAxl()
    admins = asyncio.run(adm.load_admins(axl, (SUPER,), ()))
    assert len(admins) == 3 and len(axl.queries) == 3  # app members, end members, group check
    axl = AdminAxl(named_app=[{"pk": "1", "userid": "axluser"}])
    admins = asyncio.run(adm.load_admins(axl, (), ("axluser",)))
    assert [a.userid for a in admins] == ["axluser"] and len(axl.queries) == 2
    assert all("'axluser'" in q for q in axl.queries)


def test_roles_are_read_by_configured_names_never_by_ids_from_cucm():
    """A CUCM user ID may contain an apostrophe or a backslash: it must not go into SQL."""
    end = [{"mapid": "4", "userid": "o'brien@example.net", "displayname": "Pat O'Brien", "groupname": SUPER},
           {"mapid": "5", "userid": "DOM\\jdoe", "displayname": "J Doe", "groupname": SUPER}]
    roles = [
        {"_kind": "end", "userid": "o'brien@example.net", "rolename": "Standard CCM End Users"},
        {"_kind": "end", "userid": "DOM\\jdoe", "rolename": "Standard CCM End Users"},
        {"_kind": "end", "userid": "axluser", "rolename": "Standard CCM End Users"},  # end-user row, app admin: ignored
        {"_kind": "application", "userid": "axluser", "rolename": "Standard AXL API Access"},
        {"_kind": "application", "userid": "someone-else", "rolename": "Standard AXL API Access"},  # not an admin
    ]
    axl = AdminAxl(end=end, roles=roles)
    admins = asyncio.run(adm.load_admins(axl, (SUPER,), ("ccmadministrator",)))
    axl.queries.clear()
    found = asyncio.run(adm.admin_roles(axl, admins, (SUPER,), ("ccmadministrator",)))
    assert found["o'brien@example.net"] == ("Standard CCM End Users",)
    assert found["dom\\jdoe"] == ("Standard CCM End Users",)
    assert "someone-else" not in found
    assert found["axluser"] == ("Standard AXL API Access",)  # the end-user query does not give app users roles
    assert len(axl.queries) == 2
    for query in axl.queries:
        assert "brien" not in query and "jdoe" not in query  # only configured names in the SQL
        assert "LOWER(g2.name) IN ('standard ccm super users')" in query and "'ccmadministrator'" in query
    assert "eu.status = 1" in axl.queries[1]


def test_role_warnings_are_hints_only():
    admins = adm.admins_from_rows(APP_ROWS, END_ROWS, now=0)
    axluser, jdupont = admins.get("axluser"), admins.get("jdupont@example.net")
    assert adm.role_warning(axluser, ("Standard AXL API Access", "Standard CCMADMIN Administration")) is None
    assert adm.role_warning(axluser, ("Standard AXL Read Only API Access",)) is None
    assert "no AXL role" in adm.role_warning(axluser, ("Standard CCMADMIN Administration",))
    assert adm.role_warning(jdupont, ("Standard CCM End Users",)) is None
    assert "Standard CCM End Users" in adm.role_warning(jdupont, ())


def test_changes_for_the_log():
    old = adm.admins_from_rows(APP_ROWS, END_ROWS, now=0)
    new = adm.admins_from_rows(APP_ROWS[:1], [*END_ROWS, {"mapid": "5", "userid": "cwhite", "groupname": SUPER}], now=0)
    assert adm.changes(old, new) == "added cwhite; removed svcAXL"
    assert adm.changes(old, old) is None
    assert adm.changes(None, old).startswith("added axluser")


# ----- the service keeps the list -----------------------------------------------


@pytest.fixture
def state(tmp_path):
    """A state on an AdminAxl (state.axl), as the service keeps it."""
    axl = AdminAxl()
    store = Store(tmp_path / "db")
    store.set_settings({"cucm.publisher": "p", "cucm.api_user": "x", "web.admin_groups": [SUPER, "Voice Admins"]},
                       secrets={CUCM_PASSWORD: "pw"})
    made = State(store, "https://svc.example.test", connect=lambda cfg, password: Clients(axl, None, None, None))
    made.clients, made.axl = Clients(axl, None, None, None), axl
    yield made
    store.close()


async def read(state):
    """One read, as the job makes it."""
    async with state._admins_lock:
        await state._read_admins()


def test_state_admin_is_stale_until_read_and_after_max_age(state, monkeypatch):
    assert state.admin("axluser", "application", "voice-pdm") is adm.STALE and not adm.STALE  # never read: nobody
    asyncio.run(read(state))
    assert state.admin("axluser", "application", "voice-pdm").kind == "application"
    assert state.admin("axluser", "end", "voice-pdm") is None  # same ID, other kind: not that admin
    assert state.admin("nobody", "end", "voice-pdm") is None and state.find_admin("nobody") is None
    clock = state.admins.loaded_at
    monkeypatch.setattr("voiceapps.server.time.monotonic", lambda: clock + ADMIN_MAX_AGE + 1)
    assert state.admin("axluser", "application", "voice-pdm") is adm.STALE and state.find_admin("axluser") is adm.STALE


def test_a_failed_read_keeps_the_last_list(state):
    axl = state.axl
    asyncio.run(read(state))
    axl.error = soap.CucmRateLimited("throttled")
    with pytest.raises(soap.CucmRateLimited):
        asyncio.run(read(state))
    assert len(state.admins) == 3


def _clock(monkeypatch, start=1000.0):
    now = [start]
    monkeypatch.setattr("voiceapps.server.time.monotonic", lambda: now[0])
    monkeypatch.setattr("voiceapps.cucm.admins.time.monotonic", lambda: now[0])
    return now


def test_callers_arriving_together_share_one_read_and_all_see_its_result(state, monkeypatch):
    """Three logins of an admin just added in CUCM: one read, and none of them is refused."""
    axl = state.axl
    now = _clock(monkeypatch)
    asyncio.run(read(state))
    now[0] += 11
    axl.end = [*END_ROWS, {"mapid": "5", "userid": "cwhite", "groupname": SUPER}]
    before = len(axl.queries)

    async def login():
        await state.reload_admins()
        return state.find_admin("cwhite")

    async def three_at_once():
        return await asyncio.gather(login(), login(), login())

    seen = asyncio.run(three_at_once())
    assert len(axl.queries) == before + 3  # one read (3 queries), not three reads
    assert all(a is not None and a.userid == "cwhite" for a in seen)


def test_reloads_are_rate_limited_and_failures_are_not_repeated(state, monkeypatch):
    axl = state.axl
    now = _clock(monkeypatch)
    asyncio.run(state.reload_admins())
    assert len(axl.queries) == 3
    asyncio.run(state.reload_admins())
    assert len(axl.queries) == 3  # read less than 10 s ago
    axl.error = soap.CucmRateLimited("throttled")
    now[0] += 11
    asyncio.run(state.reload_admins())  # fails quietly, keeps the list
    asyncio.run(state.reload_admins())  # and is not repeated at once
    assert len(axl.queries) == 4 and len(state.admins) == 3


def test_a_reload_waiting_for_the_jobs_failing_read_does_not_read_again(state, monkeypatch):
    """CUCM down: a login that misses must not add a second slow read after the job's."""
    axl = state.axl
    axl.error = soap.CucmRateLimited("throttled")
    _clock(monkeypatch)

    async def job_and_login():
        job = asyncio.create_task(read(state))
        await asyncio.sleep(0)  # the job holds the lock and is reading
        await state.reload_admins()
        with pytest.raises(soap.CucmRateLimited):
            await job

    asyncio.run(job_and_login())
    assert len(axl.queries) == 1


def test_changes_and_notes_are_logged_once(state, caplog):
    axl = state.axl
    axl.groups = [SUPER]  # "Voice Admins" missing in CUCM
    caplog.set_level(logging.INFO, logger="voiceapps.server")
    asyncio.run(read(state))
    asyncio.run(read(state))
    messages = [r.getMessage() for r in caplog.records]
    assert sum("3 account(s) may log in" in m for m in messages) == 1
    assert sum("no access control group 'Voice Admins'" in m for m in messages) == 1
    axl.app = APP_ROWS[:1]
    asyncio.run(read(state))
    assert "administrators: removed svcAXL" in caplog.records[-1].getMessage()
