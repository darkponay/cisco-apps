# Troubleshoot Voice Apps

Search this page for the words you see. "..." in a message stands for a name, a number or a reason. The commands run on
the server, as root.

- Nothing opens: [First checks](#first-checks), then [The pages do not open](#the-pages-do-not-open).
- The login page opens, but refuses you: [Nobody can log in](#nobody-can-log-in).
- A message speaks of CUCM: [CUCM](#cucm).
- One application only does not work: its own docs/troubleshoot.md, in [its repository](setup.md#the-applications).

## First checks

The first line that fails says where to look.

```bash
systemctl status voice-apps --no-pager       # does the service run?
apache2ctl configtest                        # does Apache accept its files?
systemctl status apache2 --no-pager          # does Apache run?
sudo -u voice-apps voice-apps check          # the database, then CUCM
curl --unix-socket /run/voice-apps/http.sock http://localhost/health   # its state: "ready": true when all is well
journalctl -u voice-apps -n 50 --no-pager    # its log, the last lines
```

`check` shows one line for each thing it tests. All is well when it ends with the lines "Administrators ... account(s)
may log in" and "Users ...", without "WARNING". When it stops with `error:`, look for that text in [CUCM](#cucm). If this text is "HTTP 401",
do not run it again: each run sends the refused password once more, and CUCM may lock the account.

In the answer of `/health`:

| Key | What it says |
|---|---|
| `ready` | `true`: all is well. `false`: CUCM is not set up, or its last read failed. People can still log in until the list is 15 minutes old |
| `setup_mode` | `true`: CUCM is not set up yet. Do the [first setup](setup.md#first-setup) |
| `administrators` | how many accounts may log in; `null`: the list was not read yet |
| `administrators read (seconds ago)` | how old the list is. Above 900 (15 minutes), nobody can log in |
| `users`, `users read (seconds ago)`, `users' reading` | the same for the users, and `ok` or why they cannot be read. Only when **System > User Access** names a group. `ready` does not depend on them: the administrators work without them |
| `cucm` | `ok`, or why CUCM cannot be read |
| `phones for the applications` | what the applications asked Voice Apps to read of CUCM's phones, how long ago, and the `problems` of the last try. Empty when none ever asked. When none asks any more, the times only grow: that is no fault |
| `applications` | the applications of the **Navigation** menu |

## The pages do not open

| What you see | Why | What to do |
|---|---|---|
| The browser finds nothing at `https://svc.example.net/` | Apache or the server is stopped, or the DNS or a firewall is in the way | `apache2ctl configtest`, then `systemctl restart apache2`. From your computer: does the name lead to the server, and is port 443 open? |
| The browser warns about the certificate | The server has Debian's self-signed certificate, or its own has expired | [The certificate of this server](setup.md#the-certificate-of-this-server) |
| "The login page of this server does not answer: its service, voice-apps, is not running" | The service is stopped, or Voice Apps is being upgraded | Wait a minute: the page opens the login page by itself. Else `systemctl restart voice-apps`, then `journalctl -u voice-apps -n 50` |
| Another web page, for example "Apache2 Debian Default Page" | Another site of Apache answers for this name | Run `bash /opt/voice-apps/src/deploy/install.sh` again: it names that site, and offers to disable Debian's |
| "Voice Apps Setup" in place of the login page | CUCM is not set up yet | [First setup](setup.md#first-setup) |
| "HTTPS only." | The request did not come through the HTTPS site of Voice Apps | Open `https://svc.example.net/`. If it stays, an Apache file was changed: run the installer again and answer `y` for its files |
| "Form refused (wrong origin)." | The page was opened by its IP address, or by another name | Open it with the exact name of the server. `voice-apps-update --host` prints it |
| "The common login of this server does not answer (its service, voice-apps, is not running?). Try again in a moment." in an application | Voice Apps' service is stopped. The application's work goes on | `systemctl restart voice-apps` |
| "... is not among the applications of this server now (its product file cannot be used?). Try again in a moment." | The application was installed a few seconds ago, or its product file is missing or wrong | Try again in 10 seconds. Else `voice-apps-update` says what is wrong with the file (`warning: ... is left out`). Install the application again |
| An application is not in the **Navigation** menu | The same | The same |
| The login page and an application send you to each other for ever | The application's Apache file is not the one of its installer | Install the application again, with the same link |
| Apache's "Service Unavailable" at an application's address | That application's service is stopped | Its own docs/troubleshoot.md |

## Nobody can log in

### What to do first

1. Does **one person** fail, or everybody? One person: look for the message in
   [the next table](#messages-of-the-login-page).
2. Everybody: `sudo -u voice-apps voice-apps check` says what CUCM answers. Look for it in [CUCM](#cucm).
3. The AXL account's password, CUCM's address or its certificate changed: open the setup wizard again. It starts from
   the present settings.

   ```bash
   sudo -u voice-apps voice-apps setup-code
   ```

   It prints a code and the address to open. Correct what changed in the step "CUCM", then go to **Finish**.

### Messages of the login page

| What you see | Why | What to do |
|---|---|---|
| "Enter your username and your password." | A field is empty | Fill in both |
| "Wrong username or password, or account not authorized." | One of these. The page does not say which, on purpose: a wrong password; an account that CUCM has locked, or whose password has expired; an account that is neither an administrator nor a user here; an end user without the role "Standard CCM End Users"; an application user without an AXL role; an ID that exists in CUCM both as application user and as end user; a user ID with "/", ":" or "\\" | `sudo -u voice-apps voice-apps admins test bjones` says whether this account is an administrator, a user or neither, and warns when a role is missing. Then it asks for the password and says what CUCM answers: this counts as one login. An empty password sends nothing |
| "Too many attempts. Try again in ... minutes: Voice Apps stops before CUCM locks the account." | 3 wrong passwords for this account (2 for the AXL account), or 10 from this address. Nothing more is sent to CUCM | Wait. Every try before the end is refused, even with the right password, but it does not lengthen the wait |
| "A check is already in progress. Try again in a few seconds." | The same user ID is being checked, or several logins from your address, or many at once | Wait a few seconds |
| "The password check by CUCM is unavailable. Try again later." | The account is known, but CUCM did not answer for the password: AXL for an application user, UDS for an end user | `sudo -u voice-apps voice-apps check`: its lines "AXL" and "UDS". Is the publisher in service? Is port 8443 open? |
| "The accounts could not be read from CUCM: no login possible for now. Try again later." | The administrators were not read for 15 minutes, or not yet since the service started | `sudo -u voice-apps voice-apps check`, then [CUCM](#cucm). When CUCM answers again, the login works within a minute |
| The same, followed by "CUCM refuses Voice Apps' own account; next try at ..." | The AXL account is locked in CUCM, or its password changed there | Unlock it, or open the setup wizard and type the new password: [CUCM refuses the AXL account](#cucm-refuses-the-axl-account) |
| "Your session has expired. Please log in again." | 30 minutes without a click, or 8 hours in all | Log in again |
| "Voice Apps was restarted. Please log in again." | Its restart ends every session | Log in again |
| "The users could not be read from CUCM: only administrators can log in for now." after any refusal | The administrators were read, the users were not for 15 minutes | **System > User Access** says why, and so does `journalctl -u voice-apps`. When CUCM gives them again, they can log in |
| "Your account is accepted, but no application is open to users yet. Ask your administrator." | The password is right, and the account is a user's, but no application is ticked for users | Tick one in **System > User Access**. "None to choose" there: no application of this server has pages for users |
| "Your account may no longer log in here (its groups in CUCM changed): the session is closed." | The account left the groups chosen, or was deleted or made inactive in CUCM | Put it back in the group in CUCM |
| "... has its own login page: click Go." | That application does not use this login | Click **Go** |

**CUCM has locked your account?** It depends on its credential policy in CUCM. With the "Enhanced Security Credential
Policy", 3 wrong passwords lock it until an administrator unlocks it. This login page lets 3 through, so it can lock
such an account. With the "Default Credential Policy", CUCM locks after 5, for 30 minutes: this page alone cannot do
it. To unlock an account in CUCM: its page in **User Management**, **Edit Credential**, check "Reset Hack Count", then
**Save**.

### Messages once logged in

| What you see | Why | What to do |
|---|---|---|
| "Your rights cannot be checked: CUCM could not be read for 15 minutes. Try again later." | CUCM does not answer any more. Your session is still there | [CUCM](#cucm). The page works again as soon as CUCM is read |
| "Your account may not use .... Your applications are at ..." | The account is a user's. This application is for administrators, or it is not ticked in **System > User Access** | Open the address given. Else tick the application, or make the account an [administrator](use.md#administrators) |
| "This page is for administrators only." in an application | The same, for one page of an application that is open to users | Use the application's menus |
| "CUCM refuses the password of Voice Apps' account ... (locked?): Voice Apps no longer reads CUCM and will try again at ..." (a warning on every page) | The AXL account is locked in CUCM, or its password changed | [CUCM refuses the AXL account](#cucm-refuses-the-axl-account) |
| "This form was already sent, or its page is too old: nothing was done again. Check the page as it is now, then try again if needed." | A double click, or a page left open for long | Look at the page, then do it again if needed |
| "The attempted action was a violation of security protocols and will not be allowed. ...", or "Form refused (expired page)." | The page is from an earlier session | Open the page again from the menu |
| "The request is too large." | A pasted text is too long | Paste the certificates only |
| "The form is not complete." | What was sent does not come from this page as it is now, for example after an upgrade | Open the page again from the menu |
| "The requested page does not exist." | The address is not one of Voice Apps': a mistyped one, for example | Use the menus |
| "An error has occurred" | A fault in Voice Apps | `journalctl -u voice-apps -n 50` has the reason |
| "Last Successful CUCM Read: none yet (the reads fail: see System > CUCM Settings)" on **About** | CUCM was never read since the service started | [CUCM](#cucm) |

## The setup wizard

At `https://svc.example.net/voice-apps/setup`. Nothing is saved before **Finish**. The messages about CUCM are in
[CUCM](#cucm).

| What you see | Why | What to do |
|---|---|---|
| "Setup Code - is Required. ..." | The field is empty | Type the code. Capitals, spaces and dashes do not matter |
| "This code is not (or no longer) valid. ..." | Its hour is over, a newer code was printed, or a setup was finished with it | `sudo -u voice-apps voice-apps setup-code` prints a new one |
| "Too many wrong codes from this address: try again in ... minutes." | 3 wrong codes from your address | Wait 30 minutes, or use a browser at another address |
| "A check is already in progress. Try again in a few seconds." | Several codes at the same time from your address | Wait a few seconds |
| "The setup session has ended (30 minutes without activity, code expired or replaced, or setup finished): nothing was saved. Type a valid code to start again." | As it says. A second person who types the code also ends your session | Print a new code, and begin again |
| "First test the connection to CUCM (step “CUCM”)." | A later step was opened first, or the connection changed | Do the step "CUCM" |
| "First choose the administrators (step “Administrators”)." | The same | Do the step "Administrators" |
| "Type the password of the AXL account in CUCM." | No password was typed yet | Type it, in both fields |
| "AXL Account Password and Confirm AXL Account Password fields do not match. ..." | The password was not typed twice in the same way. It was not sent to CUCM | Type it again, in both fields |
| "The password typed was not kept (it is never shown again): type it again." | Another field was refused | Type it again |
| "Nobody could log in: no active CUCM account is in these groups or among these accounts. Nothing was kept." | A wrong name of group, an empty group, or inactive users | Compare the group's name with **User Management > User Settings > Access Control Group** in CUCM, letter by letter |
| "The administration groups and accounts are both empty: nobody could log in." | Both fields are empty | Write a group or an account |
| "The settings could not be saved (database). Click Finish again." | The server's disk is full, or the database cannot be written | `df -h /var/lib`, `journalctl -u voice-apps -n 20`, then **Finish** again |

`setup-code` itself refuses with "run voice-apps as the owner of /var/lib/voice-apps (sudo -u voice-apps voice-apps
...), not as root": put `sudo -u voice-apps` before the command.

## CUCM

These messages come from the setup wizard, **System > CUCM Settings**, **System > Administrator Access**, **System >
User Access** and `voice-apps check` (in shorter words there). "Nothing was kept." or "Nothing was saved." after them
means that the settings before are still in use.

### The connection

| What you see | Why | What to do |
|---|---|---|
| "Voice Apps cannot reach ... on port 8443 (...): check the name or the address." | The name is unknown, or nothing listens there | Check the publisher's name. On the server: `getent hosts cucm-pub.example.net` |
| "... does not answer on port 8443 (timeout): check the name, the address and the firewall." | A firewall drops the connection, or CUCM is stopped | Open port 8443 from this server to the publisher |
| "The certificate presented by ... is not recognized (...): ..." | Neither this server's authorities nor "CUCM Certificate" vouch for it. Often: CUCM's certificate was renewed | **Use the Certificate Presented by CUCM**, compare its SHA-256 with CUCM's, then **Save**. More: [CUCM's certificate](use.md#cucms-certificate) |
| "The certificate of ... is not issued for this name (...): ..." | The publisher was typed as an IP address or a short name | Type the name that is in CUCM's Tomcat certificate, in full |
| "The certificate presented by ... has expired (...): renew CUCM's Tomcat certificate." | As it says | Renew it in Cisco Unified OS Administration, or with CLM. Check this server's clock too: `timedatectl` |
| "Voice Apps cannot read the certificate of ... (port 8443): ..." | The button could not reach CUCM | As for "cannot reach" above |
| "The CUCM certificate typed cannot be loaded (...)." | The pasted text is damaged | Paste the whole certificate again |
| "... does not answer AXL (HTTP 404): activate “Cisco AXL Web Service” on the publisher ..." | The AXL service is off, or this is not the publisher | **Cisco Unified Serviceability > Tools > Service Activation**, on the publisher |
| "CUCM refuses the AXL request (...): is the AXL version ... CUCM's (15.0 for CUCM 15) or an older one?" | "AXL Version" is newer than CUCM | Type CUCM's version, such as 14.0 |
| "CUCM is limiting requests right now (...): try again in a minute." | CUCM slows down its AXL clients | Wait a minute. If it comes back, look for another program that asks CUCM too much |
| "CUCM is not answering yet: the test goes on. Try again in a moment.", or "CUCM is not answering yet: try “Use the Certificate Presented by CUCM” again in a moment." | CUCM is slow | Wait, then click again |
| "A check with this account is already in progress. Try again in a few seconds." | Two tests at once | Wait a few seconds |
| "CUCM answered in an unexpected way (...)." | Something else than CUCM, or a fault in CUCM | Read the reason between the parentheses. Is it the publisher? Does `https://cucm-pub.example.net:8443/axl/` ask for a login in a browser? |

`voice-apps check` stops at the first thing that fails. "not set up yet (... missing)", at its line "CUCM", means that
the [first setup](setup.md#first-setup) was not finished. The other messages:

| What you see | The same as |
|---|---|
| "error: cannot reach CUCM: ..." | "Voice Apps cannot reach ...", "... does not answer ...", or a certificate that is not trusted: the reason follows |
| "error: HTTP 401: CUCM refused the API user (wrong password or unknown user)" | "CUCM refuses the account ... or its password" below |
| "error: HTTP 403: CUCM accepted the API user but it lacks a role (see the documentation, “CUCM setup”)" | "... refuses AXL (HTTP 403)" below |
| "error: AXL keeps answering HTTP 404: is the AXL service active?" | "... does not answer AXL (HTTP 404)" above |
| "error: HTTP 503: CUCM is throttling requests" | "CUCM is limiting requests right now" above |
| "error: SOAP fault ..." | "CUCM refuses the AXL request (...)" above, or "... refuses its reading of the groups" below |
| "error: cannot load ..." | "The CUCM certificate typed cannot be loaded (...)." above |
| "error: CUCM UDS ..." | AXL works, User Data Services do not: end users cannot log in, application users can. Look at UDS on the publisher |

### CUCM refuses the AXL account

| What you see | Why | What to do |
|---|---|---|
| "CUCM refuses the account ... or its password (HTTP 401). ..." | A wrong user ID or password, a locked account, or an expired password | Check them in CUCM. Do not try many times: 2 refusals, and Voice Apps waits 30 minutes. `voice-apps check`, `voice-apps admins` and `voice-apps phones` do not have this limit: each run sends the password once |
| "Too many refused passwords for the account ...: Voice Apps no longer tries it for ... minutes, ..." | 2 refusals in 30 minutes. Nothing was sent this time | Wait, or make another AXL account in CUCM and type that one |
| "CUCM accepts the account ... and its password, but refuses AXL (HTTP 403): ..." | The account has no AXL role | Give its group the roles of [CUCM setup](setup.md#cucm-setup). The message names the read-only ones; "Standard AXL API Access" does it too |
| "CUCM accepts the account ..., but refuses its reading of the groups (...): give it “Standard AXL API Access” ..." | The read-only AXL role is not enough on this CUCM | Give the group "Standard AXL API Access" in its place |
| "This password contains characters that CUCM does not accept (or it is too long)." | It was not sent | Type it again, by hand |
| "CUCM refuses the password of Voice Apps' account ... (locked?): Voice Apps no longer reads CUCM and will try again at ..." | CUCM refused the saved password: the account is locked, or its password changed. Voice Apps tries again once, 35 minutes later, so as not to lock it more | **Locked**: unlock it in CUCM, and find who types its password wrong. Voice Apps then goes on by itself at the time shown, or at once after `systemctl restart voice-apps` (everybody is logged out). **Changed**: save the new one in **System > CUCM Settings**. Nobody can log in: `sudo -u voice-apps voice-apps setup-code` |

An account with the "Enhanced Security Credential Policy" is locked by CUCM after 3 wrong passwords, until an
administrator unlocks it. After a change of its password, Voice Apps, PDM and PRC may each send the old one once: that
is 3. [To change the password](use.md#the-connection-to-cucm) tells how to avoid it.

### The groups and the accounts

| What you see | Why | What to do |
|---|---|---|
| "CUCM has no access control group “...”: nobody can log in through it." | The name is not exactly CUCM's | Copy the name from CUCM |
| "“...” is not an active CUCM user." | An account named in "Administrator Accounts" does not exist, or is inactive | Correct it, or remove it |
| "“...” exists in CUCM as both an application user and an end user: it is left out." | Voice Apps cannot know which one logs in | Delete or rename one of the two in CUCM |
| "The administrators have not been read in CUCM yet." (**System > Administrators**) | The service has just started, or CUCM does not answer | Wait a minute, then [First checks](#first-checks) |
| In `voice-apps admins`: "WARNING: ..." under an account | It lacks a role to log in with | Give it the role that the line names |

### The phones that the applications ask for

Some applications get CUCM's phones from Voice Apps, which reads them once for all
([how often](reference.md#network)). To try it now, on the server: `sudo -u voice-apps voice-apps phones`. It shows each
phone, its language, its address and its users. These messages come from it, from `/health` and from the journal:

| What you see | Why | What to do |
|---|---|---|
| "reading the phones' addresses in CUCM: HTTP 403: ..." | The account may not ask where the phones are registered | Give its group "Standard CCM Admin Users" and "Standard SERVICEABILITY Read Only": see [CUCM setup](setup.md#cucm-setup) |
| "reading the phones' addresses in CUCM: HTTP 404", or a connection that is refused | The service that answers does not run | Start "SOAP - Real-Time Service APIs": **Cisco Unified Serviceability > Tools > Control Center - Network Services**, on the publisher |
| "Exceeded allowed rate", or "CUCM is throttling requests", for the addresses | More than 15 questions a minute, from all the programs that ask CUCM | Voice Apps makes 2 a minute at most. Look for the other programs. The limit is the Enterprise Parameter "Allowed Device Queries Per Minute" |
| "CUCM server(s) that did not answer: ...", or "... that said nothing of their phones: ..." | A server of the cluster is stopped, or the publisher cannot reach it | Put this server, or its link with the publisher, back in service. What was known of its phones counts for one hour. After that, the applications refuse them |
| "NOTE: ... gave no phone: it has none, or it did not answer. ..." (`voice-apps phones`) | CUCM says the same in both cases | Is this server running? Then it only has no phone |
| "CUCM names none of these phones: none is registered, or a CUCM server did not answer" | As it says | Are phones registered in CUCM? If so, look at the service "Cisco RIS Data Collector" on each server: **Cisco Unified Serviceability > Tools > Control Center - Network Services** |
| "reading the phones in CUCM: ...", or the lines, the languages, the "users' Controlled Devices", the "application users' Controlled Devices", the "end users" | CUCM refuses this list. The applications go on with the last one | The reason follows: see [The connection](#the-connection) |
| "the copy of CUCM's lists, ..., cannot be used: ..." | The file `phones.db` is damaged | Nothing to do: it is made again |

## The connected systems

**Test Connection**, on the page of the system, says what is wrong. "..." stands for the name of the system.

| What you see | Why | What to do |
|---|---|---|
| "... does not answer: its name is not known." | This server cannot find the name. Names that end with `.local` are often known to other computers only | Write the IP address, or add the name to your DNS |
| "... does not answer: it refuses the connection.", "...: no connection could be made.", "...: no connection in 10 seconds." | It is off, the port is wrong, or a firewall is in between | Check the address and the port. Home Assistant's own port is 8123. From this server: `curl -v http://192.0.2.50:8123/` |
| "... did not answer in 10 seconds." | It took the connection, and said nothing | Check the port, then the device |
| "... does not answer: its certificate is not accepted (...)." | The certificate is out of date, has another name than the address, or nobody that this server trusts signed it | Correct it on the device, or remove the check mark of "Check the Certificate": [what this means](reference.md#passwords-and-security) |
| "...: no secure connection could be made (is https right for this port?)." | The port answers without HTTPS. Or the device only knows an old HTTPS (TLS 1.0 or 1.1, old ciphers), which this server refuses | Write `http://`, or the port of HTTPS. For an old device: update it, or enable TLS 1.2 on it |
| "... closed the connection without a whole answer." | Often, the port wants HTTPS and the address says `http://`. Or the system is restarting | Write `https://`, or check the port, then try again |
| "... refuses the token (401 Unauthorized).", "... refuses the user or the password ...", "... refuses the header ..." | It is wrong, or it was deleted on the device | Make a new one there, and type it here |
| "... asks for HTTP Digest, which is not possible here: only HTTP Basic is (401 Unauthorized)." | The password may be right: the device wants it in another way | A new password changes nothing. Choose HTTP Basic or a token on the device, if it has one |
| "... asks for an authentication (401 Unauthorized)." | "Authentication" is "< None >" | Choose what the device wants |
| "... answered 403 Forbidden." | The device does not allow this request: it got no password, token or header, or a wrong one, or this user may not do it. Home Assistant says it when it has banned this server's address after wrong tokens | Check "Authentication" and what is typed below it, then the device's own journal. For Home Assistant: the file `ip_bans.yaml` |
| "... answered 404 Not Found.", or another number | 404: something else is at this address. 400: often, `http://` on a port of HTTPS; for Home Assistant, also a proxy that it does not trust. 502, 503: a proxy answers, and the system behind it does not | Check the address and the port, then the proxy, then the system |
| "... answered with a redirection to ..., which is not followed." | The device sends to another address, often from http to https | Write that address, if it is the right one |
| "... answers, but not as Home Assistant does: ..." | Something else is at this address | Check the address and the port |
| "For another address, another authentication, or a certificate that is not checked, type the password or the token again: ..." | The one that is kept goes only where it was typed for | Type it again |
| "... answered with more than 1024 KB: ...", "... answered in a compressed form ...: the answer was not read." | The system answers. What it answers there is not for this test | Nothing here: try it in the application |
| "... was not asked: its user, its header or its token has a character that HTTP does not take." | A space or a line break came with a copy | Type it again |
| "... The database refused the change." | The disk is full, or the database cannot be written | `df -h /var/lib`, `journalctl -u voice-apps -n 20` |
| The test works, and the application still fails | The application learns a change within 30 seconds. Or this user of Home Assistant may not do what is asked | Wait, then that application's log |

## The settings pages

After "Update failed.", nothing was saved.

| What you see | Why | What to do |
|---|---|---|
| "Update failed. Please correct the values of these fields: ...", or a sentence that begins with the name of a field | A value is missing, or has not the right form. The text under the field says what it takes | Correct it |
| "Update failed. This configuration was changed by ... while this page was open. ..." | Somebody else saved this page since you opened it | Look at the values now, make your change again, **Save** |
| "For another publisher or another account, type the password again: ..." | A saved password is sent only where it was typed for | Type the password in "AXL Account Password", and again in the field below it |
| "AXL Account Password - is Required. ..." | There is none in the database | Type it, in both fields |
| "AXL Account Password and Confirm AXL Account Password fields do not match." | The password was not typed twice in the same way. It was not sent to CUCM | Type it again, in both fields |
| "The password typed was not kept (it is never shown again): type it again." | Another field was refused | Type it again |
| "The CUCM publisher and the AXL account must stay set." | One of them is not in the database | Set it in **System > CUCM Settings** |
| "The administration groups and accounts are both empty: nobody could log in." | As it says | Write a group or an account |
| "Nobody could log in: no active CUCM account is in these groups or among these accounts." | A wrong name, or an empty group | Compare the name with CUCM's |
| "With these settings, your account ... is no longer an administrator: you lose Voice Apps Administration, and cannot come back to it by yourself. ..." | You are not in the new groups. Nothing is saved yet | Add yourself, or click **Save** again if this is what you want |
| "With these settings, ... accounts become administrators, with every right in every application: ..." | The new groups or accounts let somebody in who is not an administrator now. Nothing is saved yet | Check each name. Click **Save** again if they are right. People who should see only what is theirs belong in [Users](use.md#users) |
| "CUCM has no access control group “...”." under "User Groups" | The name is not exactly CUCM's | Copy the name from CUCM |
| "The users could not be read from CUCM (...). The last list read stays in use for 15 minutes.", then "... Nobody but the administrators can log in for now." | The reason is between the parentheses. The administrators work as usual | [The connection](#the-connection). It is read again by itself |
| "... is open to users, but its product file cannot be used now: nobody can open it. It stays ticked." | The application was not installed to the end, or its file in `/etc/voice-apps.d` has a mistake | `voice-apps-update` says what is wrong in the file. Install the application again |
| "CUCM cannot be read now. Try again in a moment.", or "CUCM is not answering yet: the groups are still being read. Try again in a moment." | A change of the groups is read in CUCM before it is saved | Try again, then [CUCM](#cucm) |
| "The settings could not be saved (database)." | The disk is full, or the database cannot be written | `df -h /var/lib`, `journalctl -u voice-apps -n 20` |
| A saved change is not in an application | Applications learn it within 30 seconds | Wait. Then: that application's log |

**Help > This Page** says what each field takes. For a certificate, "Paste one or more certificates in PEM format ..."
and "It cannot be read: paste the whole certificate, ..." both mean that the whole text is needed, with its lines
`-----BEGIN CERTIFICATE-----` and `-----END CERTIFICATE-----`.

## Images of CUCM

The logo, the toolbar's icons and the login page's picture come from your CUCM publisher. The pages work without them.

```bash
voice-apps-update --images     # fetch them all again: it says what is missing, and why
```

| What you see | Why | What to do |
|---|---|---|
| "CUCM images: all 43 in /var/www/voice-apps/cucm ..." | All is well | A browser may keep the old ones for a day: reload with Ctrl+F5 |
| "CUCM images: ... of 43 in ...; missing: ..." | Some could not be fetched. The `warning:` lines above say why | See the next lines |
| "(no CUCM publisher set)" in that line, or "warning: no CUCM publisher is set: run voice-apps' deploy/install.sh to set one" | The installer was run without a publisher | `bash /opt/voice-apps/src/deploy/install.sh --publisher cucm-pub.example.net` |
| "warning: CUCM's images on https://...:8443 cannot be fetched: ..." with "certificate verify failed" or "its certificate is not the one accepted ..." | This server does not trust CUCM's certificate, or CUCM has a new one | `bash /opt/voice-apps/src/deploy/install.sh`: it shows the SHA-256, to compare with CUCM's and accept |
| "warning: CUCM's images on https://...:443 cannot be fetched: ..." | Port 443 of the publisher is closed to this server | Only the Cisco logo of the first page is missing. Open the port if you want it |
| "warning: CUCM image ... is left out: ..." | Your CUCM does not have this file | Nothing: the page does without it |
| Under an installation's result: "... the certificate of ... is not accepted" | An upgrade asks nothing, so it did not accept a new certificate | The same installer, by hand |
| The images are there on Voice Apps' pages, but not in one application | That application's Apache file | Install the application again |

The publisher of the images is the installer's (`/etc/voice-apps/voice-apps.toml`). It is not changed by **System > CUCM
Settings**: after a move to another CUCM, run the installer again with `--publisher`.

## Installation and upgrade

### The link is refused

The message is under the field "Repository or Release Link", in the Status box, or after `error:` on the command line.
Nothing was changed.

After **Check for Upgrades**, on **System > Installed Applications**, these messages, and those of
[The installation is refused](#the-installation-is-refused), tell why the upgrade of an application is "Unknown". They
begin with its name, unless they are true for all of them.

| What you see | Why | What to do |
|---|---|---|
| "Repository or Release Link - is Required. ...", "Give a link: ...", "This is not a link. ...", "This is not one link. ...", "This link names no repository. ..." | The field is empty, or holds something else than one link | Copy the address of the repository from the browser |
| "Only links of github.com are accepted: ..." | Another site | Use the link of [The applications](setup.md#the-applications) |
| "This is the link of a file. ...", "This page is neither a repository nor one of its releases. ..." | The link of a file, a branch or a commit | Copy the link of the repository's first page |
| "This repository is not an application of this server: ..." | It was not made for Voice Apps. The end of the message says what it lacks | Check the link. Those of the present applications: [The applications](setup.md#the-applications) |
| "This server does not install software from .... The owners it allows are in /etc/voice-apps/install.toml, on the server." | That GitHub account is not allowed here | [What is accepted](reference.md#what-is-accepted) |
| "This server allows no owner: /etc/voice-apps/install.toml is not there, or names none." | The file was removed or emptied | Write `owners = ["darkponay"]` in it |
| "/etc/voice-apps/install.toml names no owner of GitHub." | `owners` holds something else than names of GitHub accounts: an address, for example | Write the name alone: `owners = ["darkponay"]` |
| "GitHub has no public repository at this address." | A typing error, or a private repository. After **Check for Upgrades**: the repository that the application was installed from is not public any more or, when it is not known, no owner of `install.toml` has one of this name | Check the link. If the repository of an installed application has moved: install it once from the new link. If it has none: upgrade it from its folder (`voice-apps-install --folder`) |
| "... has no release ...", "... has no release yet.", "... is not a release of an application: their names are of the form v1.2.3." | This release does not exist, or is not one of an application | Use the repository's own link |
| "This repository is empty." | It holds nothing yet | Check the link |
| "This server cannot reach github.com.", "GitHub did not answer in time. Try again later.", "GitHub is not answering yet. Nothing was changed. Try again later." | No connection from this server to GitHub | `curl -I https://github.com` on the server. Behind a proxy: [Network](reference.md#network) |
| "GitHub refuses more requests of this server for now. Try again later." | GitHub limits what one address may ask | Wait, then try again |
| "GitHub did not answer as expected (...)." | The reason is between the parentheses. Often a proxy or a firewall that answers in GitHub's place | `curl -I https://github.com` on the server |
| "GitHub is not answering yet, and the check goes on. ..." | The answers take more than 20 seconds | Open **System > Installed Applications** again |
| "What the last check found is not known any more. Click Check for Upgrades." | Since the page was opened, another check could not read this repository, or Voice Apps restarted | As it says |
| "git is not installed on this server." | The package was removed | `apt-get install git` |
| "This server cannot read the link (...)." | A fault of this server, such as a full disk | `df -h`, then try again |

### The installation is refused

Nothing was changed.

| What you see | Why | What to do |
|---|---|---|
| "... needs voice-apps level ...: upgrade Voice Apps first." | The application is newer than Voice Apps | [Upgrade](setup.md#upgrade) Voice Apps, then the application |
| "... does not use this server's login: a newer version is needed." | An old version of the application | Use its latest release |
| "... is older than the version installed, ...: it cannot be installed over it.", "Version ... is installed: an older one is not installed over it." | A version is never installed over a newer one | Use a newer release |
| "The release ... holds version ...: its files were not changed for it." | A mistake in that release | Use another release. Tell its author |
| "This version changed on GitHub since it was shown." | A newer commit came after **Next** | Click **Next** again |
| "The disk of ... is too full: ... MB are needed, ... MB are free." | As it says | `df -h`, then free some space. The copy of an application that runs well may go: `rm -r /var/backups/voice-apps/voice-xxx` |
| "Another installation is in progress on this server.", "Another session is installing software (started by ...): this page follows it." | One runs at a time | Wait for its end |
| "The installed version cannot be copied (...)." | The backup failed, often because the database cannot be read | The reason is between the parentheses. The service's own log may say more |
| "The installer of this server does not answer (...). Nothing was changed." | "voice-apps-install.socket": the installations from the pages were turned off. Another name: the command is missing | `systemctl enable --now voice-apps-install.socket`, or use the command line. Missing: `bash /opt/voice-apps/src/deploy/install.sh` |
| "The installer of this server did not say whether it started: ..." | No answer in time | Look at "Installation Status" before you try again |

### The installation failed

"Installation Status" says why, and what runs now. Its log has the rest.

![Installation Status: the upgrade failed because PDM did not start, and the version before was put back](images/installation-failed.png)

| What you see | What runs now | What to do |
|---|---|---|
| "The installation of ... failed: .... Nothing was changed." | What ran before | Correct the reason, install again |
| "... was put back and is running." | The version before. [How](reference.md#backups-and-the-way-back) | Read the end of the log: it has the last lines of the new version's own log |
| "... runs, but not all of version ... could be put back (the log says what). Install it again." | The version before, without some of its files | Read the log, then install that version, or a newer one |
| "... could not be put back: ... does not run. Its copy is on the server, in ...." | Nothing | `journalctl -u voice-xxx -n 50`. Then install the same version again: it repairs |
| "... was removed again. Its settings and its data are kept." | Nothing: it was the first installation | Read the log, correct, install again |
| "... does not run, and not all of it could be removed (the log says what). ..." | Nothing. Some of its files are left | The same: the next installation uses them again |
| "... runs: it is not undone. Install it again." | The new version, but one step failed after it | Correct the reason, install again |
| "The installation of ... was interrupted (the server restarted, or the installer was stopped). ..." | Not known. Nothing was put back | Look at **System > Installed Applications**, then install it again |
| "It is not known whether ... runs: check it, then install it again." | Not known | The same |

| Reason in the message | Why | What to do |
|---|---|---|
| "unexpected error: ..." | A fault that the installer did not foresee | Look at the application, then install it again. The journal has more: `journalctl -t voice-apps-install`, `journalctl -u 'voice-apps-install@*'` |
| "... does not stay in service" | The new service stops, or does not answer for 30 seconds in a row | The log shows its last 30 lines |
| "Apache refuses its configuration (the log says why)" | A file of Apache is wrong. The application's own were put back | `apache2ctl configtest` names the file and the line |
| "Apache does not start: no application can be reached ..." | As it says | `systemctl status apache2`, `journalctl -u apache2 -n 50` |
| "an application's Apache snippets do not remove its HTTPS header (above): upgrade that application first" | An old application on this server. The log names the header | Upgrade that application, then Voice Apps |
| "the installer had not ended after 2 hours: it was stopped" | A very slow server or network | Install again |
| "the installer stopped (exit status ...)" | See the last lines of the log | The same |

After a success, the Status box may still show a line:

- "The shared login does not answer ...: nobody can log in to it yet": `systemctl status voice-apps`.
- "... does not answer at https://...: see Apache's error log on the server.": see [Logs](#logs).
- "... kept as it is": a file that you had changed was not replaced. This is normal for the certificate of the server.

### The installer, run by hand

What `bash /opt/voice-apps/src/deploy/install.sh` may say before it stops:

| What you see | What to do |
|---|---|
| "error: run as root (su - or sudo -i first), or with --dry-run to see the steps" | Become root |
| "error: this server is not Debian 13" | Use Debian 13 |
| "error: not a full host name: ..." | Give one with a dot: `--host svc.example.net` |
| "error: not a host name or IPv4 address: ... (--publisher)" | Give the publisher's name alone, without `https://` or port |
| "WARNING: ... cannot be reached on port 8443 (above): CUCM's images are not fetched now" | The installation goes on, without CUCM's images. Check the name and the firewall, then run it again |
| "error: voice-apps is installed for ... : this script does not move it to another name (...)" | The name cannot be changed. [Uninstall](setup.md#uninstall), then install with the new name |
| "WARNING: ... presents another certificate than the one accepted earlier (...)" | CUCM's certificate was renewed. Compare the new SHA-256 with CUCM's, then accept it |
| "error: voice-apps did not start (above: its last log lines; systemctl status voice-apps): Apache was not changed" | Read the lines above it |
| "error: Apache refused voice-apps' files (above): they were taken back, apache2 was not restarted" | Read what Apache says above it. The sites work as before |
| "error: Apache refuses its configuration (above; not voice-apps' files: unchanged): apache2 was not restarted" | Another file of Apache is wrong: `apache2ctl configtest` names it |
| "WARNING: ... and ... proxy to the same backend host, ...: one application would answer for the other" | Upgrade the application whose address is `http://localhost/...`. The installation goes on |

## Logs

```bash
journalctl -u voice-apps                  # the service: logins, refusals, settings changed, reads of CUCM
journalctl -t voice-apps-install          # the installations and upgrades: who asked, how each one ended
less /var/lib/voice-apps-install/log      # the whole log of the last installation
less /var/log/apache2/svc-ssl-error.log   # Apache, HTTPS site: why a page did not come
less /var/log/apache2/svc-ssl-access.log  # Apache, HTTPS site: each request
```

Port 80 has its own two files, `svc-error.log` and `svc-access.log`. `svc` is the first part of the server's name.

Lines of the service worth knowing:

| Line | Meaning |
|---|---|
| `login bjones (administrator, end, Standard CCM Super Users, UDS) from 192.0.2.10, to voice-pdm` | who logged in, as administrator or as user, through which group, from where, to which application |
| `login refused for bjones from 192.0.2.10: CUCM refused the password` | a wrong password, or a locked account |
| `login of bjones from 192.0.2.10: password accepted, but CUCM refuses the check (no "Standard CCM End Users")` | a role is missing |
| `login refused from 192.0.2.10: an account that may not log in (password not sent)` | the name typed is neither an administrator's nor a user's |
| `login throttled from 192.0.2.10` | too many wrong passwords: nothing was sent |
| `administrators: added ...; removed ...` | the groups changed in CUCM |
| `administrators: reading CUCM failed: ...` | CUCM cannot be read. Said once, then every hour |
| `CUCM refused the API user's password (account locked, or password changed?): nothing is sent before 15:42, then one request tries again` | the AXL account is refused |
| `administrators: CUCM can be read again` | the end of the trouble |
| `bjones saved “CUCM Settings”: ...` | which settings were changed, and by whom |

Never in the log: a password, a setup code, a name typed that is neither an administrator's nor a user's (it may be a
password typed in the wrong field).
