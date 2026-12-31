# Reference of Voice Apps

Where everything is, and how Voice Apps behaves exactly. To do something: [Use](use.md). When something is wrong:
[Troubleshoot](troubleshoot.md).

## Settings

They are set on the pages, and kept in the database. `voice-apps settings` lists them with the names of the second
column.

| Page and field | Setting | Default | Values |
|---|---|---|---|
| **System > CUCM Settings**, "CUCM Publisher" | `cucm.publisher` | none | a full name or an IP address, without `https://`, port or path. Required |
| "AXL Account" | `cucm.api_user` | none | the user ID of a CUCM application user, 128 characters at most, without quotation marks, "\\" or ":". Required |
| "AXL Account Password" | "the password" | none | typed twice, 200 characters at most, never shown again. Required |
| "AXL Version" | `cucm.axl_version` | 15.0 | two numbers, such as 15.0 or 14.0 |
| "CUCM Certificate" | `cucm.ca_pem` | empty: this server's authorities | one or more certificates in PEM format, 64 KB at most |
| **System > Administrator Access**, "Administration Groups" | `web.admin_groups` | "Standard CCM Super Users" | exact names of CUCM access control groups, one per line, 100 at most |
| "Administrator Accounts" | `web.admin_users` | empty | CUCM user IDs, one per line, 100 at most |
| "Administrator Refresh" | `web.admin_refresh_seconds` | 60 | 30 to 300 seconds: the interval between two reads of the administrators, and of the users, in CUCM |
| **System > User Access**, "User Groups" | `web.user_groups` | empty: no users | exact names of CUCM access control groups, one per line, 100 at most |
| "Applications" | `web.user_apps` | none | the installed applications whose product file says `users = true` |
| **System > General Settings**, "Time Zone" | `web.timezone` | empty: the server's | an IANA name, such as Europe/Paris |

- A value that is the default is not kept in the database. If a later version has another default, that one then counts.
- "Also Trusted", in **System > CUCM Settings**, is not a field. It is CUCM's new certificate, given by the
  application that renewed it (CLM). A new publisher or certificate saved there removes it.
- One of "Administration Groups" and "Administrator Accounts" must hold a name.

The applications get the publisher, the AXL version, the certificates and the time zone. Only an application whose
product file says `cucm_password = true` also gets the AXL account and its password. Today: PDM and PRC. Only one whose
product file says `cucm_phones = true` gets CUCM's phones, with their users and their addresses. Only one whose product
file says `connected_systems = true` gets the connected systems, with their passwords and tokens.

**System > Connected Systems** keeps one entry for each system. They are not in `voice-apps settings`.

