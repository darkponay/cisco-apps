"""voice-apps-install: the links it accepts, what it shows of them, and whole installations on a made-up server
(tests/fake_host.py), with their way back."""

from __future__ import annotations

import ast
import contextlib
import http.server
import io
import json
import os
import re
import shutil
import socket
import sqlite3
import sys
import threading
import time
from contextlib import closing
from pathlib import Path

import pytest

from tests.fake_host import ROOT, FakeHost, cai, git, publish, put, tree
from voiceapps import LEVEL

COMMAND = ROOT / "bin" / "voice-apps-install"
BASH = shutil.which("bash")
PDM = "https://github.com/darkponay/voice-pdm"
BACKUP = "/var/backups/voice-apps/voice-pdm"
STATE_KEYS = {"id", "app", "name", "from_version", "to_version", "link", "kind", "ref", "commit", "started_at", "ended_at",
              "started_by", "state", "reason", "changed", "put_back", "backup", "notes", "pid", "pid_started"}


@pytest.fixture
def host(tmp_path):
    return FakeHost(tmp_path)


@pytest.fixture(scope="module")
def github(tmp_path_factory):
    """darkponay's repositories, and their commits: PDM with releases, UMB without any, and some mistakes."""
    folder = tmp_path_factory.mktemp("github")
    commits = {
        "voice-pdm": publish(folder, "voice-pdm", [
            (tree("voice-pdm", "0.9.0"), "annotated v0.9.0"), (tree("voice-pdm", "0.10.0"), "v0.10.0"),
            (tree("voice-pdm", "0.3.0"), "v0.3.0"), (tree("voice-pdm", "0.2.0"), "v2.0.0-rc1"),
            (tree("voice-pdm", "0.10.1"), "private-history")]),
        "voice-umb": publish(folder, "voice-umb", [(tree("voice-umb", "0.2.1"), "")], branch="trunk"),
        "voice-apps": publish(folder, "voice-apps", [(tree("voice-apps", "1.3.0"), "v1.3.0")]),
        "voice-bad": publish(folder, "voice-bad", [(tree("voice-bad", "0.1.0"), "v0.2.0")]),
        "voice-other": publish(folder, "voice-other", [(tree("voice-pdm", "0.1.0"), "")]),
        "voice-none": publish(folder, "voice-none", [({"README.md": "nothing\n"}, "")]),
    }
    return folder, commits


@pytest.fixture
def hub(host, github):
    """The server, with these repositories."""
    host.github, host.commits = github
    return host


def show(host, link, capsys):
    code = cai.main(["--show", link], host)
    answer = json.loads(capsys.readouterr().out)
    assert code == (0 if answer["ok"] else 1)
    return answer


def install(host, files, who="admin"):
    """The installation of these files, from a folder of the server: no git, but the same steps."""
    folder = host.root / "new"
    shutil.rmtree(folder, ignore_errors=True)
    put(folder, files)
    app = next(line.split('"')[1] for line in files["pyproject.toml"].splitlines() if "name" in line)
    done = cai.Installation(host, folder, app, "", who).run()
    state = host.state()
    assert set(state) == STATE_KEYS and done == (state["state"] == "complete") and state["ended_at"]
    assert not host.path("/var/lib/voice-apps-install/work").exists()
    return state


def ask(host, request, connection=None):
    """One request on the socket: what is answered, and whether the installation is complete."""
    client, server = socket.socketpair()
    with client:
        client.sendall(request if isinstance(request, bytes) else json.dumps(request).encode() + b"\n")
        code = cai.serve(host, connection(server) if connection else server)
        client.settimeout(5)
        with client.makefile("rb") as file:
            return json.loads(file.read()), code


# ----- the file -------------------------------------------------------------------------------------


def test_the_command_needs_nothing_but_debians_python():
    """It goes on working while /opt/voice-apps is replaced or broken: it imports nothing of it."""
    text = COMMAND.read_text(encoding="utf-8")
    assert text.startswith("#!/usr/bin/python3 -I\n") and b"\r" not in COMMAND.read_bytes()
    assert max(map(len, text.splitlines())) <= 125
    names = {alias.name if isinstance(node, ast.Import) else node.module for node in ast.walk(ast.parse(text))
             if isinstance(node, ast.Import | ast.ImportFrom) for alias in node.names}
    assert {name.split(".")[0] for name in names} <= sys.stdlib_module_names


# ----- the link --------------------------------------------------------------------------------------


@pytest.mark.parametrize("text, tag, released", [
    (PDM, "", False), (f"  {PDM}/ ", "", False), (f"{PDM}.git", "", False), ("github.com/darkponay/voice-pdm", "", False),
    ("http://www.github.com/DarkPonay/Voice-PDM/", "", False), (f"{PDM}?tab=readme-ov-file#readme", "", False),
    ("www.github.com/darkponay/voice-pdm.git/", "", False), (f"{PDM}/releases", "", True),
    (f"{PDM}/releases/latest", "", True), (f"{PDM}/tags/", "", True), (f"{PDM}/releases/tag/v0.2.0", "v0.2.0", False),
    (f"{PDM}/releases/download/v0.2.0/voice-pdm.tar.gz", "v0.2.0", False),
    (f"{PDM}/archive/refs/tags/v0.2.0.zip", "v0.2.0", False), (f"{PDM}/archive/refs/tags/v0.2.0.tar.gz", "v0.2.0", False),
])
def test_the_links_of_a_repository_and_of_its_releases_are_accepted(text, tag, released):
    link = cai.parse(text)
    assert link == cai.Link("darkponay", "voice-pdm", tag, released)
    assert str(link) == PDM + (f"/releases/tag/{tag}" if tag else "")
    assert cai.parse(str(link)).tag == tag  # what the page sends back


@pytest.mark.parametrize("text, code", [
    ("", "link"), ("voice-pdm", "link"), ("git@github.com:darkponay/voice-pdm.git", "link"), ("--upload-pack=id", "link"),
    ("ext::sh -c id", "link"), ("https://gitlab.com/darkponay/voice-pdm", "link"), ("https://github.com/darkponay", "link"),
    ("https://github.com@evil.example/darkponay/voice-pdm", "link"), ("https://github.com.evil.example/a/voice-pdm", "link"),
    ("https://user:x@github.com/darkponay/voice-pdm", "link"), ("https://github.com:8443/darkponay/voice-pdm", "link"),
    (f"{PDM} {PDM}", "link"), (f"{PDM}\n{PDM}", "link"), (f"{PDM}\\x", "link"),
    ("https://github.com/dark\u043eponay/voice-pdm", "link"),
    ("https://github.com/-x/voice-pdm", "link"), (f"{PDM}/commit/{'a' * 40}", "link"), (f"{PDM}/tree/main", "link"),
    (f"{PDM}/tree/{'a' * 40}", "link"), (f"{PDM}/issues", "link"), (f"{PDM}/releases/tag", "link"), ("https://[x", "link"),
    ("https://github.com/" + "a" * 600, "link"), (f"{PDM}/blob/main/deploy/install.sh", "file"),
    (f"{PDM}/raw/main/x", "file"), (f"{PDM}/archive/refs/heads/main.zip", "file"),
    ("https://github.com/pallets/jinja", "notapp"), ("https://github.com/darkponay/../voice-pdm", "notapp"),
    ("https://github.com/darkponay/cisco-old", "notapp"),  # as the repositories were named before level 8
    ("https://github.com/darkponay/voice-pdm-x", "notapp"), (f"{PDM}/releases/tag/v1.0", "release"),
    (f"{PDM}/releases/tag/1.0.0", "release"), (f"{PDM}/releases/tag/v1.0.0-rc1", "release"),
    (f"{PDM}/releases/tag/v10000.0.0", "release"), (f"{PDM}/releases/tag/v\u0661.0.0", "link"),
    (f"{PDM}/releases/tag/--exec", "release"),
])
def test_every_other_link_is_refused(text, code):
    with pytest.raises(cai.Refused) as refused:
        cai.parse(text)
    assert refused.value.code == code and str(refused.value).endswith((".", "voice-..."))


def test_only_the_owners_of_the_servers_list_are_allowed(host, capsys):
    cai.check_owner(host, cai.parse("https://github.com/DARKPONAY/voice-pdm"))  # GitHub ignores the case, the list too
    answer = show(host, "https://github.com/somebody/voice-pdm", capsys)
    assert answer["code"] == "owner" and "somebody" in answer["error"] and "/etc/voice-apps/install.toml" in answer["error"]
    for text in ("", "owners = []\n", 'owners = "darkponay"\n', "owners = [", "owners = [7]\n"):
        put(host.root, {"etc/voice-apps/install.toml": text})
        assert show(host, PDM, capsys)["code"] == "owner", text
    host.path("/etc/voice-apps/install.toml").unlink()
    assert show(host, PDM, capsys)["code"] == "owner"
    assert not host.commands  # refused before anything is asked


# ----- what a link gives -------------------------------------------------------------------------------


def test_a_repositorys_link_gives_its_highest_release(hub, capsys):
    hub.install("voice-pdm", "0.9.0")
    assert show(hub, f" {PDM}/ ", capsys) == {
        "ok": True, "app": "voice-pdm", "name": "PDM", "link": PDM, "kind": "release", "ref": "v0.10.0",
        "latest": True, "commit": hub.commits["voice-pdm"]["v0.10.0"], "version": "0.10.0", "installed": "0.9.0",
        "change": "newer", "level_needed": 7, "level": LEVEL}
    assert show(hub, f"{PDM}/releases/latest", capsys)["link"] == PDM
    # Only names are fetched, and nothing of the repository is run, nor written on the server.
    assert not hub.installers and not any("fetch" in c and re.search("[0-9a-f]{40}", c) for c in hub.commands)
    assert not list(hub.path("/var/lib/voice-apps-install").iterdir())


def test_a_releases_link_gives_this_release(hub, capsys):
    hub.install("voice-pdm", "0.9.0")
    answer = show(hub, f"{PDM}/releases/tag/v0.9.0", capsys)  # an annotated tag: its commit, not the tag's own number
    assert (answer["ref"], answer["latest"], answer["change"]) == ("v0.9.0", False, "same")
    assert answer["commit"] == hub.commits["voice-pdm"]["v0.9.0"] and answer["link"] == f"{PDM}/releases/tag/v0.9.0"
    answer = show(hub, f"{PDM}/releases/download/v0.3.0/x.zip", capsys)
    assert (answer["ok"], answer["version"], answer["change"]) == (True, "0.3.0", "older")  # said, not an error
    answer = show(hub, f"{PDM}/releases/tag/v9.9.9", capsys)
    assert (answer["code"], answer["error"]) == ("release", "voice-pdm has no release v9.9.9.")


def test_a_repository_without_a_release_gives_its_default_branch(hub, capsys):
    link = "https://github.com/darkponay/voice-umb"
    answer = show(hub, link, capsys)
    assert (answer["kind"], answer["ref"], answer["latest"]) == ("branch", "trunk", False)
    assert (answer["commit"], answer["change"], answer["installed"]) == (hub.commits["voice-umb"]["trunk"], "new", "")
    assert answer["name"] == "voice-umb"  # neither installed here, nor a preset: its repository gives no name
    for page in ("releases", "releases/latest", "tags"):
        answer = show(hub, f"{link}/{page}", capsys)
        assert (answer["code"], answer["error"]) == ("release", "voice-umb has no release yet.")


