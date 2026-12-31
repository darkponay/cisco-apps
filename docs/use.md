# Use Voice Apps

What is common to every application of the server is done here: logging in, choosing who may, the connection to CUCM,
the installations. What belongs to one application is on that application's own pages.

## The pages

`https://svc.example.net/` is the login page. "Voice Apps Administration", `https://svc.example.net/voice-apps/`, has
these pages:

| Menu | What it is for |
|---|---|
| **System > Administrators** | who the administrators are, and through which group |
| **System > Installed Applications** | the applications, their versions, the upgrades there are, and whether they run |
| **System > CUCM Settings** | the publisher, the AXL account, its password, CUCM's certificate |
| **System > Connected Systems** | Home Assistant, and the devices asked over HTTP |
| **System > Administrator Access** | the CUCM groups and accounts that have every right |
| **System > User Access** | the CUCM groups whose end users log in as users, and what they may open |
| **System > General Settings** | the time zone of the times shown, in every application |
| **Software Upgrades > Install/Upgrade** | installing or upgrading an application, or Voice Apps |
| **Help > Contents**, **Help > This Page** | the online help, in a window of its own |
| **About** (also **Help > About**) | the version, when CUCM was last read, your previous login |

The pages look like CUCM's and work like them. The **Navigation** menu, at the top right, leads to the other
applications and to Cisco Unified CM Administration: choose one, then **Go**. The **Status** box says what the last
action did.

**Help > This Page** says what each field takes, and its default. On **Administrator Access** and **General Settings**,
**Set to Default** puts the defaults on the page. Nothing is saved before you click **Save**.

The pictures in these documents show made-up data, with simple icons in place of CUCM's.

## The login

One login opens every application that you may use. **Logout**, in any of them, closes them all.

**To log in:**

1. Open `https://svc.example.net/`, by this exact name.
2. **Navigation**: choose the application to open. The server's address alone chooses Voice Apps Administration. An
   application's own address, such as `https://svc.example.net/pdm/`, chooses that application.
3. **Username** and **Password**: those of your CUCM account. The user ID is written in full, as CUCM shows it.
4. Click **Login**.

![The login page: Navigation at the top right, Username and Password under it](images/login.png)

**Who may log in.**

