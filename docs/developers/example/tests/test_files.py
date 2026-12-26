"""The settings file, the database and the command line."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from ciscoapps_client.testing import FakeCiscoApps

from ciscohello import cli
from ciscohello.config import ConfigError, load
from ciscohello.store import MIGRATIONS, Store, StoreError

EXAMPLE = Path(__file__).parents[1] / "config.example.toml"


def written(folder, old="", new=""):
    """The example of the settings file, with `old` replaced, and its database in `folder`."""
    text = EXAMPLE.read_text(encoding="utf-8").replace("/var/lib/cisco-hello", folder.as_posix())
    assert old in text
    path = folder / "config.toml"
    path.write_text(text.replace(old, new), encoding="utf-8")
    return path


def test_the_example_of_the_settings_file_is_complete():
    config = load(EXAMPLE)
    assert config.admin_base_url == "https://svc.example.net/hello"
    assert config.database.as_posix() == "/var/lib/cisco-hello/cisco-hello.db"


@pytest.mark.parametrize("old, new, reason", [
    ("listen_socket", "listen_soket", "web.listen_socket is missing, web.listen_soket is unknown"),
    ('"https://', '"http://', "must be an https address"),
    ("[web]", "[web", "config.toml: "),
])
def test_a_mistake_in_the_settings_file_is_said(tmp_path, capsys, old, new, reason):
    path = written(tmp_path, old, new)
    with pytest.raises(ConfigError, match=reason):
        load(path)
    assert cli.main(["--config", str(path), "settings"]) == 2 and "error: " in capsys.readouterr().err


def test_the_database_says_its_version_and_refuses_a_newer_one(tmp_path):
    path = tmp_path / "test.db"
    Store(path).set_greeting("Good morning", "bjones")
    assert Store(path).greeting().text == "Good morning"  # opened again: nothing is lost
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
        db.execute(f"PRAGMA user_version = {len(MIGRATIONS) + 1}")
    with pytest.raises(StoreError, match="newer version"):
        Store(path)


def test_the_commands(tmp_path, capsys, monkeypatch):
    fake = FakeCiscoApps("cisco-hello")
    monkeypatch.setattr(cli, "CiscoApps", lambda key: fake.client())
    path = str(written(tmp_path))
    assert cli.main(["--config", path, "settings"]) == 0 and "not set yet" in capsys.readouterr().out
    assert cli.main(["--config", path, "check"]) == 0 and "Cisco Apps answers" in capsys.readouterr().out
    fake.down = True
    assert cli.main(["--config", path, "check"]) == 1 and "systemctl status cisco-apps" in capsys.readouterr().out
