"""cisco-apps-update: product files and presets, the page it writes, the settings, CUCM's images, and
what it refuses."""

from __future__ import annotations

import html
import http.server
import importlib.machinery
import importlib.util
import os
import re
import shutil
import ssl
import stat
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
SHARE = ROOT / "share"


def _load():
    loader = importlib.machinery.SourceFileLoader("cisco_apps_update", str(ROOT / "bin" / "cisco-apps-update"))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    sys.modules[loader.name] = module  # dataclasses look their module up there
    loader.exec_module(module)
    return module


cau = _load()
read_product = cau.sys.modules["ciscoapps.products"].read_product

PDM_NOTICE = ("Cisco PDM gives the Cisco IP phones of this CUCM cluster their directories: a directory for each line, "
              "and additional directories. It is not a Cisco product.")
UMB_NOTICE = ("Cisco UMB delivers the voice messages of Cisco Unity Connection to the users' Stalwart mailboxes "
              "(Single Inbox), and sends the WAV files they email to voicemail as voice messages. It is not a Cisco "
              "product.")
PRC_NOTICE = ("Cisco PRC shows the screens of this CUCM cluster's Cisco IP phones and presses their keys from the web, "
              "through the phones' own XML API. It is not a Cisco product.")
CLM_NOTICE = ("Cisco CLM keeps the certificates of this collaboration environment's Cisco servers valid: it renews them with "
              "Let's Encrypt or an internal certificate authority, installs them, and puts them in service. It is not a "
              "Cisco product.")
STM_NOTICE = ("Cisco STM registers SIP trunks to telephone providers and hands each one to this CUCM cluster as a SIP trunk "
              "of its own. It is not a Cisco product.")
# What the applications' installers write: a comment, the entry is cisco-apps' preset.
PDM = "# Cisco PDM on the host's root page (cisco-apps' preset). Written by Cisco PDM's deploy/install.sh.\n"
UMB = "# Cisco UMB on the host's root page (cisco-apps' preset). Written by Cisco UMB's deploy/install.sh.\n"
GIF = b"GIF89a" + b"\x00" * 20
JPG = b"\xff\xd8\xff" + b"\x00" * 20
ICO = b"\x00\x00\x01\x00" + b"\x00" * 20
SHA = ":".join(["AB"] * 32)


@pytest.fixture
def dirs(tmp_path):
    apps = tmp_path / "cisco-apps.d"
    page = tmp_path / "page"
    apps.mkdir()
    page.mkdir()
    return apps, page


def run(apps, page, check=False, **kwargs):
    out, warnings = [], []
    code = cau.update(apps, page, SHARE, check, out=out.append, warn=warnings.append, **kwargs)
    return code, out, warnings


def settings_file(tmp_path, text='host = "svc.example.net"\npublisher = "cucm-pub.example.net"\n'):
    path = tmp_path / "cisco-apps.toml"
    path.write_text(text, encoding="utf-8")
    return path


def body_of(page):
    return (page / "index.html").read_text(encoding="utf-8").split("-->\n", 1)[1]  # after the comment


def cucm(asked, broken=(), down=(), bodies=None):
    """A fake CUCM publisher for fetch_images: its public files, port 443 for the logo only."""
    def get(port, path):
        asked.append((port, path))
        if port in down:
            raise ConnectionRefusedError(111, "Connection refused")
        name = path.rsplit("/", 1)[-1]
        if (name == "ciscologo.gif") != (port == 443):
            raise cau.FetchError("CUCM answered HTTP 404")
        if name in broken:
            return b"<html>error</html>"
        if bodies and name in bodies:
            return bodies[name]
        return JPG if name.endswith(".jpg") else ICO if name.endswith(".ico") else GIF
    return get


# ----- the page and the product files ------------------------------------------------------------


def test_one_application_is_listed_from_its_preset(dirs):
    """Cisco PDM's installer writes a comment only: its name, link, order and notice are cisco-apps' preset."""
    apps, page = dirs
    (apps / "cisco-pdm.toml").write_text(PDM, encoding="utf-8")
    code, out, warnings = run(apps, page)
    assert code == 0 and warnings == []
    assert body_of(page) == f"""\
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="refresh" content="5">
<link rel="stylesheet" href="/cisco-apps/root.css">
</head>
<body class="root">
<div class="root-logo"><div class="root-logo-empty"></div></div>
<div class="root-content">
  <div class="root-content-header">Installed Applications</div>
  <p>The login page of this server does not answer: its service, cisco-apps, is not running (on the server: systemctl status cisco-apps). If it is being upgraded, this page opens the login page by itself in a moment. The applications below may be running.</p>
  <ul>
    <li><a href="/pdm/about">Cisco Phone Directories Manager</a></li>
  </ul>
  <p></p>
</div>
<div class="root-content">
  <div class="root-content-header">Notice</div>
  <p>{PDM_NOTICE}</p>
  <p>The Cisco images on these pages come from the CUCM publisher&#x27;s own theme files.</p>
</div>
</body>
</html>
"""
    assert out == ["the page lists 1 application(s): Cisco Phone Directories Manager", f"written: {page / 'index.html'}"]


