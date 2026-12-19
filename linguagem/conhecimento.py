"""O que cada agente sabe fabricar.

* Todos nascem sabendo o básico (config `conhecimento.basico`).
* Cada agente também nasce sabendo algumas coisas a mais, sorteadas de uma lista
  (config `conhecimento.extras` e `extras_por_agente`). Assim, cada um sabe algo
  que os outros não sabem, e vale a pena ensinar.
* O resto se aprende:
    - descobrindo sozinho (ação "experiment": mexer nos materiais que tem);
    - vendo alguém por perto fabricar;
    - recebendo o objeto de alguém.
"""
from __future__ import annotations

import random
import time

MADEIRAS = ("pale_oak_", "dark_oak_", "oak_", "spruce_", "birch_", "jungle_", "acacia_", "mangrove_",
            "cherry_", "bamboo_", "crimson_", "warped_")


def canon(item: str) -> str:
    """oak_planks -> planks, spruce_door -> wooden_door... (tipos de madeira contam como o mesmo saber)."""
    item = str(item or "").strip().lower().replace(" ", "_")
    for m in MADEIRAS:
        if item.startswith(m):
            resto = item[len(m):]
            return {"door": "wooden_door", "button": "wooden_button", "pressure_plate": "wooden_pressure_plate",
                    "trapdoor": "wooden_trapdoor", "slab": "wooden_slab", "stairs": "wooden_stairs",
                    "fence": "wooden_fence", "wood": "bark_block"}.get(resto, resto)
    if item.endswith("_bed"):
        return "bed"
    if item in ("wood", "plank"):
        return "planks"
    return item


_SUFIXO = {"bark_block": "wood", "wooden_door": "door", "wooden_button": "button", "wooden_pressure_plate": "pressure_plate",
           "wooden_trapdoor": "trapdoor", "wooden_slab": "slab", "wooden_stairs": "stairs", "wooden_fence": "fence"}


def concretos(item: str) -> list[str]:
    """Nomes reais do jogo que correspondem a um saber (para tentar fabricar)."""
    c = canon(item)
    if c == "bed":
        return ["white_bed"] + [f"{cor}_bed" for cor in ("red", "black", "brown", "gray", "light_gray", "yellow", "orange",
                                                          "lime", "green", "cyan", "light_blue", "blue", "purple",
                                                          "magenta", "pink")]
    suf = _SUFIXO.get(c, c)
    return [c] + [m + suf for m in MADEIRAS]


class Conhecimento:
    def __init__(self, registro, cfg: dict, semente: int = 0):
        self.db = registro.db
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS conhecimento (
          agente TEXT, item TEXT, origem TEXT, t REAL, PRIMARY KEY (agente, item));
        """)
        self.db.commit()
        self.basico = [canon(x) for x in cfg.get("basico", [])]
        self.extras = [canon(x) for x in cfg.get("extras", [])]
        self.n_extras = int(cfg.get("extras_por_agente", 3))
        self.semente = semente

    def iniciar(self, agente: str, so_basico: bool = False):
        """so_basico: novatos (gerações seguintes) nascem só com o básico e aprendem o resto com os mais velhos."""
        if self.db.execute("SELECT 1 FROM conhecimento WHERE agente=? LIMIT 1", (agente,)).fetchone():
            return  # já tem (execução anterior)
        for it in self.basico:
            self.aprender(agente, it, "inato")
        if so_basico:
            return
        rng = random.Random(f"{self.semente}:{agente}")  # sorteio reprodutível
        for it in rng.sample(self.extras, min(self.n_extras, len(self.extras))):
            self.aprender(agente, it, "inato (extra)")

    def sabe(self, agente: str, item: str) -> bool:
        return bool(self.db.execute("SELECT 1 FROM conhecimento WHERE agente=? AND item=?",
                                    (agente, canon(item))).fetchone())

    def aprender(self, agente: str, item: str, origem: str) -> bool:
        c = canon(item)
        if not c or self.sabe(agente, c):
            return False
        self.db.execute("INSERT INTO conhecimento (agente,item,origem,t) VALUES (?,?,?,?)",
                        (agente, c, origem, time.time()))
        self.db.commit()
        return True

    def lista(self, agente: str) -> list[str]:
        return [r[0] for r in self.db.execute("SELECT item FROM conhecimento WHERE agente=? ORDER BY t", (agente,))]
