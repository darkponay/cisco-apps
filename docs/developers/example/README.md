# Cisco Hello

Cisco Hello keeps a greeting and shows it. It is the example application of
[Cisco Apps](https://github.com/darkponay/cisco-apps): small, but complete. Copy this folder to create an application of
your own. The guide
[Create an application](https://github.com/darkponay/cisco-apps/blob/main/docs/developers/README.md) says how, step by
step.

Not a Cisco product.

## What it does

- **System > Greeting** has one field, Greeting. **Save** keeps the text in the database.
- **Help > About** shows the greeting, the version and the CUCM publisher. This page opens after the login.
- **Help > This Page** opens the online help of the page. **Help > Contents** has all of it.

## Install it

The server needs Cisco Apps, level 8 or later. In **Cisco Apps Administration**, open
**Software Upgrades > Install/Upgrade**. Paste the link of the repository, for example
`https://github.com/your-name/cisco-hello`. Click **Next**, then **Install**.

The settings file is `/etc/cisco-hello/config.toml`. Its three values need no change.

## Commands

Run them as the service's user:

```bash
sudo -u cisco-hello cisco-hello check       # does the login answer? are the settings and the database in order?
sudo -u cisco-hello cisco-hello settings    # every setting, and its value
journalctl -u cisco-hello -n 50             # the log
```

## Work on it

You need Python 3.11 or later, and a clone of Cisco Apps beside this folder: its library is in the clone.

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install ../cisco-apps/client
pip install -e ".[test]"
python -m pytest            # the tests: they need no server and no CUCM
python tests/show_pages.py  # the pages, at http://127.0.0.1:8089/ui/about
```
