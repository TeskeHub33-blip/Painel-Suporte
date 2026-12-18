# -*- coding: utf-8 -*-
"""v27: indicadores do BONUS no topo da Reuniao Mensal (no lugar do "SLA por mes").

Quatro metas do Suporte (planilha de metas do RH, linhas do Suporte; dados em metas_bonus.json, entregue como
__DADOS.metas_bonus):
  - Deflexao de chamados: 100 artigos KCS publicados no site EmiteAi (total informado: 162)
  - SLA de atendimento >= 95%  -> medido aqui, acumulado do ano (YTD), com a mesma regra de SLA do painel
  - e-NPS do time >= 80        -> media das medicoes ja lancadas
  - Turnover do time <= 12%    -> media dos meses lancados
Cada quadro abre o detalhe mes a mes (acumulado ate cada mes). O SLA abre o painel de SLA (clientes, tecnicos, atrasos).
"""

V27_JS = r"""
// ============================================================
// v27 — indicadores do bonus (topo da Reuniao Mensal)
// ============================================================
function mbDados() { return (window.__DADOS && window.__DADOS.metas_bonus) || null; }
function mbNum(v, d) { return v === null || v === undefined || isNaN(v) ? '-' : Number(v).toLocaleString('pt-BR', { minimumFractionDigits: d || 0, maximumFractionDigits: d || 0 }); }
// SLA do ano: mesma base do % SLA EmiteAi da Reuniao Mensal, mes a mes e acumulado.
function mbSlaAno() {
  const ks = Object.keys(MONTH_YM).sort((a, b) => MONTH_YM[a].localeCompare(MONTH_YM[b]));
  let ac = { no: 0, tot: 0 }, todos = [];
  const meses = ks.map(k => {
    const its = (RESOLVED_MONTHS[k] || []).filter(r => CATEGORIAS_EXCLUIDAS_SLA_EMITEAI.indexOf(r.category || 'Sem categoria') === -1 && entraSla(r));
    const no = its.filter(slaNoPrazo).length; ac = { no: ac.no + no, tot: ac.tot + its.length }; todos = todos.concat(its);
    return { ym: MONTH_YM[k], label: MONTH_LABELS[k], n: its.length, no: no, pct: its.length ? 100 * no / its.length : null, ytd: ac.tot ? 100 * ac.no / ac.tot : null, ytdN: ac.tot };
  }).filter(m => m.n);
  return { meses: meses, pct: ac.tot ? 100 * ac.no / ac.tot : null, n: ac.tot, no: ac.no, itens: todos };
}
function mbEnps(M) {
  const med = (M.enps && M.enps.medicoes) || [];
  const media = med.length ? med.reduce((a, x) => a + x.valor, 0) / med.length : null;
  return { med: med, media: media };
}
function mbTurn(M) {
  const v = ((M.turnover && M.turnover.mensal) || []).map((x, i) => ({ ym: M.meses[i], v: x })).filter(x => x.v !== null);
  return { v: v, media: v.length ? v.reduce((a, x) => a + x.v, 0) / v.length : null };
}
function mbKcs(M) {
  const k = M.kcs, m = (k.mensal || []).map((x, i) => ({ ym: M.meses[i], v: x })).filter(x => x.v !== null);
  const ateSet = m.reduce((a, x) => a + x.v, 0);
  return { meta: k.meta, total: k.total_atual != null ? k.total_atual : ateSet, mensal: m, ateSet: ateSet };
}
function mbTile(cls, valor, rotulo, hint, onclick) {
  return '<div class="kpi ' + cls + '" tabindex="0" role="button" onclick="' + onclick + '" title="Clique para ver mês a mês"><div class="value">' + valor + '</div><div class="label">' + rotulo + '</div><div class="hint">' + hint + '</div></div>';
}
function renderMetasBonus() {
  const M = mbDados();
  if (!M) return '<div class="panel-sub">Sem os indicadores do bônus nesta atualização (metas_bonus.json ausente).</div>';
  const sla = mbSlaAno(), en = mbEnps(M), tn = mbTurn(M), kc = mbKcs(M);
  const metaS = M.sla.meta, metaE = M.enps.meta, metaT = M.turnover.meta;
  const cSla = sla.pct === null ? '' : (sla.pct >= metaS ? 'ok' : (sla.pct >= metaS - 5 ? 'warn' : 'danger'));
  const ult = sla.meses.length ? sla.meses[sla.meses.length - 1] : null;
  const falta = sla.pct === null ? '' : (sla.pct >= metaS ? 'meta batida no acumulado' : 'faltam ' + mbNum(metaS - sla.pct, 1) + ' pp no acumulado');
  return '<div style="grid-column:1/-1; font-size:12px; color:var(--text3); margin:0 0 2px 2px;">Metas do bônus do Suporte — clique em um quadro para ver mês a mês. Fonte: SLA medido neste painel; e-NPS, turnover e KCS da planilha de metas do RH (atualizada em ' + esc(M.atualizado_em) + ').</div>' +
    mbTile(kc.total >= kc.meta ? 'ok' : 'warn', mbNum(kc.total) + ' <span style="font-size:14px; font-weight:500;">/ ' + kc.meta + '</span>', 'Deflexão: artigos KCS publicados', Math.round(100 * kc.total / kc.meta) + '% da meta de ' + kc.meta + ' artigos', "mbDetalhe('kcs')") +
    mbTile(cSla, sla.pct === null ? '-' : mbNum(sla.pct, 1) + '%', 'SLA de atendimento (YTD) · meta ≥ ' + metaS + '%', (ult ? 'acumulado até ' + esc(ult.label) + ' · ' : '') + sla.no + ' de ' + sla.n + ' no prazo · ' + falta, "mbDetalhe('sla')") +
    mbTile(en.media === null ? '' : (en.media >= metaE ? 'ok' : 'danger'), mbNum(en.media, 1), 'e-NPS do time · meta ≥ ' + metaE, en.med.map(x => mbNum(x.valor, 1)).join(' · ') + ' (' + en.med.length + ' pesquisas lançadas; nova em andamento)', "mbDetalhe('enps')") +
    mbTile(tn.media === null ? '' : (tn.media <= metaT ? 'ok' : 'danger'), mbNum(tn.media, 2) + '%', 'Turnover do time · meta ≤ ' + metaT + '%', 'média de ' + tn.v.length + ' meses lançados · último ' + (tn.v.length ? mbNum(tn.v[tn.v.length - 1].v, 2) + '%' : '-'), "mbDetalhe('turn')");
}
function mbNomeMes(ym) { return ['Jan', 'Fev', 'Mar', 'Abr', 'Mai', 'Jun', 'Jul', 'Ago', 'Set', 'Out', 'Nov', 'Dez'][Number(String(ym).slice(5)) - 1] + '/' + String(ym).slice(2, 4); }
function mbDetalhe(k) {
  const M = mbDados(); if (!M) return;
  const st = (v, ok) => v === null ? '<span style="opacity:.5;">-</span>' : '<span class="' + (ok ? 'sl-ok' : 'sl-bad') + '">' + (ok ? '✓ dentro da meta' : '✗ fora da meta') + '</span>';
  let titulo, kpis, linhas, nota = '', cab, extra = '';
  if (k === 'sla') {
    const s = mbSlaAno(), meta = M.sla.meta; titulo = 'SLA de atendimento — acumulado do ano (YTD), meta ≥ ' + meta + '%';
    kpis = [['SLA no ano', mbNum(s.pct, 1) + '%', s.pct >= meta ? 'ok' : 'danger'], ['Chamados no SLA', s.n, ''], ['No prazo', s.no, 'ok'], ['Fora do prazo', s.n - s.no, 'danger'], ['Meta', '≥ ' + meta + '%', '']];
    cab = ['Mês', 'Chamados', 'No prazo', 'Fora', '% do mês', '% acumulado (YTD)', 'Planilha do RH', 'Situação YTD'];
    linhas = s.meses.map(m => { const i = M.meses.indexOf(m.ym), pl = i >= 0 ? M.sla.planilha[i] : null;
      return [m.label, m.n, m.no, m.n - m.no, mbNum(m.pct, 1) + '%', '<b>' + mbNum(m.ytd, 1) + '%</b>', pl === null ? '-' : pl + '%', st(m.ytd, m.ytd >= meta)]; });
    nota = 'Regra única de SLA do painel (EmiteAi: fora Serviços, Melhoria e Terceiros; sem espera por órgão; fechado direto conta pela entrada em Aguardando Cliente). A coluna "Planilha do RH" é o que está lançado na planilha de metas, só para comparar.';
    extra = '<div style="margin-top:10px;"><span class="sl-lnk" onclick="mbAbreSla()">Ver todos os chamados do ano por cliente, técnico e atraso →</span></div>';
  } else if (k === 'kcs') {
    const c = mbKcs(M); titulo = 'Deflexão — ' + c.meta + ' artigos KCS publicados no site EmiteAi';
    kpis = [['Publicados', c.total, c.total >= c.meta ? 'ok' : 'warn'], ['Meta', c.meta, ''], ['% da meta', Math.round(100 * c.total / c.meta) + '%', 'ok'], ['Até setembro (planilha)', c.ateSet, '']];
    cab = ['Mês', 'Publicados no mês', 'Acumulado', 'Situação']; let ac = 0;
    linhas = c.mensal.map(x => { ac += x.v; return [mbNomeMes(x.ym), x.v, '<b>' + ac + '</b>', Math.round(100 * ac / c.meta) + '% da meta']; });
    if (c.total > c.ateSet) linhas.push(['Out a Dez', '+' + (c.total - c.ateSet), '<b>' + c.total + '</b>', Math.round(100 * c.total / c.meta) + '% da meta']);
    nota = M.kcs.nota;
  } else if (k === 'enps') {
    const e = mbEnps(M), meta = M.enps.meta; titulo = 'e-NPS do time — meta ≥ ' + meta;
    kpis = [['Média das pesquisas', mbNum(e.media, 1), e.media >= meta ? 'ok' : 'danger'], ['Pesquisas lançadas', e.med.length, ''], ['Meta', '≥ ' + meta, '']];
    cab = ['Pesquisa', 'e-NPS', 'Média acumulada', 'Situação']; let soma = 0;
    linhas = e.med.map((x, i) => { soma += x.valor; return [mbNomeMes(x.mes), mbNum(x.valor, 1), '<b>' + mbNum(soma / (i + 1), 1) + '</b>', st(x.valor, x.valor >= meta)]; });
    linhas.push(['Em andamento', '-', '-', '<span style="opacity:.6;">aguardando resultado</span>']);
    nota = M.enps.nota;
  } else {
    const t = mbTurn(M), meta = M.turnover.meta; titulo = 'Turnover do time — meta ≤ ' + meta + '%';
    kpis = [['Média dos meses', mbNum(t.media, 2) + '%', t.media <= meta ? 'ok' : 'danger'], ['Meses lançados', t.v.length, ''], ['Maior mês', mbNum(Math.max.apply(null, t.v.map(x => x.v)), 2) + '%', 'warn'], ['Meta', '≤ ' + meta + '%', '']];
    cab = ['Mês', 'Turnover do mês', 'Média acumulada', 'Situação']; let soma = 0;
    linhas = t.v.map((x, i) => { soma += x.v; return [mbNomeMes(x.ym), mbNum(x.v, 2) + '%', '<b>' + mbNum(soma / (i + 1), 2) + '%</b>', st(soma / (i + 1), soma / (i + 1) <= meta)]; });
    nota = 'A meta é a média dos meses lançados na planilha.';
  }
  const lp = document.getElementById('painelExecTbody'), pn = lp && lp.closest('.panel'); if (pn) pn.style.display = 'none';
  document.getElementById('painelExecTitle').textContent = titulo; document.getElementById('painelExecCount').textContent = 'Indicador do bônus';
  document.getElementById('painelExecKpis').style.gridTemplateColumns = 'repeat(' + kpis.length + ', 1fr)';
  document.getElementById('painelExecKpis').innerHTML = kpis.map(x => '<div class="kpi ' + x[2] + '"><div class="value">' + x[1] + '</div><div class="label">' + x[0] + '</div></div>').join('');
  document.getElementById('painelExecCharts').innerHTML = '<div class="panel" style="flex-basis:100%; width:100%; min-height:unset;"><div class="panel-sub">' + esc(nota) + '</div><div class="sl-sc"><table class="sl-tb"><thead><tr>' +
    cab.map(c => '<th data-own="1">' + c + '</th>').join('') + '</tr></thead><tbody>' + linhas.map(r => '<tr>' + r.map(c => '<td>' + c + '</td>').join('') + '</tr>').join('') + '</tbody></table></div>' + extra + '</div>';
  document.getElementById('painelExecOverlay').classList.add('open');
}
function mbAbreSla() { const s = mbSlaAno(); slaDrill({ titulo: 'SLA do ano (YTD) — todos os meses', itens: s.itens, modo: 'res', situ: 'fora', nota: 'Todos os meses de 2026, regra EmiteAi, já filtrado nos que estouraram.' }); }
"""
