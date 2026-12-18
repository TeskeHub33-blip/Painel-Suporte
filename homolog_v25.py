# -*- coding: utf-8 -*-
"""v25: Bugs do Azure com numero e recorrencia (aba Historico) e Pre-analise "e bug ou nao?" (aba Ao Vivo, no lugar da
faixa de quadros que ficava logo abaixo da Escala agora).

Dados dos bugs: bugs_azure.json (work items do tipo Bug do Azure DevOps com o campo Chamado preenchido), entregue na
pagina como __DADOS.bugs_azure. O arquivo e' atualizado por atualizar_bugs_azure.py: no robo, quando houver o segredo
AZURE_DEVOPS_PAT; sem ele, vale a ultima copia gravada no repositorio.

Recorrencia: bugs da mesma funcionalidade cujo titulo (sem o nome do cliente) tem as mesmas palavras-chave (Jaccard
>= 0,5) formam uma situacao. Situacao com 2 ou mais bugs = recorrente. "Recorrencia" = intervalo medio entre os bugs.

Pre-analise: chamados abertos do Suporte (Bug, Duvida ou sem categoria) que ainda nao tem task no Azure nem
[ANALISE IA] registrada. Para cada um: sintoma, se a mesma situacao ja virou bug no Azure, e uma sugestao (provavel bug /
provavel duvida ou servico / verificar) com o que conferir. A decisao (e bug / nao e bug) fica salva no navegador.
"""

V25_CSS = """
/* ===== v25: Bugs do Azure (Historico) e Pre-analise (Ao Vivo) ===== */
.v25-kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:10px 0 14px}
.v25-kpi{background:var(--panel2,rgba(127,127,127,.06));border:1px solid var(--border,rgba(127,127,127,.18));border-radius:10px;padding:10px 12px}
.v25-kpi b{display:block;font-size:22px;line-height:1.1}
.v25-kpi span{font-size:11.5px;color:var(--text-dim,#8a93a6)}
.v25-kpi.warn b{color:#f59e0b}.v25-kpi.bad b{color:#ef4444}
.v25-barra{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:6px 0 4px}
.v25-barra button{font:inherit;font-size:12px;padding:4px 10px;border-radius:999px;border:1px solid var(--border,rgba(127,127,127,.3));background:transparent;color:inherit;cursor:pointer}
.v25-barra button.ativo{background:#ed6da2;border-color:#ed6da2;color:#fff}
.v25-tab{width:100%;border-collapse:collapse;font-size:12.5px}
.v25-tab th{text-align:left;font-size:11px;text-transform:uppercase;letter-spacing:.3px;color:var(--text-dim,#8a93a6);padding:6px 8px;border-bottom:1px solid var(--border,rgba(127,127,127,.2))}
.v25-tab td{padding:7px 8px;border-bottom:1px solid var(--border,rgba(127,127,127,.12));vertical-align:top}
.v25-tab td.n{text-align:right;white-space:nowrap}
.v25-id{display:inline-block;font-weight:600;margin:0 4px 2px 0;white-space:nowrap}
.v25-id.aberto{color:#f59e0b}
.v25-chip{display:inline-block;font-size:11px;padding:1px 8px;border-radius:999px;background:rgba(127,127,127,.14);white-space:nowrap}
.v25-chip.bug{background:rgba(239,68,68,.16);color:#ef4444}
.v25-chip.nao{background:rgba(34,197,94,.16);color:#16a34a}
.v25-chip.ver{background:rgba(245,158,11,.18);color:#d97706}
.v25-chip.rec{background:rgba(237,109,162,.18);color:#ed6da2}
.v25-sint{color:var(--text-dim,#8a93a6);font-size:11.5px;margin-top:3px;max-width:520px}
.v25-conf{font-size:11.5px;margin-top:4px;color:var(--text-dim,#8a93a6)}
.v25-acoes button{font:inherit;font-size:11.5px;padding:3px 8px;margin:0 4px 4px 0;border-radius:6px;border:1px solid var(--border,rgba(127,127,127,.3));background:transparent;color:inherit;cursor:pointer}
.v25-acoes button.sim{border-color:#ef4444;color:#ef4444}.v25-acoes button.nao{border-color:#16a34a;color:#16a34a}
.v25-mais{margin-top:10px;font-size:12px}
"""

