"""The words of the pages: CUCM's own sentences, word for word (docs/developers/pages.md, "Texts"), and how a page writes
a number, a date or a text that somebody typed.

CUCM's sentence comes first in the Status box, alone; what the application adds is another line.
"""

from __future__ import annotations

import time
import unicodedata
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

# ----- the Status box -----------------------------------------------------------------------------------------------

READY = "Status: Ready"
ADDED = "Add successful"
UPDATED = "Update successful"
DELETED = "Delete successful"
NO_CHANGE = "No changes were specified"
NOTHING_SAVED = "Nothing was saved."
IN_USE = "{name} could not be deleted because it is in use."
FORM_USED = ("This form was already sent, or its page is too old: nothing was done again. Check the page as it is now, then "
             "try again if needed.")
NOT_KEPT = "The password typed was not kept (it is never shown again): type it again."
SUGGESTED = "The suggested values are on the page. Nothing is saved yet: click Save to keep them."
UNUSABLE_LEGEND = "Saved Settings That Cannot Be Used"
UNUSABLE = "“Save” replaces them with the values that the fields show."


def records_found(n: int) -> str:
    return f"{n} records found"  # "records", even for one: CUCM's


def records_deleted(n: int) -> str:
    return f"{n} records deleted"


def gone(key: object) -> str:
    """The page of a record that does not exist, or no longer."""
    return f'The item with key "{key}" was not found in the database. Please select another item to view.'


def changed_meanwhile(what: str, by: str = "") -> str:
    """Somebody saved a newer one while the page was open. `what`: "This SIP trunk"."""
    return (f"Update failed. {what} was changed by {by or 'another administrator'} while this page was open. Please check the "
            "values below, make your changes again and save.")


# ----- questions ----------------------------------------------------------------------------------------------------


def delete_one(what: str) -> str:
    """`what`: "SIP Trunk"."""
    return f"You are about to permanently delete this {what}. This action cannot be undone. Continue?"


def delete_several(what: str) -> str:
    """`what`: "SIP Trunks"."""
    return f"You are about to permanently delete one or more {what}. This action cannot be undone. Continue?"


def none_selected(what: str) -> str:
    """`what`: "SIP Trunks"."""
    return f"There are no {what} currently selected. Click one or more checkboxes to select {what} and try again."


# ----- mistakes in a field: each sentence holds the field's label ----------------------------------------------------


def required(label: str) -> str:
    return f"{label} - is Required. Please specify a value and try again."


def not_unique(label: str) -> str:
    return f"{label} - must be unique. Please specify a unique value and try again."


def not_a_number(label: str) -> str:
    return f"{label} - must be a number."


def out_of_range(label: str, low: int, high: int) -> str:
    return f"{label} must be a value from {low} to {high} (inclusive). Please correct the value for {label} to continue."


def too_long(label: str, longest: int) -> str:
    return f"{label} cannot contain more than {longest} characters. Please correct the value for {label} to continue."


def not_the_same(label: str) -> str:
    """The two fields of a password."""
    return f"{label} and Confirm {label} fields do not match."


def not_valid(label: str, why: str = "") -> str:
    """`why`: a sentence of the application, what the field takes ("One IPv4 address per line, 8 at most.")."""
    return f"Value entered for {label} is not valid. {why}".rstrip()


# ----- numbers, texts, dates ----------------------------------------------------------------------------------------


def plural(one: str, many: str, n: int) -> str:
    """`one` when `n` is 1, else `many`; the caller fills their placeholders."""
    return one if n == 1 else many


def clean_text(text: str) -> str:
    """Without control characters, and with single spaces."""
    return " ".join("".join(c for c in text if unicodedata.category(c)[0] != "C").split())


# Java's full date and time in English, as CUCM's "User ... last logged in ... on".
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
          "December")


def _local(iso: object, zone: ZoneInfo | None) -> tuple[datetime, str] | None:
    """A stored time (ISO, UTC) in `zone` (None: the server's), with the zone's short name, else its offset."""
    if not iso:
        return None
    try:
        moment = datetime.fromisoformat(str(iso))
        local = (moment if moment.tzinfo else moment.replace(tzinfo=UTC)).astimezone(zone)
    except (ValueError, OverflowError, OSError):  # not a date; or 9999-12-31, east of UTC
        return None
    name = local.strftime("%Z")
    if not name or " " in name or len(name) > 6:  # Windows' "Paris, Madrid"
        offset = local.strftime("%z")
        name = f"UTC{offset[:3]}:{offset[3:]}"
    return local, name


def when(iso: object, zone: ZoneInfo | None = None) -> str:
    """A stored time as the pages write it: "2026-11-19 17:30 CET"."""
    local = _local(iso, zone)
    return str(iso or "") if local is None else f"{local[0]:%Y-%m-%d %H:%M} {local[1]}"


def long_date(moment: datetime, zone: str) -> str:
    """`moment`, already in the time zone named `zone`: "Tuesday, November 24, 2026 2:10 AM CET"."""
    return (f"{WEEKDAYS[moment.weekday()]}, {MONTHS[moment.month - 1]} {moment.day}, {moment.year} "
            f"{moment.hour % 12 or 12}:{moment:%M} {'AM' if moment.hour < 12 else 'PM'} {zone}")


def long_when(iso: object, zone: ZoneInfo | None = None) -> str:
    """A stored time as CUCM's home page writes the last login: long_date()."""
    local = _local(iso, zone)
    return str(iso or "") if local is None else long_date(*local)


def age(moment: float | None, now: float | None = None) -> str | None:
    """How long ago a time.time() value was, in minutes, hours, then days: "2 hours ago"."""
    if moment is None:
        return None
    seconds = max(0.0, (time.time() if now is None else now) - moment)
    for limit, unit, word in ((3600, 60, "minute"), (48 * 3600, 3600, "hour"), (float("inf"), 86400, "day")):
        if seconds < limit:
            n = int(seconds // unit)
            return f"{n} {plural(word, word + 's', n)} ago"
    raise AssertionError  # not reached
