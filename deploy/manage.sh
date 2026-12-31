#!/usr/bin/env bash
# Server commands with the service's own settings, for example: sudo bash deploy/manage.sh check-db
set -euo pipefail
exec systemd-run --quiet --pipe --wait --collect -p User=hwapp -p EnvironmentFile=/etc/hw-warehouse/app.env \
    -p WorkingDirectory=/opt/hw-warehouse/current/backend /opt/hw-warehouse/current/venv/bin/python -m app.cli "$@"
