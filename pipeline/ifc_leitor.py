"""Leitura genérica de IFC (qualquer disciplina) com ifcopenshell.

Produz uma lista de `Elemento` com malha em coordenadas IFC do mundo (z para cima),
categoria, pavimento (pela cota), e, para tubos/eletrodutos, o eixo e o diâmetro.
"""
from __future__ import annotations

import multiprocessing
import re
import unicodedata
from dataclasses import dataclass, field

import numpy as np

from .coordenadas import pavimento_por_cota
from .diametros import corrigir_pead, diametro_eletrica, diametro_hidro

CATEGORIAS = {
    # arquitetura / estrutura
    "IfcWall": "parede", "IfcWallStandardCase": "parede", "IfcCurtainWall": "parede",
    "IfcSlab": "laje", "IfcRoof": "laje", "IfcPlate": "laje",
    "IfcWindow": "janela", "IfcDoor": "porta",
    "IfcSanitaryTerminal": "louças", "IfcRailing": "guarda-corpo",
    "IfcStair": "escada", "IfcStairFlight": "escada", "IfcRamp": "escada", "IfcRampFlight": "escada",
    "IfcCovering": "revestimento", "IfcSpace": "ambiente",
    "IfcBeam": "viga", "IfcColumn": "pilar", "IfcFooting": "fundação", "IfcPile": "estaca",
    "IfcReinforcingBar": "armação", "IfcReinforcingMesh": "armação",
    # instalações
    "IfcPipeSegment": "tubo", "IfcDuctSegment": "duto",
    "IfcCableCarrierSegment": "eletroduto", "IfcCableSegment": "eletroduto",
    "IfcPipeFitting": "conexão", "IfcDuctFitting": "conexão",
    "IfcCableCarrierFitting": "conexão", "IfcCableFitting": "conexão",
    "IfcValve": "registro", "IfcFlowMeter": "hidrômetro", "IfcTank": "caixa",
    "IfcJunctionBox": "caixa", "IfcDistributionChamberElement": "caixa",
    "IfcElectricDistributionBoard": "quadro", "IfcOutlet": "ponto", "IfcSwitchingDevice": "ponto",
    "IfcLightFixture": "ponto", "IfcUnitaryEquipment": "equipamento",
    "IfcFlowTerminal": "louças", "IfcFlowSegment": "tubo", "IfcFlowFitting": "conexão",
    "IfcFlowController": "registro", "IfcFlowStorageDevice": "caixa",
    "IfcEnergyConversionDevice": "equipamento",
}
SEGMENTOS = {"tubo", "eletroduto", "duto"}

SISTEMAS_HID = [
    ("ventilação", ["VENT"]), ("gordura", ["GORD"]), ("sabão", ["SABAO", "SAB"]),
    ("pluvial", ["PLUV", "AP "]), ("dreno do ar", ["DRENO", "AR COND"]),
    ("esgoto", ["ESG", "SAN", "PRIM", "SECUND"]), ("água", ["AGUA", "AF", "AQ", "FRIA", "QUENTE"]),
]


def _sem_acento(s: str) -> str:
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().upper()


@dataclass
class Elemento:
    guid: str
    classe: str
    nome: str
    categoria: str
    verts: np.ndarray  # (N,3) IFC mundo
    faces: np.ndarray  # (M,3)
    pavimento: str = ""
    sistema: str = ""
    material: str = ""
    diametro_mm: int | None = None
    tipo: str = ""  # nome do tipo (ex.: "ESG_Tubo Série Normal")
    prisma: tuple | None = None  # (polígono shapely em planta, z0, z1) para sólidos extrudados (paredes/lajes do DWG)
    eixo: np.ndarray | None = None  # (2,3)
    props: dict = field(default_factory=dict)

    @property
    def zmin(self) -> float:
        return float(self.verts[:, 2].min())

    @property
    def zmax(self) -> float:
        return float(self.verts[:, 2].max())

    @property
    def comprimento(self) -> float:
        if self.eixo is None:
            return 0.0
        return float(np.linalg.norm(self.eixo[1] - self.eixo[0]))

    @property
    def nao_usar(self) -> bool:
        return "NAOUSAR" in _sem_acento(self.nome).replace(" ", "")


