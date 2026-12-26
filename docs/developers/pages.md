# Make pages as CUCM does

The web pages of every Cisco application are built as CUCM's own pages: the same parts, in the same order, with the
same names, sizes, colors and words. An administrator who knows CUCM then knows our pages too.

This document is the rule book for these pages, in the present applications and in the next ones. What it says of CUCM
was read on CUCM 15 (Cisco Unified CM Administration, unless another product is named). To create an application,
begin with [the guide](README.md). Its installation, its login and Cisco Apps' library are in [the
contract](contract.md).

Three rules of ownership come first:

1. **Cisco's files are never put in a repository**: no image, no style sheet, no script, not even a changed one. This
   document gives facts. Our style sheets and our few scripts are written by us.
2. **The images come from the customer's own CUCM.** Cisco Apps fetches them from the publisher and Apache serves
   them: [CUCM's images](contract.md#cucms-images). Any of them may be missing: the page must stay readable without
   it.
3. **CUCM's scripts are not used.** The script of its menus belongs to a third party, which does not allow its use
   without a license: it must not be copied. And CUCM's scripts cannot run in our pages: they need code written inside
   the HTML, and our Content-Security-Policy (the header that tells the browser what a page may load and run) forbids
   it.

A page uses CUCM's order of elements, its class names and its ids. Each color is defined once, in the style sheet.

**The model is [the example](example/)**, Cisco Hello: copy it to begin a new application. Its frame, its form, its
About page and its style sheet follow this document. They were measured in a browser, beside the same pages with CUCM's
own style sheets: each part is at the same place, with the same size.

The example has no list, no question before Delete and no online help. [Cisco
STM](https://github.com/darkponay/cisco-stm) has them, but its names are older, as in all the present applications. The
guide says [what to take from it, and what to change](README.md#a-list-and-a-page-for-each-object). What else is not as
here in the present applications: [What our pages do not do yet](#what-our-pages-do-not-do-yet).

## The rules in one page

1. Every page has the same frame: header, menu bar, title bar, toolbar, content. Only the content scrolls.
2. A page gives only its own parts: title, Related Links, toolbar, Status box, content. A part with nothing in it is
   not drawn.
3. An object has two pages: `Find and List <Objects>` and `<Object> Configuration`.
4. The Status box is the first thing in the content. It says “Status: Ready”, or the result of the last action.
5. Buttons have CUCM's words, CUCM's icons and CUCM's order. The toolbar's buttons are repeated at the bottom of the
   page, without icons.
6. A button that cannot be used is absent, not gray. A new record shows Save alone.
7. Fields are in groups, one group per subject. The first group is `<Object> Information`.
8. A required field has the star after its label, and the page has the note “- indicates required item.”
9. CUCM's sentence comes first, word for word. What our application adds is on a line of its own.
10. What changes something is a form sent with POST, once only. The answer sends the browser to the page to show.
11. The administrator is asked before what cannot be undone, and before what cuts a service.
12. Every page works without a script. A script may only add comfort.
13. No script, no style and no color is written in the HTML: all of them are in files.
14. Class names and ids are CUCM's, with CUCM's spelling: see [Names](#names).
15. An image may be missing: the word stays beside its icon, and the color stays under a picture.
16. The last menu is Help: Contents, This Page, About.

## How CUCM builds a page

### One layout for all the pages

CUCM has one layout. A page does not draw the header, the menus or the toolbar: it gives its parts, and the layout
puts them in their places. Each object has one folder, with one small file per part. The phone services, for example:

| File | What it holds |
|---|---|
| `phoneServices` | the list of the parts, nothing else |
| `phoneServices-title` | the title, used twice: for the browser's tab and for the title bar |
| `phoneServices-toolbar` | the name of a list of buttons |
| `phoneServices-jumpmenu` | the Related Links |
| `phoneServices-content` | the form: Status box, groups of fields, buttons at the bottom |
| `phoneServicesFindList`, and its `-title`, `-toolbar`, `-content` | the list; it has no Related Links |

What serves more than once is written once:

- the header and the menu bar are common files, the same for all the pages;
- the buttons are one list, drawn twice: with icons in the toolbar, without icons at the bottom;
- a field is described once: its label, its length, required or not, how it is checked.

The addresses follow one scheme too, a word for the object and then the action. Ours have the same set:

| Action | CUCM | Ours, for example | Then |
|---|---|---|---|
| list | `<object>FindList` | `/trunks` | |
| new record | `<object>Edit` | `/trunks/new` | |
| record | `<object>Edit?key=<id>` | `/trunks/<id>` | |
| save (POST) | `<object>Save` | `/trunks/<id>/save` | to the record, which shows the result |
| delete (POST) | `<object>Delete` | `/trunks/<id>/delete` | to the list, which shows the result |

### The same parts in our pages

The files are in `web/`, in the Python package of the application. “The library” is `ciscoapps_client`, the part of
Cisco Apps that every application installs.

| CUCM's part | In the example | In Cisco STM, when it is another |
|---|---|---|
| the layout | `templates/base.html`; every page extends it | |
| title | the variable `title`, used in the tab and in the title bar | |
| Related Links | the block `related`, empty | filled on the page of a record |
| buttons | the list `buttons`, named once by the page: `base.html` draws the toolbar from it, the page its bottom | the block `toolbar`, and the bottom written again |
| Status box | the block `status` of `base.html`, from the variable `messages` | `web/status.py`, `templates/_status.html` |
| content | the block `content` | |
| header | the library's `ciscoapps/header.html` | |
| menu bar | in `base.html` | |
| time-out box | the library's `ciscoapps/idle_head.html` (in the head) and `ciscoapps/idle.html` (at the end) | |
| description of a field | written in the page | a `Field` of `web/fields.py`, drawn by `templates/_fields.html` |
| list | none | `web/findlist.py`, `templates/_findlist.html` |

### One theme, two style sheets

- CUCM has one theme in use, `VtgBlaf`. A normal page loads two sheets of it, in this order: `vtgblaf_percent.css`
  (the whole page: bars, forms, lists), then `admin-menu.css` (the menu bar and the time-out box).
- Cisco Unified CM Administration, Cisco Unified OS Administration and Cisco Unified Reporting have the same layout
  and the same two sheets.
- Disaster Recovery System has its own layout. Cisco Unified Serviceability has older sheets and other words. They are
  not models, except for the few things this document takes from them by name.
- A good part of the names in these sheets is used by no page. Take only the names of [Names](#names).

CUCM's pages have no doctype: browsers then show them in an old mode, “quirks mode”. In this mode a text size does not
shrink when a table is inside another one. In our pages it would. So never write CUCM's `0.7em`: write the size in
pixels that this document gives. It is the size on the screen.

## The frame

### The skeleton

CUCM's elements, from the top of the page to the end. `#` is an id, `.` is a class.

```text
body #mainbody .layout                        does not scroll
  div #topnavbar                              stays at the top
    div .header                               logo, product, Navigation, user, About, Logout
    table .menubar  >  td .menubar-title
      ul #udm .udm  >  li  >  a .navButton    a menu; its entries: ul > li > a
    table .titlebar
      td .titlebar-title                      the page's title, a heading of level 2
      td .titlebar-jumpmenu
        div .content-jumpmenu                 "Related Links:", a list, Go
    div .toolbar
      td .toolbarCell  >  a .toolbarLink      a button: img .toolbarIcon, then its word
  a #navskip                                  where "Skip to Content" leads
  table .content
    div #contentautoscroll .content-auto-scroll       the only part that scrolls
      form
        fieldset, legend "Status"             the Status box
        fieldset, legend "... Information"    a group: table .content-form
        fieldset ...                          the other groups
        fieldset .content-buttonbar           the buttons again, then the notes
  div #timeoutWarningDialog .timeoutWarningDialog     hidden until the session is about to end
```

CUCM uses tables to place the bars. We put the same classes on other elements, and keep tables for rows of data and of
fields: see [What stays ours](#what-stays-ours). The example's page, with the same parts in the same order:

```text
body #mainbody .layout
  div #topnavbar
    header .cuesheader                        the library's
    nav .menubar  >  ul #udm .udm  >  li  >  a .navButton, then ul > li > a
    div .titlebar  >  h2 .titlebar-title, then form .content-jumpmenu if there are Related Links
    div .toolbar  >  button .toolbarLink  >  span .toolbarIcon, then the word
  main .content
    div #contentautoscroll .content-auto-scroll
      a #navskip                              inside: after "Skip to Content", the arrow keys scroll the content
      fieldset, legend "Status"
      form #pageform
        fieldset, legend "... Information"  >  table .content-form
        fieldset .content-buttonbar  >  button .cuesButton, then the notes, a table .content-form
  div #timeoutWarningDialog                   the library's
```

### Header

The library's template draws it. An application writes none: it gives its name, and its style sheet styles it.

- At the left: the logo, then the product's name (a heading of level 1), and under it “For Cisco Unified
  Communications Solutions”.
- At the right, first line: “Skip to Content”, “Navigation”, the list of the applications, Go.
- At the right, second line: the user in bold, About, Logout, with a bar between them.

### Menu bar

- A menu's title only opens the menu: it is not a link.
- The entries are nouns. Each one opens a list or a settings page. “Add New” is on the list, never in the menu.
- The first menu is System, the last one is Help. Help has Contents, This Page and About.
- There is no line between the entries of a menu.

### Title bar and Related Links

- The title is at the left, white on gray, without the product's name. The browser's tab has the same text.
- Related Links are at the right: “Related Links:”, a list, Go.
- On a configuration page, the first choice is “Back To Find/List”, already selected. A list has no Related Links.
- For a saved record, CUCM adds “Dependency Records” at the end: what uses this record.
- A settings page has Related Links when other pages belong to the same subject.
- In our pages, they are a form: **Go** sends the choice, and the server answers with a redirect. It accepts only the
  choices it knows, never an address (`go` in Cisco STM's `web/views.py`).

### Toolbar

A button is its icon (24 x 24) and its word. The order never changes: a page only leaves out what it does not have.

| Page | Buttons, in this order |
|---|---|
| list | Add New, Select All, Clear All, Delete Selected |
| list of devices | the same, then Reset Selected, Apply Config to Selected |
| saved record | Save, Delete, Copy, Reset, Apply Config, Add New |
| new record, or a copy not saved yet | Save |
| settings | Save |
| first page of an addition, when a choice decides the rest | Next |
| installation | Cancel, Next |

- Select All, Clear All and Delete Selected are there only when the list has rows.
- An action of our own goes after CUCM's: before Add New on a record, after Delete Selected on a list.
- A page without an action has no toolbar at all.

### Status box

- A `fieldset` with the legend “Status”, first in the content, on every kind of page. CUCM gives it no class.
- One line per message: the icon, then the text.
- Four kinds, in this order: error, warning, information, success.
- “Add successful”, “Update successful” and “Delete successful” are **information**, with the blue icon, not success.
  CUCM keeps the green tick for its single sign-on pages.
- The same message is written once.
- For a screen reader, CUCM says the kind too: “Error Message”, “Warning Message”, “Informational Message”. Our icon has
  these words: `role="img"` and `aria-label`.

### Bottom of the page

- The same buttons as in the toolbar, in the same order, Add New included, without icons. Only a line above separates
  them from the groups.
- Under them, inside the same `fieldset`: the notes. The first one is the About icon, the star, “- indicates required
  item.” It is there only if the page has a required field.
- A warning on the effect of the page comes under this note. CUCM's page of the time says there: “Modifying the time
  will require a restart of all other cluster nodes.”

### Time-out box

The library's template and script draw it and make it work. The application's style sheet must hide it, and show it
when it has the class `active`. Its sizes are in [Colors, sizes, icons](#colors-sizes-icons).

## Find and List page

Title: `Find and List <Objects>`, in the plural. The content, in order:

1. **Status box.** After a search: “{0} records found”, with 0 too.
2. **Title row** (`cuesTableTitleBg`). At the left the object's name, usually in the plural, and which rows are shown:
   “(1 - 50 of 120)”. At the right “Rows per Page”: 25, 50, 100, 150, 200, 250.
3. **Search area** (`cuesTableFilterArea`). `Find <object> where`, the field, the condition, the text, **Find**,
   **Clear Filter**. CUCM can add up to 10 search rows, with a + and a - at the end of the last one. The conditions,
   in this order: begins with, contains, ends with, is exactly, is empty, is not empty.
4. **Rows** (`cuesTableBg`). See the table below.
5. **Bottom row** (`cuesTableButtonArea`). At the left the toolbar's buttons; at the right the pages, only when there
   are several: first, previous, Go, the number of the page, “of N”, next, last. The four arrows are images of 16 x
   16.

| Part of the rows | How it is |
|---|---|
| first column | a check box per row, and one in the heading that ticks all the rows of the page; none on a row that must not be deleted |
| headings | small, centered, not bold; a click sorts by this column |
| sorted column | its heading is bold, with the arrow of its direction; `aria-sort` says it too |
| name | a link to the configuration page |
| another object in a row | a link to that object |
| last column | “Copy”, an icon, when the object can be copied |
| colors | the first row is the darker one (`cuesTableRowEven`), then they alternate |
| a ticked row | keeps its color |

- A list that is always short has the title row and the rows, but no search area and no “Find and List” in its title.
  CUCM's “NTP Server List” is so.
- Our sort, our search and our pages are made by the server. Every choice is a link or a form, never a script.
- Our lists keep the last search, sort and rows per page while the session lasts. “Back To Find/List” shows them
  again.

## Configuration page

Title: `<Object> Configuration`, in the singular, for a new record, a saved one and a copy. When a first choice
decides the rest, “Add New” opens a page with this choice and **Next** only. CUCM calls it “Add a New Phone” for a
phone.

The content, in order:

1. The Status box.
2. If it helps, a first group that says which record this is, and its state: values, not fields.
3. The groups of fields. The first one is `<Object> Information`, the next ones often “... Settings”.
4. A group that has a meaning only for a saved record is absent on a new one.
5. The bottom buttons and the notes.

A group is a `fieldset`, its name a `legend`, its fields a `table.content-form` with a row per field: the label at the
left, the field at the right. The legend is a heading of level 3 for screen readers (`role="heading"`,
`aria-level="3"`), 4 for a group inside a group. CUCM does so for most groups: do it for all.

| Field | How it is |
|---|---|
| label | each word begins with a capital; no colon; tied to its field with `for` |
| required field | the star right after the label; the field says it to screen readers (`aria-required`, or HTML's `required`) |
| one line of text | 50 characters wide unless there is a reason; its greatest length is set |
| choice in a list | a drop-down; “< None >” or “-- Not Selected --” when nothing is chosen |
| yes or no | a check box with its label after it, in one cell over both columns |
| function on or off | a drop-down “Enabled” / “Disabled” |
| password | two fields, the second one “Confirm Password”; we never send a saved one back to the page |
| value that cannot be changed | plain text, not a gray field |
| unit | a word or two right after the field: “kbps” |
| action on one field | a small button in the field's row (`content-form-button`) |

- There are no tabs. The groups are one under the other. What belongs elsewhere is another page, in Related Links.
- CUCM writes no explanation under a field: its online help has it, opened with **Help > This Page**. Write a note
  under a field only when nobody could type the value without it. The rest goes in the online help.
- A page that only shows information has the same groups and the same rows, with text in place of the fields. It has
  no toolbar, no button and no note. If there is nothing to show, a sentence says so in the group.

## Settings page

A settings page has one record and no list: the menu opens it directly. The model is Cisco Unified OS Administration.

- Title: the subject, for example “Ethernet Configuration” or “Version Settings”.
- One group **per subject, even for one field**: the Ethernet page has “DHCP Information”, “Host Information”, “Port
  Information” and “Gateway Information” for five fields.
- One button: Save. A page with a test has the test's own button too, as Ping, and shows the result in a group under
  the fields.
- When a setting cannot be changed now, a sentence says why in its place, and there is no Save.
- What a change restarts or cuts is said on the page, before Save.

When many settings have a default value, the model is CUCM's page of the service parameters:

- three columns: “Parameter Name”, “Parameter Value”, “Suggested Value”. The default is always seen, in its own
  column;
- the rows alternate two colors (`content-form-stripe-dark`, `content-form-stripe-light`);
- the name of a parameter is a link to its help;
- the buttons are Save, then **Set to Default**.

## Wizard and progress page

The model is Cisco Unified OS Administration's **Software Upgrades > Install/Upgrade**.

- The title is the same on every step: “Software Installation/Upgrade”. No list of steps is shown.
- The buttons are **Cancel**, then **Next**, in the toolbar and at the bottom, on every step before the installation.
- What was chosen before is shown again before the last click, with what will be cut or replaced.
- While it runs: a group “Installation Status” (File Name, Start Time, Status), then “Installation Log”, a text that
  stays on its last line.
- The status is “Running”, then “Complete”, or “Error encountered: Please check the installation log for more detail.”
- At the end Cancel goes away, and “Install Another” takes its place.
- Following it keeps the session alive in CUCM. In our pages it does not: a page that loads itself again is nobody's
  activity (`_guard(..., refresh=False)`), and the work goes on without the page.

Disaster Recovery System has a wizard with steps. Its step is in the title: “Step1 Restore - Choose Backup device”.
Its buttons are Back, Next, Cancel, and the last step has the name of the action in place of Next: Back, Restore,
Cancel.

The words are always the same: “Cancel” leaves a wizard, “Close” closes a window, “Back” goes one step back, “Finish”
ends a wizard.

## Login page and About page

**The login page** is Cisco Apps', the same for every application: an application makes none. CUCM's has, in order:

1. the header, without user, About and Logout;
2. after a refusal, **above** the band, a box with the legend “Logon Status”: the error icon and the reason;
3. the band: at the left the product's name, then “Username”, “Password”, **Login** and **Reset**, at the right the
   picture;
4. two stripes of 26 px;
5. the notices, in small text.

The cursor is in “Username”. When the user or the password is wrong, the message never says which one.

**The About page** is each application's own. It is the page after the login, and **About** opens it again. It has the
header and the menus, an empty title bar and no toolbar. Then, in order:

1. an empty line;
2. the same band without the fields: the product's name, “System version: ...”, “Installation: ...”, the application's
   own facts; the picture at the right; the two stripes;
3. the previous login: “User ... last logged in to ...”. CUCM names its cluster, we name this server;
4. what the application is. It is the sentence of the login page, word for word;
5. “Not a Cisco product. The Cisco images come from the CUCM publisher.”;
6. the link to the online help.

The Status box is there only when it has a message.

## Windows and questions

CUCM asks and warns in three ways. Ours are pages, because a window or a box of the browser needs a script.

| When | CUCM | Our pages |
|---|---|---|
| a mistake in the form | a box of the browser (`alert`) with all the mistakes, nothing is sent | the page again, as it was typed: a line in the Status box, and each mistake under its field |
| Delete, restart, stop | a question of the browser (`confirm`), OK or Cancel | a page with the question in the Status box, what is concerned, the action's button, then Cancel |
| Reset, Apply Config | a window that explains, with OK or the action's name, and Cancel or Close | the same page, when calls or a service would be cut |
| choosing in a long list | a window with the list, “Find” beside the field | a drop-down |
| online help | a window named `HelpSystem` | the same: a link with `target="HelpSystem"` |

CUCM's windows, for the day one is needed: 650 x 450 for Reset, Apply Config and Dependency Records, 700 x 600 for a
list to choose in, 600 x 300 to send a file. The help has no size. Such a window has a title bar, a toolbar and a
Status box as a page, but no header and no menu. Close or Cancel is the last button, at the bottom only.

A page for an error:

- a record that is gone is not an error page: it is its configuration page, with the error in the Status box;
- CUCM's page for a refusal (403) or a failure (500) has the header, one heading, one sentence and one link.

## Texts

These are CUCM's own words. `{0}` is a value put there by the page. CUCM writes two spaces between two sentences of a
question: a page shows them as one.

### Status and results

| When | Text |
|---|---|
| the page opens | Status: Ready |
| a new record was saved | Add successful |
| a record was saved | Update successful |
| a record was deleted | Delete successful |
| several records were deleted | {0} records deleted |
| after Find | {0} records found |
| Save with nothing changed | No changes were specified |
| a file was sent | Upload successful |
| after Reset | Reset request was sent successfully. |
| after Restart | Restart request was sent successfully. |
| after Apply Config | Apply Config request was sent successfully. |
| refused | Add failed. {0} / Update failed. {0} / Delete failed. {0} |
| the record is gone | The item with key "{0}" was not found in the database. Please select another item to view. |
| the list has no row | No active query. Please enter your search criteria using the options above. |

A result is a noun or a verb and “successful”, without a full stop and without the object's name. A sentence has its
full stop. A failure is “... failed.”, then the reason. CUCM writes “records” even for one.

### Questions

| When | Text |
|---|---|
| Delete | You are about to permanently delete this `<Object>`. This action cannot be undone. Continue? |
| Delete Selected | You are about to permanently delete one or more `<Objects>`. This action cannot be undone. Continue? |
| Delete Selected, nothing ticked | There are no {0} currently selected. Click one or more checkboxes to select {0} and try again. |
| the record is used elsewhere | {0} could not be deleted because it is in use. Click the Dependency Records link to view its dependencies. |
| restart | Are you sure you want to restart the server? |
| leaving an installation | Are you sure you want to cancel? |

CUCM's question comes first. What else is lost or cut, in our application, is said on the next line, before the
button.

### Mistakes in a field

| What is wrong | Text, after the field's label |
|---|---|
| empty | - is Required. Please specify a value and try again. |
| already used | - must be unique. Please specify a unique value and try again. |
| not a number | - must be a number. |
| too long | {0} cannot contain more than {1} characters. Please correct the value for {0} to continue. |
| out of its limits | {0} must be a value from {1} to {2} (inclusive). Please correct the value for {0} to continue. |
| characters that it does not take | {0} contains one or more invalid characters. Valid characters for {0} are {1} |

The form is always the same: the field, what is wrong, then most often “Please ...” and what to do. The first three
texts come after the label and a space: “Greeting - is Required. Please specify a value and try again.” The others hold
the label themselves (`{0}`). In our pages, the whole sentence is under the field, label included. The Status box says
it too, after “Update failed.” or “Add failed.”

### Titles, buttons and other words

| What | Text |
|---|---|
| titles | `Find and List <Objects>` / `<Object> Configuration` |
| first group | `<Object> Information` |
| Related Links | Related Links: / Back To Find/List / Dependency Records / Go |
| buttons | Save, Delete, Copy, Reset, Restart, Apply Config, Add New, Select All, Clear All, Delete Selected |
| other buttons | Next, Back, Cancel, Finish, Close, Submit, Validate, Upload File, Set to Default, Find, Clear Filter |
| required | - indicates required item. |
| login refused | Log on failed - Invalid User ID or Password / Account has been locked / Account has been disabled. |
| time-out box | Your Session is about to expire. / Continue / Sign Out |
| session ended | Your session has timed out. |
| while a page loads | Loading, please wait. |

- Titles, menus, groups, labels and buttons: each word begins with a capital, and there is no full stop. “Back To
  Find/List” has a capital T.
- A button has one to four words and begins with a verb.
- The products do not always agree. Disaster Recovery System writes “* Indicates required items.”, Serviceability
  “Status : Ready”. Follow Cisco Unified CM Administration.

## Behavior

| Subject | CUCM | Our rule |
|---|---|---|
| Menu, mouse | opens after 200 ms, closes 500 ms after the mouse left; one open menu at a time | the same delays, by a CSS transition; when the mouse reaches another menu, the first one closes at once |
| Menu, keyboard | Tab reaches a title and opens nothing; Enter or Space opens it; the arrows move; Esc closes | without a script, Tab opens the menu and goes through its entries; a script may add the arrows and Esc |
| Scrolling | the content only; a script computes its height | the same, in CSS |
| Cursor, page opened | not on a list's search text; after a sort, on the sorted heading | on the first field of a new record; nowhere on a list |
| Cursor, form refused | on the field refused | on the first field to correct |
| Enter in a field | starts Find in a search text | Find in a list, Save on a form |
| Sorting | a click on a heading: the server sorts and shows the page again | the same: a link; a second click turns the order |
| Rows per Page | works at once | works with its “Go” button; a script may make it work at once |
| Double click, page sent twice | each form has a key that serves once; the second time nothing is done | the same: the hidden field `form` (`session.new_form()`, `session.use_form()`) |
| After Save or Delete | the browser goes to another address: loading the page again sends nothing | the same: `self._redirect(...)` |
| Changes not saved | lost without a question when the page is left | the same |
| Page loading | a box of 250 x 50, “Loading, please wait.” | only with a script; never for a file being fetched |
| End of the session | a box opens 5 minutes before | the same, from the library; its Continue really extends the session |
| Help | “This Page” opens the page's own topic in the window `HelpSystem` | the same; each page has its topic (`web/onlinehelp.py`) |
| Skip to Content | leads to an empty link before the content | the same, inside the part that scrolls: `<a id="navskip" tabindex="-1"></a>` |
| Access keys | 1 the toolbar, 2 the bottom buttons, M the “Go” of the pages of a list | the same keys, when they are added |

- CUCM also takes F12 to reach the menus. Do not: this key opens the browser's own tools.
- An access key is pressed with Alt, or with another key that the browser chooses.
- How long a session lasts: [the login](../use.md#the-login).

A script of ours is a file of the application. The Content-Security-Policy allows it by its exact address, given to
`set_up_common(..., scripts=...)`, and what it calls to `calls=...`: [the contract](contract.md#the-library). Cisco
PRC's `remote.js` is an example.

## Colors, sizes, icons

Write each value in one place of the style sheet. The sizes are those seen on the screen.

### Colors

| Color | Where |
|---|---|
| `#F8F8F8` | the page, the open menus, the search area, every second row of a list |
| `#EBEBEB` | the first row of a list, then every second one |
| `#000000` | text, the border of a group |
| `#2F6681` | the product's name in the header; the band of the login and About pages |
| `#D4D0C8` | menu bar |
| `#666666` | the line above the menu bar and above the title bar; the border of an open menu |
| `#B6BDD2`, border `#0A246A` | the menu's entry under the mouse |
| `#6B7485`, white text | title bar; the title of the time-out box |
| `#858A91` | the line above the toolbar; every border of a list |
| `#B3B6B4`, then `#737984` with white text | the border of a toolbar's button under the mouse, then pressed (CUCM draws both with images) |
| `#C5CDDF` | title row of a list |
| `#DBDBDB` | headings of a list, and the line that says that it is empty |
| `#336666` | the line above the bottom buttons |
| `#808DB3`, `#B5BDD7` | title and headings of a table inside a form (`content-grid`) |
| `#EFEFEF`, `#FFFFFF` | the two colors of the rows of parameters |
| `#6D94A7`, `#C1D0D9` | the two stripes under the band |
| `#9ECECE` (top, left), `#003333` (right, bottom) | the border of the login page's buttons |

CUCM writes an error in red only on the few pages that ask for it. Our mistakes under a field are `#CC0000`.

### Text

| Where | Font | Size |
|---|---|---|
| page, labels, fields, rows, buttons | Verdana | 11.2 px |
| headings of a list | Verdana, not bold | 9.6 px |
| title bar | Verdana, bold | 11.76 px |
| product's name in the header, line under it | Verdana, bold | 17.33 px, 10.67 px |
| menus, toolbar | Arial | 11.2 px |
| band: product's name, facts | Verdana, bold | 21.33 px, 12 px |
| title of the time-out box | Verdana, bold | 14 px |

### Sizes

| What | Size |
|---|---|
| header | 54 px high; the logo 44 x 44, with 20 px on each side |
| menu bar | 25 px high with its line; a title has 5 px above and below, 7 px at its sides, and its arrow at the right |
| open menu | about 20em wide, Help 12em; an entry has 5 px above and below, 30 px at the left, 8 px at the right |
| title bar | 35 px high with Related Links, 29 px without; 6 px of it are above the title, which is 5 px from the left |
| toolbar | 39 px high with its line; the first button 2 px from the left; in a button, 6 px at each side and 6 px between icon and word |
| group | border 1 px, 10 px above it, 2 px at its sides, 6 px inside |
| rows of a form | a text field 19 px high, a drop-down 17 px; 1 px inside a cell, 2 px between two cells; label and field at the top of their cells |
| Status box | the icon, then the text 4 px after it, at the middle of the icon |
| bottom buttons | 10 px above their line, 6 px under it; 7 px between two buttons |
| title row of a list | 4 px and 8 px around the name |
| search area, bottom row | 8 px inside |
| headings of a list | 2 px inside |
| band | the picture 150 x 150; the stripes 26 px high |
| time-out box | 500 px wide, 80 % of the window at most; border 2 px black; opens in 200 ms; 10 px and 15 px inside |

### Icons

Every icon has its word beside it. The files are in the folder of the theme, `/ccmadmin/themes/VtgBlaf/`, unless said
otherwise. “Kept” means that Cisco Apps fetches the file today.

| Action or use | File | Kept |
|---|---|---|
| Save | `Save24.gif` | yes |
| Delete | `Delete24.gif` | yes |
| Delete Selected | `RowDelete24.gif` | yes |
| Add New | `New24.gif` | yes |
| Copy | `Copy24.gif` | no |
| Reset | `Reset24.gif` | no |
| Restart | `Restart24.gif` | no |
| Apply Config, Apply Config to Selected | `appconf24.gif` | no |
| Select All | `RowSelectAll24.gif` | yes |
| Clear All | `RowClearAll24.gif` | no |
| Add Selected | `RowAdd24.gif` | no |
| Next | `Next24.gif`, the same picture as CUCM's `Forward24.gif` | yes |
| Back | `Back24.gif` | yes |
| Cancel | `Stop24.gif` | yes |
| Start | `Play24.gif` | yes |
| Refresh | `Refresh24.gif` | no |
| Close | `Close24.gif` | no |
| Submit | `Submit24.gif` | no |
| Upload File | `Deploy24T.gif` | no |
| Set to Default | `ResetFacDefaults24T.gif` | no |
| Help | `Help24.gif` | no |
| Status: information, and the results of Save and Delete | `Information24.gif` | yes |
| Status: warning | `Warning24.gif` | yes |
| Status: error | `Stop24.gif` | yes |
| note under the buttons | `About24.gif` | yes |
| required field | `required.gif` (8 x 11) | yes |
| sorted column | `SortAscending16.gif` | yes |
| sorted column, the other way | `SortDescending16.gif` | no |
| pages of a list | `FirstOn.gif`, `PrevOn.gif`, `NextOn.gif`, `LastOn.gif` (16 x 16) | no |
| copy, in a row | `Copy16.gif` | no |
| add or remove a search row | `Add16T.gif`, `Subtract16T.gif`, in `/ccmadmin/images/` | no |
| something is running | `wait.gif` | no |
| arrow of a menu | `down-arrow.gif` (7 x 6) | yes |
| ground of an open menu | `menuItemBg.gif`, repeated down the left side | yes |
| ground of the toolbar | `toolbarGradient.gif`, repeated from left to right | yes |
| header | `ciscoLogo12pxMargin.gif`, `HeaderBegLTR.gif`, `HeaderMidLTR.gif`, `HeaderEndLTR.gif` | yes |
| band | `masthead.jpg`, in `/ccmadmin/images/` | yes |
| browser's tab | `favicon.ico`, at CUCM's root | yes |

- Some files are not 24 x 24 whatever their name says: `appconf24.gif` is 32 x 32, `Sync24.gif` 26 x 26,
  `Approve24.gif` 25 x 24. Set their size to 24 x 24.
- A page may only use an image that Cisco Apps keeps, at the level that the application asks for. For another one, it
  is first added to Cisco Apps: [CUCM's images](contract.md#cucms-images). Only `.gif`, `.jpg` and `.ico` are
  accepted, up to 128 KB.
- Cisco Apps keeps three more: `Unlock24.gif`, for Cisco PDM; `directory_number.gif` (in `/ccmadmin/images/`), for Cisco
  PDM and Cisco PRC; `ciscologo.gif` (at CUCM's root, on port 443), for the page shown while Cisco Apps is stopped.
- The present applications list the images they use in `web/theme.py`, and a test compares this list with their pages.
- CUCM gives the icon of Close to one of its Refresh buttons. Do not copy this: use `Refresh24.gif`.
- Draw the same colors in CSS under each background: the page keeps its look when the image is missing.
- The star has no word beside it. Without its image nothing is seen after the label, but the field's `required` still
  says it to the browser and to screen readers.
- For an action that CUCM does not have, take the nearest of CUCM's icons. Do not draw one.

## Names

The first column is CUCM's name. The second one is what the present applications have today. The third one is the name
to use from now on: the example has it already, for each part that it has. “The library's” means that the name is in
Cisco Apps' common templates: an application styles it as it is there.

| CUCM's name | The present applications | From now on |
|---|---|---|
| **Frame** | | |
| `#mainbody`, `layout` | `app` | `#mainbody`, `layout` on `body` |
| `#topnavbar` | `topnav` | `#topnavbar` |
| `content` | `content` | the same, on `main` |
| `#contentautoscroll`, `content-auto-scroll` | none: `content` itself scrolls | CUCM's, on a `div` in `main`: the only part that scrolls |
| `#navskip` | `#navskip`, on `main` | `#navskip`, on an empty link at the start of `#contentautoscroll` |
| `menubar` | `menubar` | the same |
| `#udm`, `udm` | `udm` | `#udm`, `udm` |
| `navButton` | `navbutton` | `navButton` |
| `udmA` (arrow) | `udm-arrow` | `udmA` |
| `titlebar`, `titlebar-title` | `titlebar`, its `h2` | `titlebar`, `titlebar-title` |
| `titlebar-jumpmenu` (a cell), `content-jumpmenu` | `jumpmenu` | `content-jumpmenu`, on the form |
| `label` (“Related Links:”), `#menu1` | the `label`, `#related` | `label`, `#menu1` |
| `toolbar` | `toolbar` | the same |
| `toolbarCell`, `toolbarLink` | `tb-item` | `toolbarLink`, on the button or the link |
| `toolbarIcon` | `ci24`, with `ci-save`, `ci-new`... | `toolbarIcon`, with our `ci-save`, `ci-new`... for the image |
| **Header** | | |
| `header` | `cuesheader`, `hdr-beg`, `hdr-mid`, `hdr-end` | the library's |
| `#cuesHeaderLogoImage` | `hdr-logo` | the library's |
| `cuesHeaderTitleLogo`, `cuesHeaderTitleLogoSubtitle` | `hdr-title`, `hdr-subtitle` | the library's |
| `cuesHeaderNavArea`, `#navJump`, `#appNav` | `hdr-nav`, `hdr-jump`, `#appNav` | the library's |
| `cuesHeaderText`, `cuesHeaderTextBold`, `cuesHeaderLink` | `hdr-user`, its `b`, `hdr-link` | the library's |
| **Forms** | | |
| none (Status box) | `status`, `status-lines`, `status-icon` | none; its icon has our `ci-info`, `ci-warning` or `ci-error` |
| `content-form` | `form` for fields, `facts` for values | `content-form` for both |
| `content-form-stripe-dark`, `content-form-stripe-light` | none | CUCM's |
| `content-form-button` | `cuesbutton` | `content-form-button`, in a field's row |
| `content-buttonbar` | `buttonbar` | `content-buttonbar` |
| `cuesButton` | `cuesbutton` for a link, `formbutton` for a button | `cuesButton` for both |
| none (image of the star) | `ci-required` | ours |
| none (note under the buttons) | `required-note` | a `content-form` under the buttons, its icon with our `ci-about` |
| `span-hidden` | `visually-hidden` | `span-hidden` |
| `content-grid`, `content-grid-stripe-dark`, `-light` | `grid grid-boxed` | `content-grid`, for a table inside a form |
| **Lists** | | |
| `cuesTableTitleBg` | `tabletitle` | `cuesTableTitleBg` |
| `cuesTableTitle`, `cuesTableTitleItem` | `tt-title`, `tt-item` | CUCM's |
| `cuesTableTitleButtonRow`, `#rowsPerPageControl` | `tt-rows`, `#rows` | CUCM's |
| `cuesTableFilterArea` | `filterarea` | `cuesTableFilterArea` |
| `#searchField0`, `#searchLimit0`, `#searchString0` | `#field`; the others have no id | CUCM's |
| `cuesTableBg` | `grid` | `cuesTableBg` |
| `cuesToolbarLink` (link of a heading) | none | `cuesToolbarLink` |
| `cuesTableColumnHeaderSorted` | `sorted`, with `sort-asc` or `sort-desc` | `cuesTableColumnHeaderSorted` |
| `cuesTableRowEven`, `cuesTableRowOdd` | `row-even`, `row-odd` | CUCM's |
| `#message` (no row) | `noresult` | `#message` |
| `cuesTextLink` (link in a row) | none | `cuesTextLink` |
| `cuesTableButtonArea` | `buttonbar` under the list | `cuesTableButtonArea` |
| `content-pageflipper-button`, `#GoButton`, `#pageNumber` | `pager` | CUCM's |
| **Band, time-out box** | | |
| `cuesLoginProductName` | `band-product`, `home-product` | `cuesLoginProductName` |
| `cuesLoginVersionInfo` | `home-fact` | `cuesLoginVersionInfo` |
| `cuesLoginField`, `cuesLoginButton` | `band-fields`, `login-button` | CUCM's; Cisco Apps' login page only |
| none (band, picture, stripes) | `homeband`, `band-picture`, `band-stripe-a`, `band-stripe-b` | ours |
| `timeoutWarningDialog` | `timeoutWarningDialog` | the same |
| `timeoutWarningDialog-header`, `timeoutWarningDialog-body` | `header`, `body`, inside the box | the library's |

- Write CUCM's names with their capitals: `cuesButton`, not `cuesbutton`.
- What CUCM does not have keeps our name: `problems` (mistakes under a field), `note`, `check`, `help-...` (the window
  of the online help), `home-...` (the texts of the About page).
- The `id` of a field is the name of the field, as today. CUCM writes it in capitals; nothing depends on it.
- Do not take a name because CUCM's sheet has it. No page uses `cuesStatusBox...`, `cuesGroupBox...`, `cuesTab...`,
  `cuesError...`, `cuesLayout...`, `cuesBreadcrumb...`, `cuesDrawer...`, nor `cuesToolbar...` except
  `cuesToolbarLink`.

How to change the names of an application:

1. Change a name in the style sheet, in the templates and in the tests at the same time.
2. Never leave two names for the same thing in one application.
3. Leave the names of the library's templates: they change in Cisco Apps, for all the applications.

## What stays ours

These differences are wanted. Do not “correct” them.

| Ours | CUCM | Why |
|---|---|---|
| `<!doctype html>`: standards mode | no doctype: quirks mode | every browser counts sizes in the same way, today and later |
| `header`, `nav`, `main`, and CSS to place the bars | tables, and a script for the heights | screen readers find the parts; no script is needed; narrow screens are possible |
| `#navskip` is inside the part that scrolls | just before it | after “Skip to Content”, the arrow keys scroll the content |
| a toolbar's button is a `button` of the form, or a link to a page | a link that runs a script | it works without a script |
| no script and no style inside the HTML | both, everywhere | the Content-Security-Policy then stops a script that somebody managed to put in a page |
| every page works without a script | nothing works without scripts | nothing stops when a script is blocked, and there is less code to look after |
| the server checks the form; each mistake is under its field | a box of the browser with all the mistakes | the administrator sees the mistake beside what they typed |
| the question before Delete is a page | a question of the browser | no script; the page has room to say what is lost |
| Continue in the time-out box extends the session | it sends nothing: the session ends at its time all the same | the button does what it says |
| a save is refused if somebody changed the record meanwhile | no such check that we know of | nobody's work is lost in silence |
| a list shows its rows when it opens; an empty one says why in its own words | on many lists, no row before Find | our lists are short, and “No active query” would not be true |
| the page adapts under 900 px: the bars are stacked and the whole page scrolls | the same page at every width | a page can be read on a tablet or a phone |
| Tab opens a menu, without a script | Tab opens nothing | the menus can be used with the keyboard alone |
| Logout is a form with a key | a link | another site cannot log the administrator out |
| icons are backgrounds, not `img` | `img` | a missing icon leaves no broken picture: its word is enough |

## What our pages do not do yet

This is the state of the present applications, the most visible first. No date is given for any of it. A new page should
not add to this list.

The example has only what comes from the library, and what needs a script: the person's name in the header, the plain
text of a refused address, no arrows and no Esc in the menus, no “Loading, please wait.” It has no access keys either.

### What everybody sees

“All with lists” means Cisco Apps, CLM, PDM, PRC and STM. Cisco UMB has no list and no page with fields yet.

| Today | Where | CUCM |
|---|---|---|
| A refused login is said under the band, in a box “Status” | Cisco Apps | above the band, in a box “Logon Status” |
| After a search, the Status box does not say how many were found | Cisco Apps, CLM, PRC, STM | “{0} records found” |
| No check boxes on the rows, no Select All, Clear All, Delete Selected, no Copy | all with lists; only Cisco PDM's Directory Sync Jobs has check boxes and Select All | on nearly every list |
| The pages of a long list are four buttons with words, on a line of their own; no page number to type | all with lists | arrows and a page number, in the bottom row |
| Refresh and Apply Config have an arrow that we drew | Cisco CLM, PDM, PRC, STM | `Refresh24.gif`, `appconf24.gif` |
| Next is the icon of Back, turned over | Cisco CLM, PDM, STM | `Next24.gif`, which Cisco Apps keeps already |
| The arrow of a descending sort is the other one, turned over | all with lists | `SortDescending16.gif` |
| All the settings of a page are in one group: 13 for the SIP Settings of Cisco STM | Cisco Apps, CLM, PDM, PRC, STM | one group per subject |
| The default value is in a line under the field, with a box “Revert to the Default Value” | Cisco Apps, CLM, PDM, PRC, STM | a column “Suggested Value”, a button “Set to Default” |
| A note under nearly every field | Cisco Apps, CLM, PDM, PRC, STM | in the online help |
| The labels of values are bold, with a colon | Cisco Apps, CLM, PDM, PRC, STM | not bold, no colon |
| A yes or no is a drop-down “Yes” / “No” | Cisco CLM, PDM, STM | a check box |
| A password is typed once | Cisco Apps, CLM, PDM, PRC, STM | a second field, “Confirm Password” |
| A mistake in a field is said in our own words, for example “This field is required.” in Cisco CLM and STM | Cisco Apps, CLM, PDM, PRC, STM | the words of [Texts](#mistakes-in-a-field) |
| “Add New” is not at the bottom of a record's page | Cisco CLM, STM | at the bottom too |
| The question before Delete does not end with “This action cannot be undone. Continue?” | Cisco CLM, PDM, STM | always |
| A button that cannot be used now is gray | Cisco CLM, during a run | absent |
| “Back To Find/List” is also in the toolbar | Cisco PRC, page of a phone | in Related Links only |
| Installation: Install before Cancel, no toolbar on the second page, “Finish” at the end, the whole page loaded again every 5 seconds | Cisco Apps | Cancel first, a toolbar on each step, “Install Another”, the log alone changes |
| The header shows the person's name | all (the library) | the user ID |
| “Nothing changed.” | Cisco Apps, CLM, PDM, PRC, STM | “No changes were specified” |
| A login refused or ended is said in other words than CUCM's | Cisco Apps | the words of [Texts](#titles-buttons-and-other-words) |
| A refused address or a wrong one gives a line of plain text | all (the library) | a page with the header, a heading, a sentence, a link |

### How they behave

| Today | Where | CUCM |
|---|---|---|
| A menu opens and closes at once: the mouse that leaves it for an instant loses it | all | 200 ms and 500 ms |
| No arrows and no Esc in the menus; a menu's title does not say that it is a button | all | both; `role="button"` |
| After a refused form, the cursor is not on the field to correct; on a settings page it is always on the first one | all with forms | on the field |
| The kind of a message is told by its icon only: nothing for a screen reader | all | “Error Message”... |
| The names of the groups are not headings | all | a heading of level 3, on most pages |
| “Rows per Page” needs its “Go”; there is one search row | all with lists | at once; up to 10 rows |
| No “Loading, please wait.” | all | on every page |
| No access keys | all | 1, 2 and M |
| No “Dependency Records” | all | for most records |

### How they are made

- Each application has its own copy of the style sheet, of 610 to 730 lines. Most of it is the same, but a correction
  must be made in each one. Most of its names are ours, not CUCM's, and the same color is written in many places.
- The layout, the lists, the fields and the Status box are copies too. Only the header, the time-out box and the
  security of the pages are in the library.
- The buttons of the toolbar and those of the bottom are written separately in many pages. This is how “Add New” is
  missing at the bottom of some.
- The names inside the library's header and time-out box are ours.
- Several of CUCM's icons are not fetched by Cisco Apps: see the “no” in [Icons](#icons).

## Checklist

Every page:

- [ ] The frame of the example's `base.html`, with its ids; the title in the title bar and in the browser's tab.
- [ ] The Status box first; “Status: Ready” when there is nothing else to say; its icon has its words.
- [ ] The buttons in CUCM's order, with CUCM's words and icons, in the toolbar and at the bottom, from one list.
- [ ] No button that cannot be used; no toolbar when there is no button.
- [ ] CUCM's names for classes and ids; no color, no size, no style and no script in the template.
- [ ] Each color once in the style sheet; no rule copied from Cisco's.
- [ ] If the application has an online help: a topic for the page, opened by **Help > This Page**.
- [ ] The page can be used without the images, without scripts, in a narrow window, and with the keyboard alone.
- [ ] Beside the same kind of page of a real CUCM, in a window of the same size, the parts are at the same places.

A list:

- [ ] Title `Find and List <Objects>`; title row, search area, rows, bottom row. No search area on a short list.
- [ ] The six conditions; Find; Clear Filter; the number of records found after a search.
- [ ] The first row is the darker one; the name is a link; every column that can be sorted is a link.
- [ ] The pages are shown only when there are several.

A configuration or a settings page:

- [ ] Title `<Object> Configuration`; for an object that has a list, “Back To Find/List” first in Related Links.
- [ ] One group per subject, its legend a heading; labels without a colon; the star and its note for the required
      fields.
- [ ] A new record shows Save alone.
- [ ] The hidden fields of a form: `csrf`, `form` (serves once), and `digest` (the record as it was shown), which the
      example does not have: in Cisco STM, `revision` of `web/entry.py` makes it.
- [ ] A refused form comes back as it was typed, without the passwords, with each mistake under its field and the cursor
      on the first one.
- [ ] What a change restarts or cuts is said before Save.

Actions and messages:

- [ ] CUCM's sentence first, then ours on its own line.
- [ ] A question before what cannot be undone and before what cuts a service, saying what is lost.
- [ ] After a write, a redirect: to the record after Save, to the list after Delete.
