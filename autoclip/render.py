"""Construction et lancement des rendus : compilation TikTok 9:16 et version large 16:9."""
from __future__ import annotations

import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from .media import VideoInfo
from .suivi import Suivi, executer, executer_ou_quitter, minutes_txt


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
    fps: float = 4.2          # vitesse attendue (images/s), pour l'estimation du temps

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


# Cout estime de chaque etape, en secondes par image (mesures sur RTX 3050 portable, NVENC).
# Ils servent a ponderer la barre de progression et a estimer le temps total.
COUT_DECOUPE = 1 / 600        # decoupage + recadrage 9:16 sans agrandissement
COUT_APRES_IA = 1 / 200       # reduction a 1080x1920 + couleurs + son
COUT_CLASSIQUE = 1 / 210      # clip sans IA (decoupage + agrandissement lanczos)
COUT_ASSEMBLAGE = 1 / 150     # fondus + logo + encodage final TikTok
COUT_LARGE = 1 / 250          # version large 1080p
FPS_IA_DEFAUT = 4.2           # vitesse de Video2X (images par seconde) si aucune mesure n'existe


def _nb_images(info: VideoInfo, d: float) -> int:
    return max(int(round(d * float(_fps(info)))), 1)


def cout_tiktok(info: VideoInfo, clips: list[tuple[float, float]], fps_ia: float | None, fade: float = 0.5) -> float:
    """Temps estime (s) de la compilation TikTok. fps_ia=None : sans IA."""
    total = 0.0
    for a, b in clips:
        n = _nb_images(info, b - a)
        total += n * (COUT_DECOUPE + 1 / fps_ia + COUT_APRES_IA) if fps_ia else n * COUT_CLASSIQUE
    duree = sum(b - a for a, b in clips) - fade * max(len(clips) - 1, 0)
    return total + _nb_images(info, duree) * COUT_ASSEMBLAGE


def cout_large(info: VideoInfo, games: list[tuple[float, float]], fade: float = 1.0) -> float:
    duree = sum(b - a for a, b in games) - fade * max(len(games) - 1, 0)
    return _nb_images(info, duree) * COUT_LARGE


