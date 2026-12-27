#!/usr/bin/env bash
# Install or update voice-apps on Debian 13: the host's foundation and its login page. As root:
#
#   bash deploy/install.sh [--dry-run] [--host svc.example.net] [--publisher cucm-pub.example.net] [--repo URL]
#
# voice-apps comes first, before any application (PDM, UMB, PRC, CLM, STM, each optional): it installs
# every Debian package the applications need (git, curl, sudo...: their installers install none), sets up
# their prerequisites (Apache, its modules, the host's two sites and their .d folders, Python, CUCM's
# images), and the service voice-apps: the login page, https://<host>/, and the CUCM settings all of them
# share. Each application's installer checks it (voice-apps-update --require), and adds only its own Apache
# snippets (in the folders voice-apps-update --site names) and its product file.
#
# It asks for the host's name (--host) and for the CUCM publisher whose images the pages show
# (--publisher; --publisher "" for none). When this system's authorities do not trust the publisher's
# certificate, it shows its SHA-256 fingerprint and asks whether to accept it.
#
# The first time, run it from a clone of the repository in /opt/voice-apps/src (docs/setup.md, "Install"): the
# code is used where it is. Then voice-apps-install, which this script puts on the host, runs it: it installs and
# upgrades the applications, voice-apps included, from their repositories' links, on the pages (Software
# Upgrades > Install/Upgrade) or on the server's command line (docs/setup.md, "The applications").
# From a copy elsewhere (path/to/voice-apps: what voice-apps-install does), it copies that copy to
# /opt/voice-apps/src; alone (not in a copy of the repository), it clones --repo (default: the public GitHub
# repository) into /opt/voice-apps/src, or updates that clone. Each time:
#   - it warns when two snippets of a site proxy to the same backend host through different sockets
#     (one application would answer for the other), and stops before any change while an
#     application's snippet sets its HTTPS marker header and its snippets do not remove the one
#     clients send (docs/developers/contract.md, "Apache");
#   - the product files of /etc/voice-apps.d/ (the installed applications') are left as they are;
#   - a site file of Apache that differs from voice-apps' is shown, and replaced (kept as .bak) only if
#     you say so; without a terminal, it is kept. voice-apps' own two snippets are replaced (kept as
#     .bak) unless you say no: the login page needs this version's. When Apache refuses its configuration with
#     these files, they are taken back, and Apache is not restarted;
#   - CUCM's images are fetched again (voice-apps-update --images); the service voice-apps is restarted
#     (everybody has to log in again), then apache2 (the applications behind it are unreachable for a
#     moment);
#   - voice-apps-install is replaced by this version's. Its socket, which the pages use, is enabled the first
#     time only: "systemctl disable --now voice-apps-install.socket" turns the pages' installations off for
#     good. /etc/voice-apps/install.toml (where the applications may come from) is written when it is not there;
#   - a setup code is printed only while CUCM is not set up: https://<host>/ then opens the setup
#     wizard, which asks for it.
#
# No secret file at any point: CUCM's address, voice-apps' CUCM account and its password are set in the
# setup wizard, then on its pages ("voice-apps setup-code" opens the wizard again if nobody can log in).
#
# --dry-run: says what each step would do, changes nothing (it may be run as any user).

set -euo pipefail

REPO_URL="https://github.com/darkponay/voice-apps.git"
PREFIX=/opt/voice-apps
SRC=$PREFIX/src
VENV=$PREFIX/venv
STATE=/var/lib/voice-apps
UNIT=/etc/systemd/system/voice-apps.service
SOCKET=/run/voice-apps/http.sock         # where Apache reaches the service
APPS=/etc/voice-apps.d
PAGE=/var/www/voice-apps
COMMAND=/usr/local/sbin/voice-apps-update
INSTALLER=/usr/local/sbin/voice-apps-install    # what installs the applications, its units and its folders
SYSTEMD=/etc/systemd/system
INSTALLS=/var/lib/voice-apps-install            # its last installation: what the pages show
BACKUPS=/var/backups/voice-apps                 # what it puts back when a new version does not run
ETC=/etc/voice-apps
SETTINGS=$ETC/voice-apps.toml
OLD_NAMES=(/etc/cisco-apps /var/lib/cisco-apps /usr/local/sbin/cisco-apps-update)   # the last goes when all is moved
OWNERS=$ETC/install.toml                 # whose repositories it installs from
APACHE=/etc/apache2
SITE=""                                  # the host's sites: $SITE (80) and $SITE-ssl (443), named after
                                         # its first label (svc.example.net: svc); set by find_host
