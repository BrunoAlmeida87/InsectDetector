"""Execute python -m tests.synthetic para criar uma amostra de demonstração."""

from pathlib import Path

import cv2 as cv
import numpy as np


def generate(path, kind="mixed", count=180):
    rng = np.random.default_rng(27)
    out = cv.VideoWriter(str(path), cv.VideoWriter_fourcc(*"mp4v"), 15, (320, 192))
    assert out.isOpened()
    try:
        for i in range(count):
            frame = rng.normal(50 + 45 * (i // 45 % 2), 1.7, (192, 320)).astype("uint8")
            if kind in ("mixed", "dot"):
                frame[30:32, 10 + i % 290 : 12 + i % 290] = 218
            if kind == "mixed":
                cv.circle(
                    frame,
                    (16 + (i * 4) % 280, 75 + int(16 * np.sin(i * 0.31))),
                    2,
                    185,
                    -1,
                )
                cv.circle(frame, (285 - i // 4, 115), 3, 155, -1)
                cv.circle(
                    frame, (90 + i // 3, 135 + i // 10), 1, int(frame[0, 0]) + 20, -1
                )
                if 35 <= i < 110:
                    cv.rectangle(frame, (i, 158), (i + 62, 189), 180, -1)
            out.write(cv.cvtColor(frame, cv.COLOR_GRAY2BGR))
    finally:
        out.release()


if __name__ == "__main__":
    p = Path(".amostras")
    p.mkdir(exist_ok=True)
    generate(p / "20260101_235955.mp4")
