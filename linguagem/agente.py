"""Um agente: percebe, lembra, decide (via LLM), fala em IPA e age.

Fase 0/1: memória simples (recência + importância + palavras em comum) e
léxico privado. A recuperação por embeddings e a reflexão completa vêm na fase 1.
"""
from __future__ import annotations

import asyncio
import json
import math
import re
import time
from collections import deque
from dataclasses import dataclass, field

from . import filtro, ipa
from .conhecimento import canon, concretos
from .llm import SemCota, extrair_json

ACOES_DOC = """Available actions (pick exactly one per turn, as JSON in "action"):
- {"type":"wait","seconds":5}
- {"type":"explore","direction":"north|east|south|west|null","distance":20}
- {"type":"go_to","target":"<player name or mob>"} or {"type":"go_to","x":0,"y":64,"z":0}
- {"type":"follow","target":"<player name>"}
- {"type":"look","target":"<player name>"} / {"type":"look","block":"<block name>"}
- {"type":"point","target":"<player name>"} / {"type":"point","block":"<block name>"}   (look + move arm: a pointing gesture others can see)
- {"type":"gesture","gesture":"jump|crouch|wave|shake_head|nod"}
- {"type":"collect","block":"<block name, or 'log' for any wood>","amount":3}
- {"type":"give","target":"<player name>","item":"<item name>","amount":1}
- {"type":"drop","item":"<item name>","amount":1}
- {"type":"pick_up_items"}
- {"type":"craft","item":"<item name>","amount":1}   (only things you know how to make; see the list below)
- {"type":"experiment"}   (tinker with the materials you carry, near a crafting table if you have one: you may discover how to make something new)
- {"type":"place","item":"<block item name>"}
- {"type":"eat"}
- {"type":"equip","item":"<item name>"}
- {"type":"attack","target":"<mob or player>"}
- {"type":"stop"}"""

ACOES_ESCRITA = """Writing (your people can now make marks that last):
- {"type":"invent_glyph","bitmap":["8 rows","of 8 chars","'#'=ink","'.'=empty",...],"meaning":"private note of what it stands for"}
    Invent a NEW written symbol of your own design. Never copy letters, digits or symbols of any existing script.
    It may stand for a thing, an idea, a sound, a syllable: your choice. The world names it G<number>.
- {"type":"write_sign","glyphs":["G1","G4","_","G2"]}   ("_" = space; needs a sign item: craft "oak_sign" from planks and a stick)
    Places a sign at your feet with those symbols. Others can read it even when you are gone."""

# nomes em inglês (pensamento do agente) -> ações da ponte
_MAPA = {"wait": "esperar", "explore": "explorar", "go_to": "ir_para", "follow": "seguir", "look": "olhar",
         "point": "apontar", "gesture": "gesto", "collect": "coletar", "give": "dar", "drop": "largar",
         "pick_up_items": "pegar_itens", "craft": "craftar", "place": "colocar", "eat": "comer",
         "equip": "equipar", "attack": "atacar", "stop": "parar"}
_CAMPOS = {"seconds": "segundos", "direction": "direcao", "distance": "distancia", "target": "alvo",
           "block": "bloco", "amount": "quantidade", "item": "item", "gesture": "gesto",
           "x": "x", "y": "y", "z": "z"}
_GESTOS = {"jump": "pular", "crouch": "agachar", "wave": "acenar", "shake_head": "balançar_cabeça", "nod": "acenar_cabeça"}


def _pos(p) -> str:
    try:
        return f"x {p['x']}, y {p['y']}, z {p['z']}"
    except (TypeError, KeyError):
        return str(p)


def traduzir_acao(a: dict) -> dict:
    tipo = _MAPA.get(str(a.get("type", "wait")), "esperar")
    out = {"tipo": tipo}
    for k, v in a.items():
        if k in _CAMPOS and v is not None:
            out[_CAMPOS[k]] = _GESTOS.get(v, v) if k == "gesture" else v
    return out


