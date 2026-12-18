# -*- coding: utf-8 -*-
"""Tempo e prazo POR RESPONSAVEL (tecnico): cada chamado e' repartido pelos trechos em que ficou no nome de cada pessoa.

Regra (pedida em 18/12/2026): o tempo de atendimento de um tecnico e' o tempo em que o chamado ficou com ELE (descontado o
tempo em Aguardando Cliente), e nao o tempo total do chamado atribuido a quem resolveu. Ex.: 6 meses com a Patricia, repassado
vencido para a Monique e resolvido em 1 dia -> Patricia fica com os 6 meses (e com o atraso), Monique com 1 dia.

Prazo (SLA): quem responde por ele e' quem estava com o chamado no momento em que o prazo acabou (ou, se foi resolvido
antes do prazo, quem resolveu). Quem recebe o chamado ja vencido nao e' cobrado pelo atraso.
"""
from datetime import datetime


def _dt(s):
    return datetime.fromisoformat(str(s).split(".")[0].replace("Z", ""))


def _iso(d):
    return d.strftime("%Y-%m-%dT%H:%M:%S")


def _intervalos_aguardando(t):
    out = []
    for h in (t.get("statusHistories") or []):
        if h and h.get("status") == "Aguardando Cliente" and h.get("changedDate"):
            ini = _dt(h["changedDate"])
            dur = (h.get("permanencyTimeFullTime") or 0)
            out.append((ini, ini.timestamp() + dur))
    return out


def _horas_uteis(ini, fim, ac):
    """Horas entre ini e fim sem o tempo em Aguardando Cliente."""
    a, b = ini.timestamp(), fim.timestamp()
    if b <= a:
        return 0.0
    tot = b - a
    for (i, f) in ac:
        x, y = max(a, i.timestamp()), min(b, f)
        if y > x:
            tot -= (y - x)
    return max(0.0, tot) / 3600.0


def segmentos(t, ref):
    """Retorna (trechos, resp_prazo).
    trechos = [{n: nome, ini, fim, h}] na ordem; resp_prazo = nome de quem responde pelo prazo (ou None).
    `ref` = data de resolucao de referencia (ISO). Sem ref/sem criacao -> ([], None)."""
    if not ref or not t.get("createdDate"):
        return [], None
    criado, fim_total = _dt(t["createdDate"]), _dt(ref)
    if fim_total < criado:
        return [], None
    dono_final = ((t.get("owner") or {}).get("businessName")) or None
    hist = []
    for h in (t.get("ownerHistories") or []):
        if h and h.get("changedDate"):
            hist.append((_dt(h["changedDate"]), ((h.get("owner") or {}).get("businessName")) or None))
    hist.sort(key=lambda x: x[0])
    pontos = [(d, n) for (d, n) in hist if d < fim_total]
    if not pontos:
        pontos = [(criado, dono_final)]
    elif pontos[0][0] > criado:
        pontos.insert(0, (criado, None))
    ac = _intervalos_aguardando(t)
    trechos = []
    for i, (d, n) in enumerate(pontos):
        f = pontos[i + 1][0] if i + 1 < len(pontos) else fim_total
        if not n:
            continue
        h = _horas_uteis(max(d, criado), f, ac)
        if trechos and trechos[-1]["n"] == n and trechos[-1]["fim"] == _iso(max(d, criado)):
            trechos[-1]["fim"] = _iso(f)
            trechos[-1]["h"] = round(trechos[-1]["h"] + h, 2)
        else:
            trechos.append({"n": n, "ini": _iso(max(d, criado)), "fim": _iso(f), "h": round(h, 2)})
    # quem responde pelo prazo
    resp = dono_final
    if t.get("slaSolutionDate"):
        prazo = _dt(t["slaSolutionDate"])
        momento = min(fim_total, prazo)
        for tr in trechos:
            if _dt(tr["ini"]) <= momento <= _dt(tr["fim"]):
                resp = tr["n"]
                break
        else:
            if trechos and momento < _dt(trechos[0]["ini"]):
                resp = trechos[0]["n"]
    if not trechos and dono_final:
        trechos = [{"n": dono_final, "ini": _iso(criado), "fim": _iso(fim_total), "h": round(_horas_uteis(criado, fim_total, ac), 2)}]
    return trechos, resp
