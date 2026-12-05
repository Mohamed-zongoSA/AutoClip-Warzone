"""Affichage du rendu : historique des clips, etape en cours et barre de progression globale fixe en bas.

Exemple d'ecran :

    [OK]   Clip 3/33 (06:10.0 -> 06:28.0)  IA x2  4 min 18 s
    [!!]   Clip 4/33 (06:39.2 -> 06:59.0)  sans IA : echec de Video2X (code 1, aucun fichier valide)
    En cours : Clip 5/33 (10:36.8 -> 10:54.8) : upscaling IA  45 %  (4,2 i/s)
    #================$------------------------# (54%)  ecoule 1:12:05  reste ~1:01:30
"""

from __future__ import annotations

import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

_PROGRES_V2X = re.compile(rb"frame=(\d+)/(\d+)")
_PROGRES_FPS = re.compile(rb"fps=([\d.]+)")


def _activer_ansi() -> bool:
    """Active les sequences ANSI dans la console Windows. Retourne False si la sortie n'est pas une console."""
    if not sys.stdout.isatty():
        return False
    if os.name != "nt":
        return True
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if not k32.GetConsoleMode(h, ctypes.byref(mode)):
            return False
        return bool(k32.SetConsoleMode(h, mode.value | 0x0004))
    except Exception:
        return False


def duree_txt(s: float) -> str:
    s = int(round(max(s, 0)))
    h, m, sec = s // 3600, s % 3600 // 60, s % 60
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def minutes_txt(s: float) -> str:
    s = int(round(max(s, 0)))
    return f"{s // 60} min {s % 60:02d} s" if s >= 60 else f"{s} s"


class Suivi:
    """Progression globale d'un travail decoupe en etapes ponderees (le poids est une estimation en secondes)."""

    def __init__(self, total: float, journal: Path | None = None):
        self.total = max(total, 1e-6)
        self.fait = 0.0
        self.fait_initial = 0.0   # travail deja fait avant cette session (reprise)
        self.journal = journal
        self.poids = 0.0          # poids de l'etape en cours
        self.frac = 0.0           # avancement de l'etape en cours (0 a 1)
        self.libelle = ""
        self.detail = ""
        self.debut = time.monotonic()
        self.ansi = _activer_ansi()
        self.affiche = False      # les deux lignes dynamiques sont a l'ecran
        self.dernier_dessin = 0.0
        self.dernier_txt = ""

    # ----- etapes -----

    def etape(self, libelle: str, poids: float) -> None:
        self.libelle, self.poids, self.frac, self.detail = libelle, max(poids, 0.0), 0.0, ""
        if not self.ansi:
            print(f"  > {libelle}", flush=True)
        self.dessiner(force=True)

    def avance(self, frac: float, detail: str = "") -> None:
        self.frac = min(max(frac, 0.0), 1.0)
        self.detail = detail
        self.dessiner()

    def termine(self) -> None:
        self.fait += self.poids
        self.poids = self.frac = 0.0
        self.libelle = self.detail = ""
        self.dessiner(force=True)

    def saute(self, poids: float) -> None:
        """Travail deja fait lors d'une session precedente (reprise) : compte dans la barre, pas dans la vitesse."""
        self.fait += poids
        self.fait_initial += poids
        self.dessiner(force=True)

    def ajoute_travail(self, poids: float) -> None:
        """Travail imprevu (un clip a refaire sans IA) ou etape annulee (poids negatif) : corrige le total."""
        self.total = max(self.total + poids, self.fait, 1e-6)

    # ----- affichage -----

    def fraction(self) -> float:
        return min((self.fait + self.poids * self.frac) / self.total, 1.0)

    def _largeur(self) -> int:
        return max(shutil.get_terminal_size((100, 30)).columns - 1, 40)

    def _lignes(self) -> tuple[str, str]:
        cols = self._largeur()
        f = self.fraction()
        ecoule = time.monotonic() - self.debut
        f_session = f - self.fait_initial / self.total
        if f_session > 0.01:
            restant = ecoule * (1 - f) / f_session
            reste = f"  reste ~{duree_txt(restant)}  total ~{duree_txt(ecoule + restant)}"
        else:
            reste = f"  total estimé ~{duree_txt(self.total)}"
        fin = f" ({f * 100:.0f}%)  écoulé {duree_txt(ecoule)}{reste}"
        n = max(min(60, cols - len(fin) - 2), 10)
        plein = int(f * n)
        barre = "#" + "=" * plein + ("$" if plein < n else "") + "-" * max(n - plein - 1, 0) + "#" + fin
        if self.libelle == "terminé":
            en_cours = "En cours : terminé"
        elif self.libelle:
            en_cours = f"En cours : {self.libelle}  {self.frac * 100:3.0f} %"
            if self.detail:
                en_cours += f"  ({self.detail})"
        else:
            en_cours = "En cours : -"
        return en_cours[:cols], barre[:cols]

    def _effacer(self) -> None:
        if self.ansi and self.affiche:
            sys.stdout.write("\r\x1b[2K\x1b[1A\x1b[2K\r")
            self.affiche = False

    def dessiner(self, force: bool = False) -> None:
        maintenant = time.monotonic()
        if not force and maintenant - self.dernier_dessin < 0.25:
            return
        self.dernier_dessin = maintenant
        en_cours, barre = self._lignes()
        if self.ansi:
            self._effacer()
            sys.stdout.write(en_cours + "\n" + barre)
            sys.stdout.flush()
            self.affiche = True
        elif barre.split("(")[1][:4] != self.dernier_txt:   # sans console : une ligne de temps en temps
            self.dernier_txt = barre.split("(")[1][:4]
            if force or int(self.fraction() * 100) % 5 == 0:
                print(barre, flush=True)

    def log(self, ligne: str) -> None:
        """Ligne permanente, affichee au-dessus de l'etape en cours et de la barre, et ecrite dans le journal."""
        self._effacer()
        print(ligne, flush=True)
        if self.journal is not None:
            try:
                with open(self.journal, "a", encoding="utf-8") as j:
                    j.write(time.strftime("%Y-%m-%d %H:%M:%S  ") + ligne + "\n")
            except OSError:
                pass
        self.affiche = False
        self.dessiner(force=True)

    def fermer(self, complet: bool = False) -> None:
        """Fin du travail. complet=True : la barre est affichee a 100 %."""
        if complet:
            self.fait, self.total = self.total, self.total
            self.libelle, self.poids, self.frac = "terminé", 0.0, 1.0
            self.dessiner(force=True)
        if self.ansi and self.affiche:
            sys.stdout.write("\n")
            sys.stdout.flush()
        self.affiche = False