def _props(ent) -> dict:
    try:
        import ifcopenshell.util.element as ue
        ps = ue.get_psets(ent)
    except Exception:
        return {}
    plano = {}
    for nome, d in ps.items():
        for k, v in d.items():
            if k != "id":
                plano[k] = v
    return plano


def _material(ent) -> str:
    try:
        import ifcopenshell.util.element as ue
        m = ue.get_material(ent)
        if m is None:
            return ""
        if hasattr(m, "Name") and m.Name:
            return m.Name
        for attr in ("Materials", "MaterialLayers", "MaterialConstituents", "MaterialProfiles"):
            itens = getattr(m, attr, None) or getattr(getattr(m, "ForLayerSet", None), attr, None)
            if itens:
                x = itens[0]
                x = getattr(x, "Material", x)
                return getattr(x, "Name", "") or ""
    except Exception:
        pass
    return ""


def _sistema(ent, nome: str, props: dict) -> str:
    texto = " ".join(str(v) for v in [nome, props.get("System Type", ""), props.get("System Name", ""),
                                      props.get("Sistema", ""), getattr(ent, "ObjectType", "") or ""])
    try:
        for rel in getattr(ent, "HasAssignments", []) or []:
            if rel.is_a("IfcRelAssignsToGroup") and rel.RelatingGroup:
                texto += " " + (rel.RelatingGroup.Name or "")
    except Exception:
        pass
    t = _sem_acento(texto)
    for sistema, chaves in SISTEMAS_HID:
        if any(c in t for c in chaves):
            return sistema
    return ""


def _nome_tipo(ent, nome: str) -> str:
    """Nome do tipo: IfcRelDefinesByType, ou o meio de "Família:Tipo:id" (Revit)."""
    try:
        import ifcopenshell.util.element as ue
        t = ue.get_type(ent)
        if t is not None and t.Name:
            return t.Name.split(":")[-1]
    except Exception:  # noqa: BLE001
        pass
    partes = (nome or "").split(":")
    return partes[1] if len(partes) >= 3 else (getattr(ent, "ObjectType", "") or "")


def simplificar(el: "Elemento", alvo: int) -> None:
    """Reduz a malha (pyfqmr) mantendo a forma real da peça: conexões, registros e louças."""
    if len(el.faces) <= alvo:
        return
    try:
        import pyfqmr
    except ImportError:
        return
    s = pyfqmr.Simplify()
    s.setMesh(el.verts, el.faces)
    s.simplify_mesh(target_count=alvo, aggressiveness=7, preserve_border=False, verbose=False)
    v, f, _ = s.getMesh()
    if len(f):
        el.verts, el.faces = np.asarray(v, float), np.asarray(f, np.int64)


ALVO_TRIANGULOS = {"conexão": 24, "registro": 40, "louças": 160, "caixa": 60, "ponto": 24, "quadro": 24,
                   "hidrômetro": 60, "outros": 80, "equipamento": 120}


def ler_ifc_cache(caminho, disciplina: str, pavimentos: list[dict], cache_dir=None, **kw) -> list["Elemento"]:
    """ler_ifc com cache em disco (pickle) e malhas das peças simplificadas.

    IFC grandes (o de hidro tem 235 MB) levam minutos; o cache usa tamanho, data e o início do arquivo.
    """
    import hashlib
    import pickle
    from pathlib import Path
    caminho = Path(caminho)
    chave = None
    if cache_dir:
        st = caminho.stat()
        with open(caminho, "rb") as f:
            cab = f.read(1 << 20)
        base = f"{caminho.name}|{st.st_size}|{int(st.st_mtime)}|{disciplina}|{len(pavimentos)}|v2".encode()
        chave = Path(cache_dir) / f"{caminho.stem[:40]}.{hashlib.sha1(base + cab).hexdigest()[:12]}.pkl"
        if chave.exists():
            return pickle.loads(chave.read_bytes())
    els = ler_ifc(caminho, disciplina, pavimentos, **kw)
    for el in els:
        if el.eixo is None:
            simplificar(el, ALVO_TRIANGULOS.get(el.categoria, 80))
    if chave:
        chave.parent.mkdir(parents=True, exist_ok=True)
        chave.write_bytes(pickle.dumps(els))
    return els


