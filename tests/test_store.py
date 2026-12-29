import os
import sqlite3
import stat
import threading
from dataclasses import replace

import pytest

from voiceapps_client.systems import System

from voiceapps.store import MIGRATIONS, Store, StoreError


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "voice-apps.db")
    yield s
    s.close()


def test_a_new_database_has_the_tables_of_every_migration(store):
    db = store._db
    assert db.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS) == 2
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
    assert {name: [r[1] for r in db.execute(f"PRAGMA table_info({name})")] for name in tables} == {
        "connected_system": ["id", "name", "kind", "address", "auth", "user", "check_certificate", "secret", "secret_at",
                             "secret_by", "changed_at", "changed_by"],
        "last_login": ["userid", "at", "address"],
        "login_failure": ["userid", "count", "last_at"],
        "meta": ["key", "value"],
        "secret": ["name", "value", "set_at", "set_by"],
        "setting": ["key", "value", "set_at", "set_by"],
        "setup_code": ["id", "digest", "expires_at"],
    }
    assert store.settings_version() == store.settings_version(systems=True) == 1


def test_a_database_of_1_4_gets_the_connected_systems_and_loses_nothing(tmp_path, monkeypatch):
    path = tmp_path / "voice-apps.db"
    monkeypatch.setattr("voiceapps.store.MIGRATIONS", MIGRATIONS[:1])
    old = Store(path)
    old.set_settings({"web.timezone": "Europe/Paris"}, secrets={"cucm_password": "pw"})
    old.close()
    monkeypatch.undo()
    store = Store(path)
    assert store.settings() == {"web.timezone": "Europe/Paris"} and store.secret("cucm_password") == "pw"
    assert store.systems() == store.systems_given() == [] and store.settings_version(systems=True) == 2
    store.close()


HOME = System("id-1", "Home", "home-assistant", "http://192.0.2.50:8123", "token", secret="a-token")


def test_the_connected_systems_and_their_secrets_apart(store):
    store.save_system(HOME, "bjones", new_secret=True)
    store.save_system(System("id-2", "garage gate", "http", "https://192.0.2.40", check_certificate=False), "asmith")
    gate, home = store.systems()  # by name, whatever the case
    assert (gate.system.name, gate.secret_info, gate.changed[1]) == ("garage gate", None, "asmith")
    assert home.system == replace(HOME, secret="") and home.secret_info[1] == "bjones"
    assert [s.secret for s in store.systems_given()] == ["", "a-token"] and store.systems_given()[1] == HOME
    assert gate.system.check_certificate is False and home.system.check_certificate is True
    # Saved again: the secret that is kept stays, and says who set it.
    store.save_system(replace(HOME, name="House", secret=""), "asmith")
    house = store.systems()[1]
    assert (house.system.name, house.secret_info, house.changed[1]) == ("House", home.secret_info, "asmith")
    assert store.systems_given()[1].secret == "a-token"
    store.save_system(replace(HOME, auth="none", secret=""), "asmith", new_secret=True)
    assert store.systems()[1].secret_info is None and store.systems_given()[1].secret == ""


def test_two_connected_systems_never_have_the_same_name(store):
    store.save_system(HOME, new_secret=True)
    with pytest.raises(sqlite3.IntegrityError):
        store.save_system(replace(HOME, id="id-2", name="HOME"))
    assert store.systems_given() == [HOME] and store.settings_version(systems=True) == 2


def test_only_the_applications_with_the_systems_see_them_change(store):
    seen = [store.settings_version(systems=True)]
    for change in (lambda: store.save_system(HOME, new_secret=True), lambda: store.save_system(replace(HOME, name="House")),
                   lambda: store.delete_systems(["id-1", "gone"])):
        change()
        seen.append(store.settings_version(systems=True))
    assert seen == [1, 2, 3, 4] and store.settings_version() == 1 and store.systems() == []
    store.set_settings({"web.timezone": "UTC"})
    assert (store.settings_version(), store.settings_version(systems=True)) == (2, 5)


