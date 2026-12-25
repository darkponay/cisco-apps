# Cisco Apps

cisco-apps: the foundation of a host of Cisco applications, and its root page, `https://<host>/`, a copy of CUCM's own root page that lists the applications installed on that host (Cisco PDM, Cisco UMB, Cisco PRC, Cisco CLM, Cisco STM and the ones to come).

cisco-apps is installed first, and every application requires it: it installs every Debian package
the applications need (their installers install none) and sets up their prerequisites (Apache, its
modules, the host's two sites and their `.d` folders, Python, CUCM's images), so that each
application's installer adds only its own pieces (see "For applications"). The applications are
optional and independent of each other: each one is installed after cisco-apps, from its own public
repository, with its own `deploy/install.sh` (Cisco PDM: `https://github.com/darkponay/cisco-pdm`;
Cisco UMB: `.../cisco-umb`; Cisco PRC: `.../cisco-prc`; Cisco CLM: `.../cisco-clm`; Cisco STM:
`.../cisco-stm`).

CUCM's `https://<publisher>/` lists its "Installed Applications", each a link to its own pages, and a
Notice. This page does the same for the host's applications. Each application's installer writes one
product file, `/etc/cisco-apps.d/<application>.toml`, and runs `cisco-apps-update`, which rebuilds the
page. The page is static: Apache serves it whatever runs on the host, and it lists an application
whether its service is up or not.

> Status: in use. Cisco PDM, Cisco UMB and Cisco PRC require level 3, Cisco CLM level 4,
> Cisco STM level 5.

## How the page is made

- `cisco-apps-update` reads every `/etc/cisco-apps.d/*.toml`, checks it (see "Product files"), and
  writes `/var/www/cisco-apps/index.html` and `root.css` from `share/`. A file it cannot use is left
  out, with a warning: one application's mistake never takes the page away from the others.
- The applications are listed by `order`, then by name. Each one's notice is a paragraph of the
  Notice box, followed by the same last line as CUCM-style pages: "The Cisco images on these pages
  come from the CUCM publisher's own theme files."
- Its logo and favicon are CUCM's own (see "CUCM's images"). While they are missing (no publisher
  set, CUCM out of reach), the logo's place stays empty, of the logo's size.
- Every text is HTML-escaped, and every address must be a path of this host (it starts with one
  "/"): no other host, no `javascript:`. The page holds no script and no inline style, under the
  same security headers as Cisco PDM's pages (`deploy/apache/cisco-apps-ssl.conf`).
- It writes each file atomically (a temporary file, then a rename), one installer after the other
  (a lock): two installers may run it at once.

## Product files

One file per application, written by its installer, `/etc/cisco-apps.d/<application>.toml`, mode 0644,
owned by root. Its name is the application's own (`cisco-pdm.toml`), in lower case. The application is
listed while its file is there: an uninstall removes it.

| Key | | |
|---|---|---|
| `name` | required | The application's full name, as the list shows it (up to 100 characters). |
| `url` | required | Its link: a path of this host, e.g. `/pdm/about` (as CUCM's link opens its administration's home page, through its login page). |
| `order` | optional | Its place in the list, 0 to 9999 (default 100); then by name. |
| `notice` | optional | Its paragraph in the Notice box (up to 2000 characters, one line). |

Any other key is ignored, with a warning (`logo` and `favicon` included: the images are cisco-apps'
own).

cisco-apps knows its applications: `share/products/` holds a preset for Cisco PDM (`cisco-pdm.toml`:
"Cisco Phone Directories Manager", `/pdm/about`, order 10), Cisco UMB (`cisco-umb.toml`: "Cisco
Unified Messaging Bridge", `/umb/about`, order 20), from level 2, Cisco PRC (`cisco-prc.toml`: "Cisco
Phone Remote Control", `/prc/about`, order 30), from level 4, Cisco CLM (`cisco-clm.toml`: "Cisco
Certificate Lifecycle Manager", `/clm/about`, order 40) and, from level 5, Cisco STM (`cisco-stm.toml`:
"Cisco SIP Trunk Manager", `/stm/about`, order 50), with their notices. Their product files then need no
key; a key they set wins over the preset's. Cisco PDM's, for example:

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
3. makes `/etc/cisco-apps.d/` (the product files) and `/var/www/cisco-apps/` (the page, and `cucm/`
   for CUCM's images);
4. reads the certificate the publisher presents on port 8443. If this system's authorities do not
   trust it, it shows its SHA-256 fingerprint: compare it with the one Cisco Unified OS Administration >
   Security > Certificate Management shows ("tomcat" certificate), and accept it only if they are
   identical. It is then the only certificate trusted for CUCM's images;
5. writes its settings, `/etc/cisco-apps/cisco-apps.toml` (the host's name, the publisher, the accepted
   fingerprint; no secret);
6. Apache: enables the modules of level 1 and places the host's two sites, named after the host's first
   label: `sites-available/svc.conf` (80) and `svc-ssl.conf` (443) for `svc.example.net`, with their
   folders `svc.d/` and `svc-ssl.d/`, and its own two snippets, `svc.d/cisco-apps.conf` (port 80 sends
   `/` to HTTPS) and `svc-ssl.d/cisco-apps-ssl.conf` (the page at `/`, the images at `/cisco-apps/cucm/`).
   An Apache file that differs is shown and replaced (kept as `.bak`) only if you say so. It warns if
   another site answers for the host's name, or Debian's `000-default` would answer first, and offers
   to disable it; enables the two sites; `apache2ctl configtest`, then a restart; says which
   certificate the HTTPS site uses (Debian's self-signed one makes browsers warn);
7. fetches CUCM's images and rebuilds the page (`cisco-apps-update --images`).

Then install the applications you want, in any order, each with its own `deploy/install.sh` (its
README.md): Cisco PDM, Cisco UMB, Cisco PRC.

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
is shown to be accepted). The product files are left as they are; the images are fetched again and the
page rebuilt. Before any change, it reads the applications' snippets: while one sets its HTTPS marker
and the snippets do not remove the one clients send (see "For applications"), it stops; update that
application first. It warns, and goes on, when two snippets of a site proxy to the same backend host
through different sockets: one application would answer for the other (update the one whose URL does
not have its own host name).

## Commands

```bash
cisco-apps-update               # fetch the missing CUCM images, rebuild the page (as root: installers run it)
cisco-apps-update --images      # fetch all of CUCM's images again, rebuild the page
cisco-apps-update --check       # check the product files and images, say what the page would list; writes nothing
cisco-apps-update --require 5   # exit 0 if this cisco-apps gives level 5 or later (for installers)
cisco-apps-update --site        # svc: the host's Apache sites (for installers)
cisco-apps-update --host        # svc.example.net
cisco-apps-update --probe NAME  # "trusted" or "untrusted", then the SHA-256 of NAME's certificate (port 8443)
cisco-apps-update --version     # cisco-apps 0.5.0 (level 5)
```

## Development

```bash
python3 -m pytest
```

The command uses Python's standard library only (3.11 or later); the tests need pytest (and `openssl`
for the certificate tests, skipped without it).
