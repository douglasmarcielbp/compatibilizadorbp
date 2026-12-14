"""Leitura da configuração de um empreendimento (projetos/<codigo>/)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


@dataclass
class Empreendimento:
    pasta: Path
    config: dict
    predios: dict = field(default_factory=dict)

    @property
    def codigo(self) -> str:
        return self.config.get("codigo", self.pasta.name)

    @property
    def saida(self) -> Path:
        p = self.pasta / "saida"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def entrada(self) -> Path:
        return self.pasta / "entrada"

    @property
    def pavimentos(self) -> list[dict]:
        return self.config["pavimentos"]

    @property
    def centro(self) -> tuple[float, float]:
        cx, cy = self.config.get("centro_local_ifc", [0.0, 0.0])
        return float(cx), float(cy)

    @property
    def torres(self) -> list[dict]:
        return self.predios.get("torres", [])

    def tolerancia(self, nome: str, padrao=None):
        return self.config.get("tolerancias", {}).get(nome, padrao)

    def arquivo(self, chave: str) -> Path | None:
        rel = self.config.get("arquivos", {}).get(chave)
        if not rel:
            return None
        p = self.pasta / rel
        return p if p.exists() else None


def carregar(codigo_ou_pasta: str | Path) -> Empreendimento:
    pasta = Path(codigo_ou_pasta)
    if not pasta.is_dir():
        pasta = RAIZ / "projetos" / str(codigo_ou_pasta)
    config = json.loads((pasta / "config.json").read_text(encoding="utf-8"))
    predios_p = pasta / "predios.json"
    predios = json.loads(predios_p.read_text(encoding="utf-8")) if predios_p.exists() else {}
    return Empreendimento(pasta=pasta, config=config, predios=predios)
