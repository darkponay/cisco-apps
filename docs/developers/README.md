# Create an application

This guide is for a developer who knows a little Python, and nothing of Cisco Apps. At its end, your own application is
in the **Navigation** menu of a server, beside the others.

You do not start from nothing. [example](example/) is a small application that is complete: Cisco Hello. It has one page
with a form, a database, a login, an installer and its tests. You copy it, give it your name, and change it step by
step.

Two other documents go further. [contract.md](contract.md) has every rule, name and message. [pages.md](pages.md) says
how a page must look: as CUCM's own pages. The pages of the example are the model of it.

In this guide, your application is `cisco-xyz`, its full name is Cisco XYZ, and the server is `svc.example.net`.

**What was tried.** Only the tests of Cisco Apps run the example. They install it, upgrade it and undo an upgrade, on a
made-up server: the installer is the real one, but the commands that change a server (`systemctl`, `apache2ctl`,
`pip`...) are imitations. They open its pages behind the real login service. They also run the commands of step 1 that
copy and rename. Two things were never tried: the example on a real server, and its installation by the real `pip`.

## What an application is

An application is a web service written in Python, and a few small files that tell the server where to put it.

```text
                     https://svc.example.net/xyz/...
   +-----------+                              +----------------------------+
   |  browser  | ---------------------------> |  Apache                    |
   +-----------+                              |  the site of Cisco Apps    |
         |                                    |  + YOUR two small files    |
         | no login yet:                      +----------------------------+
         | the login page, at /                             |
         |                                                  |  /run/cisco-xyz/http.sock
         v                                                  v
   +-----------------------+   whose cookie is this?  +----------------------------+
   |  Cisco Apps           | <----------------------- |  YOUR service              |
   |  login, menu,         |                          |  pages, /health            |
   |  settings of CUCM     | -----------------------> |                            |
   +-----------------------+   Bob Jones, an          +----------------------------+
         |                     administrator                |
         v                                                  v
   +-----------+                                  /var/lib/cisco-xyz/cisco-xyz.db
   |   CUCM    |                                  YOUR database (SQLite)
   +-----------+
```

What happens when somebody opens one of your pages:

1. The browser asks Apache for `https://svc.example.net/xyz/about`. Apache is the web server that all the applications
   share.
2. Your Apache file says: what begins with `/xyz/` goes to the service `cisco-xyz`. Apache sends the request through a
   *Unix socket*: a file by which two programs of the same server talk to each other.
3. Your page asks Cisco Apps whose cookie came with the request. This is one line of code, with Cisco Apps' library,
   `ciscoapps_client`.
4. Nobody is logged in? The browser goes to the login page, then comes back. Else your page is shown, with the same
   header and the same **Navigation** menu as in every application.

Who does what:

| Cisco Apps gives | Your application brings |
|---|---|
| The server: Debian's packages, Apache and its two sites | Its two Apache files |
| The login page, the administrators, the sessions | One call at the start of each page |
| The header, **Navigation**, **Logout**, the inactivity box | Its menus, its pages, its style sheet |
| The settings of CUCM and the time zone, entered once | Its own settings, on its own pages |
| CUCM's images (logo, icons) | Their names in its pages |
| The installation from a link, the copy before an upgrade, the way back | `deploy/install.sh`, which puts the files in place |

**Cisco Apps does not change** when you add an application. It finds yours by its files, and all their names come from
one name, `cisco-xyz`.

## What you need

- **A computer** with Python 3.11 or later, git, and the Internet: `pip` takes the libraries from PyPI, the public index
  of Python's packages. On Windows, type the commands of this guide in Git Bash, with `python` in the place of
  `python3`. The pages and the tests run on Windows too. The service itself does not: it needs Unix sockets.
- **A copy of Cisco Apps**. It holds the example and the library:

  ```bash
  git clone https://github.com/darkponay/cisco-apps
  ```

- **A test server** with Cisco Apps: [Set up Cisco Apps](../setup.md). Take a server that nobody needs: a mistake can
  stop Apache, and every application with it. You need to be root there, and an account that can log in to the pages.
- **A GitHub account**, to publish.

