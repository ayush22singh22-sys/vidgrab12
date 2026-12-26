"""Compiles VidGrab.exe.  python launcher.py OUTPUT"""
import subprocess
import sys
import tempfile
from pathlib import Path

here = Path(__file__).resolve().parent
with tempfile.TemporaryDirectory() as tmp:
    res = Path(tmp) / 'launcher.o'
    subprocess.run(['x86_64-w64-mingw32-windres', '-I', str(here), '-I', str(here.parent),
                    str(here / 'launcher.rc'), str(res)], check=True, cwd=here.parent)
    subprocess.run(['x86_64-w64-mingw32-gcc', '-Os', '-s', '-municode', '-mwindows', '-Wall',
                    str(here / 'launcher.c'), str(res), '-o', sys.argv[1], '-lshlwapi', '-lshell32'],
                   check=True)
