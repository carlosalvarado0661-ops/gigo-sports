#!/bin/bash
# Optional Linux/macOS helper for local use only. On Windows, follow README.md.
python manage.py migrate
python manage.py runserver
