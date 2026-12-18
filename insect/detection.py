"""Detecção em pixels nativos. Categorias descrevem movimento, não espécie."""

import json
from dataclasses import dataclass, fields
from math import hypot, log

import cv2 as cv
import numpy as np

MODES = ("Rápido", "Completo", "Alta sensibilidade")
VERSION = 2
# Tamanho em pixels de cada bloco do mapa de ruído e de cada célula do mapa de
# atividade. Ambos ficam em baixa resolução para custar pouco e não "aprender"
# o próprio inseto, que ocupa só alguns pixels.
BLOCK = 8
CELL = 16
# Uma trajetória sobrevive a falhas de detecção de até meio segundo, para que
# o mesmo inseto não vire várias ocorrências.
GAP = 0.5
# Observações por janela ao medir a coerência do movimento.
WINDOW = 8
# Quadros iniciais em que o mapa de ruído se calibra sem abrir trajetórias.
WARMUP = 3
# Observações seguidas sem sair do lugar que encerram uma trajetória.
STALL = 15
# Fração máxima de observações sem movimento numa trajetória válida.
HOLD = 0.7
# Fração de quadros recentes com candidatos a partir da qual uma célula é
# considerada ruidosa (pixel quente, folha, reflexo) e não abre trajetórias.
BUSY = 0.3
# Fração mínima dos quadros da trajetória em que o alvo foi visto.
HIT = 0.4
# Memória de movimento grande: segundos, antes e depois de um objeto grande se
# mexer (mão, braço, roupa, cortina), em que a área dele não abre trajetórias e
# conta contra as que passam por ela. Dedos e tecido que se mexem junto com o
# corpo viram manchas do tamanho de um inseto; um inseto se move sozinho.
MEMORY = 1.5
# Pixels em movimento numa célula para ela fazer parte de um objeto grande.
PART = 5
# Fração máxima da trajetória dentro dessa memória.
BODY = 0.5
# Piso do limiar da máscara suave, em níveis de cinza. Achar objetos grandes não
# precisa da sensibilidade de "Alvos fracos"; abaixo disso, compressão forte e
# granulado parecem movimento grande.
SOFT = 6
# Células dentro da memória em mais que CONSTANT do tempo recente (média com
# constante de TAU segundos) são vegetação ou cortina sempre balançando, não uma
# pessoa que se mexe de vez em quando: ali a memória não vale, e quem cuida são
# o limiar adaptativo e o filtro de movimento constante. Sem isso, um inseto que
# passe na frente das folhas nunca seria detectado.
CONSTANT = 0.6
TAU = 12.0
# Episódios de movimento: períodos em que algo grande se mexeu fora das áreas de
# movimento contínuo (uma criança que se vira, mexe a mão ou o pé). Terminam
# após GAP_EPISODE segundos sem movimento grande, são cortados em LONG_EPISODE
# segundos e precisam de ao menos FEW_EPISODE quadros com movimento.
GAP_EPISODE = 2.0
LONG_EPISODE = 60.0
FEW_EPISODE = 3
# Segundos iniciais de cada arquivo sem episódios: o programa ainda está
# aprendendo quais áreas se mexem sempre.
LEARN_EPISODE = 2.0
# Segundos de contexto no clipe antes e depois do episódio, e o máximo de cada lado.
CONTEXT = 2.0
SIDE = 20.0

# Valores padrão da primeira versão, usados no comparativo e para completar
# sessões antigas: uma análise salva retoma exatamente com o comportamento
# com que foi criada.
OLD_DEFAULTS = dict(
    mode=MODES[1], sensitivity=65, minimum=1, maximum=400, contrast=10,
    speed=650, persistence=4, noise=6, ignore_clock=False, ignore_edges=False,
)
LEGACY = dict(
    version=1, adaptive=False, clutter=False, displacement=0, coherence=0, body=False
)

