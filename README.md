# Compatibilizador BP

Compatibilizador de projetos de edifícios residenciais da **BP Incorporadora**, rodando no navegador.
Primeiro empreendimento: **QD24 Querência** (Royal / Gran Caribe, GA 018, Águas Lindas de Goiás):
7 torres iguais, 12 pavimentos, piso a piso 2,70 m, paredes de concreto, radier com estacas.

O processamento é código comum (leitura de arquivos, geometria e regras), sem IA.

## Estrutura

| Pasta | O que tem |
|---|---|
| `pipeline/` | Scripts Python: leitura de IFC (ifcopenshell), DWG (LibreDWG `dwgread`), DXF (ezdxf) e PDF (PyMuPDF), coordenadas, regras de compatibilização, apontamentos, quantitativos (openpyxl) e formato binário leve para o navegador. |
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

# 2) pipeline com os arquivos reais (caminhos em projetos/qd24/config.json: "arquivos", "estrutura", "arquitetura_pdf")
#    precisa do dwgread (LibreDWG 0.13) no PATH ou em LIBREDWG_DWGREAD; IFC grandes ficam em cache (projetos/qd24/cache/)
python -m pipeline.processar qd24                    # grava em projetos/qd24/saida (vai para a demo pública)
python -m pipeline.processar qd24 --saida /tmp/real  # grava fora do repositório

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

- UTM SIRGAS 2000 fuso 22S (E, N) e cota real. As 7 torres de `predios.json` saem do bloco "BLOCO 12 PAV GO" do DWG de pavimentação (`PRJ_PAV_EXE_ROYAL-CARIBE`, confere com o de drenagem): o ponto de inserção é a **origem do IFC** (`"referencia": "origem_ifc"`), o ângulo é 131,02° ou 311,02° e a cota de piso do térreo vem da camada NUMERAÇÃO BLOCOS (1162,40 a 1165,20). A cota de terraplanagem dos platôs ainda não foi preenchida.
- O bloco tipo (estrutura, arquitetura e instalações) é repetido nas 7 posições.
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
| `vao_diferente` / `esquadria_sem_vao` | Vão da planta de fôrma × esquadria da planta de arquitetura (largura nominal + folga: porta 4 a 10 cm, janela −1 a +4 cm). |
| `parede_arq_x_est` | Trecho de parede que só existe na arquitetura ou só na fôrma. |
| `glp_x_ele`, `glp_x_hid`, `cli_x_ele` | Folga entre GLP, elétrica, hidráulica e climatização (GLP: 5 cm da elétrica e 3 cm dos demais, a confirmar com a NBR 15526 e o projetista). |
| `furo_x_barra` | Passagem (furo em parede ou laje) cujo tubo cruza uma barra de reforço das pranchas de armação. |
| `furo_sem_reforco` | Furo a partir de Ø50 na parede ou Ø75 na laje sem barra de reforço desenhada a até 30 cm, onde a armação foi posicionada (há tela por perto). Critério em `tolerancias.furo_reforco`, a confirmar com o projetista (NBR 16055). |

Detecções repetidas no mesmo ponto em planta (pavimento tipo, prumadas) viram um apontamento só, com a lista de pavimentos na descrição. Tubo e conexão da mesma rede no mesmo ponto (ex.: esgoto Ø100 e a redução Ø75, tubo GASPEX e conexão MAYGAS) também viram um só (até 30 cm; nas regras de furo, só no mesmo furo, até 6 cm); o apontamento antigo que foi juntado fica resolvido com a referência ("Juntado ao A0xx"). Eletroduto embutido em parede e laje de concreto é o padrão do sistema construtivo: entra como indicador em metros no quantitativo, não como apontamento.

Os tubos "NãoUsar" (duplicados do modelo) ficam fora das regras e dos quantitativos.
Diâmetros: hidrossanitária Ø = √(4A/π)·1000/3,28084; elétrica Ø = √(4A/π)·1000; ambos arredondados ao comercial; PEAD 111 → 110.

Apontamentos são numerados (A001…), guardam situação e observação entre processamentos, e os que deixam de ser detectados ficam como resolvidos no histórico.

## Publicação

- **GitHub Pages** (demonstração): `.github/workflows/pages.yml` publica o visualizador com `saida/`. Ative em *Settings → Pages → Source: GitHub Actions*.
- **Render** (sistema completo): `render.yaml` + `Dockerfile`, senha em `COMPAT_SENHA`, disco persistente em `/dados`.