def eixo_principal(verts: np.ndarray) -> tuple[np.ndarray, float]:
    """Eixo do segmento por PCA: retorna ((2,3) extremos, raio estimado)."""
    c = verts.mean(axis=0)
    d = verts - c
    _, _, vt = np.linalg.svd(d, full_matrices=False)
    u = vt[0]
    t = d @ u
    p0, p1 = c + u * t.min(), c + u * t.max()
    perp = d - np.outer(t, u)
    raio = float(np.linalg.norm(perp, axis=1).max()) if len(perp) else 0.0
    return np.array([p0, p1]), raio


def _diametro(categoria: str, props: dict, raio: float, disciplina: str) -> int:
    if disciplina == "hidrossanitaria":
        a = props.get("GrossCrossSectionArea")
        if isinstance(a, (int, float)) and a > 0:
            return diametro_hidro(a)
    a = props.get("CrossSectionArea")
    if isinstance(a, (int, float)) and a > 0:
        return corrigir_pead(diametro_eletrica(a))
    for k in ("NominalDiameter", "Diameter", "Diâmetro", "OuterDiameter"):
        v = props.get(k)
        if isinstance(v, (int, float)) and v > 0:
            return int(round(v * 1000 if v < 1 else v))
    return int(round(raio * 2000)) if raio > 0 else 0


def ler_ifc(caminho, disciplina: str, pavimentos: list[dict], cota_base: float = 0.0,
            classes: set[str] | None = None) -> list[Elemento]:
    import ifcopenshell
    import ifcopenshell.geom

    f = ifcopenshell.open(str(caminho))
    st = ifcopenshell.geom.settings()
    st.set("use-world-coords", True)
    it = ifcopenshell.geom.iterator(st, f, max(1, multiprocessing.cpu_count() - 1))
    elementos: list[Elemento] = []
    if not it.initialize():
        return elementos
    while True:
        sh = it.get()
        ent = f.by_id(sh.id)
        classe = ent.is_a()
        if classes and classe not in classes:
            if not it.next():
                break
            continue
        g = sh.geometry
        verts = np.asarray(g.verts, dtype=float).reshape(-1, 3)
        faces = np.asarray(g.faces, dtype=np.int64).reshape(-1, 3)
        if len(verts) and len(faces):
            cat = CATEGORIAS.get(classe)
            if cat is None:
                for base, c in CATEGORIAS.items():
                    if ent.is_a(base):
                        cat = c
                        break
            cat = cat or "outros"
            nome = ent.Name or ""
            props = _props(ent)
            el = Elemento(guid=ent.GlobalId, classe=classe, nome=nome, categoria=cat,
                          verts=verts, faces=faces, props=props, material=_material(ent),
                          tipo=_nome_tipo(ent, nome))
            el.pavimento = pavimento_por_cota(el.zmin - cota_base, pavimentos)
            if cat in SEGMENTOS:
                el.eixo, raio = eixo_principal(verts)
                el.diametro_mm = _diametro(cat, props, raio, disciplina)
            if disciplina != "eletrica":
                el.sistema = _sistema(ent, nome, props)
            elementos.append(el)
        if not it.next():
            break
    return elementos


def classificar_eletrica(el: Elemento) -> str:
    """Subcategoria para cor: eletrocalha (verde), tomada 20A (vermelho), quadro (azul)..."""
    t = _sem_acento(el.nome + " " + el.material + " " + str(el.props.get("Type", "")))
    if el.categoria == "quadro" or re.search(r"\bQD|QUADRO", t):
        return "quadro"
    if "CALHA" in t:
        return "eletrocalha"
    if "PEAD" in t:
        return "pead"
    if el.categoria in ("ponto", "outros", "louças"):
        tt = t.replace(" ", "")
        if "20A" in tt:
            return "tomada 20A"
        if "TOMADA" in t:
            return "tomada"
        if "DADOS" in t or "RJ45" in tt or "TEL" in t or "INTERFONE" in t:
            return "dados"
        if "INTERR" in t or "COMANDO" in t or "TECLA" in t or "CAMPAINHA" in t or "SIMPLES" in t:
            return "comando"
        return "força"
    return el.categoria
