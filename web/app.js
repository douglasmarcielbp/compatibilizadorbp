"use strict";
// Interface do sistema: Painel, Arquivos, Modelo 3D, Apontamentos, Quantitativos, Documentos, Configurações.
const $ = (s, r = document) => r.querySelector(s);
const conteudo = $("#conteudo");
const fmt = (n, d = 2) => Number(n ?? 0).toLocaleString("pt-BR", { minimumFractionDigits: d, maximumFractionDigits: d });
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
let regras = null;

async function api(url, opts = {}) {
  if (opts.json !== undefined) {
    opts.body = JSON.stringify(opts.json);
    opts.headers = { "Content-Type": "application/json" };
  }
  const r = await fetch(url, opts);
  if (r.status === 401) { location.href = "/login"; throw new Error("login"); }
  const dados = r.headers.get("content-type")?.includes("json") ? await r.json() : await r.text();
  if (!r.ok) throw new Error(dados.detail || r.statusText);
  return dados;
}

const telas = {
  // ------------------------------------------------------------ Painel
  async painel() {
    const p = await api("/api/painel");
    $("#nomeEmp").textContent = p.empreendimento.empreendimento || "BP Incorporadora";
    const a = p.apontamentos, s = a.por_situacao;
    const grav = ["crítica", "alta", "média", "baixa"];
    const maxD = Math.max(1, ...Object.values(a.por_disciplina));
    conteudo.innerHTML = `
      <h1>${esc(p.empreendimento.empreendimento)} <span class="sub">${esc(p.empreendimento.descricao || "")}</span></h1>
      ${p.resumo.exemplo ? `<div class="aviso">Os dados exibidos são de <b>exemplo</b> (bloco tipo sintético). Envie os arquivos dos projetistas em Arquivos e processe.</div>` : ""}
      <div class="cartoes">
        <div class="cartao"><div class="r">Torres</div><div class="n">${p.empreendimento.num_torres ?? p.torres.length}</div><div class="sub">${p.empreendimento.pavimentos?.length ?? 0} níveis · piso a piso ${fmt(p.empreendimento.piso_a_piso)} m</div></div>
        <div class="cartao"><div class="r">Apontamentos abertos</div><div class="n">${s["aberto"] || 0}</div><div class="sub">${s["em análise"] || 0} em análise · ${s["não detectado"] || 0} não detectados · ${s["resolvido"] || 0} resolvidos</div></div>
        <div class="cartao"><div class="r">Arquivos</div><div class="n">${p.arquivos}</div><div class="sub">Processamento: ${esc(p.processamento.situacao)}</div></div>
        <div class="cartao"><div class="r">Documentos com alerta</div><div class="n">${p.documentos_alerta.length}</div><div class="sub">vencidos ou a vencer</div></div>
      </div>
      <h2>Pendências por gravidade</h2>
      <div class="linha">${grav.map((g) => `<span class="tag g-${g}">${g}: ${a.abertos_por_gravidade[g] || 0}</span>`).join(" ")}</div>
      <h2>Apontamentos por disciplina</h2>
      <div class="painel">${Object.entries(a.por_disciplina).sort((x, y) => y[1] - x[1]).map(([d, n]) => `
        <div style="display:grid;grid-template-columns:160px 1fr 40px;gap:10px;align-items:center;margin:6px 0">
          <span>${esc(d)}</span><div class="barra"><span style="width:${(n / maxD) * 100}%"></span></div><span class="num">${n}</span></div>`).join("") || "Nenhum apontamento."}</div>
      ${p.documentos_alerta.length ? `<h2>Documentos</h2><div class="painel">${p.documentos_alerta.map((d) => `<div><span class="a-${d.alerta.replace(" ", ".")}">${d.alerta}</span> · ${esc(d.tipo)} — ${esc(d.descricao)} (validade ${esc(d.validade)})</div>`).join("")}</div>` : ""}`;
  },

  // ------------------------------------------------------------ Arquivos
  async arquivos() {
    regras = regras || (await api("/api/config")).regras;
    const lista = await api("/api/arquivos");
    const proc = await api("/api/processamento");
    const opcoes = (atual) => ['<option value="?">?</option>', ...regras.disciplinas.map((d) => `<option value="${d.codigo}" ${d.codigo === atual ? "selected" : ""}>${esc(d.nome)}</option>`)].join("");
    conteudo.innerHTML = `
      <h1>Arquivos</h1>
      <div class="soltar" id="soltar">Arraste aqui os arquivos dos projetistas (IFC, DWG, DXF, PDF) ou <label style="color:var(--azul);cursor:pointer;text-decoration:underline">escolha<input type="file" id="escolher" multiple hidden></label>.<br><span class="sub">Disciplina, formato e revisão são identificados pelo nome e pelo conteúdo. Peça sempre o IFC exportado do Revit com coordenadas compartilhadas.</span></div>
      <h2>Processamento</h2>
      <div class="linha"><button id="btProc">Processar arquivos</button><button class="sec" id="btEx">Processar dados de exemplo</button><span class="sub">Situação: <b id="sit">${esc(proc.situacao)}</b></span></div>
      <div class="log" id="log" style="margin-top:10px">${esc((proc.log || []).join("\n")) || "Sem registros."}</div>
      <h2>Arquivos enviados (${lista.length})</h2>
      <table><tr><th>Arquivo</th><th>Disciplina</th><th>Formato</th><th>Revisão</th><th>Tamanho</th><th>Enviado em</th><th></th></tr>
      ${lista.map((a) => `<tr><td>${esc(a.nome)}<div class="sub">${a.origem_classificacao ? "classificado por " + esc(a.origem_classificacao) : "não classificado"}</div></td>
        <td><select data-nome="${esc(a.nome)}" data-campo="disciplina">${opcoes(a.disciplina)}</select></td><td>${esc(a.formato)}</td>
        <td><input data-nome="${esc(a.nome)}" data-campo="revisao" value="${esc(a.revisao)}" size="4"></td>
        <td class="num">${fmt(a.tamanho / 1048576, 1)} MB</td><td>${esc(a.enviado_em?.replace("T", " "))}</td>
        <td><button class="sec" data-remover="${esc(a.nome)}">Remover</button></td></tr>`).join("") || `<tr><td colspan="7" class="sub">Nenhum arquivo enviado.</td></tr>`}</table>`;
    const z = $("#soltar");
    const enviar = async (files) => {
      if (!files.length) return;
      const fd = new FormData();
      [...files].forEach((f) => fd.append("arquivos", f));
      z.textContent = `Enviando ${files.length} arquivo(s)…`;
      await api("/api/arquivos", { method: "POST", body: fd });
      telas.arquivos();
    };
    z.ondragover = (e) => { e.preventDefault(); z.classList.add("sobre"); };
    z.ondragleave = () => z.classList.remove("sobre");
    z.ondrop = (e) => { e.preventDefault(); z.classList.remove("sobre"); enviar(e.dataTransfer.files); };
    $("#escolher").onchange = (e) => enviar(e.target.files);
    conteudo.querySelectorAll("[data-campo]").forEach((c) => (c.onchange = () => api(`/api/arquivos/${encodeURIComponent(c.dataset.nome)}`, { method: "PATCH", json: { [c.dataset.campo]: c.value } })));
    conteudo.querySelectorAll("[data-remover]").forEach((b) => (b.onclick = async () => {
      if (!confirm(`Remover ${b.dataset.remover}?`)) return;
      await api(`/api/arquivos/${encodeURIComponent(b.dataset.remover)}`, { method: "DELETE" });
      telas.arquivos();
    }));
    const iniciar = async (exemplo) => {
      try { await api(`/api/processar?exemplo=${exemplo}`, { method: "POST" }); } catch (e) { alert(e.message); }
      acompanhar();
    };
    $("#btProc").onclick = () => iniciar(false);
    $("#btEx").onclick = () => iniciar(true);
    if (proc.situacao === "processando") acompanhar();
  },

  // ------------------------------------------------------------ Modelo 3D
  async modelo() {
    conteudo.classList.add("cheio");
    conteudo.innerHTML = `<iframe class="modelo" src="/viewer/index.html?dados=/saida/&apontamentos=/api/apontamentos"></iframe>`;
  },

  // ------------------------------------------------------------ Apontamentos
  async apontamentos() {
    regras = regras || (await api("/api/config")).regras;
    const lista = await api("/api/apontamentos");
    conteudo.innerHTML = `
      <h1>Apontamentos</h1>
      <div class="linha" style="margin-bottom:12px">
        <input id="fT" placeholder="Buscar (id, descrição, pavimento)" style="flex:1;min-width:220px">
        <select id="fG"><option value="">Todas as gravidades</option>${regras.gravidades.map((g) => `<option>${g}</option>`).join("")}</select>
        <select id="fS"><option value="">Todas as situações</option>${regras.situacoes.map((g) => `<option>${g}</option>`).join("")}</select>
        <select id="fTipo"><option value="conflito">Conflitos</option><option value="passagem">Furação/passagens</option><option value="">Conflitos e passagens</option></select>
        <select id="fD"><option value="">Todas as disciplinas</option>${[...new Set(lista.flatMap((a) => a.disciplinas))].map((d) => `<option>${esc(d)}</option>`).join("")}</select>
        <button class="sec" id="btNovo">Novo apontamento</button>
      </div>
      <div id="tab"></div>`;
    const desenhar = () => {
      const t = $("#fT").value.toLowerCase(), g = $("#fG").value, s = $("#fS").value, d = $("#fD").value, tp = $("#fTipo").value;
      const f = lista.filter((a) => (!g || a.gravidade === g) && (!s || a.situacao === s) && (!d || a.disciplinas.includes(d)) &&
        (!tp || (a.tipo || "conflito") === tp) &&
        (!t || `${a.id} ${a.descricao} ${a.pavimento}`.toLowerCase().includes(t)));
      $("#tab").innerHTML = `<p class="sub">${f.length} de ${lista.length}</p><table>
        <tr><th>Nº</th><th>Disciplinas</th><th>Gravidade</th><th>Localização</th><th>Descrição e sugestão</th><th>Situação</th></tr>
        ${f.map((a) => `<tr>
          <td><a href="/viewer/index.html?dados=/saida/&apontamentos=/api/apontamentos&apontamento=${encodeURIComponent(a.id)}" target="_blank" style="font-family:'IBM Plex Mono';font-weight:600;color:var(--azul)">${esc(a.id)}</a></td>
          <td>${a.disciplinas.map(esc).join(" × ")}</td>
          <td><span class="tag g-${esc(a.gravidade)}">${esc(a.gravidade)}</span>${a.tipo === "passagem" ? '<div class="sub">passagem</div>' : ""}</td>
          <td>${esc(a.pavimento)}<div class="sub">${a.E != null ? `E ${fmt(a.E, 3)}<br>N ${fmt(a.N, 3)}<br>cota ${fmt(a.cota, 3)}` : ""}</div></td>
          <td>${esc(a.descricao)}<div class="sub">${esc(a.sugestao)}</div>
            <input data-obs="${esc(a.id)}" value="${esc(a.observacao || "")}" placeholder="Observação" style="width:100%;margin-top:6px"></td>
          <td><select data-sit="${esc(a.id)}">${regras.situacoes.map((x) => `<option ${x === a.situacao ? "selected" : ""}>${x}</option>`).join("")}</select></td>
        </tr>`).join("")}</table>`;
      conteudo.querySelectorAll("[data-sit]").forEach((el) => (el.onchange = async () => {
        const a = await api(`/api/apontamentos/${el.dataset.sit}`, { method: "PATCH", json: { situacao: el.value } });
        Object.assign(lista.find((x) => x.id === a.id), a);
      }));
      conteudo.querySelectorAll("[data-obs]").forEach((el) => (el.onchange = () => api(`/api/apontamentos/${el.dataset.obs}`, { method: "PATCH", json: { observacao: el.value } })));
    };
    ["#fT", "#fG", "#fS", "#fD", "#fTipo"].forEach((s) => ($(s).oninput = desenhar));
    $("#btNovo").onclick = async () => {
      const descricao = prompt("Descrição do apontamento:");
      if (!descricao) return;
      const disciplinas = (prompt("Disciplinas envolvidas (separadas por vírgula):", "Arquitetura, Estrutura") || "").split(",").map((s) => s.trim()).filter(Boolean);
      const pavimento = prompt("Pavimento:", "Térreo") || "";
      lista.push(await api("/api/apontamentos", { method: "POST", json: { descricao, disciplinas, pavimento } }));
      desenhar();
    };
    desenhar();
  },

  // ------------------------------------------------------------ Quantitativos
  async quantitativos() {
    const q = await api("/api/quantitativos");
    const nomes = { estrutura: "Estrutura — concreto e fôrma", hidrossanitaria: "Hidrossanitária", eletrica: "Elétrica" };
    conteudo.innerHTML = `<h1>Quantitativos <span class="sub">por torre e para as ${q.num_torres} torres</span></h1>
      <div class="linha" style="margin-bottom:8px">${q.planilhas.map((p) => `<a class="btn sec" href="/saida/${encodeURIComponent(p)}" download>${esc(p)}</a>`).join("") || '<span class="sub">Nenhuma planilha gerada ainda.</span>'}</div>
      ${Object.entries(q.disciplinas).map(([d, linhas]) => `<h2>${nomes[d] || esc(d)}</h2>
        <table><tr><th>Grupo</th><th>Item</th><th>Un.</th><th style="text-align:right">Por torre</th><th style="text-align:right">${q.num_torres} torres</th></tr>
        ${linhas.map((l) => `<tr><td>${esc(l.grupo)}</td><td>${esc(l.item)}</td><td>${esc(l.unidade)}</td><td class="num">${fmt(l.por_torre)}</td><td class="num">${fmt(l.por_torre * q.num_torres)}</td></tr>`).join("")}</table>`).join("")}`;
  },

  // ------------------------------------------------------------ Documentos
  async documentos() {
    regras = regras || (await api("/api/config")).regras;
    const docs = await api("/api/documentos");
    conteudo.innerHTML = `<h1>Documentos</h1>
      <form class="painel linha" id="fDoc">
        <select name="tipo">${regras.tipos_documento.map((t) => `<option>${esc(t)}</option>`).join("")}</select>
        <input name="descricao" placeholder="Descrição" required style="flex:1;min-width:200px">
        <input name="numero" placeholder="Número">
        <label class="sub">Emissão <input type="date" name="emissao"></label>
        <label class="sub">Validade <input type="date" name="validade"></label>
        <button>Adicionar</button>
      </form>
      <p class="sub">Aviso de vencimento com ${regras.aviso_vencimento_dias} dias de antecedência (ajuste em Configurações).</p>
      <table><tr><th>Tipo</th><th>Descrição</th><th>Número</th><th>Emissão</th><th>Validade</th><th>Situação</th><th></th></tr>
      ${docs.map((d) => `<tr><td>${esc(d.tipo)}</td><td>${esc(d.descricao)}</td><td>${esc(d.numero)}</td><td>${esc(d.emissao)}</td><td>${esc(d.validade)}</td>
        <td class="a-${d.alerta.replace(" ", ".")}">${d.alerta}${d.dias_para_vencer != null ? ` (${d.dias_para_vencer} dias)` : ""}</td>
        <td><button class="sec" data-del="${d.id}">Remover</button></td></tr>`).join("") || '<tr><td colspan="7" class="sub">Nenhum documento cadastrado.</td></tr>'}</table>`;
    $("#fDoc").onsubmit = async (e) => {
      e.preventDefault();
      await api("/api/documentos", { method: "POST", json: Object.fromEntries(new FormData(e.target)) });
      telas.documentos();
    };
    conteudo.querySelectorAll("[data-del]").forEach((b) => (b.onclick = async () => {
      if (!confirm("Remover este documento?")) return;
      await api(`/api/documentos/${b.dataset.del}`, { method: "DELETE" });
      telas.documentos();
    }));
  },

  // ------------------------------------------------------------ Configurações
  async configuracoes() {
    const c = await api("/api/config");
    const secoes = { empreendimento: "Empreendimento e pavimentos", predios: "Torres (inserção, ângulo, cotas)", regras: "Disciplinas, classificação, apontamentos e documentos" };
    let atual = "empreendimento";
    conteudo.innerHTML = `<h1>Configurações</h1>
      <div class="abas-cfg">${Object.entries(secoes).map(([k, v]) => `<button class="sec" data-sec="${k}">${v}</button>`).join("")}</div>
      <div class="painel"><textarea id="txt"></textarea>
      <div class="linha" style="margin-top:10px"><button id="btSalvar">Salvar</button><span id="msg" class="sub"></span></div></div>
      <p class="sub">As regras de classificação por nome e os padrões de revisão ficam em <code>dados/regras.json</code>. Depois de mudar o empreendimento ou as torres, processe de novo.</p>`;
    const mostrar = (k) => {
      atual = k;
      $("#txt").value = JSON.stringify(c[k], null, 2);
      conteudo.querySelectorAll("[data-sec]").forEach((b) => b.classList.toggle("sec", b.dataset.sec !== k));
      $("#msg").textContent = "";
    };
    conteudo.querySelectorAll("[data-sec]").forEach((b) => (b.onclick = () => mostrar(b.dataset.sec)));
    $("#btSalvar").onclick = async () => {
      try {
        const dados = JSON.parse($("#txt").value);
        await api(`/api/config/${atual}`, { method: "PUT", json: dados });
        c[atual] = dados;
        if (atual === "regras") regras = dados;
        $("#msg").textContent = "Salvo.";
      } catch (e) { $("#msg").textContent = "Erro: " + e.message; }
    };
    mostrar("empreendimento");
  },
};

let timer = null;
function acompanhar() {
  clearInterval(timer);
  timer = setInterval(async () => {
    const p = await api("/api/processamento");
    if ($("#sit")) { $("#sit").textContent = p.situacao; $("#log").textContent = (p.log || []).join("\n") + (p.erro ? "\nErro: " + p.erro : ""); }
    if (p.situacao !== "processando") { clearInterval(timer); if (location.hash === "#arquivos") setTimeout(telas.arquivos, 400); }
  }, 1500);
}

let rota = 0;
async function rotear() {
  clearInterval(timer);
  const minha = ++rota;
  const t = (location.hash || "#painel").slice(1);
  conteudo.classList.remove("cheio");
  document.querySelectorAll("#menu a").forEach((a) => a.classList.toggle("ativo", a.getAttribute("href") === "#" + t));
  conteudo.innerHTML = '<p class="sub">Carregando…</p>';
  try { await (telas[t] || telas.painel)(); } catch (e) { if (e.message !== "login" && minha === rota) conteudo.innerHTML = `<div class="aviso">Erro: ${esc(e.message)}</div>`; }
}
window.addEventListener("hashchange", rotear);
rotear();