EXAMPLE_HOST_RE='svc\.example\.net'      # the host name written in deploy/apache/*.conf
EXAMPLE_SITE_RE='\bsvc\b'                # and its sites' name, there too (svc.d/, svc-ssl.conf...)
# The applications' Debian packages (docs/developers/contract.md, "Levels": 3 and 5), all of them, however
# this script is run: the applications' installers install none. ssl-cert: Debian's self-signed
# certificate for this host's name, until a real one. git: voice-apps-install fetches every application
# (voice-apps too) from its public GitHub repository. ca-certificates: HTTPS to GitHub,
# PyPI, and CUCM / Unity Connection / Stalwart when no CA is pasted. curl: the health and redirect
# checks the documents give. sudo: the "sudo -u <app> <app> ..." commands the applications print and
# document (their command line names the actor from SUDO_USER); Debian's sudo lets the members of
# group sudo become root, and this script adds nobody to it.
# From build-essential on (level 5): the compiler and the libraries STM's Asterisk is built with.
PACKAGES=(python3 python3-venv apache2 ssl-cert git ca-certificates curl sudo
          build-essential pkg-config patch bzip2 libedit-dev libjansson-dev libsqlite3-dev
          libssl-dev libsrtp2-dev libxml2-dev uuid-dev)
# setenvif: on by default in Debian; the applications' snippets mark requests with it
# (SetEnvIf ... no_query_log).
MODULES=(alias headers proxy proxy_http setenvif ssl)

DRY_RUN=0
HOST=""
PUBLISHER=""
PUBLISHER_GIVEN=0
PIN=""                                   # the publisher's certificate, accepted by its SHA-256
PLACED=()                                # what apache() changed: "new FILE", "bak FILE", "on SITE", "off SITE"
                                         # (take_back)

say() { printf '\n==> %s\n' "$*"; }
note() { printf '    %s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

usage() {
    sed -n '2,/^$/s/^# \{0,1\}//p' "$0"   # the comment above, up to its first blank line
}

while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run) DRY_RUN=1 ;;
        --host) [ $# -ge 2 ] || die "--host needs a host name"; HOST=$2; shift ;;
        --host=*) HOST=${1#--host=} ;;
        --publisher) [ $# -ge 2 ] || die "--publisher needs a host name (or \"\")"; PUBLISHER=$2; PUBLISHER_GIVEN=1; shift ;;
        --publisher=*) PUBLISHER=${1#--publisher=}; PUBLISHER_GIVEN=1 ;;
        --repo) [ $# -ge 2 ] || die "--repo needs a URL"; REPO_URL=$2; shift ;;
        --repo=*) REPO_URL=${1#--repo=} ;;
        -h|--help) usage; exit 0 ;;
        *) die "unknown option: $1 (see --help)" ;;
    esac
    shift
done

TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

# A command that changes the system: with --dry-run, only printed.
run() {
    if [ "$DRY_RUN" = 1 ]; then
        printf '    would run:'
        printf ' %q' "$@"
        printf '\n'
    else
        "$@"
    fi
}

# ask QUESTION DEFAULT (y or n): true for yes. Without a terminal, or with --dry-run: the default.
ask() {
    local question=$1 default=$2 answer hint=y/N
    [ "$default" = y ] && hint=Y/n
    if [ "$DRY_RUN" = 1 ] || [ ! -t 0 ]; then
        note "$question [$hint] -> $default (the default: no terminal, or --dry-run)"
        [ "$default" = y ]
        return
    fi
    read -r -p "$question [$hint] " answer || answer=""
    case "${answer:-$default}" in
        [yYoO]*) return 0 ;;
        *) return 1 ;;
    esac
}

lower() { printf '%s' "$1" | tr '[:upper:]' '[:lower:]'; }

valid_host() {  # an ASCII host name with at least one dot (the names phones and browsers use)
    [[ $1 =~ ^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$ ]]
}

valid_publisher() {  # a host name (one label or more) or an IPv4 address
    [[ $1 =~ ^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$ ]]
}

valid_sha256() {  # AB:CD:... (32 bytes), as voice-apps-update --probe prints it
    [[ $1 =~ ^([0-9A-F]{2}:){31}[0-9A-F]{2}$ ]]
}

# setting KEY: its value in the settings file of an earlier install ("" if none).
setting() {
    [ -r "$SETTINGS" ] || return 0
    sed -n "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*\"\\([^\"]*\\)\".*/\\1/p" "$SETTINGS" | head -n 1 || true
}

# ----- 1. the system and the host's name ------------------------------------------

check_system() {
    say "Checking the system"
    if [ "$DRY_RUN" = 1 ]; then
        note "dry run: nothing is changed; each step says what it would do"
    elif [ "$(id -u)" != 0 ]; then
        # Not "sudo $0": on a new Debian, sudo may not be there yet (this script installs it).
        die "run as root (su - or sudo -i first), or with --dry-run to see the steps"
    fi
    local id="" version=""
    if [ -r /etc/os-release ]; then
        id=$(. /etc/os-release && printf '%s' "${ID:-}")
        version=$(. /etc/os-release && printf '%s' "${VERSION_ID:-}")
    fi
    if [ "$id" = debian ] && [ "$version" = 13 ]; then
        note "Debian 13"
    else
        warn "this script is written for Debian 13, not ${id:-an unknown system} ${version}"
        if [ "$DRY_RUN" = 0 ]; then
            ask "Continue anyway?" n || die "this server is not Debian 13"
        fi
    fi
}

