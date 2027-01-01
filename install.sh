#!/usr/bin/env bash
# Complete installation on Ubuntu 24.04. Fill in .env, then: sudo bash install.sh
# Safe to run again: it builds a new release beside the running one and switches only when everything is ready.
set -Eeuo pipefail

NODE_VERSION=22.15.0
APP=/opt/hw-warehouse
CONF=/etc/hw-warehouse
SITE=/etc/nginx/sites-available/hw-warehouse
WORK=""
RELEASE=""

say() { printf '\n==> %s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die() { printf '\nFAILED: %s\n' "$*" >&2; exit 1; }
# shellcheck disable=SC2329  # called by the EXIT trap
cleanup() {
    [ -z "$WORK" ] || rm -rf "$WORK"
    rm -f "$CONF/app.env.new"
    if [ -n "$RELEASE" ] && [ "$(readlink -f "$APP/current")" != "$RELEASE" ]; then rm -rf "$RELEASE"; fi
}

# Value of a key in .env, without quotes. The file is read, never executed.
setting() {
    local value
    value=$(tr -d '\r' < .env | sed -n "s/^$1=//p" | tail -n 1)
    case $value in
        \'*\' | \"*\") value=${value:1:${#value}-2} ;;
    esac
    printf '%s' "${value:-${2-}}"
}

# Run an application command from a release, as the service user. usage: cli RELEASE ENV_FILE COMMAND...
cli() {
    local release=$1 env_file=$2
    shift 2
    systemd-run --quiet --pipe --wait --collect -p User=hwapp -p EnvironmentFile="$env_file" \
        -p WorkingDirectory="$release/backend" "$release/venv/bin/python" -m app.cli "$@"
}

read_settings() {
    [ -f .env ] || die ".env is missing. Run: cp .env.example .env   then fill it in."
    chmod 600 .env
    DOMAIN=$(setting DOMAIN)
    PORT=$(setting APP_PORT 8000)
    [[ $DOMAIN =~ ^[A-Za-z0-9.-]+$ && $DOMAIN != *example.com ]] || die "Set DOMAIN in .env to this server's name or IP address."
    [[ $PORT =~ ^[0-9]+$ ]] || die "APP_PORT in .env must be a number."
    [[ $(setting DB_HOST) != *example.com ]] || die "Set DB_HOST in .env."
    [ "$(setting DB_PASSWORD)" != change-me ] || die "Set DB_PASSWORD in .env."
    local key
    for key in DB_HOST DB_NAME DB_USER DB_PASSWORD; do
        [ -n "$(setting "$key")" ] || die "Set $key in .env."
    done
}

install_packages() {
    say "Installing system packages"
    export DEBIAN_FRONTEND=noninteractive
    local packages=(python3-venv nginx curl ca-certificates openssl xz-utils)
    [ -z "$(setting LETSENCRYPT_EMAIL)" ] || packages+=(certbot)
    if dpkg -s "${packages[@]}" >/dev/null 2>&1; then
        echo "Already installed."
    else
        apt-get -o DPkg::Lock::Timeout=300 update -q
        apt-get -o DPkg::Lock::Timeout=300 install -y -q "${packages[@]}"
    fi
    id hwapp >/dev/null 2>&1 || useradd --system --home-dir "$APP" --shell /usr/sbin/nologin hwapp
}

install_node() {
    NODE=$APP/node-$NODE_VERSION
    [ ! -x "$NODE/bin/node" ] || return 0
    say "Downloading Node.js $NODE_VERSION (used only to build the pages)"
    local arch name
    case $(uname -m) in
        x86_64) arch=x64 ;;
        aarch64) arch=arm64 ;;
        *) die "Unsupported processor: $(uname -m)" ;;
    esac
    name=node-v$NODE_VERSION-linux-$arch.tar.xz
    curl -fsSL --retry 3 -o "$WORK/$name" "https://nodejs.org/dist/v$NODE_VERSION/$name"
    curl -fsSL --retry 3 -o "$WORK/SHASUMS256.txt" "https://nodejs.org/dist/v$NODE_VERSION/SHASUMS256.txt"
    (cd "$WORK" && grep " $name\$" SHASUMS256.txt | sha256sum -c -) || die "The Node.js download is damaged."
    mkdir -p "$NODE.tmp"
    tar -xJf "$WORK/$name" -C "$NODE.tmp" --strip-components=1 --no-same-owner
    mv -T "$NODE.tmp" "$NODE"
}