## Situação atual

Pronto: pipeline IFC (qualquer disciplina vira camada 3D), DXF de terraplanagem, PDF de implantação, regras acima, apontamentos, quantitativos com xlsx (coluna de fórmula para as 7 torres), visualizador com abas, seletor de pavimento, corte a 1,20 m com poché, medir distância e área, hover, lista de apontamentos que leva ao ponto, e sistema web completo com envio e classificação de arquivos e processamento em segundo plano.

Com os arquivos reais do QD24 (dezembro/2026):

- **Estrutura**: paredes das plantas de fôrma P05 (térreo), P06 (tipo, 2º ao 11º), P07 (12º) e P08 (platibanda), lidas como pares de linhas paralelas da camada FO-PAREDE (desenho em cm; o INSUNITS do arquivo diz metros, errado); lajes pelo contorno da LAJTIP P09 menos os vazios (FO-VAZIO). Alinhamento com o IFC conferido pelas prumadas de hidro passando nos shafts. Concreto medido × tabela da prancha CONV P03: paredes −7% (563,5 m³ por torre na tabela), lajes −4% (260,9 m³).
- **Armação** (aba própria): pranchas de armação das paredes (TERR P11–P14, TIPO P15–P18, COBE P19–P22, PLAT P23–P24). Cada parede PAR.NN tem as vistas de fôrma, distribuição das telas e armaduras complementares; a etiqueta PAR.NN da planta de fôrma (com a seta) acha a parede, e o encaixe da vista na parede é pelas aberturas. As telas viram a malha Q113 real (10 × 10 cm) recortada nos vãos; as barras complementares entram com o diâmetro da legenda. Paredes que não encaixam aparecem no aviso da aba e no log. A relação de aço vem das legendas das vistas ("4 N1 Ø10.0 C=265": quantidade × comprimento × "(Nx)" × pavimentos), não do desenho das barras, e é conferida no quantitativo com o quadro de aço da P03 (por bitola, para a torre) e com os resumos por pavimento das pranchas CORT P29–P32 (`armacao.tabela_aco_paredes` e `tabela_aco_pavimentos` em config.json). A fôrma medida também é conferida com o quadro da P03 (`estrutura.tabela_forma_m2`). Lajes: telas inferiores (P01…), superiores (N…, e as TS em L com a aba descendo na parede mais próxima) e reforços inferiores das pranchas LAJTIP P09 (2º ao 12º) e LAJCOB P10 (cobertura); cada planta da prancha é alinhada pelo canto das paredes (ou, sem paredes desenhadas, pelo canto das telas menos 2,5 cm).
- **Arquitetura**: sem IFC (só .rvt). Ambientes (nome e área) e esquadrias (código, largura, altura, peitoril) lidos da planta baixa em PDF (P02, 1:50) e encaixados nos vãos da fôrma; vergas e peitoris completam as paredes de concreto.
- **Visualização da armação**: cada bitola tem uma cor (legenda na aba) e uma camada própria; de longe as telas aparecem como painéis semitransparentes e os fios reais surgem ao aproximar (ou sempre, marcando "Malha real também de longe"); clicar numa barra ou tela seleciona a parede PAR.NN (ou a laje) e "Isolar seleção" mostra só ela, assim como o filtro de parede ao lado do pavimento (Esc volta a mostrar tudo); o corte horizontal tem altura ajustável de 0 a 3 m.
- **Instalações**: IFC de hidrossanitária, elétrica, climatização e GLP.
- Pendentes: cota de terraplanagem dos platôs, fundação (MF 2186: estacas e blocos), elevador acima da cobertura, dois DWG de infraestrutura que o LibreDWG não abre (pedir em DXF).

Os dados em `projetos/qd24/saida/` (demo do GitHub Pages) são os do **projeto real** do QD24 (decisão do Douglas, dezembro/2026, mesmo com o repositório público). Para regenerar: `python -m pipeline.processar qd24` com os arquivos em `entrada/`.

## Regras de trabalho

- Validar cada aba com screenshot automático antes de publicar: `node ferramentas/screenshots.js`.
- Pedir aos projetistas o **IFC exportado do Revit com coordenadas compartilhadas**.
- Os nomes de arquivo e camada específicos do QD24 ficam em `config.json` e `dados/regras.json`, não no código.
