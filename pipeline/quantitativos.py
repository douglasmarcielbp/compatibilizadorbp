"""Quantitativos por torre e para todas as torres, com planilhas xlsx (openpyxl)."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path

import numpy as np

from .ifc_leitor import Elemento, classificar_eletrica


def _area_faces(el: Elemento, filtro) -> float:
    v, f = el.verts, el.faces
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    cr = np.cross(b - a, c - a)
    area = np.linalg.norm(cr, axis=1) / 2
    n = cr / np.maximum(np.linalg.norm(cr, axis=1, keepdims=True), 1e-12)
    return float(area[filtro(n)].sum())


def _volume(el: Elemento) -> float:
    v, f = el.verts, el.faces
    a, b, c = v[f[:, 0]], v[f[:, 1]], v[f[:, 2]]
    return float(abs(np.einsum("ij,ij->i", a, np.cross(b, c)).sum()) / 6)


def quant_concreto(estrutura: list[Elemento], taxa_aco: dict | None = None) -> list[dict]:
    """Concreto (m³), fôrma (m²) e aço estimado (kg, por taxa) de paredes e lajes."""
    taxa_aco = taxa_aco or {}
    acc = defaultdict(lambda: {"vol": 0.0, "forma": 0.0})
    for el in estrutura:
        if el.categoria not in ("parede", "laje"):
            continue
        q = acc[el.categoria]
        q["vol"] += _volume(el)
        if el.categoria == "parede":
            q["forma"] += _area_faces(el, lambda n: np.abs(n[:, 2]) < 0.1)
        else:
            q["forma"] += _area_faces(el, lambda n: n[:, 2] < -0.9)
    linhas = []
    for cat, q in sorted(acc.items()):
        nome = "Paredes de concreto" if cat == "parede" else "Lajes"
        linhas.append({"grupo": "Concreto", "item": nome, "unidade": "m³", "por_torre": round(q["vol"], 2)})
        linhas.append({"grupo": "Fôrma", "item": nome, "unidade": "m²", "por_torre": round(q["forma"], 2)})
        if cat in taxa_aco:
            linhas.append({"grupo": "Aço (taxa estimada)", "item": f"{nome} ({taxa_aco[cat]} kg/m³)",
                           "unidade": "kg", "por_torre": round(q["vol"] * taxa_aco[cat], 1)})
    return linhas


def _material_hid(el: Elemento) -> str:
    """Material do tubo pelo nome do tipo (ex.: "AQ_Tubo PPR - PN25" -> "PPR"), senão o material do IFC."""
    t = (el.tipo or "").upper()
    for chave, nome in (("PEX", "PEX"), ("PPR", "PPR"), ("CPVC", "CPVC"), ("MARROM", "PVC soldável"),
                        ("PEAD", "PEAD"), ("COBRE", "Cobre"), ("SÉRIE NORMAL", "PVC esgoto série normal"),
                        ("SERIE NORMAL", "PVC esgoto série normal"), ("REFORÇAD", "PVC esgoto reforçado")):
        if chave in t:
            return nome
    return el.material or str(el.props.get("Material", "")) or (el.tipo or "PVC")


def quant_hidro(els: list[Elemento]) -> list[dict]:
    """Tubos por sistema/material/diâmetro (m), conexões e peças (un). Exclui os 'NãoUsar'."""
    tubos = defaultdict(float)
    pecas = defaultdict(int)
    for el in els:
        if el.nao_usar:
            continue
        if el.eixo is not None:
            tubos[(el.sistema or "sem sistema", _material_hid(el), el.diametro_mm)] += el.comprimento
        else:
            pecas[(el.categoria, el.tipo or (el.nome or el.classe).split(":")[0])] += 1
    linhas = [{"grupo": f"Tubos — {s}", "item": f"{m} Ø{d} mm", "unidade": "m", "por_torre": round(c, 2)}
              for (s, m, d), c in sorted(tubos.items(), key=lambda x: (x[0][0], x[0][1], x[0][2] or 0))]
    linhas += [{"grupo": f"Peças — {cat}", "item": nome, "unidade": "un", "por_torre": n}
               for (cat, nome), n in sorted(pecas.items())]
    return linhas


def quant_eletrica(els: list[Elemento], embutido_laje_m: float = 0.0, embutido_parede_m: float = 0.0) -> list[dict]:
    dutos = defaultdict(float)
    pontos = defaultdict(int)
    for el in els:
        if el.nao_usar:
            continue
        sub = classificar_eletrica(el)
        if el.eixo is not None:
            tipo = "Eletrocalha" if sub == "eletrocalha" else ("PEAD" if sub == "pead" else "Eletroduto PVC")
            chave = (tipo, el.diametro_mm if tipo != "Eletrocalha" else None)
            dutos[chave] += el.comprimento
        else:
            grupo = "Caixas e conexões" if el.categoria == "conexão" else "Pontos, quadros e equipamentos"
            pontos[(grupo, el.tipo or sub)] += 1
    linhas = [{"grupo": "Eletrodutos e eletrocalhas", "item": t + (f" Ø{d} mm" if d else ""), "unidade": "m",
               "por_torre": round(c, 2)} for (t, d), c in sorted(dutos.items(), key=lambda x: (x[0][0], x[0][1] or 0))]
    linhas += [{"grupo": g, "item": s, "unidade": "un", "por_torre": n} for (g, s), n in sorted(pontos.items(), key=lambda kv: (kv[0][0] != "Pontos, quadros e equipamentos", kv[0][1]))]
    if embutido_laje_m:
        linhas.append({"grupo": "Indicadores", "item": "Eletroduto embutido na laje", "unidade": "m",
                       "por_torre": round(embutido_laje_m, 2)})
    if embutido_parede_m:
        linhas.append({"grupo": "Indicadores", "item": "Eletroduto embutido nas paredes de concreto", "unidade": "m",
                       "por_torre": round(embutido_parede_m, 2)})
    return linhas


def gravar_xlsx(caminho: Path, titulo: str, linhas: list[dict], num_torres: int, empreendimento: str):
    """Planilha com coluna 'Por torre' e coluna de fórmula para as N torres."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = "Quantitativos"
    azul = "1F2A44"
    ws["A1"] = f"{titulo} — {empreendimento}"
    ws["A1"].font = Font(bold=True, size=14, color=azul)
    ws["A2"] = "Nº de torres"
    ws["B2"] = num_torres
    ws["B2"].font = Font(bold=True)
    cab = ["Grupo", "Item", "Unidade", "Por torre", f"Total ({num_torres} torres)"]
    for i, c in enumerate(cab, 1):
        cel = ws.cell(row=4, column=i, value=c)
        cel.font = Font(bold=True, color="FFFFFF")
        cel.fill = PatternFill("solid", fgColor=azul)
        cel.alignment = Alignment(horizontal="center")
    fino = Side(style="thin", color="D0D4DC")
    for r, l in enumerate(linhas, 5):
        ws.cell(row=r, column=1, value=l["grupo"])
        ws.cell(row=r, column=2, value=l["item"])
        ws.cell(row=r, column=3, value=l["unidade"])
        ws.cell(row=r, column=4, value=l["por_torre"]).number_format = "#,##0.00"
        ws.cell(row=r, column=5, value=f"=D{r}*$B$2").number_format = "#,##0.00"
        for c in range(1, 6):
            ws.cell(row=r, column=c).border = Border(bottom=fino)
    for i, w in enumerate([28, 40, 10, 14, 18], 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A5"
    caminho.parent.mkdir(parents=True, exist_ok=True)
    wb.save(caminho)
    return caminho


def _medida(el: Elemento, medida: str) -> float:
    if medida == "volume":
        return _volume(el)
    if el.categoria == "parede":
        return _area_faces(el, lambda n: np.abs(n[:, 2]) < 0.1)
    return _area_faces(el, lambda n: n[:, 2] < -0.9)


def comparar_concreto(estrutura: list[Elemento], tabela: dict, pavimentos: list[dict], medida: str = "volume") -> list[dict]:
    """Concreto (m³) ou fôrma (m², `medida="forma"`) medidos no modelo × tabela do projetista
    (paredes e lajes por pavimento; "*" = torre)."""
    vol = defaultdict(float)
    for el in estrutura:
        if el.categoria in ("parede", "laje"):
            v = _medida(el, medida)
            vol[(el.categoria, el.pavimento)] += v
            vol[(el.categoria, "*")] += v
    chave, un = ("m3", "m³") if medida == "volume" else ("m2", "m²")
    grupo = "Conferência com a tabela do projetista" if medida == "volume" else "Conferência da fôrma com a tabela do projetista"
    linhas = []
    for it in tabela.get("itens", []):
        medido = (vol.get(("parede", it["paredes"]), 0.0) if it.get("paredes") else 0.0) + \
                 (vol.get(("laje", it["laje"]), 0.0) if it.get("laje") else 0.0)
        ref = it[chave]
        dif = (medido - ref) / ref * 100 if ref else 0.0
        linhas.append({"grupo": grupo,
                       "item": f"{it['item']}: tabela {ref:.1f} {un} ({dif:+.0f}%)".replace(".", ","),
                       "unidade": un, "por_torre": round(medido, 2), "referencia": ref})
    return linhas


def quant_arquitetura(plantas_arq: list[dict]) -> list[dict]:
    """Esquadrias por código (un) e áreas de ambientes por nome (m²), por torre, a partir dos rótulos da planta."""
    esq = defaultdict(int)
    amb = defaultdict(float)
    for pl in plantas_arq:
        n = len(pl["pavimentos"])
        for e in pl["esquadrias"]:
            esq[(e["tipo"], e["codigo"], e["largura"], e["altura"], e["peitoril"])] += n
        for a in pl["ambientes"]:
            amb[a["nome"]] += a["area"] * n
    linhas = []
    for (cat, cod, l, a, pe), q in sorted(esq.items()):
        desc = f"{cod} {l*100:.0f}×{a*100:.0f}" + (f", peitoril {pe:.2f}".replace(".", ",") if pe else "")
        linhas.append({"grupo": "Janelas" if cat == "janela" else "Portas", "item": desc, "unidade": "un", "por_torre": q})
    for nome, a in sorted(amb.items()):
        linhas.append({"grupo": "Ambientes (área de projeto)", "item": nome, "unidade": "m²", "por_torre": round(a, 2)})
    return linhas


def quant_por_tipo(els: list[Elemento]) -> list[dict]:
    """Tubos por tipo (m) e peças por tipo (un): climatização, GLP e outras redes."""
    tubos = defaultdict(float)
    pecas = defaultdict(int)
    for el in els:
        if el.nao_usar:
            continue
        tipo = el.tipo or (el.nome or el.classe).split(":")[0]
        if el.eixo is not None:
            rot = tipo if "Ø" in tipo else f"{tipo} Ø{el.diametro_mm} mm"
            tubos[(el.sistema or "tubos", rot)] += el.comprimento
        else:
            pecas[(el.categoria, tipo)] += 1
    linhas = [{"grupo": f"Tubos — {s}", "item": t, "unidade": "m", "por_torre": round(c, 2)} for (s, t), c in sorted(tubos.items())]
    linhas += [{"grupo": f"Peças — {c}", "item": t, "unidade": "un", "por_torre": n} for (c, t), n in sorted(pecas.items())]
    return linhas
