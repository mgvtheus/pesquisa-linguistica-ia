"""Registro de tudo que acontece, em SQLite, para análise depois."""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

ESQUEMA = """
CREATE TABLE IF NOT EXISTS enunciados (
  id INTEGER PRIMARY KEY, t REAL, agente TEXT, civ TEXT, texto TEXT,
  aceito INTEGER, motivo TEXT, intencao TEXT, x INTEGER, y INTEGER, z INTEGER);
CREATE TABLE IF NOT EXISTS ouvidos (
  id INTEGER PRIMARY KEY, t REAL, ouvinte TEXT, falante TEXT, texto TEXT, distancia REAL, percebido INTEGER);
CREATE TABLE IF NOT EXISTS decisoes (
  id INTEGER PRIMARY KEY, t REAL, agente TEXT, provedor TEXT, nivel TEXT, resposta TEXT);
CREATE TABLE IF NOT EXISTS acoes (
  id INTEGER PRIMARY KEY, t REAL, agente TEXT, acao TEXT, ok INTEGER, resultado TEXT);
CREATE TABLE IF NOT EXISTS eventos (
  id INTEGER PRIMARY KEY, t REAL, agente TEXT, tipo TEXT, dados TEXT);
CREATE TABLE IF NOT EXISTS lexico (
  agente TEXT, forma TEXT, significado TEXT, confianca REAL, atualizado REAL,
  PRIMARY KEY (agente, forma));
CREATE TABLE IF NOT EXISTS execucoes (
  id INTEGER PRIMARY KEY, inicio REAL, fim REAL, config TEXT, codigo TEXT);
CREATE TABLE IF NOT EXISTS memorias (
  id INTEGER PRIMARY KEY, t REAL, agente TEXT, tipo TEXT, texto TEXT, importancia REAL);
"""


class Registro:
    def __init__(self, caminho: Path):
        caminho.parent.mkdir(parents=True, exist_ok=True)
        self.caminho = caminho
        self.db = sqlite3.connect(caminho, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(ESQUEMA)
        self.db.commit()

    def _ins(self, sql: str, *args):
        self.db.execute(sql, args)
        self.db.commit()

    def enunciado(self, agente, civ, texto, aceito, motivo, intencao, pos):
        self._ins("INSERT INTO enunciados (t,agente,civ,texto,aceito,motivo,intencao,x,y,z) VALUES (?,?,?,?,?,?,?,?,?,?)",
                  time.time(), agente, civ, texto, int(aceito), motivo, intencao,
                  pos.get("x"), pos.get("y"), pos.get("z"))

    def ouvido(self, ouvinte, falante, texto, distancia, percebido):
        self._ins("INSERT INTO ouvidos (t,ouvinte,falante,texto,distancia,percebido) VALUES (?,?,?,?,?,?)",
                  time.time(), ouvinte, falante, texto, distancia, int(percebido))

    def decisao(self, agente, provedor, nivel, resposta):
        self._ins("INSERT INTO decisoes (t,agente,provedor,nivel,resposta) VALUES (?,?,?,?,?)",
                  time.time(), agente, provedor, nivel, resposta)

    def acao(self, agente, acao: dict, ok: bool, resultado):
        self._ins("INSERT INTO acoes (t,agente,acao,ok,resultado) VALUES (?,?,?,?,?)",
                  time.time(), agente, json.dumps(acao, ensure_ascii=False), int(ok), str(resultado))

    def evento(self, agente, tipo, dados):
        self._ins("INSERT INTO eventos (t,agente,tipo,dados) VALUES (?,?,?,?)",
                  time.time(), agente, tipo, json.dumps(dados, ensure_ascii=False))

    def memoria(self, agente, tipo, texto, importancia):
        self._ins("INSERT INTO memorias (t,agente,tipo,texto,importancia) VALUES (?,?,?,?,?)",
                  time.time(), agente, tipo, texto, importancia)

    def memorias(self, agente, limite=500):
        cur = self.db.execute("SELECT t,tipo,texto,importancia FROM memorias WHERE agente=? ORDER BY id DESC LIMIT ?",
                              (agente, limite))
        return [dict(t=r[0], tipo=r[1], texto=r[2], importancia=r[3]) for r in cur.fetchall()][::-1]

    def lexico_atualizar(self, agente, forma, significado, confianca):
        self._ins("INSERT INTO lexico (agente,forma,significado,confianca,atualizado) VALUES (?,?,?,?,?) "
                  "ON CONFLICT(agente,forma) DO UPDATE SET significado=excluded.significado, "
                  "confianca=excluded.confianca, atualizado=excluded.atualizado",
                  agente, forma, significado, confianca, time.time())

    def lexico_confianca(self, agente, forma):
        r = self.db.execute("SELECT confianca FROM lexico WHERE agente=? AND forma=?", (agente, forma)).fetchone()
        return r[0] if r else None

    def lexico(self, agente) -> list[dict]:
        cur = self.db.execute("SELECT forma,significado,confianca FROM lexico WHERE agente=? ORDER BY confianca DESC",
                              (agente,))
        return [dict(forma=r[0], significado=r[1], confianca=r[2]) for r in cur.fetchall()]