def _clip_classique(info: VideoInfo, a: float, d: float, f: Path, gpu: bool, label: str, suivi: Suivi) -> None:
    """Decoupage du clip, recadrage 9:16 et agrandissement lanczos en une seule passe (rendu sans IA)."""
    hw = ["-hwaccel", "cuda"] if gpu else []
    suivi.etape(f"{label} : rendu sans IA", _nb_images(info, d) * COUT_CLASSIQUE)
    executer_ou_quitter(["ffmpeg", "-y", "-v", "error", "-nostdin", *hw, "-ss", f"{a:.3f}", "-i", str(info.path),
                         "-t", f"{d:.3f}", "-map", "0:v:0", "-map", "0:a:0", "-vf", vf_vertical(info),
                         *enc_intermediate(gpu), "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(f)],
                        suivi, label, duree=d)
    suivi.termine()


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


def _clip_ia(info: VideoInfo, a: float, d: float, f: Path, gpu: bool, ia: UpscaleIA, label: str,
             suivi: Suivi) -> tuple[bool, str, float]:
    """Clip avec upscaling IA, en trois etapes :
    1. decoupage du kill dans la video brute et recadrage 9:16 a la taille native (video seule) ;
    2. Video2X / Real-ESRGAN sur ce clip deja decoupe ;
    3. reduction a 1080x1920, couleurs, et ajout du son repris dans la video brute.
    Retourne (reussi, explication de l'echec, vitesse IA mesuree en i/s).
    En cas d'echec de Video2X, le clip est ensuite refait en rendu classique par l'appelant."""
    hw = ["-hwaccel", "cuda"] if gpu else []
    crop = f.with_name(f.stem + "_9x16.mkv")
    up = f.with_name(f.stem + "_ia.mkv")
    n = _nb_images(info, d)

    suivi.etape(f"{label} : découpage 9:16", n * COUT_DECOUPE)
    executer_ou_quitter(["ffmpeg", "-y", "-v", "error", "-nostdin", *hw, "-ss", f"{a:.3f}", "-i", str(info.path),
                         "-t", f"{d:.3f}", "-map", "0:v:0", "-an", "-vf", vf_vertical_crop(info),
                         *enc_intermediate(gpu), str(crop)], suivi, f"{label} : découpage 9:16", duree=d)
    suivi.termine()

    suivi.etape(f"{label} : upscaling IA x{ia.scale}", n / ia.fps)
    try:
        code, lignes, fps = executer([ia.exe, "-i", str(crop), "-o", str(up), "-p", "realesrgan", "-s", str(ia.scale),
                                      "--realesrgan-model", ia.model, "-c", "libx264", "-e", "crf=14",
                                      "-e", "preset=veryfast", *ia.gpu_args],
                                     suivi, video2x=True, fps_estime=ia.fps, images=n)
    except OSError as e:
        code, lignes, fps = None, [f"Video2X n'a pas pu être lancé : {e}"], 0.0
    # Video2X 6.4.0 peut renvoyer un code de sortie non nul meme apres un traitement reussi :
    # on juge donc le resultat sur le fichier produit (piste video presente, duree proche de celle du clip).
    duree_ia = _duree_video(up)
    ok = duree_ia is not None and duree_ia >= d - 0.5
    suivi.termine()
    if not ok:
        detail = "aucun fichier valide" if duree_ia is None else f"fichier incomplet, {duree_ia:.1f} s sur {d:.1f} s"
        # pour le diagnostic : les lignes d'erreur de Video2X, sinon ses dernieres lignes
        erreurs = [l for l in lignes if any(m in l.lower() for m in ("error", "erreur", "critical", "fail"))]
        _clip_ia.diagnostic = (erreurs or lignes)[-4:]
        crop.unlink(missing_ok=True); up.unlink(missing_ok=True)
        # l'etape "mise au format" n'aura pas lieu : on la retire du travail prevu
        suivi.ajoute_travail(-n * COUT_APRES_IA)
        return False, f"Video2X code {code}, {detail}", fps

    suivi.etape(f"{label} : mise au format 1080x1920", n * COUT_APRES_IA)
    executer_ou_quitter(["ffmpeg", "-y", "-v", "error", "-nostdin", "-i", str(up),
                         "-ss", f"{a:.3f}", "-t", f"{d:.3f}", "-i", str(info.path),
                         "-map", "0:v:0", "-map", "1:a:0", "-vf", vf_vertical_after_ia(info), "-t", f"{d:.3f}",
                         *enc_intermediate(gpu), "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(f)],
                        suivi, f"{label} : mise au format 1080x1920", duree=d)
    suivi.termine()
    crop.unlink(missing_ok=True); up.unlink(missing_ok=True)
    return True, "", fps


def render_tiktok(info: VideoInfo, clips: list[tuple[float, float]], out: Path, gpu: bool, suivi: Suivi,
                  fade: float = 0.5, ia: UpscaleIA | None = None, logo: Path | None = None) -> dict:
    """Compilation TikTok. Retourne un bilan : nombre de clips avec IA, sans IA, temps passe dans l'IA."""
    tmp = out.parent / "_clips_temp"
    tmp.mkdir(parents=True, exist_ok=True)
    files, durs = [], []
    bilan = {"clips": len(clips), "ia_ok": 0, "ia_echec": 0, "temps_ia": 0.0, "fps_ia": []}
    for k, (a, b) in enumerate(clips, 1):
        f = tmp / f"clip_{k:03d}.mkv"
        d = round(b - a, 3)
        label = f"Clip {k}/{len(clips)} ({_hms(a)} -> {_hms(b)})"
        t0 = time.monotonic()
        if ia is not None:
            ok, erreur, fps = _clip_ia(info, a, d, f, gpu, ia, label, suivi)
            if fps:
                bilan["fps_ia"].append(fps)
            if ok:
                bilan["ia_ok"] += 1
                bilan["temps_ia"] += time.monotonic() - t0
                suivi.log(f"  [OK]  {label}  IA x{ia.scale}  {minutes_txt(time.monotonic() - t0)}"
                          + (f"  ({fps:.1f} i/s)".replace(".", ",") if fps else ""))
            else:
                bilan["ia_echec"] += 1
                suivi.log(f"  [!!]  {label}  ÉCHEC IA ({erreur}) : refait sans IA")
                for ligne in getattr(_clip_ia, "diagnostic", []):
                    suivi.log("          " + ligne[:150])
                suivi.ajoute_travail(_nb_images(info, d) * COUT_CLASSIQUE)
                _clip_classique(info, a, d, f, gpu, label, suivi)
        else:
            _clip_classique(info, a, d, f, gpu, label, suivi)
            suivi.log(f"  [OK]  {label}  sans IA  {minutes_txt(time.monotonic() - t0)}")
        files.append(f); durs.append(d)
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
    duree = sum(durs) - fade * max(len(durs) - 1, 0)
    tmp_out = out.with_name(out.stem + ".partiel.mp4")
    t0 = time.monotonic()
    suivi.etape("Assemblage de la compilation TikTok (fondus, logo, son)", _nb_images(info, duree) * COUT_ASSEMBLAGE)
    executer_ou_quitter(["ffmpeg", "-y", "-v", "error", "-nostdin", *inputs, "-filter_complex", graph,
                         "-map", "[vout]", "-map", "[aout]", *enc_final(gpu, 20, "10M"), str(tmp_out)],
                        suivi, "Assemblage de la compilation TikTok", duree=duree)
    suivi.termine()
    tmp_out.replace(out)
    shutil.rmtree(tmp, ignore_errors=True)
    suivi.log(f"  [OK]  Assemblage TikTok  {minutes_txt(time.monotonic() - t0)}")
    return bilan


def render_wide(info: VideoInfo, games: list[tuple[float, float]], out: Path, gpu: bool, suivi: Suivi,
                fade: float = 1.0, logo: Path | None = None) -> None:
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
    duree = sum(b - a for a, b in games) - fade * max(len(games) - 1, 0)
    tmp_out = out.with_name(out.stem + ".partiel.mp4")
    t0 = time.monotonic()
    suivi.etape("Version large 1080p", cout_large(info, games, fade))
    executer_ou_quitter(["ffmpeg", "-y", "-v", "error", "-nostdin", *inputs, "-filter_complex", graph,
                         "-map", "[vout]", "-map", "[aout]", *enc_final(gpu, 19, "16M"), str(tmp_out)],
                        suivi, "Rendu de la version large 1080p", duree=duree)
    suivi.termine()
    tmp_out.replace(out)
    suivi.log(f"  [OK]  Version large 1080p  {minutes_txt(time.monotonic() - t0)}")


def _hms(t: float) -> str:
    return f"{int(t // 3600):d}:{int(t % 3600 // 60):02d}:{t % 60:04.1f}" if t >= 3600 else f"{int(t // 60):02d}:{t % 60:04.1f}"
