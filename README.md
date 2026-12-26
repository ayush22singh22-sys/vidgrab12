<p align="center"><img src="docs/icon.svg" width="88" alt=""></p>
<h1 align="center">VidGrab</h1>
<p align="center">Paste a link, get the video. YouTube, Instagram, X and LinkedIn, as MP4 or MP3.</p>
<p align="center">
  <a href="https://github.com/ayush22singh22-sys/vidgrab12/releases/latest/download/VidGrab-Setup.exe"><b>Download for Windows</b></a>
</p>

![VidGrab](docs/screenshot.png)

## Install

1. [Download VidGrab-Setup.exe](https://github.com/ayush22singh22-sys/vidgrab12/releases/latest/download/VidGrab-Setup.exe) and open it.
2. That's all. VidGrab installs itself, puts a shortcut on your desktop and starts.

Python, FFmpeg and everything else is included, and no admin rights are needed. Works on 64-bit Windows 10 and 11.

> Windows may say "Windows protected your PC", because the installer is not signed with a paid certificate. Click **More info**, then **Run anyway**.

## Use

Paste one or more links and press **Download**.

- **Video or MP3**, in the quality you choose, up to 4K
- **Several links at once**, and you can add more while others download
- **YouTube playlists**, saved in order in one folder
- **No duplicates**: a link you already have is skipped, with a button to download it again
- **Stays up to date**: yt-dlp updates in the background when sites change

Files go to `Downloads\VidGrab`, each in its own folder. Click the folder name to save somewhere else, or turn off separate folders in Settings.

## Private or login-only posts

Open **Settings** and choose the browser you are signed in with. Firefox works best, because Chrome and Edge usually block other apps from reading their login.

For LinkedIn, use **Copy link to post** from the post's menu.

## Something not working?

- **A site suddenly fails:** restart VidGrab. Updates are fetched in the background and used from the next start.
- **Still failing:** open an [issue](https://github.com/ayush22singh22-sys/vidgrab12/issues) with the link and the file `%LOCALAPPDATA%\VidGrab\vidgrab.log`.

## Run from source

```bash
git clone https://github.com/ayush22singh22-sys/vidgrab12.git
cd vidgrab12
pip install -r requirements.txt
python app.py
```

You need Python 3.10 or newer, [FFmpeg](https://ffmpeg.org/download.html) on your PATH, and [Deno](https://deno.com) or Node.js for YouTube.

| File | What it does |
|---|---|
| `app.py` | Starts the app |
| `ui.py` | The window |
| `downloader.py` | Downloads one link |
| `engine.py` | Keeps yt-dlp up to date |
| `installer/` | Builds `VidGrab-Setup.exe` |
| `tests/` | `python -m pytest` |

**Releasing:** raise `VERSION` in `ui.py` and push to `main`. GitHub builds the installer, tests it on Windows and publishes the release.

## Good to know

Only download videos you own or have permission to save.

VidGrab is built on [yt-dlp](https://github.com/yt-dlp/yt-dlp), [FFmpeg](https://ffmpeg.org) (GPL), [Qt for Python](https://doc.qt.io/qtforpython-6/) (LGPL) and [Deno](https://deno.com).