| Field | Kind | Values |
|---|---|---|
| "Name" | both | 50 characters at most. Two systems cannot have the same name, whatever the case. Required |
| "Address" | both | `http://` or `https://`, a name or an IP address, and the port if it is not the usual one. No path, no user. Required |
| "Access Token" | Home Assistant | a long-lived access token, 2000 characters at most, never shown again. Required |
| "Authentication" | HTTP | none; "User and Password" (HTTP Basic); "Token (Bearer)"; "Header" (a header of the device's own) |
| "User or Header Name" | HTTP | the user, without ":"; or the header's name: letters, digits and "-" |
| "Password, Token or Header Value" | HTTP | 2000 characters at most, never shown again. Required with an authentication |
| "Check the Certificate" | both | yes by default, by the authorities that this server trusts. Always yes with `http://` |

## Configuration file

Two files on the server. No page changes them, and neither holds a secret.

**`/etc/voice-apps/voice-apps.toml`** is written by the installer. Run the installer again to change the publisher.

| Key | Meaning |
|---|---|
| `host` | the server's full name. It cannot be changed by the installer |
| `publisher` | the CUCM publisher that the pages' images come from; empty: none |
| `publisher_sha256` | the certificate accepted for these images; not there when this server's authorities trust it |

**`/etc/voice-apps/install.toml`** is written once by the installer, then it is yours. It says whose GitHub
repositories may be installed: see [What is accepted](#what-is-accepted).

```toml
owners = ["darkponay"]
```

## Which links

| Link | What is installed |
|---|---|
| The repository: `https://github.com/<owner>/voice-pdm` | its latest release; its default branch while it has no release |
| Its releases: `.../releases`, `.../releases/latest`, `.../tags` | its latest release |
| One release: `.../releases/tag/v0.3.0` | this release |
| A file of a release: `.../releases/download/v0.3.0/<file>`, `.../archive/refs/tags/v0.3.0.zip` (or `.tar.gz`) | this release. The file itself is not used |

- As the browser shows them, or without `https://`, with `www.` or `.git`. Capital letters do not matter in the names of
  the owner and of the repository.
- A release is a tag of the form `vX.Y.Z`. The latest one has the highest number. Other tags are ignored.
- **Check for Upgrades** reads the repository that each application was installed from, as `sources.json` keeps it. When
  it does not name it (installed by hand, for example), or when its owner is not in `install.toml` any more, it is the
  repository of its name, of the first owner in `install.toml` who has one.
- An upgrade is a higher version number. A repository that changed under the same number offers nothing.
- Every other link is refused, that of a branch or of a commit too. At a repository's address, GitHub also shows the
  commits of the copies (forks) that anybody makes of it.

## What is accepted

What is installed runs as root on this server, and every administrator may ask for it. So:

- **Only the GitHub accounts of `/etc/voice-apps/install.toml`.** To allow another one, add its name to the list, as
  root: `owners = ["darkponay", "example"]`. It counts at once. Name only accounts that you trust. Remove one that is
  renamed or deleted on GitHub: anybody can then take its name.
- **Only what is made for Voice Apps.** The repository's name, its `pyproject.toml` and its release must agree. The
  exact rules: [What Voice Apps expects of an application](developers/contract.md).
- **Never an older version** over a newer one. The same version may be installed again: that repairs it.
- **Not an application that needs a newer Voice Apps**, until Voice Apps is upgraded. Not one that does not use this
  login.
- **Only what the page showed.** If the link leads to another commit in the meantime, nothing is changed.
- **One installation at a time**, and only with enough free disk space: 300 MB and, for an upgrade, the size of what is
  copied, a second Python environment, and three times the database.

Nothing of a repository runs before **Install**. The Python libraries come from PyPI, in their latest compatible
versions: the commit shown does not name them.

| Limit | Value |
|---|---|
| to read a link, on the page | 18 seconds |
| to look for the upgrades of all that is installed | 16 seconds, four repositories at once |
| to fetch the code, during the installation | 5 minutes |
| for the application's own installer | 2 hours, then it is stopped |
| for the new service to settle | it must answer for 30 seconds in a row, within 90 seconds |
| for the log of an installation | 1 MB. The page shows its last 64 KB; the [file](#files-and-folders) has the rest |

## Backups and the way back

Before an installation changes anything, the version in service is copied to `/var/backups/voice-apps/<application>/`.
There is one copy per application: the last version that ran.

| In the copy | Not in the copy |
|---|---|
| its code and its Python environment (`/opt/<application>/src`, `venv`) | `/etc/<application>/config.toml` |
| its systemd unit; for STM, Asterisk and its unit too | your changes made with `systemctl edit` |
| its files in Apache's two folders; for Voice Apps, the two sites too | the other files of `/etc/apache2` |
| its product file; for Voice Apps, `/etc/voice-apps/voice-apps.toml` | `/etc/voice-apps/install.toml` |
| its database | the other files of `/var/lib/<application>` |

What happens then:

- **The new version does not run.** The copy is put back, once, and the page says so. The database is put back only if
  the new version had changed its format, or if it cannot be read any more. What was written since the copy is then in
  `failed/database-<date>`.
- **It was the first installation.** The application is taken out: its code, its Apache files, its product file. Its
  settings and its database stay for the next try. So do its unit file, its system user and its command in
  `/usr/local/bin`: the next installation uses them again.
- **The new version runs, but something else failed.** It is not undone. The page gives the reason: correct it, then
  install again.
- **Apache refuses its configuration.** The application's files there are put back, or removed when they are new. The
  other applications go on.
- **"Interrupted"**: the server restarted during the installation. Nothing was put back. Look at the application, then
  install it again.
- **The version in service does not answer, or stops again and again.** It is not copied: the copy of the last good one
  stays.

What was replaced is in the folder `failed` of the copy, for 30 days. After several tries, it holds the files of the
last one, and every database.

The copies are for root only, because the databases hold passwords. (CLM's holds those of the servers, and the key of
its own certificate authority.) You may delete the copy of an application that runs well:
`rm -r /var/backups/voice-apps/voice-xxx`.

These copies are for a failed upgrade only: they are on the same disk. Your own backup of the server should hold `/etc`,
`/var/lib` and `/opt`.

## Files and folders

| Path | What it is |
|---|---|
| `/opt/voice-apps/src`, `/opt/voice-apps/venv` | the code, and its Python environment |
| `/usr/local/bin/voice-apps` | the service's command (a link into the environment) |
| `/usr/local/sbin/voice-apps-update` | the command for the images and the private sockets (a link into the code) |
| `/usr/local/sbin/voice-apps-install` | the command that installs (a file of its own) |
| `/etc/voice-apps/` | the two [configuration files](#configuration-file) |
| `/etc/voice-apps.d/<application>.toml` | the installed applications' product files. An application is in the menu while its file is there. [What is in it](developers/contract.md#the-product-file) |
| `/var/lib/voice-apps/voice-apps.db` | the database: the settings, the AXL account's password, the connected systems with their passwords and tokens, the failed logins, the last login of each account. Its folder is the service's alone (mode 700) |
| `/var/lib/voice-apps/phones.db` | a copy of what was read of CUCM's phones, end users and application users for the applications: names, descriptions, numbers, languages. It is not in the [copies](#backups-and-the-way-back). With the service stopped, you may delete it: it is made again |
| `/var/lib/voice-apps-install/state.json`, `log` | the last installation, as the page shows it |
| `/var/lib/voice-apps-install/sources.json` | the repository of each application that was installed from a link |
| `/var/backups/voice-apps/<application>/` | the [copies](#backups-and-the-way-back), root's alone (mode 700) |
| `/var/www/voice-apps/cucm/` | CUCM's images. [Which ones](developers/contract.md#cucms-images) |
| `/var/www/voice-apps/index.html`, `root.css` | the page shown while the service is stopped |
| `/etc/systemd/system/voice-apps.service` | the service |
| `/etc/systemd/system/voice-apps-install.socket`, `voice-apps-install@.service` | what the pages ask to install |
| `/etc/tmpfiles.d/voice-apps.conf` | makes `/run/voice-apps.d` again at each start of the server |
| `/run/voice-apps/http.sock` | where Apache reaches the service |
| `/run/voice-apps.d/<application>/apps.sock` | where each application asks who is logged in. Only its own system user can |
| `/run/voice-apps-install.sock` | where the pages ask for an installation |
| `/etc/apache2/sites-available/svc.conf`, `svc-ssl.conf` | the two sites, ports 80 and 443 |
| `/etc/apache2/svc.d/`, `/etc/apache2/svc-ssl.d/` | what each application adds to these sites |
| `/var/log/apache2/svc-*.log` | Apache's logs |

`svc` is the first part of the server's name. A file that an installer replaced may be beside the new one, with `.bak`
or `.old` at its end.

## Network

| From | To | Port | For |
|---|---|---|---|
| the administrators' and the users' browsers | this server | TCP 443 | every page |
| the same browsers | this server | TCP 80 | `/` and `/voice-apps/` are sent to HTTPS. The other paths are the applications': phones and servers may use them without HTTPS |
| this server | the CUCM publisher | TCP 8443 | AXL (the groups, application users' passwords, the phones), UDS (end users' passwords), RisPort70 (the phones' addresses), the images |
| this server | the CUCM publisher | TCP 443 | one image, `ciscologo.gif` |
| this server | each connected system | the port of its address | **Test Connection**, and the applications that use it |
| this server | GitHub (`github.com`) | TCP 443 | only when a link is read, somebody clicks **Check for Upgrades**, or something is installed |
| this server | PyPI (`pypi.org`, `files.pythonhosted.org`) | TCP 443 | the Python libraries, during an installation |
| this server | the Debian mirror | its own | only when the installer of Voice Apps misses a package |

The service itself listens on no port: Apache reaches it on a Unix socket.

Voice Apps reads the groups in CUCM every 60 seconds: a few short AXL requests. When CUCM does not answer, it tries
again every 30 seconds.

It reads the phones only when an application asks for something younger than what it has, once for all of them:

| What | How often at most | Kept |
|---|---|---|
| the phones, their lines, the users and the application users who control them, the end users' names, the phones' languages | each list once a minute; the applications ask every 15 minutes | in memory and in `phones.db` |
| the addresses that the phones are registered with | 2 questions a minute, of 1000 phones each. CUCM allows 15 a minute, for all the programs that ask it | in memory only |

**Behind a proxy.** git's own settings are not used. The installations take the proxy from the variables `http_proxy`,
`https_proxy` and `no_proxy`:

- on the command line, from root's shell;
- from the pages, from the two units: `voice-apps.service` (for **Next**) and `voice-apps-install@.service` (for
  **Install**). Give them the variables with `systemctl edit voice-apps.service` and
  `systemctl edit voice-apps-install@.service`:

  ```ini
  [Service]
  Environment=https_proxy=http://proxy.example.net:3128
  Environment=http_proxy=http://proxy.example.net:3128
  Environment=no_proxy=cucm-pub.example.net
  ```

  Then `systemctl restart voice-apps`. This was not tried on a server.

In `voice-apps.service`, `no_proxy` must name the CUCM publisher as in **System > CUCM Settings**: else the
connections to CUCM use the proxy too. The connected systems are always asked directly, without the proxy.

## The service and Apache

**The service `voice-apps`** runs as the system user `voice-apps`. systemd starts it with the server, and again 5
seconds after a fault. It may write in `/var/lib/voice-apps`, `/run/voice-apps` and `/run/voice-apps.d` only. Your own
changes to the unit go in `systemctl edit voice-apps`: an upgrade replaces the unit file.

Its state, for a monitoring tool: `GET /health` on `/run/voice-apps/http.sock`. HTTP 200 when CUCM is set up and the
last read of CUCM worked, else 503. The answer is explained in [First checks](troubleshoot.md#first-checks). Apache does
not publish it. From outside, ask for `https://svc.example.net/`: 200 is the login page, 503 the page that says that the
service is stopped.

**Apache** has two sites, named after the first part of the server's name:

| Site | Port | What it does |
|---|---|---|
| `svc` | 80 | sends browsers to HTTPS, and serves the applications' paths for phones and servers |
| `svc-ssl` | 443 | the login page, Voice Apps' pages, and the applications |

- Each application adds a file to `svc.d/` and one to `svc-ssl.d/`. It never changes the two sites. Your own additions
  belong in a file of your own in these folders: the installers replace theirs. Apache reads the files in alphabetical
  order: to be read after the applications', yours needs a name such as `zz-local.conf`.
- A site file that you changed is kept at upgrades. The installer shows the difference when it is run by hand.
- The certificate is named in `svc-ssl.conf`, by `SSLCertificateFile` and `SSLCertificateKeyFile`. Add HSTS (the header
  `Strict-Transport-Security`) only once the server has a certificate that the browsers trust: with a self-signed one,
  they would refuse the site.
- Do not add a redirection of the whole port 80 to HTTPS: phones and mail servers do not follow it. A comment in
  `svc.conf` says how to except their paths.
- Apache's HTTPS log holds the addresses without what follows a "?". So does the log of port 80 for the paths of phones
  and servers that carry data there.
- Browsers may keep CUCM's images for a day.

The rules that the applications follow there: [Apache](developers/contract.md#apache).

## Passwords and security

- **The password of whoever logs in** goes from the browser to Apache by HTTPS, then to CUCM by HTTPS, once per login.
  It is not stored, and not in any log.
- **The AXL account's password** is in the database, as it is: Voice Apps needs it to read CUCM. The database can be
  read by the system user `voice-apps` and by root only. No page and no command shows it. Copies of it: the backup of
  Voice Apps, and the databases of PDM and PRC, which keep the last settings so as to work without Voice Apps.
- **CUCM's certificate** is always checked, name and dates included.
- **The passwords and the tokens of the connected systems** are in the database too, as they are, because a device wants
  them as they are. No page and no command shows them. Copies of them: the backup of Voice Apps, and the databases of
  the applications that get them. Each such application gets all of them. With an `http://` address, they cross the
  network without encryption.
- **A connected system whose certificate is not checked** can be replaced by another machine of the network, which then
  gets its token. Give each token as few rights as its use needs.
- **A user** never gets a page of Voice Apps Administration, nor of an application that is not open to users. Voice Apps
  checks it at each click. What a user sees inside an application is that application's own work.
- **A new administrator** is shown on the page, and confirmed by a second click, before the groups are saved.
- **Every administrator can install software** that runs as root, from the accounts of `install.toml` only. To forbid
  it: [The installations](use.md#the-installations).
- **A session** is known by a cookie that scripts cannot read and that is sent by HTTPS only. Apache removes it from the
  requests to an application that does not use this login.
- **The login page says the same** for a wrong password, an unknown account and a missing role, and not before 1.5
  seconds: it does not tell who is an administrator, or a user.

How many wrong passwords reach CUCM, and how long a session lasts: [The login](use.md#the-login).

## What the installer does

`deploy/install.sh` is run by hand the first time, then by `voice-apps-install` at each upgrade. In this order:

1. It checks that this is Debian 13, and that it runs as root.
2. It asks for the server's full name, or reads the one saved. It names the two Apache sites after the first part of it.
3. It reads the applications' files in Apache. It warns when two of them would answer for each other. It stops when
   one lets a client pretend that its request came by HTTPS.
4. It installs the Debian packages that are missing, for Voice Apps and for every application. The last two lines are
   what compiles STM's Asterisk:

   ```
   python3 python3-venv apache2 ssl-cert git ca-certificates curl sudo
   build-essential pkg-config patch bzip2 libedit-dev libjansson-dev libsqlite3-dev
   libssl-dev libsrtp2-dev libxml2-dev uuid-dev
   ```

   Debian's `sudo` lets the members of the group `sudo` become root. The installer adds nobody to this group.
5. It uses the code of `/opt/voice-apps/src`. Run from another folder, it first copies that folder there. It makes the
   command `voice-apps-update`.
6. It makes `/etc/voice-apps.d/` and `/var/www/voice-apps/`.
7. It asks for the CUCM publisher of the images, and reads its certificate. If this server does not trust it, it shows
   its SHA-256 and asks.
8. It writes `/etc/voice-apps/voice-apps.toml`.
9. It makes the system user, the Python environment and the database's folder. It fetches CUCM's images.
10. It installs and starts the service. If the service does not start, it stops there: Apache serves what it served.
11. Apache: it enables the modules `alias`, `headers`, `proxy`, `proxy_http`, `setenvif` and `ssl`, writes the two
    sites and their folders, adds `www-data` to the group `voice-apps`, enables the sites, checks them, and restarts
    Apache. If Apache refuses the files, they are taken back.
12. It installs what installs the applications: the command, its two units, its folders, and `install.toml` if it is
    not there. The socket of the pages is enabled the first time only.
13. It prints a setup code, if CUCM is not set up yet.

| Option | What it does |
|---|---|
| `--dry-run` | says what each step would do, and changes nothing. Any user may run it |
| `--host NAME` | the server's full name, not asked |
| `--publisher NAME` | the CUCM publisher of the images, not asked; `""`: none |
| `--repo URL` | another repository to clone, when the script is run alone, without its repository |
| `--help` | the text at the top of the script |

Without a terminal it asks nothing, and takes the default of each question: a changed site file is kept, its own two
files are replaced, an unknown certificate is not accepted.
