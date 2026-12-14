"""Paredes de concreto a partir das plantas de fôrma (DWG).

As faces das paredes vêm como linhas soltas (camada FO-PAREDE), interrompidas nos vãos.
Em vez de fechar polígonos, procuramos pares de segmentos paralelos a uma distância de
espessura de parede (7 a 22 cm) com projeções sobrepostas: cada par vira um retângulo de
parede, e a união dos retângulos é a planta das paredes.
"""
from __future__ import annotations

import math

import numpy as np
from shapely.geometry import LineString, Polygon, box
from shapely.ops import unary_union
from shapely.strtree import STRtree


def segmentos(entidades: list[dict], regiao=None, comp_min: float = 0.05) -> list[tuple]:
    """Quebra linhas e polilinhas em segmentos ((x0, y0), (x1, y1)) em metros."""
    segs = []
    for e in entidades:
        if e["tipo"] not in ("linha", "poli"):
            continue
        pts = e["pts"] + ([e["pts"][0]] if e.get("fechada") else [])
        for a, b in zip(pts, pts[1:]):
            if math.dist(a, b) >= comp_min:
                if regiao is None or regiao.intersects(LineString([a, b])):
                    segs.append((tuple(a), tuple(b)))
    return segs


def paredes_por_pares(segs: list[tuple], esp_min=0.07, esp_max=0.22, sobreposicao_min=0.05,
                      tol_ang=math.radians(1.0)):
    """Retângulos de parede (shapely Polygons) e a espessura de cada um."""
    if not segs:
        return [], []
    linhas = [LineString(s) for s in segs]
    arvore = STRtree(linhas)
    rets, esps = [], []
    for i, (a, b) in enumerate(segs):
        a, b = np.array(a), np.array(b)
        d = b - a
        L = np.linalg.norm(d)
        u = d / L
        n = np.array([-u[1], u[0]])
        for j in arvore.query(linhas[i].buffer(esp_max)):
            if j <= i:
                continue
            c, e = np.array(segs[j][0]), np.array(segs[j][1])
            d2 = e - c
            L2 = np.linalg.norm(d2)
            if abs(abs(np.dot(u, d2 / L2)) - 1) > 1 - math.cos(tol_ang):
                continue
            dist = float(np.dot(c - a, n))
            if not (esp_min <= abs(dist) <= esp_max) or abs(np.dot(e - a, n) - dist) > 0.005:
                continue
            t = sorted([np.dot(c - a, u), np.dot(e - a, u)])
            t0, t1 = max(0.0, t[0]), min(L, t[1])
            if t1 - t0 < sobreposicao_min:
                continue
            p0, p1 = a + u * t0, a + u * t1
            rets.append(Polygon([p0, p1, p1 + n * dist, p0 + n * dist]))
            esps.append(abs(dist))
    return rets, esps


def planta_paredes(entidades: list[dict], escala: float, regiao=None, **kw):
    """Planta de paredes (MultiPolygon em metros) a partir das entidades FO-PAREDE.

    `escala` converte a unidade do desenho para metros (plantas de fôrma costumam estar em cm).
    """
    ents = []
    for e in entidades:
        ents.append({**e, "pts": [(x * escala, y * escala) for x, y in e["pts"]]})
    reg = None
    if regiao is not None:
        reg = box(*[v * escala for v in regiao]).buffer(0.05, join_style=2)  # folga: linhas na borda exata
    segs = segmentos(ents, reg)
    rets, esps = paredes_por_pares(segs, **kw)
    if not rets:
        return None, []
    return unary_union([r.buffer(0.002, join_style=2) for r in rets]).buffer(-0.002, join_style=2), esps
