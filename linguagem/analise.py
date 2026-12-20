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

from . import filtro, ipa

TABELAS = ["execucoes", "enunciados", "ouvidos", "decisoes", "acoes", "eventos", "lexico", "memorias", "glifos", "conhecimento",
           "compreensao", "membros", "desafios", "diario_campo", "reacoes"]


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

    out.update(resumo_rodada(db, civs))
    try:
        gl = db.execute("SELECT civ, parece_latina FROM glifos").fetchall()
        out["escrita"] = {"glifos": len(gl), "parecidos_com_latinas": sum(1 for g in gl if g[1]),
                          "por_civ": dict(Counter(g[0] for g in gl))}
    except sqlite3.OperationalError:
        out["escrita"] = {"glifos": 0}
    return out


def _q(db, sql, args=()):
    try:
        return db.execute(sql, args).fetchall()
    except sqlite3.OperationalError:
        return []


def civs_do_banco(db) -> dict[str, list[str]]:
    """Quem viveu em cada civilização (tabela membros; senão, a config da última execução)."""
    out: dict[str, list[str]] = {}
    for civ, n in _q(db, "SELECT civ, nome FROM membros ORDER BY entrou"):
        out.setdefault(civ, []).append(n)
    if not out:
        r = _q(db, "SELECT config FROM execucoes ORDER BY id DESC LIMIT 1")
        if r:
            for c in json.loads(r[0][0]).get("civilizacoes", []):
                out[c["nome"]] = c["agentes"]
    return out


def resumo_rodada(db, civs: dict[str, list[str]]) -> dict:
    """Números comparáveis entre rodadas e condições (os mesmos para experimental e controle)."""
    out: dict = {}
    # 1. teste de compreensão (acaso = 20%)
    comp = {}
    for tipo in ("mesma_civ", "outra_civ"):
        r = _q(db, "SELECT COUNT(*), SUM(acerto) FROM compreensao WHERE tipo=?", (tipo,))
        n, ac = (r[0] if r else (0, 0))
        comp[tipo] = {"testes": n or 0, "acertos": ac or 0, "taxa": round((ac or 0) / n, 3) if n else None}
    out["compreensao"] = comp
    # 2. quanto se parece com língua existente (recalculado com o filtro, nas falas que chegaram ao chat)
    falas = [t for (t,) in _q(db, "SELECT texto FROM enunciados WHERE aceito=1")]
    parecidas = sum(1 for t in falas if not filtro.verificar(t).permitido)
    out["lingua_existente"] = {"falas": len(falas), "parecidas": parecidas,
                               "taxa": round(parecidas / len(falas), 3) if falas else None}
    # 3. vocabulário compartilhado: das palavras usadas 3+ vezes, quantas foram usadas por 2+ membros da mesma civ
    en = _q(db, "SELECT agente, civ, texto FROM enunciados WHERE aceito=1")
    compart = {}
    for civ in civs:
        usos: dict[str, Counter] = defaultdict(Counter)
        for a, c, t in en:
            if c == civ:
                for w in ipa.palavras(t):
                    usos[w][a] += 1
        freq = [w for w, cnt in usos.items() if sum(cnt.values()) >= 3]
        comuns = [w for w in freq if len(usos[w]) >= 2]
        compart[civ] = {"palavras_frequentes": len(freq), "usadas_por_2_ou_mais": len(comuns),
                        "taxa": round(len(comuns) / len(freq), 3) if freq else None}
    out["vocabulario_compartilhado"] = compart
    # 3b. reação compatível de quem ouviu (deu o item, foi até, agiu no apontado, repetiu o som)
    reac = {}
    for civ in civs:
        r = _q(db, "SELECT COUNT(*), SUM(reagiu) FROM reacoes WHERE civ=?", (civ,))
        n, ok = r[0] if r else (0, 0)
        reac[civ] = {"falas_ouvidas": n or 0, "reacoes_compativeis": ok or 0, "taxa": round((ok or 0) / n, 3) if n else None}
    out["reacoes"] = reac
    # 4. desafios de comunicação
    d = _q(db, "SELECT COUNT(*), SUM(cumprido>0), SUM(cumprido=2) FROM desafios")
    n, c, e = d[0] if d else (0, 0, 0)
    out["desafios"] = {"criados": n or 0, "cumpridos": c or 0, "quantidade_exata": e or 0}
    # 5. tecnologia, gerações, mortes
    out["descobertas"] = len(_q(db, "SELECT 1 FROM eventos WHERE tipo='descoberta'"))
    out["aprendizados_sociais"] = len(_q(db, "SELECT 1 FROM eventos WHERE tipo='aprendizado'"))
    g = _q(db, "SELECT MAX(geracao) FROM membros")
    out["geracoes"] = (g[0][0] or 0) if g else 0
    out["novatos"] = len(_q(db, "SELECT 1 FROM membros WHERE geracao>0"))
    out["mortes"] = len(_q(db, "SELECT 1 FROM eventos WHERE tipo='morte'"))
    out["decisoes"] = len(_q(db, "SELECT 1 FROM decisoes"))
    t = _q(db, "SELECT MIN(t), MAX(t) FROM decisoes")
    out["horas_ativas"] = round((t[0][1] - t[0][0]) / 3600, 2) if t and t[0][0] else 0
    return out