def test_voice_apps_gives_its_version_in_its_code(hub, capsys):
    answer = show(hub, "https://github.com/darkponay/voice-apps", capsys)
    assert (answer["name"], answer["version"], answer["installed"]) == ("Voice Apps", "1.3.0", "1.2.0")
    assert (answer["change"], answer["level_needed"]) == ("newer", 0)


@pytest.mark.parametrize("app, code, words", [
    ("voice-bad", "release", "The release v0.2.0 holds version 0.1.0"),
    ("voice-other", "notapp", "voice-other holds voice-pdm"),
    ("voice-none", "notapp", "pyproject.toml"), ("voice-zzz", "network", "GitHub"),
])
def test_a_repository_that_is_not_an_application_is_refused(hub, capsys, app, code, words):
    answer = show(hub, f"https://github.com/darkponay/{app}", capsys)
    assert answer["code"] == code and words in answer["error"]


@pytest.mark.parametrize("error, code, words", [
    ("fatal: could not read Username for 'https://x': terminal prompts disabled", "missing", "no public repository"),
    ("remote: Repository not found.\nfatal: repository 'x' not found", "missing", "no public repository"),
    ("fatal: unable to access 'x': Could not resolve host: github.com", "network", "cannot reach github.com"),
    ("fatal: unable to access 'x': Failed to connect to github.com port 443", "network", "cannot reach github.com"),
    ("fatal: unable to access 'x': The requested URL returned error: 429", "network", "more requests"),
    ("fatal: something\x1b[31m else", "network", "(fatal: something[31m else)"), ("", "network", "(no answer)"),
])
def test_what_git_says_becomes_a_plain_sentence(host, monkeypatch, capsys, error, code, words):
    monkeypatch.setattr(host, "run", lambda args, **kwargs: cai.Done(128, err=error))
    answer = show(host, PDM, capsys)
    assert answer["code"] == code and words in answer["error"]


def test_a_slow_github_and_a_missing_git_are_said(host, monkeypatch, capsys):
    monkeypatch.setattr(host, "run", lambda args, **kwargs: cai.Done(-9, late=True))
    assert "in time" in show(host, PDM, capsys)["error"]
    monkeypatch.setattr(host, "run", lambda args, **kwargs: cai.Done(127, err="git: No such file or directory"))
    assert show(host, PDM, capsys)["code"] == "internal"

    def broken(args, **kwargs):
        raise RuntimeError("a mistake")

    monkeypatch.setattr(host, "run", broken)
    assert show(host, PDM, capsys)["code"] == "internal"  # still one JSON object


@pytest.mark.parametrize("change, words", [
    ({"level": LEVEL + 1}, f"needs voice-apps level {LEVEL + 1}: upgrade Voice Apps first"), ({"level": 5}, "does not use this server's login"),
    ({"level": None}, "does not use this server's login"),
])
def test_an_application_for_another_level_is_refused(host, change, words):
    with pytest.raises(cai.Refused, match=re.escape(words)) as refused:
        cai.look(host, cai.Folder(put(host.root / "new", tree("voice-umb", "0.2.0", **change))))
    assert refused.value.code == "level"


def test_what_is_missing_in_the_code_is_said(host):
    for name, text, words in (("deploy/install.sh", None, "it has no deploy/install.sh"),
                              ("pyproject.toml", '[project]\nname = "voice-umb"\n', "no version of the form 1.2.3"),
                              ("pyproject.toml", "[project", "names none"),
                              ("pyproject.toml", "project = 3\n", "names none"),
                              ("pyproject.toml", '[project]\nname = "other"\nversion = "1.0.0"\n', "names none")):
        folder = put(host.root / "new", tree("voice-umb", "0.2.0"))
        (folder / name).unlink()
        if text:
            put(folder, {name: text})
        with pytest.raises(cai.Refused, match=words):
            cai.look(host, cai.Folder(folder))


# ----- the upgrades there are ----------------------------------------------------------------------------


def upgrades(host, capsys):
    """What --upgrades says, by application."""
    assert cai.main(["--upgrades"], host) == 0
    answer = json.loads(capsys.readouterr().out)
    assert answer["ok"] is True and set(answer) == {"ok", "apps"}
    return answer["apps"]


def test_the_repositories_of_all_that_is_installed_are_read_together(hub, monkeypatch, capsys):
    asked, upgrade = [], cai.upgrade
    monkeypatch.setattr(cai, "upgrade", lambda host, app, until: asked.append(app) or upgrade(host, app, until))
    hub.install("voice-pdm", "0.9.0")
    hub.install("voice-umb", "0.2.1")
    hub.install("voice-none", "0.1.0")  # its repository is no application
    put(hub.path("/etc/voice-apps.d"), {"voice-old.toml.bak": "", "voice-Odd_One.toml": "", "voice-apps.toml": ""})
    before = sorted(hub.root.rglob("*"))
    found = upgrades(hub, capsys)
    assert list(found) == ["voice-apps", "voice-none", "voice-pdm", "voice-umb"]
    assert sorted(asked) == list(found)  # each one once
    assert found["voice-pdm"] == show(hub, PDM, capsys)  # the same words, for the same page
    assert {app: one.get("change") for app, one in found.items()} == {
        "voice-apps": "newer", "voice-pdm": "newer", "voice-umb": "same", "voice-none": None}
    assert (found["voice-none"]["ok"], found["voice-none"]["code"]) == (False, "notapp")
    # Any user may ask: nothing is installed, run, or written.
    assert not hub.installers and sorted(hub.root.rglob("*")) == before


def test_an_upgrade_that_needs_a_newer_voice_apps_says_its_version(host, monkeypatch, capsys):
    """The page tells that there is one, and what to do first."""
    folder = put(host.root / "new", tree("voice-pdm", "0.4.0", level=LEVEL + 1))
    monkeypatch.setattr(cai, "Repository", lambda host, link, *more: cai.Folder(folder))
    host.install("voice-pdm", "0.3.0")
    found = upgrades(host, capsys)["voice-pdm"]
    assert (found["code"], found["version"]) == ("level", "0.4.0") and "upgrade Voice Apps first" in found["error"]
    assert "version" not in show(host, "https://github.com/somebody/voice-pdm", capsys)


@pytest.mark.parametrize("link", [PDM, f"{PDM}/releases/tag/v0.10.0"])
def test_the_repository_of_an_installation_is_remembered(hub, link):
    put(hub.path("/var/lib/voice-apps-install"), {"sources.json": '{"voice-umb": "https://github.com/x/voice-umb"}'})
    commit = hub.commits["voice-pdm"]["v0.10.0"]
    assert cai.Installation(hub, cai.parse(link), "voice-pdm", commit, "admin").run()
    assert cai.sources(hub) == {"voice-umb": "https://github.com/x/voice-umb", "voice-pdm": PDM}


def test_only_what_runs_now_is_remembered(hub):
    """A version that is taken back says nothing of where the one in service came from; a folder neither."""
    hub.install("voice-pdm", "0.2.0")
    hub.goes = "pip"
    assert not cai.Installation(hub, cai.parse(PDM), "voice-pdm", hub.commits["voice-pdm"]["v0.10.0"], "admin").run()
    assert hub.state()["put_back"] and hub.version("voice-pdm") == "0.2.0" and cai.sources(hub) == {}
    hub.goes = "well"
    assert install(hub, tree("voice-pdm", "0.3.0"))["state"] == "complete" and cai.sources(hub) == {}


def test_where_the_upgrades_are_looked_for(host):
    def links(app="voice-pdm"):
        return [str(link) for link in cai.repositories(host, app)]

    kept = host.path("/var/lib/voice-apps-install/sources.json")
    put(host.root, {"etc/voice-apps/install.toml": 'owners = ["DarkPonay", "example", "not one", 7]\n'})
    every = [PDM, "https://github.com/example/voice-pdm"]
    assert links() == every  # installed by hand, or before the first version that remembers
    kept.write_text('{"voice-pdm": "https://github.com/example/voice-pdm"}')
    assert links() == every[1:] and links("voice-umb") == [f"https://github.com/{owner}/voice-umb"
                                                           for owner in ("darkponay", "example")]
    # Not allowed any more, of another application, or not a link: as if nothing was kept.
    for text in ('{"voice-pdm": "https://github.com/gone/voice-pdm"}', '{"voice-pdm": "https://github.com/example/voice-umb"}',
                 '{"voice-pdm": 7}', '["voice-pdm"]', "{", '{"voice-pdm": "https://evil.example/example/voice-pdm"}'):
        kept.write_text(text)
        assert links() == every, text


def test_the_next_owner_is_asked_only_when_the_first_has_no_such_repository(host, monkeypatch, capsys):
    put(host.root, {"etc/voice-apps/install.toml": 'owners = ["one", "two", "three"]\n'})
    asked, codes = [], {"one": "missing", "two": "network"}

    def find(host, link, seconds):
        asked.append(link.owner)
        raise cai.Refused(codes.get(link.owner, "missing"), f"{link.owner} says no.")

    monkeypatch.setattr(cai, "find", find)
    assert upgrades(host, capsys)["voice-apps"]["error"] == "two says no." and asked == ["one", "two"]
    codes["two"] = "missing"
    assert upgrades(host, capsys)["voice-apps"]["code"] == "missing" and asked[2:] == ["one", "two", "three"]


def test_nobody_is_allowed_or_the_time_is_over(host, monkeypatch, capsys):
    assert cai.UPGRADES_SECONDS + 2 < cai.SHOW_SECONDS + 2 <= 20  # what the page waits
    put(host.root, {"etc/voice-apps/install.toml": "owners = []\n"})
    assert upgrades(host, capsys)["voice-apps"]["code"] == "owner"
    put(host.root, {"etc/voice-apps/install.toml": 'owners = ["not one"]\n'})
    assert upgrades(host, capsys)["voice-apps"]["code"] == "owner"
    put(host.root, {"etc/voice-apps/install.toml": 'owners = ["darkponay"]\n'})
    monkeypatch.setattr(cai, "UPGRADES_SECONDS", 0)  # those that wait for their turn do not start after the end
    assert upgrades(host, capsys)["voice-apps"] == {"ok": False, "code": "network", "error": cai.LATE}
    assert not host.commands


def test_an_unexpected_fault_of_one_leaves_the_others(hub, monkeypatch, capsys):
    hub.install("voice-pdm", "0.9.0")
    look = cai.look
    monkeypatch.setattr(cai, "look", lambda host, source: look(host, source) if source.app != "voice-pdm" else 1 / 0)
    found = upgrades(hub, capsys)
    assert found["voice-pdm"]["code"] == "internal" and found["voice-apps"]["ok"]


