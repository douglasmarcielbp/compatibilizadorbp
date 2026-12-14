"""Arquitetura a partir das pranchas em PDF (quando não há IFC de arquitetura).

O PDF vetorial da planta baixa (escala 1:50) traz:
- paredes como áreas preenchidas em cinza (hachura de corte);
- ambientes como dois textos: "A= 12,04 m²" e o nome logo abaixo;
- esquadrias como dois textos: dimensões ("80x210" ou "160x100/1,12" = largura × altura / peitoril)
  e o código ("PM80", "J05").

Cada planta é levada às coordenadas IFC locais do bloco pelo canto inferior esquerdo das paredes,
que coincide com o da planta de fôrma (mesmo `alinhamento` da estrutura). Com isso a arquitetura
pode ser comparada com a estrutura (paredes que só existem em uma das duas) e os ambientes e
esquadrias entram no viewer.
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np
from shapely import affinity
from shapely.geometry import Point, Polygon, box
from shapely.ops import unary_union

from .ifc_leitor import Elemento

PT_M = 0.0254 / 72  # 1 pt em metros, no papel
AREA = re.compile(r"^A\s*=\s*([\d.,]+)\s*m")
DIM = re.compile(r"^(\d{2,3})\s*[xX]\s*(\d{2,3})(?:\s*/\s*([\d,]+))?$")
COD = re.compile(r"^(J\d{2}|P[A-Z]{0,2}\d{2,3}|PV\d+|PM\d+|PA\d+|PC\d+|PJ\d+)$")


def _poligonos_do_desenho(g) -> list[Polygon]:
    """Converte um caminho do PyMuPDF (itens l/re/qu/c) em polígonos (um por subcaminho)."""
    subs, atual = [], []

    def ponto(p):
        nonlocal atual
        q = (p.x, p.y)
        if atual and (abs(atual[-1][0] - q[0]) > 1e-3 or abs(atual[-1][1] - q[1]) > 1e-3):
            atual.append(q)
        elif not atual:
            atual.append(q)

    for it in g["items"]:
        op = it[0]
        if op == "re":
            r = it[1]
            subs.append([(r.x0, r.y0), (r.x1, r.y0), (r.x1, r.y1), (r.x0, r.y1)])
            continue
        if op == "qu":
            q = it[1]
            subs.append([(q.ul.x, q.ul.y), (q.ur.x, q.ur.y), (q.lr.x, q.lr.y), (q.ll.x, q.ll.y)])
            continue
        ini = it[1]
        if atual and (abs(atual[-1][0] - ini.x) > 1e-3 or abs(atual[-1][1] - ini.y) > 1e-3):
            subs.append(atual)
            atual = []
        ponto(ini)
        ponto(it[-1])
    if atual:
        subs.append(atual)
    # subcaminhos internos são furos (regra par-ímpar): diferença simétrica acumulada
    res = None
    for s in subs:
        if len(s) >= 3:
            p = Polygon(s).buffer(0)
            if not p.is_empty and p.area > 0:
                res = p if res is None else res.symmetric_difference(p)
    if res is None or res.is_empty:
        return []
    return [g for g in getattr(res, "geoms", [res]) if g.area > 0]


def _linhas_texto(pagina, regiao):
    x0, y0, x1, y1 = regiao
    linhas = []
    for b in pagina.get_text("dict")["blocks"]:
        for ln in b.get("lines", []):
            bx = ln["bbox"]
            cx, cy = (bx[0] + bx[2]) / 2, (bx[1] + bx[3]) / 2
            if x0 <= cx <= x1 and y0 <= cy <= y1:
                t = " ".join(s["text"] for s in ln["spans"]).strip()
                if t:
                    linhas.append({"t": t, "x": cx, "y": cy, "bbox": bx})
    return linhas


def ler_planta(pdf: Path, regiao: list[float], escala: float = 50, cinza_paredes=(0.75, 0.78),
               tol_cor: float = 0.01) -> dict:
    """Lê uma planta (região da folha, em pt) e devolve paredes, ambientes e esquadrias em metros.

    Coordenadas de saída: origem no canto inferior esquerdo das paredes, y para cima.
    """
    import pymupdf
    doc = pymupdf.open(str(pdf))
    pg = doc[0]
    x0, y0, x1, y1 = regiao
    s = PT_M * escala
    polys = []
    for g in pg.get_drawings():
        f = g.get("fill")
        r = g["rect"]
        if not f or not (r.x0 >= x0 and r.x1 <= x1 and r.y0 >= y0 and r.y1 <= y1):
            continue
        if abs(f[0] - f[1]) < 1e-3 and abs(f[1] - f[2]) < 1e-3 and any(abs(f[0] - c) < tol_cor for c in cinza_paredes):
            polys += _poligonos_do_desenho(g)
    if not polys:
        raise ValueError(f"{pdf.name}: nenhuma parede (preenchimento cinza) na região {regiao}")
    paredes_pt = unary_union(polys)
    bx = paredes_pt.bounds
    ox, oy = bx[0], bx[3]  # canto inferior esquerdo (y do PDF cresce para baixo)

    def m(x, y):
        return ((x - ox) * s, (oy - y) * s)

    paredes = affinity.affine_transform(paredes_pt, [s, 0, 0, -s, -ox * s, oy * s]).buffer(0)
    linhas = _linhas_texto(pg, regiao)

    # ambientes: "A= x m²" + nome logo acima, alinhado
    ambientes = []
    for ln in linhas:
        a = AREA.match(ln["t"])
        if not a:
            continue
        acima = [o for o in linhas if o is not ln and 0 < ln["y"] - o["y"] < 14 and abs(o["x"] - ln["x"]) < 6
                 and re.search(r"[A-ZÀ-Ú]{3}", o["t"])]
        nome = min(acima, key=lambda o: ln["y"] - o["y"])["t"] if acima else "AMBIENTE"
        ambientes.append({"nome": nome, "area": float(a.group(1).replace(".", "").replace(",", ".")),
                          "ponto": m(ln["x"], ln["y"] - 4)})

    # esquadrias: dimensões + código (logo abaixo ou acima)
    esquadrias = []
    for ln in linhas:
        d = DIM.match(ln["t"].replace(" ", ""))
        if not d:
            continue
        perto = [o for o in linhas if COD.match(o["t"].replace(" ", "")) and abs(o["y"] - ln["y"]) < 14
                 and abs(o["x"] - ln["x"]) < 30]
        if not perto:
            continue
        cod = min(perto, key=lambda o: abs(o["y"] - ln["y"]) + abs(o["x"] - ln["x"]))["t"].replace(" ", "")
        larg, alt = int(d.group(1)) / 100, int(d.group(2)) / 100
        peit = float(d.group(3).replace(",", ".")) if d.group(3) else 0.0
        esquadrias.append({"codigo": cod, "largura": larg, "altura": alt, "peitoril": peit,
                           "tipo": "janela" if cod.startswith("J") else "porta",
                           "ponto": m(ln["x"], ln["y"])})
    return {"paredes": paredes, "ambientes": ambientes, "esquadrias": esquadrias,
            "tamanho": ((bx[2] - bx[0]) * s, (bx[3] - bx[1]) * s)}


def _fechamento_direcional(geom, f: float, eixo: str, k: float = 50.0):
    """Fechamento só ao longo de um eixo (x ou y): liga pontas de paredes alinhadas sem encher ambientes."""
    sx, sy = (1.0, k) if eixo == "x" else (k, 1.0)
    g = affinity.scale(geom, sx, sy, origin=(0, 0))
    g = g.buffer(f, join_style=2).buffer(-f, join_style=2)
    return affinity.scale(g, 1 / sx, 1 / sy, origin=(0, 0))


def _vao_da_esquadria(paredes, ponto, largura, raio_busca=None, esp_max=0.25):
    """Vão (retângulo largura × espessura da parede) mais próximo do rótulo da esquadria.

    Fecha as paredes só em volta do rótulo e só na direção de cada parede (x e y), com raio pouco
    maior que meia largura, e fica com as peças estreitas (espessura de parede) e compridas (largura
    da esquadria) do que foi preenchido.
    """
    p = Point(ponto)
    r = raio_busca or (largura + 1.2)
    local = paredes.intersection(p.buffer(r))
    f = largura / 2 + 0.15
    melhores = []
    for eixo in ("x", "y"):
        fech = _fechamento_direcional(local, f, eixo)
        dif = fech.difference(local.buffer(0.003))
        for g in getattr(dif, "geoms", [dif]):
            if g.area < 0.01:
                continue
            x0, y0, x1, y1 = g.bounds
            comp, esp = (x1 - x0, y1 - y0) if eixo == "x" else (y1 - y0, x1 - x0)
            if esp <= esp_max and abs(comp - largura) <= max(0.2, 0.15 * largura):
                melhores.append((g.distance(p), box(x0, y0, x1, y1), comp))
    if not melhores:
        return None
    d, g, comp = min(melhores, key=lambda t: t[0])
    return g, comp, d


def _ambiente_poligono(paredes, contorno, ponto, area_texto, fechamento=0.5):
    """Polígono do ambiente: espaço livre (contorno − paredes com portas fechadas) que contém o rótulo."""
    fech = paredes.buffer(fechamento, join_style=2).buffer(-fechamento, join_style=2)
    livre = contorno.difference(fech)
    p = Point(ponto)
    for g in getattr(livre, "geoms", [livre]):
        if g.contains(p):
            if area_texto and abs(g.area - area_texto) / area_texto > 0.2:
                return None
            return g
    return None


def _alinhar(geom, alin):
    from .estrutura import _alinhar as al
    return al(geom, alin)


def _extrudar(poly, z0, z1):
    from .estrutura import _extrudar as ex
    return ex(poly, z0, z1)


def _registrar(arq, est, passo=0.01, alcance=0.12):
    """Pequeno deslocamento (dx, dy) que mais sobrepõe as paredes da arquitetura às da estrutura."""
    melhor, dd = -1.0, (0.0, 0.0)
    est_b = est.buffer(0)
    passos = np.arange(-alcance, alcance + 1e-9, passo)
    for dx in passos:
        for dy in passos:
            a = affinity.translate(arq, dx, dy).intersection(est_b).area
            if a > melhor:
                melhor, dd = a, (float(dx), float(dy))
    return dd


def elementos_arquitetura(cfg: dict, pasta: Path, pavimentos: list[dict],
                          plantas_est: list[dict] | None = None) -> tuple[list[Elemento], list[dict]]:
    """Ambientes (pisos) e esquadrias como `Elemento`s, e as plantas lidas (para as regras).

    config.json -> "arquitetura_pdf": {"arquivo", "escala", "plantas": [{"nome", "regiao", "pavimentos"}]}

    Na planta de arquitetura as paredes aparecem contínuas nas janelas; os vãos vêm da planta de fôrma
    (`plantas_est`, de estrutura.carregar_plantas). Cada esquadria é posta no vão da estrutura mais
    próximo do seu rótulo; quando não há vão compatível vira apontamento.
    """
    apdf = cfg.get("arquitetura_pdf") or {}
    arq = pasta / apdf.get("arquivo", "")
    if not apdf or not arq.exists():
        return [], []
    alin = cfg.get("estrutura", {}).get("alinhamento", {})
    elev = {p["nome"]: p["elevacao"] for p in pavimentos}
    els: list[Elemento] = []
    plantas = []
    for pl in apdf.get("plantas", []):
        lida = ler_planta(arq, pl["regiao"], apdf.get("escala", 50))
        pe = next((p for p in (plantas_est or []) if pl["pavimentos"][0] in p["pavimentos"]), None)
        par = _alinhar(lida["paredes"], alin)
        dd = _registrar(par, pe["paredes"]) if pe else (0.0, 0.0)
        par = affinity.translate(par, *dd)

        def pto(xy):
            g = affinity.translate(_alinhar(Point(xy), alin), *dd)
            return (g.x, g.y)

        fech = par.buffer(0.8, join_style=2).buffer(-0.8, join_style=2)
        contorno = unary_union([Polygon(g.exterior) for g in getattr(fech, "geoms", [fech])])
        ambientes = []
        for amb in lida["ambientes"]:
            g = _ambiente_poligono(par, contorno, pto(amb["ponto"]), amb["area"])
            ambientes.append({**amb, "ponto": pto(amb["ponto"]), "poligono": g})
        esquadrias = []
        for esq in lida["esquadrias"]:
            p = pto(esq["ponto"])
            achado = _vao_da_esquadria(pe["paredes"], p, esq["largura"]) if pe else None
            esquadrias.append({**esq, "ponto": p, "vao": achado[0] if achado else None,
                               "vao_largura": round(achado[1], 3) if achado else None,
                               "distancia_rotulo": round(achado[2], 2) if achado else None})
        plantas.append({**pl, "paredes": par, "esquadrias": esquadrias, "ambientes": ambientes, "registro": dd})
        for nome_pav in pl["pavimentos"]:
            z = elev.get(nome_pav)
            if z is None:
                continue
            for k, amb in enumerate(ambientes):
                if amb["poligono"] is None:
                    continue
                v, f = _extrudar(amb["poligono"], z, z + 0.01)
                els.append(Elemento(guid=f"ARQ-{nome_pav}-AMB{k:02d}", classe="PDF",
                                    nome=f"{amb['nome']} ({amb['area']:.2f} m²)".replace(".", ","),
                                    categoria="ambiente", verts=v, faces=f, pavimento=nome_pav,
                                    props={"area_projeto": amb["area"], "area_desenho": round(amb["poligono"].area, 2)}))
            for k, esq in enumerate(esquadrias):
                if esq["vao"] is None:
                    continue
                z0 = z + esq["peitoril"]
                v, f = _extrudar(esq["vao"], z0, z0 + esq["altura"])
                els.append(Elemento(guid=f"ARQ-{nome_pav}-{esq['codigo']}-{k:02d}", classe="PDF",
                                    nome=f"{esq['codigo']} {int(round(esq['largura']*100))}×{int(round(esq['altura']*100))}",
                                    categoria=esq["tipo"], verts=v, faces=f, pavimento=nome_pav,
                                    props={k2: esq[k2] for k2 in ("codigo", "largura", "altura", "peitoril", "vao_largura")}))
    return els, plantas


def comparar(plantas_arq: list[dict], plantas_est: list[dict], pavimentos: list[dict],
             min_area: float = 0.04, min_larg: float = 0.07, folga_porta=(0.04, 0.10), folga_janela=(-0.01, 0.04)):
    """Regras arquitetura (PDF) × estrutura (DWG).

    - parede_arq_x_est: trecho de parede só na estrutura, ou só na arquitetura fora dos vãos de esquadria;
    - vao_sem_esquadria: vão da estrutura sem esquadria da arquitetura (e vice-versa);
    - vao_diferente: vão da fôrma − largura nominal da esquadria fora da folga aceita
      (porta: batente/contramarco, padrão 4 a 10 cm; janela: −1 a +4 cm).
    """
    from .regras import Interferencia
    elev = {p["nome"]: p["elevacao"] for p in pavimentos}
    res = []
    for pa in plantas_arq:
        pav = pa["pavimentos"][0]
        pe = next((p for p in plantas_est if pav in p["pavimentos"]), None)
        if pe is None:
            continue
        z = elev.get(pav, 0.0)
        a, e = pa["paredes"], pe["paredes"]
        vaos_esq = unary_union([x["vao"].buffer(0.08) for x in pa["esquadrias"] if x["vao"] is not None] or [Point(0, 0).buffer(0)])
        for geom, so_em, outra in ((a.difference(e.buffer(0.03)).difference(vaos_esq), "arquitetura", "estrutura"),
                                   (e.difference(a.buffer(0.03)), "estrutura", "arquitetura")):
            for g in getattr(geom, "geoms", [geom]):
                if g.is_empty or g.area < min_area:
                    continue
                mrr = g.minimum_rotated_rectangle
                xs, ys = mrr.exterior.coords.xy
                lados = sorted([Point(xs[0], ys[0]).distance(Point(xs[1], ys[1])),
                                Point(xs[1], ys[1]).distance(Point(xs[2], ys[2]))])
                if lados[0] < min_larg:
                    continue
                c = g.representative_point()
                if so_em == "arquitetura":
                    desc = (f"Trecho de parede de {lados[1]:.2f} m na arquitetura que não existe na fôrma "
                            f"(vão na estrutura sem esquadria na planta, ou parede deslocada).")
                else:
                    desc = f"Trecho de parede de concreto de {lados[1]:.2f} m que não aparece na planta de arquitetura."
                res.append(Interferencia(
                    regra="parede_arq_x_est", disciplinas=["Arquitetura", "Estrutura"],
                    gravidade="alta" if lados[1] > 0.5 else "média",
                    ponto=[c.x, c.y, z + 1.0], pavimento=pav, descricao=desc.replace(".", ",", 1) + f" ({pa.get('nome', pav)})",
                    sugestao="Conferir a planta de fôrma com a planta baixa de arquitetura.",
                    valor=round(lados[1], 3), tipos=[f"parede só na {so_em}"]))
        for esq in pa["esquadrias"]:
            px, py = esq["ponto"]
            if esq["vao"] is None:
                res.append(Interferencia(
                    regra="esquadria_sem_vao", disciplinas=["Arquitetura", "Estrutura"], gravidade="alta",
                    ponto=[px, py, z + esq["peitoril"] + esq["altura"] / 2], pavimento=pav,
                    descricao=(f"Esquadria {esq['codigo']} ({esq['largura']*100:.0f}×{esq['altura']*100:.0f}) sem vão "
                               f"compatível na planta de fôrma por perto."),
                    sugestao="Conferir posição e largura do vão na fôrma.", tipos=[esq["codigo"]]))
                continue
            dif = esq["vao_largura"] - esq["largura"]
            fmin, fmax = folga_porta if esq["tipo"] == "porta" else folga_janela
            if not (fmin - 1e-6 <= dif <= fmax + 1e-6):
                c = esq["vao"].centroid
                res.append(Interferencia(
                    regra="vao_diferente", disciplinas=["Arquitetura", "Estrutura"],
                    gravidade="alta" if dif < fmin else "média",
                    ponto=[c.x, c.y, z + esq["peitoril"] + esq["altura"] / 2], pavimento=pav,
                    descricao=(f"Esquadria {esq['codigo']} com {esq['largura']*100:.0f} cm de largura e vão na fôrma "
                               f"de {esq['vao_largura']*100:.0f} cm ({dif*100:+.0f} cm; folga aceita {fmin*100:+.0f} a {fmax*100:+.0f} cm)."),
                    sugestao="Ajustar o vão da fôrma ou a esquadria (considerar a folga de instalação do fabricante).",
                    valor=round(dif, 3), tipos=[esq["codigo"]]))
    return res


def vergas_e_peitoris(plantas_arq: list[dict], estrutura: list[Elemento], pavimentos: list[dict]) -> list[Elemento]:
    """Concreto acima e abaixo de cada vão de esquadria (a planta de fôrma deixa o vão aberto na altura toda)."""
    from .estrutura import _extrudar as ex
    topo = {}
    for el in estrutura:
        if el.categoria == "parede" and el.prisma is not None:
            z0, z1 = el.prisma[1], el.prisma[2]
            a, b = topo.get(el.pavimento, (z0, z1))
            topo[el.pavimento] = (min(a, z0), max(b, z1))
    els = []
    for pl in plantas_arq:
        for pav in pl["pavimentos"]:
            if pav not in topo:
                continue
            z0, z1 = topo[pav]
            for k, e in enumerate(pl["esquadrias"]):
                if e.get("vao") is None:
                    continue
                pecas = []
                if e["peitoril"] > 0.01:
                    pecas.append(("Peitoril", z0, z0 + e["peitoril"]))
                zv = z0 + e["peitoril"] + e["altura"]
                if z1 - zv > 0.01:
                    pecas.append(("Verga", zv, z1))
                for nome, a, b in pecas:
                    v, f = ex(e["vao"], a, b)
                    els.append(Elemento(guid=f"EST-{pav}-{nome[:3].upper()}{k:02d}", classe="DWG+PDF",
                                        nome=f"{nome} {e['codigo']}", categoria="parede", verts=v, faces=f,
                                        pavimento=pav, props={"fonte": "vão da fôrma + altura da esquadria"},
                                        prisma=(e["vao"], a, b)))
    return els
