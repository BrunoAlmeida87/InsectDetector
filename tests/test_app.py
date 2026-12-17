import csv
import json
import os
import time
import unittest
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import av
import numpy as np
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from insect import report, session, video
from insect.detection import MODES, Detector, Settings
from insect.ui import ClipDialog, Window
from tests.synthetic import generate


class Sample(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "20260101_235955.mp4"
        generate(self.path, "dot")
        self.v = video.probe(self.path)
        self.assertFalse(self.v.error)
        self.folder = self.root / "results"

    def create(self, folder=None):
        session.create(
            folder or self.folder,
            [self.v],
            Settings(gpu=False),
            self.v.date,
            self.v.end,
        )

    def read(self, folder=None):
        db = session.connect(folder or self.folder)
        self.addCleanup(db.close)
        self.assertEqual(
            db.execute("SELECT done,error FROM files").fetchall(), [(1, "")]
        )
        return list(report.records(db))

    def test_import(self):
        folder = self.root / "nested"
        folder.mkdir()
        for name, data in [
            ("a.ts", b""),
            ("b.MKV", bytes(10000)),
            ("c.mov", b"broken"),
        ]:
            (folder / name).write_bytes(data)
        files = list(video.paths([self.root, self.path]))
        self.assertEqual(len(files), 4)
        self.assertEqual(sum(bool(video.probe(f).error) for f in files), 3)
        self.assertEqual(self.v.date, datetime(2026, 1, 1, 23, 59, 55))
        self.assertEqual((self.v.width, self.v.height, self.v.fps), (320, 192, 15))
        later = video.Video("two", "2026-01-02T00:00:08", duration=5)
        overlap = video.Video("three", "2026-01-02T00:00:10", duration=5)
        self.assertEqual(
            list(video.gaps([overlap, self.v, later])),
            [("two", "Lacuna 1.0s"), ("three", "Sobreposição 3.0s")],
        )

    def test_modes_and_large_object(self):
        generate(self.path, "mixed")
        v = video.probe(self.path)
        for mode in MODES:
            d = Detector(Settings(mode=mode))
            events = []
            for i, t, f in video.decode(v):
                if i % d.cfg.stride == 0:
                    events.extend(d.step(f.to_ndarray(format="gray"), i, t))
            events.extend(d.events(d.tracks))
            self.assertEqual(d.previous.shape, (192, 320))
            self.assertTrue(any(e["x"] > 220 and 110 < e["y"] < 120 for e in events))
            self.assertTrue(any(e["y"] < 35 for e in events))
            self.assertTrue(any("voador" in e["categoria"] for e in events))
            if mode == MODES[1]:
                self.assertFalse(any(e["y"] >= 158 for e in events))

    def test_noise_and_brightness(self):
        generate(self.path, "noise")
        d = Detector(Settings())
        for i, t, f in video.decode(video.probe(self.path)):
            self.assertFalse(d.step(f.to_ndarray(format="gray"), i, t))
        self.assertFalse(d.events(d.tracks))

    def test_single_pixel_and_roi(self):
        for roi, expected in [((0, 0, 1, 1), 1), ((0.5, 0, 1, 1), 0)]:
            d = Detector(Settings(mode=MODES[2], roi=roi, minimum=1))
            for i in range(12):
                frame = np.zeros((60, 140), np.uint8)
                frame[10, i + 20] = 25
                d.step(frame, i, i / 15)
            self.assertEqual(len(d.events(d.tracks)), expected)

    def test_clock_mask_preserves_other_regions(self):
        def detect(x, y, ignore):
            d = Detector(
                Settings(
                    mode=MODES[2], ignore_clock=ignore, minimum=1, persistence=2
                )
            )
            events = []
            for i in range(12):
                frame = np.zeros((100, 200), np.uint8)
                frame[y : y + 3, x + i * 2 : x + i * 2 + 3] = 180
                events.extend(d.step(frame, i, i / 15))
            events.extend(d.events(d.tracks))
            return events

        self.assertTrue(detect(10, 3, False))
        self.assertFalse(detect(10, 3, True))
        self.assertTrue(detect(80, 20, True))

    def test_edge_mask(self):
        def detect(ignore_edges):
            d = Detector(
                Settings(
                    mode=MODES[2], ignore_edges=ignore_edges,
                    minimum=1, persistence=2,
                )
            )
            events = []
            for i in range(12):
                frame = np.zeros((100, 200), np.uint8)
                frame[30 + i * 2 : 33 + i * 2, 3:6] = 180
                events.extend(d.step(frame, i, i / 15))
            events.extend(d.events(d.tracks))
            return events

        self.assertTrue(detect(False))
        self.assertFalse(detect(True))

    def test_resume(self):
        self.create()

        def interrupt(fraction, message):
            if fraction > 0.34:
                raise session.Cancelled()

        with self.assertRaises(session.Cancelled):
            session.run(self.folder, update=interrupt)
        session.run(self.folder)
        session.run(self.folder)
        continuous = self.root / "full"
        self.create(continuous)
        session.run(continuous)
        self.assertEqual(self.read(), self.read(continuous))
        self.assertEqual(len(self.read()), 1)

    def test_midnight_media_and_export(self):
        digest = sha256(self.path.read_bytes()).digest()
        begin = self.v.date + timedelta(seconds=4.8)
        end = self.v.date + timedelta(seconds=6.5)
        session.create(self.folder, [self.v], Settings(gpu=False), begin, end)
        session.run(self.folder)
        rows = self.read()
        self.assertTrue(rows)
        e = rows[0]
        self.assertTrue(all(72 <= p[0] < 98 for p in e["trajetoria"]))
        db = session.connect(self.folder)
        self.assertFalse(session.pending(db))
        self.assertEqual(db.execute("SELECT media FROM events WHERE id=?", (e["id"],)).fetchone(), (0,))
        self.assertFalse((self.folder / f'{e["id"]}.mp4').exists())
        event = json.loads(db.execute("SELECT data FROM events WHERE id=?", (e["id"],)).fetchone()[0])
        names = report.evidence(self.folder, e["id"], event, {self.v.path: self.v}, lambda: None)
        event.update(names)
        e.update(names)
        with db:
            db.execute("UPDATE events SET data=?,media=1 WHERE id=?", (json.dumps(event), e["id"]))
        db.close()
        with av.open(str(self.folder / e["clipe"])) as clip:
            self.assertGreaterEqual(sum(1 for _ in clip.decode(video=0)), 145)
        for col in ["original", "ampliada"]:
            self.assertTrue((self.folder / e[col]).read_bytes().startswith(b"\x89PNG"))
        db = session.connect(self.folder)
        report.export(db, self.folder)
        db.close()
        with (self.folder / "eventos.csv").open(encoding="utf-8-sig") as f:
            self.assertEqual(len(list(csv.DictReader(f, delimiter=";"))), len(rows))
        self.assertEqual(
            json.loads((self.folder / "eventos.json").read_text(encoding="utf8")), rows
        )
        self.assertIn(
            e["clipe"], (self.folder / "relatorio.html").read_text(encoding="utf8")
        )
        self.assertEqual(digest, sha256(self.path.read_bytes()).digest())

    def test_adjacent_clip(self):
        p = self.root / "20260102_000007.mp4"
        generate(p, "dot")
        v2 = video.probe(p)
        folder = self.folder
        folder.mkdir()
        names = report.evidence(
            folder,
            1,
            dict(arquivo=v2.path, segundos=1, x=24, y=30),
            {self.v.path: self.v, v2.path: v2},
            lambda: None,
        )
        with av.open(str(folder / names["clipe"])) as clip:
            self.assertEqual(sum(1 for _ in clip.decode(video=0)), 150)

    def test_clip_zoom_follows_trajectory(self):
        QApplication.instance() or QApplication([])
        event = dict(
            arquivo=self.v.path, segundos=5, frame=75, x=120, y=30,
            trajetoria=[[70, 100, 30], [75, 120, 30], [80, 140, 40]],
        )
        dlg = ClipDialog(self.path, event, [self.v])
        try:
            dlg.timer_clip.stop()
            self.assertEqual(dlg.target_at(75), (120, 30))
            self.assertEqual(dlg.target_at(77.5), (130, 35))
            dlg.seek_frame(75)
            dlg.zoom_button.click()
            self.assertEqual((dlg.frame_pixmap.width(), dlg.frame_pixmap.height()), (80, 48))
            dlg.zoom_button.click()
            self.assertEqual((dlg.frame_pixmap.width(), dlg.frame_pixmap.height()), (320, 192))
        finally:
            dlg.close()

    def test_formats_seek(self):
        for ext in ("mp4", "avi", "mov", "mkv", "ts"):
            path = self.root / ("video." + ext)
            with av.open(str(path), "w") as out:
                st = out.add_stream("libx264", rate=15)
                st.width, st.height, st.pix_fmt = 128, 96, "yuv420p"
                for i in range(45):
                    image = np.full((96, 128, 3), i * 5, dtype=np.uint8)
                    for packet in st.encode(
                        av.VideoFrame.from_ndarray(image, format="bgr24")
                    ):
                        out.mux(packet)
                for packet in st.encode():
                    out.mux(packet)
            v = video.probe(path)
            self.assertFalse(v.error)
            frames = [(t, f.to_ndarray(format="bgr24")) for _, t, f in video.decode(v)]
            self.assertEqual(len(frames), 45)
            for i in (4, 23, 44):
                t, expected = frames[i]
                np.testing.assert_array_equal(video.preview(v, t), expected)

    def test_gpu_fallback(self):
        with patch("av.codec.hwaccel.HWAccel", side_effect=RuntimeError("sem GPU")):
            with self.assertLogs(level="WARNING"):
                self.assertEqual(sum(1 for _ in video.decode(self.v, gpu=True)), 180)

    def test_changed_source(self):
        self.create()
        self.path.write_bytes(b"changed")
        with self.assertLogs(level="ERROR"):
            session.run(self.folder)
        db = session.connect(self.folder)
        self.assertIn("mudou", db.execute("SELECT error FROM files").fetchone()[0])
        db.close()

    def test_review_before_evidence(self):
        self.create()
        session.run(self.folder)
        db = session.connect(self.folder)
        key, payload = db.execute("SELECT id,data FROM events").fetchone()
        event = json.loads(payload)
        for name in ("original", "ampliada", "clipe"):
            event.pop(name, None)
        with db:
            db.execute(
                "UPDATE events SET data=?,media=0 WHERE id=?",
                (json.dumps(event), key),
            )
        db.close()

        app = QApplication.instance() or QApplication([])
        win = Window(self.root)
        win.show()
        try:
            with patch(
                "insect.ui.QFileDialog.getOpenFileName",
                return_value=(str(self.folder / "sessao.db"), ""),
            ):
                win.open_session()
            deadline = time.monotonic() + 20
            while win.trace.image.isNull() and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.01)
            self.assertFalse(win.trace.image.isNull())
            self.assertFalse(win.zoom.pixmap().isNull())
            win.clip()
            while win.worker and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.01)
            self.assertIsNone(win.worker)
            self.assertTrue(win.clip_dialog.isVisible())
            self.assertFalse(win.clip_dialog.frame_pixmap.isNull())
            full_size = win.clip_dialog.frame_pixmap.size()
            center = round(win.clip_dialog.center_seconds * win.clip_dialog.fps)
            x, y = win.clip_dialog.target_at(center)
            self.assertAlmostEqual(x, event["x"], delta=1)
            self.assertAlmostEqual(y, event["y"], delta=1)
            win.clip_dialog.zoom_button.click()
            self.assertTrue(win.clip_dialog.zoomed)
            self.assertEqual(win.clip_dialog.frame_pixmap.width(), full_size.width() // 4)
            self.assertEqual(win.clip_dialog.frame_pixmap.height(), full_size.height() // 4)
            win.clip_dialog.seek_frame(center)
            self.assertFalse(win.clip_dialog.frame_pixmap.isNull())
            win.clip_dialog.zoom_button.click()
            self.assertEqual(win.clip_dialog.frame_pixmap.size(), full_size)
            win.clip_dialog.toggle_playback()
            self.assertFalse(win.clip_dialog.timer_clip.isActive())
            win.clip_dialog.seek_frame(10)
            self.assertEqual(win.clip_dialog.seek_clip.value(), 10)
            win.clip_dialog.close()
            db = session.connect(self.folder)
            saved, media = db.execute(
                "SELECT data,media FROM events WHERE id=?", (key,)
            ).fetchone()
            db.close()
            self.assertEqual(media, 1)
            self.assertTrue((self.folder / json.loads(saved)["clipe"]).exists())
        finally:
            if hasattr(win, "clip_dialog"):
                win.clip_dialog.close()
            if win.worker:
                win.cancel()
                win.worker.wait()
                app.processEvents()
            win.close()

    def test_window(self):
        app = QApplication.instance() or QApplication([])
        win = Window(self.root)
        win.show()

        def wait(condition):
            deadline = time.monotonic() + 20
            while not condition():
                app.processEvents()
                time.sleep(0.01)
                if time.monotonic() > deadline:
                    self.fail("Tempo esgotado: " + win.status.text())

        try:
            win.add([self.path])
            wait(lambda: not win.worker and not win.canvas.image.isNull())
            self.assertEqual(win.grid.rowCount(), 1)
            center = win.canvas.rect().center()
            QTest.mousePress(win.canvas, Qt.LeftButton, pos=center)
            QTest.mouseRelease(win.canvas, Qt.LeftButton, pos=center + QPoint(30, 30))
            self.assertNotEqual(win.canvas.roi, (0, 0, 1, 1))
            win.reset_roi()
            win.options["gpu"].setChecked(False)
            win.start.click()
            win.pause.click()
            self.assertFalse(win.worker.ready.is_set())
            self.assertTrue(win.tabs.isEnabled())
            QTest.mouseClick(
                win.tabs.tabBar(),
                Qt.LeftButton,
                pos=win.tabs.tabBar().tabRect(1).center(),
            )
            self.assertEqual(win.tabs.currentIndex(), 1)
            self.assertTrue(win.refresh_button.isEnabled())
            self.assertFalse(win.review_buttons[0].isEnabled())
            self.assertIn("Mostrando", win.page_label.text())
            win.stop.click()
            wait(lambda: not win.worker)
            self.assertTrue(win.resume.isEnabled())
            win.resume.click()
            wait(lambda: not win.worker)
            self.assertEqual(win.listing.rowCount(), 1)
            wait(lambda: not win.trace.image.isNull())
            self.assertFalse(win.trace.image.isNull())
            win.review("Confirmada")
            win.listing.setFocus()
            QTest.keyClick(win.listing, Qt.Key_F)
            self.assertEqual(win.listing.item(0, 5).text(), "Descartada")
            QTest.keyClick(win.listing, Qt.Key_V)
            self.assertEqual(win.listing.item(0, 5).text(), "Confirmada")
            win.export()
            wait(lambda: not win.worker)
            with patch(
                "insect.ui.QFileDialog.getOpenFileName",
                return_value=(str(win.folder / "sessao.db"), ""),
            ):
                win.open_session()
            self.assertEqual(win.listing.item(0, 5).text(), "Confirmada")
            self.assertTrue((win.folder / "relatorio.html").exists())
        finally:
            if win.worker:
                win.cancel()
                win.worker.wait()
                app.processEvents()
            win.close()

    def test_period_selection_across_midnight(self):
        second = self.root / "20260102_000007.mp4"
        generate(second, "dot")
        app = QApplication.instance() or QApplication([])
        win = Window(self.root)
        win.show()
        try:
            win.add([self.path, second])
            deadline = time.monotonic() + 20
            while win.worker and time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.01)
            self.assertIsNone(win.worker)
            self.assertEqual(win.period_coverage()[0], 2)
            self.assertIn("2 de 2 vídeos", win.period_info.text())
            self.assertGreater(win.end.dateTime().toPython().date(),
                               win.begin.dateTime().toPython().date())
            win.grid.selectRow(0)
            win.select_video_period()
            self.assertEqual(win.period_coverage()[0], 1)
            self.assertIn("1 de 2 vídeos", win.period_info.text())
            win.seek.setValue(500)
            win.period_at_preview("begin")
            win.period_length(30)
            self.assertEqual((win.end.dateTime().toPython() -
                              win.begin.dateTime().toPython()).total_seconds(), 1800)
            win.end.setDateTime(win.begin.dateTime().addSecs(-1))
            self.assertFalse(win.start.isEnabled())
            self.assertIn("posterior", win.period_info.text())
            win.select_all_period()
            self.assertTrue(win.start.isEnabled())
        finally:
            if win.worker:
                win.cancel()
                win.worker.wait()
                app.processEvents()
            win.close()


if __name__ == "__main__":
    unittest.main()
