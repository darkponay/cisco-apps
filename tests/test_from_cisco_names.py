"""deploy/from-cisco-names.py, on a made-up server: a temporary folder is its root; its users, its groups and its systemd are
a few lines of Python."""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import json
import os
import socket
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import pytest

from .test_install import bash, needs_bash, posix

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "deploy" / "from-cisco-names.py"
CUT_STEP = int(os.environ.get("CUT_STEP", "40"))
MARKER = "Phone Directories Manager"  # voicepdm.store.LINE_BY_PDM


def load():
    spec = importlib.util.spec_from_file_location("from_cisco_names", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    written, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    spec.loader.exec_module(module)
    sys.dont_write_bytecode = written
    return module


fcn = load()


class Server:
    """cisco-apps, cisco-pdm and cisco-stm installed as version 1.2 did it, and cisco-other, which is none of ours."""

    def __init__(self, root: Path) -> None:
        self.root, self.said, self.calls = root, [], []
        self.users = {"cisco-apps", "cisco-pdm", "cisco-stm", "cisco-other", "www-data"}
        self.groups = {"cisco-apps": {"www-data"}, "cisco-pdm": {"www-data"}, "cisco-stm": {"www-data"}, "cisco-other": set()}
        self.enabled = {"cisco-apps.service", "cisco-apps-install.socket", "cisco-pdm.service", "cisco-stm.service",
                        "cisco-stm-asterisk.service", "cisco-other-web.service"}
        self.running, self.breaks, self.cucm = set(self.enabled), "", True
        for name in ("tmp", "var/www", "usr/local/bin", "usr/local/sbin", "etc/systemd/system", "opt/voice-apps/src"):
            (root / name).mkdir(parents=True)
        self.write("/etc/machine-id", "0123456789abcdef0123456789abcdef\n")
        self.write("/etc/cisco-apps/cisco-apps.toml", "# cisco-apps' settings\nhost = \"svc.example.net\"\n")
        self.write("/etc/cisco-apps/install.toml", '# cisco-apps-install installs from:\nowners = ["darkponay", "example"]\n')
        for app in ("apps", "pdm", "stm"):
            name = f"cisco-{app}"
            self.write(f"/opt/{name}/venv/bin/{name}", f"#!/opt/{name}/venv/bin/python\n")
            self.write(f"/usr/local/bin/{name}", "a link\n")
            self.write(f"/etc/systemd/system/{name}.service", f"ExecStart=/opt/{name}/venv/bin/{name}\n")
            self.write(f"/etc/apache2/svc.d/{name}.conf", f"# {name}\n")
            self.write(f"/etc/apache2/svc-ssl.d/{name}-ssl.conf", f"ProxyPass unix:/run/{name}/http.sock\n")
            self.write(f"/etc/apache2/svc-ssl.d/{name}-ssl.conf.bak", "older\n")
            self.database(f"/var/lib/{name}/{name}.db")
        for app in ("pdm", "stm"):
            name = f"cisco-{app}"
            self.write(f"/etc/{name}/config.toml", (
                f"# Cisco {app.upper()}: the bootstrap file, /etc/{name}/config.toml. Its login is Cisco Apps'.\n[database]\n"
                f'path = "/var/lib/{name}/{name}.db"\n\n[web]\nlisten_socket = "/run/{name}/http.sock"\n'
                f'admin_base_url = "https://cisco-apps.example.net/{app}"\n'))
            self.write(f"/etc/cisco-apps.d/{name}.toml", f"# Cisco {app.upper()} on this host\nshared_login = true\norder = 7\n")
            self.write(f"/etc/cisco-apps.d/{name}.toml.bak", "older\n")
        self.write("/etc/systemd/system/cisco-apps-install.socket", "ListenStream=/run/cisco-apps-install.sock\n")
        self.write("/etc/systemd/system/cisco-apps-install@.service", "ExecStart=/usr/local/sbin/cisco-apps-install\n")
        self.write("/etc/systemd/system/cisco-apps.service.old", "older\n")
        self.write("/etc/systemd/system/cisco-stm-asterisk.service", "User=cisco-stm\n")
        self.write("/etc/systemd/system/cisco-other-web.service", "User=cisco-other\n")
        self.write("/etc/systemd/system/cisco-pdm.service.d/override.conf",
                   "[Service]\nEnvironment=CISCO_PDM_CONFIG=/etc/cisco-pdm/config.toml\nReadWritePaths=/srv/cisco-other\n")
        self.write("/etc/apache2/svc.d/local.conf", "<Location /pdm/phone/>\n    Require ip 192.0.2.0/24\n</Location>\n")
        self.write("/etc/apache2/svc.d/cisco-other.conf", "ProxyPass /other/ http://127.0.0.1:1/\n")
        self.write("/etc/apache2/svc.d/admin.conf", "# read before ours, then and now\n")
        self.write("/etc/apache2/sites-available/svc.conf", (
            "# placed by cisco-apps' deploy/install.sh (Cisco PDM: cisco-pdm.conf, X-Cisco-Pdm-Https)\n"
            "    SSLCertificateFile /etc/ssl/cisco-apps.pem\n"))
        self.write("/etc/tmpfiles.d/cisco-apps.conf", "d /run/cisco-apps.d/cisco-pdm 0750 cisco-apps cisco-pdm\n")
        self.write("/usr/local/sbin/cisco-apps-install", "#!/usr/bin/python3\n")
        self.write("/usr/local/sbin/cisco-apps-update", "#!/usr/bin/python3\n")
        self.write("/var/www/cisco-apps/cucm/ciscologo.gif", "GIF")
        self.write("/var/lib/cisco-apps-install/state.json", "{}")
        self.write("/var/backups/cisco-apps/cisco-pdm/backup.json", "{}")
        self.write("/opt/cisco-stm/asterisk/VERSION", "22.12.0\n")
        self.write("/var/lib/cisco-stm/asterisk/etc/asterisk.conf", (
            "; Generated by Cisco STM. Do not edit.\nastetcdir => /var/lib/cisco-stm/asterisk/etc\n"
            "astmoddir => /opt/cisco-stm/asterisk/lib/asterisk/modules\nastrundir => /run/cisco-stm-asterisk\n"))
        self.write("/var/lib/cisco-stm/asterisk/etc/pjsip.conf", (
            "; Generated by Cisco STM. Do not edit.\nuser_agent = Cisco STM\npassword = cisco-stm Cisco STM\n"))
        self.write("/var/lib/cisco-stm/asterisk/astdb.sqlite3", "kept")
        self.write("/opt/cisco-other/venv/bin/python", "python")
        self.write("/etc/cisco-other/config.toml", "# cisco-other\n")
        self.write("/etc/cron.d/pdm", "0 1 * * * cisco-pdm cisco-pdm check\n")
        with closing(sqlite3.connect(self.path("/var/lib/cisco-pdm/cisco-pdm.db"))) as db, db:
            db.execute("CREATE TABLE line_job (id INTEGER, state TEXT, changed_by TEXT, installation TEXT, in_flight_run_file TEXT)")
            db.execute("INSERT INTO line_job VALUES (1, 'started', 'Cisco PDM', ?, ?)", (
                self.installation("/var/lib/cisco-pdm/cisco-pdm.db"),
                str(self.path("/var/lib/cisco-pdm") / "line-services-runs" / "a.json")))
            db.execute("CREATE TABLE source (name TEXT)")
            db.execute("INSERT INTO source VALUES ('cisco-pdm@example.net, Cisco PDM')")

    def installation(self, database: str) -> str:
        """voicepdm.cucm.linejob.installation(), written again: the two must agree."""
        text = json.dumps(["0123456789abcdef0123456789abcdef", socket.gethostname(), str(self.path(database).resolve())],
                          ensure_ascii=False)
        return hashlib.sha256(text.encode()).hexdigest()[:16]

    def path(self, name: str) -> Path:
        return self.root / name.lstrip("/")

    def write(self, name: str, text: str) -> None:
        self.path(name).parent.mkdir(parents=True, exist_ok=True)
        self.path(name).write_bytes(text.encode())

    def read(self, name: str) -> str:
        return self.path(name).read_text(encoding="utf-8")

    def database(self, name: str) -> None:
        self.path(name).parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path(name))) as db, db:
            db.execute("CREATE TABLE setting (value TEXT)")
            db.execute("INSERT INTO setting VALUES (?)", (name,))

    def setting(self, name: str) -> str:
        with closing(sqlite3.connect(self.path(name))) as db:
            return db.execute("SELECT value FROM setting").fetchone()[0]

    def run(self, *args: str) -> tuple[int, str]:
        self.calls.append(args)
        if self.breaks and self.breaks in " ".join(args):
            return 1, "it breaks here"
        match args:
            case ("systemctl", "is-active", "--quiet", pattern):
                return (0 if any(unit.startswith(pattern.split("*")[0]) for unit in self.running) else 3), ""
            case ("systemctl", "is-enabled", "--quiet", unit):
                return int(unit not in self.enabled), ""
            case ("systemctl", "disable", "--now", unit):
                assert self.path(f"/etc/systemd/system/{unit}").exists()
                self.enabled.discard(unit)
                self.running.discard(unit)
            case ("systemctl", "daemon-reload"):
                pass
            case ("systemctl", "reset-failed", *names):
                assert names and not any("cisco-other" in name for name in names)
            case ("runuser", "-u", "cisco-apps", "--", "/opt/cisco-apps/venv/bin/cisco-apps", "settings", "--ready"):
                assert "cisco-apps.service" in self.running
                return (0, "") if self.cucm else (1, "CUCM does not answer")
            case ("getent", "passwd", name):
                return (0 if name in self.users else 2), ""
            case ("getent", "group", name):
                return (0 if name in self.groups else 2), ""
            case ("groupmod", "-n", new, old):
                self.groups[new] = self.groups.pop(old)
            case ("usermod", "-l", new, "-d", home, old):
                assert home == f"/var/lib/{new}" and not any(unit.startswith(old) for unit in self.running)
                self.users.remove(old)
                self.users.add(new)
            case _:
                raise AssertionError(args)
        return 0, ""

    def __call__(self, *args: str, answer: str = "y") -> int:
        return fcn.main(list(args), lambda: fcn.Move(self.root, self.run, self.said.append), lambda question: answer)

    def files(self) -> dict[str, bytes]:
        return {path.relative_to(self.root).as_posix(): path.read_bytes() for path in self.root.rglob("*") if path.is_file()}


