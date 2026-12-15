"""Regras de compatibilização (código comum, sem IA).

Todas as regras trabalham em coordenadas IFC locais do bloco tipo (z para cima, metros)
e devolvem `Interferencia`s, que depois viram apontamentos numerados.
"""
from __future__ import annotations

import re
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
    tipos: list[str] = field(default_factory=list)  # tipos dos elementos (chave estável, sem GUID)
    familias: list[str] = field(default_factory=list)  # sistema/família dos elementos, sem diâmetro (tubo + conexão)
    juntados: list[dict] = field(default_factory=list)  # detecções do mesmo ponto absorvidas (regra, tipos, ponto)


REGRAS_PASSAGEM = {"furo_laje", "furo_parede"}  # lista de furação: informativo, não conflito


def assinatura(el: Elemento) -> str:
    """Tipo + diâmetro, sem GUID nem pavimento: sobrevive a reexportar o IFC."""
    base = el.tipo or el.classe
    return f"{base} Ø{el.diametro_mm}" if el.diametro_mm else base


def familia(el: Elemento) -> str:
    """Sistema ou família do elemento, sem diâmetro nem fabricante: tubo, conexão e redução da mesma rede
    (ex.: esgoto Ø100 e Ø50, GASPEX e MAYGAS do gás) ficam na mesma família."""
    from .ifc_leitor import classificar_eletrica
    return el.sistema or classificar_eletrica(el) or el.categoria


def _malha(el: Elemento):
    import trimesh
    if not hasattr(el, "_tm"):
        el._tm = trimesh.Trimesh(el.verts, el.faces, process=True)
    return el._tm


def contem(sol: Elemento, pts: np.ndarray) -> np.ndarray:
    """Pontos dentro do sólido: teste 2D + faixa de z para prismas, malha (trimesh) para o resto."""
    if sol.prisma is not None:
        from shapely import contains_xy
        poly, z0, z1 = sol.prisma
        dentro_z = (pts[:, 2] > z0) & (pts[:, 2] < z1)
        res = np.zeros(len(pts), bool)
        if dentro_z.any():
            res[dentro_z] = contains_xy(poly, pts[dentro_z, 0], pts[dentro_z, 1])
        return res
    return _malha(sol).contains(pts)


def _aabb(v: np.ndarray, folga=0.0):
    return v.min(axis=0) - folga, v.max(axis=0) + folga


def _sobrepoe(a, b) -> bool:
    return bool(np.all(a[0] <= b[1]) and np.all(b[0] <= a[1]))


def _rotulo(el: Elemento) -> str:
    r = el.nome or el.classe
    if r.count(":") >= 2 and el.tipo:  # Revit: "Família:Tipo:id" -> tipo
        r = el.tipo
    return r if "Ø" in r else f"{r} Ø{el.diametro_mm}"


def distancia_segmentos(a: np.ndarray, b: np.ndarray, com_parametros: bool = False):
    """Menor distância entre dois segmentos 3D e o ponto médio entre os pontos mais próximos.

    Com `com_parametros`, devolve também s e t (0..1) dos pontos mais próximos em a e b.
    """
    p1, q1, p2, q2 = a[0], a[1], b[0], b[1]
    d1, d2, r = q1 - p1, q2 - p2, p1 - p2
    aa, ee, ff = d1 @ d1, d2 @ d2, d2 @ r
    if aa < 1e-12 and ee < 1e-12:
        return (float(np.linalg.norm(r)), (p1 + p2) / 2) + ((0.0, 0.0) if com_parametros else ())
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
    if com_parametros:
        return float(np.linalg.norm(c1 - c2)), (c1 + c2) / 2, float(s), float(t)
    return float(np.linalg.norm(c1 - c2)), (c1 + c2) / 2


