"""Cliente RCON mínimo (para mandar comandos ao servidor: pausar o tempo, teleportar...)."""
from __future__ import annotations

import socket
import struct


class RCON:
    def __init__(self, host: str, porta: int, senha: str, timeout: float = 5):
        self.host, self.porta, self.senha, self.timeout = host, porta, senha, timeout
        self.sock: socket.socket | None = None
        self._id = 0

    def _enviar(self, tipo: int, corpo: str) -> tuple[int, str]:
        self._id += 1
        dados = struct.pack("<ii", self._id, tipo) + corpo.encode("utf-8") + b"\x00\x00"
        self.sock.sendall(struct.pack("<i", len(dados)) + dados)
        tam = struct.unpack("<i", self._ler(4))[0]
        resp = self._ler(tam)
        rid, _ = struct.unpack("<ii", resp[:8])
        return rid, resp[8:-2].decode("utf-8", "replace")

    def _ler(self, n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            parte = self.sock.recv(n - len(buf))
            if not parte:
                raise ConnectionError("RCON fechou a conexão")
            buf += parte
        return buf

    def conectar(self):
        self.sock = socket.create_connection((self.host, self.porta), timeout=self.timeout)
        rid, _ = self._enviar(3, self.senha)
        if rid == -1:
            raise PermissionError("senha RCON errada")

    def comando(self, cmd: str) -> str:
        if self.sock is None:
            self.conectar()
        try:
            return self._enviar(2, cmd)[1]
        except OSError:
            self.sock = None
            self.conectar()
            return self._enviar(2, cmd)[1]

    def fechar(self):
        if self.sock:
            self.sock.close()
            self.sock = None
