"""Whose session is this, and may it use this application? The one answer, for Voice Apps' own pages (views.py) and for
the applications (private.py).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from voiceapps.cucm import soap
from voiceapps.cucm.admins import STALE
from voiceapps.products import OWN, Product

if TYPE_CHECKING:
    from voiceapps.server import State
    from voiceapps.web.sessions import Session

log = logging.getLogger(__name__)

OWN_PAGES = Product(key=OWN, name="Voice Apps Administration", url="/voice-apps/about", shared_login=True,
                    notice="Voice Apps gives the applications of this server one login and one CUCM configuration, "
                           "and installs them.")

CCMADMIN = "ccmadmin"  # Cisco Unified CM Administration, in the Navigation menu
CCMADMIN_NAME = "Cisco Unified CM Administration"

RIGHTS_UNKNOWN = ("The rights cannot be checked: the list of administrators could not be read from CUCM for 15 "
                  "minutes. Try again later.")


@dataclass(frozen=True)
class Refused:
    """No access: where to send the browser (`login`), or what to say when nobody's rights can be checked (`text`)."""

    login: str = ""
    text: str = ""


def login_path(app: str, why: str = "") -> str:
    """The login page's path with this application chosen. `why`: "expired" (the session's time is over) or "ended"
    (the account is no longer an administrator)."""
    return "/?" + urlencode({"app": app, **({why: "1"} if why else {})})


def navigation(state: State) -> tuple[Product, ...]:
    """What the Navigation menu lists on this host: the installed applications, then Voice Apps' own pages."""
    return (*state.installed.products(), OWN_PAGES)


def ccmadmin_url(state: State) -> str:
    """Cisco Unified CM Administration's address ("" until CUCM is set up)."""
    publisher = state.cfg.cucm.publisher
    return f"https://{soap.url_host(publisher)}:8443/ccmadmin/" if publisher else ""


def menu(state: State) -> list[dict[str, str]]:
    """The whole Navigation menu, the same on the login page and in every application: the installed applications, Voice
    Apps' own pages, then CUCM's."""
    entries = [{"key": p.key, "name": p.name, "url": p.url} for p in navigation(state)]
    url = ccmadmin_url(state)
    return [*entries, *([{"key": CCMADMIN, "name": CCMADMIN_NAME, "url": url}] if url else [])]


def cucm_notice(state: State) -> str | None:
    """While CUCM refuses Voice Apps' own password: what is happening, and until when."""
    retry_at = state.cucm_retry_at()
    if retry_at is None:
        return None
    zone = ZoneInfo(state.cfg.web.timezone) if state.cfg.web.timezone else None
    when = datetime.fromtimestamp(retry_at, UTC).astimezone(zone).strftime("%H:%M")
    return (f"CUCM refuses the password of Voice Apps' account {state.cfg.cucm.api_user} (locked?): Voice Apps no longer "
            f"reads CUCM and will try again at {when}. If the password changed in CUCM, save the new one in System > "
            "CUCM Settings (if nobody can log in any more, on the server: voice-apps setup-code).")


def check(state: State, cookie: str, app: str, *, refresh: bool = True) -> Session | Refused:
    """The session this cookie opens, if its account may use `app`. refresh=False: asking is no use of the session."""
    session = state.sessions.get(cookie, refresh=refresh)
    if session is None:
        return Refused(login=login_path(app, "expired" if cookie else ""))
    admin = state.admin(session.userid, session.kind, app)  # from memory: checked at every click
    if admin is STALE:
        notice = cucm_notice(state)
        return Refused(text=RIGHTS_UNKNOWN + (f"\n\n{notice}" if notice else ""))
    if admin is None:
        state.sessions.end(session.id)
        log.warning("session of %s ended: no longer an administrator in CUCM", session.userid)
        return Refused(login=login_path(app, "ended"))
    return session