def _na_ponta(eixo: np.ndarray, u: float, tol: float = 0.06) -> bool:
    comp = float(np.linalg.norm(eixo[1] - eixo[0]))
    return min(u, 1 - u) * comp <= tol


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
                        tipo_solido: str, embutido_min: float = 0.30, encosto_max: float = 0.12) -> list[Interferencia]:
    """Tubos/eletrodutos contra paredes ou lajes de concreto.

    - atravessa o sólido (trecho curto, até a espessura) -> furo;
    - corre dentro do sólido por mais de `embutido_min` -> embutido no concreto;
    - termina dentro do concreto por até `encosto_max` -> tubo chegando na face (registro, ponto de
      utilização): não é apontamento.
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
            dentro = contem(sol, pts)
            if not dentro.any():
                continue
            for i0, i1 in _trechos_dentro(dentro):
                comp = (i1 - i0 + 1) * PASSO_AMOSTRA
                meio = pts[(i0 + i1) // 2]
                vert = _verticalidade(seg.eixo)
                d = seg.diametro_mm or 0
                ident = _rotulo(seg)
                termina_dentro = i0 == 0 or i1 == len(pts) - 1
                if termina_dentro and comp <= encosto_max and tipo_solido == "parede":
                    continue
                if (comp >= embutido_min or termina_dentro) and not (tipo_solido == "laje" and vert > 0.7):
                    res.append(Interferencia(
                        regra=f"embutido_{tipo_solido}", disciplinas=[disciplina, "Estrutura"],
                        gravidade="alta" if d >= 50 else "média", ponto=meio.tolist(), pavimento=seg.pavimento,
                        descricao=f"{ident} embutido na {nome_sol} por {comp:.2f} m"
                                  + (" (termina dentro do concreto)." if termina_dentro else "."),
                        sugestao=("Desviar a tubulação para shaft/forro ou confirmar com o projetista de estrutura "
                                  "se o embutimento é admissível (cobrimento e diâmetro máximo)."),
                        elementos=[seg.guid, sol.guid], valor=round(comp, 2),
                        tipos=[assinatura(seg), tipo_solido], familias=[familia(seg), tipo_solido]))
                else:
                    res.append(Interferencia(
                        regra=f"furo_{tipo_solido}", disciplinas=[disciplina, "Estrutura"],
                        gravidade="alta" if d >= 75 else ("média" if d >= 40 else "baixa"),
                        ponto=meio.tolist(), pavimento=seg.pavimento,
                        descricao=f"{ident} atravessa a {nome_sol}: furo/passagem necessária.",
                        sugestao=("Prever passagem (luva/caixa) no projeto de fôrmas e conferir reforço de tela "
                                  "ao redor do furo."),
                        elementos=[seg.guid, sol.guid], valor=float(d),
                        tipos=[assinatura(seg), tipo_solido], familias=[familia(seg), tipo_solido]))
    return res


def segmentos_x_segmentos(a: list[Elemento], b: list[Elemento], disc_a: str, disc_b: str,
                          folga: float = 0.02, regra="cruzamento", ignorar_conectados: bool = False) -> list[Interferencia]:
    """Colisão / folga insuficiente entre segmentos (ex.: elétrica × hidráulica).

    Pré-seleção por cKDTree de amostras dos eixos e distância exata segmento-segmento.
    `ignorar_conectados` (mesma disciplina): trechos que se tocam pela ponta de um deles são
    ligações da mesma rede (luva, tê, curva), não interferência.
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
            dist, meio, us, uo = distancia_segmentos(s.eixo, o.eixo, True)
            livre = dist - ra - rb
            if livre < folga and ignorar_conectados and (_na_ponta(s.eixo, us) or _na_ponta(o.eixo, uo)):
                continue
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
                    elementos=[s.guid, o.guid], valor=round(livre, 3),
                    tipos=sorted([assinatura(s), assinatura(o)]), familias=sorted([familia(s), familia(o)])))
    return res


def cruzamentos_na_laje(eletrodutos: list[Elemento], lajes: list[Elemento], espessura: float = 0.10,
                        cobrimento: float = 0.015) -> list[Interferencia]:
    """Cruzamento de eletrodutos dentro da laje (sobreposição de camadas de tubos no concreto).

    Gravidade pela altura dos dois tubos sobrepostos: cabe com cobrimento nas duas faces -> baixa;
    cabe na espessura sem o cobrimento -> média; passa da espessura -> alta.
    """
    diam = {e.guid: (e.diametro_mm or 0) / 1000 for e in eletrodutos}
    dentro = []
    for e in eletrodutos:
        if e.eixo is None or _verticalidade(e.eixo) > 0.7:
            continue
        meio = e.eixo.mean(axis=0)
        for l in lajes:
            if _sobrepoe(_aabb(e.eixo), _aabb(l.verts)) and contem(l, np.array([meio]))[0]:
                dentro.append(e)
                break
    res = segmentos_x_segmentos(dentro, dentro, "Elétrica", "Elétrica", folga=0.0, regra="cruzamento_laje",
                                ignorar_conectados=True)
    # remove pares simétricos e auto-cruzamentos
    unicos, vistos = [], set()
    for r in res:
        chave = tuple(sorted(r.elementos))
        if r.elementos[0] == r.elementos[1] or chave in vistos:
            continue
        vistos.add(chave)
        soma = sum(diam.get(g, 0) for g in r.elementos[:2])
        livre = espessura - 2 * cobrimento
        r.gravidade = "baixa" if soma <= livre else ("média" if soma <= espessura else "alta")
        r.descricao = (f"Cruzamento de eletrodutos dentro da laje: {r.descricao.split(':')[0]}: "
                       f"{soma*1000:.0f} mm sobrepostos numa laje de {espessura*100:.0f} cm "
                       f"(cabem {livre*1000:.0f} mm com cobrimento de {cobrimento*1000:.0f} mm).")
        r.sugestao = "Reorganizar o encaminhamento para evitar sobreposição na espessura da laje."
        unicos.append(r)
    return unicos


