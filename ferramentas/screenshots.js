// Validação visual de cada aba do visualizador com Playwright (rodar antes de publicar).
//
//   python -m http.server 8765            (na raiz do repositório)
//   node ferramentas/screenshots.js       (gera capturas/aba_*.png e lista erros do console)
//
// Variáveis: URL_VIEWER (padrão http://localhost:8765/viewer/index.html?dados=../projetos/qd24/saida/)
//            THREE_LOCAL  pasta de um pacote three@0.147.0 para usar sem acesso ao CDN (opcional)
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

const URL = process.env.URL_VIEWER || "http://localhost:8765/viewer/index.html?dados=../projetos/qd24/saida/";
const ABAS = (process.env.ABAS || "implantacao,arquitetura,estrutura,hidrossanitaria,eletrica,climatizacao,glp,quantitativos").split(",");
const SAIDA = path.join(__dirname, "..", "capturas");

(async () => {
  fs.mkdirSync(SAIDA, { recursive: true });
  const nav = await chromium.launch({ args: ["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"] });
  const pag = await nav.newPage({ viewport: { width: 1400, height: 850 } });
  const erros = [];
  pag.on("pageerror", (e) => erros.push(e.message));
  if (process.env.THREE_LOCAL) {
    await pag.route("https://cdn.jsdelivr.net/npm/three@0.147.0/**", (r) =>
      r.fulfill({ body: fs.readFileSync(path.join(process.env.THREE_LOCAL, r.request().url().split("three@0.147.0/")[1])), contentType: "application/javascript" }));
  }
  for (const aba of ABAS) {
    await pag.goto(`${URL}&aba=${aba}`);
    await pag.waitForFunction(() => window.__pronto, null, { timeout: 90000 });
    await pag.waitForTimeout(1500);
    await pag.screenshot({ path: path.join(SAIDA, `aba_${aba}.png`) });
    console.log("ok", aba);
  }
  await nav.close();
  if (erros.length) { console.error("Erros na página:\n" + erros.join("\n")); process.exit(1); }
})();
