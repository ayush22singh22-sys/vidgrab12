"""
engine.py - keeps yt-dlp current without the user doing anything.

Sites change often, and an old yt-dlp is the usual reason downloads stop working.
A new version is installed into its own folder and used from the next start. The
running copy is never touched: upgrading it in place while VidGrab is open is what
used to break it with "No module named yt_dlp.utils...".
"""

import importlib
import importlib.metadata
import json
import logging
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

log = logging.getLogger('vidgrab')

CHECK_EVERY = 24 * 3600


def data_dir() -> Path:
    if sys.platform == 'win32':
        root = Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData' / 'Local')
    else:
        root = Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share')
    path = root / 'VidGrab'
    path.mkdir(parents=True, exist_ok=True)
    return path


def _root() -> Path:
    return data_dir() / 'engine'


def _state() -> dict:
    try:
        state = json.loads((_root() / 'state.json').read_text(encoding='utf-8'))
        return state if isinstance(state, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(**changes):
    _root().mkdir(parents=True, exist_ok=True)
    tmp = _root() / 'state.tmp'
    tmp.write_text(json.dumps({**_state(), **changes}), encoding='utf-8')
    os.replace(tmp, _root() / 'state.json')


def _key(version: str) -> tuple:
    return tuple(int(p) for p in version.split('.') if p.isdigit())


def installed_version() -> str:
    try:
        return importlib.metadata.version('yt-dlp')
    except importlib.metadata.PackageNotFoundError:
        return ''


def load():
    """Import yt-dlp, preferring a downloaded update over the copy VidGrab came with."""
    shipped = installed_version()
    version = _state().get('version') or ''
    folder = _root() / version
    if version and _key(version) >= _key(shipped) and (folder / 'yt_dlp').is_dir():
        sys.path.insert(0, str(folder))
        try:
            return importlib.import_module('yt_dlp')
        except Exception:
            log.exception('Update %s is broken, going back to %s', version, shipped)
            sys.path.remove(str(folder))
            for name in [m for m in sys.modules if m.split('.')[0].startswith('yt_dlp')]:
                del sys.modules[name]
            _save_state(version='')
    return importlib.import_module('yt_dlp')


def _python() -> str:
    # The installed app runs as VidGrab.exe, so sys.executable is not always Python itself
    if sys.platform == 'win32':
        for folder in (Path(sys.executable).parent, Path(sys.base_prefix)):
            if (folder / 'python.exe').is_file():
                return str(folder / 'python.exe')
    return sys.executable


def run_python(*args, timeout=600, env=None) -> subprocess.CompletedProcess:
    return subprocess.run([_python(), *args], stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, errors='replace', timeout=timeout, env=env,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def update(repair: bool = False) -> str:
    """
    Fetch the newest yt-dlp if there is one. Returns its version, or '' if up to date.
    With repair, fetch it even when the version matches, because the current copy is broken.
    """
    state = _state()
    if not repair and time.time() - state.get('checked', 0) < CHECK_EVERY:
        return ''
    with urllib.request.urlopen('https://pypi.org/pypi/yt-dlp/json', timeout=20) as resp:
        latest = json.load(resp)['info']['version']
    current = max(installed_version(), state.get('version') or '', key=_key)
    if not repair and _key(latest) <= _key(current):
        _save_state(checked=time.time())
        return ''

    target = _root() / latest
    staging = _root() / (latest + '.tmp')
    shutil.rmtree(staging, ignore_errors=True)
    shutil.rmtree(target, ignore_errors=True)
    done = run_python('-m', 'pip', 'install', '--disable-pip-version-check', '--no-input',
                      '--only-binary', ':all:', '--target', str(staging), f'yt-dlp[default]=={latest}')
    if done.returncode:
        shutil.rmtree(staging, ignore_errors=True)
        raise RuntimeError(f'pip failed: {done.stderr[-600:]}')
    test = run_python('-c', 'import sys; sys.path.insert(0, sys.argv[1]); import yt_dlp; '
                            'print(yt_dlp.__file__)', str(staging), timeout=120)
    if test.returncode or str(staging) not in test.stdout:
        shutil.rmtree(staging, ignore_errors=True)
        raise RuntimeError(f'The new version does not start: {test.stderr[-600:]}')
    os.replace(staging, target)
    _save_state(version=latest, checked=time.time())
    for old in _root().iterdir():
        if old.is_dir() and old.name not in (latest, state.get('version')):
            shutil.rmtree(old, ignore_errors=True)
    return latest
