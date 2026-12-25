import asyncio
import re
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from ciscoapps.cucm.axl import AxlClient
from ciscoapps.web import cucmcheck
from tests.fakes import PUBLISHER, Service


def _live_tests_ask(monkeypatch, service):
    """The tests of settings (cucmcheck) ask the same fake CUCM."""
    def axl(*args, verify=True, **kwargs):
        return AxlClient(*args, transport=service.cucm.transport(), retry_delay=0, **kwargs)

    monkeypatch.setattr(cucmcheck, "AxlClient", axl)


@pytest.fixture
def web(tmp_path, monkeypatch):
    """The service, set up, its administrators read."""
    service = Service(tmp_path)
    _live_tests_ask(monkeypatch, service)
    asyncio.run(service.read_admins())
    service.cucm.requests.clear()
    yield service
    service.close()


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    """The service just installed: CUCM is not set up."""
    service = Service(tmp_path, setup_mode=True)
    _live_tests_ask(monkeypatch, service)
    yield service
    service.close()


def make_certificate(folder, name=PUBLISHER):
    """A self-signed certificate as CUCM's Tomcat often has, made by openssl: .pem, .cert, .key and .sha256."""
    openssl = shutil.which("openssl")
    if openssl is None:
        pytest.skip("no openssl here")
    cert, key = folder / "cert.pem", folder / "key.pem"
    made = subprocess.run([openssl, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
                           "-days", "3650", "-keyout", str(key), "-out", str(cert), "-subj", f"/O=Example/CN={name}",
                           "-addext", f"subjectAltName=DNS:{name}", "-addext", "basicConstraints=critical,CA:TRUE"],
                          capture_output=True, text=True, timeout=120)
    if made.returncode != 0:
        pytest.skip(f"openssl cannot make a certificate here: {made.stderr.strip()[:200]}")
    shown = subprocess.run([openssl, "x509", "-in", str(cert), "-noout", "-fingerprint", "-sha256"],
                           capture_output=True, text=True, timeout=60, check=True)
    sha256 = shown.stdout.strip().split("=", 1)[1]
    assert re.fullmatch(r"(?:[0-9A-F]{2}:){31}[0-9A-F]{2}", sha256)
    return SimpleNamespace(pem=cert.read_text(encoding="ascii").strip(), cert=cert, key=key, sha256=sha256)


@pytest.fixture
def certificate(tmp_path_factory):
    """certificate() makes a new one, for CUCM's publisher or another name."""
    return lambda name=PUBLISHER: make_certificate(tmp_path_factory.mktemp("cert"), name)
