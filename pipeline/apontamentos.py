"""Lista numerada de apontamentos (A001...), preservando a situação dos já existentes."""
from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

import numpy as np

from .coordenadas import ifc_para_cena, local_para_utm, pavimento_por_cota
from .regras import REGRAS_PASSAGEM, Interferencia

ABA_POR_REGRA = {
    "cota_terraplanagem": "implantacao",
    "vao_sem_esquadria": "arquitetura", "vao_diferente": "arquitetura",
    "esquadria_sem_vao": "arquitetura", "parede_arq_x_est": "arquitetura",
    "cruzamento_laje": "eletrica",
}
ABA_POR_DISCIPLINA = {"Hidrossanitária": "hidrossanitaria", "Elétrica": "eletrica",
                      "Climatização": "climatizacao", "GLP": "glp", "Arquitetura": "arquitetura"}


NAO_DETECTADO = "não detectado"


def _chave(i: Interferencia) -> str:
    """Assinatura estável: regra, disciplinas e tipos dos elementos (sem GUID nem posição).

    GUIDs mudam quando o projetista reexporta o IFC; a posição entra no casamento por distância.
    """
    tipos = i.tipos or sorted(i.elementos)
    base = i.regra + "|" + "|".join(sorted(i.disciplinas)) + "|" + "|".join(sorted(tipos))
    return hashlib.sha1(base.encode()).hexdigest()[:12]


def _casar(chave: str, ponto: list[float], antigos: list[dict], usados: set, raio: float) -> dict | None:
    """Apontamento anterior com a mesma assinatura mais próximo do ponto (até `raio` em planta, 1,5 m em z)."""
    melhor, dmin = None, raio
    for a in antigos:
        if a["id"] in usados or a.get("chave") != chave or not a.get("ponto_local"):
            continue
        q = a["ponto_local"]
        d = float(np.hypot(q[0] - ponto[0], q[1] - ponto[1]))
        if d <= dmin and abs(q[2] - ponto[2]) <= 1.5:
            melhor, dmin = a, d
    return melhor


def montar(interferencias: list[Interferencia], centro, torre_ref: dict | None,
           anteriores: list[dict] | None = None, origem_implantacao=None,
           pavimentos: list[dict] | None = None, raio: float = 0.5, rotulo_processamento: str = "") -> list[dict]:
    """Converte interferências em apontamentos.

    Pontos de regras do bloco tipo estão em IFC local: a localização (E, N, cota) é calculada
    para a torre de referência (bloco 01), já que as 7 torres são iguais.

    Histórico: um apontamento anterior continua o mesmo (id, situação, observação) quando a nova
    detecção tem a mesma assinatura (regra, disciplinas, tipos) a até `raio` em planta. Os que não
    forem detectados de novo ficam como "não detectado" (só a equipe marca como resolvido); se
    voltarem a aparecer, voltam para "aberto".
    """
    anteriores = anteriores or []
    automaticos = [a for a in anteriores if not a.get("manual")]
    usados_hist: set = set()
    ids = {a["id"] for a in anteriores}
    prox = max([int(a["id"][1:]) for a in anteriores if a.get("id", "A")[1:].isdigit()] + [0]) + 1
    hoje = date.today().isoformat()
    saida = []
    for i in interferencias:
        ch = _chave(i)
        if i.regra == "cota_terraplanagem":
            e, n, z = i.ponto
            e0, n0, z0 = origem_implantacao or (e, n, z)
            cena = [e - e0, z - z0, -(n - n0)]
            utm = [e, n, z]
        else:
            p = np.array([i.ponto])
            cena = ifc_para_cena(p, centro)[0].tolist()
            utm = local_para_utm(p, centro, torre_ref)[0].tolist() if torre_ref else [None, None, None]
            if pavimentos and "(enterrado)" not in (i.pavimento or ""):
                i.pavimento = pavimento_por_cota(i.ponto[2], pavimentos)
        aba = ABA_POR_REGRA.get(i.regra) or ABA_POR_DISCIPLINA.get(i.disciplinas[0]) or "hidrossanitaria"
        ant = _casar(ch, i.ponto, automaticos, usados_hist, raio)
        if ant:
            usados_hist.add(ant["id"])
            ident, situacao, criado = ant["id"], ant.get("situacao", "aberto"), ant.get("criado_em")
            obs = ant.get("observacao", "")
            if situacao == NAO_DETECTADO:
                situacao = "aberto"
                obs = (obs + f" Detectado de novo em {hoje}.").strip()
        else:
            while f"A{prox:03d}" in ids:
                prox += 1
            ident = f"A{prox:03d}"
            ids.add(ident)
            prox += 1
            situacao, criado, obs = "aberto", hoje, ""
        saida.append({
            "id": ident, "chave": ch, "regra": i.regra,
            "tipo": "passagem" if i.regra in REGRAS_PASSAGEM else "conflito",
            "disciplinas": i.disciplinas, "gravidade": i.gravidade, "pavimento": i.pavimento,
            "E": None if utm[0] is None else round(utm[0], 3),
            "N": None if utm[1] is None else round(utm[1], 3),
            "cota": None if utm[2] is None else round(utm[2], 3),
            "torre": "01 (bloco tipo, repete nas 7)" if i.regra != "cota_terraplanagem" else "",
            "aba": aba, "cena": [round(v, 3) for v in cena],
            "ponto_local": [round(v, 3) for v in i.ponto],
            "descricao": i.descricao, "sugestao": i.sugestao, "situacao": situacao,
            "observacao": obs, "criado_em": criado, "elementos": i.elementos, "tipos": i.tipos, "valor": i.valor,
        })
    # manuais são mantidos; automáticos que não apareceram de novo ficam "não detectado"
    # (a numeração nunca é reaproveitada e a situação "resolvido" dada pela equipe é respeitada).
    for a in anteriores:
        if a.get("manual"):
            saida.append(a)
        elif a["id"] not in usados_hist:
            if a.get("situacao") not in ("resolvido", NAO_DETECTADO):
                quando = rotulo_processamento or hoje
                a = {**a, "situacao": NAO_DETECTADO,
                     "observacao": (a.get("observacao", "") + f" Não detectado no processamento de {quando}.").strip()}
            a.setdefault("tipo", "passagem" if a.get("regra") in REGRAS_PASSAGEM else "conflito")
            saida.append(a)
    saida.sort(key=lambda a: a["id"])
    return saida


def ler(caminho: Path) -> list[dict]:
    if caminho.exists():
        return json.loads(caminho.read_text(encoding="utf-8"))
    return []


def gravar(caminho: Path, apontamentos: list[dict]):
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(json.dumps(apontamentos, ensure_ascii=False, indent=1), encoding="utf-8")
