# -*- coding: utf-8 -*-
"""v28: tempo e prazo POR TECNICO de acordo com o tempo em que o chamado ficou no nome dele (responsavel.py).

Antes: um chamado que passou 6 meses com a Patricia e foi resolvido em 1 dia pela Monique entrava inteiro (6 meses) na conta da
Monique. Agora: Patricia fica com o tempo dela e com o atraso; Monique com o dia dela e sem cobranca pelo prazo que ja vinha vencido.
Cada chamado traz 'resp' (trechos [nome, inicio, fim]) e 'slaResp' (quem responde pelo prazo, se diferente de quem resolveu).
Chamados com um unico responsavel nao mudam. Valem para: One-on-One, Gamificacao, media da equipe, evolucao mensal e painel de SLA.
"""

V28_JS = r"""
// ============================================================
// v28 — tempo e prazo por tecnico = o que ficou no nome dele
// ============================================================
function tecIso(ms) { return new Date(ms).toISOString().slice(0, 19); }
tecItens = function (items, nome) {
  const out = [];
  (items || []).forEach(r => {
    if (!r.resp) { if (r.ownerName === nome) out.push(r); return; }
    const final = r.ownerName === nome, slaResp = r.slaResp || r.ownerName, meus = r.resp.filter(s => s[0] === nome);
    if (!final && slaResp !== nome) return; // repassado que nao respondia pelo prazo: nao entra na conta dele
    const v = Object.assign({}, r, { _orig: r, _slaOk: slaNoPrazo(r), _semSla: slaResp !== nome, _soSla: !final, ownerName: nome });
    if (meus.length) {
      const ms = meus.reduce((a, s) => a + (parseDt(s[2]) - parseDt(s[1])), 0);
      v.createdDate = meus[0][1]; v.resolvedIn = tecIso(parseDt(meus[0][1]).getTime() + ms);
    }
    out.push(v);
  });
  return out;
};
tecBase = function (arr) { return (arr || []).filter(r => !r._soSla); };
(function () {
  const _entra = entraSla, _no = slaNoPrazo;
  entraSla = function (r) { return r && r._orig ? (_entra(r._orig) && !r._semSla) : _entra(r); };
  slaNoPrazo = function (r) { return r && r._orig ? r._slaOk : _no(r); };
})();
computeIndicadores = function (items) {
  const base = items.filter(r => !r._soSla), total = base.length;
  const mttrH = avg(items.filter(r => r.createdDate && r.resolvedIn).map(r => (parseDt(r.resolvedIn) - parseDt(r.createdDate)) / 3600000));
  const comSla = items.filter(r => entraSla(r)), noPrazo = comSla.filter(r => slaNoPrazo(r)).length;
  const pctSla = comSla.length ? Math.round(noPrazo / comSla.length * 100) : null;
  const reincidencia = base.filter(r => foiReaberto(r)).length;
  return { total, mttrH, pctSla, comSlaLength: comSla.length, reincidencia, pctReincidencia: total ? Math.round(reincidencia / total * 100) : 0 };
};
"""
