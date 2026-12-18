"""Uma pasta por análise. Eventos e estado do detector no mesmo commit.

Cada vídeo é analisado de forma independente (as trajetórias já eram
encerradas na troca de arquivo), por isso vários vídeos podem ser processados
ao mesmo tempo em processos separados, com o mesmo resultado da análise
sequencial. O banco usa WAL: a interface lê enquanto os processos gravam.
"""

import io
import json
import logging
import multiprocessing
import os
import sqlite3
import sys
import time
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path

import cv2 as cv
import numpy as np

from . import learning
from .detection import Detector, Settings
from .video import Video, decode, ordered

# Intervalo entre gravações de estado. O estado inclui o fundo em float32
# (8 MB em Full HD); gravar por tempo, e não a cada 600 quadros, reduz a
# escrita em disco quando a análise é rápida.
CHECKPOINT_SECONDS = 30
MAX_WORKERS = 4


class Cancelled(Exception):
    pass


# Episódios de movimento grande, separados das ocorrências de insetos: as
# marcações feitas neles não entram no treino do modelo.
EPISODES = """
CREATE TABLE IF NOT EXISTS episodes(id INTEGER PRIMARY KEY, stamp TEXT, data TEXT,
  status TEXT DEFAULT 'Pendente', media INTEGER DEFAULT 0);
CREATE INDEX IF NOT EXISTS episode_chronology ON episodes(stamp);
"""


def connect(folder):
    db = sqlite3.connect(folder / "sessao.db", timeout=60)
    # WAL permite leitura pela interface durante a gravação e vários
    # processos gravando em transações curtas.
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=NORMAL")
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='episodes'"
    ).fetchone() and db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='events'"
    ).fetchone():
        # Sessões anteriores aos episódios de movimento ganham a tabela vazia.
        with db:
            db.executescript(EPISODES)
    return db


def migrate(db):
    """Atualiza sessões criadas por versões anteriores, sem perder progresso."""
    columns = {row[1] for row in db.execute("PRAGMA table_info(checkpoint)")}
    if "file" not in columns:
        with db:
            db.execute("ALTER TABLE checkpoint ADD COLUMN file INTEGER")
            db.execute("ALTER TABLE checkpoint ADD COLUMN extra BLOB")
            # A versão anterior guardava só o estado do primeiro arquivo pendente.
            db.execute(
                "UPDATE checkpoint SET file=(SELECT min(rowid) FROM files WHERE done=0)"
            )


def create(folder, videos, cfg, begin, end, model=None):
    selected = [
        v for v in ordered(videos) if not v.error and v.date < end and v.end > begin
    ]
    if begin >= end or not selected:
        raise ValueError("Não há gravações válidas no intervalo.")
    if cfg.minimum > cfg.maximum or not (cfg.background or cfg.difference):
        raise ValueError("Revise os tamanhos e ative ao menos uma técnica de detecção.")
    folder.mkdir(parents=True, exist_ok=False)
    if model is not None:
        # Cópia fixa: a sessão usa sempre o modelo com que foi criada.
        model.save(folder / learning.MODEL)
    db = connect(folder)
    with db:
        db.executescript("""
        CREATE TABLE settings(config TEXT, begin TEXT, end TEXT);
        CREATE TABLE files(video TEXT, done INTEGER DEFAULT 0, error TEXT DEFAULT '');
        CREATE TABLE checkpoint(idx INTEGER, tracks TEXT, previous BLOB, bg BLOB,
          shape TEXT, file INTEGER, extra BLOB);
        CREATE TABLE events(id INTEGER PRIMARY KEY, stamp TEXT, data TEXT,
          status TEXT DEFAULT 'Pendente', media INTEGER DEFAULT 0);
        CREATE INDEX chronology ON events(stamp);
        """ + EPISODES)
        db.execute(
            "INSERT INTO settings VALUES(?,?,?)",
            (json.dumps(asdict(cfg)), begin.isoformat(), end.isoformat()),
        )
        db.executemany(
            "INSERT INTO files(video) VALUES(?)",
            [(json.dumps(asdict(v)),) for v in selected],
        )
    db.close()


