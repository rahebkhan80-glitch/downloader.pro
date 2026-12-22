import os
import re
import shutil
import threading
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse
import customtkinter as ctk
from tkinter import filedialog, messagebox
import yt_dlp

ctk.set_appearance_mode("Dark")
ctk.set_default_color_theme("blue")


def get_default_dir() -> str:
    target = r"I:\YouTube Downloads"
    try:
        os.makedirs(target, exist_ok=True)
        return target
    except OSError:
        fallback = os.path.join(os.path.expanduser("~"), "Downloads")
        os.makedirs(fallback, exist_ok=True)
        return fallback


def normalize_url(raw_url: str) -> tuple[str, bool]:
    """Returns (clean_url, is_real_playlist). Strips &list=RD... auto-mixes."""
    parsed = urlparse(raw_url.strip())
    qs = parse_qs(parsed.query)
    list_id = qs.get("list", [""])[0]

    if "v" in qs and list_id.startswith("RD"):
        clean_qs = {"v": qs["v"]}
        clean_query = urlencode(clean_qs, doseq=True)
        return urlunparse(parsed._replace(query=clean_query)), False

    is_playlist = bool(list_id) and not list_id.startswith("RD")
    return raw_url.strip(), is_playlist


class YouTubeDownloaderApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("YouTube Downloader Pro")
        self.geometry("760x640")
        self.minsize(700, 580)

        self.save_folder = get_default_dir()
        self.is_playlist = False
        self.formats_map: dict[str, str] = {}
        self.playlist_vars: list[tuple[ctk.BooleanVar, str]] = []

        # Top URL Frame
        top_frame = ctk.CTkFrame(self)
        top_frame.pack(fill="x", padx=20, pady=(18, 10))

        ctk.CTkLabel(top_frame, text="YouTube Video or Playlist URL:", font=("Segoe UI", 14, "bold")).pack(anchor="w", padx=15, pady=(12, 4))

        url_row = ctk.CTkFrame(top_frame, fg_color="transparent")
        url_row.pack(fill="x", padx=15, pady=(0, 12))

        self.url_entry = ctk.CTkEntry(url_row, placeholder_text="Paste YouTube video or playlist link here...", height=38)
        self.url_entry.pack(side="left", fill="x", expand=True, padx=(0, 10))

        self.fetch_btn = ctk.CTkButton(url_row, text="Fetch Formats", width=140, height=38, font=("Segoe UI", 13, "bold"), command=self.start_fetch)
        self.fetch_btn.pack(side="right")

        # Format & Folder Frame
        mid_frame = ctk.CTkFrame(self)
        mid_frame.pack(fill="x", padx=20, pady=8)

        ctk.CTkLabel(mid_frame, text="Select Format & Quality:", font=("Segoe UI", 13, "bold")).pack(anchor="w", padx=15, pady=(10, 4))
        self.format_menu = ctk.CTkOptionMenu(mid_frame, values=["Paste a URL and click Fetch Formats..."], height=36)
        self.format_menu.pack(fill="x", padx=15, pady=(0, 10))

        folder_row = ctk.CTkFrame(mid_frame, fg_color="transparent")
        folder_row.pack(fill="x", padx=15, pady=(0, 12))

        self.folder_label = ctk.CTkLabel(folder_row, text=f"Save Folder: {self.save_folder}", text_color="#a0aab8")
        self.folder_label.pack(side="left", fill="x", expand=True)

        ctk.CTkButton(folder_row, text="Change Folder", width=130, fg_color="#2b3344", command=self.pick_folder).pack(side="right")

        # Playlist Checklist Frame (Hidden until playlist is loaded)
        self.playlist_frame = ctk.CTkFrame(self)

        pl_header = ctk.CTkFrame(self.playlist_frame, fg_color="transparent")
        pl_header.pack(fill="x", padx=12, pady=(8, 4))

        self.pl_count_label = ctk.CTkLabel(pl_header, text="Playlist Videos (0 selected)", font=("Segoe UI", 13, "bold"))
        self.pl_count_label.pack(side="left")

        ctk.CTkButton(pl_header, text="Deselect All", width=95, height=28, fg_color="#333b4d", command=lambda: self.toggle_all(False)).pack(side="right", padx=(6, 0))
        ctk.CTkButton(pl_header, text="Select All", width=85, height=28, fg_color="#333b4d", command=lambda: self.toggle_all(True)).pack(side="right")

        self.scroll_list = ctk.CTkScrollableFrame(self.playlist_frame, height=190)
        self.scroll_list.pack(fill="both", expand=True, padx=12, pady=(0, 10))

        # Progress & Action Frame
        bottom_frame = ctk.CTkFrame(self)
        bottom_frame.pack(fill="x", padx=20, pady=(8, 18), side="bottom")

        self.progress_bar = ctk.CTkProgressBar(bottom_frame, height=14)
        self.progress_bar.set(0)
        self.progress_bar.pack(fill="x", padx=15, pady=(14, 6))

        self.status_label = ctk.CTkLabel(bottom_frame, text="Status: Ready", text_color="#42d392", font=("Segoe UI", 12))
        self.status_label.pack(anchor="w", padx=15, pady=(0, 10))

        self.download_btn = ctk.CTkButton(
            bottom_frame,
            text="Download Now",
            height=42,
            font=("Segoe UI", 15, "bold"),
            fg_color="#e53935",
            hover_color="#c62828",
            state="disabled",
            command=self.start_download,
        )
        self.download_btn.pack(fill="x", padx=15, pady=(0, 14))

    def pick_folder(self):
        chosen = filedialog.askdirectory(initialdir=self.save_folder)
        if chosen:
            self.save_folder = chosen
            self.folder_label.configure(text=f"Save Folder: {self.save_folder}")

    def toggle_all(self, state: bool):
        for var, _ in self.playlist_vars:
            var.set(state)
        self.update_selected_count()

    def update_selected_count(self):
        selected = sum(1 for var, _ in self.playlist_vars if var.get())
        total = len(self.playlist_vars)
        self.pl_count_label.configure(text=f"Playlist Videos ({selected} of {total} selected)")

    def start_fetch(self):
        raw_url = self.url_entry.get().strip()
        if not raw_url:
            messagebox.showwarning("Missing URL", "Please paste a YouTube video or playlist URL.")
            return
        self.fetch_btn.configure(state="disabled", text="Fetching...")
        self.download_btn.configure(state="disabled")
        self.progress_bar.set(0)
        self.status_label.configure(text="Status: Fetching details (8s timeout)...", text_color="#ffd54f")
        threading.Thread(target=self.fetch_worker, args=(raw_url,), daemon=True).start()

    def fetch_worker(self, raw_url: str):
        clean_url, is_pl = normalize_url(raw_url)
        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "socket_timeout": 8,
            "retries": 1,
            "extractor_retries": 1,
            "noplaylist": not is_pl,
            "extract_flat": "in_playlist" if is_pl else False,
            "extractor_args": {"youtube": {"player_client": ["android_vr", "ios", "web"]}},
        }

        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(clean_url, download=False)

            if not info:
                raise RuntimeError("No video information returned.")

            self.after(0, lambda: self.populate_ui(info, is_pl))
        except Exception as exc:
            err = str(exc)
            self.after(0, lambda: self.on_fetch_error(err))

    def on_fetch_error(self, err: str):
        self.fetch_btn.configure(state="normal", text="Fetch Formats")
        self.status_label.configure(text="Status: Fetch failed.", text_color="#ff8a80")
        messagebox.showerror("Fetch Error", f"Could not fetch video details:\n\n{err[:600]}")

    def populate_ui(self, info: dict, is_pl: bool):
        self.formats_map.clear()
        for widget in self.scroll_list.winfo_children():
            widget.destroy()
        self.playlist_vars.clear()

        if is_pl and "entries" in info:
            self.is_playlist = True
            entries = [e for e in info.get("entries", []) if e]
            for idx, entry in enumerate(entries, start=1):
                vid_id = entry.get("id") or ""
                vid_url = entry.get("url") or (f"https://youtube.com{vid_id}" if vid_id else "")
                title = entry.get("title") or f"Video #{idx}"
                if not vid_url:
                    continue
                var = ctk.BooleanVar(value=True)
                cb = ctk.CTkCheckBox(
                    self.scroll_list,
                    text=f"{idx}. {title[:75]}",
                    variable=var,
                    command=self.update_selected_count,
                )
                cb.pack(anchor="w", padx=6, pady=3)
                self.playlist_vars.append((var, vid_url))

            self.formats_map = {
                "720p MP4 (HD)": "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720][ext=mp4]/best[height<=720]",
                "480p MP4 (Data Saver)": "bestvideo[height<=480][ext=mp4]+bestaudio[ext=m4a]/best[height<=480][ext=mp4]/best[height<=480]",
                "1080p MP4 (Full HD)": "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[height<=1080][ext=mp4]/best[height<=1080]",
                "360p MP4 (Small)": "bestvideo[height<=360][ext=mp4]+bestaudio[ext=m4a]/best[height<=360][ext=mp4]/best[height<=360]",
                "MP3 Audio Only (192kbps)": "mp3",
            }
            self.playlist_frame.pack(fill="both", expand=True, padx=20, pady=6)
            self.update_selected_count()
            status_msg = f"Loaded playlist: {len(self.playlist_vars)} videos ready."
        else:
            self.is_playlist = False
            self.playlist_frame.pack_forget()
            self.formats_map["MP3 Audio Only (192kbps)"] = "mp3"

            best_by_height: dict[int, tuple[str, float]] = {}
            for fmt in info.get("formats", []):
                if fmt.get("vcodec") == "none":
                    continue
                height = fmt.get("height") or 0
                if height < 144:
                    continue
                size = fmt.get("filesize") or fmt.get("filesize_approx") or 0
                ext = fmt.get("ext")
                prev = best_by_height.get(height)
                if prev is None or (ext == "mp4" and size >= prev[1]):