ask_host() {
    local default answer
    default=$HOST
    if [ -z "$default" ]; then
        default=$(hostname -f 2>/dev/null || hostname 2>/dev/null || true)
    fi
    default=$(lower "$default")
    if [ -z "$HOST" ] && [ "$DRY_RUN" = 0 ] && [ -t 0 ]; then
        read -r -p "Host name of the services host (its login page, its applications) [$default]: " answer || answer=""
        HOST=${answer:-$default}
    else
        HOST=$default
    fi
}

# The host's name: the one an earlier install saved (another one is refused), else --host or asked.
# Checked before anything is changed: place() writes it into Apache's files.
find_host() {
    say "The host's name"
    local saved
    saved=$(setting host)
    HOST=$(lower "$HOST")
    if [ -n "$saved" ]; then
        if [ -n "$HOST" ] && [ "$HOST" != "$saved" ]; then
            die "voice-apps is installed for $saved ($SETTINGS): this script does not move it to another name ($HOST)"
        fi
        HOST=$saved
        note "$HOST (saved in $SETTINGS)"
    else
        ask_host
        HOST=$(lower "$HOST")
    fi
    valid_host "$HOST" || die "not a full host name: '$HOST' (give one with --host, e.g. --host svc.example.net)"
    SITE=${HOST%%.*}
    note "$HOST: its Apache sites are $SITE (port 80) and $SITE-ssl (port 443), named after its first label"
}

