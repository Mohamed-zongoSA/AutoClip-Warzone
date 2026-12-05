"""AutoClip Warzone : detection des kills et des parties, compilation TikTok 9:16 et version large 1080p.

Lancement : python -m autoclip   (ou double clic sur lancer.bat)
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import numpy as np

from .events import detect_games, detect_kills
from .hud import HudReader
from .media import (ANALYSE_FPS, VideoInfo, check_tools, find_video2x, nvenc_available, read_hud_frames,
                    video2x_gpu_args)
from .render import (FPS_IA_DEFAUT, UpscaleIA, _hms, _lire_plan, clips_deja_faits, cout_large, cout_tiktok,
                     render_tiktok, render_wide)
from .suivi import Suivi, duree_txt, empecher_veille, selection_console

CONFIG = Path(__file__).resolve().parent.parent / "config.json"
LOGO_DEFAUT = Path(__file__).resolve().parent / "assets" / "logo_blackice.png"
VIDEO_EXT = {".mkv", ".mp4", ".mov"}


def load_config() -> dict:
    default = {"dossier_videos": str(Path.home() / "Videos" / "Tiktok"), "intervalle": 5,
               "upscale_ia": False, "upscale_modele": "realesr-animevideov3", "upscale_facteur": 2,
               "video2x_chemin": "", "video2x_gpu": None, "logo": True, "logo_fichier": ""}
    if CONFIG.exists():
        try:
            default.update(json.loads(CONFIG.read_text(encoding="utf-8")))
        except (json.JSONDecodeError, OSError):
            pass
    return default


def save_config(cfg: dict) -> None:
    try:
        CONFIG.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def ask_video(cfg: dict) -> Path:
    folder = Path(cfg["dossier_videos"])
    videos = []
    if folder.is_dir():
        videos = sorted(p for p in folder.iterdir()
                        if p.suffix.lower() in VIDEO_EXT and "_rendus" not in p.name and not p.name.startswith("."))
    print(f"\nDossier des vidéos : {folder}")
    for n, p in enumerate(videos, 1):
        print(f"  {n}. {p.name}  ({p.stat().st_size / 1e9:.1f} Go)")
    while True:
        rep = input("\nNuméro ou nom de la nouvelle vidéo (ou chemin complet) : ").strip().strip('"')
        if rep.isdigit() and 1 <= int(rep) <= len(videos):
            return videos[int(rep) - 1]
        for cand in (Path(rep), folder / rep):
            if cand.is_file():
                if cand.parent != folder:
                    cfg["dossier_videos"] = str(cand.parent)
                return cand
            for ext in VIDEO_EXT:
                if cand.with_suffix(ext).is_file():
                    return cand.with_suffix(ext)
        print("Vidéo introuvable, réessaie.")


def ask_interval(cfg: dict) -> int:
    while True:
        rep = input(f"Intervalle avant et après chaque kill, en secondes (2 à 60) [{cfg['intervalle']}] : ").strip()
        if not rep:
            return int(cfg["intervalle"])
        if rep.isdigit() and 2 <= int(rep) <= 60:
            return int(rep)
        print("Entre un nombre entier entre 2 et 60.")


def ask_outputs() -> tuple[bool, bool]:
    rep = input("Que veux-tu produire ? 1 = TikTok, 2 = format large, 3 = les deux [3] : ").strip() or "3"
    return rep in ("1", "3"), rep in ("2", "3")


def ask_upscale(cfg: dict) -> bool:
    defaut = "O" if cfg.get("upscale_ia") else "N"
    while True:
        rep = input(f"Upscaling IA des clips TikTok (Video2X, plus long) ? O/N [{defaut}] : ").strip().upper() or defaut
        if rep in ("O", "OUI", "N", "NON"):
            return rep.startswith("O")
        print("Réponds O ou N.")


def prepare_upscale(cfg: dict) -> UpscaleIA | None:
    exe = find_video2x(cfg.get("video2x_chemin", ""))
    if exe is None:
        print("Video2X introuvable : la compilation TikTok sera faite sans upscaling IA.\n"
              "  Installe Video2X, ou indique le chemin de video2x.exe dans config.json (video2x_chemin).")
        return None
    gpu = cfg.get("video2x_gpu")
    ia = UpscaleIA(exe=exe, model=str(cfg.get("upscale_modele") or "realesr-animevideov3"),
                   scale=int(cfg.get("upscale_facteur") or 2),
                   gpu_args=video2x_gpu_args(exe, None if gpu is None else int(gpu)),
                   fps=float(cfg.get("upscale_vitesse") or FPS_IA_DEFAUT))
    print(f"Upscaling IA : {ia.model}, x{ia.scale}, avec {exe}")
    return ia


def find_logo(cfg: dict) -> Path | None:
    if not cfg.get("logo", True):
        return None
    chemin = Path(cfg["logo_fichier"]) if cfg.get("logo_fichier") else LOGO_DEFAUT
    if not chemin.is_file():
        print(f"Logo introuvable ({chemin}) : rendu sans logo.")
        return None
    return chemin


def analyse(info: VideoInfo, cache: Path) -> dict[str, np.ndarray]:
    if cache.exists() and cache.stat().st_mtime >= info.path.stat().st_mtime:
        print("Analyse déjà faite pour cette vidéo : réutilisation.")
        d = np.load(cache)
        return {k: d[k] for k in d.files}
    print("\nAnalyse de la vidéo (lecture du compteur de kills, 4 images par seconde)...")
    reader = HudReader()
    rows: list[tuple] = []
    t0 = time.time()

    def on_frame(i: int, img: np.ndarray) -> None:
        rows.append(reader.analyse(img))

    def on_progress(p: float) -> None:
        el = time.time() - t0
        eta = el / p - el if p > 0.01 else 0
        print(f"\r  {p * 100:5.1f} %   reste environ {int(eta // 60)} min {int(eta % 60):02d} s   ", end="", flush=True)

    n = read_hud_frames(info, on_frame, on_progress)
    print(f"\r  100.0 %   {n} images analysées en {int((time.time() - t0) // 60)} min.             ")
    arr = np.array(rows, dtype=np.float64)
    data = {"t": np.arange(n) / ANALYSE_FPS, "val": arr[:, 0], "conf": arr[:, 1], "sk": arr[:, 2],
            "blue": arr[:, 3], "squad": arr[:, 4]}
    np.savez_compressed(cache, **data)
    return data


def make_clips(kills: list[tuple[int, float, int]], games: list[tuple[float, float]], interval: int,
               duration: float) -> list[tuple[float, float, int]]:
    clips: list[list[float]] = []
    for g, tk, _ in kills:
        ga, gb = games[g - 1]
        a, b = max(0.0, tk - interval), min(duration, tk + interval)
        if clips and clips[-1][3] == g and a <= clips[-1][1] + 0.5:
            clips[-1][1] = b; clips[-1][2] += 1
        else:
            clips.append([a, b, 1, g])
    return [(a, b, n) for a, b, n, _ in clips]


def lire_reprise(outdir: Path) -> dict | None:
    """Reglages d'un rendu interrompu pour cette video (reprise.json), ou None."""
    try:
        return json.loads((outdir / "reprise.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def ecrire_reprise(outdir: Path, rep: dict) -> None:
    (outdir / "reprise.json").write_text(json.dumps(rep, indent=1, ensure_ascii=False), encoding="utf-8")


def proposer_reprise(outdir: Path) -> dict | None:
    """Si un rendu a ete interrompu pour cette video, propose de le reprendre avec les memes reglages."""
    rep = lire_reprise(outdir)
    tmp = outdir / "_clips_temp"
    nb_clips = len(list(tmp.glob("clip_[0-9][0-9][0-9].mkv"))) if tmp.is_dir() else 0
    if rep is None:
        if nb_clips:
            print(f"\nUn rendu interrompu a laissé {nb_clips} clip(s) terminé(s) pour cette vidéo.\n"
                  "Ils seront gardés si tu reprends les mêmes réglages qu'avant (intervalle et IA).")
        return None
    plan = _lire_plan(tmp) or {}
    nb = len(plan.get("faits", {})) or nb_clips
    sorties = " et ".join(x for x, ok in (("compilation TikTok", rep.get("tiktok")),
                                          ("version large", rep.get("large"))) if ok)
    print(f"\nUn rendu interrompu existe pour cette vidéo :")
    print(f"  intervalle {rep.get('intervalle')} s, {sorties}"
          + (", upscaling IA" if rep.get("ia") else ", sans IA"))
    if rep.get("tiktok"):
        print("  compilation TikTok : " + ("terminée" if rep.get("tiktok_fait") else f"{nb} clip(s) déjà faits"))
    rep_ok = input("Reprendre avec les mêmes réglages ? (O/n) : ").strip().lower() not in ("n", "non")
    return rep if rep_ok else None


def main() -> None:
    os.system("")  # active les couleurs / retours chariot dans la console Windows
    print("=" * 60)
    print("  AutoClip Warzone : kills, compilation TikTok et version large")
    print("=" * 60)
    check_tools()
    cfg = load_config()
    video = ask_video(cfg)
    outdir = video.parent / f"{video.stem}_rendus"
    reprise = proposer_reprise(outdir) if outdir.is_dir() else None
    if reprise:
        interval = int(reprise["intervalle"])
        want_tiktok, want_wide = bool(reprise["tiktok"]), bool(reprise["large"])
        want_ia = bool(reprise["ia"])
    else:
        interval = ask_interval(cfg)
        want_tiktok, want_wide = ask_outputs()
        want_ia = ask_upscale(cfg) if want_tiktok else False
    cfg["intervalle"] = interval
    if want_tiktok:
        cfg["upscale_ia"] = want_ia
    save_config(cfg)

    info = VideoInfo.probe(video)
    if not info.has_audio:
        sys.exit("Cette vidéo n'a pas de piste audio : le programme a besoin du son du jeu.")
    print(f"\nVidéo : {video.name}  {info.width}x{info.height}  {info.fps:.0f} i/s  durée {_hms(info.duration)}")
    if abs(info.width / info.height - 16 / 9) > 0.02:
        print("Attention : la vidéo n'est pas en 16:9, la lecture de l'interface peut échouer.")
    outdir.mkdir(exist_ok=True)

    data = analyse(info, outdir / "analyse.npz")
    t = data["t"]
    games = detect_games(t, data["squad"], duration=info.duration)
    if not games:
        sys.exit("Aucune partie détectée. Vérifie que la vidéo est un enregistrement de Warzone en 16:9.")
    kills, _ = detect_kills(t, data["val"], data["conf"], data["sk"], data["blue"], games)
    clips = make_clips(kills, games, interval, info.duration)

    lines = [f"Vidéo : {video.name}", f"Intervalle : {interval} s avant et après chaque kill", "", "Parties détectées :"]
    for g, (a, b) in enumerate(games, 1):
        nk = sum(1 for k in kills if k[0] == g)
        lines.append(f"  Partie {g} : {_hms(a)} -> {_hms(b)}   ({nk} kill{'s' if nk > 1 else ''})")
    lines += ["", f"Kills détectés : {len(kills)}"]
    for n, (g, tk, _) in enumerate(kills, 1):
        lines.append(f"  {n:2d}. partie {g}  {_hms(tk)}")
    lines += ["", f"Clips TikTok : {len(clips)} (les kills rapprochés sont regroupés)"]
    for n, (a, b, nk) in enumerate(clips, 1):
        lines.append(f"  Clip {n:2d} : {_hms(a)} -> {_hms(b)}   {nk} kill{'s' if nk > 1 else ''}")
    total = sum(b - a for a, b, _ in clips) - 0.5 * max(0, len(clips) - 1)
    lines.append(f"Durée prévue de la compilation : {int(total // 60)} min {int(total % 60):02d} s")
    wide_total = sum(b - a for a, b in games) - 1.0 * max(0, len(games) - 1)
    lines.append(f"Durée prévue de la version large : {_hms(wide_total)}")
    report = "\n".join(lines)
    print("\n" + report)
    (outdir / "rapport.txt").write_text(report + "\n", encoding="utf-8")
    print(f"\nRapport enregistré : {outdir / 'rapport.txt'}")

    print()
    logo = find_logo(cfg)
    if logo is not None:
        print(f"Logo : {logo.name}")
    gpu = nvenc_available()
    print("Encodage :", "GPU NVIDIA (NVENC)" if gpu else "processeur (pas de GPU NVIDIA détecté)")
    ia = prepare_upscale(cfg) if (want_tiktok and clips and want_ia) else None

    # Estimation du temps de rendu (couts mesures avec NVENC ; sans GPU NVIDIA, environ 4 fois plus lent)
    lent = 1.0 if gpu else 4.0
    clips_ab = [(a, b) for a, b, _ in clips]
    ancienne = lire_reprise(outdir) or {}
    tiktok_deja = (bool(ancienne.get("tiktok_fait")) and ancienne.get("intervalle") == interval
                   and bool(ancienne.get("ia")) == want_ia and (outdir / f"{video.stem}_TikTok.mp4").is_file())
    faire_tiktok = want_tiktok and bool(clips) and not tiktok_deja
    faits = clips_deja_faits(info, clips_ab, ia, outdir) if faire_tiktok else set()
    plan = _lire_plan(outdir / "_clips_temp")
    if faire_tiktok and plan and plan.get("faits") and not faits and not plan.get("legacy"):
        print(f"Attention : les {len(plan['faits'])} clip(s) du rendu interrompu ont d'autres réglages "
              "(intervalle ou IA) : ils seront supprimés et refaits.")
    if tiktok_deja and want_tiktok:
        print("Compilation TikTok déjà terminée lors du rendu précédent : elle est gardée.")
    if faits:
        print(f"Reprise : {len(faits)} clip(s) sur {len(clips)} déjà faits seront gardés.")

    def estimation(sans: set[int]) -> tuple[float, float, float]:
        tk = cout_tiktok(info, clips_ab, ia.fps if ia else None, faits=sans) if faire_tiktok else 0.0
        part_ia = sum(round((b - a) * info.fps) for k, (a, b) in enumerate(clips_ab, 1)
                      if k not in sans) / ia.fps if (ia and faire_tiktok) else 0.0
        lg = cout_large(info, games) * lent if want_wide else 0.0
        return (tk - part_ia) * lent + part_ia, part_ia, lg

    est_tiktok, est_ia, est_large = estimation(faits)
    total_complet = sum(estimation(set())[i] for i in (0, 2))
    print(f"Temps de rendu estimé : ~{duree_txt(est_tiktok + est_large)}"
          + (f"  (dont upscaling IA ~{duree_txt(est_ia)}, à {ia.fps:.1f} i/s)".replace(".", ",") if ia else "")
          + ("  pour ce qui reste à faire" if faits else ""))

    if input("\nLancer le rendu ? (O/n) : ").strip().lower() in ("n", "non"):
        print("Rendu annulé. L'analyse est gardée : relance le programme pour changer l'intervalle sans tout refaire.")
        return
    print()
    reprise_etat = {"intervalle": interval, "tiktok": want_tiktok, "large": want_wide, "ia": want_ia,
                    "tiktok_fait": tiktok_deja, "large_fait": False}
    ecrire_reprise(outdir, reprise_etat)
    journal = outdir / "journal_rendu.txt"
    with open(journal, "a", encoding="utf-8") as j:
        j.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')}  rendu de {video.name}, intervalle {interval} s, "
                f"{'IA' if ia else 'sans IA'}, estimé {duree_txt(est_tiktok + est_large)} =====\n")
    suivi = Suivi(total_complet if faire_tiktok else est_tiktok + est_large, journal=journal)
    if tiktok_deja and want_tiktok:
        suivi.saute(estimation(set())[0])
    empecher_veille(True)
    selection_console(False)
    try:
        if faire_tiktok:
            bilan = render_tiktok(info, clips_ab, outdir / f"{video.stem}_TikTok.mp4", gpu, suivi, ia=ia, logo=logo)
            if bilan["fps_ia"]:
                vitesses = sorted(bilan["fps_ia"])
                cfg["upscale_vitesse"] = round(vitesses[len(vitesses) // 2], 2)   # pour la prochaine estimation
                save_config(cfg)
            suivi.log(f"TikTok prêt : {outdir / (video.stem + '_TikTok.mp4')}")
            if ia is not None:
                inconnus = bilan["repris"] - (bilan["ia_ok"] + bilan["ia_echec"]
                                              - (bilan["clips"] - bilan["repris"]))
                suivi.log(f"Upscaling IA : {bilan['ia_ok']} clip(s) sur {bilan['clips']} avec IA"
                          + (f", {inconnus} repris d'un rendu précédent" if inconnus > 0 else "")
                          + f", temps passé cette fois {duree_txt(bilan['temps_ia'])}")
                if bilan["ia_echec"]:
                    suivi.log(f"Attention : {bilan['ia_echec']} clip(s) rendu(s) sans IA (voir les lignes [!!]).")
            reprise_etat["tiktok_fait"] = True
            ecrire_reprise(outdir, reprise_etat)
        elif want_tiktok and not clips:
            suivi.log("Aucun kill détecté : pas de compilation TikTok.")
        if want_wide:
            render_wide(info, games, outdir / f"{video.stem}_large_1080p.mp4", gpu, suivi, logo=logo)
            suivi.log(f"Version large prête : {outdir / (video.stem + '_large_1080p.mp4')}")
        suivi.fermer(complet=True)
        (outdir / "reprise.json").unlink(missing_ok=True)      # tout est fini : plus rien a reprendre
    finally:
        suivi.fermer()
        empecher_veille(False)
        selection_console(True)
    print(f"\nTerminé en {duree_txt(time.monotonic() - suivi.debut)}.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nArrêt demandé.")
