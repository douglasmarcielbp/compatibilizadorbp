"""Sistema completo do Compatibilizador BP (FastAPI).

Rodar:  uvicorn app.main:app --reload
Variáveis:
  COMPAT_SENHA      senha de acesso (sem ela, o sistema fica aberto — só para uso local)
  COMPAT_DADOS      pasta persistente (Render: /dados). Padrão: ./dados
  COMPAT_EMPREENDIMENTO  código do empreendimento (padrão: qd24)
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import shutil
import threading
import time
import traceback
from datetime import date, datetime
from pathlib import Path

from fastapi import BackgroundTasks, Body, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from pipeline.config import RAIZ, carregar

from .classificador import classificar

SENHA = os.environ.get("COMPAT_SENHA", "")
DADOS = Path(os.environ.get("COMPAT_DADOS", RAIZ / "dados"))
CODIGO = os.environ.get("COMPAT_EMPREENDIMENTO", "qd24")
DADOS.mkdir(parents=True, exist_ok=True)

# Pasta do empreendimento em uso: copia a configuração do repositório para o disco persistente na 1ª vez.
PASTA_EMP = DADOS / "projetos" / CODIGO
if not (PASTA_EMP / "config.json").exists():
    origem = RAIZ / "projetos" / CODIGO
    PASTA_EMP.mkdir(parents=True, exist_ok=True)
    for nome in ("config.json", "predios.json", "predios_exemplo.json"):
        if (origem / nome).exists():
            shutil.copy(origem / nome, PASTA_EMP / nome)
    if (origem / "saida").exists():
        shutil.copytree(origem / "saida", PASTA_EMP / "saida", dirs_exist_ok=True)
REGRAS = DADOS / "regras.json"
if not REGRAS.exists():
    shutil.copy(RAIZ / "dados" / "regras.json", REGRAS)
SISTEMA = DADOS / "sistema.json"
ENTRADA = PASTA_EMP / "entrada"
SAIDA = PASTA_EMP / "saida"
ENTRADA.mkdir(parents=True, exist_ok=True)
SAIDA.mkdir(parents=True, exist_ok=True)

_trava = threading.Lock()


def _ler(p: Path, padrao):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return padrao


def _gravar(p: Path, dados):
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def sistema() -> dict:
    s = _ler(SISTEMA, {})
    s.setdefault("arquivos", [])
    s.setdefault("documentos", [])
    s.setdefault("processamento", {"situacao": "parado", "log": []})
    return s


def salvar_sistema(s: dict):
    with _trava:
        _gravar(SISTEMA, s)


app = FastAPI(title="Compatibilizador BP", docs_url="/api/docs", openapi_url="/api/openapi.json")

# ------------------------------------------------------------------ autenticação simples por senha


def _token() -> str:
    return hmac.new(SENHA.encode(), b"compat-bp", hashlib.sha256).hexdigest()


ABERTOS = ("/api/login", "/login", "/web/estilo.css", "/web/marca.svg", "/saude")


@app.middleware("http")
async def autenticar(request: Request, call_next):
    if SENHA and not request.url.path.startswith(ABERTOS):
        if not hmac.compare_digest(request.cookies.get("compat", ""), _token()):
            if request.url.path.startswith("/api/"):
                return JSONResponse({"detail": "Acesso restrito: faça login."}, status_code=401)
            return RedirectResponse("/login")
    return await call_next(request)


@app.post("/api/login")
def login(dados: dict = Body(...)):
    if not SENHA or hmac.compare_digest(str(dados.get("senha", "")), SENHA):
        r = JSONResponse({"ok": True})
        if SENHA:
            r.set_cookie("compat", _token(), httponly=True, samesite="lax", max_age=60 * 60 * 24 * 30)
        return r
    raise HTTPException(401, "Senha incorreta.")


@app.get("/login")
def pagina_login():
    return FileResponse(RAIZ / "web" / "login.html")


@app.get("/saude")
def saude():
    return {"ok": True}


# ------------------------------------------------------------------ painel


@app.get("/api/painel")
def painel():
    emp = carregar(PASTA_EMP)
    apts = _ler(SAIDA / "apontamentos.json", [])
    por_sit, por_grav, por_disc = {}, {}, {}
    for a in apts:
        por_sit[a["situacao"]] = por_sit.get(a["situacao"], 0) + 1
        if a["situacao"] in ("aberto", "em análise") and a.get("tipo", "conflito") == "conflito":
            por_grav[a["gravidade"]] = por_grav.get(a["gravidade"], 0) + 1
        for d in a.get("disciplinas", []):
            por_disc[d] = por_disc.get(d, 0) + 1
    s = sistema()
    docs = [_doc_com_situacao(d) for d in s["documentos"]]
    return {
        "empreendimento": emp.config, "torres": emp.torres, "resumo": _ler(SAIDA / "resumo.json", {}),
        "apontamentos": {"total": len(apts), "por_situacao": por_sit, "abertos_por_gravidade": por_grav,
                         "por_disciplina": por_disc},
        "arquivos": len(s["arquivos"]), "processamento": s["processamento"],
        "documentos_alerta": [d for d in docs if d["alerta"] in ("vencido", "a vencer")],
    }


# ------------------------------------------------------------------ arquivos


@app.get("/api/arquivos")
def listar_arquivos():
    return sistema()["arquivos"]


@app.post("/api/arquivos")
async def enviar_arquivos(arquivos: list[UploadFile] = File(...)):
    regras = _ler(REGRAS, {})
    s = sistema()
    novos = []
    for up in arquivos:
        nome = Path(up.filename or "arquivo").name
        destino = ENTRADA / nome
        with open(destino, "wb") as f:
            shutil.copyfileobj(up.file, f)
        info = classificar(destino, regras, nome)
        info.update({"tamanho": destino.stat().st_size, "enviado_em": datetime.now().isoformat(timespec="seconds")})
        s["arquivos"] = [a for a in s["arquivos"] if a["nome"] != nome] + [info]
        novos.append(info)
    salvar_sistema(s)
    return novos


@app.patch("/api/arquivos/{nome}")
def editar_arquivo(nome: str, dados: dict = Body(...)):
    s = sistema()
    for a in s["arquivos"]:
        if a["nome"] == nome:
            for k in ("disciplina", "revisao"):
                if k in dados:
                    a[k] = dados[k]
                    a["origem_classificacao"] = "manual"
            salvar_sistema(s)
            return a
    raise HTTPException(404, "Arquivo não encontrado.")


@app.delete("/api/arquivos/{nome}")
def remover_arquivo(nome: str):
    s = sistema()
    s["arquivos"] = [a for a in s["arquivos"] if a["nome"] != nome]
    p = ENTRADA / Path(nome).name
    if p.exists():
        p.unlink()
    salvar_sistema(s)
    return {"ok": True}


# ------------------------------------------------------------------ processamento em segundo plano

MAPA_PIPELINE = {("ARQ", "IFC"): "arquitetura", ("HID", "IFC"): "hidrossanitaria", ("ELE", "IFC"): "eletrica",
                 ("CLI", "IFC"): "climatizacao", ("GLP", "IFC"): "glp",
                 ("IMP", "DXF"): "terraplanagem", ("IMP", "PDF"): "implantacao_pdf"}


def _mais_recentes(arquivos: list[dict]) -> dict:
    """Para cada (disciplina, formato), o arquivo da maior revisão."""
    escolhidos: dict = {}
    for a in arquivos:
        chave = (a["disciplina"], a["formato"])
        if chave not in escolhidos or a["revisao"] >= escolhidos[chave]["revisao"]:
            escolhidos[chave] = a
    return escolhidos


def _processar(exemplo: bool):
    from app.ifc_generico import ifc_para_camada
    from pipeline.processar import processar

    s = sistema()
    log = []

    def registrar(msg):
        log.append(f"{time.strftime('%H:%M:%S')} {msg}")
        s2 = sistema()
        s2["processamento"].update({"situacao": "processando", "log": log[-200:]})
        salvar_sistema(s2)

    try:
        registrar("Início do processamento")
        escolhidos = _mais_recentes(s["arquivos"])
        mapa = {}
        for (disc, fmt), a in escolhidos.items():
            chave = MAPA_PIPELINE.get((disc, fmt))
            if chave:
                mapa[chave] = ENTRADA / a["nome"]
        resumo = processar(PASTA_EMP, exemplo=exemplo, arquivos=None if exemplo else mapa, log=registrar)
        emp = carregar(PASTA_EMP)
        for (disc, fmt), a in escolhidos.items():
            if fmt == "IFC" and (disc, fmt) not in MAPA_PIPELINE:
                registrar(f"IFC genérico: {a['nome']} → camada {disc}")
                ifc_para_camada(emp, ENTRADA / a["nome"], disc)
        usados = {Path(p["arquivo"]).name for p in emp.config.get("estrutura", {}).get("plantas", [])}
        usados |= {Path(a).name for g in emp.config.get("armacao", {}).get("paredes", []) for a in g.get("pranchas", [])}
        for a in s["arquivos"]:
            if a["formato"] == "DWG" and a["nome"] not in usados:
                registrar(f"DWG {a['nome']}: guardado; só as plantas de fôrma e as pranchas de armação listadas em config.json entram no 3D.")
        s2 = sistema()
        s2["processamento"] = {"situacao": "concluído", "log": log[-200:], "fim": datetime.now().isoformat(timespec="seconds"),
                               "resumo": resumo}
        salvar_sistema(s2)
    except Exception as e:  # noqa: BLE001
        log.append(traceback.format_exc())
        s2 = sistema()
        s2["processamento"] = {"situacao": "erro", "erro": str(e), "log": log[-200:]}
        salvar_sistema(s2)


@app.post("/api/processar")
def iniciar_processamento(tarefas: BackgroundTasks, exemplo: bool = False):
    s = sistema()
    if s["processamento"].get("situacao") == "processando":
        raise HTTPException(409, "Já existe um processamento em andamento.")
    s["processamento"] = {"situacao": "processando", "inicio": datetime.now().isoformat(timespec="seconds"), "log": []}
    salvar_sistema(s)
    tarefas.add_task(_processar, exemplo)
    return {"ok": True}


@app.get("/api/processamento")
def situacao_processamento():
    return sistema()["processamento"]


# ------------------------------------------------------------------ apontamentos


@app.get("/api/apontamentos")
def listar_apontamentos():
    return _ler(SAIDA / "apontamentos.json", [])


@app.patch("/api/apontamentos/{ident}")
def editar_apontamento(ident: str, dados: dict = Body(...)):
    regras = _ler(REGRAS, {})
    apts = _ler(SAIDA / "apontamentos.json", [])
    for a in apts:
        if a["id"] == ident:
            if "situacao" in dados:
                if dados["situacao"] not in regras.get("situacoes", ["aberto", "em análise", "resolvido"]):
                    raise HTTPException(400, "Situação inválida.")
                a["situacao"] = dados["situacao"]
            for k in ("observacao", "gravidade", "sugestao", "responsavel"):
                if k in dados:
                    a[k] = dados[k]
            a["atualizado_em"] = datetime.now().isoformat(timespec="seconds")
            with _trava:
                _gravar(SAIDA / "apontamentos.json", apts)
            return a
    raise HTTPException(404, "Apontamento não encontrado.")


@app.post("/api/apontamentos")
def criar_apontamento(dados: dict = Body(...)):
    apts = _ler(SAIDA / "apontamentos.json", [])
    prox = max([int(a["id"][1:]) for a in apts if a["id"][1:].isdigit()] + [0]) + 1
    a = {"id": f"A{prox:03d}", "manual": True, "regra": "manual", "disciplinas": dados.get("disciplinas", []),
         "gravidade": dados.get("gravidade", "média"), "pavimento": dados.get("pavimento", ""),
         "E": dados.get("E"), "N": dados.get("N"), "cota": dados.get("cota"), "aba": dados.get("aba", "arquitetura"),
         "cena": dados.get("cena", [0, 0, 0]), "descricao": dados.get("descricao", ""),
         "sugestao": dados.get("sugestao", ""), "situacao": "aberto", "observacao": "",
         "criado_em": date.today().isoformat(), "elementos": []}
    if not a["descricao"]:
        raise HTTPException(400, "Descreva o apontamento.")
    apts.append(a)
    with _trava:
        _gravar(SAIDA / "apontamentos.json", apts)
    return a


# ------------------------------------------------------------------ quantitativos


@app.get("/api/quantitativos")
def quantitativos():
    q = _ler(SAIDA / "quantitativos.json", {"num_torres": 7, "disciplinas": {}})
    q["planilhas"] = sorted(p.name for p in SAIDA.glob("Quantitativos_*.xlsx"))
    return q


# ------------------------------------------------------------------ documentos (alvará, SPT, licenças, ARTs, habite-se)


def _doc_com_situacao(d: dict) -> dict:
    dias_aviso = _ler(REGRAS, {}).get("aviso_vencimento_dias", 30)
    d = dict(d)
    d["alerta"] = "sem validade"
    if d.get("validade"):
        dias = (date.fromisoformat(d["validade"]) - date.today()).days
        d["dias_para_vencer"] = dias
        d["alerta"] = "vencido" if dias < 0 else ("a vencer" if dias <= dias_aviso else "válido")
    return d


@app.get("/api/documentos")
def listar_documentos():
    return [_doc_com_situacao(d) for d in sistema()["documentos"]]


@app.post("/api/documentos")
def criar_documento(dados: dict = Body(...)):
    if not dados.get("tipo") or not dados.get("descricao"):
        raise HTTPException(400, "Informe tipo e descrição.")
    if dados.get("validade"):
        date.fromisoformat(dados["validade"])
    s = sistema()
    d = {"id": int(time.time() * 1000), "tipo": dados["tipo"], "descricao": dados["descricao"],
         "numero": dados.get("numero", ""), "emissao": dados.get("emissao", ""), "validade": dados.get("validade", ""),
         "arquivo": dados.get("arquivo", "")}
    s["documentos"].append(d)
    salvar_sistema(s)
    return _doc_com_situacao(d)


@app.delete("/api/documentos/{ident}")
def remover_documento(ident: int):
    s = sistema()
    s["documentos"] = [d for d in s["documentos"] if d["id"] != ident]
    salvar_sistema(s)
    return {"ok": True}


# ------------------------------------------------------------------ configurações


@app.get("/api/config")
def ler_config():
    return {"empreendimento": _ler(PASTA_EMP / "config.json", {}), "predios": _ler(PASTA_EMP / "predios.json", {}),
            "regras": _ler(REGRAS, {})}


@app.put("/api/config/{qual}")
def salvar_config(qual: str, dados: dict = Body(...)):
    destinos = {"empreendimento": PASTA_EMP / "config.json", "predios": PASTA_EMP / "predios.json", "regras": REGRAS}
    if qual not in destinos:
        raise HTTPException(404, "Configuração desconhecida.")
    if qual == "empreendimento" and not isinstance(dados.get("pavimentos"), list):
        raise HTTPException(400, "A configuração precisa da lista de pavimentos.")
    if qual == "regras" and not isinstance(dados.get("disciplinas"), list):
        raise HTTPException(400, "As regras precisam da lista de disciplinas.")
    with _trava:
        _gravar(destinos[qual], dados)
    return {"ok": True}


# ------------------------------------------------------------------ arquivos estáticos

app.mount("/saida", StaticFiles(directory=SAIDA), name="saida")
app.mount("/viewer", StaticFiles(directory=RAIZ / "viewer", html=True), name="viewer")
app.mount("/web", StaticFiles(directory=RAIZ / "web"), name="web")


@app.get("/")
def inicio():
    return FileResponse(RAIZ / "web" / "index.html")
