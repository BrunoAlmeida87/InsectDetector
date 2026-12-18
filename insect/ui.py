import json
import logging
import shutil
import time
from bisect import bisect_left
from datetime import datetime, timedelta
from pathlib import Path

import psutil
import cv2 as cv
from PySide6.QtCore import QDateTime, QProcess, Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QImage, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import learning, report, session
from .detection import MODES, PRESETS, Settings
from .video import gaps, ordered, paths, preview, probe
from .widgets import STYLE, Canvas, Timeline
from .worker import Worker

CUSTOM = "Personalizado"
FILTERS = {
    "Ativas (sem as filtradas)": ("status!=?", (learning.FILTERED,)),
    "Pendentes": ("status='Pendente'", ()),
    "Confirmadas": ("status='Confirmada'", ()),
    "Falsos positivos": ("status='Descartada'", ()),
    "Filtradas pelo modelo": ("status=?", (learning.FILTERED,)),
    "Todas": ("1", ()),
}
PROBABILITY = "json_extract(data,'$.probabilidade')"
SCORE = "json_extract(data,'$.suspeita')"
LABELS = {"Confirmada": "Confirmada", "Descartada": "Falso positivo", "Pendente": "Pendente"}
ORDERS = {
    "Cronológica": "stamp,id",
    "Maior probabilidade": f"{PROBABILITY} IS NULL,{PROBABILITY} DESC,stamp,id",
    "Maior pontuação": f"{SCORE} DESC,stamp,id",
}
# A aba de revisão mostra uma de duas listas, cada uma com sua tabela no banco.
EVENTS, EPISODES = "Ocorrências de insetos", "Episódios de movimento"
SOURCES = {EVENTS: "events", EPISODES: "episodes"}
EPISODE_ORDERS = {
    "Cronológica": "stamp,id",
    "Maior duração": "json_extract(data,'$.duracao') DESC,stamp,id",
    "Maior área": "json_extract(data,'$.area') DESC,stamp,id",
}
HEADERS = {
    EVENTS: ["Horário", "Categoria estimada", "Pontuação heurística", "Quadro",
             "Posição", "Revisão", "Prob. modelo", "Arquivo"],
    EPISODES: ["Início", "Tipo", "Duração", "Quadro de pico", "Centro", "Revisão",
               "Área de pico", "Arquivo"],
}


def button(text, slot):
    b = QPushButton(text)
    b.clicked.connect(slot)
    return b


def row(layout, *items):
    line = QHBoxLayout()
    for item in items:
        if item is None:
            line.addStretch()
        else:
            line.addWidget(item)
    layout.addLayout(line)


def table(headers):
    grid = QTableWidget(0, len(headers))
    grid.setHorizontalHeaderLabels(headers)
    grid.setSelectionBehavior(QAbstractItemView.SelectRows)
    grid.setSelectionMode(QAbstractItemView.SingleSelection)
    grid.setEditTriggers(QAbstractItemView.NoEditTriggers)
    grid.verticalHeader().hide()
    grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    grid.horizontalHeader().setStretchLastSection(True)
    return grid


def fill(grid, n, values):
    for j, value in enumerate(values):
        item = QTableWidgetItem(str(value))
        item.setToolTip(str(value))
        grid.setItem(n, j, item)


def clock():
    w = QDateTimeEdit(QDateTime.currentDateTime())
    w.setDisplayFormat("dd/MM/yyyy HH:mm:ss")
    w.setCalendarPopup(True)
    w.setMinimumWidth(175)
    w.setToolTip("Clique na data ou hora para editar; a seta abre o calendário.")
    return w