def test_the_presets_are_the_five_applications():
    presets = {p.name: p for p in (SHARE / "products").iterdir()}
    assert sorted(presets) == ["cisco-clm.toml", "cisco-pdm.toml", "cisco-prc.toml", "cisco-stm.toml", "cisco-umb.toml"]
    pdm, _ = read_product(presets["cisco-pdm.toml"])
    umb, _ = read_product(presets["cisco-umb.toml"])
    prc, _ = read_product(presets["cisco-prc.toml"])
    clm, _ = read_product(presets["cisco-clm.toml"])
    stm, warnings = read_product(presets["cisco-stm.toml"])
    assert pdm == cau.Product("cisco-pdm", "Cisco Phone Directories Manager", "/pdm/about", 10, PDM_NOTICE, cucm_password=True)
    assert umb == cau.Product("cisco-umb", "Cisco Unified Messaging Bridge", "/umb/about", 20, UMB_NOTICE)
    assert prc == cau.Product("cisco-prc", "Cisco Phone Remote Control", "/prc/about", 30, PRC_NOTICE, cucm_password=True)
    assert clm == cau.Product("cisco-clm", "Cisco Certificate Lifecycle Manager", "/clm/about", 40, CLM_NOTICE,
                              cucm_certificate=True)
    assert stm == cau.Product("cisco-stm", "Cisco SIP Trunk Manager", "/stm/about", 50, STM_NOTICE)
    assert warnings == []


def test_cisco_prcs_product_file_needs_no_key(dirs):
    """Cisco PRC's installer writes a comment only (level 2): the preset gives everything."""
    apps, page = dirs
    (apps / "cisco-prc.toml").write_text("# Cisco PRC on the host's root page (cisco-apps' preset). Written by "
                                         "Cisco PRC's deploy/install.sh.\n", encoding="utf-8")
    (apps / "cisco-pdm.toml").write_text(PDM, encoding="utf-8")
    (apps / "cisco-umb.toml").write_text(UMB, encoding="utf-8")
    code, _, warnings = run(apps, page)
    body = body_of(page)
    links = [line.strip() for line in body.splitlines() if line.strip().startswith("<li>")]
    assert code == 0 and warnings == []
    assert links == ['<li><a href="/pdm/about">Cisco Phone Directories Manager</a></li>',
                     '<li><a href="/umb/about">Cisco Unified Messaging Bridge</a></li>',
                     '<li><a href="/prc/about">Cisco Phone Remote Control</a></li>']
    assert f"<p>{html.escape(PRC_NOTICE)}</p>" in body


def test_cisco_clms_product_file_needs_no_key(dirs):
    """Cisco CLM's installer writes a comment only (level 4), as Cisco PRC's."""
    apps, page = dirs
    (apps / "cisco-clm.toml").write_text("# Cisco CLM on the host's root page (cisco-apps' preset). Written by "
                                         "Cisco CLM's deploy/install.sh.\n", encoding="utf-8")
    code, _, warnings = run(apps, page)
    assert code == 0 and warnings == []
    assert '<li><a href="/clm/about">Cisco Certificate Lifecycle Manager</a></li>' in body_of(page)
    assert f"<p>{html.escape(CLM_NOTICE)}</p>" in body_of(page)


def test_a_key_of_the_product_file_wins_over_the_preset(dirs):
    apps, page = dirs
    (apps / "cisco-pdm.toml").write_text(PDM + 'url = "/directories/about"\norder = 30\n', encoding="utf-8")
    (apps / "cisco-umb.toml").write_text(UMB, encoding="utf-8")
    code, _, warnings = run(apps, page)
    body = body_of(page)
    links = [line.strip() for line in body.splitlines() if line.strip().startswith("<li>")]
    assert code == 0 and warnings == []
    assert links == ['<li><a href="/umb/about">Cisco Unified Messaging Bridge</a></li>',
                     '<li><a href="/directories/about">Cisco Phone Directories Manager</a></li>']
    assert f"<p>{PDM_NOTICE}</p>" in body  # the preset's notice, kept


