"""
Builds dist/VidGrab-Setup.exe on Linux (GitHub Actions does this for every release).

Needs makensis and, unless installer/VidGrab.exe already exists, x86_64-w64-mingw32-gcc.
The installer carries everything: Python, the interface, yt-dlp, FFmpeg and Deno.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = Path(os.environ.get('VIDGRAB_BUILD', ROOT / 'build'))
STAGE = WORK / 'stage'
CACHE = WORK / 'cache'
OUTPUT = Path(os.environ.get('VIDGRAB_OUTPUT', ROOT / 'dist' / 'VidGrab-Setup.exe'))

PYTHON_URL = ('https://github.com/astral-sh/python-build-standalone/releases/download/20261215/'
              'cpython-3.13.18+20261215-x86_64-pc-windows-msvc-install_only_stripped.tar.gz')
DENO_URL = ('https://github.com/denoland/deno/releases/download/v2.9.10/'
            'deno-x86_64-pc-windows-msvc.zip')
FFMPEG_URL = ('https://github.com/yt-dlp/FFmpeg-Builds/releases/download/latest/'
              'ffmpeg-master-latest-win64-gpl-shared.zip')

APP_FILES = ['app.py', 'ui.py', 'downloader.py', 'engine.py', 'vidgrab.ico', 'requirements.txt']
QT_KEEP = {'QtCore', 'QtGui', 'QtWidgets', 'QtSvg'}
QT_PLUGINS = {'platforms', 'imageformats', 'styles', 'iconengines'}


def fetch(url: str, checksum_url: str) -> Path:
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / url.rsplit('/', 1)[1]
    if not path.exists():
        print('Downloading', path.name, flush=True)
        tmp = path.with_suffix('.part')
        with urllib.request.urlopen(url) as resp, open(tmp, 'wb') as f:
            shutil.copyfileobj(resp, f, 1 << 20)
        tmp.rename(path)
    listing = urllib.request.urlopen(checksum_url).read().decode()
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    # Either "hash  file" lines, or PowerShell's "Hash : ..." block about a single file
    line = next((ln for ln in listing.splitlines() if digest in ln.lower()), '')
    if path.name not in line and not line.startswith('Hash'):
        path.unlink()
        sys.exit(f'Checksum of {path.name} does not match, stopping')
    return path


def remove(path: Path):
    shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)


def main():
    version = re.search(r"^VERSION = '(.+)'", (ROOT / 'ui.py').read_text(encoding='utf-8'), re.M)[1]
    shutil.rmtree(STAGE, ignore_errors=True)
    app, runtime = STAGE / 'app', STAGE / 'runtime'
    (app / 'bin').mkdir(parents=True)
    for name in APP_FILES:
        shutil.copy(ROOT / name, app / name)

    # Python
    with tarfile.open(fetch(PYTHON_URL, PYTHON_URL.rsplit('/', 1)[0] + '/SHA256SUMS')) as tar:
        tar.extractall(STAGE)
    (STAGE / 'python').rename(runtime)
    for name in ('include', 'libs', 'tcl', 'Scripts', 'Lib/test', 'Lib/idlelib', 'Lib/tkinter',
                 'Lib/turtledemo', 'Lib/ensurepip', 'Lib/lib2to3', 'DLLs/_tkinter.pyd'):
        remove(runtime / name)
    for pattern in ('DLLs/tcl*.dll', 'DLLs/tk*.dll', '**/*.pdb'):
        for path in runtime.glob(pattern):
            remove(path)

    # Packages, as Windows builds. pip stays: it installs yt-dlp updates.
    site = runtime / 'Lib' / 'site-packages'
    packages = WORK / 'packages'
    shutil.rmtree(packages, ignore_errors=True)
    subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', '--no-compile',
                    '--platform', 'win_amd64', '--python-version', '3.13', '--implementation', 'cp',
                    '--only-binary', ':all:', '--target', str(packages),
                    '-r', str(ROOT / 'requirements.txt')], check=True)
    remove(packages / 'bin')
    qt = packages / 'PySide6'
    for path in list(qt.iterdir()):
        stem = path.name.split('.')[0]
        if path.suffix == '.pyd':
            keep = stem in QT_KEEP
        elif re.match(r'Qt6.*\.dll$', path.name):
            keep = 'Qt' + stem[3:] in QT_KEEP
        elif path.suffix == '.dll':     # C++ runtime and the PySide bridge
            keep = re.match(r'(msvcp|vcruntime|concrt|pyside6\.abi3)', path.name, re.I)
        elif path.suffix == '.exe':
            keep = False
        elif path.is_dir():
            keep = path.name in ('plugins', 'support')
        else:
            keep = path.suffix == '.py'
        if not keep:
            remove(path)
    for path in (qt / 'plugins').iterdir():
        if path.name not in QT_PLUGINS:
            remove(path)
    shutil.copytree(packages, site, dirs_exist_ok=True)

    # Tools
    with zipfile.ZipFile(fetch(DENO_URL, DENO_URL + '.sha256sum')) as z:
        z.extract('deno.exe', app / 'bin')
    with zipfile.ZipFile(fetch(FFMPEG_URL, FFMPEG_URL.rsplit('/', 1)[0] + '/checksums.sha256')) as z:
        for name in z.namelist():
            base = name.rsplit('/', 1)[-1]
            if '/bin/' in name and base and base != 'ffplay.exe':
                (app / 'bin' / base).write_bytes(z.read(name))
            elif base == 'LICENSE.txt':
                (app / 'bin' / 'FFMPEG-LICENSE.txt').write_bytes(z.read(name))

    # Launcher
    launcher = ROOT / 'installer' / 'VidGrab.exe'
    if launcher.exists():
        shutil.copy(launcher, STAGE / 'VidGrab.exe')
    else:
        subprocess.run([sys.executable, str(ROOT / 'installer' / 'launcher.py'),
                        str(STAGE / 'VidGrab.exe')], check=True)

    size = sum(p.stat().st_size for p in STAGE.rglob('*') if p.is_file())
    print(f'Packing {size / 1e6:.0f} MB', flush=True)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([os.environ.get('MAKENSIS', 'makensis'), '-V2', f'-DVERSION={version}',
                    f'-DSTAGE={STAGE}', f'-DROOT={ROOT}', f'-DOUTPUT={OUTPUT}',
                    f'-DSIZE_KB={size // 1024}', str(ROOT / 'installer' / 'vidgrab.nsi')], check=True)
    print(json.dumps({'version': version, 'file': str(OUTPUT),
                      'mb': round(OUTPUT.stat().st_size / 1e6, 1)}))


if __name__ == '__main__':
    main()
