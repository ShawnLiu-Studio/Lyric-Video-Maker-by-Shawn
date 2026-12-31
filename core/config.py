"""
Central configuration, supported formats, and export presets for
Lyric Video Maker by Shawn.

All constants are centralized here so that both the backend and other AI
assistants can easily add new formats, presets, aspect ratios, or styles.
"""

from pathlib import Path

APP_NAME = "Lyric Video Maker by Shawn"
APP_VERSION = "1.0.0"

# Project root directory
BASE_DIR = Path(__file__).resolve().parent.parent
BIN_DIR = BASE_DIR / "bin"
WEB_DIR = BASE_DIR / "web"
TEMP_DIR = BASE_DIR / "temp"

# Supported file extensions (all lowercase, with leading dot)
VIDEO_EXTENSIONS = {
    ".mp4", ".mov", ".mkv", ".avi", ".webm",
    ".flv", ".m4v", ".wmv", ".ts", ".mts", ".m2ts",
}

IMAGE_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff",
}

AUDIO_EXTENSIONS = {
    ".mp3", ".wav", ".flac", ".aac", ".m4a",
    ".ogg", ".opus", ".wma", ".aiff", ".aif", ".alac", ".ape", ".wv",
}

LYRIC_EXTENSIONS = {".lrc", ".txt"}
FONT_EXTENSIONS = {".ttf", ".otf", ".ttc"}

# Aspect ratios: key -> (w_ratio, h_ratio, display_label)
ASPECT_RATIOS = {
    "16:9": (16, 9, "16:9 横屏 (B站 / YouTube)"),
    "9:16": (9, 16, "9:16 竖屏 (抖音 / 短视频)"),
    "1:1": (1, 1, "1:1 方形"),
    "4:3": (4, 3, "4:3 经典"),
    "3:4": (3, 4, "3:4 竖版图文"),
    "21:9": (21, 9, "21:9 电影宽银幕"),
    "original": (0, 0, "跟随背景原始比例"),
}

# Quality tier -> short-side / base 16:9 reference dimensions (capped at 4K)
RESOLUTION_TIERS = {
    "720p": {"label": "720P 高清", "base_w": 1280, "base_h": 720, "max_long": 1280},
    "1080p": {"label": "1080P 全高清", "base_w": 1920, "base_h": 1080, "max_long": 1920},
    "1440p": {"label": "2K 超清", "base_w": 2560, "base_h": 1440, "max_long": 2560},
    "2160p": {"label": "4K 极清 (最高)", "base_w": 3840, "base_h": 2160, "max_long": 3840},
}

# Allowed frame rates (max 60 Hz)
ALLOWED_FPS = [24, 25, 30, 48, 50, 60]
MAX_FPS = 60

# Allowed audio sample rates (max 192 kHz)
ALLOWED_SAMPLE_RATES = [44100, 48000, 88200, 96000, 176400, 192000]
MAX_SAMPLE_RATE = 192000
AAC_MAX_SAMPLE_RATE = 96000

# Allowed AAC bitrates (kbps)
ALLOWED_AUDIO_BITRATES = [128, 192, 256, 320, 512]

# Supported audio codecs
AUDIO_CODECS = {
    "aac": {"ffmpeg": "aac", "label": "AAC (高兼容有损，最高96kHz)"},
    "pcm_s16le": {"ffmpeg": "pcm_s16le", "label": "PCM 16-bit (无损，最高192kHz)"},
    "pcm_s24le": {"ffmpeg": "pcm_s24le", "label": "PCM 24-bit (母带无损，最高192kHz)"},
}

# Supported video quality presets (CRF values for libx264/libx265)
VIDEO_QUALITY_PRESETS = {
    "ultra": {"label": "极致画质 (CRF 14)", "crf": 14, "nvenc_cq": 16},
    "high": {"label": "超清推荐 (CRF 18)", "crf": 18, "nvenc_cq": 20},
    "medium": {"label": "标准均衡 (CRF 22)", "crf": 22, "nvenc_cq": 24},
    "compact": {"label": "轻量省空间 (CRF 26)", "crf": 26, "nvenc_cq": 28},
    "bitrate": {"label": "自定义码率模式", "crf": None, "nvenc_cq": None},
}


def compute_output_dimensions(
    tier: str,
    aspect_ratio: str,
    source_w: int = 1920,
    source_h: int = 1080,
) -> tuple[int, int]:
    """
    Compute even-aligned output (width, height) clamped to 4K (3840x2160 / 2160x3840).
    """
    tier_info = RESOLUTION_TIERS.get(tier, RESOLUTION_TIERS["1080p"])
    max_long = tier_info["max_long"]

    if aspect_ratio == "original" and source_w > 0 and source_h > 0:
        rw, rh = source_w, source_h
    else:
        rw, rh, _ = ASPECT_RATIOS.get(aspect_ratio, ASPECT_RATIOS["16:9"])
        if rw <= 0 or rh <= 0:
            rw, rh = 16, 9

    if rw >= rh:
        # Landscape or square: fit longest side to max_long, clamp height <= 2160
        out_w = max_long
        out_h = round(out_w * rh / rw)
        if out_h > 2160:
            out_h = 2160
            out_w = round(out_h * rw / rh)
    else:
        # Portrait: fit longest side to max_long, clamp width <= 2160
        out_h = max_long
        out_w = round(out_h * rw / rh)
        if out_w > 2160:
            out_w = 2160
            out_h = round(out_w * rh / rw)

    # Ensure dimensions are even numbers (required by H.264/H.265 yuv420p)
    out_w = max(2, int(out_w) // 2 * 2)
    out_h = max(2, int(out_h) // 2 * 2)
    return out_w, out_h
