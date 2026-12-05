"""Construction et lancement des rendus : compilation TikTok 9:16 et version large 16:9."""
from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .media import VideoInfo, run


# Logo : largeur en pixels et position (expressions ffmpeg, W/H = image, w/h = logo).
# TikTok : en haut au centre, sous la boussole et le nom du lieu, là où il ne cache rien du HUD.
LOGO_TIKTOK = {"largeur": 340, "x": "(W-w)/2", "y": "262-h/2"}   # image 1080x1920
# Format large : en haut à droite, sous les compteurs d'escouades, de joueurs et de kills.
LOGO_LARGE = {"largeur": 270, "x": "W-w-40", "y": "118"}         # image 1920x1080


def _logo_graph(idx: int, src: str, pos: dict) -> str:
    """Incruste le logo PNG (entree numero idx) sur le flux video src. Retourne la fin du graphe jusqu'a [vout]."""
    return (f"[{idx}:v]scale={pos['largeur']}:-1:flags=lanczos,format=rgba[logo];"
            f"{src}[logo]overlay=x={pos['x']}:y={pos['y']}:format=auto,format=yuv420p[vout]")


@dataclass
class UpscaleIA:
    """Reglages de l'upscaling IA (Video2X + Real-ESRGAN), applique uniquement aux clips TikTok deja decoupes."""
    exe: str
    model: str = "realesr-animevideov3"
    scale: int = 2
    gpu_args: list[str] = field(default_factory=list)

COLOR = "eq=contrast=1.05:saturation=1.15"
LOUD = "loudnorm=I=-14:TP=-1.5:LRA=11"
TAGS = ["-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]


def _fps(info: VideoInfo) -> str:
    return str(round(info.fps)) if info.fps <= 61 else "60"


def vf_vertical(info: VideoInfo) -> str:
    w = int(round(info.height * 9 / 16 / 2) * 2)
    x = (info.width - w) // 2
    return (f"crop={w}:{info.height}:{x}:0,scale=1080:1920:flags=lanczos:in_range={info.in_range}:out_range=tv,"
            f"{COLOR},unsharp=5:5:0.8:5:5:0.0,fps={_fps(info)},format=yuv420p")


def vf_vertical_crop(info: VideoInfo) -> str:
    """Recadrage 9:16 sans agrandissement : l'image reste a sa taille native pour l'IA."""
    w = int(round(info.height * 9 / 16 / 2) * 2)
    x = (info.width - w) // 2
    return (f"crop={w}:{info.height}:{x}:0,scale={w}:{info.height}:in_range={info.in_range}:out_range=tv,"
            f"fps={_fps(info)},format=yuv420p")


def vf_vertical_after_ia(info: VideoInfo) -> str:
    """Apres l'IA : reduction a 1080x1920 et couleurs. Pas d'accentuation, l'IA a deja rendu l'image nette."""
    return f"scale=1080:1920:flags=lanczos:out_range=tv,{COLOR},fps={_fps(info)},format=yuv420p"


def vf_wide(info: VideoInfo) -> str:
    return (f"scale=1920:1080:flags=lanczos:in_range={info.in_range}:out_range=tv,"
            f"{COLOR},unsharp=5:5:0.5:5:5:0.0,fps={_fps(info)},format=yuv420p")


def enc_intermediate(gpu: bool) -> list[str]:
    if gpu:
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "16", "-b:v", "0"]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "14"]


def enc_final(gpu: bool, cq: int, maxrate: str) -> list[str]:
    bufsize = f"{int(maxrate[:-1]) * 2}M"
    if gpu:
        v = ["-c:v", "h264_nvenc", "-preset", "p7", "-tune", "hq", "-rc", "vbr", "-cq", str(cq), "-b:v", "0",
             "-maxrate", maxrate, "-bufsize", bufsize, "-profile:v", "high", "-spatial-aq", "1",
             "-temporal-aq", "1", "-rc-lookahead", "32"]
    else:
        v = ["-c:v", "libx264", "-preset", "medium", "-crf", str(cq - 1), "-maxrate", maxrate,
             "-bufsize", bufsize, "-profile:v", "high"]
    return v + ["-pix_fmt", "yuv420p", "-g", "120", *TAGS, "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
                "-movflags", "+faststart"]