def test_the_question_takes_nothing_else(host, capsys):
    for more in (["--upgrades", PDM], [PDM, "--upgrades"], ["--upgrades", "--yes"]):
        with pytest.raises(SystemExit) as stopped:
            cai.main(more, host)
        assert stopped.value.code == 2 and not host.commands


def test_the_name_is_the_menus_then_the_repositorys(host):
    assert cai.name_of(host, "voice-umb") == "voice-umb"
    assert cai.name_of(host, "voice-umb", 'name = "From the repository"\n') == "From the repository"
    put(host.path("/opt/voice-apps/src/share/products"), {"voice-umb.toml": 'name = "The preset"\n'})
    assert cai.name_of(host, "voice-umb", 'name = "From the repository"\n') == "The preset"
    put(host.path("/etc/voice-apps.d"), {"voice-umb.toml": 'name = "This server\'s"\n'})
    assert cai.name_of(host, "voice-umb") == "This server's"
    put(host.path("/etc/voice-apps.d"), {"voice-umb.toml": 'name = "a\\nb"\n'})
    assert cai.name_of(host, "voice-umb") == "voice-umb"
    assert cai.name_of(host, "voice-apps", 'name = "Another"\n') == "Voice Apps"


# ----- installations -------------------------------------------------------------------------------------


def test_a_first_installation_from_the_pages(hub):
    """The state is written before the answer, and the connection ends before the installer runs: voice-apps, which asks,
    may be what is installed."""
    commit, seen = hub.commits["voice-umb"]["trunk"], []

    class Watched:
        def __init__(self, server):
            self.server = server

        def __getattr__(self, name):
            return getattr(self.server, name)

        def sendall(self, data):
            seen.append(("answer", hub.state()["state"], hub.installers))
            self.server.sendall(data)

        def close(self):
            seen.append(("closed", hub.installers))
            self.server.close()

    hub.meanwhile = lambda: seen.append(("installer", hub.state()["state"], hub.state()["to_version"]))
    answer, code = ask(hub, {"link": "https://github.com/darkponay/voice-umb", "commit": commit, "who": "admin"}, Watched)
    assert seen == [("answer", "running", 0), ("closed", 0), ("installer", "running", "0.2.1")]
    state = hub.state()
    assert answer == {"ok": True, "id": state["id"]} and code == 0
    assert state | {"id": "", "started_at": "", "ended_at": "", "pid": 0, "pid_started": ""} == {
        "id": "", "app": "voice-umb", "name": "voice-umb", "from_version": "", "to_version": "0.2.1",
        "link": "https://github.com/darkponay/voice-umb", "kind": "branch", "ref": "trunk", "commit": commit,
        "started_at": "", "ended_at": "", "started_by": "admin", "state": "complete", "reason": "", "changed": True,
        "put_back": None, "backup": "", "notes": [], "pid": 0, "pid_started": ""}
    assert state["pid"] == os.getpid() and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00", state["ended_at"])
    assert hub.version("voice-umb") == "0.2.1" and hub.units["voice-umb"].enabled
    assert not (hub.path("/opt/voice-umb/src") / ".git").exists() and not hub.path("/var/backups/voice-apps").exists()
    assert "==> Checking the system\n" in hub.log() and hub.log().endswith("is installed and running.\n")
    assert hub.ran("logger -t voice-apps-install -- admin installs voice-umb 0.2.1 (installed: none)") and hub.ran(commit)


def test_an_upgrade_keeps_a_copy_of_the_installed_version(host):
    host.install("voice-pdm", "0.2.0", schema=1)
    host.sql("voice-pdm", "INSERT INTO settings VALUES ('mine')")
    state = install(host, tree("voice-pdm", "0.3.0", schema=2))
    assert (state["state"], state["from_version"], state["to_version"]) == ("complete", "0.2.0", "0.3.0")
    assert (state["changed"], state["put_back"], state["backup"], state["notes"]) == (True, None, BACKUP, [])
    assert (state["kind"], state["ref"], state["commit"]) == ("folder", "", "")
    kept, about = host.path(BACKUP), json.loads((host.path(BACKUP) / "backup.json").read_text())
    assert about["version"] == "0.2.0" and about["user_version"] == 1 and all(about["files"].values())
    assert '"0.2.0"' in (kept / "files/opt/voice-pdm/src/pyproject.toml").read_text()
    for name in ("opt/voice-pdm/venv/bin/pip", "etc/systemd/system/voice-pdm.service", "etc/voice-apps.d/voice-pdm.toml",
                 "etc/apache2/svc.d/voice-pdm.conf", "etc/apache2/svc-ssl.d/voice-pdm-ssl.conf"):
        assert (kept / "files" / name).is_file(), name
    with closing(sqlite3.connect(kept / "database")) as db:
        assert db.execute("SELECT value FROM settings").fetchall() == [("mine",)]
    assert host.sql("voice-pdm", "PRAGMA user_version") == [(2,)]  # the new version's, untouched
    assert not host.ran("systemctl stop")
    # The next one replaces it: one copy for each application.
    install(host, tree("voice-pdm", "0.4.0", schema=2))
    assert json.loads((kept / "backup.json").read_text())["version"] == "0.3.0"
    assert [path.name for path in kept.parent.iterdir()] == ["voice-pdm"]


def test_the_same_version_can_be_installed_again_and_an_older_one_cannot(host):
    host.install("voice-pdm", "0.10.0")
    assert install(host, tree("voice-pdm", "0.10.0"))["state"] == "complete" and host.installers == 1
    state = install(host, tree("voice-pdm", "0.9.0"))  # as numbers
    assert (state["state"], state["changed"], state["backup"]) == ("failed", False, "") and host.installers == 1
    assert state["reason"] == ("PDM 0.10.0 is installed: an older version, 0.9.0, is not installed over it")
    assert host.log().endswith("is not installed over it. Nothing was changed.\n")


def test_another_commit_than_the_one_shown_is_refused(hub):
    answer, code = ask(hub, {"link": f"{PDM}/releases/tag/v0.10.0", "commit": "f" * 40, "who": "admin"})
    assert answer["ok"] and code == 1 and not hub.installers
    state = hub.state()
    assert (state["state"], state["changed"], state["to_version"]) == ("failed", False, "0.10.0")
    assert state["reason"] == "This version changed on GitHub since it was shown"
    assert hub.log().endswith("==> Failed: This version changed on GitHub since it was shown. Nothing was changed.\n")


def test_a_release_is_installed_from_its_link(hub):
    hub.install("voice-pdm", "0.9.0")
    commit = hub.commits["voice-pdm"]["v0.10.0"]
    answer, code = ask(hub, {"link": PDM, "commit": commit, "who": "admin"})
    state = hub.state()
    assert answer["ok"] and code == 0 and hub.version("voice-pdm") == "0.10.0"
    assert (state["kind"], state["ref"], state["commit"], state["name"]) == ("release", "v0.10.0", commit, "PDM")


def test_a_clone_made_by_hand_becomes_a_copy(host):
    host.install("voice-pdm", "0.2.0")
    put(host.path("/opt/voice-pdm/src/.git"), {"config": "mine\n"})
    host.goes = "refuses"
    state = install(host, tree("voice-pdm", "0.3.0"))
    assert state["reason"] == "stopped: nothing was changed" and not state["changed"]
    assert host.path("/opt/voice-pdm/src/.git/config").is_file()  # still a clone
    host.goes = "well"
    assert install(host, tree("voice-pdm", "0.3.0"))["state"] == "complete"
    assert not host.path("/opt/voice-pdm/src/.git").exists()
    assert host.path(f"{BACKUP}/git/config").read_text() == "mine\n"


def test_an_installer_that_refuses_changes_nothing(host):
    host.install("voice-pdm", "0.2.0")
    host.goes, starts = "refuses", host.units["voice-pdm"].starts
    state = install(host, tree("voice-pdm", "0.3.0"))
    assert (state["state"], state["changed"], state["put_back"]) == ("failed", False, None)
    assert state["reason"] == "stopped: nothing was changed"  # its last line that says so, without the end's point
    assert host.version("voice-pdm") == "0.2.0" and host.units["voice-pdm"].starts == starts
    assert not host.ran("systemctl stop") and not host.ran("apache2ctl")


def test_an_installer_that_stops_half_way_is_undone(host):
    """The old version still runs and answers, but on files that are no longer its own."""
    host.install("voice-pdm", "0.2.0")
    host.goes = "pip"
    state = install(host, tree("voice-pdm", "0.3.0"))
    assert (state["state"], state["changed"], state["put_back"]) == ("failed", True, True)
    assert state["reason"] == "no matching distribution"
    assert '"0.2.0"' in host.path("/opt/voice-pdm/src/pyproject.toml").read_text() and host.units["voice-pdm"].active
    assert host.log().endswith("PDM 0.2.0 was put back and is running.\n")


def test_a_first_installation_that_stops_half_way_leaves_nothing(host):
    host.goes = "pip"
    state = install(host, tree("voice-umb", "0.2.0"))
    assert (state["state"], state["changed"], state["put_back"], state["backup"]) == ("failed", True, None, "")
    assert not host.path("/opt/voice-umb/src").exists() and host.time < 1010  # no wait for a service that never started


@pytest.mark.parametrize("goes, reason", [("ends badly", "the last step failed"), ("late", "had not ended after 2 hours")])
def test_a_version_that_runs_is_not_undone(host, goes, reason):
    host.install("voice-pdm", "0.2.0")
    host.goes = goes
    state = install(host, tree("voice-pdm", "0.3.0", life="waits"))  # 503: it runs, and waits for CUCM
    assert (state["state"], state["changed"], state["put_back"]) == ("failed", True, None) and reason in state["reason"]
    assert state["notes"] == ["PDM 0.3.0 runs: it is not undone. Install it again."]
    assert host.version("voice-pdm") == "0.3.0" and host.units["voice-pdm"].active


@pytest.mark.parametrize("life", ["crashes", "dies", "restarts", "silent"])
def test_a_version_that_does_not_stay_in_service_is_undone(host, life):
    host.install("voice-pdm", "0.2.0", schema=1)
    host.sql("voice-pdm", "INSERT INTO settings VALUES ('mine')")
    state = install(host, tree("voice-pdm", "0.3.0", schema=1, life=life, snippet="new"))
    assert (state["state"], state["changed"], state["put_back"]) == ("failed", True, True)
    assert (state["from_version"], state["to_version"], state["backup"]) == ("0.2.0", "0.3.0", BACKUP)
    why = "voice-pdm did not start" if life == "crashes" else "PDM 0.3.0 does not stay in service"
    assert state["reason"] == why
    assert host.version("voice-pdm") == "0.2.0" and host.life("voice-pdm") == "runs" and host.units["voice-pdm"].active
    assert host.path("/etc/systemd/system/voice-pdm.service").read_text() == "unit 0.2.0\n"
    assert host.path("/etc/apache2/svc.d/voice-pdm.conf").read_text() == "ok 0.2.0\n"
    failed = host.path(f"{BACKUP}/failed")
    assert '"0.3.0"' in (failed / "src/pyproject.toml").read_text() and (failed / "venv").is_dir()
    # Its format did not change: what was written meanwhile is not lost.
    assert host.sql("voice-pdm", "SELECT value FROM settings") == [("mine",)] and not list(failed.glob("database*"))
    way_back = host.commands[host.commands.index("systemctl stop voice-pdm"):]
    order = [next(i for i, command in enumerate(way_back) if command.startswith(words)) for words in (
        "systemctl stop voice-pdm", "systemctl daemon-reload", "systemctl reset-failed voice-pdm",
        "systemctl start voice-pdm", "/usr/local/sbin/voice-apps-update", "systemctl reload-or-restart apache2")]
    assert order == sorted(order)


