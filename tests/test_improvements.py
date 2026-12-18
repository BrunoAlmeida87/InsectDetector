import json
import os
import sqlite3
import unittest
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import numpy as np
from PySide6.QtWidgets import QApplication

from insect import learning, report, session, video
from insect.detection import PRESETS, Detector, Settings
from tests import benchmark
from tests.synthetic import generate


def episode_rows(folder):
    db = session.connect(folder)
    try:
        return sorted(
            (r["horario"], r["horario_fim"], tuple(r["caixa"]), r["quadros"], r["arquivo"])
            for r in report.records(db, "episodes")
        )
    finally:
        db.close()


def rows(folder):
    db = session.connect(folder)
    try:
        return sorted(
            (r["horario"], r["x"], r["y"], r["frame"], r["arquivo"], r["categoria"])
            for r in report.records(db)
        )
    finally:
        db.close()


class Base(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)


class FalseAlerts(Base):
    def test_night_scene(self):
        """Cena noturna com folhas, granulado e pixels quentes (primeiros 30 s)."""
        path = self.root / "20260101_230000.mp4"
        truth = benchmark.render(path, frames=450)
        visible = [t for t in truth if t[0] < 450]
        new = benchmark.evaluate(path, visible, Settings(gpu=False))
        old = benchmark.evaluate(path, visible, Settings.legacy(gpu=False))
        self.assertGreater(old["falsos"], 500)
        self.assertLessEqual(new["falsos"], 2)
        found = int(new["insetos"].split("/")[0])
        self.assertGreaterEqual(found, int(old["insetos"].split("/")[0]))
        self.assertGreaterEqual(found, 3)

    def test_crib_large_motion_memory(self):
        """Mão, dedos e cobertor de uma criança não viram ocorrências (primeiros 24 s)."""
        from dataclasses import replace

        path = self.root / "20260101_230000.mp4"
        truth = benchmark.render(path, frames=360, seed=31, baby=True)
        visible = [t for t in truth if t[0] < 360]
        without = benchmark.evaluate(path, visible, replace(Settings(gpu=False), body=False))
        memory = benchmark.evaluate(path, visible, Settings(gpu=False))
        self.assertGreaterEqual(without["falsos"], 3)
        self.assertEqual(memory["falsos"], 0)
        self.assertEqual(memory["insetos"], without["insetos"])

    def test_large_motion_memory_and_constant_motion(self):
        """A memória cobre o objeto grande, não o resto, e se desliga onde tudo balança."""
        d = Detector(Settings())
        yy, xx = np.mgrid[0:240, 0:320]
        for i in range(400):
            frame = np.full((240, 320), 40, np.float32)
            # "Mão" de borda suave que se mexe devagar, só nos quadros 100–130.
            # Precisa ter mais pixels em movimento que o maior inseto (400 px²).
            moving = 100 <= i < 130
            hx = 75 + (4 * np.sin((i - 100) * 0.3) if moving else 0)
            hy = 120 + (3 * np.sin((i - 100) * 0.2) if moving else 0)
            frame += 60 * np.exp(-((((xx - hx) / 34) ** 2 + ((yy - hy) / 22) ** 2) ** 2))
            # Cortina de borda suave que balança devagar e sem parar, à direita.
            cx = 260 + 5 * np.sin(i * 0.35)
            frame += 50 * np.exp(-((((xx - cx) / 30) ** 2 + ((yy - 120) / 70) ** 2) ** 2))
            d.step(np.clip(frame, 0, 255).astype(np.uint8), i, i / 15)
            if i == 115:
                near = d.body_time >= i / 15 - 1.5
                self.assertTrue(near[120 // 16, 75 // 16])  # sobre a mão
                self.assertFalse(near[120 // 16, 170 // 16])  # longe dela
        # Depois de ~25 s balançando, a cortina não é mais tratada como corpo:
        # a memória continua valendo só para movimento de vez em quando.
        self.assertGreater(d.body_level[120 // 16, 230 // 16], 0.6)
        self.assertLess(d.body_level[120 // 16, 75 // 16], 0.6)

    def test_motion_episodes(self):
        """Cada surto de movimento da criança vira um episódio; folhas não."""
        from tests.benchmark import BOUTS

        def episodes(path):
            d = Detector(Settings(gpu=False))
            found = []
            for i, t, frame in video.decode(video.probe(path)):
                d.step(session.grayscale(frame), i, t)
                found += d.take_episodes()
            d.flush()
            return found + d.take_episodes()

        crib = self.root / "20260101_230000.mp4"
        benchmark.render(crib, frames=700, seed=31, baby=True)
        found = episodes(crib)
        # Surtos com mão ou braço; os de "dedos" mexem pouco para serem grandes.
        bouts = [(a / 15, b / 15) for a, b, kind in BOUTS if kind != "dedos" and b <= 700]
        self.assertEqual(len(found), len(bouts))
        for (a, b), e in zip(bouts, found):
            self.assertLess(abs(e["inicio"] - a), 1.0)
            self.assertLess(abs(e["fim"] - b), 1.0)
            # A caixa cobre a mão da criança (x≈150, y≈205 na cena).
            x0, y0, x1, y1 = e["caixa"]
            self.assertTrue(x0 <= 150 <= x1 and y0 <= 205 <= y1)
            # O clipe cobre o episódio inteiro, com folga.
            self.assertLessEqual(e["segundos"] - e["antes"], e["inicio"] - 1.9)
            self.assertGreaterEqual(e["segundos"] + e["depois"], e["fim"] + 1.9)

        leaves = self.root / "20260101_230100.mp4"
        benchmark.render(leaves, frames=450, seed=23, wind=1.8, gop=15)
        self.assertEqual(episodes(leaves), [])

    def test_static_hot_pixel_and_jitter(self):
        """Pixel quente piscando e tremor no lugar não viram ocorrência."""
        rng = np.random.default_rng(3)
        d = Detector(Settings(minimum=1))
        events = []
        for i in range(200):
            frame = np.full((120, 160), 40, np.uint8)
            if rng.random() < 0.6:
                frame[60, 80] = 200
            frame[30 + int(rng.integers(0, 3)), 120 + int(rng.integers(0, 3))] = 180
            events.extend(d.step(frame, i, i / 15))
        events.extend(d.flush())
        self.assertEqual(events, [])

    def test_one_object_one_event_across_short_gap(self):
        """Uma falha de 4 quadros não divide a trajetória em duas ocorrências."""
        d = Detector(Settings())
        events = []
        for i in range(40):
            frame = np.full((120, 200), 30, np.uint8)
            if not 18 <= i < 22:
                frame[60:62, 10 + 4 * i : 12 + 4 * i] = 200
            events.extend(d.step(frame, i, i / 15))
        events.extend(d.flush())
        self.assertEqual(len(events), 1)
        self.assertGreaterEqual(len(events[0]["trajetoria"]), 30)


class Sessions(Base):
    def videos(self):
        result = []
        for k, name in enumerate(["20260101_235955", "20260102_000007", "20260102_000019"]):
            p = self.root / f"{name}.mp4"
            generate(p, "dot" if k == 1 else "mixed")
            result.append(video.probe(p))
        return result

    def test_parallel_matches_sequential_and_resumes(self):
        vs = self.videos()
        begin, end = min(v.date for v in vs), max(v.end for v in vs)
        results, moves = {}, {}
        for workers in (1, 3):
            folder = self.root / f"w{workers}"
            session.create(folder, vs, Settings(gpu=False, workers=workers), begin, end)
            session.run(folder)
            results[workers] = rows(folder)
            moves[workers] = episode_rows(folder)
        self.assertTrue(results[1])
        self.assertEqual(results[1], results[3])
        self.assertTrue(moves[1])  # o retângulo que atravessa o vídeo "mixed"
        self.assertEqual(moves[1], moves[3])

        folder = self.root / "cancel"
        session.create(folder, vs, Settings(gpu=False, workers=3), begin, end)

        def stop(fraction, message):
            # O progresso chega a cada 0,25 s e a análise toda dura menos de 1 s:
            # cancela no primeiro relatório com a análise já em andamento.
            if 0 < fraction < 0.85:
                raise session.Cancelled()

        with self.assertRaises(session.Cancelled):
            session.run(folder, update=stop)
        db = session.connect(folder)
        self.assertTrue(session.pending(db))
        db.close()
        session.run(folder)
        self.assertEqual(rows(folder), results[1])
        self.assertEqual(episode_rows(folder), moves[1])

    def test_old_session_is_migrated_and_keeps_behavior(self):
        p = self.root / "20260101_235955.mp4"
        generate(p, "mixed")
        v = video.probe(p)
        old = {k: val for k, val in asdict(Settings.legacy(gpu=False)).items()
               if k not in ("adaptive", "clutter", "displacement", "coherence",
                            "workers", "model_cutoff", "version")}
        cfg = Settings.load(old)
        self.assertEqual((cfg.version, cfg.adaptive, cfg.clutter), (1, False, False))
        folder = self.root / "antiga"
        folder.mkdir()
        db = sqlite3.connect(folder / "sessao.db")
        db.executescript("""
        CREATE TABLE settings(config TEXT, begin TEXT, end TEXT);
        CREATE TABLE files(video TEXT, done INTEGER DEFAULT 0, error TEXT DEFAULT '');
        CREATE TABLE checkpoint(idx INTEGER, tracks TEXT, previous BLOB, bg BLOB, shape TEXT);
        CREATE TABLE events(id INTEGER PRIMARY KEY, stamp TEXT, data TEXT,
          status TEXT DEFAULT 'Pendente', media INTEGER DEFAULT 0);
        """)
        db.execute("INSERT INTO settings VALUES(?,?,?)",
                   (json.dumps(old), v.date.isoformat(), v.end.isoformat()))
        db.execute("INSERT INTO files(video) VALUES(?)", (json.dumps(asdict(v)),))
        db.commit()
        db.close()
        session.run(folder)
        reference = self.root / "nova-com-legado"
        session.create(reference, [v], Settings.legacy(gpu=False), v.date, v.end)
        session.run(reference)
        self.assertEqual(rows(folder), rows(reference))
        # Sessão antiga ganha a tabela de episódios, vazia: sem a memória de
        # movimento grande (desligada no legado) não há episódios.
        self.assertEqual(episode_rows(folder), [])


class Learning(Base):
    def fake(self, folder, n, good):
        """Ocorrências artificiais: as boas são retas e longas; as falsas, tremidas."""
        rng = np.random.default_rng(1 if good else 2)
        session.create(
            folder,
            [video.Video(str(self.root / "x.mp4"), "2026-01-01T00:00:00", "Nome", 600, 15, 64, 48)],
            Settings(gpu=False),
            datetime(2026, 1, 1),
            datetime(2026, 1, 1, 0, 10),
        )
        db = session.connect(folder)
        with db:
            for k in range(n):
                length = int(rng.integers(8, 40))
                if good:
                    track = [[i, 10 + 3 * i, 20 + 1.5 * i] for i in range(length)]
                else:
                    track = [[i, 30 + rng.normal(0, 2), 20 + rng.normal(0, 2)] for i in range(length)]
                e = dict(trajetoria=track, velocidade=40 if good else 25, area_media=4,
                         suspeita=60, horario=f"2026-01-01 00:00:{k:02d}.000",
                         arquivo="x.mp4", segundos=k, frame=k, x=1, y=1,
                         categoria="Possível inseto voador")
                db.execute("INSERT INTO events(stamp,data,status) VALUES(?,?,?)",
                           (e["horario"], json.dumps(e), "Confirmada" if good else "Descartada"))
        db.close()

    def test_train_reevaluate_and_filter(self):
        with self.assertRaises(ValueError):
            learning.train(self.root)
        self.fake(self.root / "a", 25, True)
        self.fake(self.root / "b", 40, False)
        model = learning.train(self.root)
        self.assertTrue((self.root / learning.MODEL).exists())
        self.assertEqual(learning.Model.load(self.root / learning.MODEL).data["confirmadas"], 25)
        straight = dict(trajetoria=[[i, 3 * i, i] for i in range(20)], velocidade=40,
                        area_media=4, suspeita=60)
        shaky = dict(trajetoria=[[i, 5 + (i % 2), 5] for i in range(20)], velocidade=20,
                     area_media=4, suspeita=60)
        self.assertGreater(model.probability(straight), 0.8)
        self.assertLess(model.probability(shaky), 0.2)
        self.assertGreater(model.data["corte_sugerido"], 0)
        self.assertIn("Corte sugerido", learning.describe(model))

        # Reavaliar não muda marcações humanas; pendentes de baixa chance são filtradas.
        db = session.connect(self.root / "b")
        with db:
            db.execute("UPDATE events SET status='Pendente' WHERE id<=10")
        db.close()
        changed = session.reevaluate(self.root / "b", model, 50)
        self.assertEqual(changed, 10)
        db = session.connect(self.root / "b")
        statuses = dict(db.execute("SELECT status,count(*) FROM events GROUP BY status").fetchall())
        self.assertEqual(statuses, {learning.FILTERED: 10, "Descartada": 30})
        db.close()

        # Modelo treinado antes das medidas novas continua valendo.
        old = dict(model.data)
        keep = [k for k, name in enumerate(learning.FEATURES)
                if name not in ("fracao_corpo", "zona_corpo")]
        old["atributos"] = [learning.FEATURES[k] for k in keep]
        for key in ("media", "escala", "pesos"):
            old[key] = [model.data[key][k] for k in keep]
        legacy = learning.Model(old)
        self.assertAlmostEqual(legacy.probability(straight), model.probability(straight), 2)
        (self.root / "velho.json").write_text(json.dumps(old))
        self.assertIsNotNone(learning.Model.load(self.root / "velho.json"))
        old["atributos"] = old["atributos"][:-1] + ["medida_desconhecida"]
        (self.root / "velho.json").write_text(json.dumps(old))
        self.assertIsNone(learning.Model.load(self.root / "velho.json"))

    def test_model_filters_new_analysis(self):
        p = self.root / "20260101_235955.mp4"
        generate(p, "mixed")
        v = video.probe(p)
        model = learning.Model(dict(
            atributos=learning.FEATURES, media=[0] * len(learning.FEATURES),
            escala=[1] * len(learning.FEATURES), pesos=[0] * len(learning.FEATURES),
            vies=-5.0, confirmadas=10, falsas=10, analises=1, treinado="",
            validacao=[], corte_sugerido=50,
        ))
        folder = self.root / "filtrada"
        session.create(folder, [v], Settings(gpu=False, model_cutoff=50), v.date, v.end, model)
        session.run(folder)
        db = session.connect(folder)
        statuses = {s for (s,) in db.execute("SELECT status FROM events")}
        media = {m for (m,) in db.execute("SELECT media FROM events")}
        db.close()
        self.assertEqual(statuses, {learning.FILTERED})
        self.assertEqual(media, {0})  # sem imagens nem clipes para filtradas
        self.assertFalse(list(folder.glob("*.mp4")))


class Report(Base):
    def test_html_attributes_are_escaped(self):
        folder = self.root / "s"
        session.create(
            folder,
            [video.Video(str(self.root / "x.mp4"), "2026-01-01T00:00:00", "Nome", 60, 15, 64, 48)],
            Settings(gpu=False),
            datetime(2026, 1, 1),
            datetime(2026, 1, 1, 0, 1),
        )
        db = session.connect(folder)
        e = dict(horario="2026-01-01 00:00:01.000", categoria="c", arquivo="x", frame=1,
                 x=1, y=1, suspeita=1, trajetoria=[], original='a" onerror="alert(1)',
                 ampliada="b.png", clipe="c.mp4", segundos=1)
        ep = dict(horario="2026-01-01 00:00:02.000", horario_fim="2026-01-01 00:00:05.000",
                  duracao=3.0, arquivo="x", frame=30, segundos=2, x=5, y=6,
                  caixa=[1, 2, 9, 10], area=256, quadros=20)
        with db:
            db.execute("INSERT INTO events(stamp,data) VALUES(?,?)", (e["horario"], json.dumps(e)))
            db.execute("INSERT INTO episodes(stamp,data) VALUES(?,?)", (ep["horario"], json.dumps(ep)))
        report.export(db, folder)
        db.close()
        html = (folder / "relatorio.html").read_text(encoding="utf8")
        self.assertNotIn('" onerror="', html)
        self.assertIn("&quot; onerror=&quot;", html)
        lines = (folder / "episodios.csv").read_text(encoding="utf-8-sig").splitlines()
        self.assertTrue(lines[0].startswith("id;horario;horario_fim;duracao"))
        self.assertIn("2026-01-01 00:00:05.000;3.0", lines[1])


class Interface(Base):
    def test_presets_filters_and_timeline(self):
        from insect.ui import CUSTOM, Window

        QApplication.instance() or QApplication([])
        win = Window(self.root)
        try:
            self.assertEqual(win.preset.currentText(), next(iter(PRESETS)))
            win.preset.setCurrentText("Menos falsos alertas")
            self.assertEqual(win.options["persistence"].value(),
                             PRESETS["Menos falsos alertas"]["persistence"])
            win.options["persistence"].setValue(17)
            self.assertEqual(win.preset.currentText(), CUSTOM)
            win.preset.setCurrentText(next(iter(PRESETS)))
            self.assertIn("Sem modelo", win.model_info.text())

            folder = self.root / "s"
            session.create(
                folder,
                [video.Video(str(self.root / "x.mp4"), "2026-01-01T00:00:00", "Nome", 600, 15, 64, 48)],
                Settings(gpu=False),
                datetime(2026, 1, 1),
                datetime(2026, 1, 1, 0, 10),
            )
            db = session.connect(folder)
            with db:
                for k in range(450):
                    e = dict(horario=f"2026-01-01 00:{k // 60:02d}:{k % 60:02d}.000",
                             categoria="c", arquivo="x.mp4", frame=k, x=1, y=1, suspeita=5,
                             trajetoria=[[k, 1, 1]], segundos=k, velocidade=1, area_media=1,
                             probabilidade=k % 100)
                    db.execute("INSERT INTO events(stamp,data,status) VALUES(?,?,?)",
                               (e["horario"], json.dumps(e),
                                learning.FILTERED if k % 3 == 0 else "Pendente"))
            db.close()
            win.folder = folder
            win.refresh()
            self.assertEqual(len(win.timeline.points), 300)  # sem as filtradas
            self.assertIn("150 filtradas", win.count.text())
            win.filter.setCurrentText("Todas")
            self.assertEqual(len(win.timeline.points), 450)
            win.timeline_jump(420)
            self.assertEqual(win.review_offset, 400)
            self.assertEqual(win.listing.currentRow(), 20)
            win.order.setCurrentText("Maior probabilidade")
            self.assertEqual(win.listing.item(0, 6).text(), "99%")
            win.filter.setCurrentText("Filtradas pelo modelo")
            self.assertEqual(len(win.timeline.points), 150)
        finally:
            win.close()


    def test_score_filter_batch_marking_and_arrows(self):
        from unittest import mock

        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QMessageBox

        from insect.ui import Window

        QApplication.instance() or QApplication([])
        win = Window(self.root)
        try:
            folder = self.root / "lote"
            session.create(
                folder,
                [video.Video(str(self.root / "x.mp4"), "2026-01-01T00:00:00", "Nome", 600, 15, 64, 48)],
                Settings(gpu=False),
                datetime(2026, 1, 1),
                datetime(2026, 1, 1, 0, 10),
            )
            db = session.connect(folder)
            with db:
                for k in range(300):
                    e = dict(horario=f"2026-01-01 00:{k // 60:02d}:{k % 60:02d}.000",
                             categoria="c", arquivo="x.mp4", frame=k, x=1, y=1,
                             suspeita=k % 101, trajetoria=[[k, 1, 1]], segundos=k,
                             velocidade=1, area_media=1)
                    db.execute("INSERT INTO events(stamp,data,status) VALUES(?,?,?)",
                               (e["horario"], json.dumps(e), "Pendente"))
            db.close()
            win.folder = folder
            win.refresh()
            self.assertIn("de 300", win.page_label.text())

            # Faixa de pontuação 90–100: 11 + 11 + 8 (o terceiro ciclo vai só até 97)
            win.score_low.setValue(90)
            self.assertIn("de 30", win.page_label.text())
            self.assertTrue(all(int(r[3]) >= 90 for r in win.events))

            # Setas passam de uma ocorrência para outra
            win.tabs.setCurrentIndex(1)
            win.show()
            win.activateWindow()
            QTest.qWaitForWindowActive(win)
            win.listing.setFocus()
            win.jump(0)
            QTest.keyClick(win.listing, Qt.Key_Right)
            QTest.keyClick(win.listing, Qt.Key_Right)
            self.assertEqual(win.listing.currentRow(), 2)
            QTest.keyClick(win.listing, Qt.Key_Left)
            self.assertEqual(win.listing.currentRow(), 1)
            self.assertEqual(win.current["frame"], win.events[1][4])

            # Várias selecionadas + F marcam todas de uma vez
            win.listing.selectAll()
            with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                win.review("Descartada", advance=True)
            db = session.connect(folder)
            self.assertEqual(
                db.execute("SELECT count(*) FROM events WHERE status='Descartada'").fetchone()[0],
                30,
            )
            db.close()

            # Lista inteira do filtro, atravessando páginas
            win.score_low.setValue(0)
            win.score_high.setValue(30)
            win.filter.setCurrentText("Todas")
            with mock.patch.object(Window, "choose_mark", return_value="Descartada") as ask:
                win.mark_all()
            self.assertEqual(ask.call_args.args[0], 93)
            win.score_high.setValue(100)
            win.filter.setCurrentText("Falsos positivos")
            self.assertIn("de 123", win.page_label.text())
            # Paginação pelas setas: da última da página 1 vai para a página 2
            win.filter.setCurrentText("Todas")
            win.jump(len(win.events) - 1)
            QTest.keyClick(win.listing, Qt.Key_Right)
            self.assertEqual(win.review_offset, win.review_page_size)
            self.assertEqual(win.listing.currentRow(), 0)
            QTest.keyClick(win.listing, Qt.Key_Left)
            self.assertEqual(win.review_offset, 0)
            self.assertEqual(win.listing.currentRow(), win.review_page_size - 1)
            # Ocorrências marcadas uma a uma continuam avançando
            win.jump(0)
            win.review("Confirmada", advance=True)
            self.assertEqual(win.listing.currentRow(), 1)

            # Lista de episódios de movimento: tabela própria, colunas próprias.
            db = session.connect(folder)
            with db:
                for k in range(3):
                    ep = dict(horario=f"2026-01-01 00:0{k}:00.000",
                              horario_fim=f"2026-01-01 00:0{k}:04.500", categoria="Episódio de movimento",
                              arquivo="x.mp4", frame=k * 900, segundos=k * 60.0, inicio=k * 60.0,
                              fim=k * 60 + 4.5, duracao=4.5 - k, x=30, y=20, caixa=[10, 10, 50, 30],
                              area=512 * (k + 1), quadros=40, trajetoria=[[k * 900, 30, 20]],
                              antes=2.0, depois=4.5)
                    db.execute("INSERT INTO episodes(stamp,data) VALUES(?,?)",
                               (ep["horario"], json.dumps(ep)))
            db.close()
            win.filter.setCurrentText("Todas")
            win.source.setCurrentText("Episódios de movimento")
            self.assertEqual(win.listing.horizontalHeaderItem(2).text(), "Duração")
            self.assertIn("de 3", win.page_label.text())
            self.assertEqual(win.listing.item(0, 2).text(), "4.5 s")
            self.assertEqual(win.listing.item(2, 6).text(), "1536 px²")
            self.assertFalse(win.train_button.isEnabled())
            self.assertEqual(win.trace.track[0][1:], [10, 10])  # contorno da área
            win.order.setCurrentText("Maior área")
            self.assertEqual(win.listing.item(0, 6).text(), "1536 px²")
            win.jump(0)
            win.review("Confirmada")
            db = session.connect(folder)
            self.assertEqual(
                db.execute("SELECT count(*) FROM episodes WHERE status='Confirmada'").fetchone()[0], 1
            )
            # Marcações de episódios não mexem nas ocorrências nem no treino.
            self.assertEqual(
                db.execute("SELECT count(*) FROM events WHERE status='Confirmada'").fetchone()[0], 1
            )
            db.close()
            win.source.setCurrentText("Ocorrências de insetos")
            self.assertEqual(win.listing.horizontalHeaderItem(2).text(), "Pontuação heurística")
            self.assertTrue(win.train_button.isEnabled())
        finally:
            win.close()

if __name__ == "__main__":
    unittest.main()