@pytest.fixture
def server(tmp_path) -> Server:
    return Server(tmp_path / "root")


def test_check_and_a_no_change_nothing(server):
    before = server.files()
    assert server("--check") == 0
    assert server(answer="") == 1
    assert server.files() == before and "cisco-pdm.service" in server.running
    said = "\n".join(server.said)
    assert "cisco-apps, cisco-pdm, cisco-stm" in said and "calls in progress are cut" in said and "Nothing was changed" in said


def test_the_settings_and_the_databases_take_the_new_names(server):
    assert server() == 0
    for app in ("apps", "pdm", "stm"):
        assert server.setting(f"/var/lib/voice-{app}/voice-{app}.db") == f"/var/lib/cisco-{app}/cisco-{app}.db"
        assert not server.path(f"/etc/cisco-{app}").exists() and not server.path(f"/var/lib/cisco-{app}").exists()
    assert server.read("/etc/voice-apps/voice-apps.toml") == "# voice-apps' settings\nhost = \"svc.example.net\"\n"
    assert server.read("/etc/voice-apps/install.toml").endswith('owners = ["darkponay", "example"]\n')
    assert server.read("/etc/voice-pdm/config.toml") == (
        "# PDM: the bootstrap file, /etc/voice-pdm/config.toml. Its login is Voice Apps'.\n[database]\n"
        'path = "/var/lib/voice-pdm/voice-pdm.db"\n\n[web]\nlisten_socket = "/run/voice-pdm/http.sock"\n'
        'admin_base_url = "https://cisco-apps.example.net/pdm"\n')  # the administrator's host name is theirs
    assert sorted(path.name for path in server.path("/etc/voice-apps.d").iterdir()) == ["voice-pdm.toml", "voice-stm.toml"]
    assert server.read("/etc/voice-apps.d/voice-pdm.toml") == "# PDM on this host\nshared_login = true\norder = 7\n"
    assert server.read("/var/www/voice-apps/cucm/ciscologo.gif") == "GIF"


