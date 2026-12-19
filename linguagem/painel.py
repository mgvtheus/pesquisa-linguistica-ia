"""Painel web local (http://127.0.0.1:8770): botões e visão ao vivo do experimento."""
from __future__ import annotations

import base64
import hmac
import json
import sqlite3
import time
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import analise

HTML = (Path(__file__).parent / "painel.html")


def iniciar_painel(mundo, porta: int = 8770):
    from .tunel import senha_painel
    senha = senha_painel(mundo.raiz)
    esperado = "Basic " + base64.b64encode(f"pesquisa:{senha}".encode()).decode()

    def ler(sql, args=()):
        con = sqlite3.connect(f"file:{mundo.registro.caminho}?mode=ro", uri=True)
        try:
            return con.execute(sql, args).fetchall()
        finally:
            con.close()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, obj, cod=200):
            b = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(cod)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def _autorizado(self) -> bool:
            """Quem vem pela internet (túnel da Cloudflare) precisa de usuário e senha; o próprio PC não."""
            remoto = any(self.headers.get(h) for h in ("Cf-Ray", "Cf-Connecting-Ip", "X-Forwarded-For"))
            if not remoto and self.client_address[0] in ("127.0.0.1", "::1"):
                return True
            if hmac.compare_digest(self.headers.get("Authorization", ""), esperado):
                return True
            time.sleep(1)  # freia quem tenta adivinhar
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="Pesquisa linguistica", charset="UTF-8"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return False

        def do_GET(self):
            if not self._autorizado():
                return
            p = self.path.split("?")[0]
            if p == "/":
                b = HTML.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(b)
            elif p == "/api/estado":
                self._json({
                    "pausado": not mundo.nao_pausado.is_set(),
                    "escrita_liberada": mundo.escrita_liberada,
                    "dificuldade": mundo.dificuldade_atual,
                    "pular_noites": mundo.pular_noites,
                    "execucao": mundo.execucao_id,
                    "condicao": mundo.condicao,
                    "semente": mundo.semente,
                    "link_celular": mundo.tunel.link if getattr(mundo, "tunel", None) else None,
                    "todos_agentes": [n for ns in mundo.todos_por_civ_cache().values() for n in ns],
                    "agentes": [{"nome": a.nome, "civ": a.civ, "turnos": a.turnos} for a in mundo.agentes.values()],
                    "uso_llm": mundo.llm.resumo(),
                })
            elif p == "/api/falas":
                rows = ler("SELECT t, agente, civ, texto, aceito, motivo, intencao FROM enunciados ORDER BY id DESC LIMIT 120")
                self._json([dict(zip(["t", "agente", "civ", "texto", "aceito", "motivo", "intencao"], r)) for r in rows])
            elif p == "/api/lexicos":
                rows = ler("SELECT agente, forma, significado, confianca FROM lexico ORDER BY agente, confianca DESC")
                out = {}
                for ag, f, s, c in rows:
                    out.setdefault(ag, []).append({"forma": f, "significado": s, "confianca": c})
                self._json(out)
            elif p == "/api/diario":
                rows = ler("SELECT t, texto FROM diario_campo ORDER BY id DESC LIMIT 200")
                self._json([{"t": t, "texto": x} for t, x in rows])
            elif p == "/api/diario_agente":
                from urllib.parse import parse_qs, urlparse
                nome = (parse_qs(urlparse(self.path).query).get("nome") or [""])[0]
                arq = mundo.dados / "agentes" / f"{nome}.md"
                texto = ""
                if nome in {n for ns in mundo.todos_por_civ_cache().values() for n in ns} and arq.exists():
                    texto = arq.read_text(encoding="utf-8")[-60000:]
                self._json({"nome": nome, "texto": texto})
            elif p == "/api/experimento":
                t = ler("SELECT t, tipo, falante, ouvinte, palavra, alvo, escolha, acerto FROM compreensao ORDER BY id DESC LIMIT 40")
                d = ler("SELECT t, civ, quem_precisa, quem_tem, item, quantidade, cumprido FROM desafios ORDER BY id DESC LIMIT 40")
                self._json({"testes": [dict(zip(["t", "tipo", "falante", "ouvinte", "palavra", "alvo", "escolha", "acerto"], r)) for r in t],
                            "desafios": [dict(zip(["t", "civ", "quem_precisa", "quem_tem", "item", "quantidade", "cumprido"], r)) for r in d]})
            elif p == "/api/glifos":
                self._json(mundo.escrita.todos())
            elif p == "/api/metricas":
                con = sqlite3.connect(f"file:{mundo.registro.caminho}?mode=ro", uri=True)
                try:
                    self._json(analise.metricas(con, analise.civs_do_banco(con)))
                finally:
                    con.close()
            elif p == "/escrita_agentes.zip":
                z = mundo.escrita.gerar_pack().read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Length", str(len(z)))
                self.end_headers()
                self.wfile.write(z)
            else:
                self.send_error(404)

        def do_POST(self):
            if not self._autorizado():
                return
            p = self.path
            acoes = {
                "/api/pausar": mundo.pausar,
                "/api/continuar": mundo.continuar,
                "/api/escrita/liberar": lambda: mundo.liberar_escrita(True),
                "/api/escrita/bloquear": lambda: mundo.liberar_escrita(False),
                "/api/encerrar": mundo.encerrar.set,
                "/api/dificuldade/peaceful": lambda: mundo.dificuldade("peaceful"),
                "/api/dificuldade/easy": lambda: mundo.dificuldade("easy"),
                "/api/dificuldade/normal": lambda: mundo.dificuldade("normal"),
                "/api/noites": lambda: setattr(mundo, "pular_noites", not mundo.pular_noites),
            }
            if p in acoes:
                mundo.loop.call_soon_threadsafe(acoes[p])
                self._json({"ok": True})
            elif p == "/api/diario":
                n = int(self.headers.get("Content-Length") or 0)
                try:
                    texto = str(json.loads(self.rfile.read(n) or b"{}").get("texto", "")).strip()
                except (ValueError, AttributeError):
                    texto = ""
                if texto:
                    mundo.loop.call_soon_threadsafe(mundo.experimento.nota, texto)
                self._json({"ok": bool(texto)})
            elif p == "/api/exportar":
                d = analise.exportar(mundo.registro.caminho, mundo.dados, mundo.todos_por_civ_cache())
                self._json({"ok": True, "pasta": str(d)})
            else:
                self.send_error(404)

    srv = ThreadingHTTPServer(("127.0.0.1", porta), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