def test_without_its_product_file_a_preset_is_not_listed(dirs):
    apps, page = dirs
    (apps / "cisco-umb.toml").write_text(UMB, encoding="utf-8")
    run(apps, page)
    assert "Cisco Phone Directories Manager" not in body_of(page)  # Cisco PDM is not installed


def test_order_then_name(dirs):
    apps, page = dirs
    (apps / "cisco-umb.toml").write_text(UMB, encoding="utf-8")
    (apps / "cisco-pdm.toml").write_text(PDM, encoding="utf-8")
    (apps / "zeta.toml").write_text('name = "Alpha"\nurl = "/zeta/"\norder = 20\n', encoding="utf-8")
    code, _, _ = run(apps, page)
    body = body_of(page)
    links = [line.strip() for line in body.splitlines() if line.strip().startswith("<li>")]
    assert links == [
        '<li><a href="/pdm/about">Cisco Phone Directories Manager</a></li>',
        '<li><a href="/zeta/">Alpha</a></li>',  # order 20, "Alpha" before "Cisco Unified..."
        '<li><a href="/umb/about">Cisco Unified Messaging Bridge</a></li>',
    ]
    assert body.count("<p>Cisco") == 2 and "Alpha" not in body.split("Notice")[1]  # no notice, no paragraph


def test_texts_and_addresses_are_escaped(dirs):
    apps, page = dirs
    (apps / "evil.toml").write_text(
        'name = "<script>alert(1)</script> & \\"Co\\""\nurl = "/x?a=1&b=2"\nnotice = "<b>bold</b>"\n',
        encoding="utf-8",
    )
    run(apps, page)
    body = body_of(page)
    assert "<script>" not in body and "<b>" not in body
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; &quot;Co&quot;" in body
    assert 'href="/x?a=1&amp;b=2"' in body


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "http://example.net/",
        "//example.net/",
        "/\\example.net/",
        "pdm/about",
        "/pdm about",
        '/pdm"onmouseover="x',
        "/pdm<x>",
        "",
        "/" + "a" * 301,
    ],
)
def test_url_must_be_a_path_of_this_host(dirs, url):
    apps, page = dirs
    (apps / "bad.toml").write_text(f"name = 'Bad'\nurl = '{url}'\n", encoding="utf-8")  # TOML literal strings
    (apps / "cisco-pdm.toml").write_text(PDM, encoding="utf-8")
    code, out, warnings = run(apps, page)
    assert code == 0  # one bad file never takes the page away
    assert len(warnings) == 1 and "bad.toml is left out" in warnings[0]
    assert "Bad" not in body_of(page)


@pytest.mark.parametrize(
    "name, content, reason",
    [
        ("Cisco-PDM.toml", PDM, "lower case"),
        ("broken.toml", "name = ", "not valid TOML"),
        ("noname.toml", 'url = "/x"\n', "name is missing"),
        ("nourl.toml", 'name = "X"\n', "url is missing"),
        ("order.toml", 'name = "X"\nurl = "/x"\norder = "1"\n', "order must be"),
        ("bool.toml", 'name = "X"\nurl = "/x"\norder = true\n', "order must be"),
        ("ctrl.toml", 'name = "X\\ny"\nurl = "/x"\n', "control character"),
        ("long.toml", f'name = "{"x" * 101}"\nurl = "/x"\n', "longer than 100"),
        ("cisco-pdm.toml", 'url = "https://cdn.example.net/"\n', "url must be"),  # an override is checked too
    ],
)
def test_unusable_files_are_left_out(dirs, name, content, reason):
    apps, page = dirs
    (apps / name).write_text(content, encoding="utf-8")
    code, out, warnings = run(apps, page)
    assert code == 0
    assert len(warnings) == 1 and reason in warnings[0], warnings
    assert out[0] == "the page lists 0 application(s): none"


def test_unknown_keys_warn_but_count(dirs):
    """logo and favicon are no longer product files' keys: CUCM's images are cisco-apps' own."""
    apps, page = dirs
    (apps / "cisco-pdm.toml").write_text(PDM + 'colour = "red"\nlogo = "/pdm/static/cucm/ciscologo.gif"\n',
                                         encoding="utf-8")
    code, out, warnings = run(apps, page)
    assert code == 0 and warnings == [f"{apps / 'cisco-pdm.toml'}: unknown key 'colour' is ignored",
                                      f"{apps / 'cisco-pdm.toml'}: unknown key 'logo' is ignored"]
    assert "1 application(s)" in out[0] and "/pdm/static/" not in body_of(page)