def _xfade_graph(durations: list[float], fade: float, prefix_v: str = "", prefix_a: str = "") -> tuple[str, str, str]:
    """Chaine de fondus enchaines entre N entrees. Retourne (graphe, sortie_video, sortie_audio)."""
    parts = []
    pv, pa = f"[{prefix_v}0]" if prefix_v else "[0:v]", "[0:a]"
    cum = 0.0
    for k in range(1, len(durations)):
        cum += durations[k - 1]
        off = cum - fade * k
        cur_v = f"[{prefix_v}{k}]" if prefix_v else f"[{k}:v]"
        parts.append(f"{pv}{cur_v}xfade=transition=fade:duration={fade}:offset={off:.3f}[xv{k}]")
        parts.append(f"{pa}[{k}:a]acrossfade=d={fade}[xa{k}]")
        pv, pa = f"[xv{k}]", f"[xa{k}]"
    return ";".join(parts), pv, pa


def _clip_classique(info: VideoInfo, a: float, d: float, f: Path, gpu: bool, label: str) -> None:
    """Decoupage du clip, recadrage 9:16 et agrandissement lanczos en une seule passe (rendu sans IA)."""
    hw = ["-hwaccel", "cuda"] if gpu else []
    run(["ffmpeg", "-y", "-v", "error", "-stats", "-nostdin", *hw, "-ss", f"{a:.3f}", "-i", str(info.path),
         "-t", f"{d:.3f}", "-map", "0:v:0", "-map", "0:a:0", "-vf", vf_vertical(info), *enc_intermediate(gpu),
         "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(f)], label)


def _duree_video(path: Path) -> float | None:
    """Duree de la piste video d'un fichier, ou None si le fichier est absent ou illisible."""
    if not path.is_file() or path.stat().st_size == 0:
        return None
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=duration:format=duration", "-of", "default=nw=1:nk=1", str(path)],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    valeurs = []
    for ligne in r.stdout.split():
        try:
            valeurs.append(float(ligne))
        except ValueError:
            pass
    return max(valeurs) if r.returncode == 0 and valeurs else None


def _clip_ia(info: VideoInfo, a: float, d: float, f: Path, gpu: bool, ia: UpscaleIA, label: str) -> bool:
    """Clip avec upscaling IA, en trois etapes :
    1. decoupage du kill dans la video brute et recadrage 9:16 a la taille native (video seule) ;
    2. Video2X / Real-ESRGAN sur ce clip deja decoupe ;
    3. reduction a 1080x1920, couleurs, et ajout du son repris dans la video brute.
    Retourne False si Video2X echoue : le clip est alors refait en rendu classique."""
    hw = ["-hwaccel", "cuda"] if gpu else []
    crop = f.with_name(f.stem + "_9x16.mkv")
    up = f.with_name(f.stem + "_ia.mkv")
    run(["ffmpeg", "-y", "-v", "error", "-stats", "-nostdin", *hw, "-ss", f"{a:.3f}", "-i", str(info.path),
         "-t", f"{d:.3f}", "-map", "0:v:0", "-an", "-vf", vf_vertical_crop(info), *enc_intermediate(gpu), str(crop)],
        f"{label} : découpage 9:16")
    print(f"  > {label} : upscaling IA x{ia.scale} ({ia.model})")
    try:
        r = subprocess.run([ia.exe, "-i", str(crop), "-o", str(up), "-p", "realesrgan", "-s", str(ia.scale),
                            "--realesrgan-model", ia.model, "-c", "libx264", "-e", "crf=14", "-e", "preset=veryfast",
                            *ia.gpu_args])
        code = r.returncode
    except OSError as e:
        code = None
        print(f"    Video2X n'a pas pu être lancé : {e}")
    # Video2X 6.4.0 peut renvoyer un code de sortie non nul même après un traitement réussi :
    # on juge donc le résultat sur le fichier produit (piste vidéo présente, durée proche de celle du clip).
    duree_ia = _duree_video(up)
    ok = duree_ia is not None and duree_ia >= d - 0.5
    if ok and code not in (0, None):
        print(f"    Video2X a renvoyé le code {code}, mais le fichier produit est complet : il est utilisé.")
    if not ok:
        detail = "aucun fichier valide" if duree_ia is None else f"fichier incomplet ({duree_ia:.1f} s sur {d:.1f} s)"
        print(f"    Echec de Video2X sur ce clip (code {code}, {detail}) : il est refait en rendu classique.")
        crop.unlink(missing_ok=True); up.unlink(missing_ok=True)
        return False
    run(["ffmpeg", "-y", "-v", "error", "-stats", "-nostdin", "-i", str(up),
         "-ss", f"{a:.3f}", "-t", f"{d:.3f}", "-i", str(info.path),
         "-map", "0:v:0", "-map", "1:a:0", "-vf", vf_vertical_after_ia(info), "-t", f"{d:.3f}",
         *enc_intermediate(gpu), "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(f)],
        f"{label} : mise au format 1080x1920")
    crop.unlink(missing_ok=True); up.unlink(missing_ok=True)
    return True


def render_tiktok(info: VideoInfo, clips: list[tuple[float, float]], out: Path, gpu: bool, fade: float = 0.5,
                  ia: UpscaleIA | None = None, logo: Path | None = None) -> None:
    tmp = out.parent / "_clips_temp"
    tmp.mkdir(parents=True, exist_ok=True)
    files, durs = [], []
    echecs_ia = 0
    for n, (a, b) in enumerate(clips, 1):
        f = tmp / f"clip_{n:03d}.mkv"
        d = round(b - a, 3)
        label = f"Clip {n}/{len(clips)} ({_hms(a)} -> {_hms(b)})"
        if ia is None or not _clip_ia(info, a, d, f, gpu, ia, label):
            if ia is not None:
                echecs_ia += 1
            _clip_classique(info, a, d, f, gpu, label)
        files.append(f); durs.append(d)
    if ia is not None and echecs_ia:
        print(f"  Attention : {echecs_ia} clip(s) sur {len(clips)} rendu(s) sans IA après un échec de Video2X.")
    inputs: list[str] = []
    for f in files:
        inputs += ["-i", str(f)]
    if len(files) == 1:
        graph, ov, oa = "[0:v]null[xv0];[0:a]anull[xa0]", "[xv0]", "[xa0]"
    else:
        graph, ov, oa = _xfade_graph(durs, fade)
    if logo is not None:
        inputs += ["-i", str(logo)]
        graph += ";" + _logo_graph(len(files), ov, LOGO_TIKTOK) + f";{oa}{LOUD}[aout]"
    else:
        graph += f";{ov}format=yuv420p[vout];{oa}{LOUD}[aout]"
    tmp_out = out.with_name(out.stem + ".partiel.mp4")
    run(["ffmpeg", "-y", "-v", "error", "-stats", "-nostdin", *inputs, "-filter_complex", graph,
         "-map", "[vout]", "-map", "[aout]", *enc_final(gpu, 20, "10M"), str(tmp_out)],
        "Assemblage de la compilation TikTok")
    tmp_out.replace(out)
    shutil.rmtree(tmp, ignore_errors=True)


def render_wide(info: VideoInfo, games: list[tuple[float, float]], out: Path, gpu: bool, fade: float = 1.0,
                logo: Path | None = None) -> None:
    hw = ["-hwaccel", "cuda"] if gpu else []
    vf = vf_wide(info)
    inputs: list[str] = []
    for a, b in games:
        inputs += [*hw, "-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", str(info.path)]
    pre = ";".join(f"[{i}:v]{vf}[s{i}]" for i in range(len(games)))
    if len(games) == 1:
        graph, ov, oa = pre, "[s0]", "[0:a]"
    else:
        xg, ov, oa = _xfade_graph([b - a for a, b in games], fade, prefix_v="s")
        graph = pre + ";" + xg
    if logo is not None:
        inputs += ["-i", str(logo)]
        graph += ";" + _logo_graph(len(games), ov, LOGO_LARGE) + f";{oa}{LOUD}[aout]"
    else:
        graph += f";{ov}format=yuv420p[vout];{oa}{LOUD}[aout]"
    tmp_out = out.with_name(out.stem + ".partiel.mp4")
    run(["ffmpeg", "-y", "-v", "error", "-stats", "-nostdin", *inputs, "-filter_complex", graph,
         "-map", "[vout]", "-map", "[aout]", *enc_final(gpu, 19, "16M"), str(tmp_out)],
        "Rendu de la version large 1080p")
    tmp_out.replace(out)


def _hms(t: float) -> str:
    return f"{int(t // 3600):d}:{int(t % 3600 // 60):02d}:{t % 60:04.1f}" if t >= 3600 else f"{int(t // 60):02d}:{t % 60:04.1f}"
