"""The online help of Cisco Apps Administration: its table of contents (the kit draws its window), and what the About page
says of the server. A topic is a template, templates/help/<topic>.html.
"""

from __future__ import annotations

import platform

from ciscoapps_client.onlinehelp import Help, Section, Topic

# As CUCM's help orders it: the guide, the overview, one part per menu with a topic per page, then what to do when something
# is wrong.
HELP = Help("Cisco Apps Administration Online Help", (
    Section("About this Guide", (Topic("about-guide", "About this Guide"),)),
    Section("Cisco Apps Administration Overview", (
        Topic("overview", "Cisco Apps Administration Overview"),
        Topic("login", "Login and Sessions"),
        Topic("about", "About Page"),
    )),
    Section("System Menu", (
        Topic("administrators", "Administrators"),
        Topic("applications", "Installed Applications"),
        Topic("cucm-settings", "CUCM Settings"),
        Topic("access", "Administrator Access"),
        Topic("general", "General Settings"),
    )),
    Section("Software Upgrades Menu", (Topic("software", "Install/Upgrade"),)),
    Section("Troubleshooting", (Topic("troubleshooting", "Troubleshooting"),)),
))


def system() -> str:
    """The operating system Cisco Apps runs on ("Debian GNU/Linux 13 (trixie)"), for the About page's “Installation”, where
    CUCM's says what it is installed on."""
    try:
        name = platform.freedesktop_os_release().get("PRETTY_NAME")
    except OSError:
        name = None
    return name or f"{platform.system()} {platform.release()}".strip()