def test_other_files_are_ignored(dirs):
    apps, page = dirs
    (apps / "cisco-pdm.toml").write_text(PDM, encoding="utf-8")
    (apps / ".cisco-pdm.toml.swp").write_text("junk", encoding="utf-8")
    (apps / "cisco-pdm.toml.dpkg-old").write_text("junk", encoding="utf-8")
    (apps / "README").write_text("junk", encoding="utf-8")
    code, out, warnings = run(apps, page)
    assert code == 0 and warnings == [] and "1 application(s)" in out[0]


def test_no_application_no_logo(dirs):
    apps, page = dirs
    code, out, warnings = run(apps, page)
    body = body_of(page)
    assert code == 0 and warnings == []
    assert '<div class="root-logo"><div class="root-logo-empty"></div></div>' in body
    assert "<img" not in body and 'rel="icon"' not in body
    assert "<ul>\n  </ul>" in body


def test_missing_apps_folder_warns(tmp_path):
    page = tmp_path / "page"
    page.mkdir()
    code, out, warnings = run(tmp_path / "nowhere", page)
    assert code == 0 and "is not there" in warnings[0]


def test_check_writes_nothing(dirs):
    apps, page = dirs
    (apps / "cisco-pdm.toml").write_text(PDM, encoding="utf-8")
    code, out, _ = run(apps, page, check=True)
    assert code == 0 and out == ["the page would list 1 application(s): Cisco Phone Directories Manager",
                                 "the shared login: no application uses it yet"]
    assert list(page.iterdir()) == []


def test_missing_page_folder_fails(tmp_path, capsys):
    apps = tmp_path / "apps"
    apps.mkdir()
    code, _, _ = run(apps, tmp_path / "nowhere")
    assert code == 1 and "is not there" in capsys.readouterr().err


def test_writes_whole_files_readable_by_apache(dirs):
    apps, page = dirs
    (apps / "cisco-pdm.toml").write_text(PDM, encoding="utf-8")
    run(apps, page)
    run(apps, page)  # again: replaces, leaves nothing behind
    names = sorted(p.name for p in page.iterdir())
    assert names == [".lock", "index.html", "root.css"]
    assert (page / "root.css").read_bytes() == (SHARE / "root.css").read_bytes()
    if os.name == "posix":
        for name in ("index.html", "root.css"):
            assert stat.S_IMODE((page / name).stat().st_mode) == 0o644


def test_page_needs_no_inline_style_or_script():
    """The page's CSP (deploy/apache/cisco-apps-ssl.conf) allows no inline style and no script."""
    markup = (SHARE / "index.html").read_text(encoding="utf-8").split("-->", 1)[1]
    for forbidden in ("<style", "style=", "<script", "javascript:"):
        assert forbidden not in markup
    assert not re.search(r"\son[a-z]+=", markup)  # no event handler attribute


# ----- the settings: the host's name and sites, the CUCM publisher ------------------------------


def test_site_and_host_come_from_the_settings(tmp_path, capsys):
    path = settings_file(tmp_path)
    assert cau.main(["--site", "--settings", str(path)]) == 0 and capsys.readouterr().out == "svc\n"
    assert cau.main(["--host", "--settings", str(path)]) == 0 and capsys.readouterr().out == "svc.example.net\n"
    assert cau.main(["--site", "--settings", str(tmp_path / "nowhere.toml")]) == 1
    assert "cisco-apps is not installed" in capsys.readouterr().err


@pytest.mark.parametrize(
    "text, reason",
    [
        ("", "host is missing"),
        ('host = "svc"\n', "host is not valid"),  # one label: phones and browsers need a full name
        ('host = "SVC.example.net"\n', "host is not valid"),
        ('host = "svc.example.net"\npublisher = "cucm pub"\n', "publisher is not valid"),
        ('host = "svc.example.net"\npublisher = "c"\npublisher_sha256 = "ab:cd"\n', "publisher_sha256 is not valid"),
        (f'host = "svc.example.net"\npublisher_sha256 = "{SHA}"\n', "without a publisher"),
        ('host = "svc.example.net"\npublisher = 1\n', "publisher is not valid"),
        ("host = ", "not valid TOML"),
    ],
)
def test_unusable_settings_are_refused(tmp_path, text, reason):
    with pytest.raises(cau.SettingsError, match=reason):
        cau.read_settings(settings_file(tmp_path, text))