You need some HTML, to write a form. You do not need to know Apache, nor systemd, which starts the services of the
server: their files are written already.

## The files

This is the whole example, with a word for each file:

- *required*: without it, or with another name, the installation fails or the application does not open;
- *usual*: every present application has it, or one like it. If you rename it, change what uses it;
- *optional*: you may remove it.

```text
cisco-hello/
  .gitattributes                      required  Linux line ends in every file: bash refuses the others
  .gitignore                          usual     what git leaves out
  README.md                           usual     what the application is, for whoever finds the repository
  config.example.toml                 usual     the settings file of the service, as the installer writes it
  pyproject.toml                      required  the name, the version, the Python libraries
  deploy/
    install.sh                        required  installs and upgrades: Cisco Apps runs it as root
    apache/
      cisco-hello-ssl.conf            required  the pages' address, https://.../hello/
      cisco-hello.conf                required  the way from http:// to https://
    cisco-apps/
      cisco-hello.toml                required  the product file: the name in the menu, the first page
    systemd/
      cisco-hello.service             required  how the service is started
  src/
    ciscohello/
      __init__.py                     usual     makes the folder a Python package
      cli.py                          usual     the command cisco-hello: serve, check, settings
      config.py                       usual     reads the settings file
      server.py                       usual     the service: the pages, /health, the settings of CUCM
      store.py                        usual     the database
      web/
        __init__.py                   usual     the same, for the pages
        views.py                      usual     the pages: who may see them, what a form does
        static/
          cisco-hello.css             usual     the look of CUCM's pages: their colors, sizes and icons
        templates/
          about.html                  usual     the page after the login
          base.html                   usual     what every page has: header, menus, title, toolbar, Status box
          greeting.html               optional  the page with a form: put yours in its place
  tests/
    show_pages.py                     optional  shows the pages on your computer, without a server
    test_files.py                     usual     tests the settings, the database, the commands
    test_pages.py                     usual     tests the pages
```

