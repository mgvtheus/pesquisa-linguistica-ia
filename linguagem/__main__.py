"""Linha de comando.

  python -m linguagem rodar [--minutos 60]   inicia a simulação
  python -m linguagem ipa "ʃa tikɛ"          testa o filtro de fala
  python -m linguagem modelos                lista modelos de cada provedor com chave
  python -m linguagem testar-llm             faz 1 chamada de teste em cada provedor
  python -m linguagem uso                    mostra o uso das cotas de hoje
  python -m linguagem lexico [agente]        mostra o léxico privado dos agentes
  python -m linguagem exportar               exporta tudo em CSV + métricas (pasta dados/export_...)
  python -m linguagem esperar-servidor       espera o servidor Minecraft ficar pronto
  python -m linguagem nova-rodada [--condicao experimental|controle] [--semente N]
                                             prepara uma rodada nova (mundo novo + pasta de dados própria)
  python -m linguagem comparar               junta todas as rodadas em dados/comparacao.csv
  python -m linguagem nota "texto"           escreve no diário de campo da rodada atual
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
        cfg = yaml.safe_load(f)
    # rodada atual (criada por nova_rodada.bat): sobrepõe condição, semente e pasta de dados
    r = RAIZ / "rodada_atual.yaml"
    if r.exists() and not caminho:
        with open(r, encoding="utf-8-sig") as f:
            cfg.update(yaml.safe_load(f) or {})
    return cfg


def nova_rodada(condicao: str | None, semente: int | None):
    if not condicao:
        print("Condição da rodada:\n  1 = experimental (filtro anti-língua + léxico privado)\n  2 = controle (sem os dois)")
        condicao = "controle" if input("Escolha 1 ou 2: ").strip() == "2" else "experimental"
    if semente is None:
        t = input("Semente (número; ENTER = aleatória): ").strip()
        semente = int(t) if t.isdigit() else __import__("random").randint(1, 99999)
    nome = f"{condicao}_s{semente}"
    (RAIZ / "rodada_atual.yaml").write_text(
        f"# criado por nova_rodada.bat; apague este arquivo para voltar ao config.yaml puro\n"
        f"condicao: {condicao}\nsemente: {semente}\npasta_dados: dados/{nome}\n", encoding="utf-8")
    sp = RAIZ / "servidor" / "server.properties"
    if sp.exists():
        linhas = [l for l in sp.read_text(encoding="utf-8").splitlines()
                  if not l.startswith(("level-name=", "level-seed="))]
        linhas += [f"level-name=mundo_{nome}", f"level-seed={semente}"]
        sp.write_text("\n".join(linhas) + "\n", encoding="utf-8")
        print(f"Servidor: mundo novo 'mundo_{nome}' (semente do mapa {semente}).")
    else:
        print("Aviso: servidor/server.properties não existe ainda (rode o instalar.bat).")
    print(f"Rodada pronta: condição {condicao}, semente {semente}. Dados em dados/{nome}.")
    print("Agora abra o iniciar.bat. Se já existir, a rodada continua de onde parou.")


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
    nr = sub.add_parser("nova-rodada"); nr.add_argument("--condicao", choices=["experimental", "controle"])
    nr.add_argument("--semente", type=int)
    sub.add_parser("comparar")
    nt = sub.add_parser("nota"); nt.add_argument("texto")
    lx = sub.add_parser("lexico"); lx.add_argument("agente", nargs="?")
    a = ap.parse_args(argv)

    if a.cmd == "ipa":
        from . import filtro, ipa
        v = ipa.validar(a.texto)
        print("IPA válido:", v.valido, v.motivo, "".join(v.invalidos))
        if v.valido:
            print("filtro:", filtro.verificar(v.texto))
        return

    if a.cmd == "nova-rodada":
        nova_rodada(a.condicao, a.semente)
        return

    cfg = carregar_cfg(a.config)
    dados = RAIZ / cfg.get("pasta_dados", "dados")

    if a.cmd == "comparar":
        from .analise import comparar
        destino, linhas = comparar(RAIZ / "dados")
        if not linhas:
            print("Nenhuma rodada encontrada em dados/.")
            return
        cols = ["rodada", "condicao", "semente", "horas_ativas", "compreensao_mesma_civ", "compreensao_outra_civ",
                "taxa_lingua_existente", "vocabulario_compartilhado", "desafios_cumpridos", "descobertas"]
        print(" | ".join(cols))
        for l in linhas:
            print(" | ".join(str(l[c]) for c in cols))
        por = {}
        for l in linhas:
            por.setdefault(l["condicao"], []).append(l)
        print("\nMédias por condição (compreensão na mesma civ; acaso = 0.2):")
        for c, ls in por.items():
            v = [l["compreensao_mesma_civ"] for l in ls if l["compreensao_mesma_civ"] is not None]
            e = [l["taxa_lingua_existente"] for l in ls if l["taxa_lingua_existente"] is not None]
            print(f"  {c}: {len(ls)} rodada(s); compreensão {round(sum(v)/len(v),3) if v else '-'}; "
                  f"parece língua existente {round(sum(e)/len(e),3) if e else '-'}")
        print("Tabela completa:", destino)
        return

    if a.cmd == "nota":
        from .registro import Registro
        import sqlite3, time
        reg = Registro(dados / "mundo.sqlite")
        reg.db.execute("CREATE TABLE IF NOT EXISTS diario_campo (id INTEGER PRIMARY KEY, t REAL, texto TEXT)")
        reg.db.execute("INSERT INTO diario_campo (t, texto) VALUES (?, ?)", (time.time(), a.texto))
        reg.db.commit()
        print("nota salva em", dados / "mundo.sqlite")
        return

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
        import sqlite3
        from .analise import civs_do_banco, exportar
        con = sqlite3.connect(dados / "mundo.sqlite")
        civs = civs_do_banco(con) or {c["nome"]: c["agentes"] for c in cfg["civilizacoes"]}
        con.close()
        print("Exportado em:", exportar(dados / "mundo.sqlite", dados, civs))
        return

    if a.cmd == "lexico":
        from .registro import Registro
        reg = Registro(dados / "mundo.sqlite")
        nomes = [a.agente] if a.agente else sorted({r[0] for r in reg.db.execute("SELECT DISTINCT agente FROM lexico")})
        for n in nomes:
            print(f"== {n}")
            for l in reg.lexico(n):
                print(f"  /{l['forma']}/  {l['significado']}  ({l['confianca']:.2f})")
        return

    from .llm import de_config
    llm = de_config(cfg["provedores"], RAIZ / "dados")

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