def test_a_database_that_is_elsewhere_stays_there(server):
    """And the administrator's lines for it, in the service (docs/reference.md of the applications)."""
    server.path("/srv/cisco-pdm").mkdir(parents=True)
    server.path("/var/lib/cisco-pdm/cisco-pdm.db").rename(server.path("/srv/cisco-pdm/cisco-pdm.db"))
    server.write("/etc/cisco-pdm/config.toml", '[database]\npath = "/srv/cisco-pdm/cisco-pdm.db"\n')
    server.write("/etc/systemd/system/cisco-pdm.service.d/override.conf", (
        "[Unit]\nAfter=cisco-apps.service cisco-stm-asterisk.service\n[Service]\nReadWritePaths=/srv/cisco-pdm /var/lib/cisco-pdm\n"
        "Environment=no_proxy=cisco-apps.example.net CISCO_PDM_CONFIG=/etc/cisco-pdm/config.toml\n"))
    assert server() == 0
    assert server.read("/etc/voice-pdm/config.toml") == '[database]\npath = "/srv/cisco-pdm/cisco-pdm.db"\n'
    assert server.read("/etc/systemd/system/voice-pdm.service.d/override.conf") == (
        "[Unit]\nAfter=voice-apps.service voice-stm-asterisk.service\n[Service]\nReadWritePaths=/srv/cisco-pdm /var/lib/voice-pdm\n"
        "Environment=no_proxy=cisco-apps.example.net VOICE_PDM_CONFIG=/etc/voice-pdm/config.toml\n")
    with closing(sqlite3.connect(server.path("/srv/cisco-pdm/cisco-pdm.db"))) as db:
        assert db.execute("SELECT changed_by FROM line_job").fetchone() == (MARKER,)


