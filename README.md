# Compatibilizador BP

Compatibilizador de projetos de edifícios residenciais da **BP Incorporadora**, rodando no navegador.
Primeiro empreendimento: **QD24 Querência** (Royal / Gran Caribe, GA 018, Águas Lindas de Goiás):
7 torres iguais, 12 pavimentos, piso a piso 2,70 m, paredes de concreto, radier com estacas.

O processamento é código comum (leitura de arquivos, geometria e regras), sem IA.

## Estrutura

| Pasta | O que tem |
|---|---|
| `pipeline/` | Scripts Python: leitura de IFC (ifcopenshell), DXF (ezdxf) e PDF (PyMuPDF), coordenadas, regras de compatibilização, apontamentos, quantitativos (openpyxl) e formato binário leve para o navegador. |
| `viewer/index.html` | Visualizador 3D (three.js r147 UMD, OrbitControls, sem build), uma aba por disciplina. |
| `app/` | API FastAPI do sistema completo (`uvicorn app.main:app`). |
| `web/` | Interface do sistema: Painel, Arquivos, Modelo 3D, Apontamentos, Quantitativos, Documentos, Configurações. |
| `projetos/qd24/` | `config.json` (pavimentos, centro local, tolerâncias, correções de cota), `predios.json` (inserção das torres) e `saida/` (dados processados). |
| `dados/regras.json` | Disciplinas e padrões de classificação por nome, revisão, gravidades, situações, tipos de documento. |

Os arquivos de entrada (IFC, DWG, DXF, PDF) **não vão para o repositório**; ficam em `projetos/<empreendimento>/entrada/` (ignorada pelo git). Só os dados processados de `saida/` são versionados.

## Como rodar

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

# 1) pipeline com os dados de EXEMPLO (gera IFC/DXF sintéticos do bloco tipo e processa)
python -m pipeline.processar qd24 --exemplo

# 2) pipeline com os arquivos reais (caminhos em projetos/qd24/config.json -> "arquivos")
python -m pipeline.processar qd24

# 3) só o visualizador
python -m http.server 8765
#   abrir http://localhost:8765/viewer/index.html?dados=../projetos/qd24/saida/

# 4) sistema completo
COMPAT_SENHA=minhasenha uvicorn app.main:app --reload
#   abrir http://localhost:8000

# testes
pip install pytest httpx && python -m pytest -q
```

## Coordenadas

- UTM SIRGAS (E, N) e cota real (≈ 1160 m). Cada torre tem ponto de inserção, ângulo (131° ou 311°) e cotas de piso da arquitetura e da terraplanagem em `predios.json`.
- O modelo de arquitetura é um bloco tipo repetido nas 7 posições.
- IFC → cena: ponto (x, y, z) vai para (x − cx, z, −(y − cy)), com centro local `cI = (−1,1229; 0,2713)`.
- Matriz do ifcopenshell é column-major: `reshape(4,4).T` (`pipeline/coordenadas.py`).
- Pavimentos: Térreo 0,10; Tipo 2,80; do 3º ao 12º somando 2,70; cobertura 32,50. O pavimento de cada elemento é atribuído **pela cota**, não pelo nível do IFC (o modelo elétrico vem deslocado em um nível).

## Regras implementadas (`pipeline/regras.py`)

| Regra | O que confere |
|---|---|
| `furo_parede` / `furo_laje` | Tubo ou eletroduto atravessando parede de concreto ou laje: passagem necessária. |
| `embutido_parede` / `embutido_laje` | Tubo correndo dentro do concreto (ou terminando dentro dele). Eletroduto embutido na laje vira indicador em metros no quantitativo. |
| `ele_x_hid` | Elétrica × hidráulica: colisão ou folga abaixo da mínima (distância exata entre eixos). |
| `cruzamento_laje` | Eletrodutos se cruzando dentro da laje. |
| `folga_prumadas` | Prumadas verticais com folga abaixo da mínima. |
| `cota_terraplanagem` | Diferença entre piso da arquitetura e terraplanagem, por bloco e por equipamento de lazer. |
| `vao_diferente` / `vao_sem_esquadria` | Vãos da estrutura contra esquadrias do IFC (pronto, aguardando os DWG de fôrma). |

Os tubos "NãoUsar" (duplicados do modelo) ficam fora das regras e dos quantitativos.
Diâmetros: hidrossanitária Ø = √(4A/π)·1000/3,28084; elétrica Ø = √(4A/π)·1000; ambos arredondados ao comercial; PEAD 111 → 110.

Apontamentos são numerados (A001…), guardam situação e observação entre processamentos, e os que deixam de ser detectados ficam como resolvidos no histórico.

## Publicação

- **GitHub Pages** (demonstração): `.github/workflows/pages.yml` publica o visualizador com `saida/`. Ative em *Settings → Pages → Source: GitHub Actions*.
- **Render** (sistema completo): `render.yaml` + `Dockerfile`, senha em `COMPAT_SENHA`, disco persistente em `/dados`.

## Situação atual

Pronto: pipeline IFC (qualquer disciplina vira camada 3D), DXF de terraplanagem, PDF de implantação, regras acima, apontamentos, quantitativos com xlsx (coluna de fórmula para as 7 torres), visualizador com abas, seletor de pavimento, corte a 1,20 m com poché, medir distância e área, hover, lista de apontamentos que leva ao ponto, e sistema web completo com envio e classificação de arquivos e processamento em segundo plano.

Aguardando os arquivos reais dos projetistas: estrutura (DWG P05–P33 de paredes e MF2186 de fundação, via LibreDWG/ezdxf), climatização (IFC e DWG CLI-01), sondagem SPT, pisos por ambiente, portas com giro real, passeio em primeira pessoa e drenagem. Os dados em `saida/` hoje são **de exemplo**, e as coordenadas de `predios.json` também.

## Regras de trabalho

- Validar cada aba com screenshot automático antes de publicar: `node ferramentas/screenshots.js`.
- Pedir aos projetistas o **IFC exportado do Revit com coordenadas compartilhadas**.
- Os nomes de arquivo e camada específicos do QD24 ficam em `config.json` e `dados/regras.json`, não no código.