def test_the_database_comes_back_when_its_format_changed(host):
    host.install("voice-pdm", "0.2.0", schema=1)
    host.sql("voice-pdm", "INSERT INTO settings VALUES ('mine')")
    host.meanwhile = lambda: (host.sql("voice-pdm", "INSERT INTO settings VALUES ('later')"),
                              put(host.path("/var/lib/voice-pdm"), {"voice-pdm.db-shm": "old"}))
    state = install(host, tree("voice-pdm", "0.3.0", schema=2, life="dies"))
    assert state["put_back"] is True  # version 0.2.0 refuses a database of format 2
    assert not host.path("/var/lib/voice-pdm/voice-pdm.db-shm").exists()
    assert host.sql("voice-pdm", "SELECT value FROM settings") == [("mine",)]
    assert host.sql("voice-pdm", "PRAGMA user_version") == [(1,)]
    held, shm = sorted(host.path(f"{BACKUP}/failed").glob("database-*"))
    with closing(sqlite3.connect(held)) as db:
        assert db.execute("SELECT count(*) FROM settings").fetchall() == [(2,)]
    assert shm.name == held.name + "-shm" and shm.read_text() == "old"
    assert all(command.startswith("runuser -u voice-pdm") for command in host.commands if "runuser" in command)


def test_the_databases_copy_holds_what_is_still_in_its_wal(host):
    host.install("voice-pdm", "0.2.0")
    with closing(sqlite3.connect(host.path("/var/lib/voice-pdm/voice-pdm.db"))) as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.execute("INSERT INTO settings VALUES ('fresh')")
        db.commit()
        data = cai.Database(host, "voice-pdm").read()
        assert host.path("/var/lib/voice-pdm/voice-pdm.db-wal").stat().st_size
    (host.root / "copy").write_bytes(data)
    with closing(sqlite3.connect(host.root / "copy")) as db:
        assert db.execute("SELECT value FROM settings").fetchall() == [("fresh",)]


def test_the_version_put_back_may_not_run_either(host):
    host.install("voice-pdm", "0.2.0", schema=1)
    host.meanwhile = lambda: put(host.path(f"{BACKUP}/files/opt/voice-pdm/src"), {"life": "crashes"})
    state = install(host, tree("voice-pdm", "0.3.0", life="crashes"))
    assert (state["state"], state["put_back"], state["backup"]) == ("failed", False, BACKUP)
    assert f"PDM does not run. Its copy is in {BACKUP}." in host.log()
    assert host.commands.count("systemctl stop voice-pdm") == 1  # tried once


def test_a_broken_version_does_not_replace_the_last_good_copy(host):
    host.install("voice-pdm", "0.2.0")
    install(host, tree("voice-pdm", "0.3.0"))
    host.units["voice-pdm"].active = False  # 0.3.0 broke since
    state = install(host, tree("voice-pdm", "0.4.0", life="silent"))
    assert json.loads(host.path(f"{BACKUP}/backup.json").read_text())["version"] == "0.2.0"
    assert (state["put_back"], state["from_version"]) == (True, "0.2.0")  # the version that is back
    assert host.version("voice-pdm") == "0.2.0"


def test_without_any_copy_nothing_can_be_put_back(host):
    host.install("voice-pdm", "0.2.0")
    host.units["voice-pdm"].active = False
    state = install(host, tree("voice-pdm", "0.3.0", life="silent"))
    assert (state["state"], state["put_back"], state["backup"]) == ("failed", False, "")
    assert "There was no copy of it." in host.log() and host.version("voice-pdm") == "0.3.0"


def test_a_first_installation_that_does_not_run_is_removed(host):
    state = install(host, tree("voice-umb", "0.2.0", life="dies", schema=1))
    assert (state["state"], state["put_back"], state["from_version"], state["backup"]) == ("failed", None, "", "")
    assert state["notes"] == ["voice-umb was removed again. Its settings and its data are kept."]
    assert not host.units["voice-umb"].enabled and not host.units["voice-umb"].active
    for name in ("/opt/voice-umb/src", "/opt/voice-umb/venv", "/etc/voice-apps.d/voice-umb.toml",
                 "/etc/apache2/svc.d/voice-umb.conf", "/etc/apache2/svc-ssl.d/voice-umb-ssl.conf"):
        assert not host.path(name).exists(), name
    assert host.path("/var/lib/voice-umb/voice-umb.db").is_file()
    assert host.ran("/usr/local/sbin/voice-apps-update") and host.ran("systemctl reload-or-restart apache2")


def test_what_apache_refuses_does_not_stay(host):
    """Apache would not start again at the next reboot, and every application with it."""
    host.install("voice-pdm", "0.2.0")
    state = install(host, tree("voice-pdm", "0.3.0", snippet="BROKEN"))
    assert (state["state"], state["put_back"]) == ("failed", None) and "Apache refuses" in state["reason"]
    assert host.path("/etc/apache2/svc.d/voice-pdm.conf").read_text() == "ok 0.2.0\n"
    assert host.version("voice-pdm") == "0.3.0" and "Syntax error" in host.log()
    state = install(host, tree("voice-umb", "0.2.0", snippet="BROKEN"))
    assert state["state"] == "failed" and not host.path("/etc/apache2/svc.d/voice-umb.conf").exists()
    put(host.path("/etc/apache2/svc.d"), {"other.conf": "BROKEN\n"})
    state = install(host, tree("voice-umb", "0.2.0"))
    assert state["state"] == "failed" and "another application's files" in host.log()


def test_voice_apps_itself_is_upgraded_and_put_back(host):
    assert install(host, tree("voice-apps", "1.3.0"))["state"] == "complete"
    kept = "/var/backups/voice-apps/voice-apps"
    files = json.loads(host.path(f"{kept}/backup.json").read_text())["files"]
    assert files["/etc/voice-apps/voice-apps.toml"] and files["/etc/apache2/sites-available/svc.conf"]
    assert files["/etc/apache2/sites-available/svc-ssl.conf"] is False  # there was none
    host.meanwhile = lambda: put(host.root, {"etc/voice-apps/voice-apps.toml": 'host = "other.example.net"\n',
                                             "etc/apache2/sites-available/svc-ssl.conf": "new\n"})
    state = install(host, tree("voice-apps", "1.4.0", life="crashes", schema=3))
    assert (state["name"], state["put_back"], state["reason"]) == ("Voice Apps", True, "voice-apps did not start")
    assert host.version("voice-apps") == "1.3.0" and host.units["voice-apps"].active
    assert 'host = "svc.example.net"' in host.path("/etc/voice-apps/voice-apps.toml").read_text()
    assert not host.path("/etc/apache2/sites-available/svc-ssl.conf").exists()


def test_voice_apps_is_never_removed(host):
    """Its version cannot be read (an installation that was cut): not a first installation all the same."""
    shutil.rmtree(host.path("/opt/voice-apps/venv"))
    host.units["voice-apps"].active = False
    state = install(host, tree("voice-apps", "1.3.0", life="crashes"))
    assert (state["put_back"], state["from_version"]) == (False, "") and host.path("/opt/voice-apps/src").is_dir()


def test_asterisk_is_restarted_only_when_it_changed(host):
    """Its restart cuts the calls in progress."""
    host.install("voice-stm", "0.2.0")
    put(host.root, {"opt/voice-stm/asterisk/VERSION": "22", "etc/systemd/system/voice-stm-asterisk.service": "unit\n"})
    state = install(host, tree("voice-stm", "0.3.0", life="crashes"))
    assert state["put_back"] is True and host.ran("systemctl stop voice-stm")
    assert not host.ran("systemctl stop voice-stm voice-stm-asterisk")
    failed = host.path("/var/backups/voice-apps/voice-stm/failed")
    assert (failed / "src").is_dir() and not (failed / "asterisk").exists()  # not even replaced by its copy

    def compile():
        host.path("/opt/voice-stm/asterisk").rename(host.path("/opt/voice-stm/asterisk.old"))
        put(host.path("/opt/voice-stm/asterisk"), {"VERSION": "23"})
        shutil.rmtree(host.path("/opt/voice-stm/asterisk.old"))

    host.meanwhile = compile
    state = install(host, tree("voice-stm", "0.3.0", life="crashes"))
    assert state["put_back"] is True and host.ran("systemctl stop voice-stm voice-stm-asterisk")
    assert host.path("/opt/voice-stm/asterisk/VERSION").read_text() == "22"
    assert (failed / "asterisk/VERSION").read_text() == "23"


def test_an_environment_cut_while_it_was_made_is_removed(host):
    put(host.path("/opt/voice-umb/venv"), {"bin/python": "", "left": ""})
    host.goes = "refuses"
    install(host, tree("voice-umb", "0.2.0"))
    assert not host.path("/opt/voice-umb/venv").exists()


def test_a_full_disk_stops_it_before_any_change(host):
    host.install("voice-pdm", "0.2.0")
    host.free = 300 * 1024 * 1024
    state = install(host, tree("voice-pdm", "0.3.0"))
    assert state["reason"].startswith("The disk of /opt is too full") and not state["changed"] and not host.installers


def test_a_copy_that_fails_stops_it_before_any_change(host, monkeypatch):
    host.install("voice-pdm", "0.2.0")
    monkeypatch.setattr(cai, "READ_DATABASE", "raise SystemExit('unable to open database file')")
    state = install(host, tree("voice-pdm", "0.3.0"))
    assert "unable to open database file" in state["reason"] and not state["changed"] and not host.installers


def test_a_copy_that_was_cut_is_found_again(host):
    """The server stopped between the two renames that put a new copy in place of the earlier one."""
    host.install("voice-pdm", "0.2.0")
    install(host, tree("voice-pdm", "0.3.0"))
    host.path(BACKUP).rename(host.path(f"{BACKUP}.old"))
    host.units["voice-pdm"].active = False
    state = install(host, tree("voice-pdm", "0.4.0", life="silent"))
    assert (state["put_back"], state["from_version"], host.version("voice-pdm")) == (True, "0.2.0", "0.2.0")


def test_a_disk_that_fills_up_does_not_stop_the_way_back(host, monkeypatch, capsys):
    host.install("voice-pdm", "0.2.0")
    write = cai.write

    def full(path, *args):
        if path.name == "state.json" and host.installers:
            raise OSError("No space left on device")
        write(path, *args)

    monkeypatch.setattr(cai, "write", full)
    folder = put(host.root / "new", tree("voice-pdm", "0.3.0", life="crashes"))
    done = cai.Installation(host, folder, "voice-pdm", "", "admin").run()
    assert not done and host.version("voice-pdm") == "0.2.0" and host.units["voice-pdm"].active
    assert "No space left" in capsys.readouterr().err and host.log().endswith("was put back and is running.\n")


