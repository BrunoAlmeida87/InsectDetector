"""Uma pasta por análise. Eventos e estado do detector no mesmo commit."""

import json
import logging
import sqlite3
from dataclasses import asdict
from datetime import datetime, timedelta

import cv2 as cv
import numpy as np

from .detection import Detector, Settings
from .report import evidence
from .video import Video, decode, ordered


class Cancelled(Exception):
    pass


def connect(folder):
    return sqlite3.connect(folder / "sessao.db", timeout=15)


def create(folder, videos, cfg, begin, end):
    selected = [
        v for v in ordered(videos) if not v.error and v.date < end and v.end > begin
    ]
    if begin >= end or not selected:
        raise ValueError("Não há gravações válidas no intervalo.")
    if cfg.minimum > cfg.maximum or not (cfg.background or cfg.difference):
        raise ValueError("Revise os tamanhos e ative ao menos uma técnica de detecção.")
    folder.mkdir(parents=True, exist_ok=False)
    db = connect(folder)
    with db:
        db.executescript("""
        CREATE TABLE settings(config TEXT, begin TEXT, end TEXT);
        CREATE TABLE files(video TEXT, done INTEGER DEFAULT 0, error TEXT DEFAULT '');
        CREATE TABLE checkpoint(idx INTEGER, tracks TEXT, previous BLOB, bg BLOB, shape TEXT);
        CREATE TABLE events(id INTEGER PRIMARY KEY, stamp TEXT, data TEXT,
          status TEXT DEFAULT 'Pendente', media INTEGER DEFAULT 0);
        CREATE INDEX chronology ON events(stamp);
        """)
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
        Settings(**json.loads(cfg)),
        datetime.fromisoformat(begin),
        datetime.fromisoformat(end),
    )


def checkpoint(db, detector, index):
    db.execute("DELETE FROM checkpoint")
    if detector.previous is not None:
        db.execute(
            "INSERT INTO checkpoint VALUES(?,?,?,?,?)",
            (
                index,
                json.dumps(detector.tracks),
                detector.previous.tobytes(),
                detector.bg.tobytes(),
                json.dumps(detector.previous.shape),
            ),
        )
    db.commit()


def save(db, video, events):
    for e in events:
        e["arquivo"] = video.path
        e["origem_horario"] = video.source
        e["horario"] = (video.date + timedelta(seconds=e["segundos"])).isoformat(
            " ", "milliseconds"
        )
        db.execute(
            "INSERT INTO events(stamp,data) VALUES(?,?)", (e["horario"], json.dumps(e))
        )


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


def scan(db, v, cfg, a, b, check, progress):
    det = Detector(cfg)
    resume = -1
    state = db.execute("SELECT * FROM checkpoint").fetchone()
    if state:
        resume, tracks, prev, bg, shape = state
        det.tracks = json.loads(tracks)
        det.previous = np.frombuffer(prev, np.uint8).reshape(json.loads(shape)).copy()
        det.bg = np.frombuffer(bg, np.float32).reshape(det.previous.shape).copy()
    processed = resume
    last = -1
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
            events = det.step(grayscale(frame), i, t)
            save(db, v, events)
            processed = i
            if i % 600 == 0:
                checkpoint(db, det, i)
            progress(t - a)
    except Cancelled:
        checkpoint(db, det, processed)
        raise
    save(db, v, det.events(det.tracks))
    if det.overloads:
        logging.warning(
            "%s: %d quadros com excesso de movimento", v.path, det.overloads
        )
    if last < b - max(1, 3 / v.fps):
        raise ValueError("Fim prematuro da gravação")


def run(folder, check=lambda: None, update=lambda fraction, message: None):
    db = connect(folder)
    try:
        videos, cfg, begin, end = info(db)
        bounds = [
            (
                max(0, (begin - v.date).total_seconds()),
                min(v.duration, (end - v.date).total_seconds()),
            )
            for v in videos
        ]
        total = sum(b - a for a, b in bounds)
        elapsed = 0
        for n, (v, (a, b)) in enumerate(zip(videos, bounds), 1):
            if not db.execute("SELECT done FROM files WHERE rowid=?", (n,)).fetchone()[
                0
            ]:
                error = ""
                try:
                    scan(
                        db,
                        v,
                        cfg,
                        a,
                        b,
                        check,
                        lambda s: update(
                            0.85 * (elapsed + s) / total,
                            f"Analisando {n}/{len(videos)}",
                        ),
                    )
                except Cancelled:
                    raise
                except (sqlite3.Error, MemoryError):
                    raise
                except Exception as exc:
                    logging.exception("Falha em %s", v.path)
                    error = str(exc) or type(exc).__name__
                db.execute("UPDATE files SET done=1,error=? WHERE rowid=?", (error, n))
                db.execute("DELETE FROM checkpoint")
                db.commit()
            elapsed += b - a
        lookup = {v.path: v for v in videos}
        count = db.execute("SELECT count(*) FROM events").fetchone()[0]
        for key, payload in db.execute(
            "SELECT id,data FROM events WHERE media=0 ORDER BY id"
        ):
            check()
            update(0.85 + 0.15 * (key - 1) / count, f"Gerando evidências {key}/{count}")
            event = json.loads(payload)
            try:
                event.update(evidence(folder, key, event, lookup, check))
                media = 1
            except Cancelled:
                raise
            except Exception as exc:
                logging.exception("Evidência %s", key)
                event["erro"] = str(exc) or type(exc).__name__
                media = -1
            db.execute(
                "UPDATE events SET data=?,media=? WHERE id=?",
                (json.dumps(event), media, key),
            )
            db.commit()
        failures = db.execute("SELECT count(*) FROM files WHERE error!=''").fetchone()[
            0
        ]
        missing = db.execute("SELECT count(*) FROM events WHERE media=-1").fetchone()[0]
        update(
            1,
            f"Concluído • {failures} arquivo(s) com erro • {missing} evidência(s) incompleta(s)",
        )
    finally:
        db.close()
