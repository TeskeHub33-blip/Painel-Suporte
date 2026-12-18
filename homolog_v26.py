# -*- coding: utf-8 -*-
"""v26: SLA conectado (Ao Vivo + Historico), tabelas ordenaveis e barras do "Principais erros".

1) Qualquer tabela do painel ordena ao clicar no cabecalho (numeros pt-BR, %, datas dd/mm/aaaa, texto).
2) Um unico painel de SLA ("slaDrill") para TODOS os numeros de SLA:
   - Historico (resolvidos): % da Reuniao Mensal (Suporte/EmiteAi), SLA por categoria, "Fora do SLA (mes)".
   - Ao Vivo (abertos): Vencem em 1 hora, Vencem hoje e o novo quadro "SLA vencido".
   O painel mostra os indicadores (clicaveis = filtro), o SLA por cliente, tecnico, equipe, categoria e urgencia
   (ordenavel, clicar na linha filtra a lista) e a lista dos chamados com o atraso, tambem ordenavel. Clicar em cliente,
   tecnico, equipe ou categoria na lista tambem filtra. Tudo usa a mesma regra de SLA (entraSla / slaNoPrazo).
3) Corrige as barras vazias de "Principais erros em todos os tipos" (a classe da barra vivia no CSS do faturamento antigo).
"""

V26_CSS = """
.fat-barh{height:100%; border-radius:6px; transform-origin:left; animation:fatCresce .9s ease both;}
@keyframes fatCresce{from{transform:scaleX(0);}to{transform:scaleX(1);}}
.panel table thead th:not([data-own]):not(.ord), .modal-box table thead th:not([data-own]):not(.ord){cursor:pointer; user-select:none;}
.panel table thead th[data-ord="1"]::after, .modal-box table thead th[data-ord="1"]::after{content:" \\25B2"; font-size:9px; opacity:.7;}
.panel table thead th[data-ord="-1"]::after, .modal-box table thead th[data-ord="-1"]::after{content:" \\25BC"; font-size:9px; opacity:.7;}
.sl-wrap{display:flex; flex-direction:column; gap:14px;}
.sl-esc{font-size:12px; color:var(--text3); display:flex; gap:10px; flex-wrap:wrap; align-items:center;}
.sl-esc a, .sl-lnk{color:#6aa7ff; cursor:pointer; font-weight:600;} .sl-esc a:hover{text-decoration:underline;}
.sl-tabs{display:flex; gap:6px; flex-wrap:wrap; margin-bottom:8px;}
.sl-tab{padding:4px 12px; border-radius:999px; font-size:12px; font-weight:600; cursor:pointer; border:1px solid rgba(127,127,127,.4);}
.sl-tab.on{background:#2563eb; border-color:#2563eb; color:#fff;}
.sl-tb{width:100%; border-collapse:collapse; font-size:12.5px;} .sl-tb th,.sl-tb td{padding:6px 8px; text-align:right; border-bottom:1px solid rgba(127,127,127,.15); white-space:nowrap;}
.sl-tb th:first-child,.sl-tb td:first-child{text-align:left; white-space:normal;} .sl-tb th{cursor:pointer; user-select:none; position:sticky; top:0;}
.sl-tb tr.sl-r{cursor:pointer;} .sl-tb tr.sl-r:hover{background:rgba(37,99,235,.12);} .sl-tb tr.sel{background:rgba(37,99,235,.22);}
.sl-tb td.l{text-align:left; white-space:normal;}
.sl-stack{display:inline-flex; width:110px; height:9px; border-radius:5px; overflow:hidden; background:rgba(127,127,127,.2); vertical-align:middle;}
.sl-stack i{display:block; height:100%;}
.sl-ok{color:#22c3a0; font-weight:700;} .sl-bad{color:#f06c7a; font-weight:700;} .sl-warn{color:#f5b942; font-weight:700;}
.sl-chip{display:inline-flex; gap:6px; align-items:center; padding:3px 10px; border-radius:999px; background:rgba(37,99,235,.2); font-size:12px; margin-right:6px;}
.sl-chip b{cursor:pointer;}
.sl-kpi.sel{outline:2px solid #2563eb;}
.sl-sc{max-height:360px; overflow:auto;}
"""

