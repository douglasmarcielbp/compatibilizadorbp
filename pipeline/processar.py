"""Orquestra o pipeline de um empreendimento.

Uso:
    python -m pipeline.processar qd24            # usa os arquivos de config.json (entrada/)
    python -m pipeline.processar qd24 --exemplo  # gera e usa os IFC/DXF de exemplo

Saída em projetos/<codigo>/saida/: <disciplina>.json + <disciplina>.b64.txt, implantacao.json,
apontamentos.json, quantitativos.json e Quantitativos_*.xlsx.
"""
from __future__ import annotations

import argparse
import json
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

from . import apontamentos as apt
from . import quantitativos as qt
from . import regras
from .binario import Pacote
from .config import RAIZ, Empreendimento, carregar
from .coordenadas import ifc_para_cena, indice_pavimento
from .ifc_leitor import Elemento, classificar_eletrica, ler_ifc
from .implantacao import ler_pdf_implantacao, ler_terraplanagem

CORES = {
    # arquitetura
    "parede": "#e8e4dc", "laje": "#b9b6b0", "janela": "#3a3f47", "porta": "#8a6a4a", "louças": "#ffffff",
    "guarda-corpo": "#8c9399", "escada": "#c8c4bc", "revestimento": "#d9d2c5", "ambiente": "#cfe3f5",
    # hidrossanitária por sistema
    "água": "#2f80ed", "esgoto": "#8b5a2b", "sabão": "#9b51e0", "gordura": "#f2994a",
    "ventilação": "#27ae60", "pluvial": "#56ccf2", "dreno do ar": "#6fcf97", "sem sistema": "#828282",
    "registro": "#d4af37", "conexão": "#9aa0a6", "hidrômetro": "#1f2a44", "caixa": "#5f6b7a",
    # elétrica
    "eletroduto": "#d9a400", "eletrocalha": "#27ae60", "pead": "#4f4f4f", "quadro": "#2f5bd3",
    "tomada 20A": "#eb5757", "tomada": "#f2994a", "comando": "#bb6bd9", "força": "#f2c94c", "dados": "#56ccf2",
}


def _log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


def _agrupar_malhas(els: list[Elemento], chave_fn, centro, pavs) -> dict:
    grupos = defaultdict(list)
    for el in els:
        grupos[chave_fn(el)].append(el)
    return grupos


def _exportar_malhas(pac: Pacote, grupos: dict, centro, pavs, prefixo=""):
    for (cat, pav), lista in sorted(grupos.items(), key=lambda kv: (kv[0][0], indice_pavimento(kv[0][1], pavs))):
        pos, idx, nomes, base, tri = [], [], [], 0, 0
        for el in lista:
            pos.append(ifc_para_cena(el.verts, centro))
            idx.append(el.faces + base)
            nomes.append([tri, len(el.faces), el.nome or el.classe, el.guid])
            base += len(el.verts)
            tri += len(el.faces)
        pac.adicionar_malha(f"{prefixo}{cat}|{pav}", np.vstack(pos), np.vstack(idx),
                            categoria=cat, pavimento=pav, pav_idx=indice_pavimento(pav, pavs),
                            cor=CORES.get(cat, "#999999"), elementos=nomes)


def _exportar_segmentos(pac: Pacote, segs: list[Elemento], chave_fn, centro, pavs):
    grupos = defaultdict(list)
    for s in segs:
        if s.eixo is not None and not s.nao_usar:
            grupos[(chave_fn(s), s.pavimento)].append(s)
    for (cat, pav), lista in grupos.items():
        seg = np.stack([ifc_para_cena(s.eixo, centro) for s in lista])
        raios = np.array([max(s.diametro_mm or 20, 10) / 2000 for s in lista])
        nomes = [[i, 1, f"{s.nome} Ø{s.diametro_mm}", s.guid] for i, s in enumerate(lista)]
        pac.adicionar_tubos(f"{cat}|{pav}", seg, raios, categoria=cat, pavimento=pav,
                            pav_idx=indice_pavimento(pav, pavs), cor=CORES.get(cat, "#999999"), elementos=nomes)


def _arquivos(emp: Empreendimento, exemplo: bool) -> dict:
    if exemplo:
        from .exemplo import gerar_tudo
        pasta = gerar_tudo(emp.pasta / "entrada" / "exemplo")
        return {"arquitetura": pasta / "exemplo_ARQ.ifc", "hidrossanitaria": pasta / "exemplo_HDS.ifc",
                "eletrica": pasta / "exemplo_ELE.ifc", "terraplanagem": pasta / "exemplo_TERRAPLANAGEM.dxf"}
    return {k: emp.arquivo(k) for k in emp.config.get("arquivos", {})}