def test_only_what_the_applications_get_makes_a_new_version(store):
    """The applications read the settings again when the version changed: not for a login, nor for who may log in."""
    store.check_setup_code(store.new_setup_code())
    store.use_setup_code()
    store.record_login_failure("BJones", 1, 2e9)
    store.clear_login_failure("bjones")
    store.record_login("bjones", "2026-11-30T08:00:00+00:00", "192.0.2.7")
    store.set_settings({"web.admin_users": ["bjones"]}, by="bjones")
    assert store.settings_version() == 1
    store.set_settings({"web.timezone": "Europe/Paris"}, by="bjones", secrets={"cucm_password": "pw"})
    assert store.settings_version() == 2


def test_reopen_keeps_data(tmp_path):
    path = tmp_path / "voice-apps.db"
    s = Store(path)
    s.set_settings({"web.timezone": "Europe/Paris"}, secrets={"cucm_password": "pw"})
    s.close()
    s = Store(path)
    assert s.settings() == {"web.timezone": "Europe/Paris"} and s.secret("cucm_password") == "pw"
    s.close()


def test_failed_write_changes_nothing(store):
    store.set_settings({"cucm.publisher": "a.example.test"})
    with pytest.raises(StoreError, match="cannot be empty"):
        store.set_settings({"cucm.publisher": "b.example.test", "web.timezone": "UTC"},
                           secrets={"cucm_password": ""})
    assert store.settings() == {"cucm.publisher": "a.example.test"} and store.secret("cucm_password") is None


def test_logins_and_failure_streaks_are_kept_by_casefolded_user_id(store):
    assert store.record_login("BJones", "2026-11-30T08:00:00+00:00", "192.0.2.7") is None  # the first one
    assert store.record_login("bjones", "2026-11-30T09:00:00+00:00", "192.0.2.8") == (
        "2026-11-30T08:00:00+00:00", "192.0.2.7")  # the one before
    store.record_login_failure("JDoe", 1, 100.0)
    store.record_login_failure("jdoe", 2, 200.0)
    store.record_login_failure("asmith", 1, 50.0)
    assert sorted(store.login_failures(0)) == [("asmith", 1, 50.0), ("jdoe", 2, 200.0)]
    assert store.login_failures(100.0) == [("jdoe", 2, 200.0)]  # older streaks are deleted
    assert store._read("SELECT COUNT(*) FROM login_failure")[0][0] == 1
    store.clear_login_failure("JDOE")
    assert store.login_failures(0) == []


def test_two_stores_on_one_new_file_migrate_once(tmp_path):
    a, b = Store(tmp_path / "x.db"), Store(tmp_path / "x.db")
    a.set_settings({"web.timezone": "Europe/Paris"})
    assert b.settings() == {"web.timezone": "Europe/Paris"}
    a.close()
    b.close()


def test_concurrent_first_opens(tmp_path):
    errors = []

    def open_and_close(path):
        try:
            Store(path).close()
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    for n in range(10):
        path = tmp_path / f"c{n}.db"
        threads = [threading.Thread(target=open_and_close, args=(path,)) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    assert errors == []


def test_database_folder_that_cannot_be_created(tmp_path):
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("")
    with pytest.raises(StoreError, match="cannot create the database folder"):
        Store(blocker / "voice-apps.db")


def test_the_database_is_readable_by_its_owner_only(tmp_path):
    path = tmp_path / "voice-apps.db"
    Store(path).close()
    os.chmod(path, 0o644)
    s = Store(path)  # opened again: made private (it holds passwords)
    try:
        if os.name == "posix":
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
    finally:
        s.close()


def test_a_database_of_a_newer_version_is_refused_and_left_as_it_is(tmp_path):
    path = tmp_path / "voice-apps.db"
    Store(path).close()
    db = sqlite3.connect(path)
    db.execute(f"PRAGMA user_version = {len(MIGRATIONS) + 1}")
    db.close()
    with pytest.raises(StoreError, match="created by a newer version of Voice Apps"):
        Store(path)
    db = sqlite3.connect(path)
    try:
        assert db.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS) + 1
    finally:
        db.close()
