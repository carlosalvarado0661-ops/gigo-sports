"""Demo the clubs features on this PC, with a copy of your database plus a Dallas demo club.

    .\\djangovenv\\Scripts\\python.exe demo_clubs.py           # first run copies db.sqlite3
    .\\djangovenv\\Scripts\\python.exe demo_clubs.py --fresh   # start again from a new copy

Then open http://localhost:8001/ (localhost, so its cookies stay apart from your
normal copy at 127.0.0.1:8000). Your normal database is only read, to make the
copy; demo events go into demo-clubs.sqlite3 only. Demo accounts use the
password in the README. Only this PC can open it. Press Ctrl+C to stop.
"""
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
PORT = '8001'
DB = 'demo-clubs.sqlite3'
ENV = {**os.environ, 'DJANGO_DB': DB, 'DJANGO_COOKIE_PREFIX': 'democlubs_'}


def manage(*args):
    return subprocess.run([sys.executable, 'manage.py', *args], cwd=BASE, env=ENV, check=True)


def copy_database():
    """A consistent copy, even while the normal server is running."""
    target = BASE / DB
    target.unlink(missing_ok=True)
    with sqlite3.connect(BASE / 'db.sqlite3') as source, sqlite3.connect(target) as copy:
        source.backup(copy)


def main():
    if '--fresh' in sys.argv or not (BASE / DB).exists():
        copy_database()
        print(f'Copied db.sqlite3 to {DB}.')
    manage('migrate', '-v', '0')
    manage('demo_clubs')
    print(f'\n  Open http://localhost:{PORT}/ on this PC. Press Ctrl+C here to stop.\n', flush=True)
    try:
        manage('runserver', f'127.0.0.1:{PORT}', '--noreload')
    except KeyboardInterrupt:
        print('Stopped.')


if __name__ == '__main__':
    main()
