```python
from __future__ import annotations

import json
import os
import queue
import re
import shutil
import sys
import threading
import tkinter as tk
import urllib.error
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from tkinter import filedialog, messagebox
from typing import Any, Callable, Iterator, Optional
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import customtkinter as ctk
import yt_dlp

APP_NAME = "YouTube Downloader"
DEFAULT_DOWNLOAD_DIR = "I:\\YouTube Downloads"

FORMAT_PLACEHOLDER = "Fetch formats to see available options"
MP3_LABEL = "MP3 Audio Only (192kbps)"
PLAYLIST_MODE_SINGLE = "Download Single Video"
PLAYLIST_MODE_FULL = "Load Full Playlist"
PLAYLIST_FORMAT_SPECS = (
    ("1080p MP4", 1080),
    ("720p MP4", 720),
    ("480p MP4", 480),
    ("360p MP4", 360),
)
PLAYLIST_MP3_LABEL = "MP3 Audio Only (192kbps)"

YOUTUBE_PLAYER_CLIENTS = ["android_vr", "ios", "web"]

AUDIO_SELECTOR = "bestaudio/best"
PLAYLIST_VIDEO_SELECTOR = (
    "bestvideo[ext=mp4]+bestaudio[ext=m4a]/"
    "best[ext=mp4]/"
    "bestvideo[ext=mp4]+bestaudio/"
    "bestvideo+bestaudio/"
    "best"
)

FFMPEG_HELP = (
    "FFmpeg was not found.\n\n"
    "FFmpeg is required to merge video + audio into MP4 and to convert audio to MP3.\n\n"
    "Install it on PATH (for example: winget install Gyan.FFmpeg), or place "
    "ffmpeg.exe and ffprobe.exe next to downloader.py or in a 'bin' folder beside "
    "it, then restart the app."
)

# Colors and fonts
BG = "#0b0d12"
CARD = "#141821"
CARD_BORDER = "#252c3b"
INPUT_BG = "#0f131b"
TEXT = "#f3f5f9"
TEXT_SOFT = "#d9dee8"
MUTED = "#98a2b3"
PLACEHOLDER = "#5f6b7d"
ACCENT = "#ff3b30"
ACCENT_HOVER = "#d92d24"
ACCENT_DISABLED = "#522724"
SECONDARY_BUTTON = "#222a3a"
SECONDARY_BUTTON_HOVER = "#2f3950"
SUCCESS = "#42d392"
ERROR_TEXT = "#ff8a80"
TRACK = "#252c3b"

FONT_FAMILY = "Segoe UI"
_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

@dataclass(frozen=True)
class FormatChoice:
    label: str
    kind: str  # "video", "audio", "playlist_video", "playlist_audio"
    format_selector: str

    @property
    def is_playlist(self) -> bool:
        return self.kind.startswith("playlist_")

    @property
    def is_audio(self) -> bool:
        return self.kind in ("audio", "playlist_audio")

@dataclass(frozen=True)
class PlaylistItem:
    url: str
    title: str
    video_id: str = ""

@dataclass(frozen=True)
class FetchResult:
    is_playlist: bool
    title: str
    count: int
    choices: tuple[FormatChoice, ...]
    items: tuple[PlaylistItem, ...] = ()

def ensure_default_download_dir() -> str:
    try:
        os.makedirs("I:\\YouTube Downloads", exist_ok=True)
        return "I:\\YouTube Downloads"
    except OSError:
        pass

    fallback = os.path.join(os.path.expanduser("~"), "Downloads")
    try:
        os.makedirs(fallback, exist_ok=True)
        return fallback
    except OSError:
        last_resort = os.path.join(os.path.expanduser("~"), "YouTubeDownloads")
        os.makedirs(last_resort, exist_ok=True)
        return last_resort

def _ffmpeg_executable() -> str:
    return "ffmpeg.exe" if os.name == "nt" else "ffmpeg"

def configure_ffmpeg() -> Optional[str]:
    exe_name = _ffmpeg_executable()
    bases = []

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bases.append(str(meipass))

    if getattr(sys, "frozen", False):
        bases.append(os.path.dirname(os.path.abspath(sys.executable)))
    else:
        bases.append(os.path.dirname(os.path.abspath(__file__)))

    candidate_dirs = []
    for base in bases:
        candidate_dirs.extend([
            os.path.join(base, "bin"),
            os.path.join(base, "ffmpeg", "bin"),
            os.path.join(base, "ffmpeg"),
            base,
        ])

    found_dir = None
    for directory in candidate_dirs:
        if os.path.isfile(os.path.join(directory, exe_name)):
            found_dir = os.path.abspath(directory)
            break

    if found_dir is None:
        found = shutil.which("ffmpeg")
        if found:
            found_dir = os.path.dirname(os.path.abspath(found))

    if found_dir:
        path_entries = os.environ.get("PATH", "").split(os.pathsep)
        if os.path.normcase(found_dir) not in {os.path.normcase(p) for p in path_entries if p}:
            os.environ["PATH"] = found_dir + os.pathsep + os.environ.get("PATH", "")

    return found_dir

def extract_video_id(url: str) -> Optional[str]:
    match = re.search(
        r"(?:[?&]v=|youtu\.be/|/shorts/|/embed/|/live/)([A-Za-z0-9_-]{11})",
        url or "",
    )
    return match.group(1) if match else None

def _clean_error_text(exc: BaseException) -> str:
    message = _ANSI_ESCAPE_RE.sub("", str(exc)).strip()
    message = re.sub(r"^(?:ERROR:\s*)+", "", message)
    return message or exc.__class__.__name__

def friendly_error(exc: BaseException) -> str:
    message = _clean_error_text(exc)
    if len(message) > 1200:
        message = message[:1197].rstrip() + "..."
    return message

def format_speed(bytes_per_second: Any) -> str:
    try:
        speed = float(bytes_per_second)
    except (TypeError, ValueError):
        return ""
    if speed <= 0:
        return ""
    mb_per_second = speed / (1024 * 1024)
    if mb_per_second >= 1:
        return f"{mb_per_second:.2f} MB/s"
    return f"{speed / 1024:.0f} KB/s"

def format_eta(seconds: Any) -> str:
    try:
        total = int(seconds)
    except (TypeError, ValueError):
        return ""
    if total < 0:
        return ""
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours:d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"

def truncate(text: str, limit: int) -> str:
    text = " ".join(str(text).split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 3)].rstrip() + "..."

def _as_float(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if number > 0 else 0.0

def _resolution(formats_item: dict[str, Any]) -> int:
    try:
        height = int(formats_item.get("height") or 0)
    except (TypeError, ValueError):
        return 0
    return height if height > 0 else 0

def _ext(formats_item: dict[str, Any]) -> str:
    return str(formats_item.get("ext") or "").lower()

def _has_video(formats_item: dict[str, Any]) -> bool:
    vcodec = formats_item.get("vcodec")
    return bool(vcodec) and str(vcodec).lower() != "