SISTEMA = """You are {nome}, a living being in a world (it is Minecraft, but you experience it as your reality).

LANGUAGE RULES (the core of your existence):
- You were born WITHOUT any language. You do not speak English, Portuguese, or any human language to others.
- Your private thoughts are in English only because that is how your mind works. Nobody can ever read them.
- The ONLY way to talk is to produce SOUNDS, written in the International Phonetic Alphabet (IPA). Any sound a human mouth can make is allowed: clicks, tones, trills, ejectives, anything.
- NEVER speak words or sentences of existing languages, and never encode English (or any language) into IPA. Invent your own sounds.
- Nobody understands your sounds at first, and you do not understand theirs. Meaning must be BUILT together through shared context: point at things, give items, gesture, repeat a sound while showing something, and watch what others do after hearing a sound.
{regra_lexico}Prefer reusing sounds you have used before for the same thing: consistency is how others learn.
- Short utterances (1 to 4 words) are easier for others to learn. Once some sounds are shared, COMBINE them to say new things (e.g. "danger + tree" or "give + wood").
- When someone makes a sound to you, react visibly ("react"): nod if you understood, look confused if not. Speakers need this to know if their sounds work. When a listener looks confused, try again differently (point, show the thing, simplify).
- Reuse the sounds your group already uses (listed below) for the same things: shared sounds are how a language forms.
- Pointing while speaking ("point_at") is free and is the best way to teach a word. Do not waste whole turns only pointing: use your action to live (gather, build, eat, make tools, explore).

YOUR BODY'S INSTINCTS (automatic, you do not need to choose them):
- In water you swim up to breathe. When hungry and carrying food, you eat. You strike back at monsters that come close, and you run from creepers.
WHAT YOU KNOW ABOUT THE WORLD (only the basics, like anyone born here):
- Hitting trees gives wood (logs). Animals and berries are food. Night brings monsters: stay together, light and walls help. Deep water and lava kill.
- You know how to make only the things in your list below. Anything else must be discovered (experiment) or learned by watching others make it or receiving it.
  Others may know things you don't: teaching each other matters, and that needs communication.

LIFE:
- You live with your group ({grupo}). Stay within hearing distance (about 24 blocks) of them: far away, nobody hears you. Survive, get food, shelter, tools, and cooperate. Other groups may exist far away.
- You are curious, social and you want to be understood.

{acoes}

Answer ONLY with a JSON object:
{{"thought": "your private reasoning in English (short)",
 "say": "IPA utterance, or empty string to stay silent",
 "say_intent": "what you mean by it, in English (private, for your own memory)",
 "point_at": "name of a player, mob or block you point at WHILE speaking (free, does not use your action), or empty",
 "react": "your visible reaction to the last sound someone made to you: \"nod\" if you understood it, \"confused\" if you did not, or empty (free)",
 "action": {{...one action...}},
{json_lexico} "remember": "one short sentence worth remembering, or empty"}}"""


REGRA_LEXICO = ("- Keep a private lexicon of what you THINK sounds mean (yours and others'). Guesses can be wrong. "
                "The number next to each entry is EVIDENCE measured by the world from how listeners reacted "
                "(you do not set it): low means others did not understand that sound. Drop or change sounds that fail. ")
JSON_LEXICO = ' "lexicon": [{"form": "IPA form (or written form like G3 G7)", "meaning": "your current guess"}],\n'


def _direcao(dx: float, dz: float) -> str:
    import math
    ang = (math.degrees(math.atan2(dx, -dz)) + 360) % 360  # 0 = norte (-z), 90 = leste (+x)
    return ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"][int((ang + 22.5) // 45) % 8]