build_release() {
    RELEASE=$APP/releases/$(date +%Y%m%d-%H%M%S)
    say "Building the pages"
    mkdir -p "$WORK/frontend"
    tar -C frontend --exclude=./node_modules --exclude=./dist -cf - . | tar -C "$WORK/frontend" --no-same-owner -xf -
    chown -R hwapp "$WORK/frontend"
    chmod 755 "$WORK"
    # shellcheck disable=SC2016
    runuser -u hwapp -- env HOME="$WORK/frontend" PATH="$NODE/bin:$PATH" \
        sh -c 'cd "$1" && npm ci --no-audit --no-fund && npm run build' build "$WORK/frontend"

    say "Installing the server"
    mkdir -p "$RELEASE/backend" "$RELEASE/frontend"
    cp -R backend/app backend/requirements.txt "$RELEASE/backend/"
    find "$RELEASE/backend" -name __pycache__ -type d -prune -exec rm -rf {} +
    cp -R "$WORK/frontend/dist" "$RELEASE/frontend/"
    python3 -m venv "$RELEASE/venv"
    "$RELEASE/venv/bin/pip" install --quiet --disable-pip-version-check -r "$RELEASE/backend/requirements.txt"
    chown -R root:hwapp "$RELEASE"
    chmod -R u=rwX,g=rX,o= "$RELEASE"
    # Catches broken code here, while the running version is still untouched.
    # shellcheck disable=SC2016
    runuser -u hwapp -- env PYTHONDONTWRITEBYTECODE=1 sh -c 'cd "$1/backend" && ../venv/bin/python -c "import app.main"' check "$RELEASE" ||
        die "The new version is broken (see above). The running version was not touched."
}

prepare_database() {
    mkdir -p "$CONF"
    (umask 077; tr -d '\r' < .env | grep -Ev '^(DB_ADMIN_|ADMIN_USER|DOMAIN|LETSENCRYPT_|SSL_)' > "$CONF/app.env.new")
    if [ -n "$(setting DB_ADMIN_USER)" ] && [ -n "$(setting DB_ADMIN_PASSWORD)" ]; then
        say "Creating the database user and schema"
        (umask 077; tr -d '\r' < .env | grep -E '^DB_' > "$WORK/setup.env")
        cli "$RELEASE" "$WORK/setup.env" setup-db || die "Could not prepare the database. Check the DB_ settings in .env."
        sed -i "s/^DB_ADMIN_PASSWORD=.*/DB_ADMIN_PASSWORD=''/" .env
        echo "The superuser password was cleared from .env."
    fi
    say "Checking the database"
    cli "$RELEASE" "$CONF/app.env.new" check-db || die "The database cannot be used. Check the DB_ settings in .env."
    if [ -n "$(setting AD_SERVER)" ]; then
        say "Checking Active Directory"
        cli "$RELEASE" "$CONF/app.env.new" check-ad || die "Active Directory cannot be used. Check the AD_ settings in .env."
    fi
    cli "$RELEASE" "$CONF/app.env.new" migrate || die "Updating the tables failed; they were left as they were."
}

healthy() {
    local _
    for _ in $(seq 30); do
        ! curl -fsS -m 5 -o /dev/null "http://127.0.0.1:$1/health" 2>/dev/null || return 0
        sleep 1
    done
    return 1
}

point_to() { ln -sfn "$1" "$APP/current.new" && mv -T "$APP/current.new" "$APP/current"; }

start_release() {
    say "Starting the new version"
    local previous=""
    [ ! -L "$APP/current" ] || previous=$(readlink -f "$APP/current")
    [ ! -f "$CONF/app.env" ] || cp -p "$CONF/app.env" "$CONF/app.env.previous"
    mv "$CONF/app.env.new" "$CONF/app.env"
    point_to "$RELEASE"
    install -m 644 deploy/hw-warehouse.service /etc/systemd/system/hw-warehouse.service
    systemctl daemon-reload
    systemctl enable --quiet hw-warehouse
    systemctl restart hw-warehouse || true
    if healthy "$PORT"; then return 0; fi

    journalctl -u hw-warehouse -n 30 --no-pager >&2 || true
    if [ -n "$previous" ] && [ -d "$previous" ] && [ -f "$CONF/app.env.previous" ]; then
        point_to "$previous"
        mv "$CONF/app.env.previous" "$CONF/app.env"
        systemctl restart hw-warehouse || true
        rm -rf "$RELEASE"
        healthy "$(sed -n 's/^APP_PORT=//p' "$CONF/app.env" | tail -n 1 | grep . || echo 8000)" ||
            die "The new version did not start, and the previous one is not answering either. See: journalctl -u hw-warehouse -n 50"
        die "The new version did not start. The previous version is running again."
    fi
    systemctl disable --now --quiet hw-warehouse || true
    die "The application did not start. The reason is in the log above."
}

