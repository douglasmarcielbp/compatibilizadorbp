"""Classificação automática de arquivos: disciplina, formato e revisão, pelo nome e pelo conteúdo."""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

FORMATOS = {".ifc": "IFC", ".dwg": "DWG", ".dxf": "DXF", ".pdf": "PDF", ".xlsx": "XLSX", ".xls": "XLS",
            ".jpg": "Imagem", ".jpeg": "Imagem", ".png": "Imagem", ".rvt": "RVT", ".zip": "ZIP"}


def _norm(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().upper()


def _tokens(nome: str) -> list[str]:
    return [t for t in re.split(r"[^A-Z0-9]+", _norm(Path(nome).stem)) if t]


def revisao(nome: str, padrao: str) -> str | None:
    m = re.search(padrao, Path(nome).name, flags=re.IGNORECASE)
    if not m:
        return None
    num = next((g for g in m.groups() if g), None)
    return f"R{int(num):02d}" if num else None


def disciplina_por_nome(nome: str, regras: dict) -> tuple[str | None, int]:
    """Retorna (código, pontuação). Token exato vale 3; prefixo de token vale 1."""
    toks = _tokens(nome)
    melhor, pts_melhor = None, 0
    for d in regras.get("disciplinas", []):
        pts = 0
        for p in d["padroes"]:
            p = _norm(p)
            for t in toks:
                if t == p:
                    pts += 3
                elif len(p) >= 3 and t.startswith(p):
                    pts += 1
        if pts > pts_melhor:
            melhor, pts_melhor = d["codigo"], pts
    return melhor, pts_melhor


CLASSES_IFC = {
    "HID": [b"IFCPIPESEGMENT", b"IFCSANITARYTERMINAL", b"IFCVALVE"],
    "ELE": [b"IFCCABLECARRIERSEGMENT", b"IFCELECTRICDISTRIBUTIONBOARD", b"IFCOUTLET", b"IFCCABLESEGMENT"],
    "CLI": [b"IFCDUCTSEGMENT", b"IFCUNITARYEQUIPMENT", b"IFCAIRTERMINAL"],
    "EST": [b"IFCREINFORCINGBAR", b"IFCFOOTING", b"IFCPILE", b"IFCBEAM"],
    "ARQ": [b"IFCWINDOW", b"IFCDOOR", b"IFCSPACE", b"IFCWALLSTANDARDCASE"],
}


def disciplina_por_conteudo(caminho: Path, formato: str) -> str | None:
    try:
        if formato == "IFC":
            with open(caminho, "rb") as f:
                dados = f.read(4_000_000).upper()
            contagem = {d: sum(dados.count(c) for c in cls) for d, cls in CLASSES_IFC.items()}
            d, n = max(contagem.items(), key=lambda kv: kv[1])
            return d if n > 0 else None
        if formato == "DXF":
            with open(caminho, "rb") as f:
                dados = _norm(f.read(2_000_000).decode("latin-1"))
            if "CURVA" in dados or "TERRAP" in dados or "PONTOS_COTADOS" in dados:
                return "IMP"
            if "FORMA" in dados or "ESTACA" in dados or "RADIER" in dados:
                return "EST"
        if formato == "PDF":
            import fitz
            doc = fitz.open(str(caminho))
            texto = _norm(doc[0].get_text()[:5000]) if len(doc) else ""
            for chave, d in [("SONDAGEM", "SPT"), ("SPT", "SPT"), ("ALVARA", "DOC"), ("HABITE", "DOC"),
                             ("IMPLANTACAO", "IMP"), ("HIDRO", "HID"), ("ELETRIC", "ELE"), ("ARQUITET", "ARQ"),
                             ("FORMA", "EST"), ("ESTRUTUR", "EST")]:
                if chave in texto:
                    return d
    except Exception:
        return None
    return None


def classificar(caminho: Path, regras: dict, nome_original: str | None = None) -> dict:
    nome = nome_original or caminho.name
    formato = FORMATOS.get(Path(nome).suffix.lower(), Path(nome).suffix.upper().lstrip(".") or "?")
    disc, pts = disciplina_por_nome(nome, regras)
    origem = "nome"
    if disc is None or pts < 3:
        por_conteudo = disciplina_por_conteudo(caminho, formato)
        if por_conteudo:
            disc, origem = por_conteudo, "conteúdo"
    return {"nome": nome, "formato": formato, "disciplina": disc or "?", "origem_classificacao": origem if disc else "",
            "revisao": revisao(nome, regras.get("revisao", r"R(\d{2})")) or "R00"}
