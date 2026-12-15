"""Armação das paredes de concreto a partir das pranchas de armação (DWG).

Cada prancha de paredes (térreo, tipo, 12º, platibanda) traz, por parede PAR.NN, três vistas:
"FORMAS DAS PAREDES" (contorno e aberturas), "DISTRIBUIÇÃO DAS TELAS" (painéis de tela soldada) e
"ARMADURAS COMPLEMENTARES" (barras de reforço). As plantas de fôrma marcam cada parede com
"PAR." + número e uma seta do lado de quem olha.

Para levar a vista ao 3D:
1. a etiqueta da planta acha a parede mais próxima (eixo, espessura e lado de quem olha);
2. ao longo do eixo, a planta de paredes dá os trechos cheios (concreto) e os vazios (vãos);
3. a vista dá os mesmos trechos pelas aberturas; o deslocamento e o sentido que mais coincidem
   posicionam a vista na parede (o sentido da seta é o preferido em caso de empate).

As telas viram a malha real (Q113: fios de 3,8 mm a cada 10 cm nas duas direções), recortada nas
aberturas; as barras complementares entram com o diâmetro da legenda (Ø8 quando não há).
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from shapely import affinity
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

from .dwg import Desenho, ler_dwg

RX_TITULO = re.compile(r"PAR\.?\s*(\d+)\s*\((\d+)\s*x\)\s*(FORMAS|DISTRIBUI|ARMADURAS)", re.I)
RX_TELA = re.compile(r"\bQ\s?(\d{2,3})\b")
RX_DIAM = re.compile(r"(?:Ø|%%C|ø)\s*(\d+(?:[.,]\d+)?)", re.I)
# legenda de barra nas vistas: "4 N1 Ø10.0 C=265", "2x65 N10 Ø5.0 C=58" ou "164 N3 Ø6.3 C/10 C=88"
# (quantidade, posição, bitola, espaçamento opcional, comprimento em cm)
RX_LEGENDA_BARRA = re.compile(r"^\s*(\d+)\s*(?:x\s*(\d+)\s*)?N\s*(\d+)\s*(?:Ø|%%C|ø)\s*(\d+(?:[.,]\d+)?)"
                              r"(?:\s*C\s*/\s*\d+(?:[.,]\d+)?)?\s*C\s*=\s*(\d+(?:[.,]\d+)?)", re.I)
# rótulo de painel de tela: "P1 - Q113 - 2.45x3.00"
RX_PAINEL = re.compile(r"P\s*\d+\s*-\s*Q\s?(\d{2,3})\s*-\s*(\d+[.,]\d+)\s*x\s*(\d+[.,]\d+)", re.I)
# massa linear do aço (kg/m) por bitola (NBR 7480)
KG_M_BARRA = {4.2: 0.109, 5.0: 0.154, 6.3: 0.245, 8.0: 0.395, 10.0: 0.617, 12.5: 0.963, 16.0: 1.578, 20.0: 2.466}
ESPACAMENTO_TELA = {"Q61": 0.15, "Q75": 0.15, "Q92": 0.15, "Q113": 0.10, "Q138": 0.10, "Q159": 0.10,
                    "Q196": 0.10, "Q246": 0.10, "Q283": 0.10}
DIAMETRO_TELA_MM = {"Q61": 3.4, "Q75": 3.8, "Q92": 4.2, "Q113": 3.8, "Q138": 4.2, "Q159": 4.5,
                    "Q196": 5.0, "Q246": 5.6, "Q283": 6.0}


@dataclass
class VistaParede:
    numero: int
    vezes: int
    comprimento: float  # m
    altura: float  # m
    aberturas: list[tuple] = field(default_factory=list)  # (u0, v0, u1, v1) em m
    telas: list[tuple] = field(default_factory=list)  # (u0, v0, u1, v1, tipo)
    barras: list[tuple] = field(default_factory=list)  # ((u, v), (u, v), diam_mm)
    relacao: list[tuple] = field(default_factory=list)  # (quantidade, posição, diam_mm, comprimento_m) das legendas
    paineis: list[tuple] = field(default_factory=list)  # (tipo, largura_m, altura_m) dos rótulos dos painéis
    prancha: str = ""


def _bbox(e) -> tuple:
    xs = [p[0] for p in e["pts"]]
    ys = [p[1] for p in e["pts"]]
    r = e.get("raio", 0) or 0
    return min(xs) - r, min(ys) - r, max(xs) + r, max(ys) + r


def _dentro(b, reg) -> bool:
    return b[0] >= reg[0] and b[2] <= reg[2] and b[1] >= reg[1] and b[3] <= reg[3]


def _contorno(ents: list[dict], reg) -> tuple | None:
    """Caixa do contorno da parede em vista: o grupo de linhas da camada PAREDE mais alto da região
    (abaixo do contorno fica a planta da parede, baixa e comprida)."""
    sel = [_bbox(e) for e in ents if _dentro(_bbox(e), reg)]
    if not sel:
        return None
    u = unary_union([box(*b).buffer(1.5) for b in sel])
    partes = list(getattr(u, "geoms", [u]))
    alvo = max(partes, key=lambda g: (round(g.bounds[3] - g.bounds[1]), g.bounds[2] - g.bounds[0]))
    x0, y0, x1, y1 = alvo.bounds
    return x0 + 1.5, y0 + 1.5, x1 - 1.5, y1 - 1.5


def _retangulos(ents: list[dict], cx, folga=1.0) -> list[tuple]:
    """Caixas de grupos de linhas que se tocam (aberturas com o X, painéis de tela)."""
    sel = [_bbox(e) for e in ents]
    sel = [b for b in sel if b[0] >= cx[0] - folga and b[2] <= cx[2] + folga and b[1] >= cx[1] - folga and b[3] <= cx[3] + folga]
    if not sel:
        return []
    u = unary_union([box(*b).buffer(0.5) for b in sel])
    return [tuple(np.array(g.bounds) + [0.5, 0.5, -0.5, -0.5]) for g in getattr(u, "geoms", [u])]


def _paineis_tela(ents: list[dict], textos: list[dict], cx, escala) -> list[tuple]:
    """Painéis de tela: cada painel é um bloco (retângulo com uma diagonal) chamado "P1 - Q113 - 2.45x3.00";
    a diagonal dá a caixa do painel."""
    x0, y0 = cx[0], cx[1]
    saida = []
    for e in ents:
        if e["tipo"] not in ("linha", "poli") or len(e["pts"]) != 2:
            continue
        (a, b) = e["pts"]
        if abs(a[0] - b[0]) < 3 or abs(a[1] - b[1]) < 3:
            continue
        bx = (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
        c = ((bx[0] + bx[2]) / 2, (bx[1] + bx[3]) / 2)
        if not (cx[0] - 5 <= c[0] <= cx[2] + 5 and cx[1] - 40 <= c[1] <= cx[3] + 40):
            continue
        m = RX_TELA.search(e.get("bloco") or "")
        tipo = "Q" + m.group(1) if m else "Q113"
        saida.append(((bx[0] - x0) * escala, (bx[1] - y0) * escala, (bx[2] - x0) * escala, (bx[3] - y0) * escala, tipo))
    return saida


def _barras(ents: list[dict], textos: list[dict], cx, escala) -> list[tuple]:
    """Barras de reforço desenhadas sobre o contorno da parede (as que estão fora são o desenho
    das barras com a legenda)."""
    x0, y0 = cx[0], cx[1]
    diam_padrao = 8.0
    ds = [float(m.group(1).replace(",", ".")) for t in textos for m in [RX_DIAM.search(t.get("texto", ""))] if m]
    if ds:
        diam_padrao = max(set(ds), key=ds.count)
    saida = []
    for e in ents:
        if e["tipo"] not in ("linha", "poli", "arco"):
            continue
        pts = e["pts"]
        for a, b in zip(pts, pts[1:]):
            m = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            if not (cx[0] - 2 <= m[0] <= cx[2] + 2 and cx[1] - 2 <= m[1] <= cx[3] + 12):
                continue
            if math.dist(a, b) < 3:
                continue
            ua = (min(max(a[0], cx[0] - 30), cx[2] + 30) - x0) * escala
            ub = (min(max(b[0], cx[0] - 30), cx[2] + 30) - x0) * escala
            saida.append(((ua, (a[1] - y0) * escala), (ub, (b[1] - y0) * escala), diam_padrao))
    return saida


def ler_prancha_paredes(des: Desenho, escala: float = 0.01) -> dict[int, VistaParede]:
    """Vistas das paredes de uma prancha de armação, por número da parede."""
    titulos = []
    for e in des.entidades:
        if e["tipo"] == "texto":
            m = RX_TITULO.search(" ".join(e.get("texto", "").split()))
            if m:
                titulos.append((int(m.group(1)), int(m.group(2)), m.group(3).upper()[:4], e["pts"][0]))
    cam = lambda nome: [e for e in des.entidades if e["camada"].upper() == nome and e["tipo"] in ("linha", "poli", "arco", "circulo")]
    paredes, aberturas, telas, armaduras = cam("PAREDE"), cam("ABERTURA"), cam("TELA"), cam("ARMADURA")
    textos = [e for e in des.entidades if e["tipo"] == "texto"]
    vistas: dict[int, VistaParede] = {}
    for num, vezes, tipo, (tx, ty) in sorted(titulos, key=lambda t: (t[0], t[2])):
        prox = [t[3][0] for t in titulos if abs(t[3][1] - ty) < 60 and t[3][0] > tx + 30]
        reg = (tx - 40, ty - 450, min(prox + [tx + 3000]) - 10, ty + 5)
        cx = _contorno(paredes, reg)
        if cx is None:
            continue
        reg_txt = (cx[0] - 60, cx[1] - 60, cx[2] + 60, ty + 5)
        tx_reg = [t for t in textos if _dentro(_bbox(t), reg_txt)]
        v = vistas.get(num)
        if v is None:
            v = vistas[num] = VistaParede(numero=num, vezes=vezes, comprimento=(cx[2] - cx[0]) * escala,
                                          altura=(cx[3] - cx[1]) * escala, prancha=des.nome)
        if tipo == "FORM":
            v.comprimento, v.altura = (cx[2] - cx[0]) * escala, (cx[3] - cx[1]) * escala
            ab = [e for e in aberturas if _dentro(_bbox(e), (cx[0] - 1, cx[1] - 1, cx[2] + 1, cx[3] + 1))]
            v.aberturas = [((b[0] - cx[0]) * escala, (b[1] - cx[1]) * escala, (b[2] - cx[0]) * escala, (b[3] - cx[1]) * escala)
                           for b in _retangulos(ab, cx) if (b[2] - b[0]) > 20 and (b[3] - b[1]) > 20]
        elif tipo == "DIST":
            v.telas = _paineis_tela(telas, tx_reg, cx, escala)
            v.paineis = _rotulos_paineis(tx_reg)
        elif tipo == "ARMA":
            v.barras = _barras(armaduras, tx_reg, cx, escala)
            # as legendas completas ficam acima e ao lado do contorno: região do título até a próxima vista
            reg_leg = (tx - 40, ty - 600, reg[2], ty + 5)
            v.relacao = _legendas_barras([t for t in textos if _dentro(_bbox(t), reg_leg)])
    return vistas


def _legendas_barras(textos: list[dict]) -> list[tuple]:
    """Relação de barras da vista pelas legendas completas ("4 N1 Ø10.0 C=265"). As marcas curtas
    ("2 N3") só repetem a posição no desenho e não entram."""
    saida = []
    for t in textos:
        m = RX_LEGENDA_BARRA.match(" ".join(t.get("texto", "").split()))
        if m:
            q = int(m.group(1)) * (int(m.group(2)) if m.group(2) else 1)
            saida.append((q, int(m.group(3)), float(m.group(4).replace(",", ".")), float(m.group(5).replace(",", ".")) / 100))
    return saida


def _rotulos_paineis(textos: list[dict]) -> list[tuple]:
    saida = []
    for t in textos:
        for m in RX_PAINEL.finditer(" ".join(t.get("texto", "").split())):
            saida.append(("Q" + m.group(1), float(m.group(2).replace(",", ".")), float(m.group(3).replace(",", "."))))
    return saida


# ------------------------------------------------------------------ planta: etiquetas PAR.NN
def etiquetas_planta(des: Desenho, camada: str = "FO-SETAS") -> list[tuple[int, tuple, tuple | None]]:
    """(número, posição, direção da seta) das etiquetas de parede da planta de fôrma.

    A etiqueta é "PAR." + número (juntos ou em textos separados) com um triângulo cuja ponta aponta
    para a parede. A posição devolvida é a ponta do triângulo (ou o centro da etiqueta, sem ele)."""
    txt = [e for e in des.entidades if e["tipo"] == "texto" and e["camada"].upper() == camada.upper()]
    tri = []
    for e in des.entidades:
        if e["camada"].upper() == camada.upper() and e["tipo"] == "poli":
            pts = []
            for q in e["pts"]:
                if not any(math.dist(q, r) < 0.5 for r in pts):
                    pts.append(q)
            if len(pts) == 3:
                # ponta: o vértice oposto ao maior lado (a base)
                lados = [(math.dist(pts[i], pts[(i + 1) % 3]), (i + 2) % 3) for i in range(3)]
                k = max(lados)[1]
                ponta = pts[k]
                base = [pts[i] for i in range(3) if i != k]
                mb = ((base[0][0] + base[1][0]) / 2, (base[0][1] + base[1][1]) / 2)
                d = (ponta[0] - mb[0], ponta[1] - mb[1])
                n = math.hypot(*d) or 1
                tri.append((ponta, mb, (d[0] / n, d[1] / n)))
    saida = []
    pars = [t for t in txt if re.fullmatch(r"\s*PAR\.?\s*", t.get("texto", ""))]
    for t in txt:
        s = t.get("texto", "").strip()
        m = re.fullmatch(r"PAR\.?\s*(\d+)", s)
        c = None
        if m:
            h = t.get("altura") or 10.0
            num, c = int(m.group(1)), (t["pts"][0][0] + len(s) * h * 0.35, t["pts"][0][1] + h / 2)
        elif re.fullmatch(r"\d{1,2}", s) and pars:
            p = min(pars, key=lambda q: math.dist(q["pts"][0], t["pts"][0]))
            if math.dist(p["pts"][0], t["pts"][0]) < 55:
                num = int(s)
                c = ((p["pts"][0][0] + t["pts"][0][0]) / 2, (p["pts"][0][1] + t["pts"][0][1]) / 2)
        if c is None:
            continue
        perto = [x for x in tri if math.dist(x[1], c) < 60]
        if perto:
            ponta, _, d = min(perto, key=lambda x: math.dist(x[1], c))
            saida.append((num, ponta, d))
        else:
            saida.append((num, c, None))
    return saida


def _perfis_vista(v: VistaParede, passo: float) -> list[np.ndarray]:
    """Trechos cheios da vista ao longo do comprimento. A planta corta a parede a uma altura que não
    conhecemos (janelas altas de banheiro podem não aparecer): um perfil com todas as aberturas e
    outros só com as que passam por alturas típicas de corte."""
    n = max(int(round(v.comprimento / passo)), 1)
    perfis = []
    for h in (None, 1.0, 1.2, 1.5):
        cheio = np.ones(n, bool)
        for u0, v0, u1, v1 in v.aberturas:
            if h is None or v0 <= h <= v1:
                cheio[max(int(u0 / passo), 0):min(int(math.ceil(u1 / passo)), n)] = False
        if not any((cheio == q).all() for q in perfis):
            perfis.append(cheio)
    return perfis


def _hits(paredes, p: np.ndarray, alcance=1.6):
    """Paredes vizinhas da etiqueta: para cada direção (±x, ±y), distância até a face e eixo.

    Raios paralelos deslocados para os lados, porque a etiqueta costuma ficar em frente a uma janela."""
    res = []
    for d in (np.array([1.0, 0]), np.array([-1.0, 0]), np.array([0, 1.0]), np.array([0, -1.0])):
        lado = np.array([-d[1], d[0]])
        melhor = None
        for off in (0.0, 0.3, -0.3, 0.6, -0.6, 1.0, -1.0):
            q = p + lado * off
            inter = LineString([q, q + d * alcance]).intersection(paredes)
            if inter.is_empty:
                continue
            segs = list(getattr(inter, "geoms", [inter]))
            ts = sorted(tuple(sorted((float(np.dot(np.array(s.coords[0]) - q, d)), float(np.dot(np.array(s.coords[-1]) - q, d)))))
                        for s in segs)
            t0, t1 = ts[0]
            if t1 - t0 > 0.3:  # o raio correu por dentro de uma parede
                continue
            if melhor is None or t0 < melhor[0] - 0.02:
                melhor = (t0, d, (t0 + t1) / 2, q)
        if melhor:
            res.append(melhor)
    return sorted(res, key=lambda r: r[0])


def posicionar(vista: VistaParede, paredes, p_label: np.ndarray, passo=0.01, alcance=1.6, seta=None):
    """Acha a parede da etiqueta e o encaixe da vista nela.

    Devolve (origem, eixo_u, normal, pontuação): ponto em planta onde u=0, direção de u e a normal
    que aponta para quem olha; ou None.
    """
    perfis = _perfis_vista(vista, passo)
    L = len(perfis[0])
    melhor = None
    hits = _hits(paredes, p_label, alcance)
    if seta is not None:
        # só a parede para onde a seta aponta
        # sem parede nessa direção (janela alta, mureta): melhor não posicionar do que errar a parede
        hits = [h for h in hits if float(np.dot(h[1], seta)) > 0.9]
    for dist, d, meio, q in hits:
        eixo = np.array([-d[1], d[0]])  # ao longo da parede
        base = q + d * meio
        ext = vista.comprimento + 2.0
        ini_linha = base - eixo * ext
        inter = LineString([ini_linha, base + eixo * ext]).intersection(paredes.buffer(0.005))
        n = int(round(2 * ext / passo))
        planta = np.zeros(n, bool)
        for s in getattr(inter, "geoms", [inter]):
            if s.is_empty or s.length == 0:
                continue
            a = [float(np.dot(np.array(c) - ini_linha, eixo)) for c in (s.coords[0], s.coords[-1])]
            planta[int(min(a) / passo):int(math.ceil(max(a) / passo))] = True
        # a etiqueta (projetada no eixo) tem que cair dentro da vista
        centro = int(round(float(np.dot(p_label - ini_linha, eixo)) / passo))
        ini, fim = max(centro - L + 1, 0), min(centro, n - L)
        if fim < ini:
            continue
        janela = np.lib.stride_tricks.sliding_window_view(planta, L)[ini:fim + 1]
        # visto de quem está na etiqueta (olhando no sentido d), a direita é r = (d.y, -d.x)
        direita = np.array([d[1], -d[0]])
        for sentido in (1, -1):
            dir_u = direita * sentido
            s_eixo = 1 if np.dot(dir_u, eixo) > 0 else -1
            for perfil in perfis:
                prof = perfil if s_eixo == 1 else perfil[::-1]
                pont = (janela == prof).mean(axis=1)
                k = int(np.argmax(pont))
                sc = float(pont[k]) + (0.002 if sentido == 1 else 0) - dist * 0.01
                if melhor is None or sc > melhor[3]:
                    inicio = ini_linha + eixo * ((ini + k) * passo)
                    origem = inicio if s_eixo == 1 else inicio + eixo * (L * passo)
                    melhor = (origem, dir_u, -d, sc)
    return melhor


# ------------------------------------------------------------------ geometria 3D
def _malha_tela(u0, v0, u1, v1, esp, buracos) -> list[tuple]:
    """Fios da tela (segmentos em u,v), recortados nas aberturas."""
    rect = box(u0, v0, u1, v1)
    area = rect.difference(unary_union([box(*b) for b in buracos])) if buracos else rect
    segs = []
    if area.is_empty:
        return segs
    for u in np.arange(u0 + esp / 2, u1, esp):
        g = area.intersection(LineString([(u, v0 - 1), (u, v1 + 1)]))
        segs += [s for s in getattr(g, "geoms", [g]) if s.geom_type == "LineString" and s.length > 0.02]
    for v in np.arange(v0 + esp / 2, v1, esp):
        g = area.intersection(LineString([(u0 - 1, v), (u1 + 1, v)]))
        segs += [s for s in getattr(g, "geoms", [g]) if s.geom_type == "LineString" and s.length > 0.02]
    return [(s.coords[0], s.coords[-1]) for s in segs]


def armacao_paredes(cfg: dict, pasta: Path, cache: Path | None, plantas: list[dict]) -> dict:
    """Barras das paredes em coordenadas IFC locais, por nível estrutural.

    Devolve {"telas": {nivel: [(p0, p1)]}, "barras": {nivel: [(p0, p1, diam_mm)]}, "relatorio": [...]}.
    """
    est = cfg.get("estrutura", {})
    arm = cfg.get("armacao", {})
    escala = est.get("escala_desenho_m", 0.01)
    alin = est.get("alinhamento", {})
    dz = est.get("cota_estrutura_para_arquitetura", 0.10)
    niveis = {n["nome"]: n["cota"] for n in est.get("niveis", [])}
    por_arquivo = {p["arquivo"]: p for p in plantas}
    saida = {"telas": {}, "barras": {}, "relatorio": [], "tela_m2": {}, "barra_m": {},
             "relacao_m": {}, "paineis_m2": {}, "vistas_sem_posicao": {}}
    for grupo in arm.get("paredes", []):
        planta = por_arquivo.get(grupo["planta"])
        if planta is None:
            continue
        vistas: dict[int, VistaParede] = {}
        for arq in grupo["pranchas"]:
            if (pasta / arq).exists():
                # a primeira prancha que traz a parede vale (as revisões repetem paredes de folhas vizinhas)
                for k, vv in ler_prancha_paredes(ler_dwg(pasta / arq, cache), escala).items():
                    vistas.setdefault(k, vv)
        # relação de aço e painéis pelas legendas das vistas (não depende de a vista encaixar na planta):
        # cada vista vale "(Nx)" vezes no pavimento
        rel_m: dict = {}
        pain: dict = {}
        for v in vistas.values():
            for q, _pos, d, c in v.relacao:
                rel_m[d] = rel_m.get(d, 0.0) + q * c * v.vezes
            for tipo, la, al in v.paineis:
                pain[tipo] = pain.get(tipo, 0.0) + la * al * v.vezes
        des_planta = ler_dwg(pasta / grupo["planta"], cache)
        x0, y0 = planta["origem_desenho"]

        def para_local(p):
            g = _alinhar_ponto((p[0] * escala - x0, p[1] * escala - y0), alin)
            return np.array(g)
        paredes = planta["paredes"]
        telas, barras, feitos = [], [], []
        area_tela, comp_barra = 0.0, {}
        # para o visualizador: a parede de cada fio/barra e os painéis de tela (quadriláteros)
        ids_par, tela_pid, barra_pid, paineis = [], [], [], []
        for num, pos, seta in etiquetas_planta(des_planta):
            v = vistas.get(num)
            if v is None:
                saida["relatorio"].append({"parede": num, "planta": grupo["planta"], "situacao": "sem vista na prancha"})
                continue
            dir_seta = None
            if seta is not None:
                dir_seta = para_local((pos[0] + seta[0] / escala, pos[1] + seta[1] / escala)) - para_local(pos)
                dir_seta = dir_seta / (np.linalg.norm(dir_seta) or 1)
            r = posicionar(v, paredes, para_local(pos), seta=dir_seta)
            if r is None or r[3] < arm.get("pontuacao_min", 0.85):
                saida["relatorio"].append({"parede": num, "planta": grupo["planta"], "situacao": "não encaixou",
                                           "pontuacao": None if r is None else round(r[3], 3)})
                continue
            origem, dir_u, normal, sc = r
            chave = (round(origem[0], 1), round(origem[1], 1), round(dir_u[0]), round(dir_u[1]))
            chave2 = (round(origem[0] + dir_u[0] * v.comprimento, 1), round(origem[1] + dir_u[1] * v.comprimento, 1),
                      -round(dir_u[0]), -round(dir_u[1]))
            if chave in feitos or chave2 in feitos:
                continue
            feitos.append(chave)
            pid = len(ids_par)
            ids_par.append(f"PAR.{num:02d}")
            saida["relatorio"].append({"parede": num, "planta": grupo["planta"], "situacao": "ok", "pontuacao": round(sc, 3), "origem": [round(float(origem[0]), 2), round(float(origem[1]), 2)], "direcao": [round(float(dir_u[0])), round(float(dir_u[1]))],
                                       "comprimento": round(v.comprimento, 2), "telas": len(v.telas), "barras": len(v.barras)})
            P = lambda u, vv: (origem[0] + dir_u[0] * u, origem[1] + dir_u[1] * u, vv)
            for (u0, v0, u1, v1, tipo) in v.telas:
                area_tela += (u1 - u0) * (v1 - v0)
                esp = ESPACAMENTO_TELA.get(tipo, 0.10)
                for a, b in _malha_tela(u0, v0, u1, v1, esp, v.aberturas):
                    telas.append((P(*a), P(*b)))
                    tela_pid.append(pid)
                paineis.append(((P(u0, v0), P(u1, v0), P(u1, v1), P(u0, v1)), pid))
            for a, b, d in v.barras:
                barras.append((P(*a), P(*b), d))
                barra_pid.append(pid)
                comp_barra[d] = comp_barra.get(d, 0.0) + math.dist(a, b)
        saida.setdefault("detalhe", {})[grupo["planta"]] = {"paredes": ids_par, "tela_pid": tela_pid,
                                                            "barra_pid": barra_pid, "paineis": paineis}
        saida.setdefault("planta_do_nivel", {}).update({n: grupo["planta"] for n in grupo["pavimentos"]})
        saida.setdefault("z0_do_nivel", {}).update({n: niveis[n] + dz for n in grupo["pavimentos"] if n in niveis})
        for nome in grupo["pavimentos"]:
            if nome not in niveis:
                continue
            z0 = niveis[nome] + dz
            saida["telas"][nome] = [((a[0], a[1], a[2] + z0), (b[0], b[1], b[2] + z0)) for a, b in telas]
            saida["barras"][nome] = [((a[0], a[1], a[2] + z0), (b[0], b[1], b[2] + z0), d) for a, b, d in barras]
            saida["tela_m2"][nome] = area_tela
            saida["barra_m"][nome] = dict(comp_barra)
            saida["relacao_m"][nome] = dict(rel_m)
            saida["paineis_m2"][nome] = dict(pain)
            saida["vistas_sem_posicao"][nome] = sorted({r["parede"] for r in saida["relatorio"]
                                                        if r["planta"] == grupo["planta"] and r["situacao"] != "ok"})
    return saida


def _alinhar_ponto(p, alin: dict):
    x, y = p
    if alin.get("espelhar_y"):
        y = -y
    if alin.get("rotacao"):
        a = math.radians(alin["rotacao"])
        x, y = x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)
    return x + alin.get("dx", 0.0), y + alin.get("dy", 0.0)


# massa por área das telas soldadas padrão (kg/m²)
KG_M2_TELA = {"Q61": 0.97, "Q75": 1.21, "Q92": 1.48, "Q113": 1.80, "Q138": 2.20, "Q159": 2.52, "Q196": 3.11,
              "Q246": 3.91, "Q283": 4.48}
GRUPO_PAREDES = "Armação das paredes (pranchas)"
GRUPO_CONF_ACO = "Conferência do aço com a tabela do projetista"


def _fmt(v: float, casas: int = 1) -> str:
    return f"{v:,.{casas}f}".replace(",", "§").replace(".", ",").replace("§", ".")


def _diam_txt(d: float) -> str:
    return f"{d:.1f}".replace(".", ",")


def quantitativos(arm: dict, tabela: dict | None = None, pavimentos_tabela: list[dict] | None = None) -> list[dict]:
    """Telas (m², kg) e barras complementares (m, kg) das paredes, por torre, pelas legendas das
    pranchas (quantidade × comprimento de cada posição, vezes o "(Nx)" da vista e o número de
    pavimentos), e a conferência com a tabela de aço do projetista (`tabela`, kg por bitola).

    `pavimentos_tabela`: resumos por pavimento das pranchas (ex.: "Resumo do aço — Tipo"), cada um com
    `pavimento` (um dos pavimentos do grupo) e `kg` por bitola, para achar em que pavimento está a diferença.
    """
    linhas = []
    g = GRUPO_PAREDES
    # telas: área dos painéis pelos rótulos (P1 - Q113 - 2.45x3.00) de todas as vistas
    paineis: dict = {}
    for por_tipo in arm.get("paineis_m2", {}).values():
        for tipo, a in por_tipo.items():
            paineis[tipo] = paineis.get(tipo, 0.0) + a
    for tipo, a in sorted(paineis.items()):
        linhas.append({"grupo": g, "item": f"Tela soldada {tipo} (área dos painéis das vistas)", "unidade": "m²",
                       "por_torre": round(a, 1)})
        if tipo in KG_M2_TELA:
            linhas.append({"grupo": g, "item": f"Tela soldada {tipo} ({_fmt(KG_M2_TELA[tipo], 2)} kg/m²)", "unidade": "kg",
                           "por_torre": round(a * KG_M2_TELA[tipo], 1)})
    no3d = sum(arm.get("tela_m2", {}).values())
    if no3d:
        linhas.append({"grupo": g, "item": "Tela posicionada no 3D (paredes que encaixaram na planta)", "unidade": "m²",
                       "por_torre": round(no3d, 1)})
    # barras: relação pelas legendas
    rel: dict = {}
    for por_d in arm.get("relacao_m", {}).values():
        for d, m in por_d.items():
            rel[d] = rel.get(d, 0.0) + m
    for d, m in sorted(rel.items()):
        linhas.append({"grupo": g, "item": f"Barras complementares Ø{_diam_txt(d)} mm (legendas das vistas)", "unidade": "m",
                       "por_torre": round(m, 1)})
        if d in KG_M_BARRA:
            linhas.append({"grupo": g, "item": f"Barras complementares Ø{_diam_txt(d)} mm ({_fmt(KG_M_BARRA[d], 3)} kg/m)",
                           "unidade": "kg", "por_torre": round(m * KG_M_BARRA[d], 1)})
    sem = sum(1 for r in arm.get("relatorio", []) if r.get("situacao") != "ok")
    tot_pos = len(arm.get("relatorio", []))
    if sem:
        linhas.append({"grupo": g, "item": (f"Paredes sem posição no 3D (de {tot_pos} posições; entram na relação de aço, "
                                            "não no modelo)"), "unidade": "un", "por_torre": sem})
    if not tabela:
        return linhas
    # conferência com a tabela do projetista (kg por bitola, para a torre)
    kg_modelo = {d: m * KG_M_BARRA.get(d, 0.0) for d, m in rel.items()}
    ref = {float(k): v for k, v in tabela.get("vergalhao_kg", {}).items()}
    for d in sorted(set(ref) | set(kg_modelo)):
        r, mdl = ref.get(d), kg_modelo.get(d, 0.0)
        if r is None:
            item = f"Paredes Ø{_diam_txt(d)}: não consta na tabela"
        else:
            dif = (mdl - r) / r * 100 if r else 0.0
            item = f"Paredes Ø{_diam_txt(d)}: tabela {_fmt(r)} kg ({dif:+.0f}%)"
        linhas.append({"grupo": GRUPO_CONF_ACO, "item": item, "unidade": "kg", "por_torre": round(mdl, 1),
                       **({"referencia": r} if r is not None else {})})
    padrao = tabela.get("tela_padrao_m")
    for tipo, qtde in tabela.get("telas", {}).items():
        if padrao and tipo in paineis:
            a_pad = padrao[0] * padrao[1]
            equiv = paineis[tipo] / a_pad
            linhas.append({"grupo": GRUPO_CONF_ACO,
                           "item": (f"Telas {tipo} das paredes: tabela {qtde} telas de {_fmt(padrao[0], 2)}×{_fmt(padrao[1], 2)} m "
                                    f"({_fmt(qtde * a_pad, 0)} m²); painéis das vistas equivalem a {equiv:.0f} telas "
                                    f"(sobra de corte e traspasse {(1 - paineis[tipo] / (qtde * a_pad)) * 100:.0f}%)"),
                           "unidade": "telas", "por_torre": round(equiv, 1), "referencia": qtde})
    # por pavimento: onde está a diferença
    for it in pavimentos_tabela or []:
        pav = it["pavimento"]
        por_d = arm.get("relacao_m", {}).get(pav)
        if por_d is None:
            continue
        for k, r in it.get("kg", {}).items():
            d = float(k)
            mdl = por_d.get(d, 0.0) * KG_M_BARRA.get(d, 0.0)
            if not r and not mdl:
                continue
            dif = f"{(mdl - r) / r * 100:+.0f}%" if r else "não consta"
            linhas.append({"grupo": GRUPO_CONF_ACO,
                           "item": f"{it.get('nome', pav)} Ø{_diam_txt(d)}: resumo da prancha {_fmt(r, 2)} kg ({dif})",
                           "unidade": "kg", "por_torre": round(mdl, 2), "referencia": r, "por_pavimento": True})
    return linhas


# ------------------------------------------------------------------ lajes
TITULOS_LAJE = {
    "inferior": re.compile(r"ARMADURA\s+INFERIOR\s+PRINCIPAL", re.I),
    "reforco_inferior": re.compile(r"ARMADURA\s+INFERIOR\s+DE\s+REFOR", re.I),
    "superior": re.compile(r"ARMADURA\s+SUPERIOR\s+DE\s+REFOR", re.I),
}
RX_DOBRA = re.compile(r"\(\s*(\d+[.,]\d+)\s*\+\s*(\d+[.,]\d+)\s*\)")


def _plantas_da_prancha(des: Desenho, camada="FO-PAREDE", folga=100.0) -> list[tuple]:
    """Caixas das plantas desenhadas na prancha (grupos de linhas de parede)."""
    geoms = [box(*_bbox(e)).buffer(folga) for e in des.entidades
             if e["camada"].upper() == camada and e["tipo"] in ("linha", "poli")]
    if not geoms:
        return []
    u = unary_union(geoms)
    caixas = []
    for g in getattr(u, "geoms", [u]):
        x0, y0, x1, y1 = g.bounds
        caixas.append((x0 + folga, y0 + folga, x1 - folga, y1 - folga))
    return [c for c in caixas if (c[2] - c[0]) > 500 and (c[3] - c[1]) > 500]


def _origem_planta(des: Desenho, caixa, escala) -> tuple[float, float] | None:
    """Canto inferior esquerdo das paredes da planta (mesma convenção das plantas de fôrma)."""
    from .estrutura import _fechar
    from .paredes_dwg import planta_paredes
    ents = [e for e in des.entidades if e["camada"].upper() == "FO-PAREDE" and e["tipo"] in ("linha", "poli")]
    planta, _ = planta_paredes(ents, escala, caixa)
    if planta is None:
        return None
    planta = _fechar(planta)
    return planta.bounds[0], planta.bounds[1]


def _diagonais(des: Desenho, caixa, camadas=("DT-TELA", "DT-ARMADURA_POS")) -> list[tuple]:
    """Painéis de tela (caixa da diagonal) dentro da planta, com o nome do bloco."""
    res = []
    for e in des.entidades:
        if e["camada"].upper() not in camadas or e["tipo"] not in ("linha", "poli") or len(e["pts"]) != 2:
            continue
        (a, b) = e["pts"]
        if abs(a[0] - b[0]) < 3 or abs(a[1] - b[1]) < 3:
            continue
        bx = (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
        if _dentro(bx, (caixa[0] - 20, caixa[1] - 20, caixa[2] + 20, caixa[3] + 20)):
            res.append((bx, e.get("bloco") or ""))
    return res


def ler_prancha_laje(des: Desenho, escala: float = 0.01, tamanho: tuple | None = None) -> dict:
    """Telas inferiores, telas superiores (com a dobra para a parede) e barras de reforço inferiores de
    uma prancha de laje, em metros relativos ao canto das paredes de cada planta."""
    textos = [e for e in des.entidades if e["tipo"] == "texto"]
    caixas = _plantas_da_prancha(des)
    saida = {"inferior": [], "superior": [], "reforco_inferior": []}
    for chave, rx in TITULOS_LAJE.items():
        tit = [t for t in textos if rx.search(" ".join(t.get("texto", "").split()))]
        if not tit:
            continue
        tx, ty = tit[0]["pts"][0]
        if tamanho:
            # a planta fica logo acima do título, alinhada pela esquerda; o tamanho vem da planta de fôrma
            w, hh = tamanho[0] / escala, tamanho[1] / escala
            cx = (tx - 80, ty, tx + w + 150, ty + hh + 250)
        else:
            cand = [c for c in caixas if c[0] - 300 <= tx <= c[2] and c[1] >= ty - 50]
            if not cand:
                continue
            cx = min(cand, key=lambda c: c[1] - ty)
        org = _origem_planta(des, cx, escala)
        if org is None:
            # planta só com as telas (sem as paredes): as telas começam a 2,5 cm da face externa
            diag = _diagonais(des, cx)
            if not diag:
                continue
            org = (min(b[0] for b, _ in diag) * escala - 0.025, min(b[1] for b, _ in diag) * escala - 0.025)  # cobrimento de 2,5 cm
            saida.setdefault("sem_paredes", []).append(chave)
        ox, oy = org
        P = lambda p: (p[0] * escala - ox, p[1] * escala - oy)
        if chave in ("inferior", "superior"):
            for bx, nome in _diagonais(des, cx):
                m = RX_TELA.search(nome)
                dob = RX_DOBRA.search(nome)
                (x0, y0), (x1, y1) = P(bx[:2]), P(bx[2:])
                saida[chave].append({"caixa": (x0, y0, x1, y1), "tela": "Q" + m.group(1) if m else "Q113",
                                     "dobra": float(dob.group(2).replace(",", ".")) if dob else 0.0, "nome": nome})
        else:
            ds = [float(m.group(1).replace(",", ".")) for t in textos if _dentro(_bbox(t), cx)
                  for m in [RX_DIAM.search(t.get("texto", ""))] if m]
            d = max(set(ds), key=ds.count) if ds else 5.0
            for e in des.entidades:
                if e["camada"].upper() != "DT-ARMADURA_REBATIDA" or e["tipo"] not in ("linha", "poli"):
                    continue
                if not _dentro(_bbox(e), cx):
                    continue
                for a, b in zip(e["pts"], e["pts"][1:]):
                    if math.dist(a, b) > 20:
                        saida[chave].append((P(a), P(b), d))
    return saida


def _grade(x0, y0, x1, y1, esp) -> list[tuple]:
    segs = [((x, y0), (x, y1)) for x in np.arange(x0 + esp / 2, x1, esp)]
    segs += [((x0, y), (x1, y)) for y in np.arange(y0 + esp / 2, y1, esp)]
    return segs


def armacao_lajes(cfg: dict, pasta: Path, cache: Path | None, plantas: list[dict]) -> dict:
    """Telas e reforços das lajes por nível (coordenadas IFC locais)."""
    est = cfg.get("estrutura", {})
    escala = est.get("escala_desenho_m", 0.01)
    alin = est.get("alinhamento", {})
    dz = est.get("cota_estrutura_para_arquitetura", 0.10)
    h = est.get("espessura_laje", 0.10)
    cob = cfg.get("armacao", {}).get("cobrimento_laje", 0.02)
    niveis = {n["nome"]: n["cota"] for n in est.get("niveis", [])}
    por_arquivo = {p["arquivo"]: p for p in plantas}
    saida = {"inferior": {}, "superior": {}, "barras": {}, "tela_m2": {}, "barra_m": {}}
    for grupo in cfg.get("armacao", {}).get("lajes", []):
        arq = pasta / grupo["prancha"]
        if not arq.exists():
            continue
        paredes = por_arquivo.get(grupo.get("planta_paredes"), {}).get("paredes")
        tam = None
        if paredes is not None:
            b = paredes.bounds
            tam = (b[2] - b[0], b[3] - b[1])
        lido = ler_prancha_laje(ler_dwg(arq, cache), escala, tam)
        A = lambda p: _alinhar_ponto(p, alin)
        inf, sup, barras, area = [], [], [], 0.0
        pain_inf, pain_sup = [], []  # quadriláteros dos painéis (visualização simplificada)
        for t in lido["inferior"]:
            x0, y0, x1, y1 = t["caixa"]
            area += (x1 - x0) * (y1 - y0)
            for a, b in _grade(x0, y0, x1, y1, ESPACAMENTO_TELA.get(t["tela"], 0.10)):
                inf.append(((*A(a), -h + cob), (*A(b), -h + cob)))
            pain_inf.append(tuple((*A(c), -h + cob) for c in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))))
        for t in lido["superior"]:
            x0, y0, x1, y1 = t["caixa"]
            esp = ESPACAMENTO_TELA.get(t["tela"], 0.10)
            area += (x1 - x0) * (y1 - y0)
            for a, b in _grade(x0, y0, x1, y1, esp):
                sup.append(((*A(a), -cob), (*A(b), -cob)))
            pain_sup.append(tuple((*A(c), -cob) for c in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))))
            if t["dobra"] and paredes is not None:
                # tela "TS" em L: a aba desce na parede pelo lado comprido mais perto do eixo de uma parede
                lados = ([((x0, y0), (x1, y0)), ((x0, y1), (x1, y1))] if (x1 - x0) >= (y1 - y0)
                         else [((x0, y0), (x0, y1)), ((x1, y0), (x1, y1))])
                lado = min(lados, key=lambda s: paredes.distance(Point(*A(((s[0][0] + s[1][0]) / 2, (s[0][1] + s[1][1]) / 2)))))
                (p0, p1), L = lado, t["dobra"]
                area += math.dist(p0, p1) * L
                comp = math.dist(p0, p1)
                u = ((p1[0] - p0[0]) / comp, (p1[1] - p0[1]) / comp)
                for s in np.arange(esp / 2, comp, esp):
                    q = A((p0[0] + u[0] * s, p0[1] + u[1] * s))
                    sup.append(((*q, -cob), (*q, -cob - L)))
                for zz in np.arange(esp / 2, L, esp):
                    sup.append(((*A(p0), -cob - zz), (*A(p1), -cob - zz)))
                pain_sup.append(((*A(p0), -cob), (*A(p1), -cob), (*A(p1), -cob - L), (*A(p0), -cob - L)))
        comp_b: dict = {}
        for a, b, d in lido["reforco_inferior"]:
            barras.append(((*A(a), -h + cob + 0.01), (*A(b), -h + cob + 0.01), d))
            comp_b[d] = comp_b.get(d, 0.0) + math.dist(a, b)
        for nome in grupo["lajes"]:
            if nome not in niveis:
                continue
            zl = niveis[nome] + dz
            mv = lambda s: tuple((a[0], a[1], a[2] + zl) for a in s[:2]) + tuple(s[2:])
            saida["inferior"][nome] = [mv(s) for s in inf]
            saida["superior"][nome] = [mv(s) for s in sup]
            saida["barras"][nome] = [mv(s) for s in barras]
            saida["tela_m2"][nome] = area
            saida["barra_m"][nome] = dict(comp_b)
            saida.setdefault("paineis_inferior", {})[nome] = [tuple((c[0], c[1], c[2] + zl) for c in q) for q in pain_inf]
            saida.setdefault("paineis_superior", {})[nome] = [tuple((c[0], c[1], c[2] + zl) for c in q) for q in pain_sup]
    return saida


def quantitativos_lajes(arm: dict) -> list[dict]:
    """Telas (m², com as abas das telas em L) e barras de reforço desenhadas das lajes, por torre."""
    linhas = []
    tela = sum(arm["tela_m2"].values())
    g = "Armação das lajes (pranchas)"
    if tela:
        linhas.append({"grupo": g, "item": "Telas soldadas Q113 inferior e superior (área dos painéis)", "unidade": "m²",
                       "por_torre": round(tela, 1)})
        linhas.append({"grupo": g, "item": "Telas soldadas Q113 (1,80 kg/m²)", "unidade": "kg",
                       "por_torre": round(tela * KG_M2_TELA["Q113"], 1)})
    tot: dict = {}
    for por_d in arm["barra_m"].values():
        for d, m in por_d.items():
            tot[d] = tot.get(d, 0.0) + m
    for d, m in sorted(tot.items()):
        linhas.append({"grupo": g, "item": f"Reforço inferior Ø{d:g} mm (linhas desenhadas na planta)", "unidade": "m",
                       "por_torre": round(m, 1)})
    return linhas