# The applications' backends. Each application's snippets proxy to its service's Unix socket,
# "unix:/run/<application>/http.sock|http://<application>/...". Apache names a socket's connections
# by the URL after "|" only, and finds them by the longest prefix of a request's URL: two snippets
# of one site whose URLs have the same scheme and host (http://localhost/ and http://localhost/ui/,
# say) with different sockets share the socket of one of them, and one application answers for
# both. Hence each application's own host name in that URL (docs/developers/contract.md, "Apache"). Each site is
# read on its own (its workers are its own); a warning only, before anything is changed: the snippets are the
# applications' to fix.
backends() {
    say "The applications' backends"
    local dir f files pairs first second url shared=0
    for dir in "$APACHE/$SITE.d" "$APACHE/$SITE-ssl.d"; do
        files=()
        for f in "$dir"/*.conf; do
            if [ -f "$f" ]; then files+=("$f"); fi
        done
        [ ${#files[@]} -gt 0 ] || continue
        # The scheme and host of each URL after "unix:...|" (in lower case, as Apache compares them),
        # and the first file that gives them: "first-file|file|host" for each other file that gives
        # them with another socket.
        pairs=$(awk '
            { sub(/\r$/, "") }
            tolower($1) == "proxypass" || tolower($1) == "proxypassmatch" {
                for (i = 2; i <= NF; i++) {
                    f = $i
                    gsub(/["\047]/, "", f)
                    bar = index(f, "|")
                    if (tolower(substr(f, 1, 5)) != "unix:" || bar == 0) continue
                    sock = substr(f, 6, bar - 6)
                    url = substr(f, bar + 1)
                    s = index(url, "://")
                    if (s) {
                        rest = substr(url, s + 3)
                        e = index(rest, "/")
                        if (e == 0) e = length(rest) + 1
                        url = substr(url, 1, s + 2) substr(rest, 1, e - 1)
                    }
                    url = tolower(url)
                    if (!(url in socket)) {
                        socket[url] = sock
                        file[url] = FILENAME
                    } else if (sock != socket[url] && !((url, FILENAME) in said)) {
                        said[url, FILENAME] = 1
                        print file[url] "|" FILENAME "|" url
                    }
                }
            }' "${files[@]}" || true)
        while IFS='|' read -r first second url; do
            [ -n "$url" ] || continue
            warn "$first and $second proxy to the same backend host, $url, through different sockets: one application would answer for the other"
            shared=1
        done <<< "$pairs"
    done
    if [ "$shared" = 0 ]; then
        note "no two snippets of a site proxy to the same backend host through different sockets"
        return 0
    fi
    note "Apache would use one socket for both, the one of the snippet it reads first: update the"
    note "application whose backend URL does not have its own host name (http://<application>/..., not"
    note "http://localhost/...); this install goes on"
}

# The applications' HTTPS markers. An application tells its service that a request came over HTTPS
# with a request header of its own (PDM: X-Voice-Pdm-Https), set in its snippet of $SITE-ssl.d.
# The host's sites do not remove that header from clients' requests: each application's snippets do,
# at their top, in both folders (docs/developers/contract.md, "Apache"). Without that, a client could say its
# plain HTTP request came over HTTPS: checked before anything is changed.
markers() {
    say "The applications' HTTPS markers"
    local plain=$APACHE/$SITE.d ssl=$APACHE/$SITE-ssl.d names name dir missing=0
    names=$(grep -hiE '^[[:space:]]*RequestHeader[[:space:]]+(set|setifempty|append|add|merge|edit\*?)[[:space:]]+"?X-[A-Za-z0-9-]+-Https"?[[:space:]]' \
                "$ssl"/*.conf 2>/dev/null | awk '{ h = tolower($3); gsub(/"/, "", h); print h }' | sort -u || true)
    if [ -z "$names" ]; then
        note "no snippet of $ssl/ sets one"
        return 0
    fi
    for name in $names; do   # [a-z0-9-] only (the pattern above): safe in the pattern below
        for dir in "$plain" "$ssl"; do
            if grep -qiE "^[[:space:]]*RequestHeader[[:space:]]+unset[[:space:]]+\"?$name\"?[[:space:]]+early[[:space:]]*\$" \
                    "$dir"/*.conf 2>/dev/null; then
                note "$name: removed from clients' requests by a snippet of $dir/"
            else
                warn "$name is set in $ssl/, but no snippet of $dir/ removes it from clients' requests"
                missing=1
            fi
        done
    done
    [ "$missing" = 1 ] || return 0
    note "the host's sites do not remove it: update that application first (its snippets start with"
    note "\"RequestHeader unset <its header> early\", in both folders)"
    if [ "$DRY_RUN" = 1 ]; then
        note "without --dry-run: it stops here"
    else
        die "an application's Apache snippets do not remove its HTTPS header (above): upgrade that application first"
    fi
}

# ----- 2. where the code comes from -------------------------------------------

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
CHECKOUT=$(cd "$HERE/.." && pwd)
# copy: from the repository this script is in (the clone in $SRC itself, the usual way, or a copy
# elsewhere); clone: git clone/pull --repo into $SRC.
FROM=clone
CODE=$SRC       # where the files below are read from (bin/, share/, deploy/...)

# Before 1.3.0, voice-apps and its applications had other names. Beside them, this script would make a second, empty
# installation: no settings, no database.
old_names() {
    local path
    for path in "${OLD_NAMES[@]}"; do
        [ ! -e "$path" ] || die "$path: this server still has the names of before (cisco-apps, cisco-pdm...). Move it" \
            "first: python3 $CHECKOUT/deploy/from-cisco-names.py --check says what it will do, and changes nothing"
    done
}

find_code() {
    if [ -f "$CHECKOUT/bin/voice-apps-update" ] && [ -f "$CHECKOUT/share/index.html" ]; then
        FROM=copy
        CODE=$CHECKOUT
    elif [ -z "$REPO_URL" ] && [ ! -d "$SRC/.git" ]; then
        die "run this script from a clone of the voice-apps repository, or give --repo URL"
    fi
}

# Every Debian package of the level, whichever way the code comes: the applications' installers
# install none, and voice-apps-install fetches them with git.
packages() {
    say "Debian packages"
    local missing=() p
    for p in "${PACKAGES[@]}"; do
        dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep 'install ok installed' >/dev/null || missing+=("$p")
    done
    if [ ${#missing[@]} -eq 0 ]; then
        note "already installed: ${PACKAGES[*]}"
    else
        note "to install: ${missing[*]}"
        run apt-get update
        run env DEBIAN_FRONTEND=noninteractive apt-get install -y "${missing[@]}"
    fi
    if [ "$DRY_RUN" = 0 ]; then
        python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' ||
            die "voice-apps and the applications need Python 3.11 or later"
    fi
    if [ ! -d /run/systemd/system ]; then
        [ "$DRY_RUN" = 1 ] || die "systemd is not running here: the applications run as systemd services"
        warn "systemd is not running here"
    fi
}

# git clone and git pull keep root's umask (027 or 077 on a hardened system): the files they write,
# and the folders git makes on the way (/opt/voice-apps, for the first clone), would be root's
# alone. voice-apps-update must stay readable by any user (--check: its docstring), and share/ next
# to it: after each of them, the code is made readable by all, as a copy is. X: the folders, and the
# files git made executable (git status stays clean).
copy_code() {
    say "The code: $SRC"
    if [ "$FROM" = clone ]; then
        if [ -d "$SRC/.git" ]; then
            run git -C "$SRC" pull --ff-only
            run install -d -m 755 "$PREFIX"
            run chmod -R u=rwX,go=rX "$SRC"
        elif [ -e "$SRC" ]; then
            [ "$DRY_RUN" = 1 ] ||
                die "$SRC is there but is not a git clone: see docs/setup.md, \"Upgrade\"," \
                    "or run $SRC/deploy/install.sh"
            warn "$SRC is there but is not a git clone: without --dry-run, it stops here"
            note "see docs/setup.md, \"Upgrade\", or run $SRC/deploy/install.sh"
        else
            run install -d -m 755 "$PREFIX"
            run git clone "$REPO_URL" "$SRC"
            run chmod -R u=rwX,go=rX "$SRC"
        fi
        return
    fi
    # -ef: the same folder however its path is written (/opt/voice-apps/./src, a link to it...).
    # Never copied onto itself: it would lose its .git.
    if [ "$CHECKOUT" -ef "$SRC" ]; then
        note "running from $SRC: the code is already there"
        note "(to upgrade it: docs/setup.md, \"Upgrade\")"
        # The first clone (docs/setup.md, "Install"): made by hand, with root's umask, and $PREFIX with it (see above).
        run install -d -m 755 "$PREFIX"
        run chmod -R u=rwX,go=rX "$SRC"
        return
    fi
    if [ -d "$SRC/.git" ]; then
        warn "$SRC is a git clone (an earlier install)"
        if [ "$DRY_RUN" = 1 ]; then
            note "without --dry-run: asks whether to replace it with a copy of $CHECKOUT (no: it stops here)"
        else
            ask "Replace it with a copy of $CHECKOUT?" n ||
                die "stopped: update that clone (git -C $SRC pull --ff-only) and run $SRC/deploy/install.sh"
        fi
    fi
    note "copied from $CHECKOUT (without .git and test files), owned by root"
    run install -d -m 755 "$PREFIX"
    run rm -rf "$SRC.new"
    run install -d -m 755 "$SRC.new"
    if [ "$DRY_RUN" = 1 ]; then
        note "would copy $CHECKOUT to $SRC.new with tar"
    else
        tar -C "$CHECKOUT" --exclude=.git --exclude=.venv --exclude=__pycache__ --exclude=.pytest_cache \
            -cf - . | tar -C "$SRC.new" --no-same-owner -xf -
    fi
    run chmod -R u=rwX,go=rX "$SRC.new"
    run chmod 755 "$SRC.new/bin/voice-apps-update"
    if [ -e "$SRC" ]; then
        run rm -rf "$SRC.old"
        run mv "$SRC" "$SRC.old"
    fi
    run mv "$SRC.new" "$SRC"
    run rm -rf "$SRC.old"
}

# ----- 3. the command, its folders and its settings -------------------------------

command_link() {
    say "The command: $COMMAND"
    run ln -sfn "$SRC/bin/voice-apps-update" "$COMMAND"
    note "each application's installer runs it after writing its product file in $APPS"
}

folders() {
    say "The product files: $APPS; CUCM's images: $PAGE/cucm"
    run install -d -m 755 "$APPS" "$PAGE" "$PAGE/cucm"
    local files
    files=$(find "$APPS" -maxdepth 1 -name '*.toml' -printf '%f ' 2>/dev/null || true)
    note "product files there now: ${files:-none}"
}

# The CUCM publisher whose public images the pages show, and how its certificate is trusted: by this
# system's authorities, else by the SHA-256 fingerprint the admin compares with CUCM's and accepts.
publisher() {
    say "CUCM's images (Cisco logo, header and toolbar images, icons, favicon), from the CUCM publisher"
    note "its public files, the ones any browser loads on CUCM's login page; they are never part of voice-apps"
    local saved saved_pin answer result fp
    saved=$(setting publisher)
    saved_pin=$(setting publisher_sha256)
    if [ "$PUBLISHER_GIVEN" = 0 ]; then
        if [ "$DRY_RUN" = 0 ] && [ -t 0 ]; then
            read -r -p "Host name of the CUCM publisher (--publisher \"\": no CUCM images) [$saved]: " answer || answer=""
            PUBLISHER=${answer:-$saved}
        else
            PUBLISHER=$saved
        fi
    fi
    PUBLISHER=$(lower "$PUBLISHER")
    if [ -z "$PUBLISHER" ]; then
        PIN=""
        note "no publisher: the pages show no Cisco image (run this script again with --publisher to add them)"
        return
    fi
    valid_publisher "$PUBLISHER" || die "not a host name or IPv4 address: '$PUBLISHER' (--publisher)"
    [ "$PUBLISHER" = "$saved" ] && PIN=$saved_pin
    if ! command -v python3 >/dev/null 2>&1; then
        note "its certificate: not checked here (no python3 yet; without --dry-run, it is installed first)"
        return
    fi
    if [ ! -f "$CODE/bin/voice-apps-update" ]; then   # a dry run that would clone the code
        note "its certificate: not checked here (without --dry-run, the code is cloned first)"
        return
    fi
    # Reads the certificate only: nothing is changed, also with --dry-run.
    if ! result=$(python3 "$CODE/bin/voice-apps-update" --probe "$PUBLISHER"); then
        warn "$PUBLISHER cannot be reached on port 8443 (above): CUCM's images are not fetched now"
        note "voice-apps-update fetches the missing ones later (each application's installer runs it)"
        return
    fi
    fp=${result#* }
    valid_sha256 "$fp" || die "unexpected answer from voice-apps-update --probe: $result"
    case $result in
        trusted\ *)
            PIN=""
            note "its certificate is trusted by this system's authorities (SHA-256 $fp)"
            ;;
        untrusted\ *)
            if [ "$fp" = "$PIN" ]; then
                note "its certificate is the one accepted at an earlier install (SHA-256 $fp)"
                return
            fi
            [ -z "$PIN" ] || warn "$PUBLISHER presents another certificate than the one accepted earlier ($PIN)"
            PIN=""
            warn "this system's authorities do not trust the certificate $PUBLISHER presents on port 8443"
            note "its SHA-256 fingerprint: $fp"
            note "compare it with the one Cisco Unified OS Administration > Security > Certificate Management"
            note "shows (\"tomcat\" certificate of $PUBLISHER): if they are identical, the certificate is CUCM's"
            if ask "Accept this certificate (for CUCM's images only)?" n; then
                PIN=$fp
            else
                # Under the result of an installation, the pages show the lines that end so.
                note "no CUCM image is fetched (to accept it, on the server: bash $SRC/deploy/install.sh):" \
                    "the certificate of $PUBLISHER is not accepted"
            fi
            ;;
        *) die "unexpected answer from voice-apps-update --probe: $result" ;;
    esac
}

settings_file() {
    say "The settings: $SETTINGS"
    {
        printf '# voice-apps'"'"' settings, written by deploy/install.sh: run it again to change them.\n'
        printf '# The host'"'"'s name (its Apache sites are named after its first label).\n'
        printf 'host = "%s"\n' "$HOST"
        printf '# The CUCM publisher whose public images the pages show (empty: none).\n'
        printf 'publisher = "%s"\n' "$PUBLISHER"
        if [ -n "$PIN" ]; then
            printf '# Its certificate, accepted by its SHA-256 fingerprint: the only one trusted for its images.\n'
            printf 'publisher_sha256 = "%s"\n' "$PIN"
        fi
    } > "$TMP/voice-apps.toml"   # $HOST, $PUBLISHER, $PIN: checked above, safe in quotes
    run install -d -m 755 "$ETC"
    if [ -f "$SETTINGS" ] && cmp -s "$TMP/voice-apps.toml" "$SETTINGS"; then
        note "unchanged"
    else
        run install -m 644 "$TMP/voice-apps.toml" "$SETTINGS"
    fi
}

# ----- 4. the service -----------------------------------------------------------

system_user() {
    say "The voice-apps system user"
    if getent passwd voice-apps >/dev/null 2>&1; then
        note "voice-apps exists"
    else
        run useradd --system --user-group --home-dir "$STATE" --no-create-home --shell /usr/sbin/nologin voice-apps
    fi
}

python_env() {
    say "The Python environment: $VENV"
    [ -x "$VENV/bin/python" ] || run python3 -m venv "$VENV"
    # pip builds in $SRC, the long-lived git clone: setuptools reuses its build/ and never removes
    # from it, so a file deleted upstream would stay in the wheel after a git pull. The same for client/,
    # which the applications' installers install in their own environments.
    run rm -rf "$SRC/build" "$SRC/client/build"
    run "$VENV/bin/pip" install --quiet --disable-pip-version-check --upgrade "$SRC"
    run ln -sfn "$VENV/bin/voice-apps" /usr/local/bin/voice-apps
    note "the command line: sudo -u voice-apps voice-apps ... (as the voice-apps user)"
}

state_dir() {
    say "The database folder: $STATE (0700, voice-apps)"
    run install -d -m 700 -o voice-apps -g voice-apps "$STATE"
}

unit() {
    local file=$CODE/deploy/systemd/voice-apps.service
    say "The systemd unit: $UNIT"
    if [ ! -f "$file" ]; then
        note "would install $file (not there yet: the code is cloned first)"
    elif [ -f "$UNIT" ] && cmp -s "$file" "$UNIT"; then
        note "unchanged"
    else
        if [ -f "$UNIT" ]; then
            note "replaced by this version's; the old one is kept as $UNIT.old"
            note "(local changes belong in a drop-in: systemctl edit voice-apps)"
            run cp -p "$UNIT" "$UNIT.old"
        fi
        run install -m 644 "$file" "$UNIT"
    fi
}

service() {
    unit
    run systemctl daemon-reload
    run systemctl enable voice-apps
    run systemctl restart voice-apps
    if [ "$DRY_RUN" = 1 ]; then
        return
    fi
    local i
    for i in $(seq 1 30); do
        [ -S "$SOCKET" ] && break
        sleep 0.5
    done
    if [ ! -S "$SOCKET" ] || ! systemctl is-active --quiet voice-apps; then
        journalctl -u voice-apps -n 30 --no-pager || true
        die "voice-apps did not start (above: its last log lines; systemctl status voice-apps): Apache was not changed"
    fi
    note "running, listening on $SOCKET"
}

setup_code() {
    say "CUCM's settings, shared by the applications"
    if [ "$DRY_RUN" = 1 ]; then
        note "would run: runuser -u voice-apps -- $VENV/bin/voice-apps setup-code --if-needed"
    else
        (cd / && runuser -u voice-apps -- "$VENV/bin/voice-apps" setup-code --if-needed) || die "no setup code (see above)"
    fi
}

# ----- 5. Apache ----------------------------------------------------------------

# place FILE DEST [DEFAULT]: deploy/apache/FILE for $HOST and $SITE at DEST; a different DEST is replaced only if the
# admin says so (DEFAULT, y or n: the answer without a terminal; n if not given). What it wrote: PLACED (take_back).
place() {
    local file=$CODE/deploy/apache/$1 dest=$2 default=${3:-n} new
    new=$TMP/$(basename "$dest")
    if [ ! -f "$file" ]; then
        note "would write $dest (not there yet: the code is cloned first)"
        return
    fi
    # $HOST and $SITE: checked by valid_host, safe here. The host is held as a newline (no line has
    # one) while the sites' name is written: the example host holds that name.
    sed -e "s/$EXAMPLE_HOST_RE/\n/g" -e "s/$EXAMPLE_SITE_RE/$SITE/g" -e "s/\n/$HOST/g" "$file" > "$new"
    if [ ! -e "$dest" ]; then
        note "$dest: written"
        run install -m 644 "$new" "$dest"
        PLACED+=("new $dest")
    elif cmp -s "$new" "$dest"; then
        note "$dest: unchanged"
    else
        note "$dest differs from voice-apps' version:"
        diff -u "$dest" "$new" | sed 's/^/      /' | head -n 80 || true
        if ask "Replace $dest (kept as $dest.bak)?" "$default"; then
            run cp -p "$dest" "$dest.bak"
            run install -m 644 "$new" "$dest"
            PLACED+=("bak $dest")
        else
            note "$dest: kept as it is"
        fi
    fi
}

apache() {
    say "Apache: the host's sites, https://$HOST/ (the login page; http://$HOST/ sends browsers there)"
    run a2enmod -q "${MODULES[@]}"
    run install -d -m 755 "$APACHE/$SITE.d" "$APACHE/$SITE-ssl.d"
    note "each application adds its own snippets to $APACHE/$SITE.d/ and $APACHE/$SITE-ssl.d/"
    PLACED=()
    place svc.conf "$APACHE/sites-available/$SITE.conf"
    place voice-apps.conf "$APACHE/$SITE.d/voice-apps.conf" y
    place svc-ssl.conf "$APACHE/sites-available/$SITE-ssl.conf"
    place voice-apps-ssl.conf "$APACHE/$SITE-ssl.d/voice-apps-ssl.conf" y
    if id -nG www-data 2>/dev/null | tr ' ' '\n' | grep -x voice-apps >/dev/null; then
        note "www-data is in the voice-apps group (it opens the service's socket)"
    else
        run usermod -aG voice-apps www-data
    fi

    local others enable=1 host_re site
    host_re=$(printf '%s' "$HOST" | sed 's/\./\\./g')
    others=$(grep -lisE "^[[:space:]]*Server(Name|Alias)[[:space:]]+(.*[[:space:]])?$host_re([[:space:]:]|\$)" \
             "$APACHE"/sites-enabled/* 2>/dev/null | grep -vE "/$SITE(-ssl)?\\.conf\$" || true)
    if [ -n "$others" ]; then
        warn "another enabled site already answers for $HOST: ${others//$'\n'/ }"
        note "add the RequestHeader and IncludeOptional lines of $SITE.conf and $SITE-ssl.conf to it instead"
        ask "Enable the sites $SITE and $SITE-ssl all the same?" n || enable=0
    fi
    if [ -e "$APACHE/sites-enabled/000-default.conf" ] &&
        [ "$HOST" = "$(hostname -f 2>/dev/null | tr '[:upper:]' '[:lower:]')" ]; then
        warn "Debian's 000-default site answers first for this machine's own name ($HOST): browsers would get its page"
        if ask "Disable 000-default (if nothing else uses it)?" n; then
            run a2dissite -q 000-default
            PLACED+=("off 000-default")
        fi
    fi
    if [ "$enable" = 1 ]; then
        for site in "$SITE" "$SITE-ssl"; do
            [ -e "$APACHE/sites-enabled/$site.conf" ] || PLACED+=("on $site")
        done
        run a2ensite -q "$SITE" "$SITE-ssl"
    fi
    if ! run apache2ctl configtest; then
        # Never leave Apache a configuration it refuses: it would not start again at the next reboot, and
        # every application stops with it, the phones' directories included.
        [ ${#PLACED[@]} -gt 0 ] ||
            die "Apache refuses its configuration (above; not voice-apps' files: unchanged): apache2 was not restarted"
        take_back
        run apache2ctl configtest || true
        die "Apache refused voice-apps' files (above): they were taken back, apache2 was not restarted"
    fi
    run systemctl restart apache2   # a restart, not a reload: modules, or www-data's group, may be new
    certificate
}

# take_back: Apache refused what apache() wrote. The last change first: a site enabled is disabled before its
# file goes, 000-default is enabled again; each file replaced comes back from its .bak, each new one is removed.
take_back() {
    local i what name
    for ((i = ${#PLACED[@]} - 1; i >= 0; i--)); do
        what=${PLACED[i]%% *}
        name=${PLACED[i]#* }
        case $what in
            bak) run mv -f "$name.bak" "$name" ;;
            new) run rm -f "$name" ;;
            on) run a2dissite -q "$name" || true ;;
            off) run a2ensite -q "$name" || true ;;
        esac
        note "$name: taken back"
    done
    PLACED=()
}

certificate() {
    local site=$APACHE/sites-available/$SITE-ssl.conf cert
    [ -f "$site" ] || return 0
    cert=$(sed -n 's/^[[:space:]]*SSLCertificateFile[[:space:]]\{1,\}//p' "$site" | head -n 1 || true)
    [ -n "$cert" ] || return 0
    if [ "$cert" = /etc/ssl/certs/ssl-cert-snakeoil.pem ]; then
        warn "the host's HTTPS site uses Debian's self-signed certificate: browsers warn (accept it for the setup), then"
        note "replace SSLCertificateFile and SSLCertificateKeyFile in $site with a certificate for $HOST signed by"
        note "a CA the admins' browsers trust"
    fi
    if [ -r "$cert" ] && command -v openssl >/dev/null 2>&1; then
        openssl x509 -in "$cert" -noout -subject -enddate 2>/dev/null | sed 's/^/    certificate: /' || true
        openssl x509 -in "$cert" -noout -checkhost "$HOST" 2>/dev/null | sed 's/^/    /' || true
    fi
}

# ----- 6. CUCM's images, the applications' private sockets and the page -----------------

page() {
    say "CUCM's images ($PAGE/cucm), the applications' private sockets, and the page shown while the service is down"
    if [ "$DRY_RUN" = 1 ]; then
        if command -v python3 >/dev/null 2>&1 && [ -f "$CODE/bin/voice-apps-update" ]; then
            python3 "$CODE/bin/voice-apps-update" --check --apps "$APPS" --page "$PAGE" --settings "$SETTINGS" || true
        fi
        note "would run: $COMMAND --images"
    elif ! "$COMMAND" --images; then
        warn "CUCM's images are not all there (above): the pages show the ones that are"
        note "$COMMAND --images fetches them all again; each application's installer fetches the missing ones"
    fi
}

# ----- 7. what installs the applications -----------------------------------------------

# The owners of the repositories the applications come from: the administrator's file, on the server only (no
# page changes it), hence never overwritten.
owners() {
    if [ -e "$OWNERS" ]; then
        note "$OWNERS: kept (whose repositories the applications may come from)"
        return
    fi
    {
        printf '# Whose GitHub repositories voice-apps-install (Software Upgrades > Install/Upgrade) installs from:\n'
        printf '# "example" is for https://github.com/example/voice-... What it installs runs as root on this server:\n'
        printf '# name only the accounts you trust, and remove one that is renamed or deleted (anybody can then take\n'
        printf '# its name). deploy/install.sh writes this file when it is not there, and never changes it.\n'
        printf 'owners = ["darkponay"]\n'
    } > "$TMP/install.toml"
    note "$OWNERS: written"
    run install -m 644 "$TMP/install.toml" "$OWNERS"
}

# voice-apps-install: a file of its own, not a link into $SRC, which it replaces when it upgrades voice-apps. The
# pages ask it through its socket, which is their off switch: enabled the first time, then left as it is found.
installer() {
    local units=$CODE/deploy/systemd socket=voice-apps-install.socket was=same
    say "What installs the applications: $INSTALLER"
    run install -m 755 "$CODE/bin/voice-apps-install" "$INSTALLER"
    run install -d -m 750 -o root -g voice-apps "$INSTALLS"
    run install -d -m 700 "$BACKUPS"   # copies of the databases are in it: root's alone
    owners
    run install -m 644 "$units/voice-apps-install@.service" "$SYSTEMD/voice-apps-install@.service"
    if [ ! -e "$SYSTEMD/$socket" ]; then
        was=missing
    elif ! cmp -s "$units/$socket" "$SYSTEMD/$socket"; then
        was=different
    fi
    [ "$was" = same ] || run install -m 644 "$units/$socket" "$SYSTEMD/$socket"
    run systemctl daemon-reload
    if [ "$was" = missing ]; then
        run systemctl enable --now "$socket"
        note "the pages can install applications (to turn that off: systemctl disable --now $socket)"
    elif ! systemctl is-enabled --quiet "$socket"; then
        note "$socket is disabled: the pages install nothing, and this script leaves it so (to turn it"
        note "on again: systemctl enable --now $socket)"
    elif [ "$was" = different ]; then
        run systemctl restart "$socket"   # an installation in progress goes on, in a unit of its own
    fi
    note "on this server's command line, as root: voice-apps-install https://github.com/<owner>/voice-..."
}

main() {
    check_system
    old_names
    find_code
    find_host
    backends
    markers
    packages
    copy_code
    CODE=$SRC
    [ "$DRY_RUN" = 1 ] && [ "$FROM" = copy ] && CODE=$CHECKOUT   # not copied: read from the checkout
    command_link
    folders
    publisher
    settings_file
    system_user
    python_env
    state_dir
    page        # the private sockets' folders: before the service, which cannot see a /run/voice-apps.d made after it
    service     # before Apache: if it does not start, what Apache served stays
    apache
    installer
    setup_code
    say "Done"
    note "Next: open https://$HOST/, finish the setup if it is not done yet, then install the applications you want in"
    note "Voice Apps Administration, Software Upgrades > Install/Upgrade: it asks for the link of each one's repository"
    note "(docs/setup.md, \"The applications\")"
}

main
