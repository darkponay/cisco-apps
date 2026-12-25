"""deploy/install.sh: its functions, run by bash (the script minus its last line, main), and the Apache
files it places."""

from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _load():
    loader = importlib.machinery.SourceFileLoader("cisco_apps_update", str(ROOT / "bin" / "cisco-apps-update"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = module  # dataclasses look their module up there
    loader.exec_module(module)
    return module


cau = _load()
SHA = ":".join(["AB"] * 32)
INSTALL = ROOT / "deploy" / "install.sh"
APACHE = ROOT / "deploy" / "apache"
APACHE_FILES = ("svc.conf", "svc-ssl.conf", "cisco-apps.conf", "cisco-apps-ssl.conf")
BASH = shutil.which("bash")
OTHER = ":".join(["CD"] * 32)

needs_bash = pytest.mark.skipif(BASH is None, reason="no bash here")


def posix(path: Path) -> str:
    return str(path).replace("\\", "/")


def bash(tmp_path: Path, body: str) -> subprocess.CompletedProcess:
    """Runs body after install.sh's own lines but main, without a terminal (ask answers its default)."""
    script = INSTALL.read_text(encoding="utf-8")
    assert script.endswith("\nmain\n")
    lib = tmp_path / "install-lib.sh"
    lib.write_bytes(script[: -len("main\n")].encode("utf-8"))
    return subprocess.run([BASH, "-c", f'source "{posix(lib)}"\n{body}\n', "install.sh"], capture_output=True,
                          text=True, timeout=120, stdin=subprocess.DEVNULL)


def placed(text: str, host: str) -> str:
    """What install.sh's place() writes from a file of deploy/apache for this host: the example host
    svc.example.net becomes the host, and the sites' name svc (a word: svc.d/, svc-ssl.conf...) its
    first label. The host is held aside meanwhile, since it holds the sites' name."""
    held = text.replace("svc.example.net", "\0")
    return re.sub(r"\bsvc\b", host.split(".", 1)[0], held).replace("\0", host)


def test_the_script_is_lf_and_strict():
    script = INSTALL.read_text(encoding="utf-8")
    assert "\r\n" not in script and script.startswith("#!/usr/bin/env bash\n") and "\nset -euo pipefail\n" in script


@needs_bash
def test_the_installer_is_valid_bash():
    result = subprocess.run([BASH, "-n", posix(INSTALL)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr


@needs_bash
def test_help_is_the_comment_at_the_top(tmp_path):
    result = subprocess.run([BASH, posix(INSTALL), "--help"], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0
    lines = result.stdout.splitlines()
    assert lines[0].startswith("Install or update cisco-apps on Debian 13")
    assert lines[-1].startswith("--dry-run: says what each step would do") and "set -euo" not in result.stdout


# ----- the Apache files -----------------------------------------------------------------------


def test_the_apache_files_are_written_for_the_host_and_its_first_label():
    script = INSTALL.read_text(encoding="utf-8")
    # What placed() does is what these lines of install.sh do.
    assert "\nEXAMPLE_HOST_RE='svc\\.example\\.net' " in script and "\nEXAMPLE_SITE_RE='\\bsvc\\b' " in script
    assert ('    sed -e "s/$EXAMPLE_HOST_RE/\\n/g" -e "s/$EXAMPLE_SITE_RE/$SITE/g" -e "s/\\n/$HOST/g" "$file" > "$new"\n'
            in script)
    assert "    SITE=${HOST%%.*}\n" in script
    for template, written in (("svc.conf", "$APACHE/sites-available/$SITE.conf"),
                              ("cisco-apps.conf", "$APACHE/$SITE.d/cisco-apps.conf"),
                              ("svc-ssl.conf", "$APACHE/sites-available/$SITE-ssl.conf"),
                              ("cisco-apps-ssl.conf", "$APACHE/$SITE-ssl.d/cisco-apps-ssl.conf")):
        assert f'    place {template} "{written}"' in script
    files = {name: (APACHE / name).read_text(encoding="utf-8") for name in APACHE_FILES}
    assert sorted(p.name for p in APACHE.iterdir()) == sorted(APACHE_FILES)
    for name, text in files.items():
        assert "svc.example.net" in text and placed(text, "svc.example.net") == text, name  # the example: as is
        assert "svc" not in placed(text, "pdm.example.org"), name
    site, ssl = placed(files["svc.conf"], "pdm.example.org"), placed(files["svc-ssl.conf"], "pdm.example.org")
    assert "    ServerName pdm.example.org\n" in site and "    ServerName pdm.example.org\n" in ssl
    assert "IncludeOptional /etc/apache2/pdm.d/*.conf" in site and "IncludeOptional /etc/apache2/pdm-ssl.d/*.conf" in ssl
    assert "${APACHE_LOG_DIR}/pdm-error.log" in site and "${APACHE_LOG_DIR}/pdm-ssl-error.log" in ssl
    assert '"https://pdm.example.org/$1"' in placed(files["cisco-apps.conf"], "pdm.example.org")
    other = placed(files["svc.conf"], "voice-svc.example.org")
    assert "    ServerName voice-svc.example.org\n" in other and "/etc/apache2/voice-svc.d/*.conf" in other


@needs_bash
def test_the_installers_sed_writes_what_placed_says(tmp_path):
    """The same, with install.sh's own place() run by bash (GNU sed: Debian's)."""
    version = subprocess.run([BASH, "-c", "sed --version"], capture_output=True, text=True, timeout=60)
    if "GNU" not in version.stdout:
        pytest.skip("no GNU sed here")
    (tmp_path / "deploy" / "apache").mkdir(parents=True)
    for name in APACHE_FILES:
        text = (APACHE / name).read_text(encoding="utf-8")
        (tmp_path / "deploy" / "apache" / name).write_bytes(text.encode("utf-8"))
        for host in ("svc.example.net", "pdm.example.org", "voice-svc.example.org"):
            out = tmp_path / f"{host}-{name}"
            result = bash(tmp_path, f'CODE="{posix(tmp_path)}"; HOST={host}; SITE=${{HOST%%.*}}; '
                                    f'place {name} "{posix(out)}"')
            assert result.returncode == 0, result.stderr
            assert out.read_bytes().decode("utf-8") == placed(text, host), (name, host)


def test_the_sites_leave_the_https_markers_to_the_applications():
    """Each application's snippets remove its own HTTPS marker (markers() checks it): the sites name none."""
    for name in ("svc.conf", "svc-ssl.conf"):
        text = (APACHE / name).read_text(encoding="utf-8")
        assert "RequestHeader unset X-Forwarded-For early\n" in text, name
        assert not re.search(r"^\s*RequestHeader\s.*-Https", text, re.MULTILINE | re.IGNORECASE), name
    assert "    find_host\n    backends\n    markers\n    packages\n" in INSTALL.read_text(encoding="utf-8")  # before any change


def test_the_ssl_snippet_serves_the_images_and_hides_the_lock():
    conf = (APACHE / "cisco-apps-ssl.conf").read_text(encoding="utf-8")
    assert 'Alias "/cisco-apps/cucm/" "/var/www/cisco-apps/cucm/"' in conf and 'Alias "/cisco-apps/"' not in conf
    assert '<FilesMatch "^\\.">\n        Require all denied\n    </FilesMatch>' in conf
    static = re.search(r'<LocationMatch "([^"]+)">\n    Header always set Content-Security-Policy', conf).group(1)
    assert re.search(static, "/cisco-apps/root.css") and re.search(static, "/cisco-apps/index.html")
    assert not any(re.search(static, path) for path in ("/", "/cisco-apps/about", "/cisco-apps/cucm/ciscologo.gif"))
    images = conf.split('<Location "/cisco-apps/cucm/">', 1)[1].split("</Location>", 1)[0]
    assert 'Header set Cache-Control "max-age=86400"' in images and 'X-Content-Type-Options "nosniff"' in images


# ----- the host's name -------------------------------------------------------------------------


@needs_bash
def test_the_host_is_lowercased_checked_and_names_the_sites(tmp_path):
    result = bash(tmp_path, f'SETTINGS="{posix(tmp_path)}/none.toml"; HOST=SVC.Example.NET; find_host; echo "$HOST $SITE"')
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[-1] == "svc.example.net svc"
    result = bash(tmp_path, f'SETTINGS="{posix(tmp_path)}/none.toml"; HOST=svc; find_host')
    assert result.returncode == 1 and "not a full host name: 'svc'" in result.stderr
    result = bash(tmp_path, f'SETTINGS="{posix(tmp_path)}/none.toml"; HOST="svc.example.net/x"; find_host')
    assert result.returncode == 1 and "not a full host name" in result.stderr


@needs_bash
def test_an_installed_host_keeps_its_name(tmp_path):
    settings = tmp_path / "cisco-apps.toml"
    settings.write_text('host = "svc.example.net"\npublisher = ""\n', encoding="utf-8")
    result = bash(tmp_path, f'SETTINGS="{posix(settings)}"; find_host; echo "$HOST $SITE"')
    assert result.returncode == 0 and result.stdout.splitlines()[-1] == "svc.example.net svc"
    result = bash(tmp_path, f'SETTINGS="{posix(settings)}"; HOST=SVC.EXAMPLE.NET; find_host; echo "$HOST"')
    assert result.returncode == 0 and result.stdout.splitlines()[-1] == "svc.example.net"
    result = bash(tmp_path, f'SETTINGS="{posix(settings)}"; HOST=other.example.net; find_host')
    assert result.returncode == 1
    assert "cisco-apps is installed for svc.example.net" in result.stderr and "(other.example.net)" in result.stderr


# ----- the CUCM publisher and its certificate ---------------------------------------------------


def probe_answer(answer: str, code: int = 0) -> str:
    """A python3 stand-in: cisco-apps-update --probe's answer (for the code of this repository)."""
    return f'CODE="{posix(ROOT)}"; python3() {{ printf "%s\\n" "{answer}"; return {code}; }}'


@needs_bash
@pytest.mark.parametrize(
    "saved, given, answer, expected, said",
    [
        # The system's authorities trust it: no fingerprint kept.
        ("", "--publisher Cucm-Pub.example.net", f"trusted {OTHER}", "cucm-pub.example.net|", "trusted by this system"),
        # Not trusted, no terminal: not accepted (ask's default), nothing fetched.
        ("", "--publisher cucm-pub", f"untrusted {OTHER}", "cucm-pub|", "not accepted: no CUCM image is fetched"),
        # The one accepted earlier: kept without asking.
        (f'publisher = "cucm-pub"\npublisher_sha256 = "{SHA}"\n', "", f"untrusted {SHA}", f"cucm-pub|{SHA}",
         "the one accepted at an earlier install"),
        # Another one than accepted earlier (a renewed certificate): asked again, the old one dropped.
        (f'publisher = "cucm-pub"\npublisher_sha256 = "{SHA}"\n', "", f"untrusted {OTHER}", "cucm-pub|",
         "presents another certificate than the one accepted earlier"),
        # Another publisher: the old fingerprint never carries over.
        (f'publisher = "cucm-pub"\npublisher_sha256 = "{SHA}"\n', "--publisher cucm-new", f"untrusted {SHA}",
         "cucm-new|", "not accepted"),
        # None.
        (f'publisher = "cucm-pub"\npublisher_sha256 = "{SHA}"\n', '--publisher ""', "", "|",
         "no publisher: the pages show no Cisco image"),
    ],
)
def test_the_publishers_certificate_is_trusted_or_accepted_by_its_fingerprint(tmp_path, saved, given, answer,
                                                                              expected, said):
    settings = tmp_path / "cisco-apps.toml"
    settings.write_text('host = "svc.example.net"\n' + saved, encoding="utf-8")
    set_given = ""
    if given:
        set_given = f"PUBLISHER={given.split(' ', 1)[1]}; PUBLISHER_GIVEN=1;"
    result = bash(tmp_path, f'SETTINGS="{posix(settings)}"; {set_given} {probe_answer(answer)}; publisher; '
                            'echo "$PUBLISHER|$PIN"')
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[-1] == expected
    assert said in result.stdout + result.stderr


@needs_bash
def test_a_publisher_out_of_reach_keeps_what_was_accepted(tmp_path):
    settings = tmp_path / "cisco-apps.toml"
    settings.write_text(f'host = "svc.example.net"\npublisher = "cucm-pub"\npublisher_sha256 = "{SHA}"\n', encoding="utf-8")
    result = bash(tmp_path, f'SETTINGS="{posix(settings)}"; {probe_answer("", 1)}; publisher; echo "$PUBLISHER|$PIN"')
    assert result.returncode == 0 and result.stdout.splitlines()[-1] == f"cucm-pub|{SHA}"
    assert "cannot be reached on port 8443" in result.stderr


@needs_bash
def test_a_publisher_that_is_not_a_name_is_refused(tmp_path):
    result = bash(tmp_path, f'SETTINGS="{posix(tmp_path)}/none.toml"; PUBLISHER="cucm pub"; PUBLISHER_GIVEN=1; publisher')
    assert result.returncode == 1 and "not a host name or IPv4 address: 'cucm pub'" in result.stderr


@needs_bash
@pytest.mark.parametrize("pin", ["", SHA])
def test_the_settings_file_is_what_the_command_reads(tmp_path, pin):
    out = tmp_path / "etc" / "cisco-apps.toml"
    result = bash(tmp_path, f'ETC="{posix(out.parent)}"; SETTINGS="{posix(out)}"; HOST=svc.example.net; '
                            f'PUBLISHER=cucm-pub.example.net; PIN="{pin}"; settings_file')
    assert result.returncode == 0, result.stderr
    assert cau.read_settings(out) == cau.Settings("svc.example.net", "cucm-pub.example.net", pin)
    assert ("publisher_sha256" in out.read_text(encoding="utf-8")) == bool(pin)


# ----- --dry-run ------------------------------------------------------------------------------


@needs_bash
def test_a_dry_run_over_an_earlier_clone_says_it_and_goes_on(tmp_path):
    src = tmp_path / "opt" / "src"
    (src / ".git").mkdir(parents=True)
    result = bash(tmp_path, f'DRY_RUN=1; FROM=copy; CHECKOUT="{posix(ROOT)}"; SRC="{posix(src)}"; '
                            f'PREFIX="{posix(src.parent)}"; copy_code; echo went-on')
    assert result.returncode == 0, result.stderr
    assert "without --dry-run: asks whether to replace it" in result.stdout and "(no: it stops here)" in result.stdout
    assert result.stdout.splitlines()[-1] == "went-on" and "would copy" in result.stdout
    result = bash(tmp_path, f'DRY_RUN=0; FROM=copy; CHECKOUT="{posix(ROOT)}"; SRC="{posix(src)}"; copy_code')
    assert result.returncode == 1 and "stopped: update that clone" in result.stderr  # for real: ask says no


# ----- level 3: the Debian packages, and the code from the public repository ------------------

LEVEL_3 = ("python3", "python3-venv", "apache2", "ssl-cert", "git", "ca-certificates", "curl", "sudo")
# Level 5: what compiles Cisco STM's Asterisk.
LEVEL_5 = ("build-essential", "pkg-config", "patch", "bzip2", "libedit-dev", "libjansson-dev", "libsqlite3-dev",
           "libssl-dev", "libsrtp2-dev", "libxml2-dev", "uuid-dev")
PACKAGES = LEVEL_3 + LEVEL_5


def test_the_packages_are_level_3s_and_5s():
    """The applications' installers install no package: cisco-apps installs every one of levels 3 and 5."""
    script = INSTALL.read_text(encoding="utf-8")
    assert tuple(re.search(r"\nPACKAGES=\(([^)]*)\)\n", script).group(1).split()) == PACKAGES
    assert cau.LEVEL >= 5


@needs_bash
@pytest.mark.parametrize("source", ["copy", "clone"])
def test_every_package_is_installed_whichever_way_the_code_comes(tmp_path, source):
    """git included, also from a clone or a copy (no more git for the clone only)."""
    # A system with none of them: dpkg-query finds none.
    result = bash(tmp_path, f"DRY_RUN=1; FROM={source}; dpkg-query() {{ return 1; }}; packages")
    assert result.returncode == 0, result.stderr
    assert f"to install: {' '.join(PACKAGES)}\n" in result.stdout
    assert ("would run: env DEBIAN_FRONTEND=noninteractive apt-get install -y " + " ".join(PACKAGES) + "\n"
            in result.stdout)
    # A system with all of them: nothing to install.
    result = bash(tmp_path, f"DRY_RUN=1; FROM={source}; dpkg-query() {{ printf 'install ok installed'; }}; packages")
    assert result.returncode == 0, result.stderr
    assert f"already installed: {' '.join(PACKAGES)}\n" in result.stdout and "apt-get" not in result.stdout


@needs_bash
@pytest.mark.parametrize("installed", [(), ("git",), tuple(p for p in PACKAGES if p != "sudo")])
def test_only_the_missing_packages_are_installed(tmp_path, installed):
    have = " ".join(installed)
    result = bash(tmp_path, f'DRY_RUN=1; dpkg-query() {{ case " {have} " in *" ${{!#}} "*) printf "install ok installed";; '
                            f'*) return 1;; esac; }}; packages')
    assert result.returncode == 0, result.stderr
    missing = " ".join(p for p in PACKAGES if p not in installed)
    assert f"to install: {missing}\n" in result.stdout


def test_the_default_repository_is_the_public_one():
    assert '\nREPO_URL="https://github.com/darkponay/cisco-apps.git"\n' in INSTALL.read_text(encoding="utf-8")


@needs_bash
def test_alone_it_clones_the_public_repository(tmp_path):
    """Run outside a copy of the repository: it clones GitHub's, or updates that clone."""
    src = tmp_path / "opt" / "src"
    empty = tmp_path / "elsewhere"
    empty.mkdir()
    result = bash(tmp_path, f'CHECKOUT="{posix(empty)}"; SRC="{posix(src)}"; find_code; echo "$FROM"')
    assert result.returncode == 0 and result.stdout.splitlines()[-1] == "clone"
    result = bash(tmp_path, f'DRY_RUN=1; FROM=clone; SRC="{posix(src)}"; PREFIX="{posix(src.parent)}"; copy_code')
    assert result.returncode == 0, result.stderr
    assert f"would run: git clone https://github.com/darkponay/cisco-apps.git {posix(src)}\n" in result.stdout
    (src / ".git").mkdir(parents=True)
    result = bash(tmp_path, f'DRY_RUN=1; FROM=clone; SRC="{posix(src)}"; copy_code')
    assert result.returncode == 0 and f"would run: git -C {posix(src)} pull --ff-only\n" in result.stdout
    # --repo "": nothing to clone, unless a clone is there to update.
    (src / ".git").rmdir()
    result = bash(tmp_path, f'REPO_URL=""; CHECKOUT="{posix(empty)}"; SRC="{posix(src)}"; find_code')
    assert result.returncode == 1 and "run this script from a clone of the cisco-apps repository" in result.stderr


@needs_bash
def test_alone_over_an_earlier_copy_it_says_to_move_it_aside(tmp_path):
    src = tmp_path / "opt" / "src"
    (src / "bin").mkdir(parents=True)
    result = bash(tmp_path, f'DRY_RUN=1; FROM=clone; SRC="{posix(src)}"; copy_code; echo went-on')
    assert result.returncode == 0 and result.stdout.splitlines()[-1] == "went-on"
    assert "is there but is not a git clone: without --dry-run, it stops here" in result.stderr
    assert 'move it aside and clone (README.md, "Upgrade")' in result.stdout
    result = bash(tmp_path, f'DRY_RUN=0; FROM=clone; SRC="{posix(src)}"; copy_code; echo went-on')
    assert result.returncode == 1 and "went-on" not in result.stdout
    assert 'is not a git clone: move it aside and clone (README.md, "Upgrade")' in result.stderr
    assert sorted(p.name for p in src.parent.iterdir()) == ["src"]


def clone(tmp_path: Path, git: bool = True) -> Path:
    """/opt/cisco-apps/src as the README's install leaves it: a clone of the repository (or a copy)."""
    src = tmp_path / "opt" / "cisco-apps" / "src"
    for path in ("bin/cisco-apps-update", "share/index.html", "deploy/install.sh"):
        (src / path).parent.mkdir(parents=True, exist_ok=True)
        (src / path).write_text(path, encoding="utf-8")
    if git:
        (src / ".git").mkdir()
        (src / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    return src


@needs_bash
@pytest.mark.parametrize("spelled", ["{src}", "{src}/.", "{opt}/./src", "{opt}/../cisco-apps/src"])
def test_run_from_the_clone_itself_it_uses_the_code_where_it_is(tmp_path, spelled):
    """The README's install: bash /opt/cisco-apps/src/deploy/install.sh. Never copied onto itself,
    however the path is written: the clone would lose its .git."""
    src = clone(tmp_path)
    before = sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*"))
    checkout = spelled.format(src=posix(src), opt=posix(src.parent))
    result = bash(tmp_path, f'DRY_RUN=0; CHECKOUT="{checkout}"; SRC="{posix(src)}"; PREFIX="{posix(src.parent)}"; '
                            'find_code; copy_code; echo "$FROM went-on"')
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[-1] == "copy went-on" and not result.stderr
    assert f"running from {posix(src)}: the code is already there" in result.stdout
    assert f"to upgrade it: git -C {posix(src)} pull --ff-only, then this script again" in result.stdout
    assert "copied from" not in result.stdout
    after = sorted(p.relative_to(tmp_path) for p in tmp_path.rglob("*") if p.name != "install-lib.sh")
    assert after == [p for p in before if p.name != "install-lib.sh"]  # no src.new, no src.old, .git kept


@needs_bash
def test_run_from_an_earlier_copy_in_place_it_says_how_to_clone(tmp_path):
    src = clone(tmp_path, git=False)
    result = bash(tmp_path, f'DRY_RUN=0; FROM=copy; CHECKOUT="{posix(src)}"; SRC="{posix(src)}"; '
                            f'PREFIX="{posix(src.parent)}"; copy_code; echo went-on')
    assert result.returncode == 0 and result.stdout.splitlines()[-1] == "went-on"
    assert "is a copy, not a git clone: to upgrade from GitHub, move it aside and clone" in result.stdout
    assert not (src.parent / "src.new").exists() and not (src.parent / "src.old").exists()


# A git stand-in that writes as git run by root on a hardened system does: with umask 077, folders
# 0700, files 0600, its executable 0700. A pull writes new files (the old ones are replaced, not
# rewritten in place), so new.css stands for any file a pull brings.
HARDENED_GIT = r'''
git() {
    (
        umask 077
        if [ "$1" = clone ]; then dest=$3; mkdir -p "$dest/bin" "$dest/share" "$dest/.git"; else dest=$2; fi
        rm -f "$dest/bin/cisco-apps-update" "$dest/share/new.css"
        printf x > "$dest/bin/cisco-apps-update"
        chmod u+x "$dest/bin/cisco-apps-update"
        printf x > "$dest/share/new.css"
    )
    echo "git stand-in: $*"
}
'''


@needs_bash
@pytest.mark.parametrize("way", ["clone", "pull", "itself"])
def test_the_code_is_readable_by_every_user_whatever_roots_umask(tmp_path, way):
    """git clone, git pull and the README's clone by hand keep root's umask: cisco-apps-update, which
    any user may run (--check), and share/ next to it would be root's alone. After each of them, the
    code and its folder are made readable by all, as a copy is."""
    prefix = tmp_path / "opt" / "cisco-apps"
    src = prefix / "src"
    if way != "clone":
        clone(tmp_path)
        # As the README's clone leaves them under umask 077, $PREFIX included (git made it).
        for path in (prefix, *prefix.rglob("*")):
            path.chmod(0o700 if path.is_dir() or path.name == "cisco-apps-update" else 0o600)
    given = {"clone": "FROM=clone; REPO_URL=https://git.example.net/cisco-apps.git", "pull": "FROM=clone",
             "itself": f'FROM=copy; CHECKOUT="{posix(src)}"'}[way]
    where = f'SRC="{posix(src)}"; PREFIX="{posix(prefix)}"'
    readable = f"    would run: chmod -R u=rwX,go=rX {posix(src)}"
    # The order, which a dry run shows: last, after git.
    result = bash(tmp_path, f"DRY_RUN=1; {given}; {where}; copy_code")
    assert result.returncode == 0, result.stderr
    lines = result.stdout.replace("\\,", ",").splitlines()  # printf %q may write the comma \,
    assert lines[-1] == readable
    git = {"clone": f"    would run: git clone https://git.example.net/cisco-apps.git {posix(src)}",
           "pull": f"    would run: git -C {posix(src)} pull --ff-only",
           "itself": f"    running from {posix(src)}: the code is already there"}[way]
    assert git in lines[:-1] and f"    would run: install -d -m 755 {posix(prefix)}" in lines[:-1]
    # For real (POSIX modes: not on Windows' file systems).
    result = bash(tmp_path, f"{HARDENED_GIT}\nDRY_RUN=0; {given}; {where}; copy_code")
    assert result.returncode == 0, result.stderr
    assert ("git stand-in: " in result.stdout) == (way != "itself") and (src / "bin" / "cisco-apps-update").is_file()
    if os.name == "posix":
        assert stat.S_IMODE(prefix.stat().st_mode) == 0o755
        for path in (src, *src.rglob("*")):
            want = 0o755 if path.is_dir() or path.name == "cisco-apps-update" else 0o644
            assert stat.S_IMODE(path.stat().st_mode) == want, path


@needs_bash
def test_a_dry_run_that_would_clone_reads_no_code_yet(tmp_path):
    """Nothing cloned yet: the publisher's certificate and the page are not checked (no python3 error)."""
    missing = tmp_path / "opt" / "src"
    result = bash(tmp_path, f'DRY_RUN=1; SETTINGS="{posix(tmp_path)}/none.toml"; CODE="{posix(missing)}"; '
                            'PUBLISHER=cucm-pub; PUBLISHER_GIVEN=1; python3() { echo "python3 $*"; }; '
                            'publisher; page')
    assert result.returncode == 0, result.stderr
    assert "its certificate: not checked here (without --dry-run, the code is cloned first)" in result.stdout
    assert "python3 " not in result.stdout and "would run: /usr/local/sbin/cisco-apps-update --images" in result.stdout


# ----- the applications' HTTPS markers ----------------------------------------------------------

UNSET = "RequestHeader unset X-Cisco-Pdm-Https early\n"
SETS = '<Location /pdm/>\n    RequestHeader set X-Cisco-Pdm-Https "1"\n</Location>\n'


def snippets(tmp_path: Path, files: dict[str, str]) -> Path:
    """An Apache folder whose svc.d/ and svc-ssl.d/ hold these files (paths relative to it)."""
    apache = tmp_path / "apache2"
    for folder in ("svc.d", "svc-ssl.d"):
        (apache / folder).mkdir(parents=True, exist_ok=True)
    for path, text in files.items():
        (apache / path).write_bytes(text.encode("utf-8"))
    return apache


@needs_bash
@pytest.mark.parametrize(
    "files, said",
    [
        # No application yet.
        ({}, "no snippet of"),
        # Cisco PDM's snippets: the marker removed at the top of both, set in the HTTPS one.
        ({"svc.d/cisco-pdm.conf": UNSET, "svc-ssl.d/cisco-pdm-ssl.conf": UNSET + SETS},
         "x-cisco-pdm-https: removed from clients' requests by a snippet of"),
        # A commented-out line sets nothing; an older snippet kept as .bak is not read by Apache.
        ({"svc-ssl.d/cisco-pdm-ssl.conf": '#    RequestHeader set X-Cisco-Pdm-Https "1"\n',
          "svc-ssl.d/cisco-pdm-ssl.conf.bak": SETS}, "no snippet of"),
        # Header names are not case-sensitive, and may be quoted.
        ({"svc.d/umb.conf": 'RequestHeader unset "X-Cisco-Umb-Https" early\n',
          "svc-ssl.d/umb-ssl.conf": 'requestheader unset x-cisco-umb-https EARLY\n'
                                    '<Location /umb/>\n    RequestHeader set "x-cisco-UMB-https" "1"\n</Location>\n'},
         "x-cisco-umb-https: removed"),
    ],
)
def test_the_markers_the_applications_remove_let_the_install_go_on(tmp_path, files, said):
    apache = snippets(tmp_path, files)
    result = bash(tmp_path, f'APACHE="{posix(apache)}"; SITE=svc; markers; echo went-on')
    assert result.returncode == 0, result.stderr
    assert said in result.stdout and result.stdout.splitlines()[-1] == "went-on" and not result.stderr


@needs_bash
@pytest.mark.parametrize(
    "files, missing",
    [
        # Cisco PDM's snippets before it removed its marker itself: it relied on the sites.
        ({"svc.d/cisco-pdm.conf": "", "svc-ssl.d/cisco-pdm-ssl.conf": SETS}, ("svc.d/", "svc-ssl.d/")),
        # Removed on HTTPS only: a plain HTTP request could still carry it.
        ({"svc-ssl.d/cisco-pdm-ssl.conf": UNSET + SETS}, ("svc.d/",)),
        # Without "early", the header is removed after other rules ran.
        ({"svc.d/cisco-pdm.conf": "RequestHeader unset X-Cisco-Pdm-Https\n",
          "svc-ssl.d/cisco-pdm-ssl.conf": UNSET + SETS}, ("svc.d/",)),
    ],
)
def test_a_marker_no_snippet_removes_stops_the_install(tmp_path, files, missing):
    apache = snippets(tmp_path, files)
    result = bash(tmp_path, f'APACHE="{posix(apache)}"; SITE=svc; markers; echo went-on')
    assert result.returncode == 1 and "went-on" not in result.stdout
    assert "stopped: nothing was changed" in result.stderr
    for folder in ("svc.d/", "svc-ssl.d/"):
        warned = f"no snippet of {posix(apache)}/{folder} removes it from clients' requests"
        assert (warned in result.stderr) == (folder in missing), folder
    # A dry run says it and goes on.
    result = bash(tmp_path, f'DRY_RUN=1; APACHE="{posix(apache)}"; SITE=svc; markers; echo went-on')
    assert result.returncode == 0 and "without --dry-run: it stops here" in result.stdout
    assert result.stdout.splitlines()[-1] == "went-on"


# ----- the applications' backends ----------------------------------------------------------------


def proxy(path: str, socket: str, url: str) -> str:
    """A snippet's ProxyPass line to a service's Unix socket, as the applications write them."""
    return f'ProxyPass        {path} "unix:/run/{socket}/http.sock|{url}" timeout=30 retry=0 ttl=60\n'


# The shipped snippets' style: each application's backend URL has its own host name.
OWN_NAMES = {
    "svc.d/cisco-pdm.conf": proxy("/pdm/phone/", "cisco-pdm", "http://cisco-pdm/phone/")
                            + "ProxyPassReverse /pdm/phone/ http://cisco-pdm/phone/\n",
    "svc.d/cisco-umb.conf": proxy("/umb/hook/", "cisco-umb", "http://cisco-umb/hook/")
                            + proxy("/umb/cuni", "cisco-umb", "http://cisco-umb/cuni"),
    "svc-ssl.d/cisco-pdm-ssl.conf": "ProxyPass /pdm/static/cucm/ !\n" + proxy("/pdm/", "cisco-pdm", "http://cisco-pdm/ui/"),
    "svc-ssl.d/cisco-umb-ssl.conf": proxy("/umb/", "cisco-umb", "http://cisco-umb/ui/"),
    "svc-ssl.d/cisco-prc-ssl.conf": "ProxyPass /prc/static/cucm/ !\n" + proxy("/prc/", "cisco-prc", "http://cisco-prc/ui/"),
    "svc-ssl.d/cisco-clm-ssl.conf": "ProxyPass /clm/static/cucm/ !\n" + proxy("/clm/", "cisco-clm", "http://cisco-clm/ui/"),
    "svc-ssl.d/cisco-stm-ssl.conf": "ProxyPass /stm/static/cucm/ !\n" + proxy("/stm/", "cisco-stm", "http://cisco-stm/ui/"),
}


@needs_bash
@pytest.mark.parametrize(
    "files",
    [
        # No application yet.
        {},
        # The five applications as shipped.
        OWN_NAMES,
        # One application giving the same URL twice, with its one socket.
        {"svc-ssl.d/cisco-pdm-ssl.conf": proxy("/pdm/", "cisco-pdm", "http://cisco-pdm/ui/")
                                         + proxy("/pdm/old/", "cisco-pdm", "http://cisco-pdm/ui/")},
        # Each site has its own workers: the same URL on port 80 and on 443 is not shared.
        {"svc.d/a.conf": proxy("/a/", "a", "http://localhost/ui/"),
         "svc-ssl.d/b-ssl.conf": proxy("/b/", "b", "http://localhost/ui/")},
        # A commented-out line proxies nothing; an older snippet kept as .bak is not read by Apache.
        {"svc-ssl.d/cisco-pdm-ssl.conf": proxy("/pdm/", "cisco-pdm", "http://localhost/ui/"),
         "svc-ssl.d/cisco-umb-ssl.conf": "# " + proxy("/umb/", "cisco-umb", "http://localhost/ui/"),
         "svc-ssl.d/cisco-umb-ssl.conf.bak": proxy("/umb/", "cisco-umb", "http://localhost/ui/")},
    ],
)
def test_backends_of_their_own_go_without_a_warning(tmp_path, files):
    apache = snippets(tmp_path, files)
    result = bash(tmp_path, f'APACHE="{posix(apache)}"; SITE=svc; backends; echo went-on')
    assert result.returncode == 0, result.stderr
    assert "no two snippets of a site proxy to the same backend host" in result.stdout
    assert result.stdout.splitlines()[-1] == "went-on" and not result.stderr


@needs_bash
@pytest.mark.parametrize(
    "files, shared, url",
    [
        # Cisco PDM and Cisco UMB both proxying to http://localhost/ui/ (seen on a real host).
        ({**OWN_NAMES,
          "svc-ssl.d/cisco-pdm-ssl.conf": proxy("/pdm/", "cisco-pdm", "http://localhost/ui/"),
          "svc-ssl.d/cisco-umb-ssl.conf": proxy("/umb/", "cisco-umb", "http://localhost/ui/")},
         ("svc-ssl.d/cisco-pdm-ssl.conf", "svc-ssl.d/cisco-umb-ssl.conf"), "http://localhost"),
        # On port 80; the scheme and host are compared in lower case, as Apache does; ProxyPass inside
        # a <Location> has the URL only.
        ({"svc.d/a.conf": proxy("/a/", "a", "HTTP://LocalHost/hook/"),
          "svc.d/b.conf": '<Location /b/>\n    ProxyPass "unix:/run/b/http.sock|http://localhost/hook/"\n</Location>\n'},
         ("svc.d/a.conf", "svc.d/b.conf"), "http://localhost"),
        # One URL the start of the other: Apache finds a worker by the longest prefix, so they share one
        # too; a URL in single quotes is read as well.
        ({"svc-ssl.d/a-ssl.conf": proxy("/a/", "a", "http://localhost/"),
          "svc-ssl.d/b-ssl.conf": "ProxyPass /b/ 'unix:/run/b/http.sock|http://localhost/ui/'\n"},
         ("svc-ssl.d/a-ssl.conf", "svc-ssl.d/b-ssl.conf"), "http://localhost"),
    ],
)
def test_two_snippets_with_one_backend_url_and_two_sockets_are_warned_of(tmp_path, files, shared, url):
    apache = snippets(tmp_path, files)
    first, second = (f"{posix(apache)}/{name}" for name in shared)
    for dry_run in ("0", "1"):  # a warning only, a dry run says it too
        result = bash(tmp_path, f'DRY_RUN={dry_run}; APACHE="{posix(apache)}"; SITE=svc; backends; echo went-on')
        assert result.returncode == 0 and result.stdout.splitlines()[-1] == "went-on"
        warnings = result.stderr.splitlines()
        assert warnings == [f"WARNING: {first} and {second} proxy to the same backend host, {url}, through different "
                            "sockets: one application would answer for the other"]
        assert "this install goes on" in result.stdout


# ----- the service (level 6) ----------------------------------------------------------------------


SSL_CONF = (APACHE / "cisco-apps-ssl.conf").read_text(encoding="utf-8")
UNIT = (ROOT / "deploy" / "systemd" / "cisco-apps.service").read_text(encoding="utf-8")


def test_apache_sends_the_service_the_login_page_and_its_own_pages_only():
    lines = [line.split() for line in SSL_CONF.splitlines() if line.startswith("ProxyPass")]
    # The static files come first: the first rule that matches wins.
    assert [x[1] for x in lines] == ['"/cisco-apps/cucm/"', '"/cisco-apps/index.html"', '"/cisco-apps/root.css"',
                                     '"/cisco-apps/"', '"^/$"', '"/"']
    assert [x[2] for x in lines[:3]] == ["!"] * 3 and lines[5][0] == "ProxyPassReverse"
    socket = re.search(r'^SOCKET = Path\("([^"]+)"\)', (ROOT / "src/ciscoapps/cli.py").read_text(encoding="utf-8"), re.M).group(1)
    assert lines[3][2] == f'"unix:{socket}|http://cisco-apps/cisco-apps/"' and lines[4][2] == f'"unix:{socket}|http://cisco-apps"'
    assert f"\nSOCKET={socket} " in INSTALL.read_text(encoding="utf-8")


def test_only_apache_says_a_request_came_over_https():
    for name in ("cisco-apps.conf", "cisco-apps-ssl.conf"):
        text = (APACHE / name).read_text(encoding="utf-8")
        rules = [line for line in text.splitlines() if line and not line.startswith("#")]
        assert rules[0] == "RequestHeader unset X-Cisco-Apps-Https early", name
    where = re.search(r'<LocationMatch "([^"]+)">\n[^<]*RequestHeader set X-Cisco-Apps-Https "1"', SSL_CONF).group(1)
    assert re.search(where, "/") and re.search(where, "/cisco-apps/about") and not re.search(where, "/pdm/about")


def test_the_other_applications_never_see_the_logins_cookies():
    where, rules = re.search(r'<LocationMatch "([^"]+)">\n((?:    RequestHeader edit\*.*\n)+)</LocationMatch>', SSL_CONF).groups()
    assert not re.search(where, "/") and not re.search(where, "/cisco-apps/about")
    assert re.search(where, "/pdm/about") and re.search(where, "/clm/") and re.search(where, "/index.html")
    edits = re.findall(r'Cookie "([^"]+)" ""( env=!cisco_apps_login)?', rules)
    cookies = "__Host-cisco-pdm=p; __Host-cisco-apps=a; __Host-cisco-apps-last=cisco-pdm; __Host-cisco-apps-setup=s; x=y"
    for shared, left in ((False, "__Host-cisco-pdm=p; x=y"), (True, "__Host-cisco-pdm=p; __Host-cisco-apps=a; x=y")):
        value = cookies
        for pattern, unless_shared in edits:
            if not (shared and unless_shared):
                value = re.sub(pattern, "", value)
        assert value == left


def test_the_page_of_a_service_that_does_not_run():
    page = re.search(r"ErrorDocument 503 (\S+)", SSL_CONF).group(1)
    assert f'Alias "{page}" "/var/www{page}"' in SSL_CONF and page == "/cisco-apps/index.html"


def test_the_unit_runs_the_command_where_the_installer_puts_it():
    script = INSTALL.read_text(encoding="utf-8")
    assert "\nVENV=$PREFIX/venv\n" in script and "ExecStart=/opt/cisco-apps/venv/bin/cisco-apps serve\n" in UNIT
    for line in ("User=cisco-apps", "RuntimeDirectory=cisco-apps", "RuntimeDirectoryMode=0750", "StateDirectoryMode=0700",
                 "ReadWritePaths=-/run/cisco-apps.d", "ProtectSystem=strict", "NoNewPrivileges=yes"):
        assert f"\n{line}\n" in UNIT, line
    steps = script.split("\nmain() {\n", 1)[1]
    order = [re.search(rf"^    {step}\b", steps, re.M).start()
             for step in ("system_user", "python_env", "state_dir", "page", "service", "apache", "setup_code")]
    assert order == sorted(order)


@needs_bash
def test_a_dry_run_says_what_the_service_needs(tmp_path):
    result = bash(tmp_path, f'DRY_RUN=1; CODE="{posix(ROOT)}"; getent() {{ return 2; }}; VENV="{posix(tmp_path)}/venv"; '
                            f'UNIT="{posix(tmp_path)}/cisco-apps.service"; system_user; python_env; state_dir; service; setup_code')
    assert result.returncode == 0, result.stderr
    for said in ("would run: useradd --system --user-group --home-dir /var/lib/cisco-apps --no-create-home",
                 "would run: python3 -m venv", "pip install --quiet --disable-pip-version-check --upgrade /opt/cisco-apps/src\n",
                 "would run: install -d -m 700 -o cisco-apps -g cisco-apps /var/lib/cisco-apps",
                 "would run: systemctl restart cisco-apps", "cisco-apps setup-code --if-needed"):
        assert said in result.stdout, said
    assert not (tmp_path / "cisco-apps.service").exists() and not (tmp_path / "venv").exists()


@needs_bash
def test_a_service_that_does_not_start_stops_the_install_before_apache(tmp_path):
    fakes = 'systemctl() { [ "$1" != is-active ]; }; journalctl() { echo its-last-lines; }; sleep() { :; }; unit() { :; }'
    result = bash(tmp_path, f'{fakes}; SOCKET="{posix(tmp_path)}/none.sock"; service; echo went-on')
    assert result.returncode == 1 and "its-last-lines" in result.stdout and "went-on" not in result.stdout
    assert "cisco-apps did not start" in result.stderr and "Apache was not changed" in result.stderr


@needs_bash
def test_without_a_terminal_only_cisco_apps_own_snippets_are_replaced(tmp_path):
    """The login page needs this version's snippets; the host's two sites may hold the admin's certificate."""
    dest = tmp_path / "there.conf"
    for name, default, replaced in (("cisco-apps-ssl.conf", " y", True), ("svc-ssl.conf", "", False)):
        dest.write_bytes(b"# an earlier version\n")
        result = bash(tmp_path, f'CODE="{posix(ROOT)}"; HOST=svc.example.net; SITE=svc; place {name} "{posix(dest)}"{default}')
        assert result.returncode == 0, result.stderr
        assert (dest.read_bytes() != b"# an earlier version\n") is replaced, name
    script = INSTALL.read_text(encoding="utf-8")
    assert re.findall(r"^    place (\S+) .* y$", script, re.M) == ["cisco-apps.conf", "cisco-apps-ssl.conf"]
    assert (tmp_path / "there.conf.bak").read_bytes() == b"# an earlier version\n"
