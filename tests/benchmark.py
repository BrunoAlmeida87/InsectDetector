"""Cena noturna infravermelha sintética com gabarito, para medir falsos alertas.

Execute ``python -m tests.benchmark`` para comparar configurações. A cena imita
problemas comuns das gravações noturnas: granulado do sensor, compressão H.264
com quadros-chave, vegetação balançando, pixels que piscam, relógio sobreposto e
mudança brusca de exposição. A cena "berço" acrescenta uma criança dormindo:
braço e mão que se mexem em surtos, dedos que mexem sozinhos e um cobertor que
tremula com o ventilador. Os insetos têm trajetórias conhecidas. O resultado
é só um indicativo: valide sempre com trechos reais revisados.
"""

import sys
from dataclasses import replace
from math import cos, hypot, sin
from pathlib import Path
from tempfile import TemporaryDirectory

import av
import cv2 as cv
import numpy as np

W, H, FPS = 640, 360, 15


def insects(count):
    """Trajetórias conhecidas: (início, fim, função quadro → (x, y), raio, brilho)."""
    return [
        # Voo rápido e curvo, alvo pequeno e brilhante.
        (30, 75, lambda i: (60 + 9 * (i - 30), 120 + 40 * sin((i - 30) * 0.18)), 1.2, 90),
        # Mariposa perto da lente: grande, desfocada e rápida.
        (160, 190, lambda i: (600 - 16 * (i - 160), 60 + 6 * (i - 160)), 5.0, 45),
        # Rastejante lento e fraco na parede.
        (240, 540, lambda i: (215 + 0.35 * (i - 240), 300 - 0.2 * (i - 240)), 1.2, 32),
        # Voo errático médio.
        (380, 450, lambda i: (300 + 60 * cos((i - 380) * 0.12), 180 + 45 * sin((i - 380) * 0.2)), 1.5, 60),
        # Passagem curta e rápida.
        (600, 622, lambda i: (100 + 20 * (i - 600), 300 - 4 * (i - 600)), 1.3, 80),
        # Alvo fraco, médio, pela parte escura.
        (700, 790, lambda i: (520 - 3 * (i - 700), 100 + 1.5 * (i - 700)), 1.1, 28),
    ][: max(0, count)]


# Surtos de movimento da criança: (início, fim, tipo). "mao": mão e dedos se
# mexem; "dedos": só os dedos, com a mão parada; "braco": o braço todo muda de
# posição.
BOUTS = [
    (60, 90, "mao"), (150, 175, "dedos"), (300, 330, "mao"), (460, 490, "dedos"),
    (540, 560, "braco"), (640, 665, "mao"), (720, 745, "dedos"),
]


def blob(xx, yy, x, y, ax, ay):
    """Mancha elíptica de borda suave (pele no infravermelho)."""
    r = ((xx - x) / ax) ** 2 + ((yy - y) / ay) ** 2
    return np.exp(-(r**2))


def child(i, xx, yy):
    """Brilho somado pelo braço, pela mão e pelos dedos no quadro i."""
    hx, hy, arm, wiggle = 150.0, 205.0, 0.0, 0.0
    for a, b, kind in BOUTS:
        if a <= i < b:
            s = i - a
            if kind == "mao":
                hx += 6 * sin(s * 0.25)
                hy += 3 * sin(s * 0.18)
                wiggle = 1.0
            elif kind == "dedos":
                wiggle = 1.0
            else:
                arm = 12 * sin(s * 0.15)
    hx, hy = hx + arm, hy + 0.5 * arm
    light = 50 * blob(xx, yy, hx - 45 + 0.6 * arm, hy + 12, 38, 10)
    light += 55 * blob(xx, yy, hx, hy, 16, 11)
    for k in range(4):
        dy = 3 * sin(i * 0.9 + k * 1.3) * wiggle
        light += 50 * blob(xx, yy, hx + 14 + 3 * k, hy - 10 + k * 3 + dy, 2.2, 1.6)
    return light