class ClipDialog(QDialog):
    """Reproduz o clipe inteiro ou ampliado, seguindo a trajetória estimada."""

    def __init__(self, path, event=None, videos=(), parent=None):
        super().__init__(parent)
        self.capture = cv.VideoCapture(str(path))
        if not self.capture.isOpened():
            raise ValueError(f"Não foi possível abrir o clipe: {path}")
        self.occurrence = event or {}
        self.trajectory = sorted(self.occurrence.get("trajetoria", []), key=lambda p: p[0])
        self.track_frames = [p[0] for p in self.trajectory]
        self.zoomed = False
        self.last_frame = None
        self.frame_index = 0
        self.fps = self.capture.get(cv.CAP_PROP_FPS) or 15
        lookup = {v.path: v for v in videos}
        source = lookup.get(self.occurrence.get("arquivo"))
        self.source_fps = source.fps if source else self.fps
        self.center_seconds = (
            report.clip_offset(self.occurrence, lookup)
            if source else min(5, self.occurrence.get("segundos", 5))
        )
        self.setWindowTitle(f"Clipe da ocorrência — {path.name}")
        self.resize(900, 600)
        layout = QVBoxLayout(self)
        self.picture = QLabel("Carregando clipe…")
        self.picture.setAlignment(Qt.AlignCenter)
        self.picture.setMinimumSize(500, 300)
        layout.addWidget(self.picture, 1)
        self.seek_clip = QSlider(Qt.Horizontal)
        self.seek_clip.setRange(0, max(0, int(self.capture.get(cv.CAP_PROP_FRAME_COUNT)) - 1))
        self.seek_clip.sliderMoved.connect(self.seek_frame)
        layout.addWidget(self.seek_clip)
        self.play_button = button("Pausar", self.toggle_playback)
        self.zoom_button = button("Zoom no alvo (4×)", self.toggle_zoom)
        self.zoom_button.setEnabled(bool(self.occurrence))
        self.zoom_button.setToolTip(
            "Amplia os pixels e acompanha a trajetória estimada. "
            "Alterne para conferir o contexto inteiro."
        )
        self.position = QLabel()
        row(layout, self.play_button, self.zoom_button, self.position, None)
        self.timer_clip = QTimer(self)
        self.timer_clip.setInterval(round(1000 / max(1, min(self.fps, 60))))
        self.timer_clip.timeout.connect(self.next_frame)
        self.frame_pixmap = QPixmap()
        self.next_frame()
        self.timer_clip.start()

    def next_frame(self):
        ok, frame = self.capture.read()
        if not ok:
            self.timer_clip.stop()
            self.play_button.setText("Reproduzir")
            return
        index = max(0, int(self.capture.get(cv.CAP_PROP_POS_FRAMES)) - 1)
        self.last_frame = frame
        self.frame_index = index
        self.draw_frame()
        self.seek_clip.blockSignals(True)
        self.seek_clip.setValue(index)
        self.seek_clip.blockSignals(False)
        self.position.setText(f"{index / self.fps:.1f} s")

    def target_at(self, index):
        """Interpola a posição do alvo no quadro correspondente do original."""
        if not self.trajectory:
            return self.occurrence.get("x", 0), self.occurrence.get("y", 0)
        source_frame = self.occurrence.get("frame", self.track_frames[0]) + (
            index / self.fps - self.center_seconds
        ) * self.source_fps
        right = bisect_left(self.track_frames, source_frame)
        if right == 0:
            return self.trajectory[0][1:3]
        if right == len(self.trajectory):
            return self.trajectory[-1][1:3]
        before, after = self.trajectory[right - 1], self.trajectory[right]
        fraction = (source_frame - before[0]) / max(1, after[0] - before[0])
        return (
            before[1] + fraction * (after[1] - before[1]),
            before[2] + fraction * (after[2] - before[2]),
        )

    def draw_frame(self):
        if self.last_frame is None:
            return
        frame = self.last_frame
        if self.zoomed:
            h, w = frame.shape[:2]
            crop_w, crop_h = max(1, w // 4), max(1, h // 4)
            x, y = self.target_at(self.frame_index)
            left = max(0, min(w - crop_w, round(x - crop_w / 2)))
            top = max(0, min(h - crop_h, round(y - crop_h / 2)))
            frame = frame[top:top + crop_h, left:left + crop_w].copy()
        h, w = frame.shape[:2]
        self.frame_pixmap = QPixmap.fromImage(
            QImage(frame.data, w, h, frame.strides[0], QImage.Format_BGR888).copy()
        )
        self.picture.setPixmap(self.frame_pixmap.scaled(
            self.picture.size(), Qt.KeepAspectRatio,
            Qt.FastTransformation if self.zoomed else Qt.SmoothTransformation,
        ))

    def toggle_zoom(self):
        self.zoomed = not self.zoomed
        self.zoom_button.setText("Vídeo inteiro" if self.zoomed else "Zoom no alvo (4×)")
        self.draw_frame()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.draw_frame()

    def seek_frame(self, index):
        self.capture.set(cv.CAP_PROP_POS_FRAMES, index)
        self.next_frame()

    def toggle_playback(self):
        if self.timer_clip.isActive():
            self.timer_clip.stop()
            self.play_button.setText("Reproduzir")
        else:
            if self.capture.get(cv.CAP_PROP_POS_FRAMES) >= self.capture.get(cv.CAP_PROP_FRAME_COUNT):
                self.capture.set(cv.CAP_PROP_POS_FRAMES, 0)
            self.timer_clip.start()
            self.play_button.setText("Pausar")

    def closeEvent(self, event):
        self.timer_clip.stop()
        self.capture.release()
        super().closeEvent(event)


class Window(QMainWindow):
    loaded = Signal(int, object)
    review_loaded = Signal(int, object)

    def __init__(self, root):
        super().__init__()
        self.root = root
        self.worker = self.folder = None
        self.pending = False
        self.videos = []
        self.events = []
        self.review_offset = 0
        self.review_page_size = 200
        self.serial = 0
        self.review_serial = 0
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(1)
        self.review_pool = QThreadPool(self)
        self.review_pool.setMaxThreadCount(1)
        self.loaded.connect(self.show_frame)
        self.review_loaded.connect(self.show_review_frame)
        self.setWindowTitle("Insect Detector")
        self.resize(1250, 820)
        self.setStyleSheet(STYLE)
        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(18, 12, 18, 14)
        brand = QLabel("Insect Detector")
        brand.setObjectName("brand")
        self.usage = QLabel()
        self.usage.setObjectName("muted")
        self.count = QLabel("0 ocorrências")
        self.open_job = button("Abrir análise", self.open_session)
        row(layout, brand, None, self.usage, self.count, self.open_job)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.build_sources()
        self.build_review()
        self.tabs.currentChanged.connect(self.tab_changed)
        self.status = QLabel("Adicione vídeos ou abra uma análise salva.")
        self.status.setWordWrap(True)
        self.status.setMinimumWidth(470)
        self.eta = QLabel()
        row(layout, self.status, self.eta)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        layout.addWidget(self.bar)
        self.start = button("Iniciar análise", self.new_session)
        self.start.setObjectName("primary")
        self.pause = button("Pausar", self.toggle)
        self.stop = button("Cancelar", self.cancel)
        self.resume = button("Retomar análise salva", self.resume_session)
        row(layout, self.resume, None, self.stop, self.pause, self.start)
        self.begin.dateTimeChanged.connect(self.update_period)
        self.end.dateTimeChanged.connect(self.update_period)
        self.grid.currentCellChanged.connect(self.update_period)
        self.controls()
        self.model_status()
        self.gpu = QProcess(self)
        self.gpu.readyReadStandardOutput.connect(self.gpu_value)
        self.gpu_text = "—"
        self.smi = shutil.which("nvidia-smi")
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.stats)
        self.timer.start(1500)
        self.stats()

    def build_sources(self):
        page = QWidget()
        self.sources_page = page
        self.tabs.addTab(page, "Gravações")
        layout = QHBoxLayout(page)
        left = QWidget()
        main = QVBoxLayout(left)
        row(
            main,
            button("+ Pasta", self.add_folder),
            button("+ Arquivos", self.add_files),
            button("Corrigir horário", self.correct),
            button("Limpar lista", self.clear),
            None,
        )
        self.grid = table(
            ["Arquivo", "Início estimado", "Duração", "Vídeo", "Origem / aviso"]
        )
        self.grid.currentCellChanged.connect(self.select_video)
        self.grid.horizontalHeader().setSectionResizeMode(0, QHeaderView.Interactive)
        self.grid.setColumnWidth(0, 175)
        self.begin, self.end = clock(), clock()
        self.all_period = button("Todos os vídeos", self.select_all_period)
        self.selected_period = button("Vídeo selecionado", self.select_video_period)
        self.start_at_preview = button("Início ← prévia", lambda: self.period_at_preview("begin"))
        self.end_at_preview = button("Fim ← prévia", lambda: self.period_at_preview("end"))
        self.period_info = QLabel("Adicione gravações para escolher o período.")
        self.period_info.setObjectName("muted")
        self.period_info.setWordWrap(True)
        row(main, QLabel("Início"), self.begin, QLabel("Fim"), self.end,
            self.all_period, self.selected_period)
        row(main, self.start_at_preview, self.end_at_preview, None,
            button("30 min", lambda: self.period_length(30)),
            button("1 h", lambda: self.period_length(60)))
        main.addWidget(self.period_info)
        split = QSplitter(Qt.Vertical)
        split.addWidget(self.grid)
        self.canvas = Canvas()
        split.addWidget(self.canvas)
        split.setSizes([180, 340])
        main.addWidget(split)
        self.seek = QSlider(Qt.Horizontal)
        self.seek.setRange(0, 1000)
        self.seek.sliderReleased.connect(self.select_video)
        self.seek.actionTriggered.connect(
            lambda _: QTimer.singleShot(0, self.seek_changed)
        )
        self.time_label = QLabel()
        main.addWidget(self.seek)
        row(
            main,
            self.time_label,
            None,
            QLabel("Arraste na imagem para delimitar a área"),
            button("Área inteira", self.reset_roi),
        )
        layout.addWidget(left, 1)
        options = QWidget()
        form = QFormLayout(options)
        form.addRow(QLabel("DETECÇÃO"))
        self.preset = QComboBox()
        self.preset.addItems([*PRESETS, CUSTOM])
        self.preset.setToolTip(
            "Perfis calibrados para cenas noturnas. Alterar um valor abaixo "
            "muda o perfil para Personalizado."
        )
        self.preset.currentTextChanged.connect(self.apply_preset)
        form.addRow("Perfil", self.preset)
        self.mode = QComboBox()
        self.mode.addItems(MODES)
        self.mode.setCurrentIndex(1)
        form.addRow("Modo", self.mode)
        self.options = {}
        defaults = Settings()
        for name, title, lo, hi, tip in [
            ("sensitivity", "Sensibilidade", 1, 100, "Maior valor aceita diferenças menores."),
            ("minimum", "Área mín. (px²)", 1, 100000, "Use 1 só para alvos de um pixel: aumenta o ruído."),
            ("maximum", "Área máx. (px²)", 1, 1000000, ""),
            ("contrast", "Contraste mín.", 0, 255, "Diferença para a vizinhança, de 0 a 255."),
            ("speed", "Vel. máx. (px/s)", 1, 5000, "Limita a ligação entre observações."),
            ("persistence", "Persistência", 2, 600, "Observações mínimas de uma trajetória."),
            ("noise", "Ruído (0–255)", 1, 255, "Piso do limiar de diferença."),
            ("displacement", "Deslocamento mín. (px)", 0, 2000,
             "Distância líquida mínima percorrida. Descarta tremores no lugar."),
            ("coherence", "Coerência mín. (%)", 0, 100,
             "Quão contínuo é o movimento em janelas curtas. Granulado e folhas ficam baixos."),
        ]:
            spin = QSpinBox()
            spin.setRange(lo, hi)
            spin.setValue(int(getattr(defaults, name)))
            spin.setToolTip(tip)
            spin.valueChanged.connect(self.custom_preset)
            form.addRow(title, spin)
            self.options[name] = spin
        for name, title, tip in [
            ("adaptive", "Limiar adaptativo ao ruído local",
             "Mede quanto cada região oscila sozinha (granulado, folhas, compressão) "
             "e exige mais contraste ali."),
            ("clutter", "Ignorar áreas com movimento constante",
             "Não inicia trajetórias onde há candidatos quase sempre: pixels quentes, "
             "reflexos, vegetação."),
            ("body", "Ignorar movimento junto a objetos grandes",
             "Memória de movimento grande: onde algo maior que um inseto se mexeu "
             "(pessoa, mão, roupa, cortina), não inicia trajetórias por 1,5 s antes "
             "e depois. Um inseto que passe ali nesse instante também é ignorado."),
            ("difference", "Diferença de quadros", ""),
            ("background", "Subtração de fundo", ""),
            ("flow", "Fluxo óptico", ""),
            ("gpu", "Tentar decodificar com CUDA", ""),
            ("ignore_clock", "Ignorar relógio no canto superior esquerdo", ""),
            ("ignore_edges", "Ignorar margens externas (5%)", ""),
        ]:
            box = QCheckBox(title)
            box.setChecked(getattr(defaults, name))
            box.setToolTip(tip)
            box.toggled.connect(self.custom_preset)
            form.addRow(box)
            self.options[name] = box
        form.addRow(QLabel("PROCESSAMENTO"))
        workers = QSpinBox()
        workers.setRange(0, 32)
        workers.setValue(0)
        workers.setSpecialValueText("Automático")
        workers.setToolTip(
            "Quantos vídeos analisar ao mesmo tempo, um por processo. Automático "
            "usa metade dos núcleos, até 4. Cada processo usa memória própria."
        )
        form.addRow("Vídeos em paralelo", workers)
        self.options["workers"] = workers
        form.addRow(QLabel("TRIAGEM POR MODELO"))
        self.model_info = QLabel()
        self.model_info.setObjectName("muted")
        self.model_info.setWordWrap(True)
        form.addRow(self.model_info)
        cutoff = QSpinBox()
        cutoff.setRange(0, 95)
        cutoff.setSingleStep(5)
        cutoff.setSpecialValueText("Só mostrar")
        cutoff.setSuffix("%")
        cutoff.setToolTip(
            "Ocorrências com probabilidade abaixo do corte são marcadas como "
            "Filtradas: ficam salvas, mas fora da lista principal e sem gerar "
            "imagens e clipes. Só mostrar calcula a probabilidade sem filtrar."
        )
        form.addRow("Corte do modelo", cutoff)
        self.options["model_cutoff"] = cutoff
        note = QLabel(
            "Horários locais estimados. Confira a origem antes de iniciar. "
            "O modo rápido usa um quadro a cada três e desliga o fluxo óptico. "
            "Faça um teste curto e revise antes de analisar a noite inteira."
        )
        note.setWordWrap(True)
        note.setObjectName("muted")
        form.addRow(note)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(options)
        scroll.setFixedWidth(400)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        layout.addWidget(scroll)

    def build_review(self):
        page = QWidget()
        self.tabs.addTab(page, "Ocorrências")
        layout = QVBoxLayout(page)
        for key, status in (
            ("V", "Confirmada"),
            ("F", "Descartada"),
            ("R", "Pendente"),
        ):
            shortcut = QShortcut(QKeySequence(key), page)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(
                lambda status=status: self.review(status, advance=True)
            )
        for key, step in ((Qt.Key_Left, -1), (Qt.Key_Right, 1)):
            shortcut = QShortcut(QKeySequence(key), page)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(lambda step=step: self.step_review(step))
        self.refresh_button = button("Atualizar ocorrências", self.refresh_review)
        self.source = QComboBox()
        self.source.addItems(SOURCES)
        self.source.setToolTip(
            "Episódios de movimento: cada vez que algo grande se mexeu (por exemplo a "
            "criança mexendo a mão), numa linha só, com clipe do episódio inteiro. "
            "Use para procurar insetos pousados, que não se movem sozinhos. "
            "Marcações nos episódios não entram no treino do modelo."
        )
        self.source.currentIndexChanged.connect(self.switch_source)
        self.page_back = button("Página anterior", lambda: self.page_review(-1))
        self.page_next = button("Próxima página", lambda: self.page_review(1))
        self.page_back.setEnabled(False)
        self.page_next.setEnabled(False)
        self.page_label = QLabel()
        self.filter = QComboBox()
        self.filter.addItems(FILTERS)
        self.filter.setToolTip("Ocorrências filtradas pelo modelo ficam fora da lista principal.")
        self.order = QComboBox()
        self.order.addItems(ORDERS)
        self.order.setToolTip(
            "Maior probabilidade coloca primeiro o que o modelo treinado considera "
            "mais parecido com as ocorrências que você confirmou."
        )
        self.filter.currentIndexChanged.connect(self.restart_review)
        self.order.currentIndexChanged.connect(self.restart_review)
        self.score_low, self.score_high = QSpinBox(), QSpinBox()
        for spin, value in ((self.score_low, 0), (self.score_high, 100)):
            spin.setRange(0, 100)
            spin.setValue(value)
            spin.setToolTip(
                "Mostra só as ocorrências com pontuação heurística nesta faixa. "
                "Ex.: de 90 a 100 para ver só as mais fortes."
            )
            spin.valueChanged.connect(self.restart_review)
        self.mark_all_button = button("Marcar lista inteira…", self.mark_all)
        self.mark_all_button.setToolTip(
            "Marca de uma vez todas as ocorrências do filtro atual (todas as páginas), "
            "por exemplo todas as de pontuação baixa como falso positivo."
        )
        self.train_button = button("Treinar modelo", self.train)
        self.train_button.setToolTip(
            "Aprende com as marcações Confirmar e Falso positivo de todas as análises salvas."
        )
        self.reevaluate_button = button("Reavaliar com modelo", self.reevaluate)
        self.reevaluate_button.setToolTip(
            "Aplica o modelo atual e o corte das opções a esta análise. "
            "Marcações feitas por você não mudam."
        )
        row(layout, self.refresh_button, QLabel("Lista"), self.source, QLabel("Mostrar"),
            self.filter, QLabel("Ordem"), self.order, None, self.train_button,
            self.reevaluate_button)
        row(layout, QLabel("Pontuação de"), self.score_low, QLabel("até"),
            self.score_high, self.mark_all_button, None, self.page_back,
            self.page_label, self.page_next)
        self.timeline = Timeline()
        self.timeline.selected.connect(self.timeline_jump)
        self.period = QLabel()
        layout.addWidget(self.period)
        layout.addWidget(self.timeline)
        self.listing = table(HEADERS[EVENTS])
        self.listing.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.listing.setToolTip(
            "Ctrl+clique ou Shift+clique seleciona várias; Ctrl+A seleciona a página. "
            "V, F e R marcam todas as selecionadas. ← e → passam de uma ocorrência para outra."
        )
        self.listing.currentCellChanged.connect(self.show_event)
        layout.addWidget(self.listing, 1)
        self.trace = Canvas()
        self.trace.empty_text = "Selecione uma ocorrência para visualizar"
        self.trace.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.zoom = QLabel()
        self.zoom.setAlignment(Qt.AlignCenter)
        pics = QHBoxLayout()
        pics.addWidget(self.trace, 2)
        pics.addWidget(self.zoom, 1)
        layout.addLayout(pics, 2)
        self.detail = QLabel("Selecione uma ocorrência.")
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)
        self.review_buttons = [
            button("Confirmar (V)", lambda: self.review("Confirmada")),
            button("Falso positivo (F)", lambda: self.review("Descartada")),
            button("Reabrir (R)", lambda: self.review("Pendente")),
        ]
        self.export_button = button("Exportar CSV, JSON e HTML", self.export)
        row(
            layout,
            *self.review_buttons,
            button("Ver clipe", self.clip),
            None,
            button("Pasta de resultados", self.results),
            self.export_button,
        )

    def stats(self):
        if self.smi and self.gpu.state() == QProcess.NotRunning:
            self.gpu.start(
                self.smi,
                ["--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
            )
        self.usage.setText(
            f"CPU {psutil.cpu_percent():.0f}%    GPU {self.gpu_text}     "
        )
        if self.worker and self.folder and self.analyzing:
            db = session.connect(self.folder)
            try:
                db.execute("PRAGMA busy_timeout=10")
                self.count.setText(
                    f"{db.execute('SELECT count(*) FROM events').fetchone()[0]} ocorrências"
                )
            except session.sqlite3.OperationalError:
                pass
            finally:
                db.close()

    def gpu_value(self):
        s = bytes(self.gpu.readAllStandardOutput()).decode(errors="ignore").splitlines()
        if s and s[0].isdigit():
            self.gpu_text = s[0] + "%"

    def controls(self):
        busy = self.worker is not None
        self.sources_page.setEnabled(not busy)
        self.refresh_button.setEnabled(bool(self.folder) and (not busy or self.analyzing))
        for action in self.review_buttons:
            action.setEnabled(not busy)
        self.export_button.setEnabled(not busy and bool(self.folder))
        self.train_button.setEnabled(not busy)
        self.reevaluate_button.setEnabled(not busy and bool(self.folder))
        self.filter.setEnabled(not busy or self.analyzing)
        self.order.setEnabled(not busy)
        self.open_job.setEnabled(not busy)
        self.start.setEnabled(not busy and self.period_coverage()[0] > 0)
        self.pause.setEnabled(busy and self.analyzing)
        self.stop.setEnabled(busy and self.cancellable)
        self.resume.setEnabled(not busy and self.pending)
        self.pause.setText("Pausar")
        self.update_period()

    def launch(self, task, callback, message, analyzing=False, cancellable=True):
        self.callback = callback
        self.worker = Worker(task)
        self.analyzing = analyzing
        self.cancellable = cancellable
        self.worker.progress.connect(self.progress)
        self.worker.failed.connect(self.error)
        self.worker.result.connect(self.receive)
        self.worker.finished.connect(self.finished)
        self.status.setText(message)
        self.bar.setValue(0)
        self.eta.clear()
        self.started = time.monotonic()
        self.controls()
        self.worker.start()

    def receive(self, result):
        self.callback(result)

    def finished(self):
        self.worker.deleteLater()
        self.worker = None
        self.controls()
        if self.analyzing:
            self.refresh()

    def progress(self, fraction, message):
        self.bar.setValue(round(1000 * fraction))
        self.status.setText(message)
        elapsed = time.monotonic() - self.started
        self.eta.setText(
            f"{fraction:.1%} • restante ≈ {timedelta(seconds=int(elapsed * (1 - fraction) / fraction))}"
            if 0 < fraction < 1
            else ""
        )

    def toggle(self):
        if self.worker.ready.is_set():
            self.worker.ready.clear()
            self.paused = time.monotonic()
            self.pause.setText("Continuar")
            self.status.setText("Em pausa")
        else:
            self.started += time.monotonic() - self.paused
            self.worker.ready.set()
            self.pause.setText("Pausar")

    def cancel(self):
        self.worker.cancel()
        self.pause.setEnabled(False)
        self.stop.setEnabled(False)
        self.status.setText("Interrompendo…")

    def error(self, msg):
        self.status.setText("Erro • " + msg)
        QMessageBox.warning(self, "Insect Detector", msg)

    def add_folder(self):
        p = QFileDialog.getExistingDirectory(self, "Pasta de gravações")
        if p:
            self.add([p])

    def add_files(self):
        files, _ = QFileDialog.getOpenFileNames(
            self, "Gravações", "", "Vídeos (*.mp4 *.mkv *.avi *.mov *.ts)"
        )
        if files:
            self.add(files)

    def add(self, names):
        known = {v.path for v in self.videos}

        def load(w):
            result = []
            for p in paths(names):
                w.check()
                if str(p) not in known:
                    w.update(0, "Lendo " + p.name)
                    result.append(probe(p))
            return result

        self.launch(load, self.imported, "Procurando gravações…")

    def imported(self, items):
        self.videos.extend(items)
        self.populate()
        self.progress(
            1,
            f"{len(items)} arquivo(s) adicionado(s) • {sum(bool(v.error) for v in items)} inválido(s)",
        )

    def clear(self):
        self.videos.clear()
        self.populate()
        self.controls()

    def populate(self):
        self.serial += 1
        self.canvas.image = QPixmap()
        self.canvas.update()
        self.time_label.clear()
        self.videos = ordered(self.videos)
        warnings = dict(gaps(self.videos))
        self.grid.blockSignals(True)
        self.grid.setRowCount(0)
        self.grid.setRowCount(len(self.videos))
        for i, v in enumerate(self.videos):
            fill(
                self.grid,
                i,
                [
                    Path(v.path).name,
                    v.start.replace("T", " "),
                    f"{v.duration:.2f}s",
                    f"{v.width}×{v.height} • {v.fps:.2f} fps",
                    v.error or (v.source + " " + warnings.get(v.path, "")),
                ],
            )
            self.grid.item(i, 0).setToolTip(v.path)
        self.grid.blockSignals(False)
        valid = [v for v in self.videos if not v.error]
        if valid:
            self.select_all_period()
            self.grid.selectRow(0)
        self.update_period()

    def selected_video(self):
        index = self.grid.currentRow()
        if 0 <= index < len(self.videos) and not self.videos[index].error:
            return self.videos[index]
        return None

    def set_period(self, begin, end):
        self.begin.setDateTime(QDateTime(begin.replace(microsecond=0)))
        self.end.setDateTime(QDateTime(
            end.replace(microsecond=0)
            + timedelta(seconds=int(bool(end.microsecond)))
        ))

    def select_all_period(self):
        valid = [v for v in self.videos if not v.error]
        if valid:
            self.set_period(min(v.date for v in valid), max(v.end for v in valid))

    def select_video_period(self):
        video = self.selected_video()
        if video:
            self.set_period(video.date, video.end)

    def period_at_preview(self, bound):
        video = self.selected_video()
        if not video:
            return
        seconds = max(0, video.duration - 1 / video.fps) * self.seek.value() / 1000
        moment = (video.date + timedelta(seconds=seconds)).replace(microsecond=0)
        if bound == "begin":
            self.begin.setDateTime(QDateTime(moment))
        else:
            # The end is exclusive, so include the second visible in the preview.
            self.end.setDateTime(QDateTime(moment + timedelta(seconds=1)))

    def period_length(self, minutes):
        self.end.setDateTime(self.begin.dateTime().addSecs(minutes * 60))

    def period_coverage(self):
        begin, end = self.begin.dateTime().toPython(), self.end.dateTime().toPython()
        if begin >= end:
            return 0, 0
        durations = [
            max(0, (min(v.end, end) - max(v.date, begin)).total_seconds())
            for v in self.videos if not v.error
        ]
        return sum(seconds > 0 for seconds in durations), sum(durations)

    def update_period(self, *args):
        valid = [v for v in self.videos if not v.error]
        selected = self.selected_video() is not None
        self.all_period.setEnabled(bool(valid))
        self.selected_period.setEnabled(selected)
        self.start_at_preview.setEnabled(selected)
        self.end_at_preview.setEnabled(selected)
        if not valid:
            message, warning = "Adicione gravações para escolher o período.", False
        else:
            begin, end = self.begin.dateTime().toPython(), self.end.dateTime().toPython()
            count, duration = self.period_coverage()
            if begin >= end:
                message, warning = "O fim precisa ser posterior ao início.", True
            elif not count:
                message, warning = "Nenhum vídeo coincide com este período.", True
            else:
                message = (
                    f"{count} de {len(valid)} vídeos • "
                    f"{timedelta(seconds=round(duration))} de gravação • "
                    f"janela de {end - begin}"
                )
                outside = (
                    begin < min(v.date for v in valid) - timedelta(seconds=1)
                    or end > max(v.end for v in valid) + timedelta(seconds=1)
                )
                warning = count < len(valid) or outside
                if outside:
                    message += " • parte do período está fora das gravações"

        self.period_info.setText(message)
        self.period_info.setStyleSheet("color:#ffbf70" if warning else "color:#9cb0c7")
        if hasattr(self, "start"):
            self.start.setEnabled(self.worker is None and self.period_coverage()[0] > 0)

    def correct(self):
        idx = self.grid.currentRow()
        if idx < 0 or self.videos[idx].error:
            return
        v = self.videos[idx]
        dialog = QDialog(self)
        dialog.setWindowTitle("Corrigir início local")
        layout = QVBoxLayout(dialog)
        edit = clock()
        edit.setDateTime(QDateTime(v.date))
        layout.addWidget(edit)
        ok = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        ok.accepted.connect(dialog.accept)
        ok.rejected.connect(dialog.reject)
        layout.addWidget(ok)
        if dialog.exec():
            v.start = edit.dateTime().toPython().isoformat(timespec="milliseconds")
            v.source = "Manual"
            self.populate()

    def reset_roi(self):
        self.canvas.roi = (0, 0, 1, 1)
        self.canvas.update()

    def apply_preset(self, name):
        if name not in PRESETS or not hasattr(self, "options"):
            return
        self.applying = True
        try:
            for key, value in PRESETS[name].items():
                widget = self.options[key]
                if isinstance(widget, QCheckBox):
                    widget.setChecked(value)
                else:
                    widget.setValue(int(value))
        finally:
            self.applying = False
        if hasattr(self, "status"):
            self.status.setText(
                f"Perfil {name} aplicado. Vale para novas análises; "
                "análises salvas mantêm os parâmetros originais."
            )

    def custom_preset(self, *args):
        if getattr(self, "applying", False) or not hasattr(self, "options"):
            return
        self.preset.blockSignals(True)
        self.preset.setCurrentText(self.matching_preset())
        self.preset.blockSignals(False)

    def matching_preset(self):
        for name, values in PRESETS.items():
            if all(
                (w.isChecked() if isinstance(w, QCheckBox) else w.value()) == v
                for key, v in values.items()
                for w in [self.options[key]]
            ):
                return name
        return CUSTOM

    def model(self):
        return learning.Model.load(self.root / learning.MODEL)

    def model_status(self):
        model = self.model()
        if model is None:
            self.model_info.setText(
                "Sem modelo. Revise ocorrências com V e F e use Treinar modelo na "
                "aba Ocorrências: o programa aprende o que você considera falso."
            )
            return
        d = model.data
        self.model_info.setText(
            f"Modelo de {d['treinado'].replace('T', ' ')} • {d['confirmadas']} "
            f"confirmadas, {d['falsas']} falsas • corte sugerido {d['corte_sugerido']}%. "
            "Novas análises calculam a probabilidade de cada ocorrência."
        )

    def seek_changed(self):
        if not self.seek.isSliderDown():
            self.select_video()

    def select_video(self, *args):
        if args:
            self.seek.setValue(0)
        self.serial += 1
        token = self.serial
        idx = self.grid.currentRow()
        self.canvas.image = QPixmap()
        self.canvas.update()
        if idx < 0 or self.videos[idx].error:
            return
        v = self.videos[idx]
        t = max(0, v.duration - 1 / v.fps) * self.seek.value() / 1000
        self.time_label.setText(
            (v.date + timedelta(seconds=t)).strftime("%d/%m/%Y %H:%M:%S")
        )

        def read():
            try:
                image = preview(v, t)
            except Exception:
                logging.exception("Prévia indisponível")
                image = None
            self.loaded.emit(token, image)

        self.pool.clear()
        self.pool.start(read)

    def show_frame(self, token, image):
        if self.serial != token:
            return
        if image is None:
            self.time_label.setText("Prévia indisponível")
            return
        h, w = image.shape[:2]
        self.canvas.image = QPixmap.fromImage(
            QImage(image.data, w, h, image.strides[0], QImage.Format_BGR888)
        )
        self.canvas.update()

    def new_session(self):
        options = {
            name: box.isChecked() if isinstance(box, QCheckBox) else box.value()
            for name, box in self.options.items()
        }
        cfg = Settings(mode=self.mode.currentText(), roi=self.canvas.roi, **options)
        folder = self.root / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        try:
            session.create(
                folder,
                self.videos,
                cfg,
                self.begin.dateTime().toPython(),
                self.end.dateTime().toPython(),
                self.model(),
            )
        except Exception as exc:
            self.error(str(exc))
            return
        self.folder = folder
        self.review_offset = 0
        self.count.setText("0 ocorrências")
        self.resume_session()

    def resume_session(self):
        folder = self.folder
        self.launch(
            lambda w: session.run(
                folder, w.check, w.update, lambda: not w.ready.is_set()
            ),
            lambda _: self.tabs.setCurrentIndex(1),
            "Preparando análise…",
            True,
        )

    def open_session(self):
        name, _ = QFileDialog.getOpenFileName(
            self, "Abrir análise", str(self.root), "Análise (sessao.db)"
        )
        if not name:
            return
        folder = Path(name).parent
        db = session.connect(folder)
        try:
            self.videos, cfg, begin, end = session.info(db)
            self.populate()
            self.begin.setDateTime(QDateTime(begin))
            self.end.setDateTime(QDateTime(end))
            self.mode.setCurrentText(cfg.mode)
            self.canvas.roi = cfg.roi
            self.applying = True
            for key, widget in self.options.items():
                if isinstance(widget, QCheckBox):
                    widget.setChecked(getattr(cfg, key))
                else:
                    widget.setValue(int(getattr(cfg, key)))
            self.applying = False
            self.custom_preset()
            self.folder = folder
            self.review_offset = 0
            self.refresh()
            self.controls()
            self.tabs.setCurrentIndex(1)
            self.status.setText("Análise aberta • " + folder.name)
        except Exception as exc:
            self.error(str(exc))
        finally:
            db.close()

    def tab_changed(self, index):
        if index == 1 and self.folder and self.worker and self.analyzing:
            self.review_offset = 0
            self.refresh(live=True)

    def refresh_review(self):
        if self.folder:
            self.refresh(live=bool(self.worker and self.analyzing))

    def page_review(self, direction):
        self.review_offset = max(0, self.review_offset + direction * self.review_page_size)
        self.refresh(live=bool(self.worker and self.analyzing))

    def restart_review(self, *args):
        if self.folder:
            self.review_offset = 0
            self.refresh_review()

    @property
    def table_name(self):
        return SOURCES[self.source.currentText()]

    @property
    def episodes(self):
        return self.source.currentText() == EPISODES

    def switch_source(self, *args):
        """Alterna entre ocorrências de insetos e episódios de movimento."""
        episodes = self.episodes
        self.order.blockSignals(True)
        self.order.clear()
        self.order.addItems(EPISODE_ORDERS if episodes else ORDERS)
        self.order.blockSignals(False)
        self.listing.setHorizontalHeaderLabels(HEADERS[self.source.currentText()])
        for widget in (self.score_low, self.score_high, self.train_button,
                       self.reevaluate_button):
            widget.setEnabled(not episodes)
        self.restart_review()

    def criteria(self):
        """Condição SQL do filtro de revisão e da faixa de pontuação."""
        where, params = FILTERS[self.filter.currentText()]
        low, high = sorted((self.score_low.value(), self.score_high.value()))
        if (low, high) != (0, 100) and not self.episodes:
            where = f"({where}) AND {SCORE} BETWEEN ? AND ?"
            params = (*params, low, high)
        return where, params

    def refresh(self, live=False, select=0):
        where, params = self.criteria()
        table_name, episodes = self.table_name, self.episodes
        orders = EPISODE_ORDERS if episodes else ORDERS
        order = "id DESC" if live else orders.get(self.order.currentText(), "stamp,id")
        db = session.connect(self.folder)
        try:
            if live:
                db.execute("PRAGMA busy_timeout=50")
            _, _, begin, end = session.info(db)
            everything = db.execute("SELECT count(*) FROM events").fetchone()[0]
            filtered = db.execute(
                "SELECT count(*) FROM events WHERE status=?", (learning.FILTERED,)
            ).fetchone()[0]
            moves = db.execute("SELECT count(*) FROM episodes").fetchone()[0]
            # A lista completa (só id e horário) alimenta a linha do tempo da
            # análise inteira; os detalhes são lidos só para a página visível.
            ordered_ids = db.execute(
                f"SELECT id,stamp FROM {table_name} WHERE {where} ORDER BY {order}", params
            ).fetchall()
            total = len(ordered_ids)
            self.review_offset = min(
                self.review_offset,
                ((total - 1) // self.review_page_size) * self.review_page_size
                if total else 0,
            )
            # Keep trajectories on disk until a row is selected.
            measure = "duracao" if episodes else "suspeita"
            extra = "json_extract(data,'$.area')" if episodes else PROBABILITY
            self.events = db.execute(
                f"""SELECT id,stamp,json_extract(data,'$.categoria'),
                json_extract(data,'$.{measure}'),json_extract(data,'$.frame'),
                json_extract(data,'$.x'),json_extract(data,'$.y'),status,
                json_extract(data,'$.arquivo'),{extra} FROM {table_name}
                WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?""",
                (*params, self.review_page_size, self.review_offset),
            ).fetchall()
            if not live:
                self.pending = session.pending(db)
                self.resume.setEnabled(self.pending)
        except session.sqlite3.OperationalError:
            if not live:
                raise
            self.detail.setText("Banco ocupado. Clique em Atualizar ocorrências novamente.")
            return
        finally:
            db.close()
        self.period.setText(
            f"{begin}   →   {end}     •     "
            + (
                "Mais recentes primeiro. Atualize para ver novos registros. "
                "Revisão disponível após a análise."
                if live
                else "Linha do tempo da análise inteira: clique para abrir a ocorrência mais próxima"
            )
        )
        first = self.review_offset + 1 if self.events else 0
        last = self.review_offset + len(self.events)
        self.page_label.setText(f"Mostrando {first}–{last} de {total}")
        self.page_back.setEnabled(self.review_offset > 0)
        self.page_next.setEnabled(last < total)
        span = (end - begin).total_seconds() or 1
        self.timeline.points = [
            (datetime.fromisoformat(stamp) - begin).total_seconds() / span
            for _, stamp in ordered_ids
        ]
        self.timeline.page = (self.review_offset, last)
        self.timeline.update()
        self.count.setText(
            f"{everything} ocorrências"
            + (f" • {filtered} filtradas" if filtered else "")
            + (f" • {moves} episódios" if moves else "")
        )
        self.listing.blockSignals(True)
        self.listing.setRowCount(0)
        self.listing.setRowCount(len(self.events))
        for n, (_, stamp, label, score, i, x, y, status, path, chance) in enumerate(
            self.events
        ):
            fill(
                self.listing,
                n,
                [
                    stamp,
                    label,
                    f"{score:.1f} s" if episodes else f"{score}/100",
                    i,
                    f"{x}, {y}",
                    status,
                    f"{chance} px²" if episodes
                    else "—" if chance is None else f"{chance}%",
                    Path(path).name,
                ],
            )
        self.listing.blockSignals(False)
        self.review_serial += 1
        self.trace.image = QPixmap()
        self.trace.empty_text = "Selecione uma ocorrência para visualizar"
        self.trace.track = []
        self.trace.update()
        self.zoom.clear()
        self.detail.setText("Sem ocorrências para revisar.")
        if self.events:
            self.jump(min(select, len(self.events) - 1))

    def jump(self, index):
        self.listing.selectionModel().setCurrentIndex(
            self.listing.model().index(index, 0),
            self.listing.selectionModel().SelectionFlag.ClearAndSelect
            | self.listing.selectionModel().SelectionFlag.Rows,
        )
        self.listing.scrollToItem(self.listing.item(index, 0))

    def step_review(self, step):
        """Vai para a ocorrência anterior ou seguinte, mudando de página se preciso."""
        n = self.listing.currentRow()
        if not self.events:
            return
        live = bool(self.worker and self.analyzing)
        target = n + step if n >= 0 else 0
        if 0 <= target < len(self.events):
            self.jump(target)
        elif target >= len(self.events) and self.page_next.isEnabled():
            self.review_offset += self.review_page_size
            self.refresh(live=live)
        elif target < 0 and self.page_back.isEnabled():
            self.review_offset = max(0, self.review_offset - self.review_page_size)
            self.refresh(live=live, select=self.review_page_size - 1)

    def timeline_jump(self, index):
        """Abre a página que contém a ocorrência clicada na linha do tempo."""
        offset = index // self.review_page_size * self.review_page_size
        if offset != self.review_offset:
            self.review_offset = offset
            self.refresh(live=bool(self.worker and self.analyzing), select=index - offset)
        else:
            self.jump(index - offset)

    def train(self):
        root = self.root

        def done(model):
            self.model_status()
            self.options["model_cutoff"].setValue(model.data["corte_sugerido"])
            self.progress(1, "Modelo treinado • corte sugerido aplicado às próximas análises")
            QMessageBox.information(self, "Modelo treinado", learning.describe(model))

        self.launch(lambda w: learning.train(root), done, "Treinando com as revisões…",
                    cancellable=False)

    def reevaluate(self):
        model = self.model()
        if not self.folder:
            return
        if model is None:
            self.error("Treine um modelo antes: revise ocorrências com V e F e clique em Treinar modelo.")
            return
        folder, cutoff = self.folder, self.options["model_cutoff"].value()

        def done(changed):
            self.refresh()
            self.progress(
                1,
                f"Reavaliado com corte {cutoff}% • {changed} ocorrência(s) mudaram "
                "entre Pendente e Filtrada",
            )

        self.launch(lambda w: session.reevaluate(folder, model, cutoff), done,
                    "Reavaliando ocorrências…", cancellable=False)

    def show_event(self, *args):
        row_id = self.listing.currentRow()
        if row_id < 0:
            return
        self.review_serial += 1
        token = self.review_serial
        db = session.connect(self.folder)
        try:
            data = db.execute(
                f"SELECT data FROM {self.table_name} WHERE id=?", (self.events[row_id][0],)
            ).fetchone()
            e = json.loads(data[0])
        finally:
            db.close()
        self.current = e
        self.trace.image = QPixmap()
        self.trace.empty_text = "Carregando quadro do vídeo original…"
        self.zoom.clear()
        if "caixa" in e:
            # Episódio: contorno da área que se mexeu.
            x0, y0, x1, y1 = e["caixa"]
            f = e["frame"]
            self.trace.track = [[f, x0, y0], [f, x1, y0], [f, x1, y1], [f, x0, y1], [f, x0, y0]]
        else:
            self.trace.track = e["trajetoria"]
        if "original" in e and (self.folder / e["original"]).exists():
            self.trace.image = QPixmap(str(self.folder / e["original"]))
            self.zoom.setPixmap(
                QPixmap(str(self.folder / e["ampliada"])).scaled(
                    270, 230, Qt.KeepAspectRatio, Qt.FastTransformation
                )
            )
        else:
            video = next((v for v in self.videos if v.path == e["arquivo"]), None)
            if video:
                def read():
                    try:
                        image = preview(video, e["segundos"])
                    except Exception:
                        logging.exception("Prévia da ocorrência indisponível")
                        image = None
                    self.review_loaded.emit(token, image)

                self.review_pool.clear()
                self.review_pool.start(read)
            else:
                self.trace.empty_text = "Vídeo original não encontrado."
        self.trace.update()
        if "caixa" in e:
            self.detail.setText(
                f"Episódio de movimento de {e['duracao']:.1f} s • "
                f"{e['horario']} → {e['horario_fim'][11:]} • área de pico {e['area']} px² • "
                f"{e['quadros']} quadros com movimento grande. Abra o clipe e procure, "
                "na área marcada, insetos pousados ou voando por perto. "
                "Confirmar = viu algo; Falso positivo = nada relevante."
            )
            return
        extra = ""
        if "retidao" in e:
            extra += f" • coerência {e['retidao']:.0%} • contraste {e['contraste']}"
        if "probabilidade" in e:
            extra += f" • probabilidade pelo modelo {e['probabilidade']}%"
        self.detail.setText(
            f"{e['velocidade']} px/s • {e['area_media']} px² • "
            f"{len(e['trajetoria'])} observações{extra} • "
            "Hipótese sem identificação de espécie. " + e.get("erro", "")
        )

    def show_review_frame(self, token, image):
        if token != self.review_serial:
            return
        if image is None:
            self.trace.empty_text = "Prévia indisponível. Confira o vídeo original."
            self.trace.update()
            return
        h, w = image.shape[:2]
        self.trace.image = QPixmap.fromImage(
            QImage(image.data, w, h, image.strides[0], QImage.Format_BGR888).copy()
        )
        if "caixa" in self.current:
            # Episódio: amplia a área que se mexeu, com uma margem.
            x0, y0, x1, y1 = self.current["caixa"]
            left, top = max(0, x0 - 16), max(0, y0 - 16)
            patch = self.trace.image.copy(
                left, top, min(w, x1 + 16) - left, min(h, y1 + 16) - top
            )
        else:
            x, y = self.current["x"], self.current["y"]
            left, top = max(0, x - 48), max(0, y - 48)
            patch = self.trace.image.copy(left, top, min(97, w - left), min(97, h - top))
        self.zoom.setPixmap(
            patch.scaled(270, 230, Qt.KeepAspectRatio, Qt.FastTransformation)
        )
        self.trace.update()

    def review(self, status, advance=False):
        n = self.listing.currentRow()
        if n < 0 or not self.folder or self.worker is not None:
            return
        rows = sorted({index.row() for index in self.listing.selectionModel().selectedRows()})
        if len(rows) > 1:
            answer = QMessageBox.question(
                self,
                "Marcar selecionadas",
                f"Marcar as {len(rows)} ocorrências selecionadas como {LABELS[status]}?",
            )
            if answer != QMessageBox.Yes:
                return
        else:
            rows = [n]
        db = session.connect(self.folder)
        try:
            with db:
                db.executemany(
                    f"UPDATE {self.table_name} SET status=? WHERE id=?",
                    [(status, self.events[r][0]) for r in rows],
                )
        finally:
            db.close()
        for r in rows:
            self.listing.item(r, 5).setText(status)
        if len(rows) > 1:
            self.status.setText(f"{len(rows)} {self.marked(status)}")
        elif advance and n + 1 < self.listing.rowCount():
            self.jump(n + 1)
        elif advance and self.page_next.isEnabled():
            self.page_review(1)

    def marked(self, status):
        if self.episodes:
            return f"episódios marcados como {LABELS[status]}."
        return (
            f"ocorrências marcadas como {LABELS[status]}. "
            "Clique em Treinar modelo para o filtro aprender com elas."
        )

    def mark_all(self):
        """Marca todas as ocorrências do filtro atual, em todas as páginas."""
        if not self.folder or self.worker is not None:
            return
        where, params = self.criteria()
        db = session.connect(self.folder)
        try:
            total = db.execute(
                f"SELECT count(*) FROM {self.table_name} WHERE {where}", params
            ).fetchone()[0]
        finally:
            db.close()
        status = self.choose_mark(total) if total else None
        if status is None:
            return
        db = session.connect(self.folder)
        try:
            with db:
                changed = db.execute(
                    f"UPDATE {self.table_name} SET status=? WHERE {where}", (status, *params)
                ).rowcount
        finally:
            db.close()
        self.refresh()
        self.status.setText(f"{changed} {self.marked(status)}")

    def choose_mark(self, total):
        box = QMessageBox(self)
        box.setWindowTitle("Marcar lista inteira")
        box.setText(
            f"Marcar todas as {total} ocorrências do filtro atual "
            f"(“{self.filter.currentText()}”, pontuação "
            f"{min(self.score_low.value(), self.score_high.value())}–"
            f"{max(self.score_low.value(), self.score_high.value())}) como:"
        )
        box.setInformativeText(
            "Marque em lote só o que você conferiu: uma ocorrência real marcada como "
            "falso positivo ensina o modelo a descartar insetos parecidos."
        )
        choices = {
            box.addButton("Falso positivo", QMessageBox.AcceptRole): "Descartada",
            box.addButton("Confirmada", QMessageBox.AcceptRole): "Confirmada",
            box.addButton("Pendente", QMessageBox.AcceptRole): "Pendente",
        }
        box.addButton(QMessageBox.Cancel)
        box.exec()
        return choices.get(box.clickedButton())

    def clip(self):
        n = self.listing.currentRow()
        if n < 0 or self.worker:
            return
        event = self.current
        if "clipe" in event and (self.folder / event["clipe"]).exists():
            self.open_clip(self.folder / event["clipe"], event)
            return
        key = self.events[n][0]
        folder, table_name = self.folder, self.table_name
        # Arquivos dos episódios têm prefixo próprio: os ids das duas tabelas se repetem.
        name = f"episodio_{key}" if self.episodes else key

        def generate(worker):
            db = session.connect(folder)
            try:
                payload = db.execute(
                    f"SELECT data FROM {table_name} WHERE id=?", (key,)
                ).fetchone()
                current = json.loads(payload[0])
                videos, _, _, _ = session.info(db)
                current.update(report.evidence(folder, name, current, {v.path: v for v in videos}, worker.check))
                with db:
                    db.execute(
                        f"UPDATE {table_name} SET data=?,media=1 WHERE id=?",
                        (json.dumps(current), key),
                    )
                return current
            finally:
                db.close()

        def open_clip(current):
            if self.listing.currentRow() == n:
                self.show_event()
            self.open_clip(folder / current["clipe"], current)

        self.launch(
            generate,
            open_clip,
            "Gerando clipe do episódio…" if self.episodes else "Gerando clipe da ocorrência…",
        )

    def open_clip(self, path, event):
        try:
            self.clip_dialog = ClipDialog(path, event, self.videos, self)
        except ValueError as exc:
            QMessageBox.warning(self, "Clipe indisponível", str(exc))
            return
        self.clip_dialog.show()
        self.status.setText("Clipe aberto no aplicativo.")

    def results(self):
        if self.folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder)))

    def export(self):
        if not self.folder:
            return
        folder = self.folder

        def write(worker):
            db = session.connect(folder)
            try:
                report.export(db, folder)
            finally:
                db.close()

        self.launch(
            write,
            lambda _: self.progress(1, "Relatórios salvos em " + str(folder)),
            "Exportando…",
            cancellable=False,
        )

    def closeEvent(self, event):
        if self.worker:
            if self.cancellable:
                self.cancel()
            event.ignore()
            self.status.setText("Aguarde o término da tarefa e feche novamente.")
            return
        self.pool.clear()
        self.pool.waitForDone()
        self.review_pool.clear()
        self.review_pool.waitForDone()
        self.gpu.kill()
        self.gpu.waitForFinished(1000)
        event.accept()
