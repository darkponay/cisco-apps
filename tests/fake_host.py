"""A made-up server for bin/voice-apps-install: a temporary folder is its root, its systemd is a few lines of Python, and
its applications' installers do in Python what the real ones do. git is the real one, on repositories of the tests' own."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from voiceapps import LEVEL

ROOT = Path(__file__).resolve().parent.parent


def load():
    loader = importlib.machinery.SourceFileLoader("voice_apps_install", str(ROOT / "bin" / "voice-apps-install"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = module  # dataclasses look their module up there
    written, sys.dont_write_bytecode = sys.dont_write_bytecode, True  # no voice-apps-installc beside it
    loader.exec_module(module)
    sys.dont_write_bytecode = written
    return module


cai = load()
SITE = "svc"


def tree(app: str, version: str, *, level: int | None = 7, schema: int = 1, life: str = "runs",
         snippet: str = "ok") -> dict[str, str]:
    """The files of a version of an application. life: how its service behaves (FakeHost.get); schema: its database's
    format; snippet: what its Apache files hold ("BROKEN": Apache refuses it)."""
    files = {
        "pyproject.toml": f'[project]\nname = "{app}"\nversion = "{version}"\n',
        "deploy/install.sh": "#!/usr/bin/env bash\n" + (f"VOICE_APPS_LEVEL={level}\n" if level is not None else ""),
        f"deploy/voice-apps/{app}.toml": f'# Written by its installer.\nurl = "/{app[6:]}/about"\nshared_login = true\n',
        "life": life, "schema": str(schema), "snippet": f"{snippet} {version}\n",
    }
    if app == "voice-apps":
        del files[f"deploy/voice-apps/{app}.toml"]
        files["pyproject.toml"] = '[project]\nname = "voice-apps"\ndynamic = ["version"]\n'
        files["src/voiceapps/__init__.py"] = f'"""Voice Apps."""\n\n__version__ = "{version}"\n\nLEVEL = {LEVEL}\n'
        files["share/products/voice-pdm.toml"] = 'name = "PDM"\nurl = "/pdm/about"\n'
    return files


def put(folder: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
    return folder


@dataclass
class Unit:
    active: bool = False
    enabled: bool = False
    starts: int = 0
    since: float = 0.0
    restarts: int = 0  # by systemd itself, since the last start that was asked for


class FakeHost(cai.Host):
    protocol = "file"

    def __init__(self, folder: Path) -> None:
        super().__init__(folder / "root")
        self.github = folder / "github"
        self.commands: list[str] = []  # each command, its words joined
        self.units: dict[str, Unit] = {"apache2": Unit(active=True)}
        self.installers = 0  # how many were run
        self.goes = "well"  # how the next installer goes: see _installer
        self.says = b""  # what it writes, more than the usual
        self.meanwhile = lambda: None  # called while it runs
        self.login = "answers"  # what the applications say of the shared login
        self.apache: int | None = 303  # what Apache answers for them
        self.apache_starts = True
        self.free = 10**12
        self.busy = False
        self.time = 1000.0
        self.lasts = 25  # how long a version that "dies" or "restarts" answers
        for name in ("etc/apache2/svc.d", "etc/apache2/svc-ssl.d", "etc/apache2/sites-available", "etc/voice-apps",
                     "etc/voice-apps.d", "etc/systemd/system", "opt", "var/backups", "var/lib/voice-apps-install"):
            (self.root / name).mkdir(parents=True)
        put(self.root, {"etc/voice-apps/voice-apps.toml": 'host = "svc.example.net"\npublisher = ""\n',
                        "etc/voice-apps/install.toml": 'owners = ["DarkPonay"]\n',
                        "etc/apache2/sites-available/svc.conf": "site\n"})
        self.install("voice-apps", "1.2.0")

    # ----- what the command asks of it -----

    def run(self, args, *, input=None, output=None, tick=lambda: None, env=None, seconds=120):
        self.commands.append(" ".join(args[:4] if args[0] in ("git", "runuser") else args))
        real = {**os.environ, **(env or {})}
        match args[0]:
            case "git":
                return super().run(args, env=real, seconds=seconds)
            case "runuser":  # as this user, the same Python
                assert args[1] == "-u" and args[3:6] == ["--", "/usr/bin/python3", "-I"]
                return super().run([sys.executable, *args[5:]], input=input, env=real, seconds=seconds)
            case "/bin/bash":
                return self._bash(args, output, tick)
            case "systemctl":
                return self._systemctl(*args[1:])
            case "apache2ctl":
                broken = [str(path) for path in self.path("/etc/apache2").rglob("*.conf") if b"BROKEN" in path.read_bytes()]
                return cai.Done(1 if broken else 0, err="".join(f"Syntax error in {name}\n" for name in broken))
            case "journalctl":
                return cai.Done(0, b"its last lines\n")
            case "logger" | "/usr/local/sbin/voice-apps-update":
                return cai.Done(0)
        raise AssertionError(args)

    def get(self, address, url, name="localhost", tls=False):
        if address == ("127.0.0.1", 443):
            assert tls and name == "svc.example.net"
            return None if self.apache is None else (self.apache, b"")
        assert url == "/health" and address.endswith("/http.sock")
        app = address.split("/")[-2]
        unit, life = self.units.get(app, Unit()), self.life(app)
        if not unit.active or life == "silent":
            return None
        if life in ("dies", "restarts") and self.time - unit.since > self.lasts:  # it answers, then stops
            restarts = unit.restarts + 1
            self.start(app)  # as systemd does
            unit.restarts = restarts
            if life == "dies":  # it was seen meanwhile; "restarts": only its number tells
                return None
        said = {"ready": life == "runs"} | ({} if app == "voice-apps" else {"login (voice-apps)": self.login})
        return (200 if life == "runs" else 503), json.dumps(said).encode()

    def repository(self, owner, app):
        return (self.github / owner / f"{app}.git").as_uri()

    def lock(self):
        return None if self.busy else super().lock()

    def share(self, path):
        pass  # no group voice-apps here

    def space(self, name):
        return 1, self.free

    def clock(self):
        return self.time

    def sleep(self, seconds):
        self.time += seconds

    # ----- its services -----

    def life(self, app: str) -> str:
        path = self.path(f"/opt/{app}/src/life")
        return path.read_text() if path.is_file() else "silent"

    def start(self, app: str) -> bool:
        """As the applications do: a database of a newer format is refused, an older one is upgraded."""
        unit = self.units.setdefault(app, Unit())
        unit.starts += 1
        unit.since, unit.restarts = self.time, 0
        if app == "apache2":
            unit.active = self.apache_starts
            return unit.active
        unit.active = self.life(app) != "crashes" and self.path(f"/etc/systemd/system/{app}.service").is_file()
        schema = self.path(f"/opt/{app}/src/schema")
        if unit.active and schema.is_file():
            file = self.path(f"/var/lib/{app}/{app}.db")
            file.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(file)) as db:
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version > int(schema.read_text()):
                    unit.active = False
                elif version < int(schema.read_text()):
                    db.execute("CREATE TABLE IF NOT EXISTS settings (value TEXT)")
                    db.execute(f"PRAGMA user_version = {schema.read_text()}")
                    db.commit()
        return unit.active

    def _systemctl(self, verb: str, *args: str):
        names = [name for name in args if not name.startswith("-")]
        if verb == "show":
            unit = self.units.get(names[0], Unit())
            started = f"{names[0]}-{unit.starts}" if unit.starts else ""
            return cai.Done(0, f"MainPID={100 + unit.starts if unit.active else 0}\nInvocationID={started}\n"
                               f"NRestarts={unit.restarts}\nActiveEnterTimestampMonotonic={int(unit.since * 1e6)}\n"
                               f"ActiveState={'active' if unit.active else 'inactive'}\n".encode())
        for name in names if verb in ("start", "restart", "reload-or-restart", "stop", "disable") else ():
            unit = self.units.setdefault(name, Unit())
            unit.active = False
            if verb == "disable":
                unit.enabled = False
            elif verb != "stop":
                self.start(name)
        return cai.Done(0 if self.units["apache2"].active or "apache2" not in names else 1)

    # ----- its applications' installers -----

    def _bash(self, args, output: Path, tick):
        assert args[1].endswith("install.sh")
        self.installers += 1
        code, said = self._installer(Path(args[1]).parent.parent)
        output.write_bytes(b"==> Checking the system\n" + self.says + said.encode())
        tick()
        self.meanwhile()
        return cai.Done(code, late=self.goes == "late")

    def _installer(self, code: Path) -> tuple[int, str]:
        """goes: "well"; "refuses" (before any change); "pip" (the code is replaced, then PyPI does not answer); "ends
        badly" (the new version runs, the installer fails after); "late" (killed once the new version runs)."""
        app = next(line.split('"')[1] for line in (code / "pyproject.toml").read_text().splitlines() if "name = " in line)
        src = self.path(f"/opt/{app}/src")
        if (src / ".git").exists():
            return 1, "error: stopped: update that clone\n"
        if self.goes == "refuses":
            return 1, "error: a first problem\n    more about it\nerror: stopped: nothing was changed.\n"
        shutil.rmtree(src.with_name("src.new"), ignore_errors=True)
        shutil.copytree(code, src.with_name("src.new"))  # the real ones never keep the folder itself
        if src.exists():
            shutil.rmtree(src.with_name("src.old"), ignore_errors=True)
            src.rename(src.with_name("src.old"))
        src.with_name("src.new").rename(src)
        shutil.rmtree(src.with_name("src.old"), ignore_errors=True)
        if self.goes == "pip":
            return 1, "error: no matching distribution\n"
        self._place(app)
        if not self.start(app):
            return 1, f"error: {app} did not start\n"
        self.units[app].enabled = True
        if self.goes in ("ends badly", "late"):
            return 1, "error: the last step failed\n"
        return 0, "==> Done\n"

    def _place(self, app: str) -> None:
        """What the installer makes from /opt/<app>/src."""
        src, venv = self.path(f"/opt/{app}/src"), self.path(f"/opt/{app}/venv")
        if app == "voice-apps":
            version = cai.constant((src / "src/voiceapps/__init__.py").read_text(), "__version__")
        else:
            version = cai.read_toml(src / "pyproject.toml")["project"]["version"]
        shutil.rmtree(venv, ignore_errors=True)
        about = f"lib/python3.13/site-packages/{app.replace('-', '_')}-{version}.dist-info/METADATA"
        put(venv, {"bin/pip": "", "bin/python": "", about: f"Name: {app}\nVersion: {version}\n"})
        snippet = (src / "snippet").read_text()
        put(self.root, {f"etc/systemd/system/{app}.service": f"unit {version}\n",
                        f"etc/apache2/{SITE}.d/{app}.conf": snippet, f"etc/apache2/{SITE}-ssl.d/{app}-ssl.conf": snippet})
        if app != "voice-apps":
            put(self.path("/etc/voice-apps.d"), {f"{app}.toml": (src / f"deploy/voice-apps/{app}.toml").read_text()})

    def install(self, app: str, version: str, **kwargs) -> None:
        """An application that is there from the start, and runs."""
        put(self.path(f"/opt/{app}/src"), tree(app, version, **kwargs))
        self._place(app)
        self.start(app)

    # ----- what the tests look at -----

    def state(self) -> dict:
        return json.loads(self.path("/var/lib/voice-apps-install/state.json").read_text())

    def log(self) -> str:
        return self.path("/var/lib/voice-apps-install/log").read_text(encoding="utf-8")

    def version(self, app: str) -> str:
        return cai.installed_version(self, app)

    def ran(self, words: str) -> bool:
        return any(words in command for command in self.commands)

    def sql(self, app: str, statement: str) -> list[tuple]:
        with closing(sqlite3.connect(self.path(f"/var/lib/{app}/{app}.db"))) as db:
            rows = db.execute(statement).fetchall()
            db.commit()
        return rows


