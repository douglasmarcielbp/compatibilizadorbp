"""Lista numerada de apontamentos (A001...), preservando a situação dos já existentes."""
from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path

import numpy as np

from .coordenadas import ifc_para_cena, local_para_utm, pavimento_por_cota
from .regras import Interferencia

ABA_POR_REGRA = {
    "cota_terraplanagem": "implantacao",
    "vao_sem_esquadria": "arquitetura", "vao_diferente": "arquitetura",
    "esquadria_sem_vao": "arquitetura", "parede_arq_x_est": "arquitetura",
    "cruzamento_laje": "eletrica",
}
ABA_POR_DISCIPLINA = {"Hidrossanitária": "hidrossanitaria", "Elétrica": "eletrica",
                      "Climatização": "climatizacao", "GLP": "glp", "Arquitetura": "arquitetura"}


def _chave(i: Interferencia) -> str:
    base = i.regra + "|" + "|".join(sorted(i.elementos)) + "|" + ",".join(f"{v:.1f}" for v in i.ponto)
    return hashlib.sha1(base.encode()).hexdigest()[:12]


def montar(interferencias: list[Interferencia], centro, torre_ref: dict | None,
           anteriores: list[dict] | None = None, origem_implantacao=None,
           pavimentos: list[dict] | None = None) -> list[dict]:
    """Converte interferências em apontamentos.

    Pontos de regras do bloco tipo estão em IFC local: a localização (E, N, cota) é calculada
    para a torre de referência (bloco 01), já que as 7 torres são iguais.
    """
    antigos = {a.get("chave"): a for a in (anteriores or [])}
    usados = {a["id"] for a in (anteriores or [])}
    prox = max([int(a["id"][1:]) for a in (anteriores or []) if a.get("id", "A")[1:].isdigit()] + [0]) + 1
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
            if pavimentos:  # pavimento pela cota do ponto, não pelo elemento (prumadas cruzam vários)
                i.pavimento = pavimento_por_cota(i.ponto[2], pavimentos)
        aba = ABA_POR_REGRA.get(i.regra) or ABA_POR_DISCIPLINA.get(i.disciplinas[0]) or "hidrossanitaria"
        ant = antigos.get(ch)
        if ant:
            ident, situacao, criado = ant["id"], ant.get("situacao", "aberto"), ant.get("criado_em")
            obs = ant.get("observacao", "")
        else:
            while f"A{prox:03d}" in usados:
                prox += 1
            ident = f"A{prox:03d}"
            usados.add(ident)
            prox += 1
            situacao, criado, obs = "aberto", date.today().isoformat(), ""
        saida.append({
            "id": ident, "chave": ch, "regra": i.regra, "disciplinas": i.disciplinas,
            "gravidade": i.gravidade, "pavimento": i.pavimento,
            "E": None if utm[0] is None else round(utm[0], 3),
            "N": None if utm[1] is None else round(utm[1], 3),
            "cota": None if utm[2] is None else round(utm[2], 3),
            "torre": "01 (bloco tipo, repete nas 7)" if i.regra != "cota_terraplanagem" else "",
            "aba": aba, "cena": [round(v, 3) for v in cena],
            "descricao": i.descricao, "sugestao": i.sugestao, "situacao": situacao,
            "observacao": obs, "criado_em": criado, "elementos": i.elementos, "valor": i.valor,
        })
    # apontamentos manuais são mantidos; os automáticos que deixaram de ser detectados
    # ficam no histórico como resolvidos (a numeração nunca é reaproveitada).
    atuais = {a["chave"] for a in saida}
    for a in anteriores or []:
        if a.get("manual"):
            saida.append(a)
        elif a.get("chave") not in atuais:
            if a.get("situacao") != "resolvido":
                a = {**a, "situacao": "resolvido",
                     "observacao": (a.get("observacao", "") + " Não detectado no processamento de "
                                    + date.today().isoformat() + ".").strip()}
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