def comparar(pasta_dados: Path) -> tuple[Path, list[dict]]:
    """Junta todas as rodadas (dados/*/mundo.sqlite) numa tabela CSV, uma linha por rodada."""
    bancos = sorted(set(pasta_dados.glob("*/mundo.sqlite")) | set(pasta_dados.glob("mundo.sqlite")))
    linhas = []
    for b in bancos:
        db = sqlite3.connect(f"file:{b}?mode=ro", uri=True)
        try:
            r = _q(db, "SELECT config, codigo FROM execucoes ORDER BY id DESC LIMIT 1")
            cfg = json.loads(r[0][0]) if r else {}
            civs = civs_do_banco(db)
            m = resumo_rodada(db, civs)
        finally:
            db.close()
        vc = [v["taxa"] for v in m["vocabulario_compartilhado"].values() if v["taxa"] is not None]
        linhas.append({
            "rodada": b.parent.name, "condicao": cfg.get("condicao", "experimental") if cfg else "?", "semente": cfg.get("semente"),
            "codigo": r[0][1] if r else "", "horas_ativas": m["horas_ativas"], "decisoes": m["decisoes"],
            "compreensao_mesma_civ": m["compreensao"]["mesma_civ"]["taxa"], "testes_mesma_civ": m["compreensao"]["mesma_civ"]["testes"],
            "compreensao_outra_civ": m["compreensao"]["outra_civ"]["taxa"], "testes_outra_civ": m["compreensao"]["outra_civ"]["testes"],
            "taxa_lingua_existente": m["lingua_existente"]["taxa"],
            "vocabulario_compartilhado": round(sum(vc) / len(vc), 3) if vc else None,
            "reacao_compativel": (lambda v: round(sum(v) / len(v), 3) if v else None)(
                [x["taxa"] for x in m["reacoes"].values() if x["taxa"] is not None]),
            "desafios": m["desafios"]["criados"], "desafios_cumpridos": m["desafios"]["cumpridos"],
            "desafios_exatos": m["desafios"]["quantidade_exata"], "descobertas": m["descobertas"],
            "aprendizados_sociais": m["aprendizados_sociais"], "geracoes": m["geracoes"], "novatos": m["novatos"], "mortes": m["mortes"]})
    destino = pasta_dados / "comparacao.csv"
    if linhas:
        with open(destino, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(linhas[0]))
            w.writeheader()
            w.writerows(linhas)
    return destino, linhas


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
