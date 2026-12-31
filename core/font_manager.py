"""
Windows Font Manager for Lyric Video Maker by Shawn.

Scans Windows system & user installed fonts via the registry so that:
1. The UI can display friendly font names (including Chinese fonts like 微软雅黑, 黑体, 楷体).
2. The local HTTP server can serve the actual font file to HTML5 Canvas via @font-face
   so the live preview matches the rendered FFmpeg/libass video.
3. Users can also import any custom .ttf/.otf font file.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

try:
    import winreg
except ImportError:  # pragma: no cover
    winreg = None

from .config import FONT_EXTENSIONS

# Priority Chinese & common studio fonts shown at the top of the selector
PREFERRED_FONTS = [
    ("Microsoft YaHei", "微软雅黑 (Microsoft YaHei)"),
    ("Microsoft YaHei UI", "微软雅黑 UI (Microsoft YaHei UI)"),
    ("SimHei", "黑体 (SimHei)"),
    ("SimSun", "宋体 (SimSun)"),
    ("KaiTi", "楷体 (KaiTi)"),
    ("FangSong", "仿宋 (FangSong)"),
    ("DengXian", "等线 (DengXian)"),
    ("Noto Sans SC", "思源黑体 (Noto Sans SC)"),
    ("Source Han Sans CN", "思源黑体 (Source Han Sans CN)"),
    ("Arial", "Arial"),
    ("Segoe UI", "Segoe UI"),
    ("Times New Roman", "Times New Roman"),
    ("Georgia", "Georgia"),
    ("Impact", "Impact"),
]

# Clean common Windows registry suffixes like " (TrueType)" or " & Microsoft YaHei UI"
SUFFIX_RE = re.compile(r"\s*\((TrueType|OpenType|All res)\)\s*$", re.IGNORECASE)


def _clean_font_name(reg_name: str) -> str:
    name = SUFFIX_RE.sub("", reg_name).strip()
    if "&" in name:
        name = name.split("&")[0].strip()
    return name


def _resolve_font_path(value: str, font_dir: Path) -> Path | None:
    p = Path(value)
    if p.is_absolute() and p.exists():
        return p
    candidate = font_dir / value
    if candidate.exists():
        return candidate
    return None


class FontManager:
    """Caches discovered system fonts and supports registering custom font files."""

    def __init__(self) -> None:
        self._fonts: dict[str, dict[str, Any]] = {}
        self._by_id: dict[str, dict[str, Any]] = {}
        self.refresh()

    def refresh(self) -> list[dict[str, Any]]:
        self._fonts.clear()
        self._by_id.clear()

        win_fonts_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        user_fonts_dir = (
            Path(os.environ.get("LOCALAPPDATA", ""))
            / "Microsoft"
            / "Windows"
            / "Fonts"
        )

        reg_sources = []
        if winreg is not None:
            reg_sources = [
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts", win_fonts_dir),
                (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts", user_fonts_dir),
            ]

        for hive, subkey, base_dir in reg_sources:
            try:
                with winreg.OpenKey(hive, subkey) as key:
                    count = winreg.QueryInfoKey(key)[1]
                    for i in range(count):
                        reg_name, reg_val, _ = winreg.EnumValue(key, i)
                        if not isinstance(reg_val, str):
                            continue
                        font_path = _resolve_font_path(reg_val, base_dir)
                        if not font_path or font_path.suffix.lower() not in FONT_EXTENSIONS:
                            continue

                        family = _clean_font_name(reg_name)
                        if not family:
                            continue

                        # Skip italic/bold variants if base family already exists
                        lower_name = family.lower()
                        is_variant = any(
                            lower_name.endswith(sfx)
                            for sfx in (" bold", " italic", " bold italic", " light", " semibold")
                        )
                        if is_variant and family in self._fonts:
                            continue

                        if family not in self._fonts:
                            font_id = f"sys_{len(self._fonts)}"
                            entry = {
                                "id": font_id,
                                "family": family,
                                "label": family,
                                "path": str(font_path),
                                "is_custom": False,
                                "priority": 999,
                            }
                            self._fonts[family] = entry
                            self._by_id[font_id] = entry
            except OSError:
                continue

        # Assign friendly Chinese labels and sort priority for preferred fonts
        for idx, (pref_family, pref_label) in enumerate(PREFERRED_FONTS):
            for family, entry in self._fonts.items():
                if family.lower() == pref_family.lower():
                    entry["label"] = pref_label
                    entry["priority"] = idx
                    break

        return self.list_fonts()

    def register_custom_font(self, font_path: str | Path) -> dict[str, Any]:
        """Register a user-selected .ttf/.otf font file."""
        p = Path(font_path)
        if not p.exists() or p.suffix.lower() not in FONT_EXTENSIONS:
            raise ValueError(f"不支持或不存在的字体文件: {font_path}")

        family = p.stem
        font_id = f"custom_{abs(hash(str(p))) % 1000000}"
        entry = {
            "id": font_id,
            "family": family,
            "label": f"[自定义] {family}",
            "path": str(p),
            "is_custom": True,
            "priority": -1,
        }
        self._fonts[family] = entry
        self._by_id[font_id] = entry
        return entry

    def list_fonts(self) -> list[dict[str, Any]]:
        items = list(self._fonts.values())
        items.sort(key=lambda x: (x["priority"], x["label"].lower()))
        return items

    def get_by_id(self, font_id: str) -> dict[str, Any] | None:
        return self._by_id.get(font_id)

    def get_by_family(self, family: str) -> dict[str, Any] | None:
        if family in self._fonts:
            return self._fonts[family]
        low = family.lower()
        for k, v in self._fonts.items():
            if k.lower() == low:
                return v
        return None
