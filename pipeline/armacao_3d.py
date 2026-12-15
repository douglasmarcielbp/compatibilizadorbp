"""Camadas da aba Armação para o visualizador.

- Cores por bitola (a mesma cor para a mesma bitola em paredes e lajes), com a bitola no nome da camada.
- Cada fio de tela e cada barra das paredes leva o índice da parede (PAR.NN) de onde veio: no
  visualizador, clicar numa barra seleciona a parede e "isolar" mostra só ela.
- Cada malha de tela tem também uma camada de painéis (quadriláteros semitransparentes) que o
  visualizador mostra de longe no lugar dos fios; os fios reais aparecem ao aproximar.
"""
from __future__ import annotations

import numpy as np

from .coordenadas import ifc_para_cena, indice_pavimento

BITOLA_COR = {3.8: "#3f8f63", 4.2: "#16a085", 5.0: "#e67e22", 6.3: "#d4ac0d", 8.0: "#c0392b",
              10.0: "#8e44ad", 12.5: "#1f618d", 16.0: "#2c3e50"}


def cor_bitola(d: float) -> str:
    return BITOLA_COR.get(round(float(d), 1), "#7f8c8d")


def _txt(d: float) -> str:
    return f"{float(d):.1f}".replace(".", ",")


def _paineis(pac, id_, quads, centro, ids=None, **meta):
    if not quads:
        return
    pos = ifc_para_cena(np.array([c for q in quads for c in q], float).reshape(-1, 3), centro)
    k = np.arange(len(quads)) * 4
    tri = np.stack([k, k + 1, k + 2, k, k + 2, k + 3], axis=1).reshape(-1)
    pac.adicionar_malha(id_, pos, tri, ids_quad=ids, tipo_lod="painel", **meta)


def exportar(pac, arm: dict, arm_laje: dict, centro, pavs: list[dict], mapa_pav: dict,
             diam_tela_mm: float = 3.8):
    """Grava no pacote as camadas de paredes e lajes por pavimento."""
    det = arm.get("detalhe", {})
    planta_do_nivel = arm.get("planta_do_nivel", {})
    cor_tela = cor_bitola(diam_tela_mm)
    for nivel in arm["telas"]:
        pav = mapa_pav.get(nivel, nivel)
        idx = indice_pavimento(pav, pavs)
        d = det.get(planta_do_nivel.get(nivel), {})
        rotulos = d.get("paredes", [])
        base = dict(grupo="Paredes", pavimento=pav, pav_idx=idx, rotulos=rotulos)
        t = np.array(arm["telas"][nivel], float).reshape(-1, 3)
        cat_tela = f"tela Q113 Ø{_txt(diam_tela_mm)} (paredes)"
        if len(t):
            pac.adicionar_linhas(f"tela-{nivel}", ifc_para_cena(t, centro), ids=d.get("tela_pid"), categoria=cat_tela,
                                 cor=cor_tela, lod=f"tela-{nivel}-painel", **base)
            # painéis à mesma altura dos fios
            z0 = arm.get("z0_do_nivel", {}).get(nivel, 0.0)
            quads = [tuple((c[0], c[1], c[2] + z0) for c in q) for q, _ in d.get("paineis", [])]
            _paineis(pac, f"tela-{nivel}-painel", quads, centro, ids=[p for _, p in d.get("paineis", [])],
                     categoria=cat_tela, cor=cor_tela, **base)
        b = arm["barras"][nivel]
        pids = d.get("barra_pid", [])
        for diam in sorted({x[2] for x in b}):
            sel = [i for i, x in enumerate(b) if x[2] == diam]
            seg = ifc_para_cena(np.array([[b[i][0], b[i][1]] for i in sel], float).reshape(-1, 3), centro).reshape(-1, 2, 3)
            pac.adicionar_tubos(f"barras-{_txt(diam)}-{nivel}", seg, np.full(len(sel), diam / 2000),
                                ids=[pids[i] for i in sel] if len(pids) == len(b) else None,
                                categoria=f"barras Ø{_txt(diam)} (paredes)", cor=cor_bitola(diam), raio_min=0.006, **base)
    for chave, nome in (("inferior", "tela inferior Q113"), ("superior", "tela superior Q113")):
        for nivel, segs in arm_laje.get(chave, {}).items():
            if not segs:
                continue
            pav = mapa_pav.get(nivel, nivel)
            base = dict(grupo="Lajes", pavimento=pav, pav_idx=indice_pavimento(pav, pavs))
            cat = f"{nome} Ø{_txt(diam_tela_mm)} (lajes)"
            pac.adicionar_linhas(f"laje-{chave}-{nivel}", ifc_para_cena(np.array(segs, float).reshape(-1, 3), centro),
                                 categoria=cat, cor=cor_tela, lod=f"laje-{chave}-{nivel}-painel", **base)
            _paineis(pac, f"laje-{chave}-{nivel}-painel", arm_laje.get(f"paineis_{chave}", {}).get(nivel, []), centro,
                     categoria=cat, cor=cor_tela, **base)
    for nivel, b in arm_laje.get("barras", {}).items():
        if not b:
            continue
        pav = mapa_pav.get(nivel, nivel)
        for diam in sorted({x[2] for x in b}):
            sel = [x for x in b if x[2] == diam]
            seg = ifc_para_cena(np.array([[x[0], x[1]] for x in sel], float).reshape(-1, 3), centro).reshape(-1, 2, 3)
            pac.adicionar_tubos(f"laje-barras-{_txt(diam)}-{nivel}", seg, np.full(len(sel), diam / 2000),
                                categoria=f"reforço Ø{_txt(diam)} (lajes)", grupo="Lajes", pavimento=pav,
                                pav_idx=indice_pavimento(pav, pavs), cor=cor_bitola(diam), raio_min=0.005)

