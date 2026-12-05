"""Detection des parties (segments de jeu) et des kills a partir des mesures de l'interface."""
from __future__ import annotations

import numpy as np

def find_flashes(t, blue, th=80, peak_max=600):
    """Debuts des flashs bleus de la tete de mort (duree >= 0.5 s, pas un fond bleu)."""
    on = blue >= th
    res = []
    i, n = 0, len(on)
    while i < n:
        if on[i]:
            j = i
            while j + 1 < n and (on[j + 1] or (j + 2 < n and on[j + 2])):
                j += 1
            seg = blue[i:j + 1]
            if (j - i + 1) >= 2 and seg.max() < peak_max:
                res.append(t[i])
                # double flash fusionne : un 2e pic apres un creux
                k = int(np.argmax(seg))
                for m in range(k + 2, len(seg) - 1):
                    if seg[m] < 0.6 * seg[:m].max() and seg[m + 1:].max() > 0.9 * seg[:m].max() and m + 1 < len(seg):
                        res.append(t[i + m + 1 + int(np.argmax(seg[m + 1:]))] - 0.25)
                        break
            i = j + 1
        else:
            i += 1
    return np.array(sorted(res))

def detect_kills(t, val, conf, sk, blue, games, W=6, need=4, absent_reset=10.0, resync=45.0, zero_reset=5.0):
    good = (sk >= 0.8) & (conf >= 0.55) & (val >= 0)
    present = sk >= 0.6
    flashes = find_flashes(t, blue)
    used = set()

    def pick_flash(lo, hi, default):
        c = [f for f in flashes if lo <= f <= hi and f not in used]
        if c:
            used.add(c[-1]); return float(c[-1])
        return float(default)

    out = []
    for gi, (a, b) in enumerate(games, 1):
        idx = np.where((t >= a) & (t <= b))[0]
        own = None
        last_present = None
        pending = None  # (valeur, temps debut) d'un saut non confirme
        zero_since = None
        last_stable_t = a
        for k, i in enumerate(idx):
            if present[i]:
                if last_present is not None and t[i] - last_present >= absent_reset and own is not None:
                    gap_start = last_present
                    reappeared = True
                else:
                    reappeared = False
                last_present = t[i]
            else:
                continue
            if not good[i]:
                continue
            v = int(val[i])
            win = [int(val[j]) for j in idx[k:k + W] if good[j]]
            if len(win) < need or win.count(v) < need:
                continue
            if own is None:
                own = v
                # tete de mort apparue avec 1 juste apres un flash : 1er kill de la partie
                if v == 1 and len([f for f in flashes if t[i] - 1.5 <= f <= t[i] + 0.5]):
                    out.append((gi, pick_flash(t[i] - 1.5, t[i] + 0.5, t[i]), 1))
                last_stable_t = t[i]
                continue
            if reappeared and v == 1 and v <= own:
                # compteur remis a zero (echauffement puis vraie partie) : 1er kill si flash a la reapparition
                if len([f for f in flashes if t[i] - 1.5 <= f <= t[i] + 0.5]):
                    out.append((gi, pick_flash(t[i] - 1.5, t[i] + 0.5, t[i]), 1))
                own = v; last_stable_t = t[i]; pending = None
                continue
            if v == own:
                last_stable_t = t[i]; pending = None
                continue
            if v == 0 and own > 0:
                # compteur a 0 stable : debut d'une vraie partie apres l'echauffement
                if zero_since is None: zero_since = t[i]
                if t[i] - zero_since >= zero_reset:
                    out[:] = [e for e in out if e[0] != gi]  # kills d'echauffement ecartes
                    own = 0; last_stable_t = t[i]; pending = None; zero_since = None
                continue
            zero_since = None
            d = v - own
            nfl = len([f for f in flashes if last_stable_t - 0.5 <= f <= t[i] + 0.5 and f not in used])
            if d == 1 or (d > 1 and nfl >= d):
                for _ in range(d):
                    out.append((gi, pick_flash(t[i] - 3, t[i] + 0.5, t[i]), 1))
                own = v; last_stable_t = t[i]; pending = None
            elif d > 1:
                if pending is None or pending[0] != v:
                    pending = (v, t[i], last_stable_t)
                elif t[i] - pending[1] >= resync:
                    lo = pending[2]
                    nf = len([f for f in flashes if lo - 0.5 <= f <= pending[1] + 0.5 and f not in used])
                    for _ in range(min(d, nf + 1) if nf else 0):
                        out.append((gi, pick_flash(lo - 0.5, pending[1] + 0.5, pending[1]), 1))
                    own = v; last_stable_t = t[i]; pending = None
            # d < 0 : compteur d'un coequipier (spectateur) ou lecture douteuse : ignore
    out.sort(key=lambda z: z[1])
    return out, flashes


def detect_games(t: np.ndarray, squad: np.ndarray, merge_gap: float = 45.0, min_len: float = 60.0,
                 before: float = 3.0, after: float = 8.0, duration: float | None = None) -> list[tuple[float, float]]:
    """Parties = periodes ou l'icone d'equipes est visible (les coupures de moins de 45 s sont fusionnees :
    morts, killcams, reapparitions). Ajoute 3 s avant et 8 s apres (ecran de classement)."""
    present = squad >= 0.7
    runs, start = [], None
    for i, p in enumerate(present):
        if p and start is None:
            start = t[i]
        if not p and start is not None:
            runs.append([start, t[i - 1]]); start = None
    if start is not None:
        runs.append([start, t[-1]])
    merged: list[list[float]] = []
    for a, b in runs:
        if merged and a - merged[-1][1] < merge_gap:
            merged[-1][1] = b
        else:
            merged.append([a, b])
    end_max = duration if duration is not None else float(t[-1])
    games = [(max(0.0, a - before), min(end_max, b + after)) for a, b in merged if b - a >= min_len]
    # pas de chevauchement entre deux parties
    for k in range(1, len(games)):
        if games[k][0] < games[k - 1][1]:
            mid = (games[k][0] + games[k - 1][1]) / 2
            games[k - 1] = (games[k - 1][0], mid)
            games[k] = (mid, games[k][1])
    return games
