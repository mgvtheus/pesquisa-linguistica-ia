"""Cliente WebSocket da ponte Node (bots Mineflayer)."""
from __future__ import annotations

import asyncio
import json
from typing import Awaitable, Callable

import websockets


class ErroPonte(Exception):
    pass


class Ponte:
    def __init__(self, url: str, ao_evento: Callable[[dict], Awaitable[None]]):
        self.url = url
        self.ao_evento = ao_evento
        self.ws = None
        self._id = 0
        self._pendentes: dict[int, asyncio.Future] = {}
        self._tarefa = None

    async def conectar(self, tentativas: int = 30):
        for i in range(tentativas):
            try:
                self.ws = await websockets.connect(self.url, max_size=2**22)
                break
            except OSError:
                if i == tentativas - 1:
                    raise ErroPonte(f"não consegui conectar na ponte em {self.url}. Ela está rodando?")
                await asyncio.sleep(1)
        self._tarefa = asyncio.create_task(self._ler())

    async def _ler(self):
        async for raw in self.ws:
            msg = json.loads(raw)
            if "evento" in msg:
                asyncio.create_task(self.ao_evento(msg))
            elif msg.get("id") in self._pendentes:
                self._pendentes.pop(msg["id"]).set_result(msg)

    async def pedir(self, cmd: str, timeout: float = 180, **kw):
        self._id += 1
        fut = asyncio.get_running_loop().create_future()
        self._pendentes[self._id] = fut
        await self.ws.send(json.dumps({"id": self._id, "cmd": cmd, **kw}, ensure_ascii=False))
        try:
            r = await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            self._pendentes.pop(self._id, None)
            raise ErroPonte(f"{cmd}: sem resposta da ponte")
        if not r.get("ok"):
            raise ErroPonte(r.get("erro", "erro desconhecido"))
        return r.get("resultado")

    async def criar(self, agente, host, porta, versao):
        return await self.pedir("criar", agente=agente, host=host, porta=porta, versao=versao)

    async def estado(self, agente):
        return await self.pedir("estado", agente=agente, timeout=20)

    async def acao(self, agente, acao: dict):
        try:
            return await self.pedir("acao", agente=agente, acao=acao, timeout=90)
        except ErroPonte as e:
            if "sem resposta" in str(e):  # ação travou: manda parar
                try:
                    await self.pedir("acao", agente=agente, acao={"tipo": "parar"}, timeout=10)
                except ErroPonte:
                    pass
            raise

    async def fechar(self):
        if self.ws:
            await self.ws.close()