def git(folder: Path, *args: str) -> str:
    env = {**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    for who in ("AUTHOR", "COMMITTER"):
        env |= {f"GIT_{who}_NAME": "Example", f"GIT_{who}_EMAIL": "example@example.net"}
    done = subprocess.run(["git", "-c", "core.autocrlf=false", *args], cwd=folder, env=env, capture_output=True, text=True,
                          check=True)
    return done.stdout.strip()


def publish(github: Path, app: str, versions: list[tuple[dict[str, str], str]], branch: str = "main") -> dict[str, str]:
    """A repository of darkponay's: one commit for each version, with its tag ("": none; "annotated v1.2.3": a tag that is
    an object of its own). Returns the commit of each tag, and of the branch."""
    folder = github / "darkponay" / f"{app}.git"
    folder.mkdir(parents=True)
    git(folder, "init", "-q", "--template=", "-b", branch)
    commits = {}
    for files, tag in versions:
        git(put(folder, files), "add", "-A")
        git(folder, "commit", "-q", "-m", "version")
        commits[branch] = git(folder, "rev-parse", "HEAD")
        if tag:
            git(folder, "tag", *(["-m", "release"] if tag.startswith("annotated ") else []), tag.split()[-1])
            commits[tag.split()[-1]] = commits[branch]
    return commits
