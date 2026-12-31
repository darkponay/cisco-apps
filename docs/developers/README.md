# Create an application

This guide is for a developer who knows a little Python, and nothing of Voice Apps. At its end, your own application is
in the **Navigation** menu of a server, beside the others.

You do not start from nothing. [example](example/) is a small application that is complete: Hello. It has one page with
a form, an online help, a database, a login, an installer and its tests. You copy it, give it your name, and change it
step by step.

You do not draw the pages either. You say what is in a page: a title, buttons, fields. Voice Apps' library draws it, as
CUCM's own pages.

Two other documents go further. [contract.md](contract.md) has every rule, name and message. [pages.md](pages.md) says
how the pages are made, and which words they use.

In this guide, your application is `voice-xyz`, its full name is XYZ, and the server is `svc.example.net`.

**What was tried.** Only the tests of Voice Apps run the example. They install it, upgrade it and undo an upgrade, on a
made-up server: the installer is the real one, but the commands that change a server (`systemctl`, `apache2ctl`,
`pip`...) are imitations. They open its pages behind the real login service. They also run the commands of step 1 that
copy and rename. Two things were never tried: the example on a real server, and its installation by the real `pip`.

## What an application is

An application is a web service written in Python, and a few small files that tell the server where to put it.

```text
                     https://svc.example.net/xyz/...
   +-----------+                              +----------------------------+
   |  browser  | ---------------------------> |  Apache                    |
   +-----------+                              |  the site of Voice Apps    |
         |                                    |  + YOUR two small files    |
         | no login yet:                      +----------------------------+
         | the login page, at /                             |
         |                                                  |  /run/voice-xyz/http.sock
         v                                                  v
   +-----------------------+   whose cookie is this?  +----------------------------+
   |  Voice Apps           | <----------------------- |  YOUR service              |
   |  login, menu,         |                          |  pages, /health            |
   |  settings of CUCM     | -----------------------> |                            |
   +-----------------------+   Bob Jones, an          +----------------------------+
         |                     administrator                |
         v                                                  v
   +-----------+                                  /var/lib/voice-xyz/voice-xyz.db
   |   CUCM    |                                  YOUR database (SQLite)
   +-----------+
```

What happens when somebody opens one of your pages:

1. The browser asks Apache for `https://svc.example.net/xyz/about`. Apache is the web server that all the applications
   share.
2. Your Apache file says: what begins with `/xyz/` goes to the service `voice-xyz`. Apache sends the request through a
   *Unix socket*: a file by which two programs of the same server talk to each other.
3. Your page asks Voice Apps whose cookie came with the request. This is one line of code, with Voice Apps' library,
   `voiceapps_client`.
4. Nobody is logged in? The browser goes to the login page, then comes back. Else your page is shown, with the same
   header and the same **Navigation** menu as in every application.

Who does what:

| Voice Apps gives | Your application brings |
|---|---|
| The server: Debian's packages, Apache and its two sites | Its two Apache files |
| The login page, the administrators, the users, the sessions | One call at the start of each page |
| The header, **Navigation**, **Logout**, the inactivity box | Nothing |
| The look of the pages and how they work: menus, forms, lists, questions, online help | What is in them: titles, buttons, fields, rows, words |
| The settings of CUCM and the time zone, entered once | Its own settings, on its own pages |
| CUCM's images (logo, icons) | Nothing: the library's pages use them |
| The installation from a link, the copy before an upgrade, the way back | `deploy/install.sh`, which puts the files in place |

This is the page of the example, drawn by Voice Apps' library from a title, a button and one field:

![Hello, Greeting Configuration: one required field, Save, and the message Update successful](../images/hello.png)

**Voice Apps does not change** when you add an application. It finds yours by its files, and all their names come from
one name, `voice-xyz`.

## What you need

