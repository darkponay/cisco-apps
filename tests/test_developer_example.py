"""The developers' guide (docs/developers/README.md) and its example application (docs/developers/example) cannot rot:
the example is installed by cisco-apps-install on a made-up server, with its own installer in bash; its pages are opened
behind the real login service and behind the library's stand-in; the guide's tree and its commands are the real ones."""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import httpx
import pytest
from ciscoapps_client import COOKIE, CiscoApps
from ciscoapps_client.testing import FakeCiscoApps
from starlette.testclient import TestClient

from ciscoapps.private import Private
from ciscoapps.products import read_product
from tests.fake_host import FakeHost, cai, put
from tests.fakes import END_USER, SITE
from tests.test_docs_layout import headings
from tests.test_install import bash as cisco_apps_installer
from tests.test_install import snippets
from tests.test_update import SHARE, cau

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "docs" / "developers" / "README.md"
CONTRACT = ROOT / "docs" / "developers" / "contract.md"
EXAMPLE = ROOT / "docs" / "developers" / "example"
WEB = EXAMPLE / "src" / "ciscohello" / "web"
INSTALL = EXAMPLE / "deploy" / "install.sh"
APP = "cisco-hello"
VERSION = tomllib.loads((EXAMPLE / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
MARKER = "X-Cisco-Hello-Https"
BASH = shutil.which("bash")
needs_bash = pytest.mark.skipif(BASH is None, reason="no bash here")

sys.path.insert(0, str(EXAMPLE / "src"))
from ciscohello import cli  # noqa: E402
from ciscohello.config import Config  # noqa: E402
from ciscohello.server import State, create_app  # noqa: E402
from ciscohello.store import Store  # noqa: E402
from ciscohello.web.views import Views  # noqa: E402

TOO_MANY = "Too many fields. Maximum number of fields is 4."  # Starlette's, for max_fields=4 in views.py
LEFT_OUT = {"__pycache__", ".pytest_cache", ".venv", ".git"}


def read(name: str) -> str:
    return (EXAMPLE / name).read_text(encoding="utf-8")


def example_files(folder: Path = EXAMPLE) -> dict[str, str]:
    """The example's files: what a repository of it holds."""
    return {path.relative_to(folder).as_posix(): path.read_text(encoding="utf-8") for path in sorted(folder.rglob("*"))
            if path.is_file() and not LEFT_OUT & set(path.relative_to(folder).parts)}


def changed(files: dict[str, str], name: str, old: str, new: str) -> dict[str, str]:
    assert old in files[name], (name, old)
    return {**files, name: files[name].replace(old, new)}


def snapshot(folder: Path) -> dict[str, bytes]:
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in sorted(folder.rglob("*")) if path.is_file()}


def fences(path: Path, language: str) -> list[str]:
    return re.findall(rf"^```{language}\n(.*?)^```$", path.read_text(encoding="utf-8"), re.M | re.S)


# ----- a made-up server where the example's own installer runs, in bash ------------------------------------------

CISCO_APPS_UPDATE = """#!/usr/bin/env bash
case "${1:-}" in
    --require) [ "$2" -le "${FAKE_LEVEL:-7}" ] ;;
    --site) echo "${FAKE_SITE-svc}" ;;
    --host) echo "${FAKE_HOST-svc.example.net}" ;;
    "") echo "cisco-apps-update" >> "$FAKE_LOG" ;;
esac
"""
PIP = """#!/usr/bin/env bash
for last; do :; done
venv=$(dirname "$(dirname "$0")")
name=$(sed -n 's/^name = "\\(.*\\)"$/\\1/p' "$last/pyproject.toml")
version=$(sed -n 's/^version = "\\(.*\\)"$/\\1/p' "$last/pyproject.toml")
echo "pip $name $version" >> "$FAKE_LOG"
if [ "${FAKE_FAILS:-}" = "pip $name" ]; then echo "ERROR: No matching distribution found for starlette" >&2; exit 1; fi
[ -n "$name" ] && [ ! -e "$last/build" ] || exit 1
site=$venv/lib/python3.13/site-packages
rm -rf "$site/${name//-/_}"-*.dist-info
mkdir -p "$site/${name//-/_}-$version.dist-info"
printf 'Name: %s\\nVersion: %s\\n' "$name" "$version" > "$site/${name//-/_}-$version.dist-info/METADATA"
"""
# After the script's own lines but the last one, main: its paths go into the made-up server, the folder where bash runs,
# and the commands that change a server are functions.
FAKES = r"""
for name in SRC VENV CONFIG UNIT APACHE PRODUCT COMMAND CISCO_APPS CISCO_APPS_CLIENT; do
    printf -v "$name" '%s%s' "$PWD" "${!name}"
done
PAUSE=0
R=$PWD
log() { printf '%s\n' "${*//$R/}" >> "$FAKE_LOG"; }
fails() { [ "${FAKE_FAILS:-}" = "$1" ]; }

id() { if [ "$*" = -u ]; then echo "${FAKE_UID:-0}"; else cat "$R/etc/www-data"; fi; }
getent() { grep -x "$2" "$R/etc/users"; }
useradd() { log useradd "$@"; echo "${*: -1}" >> "$R/etc/users"; }
usermod() { log usermod "$@"; echo "www-data $2" > "$R/etc/www-data"; }
install() { log install "$2" "$4:$6" "${*: -1}"; cp "${@: -2:1}" "${*: -1}"; }
ln() { log ln "$@"; printf '%s' "${2#"$R"}" > "$3"; }
chmod() { log chmod "$@"; }
python3() {
    log python3 "$@"
    mkdir -p "$3/bin"
    printf '#!/usr/bin/env bash\n' > "$3/bin/python"
    cp "$FAKE_PIP" "$3/bin/pip"
}
systemctl() {
    log systemctl "$@"
    case "$1" in
        restart) ! fails "restart $2" ;;
        is-active) ! fails start ;;
    esac
}
started() { [ "$(listen_socket)" = "/run/$APP/http.sock" ] && systemctl is-active --quiet "$APP"; }
journalctl() { echo "the last lines of its log"; }
apache2ctl() {
    if grep -rl BROKEN "$APACHE"; then echo "Syntax error"; return 1; fi
}
runuser() {   # as many refusals as FAKE_LOGIN says, then the command would answer
    log runuser "$1" "$2"
    [ "$(grep -c '^runuser' "$FAKE_LOG")" -gt "${FAKE_LOGIN:-0}" ] || { echo "Login: no answer"; return 1; }
}
"""


class Server(FakeHost):
    """The made-up server of the other tests, but the application's installer is the example's real one, and its database
    is made by the example's real code. `env` makes something go wrong: see the fakes above."""

    app = APP

    def __init__(self, folder: Path) -> None:
        super().__init__(folder)
        self.env: dict[str, str] = {}
        self.fake = folder / "fake"
        put(self.fake, {"pip": PIP, "log": ""})
        put(self.root, {"usr/local/sbin/cisco-apps-update": CISCO_APPS_UPDATE, "usr/local/bin/other": "",
                        "etc/users": "root\n", "etc/www-data": "www-data\n", "opt/cisco-apps/src/client/build/old.py": "",
                        "opt/cisco-apps/src/client/pyproject.toml": (ROOT / "client/pyproject.toml").read_text("utf-8")})
        for name in (self.fake / "pip", self.path("/usr/local/sbin/cisco-apps-update")):
            name.chmod(0o755)

    def bash(self, code: Path, *options: str) -> subprocess.CompletedProcess:
        """deploy/install.sh of the folder `code`, on this server."""
        script = (code / "deploy" / "install.sh").read_text(encoding="utf-8")
        assert script.endswith("\nmain\n")
        body = script[:-len("main\n")] + f"CODE='{code.as_posix()}'\n" + FAKES + "main\n"
        put(self.fake, {"install.sh": body, "log": ""})
        env = {**os.environ, "FAKE_LOG": (self.fake / "log").as_posix(), "FAKE_PIP": (self.fake / "pip").as_posix(),
               **self.env}
        return subprocess.run([BASH, (self.fake / "install.sh").as_posix(), *options], cwd=self.root, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
                              stdin=subprocess.DEVNULL, timeout=100)

    def asked(self) -> list[str]:
        """The commands of the last installer."""
        return (self.fake / "log").read_text(encoding="utf-8").splitlines()

    def _installer(self, code: Path) -> tuple[int, str]:
        done = self.bash(code)
        for line in self.asked():
            verb, _, unit = line.removeprefix("systemctl ").partition(" ")
            if line.startswith("systemctl ") and verb == "restart":
                self.start(unit)
            elif line.startswith("systemctl ") and verb == "enable":
                self.units.setdefault(unit, type(self.units["apache2"])()).enabled = True
        return done.returncode, done.stdout

    def life(self, app: str) -> str:
        """A file "life" in the version's folder says how its service behaves, as in the other tests."""
        said = super().life(app)
        return "runs" if app == self.app and said == "silent" and self.path(f"/opt/{app}/src").is_dir() else said

    def start(self, app: str) -> bool:
        if super().start(app) and app == self.app:
            database = self.path(f"/var/lib/{app}/{app}.db")
            database.parent.mkdir(parents=True, exist_ok=True)
            code = "import pathlib, sys; from ciscohello.store import Store; Store(pathlib.Path(sys.argv[1]))"
            env = {**os.environ, "PYTHONPATH": str(self.path(f"/opt/{app}/src/src")), "PYTHONDONTWRITEBYTECODE": "1"}
            done = subprocess.run([sys.executable, "-c", code, str(database)], env=env, capture_output=True, timeout=60)
            self.units[app].active = done.returncode == 0
        return self.units[app].active

    def install_files(self, files: dict[str, str]) -> dict:
        """cisco-apps-install --folder, on these files: what the page shows of the end."""
        folder = self.root / "root" / self.app
        shutil.rmtree(folder, ignore_errors=True)
        put(folder, files)
        done = cai.Installation(self, folder, self.app, "", "admin").run()
        state = self.state()
        assert done == (state["state"] == "complete")
        return state


@pytest.fixture
def server(tmp_path):
    return Server(tmp_path)


def last_error(output: str) -> str:
    return [line for line in output.splitlines() if line.startswith("error: ")][-1].removeprefix("error: ")


def test_cisco_apps_accepts_the_example(tmp_path):
    """What the page Install/Upgrade shows after Next."""
    found = cai.look(FakeHost(tmp_path), cai.Folder(EXAMPLE))
    assert (found.app, found.name, found.version) == (APP, "Cisco Hello", VERSION)
    assert (found.change, found.level_needed, found.level) == ("new", cau.LEVEL, cau.LEVEL)


@needs_bash
def test_the_installer_is_valid_and_says_what_it_is():
    assert subprocess.run([BASH, "-n", INSTALL.as_posix()], capture_output=True, timeout=60).returncode == 0
    said = subprocess.run([BASH, INSTALL.as_posix(), "--help"], capture_output=True, encoding="utf-8", timeout=60)
    assert said.returncode == 0 and said.stdout.startswith("Install or upgrade Cisco Hello.")
    assert "#" not in said.stdout and "set -" not in said.stdout
    assert subprocess.run([BASH, INSTALL.as_posix(), "--host"], capture_output=True, timeout=60).returncode == 1


@needs_bash
def test_the_example_is_installed_by_cisco_apps(server):
    state = server.install_files(example_files())
    assert (state["state"], state["reason"], state["notes"]) == ("complete", "", []), server.log()
    assert f"Complete: Cisco Hello {VERSION} is installed and running." in server.log()
    # Every file at the place where Cisco Apps looks for it, with the server's names in it.
    root = snapshot(server.root)
    ssl = root["etc/apache2/svc-ssl.d/cisco-hello-ssl.conf"].decode()
    assert "https://svc.example.net/hello/" in ssl and "etc/apache2/svc.d/cisco-hello.conf" in root
    assert root["etc/systemd/system/cisco-hello.service"].decode() == read("deploy/systemd/cisco-hello.service")
    assert root["etc/cisco-apps.d/cisco-hello.toml"].decode() == read("deploy/cisco-apps/cisco-hello.toml")
    assert root["etc/cisco-hello/config.toml"].decode() == read("config.example.toml")
    assert root["usr/local/bin/cisco-hello"] == b"/opt/cisco-hello/venv/bin/cisco-hello"
    assert not [name for name in root if name.startswith(("opt/cisco-hello/src.", "opt/cisco-apps/src/client/build"))]
    assert server.version(APP) == VERSION and server.units[APP].enabled and server.units[APP].active
    # The rights of what it wrote, and the order of its steps.
    asked = server.asked()
    assert "install 640 root:cisco-hello /etc/cisco-hello/config.toml" in asked
    assert "install 644 root:root /etc/cisco-apps.d/cisco-hello.toml" in asked
    steps = [next(n for n, line in enumerate(asked) if line.startswith(start)) for start in (
        "useradd --system", "python3 -m venv", "pip cisco-apps-client", "pip cisco-hello", "systemctl enable cisco-hello",
        "systemctl restart cisco-hello", "usermod -aG cisco-hello www-data", "systemctl restart apache2",
        "cisco-apps-update", "runuser -u cisco-hello")]
    assert steps == sorted(steps)


@needs_bash
def test_the_same_version_again_is_a_repair(server):
    server.install_files(example_files())
    old = server.path("/opt/cisco-hello/src").stat().st_ino
    put(server.root, {"etc/cisco-hello/config.toml": "# mine\n" + read("config.example.toml")})
    server.path("/etc/apache2/svc.d/cisco-hello.conf").unlink()
    state = server.install_files(example_files())
    assert state["state"] == "complete", server.log()
    assert server.path("/opt/cisco-hello/src").stat().st_ino != old  # a new folder: Cisco Apps goes by that
    assert server.path("/etc/cisco-hello/config.toml").read_text("utf-8").startswith("# mine\n")
    assert server.path("/etc/apache2/svc.d/cisco-hello.conf").is_file()
    assert not [line for line in server.asked() if line.startswith(("useradd", "usermod", "python3"))]
    # A third time: Apache has nothing new, and is left alone.
    server.install_files(example_files())
    assert "systemctl restart apache2" not in server.asked() and "systemctl restart cisco-hello" in server.asked()


NEXT = "9.0.0"


def next_version(**more: str) -> dict[str, str]:
    """A later version of the example, which changes the tables."""
    files = changed(example_files(), "pyproject.toml", f'version = "{VERSION}"', f'version = "{NEXT}"')
    files = changed(files, "src/ciscohello/store.py", "    ],\n]\n",
                    '    ],\n    ["ALTER TABLE greeting ADD COLUMN color TEXT"],\n]\n')
    return {**files, **more}


@needs_bash
def test_an_upgrade_changes_the_database_and_keeps_what_it_holds(server):
    server.install_files(example_files())
    server.sql(APP, "INSERT INTO greeting VALUES (1, 'Good morning', '2026-01-01T00:00:00+00:00', 'bjones')")
    state = server.install_files(next_version())
    assert state["state"] == "complete" and server.version(APP) == NEXT, server.log()
    assert server.sql(APP, "PRAGMA user_version") == [(2,)] and server.sql(APP, "SELECT text, color FROM greeting") == [
        ("Good morning", None)]


@needs_bash
def test_an_upgrade_that_does_not_run_is_undone_with_its_database(server):
    server.install_files(example_files())
    server.sql(APP, "INSERT INTO greeting VALUES (1, 'Good morning', '2026-01-01T00:00:00+00:00', 'bjones')")
    state = server.install_files(next_version(life="dies"))
    assert state["state"] == "failed" and state["put_back"] is True
    assert f"Failed: Cisco Hello {NEXT} does not stay in service. Cisco Hello {VERSION} was put back and is running." in (
        server.log())
    assert server.version(APP) == VERSION and server.units[APP].active
    assert server.sql(APP, "PRAGMA user_version") == [(1,)]
    assert server.sql(APP, "SELECT text FROM greeting") == [("Good morning",)]


@needs_bash
def test_a_command_that_fails_has_a_reason_on_the_page(server):
    """pip without the network: no sentence of the script's own."""
    server.install_files(example_files())
    server.env = {"FAKE_FAILS": f"pip {APP}"}
    state = server.install_files(next_version())
    assert state["reason"] == (
        'a command failed in the step "The Python environment: ' + bash_path(server) + '/opt/cisco-hello/venv" (above)')
    assert state["put_back"] is True and server.version(APP) == VERSION and server.units[APP].active


def bash_path(server) -> str:
    """The made-up server's root, as bash writes it."""
    return subprocess.run([BASH, "-c", "pwd"], cwd=server.root, capture_output=True, encoding="utf-8").stdout.strip()


@needs_bash
def test_a_first_installation_whose_service_does_not_start_is_removed(server):
    server.env = {"FAKE_FAILS": "start"}
    state = server.install_files({**example_files(), "life": "crashes"})
    assert ("Failed: Cisco Hello did not start (above: the last lines of its log). Cisco Hello was removed again."
            in server.log())
    assert state["state"] == "failed" and "the last lines of its log" in server.log()
    assert not server.path("/opt/cisco-hello/src").exists() and server.path("/etc/cisco-hello/config.toml").is_file()
    server.env = {}  # what stays is no obstacle to the next try
    assert server.install_files(example_files())["state"] == "complete", server.log()


@needs_bash
@pytest.mark.parametrize("env, files, reason", [
    ({}, {"usr/local/sbin/cisco-apps-update": None}, "Cisco Apps is not installed on this server: install it first"),
    ({"FAKE_LEVEL": "6"}, {}, "Cisco Hello needs Cisco Apps level 7 or later: upgrade Cisco Apps first"),
    ({"FAKE_HOST": ""}, {}, "Cisco Apps does not give this server's name: install Cisco Apps again"),
    ({"FAKE_SITE": "a b"}, {}, "Cisco Apps does not give this server's name: install Cisco Apps again"),
    ({"FAKE_UID": "1000"}, {}, "run as root (su - or sudo -i first), or with --dry-run"),
    ({"FAKE_HOST": "other.example.net"}, {"etc/cisco-hello/config.toml": read("config.example.toml")},
     'does not hold admin_base_url = "https://other.example.net/hello": correct this line, then install again'),
])
def test_the_checks_come_before_any_change(server, env, files, reason):
    for name, text in files.items():
        if text is None:
            server.path(f"/{name}").unlink()
        else:
            put(server.root, {name: text})
    server.env, before = env, snapshot(server.root)
    done = server.bash(EXAMPLE)
    assert done.returncode == 1 and last_error(done.stdout).endswith(reason)
    assert snapshot(server.root) == before and server.asked() == []


@needs_bash
def test_a_dry_run_changes_nothing(server):
    server.env = {"FAKE_UID": "1000"}
    before = snapshot(server.root)
    done = server.bash(EXAMPLE, "--dry-run")
    assert done.returncode == 0, done.stdout
    assert snapshot(server.root) == before and server.asked() == []
    assert "Nothing was changed: this was a dry run" in done.stdout and "Done:" not in done.stdout
    for words in ("useradd --system", "python3 -m venv", "systemctl enable cisco-hello", "systemctl restart cisco-hello",
                  "/etc/apache2/svc-ssl.d/cisco-hello-ssl.conf", "/etc/cisco-apps.d/cisco-hello.toml"):
        assert re.search(rf"would run: .*{re.escape(words)}", done.stdout), words


@needs_bash
def test_apache_never_keeps_a_file_that_it_refuses(server):
    server.install_files(example_files())
    before = server.path("/etc/apache2/svc-ssl.d/cisco-hello-ssl.conf").read_bytes()
    server.path("/etc/apache2/svc.d/cisco-hello.conf").unlink()
    code = put(server.root / "root" / "broken", changed(
        example_files(), "deploy/apache/cisco-hello-ssl.conf", "Require all granted", "BROKEN"))
    done = server.bash(code)
    assert done.returncode == 1
    assert last_error(done.stdout) == "Apache refused Cisco Hello's files (above): they were taken back"
    assert server.path("/etc/apache2/svc-ssl.d/cisco-hello-ssl.conf").read_bytes() == before
    assert not server.path("/etc/apache2/svc.d/cisco-hello.conf").exists()
    assert "systemctl restart apache2" not in server.asked()


@needs_bash
def test_the_login_is_asked_again_for_a_while(server):
    """Its private socket opens some seconds after cisco-apps-update."""
    server.env = {"FAKE_LOGIN": "4"}
    done = server.bash(EXAMPLE)
    assert done.returncode == 0 and "it answers" in done.stdout and "WARNING" not in done.stdout
    server.env = {"FAKE_LOGIN": "99"}  # never: a warning, and the installation is not undone
    done = server.bash(EXAMPLE)
    assert done.returncode == 0 and "Login: no answer" in done.stdout
    assert 'WARNING: "cisco-hello check" found a problem (above): systemctl status cisco-apps' in done.stdout


# ----- the files that Cisco Apps, Apache and systemd read --------------------------------------------------------


def test_the_product_file_is_read_without_a_warning(tmp_path):
    product, warnings = read_product(EXAMPLE / "deploy/cisco-apps/cisco-hello.toml", None)
    assert warnings == [] and product.shared_login and not product.cucm_password and not product.cucm_certificate
    assert (product.key, product.name, product.url, product.order) == (APP, "Cisco Hello", "/hello/about", 60)
    apps, page = tmp_path / "cisco-apps.d", tmp_path / "page"
    apps.mkdir()
    page.mkdir()
    shutil.copy(EXAMPLE / "deploy/cisco-apps/cisco-hello.toml", apps)
    out, warned = [], []
    assert cau.update(apps, page, SHARE, True, out=out.append, warn=warned.append) == 0 and warned == []
    assert "the page would list 1 application(s): Cisco Hello" in out and "the shared login: Cisco Hello" in out[1].replace(
        APP, "Cisco Hello")


def directives(name: str) -> list[str]:
    """An Apache file without its comments; white space as one space."""
    lines = [" ".join(line.split()) for line in read(f"deploy/apache/{name}").splitlines()]
    return [line for line in lines if line and not line.startswith("#")]


def test_the_apache_files_keep_the_rules():
    plain, ssl = directives("cisco-hello.conf"), directives("cisco-hello-ssl.conf")
    assert plain[0] == ssl[0] == f"RequestHeader unset {MARKER} early"
    assert plain[1:] == ['RedirectMatch 301 "^/hello(/.*)?$" "https://svc.example.net/hello$1"']  # nothing else over HTTP
    inside = ssl[ssl.index("<Location /hello/>"):]
    assert f'RequestHeader set {MARKER} "1"' in inside and 'SetEnvIf Request_URI "^" cisco_apps_login' in inside
    assert [line for line in ssl if MARKER in line] == [ssl[0], f'RequestHeader set {MARKER} "1"']
    proxied = [line for line in ssl if line.startswith("ProxyPass ")]
    assert proxied == [
        "ProxyPass /hello/static/cucm/ !",  # first: Apache takes the first that matches
        'ProxyPass /hello/ "unix:/run/cisco-hello/http.sock|http://cisco-hello/ui/" timeout=30 retry=0 ttl=60']
    assert "Alias /hello/static/cucm/ /var/www/cisco-apps/cucm/" in ssl
    assert "ProxyPassReverse /hello/ http://cisco-hello/ui/" in ssl


@needs_bash
def test_the_apache_files_let_the_next_upgrade_of_cisco_apps_go_on(tmp_path):
    """Its installer checks the applications' files: the marker headers, and the names of the backends."""
    apache = snippets(tmp_path, {"svc.d/cisco-hello.conf": read("deploy/apache/cisco-hello.conf"),
                                 "svc-ssl.d/cisco-hello-ssl.conf": read("deploy/apache/cisco-hello-ssl.conf")})
    done = cisco_apps_installer(tmp_path, f'APACHE="{apache.as_posix()}"; SITE=svc; backends; markers; echo went-on')
    assert done.returncode == 0 and done.stdout.endswith("went-on\n") and done.stderr == "", done.stdout + done.stderr
    assert done.stdout.count(f"{MARKER.lower()}: removed from clients' requests") == 2


def test_the_unit_keeps_the_rules():
    unit = read("deploy/systemd/cisco-hello.service").splitlines()
    for line in ("User=cisco-hello", "Group=cisco-hello", "Restart=on-failure", "RuntimeDirectory=cisco-hello",
                 "RuntimeDirectoryMode=0750", "StateDirectory=cisco-hello", "StateDirectoryMode=0700", "UMask=0077",
                 "WantedBy=multi-user.target",
                 "ExecStart=/opt/cisco-hello/venv/bin/cisco-hello --config /etc/cisco-hello/config.toml serve"):
        assert line in unit, line
    assert [line for line in unit if line.startswith("After=") and "cisco-apps.service" in line]
    assert not [line for line in unit if line.startswith(("Requires=", "BindsTo=", "PartOf="))]


def test_the_address_is_the_same_everywhere():
    config = tomllib.loads(read("config.example.toml"))
    base = config["web"]["admin_base_url"]
    assert base == "https://svc.example.net/hello"
    assert tomllib.loads(read("deploy/cisco-apps/cisco-hello.toml"))["url"] == "/hello/about"
    assert f'"{base}$1"' in directives("cisco-hello.conf")[1] and "<Location /hello/>" in directives("cisco-hello-ssl.conf")
    assert "\nPLACE=/hello " in INSTALL.read_text(encoding="utf-8")
    assert f"unix:{config['web']['listen_socket']}|" in read("deploy/apache/cisco-hello-ssl.conf")


def test_the_package_holds_every_file_of_the_pages():
    project = tomllib.loads(read("pyproject.toml"))
    patterns = project["tool"]["setuptools"]["package-data"]["ciscohello.web"]
    named = {path for pattern in patterns for path in WEB.glob(pattern)}
    assert named == {path for path in WEB.rglob("*") if path.is_file() and path.suffix not in (".py", ".pyc")}
    assert "cisco-apps" not in " ".join(project["project"]["dependencies"])


def test_every_file_has_lf_ends_and_short_lines():
    assert read(".gitattributes") == "* text=auto eol=lf\n"
    for name, text in example_files().items():
        assert "\r" not in text and text.endswith("\n") or not text, name
        assert max(map(len, text.split("\n"))) <= (160 if name.endswith(".css") else 125), name
    assert "\r" not in GUIDE.read_bytes().decode("utf-8")


# ----- the pages, at the addresses that a browser sees -----------------------------------------------------------


class Apache:
    """What the two Apache files do to a request for the pages."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            assert scope["path"].startswith("/hello/"), scope["path"]
            marker, path = MARKER.lower().encode(), "/ui" + scope["path"].removeprefix("/hello")
            headers = [h for h in scope["headers"] if h[0] != marker]
            scope = {**scope, "path": path, "raw_path": path.encode(), "headers": [*headers, (marker, b"1")]}
        await self.app(scope, receive, send)


class Pages:
    def __init__(self, folder: Path, apps: CiscoApps) -> None:
        config = Config(folder / "config.toml", folder / "hello.db", "/run/cisco-hello/http.sock", f"{SITE}/hello")
        self.state = State(config, Store(config.database), apps)
        self.app = create_app(self.state, Views(self.state))
        self.browser = TestClient(Apache(self.app), base_url=SITE, follow_redirects=False)

    def form(self) -> dict[str, str]:
        text = self.browser.get("/hello/greeting").text.split('id="pageform"', 1)[1]
        return {**dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]+)">', text)), "greeting": "Good morning"}

    def save(self, origin: str = SITE, **fields: str):
        return self.browser.post("/hello/greeting/save", data={**self.form(), **fields}, headers={"Origin": origin})


@pytest.fixture(params=["real", "stand-in"])
def pages(request, web, tmp_path):
    """The example's pages with Bob Jones logged in: on the real login service, and on the library's FakeCiscoApps."""
    folder = tmp_path / "hello"
    folder.mkdir()
    if request.param == "real":
        shutil.copy(EXAMPLE / "deploy/cisco-apps/cisco-hello.toml", tmp_path / "apps")
        web.clock[0] += 60  # the service reads its applications again
        pages = Pages(folder, CiscoApps(APP, transport=httpx.ASGITransport(app=Private(web.state, APP).app())))
        answer = web.login(app=APP)
        assert answer.headers["location"].endswith("/hello/about")
        cookie = web.cookie
    else:
        fake = FakeCiscoApps(APP)
        pages, cookie = Pages(folder, fake.client()), fake.log_in(END_USER, "Bob Jones")
    pages.cookie, pages.real = cookie, request.param == "real"
    pages.browser.cookies.set(COOKIE, cookie)
    return pages


def test_without_a_login_the_pages_lead_to_the_login_page(pages):
    pages.browser.cookies.clear()
    answer = pages.browser.get("/hello/greeting")
    assert (answer.status_code, answer.headers["location"]) == (303, f"{SITE}/?app=cisco-hello")
    assert pages.browser.get("/hello/about", headers={"Cookie": f"{COOKIE}=another"}).status_code == 303


def test_every_link_of_the_pages_opens(pages):
    about = pages.browser.get("/hello/about")
    assert about.status_code == 200 and "Bob Jones" in about.text and "Greeting: not set yet" in about.text
    # In the Navigation menu: but for the stand-in, whose list is fixed.
    assert ('<option value="cisco-hello" selected>Cisco Hello</option>' in about.text) == pages.real
    notice = tomllib.loads(read("deploy/cisco-apps/cisco-hello.toml"))["notice"]
    assert f"<p>{notice}</p>" in about.text
    links = set(re.findall(r'(?:href|src)="([^"]+)"', about.text + pages.browser.get("/hello/greeting").text))
    ours = {link for link in links if link.startswith(f"{SITE}/hello/") and "/static/cucm/" not in link}
    assert {link.split("?")[0].removeprefix(f"{SITE}/hello") for link in ours} >= {
        "/about", "/greeting", "/static/cisco-hello.css", "/static/idle.js"}
    for link in ours:
        assert pages.browser.get(link).status_code == 200, link
    assert {link for link in links if not link.startswith(SITE)} == {"#navskip"}
    for path, status in (("/hello/", 303), ("/hello/nothing", 404), ("/hello/greeting/save", 405)):
        answer = pages.browser.get(path)
        assert answer.status_code == status and "content-security-policy" in answer.headers


def test_the_greeting_is_saved(pages):
    answer = pages.save()
    assert (answer.status_code, answer.headers["location"]) == (303, f"{SITE}/hello/greeting")
    page = pages.browser.get("/hello/greeting")
    assert "Update successful" in page.text and 'value="Good morning"' in page.text
    assert "Greeting: Good morning" in pages.browser.get("/hello/about").text
    assert pages.state.store.greeting().set_by == END_USER


def test_a_form_with_a_wrong_token_or_from_another_site_is_refused(pages):
    for fields, origin in (({"csrf": "another"}, SITE), ({"csrf": ""}, SITE), ({}, "https://evil.example.net")):
        assert pages.save(origin, **fields).status_code == 403
    assert "already sent" in (pages.save(form="another"), pages.browser.get("/hello/greeting"))[1].text
    assert pages.state.store.greeting() is None


def test_a_form_with_more_fields_than_the_code_accepts_is_refused_with_the_guides_words(pages):
    answer = pages.save(action="save", another="1")
    assert answer.status_code == 400 and answer.text == TOO_MANY
    assert f"`{TOO_MANY}`" in GUIDE.read_text(encoding="utf-8") and "**`max_fields=4` counts" in GUIDE.read_text("utf-8")


def test_health(pages):
    """Asked on the socket, not through Apache: it answers before Cisco Apps was asked, and once it answered."""
    with TestClient(pages.app, base_url="http://localhost") as asked:
        for _ in range(200):
            answer = asked.get("/health")
            if answer.json()["ready"]:
                break
        assert (answer.status_code, answer.json()) == (200, {"ready": True, cai.LOGIN: "answers"})
    apps = CiscoApps(APP, transport=httpx.MockTransport(lambda request: httpx.Response(500)))
    with TestClient(create_app(State(pages.state.config, pages.state.store, apps), Views(pages.state)),
                    base_url="http://localhost") as asked:
        assert asked.get("/health").status_code == 503
    assert pages.browser.get("/hello/health").status_code == 404  # not published


def test_the_pages_have_no_script_and_no_style_inside_and_every_class_has_its_look(pages):
    pages.save(greeting="")
    text = pages.browser.get("/hello/about").text + pages.browser.get("/hello/greeting").text + pages.save(greeting="").text
    assert not re.search(r"<style|\sstyle=|\son\w+=|<script(?![^>]* src=)", text)
    css = (WEB / "static/cisco-hello.css").read_text(encoding="utf-8")
    styled = set(re.findall(r"\.([a-zA-Z][\w-]*)", re.sub(r"/\*.*?\*/|url\([^)]*\)", "", css, flags=re.S)))
    used = {name for classes in re.findall(r'class="([^"]+)"', text) for name in classes.split()}
    assert used - styled <= {"hdr-skip", "hdr-sep"}  # of the library's header: no application gives them a look
    # "active": the library's script adds it. The others are for a page that has a warning, or Related Links.
    assert styled - used <= {"active", "ci-warning", "content-jumpmenu"}
    images = set(re.findall(r'cucm/([\w.]+)"', css + text))
    assert images and images <= set(cau.CUCM_IMAGES)


def in_order(text: str, *parts: str) -> bool:
    return [part for _, part in sorted((text.find(part), part) for part in parts)] == list(parts) and all(
        text.count(part) == 1 for part in parts)


def test_the_pages_are_built_as_cucms(pages):
    """The model of docs/developers/pages.md: CUCM's parts in CUCM's order, with CUCM's ids and names."""
    page, about = pages.browser.get("/hello/greeting").text, pages.browser.get("/hello/about").text
    frame = ('<body id="mainbody" class="layout">', '<div id="topnavbar">', '<header class="cuesheader">', 'class="menubar"',
             '<ul id="udm" class="udm">', '<div class="titlebar">')
    content = ('<main class="content">', '<div id="contentautoscroll" class="content-auto-scroll">', '<a id="navskip"')
    assert in_order(page, *frame, '<h2 class="titlebar-title">', '<div class="toolbar">', *content, "<legend>Status</legend>",
                    "Greeting Information</legend>", '<fieldset class="content-buttonbar">', "- indicates required item.",
                    'class="timeoutWarningDialog"'), page
    assert in_order(about, *frame, *content, 'class="cuesLoginProductName"', 'class="band-stripe-b"',
                    f"<div>User {END_USER} ")
    assert not re.search(r"titlebar-title|toolbar|<legend>", about)  # an empty title bar, no toolbar, no Status box
    assert page.count("<title>Greeting Configuration</title>") == page.count(">Greeting Configuration</h2>") == 1
    # The same buttons in the toolbar and at the end, in the same order.
    toolbar, end = (re.findall(rf'<button type="submit"[^>]* class="{name}">(?:<span[^>]*></span>)?([^<]+)</button>', page)
                    for name in ("toolbarLink", "cuesButton"))
    assert toolbar == end == ["Save"]
    assert "Status: Ready" in page and 'aria-label="Informational Message"' in page
    refused = pages.save(greeting="").text
    assert "<td>Update failed. Greeting - is Required. Please specify a value and try again.</td>" in refused
    assert 'aria-label="Error Message"' in refused and re.search(r'<input id="greeting"[^>]* autofocus>', refused)


def test_the_style_sheet_gives_each_color_once_and_they_are_cucms():
    css = (WEB / "static/cisco-hello.css").read_text(encoding="utf-8")
    named = re.findall(r"^  --([\w-]+): (#[0-9a-f]{3,6});", css, re.M)
    assert len(named) >= 14 and len({value for _, value in named}) == len(named)
    rules = css.split("\n}\n", 1)[1]
    assert all(f"var(--{name})" in rules for name, _ in named)
    assert set(re.findall(r"var\(--([\w-]+)\)", rules)) == {name for name, _ in named}
    # A color is written again only in a gradient, under the image that the gradient stands for.
    assert not re.findall(r"#[0-9a-f]{3,6}\b", re.sub(r"linear-gradient\((?:[^()]|\([^()]*\))*\)", "", rules))
    # The colors that the rule book gives for the parts of the example.
    book = (GUIDE.parent / "pages.md").read_text(encoding="utf-8").upper()
    long = {value.upper() if len(value) == 7 else "#" + "".join(2 * digit for digit in value[1:]).upper() for _, value in named}
    assert {value for value in long if f"`{value}`" not in book} == set()


def test_serve_listens_on_the_socket_that_apache_asks(tmp_path, monkeypatch):
    import uvicorn

    seen = []
    monkeypatch.setattr(uvicorn.Server, "run", lambda self: seen.append(self.config))
    path = tmp_path / "config.toml"
    path.write_text(read("config.example.toml").replace("/var/lib/cisco-hello", tmp_path.as_posix()), encoding="utf-8")
    assert cli.main(["--config", str(path), "serve"]) == 0
    (config,) = seen
    assert config.uds == "/run/cisco-hello/http.sock" and config.proxy_headers is False
    ttl = int(re.search(r"ttl=(\d+)", read("deploy/apache/cisco-hello-ssl.conf"))[1])
    assert config.timeout_keep_alive > ttl  # else Apache uses a connection that the service just closed


def test_the_examples_help_page_shows_the_pages(tmp_path):
    """tests/show_pages.py: the pages without a server, for whoever writes them."""
    names: dict = {}
    exec(compile(read("tests/show_pages.py"), "show_pages.py", "exec"), names)
    names["__name__"] = "not main"

    async def ask():
        app = names["pages"](tmp_path)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8089") as browser:
            return [(await browser.get(path)).status_code for path in ("/ui/about", "/ui/greeting")]

    assert asyncio.run(ask()) == [200, 200]


def run_tests_of(folder: Path) -> str:
    """The tests of the example, or of a copy, as its developer runs them."""
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1",
           "PYTHONPATH": os.pathsep.join([str(folder / "src"), str(ROOT / "client")])}
    done = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=folder, env=env,
                          capture_output=True, encoding="utf-8", errors="replace", timeout=110)
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout


