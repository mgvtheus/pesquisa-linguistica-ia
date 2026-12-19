"""Linha de comando.

  python -m linguagem rodar [--minutos 60]   inicia a simulação
  python -m linguagem ipa "ʃa tikɛ"          testa o filtro de fala
  python -m linguagem modelos                lista modelos de cada provedor com chave
  python -m linguagem testar-llm             faz 1 chamada de teste em cada provedor
  python -m linguagem uso                    mostra o uso das cotas de hoje
  python -m linguagem lexico [agente]        mostra o léxico privado dos agentes
  python -m linguagem exportar               exporta tudo em CSV + métricas (pasta dados/export_...)
  python -m linguagem esperar-servidor       espera o servidor Minecraft ficar pronto
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

import yaml
from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent


def carregar_cfg(caminho: str | None) -> dict:
    load_dotenv(RAIZ / ".env")
    load_dotenv(RAIZ / "chaves.txt")  # alternativa ao .env (mesmo formato)
    with open(caminho or RAIZ / "config.yaml", encoding="utf-8-sig") as f:
        return yaml.safe_load(f)


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # IPA no terminal do Windows
    ap = argparse.ArgumentParser(prog="linguagem")
    ap.add_argument("--config")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("rodar"); r.add_argument("--minutos", type=float)
    r.add_argument("--sem-navegador", action="store_true")
    sub.add_parser("exportar"); sub.add_parser("esperar-servidor")
    i = sub.add_parser("ipa"); i.add_argument("texto")
    sub.add_parser("modelos"); sub.add_parser("testar-llm"); sub.add_parser("uso")
    lx = sub.add_parser("lexico"); lx.add_argument("agente", nargs="?")
    a = ap.parse_args(argv)

    if a.cmd == "ipa":
        from . import filtro, ipa
        v = ipa.validar(a.texto)
        print("IPA válido:", v.valido, v.motivo, "".join(v.invalidos))
        if v.valido:
            print("filtro:", filtro.verificar(v.texto))
        return

    cfg = carregar_cfg(a.config)
    dados = RAIZ / cfg.get("pasta_dados", "dados")

    if a.cmd == "esperar-servidor":
        import socket, time
        s_ = cfg["servidor"]
        print("Esperando o servidor Minecraft ficar pronto", end="", flush=True)
        for _ in range(240):
            try:
                socket.create_connection((s_["host"], s_["rcon_porta"]), timeout=2).close()
                print(" pronto!")
                return
            except OSError:
                print(".", end="", flush=True)
                time.sleep(2)
        print("\nO servidor não respondeu. Veja a janela do servidor.")
        sys.exit(1)

    if a.cmd == "exportar":
        from .analise import exportar
        civs = {c["nome"]: c["agentes"] for c in cfg["civilizacoes"]}
        print("Exportado em:", exportar(dados / "mundo.sqlite", dados, civs))
        return

    if a.cmd == "lexico":
        from .registro import Registro
        reg = Registro(dados / "mundo.sqlite")
        nomes = [a.agente] if a.agente else [n for c in cfg["civilizacoes"] for n in c["agentes"]]
        for n in nomes:
            print(f"== {n}")
            for l in reg.lexico(n):
                print(f"  /{l['forma']}/  {l['significado']}  ({l['confianca']:.2f})")
        return

    from .llm import de_config
    llm = de_config(cfg["provedores"], dados)

    async def _llm():
        try:
            if a.cmd == "uso":
                print(llm.resumo())
            elif a.cmd == "modelos":
                for p, ms in (await llm.modelos()).items():
                    print(f"== {p}\n  " + "\n  ".join(ms))
            elif a.cmd == "testar-llm":
                for p in list(llm.provedores):
                    llm.provedores = [p]
                    try:
                        t, _ = await llm.completar([{"role": "user", "content": 'Reply with JSON {"ok": true}'}],
                                                   max_tokens=50, espera_max=10)
                        print(f"{p.nome}: OK -> {t[:80]}")
                    except Exception as e:  # noqa: BLE001
                        print(f"{p.nome}: FALHOU -> {e}")
        finally:
            await llm.fechar()

    if a.cmd in ("uso", "modelos", "testar-llm"):
        if not llm.provedores:
            print("Nenhuma chave de API encontrada. Cole suas chaves no arquivo chaves.txt (ou .env).")
            return
        asyncio.run(_llm())
        return

    if a.cmd == "rodar":
        from .mundo import Mundo
        asyncio.run(llm.fechar())
        if not llm.provedores:
            print("Nenhuma chave de API encontrada. Cole suas chaves no arquivo chaves.txt (ou .env).")
            return
        m = Mundo(cfg, RAIZ)
        if not a.sem_navegador:
            import threading, webbrowser
            threading.Timer(4, webbrowser.open, [f"http://127.0.0.1:{cfg.get('painel_porta', 8770)}"]).start()
        try:
            asyncio.run(m.rodar(a.minutos))
        except KeyboardInterrupt:
            print("encerrado.")


if __name__ == "__main__":
    main()
