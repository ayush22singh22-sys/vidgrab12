"""
downloader.py - VidGrab's download engine (a thin layer over yt-dlp).

One DownloadTask handles one link: it reads the details, downloads into a hidden
work folder, and moves the finished file into place only when it is complete, so
a cancelled or failed download never leaves half a file next to your videos.
"""

import ctypes
import hashlib
import json
import logging
import os
import re
import shutil
import sys
import threading
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import parse_qs, urlparse

log = logging.getLogger('vidgrab')

MODE_VIDEO = 'video'
MODE_AUDIO = 'audio'

VIDEO_QUALITIES = ['Best', '2160p', '1440p', '1080p', '720p', '480p']
AUDIO_QUALITIES = ['320 kbps', '192 kbps', '128 kbps']
BROWSER_CHOICES = ['none', 'firefox', 'chrome', 'edge', 'brave']

VIDEO_EXTS = ('.mp4', '.mkv', '.webm', '.mov', '.m4v')
AUDIO_EXTS = ('.mp3',)

PLATFORM_LABELS = {
    'youtube': 'YouTube',
    'instagram': 'Instagram',
    'twitter': 'X',
    'linkedin': 'LinkedIn',
}

APP_DIR = Path(__file__).resolve().parent
RECORDS_FILE = '.downloaded_records.json'
WORK_DIR = '.vidgrab'
WORK_MAX_AGE = 3 * 24 * 3600      # leftovers of failed downloads are kept this long to resume
MAX_PATH = 240                    # Windows limits a full path to 260 characters
USER_AGENT = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'
IS_WINDOWS = sys.platform == 'win32'


# --------------------------------------------------------------------------
# Bundled tools
# --------------------------------------------------------------------------

def find_tool(name: str) -> Optional[str]:
    """The copy shipped with the installer (bin/) wins over whatever is on PATH."""
    exe = name + ('.exe' if IS_WINDOWS else '')
    bundled = APP_DIR / 'bin' / exe
    if bundled.is_file():
        return str(bundled)
    return shutil.which(name)


def ffmpeg_available() -> bool:
    return find_tool('ffmpeg') is not None


# --------------------------------------------------------------------------
# Links
# --------------------------------------------------------------------------

_KNOWN_DOMAINS = ('youtube.com', 'youtu.be', 'instagram.com', 'x.com', 'twitter.com',
                  't.co', 'linkedin.com', 'lnkd.in')
_BARE_LINK = re.compile(
    r'^(?:[\w-]+\.)*(?:' + '|'.join(re.escape(d) for d in _KNOWN_DOMAINS) + r')/\S+$', re.I)


def _host(url: str) -> str:
    try:
        host = (urlparse(url.strip()).hostname or '').lower()
    except ValueError:
        return ''
    return host[4:] if host.startswith('www.') else host


def detect_platform(url: str) -> str:
    """'youtube', 'instagram', 'twitter', 'linkedin' or 'unknown'."""
    host = _host(url)

    def is_(*domains):
        return any(host == d or host.endswith('.' + d) for d in domains)

    if is_('youtube.com', 'youtu.be', 'youtube-nocookie.com'):
        return 'youtube'
    if is_('instagram.com', 'instagr.am'):
        return 'instagram'
    if is_('twitter.com', 'x.com', 't.co'):
        return 'twitter'
    if is_('linkedin.com', 'lnkd.in'):
        return 'linkedin'
    return 'unknown'


def platform_label(url: str) -> str:
    return PLATFORM_LABELS.get(detect_platform(url)) or _host(url) or 'Link'


def parse_links(text: str) -> list:
    """Every link in a block of text, in order, without repeats."""
    # "https://a...https://b" pasted without a space still counts as two links
    text = re.sub(r'(?<=\S)(?=https?://)', ' ', text)
    links, seen = [], set()
    for token in text.split():
        token = token.strip('<>"\'(),[]')
        if re.match(r'https?://[^/\s]+\.[^/\s]+|https?://(localhost|127\.0\.0\.1)', token, re.I):
            url = token
        elif _BARE_LINK.match(token):
            url = 'https://' + token
        else:
            continue
        key = canonical_url(url)
        if key not in seen:
            seen.add(key)
            links.append(url)
    return links


