# -*- coding: utf-8 -*-
"""Regra unica de "quando o chamado foi de fato resolvido" (usada por fetch_data.py e build_dashboard.py).

Ciclo de resolucao = o chamado entra em Resolvido (ou em Fechado sem nunca ter sido Resolvido). Se depois sai desse
estado, houve uma REABERTURA, classificada assim (decisao do usuario, 17/12/2026):

  azure          reaberto menos de 60 min depois de resolvido/fechado (integracao do Azure, sem pessoa)   -> vale a 1a resolucao
  timeout        reaberto depois de ter sido FECHADO (fechamento automatico por falta de resposta)          -> vale a 1a resolucao
  agradecimento  o cliente reabriu so' para agradecer                                                         -> vale a 1a resolucao
  outro_assunto  o cliente reabriu para falar de outro assunto                                               -> vale a 1a resolucao
  nao_resolvido  foi fechado/resolvido sem solucao e voltou (padrao quando nao ha texto ou nenhum sinal acima) -> vale a resolucao seguinte,
                 no dia em que foi de fato resolvido (se ainda esta aberto de novo, nao conta como resolvido)

azure e timeout saem so' do historico de status. As demais dependem do texto da primeira mensagem apos a reabertura,
lida pelo robo (fetch_data.atualizar_classes_reabertura) e guardada em reabertura_classes.json — so' a CLASSE, nunca o texto."""
import re
import unicodedata
from datetime import datetime

FINAIS = ("Resolvido", "Fechado")
ARQUIVO_CLASSES = "reabertura_classes.json"
GAP_AZURE_MIN = 60


def _dt(s):
    return datetime.fromisoformat(str(s).split(".")[0].replace("Z", ""))


def historico(t):
    hs = [h for h in (t.get("statusHistories") or []) if h and h.get("changedDate") and h.get("status")]
    return sorted(hs, key=lambda h: h["changedDate"])


def ciclos(t):
    """[{res, tipo, reabertura|None}] — reabertura = {data, anterior, gap_min} quando o chamado voltou a ficar aberto."""
    out, atual, ult, prev = [], None, None, None
    for h in historico(t):
        st, d = h["status"], h["changedDate"]
        if st in FINAIS:
            if atual is None:
                # ref = momento em que o analista de fato entregou. Fechado direto vindo de Aguardando Cliente: vale a ENTRADA em
                # Aguardando Cliente (os dias esperando o fechamento automatico nao sao tempo de atendimento); senao, a propria data.
                ref = prev[1] if (st == "Fechado" and prev and prev[0] == "Aguardando Cliente") else d
                atual = {"res": d, "ref": ref, "tipo": st, "reabertura": None}
                out.append(atual)
            ult = (st, d)
        elif st == "Cancelado":
            continue
        else:
            prev = (st, d)
        if st not in FINAIS and st != "Cancelado" and atual is not None:
            gap = (_dt(d) - _dt(ult[1])).total_seconds() / 60 if ult else 1e9
            atual["reabertura"] = {"data": d, "anterior": ult[0] if ult else None, "gap_min": gap}
            atual = None
    return out


# --- classificacao pelo texto (primeira mensagem apos a reabertura) ---
def _norm(s):
    return unicodedata.normalize("NFD", str(s or "")).encode("ascii", "ignore").decode().lower()


_CORTE = re.compile(r"(em .{0,90}escreveu|on .{0,90}wrote|\bde:|-{3,} ?(original|mensagem)|mensagem original|\bfrom:|enviado:)")
_NAO_RES = re.compile(r"continu|ainda|persist|mesmo (erro|problema)|nao (foi )?(resolv|solucion|funcion|deu certo|corrig)|voltou|novamente|de novo|reincid|segue (com|o|a |apresent)|\bmas\b|nao resolveu|nao funciona")
_OUTRO = re.compile(r"outro assunto|outra (duvida|questao|situacao|solicitacao|demanda|pergunta|coisa)|novo (chamado|problema|assunto|erro)|gostaria de (saber|solicitar|entender)|alem disso|um outro|outro (erro|problema|cliente|cnpj)")
_AGRADECE = re.compile(r"obrigad|agradec|valeu|grat[io]|perfeito|tudo certo|deu certo|funcionou|resolveu|resolvido|\bok\b|\bshow\b|\btop\b|muito bom|excelente")


