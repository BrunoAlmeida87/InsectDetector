"""Teste de volume opcional com vídeo cinza de 12 h a 15 FPS."""

import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import av
import numpy as np
import psutil

from insect import session, video
from insect.detection import Detector, Settings


def main():
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "20260101_120000.mp4"
        total = 648000
        image = np.full((48, 64, 3), 128, np.uint8)
        with av.open(str(path), "w") as out:
            stream = out.add_stream("libx264", rate=15, options={"preset": "ultrafast"})
            stream.width, stream.height, stream.pix_fmt = 64, 48, "yuv420p"
            for _ in range(total):
                frame = av.VideoFrame.from_ndarray(image, format="bgr24")
                for packet in stream.encode(frame):
                    out.mux(packet)
            for packet in stream.encode():
                out.mux(packet)
        v = video.probe(path)
        folder = Path(tmp) / "run"
        session.create(folder, [v], Settings(gpu=False), v.date, v.end)
        original = Detector.step
        checked = 0
        start = time.monotonic()

        def count(self, gray, i, t):
            nonlocal checked
            assert i == checked
            checked += 1
            if checked % 100000 == 0:
                print(
                    checked,
                    psutil.Process().memory_info().rss // 1048576,
                    "MiB",
                    flush=True,
                )
            return original(self, gray, i, t)

        with patch.object(Detector, "step", count):
            session.run(folder)
        db = session.connect(folder)
        assert db.execute("SELECT done,error FROM files").fetchall() == [(1, "")]
        assert db.execute("SELECT count(*) FROM events").fetchone()[0] == 0
        db.close()
        assert checked == total
        print(checked, "quadros em", round(time.monotonic() - start, 2), "s de análise")


if __name__ == "__main__":
    main()
