"""Leitura somente para consulta, com relógio local e timestamps do fluxo."""

import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import av

EXT = {".mp4", ".mkv", ".avi", ".mov", ".ts"}
STAMP = re.compile(
    r"(?<!\d)(20\d\d)[_.-]?(\d\d)[_.-]?(\d\d)[_ T.-]?(\d\d)[:_.-]?(\d\d)[:_.-]?(\d\d)"
)


@dataclass
class Video:
    path: str
    start: str = ""
    source: str = ""
    duration: float = 0
    fps: float = 0
    width: int = 0
    height: int = 0
    error: str = ""
    modified: int = 0
    size: int = 0
    origin: float = 0

    @property
    def date(self):
        return datetime.fromisoformat(self.start)

    @property
    def end(self):
        return self.date + timedelta(seconds=self.duration)


def paths(inputs):
    seen = set()
    for name in inputs:
        root = Path(name)
        for p in root.rglob("*") if root.is_dir() else [root]:
            if p.suffix.lower() in EXT and not p.is_dir() and p.resolve() not in seen:
                seen.add(p.resolve())
                yield p.resolve()


def timestamp(p, meta, stat):
    for name in (p.stem, p.parent.name + "_" + p.stem):
        for m in STAMP.finditer(name):
            try:
                return datetime(*map(int, m.groups())), "Nome"
            except ValueError:
                pass
    for k, v in meta.items():
        if k.lower() in ("creation_time", "date", "creationdate"):
            try:
                return datetime.fromisoformat(
                    v.replace("Z", "+00:00")
                ).astimezone().replace(tzinfo=None), "Metadados"
            except (ValueError, OverflowError, OSError):
                pass
    return datetime.fromtimestamp(stat.st_mtime), "Modificação (revisar)"


def probe(path):
    p = Path(path)
    v = Video(str(p))
    try:
        s = p.stat()
        v.modified, v.size = s.st_mtime_ns, s.st_size
        if not s.st_size:
            v.error = "Vazio"
            return v
        with p.open("rb") as f:
            header = f.read(65536)
            if header in (bytes(len(header)), b"\xff" * len(header)):
                v.error = "Possível reserva da câmera"
                return v
        with av.open(str(p), "r", options={"protocol_whitelist": "file"}) as c:
            st = c.streams.video[0]
            v.fps = float(st.average_rate or st.guessed_rate or 0)
            frames = c.decode(st)
            first = next(frames)
            v.origin = first.time or 0
            v.width, v.height = first.width, first.height
            if not v.fps or first.is_corrupt:
                raise ValueError("FPS inválido ou quadro corrompido")
            v.duration = float(
                st.duration * st.time_base
                if st.duration
                else (c.duration or 0) / av.time_base
            )
            if v.duration <= 0:
                v.duration = (1 + sum(1 for _ in frames)) / v.fps
            start, v.source = timestamp(p, {**c.metadata, **st.metadata}, s)
            v.start = start.isoformat(timespec="milliseconds")
    except Exception as exc:
        v.error = "Inválido ou corrompido (" + type(exc).__name__ + ")"
        logging.warning("%s: %s", p, exc)
    return v


def ordered(videos):
    return sorted(videos, key=lambda v: (bool(v.error), v.start, v.path))


def gaps(videos):
    last = None
    for v in ordered(videos):
        if v.error:
            continue
        if last:
            dt = (v.date - last).total_seconds()
            if abs(dt) > 0.5:
                yield (
                    v.path,
                    ("Lacuna" if dt > 0 else "Sobreposição") + f" {abs(dt):.1f}s",
                )
        last = max(v.end, last or v.end)


def decode(v, offset=0, gpu=False, *, seek=True):
    """Busca por chave anterior para prévia e clipes. Análise começa no frame 0."""
    stat = Path(v.path).stat()
    if (stat.st_size, stat.st_mtime_ns) != (v.size, v.modified):
        raise ValueError("Arquivo mudou desde a importação")
    avi = Path(v.path).suffix.lower() == ".avi"
    last = -1
    for hardware in [True, False] if gpu else [False]:
        try:
            options = {}
            if hardware:
                from av.codec.hwaccel import HWAccel

                options["hwaccel"] = HWAccel(
                    device_type="cuda", allow_software_fallback=True
                )
            with av.open(
                v.path, "r", options={"protocol_whitelist": "file"}, **options
            ) as c:
                st = c.streams.video[0]
                if offset > 0 and seek and not avi:
                    try:
                        c.seek(int((v.origin + offset) / st.time_base), stream=st)
                    except av.error.FFmpegError:
                        pass
                for i, frame in enumerate(c.decode(st)):
                    if i <= last:
                        continue
                    if frame.is_corrupt:
                        raise ValueError(f"Quadro corrompido {i}")
                    t = (
                        frame.time - v.origin
                        if not avi and frame.time is not None
                        else i / v.fps
                    )
                    if (
                        seek
                        and offset > 0
                        and last < 0
                        and (frame.time is None or t > offset + 0.5 / v.fps)
                    ):
                        # Some TS files seek to the next keyframe instead of the preceding one.
                        break
                    if t + 0.00001 < offset:
                        continue
                    if (frame.width, frame.height) != (v.width, v.height):
                        raise ValueError("A resolução mudou durante a gravação")
                    last = i
                    yield i, t, frame
            if offset > 0 and seek and last < 0:
                yield from decode(v, offset, seek=False)
            return
        except Exception:
            if not hardware:
                raise
            logging.warning("CUDA indisponível para %s, usando CPU", v.path)


def preview(v, t):
    return next(decode(v, t))[2].to_ndarray(format="bgr24")