@pytest.mark.parametrize("failing", ["mkdir", "move", "copy"])
def test_a_full_disk_costs_what_failed_and_not_the_version_put_back(host, monkeypatch, failing):
    host.install("voice-pdm", "0.2.0", schema=1)
    host.sql("voice-pdm", "INSERT INTO settings VALUES ('mine')")
    real = {"mkdir": Path.mkdir, "move": shutil.move, "copy": cai.copy}
    copies = []

    def full(*args, **kwargs):
        if failing == "mkdir" and args[0].name != "failed" or failing == "move" and Path(args[0]).name != "venv":
            return real[failing](*args, **kwargs)
        if failing == "copy":  # the first one of the way back only: there is room once what failed is deleted
            copies.append(args[0])
            if not host.installers or len([c for c in copies if BACKUP.lstrip("/") in c.as_posix()]) != 1:
                return real["copy"](*args, **kwargs)
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(*{"mkdir": (Path, "mkdir"), "move": (shutil, "move"), "copy": (cai, "copy")}[failing], full)
    state = install(host, tree("voice-pdm", "0.3.0", schema=2, life="dies"))
    assert (state["state"], state["put_back"], state["from_version"]) == ("failed", True, "0.2.0")
    assert host.version("voice-pdm") == "0.2.0" and host.units["voice-pdm"].active
    assert host.sql("voice-pdm", "SELECT value FROM settings") == [("mine",)]


def test_a_way_back_that_fails_starts_the_service_all_the_same(host, monkeypatch):
    host.install("voice-pdm", "0.2.0")

    def full(self, name):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(cai.Backup, "put_back", full)
    state = install(host, tree("voice-pdm", "0.3.0", life="dies"))
    assert state["put_back"] is False and "cannot be put back" in host.log()
    assert host.commands.index("systemctl stop voice-pdm") < host.commands.index("systemctl start voice-pdm")


def test_a_copy_that_fails_leaves_no_half_of_it(host, monkeypatch):
    host.install("voice-pdm", "0.2.0")

    def full(source, dest):
        put(dest.parent, {"half": ""})
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(cai, "copy", full)
    state = install(host, tree("voice-pdm", "0.3.0"))
    assert "cannot be copied" in state["reason"] and not state["changed"]
    assert [path.name for path in host.path(BACKUP).parent.iterdir()] == ["voice-pdm"]


@pytest.mark.parametrize("between", ["", "refuses"])
def test_the_copy_made_before_an_interruption_is_the_one_put_back(host, between):
    """The installation is killed once the files are replaced: the old version answers on, from memory. What is on the disk
    is no version at all, and must not become the copy."""
    host.install("voice-pdm", "0.2.0")
    host.goes, host.meanwhile = "pip", lambda: (_ for _ in ()).throw(KeyboardInterrupt)
    with pytest.raises(KeyboardInterrupt):
        install(host, tree("voice-pdm", "0.3.0"))
    assert host.units["voice-pdm"].active and host.life("voice-pdm") == "runs"
    host.meanwhile = lambda: None
    if between:  # one that changes nothing does not make it whole
        host.goes = between
        assert not install(host, tree("voice-pdm", "0.3.0"))["changed"]
        host.goes = "pip"
    state = install(host, tree("voice-pdm", "0.3.0"))
    assert (state["put_back"], state["from_version"], host.version("voice-pdm")) == (True, "0.2.0", "0.2.0")
    host.goes = "well"  # whole again: the next copy is a new one
    host.install("voice-pdm", "0.2.5")
    assert install(host, tree("voice-pdm", "0.3.0"))["state"] == "complete"
    assert json.loads(host.path(f"{BACKUP}/backup.json").read_text())["version"] == "0.2.5"


def values(host, path):
    with closing(sqlite3.connect(path)) as db:
        return [value for value, in db.execute("SELECT value FROM settings")]


def killed(host, files, monkeypatch, step):
    """An installation cut (the server's power, or its process) at this step."""
    def cut(*args):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch, pytest.raises(KeyboardInterrupt):
        patch.setattr(cai.Installation, step, cut)
        install(host, files)


@pytest.mark.parametrize("step, runs, back", [("_run_installer", "0.2.0", "0.2.0"), ("_check_apache", "0.3.0", "0.3.0")])
def test_what_was_written_since_an_interruption_is_not_lost(host, monkeypatch, step, runs, back):
    """Cut before the installer or once the new version runs, and nobody installs it again: all works. Months later, an
    upgrade fails."""
    host.install("voice-pdm", "0.2.0", schema=1)
    killed(host, tree("voice-pdm", "0.3.0", schema=2), monkeypatch, step)
    assert host.version("voice-pdm") == runs and host.path(f"{BACKUP}/installing").exists()
    host.sql("voice-pdm", "INSERT INTO settings VALUES ('months')")
    state = install(host, tree("voice-pdm", "0.4.0", schema=3, life="dies"))
    assert (state["put_back"], state["from_version"], host.version("voice-pdm")) == (True, back, back)
    assert host.sql("voice-pdm", "SELECT value FROM settings") == [("months",)]


def test_a_second_try_does_not_delete_the_newer_database(host):
    """0.3.0 ran for months, then does not start any more: the copy is the one of 0.2.0, whose format is older."""
    host.install("voice-pdm", "0.2.0", schema=1)
    assert install(host, tree("voice-pdm", "0.3.0", schema=2))["state"] == "complete"
    host.sql("voice-pdm", "INSERT INTO settings VALUES ('months')")
    put(host.path("/opt/voice-pdm/src"), {"life": "crashes"})
    host.start("voice-pdm")
    for _ in range(3):
        assert install(host, tree("voice-pdm", "0.3.1", schema=2, life="crashes"))["from_version"] == "0.2.0"
    held = [values(host, path) for path in host.path(f"{BACKUP}/failed").glob("database-*")]
    assert held.count(["months"]) == 1


def test_asterisk_too_is_put_back_after_an_interruption(host, monkeypatch):
    host.install("voice-stm", "0.2.0")
    put(host.root, {"opt/voice-stm/asterisk/VERSION": "22", "etc/systemd/system/voice-stm-asterisk.service": "unit\n"})
    host.meanwhile = lambda: put(host.path("/opt/voice-stm/asterisk"), {"VERSION": "23"})
    killed(host, tree("voice-stm", "0.3.0"), monkeypatch, "_check_apache")
    state = install(host, tree("voice-stm", "0.3.0", life="crashes"))  # which does not compile it again
    assert state["put_back"] is True and host.path("/opt/voice-stm/asterisk/VERSION").read_text() == "22"


def test_an_automatic_restart_on_half_replaced_files_is_not_the_new_version(host):
    host.install("voice-pdm", "0.2.0")
    host.goes, host.meanwhile = "pip", lambda: host.start("voice-pdm")
    state = install(host, tree("voice-pdm", "0.3.0"))
    assert (state["put_back"], state["notes"]) == (True, [])
    assert '"0.2.0"' in host.path("/opt/voice-pdm/src/pyproject.toml").read_text()


def test_a_full_disk_while_apache_refuses_does_not_stop_the_way_back(host, monkeypatch):
    host.install("voice-pdm", "0.2.0")
    write = cai.write

    def full(path, *args):
        if path.suffix == ".conf" and host.path("/var/lib/voice-apps-install/work").exists():
            raise OSError(28, "No space left on device")
        write(path, *args)

    monkeypatch.setattr(cai, "write", full)
    state = install(host, tree("voice-pdm", "0.3.0", life="dies", snippet="BROKEN"))
    assert state["put_back"] is True and host.version("voice-pdm") == "0.2.0"
    assert host.path("/etc/apache2/svc.d/voice-pdm.conf").read_text() == "ok 0.2.0\n"


def test_a_copy_is_used_even_when_nothing_is_left_installed(host, monkeypatch):
    """The disk was still full when the version before was put back: it is no first installation the next time."""
    host.install("voice-pdm", "0.2.0")

    def full(self, name):
        cai.remove(self.host.path(name))
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as patch:
        patch.setattr(cai.Backup, "put_back", full)
        assert install(host, tree("voice-pdm", "0.3.0", life="dies"))["put_back"] is False
    assert not host.version("voice-pdm") and not host.path("/opt/voice-pdm/src").exists()
    state = install(host, tree("voice-pdm", "0.3.0", life="dies"))
    assert (state["put_back"], state["from_version"], host.version("voice-pdm")) == (True, "0.2.0", "0.2.0")


def test_a_version_that_stops_again_and_again_does_not_replace_the_last_good_copy(host):
    host.install("voice-pdm", "0.2.0")
    assert install(host, tree("voice-pdm", "0.3.0"))["state"] == "complete"
    put(host.path("/opt/voice-pdm/src"), {"life": "restarts"})  # it answers in between
    host.start("voice-pdm")
    state = install(host, tree("voice-pdm", "0.3.1", life="dies"))
    assert (state["put_back"], state["from_version"], host.version("voice-pdm")) == (True, "0.2.0", "0.2.0")


@pytest.mark.parametrize("restarts, ago, kept", [(5, 45, "0.2.0"), (5, 7200, "0.3.0"), (1, 45, "0.3.0"), (0, 45, "0.3.0")])
def test_a_version_that_stops_later_than_it_is_watched(host, restarts, ago, kept):
    """It was found steady, then stops every minute: not the good copy. One restart, or old ones, are no such thing."""
    host.install("voice-pdm", "0.2.0")
    assert install(host, tree("voice-pdm", "0.3.0"))["state"] == "complete"
    unit = host.units["voice-pdm"]
    host.time += 10_000
    unit.restarts, unit.since = restarts, host.time - ago
    state = install(host, tree("voice-pdm", "0.3.1", life="dies"))
    assert (state["put_back"], state["from_version"], host.version("voice-pdm")) == (True, kept, kept)
    assert ("stops again and again: it is not copied, the copy of version 0.2.0 is kept" in host.log()) == (kept == "0.2.0")


def test_without_an_earlier_copy_it_is_copied_all_the_same(host):
    host.install("voice-pdm", "0.2.0")
    host.units["voice-pdm"].restarts = 5
    assert install(host, tree("voice-pdm", "0.3.0", life="dies"))["put_back"] is True


def test_a_service_that_restarts_by_itself_is_no_change_of_ours(host):
    """systemd starts a service that stops again and again, each time with another number, while the installer refuses."""
    host.install("voice-pdm", "0.2.0", schema=1)
    install(host, tree("voice-pdm", "0.3.0", schema=2))
    host.sql("voice-pdm", "INSERT INTO settings VALUES ('since')")
    host.goes, host.meanwhile = "refuses", lambda: host.start("voice-pdm")
    state = install(host, tree("voice-pdm", "0.3.0", schema=2))
    assert (state["state"], state["changed"], state["put_back"]) == ("failed", False, None)
    assert host.version("voice-pdm") == "0.3.0" and host.sql("voice-pdm", "SELECT value FROM settings") == [("since",)]


