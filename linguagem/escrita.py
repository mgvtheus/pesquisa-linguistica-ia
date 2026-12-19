"""Sistema de escrita inventado pelos agentes.

* Um agente desenha um glifo numa grade 8x8 ('#' = tinta, '.' = vazio).
* O glifo recebe um código Unicode da área de uso privado (U+E000...) e um nome
  neutro (G1, G2...), que é como os agentes o "veem" nas placas.
* Geramos um resource pack com uma fonte bitmap, para que os glifos apareçam de
  verdade em placas dentro do jogo (você só precisa ativar o pack e apertar F3+T).
* Glifos quase idênticos a letras latinas são marcados (não bloqueados) para análise.
"""
from __future__ import annotations

import io
import json
import re
import time
import zipfile
from functools import lru_cache
from pathlib import Path

BASE_PUA = 0xE000
TAM = 8
FORMATO_PACK = 75  # Minecraft 1.21.11


def normalizar_bitmap(linhas) -> list[str] | None:
    if isinstance(linhas, str):
        linhas = [l for l in re.split(r"[\n/|]", linhas) if l.strip()]
    if not isinstance(linhas, list) or len(linhas) != TAM:
        return None
    out = []
    for l in linhas:
        l = str(l).strip().replace(" ", "")
        l = "".join("#" if c in "#X1█■*@" else "." for c in l)
        if len(l) != TAM:
            return None
        out.append(l)
    tinta = sum(l.count("#") for l in out)
    if tinta < 3 or tinta > 56:
        return None
    return out


def _recortar(bits: list[list[int]]):
    ys = [y for y, l in enumerate(bits) if any(l)]
    xs = [x for x in range(len(bits[0])) if any(l[x] for l in bits)]
    if not ys:
        return None
    return [l[min(xs):max(xs) + 1] for l in bits[min(ys):max(ys) + 1]]


def _reamostrar(bits, n=TAM):
    h, w = len(bits), len(bits[0])
    return tuple(tuple(bits[min(h - 1, int(y * h / n))][min(w - 1, int(x * w / n))] for x in range(n)) for y in range(n))


@lru_cache(maxsize=1)
def _letras():
    """Formas normalizadas de letras e algarismos latinos (para recusar cópias)."""
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return {}
    fonte = ImageFont.load_default(size=16) if hasattr(ImageFont, "load_default") else None
    formas = {}
    for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789":
        im = Image.new("1", (24, 24), 0)
        ImageDraw.Draw(im).text((2, 0), c, fill=1, font=fonte)
        bits = [[im.getpixel((x, y)) for x in range(24)] for y in range(24)]
        r = _recortar(bits)
        if r:
            formas[c] = _reamostrar(r)
    return formas


def _cobertura(a, b) -> float:
    pa = [(y, x) for y in range(TAM) for x in range(TAM) if a[y][x]]
    if not pa:
        return 0.0
    ok = sum(1 for y, x in pa if any(b[yy][xx] for yy in range(max(0, y - 1), min(TAM, y + 2))
                                     for xx in range(max(0, x - 1), min(TAM, x + 2))))
    return ok / len(pa)


def parece_letra(bitmap: list[str]) -> str | None:
    """Letra/algarismo latino mais parecido, se a forma for quase idêntica.

    Não bloqueia (formas simples sempre lembram alguma letra); só marca,
    para medir depois quanto a escrita copia o alfabeto latino.
    """
    bits = [[1 if c == "#" else 0 for c in l] for l in bitmap]
    if sum(map(sum, bits)) < 8:
        return None
    r = _recortar(bits)
    if not r:
        return None
    g = _reamostrar(r)
    melhor = max(((min(_cobertura(g, f), _cobertura(f, g)), c) for c, f in _letras().items()), default=(0, None))
    return melhor[1] if melhor[0] >= 0.97 else None


