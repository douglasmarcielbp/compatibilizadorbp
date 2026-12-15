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
from .ifc_leitor import Elemento, classificar_eletrica, ler_ifc_cache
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
    # climatização e GLP
    "dreno": "#6fcf97", "frigorígena": "#2d9cdb", "equipamento": "#5f6b7a", "outros": "#9aa0a6",
    "gás": "#f2c94c", "tubo": "#d9a400", "válvula": "#eb5757",
}


def _cat_cli(el: Elemento) -> str:
    t = (el.nome + " " + el.tipo).upper()
    if el.eixo is None:
        return "equipamento" if el.categoria == "outros" else el.categoria
    if "FRIGOR" in t:
        return "frigorígena"
    return "dreno" if "DRENO" in t else "frigorígena"


def _cat_glp(el: Elemento) -> str:
    return "gás" if el.eixo is not None else el.categoria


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
              arquivos: dict | None = None, log=None, pasta_saida: Path | None = None) -> dict:
    """`arquivos` (opcional) substitui o mapa de config.json: {"arquitetura": Path, ...}."""
    global _log
    if log:
        _log = log
    emp = carregar(codigo)
    if exemplo and (emp.pasta / "predios_exemplo.json").exists():
        # os IFC de exemplo vêm com coordenadas e cotas de terraplanagem de exemplo
        emp.predios = json.loads((emp.pasta / "predios_exemplo.json").read_text(encoding="utf-8"))
    arqs = arquivos if arquivos is not None else _arquivos(emp, exemplo)
    pavs, centro, saida = emp.pavimentos, emp.centro, emp.saida
    if pasta_saida:
        saida = Path(pasta_saida)
        saida.mkdir(parents=True, exist_ok=True)
    resumo = {"empreendimento": emp.config["empreendimento"], "exemplo": exemplo, "disciplinas": {},
              "gerado_em": time.strftime("%Y-%m-%d %H:%M")}
    interf: list[regras.Interferencia] = []
    quant: dict[str, list] = {}

    arq, est, hid, ele, cli, glp = [], [], [], [], [], []
    metros_ele_laje = metros_ele_parede = 0.0
    cache = emp.pasta / "cache"

    def ler(disc):
        _log(f"{disc}: lendo {Path(arqs[disc]).name}")
        return ler_ifc_cache(arqs[disc], disc, pavs, cache)

    def instalacao(nome, els, cat_seg, cat_peca):
        pac = Pacote(nome)
        _exportar_segmentos(pac, [e for e in els if e.eixo is not None], cat_seg, centro, pavs)
        pecas = [e for e in els if e.eixo is None and not e.nao_usar]
        _exportar_malhas(pac, _agrupar_malhas(pecas, lambda e: (cat_peca(e), e.pavimento), centro, pavs), centro, pavs, "peca:")
        pac.gravar(saida, {"pavimentos": pavs, "fonte": Path(arqs[nome]).name})
        resumo["disciplinas"][nome] = len(els)

    if arqs.get("arquitetura"):
        arq = ler("arquitetura")
        pac = Pacote("arquitetura")
        _exportar_malhas(pac, _agrupar_malhas(arq, lambda e: (e.categoria, e.pavimento), centro, pavs), centro, pavs)
        pac.gravar(saida, {"pavimentos": pavs, "fonte": Path(arqs["arquitetura"]).name})
        resumo["disciplinas"]["arquitetura"] = len(arq)
    arq_pdf, plantas_arq = [], []
    quant_armacao: list[dict] = []
    arm = arm_laje = None
    if emp.config.get("estrutura", {}).get("plantas") and not exemplo:
        from .estrutura import carregar_plantas, elementos_estrutura
        _log("Estrutura: lendo plantas de fôrma (DWG)")
        est = elementos_estrutura(emp.config, emp.pasta, pavs, cache)
        if est and not arq and emp.config.get("arquitetura_pdf"):
            # sem IFC de arquitetura: ambientes e esquadrias da planta em PDF sobre as paredes da estrutura
            from . import arquitetura_pdf
            _log("Arquitetura: lendo planta baixa em PDF")
            plantas_est = carregar_plantas(emp.config, emp.pasta, cache)
            arq_pdf, plantas_arq = arquitetura_pdf.elementos_arquitetura(emp.config, emp.pasta, pavs, plantas_est)
            cfg_pdf = emp.config["arquitetura_pdf"]
            interf += arquitetura_pdf.comparar(plantas_arq, plantas_est, pavs,
                                               folga_porta=tuple(cfg_pdf.get("folga_vao_porta", (0.04, 0.10))),
                                               folga_janela=tuple(cfg_pdf.get("folga_vao_janela", (-0.01, 0.04))))
            # a planta de fôrma corta as paredes nos vãos: completa peitoris e vergas com as alturas das esquadrias
            est += arquitetura_pdf.vergas_e_peitoris(plantas_arq, est, pavs)
            quant["arquitetura"] = qt.quant_arquitetura(plantas_arq)
        if est:
            pac = Pacote("estrutura")
            _exportar_malhas(pac, _agrupar_malhas(est, lambda e: (e.categoria, e.pavimento), centro, pavs), centro, pavs)
            fontes = sorted({e.props.get("fonte", "") for e in est})
            pac.gravar(saida, {"pavimentos": pavs, "fonte": ", ".join(Path(f).name for f in fontes)})
            resumo["disciplinas"]["estrutura"] = len(est)
        if arq_pdf:
            pac = Pacote("arquitetura")
            _exportar_malhas(pac, _agrupar_malhas(est + arq_pdf, lambda e: (e.categoria, e.pavimento), centro, pavs), centro, pavs)
            pac.gravar(saida, {"pavimentos": pavs, "fonte": f"{Path(emp.config['arquitetura_pdf']['arquivo']).name} (ambientes e esquadrias) + plantas de fôrma (paredes e lajes)"})
            resumo["disciplinas"]["arquitetura"] = len(arq_pdf)
    if emp.config.get("armacao", {}).get("paredes") and emp.config.get("estrutura", {}).get("plantas") and not exemplo:
        from . import armacao
        from .estrutura import carregar_plantas
        _log("Armação: lendo pranchas de armação das paredes (DWG)")
        plantas_arm = carregar_plantas(emp.config, emp.pasta, cache)
        arm = armacao.armacao_paredes(emp.config, emp.pasta, cache, plantas_arm)
        _log("Armação: lendo pranchas de armação das lajes (DWG)")
        arm_laje = armacao.armacao_lajes(emp.config, emp.pasta, cache, plantas_arm)
        mapa_pav = emp.config.get("estrutura", {}).get("pavimento_arquitetura", {})
        pac = Pacote("armacao")
        for nivel in arm["telas"]:
            pav = mapa_pav.get(nivel, nivel)
            idx = indice_pavimento(pav, pavs)
            t = np.array(arm["telas"][nivel], float).reshape(-1, 3)
            if len(t):
                pac.adicionar_linhas(f"tela-{nivel}", ifc_para_cena(t, centro), categoria="tela soldada (paredes)",
                                     pavimento=pav, pav_idx=idx, cor="#1f7a4d")
            b = arm["barras"][nivel]
            if b:
                seg = ifc_para_cena(np.array([[x[0], x[1]] for x in b], float).reshape(-1, 3), centro).reshape(-1, 2, 3)
                pac.adicionar_tubos(f"barras-{nivel}", seg, np.array([x[2] / 2000 for x in b]),
                                    categoria="armadura complementar", pavimento=pav, pav_idx=idx,
                                    cor="#c0392b", raio_min=0.006)
        for chave, cat, cor in (("inferior", "tela inferior (lajes)", "#2b6cb0"), ("superior", "tela superior (lajes)", "#7b4fb0")):
            for nivel, segs in arm_laje[chave].items():
                if segs:
                    pav = mapa_pav.get(nivel, nivel)
                    pac.adicionar_linhas(f"laje-{chave}-{nivel}", ifc_para_cena(np.array(segs, float).reshape(-1, 3), centro),
                                         categoria=cat, pavimento=pav, pav_idx=indice_pavimento(pav, pavs), cor=cor)
        for nivel, b in arm_laje["barras"].items():
            if b:
                pav = mapa_pav.get(nivel, nivel)
                seg = ifc_para_cena(np.array([[x[0], x[1]] for x in b], float).reshape(-1, 3), centro).reshape(-1, 2, 3)
                pac.adicionar_tubos(f"laje-barras-{nivel}", seg, np.array([x[2] / 2000 for x in b]),
                                    categoria="reforço inferior (lajes)", pavimento=pav,
                                    pav_idx=indice_pavimento(pav, pavs), cor="#d35400", raio_min=0.005)
        ok = [r for r in arm["relatorio"] if r["situacao"] == "ok"]
        pac.gravar(saida, {"pavimentos": pavs, "relatorio": arm["relatorio"],
                           "fonte": "pranchas de armação das paredes (vistas PAR.NN) posicionadas pelas plantas de fôrma"})
        resumo["disciplinas"]["armacao"] = len(ok)
        cfg_arm = emp.config.get("armacao", {})
        quant_armacao = (armacao.quantitativos(arm, cfg_arm.get("tabela_aco_paredes"), cfg_arm.get("tabela_aco_pavimentos"))
                         + armacao.quantitativos_lajes(arm_laje))
        nao = sorted({(Path(r["planta"]).name, r["parede"]) for r in arm["relatorio"] if r["situacao"] != "ok"})
        if nao:
            _log("Armação: paredes não posicionadas: " + ", ".join(f"PAR.{n:02d} ({a})" for a, n in nao))
    if arqs.get("hidrossanitaria"):
        hid = ler("hidrossanitaria")
        instalacao("hidrossanitaria", hid, lambda e: e.sistema or "sem sistema", lambda e: e.categoria)
    if arqs.get("eletrica"):
        ele = ler("eletrica")
        instalacao("eletrica", ele, classificar_eletrica, classificar_eletrica)
    if arqs.get("climatizacao"):
        cli = ler("climatizacao")
        for e in cli:
            if e.eixo is not None:
                e.sistema = _cat_cli(e)
        instalacao("climatizacao", cli, _cat_cli, _cat_cli)
    if arqs.get("glp"):
        glp = ler("glp")
        for e in glp:
            e.sistema = "gás"
        instalacao("glp", glp, _cat_glp, _cat_glp)

    # ---- regras ----
    # concreto: estrutura dos DWG quando houver; senão paredes/lajes do IFC de arquitetura
    concreto = est or arq
    paredes = [e for e in concreto if e.categoria == "parede"]
    lajes = [e for e in concreto if e.categoria == "laje"]
    emb_min = emp.tolerancia("embutido_min_comprimento", 0.30)
    segs_hid = [e for e in hid if e.eixo is not None and not e.nao_usar]
    segs_ele = [e for e in ele if e.eixo is not None]
    segs_cli = [e for e in cli if e.eixo is not None]
    segs_glp = [e for e in glp if e.eixo is not None]
    if paredes and segs_hid:
        _log("Regras: hidrossanitária × concreto")
        interf += regras.segmentos_x_solidos(segs_hid, paredes, "Hidrossanitária", "parede", emb_min)
        interf += regras.segmentos_x_solidos(segs_hid, lajes, "Hidrossanitária", "laje", emb_min)
        interf += regras.folga_prumadas(segs_hid, emp.tolerancia("folga_prumadas", 0.03))
    if paredes and segs_ele:
        _log("Regras: elétrica × concreto")
        # eletroduto embutido na parede e na laje é o padrão em parede de concreto: entra como indicador
        # (metros) no quantitativo; só a travessia de laje (furo/passagem) vira apontamento.
        ele_par = regras.segmentos_x_solidos(segs_ele, paredes, "Elétrica", "parede", emb_min)
        metros_ele_parede = sum(i.valor or 0 for i in ele_par if i.regra == "embutido_parede")
        ele_laje = regras.segmentos_x_solidos(segs_ele, lajes, "Elétrica", "laje", emb_min)
        interf += [i for i in ele_laje if i.regra == "furo_laje"]
        metros_ele_laje = sum(i.valor or 0 for i in ele_laje if i.regra == "embutido_laje")
        interf += regras.cruzamentos_na_laje(segs_ele, lajes, emp.config.get("estrutura", {}).get("espessura_laje", 0.10),
                                             emp.tolerancia("cobrimento_eletroduto_laje", 0.015))
    if paredes and segs_cli:
        _log("Regras: climatização × concreto")
        interf += regras.segmentos_x_solidos(segs_cli, paredes, "Climatização", "parede", emb_min)
        interf += regras.segmentos_x_solidos(segs_cli, lajes, "Climatização", "laje", emb_min)
    if paredes and segs_glp:
        _log("Regras: GLP × concreto")
        interf += regras.segmentos_x_solidos(segs_glp, paredes, "GLP", "parede", emb_min)
        interf += regras.segmentos_x_solidos(segs_glp, lajes, "GLP", "laje", emb_min)
    if segs_ele and segs_hid:
        _log("Regras: elétrica × hidráulica")
        interf += regras.segmentos_x_segmentos(segs_ele, segs_hid, "Elétrica", "Hidrossanitária",
                                               emp.tolerancia("folga_ele_hid", 0.02), "ele_x_hid")
    if segs_glp and segs_ele:
        _log("Regras: GLP × elétrica")
        interf += regras.segmentos_x_segmentos(segs_glp, segs_ele, "GLP", "Elétrica",
                                               emp.tolerancia("folga_glp_eletrica", 0.05), "glp_x_ele")
    if segs_glp and segs_hid:
        _log("Regras: GLP × hidráulica")
        interf += regras.segmentos_x_segmentos(segs_glp, segs_hid, "GLP", "Hidrossanitária",
                                               emp.tolerancia("folga_glp_outros", 0.03), "glp_x_hid")
    if segs_cli and segs_ele:
        _log("Regras: climatização × elétrica")
        interf += regras.segmentos_x_segmentos(segs_cli, segs_ele, "Climatização", "Elétrica",
                                               emp.tolerancia("folga_ele_hid", 0.02), "cli_x_ele")

    if arm is not None and (segs_hid or segs_ele or segs_cli or segs_glp):
        _log("Regras: passagens × armação")
        por_guid = {e.guid: e for e in segs_hid + segs_ele + segs_cli + segs_glp}
        cfg_f = emp.tolerancia("furo_reforco", {}) or {}
        raio_ref = cfg_f.get("raio_reforco", 0.30)
        todas = lambda d: [s for lst in d.values() for s in lst]
        furos_par = [i for i in interf if i.regra == "furo_parede"]
        furos_laj = [i for i in interf if i.regra == "furo_laje"]
        interf += regras.passagens_x_armacao(furos_par, por_guid, todas(arm["barras"]), todas(arm["telas"]), "parede",
                                             cfg_f.get("diametro_min_parede_mm", 50), raio_ref)
        if arm_laje is not None:
            interf += regras.passagens_x_armacao(furos_laj, por_guid, todas(arm_laje["barras"]),
                                                 todas(arm_laje["inferior"]) + todas(arm_laje["superior"]), "laje",
                                                 cfg_f.get("diametro_min_laje_mm", 75), raio_ref)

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
        imp = {"origem": {"E": e0, "N": n0, "cota": z0}, "centro_local_ifc": list(centro), "torres": torres, "lazer": emp.predios.get("lazer", []),
               "aviso": emp.predios.get("_aviso", "")}
        if arqs.get("terraplanagem"):
            _log("Implantação: lendo DXF de terraplanagem")
            imp["terreno"] = ler_terraplanagem(arqs["terraplanagem"], emp.config.get("correcoes_cota_dxf"))
        if arqs.get("implantacao_pdf"):
            imp["pdf"] = ler_pdf_implantacao(arqs["implantacao_pdf"], saida)
        (saida / "implantacao.json").write_text(json.dumps(imp, ensure_ascii=False), encoding="utf-8")

    # ---- apontamentos ----
    n_bruto = len(interf)
    interf = regras.agrupar_repetidos(interf, pavs)
    _log(f"Interferências: {n_bruto} detecções, {len(interf)} após juntar repetições (pavimento tipo/prumadas)")
    resumo["deteccoes"] = n_bruto
    caminho_apt = saida / "apontamentos.json"
    lista = apt.montar(interf, centro, torres[0] if torres else None, apt.ler(caminho_apt), origem, pavs)
    apt.gravar(caminho_apt, lista)
    resumo["apontamentos"] = len(lista)
    _log(f"Apontamentos: {len(lista)}")

    # ---- quantitativos ----
    n = int(emp.config.get("num_torres", 1))
    nome_emp = emp.config["empreendimento"]
    sufixo = emp.codigo.upper()
    if concreto:
        quant["estrutura"] = qt.quant_concreto(concreto, emp.config.get("taxa_aco_kg_m3"))
        ref = emp.config.get("estrutura", {}).get("tabela_concreto_m3")
        if est and ref:
            quant["estrutura"] += qt.comparar_concreto(est, ref, pavs)
        ref_forma = emp.config.get("estrutura", {}).get("tabela_forma_m2")
        if est and ref_forma:
            quant["estrutura"] += qt.comparar_concreto(est, ref_forma, pavs, medida="forma")
        quant["estrutura"] += quant_armacao
        qt.gravar_xlsx(saida / f"Quantitativos_Estrutura_{sufixo}.xlsx", "Quantitativos de Estrutura", quant["estrutura"], n, nome_emp)
    if quant.get("arquitetura"):
        qt.gravar_xlsx(saida / f"Quantitativos_Arquitetura_{sufixo}.xlsx", "Quantitativos de Arquitetura", quant["arquitetura"], n, nome_emp)
    if hid:
        quant["hidrossanitaria"] = qt.quant_hidro(hid)
        qt.gravar_xlsx(saida / f"Quantitativos_Hidrossanitaria_{sufixo}.xlsx", "Quantitativos de Hidrossanitária", quant["hidrossanitaria"], n, nome_emp)
    if ele:
        quant["eletrica"] = qt.quant_eletrica(ele, metros_ele_laje, metros_ele_parede)
        qt.gravar_xlsx(saida / f"Quantitativos_Eletrica_{sufixo}.xlsx", "Quantitativos de Elétrica", quant["eletrica"], n, nome_emp)
    if cli:
        quant["climatizacao"] = qt.quant_por_tipo(cli)
        qt.gravar_xlsx(saida / f"Quantitativos_Climatizacao_{sufixo}.xlsx", "Quantitativos de Climatização", quant["climatizacao"], n, nome_emp)
    if glp:
        quant["glp"] = qt.quant_por_tipo(glp)
        qt.gravar_xlsx(saida / f"Quantitativos_GLP_{sufixo}.xlsx", "Quantitativos de GLP", quant["glp"], n, nome_emp)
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
    ap.add_argument("--saida", help="pasta de saída (padrão: projetos/<codigo>/saida, que vai para a demo)")
    a = ap.parse_args()
    r = processar(a.empreendimento, a.exemplo, None if a.saida else RAIZ / "web" / "demo", pasta_saida=a.saida)
    print(json.dumps(r, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