class PowerCut(BaseException):
    """No `except Exception` sees it: the rest of the installation is not run."""


def cut(*args, **kwargs):
    raise PowerCut


def test_the_newer_database_survives_a_cut_of_the_next_copy(host, monkeypatch):
    """0.3.0 ran for months, then an upgrade failed: its database is only in failed/ now. The next copy is cut."""
    host.install("voice-pdm", "0.2.0", schema=1)
    assert install(host, tree("voice-pdm", "0.3.0", schema=2))["state"] == "complete"
    host.sql("voice-pdm", "INSERT INTO settings VALUES ('months')")
    put(host.path("/opt/voice-pdm/src"), {"life": "crashes"})
    host.start("voice-pdm")
    assert install(host, tree("voice-pdm", "0.3.1", schema=2, life="crashes"))["from_version"] == "0.2.0"

    def held():
        return [values(host, path) for path in host.path(BACKUP).parent.rglob("database-*")]

    assert held() == [["months"]]
    rename = Path.rename
    for step in ("sync", "voice-pdm", "voice-pdm.new", "failed"):  # before each move of the swap
        with monkeypatch.context() as patch, pytest.raises(PowerCut):
            if step == "sync":
                patch.setattr(cai.os, "sync", cut, raising=False)
            else:
                patch.setattr(Path, "rename", lambda path, to, step=step: cut() if path.name == step else
                              rename(path, to))
            install(host, tree("voice-pdm", "0.3.2", schema=2))
        assert held() == [["months"]]
    assert install(host, tree("voice-pdm", "0.3.2", schema=2))["state"] == "complete"
    assert held() == [["months"]] and (host.path(BACKUP) / "failed").is_dir()


def test_the_asterisk_of_the_copy_comes_back_with_it(host):
    """0.3.0 brought another Asterisk, and is not copied: it no longer stays in service. The next one fails."""
    host.install("voice-stm", "0.2.0")
    put(host.root, {"opt/voice-stm/asterisk/VERSION": "22", "etc/systemd/system/voice-stm-asterisk.service": "unit\n"})
    host.meanwhile = lambda: put(host.path("/opt/voice-stm/asterisk"), {"VERSION": "23"})
    assert install(host, tree("voice-stm", "0.3.0"))["state"] == "complete"
    host.meanwhile = lambda: None  # not compiled again: it is this version already
    put(host.path("/opt/voice-stm/src"), {"life": "crashes"})
    host.start("voice-stm")
    state = install(host, tree("voice-stm", "0.3.1", life="crashes"))
    assert (state["put_back"], state["from_version"], host.version("voice-stm")) == (True, "0.2.0", "0.2.0")
    assert host.path("/opt/voice-stm/asterisk/VERSION").read_text() == "22"


def whole_environment(host, app):
    """Whole, or without its pip: then the next installation removes it, and its installer makes it again."""
    venv = host.path(f"/opt/{app}/venv")
    return not (venv / "bin/pip").exists() or bool(list(venv.glob("lib/*/site-packages/*.dist-info/METADATA")))


def test_a_cut_way_back_leaves_no_half_environment(host, monkeypatch):
    host.install("voice-pdm", "0.2.0")
    copy2, copytree = shutil.copy2, shutil.copytree

    def one(source, dest, **kwargs):
        return cut() if Path(source).name == "METADATA" and "files" in Path(source).parts else copy2(source, dest, **kwargs)

    host.meanwhile = lambda: monkeypatch.setattr(
        shutil, "copytree", lambda source, dest, symlinks=False, *_, **__: copytree(source, dest, symlinks, None, one))
    with pytest.raises(PowerCut):
        install(host, tree("voice-pdm", "0.3.0", life="crashes"))
    assert whole_environment(host, "voice-pdm")
    monkeypatch.undo()
    host.meanwhile = lambda: None
    assert install(host, tree("voice-pdm", "0.3.1"))["state"] == "complete"
    assert not list(host.path("/opt/voice-pdm").glob(".*"))  # what the cut left


def test_a_cut_removal_leaves_no_half_environment(host, monkeypatch):
    rmtree, ran = shutil.rmtree, []

    def half(path, *args, **kwargs):
        if "venv" in Path(path).name and ran:  # in another order than Windows': ext4's is a hash of the names
            rmtree(Path(path) / "lib")
            cut()
        rmtree(path, *args, **kwargs)

    host.meanwhile = lambda: ran.append(1)
    with monkeypatch.context() as patch, pytest.raises(PowerCut):
        patch.setattr(shutil, "rmtree", half)
        install(host, tree("voice-pdm", "0.3.0", life="crashes"))
    assert whole_environment(host, "voice-pdm")
    assert install(host, tree("voice-pdm", "0.3.1"))["state"] == "complete"
    assert not list(host.path("/opt/voice-pdm").glob(".*"))


@pytest.mark.parametrize("name", ["/etc/apache2/sites-available/svc.conf", "/etc/voice-apps/voice-apps.toml"])
def test_what_the_administrator_wrote_is_kept_somewhere(host, monkeypatch, name):
    """A certificate in Apache's site, or a setting, after an interruption. The next upgrade fails: the copy's comes back."""
    before, failed = host.path(name).read_text(), f"/var/backups/voice-apps/voice-apps/failed/{name.rpartition('/')[2]}"
    killed(host, tree("voice-apps", "1.3.0"), monkeypatch, "_check_apache")
    put(host.root, {name[1:]: f"{before}# mine\n"})
    assert install(host, tree("voice-apps", "1.3.1", life="crashes"))["put_back"] is True
    assert host.path(name).read_text() == before and host.path(failed).read_text() == f"{before}# mine\n"
    assert f"The one it replaces is in {failed}, for 30 days" in host.log()


@pytest.mark.parametrize("first", ["the command", "the echo"])
def test_a_character_the_terminal_does_not_have_does_not_stop_it(host, monkeypatch, first):
    """pip draws frames, which a Latin-1 terminal does not have."""
    host.install("voice-pdm", "0.2.0")
    host.goes, host.says = "pip", "\u2570\u2500> See above\n".encode()
    folder = put(host.root / "new", tree("voice-pdm", "0.3.0"))
    with io.TextIOWrapper(io.BytesIO(), encoding="latin-1", write_through=True) as terminal, monkeypatch.context() as patch:
        patch.setattr(sys, "stdout", terminal)
        patch.setattr(os, "geteuid", lambda: 0, raising=False)
        patch.setattr(os, "umask", lambda mask: 0)
        if first == "the command":
            assert cai.main(["--folder", str(folder), "--yes"], host) == 1
            assert b"??> See above" in terminal.buffer.getvalue()
        else:
            assert cai.command(host, folder, True) == 1
    assert host.state()["put_back"] is True and "no matching distribution" in host.state()["reason"]


def test_an_error_of_ours_while_the_installer_runs_is_undone_too(host, monkeypatch):
    """It stops the installer, wherever it was."""
    def broken():
        raise MemoryError

    host.install("voice-pdm", "0.2.0")
    host.goes, host.meanwhile = "pip", broken
    state = install(host, tree("voice-pdm", "0.3.0"))
    assert (state["put_back"], state["reason"]) == (True, "MemoryError")
    assert '"0.2.0"' in host.path("/opt/voice-pdm/src/pyproject.toml").read_text()
    # And before it: the clone is one again.
    put(host.path("/opt/voice-pdm/src/.git"), {"config": "mine"})
    monkeypatch.setattr(Path, "touch", lambda *args, **kwargs: broken())
    state = install(host, tree("voice-pdm", "0.3.0"))
    assert not state["changed"] and host.path("/opt/voice-pdm/src/.git/config").read_text() == "mine"


def test_no_room_can_be_made_on_the_way_back(host, monkeypatch):
    host.install("voice-pdm", "0.2.0")
    remove = cai.remove

    def broken(path):
        if path.name == "work" and host.installers:
            raise MemoryError
        remove(path)

    with monkeypatch.context() as patch:
        patch.setattr(cai, "remove", broken)
        folder = put(host.root / "new", tree("voice-pdm", "0.3.0", life="dies"))
        with contextlib.suppress(MemoryError):  # the last thing it does
            cai.Installation(host, folder, "voice-pdm", "", "admin").run()
    assert host.state()["put_back"] is True and host.version("voice-pdm") == "0.2.0"


@pytest.mark.parametrize("part", ["files", "database"])
def test_whatever_fails_on_the_way_back_the_service_is_started(host, monkeypatch, part):
    def broken(*args):
        raise MemoryError

    host.install("voice-pdm", "0.2.0", schema=1)
    monkeypatch.setattr(*{"files": (cai.Backup, "put_back"), "database": (cai.Database, "put_back")}[part], broken)
    install(host, tree("voice-pdm", "0.3.0", schema=2, life="dies"))
    assert host.commands.index("systemctl stop voice-pdm") < host.commands.index("systemctl start voice-pdm")
    assert "cannot be put back: MemoryError" in host.log()


@pytest.mark.parametrize("error", [OSError(28, "No space left on device"), MemoryError()])
def test_a_disk_that_stays_full_costs_the_copy_and_not_the_service(host, monkeypatch, error):
    """There is no room at all on the way back: what is in the copy is moved, not copied."""
    host.install("voice-pdm", "0.2.0", schema=1)
    real = cai.copy

    def full(source, dest):
        if host.installers:
            raise error
        return real(source, dest)

    monkeypatch.setattr(cai, "copy", full)
    state = install(host, tree("voice-pdm", "0.3.0", schema=2, life="dies"))
    assert (state["put_back"], state["from_version"], host.version("voice-pdm")) == (True, "0.2.0", "0.2.0")
    monkeypatch.setattr(cai, "copy", real)
    state = install(host, tree("voice-pdm", "0.3.0", schema=2, life="dies"))  # it is copied again
    assert (state["put_back"], state["from_version"], host.version("voice-pdm")) == (True, "0.2.0", "0.2.0")


def test_a_file_the_copy_no_longer_holds_is_said(host):
    host.install("voice-pdm", "0.2.0")
    host.meanwhile = lambda: cai.remove(host.path(f"{BACKUP}/files/etc/voice-apps.d/voice-pdm.toml"))
    state = install(host, tree("voice-pdm", "0.3.0", life="dies"))
    assert state["put_back"] is None and "does not hold it any more" in host.log()
    assert host.path("/etc/voice-apps.d/voice-pdm.toml").is_file()


@pytest.mark.parametrize("terminal, error", [("there", OSError(28, "No space left on device")), ("there", MemoryError()),
                                             ("gone", OSError(28, "No space left on device"))])
def test_a_full_disk_does_not_leave_the_state_running(host, monkeypatch, terminal, error):
    """state.json cannot be written beside: it is written over itself. The connection may be lost too."""
    class Gone(io.StringIO):
        def write(self, text):
            raise OSError(5, "Input/output error")

    write = cai.write

    def full(path, *args):
        if path.name == "state.json" and host.installers:
            raise error
        write(path, *args)

    host.install("voice-pdm", "0.2.0")
    monkeypatch.setattr(cai, "write", full)
    if terminal == "gone":
        monkeypatch.setattr(sys, "stderr", Gone())
    state = install(host, tree("voice-pdm", "0.3.0", life="dies"))
    assert (state["state"], state["put_back"], host.version("voice-pdm")) == ("failed", True, "0.2.0")


