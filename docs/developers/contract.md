# What Voice Apps expects of an application

The exact rules, for the developer of an application that Voice Apps installs. This document is a reference: look up a
rule, a name, a limit or a message in it.

- To write an application step by step, read the [guide](README.md). A complete small one is in [example](example/).
- To make its pages, read [pages.md](pages.md).

In the examples, your application is `voice-xyz`, its address is `/xyz/`, and the server is `svc.example.net`. `<site>`
is the first part of the server's name: `svc`. `<name>` is your application's full name, as its product file gives it.

`voice-apps-install` is the command that installs the applications. The page **Software Upgrades > Install/Upgrade**
uses the same command: **Next** shows what a link gives, **Install** installs it.

The tables say how each rule is checked:

| Checked | Meaning |
|---|---|
| before | `voice-apps-install` reads your repository and refuses it. Nothing of the repository is run, nothing is changed |
| after | It is looked at once your installer has ended. The installation is undone, or a line is shown under its result |
| no | A convention: nothing checks it. The table says what goes wrong |

## In one page

1. The repository is public on GitHub, `https://github.com/<owner>/voice-xyz`. The server allows its owner.
2. `pyproject.toml` holds `name = "voice-xyz"` and `version = "1.2.3"`.
3. The tag `v1.2.3` is on the commit whose version is 1.2.3.
4. `deploy/install.sh` holds the line `VOICE_APPS_LEVEL=12`. It asks nothing. It ends with 0 only when all is done, else
   with a line `error: ` and one sentence.
5. It leaves the code in `/opt/voice-xyz/src` (a new folder), the Python environment in `/opt/voice-xyz/venv`, the
   service, two Apache files and the product file, each with its exact name.
6. The service `voice-xyz.service` runs as the system user `voice-xyz`. It is enabled, and restarted by each
   installation. It answers `GET /health` on `/run/voice-xyz/http.sock`, whatever the state of CUCM and of Voice Apps.
7. The product file `/etc/voice-apps.d/voice-xyz.toml` holds `name`, `url` and `shared_login = true`.
8. The two Apache files remove the marker header from the browsers' requests. The HTTPS one also sets it, lets the
   login's cookie through, and proxies to `http://voice-xyz/ui/`.
9. Each page asks Voice Apps whose session it is, through the library `voiceapps_client`, at each request.
10. The database is a SQLite file that `voice-xyz` can read. A version that changes the tables raises
    `PRAGMA user_version`.

Voice Apps itself does not change: it does not need to know your application.

## The repository and its link

| Rule | Checked | When it is not kept |
|---|---|---|
| It is on github.com, and public | before | `GitHub has no public repository at this address.` |
| Its name is `voice-` and 2 to 20 small letters or digits. No second hyphen | before | `This repository is not an application of this server: its name must be voice-...` |
| Its owner is in `owners` of `/etc/voice-apps/install.toml`, on the server | before | `This server does not install software from <owner>. The owners it allows are in /etc/voice-apps/install.toml, on the server.` |
| A release is a tag `v` and three numbers of 1 to 4 digits: `v1.2.3` | before, for the link of a release | `<tag> is not a release of an application: their names are of the form v1.2.3.` From the repository's link, another tag is ignored without a message |
| The tag and the version agree | before | `The release v1.2.3 holds version 1.2.2: its files were not changed for it.` |
| The version is not older than the one installed | before | `<name> 1.3.0 is installed: an older version, 1.2.3, is not installed over it.` The same version is accepted: a repair |
| All the files can be fetched in 18 seconds | before, on the page | `GitHub did not answer in time. Try again later.` The command line waits 300 seconds |
| No symbolic link leads out of the repository | before your installer runs; **Next** does not see it | `Failed: unexpected error: ... Nothing was changed.` |
| No git submodule | no | Its folder is empty on the server, without a message |
| No Git LFS | no | The files installed are LFS's small pointers, not the contents |
| `deploy/install.sh` has LF line ends | no | bash stops on it. All the present repositories hold `* text=auto eol=lf` in `.gitattributes` |

How the version is chosen:

- Only the tags count. A "Release" object of GitHub is neither needed nor read.
- The repository's link gives the tag with the highest number: `v0.10.0` comes after `v0.9.0`.
- Without any tag of this form, it gives the default branch, whatever its name.
- As soon as there is one such tag, no link leads to a branch any more. To publish is then to push a tag.
- **Check for Upgrades** offers the version chosen in this way, when its number is higher than the installed one. A
  change published under the same number is offered to nobody. A version whose level is refused is named,
  without a link.
- What is installed is the commit that was shown. If it changed meanwhile, nothing is installed:
  `This version changed on GitHub since it was shown.`

Only the files are taken, without the history. Those marked `export-ignore` in `.gitattributes` are left out.

Before the installation, three files are read: `pyproject.toml`, `deploy/install.sh`, and, when it is there,
`deploy/voice-apps/voice-xyz.toml`. Of the last one, only `name` is read, to show it on the page. Without it, the page
shows `voice-xyz`. A mistake in any other file is only seen once your installer runs.

To try a version before it is published, on a test server, as root: `voice-apps-install --folder /root/voice-xyz`. It
needs no owner, no tag and no GitHub. It copies the folder without `.git`, `.venv`, `__pycache__` and `.pytest_cache`.
Everything else comes with it, a `config.toml` or a database of your own too.