def classifica_texto(texto):
    """'agradecimento' | 'outro_assunto' | 'nao_resolvido' a partir da mensagem do cliente (so' o inicio, sem o email citado)."""
    t = _norm(texto)
    m = _CORTE.search(t)
    if m:
        t = t[:m.start()]
    t = " ".join(t.split())[:400]
    if not t:
        return "nao_resolvido"
    if _NAO_RES.search(t):
        return "nao_resolvido"
    if _OUTRO.search(t):
        return "outro_assunto"
    if _AGRADECE.search(t) and len(t) <= 220:
        return "agradecimento"
    return "nao_resolvido"


def classe_reabertura(reab, classes, ticket_id):
    if reab["gap_min"] < GAP_AZURE_MIN:
        return "azure"
    if reab["anterior"] == "Fechado":
        return "timeout"
    c = ((classes or {}).get(str(ticket_id)) or {}).get(reab["data"][:19])
    return c or "nao_resolvido"


def reaberturas_pendentes(t, classes):
    """Datas (ISO, 19 chars) de reaberturas que precisam do texto para serem classificadas e ainda nao foram."""
    feito = (classes or {}).get(str(t.get("id"))) or {}
    return [c["reabertura"]["data"][:19] for c in ciclos(t)
            if c["reabertura"] and c["reabertura"]["gap_min"] >= GAP_AZURE_MIN and c["reabertura"]["anterior"] == "Resolvido"
            and c["reabertura"]["data"][:19] not in feito]


def tem_reabertura_azure(t):
    return any(c["reabertura"] and c["reabertura"]["gap_min"] < GAP_AZURE_MIN for c in ciclos(t))


def ref_resolucao(t, classes=None):
    """Data (ISO) em que o chamado foi DE FATO resolvido, ou None se nao conta como resolvido agora.
    Sem historico de status: cai no resolvedIn (exceto Cancelado, que sem historico nao da pra saber)."""
    cs = ciclos(t)
    if not cs:
        if historico(t):
            return None  # tem historico e nunca foi Resolvido/Fechado: cancelado direto ou ainda aberto
        return t.get("resolvedIn") if t.get("status") != "Cancelado" or t.get("resolvedIn") else None
    ref = cs[0]["ref"]
    for i, c in enumerate(cs):
        r = c["reabertura"]
        if r and classe_reabertura(r, classes, t.get("id")) == "nao_resolvido":
            ref = cs[i + 1]["ref"] if i + 1 < len(cs) else None
    return ref


def horas_aguardando_cliente(t, ate):
    """Horas que o chamado ficou em 'Aguardando Cliente' antes de `ate` (ISO) — tempo que nao conta contra o prazo."""
    if not ate:
        return 0.0
    fim, tot = _dt(ate), 0.0
    for h in historico(t):
        if h["status"] != "Aguardando Cliente":
            continue
        ini = _dt(h["changedDate"])
        if ini >= fim:
            continue
        dur = (h.get("permanencyTimeFullTime") or 0) / 3600.0
        tot += max(0.0, min(dur, (fim - ini).total_seconds() / 3600.0))
    return tot


def prazos_base_por_urgencia(chamados):
    """Mediana de (prazo de SLA do Movidesk - criacao - horas aguardando cliente), por urgencia, nos chamados que TEM prazo."""
    import statistics
    acc = {}
    for t in chamados:
        if not t.get("slaSolutionDate") or not t.get("createdDate"):
            continue
        ref = ref_resolucao(t) or t.get("resolvedIn")
        if not ref:
            continue
        h = (_dt(t["slaSolutionDate"]) - _dt(t["createdDate"])).total_seconds() / 3600.0 - horas_aguardando_cliente(t, ref)
        if h > 0:
            acc.setdefault(t.get("urgency") or "Sem urgencia", []).append(h)
    return {u: statistics.median(v) for u, v in acc.items() if len(v) >= 30}


def prazo_estimado(t, ref, bases):
    """Prazo (ISO) para quem nao tem SLA no Movidesk: criacao + prazo tipico da urgencia + tempo aguardando cliente. None se nao da."""
    from datetime import timedelta
    b = (bases or {}).get(t.get("urgency") or "Sem urgencia")
    if b is None or not ref or not t.get("createdDate"):
        return None
    return (_dt(t["createdDate"]) + timedelta(hours=b + horas_aguardando_cliente(t, ref))).strftime("%Y-%m-%dT%H:%M:%S")


def carrega_classes(base_dir):
    import json
    import os
    try:
        with open(os.path.join(base_dir, ARQUIVO_CLASSES), encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}
