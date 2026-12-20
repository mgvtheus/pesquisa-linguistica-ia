"""Instrumentos do experimento: teste de compreensão, gerações, desafios e diário de campo.

Tudo é registrado no banco da rodada para análise posterior.
"""
from __future__ import annotations

import asyncio
import json
import re
import time

from .llm import SemCota, extrair_json

# Referentes concretos usados no teste de compreensão (categoria -> palavras que a indicam na intenção do falante)
REFERENTES = {
    "tree/wood": ["wood", "log", "tree", "timber", "plank"],
    "water": ["water", "river", "lake", "sea"],
    "stone": ["stone", "rock", "cobble"],
    "pig": ["pig"], "cow": ["cow"], "sheep": ["sheep", "wool"], "chicken": ["chicken"],
    "food": ["food", "eat", "hungry", "meat", "berry", "berries", "apple", "bread"],
    "danger/monster": ["danger", "monster", "creeper", "zombie", "skeleton", "spider", "hostile", "careful", "run"],
    "give/request": ["give", "want", "need", "request", "trade", "share"],
    "greeting": ["hello", "greet", "greeting", "hi", "acknowledge"],
    "yes/agree": ["yes", "agree", "ok", "good"],
    "no/refuse": ["no", "refuse", "bad", "stop"],
    "come/follow": ["come", "follow", "here", "this way"],
    "crafting table": ["crafting", "table", "workbench"],
    "night/sleep": ["night", "sleep", "dark", "bed"],
    "tool": ["pickaxe", "axe", "tool", "sword", "shovel"],
}


def categoria(intencao: str) -> str | None:
    t = (intencao or "").lower()
    melhor, pos = None, 10**9
    for cat, chaves in REFERENTES.items():
        for k in chaves:
            m = re.search(r"\b" + re.escape(k) + r"\b", t)
            if m and m.start() < pos:
                melhor, pos = cat, m.start()
    return melhor


