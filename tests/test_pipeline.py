import math

import numpy as np
import pytest

from pipeline import coordenadas as co
from pipeline import diametros as di
from pipeline import regras
from pipeline.ifc_leitor import Elemento

PAVS = [{"nome": "Térreo", "elevacao": 0.10}, {"nome": "2º Pav (Tipo)", "elevacao": 2.80},
        {"nome": "3º Pav", "elevacao": 5.50}, {"nome": "Cobertura", "elevacao": 32.50}]


def test_ifc_para_cena_e_volta():
    c = (-1.1229, 0.2713)
    p = np.array([[1.0, 2.0, 3.0]])
    cena = co.ifc_para_cena(p, c)
    assert np.allclose(cena, [[1.0 + 1.1229, 3.0, -(2.0 - 0.2713)]])
    assert np.allclose(co.cena_para_ifc(cena, c), p)


def test_matriz_column_major():
    m = np.eye(4)
    m[:3, 3] = [5, 6, 7]
    plano = m.T.reshape(-1)  # como o ifcopenshell entrega
    assert np.allclose(co.matriz_ifcopenshell(plano), m)


def test_local_para_utm_rotacao():
    torre = {"E": 1000.0, "N": 2000.0, "angulo": 90, "cota_arquitetura": 1160.0}
    p = co.local_para_utm(np.array([[1.0, 0.0, 2.8]]), (0.0, 0.0), torre)[0]
    assert p == pytest.approx([1000.0, 2001.0, 1162.8])


def test_pavimento_por_cota():
    assert co.pavimento_por_cota(0.5, PAVS) == "Térreo"
    assert co.pavimento_por_cota(2.75, PAVS) == "2º Pav (Tipo)"  # dentro da laje do piso
    assert co.pavimento_por_cota(4.0, PAVS) == "2º Pav (Tipo)"
    assert co.pavimento_por_cota(33, PAVS) == "Cobertura"


def test_diametros():
    area = math.pi / 4 * (0.100 * 3.28084) ** 2
    assert di.diametro_hidro(area) == 100
    assert di.diametro_eletrica(math.pi / 4 * 0.025 ** 2) == 25
    assert di.corrigir_pead(111) == 110


def _caixa(x0, y0, z0, x1, y1, z1, nome="sol"):
    import trimesh
    m = trimesh.creation.box(bounds=[[x0, y0, z0], [x1, y1, z1]])
    return Elemento(guid=nome, classe="IfcWall", nome=nome, categoria="parede",
                    verts=np.asarray(m.vertices), faces=np.asarray(m.faces))


def _tubo(p0, p1, d=25, nome="t"):
    e = Elemento(guid=nome, classe="IfcPipeSegment", nome=nome, categoria="tubo",
                 verts=np.array([p0, p1], float), faces=np.zeros((0, 3), int), diametro_mm=d)
    e.eixo = np.array([p0, p1], float)
    return e


def test_furo_e_embutido_em_parede():
    parede = _caixa(-0.05, -3, 0, 0.05, 3, 2.6, "parede")
    atravessa = _tubo([-1, 0, 1], [1, 0, 1], nome="atravessa")
    embutido = _tubo([0, -2, 0.1], [0, -2, 1.2], nome="embutido")
    longe = _tubo([2, 0, 1], [3, 0, 1], nome="longe")
    res = regras.segmentos_x_solidos([atravessa, embutido, longe], [parede], "Hidrossanitária", "parede")
    por = {r.elementos[0]: r.regra for r in res}
    assert por == {"atravessa": "furo_parede", "embutido": "embutido_parede"}


def test_nao_usar_e_ignorado():
    parede = _caixa(-0.05, -3, 0, 0.05, 3, 2.6)
    t = _tubo([-1, 0, 1], [1, 0, 1], nome="AF NãoUsar")
    assert regras.segmentos_x_solidos([t], [parede], "Hidrossanitária", "parede") == []


def test_distancia_segmentos_e_colisao():
    d, _ = regras.distancia_segmentos(np.array([[0, -1, 0], [0, 1, 0]], float), np.array([[-1, 0, 0.1], [1, 0, 0.1]], float))
    assert d == pytest.approx(0.1)
    a = _tubo([0, -1, 0], [0, 1, 0], 25, "ele")
    b = _tubo([-1, 0, 0.02], [1, 0, 0.02], 25, "hid")
    r = regras.segmentos_x_segmentos([a], [b], "Elétrica", "Hidrossanitária", 0.02)
    assert len(r) == 1 and r[0].gravidade == "alta"
    c = _tubo([-1, 0, 0.5], [1, 0, 0.5], 25, "longe")
    assert regras.segmentos_x_segmentos([a], [c], "Elétrica", "Hidrossanitária", 0.02) == []


def test_diferenca_cotas():
    itens = [{"nome": "Bloco 01", "E": 0, "N": 0, "cota_arquitetura": 1160.6, "cota_terraplanagem": 1160.6},
             {"nome": "Bloco 02", "E": 0, "N": 0, "cota_arquitetura": 1161.0, "cota_terraplanagem": 1160.75}]
    r = regras.diferenca_cotas(itens, {"leve": 0.05, "media": 0.15})
    assert len(r) == 1 and r[0].gravidade == "alta" and "+25 cm" in r[0].descricao


