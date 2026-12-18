# -*- coding: utf-8 -*-
"""Homologacao v29: painel de detalhe generico (gerDrill) para qualquer numero/grafico do painel.

Mesmo painel do SLA (v26), mas para qualquer conjunto de chamados: totais por Tecnico, Cliente, Equipe, Categoria,
Urgencia e Status, lista completa ordenavel e filtros combinados. kpiTileStatic ganha um 5o argumento
{t: titulo, i: chamados, nota} que o torna clicavel (a producao ignora o argumento e continua igual).
"""

V29_CSS = """
/* ===== HOMOLOGACAO v29: numeros clicaveis ===== */
.kpi[data-ger], #histDiario .kpi[onclick], .kpi[role="button"][onclick] { cursor: pointer; }
.kpi[data-ger]:hover { box-shadow: 0 0 0 1.5px var(--pink) inset; }
.kpi[data-ger]::after { content: 'ver detalhes ›'; display: block; font-size: 10.5px; color: var(--text3); margin-top: 4px; }
.kpi[data-ger]:hover::after { color: var(--pink); }
"""

V29_JS = r"""
// ===== HOMOLOGACAO v29: painel de detalhe generico =====
var GRD = null, GER_REG = {};
var GR_DIMS = [['tecnico', 'Técnico'], ['cliente', 'Cliente'], ['categoria', 'Categoria'], ['urgencia', 'Urgência'], ['equipe', 'Equipe'], ['status', 'Status'], ['mes', 'Mês de abertura']];
function grFechado(r) { return ['Resolvido', 'Fechado', 'Cancelado'].indexOf(r.status) !== -1 || !!(r.resolvidoEm || r.resolvedIn); }
function grLinhas(o) {
  const vistos = new Set(), out = [];
  (o.itens || []).forEach(r => {
    if (!r) return; const k = String(r.protocol || r.id); if (vistos.has(k)) return; vistos.add(k);
    const sla = parseDt(r.slaSolutionDate), res = parseDt(r.resolvidoEm || r.resolvedIn), cri = parseDt(r.createdDate), fech = grFechado(r);
    let atraso = null, sit = 'sem';
    if (sla) { const ref = fech && res ? res : NOW; atraso = (ref - sla) / 36e5; sit = atraso > 0 ? 'fora' : 'no'; }
    out.push({ r: r, id: r.id, prot: r.protocol, assunto: r.subject || '', cliente: r.clientOrg || 'Sem cliente', tecnico: r.ownerName || 'Sem analista', equipe: r.ownerTeam || 'Sem equipe',
      categoria: r.category || 'Sem categoria', urgencia: r.urgency || 'Sem urgência', status: r.status || '', criado: cri, resolvido: fech ? res : null, sla: sla, atraso: atraso, sit: sit, est: !!r.slaEstimado,
      mes: cri ? brasiliaDateStr(cri).slice(0, 7).split('-').reverse().join('/') : '-',
      grupo: o.tag ? o.tag(r) : (fech ? 'Resolvidos' : 'Em aberto') });
  });
  return out;
}
function gerDrill(o) {
  GRD = { o: o, linhas: grLinhas(o), dim: 'tecnico', f: null, sel: null, dsort: { col: 'n', dir: -1 }, lsort: { col: 'criado', dir: -1 }, mostrar: 50, dtodos: false };
  document.getElementById('painelExecTitle').textContent = o.titulo;
  const lista = document.getElementById('painelExecTbody'); const pn = lista && lista.closest('.panel'); if (pn) pn.style.display = 'none';
  document.getElementById('painelExecKpis').style.gridTemplateColumns = 'repeat(5, 1fr)';
  document.getElementById('painelExecOverlay').classList.add('open');
  CURRENT_MODAL_KIND = GRD.linhas.some(l => l.resolvido) ? 'hist' : 'open';
  grRender();
}
function grBase() { return GRD.linhas.filter(l => !GRD.f || (GRD.f.k === 'grupo' ? l.grupo === GRD.f.v : l.sit === GRD.f.v)); }
function grVis() { return grBase().filter(l => !GRD.sel || l[GRD.sel.dim] === GRD.sel.val); }
function grRender() {
  const S = GRD; if (!S) return;
  const todas = S.linhas, vis = grVis();
  document.getElementById('painelExecCount').textContent = vis.length + ' de ' + todas.length + ' chamado(s)';
  CURRENT_MODAL_ITEMS = vis.map(l => l.r);
  const grupos = []; todas.forEach(l => { if (grupos.indexOf(l.grupo) === -1) grupos.push(l.grupo); });
  const cG = g => todas.filter(l => l.grupo === g).length, cS = s => todas.filter(l => l.sit === s).length;
  const kp = (cls, n, rot, hint, k, v) => '<div class="kpi sl-kpi ' + cls + (S.f && S.f.k === k && S.f.v === v ? ' sel' : '') + '" tabindex="0" role="button" onclick="grFiltro(' + jsStr(k) + ',' + jsStr(v) + ')" title="Clique para filtrar a lista"><div class="value">' + n + '</div><div class="label">' + rot + '</div>' + (hint ? '<div class="hint">' + hint + '</div>' : '') + '</div>';
  const tec = new Set(todas.map(l => l.tecnico)).size, cli = new Set(todas.map(l => l.cliente)).size, comSla = cS('no') + cS('fora');
  let kh = kp('', todas.length, 'Chamados', 'clique para ver todos', '', '');
  grupos.slice(0, 2).forEach(g => { kh += kp('', cG(g), esc(g), todas.length ? Math.round(100 * cG(g) / todas.length) + '% do total' : '', 'grupo', g); });
  while (kh.split('class="kpi sl-kpi').length < 4) kh += '<div class="kpi sl-kpi"><div class="value">–</div><div class="label">&nbsp;</div></div>';
  kh += kp(cS('fora') ? 'danger' : 'ok', cS('fora'), 'Fora do prazo (SLA)', comSla ? Math.round(100 * cS('fora') / comSla) + '% dos ' + comSla + ' com SLA' : 'sem chamados com SLA', 'sit', 'fora');
  kh += '<div class="kpi sl-kpi"><div class="value">' + tec + ' · ' + cli + '</div><div class="label">Técnicos · Clientes</div><div class="hint">quantos aparecem aqui</div></div>';
  document.getElementById('painelExecKpis').innerHTML = kh;
  // quebra por dimensao
  const g = {}; todas.forEach(l => { const k = l[S.dim]; const x = g[k] || (g[k] = { k: k, n: 0, fora: 0, comSla: 0, ab: 0 }); x.n++; if (l.sit === 'fora') x.fora++; if (l.sit !== 'sem') x.comSla++; if (!grFechado(l.r)) x.ab++; });
  const rowsD = Object.values(g); rowsD.forEach(x => { x.pct = x.comSla ? 100 * (x.comSla - x.fora) / x.comSla : null; x.res = x.n - x.ab; });
  const ds = S.dsort; rowsD.sort((a, b) => { const A = ds.col === 'nome' ? a.k : (a[ds.col] === null ? -1 : a[ds.col]), B = ds.col === 'nome' ? b.k : (b[ds.col] === null ? -1 : b[ds.col]); return (typeof A === 'string' ? A.localeCompare(B, 'pt-BR') : A - B) * ds.dir || b.n - a.n; });
  const lim = S.dtodos ? rowsD.length : 15;
  const th = (c, t) => '<th data-own="1" onclick="grDSort(' + jsStr(c) + ')">' + t + (ds.col === c ? (ds.dir < 0 ? ' \u25BC' : ' \u25B2') : '') + '</th>';
  const dimTabs = '<div class="sl-tabs">' + GR_DIMS.map(d => '<span class="sl-tab' + (S.dim === d[0] ? ' on' : '') + '" onclick="grDim(' + jsStr(d[0]) + ')">' + d[1] + '</span>').join('') + '</div>';
  const nomeDim = GR_DIMS.find(d => d[0] === S.dim)[1];
  const tabD = '<div class="sl-sc"><table class="sl-tb"><thead><tr>' + th('nome', nomeDim) + th('n', 'Chamados') + th('ab', 'Em aberto') + th('res', 'Resolvidos') + th('fora', 'Fora do prazo') + th('pct', '% no prazo') + '<th data-own="1">Distribuição</th></tr></thead><tbody>' +
    rowsD.slice(0, lim).map(x => '<tr class="sl-r' + (S.sel && S.sel.dim === S.dim && S.sel.val === x.k ? ' sel' : '') + '" onclick="grSel(' + jsStr(S.dim) + ',' + jsStr(x.k) + ')"><td>' + esc(x.k) + '</td><td>' + x.n + '</td><td>' + x.ab + '</td><td>' + x.res + '</td><td' + (x.fora ? ' class="sl-bad"' : '') + '>' + x.fora + '</td><td class="' + (x.pct === null ? '' : (x.pct >= 95 ? 'sl-ok' : (x.pct < 85 ? 'sl-bad' : 'sl-warn'))) + '">' + (x.pct === null ? '–' : Math.round(x.pct) + '%') + '</td><td><span class="sl-stack"><i style="width:' + (100 * x.res / x.n).toFixed(1) + '%; background:#22c3a0;"></i><i style="width:' + (100 * x.ab / x.n).toFixed(1) + '%; background:#f5b942;"></i></span></td></tr>').join('') + '</tbody></table></div>' +
    (rowsD.length > 15 ? '<div style="margin-top:6px; font-size:12px;"><span class="sl-lnk" onclick="grTodos()">' + (S.dtodos ? 'Mostrar só os 15 primeiros' : 'Ver todos os ' + rowsD.length) + '</span></div>' : '') +
    '<div class="panel-sub" style="margin-top:4px;">Distribuição: verde = resolvidos, amarelo = em aberto.</div>';
  const chips = (S.f ? '<span class="sl-chip">' + esc(S.f.k === 'sit' ? 'Fora do prazo' : S.f.v) + ' <b onclick="grFiltro(\'\',\'\')">✕</b></span>' : '') + (S.sel ? '<span class="sl-chip">' + esc(GR_DIMS.find(d => d[0] === S.sel.dim)[1]) + ': ' + esc(S.sel.val) + ' <b onclick="grSel(null,null)">✕</b></span>' : '');
  // lista
  const ls = S.lsort, colsL = [['prot', 'Chamado'], ['assunto', 'Assunto'], ['cliente', 'Cliente'], ['tecnico', 'Técnico'], ['categoria', 'Categoria'], ['urgencia', 'Urgência'], ['status', 'Status'], ['criado', 'Aberto em'], ['resolvido', 'Resolvido em'], ['sla', 'Prazo SLA'], ['atraso', 'Atraso / folga']];
  if (S.o.tag) colsL.splice(1, 0, ['grupo', 'Motivo']);
  const val = (l, c) => (c === 'prot' ? Number(l.id) : l[c]);
  const ord = vis.slice().sort((a, b) => { const A = val(a, ls.col), B = val(b, ls.col); const va = A === null || A === undefined ? -Infinity : (A instanceof Date ? +A : A), vb = B === null || B === undefined ? -Infinity : (B instanceof Date ? +B : B);
    return (typeof va === 'string' ? va.localeCompare(vb, 'pt-BR') : va - vb) * ls.dir; });
  const dd = d => d ? new Date(d.getTime() - 3 * 3600000).toISOString().slice(0, 16).replace('T', ' ').replace(/(\d{4})-(\d{2})-(\d{2})/, '$3/$2/$1') : '-';
  const lnk = (dim, v) => '<span class="sl-lnk" onclick="grSel(' + jsStr(dim) + ',' + jsStr(v) + ')" title="Filtrar por este valor">' + esc(v) + '</span>';
  const tabL = '<div class="sl-sc" style="max-height:420px;"><table class="sl-tb"><thead><tr>' + colsL.map(c => '<th data-own="1" onclick="grLSort(' + jsStr(c[0]) + ')">' + c[1] + (ls.col === c[0] ? (ls.dir < 0 ? ' \u25BC' : ' \u25B2') : '') + '</th>').join('') + '</tr></thead><tbody>' +
    ord.slice(0, S.mostrar).map(l => '<tr><td class="l">' + ticketLink(l.id, l.prot) + '</td>' + (S.o.tag ? '<td class="l">' + esc(l.grupo) + '</td>' : '') + '<td class="l">' + esc(l.assunto.slice(0, 70)) + '</td><td class="l">' + lnk('cliente', l.cliente) + '</td><td class="l">' + lnk('tecnico', l.tecnico) + '</td><td class="l">' + lnk('categoria', l.categoria) + '</td><td class="l">' + lnk('urgencia', l.urgencia) + '</td><td class="l">' + lnk('status', l.status) + '</td><td>' + dd(l.criado) + '</td><td>' + dd(l.resolvido) + '</td><td>' + dd(l.sla) + (l.est ? ' <small>(est.)</small>' : '') + '</td><td class="' + (l.atraso === null ? '' : (l.atraso > 0 ? 'sl-bad' : 'sl-ok')) + '">' + slFmtH(l.atraso) + '</td></tr>').join('') + '</tbody></table></div>' +
    (ord.length > S.mostrar ? '<div style="margin-top:6px; font-size:12px;"><span class="sl-lnk" onclick="grMais()">Mostrar mais 100 (' + (ord.length - S.mostrar) + ' restantes)</span> · a lista completa sai no botão Excel</div>' : '');
  const nota = S.o.nota ? '<div class="sl-esc"><span>' + S.o.nota + '</span></div>' : '';
  document.getElementById('painelExecCharts').innerHTML = '<div class="sl-wrap" style="flex-basis:100%; width:100%;">' + nota +
    '<div class="panel" style="min-height:unset;"><h2>Por ' + nomeDim.toLowerCase() + '</h2><div class="panel-sub">Clique na linha para filtrar a lista abaixo; no cabeçalho para ordenar. Troque a visão nas abas.</div>' + dimTabs + tabD + '</div>' +
    '<div class="panel" style="min-height:unset;"><h2>Chamados</h2><div class="panel-sub">' + (chips || 'Sem filtro') + ' — clique em cliente, técnico, categoria, urgência ou status para filtrar.</div>' + tabL + '</div></div>';
}
function grFiltro(k, v) { if (!GRD) return; GRD.f = (!k || (GRD.f && GRD.f.k === k && GRD.f.v === v)) ? null : { k: k, v: v }; GRD.mostrar = 50; grRender(); }
function grDim(d) { GRD.dim = d; GRD.dtodos = false; grRender(); }
function grSel(dim, val) { GRD.sel = (dim && !(GRD.sel && GRD.sel.dim === dim && GRD.sel.val === val)) ? { dim: dim, val: val } : null; GRD.mostrar = 50; grRender(); }
function grDSort(c) { const d = GRD.dsort; GRD.dsort = { col: c, dir: d.col === c ? -d.dir : (c === 'nome' ? 1 : -1) }; grRender(); }
function grLSort(c) { const d = GRD.lsort; GRD.lsort = { col: c, dir: d.col === c ? -d.dir : (['atraso', 'sla', 'criado', 'resolvido'].indexOf(c) >= 0 ? -1 : 1) }; grRender(); }
function grTodos() { GRD.dtodos = !GRD.dtodos; grRender(); }
function grMais() { GRD.mostrar += 100; grRender(); }
function gerAbre(key) { const d = GER_REG[key]; if (d) gerDrill({ titulo: d.t, itens: typeof d.i === 'function' ? d.i() : d.i, nota: d.nota, tag: d.tag }); }

// kpiTileStatic(cls, valor, rotulo, dica, {t, i, nota}) -> clicavel quando recebe o 5o argumento
(function ligaGer() {
  const _k = kpiTileStatic;
  kpiTileStatic = function (cls, count, label, hint, drill) {
    const h = _k(cls, count, label, hint);
    if (!drill || !drill.i) return h;
    const key = String(drill.t || label) + '|' + String(label); GER_REG[key] = drill;
    return h.replace('<div class="kpi ', '<div data-ger="1" tabindex="0" role="button" onclick="gerAbre(' + jsStr(key) + ')" onkeydown="if(event.key===\'Enter\')gerAbre(' + jsStr(key) + ')" class="kpi ');
  };
  const resetaPainel = () => { GRD = null; };
  const _rpe = renderPainelExecutivo;
  renderPainelExecutivo = function () { resetaPainel(); return _rpe.apply(this, arguments); };
})();
try { renderPainelTms(); } catch (e) {}
try { renderClienteReport(); } catch (e) {}
try { renderHistoricoMes((document.getElementById('selClienteHistorico') || {}).value || null); } catch (e) {}
"""