def info(db):
    cfg, begin, end = db.execute("SELECT * FROM settings").fetchone()
    videos = [
        Video(**json.loads(row[0]))
        for row in db.execute("SELECT video FROM files ORDER BY rowid")
    ]
    return (
        videos,
        Settings.load(json.loads(cfg)),
        datetime.fromisoformat(begin),
        datetime.fromisoformat(end),
    )


def bounds(videos, begin, end):
    """Trecho de cada vídeo, em segundos desde o início dele, dentro do período."""
    return [
        (
            max(0, (begin - v.date).total_seconds()),
            min(v.duration, (end - v.date).total_seconds()),
        )
        for v in videos
    ]


def pack(arrays):
    buffer = io.BytesIO()
    np.savez(buffer, **arrays)
    return buffer.getvalue()


def unpack(blob):
    if not blob:
        return {}
    with np.load(io.BytesIO(blob)) as data:
        return {k: data[k] for k in data.files}


def save(db, video, events, model=None, cutoff=0):
    for e in events:
        e["arquivo"] = video.path
        e["origem_horario"] = video.source
        e["horario"] = (video.date + timedelta(seconds=e["segundos"])).isoformat(
            " ", "milliseconds"
        )
        status = "Pendente"
        if model is not None:
            e["probabilidade"] = round(100 * model.probability(e))
            if e["probabilidade"] < cutoff:
                status = learning.FILTERED
        db.execute(
            "INSERT INTO events(stamp,data,status) VALUES(?,?,?)",
            (e["horario"], json.dumps(e), status),
        )


def save_episodes(db, video, episodes):
    for e in episodes:
        e["arquivo"] = video.path
        e["origem_horario"] = video.source
        start = video.date + timedelta(seconds=e["inicio"])
        e["horario"] = start.isoformat(" ", "milliseconds")
        e["horario_fim"] = (video.date + timedelta(seconds=e["fim"])).isoformat(
            " ", "milliseconds"
        )
        db.execute(
            "INSERT INTO episodes(stamp,data) VALUES(?,?)", (e["horario"], json.dumps(e))
        )


def store(db, n, detector, index):
    """Grava o estado do detector para retomar o arquivo n do quadro index."""
    db.execute("DELETE FROM checkpoint WHERE file=?", (n,))
    if detector.previous is not None:
        db.execute(
            "INSERT INTO checkpoint(idx,tracks,previous,bg,shape,file,extra) "
            "VALUES(?,?,?,?,?,?,?)",
            (
                index,
                json.dumps(detector.tracks),
                detector.previous.tobytes(),
                detector.bg.tobytes(),
                json.dumps(detector.previous.shape),
                n,
                pack(detector.state()),
            ),
        )


def restore(db, n, detector):
    state = db.execute(
        "SELECT idx,tracks,previous,bg,shape,extra FROM checkpoint WHERE file=?", (n,)
    ).fetchone()
    if not state:
        return -1
    resume, tracks, prev, bg, shape, extra = state
    detector.tracks = json.loads(tracks)
    detector.previous = np.frombuffer(prev, np.uint8).reshape(json.loads(shape)).copy()
    detector.bg = np.frombuffer(bg, np.float32).reshape(detector.previous.shape).copy()
    detector.restore(unpack(extra))
    return resume


# FFmpeg exposes the native 8-bit luma plane even when chroma is subsampled.
# Respect row padding and limited video range without reallocating a scaler per frame.
_LUMA = np.clip(np.rint((np.arange(256) - 16) * 255 / 219), 0, 255).astype(np.uint8)


def grayscale(frame):
    if frame.format.name in ("yuv420p", "yuv422p", "yuv444p", "nv12", "yuvj420p"):
        plane = frame.planes[0]
        if plane.line_size >= frame.width:
            rows = np.ndarray(
                (frame.height, frame.width),
                dtype=np.uint8,
                buffer=plane,
                strides=(plane.line_size, 1),
            )
            if frame.color_range == 2 or frame.format.name == "yuvj420p":
                return rows
            return cv.LUT(rows, _LUMA)
    return frame.to_ndarray(format="gray")