- **A computer** with Python 3.11 or later, git, and the Internet: `pip` takes the libraries from PyPI, the public index
  of Python's packages. On Windows, type the commands of this guide in Git Bash, with `python` in the place of
  `python3`. The pages and the tests run on Windows too. The service itself does not: it needs Unix sockets.
- **A copy of Voice Apps**. It holds the example and the library:

  ```bash
  git clone https://github.com/darkponay/voice-apps
  ```

- **A test server** with Voice Apps: [Set up Voice Apps](../setup.md). Take a server that nobody needs: a mistake can
  stop Apache, and every application with it. You need to be root there, and an account that can log in to the pages.
- **A GitHub account**, to publish.

You need very little HTML, for the texts of the online help. You do not need to know Apache, nor systemd, which starts
the services of the server: their files are written already.

## The files

This is the whole example, with a word for each file:

- *required*: without it, or with another name, the installation fails or the application does not open;
- *usual*: every present application has it, or one like it. If you rename it, change what uses it;
- *optional*: you may remove it.

```text
voice-hello/
  .gitattributes                      required  Linux line ends in every file: bash refuses the others
  .gitignore                          usual     what git leaves out
  README.md                           usual     what the application is, for whoever finds the repository
  config.example.toml                 usual     the settings file of the service, as the installer writes it
  pyproject.toml                      required  the name, the version, the Python libraries
  deploy/
    install.sh                        required  installs and upgrades: Voice Apps runs it as root
    apache/
      voice-hello-ssl.conf            required  the pages' address, https://.../hello/
      voice-hello.conf                required  the way from http:// to https://
    voice-apps/
      voice-hello.toml                required  the product file: the name in the menu, the first page
    systemd/
      voice-hello.service             required  how the service is started
  src/
    voicehello/
      __init__.py                     usual     makes the folder a Python package
      cli.py                          usual     the command voice-hello: serve, check, settings
      config.py                       usual     reads the settings file
      server.py                       usual     the service: the pages, /health, the settings of CUCM
      store.py                        usual     the database
      web/
        __init__.py                   usual     the same, for the pages
        views.py                      usual     the pages: who may see them, what they show, what a form does
        templates/
          help/
            greeting.html             optional  the online help of the page with a form: write yours in its place
            troubleshooting.html      usual     the online help: the messages, and what to do
  tests/
    show_pages.py                     optional  shows the pages on your computer, without a server
    test_files.py                     usual     tests the settings, the database, the commands
    test_pages.py                     usual     tests the pages
```

Each file explains itself: its comments say why each part is there.

Four of these files tell others about your application. There is nothing else to declare.

| File | Read by | What, and when |
|---|---|---|
| [pyproject.toml](example/pyproject.toml) | Voice Apps | `name` and `version`, **before** the installation: the page shows them after **Next** |
| | pip | Everything else, during the installation |
| [deploy/install.sh](example/deploy/install.sh) | Voice Apps | The line `VOICE_APPS_LEVEL=12`, **before** the installation |
| | bash, as root | All of it, during the installation |
| [deploy/voice-apps/voice-hello.toml](example/deploy/voice-apps/voice-hello.toml) | Voice Apps | `name`, **before** the installation |
| | Voice Apps | All of its copy in `/etc/voice-apps.d/`, all the time: the menu, the login page, the right to use the login |
| [config.example.toml](example/config.example.toml) | your installer | Once, at the first installation: it makes `/etc/voice-xyz/config.toml` |
| | your service | That file, at each start |
| | Voice Apps | In that file, where your service listens and where its database is, at each installation |

The files of `deploy/apache/` and `deploy/systemd/` are read by Apache and by systemd, once your installer has copied
them to their places.

## Step by step

### 1. Copy the example and give it your name

Choose three things:

- **the short name**: `voice-`, then 2 to 20 small letters or digits. The repository, the service, the system user and
  the folders all have this name;
