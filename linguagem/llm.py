"""Roteador de APIs gratuitas de LLM.

Todos os provedores usados expõem uma API compatível com OpenAI
(/chat/completions), então um único cliente serve para todos. O roteador:
  * respeita limites por minuto/dia/tokens de cada provedor (configuráveis);
  * guarda o uso do dia num arquivo, para não estourar cotas entre execuções;
  * troca de provedor automaticamente em erro 429/5xx ou cota esgotada;
  * separa chamadas "rapidas" (dia a dia) e "profundas" (reflexão, palavras novas).
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import httpx


class SemCota(Exception):
    """Nenhum provedor disponível agora."""


@dataclass
class Provedor:
    nome: str
    url: str
    chave_env: str
    modelo: str
    rpm: int = 10
    rpd: int = 1000
    tpd: int = 0  # 0 = sem limite conhecido
    tpm: int = 0  # tokens por minuto (0 = sem limite conhecido)
    chave_valor: str | None = None
    extra: dict = field(default_factory=dict)
    niveis: tuple = ("rapida", "profunda")
    json_mode: bool = True
    _janela: deque = field(default_factory=deque, repr=False)
    _janela_tok: deque = field(default_factory=deque, repr=False)
    _pausa_ate: float = 0.0

    @property
    def chave(self) -> str | None:
        return self.chave_valor or os.environ.get(self.chave_env) or None


def _hoje() -> str:
    # Cotas gratuitas geralmente reiniciam à meia-noite do Pacífico; usamos UTC-8.
    return datetime.fromtimestamp(time.time() - 8 * 3600, tz=timezone.utc).strftime("%Y-%m-%d")


class Roteador:
    def __init__(self, provedores: list[Provedor], arquivo_uso: Path, timeout: float = 60):
        self.provedores = [p for p in provedores if p.chave]
        self.arquivo_uso = arquivo_uso
        self.uso = self._carregar_uso()
        self.cliente = httpx.AsyncClient(timeout=timeout)
        self._trava = asyncio.Lock()

    # ---------- contabilidade ----------
    def _carregar_uso(self) -> dict:
        try:
            d = json.loads(self.arquivo_uso.read_text())
            if d.get("dia") == _hoje():
                return d
        except Exception:
            pass
        return {"dia": _hoje(), "req": {}, "tok": {}}

    def _salvar_uso(self):
        self.arquivo_uso.parent.mkdir(parents=True, exist_ok=True)
        self.arquivo_uso.write_text(json.dumps(self.uso))

    def _registrar(self, p: Provedor, tokens: int):
        if self.uso["dia"] != _hoje():
            self.uso = {"dia": _hoje(), "req": {}, "tok": {}}
        self.uso["req"][p.nome] = self.uso["req"].get(p.nome, 0) + 1
        self.uso["tok"][p.nome] = self.uso["tok"].get(p.nome, 0) + tokens
        self._salvar_uso()

    def disponivel(self, p: Provedor, nivel: str, tokens_est: int) -> float:
        """0 se pode chamar agora; senão segundos de espera (inf = esgotado hoje)."""
        if nivel not in p.niveis:
            return float("inf")
        if self.uso["req"].get(p.nome, 0) >= p.rpd:
            return float("inf")
        if p.tpd and self.uso["tok"].get(p.nome, 0) + tokens_est > p.tpd:
            return float("inf")
        agora = time.monotonic()
        if p._pausa_ate > agora:
            return p._pausa_ate - agora
        while p._janela and agora - p._janela[0] > 60:
            p._janela.popleft()
        if len(p._janela) >= p.rpm:
            return 60 - (agora - p._janela[0]) + 0.05
        if p.tpm:
            while p._janela_tok and agora - p._janela_tok[0][0] > 60:
                p._janela_tok.popleft()
            usados = sum(t for _, t in p._janela_tok)
            if usados + tokens_est > p.tpm and p._janela_tok:
                return 60 - (agora - p._janela_tok[0][0]) + 0.05
        return 0.0

    def tem_cota(self, nivel: str = "rapida") -> bool:
        """Algum provedor ainda tem cota hoje para esse nível?"""
        if self.uso["dia"] != _hoje():
            return bool(self.provedores)
        agora = time.monotonic()
        return any(self.disponivel(p, nivel, 1500) != float("inf") and p._pausa_ate - agora < 600
                   for p in self.provedores if nivel in p.niveis)

    def resumo(self) -> str:
        linhas = []
        for p in self.provedores:
            linhas.append(f"{p.nome:12} {p.modelo:40} req hoje {self.uso['req'].get(p.nome,0)}/{p.rpd}"
                          f"  tokens {self.uso['tok'].get(p.nome,0)}" + (f"/{p.tpd}" if p.tpd else ""))
        return "\n".join(linhas) or "(nenhum provedor com chave configurada)"

    # ---------- chamada ----------
    async def completar(self, mensagens: list[dict], nivel: str = "rapida",
                        max_tokens: int = 600, temperatura: float = 0.9,
                        espera_max: float = 120) -> tuple[str, str]:
        """Retorna (texto, nome_do_provedor)."""
        tokens_est = sum(len(m["content"]) for m in mensagens) // 3 + max_tokens
        inicio = time.monotonic()
        while True:
            async with self._trava:
                esperas = [(self.disponivel(p, nivel, tokens_est), i, p) for i, p in enumerate(self.provedores)]
                esperas.sort(key=lambda x: (x[0], x[1]))
                if not esperas or esperas[0][0] == float("inf"):
                    if nivel == "profunda":  # cai para o nível rápido se o profundo acabou
                        nivel = "rapida"
                        continue
                    raise SemCota("todas as cotas gratuitas de hoje acabaram")
                espera, _, p = esperas[0]
                if espera == 0:
                    p._janela.append(time.monotonic())
                    p._janela_tok.append((time.monotonic(), tokens_est))
            if espera > 0:
                if time.monotonic() - inicio + espera > espera_max:
                    raise SemCota(f"espera longa demais ({espera:.0f}s)")
                await asyncio.sleep(min(espera, 10))
                continue
            try:
                texto, tokens = await self._chamar(p, mensagens, max_tokens, temperatura)
                self._registrar(p, tokens)
                return texto, p.nome
            except httpx.HTTPStatusError as e:
                cod = e.response.status_code
                p._pausa_ate = time.monotonic() + (60 if cod == 429 else 20)
                txt = e.response.text.lower()
                if cod == 429 and any(k in txt for k in ("per day", "perday", "daily", "rpd", "tokens per day")):
                    # a cota do DIA acabou de verdade (o contador local pode estar atrás): marca como esgotado
                    self.uso["req"][p.nome] = max(self.uso["req"].get(p.nome, 0), p.rpd)
                    self._salvar_uso()
                    print(f"[LLM] {p.nome}: cota do dia esgotada (informado pelo provedor)", flush=True)
                if cod in (400, 401, 403, 404):
                    # chave inválida ou modelo inexistente: desliga este provedor por 1 hora e avisa
                    p._pausa_ate = time.monotonic() + 3600
                    print(f"[LLM] {p.nome} recusou ({cod}): {e.response.text[:200]} -> desativado por 1h. "
                          f"Rode 'python -m linguagem testar-llm' / 'modelos'.", flush=True)
            except (httpx.TransportError, ValueError):
                p._pausa_ate = time.monotonic() + 15

    async def _chamar(self, p: Provedor, mensagens, max_tokens, temperatura):
        corpo = {"model": p.modelo, "messages": mensagens, "max_tokens": max_tokens,
                 "temperature": temperatura}
        if p.json_mode:
            corpo["response_format"] = {"type": "json_object"}
        corpo.update(p.extra)
        r = await self.cliente.post(p.url, json=corpo,
                                    headers={"Authorization": f"Bearer {p.chave}"})
        r.raise_for_status()
        d = r.json()
        texto = d["choices"][0]["message"].get("content") or ""
        if not texto.strip():
            raise ValueError("resposta vazia")
        uso = d.get("usage") or {}
        tokens = uso.get("total_tokens") or (sum(len(m["content"]) for m in mensagens) + len(texto)) // 3
        return texto, int(tokens)

    async def modelos(self) -> dict[str, list[str]]:
        out = {}
        for p in self.provedores:
            url = p.url.rsplit("/chat/completions", 1)[0] + "/models"
            try:
                r = await self.cliente.get(url, headers={"Authorization": f"Bearer {p.chave}"})
                r.raise_for_status()
                out[p.nome] = sorted(m.get("id", "?") for m in r.json().get("data", []))
            except Exception as e:  # noqa: BLE001
                out[p.nome] = [f"erro: {e}"]
        return out

    async def fechar(self):
        await self.cliente.aclose()


def extrair_json(texto: str) -> dict:
    """Extrai o primeiro objeto JSON de uma resposta (tolera ```json ... ```)."""
    texto = texto.strip()
    try:
        return json.loads(texto)
    except json.JSONDecodeError:
        pass
    m = re.search(r"\{.*\}", texto, re.S)
    if not m:
        raise ValueError("sem JSON na resposta")
    return json.loads(m.group(0))


def de_config(cfg: dict, pasta_dados: Path) -> Roteador:
    """Cria o roteador. Cada provedor aceita várias chaves: VAR, VAR_2, VAR_3... (até 9).
    Atenção: chaves da MESMA conta costumam dividir a mesma cota."""
    provs = []
    for nome, c in cfg.items():
        if not c.get("ativo", True):
            continue
        chaves = [os.environ.get(c["chave_env"])] + [os.environ.get(f"{c['chave_env']}_{i}") for i in range(2, 10)]
        chaves = [k.strip() for k in chaves if k and k.strip()]
        if c.get("uma_conta"):  # várias chaves da MESMA conta dividem a cota: usa só a primeira
            chaves = chaves[:1]
        for i, k in enumerate(chaves, 1):
            provs.append(Provedor(nome=nome if i == 1 else f"{nome}_{i}", url=c["url"], chave_env=c["chave_env"],
                                  modelo=c["modelo"], rpm=c.get("rpm", 10), rpd=c.get("rpd", 1000),
                                  tpd=c.get("tpd", 0), tpm=c.get("tpm", 0),
                                  niveis=tuple(c.get("niveis", ["rapida", "profunda"])),
                                  json_mode=c.get("json_mode", True), chave_valor=k,
                                  extra=dict(c.get("extra") or {})))
    return Roteador(provs, pasta_dados / "uso_llm.json")
