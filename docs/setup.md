# Set up Cisco Apps

Once per server, in this order:

1. prepare the server and CUCM: [Before you begin](#before-you-begin), [CUCM setup](#cucm-setup);
2. [install Cisco Apps](#install), with a few commands on the server;
3. [connect it to CUCM](#first-setup), in a wizard on its pages;
4. [install the applications](#the-applications) you want, each from its link.

The examples use `svc.example.net` for this server and `cucm-pub.example.net` for the CUCM publisher. Put your own names
in their place.

## Before you begin

**A server for these applications.**

- Debian 13, with systemd.
- You can log in to it as root (`su -` or `sudo -i`).
- Free disk space. The Debian packages take most of it: about 400 MB for the compiler and the libraries that Cisco STM
  needs (they are always installed). Then each installation asks for 300 MB free, and an upgrade for more: it copies the
  version before.
- No other web site on it, if possible. Cisco Apps installs Apache and two sites of its own.

**A full name for the server**, such as `svc.example.net`. The DNS knows it, and your browser reaches the server with
it. Choose it well: the installer does not change it afterwards. The pages work with this exact name only, not with the
IP address or a short name.

**These connections**, open in your firewall:

| From | To | Port | For |
|---|---|---|---|
| your browser | this server | 443, 80 | the pages (80 only sends the browser to 443) |
| this server | the CUCM publisher | 8443 | AXL, the check of the end users' passwords (UDS), CUCM's images |
| this server | the CUCM publisher | 443 | one image (the Cisco logo of the first page) |
| this server | `github.com` | 443 | the code of Cisco Apps and of the applications |
| this server | PyPI (`pypi.org`, `files.pythonhosted.org`) | 443 | the Python libraries |
| this server | your Debian mirror | as you set it | the Debian packages |

Each application may need more: its own "Before you begin" says so.

**An administrator's account in CUCM**, to do the next section.

## CUCM setup

Cisco Apps and the applications share one CUCM account, the "AXL account". It is an application user, made for this
server alone.

1. Open **Cisco Unified Serviceability**, then **Tools > Service Activation**, and choose the publisher. "Cisco AXL Web
   Service" must be activated.
2. Open **Cisco Unified CM Administration**, then **User Management > User Settings > Access Control Group**. Add a
   group, for example `Cisco Apps API`.
3. Give the group its roles. On the group's page, choose **Assign Role to Access Control Group** in **Related Links**,
   then **Go**. Click **Assign Role to Group**, add the roles, then **Save**. They depend on the applications you want:

   | You want | Roles of the group |
   |---|---|
   | Cisco Apps, Cisco UMB, Cisco CLM or Cisco STM | "Standard AXL API Access" |
   | Cisco PDM too | "Standard AXL API Access", "Standard CCM Admin Users" and "Standard SERVICEABILITY Read Only" |
   | Cisco PRC too | the same three, and "Standard AXL API Users" |

   With all four, every application works. Their documents say what each role is for:
   [Cisco PDM](https://github.com/darkponay/cisco-pdm/blob/main/docs/setup.md#cucm-setup),
   [Cisco PRC](https://github.com/darkponay/cisco-prc/blob/main/docs/setup.md#cucm-setup).
4. Open **User Management > Application User**, then **Add New**. User ID: for example `cisco-apps-api`. Give it a long
   password, add it to the group (**Add to Access Control Group**), then **Save**. Use this account for nothing else.
5. On the same page, click **Edit Credential**, and check "Does Not Expire", then **Save**. An expired password stops
   every login.
6. Choose who may log in to the pages. By default, it is the members of the group "Standard CCM Super Users".

   - An **application user** also needs an AXL role. "Standard CCM Super Users" has one, "Standard AXL API Access".
   - An **end user** also needs the role "Standard CCM End Users". The standard group of this name gives it.

"Standard AXL API Access" lets the account write in CUCM. Only Cisco PDM does so. Without Cisco PDM, you may try
"Standard AXL API Users" with "Standard AXL Read Only API Access" in its place. "Test Connection" says if your CUCM
refuses it: "refuses its reading of the groups".

Cisco PDM and Cisco PRC also need "SOAP - Real-Time Service APIs" running (**Cisco Unified Serviceability > Tools >
Control Center - Network Services**).

## Install

By hand, once. It is what installs everything else afterwards. On the server, as root:

1. Fetch the code. `git` is the only package you install yourself.

   ```bash
   apt-get update && apt-get install -y git
   git clone https://github.com/darkponay/cisco-apps.git /opt/cisco-apps/src
   ```

2. See what the installer would do. Nothing is changed.

   ```bash
   bash /opt/cisco-apps/src/deploy/install.sh --dry-run --host svc.example.net
   ```

3. Install.

   ```bash
   bash /opt/cisco-apps/src/deploy/install.sh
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
   Open https://svc.example.net/cisco-apps/setup and type it there before 15:42 CET (60 min).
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
   [give the server its own](#the-certificate-of-this-server). Accept it for now. "Cisco Apps Setup" opens.
2. **Code**: type the setup code, then **Next**. (Its hour is over? `sudo -u cisco-apps cisco-apps setup-code`, on the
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
8. Click **Log In**, and log in with your CUCM account. "Cisco Apps Administration" opens.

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

The upgrades keep this file as you made it. The renewal of this certificate is yours: neither Cisco Apps nor Cisco CLM
does it.

## The applications

Each one is installed, and later upgraded, from the link of its repository. There is no code to copy, and nothing to set
for the installation. In any order:

| Application | | Repository |
|---|---|---|
| Cisco PDM | Cisco Phone Directories Manager | `https://github.com/darkponay/cisco-pdm` |
| Cisco UMB | Cisco Unified Messaging Bridge | `https://github.com/darkponay/cisco-umb` |
| Cisco PRC | Cisco Phone Remote Control | `https://github.com/darkponay/cisco-prc` |
| Cisco CLM | Cisco Certificate Lifecycle Manager | `https://github.com/darkponay/cisco-clm` |
| Cisco STM | Cisco SIP Trunk Manager | `https://github.com/darkponay/cisco-stm` |
| Cisco Apps itself (see [Upgrade](#upgrade)) | Cisco Apps | `https://github.com/darkponay/cisco-apps` |

**On the pages**:

1. Log in to Cisco Apps Administration, then **Software Upgrades > Install/Upgrade**.
2. Paste the link, then **Next**. The page says what is there: the application, its version, the version installed
   now, the commit, and what restarts. Nothing is changed yet.
3. Click **Install**. "Installation Status" opens and follows the installation, with its log. You may leave the page:
   the installation goes on.
4. Wait for "Installation successful: Cisco Phone Directories Manager 0.2.1 is installed and running." (with the
   application's own name and version), then **Finish**.

An application takes a few minutes. The first installation of Cisco STM compiles Asterisk: up to an hour on a small
server.

The application is now in the **Navigation** menu, and in **System > Installed Applications**. Its own docs/setup.md
says what to set on its pages.

**On the server's command line**, as root, the same installation:

```bash
cisco-apps-install https://github.com/darkponay/cisco-pdm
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
sudo -u cisco-apps cisco-apps check
```

It ends with a line such as "Administrators 4 account(s) may log in", without "WARNING".

If something is wrong: [Troubleshoot](troubleshoot.md).

## Upgrade

The same as the installation, with the same link, for an application and for Cisco Apps:
**Software Upgrades > Install/Upgrade**, or `cisco-apps-install <link>` as root on the server.

- When an application's new version needs a newer Cisco Apps, the page says so: upgrade Cisco Apps first.
- The version in service is copied first. If the new one does not run, the copy is put back by itself:
  [Backups and the way back](reference.md#backups-and-the-way-back).
- An application is stopped for a few seconds. Its settings and its data stay.

**Cisco Apps itself**: `https://github.com/darkponay/cisco-apps`

- Its service restarts before the end: everybody is logged out of every application. The applications' work goes on.
  Log in again, the one who started it first: "Installation Status" opens and says how it ended.
- Apache restarts too: every application is unreachable for a few seconds.
- The server's name, the CUCM settings, the administrators, the applications and `install.toml` stay. CUCM's images are
  fetched again.
- It asks nothing. What it would have asked is under the result: a site file of Apache that you changed is "kept as it
  is"; a CUCM certificate that this server does not trust "is not accepted". To see the certificate and accept it, run
  `bash /opt/cisco-apps/src/deploy/install.sh` on the server.

Do not use `git pull` in `/opt/cisco-apps/src`. After an upgrade this folder is a copy, not a clone.

## Uninstall

### An application

There is no command for it. Each application's docs/setup.md, "Uninstall", has its exact commands, with what is its own:
[Cisco PDM](https://github.com/darkponay/cisco-pdm/blob/main/docs/setup.md#uninstall),
[Cisco UMB](https://github.com/darkponay/cisco-umb/blob/main/docs/setup.md#uninstall),
[Cisco PRC](https://github.com/darkponay/cisco-prc/blob/main/docs/setup.md#uninstall),
[Cisco CLM](https://github.com/darkponay/cisco-clm/blob/main/docs/setup.md#uninstall),
[Cisco STM](https://github.com/darkponay/cisco-stm/blob/main/docs/setup.md#uninstall).

They all do this, in this order (`cisco-xxx` is the application). Cisco STM has a second service, `cisco-stm-asterisk`:
use its own commands.

1. What it made elsewhere is removed first, while it still runs: in CUCM, on the phones, at a provider.
2. Its service stops, and does not start again.

   ```bash
   systemctl disable --now cisco-xxx
   ```

3. Its Apache files and its product file go. The application leaves the **Navigation** menu.

   ```bash
   site=$(cisco-apps-update --site)
   rm -f /etc/apache2/$site.d/cisco-xxx.conf{,.bak} /etc/apache2/$site-ssl.d/cisco-xxx-ssl.conf{,.bak}
   rm -f /etc/cisco-apps.d/cisco-xxx.toml{,.bak}
   gpasswd -d www-data cisco-xxx
   apache2ctl configtest && systemctl restart apache2
   cisco-apps-update
   ```

4. Its files, its database, its backup and its system user go. This cannot be undone: copy `/var/lib/cisco-xxx` first
   if you may need it. It may hold passwords.

   ```bash
   rm -rf /etc/systemd/system/cisco-xxx.service{,.old,.d} && systemctl daemon-reload
   rm -f /usr/local/bin/cisco-xxx
   rm -rf /opt/cisco-xxx /etc/cisco-xxx /var/lib/cisco-xxx /var/backups/cisco-apps/cisco-xxx
   userdel cisco-xxx
   ```

### Cisco Apps itself

**These commands were worked out from the installer. They were not run.** Read each one before you use it.

Uninstall every application first: none of them works without Cisco Apps. No installation may be running.

1. Check that no application is left, and note the name of the sites. The second command must print a name, such as
   `svc`.

   ```bash
   ls /etc/cisco-apps.d/
   site=$(cisco-apps-update --site); echo "$site"
   ```

2. Stop what installs the applications, then the service.

   ```bash
   systemctl disable --now cisco-apps-install.socket
   systemctl disable --now cisco-apps
   ```

3. Take the two sites out of Apache. If you gave the server its own certificate, note its files first: they are named in
   `/etc/apache2/sites-available/svc-ssl.conf`. If the installer disabled Debian's example site and you want it back:
   `a2ensite 000-default`.

   ```bash
   a2dissite "$site" "$site-ssl"
   rm -f "/etc/apache2/sites-available/$site.conf"{,.bak} "/etc/apache2/sites-available/$site-ssl.conf"{,.bak}
   rm -rf "/etc/apache2/$site.d" "/etc/apache2/$site-ssl.d"
   gpasswd -d www-data cisco-apps
   apache2ctl configtest && systemctl restart apache2
   ```

4. Keep a copy of the settings, only if you need one. It holds the password of the AXL account.

   ```bash
   cp -a /var/lib/cisco-apps /root/cisco-apps-data && chown -R root:root /root/cisco-apps-data
   ```

5. Remove the units and the commands.

   ```bash
   rm -rf /etc/systemd/system/cisco-apps.service{,.old,.d}
   rm -rf /etc/systemd/system/cisco-apps-install.socket{,.d} /etc/systemd/system/cisco-apps-install@.service{,.d}
   systemctl daemon-reload
   rm -f /usr/local/bin/cisco-apps /usr/local/sbin/cisco-apps-update /usr/local/sbin/cisco-apps-install
   rm -f /etc/tmpfiles.d/cisco-apps.conf /run/cisco-apps-install.sock
   ```

6. Remove its files and its system user.

   ```bash
   rm -rf /run/cisco-apps.d /opt/cisco-apps /etc/cisco-apps /etc/cisco-apps.d /var/www/cisco-apps
   rm -rf /var/lib/cisco-apps /var/lib/cisco-apps-install /var/backups/cisco-apps
   userdel cisco-apps
   ```

7. In CUCM, delete the application user `cisco-apps-api` and its access control group.

The Debian packages stay, and so do the modules of Apache that the installer enabled: something else may use them. Their
list: [What the installer does](reference.md#what-the-installer-does). Apache's logs of the two sites stay too, in
`/var/log/apache2`.
