"""Cliente WebSocket da ponte Node (bots Mineflayer)."""
from __future__ import annotations

import asyncio
import json
from typing import Awaitable, Callable

import websockets


class ErroPonte(Exception):
    pass


class Ponte:
    def __init__(self, url: str, ao_evento: Callable[[dict], Awaitable[None]],
                 ao_reconectar: Callable[[], Awaitable[None]] | None = None):
        self.url = url
        self.ao_evento = ao_evento
        self.ao_reconectar = ao_reconectar
        self.fechando = False
        self.ws = None
        self._id = 0
        self._pendentes: dict[int, asyncio.Future] = {}
        self._tarefa = None

    async def conectar(self, tentativas: int = 30):
        for i in range(tentativas):
            try:
                # sem ping: uma pausa longa do Node não derruba a ligação
                self.ws = await websockets.connect(self.url, max_size=2**22, ping_interval=None)
                break
            except OSError:
                if i == tentativas - 1:
                    raise ErroPonte(f"não consegui conectar na ponte em {self.url}. Ela está rodando?")
                await asyncio.sleep(1)
        self._tarefa = asyncio.create_task(self._ler())

    async def _ler(self):
        try:
            async for raw in self.ws:
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if "evento" in msg:
                    asyncio.create_task(self.ao_evento(msg))
                else:
                    # o pedido pode ter sido cancelado (ex.: agente removido no meio de uma ação):
                    # nesse caso a resposta atrasada é só descartada, sem derrubar a leitura
                    f = self._pendentes.pop(msg.get("id"), None)
                    if f is not None and not f.done():
                        f.set_result(msg)
        except websockets.ConnectionClosed:
            pass
        # ligação caiu: falha os pedidos pendentes e tenta religar (a ponte pode ter reiniciado)
        for f in self._pendentes.values():
            if not f.done():
                f.set_exception(ErroPonte("ponte desconectada"))
        self._pendentes.clear()
        if self.fechando:
            return
        print("ponte desconectada; tentando religar...", flush=True)
        while not self.fechando:
            try:
                self.ws = await websockets.connect(self.url, max_size=2**22, ping_interval=None)
                break
            except (OSError, websockets.WebSocketException):  # handshake cortado também
                await asyncio.sleep(3)
        if self.fechando:
            return
        self._tarefa = asyncio.create_task(self._ler())
        if self.ao_reconectar:
            await self.ao_reconectar()

    async def pedir(self, cmd: str, timeout: float = 180, **kw):
        self._id += 1
        meu_id = self._id
        fut = asyncio.get_running_loop().create_future()
        self._pendentes[meu_id] = fut
        try:
            await self.ws.send(json.dumps({"id": meu_id, "cmd": cmd, **kw}, ensure_ascii=False))
        except websockets.ConnectionClosed:
            self._pendentes.pop(meu_id, None)
            raise ErroPonte("ponte desconectada")
        try:
            r = await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            raise ErroPonte(f"{cmd}: sem resposta da ponte")
        finally:
            self._pendentes.pop(meu_id, None)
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
        self.fechando = True
        if self.ws:
            await self.ws.close()