def test_a_database_with_another_name(server):
    server.path("/var/lib/cisco-pdm/cisco-pdm.db").rename(server.path("/var/lib/cisco-pdm/dirs.db"))
    server.write("/etc/cisco-pdm/config.toml", '[database]\npath = "/var/lib/cisco-pdm/dirs.db"\n')
    with closing(sqlite3.connect(server.path("/var/lib/cisco-pdm/dirs.db"))) as db, db:
        db.execute("UPDATE line_job SET installation = ?", (server.installation("/var/lib/cisco-pdm/dirs.db"),))
    assert server() == 0
    assert server.read("/etc/voice-pdm/config.toml") == '[database]\npath = "/var/lib/voice-pdm/dirs.db"\n'
    with closing(sqlite3.connect(server.path("/var/lib/voice-pdm/dirs.db"))) as db:
        assert db.execute("SELECT installation FROM line_job").fetchone() == (server.installation("/var/lib/voice-pdm/dirs.db"),)


def test_the_last_writes_of_a_database_go_with_it(server):
    for ending in ("-wal", "-shm"):
        server.write(f"/var/lib/cisco-stm/cisco-stm.db{ending}", ending)
    assert server() == 0
    assert server.read("/var/lib/voice-stm/voice-stm.db-wal") == "-wal"
    assert server.read("/var/lib/voice-stm/voice-stm.db-shm") == "-shm"


def test_pdm_finds_its_directory_sync_job_as_it_was(server):
    assert server() == 0
    with closing(sqlite3.connect(server.path("/var/lib/voice-pdm/voice-pdm.db"))) as db:
        row = db.execute("SELECT state, changed_by, installation, in_flight_run_file FROM line_job").fetchone()
        assert row == ("started", MARKER, server.installation("/var/lib/voice-pdm/voice-pdm.db"),
                       str(server.path("/var/lib/voice-pdm") / "line-services-runs" / "a.json"))
        assert db.execute("SELECT name FROM source").fetchone() == ("cisco-pdm@example.net, Cisco PDM",)  # typed by somebody


