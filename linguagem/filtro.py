"""Filtro leve contra línguas existentes.

Decisão do projeto: palavras soltas parecidas com palavras reais são permitidas
(ex.: "madeira" = /wʊd/ tudo bem). O que se bloqueia é uma FRASE que seja
claramente de uma língua existente:
  * 2 ou mais palavras seguidas reconhecíveis da mesma língua, ou
  * metade ou mais das palavras (com 3+ palavras) reconhecíveis da mesma língua.

Como funciona: o IPA é "romanizado" de forma grosseira e comparado com as
palavras mais frequentes de várias línguas, também reduzidas a uma chave
fonética simples. É heurístico; um juiz LLM pode complementar depois.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

from . import ipa

LINGUAS_PADRAO = ("en", "pt", "es", "fr", "de", "it", "nl", "pl", "tr", "id")

# IPA -> grafia aproximada (ordem importa: dígrafos primeiro)
_IPA_ROMANO = [
    ("t͡ʃ", "ch"), ("tʃ", "ch"), ("d͡ʒ", "j"), ("dʒ", "j"), ("t͡s", "ts"),
    ("ʃ", "sh"), ("ʒ", "j"), ("θ", "th"), ("ð", "th"), ("ŋ", "ng"), ("ɲ", "nh"),
    ("ʎ", "lh"), ("ɹ", "r"), ("ɾ", "r"), ("ʁ", "r"), ("ʀ", "r"), ("r", "r"), ("ɻ", "r"),
    ("χ", "h"), ("x", "h"), ("ħ", "h"), ("ɦ", "h"), ("ç", "h"),
    ("ɛ", "e"), ("ə", "e"), ("ɚ", "er"), ("ɝ", "er"), ("ɜ", "er"), ("ɐ", "a"),
    ("ɔ", "o"), ("ɒ", "o"), ("ɑ", "a"), ("æ", "a"), ("ʌ", "u"), ("ɪ", "i"), ("ʊ", "u"),
    ("ʏ", "u"), ("ø", "o"), ("œ", "o"), ("ɨ", "i"), ("ʉ", "u"), ("ɯ", "u"), ("ɤ", "o"),
    ("ɡ", "g"), ("ɣ", "g"), ("β", "b"), ("ɸ", "f"), ("ʋ", "v"), ("ɱ", "m"), ("ɳ", "n"),
    ("ɫ", "l"), ("ɬ", "l"), ("ʔ", ""), ("j", "i"), ("w", "u"),
]


def _sem_acentos(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if not unicodedata.combining(c))


def chave(s: str) -> str:
    """Chave fonética grosseira, igual para grafia comum e IPA romanizado."""
    s = _sem_acentos(s.lower())
    for a, b in [("ph", "f"), ("ck", "k"), ("qu", "k"), ("q", "k"), ("c", "k"),
                 ("sch", "sh"), ("ch", "sh"), ("x", "ks"), ("y", "i"), ("w", "u"),
                 ("z", "s"), ("h", ""), ("oo", "u"), ("ee", "i"), ("ou", "u"), ("ea", "i")]:
        s = s.replace(a, b)
    s = re.sub(r"[^a-z]", "", s)
    s = re.sub(r"(.)\1+", r"\1", s)  # letras dobradas
    return s


def romanizar(palavra_ipa: str) -> str:
    s = palavra_ipa
    for ch in "ˈˌːˑ.‿͡":
        s = s.replace(ch, "")
    for a, b in _IPA_ROMANO:
        s = s.replace(a, b)
    s = "".join(c for c in unicodedata.normalize("NFD", s) if not unicodedata.combining(c))
    s = "".join(c for c in s if "a" <= c <= "z")
    return s


@lru_cache(maxsize=None)
def _dicionario(lingua: str, n: int) -> frozenset[str]:
    from wordfreq import top_n_list

    chaves = set()
    for w in top_n_list(lingua, n):
        k = chave(w)
        if len(k) >= 3:
            chaves.add(k)
    return frozenset(chaves)


@dataclass
class ResultadoFiltro:
    permitido: bool
    lingua: str | None = None
    reconhecidas: list[str] | None = None
    motivo: str = ""


def verificar(texto_ipa: str, linguas=LINGUAS_PADRAO, n: int = 5000) -> ResultadoFiltro:
    ws = ipa.palavras(texto_ipa)
    if not ws:
        return ResultadoFiltro(True)
    chaves = [chave(romanizar(w)) for w in ws]
    for lg in linguas:
        dic = _dicionario(lg, n)
        marc = [len(k) >= 3 and k in dic for k in chaves]
        seguidas = max_seq = 0
        for m in marc:
            seguidas = seguidas + 1 if m else 0
            max_seq = max(max_seq, seguidas)
        total = sum(marc)
        if max_seq >= 2 or (len(ws) >= 3 and total / len(ws) >= 0.5):
            rec = [w for w, m in zip(ws, marc) if m]
            return ResultadoFiltro(False, lg, rec, f"parece frase em '{lg}'")
    return ResultadoFiltro(True)
