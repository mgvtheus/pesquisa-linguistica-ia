"""Métricas e exportação dos dados (para qualquer pessoa conferir e refutar os resultados)."""
from __future__ import annotations

import csv
import json
import re
import sqlite3
import time
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

from . import ipa

TABELAS = ["execucoes", "enunciados", "ouvidos", "decisoes", "acoes", "eventos", "lexico", "memorias", "glifos", "conhecimento"]


def _palavras_sig(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", (s or "").lower()) if len(w) > 2}


def metricas(db: sqlite3.Connection, civs: dict[str, list[str]]) -> dict:
    out: dict = {}
    en = db.execute("SELECT agente, civ, texto, aceito FROM enunciados").fetchall()
    out["falas_total"] = len(en)
    out["falas_aceitas"] = sum(1 for e in en if e[3])
    out["taxa_rejeicao"] = round(1 - out["falas_aceitas"] / len(en), 3) if en else None

    # Frequência de palavras por civilização (lei de Zipf, vocabulário)
    por_civ = {}
    for civ in civs:
        cont = Counter(w for a, c, t, ok in en if ok and c == civ for w in ipa.palavras(t))
        por_civ[civ] = {"palavras_distintas": len(cont), "ocorrencias": sum(cont.values()),
                        "mais_frequentes": cont.most_common(15)}
    out["vocabulario"] = por_civ

    # Convergência: quanto os léxicos privados de agentes da mesma civilização concordam
    lex = defaultdict(dict)
    for ag, forma, sig, conf in db.execute("SELECT agente, forma, significado, confianca FROM lexico"):
        if conf is not None and conf >= 0.5:
            lex[ag][forma] = sig
    conv = {}
    for civ, ags in civs.items():
        pares = []
        for a, b in combinations(ags, 2):
            fa, fb = set(lex[a]), set(lex[b])
            if not fa or not fb:
                continue
            comum = fa & fb
            concordam = sum(1 for f in comum if _palavras_sig(lex[a][f]) & _palavras_sig(lex[b][f]))
            pares.append({"par": f"{a}-{b}", "formas_em_comum": len(comum),
                          "jaccard": round(len(comum) / len(fa | fb), 3),
                          "mesmo_significado": concordam})
        conv[civ] = pares
    out["convergencia"] = conv

    # Entre civilizações: quantas palavras faladas são compartilhadas (deveria ser ~0 se isoladas)
    vocab = {c: {w for a, cc, t, ok in en if ok and cc == c for w in ipa.palavras(t)} for c in civs}
    entre = {}
    for a, b in combinations(civs, 2):
        u = vocab[a] | vocab[b]
        entre[f"{a}-{b}"] = round(len(vocab[a] & vocab[b]) / len(u), 3) if u else None
    out["sobreposicao_entre_civs"] = entre

    try:
        gl = db.execute("SELECT civ, parece_latina FROM glifos").fetchall()
        out["escrita"] = {"glifos": len(gl), "parecidos_com_latinas": sum(1 for g in gl if g[1]),
                          "por_civ": dict(Counter(g[0] for g in gl))}
    except sqlite3.OperationalError:
        out["escrita"] = {"glifos": 0}
    return out


def exportar(caminho_db: Path, destino: Path, civs: dict[str, list[str]]) -> Path:
    destino = destino / time.strftime("export_%Y%m%d_%H%M%S")
    destino.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(caminho_db)
    for t in TABELAS:
        try:
            cur = db.execute(f"SELECT * FROM {t}")
        except sqlite3.OperationalError:
            continue
        with open(destino / f"{t}.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow([d[0] for d in cur.description])
            w.writerows(cur.fetchall())
    (destino / "metricas.json").write_text(json.dumps(metricas(db, civs), ensure_ascii=False, indent=2), encoding="utf-8")
    db.close()
    return destino