# Perfis completos: aplicar um perfil redefine todos os limiares ajustáveis.
# Calibrados com tests/benchmark.py (quatro cenas noturnas sintéticas); confirme
# sempre com trechos reais revisados.
PRESETS = {
    "Equilibrado (recomendado)": dict(
        sensitivity=70, minimum=2, maximum=400, contrast=8, speed=600,
        persistence=5, noise=8, displacement=6, coherence=25,
        adaptive=True, clutter=True, body=True,
    ),
    "Menos falsos alertas": dict(
        sensitivity=62, minimum=2, maximum=300, contrast=12, speed=450,
        persistence=6, noise=10, displacement=10, coherence=30,
        adaptive=True, clutter=True, body=True,
    ),
    "Alvos fracos (mais alertas)": dict(
        sensitivity=80, minimum=2, maximum=500, contrast=7, speed=800,
        persistence=5, noise=5, displacement=5, coherence=25,
        adaptive=True, clutter=True, body=True,
    ),
}
DEFAULT_PRESET = next(iter(PRESETS))


@dataclass
class Settings:
    """Parâmetros de uma análise. Os padrões são os do perfil Equilibrado."""

    mode: str = MODES[1]
    sensitivity: int = 70
    minimum: int = 2
    maximum: int = 400
    contrast: int = 8
    speed: float = 600
    persistence: int = 5
    noise: int = 8
    roi: tuple = (0, 0, 1, 1)
    flow: bool = True
    background: bool = True
    difference: bool = True
    ignore_clock: bool = True
    ignore_edges: bool = True
    gpu: bool = True
    # Filtros de falsos alertas (versão 2).
    adaptive: bool = True
    clutter: bool = True
    displacement: int = 6
    coherence: int = 25
    # Memória de movimento grande. Sessões salvas antes dela continuam sem.
    body: bool = True
    # Processamento e triagem; não alteram a detecção em si.
    workers: int = 0
    model_cutoff: int = 0
    version: int = VERSION

    @property
    def stride(self):
        return 3 if self.mode == MODES[0] else 1

    @classmethod
    def load(cls, data):
        """Lê parâmetros salvos. Chaves ausentes vêm de sessões da versão 1."""
        known = {f.name for f in fields(cls)}
        values = {**LEGACY, **{k: v for k, v in data.items() if k in known}}
        values["roi"] = tuple(values.get("roi", (0, 0, 1, 1)))
        return cls(**values)

    @classmethod
    def legacy(cls, **changes):
        return cls(**{**OLD_DEFAULTS, **LEGACY, **changes})


def distance(a, b):
    return hypot(a[0] - b[0], a[1] - b[1])


def regular(track):
    """Rejeita trajetórias feitas de um salto grande entre pontos quase parados.

    É o padrão de pixels quentes e cintilação ligados por engano. Um inseto
    distribui o percurso por vários passos; uma única associação errada numa
    trajetória longa não basta para descartá-la.
    """
    steps = [distance(a, b) for a, b in zip(track, track[1:])]
    return max(steps) <= 0.5 * sum(steps)


def stalled(track):
    """Trajetória parada há STALL observações: pixel quente ou ruído estático.

    É encerrada; como a célula já ficou ruidosa, o ponto parado não reabre
    outra trajetória. Um inseto que pousa volta a ser seguido ao decolar.
    """
    if len(track) < STALL:
        return False
    last = track[-1]
    return all(distance(p, last) < 1.5 for p in track[-STALL:])


