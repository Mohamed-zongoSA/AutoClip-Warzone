"""Acces a ffmpeg / ffprobe : informations sur la video, extraction de l'interface, choix de l'encodeur."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Callable

import numpy as np

from .hud import CROP_H, CROP_W, CROP_X, CROP_Y

ANALYSE_FPS = 4


def check_tools() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        if shutil.which(tool) is None:
            sys.exit(f"{tool} est introuvable. Installe-le avec : winget install Gyan.FFmpeg")


@dataclass
class VideoInfo:
    path: Path
    width: int
    height: int
    fps: float
    duration: float
    full_range: bool
    has_audio: bool

    @classmethod
    def probe(cls, path: Path) -> "VideoInfo":
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "format=duration:stream=codec_type,width,height,r_frame_rate,pix_fmt,color_range",
             "-of", "json", str(path)],
            capture_output=True, text=True, check=True).stdout
        data = json.loads(out)
        v = next(s for s in data["streams"] if s.get("codec_type") == "video")
        has_audio = any(s.get("codec_type") == "audio" for s in data["streams"])
        fps = float(Fraction(v.get("r_frame_rate", "60/1")))
        full = v.get("color_range") == "pc" or str(v.get("pix_fmt", "")).startswith("yuvj")
        return cls(path, int(v["width"]), int(v["height"]), fps, float(data["format"]["duration"]), full, has_audio)

    @property
    def in_range(self) -> str:
        return "pc" if self.full_range else "tv"


def _hud_cmd(info: VideoInfo, cuda: bool) -> list[str]:
    vf = [f"fps={ANALYSE_FPS}"]
    if (info.width, info.height) != (1920, 1080):
        vf.append("scale=1920:1080")
    vf.append(f"crop={CROP_W}:{CROP_H}:{CROP_X}:{CROP_Y}")
    cmd = ["ffmpeg", "-v", "error", "-nostdin"]
    if cuda:
        cmd += ["-hwaccel", "cuda"]
    return cmd + ["-i", str(info.path), "-map", "0:v:0", "-vf", ",".join(vf),
                  "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]


def read_hud_frames(info: VideoInfo, on_frame: Callable[[int, np.ndarray], None],
                    on_progress: Callable[[float], None] | None = None) -> int:
    """Decode la video et appelle on_frame(index, image_bgr) pour chaque image d'analyse (4 par seconde)."""
    size = CROP_W * CROP_H * 3
    expected = max(1, int(info.duration * ANALYSE_FPS))
    for cuda in (True, False):
        proc = subprocess.Popen(_hud_cmd(info, cuda), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        n = 0
        assert proc.stdout is not None
        while True:
            buf = proc.stdout.read(size)
            if len(buf) < size:
                break
            on_frame(n, np.frombuffer(buf, np.uint8).reshape(CROP_H, CROP_W, 3))
            n += 1
            if on_progress and n % 200 == 0:
                on_progress(min(1.0, n / expected))
        proc.wait()
        if n > 0:
            return n
        # aucune image avec le GPU : nouvel essai sans acceleration materielle
    raise RuntimeError("Impossible de decoder la video avec ffmpeg")


def nvenc_available() -> bool:
    r = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i", "color=s=256x256:d=0.2",
                        "-c:v", "h264_nvenc", "-f", "null", "-"], capture_output=True)
    return r.returncode == 0


def find_video2x(custom: str = "") -> str | None:
    """Cherche video2x.exe : chemin du config.json, puis le PATH, puis le dossier d'installation par defaut."""
    cands: list[str] = []
    if custom:
        cands.append(custom)
    found = shutil.which("video2x")
    if found:
        cands.append(found)
    local = os.environ.get("LOCALAPPDATA")
    if local:
        cands.append(str(Path(local) / "Programs" / "video2x" / "video2x.exe"))
    for c in cands:
        if Path(c).is_file():
            return c
    return None


def video2x_gpu_args(exe: str, index: int | None) -> list[str]:
    """Option de choix du GPU pour Video2X. Selon la version, elle s'appelle --device (-d) ou --gpu (-g)."""
    if index is None:
        return []
    try:
        r = subprocess.run([exe, "--help"], capture_output=True, text=True, timeout=30)
        aide = r.stdout + r.stderr
    except (OSError, subprocess.TimeoutExpired):
        aide = ""
    return ["-d" if "--device" in aide else "-g", str(index)]


def run(cmd: list[str], label: str) -> None:
    """Lance ffmpeg en affichant sa progression ; arrete le programme en cas d'echec."""
    print(f"  > {label}")
    r = subprocess.run(cmd)
    if r.returncode != 0:
        sys.exit(f"Echec de ffmpeg pendant : {label}")