def test_settings_accept_a_one_label_publisher_an_ipv4_address_and_a_pin(tmp_path):
    for publisher in ("cucm-pub", "192.0.2.10", "cucm-pub.example.net"):
        text = f'host = "svc.example.net"\npublisher = "{publisher}"\npublisher_sha256 = "{SHA}"\n'
        assert cau.read_settings(settings_file(tmp_path, text)) == cau.Settings("svc.example.net", publisher, SHA)


# ----- CUCM's images ------------------------------------------------------------------------------


def test_the_images_are_the_ones_the_applications_pages_use():
    assert len(cau.CUCM_IMAGES) == 26
    assert sum(path.startswith("/ccmadmin/themes/VtgBlaf/") for path in cau.CUCM_IMAGES.values()) == 22
    assert cau.CUCM_IMAGES["masthead.jpg"] == "/ccmadmin/images/masthead.jpg"
    assert cau.CUCM_IMAGES["favicon.ico"] == "/favicon.ico" and cau.CUCM_IMAGES["ciscologo.gif"] == "/ciscologo.gif"
    assert cau.ROOT_IMAGES == {"ciscologo.gif"}
    assert all(name == path.rsplit("/", 1)[1] for name, path in cau.CUCM_IMAGES.items())


def test_an_update_fetches_the_missing_images_then_shows_the_logo(dirs, tmp_path):
    apps, page = dirs
    (apps / "cisco-pdm.toml").write_text(PDM, encoding="utf-8")
    asked = []
    code, out, warnings = run(apps, page, settings_path=settings_file(tmp_path), get=cucm(asked))
    assert code == 0 and warnings == []
    folder = page / "cucm"
    assert sorted(p.name for p in folder.iterdir()) == sorted(cau.CUCM_IMAGES)
    assert (folder / "ciscologo.gif").read_bytes() == GIF and (folder / "masthead.jpg").read_bytes() == JPG
    assert asked[0] == (443, "/ciscologo.gif") and sorted(asked[1:]) == sorted(
        (8443, path) for name, path in cau.CUCM_IMAGES.items() if name != "ciscologo.gif")
    body = body_of(page)
    assert '<link rel="icon" href="/cisco-apps/cucm/favicon.ico">\n</head>' in body
    assert '<div class="root-logo"><img src="/cisco-apps/cucm/ciscologo.gif" alt="Cisco Systems logo"></div>' in body
    assert out[1] == f"CUCM images: all 26 in {folder} (from cucm-pub.example.net)"
    if os.name == "posix":
        assert stat.S_IMODE((folder / "Save24.gif").stat().st_mode) == 0o644
    asked.clear()
    assert run(apps, page, settings_path=settings_file(tmp_path), get=cucm(asked))[0] == 0
    assert asked == []  # all there: CUCM is not asked again


def test_images_all_fetches_them_again(dirs, tmp_path):
    apps, page = dirs
    path = settings_file(tmp_path)
    run(apps, page, settings_path=path, get=cucm([]))
    asked = []
    code, _, _ = run(apps, page, settings_path=path, images="all", get=cucm(asked, bodies={"Save24.gif": b"GIF87a!"}))
    assert code == 0 and len(asked) == 26 and (page / "cucm" / "Save24.gif").read_bytes() == b"GIF87a!"


def test_an_image_that_is_not_one_is_left_out_and_the_others_kept(dirs, tmp_path):
    apps, page = dirs
    big = b"GIF89a" + b"\x00" * cau.MAX_BYTES
    code, out, warnings = run(apps, page, settings_path=settings_file(tmp_path),
                              get=cucm([], broken={"Save24.gif"}, bodies={"masthead.jpg": GIF, "New24.gif": big}))
    assert code == 0  # the page is written all the same
    assert sorted(warnings) == sorted([
        "CUCM image masthead.jpg (https://cucm-pub.example.net:8443/ccmadmin/images/masthead.jpg) is left out: "
        "not an image of its type",
        "CUCM image New24.gif (https://cucm-pub.example.net:8443/ccmadmin/themes/VtgBlaf/New24.gif) is left out: "
        "larger than 128 KB",
        "CUCM image Save24.gif (https://cucm-pub.example.net:8443/ccmadmin/themes/VtgBlaf/Save24.gif) is left out: "
        "not an image of its type",
    ])
    assert cau.missing_images(page / "cucm") == ["Save24.gif", "New24.gif", "masthead.jpg"]  # in CUCM_IMAGES' order
    assert out[1].startswith(f"CUCM images: 23 of 26 in {page / 'cucm'} (from cucm-pub.example.net); missing: ")
    assert run(apps, page, settings_path=settings_file(tmp_path), images="all", get=cucm([], broken={"Save24.gif"}))[0] == 1


