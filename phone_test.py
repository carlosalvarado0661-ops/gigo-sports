"""Try GIGO Sports on a phone, with its own fresh demo database.

    .\\djangovenv\\Scripts\\python.exe phone_test.py

Use your home Wi-Fi or your phone's own hotspot, never a shared network: while
this runs, anyone on the same network can open the app. Your normal database
is not used. Press Ctrl+C to stop.
"""
import os
import socket
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
PORT = '8080'
ENV = {**os.environ, 'DJANGO_DB': 'phone_test.sqlite3', 'DJANGO_DEBUG': '0', 'DJANGO_COOKIE_PREFIX': 'phonetest_'}


def my_address():
    """This PC's address on the network. Nothing is sent."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(('10.255.255.255', 1))
            return s.getsockname()[0]
        except OSError:
            return '127.0.0.1'


def manage(*args):
    return subprocess.run([sys.executable, 'manage.py', *args], cwd=BASE, env=ENV, check=True)


def main():
    only_here = '--only-this-pc' in sys.argv
    address = '127.0.0.1' if only_here else my_address()
    if not only_here:
        print('Anyone on this network will be able to open the app while this runs.')
        if input('Is this your home Wi-Fi or your own hotspot? Type yes to start: ').strip().lower() != 'yes':
            print('Nothing was started.')
            return
    manage('migrate', '-v', '0')
    manage('seed_demo', '--reset')
    # The demo password is written in the README, so the site admin cannot log in here.
    manage('shell', '-v', '0', '-c', "from django.contrib.auth import get_user_model as g; "
                                     "g().objects.filter(is_superuser=True).update(is_active=False)")
    ENV['DJANGO_EXTRA_HOSTS'] = address
    print(f'\n  On your phone open:  http://{address}:{PORT}/'
          f'\n  On this PC open:     http://{address}:{PORT}/  (not 127.0.0.1, which is your normal copy)\n\n'
          '  If Windows Firewall asks, allow Python on private networks. Press Ctrl+C here to stop.\n', flush=True)
    try:
        manage('runserver', f'{"127.0.0.1" if only_here else "0.0.0.0"}:{PORT}', '--noreload', '--insecure')
    except KeyboardInterrupt:
        print('Stopped.')


if __name__ == '__main__':
    main()
