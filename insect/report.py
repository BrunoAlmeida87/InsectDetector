"""Criação de evidências locais e relatórios portáteis dentro da sessão."""

import csv
import json
from datetime import timedelta
from fractions import Fraction
from html import escape

import av
import cv2 as cv

from .video import decode, preview


def clip_segments(event, videos):
    """Trechos efetivamente usados no clipe, inclusive vídeos adjacentes.

    Ocorrências usam 5 s de cada lado; episódios de movimento trazem em "antes" e
    "depois" o contexto que cobre o episódio inteiro.
    """
    video = videos[event["arquivo"]]
    center = video.date + timedelta(seconds=event["segundos"])
    begin = center - timedelta(seconds=event.get("antes", 5))
    end = center + timedelta(seconds=event.get("depois", 5))
    ranges = []
    for v in videos.values():
        a, b = max(begin, v.date), min(end, v.end)
        if v != video:
            if v.date < video.date:
                b = min(b, video.date)
            else:
                a = max(a, video.end)
        if a < b:
            ranges.append((a, b, v))
    segments = []
    until = begin
    for a, b, v in sorted(ranges, key=lambda r: r[0]):
        start = max(a, until)
        if start < b:
            segments.append((start, b, v))
            until = b
    return segments


def clip_offset(event, videos):
    """Segundos entre o primeiro quadro gravado e o instante da ocorrência."""
    video = videos[event["arquivo"]]
    center = video.date + timedelta(seconds=event["segundos"])
    elapsed = 0.0
    for start, end, _ in clip_segments(event, videos):
        if center <= start:
            break
        elapsed += (min(center, end) - start).total_seconds()
        if center <= end:
            break
    return elapsed


def evidence(folder, key, event, videos, check):
    video = videos[event["arquivo"]]
    image = preview(video, event["segundos"])
    x, y = event["x"], event["y"]
    patch = image[max(0, y - 48) : y + 49, max(0, x - 48) : x + 49]
    names = dict(original=f"{key}.png", ampliada=f"{key}_zoom.png", clipe=f"{key}.mp4")
    zoom = cv.resize(patch, None, fx=5, fy=5, interpolation=cv.INTER_NEAREST)
    for name, data in [("original", image), ("ampliada", zoom)]:
        ok, encoded = cv.imencode(".png", data)
        if not ok:
            raise ValueError("Falha na codificação PNG")
        (folder / names[name]).write_bytes(encoded.tobytes())
    count = 0
    rate = Fraction(video.fps).limit_denominator(1000)
    with av.open(str(folder / names["clipe"]), "w") as out:
        codec = "libx264" if "libx264" in av.codecs_available else "mpeg4"
        stream = out.add_stream(codec, rate=rate)
        if codec == "libx264":
            stream.options = {"preset": "veryfast", "crf": "18"}
        stream.width, stream.height = (
            video.width + video.width % 2,
            video.height + video.height % 2,
        )
        stream.pix_fmt = "yuv420p"
        stream.bit_rate = 4_000_000
        for start, b, v in clip_segments(event, videos):
            for _, t, frame in decode(v, (start - v.date).total_seconds()):
                check()
                if t >= (b - v.date).total_seconds():
                    break
                frame = frame.reformat(
                    width=stream.width, height=stream.height, format="yuv420p"
                )
                frame.pts, frame.time_base = count, 1 / rate
                for packet in stream.encode(frame):
                    out.mux(packet)
                count += 1
        for packet in stream.encode():
            out.mux(packet)
    if not count:
        raise ValueError("Clipe vazio")
    return names


def records(db, table="events"):
    for key, payload, status in db.execute(
        f"SELECT id,data,status FROM {table} ORDER BY stamp,id"
    ):
        yield dict(id=key, **json.loads(payload), revisao=status)


EPISODE_COLUMNS = [
    "id",
    "horario",
    "horario_fim",
    "duracao",
    "origem_horario",
    "arquivo",
    "frame",
    "segundos",
    "x",
    "y",
    "caixa",
    "area",
    "quadros",
    "revisao",
    "original",
    "ampliada",
    "clipe",
]


def export(db, folder):
    columns = [
        "id",
        "horario",
        "origem_horario",
        "arquivo",
        "frame",
        "segundos",
        "x",
        "y",
        "area_media",
        "velocidade",
        "suspeita",
        "categoria",
        "revisao",
        "probabilidade",
        "retidao",
        "contraste",
        "duracao",
        "residuo",
        "corpo",
        "zona_corpo",
        "original",
        "ampliada",
        "clipe",
        "trajetoria",
        "erro",
    ]
    with (
        (folder / "eventos.csv").open("w", encoding="utf-8-sig", newline="") as f,
        (folder / "eventos.json").open("w", encoding="utf8") as j,
        (folder / "relatorio.html").open("w", encoding="utf8") as h,
    ):
        writer = csv.DictWriter(
            f, fieldnames=columns, delimiter=";", extrasaction="ignore"
        )
        writer.writeheader()
        h.write("""<!doctype html><meta charset=utf-8><title>Insect Detector</title>
        <style>body{background:#101721;color:#dae5ef;font:16px system-ui;margin:5%}
        article{background:#1d2a39;padding:20px;margin:15px 0;overflow-wrap:anywhere}
        a{color:#68e4c0}img{max-width:300px;vertical-align:middle}</style>
        <h1>Insect Detector</h1>Hipóteses de movimento • horários estimados • pontuação heurística""")
        j.write("[")
        for n, r in enumerate(records(db)):
            writer.writerow(r)
            j.write(("," if n else "") + json.dumps(r, ensure_ascii=False))
            h.write(
                "<article><h2>"
                + escape(r["horario"] + " · " + r["categoria"])
                + "</h2>"
            )
            chance = (
                f" · probabilidade {r['probabilidade']}%" if "probabilidade" in r else ""
            )
            h.write(
                escape(
                    f"{r['arquivo']} · quadro {r['frame']} · ({r['x']}, {r['y']}) "
                    f"· pontuação {r['suspeita']}/100{chance} · {r['revisao']}"
                )
            )
            if "original" in r:
                # Os nomes vêm do banco da sessão: escapar também os atributos
                # impede que um sessao.db alterado injete código no relatório.
                original, zoom, clip = (
                    escape(str(r[k]), quote=True) for k in ("original", "ampliada", "clipe")
                )
                h.write(
                    f'<p><a href="{original}"><img loading="lazy" src="{zoom}"> Original</a> '
                    f'<a href="{clip}">Vídeo</a></p>'
                )
            h.write(
                "<details><summary>Trajetória [quadro, x, y]</summary>"
                + escape(str(r["trajetoria"]))
                + "</details>"
                + escape(r.get("erro", ""))
                + "</article>"
            )
        j.write("]")
    with (folder / "episodios.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=EPISODE_COLUMNS, delimiter=";", extrasaction="ignore"
        )
        writer.writeheader()
        for r in records(db, "episodes"):
            writer.writerow(r)
