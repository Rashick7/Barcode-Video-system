"""Input validation. Serial numbers are ALWAYS strings (leading zeros are significant)."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Tuple

from config import VIDEO_EXTENSIONS
from .errors import ValidationError, VideoFileError

MAX_SERIAL_LENGTH = 64
MAX_NAME_LENGTH = 100

# letters/digits first, then letters/digits . _ - ; may not end with a dot
SERIAL_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,62}[A-Za-z0-9_-])?$")
_INVALID_NAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f​-‏  ﻿]")
_URL_LIKE = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.\-]*://|upi:)", re.IGNORECASE)
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def clean_text(raw) -> str:
    """Remove control characters and surrounding whitespace (keeps leading zeros)."""
    if raw is None:
        return ""
    return _CONTROL_CHARS.sub("", str(raw)).replace(" ", " ").strip()


def is_upi_payload(text: str) -> bool:
    return text.lower().startswith("upi:")


def is_url_like(text: str) -> bool:
    return bool(_URL_LIKE.match(text))


def _is_reserved(name: str) -> bool:
    return name.split(".")[0].upper() in _RESERVED


def validate_serial(raw) -> str:
    serial = clean_text(raw)
    if not serial:
        raise ValidationError("Please enter the S.No.")
    if len(serial) > MAX_SERIAL_LENGTH:
        raise ValidationError(f"The S.No is too long (maximum {MAX_SERIAL_LENGTH} characters).")
    if not SERIAL_RE.match(serial):
        raise ValidationError(
            "The S.No may contain only letters, digits, '-', '_' and '.' (no spaces; "
            "it must start with a letter or digit and may not end with a dot)."
        )
    if _is_reserved(serial):
        raise ValidationError("That S.No is a reserved system name and cannot be used.")
    return serial


def validate_video_name(raw) -> str:
    name = clean_text(raw)
    if not name:
        raise ValidationError("Please enter the video name.")
    if len(name) > MAX_NAME_LENGTH:
        raise ValidationError(f"The video name is too long (maximum {MAX_NAME_LENGTH} characters).")
    if _INVALID_NAME_CHARS.search(name):
        raise ValidationError('The video name cannot contain any of these characters:  < > : " / \\ | ? *')
    if name.endswith("."):
        raise ValidationError("The video name cannot end with a dot.")
    if _is_reserved(name):
        raise ValidationError("That video name is a reserved system name and cannot be used.")
    return name


def sniff_video_signature(path: Path, ext: str) -> bool:
    """Cheap container check so obviously wrong files are rejected early."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(16)
    except OSError:
        return False
    if len(head) < 12:
        return False
    if ext in (".mp4", ".mov"):
        return head[4:8] in (b"ftyp", b"moov", b"mdat", b"free", b"wide", b"skip", b"pnot")
    if ext == ".avi":
        return head[0:4] == b"RIFF" and head[8:12] == b"AVI "
    if ext == ".mkv":
        return head[0:4] == b"\x1a\x45\xdf\xa3"
    return False


def validate_video_file(raw_path) -> Tuple[Path, str]:
    """Return (path, normalised extension like '.mp4')."""
    if raw_path is None or not str(raw_path).strip():
        raise ValidationError("Please select a video file.")
    path = Path(str(raw_path).strip())
    ext = path.suffix.lower()
    if ext not in VIDEO_EXTENSIONS:
        raise VideoFileError("Unsupported file type. Please choose an MP4, AVI, MOV or MKV video.")
    if not path.is_file():
        raise VideoFileError("The selected video file was not found.")
    try:
        size = path.stat().st_size
        with open(path, "rb"):
            pass
    except PermissionError as exc:
        raise VideoFileError("The selected video file cannot be read (permission denied).", detail=repr(exc)) from exc
    except OSError as exc:
        raise VideoFileError("The selected video file cannot be read.", detail=repr(exc)) from exc
    if size == 0:
        raise VideoFileError("The selected video file is empty.")
    if not sniff_video_signature(path, ext):
        raise VideoFileError(
            f"This file does not look like a valid {ext[1:].upper()} video (it may be corrupted or renamed)."
        )
    return path, ext


def format_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"