def render(path, seed=11, frames=840, gop=30, crf=27, grain=3.2, hot=35, wind=1.0,
           baby=False):
    rng = np.random.default_rng(seed)
    # Parede e chão com textura suave, típica do infravermelho noturno.
    base = cv.GaussianBlur(rng.normal(0, 1, (H, W)).astype(np.float32), (0, 0), 25)
    base = 55 + 35 * base / (np.abs(base).max() + 1e-6)
    base += 18 * cv.GaussianBlur(rng.normal(0, 1, (H, W)).astype(np.float32), (0, 0), 2)
    base[:, : W // 3] *= 0.6  # canto escuro, mais ruidoso
    # Vegetação com textura de folhas em uma faixa à direita.
    leaves = cv.GaussianBlur(rng.normal(0, 1, (H + 20, 260)).astype(np.float32), (0, 0), 1.6)
    leaves = 70 + 55 * np.tanh(leaves * 3)
    hot = rng.integers(0, [W, H], (hot, 2))
    # Cobertor com dobras sob a mão da criança.
    # Gerador próprio: as demais cenas continuam idênticas às do comparativo anterior.
    cloth_rng = np.random.default_rng(seed + 1000)
    blanket = cv.GaussianBlur(cloth_rng.normal(0, 1, (70, 200)).astype(np.float32), (0, 0), 2.5)
    blanket = 28 * np.tanh(blanket * 4)
    truth = insects(6)
    with av.open(str(path), "w") as out:
        st = out.add_stream("libx264", rate=FPS)
        st.width, st.height, st.pix_fmt = W, H, "yuv420p"
        st.options = {"crf": str(crf), "g": str(gop), "preset": "veryfast"}
        yy, xx = np.mgrid[0:H, 0:W]
        for i in range(frames):
            img = base.copy()
            # Folhas balançando com o vento (deslocamento subpixel e rajadas).
            dx = 2.2 * sin(i * 0.21) + 1.2 * sin(i * 0.77) + rng.normal(0, 0.4)
            dy = 1.0 * sin(i * 0.13 + 1) + rng.normal(0, 0.3)
            m = np.float32([[1, 0, dx], [0, 1, dy]])
            moved = cv.warpAffine(leaves, m, (260, H + 20), borderMode=cv.BORDER_REFLECT)
            img[150:340, 360:620] = moved[10:200]
            # Exposição automática muda de repente.
            if i >= 500:
                img += 12
            if baby:
                # O ventilador oscila: metade do tempo o tecido tremula.
                on = sin(i * 2 * 3.14159 / 150) > 0
                shift = 0.7 * sin(i * 1.3) if on else 0.0
                m = np.float32([[1, 0, shift], [0, 1, 0.4 * shift]])
                cloth = cv.warpAffine(blanket, m, (200, 70), borderMode=cv.BORDER_REFLECT)
                img[220:270, 40:220] += cloth[10:60, 10:190]
                img += child(i, xx, yy)
            for k, (a, b, pos, radius, bright) in enumerate(truth):
                if a <= i < b:
                    x, y = pos(i)
                    blob = np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / (2 * radius**2))
                    img += bright * blob
            # Granulado proporcional ao escuro e pixels quentes que piscam.
            img += rng.normal(0, grain, img.shape) * (1.3 - img / 255)
            for x, y in hot:
                if rng.random() < 0.35:
                    img[y, x] += rng.uniform(25, 70)
            frame = np.clip(img, 0, 255).astype(np.uint8)
            stamp = f"2026-01-01 23:{i // FPS // 60:02d}:{i // FPS % 60:02d}"
            cv.putText(frame, stamp, (8, 20), cv.FONT_HERSHEY_SIMPLEX, 0.55, 235, 1, cv.LINE_AA)
            vf = av.VideoFrame.from_ndarray(cv.cvtColor(frame, cv.COLOR_GRAY2BGR), format="bgr24")
            for packet in st.encode(vf):
                out.mux(packet)
        for packet in st.encode():
            out.mux(packet)
    return truth


def match(event, truth, radius=12):
    """Índice do inseto que explica a maior parte da trajetória, ou None."""
    for k, (a, b, pos, _, _) in enumerate(truth):
        hits = 0
        for frame, x, y in event["trajetoria"]:
            if a <= frame < b:
                tx, ty = pos(frame)
                hits += hypot(tx - x, ty - y) <= radius
        if hits >= 0.5 * len(event["trajetoria"]):
            return k
    return None


def evaluate(path, truth, cfg):
    from insect import video
    from insect.detection import Detector
    from insect.session import grayscale

    v = video.probe(path)
    d = Detector(cfg)
    events = []
    for i, t, frame in video.decode(v):
        if i % cfg.stride == 0:
            events.extend(d.step(grayscale(frame), i, t))
    events.extend(d.flush())
    found = [match(e, truth) for e in events]
    false = sum(k is None for k in found)
    hits = {k for k in found if k is not None}
    minutes = v.duration / 60
    return dict(
        eventos=len(events),
        falsos=false,
        falsos_por_min=round(false / minutes, 1),
        insetos=f"{len(hits)}/{len(truth)}",
        recall=len(hits) / len(truth),
        precisao=round((len(events) - false) / len(events), 3) if events else 1.0,
    )


SCENES = {
    "base": dict(seed=11),
    "granulado forte": dict(seed=5, grain=5.5, hot=70, crf=30),
    "vento forte": dict(seed=23, wind=1.8, gop=15),
    "berço": dict(seed=31, baby=True),
}


def summary(results):
    total = sum(r["falsos"] for r in results)
    found = sum(int(r["insetos"].split("/")[0]) for r in results)
    insects = sum(int(r["insetos"].split("/")[1]) for r in results)
    return dict(falsos=total, insetos=f"{found}/{insects}")


def main(names=None):
    from insect.detection import PRESETS, Settings

    configs = {"Padrão antigo": Settings.legacy(gpu=False)}
    for name, values in PRESETS.items():
        configs[name] = replace(Settings(gpu=False), **values)
    configs["Equilibrado sem memória"] = replace(Settings(gpu=False), body=False)
    with TemporaryDirectory() as tmp:
        scenes = []
        for name, options in SCENES.items():
            path = Path(tmp) / f"20260101_2300{len(scenes):02d}.mp4"
            scenes.append((name, path, render(path, **options)))
        for name, cfg in configs.items():
            if names and not any(n in name for n in names):
                continue
            results = [evaluate(path, truth, cfg) for _, path, truth in scenes]
            print(f"{name:28s}", summary(results), flush=True)
            for (scene, _, _), r in zip(scenes, results):
                print(f"    {scene:18s}", r, flush=True)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
