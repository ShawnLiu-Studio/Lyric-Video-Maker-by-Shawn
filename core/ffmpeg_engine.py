"""
FFmpeg & FFprobe rendering engine for Lyric Video Maker by Shawn.

Supports:
- Up to 4K (3840x2160) 60Hz video input & output
- Custom video or image backgrounds with loop / freeze / trim duration matching
- Background fit modes (cover / contain / stretch), optional blur & dim overlay
- Independent audio track or embedded video audio track
- Audio codecs: AAC (up to 96kHz) and PCM 16-bit/24-bit (up to 192kHz)
- Video codecs: H.264 / H.265 with optional GPU acceleration (NVENC/QSV/AMF)
- CRF quality presets or custom Mbps video bitrate
- Real-time progress reporting & cancellation
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .ass_generator import generate_ass_file
from .config import (
    AAC_MAX_SAMPLE_RATE,
    AUDIO_CODECS,
    BIN_DIR,
    IMAGE_EXTENSIONS,
    MAX_FPS,
    MAX_SAMPLE_RATE,
    TEMP_DIR,
    VIDEO_EXTENSIONS,
    VIDEO_QUALITY_PRESETS,
    compute_output_dimensions,
)


def _no_window_kwargs() -> dict[str, Any]:
    """Hide console popup windows on Windows when spawning ffmpeg/ffprobe."""
    if os.name == "nt":
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        return {"startupinfo": si, "creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def find_binary(name: str) -> str:
    """Locate ffmpeg/ffprobe in local bin/ folder first, then PATH."""
    local = BIN_DIR / f"{name}.exe"
    if local.exists():
        return str(local)
    found = shutil.which(name)
    if found:
        return found
    raise FileNotFoundError(
        f"未找到 {name}.exe，请确认它位于程序目录的 bin 文件夹中: {BIN_DIR}"
    )


def _parse_fps(rate_str: str) -> float:
    if not rate_str or rate_str == "0/0":
        return 0.0
    if "/" in rate_str:
        num, den = rate_str.split("/", 1)
        try:
            d = float(den)
            return round(float(num) / d, 3) if d > 0 else 0.0
        except ValueError:
            return 0.0
    try:
        return round(float(rate_str), 3)
    except ValueError:
        return 0.0


def _probe_with_ffmpeg(p: Path) -> dict[str, Any]:
    """Fallback media inspector using `ffmpeg -i` when ffprobe is not bundled."""
    ffmpeg = find_binary("ffmpeg")
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(p)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        **_no_window_kwargs(),
    )
    info = proc.stderr or ""
    ext = p.suffix.lower()

    dur = 0.0
    m_dur = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", info)
    if m_dur:
        dur = int(m_dur.group(1)) * 3600 + int(m_dur.group(2)) * 60 + float(m_dur.group(3))

    video_line = ""
    audio_line = ""
    for line in info.splitlines():
        if "Stream #" in line and "Video:" in line and not video_line:
            video_line = line
        elif "Stream #" in line and "Audio:" in line and not audio_line:
            audio_line = line

    width, height, fps = 0, 0, 0.0
    if video_line:
        m_res = re.search(r",\s*(\d{2,5})x(\d{2,5})\b", video_line)
        if m_res:
            width, height = int(m_res.group(1)), int(m_res.group(2))
        m_fps = re.search(r"(\d+(?:\.\d+)?)\s*fps", video_line)
        if m_fps:
            fps = round(float(m_fps.group(1)), 3)

    audio_codec, sample_rate, channels = "", 0, 0
    if audio_line:
        m_ac = re.search(r"Audio:\s*([a-zA-Z0-9_]+)", audio_line)
        if m_ac:
            audio_codec = m_ac.group(1)
        m_sr = re.search(r"(\d+)\s*Hz", audio_line)
        if m_sr:
            sample_rate = int(m_sr.group(1))
        if "stereo" in audio_line or "2 channels" in audio_line:
            channels = 2
        elif "mono" in audio_line or "1 channels" in audio_line:
            channels = 1
        elif audio_line:
            channels = 2

    if ext in IMAGE_EXTENSIONS:
        media_type = "image"
    elif ext in VIDEO_EXTENSIONS or (video_line and ext not in {".mp3", ".flac", ".m4a", ".ogg", ".wav"}):
        media_type = "video"
    else:
        media_type = "audio"

    return {
        "file_path": str(p),
        "file_name": p.name,
        "media_type": media_type,
        "duration": round(dur, 3),
        "width": width,
        "height": height,
        "fps": fps if media_type == "video" else 0.0,
        "has_audio": bool(audio_line),
        "audio_codec": audio_codec,
        "sample_rate": sample_rate,
        "channels": channels,
        "size_bytes": p.stat().st_size,
    }


def probe_media(file_path: str | Path) -> dict[str, Any]:
    """Inspect a video, image, or audio file using ffprobe (or ffmpeg fallback)."""
    p = Path(file_path)
    if not p.exists():
        raise FileNotFoundError(f"文件不存在: {file_path}")

    try:
        ffprobe = find_binary("ffprobe")
    except FileNotFoundError:
        return _probe_with_ffmpeg(p)
    cmd = [
        ffprobe,
        "-v", "quiet",
        "-print_format", "json",
        "-show_format",
        "-show_streams",
        str(p),
    ]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=20,
        **_no_window_kwargs(),
    )
    if proc.returncode != 0:
        raise RuntimeError(f"无法读取媒体文件信息: {p.name}")

    data = json.loads(proc.stdout or "{}")
    streams = data.get("streams", [])
    fmt = data.get("format", {})

    ext = p.suffix.lower()
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    if ext in IMAGE_EXTENSIONS:
        media_type = "image"
    elif ext in VIDEO_EXTENSIONS or (video_stream and ext not in {".mp3", ".flac", ".m4a", ".ogg", ".wav"}):
        media_type = "video"
    else:
        media_type = "audio"

    duration = 0.0
    if fmt.get("duration"):
        try:
            duration = float(fmt["duration"])
        except ValueError:
            duration = 0.0
    elif audio_stream and audio_stream.get("duration"):
        try:
            duration = float(audio_stream["duration"])
        except ValueError:
            duration = 0.0

    width = int(video_stream.get("width", 0)) if video_stream else 0
    height = int(video_stream.get("height", 0)) if video_stream else 0
    fps = 0.0
    if video_stream and media_type == "video":
        fps = _parse_fps(video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate") or "")

    return {
        "file_path": str(p),
        "file_name": p.name,
        "media_type": media_type,
        "duration": round(duration, 3),
        "width": width,
        "height": height,
        "fps": fps,
        "has_audio": audio_stream is not None,
        "audio_codec": audio_stream.get("codec_name", "") if audio_stream else "",
        "sample_rate": int(audio_stream.get("sample_rate", 0)) if audio_stream and audio_stream.get("sample_rate") else 0,
        "channels": int(audio_stream.get("channels", 0)) if audio_stream else 0,
        "size_bytes": p.stat().st_size,
    }


def detect_available_encoders() -> dict[str, bool]:
    """Query ffmpeg -encoders to see which video encoders exist."""
    result = {
        "libx264": True,
        "libx265": True,
        "h264_nvenc": False,
        "hevc_nvenc": False,
        "h264_qsv": False,
        "h264_amf": False,
    }
    try:
        ffmpeg = find_binary("ffmpeg")
        proc = subprocess.run(
            [ffmpeg, "-hide_banner", "-encoders"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            **_no_window_kwargs(),
        )
        out = proc.stdout or ""
        for key in list(result.keys()):
            result[key] = key in out
    except Exception:
        pass
    return result


class RenderJob:
    """Tracks a single asynchronous FFmpeg export task."""

    def __init__(self, job_id: str, output_path: str) -> None:
        self.job_id = job_id
        self.output_path = output_path
        self.status = "queued"  # queued | running | done | error | cancelled
        self.progress = 0.0     # 0.0 .. 100.0
        self.message = "准备渲染..."
        self.error = ""
        self.started_at = time.time()
        self.finished_at: float | None = None
        self.process: subprocess.Popen[str] | None = None
        self.cancelled = False
        self.command_preview = ""

    def to_dict(self) -> dict[str, Any]:
        elapsed = (self.finished_at or time.time()) - self.started_at
        return {
            "job_id": self.job_id,
            "output_path": self.output_path,
            "status": self.status,
            "progress": round(self.progress, 1),
            "message": self.message,
            "error": self.error,
            "elapsed_sec": round(elapsed, 1),
        }


class RenderManager:
    """Manages active and recent FFmpeg render jobs."""

    def __init__(self) -> None:
        self._jobs: dict[str, RenderJob] = {}
        self._lock = threading.Lock()

    def get_job(self, job_id: str) -> RenderJob | None:
        with self._lock:
            return self._jobs.get(job_id)

    def cancel_job(self, job_id: str) -> bool:
        job = self.get_job(job_id)
        if not job:
            return False
        job.cancelled = True
        proc = job.process
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        job.status = "cancelled"
        job.message = "已取消导出"
        job.finished_at = time.time()
        return True

    def start_render(self, payload: dict[str, Any], font_info: dict[str, Any] | None = None) -> RenderJob:
        output_path = str(payload.get("output_path", "")).strip()
        if not output_path:
            raise ValueError("请先选择输出视频的保存路径")

        job_id = uuid.uuid4().hex[:12]
        job = RenderJob(job_id=job_id, output_path=output_path)
        with self._lock:
            self._jobs[job_id] = job

        t = threading.Thread(
            target=self._run_job,
            args=(job, payload, font_info),
            daemon=True,
        )
        t.start()
        return job

    def _run_job(
        self,
        job: RenderJob,
        payload: dict[str, Any],
        font_info: dict[str, Any] | None,
    ) -> None:
        TEMP_DIR.mkdir(parents=True, exist_ok=True)
        work_dir = Path(tempfile.mkdtemp(prefix=f"job_{job.job_id}_", dir=str(TEMP_DIR)))

        try:
            job.status = "running"
            job.message = "正在分析媒体文件与生成歌词轨道..."

            ffmpeg = find_binary("ffmpeg")
            bg_path = str(payload.get("background_path", "")).strip()
            if not bg_path or not Path(bg_path).exists():
                raise ValueError("请先选择有效的背景视频或图片文件")

            bg_info = probe_media(bg_path)
            is_image_bg = bg_info["media_type"] == "image"

            audio_source = payload.get("audio_source", "separate")  # "video" | "separate"
            audio_path = str(payload.get("audio_path", "")).strip()

            if audio_source == "video":
                if is_image_bg:
                    raise ValueError("背景为图片时，必须选择独立音频文件作为音轨")
                if not bg_info["has_audio"]:
                    raise ValueError("所选背景视频不包含音轨，请切换为「使用独立音频文件」")
                audio_duration = bg_info["duration"]
            else:
                if not audio_path or not Path(audio_path).exists():
                    raise ValueError("请先选择有效的独立音频文件")
                audio_info = probe_media(audio_path)
                audio_duration = audio_info["duration"]

            if audio_duration <= 0:
                raise ValueError("无法识别音频时长，请确认音频文件完整有效")

            # Resolve target output duration based on mismatch mode
            duration_mode = payload.get("duration_mode", "match_audio_loop")
            bg_duration = bg_info["duration"]
            if is_image_bg:
                target_duration = audio_duration
            elif duration_mode == "match_video" and bg_duration > 0:
                target_duration = bg_duration
            else:
                target_duration = audio_duration

            # Export settings
            exp = payload.get("export", {})
            tier = exp.get("resolution_tier", "1080p")
            aspect_ratio = exp.get("aspect_ratio", "16:9")
            out_w, out_h = compute_output_dimensions(
                tier=tier,
                aspect_ratio=aspect_ratio,
                source_w=bg_info["width"] or 1920,
                source_h=bg_info["height"] or 1080,
            )

            fps_val = exp.get("fps", 30)
            if fps_val == "source" and not is_image_bg and bg_info["fps"] > 0:
                fps = min(MAX_FPS, max(1, int(round(bg_info["fps"]))))
            else:
                fps = min(MAX_FPS, max(1, int(fps_val)))

            audio_codec_key = exp.get("audio_codec", "aac")
            if audio_codec_key not in AUDIO_CODECS:
                audio_codec_key = "aac"
            ffmpeg_acodec = AUDIO_CODECS[audio_codec_key]["ffmpeg"]

            sample_rate = min(MAX_SAMPLE_RATE, max(8000, int(exp.get("sample_rate", 48000))))
            if audio_codec_key == "aac" and sample_rate > AAC_MAX_SAMPLE_RATE:
                # Native AAC encoder maxes out at 96kHz
                sample_rate = AAC_MAX_SAMPLE_RATE

            audio_bitrate_k = max(64, min(512, int(exp.get("audio_bitrate_kbps", 320))))

            # Ensure output extension matches codec compatibility
            out_file = Path(job.output_path)
            if audio_codec_key.startswith("pcm") and out_file.suffix.lower() == ".mp4":
                out_file = out_file.with_suffix(".mov")
                job.output_path = str(out_file)
            out_file.parent.mkdir(parents=True, exist_ok=True)

            # Prepare custom font directory if user selected a custom font file
            fonts_dir_opt = ""
            if font_info and font_info.get("is_custom") and Path(font_info["path"]).exists():
                fonts_dir = work_dir / "fonts"
                fonts_dir.mkdir(exist_ok=True)
                shutil.copy2(font_info["path"], fonts_dir / Path(font_info["path"]).name)
                fonts_dir_opt = ":fontsdir=fonts"

            # Generate ASS subtitle file inside work_dir (so relative path avoids Windows escaping issues)
            lyrics = payload.get("lyrics") or []
            style_cfg = payload.get("style") or {}
            lyric_offset_ms = int(payload.get("lyric_offset_ms", 0))
            has_lyrics = len(lyrics) > 0
            if has_lyrics:
                generate_ass_file(
                    output_path=work_dir / "subtitles.ass",
                    lines=lyrics,
                    style_cfg=style_cfg,
                    out_w=out_w,
                    out_h=out_h,
                    total_duration=target_duration,
                    lyric_offset_ms=lyric_offset_ms,
                )

            # Build FFmpeg input arguments
            cmd: list[str] = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-progress", "pipe:1"]

            if is_image_bg:
                cmd += ["-loop", "1", "-framerate", str(fps), "-i", bg_path]
            else:
                if duration_mode == "match_audio_loop" and bg_duration > 0 and bg_duration < target_duration:
                    cmd += ["-stream_loop", "-1", "-i", bg_path]
                else:
                    cmd += ["-i", bg_path]

            if audio_source == "separate":
                cmd += ["-i", audio_path]

            # Build video filter chain
            bg_fit = exp.get("bg_fit", "cover")
            vfilters: list[str] = []

            if bg_fit == "contain":
                vfilters.append(
                    f"scale={out_w}:{out_h}:force_original_aspect_ratio=decrease,"
                    f"pad={out_w}:{out_h}:(ow-iw)/2:(oh-ih)/2:color=black"
                )
            elif bg_fit == "stretch":
                vfilters.append(f"scale={out_w}:{out_h}")
            else:
                # Default: cover & center crop
                vfilters.append(
                    f"scale={out_w}:{out_h}:force_original_aspect_ratio=increase,"
                    f"crop={out_w}:{out_h}"
                )

            # Normalize input pixel format to 8-bit 4:2:0 color right after scaling
            # so gblur, drawbox, tpad, and ass always process full color cleanly.
            vfilters.append("format=yuv420p")

            bg_blur = float(exp.get("bg_blur", 0))
            if bg_blur > 0:
                vfilters.append(f"gblur=sigma={min(40.0, bg_blur):.1f}")

            bg_dim = float(exp.get("bg_dim", 0))
            if bg_dim > 0:
                alpha = max(0.0, min(0.85, bg_dim / 100.0))
                factor = 1.0 - alpha
                # Use lutyuv instead of drawbox: in yuv420p, FFmpeg's drawbox blends
                # subsampled U/V chroma 4 times per 2x2 block ((1-a)^4), turning the
                # video grayscale! lutyuv scales Y/U/V linearly just like RGB alpha.
                vfilters.append(
                    f"lutyuv=y=16+(val-16)*{factor:.3f}"
                    f":u=128+(val-128)*{factor:.3f}"
                    f":v=128+(val-128)*{factor:.3f}"
                )

            if not is_image_bg and duration_mode == "match_audio_freeze" and bg_duration > 0 and bg_duration < target_duration:
                pad_s = round(target_duration - bg_duration + 0.5, 2)
                vfilters.append(f"tpad=stop_mode=clone:stop_duration={pad_s}")

            vfilters.append(f"fps={fps}")
            if has_lyrics:
                vfilters.append(f"ass=subtitles.ass{fonts_dir_opt}")

            # Video codec & quality settings
            vcodec = exp.get("video_codec", "libx264")
            quality_key = exp.get("video_quality", "high")
            q_preset = VIDEO_QUALITY_PRESETS.get(quality_key, VIDEO_QUALITY_PRESETS["high"])
            v_bitrate_mbps = max(2, min(200, int(exp.get("video_bitrate_mbps", 20))))

            # Intel QSV natively requires NV12 surface format; forcing yuv420p into QSV
            # can trigger driver/surface chroma bugs on Intel Arc GPUs.
            is_qsv = "qsv" in vcodec
            out_pix_fmt = "nv12" if is_qsv else "yuv420p"
            vfilters.append(f"format={out_pix_fmt}")

            cmd += ["-vf", ",".join(vfilters)]

            # Stream mapping
            cmd += ["-map", "0:v:0"]
            if audio_source == "separate":
                cmd += ["-map", "1:a:0"]
            else:
                cmd += ["-map", "0:a:0"]

            cmd += ["-c:v", vcodec, "-pix_fmt", out_pix_fmt]
            cmd += [
                "-color_range", "tv",
                "-colorspace", "bt709",
                "-color_primaries", "bt709",
                "-color_trc", "bt709",
            ]

            if vcodec in ("libx264", "libx265"):
                cmd += ["-preset", exp.get("encode_speed", "medium")]
                if quality_key == "bitrate":
                    cmd += ["-b:v", f"{v_bitrate_mbps}M", "-maxrate", f"{int(v_bitrate_mbps * 1.5)}M", "-bufsize", f"{v_bitrate_mbps * 2}M"]
                else:
                    cmd += ["-crf", str(q_preset["crf"])]
            elif "nvenc" in vcodec:
                cmd += ["-preset", "p4"]
                if quality_key == "bitrate":
                    cmd += ["-b:v", f"{v_bitrate_mbps}M"]
                else:
                    cmd += ["-rc", "vbr", "-cq", str(q_preset["nvenc_cq"]), "-b:v", "0"]
            elif is_qsv:
                cmd += ["-preset", "medium"]
                if vcodec == "h264_qsv":
                    cmd += ["-profile:v", "high"]
                if quality_key == "bitrate":
                    cmd += ["-b:v", f"{v_bitrate_mbps}M", "-maxrate", f"{int(v_bitrate_mbps * 1.5)}M"]
                else:
                    cmd += ["-global_quality", str(q_preset["nvenc_cq"])]
            else:
                cmd += ["-b:v", f"{v_bitrate_mbps}M"]

            # Audio codec & sample rate settings
            cmd += ["-c:a", ffmpeg_acodec, "-ar", str(sample_rate), "-ac", "2"]
            if audio_codec_key == "aac":
                cmd += ["-b:a", f"{audio_bitrate_k}k"]

            # Duration cap
            cmd += ["-t", f"{target_duration:.3f}"]

            if out_file.suffix.lower() == ".mp4":
                cmd += ["-movflags", "+faststart"]

            cmd.append(str(out_file))
            job.command_preview = " ".join(cmd)
            job.message = f"正在渲染 {out_w}×{out_h} @ {fps}fps ..."

            proc = subprocess.Popen(
                cmd,
                cwd=str(work_dir),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                **_no_window_kwargs(),
            )
            job.process = proc

            stderr_lines: list[str] = []

            def _drain_stderr() -> None:
                if proc.stderr:
                    for err_line in proc.stderr:
                        stderr_lines.append(err_line.strip())

            err_thread = threading.Thread(target=_drain_stderr, daemon=True)
            err_thread.start()

            if proc.stdout:
                for line in proc.stdout:
                    if job.cancelled:
                        break
                    line = line.strip()
                    if line.startswith("out_time_us="):
                        val_str = line.split("=", 1)[1].strip()
                        if val_str.isdigit():
                            cur_sec = int(val_str) / 1_000_000.0
                            pct = min(99.5, (cur_sec / max(0.1, target_duration)) * 100.0)
                            job.progress = pct
                            job.message = (
                                f"正在渲染 {out_w}×{out_h} @ {fps}fps — "
                                f"{cur_sec:.1f}s / {target_duration:.1f}s ({pct:.1f}%)"
                            )
                    elif line == "progress=end":
                        job.progress = 100.0

            ret = proc.wait()
            err_thread.join(timeout=2)

            if job.cancelled:
                job.status = "cancelled"
                job.message = "已取消导出"
                if out_file.exists():
                    try:
                        out_file.unlink()
                    except OSError:
                        pass
            elif ret == 0 and out_file.exists():
                job.progress = 100.0
                job.status = "done"
                size_mb = out_file.stat().st_size / (1024 * 1024)
                job.message = f"导出完成！文件大小 {size_mb:.1f} MB"
            else:
                job.status = "error"
                err_tail = " | ".join(l for l in stderr_lines[-5:] if l)
                job.error = err_tail or f"FFmpeg 渲染失败 (退出码 {ret})"
                job.message = "导出失败"

        except Exception as exc:
            job.status = "error"
            job.error = str(exc)
            job.message = "导出失败"
        finally:
            job.finished_at = time.time()
            shutil.rmtree(work_dir, ignore_errors=True)
