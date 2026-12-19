"""Acesso pelo celular, de qualquer lugar: um túnel gratuito da Cloudflare (cloudflared, open-source).

Não precisa de conta nem de abrir portas no roteador. A cada vez que liga, sai um link novo
https://<palavras>.trycloudflare.com, que aparece na janela dos agentes, no painel e no arquivo
dados/link_celular.txt. O painel pede senha (arquivo senha_painel.txt) quando é acessado por esse link.
"""
from __future__ import annotations

import os
import platform
import re
import secrets
import shutil
import subprocess
import threading
import urllib.request
from pathlib import Path

URL_WIN = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
URL_LINUX = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64"


def senha_painel(raiz: Path) -> str:
    """Senha do painel remoto: criada uma vez, guardada em senha_painel.txt (fora do git)."""
    arq = raiz / "senha_painel.txt"
    if arq.exists():
        s = arq.read_text(encoding="utf-8-sig").strip()
        if s:
            return s
    s = "-".join(secrets.token_hex(2) for _ in range(3))
    arq.write_text(s + "\n", encoding="utf-8")
    return s


def _cloudflared(raiz: Path, log) -> str | None:
    no_path = shutil.which("cloudflared")
    if no_path:
        return no_path
    win = os.name == "nt"
    destino = raiz / "ferramentas" / ("cloudflared.exe" if win else "cloudflared")
    if destino.exists():
        return str(destino)
    if platform.machine().lower() not in ("amd64", "x86_64"):
        log("acesso pelo celular: baixe o cloudflared para este computador e ponha em ferramentas/")
        return None
    log("acesso pelo celular: baixando o cloudflared (uma vez só, ~40 MB)...")
    destino.parent.mkdir(parents=True, exist_ok=True)
    tmp = destino.with_suffix(".baixando")
    try:
        urllib.request.urlretrieve(URL_WIN if win else URL_LINUX, tmp)
        tmp.replace(destino)
        if not win:
            destino.chmod(0o755)
    except Exception as e:  # noqa: BLE001
        log(f"acesso pelo celular: não consegui baixar o cloudflared ({e})")
        return None
    return str(destino)


class Tunel:
    def __init__(self, raiz: Path, dados: Path, porta: int, log):
        self.raiz, self.dados, self.porta, self.log = raiz, dados, porta, log
        self.link: str | None = None
        self.proc: subprocess.Popen | None = None
        self._parado = False

    def iniciar(self):
        threading.Thread(target=self._rodar, daemon=True).start()

    def _rodar(self):
        import time
        exe = _cloudflared(self.raiz, self.log)
        if not exe:
            return
        espera = 15
        while not self._parado:
            self._uma_vez(exe)
            if self._parado:
                break
            self.log(f"acesso pelo celular: o túnel caiu; tentando de novo em {espera} s (o link vai mudar)")
            time.sleep(espera)
            espera = min(espera * 2, 600)

    def _uma_vez(self, exe: str):
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        self.proc = subprocess.Popen([exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{self.porta}"],
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                     encoding="utf-8", errors="replace", creationflags=flags)
        for linha in self.proc.stdout:
            m = re.search(r"https://([a-z0-9]+-[a-z0-9-]+)\.trycloudflare\.com", linha)
            if m and not self.link:
                self.link = m.group(0)
                (self.dados / "link_celular.txt").write_text(self.link + "\n", encoding="utf-8")
                self.log("=" * 60)
                self.log(f"📱 PAINEL NO CELULAR: {self.link}")
                self.log(f"   usuário: pesquisa   senha: {senha_painel(self.raiz)}")
                self.log("=" * 60)
        self.link = None

    def parar(self):
        self._parado = True
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
