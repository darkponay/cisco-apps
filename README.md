# Cisco Apps

cisco-apps: the foundation of a host of Cisco applications (Cisco PDM, Cisco UMB, Cisco PRC, Cisco CLM, Cisco STM and the
ones to come). It gives them:

- **one login page**, `https://<host>/`, with the look of CUCM's: a user name, a password, and the application to open
  ("Navigation"). One login opens every application that uses it, and one logout closes them all;
- **one place for CUCM's settings**, "Cisco Apps Administration" (`https://<host>/cisco-apps/`): the publisher, its
  certificate, the CUCM account, who may log in, the time zone;
- **the host's prerequisites**: every Debian package the applications need, Apache with the host's two sites, Python,
  CUCM's images.

cisco-apps is installed first, and every application requires it: each application's installer adds only its own pieces
(see "For applications"). The applications are optional and independent of each other: each one is installed after
cisco-apps, from its own public repository, with its own `deploy/install.sh` (Cisco PDM:
`https://github.com/darkponay/cisco-pdm`; Cisco UMB: `.../cisco-umb`; Cisco PRC: `.../cisco-prc`; Cisco CLM:
`.../cisco-clm`; Cisco STM: `.../cisco-stm`).

> Status: level 7 is new. An application that uses the shared login requires it. One that does not yet keeps its own
> login page and CUCM settings, and the shared login page simply opens it.

## The login

- **Who**: CUCM's own accounts, application users and end users, with their CUCM password. Those who may log in are the
  members of the CUCM groups chosen (by default "Standard CCM Super Users"), and the accounts named beside them. The list
  is read in CUCM every minute: who leaves a group is logged out. They are the administrators of every application.
- **How the password is checked**: by CUCM, at each login: AXL for an application user, UDS for an end user (who needs
  the role "Standard CCM End Users"). It is never stored.