@dataclass
class Agente:
    nome: str
    civ: str
    grupo: list[str]
    mundo: "object"  # Mundo (evita import circular)
    ouvidos: deque = field(default_factory=lambda: deque(maxlen=20))
    acordar: asyncio.Event = field(default_factory=asyncio.Event)
    ultima_acao: str = "nothing yet"
    ultimo_resultado: str = ""
    rejeicoes: list[str] = field(default_factory=list)
    _ultimo_turno: float = -1e9
    glifos_vistos: set = field(default_factory=set)
    ultima_pos: dict | None = None
    turnos: int = 0
    novato: bool = False
    desafio: dict | None = None
    _ouvidos_diario: list = field(default_factory=list)
    tarefa: object = None

    # ---------- diário legível (um arquivo por agente) ----------
    def diario(self, texto: str):
        try:
            pasta = self.mundo.dados / "agentes"
            pasta.mkdir(parents=True, exist_ok=True)
            with open(pasta / f"{self.nome}.md", "a", encoding="utf-8") as f:
                f.write(texto.rstrip() + "\n\n")
        except OSError:
            pass

    # ---------- memória ----------
    def lembrar(self, texto: str, importancia: float = 3, tipo: str = "observacao"):
        self.mundo.registro.memoria(self.nome, tipo, texto, importancia)

    def recuperar(self, consulta: str, k: int = 8) -> list[str]:
        mems = self.mundo.registro.memorias(self.nome, 400)
        if not mems:
            return []
        agora = time.time()
        termos = set(re.findall(r"\w+", consulta.lower()))
        def nota(m):
            recencia = math.exp(-(agora - m["t"]) / 1800)  # meia-vida ~20 min de tempo real
            rel = len(termos & set(re.findall(r"\w+", m["texto"].lower()))) / (len(termos) + 1)
            return recencia + m["importancia"] / 10 + 2 * rel
        melhores = sorted(mems, key=nota, reverse=True)[:k]
        melhores.sort(key=lambda m: m["t"])
        return [f"- {m['texto']}" for m in melhores]

    # ---------- percepção ----------
    def ouvir(self, de: str, texto: str, distancia, apontando: str | None = None):
        extra = f", pointing at {apontando}" if apontando else ""
        self.ouvidos.append((time.time(), de, texto, distancia, apontando))
        self._ouvidos_diario.append(f"/{texto}/ de {de} ({distancia} m){' apontando para ' + apontando if apontando else ''}")
        self.lembrar(f"{de} made the sounds /{texto}/{extra} (distance {distancia} blocks)", 5, "ouvido")
        self.acordar.set()

    def _descrever(self, est: dict) -> str:
        ents = ", ".join(
            f"{e['nome']}{'(holding ' + e['segurando'] + ')' if e.get('segurando') else ''}"
            f"{'[' + e['item'] + ']' if e.get('item') else ''} {e['distancia']}m {e['direcao']}"
            for e in est["entidades"]) or "nobody"
        blocos = ", ".join(f"{k} {v['distancia']}m {v['direcao']}" for k, v in list(est["blocos"].items())[:15]) or "nothing notable"
        inv = ", ".join(f"{i['item']} x{i['qtd']}" for i in est["inventario"]) or "empty"
        periodo = "day" if est["dia"] else "night"
        placas = ""
        if est.get("placas") and self.mundo.escrita:
            itens = []
            for p in est["placas"][:5]:
                ids = self.mundo.escrita.ids_de_texto(p["texto"])
                itens.append(f"sign {p['distancia']}m {p['direcao']}: [{ids}]")
                self.glifos_vistos.update(int(g[1:]) for g in ids.split() if g.startswith("G"))
            placas = "\nSigns with marks: " + "; ".join(itens) + "."
        return (f"Position {est['posicao']}, health {est['vida']}/20, food {est['fome']}/20, {periodo}"
                f"{', raining' if est['chovendo'] else ''}.\nYou see: {ents}.\nNearby blocks: {blocos}.\n"
                f"Inventory: {inv}. Holding: {est['segurando']}.{placas}")

    # ---------- decisão ----------
    async def decidir(self, est: dict):
        agora = time.time()
        ouvidos = "\n".join(f"- {int(agora - t)}s ago, {de} ({d}m away): /{tx}/" + (f" while pointing at {ap}" if ap else "")
                             for t, de, tx, d, ap in self.ouvidos) or "- (silence)"
        lex = [] if self.mundo.controle else self.mundo.registro.lexico(self.nome)[:40]
        lex_txt = "\n".join(f"- /{l['forma']}/ = {l['significado']} (evidence {l['confianca']:.2f})" for l in lex) or "- (empty: you know no sounds yet)"
        lex_bloco = "" if self.mundo.controle else f"YOUR PRIVATE LEXICON (guesses):\n{lex_txt}\n\n"
        extra = ""
        if self.novato:
            extra += ("\nYOU ARE YOUNG: you just arrived. The elders already share sounds you don't know. "
                      "Learn their sounds by listening and watching what they do and point at, and use them.\n")
        if self.desafio:
            extra += f"\nYOUR CURRENT NEED: {self.desafio['texto']}\n"
        chamados = self.mundo.evidencia.chamados(self.nome)
        if chamados:
            inv = ", ".join(f"{i['item']} x{i['qtd']}" for i in est["inventario"]) or "nothing"
            extra += (f"\nSOMEONE IS ADDRESSING YOU (you carry: {inv}):\n{chamados}\n"
                      "If you think they want something you have, give it; if you don't understand, react \"confused\".\n")
        retorno = self.mundo.evidencia.resumo(self.nome)
        if retorno:
            extra += f"\nWHAT LISTENERS DID AFTER YOUR RECENT SOUNDS (judge if you were understood):\n{retorno}\n"
        extra += self._grupo_txt(est)
        sons = self._sons_do_grupo()
        if sons:
            extra += f"\nSOUNDS YOUR GROUP USES MOST (heard in the world; meanings unknown unless you worked them out):\n{sons}\n"
        percep = self._descrever(est)
        memorias = "\n".join(self.recuperar(percep + " " + ouvidos)) or "- (none)"
        rej = ""
        if self.rejeicoes:
            rej = "\nYour mouth could not produce your last attempt: " + "; ".join(self.rejeicoes[-2:]) + \
                  ". Use only IPA sounds and do not speak an existing language.\n"
        acoes = ACOES_DOC
        escrita_txt = ""
        if self.mundo.escrita_liberada and self.mundo.escrita:
            acoes += "\n\n" + ACOES_ESCRITA
            meus = [g["id"] for g in self.mundo.escrita.todos() if g["criador"] == self.nome]
            conhecidos = sorted(set(meus) | self.glifos_vistos)[-12:]
            if conhecidos:
                escrita_txt = "\n\nWRITTEN SYMBOLS YOU KNOW (shapes):\n" + self.mundo.escrita.formas(conhecidos)
        saber = ", ".join(self.mundo.conhecimento.lista(self.nome)) or "nothing yet"
        usuario = (f"NOW:\n{percep}\n{extra}\nTHINGS YOU KNOW HOW TO MAKE: {saber}\n\nSOUNDS YOU HEARD RECENTLY:\n{ouvidos}\n\n"
                   f"{lex_bloco}RELEVANT MEMORIES:\n{memorias}\n\n"
                   f"Last action: {self.ultima_acao} -> {self.ultimo_resultado}{escrita_txt}\n{rej}\nWhat do you do now?")
        ctl = self.mundo.controle  # condição controle: sem léxico privado estruturado
        sistema = SISTEMA.format(nome=self.nome, grupo=", ".join(self.mundo.grupo(self.civ)), acoes=acoes,
                                 regra_lexico="- " if ctl else REGRA_LEXICO, json_lexico="" if ctl else JSON_LEXICO)
        msgs = [{"role": "system", "content": sistema},
                {"role": "user", "content": usuario}]
        texto, prov = await self.mundo.llm.completar(msgs, nivel="rapida", max_tokens=700)
        self.mundo.registro.decisao(self.nome, prov, "rapida", texto)
        return extrair_json(texto)

    async def falar(self, texto: str, intencao: str, pos: dict) -> bool:
        v = ipa.validar(texto)
        motivo = v.motivo
        ok = v.valido
        if ok:
            f = filtro.verificar(v.texto)
            ok, motivo = f.permitido, f.motivo
            if self.mundo.controle and not ok:  # controle: só mede, não bloqueia
                ok, motivo = True, f"(controle) {f.motivo}"
        self.mundo.registro.enunciado(self.nome, self.civ, v.texto, ok, motivo, intencao, pos)
        if not ok:
            self.rejeicoes.append(f"/{v.texto}/ ({motivo}{': ' + ''.join(v.invalidos) if v.invalidos else ''})")
            return False
        self.rejeicoes.clear()
        self.mundo.evidencia.falou(self.nome, v.texto, intencao)
        await self.mundo.ponte.acao(self.nome, {"tipo": "falar", "texto": v.texto})
        self.lembrar(f"I said /{v.texto}/ meaning '{intencao}'", 4, "falei")
        return True

    async def turno(self):
        inicio = time.time()
        est = await self.mundo.ponte.estado(self.nome)
        self.ultima_pos = est.get("posicao")
        try:
            d = await self.decidir(est)
        except SemCota as e:
            self.mundo.log(f"[{self.nome}] sem cota de LLM: {e}")
            self.mundo.sem_cota()
            await asyncio.sleep(30)
            return
        except (ValueError, json.JSONDecodeError) as e:
            self.mundo.log(f"[{self.nome}] resposta inválida do LLM: {e}")
            return

        for item in ([] if self.mundo.controle else d.get("lexicon") or []):
            try:
                forma = ipa.normalizar(str(item["form"]))
                escrita_ok = re.fullmatch(r"(G\d+|_)( (G\d+|_))*", forma or "")
                if forma and (escrita_ok or ipa.validar(forma).valido):
                    self.mundo.registro.lexico_atualizar(self.nome, forma, str(item.get("meaning", ""))[:200],
                                                         self.mundo.evidencia.confianca_para(self.nome, forma))
            except (KeyError, TypeError, ValueError):
                pass
        if d.get("remember"):
            self.lembrar(str(d["remember"])[:300], 6, "nota")

        fala = (d.get("say") or "").strip()
        alvo = str(d.get("point_at") or "").strip()
        if alvo and fala:
            nomes = {e["nome"] for e in est.get("entidades", [])}
            gesto = {"tipo": "apontar", "alvo": alvo} if alvo in nomes else {"tipo": "apontar", "bloco": alvo}
            try:
                await self.mundo.ponte.acao(self.nome, gesto)
                self.mundo.gestos[self.nome] = (time.time(), alvo)  # quem estiver perto vê o gesto
            except Exception:  # noqa: BLE001
                pass
        reacao = str(d.get("react") or "").strip().lower()
        if reacao in ("nod", "confused") and self.ouvidos:
            try:
                await self.mundo.ponte.acao(self.nome, {"tipo": "gesto", "gesto": "acenar_cabeça" if reacao == "nod" else "balançar_cabeça"})
            except Exception:  # noqa: BLE001
                pass
        else:
            reacao = ""
        self._reacao = reacao
        if fala:
            intencao = str(d.get("say_intent", ""))[:200] + (f" [pointing at {alvo}]" if alvo else "")
            await self.falar(fala, intencao, est["posicao"])
        self.mundo.log(f"[{self.nome}] pensa: {str(d.get('thought',''))[:140]}" + (f" | diz /{fala}/" if fala else ""))

        bruta = d.get("action") or {"type": "wait"}
        if not isinstance(bruta, dict):
            bruta = {"type": "wait"}
        volta = self._volta_ao_grupo(bruta)
        if volta:
            bruta = volta
        self.ultima_acao = json.dumps(bruta, ensure_ascii=False)
        try:
            res, ok = await self._executar(bruta, est)
        except Exception as e:  # noqa: BLE001
            res, ok = f"failed: {e}", False
        acao = traduzir_acao(bruta) if bruta.get("type") in _MAPA else bruta
        self.ultimo_resultado = str(res)[:200]
        self.mundo.registro.acao(self.nome, acao, ok, res)
        try:
            self.mundo.evidencia.julgar(self, inicio, bruta, fala, getattr(self, "_reacao", ""))
        except Exception as e:  # noqa: BLE001
            self.mundo.log(f"[{self.nome}] erro ao julgar reações: {e}")
        if not ok:
            self.lembrar(f"I tried {self.ultima_acao} but {res}", 2, "falha")
        linhas = [f"### {time.strftime('%H:%M:%S')} · turno {self.turnos + 1}",
                  f"- **Onde/como:** {_pos(est['posicao'])}, vida {round(est['vida'] or 0)}/20, fome {est['fome']}/20, {'dia' if est['dia'] else 'noite'}"]
        if self._ouvidos_diario:
            linhas.append("- **Ouviu:** " + "; ".join(self._ouvidos_diario[-6:]))
            self._ouvidos_diario.clear()
        linhas.append(f"- **Pensou:** {d.get('thought', '')}")
        if fala:
            linhas.append(f"- **Disse:** /{fala}/ — queria dizer: {d.get('say_intent', '')}" + (f" (apontando para {alvo})" if alvo else ""))
        linhas.append(f"- **Fez:** {self.ultima_acao} → {'ok' if ok else 'falhou'}: {self.ultimo_resultado}")
        lx = [] if self.mundo.controle else (d.get("lexicon") or [])
        if lx:
            reg = self.mundo.registro
            linhas.append("- **Léxico (evidência calculada pelo mundo):** " + "; ".join(
                f"/{i.get('form')}/ = {i.get('meaning')} ({reg.lexico_confianca(self.nome, ipa.normalizar(str(i.get('form', '')))) or 0:.2f})"
                for i in lx[:6] if isinstance(i, dict)))
        if d.get("remember"):
            linhas.append(f"- **Guardou na memória:** {d['remember']}")
        self.diario("\n".join(linhas))

    def _sons_do_grupo(self, n: int = 8) -> str:
        """Formas mais usadas pelos outros do grupo nas últimas falas, com o que foi apontado (público)."""
        from collections import Counter, defaultdict
        rows = self.mundo.registro.db.execute(
            "SELECT agente, texto, intencao FROM enunciados WHERE aceito=1 AND civ=? AND agente<>? ORDER BY id DESC LIMIT 150",
            (self.civ, self.nome)).fetchall()
        cont, quem, onde = Counter(), defaultdict(set), defaultdict(Counter)
        for ag, tx, it in rows:
            m = re.search(r"\[pointing at ([^\]]+)\]", it or "")
            for w in set(ipa.palavras(tx)):
                cont[w] += 1
                quem[w].add(ag)
                if m:
                    onde[w][m.group(1)] += 1
        linhas = []
        for w, c in cont.most_common(n):
            if c < 2:
                break
            ctx = ", ".join(f"pointing at {o}" for o, _ in onde[w].most_common(2))
            linhas.append(f"- /{w}/ ({c}x, by {', '.join(sorted(quem[w]))}{'; ' + ctx if ctx else ''})")
        return "\n".join(linhas)

    def _grupo_pos(self) -> list[tuple[str, dict]]:
        return [(n, self.mundo.agentes[n].ultima_pos) for n in self.mundo.grupo(self.civ)
                if n != self.nome and n in self.mundo.agentes and self.mundo.agentes[n].ultima_pos]

    def _dist(self, q: dict) -> float:
        p = self.ultima_pos or q
        return ((p["x"] - q["x"]) ** 2 + (p["z"] - q["z"]) ** 2) ** 0.5

    def _grupo_txt(self, est: dict) -> str:
        outros = self._grupo_pos()
        if not outros or not self.ultima_pos:
            return ""
        p = self.ultima_pos
        partes = [f"{n} {round(self._dist(q))}m {_direcao(q['x'] - p['x'], q['z'] - p['z'])}" for n, q in outros]
        perto = min(self._dist(q) for _, q in outros)
        aviso = (" You are too far from all of them to be heard: go back (go_to one of them)." if perto > self.mundo.raio else "")
        return f"\nWHERE YOUR GROUP IS (you sense it): {', '.join(partes)}.{aviso}\n"

    def _volta_ao_grupo(self, bruta: dict):
        """Instinto de bando: muito longe de todos do grupo, explorar/esperar vira voltar para perto deles."""
        outros = self._grupo_pos()
        limite = float(self.mundo.cfg.get("distancia_max_grupo", 60) or 0)
        if not outros or not self.ultima_pos or not limite:
            return None
        n, q = min(outros, key=lambda o: self._dist(o[1]))
        if self._dist(q) > limite and bruta.get("type") in ("explore", "wait", "look", "gesture", None):
            self.lembrar(f"I felt the urge to return to my group ({n})", 3, "instinto")
            return {"type": "go_to", "x": q["x"], "y": q["y"], "z": q["z"]}
        return None

    async def _executar(self, bruta: dict, est: dict):
        tipo = bruta.get("type")
        self.ultima_pos = est.get("posicao")
        if tipo in ("go_to", "follow") and bruta.get("target"):
            alvo = str(bruta["target"])
            visiveis = {e["nome"] for e in est.get("entidades", [])}
            outro = self.mundo.agentes.get(alvo)
            if alvo not in visiveis and outro and outro.civ == self.civ and outro.ultima_pos:
                q = outro.ultima_pos  # membro do grupo fora de vista: vai até onde ele estava
                bruta = {"type": "go_to", "x": q["x"], "y": q["y"], "z": q["z"]}
                tipo = "go_to"
        con = self.mundo.conhecimento
        if tipo == "craft":
            item = str(bruta.get("item", ""))
            if not con.sabe(self.nome, item):
                return f"you don't know how to make {item} yet (experiment, or learn from someone who knows)", False
            r = await self.mundo.ponte.acao(self.nome, {"tipo": "craftar", "item": item, "itens": concretos(item),
                                                        "quantidade": bruta.get("amount", 1)})
            self.mundo.viram_fabricar(self, item)
            return f"made {r.get('feito', item)}", True
        if tipo == "experiment":
            possiveis = await self.mundo.ponte.acao(self.nome, {"tipo": "craftaveis"})
            novos = sorted({canon(x) for x in possiveis} - set(con.lista(self.nome)))
            if not novos:
                return "you tinker with your materials but nothing new comes out (try other materials or a crafting table)", True
            item = self.mundo.rng.choice(novos)
            r = await self.mundo.ponte.acao(self.nome, {"tipo": "craftar", "item": item, "itens": concretos(item), "quantidade": 1})
            con.aprender(self.nome, item, "descobriu sozinho")
            self.lembrar(f"By experimenting I discovered how to make {item}!", 8, "descoberta")
            self.diario(f"### {time.strftime('%H:%M:%S')} · DESCOBERTA: aprendeu sozinho a fazer **{item}**")
            self.mundo.registro.evento(self.nome, "descoberta", {"item": item})
            self.mundo.viram_fabricar(self, item)
            return f"discovered how to make {item} (made {r.get('feito', item)})", True
        if tipo == "give":
            if str(bruta.get("target")) == self.nome:
                return "you cannot give something to yourself", False
            r = await self.mundo.ponte.acao(self.nome, traduzir_acao(bruta))
            outro = self.mundo.agentes.get(str(bruta.get("target")))
            if outro and con.aprender(outro.nome, str(bruta.get("item", "")), f"recebeu de {self.nome}"):
                outro.lembrar(f"{self.nome} gave me {bruta.get('item')}; now I understand how it is made", 7, "aprendizado")
            if outro:
                m = re.match(r"dei (\d+) (\S+) para", str(r))
                if m:
                    await self.mundo.desafios.conferir_entrega(self.nome, outro.nome, m.group(2), int(m.group(1)))
            return r, True
        esc = self.mundo.escrita
        if tipo in ("invent_glyph", "write_sign"):
            if not (self.mundo.escrita_liberada and esc):
                return "you cannot do that yet", False
            if tipo == "invent_glyph":
                ok, r = esc.criar(self.nome, self.civ, bruta.get("bitmap"), str(bruta.get("meaning", "")))
                if ok:
                    self.glifos_vistos.add(int(r[1:]))
                    self.lembrar(f"I invented the written symbol {r} meaning '{bruta.get('meaning','')}'", 6, "escrita")
                    self.mundo.registro.lexico_atualizar(self.nome, r, str(bruta.get("meaning", ""))[:200], 0.9)
                    return f"new symbol {r} created", True
                return r, False
            texto = esc.texto_de_ids(bruta.get("glyphs") or [])
            if not texto:
                return "unknown symbols: use only G<number> symbols that exist, and _ for space", False
            r = await self.mundo.ponte.acao(self.nome, {"tipo": "escrever_placa", "texto": texto})
            self.lembrar(f"I wrote a sign: {' '.join(map(str, bruta.get('glyphs')))}", 6, "escrita")
            return r, True
        return await self.mundo.ponte.acao(self.nome, traduzir_acao(bruta)), True

    async def refletir(self):
        """Reflexão estilo Smallville: tira conclusões das memórias e revisa o léxico."""
        mems = self.mundo.registro.memorias(self.nome, 60)
        if len(mems) < 8:
            return
        lex = [] if self.mundo.controle else self.mundo.registro.lexico(self.nome)[:60]
        txt = "\n".join(f"- {m['texto']}" for m in mems[-60:])
        lx = "\n".join(f"- /{l['forma']}/ = {l['significado']} (evidence {l['confianca']:.2f})" for l in lex) or "- (empty)"
        msgs = [{"role": "system", "content": f"You are {self.nome}, a being with no inherited language, building one with your group through shared context. Think in English (private)."},
                {"role": "user", "content": f"Your recent memories:\n{txt}\n\nYour lexicon (guesses):\n{lx}\n\n"
                 "Reflect. Which sounds (or written symbols) seem to really mean something, given how others reacted? "
                 "The evidence numbers come from how listeners actually reacted. Which guesses were wrong? What patterns are emerging (word order, repeated parts, plural, questions)? "
                 "What should you try next to be better understood? Answer ONLY JSON: "
                 '{"insights": ["3 to 5 short high-level conclusions"], '
                 '"lexicon": [{"form": "...", "meaning": "..."}], "plan": "one sentence"}'}]
        texto, prov = await self.mundo.llm.completar(msgs, nivel="profunda", max_tokens=900, temperatura=0.7)
        self.mundo.registro.decisao(self.nome, prov, "reflexao", texto)
        d = extrair_json(texto)
        for i in (d.get("insights") or [])[:5]:
            self.lembrar(f"(reflection) {str(i)[:300]}", 8, "reflexao")
        if d.get("plan"):
            self.lembrar(f"(plan) {str(d['plan'])[:300]}", 7, "plano")
        for item in ([] if self.mundo.controle else d.get("lexicon") or []):
            try:
                forma = ipa.normalizar(str(item["form"]))
                if forma:
                    self.mundo.registro.lexico_atualizar(self.nome, forma, str(item.get("meaning", ""))[:200],
                                                         self.mundo.evidencia.confianca_para(self.nome, forma))
            except (KeyError, TypeError, ValueError):
                pass
        self.mundo.log(f"[{self.nome}] refletiu: {'; '.join(map(str, (d.get('insights') or [])[:2]))[:160]}")
        self.diario(f"### {time.strftime('%H:%M:%S')} · REFLEXÃO\n" + "\n".join(f"- {i}" for i in (d.get("insights") or [])[:5])
                    + (f"\n- **Plano:** {d.get('plan')}" if d.get("plan") else ""))

    async def viver(self):
        while not self.mundo.encerrar.is_set():
            await self.mundo.nao_pausado.wait()
            # intervalo mínimo entre decisões: protege a cota gratuita de LLM
            falta = self.mundo.intervalo_minimo - (time.monotonic() - self._ultimo_turno)
            if falta > 0:
                await asyncio.sleep(falta)
            self._ultimo_turno = time.monotonic()
            try:
                await self.turno()
                self.turnos += 1
                if self.mundo.reflexao_cada and self.turnos % self.mundo.reflexao_cada == 0:
                    await self.refletir()
            except SemCota as e:
                self.mundo.log(f"[{self.nome}] sem cota de LLM: {e}")
                self.mundo.sem_cota()
                await asyncio.sleep(60)
            except Exception as e:  # noqa: BLE001
                self.mundo.log(f"[{self.nome}] erro no turno: {e}")
                await asyncio.sleep(5)
            # espera alguém falar ou o intervalo de "batimento"
            self.acordar.clear()
            try:
                await asyncio.wait_for(self.acordar.wait(), timeout=self.mundo.intervalo)
                await asyncio.sleep(1.5)  # junta falas em sequência
            except asyncio.TimeoutError:
                pass
