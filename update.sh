#!/usr/bin/env bash
# Update this server: get the newest version from GitHub and install it. Usage: sudo bash update.sh
# If the new version does not start, install.sh puts the previous one back.
set -euo pipefail

main() {
    [ "$(id -u)" = 0 ] || { echo "Run with sudo: sudo bash update.sh" >&2; exit 1; }
    cd "$(dirname "$(readlink -f "$0")")"
    if [ -d .git ]; then
        local owner before after key
        owner=$(stat -c %U .git)
        # As the folder's owner, who has the access key to the repository.
        before=$(sudo -H -u "$owner" git rev-parse HEAD)
        sudo -H -u "$owner" git pull --ff-only
        after=$(sudo -H -u "$owner" git rev-parse HEAD)
        if [ "$before" = "$after" ]; then
            echo "No newer version on GitHub. Reinstalling the current one with the settings in .env."
        else
            sudo -H -u "$owner" git --no-pager log --oneline "$before..$after"
        fi
    else
        echo "This folder is not a git clone. Installing the files as they are."
    fi
    if [ -f .env ]; then
        while read -r key; do
            grep -q "^$key=" .env || echo "Note: new setting $key is not in .env, its default is used. See .env.example."
        done < <(sed -n 's/^\([A-Z_]*\)=.*/\1/p' .env.example)
    fi
    exec bash install.sh
}

main "$@"
exit
