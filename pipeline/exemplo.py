"""Gera IFCs de EXEMPLO (bloco tipo simplificado) para rodar o pipeline sem os arquivos reais.

Bloco 20 × 12 m, paredes de concreto de 10 cm, lajes de 10 cm, 12 pavimentos + cobertura,
com prumada de esgoto, ramais de água, eletrodutos na laje e na parede, quadro e tomadas.
As interferências são propositais para exercitar as regras.

Uso: python -m pipeline.exemplo projetos/qd24/entrada
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np

LARG, PROF, ESP = 20.0, 12.0, 0.10
CX, CY = -1.1229, 0.2713  # centro local do bloco (mesmo do config)


def _novo(nome_projeto: str):
    import ifcopenshell
    import ifcopenshell.api as api
    f = ifcopenshell.file(schema="IFC4")
    proj = api.run("root.create_entity", f, ifc_class="IfcProject", name=nome_projeto)
    comp = api.run("unit.add_si_unit", f, unit_type="LENGTHUNIT")
    area = api.run("unit.add_si_unit", f, unit_type="AREAUNIT")
    vol = api.run("unit.add_si_unit", f, unit_type="VOLUMEUNIT")
    api.run("unit.assign_unit", f, units=[comp, area, vol])
    ctx = api.run("context.add_context", f, context_type="Model")
    corpo = api.run("context.add_context", f, context_type="Model", context_identifier="Body",
                    target_view="MODEL_VIEW", parent=ctx)
    site = api.run("root.create_entity", f, ifc_class="IfcSite", name="QD24")
    edif = api.run("root.create_entity", f, ifc_class="IfcBuilding", name="Bloco tipo")
    api.run("aggregate.assign_object", f, relating_object=proj, products=[site])
    api.run("aggregate.assign_object", f, relating_object=site, products=[edif])
    return f, corpo, edif


def _pav(f, edif, nome, elev):
    import ifcopenshell.api as api
    p = api.run("root.create_entity", f, ifc_class="IfcBuildingStorey", name=nome)
    p.Elevation = elev
    api.run("aggregate.assign_object", f, relating_object=edif, products=[p])
    return p


def _matriz(x, y, z, ang=0.0):
    m = np.eye(4)
    c, s = math.cos(ang), math.sin(ang)
    m[:3, :3] = [[c, -s, 0], [s, c, 0], [0, 0, 1]]
    m[:3, 3] = [x, y, z]
    return m


_contador = {"n": 0}


def _guid_fixo(texto: str) -> str:
    """GlobalId determinístico: o exemplo regenerado mantém os mesmos apontamentos."""
    import uuid

    import ifcopenshell.guid
    _contador["n"] += 1
    return ifcopenshell.guid.compress(uuid.uuid5(uuid.NAMESPACE_URL, f"{texto}#{_contador['n']}").hex)


def _produto(f, classe, nome, rep, matriz, pav, psets=None, tipo_predef=None):
    import ifcopenshell.api as api
    el = api.run("root.create_entity", f, ifc_class=classe, name=nome)
    el.GlobalId = _guid_fixo(f"{classe}|{nome}")
    if tipo_predef:
        el.PredefinedType = tipo_predef
    api.run("geometry.assign_representation", f, product=el, representation=rep)
    api.run("geometry.edit_object_placement", f, product=el, matrix=matriz, is_si=True)
    api.run("spatial.assign_container", f, relating_structure=pav, products=[el])
    for nome_ps, props in (psets or {}).items():
        ps = api.run("pset.add_pset", f, product=el, name=nome_ps)
        api.run("pset.edit_pset", f, pset=ps, properties=props)
    return el


def _caixa(f, corpo, dx, dy, dz):
    from ifcopenshell.util.shape_builder import ShapeBuilder
    b = ShapeBuilder(f)
    perfil = b.rectangle(size=np.array([dx, dy]))
    solido = b.extrude(perfil, magnitude=dz)
    return b.get_representation(corpo, [solido])


def _tubo(f, corpo, p0, p1, d_mm):
    from ifcopenshell.util.shape_builder import ShapeBuilder
    b = ShapeBuilder(f)
    caminho = b.polyline([tuple(map(float, p0)), tuple(map(float, p1))])
    solido = b.create_swept_disk_solid(caminho, d_mm / 2000)
    return b.get_representation(corpo, [solido])


PAVS = [("Térreo", 0.10), ("2º Pav (Tipo)", 2.80)] + [(f"{i}º Pav", round(2.80 + 2.70 * (i - 2), 2)) for i in range(3, 13)] + [("Cobertura", 32.50)]

# paredes do bloco: (x0, y0, x1, y1) em coordenadas locais (antes do centro)
PAREDES = [
    (0, 0, LARG, 0), (0, PROF, LARG, PROF), (0, 0, 0, PROF), (LARG, 0, LARG, PROF),
    (10, 0, 10, PROF), (0, 6, 20, 6), (5, 0, 5, 6), (15, 6, 15, PROF),
]


def _origem(x, y):
    return x + CX - LARG / 2, y + CY - PROF / 2


def gerar_arquitetura(destino: Path):
    f, corpo, edif = _novo("QD24 exemplo ARQ")
    for k, (nome, elev) in enumerate(PAVS):
        pav = _pav(f, edif, nome, elev)
        # laje (piso) com topo na elevação do pavimento
        x0, y0 = _origem(0, 0)
        rep = _caixa(f, corpo, LARG, PROF, ESP)
        _produto(f, "IfcSlab", f"Laje {nome}", rep, _matriz(x0, y0, elev - ESP), pav, tipo_predef="FLOOR")
        if nome == "Cobertura":
            continue
        topo = PAVS[k + 1][1] - ESP
        h = topo - elev
        for i, (a0, b0, a1, b1) in enumerate(PAREDES):
            comp = math.hypot(a1 - a0, b1 - b0)
            ang = math.atan2(b1 - b0, a1 - a0)
            x, y = _origem(a0, b0)
            # caixa centrada na espessura
            ox = x + math.sin(ang) * ESP / 2
            oy = y - math.cos(ang) * ESP / 2
            rep = _caixa(f, corpo, comp, ESP, h)
            _produto(f, "IfcWall", f"PC-{i+1:02d}", rep, _matriz(ox, oy, elev, ang), pav,
                     psets={"Pset_WallCommon": {"LoadBearing": True}})
        # janelas na fachada y=0 (x=2.5 e 12.5) e porta na parede interna x=10
        for xj in (2.0, 12.0):
            x, y = _origem(xj, 0)
            rep = _caixa(f, corpo, 1.20, ESP, 1.20)
            _produto(f, "IfcWindow", "Janela 120x120", rep, _matriz(x, y - ESP / 2, elev + 1.0), pav)
        x, y = _origem(10, 2.0)
        rep = _caixa(f, corpo, ESP, 0.80, 2.10)
        _produto(f, "IfcDoor", "Porta 80x210", rep, _matriz(x - ESP / 2, y, elev), pav)
        x, y = _origem(8.5, 1.0)
        rep = _caixa(f, corpo, 0.40, 0.60, 0.80)
        _produto(f, "IfcSanitaryTerminal", "Vaso sanitário", rep, _matriz(x, y, elev), pav)
    f.write(str(destino))


def gerar_hidro(destino: Path):
    f, corpo, edif = _novo("QD24 exemplo HDS")
    pav0 = _pav(f, edif, "Térreo", 0.10)

    def area_hid(d_mm):  # inverso da fórmula do IFC real (área fora de m²)
        return math.pi / 4 * (d_mm * 3.28084 / 1000) ** 2

    def tubo(nome, a, b, d, pav, sistema):
        p0, p1 = np.array(_origem(*a[:2]) + (a[2],)), np.array(_origem(*b[:2]) + (b[2],))
        rep = _tubo(f, corpo, p0, p1, d)
        return _produto(f, "IfcPipeSegment", nome, rep, np.eye(4), pav,
                        psets={"Pset_PipeSegmentTypeCommon": {"GrossCrossSectionArea": area_hid(d)},
                               "BP_Sistema": {"Sistema": sistema}})

    # prumada de esgoto Ø100 atravessando todas as lajes
    tubo("Esgoto TQ1 Ø100", (8.0, 3.0, -0.5), (8.0, 3.0, 33.5), 100, pav0, "Esgoto primário")
    # prumada de água fria Ø50 muito próxima da de esgoto (folga)
    tubo("AF-1 Ø50", (8.09, 3.0, -0.5), (8.09, 3.0, 33.5), 50, pav0, "Água fria")
    # duplicado NãoUsar (não pode entrar em quantitativo nem em regra)
    tubo("AF-1 Ø50 NãoUsar", (8.09, 3.0, -0.5), (8.09, 3.0, 33.5), 50, pav0, "Água fria")
    for nome, elev in PAVS[1:-1]:
        pav = _pav(f, edif, nome, elev)
        z = elev + 0.50
        # ramal de água Ø25 atravessando a parede x=10 (furo na parede)
        tubo(f"AF ramal {nome}", (8.09, 3.5, z), (12.0, 3.5, z), 25, pav, "Água fria")
        # ramal de água subindo dentro da parede y=6 (embutido)
        tubo(f"AF ponto {nome}", (3.0, 6.0, elev + 0.05), (3.0, 6.0, elev + 1.10), 25, pav, "Água fria")
        # esgoto Ø40 com caimento, horizontal
        tubo(f"ESG ramal {nome}", (8.0, 1.0, elev + 0.30), (8.0, 2.9, elev + 0.28), 40, pav, "Esgoto secundário")
        # registro
        x, y = _origem(11.0, 3.4)
        _produto(f, "IfcValve", "Registro de gaveta 25", _caixa(f, corpo, 0.08, 0.08, 0.10),
                 _matriz(x, y, z - 0.05), pav)
        # conexão (joelho)
        x, y = _origem(8.05, 3.45)
        _produto(f, "IfcPipeFitting", "Joelho 90 25", _caixa(f, corpo, 0.05, 0.05, 0.05),
                 _matriz(x, y, z - 0.025), pav)
    f.write(str(destino))


def gerar_eletrica(destino: Path):
    f, corpo, edif = _novo("QD24 exemplo ELE")
    _pav(f, edif, "Térreo", 0.10)

    def eletroduto(nome, a, b, d, pav, material="PVC flexível"):
        p0, p1 = np.array(_origem(*a[:2]) + (a[2],)), np.array(_origem(*b[:2]) + (b[2],))
        rep = _tubo(f, corpo, p0, p1, d)
        return _produto(f, "IfcCableCarrierSegment", f"{nome} {material}", rep, np.eye(4), pav,
                        psets={"Pset_CableCarrierSegmentTypeCommon": {"CrossSectionArea": math.pi / 4 * (d / 1000) ** 2}})

    for nome, elev in PAVS[1:-1]:
        pav = _pav(f, edif, nome, elev)
        zl = elev - 0.05  # meio da laje do piso
        eletroduto(f"ELD-A {nome}", (1.0, 3.0, zl), (9.0, 3.0, zl), 25, pav)
        eletroduto(f"ELD-B {nome}", (4.0, 1.0, zl), (4.0, 5.0, zl), 32, pav)
        # desce na parede até a tomada (embutido na parede y=6)
        eletroduto(f"ELD-C {nome}", (13.0, 6.0, elev + 0.05), (13.0, 6.0, elev + 0.30), 25, pav)
        # eletroduto cruzando o ramal de água (elétrica × hidráulica)
        eletroduto(f"ELD-D {nome}", (11.0, 3.0, elev + 0.50), (11.0, 4.0, elev + 0.50), 25, pav)
        x, y = _origem(12.8, 5.9)
        _produto(f, "IfcOutlet", "Tomada 20A", _caixa(f, corpo, 0.10, 0.05, 0.10), _matriz(x, y, elev + 0.30), pav)
        x, y = _origem(6.0, 5.9)
        _produto(f, "IfcOutlet", "Tomada 10A", _caixa(f, corpo, 0.10, 0.05, 0.10), _matriz(x, y, elev + 0.30), pav)
        x, y = _origem(9.8, 0.2)
        _produto(f, "IfcSwitchingDevice", "Interruptor (comando)", _caixa(f, corpo, 0.05, 0.10, 0.10),
                 _matriz(x, y, elev + 1.10), pav)
        x, y = _origem(18.0, 5.8)
        _produto(f, "IfcElectricDistributionBoard", "QD - Quadro de distribuição",
                 _caixa(f, corpo, 0.40, 0.12, 0.50), _matriz(x, y, elev + 1.40), pav)
    pav = _pav(f, edif, "Cobertura", 32.50)
    rep = _caixa(f, corpo, 8.0, 0.10, 0.08)
    x, y = _origem(2.0, 7.0)
    _produto(f, "IfcCableCarrierSegment", "Eletrocalha 100x50", rep, _matriz(x, y, 32.80), pav)
    f.write(str(destino))


def gerar_terraplanagem_dxf(destino: Path, predios: dict | None = None):
    """DXF de terraplanagem de exemplo: pontos cotados e curvas de nível (UTM)."""
    import ezdxf
    doc = ezdxf.new("R2010")
    msp = doc.modelspace()
    doc.layers.add("PONTOS_COTADOS")
    doc.layers.add("CURVAS_NIVEL")
    e0, n0 = 806120.0, 8255250.0
    rng = np.random.default_rng(24)
    for i in range(60):
        e = e0 + rng.uniform(-20, 180)
        n = n0 + rng.uniform(-20, 180)
        z = 1159.5 + (e - e0) * 0.008 + (n - n0) * 0.006
        msp.add_point((e, n, z), dxfattribs={"layer": "PONTOS_COTADOS"})
        msp.add_text(f"{z:.2f}", dxfattribs={"layer": "PONTOS_COTADOS", "insert": (e + 0.3, n + 0.3, z), "height": 0.4})
    # um erro de digitação proposital (corrigido via config.json)
    msp.add_text("116.20", dxfattribs={"layer": "PONTOS_COTADOS", "insert": (e0 + 50, n0 + 50, 0), "height": 0.4})
    for z in np.arange(1159.5, 1163.0, 0.5):
        pts = []
        for t in np.linspace(-20, 200, 30):
            e = e0 + t
            n = n0 + (z - 1159.5 - t * 0.008) / 0.006
            pts.append((e, n))
        msp.add_lwpolyline(pts, dxfattribs={"layer": "CURVAS_NIVEL", "elevation": float(z)})
    doc.saveas(destino)


def gerar_tudo(pasta: Path):
    pasta.mkdir(parents=True, exist_ok=True)
    _contador["n"] = 0
    gerar_arquitetura(pasta / "exemplo_ARQ.ifc")
    gerar_hidro(pasta / "exemplo_HDS.ifc")
    gerar_eletrica(pasta / "exemplo_ELE.ifc")
    gerar_terraplanagem_dxf(pasta / "exemplo_TERRAPLANAGEM.dxf")
    return pasta


if __name__ == "__main__":
    destino = Path(sys.argv[1] if len(sys.argv) > 1 else "projetos/qd24/entrada")
    gerar_tudo(destino)
    print(f"Arquivos de exemplo gerados em {destino}")