def youtube_id(url: str) -> Optional[str]:
    if detect_platform(url) != 'youtube':
        return None
    parsed = urlparse(url)
    parts = [p for p in parsed.path.split('/') if p]
    vid = None
    if _host(url) == 'youtu.be':
        vid = parts[0] if parts else None
    elif parts and parts[0] in ('shorts', 'live', 'embed', 'v') and len(parts) > 1:
        vid = parts[1]
    else:
        vid = (parse_qs(parsed.query).get('v') or [None])[0]
    return vid if vid and re.fullmatch(r'[\w-]{11}', vid) else None


def canonical_url(url: str) -> str:
    """
    One spelling per video, so youtu.be/ID?si=..., /shorts/ID and watch?v=ID
    are recognised as the same download.
    """
    url = url.strip()
    vid = youtube_id(url)
    if vid:
        return f'https://www.youtube.com/watch?v={vid}'
    platform = detect_platform(url)
    parsed = urlparse(url)
    path = parsed.path.rstrip('/')
    if platform == 'youtube' and parsed.query:
        lst = parse_qs(parsed.query).get('list')
        if lst:
            return f'https://www.youtube.com/playlist?list={lst[0]}'
    if platform == 'instagram':
        m = re.search(r'/(?:p|reels?|tv)/([\w-]+)', path)
        return f'https://www.instagram.com/p/{m.group(1)}' if m else f'https://www.instagram.com{path}'
    if platform == 'twitter' and _host(url) != 't.co':
        m = re.search(r'/status/(\d+)', path)
        return f'https://x.com/i/status/{m.group(1)}' if m else f'https://x.com{path}'
    if platform in ('linkedin', 'twitter'):
        return f'https://{_host(url)}{path}'
    return url


def is_playlist_link(url: str) -> bool:
    return (detect_platform(url) == 'youtube' and not youtube_id(url)
            and 'list=' in urlparse(url).query)


def is_channel_link(url: str) -> bool:
    if detect_platform(url) != 'youtube' or youtube_id(url):
        return False
    return bool(re.match(r'/(@|channel/|c/|user/)', urlparse(url).path))


def resolve_short_url(url: str) -> str:
    """Expand lnkd.in links; keeps the original when the site answers with a login wall."""
    url = url.strip()
    if _host(url) != 'lnkd.in':
        return url
    try:
        req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT})
        with urllib.request.urlopen(req, timeout=10) as resp:
            final = resp.geturl()
            if _host(final) == 'lnkd.in':
                # LinkedIn shows an "external link" page instead of redirecting
                page = resp.read(300_000).decode('utf-8', 'replace')
                m = re.search(r'data-tracking-control-name="external_url_click"[^>]*href="([^"]+)"', page)
                final = m.group(1).replace('&amp;', '&') if m else final
        return url if ('authwall' in final or '/login' in final) else final
    except Exception:
        return url


# --------------------------------------------------------------------------
# File names
# --------------------------------------------------------------------------

def sanitize_filename(name: str, max_len: int = 80) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', ' ', name or '')
    name = re.sub(r'\s+', ' ', name).strip()
    name = name[:max_len].rstrip('. ')
    if re.fullmatch(r'(con|prn|aux|nul|com\d|lpt\d)', name, re.I):
        name += '_'
    return name or 'Untitled'


def clean_title(info: dict) -> str:
    title = info.get('title') or ''
    # Instagram / LinkedIn often have no real title; the caption's first line is better
    if not title or re.match(r'(video|post|reel) by ', title, re.I):
        lines = [ln.strip() for ln in (info.get('description') or '').splitlines()]
        title = next((ln for ln in lines if len(ln) > 3), title)
    title = re.sub(r'\s*https?://\S+', '', title).strip()
    return title or 'Untitled'


def _free_path(path: Path, taken: set) -> Path:
    n, candidate = 2, path
    while candidate.exists() or candidate in taken:
        candidate = path.with_name(f'{path.stem} ({n}){path.suffix}')
        n += 1
    return candidate


def _hide(path: Path):
    if IS_WINDOWS:
        try:
            ctypes.windll.kernel32.SetFileAttributesW(str(path), 0x02)
        except Exception:
            pass


# --------------------------------------------------------------------------
# Record of finished downloads (duplicate detection)
# --------------------------------------------------------------------------

_records_lock = threading.Lock()


def _hash(text: str) -> str:
    return hashlib.sha256(text.strip().encode()).hexdigest()[:12]


def _record_key(url: str, mode: str) -> str:
    return _hash(url if mode == MODE_VIDEO else url.strip() + '#audio')