Each file explains itself: its comments say why each part is there. The example has no online help. The
[models](#where-to-look) have one.

Four of these files tell others about your application. There is nothing else to declare.

| File | Read by | What, and when |
|---|---|---|
| [pyproject.toml](example/pyproject.toml) | Cisco Apps | `name` and `version`, **before** the installation: the page shows them after **Next** |
| | pip | Everything else, during the installation |
| [deploy/install.sh](example/deploy/install.sh) | Cisco Apps | The line `CISCO_APPS_LEVEL=7`, **before** the installation |
| | bash, as root | All of it, during the installation |
| [deploy/cisco-apps/cisco-hello.toml](example/deploy/cisco-apps/cisco-hello.toml) | Cisco Apps | `name`, **before** the installation |
| | Cisco Apps | All of its copy in `/etc/cisco-apps.d/`, all the time: the menu, the login page, the right to use the login |
| [config.example.toml](example/config.example.toml) | your installer | Once, at the first installation: it makes `/etc/cisco-xyz/config.toml` |
| | your service | That file, at each start |
| | Cisco Apps | In that file, where your service listens and where its database is, at each installation |

The files of `deploy/apache/` and `deploy/systemd/` are read by Apache and by systemd, once your installer has copied
them to their places.

## Step by step

### 1. Copy the example and give it your name

Choose three things:

- **the short name**: `cisco-`, then 2 to 20 small letters or digits. The repository, the service, the system user and
  the folders all have this name;
- **the full name**, for people: Cisco XYZ;
- **the address**: `/xyz/`. See [the ones that are taken](contract.md#the-address): nothing checks this for you.

Then type this in the folder that holds `cisco-apps`. Put your names in it: the short one in the place of `xyz`, the
same with a capital letter in the place of `Xyz`, the full one in the place of `Cisco XYZ`. The full name may have
several words.

```bash
cp -r cisco-apps/docs/developers/example cisco-xyz
cd cisco-xyz
# the names in the files
find . -type f -exec perl -pi -e 's/cisco-hello/cisco-xyz/g; s/ciscohello/ciscoxyz/g; s/Cisco-Hello/Cisco-Xyz/g;
    s/Cisco Hello/Cisco XYZ/g; s#/hello\b#/xyz#g' {} +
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
pip install ../cisco-apps/client  # Cisco Apps' library: it is on no package index
pip install -e ".[test]"
python -m pytest
python tests/show_pages.py        # then open http://127.0.0.1:8089/ui/about
```

All the tests must pass. A warning about `httpx` is normal.

Somebody is logged in already on these pages, and CUCM's images are missing. Both are normal. **Navigation** does not
name your application there: it shows a fixed list. A change of a template is seen when you load the page again. After a
change of the Python code or of the style sheet, stop the pages with Ctrl+C, and start them again.

Then make it a git repository, and keep this first state:

```bash
git init -b main
git add .
git commit -m "Cisco XYZ, from the example of Cisco Apps"
```

### 2. Say what it is

`git grep "example application"` finds the sentences that describe the example. Write yours: one short sentence, the
same everywhere.

Then read the product file, `deploy/cisco-apps/cisco-xyz.toml`, line by line:

- `name` and `notice` are what the login page shows. `name` is also in the menu;
- `url` is the page that opens after the login. Keep `/xyz/about`;
- `order` is the place in the menu. The present applications have 10 to 50;
- `shared_login = true` must stay: without it, nobody can log in;
- `cucm_password` is only for an application that works with CUCM itself: see step 4.

To change the full name later, change it everywhere: `git grep "Cisco XYZ"` shows each place.

All the keys: [The product file](contract.md#the-product-file).

### 3. Write the pages

A page is made of four things. Take the page **Greeting** as the model:

| What | Where | In the example |
|---|---|---|
| Its address | `routes()` in `web/views.py` | `Route("/ui/greeting", self.greeting)` |
| Its code | a method of `Views`, in the same file | `greeting` |
| Its HTML | a file of `web/templates/` | `greeting.html` |
| Its line in the menus | `web/templates/base.html` | **System > Greeting** |

The code uses Starlette, a small library for web pages. The templates use Jinja2: `{{ text }}` writes a value,
`{% if error %}` and `{% for ... %}` are conditions and loops. To begin, what you see in the example is enough.

The addresses begin with `/ui/` in `routes()`. The browser sees `/xyz/` in its place: Apache translates. **Write neither
of them in a link**, but `{{ base }}/greeting` in a template, and `self._redirect("/greeting")` in the code. A link with
`/ui/` works on your computer, and not on the server.

You do not need the greeting any more once you have a page of your own: `git grep -il greeting` names the files that
speak of it.

Every page begins with the same three lines. They ask Cisco Apps who is there:

```python
session, refused = await self._guard(request, post=False)
if refused is not None:
    return refused
```

**Never leave them out**: without them, everybody can open the page. `session.userid` is then the user ID in CUCM, and
`session.display_name` the name to show.

What reads or writes the database goes in `await asyncio.to_thread(...)`, as in the example. Else all the other pages
wait for it.

A page that changes something is a form. `save_greeting` shows the five things to do, in this order:

1. ask `_guard` with `post=True`: a form sent from another site is refused;
2. check the token `csrf` with `session.check_csrf(...)`. It is a secret word that Cisco Apps gives to each session: it
   proves that the form comes from your page. `_guard` does not check it for you;
3. check the token `form` with `session.use_form(...)`: a second click does nothing;
4. check each value. When one is wrong, show the form again, with what was typed and the reason;
5. save, then send the browser to the page to show. A reload then sends nothing twice. What you put in `session.flash`
   is in the Status box of that page.

Your template needs both tokens in hidden fields. Copy them from `greeting.html`.

`request.form(...)` limits what a form may hold. **`max_fields=4` counts every field**, the two tokens and the button
too. Raise it with each field you add: else the answer is `Too many fields. Maximum number of fields is 4.`

**Keep the structure of the templates, with their ids and their class names.** They are CUCM's, and the style sheet goes
by them. In a page of your own:

- `title` is its title, in the title bar and in the browser's tab;
- `{% set buttons = [("Save", "save")] %}` names its buttons, once. They are drawn in the toolbar and again at the end
  of the form. `"save"` is what the form sends as `action`. It also gives the icon: the class `ci-save` of the style
  sheet. For another button, add such a class, with one of [CUCM's icons](pages.md#icons);
- the fields are in groups: a `fieldset`, its `legend`, a table `content-form` with a row for each field;
- a required field has the star, `ci-required`, and the page ends with the note “- indicates required item.”

Three things are forbidden in the HTML: a script, a style, and anything from another site. The browser blocks them,
without a message on the page. Put the style in the style sheet, and a script in a file that `set_up_common(...,
scripts=...)` names: see [The library](contract.md#the-library).

How a page must look, and its words: [pages.md](pages.md), with a [checklist](pages.md#checklist). Other kinds of pages,
as a long run with its progress, are in the present applications: see [Where to look](#where-to-look).

#### A list, and a page for each object

Most applications keep objects: trunks, phones, rooms. CUCM has a list of them, a page for each one, and a question
before Delete. The example has none of the three. Cisco STM has them for its trunks: clone
`https://github.com/darkponay/cisco-stm` beside your folder, and take this from its `src/ciscostm/`:

| Take | What it is |
|---|---|
| `web/findlist.py` | The search, the sort and the pages of any list. It needs `clean_text`, of `clean.py`: copy this function too, and correct the line that imports it |
| `web/templates/_findlist.html` | The title row, the search, the headings and the pages, as a template draws them |
| `web/templates/trunks.html`, and `trunks_list` in `web/trunks.py` | The list itself: the model of yours |
| `web/templates/confirm.html` | The question before Delete |
| The block `related` of `web/templates/entry.html`, and `go` in `web/views.py` | Related Links, on the page of an object: “Back To Find/List”, and what its **Go** does |
| In `web/static/cisco-stm.css`: the part “Find and List”, `.sort-asc`, `.sort-desc`, `.cuesbutton` | Their look. Put the colors at the top of your style sheet, with the others |

These files are older than the example. Change their class names: see [Names](pages.md#names). Where they fill a block
`toolbar`, name your `buttons` instead. Where they give `flash` to the Status box, give `messages`.

For the page of one object, begin with `greeting.html`. If your objects are rooms:

1. **The addresses** are `/ui/rooms` for the list, `/ui/rooms/new`, `/ui/rooms/{id:int}`, then `/ui/rooms/{id:int}/save`
   and `/ui/rooms/{id:int}/delete`. The code finds the number in `request.path_params["id"]`. The last address has two
   routes: the one of the question, then, with `methods=["POST"]`, the one that deletes.
2. **The buttons** are `[("Save", "save"), ("Delete", "delete"), ("Add New", "new")]`, and Save alone for a new room.
   They all send the same form: `form.get("action")` says which one was clicked. For Delete, send the browser to the
   question. Write `formnovalidate` in each button but Save, in `base.html` and in your page: else the browser refuses
   Delete while a required field is empty.
3. **“Add New” on the list** needs a form too, with nothing in it:
   `<form method="get" action="{{ base }}/rooms/new" id="pageform"></form>`.
4. **Two administrators at the same time**: a third hidden field, `digest`, is a sum of the room as the page shows it
   (`revision` in Cisco STM's `web/entry.py`). If the sum is another one when the form comes back, somebody changed the
   room: show it as it is now, and save nothing.
5. **After a search**, say how many were found, as CUCM: “3 records found”. Cisco STM's list does not say it. What else
   it does not have: [What our pages do not do yet](pages.md#what-our-pages-do-not-do-yet).

### 4. Keep the settings and the data

Where does a value go?

| The value | Its place |
|---|---|
| CUCM's address, account and certificate, the time zone | Nowhere: Cisco Apps gives them. A page finds them in `self.state.settings`. Never ask for them again |
| Every setting of your application, passwords included | The database, with a page to change it |
| What the service needs before it can open its database | `config.toml`. Keep it as short as it is |

**The tables** are in `MIGRATIONS`, in `store.py`: one entry for each version of the tables, a list of SQL commands.
Before your first publication, change the first entry as you like. A database that exists already does not see the
change, and the pages say `Internal Server Error`. On your test server, make a new one, as root:

```bash
systemctl stop cisco-xyz
rm /var/lib/cisco-xyz/cisco-xyz.db
systemctl start cisco-xyz
```

After the publication, never change an entry: add one at the end. [Later](#later) says why.

**An application that works with CUCM itself**, for example by AXL, CUCM's interface for programs:

1. write `cucm_password = true` in the product file;
2. the settings then hold `api_user` and `password` too, and `tls_context()` for the connection;
3. begin nothing while `settings.ready` is False: CUCM is not set up yet;
4. when CUCM refuses the password, stop. All the applications share this account, and CUCM locks it after a few wrong
   tries: see [The rights](contract.md#the-rights).

**An application that works without its pages**, for example all night, must go on while Cisco Apps restarts. It keeps
the last settings in its own database: see [CUCM's settings](contract.md#cucms-settings).

### 5. Look at the installer

`deploy/install.sh` works for most applications as it is. Only its first lines are yours: `APP`, `NAME`, `PLACE`, and
`CISCO_APPS_LEVEL`, the *level* of Cisco Apps that you need: a number that says what it gives. The commands of step 1
changed the first three. Leave the level.

The order of its functions, in `main`, has a reason: the checks change nothing, and the code is the first thing that is
replaced. If your application needs one more step, write it as a function, in this way:

- a check goes in `checks`, with `die "one sentence"`: the page shows this sentence;
- a change goes after `copy_code`, and before `service` when the service needs it;
- a command that changes the server begins with `run`: `--dry-run` then only prints it;
- it asks no question, and it works a second time on the same server;
- it installs no Debian package: see [Changing Cisco Apps](contract.md#changing-cisco-apps-for-an-application).

A new Python library needs no step: name it in `dependencies` of `pyproject.toml`. A new kind of file beside the Python
code (`.js`, `.gif`, `.html` in another folder) must be named in `[tool.setuptools.package-data]`, in the same file.

All the rules: [deploy/install.sh](contract.md#deployinstallsh).

### 6. Write the tests

`python -m pytest` runs them in a few seconds, without a server: `FakeCiscoApps`, in the library, answers in the place
of Cisco Apps. For each page you add, test at least that:

- without a login, it leads to the login page;
- its form saves, and refuses a wrong value with a reason;
- its form is refused with a wrong token.

`tests/test_pages.py` has these tests for the greeting. Copy them.

`bash -n deploy/install.sh` finds the typing mistakes of the installer. What it does, you see at the next step. Cisco
Apps' own tests run the example's installer on a made-up server:
[tests/test_developer_example.py](../../tests/test_developer_example.py).

### 7. Try it on a test server

1. Commit your changes, then copy the folder to the server. This command takes what is committed, with the right line
   ends, and replaces the copy of before (`admin` is your account there):

   ```bash
   git archive --prefix=cisco-xyz/ HEAD | ssh admin@svc.example.net "rm -rf cisco-xyz && tar -xf -"
   ```

2. On the server, as root, see what the installer would do. Then let Cisco Apps install the folder. It asks "Install
   it?" first:

   ```bash
   bash /home/admin/cisco-xyz/deploy/install.sh --dry-run
   cisco-apps-install --folder /home/admin/cisco-xyz
   ```

3. At the end, read `Complete: Cisco XYZ 0.1.0 is installed and running.` If there is a line after it, it says what is
   still wrong. If you read `Failed: ` instead, see [When it does not work](#when-it-does-not-work).
4. Open `https://svc.example.net/`, choose Cisco XYZ, and log in. Try each page and each form.
5. Ask the service itself, on the server:

   ```bash
   sudo -u cisco-xyz cisco-xyz check
   curl --unix-socket /run/cisco-xyz/http.sock http://localhost/health
   journalctl -u cisco-xyz -n 50
   ```

6. Try what goes wrong only later:
   - install the same folder again: nothing may be lost;
   - restart the server: the application must come back;
   - stop Cisco Apps (`systemctl stop cisco-apps`): your service must go on, and `/health` must answer. Then start it
     again.

After a change, commit, copy and install again. The version may stay the same.

To take the application off the server: [Uninstall](../setup.md#an-application).

### 8. Publish it

1. Make a **public** repository on GitHub, with the name `cisco-xyz`.
2. Write `README.md`: what it does, for whom, how to set it up. The present applications also have a folder `docs/`,
   with the same documents in each.
3. Check that the version in `pyproject.toml` is the one you publish. Commit.
4. Make the tag: `v`, then exactly this version. **The tag is the publication**: once a repository has one, only tags
   are installed, never a branch.

   ```bash
   git remote add origin https://github.com/your-name/cisco-xyz
   git tag v0.1.0
   git push origin main v0.1.0
   ```

5. On each server that will install it, root allows your GitHub account once. In `/etc/cisco-apps/install.toml`:

   ```toml
   owners = ["darkponay", "your-name"]
   ```

   What this account publishes runs as root on that server.
6. In Cisco Apps Administration, open **Software Upgrades > Install/Upgrade**. Paste
   `https://github.com/your-name/cisco-xyz`, click **Next**, then **Install**.

## Checklist before publishing

- [ ] `git grep -i hello` finds nothing, and no sentence of the example is left.
- [ ] The address is the same in four places: the product file, the two Apache files, `config.example.toml`. `PLACE` in
      `deploy/install.sh` has it too.
- [ ] The address is not the one of another application.
- [ ] `RequestHeader unset X-Cisco-Xyz-Https early` is the first rule of **both** Apache files. By this header, your
      service knows that a request came by HTTPS: only Apache may write it.
- [ ] The name after `|` in `ProxyPass` is your application's, not `localhost`.
- [ ] Every page calls `_guard`. Every form checks `csrf`.
- [ ] Every page passes the [checklist of the pages](pages.md#checklist).
- [ ] `/health` answers without CUCM and without Cisco Apps.
- [ ] The installer asks nothing, and works twice on the same server.
- [ ] The application comes back when the server restarts.
- [ ] A change of the tables is a new entry of `MIGRATIONS`.
- [ ] Each new kind of file is in `[tool.setuptools.package-data]`.
- [ ] No password, no real name of a server or of a person, no `config.toml` and no database is in the repository.
- [ ] No image of Cisco is in the repository: Cisco Apps gives them.
- [ ] The tests pass. The installation was tried with `cisco-apps-install --folder`.
- [ ] The version of `pyproject.toml` and the tag agree.

## When it does not work

First read the log of the installation: it is under the result on the page, and in
`/var/lib/cisco-apps-install/log` on the server. Then read your service's own log: `journalctl -u cisco-xyz -n 50`.

| What you see | Why | What to do |
|---|---|---|
| `This server does not install software from your-name.` | The server does not know your account | Add it to `owners`: step 8 |
| `The release v1.2.3 holds version 1.2.2: its files were not changed for it.` | The tag and `pyproject.toml` do not agree | Change the version, commit, make a new tag |
| `Failed: a command failed in the step "The Python environment: ...` | pip stopped. Most often it does not reach PyPI, or a library has no such version | Read the lines above it in the log |
| `Failed: Cisco XYZ did not start` | The service stops at once. The log has its last lines | Often a file that is not in `[tool.setuptools.package-data]`, a library that is not in `dependencies`, or a line of `config.toml` |
| `Failed: Cisco XYZ 1.2.3 does not stay in service.` | It started, then stopped, or `/health` does not answer on its socket | Read its log. Ask `/health` yourself: step 7 |
| `Complete`, but it is not in **Navigation** | Its product file has a mistake | Run `cisco-apps-update` as root: a line `warning:` says which |
| The login page comes back again and again | Apache keeps the login's cookie for itself | Put the line `SetEnvIf Request_URI "^" cisco_apps_login` back |
| `HTTPS only.` | The header `X-Cisco-Xyz-Https`, by which Apache says that the request came by HTTPS, has not the same name everywhere | Compare the two Apache files with `HTTPS_HEADER` in `web/views.py` |
| `Form refused (wrong origin).` | `admin_base_url` is not the address in the browser | Correct `/etc/cisco-xyz/config.toml`, restart the service |
| `Form refused (expired page): reload the page and try again.` | The session changed. If it always says so, the form has no field `csrf` | Copy the hidden fields of `greeting.html` |
| `This form was already sent: nothing was done again.`, at the first click | The form has no field `form` | The same |
| `Too many fields. Maximum number of fields is 4.` | The form has more fields than the code accepts | Raise `max_fields` in `request.form(...)`: step 3 |
| `The common login of this server does not answer` | Cisco Apps is stopped, or has just been told of your application | Wait 10 seconds. Then `systemctl status cisco-apps`. If the other applications work, check `shared_login` and the system user of your service |
| `Service Unavailable`, from Apache | Your service does not run, or Apache may not open its socket | `systemctl status cisco-xyz`. Then `id www-data` must name the group `cisco-xyz` |
| Another application answers at your address | Two applications have the same address, or the same name after `\|` in `ProxyPass` | Change yours |
| `Internal Server Error` | An error in your code, a table that the database does not have (step 4), or a template that is not in `[tool.setuptools.package-data]` | Your service's log has it |
| A part of the page has no style, or a script does nothing | It is written in the HTML: the browser blocks it | Put it in a file. The browser's console (F12) names what it blocked |
| There are no icons | CUCM is not set up, or did not answer | `cisco-apps-update --images`, as root |
| It works on your computer, not on the server | The server has an older Python | Debian 13 has Python 3.13: use nothing newer |

Every message of Cisco Apps is in [contract.md](contract.md), beside its rule. The administrator's side is in
[Troubleshoot Cisco Apps](../troubleshoot.md).

## Later

**A new version.** Raise the version in `pyproject.toml`, commit, make the tag, push both. On the server, the same link
gives it. Cisco Apps copies the version that runs, installs the new one, and watches it for 30 seconds. If it does not
run, the old one comes back.

**A change of the tables.** Add an entry at the end of `MIGRATIONS`. The next start runs it, and raises a number in the
database, `PRAGMA user_version`. Cisco Apps reads this number. When a new version fails, the old database comes back
only if the number was raised. So never change an entry that was published, and never change a table elsewhere.

**A change of `config.toml`.** Avoid it. The installer does not write this file again, and Cisco Apps does not put it
back. A new setting belongs in the database, with a page.

**A new version of the library.** An upgrade of Cisco Apps does not change the library inside your application. Install
your application again to give it the new one.

**Something that Cisco Apps does not give**, such as a Debian package or another image of CUCM. Then Cisco Apps changes,
and its level is raised. Write the new level in your `CISCO_APPS_LEVEL=`. The example needs level 7. See
[Changing Cisco Apps for an application](contract.md#changing-cisco-apps-for-an-application) and
[Levels](contract.md#levels).

## Where to look

| You want to know | Read |
|---|---|
| A rule, a name, a limit, a message | [contract.md](contract.md) |
| What Cisco Apps does not check, and what follows | [What Cisco Apps does not do for you](contract.md#what-cisco-apps-does-not-do-for-you) |
| What the library offers | [The library](contract.md#the-library) |
| What is saved before an upgrade | [Backups and the way back](contract.md#backups-and-the-way-back) |
| How a page looks, its words, the names of its parts | [pages.md](pages.md) |

The five applications have the same files as the example, and more. Take the code of the one that already does what you
need, and the names and the style sheet of the example:

| You need | Take it from |
|---|---|
| A list with a search, a page for each object | Cisco STM: [what to take, and what to change](#a-list-and-a-page-for-each-object) |
| A page of settings, many fields | [Cisco STM](https://github.com/darkponay/cisco-stm): `web/settings.py`, `web/fields.py` |
| An online help | [Cisco UMB](https://github.com/darkponay/cisco-umb), the smallest one: `web/onlinehelp.py`, `web/templates/help/` |
| Work that goes on when Cisco Apps is stopped | Cisco UMB: `server.py` and `store.py` |
| To ask CUCM something: AXL (its settings), RIS (the phones registered now) | [Cisco PRC](https://github.com/darkponay/cisco-prc): the folder `cucm/` |
| A long run, with its progress on a page | [Cisco CLM](https://github.com/darkponay/cisco-clm): `engine.py`, `web/runs.py` |
| Pages that a phone opens, on port 80 | [Cisco PDM](https://github.com/darkponay/cisco-pdm): the folder `phone/`, `deploy/apache/` |
| A second program beside yours | Cisco STM: its Asterisk. Cisco Apps knows it by name: read the contract first |