use_certificate() {
    ln -sfn "$1" "$CONF/tls/cert.pem"
    ln -sfn "$2" "$CONF/tls/key.pem"
}

self_signed() {
    local base=$CONF/tls/self-signed-$DOMAIN name=DNS
    [[ ! $DOMAIN =~ ^[0-9.]+$ ]] || name=IP
    if ! openssl x509 -checkend 2592000 -noout -in "$base.crt" >/dev/null 2>&1; then
        (umask 077; openssl req -x509 -newkey rsa:2048 -nodes -days 825 -subj "/CN=$DOMAIN" \
            -addext "subjectAltName=$name:$DOMAIN" -keyout "$base.key" -out "$base.crt" 2>/dev/null)
    fi
    use_certificate "$base.crt" "$base.key"
}

reload_nginx() {
    [ ! -f "$SITE" ] || cp -p "$SITE" "$WORK/site.previous"
    sed -e "s/__DOMAIN__/$DOMAIN/g" -e "s/__PORT__/$PORT/g" deploy/nginx.conf > "$SITE"
    ln -sfn "$SITE" /etc/nginx/sites-enabled/hw-warehouse
    if ! nginx -t -q; then
        if [ -f "$WORK/site.previous" ]; then cp -p "$WORK/site.previous" "$SITE"; else rm -f "$SITE" /etc/nginx/sites-enabled/hw-warehouse; fi
        die "nginx refused the configuration (see above). The previous one was put back."
    fi
    systemctl enable --quiet nginx
    systemctl reload-or-restart nginx
}

setup_https() {
    say "Setting up HTTPS for $DOMAIN"
    mkdir -p "$CONF/tls" /var/www/hw-warehouse
    local cert key email live=/etc/letsencrypt/live/$DOMAIN
    cert=$(setting SSL_CERT)
    key=$(setting SSL_KEY)
    email=$(setting LETSENCRYPT_EMAIL)
    if [ -n "$cert" ] || [ -n "$key" ]; then
        [ -f "$cert" ] && [ -f "$key" ] || die "SSL_CERT or SSL_KEY in .env does not point to a file."
        use_certificate "$cert" "$key"
    elif [ -n "$email" ] && [ -f "$live/fullchain.pem" ]; then
        use_certificate "$live/fullchain.pem" "$live/privkey.pem"
    else
        self_signed
    fi
    reload_nginx
    if command -v ufw >/dev/null && [[ $(ufw status) == *'Status: active'* ]]; then ufw allow 'Nginx Full' >/dev/null; fi

    if [ -z "$cert" ] && [ -n "$email" ] && [ ! -f "$live/fullchain.pem" ]; then
        # nginx is already answering on port 80, which is how Let's Encrypt checks the domain.
        if certbot certonly --webroot -w /var/www/hw-warehouse -d "$DOMAIN" --cert-name "$DOMAIN" -m "$email" \
            --agree-tos --non-interactive --deploy-hook "systemctl reload nginx"; then
            use_certificate "$live/fullchain.pem" "$live/privkey.pem"
            systemctl reload nginx
        else
            warn "Let's Encrypt did not issue a certificate, so a self-signed one is in use. $DOMAIN must point to this server and port 80 must be open to the internet. Then run install.sh again."
        fi
    fi
}

remove_old_releases() {
    local current old
    current=$(readlink -f "$APP/current")
    find "$APP/releases" -mindepth 1 -maxdepth 1 -type d | sort -r | tail -n +4 | while read -r old; do
        [ "$old" = "$current" ] || rm -rf "$old"
    done
}

main() {
    [ "$(id -u)" = 0 ] || die "Run with sudo: sudo bash install.sh"
    command -v apt-get >/dev/null && [ -d /run/systemd/system ] || die "This installer is for Ubuntu 24.04."
    cd "$(dirname "$(readlink -f "$0")")"
    exec 9> /run/lock/hw-warehouse-install
    flock -n 9 || die "Another installation is running."
    trap cleanup EXIT
    trap 'printf "\nFAILED at line %s. Fix the problem above and run install.sh again.\n" "$LINENO" >&2' ERR
    WORK=$(mktemp -d /var/tmp/hw-install.XXXXXX)

    read_settings
    install_packages
    mkdir -p "$APP/releases"
    install_node
    build_release
    prepare_database
    start_release
    setup_https
    remove_old_releases

    local admin
    admin=$(setting ADMIN_USER)
    if [ -n "$admin" ]; then cli "$RELEASE" "$CONF/app.env" create-admin --first-only -- "$admin"; fi
    say "Done: https://$DOMAIN"
}

# Everything is in functions so that replacing this file during an update cannot affect a run in progress.
main "$@"
exit