def processar(codigo: str | Path, exemplo: bool = False, destino_demo: Path | None = None,
              arquivos: dict | None = None, log=None) -> dict:
    """`arquivos` (opcional) substitui o mapa de config.json: {"arquitetura": Path, ...}."""
    global _log
    if log:
        _log = log
    emp = carregar(codigo)
    arqs = arquivos if arquivos is not None else _arquivos(emp, exemplo)
    pavs, centro, saida = emp.pavimentos, emp.centro, emp.saida
    resumo = {"empreendimento": emp.config["empreendimento"], "exemplo": exemplo, "disciplinas": {},
              "gerado_em": time.strftime("%Y-%m-%d %H:%M")}
    interf: list[regras.Interferencia] = []
    quant: dict[str, list] = {}

    arq, hid, ele = [], [], []
    metros_ele_laje = 0.0
    if arqs.get("arquitetura"):
        _log("Arquitetura: lendo IFC")
        arq = ler_ifc(arqs["arquitetura"], "arquitetura", pavs)
        pac = Pacote("arquitetura")
        _exportar_malhas(pac, _agrupar_malhas(arq, lambda e: (e.categoria, e.pavimento), centro, pavs), centro, pavs)
        pac.gravar(saida, {"pavimentos": pavs, "fonte": Path(arqs["arquitetura"]).name})
        resumo["disciplinas"]["arquitetura"] = len(arq)
    if arqs.get("hidrossanitaria"):
        _log("Hidrossanitária: lendo IFC")
        hid = ler_ifc(arqs["hidrossanitaria"], "hidrossanitaria", pavs)
        pac = Pacote("hidrossanitaria")
        _exportar_segmentos(pac, [e for e in hid if e.eixo is not None], lambda e: e.sistema or "sem sistema", centro, pavs)
        pecas = [e for e in hid if e.eixo is None and not e.nao_usar]
        _exportar_malhas(pac, _agrupar_malhas(pecas, lambda e: (e.categoria, e.pavimento), centro, pavs), centro, pavs, "peca:")
        pac.gravar(saida, {"pavimentos": pavs, "fonte": Path(arqs["hidrossanitaria"]).name})
        resumo["disciplinas"]["hidrossanitaria"] = len(hid)
    if arqs.get("eletrica"):
        _log("Elétrica: lendo IFC")
        ele = ler_ifc(arqs["eletrica"], "eletrica", pavs)
        pac = Pacote("eletrica")
        _exportar_segmentos(pac, [e for e in ele if e.eixo is not None], classificar_eletrica, centro, pavs)
        pecas = [e for e in ele if e.eixo is None]
        _exportar_malhas(pac, _agrupar_malhas(pecas, lambda e: (classificar_eletrica(e), e.pavimento), centro, pavs), centro, pavs, "peca:")
        pac.gravar(saida, {"pavimentos": pavs, "fonte": Path(arqs["eletrica"]).name})
        resumo["disciplinas"]["eletrica"] = len(ele)

    # ---- regras ----
    paredes = [e for e in arq if e.categoria == "parede"]
    lajes = [e for e in arq if e.categoria == "laje"]
    emb_min = emp.tolerancia("embutido_min_comprimento", 0.30)
    segs_hid = [e for e in hid if e.eixo is not None]
    segs_ele = [e for e in ele if e.eixo is not None]
    if paredes and segs_hid:
        _log("Regras: hidrossanitária × concreto")
        interf += regras.segmentos_x_solidos(segs_hid, paredes, "Hidrossanitária", "parede", emb_min)
        interf += regras.segmentos_x_solidos(segs_hid, lajes, "Hidrossanitária", "laje", emb_min)
        interf += regras.folga_prumadas(segs_hid, emp.tolerancia("folga_prumadas", 0.03))
    if paredes and segs_ele:
        _log("Regras: elétrica × concreto")
        interf += regras.segmentos_x_solidos(segs_ele, paredes, "Elétrica", "parede", emb_min)
        # eletroduto embutido na laje é o padrão em parede de concreto: entra como indicador (metros)
        # no quantitativo; só a travessia (furo na laje) vira apontamento.
        ele_laje = regras.segmentos_x_solidos(segs_ele, lajes, "Elétrica", "laje", emb_min)
        interf += [i for i in ele_laje if i.regra == "furo_laje"]
        metros_ele_laje = sum(i.valor or 0 for i in ele_laje if i.regra == "embutido_laje")
        interf += regras.cruzamentos_na_laje(segs_ele, lajes)
    if segs_ele and segs_hid:
        _log("Regras: elétrica × hidráulica")
        interf += regras.segmentos_x_segmentos(segs_ele, segs_hid, "Elétrica", "Hidrossanitária",
                                               emp.tolerancia("folga_ele_hid", 0.02), "ele_x_hid")

    # ---- implantação ----
    torres = emp.torres
    origem = None
    if torres:
        e0 = float(np.mean([t["E"] for t in torres]))
        n0 = float(np.mean([t["N"] for t in torres]))
        z0 = float(emp.config.get("cota_referencia", 0.0))
        origem = (e0, n0, z0)
        itens = [{"nome": f"Bloco {t['bloco']}", **t} for t in torres] + emp.predios.get("lazer", [])
        interf += regras.diferenca_cotas(itens, emp.tolerancia("cota_terraplanagem_arquitetura", {}))
        imp = {"origem": {"E": e0, "N": n0, "cota": z0}, "torres": torres, "lazer": emp.predios.get("lazer", []),
               "aviso": emp.predios.get("_aviso", "")}
        if arqs.get("terraplanagem"):
            _log("Implantação: lendo DXF de terraplanagem")
            imp["terreno"] = ler_terraplanagem(arqs["terraplanagem"], emp.config.get("correcoes_cota_dxf"))
        if arqs.get("implantacao_pdf"):
            imp["pdf"] = ler_pdf_implantacao(arqs["implantacao_pdf"], saida)
        (saida / "implantacao.json").write_text(json.dumps(imp, ensure_ascii=False), encoding="utf-8")

    # ---- apontamentos ----
    caminho_apt = saida / "apontamentos.json"
    lista = apt.montar(interf, centro, torres[0] if torres else None, apt.ler(caminho_apt), origem, pavs)
    apt.gravar(caminho_apt, lista)
    resumo["apontamentos"] = len(lista)
    _log(f"Apontamentos: {len(lista)}")

    # ---- quantitativos ----
    n = int(emp.config.get("num_torres", 1))
    nome_emp = emp.config["empreendimento"]
    sufixo = emp.codigo.upper()
    if arq:
        quant["estrutura"] = qt.quant_concreto(arq, emp.config.get("taxa_aco_kg_m3"))
        qt.gravar_xlsx(saida / f"Quantitativos_Estrutura_{sufixo}.xlsx", "Quantitativos de Estrutura", quant["estrutura"], n, nome_emp)
    if hid:
        quant["hidrossanitaria"] = qt.quant_hidro(hid)
        qt.gravar_xlsx(saida / f"Quantitativos_Hidrossanitaria_{sufixo}.xlsx", "Quantitativos de Hidrossanitária", quant["hidrossanitaria"], n, nome_emp)
    if ele:
        quant["eletrica"] = qt.quant_eletrica(ele, metros_ele_laje)
        qt.gravar_xlsx(saida / f"Quantitativos_Eletrica_{sufixo}.xlsx", "Quantitativos de Elétrica", quant["eletrica"], n, nome_emp)
    (saida / "quantitativos.json").write_text(json.dumps({"num_torres": n, "disciplinas": quant}, ensure_ascii=False, indent=1), encoding="utf-8")

    contagem = defaultdict(int)
    for a in lista:
        contagem[a["regra"]] += 1
    resumo["por_regra"] = dict(contagem)
    (saida / "resumo.json").write_text(json.dumps(resumo, ensure_ascii=False, indent=1), encoding="utf-8")
    if destino_demo:
        destino_demo.mkdir(parents=True, exist_ok=True)
        apt.gravar(destino_demo / "apontamentos.json", lista)
    _log("Concluído")
    return resumo


def main():
    ap = argparse.ArgumentParser(description="Pipeline do Compatibilizador BP")
    ap.add_argument("empreendimento", nargs="?", default="qd24")
    ap.add_argument("--exemplo", action="store_true", help="gera e usa arquivos de exemplo")
    a = ap.parse_args()
    r = processar(a.empreendimento, a.exemplo, RAIZ / "web" / "demo")
    print(json.dumps(r, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