def test_local_para_utm_insercao_na_origem_do_ifc():
    # QD24: o bloco do DWG de implantação é inserido na origem do IFC; cota = piso do térreo
    torre = {"E": 1000.0, "N": 2000.0, "angulo": 90, "cota_arquitetura": 1165.2,
             "referencia": "origem_ifc", "z_piso_local": 0.10}
    p = co.local_para_utm(np.array([[1.0, 0.0, 0.10]]), (-1.1229, 0.2713), torre)[0]
    assert p == pytest.approx([1000.0, 2001.0, 1165.2])


def test_paredes_por_pares_e_borda_da_regiao():
    from pipeline.paredes_dwg import planta_paredes
    # parede de 11 cm (em cm, como na fôrma) com a face externa exatamente na borda da região
    ents = [{"tipo": "linha", "pts": [(0, 0), (303, 0)]}, {"tipo": "linha", "pts": [(11, 11), (303, 11)]}]
    planta, esps = planta_paredes(ents, 0.01, [0, 0, 303, 11])
    assert planta is not None and planta.area == pytest.approx(2.92 * 0.11, rel=0.02)
    assert esps[0] == pytest.approx(0.11)


def test_vao_da_esquadria_na_parede():
    from shapely.geometry import box
    from shapely.ops import unary_union
    from pipeline.arquitetura_pdf import _vao_da_esquadria
    # parede horizontal com vão de 87 cm e uma parede vertical perto (ambiente estreito não pode virar vão)
    paredes = unary_union([box(0, 0, 2.0, 0.11), box(2.87, 0, 5.0, 0.11), box(0, 0, 0.11, 3), box(1.2, 0, 1.31, 3)])
    g, larg, d = _vao_da_esquadria(paredes, (2.4, -0.3), 0.80)
    assert larg == pytest.approx(0.87, abs=0.01)
    assert g.bounds[0] == pytest.approx(2.0, abs=0.01)


def test_comparar_concreto_com_tabela():
    from pipeline.quantitativos import comparar_concreto
    from pipeline.estrutura import _extrudar
    from shapely.geometry import box
    v, f = _extrudar(box(0, 0, 10, 1), 0, 2)  # 20 m³
    par = Elemento(guid="p", classe="DWG", nome="p", categoria="parede", verts=v, faces=f, pavimento="Térreo")
    linhas = comparar_concreto([par], {"itens": [{"item": "Térreo", "m3": 25.0, "paredes": "Térreo"},
                                                   {"item": "Torre", "m3": 20.0, "paredes": "*"}]}, PAVS)
    assert linhas[1]["por_torre"] == pytest.approx(20.0) and "+0%" in linhas[1]["item"]
    assert linhas[0]["por_torre"] == pytest.approx(20.0)
    assert "-20%" in linhas[0]["item"]


def test_tubo_chegando_na_face_nao_e_embutido():
    parede = _caixa(-0.05, -3, 0, 0.05, 3, 2.6, "parede")
    encosta = _tubo([-1, 0, 1], [0.02, 0, 1], nome="encosta")  # entra 7 cm e termina na parede
    entra = _tubo([-1, 1, 1], [0.0, 1, 1], nome="entra")       # 5 cm
    res = regras.segmentos_x_solidos([encosta, entra], [parede], "Hidrossanitária", "parede")
    assert res == []


def _itf(regra, ponto, tipos=("AF Ø25", "parede"), grav="média", disc=("Hidrossanitária", "Estrutura"), el="x"):
    return regras.Interferencia(regra=regra, disciplinas=list(disc), gravidade=grav, ponto=list(ponto),
                                pavimento="", descricao="d.", sugestao="s", elementos=[el], tipos=list(tipos))


def test_agrupar_por_distancia_e_par_em_qualquer_ordem():
    itens = [
        _itf("cruzamento", [0, 0, 3.0], tipos=["AF Ø25", "ELE Ø25"], disc=("Elétrica", "Hidrossanitária"), el="a"),
        _itf("cruzamento", [0.3, 0, 5.7], tipos=["ELE Ø25", "AF Ø25"], disc=("Hidrossanitária", "Elétrica"), el="b"),
        _itf("cruzamento", [0.7, 0, 0.5], tipos=["AF Ø25", "ELE Ø25"], disc=("Elétrica", "Hidrossanitária"), el="c"),  # encadeia
        _itf("cruzamento", [3.0, 0, 3.0], tipos=["AF Ø25", "ELE Ø25"], disc=("Elétrica", "Hidrossanitária"), el="d"),  # longe
        _itf("cruzamento", [0, 0, 3.0], tipos=["AF Ø50", "ELE Ø25"], disc=("Elétrica", "Hidrossanitária"), el="e"),  # outro tipo
    ]
    res = regras.agrupar_repetidos(itens, PAVS)
    assert len(res) == 3
    g = next(r for r in res if "a" in r.elementos)
    assert set(g.elementos) == {"a", "b", "c"} and "Repete em 3 pavimentos" in g.descricao and g.pavimento == "Térreo"