class Escrita:
    def __init__(self, registro, pasta_saida: Path, pastas_resourcepacks: list[Path] | None = None):
        self.db = registro.db
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS glifos (
          id INTEGER PRIMARY KEY, codigo INTEGER UNIQUE, criador TEXT, civ TEXT,
          bitmap TEXT UNIQUE, intencao TEXT, t REAL, parece_latina TEXT);
        """)
        self.db.commit()
        self.pasta_saida = pasta_saida
        self.pastas_rp = [p for p in (pastas_resourcepacks or []) if p]

    # ---------- glifos ----------
    def criar(self, criador: str, civ: str, bitmap, intencao: str) -> tuple[bool, str]:
        b = normalizar_bitmap(bitmap)
        if not b:
            return False, "glyph must be exactly 8 rows of 8 characters ('#' ink, '.' empty), with some ink"
        letra = parece_letra(b)
        txt = "\n".join(b)
        ja = self.db.execute("SELECT id FROM glifos WHERE bitmap=?", (txt,)).fetchone()
        if ja:
            return True, f"G{ja[0]}"
        n = self.db.execute("SELECT COUNT(*) FROM glifos").fetchone()[0]
        cur = self.db.execute("INSERT INTO glifos (codigo,criador,civ,bitmap,intencao,t,parece_latina) VALUES (?,?,?,?,?,?,?)",
                              (BASE_PUA + n, criador, civ, txt, intencao[:200], time.time(), letra))
        self.db.commit()
        self.gerar_pack()
        return True, f"G{cur.lastrowid}"

    def todos(self) -> list[dict]:
        cur = self.db.execute("SELECT id,codigo,criador,civ,bitmap,intencao,t,parece_latina FROM glifos ORDER BY id")
        return [dict(id=r[0], codigo=r[1], criador=r[2], civ=r[3], bitmap=r[4].split("\n"), intencao=r[5], t=r[6],
                     parece_latina=r[7])
                for r in cur.fetchall()]

    def _por_id(self) -> dict[int, dict]:
        return {g["id"]: g for g in self.todos()}

    def texto_de_ids(self, ids) -> str | None:
        """['G1','G2','_','G3'] -> caracteres PUA ('_' = espaço)."""
        mapa = self._por_id()
        out = []
        for t in ids:
            t = str(t).strip()
            if t in ("_", " ", "space"):
                out.append(" ")
                continue
            m = re.fullmatch(r"[Gg]?(\d+)", t)
            if not m or int(m.group(1)) not in mapa:
                return None
            out.append(chr(mapa[int(m.group(1))]["codigo"]))
        return "".join(out) if out else None

    def ids_de_texto(self, texto: str) -> str:
        """Caracteres PUA -> 'G1 G2 _ G3' (como os agentes percebem uma placa)."""
        por_cod = {g["codigo"]: g["id"] for g in self.todos()}
        partes = []
        for c in texto:
            if c == " ":
                partes.append("_")
            elif ord(c) in por_cod:
                partes.append(f"G{por_cod[ord(c)]}")
            else:
                partes.append("?")
        return " ".join(partes)

    def formas(self, ids: list[int]) -> str:
        mapa = self._por_id()
        return "\n".join(f"G{i}:\n" + "\n".join(mapa[i]["bitmap"]) for i in ids if i in mapa)

    # ---------- resource pack ----------
    def gerar_pack(self) -> Path:
        from PIL import Image

        gl = self.todos()
        por_linha = 16
        linhas = max(1, (len(gl) + por_linha - 1) // por_linha)
        img = Image.new("RGBA", (por_linha * TAM, linhas * TAM), (0, 0, 0, 0))
        chars = []
        for li in range(linhas):
            row = ""
            for co in range(por_linha):
                k = li * por_linha + co
                if k < len(gl):
                    g = gl[k]
                    row += chr(g["codigo"])
                    for y, l in enumerate(g["bitmap"]):
                        for x, c in enumerate(l):
                            if c == "#":
                                img.putpixel((co * TAM + x, li * TAM + y), (255, 255, 255, 255))
                else:
                    row += "\u0000"
            chars.append(row)
        png = io.BytesIO()
        img.save(png, "PNG")
        fonte = {"providers": [
            {"type": "reference", "id": "minecraft:include/space"},
            {"type": "bitmap", "file": "minecraft:font/glifos.png", "ascent": 7, "height": 8, "chars": chars},
            {"type": "reference", "id": "minecraft:include/default"},
            {"type": "reference", "id": "minecraft:include/unifont"},
        ]}
        meta = {"pack": {"description": "Escrita inventada pelos agentes", "pack_format": FORMATO_PACK,
                         "min_format": FORMATO_PACK, "max_format": 999}}
        self.pasta_saida.mkdir(parents=True, exist_ok=True)
        destino = self.pasta_saida / "escrita_agentes.zip"
        with zipfile.ZipFile(destino, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("pack.mcmeta", json.dumps(meta, ensure_ascii=False, indent=1))
            z.writestr("assets/minecraft/font/default.json", json.dumps(fonte, ensure_ascii=False))
            z.writestr("assets/minecraft/textures/font/glifos.png", png.getvalue())
        for p in self.pastas_rp:
            try:
                if p.is_dir():
                    (p / "escrita_agentes.zip").write_bytes(destino.read_bytes())
            except OSError:
                pass
        return destino
