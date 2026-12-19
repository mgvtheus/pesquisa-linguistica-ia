"""Teste de integração sem Minecraft: ponte falsa (WebSocket) + LLM falso (HTTP)."""
import asyncio, json, os, sys, threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import websockets

RESPOSTAS = [
    {"thought": "I see a tree, I'll name it", "say": "ˈkalu ǃa", "say_intent": "tree", "action": {"type": "point", "block": "oak_log"},
     "lexicon": [{"form": "ˈkalu", "meaning": "tree/wood", "confidence": 0.5}], "remember": "I named trees /ˈkalu/"},
    {"thought": "test english", "say": "aɪ wɑnt tə gɛt sʌm wʊd", "say_intent": "x", "action": {"type": "collect", "block": "log", "amount": 2}, "lexicon": [], "remember": ""},
]
n = {"i": 0}
class LLM(BaseHTTPRequestHandler):
    def do_POST(self):
        corpo = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        r = RESPOSTAS[n["i"] % 2]; n["i"] += 1
        out = json.dumps({"choices": [{"message": {"content": json.dumps(r, ensure_ascii=False)}}], "usage": {"total_tokens": 900}}).encode()
        self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(out)
    def log_message(self, *a): pass

recebidos = []
async def ponte(ws):
    async for raw in ws:
        m = json.loads(raw); recebidos.append(m)
        res = "ok"
        if m["cmd"] == "estado":
            res = {"posicao": {"x": 0, "y": 64, "z": 0}, "vida": 20, "fome": 20, "hora": 1000, "dia": True, "chovendo": False,
                   "segurando": None, "inventario": [], "entidades": [{"tipo": "player", "nome": "ag_a2", "distancia": 4.0, "direcao": "north"}],
                   "blocos": {"oak_log": {"distancia": 5.0, "direcao": "east", "x": 5, "y": 64, "z": 0}}}
        await ws.send(json.dumps({"id": m["id"], "ok": True, "resultado": res}))
        if m["cmd"] == "acao" and m["acao"]["tipo"] == "falar":
            for outro in ("ag_a1", "ag_a2"):
                if outro != m["agente"]:
                    await ws.send(json.dumps({"evento": "chat", "agente": outro, "de": m["agente"], "texto": m["acao"]["texto"], "distancia": 4.0}))
            await ws.send(json.dumps({"evento": "chat", "agente": "ag_a1", "de": "humano", "texto": "oi tudo bem", "distancia": 3.0}))

async def main(raiz):
    srv = HTTPServer(("127.0.0.1", 18080), LLM); threading.Thread(target=srv.serve_forever, daemon=True).start()
    os.environ["FAKE_KEY"] = "x"
    sys.path.insert(0, str(raiz))
    from linguagem.mundo import Mundo
    cfg = {"servidor": {"host": "localhost", "porta": 25565}, "ponte": {"url": "ws://127.0.0.1:18765"},
           "intervalo_segundos": 3, "pasta_dados": "/tmp/teste/dados", "operador": "humano",
           "civilizacoes": [{"nome": "A", "agentes": ["ag_a1", "ag_a2"]}],
           "provedores": {"fake": {"url": "http://127.0.0.1:18080/v1/chat/completions", "chave_env": "FAKE_KEY", "modelo": "m", "rpm": 100, "rpd": 100}}}
    async with websockets.serve(ponte, "127.0.0.1", 18765):
        m = Mundo(cfg, Path("/"))
        await m.rodar(duracao_min=0.25, painel=False)
    reg = m.registro
    print("enunciados:", reg.db.execute("select agente,texto,aceito,motivo from enunciados").fetchall())
    print("ouvidos:", reg.db.execute("select ouvinte,falante,texto,percebido from ouvidos").fetchall()[:6])
    print("lexico a1:", reg.lexico("ag_a1"))
    print("acoes:", [r[0] for r in reg.db.execute("select acao from acoes").fetchall()][:4])
    print("falas enviadas:", sum(1 for r in recebidos if r.get("acao", {}).get("tipo") == "falar"))

asyncio.run(main(Path(sys.argv[1])))
