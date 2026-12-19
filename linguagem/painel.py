"""Painel web local (http://127.0.0.1:8770): botões e visão ao vivo do experimento."""
from __future__ import annotations

import json
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import analise

HTML = (Path(__file__).parent / "painel.html")


def iniciar_painel(mundo, porta: int = 8770):
    civs = {c["nome"]: c["agentes"] for c in mundo.cfg["civilizacoes"]}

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

        def do_GET(self):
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
            elif p == "/api/glifos":
                self._json(mundo.escrita.todos())
            elif p == "/api/metricas":
                con = sqlite3.connect(f"file:{mundo.registro.caminho}?mode=ro", uri=True)
                try:
                    self._json(analise.metricas(con, civs))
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
            elif p == "/api/exportar":
                d = analise.exportar(mundo.registro.caminho, mundo.dados, civs)
                self._json({"ok": True, "pasta": str(d)})
            else:
                self.send_error(404)

    srv = ThreadingHTTPServer(("127.0.0.1", porta), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv
