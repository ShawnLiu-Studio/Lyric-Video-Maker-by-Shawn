"""
LRC & Enhanced LRC parser for Lyric Video Maker by Shawn.

Features:
- Automatic text encoding detection (UTF-8, UTF-8-BOM, GB18030/GBK, UTF-16, Big5)
- Standard LRC timestamps: [mm:ss.xx], [mm:ss.xxx], [mm:ss:xx], [hh:mm:ss.xx]
- Multiple timestamps on a single line: [00:12.00][01:20.50]Chorus line
- Enhanced LRC word-level timestamps: <00:12.00>Word <00:12.50>Next
- Bilingual LRC merging (lines sharing the same timestamp become text + sub_text)
- Metadata extraction ([ti:], [ar:], [al:], [offset:])
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

# Matches [mm:ss.xx], [mm:ss.xxx], [mm:ss:xx], or [mm:ss]
LINE_TIME_RE = re.compile(r"\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]")

# Matches enhanced LRC word tags: <mm:ss.xx>
WORD_TIME_RE = re.compile(r"<(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?>")

# Matches metadata tags like [ti:Title], [ar:Artist], [offset:500]
META_TAG_RE = re.compile(r"^\[([a-zA-Z]+):(.*)\]$")


def _parse_timestamp(minutes: str, seconds: str, fraction: str | None) -> float:
    """Convert timestamp regex groups into seconds (float)."""
    mins = int(minutes)
    secs = int(seconds)
    frac_sec = 0.0
    if fraction:
        if len(fraction) == 1:
            frac_sec = int(fraction) / 10.0
        elif len(fraction) == 2:
            frac_sec = int(fraction) / 100.0
        else:
            frac_sec = int(fraction[:3]) / 1000.0
    return mins * 60.0 + secs + frac_sec


def read_text_auto_encoding(file_path: str | Path) -> tuple[str, str]:
    """Read a text file trying common Chinese and international encodings."""
    raw = Path(file_path).read_bytes()
    encodings = ["utf-8-sig", "utf-8", "utf-16", "gb18030", "big5", "shift_jis", "latin-1"]
    for enc in encodings:
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8-replace"


def _parse_word_segments(raw_text: str, line_start: float) -> tuple[str, list[dict[str, Any]]]:
    """
    Parse enhanced LRC word timestamps if present.
    Returns (plain_text, words_list).
    """
    matches = list(WORD_TIME_RE.finditer(raw_text))
    if not matches:
        return raw_text.strip(), []

    words: list[dict[str, Any]] = []
    plain_parts: list[str] = []

    # Prefix before the first <timestamp>
    prefix = raw_text[: matches[0].start()]
    if prefix:
        plain_parts.append(prefix)
        words.append({"start": line_start, "end": line_start, "text": prefix})

    for idx, m in enumerate(matches):
        w_start = _parse_timestamp(m.group(1), m.group(2), m.group(3))
        seg_start = m.end()
        seg_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(raw_text)
        seg_text = raw_text[seg_start:seg_end]
        if seg_text:
            plain_parts.append(seg_text)
            words.append({"start": w_start, "end": w_start, "text": seg_text})

    # Fill word end times from the next word's start time
    for idx in range(len(words) - 1):
        words[idx]["end"] = max(words[idx]["start"], words[idx + 1]["start"])

    plain = "".join(plain_parts).strip()
    return plain, words


def parse_lrc_text(content: str) -> dict[str, Any]:
    """
    Parse LRC string content into structured metadata and sorted lyric lines.

    Each line dict has:
      - start: float (seconds)
      - end: float (seconds)
      - text: str (primary lyric text)
      - sub_text: str (optional translation / bilingual second line)
      - words: list[{start, end, text}] (non-empty for enhanced LRC)
    """
    metadata: dict[str, str] = {}
    lrc_offset_ms = 0
    raw_entries: list[dict[str, Any]] = []

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        time_matches = list(LINE_TIME_RE.finditer(line))
        if not time_matches:
            meta_match = META_TAG_RE.match(line)
            if meta_match:
                key = meta_match.group(1).lower()
                val = meta_match.group(2).strip()
                metadata[key] = val
                if key == "offset":
                    try:
                        lrc_offset_ms = int(val)
                    except ValueError:
                        pass
            continue

        # Text after the last [mm:ss.xx] tag
        lyric_body = line[time_matches[-1].end():].strip()
        for m in time_matches:
            ts = _parse_timestamp(m.group(1), m.group(2), m.group(3))
            plain_text, words = _parse_word_segments(lyric_body, ts)
            raw_entries.append({
                "start": ts,
                "text": plain_text,
                "words": words,
            })

    # Apply embedded [offset:] tag (standard LRC: positive offset shifts lyrics earlier)
    if lrc_offset_ms != 0:
        shift = -lrc_offset_ms / 1000.0
        for entry in raw_entries:
            entry["start"] = max(0.0, entry["start"] + shift)
            for w in entry["words"]:
                w["start"] = max(0.0, w["start"] + shift)
                w["end"] = max(0.0, w["end"] + shift)

    # Stable sort by timestamp
    raw_entries.sort(key=lambda item: item["start"])

    # Merge bilingual entries sharing nearly identical timestamps (<= 0.02s)
    merged: list[dict[str, Any]] = []
    for entry in raw_entries:
        if (
            merged
            and abs(entry["start"] - merged[-1]["start"]) <= 0.02
            and entry["text"]
            and merged[-1]["text"]
            and not merged[-1]["sub_text"]
        ):
            merged[-1]["sub_text"] = entry["text"]
            continue

        merged.append({
            "start": round(entry["start"], 3),
            "end": round(entry["start"] + 4.0, 3),
            "text": entry["text"],
            "sub_text": "",
            "words": entry["words"],
        })

    # Compute end times from the next entry's start time
    for i in range(len(merged)):
        if i + 1 < len(merged):
            next_start = merged[i + 1]["start"]
            # Cap single line duration to at most 12 seconds if followed by a long gap,
            # unless the next line is an explicit empty timestamp marker.
            if merged[i + 1]["text"] == "":
                merged[i]["end"] = max(merged[i]["start"] + 0.2, next_start)
            else:
                merged[i]["end"] = max(merged[i]["start"] + 0.2, next_start)
        else:
            merged[i]["end"] = round(merged[i]["start"] + 5.0, 3)

        # Finalize last word's end time if enhanced LRC
        if merged[i]["words"]:
            merged[i]["words"][-1]["end"] = max(
                merged[i]["words"][-1]["start"] + 0.1,
                merged[i]["end"],
            )

    # Remove empty placeholder lines (they already served as end markers!)
    final_lines = [item for item in merged if item["text"].strip() != ""]

    return {
        "metadata": metadata,
        "lrc_offset_ms": lrc_offset_ms,
        "has_bilingual": any(bool(item["sub_text"]) for item in final_lines),
        "has_word_timing": any(bool(item["words"]) for item in final_lines),
        "lines": final_lines,
    }


def parse_lrc_file(file_path: str | Path) -> dict[str, Any]:
    """Read and parse an LRC file from disk."""
    content, encoding = read_text_auto_encoding(file_path)
    result = parse_lrc_text(content)
    result["encoding"] = encoding
    result["file_path"] = str(file_path)
    result["file_name"] = Path(file_path).name
    return result