Which links the page accepts: [Which links](../reference.md#which-links).

## pyproject.toml

| Rule | Checked | When it is not kept |
|---|---|---|
| The file is at the root, and is valid TOML | before | `This repository is not an application of this server: its pyproject.toml is missing, or names none.` |
| `[project] name` has the form `voice-xyz` | before | The same message |
| `name` is the repository's name | before | `This repository is not an application of this server: voice-xyz holds voice-abc.` |
| `[project] version` is three numbers of 1 to 4 digits, written there. Never `dynamic` | before | `This repository is not an application of this server: it gives no version of the form 1.2.3.` |
| No number of the version begins with a zero: `1.2.3`, not `1.02.3` | no | pip writes the version in its own way: the version installed is no longer the one expected |
| The package installs under this name in `/opt/voice-xyz/venv` | no | The page always says `It is not on this server yet.`, and **Installed Applications** shows no version |
| `dependencies` does not name `voice-apps-client`, the library's package | no | It is on no package index: pip does not find it, or takes a stranger's package of this name |

Nothing else of the file is read. Python on the server is 3.11 or later.

## deploy/install.sh

### What is read in it

| Rule | Checked | When it is not kept |
|---|---|---|
| The file is there. Its mode does not matter | before | `This repository is not an application of this server: it has no deploy/install.sh.` |
| It holds the line `VOICE_APPS_LEVEL=12`, alone: no space before it, no quote, no comment, no `readonly` or `export` | before | As a level below 6, on the next line |
| The level is 6 or more | before | `<name> 1.2.3 does not use this server's login: a newer version is needed.` |
| The level is the server's or less | before | `<name> 1.2.3 needs voice-apps level 12: upgrade Voice Apps first.` |

The first such line counts. What the level gives: [Levels](#levels).

### How it is run

| | |
|---|---|
| Command | `/bin/bash <a folder>/deploy/install.sh`, without an argument |
| System user | root |
| Current folder | `/` |
| The folder | Root's alone, and deleted at the end: nothing may go on using it. There is no `.git` in it |
| Input | Empty: a question gets no answer, and there is no terminal |
| Environment | `PATH`, `HOME=/root`, `LANG=C.UTF-8`, and `http_proxy`, `https_proxy`, `no_proxy` when the process that starts it has them. Nothing else |
| umask | 022 |
| Time | 2 hours at most. Then it is stopped, with all it started: `the installer had not ended after 2 hours: it was stopped` |
| From the pages | In the systemd unit `voice-apps-install@.service`: with a lower priority than the services (`Nice=10`), a `/tmp` of its own, and no proxy |
| Network | Its own affair. pip takes your dependencies from PyPI: Voice Apps has no package index and no cache |

Before it runs, Voice Apps has copied the version in service (see [Backups](#backups-and-the-way-back)). It has also
removed a Python environment without `bin/pip`, and moved a `.git` out of `/opt/voice-xyz/src`.

### What it may use

| Command | What it does |
|---|---|
| `voice-apps-update --require 12` | Ends with 0 when Voice Apps gives this level. Else with 1 and a reason. For `--require 13`: `error: this voice-apps gives level 12, level 13 is needed: update voice-apps` |
| `voice-apps-update --site` | Prints `<site>`, the name of Apache's two sites. Never work it out yourself |
| `voice-apps-update --host` | Prints the server's name: `svc.example.net` |
| `voice-apps-update` | Makes the private socket's folder, fetches CUCM's missing images. Run it after writing the product file |
| `voice-apps-update --check` | Reads the product files and says what is wrong in them; writes nothing |
| `runuser -u voice-apps -- /opt/voice-apps/venv/bin/voice-apps settings --ready` | Ends with 0 when CUCM is set up and answers Voice Apps. For an application that needs CUCM for its own work |

The full path of the first five is `/usr/local/sbin/voice-apps-update`.

### What it must do

| Rule | Checked | When it is not kept |
|---|---|---|
| Make every check before the first change | no | A change made before a failed check stays, and the page says `Nothing was changed.` |
| Replace `/opt/voice-xyz/src` by a new folder: copy beside, then rename. This is the first change that matters | no | With a copy over the old folder (or `git pull`), a failure is not undone, and the page says `Nothing was changed.` |
| Install the library, then your package, in `/opt/voice-xyz/venv` | after a failure: the version is compared | The new version does not count as running: it is undone |
| Run `systemctl enable voice-xyz` | no | All is well until the server restarts. Then your application is gone |
| Run `systemctl restart voice-xyz` | no, when your installer ends with 0 | The old process goes on, and the page says `Complete` |
| Write `/etc/voice-xyz/config.toml` only when it is not there | no | The administrator's changes are lost |
| Leave Apache with files it accepts | after | They are taken back: see [Apache](#apache) |
| Write the product file, mode 0644 | no | See [The product file](#the-product-file) |
| Work again on the same version (a repair), and after a try that left the system user, some files, the database | no | The next installation fails |
| Install no Debian package, enable no Apache module or site, change no file of the two sites | no | The other applications share them. Ask for a [new level](#changing-voice-apps-for-an-application) |

### How its output is read

The log keeps all of it, without colors, up to 1 MB. The page shows the end, 64 KB. Some lines have a meaning:

| Line | Meaning |
|---|---|
| It begins with `error: ` | The reason of the failure. The last such line counts, wherever it is. Without one: `the installer stopped (exit status 1)` |
| It ends with `kept as it is` or `not accepted` | It is also shown under the result: 20 lines at most, 300 characters each |
| Any other, `WARNING: ...` too | In the log only |

The exit status is 0 only when all is done.

### What Voice Apps does after it

1. It watches the service (see [The service](#the-service)).
2. It runs `apache2ctl configtest`. When Apache accepts its files, it reloads Apache, whether they changed or not.
   When Apache refuses them, it puts your two files back as they were, or removes them.
3. It asks `/health` whether the shared login answers your application, for 60 seconds at most.
4. It opens `https://svc.example.net` and your `url`. Any answer below HTTP 500 is good.

A failure in 3 or 4 is only a line under the result:

- `The shared login does not answer <name>: nobody can log in to it yet (on the server: systemctl status voice-apps).`
- `<name> does not answer at https://svc.example.net/xyz/about (HTTP 503): see Apache's error log on the server.`

### How an installation ends

| Case | What the page says |
|---|---|
| All is well | `Complete: <name> 1.2.3 is installed and running.` |
| It stopped before it replaced `src` | `Failed: <reason>. Nothing was changed.` |
| The new version runs, but your installer or Apache failed | `Failed: <reason>. <name> 1.2.3 runs: it is not undone. Install it again.` |
| The new version does not run, at an upgrade | `Failed: <reason>. <name> 1.2.2 was put back and is running.` |
| The new version does not run, at a first installation | `Failed: <reason>. <name> was removed again. Its settings and its data are kept.` If something could not be removed: `<name> does not run, and not all of it could be removed (the log says what).` |
| The previous version does not run either | `Failed: <reason>. <name> 1.2.2 could not be put back: <name> does not run. Its copy is in /var/backups/voice-apps/voice-xyz.` Without a copy: `There was no copy of it.` |
| The previous version runs, but a file or the database could not be put back | `Failed: <reason>. <name> runs, but not all of version 1.2.2 could be put back (the log says what). Install it again.` |

The reason is your installer's `error: ` line, or one of these:

- `<name> 1.2.3 does not stay in service`: your installer ended with 0, but the service does not stay up. The log has
  the last 30 lines of its journal;
- `Apache refuses its configuration (the log says why)`;
- `Apache does not start: no application can be reached (on the server: systemctl status apache2)`.

After a failure of your installer, the new version counts as running only when the service was restarted, and when the
Python environment holds the new version.

## The names

They all come from the application's name. The code of Voice Apps uses them as they are: another name is not found, not
saved, not put back.

| What | Name | May it change? |
|---|---|---|
| Repository, `name` of `pyproject.toml`, Python distribution | `voice-xyz` | no |
| System user | `voice-xyz`. Its main group may have another name | no |
| Service | `/etc/systemd/system/voice-xyz.service` | no |
| Code | `/opt/voice-xyz/src` | no |
| Python environment | `/opt/voice-xyz/venv` | no |
| Settings file | `/etc/voice-xyz/config.toml` | no |
| Product file | `/etc/voice-apps.d/voice-xyz.toml` | no |
| Apache's file, port 80 | `/etc/apache2/<site>.d/voice-xyz.conf` | no |
| Apache's file, port 443 | `/etc/apache2/<site>-ssl.d/voice-xyz-ssl.conf` | no |
| Private socket to Voice Apps | `/run/voice-apps.d/voice-xyz/apps.sock` | no: Voice Apps makes it |
| Backup | `/var/backups/voice-apps/voice-xyz/` | no: Voice Apps makes it |
| Apache's socket | `/run/voice-xyz/http.sock` | with `[web] listen_socket` of `config.toml` |
| Database | `/var/lib/voice-xyz/voice-xyz.db` | with `[database] path` of `config.toml` |
| Marker header | `X-Voice-Xyz-Https` | yes, but it keeps the form `X-...-Https` |
| Python module, command, `/usr/local/bin/voice-xyz` | `voicexyz`, `voice-xyz` in the present applications | yes |

`voice-apps` is the name of Voice Apps itself: no application may take it.

### The address

The address under the server's name, `/xyz/`, is free. It is written in four places, and nothing compares them:

1. `url` of the product file;
2. the Apache file of port 80;
3. the Apache file of port 443;
4. the address given to `set_up_common` (in the present applications: `[web] admin_base_url` of `config.toml`).

When the server's name differs in the fourth one, every form is refused: `Form refused (wrong origin).` When the path
differs, the links, the style sheet and the inactivity box do not work.

**Nothing checks that two applications have not the same address.** These are taken:

| Address | Application |
|---|---|
| `/` and `/voice-apps/` | Voice Apps |
| `/pdm/` | Phone Directories Manager (PDM) |
| `/umb/` | Unified Messaging Bridge (UMB) |
| `/prc/` | Phone Remote Control (PRC) |
| `/clm/` | Certificate Lifecycle Manager (CLM) |
| `/stm/` | SIP Trunk Manager (STM) |

The present installers write the server's names in their example files: `svc.example.net`, then the word `svc`,
everywhere in the file. If yours does the same, no address, folder or header of your Apache files may hold the word
`svc`.

### The ports

An application needs no TCP port: it listens on its Unix socket. These are taken on the server:

| Port | By |
|---|---|
| TCP 80, 443 | Apache |
| TCP and UDP 5060, TCP 5061 | STM: the telephone providers (default) |
| TCP 5071 to 5090 (or UDP, as set on its page) | STM: CUCM (default) |
| UDP 10000 to 10999 | STM: the sound of the calls (default) |
| TCP 8085, 8086, 8087 | PDM, UMB, PRC: only when their `listen_socket` is empty |
| TCP 8088 | CLM and STM: only when their `listen_socket` is empty |

## The product file

`/etc/voice-apps.d/voice-xyz.toml` puts your application in the **Navigation** menu, on the login page and on
**Installed Applications**. Your installer writes it. Root owns it, with mode 0644: Voice Apps' service must read it.
Without it, your application is in no menu, and nobody can log in to it.

```toml
name = "Xyz Manager"
url = "/xyz/about"
order = 60
notice = "XYZ does this, in one sentence."
shared_login = true
```

| Key | Type | Default | Limits | What it does |
|---|---|---|---|---|
| `name` | string | required | 1 to 100 characters, one line | The full name, everywhere it is shown. Without the word "Cisco": only Cisco's own products carry that name |
| `url` | string | required | `/`, then up to 300 characters among `A-Z a-z 0-9 . _ ~ % / + : @ = & ? # -`. Not `//` | The page that the menu and the login open: your About page |
| `order` | whole number | 100 | 0 to 9999 | The place in the menu; then by name. The present applications have 10, 20, 30, 40 and 50 |
| `notice` | string | empty | 2000 characters, one line | What it is, in one short sentence: shown on the login page. Your About page says the same |
| `shared_login` | true or false | false | | It uses the shared login. **Without it, no private socket is made and nobody can log in**: the login page says `<name> has its own login page: click Go.` |
| `cucm_password` | true or false | false | | It may read CUCM's account and password |
| `cucm_certificate` | true or false | false | | It may give CUCM's new certificate |
| `cucm_phones` | true or false | false | | It gets [CUCM's phones](#cucms-phones) |
| `connected_systems` | true or false | false | | It gets [the connected systems](#connected-systems), with their passwords and tokens |
| `users` | true or false | false | with `shared_login = true` only | It has pages for [users who are not administrators](#administrators-and-users). Never taken from a preset |

### The rights

The keys from `cucm_password` on are what your own product file says. Voice
Apps keeps no list of the applications that may have them. Take only what you need:

- `cucm_password`: your application works with CUCM itself, by AXL for example. All the applications share this account.
  When CUCM refuses the password, do not send it again and again: CUCM would lock the account for every application.
  CUCM's "Default Credential Policy" locks it after 5 wrong passwords in 30 minutes, for 30 minutes. Its "Enhanced
  Security Credential Policy" locks it after 3 in 15 minutes, until an administrator unlocks it. PDM and PRC try again
  after 35 minutes.
- `cucm_certificate`: your application renews CUCM's certificate. Only CLM does.
- `cucm_phones`: your application needs CUCM's phones, their lines, their addresses, or the end users. It then needs no
  password of CUCM for that. This data names people: keep it as you keep a password.
- `connected_systems`: your application asks Home Assistant or other devices. It gets all of them, not only those that
  it uses. The page of each system names your application beside "Given To".

- `users`: your application tells a user from an administrator, on every page. An administrator can then open it to
  users, in **System > User Access**. Write it only once your pages do so: see [Administrators and
  users](#administrators-and-users).

There is no limit of the administrators: each one may use every application.

### The presets

Voice Apps holds a preset for each of the five present applications, in `share/products/`: a file with the same keys.
Their product files need only `shared_login = true`. A key they set wins over the preset's. A preset alone lists
nothing.

A new application needs no preset: it writes all its keys itself.

### A mistake in it

A product file that cannot be used is left out. **Nothing fails**: `voice-apps-update` still ends with 0. It only prints
a warning, and Voice Apps' journal has it too:

```
warning: /etc/voice-apps.d/voice-xyz.toml is left out: <why>
```

`<why>` is one of these:

```
the file's name must be the application's name, in lower case, then .toml (e.g. voice-pdm.toml)
voice-apps is not an application's name
not valid TOML: ...
cannot be read: ...
name is missing                      (or url)
name must be a string                (or url, notice)
name is longer than 100 characters   (or notice: 2000)
name holds a control character (a line break, a tab...)
url must be a path of this host, starting with one "/" (e.g. "/pdm/about"): '...'
order must be a whole number from 0 to 9999
shared_login must be true or false   (or cucm_password, cucm_certificate, cucm_phones, connected_systems, users)
users = true needs shared_login = true: Voice Apps says who is a user
```

Another key is only ignored: `unknown key 'logo' is ignored`. Files that begin with `.` or do not end with `.toml` are
ignored without a message: a `.bak` beside does no harm.

While the file cannot be used, your pages say, with HTTP 503:

```
voice-xyz is not among the applications of this server now (its product file cannot be used?). Try again in a moment.
```

To be sure, read the output of the plain `voice-apps-update`:

- it has no `warning: ` line;
- its line `the shared login: ...` names `voice-xyz`. It does so only when the system user is there.

Without the system user, it says:

```
warning: voice-xyz uses the shared login, but there is no system user voice-xyz: its installer makes it, then runs this command again
```

`voice-apps-update --check` proves less: it does not look for the system user.

## The service

| Rule | Checked | When it is not kept |
|---|---|---|
| Its unit is `voice-xyz.service` | after | `<name> 1.2.3 does not stay in service`: undone |
| It runs as the system user `voice-xyz` | no | Voice Apps closes the connections of any other system user, but root: `The common login of this server does not answer ...` |
| It answers `GET /health` | after | Undone |
| The same process answers for 30 seconds in a row, 90 seconds after the end of your installer at the latest | after | Undone. So it must start in less than 60 seconds |
| It starts, and answers `/health`, without CUCM and without Voice Apps | no | A stopped CUCM would undo a good version |
| It is enabled (`WantedBy=multi-user.target`, `systemctl enable`) | no | It does not come back when the server restarts |
| It goes on when Voice Apps restarts: `After=voice-apps.service`, never `Requires=` | no | An upgrade of Voice Apps would stop it |
| It starts again after a crash: `Restart=on-failure` | no | One crash stops it until somebody looks |
| Its socket's folder is closed to the others: `RuntimeDirectoryMode=0750`, with Apache's `www-data` in the group | no | uvicorn opens the socket itself to everybody: only the folder protects it. Without `www-data`, Apache answers "Service Unavailable" |

### /health

- It is asked on `/run/voice-xyz/http.sock`, or on `[web] listen_socket` of `/etc/voice-xyz/config.toml`. When
  `listen_socket` is empty: on `[web] listen_host` (default 127.0.0.1) and `listen_port`.
- It must begin to answer within 5 seconds, and end within 10. Do not wait for CUCM in it.
- **Any HTTP status is a good answer**, 503 too: "I run, and I wait for CUCM".
- The body may be anything. When it is JSON, one key is read, `"login (voice-apps)"`. With another value than
  `"answers"` for 60 seconds, the page says that the shared login does not answer. Without this key, it says nothing.
- Do not publish it with Apache.

The present applications answer 200 or 503 with `"ready"`, `"login (voice-apps)"`, and what helps to find a fault:

```json
{"ready": true, "login (voice-apps)": "answers"}
```

### On a TCP port

When `listen_socket` is empty, any program of the server can reach the service, and can write the marker header itself.
Your `_https` must then also check that the request comes from Apache's address. In the present applications,
`[web] trusted_proxies` of `config.toml` gives these addresses.

## The database

| Rule | Checked | When it is not kept |
|---|---|---|
| It is one SQLite file, `/var/lib/voice-xyz/voice-xyz.db` or `[database] path` | no | What is elsewhere is not saved, and does not come back |
| The system user `voice-xyz` can read it | before an upgrade | Every upgrade is refused: `The installed version cannot be copied (the database /var/lib/voice-xyz/voice-xyz.db: ...).` |
| It stays small: it is read whole, in memory, in 10 minutes at most | before an upgrade | The same refusal |
| A version that changes the tables raises `PRAGMA user_version` | no | After a way back, the old version runs with the new tables |
| Your commands refuse to open it as root | no | Files that root leaves beside it (`-wal`, `-shm`) can stop the service and the upgrades |
| It is closed to the others: folder 0700, file 0600 | no | It may hold passwords, CUCM's too |

An application without a database is fine.

`user_version` alone decides whether the old database comes back. So:

- raise it at each change of the tables;
- raise it also when the same tables get another meaning, which the version before would not understand;
- when it was raised and the new version fails, what was written since the copy is no longer in service. It is kept 30
  days, in the backup's folder `failed`.

An older version must refuse a database with a higher `user_version` than its own.

## Backups and the way back

What the administrator sees: [Backups, and the way back](../reference.md#backups-and-the-way-back).

Before your installer runs, Voice Apps watches the version in service for 30 seconds. If it runs, it copies it to
`/var/backups/voice-apps/voice-xyz/`. If it does not, the copy of before stays. It stays too when systemd started the
service again 3 times or more, the last time less than 10 minutes ago.

| Saved, and put back | Not saved |
|---|---|
| `/opt/voice-xyz/src` and `/opt/voice-xyz/venv` | `/etc/voice-xyz/`, so `config.toml` |
| `/etc/systemd/system/voice-xyz.service` | A second unit, a timer, a drop-in of `systemctl edit` |
| The two Apache files | Another Apache file |
| The product file | `/usr/local/bin/voice-xyz` |
| The database, put back only when `user_version` changed | Another file of `/var/lib/voice-xyz/`, another folder of `/opt/voice-xyz/` |

Hence a new version must work with the `config.toml` of the version before, and leave it usable by that version.

The way back, in this order: stop the service, the files, the database, `systemctl daemon-reload`, start the service,
`voice-apps-update`, Apache when its files changed, 30 seconds of watching.

After a first installation that does not run, Voice Apps disables the service and removes the code, the Python
environment, the two Apache files and the product file. These stay, and your installer must accept them: the unit's
file, the system user, `/etc/voice-xyz/`, `/var/lib/voice-xyz/`, `/usr/local/bin/voice-xyz` (which leads nowhere).

An installation also needs 300 MB free on the disks of `/opt` and `/var/backups`. An upgrade needs more: the size of
what is copied, a second Python environment, and three times the database. Else nothing is changed:
`The disk of /opt is too full: 420 MB are needed, 310 MB are free.`

## Apache

Voice Apps owns the two sites, `<site>` (port 80) and `<site>-ssl` (port 443). Your application only adds one file to
the folder of each. These modules are on: `alias`, `headers`, `proxy`, `proxy_http`, `setenvif`, `ssl`.

`/etc/apache2/<site>.d/voice-xyz.conf`, port 80:

```apache
RequestHeader unset X-Voice-Xyz-Https early
RedirectMatch 301 "^/xyz(/.*)?$" "https://svc.example.net/xyz$1"
```

`/etc/apache2/<site>-ssl.d/voice-xyz-ssl.conf`, port 443:

```apache
RequestHeader unset X-Voice-Xyz-Https early
RedirectMatch 301 "^/xyz$" "/xyz/"

ProxyPass /xyz/static/cucm/ !
Alias /xyz/static/cucm/ /var/www/voice-apps/cucm/
<Location /xyz/static/cucm/>
    Header always set X-Content-Type-Options "nosniff"
    Header set Cache-Control "max-age=86400"
</Location>

ProxyPass        /xyz/ "unix:/run/voice-xyz/http.sock|http://voice-xyz/ui/" timeout=30 retry=0 ttl=60
ProxyPassReverse /xyz/ http://voice-xyz/ui/

<Location /xyz/>
    RequestHeader set X-Voice-Xyz-Https "1"
    SetEnvIf Request_URI "^" voice_apps_login
    LimitRequestBody 1048576
    Require all granted
</Location>
```

| Line | Why | When it is missing |
|---|---|---|
| `RequestHeader unset X-Voice-Xyz-Https early`, at the top of **both** files | The marker header tells your service that the request came by HTTPS. Only Apache may say it: a browser's own copy is dropped first | A browser could pass a plain HTTP request for an HTTPS one. Your installation says nothing. **The next upgrade of Voice Apps stops**: `an application's Apache snippets do not remove its HTTPS header (above): upgrade that application first` |
| `RequestHeader set X-Voice-Xyz-Https "1"` | Your `_https` reads it | Every page answers `HTTPS only.` |
| `SetEnvIf Request_URI "^" voice_apps_login` | Apache removes the login's cookie from the requests to an application that does not say this | The login page and your application send the browser to each other for ever |
| `ProxyPass /xyz/static/cucm/ !` and `Alias`, before the other `ProxyPass` | Apache serves CUCM's images itself | No image |
| `http://voice-xyz/` in `ProxyPass` | A name of its own, never `localhost`. Apache names a socket's connections by this address only, and takes the one that is the longest beginning of the address to call | Two applications with the same name share one socket (`http://localhost/` and `http://localhost/ui/` too): one answers for both. Only an installation of Voice Apps warns of it |
| `/ui/` in `ProxyPass` | The library's pages begin there (`CommonPages.ROOT`) | HTTP 404 |
| `timeout=30` | A page must answer within 30 seconds. Voice Apps' own pages wait at most 20 for CUCM | Apache's own limit holds: a longer one |
| `retry=0` | After a restart of the service, Apache tries it again at once | The pages may stay closed for 60 seconds after a restart |
| `ttl=60` | Apache drops an idle connection after 60 seconds. Your service must keep it longer (75 seconds in the present ones) | An error now and then |
| `ProxyPassReverse` | It corrects the addresses of the redirects. Without `unix:...`, and as `ProxyPass` writes it | A redirect may lead to `http://voice-xyz/` |
| `LimitRequestBody` | The largest form you expect. Your service checks it too | Only Apache's own limit, far larger |
| `RedirectMatch` | A browser at `http://` goes to `https://`, and `/xyz` goes to `/xyz/` | HTTP 404 at these addresses |

Other rules:

- **The access log.** Port 80 logs the requests with their query string. When a query of yours holds data (a name, a
  number), mark these requests: `SetEnvIf Request_URI "^/xyz/phone/" no_query_log`. The HTTPS site never logs it.
- **The client's address.** Both sites drop the `X-Forwarded-For` of the browser. Your service gets one address, the
  real one.
- **`www-data`.** After your installer adds it to the group `voice-xyz`, it restarts Apache, as the present ones do.
  Voice Apps only reloads Apache; whether this is enough for a new group was not tried.
- **When Apache refuses your files**, your installer takes them back, then stops with an error. If it does not, Voice
  Apps does. A refused file would stop Apache at its next restart, and every application with it. Until then, every
  other installation would fail too.
- **An administrator's own lines** belong in another file of the same folder: an upgrade replaces yours.

## CUCM's images

The Cisco logo, the icons and the header's pictures are Cisco's. They are never in a repository. Voice Apps fetches them
from the CUCM publisher's public files, which any browser loads without logging in, into `/var/www/voice-apps/cucm/`.
Your pages have them at `/xyz/static/cucm/<name>`: the style sheet of [the kit](#voiceapps_clientpages) names them
there.

| Images | What they are for |
|---|---|
| `HeaderBegLTR.gif`, `HeaderMidLTR.gif`, `HeaderEndLTR.gif`, `ciscoLogo12pxMargin.gif` | the header |
| `menuItemBg.gif`, `down-arrow.gif` | the menus |
| `toolbarGradient.gif`, `Save24.gif`, `New24.gif`, `Copy24.gif`, `Delete24.gif`, `RowDelete24.gif`, `RowSelectAll24.gif`, `RowClearAll24.gif`, `Reset24.gif`, `Restart24.gif`, `appconf24.gif`, `ResetFacDefaults24T.gif`, `Refresh24.gif`, `Submit24.gif`, `Deploy24T.gif`, `Unlock24.gif`, `Play24.gif`, `Back24.gif`, `Next24.gif` | the toolbar |
| `Information24.gif`, `Warning24.gif`, `Stop24.gif` | the Status box; `Stop24.gif` is Cancel too |
| `About24.gif`, `required.gif`, `directory_number.gif`, `wait.gif` | the forms, the lists, a work that goes on |
| `SortAscending16.gif`, `SortDescending16.gif`, `FirstOn.gif`, `PrevOn.gif`, `NextOn.gif`, `LastOn.gif`, `Add16T.gif`, `Subtract16T.gif` | the sort, the pages and the search of a list |
| `masthead.jpg` | the band of the login page and of the About page |
| `favicon.ico` | the browser's tab |
| `ciscologo.gif` | the page that Apache shows while Voice Apps is stopped |

- **Any of the 43 may be missing**: no publisher is set, CUCM did not answer, or it no longer has the file. Every page
  must look right without them. The kit has the same colors under each image: do so too in a style sheet of your own.
- `voice-apps-update`, which your installer runs, fetches the missing ones. `voice-apps-update --images` fetches them
  all again, after an upgrade of CUCM for example.
- They come from CUCM's folder `/ccmadmin/themes/VtgBlaf/`, on port 8443. Six come from elsewhere: `masthead.jpg`,
  `directory_number.gif`, `Add16T.gif` and `Subtract16T.gif` from `/ccmadmin/images/`, `favicon.ico` from `/`, and
  `ciscologo.gif` from `/` on port 443.
- Each file is checked before it is kept: a GIF, a JPEG or an ICO by its first bytes, 128 KB at most.
- CUCM's certificate is checked too: by the server's authorities, or by the fingerprint accepted at the installation of
  Voice Apps.
- You need another image: see [Changing Voice Apps](#changing-voice-apps-for-an-application).

## The shared login

What the administrator sees, and how long a session lasts: [The login](../use.md#the-login).

### The private socket

Your service asks Voice Apps on `/run/voice-apps.d/voice-xyz/apps.sock`, in JSON over HTTP. The library does it for you.

- Only the system user `voice-xyz` and root are answered. The system says who connects: there is no password.
- `voice-apps-update` makes the folder. The socket opens up to 8 seconds later. So a check at the end of your installer
  must try again for 10 seconds or more.
- The socket may be missing at any time: Voice Apps restarts, or is upgraded. Your service must accept it.

| Request | Answers |
|---|---|
| `POST /session` with `cookie`, `refresh`, `roles` | 200: `user`, `kind`, `name`, `role`, `csrf`, `idle_left`, `max_left`, `previous_login`, `timezone`, `apps`, `settings`. 401: `login`, where to send the browser. 503: `text`, what the page says; also `apps`, when it is that your application is not open to this user: the menu of what is. `roles` is `true` when your application tells a user from an administrator: without it, a user's session is never given, but a 503 |
| `POST /logout` with `cookie`, `csrf` | 200: `login`. 403: `error`, a page of an earlier session |
| `GET /settings` | 200: `version`, `timezone`, `cucm` with `publisher`, `axl_version`, `ca_pem`, `renewed_pem`. With the right `cucm_password`, also `api_user` and `password`. With the right `connected_systems`, also `systems`, a list: see [Connected systems](#connected-systems) |
| `POST /cucm-certificate` with `pem` | 200: `version`. 403: `this application may not give CUCM's certificate`. 400: `no readable PEM certificate`, `not a usable certificate: ...`, or `this certificate is not for cucm-pub.example.net` |
| `POST /phones` with `lists`, `max_age`, `wait` | 200: `publisher`, the CUCM that the answer is about, and `lists`, with `version`, `asked_at`, `problem` and, when the version is not the one you gave, `value`. 403: `this application may not have CUCM's phones`. See [CUCM's phones](#cucms-phones) |
| `POST /addresses` with `names`, `version`, `max_age`, `wait` | 200: `publisher`, `version`, `problem` and, when the version is not the one you gave, `addresses`. 403: the same |

Every request gets 503 while the product file cannot be used. A body has 16 KB at most, the names of `/addresses`
64 KB, a certificate 256 KB.

### The rules of a page

`CommonPages._guard` makes the checks marked with a star.

| Rule | When it is not kept |
|---|---|
| Ask for the session at each request, and never keep the answer (*) | An account removed from its group in CUCM keeps its access |
| Refuse a user on a page that is not for users (*) | A user does what only an administrator may |
| Refuse a request that did not come by HTTPS (*) | Your pages and forms could travel in clear |
| For a form, compare the header `Origin` with your own address (*) | Another site could send your forms |
| For a form, check its token: `session.check_csrf(...)`. **`_guard` does not do it** | A form of an earlier session is accepted, and one protection against other sites is missing |
| Give every answer the security headers: `headers=self._headers` | The browser no longer protects the page |
| A page that reloads by itself asks with `refresh=False` | The session goes on with nobody there |

The form's token belongs to your application only: it is worth nothing in another one. It is the same for the whole
session, also after a restart of your service.

### Administrators and users

Two kinds of people log in, and `session.role` says which:

| `session.role` | Who | What they may do |
|---|---|---|
| `ADMINISTRATOR` | [The administrators](../use.md#administrators) | Everything, in every application |
| `USER` | [The users](../use.md#users): CUCM's end users, in the groups that an administrator chose | What is theirs, in the applications open to users |

There is no right for one application only among the administrators, and no read-only access. If yours needs one, it is
a change of Voice Apps.

**An application without `users = true` has nothing to do**: Voice Apps never gives it a user. Such a person gets a page
that says `Your account may not use <name>. Your applications are at https://svc.example.net/.`

**An application with pages for users:**

1. asks for level 12, and is installed with its library;
2. writes `users = true` in its product file. An administrator then ticks it in **System > User Access**: until then,
   nobody is a user in it;
3. passes `users=True` to `_guard` on each page and each form that a user may open. Every other one refuses them with
   `This page is for administrators only.`: a page that you forget stays closed;
4. opens at least the page of its `url`, `/ui/about`, in this way: the login leads there;
5. decides on the server what belongs to the user, **at each request**, and never from the page. For phones, it is
   `phones.of_user(session.userid)`: a phone whose name comes from the address or from a form is looked for in this
   list, and is answered as one that does not exist when it is not there;
6. gives `menus(session)` and the lists what is theirs only: `session.administrator` is False for a user;
7. marks the topics of the online help that are for them: `Topic("menus", "Menus", users=True)`.

```python
async def menu(self, request):
    session, refused = await self._guard(request, post=False, users=True)
    if refused is not None:
        return refused
    phones = self.phones.phones.values() if session.administrator else self.phones.of_user(session.userid)
```

The role may change from one request to the next, in the same session: somebody was added to the administrators in
CUCM, or taken out of them. Ask `session.administrator` each time, and keep nothing that depends on it in
`session.lists`.

A user without a phone reads `voiceapps_client.phones.NO_PHONE`: the same sentence in every application.

### CUCM's settings

`await apps.watch(changed, known)` runs for ever, in a task of its own. It calls `await changed(settings)`:

- at the start, when the settings are not the `known` ones. **When they are the same, it does not call it**: start your
  work with `known` yourself;
- each time they change: at once when somebody opens a page of yours, else within 30 seconds;
- again, when your function ended with an error. The error is in the journal.

Without `known`, it asks every 2 seconds until Voice Apps answers. Settings without a publisher never replace good ones:
Voice Apps was installed again and is not set up yet.

An application that works without its pages (phones, calls...) keeps the last settings in its own database, with
`settings.dump()`. At its start it reads them with `Settings.load(text)`, and gives them as `known` when they are
`ready`. It then works while Voice Apps does not answer.

### CUCM's phones

With `cucm_phones = true` in your product file, Voice Apps gives you CUCM's phones. It reads them once for all the
applications, and only when one of them asks: CUCM is not asked by each. The library keeps them for you:

```python
from voiceapps_client.phones import Phones

phones = Phones(apps, lists=("phones", "users"))  # the lists you need
if kept:
    phones.load(kept)                             # what phones.dump() gave last time, from your own database
asyncio.create_task(phones.watch(keep))           # await keep() each time a list is another one

phones.get("SEP001122334455")                     # a Phone, or None
phones.of_user("bjones")                          # the phones among this end user's Controlled Devices

verdict = await phones.verify(name, address)      # does this request come from this phone?
if not verdict.allowed:
    ...                                           # refuse it
```

| List | What it holds |
|---|---|
| `phones` | each phone: name, description, model, protocol, Device Pool, owner. Always read |
| `lines` | the lines of each phone: number, partition, external mask, label, display name |
| `users` | the Controlled Devices of the end users |
| `app_users` | the Controlled Devices of the application users. They are programs: an end user may have the same ID, and is not the same |
| `people` | every active end user, with a phone or not: user ID, first name, last name |
| `locales` | the language of each phone, as CUCM chooses it without an Extension Mobility login |

- **How old it is.** `watch()` reads the lists again every 15 minutes. A phone that is not known asks for a new reading
  at once, at most every 5 minutes: it is known at its next request, or a minute later when CUCM was asked just before.
- **A user removed from CUCM** stays in these lists until the next reading, and for longer while CUCM does not answer.
  Before a sensitive action, such as opening a door, ask CUCM at that moment.
- **Around a write in CUCM, ask CUCM itself**, just before and just after. Do not decide a write on these lists.
- **`verify()`** compares the request's address with the one that the phone is registered with. Anybody can type a
  phone's name in a request: accept nothing without this check. An address younger than 60 seconds is used at once. Else
  CUCM is asked, and the phone waits 5 seconds at most. An address that CUCM gave more than an hour ago proves nothing.
  Two phones with the same address are refused: a proxy or a NAT hides them. With more than 1000 phones, this is seen
  once CUCM was asked about both: some minutes after the start, more when few phones ask.
- **When Voice Apps does not answer**, you go on with what you have: the lists without limit, the addresses for an hour.
  `keep()` is called when a list changes, not when an address does: save `phones.dump()` when your service stops too, or
  the addresses are lost at its restart.
- **When Voice Apps is given another CUCM**, all that was known is forgotten at the next answer: at the next address
  asked for, or when `watch()` reads the lists. `keep()` is called, and `ready` is False until the new CUCM has given
  them: `verify()` then says `NO_DATA`. An address younger than 60 seconds can still be used meanwhile. If you send
  something secret to the phones, compare `phones.publisher` with the publisher of your own settings just before, and
  send nothing when they differ. `await phones.read(900)`, when `apps.watch()` gives you new settings, makes them agree
  sooner.
- **When one list has a problem**, the others are still read. `phones.problems` says why.
- **A server's restart** makes the addresses of `load()` worth nothing: they are asked for again.
- It gives neither the Extension Mobility logins, nor the phones' services, nor the mobile and home numbers.

### Connected systems

With `connected_systems = true` in your product file, you get the systems of **System > Connected Systems**: the Home
Assistant servers, and the devices asked over HTTP. They come with the settings, and `watch()` tells you a change as it
does for CUCM's. The library asks them for you:

```python
from voiceapps_client.systems import HOME_ASSISTANT, SystemClient, SystemProblem

client = SystemClient("voice-xyz")                # one for the whole service: it keeps nothing open

system = settings.system(id)
if system is None:
    ...                                           # an administrator deleted it: your page says so
try:
    answer = await client.ask(system, "POST", "/api/services/light/toggle",
                              data={"entity_id": "light.kitchen"}, limit=5)
except SystemProblem as problem:
    ...                                           # str(problem) is a sentence, for a page or the journal
```

- **Keep the `id`**, a text, in your own objects. It never changes, and never names another system. The name may change:
  read it in `settings.systems` each time that you show it.
- **A system that is gone.** Voice Apps does not know which of your objects use a system, and does not ask you before a
  deletion. Your pages must say it, as CUCM does for a value that it no longer finds.
- **Offer the kinds that you know.** `kind` is `"home-assistant"` or `"http"`. A later version may give another one:
  leave it aside, without an error.
- **The token stays with you.** Never put it in a page, a log, an address, or something that a phone receives. Your
  database holds it when you keep `settings.dump()`: its folder is your service's alone.
- **What must not be done twice**, such as opening a gate: with `problem.sent` True and `problem.status` 0, the request
  left and no answer came. It may have been obeyed. Do not send it again by yourself.
- **No redirection.** `ask()` follows none, and refuses a path that leaves the address of the system. If you ask in
  another way, keep these two rules: else the token goes elsewhere.
- **One connection for each request.** Many small devices serve one at a time, and close it when they like. Ask for what
  you need, not again and again.
- **A change of a system calls your `changed(settings)`** too. Open the connections to CUCM again only when CUCM's part
  of the settings is another one.
- **Before CUCM is set up**, the systems are given too: `ready` speaks of CUCM only.
- **How a system is**, whether it answers, is yours to know and to show. Voice Apps asks it only for **Test
  Connection**.

## The library

`voiceapps_client` is in Voice Apps' repository, in `client/`. It is on no package index. Your installer puts it in your
Python environment, before your own package:

```bash
/opt/voice-xyz/venv/bin/pip install --upgrade /opt/voice-apps/src/client
```

It brings `httpx` only. For the pages (`voiceapps_client.web` and `voiceapps_client.pages`), your `dependencies` name
these three:

```toml
dependencies = ["starlette>=1.10,<2", "jinja2>=3.1.6", "python-multipart>=0.0.18"]
```

Without `python-multipart`, **Logout** fails: it reads a form.

The library in your environment is the one of the day of your installation. An upgrade of Voice Apps does not change it:
install your application again for that.

### voiceapps_client

| Name | What it is |
|---|---|
| `COOKIE` | The name of the login's cookie, `__Host-voice-apps` |
| `ADMINISTRATOR`, `USER` | The two values of `session.role`: see [Administrators and users](#administrators-and-users) |
| `VoiceApps(key, *, transport=None)` | The connection to Voice Apps. `key` is `"voice-xyz"`. `transport` is for tests |
| `App` | One entry of the menu: `key`, `name`, `url` |
| `Session` | Who is logged in |
| `Settings` | What the applications share |
| `LoginNeeded` | Nobody is logged in. `.location` is the path to send the browser to |
| `Unavailable` | Voice Apps does not answer, cannot say who may log in, or says that this account may not use your application: `apps` is then the menu of what is open to this user, else `None`. Its text is for the page, with HTTP 503 |
| `Refused` | Voice Apps refuses what was asked. Its text says why |

`VoiceApps`: each request waits 10 seconds at most.

| Name | What it does |
|---|---|
| `await session(cookie, *, refresh=True)` | The `Session` of this cookie. Raises `LoginNeeded`, `Unavailable` |
| `await logout(cookie, csrf)` | Ends the session in every application, and gives the path to open. Raises `Refused`, `Unavailable` |
| `await settings()` | The `Settings` now. Raises `Unavailable` |
| `await watch(changed, known=None)` | See [CUCM's settings](#cucms-settings) |
| `await cucm_certificate_renewed(pem)` | Gives CUCM's new certificate. It needs the right `cucm_certificate`. Raises `Refused`, `Unavailable` |
| `await aclose()` | At the end of the service |
| `key`, `socket` | The application's name; the private socket's path |
| `login_path` | The login page with your application chosen: `/?app=voice-xyz` |
| `menu` | The entries of **Navigation**, as last answered for an administrator: all of them |
| `answering` | `None` (not asked yet), `True` or `False`: for your `/health` |

`Session`:

| Name | What it is |
|---|---|
| `userid`, `display_name` | The account, and the name to show |
| `kind` | `"application"` or `"end"`: the kind of CUCM user |
| `role` | `ADMINISTRATOR` or `USER`, now: see [Administrators and users](#administrators-and-users) |
| `administrator` | True for an administrator |
| `csrf` | The token of your forms |
| `idle_left`, `max_left` | Seconds before the session ends: without another click, and in any case |
| `previous_login` | The time (ISO) and the address of the login before, or `None` |
| `timezone` | The pages' time zone. Empty: the server's |
| `apps` | The entries of **Navigation** for this person: a user has only the applications open to users |
| `check_csrf(token)` | True when it is the session's token |
| `new_form()`, `use_form(token)` | A token that works once, against a double click. 50 are kept |
| `flash`, `lists`, `forms` | Yours, until your service restarts: the messages of the next page, the last search of each list, the tokens of `new_form` |

`Settings`:

| Name | What it is |
|---|---|
| `version` | A number, another one after each change |
| `publisher` | CUCM's publisher. Empty: CUCM is not set up |
| `axl_version` | `"15.0"` for example |
| `ca_pem`, `renewed_pem` | The certificates trusted for CUCM. Empty: the server's authorities |
| `api_user`, `password` | CUCM's account. Empty without the right `cucm_password` |
| `timezone` | The pages' time zone |
| `systems` | [The connected systems](#connected-systems), by name. Empty without the right `connected_systems` |
| `system(id)` | The connected system with this id, or `None` |
| `ready` | True when CUCM is set up |
| `tls_context()` | An `ssl.SSLContext` that trusts CUCM as Voice Apps does. Use it for every connection to CUCM |
| `dump()`, `load(text)` | To keep them in your database. The text may hold the password and the tokens |

### voiceapps_client.web

What is behind the pages of every application, for Starlette and Jinja2: the checks of each page, **Logout**, the
inactivity box, the security headers. Your class of pages takes the mixin `CommonPages`, after the kit's `PageKit`:
`class Views(PageKit, CommonPages)`. How the pages look and work is in [the next section](#voiceapps_clientpages).

What your class gives:

| | |
|---|---|
| A call of `set_up_common(apps, base, *, name, scripts=(), calls=())` in `__init__` | `base` is the address the browser shows, `https://svc.example.net/xyz`, without a last `/`. `name` is the header's title. `scripts` and `calls` are the paths, under `base`, of your own scripts and of what they call |
| `_https(request)` | True only when your marker header says `1` |
| The page `/ui/about` | The application's address leads there, and so does **About** in the header |
| `http_error` as Starlette's handler of `HTTPException` | Else the answers 404 and 405 have no security headers |
| `server_error` as the handler of `Exception`, with the kit | Else an error of your code shows a line without a page |
| `app.router.redirect_slashes = False` | Else Starlette sends the browser to `http://voice-xyz/` |

What it gives:

| Name | What it does |
|---|---|
| `common_routes()` | The routes `/ui`, `/ui/`, `/ui/login`, `/ui/logout`, `/ui/session`, `/ui/session/keepalive`, `/ui/static/idle.js` |
| `common_context(session)` | What the common templates need: `site`, `base`, `app`, `app_name`, `session`, `navigation`, `idle_js`, `session_left`, `warning_seconds`, `login_url`. Do not use these names for something else |
| `await _guard(request, *, post, refresh=True, users=False)` | The checks of a page. `users=True`: it is for users too. It gives the session and `None`, or `None` and the answer to send instead |
| `_headers` | The security headers of a page |
| `_url(path)`, `_redirect(path)` | An address of your application; a redirect to it |
| `_refuse(status, text)` | A plain answer, with the security headers |
| `home`, `logout`, `idle_script`, `session_left`, `session_keepalive`, `http_error` | The handlers of the routes above, and of the errors |
| `ROOT` | `"/ui"`, where the routes begin |

These names are taken too, do not use them in your class: `apps`, `base`, `app_name`, `origin`, `site`, `_csp_scripts`,
`_csp_calls`, `_idle_js`, `_idle_js_url`, `_same_origin`, `_to_login`, `_forget`, `_seconds_left`, `_session_over`,
`_timezone`.

`_guard` answers in your place:

| Answer | When |
|---|---|
| 403 `HTTPS only.` | `_https` says no |
| 303 to the login page | Nobody is logged in, or the account may no longer log in |
| 503 `The common login of this server does not answer (its service, voice-apps, is not running?). Try again in a moment.` | Voice Apps does not answer |
| 503 `Your rights cannot be checked: CUCM could not be read for 15 minutes. Try again later.` | CUCM does not answer Voice Apps |
| 503 `Your account may not use <name>. Your applications are at https://svc.example.net/.` | A user, and your application is not open to users |
| 403 `This page is for administrators only.` | A user, and the page did not say `users=True` |
| 403 `Form refused (wrong origin).` | With `post=True`: the form comes from another address |

With the kit, a person gets these sentences on a page, and a program gets the line alone.

`_headers` allows the style sheets and the images of this server, and exactly the scripts and the calls you named. So a
page has **no script and no style inside it, no font, no frame**, and nothing from another site.

The rest of the module: `common_templates()`, `public_origin(url)`, `csp_path(path)`, and the constants
`SECURITY_HEADERS`, `WARNING_SECONDS` (300: the inactivity box opens 5 minutes before the end), `IDLE_SCRIPT`,
`SESSION_PATH`, `CSRF_HEADER`, `SMALL_BODY`, `ADMINISTRATORS_ONLY`.

### voiceapps_client.pages

The *kit*: it draws the pages from what you give it, as CUCM's own. How to use it is in [pages.md](pages.md#the-kit).
Here is what it asks of your class, and what it adds to it.

What your class gives:

| | |
|---|---|
| A call of `set_up_pages(templates=None, *, sheet=None, static="/static", calls=())`, after `set_up_common` | `templates` is the loader of your own templates: the texts of your online help, in `help/`. `sheet` is a style sheet of your own, (its path, its text): most applications have none. `calls` are the paths of the pages that load themselves again |
| `*self.page_routes()` among the routes | `/ui/go`, `/ui/help`, `/ui/help/`, `/ui/help/{topic}`, `/ui/static/voiceapps.css`, `/ui/static/voiceapps.js`, and your own sheet |
| `help`, a `Help` | The table of contents of the online help. Without it, the menu **Help** has only **About**. A user sees only the topics marked `users=True` |
| `menus(session)` | The menus. The kit adds **Help** at the end. For a user, give only the pages that are for users |
| `targets()` | The pages that Related Links open, by name. Nothing without it |
| `notices(session)` | What every page says while it lasts. Nothing without it |
| `help_context(topic)` | What the texts of the online help use. Nothing without it |

What it gives:

| Name | What it does |
|---|---|
| `page(template, session, status=200, *, title, buttons, groups...)` | A page |
| `question(...)`, `missing(...)` | The question before what cannot be undone; the page of a record that is gone |
| `await read_form(request, session, *, back, max_fields=300, max_files=0, max_part_size, max_size, keep_token=False)` | The form of a post, once its tokens are checked: the form and `None`, or `None` and the answer to send. A field has 64 KB at most, the whole 256 KB |
| `await bounded(session, work, busy="", seconds=20)` | Waits for a work, 20 seconds at most, and lets it go on after that. Apache gives up after 30 |
| `refusal(request, status, text="", *, heading="", home="", navigation=None)` | A page that says no; one line of text for a program. `home`: the address of its link, instead of your home page. `navigation`: this person's menu (`session.apps`), instead of the whole one |
| `when(iso)`, `long_when(iso)` | A stored time, as a page writes it |

Do not use these names for something else in your class, nor these: `wants_page`, `go`, `help_home`, `help_contents`,
`help_topic`, `kit_scripts`, `kit_calls`, `_env`, `_files`, `_file`, `_static`, `_sheets`, `_script`, `_live`, `_works`,
`_help`, `_help_of`, `_kit_context`, `_say_no`, `_zone`.

`read_form` answers in your place:

| Answer | When |
|---|---|
| 413, `At most 256 KB.` | The form is larger than `max_size`. If the route's own `max_body_size` is smaller, it answers first: `Content Too Large` |
| 400, `Too many fields. Maximum number of fields is 300.` | It has more fields than `max_fields` |
| 403, `The attempted action was a violation of security protocols and will not be allowed.` and the rest of CUCM's text | The token `csrf` is not the session's |
| 303 to `back`, with a warning in the Status box of that page | The token `form` was used already, or is too old |

The modules beside it are `forms`, `lists`, `texts`, `onlinehelp`, and `reading` for the tests: see
[The kit](pages.md#the-kit).

### The templates

With the kit, there is nothing to include: its page `voiceapps/page.html` has all of this.

An application that draws its pages itself needs a Jinja2 environment with `autoescape`, whose loader has its
templates and `common_templates()`. It includes these three:

| Template | Where to include it |
|---|---|
| `voiceapps/idle_head.html` | in `<head>` |
| `voiceapps/header.html` | at the top of the page |
| `voiceapps/idle.html` | at the end of the page |

- Its page has an element with `id="navskip"`: **Skip to Content** leads there.
- Its own style sheet gives their look to these classes, which the kit's sheet does not know: `cuesheader`, `hdr-beg`,
  `hdr-home`, `hdr-logo`, `hdr-titles`, `hdr-title`, `hdr-subtitle`, `hdr-mid`, `hdr-end`, `hdr-nav`, `hdr-link`,
  `hdr-jump`, `hdr-user`, `inline`. Two more, `hdr-skip` and `hdr-sep`, need no rule.
- It hides `timeoutWarningDialog`, and shows it when it also has the class `active`. Inside it: `header`, `body`,
  `buttons`.
- These `id` are taken: `appNav`, `logoutForm`, `timeoutWarningDialog`, `timeoutWarningTitle`, `timeoutWarningText`,
  `timeoutContinue`, `timeoutSignOut`.

In both cases, **Navigation** lists the installed applications, then Voice Apps Administration, then Cisco Unified CM
Administration; for a user, only the applications that are open to users. Its **Go** asks Voice Apps, at
`/voice-apps/go`: an application installed later is there at once.

### voiceapps_client.phones

What it is for: [CUCM's phones](#cucms-phones). It needs `httpx` only.

`Phones(apps, *, lists=("phones", "users"), refresh=900, expressways=(), trust_expressways=False)`. `expressways`: the
addresses of the Expressway-C servers. All the phones outside the company come from these addresses: such a request is
refused, or accepted for a phone registered through one with `trust_expressways=True`.

| Name | What it does |
|---|---|
| `await watch(changed=None)` | Keeps the lists, for ever, in a task of its own. `await changed()` when one is another one, and again when it ended with an error |
| `await read(max_age=0)` | Has the lists read again in CUCM when they are older than `max_age` seconds: once a minute at most, for all the applications together. Else gives the last ones. True when one is another one. Raises `Unavailable`, `Refused` |
| `ready` | True when all your lists were read once, or loaded |
| `asked_at(list)` | When CUCM was asked for this list, by `time.monotonic()`. `None`: not read yet, or kept from before the server restarted |
| `publisher` | The CUCM that all of it is about, in lower case. Empty: nothing was read yet |
| `phones` | Every `Phone`, by name in upper case |
| `get(name)`, `of_user(userid)`, `users_of(name)` | A phone; an end user's phones; a phone's end users |
| `of_app_user(userid)` | An application user's phones |
| `people` | Every `Person`, by user ID in lower case |
| `await verify(name, address)` | A `Verdict`. It never raises |
| `await addresses(names=None, max_age=60)` | Every `Address`, by name in upper case. CUCM is asked first about `names` (3600 at most; `None`: every phone) when what is known is older. Raises `Unavailable`, `Refused` |
| `address(name)` | What is known now, without asking |
| `dump()`, `load(text)` | To keep them in your database. The text names people |
| `problems` | List, or `"addresses"`, and why CUCM does not give it now |
| `health()` | For your `/health` |

`Phone`: `name`, `description`, `model`, `protocol`, `pool`, `owner`, `locale`, `lines`. `Line`: `index`, `number`,
`partition`, `mask`, `label`, `display`. `Person`: `userid`, `first_name`, `last_name`. `Address`: `status`,
`registered`, `ips`, `node`, `since`, `asked_at` (the time of the question, by `time.monotonic()`).

`Verdict`: `allowed` is True for `OK` and `MRA_TRUSTED`. The refusals: `UNKNOWN_DEVICE`, `NOT_REGISTERED`,
`IP_MISMATCH`, `SHARED_IP`, `MRA_REJECTED`, and `NO_DATA` (nothing is known, or it is too old).

`NO_PHONE` is what a user reads when `of_user` gives nothing.

### voiceapps_client.systems

What it is for: [Connected systems](#connected-systems). It needs `httpx` only.

`System`: what an administrator set.

| Name | What it is |
|---|---|
| `id`, `name` | What you keep; what you show |
| `kind` | `HOME_ASSISTANT` (`"home-assistant"`) or `HTTP` (`"http"`). `KINDS` has the words of the pages |
| `address` | `http(s)://host[:port]`, without a `/` at its end |
| `auth` | `"none"`, `"password"`, `"token"` or `"header"`. Home Assistant: `"token"`. `AUTHS` has the words of the pages |
| `user` | The user for `"password"`, the header's name for `"header"` |
| `check_certificate` | False: an administrator accepts any certificate |
| `secret` | The password, the token, or the header's value. It is not in `repr()` |

`SystemClient(agent="voice-apps", *, transport=None)`: `agent` is your application's name, which the systems may write
in their journals. `transport` is for tests, an `httpx.MockTransport`. With it, `sent` is True for every problem but
`httpx.ConnectError` and `httpx.ConnectTimeout`.

| Name | What it does |
|---|---|
| `await ask(system, method, path, *, data=None, content=b"", content_type="", limit=10, longest=1048576)` | One request, with the system's authentication. `path` begins with one `/`, and may hold a query. `data` is sent as JSON; `content` as it is. The whole request has `limit` seconds, its answer `longest` bytes. Gives an `Answer`, for a 2xx only. Else raises `SystemProblem` |

`Answer`: `status`, `content_type` (without its parameters), `content` (bytes), `text`, and `json()`, which raises
`ValueError`.

`SystemProblem`: its text is a whole sentence, and never holds the secret.

| Name | What it is |
|---|---|
| `status` | What the system answered. 0: no whole answer came |
| `sent` | True when the request left |
| `elsewhere` | For a redirection: the address that it leads to, without its path |

`tls_context(checked=True)`: an `ssl.SSLContext` as `ask()` uses it, for a connection of another kind, such as a
WebSocket. Give it `system.check_certificate`.

### voiceapps_client.testing

`FakeVoiceApps` answers your tests as Voice Apps does, without a server.

| Name | What it does |
|---|---|
| `FakeVoiceApps(key, *, password=False, phones=False, systems=False, users=False, timezone="")` | `password=True`: your application has the right `cucm_password`. `phones=True`: the right `cucm_phones`. `systems=True`: the right `connected_systems`. `users=True`: it has the right `users`, and an administrator opened it to them |
| `client()` | A `VoiceApps` to give to your pages |
| `log_in(userid="bjones", name="Bob Jones", kind="end", **more)` | Somebody logs in. It gives the cookie's value. `more`: `role=USER` for a user, `idle_left`, `max_left`, `previous_login` |
| `set_cucm(**values)` | Somebody saves CUCM's settings |
| `add_phone(name, ip="", *, users=(), app_users=(), lines=(), locale="", **more)` | A phone in CUCM, registered with this address. `more`: `description`, `model`, `protocol`, `pool`, `owner` |
| `add_person(userid, first_name="", last_name="")` | An active end user in CUCM |
| `register(name, ip="")` | It registers with another address. Empty: it is not registered any more |
| `lists`, `addresses` | What CUCM holds, to change it |
| `add_system(name, address, kind="home-assistant", *, id="", **more)` | Somebody adds a connected system. It gives its id. `more`: `auth`, `user`, `secret`, `check_certificate`. A Home Assistant server has the token `a-token` |
| `change_system(id, **values)`, `delete_system(id)` | Somebody changes it, or deletes it |
| `systems` | The connected systems, by id |
| `list_problems` | List, or `"addresses"`, and why CUCM does not give it: the last one stays |
| `questions` | What was asked about the phones: the path and the body |
| `down` | `True`: Voice Apps does not run |
| `opened_to_users` | `False`: an administrator closes your application to users |
| `rights_unknown` | A text: who may log in cannot be read, and this is what the page says |
| `not_admin` | A set of accounts that may no longer log in |
| `refuses_certificate` | A text: why Voice Apps refuses the certificate |
| `certificates` | The certificates your application gave |
| `logins` | The open sessions, by cookie |
| `key`, `version`, `timezone`, `cucm` | What it answers |

Also in the module: `FakeLogin` (one session: change its `role`, and the next request has the new one), `APPS` (the
menu), `PUBLISHER`, `HOST`, `IDLE_SECONDS`, `MAX_SECONDS`.

It differs from the real one in three things:

- its menu is the fixed list of the present applications: yours is not in it. For a user, it is your application only,
  by its key and with the address `/`;
- it does not check the rights: it takes a certificate from any application, and gives the password when
  `password=True`, the phones when `phones=True`, the systems when `systems=True` and a user when `users=True`, whatever
  your product file says;
- it reads CUCM again at each request, whatever `max_age` says.

## Levels

The level says what an application may rely on. Voice Apps gives level 12, and your application asks for it. The level
is raised when Voice Apps gives something more, and nothing of a level goes away. `voice-apps-update --version` prints
it.
An application without [pages for users](#administrators-and-users) may ask for level 11. Without
[the connected systems](#connected-systems) either, for level 10, and without [CUCM's phones](#cucms-phones) either, for
level 8.

Level 12 gives:

- **Debian packages**, so that an application's installer installs none: `python3` (3.11 or later), `python3-venv`,
  `apache2`, `ssl-cert`, `git` (the repositories), `ca-certificates` (HTTPS to GitHub, PyPI and CUCM), `curl` and
  `sudo` (the commands of the documents); and those that compile STM's Asterisk, about 400 MB: `build-essential`,
  `pkg-config`, `patch`, `bzip2`, `libedit-dev`, `libjansson-dev`, `libsqlite3-dev`, `libssl-dev`, `libsrtp2-dev`,
  `libxml2-dev`, `uuid-dev`;
- **Apache**: its modules, and the two sites, each with the folder of the applications' files;
- **the product files** and `voice-apps-update`, with the presets of PDM, UMB, PRC, CLM and STM;
- **the shared login and CUCM's settings**: the service `voice-apps`, a private socket for each application, and the
  library `voiceapps_client`;
- **the common pages**, `voiceapps_client.web`: the same header, **Navigation** menu, **Logout** and inactivity box in
  every application;
- **the page kit**, `voiceapps_client.pages`, with its style sheet and its script: menus, forms, lists, questions and
  online help drawn as CUCM's;
- **CUCM's images** that the pages use: [43 of them](#cucms-images);
- **CUCM's phones**, `voiceapps_client.phones`, with their lines, their users and their addresses, and the end users:
  read once for all the applications;
- **the connected systems**, `voiceapps_client.systems`: Home Assistant and the devices asked over HTTP, set once for
  all the applications;
- **the users**, `session.role`: CUCM's end users log in without being administrators, to the applications that have
  pages for them.

## What Voice Apps does not do for you

| What it does not do | What follows |
|---|---|
| Save, stop or put back a second systemd unit, a timer or a drop-in | An upgrade that fails leaves the new one. Keep all in one service, or [change Voice Apps](#changing-voice-apps-for-an-application) |
| Save `/etc/voice-xyz/config.toml` | A version that changes it cannot be undone completely. Keep the settings in the database |
| Notice that your installer ended with 0 without restarting the service | `Complete`, with the old version still running |
| Notice that the service is not enabled | It is gone when the server restarts |
| Undo a change made inside the old `/opt/voice-xyz/src` | It is undone only when `src` is another folder than before |
| Compare the addresses of two applications | The Apache file that is read first wins |
| Check your two Apache files, but for what Apache itself refuses | A missing marker or cookie line shows later: see [Apache](#apache) |
| Check your product file during the installation | Your application is in no menu. Read the output of `voice-apps-update` |
| Fix the versions of your Python dependencies | pip takes the latest ones that your `pyproject.toml` allows. The commit shown does not name them |
| Give a proxy to an installation from the pages | Behind a proxy, two units need `https_proxy` in their environment (not tried): `systemctl edit voice-apps.service` for **Next**, `systemctl edit voice-apps-install@.service` for **Install**. On the command line, root's own variables count |
| Uninstall | Your `docs/setup.md` gives the commands. They remove the service, the two Apache files and the product file, then run `voice-apps-update` |
| Limit an administrator to some applications | Each one has them all |
| Give an installer | Each application has its own copy. Take the example's: see the [guide](README.md) |

## Changing Voice Apps for an application

Most applications need no change of Voice Apps. These do:

| You need | Files | Tests |
|---|---|---|
| A Debian package | `PACKAGES` in `deploy/install.sh` | the list in `tests/test_install.py` |
| An Apache module | `MODULES` in `deploy/install.sh` | none names them |
| Another image of CUCM: a GIF, a JPEG or an ICO of 128 KB at most | `CUCM_IMAGES` in `bin/voice-apps-update` | the number and the paths in `tests/test_update.py` |
| Something that the page kit does not have, and that another application needs too | `client/voiceapps_client/`, and [pages.md](pages.md) | `tests/test_page_kit.py` |
| A preset (never required) | `share/products/voice-xyz.toml`, `APPS` in `client/voiceapps_client/testing.py`, the documents' tables of the applications | the list and the number of presets in `tests/test_update.py`; `tests/test_common_pages.py` compares `APPS` with the presets |
| A second unit, or another folder of `/opt/voice-xyz/`, saved and put back | `units()` and `files_of()` in `bin/voice-apps-install`; `Found.restarts` in `src/voiceapps/web/software.py`, what the page says it restarts | `tests/test_software_install.py`, `tests/test_software_pages.py` |
| A limit of the administrators for one application | `check()` in `src/voiceapps/web/access.py` | `tests/test_user_access.py` |

Today, only STM has a second unit and another folder (its Asterisk). Both are written by name in the code.

Each of the first five raises the level, so that your installer can ask for it:

1. add 1 to `LEVEL` in `src/voiceapps/__init__.py`, with its line in the comment above it;
2. change the version in the same file, and in `client/pyproject.toml`;
3. write the new level, and what it adds, in [Levels](#levels): the tests read its number;
4. change the level and the version expected in `tests/test_update.py`;
5. write the new level in your `VOICE_APPS_LEVEL=` line.

An application that asks for this level is refused until the administrator upgrades Voice Apps.

Another owner of repositories is no change of the code: root adds it to `/etc/voice-apps/install.toml`, on the server.
What is installed runs as root there: name only the accounts you trust.