def hops(track, moving):
    """Parada quase o tempo todo e só saltos grandes entre posições fixas.

    É o padrão do ruído estático da compressão e de pixels quentes. Um
    rastejante lento também fica parado entre um pixel e outro, mas avança em
    passos curtos.
    """
    if len(moving) >= (1 - HOLD) * len(track):
        return False
    steps = sorted(distance(a, b) for a, b in zip(moving, moving[1:]))
    return steps[len(steps) // 2] > 4


def residual(track):
    """Mediana do erro de previsão, em pixels, a partir do terceiro ponto."""
    values = sorted(p[6] for p in track[2:] if len(p) > 6)
    return round(values[len(values) // 2], 2) if values else 0.0


def coherence(track):
    """Média, em janelas curtas, do deslocamento líquido sobre o percurso.

    Vale perto de 1 para voos e caminhadas, inclusive curvos ou em zigue-zague
    largo, e fica baixa para o tremor de granulado, compressão e folhas.
    """
    n = min(len(track), WINDOW)
    values = []
    for s in range(0, len(track) - n + 1, max(1, n // 2)):
        part = track[s : s + n]
        path = sum(distance(a, b) for a, b in zip(part, part[1:]))
        values.append(distance(part[0], part[-1]) / path if path > 1e-6 else 0)
    return sum(values) / len(values)


class Detector:
    def __init__(self, cfg):
        self.cfg = cfg
        self.previous = None
        self.bg = None
        # Energia da diferença entre quadros por bloco: mede quanto cada região
        # oscila sozinha (granulado, folhas, água, compressão).
        self.noise = None
        # Fração recente de quadros com candidatos em cada célula.
        self.activity = None
        # Último instante (s) de movimento grande em cada célula e fração recente
        # do tempo com movimento grande (onde fica a pessoa, a cortina...).
        self.body_time = None
        self.body_level = None
        self.body_clock = None
        # Episódio de movimento em andamento e os já encerrados, ainda não lidos.
        self.episode = None
        self.closed = []
        self.body_start = None
        self.large = self.core = None
        self.unstable = 0
        self.seen = 0
        self.typical = 0.0
        self.tracks = []
        self.overloads = 0
        self.full_shape = (0, 0)
        self.offset = (0, 0)

    @property
    def high(self):
        return self.cfg.mode == MODES[2]

    @property
    def modern(self):
        return self.cfg.version >= 2

    def thresholds(self, base, diff):
        """Limiar por pixel: o maior entre o piso configurado e o ruído local."""
        if not self.cfg.adaptive:
            return base, base * 1.4
        h, w = diff.shape
        d = diff.astype(np.float32)
        energy = cv.resize(
            cv.multiply(d, d),
            (max(1, w // BLOCK), max(1, h // BLOCK)),
            interpolation=cv.INTER_AREA,
        )
        if self.noise is None or self.noise.shape != energy.shape:
            self.noise = energy.copy()
        # Usa a medição anterior: o inseto atual não eleva o próprio limiar.
        level = cv.dilate(np.sqrt(self.noise), np.ones((3, 3), np.uint8))
        gain = 2.0 if self.high else 2.6
        limit = cv.resize(level * gain, (w, h), interpolation=cv.INTER_NEAREST)
        np.maximum(limit, base, out=limit)
        # Sobe rápido quando a região começa a oscilar e desce devagar, para
        # não liberar alertas entre duas rajadas de vento.
        rise = 0.5 if self.seen < WARMUP else 0.15
        rate = np.where(energy > self.noise, rise, 0.01).astype(np.float32)
        self.noise += rate * (energy - self.noise)
        low = np.minimum(np.ceil(limit), 255).astype(np.uint8)
        high = np.minimum(np.ceil(limit * 1.4), 255).astype(np.uint8)
        return low, high

    def regions(self, gray):
        c = self.cfg
        delta = cv.mean(gray)[0] - cv.mean(self.previous)[0]
        # Equalize frame-wide brightness shifts before comparing with history.
        before = cv.add(self.previous, round(delta))
        if abs(delta) >= 0.5:
            cv.add(self.bg, delta, dst=self.bg)
            np.clip(self.bg, 0, 255, out=self.bg)
        diff = cv.absdiff(gray, before)
        ground = cv.convertScaleAbs(self.bg)
        back = cv.absdiff(gray, ground)
        rate = 0.012 if self.high else 0.035
        if not self.modern:
            cv.accumulateWeighted(gray, self.bg, rate)
        base = max(c.noise, (101 - c.sensitivity) * (0.19 if self.high else 0.42))
        low, high = self.thresholds(base, diff)
        if c.background and c.difference:
            # Suppress disappearing edges while retaining slow foreground motion.
            mask = cv.bitwise_and(
                cv.compare(back, low, cv.CMP_GE),
                cv.bitwise_or(
                    cv.compare(diff, low, cv.CMP_GE),
                    cv.compare(back, high, cv.CMP_GE),
                ),
            )
        else:
            mask = cv.compare(back if c.background else diff, low, cv.CMP_GE)
        if self.modern:
            self.update_background(gray, mask, rate)
        if c.body and self.modern:
            # Movimento de corpo, roupa ou cortina tem bordas suaves e é lento:
            # quase não passa no limiar de cada pixel. A diferença entre o quadro
            # e o fundo, ambos suavizados, com metade do limiar, o revela; a
            # suavização antes da diferença cancela o granulado. Roda mesmo sem
            # candidatos neste quadro: os dedos aparecem um instante depois.
            soft = cv.compare(
                cv.absdiff(cv.blur(gray, (5, 5)), cv.blur(ground, (5, 5))),
                np.maximum(low // 2, SOFT),
                cv.CMP_GE,
            )
            self.ignore(soft)
            self.large_motion(soft)
        if not cv.countNonZero(mask):
            self.unstable = 0
            return []
        contrast = cv.absdiff(gray, cv.blur(gray, (9, 9)))
        mask &= cv.compare(contrast, c.contrast, cv.CMP_GE)
        self.ignore(mask)
        if cv.countNonZero(mask) > max(2000, gray.size * 0.12):
            self.overloads += 1
            self.unstable += 1
            if self.modern and self.unstable > 30:
                # Troca de modo dia/noite ou movimento da câmera: recomeça o
                # fundo em vez de esperar dezenas de quadros perdidos.
                self.bg = gray.astype(np.float32)
                self.unstable = 0
            return []
        self.unstable = 0
        # The two moving edges of a large object can look like tiny targets.
        # Reject candidates on closed high-contrast contours larger than the limit.
        if cv.countNonZero(mask) >= 20:
            edges = cv.compare(back, max(12, base), cv.CMP_GE)
            contours, _ = cv.findContours(
                edges, cv.RETR_EXTERNAL, cv.CHAIN_APPROX_SIMPLE
            )
            large = [
                curve for curve in contours if cv.contourArea(curve) > c.maximum + 80
            ]
            if large:
                cv.drawContours(mask, large, -1, 0, cv.FILLED)
                cv.drawContours(mask, large, -1, 0, 10)
        _, _, stats, centers = cv.connectedComponentsWithStats(mask, connectivity=8)
        areas = stats[1:, cv.CC_STAT_AREA]
        ids = np.flatnonzero((areas >= c.minimum) & (areas <= c.maximum)) + 1
        if len(ids) > 300:
            self.overloads += 1
            ids = ids[np.argsort(areas[ids - 1])[-300:]]
        candidates = []
        for j in ids:
            x, y, w, h, area = map(int, stats[j])
            peak = int(contrast[y : y + h, x : x + w].max())
            candidates.append((*map(float, centers[j]), area, peak))
        return candidates

    def ignore(self, mask):
        """Zera o relógio e as margens, se configurado."""
        c = self.cfg
        if c.ignore_clock or c.ignore_edges:
            full_h, full_w = self.full_shape
            left, top = self.offset
            if c.ignore_clock:
                clock_w = max(0, min(mask.shape[1], int(full_w * 0.40) - left))
                clock_h = max(0, min(mask.shape[0], int(full_h * 0.08) - top))
                mask[:clock_h, :clock_w] = 0
            if c.ignore_edges:
                margin_x, margin_y = int(full_w * 0.05), int(full_h * 0.05)
                mask[:, : max(0, margin_x - left)] = 0
                mask[:, max(0, full_w - margin_x - left) :] = 0
                mask[: max(0, margin_y - top), :] = 0
                mask[max(0, full_h - margin_y - top) :, :] = 0

    def large_motion(self, mask):
        """Marca as células de objetos com mais pixels em movimento que o maior inseto.

        Junta, em células de CELL pixels, os pixels da máscara suave: o
        movimento de mão, roupa ou cortina é contínuo, mas de pouco contraste, e
        se quebra em pedaços do tamanho de um inseto na máscara normal.
        """
        h, w = mask.shape
        rows, cols = -(-h // CELL), -(-w // CELL)
        if self.body_time is None or self.body_time.shape != (rows, cols):
            self.body_time = np.full((rows, cols), -1e9)
            self.body_level = np.zeros((rows, cols), np.float32)
        self.large = np.zeros((rows, cols), np.uint8)
        self.core = self.large
        if cv.countNonZero(mask) > self.cfg.maximum:
            padded = cv.copyMakeBorder(
                mask, 0, rows * CELL - h, 0, cols * CELL - w, cv.BORDER_CONSTANT, value=0
            )
            # Média por célula, exata porque o tamanho é múltiplo de CELL.
            counts = cv.resize(padded, (cols, rows), interpolation=cv.INTER_AREA).astype(
                np.float32
            ) * (CELL * CELL / 255)
            parts = (counts >= PART).astype(np.uint8)
            n, labels = cv.connectedComponents(parts, connectivity=8)
            if n > 1:
                total = np.bincount(labels.ravel(), counts.ravel(), n)
                big = np.flatnonzero(total > self.cfg.maximum)
                big = big[big > 0]
                if len(big):
                    self.core = np.isin(labels, big).astype(np.uint8)
                    self.large = cv.dilate(self.core, np.ones((3, 3), np.uint8))

    def update_background(self, gray, mask, rate):
        """Atualiza o fundo só onde não há movimento, devagar onde há.

        Assim um inseto lento não é absorvido pelo fundo enquanto anda, e algo
        que pare (ou um borrão estático da compressão) é incorporado em segundos.
        """
        moving = cv.dilate(mask, np.ones((5, 5), np.uint8))
        if not cv.countNonZero(moving):
            cv.accumulateWeighted(gray, self.bg, rate)
            return
        still = cv.bitwise_not(moving)
        cv.accumulateWeighted(gray, self.bg, rate, mask=still)
        cv.accumulateWeighted(gray, self.bg, rate * 0.25, mask=moving)

    def predictions(self, gray, t):
        """Posição prevista de cada trajetória: (fluxo óptico ou linear, linear)."""
        guesses = []
        for tr in self.tracks:
            a, b = tr[-2] if len(tr) > 1 else tr[-1], tr[-1]
            k = min(2 if not self.modern else 8, (t - b[3]) / max(0.001, b[3] - a[3]))
            guesses.append((b[0] + k * (b[0] - a[0]), b[1] + k * (b[1] - a[1])))
        if (
            guesses
            and self.cfg.flow
            and self.cfg.mode != MODES[0]
            and min(gray.shape) >= 16
        ):
            points = np.float32([tr[-1][:2] for tr in self.tracks])
            moved, ok, err = cv.calcOpticalFlowPyrLK(
                self.previous, gray, points, None, winSize=(15, 15), maxLevel=2
            )
            linear = list(guesses)
            for j, point in enumerate(moved):
                if ok[j, 0] and err[j, 0] < 18:
                    guesses[j] = tuple(map(float, point))
            return list(zip(guesses, linear))
        return list(zip(guesses, guesses))

    def busy_cells(self, shape, regions):
        """Células onde quase sempre há candidatos: folhas, reflexos, pixels quentes."""
        if not self.cfg.clutter:
            return None
        rows, cols = -(-shape[0] // CELL), -(-shape[1] // CELL)
        if self.activity is None or self.activity.shape != (rows, cols):
            self.activity = np.zeros((rows, cols), np.float32)
        busy = self.activity > BUSY
        seen = np.zeros_like(self.activity)
        for x, y, _, _ in regions:
            seen[int(y) // CELL, int(x) // CELL] = 1
        self.activity += 0.01 * (seen - self.activity)
        return busy

    def step(self, gray, i, t):
        h, w = gray.shape
        self.full_shape = (h, w)
        x, y, right, bottom = self.cfg.roi
        self.offset = int(x * w), int(y * h)
        gray = gray[
            self.offset[1] : max(self.offset[1] + 1, int(bottom * h)),
            self.offset[0] : max(self.offset[0] + 1, int(right * w)),
        ].copy()
        if self.previous is None:
            self.previous = gray
            self.bg = gray.astype(np.float32)
            return []
        self.large = None
        regions = self.regions(gray)
        guesses = self.predictions(gray, t)
        self.previous = gray
        busy = self.busy_cells(gray.shape, regions)
        near = None
        if self.large is not None:
            self.body_time[self.large > 0] = t
            elapsed = t - self.body_clock if self.body_clock is not None else 0.0
            self.body_clock = t
            if self.body_start is None:
                self.body_start = t
            age = t - self.body_start
            # No começo vale a média de todo o tempo visto, para aprender em poucos
            # segundos quais áreas se mexem sempre; depois, a média dos últimos ~TAU s.
            rate = max(1 - np.exp(-max(0.0, elapsed) / TAU), elapsed / age if age > 0 else 1.0)
            recent = self.body_time >= t - MEMORY
            self.body_level += np.float32(rate) * (recent - self.body_level)
            near = recent & (self.body_level < CONSTANT)
            # Episódios usam só a área que se mexeu, longe das que se mexem sempre.
            constant = cv.dilate(
                (self.body_level >= CONSTANT).astype(np.uint8), np.ones((3, 3), np.uint8)
            )
            if t - self.body_start >= LEARN_EPISODE or self.episode is not None:
                self.track_episode((self.core > 0) & (constant == 0), i, t)
        # Quadro com candidatos demais (quadro-chave, chuva, granulado forte):
        # prolonga trajetórias existentes, mas não inicia novas.
        # Pico súbito de candidatos (quadro-chave, flash, chuva): prolonga as
        # trajetórias existentes, mas não inicia novas. O nível de referência é
        # o típico da própria cena, para não bloquear tudo numa noite ruidosa.
        crowded = False
        if self.modern:
            crowded = self.seen < WARMUP or len(regions) > max(
                40, 4 * self.typical, gray.size // 15000
            )
            self.typical += 0.05 * (len(regions) - self.typical)
            self.seen += 1
        pairs = []
        for j, tr in enumerate(self.tracks):
            last = tr[-1]
            elapsed = max(0, t - last[3])
            limit = self.cfg.speed * elapsed + 0.5
            # O ponto precisa estar perto da posição prevista, com folga
            # proporcional à velocidade recente da própria trajetória. Algo
            # parado não "salta" dezenas de pixels: sem isso, pixels quentes
            # e granulado distantes formariam trajetórias falsas.
            tolerance = None
            if self.modern and len(tr) > 1:
                interval = max(1e-3, last[3] - tr[-2][3])
                recent = distance(tr[-1], tr[-2]) / interval
                # Folga para acelerar ou decolar, limitada a um intervalo: uma
                # trajetória parada não ganha alcance só por ficar sem detecção.
                takeoff = 0.25 * self.cfg.speed * min(elapsed, interval)
                tolerance = 8 + 0.5 * recent * elapsed + takeoff
            for k, pt in enumerate(regions):
                d = distance(last, pt)
                if d <= limit:
                    flow, linear = guesses[j]
                    miss = distance(flow, pt)
                    if self.modern:
                        # O fluxo óptico pode errar em alvos de poucos pixels.
                        miss = min(miss, distance(linear, pt))
                    if tolerance is not None and miss > tolerance:
                        continue
                    cost = min(miss, d + 3) + 0.2 * d
                    pairs.append((cost, j, k, miss))
        linked, used = set(), set()
        for _, j, k, miss in sorted(pairs):
            if j not in linked and k not in used:
                x, y, area, peak = regions[k]
                point = [x, y, i, t, area, peak]
                if self.modern:
                    # Erro da previsão: pequeno para um alvo real, espalhado por
                    # toda a janela de busca quando a trajetória costura ruído.
                    point.append(round(miss, 2))
                if near is not None:
                    point.append(int(near[int(y) // CELL, int(x) // CELL]))
                self.tracks[j].append(point)
                linked.add(j)
                used.add(k)
        active, done = [], []
        for tr in self.tracks:
            if len(tr) >= 1800 or (
                t - tr[-1][3] > GAP or stalled(tr)
                if self.modern
                else i - tr[-1][2] > 2 * self.cfg.stride
            ):
                done.append(tr)
            else:
                active.append(tr)
        for k, (x, y, area, peak) in enumerate(regions):
            if k in used or len(active) >= 400 or crowded:
                continue
            if busy is not None and busy[int(y) // CELL, int(x) // CELL]:
                continue
            if near is not None:
                if near[int(y) // CELL, int(x) // CELL]:
                    continue
                active.append([[x, y, i, t, area, peak, 0.0, 0]])
                continue
            active.append([[x, y, i, t, area, peak]])
        self.tracks = active
        return self.events(done)

    def flush(self):
        """Encerra as trajetórias abertas, por exemplo no fim do arquivo."""
        done, self.tracks = self.tracks, []
        self.close_episode()
        return self.events(done)

    def track_episode(self, active, i, t):
        """Agrupa os quadros com movimento grande em episódios."""
        ep = self.episode
        if ep is not None and t - ep["fim"] > GAP_EPISODE:
            self.close_episode()
            ep = None
        if not active.any():
            return
        rows, cols = np.nonzero(active)
        h, w = self.previous.shape
        box = [
            int(cols.min()) * CELL,
            int(rows.min()) * CELL,
            min(w, (int(cols.max()) + 1) * CELL),
            min(h, (int(rows.max()) + 1) * CELL),
        ]
        cells = int(active.sum())
        if ep is None:
            ep = self.episode = dict(
                inicio=t, fim=t, caixa=box, pico=0, frame=i, segundos=t, quadros=0
            )
        ep["fim"] = t
        ep["quadros"] += 1
        ep["caixa"] = [
            min(ep["caixa"][0], box[0]),
            min(ep["caixa"][1], box[1]),
            max(ep["caixa"][2], box[2]),
            max(ep["caixa"][3], box[3]),
        ]
        if cells > ep["pico"]:
            ep.update(pico=cells, frame=i, segundos=t)
        if t - ep["inicio"] >= LONG_EPISODE:
            self.close_episode()

    def close_episode(self):
        ep, self.episode = self.episode, None
        if ep is None or ep["quadros"] < FEW_EPISODE:
            return
        ox, oy = self.offset
        x0, y0, x1, y1 = ep["caixa"]
        x0, x1, y0, y1 = x0 + ox, x1 + ox, y0 + oy, y1 + oy
        cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
        t = ep["segundos"]
        self.closed.append(
            dict(
                frame=ep["frame"],
                segundos=t,
                inicio=ep["inicio"],
                fim=ep["fim"],
                duracao=round(ep["fim"] - ep["inicio"], 2),
                x=cx,
                y=cy,
                caixa=[x0, y0, x1, y1],
                area=ep["pico"] * CELL * CELL,
                quadros=ep["quadros"],
                categoria="Episódio de movimento",
                # Um ponto no centro: o clipe amplia e acompanha essa região.
                trajetoria=[[ep["frame"], cx, cy]],
                # Contexto do clipe em volta do quadro de maior movimento.
                antes=round(min(SIDE, t - ep["inicio"] + CONTEXT), 2),
                depois=round(min(SIDE, ep["fim"] - t + CONTEXT), 2),
            )
        )

    def take_episodes(self):
        """Episódios encerrados desde a última leitura."""
        closed, self.closed = self.closed, []
        return closed

    def body(self, tr):
        """Fração da trajetória a até MEMORY s de movimento grande no mesmo lugar.

        Conta o movimento visto ao longo da trajetória e também o que veio logo
        depois, como a mão que se mexe um instante após os dedos.
        """
        if self.body_time is None:
            return None, None
        rows, cols = self.body_time.shape
        hits = 0
        for p in tr:
            r, k = min(rows - 1, int(p[1]) // CELL), min(cols - 1, int(p[0]) // CELL)
            later = (
                abs(self.body_time[r, k] - p[3]) <= MEMORY
                and self.body_level[r, k] < CONSTANT
            )
            hits += bool((len(p) > 7 and p[7]) or later)
        x, y = tr[-1][:2]
        r, k = min(rows - 1, int(y) // CELL), min(cols - 1, int(x) // CELL)
        zone = float(self.body_level[max(0, r - 1) : r + 2, max(0, k - 1) : k + 2].max())
        return hits / len(tr), zone

    def events(self, tracks):
        c = self.cfg
        results = []
        for tr in tracks:
            if len(tr) < c.persistence:
                continue
            body, zone = self.body(tr) if c.body and self.modern else (None, None)
            if body is not None and body >= BODY:
                continue
            span = max(distance(p, tr[0]) for p in tr)
            length = sum(distance(a, b) for a, b in zip(tr, tr[1:]))
            straight = span / max(length, 1e-6)
            if self.modern:
                # Pontos repetidos (inseto pousado ou pixel quente aceso) não
                # contam: a coerência mede só os trechos em que houve movimento.
                moving = [tr[0]] + [b for a, b in zip(tr, tr[1:]) if distance(a, b) > 0.01]
                if len(moving) < 3 or hops(tr, moving):
                    continue
                straight = coherence(moving)
                frames = (tr[-1][2] - tr[0][2]) / c.stride + 1
                if (
                    span < max(1, c.displacement)
                    or straight < c.coherence / 100
                    or len(tr) < HIT * frames
                    or not regular(moving)
                ):
                    continue
            elif span < (1 if self.high else 2):
                continue
            speed = length / max(0.001, tr[-1][3] - tr[0][3])
            area = sum(p[4] for p in tr) / len(tr)
            x, y, i, t, _, peak = max(tr, key=lambda p: p[5])[:6]
            # Velocidade relativa à largura do quadro: 32 px/s é quase parado
            # em Full HD.
            flying = 32 if not self.modern else max(32, 0.03 * self.full_shape[1])
            if span < length * 0.08:
                label = "Possível reflexo ou ruído"
            elif area > 800:
                label = "Objeto não identificado"
            elif peak < 24 and area <= 6:
                label = "Possível partícula de poeira"
            elif speed > flying:
                label = "Possível inseto voador"
            else:
                label = "Possível inseto rastejante"
            if self.modern:
                score = round(
                    30 * min(1, log(len(tr)) / log(45))
                    + 25 * min(1, span / 60)
                    + 25 * min(1, peak / 80)
                    + 20 * min(1, straight)
                )
            else:
                score = min(
                    100,
                    int(min(40, len(tr) * 4) + min(35, span * 2) + min(25, peak / 4)),
                )
            ox, oy = self.offset
            event = dict(
                frame=i,
                segundos=t,
                x=round(x + ox),
                y=round(y + oy),
                area_media=round(area, 2),
                velocidade=round(speed, 2),
                suspeita=score,
                categoria=label,
                trajetoria=[
                    [p[2], round(p[0] + ox, 2), round(p[1] + oy, 2)] for p in tr
                ],
            )
            if self.modern:
                event.update(
                    residuo=residual(tr),
                    retidao=round(straight, 3),
                    contraste=peak,
                    duracao=round(tr[-1][3] - tr[0][3], 3),
                )
            if body is not None:
                event.update(corpo=round(body, 3), zona_corpo=round(zone, 3))
            results.append(event)
        return results

    # Estado completo para retomar a análise exatamente do mesmo ponto.
    def state(self):
        extra = dict(
            unstable=np.array(self.unstable),
            seen=np.array(self.seen),
            typical=np.array(self.typical),
        )
        if self.noise is not None:
            extra["noise"] = self.noise
        if self.activity is not None:
            extra["activity"] = self.activity
        if self.body_time is not None:
            extra["body_time"] = self.body_time
            extra["body_level"] = self.body_level
            extra["body_clock"] = np.array(self.body_clock)
        if self.episode is not None:
            extra["episode"] = np.array(json.dumps(self.episode))
        if self.body_start is not None:
            extra["body_start"] = np.array(self.body_start)
        return extra

    def restore(self, extra):
        self.unstable = int(extra.get("unstable", 0))
        self.seen = int(extra.get("seen", WARMUP))
        self.typical = float(extra.get("typical", 0.0))
        self.noise = extra["noise"].copy() if "noise" in extra else None
        self.activity = extra["activity"].copy() if "activity" in extra else None
        self.body_time = extra["body_time"].copy() if "body_time" in extra else None
        self.body_level = extra["body_level"].copy() if "body_level" in extra else None
        self.body_clock = float(extra["body_clock"]) if "body_clock" in extra else None
        self.episode = json.loads(str(extra["episode"])) if "episode" in extra else None
        self.body_start = float(extra["body_start"]) if "body_start" in extra else None