def scan(db, n, v, cfg, a, b, check, progress, model=None):
    """Analisa o arquivo n. Grava eventos, estado e conclusão em lotes curtos.

    Os eventos ficam em memória até a próxima gravação de estado e entram no
    banco na mesma transação, para que uma queda não duplique nem perca nada.
    Transações curtas deixam vários processos gravarem no mesmo banco.
    """
    det = Detector(cfg)
    resume = restore(db, n, det)
    processed = resume
    pending = []
    episodes = []
    stamp = time.monotonic()
    last = -1
    cutoff = cfg.model_cutoff

    def commit(index):
        episodes.extend(det.take_episodes())
        with db:
            save(db, v, pending, model, cutoff)
            save_episodes(db, v, episodes)
            store(db, n, det, index)
        pending.clear()
        episodes.clear()

    def finish(error):
        episodes.extend(det.take_episodes())
        with db:
            save(db, v, pending, model, cutoff)
            save_episodes(db, v, episodes)
            db.execute("DELETE FROM checkpoint WHERE file=?", (n,))
            db.execute("UPDATE files SET done=1,error=? WHERE rowid=?", (error, n))
        pending.clear()
        episodes.clear()

    try:
        for i, t, frame in decode(v, gpu=cfg.gpu):
            check()
            last = t
            if t >= b:
                break
            if i <= resume or t < a or i % cfg.stride:
                if i % 60 == 0:
                    progress(max(0, t - a))
                continue
            pending.extend(det.step(grayscale(frame), i, t))
            processed = i
            if time.monotonic() - stamp >= CHECKPOINT_SECONDS:
                commit(i)
                stamp = time.monotonic()
            progress(t - a)
    except Cancelled:
        commit(processed)
        raise
    except (sqlite3.Error, MemoryError):
        raise
    except Exception as exc:
        logging.exception("Falha em %s", v.path)
        pending.extend(det.flush())
        finish(str(exc) or type(exc).__name__)
        return
    pending.extend(det.flush())
    if det.overloads:
        logging.warning(
            "%s: %d quadros com excesso de movimento", v.path, det.overloads
        )
    error = ""
    if last < b - max(1, 3 / v.fps):
        logging.error("Falha em %s: fim prematuro da gravação", v.path)
        error = "Fim prematuro da gravação"
    finish(error)
    progress(b - a)


def session_model(folder):
    return learning.Model.load(folder / learning.MODEL)