def test_cucm_out_of_reach_costs_one_try_per_port_and_keeps_the_page(dirs, tmp_path):
    apps, page = dirs
    (apps / "cisco-pdm.toml").write_text(PDM, encoding="utf-8")
    asked = []
    code, out, warnings = run(apps, page, settings_path=settings_file(tmp_path), get=cucm(asked, down={8443}))
    assert code == 0
    assert asked == [(443, "/ciscologo.gif"), (8443, "/ccmadmin/themes/VtgBlaf/HeaderBegLTR.gif")]  # then it stops
    assert warnings == ["CUCM's images on https://cucm-pub.example.net:8443 cannot be fetched: "
                        "[Errno 111] Connection refused"]
    assert "Cisco Phone Directories Manager" in body_of(page) and 'src="/cisco-apps/cucm/ciscologo.gif"' in body_of(page)
    assert 'rel="icon"' not in body_of(page)  # its favicon was not fetched


def test_without_a_publisher_nothing_is_fetched(dirs, tmp_path):
    apps, page = dirs
    asked = []
    path = settings_file(tmp_path, 'host = "svc.example.net"\n')
    code, out, warnings = run(apps, page, settings_path=path, get=cucm(asked))
    assert code == 0 and asked == [] and warnings == []
    assert out[1] == f"CUCM images: 0 of 26 in {page / 'cucm'} (no CUCM publisher set); missing: " + ", ".join(cau.CUCM_IMAGES)
    code, _, warnings = run(apps, page, settings_path=path, images="all", get=cucm(asked))
    assert code == 1 and warnings == ["no CUCM publisher is set: run cisco-apps' deploy/install.sh to set one"]


def test_unusable_settings_still_give_the_page(dirs, tmp_path):
    apps, page = dirs
    (apps / "cisco-pdm.toml").write_text(PDM, encoding="utf-8")
    code, out, warnings = run(apps, page, settings_path=tmp_path / "nowhere.toml", get=cucm([]))
    assert code == 0 and "Cisco Phone Directories Manager" in body_of(page)
    assert len(warnings) == 1 and "cisco-apps is not installed" in warnings[0] and "no CUCM image is fetched" in warnings[0]


def test_check_says_which_images_are_missing_and_fetches_nothing(dirs, tmp_path):
    apps, page = dirs
    asked = []
    code, out, _ = run(apps, page, check=True, settings_path=settings_file(tmp_path), get=cucm(asked))
    assert code == 0 and asked == [] and list(page.iterdir()) == []
    assert out[2].startswith(f"CUCM images: 0 of 26 in {page / 'cucm'} (from cucm-pub.example.net); missing: ")


# ----- CUCM's certificate: the system's authorities, or the fingerprint the admin accepted ---------


@pytest.fixture(scope="module")
def tls_cucm(tmp_path_factory):
    """A local HTTPS server with a self-signed certificate for 127.0.0.1, serving one theme file."""
    openssl = shutil.which("openssl")
    if openssl is None:
        pytest.skip("no openssl here")
    folder = tmp_path_factory.mktemp("cucm")
    cert, key = folder / "cert.pem", folder / "key.pem"
    made = subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-keyout", str(key),
                           "-out", str(cert), "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1"],
                          capture_output=True, text=True, timeout=120)
    if made.returncode != 0:
        pytest.skip(f"openssl cannot make a certificate here: {made.stderr.strip()[:200]}")

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = GIF if self.path == "/ccmadmin/themes/VtgBlaf/Save24.gif" else b"<html>not found</html>"
            self.send_response(200 if body == GIF else 404)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    der = ssl.PEM_cert_to_DER_cert(cert.read_text(encoding="ascii"))
    yield server.server_address[1], str(cert), cau.fingerprint(der)
    server.shutdown()


