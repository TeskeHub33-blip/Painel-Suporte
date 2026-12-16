// Emissoes por mes (so' totais por tipo + clientes como hash curto), calculadas a partir do mesmo Blob que a rotina diaria
// das 09:00 alimenta em /api/faturamento. Alimenta a secao "Emissoes x Chamados" da Reuniao Mensal, que assim se atualiza
// sozinha (sem planilha). Nao expoe nomes nem CNPJs: o formato e' o mesmo de emissoes_mensal.json (build_emissoes.py).
const {get} = require('@vercel/blob');
const crypto = require('crypto');

const CAMINHO = 'faturamento/dados.json';

module.exports = async (req, res) => {
  if (req.method !== 'GET') return res.status(405).json({erro: 'Use GET.'});
  if (!process.env.BLOB_READ_WRITE_TOKEN) return res.status(503).json({erro: 'Blob não configurado.'});
  try {
    const r = await get(CAMINHO, {access: 'private', useCache: false});
    if (!r || r.statusCode !== 200) return res.status(404).json({erro: 'Ainda não há dados de faturamento.'});
    const base = JSON.parse(await new Response(r.stream).text());
    const n = v => Number(v || 0);
    const meses = {};
    const porCliente = {};
    for (const d of base.dados || []) {
      if (!d.mes) continue;
      const m = meses[d.mes] || (meses[d.mes] = {cte: 0, nfse: 0, sistemico: 0, gnre: 0, ciot: 0});
      m.cte += n(d.cte); m.nfse += n(d.nfse); m.sistemico += n(d.sist); m.gnre += n(d.gnre); m.ciot += n(d.ciot);
      const pc = porCliente[d.mes] || (porCliente[d.mes] = {});
      const k = String(d.cnpj);
      pc[k] = (pc[k] || 0) + n(d.cte) + n(d.nfse) + n(d.sist) + n(d.gnre);
    }
    const out = {fonte: 'painel de faturamento do EmiteAí (rotina diária das 09:00)', geradoEm: base.atualizado_em, meses: {}};
    for (const mes of Object.keys(meses).sort()) {
      const clientes = Object.keys(porCliente[mes]).filter(c => porCliente[mes][c] > 0)
        .map(c => crypto.createHash('sha1').update(c).digest('hex').slice(0, 8)).sort();
      out.meses[mes] = {...meses[mes], clientes};
    }
    res.setHeader('Cache-Control', 'public, s-maxage=300, max-age=60');
    return res.status(200).json(out);
  } catch (e) {
    return res.status(502).json({erro: 'Não foi possível ler os dados (' + (e.code || e.message || 'erro') + ').'});
  }
};
