"""app.py - starts VidGrab. When run from source, it installs what is missing first."""

import faulthandler
import logging
import logging.handlers
import os
import subprocess
import sys
import traceback
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import engine  # noqa: E402

LOG_FILE = engine.data_dir() / 'vidgrab.log'


def message(text: str):
    """A plain message box that works even when the interface toolkit does not."""
    if sys.platform == 'win32':
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text, 'VidGrab', 0x10)
    else:
        print(text, file=sys.stderr)


def install_requirements():
    """First run from source: install the packages, showing a small window meanwhile."""
    import threading
    import tkinter as tk
    outcome = []

    def work():
        try:
            done = engine.run_python('-m', 'pip', 'install', '--upgrade', '-r',
                                     str(APP_DIR / 'requirements.txt'), timeout=1800)
            outcome.append('' if done.returncode == 0 else done.stderr[-800:])
        except Exception as e:
            outcome.append(str(e))

    root = tk.Tk()
    root.title('VidGrab')
    root.configure(bg='#121314')
    root.resizable(False, False)
    tk.Label(root, text='Setting up VidGrab', bg='#121314', fg='#F2F1ED',
             font=('Segoe UI Semibold', 14)).pack(padx=48, pady=(32, 4))
    tk.Label(root, text='This happens once and takes a minute or two.', bg='#121314',
             fg='#9A9B9F', font=('Segoe UI', 10)).pack(padx=48, pady=(0, 32))
    threading.Thread(target=work, daemon=True).start()

    def poll():
        root.destroy() if outcome else root.after(200, poll)

    poll()
    root.mainloop()
    if not outcome:
        sys.exit(0)             # the window was closed
    if outcome[0]:
        raise RuntimeError('Setup failed. Check your internet connection and start VidGrab again.'
                           f'\n\n{outcome[0]}')


def main():
    handler = logging.handlers.RotatingFileHandler(LOG_FILE, maxBytes=500_000, backupCount=1,
                                                   encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    logging.getLogger('vidgrab').addHandler(handler)
    logging.getLogger('vidgrab').setLevel(logging.INFO)
    if sys.stderr is None:      # pythonw has no console
        sys.stderr = sys.stdout = open(os.devnull, 'w')
    faulthandler.enable(open(LOG_FILE.with_name('crash.log'), 'w'))

    try:
        import ui
        missing = not engine.installed_version()
    except ImportError:
        missing = True
    if missing:
        if os.environ.get('VIDGRAB_SETUP_DONE'):
            raise RuntimeError('VidGrab is incomplete. Please install it again.')
        install_requirements()
        subprocess.Popen([sys.executable, str(APP_DIR / 'app.py')],
                         env={**os.environ, 'VIDGRAB_SETUP_DONE': '1'})
        return 0
    return ui.run()


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as error:
        logging.getLogger('vidgrab').critical(traceback.format_exc())
        message(f'VidGrab could not start.\n\n{error}\n\nDetails: {LOG_FILE}')
        sys.exit(1)
