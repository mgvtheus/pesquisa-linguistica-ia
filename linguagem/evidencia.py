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

import re
import time
from collections import deque

from . import ipa

INICIAL = 0.3
TETO_SOZINHO = 0.6
TETO = 0.95
PISO = 0.05
SOBE = 0.1
DESCE = 0.07
INIBE = 0.05     # inibição lateral: concorrentes perdem isto quando uma forma dá certo
ENTENDI = 0.03   # aceno de "entendi" sem ação compatível: sinal fraco (pode ser só educação)
CONFUSO = 0.1    # cara de "não entendi": sinal forte de fracasso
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

    @staticmethod
    def _sig(s: str) -> set[str]:
        return {w for w in re.findall(r"[a-z]+", (s or "").lower()) if len(w) > 3}

    def _inibir(self, agente: str, texto: str):
        """Naming game: quando uma forma dá certo, as OUTRAS formas do agente para o mesmo significado enfraquecem."""
        lex = self.m.registro.lexico(agente)
        ws = set(ipa.palavras(texto))
        vencedoras = [l for l in lex if l["forma"] == texto or l["forma"] in ws]
        alvo = set().union(*(self._sig(l["significado"]) for l in vencedoras)) if vencedoras else set()
        if not alvo:
            return
        nomes = {l["forma"] for l in vencedoras}
        for l in lex:
            if l["forma"] not in nomes and self._sig(l["significado"]) & alvo:
                nova = max(PISO, l["confianca"] - INIBE)
                self.m.registro.lexico_atualizar(agente, l["forma"], l["significado"], round(nova, 3))

    def _adotar(self, ouvinte: str, texto: str, significado: str):
        """Quem entendeu pelo contexto guarda a forma do falante (se ainda não tem), com a confiança inicial."""
        if self.m.registro.lexico_confianca(ouvinte, texto) is None:
            self.m.registro.lexico_atualizar(ouvinte, texto, significado[:200], INICIAL)

    # ---------- falas e reações ----------
    def falou(self, falante: str, texto: str, intencao: str):
        self._intencoes[(falante, texto)] = (time.time(), intencao)

    def ouviu(self, ouvinte: str, falante: str, texto: str, apontando: str | None):
        if falante not in self.m.agentes or ouvinte == falante:
            return  # humano falando: não entra na conta
        intencao = self._intencoes.get((falante, texto), (0, ""))[1]
        self.pendentes.setdefault(ouvinte, []).append(
            {"t": time.time(), "falante": falante, "texto": texto, "apontado": apontando, "intencao": intencao})

    def julgar(self, ouvinte, inicio_turno: float, acao: dict, fala: str, reacao: str = ""):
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
            elif tipo in ("follow", "go_to") and alvo == p["falante"]:
                como = f"went to {p['falante']}"
            elif tipo in ("look", "point") and alvo == p["falante"]:
                como = f"only looked at {p['falante']} (attention, not understanding)"
            elif p["apontado"] and alvo and (alvo == p["apontado"] or alvo in p["apontado"] or p["apontado"] in alvo):
                if tipo in ("look", "point"):  # olhar para o apontado = atenção conjunta, ainda não entendimento
                    como = f"only looked at what was pointed at ({p['apontado']})"
                else:
                    como = f"acted on what was pointed at ({p['apontado']})"
            elif minhas & set(ipa.palavras(p["texto"])):
                como = "repeated the sound"
            # Só ação sobre o REFERENTE prova entendimento (entregar, agir no apontado). Ir até quem chamou vale meio.
            # Olhar e repetir mostram atenção, não compreensão: registrados, mas não mudam a confiança.
            neutro = como is not None and (como == "repeated the sound" or como.startswith("only looked"))
            contexto = como is not None and not neutro
            if como is None and reacao == "nod":
                como = "nodded (says they understood)"
            reagiu = como is not None
            if reacao == "confused":
                como, reagiu = "looked confused (did not understand)", False
            self.m.registro.db.execute(
                "INSERT INTO reacoes (t,falante,ouvinte,civ,texto,intencao,apontado,reagiu,como) VALUES (?,?,?,?,?,?,?,?,?)",
                (agora, p["falante"], ouvinte.nome, ouvinte.civ, p["texto"], p["intencao"], p["apontado"],
                 int(reagiu and contexto),  # métrica: só ação compatível com o referente (ou ir até quem chamou)
                 como or f"did something else ({tipo})"))
            self.m.registro.db.commit()
            if not self.m.controle:
                if reacao == "confused":
                    delta = -CONFUSO
                elif como and como.startswith("nodded"):
                    delta = ENTENDI
                elif neutro:
                    delta = 0.0
                elif como and como.startswith("went to"):
                    delta = SOBE / 2
                else:
                    delta = SOBE if reagiu else -DESCE
                self._ajustar(p["falante"], p["texto"], delta)
                if delta >= SOBE:
                    self._inibir(p["falante"], p["texto"])
                if contexto and reacao != "confused":
                    if p["apontado"]:
                        sig = f"something about {p['apontado']} (learned from {p['falante']} pointing)"
                    elif tipo == "give":
                        sig = f"{p['falante']} asking for something (I gave {acao.get('item')})"
                    else:
                        sig = f"{p['falante']} calling me / wanting me near"
                    self._adotar(ouvinte.nome, p["texto"], sig)
            if neutro:
                txt = f"/{p['texto']}/ → {ouvinte.nome} {como}; no sign they understood WHAT you meant"
            elif reagiu:
                txt = f"/{p['texto']}/ → {ouvinte.nome} {como}"
            elif reacao == "confused":
                txt = f"/{p['texto']}/ → {ouvinte.nome} looked confused: they did NOT understand"
            else:
                txt = f"/{p['texto']}/ → {ouvinte.nome} heard it but did not react to it ({tipo})"
            self.retorno.setdefault(p["falante"], deque(maxlen=5)).append(txt)
            falante = self.m.agentes.get(p["falante"])
            if falante:
                falante.diario(f"- *reação:* {txt}")

    def chamados(self, ouvinte: str) -> str:
        """Falas recentes em que alguém apontou PARA este agente: provavelmente querem algo dele."""
        agora = time.time()
        linhas = [f"- {p['falante']} pointed at you while saying /{p['texto']}/ ({int(agora - p['t'])}s ago)"
                  for p in self.pendentes.get(ouvinte, []) if p["apontado"] == ouvinte and agora - p["t"] < 120]
        return "\n".join(linhas[-3:])

    def teste(self, falante: str, ouvinte: str, texto: str, alvo: str, acerto: bool):
        """Jogo de referência: o teste de compreensão também ensina (como o guessing game de Steels)."""
        if self.m.controle:
            return
        self._ajustar(falante, texto, SOBE if acerto else -DESCE)
        if acerto:
            self._inibir(falante, texto)
            self._ajustar(ouvinte, texto, SOBE)
        else:
            self._ajustar(ouvinte, texto, -SOBE)
        # como no guessing game, no fim o falante "mostra" o referente: o ouvinte fica sabendo
        self._adotar(ouvinte, texto, f"{alvo} (shown by {falante})")

    def resumo(self, agente: str) -> str:
        r = self.retorno.get(agente)
        return "\n".join(f"- {x}" for x in r) if r else ""