- **the full name**, for people: XYZ. Leave the word "Cisco" out of it: only Cisco's own products carry that name;
- **the address**: `/xyz/`. See [the ones that are taken](contract.md#the-address): nothing checks this for you.

Then type this in the folder that holds `voice-apps`. Put your names in it: the short one in the place of `xyz`, the
same with a capital letter in the place of `Xyz`, the full one in the place of `XYZ`. The full name may have several
words.

```bash
cp -r voice-apps/docs/developers/example voice-xyz
cd voice-xyz
# the names in the files, in this order: the full name comes after the short ones
find . -type f -exec perl -pi -e 's/voice-hello/voice-xyz/g; s/voicehello/voicexyz/g; s/Voice-Hello/Voice-Xyz/g;
    s/Hello/XYZ/g; s#/hello\b#/xyz#g' {} +
# the names of the files and the folders
find . -depth -name '*hello*' | while read -r file; do
    mv "$file" "$(dirname "$file")/$(basename "$file" | sed 's/hello/xyz/')"
done
# this must find nothing
if grep -rni hello .; then echo "a name of the example is left"; fi
```

Your application works already. Prepare Python, run its tests, and look at its pages:

```bash
python3 -m venv .venv
. .venv/bin/activate              # on Windows: . .venv/Scripts/activate
pip install ../voice-apps/client  # Voice Apps' library: it is on no package index
pip install -e ".[test]"
python -m pytest
python tests/show_pages.py        # then open http://127.0.0.1:8089/ui/about
```

All the tests must pass. A warning about `httpx` is normal.

Somebody is logged in already on these pages, and CUCM's images are missing. Both are normal. **Navigation** does not
name your application there: it shows a fixed list. A change of a text of the online help is seen when you load the page
again. After a change of the Python code, stop the pages with Ctrl+C, and start them again.

Then make it a git repository, and keep this first state:

```bash
git init -b main
git add .
git commit -m "XYZ, from the example of Voice Apps"
```

### 2. Say what it is

`git grep "example application"` finds the sentences that describe the example. Write yours: one short sentence, the
same everywhere.

Then read the product file, `deploy/voice-apps/voice-xyz.toml`, line by line:

- `name` and `notice` are what the login page shows. `name` is also in the menu;
- `url` is the page that opens after the login. Keep `/xyz/about`;
- `order` is the place in the menu. The present applications have 10 to 50;
- `shared_login = true` must stay: without it, nobody can log in;
- `cucm_password` is only for an application that works with CUCM itself: see step 4.

To change the full name later, change it everywhere: `git grep "XYZ"` shows each place.

All the keys: [The product file](contract.md#the-product-file).

### 3. Write the pages

A page is made of four things. Take the page **Greeting** as the model:

| What | Where | In the example |
|---|---|---|
| Its address | `routes()` in `web/views.py` | `Route("/ui/greeting", self.greeting)` |
| Its code: what it shows | a method of `Views`, in the same file | `greeting`, with `_greeting_page` |
| Its line in the menus | `menus()`, in the same file | `Entry("Greeting", "/greeting")` |
| Its online help | a line of `help` in the same file, and a file of `web/templates/help/` | `Topic("greeting", "Greeting Configuration")`, `greeting.html` |

There is no HTML in this list, but for the texts of the online help. `self.page(...)` draws the page from what you give
it: this is the *kit*, a part of Voice Apps' library. What it can draw, and how to ask for it:
[The kit](pages.md#the-kit).

The code uses Starlette, a small library for web pages. To begin, what you see in the example is enough.

The addresses begin with `/ui/` in `routes()`. The browser sees `/xyz/` in its place: Apache translates. **Everywhere
else, write neither of them**, but `/greeting` alone: in `menus()`, in a button, in `self._redirect("/greeting")`. The
library puts the right address before it. The texts of the online help are templates of Jinja2, where `{{ ... }}`
writes a value: write `{{ base }}/greeting` there. A link with `/ui/` works on your computer, and not on the server.

You do not need the greeting any more once you have a page of your own: `git grep -il greeting` names the files that
speak of it.

Every page begins with the same three lines. They ask Voice Apps who is there:

```python
session, refused = await self._guard(request, post=False)
if refused is not None:
    return refused
```

**Never leave them out**: without them, everybody can open the page. `session.userid` is then the user ID in CUCM, and
`session.display_name` the person's name.

What reads or writes the database goes in `await asyncio.to_thread(...)`, as in the example. Else all the other pages
wait for it.

#### A form

A field is described once, in a `Field`: its label, its kind, its limits, and what the online help says of it.
`GREETING` is one. The page, the check of what was typed and the online help are all made from it. The kinds of fields
are in [forms.py](../../client/voiceapps_client/forms.py).

A page that changes something is a form. `save_greeting` shows the five things to do, in this order:

1. ask `_guard` with `post=True`: a form sent from another site is refused;
2. read the form with `self.read_form(...)`. It checks two hidden fields that the library puts in each form. By the
   first one, `csrf`, it knows that the form comes from a page of this session. The second one, `form`, works once: a
   second click does nothing. **Never read a form in another way**: `_guard` does not check these fields for you;
3. check the values with `forms.read([...], form)`, and refuse a form that is not complete (`typed.absent`);
4. when a value is wrong, show the page again, with what was typed and the reason;
5. save, then send the browser to the page to show. A reload then sends nothing twice. What you put in `session.flash`
   is in the Status box of that page.

To add a field, write its `Field`, then name it in five places: in the group of `_greeting_page`, in `forms.read(...)`,
in the page that is shown again, in `forms.refused(...)`, and in the online help (`help_context` and `greeting.html`).

A form may have 300 fields: the hidden ones and the button count too. With more, the answer is
`Too many fields. Maximum number of fields is 300.` It may have 256 KB, and the route of the example takes only 16 KB:
its `max_body_size`. Raise it for a longer form.

The buttons are a list, `buttons=[SAVE]`: they are drawn in the toolbar and again at the end of the page. `SAVE`,
`add_new(...)`, `delete(...)` and `cancel(...)` are ready, in `voiceapps_client.pages`. Another one is
`Button("Reset", "reset", action="reset")`: its word, the name of its icon, and what the form then sends as `action`.
The icons that you may use: [Icons](pages.md#icons).

#### The words, and what the kit does not have

The words of a page are CUCM's: its titles, its buttons, its messages. `voiceapps_client.texts` has the messages, and
[pages.md](pages.md) says which page takes which words. It ends with a [checklist](pages.md#checklist).

A page that the kit cannot draw has a template of your own: see [A page](pages.md#a-page). Three things are forbidden in
it: a script, a style, and anything from another site. The browser blocks them, without a message on the page. Your
rules go in a style sheet, given to `set_up_pages(..., sheet=...)`. A script goes in a file, and its path in
`set_up_common(..., scripts=...)`: see [The library](contract.md#the-library).

Other kinds of pages, as a long run with its progress, are in the present applications: see
[Where to look](#where-to-look).

#### A list, and a page for each object

Most applications keep objects: trunks, phones, rooms. CUCM has a list of them, a page for each one, and a question
before Delete. The kit draws the three, and the example has none of them. SIP Trunk Manager (STM) has them for its
trunks: read `src/voicestm/web/trunks.py` of `https://github.com/darkponay/voice-stm`, with this table beside it:

| You need | The kit has |
|---|---|
| The list, with its search, its sort and its pages | `lists.listing(...)`, then the page `voiceapps/findlist.html` |
| The page of an object, and of a new one | The page `voiceapps/form.html`, as for the greeting. `new=True` for a new one |
| The question before Delete | `self.question(...)` |
| The page of an object that does not exist any more | `self.missing(...)` |
| “Back To Find/List”, in Related Links | `related=[("rooms", "Back To Find/List")]`, and the method `targets`: the page that each name opens |

If your objects are rooms:

1. **The addresses** are `/ui/rooms` for the list, `/ui/rooms/new`, `/ui/rooms/{id:int}`, then `/ui/rooms/{id:int}/save`
   and `/ui/rooms/{id:int}/delete`. The code finds the number in `request.path_params["id"]`. The last address has two
   routes: the one of the question, then, with `methods=["POST"]`, the one that deletes.
2. **The buttons** of a room are `SAVE`, `delete(f"/rooms/{room.id}/delete")` and `add_new("/rooms/new")`; for a new
   room, `SAVE` alone. The list has `list_buttons(listing, add="/rooms/new")`.
3. **Two administrators at the same time**: give `digest=forms.digest(room)` to the page, a sum of the room as it is
   shown. When the form comes back, compare `form.get("digest")` with the sum of the room now. If they are not the same,
   somebody changed the room: show it as it is now, and save nothing.

What the kit cannot do yet: [What our pages do not do yet](pages.md#what-our-pages-do-not-do-yet).

### 4. Keep the settings and the data

Where does a value go?

| The value | Its place |
|---|---|
| CUCM's address, account and certificate, the time zone | Nowhere: Voice Apps gives them. A page finds them in `self.state.settings`. Never ask for them again |
| Every setting of your application, passwords included | The database, with a page to change it |
| What the service needs before it can open its database | `config.toml`. Keep it as short as it is |

**The tables** are in `MIGRATIONS`, in `store.py`: one entry for each version of the tables, a list of SQL commands.
Before your first publication, change the first entry as you like. A database that exists already does not see the
change, and the pages say `An error has occurred`. On your test server, make a new one, as root:

```bash
systemctl stop voice-xyz
rm /var/lib/voice-xyz/voice-xyz.db
systemctl start voice-xyz
```

After the publication, never change an entry: add one at the end. [Later](#later) says why.

**An application that works with CUCM itself**, for example by AXL, CUCM's interface for programs:

1. write `cucm_password = true` in the product file;
2. the settings then hold `api_user` and `password` too, and `tls_context()` for the connection;
3. begin nothing while `settings.ready` is False: CUCM is not set up yet;
4. when CUCM refuses the password, stop. All the applications share this account, and CUCM locks it after a few wrong
   tries: see [The rights](contract.md#the-rights).

**An application that needs CUCM's phones**, their lines, the end users, or to know that a request really comes from a
phone, does not ask CUCM itself: Voice Apps reads them once for all. Write `cucm_phones = true` in the product file, and
use [CUCM's phones](contract.md#cucms-phones).

**An application that asks Home Assistant, or another device over HTTP,** has no page for its address and its token: an
administrator sets them once in Voice Apps. Write `connected_systems = true` in the product file, and use
[the connected systems](contract.md#connected-systems).

**An application for CUCM's end users too**, not only for administrators: each of them sees what belongs to their own
phones. Write `users = true` in the product file, and follow
[Administrators and users](contract.md#administrators-and-users): by default, every page refuses them.

**An application that works without its pages**, for example all night, must go on while Voice Apps restarts. It keeps
the last settings in its own database: see [CUCM's settings](contract.md#cucms-settings).

### 5. Look at the installer

`deploy/install.sh` works for most applications as it is. Only its first lines are yours: `APP`, `NAME`, `PLACE`, and
`VOICE_APPS_LEVEL`, the *level* of Voice Apps that you need: a number that says what it gives. The commands of step 1
changed the first three. Leave the level.

The order of its functions, in `main`, has a reason: the checks change nothing, and the code is the first thing that is
replaced. If your application needs one more step, write it as a function, in this way:

- a check goes in `checks`, with `die "one sentence"`: the page shows this sentence;
- a change goes after `copy_code`, and before `service` when the service needs it;
- a command that changes the server begins with `run`: `--dry-run` then only prints it;
- it asks no question, and it works a second time on the same server;
- it installs no Debian package: see [Changing Voice Apps](contract.md#changing-voice-apps-for-an-application).

A new Python library needs no step: name it in `dependencies` of `pyproject.toml`. A new kind of file beside the Python
code (`.js`, `.gif`, `.html` in another folder) must be named in `[tool.setuptools.package-data]`, in the same file.

All the rules: [deploy/install.sh](contract.md#deployinstallsh).

### 6. Write the tests

`python -m pytest` runs them in a few seconds, without a server: `FakeVoiceApps`, in the library, answers in the place
of Voice Apps. Another part of the library, `voiceapps_client.reading`, reads a page as a person does: `read(answer)`
gives its title, its messages, its fields and its buttons, and `page.press(browser, "Save", greeting="Hello")` sends
its form as a browser does. For each page you add, test at least that:

- without a login, it leads to the login page;
- its form saves, and refuses a wrong value with a reason;
- its form is refused with a wrong token;
- its topic of the online help opens.

`tests/test_pages.py` has these tests for the greeting. Copy them. How a list or a field is drawn needs no test of
yours: the library has them.

`bash -n deploy/install.sh` finds the typing mistakes of the installer. What it does, you see at the next step. Voice
Apps' own tests run the example's installer on a made-up server:
[tests/test_developer_example.py](../../tests/test_developer_example.py).

### 7. Try it on a test server

1. Commit your changes, then copy the folder to the server. This command takes what is committed, with the right line
   ends, and replaces the copy of before (`admin` is your account there):

   ```bash
   git archive --prefix=voice-xyz/ HEAD | ssh admin@svc.example.net "rm -rf voice-xyz && tar -xf -"
   ```

2. On the server, as root, see what the installer would do. Then let Voice Apps install the folder. It asks "Install
   it?" first:

   ```bash
   bash /home/admin/voice-xyz/deploy/install.sh --dry-run
   voice-apps-install --folder /home/admin/voice-xyz
   ```

3. At the end, read `Complete: XYZ 0.1.0 is installed and running.` If there is a line after it, it says what is still
   wrong. If you read `Failed: ` instead, see [When it does not work](#when-it-does-not-work).
4. Open `https://svc.example.net/`, choose XYZ, and log in. Try each page and each form.
5. Ask the service itself, on the server:

   ```bash
   sudo -u voice-xyz voice-xyz check
   curl --unix-socket /run/voice-xyz/http.sock http://localhost/health
   journalctl -u voice-xyz -n 50
   ```

6. Try what goes wrong only later:
   - install the same folder again: nothing may be lost;
   - restart the server: the application must come back;
   - stop Voice Apps (`systemctl stop voice-apps`): your service must go on, and `/health` must answer. Then start it
     again.

After a change, commit, copy and install again. The version may stay the same.

To take the application off the server: [Uninstall](../setup.md#an-application).

### 8. Publish it

1. Make a **public** repository on GitHub, with the name `voice-xyz`.
2. Write `README.md`: what it does, for whom, how to set it up. The present applications also have a folder `docs/`,
   with the same documents in each.
3. Check that the version in `pyproject.toml` is the one you publish. Commit.
4. Make the tag: `v`, then exactly this version. **The tag is the publication**: once a repository has one, only tags
   are installed, never a branch.

   ```bash
   git remote add origin https://github.com/your-name/voice-xyz
   git tag v0.1.0
   git push origin main v0.1.0
   ```

5. On each server that will install it, root allows your GitHub account once. In `/etc/voice-apps/install.toml`:

   ```toml
   owners = ["darkponay", "your-name"]
   ```

   What this account publishes runs as root on that server.
6. In Voice Apps Administration, open **Software Upgrades > Install/Upgrade**. Paste
   `https://github.com/your-name/voice-xyz`, click **Next**, then **Install**.

## Checklist before publishing

- [ ] `git grep -i hello` finds nothing, and no sentence of the example is left.
- [ ] The address is the same in four places: the product file, the two Apache files, `config.example.toml`. `PLACE` in
      `deploy/install.sh` has it too.
- [ ] The address is not the one of another application.
- [ ] `RequestHeader unset X-Voice-Xyz-Https early` is the first rule of **both** Apache files. By this header, your
      service knows that a request came by HTTPS: only Apache may write it.
- [ ] The name after `|` in `ProxyPass` is your application's, not `localhost`.
- [ ] Every page calls `_guard`. Every form is read by `read_form`.
- [ ] With `users = true`: a test opens every route with a user's session, and asks for a phone that is not theirs.
- [ ] Every page passes the [checklist of the pages](pages.md#checklist).
- [ ] `/health` answers without CUCM and without Voice Apps.
- [ ] The installer asks nothing, and works twice on the same server.
- [ ] The application comes back when the server restarts.
- [ ] A change of the tables is a new entry of `MIGRATIONS`.
- [ ] Each new kind of file is in `[tool.setuptools.package-data]`.
- [ ] No password, no real name of a server or of a person, no `config.toml` and no database is in the repository.
- [ ] No image of Cisco is in the repository: Voice Apps gives them.
- [ ] The tests pass. The installation was tried with `voice-apps-install --folder`.
- [ ] The version of `pyproject.toml` and the tag agree.

## When it does not work

First read the log of the installation: it is under the result on the page, and in
`/var/lib/voice-apps-install/log` on the server. Then read your service's own log: `journalctl -u voice-xyz -n 50`.

| What you see | Why | What to do |
|---|---|---|
| `This server does not install software from your-name.` | The server does not know your account | Add it to `owners`: step 8 |
| `The release v1.2.3 holds version 1.2.2: its files were not changed for it.` | The tag and `pyproject.toml` do not agree | Change the version, commit, make a new tag |
| `Failed: a command failed in the step "The Python environment: ...` | pip stopped. Most often it does not reach PyPI, or a library has no such version | Read the lines above it in the log |
| `Failed: XYZ did not start` | The service stops at once. The log has its last lines | Often a file that is not in `[tool.setuptools.package-data]`, a library that is not in `dependencies`, or a line of `config.toml` |
| `Failed: XYZ 1.2.3 does not stay in service.` | It started, then stopped, or `/health` does not answer on its socket | Read its log. Ask `/health` yourself: step 7 |
| `Complete`, but it is not in **Navigation** | Its product file has a mistake | Run `voice-apps-update` as root: a line `warning:` says which |
| The login page comes back again and again | Apache keeps the login's cookie for itself | Put the line `SetEnvIf Request_URI "^" voice_apps_login` back |
| `HTTPS only.` | The header `X-Voice-Xyz-Https`, by which Apache says that the request came by HTTPS, has not the same name everywhere | Compare the two Apache files with `HTTPS_HEADER` in `web/views.py` |
| `Form refused (wrong origin).` | `admin_base_url` is not the address in the browser | Correct `/etc/voice-xyz/config.toml`, restart the service |
| `The attempted action was a violation of security protocols and will not be allowed.` | The session changed: load the page again. If it always says so, a template of yours has a form without the field `csrf` | Draw the form with `page_form`, of the library's `voiceapps/buttons.html` |
| `This form was already sent, or its page is too old: nothing was done again.`, at the first click | The form has no field `form` | The same |
| `The form is not complete.` | `forms.read` asks for a field that the page does not have | Give the same fields to both: step 3 |
| `Too many fields. Maximum number of fields is 300.` | The form has more fields than the library accepts | Give `max_fields` to `self.read_form(...)` |
| `Content Too Large` | The form is larger than its route accepts | Raise `max_body_size` in `routes()`: step 3 |
| `The common login of this server does not answer` | Voice Apps is stopped, or has just been told of your application | Wait 10 seconds. Then `systemctl status voice-apps`. If the other applications work, check `shared_login` and the system user of your service |
| `Service Unavailable`, from Apache | Your service does not run, or Apache may not open its socket | `systemctl status voice-xyz`. Then `id www-data` must name the group `voice-xyz` |
| Another application answers at your address | Two applications have the same address, or the same name after `\|` in `ProxyPass` | Change yours |
| `An error has occurred` | An error in your code, a table that the database does not have (step 4), or a template that is not in `[tool.setuptools.package-data]` | Your service's log has it |
| In a template of yours, a part has no style, or a script does nothing | It is written in the HTML: the browser blocks it | Put it in a file. The browser's console (F12) names what it blocked |
| There are no icons | CUCM is not set up, or did not answer | `voice-apps-update --images`, as root |
| It works on your computer, not on the server | The server has an older Python | Debian 13 has Python 3.13: use nothing newer |

Every message of Voice Apps is in [contract.md](contract.md), beside its rule. The administrator's side is in
[Troubleshoot Voice Apps](../troubleshoot.md).

## Later

**A new version.** Raise the version in `pyproject.toml`, commit, make the tag, push both. **Check for Upgrades**, on
the page of the installed applications, then offers it: it compares the numbers, so a change published under the same
number is offered to nobody. Voice Apps copies the version that runs, installs the new one, and watches it for 30
seconds. If it does not run, the old one comes back.

**A change of the tables.** Add an entry at the end of `MIGRATIONS`. The next start runs it, and raises a number in the
database, `PRAGMA user_version`. Voice Apps reads this number. When a new version fails, the old database comes back
only if the number was raised. So never change an entry that was published, and never change a table elsewhere.

**A change of `config.toml`.** Avoid it. The installer does not write this file again, and Voice Apps does not put it
back. A new setting belongs in the database, with a page.

**A new version of the library.** An upgrade of Voice Apps does not change the library inside your application. Install
your application again to give it the new one.

**Something that Voice Apps does not give**, such as a Debian package or another image of CUCM. Then Voice Apps changes,
and its level is raised. Write the new level in your `VOICE_APPS_LEVEL=`. The example needs level 12. See
[Changing Voice Apps for an application](contract.md#changing-voice-apps-for-an-application) and
[Levels](contract.md#levels).

## Where to look

| You want to know | Read |
|---|---|
| A rule, a name, a limit, a message | [contract.md](contract.md) |
| What Voice Apps does not check, and what follows | [What Voice Apps does not do for you](contract.md#what-voice-apps-does-not-do-for-you) |
| What the library offers | [The library](contract.md#the-library) |
| What is saved before an upgrade | [Backups and the way back](contract.md#backups-and-the-way-back) |
| How a page is made, its words, the names of its parts | [pages.md](pages.md) |

The five applications have the same files as the example, and more. Read the one that already does what you need:

| You need | Take it from |
|---|---|
| A list with a search, a page for each object | [STM](https://github.com/darkponay/voice-stm): `web/trunks.py`, with [this table](#a-list-and-a-page-for-each-object) |
| A page of settings, many fields | STM: `web/settings.py` |
| Work that goes on when Voice Apps is stopped | [UMB](https://github.com/darkponay/voice-umb): `server.py` and `store.py` |
| To ask CUCM something else than [its phones](contract.md#cucms-phones): AXL (its settings) | [PRC](https://github.com/darkponay/voice-prc): the folder `cucm/` |
| A page that follows a work and loads itself again | Voice Apps itself: `software_status` in [software.py](../../src/voiceapps/web/software.py) |
| A long run, with its progress on a page | [CLM](https://github.com/darkponay/voice-clm): `engine.py`, `web/runs.py` |
| Pages that a phone opens, on port 80 | [PDM](https://github.com/darkponay/voice-pdm): the folder `phone/`, `deploy/apache/` |
| A second program beside yours | STM: its Asterisk. Voice Apps knows it by name: read the contract first |
