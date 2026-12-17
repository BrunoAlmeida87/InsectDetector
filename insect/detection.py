"""Detecção em pixels nativos. Categorias descrevem movimento, não espécie."""

from dataclasses import dataclass
from math import hypot

import cv2 as cv
import numpy as np

MODES = ("Rápido", "Completo", "Alta sensibilidade")


@dataclass
class Settings:
    mode: str = MODES[1]
    sensitivity: int = 65
    minimum: int = 1
    maximum: int = 400
    contrast: int = 10
    speed: float = 650
    persistence: int = 4
    noise: int = 6
    roi: tuple = (0, 0, 1, 1)
    flow: bool = True
    background: bool = True
    difference: bool = True
    ignore_clock: bool = False
    ignore_edges: bool = False
    gpu: bool = True

    @property
    def stride(self):
        return 3 if self.mode == MODES[0] else 1


def distance(a, b):
    return hypot(a[0] - b[0], a[1] - b[1])


class Detector:
    def __init__(self, cfg):
        self.cfg = cfg
        self.previous = None
        self.tracks = []
        self.overloads = 0

    def regions(self, gray):
        c = self.cfg
        high = c.mode == MODES[2]
        delta = cv.mean(gray)[0] - cv.mean(self.previous)[0]
        # Equalize frame-wide brightness shifts before comparing with history.
        before = cv.add(self.previous, round(delta))
        if abs(delta) >= 0.5:
            cv.add(self.bg, delta, dst=self.bg)
            np.clip(self.bg, 0, 255, out=self.bg)
        diff = cv.absdiff(gray, before)
        back = cv.absdiff(gray, cv.convertScaleAbs(self.bg))
        cv.accumulateWeighted(gray, self.bg, 0.012 if high else 0.035)
        threshold = max(c.noise, (101 - c.sensitivity) * (0.19 if high else 0.42))
        if c.background and c.difference:
            # Suppress disappearing edges while retaining slow foreground motion.
            mask = cv.bitwise_and(
                cv.compare(back, threshold, cv.CMP_GE),
                cv.bitwise_or(
                    cv.compare(diff, threshold, cv.CMP_GE),
                    cv.compare(back, threshold * 1.4, cv.CMP_GE),
                ),
            )
        else:
            mask = cv.compare(back if c.background else diff, threshold, cv.CMP_GE)
        if not cv.countNonZero(mask):
            return []
        contrast = cv.absdiff(gray, cv.blur(gray, (9, 9)))
        mask &= cv.compare(contrast, c.contrast, cv.CMP_GE)
        if c.ignore_clock or c.ignore_edges:
            full_h, full_w = self.full_shape
            left, top = self.offset
            if c.ignore_clock:
                clock_w = max(0, min(gray.shape[1], int(full_w * 0.40) - left))
                clock_h = max(0, min(gray.shape[0], int(full_h * 0.08) - top))
                mask[:clock_h, :clock_w] = 0
            if c.ignore_edges:
                margin_x, margin_y = int(full_w * 0.05), int(full_h * 0.05)
                mask[:, : max(0, margin_x - left)] = 0
                mask[:, max(0, full_w - margin_x - left) :] = 0
                mask[: max(0, margin_y - top), :] = 0
                mask[max(0, full_h - margin_y - top) :, :] = 0
        if cv.countNonZero(mask) > max(2000, gray.size * 0.12):
            self.overloads += 1
            return []
        # The two moving edges of a large object can look like tiny targets.
        # Reject candidates on closed high-contrast contours larger than the limit.
        if cv.countNonZero(mask) >= 20:
            edges = cv.compare(back, max(12, threshold), cv.CMP_GE)
            contours, _ = cv.findContours(
                edges, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE
            )
            large = [
                curve for curve in contours if cv.contourArea(curve) > c.maximum + 80
            ]
            if large:
                cv.drawContours(mask, large, -1, 0, cv.FILLED)
                cv.drawContours(mask, large, -1, 0, 10)
        _, _, stats, centers = cv.connectedComponentsWithStats(mask, connectivity=8)
        areas = stats[1:, cv.CC_STAT_AREA]
        ids = np.flatnonzero((areas >= c.minimum) & (areas <= c.maximum)) + 1
        if len(ids) > 300:
            self.overloads += 1
            ids = ids[np.argsort(areas[ids - 1])[-300:]]
        candidates = []
        for j in ids:
            x, y, w, h, area = map(int, stats[j])
            peak = int(contrast[y : y + h, x : x + w].max())
            candidates.append((*map(float, centers[j]), area, peak))
        return candidates

    def predictions(self, gray, t):
        guesses = []
        for tr in self.tracks:
            a, b = tr[-2] if len(tr) > 1 else tr[-1], tr[-1]
            k = min(2, (t - b[3]) / max(0.001, b[3] - a[3]))
            guesses.append((b[0] + k * (b[0] - a[0]), b[1] + k * (b[1] - a[1])))
        if (
            guesses
            and self.cfg.flow
            and self.cfg.mode != MODES[0]
            and min(gray.shape) >= 16
        ):
            points = np.float32([tr[-1][:2] for tr in self.tracks])
            moved, ok, err = cv.calcOpticalFlowPyrLK(
                self.previous, gray, points, None, winSize=(15, 15), maxLevel=2
            )
            for j, point in enumerate(moved):
                if ok[j, 0] and err[j, 0] < 18:
                    guesses[j] = tuple(map(float, point))
        return guesses

    def step(self, gray, i, t):
        h, w = gray.shape
        self.full_shape = (h, w)
        x, y, right, bottom = self.cfg.roi
        self.offset = int(x * w), int(y * h)
        gray = gray[
            self.offset[1] : max(self.offset[1] + 1, int(bottom * h)),
            self.offset[0] : max(self.offset[0] + 1, int(right * w)),
        ].copy()
        if self.previous is None:
            self.previous = gray
            self.bg = gray.astype(np.float32)
            return []
        regions = self.regions(gray)
        guesses = self.predictions(gray, t)
        self.previous = gray
        pairs = []
        for j, tr in enumerate(self.tracks):
            last = tr[-1]
            limit = self.cfg.speed * max(0, t - last[3]) + 0.5
            for k, pt in enumerate(regions):
                d = distance(last, pt)
                if d <= limit:
                    cost = min(distance(guesses[j], pt), d + 3) + 0.2 * d
                    pairs.append((cost, j, k))
        linked, used = set(), set()
        for _, j, k in sorted(pairs):
            if j not in linked and k not in used:
                x, y, area, peak = regions[k]
                self.tracks[j].append([x, y, i, t, area, peak])
                linked.add(j)
                used.add(k)
        active, done = [], []
        for tr in self.tracks:
            if i - tr[-1][2] > 2 * self.cfg.stride or len(tr) >= 1800:
                done.append(tr)
            else:
                active.append(tr)
        for k, (x, y, area, peak) in enumerate(regions):
            if k not in used and len(active) < 400:
                active.append([[x, y, i, t, area, peak]])
        self.tracks = active
        return self.events(done)

    def events(self, tracks):
        results = []
        for tr in tracks:
            if len(tr) < self.cfg.persistence:
                continue
            span = max(distance(p, tr[0]) for p in tr)
            if span < (1 if self.cfg.mode == MODES[2] else 2):
                continue
            length = sum(distance(a, b) for a, b in zip(tr, tr[1:]))
            speed = length / max(0.001, tr[-1][3] - tr[0][3])
            area = sum(p[4] for p in tr) / len(tr)
            x, y, i, t, _, peak = max(tr, key=lambda p: p[5])
            if span < length * 0.08:
                label = "Possível reflexo ou ruído"
            elif area > 800:
                label = "Objeto não identificado"
            elif peak < 24 and area <= 6:
                label = "Possível partícula de poeira"
            elif speed > 32:
                label = "Possível inseto voador"
            else:
                label = "Possível inseto rastejante"
            score = min(
                100, int(min(40, len(tr) * 4) + min(35, span * 2) + min(25, peak / 4))
            )
            ox, oy = self.offset
            results.append(
                dict(
                    frame=i,
                    segundos=t,
                    x=round(x + ox),
                    y=round(y + oy),
                    area_media=round(area, 2),
                    velocidade=round(speed, 2),
                    suspeita=score,
                    categoria=label,
                    trajetoria=[
                        [p[2], round(p[0] + ox, 2), round(p[1] + oy, 2)] for p in tr
                    ],
                )
            )
        return results
