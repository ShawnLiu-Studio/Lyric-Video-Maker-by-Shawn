# Architecture Guide — Lyric Video Maker by Shawn

This document is written specifically so that **any other AI assistant or developer** can understand, debug, and extend this application in minutes without build tools or hidden magic.

## Design Principles

1. **Zero third-party Python dependencies**: Backend uses only Python standard library (`http.server`, `tkinter`, `subprocess`, `json`, `winreg`, `threading`).
2. **Zero frontend build step**: Frontend is pure vanilla HTML / CSS / JavaScript under `web/`. Edit any file and reload the window to see changes immediately.
3. **Native 64-bit media processing**: All probing and rendering (up to 4K 60Hz & 192kHz PCM) runs via the bundled Windows 64-bit `bin/ffmpeg.exe`.
4. **Windows path safety**: Because paths may contain spaces, apostrophes (e.g. `Shawn's Studio`), or CJK characters, FFmpeg runs with `cwd=work_dir` and references `ass=subtitles.ass` as a relative path to avoid libass filtergraph escaping issues.

## Directory Map

```text
Lyric Video Maker by Shawn/
├── 启动 Lyric Video Maker by Shawn.bat   # One-click Windows launcher
├── app.py                                 # Starts local HTTP server + Edge/Chrome app-mode window
├── README.md                              # End-user guide (Chinese)
├── ARCHITECTURE.md                        # This file (AI & developer reference)
├── bin/
│   └── ffmpeg.exe                         # Bundled 64-bit Windows FFmpeg (with libass, x264, x265, nvenc)
├── core/
│   ├── config.py                          # Supported formats, aspect ratios, resolution/FPS/sample-rate limits
│   ├── lrc_parser.py                      # Auto-encoding LRC, bilingual LRC, and enhanced <word> LRC parser
│   ├── ass_generator.py                   # Converts parsed lyrics + style config -> .ass subtitle file
│   ├── font_manager.py                    # Reads Windows registry fonts + custom .ttf/.otf registration
│   ├── ffmpeg_engine.py                   # Media probing, FFmpeg filtergraph builder, async RenderManager
│   └── server.py                          # Local HTTP API, HTTP Range media streaming, native Tk file dialogs
└── web/
    ├── index.html                         # 3-column studio UI markup
    ├── styles.css                         # Dark studio theme with CSS variables
    ├── preview.js                         # HTML5 Canvas live lyric renderer (mirrors ass_generator.py)
    └── app.js                             # UI state, dynamic FontFace loader, API calls, render polling
```

## HTTP API Contract (`core/server.py`)

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/api/system` | Returns app version, detected GPU encoders, installed fonts, and export presets |
| `GET` | `/api/media?path=...` | Streams a user-selected local video/image/audio file with `206 Partial Content` Range support |
| `GET` | `/api/font?id=...` | Serves a system or custom font binary for browser `FontFace` loading |
| `POST` | `/api/dialog/open` | Opens native Windows file picker (`kind`: `background` \| `audio` \| `lrc` \| `font`) |
| `POST` | `/api/dialog/save` | Opens native Windows save-as dialog (`default_ext`, `initial_name`) |
| `POST` | `/api/probe` | Probes a media file path (`width`, `height`, `fps`, `duration`, `has_audio`, `sample_rate`) |
| `POST` | `/api/lrc/parse` | Parses LRC from `path` or raw `text` |
| `POST` | `/api/render/start` | Starts an async FFmpeg render job, returns `{ job_id, status, progress, ... }` |
| `GET` | `/api/render/status?job_id=...` | Polls render progress (`0.0` .. `100.0`), status (`running` \| `done` \| `error` \| `cancelled`) |
| `POST` | `/api/render/cancel` | Terminates an active FFmpeg render job |
| `POST` | `/api/open-folder` | Opens Windows Explorer highlighting the exported video file |
| `POST` | `/api/shutdown` | Gracefully stops the local Python server |

## How to Extend Common Features

### 1. Add a new lyric visual style preset
1. Add a preset card button in `web/index.html` inside `#stylePresets` with `data-preset="my_new_style"`.
2. Add the live preview drawing branch in `web/preview.js` (`LyricPreviewRenderer.render`).
3. Add the matching ASS event generation branch in `core/ass_generator.py` (`generate_ass_file`).

### 2. Add new export presets, aspect ratios, or supported extensions
- Edit `core/config.py` (`VIDEO_EXTENSIONS`, `IMAGE_EXTENSIONS`, `AUDIO_EXTENSIONS`, `ASPECT_RATIOS`, `RESOLUTION_TIERS`, `AUDIO_CODECS`).
- Mirror any new aspect ratio option in `web/index.html` (`#aspectRatio`) and `web/app.js` (`computeOutputDims`).

### 3. Add extra video/audio filters (e.g. audio fade-out, color grading, watermark)
- In `core/ffmpeg_engine.py`, append video filters to `vfilters` (before `format=yuv420p`) or pass `-af` audio filters when building `cmd`.