def test_probe_says_whether_the_system_trusts_cucm_and_gives_its_fingerprint(tls_cucm):
    port, cafile, sha = tls_cucm
    assert re.fullmatch(cau.sys.modules["ciscoapps.host"].SHA256_RE, sha)
    trusted, seen, why = cau.probe("127.0.0.1", port, cafile=cafile)
    assert (trusted, seen, why) == (True, sha, "")
    trusted, seen, why = cau.probe("127.0.0.1", port)  # the system's authorities do not know it
    assert not trusted and seen == sha and why


def test_a_pinned_certificate_is_the_only_one_accepted(tls_cucm):
    port, cafile, sha = tls_cucm
    path = "/ccmadmin/themes/VtgBlaf/Save24.gif"
    assert cau.Publisher(cau.Settings("svc.example.net", "127.0.0.1", sha)).get(port, path) == GIF
    with pytest.raises(cau.PinError, match="not the one accepted"):
        cau.Publisher(cau.Settings("svc.example.net", "127.0.0.1", SHA)).get(port, path)
    with pytest.raises(ssl.SSLCertVerificationError):  # no pin: the system's authorities only
        cau.Publisher(cau.Settings("svc.example.net", "127.0.0.1")).get(port, path)
    assert cau.Publisher(cau.Settings("svc.example.net", "127.0.0.1"), cafile=cafile).get(port, path) == GIF
    with pytest.raises(cau.FetchError, match="HTTP 404"):
        cau.Publisher(cau.Settings("svc.example.net", "127.0.0.1", sha)).get(port, "/nothing.gif")


def test_a_certificate_that_changed_stops_the_fetch_and_says_what_to_do(dirs, tmp_path):
    apps, page = dirs

    def get(port, path):
        raise cau.PinError("its certificate is not the one accepted (it presents SHA-256 ...)")

    code, _, warnings = run(apps, page, settings_path=settings_file(tmp_path), get=get)
    assert code == 0 and len(warnings) == 4  # each port: why, and what to do
    assert warnings[1] == "run cisco-apps' deploy/install.sh again: it shows CUCM's certificate, to accept it"


# ----- the command line ---------------------------------------------------------------------------


def test_version(capsys):
    assert cau.main(["--version"]) == 0
    assert capsys.readouterr().out == f"cisco-apps {cau.VERSION} (level {cau.LEVEL})\n"


def test_require_level(capsys):
    """Applications' installers stop unless cisco-apps gives the level they need."""
    assert (cau.VERSION, cau.LEVEL) == ("1.2.0", 7)  # the applications that use the shared login require 7
    for level in ("0", "1", "2", "3", "4", "5", "6", "7"):
        assert cau.main(["--require", level]) == 0, level
    assert capsys.readouterr().err == ""
    assert cau.main(["--require", "8"]) == 1
    assert "this cisco-apps gives level 7, level 8 is needed: update cisco-apps" in capsys.readouterr().err


def test_the_readme_gives_this_version_and_level():
    """The applications' installers and READMEs go by the README's levels: it names this one."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"cisco-apps-update --version     # cisco-apps {cau.VERSION} (level {cau.LEVEL})\n" in readme
    assert re.search(rf"^\*\*Level {cau.LEVEL}\*\* \(cisco-apps [0-9.]+\): level {cau.LEVEL - 1},", readme, re.M)
    assert f"\n**Level {cau.LEVEL + 1}**" not in readme
    assert f"> Status: cisco-apps {cau.VERSION} " in readme and f"Its level is still {cau.LEVEL}," in readme
    assert "git clone https://github.com/darkponay/cisco-apps.git /opt/cisco-apps/src\n" in readme


def test_the_readme_gives_the_link_of_every_application():
    """The administrator copies it: the pages list no application."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    table = readme.split("\n## The applications\n", 1)[1].split("\n**On the pages**", 1)[0]
    products = cau.read_products(SHARE / "products", pytest.fail)
    assert len(products) == 5
    for product in products:
        assert f"| {product.name} | `https://github.com/darkponay/{product.key}` |\n" in table
    assert "| Cisco Apps | `https://github.com/darkponay/cisco-apps` |\n" in table


def test_require_writes_nothing(dirs):
    apps, page = dirs
    (apps / "cisco-pdm.toml").write_text(PDM, encoding="utf-8")
    assert cau.main(["--require", "1", "--apps", str(apps), "--page", str(page)]) == 0
    assert list(page.iterdir()) == []