def test_a_job_started_on_another_server_stays_one_that_was(server):
    with closing(sqlite3.connect(server.path("/var/lib/cisco-pdm/cisco-pdm.db"))) as db, db:
        db.execute("UPDATE line_job SET installation = 'elsewhere', changed_by = 'admin'")
    assert server() == 0
    with closing(sqlite3.connect(server.path("/var/lib/voice-pdm/voice-pdm.db"))) as db:
        assert db.execute("SELECT installation, changed_by FROM line_job").fetchone() == ("elsewhere", "admin")


def test_an_older_pdm_without_that_job(server):
    with closing(sqlite3.connect(server.path("/var/lib/cisco-pdm/cisco-pdm.db"))) as db, db:
        db.execute("DROP TABLE line_job")
    assert server() == 0


def test_the_users_keep_their_number_and_apache_its_membership(server):
    assert server() == 0
    assert server.users == {"voice-apps", "voice-pdm", "voice-stm", "cisco-other", "www-data"}
    assert server.groups == {"voice-apps": {"www-data"}, "voice-pdm": {"www-data"}, "voice-stm": {"www-data"}, "cisco-other": set()}
    stops = [i for i, call in enumerate(server.calls) if "disable" in call]
    assert max(stops) < min(i for i, call in enumerate(server.calls) if call[0] in ("groupmod", "usermod"))


def test_the_old_services_and_apache_files_go(server):
    assert server() == 0
    assert server.enabled == server.running == {"cisco-other-web.service"}
    assert sorted(path.name for path in server.path("/etc/systemd/system").iterdir()) == [
        "cisco-other-web.service", "voice-pdm.service.d"]
    assert server.read("/etc/systemd/system/voice-pdm.service.d/override.conf") == (
        "[Service]\nEnvironment=VOICE_PDM_CONFIG=/etc/voice-pdm/config.toml\nReadWritePaths=/srv/cisco-other\n")
    assert sorted(path.name for path in server.path("/etc/apache2/svc.d").iterdir()) == [
        "admin.conf", "cisco-other.conf", "zz-local.conf"]  # "Require ip" is read after voice-pdm.conf's "Require all granted"
    assert list(server.path("/etc/apache2/svc-ssl.d").iterdir()) == []
    assert server.read("/etc/apache2/sites-available/svc.conf") == (
        "# placed by voice-apps' deploy/install.sh (PDM: voice-pdm.conf, X-Voice-Pdm-Https)\n"
        "    SSLCertificateFile /etc/ssl/cisco-apps.pem\n")
    for name in ("/etc/tmpfiles.d/cisco-apps.conf", "/usr/local/sbin/cisco-apps-install", "/usr/local/sbin/cisco-apps-update",
                 "/usr/local/bin/cisco-pdm", "/usr/local/bin/cisco-apps", "/var/lib/cisco-apps-install"):
        assert not server.path(name).exists(), name


def test_installations_from_the_pages_that_were_on(server):
    assert server() == 0
    assert not server.path("/etc/systemd/system/voice-apps-install.socket").exists()  # its installer turns them on


def test_installations_from_the_pages_that_were_off(server):
    server.enabled.discard("cisco-apps-install.socket")
    assert server() == 0
    assert server.path("/etc/systemd/system/voice-apps-install.socket").exists()  # there, not enabled: left so
    assert not server.path("/etc/systemd/system/cisco-apps-install.socket").exists()


def test_asterisk_is_not_compiled_again(server):
    assert server() == 0
    assert server.read("/opt/voice-stm/asterisk/VERSION") == "22.12.0\n"
    assert server.read("/var/lib/voice-stm/asterisk/astdb.sqlite3") == "kept"


