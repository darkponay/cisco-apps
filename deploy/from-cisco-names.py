#!/usr/bin/env python3
"""Moves a server from the old names (Cisco Apps, cisco-apps, cisco-pdm...) to the new ones (Voice Apps, voice-apps,
voice-pdm...). Once per server, as root, before the first installation under the new names:

    python3 deploy/from-cisco-names.py --check    say what is found and what would be done, change nothing
    python3 deploy/from-cisco-names.py            the same, ask, then do it
    python3 deploy/from-cisco-names.py --clean    when everything runs under the new names: remove what is left of the old
    --yes                                         do not ask

It stops the applications, gives their system users, settings and databases the new names, and takes away their old
services and Apache files. The new versions are then installed as usual: they find the settings and the databases in
their places. It installs nothing. Cut in the middle, it is run again: each step looks at what is still to be done.

Take a snapshot of the server first: it is the simplest way back. Until each application is installed again, it is
stopped: the phones have no directories, and with STM no call goes to the provider or comes from it.

To change by hand afterwards: bookmarks of /cisco-apps/ (now /voice-apps/), mail rules on CLM's messages (their subject
begins with "CLM:"), and the scripts and the monitoring that use an old name (it lists the files where it found one).

It only knows the six names below: any other cisco-... of the server is left alone. It never changes the content of a
database (names typed by the administrators, accounts in CUCM), but for what PDM keeps about its own place."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tomllib
from pathlib import Path

APPS = ("apps", "pdm", "umb", "prc", "clm", "stm")
UNITS = {"apps": ("cisco-apps-install.socket", "cisco-apps.service"),
         "stm": ("cisco-stm.service", "cisco-stm-asterisk.service")}
KEPT = "/var/backups/cisco-names"  # a copy of what is changed or removed; the databases hold passwords: root's alone
SPARE_BYTES = 1_000_000_000  # until --clean, the old Python environments stay beside the new ones
SYSTEMD, APACHE = "/etc/systemd/system", "/etc/apache2"
OUR_NAME = re.compile(rf"\bcisco-(?=(?:{'|'.join(APPS)})\b)")
OUR_LONG_NAMES = (
    (re.compile(r"\bCisco (?=(?:PDM|UMB|PRC|CLM|STM)\b)"), ""), (re.compile(r"\bCisco (?=Apps\b)"), "Voice "),
    (re.compile(r"\bCISCO_(?=(?:APPS|PDM|UMB|PRC|CLM|STM)_)"), "VOICE_"),
    (re.compile(r"\bX-Cisco-(?=(?:Apps|Pdm|Umb|Prc|Clm|Stm)-)"), "X-Voice-"),
)
# In the administrator's own lines, only what this script moves: a folder or a host of theirs may hold these names too.
OUR_PLACES = re.compile(rf"""((?:^|[\s"'=:])-?/(?:etc|opt|run|var/lib|var/www)/)cisco-(?=(?:{'|'.join(APPS)})\b)"""
                        rf"|\bcisco-(?=(?:{'|'.join(APPS)})(?:-install|-asterisk)?\.(?:service|socket)\b)", re.M)


class Stop(Exception):
    """Why nothing (more) is done, in one sentence."""


def renamed(text: str) -> str:
    for pattern, new in OUR_LONG_NAMES:
        text = pattern.sub(new, text)
    return OUR_NAME.sub("voice-", text)


def comments_renamed(text: str) -> str:
    """The settings of a file are the administrator's: only its comments take the new names."""
    return "".join(renamed(line) if line.lstrip().startswith("#") else line for line in text.splitlines(keepends=True))


def places_renamed(text: str) -> str:
    return OUR_LONG_NAMES[2][0].sub(OUR_LONG_NAMES[2][1], OUR_PLACES.sub(lambda m: f"{m[1] or ''}voice-", text))


def units(key: str) -> tuple[str, ...]:
    return UNITS.get(key, (f"cisco-{key}.service",))


class Move:
    def __init__(self, root: Path = Path("/"), run=None, say=print) -> None:
        self.root, self.run, self.say = root, run or self._run, say
        self.kept = self.path(KEPT)
        try:
            self.state = json.loads((self.kept / "state.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.state = {}
        except ValueError as err:
            raise Stop(f"{KEPT}/state.json cannot be read ({err}): remove it, then run this again") from None
        here = [key for key in APPS if any(self.path(p).exists() for p in (
            f"/etc/cisco-{key}", f"/var/lib/cisco-{key}", *(f"{SYSTEMD}/{unit}" for unit in units(key))))]
        begun = () if self.state.get("done") else self.state.get("apps", ())
        self.apps = [key for key in APPS if key in here or key in begun]

    def path(self, name: str) -> Path:
        return self.root / name.lstrip("/")

    @staticmethod
    def _run(*args: str) -> tuple[int, str]:
        done = subprocess.run(  # plain "su" keeps a user's PATH, without usermod's folder
            args, capture_output=True, text=True, errors="replace", stdin=subprocess.DEVNULL, check=False, cwd="/",
            env={**os.environ, "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"})
        return done.returncode, (done.stdout + done.stderr).strip()

    def must(self, *args: str) -> None:
        code, text = self.run(*args)
        if code:
            raise Stop(f"{' '.join(args)}: {text or f'exit {code}'}")

    def known(self, base: str, name: str) -> bool:
        return self.run("getent", base, name)[0] == 0

    # ----- what is found -----

    def check(self) -> None:
        """Whatever would stop the move in the middle, before anything changes."""
        if self.state.get("done"):
            raise Stop(f"{KEPT} is from an earlier move: give it another name first")
        if self.run("systemctl", "is-active", "--quiet", "cisco-apps-install@*.service")[0] == 0:
            raise Stop("an installation is in progress: wait for its end (Installation Status)")
        for folder in ("/etc/cisco-apps.d", "/etc/voice-apps.d"):
            others = [p.stem for p in sorted(self.path(folder).glob("*.toml"))
                      if p.stem not in {f"{word}-{key}" for word in ("cisco", "voice") for key in APPS}]
            if others:
                raise Stop(f"{', '.join(others)}: not an application this script knows ({folder}). It uses Cisco Apps and "
                           "would stop working. Uninstall it first (keep a copy of its database), move, then install its "
                           "version that has the new names")
        for key in self.apps:
            for folder in ("/etc", "/var/lib"):
                if self.path(f"{folder}/cisco-{key}").exists() and self.path(f"{folder}/voice-{key}").exists():
                    raise Stop(f"{folder}/cisco-{key} and {folder}/voice-{key} are both there: one of them is to be removed "
                               "first (look at both: the old one holds what is in service)")
            for base, name in (("passwd", "users"), ("group", "groups")):
                if self.known(base, f"cisco-{key}") and self.known(base, f"voice-{key}"):
                    raise Stop(f"the system {name} cisco-{key} and voice-{key} are both there: remove voice-{key} first "
                               f"(userdel voice-{key}; groupdel voice-{key})")
        for path in self._own_files():
            if (new := path.with_name(f"zz-{path.name}")).exists():
                raise Stop(f"{path} must be read after voice-...: give it a name that begins with zz- ({new.name} is taken)")
        need = sum(size(source) - size(self.kept / source.relative_to(self.root)) for source in self._sources())
        if shutil.disk_usage(self.path("/var")).free < need + SPARE_BYTES:
            raise Stop(f"not enough space on the disk: {(need + SPARE_BYTES) // 1_000_000} MB are needed in /var, for the "
                       "copies and for the new versions")
        if "pdm" in self.apps and not self.state:  # PDM's installer refuses to go on without it; the old PDM would be gone
            code, text = self.run("runuser", "-u", "cisco-apps", "--", "/opt/cisco-apps/venv/bin/cisco-apps", "settings",
                                  "--ready")
            if code:
                raise Stop(f"CUCM must work in Cisco Apps first, or PDM could not be installed again: {text}")

    def plan(self) -> None:
        self.say(f"Found under the old names: {', '.join(f'cisco-{key}' for key in self.apps)}")
        self.say("What is done:")
        self.say("  - they are stopped, until the new versions are installed"
                 + (" (STM's Asterisk too: the calls in progress are cut)" if "stm" in self.apps else ""))
        self.say(f"  - what is changed or removed is copied to {KEPT} first (the databases too: they hold passwords)")
        self.say("  - their system users, settings and databases take the new names (cisco-... becomes voice-...)")
        self.say("  - their old services, Apache files and commands go")
        self.say("What is not: CUCM, the phones, the mail server and the content of the databases do not change")
        self._say_mentions()

    # ----- the move -----

    def do(self) -> None:
        self.kept.mkdir(mode=0o700, parents=True, exist_ok=True)
        socket_unit = "cisco-apps-install.socket"
        if self.state.get("done") or not self.state:
            # Before anything stops: afterwards, nobody can tell what the administrator had turned off.
            self.state = {"apps": self.apps, "pages_install": not self.path(f"{SYSTEMD}/{socket_unit}").exists()
                          or self.run("systemctl", "is-enabled", "--quiet", socket_unit)[0] == 0}
            self._save()
        self.say("The applications stop")
        for key in self.apps:
            for unit in units(key):
                if self.path(f"{SYSTEMD}/{unit}").exists():
                    self.must("systemctl", "disable", "--now", unit)
        for step in (self.copies, self.users, self.folders, self.databases, self.asterisk, self.services, self.apache,
                     self.rest):
            step()
        self.state["done"] = True
        self._save()

    def _save(self) -> None:
        part = self.kept / "state.json.part"
        with part.open("w", encoding="utf-8") as file:
            json.dump(self.state, file)
            file.flush()
            os.fsync(file.fileno())  # after a power cut, an empty file would tell nothing
        part.replace(self.kept / "state.json")

    def _sources(self) -> list[Path]:
        names = ["/etc/cisco-apps.d", "/etc/tmpfiles.d/cisco-apps.conf"]
        for key in self.apps:
            names += [f"/etc/cisco-{key}", f"/var/lib/cisco-{key}"]
        sources = [self.path(name) for name in names]
        sources += [*self._unit_files(), *self._snippets(), *self._own_files(), *self._sites()]
        return [path for path in sources if path.exists()]

    def copies(self) -> None:
        self.say(f"What changes is copied to {KEPT}")
        for source in self._sources():
            # What still has its old name was not changed yet: a copy made by a first try is made again.
            to = self.kept / source.relative_to(self.root)
            part = to.with_name(to.name + ".part")
            remove(part)
            remove(to)
            part.parent.mkdir(parents=True, exist_ok=True)
            copy(source, part)
            part.rename(to)
        if hasattr(os, "sync"):
            os.sync()

    def users(self) -> None:
        self.say("The system users")
        for key in self.apps:
            old, new = f"cisco-{key}", f"voice-{key}"
            if self.known("group", old):
                self.must("groupmod", "-n", new, old)  # the same number, the same members (Apache's www-data)
            if self.known("passwd", old):
                self.must("usermod", "-l", new, "-d", f"/var/lib/{new}", old)

    def folders(self) -> None:
        self.say("The settings")
        for key in self.apps:
            for folder in ("/etc", "/var/lib"):
                self._rename(f"{folder}/cisco-{key}", f"{folder}/voice-{key}")
        self._rename("/etc/cisco-apps.d", "/etc/voice-apps.d")
        self._rename("/etc/voice-apps/cisco-apps.toml", "/etc/voice-apps/voice-apps.toml")
        for key in APPS[1:]:
            remove(self.path(f"/etc/voice-apps.d/cisco-{key}.toml.bak"))
            self._rename(f"/etc/voice-apps.d/cisco-{key}.toml", f"/etc/voice-apps.d/voice-{key}.toml")
        for file in (*self.path("/etc/voice-apps").glob("*.toml"), *self.path("/etc/voice-apps.d").glob("voice-*.toml")):
            rewrite(file, comments_renamed)
        for key in self.apps:  # where the database is and where the service listens: the unit of the new version makes both
            rewrite(self.path(f"/etc/voice-{key}/config.toml"), lambda text, key=key: comments_renamed(re.sub(
                rf'^(\s*(?:path|listen_socket)\s*=\s*["\'])(/var/lib|/run)/cisco-{key}/(?:cisco-{key}(?=\.db))?',
                lambda m: f"{m[1]}{m[2]}/voice-{key}/" + (f"voice-{key}" if m[0].endswith(f"/cisco-{key}") else ""),
                text, flags=re.M)))

    def databases(self) -> None:
        self.say("The databases")
        for key in self.apps:
            for ending in ("-wal", "-shm", ""):  # the last writes may still be in -wal: the three go together
                self._rename(f"/var/lib/voice-{key}/cisco-{key}.db{ending}", f"/var/lib/voice-{key}/voice-{key}.db{ending}")
        if "pdm" in self.apps:
            self._pdm()

    def _pdm(self) -> None:
        """PDM's directory sync job stops when its database is not where it was started, and tells by a name of its own
        that it stopped itself: both follow the move (voicepdm: cucm/linejob.py installation(), store.py LINE_BY_PDM)."""
        try:
            settings = tomllib.loads(read(self.path("/etc/voice-pdm/config.toml")))
        except FileNotFoundError:
            settings = {}
        name = settings.get("database", {}).get("path", "/var/lib/voice-pdm/voice-pdm.db")
        if not (file := self.path(name)).is_file():
            return
        old = self.path(re.sub(r"^/var/lib/voice-pdm/", "/var/lib/cisco-pdm/", name).replace("/voice-pdm.db", "/cisco-pdm.db"))
        try:
            machine = self.path("/etc/machine-id").read_text(encoding="ascii").strip()
        except (OSError, UnicodeDecodeError):
            machine = ""

        def place(path: Path) -> str:
            text = json.dumps([machine, socket.gethostname(), str(path.resolve())], ensure_ascii=False)
            return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]

        db = sqlite3.connect(file)
        try:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'line_job'").fetchone():
                with db:
                    db.execute("UPDATE line_job SET installation = ? WHERE installation = ?", (place(file), place(old)))
                    db.execute("UPDATE line_job SET changed_by = 'Phone Directories Manager' WHERE changed_by = 'Cisco PDM'")
                    db.execute("UPDATE line_job SET in_flight_run_file = replace(in_flight_run_file, ?, ?)",
                               (str(old.parent), str(file.parent)))
        finally:
            db.close()

    def asterisk(self) -> None:
        if "stm" not in self.apps:
            return
        self.say("STM's Asterisk (it is not compiled again)")
        self.path("/opt/voice-stm").mkdir(exist_ok=True)
        self.path("/opt/voice-stm").chmod(0o755)
        self._rename("/opt/cisco-stm/asterisk", "/opt/voice-stm/asterisk")
        # Its files are what Asterisk accepted last: a change saved in STM and not applied is not in them, and must not be.
        # They are made what the new version writes for the same trunks.
        for file in self.path("/var/lib/voice-stm/asterisk/etc").glob("*.conf"):
            rewrite(file, lambda text: re.sub(r"^(user_agent\s*=\s*)Cisco STM$", r"\1voice-stm", re.sub(
                r"^; Generated by Cisco STM\b", "; Generated by STM", text, flags=re.M), flags=re.M))
        rewrite(self.path("/var/lib/voice-stm/asterisk/etc/asterisk.conf"), renamed)

    def _unit_names(self) -> list[str]:
        return [name for key in self.apps for name in (*units(key), *(["cisco-apps-install@.service"] * (key == "apps")))]

    def _unit_files(self) -> list[Path]:
        return [path for name in self._unit_names() for ending in ("", ".old", ".d")
                if (path := self.path(f"{SYSTEMD}/{name}{ending}")).exists()]

    def services(self) -> None:
        self.say("The services")
        for path in self._unit_files():
            new = path.with_name(OUR_NAME.sub("voice-", path.name))
            if path.suffix == ".d":  # the administrator's own lines (systemctl edit)
                path.rename(new)
            elif path.name == "cisco-apps-install.socket" and not self.state["pages_install"]:
                path.rename(new)  # there and not enabled: the installer leaves it so
            else:
                path.unlink()
        for name in self._unit_names():
            folder = self.path(f"{SYSTEMD}/{OUR_NAME.sub('voice-', name)}.d")
            for file in sorted(folder.glob("*.conf")):
                rewrite(file, places_renamed)
                self.say(f"  your own lines for this service are kept, with the new names; look at them: {SYSTEMD}/{folder.name}")
        self.must("systemctl", "daemon-reload")
        self.run("systemctl", "reset-failed", *self._unit_names())

    def _snippets(self) -> list[Path]:
        return [path for key in self.apps for name in (f"*.d/cisco-{key}.conf", f"*-ssl.d/cisco-{key}-ssl.conf")
                for ending in ("", ".bak") for path in self.path(APACHE).glob(name + ending)]

    def _sites(self) -> list[Path]:
        return [path for path in self.path(f"{APACHE}/sites-available").glob("*.conf")
                if comments_renamed(read(path)) != read(path)]

    def _own_files(self) -> list[Path]:
        """The administrator's files that Apache read after ours (the last one wins), and would now read before."""
        return [path for path in self._after_ours() if not path.name.startswith(("cisco-", "voice-"))]

    def _after_ours(self) -> list[Path]:
        found = []
        for folder in sorted({path.parent for path in self._snippets()}):
            ours = sorted(path.name for path in self._snippets() if path.parent == folder and path.suffix == ".conf")
            found += [path for path in sorted(folder.glob("*.conf"))
                      if ours and path.name not in ours and ours[0] < path.name < OUR_NAME.sub("voice-", ours[-1])]
        return found

    def apache(self) -> None:
        self.say("Apache's files")
        own = self._own_files()
        for path in self._after_ours():
            if path in own:
                path.rename(path.with_name(f"zz-{path.name}"))
                self.say(f"  {path.name} is now zz-{path.name}: it must be read after the applications' files, as before")
            else:  # perhaps another application's
                self.say(f"  {path.name} was read after files of the applications and is now read before them: if it changes "
                         "something of theirs (who may connect...), give it a name that begins with zz-")
        for path in self._sites():
            rewrite(path, comments_renamed)
        for path in self._snippets():
            path.unlink()

    def rest(self) -> None:
        self._rename("/var/www/cisco-apps", "/var/www/voice-apps")
        for name in ("/etc/tmpfiles.d/cisco-apps.conf", "/run/cisco-apps.d", "/run/cisco-apps-install.sock",
                     "/var/lib/cisco-apps-install", "/usr/local/sbin/cisco-apps-install", "/usr/local/sbin/cisco-apps-update",
                     *(f"/usr/local/bin/cisco-{key}" for key in self.apps)):
            remove(self.path(name))

    def _rename(self, old: str, new: str) -> None:
        if self.path(old).exists():
            if self.path(new).exists():
                raise Stop(f"{old} and {new} are both there")
            self.path(old).rename(self.path(new))

    # ----- afterwards -----

    def mentions(self) -> list[str]:
        """The administrator's own files that use an old name, and that this script does not change (a comment says nothing)."""
        found, ours = [], {*self._snippets(), *self._unit_files()}
        for pattern in ("etc/crontab", "etc/cron.*/*", "var/spool/cron/crontabs/*", "etc/sudoers.d/*", "root/.bashrc",
                        "root/.bash_aliases", "root/.profile", "etc/apache2/*.d/*.conf", "etc/apache2/sites-available/*.conf",
                        "etc/systemd/system/*.service", "etc/systemd/system/*.timer", "etc/systemd/system/*.d/*.conf"):
            for path in sorted(self.root.glob(pattern)):
                try:
                    if path.is_file() and not ours & {path, path.parent} and OUR_NAME.search(comments_renamed(read(path))):
                        found.append("/" + path.relative_to(self.root).as_posix())
                except OSError:
                    continue
        return found

    def _say_mentions(self) -> None:
        if found := self.mentions():
            self.say("These files use an old name. What they do stops working until you change them:")
            for name in found:
                self.say(f"  - {name}")

    def after(self, script: Path) -> None:
        self.say("")
        self.say("Moved. Now install the new versions, Voice Apps first:")
        self.say(f"  bash {script.with_name('install.sh').as_posix()}")
        for key in (key for key in self.apps if key != "apps"):
            self.say(f"  voice-apps-install https://github.com/darkponay/voice-{key}")
        self.say("Everybody logs in again. The address of the administration pages is now /voice-apps/; /pdm, /umb, /prc,")
        self.say("/clm and /stm do not change. The logs of before stay under the old names (journalctl -u cisco-pdm).")
        self._say_mentions()
        self.say(f"When everything runs, remove what is left ({KEPT} holds passwords):")
        self.say(f"  python3 {script.as_posix()} --clean")

    def leftovers(self) -> list[Path]:
        if self.apps:
            raise Stop(f"{', '.join(f'cisco-{key}' for key in self.apps)}: not moved to the new names yet (run this without "
                       "--clean)")
        if not self.path("/opt/voice-apps/venv").exists():
            raise Stop("Voice Apps is not installed yet: keep this until everything runs under the new names")
        for key in self.state.get("apps", ()):
            if not self.path(f"/opt/voice-{key}/venv").exists():
                self.say(f"voice-{key} is not installed. What it needs stays, in /etc/voice-{key} and /var/lib/voice-{key}: only "
                         "its old version and the copies go")
        names = [*(f"/opt/cisco-{key}" for key in APPS), *(f"/var/backups/cisco-apps/cisco-{key}" for key in APPS), KEPT]
        return [path for name in names if (path := self.path(name)).exists()]


def read(path: Path) -> str:
    return path.read_bytes().decode("utf-8", "surrogateescape")


def rewrite(path: Path, change) -> None:
    """The file keeps its owner and its mode, and is never half written."""
    if path.is_file() and (new := change(read(path))) != read(path):
        part = path.with_name(path.name + ".part")
        remove(part)
        copy(path, part)
        part.write_bytes(new.encode("utf-8", "surrogateescape"))
        part.replace(path)


def copy(source: Path, to: Path) -> None:
    """With the owners and the modes, a link as a link."""
    if source.is_dir() and not source.is_symlink():
        to.mkdir(mode=0o700)
        for child in source.iterdir():
            copy(child, to / child.name)
        shutil.copystat(source, to)
    elif source.is_file() or source.is_symlink():  # a socket or a pipe is not copied
        shutil.copy2(source, to, follow_symlinks=False)
    if hasattr(os, "lchown") and os.path.lexists(to):
        about = source.lstat()
        os.lchown(to, about.st_uid, about.st_gid)


def size(path: Path) -> int:
    return sum(file.lstat().st_size for file in (path, *path.rglob("*"))) if path.exists() else 0


def remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def main(argv: list[str] | None = None, server=None, ask=input) -> int:
    parser = argparse.ArgumentParser(prog="from-cisco-names.py", description="Moves a server from the old names (cisco-apps, "
                                     "cisco-pdm...) to the new ones (voice-apps, voice-pdm...).")
    what = parser.add_mutually_exclusive_group()
    what.add_argument("--check", action="store_true", help="say what would be done, change nothing")
    what.add_argument("--clean", action="store_true", help="afterwards: remove what is left of the old names")
    parser.add_argument("--yes", action="store_true", help="do not ask")
    args = parser.parse_args(argv)
    if server is None and os.geteuid() != 0:
        print("Run it as root.", file=sys.stderr)
        return 1

    def agreed(question: str) -> bool:
        try:
            return args.yes or ask(f"{question} [y/N] ").strip().lower() in ("y", "yes")
        except EOFError:
            return False

    try:
        move = (server or Move)()
        if args.clean:
            left = move.leftovers()
            for path in left:
                move.say(f"  {path}")
            if not left:
                move.say("Nothing is left of the old names.")
            elif agreed("Remove these for good?"):
                for path in left:
                    remove(path)
                backups = move.path("/var/backups/cisco-apps")
                if backups.is_dir() and not any(backups.iterdir()):
                    backups.rmdir()
                move.say("Removed.")
            return 0
        if not move.apps:
            move.say("Nothing here has the old names: there is nothing to move.")
            return 0
        move.check()
        move.plan()
        if args.check:
            return 0
        if not agreed("Go on?"):
            move.say("Nothing was changed.")
            return 1
        move.do()
        move.after(Path(__file__).resolve())
    except (Stop, OSError, sqlite3.Error) as err:
        print(f"Stopped: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