def test_an_error_of_ours_is_said_without_a_terminal_too(host, monkeypatch):
    def broken(*args):
        raise RuntimeError("a mistake")

    monkeypatch.setattr(cai.Installation, "_fetch", broken)
    monkeypatch.setattr(cai.traceback, "print_exc", lambda: (_ for _ in ()).throw(OSError(5, "Input/output error")))
    assert install(host, tree("voice-pdm", "0.3.0"))["reason"] == "unexpected error: RuntimeError: a mistake"


def test_apache_reads_its_files_again_whatever_the_installer_did(host):
    """It was cut before it restarted Apache. The next one finds the files in place, and does not restart it either."""
    host.install("voice-pdm", "0.2.0")
    for host.goes in ("ends badly", "well"):
        host.commands.clear()
        assert host.version("voice-pdm") == install(host, tree("voice-pdm", "0.2.0"))["to_version"]
        assert host.ran("systemctl reload-or-restart apache2")


def test_apache_is_started_when_the_installer_left_it_stopped(host):
    host.install("voice-pdm", "0.2.0")

    def stop():
        host.units["apache2"].active = False

    host.goes, host.meanwhile = "ends badly", stop
    state = install(host, tree("voice-pdm", "0.3.0"))
    assert host.units["apache2"].active and state["reason"] == "the last step failed"
    host.apache_starts = False
    state = install(host, tree("voice-pdm", "0.3.0"))
    assert state["reason"].startswith("Apache does not start: no application can be reached")
    assert state["notes"] == ["PDM 0.3.0 runs: it is not undone. Install it again."]


def test_what_apache_refuses_never_stays(host, monkeypatch):
    """The disk is full: the file of before cannot be written. Apache starts without it, not with the bad one."""
    host.install("voice-pdm", "0.2.0")
    write = cai.write

    def full(path, *args):
        if path.suffix == ".conf":
            raise OSError(28, "No space left on device")
        write(path, *args)

    monkeypatch.setattr(cai, "write", full)
    state = install(host, tree("voice-pdm", "0.3.0", snippet="BROKEN"))
    assert state["reason"].startswith("Apache refuses") and host.run(["apache2ctl", "configtest"]).code == 0


def test_a_version_that_runs_is_never_said_not_to(host, monkeypatch):
    host.install("voice-pdm", "0.2.0")
    real = cai.Backup.put_back

    def one(self, name):
        if name.endswith("voice-pdm.toml"):
            raise OSError(5, "Input/output error")
        return real(self, name)

    monkeypatch.setattr(cai.Backup, "put_back", one)
    state = install(host, tree("voice-pdm", "0.3.0", life="dies"))
    note = "PDM runs, but not all of version 0.2.0 could be put back (the log says what). Install it again."
    assert (state["put_back"], state["notes"]) == (None, [note])
    assert host.log().endswith(f"does not stay in service. {note}\n")


def test_the_version_that_could_not_be_put_back_is_the_copys(host):
    """The installed one was 0.3.0, which did not run any more: it has no copy."""
    host.install("voice-pdm", "0.2.0")
    install(host, tree("voice-pdm", "0.3.0"))
    for folder in (host.path("/opt/voice-pdm/src"), host.path(f"{BACKUP}/files/opt/voice-pdm/src")):
        put(folder, {"life": "crashes"})
    host.start("voice-pdm")
    state = install(host, tree("voice-pdm", "0.4.0", life="dies"))
    assert (state["put_back"], state["from_version"]) == (False, "0.2.0")


def test_a_database_that_cannot_be_read_is_not_said_to_be_newer(host, monkeypatch):
    host.install("voice-pdm", "0.2.0", schema=1)
    host.meanwhile = lambda: monkeypatch.setattr(cai, "READ_VERSION", "raise SystemExit('disk I/O error')")
    host.sql("voice-pdm", "INSERT INTO settings VALUES ('mine')")
    assert install(host, tree("voice-pdm", "0.3.0", schema=1, life="dies"))["put_back"] is True
    assert "the other one could not be read" in host.log() and "had changed its format" not in host.log()
    assert [values(host, path) for path in host.path(f"{BACKUP}/failed").glob("database-*")] == [["mine"]]


def test_a_service_that_does_not_stop_is_restarted(host, monkeypatch):
    """`systemctl start` does nothing for a service that still runs: the new version would go on, from its memory."""
    real = host._systemctl
    monkeypatch.setattr(host, "_systemctl", lambda verb, *args: cai.Done(1, err="Timeout") if verb == "stop" else
                        real(verb, *args))
    host.install("voice-pdm", "0.2.0")
    assert install(host, tree("voice-pdm", "0.3.0", life="dies"))["put_back"] is True
    assert host.ran("systemctl restart voice-pdm") and not host.ran("systemctl start voice-pdm")


def test_a_folder_that_cannot_be_copied_gives_one_reason(host, monkeypatch):
    """shutil.copytree goes on, and gives one line for each file."""
    host.install("voice-pdm", "0.2.0")
    put(host.path("/opt/voice-pdm/venv/lib"), {f"module{number}.py": "" for number in range(50)})
    copy2 = shutil.copy2

    def full(source, dest, **kwargs):
        if "module" in str(source):
            raise OSError(28, "No space left on device")
        return copy2(source, dest, **kwargs)

    copytree = shutil.copytree
    monkeypatch.setattr(shutil, "copytree", lambda source, dest, symlinks=False, ignore=None, *_: copytree(
        source, dest, symlinks, ignore, full))
    state = install(host, tree("voice-pdm", "0.3.0"))
    assert state["reason"] == "The installed version cannot be copied ([Errno 28] No space left on device)"


def test_there_must_be_room_for_the_database_of_the_way_back(host):
    """In the copy, set aside, and written beside."""
    host.install("voice-pdm", "0.2.0", schema=1)
    host.sql("voice-pdm", f"INSERT INTO settings VALUES ('{'x' * 4 * 1024 * 1024}')")
    host.free = 300 * 1024 * 1024 + 10 * 1024 * 1024
    state = install(host, tree("voice-pdm", "0.3.0"))
    assert state["reason"].startswith("The disk of /opt is too full: 312 MB are needed") and not host.installers


def test_a_folder_that_cannot_be_removed_does_not_keep_the_rest(host, monkeypatch):
    """A first installation that does not run: it would stay in the menu."""
    remove = cai.remove

    def stuck(path):
        if "venv" in path.name and path.exists():
            raise OSError(39, "Directory not empty")
        remove(path)

    monkeypatch.setattr(cai, "remove", stuck)
    state = install(host, tree("voice-pdm", "0.3.0", life="dies"))
    assert state["notes"] == ["PDM does not run, and not all of it could be removed (the log says what). "
                              "Its settings and its data are kept."]
    assert not host.path("/opt/voice-pdm/src").exists() and not host.path("/etc/voice-apps.d/voice-pdm.toml").exists()
    assert not list(host.path("/etc/apache2").rglob("voice-pdm*")) and "cannot be removed" in host.log()


def test_what_is_in_service_is_no_first_installation(host):
    """Its version cannot be read: it is put back all the same, never removed."""
    host.install("voice-pdm", "0.2.0")
    cai.remove(next(host.path("/opt/voice-pdm/venv").glob("lib/*/site-packages/*.dist-info")))
    state = install(host, tree("voice-pdm", "0.3.0", life="dies"))
    assert (state["put_back"], state["from_version"]) == (True, "") and host.units["voice-pdm"].active
    assert '"0.2.0"' in host.path("/opt/voice-pdm/src/pyproject.toml").read_text()
    assert "PDM was put back and is running" in host.log()


def test_a_mistake_of_ours_never_leaves_it_running(host, monkeypatch, capsys):
    def broken(*args):
        raise RuntimeError("a mistake")

    host.install("voice-pdm", "0.2.0")
    monkeypatch.setattr(cai.Installation, "_check_apache", broken)
    state = install(host, tree("voice-pdm", "0.3.0"))
    assert (state["state"], state["changed"]) == ("failed", True) and state["reason"].endswith("RuntimeError: a mistake")
    assert state["notes"] == ["It is not known whether PDM runs: check it, then install it again."]
    assert "Traceback" in capsys.readouterr().err


def test_what_the_administrator_should_know_is_noted(host):
    host.says = ("    /etc/apache2/sites-available/svc.conf: kept as it is\nWARNING: a certificate\n"
                 "    the certificate of cucm-pub.example.net is not accepted\n").encode()
    host.login, host.apache = "does not answer", 503
    state = install(host, tree("voice-umb", "0.2.0"))
    assert state["state"] == "complete" and len(state["notes"]) == 4
    assert "nobody can log in" in state["notes"][0] and "https://svc.example.net/umb/about (HTTP 503)" in state["notes"][1]
    assert state["notes"][2:] == ["/etc/apache2/sites-available/svc.conf: kept as it is",
                                  "the certificate of cucm-pub.example.net is not accepted"]
    host.says, host.login, host.apache = b"", "answers", None
    assert "no answer" in install(host, tree("voice-umb", "0.2.0"))["notes"][0]


def test_the_log_is_plain_text_and_not_endless(host):
    host.says = b"\x1b[31mred\x1b[0m \x07bell\tand a tab\r\nbad \xff byte\n" + b"error: x\n" * 200000
    host.goes = "ends badly"
    state = install(host, tree("voice-umb", "0.2.0"))
    log = host.log()
    assert "red bell    and a tab\nbad \ufffd byte\n" in log and not re.search(r"[^\n -~\ufffd]", log)
    assert len(log.encode()) <= 1024 * 1024 and log.count("the log is cut here") == 1
    assert state["reason"] == "the last step failed"  # read all the same
    assert log.endswith("Install it again.\n")  # and the end is there


def test_what_failed_is_kept_a_month(host):
    host.install("voice-pdm", "0.2.0")
    install(host, tree("voice-pdm", "0.3.0", life="crashes"))
    failed = host.path(f"{BACKUP}/failed")
    install(host, tree("voice-pdm", "0.2.1"))
    assert (failed / "src").is_dir()  # the new copy does not take it away
    os.utime(failed, (time.time() - 31 * 86400,) * 2)
    install(host, tree("voice-umb", "0.2.0"))
    assert not failed.exists() and host.path(f"{BACKUP}/backup.json").is_file()


# ----- the requests of the pages ----------------------------------------------------------------------------


