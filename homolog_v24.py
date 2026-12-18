# -*- coding: utf-8 -*-
"""v24: o Faturamento deixa de ser sub-aba e vira uma secao interativa no fim da Reuniao Mensal
("Volume de chamados x emissoes"), em camadas: Visao geral > Tipo de documento > Cliente.

Cruza os chamados do Suporte (criados desde jan/2026, ja carregados na pagina) com as emissoes por cliente
(/api/faturamento, protegido por senha). Tipo de documento e tema do erro saem do ASSUNTO do chamado (o campo
"servico" do Movidesk nao e buscado); a cobertura da classificacao aparece na tela."""

V24_JS = r"""
// ===== v24: Volume de chamados x emissoes (Faturamento dentro da Reuniao Mensal) =====
var FV = { de: '', ate: '', cat: '', tipo: null, tema: null, cli: null, ord: { col: 'ch', dir: -1 }, todos: false, conf: false };
var FV_T = null, FV_ALIAS = {};
try { FV_ALIAS = JSON.parse(localStorage.getItem('fvAlias') || '{}') || {}; } catch (e) {}
var FV_TIPOS = [
  { k: 'ciot', nome: 'CIOT', fat: 'ciot', cor: '#e11d48', re: /\bciots?\b/ },
  { k: 'vale', nome: 'Vale-pedágio', fat: null, cor: '#0891b2', re: /pedagio|\bvp[orl]\b|sem parar|veloe|conectcar|move mais|repom|ticket ?log|ambipar/ },
  { k: 'mdfe', nome: 'MDF-e', fat: 'mdfe', cor: '#f59e0b', re: /mdf-?es?\b|manifesto/ },
  { k: 'nfse', nome: 'NFS-e', fat: 'nfse', cor: '#16a34a', re: /nfs-?e|\bnfses?\b|nota de servico|prefeitura|\brps\b|notamax/ },
  { k: 'cte', nome: 'CT-e', fat: 'cte', cor: '#2563eb', re: /\bct-?es?\b|\bctes?\b|conhecimento de transporte|\bdacte\b/ },
  { k: 'gnre', nome: 'GNRE', fat: 'gnre', cor: '#9333ea', re: /gnre|\bguias?\b/ },
  { k: 'nfe', nome: 'NF-e', fat: null, cor: '#64748b', re: /\bnf-?es?\b|\bnfes\b|nota fiscal|\bdanfe\b/ },
  { k: 'pgto', nome: 'Pagamento / Pix', fat: null, cor: '#0d9488', re: /\bpix\b|pagamento|boleto|\bfatura\b|saldo|cobranca/ },
  { k: 'carga', nome: 'Cargas / marketplaces', fat: null, cor: '#ea580c', re: /meli|shopee|amazon|natura|magalu|\bvrid\b|\blt[0-9a-z]{8,}|\bcargas?\b|\bdt\b/ },
  { k: 'emis', nome: 'Emissão (documento não informado)', fat: null, cor: '#7c3aed', re: /emiss|emitir|emitid|documentos?\b|\bnf\b/ },
  { k: 'sem', nome: 'Outros assuntos (sem documento)', fat: null, cor: '#9ca3af', re: null }
];
var FV_TEMAS = [
  { k: 'rej', nome: 'Rejeição / SEFAZ', re: /rejei|sefaz|denegad|duplicidade/ },
  { k: 'cert', nome: 'Certificado digital', re: /certificad|\ba1\b|\ba3\b/ },
  { k: 'canc', nome: 'Cancelamento / inutilização', re: /cancel|inutiliz|estorn/ },
  { k: 'enc', nome: 'Encerramento', re: /encerr/ },
  { k: 'integ', nome: 'Integração / XML / arquivo', re: /integra|\bapi\b|\bxml\b|importa|webhook|\bvrid\b|reprocess|\blt\b|arquivo|planilha|layout/ },
  { k: 'lent', nome: 'Lentidão / indisponibilidade', re: /\blent|demora|morosid|fora do ar|instabil|indispon|travad|travou|timeout|time out|nao abre|carregand/ },
  { k: 'proc', nome: 'Travado / em processamento / sem atualizar', re: /process|pendente|nao sobe|nao sobem|sem atualiz|status|aguardando|consultando|gerando|nao integr|nao atualiz/ },
  { k: 'incons', nome: 'Inconsistência / dado incorreto', re: /inconsist|divergen|incorret|errad|diferente|percurso/ },
  { k: 'acesso', nome: 'Acesso / cadastro', re: /senha|acesso|login|usuario|permiss|cadastr/ },
  { k: 'valor', nome: 'Valores / impostos / frete', re: /icms|imposto|tribut|cfop|valor|tabela|frete|calcul|tarifa/ },
  { k: 'fin', nome: 'Financeiro / pagamento', re: /pagamento|\bpix\b|boleto|fatura|saldo|cobranca/ },
  { k: 'relat', nome: 'Relatório / consulta / SPED / averbação', re: /relatorio|\bcsv\b|consulta|exporta|extrato|sped|averbac|logs?\b/ },
  { k: 'melh', nome: 'Solicitação / melhoria / regra', re: /melhoria|sugest|solicit|alteracao|ajuste|mudanca|regra|nova|agrup|aglutin/ },
  { k: 'duv', nome: 'Dúvida de uso', re: /duvida|como |onde |ajuda|orienta|explic/ },
  { k: 'err', nome: 'Erro na emissão (sem detalhe)', re: /erro|falha|problema|nao (consegu|emit|gera|aparece|funciona)|dando|nao foi/ },
  { k: 'semass', nome: 'Assunto não informado (só nome do contato ou código)', re: /24x7|\(comercial\)|\(suporte\)|^ *lt[0-9a-z]{8,} *$|^ *[0-9a-z]{9,13} *$/ },
  { k: 'out', nome: 'Outros', re: null }
];
function fvNorm(s) { return String(s || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase(); }
function fvKey(s) {
  return fvNorm(s).replace(/\([^)]*\)/g, ' ').replace(/[^a-z0-9 ]+/g, ' ').replace(/\b(ltda|eireli|epp|me|sa|cia|24x7)\b/g, ' ').replace(/\s+/g, ' ').trim();
}
function fvBrt(s) {
  if (!s) return '';
  const d = new Date(/Z|[+-]\d\d:?\d\d$/.test(s) ? s : s + 'Z');
  return isNaN(d) ? '' : new Date(d.getTime() - 3 * 3600000).toISOString().slice(0, 10);
}
function fvClasse(lista, txt) { for (let i = 0; i < lista.length - 1; i++) if (lista[i].re.test(txt)) return lista[i].k; return lista[lista.length - 1].k; }
function fvTipo(k) { return FV_TIPOS.find(t => t.k === k) || FV_TIPOS[FV_TIPOS.length - 1]; }
// Para os chamados de categoria Duvida: sobre o que e' a duvida (resumo curto), pelo assunto. Ignora os temas genericos.
var FV_DUV_IGNORA = { duv: 1, err: 1, semass: 1, out: 1 };
function fvSubDuvida(t) {
  const txt = fvNorm(t.assunto).replace(/[^a-z0-9\- ]+/g, ' ');
  const r = FV_TEMAS.find(x => !FV_DUV_IGNORA[x.k] && x.re && x.re.test(txt));
  return r ? r.nome : 'Geral / sem assunto claro';
}
// Resumo das 3 principais categorias do Movidesk de um grupo de chamados; na Duvida, mostra as 2 duvidas mais comuns.
function fvTop3Categorias(arr) {
  if (!arr.length) return '<span style="opacity:.5;">-</span>';
  const c = {}; arr.forEach(t => { c[t.cat] = (c[t.cat] || []).concat([t]); });
  return Object.keys(c).sort((a, b) => c[b].length - c[a].length).slice(0, 3).map(cat => {
    const grupo = c[cat], pct = Math.round(100 * grupo.length / arr.length);
    let det = '';
    if (/^d.vida/i.test(cat)) {
      const d = {}; grupo.forEach(t => { const k = fvSubDuvida(t); d[k] = (d[k] || 0) + 1; });
      det = ' <span style="opacity:.75;">(' + Object.keys(d).sort((a, b) => d[b] - d[a]).slice(0, 2).map(k => esc(k) + ' ' + Math.round(100 * d[k] / grupo.length) + '%').join('; ') + ')</span>';
    }
    return '<div><b>' + esc(cat) + '</b> ' + pct + '%' + det + '</div>';
  }).join('');
}
function fvTema(k) { return FV_TEMAS.find(t => t.k === k) || FV_TEMAS[FV_TEMAS.length - 1]; }
// Todos os chamados do Suporte criados desde jan/2026 (resolvidos + abertos), sem repetir.
function fvBase() {
  if (FV_T) return FV_T;
  const m = new Map();
  const add = t => {
    const id = String(t.id); if (m.has(id) || !isSuporte(t)) return;
    const cd = fvBrt(t.createdDate); if (!cd || cd < '2026-01-01') return;
    const txt = fvNorm(t.subject).replace(/[^a-z0-9\- ]+/g, ' '), cli = t.clientOrg || 'Sem cliente';
    m.set(id, { id: id, protocolo: t.protocol, assunto: t.subject || '', cat: t.category || 'Sem categoria', cli: cli, key: fvKey(cli), ym: cd.slice(0, 7), cd: cd, status: t.status, tipo: fvClasse(FV_TIPOS, txt), tema: fvClasse(FV_TEMAS, txt) });
  };
  Object.keys(RESOLVED_MONTHS).forEach(k => (RESOLVED_MONTHS[k] || []).forEach(add));
  TICKETS.forEach(add);
  FV_T = Array.from(m.values());
  return FV_T;
}
function fvN(v) { return Number(v || 0).toLocaleString('pt-BR'); }
function fvDec(v, d) { return Number(v).toLocaleString('pt-BR', { minimumFractionDigits: d || 0, maximumFractionDigits: d || 0 }); }
function fvEmisTotal(o) { return (o.cte || 0) + (o.nfse || 0) + (o.sist || 0) + (o.gnre || 0); }
function fvMesesFat() { return (FAT && FAT.meses ? FAT.meses : []).filter(m => m >= '2026-01'); }

// Casa o cliente do chamado (organizacao do Movidesk) com o cliente do faturamento: nome normalizado igual, ou um contido no outro; ou apelido salvo.
function fvCasaClientes() {
  const fk = {};
  (FAT.dados || []).forEach(r => { const k = fvKey(r.nome); if (k) (fk[k] = fk[k] || r.nome); });
  const chaves = Object.keys(fk), mapa = {};
  fvBase().forEach(t => {
    if (t.key in mapa) return;
    let alvo = FV_ALIAS[t.key] ? fvKey(FV_ALIAS[t.key]) : null;
    if (!alvo || !(alvo in fk)) {
      alvo = null;
      if (t.key in fk) alvo = t.key;
      else if (t.key.length >= 5) {
        const c = chaves.filter(k => k.length >= 5 && ((' ' + k + ' ').indexOf(' ' + t.key + ' ') !== -1 || (' ' + t.key + ' ').indexOf(' ' + k + ' ') !== -1));
        if (c.length === 1) alvo = c[0];
      }
    }
    mapa[t.key] = alvo;
  });
  return { mapa: mapa, nomes: fk };
}

// Calcula tudo da tela a partir do filtro atual (periodo, categoria).
function fvCalc() {
  const de = FV.de, ate = FV.ate;
  const tk = fvBase().filter(t => t.ym >= de && t.ym <= ate && (!FV.cat || t.cat === FV.cat));
  const meses = fvMesesFat().filter(m => m >= de && m <= ate);
  const emis = { cte: 0, nfse: 0, mdfe: 0, gnre: 0, ciot: 0, sist: 0 }, fatCli = {}, porMes = {};
  (FAT.dados || []).forEach(r => {
    if (r.mes < de || r.mes > ate) return;
    const k = fvKey(r.nome); if (!k) return;
    const c = fatCli[k] = fatCli[k] || { nome: r.nome, cte: 0, nfse: 0, mdfe: 0, gnre: 0, ciot: 0, sist: 0 };
    const pm = porMes[r.mes] = porMes[r.mes] || { cte: 0, nfse: 0, mdfe: 0, gnre: 0, ciot: 0, sist: 0 };
    Object.keys(emis).forEach(f => { const v = Number(r[f] || 0); emis[f] += v; c[f] += v; pm[f] += v; });
  });
  const casa = FV.casa || (FV.casa = fvCasaClientes());
  return { tk: tk, meses: meses, emis: emis, fatCli: fatCli, porMes: porMes, casa: casa };
}
// Linha por cliente (chamados do filtro atual + emissoes casadas), opcionalmente restrita a um tipo/tema.
function fvClientes(D, tipo, tema) {
  const por = {};
  D.tk.forEach(t => {
    if (tipo && t.tipo !== tipo) return;
    if (tema && t.tema !== tema) return;
    if (t.key === 'sem cliente') return;
    const alvo = D.casa.mapa[t.key] || t.key;
    const c = por[alvo] = por[alvo] || { id: alvo, nomes: {}, ch: 0, eo: 0, temas: {}, tipos: {} };
    c.nomes[t.cli] = (c.nomes[t.cli] || 0) + 1; c.ch++; if (t.cat === 'Erro Operacional') c.eo++;
    c.temas[t.tema] = (c.temas[t.tema] || 0) + 1; c.tipos[t.tipo] = (c.tipos[t.tipo] || 0) + 1;
  });
  const campo = tipo && fvTipo(tipo).fat;
  Object.keys(D.fatCli).forEach(k => { if (!por[k]) por[k] = { id: k, nomes: {}, ch: 0, eo: 0, temas: {}, tipos: {} }; });
  return Object.keys(por).map(k => {
    const c = por[k], f = D.fatCli[k], top = o => Object.keys(o).sort((a, b) => o[b] - o[a])[0];
    const nome = f ? f.nome : (top(c.nomes) || k);
    const em = f ? (tipo ? (campo ? f[campo] : null) : fvEmisTotal(f)) : null;
    return { id: k, nome: nome, ch: c.ch, eo: c.eo, em: em, casado: !!f, tema: top(c.temas) || null, tipoTop: top(c.tipos) || null, razao: em && c.ch ? em / c.ch : null };
  });
}

// ---------- visual ----------
function fvEstilo() {
  if (document.getElementById('fvEstilo')) return;
  const st = document.createElement('style'); st.id = 'fvEstilo';
  st.textContent =
    '.fv-crumb{display:flex; flex-wrap:wrap; gap:6px; align-items:center; margin:12px 0 6px; font-size:13px;}' +
    '.fv-crumb a{cursor:pointer; color:#2563eb; font-weight:600; text-decoration:none;} .fv-crumb a:hover{text-decoration:underline;} .fv-crumb b{font-weight:700;}' +
    '.fv-chip{display:inline-block; padding:4px 12px; border-radius:999px; font-size:12px; font-weight:600; cursor:pointer; border:1px solid rgba(127,127,127,.35); margin:0 6px 6px 0; background:transparent; color:inherit;}' +
    '.fv-chip.on{background:#2563eb; border-color:#2563eb; color:#fff;}' +
    '.fv-tab{width:100%; border-collapse:collapse; font-size:13px;} .fv-tab th,.fv-tab td{padding:8px 10px; text-align:right; white-space:nowrap; border-bottom:1px solid rgba(127,127,127,.15);}' +
    '.fv-tab th:first-child,.fv-tab td:first-child{text-align:left; white-space:normal;} .fv-tab th.ord{cursor:pointer; user-select:none;} .fv-tab th.ord:hover{background:rgba(37,99,235,.10);}' +
    '.fv-tab tr.cl{cursor:pointer; transition:background .15s;} .fv-tab tr.cl:hover{background:rgba(37,99,235,.09);}' +
    '.fv-pt{display:inline-block; width:10px; height:10px; border-radius:3px; margin-right:7px; vertical-align:middle;}' +
    '.fv-bar{display:inline-block; height:8px; border-radius:4px; background:#2563eb; vertical-align:middle; margin-left:8px; opacity:.75; animation:fatCresce .7s ease both; transform-origin:left;}' +
    '.fv-grid2{display:grid; grid-template-columns:minmax(0,1fr); gap:18px; margin-top:14px;} .fv-g12{display:grid; grid-template-columns:minmax(280px,1fr) minmax(0,2fr); gap:18px; margin-top:14px;} .fv-g21{display:grid; grid-template-columns:minmax(0,2fr) minmax(260px,1fr); gap:18px; margin-top:14px;}' +
    '@media (max-width:1100px){.fv-g12,.fv-g21{grid-template-columns:minmax(0,1fr);}} #fvPanel .panel{overflow-x:auto;}' +
    '.fv-sub{font-size:12px; opacity:.75; margin:2px 0 8px;} .fv-vazio{font-size:12px; opacity:.7; padding:8px 0;} .fv-baixa{color:#dc2626; font-weight:700;} .fv-alta{color:#16a34a; font-weight:700;}' +
    '.fv-nota{font-size:11.5px; opacity:.72; margin-top:10px; line-height:1.5;}';
  document.head.appendChild(st);
}
function fvTelaSenha(msg) {
  document.getElementById('fvCorpo').innerHTML = '<div style="max-width:360px; margin:18px auto; text-align:center;"><div class="panel-sub" style="margin-bottom:12px;">Os números de emissão por cliente são protegidos. Informe a senha para ver o cruzamento com os chamados.</div>' +
    '<input id="fvSenha" type="password" class="itil-select" style="width:100%; text-align:center; margin-bottom:10px;" placeholder="Senha" autocomplete="current-password" onkeydown="if(event.key===\'Enter\')fvEntrar()">' +
    '<div><button type="button" class="export-btn" style="padding:8px 22px; font-size:13px;" onclick="fvEntrar()">Entrar</button></div>' +
    '<div id="fvErro" style="color:var(--danger); font-size:12px; margin-top:10px; min-height:16px;">' + (msg ? esc(msg) : '') + '</div></div>';
}
async function fvEntrar() {
  const i = document.getElementById('fvSenha'), er = document.getElementById('fvErro'); if (!i) return;
  er.textContent = 'Verificando...';
  try {
    const r = await fetch('/api/auth', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ senha: i.value }) });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) { er.textContent = d.erro || 'Não foi possível validar a senha.'; i.value = ''; return; }
    cfgGuardaToken(d.token); fvCarrega();
  } catch (e) { er.textContent = 'Falha de conexão com o servidor.'; }
}
async function fvCarrega() {
  const box = document.getElementById('fvCorpo'); if (!box) return;
  box.innerHTML = '<div class="panel-sub">Carregando faturamento e cruzando com os chamados...</div>';
  try {
    const r = await fetch('/api/faturamento', { headers: { 'Authorization': 'Bearer ' + cfgToken() } });
    const d = await r.json().catch(() => ({}));
    if (r.status === 401) { cfgGuardaToken(''); fvTelaSenha(d.erro || ''); return; }
    if (!r.ok) { box.innerHTML = '<div class="panel-sub" style="color:var(--danger);">' + esc(d.erro || 'Não foi possível carregar o faturamento.') + '</div><div style="margin-top:10px;"><button type="button" class="export-btn" onclick="fvCarrega()">Tentar de novo</button></div>'; return; }
    FAT = d; FV.casa = null;
    const ms = fvMesesFat();
    if (!ms.length) { box.innerHTML = '<div class="panel-sub">Ainda não há meses de 2026 no faturamento. A rotina diária das 09:00 envia os dados.</div>'; return; }
    if (!FV.de || ms.indexOf(FV.de) === -1) FV.de = ms[0];
    if (!FV.ate || ms.indexOf(FV.ate) === -1) FV.ate = ms[ms.length - 1];
    fvRender();
  } catch (e) { box.innerHTML = '<div class="panel-sub" style="color:var(--danger);">Falha de conexão ao carregar o faturamento.</div>'; }
}
function fvAbre() {
  fvEstilo();
  if (!/\.vercel\.app$/.test(location.hostname) && typeof window.__FV_TESTE === 'undefined') { document.getElementById('fvCorpo').innerHTML = '<div class="panel-sub">O cruzamento com o faturamento só está disponível no endereço do painel na Vercel.</div>'; return; }
  if (!cfgToken()) { fvTelaSenha(''); return; }
  if (!FAT || !FAT.dados) fvCarrega(); else fvRender();
}
function fvSet(campo, valor) { FV[campo] = valor; if (campo === 'de' || campo === 'ate') { if (FV.de > FV.ate) { if (campo === 'de') FV.ate = FV.de; else FV.de = FV.ate; } } fvRender(); }
function fvIr(tipo, tema, cli) { FV.tipo = tipo; FV.tema = tema; FV.cli = cli; FV.todos = false; fvRender(); const p = document.getElementById('fvPanel'); if (p) p.scrollIntoView({ behavior: 'smooth', block: 'start' }); }
function fvOrd(col) { if (FV.ord.col === col) FV.ord.dir = -FV.ord.dir; else { FV.ord.col = col; FV.ord.dir = col === 'nome' ? 1 : -1; } fvRender(); }
function fvAlias(chave, nome) { if (nome) FV_ALIAS[chave] = nome; else delete FV_ALIAS[chave]; try { localStorage.setItem('fvAlias', JSON.stringify(FV_ALIAS)); } catch (e) {} FV.casa = null; fvRender(); }

function fvKpi(v, t, sub) { return '<div class="kpi"><div class="value">' + v + '</div><div class="kpi-label">' + t + '</div>' + (sub ? '<div style="font-size:10.5px; opacity:.65; margin-top:3px;">' + sub + '</div>' : '') + '</div>'; }
function fvMesRot(m) { return m.slice(5) + '/' + m.slice(2, 4); }
// Barras (emissoes, eixo esquerdo) + linha (chamados, eixo direito), mes a mes.
function fvGrafico(D) {
  const ms = D.meses; if (!ms.length) return '';
  const ch = ms.map(m => D.tk.filter(t => t.ym === m).length), em = ms.map(m => fvEmisTotal(D.porMes[m] || {}));
  const W = 900, H = 250, ml = 58, mr = 46, mt = 20, mb = 30, n = ms.length, bw = (W - ml - mr) / n, larg = Math.min(42, bw * 0.62);
  const mxE = Math.max.apply(null, em.concat([1])), mxC = Math.max.apply(null, ch.concat([1]));
  const pE = Math.pow(10, Math.floor(Math.log10(mxE))), tE = Math.ceil(mxE / pE) * pE, pC = Math.pow(10, Math.floor(Math.log10(mxC))), tC = Math.ceil(mxC / pC) * pC;
  const fmtE = v => v >= 1e6 ? fvDec(v / 1e6, 1) + ' mi' : v >= 1e3 ? Math.round(v / 1e3) + ' mil' : String(v);
  let s = '<svg viewBox="0 0 ' + W + ' ' + H + '" style="width:100%; height:auto; display:block;" role="img" aria-label="Emissões e chamados por mês">', pts = [];
  for (let g = 0; g <= 4; g++) {
    const y = mt + (H - mt - mb) * (1 - g / 4);
    s += '<line x1="' + ml + '" x2="' + (W - mr) + '" y1="' + y + '" y2="' + y + '" stroke="currentColor" stroke-opacity=".12"/><text x="' + (ml - 6) + '" y="' + (y + 4) + '" text-anchor="end" font-size="10" fill="currentColor" fill-opacity=".65">' + fmtE(tE * g / 4) + '</text><text x="' + (W - mr + 6) + '" y="' + (y + 4) + '" font-size="10" fill="#e11d48" fill-opacity=".85">' + fvN(Math.round(tC * g / 4)) + '</text>';
  }
  ms.forEach((m, i) => {
    const x = ml + bw * i + (bw - larg) / 2, h = (H - mt - mb) * em[i] / tE, cx = x + larg / 2, cy = H - mb - (H - mt - mb) * ch[i] / tC;
    s += '<rect class="fat-barra" x="' + x + '" y="' + (H - mb - h) + '" width="' + larg + '" height="' + h + '" rx="3" fill="#93c5fd"><title>' + fvMesRot(m) + ' · emissões: ' + fvN(em[i]) + '</title></rect>';
    pts.push(cx + ',' + cy);
    s += '<text x="' + cx + '" y="' + (H - mb + 15) + '" text-anchor="middle" font-size="10" fill="currentColor" fill-opacity=".75">' + fvMesRot(m) + '</text>';
  });
  s += '<polyline points="' + pts.join(' ') + '" fill="none" stroke="#e11d48" stroke-width="2.4"/>';
  ms.forEach((m, i) => { const p = pts[i].split(','); s += '<circle cx="' + p[0] + '" cy="' + p[1] + '" r="4" fill="#e11d48"><title>' + fvMesRot(m) + ' · chamados: ' + fvN(ch[i]) + ' · emissões por chamado: ' + (ch[i] ? fvN(Math.round(em[i] / ch[i])) : '-') + '</title></circle><text x="' + p[0] + '" y="' + (Number(p[1]) - 8) + '" text-anchor="middle" font-size="10" font-weight="700" fill="#e11d48">' + fvN(ch[i]) + '</text>'; });
  return s + '</svg><div style="font-size:12px; margin-top:4px;"><span class="fv-pt" style="background:#93c5fd;"></span>Emissões (CT-e + NFS-e + Sistêmico + GNRE, eixo esquerdo) <span class="fv-pt" style="background:#e11d48; margin-left:14px;"></span>Chamados abertos (eixo direito)</div>';
}
function fvOrdena(lista) {
  const o = FV.ord, c = o.col;
  return lista.slice().sort((a, b) => {
    const x = a[c], y = b[c];
    if (c === 'nome') return String(x).localeCompare(String(y), 'pt-BR') * o.dir;
    // sem emissao casada vai sempre para o fim quando a coluna e a razao
    if (x == null && y == null) return b.ch - a.ch; if (x == null) return 1; if (y == null) return -1;
    return (Number(x) - Number(y)) * o.dir || b.ch - a.ch;
  });
}
function fvTabelaClientes(lista, comTipo) {
  const o = FV.ord, seta = c => '<span style="opacity:' + (o.col === c ? 1 : .3) + ';">' + (o.col === c ? (o.dir > 0 ? '▲' : '▼') : '↕') + '</span>';
  const ord = fvOrdena(lista), vis = FV.todos ? ord.slice(0, 200) : ord.slice(0, 15), max = Math.max.apply(null, lista.map(c => c.ch).concat([1]));
  const th = (c, t) => '<th class="ord" onclick="fvOrd(\'' + c + '\')" title="Ordenar">' + t + ' ' + seta(c) + '</th>';
  const med = lista.filter(c => c.razao).map(c => c.razao).sort((a, b) => a - b), mediana = med.length ? med[Math.floor(med.length / 2)] : 0;
  const corpo = vis.map(c => {
    const t = c.tema ? fvTema(c.tema).nome : '-';
    const rz = c.razao == null ? '<span style="opacity:.5;">' + (c.casado ? '-' : 'sem faturamento') + '</span>' : '<span class="' + (c.razao < mediana / 2 ? 'fv-baixa' : c.razao > mediana * 2 ? 'fv-alta' : '') + '">' + fvN(Math.round(c.razao)) + '</span>';
    return '<tr class="cl" onclick="fvIr(' + jsStr(FV.tipo) + ',' + jsStr(FV.tema) + ',' + jsStr(c.id) + ')"><td>' + esc(c.nome) + '</td><td>' + fvN(c.ch) + '<i class="fv-bar" style="width:' + Math.max(2, Math.round(60 * c.ch / max)) + 'px;"></i></td><td>' + fvN(c.eo) + '</td><td>' + (c.em == null ? '<span style="opacity:.5;">-</span>' : fvN(c.em)) + '</td><td>' + rz + '</td><td style="text-align:left; white-space:normal; max-width:210px;">' + esc(t) + '</td></tr>';
  }).join('') || '<tr><td colspan="6" class="fv-vazio">Nenhum cliente neste recorte.</td></tr>';
  return '<table class="fv-tab"><thead><tr>' + th('nome', 'Cliente') + th('ch', 'Chamados') + th('eo', 'Erro operacional') + th('em', comTipo ? 'Emissões do tipo' : 'Emissões') + th('razao', 'Emissões por chamado') + '<th style="text-align:left;">Tema principal</th></tr></thead><tbody>' + corpo + '</tbody></table>' +
    (lista.length > 15 ? '<div style="margin-top:8px;"><button type="button" class="export-btn" onclick="FV.todos=!FV.todos; fvRender();">' + (FV.todos ? 'Mostrar só os 15 primeiros' : 'Ver todos (' + Math.min(lista.length, 200) + ')') + '</button></div>' : '');
}
function fvTemasLista(D, tipo) {
  const c = {}; let tot = 0;
  D.tk.forEach(t => { if (tipo && t.tipo !== tipo) return; c[t.tema] = (c[t.tema] || 0) + 1; tot++; });
  const arr = Object.keys(c).sort((a, b) => c[b] - c[a]), max = c[arr[0]] || 1;
  if (!arr.length) return '<div class="fv-vazio">Sem chamados neste recorte.</div>';
  return arr.map(k => '<div class="fv-lin" style="display:flex; align-items:center; gap:8px; margin:5px 0; font-size:12.5px; cursor:pointer;" onclick="fvIr(' + jsStr(FV.tipo) + ',' + jsStr(FV.tema === k ? null : k) + ',null)" title="Filtrar os clientes por este tema"><div style="width:42%;' + (FV.tema === k ? ' font-weight:800; color:#2563eb;' : '') + '">' + esc(fvTema(k).nome) + '</div><div style="flex:1; background:rgba(127,127,127,.15); border-radius:4px; height:12px;"><div class="fat-barh" style="width:' + (100 * c[k] / max).toFixed(1) + '%; background:' + (FV.tema === k ? '#2563eb' : '#7c8cf8') + ';"></div></div><div style="width:92px; text-align:right;">' + fvN(c[k]) + ' <span style="opacity:.6;">(' + Math.round(100 * c[k] / tot) + '%)</span></div></div>').join('');
}
function fvListaChamados(arr) {
  const lin = arr.slice().sort((a, b) => b.cd.localeCompare(a.cd)).slice(0, 40);
  if (!lin.length) return '<div class="fv-vazio">Sem chamados neste recorte.</div>';
  return '<table class="fv-tab"><thead><tr><th>Chamado</th><th>Criado</th><th>Categoria</th><th>Tipo</th><th>Tema</th><th>Status</th></tr></thead><tbody>' + lin.map(t => '<tr><td style="white-space:normal;"><a href="' + MOVIDESK_BASE + encodeURIComponent(t.id) + '" target="_blank" rel="noopener" style="color:#2563eb; font-weight:600;">' + esc(t.protocolo) + '</a> ' + esc(t.assunto.slice(0, 90)) + '</td><td>' + t.cd.split('-').reverse().join('/') + '</td><td>' + esc(t.cat) + '</td><td>' + esc(fvTipo(t.tipo).nome) + '</td><td style="white-space:normal;">' + esc(fvTema(t.tema).nome) + '</td><td>' + esc(t.status || '') + '</td></tr>').join('') + '</tbody></table>' + (arr.length > 40 ? '<div class="fv-nota">Mostrando os 40 mais recentes de ' + fvN(arr.length) + '.</div>' : '');
}
// ---------- camadas ----------
function fvCamadaGeral(D) {
  const total = D.tk.length, em = fvEmisTotal(D.emis), semTipo = D.tk.filter(t => t.tipo === 'sem').length;
  const eo = D.tk.filter(t => t.cat === 'Erro Operacional').length;
  const linhas = FV_TIPOS.map(tp => {
    const arr = D.tk.filter(t => t.tipo === tp.k), emT = tp.fat ? D.emis[tp.fat] : null, eoT = arr.filter(t => t.cat === 'Erro Operacional').length;
    const c = {}; arr.forEach(t => { c[t.tema] = (c[t.tema] || 0) + 1; });
    const top = Object.keys(c).sort((a, b) => c[b] - c[a])[0];
    return { tp: tp, ch: arr.length, em: emT, eo: eoT, razao: emT && arr.length ? emT / arr.length : null, tema: top, cats: fvTop3Categorias(arr) };
  }).filter(r => r.ch || r.em);
  const max = Math.max.apply(null, linhas.map(r => r.ch).concat([1]));
  const tabela = '<table class="fv-tab"><thead><tr><th>Tipo de documento</th><th>Chamados</th><th>Erro operacional</th><th>Emissões</th><th>Emissões por chamado</th><th style="text-align:left;">3 principais categorias</th></tr></thead><tbody>' + linhas.map(r =>
    '<tr class="cl" onclick="fvIr(' + jsStr(r.tp.k) + ',null,null)"><td><i class="fv-pt" style="background:' + r.tp.cor + ';"></i>' + esc(r.tp.nome) + '</td><td>' + fvN(r.ch) + '<i class="fv-bar" style="width:' + Math.max(2, Math.round(60 * r.ch / max)) + 'px; background:' + r.tp.cor + ';"></i></td><td>' + fvN(r.eo) + '</td><td>' + (r.em == null ? '<span style="opacity:.5;">-</span>' : fvN(r.em)) + '</td><td>' + (r.razao ? fvN(Math.round(r.razao)) : '<span style="opacity:.5;">-</span>') + '</td><td style="text-align:left; white-space:normal;">' + r.cats + '</td></tr>').join('') + '</tbody></table>';
  const lista = fvClientes(D, null, null);
  return '<div class="kpi-row" style="grid-template-columns:repeat(auto-fit,minmax(150px,1fr));">' +
    fvKpi(fvN(em), 'Emissões', 'CT-e + NFS-e + Sistêmico + GNRE') + fvKpi(fvN(total), 'Chamados abertos', 'Suporte, sem cancelados diretos') + fvKpi(total ? fvN(Math.round(em / total)) : '-', 'Emissões por chamado', 'quanto maior, melhor') +
    fvKpi(fvN(eo), 'Erro operacional', total ? Math.round(100 * eo / total) + '% dos chamados' : '') + fvKpi(fvN(new Set(D.tk.map(t => D.casa.mapa[t.key] || t.key)).size), 'Clientes com chamado', '') + '</div>' +
    '<div class="panel" style="margin-top:14px;"><h2>Mês a mês: emissões x chamados</h2>' + fvGrafico(D) + '</div>' +
    '<div class="fv-grid2"><div class="panel"><h2>Por tipo de documento</h2><div class="fv-sub">Clique em um tipo para ver os erros e os clientes dele.</div>' + tabela +
    '<div class="fv-nota">Tipo identificado pelo assunto do chamado: ' + Math.round(100 * (total - semTipo) / Math.max(total, 1)) + '% dos chamados citam um documento ou canal. Vale-pedágio, NF-e, Pagamento, Cargas e "Emissão sem documento" não têm volume de emissão no faturamento.</div></div>' +
    '<div class="panel"><h2>Clientes com mais chamados</h2><div class="fv-sub">Clique em um cliente para ver o que ele abre e em que tipo de emissão.</div>' + fvTabelaClientes(lista, false) + '</div></div>' +
    '<div class="panel" style="margin-top:18px;"><h2>Principais erros em todos os tipos</h2>' + fvTemasLista(D, null) + '</div>';
}
function fvCamadaTipo(D) {
  const tp = fvTipo(FV.tipo), arr = D.tk.filter(t => t.tipo === tp.k), emT = tp.fat ? D.emis[tp.fat] : null, eo = arr.filter(t => t.cat === 'Erro Operacional').length;
  const sel = FV.tema ? arr.filter(t => t.tema === FV.tema) : arr, lista = fvClientes(D, tp.k, FV.tema);
  const cats = {}; arr.forEach(t => { cats[t.cat] = (cats[t.cat] || 0) + 1; });
  const catTxt = Object.keys(cats).sort((a, b) => cats[b] - cats[a]).slice(0, 5).map(k => esc(k) + ' <b>' + fvN(cats[k]) + '</b>').join(' · ');
  return '<div class="kpi-row" style="grid-template-columns:repeat(auto-fit,minmax(150px,1fr));">' +
    fvKpi(fvN(arr.length), 'Chamados de ' + esc(tp.nome), '') + fvKpi(emT == null ? '-' : fvN(emT), 'Emissões de ' + esc(tp.nome), emT == null ? 'sem volume no faturamento' : '') +
    fvKpi(emT && arr.length ? fvN(Math.round(emT / arr.length)) : '-', 'Emissões por chamado', 'quanto maior, melhor') + fvKpi(fvN(eo), 'Erro operacional', arr.length ? Math.round(100 * eo / arr.length) + '%' : '') + '</div>' +
    '<div class="fv-nota" style="margin-top:8px;">Categorias: ' + catTxt + '</div>' +
    '<div class="fv-g12"><div class="panel"><h2>Principais erros em ' + esc(tp.nome) + '</h2><div class="fv-sub">Tema lido do assunto do chamado. Clique para filtrar os clientes por tema.</div>' + fvTemasLista(D, tp.k) + '</div>' +
    '<div class="panel"><h2>Clientes em ' + esc(tp.nome) + (FV.tema ? ' · ' + esc(fvTema(FV.tema).nome) : '') + '</h2><div class="fv-sub">Menos emissões por chamado (vermelho) = cliente com mais problema para o volume que emite.</div>' + fvTabelaClientes(lista, !!tp.fat) + '</div></div>' +
    '<div class="panel" style="margin-top:18px;"><h2>Chamados' + (FV.tema ? ' · ' + esc(fvTema(FV.tema).nome) : '') + '</h2>' + fvListaChamados(sel) + '</div>';
}
function fvCamadaCliente(D) {
  const arr = D.tk.filter(t => (D.casa.mapa[t.key] || t.key) === FV.cli && (!FV.tipo || t.tipo === FV.tipo) && (!FV.tema || t.tema === FV.tema));
  const f = D.fatCli[FV.cli], todos = D.tk.filter(t => (D.casa.mapa[t.key] || t.key) === FV.cli);
  const nome = f ? f.nome : (arr[0] || todos[0] || { cli: FV.cli }).cli, em = f ? fvEmisTotal(f) : null;
  const eo = todos.filter(t => t.cat === 'Erro Operacional').length;
  const mix = FV_TIPOS.map(tp => {
    const a = todos.filter(t => t.tipo === tp.k), e = f && tp.fat ? f[tp.fat] : null;
    return { tp: tp, ch: a.length, em: e, eo: a.filter(t => t.cat === 'Erro Operacional').length, razao: e && a.length ? e / a.length : null };
  }).filter(r => r.ch || r.em);
  const tabMix = '<table class="fv-tab"><thead><tr><th>Tipo de documento</th><th>Chamados</th><th>Erro operacional</th><th>Emissões</th><th>Emissões por chamado</th></tr></thead><tbody>' + mix.map(r =>
    '<tr class="cl" onclick="fvIr(' + jsStr(FV.tipo === r.tp.k ? null : r.tp.k) + ',null,' + jsStr(FV.cli) + ')" title="Filtrar a lista pelo tipo"><td><i class="fv-pt" style="background:' + r.tp.cor + ';"></i>' + esc(r.tp.nome) + (FV.tipo === r.tp.k ? ' ✔' : '') + '</td><td>' + fvN(r.ch) + '</td><td>' + fvN(r.eo) + '</td><td>' + (r.em == null ? '<span style="opacity:.5;">-</span>' : fvN(r.em)) + '</td><td>' + (r.razao ? fvN(Math.round(r.razao)) : '<span style="opacity:.5;">-</span>') + '</td></tr>').join('') + '</tbody></table>';
  const c = {}; todos.forEach(t => { c[t.tema] = (c[t.tema] || 0) + 1; });
  const temas = Object.keys(c).sort((a, b) => c[b] - c[a]), mx = c[temas[0]] || 1;
  const tl = temas.map(k => '<div style="display:flex; align-items:center; gap:8px; margin:5px 0; font-size:12.5px;"><div style="width:44%;">' + esc(fvTema(k).nome) + '</div><div style="flex:1; background:rgba(127,127,127,.15); border-radius:4px; height:12px;"><div class="fat-barh" style="width:' + (100 * c[k] / mx).toFixed(1) + '%; background:#7c8cf8;"></div></div><div style="width:40px; text-align:right;">' + fvN(c[k]) + '</div></div>').join('') || '<div class="fv-vazio">Sem chamados.</div>';
  return '<div class="kpi-row" style="grid-template-columns:repeat(auto-fit,minmax(150px,1fr));">' + fvKpi(fvN(todos.length), 'Chamados', 'no período') + fvKpi(em == null ? '-' : fvN(em), 'Emissões', em == null ? 'sem faturamento casado com este cliente' : 'CT-e + NFS-e + Sistêmico + GNRE') +
    fvKpi(em && todos.length ? fvN(Math.round(em / todos.length)) : '-', 'Emissões por chamado', 'quanto maior, melhor') + fvKpi(fvN(eo), 'Erro operacional', todos.length ? Math.round(100 * eo / todos.length) + '%' : '') + '</div>' +
    '<div class="fv-g21"><div class="panel"><h2>O que ' + esc(nome) + ' emite x o que abre chamado</h2><div class="fv-sub">Clique em um tipo para filtrar a lista de chamados abaixo.</div>' + tabMix + '</div>' +
    '<div class="panel"><h2>Principais erros do cliente</h2>' + tl + '</div></div>' +
    '<div class="panel" style="margin-top:18px;"><h2>Chamados' + (FV.tipo ? ' · ' + esc(fvTipo(FV.tipo).nome) : '') + (FV.tema ? ' · ' + esc(fvTema(FV.tema).nome) : '') + '</h2>' + fvListaChamados(arr) + '</div>';
}
// Conferencia: clientes de chamado sem faturamento casado e o contrario; permite apontar o par (fica neste navegador).
function fvConferencia(D) {
  const semFat = {}; D.tk.forEach(t => { if (!D.casa.mapa[t.key]) { const s = semFat[t.key] = semFat[t.key] || { cli: t.cli, ch: 0 }; s.ch++; } });
  const casados = new Set(Object.keys(D.casa.mapa).map(k => D.casa.mapa[k]).filter(Boolean));
  const fatSem = Object.keys(D.fatCli).filter(k => !casados.has(k)).map(k => ({ nome: D.fatCli[k].nome, em: fvEmisTotal(D.fatCli[k]) })).sort((a, b) => b.em - a.em);
  const aSem = Object.keys(semFat).sort((a, b) => semFat[b].ch - semFat[a].ch);
  const chSem = aSem.reduce((s, k) => s + semFat[k].ch, 0), emSem = fatSem.reduce((s, r) => s + r.em, 0), emTot = fvEmisTotal(D.emis);
  const dl = '<datalist id="fvNomes">' + fatSem.slice(0, 400).map(r => '<option value="' + esc(r.nome) + '"></option>').join('') + '</datalist>';
  const linhas = aSem.slice(0, 15).map(k => '<tr><td>' + esc(semFat[k].cli) + '</td><td>' + fvN(semFat[k].ch) + '</td><td style="text-align:left;"><input class="itil-select" list="fvNomes" style="min-width:230px;" placeholder="Cliente do faturamento..." onchange="fvAlias(' + jsStr(k) + ', this.value)"></td></tr>').join('');
  return '<details class="fv-conf" style="margin-top:18px;"' + (FV.conf ? ' open' : '') + ' ontoggle="FV.conf=this.open;"><summary style="cursor:pointer; font-weight:700;">Conferência dos clientes: ' + fvN(aSem.length) + ' com chamado sem faturamento (' + Math.round(100 * chSem / Math.max(D.tk.length, 1)) + '% dos chamados) · ' + fvN(fatSem.length) + ' do faturamento sem chamado (' + Math.round(100 * emSem / Math.max(emTot, 1)) + '% das emissões)</summary>' +
    '<div class="fv-nota">O cruzamento é pelo nome da organização no Movidesk contra o nome do cliente no faturamento (ignorando acentos, parênteses e LTDA/ME). Quando o nome é diferente, aponte o par aqui; fica salvo só neste navegador.</div>' + dl +
    '<table class="fv-tab" style="margin-top:8px;"><thead><tr><th>Cliente do chamado sem faturamento</th><th>Chamados</th><th style="text-align:left;">Apontar o cliente do faturamento</th></tr></thead><tbody>' + (linhas || '<tr><td colspan="3" class="fv-vazio">Todos os clientes com chamado têm faturamento casado.</td></tr>') + '</tbody></table>' +
    '<div class="fv-nota">Maiores emissores do faturamento sem chamado casado: ' + (fatSem.slice(0, 6).map(r => esc(r.nome) + ' (' + fvN(r.em) + ')').join(' · ') || '-') + '</div>' +
    (Object.keys(FV_ALIAS).length ? '<div style="margin-top:8px;"><button type="button" class="export-btn" onclick="FV_ALIAS={}; try{localStorage.removeItem(\'fvAlias\')}catch(e){} FV.casa=null; fvRender();">Limpar os pares apontados (' + Object.keys(FV_ALIAS).length + ')</button></div>' : '') + '</details>';
}
function fvRender() {
  const box = document.getElementById('fvCorpo'); if (!box || !FAT || !FAT.dados) return;
  fvEstilo();
  const D = fvCalc(), ms = fvMesesFat();
  const opt = (v, sel) => ms.map(m => '<option value="' + m + '"' + (m === sel ? ' selected' : '') + '>' + fvMesRot(m) + '</option>').join('');
  const cats = {}; fvBase().forEach(t => { if (t.ym >= FV.de && t.ym <= FV.ate) cats[t.cat] = (cats[t.cat] || 0) + 1; });
  const chips = ['<button type="button" class="fv-chip' + (!FV.cat ? ' on' : '') + '" onclick="fvSet(\'cat\',\'\')">Todas as categorias</button>'].concat(Object.keys(cats).sort((a, b) => cats[b] - cats[a]).slice(0, 7).map(k => '<button type="button" class="fv-chip' + (FV.cat === k ? ' on' : '') + '" onclick="fvSet(\'cat\',' + esc(jsStr(k)) + ')">' + esc(k) + ' <span style="opacity:.75;">' + fvN(cats[k]) + '</span></button>')).join('');
  let crumb = FV.tipo || FV.cli ? '<a onclick="fvIr(null,null,null)">Visão geral</a>' : '<b>Visão geral</b>';
  if (FV.tipo) crumb += ' › ' + (FV.cli ? '<a onclick="fvIr(' + jsStr(FV.tipo) + ',null,null)">' + esc(fvTipo(FV.tipo).nome) + '</a>' : '<b>' + esc(fvTipo(FV.tipo).nome) + '</b>');
  if (FV.cli) { const f = D.fatCli[FV.cli], t0 = D.tk.find(t => (D.casa.mapa[t.key] || t.key) === FV.cli); crumb += ' › <b>' + esc(f ? f.nome : (t0 ? t0.cli : FV.cli)) + '</b>'; }
  const corpo = FV.cli ? fvCamadaCliente(D) : FV.tipo ? fvCamadaTipo(D) : fvCamadaGeral(D);
  const quando = FAT.atualizado_em ? new Date(FAT.atualizado_em).toLocaleString('pt-BR') : '-';
  const base = fvBase().filter(t => t.ym >= FV.de && t.ym <= FV.ate && (!FV.cat || t.cat === FV.cat)).length;
  let ref = 0; D.meses.forEach(m => { ref += (typeof CHAMADOS_ABERTOS !== 'undefined' && CHAMADOS_ABERTOS[m]) || 0; });
  box.innerHTML =
    '<div style="display:flex; flex-wrap:wrap; gap:10px; align-items:center;"><b>De</b><select class="itil-select" onchange="fvSet(\'de\',this.value)">' + opt(0, FV.de) + '</select><b>até</b><select class="itil-select" onchange="fvSet(\'ate\',this.value)">' + opt(0, FV.ate) + '</select>' +
    '<button type="button" class="export-btn" onclick="FAT=null; fvCarrega();">Recarregar</button><span style="font-size:12px; opacity:.7;">faturamento atualizado em ' + esc(quando) + ' · mês corrente acumulado até d-1</span></div>' +
    '<div style="margin-top:10px;">' + chips + '</div><div class="fv-crumb">' + crumb + '</div>' + corpo + fvConferencia(D) +
    (FV.cat ? '' : '<div class="fv-nota">Chamados no recorte: ' + fvN(base) + (ref ? ' · contados no mês pelo painel (Emissões x Chamados): ' + fvN(ref) + ' (diferença: reabertos indevidos pelo Azure e clientes de teste ficam de fora aqui)' : '') + '.</div>');
}
{
  // Faturamento deixa de ser sub-aba: some dos menus e o link antigo leva para a Reuniao Mensal, no fim da pagina.
  document.querySelectorAll('[data-sub="fat"]').forEach(b => b.remove());
  const _k24 = kpiIr;
  kpiIr = function (sub) { if (sub === 'fat') { showTab('reuniaoMensal'); setGiSub('reuniao'); setTimeout(() => { const p = document.getElementById('fvPanel'); if (p) p.scrollIntoView({ behavior: 'smooth' }); }, 80); return; } _k24(sub); };
  const _s24 = showTab;
  showTab = function (name, skip) { if (name === 'fat') { name = 'reuniaoMensal'; try { localStorage.setItem('activeTab', 'reuniaoMensal'); } catch (e) {} } return _s24(name, skip); };
  try { const pf = document.getElementById('tabFaturamento'); if (pf && pf.classList.contains('active')) showTab('reuniaoMensal', true); } catch (e) {}
  const ancora = document.getElementById('tabelaEmissoes'), pa = ancora && ancora.closest('.panel');
  if (pa && !document.getElementById('fvPanel')) {
    pa.insertAdjacentHTML('afterend', '<div class="panel" id="fvPanel" style="margin-top:18px;"><h2>Volume de chamados x emissões <span class="fv-sub" style="font-weight:400;">· faturamento por cliente cruzado com os chamados do Suporte (jan/2026 em diante)</span></h2><div id="fvCorpo"></div></div>');
    try { fvAbre(); } catch (e) { const c = document.getElementById('fvCorpo'); if (c) c.innerHTML = '<div class="panel-sub" style="color:var(--danger);">Não foi possível montar o cruzamento.</div>'; }
  }
}
"""
