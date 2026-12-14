"""Ponta a ponta: gera os IFC de exemplo, processa e usa a API."""
import importlib
import io
import json
import os
import time

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="module")
def cliente(tmp_path_factory):
    os.environ["COMPAT_DADOS"] = str(tmp_path_factory.mktemp("dados"))
    os.environ["COMPAT_SENHA"] = "teste"
    import app.main as m
    importlib.reload(m)
    # a saída versionada traz os apontamentos do projeto real; o teste começa do zero com o exemplo
    (m.SAIDA / "apontamentos.json").write_text("[]", encoding="utf-8")
    return TestClient(m.app), m


def test_login_obrigatorio(cliente):
    c, _ = cliente
    assert c.get("/api/painel").status_code == 401
    assert c.post("/api/login", json={"senha": "errada"}).status_code == 401
    assert c.post("/api/login", json={"senha": "teste"}).status_code == 200
    assert c.get("/api/painel").status_code == 200


def test_upload_classifica(cliente):
    c, _ = cliente
    r = c.post("/api/arquivos", files=[("arquivos", ("PRESS134-MOD-FED-ELE-BLOCO 12PAV_GO_BP_02.ifc", io.BytesIO(b"ISO-10303-21;"), "application/octet-stream"))])
    a = r.json()[0]
    assert (a["disciplina"], a["formato"], a["revisao"]) == ("ELE", "IFC", "R02")
    c.delete("/api/arquivos/PRESS134-MOD-FED-ELE-BLOCO 12PAV_GO_BP_02.ifc")


def test_processar_exemplo_e_apontamentos(cliente):
    c, m = cliente
    m._processar(True)  # síncrono no teste
    p = c.get("/api/processamento").json()
    assert p["situacao"] == "concluído", p
    apts = c.get("/api/apontamentos").json()
    regras_vistas = {a["regra"] for a in apts}
    assert {"furo_parede", "embutido_parede", "furo_laje", "ele_x_hid", "cruzamento_laje", "cota_terraplanagem"} <= regras_vistas
    assert apts[0]["id"] == "A001"
    r = c.patch(f"/api/apontamentos/{apts[0]['id']}", json={"situacao": "em análise"})
    assert r.json()["situacao"] == "em análise"
    # reprocessar mantém numeração e situação
    m._processar(True)
    apts2 = c.get("/api/apontamentos").json()
    assert len(apts2) == len(apts)
    assert next(a for a in apts2 if a["id"] == apts[0]["id"])["situacao"] == "em análise"
    q = c.get("/api/quantitativos").json()
    assert "Quantitativos_Hidrossanitaria_QD24.xlsx" in q["planilhas"]
    hid = q["disciplinas"]["hidrossanitaria"]
    # o duplicado "NãoUsar" (Ø50, 34 m) não entra: só uma prumada de água Ø50
    assert next(l for l in hid if l["item"].endswith("Ø50 mm"))["por_torre"] == pytest.approx(34.0, abs=0.1)
    assert c.get("/saida/arquitetura.json").status_code == 200


def test_xlsx_tem_formula_para_7_torres(cliente):
    _, m = cliente
    from openpyxl import load_workbook
    wb = load_workbook(m.SAIDA / "Quantitativos_Eletrica_QD24.xlsx")
    ws = wb.active
    assert ws["B2"].value == 7 and ws["E5"].value == "=D5*$B$2"


def test_documentos_vencimento(cliente):
    c, _ = cliente
    hoje = time.strftime("%Y-%m-%d")
    d = c.post("/api/documentos", json={"tipo": "Alvará", "descricao": "Alvará de construção", "validade": hoje}).json()
    assert d["alerta"] == "a vencer"
    assert c.get("/api/painel").json()["documentos_alerta"]


def test_config_valida(cliente):
    c, _ = cliente
    assert c.put("/api/config/regras", json={"x": 1}).status_code == 400
    cfg = c.get("/api/config").json()
    assert c.put("/api/config/regras", json=cfg["regras"]).status_code == 200