@pytest.mark.parametrize("request_, code", [
    ({"link": PDM, "commit": "a" * 40}, "request"),
    ({"link": PDM, "commit": "a" * 40, "who": "admin", "folder": "/root"}, "request"),
    ({"link": PDM, "commit": "a" * 39, "who": "admin"}, "request"),
    ({"link": PDM, "commit": "main", "who": "admin"}, "request"),
    ({"link": PDM, "commit": "a" * 40, "who": 7}, "request"), ({"link": PDM, "commit": "a" * 40, "who": " \n"}, "request"),
    ({"folder": "/root", "commit": "a" * 40, "who": "admin"}, "request"), (["link"], "request"), (b"not JSON\n", "request"),
    (b"\xff\n", "request"), (b"{}\n{}\n", "request"), ({"link": PDM, "commit": "a" * 40, "who": "x" * 5000}, "request"),
    (json.dumps({"link": PDM, "commit": "a" * 40, "who": "admin"}).encode() + b" " * 4096 + b"\n", "request"),
    ({"link": f"{PDM}/commit/{'a' * 40}", "commit": "a" * 40, "who": "admin"}, "link"),
    ({"link": "/root/voice-pdm", "commit": "a" * 40, "who": "admin"}, "link"),
    ({"link": "https://github.com/somebody/voice-pdm", "commit": "a" * 40, "who": "admin"}, "owner"),
])
def test_a_request_that_is_not_one_starts_nothing(host, request_, code):
    answer, status = ask(host, request_)
    assert set(answer) == {"ok", "code", "error"} and not answer["ok"] and answer["code"] == code and status == 1
    assert not host.commands and not list(host.path("/var/lib/voice-apps-install").glob("[a-z]*.json"))


def test_a_request_that_does_not_come_is_not_waited_for(host, monkeypatch):
    monkeypatch.setattr(cai, "REQUEST_SECONDS", 0.05)
    assert ask(host, b'{"link": ')[0]["code"] == "request"


def test_one_installation_at_a_time(hub, capsys):
    install(hub, tree("voice-umb", "0.2.0"))
    before = hub.state()
    hub.busy = True
    answer, status = ask(hub, {"link": PDM, "commit": hub.commits["voice-pdm"]["v0.10.0"], "who": "admin"})
    assert (answer["code"], status, hub.state()) == ("busy", 1, before)
    assert cai.command(hub, cai.parse(PDM), True) == 1 and hub.state() == before
    assert "Another installation is in progress" in capsys.readouterr().err


@pytest.mark.skipif(cai.fcntl is None, reason="no flock here")
def test_the_lock_is_the_systems(host):
    with host.lock() as first:
        assert first and host.lock() is None
    assert host.path("/var/lib/voice-apps-install/lock").stat().st_mode & 0o777 == 0o600
    host.lock().close()


# ----- the server's command line ----------------------------------------------------------------------------------


def test_the_command_line_shows_and_asks(hub, capsys, monkeypatch):
    monkeypatch.setenv("SUDO_USER", "admin")
    hub.install("voice-pdm", "0.9.0")
    asked, answers = [], ["", "n", "maybe"]
    for _ in range(3):
        assert cai.command(hub, cai.parse(PDM), False, ask=lambda question: asked.append(question) or answers.pop()) == 1
    out = capsys.readouterr().out
    assert asked == ["Install it? [y/N] "] * 3 and out.count("Nothing was changed.") == 3 and not hub.installers
    assert out.startswith("PDM (voice-pdm)\n  installed:   0.9.0\n  to install:  0.10.0\n"
                          f"  from:        {PDM}, release v0.10.0 (the latest)\n"
                          f"  commit:      {hub.commits['voice-pdm']['v0.10.0']}\n")

    def nobody(question):
        raise EOFError

    assert cai.command(hub, cai.parse(PDM), False, ask=nobody) == 1 and not hub.installers
    capsys.readouterr()
    assert cai.command(hub, cai.parse(PDM), False, ask=lambda question: "Y") == 0
    out = capsys.readouterr().out
    assert "==> Checking the system\n" in out and hub.state()["started_by"] == "admin"
    assert out.split("==> ", 1)[1] == hub.log().split("==> ", 1)[1]  # the log, as it goes
    assert cai.command(hub, cai.parse(f"{PDM}/releases/tag/v0.3.0"), True) == 1 and hub.installers == 1
    assert "an older one is not installed over it" in capsys.readouterr().err


def test_a_folder_is_installed_from_the_command_line_only(host, capsys):
    folder = put(host.root / "new", tree("voice-umb", "0.2.0"))
    put(folder, {".git/config": "", ".venv/x": ""})
    assert cai.command(host, folder, True) == 0
    assert "  from:        " + str(folder) in capsys.readouterr().out and host.state()["kind"] == "folder"
    assert not host.path("/opt/voice-umb/src/.git").exists() and not host.path("/opt/voice-umb/src/.venv").exists()
    assert cai.command(host, folder / "nothing", True) == 1 and "is not a folder" in capsys.readouterr().err


def test_the_options(host, capsys, monkeypatch):
    monkeypatch.setattr(os, "geteuid", lambda: 0, raising=False)
    monkeypatch.setattr(os, "umask", lambda mask: 0)
    for argv in ([], [PDM, "--folder", "x"], [PDM, "--socket"], ["--undo"]):
        with pytest.raises(SystemExit):
            cai.main(argv, host)
    assert show(host, "--yes", capsys)["code"] == "link"  # what is pasted is never an option
    assert cai.main(["https://example.net/"], host) == 1 and "Only links of github.com" in capsys.readouterr().err
    folder = put(host.root / "new", tree("voice-umb", "0.2.0"))
    assert cai.main(["--folder", str(folder), "--yes"], host) == 0 and host.version("voice-umb") == "0.2.0"
    monkeypatch.setattr(os, "geteuid", lambda: 1000, raising=False)
    capsys.readouterr()
    assert cai.main([PDM, "--yes"], host) == 1 and "run as root" in capsys.readouterr().err


# ----- what it does of a real server ---------------------------------------------------------------------------------


def test_an_input_is_given_whole_to_a_command_that_is_slow_to_start(tmp_path):
    """Python 3.13.5, Debian 13's, loses the rest of an input when communicate() is called again after a timeout."""
    code = "import sys, time; time.sleep(1.3); print(len(sys.stdin.buffer.read()))"
    done = cai.Host(tmp_path).run([sys.executable, "-c", code], input=b"x" * 500_000, env=dict(os.environ), seconds=20)
    assert (done.code, done.out.strip(), done.late) == (0, b"500000", False)


def test_an_application_that_answers_byte_by_byte_is_not_waited_for(tmp_path, monkeypatch):
    monkeypatch.setattr(cai, "GET_SECONDS", 0.4)
    with socket.create_server(("127.0.0.1", 0)) as server:
        def trickle():
            connection = server.accept()[0]
            with connection, contextlib.suppress(OSError):
                connection.sendall(b"HTTP/1.0 200 OK\r\n\r\n")
                for _ in range(100):
                    connection.sendall(b"[")
                    time.sleep(0.1)

        threading.Thread(target=trickle, daemon=True).start()
        started = time.monotonic()
        cai.Host(tmp_path).get(server.getsockname(), "/health")
        assert time.monotonic() - started < 3


def test_an_answer_that_is_too_deep_is_an_answer(host, monkeypatch):
    monkeypatch.setattr(host, "get", lambda *args, **kwargs: (200, b"[" * 65536))
    assert cai.health(host, "voice-pdm") == {}


class Plain(cai.Host):
    """The real one, with what a command needs on another system than Linux."""

    def run(self, args, **kwargs):
        return super().run(args, env=dict(os.environ), **kwargs)


def test_a_command_is_run_for_real(tmp_path):
    host, ticks = Plain(tmp_path), []
    done = host.run([sys.executable, "-c", "import sys; print(sys.stdin.read()[::-1]); sys.exit(3)"], input=b"abc")
    assert (done.code, done.out.split(), done.late) == (3, [b"cba"], False)
    assert host.run(["no-such-command-here"]).code == 127
    code = "import sys, time; print('one', flush=True); print('two', file=sys.stderr, flush=True); time.sleep(60)"
    started = time.monotonic()
    done = host.run([sys.executable, "-c", code], output=tmp_path / "log", tick=lambda: ticks.append(1), seconds=0.5)
    assert done.late and done.code and ticks and time.monotonic() - started < 20
    assert (tmp_path / "log").read_bytes().split() == [b"one", b"two"]


@pytest.mark.skipif(BASH is None, reason="no bash here")
def test_an_installer_is_run_for_real(host, monkeypatch):
    """bash, without a terminal nor anything to read, its output in the log."""
    script = ('VOICE_APPS_LEVEL=7\n[ -t 0 ] || echo "no terminal"\nread -r x || echo "nothing to read"\n'
              'echo "error: stopped here." >&2\nexit 1\n')
    monkeypatch.setattr(host, "_bash", lambda args, output, tick: cai.Host.run(
        host, [BASH, args[1].replace("\\", "/")], output=output, tick=tick, env=dict(os.environ)))
    state = install(host, tree("voice-umb", "0.2.0") | {"deploy/install.sh": script})
    assert (state["reason"], state["changed"]) == ("stopped here", False)
    assert "no terminal\nnothing to read\nerror: stopped here.\n" in host.log()


def test_health_is_asked_for_real(tmp_path):
    """On a TCP address, for a server whose config.toml has no socket."""
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(503)
            self.end_headers()
            self.wfile.write(b'{"ready": false}' if self.path == "/health" else b"")

        def log_message(self, *args):
            pass

    host = Plain(tmp_path)
    with http.server.HTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        port = server.server_port
        settings = f'[web]\nlisten_socket = ""\nlisten_host = "127.0.0.1"\nlisten_port = {port}\n'
        put(tmp_path, {"etc/voice-umb/config.toml": settings})
        assert cai.health(host, "voice-umb") == {"ready": False}
        assert host.get(("127.0.0.1", port), "/", tls=True) is None  # not HTTPS
        server.shutdown()
    assert cai.health(host, "voice-umb") is None
    if hasattr(socket, "AF_UNIX"):
        assert cai.health(host, "voice-pdm") is None  # /run/voice-pdm/http.sock is not there


@pytest.mark.skipif(os.name == "nt", reason="no file modes here")
def test_the_copies_and_the_state_are_not_everybodys(host):
    host.install("voice-pdm", "0.2.0")
    install(host, tree("voice-pdm", "0.3.0"))
    modes = {name: host.path(name).stat().st_mode & 0o777 for name in (
        "/var/backups/voice-apps", BACKUP, f"{BACKUP}/database", "/var/lib/voice-apps-install/state.json",
        "/var/lib/voice-apps-install/log")}
    assert list(modes.values()) == [0o700, 0o700, 0o600, 0o640, 0o640]


def test_a_moved_tag_is_seen(hub, tmp_path):
    """The commit shown travels with the request: the tag now names another one."""
    shutil.copytree(hub.github, tmp_path / "moved")
    hub.github = tmp_path / "moved"
    shown = hub.commits["voice-pdm"]["v0.10.0"]
    folder = hub.github / "darkponay" / "voice-pdm.git"
    git(folder, "tag", "-f", "v0.10.0", hub.commits["voice-pdm"]["v0.9.0"])
    ask(hub, {"link": PDM, "commit": shown, "who": "admin"})
    assert hub.state()["reason"] == "This version changed on GitHub since it was shown" and not hub.installers
