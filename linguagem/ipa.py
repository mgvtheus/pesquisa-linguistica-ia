"""Validação de enunciados em IPA.

Regra do mundo: no chat só passam símbolos do Alfabeto Fonético Internacional.
Qualquer som humano é permitido (inventário livre), mas nenhum outro caractere.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field

# Letras latinas minúsculas simples também são símbolos IPA (p, t, k, a, i...).
_BASICO = set("abcdefghijklmnopqrstuvwxyz")

# Símbolos IPA fora dos blocos principais.
_EXTRA = set(
    "æçðøħŋœθβχɸʘǀǁǂǃɱɲɳɴʙʀʁʔʕʡʢɕʑɧʍɥʜʟɮɬɺɻɽɾʎʟɰɦɣɤɥɯɵɘɞɜɛɐɑɒɔəɚɝɨʉɪʏʊʌʃʒʂʐʝçʎ"
    "ꜛꜜ↗↘‿|‖.ˈˌːˑ˞"
    "ᵝᶿˠˤʰʷʲⁿˡᵑᵐ"
)


def _em_bloco(c: str) -> bool:
    o = ord(c)
    return (
        0x0250 <= o <= 0x02AF  # Extensões IPA
        or 0x02B0 <= o <= 0x02FF  # Letras modificadoras (ʰ ʷ ˈ ˌ ː tons ˥˦˧˨˩)
        or 0x0300 <= o <= 0x036F  # Diacríticos combinantes (nasal, desvozeado, etc.)
        or 0x1D00 <= o <= 0x1DBF  # Extensões fonéticas
        or 0x1DC0 <= o <= 0x1DFF  # Diacríticos suplementares
    )


def caractere_valido(c: str) -> bool:
    return c == " " or c in _BASICO or c in _EXTRA or _em_bloco(c)


@dataclass
class ResultadoIPA:
    valido: bool
    texto: str
    invalidos: list[str] = field(default_factory=list)
    motivo: str = ""


def normalizar(texto: str) -> str:
    """Remove barras/colchetes de transcrição e espaços extras; NFC."""
    t = unicodedata.normalize("NFC", texto.strip())
    for ch in "/[]\u0361\u035c":  # barras de transcrição e laços (t͡ʃ = tʃ: o mesmo som, uma só grafia)
        t = t.replace(ch, "")
    return " ".join(t.split())


def validar(texto: str, max_len: int = 200) -> ResultadoIPA:
    t = normalizar(texto)
    if not t:
        return ResultadoIPA(False, t, motivo="vazio")
    if len(t) > max_len:
        return ResultadoIPA(False, t, motivo=f"longo demais (>{max_len})")
    # Decompor para checar diacríticos separadamente (ex.: ã = a + ◌̃).
    invalidos = sorted({c for c in unicodedata.normalize("NFD", t) if not caractere_valido(c)})
    if invalidos:
        return ResultadoIPA(False, t, invalidos, "símbolos fora do IPA")
    if not any(c.isalpha() for c in t):
        return ResultadoIPA(False, t, motivo="sem nenhum som")
    return ResultadoIPA(True, t)


def palavras(texto: str) -> list[str]:
    """Divide em palavras, ignorando marcas prosódicas soltas."""
    out = []
    for w in normalizar(texto).replace("‖", " ").replace("|", " ").split():
        w = w.strip(".")
        if any(c.isalpha() for c in w):
            out.append(w)
    return out