# ----- execution des programmes externes -----

def _lire(flux, q: queue.Queue) -> None:
    try:
        while True:
            bloc = flux.read1(65536) if hasattr(flux, "read1") else flux.read(4096)
            if not bloc:
                break
            q.put(bloc)
    finally:
        q.put(None)


def executer(cmd: list[str], suivi: Suivi, duree: float | None = None, video2x: bool = False,
             fps_estime: float | None = None, images: int | None = None,
             blocage: float = 600.0) -> tuple[int | None, list[str], float, bool]:
    """Lance un programme sans afficher sa sortie et suit sa progression.

    ffmpeg : progression lue avec -progress (temps encode / duree attendue).
    Video2X : progression lue dans ses lignes "frame=N/TOTAL" ; si elles n'arrivent pas, estimation au temps
    ecoule avec fps_estime.
    Chien de garde : si la progression n'avance plus pendant `blocage` secondes, le programme est arrete.
    Retourne (code de sortie, dernieres lignes de sortie, vitesse mesuree en i/s ou 0, bloque).
    """
    if not video2x:
        cmd = [c for c in cmd if c != "-stats"]
        cmd = cmd[:1] + ["-progress", "pipe:1", "-nostats"] + cmd[1:]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
    q: queue.Queue = queue.Queue()
    threading.Thread(target=_lire, args=(proc.stdout, q), daemon=True).start()
    queue_lignes: deque[str] = deque(maxlen=25)
    reste = b""
    debut = time.monotonic()
    vu_progres = False
    fps_mesure = 0.0
    dernier_mouvement = time.monotonic()
    dernier_etat = None
    bloque = False
    attendu = images / fps_estime if (video2x and images and fps_estime) else None
    try:
        while True:
            try:
                bloc = q.get(timeout=0.5)
            except queue.Empty:
                bloc = b""
            if bloc is None:
                break
            if bloc:
                reste += bloc
                *morceaux, reste = re.split(rb"[\r\n]", reste)
                for m in morceaux:
                    m = m.strip()
                    if not m:
                        continue
                    if video2x:
                        p = _PROGRES_V2X.search(m)
                        if p:
                            vu_progres = True
                            n, tot = int(p.group(1)), max(int(p.group(2)), 1)
                            v = _PROGRES_FPS.search(m)
                            fps_mesure = float(v.group(1)) if v else fps_mesure
                            suivi.avance(n / tot, f"{n}/{tot} images, {fps_mesure:.1f} i/s".replace(".", ","))
                            continue
                    else:
                        if m.startswith(b"out_time_us=") and duree:
                            try:
                                t = int(m.split(b"=", 1)[1]) / 1e6
                                suivi.avance(t / duree, f"{duree_txt(t)} / {duree_txt(duree)}")
                            except ValueError:
                                pass
                            continue
                        if b"=" in m and b" " not in m:      # autres cles de -progress
                            continue
                    queue_lignes.append(m.decode("utf-8", "replace"))
            if video2x and not vu_progres and fps_estime and images:
                f = (time.monotonic() - debut) * fps_estime / images
                suivi.avance(min(f, 0.99), "estimation")
            # chien de garde : l'avancement doit bouger (ou, sans progression lisible, la duree rester raisonnable)
            etat = round(suivi.frac, 4)
            maintenant = time.monotonic()
            if etat != dernier_etat:
                dernier_etat, dernier_mouvement = etat, maintenant
            trop_long = (attendu is not None and not vu_progres and maintenant - debut > max(600.0, 3 * attendu))
            if (vu_progres or not video2x) and maintenant - dernier_mouvement > blocage or trop_long:
                bloque = True
                queue_lignes.append(f"bloqué : aucun avancement depuis {int(maintenant - dernier_mouvement)} s")
                proc.kill()
                break
            suivi.dessiner()
        proc.wait()
    except BaseException:
        proc.kill()
        proc.wait()
        raise
    if video2x and not fps_mesure and images and not bloque:
        duree_reelle = time.monotonic() - debut
        fps_mesure = images / duree_reelle if duree_reelle > 0 else 0.0
    return (None if bloque else proc.returncode), list(queue_lignes), fps_mesure, bloque