- **Wrong passwords**: after 3 for a user (2 for cisco-apps' own CUCM account) or 10 from an address, nothing more is sent
  to CUCM for 30 minutes, so that nobody can lock a CUCM account from here.
- **The session**, for all the applications together: 30 minutes without a click (a box asks 5 minutes before), 8 hours at
  most. Restarting cisco-apps ends the sessions; restarting an application does not.
- **When CUCM does not answer**: the sessions go on for 15 minutes with the last list read, then the pages say so.
- **When cisco-apps does not run**: `https://<host>/` says so, and nobody can open the administration pages of the
  applications that use the shared login. Their work goes on (the phones' directories, the trunks, the voice messages...).

## CUCM setup

One CUCM account for cisco-apps and the applications. In Cisco Unified CM Administration:

1. **Cisco Unified Serviceability** > Tools > Service Activation: "Cisco AXL Web Service" is activated on the publisher.
2. **User Management > Application User** > Add New: an account for this host only (for example `cisco-apps-api`), in an
   access control group that holds "Standard AXL API Access" (and what the applications you install ask for: see their
   README.md; Cisco PDM and Cisco PRC are the two that use this account for their own work).
3. Each end user who should log in: their group holds "Standard CCM End Users".

Then the setup wizard asks for this account, once (see "Install on Debian 13").

- cisco-apps keeps the password in its database, `/var/lib/cisco-apps/cisco-apps.db`, readable by its system user only. No
  page and no command shows it. Only Cisco PDM and Cisco PRC may read it (`cucm_password`, see "Product files").
- CUCM's certificate is always checked: with this system's authorities, or else with the certificate pasted in the
  settings ("Use the Certificate Presented by CUCM" shows the one it presents: compare its SHA-256 with the one Cisco
  Unified OS Administration shows). Paste none when the system's authorities trust CUCM's certificate (the button then
  leaves the field empty): a pasted one is the only one trusted, and a renewal by another tool would then stop every
  application. When Cisco CLM renews it, it tells cisco-apps: the new one is then trusted too.
- **When nobody can log in any more** (the account's password changed in CUCM, say), on the server:
  `sudo -u cisco-apps cisco-apps setup-code` prints a one-time code that opens the wizard again, with the present settings.

## Product files

One file per application, written by its installer, `/etc/cisco-apps.d/<application>.toml`, mode 0644,
owned by root. Its name is the application's own (`cisco-pdm.toml`), in lower case. The application is
listed (in "Navigation", on "Installed Applications") while its file is there: an uninstall removes it.

| Key | | |
|---|---|---|
| `name` | required | The application's full name, as the list shows it (up to 100 characters). |
| `url` | required | Its link: a path of this host, e.g. `/pdm/about` (as CUCM's link opens its administration's home page, through its login page). |
| `order` | optional | Its place in the list, 0 to 9999 (default 100); then by name. |
| `notice` | optional | What it is, in a few words (up to 2000 characters, one line). |
| `shared_login` | optional | `true`: it uses the shared login (level 6). Without it, it has its own login page. Written by its installer, once its code does. |
| `cucm_password` | optional | `true`: it may read the CUCM account and its password (it needs CUCM for its own work). |
| `cucm_certificate` | optional | `true`: it may say that CUCM's certificate was renewed. |

The file's name is also the name of the application's system user and of its systemd service.

Any other key is ignored, with a warning (`logo` and `favicon` included: the images are cisco-apps'
own).

cisco-apps knows its applications: `share/products/` holds a preset for Cisco PDM (`cisco-pdm.toml`:
"Cisco Phone Directories Manager", `/pdm/about`, order 10), Cisco UMB (`cisco-umb.toml`: "Cisco
Unified Messaging Bridge", `/umb/about`, order 20), from level 2, Cisco PRC (`cisco-prc.toml`: "Cisco
Phone Remote Control", `/prc/about`, order 30), from level 4, Cisco CLM (`cisco-clm.toml`: "Cisco
Certificate Lifecycle Manager", `/clm/about`, order 40) and, from level 5, Cisco STM (`cisco-stm.toml`:
"Cisco SIP Trunk Manager", `/stm/about`, order 50), with their notices, and from level 6 what each may read:
`cucm_password` for Cisco PDM and Cisco PRC, `cucm_certificate` for Cisco CLM. Their product files then need no
key, but `shared_login`; a key they set wins over the preset's. Cisco PDM's, for example:

```toml
# Cisco PDM on the host's root page (cisco-apps' preset). Written by Cisco PDM's deploy/install.sh.
```

An application without a preset gives at least `name` and `url`.

## CUCM's images

The look of CUCM's pages (Cisco logo, header and toolbar images, icons, the login page's picture, the
favicon) is made of Cisco's images. They are never part of cisco-apps or of an application: cisco-apps
fetches them from the CUCM publisher's public files, the ones any browser loads on CUCM's login page
without logging in, into `/var/www/cisco-apps/cucm/` (owned by root, 0644), where Apache serves them at
`/cisco-apps/cucm/<name>` (kept a day by browsers).

- The 25 names, flat, and where each comes from: `bin/cisco-apps-update`, `CUCM_IMAGES`. 21 from
  `/ccmadmin/themes/VtgBlaf/` and 2 from `/ccmadmin/images/` (`masthead.jpg`, `directory_number.gif`) on
  port 8443, `favicon.ico` from `/favicon.ico` on 8443, `ciscologo.gif` from `/` on port 443 only.
- Each one is checked before it is kept: its answer (200), its size (128 KB at most) and its first
  bytes (a GIF, JPEG or ICO, by its name): an error page is never kept.
- CUCM's certificate: the system's authorities must trust it, or else it must be the one the admin
  accepted at the install, by its SHA-256 fingerprint (compared with the "tomcat" certificate on
  Cisco Unified OS Administration > Security > Certificate Management). Nothing is fetched without
  one or the other.
- The install fetches them all; `cisco-apps-update`, which every application's installer runs,
  fetches only the missing ones (short timeouts: a CUCM out of reach costs one wait per port);
  `cisco-apps-update --images` fetches them all again, e.g. after a CUCM upgrade.
- Any of them may be missing (no publisher, CUCM out of reach, a file CUCM no longer has): every page
  must look right without it. An application that needs another image asks for it: cisco-apps then
  adds it and raises its level.

## For applications

What an application may rely on is a level, raised when it changes. **Level 1:**

- Debian packages `python3` (3.11 or later), `python3-venv`, `apache2`, `ssl-cert`;
- Apache modules `alias`, `headers`, `proxy`, `proxy_http`, `setenvif` (on by default in Debian), `ssl`;
- the host's two sites, enabled, named after the host's first label (`svc` and `svc-ssl` for
  `svc.example.net`; `cisco-apps-update --site` prints that name): `<site>` (port 80) and `<site>-ssl`
  (443, Debian's self-signed certificate until a real one), each including its folder,
  `/etc/apache2/<site>.d/*.conf` and `/etc/apache2/<site>-ssl.d/*.conf`, inside its `<VirtualHost>`;
  both unset the client's `X-Forwarded-For` (mod_proxy then adds exactly the real client's address);
- CUCM's images in `/var/www/cisco-apps/cucm/` (see "CUCM's images"; any may be missing);
- `/etc/cisco-apps.d/` and `/usr/local/sbin/cisco-apps-update`, with `--require`, `--site` and `--host`;
- the presets of Cisco PDM and Cisco UMB (see "Product files").

**Level 2** (cisco-apps 0.2.2): level 1, and Cisco PRC's preset, `share/products/cisco-prc.toml`. Cisco
PRC's product file is a comment only, as Cisco PDM's: an older cisco-apps would leave Cisco PRC off the
page, so its installer requires level 2. Cisco PRC needs no image that level 1 lacks.

**Level 3** (cisco-apps 0.3.0): level 2, and the Debian packages `git`, `ca-certificates`, `curl` and
`sudo`, which cisco-apps' `deploy/install.sh` always installs, however it is run. An application's
installer then installs no package at all:

- `git`: every application, cisco-apps included, is installed and upgraded by cloning its public
  GitHub repository;
- `ca-certificates`: HTTPS to GitHub, PyPI, and CUCM / Unity Connection / Stalwart when no CA is
  pasted;
- `curl`: the health and redirect checks the READMEs give;
- `sudo`: the `sudo -u <application> <application> ...` commands the applications print and document
  (their command line names the actor from `SUDO_USER`). Debian's sudo lets the members of group
  `sudo` become root; cisco-apps adds nobody to it.

**Level 4** (cisco-apps 0.4.0): level 3, and Cisco CLM's preset, `share/products/cisco-clm.toml`. Cisco
CLM needs no Debian package and no image that level 3 lacks: its installer requires level 4 for its
entry on the page, as Cisco PRC's does level 2.

**Level 5** (cisco-apps 0.5.0): level 4, Cisco STM's preset, `share/products/cisco-stm.toml`, and the
Debian packages Cisco STM's installer compiles Asterisk with (Debian 13 has no `asterisk` package):
`build-essential`, `pkg-config`, `patch`, `bzip2`, `libedit-dev`, `libjansson-dev`, `libsqlite3-dev`,
`libssl-dev`, `libsrtp2-dev`, `libxml2-dev` and `uuid-dev`. They take about 400 MB.

**Level 6** (cisco-apps 1.0.0): level 5, the shared login and CUCM settings, and the library to use them (see "Using the
shared login"). Everything the levels before give is still there: an application that needs level 5 or less works as before.

**Level 7** (cisco-apps 1.1.0): level 6, and the library's common pages, `ciscoapps_client.web` (see "The common pages"): the
same header, "Navigation" menu (with Cisco Unified CM Administration), Logout and inactivity box in every application.

An application's installer:

1. stops, before any change, unless cisco-apps is there and gives the level it needs:

   ```bash
   [ -x /usr/local/sbin/cisco-apps-update ] && /usr/local/sbin/cisco-apps-update --require 3 ||
       die "install or upgrade cisco-apps to level 3 (its README.md, \"Install on Debian 13\", \"Upgrade\")"
   ```

2. installs no Debian package (cisco-apps installs them all: an application that needs another asks
   for it, and cisco-apps then adds it and raises its level), enables no Apache module or site, and
   never writes the two site files: it adds only its own snippets to the two folders,
   `/etc/apache2/$(cisco-apps-update --site).d/` and `...-ssl.d/` (it never works the name out
   itself). In them, at the top (vhost context, so `early` is allowed), it unsets its own HTTPS marker
   before Apache's other rules run, and sets it inside its HTTPS `<Location>`, as Cisco PDM does with
   `X-Cisco-Pdm-Https`. The host's sites do not remove it: cisco-apps' installer stops while a snippet
   of `...-ssl.d/` sets an `X-...-Https` header that no snippet of each folder removes with
   `RequestHeader unset <header> early`. Its session cookies get their own strip rule, as Cisco PDM's
   do;
3. proxies to its service under a host name of its own: the backend URL of each `ProxyPass` (after
   `unix:...|`) and `ProxyPassReverse` is `http://<application>/...` (Cisco PDM:
   `"unix:/run/cisco-pdm/http.sock|http://cisco-pdm/ui/"`; Cisco PRC: `http://cisco-prc/ui/`), never
   `http://localhost/...`. Apache names a Unix socket's worker by the URL after `|` only, and finds
   it by the longest prefix of a request's URL: two applications that proxy to the same host
   (`http://localhost/` and `http://localhost/ui/`, say) share one socket, and one answers for both
   (seen on a real host). cisco-apps' installer warns when two snippets of a site do it;
4. keeps out of the access log the query strings that hold data: its port-80 snippet sets the
   environment variable `no_query_log` for those paths (Cisco PDM:
   `SetEnvIf Request_URI "^/pdm/phone/" no_query_log`; Cisco UMB: `/umb/hook` and `/umb/cuni`). The
   port-80 site logs the requests so marked in its `noquery` format, without the query string, and
   the others in Apache's `combined` one (`CustomLog ... env=no_query_log` and `env=!no_query_log`);
   the HTTPS site logs every request without its query string;
5. serves CUCM's images at its own address, from cisco-apps' folder, before its own `ProxyPass`
   (Cisco PDM's, in its HTTPS snippet):

   ```apache
   ProxyPass /pdm/static/cucm/ !
   Alias /pdm/static/cucm/ /var/www/cisco-apps/cucm/
   ```

6. writes its product file, runs `/usr/local/sbin/cisco-apps-update`, and restarts Apache if it changed
   its snippets or Apache's groups (`apache2ctl configtest` first). When `configtest` refuses its
   snippets, it takes them back (puts its previous ones back, or removes the new ones on a first
   install) before it stops: else Apache would not start again at its next restart (a reboot, an
   apache2 upgrade), and the root page and the other applications with it; meanwhile every other
   installer's `configtest` would fail.

An uninstall removes its snippets and its product file, then runs `cisco-apps-update` again.

### Using the shared login

An application asks cisco-apps' service on a Unix socket of its own, `/run/cisco-apps.d/<application>/apps.sock`, that
answers its system user (and root) only: the service must run as the user named as the application. The library `ciscoapps_client` does it (`client/`; it needs `httpx`):

```python
from ciscoapps_client import COOKIE, CiscoApps, LoginNeeded, Unavailable

apps = CiscoApps("cisco-pdm")

# At every page:
try:
    session = await apps.session(request.cookies.get(COOKIE))
except LoginNeeded as need:         # nobody logged in: the shared login page, with this application chosen
    return RedirectResponse(need.location, 303)
except Unavailable as problem:      # cisco-apps or CUCM does not answer: its text is for the page
    return PlainTextResponse(str(problem), 503)
session.userid, session.csrf, session.apps   # who; its forms' token; the "Navigation" menu

# CUCM's settings, now and each time they change, in a task of its own:
await apps.watch(changed)           # changed(settings): publisher, axl_version, tls_context(), timezone...
```

- `session.csrf` is this application's own: a form's token is worth nothing in another one. The caller checks it
  (`session.check_csrf`) and the request's `Origin`, for every form. For Logout, cisco-apps checks the token:
  `await apps.logout(cookie, token)` returns the page to open.
- `apps.session(cookie, refresh=False)` only asks how long is left (the inactivity box): it does not keep the session alive.
- An application that works without its pages (phones, trunks...) keeps the last settings (`settings.dump()`,
  `Settings.load()`) in its own database, and starts with them when cisco-apps does not answer.
- It never keeps an answer about a session: it asks at each page. The rights are checked there.

**The common pages.** `ciscoapps_client.web` (Starlette, Jinja2) is the part of the pages that is the same in every
application, written once: the application's views class takes the mixin `CommonPages`.

- `set_up_common(apps, base, name=...)`, then `common_routes()`: the application's own address, Logout, the inactivity box's
  script and what it calls; `/<application>/login` leads there too (bookmarks of its own login page, before).
- `_guard(request, post=...)`: the checks of every page (HTTPS, session, rights, `Origin`); `_headers`: the pages' security
  headers.
- `common_context(session)`: what the templates `ciscoapps/header.html`, `ciscoapps/idle_head.html` and
  `ciscoapps/idle.html` need (`common_templates()` is their Jinja2 loader). The style sheet stays the application's.
- The menu lists the installed applications, Cisco Apps Administration, then Cisco Unified CM Administration, as the login
  page does. "Go" asks cisco-apps (`/cisco-apps/go`): an application installed later is there at once.

`ciscoapps_client.testing.FakeCiscoApps` answers as cisco-apps does, for an application's tests.

Its installer, besides the steps above:

1. requires level 7; an application that needs CUCM for more than its login (Cisco PDM) also asks, before it upgrades a
   version that had CUCM settings of its own, whether CUCM is set up here and answers the service with them:
   `runuser -u cisco-apps -- /opt/cisco-apps/venv/bin/cisco-apps settings --ready`;
2. installs the library in its own environment: `<venv>/bin/pip install /opt/cisco-apps/src/client`;
3. makes its system user, named as the application, then writes its product file with `shared_login = true`, then runs
   `cisco-apps-update`, which makes the socket's folder; the service opens the socket within seconds;
4. lets the login's cookie through to its pages, in its HTTPS snippet: Apache removes it from the requests to every other
   application:

   ```apache
   <Location /pdm/>
       SetEnvIf Request_URI "^" cisco_apps_login
   </Location>
   ```

   Without this line nobody can open its pages: they and the login page send the browser to each other for ever.

## Install on Debian 13 (behind Apache)

First, before any application. As root (`su -` or `sudo -i` first if you log in with another
account), from the public repository, `https://github.com/darkponay/cisco-apps` (branch `main`):

```bash
apt-get update && apt-get install -y git   # the only package installed by hand: the installer installs the others
git clone https://github.com/darkponay/cisco-apps.git /opt/cisco-apps/src
bash /opt/cisco-apps/src/deploy/install.sh --dry-run   # what it would do; nothing is changed
bash /opt/cisco-apps/src/deploy/install.sh
```

The installer asks for the host's name (default: `hostname -f`; or `--host svc.example.net`) and for the
CUCM publisher whose images the pages show (or `--publisher cucm-pub.example.net`; `--publisher ""` for
none), then:

1. installs the Debian packages of level 3 and later (see "For applications") that are missing, `git`,
   `ca-certificates`, `curl` and `sudo` included;
2. uses the code where it is, in the clone `/opt/cisco-apps/src` (made readable by every user, whatever
   root's umask), and links the command `/usr/local/sbin/cisco-apps-update` to it (run from a copy of
   the repository elsewhere, `bash path/to/cisco-apps/deploy/install.sh`, it copies that copy there
   instead, owned by root);
3. makes `/etc/cisco-apps.d/` (the product files) and `/var/www/cisco-apps/` (`cucm/` for CUCM's
   images);
4. reads the certificate the publisher presents on port 8443. If this system's authorities do not
   trust it, it shows its SHA-256 fingerprint: compare it with the one Cisco Unified OS Administration >
   Security > Certificate Management shows ("tomcat" certificate), and accept it only if they are
   identical. It is then the only certificate trusted for CUCM's images;
5. writes its settings, `/etc/cisco-apps/cisco-apps.toml` (the host's name, the publisher, the accepted
   fingerprint; no secret);
6. installs the service `cisco-apps`: its system user, its Python environment (`/opt/cisco-apps/venv`, from PyPI), its
   database's folder (`/var/lib/cisco-apps/`), its systemd unit; fetches CUCM's images (`cisco-apps-update --images`);
   starts it. If it does not start, the installer stops there: Apache keeps what it served;
7. Apache: enables the modules of level 1 and places the host's two sites, named after the host's first
   label: `sites-available/svc.conf` (80) and `svc-ssl.conf` (443) for `svc.example.net`, with their
   folders `svc.d/` and `svc-ssl.d/`, and its own two snippets, `svc.d/cisco-apps.conf` (port 80 sends
   `/` to HTTPS) and `svc-ssl.d/cisco-apps-ssl.conf` (the login page at `/`, its pages and the images under
   `/cisco-apps/`). A site file that differs is shown and replaced (kept as `.bak`) only if you say so; its own two
   snippets are replaced unless you say no (your additions belong in a file of your own in these folders). It warns if
   another site answers for the host's name, or Debian's `000-default` would answer first, and offers
   to disable it; enables the two sites; `apache2ctl configtest`, then a restart; says which
   certificate the HTTPS site uses (Debian's self-signed one makes browsers warn);
8. prints a one-time setup code.

Then open `https://<host>/`: the setup wizard asks for the code, CUCM's address and account (see "CUCM setup"), and who may
log in. It tests each step with CUCM, and saves nothing before its last page. The login page is then in service.

Then install the applications you want, in any order, each with its own `deploy/install.sh` (its
README.md).

## Upgrade

As root (and first, when an application's new version needs a higher level of cisco-apps):

```bash
git -C /opt/cisco-apps/src pull --ff-only
bash /opt/cisco-apps/src/deploy/install.sh --dry-run
bash /opt/cisco-apps/src/deploy/install.sh
```

An earlier install whose `/opt/cisco-apps/src` is a copy, not a clone (`git -C /opt/cisco-apps/src
status` says it is not a git repository): move it aside and clone
(`apt-get update && apt-get install -y git` first if git is not there yet), then run the installer as
above:

```bash
mv /opt/cisco-apps/src /opt/cisco-apps/src.copy
git clone https://github.com/darkponay/cisco-apps.git /opt/cisco-apps/src
bash /opt/cisco-apps/src/deploy/install.sh
rm -rf /opt/cisco-apps/src.copy   # once the installer is done
```

The host's name is the one saved (another one is refused); the publisher is asked again, with the
saved one as default, and its certificate checked again (a new one, after a CUCM certificate renewal,
is shown to be accepted). The product files, the database and the settings made on the pages are left as they are; the
images are fetched again, and the service restarted: everybody has to log in again. Before any change, it reads the applications' snippets: while one sets its HTTPS marker
and the snippets do not remove the one clients send (see "For applications"), it stops; update that
application first. It warns, and goes on, when two snippets of a site proxy to the same backend host
through different sockets: one application would answer for the other (update the one whose URL does
not have its own host name).

From level 5 or less: the setup wizard asks once for CUCM's address and account, as at a first install, and the login
page takes the place of the page that listed the applications. Until the wizard is done, the applications are reached
with "Navigation", or at their own addresses (`https://<host>/pdm/`...), as before.

## Commands

The service's, as its system user (`sudo -u cisco-apps cisco-apps ...`):

```bash
cisco-apps setup-code           # a one-time code that opens the setup wizard (an hour), when nobody can log in
cisco-apps settings             # every setting, and where it comes from (never the password)
cisco-apps check                # test CUCM and the database
cisco-apps admins               # who may log in, and how each password is checked
cisco-apps admins test USER     # check one password with CUCM, as the login page does (asks for it)
```

The host's, for the installers (as root, but the ones that only print):

```bash
cisco-apps-update               # fetch the missing CUCM images, make the private sockets' folders
cisco-apps-update --images      # fetch all of CUCM's images again
cisco-apps-update --check       # check the product files and images; writes nothing
cisco-apps-update --require 7   # exit 0 if this cisco-apps gives level 7 or later (for installers)
cisco-apps-update --site        # svc: the host's Apache sites (for installers)
cisco-apps-update --host        # svc.example.net
cisco-apps-update --probe NAME  # "trusted" or "untrusted", then the SHA-256 of NAME's certificate (port 8443)
cisco-apps-update --version     # cisco-apps 1.1.0 (level 7)
```

`cisco-apps-update` also writes `/var/www/cisco-apps/index.html`, a copy of CUCM's own root page with the applications'
list: Apache shows it at `https://<host>/` only while the service does not run.

The log: `journalctl -u cisco-apps` (logins, refusals, each setting changed and by whom; never a password).

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install -e .[test]
.venv/bin/python -m pytest
```

`cisco-apps-update` uses Python's standard library only (3.11 or later). The tests use a fake CUCM (`tests/fakes.py`); they
need bash for the installer's and `openssl` for the certificates' (skipped without them).
