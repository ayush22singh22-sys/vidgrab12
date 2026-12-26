"""Runs the real engine against a small local web server. Needs FFmpeg.  python -m pytest"""
import functools
import http.server
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import downloader as d  # noqa: E402


class Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.startswith('/slow.mp4'):
            self.send_response(200)
            self.send_header('Content-Type', 'video/mp4')
            self.send_header('Content-Length', '50000000')
            self.end_headers()
            try:
                for _ in range(500):
                    self.wfile.write(b'\0' * 100_000)
                    time.sleep(0.05)
            except OSError:
                pass
            return
        super().do_GET()


@pytest.fixture(scope='session')
def site(tmp_path_factory):
    root = tmp_path_factory.mktemp('site')
    src = ['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc=s=320x180:d=2',
           '-f', 'lavfi', '-i', 'sine=d=2']
    codecs = ['-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest']
    subprocess.run([*src, *codecs, 'clip.mp4'], cwd=root, check=True)
    subprocess.run([*src, *codecs, '-f', 'dash', 'dash.mpd'], cwd=root, check=True)
    server = http.server.ThreadingHTTPServer(
        ('127.0.0.1', 0), functools.partial(Handler, directory=str(root)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f'http://127.0.0.1:{server.server_port}'
    server.shutdown()


def streams(path):
    out = subprocess.run(['ffprobe', '-v', 'error', '-show_streams', '-of', 'json', str(path)],
                         capture_output=True, text=True, check=True).stdout
    return sorted(s['codec_type'] for s in json.loads(out)['streams'])


def leftovers(folder):
    return [p.name for p in Path(folder).iterdir() if p.name != d.RECORDS_FILE]


def test_video_then_duplicate_then_again(site, tmp_path):
    url = f'{site}/clip.mp4'
    r = d.DownloadTask(url, str(tmp_path)).run()
    assert r['status'] == 'done', r
    assert streams(r['files'][0]) == ['audio', 'video']
    assert not (tmp_path / d.WORK_DIR).exists()
    r2 = d.DownloadTask(url, str(tmp_path)).run()
    assert r2['status'] == 'skipped' and r2['files'] == r['files']
    r3 = d.DownloadTask(url, str(tmp_path), force=True).run()
    assert r3['status'] == 'done' and r3['files'] == r['files']
    Path(r['files'][0]).unlink()
    assert d.DownloadTask(url, str(tmp_path)).run()['status'] == 'done'


def test_mp3_beside_video(site, tmp_path):
    url = f'{site}/clip.mp4'
    video = d.DownloadTask(url, str(tmp_path)).run()['files'][0]
    seen = []
    r = d.DownloadTask(url, str(tmp_path), mode=d.MODE_AUDIO, quality='192 kbps',
                       on_progress=lambda s, *a: seen.append(s)).run()
    assert r['status'] == 'done', r
    assert r['files'][0].endswith('.mp3') and Path(r['files'][0]).parent == Path(video).parent
    assert Path(video).exists() and 'converting' in seen


def test_merge_progress_moves_forward_only(site, tmp_path):
    seen = []
    r = d.DownloadTask(f'{site}/dash.mpd', str(tmp_path),
                       on_progress=lambda s, p, *a: seen.append((s, p))).run()
    assert r['status'] == 'done', r
    assert streams(r['files'][0]) == ['audio', 'video']
    values = [p for s, p in seen if s == 'downloading']
    assert values == sorted(values) and ('merging', 100) in seen


def test_flat_folder_keeps_both_files(site, tmp_path):
    a = d.DownloadTask(f'{site}/clip.mp4', str(tmp_path), separate_folders=False).run()
    b = d.DownloadTask(f'{site}/clip.mp4?v=2', str(tmp_path), separate_folders=False).run()
    assert a['files'] != b['files']
    assert all(Path(r['files'][0]).parent == tmp_path for r in (a, b))


def test_cancel_leaves_nothing(site, tmp_path):
    task = d.DownloadTask(f'{site}/slow.mp4', str(tmp_path))
    out = {}
    thread = threading.Thread(target=lambda: out.update(task.run()))
    thread.start()
    time.sleep(2.5)
    task.cancel()
    thread.join(10)
    assert out['status'] == 'cancelled'
    assert leftovers(tmp_path) == []


def test_errors_are_readable(site, tmp_path):
    r = d.DownloadTask(f'{site}/missing.mp4', str(tmp_path)).run()
    assert r['status'] == 'error' and 'not found' in r['message'].lower()
    r = d.DownloadTask('https://www.youtube.com/@someone', str(tmp_path)).run()
    assert 'channel' in r['message']
    assert leftovers(tmp_path) == []


def test_old_records_still_count(tmp_path):
    url = 'https://youtu.be/dQw4w9WgXcQ?si=abc'
    folder = tmp_path / '[Youtube] A - B (2026-01-01)'
    folder.mkdir()
    (folder / 'B.mp4').write_bytes(b'x')
    (tmp_path / d.RECORDS_FILE).write_text(json.dumps(
        {d._hash(url): {'url': url, 'folder': folder.name, 'mode': 'video'}}))
    assert d.find_existing(str(tmp_path), url, 'video', '1080p') == folder / 'B.mp4'


@pytest.mark.parametrize('url', [
    'https://youtu.be/dQw4w9WgXcQ?si=xyz', 'https://m.youtube.com/watch?v=dQw4w9WgXcQ&t=3s',
    'https://www.youtube.com/shorts/dQw4w9WgXcQ', 'https://music.youtube.com/watch?v=dQw4w9WgXcQ&list=RD'])
def test_same_video_same_key(url):
    assert d.canonical_url(url) == 'https://www.youtube.com/watch?v=dQw4w9WgXcQ'


@pytest.mark.parametrize('quality,expected', [('1080p', '1080x1920'), ('Best', '2160x3840')])
def test_vertical_video_quality(tmp_path, quality, expected):
    """1080p on a Short means 1080x1920, not the 608x1080 a height limit would give."""
    import yt_dlp
    sizes = [(608, 1080), (1080, 1920), (2160, 3840)]
    info = {'id': 'x', 'title': 'x', 'extractor': 'x', 'webpage_url': 'http://x', 'formats': [
        *({'format_id': f'{w}-{c}', 'url': 'http://x/v', 'ext': 'mp4', 'width': w, 'height': h,
           'vcodec': c, 'acodec': 'none'} for w, h in sizes for c in ('avc1.64', 'av01.0')),
        {'format_id': 'a', 'url': 'http://x/a', 'ext': 'm4a', 'vcodec': 'none', 'acodec': 'mp4a'}]}
    opts = d.DownloadTask('http://x', str(tmp_path), quality=quality)._options(tmp_path)
    with yt_dlp.YoutubeDL(opts) as ydl:
        chosen = ydl.process_ie_result(info, download=False)
    assert chosen['resolution'] == expected
    assert chosen['requested_formats'][0]['vcodec'].startswith('avc1')


def test_playlist_and_messages():
    assert d.is_playlist_link('https://www.youtube.com/playlist?list=PL1')
    assert not d.is_playlist_link('https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PL1')
    assert 'verify' in d.friendly_error("Sign in to confirm you're not a bot")
    assert 'Firefox' in d.friendly_error('Could not copy Chrome cookie database')
    assert 'no video' in d.friendly_error('No video could be found in this tweet', 'twitter')