def folga_prumadas(segmentos: list[Elemento], folga: float = 0.03) -> list[Interferencia]:
    vert = [s for s in segmentos if s.eixo is not None and _verticalidade(s.eixo) > 0.95 and not s.nao_usar]
    res = segmentos_x_segmentos(vert, vert, "Hidrossanitária", "Hidrossanitária", folga, "folga_prumadas",
                                ignorar_conectados=True)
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


def agrupar_repetidos(itens: list[Interferencia], pavimentos: list[dict], raio: float = 0.5) -> list[Interferencia]:
    """Junta a mesma interferência repetida em vários pavimentos (pavimento tipo), ao longo de uma
    prumada ou em pontos vizinhos.

    Mesmo grupo: mesma regra, mesmas disciplinas, mesmos tipos de elemento (par em qualquer ordem) e
    distância em planta até `raio` de algum outro item do grupo. Fica o registro do pavimento mais
    baixo, com a lista de pavimentos na descrição e os elementos de todos (até 40).

    Antes de agrupar: pavimento pela cota do ponto, e o que está abaixo do piso do térreo (redes
    enterradas) vira gravidade baixa, porque se resolve na execução.
    """
    from .coordenadas import indice_pavimento, pavimento_por_cota
    if pavimentos:
        piso = pavimentos[0]["elevacao"]
        for it in itens:
            if it.regra == "cota_terraplanagem":
                continue
            it.pavimento = pavimento_por_cota(it.ponto[2], pavimentos)
            if it.ponto[2] < piso - 0.15 and it.regra not in REGRAS_PASSAGEM:
                it.gravidade = "baixa"
                it.pavimento = f"{pavimentos[0]['nome']} (enterrado)"
                it.descricao += " Trecho enterrado, abaixo do piso do térreo: resolver na execução."
    ordem_grav = {"baixa": 0, "média": 1, "alta": 2, "crítica": 3}
    saida = [it for it in itens if it.regra == "cota_terraplanagem"]
    familias: dict = {}
    for it in itens:
        if it.regra != "cota_terraplanagem":
            familias.setdefault((it.regra, tuple(sorted(it.disciplinas)), tuple(sorted(it.tipos))), []).append(it)
    for lista in familias.values():
        xy = np.array([[i.ponto[0], i.ponto[1]] for i in lista])
        pai = list(range(len(lista)))

        def raiz(k):
            while pai[k] != k:
                pai[k] = pai[pai[k]]
                k = pai[k]
            return k
        for a, b in cKDTree(xy).query_pairs(raio):
            pai[raiz(a)] = raiz(b)
        grupos: dict = {}
        for k in range(len(lista)):
            grupos.setdefault(raiz(k), []).append(lista[k])
        for g in grupos.values():
            def ordem(i):
                idx = indice_pavimento(i.pavimento, pavimentos) if pavimentos else 0
                return (idx if idx >= 0 else -1, i.ponto[2])
            g.sort(key=ordem)
            base = g[0]
            if len(g) > 1:
                pavs = []
                for i in g:
                    if i.pavimento not in pavs:
                        pavs.append(i.pavimento)
                elems = []
                for i in g:
                    elems += [e for e in i.elementos if e not in elems]
                base.gravidade = max((i.gravidade for i in g), key=lambda x: ordem_grav.get(x, 0))
                base.elementos = elems[:40]
                if len(pavs) > 1:
                    base.descricao += f" Repete em {len(pavs)} pavimentos ({_faixa(pavs)})."
                else:
                    base.descricao += f" ({len(g)} ocorrências próximas.)"
            saida.append(base)
    return juntar_mesmo_ponto(saida)