def _load_records(base_dir: str) -> dict:
    try:
        data = json.loads((Path(base_dir) / RECORDS_FILE).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def find_existing(base_dir: str, url: str, mode: str, quality: str = '') -> Optional[Path]:
    """The file already downloaded for this link, or None if there is none (any more)."""
    records = _load_records(base_dir)
    # Older VidGrab versions stored the link exactly as it was pasted
    rec = records.get(_record_key(canonical_url(url), mode)) or records.get(_record_key(url, mode))
    if not rec:
        return None
    if quality and rec.get('quality') and rec['quality'] != quality:
        return None
    base = Path(base_dir)
    if rec.get('files'):
        found = [base / f for f in rec['files'] if (base / f).is_file()]
        return found[0] if len(found) == len(rec['files']) else None
    if not rec.get('folder'):
        return None
    exts = AUDIO_EXTS if mode == MODE_AUDIO else VIDEO_EXTS
    try:
        return next((p for p in sorted((base / rec['folder']).iterdir())
                     if p.suffix.lower() in exts), None)
    except OSError:
        return None


def mark_downloaded(base_dir: str, url: str, files: list, title: str, mode: str, quality: str):
    base = Path(base_dir)
    with _records_lock:
        records = _load_records(base_dir)
        records[_record_key(canonical_url(url), mode)] = {
            'url': url.strip(),
            'files': [os.path.relpath(f, base) for f in files],
            'title': title,
            'mode': mode,
            'quality': quality,
            'downloaded_at': datetime.now().isoformat(timespec='seconds'),
        }
        target = base / RECORDS_FILE
        tmp = target.with_suffix('.tmp')
        tmp.write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding='utf-8')
        os.replace(tmp, target)


def clean_leftovers(base_dir: str):
    """Drop unfinished downloads that nobody came back to."""
    root = Path(base_dir) / WORK_DIR
    try:
        for child in root.iterdir():
            if time.time() - child.stat().st_mtime > WORK_MAX_AGE:
                shutil.rmtree(child, ignore_errors=True)
        root.rmdir()        # only succeeds when empty
    except OSError:
        pass


# --------------------------------------------------------------------------
# Messages
# --------------------------------------------------------------------------

LOGIN_HINT = 'This post needs a login. Open Settings, pick the browser you are signed in with, and retry.'


def friendly_error(msg: str, platform: str = 'unknown') -> str:
    msg = re.sub(r'\x1b\[[0-9;]*m', '', msg or '')
    low = msg.lower()

    def has(*words):
        return any(w in low for w in words)

    if has('could not copy', 'dpapi', 'failed to decrypt', 'cookie database', 'cookies database'):
        return ('Could not read that browser\'s login. Chrome and Edge often block this; '
                'sign in with Firefox and pick it in Settings.')
    if has('sign in to confirm you', 'not a bot'):
        return 'YouTube wants to verify you. Open Settings, pick a signed-in browser, and retry.'
    if has('no space left', 'not enough space', 'errno 28'):
        return 'Your disk is full. Free some space or choose another folder.'
    if has('permission denied', 'access is denied', 'errno 13'):
        return 'VidGrab cannot write to this folder. Choose another one.'
    if has('ffmpeg not found', 'ffmpeg is not installed', 'ffprobe and ffmpeg not found',
           'ffmpeg could not be found'):
        return 'FFmpeg is missing. Reinstall VidGrab, or install FFmpeg and restart.'
    if has('timed out', 'getaddrinfo', 'name resolution', 'connection reset', 'connection refused',
           'connection aborted', 'network is unreachable', 'failed to resolve', 'remote end closed'):
        return 'Connection problem. Check your internet and retry.'
    if has('no video could be found', 'there is no video', 'no video formats', 'no media'):
        return 'There is no video in this post.'
    if has('private video', 'this account is private'):
        return 'This video is private.'
    if has('not available in your country', 'geo restrict', 'geo-restrict', 'your location'):
        return 'This video is blocked in your country.'
    if has('premieres in', 'live event will begin', 'is upcoming'):
        return 'This video has not gone live yet.'
    if has('login', 'log in', 'sign in', 'authwall', 'age-restricted', 'nsfw', 'rate-limit',
           'rate limit', 'empty media response', 'registered users'):
        return LOGIN_HINT
    if has('unsupported url'):
        if platform == 'linkedin':
            return 'Open the LinkedIn post, choose "Copy link to post", and paste that link.'
        return 'This link is not supported.'
    if has('http error 404', 'does not exist', 'has been removed', 'video unavailable', 'been deleted'):
        return 'Video not found. It may have been deleted.'
    if has('http error 403'):
        return 'The site refused the download. Restart VidGrab to get the latest update, then retry.'
    lines = msg.replace('ERROR:', '').strip().splitlines()
    return re.sub(r'^\[[^\]]+\]\s*(\S+:\s)?', '', lines[0])[:160] if lines else 'Something went wrong.'


