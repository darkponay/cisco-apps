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

from voiceapps_client import ADMINISTRATOR, USER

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

RIGHTS_UNKNOWN = "Your rights cannot be checked: CUCM could not be read for 15 minutes. Try again later."
# An application that is not open to this user. The address leads to one that is, or says that there is none.
NOT_YOURS = "Your account may not use {name}. Your applications are at {url}/."


@dataclass(frozen=True)
class Refused:
    """No access: where to send the browser (`login`), or what to say (`text`): the rights cannot be checked now, or this
    application is not for this account (`not_yours`). The session goes on in both."""

    login: str = ""
    text: str = ""
    not_yours: bool = False


def login_path(app: str, why: str = "") -> str:
    """The login page's path with this application chosen. `why`: "expired" (the session's time is over) or "ended"
    (the account may no longer log in)."""
    return "/?" + urlencode({"app": app, **({why: "1"} if why else {})})


def open_to_users(state: State) -> tuple[Product, ...]:
    """The applications that users may open: they have pages for them, and an administrator ticked them on User Access."""
    ticked = {key.casefold() for key in state.cfg.web.user_apps}
    return tuple(p for p in state.installed.products() if p.users and p.key in ticked)


def navigation(state: State) -> tuple[Product, ...]:
    """What the Navigation menu lists on this host: the installed applications, then Voice Apps' own pages."""
    return (*state.installed.products(), OWN_PAGES)


def way_in(state: State, role: str, asked: Product) -> Product | None:
    """Where somebody goes who asked for this application, or for none: a user, only to what is open to them (else to the
    first application that is). None: nothing is open to users. An application with a login page of its own decides
    itself."""
    if role != USER or not asked.shared_login:
        return asked
    theirs = open_to_users(state)
    return next((p for p in theirs if p.key == asked.key), theirs[0] if theirs else None)


def ccmadmin_url(state: State) -> str:
    """Cisco Unified CM Administration's address ("" until CUCM is set up)."""
    publisher = state.cfg.cucm.publisher
    return f"https://{soap.url_host(publisher)}:8443/ccmadmin/" if publisher else ""


def menu(state: State, role: str = ADMINISTRATOR) -> list[dict[str, str]]:
    """The Navigation menu, the same on the login page and in every application: the installed applications, Voice Apps'
    own pages, then CUCM's. For a user: only the applications that are open to them."""
    if role == USER:
        return [{"key": p.key, "name": p.name, "url": p.url} for p in open_to_users(state)]
    entries = [{"key": p.key, "name": p.name, "url": p.url} for p in navigation(state)]
    url = ccmadmin_url(state)
    return [*entries, *([{"key": CCMADMIN, "name": CCMADMIN_NAME, "url": url}] if url else [])]


def cucm_notice(state: State, *, administrator: bool = False) -> str | None:
    """While CUCM refuses Voice Apps' own password: what is happening, and until when. The account's name and what to do
    are for somebody known to be an `administrator`; the others may be anybody."""
    retry_at = state.cucm_retry_at()
    if retry_at is None:
        return None
    zone = ZoneInfo(state.cfg.web.timezone) if state.cfg.web.timezone else None
    when = datetime.fromtimestamp(retry_at, UTC).astimezone(zone).strftime("%H:%M")
    if not administrator:
        return (f"CUCM refuses Voice Apps' own account; next try at {when}. Administrator: see “Nobody can log in” in "
                "docs/troubleshoot.md of Voice Apps.")
    return (f"CUCM refuses the password of Voice Apps' account {state.cfg.cucm.api_user} (locked?): Voice Apps no longer "
            f"reads CUCM and will try again at {when}. If the password changed in CUCM, save the new one in System > "
            "CUCM Settings (if nobody can log in any more, on the server: voice-apps setup-code).")


def check(state: State, cookie: str, app: Product, *, refresh: bool = True, roles: bool = False) -> Session | Refused:
    """The session this cookie opens, if its account may use `app`. refresh=False: asking is no use of the session.
    `roles`: the application tells a user from an administrator. One that does not would give a user everything: it gets
    administrators only."""
    session = state.sessions.get(cookie, refresh=refresh)
    if session is None:
        return Refused(login=login_path(app.key, "expired" if cookie else ""))
    account = state.account(session.userid, session.kind)  # from memory: checked at every click
    if account is STALE:
        notice = cucm_notice(state)
        return Refused(text=RIGHTS_UNKNOWN + (f"\n\n{notice}" if notice else ""))
    if account is None:
        state.sessions.end(session.id)
        log.warning("session of %s ended: no longer in the groups that may log in", session.userid)
        return Refused(login=login_path(app.key, "ended"))
    session.role = account.role
    if account.role != ADMINISTRATOR and not (roles and any(p.key == app.key for p in open_to_users(state))):
        return Refused(text=NOT_YOURS.format(name=app.name, url=state.url), not_yours=True)
    return session