- **The administrators**: the members of the CUCM groups chosen in **System > Administrator Access** ("Standard CCM
  Super Users" by default), and the accounts named there. They can be application users or end users of CUCM. Each one
  may do everything, in every application.
- **The users**, if you want some: the end users of the CUCM groups chosen in **System > User Access**. They open only
  the applications ticked there, and see only what belongs to their own phones: see [Users](#users).

**How the password is checked.** By CUCM, once, at each login. It is neither stored nor logged.

| Account | Checked with | What it needs in CUCM |
|---|---|---|
| Application user | AXL | an AXL role, for example "Standard AXL API Access" |
| End user | User Data Services (UDS) | the role "Standard CCM End Users" |

For an end user synchronized from LDAP, CUCM asks the directory. The directory's own rules for wrong passwords then
apply.

**Wrong passwords.** After 3 wrong passwords for an account, the login page sends nothing more to CUCM for it, until 30
minutes have passed since the last one. The limit is 2 for the AXL account, and 10 for one client address. The count is
the same for all the applications. A login that succeeds clears the account's count. A restart of Voice Apps does not.

This is meant to leave your account usable: CUCM locks an account, whoever tries, by its credential policy.

| Policy of the account in CUCM | It locks after | For |
|---|---|---|
| "Default Credential Policy" | 5 wrong passwords in 30 minutes | 30 minutes |
| "Enhanced Security Credential Policy" | 3 wrong passwords in 15 minutes | until an administrator unlocks it |

So with the "Enhanced Security Credential Policy", 3 wrong passwords on this login page do lock the account in CUCM.

**The session.** It is the same one for all the applications.

- It ends after 30 minutes without a click, and after 8 hours in any case.
- Five minutes before the end, a box says "Your Session is about to expire." **Continue** extends the session, **Sign
  Out** closes it.
- A restart of Voice Apps ends every session. A restart of an application ends none.

**When CUCM does not answer**, nobody can log in: no password can be checked. Open sessions go on for 15 minutes, with
the last lists read. Then the pages say that the rights cannot be checked.

**When Voice Apps does not run**, `https://svc.example.net/` says so, and nobody can open the pages of any
application. The applications' work goes on: the phones' directories, the trunks, the voice messages.

What the login page can answer, and what to do: [Nobody can log in](troubleshoot.md#nobody-can-log-in).

## Administrators

CUCM decides who is an administrator. No list is kept here.

**To see who the administrators are:** open **System > Administrators**. It shows each account, the group that lets it
in, and how its password is checked.

![Find and List Administrators: four accounts, and the group that lets each one in](images/administrators.png)

**To add somebody:**

1. In Cisco Unified CM Administration, open **User Management > User Settings > Access Control Group**.
2. Add the account to one of the groups chosen here, for example "Standard CCM Super Users".
3. An end user also needs the role "Standard CCM End Users"; an application user, an AXL role.

There is no need to wait for the next read: a login with a user ID that is not in the list makes Voice Apps read the
groups again. If this first try is refused, try again 10 seconds later.

**To remove somebody:** take the account out of the group in CUCM. It loses access to every application at its next
click after the next read, one minute later by default. If it is also in a group of **System > User Access**, it goes on
as a user: take it out of that group too.

**To let another CUCM group in**, or a single account:

1. Open **System > Administrator Access**.
2. Write the group's exact name in "Administration Groups", or the user ID in "Administrator Accounts": one per line.
3. Click **Save**. The groups are read in CUCM first. Nothing is saved if nobody could log in any more.
4. The page lists the accounts, and names those that would become administrators. Check them: each one gets every right
   in every application. Then click **Save** again. It also asks when you would lose your own access.

A group of its own, for example `Voice Apps Administrators`, lets people in without making them CUCM administrators.

**To check one account** without the login page, on the server:

```bash
sudo -u voice-apps voice-apps admins              # the administrators (a WARNING: a role is missing), how many users
sudo -u voice-apps voice-apps admins test bjones  # administrator, user or neither; then CUCM checks the password once
```

The second command counts as one login: a wrong password counts in CUCM. Leave the password empty to send nothing.

## Users

A user is a CUCM end user who logs in without being an administrator. For example, Anne Smith opens an application made
for that, and finds there what belongs to the phones that she controls in CUCM, and nothing else. She sees neither Voice
Apps Administration nor the other applications.

Nobody is a user until you name a group. Not every application has pages for users: **System > User Access** offers only
those that have some, and names the others beside "For Administrators Only".

**To open an application to users:**

1. In Cisco Unified CM Administration, choose the access control group. "Standard CCM End Users" holds everybody who may
   open the Self Care Portal. A group of your own, for example `Voice Apps Users`, holds only the people you put in it.
2. Check that these people have the role "Standard CCM End Users". A group of your own does not give it by itself.
   Without it, CUCM refuses even the right password.
3. Check that the phones of each user are in "Controlled Devices", on the user's page in CUCM.
4. Here, open **System > User Access**. Write the group's exact name in "User Groups", one per line, and tick the
   application.
5. Click **Save**. The groups are read in CUCM first: a name that CUCM does not have is refused.

![User Access: a CUCM group, its 24 members, and an application open to them](images/user-access.png)

"Members" then says how many active end users are in these groups. Somebody added to the group in CUCM can log in after
the next read, one minute later by default.

**To close an application to users:** clear its box, then **Save**. It counts at their next click, also when CUCM does
not answer. An empty "User Groups" closes everything to users.

**Somebody who is both** an administrator and a user is an administrator.

## The connection to CUCM

Everything is in **System > CUCM Settings**. **Test Connection** tests the values on the page and saves nothing.
**Save** tests them too, and saves nothing if they do not work. A saved change is in service at once here, and within
30 seconds in every application. Nobody is logged out.

**To change the password of the AXL account:**

1. Change it in Cisco Unified CM Administration.
2. At once, type the new one in "AXL Account Password" and again in "Confirm AXL Account Password", then click **Save**.

Do not wait between the two. As soon as CUCM refuses the old password, Voice Apps, PDM and PRC each stop after one try.
That is already three wrong passwords, enough to lock the account with the "Enhanced Security Credential Policy". To
avoid it, make a second account with the same group, and save it here in place of the first.

**To use another publisher or another account:** type the new value, and the password again. A saved password is never
sent to another address, or for another account. PDM restarts by itself for another publisher.

**When nobody can log in any more** (the password was changed in CUCM, and nobody saved it here):

1. On the server: `sudo -u voice-apps voice-apps setup-code`. It prints a code, and the address to open.
2. The setup wizard opens with the present settings. Correct them, then **Finish**.

### CUCM's certificate

Voice Apps and the applications always check CUCM's certificate. There are two ways to trust it:

- **"CUCM Certificate" is empty**: it must be signed by an authority that this server trusts. This is best when a public
  authority signed it, such as Let's Encrypt. Its renewals then need nothing.
- **A certificate is pasted there**: CUCM's own (self-signed), or the one of the authority that signed it. It is then
  the only one trusted.

**Use the Certificate Presented by CUCM** reads the one that the publisher presents on port 8443. It leaves the field
empty if this server trusts it already. Else it puts it in the field: compare its SHA-256 with the "tomcat"
certificate in **Cisco Unified OS Administration > Security > Certificate Management** before you save.

**Before CUCM's certificate is renewed:**

- By CLM on this server: nothing to do. It gives the new certificate to Voice Apps, which trusts it too. The page shows
  it under "Also Trusted".
- In another way, with an empty field: nothing to do, if the same kind of authority signs it.
- In another way, with CUCM's own certificate in the field: the connection stops at the renewal, and nobody can log
  in. Paste the new certificate below the old one before, or use `setup-code` after.

### After an upgrade of CUCM

1. Fetch its images again, on the server as root: `voice-apps-update --images`. Browsers keep the old ones for a day
   at most.
2. "AXL Version" may stay as it is: CUCM also answers older versions. Change it to the new one, then **Test
   Connection**.

## The connected systems

A connected system is a server or a device that the applications ask over HTTP: a Home Assistant server, a relay, a
gate. Its address and its token are typed once, here. The applications that use the connected systems get them all, and
their pages name them.

![A connected system: its name, the applications that get it, its address and its token](images/connected-system.png)

**To add a Home Assistant server:**

1. In Home Assistant, make a user for this use, without administrator rights. Log in as this user. Click its name, then
   **Security**, and create a long-lived access token at the end of the page. Copy it: Home Assistant shows it once.
2. Here, open **System > Connected Systems**, click **Add New**, choose "Home Assistant", then **Next**.
3. Type a name, the address, for example `http://192.0.2.50:8123`, and the token. Click **Save**.
4. Click **Test Connection**. It says the version of Home Assistant, and that the token is accepted.

**To add another device:** choose "HTTP". "Authentication" says how the device knows who asks: a user and a password, a
token, or a header of its own such as `X-Api-Key`. **Test Connection** then says that the device answers. It cannot say
if the password is right: this is seen in the application that uses it.

**Who gets the token.** Every application named beside "Given To" gets every connected system, with its password or its
token. An application has this right when its product file says `connected_systems = true`. The others are told nothing.

**When the token is typed again.** The token that is kept goes only to the address it was typed for. Type it again when
you change the address or the authentication, or remove the check mark of "Check the Certificate".

**A change** is in service within 30 seconds in the applications. A new name changes nothing for them.

**To delete one:** look first, in the applications named by the question, for what uses it. Voice Apps does not know.
The same system added again is another one for the applications.

## The installations

**To install** an application: [The applications](setup.md#the-applications).

**To upgrade** what is installed, Voice Apps too:

1. Open **System > Installed Applications** and click **Check for Upgrades**. Voice Apps reads every repository on
   GitHub, in a few seconds. Nothing is installed.
2. Under "Available Upgrade", click the version. For example, 0.4.0 beside Phone Directories Manager.
3. The page says what restarts. Click **Install**. The rest is as for an [installation](setup.md#the-applications).

- GitHub is asked only when somebody clicks. "Last Check" says when the last check was. What it found is forgotten when
  Voice Apps restarts: "Not checked".
- A click on a version reads its repository again: the page may show a version that is newer still.
- One application at a time. A version without a link cannot be installed now, and the **Status** box says why. Most
  often it needs a newer Voice Apps: begin with it.
- "Unknown": the **Status** box says why. [What it means](troubleshoot.md#the-link-is-refused).
- [What an upgrade does](setup.md#upgrade), and the way back.

**To see the last installation again:** **System > Installed Applications**, then **Related Links: Installation
Status**. All of them, with who asked: `journalctl -t voice-apps-install` on the server.

**To forbid installations from the pages**, on the server as root:

```bash
systemctl disable --now voice-apps-install.socket
```

The page then answers "The installer of this server does not answer". The command `voice-apps-install` goes on
working, and the upgrades of Voice Apps leave this as it is. To allow them again:
`systemctl enable --now voice-apps-install.socket`.

**To install from another GitHub account:** see [What is accepted](reference.md#what-is-accepted).

## Commands

On the server. The service's commands run as the user `voice-apps`:

```bash
sudo -u voice-apps voice-apps setup-code        # a one-time code that opens the setup wizard, for one hour
sudo -u voice-apps voice-apps settings          # every setting, and where it comes from (never the password)
sudo -u voice-apps voice-apps check             # test CUCM and the database
sudo -u voice-apps voice-apps phones            # CUCM's phones, their users and addresses, read now
sudo -u voice-apps voice-apps admins            # the administrators, how each password is checked, how many users
sudo -u voice-apps voice-apps admins test USER  # what this account may do, then its password with CUCM (asks for it)
```

- No command changes a setting: they are changed on the pages.
- `setup-code --minutes 15` gives the code another life than an hour (1 to 1440 minutes).
- As root, they refuse ("run voice-apps as the owner of /var/lib/voice-apps"): a file of the database that belongs to
  root could stop the service.
- `-v`, before the command, shows more messages.

The installation of applications, as root:

```bash
voice-apps-install LINK            # say what is at this link, ask, then install or upgrade it
voice-apps-install LINK --yes      # the same without asking
voice-apps-install --folder PATH   # the same from a folder of this server, before a version is published
voice-apps-install --show LINK     # what is at this link, in JSON; installs nothing (any user may run it)
voice-apps-install --upgrades      # the same for each installed application (as root)
```

- It ends with 0 only when the installation is complete.
- Once it has started, Ctrl+C or a lost connection does not stop it: "(the installation goes on)".

The server's preparation, as root for the two that write (the first two):

```bash
voice-apps-update               # fetch the missing images of CUCM, make the applications' private sockets
voice-apps-update --images      # fetch all of CUCM's images again
voice-apps-update --check       # check the applications' product files and the images; writes nothing
voice-apps-update --require 12  # exit status 0 if this voice-apps gives level 12 or later (for installers)
voice-apps-update --site        # svc: the name of the Apache sites
voice-apps-update --host        # svc.example.net
voice-apps-update --probe NAME  # "trusted" or "untrusted", then the SHA-256 of NAME's certificate (port 8443)
voice-apps-update --version     # voice-apps 1.7.0 (level 12)
```
