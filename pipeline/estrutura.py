"""Estrutura em paredes de concreto a partir das plantas de fôrma em DWG.

Cada planta de fôrma (configurada em config.json -> "estrutura" -> "plantas") vale para um ou mais
pavimentos. As paredes são extrudadas do piso estrutural até a face inferior da laje do pavimento de
cima; as lajes saem do contorno externo das paredes, com a espessura configurada.

Coordenadas: o desenho (em cm, origem no canto do bloco) é levado às coordenadas IFC locais do bloco
tipo por `alinhamento` (dx, dy em metros e rotação em graus), e as cotas estruturais (térreo = 0,00)
somam `cota_estrutura_para_arquitetura` (0,10 no QD24) para coincidir com os pavimentos do IFC.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from shapely import affinity
from shapely.geometry import LineString, MultiPolygon, Polygon, box
from shapely.ops import polygonize, unary_union

from .dwg import Desenho, ler_dwg
from .ifc_leitor import Elemento
from .paredes_dwg import planta_paredes


def regiao_principal(des: Desenho, camada: str, folga: float = 100.0) -> list[float]:
    """Caixa da maior concentração de linhas da camada (a planta), ignorando cortes e detalhes."""
    geoms = []
    for e in des.da_camada(camada, tipos=("linha", "poli")):
        xs = [p[0] for p in e["pts"]]
        ys = [p[1] for p in e["pts"]]
        geoms.append(box(min(xs), min(ys), max(xs), max(ys)).buffer(folga))
    if not geoms:
        raise ValueError(f"{des.nome}: nenhuma linha na camada {camada}")
    u = unary_union(geoms)
    partes = list(getattr(u, "geoms", [u]))
    # a planta é a parte com mais linhas dentro
    def peso(g):
        return sum(1 for x in geoms if g.contains(x.centroid))
    maior = max(partes, key=peso)
    x0, y0, x1, y1 = maior.bounds
    return [x0 + folga, y0 + folga, x1 - folga, y1 - folga]


def _fechar(geom, d=0.06):
    """Fecha os cantos entre paredes que se encontram (o desenho deixa um quadradinho vazio)."""
    return geom.buffer(d, join_style=2).buffer(-d, join_style=2)


def _alinhar(geom, alin: dict):
    g = geom
    if alin.get("espelhar_y"):
        g = affinity.scale(g, 1, -1, origin=(0, 0))
    if alin.get("rotacao"):
        g = affinity.rotate(g, alin["rotacao"], origin=(0, 0))
    return affinity.translate(g, alin.get("dx", 0.0), alin.get("dy", 0.0))


def _extrudar(poly: Polygon, z0: float, z1: float):
    """Prisma (verts, faces) de um polígono simples (com furos triangulados pelo trimesh)."""
    import trimesh
    m = trimesh.creation.extrude_polygon(poly, z1 - z0)
    v = np.asarray(m.vertices, float)
    v[:, 2] += z0
    return v, np.asarray(m.faces, np.int64)


def _contorno_laje(est: dict, pasta: Path, cache, escala: float, planta):
    """Contorno da laje: polilinha do desenho de laje com o mesmo tamanho da planta de paredes.

    Sem esse desenho, usa o fechamento das paredes (aproximado: janelas largas abrem o contorno).
    """
    w = planta.bounds[2] - planta.bounds[0]
    h = planta.bounds[3] - planta.bounds[1]
    cfg = est.get("contorno_laje") or {}
    arq = pasta / cfg["arquivo"] if cfg.get("arquivo") else None
    if arq and arq.exists():
        des = ler_dwg(arq, cache)
        candidatos = []
        for e in des.entidades:
            if e["tipo"] != "poli" or len(e["pts"]) < 4:
                continue
            if cfg.get("camada") and e["camada"].upper() != cfg["camada"].upper():
                continue
            try:
                pol = Polygon([(x * escala, y * escala) for x, y in e["pts"]]).buffer(0)
            except Exception:  # noqa: BLE001
                continue
            bx = pol.bounds
            if abs((bx[2] - bx[0]) - w) < 0.05 * w and abs((bx[3] - bx[1]) - h) < 0.05 * h:
                candidatos.append(pol)
        if candidatos:
            ref = max(candidatos, key=lambda g: g.area)
            # o contorno pode vir em mais de uma polilinha aberta: junta as linhas da região e poligoniza
            regiao = box(*ref.bounds).buffer(0.05)
            linhas = []
            for e in des.entidades:
                if e["tipo"] in ("poli", "linha") and (not cfg.get("camada") or e["camada"].upper() == cfg["camada"].upper()):
                    pts = [(x * escala, y * escala) for x, y in e["pts"]]
                    if len(pts) > 1 and regiao.contains(LineString(pts)):
                        linhas.append(LineString(pts))
            faces = list(polygonize(unary_union(linhas)))
            pol = unary_union(faces) if faces else ref
            if pol.geom_type != "Polygon":
                pol = max(pol.geoms, key=lambda g: g.area)
            pol = Polygon(pol.exterior)
            return affinity.translate(pol, -pol.bounds[0], -pol.bounds[1])
    fechada = _fechar(planta, 0.8)
    return unary_union([Polygon(g.exterior) for g in getattr(fechada, "geoms", [fechada])])


def _vazios(des: Desenho, est: dict, escala: float, reg, x0: float, y0: float):
    """Shafts, poço do elevador e escada (camada FO-VAZIO): retângulos cruzados por um X."""
    cam = est.get("camada_vazios", "FO-VAZIO")
    polys = []
    for e in des.da_camada(cam, tipos=("poli", "linha")):
        pts = [(x * escala - x0, y * escala - y0) for x, y in e["pts"]]
        if reg and not all(reg[0] * escala - 1 <= x + x0 <= reg[2] * escala + 1 for x, _ in pts):
            continue
        if len(pts) >= 2:
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            if max(xs) - min(xs) > 0.05 and max(ys) - min(ys) > 0.05:
                polys.append(box(min(xs), min(ys), max(xs), max(ys)))
    return unary_union(polys) if polys else None


def carregar_plantas(cfg: dict, pasta: Path, cache: Path | None = None) -> list[dict]:
    """Lê as plantas de fôrma e devolve, por planta, a geometria das paredes já alinhada."""
    est = cfg.get("estrutura", {})
    escala = est.get("escala_desenho_m", 0.01)
    alin = est.get("alinhamento", {})
    saida = []
    for p in est.get("plantas", []):
        arq = pasta / p["arquivo"]
        if not arq.exists():
            continue
        des = ler_dwg(arq, cache)
        cam = p.get("camada_paredes", est.get("camada_paredes", "FO-PAREDE"))
        reg = p.get("regiao") or regiao_principal(des, cam)
        ents = des.da_camada(cam, tipos=("linha", "poli"))
        ents = [e for e in ents if e["camada"].upper() == cam.upper()]
        planta, esps = planta_paredes(ents, escala, reg)
        if planta is None:
            continue
        planta = _fechar(planta)
        # a origem do desenho fica no canto inferior esquerdo das paredes (independe de onde a planta está na folha)
        x0, y0 = planta.bounds[0], planta.bounds[1]
        planta = affinity.translate(planta, -x0, -y0)
        laje = _contorno_laje(est, pasta, cache, escala, planta)
        vazios = _vazios(des, est, escala, reg, x0, y0)
        if vazios is not None:
            laje = laje.difference(vazios)
        saida.append({"arquivo": p["arquivo"], "pavimentos": p["pavimentos"],
                      "paredes": _alinhar(planta, alin), "laje": _alinhar(laje, alin),
                      "espessura_tipica": float(np.median(esps)) if esps else None,
                      "regiao_desenho": reg, "origem_desenho": [x0, y0]})
    return saida


def elementos_estrutura(cfg: dict, pasta: Path, pavimentos: list[dict], cache: Path | None = None) -> list[Elemento]:
    """Paredes e lajes de concreto como `Elemento`s (coordenadas IFC locais, z relativo ao térreo da arquitetura)."""
    est = cfg.get("estrutura", {})
    dz = est.get("cota_estrutura_para_arquitetura", 0.10)
    h_laje = est.get("espessura_laje", 0.10)
    niveis = {n["nome"]: n["cota"] for n in est.get("niveis", [])}
    sem_laje = {n["nome"] for n in est.get("niveis", []) if n.get("laje") is False}
    ordem = [n["nome"] for n in est.get("niveis", [])]
    pav_arq = {p["nome"]: p for p in pavimentos}
    mapa = est.get("pavimento_arquitetura", {})
    els: list[Elemento] = []
    for planta in carregar_plantas(cfg, pasta, cache):
        for nome in planta["pavimentos"]:
            if nome not in niveis:
                continue
            i = ordem.index(nome)
            z0 = niveis[nome] + dz
            z1 = (niveis[ordem[i + 1]] + dz - h_laje) if i + 1 < len(ordem) else z0 + 1.1
            pav = mapa.get(nome, nome if nome in pav_arq else "")
            for k, poly in enumerate(getattr(planta["paredes"], "geoms", [planta["paredes"]])):
                v, f = _extrudar(poly, z0, z1)
                els.append(Elemento(guid=f"EST-{nome}-PAR{k:03d}", classe="DWG", nome=f"Parede {nome}",
                                    categoria="parede", verts=v, faces=f, pavimento=pav,
                                    props={"fonte": planta["arquivo"]}, prisma=(poly, z0, z1)))
            if i + 1 < len(ordem) and ordem[i + 1] not in sem_laje:
                zl = niveis[ordem[i + 1]] + dz
                v, f = _extrudar(planta["laje"], zl - h_laje, zl)
                pav_sup = mapa.get(ordem[i + 1], ordem[i + 1])
                els.append(Elemento(guid=f"EST-{ordem[i + 1]}-LAJE", classe="DWG", nome=f"Laje {ordem[i + 1]}",
                                    categoria="laje", verts=v, faces=f, pavimento=pav_sup,
                                    props={"fonte": planta["arquivo"]}, prisma=(planta["laje"], zl - h_laje, zl)))
    return els