def test_asterisk_keeps_the_configuration_that_it_accepted(server):
    """Written again from the database, it would hold what was saved and not applied. Only our names and folders change."""
    assert server() == 0
    assert server.read("/var/lib/voice-stm/asterisk/etc/asterisk.conf") == (
        "; Generated by STM. Do not edit.\nastetcdir => /var/lib/voice-stm/asterisk/etc\n"
        "astmoddir => /opt/voice-stm/asterisk/lib/asterisk/modules\nastrundir => /run/voice-stm-asterisk\n")
    assert server.read("/var/lib/voice-stm/asterisk/etc/pjsip.conf") == (
        "; Generated by STM. Do not edit.\nuser_agent = voice-stm\npassword = cisco-stm Cisco STM\n")


def test_what_is_changed_is_copied_first(server):
    before = {name: data for name, data in server.files().items()
              if name.startswith(("etc/cisco-apps", "etc/cisco-pdm", "etc/cisco-stm", "var/lib/cisco-pdm", "etc/apache2/svc",
                                  "etc/systemd/system/cisco-pdm")) and name not in (
                  "etc/apache2/svc.d/admin.conf", "etc/apache2/svc.d/cisco-other.conf")}
    assert server() == 0
    after = server.files()
    assert len(before) > 15 and all(after[f"var/backups/cisco-names/{name}"] == data for name, data in before.items())
    if os.name == "posix":
        assert server.path("/var/backups/cisco-names").stat().st_mode & 0o777 == 0o700


def test_nothing_else_of_the_server_is_touched(server):
    others = {name: data for name, data in server.files().items() if "cisco-other" in name}
    assert server() == 0
    after = server.files()
    assert len(others) == 4 and all(after[name] == data for name, data in others.items())
    assert not any("cisco-other" in " ".join(call) for call in server.calls)


@pytest.mark.parametrize("where", ["groupmod -n voice-pdm", "usermod -l voice-stm", "daemon-reload",
                                   "disable --now cisco-stm.service"])
def test_a_move_that_was_cut_is_run_again(server, where, capsys):
    server.enabled.discard("cisco-apps-install.socket")  # also remembered from the first time
    server.breaks = where
    assert server() == 1
    assert "it breaks here" in capsys.readouterr().err
    server.breaks = ""
    assert server() == 0
    assert server.setting("/var/lib/voice-stm/voice-stm.db") == "/var/lib/cisco-stm/cisco-stm.db"
    assert server.users == {"voice-apps", "voice-pdm", "voice-stm", "cisco-other", "www-data"}
    assert server.path("/etc/systemd/system/voice-apps-install.socket").exists()
    assert server.read("/var/backups/cisco-names/etc/cisco-pdm/config.toml").startswith("# Cisco PDM")
    assert {name for name in server.files() if name.startswith(("etc/", "var/lib/")) and "cisco-" in name} == {
        "etc/apache2/svc.d/cisco-other.conf", "etc/cisco-other/config.toml", "etc/systemd/system/cisco-other-web.service"}


class Cut(BaseException):
    pass


def moved_after_a_cut(root: Path, before: int) -> tuple[dict[str, bytes], bool]:
    """The server's files once the move, cut just before its change number `before`, was run again; and whether it was cut."""
    server, count = Server(root), 0
    server.enabled.discard("cisco-apps-install.socket")

    def counted(function):
        def call(*args, **kwargs):
            nonlocal count
            count += 1
            if count == before:
                raise Cut
            return function(*args, **kwargs)
        return call

    with pytest.MonkeyPatch.context() as patch:
        for name in ("rename", "replace", "unlink", "write_bytes", "mkdir", "chmod"):
            patch.setattr(Path, name, counted(getattr(Path, name)))
        for name in ("copy2", "copystat", "rmtree"):
            patch.setattr(fcn.shutil, name, counted(getattr(fcn.shutil, name)))
        patch.setattr(server, "run", counted(server.run))
        with contextlib.suppress(Cut):
            assert server("--yes") == 0
    cut = count == before
    assert server("--yes") == 0
    files = {name: data for name, data in server.files().items() if not name.endswith(".db")}
    with closing(sqlite3.connect(server.path("/var/lib/voice-pdm/voice-pdm.db"))) as db:
        row = db.execute("SELECT state, changed_by, installation FROM line_job").fetchone()
    assert row == ("started", MARKER, server.installation("/var/lib/voice-pdm/voice-pdm.db"))
    assert server.setting("/var/lib/voice-stm/voice-stm.db") == "/var/lib/cisco-stm/cisco-stm.db"
    assert server.setting("/var/backups/cisco-names/var/lib/cisco-stm/cisco-stm.db") == "/var/lib/cisco-stm/cisco-stm.db"
    assert server.users == {"voice-apps", "voice-pdm", "voice-stm", "cisco-other", "www-data"}
    assert server.enabled == {"cisco-other-web.service"}
    return files, cut