def test_main_check(dirs, tmp_path, capsys):
    apps, page = dirs
    (apps / "cisco-umb.toml").write_text(UMB, encoding="utf-8")
    path = settings_file(tmp_path, 'host = "svc.example.net"\n')
    assert cau.main(["--check", "--apps", str(apps), "--page", str(page), "--settings", str(path)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "the page would list 1 application(s): Cisco Unified Messaging Bridge"
    assert out[2].startswith("CUCM images: 0 of 26")


def test_probe_refuses_what_is_not_a_host_name(capsys):
    assert cau.main(["--probe", "cucm pub"]) == 2 and "not a host name" in capsys.readouterr().err


# ----- the applications' private sockets --------------------------------------------------------------


def sockets(tmp_path, products, groups, code=0):
    """write_sockets with these product files' texts and system users (user: its group)."""
    apps = tmp_path / "apps"
    apps.mkdir(exist_ok=True)
    for path in apps.iterdir():
        path.unlink()
    for key, text in products.items():
        (apps / f"{key}.toml").write_text(text, encoding="utf-8")
    ran, warnings = [], []

    def tool(command, check):
        ran.append(command)
        return SimpleNamespace(returncode=code)

    keys = cau.write_sockets(cau.read_products(apps, warnings.append, SHARE / "products"), warnings.append,
                             tmp_path / "tmpfiles.d" / "cisco-apps.conf", tmp_path / "run", group_of=groups.get, run=tool)
    return keys, ran, warnings


def test_an_application_with_the_shared_login_gets_a_folder_only_it_enters(tmp_path):
    groups = {"cisco-apps": "cisco-apps", "cisco-clm": "cisco-clm", "cisco-pdm": "cisco-pdm"}
    keys, ran, warnings = sockets(tmp_path, {"cisco-clm": "shared_login = true\n", "cisco-pdm": PDM}, groups)
    conf = tmp_path / "tmpfiles.d" / "cisco-apps.conf"
    folder = tmp_path / "run"
    assert keys == ["cisco-clm"] and warnings == [] and ran == [["systemd-tmpfiles", "--create", str(conf)]]
    assert conf.read_text(encoding="utf-8").splitlines()[1:] == [
        f"d {folder} 0755 root root -", f"d {folder / 'cisco-clm'} 0750 cisco-apps cisco-clm -"]


def test_the_folder_of_an_application_removed_goes(tmp_path):
    for key in ("cisco-clm", "cisco-gone", "cisco-other"):
        (tmp_path / "run" / key).mkdir(parents=True)
        (tmp_path / "run" / key / "apps.sock").touch()
    (tmp_path / "run" / "cisco-other" / "kept").touch()  # not ours: never deleted
    groups = {"cisco-apps": "cisco-apps", "cisco-clm": "cisco-clm"}
    _, _, warnings = sockets(tmp_path, {"cisco-clm": "shared_login = true\n"}, groups)
    assert sorted(p.name for p in (tmp_path / "run").iterdir()) == ["cisco-clm", "cisco-other"]
    assert (tmp_path / "run" / "cisco-clm" / "apps.sock").exists() and (tmp_path / "run" / "cisco-other" / "kept").exists()
    assert len(warnings) == 1 and "cisco-other" in warnings[0]


def test_what_prevents_the_shared_login_is_said(tmp_path):
    clm = {"cisco-clm": "shared_login = true\n"}
    keys, ran, warnings = sockets(tmp_path, clm, {})
    assert keys == [] and ran == [] and "no system user cisco-apps" in warnings[0]
    keys, _, warnings = sockets(tmp_path, clm, {"cisco-apps": "cisco-apps"})
    assert keys == [] and "there is no system user cisco-clm" in warnings[0]
    _, _, warnings = sockets(tmp_path, clm, {"cisco-apps": "cisco-apps", "cisco-clm": "cisco-clm"}, code=1)
    assert "cannot use the shared login before the next start" in warnings[0]


def test_an_update_writes_the_sockets_and_says_so(dirs):
    apps, page = dirs
    code, out, _ = run(apps, page, sockets=lambda products, warn: ["cisco-clm", "cisco-pdm"])
    assert code == 0 and "the shared login: cisco-clm, cisco-pdm" in out


def test_the_images_the_pages_use_are_fetched():
    used = set()
    for folder in ("templates", "static"):
        for path in (ROOT / "src" / "ciscoapps" / "web" / folder).rglob("*.*"):
            used |= set(re.findall(r"cucm/([A-Za-z0-9_-]+\.[a-z]+)", path.read_text(encoding="utf-8")))
    assert len(used) > 15 and used <= set(cau.CUCM_IMAGES)