def workers_for(cfg, files):
    if files < 2:
        return 1
    wanted = cfg.workers or min(MAX_WORKERS, max(1, (os.cpu_count() or 2) // 2))
    return max(1, min(wanted, files))


# ---------------------------------------------------------------------------
# Execução em processos separados (um vídeo por processo).

_shared = {}


class _Capture(logging.Handler):
    """Guarda os registros do processo filho para o log principal."""

    def __init__(self):
        super().__init__(logging.INFO)
        self.lines = []

    def emit(self, record):
        self.lines.append((record.levelno, self.format(record)))


def _init(running, stop, done):
    _shared.update(running=running, stop=stop, done=done)


def _check():
    _shared["running"].wait()
    if _shared["stop"].is_set():
        raise Cancelled()


def _task(folder, n):
    capture = _Capture()
    capture.setFormatter(logging.Formatter("%(message)s"))
    root = logging.getLogger()
    root.addHandler(capture)
    root.setLevel(logging.INFO)
    folder = Path(folder)
    db = connect(folder)
    try:
        videos, cfg, begin, end = info(db)
        a, b = bounds(videos, begin, end)[n - 1]
        done = _shared["done"]

        def progress(seconds):
            done[n - 1] = seconds

        try:
            scan(db, n, videos[n - 1], cfg, a, b, _check, progress, session_model(folder))
        except Cancelled:
            return n, "cancelado", capture.lines
        return n, "", capture.lines
    finally:
        db.close()
        root.removeHandler(capture)


def _context():
    ctx = multiprocessing.get_context("spawn")
    if sys.platform == "win32":
        # Sem console: no executável portátil o python.exe roda sem janela e
        # os processos filhos abririam uma janela preta cada.
        quiet = Path(sys.executable).with_name("pythonw.exe")
        # O pythonw.exe de um venv não inicializa corretamente os filhos do
        # multiprocessing. O _pth identifica o runtime embutido do portátil.
        if quiet.exists() and quiet.with_name("python312._pth").exists():
            ctx.set_executable(str(quiet))
    return ctx


def parallel(folder, todo, workers, spans, total, finished, check, paused, update):
    ctx = _context()
    running, stop = ctx.Event(), ctx.Event()
    running.set()
    done = ctx.Array("d", len(spans), lock=False)
    failure = None
    with ProcessPoolExecutor(
        workers, mp_context=ctx, initializer=_init, initargs=(running, stop, done)
    ) as pool:
        futures = {pool.submit(_task, str(folder), n): n for n in todo}
        remaining = set(futures)
        try:
            while remaining:
                complete, remaining = wait(remaining, timeout=0.25, return_when=FIRST_COMPLETED)
                for future in complete:
                    n, status, lines = future.result()
                    for level, text in lines:
                        logging.log(level, text)
                    finished += spans[n - 1]
                    done[n - 1] = 0
                if paused():
                    running.clear()
                check()
                running.set()
                current = finished + sum(done)
                update(
                    current / total,
                    f"Analisando {len(todo) - len(remaining)}/{len(todo)} • "
                    f"{workers} vídeos em paralelo",
                )
        except BaseException as exc:
            failure = exc
            stop.set()
            running.set()
            for future in futures:
                try:
                    future.result()
                except Exception:
                    logging.exception("Processo de análise")
    if failure is not None:
        raise failure


def run(folder, check=lambda: None, update=lambda fraction, message: None, paused=lambda: False):
    db = connect(folder)
    try:
        migrate(db)
        videos, cfg, begin, end = info(db)
        model = session_model(folder)
        limits = bounds(videos, begin, end)
        spans = [b - a for a, b in limits]
        total = sum(spans)
        status = [row[0] for row in db.execute("SELECT done FROM files ORDER BY rowid")]
        todo = [n for n, flag in enumerate(status, 1) if not flag]
        finished = sum(s for s, flag in zip(spans, status) if flag)
        workers = workers_for(cfg, len(todo))
        if workers > 1:
            parallel(folder, todo, workers, spans, total, finished, check, paused, update)
        else:
            for n in todo:
                a, b = limits[n - 1]
                scan(
                    db,
                    n,
                    videos[n - 1],
                    cfg,
                    a,
                    b,
                    check,
                    lambda s: update(
                        (finished + s) / total,
                        f"Analisando {n}/{len(videos)}",
                    ),
                    model,
                )
                finished += spans[n - 1]
        failures = db.execute("SELECT count(*) FROM files WHERE error!=''").fetchone()[
            0
        ]
        filtered = db.execute(
            "SELECT count(*) FROM events WHERE status=?", (learning.FILTERED,)
        ).fetchone()[0]
        moves = db.execute("SELECT count(*) FROM episodes").fetchone()[0]
        message = f"Concluído • {failures} arquivo(s) com erro • clipes sob demanda"
        if filtered:
            message += f" • {filtered} filtrada(s) pelo modelo"
        if moves:
            message += f" • {moves} episódio(s) de movimento"
        update(1, message)
    finally:
        db.close()


def pending(db):
    """Há vídeos por analisar nesta sessão? Clipes são criados sob demanda."""
    files = db.execute("SELECT count(*) FROM files WHERE done=0").fetchone()[0]
    return bool(files)


def reevaluate(folder, model, cutoff):
    """Aplica um modelo novo às ocorrências já gravadas.

    Atualiza a probabilidade de todas e move entre Pendente e Filtrada conforme
    o corte. Marcações feitas pelo revisor não mudam.
    """
    db = connect(folder)
    try:
        rows = db.execute("SELECT id,data,status FROM events").fetchall()
        changed = 0
        with db:
            for key, payload, status in rows:
                event = json.loads(payload)
                event["probabilidade"] = round(100 * model.probability(event))
                new = status
                if status in ("Pendente", learning.FILTERED):
                    new = (
                        learning.FILTERED
                        if cutoff and event["probabilidade"] < cutoff
                        else "Pendente"
                    )
                changed += new != status
                db.execute(
                    "UPDATE events SET data=?,status=? WHERE id=?",
                    (json.dumps(event), new, key),
                )
        model.save(folder / learning.MODEL)
        return changed
    finally:
        db.close()
