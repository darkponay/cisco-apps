"""The service: the pages, GET /health, and the settings that Cisco Apps shares."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from typing import TYPE_CHECKING

from ciscoapps_client import CiscoApps, Settings
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from ciscohello.config import Config
from ciscohello.store import Store

if TYPE_CHECKING:
    from ciscohello.web.views import Views

APP = "cisco-hello"  # the application's name for Cisco Apps: its product file, its system user, its service
log = logging.getLogger(__name__)


class State:
    """What the pages and the service use."""

    def __init__(self, config: Config, store: Store, apps: CiscoApps) -> None:
        self.config = config
        self.store = store
        self.apps = apps  # the common login, and CUCM's settings
        self.settings = Settings()  # CUCM's address, certificate... as Cisco Apps last gave them; empty at the start

    async def take_settings(self, settings: Settings) -> None:
        """Cisco Apps' settings: once at the start, then each time an administrator changes them."""
        self.settings = settings
        log.info("Cisco Apps' settings: CUCM publisher %s", settings.publisher or "not set up yet")

    def health(self) -> dict[str, object]:
        """What cisco-apps-install and an administrator read. Only what is known already: it must answer at once, also
        when Cisco Apps or CUCM do not."""
        said = {None: "not asked yet", True: "answers", False: "does not answer"}[self.apps.answering]
        return {"ready": self.apps.answering is True, "login (cisco-apps)": said}


def create_app(state: State, views: Views) -> Starlette:
    async def health(request: Request) -> JSONResponse:
        said = state.health()
        return JSONResponse(said, status_code=200 if said["ready"] else 503)

    @asynccontextmanager
    async def lifespan(app: Starlette):
        """Beside the pages, as long as the service runs: Cisco Apps' settings are followed."""
        task = asyncio.create_task(state.apps.watch(state.take_settings))
        yield
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        await state.apps.aclose()

    # http_error: Starlette's own answers (404, 405...) carry the pages' security headers too.
    app = Starlette(routes=[*views.routes(), Route("/health", health)], lifespan=lifespan,
                    exception_handlers={HTTPException: views.http_error, Exception: views.server_error})
    app.router.redirect_slashes = False  # such a redirect would name the backend, http://cisco-hello/, to the browser
    return app
