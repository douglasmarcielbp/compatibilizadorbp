"""Implantação: DXF de terraplanagem (ezdxf) e PDF de arquitetura de implantação (PyMuPDF)."""
from __future__ import annotations

import re
from pathlib import Path

NUM = re.compile(r"^\s*(\d{3,4}[.,]\d{1,3})\s*$")


def _corrigir(z: float, correcoes: dict) -> float:
    for k, v in correcoes.items():
        if k.startswith("_"):
            continue
        try:
            if abs(float(k) - z) < 1e-6:
                return float(v)
        except ValueError:
            continue
    return z


def ler_terraplanagem(caminho: Path, correcoes: dict | None = None,
                      camada_pontos="PONTOS_COTADOS", camada_curvas="CURVAS_NIVEL") -> dict:
    """Lê pontos cotados (POINT e TEXT numérico) e curvas de nível (LWPOLYLINE/POLYLINE com elevação)."""
    import ezdxf
    correcoes = correcoes or {}
    doc = ezdxf.readfile(str(caminho))
    msp = doc.modelspace()
    pontos, curvas, corrigidos = [], [], []
    for e in msp.query(f'POINT[layer=="{camada_pontos}"]'):
        x, y, z = e.dxf.location
        pontos.append([round(x, 3), round(y, 3), round(_corrigir(z, correcoes), 3)])
    for e in msp.query(f'TEXT MTEXT[layer=="{camada_pontos}"]'):
        txt = e.plain_text() if e.dxftype() == "MTEXT" else e.dxf.text
        m = NUM.match(txt or "")
        if not m:
            continue
        z = float(m.group(1).replace(",", "."))
        zc = _corrigir(z, correcoes)
        if zc != z:
            x, y, _ = e.dxf.insert
            corrigidos.append({"E": round(x, 3), "N": round(y, 3), "lido": z, "corrigido": zc})
    for e in msp.query(f'LWPOLYLINE POLYLINE[layer=="{camada_curvas}"]'):
        if e.dxftype() == "LWPOLYLINE":
            z = float(e.dxf.elevation)
            pts = [[round(p[0], 3), round(p[1], 3)] for p in e.get_points("xy")]
        else:
            pts3 = [v.dxf.location for v in e.vertices]
            z = float(pts3[0][2]) if pts3 else 0.0
            pts = [[round(p[0], 3), round(p[1], 3)] for p in pts3]
        curvas.append({"cota": round(_corrigir(z, correcoes), 3), "pontos": pts})
    return {"pontos": pontos, "curvas": curvas, "cotas_corrigidas": corrigidos}


def ler_pdf_implantacao(caminho: Path, saida: Path, dpi: int = 110) -> dict:
    """Renderiza a 1ª página em JPG (fundo da implantação) e extrai textos de cota."""
    import fitz  # PyMuPDF
    doc = fitz.open(str(caminho))
    pag = doc[0]
    pix = pag.get_pixmap(dpi=dpi)
    img = saida / "implantacao_pdf.jpg"
    pix.save(str(img))
    cotas = []
    for x0, y0, x1, y1, txt, *_ in pag.get_text("words"):
        if NUM.match(txt):
            cotas.append({"texto": txt, "x": round(x0, 1), "y": round(y0, 1)})
    return {"imagem": img.name, "largura_pt": pag.rect.width, "altura_pt": pag.rect.height, "cotas": cotas}