def test_the_examples_own_tests_pass():
    assert re.search(r"\b\d+ passed", run_tests_of(EXAMPLE))


# ----- the guide ----------------------------------------------------------------------------------------------------


def test_the_tree_of_the_guide_is_the_examples():
    (tree,) = [block for block in fences(GUIDE, "text") if block.startswith("cisco-hello/\n")]
    found, folders = {}, []
    for line in tree.splitlines()[1:]:
        indent, name, mark = re.fullmatch(r"((?:  )+)(\S+)(?: +(required|usual|optional) +\S.*)?", line).groups()
        folders[len(indent) // 2 - 1:] = [name]
        assert name.endswith("/") == (mark is None), line  # a word on every file
        if mark:
            found["".join(folders)] = mark
    assert list(found) and sorted(found) == sorted(example_files())
    for name in ("pyproject.toml", "deploy/install.sh", "deploy/cisco-apps/cisco-hello.toml"):
        assert found[name] == "required"


@needs_bash
def test_the_commands_of_the_guide_make_a_new_application(tmp_path):
    """Its first step: copy the example, give it another name."""
    (commands,) = [block for block in fences(GUIDE, "bash") if "docs/developers/example" in block]
    put(tmp_path / "cisco-apps/docs/developers/example", example_files())
    done = subprocess.run([BASH, "-euo", "pipefail", "-c", commands], cwd=tmp_path, capture_output=True, encoding="utf-8",
                          timeout=100, stdin=subprocess.DEVNULL)
    assert done.returncode == 0, done.stdout + done.stderr
    new = tmp_path / "cisco-xyz"
    files = example_files(new)
    assert len(files) == len(example_files())
    assert [name for name, text in files.items() if "hello" in (name + text).lower()] == []
    server = Server(tmp_path / "server")
    found = cai.look(server, cai.Folder(new))
    assert (found.app, found.name, found.version, found.level_needed) == ("cisco-xyz", "Cisco XYZ", VERSION, 7)
    run_tests_of(new)
    # And its installer: the new names at the new places.
    done = server.bash(new)
    assert done.returncode == 0, done.stdout
    root = snapshot(server.root)
    assert b'"unix:/run/cisco-xyz/http.sock|http://cisco-xyz/ui/"' in root["etc/apache2/svc-ssl.d/cisco-xyz-ssl.conf"]
    assert b'admin_base_url = "https://svc.example.net/xyz"' in root["etc/cisco-xyz/config.toml"]
    assert read_product(server.path("/etc/cisco-apps.d/cisco-xyz.toml"), None)[0].url == "/xyz/about"


def test_what_the_guide_quotes_is_in_the_code():
    """The messages of its table of problems, word for word; the files and the rules that it leads to."""
    text = GUIDE.read_text(encoding="utf-8")
    table = text.split("\n## When it does not work\n", 1)[1].split("\n## ", 1)[0]
    messages = [m[1] for line in table.splitlines() for m in re.finditer(r"`([A-Z][^`]* [^`]*)`", line.split(" | ")[0])]
    code = "\n".join(path.read_text(encoding="utf-8") for path in (
        ROOT / "bin/cisco-apps-install", *(ROOT / "client/ciscoapps_client").glob("*.py"), WEB / "views.py", INSTALL))
    code = re.sub(r'"\s*\n\s*f?"', "", code)  # a sentence written on two lines
    assert len(messages) >= 8
    for message in messages:
        if message not in ("Service Unavailable", "Internal Server Error", TOO_MANY):  # Apache's, and Starlette's
            said = message.removeprefix("Failed: ").rstrip(".")
            words = re.split(r"Cisco XYZ|your-name|v?1\.2\.\d|The Python environment.*", said)
            assert re.search(".{1,40}".join(map(re.escape, words)), code), message
    slugs = {re.sub(r"[^\w\- ]", "", title.replace("`", "").lower()).replace(" ", "-") for _, title in headings(CONTRACT)}
    assert set(re.findall(r"\(contract\.md#([\w-]+)\)", text)) <= slugs
    assert f"`CISCO_APPS_LEVEL={cau.LEVEL}`" in text and f"level {cau.LEVEL}" in text
    assert f"Complete: Cisco XYZ {VERSION} is installed and running." in text
