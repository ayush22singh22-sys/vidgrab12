"""
Checks an installed VidGrab on Windows, using the Python that came with it.
Usage:  runtime\\python.exe smoke_installed.py INSTALL_DIR SCREENSHOT
"""
import functools
import http.server
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

install, picture = Path(sys.argv[1]), sys.argv[2]
sys.path.insert(0, str(install / 'app'))
import downloader as dl  # noqa: E402
import ui  # noqa: E402

for tool, flag in (('ffmpeg', '-version'), ('ffprobe', '-version'), ('deno', '--version')):
    path = dl.find_tool(tool)
    assert path and Path(path).is_relative_to(install), f'{tool} is not bundled: {path}'
    print(subprocess.run([path, flag], capture_output=True, text=True, check=True).stdout.splitlines()[0])

import yt_dlp  # noqa: E402
import yt_dlp_ejs  # noqa: E402,F401
print('yt-dlp', yt_dlp.version.__version__)

site = tempfile.mkdtemp()
subprocess.run([dl.find_tool('ffmpeg'), '-v', 'error', '-f', 'lavfi', '-i', 'testsrc=s=640x360:d=2',
                '-f', 'lavfi', '-i', 'sine=d=2', '-pix_fmt', 'yuv420p', '-c:v', 'libx264', '-c:a', 'aac',
                '-shortest', '-f', 'dash', 'clip.mpd'], cwd=site, check=True)
server = http.server.ThreadingHTTPServer(
    ('127.0.0.1', 0), functools.partial(http.server.SimpleHTTPRequestHandler, directory=site))
threading.Thread(target=server.serve_forever, daemon=True).start()

app = ui.create_app()
window = ui.Window()
window.settings.values['folder'] = tempfile.mkdtemp()
window.show()
for mode in (0, 1):
    window.format.select(mode)
    window.edit.setPlainText(f'http://127.0.0.1:{server.server_port}/clip.mpd')
    window.start()
end = time.time() + 90
while time.time() < end and any(r.job.active for r in window.rows):
    app.processEvents()
    time.sleep(.02)
app.processEvents()
window.grab().save(picture)
for row in window.rows:
    print(row.status.full, row.files)
ok = sorted(Path(f).suffix for r in window.rows for f in r.files) == ['.mp3', '.mp4']
print('OK' if ok else 'FAILED')
sys.stdout.flush()
os._exit(0 if ok else 1)
