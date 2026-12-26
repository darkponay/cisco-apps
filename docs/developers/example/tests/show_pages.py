"""The pages in the browser of your own computer, to write them without a server:

    python tests/show_pages.py        then open http://127.0.0.1:8089/ui/about

For development only. Somebody is always logged in, CUCM's images are missing, and the greeting is lost at the end. After
Logout, and after a change of the Python code, start it again."""

import tempfile
from datetime import UTC, datetime
from pathlib import Path

import uvicorn
from voiceapps_client import COOKIE
from voiceapps_client.testing import FakeVoiceApps

from voicehello.config import Config
from voicehello.server import State, create_app
from voicehello.store import Store
from voicehello.web.views import Views

PORT = 8089


def pages(folder: Path, site: str = f"http://127.0.0.1:{PORT}"):
    """The application, with what Apache and the login page add to each request: the header of HTTPS and the cookie."""
    fake = FakeVoiceApps("voice-hello")
    cookie = fake.log_in(previous_login=(datetime.now(UTC).isoformat(), "192.0.2.10"))
    config = Config(folder / "config.toml", folder / "show.db", "", f"{site}/ui")
    state = State(config, Store(config.database), fake.client())
    app = create_app(state, Views(state))
    added = [(b"x-voice-hello-https", b"1"), (b"cookie", f"{COOKIE}={cookie}".encode())]

    async def as_apache(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "headers": [h for h in scope["headers"] if h[0] != b"cookie"] + added}
        await app(scope, receive, send)

    return as_apache


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as name:
        uvicorn.run(pages(Path(name)), host="127.0.0.1", port=PORT)
