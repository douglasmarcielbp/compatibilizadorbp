"""IFC de qualquer disciplina vira camada 3D no visualizador (saida/<disciplina>.json + .b64.txt)."""
from __future__ import annotations

from pathlib import Path

from pipeline.binario import Pacote
from pipeline.config import Empreendimento
from pipeline.ifc_leitor import ler_ifc
from pipeline.processar import _agrupar_malhas, _exportar_malhas, _exportar_segmentos

NOMES = {"ARQ": "arquitetura", "EST": "estrutura", "HID": "hidrossanitaria", "ELE": "eletrica",
         "CLI": "climatizacao", "IMP": "implantacao_ifc"}


def ifc_para_camada(emp: Empreendimento, caminho: Path, codigo_disc: str) -> dict:
    nome = NOMES.get(codigo_disc, codigo_disc.lower())
    els = ler_ifc(caminho, nome, emp.pavimentos)
    pac = Pacote(nome)
    _exportar_segmentos(pac, [e for e in els if e.eixo is not None], lambda e: e.sistema or e.categoria,
                        emp.centro, emp.pavimentos)
    outros = [e for e in els if e.eixo is None]
    _exportar_malhas(pac, _agrupar_malhas(outros, lambda e: (e.categoria, e.pavimento), emp.centro, emp.pavimentos),
                     emp.centro, emp.pavimentos, "peca:" if nome != "arquitetura" else "")
    pac.gravar(emp.saida, {"pavimentos": emp.pavimentos, "fonte": caminho.name})
    return {"disciplina": nome, "elementos": len(els)}