def executer_ou_quitter(cmd: list[str], suivi: Suivi, libelle: str, duree: float | None = None) -> None:
    """Lance ffmpeg ; en cas d'echec, affiche la fin de sa sortie et arrete le programme."""
    code, lignes, _, bloque = executer(cmd, suivi, duree=duree)
    if code != 0:
        raison = "bloqué, aucun avancement depuis 10 min" if bloque else f"code {code}"
        suivi.log(f"[ERREUR] {libelle} : ffmpeg a échoué ({raison}). Dernières lignes :")
        for ligne in lignes[-10:]:
            suivi.log("    " + ligne)
        suivi.log("Relance le programme : le travail déjà fait sera repris.")
        suivi.fermer()
        sys.exit(f"Echec de ffmpeg pendant : {libelle}")


# ----- reglages Windows pendant le rendu -----

def empecher_veille(actif: bool) -> None:
    """Empeche la mise en veille de Windows pendant le rendu (l'ecran peut toujours s'eteindre)."""
    if os.name != "nt":
        return
    try:
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if actif else 0))
    except Exception:
        pass


_mode_console_origine: int | None = None


def selection_console(autorisee: bool) -> None:
    """Desactive la selection rapide de la console Windows pendant le rendu : un clic dans la fenetre
    suspendait le programme tant que la selection restait active. Le mode d'origine est remis a la fin."""
    global _mode_console_origine
    if os.name != "nt":
        return
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        h = k32.GetStdHandle(-10)
        mode = ctypes.c_uint32()
        if not k32.GetConsoleMode(h, ctypes.byref(mode)):
            return
        if not autorisee:
            _mode_console_origine = mode.value
            k32.SetConsoleMode(h, (mode.value & ~0x0040) | 0x0080)   # sans QUICK_EDIT, avec EXTENDED_FLAGS
        elif _mode_console_origine is not None:
            k32.SetConsoleMode(h, _mode_console_origine)
    except Exception:
        pass