@pytest.mark.parametrize("first", range(1, 9))
def test_a_move_cut_anywhere_and_run_again_ends_the_same(tmp_path, first):
    """Every 40th change here, from another one each time (CUT_STEP=8 in the environment: all of them)."""
    whole, _ = moved_after_a_cut(tmp_path / "whole", 0)
    assert len(whole) > 40
    for before in range(first * CUT_STEP // 8 + 1, 1000, CUT_STEP):
        files, cut = moved_after_a_cut(tmp_path / str(before), before)
        assert files == whole, before
        if not cut:
            return
    raise AssertionError("it never ends")


def test_a_second_run_has_nothing_to_do(server):
    assert server() == 0
    after = server.files()
    assert server() == 0
    assert server.files() == after and server.said[-1].startswith("Nothing here has the old names")


def refused(server, capsys, words: str) -> None:
    before = server.files()
    assert server("--yes") == 1
    assert words in capsys.readouterr().err
    assert server.files() == before and not any("disable" in call for call in server.calls)


def test_an_application_it_does_not_know_stops_it(server, capsys):
    server.write("/etc/cisco-apps.d/cisco-other.toml", "shared_login = true\n")
    refused(server, capsys, "cisco-other: not an application this script knows")


def test_an_installation_in_progress_stops_it(server, capsys):
    server.running.add("cisco-apps-install@4.service")
    refused(server, capsys, "an installation is in progress")


def test_both_names_side_by_side_stop_it(server, capsys):
    server.write("/var/lib/voice-pdm/voice-pdm.db", "")
    refused(server, capsys, "/var/lib/cisco-pdm and /var/lib/voice-pdm are both there")


@pytest.mark.parametrize("what", ["users", "groups"])
def test_both_users_side_by_side_stop_it(server, capsys, what):
    """userdel leaves a group that has another member, Apache's www-data."""
    server.users.add("voice-stm") if what == "users" else server.groups.update({"voice-stm": {"www-data"}})
    refused(server, capsys, "userdel voice-stm; groupdel voice-stm")


def test_a_file_that_cannot_take_its_new_name_stops_it(server, capsys):
    server.write("/etc/apache2/svc.d/zz-local.conf", "")
    refused(server, capsys, "zz-local.conf is taken")


def test_cucm_that_does_not_answer_stops_it(server, capsys):
    """PDM's installer would refuse to go on, with the old PDM gone."""
    server.cucm = False
    refused(server, capsys, "CUCM must work in Cisco Apps first, or PDM could not be installed again: CUCM does not answer")


def test_files_of_the_administrator_that_apache_reads_in_another_order_now(server):
    server.write("/etc/apache2/svc.d/cisco-phones.conf", "<Location /pdm/phone/>\n    Require ip 192.0.2.0/24\n</Location>\n")
    server.write("/etc/apache2/svc.d/voice-local.conf", "")
    assert server() == 0
    said = "\n".join(server.said)
    assert "cisco-phones.conf was read after files of the applications" in said and "voice-local.conf was read after" in said
    assert "admin.conf" not in said and server.path("/etc/apache2/svc.d/cisco-phones.conf").exists()


def test_another_application_that_uses_something_of_cisco_apps_is_named_before_the_question(server):
    server.write("/etc/systemd/system/cisco-other-web.service", "[Unit]\n# with cisco-apps\nRequires=cisco-apps.service\n")
    server.write("/etc/apache2/svc.d/cisco-other.conf", "# as cisco-apps does\nProxyPass /other/ http://127.0.0.1:1/\n")
    assert server("--check") == 0
    said = "\n".join(server.said)
    assert "What they do stops working" in said and "- /etc/systemd/system/cisco-other-web.service" in said
    assert "- /etc/cron.d/pdm" in said and "cisco-other.conf" not in said and "cisco-pdm.service" not in said


def test_an_unreadable_state_is_said(server, capsys):
    server.write("/var/backups/cisco-names/state.json", "")
    assert server("--check") == 1
    assert "state.json cannot be read" in capsys.readouterr().err


def test_a_full_disk_stops_it(server, capsys, monkeypatch):
    monkeypatch.setattr(fcn.shutil, "disk_usage", lambda path: fcn.shutil._ntuple_diskusage(10**9, 10**9, 1000))
    refused(server, capsys, "not enough space")


def test_what_to_do_next_is_said(server):
    assert server() == 0
    said = "\n".join(server.said)
    assert f"bash {posix(ROOT / 'deploy' / 'install.sh')}" in said
    assert "voice-apps-install https://github.com/darkponay/voice-pdm" in said and "/voice-stm" in said and "/voice-clm" not in said
    assert "- /etc/cron.d/pdm" in said and "- /etc/apache2/sites-available/svc.conf" in said  # its certificate's name
    assert "zz-local.conf" in said and "from-cisco-names.py --clean" in said


def test_clean_removes_what_is_left(server, capsys):
    assert server("--clean") == 1
    assert "not moved to the new names yet" in capsys.readouterr().err
    assert server() == 0
    assert server("--clean") == 1
    assert "Voice Apps is not installed yet" in capsys.readouterr().err
    for app in ("apps", "pdm"):
        server.write(f"/opt/voice-{app}/venv/bin/python", "")
    server.write("/var/backups/cisco-apps/cisco-other/database", "its own")
    assert server("--clean", answer="n") == 0
    assert server.path("/opt/cisco-pdm").exists()
    assert "voice-stm is not installed. What it needs stays" in "\n".join(server.said)
    assert server("--clean") == 0
    for name in ("/opt/cisco-apps", "/opt/cisco-pdm", "/opt/cisco-stm", "/var/backups/cisco-apps/cisco-pdm",
                 "/var/backups/cisco-names"):
        assert not server.path(name).exists(), name
    assert server.path("/opt/cisco-other/venv/bin/python").exists() and server.path("/opt/voice-stm/asterisk/VERSION").exists()
    assert server.path("/var/backups/cisco-apps/cisco-other/database").exists()


@needs_bash
def test_the_installer_stops_on_a_server_with_the_old_names(tmp_path):
    (tmp_path / "cisco-apps").mkdir()
    done = bash(tmp_path, f'OLD_NAMES=("{posix(tmp_path)}/none" "{posix(tmp_path)}/cisco-apps"); old_names; echo went on')
    assert done.returncode == 1 and "went on" not in done.stdout
    assert "from-cisco-names.py" in done.stderr + done.stdout and "From the old names" in done.stderr + done.stdout
    done = bash(tmp_path, f'OLD_NAMES=("{posix(tmp_path)}/none"); old_names; echo went on')
    assert done.returncode == 0 and "went on" in done.stdout


def test_the_commands_of_the_documentation_are_these():
    setup = (ROOT / "docs" / "setup.md").read_text(encoding="utf-8").split("### From the old names", 1)[1].split("\n## ", 1)[0]
    for words in ("deploy/from-cisco-names.py --check\n", "deploy/from-cisco-names.py\n", "deploy/from-cisco-names.py --clean\n",
                  "bash /opt/voice-apps/src/deploy/install.sh\n", "voice-apps-install https://github.com/darkponay/voice-pdm\n"):
        assert words in setup
    assert SCRIPT.name in (ROOT / "deploy" / "install.sh").read_text(encoding="utf-8")