class Experimento:
    def __init__(self, mundo):
        self.m = mundo
        self.cfg = mundo.cfg
        db = mundo.registro.db
        db.executescript("""
        CREATE TABLE IF NOT EXISTS compreensao (
          id INTEGER PRIMARY KEY, t REAL, tipo TEXT, falante TEXT, ouvinte TEXT, civ_falante TEXT, civ_ouvinte TEXT,
          palavra TEXT, alvo TEXT, opcoes TEXT, escolha TEXT, acerto INTEGER, resposta TEXT);
        CREATE TABLE IF NOT EXISTS membros (
          civ TEXT, nome TEXT PRIMARY KEY, geracao INTEGER, ativo INTEGER, entrou REAL, saiu REAL);
        CREATE TABLE IF NOT EXISTS desafios (
          id INTEGER PRIMARY KEY, t REAL, civ TEXT, quem_precisa TEXT, quem_tem TEXT, item TEXT, quantidade INTEGER,
          texto TEXT, cumprido INTEGER DEFAULT 0, t_fim REAL);
        CREATE TABLE IF NOT EXISTS diario_campo (id INTEGER PRIMARY KEY, t REAL, texto TEXT);
        """)
        db.commit()

    # ---------- diário de campo (anotações do pesquisador) ----------
    def nota(self, texto: str):
        self.m.registro.db.execute("INSERT INTO diario_campo (t, texto) VALUES (?, ?)", (time.time(), texto[:4000]))
        self.m.registro.db.commit()

    def notas(self, limite=200):
        return [dict(t=r[0], texto=r[1]) for r in
                self.m.registro.db.execute("SELECT t, texto FROM diario_campo ORDER BY id DESC LIMIT ?", (limite,))]

    # ---------- teste de compreensão ----------
    async def ciclo_compreensao(self):
        minutos = float(self.cfg.get("teste_compreensao_minutos", 10) or 0)
        if not minutos:
            return
        while not self.m.encerrar.is_set():
            await asyncio.sleep(minutos * 60)
            await self.m.nao_pausado.wait()
            for tipo in ("mesma_civ", "outra_civ"):
                try:
                    await self.testar(tipo)
                except SemCota:
                    pass
                except Exception as e:  # noqa: BLE001
                    self.m.log(f"[teste de compreensão] erro: {e}")

    async def testar(self, tipo: str):
        """Pega uma fala recente com intenção concreta e pergunta a outro agente o que ela quer dizer."""
        db = self.m.registro.db
        rows = db.execute("SELECT agente, civ, texto, intencao FROM enunciados WHERE aceito=1 "
                          "ORDER BY id DESC LIMIT 200").fetchall()
        candidatos = [(a, c, t, categoria(i)) for a, c, t, i in rows if a in self.m.agentes and categoria(i)]
        if not candidatos:
            return
        falante, civ_f, palavra, alvo = self.m.rng.choice(candidatos[:60])
        if tipo == "mesma_civ":
            ouvintes = [n for n in self.m.grupo(civ_f) if n != falante and n in self.m.agentes]
        else:
            ouvintes = [n for n, a in self.m.agentes.items() if a.civ != civ_f]
        if not ouvintes:
            return
        ouvinte = self.m.agentes[self.m.rng.choice(ouvintes)]
        outras = [c for c in REFERENTES if c != alvo]
        opcoes = self.m.rng.sample(outras, 4) + [alvo]
        self.m.rng.shuffle(opcoes)
        lex = "" if self.m.controle else "\n".join(
            f"- /{l['forma']}/ = {l['significado']}" for l in self.m.registro.lexico(ouvinte.nome)[:40])
        mems = "\n".join(ouvinte.recuperar(palavra, k=10))
        prompt = (f"You are {ouvinte.nome}. Someone makes the sounds /{palavra}/ and looks at you.\n"
                  + (f"Your private lexicon:\n{lex or '- (empty)'}\n" if not self.m.controle else "")
                  + f"Relevant memories:\n{mems or '- (none)'}\n\n"
                  f"Which of these do you think /{palavra}/ refers to? Options: {', '.join(opcoes)}.\n"
                  'If you have no idea, still pick your best guess. Answer ONLY JSON: {"choice": "<one option exactly>", "why": "short"}')
        texto, _ = await self.m.llm.completar([{"role": "user", "content": prompt}], nivel="rapida", max_tokens=200)
        d = extrair_json(texto)
        escolha = str(d.get("choice", "")).strip()
        acerto = int(escolha == alvo)
        db.execute("INSERT INTO compreensao (t,tipo,falante,ouvinte,civ_falante,civ_ouvinte,palavra,alvo,opcoes,escolha,acerto,resposta) "
                   "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                   (time.time(), tipo, falante, ouvinte.nome, civ_f, ouvinte.civ, palavra, alvo,
                    json.dumps(opcoes), escolha, acerto, texto[:500]))
        db.commit()
        if tipo == "mesma_civ":
            self.m.evidencia.teste(falante, ouvinte.nome, palavra, alvo, bool(acerto))
            ouvinte.lembrar(f"When {falante} said /{palavra}/, I guessed {escolha or 'nothing'}; they showed me it meant {alvo}.",
                            7, "aprendizado")
            ouvinte.diario(f"### {time.strftime('%H:%M:%S')} · JOGO DE REFERÊNCIA: /{palavra}/ de {falante} — "
                           f"chutou {escolha or '?'}, era {alvo} ({'acertou' if acerto else 'errou'})")
        self.m.log(f"[teste] {tipo}: /{palavra}/ de {falante} (= {alvo}) → {ouvinte.nome} escolheu {escolha} "
                   f"{'✓' if acerto else '✗'} (acaso: 20%)")

    # ---------- gerações ----------
    async def ciclo_geracoes(self):
        g = self.cfg.get("geracoes") or {}
        minutos = float(g.get("a_cada_minutos", 0) or 0)
        if not g.get("ativo") or not minutos:
            return
        while not self.m.encerrar.is_set():
            await asyncio.sleep(minutos * 60)
            await self.m.nao_pausado.wait()
            for civ in self.m.civs:
                try:
                    await self.substituir_mais_velho(civ)
                except Exception as e:  # noqa: BLE001
                    self.m.log(f"[gerações] erro: {e}")

    async def substituir_mais_velho(self, civ: str):
        db = self.m.registro.db
        r = db.execute("SELECT nome, geracao FROM membros WHERE civ=? AND ativo=1 ORDER BY entrou LIMIT 1", (civ,)).fetchone()
        if not r:
            return
        velho, ger = r
        n = db.execute("SELECT COUNT(*) FROM membros WHERE civ=?", (civ,)).fetchone()[0] + 1
        prefixo = re.sub(r"\d+$", "", velho)
        novo = f"{prefixo}{n}"
        await self.m.adicionar_agente(civ, novo, geracao=ger + 1, novato=True, perto_de=velho)
        await self.m.remover_agente(velho)
        self.m.log(f"[gerações] {velho} saiu; {novo} nasceu na civilização {civ}")


