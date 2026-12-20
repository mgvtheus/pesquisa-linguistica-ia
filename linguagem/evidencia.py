"""Confiança no léxico calculada pelo mundo, a partir da reação de quem ouviu.

O agente propõe o que acha que um som significa, mas não escolhe a própria confiança:
  * palavra nova começa em 0,3;
  * sobe quando quem ouviu reage de forma compatível (entrega algo a quem falou, vai até ele
    ou até o que foi apontado, age sobre o que foi apontado, ou repete o som);
  * cai quando quem ouviu não reage assim no turno seguinte;
  * não muda se ninguém estava perto para ouvir;
  * não passa de 0,6 enquanto nenhum outro agente usou a mesma forma.
Tudo vai para a tabela `reacoes`, que também serve de métrica (inclusive na condição controle).
"""
from __future__ import annotations

import time
from collections import deque

from . import ipa

INICIAL = 0.3
TETO_SOZINHO = 0.6
TETO = 0.95
PISO = 0.05
SOBE = 0.1
DESCE = 0.07
VALIDADE = 180  # s: depois disso, a fala ouvida não é mais julgada


class Evidencia:
    def __init__(self, mundo):
        self.m = mundo
        db = mundo.registro.db
        db.executescript("""
        CREATE TABLE IF NOT EXISTS reacoes (
          id INTEGER PRIMARY KEY, t REAL, falante TEXT, ouvinte TEXT, civ TEXT, texto TEXT, intencao TEXT,
          apontado TEXT, reagiu INTEGER, como TEXT);
        """)
        db.commit()
        self.pendentes: dict[str, list[dict]] = {}
        self.retorno: dict[str, deque] = {}
        self._intencoes: dict[tuple, tuple[float, str]] = {}

    # ---------- confiança ----------
    def outro_usou(self, agente: str, forma: str) -> bool:
        r = self.m.registro.db.execute(
            "SELECT 1 FROM enunciados WHERE aceito=1 AND agente<>? AND (' ' || texto || ' ') LIKE ? LIMIT 1",
            (agente, f"% {forma} %")).fetchone()
        return bool(r)

    def teto(self, agente: str, forma: str) -> float:
        return TETO if self.outro_usou(agente, forma) else TETO_SOZINHO

    def confianca_para(self, agente: str, forma: str) -> float:
        """Confiança a gravar quando o agente (re)propõe um significado: a atual, ou 0,3 se é nova."""
        atual = self.m.registro.lexico_confianca(agente, forma)
        return min(atual if atual is not None else INICIAL, self.teto(agente, forma))

    def _ajustar(self, agente: str, texto: str, delta: float):
        ws = set(ipa.palavras(texto))
        for l in self.m.registro.lexico(agente):
            f = l["forma"]
            if f == texto or f in ws:
                nova = max(PISO, min(l["confianca"] + delta, self.teto(agente, f)))
                self.m.registro.lexico_atualizar(agente, f, l["significado"], round(nova, 3))

    # ---------- falas e reações ----------
    def falou(self, falante: str, texto: str, intencao: str):
        self._intencoes[(falante, texto)] = (time.time(), intencao)

    def ouviu(self, ouvinte: str, falante: str, texto: str, apontando: str | None):
        if falante not in self.m.agentes or ouvinte == falante:
            return  # humano falando: não entra na conta
        intencao = self._intencoes.get((falante, texto), (0, ""))[1]
        self.pendentes.setdefault(ouvinte, []).append(
            {"t": time.time(), "falante": falante, "texto": texto, "apontado": apontando, "intencao": intencao})

    def julgar(self, ouvinte, inicio_turno: float, acao: dict, fala: str):
        """Chamado no fim do turno de quem ouviu: a ação e a fala dele combinam com o que ouviu?"""
        lista = self.pendentes.get(ouvinte.nome) or []
        agora = time.time()
        restantes, julgar = [], []
        for p in lista:
            if agora - p["t"] > VALIDADE:
                continue
            (julgar if p["t"] < inicio_turno else restantes).append(p)
        self.pendentes[ouvinte.nome] = restantes
        tipo = str(acao.get("type", ""))
        alvo = str(acao.get("target") or acao.get("block") or acao.get("item") or "")
        minhas = set(ipa.palavras(fala)) if fala else set()
        vistos = set()
        for p in julgar:
            chave = (p["falante"], p["texto"])
            if chave in vistos:
                continue
            vistos.add(chave)
            como = None
            if tipo == "give" and alvo == p["falante"]:
                como = f"gave {acao.get('item')} to {p['falante']}"
            elif tipo in ("follow", "go_to", "look", "point") and alvo == p["falante"]:
                como = f"turned to / went to {p['falante']}"
            elif p["apontado"] and alvo and (alvo == p["apontado"] or alvo in p["apontado"] or p["apontado"] in alvo):
                como = f"acted on what was pointed at ({p['apontado']})"
            elif minhas & set(ipa.palavras(p["texto"])):
                como = "repeated the sound"
            reagiu = como is not None
            self.m.registro.db.execute(
                "INSERT INTO reacoes (t,falante,ouvinte,civ,texto,intencao,apontado,reagiu,como) VALUES (?,?,?,?,?,?,?,?,?)",
                (agora, p["falante"], ouvinte.nome, ouvinte.civ, p["texto"], p["intencao"], p["apontado"], int(reagiu),
                 como or f"did something else ({tipo})"))
            self.m.registro.db.commit()
            if not self.m.controle:
                self._ajustar(p["falante"], p["texto"], SOBE if reagiu else -DESCE)
                if como == "repeated the sound":
                    self._ajustar(ouvinte.nome, p["texto"], SOBE / 2)
            txt = (f"/{p['texto']}/ → {ouvinte.nome} {como}" if reagiu
                   else f"/{p['texto']}/ → {ouvinte.nome} heard it but did not react to it ({tipo})")
            self.retorno.setdefault(p["falante"], deque(maxlen=5)).append(txt)
            falante = self.m.agentes.get(p["falante"])
            if falante:
                falante.diario(f"- *reação:* {txt}")

    def resumo(self, agente: str) -> str:
        r = self.retorno.get(agente)
        return "\n".join(f"- {x}" for x in r) if r else ""