V25_JS = r"""
// ===== v25: Bugs do Azure (Historico) e Pre-analise (Ao Vivo) =====
var V25_ADO = 'https://dev.azure.com/emiteai/EmiteAi/_workitems/edit/';
var V25_FECHADOS = {'Conclu\u00eddo': 1, 'Concluido': 1, 'Cancelado': 1, 'Closed': 1, 'Done': 1, 'Removed': 1};
var V25_STOP = {};
'de da do das dos e o a os as em no na nos nas para por com sem ao aos um uma nao erro erros problema cliente ag apos geral sendo esta estao que se ja mais muito via'.split(' ').forEach(function (w) { V25_STOP[w] = 1; });
function v25Tokens(titulo, tiraCliente) {
  var s = String(titulo || '');
  if (tiraCliente) { if (s.indexOf(' - ') >= 0) s = s.split(' - ').slice(1).join(' - '); else if (s.indexOf('-') > 0) s = s.split('-').slice(1).join('-'); }
  s = s.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[^a-z ]/g, ' ');
  var out = {};
  s.split(/\s+/).forEach(function (w) {
    if (!w || w.length < 3 || V25_STOP[w]) return;
    w = w.replace(/(oes|aes)$/, 'ao').replace(/s$/, '');
    out[w] = 1;
  });
  return out;
}
function v25Jaccard(a, b) {
  var ka = Object.keys(a), kb = Object.keys(b); if (!ka.length || !kb.length) return 0;
  var i = 0; ka.forEach(function (k) { if (b[k]) i++; });
  return i / (ka.length + kb.length - i);
}
function v25Dia(iso) { return iso ? new Date(iso) : null; }
function v25Fmt(d) { return d ? d.toLocaleDateString('pt-BR', {day: '2-digit', month: '2-digit', year: '2-digit'}) : '-'; }
function v25Bugs() {
  var arr = (window.__DADOS && window.__DADOS.bugs_azure) || [];
  return arr.filter(function (b) { return b && b.id; });
}
// agrupa em situacoes (mesma funcionalidade + palavras-chave parecidas); calculado uma vez
var V25_CLUSTERS = null;
function v25Clusters() {
  if (V25_CLUSTERS) return V25_CLUSTERS;
  var cl = [];
  v25Bugs().slice().sort(function (a, b) { return String(a.criado).localeCompare(String(b.criado)); }).forEach(function (b) {
    var t = v25Tokens(b.titulo, true); if (!Object.keys(t).length) return;
    var melhor = null, nota = 0;
    cl.forEach(function (c) { if (c.func !== b.func) return; var j = v25Jaccard(t, c.t); if (j > nota) { nota = j; melhor = c; } });
    if (melhor && nota >= 0.5) { melhor.its.push(b); b._cl = melhor; }
    else { var n = {func: b.func, t: t, its: [b]}; cl.push(n); b._cl = n; }
  });
  V25_CLUSTERS = cl;
  return cl;
}
function v25LinkBug(b) {
  var ab = !V25_FECHADOS[b.estado];
  return '<a class="v25-id' + (ab ? ' aberto' : '') + '" href="' + V25_ADO + b.id + '" target="_blank" rel="noopener" title="' + esc((b.titulo || '') + ' · ' + (b.estado || '')) + '">#' + b.id + '</a>';
}
function v25LinkChamado(prot) {
  prot = String(prot || '').trim();
  if (!/^\d{9,14}$/.test(prot)) return '<span style="color:var(--text-dim)">' + esc(prot || '-') + '</span>';
  var t = (typeof findTicketByProtocol === 'function') ? findTicketByProtocol(prot) : null;
  return t ? '<a class="ticket-link" href="' + MOVIDESK_BASE + t.id + '" target="_blank" rel="noopener">' + esc(prot) + '</a>' : esc(prot);
}

// ---------- Historico: Bugs do Azure (numero e recorrencia)
var V25_PERIODO = 90, V25_SO_REC = false;
function v25SetPeriodo(p) { V25_PERIODO = p; renderV25BugsAzure(); }
function v25SetSoRec(v) { V25_SO_REC = v; renderV25BugsAzure(); }
function renderV25BugsAzure() {
  var el = document.getElementById('v25BugsAzure'); if (!el) return;
  var todos = v25Bugs();
  if (!todos.length) {
    el.innerHTML = '<h2>Bugs no Azure — número e recorrência</h2><div class="panel-sub">Sem dados dos bugs do Azure nesta atualização (arquivo bugs_azure.json ausente).</div>';
    return;
  }
  v25Clusters();
  var corte = V25_PERIODO ? new Date(NOW.getTime() - V25_PERIODO * 864e5) : null;
  var bugs = todos.filter(function (b) { return !corte || (v25Dia(b.criado) >= corte); });
  // recorrencia: conta os bugs da mesma situacao dentro do periodo
  var porCl = new Map();
  bugs.forEach(function (b) { var c = b._cl; if (!c) return; if (!porCl.has(c)) porCl.set(c, []); porCl.get(c).push(b); });
  var recs = [];
  porCl.forEach(function (its, c) { if (its.length >= 2) recs.push({c: c, its: its.sort(function (a, b) { return String(a.criado).localeCompare(String(b.criado)); })}); });
  recs.sort(function (a, b) { return b.its.length - a.its.length || String(b.its[b.its.length - 1].criado).localeCompare(String(a.its[a.its.length - 1].criado)); });
  var emRec = new Set(); recs.forEach(function (r) { r.its.forEach(function (b) { emRec.add(b.id); }); });
  var porChamado = {}; bugs.forEach(function (b) { var p = String(b.chamado || '').trim(); if (/^\d{9,14}$/.test(p)) (porChamado[p] = porChamado[p] || []).push(b); });
  var chMulti = Object.keys(porChamado).filter(function (p) { return porChamado[p].length > 1; });
  var abertos = bugs.filter(function (b) { return !V25_FECHADOS[b.estado]; });

  var kpi = function (v, t, cls) { return '<div class="v25-kpi ' + (cls || '') + '"><b>' + v + '</b><span>' + t + '</span></div>'; };
  var linhasRec = recs.slice(0, 40).map(function (r) {
    var its = r.its, prim = v25Dia(its[0].criado), ult = v25Dia(its[its.length - 1].criado);
    var intervalo = its.length > 1 ? Math.round((ult - prim) / 864e5 / (its.length - 1)) : null;
    var cli = {}; its.forEach(function (b) { var n = b.cliente || 'Sem cliente'; cli[n] = (cli[n] || 0) + 1; });
    var cliTxt = Object.keys(cli).sort(function (a, b) { return cli[b] - cli[a]; }).slice(0, 4).map(function (n) { return esc(n) + (cli[n] > 1 ? ' (' + cli[n] + ')' : ''); }).join(', ');
    var nAb = its.filter(function (b) { return !V25_FECHADOS[b.estado]; }).length;
    var voltou = its.some(function (b, i) { return i > 0 && its.slice(0, i).some(function (a) { return a.estado === 'Conclu\u00eddo' && a.fechado && a.fechado < b.criado; }); });
    return '<tr><td style="min-width:220px"><b>' + esc(its[its.length - 1].titulo || '') + '</b>' + (voltou ? ' <span class="v25-chip rec" title="Abriu bug novo depois de um bug da mesma situação ter sido concluído">voltou após correção</span>' : '')
      + '<div class="v25-sint">' + esc(r.c.func || 'Sem funcionalidade') + '</div></td>'
      + '<td style="min-width:200px;max-width:320px">' + its.map(v25LinkBug).join(' ') + '</td>'
      + '<td class="n"><b>' + its.length + '</b></td>'
      + '<td class="n">' + (intervalo === null ? '-' : (intervalo <= 1 ? 'mesmo dia / diário' : 'a cada ' + intervalo + ' dias')) + '</td>'
      + '<td class="n">' + v25Fmt(prim) + ' → ' + v25Fmt(ult) + '</td>'
      + '<td class="n">' + (nAb ? '<b style="color:#f59e0b">' + nAb + '</b>' : '0') + '</td>'
      + '<td style="font-size:11.5px">' + cliTxt + '</td></tr>';
  }).join('') || '<tr><td colspan="7" class="empty-msg">Nenhuma situação com 2 ou mais bugs no período.</td></tr>';

  var lista = (V25_SO_REC ? bugs.filter(function (b) { return emRec.has(b.id); }) : bugs).slice().sort(function (a, b) { return b.id - a.id; });
  var linhasTodos = lista.slice(0, 400).map(function (b) {
    var n = (porCl.get(b._cl) || []).length;
    return '<tr><td>' + v25LinkBug(b) + '</td><td>' + esc(b.titulo || '') + '</td><td>' + v25LinkChamado(b.chamado) + (porChamado[String(b.chamado || '').trim()] && porChamado[String(b.chamado).trim()].length > 1 ? ' <span class="v25-chip rec">' + porChamado[String(b.chamado).trim()].length + ' bugs</span>' : '') + '</td>'
      + '<td>' + esc(b.cliente || '-') + '</td><td>' + esc(b.tipo || '-') + '</td><td>' + esc(b.estado || '-') + '</td><td class="n">' + v25Fmt(v25Dia(b.criado)) + '</td>'
      + '<td class="n">' + (n >= 2 ? '<span class="v25-chip rec">Sim · ' + n + 'x</span>' : 'Não') + '</td></tr>';
  }).join('');

  var bt = function (p, rot) { return '<button type="button" class="' + (V25_PERIODO === p ? 'ativo' : '') + '" onclick="v25SetPeriodo(' + p + ')">' + rot + '</button>'; };
  el.innerHTML = '<h2>Bugs no Azure — número e recorrência</h2>'
    + '<div class="panel-sub">Bugs do Azure DevOps ligados a um chamado (campo Chamado do card). Recorrente = a mesma situação (mesma funcionalidade e mesmas palavras-chave no título, sem o nome do cliente) virou bug 2 ou mais vezes no período. Recorrência = intervalo médio entre um bug e o seguinte. Número em laranja = bug ainda aberto no Azure. Bugs no arquivo: ' + todos.length + ' (desde ' + v25Fmt(v25Dia(todos.reduce(function (m, b) { return b.criado < m ? b.criado : m; }, todos[0].criado))) + ').</div>'
    + '<div class="v25-barra">' + bt(30, '30 dias') + bt(60, '60 dias') + bt(90, '90 dias') + bt(0, 'Tudo') + '</div>'
    + '<div class="v25-kpis">' + kpi(bugs.length, 'Bugs criados no Azure no período') + kpi(emRec.size, 'Bugs em situações recorrentes', emRec.size ? 'warn' : '')
    + kpi(recs.length, 'Situações recorrentes', recs.length ? 'warn' : '') + kpi(bugs.length ? Math.round(emRec.size * 100 / bugs.length) + '%' : '-', 'Taxa de recorrência')
    + kpi(abertos.length, 'Ainda abertos no Azure', abertos.length ? 'bad' : '') + kpi(chMulti.length, 'Chamados com mais de 1 bug') + '</div>'
    + '<h3 style="margin:8px 0 6px;font-size:13.5px">Situações recorrentes</h3>'
    + '<div style="overflow:auto"><table class="v25-tab"><thead><tr><th>Situação (último título)</th><th>Bugs</th><th style="text-align:right">Qtd</th><th style="text-align:right">Recorrência</th><th style="text-align:right">1º → último</th><th style="text-align:right">Abertos</th><th>Clientes</th></tr></thead><tbody>' + linhasRec + '</tbody></table></div>'
    + '<details class="v25-mais"><summary>Todos os bugs do período (' + lista.length + ')</summary>'
    + '<div class="v25-barra"><label style="font-size:12px"><input type="checkbox" ' + (V25_SO_REC ? 'checked' : '') + ' onchange="v25SetSoRec(this.checked)"> só os recorrentes</label></div>'
    + '<div style="overflow:auto;max-height:520px"><table class="v25-tab"><thead><tr><th>Bug</th><th>Título</th><th>Chamado</th><th>Cliente</th><th>Tipo</th><th>Estado</th><th style="text-align:right">Criado</th><th style="text-align:right">Recorrente</th></tr></thead><tbody>' + linhasTodos + '</tbody></table></div></details>';
}

// ---------- Ao Vivo: Pre-analise (e bug ou nao?)
var V25_DEC = {};
try { V25_DEC = JSON.parse(localStorage.getItem('v25PreAnalise') || '{}') || {}; } catch (e) {}
var V25_VER_DECIDIDOS = false, V25_TODOS = false;
var V25_SINAL_BUG = /travad|trav[ao]u|rejei|nao (esta |estao )?(funciona|gera|abre|carrega|emit|atualiz|aparec|encontr|envi|calcul|integr)|parou|lentid|lent[oa]|duplic|sumi|inconsist|processando|falha|erro|bloquead|indisponi|timeout|nao conclu|nao finaliz|divergen|incorret|errad/;
var V25_SINAL_NAO = /como (faco|fazer|configur|cadastr|emit|gerar|alter)|duvida|orienta|treinament|gostaria|solicit|liberar acesso|criar usuario|novo usuario|senha|acesso ao|cadastr(ar|o de)|configurar|parametriz|relatorio de|exportar|onde (fica|encontro|vejo)|e possivel|informac/;
var V25_STATUS_OK = {'Novo': 1, 'Em atendimento': 1, 'Em atendimento - N2': 1, 'Em atendimento - N3': 1, 'Em atendimento - CS': 1, 'Em atendimento - Implanta\u00e7\u00e3o': 1};
function v25Norm(s) { return String(s || '').toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' '); }
function v25TemAnalise(t) {
  var acoes = (typeof GOV_ACTIONS_BY_ID !== 'undefined' && GOV_ACTIONS_BY_ID[String(t.id)]) || [];
  return acoes.some(function (a) { return /\[an[aá]lise ia\]/i.test(a.description || ''); });
}
function v25BugsDoChamado(prot) { prot = String(prot || '').trim(); return v25Bugs().filter(function (b) { return String(b.chamado || '').trim() === prot; }); }
function v25Parecidos(t) {
  var tk = v25Tokens(t.subject, false); if (!Object.keys(tk).length) return [];
  var achados = [];
  v25Clusters().forEach(function (c) {
    var j = v25Jaccard(tk, c.t);
    if (j >= 0.34) achados.push({c: c, j: j});
  });
  return achados.sort(function (a, b) { return b.j - a.j || b.c.its.length - a.c.its.length; }).slice(0, 2);
}
function v25Candidatos() {
  var bugsCh = {}; v25Bugs().forEach(function (b) { bugsCh[String(b.chamado || '').trim()] = 1; });
  return TICKETS.filter(function (t) {
    var cat = t.category || '';
    if (cat && cat !== 'Bug' && cat !== 'D\u00favida') return false;
    if (!String(t.ownerTeam || '').startsWith('Suporte')) return false;
    if (!V25_STATUS_OK[t.status]) return false;
    if (t.taskDevops || bugsCh[String(t.protocol)]) return false;
    if (v25TemAnalise(t)) return false;
    return true;
  });
}
function v25Sugestao(t, parecidos) {
  var txt = v25Norm(t.subject + ' ' + (t.description || '').slice(0, 800) + ' ' + (t.printTexto || ''));
  var bug = V25_SINAL_BUG.test(txt), nao = V25_SINAL_NAO.test(txt);
  if (parecidos.length && bug) return {k: 'bug', rot: 'Provável bug', por: 'sintoma de falha e a mesma situação já virou bug no Azure'};
  if (bug && !nao) return {k: 'bug', rot: 'Provável bug', por: 'texto descreve falha (travado, rejeição, erro, não gera...)'};
  if (nao && !bug) return {k: 'nao', rot: 'Provável dúvida / serviço', por: 'pedido de orientação, acesso, cadastro ou configuração'};
  if (parecidos.length) return {k: 'ver', rot: 'Verificar', por: 'assunto parecido com bug já registrado'};
  return {k: 'ver', rot: 'Verificar', por: bug && nao ? 'tem sinais dos dois lados' : 'texto não deixa claro'};
}
var V25_CONFERIR = {
  bug: 'Reproduzir em homologação · ver universo (outros clientes/cargas) e desde quando × último deploy · linha do tempo no Horus · comparar com caso que funciona · abrir task com evidência',
  nao: 'Conferir cadastro/parâmetro do cliente · checar se existe KB/manual · responder com o passo a passo e mudar a categoria se for o caso',
  ver: 'Pedir print, número do documento e horário se faltar · ver se é regra fiscal (SEFAZ/ANTT) ou cadastro antes de tratar como bug'
};
function v25Decidir(id, v) { if (v) V25_DEC[id] = {v: v, em: new Date().toISOString()}; else delete V25_DEC[id]; try { localStorage.setItem('v25PreAnalise', JSON.stringify(V25_DEC)); } catch (e) {} renderV25PreAnalise(); }
function v25VerDecididos(v) { V25_VER_DECIDIDOS = v; renderV25PreAnalise(); }
function v25VerTodos() { V25_TODOS = true; renderV25PreAnalise(); }
function renderV25PreAnalise() {
  var el = document.getElementById('v25PreAnalise'); if (!el) return;
  var cand = v25Candidatos().map(function (t) {
    var par = v25Parecidos(t), sug = v25Sugestao(t, par);
    var idade = (NOW - new Date(t.createdDate)) / 36e5;
    return {t: t, par: par, sug: sug, idade: idade, dec: V25_DEC[t.id]};
  });
  var pend = cand.filter(function (x) { return !x.dec; }), dec = cand.filter(function (x) { return x.dec; });
  var ordem = {bug: 0, ver: 1, nao: 2};
  pend.sort(function (a, b) { return ordem[a.sug.k] - ordem[b.sug.k] || (b.par.length - a.par.length) || b.idade - a.idade; });
  var lista = V25_VER_DECIDIDOS ? dec : pend;
  var cont = {bug: 0, ver: 0, nao: 0}; pend.forEach(function (x) { cont[x.sug.k]++; });
  var fmtIdade = function (h) { return h < 24 ? Math.round(h) + 'h' : Math.round(h / 24) + 'd'; };
  var linhas = lista.slice(0, V25_TODOS ? 500 : 25).map(function (x) {
    var t = x.t;
    var sint = String(t.description || '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 220);
    var par = x.par.map(function (p) {
      var its = p.c.its, ult = its[its.length - 1];
      return 'Já virou bug: ' + its.slice(-3).map(v25LinkBug).join(' ') + ' <span style="color:var(--text-dim)">' + esc(ult.titulo || '') + (its.length > 1 ? ' · ' + its.length + 'x' : '') + '</span>';
    }).join('<br>');
    var acoes = x.dec
      ? '<span class="v25-chip ' + (x.dec.v === 'bug' ? 'bug' : 'nao') + '">' + (x.dec.v === 'bug' ? 'Marcado: é bug' : 'Marcado: não é bug') + '</span> <button type="button" onclick="v25Decidir(' + t.id + ', null)">desfazer</button>'
      : '<button type="button" class="sim" onclick="v25Decidir(' + t.id + ', \'bug\')">É bug</button><button type="button" class="nao" onclick="v25Decidir(' + t.id + ', \'nao\')">Não é bug</button>';
    return '<tr><td><a class="ticket-link" href="' + MOVIDESK_BASE + t.id + '" target="_blank" rel="noopener">' + esc(t.protocol) + '</a><div class="v25-sint">' + esc(t.status) + ' · ' + fmtIdade(x.idade) + '</div></td>'
      + '<td><b>' + esc(t.subject) + '</b><div class="v25-sint">' + esc(sint) + '</div>' + (par ? '<div class="v25-conf">' + par + '</div>' : '') + '</td>'
      + '<td>' + esc(t.clientOrg || '-') + '<div class="v25-sint">' + esc(t.category || 'Sem categoria') + ' · ' + esc(t.ownerName || '') + '</div></td>'
      + '<td><span class="v25-chip ' + x.sug.k + '">' + x.sug.rot + '</span><div class="v25-sint">' + esc(x.sug.por) + '</div><div class="v25-conf"><b>Conferir:</b> ' + V25_CONFERIR[x.sug.k] + '</div></td>'
      + '<td class="v25-acoes">' + acoes + '</td></tr>';
  }).join('') || '<tr><td colspan="5" class="empty-msg">' + (V25_VER_DECIDIDOS ? 'Nenhum chamado marcado neste navegador.' : 'Nenhum chamado aguardando pré-análise.') + '</td></tr>';
  var kpi = function (v, t, cls) { return '<div class="v25-kpi ' + (cls || '') + '"><b>' + v + '</b><span>' + t + '</span></div>'; };
  el.innerHTML = '<h2>Pré-análise — é bug ou não?</h2>'
    + '<div class="panel-sub">Chamados abertos do Suporte (Bug, Dúvida ou sem categoria; Novo ou em atendimento) que ainda não têm task no Azure nem [ANÁLISE IA]. A sugestão vem do texto do chamado e dos bugs já registrados no Azure; quem confirma é o analista. A marcação "é bug / não é bug" fica salva só neste navegador e serve para a fila de trabalho do dia.</div>'
    + '<div class="v25-kpis">' + kpi(pend.length, 'Aguardando pré-análise', pend.length ? 'warn' : '') + kpi(cont.bug, 'Provável bug', cont.bug ? 'bad' : '') + kpi(cont.ver, 'Verificar') + kpi(cont.nao, 'Provável dúvida / serviço')
    + kpi(pend.filter(function (x) { return x.par.length; }).length, 'Parecidos com bug já registrado', '') + '</div>'
    + '<div class="v25-barra"><button type="button" class="' + (!V25_VER_DECIDIDOS ? 'ativo' : '') + '" onclick="v25VerDecididos(false)">Pendentes (' + pend.length + ')</button><button type="button" class="' + (V25_VER_DECIDIDOS ? 'ativo' : '') + '" onclick="v25VerDecididos(true)">Já marcados (' + dec.length + ')</button></div>'
    + '<div style="overflow:auto"><table class="v25-tab"><thead><tr><th>Chamado</th><th>Sintoma</th><th>Cliente</th><th>Sugestão</th><th>Decisão</th></tr></thead><tbody>' + linhas + '</tbody></table></div>'
    + (!V25_TODOS && lista.length > 25 ? '<div class="v25-mais"><button type="button" onclick="v25VerTodos()">Ver todos (' + lista.length + ')</button></div>' : '');
}
try { renderV25BugsAzure(); } catch (e) { console.error('v25 bugs azure', e); }
try { renderV25PreAnalise(); } catch (e) { console.error('v25 pre-analise', e); }
"""


def aplicar_v25(html):
    # Ao Vivo: a faixa de quadros logo abaixo da Escala agora (gridTop) sai de cena; o JS antigo continua preenchendo
    # o elemento, so' fica oculto. A Pre-analise entra no lugar.
    html = html.replace('<div class="grid" id="gridTop"></div>',
                        '<div class="panel" id="v25PreAnalise" style="margin-top: 18px;"></div>\n'
                        '    <div class="grid" id="gridTop" style="display:none;"></div>', 1)
    # Historico: Bugs do Azure logo depois do Ciclo de vida do Bug
    html = html.replace('<div class="grid" id="gridHist" style="grid-template-columns: 1fr 1fr; margin-top: 18px;"></div>',
                        '<div class="panel" id="v25BugsAzure" style="margin-top: 18px;"></div>\n'
                        '    <div class="grid" id="gridHist" style="grid-template-columns: 1fr 1fr; margin-top: 18px;"></div>', 1)
    return html