_ORDEM_GRAV = {"baixa": 0, "média": 1, "alta": 2, "crítica": 3}


def _maior_diametro(it: Interferencia) -> float:
    ds = [float(m) for t in it.tipos for m in re.findall(r"Ø(\d+)", t)]
    return max(ds) if ds else 0.0


REGRAS_POR_FURO = REGRAS_PASSAGEM | {"furo_x_barra", "furo_sem_reforco"}


def juntar_mesmo_ponto(itens: list[Interferencia], raio: float = 0.30, raio_furo: float = 0.06) -> list[Interferencia]:
    """Segunda passada: junta apontamentos da mesma regra e da mesma família de elementos (sem o diâmetro)
    a até `raio` em 3D. É o tubo e a sua conexão ou redução no mesmo ponto (esgoto Ø100 e Ø50 no mesmo furo,
    tubo GASPEX e conexão MAYGAS), que a primeira passada separa porque os tipos são diferentes.

    Nas regras de furo o raio é `raio_furo`: tubos diferentes a poucos centímetros pedem furos
    separados, então só junta o que cai no mesmo furo.

    Fica o de maior gravidade (depois, o de maior diâmetro); os outros vão para `juntados`.
    """
    fora = [i for i in itens if not i.familias]
    por_fam: dict = {}
    for i in itens:
        if i.familias:
            por_fam.setdefault((i.regra, tuple(sorted(i.disciplinas)), tuple(sorted(i.familias))), []).append(i)
    saida = list(fora)
    for lista in por_fam.values():
        if len(lista) == 1:
            saida += lista
            continue
        pts = np.array([i.ponto for i in lista])
        pai = list(range(len(lista)))

        def raiz(k):
            while pai[k] != k:
                pai[k] = pai[pai[k]]
                k = pai[k]
            return k
        for a, b in cKDTree(pts).query_pairs(raio_furo if lista[0].regra in REGRAS_POR_FURO else raio):
            pai[raiz(a)] = raiz(b)
        grupos: dict = {}
        for k in range(len(lista)):
            grupos.setdefault(raiz(k), []).append(lista[k])
        for g in grupos.values():
            g.sort(key=lambda i: (-_ORDEM_GRAV.get(i.gravidade, 0), -_maior_diametro(i)))
            base = g[0]
            outros = [i for i in g[1:] if i.tipos != base.tipos]
            iguais = [i for i in g[1:] if i.tipos == base.tipos]
            for i in g[1:]:
                base.juntados.append({"regra": i.regra, "disciplinas": i.disciplinas, "tipos": i.tipos,
                                      "ponto": i.ponto})
                base.elementos += [e for e in i.elementos if e not in base.elementos]
            base.elementos = base.elementos[:40]
            nomes = []
            for i in outros:
                for t in i.tipos:
                    if t not in base.tipos and t not in nomes:
                        nomes.append(t)
            if nomes:
                base.descricao += " No mesmo ponto também: " + ", ".join(nomes) + "."
            elif iguais:
                base.descricao += f" ({len(iguais) + 1} detecções no mesmo ponto.)"
            saida.append(base)
    return saida


def _faixa(pavs: list[str]) -> str:
    return pavs[0] if len(pavs) == 1 else (", ".join(pavs) if len(pavs) <= 3 else f"{pavs[0]} a {pavs[-1]}")


def _amostras_segmentos(segs: list, passo: float) -> tuple[np.ndarray, np.ndarray]:
    """Pontos ao longo de segmentos ((p0, p1, ...)) a cada `passo` e o índice do segmento de cada ponto."""
    pts, dono = [], []
    for k, s in enumerate(segs):
        a, b = np.asarray(s[0], float), np.asarray(s[1], float)
        n = max(2, int(np.ceil(np.linalg.norm(b - a) / passo)) + 1)
        t = np.linspace(0, 1, n)[:, None]
        pts.append(a + (b - a) * t)
        dono += [k] * n
    if not pts:
        return np.zeros((0, 3)), np.zeros(0, int)
    return np.vstack(pts), np.array(dono)


