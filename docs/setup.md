# Set up Voice Apps

Once per server, in this order:

1. prepare the server and CUCM: [Before you begin](#before-you-begin), [CUCM setup](#cucm-setup);
2. [install Voice Apps](#install), with a few commands on the server;
3. [connect it to CUCM](#first-setup), in a wizard on its pages;
4. [install the applications](#the-applications) you want, each from its link.

The examples use `svc.example.net` for this server and `cucm-pub.example.net` for the CUCM publisher. Put your own names
in their place.

## Before you begin

**A server for these applications.**

- Debian 13, with systemd.
- You can log in to it as root (`su -` or `sudo -i`).
- Free disk space. The Debian packages take most of it: about 400 MB for the compiler and the libraries that SIP Trunk
  Manager (STM) needs (they are always installed). Then each installation asks for 300 MB free, and an upgrade for more:
  it copies the version before.
- No other web site on it, if possible. Voice Apps installs Apache and two sites of its own.

**A full name for the server**, such as `svc.example.net`. The DNS knows it, and your browser reaches the server with
it. Choose it well: the installer does not change it afterwards. The pages work with this exact name only, not with the
IP address or a short name.

**These connections**, open in your firewall:

| From | To | Port | For |
|---|---|---|---|
| your browser | this server | 443, 80 | the pages (80 only sends the browser to 443) |
| this server | the CUCM publisher | 8443 | AXL, the check of the end users' passwords (UDS), CUCM's images |
| this server | the CUCM publisher | 443 | one image (the Cisco logo of the first page) |
| this server | `github.com` | 443 | the code of Voice Apps and of the applications |
| this server | PyPI (`pypi.org`, `files.pythonhosted.org`) | 443 | the Python libraries |
| this server | your Debian mirror | as you set it | the Debian packages |

Each application may need more: its own "Before you begin" says so.

**An administrator's account in CUCM**, to do the next section.

## CUCM setup

Voice Apps and the applications share one CUCM account, the "AXL account". It is an application user, made for this
server alone.

1. Open **Cisco Unified Serviceability**, then **Tools > Service Activation**, and choose the publisher. "Cisco AXL Web
   Service" must be activated.
2. Open **Cisco Unified CM Administration**, then **User Management > User Settings > Access Control Group**. Add a
   group, for example `Voice Apps API`.
3. Give the group its roles. On the group's page, choose **Assign Role to Access Control Group** in **Related Links**,
   then **Go**. Click **Assign Role to Group**, add the roles, then **Save**. They depend on the
   [applications](#the-applications) you want:

   | You want | Roles of the group |
   |---|---|
   | Voice Apps, UMB, CLM or STM | "Standard AXL API Access" |
   | PDM too | "Standard AXL API Access", "Standard CCM Admin Users" and "Standard SERVICEABILITY Read Only" |
   | PRC too | the same three, and "Standard AXL API Users" |

   With all four, every application works. Their documents say what each role is for:
   [PDM](https://github.com/darkponay/voice-pdm/blob/main/docs/setup.md#cucm-setup),
   [PRC](https://github.com/darkponay/voice-prc/blob/main/docs/setup.md#cucm-setup).
4. Open **User Management > Application User**, then **Add New**. User ID: for example `voice-apps-api`. Give it a long
   password, add it to the group (**Add to Access Control Group**), then **Save**. Use this account for nothing else.
5. On the same page, click **Edit Credential**, and check "Does Not Expire", then **Save**. An expired password stops
   every login.
6. Choose who may log in to the pages. By default, it is the members of the group "Standard CCM Super Users".

   - An **application user** also needs an AXL role. "Standard CCM Super Users" has one, "Standard AXL API Access".
   - An **end user** also needs the role "Standard CCM End Users". The standard group of this name gives it.

"Standard AXL API Access" lets the account write in CUCM. Only PDM does so. Without PDM, you may try "Standard AXL API
Users" with "Standard AXL Read Only API Access" in its place. "Test Connection" says if your CUCM refuses it: "refuses
its reading of the groups".

PDM and PRC also need "SOAP - Real-Time Service APIs" running (**Cisco Unified Serviceability > Tools > Control Center -
Network Services**).

## Install

By hand, once. It is what installs everything else afterwards. On the server, as root:

1. Fetch the code. `git` is the only package you install yourself.

   ```bash
   apt-get update && apt-get install -y git
   git clone https://github.com/darkponay/voice-apps.git /opt/voice-apps/src
   ```

2. See what the installer would do. Nothing is changed.

   ```bash
   bash /opt/voice-apps/src/deploy/install.sh --dry-run --host svc.example.net
   ```

3. Install.

   ```bash
   bash /opt/voice-apps/src/deploy/install.sh
   ```

4. Answer its questions:

   | Question | Answer |
   |---|---|
   | "Host name of the services host (its login page, its applications)" | the server's full name, `svc.example.net`. The name between brackets is the one Debian has: press Enter if it is right |
   | "Host name of the CUCM publisher (--publisher "": no CUCM images)" | `cucm-pub.example.net`. The images of the pages come from there |
   | "Accept this certificate (for CUCM's images only)?" | asked when this server does not trust CUCM's certificate. Compare the SHA-256 it shows with the "tomcat" certificate in **Cisco Unified OS Administration > Security > Certificate Management**. Answer `y` only if they are identical |
   | "Disable 000-default (if nothing else uses it)?" | asked when Debian's example site would answer in place of the pages. Answer `y` |

   Other questions are rare: "Continue anyway?" (this is not Debian 13), "Enable the sites ... all the same?" (another
   site of Apache already has the server's name), "Replace ...?" (a file of Apache was changed by hand).

5. The end looks like this. Keep the code for the next section: it works for one hour.

   ```
   Setup code: xxxx-xxxx-xxxx-xxxx
   Open https://svc.example.net/voice-apps/setup and type it there before 15:42 CET (60 min).
   ...
   ==> Done
   ```

The names can also be given on the command line: `--host svc.example.net --publisher cucm-pub.example.net`. With
`--publisher ""`, the pages have no image of Cisco's.

If it stops, its last line begins with `error:`. See
[Installation and upgrade](troubleshoot.md#installation-and-upgrade). You may run it again at any time. What it
installs, step by step: [reference](reference.md#what-the-installer-does).

## First setup

1. Open `https://svc.example.net/`. The browser warns about the certificate: this is Debian's self-signed one, until you
   [give the server its own](#the-certificate-of-this-server). Accept it for now. "Voice Apps Setup" opens.
2. **Code**: type the setup code, then **Next**. (Its hour is over? `sudo -u voice-apps voice-apps setup-code`, on the
   server, prints a new one.)
3. **CUCM**: fill in "CUCM Publisher" (its name as in its certificate), "AXL Account" and "AXL Account Password". Type
   the password twice, the second time in "Confirm AXL Account Password". Leave "AXL Version" at 15.0 for CUCM 15.
4. Click **Use the Certificate Presented by CUCM**.

   - The page says that the system's authorities already trust it: the field stays empty. This is right, change nothing.
   - The certificate is put in "CUCM Certificate", and a list below shows it: compare the SHA-256 of the first line with
     the "tomcat" certificate in **Cisco Unified OS Administration > Security > Certificate Management**. Go on only if
     they are identical.

   ([CUCM's certificate](use.md#cucms-certificate) says more.)
5. Click **Test Connection**. The page must say "Connection to CUCM successful". Then **Next**.
6. **Administrators**: the CUCM groups whose members may log in, one per line. Add single accounts under
   "Administrator Accounts" if you need to. Click **Read from CUCM**: the page lists who will be able to log in. Check
   that you are in the list, then **Next**.
7. **Finish**: read the summary, then click **Finish**. "Setup Complete" is shown. Nothing was saved before this.
8. Click **Log In**, and log in with your CUCM account. "Voice Apps Administration" opens.

**Back** opens the step before, and what you did stays. **Cancel** ends the setup: nothing is saved.

Then set the time zone of the pages, if it is not the server's: **System > General Settings**.

Each message of the wizard, its cause and its cure: [CUCM](troubleshoot.md#cucm) and
[The setup wizard](troubleshoot.md#the-setup-wizard).

### The certificate of this server

Browsers warn as long as the server has Debian's self-signed certificate. Replace it with one for `svc.example.net`,
signed by an authority that your browsers trust:

1. Copy the certificate (with its chain) and its key to the server, for example `/etc/ssl/certs/svc.pem` and
   `/etc/ssl/private/svc.key`. The key must be readable by root only.
2. In `/etc/apache2/sites-available/svc-ssl.conf`, change these two lines:

   ```apache
   SSLCertificateFile    /etc/ssl/certs/svc.pem
   SSLCertificateKeyFile /etc/ssl/private/svc.key
   ```

3. Check, then restart Apache:

   ```bash
   apache2ctl configtest && systemctl restart apache2
   ```

The upgrades keep this file as you made it. The renewal of this certificate is yours: neither Voice Apps nor CLM does
it.

## The applications

Each one is installed, and later upgraded, from the link of its repository. There is no code to copy, and nothing to set
for the installation. In any order:

| Application | | Repository |
|---|---|---|
| PDM | Phone Directories Manager | `https://github.com/darkponay/voice-pdm` |
| UMB | Unified Messaging Bridge | `https://github.com/darkponay/voice-umb` |
| PRC | Phone Remote Control | `https://github.com/darkponay/voice-prc` |
| CLM | Certificate Lifecycle Manager | `https://github.com/darkponay/voice-clm` |
| STM | SIP Trunk Manager | `https://github.com/darkponay/voice-stm` |
| Voice Apps itself (see [Upgrade](#upgrade)) | Voice Apps | `https://github.com/darkponay/voice-apps` |

**On the pages**:

1. Log in to Voice Apps Administration, then **Software Upgrades > Install/Upgrade**.
2. Paste the link, then **Next**. The page says what is there: the application, its version, the version installed
   now, the commit, and what restarts. Nothing is changed yet.
3. Click **Install**. "Installation Status" opens and follows the installation, with its log. You may leave the page:
   the installation goes on.
4. Wait for "Installation successful: Phone Directories Manager 0.3.0 is installed and running." (with the application's
   own name and version), then **Finish**.

An application takes a few minutes. The first installation of STM compiles Asterisk: up to an hour on a small server.

The application is now in the **Navigation** menu, and in **System > Installed Applications**. Its own docs/setup.md
says what to set on its pages.

**On the server's command line**, as root, the same installation:

```bash
voice-apps-install https://github.com/darkponay/voice-pdm
```

It says what it found, asks "Install it? [y/N]", installs, and shows the log. The options:
[Commands](use.md#commands). The links it takes: [Which links](reference.md#which-links). What it refuses, and why:
[What is accepted](reference.md#what-is-accepted).

## Check that it works

On the pages:

- **About** shows "Last Successful CUCM Read: 0 minutes ago" (a few minutes at most).
- **System > Administrators** lists the people you expect.
- **System > Installed Applications** says "Running" for each application.
- The header and the toolbar have CUCM's look, with the Cisco logo.

On the server, as root:

```bash
sudo -u voice-apps voice-apps check
```

It ends with a line such as "Administrators 4 account(s) may log in", without "WARNING".

If something is wrong: [Troubleshoot](troubleshoot.md).

## Upgrade

The same as the installation, with the same link, for an application and for Voice Apps:
**Software Upgrades > Install/Upgrade**, or `voice-apps-install <link>` as root on the server.

- When an application's new version needs a newer Voice Apps, the page says so: upgrade Voice Apps first.
- The version in service is copied first. If the new one does not run, the copy is put back by itself:
  [Backups and the way back](reference.md#backups-and-the-way-back).
- An application is stopped for a few seconds. Its settings and its data stay.

**Voice Apps itself**: `https://github.com/darkponay/voice-apps`

- Its service restarts before the end: everybody is logged out of every application. The applications' work goes on.
  Log in again, the one who started it first: "Installation Status" opens and says how it ended.
- Apache restarts too: every application is unreachable for a few seconds.
- The server's name, the CUCM settings, the administrators, the applications and `install.toml` stay. CUCM's images are
  fetched again.
- It asks nothing. What it would have asked is under the result: a site file of Apache that you changed is "kept as it
  is"; a CUCM certificate that this server does not trust "is not accepted". To see the certificate and accept it, run
  `bash /opt/voice-apps/src/deploy/install.sh` on the server.

Do not use `git pull` in `/opt/voice-apps/src`. After an upgrade this folder is a copy, not a clone.

### From the old names

Before version 1.3.0, Voice Apps was called Cisco Apps (`cisco-apps`), and the applications Cisco PDM (`cisco-pdm`),
Cisco UMB, Cisco PRC, Cisco CLM and Cisco STM. A server installed under these names is moved once, on the server's
command line. The pages cannot do it.

The applications are stopped from step 2 until each one is installed again: count a few minutes for Voice Apps, then for
each application. Meanwhile the phones have no directories. With STM, the calls in progress are cut, and no call goes to
the provider or comes from it. Nothing changes in CUCM. The settings, the passwords and the databases are kept.

1. If the server is a virtual machine, take a snapshot: it is the simplest way back. Then, as root, get the new version
   and see what will be done. Nothing changes yet.

   ```bash
   git clone https://github.com/darkponay/voice-apps.git /opt/voice-apps/src
   python3 /opt/voice-apps/src/deploy/from-cisco-names.py --check
   ```

   It stops here if the menu of this server has an application that it does not know: that one would stop working.
   Uninstall it first, and install its version that has the new names at the end. It also shows your own files that use
   an old name.

2. Move. It asks before it begins. If it is cut in the middle, run it again.

   ```bash
   python3 /opt/voice-apps/src/deploy/from-cisco-names.py
   ```

3. Install the new versions with the commands that it shows: Voice Apps, then each application.

   ```bash
   bash /opt/voice-apps/src/deploy/install.sh
   voice-apps-install https://github.com/darkponay/voice-pdm
   ```

4. Log in, and look at each application. Then remove what is left of the old names. The copies hold passwords.

   ```bash
   python3 /opt/voice-apps/src/deploy/from-cisco-names.py --clean
   ```

What to change yourself:

- Your own aliases, scripts and monitoring: `cisco-pdm` is now `voice-pdm`, for the command, the service and the system
  user. The script shows the files where it found an old name.
- Mail rules on CLM's messages: their subject begins with "CLM:", no longer with "Cisco CLM:".
- Bookmarks: `/cisco-apps/` is now `/voice-apps/`. `/pdm`, `/umb`, `/prc`, `/clm` and `/stm` do not change.
- Your own Apache files in `/etc/apache2/svc.d/` or `svc-ssl.d/` that must be read after the applications' files: their
  names must come after `voice-` in the alphabet. The script renames them: `local.conf` becomes `zz-local.conf`. It only
  names those that begin with `cisco-` or `voice-`: they may belong to another application.

The log of before the move stays under the old names: `journalctl -u cisco-pdm`.

## Uninstall

### An application

There is no command for it. Each application's docs/setup.md, "Uninstall", has its exact commands, with what is its own:
[PDM](https://github.com/darkponay/voice-pdm/blob/main/docs/setup.md#uninstall),
[UMB](https://github.com/darkponay/voice-umb/blob/main/docs/setup.md#uninstall),
[PRC](https://github.com/darkponay/voice-prc/blob/main/docs/setup.md#uninstall),
[CLM](https://github.com/darkponay/voice-clm/blob/main/docs/setup.md#uninstall),
[STM](https://github.com/darkponay/voice-stm/blob/main/docs/setup.md#uninstall).

They all do this, in this order (`voice-xxx` is the application). STM has a second service, `voice-stm-asterisk`: use
its own commands.

1. What it made elsewhere is removed first, while it still runs: in CUCM, on the phones, at a provider.
2. Its service stops, and does not start again.

   ```bash
   systemctl disable --now voice-xxx
   ```

3. Its Apache files and its product file go. The application leaves the **Navigation** menu.

   ```bash
   site=$(voice-apps-update --site)
   rm -f /etc/apache2/$site.d/voice-xxx.conf{,.bak} /etc/apache2/$site-ssl.d/voice-xxx-ssl.conf{,.bak}
   rm -f /etc/voice-apps.d/voice-xxx.toml{,.bak}
   gpasswd -d www-data voice-xxx
   apache2ctl configtest && systemctl restart apache2
   voice-apps-update
   ```

4. Its files, its database, its backup and its system user go. This cannot be undone: copy `/var/lib/voice-xxx` first
   if you may need it. It may hold passwords.

   ```bash
   rm -rf /etc/systemd/system/voice-xxx.service{,.old,.d} && systemctl daemon-reload
   rm -f /usr/local/bin/voice-xxx
   rm -rf /opt/voice-xxx /etc/voice-xxx /var/lib/voice-xxx /var/backups/voice-apps/voice-xxx
   userdel voice-xxx
   ```

### Voice Apps itself

**These commands were worked out from the installer. They were not run.** Read each one before you use it.

Uninstall every application first: none of them works without Voice Apps. No installation may be running.

1. Check that no application is left, and note the name of the sites. The second command must print a name, such as
   `svc`.

   ```bash
   ls /etc/voice-apps.d/
   site=$(voice-apps-update --site); echo "$site"
   ```

2. Stop what installs the applications, then the service.

   ```bash
   systemctl disable --now voice-apps-install.socket
   systemctl disable --now voice-apps
   ```

3. Take the two sites out of Apache. If you gave the server its own certificate, note its files first: they are named in
   `/etc/apache2/sites-available/svc-ssl.conf`. If the installer disabled Debian's example site and you want it back:
   `a2ensite 000-default`.

   ```bash
   a2dissite "$site" "$site-ssl"
   rm -f "/etc/apache2/sites-available/$site.conf"{,.bak} "/etc/apache2/sites-available/$site-ssl.conf"{,.bak}
   rm -rf "/etc/apache2/$site.d" "/etc/apache2/$site-ssl.d"
   gpasswd -d www-data voice-apps
   apache2ctl configtest && systemctl restart apache2
   ```

4. Keep a copy of the settings, only if you need one. It holds the password of the AXL account.

   ```bash
   cp -a /var/lib/voice-apps /root/voice-apps-data && chown -R root:root /root/voice-apps-data
   ```

5. Remove the units and the commands.

   ```bash
   rm -rf /etc/systemd/system/voice-apps.service{,.old,.d}
   rm -rf /etc/systemd/system/voice-apps-install.socket{,.d} /etc/systemd/system/voice-apps-install@.service{,.d}
   systemctl daemon-reload
   rm -f /usr/local/bin/voice-apps /usr/local/sbin/voice-apps-update /usr/local/sbin/voice-apps-install
   rm -f /etc/tmpfiles.d/voice-apps.conf /run/voice-apps-install.sock
   ```

6. Remove its files and its system user.

   ```bash
   rm -rf /run/voice-apps.d /opt/voice-apps /etc/voice-apps /etc/voice-apps.d /var/www/voice-apps
   rm -rf /var/lib/voice-apps /var/lib/voice-apps-install /var/backups/voice-apps
   userdel voice-apps
   ```

7. In CUCM, delete the application user `voice-apps-api` and its access control group.

The Debian packages stay, and so do the modules of Apache that the installer enabled: something else may use them. Their
list: [What the installer does](reference.md#what-the-installer-does). Apache's logs of the two sites stay too, in
`/var/log/apache2`.