def _format_speed(value) -> str:
    if not value:
        return ''
    return f'{value / 1e6:.1f} MB/s' if value >= 1e6 else f'{value / 1e3:.0f} KB/s'


def _format_eta(value) -> str:
    if value is None:
        return ''
    m, s = divmod(int(value), 60)
    h, m = divmod(m, 60)
    return f'{h}:{m:02}:{s:02}' if h else f'{m}:{s:02}'


# --------------------------------------------------------------------------
# Download
# --------------------------------------------------------------------------

class DownloadTask:
    """
    Downloads one link. run() blocks and returns
        {status: 'done' | 'skipped' | 'cancelled' | 'error', message, files}

    on_progress(status, percent, speed, eta) with status
        'extracting' | 'downloading' | 'merging' | 'converting'
    on_info({title, uploader, duration, count, thumbnail}) once the details are known.
    """

    def __init__(self, url: str, base_dir: str, mode: str = MODE_VIDEO, quality: str = 'Best',
                 cookies_browser: str = 'none', separate_folders: bool = True, force: bool = False,
                 on_progress: Optional[Callable] = None, on_info: Optional[Callable] = None):
        self.url = url.strip()
        self.base_dir = base_dir
        self.mode = mode
        self.quality = quality
        self.cookies_browser = cookies_browser
        self.separate_folders = separate_folders
        self.force = force
        self.on_progress = on_progress or (lambda *a: None)
        self.on_info = on_info or (lambda *a: None)
        self._cancel = threading.Event()
        self._results = []           # one dict per finished file
        self._last_error = ''
        self._weights = {}           # format id -> share of the total size
        self._done_weight = 0.0
        self._shown = 0.0            # size estimates wobble; the bar only moves forward

    def cancel(self):
        self._cancel.set()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    # -- hooks called by yt-dlp ----------------------------------------------

    def _check_cancel(self):
        if self.cancelled:
            from yt_dlp.utils import DownloadCancelled
            raise DownloadCancelled('Cancelled')

    def _on_format_chosen(self, info: dict):
        """Video and audio arrive as two files; weigh them so the bar moves once, not twice."""
        formats = info.get('requested_formats') or [info]
        sizes = [f.get('filesize') or f.get('filesize_approx') or 0 for f in formats]
        if not all(sizes):
            sizes = [f.get('tbr') or 0 for f in formats]
        if not all(sizes):
            sizes = [1] * len(formats)
        total = sum(sizes)
        self._weights = {f.get('format_id'): s / total for f, s in zip(formats, sizes)}
        self._done_weight = 0.0

    def _progress_hook(self, d: dict):
        self._check_cancel()
        info = d.get('info_dict') or {}
        weight = self._weights.get(info.get('format_id'), 1.0)
        if d.get('status') == 'finished':
            self._done_weight = min(1.0, self._done_weight + weight)
            return
        if d.get('status') != 'downloading':
            return
        total = d.get('total_bytes') or d.get('total_bytes_estimate')
        if total:
            part = (d.get('downloaded_bytes') or 0) / total
        elif d.get('fragment_count'):
            part = (d.get('fragment_index') or 0) / d['fragment_count']
        else:
            part = 0
        done = min(1.0, self._done_weight + weight * min(1.0, part))
        index, count = info.get('playlist_index'), info.get('n_entries')
        if index and count:
            done = (index - 1 + done) / count
        self._shown = max(self._shown, min(100.0, done * 100))
        self.on_progress('downloading', self._shown,
                         _format_speed(d.get('speed')), _format_eta(d.get('eta')))

    def _postprocessor_hook(self, d: dict):
        if d.get('status') != 'started':
            return
        name = d.get('postprocessor')
        if name == 'ExtractAudio':
            self.on_progress('converting', 100, '', '')
        elif name in ('Merger', 'VideoRemuxer'):
            self.on_progress('merging', 100, '', '')

    # -- yt-dlp set-up -------------------------------------------------------

    def _options(self, work: Path) -> dict:
        task = self

        class Logger:
            # yt-dlp logs at every step, which makes this a good place to notice a cancel
            def debug(self, msg):
                task._check_cancel()
                log.debug(msg)

            info = debug

            def warning(self, msg):
                log.warning(msg)

            def error(self, msg):
                task._last_error = str(msg)
                log.error(msg)

        opts = {
            'logger': Logger(),
            'noprogress': True,
            'color': 'never',
            'retries': 5,
            'fragment_retries': 5,
            'concurrent_fragment_downloads': 4,
            'socket_timeout': 30,
            # A watch link that also carries &list=... means that one video.
            # An X post can hold several videos, and all of them are wanted.
            'noplaylist': detect_platform(self.url) != 'twitter',
            # One dead video must not stop a whole playlist
            'ignoreerrors': is_playlist_link(self.url),
            'outtmpl': str(work / '%(playlist_index|0)s-%(id).40B.%(ext)s'),
            'windowsfilenames': True,
            'updatetime': False,
            'progress_hooks': [self._progress_hook],
            'postprocessor_hooks': [self._postprocessor_hook],
        }
        runtimes = {}
        for name in ('deno', 'node'):       # YouTube needs a JavaScript runtime
            path = find_tool(name)
            if path:
                runtimes[name] = {'path': path}
        if runtimes:
            opts['js_runtimes'] = runtimes
        ffmpeg = find_tool('ffmpeg')
        if ffmpeg:
            opts['ffmpeg_location'] = str(Path(ffmpeg).parent)
        if self.cookies_browser and self.cookies_browser != 'none':
            opts['cookiesfrombrowser'] = (self.cookies_browser,)

        if self.mode == MODE_AUDIO:
            bitrate = re.match(r'\d+', self.quality or '')
            opts.update({
                'format': 'ba/b',
                'postprocessors': [
                    {'key': 'FFmpegExtractAudio', 'preferredcodec': 'mp3',
                     'preferredquality': bitrate.group() if bitrate else '192'},
                    {'key': 'FFmpegMetadata'},
                ],
            })
        else:
            # "res" is the shorter side, so 1080p is right for vertical videos too.
            # At equal quality H.264 wins: it plays and edits everywhere.
            height = re.match(r'(\d+)p', self.quality or '')
            res = f'res:{height.group(1)}' if height else 'res'
            opts.update({
                'format': 'bv*+ba/b' if ffmpeg else 'b',
                'format_sort': [res, 'fps', 'vcodec:h264', 'acodec:aac'],
                'merge_output_format': 'mp4/mkv',
                'postprocessors': [
                    {'key': 'FFmpegVideoRemuxer',
                     'preferedformat': 'mov>mp4/flv>mp4/ts>mp4/m4v>mp4'},
                ] if ffmpeg else [],
            })
        return opts

    def _add_collectors(self, ydl):
        from yt_dlp.postprocessor.common import PostProcessor
        task = self

        class BeforeDownload(PostProcessor):
            def run(self, info):
                task._on_format_chosen(info)
                return [], info

        class AfterMove(PostProcessor):
            def run(self, info):
                task._results.append({'path': Path(info['filepath']), 'title': clean_title(info),
                                      'index': info.get('playlist_index'), 'id': info.get('id')})
                return [], info

        ydl.add_post_processor(BeforeDownload(), when='before_dl')
        ydl.add_post_processor(AfterMove(), when='after_move')

    # -- steps ---------------------------------------------------------------

    def _describe(self, info: dict) -> dict:
        first = info
        if info.get('_type') == 'playlist':
            first = next((e for e in info.get('entries') or [] if e), {})
        raw = info.get('upload_date') or first.get('upload_date') or ''
        date = (f'{raw[:4]}-{raw[4:6]}-{raw[6:]}' if re.fullmatch(r'\d{8}', raw)
                else datetime.now().strftime('%Y-%m-%d'))
        described = {
            'title': clean_title(info if info.get('title') else first),
            'uploader': next((d.get(k) for d in (info, first)
                              for k in ('uploader', 'channel', 'uploader_id') if d.get(k)), ''),
            'date': date,
            'duration': info.get('duration'),
            'count': len([e for e in info.get('entries') or [] if e]),
        }
        thumbs = [t for t in first.get('thumbnails') or [] if (t.get('width') or 0) >= 240]
        described['thumbnail'] = (min(thumbs, key=lambda t: t['width'])['url'] if thumbs
                                  else first.get('thumbnail'))
        return described

    def _place_files(self, details: dict) -> list:
        """Move finished files from the work folder to their final names."""
        base = Path(self.base_dir)
        creator = sanitize_filename(details['uploader'] or 'Unknown', 40)
        many = len(self._results) > 1 or is_playlist_link(self.url)
        folder = base
        if self.separate_folders or many:
            tag = detect_platform(self.url)
            tag = 'Other' if tag == 'unknown' else tag.capitalize()
            tail = f' ({details["date"]})'
            room = max(16, min(60, MAX_PATH - len(str(base)) - len(creator) - len(tag) - len(tail) - 50))
            folder = base / (f'[{tag}] {creator} - '
                             f'{sanitize_filename(details["title"], room)}{tail}')
        folder.mkdir(parents=True, exist_ok=True)

        final, taken = [], set()
        for n, item in enumerate(self._results, 1):
            prefix = f'{item["index"] or n:02d} - ' if many else ''
            if folder == base:
                prefix = f'{creator} - '
            ext = item['path'].suffix.lower()
            room = max(16, min(100, MAX_PATH - len(str(folder)) - len(prefix) - len(ext) - 6))
            target = folder / f'{prefix}{sanitize_filename(item["title"], room)}{ext}'
            if not self.force:
                target = _free_path(target, taken)
            try:
                os.replace(item['path'], target)
            except PermissionError:         # the old copy is open in a player
                target = _free_path(target, taken)
                os.replace(item['path'], target)
            taken.add(target)
            final.append(target)
        return final

    def run(self) -> dict:
        def result(status, message='', files=()):
            return {'status': status, 'message': message, 'files': [str(f) for f in files]}

        platform = detect_platform(self.url)
        work = None
        try:
            if self.cancelled:
                return result('cancelled')
            self.on_progress('extracting', 0, '', '')
            self.url = resolve_short_url(self.url)
            platform = detect_platform(self.url)
            if is_channel_link(self.url):
                return result('error', 'That is a channel page. Paste a video or playlist link.')
            if self.mode == MODE_AUDIO and not ffmpeg_available():
                return result('error', friendly_error('ffmpeg not found'))
            if not self.force:
                existing = find_existing(self.base_dir, self.url, self.mode, self.quality)
                if existing:
                    return result('skipped', 'Already downloaded', [existing])

            import yt_dlp
            from yt_dlp.utils import DownloadCancelled, DownloadError

            root = Path(self.base_dir) / WORK_DIR
            work = root / _hash(canonical_url(self.url) + self.mode + self.quality)
            work.mkdir(parents=True, exist_ok=True)
            _hide(root)

            try:
                self._download(yt_dlp, DownloadError, work)
                if self.cancelled:
                    raise DownloadCancelled('Cancelled')
                if not self._results:
                    return result('error', friendly_error(
                        self._last_error or 'No video could be found', platform))
                files = self._place_files(self._details)
                mark_downloaded(self.base_dir, self.url, files, self._details['title'],
                                self.mode, self.quality)
            except DownloadCancelled:
                shutil.rmtree(work, ignore_errors=True)
                return result('cancelled')
            shutil.rmtree(work, ignore_errors=True)
            return result('done', files=files)
        except Exception as e:
            if self.cancelled:
                if work:
                    shutil.rmtree(work, ignore_errors=True)
                return result('cancelled')
            log.exception('Download failed: %s', self.url)
            return result('error', friendly_error(str(e), platform))
        finally:
            for folder in filter(None, (work, work and work.parent)):
                try:
                    folder.rmdir()          # only succeeds when empty
                except OSError:
                    pass

    def _download(self, yt_dlp, DownloadError, work: Path):
        opts = self._options(work)
        if is_playlist_link(self.url):
            # List the playlist quickly, then let yt-dlp walk through it
            with yt_dlp.YoutubeDL({**opts, 'extract_flat': 'in_playlist'}) as ydl:
                info = ydl.extract_info(self.url, download=False)
            if not info:
                raise RuntimeError(self._last_error or 'No video could be found')
            self._details = self._describe(info)
            self.on_info(self._details)
            with yt_dlp.YoutubeDL(opts) as ydl:
                self._add_collectors(ydl)
                ydl.download([self.url])
            return

        with yt_dlp.YoutubeDL(opts) as ydl:
            self._add_collectors(ydl)
            info = ydl.extract_info(self.url, download=False)
            if not info:
                raise RuntimeError('No video could be found')
            if info.get('is_live'):
                raise RuntimeError('This stream is live right now. Try again once it has ended.')
            self._details = self._describe(info)
            self.on_info(self._details)
            self._check_cancel()
            try:
                # Reuse what was just read instead of asking the site twice
                ydl.process_ie_result(ydl.sanitize_info(info), download=True)
            except DownloadError:
                self._check_cancel()
                self._results.clear()
                ydl.download([self.url])
