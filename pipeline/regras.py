"""Regras de compatibilização (código comum, sem IA).

Todas as regras trabalham em coordenadas IFC locais do bloco tipo (z para cima, metros)
e devolvem `Interferencia`s, que depois viram apontamentos numerados.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.spatial import cKDTree

from .ifc_leitor import Elemento

PASSO_AMOSTRA = 0.02  # m


@dataclass
class Interferencia:
    regra: str
    disciplinas: list[str]
    gravidade: str
    ponto: list[float]  # IFC local
    pavimento: str
    descricao: str
    sugestao: str
    elementos: list[str] = field(default_factory=list)
    valor: float | None = None


def _malha(el: Elemento):
    import trimesh
    if not hasattr(el, "_tm"):
        el._tm = trimesh.Trimesh(el.verts, el.faces, process=True)
    return el._tm


def _aabb(v: np.ndarray, folga=0.0):
    return v.min(axis=0) - folga, v.max(axis=0) + folga


def _sobrepoe(a, b) -> bool:
    return bool(np.all(a[0] <= b[1]) and np.all(b[0] <= a[1]))


def _rotulo(el: Elemento) -> str:
    r = el.nome or el.classe
    return r if "Ø" in r else f"{r} Ø{el.diametro_mm}"


def distancia_segmentos(a: np.ndarray, b: np.ndarray) -> tuple[float, np.ndarray]:
    """Menor distância entre dois segmentos 3D e o ponto médio entre os pontos mais próximos."""
    p1, q1, p2, q2 = a[0], a[1], b[0], b[1]
    d1, d2, r = q1 - p1, q2 - p2, p1 - p2
    aa, ee, ff = d1 @ d1, d2 @ d2, d2 @ r
    if aa < 1e-12 and ee < 1e-12:
        return float(np.linalg.norm(r)), (p1 + p2) / 2
    if aa < 1e-12:
        s, t = 0.0, np.clip(ff / ee, 0, 1)
    else:
        c = d1 @ r
        if ee < 1e-12:
            t, s = 0.0, np.clip(-c / aa, 0, 1)
        else:
            bb = d1 @ d2
            den = aa * ee - bb * bb
            s = np.clip((bb * ff - c * ee) / den, 0, 1) if den > 1e-12 else 0.0
            t = (bb * s + ff) / ee
            if t < 0:
                t, s = 0.0, np.clip(-c / aa, 0, 1)
            elif t > 1:
                t, s = 1.0, np.clip((bb - c) / aa, 0, 1)
    c1, c2 = p1 + d1 * s, p2 + d2 * t
    return float(np.linalg.norm(c1 - c2)), (c1 + c2) / 2


def amostrar(eixo: np.ndarray, passo=PASSO_AMOSTRA) -> np.ndarray:
    comp = float(np.linalg.norm(eixo[1] - eixo[0]))
    n = max(2, int(np.ceil(comp / passo)) + 1)
    t = np.linspace(0, 1, n)[:, None]
    return eixo[0] + (eixo[1] - eixo[0]) * t


def _trechos_dentro(dentro: np.ndarray) -> list[tuple[int, int]]:
    """Índices (início, fim) de cada trecho contínuo de amostras dentro do sólido."""
    trechos, ini = [], None
    for i, d in enumerate(dentro):
        if d and ini is None:
            ini = i
        elif not d and ini is not None:
            trechos.append((ini, i - 1))
            ini = None
    if ini is not None:
        trechos.append((ini, len(dentro) - 1))
    return trechos


def _verticalidade(eixo: np.ndarray) -> float:
    d = eixo[1] - eixo[0]
    n = np.linalg.norm(d)
    return abs(d[2]) / n if n > 0 else 0.0


def segmentos_x_solidos(segmentos: list[Elemento], solidos: list[Elemento], disciplina: str,
                        tipo_solido: str, embutido_min: float = 0.30) -> list[Interferencia]:
    """Tubos/eletrodutos contra paredes ou lajes de concreto.

    - atravessa o sólido (trecho curto, até a espessura) -> furo;
    - corre dentro do sólido por mais de `embutido_min` -> embutido no concreto.
    """
    res: list[Interferencia] = []
    caixas = [(_aabb(s.verts), s) for s in solidos]
    nome_sol = "parede de concreto" if tipo_solido == "parede" else "laje"
    for seg in segmentos:
        if seg.eixo is None or seg.nao_usar:
            continue
        cx_seg = _aabb(seg.eixo, folga=(seg.diametro_mm or 0) / 2000)
        pts = None
        for cx, sol in caixas:
            if not _sobrepoe(cx_seg, cx):
                continue
            if pts is None:
                pts = amostrar(seg.eixo)
            dentro = _malha(sol).contains(pts)
            if not dentro.any():
                continue
            for i0, i1 in _trechos_dentro(dentro):
                comp = (i1 - i0 + 1) * PASSO_AMOSTRA
                meio = pts[(i0 + i1) // 2]
                vert = _verticalidade(seg.eixo)
                d = seg.diametro_mm or 0
                ident = seg.nome or seg.classe
                if "Ø" not in ident:
                    ident += f" Ø{d}"
                termina_dentro = i0 == 0 or i1 == len(pts) - 1
                if (comp >= embutido_min or termina_dentro) and not (tipo_solido == "laje" and vert > 0.7):
                    res.append(Interferencia(
                        regra=f"embutido_{tipo_solido}", disciplinas=[disciplina, "Estrutura"],
                        gravidade="alta" if d >= 50 else "média", ponto=meio.tolist(), pavimento=seg.pavimento,
                        descricao=f"{ident} embutido na {nome_sol} por {comp:.2f} m"
                                  + (" (termina dentro do concreto)." if termina_dentro else "."),
                        sugestao=("Desviar a tubulação para shaft/forro ou confirmar com o projetista de estrutura "
                                  "se o embutimento é admissível (cobrimento e diâmetro máximo)."),
                        elementos=[seg.guid, sol.guid], valor=round(comp, 2)))
                else:
                    res.append(Interferencia(
                        regra=f"furo_{tipo_solido}", disciplinas=[disciplina, "Estrutura"],
                        gravidade="alta" if d >= 75 else ("média" if d >= 40 else "baixa"),
                        ponto=meio.tolist(), pavimento=seg.pavimento,
                        descricao=f"{ident} atravessa a {nome_sol}: furo/passagem necessária.",
                        sugestao=("Prever passagem (luva/caixa) no projeto de fôrmas e conferir reforço de tela "
                                  "ao redor do furo."),
                        elementos=[seg.guid, sol.guid], valor=float(d)))
    return res


def segmentos_x_segmentos(a: list[Elemento], b: list[Elemento], disc_a: str, disc_b: str,
                          folga: float = 0.02, regra="cruzamento") -> list[Interferencia]:
    """Colisão / folga insuficiente entre segmentos (ex.: elétrica × hidráulica).

    Pré-seleção por cKDTree de amostras dos eixos e distância exata segmento-segmento.
    """
    res: list[Interferencia] = []
    a = [s for s in a if s.eixo is not None and not s.nao_usar]
    b = [s for s in b if s.eixo is not None and not s.nao_usar]
    if not a or not b:
        return res
    passo = 0.25
    pts_b, dono_b = [], []
    for j, s in enumerate(b):
        p = amostrar(s.eixo, passo)
        pts_b.append(p)
        dono_b += [j] * len(p)
    arvore = cKDTree(np.vstack(pts_b))
    dono_b = np.array(dono_b)
    rmax_b = max((s.diametro_mm or 0) / 2000 for s in b)
    for i, s in enumerate(a):
        ra = (s.diametro_mm or 0) / 2000
        p = amostrar(s.eixo, passo)
        raio_busca = ra + rmax_b + folga + passo
        candidatos = set()
        for viz in arvore.query_ball_point(p, raio_busca):
            candidatos.update(int(dono_b[k]) for k in viz)
        for j in sorted(candidatos):
            o = b[j]
            if o is s:
                continue
            rb = (o.diametro_mm or 0) / 2000
            dist, meio = distancia_segmentos(s.eixo, o.eixo)
            livre = dist - ra - rb
            if livre < folga:
                colide = livre < 0
                res.append(Interferencia(
                    regra=regra, disciplinas=[disc_a, disc_b],
                    gravidade="alta" if colide else "média",
                    ponto=meio.tolist(), pavimento=s.pavimento,
                    descricao=(f"{_rotulo(s)} × {_rotulo(o)}: "
                               + ("colisão física." if colide else
                                  f"folga de {livre*1000:.0f} mm, abaixo de {folga*1000:.0f} mm.")),
                    sugestao="Desviar um dos traçados ou ajustar a cota mantendo a folga mínima.",
                    elementos=[s.guid, o.guid], valor=round(livre, 3)))
    return res


def cruzamentos_na_laje(eletrodutos: list[Elemento], lajes: list[Elemento]) -> list[Interferencia]:
    """Cruzamento de eletrodutos dentro da laje (sobreposição de camadas de tubos no concreto)."""
    dentro = []
    for e in eletrodutos:
        if e.eixo is None or _verticalidade(e.eixo) > 0.7:
            continue
        meio = e.eixo.mean(axis=0)
        for l in lajes:
            if _sobrepoe(_aabb(e.eixo), _aabb(l.verts)) and _malha(l).contains([meio])[0]:
                dentro.append(e)
                break
    res = segmentos_x_segmentos(dentro, dentro, "Elétrica", "Elétrica", folga=0.0, regra="cruzamento_laje")
    # remove pares simétricos e auto-cruzamentos
    unicos, vistos = [], set()
    for r in res:
        chave = tuple(sorted(r.elementos))
        if r.elementos[0] == r.elementos[1] or chave in vistos:
            continue
        vistos.add(chave)
        r.descricao = "Cruzamento de eletrodutos dentro da laje: " + r.descricao
        r.sugestao = "Reorganizar o encaminhamento para evitar sobreposição na espessura da laje."
        unicos.append(r)
    return unicos


def folga_prumadas(segmentos: list[Elemento], folga: float = 0.03) -> list[Interferencia]:
    vert = [s for s in segmentos if s.eixo is not None and _verticalidade(s.eixo) > 0.95 and not s.nao_usar]
    res = segmentos_x_segmentos(vert, vert, "Hidrossanitária", "Hidrossanitária", folga, "folga_prumadas")
    unicos, vistos = [], set()
    for r in res:
        chave = tuple(sorted(r.elementos))
        if r.elementos[0] == r.elementos[1] or chave in vistos:
            continue
        vistos.add(chave)
        r.descricao = "Prumadas próximas: " + r.descricao
        unicos.append(r)
    return unicos


def diferenca_cotas(itens: list[dict], tol: dict) -> list[Interferencia]:
    """Diferença entre cota de terraplanagem e de arquitetura (blocos e lazer).

    `itens` tem nome, E, N, cota_arquitetura, cota_terraplanagem. O ponto volta em (E, N, cota).
    """
    leve, media = tol.get("leve", 0.05), tol.get("media", 0.15)
    res = []
    for it in itens:
        ca, ct = it.get("cota_arquitetura"), it.get("cota_terraplanagem")
        if ca is None or ct is None:
            continue
        dif = round(ca - ct, 3)
        if abs(dif) <= 0.005:
            continue
        grav = "baixa" if abs(dif) <= leve else ("média" if abs(dif) <= media else "alta")
        res.append(Interferencia(
            regra="cota_terraplanagem", disciplinas=["Implantação", "Arquitetura"], gravidade=grav,
            ponto=[it["E"], it["N"], ca], pavimento="Térreo",
            descricao=(f"{it['nome']}: piso da arquitetura {ca:.2f} m e terraplanagem {ct:.2f} m "
                       f"(diferença {dif*100:+.0f} cm)."),
            sugestao="Compatibilizar a cota do platô (cota bruta = piso − 0,40) com o piso acabado da arquitetura.",
            valor=dif))
    return res


def vaos_x_esquadrias(vaos: list[dict], esquadrias: list[Elemento], tol: float = 0.03) -> list[Interferencia]:
    """Vãos da estrutura (centro, largura, altura) contra as esquadrias do IFC de arquitetura."""
    res = []
    if not esquadrias:
        return res
    centros = np.array([e.verts.mean(axis=0) for e in esquadrias])
    arv = cKDTree(centros)
    for v in vaos:
        d, i = arv.query(v["centro"])
        e = esquadrias[i]
        ext = e.verts.max(axis=0) - e.verts.min(axis=0)
        larg = float(max(ext[0], ext[1]))
        alt = float(ext[2])
        if d > 0.5:
            res.append(Interferencia("vao_sem_esquadria", ["Estrutura", "Arquitetura"], "média",
                                     list(v["centro"]), v.get("pavimento", ""),
                                     f"Vão {v['largura']:.2f}×{v['altura']:.2f} m na parede sem esquadria correspondente.",
                                     "Conferir com a arquitetura se o vão deve existir."))
        elif abs(larg - v["largura"]) > tol or abs(alt - v["altura"]) > tol:
            res.append(Interferencia("vao_diferente", ["Estrutura", "Arquitetura"], "alta",
                                     list(v["centro"]), v.get("pavimento", ""),
                                     (f"Vão da estrutura {v['largura']:.2f}×{v['altura']:.2f} m e esquadria "
                                      f"{larg:.2f}×{alt:.2f} m."),
                                     "Ajustar a fôrma do vão ou a esquadria (considerar folga de instalação).",
                                     [e.guid]))
    return res