def test_enterrado_vira_baixa_menos_furacao():
    itens = [_itf("cruzamento", [0, 0, -0.5], grav="alta", el="a"),
             _itf("furo_laje", [5, 0, -0.5], grav="alta", el="b")]
    res = {r.elementos[0]: r for r in regras.agrupar_repetidos(itens, PAVS)}
    assert res["a"].gravidade == "baixa" and "enterrado" in res["a"].pavimento
    assert res["b"].gravidade == "alta"


def test_gravidade_cruzamento_na_laje():
    laje = _caixa(-3, -3, 2.70, 3, 3, 2.80, "laje")
    a = _tubo([-2, 0, 2.75], [2, 0, 2.75], d=25, nome="a")
    b = _tubo([0, -2, 2.75], [0, 2, 2.75], d=25, nome="b")
    c = _tubo([1, -2, 2.75], [1, 2, 2.75], d=50, nome="c")
    d = _tubo([-1, -2, 2.75], [-1, 2, 2.75], d=80, nome="d")
    res = regras.cruzamentos_na_laje([a, b, c, d], [laje], espessura=0.10, cobrimento=0.015)
    grav = {tuple(sorted(r.elementos[:2])): r.gravidade for r in res}
    assert grav[("a", "b")] == "baixa"   # 50 mm <= 70 mm
    assert grav[("a", "c")] == "média"   # 75 mm: cabe na laje, sem cobrimento
    assert grav[("a", "d")] == "alta"    # 105 mm: passa da espessura


def test_apontamento_mantem_id_quando_guid_muda_e_nao_detectado():
    from pipeline import apontamentos as ap
    centro = (0.0, 0.0)
    v1 = [_itf("cruzamento", [1, 1, 3], tipos=["AF Ø25", "ELE Ø25"], el="guid-velho"),
          _itf("furo_laje", [4, 4, 2.75], tipos=["ESG Ø100", "laje"], el="f1")]
    a1 = ap.montar(v1, centro, None, [], pavimentos=PAVS)
    assert {a["id"]: a["tipo"] for a in a1} == {"A001": "conflito", "A002": "passagem"}
    a1[0]["situacao"], a1[0]["observacao"] = "em análise", "com o projetista"
    # reexportação: GUID novo, ponto 20 cm ao lado; o furo sumiu
    v2 = [_itf("cruzamento", [1.2, 1, 3], tipos=["ELE Ø25", "AF Ø25"], el="guid-novo")]
    a2 = {a["id"]: a for a in ap.montar(v2, centro, None, a1, pavimentos=PAVS)}
    assert set(a2) == {"A001", "A002"}
    assert a2["A001"]["situacao"] == "em análise" and a2["A001"]["elementos"] == ["guid-novo"]
    assert a2["A002"]["situacao"] == ap.NAO_DETECTADO
    # voltou a aparecer: reabre com o mesmo número
    a3 = {a["id"]: a for a in ap.montar(v1, centro, None, list(a2.values()), pavimentos=PAVS)}
    assert a3["A002"]["situacao"] == "aberto" and "Detectado de novo" in a3["A002"]["observacao"]
    assert len(a3) == 2


def test_armacao_vista_encaixa_na_parede_pelas_aberturas():
    from shapely.geometry import box
    from pipeline import armacao as A
    # parede de 6 m em y=0 (10 cm), com um vão de 1 m entre x=2 e x=3
    paredes = box(0, -0.05, 2, 0.05).union(box(3, -0.05, 6, 0.05))
    v = A.VistaParede(numero=1, vezes=1, comprimento=6.0, altura=2.7, aberturas=[(2.0, 0.0, 3.0, 2.1)],
                      telas=[(0, 0, 2.45, 3.0, "Q113")], barras=[((1.8, 2.2), (3.2, 2.2), 8.0)])
    # etiqueta abaixo da parede com a seta para cima: quem olha está em y<0 e a direita dele é +x
    origem, dir_u, normal, sc = A.posicionar(v, paredes, np.array([4.0, -0.4]), seta=np.array([0.0, 1.0]))
    assert sc > 0.99
    assert np.allclose(dir_u, [1, 0]) and abs(origem[0]) < 0.02 and abs(origem[1]) < 0.02
    assert np.allclose(normal, [0, -1])


def test_malha_tela_recorta_abertura():
    from pipeline import armacao as A
    fios = A._malha_tela(0, 0, 1.0, 1.0, 0.10, [(0.3, 0.3, 0.7, 0.7)])
    assert len(fios) > 20
    for a, b in fios:
        m = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
        assert not (0.31 < m[0] < 0.69 and 0.31 < m[1] < 0.69)


def test_grade_da_tela_de_laje():
    from pipeline import armacao as A
    g = A._grade(0, 0, 1.0, 0.5, 0.10)
    assert len(g) == 10 + 5
