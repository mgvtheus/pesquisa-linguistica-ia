"""O mundo: conecta servidor, ponte, LLM e agentes; trata pausa e chat humano."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import time
from pathlib import Path

from . import filtro, ipa
from .agente import Agente
from .conhecimento import Conhecimento
from .escrita import Escrita
from .evidencia import Evidencia
from .experimento import Desafios, Experimento
from .llm import de_config
from .ponte import Ponte
from .rcon import RCON
from .registro import Registro


class Mundo:
    def __init__(self, cfg: dict, raiz: Path):
        self.cfg = cfg
        dados = raiz / cfg.get("pasta_dados", "dados")
        self.registro = Registro(dados / "mundo.sqlite")
        self.llm = de_config(cfg["provedores"], raiz / "dados")  # cota é do dia, não da rodada: contador único
        self.ponte = Ponte(cfg["ponte"]["url"], self._evento, self._ponte_voltou)
        s = cfg["servidor"]
        self.rcon = RCON(s["host"], s["rcon_porta"], s["rcon_senha"]) if s.get("rcon_senha") else None
        self.raio = cfg.get("raio_audicao", 24)
        self.intervalo = cfg.get("intervalo_segundos", 45)
        self.intervalo_minimo = cfg.get("intervalo_minimo_segundos", 15)
        self.operador = cfg.get("operador", "")
        self.reflexao_cada = cfg.get("reflexao_a_cada_turnos", 12)
        self.escrita_liberada = bool(cfg.get("escrita_liberada", False))
        rp = [Path(os.environ["APPDATA"]) / ".minecraft" / "resourcepacks"] if os.environ.get("APPDATA") else []
        if cfg.get("pasta_resourcepacks"):
            rp.append(Path(cfg["pasta_resourcepacks"]))
        self.escrita = Escrita(self.registro, dados, rp)
        self.raiz = raiz
        import random
        self.semente = int(cfg.get("semente", 42))
        self.rng = random.Random(self.semente)
        self.conhecimento = Conhecimento(self.registro, cfg.get("conhecimento", {}), self.semente)
        self.dados = dados
        self.execucao_id = None
        self.loop = None
        self.nao_pausado = asyncio.Event()
        self.nao_pausado.set()
        self.encerrar = asyncio.Event()
        self.agentes: dict[str, Agente] = {}
        self._vistos: dict[tuple, float] = {}
        self.gestos: dict[str, tuple[float, str]] = {}
        self._retorno: dict[tuple, dict] = {}
        self._tarefas: list = []
        self.dificuldade_atual = cfg.get("dificuldade", "easy")
        self.pular_noites = bool(cfg.get("pular_noites", False))
        # condição experimental: "experimental" (padrão) ou "controle" (sem filtro anti-língua e sem léxico privado)
        self.condicao = str(cfg.get("condicao", "experimental")).lower()
        self.controle = self.condicao == "controle"
        self.civs: dict[str, dict] = {c["nome"]: c for c in cfg["civilizacoes"]}
        self.experimento = Experimento(self)
        self.desafios = Desafios(self)
        self.evidencia = Evidencia(self)
        self.pausado_por_cota = False
        self._membros_iniciais()

    # ---------- membros (mudam com as gerações) ----------
    def _membros_iniciais(self):
        db = self.registro.db
        if not db.execute("SELECT COUNT(*) FROM membros").fetchone()[0]:  # senão: rodada retomada, usa o banco
            for civ in self.civs.values():
                for n in civ["agentes"]:
                    db.execute("INSERT OR IGNORE INTO membros (civ, nome, geracao, ativo, entrou) VALUES (?,?,?,?,?)",
                               (civ["nome"], n, 0, 1, time.time()))
            db.commit()
        self._cache_civ = self.todos_por_civ()

    def todos_por_civ_cache(self) -> dict[str, list[str]]:
        """Cópia em memória (o painel roda em outra thread e não deve tocar no banco do mundo)."""
        return self._cache_civ

    def grupo(self, civ: str) -> list[str]:
        return [r[0] for r in self.registro.db.execute(
            "SELECT nome FROM membros WHERE civ=? AND ativo=1 ORDER BY entrou", (civ,))]

    def todos_por_civ(self) -> dict[str, list[str]]:
        """Todos que já viveram em cada civilização (para as métricas)."""
        out: dict[str, list[str]] = {c: [] for c in self.civs}
        for civ, n in self.registro.db.execute("SELECT civ, nome FROM membros ORDER BY entrou"):
            out.setdefault(civ, []).append(n)
        return out

    def _novo_agente(self, nome: str, civ: str, novato: bool = False) -> Agente:
        a = Agente(nome, civ, [], self, novato=novato)
        a.diario(f"# Diário de {nome} (civilização {civ}{', novato' if novato else ''})\n\n"
                 f"Condição: {self.condicao} · semente {self.semente} · início {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
                 f"Sabe fazer: {', '.join(self.conhecimento.lista(nome)) or 'nada'}")
        return a

    async def adicionar_agente(self, civ: str, nome: str, geracao: int = 0, novato: bool = False, perto_de: str | None = None):
        s = self.cfg["servidor"]
        await self.ponte.criar(nome, s["host"], s["porta"], s.get("versao"))
        self.registro.db.execute("INSERT OR REPLACE INTO membros (civ, nome, geracao, ativo, entrou) VALUES (?,?,?,?,?)",
                                 (civ, nome, geracao, 1, time.time()))
        self.registro.db.commit()
        self._cache_civ = self.todos_por_civ()
        self.conhecimento.iniciar(nome, so_basico=novato)
        a = self._novo_agente(nome, civ, novato)
        self.agentes[nome] = a
        await asyncio.sleep(3)
        if perto_de:
            self.comando(f"tp {nome} {perto_de}")
            self.comando(f"execute as {nome} at @s run spawnpoint @s ~ ~ ~")
        self.registro.evento(nome, "nasceu", {"civ": civ, "geracao": geracao, "novato": novato})
        if self.loop and not self.encerrar.is_set():
            self._tarefas.append(asyncio.create_task(a.viver()))
        return a

    async def remover_agente(self, nome: str):
        self.registro.db.execute("UPDATE membros SET ativo=0, saiu=? WHERE nome=?", (time.time(), nome))
        self.registro.db.commit()
        a = self.agentes.pop(nome, None)
        for outro in self.agentes.values():  # desafio que dependia de quem saiu: cancelado
            if outro.desafio and outro.desafio.get("de") == nome:
                self.registro.db.execute("UPDATE desafios SET cumprido=-1, t_fim=? WHERE id=?", (time.time(), outro.desafio["id"]))
                outro.desafio = None
        if a and a.desafio:
            self.registro.db.execute("UPDATE desafios SET cumprido=-1, t_fim=? WHERE id=?", (time.time(), a.desafio["id"]))
        self.registro.db.commit()
        if a:
            a.diario(f"### {time.strftime('%H:%M:%S')} · SAIU DO MUNDO (substituído pela geração seguinte)")
            if a.tarefa:
                a.tarefa.cancel()
        try:
            await self.ponte.pedir("remover", agente=nome, timeout=15)
        except Exception as e:  # noqa: BLE001
            self.log(f"não consegui remover {nome} da ponte: {e}")
        self.registro.evento(nome, "saiu", {})

    def log(self, msg: str):
        print(time.strftime("%H:%M:%S"), msg, flush=True)

    def comando(self, cmd: str) -> str:
        if not self.rcon:
            return ""
        try:
            return self.rcon.comando(cmd)
        except Exception as e:  # noqa: BLE001
            self.log(f"RCON falhou ({cmd}): {e}")
            return ""

    def _cfg_publica(self) -> dict:
        """Configuração sem a senha RCON (vai para o banco e para as exportações)."""
        c = json.loads(json.dumps(self.cfg))
        c.get("servidor", {}).pop("rcon_senha", None)
        return c

    def hash_codigo(self) -> str:
        h = hashlib.sha256()
        for p in sorted(list((self.raiz / "linguagem").glob("*.py")) + [self.raiz / "bridge" / "ponte.js"]):
            if p.exists():
                h.update(p.name.encode()); h.update(p.read_bytes())
        return h.hexdigest()[:16]

    def viram_fabricar(self, autor, item: str, raio: float = 8):
        """Quem estava perto de quem fabricou algo aprende como se faz."""
        p = autor.ultima_pos
        if not p:
            return
        for a in self.agentes.values():
            if a is autor or not a.ultima_pos:
                continue
            q = a.ultima_pos
            d = ((p["x"] - q["x"]) ** 2 + (p["y"] - q["y"]) ** 2 + (p["z"] - q["z"]) ** 2) ** 0.5
            if d <= raio and self.conhecimento.aprender(a.nome, item, f"viu {autor.nome} fazer"):
                a.lembrar(f"I watched {autor.nome} make {item}; now I know how", 7, "aprendizado")
                self.registro.evento(a.nome, "aprendizado", {"item": item, "de": autor.nome})

    def posicionar(self, civ: dict, nomes: list[str]):
        """Põe os agentes da civilização em terra firme perto do centro (nunca na água) e fixa o renascimento."""
        if not self.rcon:
            return
        sp = civ.get("spawn") or {}
        x, z = sp.get("x", 0), sp.get("z", 0)
        tag = f"civ_{civ['nome']}"
        for n in nomes:
            self.comando(f"tag {n} add {tag}")
        if not nomes:
            return
        # acha terra firme para o PRIMEIRO e junta todo o grupo nele (nascem e renascem no mesmo lugar)
        for raio in (12, 32, 64, 128, 256):
            r = self.comando(f"spreadplayers {x} {z} 1 {raio} false {nomes[0]}")
            if r.lower().startswith("spread"):
                break
        for n in nomes[1:]:
            self.comando(f"tp {n} {nomes[0]}")
        self.comando(f"execute at {nomes[0]} run spawnpoint @a[tag={tag}] ~ ~ ~")

    def liberar_escrita(self, valor: bool = True):
        self.escrita_liberada = valor
        if valor:
            self.escrita.gerar_pack()
        self.registro.evento("mundo", "escrita", {"liberada": valor})
        self.log("✍  escrita " + ("LIBERADA" if valor else "bloqueada"))

    # ---------- pausa ----------
    def pausar(self):
        self.registro.evento("mundo", "pausa", {})
        self.nao_pausado.clear()
        self.comando("tick freeze")
        self.log("⏸  mundo PAUSADO")

    def continuar(self):
        self.registro.evento("mundo", "continua", {})
        self.comando("tick unfreeze")
        self.nao_pausado.set()
        self.log("▶  mundo CONTINUANDO")

    # ---------- eventos da ponte ----------
    async def _evento(self, ev: dict):
        tipo = ev.get("evento")
        ag = self.agentes.get(ev.get("agente"))
        if tipo == "chat":
            de, texto = ev["de"], ev["texto"]
            # comandos do operador (humano), uma vez só (todos os bots recebem o mesmo chat)
            if de == self.operador and texto.startswith("!"):
                chave = (de, texto, int(ev.get("t", 0) / 2000))
                if chave in self._vistos:
                    return
                self._vistos[chave] = time.time()
                c = texto[1:].strip().lower()
                if c in ("pausar", "pause", "p"):
                    self.pausar()
                elif c in ("continuar", "resume", "c"):
                    self.continuar()
                elif c in ("escrita", "liberar escrita"):
                    self.liberar_escrita(True)
                elif c in ("pacifico", "pacífico", "facil", "fácil", "normal", "dificil", "difícil"):
                    self.dificuldade({"pacifico": "peaceful", "pacífico": "peaceful", "facil": "easy", "fácil": "easy",
                                      "normal": "normal", "dificil": "hard", "difícil": "hard"}[c])
                elif c.startswith("nota "):
                    self.experimento.nota(texto[1:].strip()[5:].strip())
                    self.comando('tellraw ' + de + ' ' + json.dumps({"text": "(nota salva no diário de campo)", "color": "gray", "italic": True}))
                elif c in ("noites", "pular noites"):
                    self.pular_noites = not self.pular_noites
                    self.log("pular noites: " + ("sim" if self.pular_noites else "não"))
                return
            if not ag:
                return
            v = ipa.validar(texto)
            f = filtro.verificar(v.texto) if v.valido else None
            percebido = v.valido and f.permitido
            dist = ev.get("distancia")
            perto = dist is not None and dist <= self.raio
            self.registro.ouvido(ag.nome, de, texto, dist, percebido and perto)
            if de not in self.agentes:  # humano falando: dá um retorno só para ele
                chave = (de, texto)
                novo = chave not in self._retorno
                self._retorno.setdefault(chave, {"ouviram": set(), "motivo": None})
                r = self._retorno[chave]
                if not v.valido:
                    r["motivo"] = "não é IPA (" + (v.motivo or "") + (": " + "".join(v.invalidos) if v.invalidos else "") + ")"
                elif not f.permitido:
                    r["motivo"] = f"parece uma língua existente ({f.lingua})"
                elif perto:
                    r["ouviram"].add(ag.nome)
                if novo:
                    asyncio.get_running_loop().call_later(1.5, self._dar_retorno, chave)
            # Sons fora do IPA (ex.: português digitado) não existem neste mundo.
            if percebido and perto:
                g = self.gestos.get(de)
                apont = g[1] if g and time.time() - g[0] < 6 else None
                ag.ouvir(de, v.texto, dist, apont)
                self.evidencia.ouviu(ag.nome, de, v.texto, apont)
        elif ag and tipo == "perigo":
            ag.lembrar(f"Danger: a {ev.get('mob')} came close ({ev.get('distancia')}m)", 6, "evento")
            ag.acordar.set()
        elif ag and tipo in ("morte", "ferido", "expulso", "desconectado", "erro", "reconectado"):
            self.registro.evento(ag.nome, tipo, ev)
            if tipo == "morte":
                ag.lembrar("I died and woke up somewhere else. Everything I carried is gone.", 9, "evento")
                ag.diario(f"### {time.strftime('%H:%M:%S')} · MORREU" + (f" ({ev.get('motivo')})" if ev.get('motivo') else ""))
            elif tipo == "ferido":
                ag.lembrar(f"Something hurt me (health {ev.get('vida')})", 6, "evento")
                ag.acordar.set()
            else:
                self.log(f"[{ag.nome}] {tipo}: {ev}")

    def sem_cota(self):
        """Todas as cotas gratuitas acabaram: pausa o mundo (para não morrerem parados) até a cota voltar."""
        if self.pausado_por_cota or self.llm.tem_cota("rapida"):
            return
        self.pausado_por_cota = True
        self.pausar()
        self.registro.evento("mundo", "sem_cota", {})
        self.log("⏸  sem cota de IA: mundo pausado até a cota voltar")
        if self.operador:
            self.comando('tellraw ' + self.operador + ' ' + json.dumps(
                {"text": "(cota de IA acabou: mundo pausado até ela voltar)", "color": "gray", "italic": True}, ensure_ascii=False))

    async def _vigia_cota(self):
        while not self.encerrar.is_set():
            await asyncio.sleep(300)
            if self.pausado_por_cota and self.llm.tem_cota("rapida"):
                self.pausado_por_cota = False
                if self.cfg.get("retomar_quando_cota_voltar", True):
                    self.log("▶  a cota de IA voltou: continuando")
                    self.continuar()

    def vocabulario_estavel(self, civ: str, minimo_conf: float = 0.6) -> list[str]:
        """Formas que TODOS os membros ativos da civilização têm no léxico com confiança >= minimo_conf."""
        membros = [n for n in self.grupo(civ) if n in self.agentes]
        if len(membros) < 2:
            return []
        conjuntos = []
        for n in membros:
            conjuntos.append({l["forma"] for l in self.registro.lexico(n) if l["confianca"] >= minimo_conf})
        return sorted(set.intersection(*conjuntos))

    async def _vigia_escrita(self):
        """Libera a escrita sozinho quando alguma civilização tem um vocabulário falado estável."""
        cfg = self.cfg.get("escrita_automatica") or {}
        if not cfg.get("ativo", True) or self.controle:
            return
        minimo = int(cfg.get("palavras", 5))
        while not self.encerrar.is_set() and not self.escrita_liberada:
            await asyncio.sleep(300)
            for civ in self.civs:
                v = self.vocabulario_estavel(civ)
                if len(v) >= minimo:
                    self.log(f"✍  civilização {civ} tem {len(v)} sons compartilhados ({' '.join(v[:8])}): liberando a escrita")
                    self.registro.evento("mundo", "escrita_automatica", {"civ": civ, "formas": v})
                    self.liberar_escrita(True)
                    break

    def dificuldade(self, nivel: str):
        if nivel in ("peaceful", "easy", "normal", "hard"):
            self.dificuldade_atual = nivel
            self.comando(f"difficulty {nivel}")
            self.registro.evento("mundo", "dificuldade", {"nivel": nivel})
            self.log(f"dificuldade: {nivel}")

    async def _vigia_noite(self):
        """Se pular_noites estiver ligado, a noite vira dia logo que começa."""
        while not self.encerrar.is_set():
            await asyncio.sleep(20)
            if self.pular_noites and self.nao_pausado.is_set():
                r = self.comando("time query daytime")
                try:
                    t = int(r.strip().split()[-1])
                except (ValueError, IndexError):
                    continue
                if 12600 < t < 23400:
                    self.comando("time set day")

    def _dar_retorno(self, chave):
        """Mensagem cinza, só para o humano, dizendo quem ouviu o que ele falou."""
        r = self._retorno.pop(chave, None)
        if not r or not self.rcon:
            return
        de = chave[0]
        if r["motivo"]:
            txt = f"(ninguém entende isso como som: {r['motivo']})"
        elif r["ouviram"]:
            txt = "(ouviram: " + ", ".join(sorted(r["ouviram"])) + ")"
        else:
            txt = f"(nenhum agente a menos de {self.raio} blocos para ouvir)"
        self.comando('tellraw ' + de + ' ' + json.dumps({"text": txt, "color": "gray", "italic": True}, ensure_ascii=False))

    async def _ponte_voltou(self):
        """A ponte reiniciou: recria os bots e reposiciona."""
        s = self.cfg["servidor"]
        self.log("ponte de volta; recriando os bots")
        for nome in list(self.agentes):
            try:
                await self.ponte.criar(nome, s["host"], s["porta"], s.get("versao"))
            except Exception as e:  # noqa: BLE001
                self.log(f"não consegui recriar {nome}: {e}")
            await asyncio.sleep(1)

    # ---------- ciclo ----------
    async def iniciar(self):
        s = self.cfg["servidor"]
        await self.ponte.conectar()
        if self.rcon:
            self.comando("gamerule doImmediateRespawn true")
        for civ in self.civs.values():
            nomes = self.grupo(civ["nome"])
            novatos = {r[0] for r in self.registro.db.execute("SELECT nome FROM membros WHERE civ=? AND geracao>0", (civ["nome"],))}
            for nome in nomes:
                await self.ponte.criar(nome, s["host"], s["porta"], s.get("versao"))
                self.conhecimento.iniciar(nome, so_basico=nome in novatos)
                self.agentes[nome] = self._novo_agente(nome, civ["nome"], nome in novatos)
                self.log(f"agente {nome} ({civ['nome']}) entrou no mundo")
                await asyncio.sleep(1)
            self.posicionar(civ, nomes)

    async def rodar(self, duracao_min: float | None = None, painel: bool = True):
        self.loop = asyncio.get_running_loop()
        cur = self.registro.db.execute("INSERT INTO execucoes (inicio, config, codigo) VALUES (?,?,?)",
                                       (time.time(), json.dumps(self._cfg_publica(), ensure_ascii=False), self.hash_codigo()))
        self.registro.db.commit()
        self.execucao_id = cur.lastrowid
        if painel:
            from .painel import iniciar_painel
            porta = self.cfg.get("painel_porta", 8770)
            iniciar_painel(self, porta)
            self.log(f"painel em http://127.0.0.1:{porta}")
            if self.cfg.get("acesso_celular", True):
                from .tunel import Tunel
                self.tunel = Tunel(self.raiz, self.dados, porta, self.log)
                self.tunel.iniciar()
        await self.iniciar()
        self.dificuldade(self.dificuldade_atual)
        asyncio.create_task(self._vigia_noite())
        asyncio.create_task(self._vigia_cota())
        asyncio.create_task(self._vigia_escrita())
        self.log(f"condição: {self.condicao} · semente {self.semente} · dados em {self.dados}")
        self.log("LLM:\n" + self.llm.resumo())
        self._tarefas = [asyncio.create_task(a.viver()) for a in self.agentes.values()]
        for a, t in zip(self.agentes.values(), self._tarefas):
            a.tarefa = t
        for f in (self.experimento.ciclo_compreensao, self.experimento.ciclo_geracoes, self.desafios.ciclo):
            self._tarefas.append(asyncio.create_task(f()))
        tarefas = self._tarefas
        try:
            try:
                await asyncio.wait_for(self.encerrar.wait(), timeout=duracao_min * 60 if duracao_min else None)
            except asyncio.TimeoutError:
                pass
        finally:
            self.encerrar.set()
            for t in tarefas:
                t.cancel()
            await asyncio.gather(*tarefas, return_exceptions=True)
            self.registro.db.execute("UPDATE execucoes SET fim=? WHERE id=?", (time.time(), self.execucao_id))
            self.registro.db.commit()
            if getattr(self, "tunel", None):
                self.tunel.parar()
            await self.ponte.fechar()
            await self.llm.fechar()
            self.log("LLM (uso de hoje):\n" + self.llm.resumo())