class Desafios:
    """Necessidades que só se resolvem pedindo algo (com quantidade) a outro membro do grupo."""
    ITENS = ["oak_log", "cobblestone", "apple", "wheat_seeds", "stick", "dirt", "sand"]

    def __init__(self, mundo):
        self.m = mundo

    async def ciclo(self):
        d = self.m.cfg.get("desafios") or {}
        minutos = float(d.get("a_cada_minutos", 0) or 0)
        if not d.get("ativo") or not minutos:
            return
        while not self.m.encerrar.is_set():
            await asyncio.sleep(minutos * 60)
            await self.m.nao_pausado.wait()
            self.expirar(float(d.get("prazo_minutos", 20) or 0))
            for civ in self.m.civs:
                try:
                    self.criar(civ)
                except Exception as e:  # noqa: BLE001
                    self.m.log(f"[desafios] erro: {e}")

    def expirar(self, prazo_min: float):
        """Desafio não cumprido no prazo é encerrado (cumprido=-2), para não travar os próximos."""
        if not prazo_min:
            return
        for ag in self.m.agentes.values():
            if ag.desafio and time.time() - ag.desafio.get("t", time.time()) > prazo_min * 60:
                self.m.registro.db.execute("UPDATE desafios SET cumprido=-2, t_fim=? WHERE id=?", (time.time(), ag.desafio["id"]))
                self.m.registro.db.commit()
                ag.diario(f"### {time.strftime('%H:%M:%S')} · desafio expirou sem ser cumprido ({ag.desafio['qtd']} {ag.desafio['item']})")
                ag.desafio = None

    def criar(self, civ: str):
        membros = [n for n in self.m.grupo(civ) if n in self.m.agentes and not self.m.agentes[n].desafio]
        if len(membros) < 2:
            return
        precisa, tem = self.m.rng.sample(membros, 2)
        item = self.m.rng.choice(self.ITENS)
        qtd = self.m.rng.randint(2, 5)
        self.m.comando(f"give {tem} {item} {qtd}")
        texto = (f"you need {qtd} {item} for something important, but you cannot gather them yourself right now. "
                 f"{tem} has them. Ask {tem} for exactly {qtd} using sounds and gestures (they do not know what you need), "
                 f"until {tem} gives them to you.")
        cur = self.m.registro.db.execute(
            "INSERT INTO desafios (t,civ,quem_precisa,quem_tem,item,quantidade,texto) VALUES (?,?,?,?,?,?,?)",
            (time.time(), civ, precisa, tem, item, qtd, texto))
        self.m.registro.db.commit()
        self.m.agentes[precisa].desafio = {"id": cur.lastrowid, "item": item, "qtd": qtd, "de": tem, "texto": texto, "t": time.time()}
        self.m.agentes[tem].lembrar(f"I suddenly have {qtd} {item}.", 6, "evento")
        self.m.log(f"[desafio] {precisa} precisa de {qtd} {item} de {tem}")

    async def conferir_entrega(self, doador: str, receptor: str, item: str, qtd_dada: int):
        ag = self.m.agentes.get(receptor)
        if not ag or not ag.desafio or ag.desafio["de"] != doador:
            return
        alvo = ag.desafio["item"]
        if not (item == alvo or alvo.endswith(item) or item.endswith(alvo.split("_")[-1])):
            return
        ag.desafio.setdefault("recebido", 0)
        ag.desafio["recebido"] += int(qtd_dada or 1)
        if ag.desafio["recebido"] >= ag.desafio["qtd"]:
            exato = ag.desafio["recebido"] == ag.desafio["qtd"]
            self.m.registro.db.execute("UPDATE desafios SET cumprido=?, t_fim=? WHERE id=?",
                                       (2 if exato else 1, time.time(), ag.desafio["id"]))
            self.m.registro.db.commit()
            for nome in (receptor, doador):
                self.m.comando(f"give {nome} bread 3")  # recompensa
                self.m.agentes[nome].lembrar(f"{receptor} got what they needed from {doador}; we both received bread.", 8, "evento")
            ag.diario(f"### {time.strftime('%H:%M:%S')} · DESAFIO CUMPRIDO: recebeu {ag.desafio['recebido']} {alvo} de {doador}")
            self.m.log(f"[desafio] cumprido: {doador} → {receptor} ({ag.desafio['recebido']}/{ag.desafio['qtd']} {alvo})")
            ag.desafio = None
