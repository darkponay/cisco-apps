"""Cisco Apps: the foundation of a host of Cisco applications, with their common login and CUCM settings."""

__version__ = "1.3.0"

# What an application may rely on, raised when that changes (docs/developers/contract.md, "Levels"):
# 1  Apache with proxy, proxy_http, headers, setenvif, ssl and alias; the host's sites with their .d folders, named by
#    cisco-apps-update --site; python3 (3.11 or later) and python3-venv; CUCM's images in /var/www/cisco-apps/cucm/ (any
#    of them may be missing); /etc/cisco-apps.d/ and cisco-apps-update; the presets of Cisco PDM and Cisco UMB.
# 2  Cisco PRC's preset.
# 3  the Debian packages git, ca-certificates, curl and sudo: the applications' installers install no package at all.
# 4  Cisco CLM's preset.
# 5  Cisco STM's preset, and the Debian packages that compile Asterisk.
# 6  the shared login and CUCM settings: the service cisco-apps, a private socket per application, and the library the
#    applications use it with (client/).
# 7  the library's common pages (ciscoapps_client.web: the header, its menu with CUCM's entry, the inactivity box).
# 8  the library's page kit (ciscoapps_client.pages: menus, forms, lists, help, one style sheet and one script), and CUCM's
#    images that it uses: the buttons Copy, Reset, Restart, Apply Config, Clear All, Set to Default..., the pages of a list.
LEVEL = 8
