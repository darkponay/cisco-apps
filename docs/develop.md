# Work on Voice Apps

Voice Apps is a Python application (3.11 or later): Starlette and Jinja2 for the pages, httpx for CUCM, SQLite for the
data. To create an application of your own: [Create an application](developers/README.md).

## Run the tests

From the repository's folder:

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[test]'
.venv/bin/pytest
```

On Windows, the same with `.venv\Scripts\` in place of `.venv/bin/`.

The tests need no server and no CUCM. They have their own:

| File | What it stands for |
|---|---|
| `tests/fakes.py` | CUCM (AXL and UDS), and the service connected to it |
| `tests/fake_host.py` | a server on which `voice-apps-install` installs: its folders, its systemd, its applications |
| `tests/idle_js_sim.js` | a browser, for the script of the inactivity box |

Some tests need a program. Without it they are skipped, and pytest says so:

| Program | Tests |
|---|---|
| `bash` | the installer's functions (`tests/test_install.py`) and a part of `tests/test_software_install.py` |
| `openssl` | the certificates |
| `node` | the script of the inactivity box |

`tests/test_software_install.py` makes repositories of its own with `git`. A few tests need Linux: Unix sockets, file
modes, locks.

## The code

| File | What it does |
|---|---|
| `src/voiceapps/` | the service: the login page, the pages, the applications' private sockets |
| `src/voiceapps/config.py`, `store.py` | the settings, and the database |
| `src/voiceapps/server.py` | the service's state: the settings in use, the administrators and the users read from CUCM |
| `src/voiceapps/web/access.py` | who may open what: every page and every private socket asks it, at each click |
| `src/voiceapps/private.py` | what an application asks: who is logged in, which CUCM, which certificate, which phones, which connected systems |
| `src/voiceapps/readings.py` | CUCM's phones, read once for all the applications |
| `src/voiceapps/products.py`, `installed.py` | the product files, and the applications installed |
| `src/voiceapps/cli.py` | the command `voice-apps` |
| `src/voiceapps/cucm/` | the requests to CUCM. `soap.py` keeps a refused password from being sent again |
| `src/voiceapps/web/` | the pages: what is in them, and what their forms do. `sessions.py` holds the sessions and the count of wrong passwords |
| `src/voiceapps/web/applications.py`, `software.py` | the installed applications with their upgrades; the page that installs. Both only ask `bin/voice-apps-install` |
| `src/voiceapps/web/systems.py` | the connected systems. How to ask one is in the library, for every application: `client/voiceapps_client/systems.py` |
| `src/voiceapps/web/templates/help/` | the online help, a file per topic. The table of contents is in `web/onlinehelp.py` |
| `client/` | `voiceapps_client`, the library that each application installs. Its page kit draws the pages of every application, and those of Voice Apps |
| `bin/voice-apps-update` | CUCM's images, the private sockets, the level |
| `bin/voice-apps-install` | the installations, the copies and the way back |
| `deploy/` | the installer, the systemd units, the Apache files |
| `share/products/` | the presets: the names and the order of the present applications |
| `share/index.html`, `root.css` | the page shown while the service is stopped |
| `docs/developers/` | what the developers of applications read, with a complete [example](developers/example/README.md) |

`bin/voice-apps-update` and `bin/voice-apps-install` use Python's standard library only: they run before the Python
environment exists, or while it is replaced.

**The pages** are described in Python: a title, buttons, fields. The page kit of the library draws them, with its own
templates, its style sheet and its script. How it does, and which words the pages use:
[Make pages as CUCM does](developers/pages.md). Only the login page and the texts of the online help are templates here.
The kit has its own tests, `tests/test_page_kit.py`. The other tests read a page with `voiceapps_client.reading`: its
words, its fields and its buttons, not its HTML.

**The database.** `MIGRATIONS` in `store.py` holds one entry for each version of the tables. Add an entry at the end.
Never change one that was published.

**The version** is in `src/voiceapps/__init__.py` and in `client/pyproject.toml`. The tests compare it with
[Commands](use.md#commands) and with the README's Status.

**The level** says what the applications may rely on. When to raise it, and how to add a preset, a Debian package, a
module of Apache or an image of CUCM:
[Changing Voice Apps for an application](developers/contract.md#changing-voice-apps-for-an-application). What the
present level gives: [Levels](developers/contract.md#levels).

**The documents.** `tests/test_docs_layout.py` checks their titles, their order and their links. The same file is in
every application. Comments and messages of the code name a document so: `docs/setup.md, "Upgrade"`. The test checks
that this section exists.

**The pictures** are in `docs/images/`. They show the real pages on made-up servers, with drawings of our own in place
of CUCM's icons: Cisco's images are never in a repository. After a change of a page, take its picture again.

## Try a change

**The service alone**, on your computer, with a new database:

```bash
printf 'host = "svc.example.net"\n' > /tmp/settings.toml
.venv/bin/voice-apps --settings-file /tmp/settings.toml --database /tmp/test.db serve \
    --listen 127.0.0.1:8091 --apps-dir /tmp/apps.d --presets share/products
curl http://127.0.0.1:8091/health
```

The pages answer only to requests that Apache marks as HTTPS, with the header `X-Voice-Apps-Https: 1`. The tests send
it. These options of `serve` are for tests only, and the command's help does not show them.

**The installer**, on any Debian 13: `bash deploy/install.sh --dry-run` changes nothing.

**A version that is not published**, on a test server, as root:

```bash
voice-apps-install --folder /root/voice-apps
```

It does what an installation from a link does, with the copy and the way back. It takes an application's folder too.

**A release** is a tag of the form `v1.2.0`, with the same version in the code: see
[The repository and its link](developers/contract.md#the-repository-and-its-link).

## Not tested

- **The uninstallation of Voice Apps.** The commands of [Set up](setup.md#voice-apps-itself) come from reading the
  installer. They were not run.
- **Another CUCM than version 15.** An older AXL version can be chosen, but no test on an older CUCM is recorded here.
- **The reduced AXL role**, "Standard AXL Read Only API Access". It is not known if CUCM lets it read the groups. The
  pages say so when CUCM refuses.
- **CUCM's exact answer for an account without an AXL role**, 401 or 403. Both are refused, so nobody gets in by
  mistake. The message may then say "wrong password".
- **The "Enhanced Security Credential Policy".** What is written about it follows from its limits (3 wrong passwords
  in 15 minutes) and from the code. It was not tried.
- **A server behind a proxy.** The way of [Network](reference.md#network) comes from reading the code.
- **A real Home Assistant server.** What **Test Connection** asks and reads comes from Home Assistant's own
  documentation. The tests have a stand-in.
- **Very large repositories.** The page gives 18 seconds to read a link. The present applications need much less; the
  time of a big one is not known.
