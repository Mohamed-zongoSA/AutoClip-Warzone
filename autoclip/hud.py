"""Lecture de l'interface de Warzone (coin superieur droit) : tete de mort, compteur de kills, icone d'equipes, flash bleu."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

ASSETS = Path(__file__).resolve().parent / "assets"

# Zone lue dans une image 1920x1080 : coin superieur droit
CROP_W, CROP_H, CROP_X, CROP_Y = 320, 130, 1600, 0


@dataclass
class Templates:
    skull: np.ndarray
    squad: np.ndarray
    digits: list[np.ndarray]

    @classmethod
    def load(cls) -> "Templates":
        skull = cv2.imread(str(ASSETS / "skull.png"), cv2.IMREAD_GRAYSCALE)
        squad = cv2.imread(str(ASSETS / "squad.png"), cv2.IMREAD_GRAYSCALE)
        digits = list(np.load(ASSETS / "digits.npy"))
        if skull is None or squad is None:
            raise FileNotFoundError("Modeles introuvables dans le dossier assets")
        return cls(skull, squad, digits)


def _blue_pixels(region_bgr: np.ndarray) -> int:
    hsv = cv2.cvtColor(region_bgr, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    return int(((h >= 95) & (h <= 125) & (s >= 120) & (v >= 150)).sum())


def _read_counter(gray: np.ndarray, x: int, y: int, digits: list[np.ndarray]) -> tuple[int, float]:
    """Lit le nombre affiche sous la tete de mort. Retourne (valeur, confiance) ou (-1, 0)."""
    x0 = x - 16
    crop = gray[y + 22:y + 48, max(0, x0):x0 + 52].astype(np.float32)
    if crop.shape != (26, 52):
        return -1, 0.0
    maps = np.stack([cv2.matchTemplate(crop, g, cv2.TM_CCOEFF_NORMED).max(0) for g in digits])
    single = max(((maps[d, p], d) for d in range(10) for p in range(19, 22)), key=lambda z: z[0])
    double = (-1.0, -1)
    for pl in range(10, 22):
        for adv in range(6, 9):
            pr = pl + adv
            if pr >= maps.shape[1] or abs((pl + pr) / 2 - 20) > 2:
                continue
            dl = int(np.argmax(maps[1:, pl])) + 1
            dr = int(np.argmax(maps[:, pr]))
            sc = float((maps[dl, pl] + maps[dr, pr]) / 2)
            if sc > double[0]:
                double = (sc, dl * 10 + dr)
    if double[0] > single[0] + 0.02:
        return double[1], double[0]
    return int(single[1]), float(single[0])


class HudReader:
    """Analyse image par image (images BGR deja recadrees a CROP_W x CROP_H)."""

    def __init__(self) -> None:
        self.t = Templates.load()
        self.last_x = 230

    def analyse(self, bgr: np.ndarray) -> tuple[int, float, float, int, float]:
        """Retourne (valeur_compteur, confiance, score_tete_de_mort, pixels_bleus, score_icone_equipes)."""
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        res = cv2.matchTemplate(gray[30:90], self.t.skull, cv2.TM_CCOEFF_NORMED)
        _, sk, _, (x, y) = cv2.minMaxLoc(res)
        y += 30
        if sk >= 0.5:
            self.last_x = x
        else:
            x = self.last_x
        blue = _blue_pixels(bgr[40:105, max(0, x - 8):x + 32])
        val, conf = (-1, 0.0)
        if sk >= 0.6:
            val, conf = _read_counter(gray, x, y, self.t.digits)
        sq = float(cv2.matchTemplate(gray[30:95], self.t.squad, cv2.TM_CCOEFF_NORMED).max())
        return val, conf, float(sk), blue, sq
