"""Triagem aprendida com as revisões humanas (Confirmar e Falso positivo).

O modelo é uma regressão logística sobre medidas da trajetória, treinada só com
numpy: não acrescenta dependências nem tamanho ao executável. Ele aprende com
as marcações de todas as análises salvas na pasta do aplicativo e devolve, para
cada ocorrência, a probabilidade de o revisor considerá-la de interesse.
"""

import json
import sqlite3
import warnings
from datetime import datetime
from math import atan2, hypot, log1p, pi

import numpy as np

MODEL = "modelo.json"
POSITIVE, NEGATIVE = "Confirmada", "Descartada"
# Marcação automática de ocorrências abaixo do corte. Não entra no treino.
FILTERED = "Filtrada"
MINIMUM = 10  # exemplos de cada classe para treinar
FEATURES = [
    "log_observacoes",
    "log_quadros",
    "log_deslocamento",
    "log_percurso",
    "retidao_total",
    "fracao_parada",
    "fracao_vista",
    "log_velocidade",
    "log_area",
    "pontuacao",
    "log_contraste",
    "log_residuo",
    "variacao_passo",
    "curva_media",
    "coerencia",
    "fracao_corpo",
    "zona_corpo",
]


def features(event):
    """Medidas que não dependem da versão do detector que gerou o evento."""
    tr = event["trajetoria"]
    steps = [hypot(b[1] - a[1], b[2] - a[2]) for a, b in zip(tr, tr[1:])]
    path = sum(steps)
    span = max(hypot(p[1] - tr[0][1], p[2] - tr[0][2]) for p in tr)
    frames = tr[-1][0] - tr[0][0] + 1
    moving = [s for s in steps if s > 0.01]
    turns = []
    vectors = [
        (b[1] - a[1], b[2] - a[2])
        for a, b in zip(tr, tr[1:])
        if hypot(b[1] - a[1], b[2] - a[2]) > 0.01
    ]
    for (ax, ay), (bx, by) in zip(vectors, vectors[1:]):
        turn = abs(atan2(by, bx) - atan2(ay, ax))
        turns.append(min(turn, 2 * pi - turn) / pi)
    spread = float(np.std(moving) / np.mean(moving)) if len(moving) > 1 else 0.0
    missing = float("nan")
    return [
        log1p(len(tr)),
        log1p(frames),
        log1p(span),
        log1p(path),
        span / path if path > 1e-6 else 0.0,
        1 - len(moving) / max(1, len(steps)),
        len(tr) / max(1, frames),
        log1p(event.get("velocidade", 0)),
        log1p(event.get("area_media", 0)),
        event.get("suspeita", 0) / 100,
        log1p(event["contraste"]) if "contraste" in event else missing,
        log1p(event["residuo"]) if "residuo" in event else missing,
        spread,
        sum(turns) / len(turns) if turns else 0.0,
        event.get("retidao", missing),
        event.get("corpo", missing),
        event.get("zona_corpo", missing),
    ]


def sessions(root):
    """Pastas de análise salvas na raiz do aplicativo."""
    return sorted(p.parent for p in root.glob("*/sessao.db"))


def collect(root):
    """Ocorrências revisadas de todas as análises: (matriz, rótulos, origem)."""
    rows, labels, origin = [], [], []
    for folder in sessions(root):
        try:
            # Conexão comum (só faz leitura): URIs com caminhos do Windows e o
            # modo somente leitura com WAL falham em alguns casos.
            db = sqlite3.connect(folder / "sessao.db", timeout=15)
        except sqlite3.Error:
            continue
        try:
            for payload, status in db.execute(
                "SELECT data,status FROM events WHERE status IN (?,?)",
                (POSITIVE, NEGATIVE),
            ):
                rows.append(features(json.loads(payload)))
                labels.append(status == POSITIVE)
                origin.append(folder.name)
        except sqlite3.Error:
            pass
        finally:
            db.close()
    return (
        np.array(rows, float).reshape(-1, len(FEATURES)),
        np.array(labels, bool),
        origin,
    )


class Model:
    def __init__(self, data):
        self.data = data
        # Modelos de versões anteriores usam só parte das medidas atuais.
        self.columns = [FEATURES.index(name) for name in data["atributos"]]
        self.mean = np.array(data["media"])
        self.scale = np.array(data["escala"])
        self.weights = np.array(data["pesos"])
        self.bias = data["vies"]

    @classmethod
    def load(cls, path):
        if not path.exists():
            return None
        data = json.loads(path.read_text(encoding="utf8"))
        if not data.get("atributos") or not set(data["atributos"]) <= set(FEATURES):
            return None  # modelo de outra versão: precisa de novo treino
        return cls(data)

    def save(self, path):
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf8")
        tmp.replace(path)

    def probability(self, event):
        return float(self.predict(np.array([features(event)], float))[0])

    def predict(self, matrix):
        matrix = np.asarray(matrix, float)[:, self.columns]
        return predict(matrix, self.mean, self.scale, self.weights, self.bias)


