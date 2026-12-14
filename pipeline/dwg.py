"""Leitura de DWG via LibreDWG (`dwgread -O JSON`).

A conversão DWG -> DXF do LibreDWG quebra em MTEXT com várias linhas (o ezdxf recusa o arquivo),
então lemos o JSON do dwgread diretamente: camadas, blocos e entidades do espaço de modelo,
com os INSERT explodidos (posição, escala e rotação).

Saída: `Desenho` com uma lista de entidades simples (dicts) em coordenadas do desenho:
  {"tipo": "linha"|"poli"|"circulo"|"arco"|"texto"|"ponto", "camada": str, "pts": [(x, y), ...],
   "fechada": bool, "texto": str, "altura": float, "raio": float, "bloco": str|None, "z": float}
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

UNIDADES = {0: 1.0, 1: 0.0254, 2: 0.3048, 4: 0.001, 5: 0.01, 6: 1.0}  # $INSUNITS -> metros


def dwgread_bin() -> str:
    """Caminho do dwgread (LibreDWG). Pode ser definido em LIBREDWG_DWGREAD."""
    b = os.environ.get("LIBREDWG_DWGREAD") or shutil.which("dwgread")
    if not b:
        raise RuntimeError("dwgread (LibreDWG) não encontrado. Instale o LibreDWG ou defina LIBREDWG_DWGREAD.")
    return b


def converter_json(caminho: Path, cache: Path | None = None) -> dict:
    """Roda `dwgread -O JSON` (com cache por conteúdo) e devolve o JSON."""
    caminho = Path(caminho)
    if cache:
        cache.mkdir(parents=True, exist_ok=True)
        h = hashlib.sha1(caminho.read_bytes()).hexdigest()[:16]
        alvo = cache / f"{caminho.stem}.{h}.json"
    else:
        alvo = Path("/tmp") / f"{caminho.stem}.dwg.json"
    if not alvo.exists():
        r = subprocess.run([dwgread_bin(), "-O", "JSON", "-o", str(alvo), str(caminho)],
                           capture_output=True, text=True, timeout=900)
        if not alvo.exists():
            raise RuntimeError(f"dwgread falhou em {caminho.name}: {r.stderr[-300:]}")
    # o JSON do LibreDWG pode trazer bytes fora de UTF-8 em nomes de camada e textos
    bruto = alvo.read_bytes()
    try:
        texto = bruto.decode("utf-8")
    except UnicodeDecodeError:
        # DWG até R2004 guarda textos na página de código do desenho (no Brasil, quase sempre ANSI_1252)
        texto = bruto.decode("cp1252", "replace")
    return json.loads(texto)


def _h(ref) -> int | None:
    """Referência de handle do LibreDWG: [código, tamanho, valor, absoluto] -> absoluto."""
    if isinstance(ref, list) and ref:
        return ref[-1]
    return None


_MTEXT_FMT = re.compile(r"\\[ACcFfHhLlOoPpQqTtWw][^;\\]*;?|\\[PpNn~]|[{}]")


def limpar_mtext(s: str) -> str:
    s = s.replace("\\P", "\n")
    s = _MTEXT_FMT.sub("", s)
    return re.sub(r"[ \t]+", " ", s).strip()


@dataclass
class Desenho:
    nome: str
    unidade_m: float
    entidades: list[dict] = field(default_factory=list)
    camadas: list[str] = field(default_factory=list)
    extmin: tuple = (0.0, 0.0)
    extmax: tuple = (0.0, 0.0)

    def da_camada(self, *padroes: str, tipos: tuple | None = None) -> list[dict]:
        pads = [p.upper() for p in padroes]
        return [e for e in self.entidades
                if any(p in e["camada"].upper() for p in pads) and (tipos is None or e["tipo"] in tipos)]

    def textos(self, padrao: str | None = None) -> list[dict]:
        t = [e for e in self.entidades if e["tipo"] == "texto"]
        if padrao:
            rx = re.compile(padrao, re.IGNORECASE)
            t = [e for e in t if rx.search(e["texto"])]
        return t


def _transf(pt, ins, esc, rot, base):
    x = (pt[0] - base[0]) * esc[0]
    y = (pt[1] - base[1]) * esc[1]
    c, s = math.cos(rot), math.sin(rot)
    return (ins[0] + x * c - y * s, ins[1] + x * s + y * c)


def _arco_pts(c, r, a0, a1, n=24):
    if a1 < a0:
        a1 += 2 * math.pi
    k = max(4, int(n * (a1 - a0) / (2 * math.pi)) + 1)
    return [(c[0] + r * math.cos(a0 + (a1 - a0) * i / k), c[1] + r * math.sin(a0 + (a1 - a0) * i / k)) for i in range(k + 1)]


def _bulge_pts(p0, p1, b, n=8):
    """Pontos de um trecho com bulge (arco) entre p0 e p1."""
    if abs(b) < 1e-9:
        return [p1]
    ang = 4 * math.atan(b)
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    corda = math.hypot(dx, dy)
    if corda < 1e-12:
        return [p1]
    r = corda / (2 * math.sin(ang / 2))
    mx, my = (p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2
    h = r * math.cos(ang / 2)
    nx, ny = -dy / corda, dx / corda
    cx, cy = mx + nx * h, my + ny * h
    a0 = math.atan2(p0[1] - cy, p0[0] - cx)
    pts = []
    for i in range(1, n + 1):
        a = a0 + ang * i / n
        pts.append((cx + abs(r) * math.cos(a), cy + abs(r) * math.sin(a)))
    pts[-1] = p1
    return pts


def ler_dwg(caminho: Path, cache: Path | None = None, explodir_blocos: bool = True,
            max_prof: int = 4) -> Desenho:
    d = converter_json(caminho, cache)
    obs = d.get("OBJECTS", [])
    hdr = d.get("HEADER", {})
    por_h = {}
    for o in obs:
        h = o.get("handle")
        if isinstance(h, list) and h:
            por_h[h[-1]] = o
    camadas = {o["handle"][-1]: o.get("name", "") for o in obs if o.get("object") == "LAYER"}
    blocos = {o["handle"][-1]: o for o in obs if o.get("object") == "BLOCK_HEADER"}
    modelo = next((b for b in blocos.values() if str(b.get("name", "")).upper() == "*MODEL_SPACE"), None)
    des = Desenho(nome=Path(caminho).name, unidade_m=UNIDADES.get(int(hdr.get("INSUNITS", 0) or 0), 1.0),
                  camadas=sorted(set(camadas.values())),
                  extmin=tuple(hdr.get("EXTMIN", [0, 0])[:2]), extmax=tuple(hdr.get("EXTMAX", [0, 0])[:2]))
    if modelo is None:
        return des

    def vertices_polyline(o):
        pts = []
        for ref in o.get("vertex", []) or []:
            v = por_h.get(_h(ref))
            if v and "point" in v:
                pts.append(tuple(v["point"][:2]))
        return pts

    def emitir(o, tf, camada_pai, bloco, prof):
        tipo = o.get("entity")
        cam = camadas.get(_h(o.get("layer")), "0")
        if cam == "0" and camada_pai:
            cam = camada_pai
        T = (lambda p: _transf(p, *tf)) if tf else (lambda p: (p[0], p[1]))
        base = {"camada": cam, "bloco": bloco, "z": 0.0}
        if tipo == "LINE":
            des.entidades.append({**base, "tipo": "linha", "pts": [T(o["start"]), T(o["end"])], "fechada": False,
                                  "z": float(o["start"][2]) if len(o["start"]) > 2 else 0.0})
        elif tipo == "LWPOLYLINE":
            p = [tuple(x) for x in o.get("points", [])]
            if not p:
                return
            bul = o.get("bulges") or []
            fechada = bool(o.get("flag", 0) & 512) or bool(o.get("flag", 0) & 1)
            pts = [p[0]]
            seq = list(range(len(p) - 1)) + ([len(p) - 1] if fechada else [])
            for i in seq:
                j = (i + 1) % len(p)
                pts += _bulge_pts(p[i], p[j], bul[i] if i < len(bul) else 0.0)
            if fechada and len(pts) > 1:
                pts = pts[:-1]
            des.entidades.append({**base, "tipo": "poli", "pts": [T(x) for x in pts], "fechada": fechada,
                                  "z": float(o.get("elevation", 0.0) or 0.0)})
        elif tipo in ("POLYLINE_2D", "POLYLINE_3D"):
            pts = vertices_polyline(o)
            if pts:
                des.entidades.append({**base, "tipo": "poli", "pts": [T(x) for x in pts],
                                      "fechada": bool(o.get("flag", 0) & 1)})
        elif tipo == "CIRCLE":
            c, r = o["center"], o["radius"]
            esc = tf[1][0] if tf else 1.0
            des.entidades.append({**base, "tipo": "circulo", "pts": [T(c)], "raio": r * abs(esc), "fechada": True})
        elif tipo == "ARC":
            pts = _arco_pts(o["center"], o["radius"], o["start_angle"], o["end_angle"])
            des.entidades.append({**base, "tipo": "arco", "pts": [T(x) for x in pts], "fechada": False})
        elif tipo == "POINT":
            des.entidades.append({**base, "tipo": "ponto", "pts": [T((o["x"], o["y"]))], "z": float(o.get("z", 0.0))})
        elif tipo in ("TEXT", "ATTRIB"):
            txt = o.get("text_value", "")
            if txt:
                des.entidades.append({**base, "tipo": "texto", "pts": [T(o.get("ins_pt", [0, 0]))], "texto": txt,
                                      "altura": float(o.get("height", 0.0))})
        elif tipo == "MTEXT":
            txt = limpar_mtext(o.get("text", ""))
            if txt:
                des.entidades.append({**base, "tipo": "texto", "pts": [T(o.get("ins_pt", [0, 0]))], "texto": txt,
                                      "altura": float(o.get("text_height", 0.0))})
        elif tipo == "INSERT" and explodir_blocos and prof < max_prof:
            bh = blocos.get(_h(o.get("block_header")))
            if not bh:
                return
            nome = bh.get("name", "")
            ins = o.get("ins_pt", [0, 0])
            esc = o.get("scale", [1, 1, 1])
            rot = float(o.get("rotation", 0.0))
            bp = bh.get("base_pt", [0, 0, 0])
            if tf:  # composição simples (sem cisalhamento): ponto de inserção transformado, escalas e rotações somadas
                ins_g = _transf(ins, *tf)
                novo = (ins_g, (esc[0] * tf[1][0], esc[1] * tf[1][1]), rot + tf[2], bp)
            else:
                novo = (tuple(ins[:2]), (esc[0], esc[1]), rot, bp)
            des.entidades.append({**base, "tipo": "insercao", "pts": [novo[0]], "bloco": nome,
                                  "rotacao": math.degrees(novo[2]), "escala": novo[1]})
            for ref in bh.get("entities", []) or []:
                e = por_h.get(_h(ref))
                if e:
                    emitir(e, novo, cam, nome, prof + 1)
            for ref in o.get("attribs", []) or []:
                e = por_h.get(_h(ref))
                if e:
                    emitir(e, None, cam, nome, prof + 1)

    for ref in modelo.get("entities", []) or []:
        o = por_h.get(_h(ref))
        if o and "entity" in o:
            emitir(o, None, None, None, 0)
    return des
