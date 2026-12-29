"""Voice Apps: the foundation of a host of applications for CUCM, with their common login and CUCM settings."""

__version__ = "1.6.0"

# What an application may rely on, raised when that changes (docs/developers/contract.md, "Levels"):
# 1  Apache with proxy, proxy_http, headers, setenvif, ssl and alias; the host's sites with their .d folders, named by
#    voice-apps-update --site; python3 (3.11 or later) and python3-venv; CUCM's images in /var/www/voice-apps/cucm/ (any
#    of them may be missing); /etc/voice-apps.d/ and voice-apps-update; the presets of PDM and UMB.
# 2  PRC's preset.
# 3  the Debian packages git, ca-certificates, curl and sudo: the applications' installers install no package at all.
# 4  CLM's preset.
# 5  STM's preset, and the Debian packages that compile Asterisk.
# 6  the shared login and CUCM settings: the service voice-apps, a private socket per application, and the library the
#    applications use it with (client/).
# 7  the library's common pages (voiceapps_client.web: the header, its menu with CUCM's entry, the inactivity box).
# 8  the library's page kit (voiceapps_client.pages: menus, forms, lists, help, one style sheet and one script), and CUCM's
#    images that it uses: the buttons Copy, Reset, Restart, Apply Config, Clear All, Set to Default..., the pages of a list.
#    And today's names: voice-xyz, voiceapps_client, X-Voice-Xyz-Https, voice_apps_login, /voice-apps/.
# 9  CUCM's phones, read once for all the applications: the right cucm_phones, voiceapps_client.phones.
# 10 which CUCM those phones are of: `publisher` in voiceapps_client.phones.
# 11 the connected systems (Home Assistant...), set once for all the applications: the right connected_systems, `systems`
#    in the settings, voiceapps_client.systems.
# 12 the users who are not administrators: `users` in the product file, `role` in the session, `users` in the library's
#    _guard and in the topics of the online help.
LEVEL = 12