def predict(matrix, mean, scale, weights, bias):
    x = np.where(np.isnan(matrix), mean, matrix)
    z = ((x - mean) / scale) @ weights + bias
    return 1 / (1 + np.exp(-np.clip(z, -30, 30)))


def fit(matrix, labels, penalty=1.0, steps=60):
    """Regressão logística com pesos por classe e regularização L2 (Newton)."""
    with warnings.catch_warnings():
        # Colunas inteiras sem valor (eventos antigos sem contraste) viram zero.
        warnings.simplefilter("ignore", RuntimeWarning)
        mean = np.nanmean(matrix, axis=0)
    mean = np.where(np.isnan(mean), 0, mean)
    x = np.where(np.isnan(matrix), mean, matrix)
    scale = x.std(axis=0)
    scale = np.where(scale < 1e-9, 1, scale)
    x = (x - mean) / scale
    y = labels.astype(float)
    # Classes equilibradas: há muito mais falsos positivos do que insetos.
    weight = np.where(y > 0, len(y) / (2 * max(1, y.sum())), len(y) / (2 * max(1, len(y) - y.sum())))
    a = np.hstack([x, np.ones((len(x), 1))])
    beta = np.zeros(a.shape[1])
    ridge = penalty * np.eye(a.shape[1])
    ridge[-1, -1] = 0
    for _ in range(steps):
        p = 1 / (1 + np.exp(-np.clip(a @ beta, -30, 30)))
        gradient = a.T @ (weight * (p - y)) + ridge @ beta
        hessian = (a * (weight * p * (1 - p))[:, None]).T @ a + ridge
        change = np.linalg.solve(hessian, gradient)
        beta -= change
        if np.abs(change).max() < 1e-7:
            break
    return mean, scale, beta[:-1], float(beta[-1])


def validate(matrix, labels, folds=5, seed=0):
    """Probabilidades fora da amostra por validação cruzada estratificada."""
    rng = np.random.default_rng(seed)
    out = np.zeros(len(labels))
    groups = np.zeros(len(labels), int)
    for cls in (True, False):
        index = np.flatnonzero(labels == cls)
        rng.shuffle(index)
        groups[index] = np.arange(len(index)) % folds
    for k in range(folds):
        test = groups == k
        if test.all() or not test.any():
            continue
        mean, scale, w, b = fit(matrix[~test], labels[~test])
        out[test] = predict(matrix[test], mean, scale, w, b)
    return out


def cutoffs(probabilities, labels):
    """Para cada corte, quanto se perde de confirmadas e quanto se remove de falsas."""
    table = []
    for cut in range(5, 100, 5):
        kept = probabilities >= cut / 100
        table.append(
            dict(
                corte=cut,
                confirmadas_mantidas=round(float(kept[labels].mean()), 3),
                falsas_removidas=round(float((~kept[~labels]).mean()), 3),
            )
        )
    return table


def suggest(table, recall=0.95):
    """Maior corte que ainda mantém a fração desejada das confirmadas."""
    good = [row["corte"] for row in table if row["confirmadas_mantidas"] >= recall]
    return max(good) if good else 0


def train(root):
    """Treina com todas as revisões salvas e grava modelo.json na raiz."""
    matrix, labels, origin = collect(root)
    positives, negatives = int(labels.sum()), int((~labels).sum())
    if positives < MINIMUM or negatives < MINIMUM:
        raise ValueError(
            f"São necessárias ao menos {MINIMUM} ocorrências confirmadas e {MINIMUM} "
            f"marcadas como falso positivo. Encontradas: {positives} confirmadas e "
            f"{negatives} falsas."
        )
    held = validate(matrix, labels)
    table = cutoffs(held, labels)
    mean, scale, weights, bias = fit(matrix, labels)
    model = Model(
        dict(
            versao=1,
            atributos=FEATURES,
            media=mean.tolist(),
            escala=scale.tolist(),
            pesos=weights.tolist(),
            vies=bias,
            confirmadas=positives,
            falsas=negatives,
            analises=len(set(origin)),
            treinado=datetime.now().isoformat(timespec="seconds"),
            validacao=table,
            corte_sugerido=suggest(table),
        )
    )
    model.save(root / MODEL)
    return model


def describe(model):
    d = model.data
    best = next(
        (row for row in d["validacao"] if row["corte"] == d["corte_sugerido"]), None
    )
    text = (
        f"Modelo treinado com {d['confirmadas']} confirmadas e {d['falsas']} falsas "
        f"de {d['analises']} análise(s)."
    )
    if best:
        text += (
            f"\n\nCorte sugerido: {best['corte']}%. Na validação cruzada ele manteve "
            f"{best['confirmadas_mantidas']:.0%} das confirmadas e removeu "
            f"{best['falsas_removidas']:.0%} dos falsos positivos."
        )
    else:
        text += "\n\nNenhum corte manteve 95% das confirmadas; revise mais ocorrências."
    return text
