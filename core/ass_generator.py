"""
ASS (Advanced SubStation Alpha) subtitle generator for Lyric Video Maker by Shawn.

Why ASS?
- Native vector rendering via FFmpeg's libass at any resolution (up to 4K 60Hz).
- Supports all installed Windows fonts and custom .ttf/.otf font files.
- Supports smooth fade-in/fade-out, karaoke sweep, double-line preview,
  bilingual sub-lines, outlines, shadows, and translucent background boxes.

Coordinate System:
- PlayResX / PlayResY match the actual output video resolution.
- User style sizes (font_size, outline, shadow, margins) are authored against a
  1080p reference height and scaled automatically by (out_h / 1080.0), so 720p,
  1080p, 2K, and 4K exports all preserve identical visual proportions.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def hex_to_ass_color(hex_color: str, alpha_0_to_1: float = 1.0) -> str:
    """
    Convert CSS hex color (#RRGGBB) + opacity (0.0 transparent .. 1.0 opaque)
    to ASS &HAABBGGRR format (note: in ASS, 00 is opaque and FF is transparent).
    """
    c = (hex_color or "#FFFFFF").strip().lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    if len(c) != 6:
        c = "FFFFFF"
    r, g, b = c[0:2].upper(), c[2:4].upper(), c[4:6].upper()
    alpha_clamped = max(0.0, min(1.0, float(alpha_0_to_1)))
    ass_alpha = int(round((1.0 - alpha_clamped) * 255))
    return f"&H{ass_alpha:02X}{b}{g}{r}"


def format_ass_time(seconds: float) -> str:
    """Format seconds into ASS timestamp H:MM:SS.cc (centiseconds)."""
    t = max(0.0, float(seconds))
    total_cs = int(round(t * 100))
    cs = total_cs % 100
    total_sec = total_cs // 100
    sec = total_sec % 60
    total_min = total_sec // 60
    mins = total_min % 60
    hrs = total_min // 60
    return f"{hrs}:{mins:02d}:{sec:02d}.{cs:02d}"


def escape_ass_text(text: str) -> str:
    """Escape special characters for ASS dialogue text."""
    return (
        text.replace("\\", r"\\")
        .replace("{", r"\{")
        .replace("}", r"\}")
        .replace("\n", r"\N")
    )


def _alignment_code(preset: str, h_align: str) -> int:
    """
    Return ASS numpad alignment code:
    Bottom: 1 (left), 2 (center), 3 (right)
    Middle: 4 (left), 5 (center), 6 (right)
    Top:    7 (left), 8 (center), 9 (right)
    """
    col = {"left": 0, "center": 1, "right": 2}.get(h_align, 1)
    if preset in ("center_scroll", "minimal_fade"):
        return 4 + col
    return 1 + col


def _build_karaoke_text(line: dict[str, Any], duration_s: float) -> str:
    """Build ASS \\kf karaoke tags for either enhanced word-timed LRC or whole-line sweep."""
    words = line.get("words") or []
    if words:
        parts: list[str] = []
        for w in words:
            w_dur_cs = max(1, int(round(max(0.05, w["end"] - w["start"]) * 100)))
            parts.append(f"{{\\kf{w_dur_cs}}}{escape_ass_text(w['text'])}")
        return "".join(parts)

    total_cs = max(10, int(round(max(0.2, duration_s) * 100)))
    return f"{{\\kf{total_cs}}}{escape_ass_text(line['text'])}"


def generate_ass_file(
    output_path: str | Path,
    lines: list[dict[str, Any]],
    style_cfg: dict[str, Any],
    out_w: int,
    out_h: int,
    total_duration: float,
    lyric_offset_ms: int = 0,
) -> Path:
    """
    Generate a complete .ass subtitle file matching the user's style config.
    """
    scale = out_h / 1080.0
    preset = style_cfg.get("preset", "bottom_single")
    font_name = style_cfg.get("font_family", "Microsoft YaHei") or "Microsoft YaHei"
    font_size = max(12, int(round(float(style_cfg.get("font_size", 56)) * scale)))
    sub_font_size = max(10, int(round(font_size * 0.72)))
    bold = -1 if style_cfg.get("bold", True) else 0
    italic = -1 if style_cfg.get("italic", False) else 0

    primary_hex = style_cfg.get("primary_color", "#FFFFFF")
    secondary_hex = style_cfg.get("secondary_color", "#FFD166")
    outline_hex = style_cfg.get("outline_color", "#000000")
    bg_box_enabled = bool(style_cfg.get("bg_box_enabled", False))
    bg_box_opacity = float(style_cfg.get("bg_box_opacity", 0.55))

    outline_w = round(float(style_cfg.get("outline_width", 3.0)) * scale, 2)
    shadow_d = round(float(style_cfg.get("shadow_depth", 2.0)) * scale, 2)
    letter_spacing = round(float(style_cfg.get("letter_spacing", 1.0)) * scale, 2)
    margin_v = int(round(float(style_cfg.get("margin_v", 80)) * scale))
    margin_h = int(round(float(style_cfg.get("margin_h", 72)) * scale))
    h_align = style_cfg.get("h_align", "center")
    fade_ms = max(0, int(style_cfg.get("fade_ms", 180)))

    align = _alignment_code(preset, h_align)
    border_style = 3 if bg_box_enabled else 1

    # Colors
    c_primary = hex_to_ass_color(primary_hex, 1.0)
    c_secondary = hex_to_ass_color(secondary_hex, 1.0)
    c_outline = hex_to_ass_color(outline_hex, 0.92)
    c_back = hex_to_ass_color("#000000", bg_box_opacity if bg_box_enabled else 0.55)

    # For karaoke: SecondaryColour is before-highlight, PrimaryColour is after-highlight!
    if preset == "karaoke":
        main_primary = c_secondary
        main_secondary = c_primary
    else:
        main_primary = c_primary
        main_secondary = c_secondary

    c_dim = hex_to_ass_color(primary_hex, 0.45)
    c_sub = hex_to_ass_color(secondary_hex, 0.88)

    header = [
        "[Script Info]",
        "Title: Lyric Video Maker by Shawn",
        "ScriptType: v4.00+",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        f"PlayResX: {out_w}",
        f"PlayResY: {out_h}",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
        "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Main,{font_name},{font_size},{main_primary},{main_secondary},{c_outline},{c_back},"
        f"{bold},{italic},0,0,100,100,{letter_spacing},0,{border_style},{outline_w},{shadow_d},"
        f"{align},{margin_h},{margin_h},{margin_v},1",
        f"Style: Sub,{font_name},{sub_font_size},{c_sub},{c_sub},{c_outline},{c_back},"
        f"0,{italic},0,0,100,100,{letter_spacing},0,{border_style},{max(1.0, round(outline_w * 0.8, 2))},"
        f"{max(0.0, round(shadow_d * 0.8, 2))},{align},{margin_h},{margin_h},{max(8, margin_v - int(font_size * 0.85))},1",
        f"Style: Dim,{font_name},{sub_font_size},{c_dim},{c_dim},{c_outline},{c_back},"
        f"0,{italic},0,0,100,100,{letter_spacing},0,{border_style},{max(1.0, round(outline_w * 0.75, 2))},"
        f"{max(0.0, round(shadow_d * 0.75, 2))},{align},{margin_h},{margin_h},{margin_v},1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]

    # Apply global user time offset
    offset_s = lyric_offset_ms / 1000.0
    shifted: list[dict[str, Any]] = []
    for item in lines:
        s = max(0.0, float(item["start"]) + offset_s)
        e = max(s + 0.15, float(item["end"]) + offset_s)
        if total_duration > 0:
            if s >= total_duration:
                continue
            e = min(e, total_duration)
        new_words = []
        for w in item.get("words") or []:
            ws = max(0.0, float(w["start"]) + offset_s)
            we = max(ws + 0.05, float(w["end"]) + offset_s)
            new_words.append({"start": ws, "end": we, "text": w["text"]})
        shifted.append({
            "start": s,
            "end": e,
            "text": item["text"],
            "sub_text": item.get("sub_text", ""),
            "words": new_words,
        })

    events: list[str] = []
    fad_tag = f"\\fad({fade_ms},{fade_ms})" if fade_ms > 0 else ""

    for idx, line in enumerate(shifted):
        start_str = format_ass_time(line["start"])
        end_str = format_ass_time(line["end"])
        dur = line["end"] - line["start"]
        main_txt = escape_ass_text(line["text"])
        sub_txt = escape_ass_text(line["sub_text"]) if line["sub_text"] else ""

        if preset == "bottom_single":
            if sub_txt:
                body = f"{{{fad_tag}}}{main_txt}\\N{{\\fs{sub_font_size}\\c{c_sub}}}{sub_txt}"
            else:
                body = f"{{{fad_tag}}}{main_txt}" if fad_tag else main_txt
            events.append(f"Dialogue: 1,{start_str},{end_str},Main,,0,0,0,,{body}")

        elif preset == "bottom_double":
            # Current line in highlight color + next line (or bilingual translation) dimmed below
            next_txt = sub_txt
            if not next_txt and idx + 1 < len(shifted):
                next_txt = escape_ass_text(shifted[idx + 1]["text"])
            if next_txt:
                body = (
                    f"{{{fad_tag}}}{main_txt}\\N"
                    f"{{\\fs{sub_font_size}\\c{c_dim}\\b0}}{next_txt}"
                )
            else:
                body = f"{{{fad_tag}}}{main_txt}" if fad_tag else main_txt
            events.append(f"Dialogue: 1,{start_str},{end_str},Main,,0,0,0,,{body}")

        elif preset == "center_scroll":
            # Show previous (dim), current (bright & bold), next (dim) centered vertically
            cx = out_w // 2
            cy = out_h // 2
            step_y = int(round(font_size * 1.65))
            pos_x = margin_h if h_align == "left" else (out_w - margin_h if h_align == "right" else cx)

            if idx > 0:
                prev_txt = escape_ass_text(shifted[idx - 1]["text"])
                events.append(
                    f"Dialogue: 0,{start_str},{end_str},Dim,,0,0,0,,"
                    f"{{\\pos({pos_x},{cy - step_y}){fad_tag}}}{prev_txt}"
                )

            cur_body = main_txt
            if sub_txt:
                cur_body = f"{main_txt}\\N{{\\fs{sub_font_size}\\c{c_sub}\\b0}}{sub_txt}"
            events.append(
                f"Dialogue: 2,{start_str},{end_str},Main,,0,0,0,,"
                f"{{\\pos({pos_x},{cy}){fad_tag}}}{cur_body}"
            )

            if idx + 1 < len(shifted):
                next_txt = escape_ass_text(shifted[idx + 1]["text"])
                events.append(
                    f"Dialogue: 0,{start_str},{end_str},Dim,,0,0,0,,"
                    f"{{\\pos({pos_x},{cy + step_y}){fad_tag}}}{next_txt}"
                )

        elif preset == "karaoke":
            k_body = _build_karaoke_text(line, dur)
            prefix = f"{{{fad_tag}}}" if fad_tag else ""
            if sub_txt:
                body = f"{prefix}{k_body}\\N{{\\fs{sub_font_size}\\c{c_sub}\\b0}}{sub_txt}"
            else:
                body = f"{prefix}{k_body}"
            events.append(f"Dialogue: 1,{start_str},{end_str},Main,,0,0,0,,{body}")

        elif preset == "minimal_fade":
            slow_fade = max(fade_ms, 320)
            body = f"{{\\fad({slow_fade},{slow_fade})}}{main_txt}"
            if sub_txt:
                body += f"\\N{{\\fs{sub_font_size}\\c{c_sub}\\b0}}{sub_txt}"
            events.append(f"Dialogue: 1,{start_str},{end_str},Main,,0,0,0,,{body}")

        else:
            body = f"{{{fad_tag}}}{main_txt}" if fad_tag else main_txt
            events.append(f"Dialogue: 1,{start_str},{end_str},Main,,0,0,0,,{body}")

    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(header + events) + "\n", encoding="utf-8-sig")
    return out_path
