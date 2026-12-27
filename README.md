# Voice Apps

Voice Apps gives the applications of this server one login and one CUCM configuration, and installs them.

Not a Cisco product.

## What it is for

Several small web applications work beside Cisco Unified Communications Manager (CUCM). Each would need a login page,
a CUCM account, a list of administrators, a web server and an installer of its own.

Voice Apps has all of that once, for one Debian server. It is installed first. The applications come after it, from
the links of their repositories. It is for the network administrator who runs CUCM and wants to add these
applications to it.

![Installed Applications: the five applications, their versions, and their services running](docs/images/installed-applications.png)

## What it does

- **One login page**, `https://svc.example.net/`, with the look of CUCM's. One login opens every application, and one
  logout closes them all.
- **CUCM's own accounts**: you log in with your CUCM user ID and password. You choose which CUCM groups may log in.
- **One CUCM configuration**, on the pages of Voice Apps Administration: the publisher, its certificate, the CUCM
  account, who may log in, the time zone. The applications get it from there, a change too.
- **The installation of the applications**, and their upgrades: you paste a link on a page. A version that does not
  run is taken back, and the one before is put back.
- **The server's preparation**: the Debian packages, Apache and its two sites, and CUCM's own images for the pages.
- **Protection of CUCM's accounts**: it stops sending wrong passwords to CUCM after three.

### The applications

Each one is optional, and works without the others.

| Application | What it does | Repository |
|---|---|---|
| Phone Directories Manager (PDM) | PDM gives Cisco IP phones their line directories and additional directories. | `https://github.com/darkponay/voice-pdm` |
| Unified Messaging Bridge (UMB) | UMB synchronizes voice messages between Cisco Unity Connection and the users' Stalwart mailboxes. | `https://github.com/darkponay/voice-umb` |
| Phone Remote Control (PRC) | PRC shows the screen of Cisco IP phones and presses their keys, from the web. | `https://github.com/darkponay/voice-prc` |
| Certificate Lifecycle Manager (CLM) | CLM renews the certificates of Cisco Unified Communications servers and puts them in service. | `https://github.com/darkponay/voice-clm` |
| SIP Trunk Manager (STM) | STM registers SIP trunks to telephone providers and connects them to CUCM. | `https://github.com/darkponay/voice-stm` |

How to install them: [The applications](docs/setup.md#the-applications).

One more is installed on its own, without Voice Apps:

| Application | What it does | Repository |
|---|---|---|
| Programmable Key Manager (PKM) | PKM turns line keys of a Cisco IP phone into programmable keys: their light and icon show a state, and a press sends an HTTP request. | `https://github.com/darkponay/voice-pkm` |

PKM is early software, for tests with one phone. It does not use the login of Voice Apps, and it is not in the
**Navigation** menu. How to install it:
[its own document](https://github.com/darkponay/voice-pkm/blob/main/docs/setup.md).

## What it does not do

- It has no accounts of its own, and it keeps no administrator's password. Without CUCM, nobody can log in.
- It gives no right per application: whoever may log in may use every application.
- It changes nothing in CUCM: it only reads it.
- It contains no image of Cisco's. It copies them from your own CUCM publisher.
- It does not order or renew the certificate of its own web server.
- It installs only from the GitHub accounts that the server allows, and it never upgrades anything by itself.

## How it works

```
administrator's browser ── HTTPS ── Apache ── Voice Apps (login page, ── HTTPS ── CUCM publisher
                                      │       sessions, CUCM settings)            (accounts, groups,
                                      │           ▲                                passwords, images)
                                      │           │ "who is logged in?", "which CUCM?"
                                      │           │
                                      └── the applications: PDM, UMB, PRC, CLM, STM
```

- Voice Apps is a small service, behind Apache. Each application is another one, with its own system user and database.
- At each click, an application asks Voice Apps who is logged in. An account removed from the administrators in CUCM
  loses its access within minutes.
- CUCM checks each password, at each login.
- When Voice Apps is stopped, nobody can open the pages, but the applications go on with their work: the phones'
  directories, the trunks, the voice messages.

## Documentation

| You want to | Read |
|---|---|
| install it, make its first settings, install the applications, upgrade, remove | [Set up](docs/setup.md) |
| log in, choose who may, work with its pages and its commands | [Use](docs/use.md) |
| find what is wrong, and correct it | [Troubleshoot](docs/troubleshoot.md) |
| look up a setting, a file, a port, what the installer does | [Reference](docs/reference.md) |
| work on its code | [Develop](docs/develop.md) |
| create an application | [Create an application](docs/developers/README.md) |

The pages have their own help: **Help > Contents**, and **Help > This Page**.

## Status

> Voice Apps 1.3.0. It gives level 8 to the applications ([what a level is](docs/developers/contract.md#levels)).
> For Debian 13. See [what was not tested](docs/develop.md#not-tested).