def passagens_x_armacao(furos: list[Interferencia], segmentos: dict, barras: list, telas: list,
                        tipo_solido: str, diametro_min_mm: float, raio_reforco: float = 0.30) -> list[Interferencia]:
    """Passagens (furos) contra a armação das pranchas.

    - `furo_x_barra`: o tubo atravessa uma barra de reforço desenhada (colisão com a barra): conflito, alta;
    - `furo_sem_reforco`: furo de diâmetro >= `diametro_min_mm` sem nenhuma barra de reforço a até
      `raio_reforco`, onde a armação foi posicionada (há tela por perto). Critério a confirmar com o
      projetista de estrutura.

    `furos`: interferências furo_parede/furo_laje (antes de agrupar); `segmentos`: GUID -> Elemento do tubo;
    `barras`: [(p0, p1, diam_mm)] e `telas`: [(p0, p1)] em coordenadas IFC locais.
    """
    res: list[Interferencia] = []
    if not furos or not telas:
        return res
    pts_t, _ = _amostras_segmentos(telas, 0.20)
    arv_tela = cKDTree(pts_t)
    if barras:
        pts_b, dono_b = _amostras_segmentos(barras, 0.10)
        arv_b = cKDTree(pts_b)
    nome_sol = "parede" if tipo_solido == "parede" else "laje"
    for f in furos:
        p = np.asarray(f.ponto, float)
        if not arv_tela.query_ball_point(p, 0.20):
            continue  # armação desta parede/laje não posicionada: sem como conferir
        seg = segmentos.get(f.elementos[0]) if f.elementos else None
        d_tubo = (seg.diametro_mm or 0) if seg is not None else float(f.valor or 0)
        r_tubo = d_tubo / 2000
        perto = sorted({int(dono_b[k]) for k in arv_b.query_ball_point(p, raio_reforco + r_tubo)}) if barras else []
        # colisão do tubo com barra: distância entre o eixo do tubo (trecho de 0,6 m em torno do furo) e a barra
        colisao = None
        if seg is not None and seg.eixo is not None and perto:
            eixo = seg.eixo
            u = eixo[1] - eixo[0]
            comp = float(np.linalg.norm(u)) or 1.0
            u = u / comp
            t = float(np.clip((p - eixo[0]) @ u, 0, comp))
            trecho = np.array([eixo[0] + u * max(0.0, t - 0.3), eixo[0] + u * min(comp, t + 0.3)])
            for k in perto:
                b = barras[k]
                dist, meio = distancia_segmentos(trecho, np.array([b[0], b[1]], float))
                livre = dist - r_tubo - b[2] / 2000
                if livre < 0 and (colisao is None or livre < colisao[0]):
                    colisao = (livre, meio, b[2])
        ident = _rotulo(seg) if seg is not None else f.descricao.split(" atravessa")[0]
        tipos = [f.tipos[0] if f.tipos else ident, f"armação {nome_sol}"]
        familias = [f.familias[0] if f.familias else "", f"armação {nome_sol}"]
        if colisao is not None:
            livre, meio, db = colisao
            res.append(Interferencia(
                regra="furo_x_barra", disciplinas=[f.disciplinas[0], "Estrutura"], gravidade="alta",
                ponto=np.asarray(meio).tolist(), pavimento=f.pavimento,
                descricao=(f"{ident} atravessa a {nome_sol} sobre uma barra de reforço Ø{db:g} da prancha de armação "
                           f"(sobreposição de {-livre * 1000:.0f} mm)."),
                sugestao=("Deslocar o furo para fora da barra ou pedir ao projetista de estrutura o reposicionamento "
                          "da barra (manter o reforço em volta da passagem)."),
                elementos=list(f.elementos), valor=round(livre, 3), tipos=tipos, familias=familias))
        elif d_tubo >= diametro_min_mm and not perto:
            res.append(Interferencia(
                regra="furo_sem_reforco", disciplinas=[f.disciplinas[0], "Estrutura"], gravidade="média",
                ponto=p.tolist(), pavimento=f.pavimento,
                descricao=(f"Furo para {ident} na {nome_sol} sem barra de reforço desenhada a até "
                           f"{raio_reforco * 100:.0f} cm na prancha de armação (só a tela)."),
                sugestao=(f"Confirmar com o projetista de estrutura se furos a partir de Ø{diametro_min_mm:g} precisam "
                          "de reforço (NBR 16055) e incluir o detalhe na prancha."),
                elementos=list(f.elementos), valor=float(d_tubo), tipos=tipos, familias=familias))
    return res