V26_JS = r"""
// ============================================================
// v26 — tabelas ordenaveis + painel de SLA conectado
// ============================================================
(function sortGlobal() {
  const num = s => {
    s = String(s).replace(/\s+/g, ' ').trim();
    const m = s.match(/^(-?[\d.]*\d(?:,\d+)?)\s*(%|d|h|pp)?(?:\s|$)/);
    if (m) return parseFloat(m[1].replace(/\./g, '').replace(',', '.'));
    const m2 = s.match(/^(-?\d+(?:,\d+)?)/);
    return m2 ? parseFloat(m2[1].replace(',', '.')) : null;
  };
  const dt = s => { const m = String(s).match(/(\d{2})\/(\d{2})\/(\d{4})(?:\D+(\d{2}):(\d{2}))?/); return m ? Date.UTC(+m[3], +m[2] - 1, +m[1], +(m[4] || 0), +(m[5] || 0)) : null; };
  document.addEventListener('click', function (e) {
    const th = e.target.closest && e.target.closest('th');
    if (!th || th.hasAttribute('data-own') || th.classList.contains('ord') || e.target.closest('a,button,input,select')) return;
    const tb = th.closest('table'); if (!tb || tb.classList.contains('no-sort') || !tb.tBodies.length) return;
    if (!th.closest('.panel, .modal-box')) return;
    const body = tb.tBodies[0], rows = Array.from(body.rows);
    if (rows.length < 2 || rows.some(r => r.querySelector('td[colspan]'))) return;
    const idx = Array.from(th.parentNode.children).indexOf(th);
    const dir = th.getAttribute('data-ord') === '-1' ? 1 : (th.getAttribute('data-ord') === '1' ? -1 : (rows.every(r => num(r.cells[idx] ? r.cells[idx].textContent : '') !== null) ? -1 : 1));
    th.parentNode.querySelectorAll('th').forEach(x => x.removeAttribute('data-ord')); th.setAttribute('data-ord', String(dir));
    const val = r => { const t = r.cells[idx] ? r.cells[idx].textContent : ''; const d = dt(t); if (d !== null) return d; const n = num(t); return n !== null ? n : t.toLowerCase(); };
    rows.map((r, i) => ({ r: r, v: val(r), i: i })).sort((a, b) => {
      const A = a.v, B = b.v, na = typeof A === 'number', nb = typeof B === 'number';
      let c = na && nb ? A - B : (na ? 1 : (nb ? -1 : String(A).localeCompare(String(B), 'pt-BR')));
      return (c * dir) || (a.i - b.i);
    }).forEach(x => body.appendChild(x.r));
  });
})();

// ---------- painel de SLA ----------
var SLD = null;
function slFmtH(h) { if (h === null || h === undefined || isNaN(h)) return '-'; return (h < 0 ? '-' : '') + fmtH(Math.abs(h)); }
function slLinhas(items, modo) {
  return items.map(r => {
    const sla = parseDt(r.slaSolutionDate);
    let situ, atraso, quando;
    if (modo === 'res') {
      const res = parseDt(r.resolvedIn); atraso = (res && sla) ? (res - sla) / 36e5 : null;
      situ = (atraso !== null && atraso > 0) ? 'fora' : 'no'; quando = res;
    } else {
      atraso = sla ? (NOW - sla) / 36e5 : null; quando = null;
      situ = atraso !== null && atraso > 0 ? 'vencido' : (sla && brasiliaDateStr(sla) === TODAY_STR ? 'hoje' : 'ok');
    }
    return { r: r, id: r.id, prot: r.protocol, assunto: r.subject || '', cliente: r.clientOrg || 'Sem cliente', tecnico: (modo === 'res' && r.slaResp) || r.ownerName || 'Sem analista',
      equipe: r.ownerTeam || 'Sem equipe', categoria: r.category || 'Sem categoria', urgencia: r.urgency || 'Sem urgência', status: r.status || '',
      sla: sla, quando: quando, atraso: atraso, situ: situ, est: !!r.slaEstimado };
  });
}
var SL_DIMS = [['cliente', 'Cliente'], ['tecnico', 'Técnico'], ['equipe', 'Equipe'], ['categoria', 'Categoria'], ['urgencia', 'Urgência']];
function slCats(modo) { return modo === 'res' ? [['no', 'No prazo', '#22c3a0'], ['fora', 'Fora do prazo', '#f06c7a']] : [['ok', 'No prazo', '#22c3a0'], ['hoje', 'Vencem hoje', '#f5b942'], ['vencido', 'Vencidos', '#f06c7a']]; }

function slaDrill(o) {
  // o = { titulo, itens, modo: 'res'|'ab', situ: filtro inicial, nota, alt: {rotulo, fn} }
  SLD = { o: o, modo: o.modo, linhas: slLinhas(o.itens, o.modo), dim: 'cliente', situ: o.situ || null, sel: null, dsort: { col: o.modo === 'res' ? 'fora' : 'vencido', dir: -1 }, dtodos: false,
    lsort: { col: 'atraso', dir: -1 }, mostrar: 50 };
  document.getElementById('painelExecTitle').textContent = o.titulo;
  const lista = document.getElementById('painelExecTbody'); const pn = lista && lista.closest('.panel'); if (pn) pn.style.display = 'none';
  document.getElementById('painelExecKpis').style.gridTemplateColumns = 'repeat(5, 1fr)';
  document.getElementById('painelExecOverlay').classList.add('open');
  CURRENT_MODAL_KIND = o.modo === 'res' ? 'hist' : 'open';
  slRender();
}
function slBase() { const S = SLD; return S.linhas.filter(l => (!S.situ || l.situ === S.situ)); }
function slFiltradas() { const S = SLD; return slBase().filter(l => !S.sel || l[S.sel.dim] === S.sel.val); }
function slRender() {
  const S = SLD; if (!S) return;
  const todas = S.linhas, cats = slCats(S.modo), vis = slFiltradas();
  document.getElementById('painelExecCount').textContent = vis.length + ' de ' + todas.length + ' chamado(s)';
  CURRENT_MODAL_ITEMS = vis.map(l => l.r);
  const cnt = k => todas.filter(l => l.situ === k).length;
  const kp = (cls, n, rot, hint, k) => '<div class="kpi sl-kpi ' + cls + (S.situ === k ? ' sel' : '') + '" tabindex="0" role="button" onclick="slSitu(' + jsStr(k) + ')" title="Clique para filtrar a lista"><div class="value">' + n + '</div><div class="label">' + rot + '</div>' + (hint ? '<div class="hint">' + hint + '</div>' : '') + '</div>';
  let kh;
  if (S.modo === 'res') {
    const no = cnt('no'), fora = cnt('fora'), tot = no + fora, pct = tot ? Math.round(100 * no / tot) : null;
    const fs = todas.filter(l => l.situ === 'fora' && l.atraso !== null), med = fs.length ? fs.reduce((a, l) => a + l.atraso, 0) / fs.length : null, pior = fs.length ? Math.max.apply(null, fs.map(l => l.atraso)) : null;
    kh = kp('', tot, 'Chamados no SLA', 'clique para ver todos', '') + kp(pct !== null && pct < 90 ? 'danger' : 'ok', pct !== null ? pct + '%' : '-', 'No prazo', no + ' chamados', 'no') + kp(fora ? 'danger' : 'ok', fora, 'Fora do prazo', tot ? Math.round(100 * fora / tot) + '% do total' : '', 'fora') +
      kp('warn', slFmtH(med), 'Atraso médio', 'só dos que estouraram', 'fora') + kp('warn', slFmtH(pior), 'Maior atraso', 'um único chamado', 'fora');
  } else {
    const v = cnt('vencido'), h = cnt('hoje'), ok = cnt('ok'), vs = todas.filter(l => l.situ === 'vencido'), med = vs.length ? vs.reduce((a, l) => a + l.atraso, 0) / vs.length : null, pior = vs.length ? Math.max.apply(null, vs.map(l => l.atraso)) : null;
    kh = kp('', todas.length, 'Abertos com SLA', 'clique para ver todos', '') + kp(v ? 'danger' : 'ok', v, 'Vencidos agora', todas.length ? Math.round(100 * v / todas.length) + '% dos abertos' : '', 'vencido') + kp(h ? 'warn' : 'ok', h, 'Vencem hoje', 'ainda no prazo', 'hoje') +
      kp('warn', slFmtH(med), 'Atraso médio', 'dos vencidos', 'vencido') + kp('warn', slFmtH(pior), 'Maior atraso', 'dos vencidos', 'vencido');
  }
  document.getElementById('painelExecKpis').innerHTML = kh;
  // ---- camada: SLA por dimensao
  const base = S.situ ? todas : todas; // a tabela por dimensao mostra todas as situacoes, so' marca a selecao
  const g = {}; base.forEach(l => { const k = l[S.dim]; const x = g[k] || (g[k] = { k: k, n: 0 }); x.n++; x[l.situ] = (x[l.situ] || 0) + 1; });
  const rowsD = Object.values(g); const okKey = S.modo === 'res' ? 'no' : 'ok', badKey = S.modo === 'res' ? 'fora' : 'vencido';
  rowsD.forEach(x => { x.pct = x.n ? 100 * (x[okKey] || 0) / x.n : 0; });
  const ds = S.dsort; rowsD.sort((a, b) => { const A = ds.col === 'nome' ? a.k : (ds.col === 'n' ? a.n : (ds.col === 'pct' ? a.pct : (a[ds.col] || 0))), B = ds.col === 'nome' ? b.k : (ds.col === 'n' ? b.n : (ds.col === 'pct' ? b.pct : (b[ds.col] || 0)));
    return (typeof A === 'string' ? String(A).localeCompare(String(B), 'pt-BR') : A - B) * ds.dir || b.n - a.n; });
  const lim = S.dtodos ? rowsD.length : 12;
  const th = (c, t) => '<th data-own="1" onclick="slDSort(' + jsStr(c) + ')">' + t + (ds.col === c ? (ds.dir < 0 ? ' \u25BC' : ' \u25B2') : '') + '</th>';
  const dimTabs = '<div class="sl-tabs">' + SL_DIMS.map(d => '<span class="sl-tab' + (S.dim === d[0] ? ' on' : '') + '" onclick="slDim(' + jsStr(d[0]) + ')">' + d[1] + '</span>').join('') + '</div>';
  const tabD = '<div class="sl-sc"><table class="sl-tb"><thead><tr>' + th('nome', SL_DIMS.find(d => d[0] === S.dim)[1]) + th('n', 'Chamados') + cats.map(c => th(c[0], c[1])).join('') + th('pct', '% no prazo') + '<th data-own="1">Distribuição</th></tr></thead><tbody>' +
    rowsD.slice(0, lim).map(x => '<tr class="sl-r' + (S.sel && S.sel.dim === S.dim && S.sel.val === x.k ? ' sel' : '') + '" onclick="slSel(' + jsStr(S.dim) + ',' + jsStr(x.k) + ')"><td>' + esc(x.k) + '</td><td>' + x.n + '</td>' +
      cats.map(c => '<td' + (c[0] === badKey && x[c[0]] ? ' class="sl-bad"' : '') + '>' + (x[c[0]] || 0) + '</td>').join('') + '<td class="' + (x.pct >= 95 ? 'sl-ok' : (x.pct < 85 ? 'sl-bad' : 'sl-warn')) + '">' + Math.round(x.pct) + '%</td><td><span class="sl-stack">' +
      cats.map(c => '<i style="width:' + (100 * (x[c[0]] || 0) / x.n).toFixed(1) + '%; background:' + c[2] + ';"></i>').join('') + '</span></td></tr>').join('') + '</tbody></table></div>' +
    (rowsD.length > 12 ? '<div style="margin-top:6px; font-size:12px;"><span class="sl-lnk" onclick="slTodos()">' + (S.dtodos ? 'Mostrar só os 12 primeiros' : 'Ver todos os ' + rowsD.length) + '</span></div>' : '');
  const chips = (S.situ ? '<span class="sl-chip">Situação: ' + esc((cats.find(c => c[0] === S.situ) || [0, 'Todos'])[1]) + ' <b onclick="slSitu(\'\')">✕</b></span>' : '') + (S.sel ? '<span class="sl-chip">' + esc(SL_DIMS.find(d => d[0] === S.sel.dim)[1]) + ': ' + esc(S.sel.val) + ' <b onclick="slSel(null,null)">✕</b></span>' : '');
  // ---- lista
  const ls = S.lsort, colsL = [['prot', 'Chamado'], ['assunto', 'Assunto'], ['cliente', 'Cliente'], ['tecnico', 'Técnico'], ['equipe', 'Equipe'], ['categoria', 'Categoria'], ['urgencia', 'Urgência'], ['sla', 'Prazo SLA'], [S.modo === 'res' ? 'quando' : 'status', S.modo === 'res' ? 'Resolvido em' : 'Status'], ['atraso', S.modo === 'res' ? 'Atraso / folga' : 'Atraso'], ['situ', 'Situação']];
  const val = (l, c) => (c === 'prot' ? Number(l.id) : l[c]);
  const ord = vis.slice().sort((a, b) => { const A = val(a, ls.col), B = val(b, ls.col); const va = A === null || A === undefined ? -Infinity : (A instanceof Date ? +A : A), vb = B === null || B === undefined ? -Infinity : (B instanceof Date ? +B : B);
    return (typeof va === 'string' ? va.localeCompare(vb, 'pt-BR') : va - vb) * ls.dir; });
  const dd = d => d ? new Date(d.getTime() - 3 * 3600000).toISOString().slice(0, 16).replace('T', ' ').replace(/(\d{4})-(\d{2})-(\d{2})/, '$3/$2/$1') : '-';
  const lab = { no: ['No prazo', 'sl-ok'], fora: ['Fora do prazo', 'sl-bad'], ok: ['No prazo', 'sl-ok'], hoje: ['Vence hoje', 'sl-warn'], vencido: ['Vencido', 'sl-bad'] };
  const lnk = (dim, v) => '<span class="sl-lnk" onclick="slSel(' + jsStr(dim) + ',' + jsStr(v) + ')" title="Filtrar por este valor">' + esc(v) + '</span>';
  const tabL = '<div class="sl-sc" style="max-height:420px;"><table class="sl-tb"><thead><tr>' + colsL.map(c => '<th data-own="1" onclick="slLSort(' + jsStr(c[0]) + ')">' + c[1] + (ls.col === c[0] ? (ls.dir < 0 ? ' \u25BC' : ' \u25B2') : '') + '</th>').join('') + '</tr></thead><tbody>' +
    ord.slice(0, S.mostrar).map(l => '<tr><td class="l">' + ticketLink(l.id, l.prot) + '</td><td class="l">' + esc(l.assunto.slice(0, 70)) + '</td><td class="l">' + lnk('cliente', l.cliente) + '</td><td class="l">' + lnk('tecnico', l.tecnico) + '</td><td class="l">' + lnk('equipe', l.equipe) + '</td><td class="l">' + lnk('categoria', l.categoria) + '</td><td class="l">' + lnk('urgencia', l.urgencia) + '</td><td>' + dd(l.sla) + (l.est ? ' <small title="Sem prazo no Movidesk: estimado pela urgência">(est.)</small>' : '') + '</td><td>' +
      (S.modo === 'res' ? dd(l.quando) : esc(l.status)) + '</td><td class="' + (l.atraso > 0 ? 'sl-bad' : 'sl-ok') + '">' + slFmtH(l.atraso) + '</td><td class="' + lab[l.situ][1] + '">' + lab[l.situ][0] + '</td></tr>').join('') + '</tbody></table></div>' +
    (ord.length > S.mostrar ? '<div style="margin-top:6px; font-size:12px;"><span class="sl-lnk" onclick="slMais()">Mostrar mais 100 (' + (ord.length - S.mostrar) + ' restantes)</span> · a lista completa sai no botão Excel</div>' : '');
  const esc2 = S.o.nota ? '<div class="sl-esc"><span>' + S.o.nota + '</span>' + (S.o.alt ? '<a onclick="slAlt()">' + esc(S.o.alt.rotulo) + '</a>' : '') + '</div>' : '';
  document.getElementById('painelExecCharts').innerHTML = '<div class="sl-wrap" style="flex-basis:100%; width:100%;">' + esc2 +
    '<div class="panel" style="min-height:unset;"><h2>SLA por ' + SL_DIMS.find(d => d[0] === S.dim)[1].toLowerCase() + '</h2><div class="panel-sub">Clique na linha para filtrar a lista abaixo; clique no cabeçalho para ordenar.</div>' + dimTabs + tabD + '</div>' +
    '<div class="panel" style="min-height:unset;"><h2>Chamados</h2><div class="panel-sub">' + (chips || 'Sem filtro') + ' — clique em cliente, técnico, equipe ou categoria para filtrar; no cabeçalho para ordenar.</div>' + tabL + '</div></div>';
}
function slSitu(k) { if (!SLD) return; SLD.situ = (SLD.situ === k || !k) ? null : k; SLD.mostrar = 50; slRender(); }
function slDim(d) { SLD.dim = d; SLD.dtodos = false; slRender(); }
function slSel(dim, val) { SLD.sel = (dim && !(SLD.sel && SLD.sel.dim === dim && SLD.sel.val === val)) ? { dim: dim, val: val } : null; SLD.mostrar = 50; slRender(); }
function slDSort(c) { const d = SLD.dsort; SLD.dsort = { col: c, dir: d.col === c ? -d.dir : (c === 'nome' ? 1 : -1) }; slRender(); }
function slLSort(c) { const d = SLD.lsort; SLD.lsort = { col: c, dir: d.col === c ? -d.dir : (['atraso', 'sla', 'quando'].indexOf(c) >= 0 ? -1 : 1) }; slRender(); }
function slTodos() { SLD.dtodos = !SLD.dtodos; slRender(); }
function slMais() { SLD.mostrar += 100; slRender(); }
function slAlt() { if (SLD && SLD.o.alt) SLD.o.alt.fn(); }

// ---------- ligacoes: onde cada numero de SLA abre o mesmo painel ----------
(function ligaSla() {
  const resetaPainel = () => { const l = document.getElementById('painelExecTbody'); const pn = l && l.closest('.panel'); if (pn) pn.style.display = ''; SLD = null; };
  const _rpe = renderPainelExecutivo;
  renderPainelExecutivo = function () { resetaPainel(); return _rpe.apply(this, arguments); };
  const notaEsc = {
    suporte: 'Escopo <b>Suporte</b>: só o que o Suporte resolve sozinho — fica fora Bug, Melhoria, Terceiros e Serviços.',
    geral: 'Escopo <b>EmiteAi</b>: todo o atendimento — fica fora só Serviços, Melhoria e Terceiros.'
  };
  openModalReuniaoMensalSla = function (mesKey, escopo) {
    let items = itensReuniaoMensalPorMes(mesKey);
    items = items.filter(r => (escopo === 'suporte' ? CATEGORIAS_EXCLUIDAS_SLA_SUPORTE : CATEGORIAS_EXCLUIDAS_SLA_EMITEAI).indexOf(r.category || 'Sem categoria') === -1).filter(r => entraSla(r));
    const outro = escopo === 'suporte' ? 'geral' : 'suporte';
    slaDrill({ titulo: 'SLA ' + (escopo === 'suporte' ? 'Suporte' : 'EmiteAi') + ' — ' + labelReuniaoMensalMes(mesKey), itens: items, modo: 'res', nota: notaEsc[escopo === 'suporte' ? 'suporte' : 'geral'],
      alt: { rotulo: 'Ver o escopo ' + (outro === 'suporte' ? 'Suporte' : 'EmiteAi'), fn: () => openModalReuniaoMensalSla(mesKey, outro) } });
  };
  openModalHistCategoria = function (cat) {
    slaDrill({ titulo: 'SLA — ' + cat + ' (mês)', itens: RESOLVED_MONTH.filter(r => (r.category || 'Sem categoria') === cat && entraSla(r)), modo: 'res', nota: 'Resolvidos no mês corrente, categoria <b>' + esc(cat) + '</b>.' });
  };
  const _hs = openModalHistSimple;
  openModalHistSimple = function (kind) {
    if (kind === 'slaNoPrazoMes') return slaDrill({ titulo: 'SLA do mês — todas as categorias', itens: RESOLVED_MONTH.filter(entraSla), modo: 'res', situ: 'fora', nota: 'Resolvidos no mês corrente com prazo de SLA. Já filtrado nos que estouraram.' });
    return _hs.apply(this, arguments);
  };
  const _om = openModal, AB = { venceEm1Hora: 'Vencem em 1 hora', venceHoje: 'Vencem hoje', slaVencidos: 'SLA vencido agora' };
  openModal = function (name) {
    if (!AB[name]) return _om.apply(this, arguments);
    const itens = TICKETS.filter(t => AGING_EQUIPES.indexOf(t.ownerTeam) !== -1 && t.slaSolutionDate && ['Resolvido', 'Fechado', 'Cancelado'].indexOf(t.status) === -1);
    slaDrill({ titulo: 'SLA dos chamados abertos — ' + AB[name], itens: itens, modo: 'ab', situ: name === 'slaVencidos' ? 'vencido' : (name === 'venceHoje' ? 'hoje' : null),
      nota: 'Abertos das equipes de atendimento que têm prazo de SLA. O “atraso” é a diferença entre agora e o prazo.' });
    if (name === 'venceEm1Hora') { const um = SLD.linhas.filter(l => l.atraso !== null && l.atraso < 0 && l.atraso >= -1).length; document.getElementById('painelExecCount').textContent += ' · ' + um + ' vencem na próxima hora'; }
  };
})();
"""
