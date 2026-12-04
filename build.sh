#!/usr/bin/env bash
# Render runs this on every deploy (Build Command: ./build.sh). Stops at the first error,
# so a failed migration never leaves a half-updated site running the new code.
set -o errexit

pip install -r requirements.txt
python manage.py collectstatic --no-input
python manage.py migrate --no-input
python manage.py make_owner      # no-op unless GIGO_OWNER_EMAIL is set (see the README)
