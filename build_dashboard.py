# -*- coding: utf-8 -*-
import json
import os
import re
import sys
from datetime import datetime, timedelta
import resolucao
import responsavel

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_PATH = os.path.join(BASE_DIR, "tickets_full.json")
RESOLVED_PATH = os.path.join(BASE_DIR, "resolved_today.json")
LOGO_B64_PATH = os.path.join(BASE_DIR, "ref_assets", "logo_b64.txt")
# HOMOLOG=1 gera a versao v2 (tema claro + visao Fluxo) em dashboard_homolog.html, publicada em /homolog/;
# sem a variavel, o comportamento e a saida sao exatamente os do painel atual.
HOMOLOG = os.environ.get("HOMOLOG") == "1"
OUT_PATH = os.path.join(BASE_DIR, "dashboard_homolog.html" if HOMOLOG else "dashboard_suporte.html")
# DADOS_EXTERNOS=1: a pagina sai SEM dados (so' codigo) e busca dados.json ao abrir; os dados vao para DADOS_PATH.
# Assim o HTML so' muda quando o codigo muda (e a Vercel so' faz deploy nesse caso). Por enquanto so' na homologacao
# (padrao: ligado em producao e homologacao; DADOS_EXTERNOS=0 gera a pagina antiga, com os dados dentro do HTML).
_DE = os.environ.get("DADOS_EXTERNOS", "auto")
DADOS_EXTERNOS = True if _DE == "auto" else _DE == "1"
DADOS_PATH = os.path.join(BASE_DIR, "dados.json")

with open(LOGO_B64_PATH, encoding='ascii') as f:
    LOGO_B64 = f.read().strip()

NOW_UTC_STR = sys.argv[1] if len(sys.argv) > 1 else None
now_iso = (NOW_UTC_STR or datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S"))
now = datetime.strptime(now_iso, "%Y-%m-%dT%H:%M:%S")
now_brasilia = now - timedelta(hours=3)

with open(DATA_PATH, encoding='utf-8-sig') as f:
    raw_tickets = json.load(f)

try:
    with open(RESOLVED_PATH, encoding='utf-8-sig') as f:
        raw_resolved = json.load(f)
except FileNotFoundError:
    raw_resolved = []

def clean_status_histories(raw_list):
    out = []
    for h in (raw_list or []):
        out.append({
            'status': h.get('status'),
            'changedDate': h.get('changedDate'),
            'permanencyTimeFullTime': h.get('permanencyTimeFullTime'),
            'permanencyTimeWorkingTime': h.get('permanencyTimeWorkingTime'),
        })
    return out

# Historico de troca de RESPONSAVEL (dono) do chamado — usado pro indicador N2 "tempo pra assumir
# chamado na fila N2" e "tempo de atendimento depois que assumiu": statusHistories sozinho so' diz
# QUANDO o chamado entrou no status 'Em atendimento - N2', nao QUEM/QUANDO um tecnico N2 de fato
# assumiu a titularidade dele. So' mantido pro mes corrente (mesmo motivo do statusHistories).
def clean_owner_histories(raw_list):
    out = []
    for h in (raw_list or []):
        owner = h.get('owner') or {}
        out.append({
            'ownerTeam': h.get('ownerTeam'),
            'ownerName': owner.get('businessName'),
            'changedDate': h.get('changedDate'),
        })
    return out


# Notas/acoes de chamados as vezes trazem links de anexo com URLs assinadas do S3 do Movidesk
# (AWSAccessKeyId=...&Signature=...) ou outras credenciais coladas por engano — removidas antes de
# qualquer texto de acao ser embutido no HTML publicado, para nao vazar nada na pagina publica.
_S3_PRESIGNED_RE = re.compile(r'https://s3\.amazonaws\.com/\S+')
_AWS_KEY_RE = re.compile(r'AKIA[0-9A-Z]{16}')

def redact_secrets(text):
    if not text:
        return text
    text = _S3_PRESIGNED_RE.sub('[anexo removido]', text)
    text = _AWS_KEY_RE.sub('[chave removida]', text)
    return text

def clean_actions(raw_list):
    out = []
    for a in (raw_list or []):
        out.append({
            'description': redact_secrets(a.get('description') or ''),
            'createdDate': a.get('createdDate'),
            'type': a.get('type'),
        })
    return out

GENERIC_EMAIL_DOMAINS = {
    'gmail.com', 'hotmail.com', 'hotmail.com.br', 'outlook.com', 'outlook.com.br',
    'yahoo.com', 'yahoo.com.br', 'live.com', 'live.com.br', 'icloud.com',
    'uol.com.br', 'bol.com.br', 'terra.com.br', 'msn.com',
}

def company_name_from_domain(domain):
    domain = (domain or '').lower().strip()
    if not domain or domain in GENERIC_EMAIL_DOMAINS:
        return None
    # remove sufixos comuns de dominio (.com.br, .com, .ind.br, .net, .me, etc.)
    label = re.sub(r'\.(com|net|org|ind|log|me)(\.br)?$', '', domain)
    label = re.sub(r'\.br$', '', label)
    if not label:
        return None
    words = re.split(r'[.\-_]+', label)
    return ' '.join(w.capitalize() for w in words if w)

def extract_org(clients_list):
    # Sempre resolve para a EMPRESA do cliente, nunca para o nome de uma pessoa fisica:
    # 1) se o Movidesk retornou um client do tipo organizacao (personType == 2), usa o nome dele.
    # 2) senao, o client e' uma PESSOA (personType 1, ex.: quem abriu o chamado) — nesse caso a
    #    organizacao real vem aninhada em client["organization"] (precisa do $expand aninhado
    #    clients($expand=organization) no fetch_data.py; sem isso o campo vem ausente). Usa o nome
    #    OFICIAL da organizacao aqui, em vez de adivinhar pelo dominio do email — caso contrario o
    #    mesmo cliente fica fragmentado em dois nomes diferentes na aba Clientes (ex.: chamados com
    #    contato pessoa ca[iam] em "3zx", inferido do dominio do email, enquanto chamados com a
    #    organizacao como client direto ficavam em "✴️ 3ZX (24x7)", o nome oficial — confirmado
    #    2026-08-24: cliente 3ZX com 6 chamados abertos no Movidesk, so' 2 apareciam no painel).
    # 3) so' cai pro dominio do e-mail se nem isso existir (contato sem organizacao vinculada).
    # 4) se nada disso for possivel, marca como "Sem cliente" (nunca usa nome de pessoa).
    clients_list = clients_list or []
    orgs = [c for c in clients_list if c.get('personType') == 2]
    if orgs:
        return orgs[0].get('businessName') or 'Sem cliente'
    for c in clients_list:
        org = c.get('organization')
        if org and org.get('businessName'):
            return org['businessName']
    for c in clients_list:
        email = c.get('email') or ''
        m = re.search(r'@([\w.-]+)$', email)
        if m:
            nome = company_name_from_domain(m.group(1))
            if nome:
                return nome
    return 'Sem cliente'

# Campo customizado "Motivo de Priorizacao" no Movidesk (customFieldId 248215) — MULTI-SELECAO
# (o agente pode marcar mais de um motivo ao mesmo tempo, ex.: "Carga parada (saida de veiculo)"
# E "Whatsapp" juntos no mesmo chamado). Valores possiveis confirmados: "Carga parada (saida de
# veiculo)", "Posto fiscal", "Impacto financeiro", "Outros", "Whatsapp". Preenchido independente
# da tag "Priorizado" — alguns chamados tem so' a tag, outros so' o campo, entao o painel
# considera priorizado se QUALQUER um dos dois estiver presente.
#
# Retorna TODOS os itens marcados juntos numa string separada por "; " (nao so' o primeiro) — um
# extract que pegasse so' items[0] perderia chamados onde o motivo relevante (ex.: carga parada)
# fosse o SEGUNDO item marcado, nao o primeiro. O separador "; " deixa buscas por substring (via
# regex/includes) funcionando normalmente pra checar se UM motivo especifico esta entre os
# marcados, e quem precisa da lista completa (ex.: breakdown por motivo) faz split("; ").
MOTIVO_PRIORIZACAO_FIELD_ID = 248215
def extract_motivo_priorizacao(custom_field_values):
    for cf in (custom_field_values or []):
        if cf.get('customFieldId') == MOTIVO_PRIORIZACAO_FIELD_ID:
            items = cf.get('items') or []
            nomes = [it.get('customFieldItem') for it in items if it.get('customFieldItem')]
            if nomes:
                return '; '.join(nomes)
    return None

# Campo personalizado "Task Devops": numero da task do Azure DevOps associada ao chamado (ex.: 23492).
TASK_DEVOPS_FIELD_ID = 152248
def extract_task_devops(custom_field_values):
    for cf in (custom_field_values or []):
        if cf.get('customFieldId') == TASK_DEVOPS_FIELD_ID:
            v = str(cf.get('value') or '').strip()
            if v:
                return v[:40]
    return None

MESES_PT = ['Janeiro','Fevereiro','Marco','Abril','Maio','Junho','Julho','Agosto','Setembro','Outubro','Novembro','Dezembro']
def month_label(dt):
    return f"{MESES_PT[dt.month-1]}/{dt.year}"

def month_offset_date(base_dt, offset):
    y, m = base_dt.year, base_dt.month - offset
    while m <= 0:
        m += 12
        y -= 1
    return datetime(y, m, 1)

# campos minimos necessarios no cliente (reduz payload e evita vazar HTML de descricao etc.)
clean = []
for t in raw_tickets:
    owner = t.get('owner') or {}
    primeira_acao = (t.get('actions') or [{}])[0]
    clean.append({
        'id': t.get('id'),
        'protocol': t.get('protocol'),
        'subject': t.get('subject') or '',
        'description': redact_secrets(primeira_acao.get('description') or ''),
        'temPrint': bool(t.get('temPrint')),
        'printTexto': redact_secrets(t.get('printTexto') or '')[:600],
        'category': t.get('category'),
        'urgency': t.get('urgency'),
        'status': t.get('status'),
        'ownerTeam': t.get('ownerTeam'),
        'ownerName': owner.get('businessName') or 'Sem tecnico',
        'createdDate': t.get('createdDate'),
        'lastUpdate': t.get('lastUpdate'),
        'lastActionDate': t.get('lastActionDate'),
        'origin': t.get('origin'),
        'chatGroup': t.get('chatGroup'),
        'tags': t.get('tags') or [],
        'slaSolutionDate': t.get('slaSolutionDate'),
        'reopenedIn': t.get('reopenedIn'),
        'clientOrg': extract_org(t.get('clients')),
        'statusHistories': clean_status_histories(t.get('statusHistories')),
        'motivoPriorizacao': extract_motivo_priorizacao(t.get('customFieldValues')),
        'taskDevops': extract_task_devops(t.get('customFieldValues')),
        'interacoesCliente': t.get('interacoesCliente'),
        'lastComment': ({'description': redact_secrets((t['lastComment'].get('description') or '')[:300]),
                         'createdDate': t['lastComment'].get('createdDate'), 'type': t['lastComment'].get('type')}
                        if t.get('lastComment') else None),
    })

clean_resolved = []
for t in raw_resolved:
    owner = t.get('owner') or {}
    clean_resolved.append({
        'id': t.get('id'),
        'protocol': t.get('protocol'),
        'subject': t.get('subject') or '',
        'category': t.get('category'),
        'resolvedIn': t.get('resolvedIn'),
        'resolvedInFirstCall': bool(t.get('resolvedInFirstCall')),
        'actionCount': t.get('actionCount'),
        'origin': t.get('origin'),
        'ownerName': owner.get('businessName') or 'Sem tecnico',
        'ownerTeam': t.get('ownerTeam'),
        'clientOrg': extract_org(t.get('clients')),
    })

CLASSES_REAB = resolucao.carrega_classes(BASE_DIR)
PRAZOS_BASE = {}  # prazo tipico de SLA por urgencia (so' p/ resolvidos SEM prazo no Movidesk); preenchido antes de montar os meses

def first_resolved_date(t):
    """Data de resolucao de REFERENCIA (resolucao.py): 1a resolucao (ou o 1o Fechado se nunca foi Resolvido), exceto quando
    o chamado voltou por nao ter sido resolvido — ai vale a resolucao seguinte. Sem historico, resolvedIn."""
    return resolucao.ref_resolucao(t, CLASSES_REAB) or t.get('resolvedIn')

def clean_month_record(t, keep_status_histories):
    owner = t.get('owner') or {}
    rec = {
        'id': t.get('id'),
        'protocol': t.get('protocol'),
        'subject': t.get('subject') or '',
        'category': t.get('category') or 'Sem categoria',
        'urgency': t.get('urgency') or 'Sem urgencia',
        'resolvedIn': t.get('resolvedIn'),
        'resolvidoEm': first_resolved_date(t),
        'reaberturaIndevida': resolucao.tem_reabertura_azure(t),
        'slaSolutionDate': t.get('slaSolutionDate') or resolucao.prazo_estimado(t, resolucao.ref_resolucao(t, CLASSES_REAB), PRAZOS_BASE),
        'slaEstimado': (not t.get('slaSolutionDate')) and bool(resolucao.prazo_estimado(t, resolucao.ref_resolucao(t, CLASSES_REAB), PRAZOS_BASE)),
        'origin': t.get('origin'),
        'ownerName': owner.get('businessName') or 'Sem tecnico',
        'createdDate': t.get('createdDate'),
        'resolvedInFirstCall': bool(t.get('resolvedInFirstCall')),
        'actionCount': t.get('actionCount'),
        'ownerTeam': t.get('ownerTeam'),
        'status': t.get('status'),
        'reopenedIn': t.get('reopenedIn'),
        'clientOrg': extract_org(t.get('clients')),
        'tags': t.get('tags') or [],
    }
    # Reparte o chamado entre os responsaveis (responsavel.py): so' quando mais de uma pessoa ficou com ele. 'resp' = trechos
    # [nome, inicio, fim]; 'slaResp' = quem responde pelo prazo, se for diferente de quem resolveu.
    try:
        _tr, _rp = responsavel.segmentos(t, rec['resolvidoEm'])
        if len({x['n'] for x in _tr}) > 1:
            rec['resp'] = [[x['n'], x['ini'], x['fim']] for x in _tr]
            if _rp and _rp != rec['ownerName']:
                rec['slaResp'] = _rp
    except Exception:
        pass
    # Chamados que passaram por 'Em atendimento - N2' mantem statusHistories/ownerHistories tambem nos meses
    # anteriores (poucos chamados, payload pequeno): alimentam o historico mensal das metas do N1/N2
    # (assertividade de analise e tempos do N2), que antes so' existia pro mes corrente.
    passou_n2 = any((h or {}).get('status') == 'Em atendimento - N2' for h in (t.get('statusHistories') or []))
    if keep_status_histories or passou_n2:
        rec['statusHistories'] = clean_status_histories(t.get('statusHistories'))
        rec['ownerHistories'] = clean_owner_histories(t.get('ownerHistories'))
        # customFieldValues (Motivo de Priorizacao) so' e' buscado pelo fetch_data.py pro mes
        # CORRENTE dos resolvidos (mesmo custo-beneficio de so' manter statusHistories no mes
        # corrente) — por isso condicionado ao mesmo flag keep_status_histories.
        rec['motivoPriorizacao'] = extract_motivo_priorizacao(t.get('customFieldValues'))
    return rec

# Carrega todos os meses disponiveis desde janeiro/2026 (0 = corrente, 1 = mes anterior, etc.) —
# a quantidade de arquivos resolved_month_N.json cresce automaticamente mes a mes (ver fetch_data.py).
# statusHistories so e mantido para o mes corrente (usado nas metricas de Bug da aba Historico);
# meses mais antigos ficam sem esse campo pra nao inflar demais o payload do dashboard.
qtd_meses = 0
while os.path.exists(os.path.join(BASE_DIR, f"resolved_month_{qtd_meses}.json")):
    qtd_meses += 1
qtd_meses = max(qtd_meses, 1)

resolved_months_clean = {}
_brutos = {}
month_labels = {}
for offset in range(qtd_meses):
    path = os.path.join(BASE_DIR, f"resolved_month_{offset}.json")
    try:
        with open(path, encoding='utf-8-sig') as f:
            raw = json.load(f)
    except FileNotFoundError:
        raw = []
    _brutos[offset] = raw
    month_labels[str(offset)] = month_label(month_offset_date(now, offset))

PRAZOS_BASE.update(resolucao.prazos_base_por_urgencia([t for r in _brutos.values() for t in r]))
print('[info] prazo tipico de SLA por urgencia (h, descontado o tempo aguardando cliente):', {k: round(v, 1) for k, v in PRAZOS_BASE.items()})
for _o, _raw in _brutos.items():
    resolved_months_clean[str(_o)] = [clean_month_record(t, _o == 0) for t in _raw]
clean_resolved_month = resolved_months_clean['0']  # mantem nome usado no resto do script (mes corrente)

# Acoes/notas dos chamados tecnicos (Bug/Melhoria/Servicos) resolvidos no mes corrente — usadas so'
# pra achar, no log do DevOps/Azure, o comentario que marca task em validacao/impedimento. So existe
# pro mes corrente (mesma limitacao do statusHistories).
try:
    with open(os.path.join(BASE_DIR, "resolved_month_0_actions.json"), encoding='utf-8-sig') as f:
        raw_bug_actions = json.load(f)
except FileNotFoundError:
    raw_bug_actions = []
actions_by_id = {str(t.get('id')): clean_actions(t.get('actions')) for t in raw_bug_actions if t.get('id') is not None}

# Acoes dos chamados candidatos a expurgo retroativo de SLA por indisponibilidade de orgao
# governamental (resolvidos em 2026 e fora do prazo, ou ainda abertos) — ver fetch_data.py.
try:
    with open(os.path.join(BASE_DIR, "gov_check_actions.json"), encoding='utf-8-sig') as f:
        raw_gov_actions = json.load(f)
except FileNotFoundError:
    raw_gov_actions = []
gov_actions_by_id = {str(t.get('id')): clean_actions(t.get('actions')) for t in raw_gov_actions if t.get('id') is not None}

tickets_json = json.dumps(clean, ensure_ascii=False)
resolved_json = json.dumps(clean_resolved, ensure_ascii=False)
resolved_month_json = json.dumps(clean_resolved_month, ensure_ascii=False)


def _json_opcional(nome):
    # Arquivos de apoio da secao "Emissoes x Chamados" (Reuniao Mensal): se faltarem, a secao
    # simplesmente mostra aviso em vez de derrubar o build.
    try:
        with open(os.path.join(BASE_DIR, nome), encoding='utf-8-sig') as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):
        return {}


emissoes_json = json.dumps(_json_opcional("emissoes_mensal.json"), ensure_ascii=False, separators=(',', ':'))
_pesq = _json_opcional("pesquisa_satisfacao.json").get("respostas") or {}
# [id do chamado, tipo, valor] — so' o necessario pra juntar com os chamados fechados no JS
pesquisa_movidesk_json = json.dumps([[v["i"], v.get("t"), v.get("v")] for v in _pesq.values()], separators=(',', ':'))
sensedata_nps_json = json.dumps(_json_opcional("sensedata_nps.json"), ensure_ascii=False, separators=(',', ':'))
month_ym_json = json.dumps({str(o): f"{month_offset_date(now, o).year}-{month_offset_date(now, o).month:02d}" for o in range(qtd_meses)})
chamados_abertos_json = json.dumps(_json_opcional("chamados_abertos_mensal.json"), ensure_ascii=False, separators=(',', ':'))
# Chamados abertos por mes E por cliente (mesmo criterio da contagem mensal: Suporte, sem Cancelados, sem Melhoria) —
# permite tirar do total mensal os clientes do TMS Admin. So' existe para os meses que tem cache created_raw.
def _abertos_por_cliente():
    import glob
    from collections import Counter
    saida = {}
    for fn in sorted(glob.glob(os.path.join(BASE_DIR, "created_raw_*.json"))):
        chave = os.path.basename(fn)[len("created_raw_"):-len(".json")]
        try:
            with open(fn, encoding="utf-8") as f:
                dados_mes = json.load(f)
        except Exception:
            continue
        c = Counter()
        for t in dados_mes:
            if str(t.get("ownerTeam") or "").startswith("Suporte") and t.get("status") != "Cancelado" and t.get("category") != "Melhoria":
                c[extract_org(t.get("clients"))] += 1
        saida[chave] = dict(c)
    return saida
chamados_abertos_cli_json = json.dumps(_abertos_por_cliente(), ensure_ascii=False, separators=(',', ':'))
resolved_months_json = json.dumps(resolved_months_clean, ensure_ascii=False)
month_labels_json = json.dumps(month_labels, ensure_ascii=False)
actions_by_id_json = json.dumps(actions_by_id, ensure_ascii=False)
gov_actions_by_id_json = json.dumps(gov_actions_by_id, ensure_ascii=False)

# Referencias de dados dentro do template: embutidas (JSON literal) ou lidas de __DADOS (carregado do dados.json).
_DADOS_VALS = {
    'tickets': tickets_json, 'emissoes': emissoes_json, 'chamados_abertos': chamados_abertos_json, 'chamados_abertos_cli': chamados_abertos_cli_json,
    'sensedata_nps': sensedata_nps_json, 'pesquisa_movidesk': pesquisa_movidesk_json, 'month_ym': month_ym_json,
    'resolved': resolved_json, 'resolved_month': resolved_month_json, 'resolved_months': resolved_months_json,
    'month_labels': month_labels_json, 'actions_by_id': actions_by_id_json, 'gov_actions_by_id': gov_actions_by_id_json,
    'now_br': now_brasilia.strftime('%d/%m/%Y %H:%M'), 'now_iso': json.dumps(now_iso + 'Z'),
}
if DADOS_EXTERNOS:
    DATA_REF = {k: '__DADOS.' + k for k in _DADOS_VALS}
    DATA_REF['now_br'] = '<span id="dadosEm">--/--/---- --:--</span>'
else:
    DATA_REF = dict(_DADOS_VALS)

html = rf"""<link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700;800&display=swap" rel="stylesheet">
<style>
:root {{
  /* Identidade visual EmiteAi — variante escura (mesma paleta navy/pink, superficies invertidas) */
  --navy: #EAEAF2;
  --navy-mid: #C9C9DC;
  --navy-lt: #B8B8D0;
  --pink: #ED6DA2;
  --pink2: #E05592;
  --pink-dim: rgba(237,109,162,0.14);
  --pink-logo: #E8386D;
  --bg: #1B1B33;
  --panel: #242444;
  --panel-border: rgba(255,255,255,0.10);
  --surface2: #2D2D52;
  --text: #EAEAF2;
  --text-dim: #A5A5BD;
  --text3: #82829C;
  --ok: #34D399;
  --ok-solid: #10B981;
  --ok-dim: rgba(16,185,129,0.15);
  --ok-bord: rgba(52,211,153,0.35);
  --warn: #FBBF24;
  --warn-solid: #F59E0B;
  --warn-dim: rgba(245,158,11,0.15);
  --warn-bord: rgba(251,191,36,0.35);
  --danger: #F87171;
  --danger-solid: #EF4444;
  --danger-dim: rgba(239,68,68,0.15);
  --danger-bord: rgba(248,113,113,0.35);
  --shadow: rgba(0,0,0,0.35) 0px 2px 8px 0px;
  --shadow2: rgba(0,0,0,0.5) 0px 6px 18px 0px;
}}
* {{ box-sizing: border-box; }}
body, .dashboard-root {{
  background: var(--bg);
  color: var(--text);
  font-family: 'Inter', 'Poppins', 'Segoe UI', sans-serif;
  margin: 0;
  min-height: 100vh;
  overflow-x: hidden;
}}
.dashboard-root {{ padding: 26px 34px; }}
.header {{ display: flex; align-items: center; justify-content: space-between; margin-bottom: 22px; background: var(--panel); border-radius: 6px; padding: 14px 22px; box-shadow: var(--shadow); }}
.header-left {{ display: flex; align-items: center; gap: 16px; }}
.logo-img {{
  height: 40px; width: auto; flex-shrink: 0; display: block;
}}
.header h1 {{ font-size: 24px; margin: 0; font-weight: 400; letter-spacing: 0; color: var(--text); }}
.header .subtitle {{ color: var(--text3); font-size: 13px; margin-top: 2px; }}
.header-right {{ text-align: right; font-size: 13px; color: var(--text3); }}
.header-right .clock {{ font-size: 20px; color: var(--navy); font-weight: 700; font-variant-numeric: tabular-nums; letter-spacing: -0.5px; }}

.tabs {{ display: flex; gap: 8px; margin-bottom: 18px; }}
.tab-btn {{
  background: var(--panel); border: 1.25px solid #878799; color: var(--navy);
  font-family: inherit; font-size: 13px; font-weight: 600; padding: 9px 20px; border-radius: 6px;
  cursor: pointer; letter-spacing: 0; transition: all .15s ease; box-shadow: var(--shadow);
}}
.tab-btn:hover {{ background: rgba(255,255,255,0.06); border-color: var(--navy); }}
.tab-btn.active {{ background: var(--pink-dim); color: var(--pink); border-color: rgba(232,56,109,0.3); font-weight: 700; }}
.tab-btn:focus-visible {{ outline: 2px solid var(--pink); outline-offset: 2px; }}
.tab-panel {{ display: none; }}
.itil-select {{
  background: var(--panel); color: var(--text); border: 0.625px solid #878799;
  border-radius: 6px; padding: 9px 12px; font-family: inherit; font-size: 13px; min-width: 180px;
}}
.itil-select:focus {{ outline: none; border-color: var(--navy); border-width: 1.5px; }}
.tab-panel.active {{ display: block; }}

.kpi-row {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin-bottom: 14px; }}

#alertaIncidente {{ position: sticky; top: 8px; z-index: 29; display: flex; align-items: center; gap: 14px; flex-wrap: wrap; margin: 0 0 14px; padding: 12px 18px; border-radius: 8px; background: #b3261e; color: #fff; box-shadow: 0 4px 16px rgba(179,38,30,.45); animation: incPulsa 1.4s ease-in-out infinite; }}
#alertaIncidente .inc-tit {{ font-size: 18px; font-weight: 800; letter-spacing: .3px; }}
#alertaIncidente .inc-det {{ font-size: 14px; font-weight: 500; flex: 1 1 280px; line-height: 1.4; }}
#alertaIncidente .inc-det small {{ opacity: .85; font-size: 12px; }}
#alertaIncidente button {{ cursor: pointer; border: 1px solid rgba(255,255,255,.7); background: rgba(255,255,255,.14); color: #fff; font: 600 13px inherit; font-family: inherit; padding: 6px 12px; border-radius: 6px; }}
#alertaIncidente button:hover {{ background: rgba(255,255,255,.28); }}
html.tv #alertaIncidente {{ padding: clamp(8px, .7vw, 16px) clamp(16px, 1.4vw, 30px); margin-bottom: 10px; }}
html.tv #alertaIncidente .inc-tit {{ font-size: clamp(20px, 1.9vw, 38px); }}
html.tv #alertaIncidente .inc-det {{ font-size: clamp(13px, 1.1vw, 22px); }}
html.tv #alertaIncidente button {{ font-size: clamp(12px, 1vw, 20px); }}
@keyframes incPulsa {{ 0%, 100% {{ background: #b3261e; }} 50% {{ background: #e5392f; }} }}
@media (prefers-reduced-motion: reduce) {{ #alertaIncidente {{ animation: none; }} }}

.kpi {{ background: var(--panel); border: none; border-radius: 6px; padding: 16px 18px; cursor: pointer; transition: box-shadow .15s ease; box-shadow: var(--shadow); position: relative; overflow: hidden; }}
.kpi::before {{ content: ''; position: absolute; top: 0; left: 0; right: 0; height: 3px; background: var(--text3); }}
.kpi:hover {{ box-shadow: var(--shadow2); }}
.kpi:focus-visible {{ outline: 2px solid var(--pink); outline-offset: 2px; }}
.kpi .value {{ font-size: 22px; font-weight: 700; line-height: 1.2; font-variant-numeric: tabular-nums; letter-spacing: -0.5px; color: var(--navy); }}
.kpi .label {{ color: var(--text3); font-size: 11px; margin-top: 8px; text-transform: uppercase; letter-spacing: 0.6px; font-weight: 600; }}
.kpi .hint {{ color: var(--text3); font-size: 10.5px; margin-top: 4px; }}
.kpi.danger::before {{ background: var(--danger-solid); }}
.kpi.danger .value {{ color: var(--danger); }}
.kpi.warn::before {{ background: var(--warn-solid); }}
.kpi.warn .value {{ color: var(--warn); }}
.kpi.ok::before {{ background: var(--ok-solid); }}
.kpi.ok .value {{ color: var(--ok); }}
.kpi.neutral::before {{ background: var(--navy); }}
.kpi.neutral .value {{ color: var(--navy); }}
.kpi.pink::before {{ background: var(--pink); }}
.kpi.pink .value {{ color: var(--pink); }}

.grid {{ display: flex; flex-wrap: wrap; align-items: flex-start; gap: 18px; }}
.grid > .panel {{ flex: 1 1 auto; width: 300px; }}
.grid-2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 18px; margin-top: 18px; }}
.panel {{ background: var(--panel); border: none; border-radius: 6px; padding: 16px 18px; min-height: 280px; box-shadow: var(--shadow); }}
.panel.resizable {{ position: relative; overflow: auto; min-width: 260px; min-height: 180px; }}
.panel.resizable.dragging {{ opacity: 0.35; }}
.panel.resizable.drag-over {{ box-shadow: 0 0 0 2px var(--pink); }}
/* 5 alcas de redimensionar, cada uma numa borda/canto separado: direita, esquerda, embaixo, em cima,
   e o canto (direita+embaixo juntos) — assim da pra crescer pro lado que quiser, sem misturar. */
.resize-handle-corner {{
  position: absolute; right: 0; bottom: 0; width: 18px; height: 18px;
  z-index: 6;
  background: linear-gradient(135deg, transparent 0 50%, var(--panel-border) 50% 60%, transparent 60% 70%, var(--panel-border) 70% 80%, transparent 80%);
}}
.resize-handle-corner:hover {{ background: linear-gradient(135deg, transparent 0 50%, var(--pink) 50% 60%, transparent 60% 70%, var(--pink) 70% 80%, transparent 80%); }}
.resize-handle-r {{ position: absolute; top: 6px; right: 0; bottom: 20px; width: 7px; z-index: 6; border-radius: 4px; }}
.resize-handle-l {{ position: absolute; top: 6px; left: 0; bottom: 20px; width: 7px; z-index: 6; border-radius: 4px; }}
.resize-handle-b {{ position: absolute; left: 6px; right: 20px; bottom: 0; height: 7px; z-index: 6; border-radius: 4px; }}
.resize-handle-t {{ position: absolute; left: 6px; right: 20px; top: 0; height: 7px; z-index: 6; border-radius: 4px; }}
.resize-handle-r:hover, .resize-handle-l:hover, .resize-handle-b:hover, .resize-handle-t:hover {{ background: var(--pink-dim); }}
.drag-handle {{
  cursor: grab; user-select: none; color: var(--text3); font-size: 14px;
  padding: 0 4px; margin-left: auto; flex-shrink: 0;
}}
.drag-handle:active {{ cursor: grabbing; }}
.panel h2 {{ justify-content: space-between; }}
.export-btn {{
  cursor: pointer; user-select: none; font-size: 11px; font-weight: 600; color: var(--navy);
  border: 1.25px solid #878799; border-radius: 6px; padding: 4px 9px; white-space: nowrap;
  transition: all .15s ease;
}}
.export-btn:hover {{ background: rgba(255,255,255,0.06); border-color: var(--navy); }}
.panel h2 .export-btn {{ margin-left: 6px; }}
/* Emissoes x Chamados (Reuniao Mensal): um cartao por periodo, metrica nas linhas e 2025 | 2026 | Variacao nas colunas */
.emis-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(340px, 1fr)); gap: 14px; }}
.emis-card {{ border: 1px solid var(--panel-border); border-radius: 10px; padding: 12px 14px; background: rgba(255,255,255,0.02); }}
.emis-card-title {{ font-weight: 700; font-size: 14px; margin-bottom: 8px; }}
.emis-card table {{ width: 100%; border-collapse: collapse; font-size: 12px; table-layout: auto; }}
.emis-card th {{ background: transparent; text-transform: none; letter-spacing: 0; font-size: 11px; color: var(--text3); font-weight: 600; padding: 4px 6px; border-bottom: 1px solid var(--panel-border); }}
.emis-card td {{ padding: 5px 6px; }}
.emis-card th.num, .emis-card td.num {{ text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }}
.emis-card tr.mes-detalhe td {{ color: var(--text-dim); font-size: 11px; padding-top: 2px; padding-bottom: 2px; }}
.gm-board {{ display: grid; grid-template-columns: repeat(5, minmax(235px, 1fr)); gap: 12px; overflow-x: auto; padding-bottom: 8px; }}
.gm-col {{ background: rgba(255,255,255,0.03); border: 1px solid var(--panel-border); border-radius: 12px; padding: 10px; min-height: 220px; }}
.gm-col.gm-key {{ border-color: var(--pink); }}
.gm-col h3 {{ margin: 0 0 2px 0; font-size: 13px; display: flex; justify-content: space-between; align-items: center; gap: 6px; }}
.gm-col h3 em {{ font-style: normal; background: var(--pink); color: #fff; border-radius: 99px; padding: 1px 9px; font-size: 12px; }}
.gm-who {{ font-size: 11px; color: var(--text3); margin-bottom: 8px; min-height: 30px; }}
.gm-card {{ background: var(--surface2); border: 1px solid var(--panel-border); border-left: 4px solid var(--ok); border-radius: 8px; padding: 7px 9px; margin-bottom: 8px; font-size: 12px; }}
.gm-card.gm-b-warn {{ border-left-color: var(--warn-solid); }}
.gm-card.gm-b-danger {{ border-left-color: var(--danger); }}
.gm-t {{ margin: 3px 0 2px 0; line-height: 1.3; }}
.gm-m {{ display: flex; justify-content: space-between; gap: 6px; color: var(--text3); font-size: 11px; margin-top: 3px; }}
.gm-c {{ margin-top: 5px; padding-top: 5px; border-top: 1px dashed var(--panel-border); color: var(--text-dim); font-size: 11px; }}
.gm-vazio {{ color: var(--text3); font-size: 12px; text-align: center; padding: 18px 6px; border: 1px dashed var(--panel-border); border-radius: 8px; }}
.gm-mais {{ font-size: 12px; color: var(--pink); cursor: pointer; text-align: center; font-weight: 600; }}
.gm-selo {{ display: inline-block; border-radius: 99px; padding: 0 8px; font-size: 10.5px; font-weight: 600; margin-left: 4px; white-space: nowrap; }}
.gm-ok {{ background: rgba(52,211,153,0.15); color: var(--ok); }}
.gm-info {{ background: var(--pink-dim); color: var(--pink); }}
.gm-warn {{ background: var(--warn-dim); color: var(--warn); }}
.gm-bad {{ background: rgba(248,113,113,0.15); color: var(--danger); }}
.gm-t-danger {{ color: var(--danger); font-weight: 600; }}
.gm-t-warn {{ color: var(--warn); font-weight: 600; }}
.seg-toggle {{ display: inline-flex; border: 1.25px solid #878799; border-radius: 6px; overflow: hidden; margin-left: auto; flex-shrink: 0; }}
.seg-toggle button {{ background: transparent; border: none; color: var(--text-dim); font-size: 11px; font-weight: 600; padding: 4px 11px; cursor: pointer; font-family: inherit; transition: background .15s ease; }}
.seg-toggle button + button {{ border-left: 1.25px solid #878799; }}
.seg-toggle button:hover:not(.active) {{ background: rgba(255,255,255,0.06); }}
.seg-toggle button.active {{ background: var(--pink); color: #fff; }}
.panel h2 {{ font-size: 16px; font-weight: 600; margin: 0 0 4px 0; display: flex; align-items: center; gap: 8px; color: var(--text); }}
.panel .panel-sub {{ color: var(--text3); font-size: 11.5px; margin-bottom: 10px; }}
table {{ width: 100%; border-collapse: collapse; font-size: 12.5px; }}
th {{ text-align: center; color: var(--text); font-weight: 600; font-size: 10.5px; text-transform: uppercase; letter-spacing: 0.6px; padding: 8px 6px; background: var(--surface2); border-bottom: 1px solid var(--panel-border); }}
td {{ padding: 8px 6px; border-bottom: 1px solid var(--panel-border); vertical-align: top; }}
.col-id {{ color: var(--text3); width: 92px; font-variant-numeric: tabular-nums; }}
.col-subject {{ max-width: 260px; }}
.col-team {{ color: var(--text-dim); width: 110px; font-size: 11.5px; }}
.col-status {{ width: 90px; font-size: 11px; font-weight: 700; }}
.inc-acao-th {{ display: none; }}
table.inc-acao .inc-acao-th {{ display: table-cell; }}
.inc-acao-td {{ width: 130px; text-align: center; white-space: nowrap; }}
.inc-rem {{ font: inherit; font-size: 11px; font-weight: 700; padding: 4px 8px; border-radius: 6px; border: 1px solid var(--danger); background: transparent; color: var(--danger); cursor: pointer; }}
.inc-rem:hover:not(:disabled) {{ background: var(--danger); color: #fff; }}
.inc-rem:disabled {{ opacity: .5; cursor: not-allowed; }}
.col-time {{ width: 80px; font-size: 12px; font-weight: 700; text-align: right; font-variant-numeric: tabular-nums; }}
.stalest {{ color: var(--danger); }}
.ticket-link {{ color: var(--pink); text-decoration: none; font-weight: 600; }}
.ticket-link:hover {{ text-decoration: underline; color: var(--pink2); }}
.hist-bar-row {{ cursor: pointer !important; }}
.hist-row {{ cursor: pointer; }}
.hist-row:hover td {{ background: rgba(255,255,255,0.03); }}
tr.clickable-row {{ cursor: pointer; }}
tr.clickable-row:hover td {{ background: rgba(255,255,255,0.03); }}

.bar-row {{ display: flex; align-items: center; gap: 8px; margin-bottom: 7px; cursor: pointer; padding: 2px 4px; border-radius: 6px; }}
.bar-row:hover {{ background: rgba(255,255,255,0.05); }}
.bar-label {{ width: 150px; font-size: 11.5px; color: var(--text-dim); flex-shrink: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
.bar-track {{ flex: 1; background: var(--surface2); border-radius: 6px; height: 12px; overflow: hidden; }}
.bar-fill {{ background: var(--pink); height: 100%; }}
.bar-value {{ width: 26px; text-align: right; font-size: 12px; font-weight: 700; font-variant-numeric: tabular-nums; color: var(--text); }}
.empty-msg {{ color: var(--text3); font-size: 12px; padding: 8px 0; }}

.footer-note {{ margin-top: 18px; text-align: center; color: var(--text3); font-size: 10.5px; }}

.tier-badge {{ display: inline-block; padding: 2px 8px; border-radius: 20px; font-size: 10px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.3px; white-space: nowrap; }}
.tier-1 {{ background: var(--danger-dim); color: var(--danger); border: 1px solid var(--danger-bord); }}
.tier-2 {{ background: var(--warn-dim); color: var(--warn); border: 1px solid var(--warn-bord); }}
.tier-3 {{ background: var(--ok-dim); color: var(--ok); border: 1px solid var(--ok-bord); }}
.tier-4 {{ background: var(--surface2); color: var(--text3); border: 1px solid var(--panel-border); }}
.col-tier {{ width: 130px; }}

.priority-panel {{ margin-bottom: 18px; }}
.priority-panel table {{ font-size: 12.5px; }}

.sla-cat-row {{ display: grid; grid-template-columns: 1fr 70px 70px 70px; gap: 8px; align-items: center; padding: 6px 0; border-bottom: 1px solid var(--panel-border); font-size: 12px; }}
.sla-cat-row.head {{ color: var(--text3); font-size: 10.5px; text-transform: uppercase; font-weight: 600; text-align: center; letter-spacing: 0.6px; }}
.sla-cat-name {{ color: var(--text); }}
.sla-cat-num {{ text-align: right; font-variant-numeric: tabular-nums; font-weight: 700; color: var(--text); }}
.sla-cat-num.danger {{ color: var(--danger); }}

.flow-wrap {{ display: flex; flex-direction: column; gap: 10px; }}
.flow-row {{ display: flex; align-items: stretch; gap: 6px; flex-wrap: wrap; }}
/* Cards do diagrama central no tema escuro do painel, com a identidade de cores EmiteAi (verde/
   ambar/vermelho iguais aos da grade de cargas) aplicada como acento translucido, nao como card
   branco — mantem o card consistente com o resto do dashboard (modo escuro). */
.flow-box {{
  background: var(--surface2); border: 1.75px solid var(--panel-border); border-radius: 8px;
  padding: 10px 14px; font-size: 12px; color: var(--text-dim); min-width: 140px; flex: 1;
  transition: box-shadow .2s ease, border-color .2s ease, background .2s ease; position: relative;
}}
.flow-box .flow-title {{ font-weight: 700; color: var(--text); font-size: 12.5px; margin-bottom: 3px; display: flex; align-items: center; }}
.flow-box .flow-sub {{ font-size: 10.5px; color: var(--text3); line-height: 1.4; }}
.flow-box.flow-done {{ border-color: rgba(74,222,154,0.55); background: rgba(16,185,129,0.12); }}
.flow-box.flow-done .flow-title {{ color: #4ADE9A; }}
.flow-box.flow-current {{ border-color: rgba(245,166,35,0.65); background: rgba(245,166,35,0.14); box-shadow: 0 0 0 2px rgba(245,166,35,0.22); }}
.flow-box.flow-current .flow-title {{ color: #F5A623; }}
.flow-box.flow-blocked {{ border-color: rgba(226,55,68,0.6); background: rgba(226,55,68,0.14); box-shadow: 0 0 0 2px rgba(226,55,68,0.22); }}
.flow-box.flow-blocked .flow-title {{ color: #F3707E; }}
.flow-box.flow-clickable {{ cursor: pointer; }}
.flow-box.flow-clickable:hover {{ border-color: var(--pink); box-shadow: var(--shadow2); }}
.flow-box.flow-clickable:focus-visible {{ outline: 2px solid var(--pink); outline-offset: 2px; }}
.flow-time {{ font-size: 10.5px; color: var(--text-dim); margin-top: 6px; font-weight: 600; }}
.flow-count {{ display: inline-block; margin-top: 4px; font-size: 10px; font-weight: 700; color: var(--pink); background: var(--pink-dim); border-radius: 20px; padding: 2px 8px; }}
.flow-branch {{ display: flex; flex-direction: column; gap: 6px; flex: 1; }}
/* A seta agora e um pseudo-elemento do proprio card (nao um div separado) — assim, ao arrastar um
   card pra outra posicao, a seta "vai junto" (sempre aparece depois de todo card que nao seja o
   ultimo do flow-row, seja qual for a ordem atual). */
.flow-row .flow-box {{ margin-right: 22px; }}
.flow-row .flow-box:last-child {{ margin-right: 0; }}
.flow-row .flow-box:not(:last-child)::after {{
  content: '→'; position: absolute; right: -20px; top: 50%; transform: translateY(-50%);
  color: var(--text3); font-size: 18px; pointer-events: none;
}}
.flow-box.resizable {{ overflow: hidden; min-width: 140px; min-height: 90px; }}
.flow-box.resizable.dragging {{ opacity: 0.35; }}
.flow-box.resizable.drag-over {{ box-shadow: 0 0 0 2px var(--pink); }}
.flow-box .drag-handle {{ cursor: grab; user-select: none; color: var(--text3); font-size: 12px; margin-left: 6px; flex-shrink: 0; }}
.flow-box .drag-handle:active {{ cursor: grabbing; }}
.flow-box .resize-handle-corner {{ background: linear-gradient(135deg, transparent 0 50%, var(--panel-border) 50% 60%, transparent 60% 70%, var(--panel-border) 70% 80%, transparent 80%); }}
.flow-box .resize-handle-corner:hover {{ background: linear-gradient(135deg, transparent 0 50%, var(--pink) 50% 60%, transparent 60% 70%, var(--pink) 70% 80%, transparent 80%); }}
.flow-box .resize-handle-r:hover, .flow-box .resize-handle-l:hover, .flow-box .resize-handle-b:hover, .flow-box .resize-handle-t:hover {{ background: var(--pink-dim); }}
.flow-sla-table {{ font-size: 11px; }}
.flow-sla-table td, .flow-sla-table th {{ padding: 4px 8px; }}
.flow-search-row {{ display: flex; gap: 8px; align-items: center; flex-wrap: wrap; margin-bottom: 14px; }}
.flow-timeline {{ display: flex; flex-direction: column; gap: 0; margin-top: 10px; }}
.flow-timeline-item {{ display: flex; gap: 10px; padding: 6px 0; border-left: 2px solid var(--panel-border); padding-left: 14px; margin-left: 6px; position: relative; }}
.flow-timeline-item::before {{ content: ''; position: absolute; left: -5px; top: 12px; width: 8px; height: 8px; border-radius: 50%; background: var(--text3); }}
.flow-timeline-item.is-last::before {{ background: var(--pink); }}
.flow-timeline-status {{ font-weight: 700; font-size: 12px; color: var(--text); min-width: 220px; }}
.flow-timeline-dur {{ font-size: 11.5px; color: var(--text-dim); }}
.flow-next-steps {{ background: var(--surface2); border-radius: 8px; padding: 12px 16px; font-size: 12.5px; color: var(--text); margin-top: 4px; border-left: 3px solid var(--pink); }}
.flow-next-options {{ display: flex; flex-wrap: wrap; gap: 8px; margin-top: 10px; }}
.flow-next-pill {{
  background: var(--panel); border: 1.25px solid var(--panel-border); color: var(--text-dim); font-size: 11.5px; font-weight: 600;
  padding: 6px 14px; border-radius: 20px; cursor: pointer; transition: all .15s ease;
}}
.flow-next-pill:hover {{ background: var(--pink-dim); border-color: var(--pink); color: var(--pink); }}
.flow-gantt {{ display: flex; width: 100%; height: 30px; border-radius: 6px; overflow: hidden; margin: 10px 0 6px; }}
.flow-gantt-seg {{ height: 100%; min-width: 3px; }}
.flow-gantt-legend {{ display: flex; flex-wrap: wrap; gap: 12px; font-size: 10.5px; color: var(--text-dim); margin-bottom: 6px; }}
.flow-gantt-legend-item {{ display: flex; align-items: center; gap: 5px; }}
.flow-gantt-swatch {{ width: 10px; height: 10px; border-radius: 3px; display: inline-block; }}
.flow-stage-tag {{ display: inline-block; font-size: 10px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.4px; padding: 2px 8px; border-radius: 4px; background: var(--surface2); color: var(--text-dim); margin-left: 6px; }}

/* Apuracao de Metas (One-on-One) — grade mensal editavel por indicador, com celulas clicaveis. */
.metas-table {{ border-collapse: collapse; width: 100%; font-size: 11.5px; }}
.metas-table th, .metas-table td {{ padding: 6px 8px; white-space: nowrap; border-bottom: 1px solid var(--panel-border); }}
.metas-table th {{ color: var(--text3); font-weight: 600; text-align: left; position: sticky; top: 0; background: var(--panel); }}
.metas-table td.metas-indicador {{ white-space: normal; max-width: 220px; color: var(--text); font-weight: 600; }}
.metas-table td.metas-tipo {{ color: var(--text3); font-size: 10.5px; }}
.metas-table tr.metas-row-gestor {{ border-top: 2px solid var(--panel-border); }}
.meta-cell {{
  display: inline-block; min-width: 42px; padding: 4px 6px; border-radius: 5px;
  border: 1.25px solid var(--panel-border); cursor: pointer; font-size: 11px; font-weight: 700;
  text-align: center; color: var(--text-dim); transition: border-color .15s;
}}
.meta-cell:hover {{ border-color: var(--pink); }}
.meta-cell.meta-ok {{ border-color: var(--ok-bord); color: var(--ok); background: var(--ok-dim); }}
.meta-cell.meta-warn {{ border-color: var(--warn-bord); color: var(--warn); background: var(--warn-dim); }}
.meta-cell.meta-danger {{ border-color: var(--danger-bord); color: var(--danger); background: var(--danger-dim); }}
.meta-cell.meta-just::after {{ content: '📝'; font-size: 8px; margin-left: 3px; }}
.meta-cell.meta-auto {{ cursor: default; }}
.meta-cell.meta-auto:hover {{ border-color: var(--panel-border); }}
.meta-cell.meta-auto::after {{ content: '🤖'; font-size: 8px; margin-left: 3px; }}
.metas-resumo-cell {{ color: var(--text3); font-size: 11px; text-align: center; }}
.meta-editor-overlay {{
  position: fixed; inset: 0; background: rgba(26,26,44,0.55); z-index: 80;
  display: flex; align-items: center; justify-content: center;
}}
.meta-editor-box {{
  background: var(--panel); border-radius: 8px; padding: 22px 24px; width: 380px; max-width: 92vw;
  box-shadow: 0 24px 64px rgba(26,26,44,0.3);
}}
.meta-editor-box h4 {{ margin: 0 0 4px; font-size: 15px; color: var(--text); }}
.meta-editor-box .meta-editor-sub {{ font-size: 11.5px; color: var(--text3); margin-bottom: 14px; }}
.meta-editor-box label {{ font-size: 11.5px; color: var(--text-dim); display: block; margin: 10px 0 4px; }}
.meta-editor-box input[type=number] {{ width: 100%; padding: 8px 10px; border-radius: 6px; border: 1.25px solid var(--panel-border); background: var(--surface2); color: var(--text); font-size: 13px; }}
.meta-editor-box textarea {{ width: 100%; min-height: 70px; padding: 8px 10px; border-radius: 6px; border: 1.25px solid var(--panel-border); background: var(--surface2); color: var(--text); font-size: 12px; font-family: inherit; resize: vertical; }}
.meta-editor-actions {{ display: flex; justify-content: flex-end; gap: 8px; margin-top: 16px; }}
.meta-editor-actions button {{ padding: 7px 16px; border-radius: 6px; border: none; cursor: pointer; font-size: 12.5px; font-weight: 600; }}
.meta-editor-actions .meta-btn-cancel {{ background: var(--surface2); color: var(--text-dim); }}
.meta-editor-actions .meta-btn-clear {{ background: var(--danger-dim); color: var(--danger); }}
.meta-editor-actions .meta-btn-save {{ background: var(--pink); color: #fff; }}

.modal-overlay {{
  position: fixed; inset: 0; background: rgba(26,26,44,0.45);
  display: none; align-items: center; justify-content: center; z-index: 50;
  backdrop-filter: blur(2px);
}}
.modal-overlay.open {{ display: flex; }}
.modal-box {{
  background: var(--panel); border: none; border-radius: 6px;
  width: min(920px, 92vw); max-height: 82vh; display: flex; flex-direction: column;
  box-shadow: 0 24px 64px rgba(26,26,44,0.22), 0 4px 16px rgba(0,0,0,0.10);
}}
.modal-box-lg {{ width: min(1240px, 96vw); }}
.modal-head {{ display: flex; justify-content: space-between; align-items: center; padding: 21px 26px 16px; }}
.modal-head h3 {{ margin: 0; font-size: 20px; font-weight: 600; color: var(--text); }}
.modal-head .modal-count {{ color: var(--text3); font-size: 13px; margin-top: 2px; }}
.modal-close {{ background: transparent; border: none; color: var(--text3); width: 32px; height: 32px; border-radius: 6px; font-size: 16px; cursor: pointer; transition: all .15s; }}
.modal-close:hover {{ color: var(--text); background: var(--surface2); }}
.modal-body {{ overflow-y: auto; padding: 6px 26px 20px 26px; }}

@media (prefers-reduced-motion: reduce) {{ .kpi {{ transition: none; }} }}
</style>

<div class="dashboard-root">
  <div class="header">
    <div class="header-left">
      <img class="logo-img" src="data:image/png;base64,{LOGO_B64}" alt="EmiteAi" />
      <div>
        <h1>Painel Diario</h1>
        <div class="subtitle">Visao executiva ao vivo dos chamados Movidesk · clique em qualquer numero para ver a lista</div>
      </div>
    </div>
    <div class="header-right">
      <div class="clock" id="clock">--:--:--</div>
      <div>Dados de {DATA_REF['now_br']} (Brasilia)</div>
    </div>
  </div>

  <div class="tabs">
    <button class="tab-btn active" id="tabBtnLive" onclick="showTab('live')">Ao Vivo</button>
    <button class="tab-btn" id="tabBtnHist" onclick="showTab('hist')">Historico</button>
    <button class="tab-btn" id="tabBtnClientes" onclick="showTab('clientes')">Clientes</button>
    <button class="tab-btn" id="tabBtnOneOnOne" onclick="showTab('oneOnOne')">One-on-One</button>
    <button class="tab-btn" id="tabBtnGamificacao" onclick="showTab('gamificacao')">Gamificacao</button>
    <button class="tab-btn" id="tabBtnReuniaoMensal" onclick="showTab('reuniaoMensal')">Reuniao Mensal</button>
    <button class="tab-btn" id="tabBtnGestaoMelhorias" onclick="showTab('gestaoMelhorias')">Gestão Semanal - Melhorias</button>
    <button class="tab-btn" id="tabBtnFluxo" onclick="showTab('fluxo')">Fluxograma</button>
  </div>

  <div class="tab-panel active" id="tabLive">
    <div class="kpi-row" id="kpiRow" style="grid-template-columns: repeat(5, 1fr);"></div>
    <div class="kpi-row" id="kpiRow2" style="grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); margin-top: -4px;"></div>

    <div class="panel" id="painelTms" style="display:none; margin-top: 18px;"></div>

    <div class="grid" id="gridChatsLive" style="grid-template-columns: 1fr 1fr; margin-top: 18px;"></div>

    <div class="grid" id="gridTop"></div>

    <div class="panel priority-panel" id="priorityPanel" style="margin-top: 18px;"></div>

    <div class="grid" id="gridBottom" style="grid-template-columns: repeat(2, 1fr); margin-top: 18px;"></div>
  </div>

  <div class="tab-panel" id="tabHist">
    <div style="display:flex; justify-content:flex-end; margin-bottom: 10px;">
      <select id="selClienteHistorico" class="itil-select" title="Filtrar todos os cards do mes por um cliente especifico" style="max-width:220px; font-size:12px; padding:4px 8px;"></select>
    </div>
    <div class="kpi-row" id="kpiRowHist" style="grid-template-columns: repeat(4, 1fr);"></div>
    <div class="kpi-row" id="kpiRowHistMttr" style="grid-template-columns: repeat(2, 1fr); margin-top:-4px;"></div>
    <div class="panel-sub" style="margin: 12px 0 4px 2px; text-transform: uppercase; letter-spacing: 0.4px; color: var(--text-dim); font-weight: 700;">Ciclo de vida do Bug — urgencia Media</div>
    <div class="kpi-row" id="kpiRowHistBugMedia" style="grid-template-columns: repeat(3, 1fr);"></div>
    <div class="panel-sub" style="margin: 12px 0 4px 2px; text-transform: uppercase; letter-spacing: 0.4px; color: var(--text-dim); font-weight: 700;">Ciclo de vida do Bug — urgencia Alta</div>
    <div class="kpi-row" id="kpiRowHistBugAlta" style="grid-template-columns: repeat(3, 1fr);"></div>
    <div class="grid" id="gridHist" style="grid-template-columns: 1fr 1fr; margin-top: 18px;"></div>
  </div>

  <div class="tab-panel" id="tabClientes">
    <div style="display:flex; justify-content:flex-end; gap:8px; margin-bottom: 10px;">
      <select id="selMesCliente" class="itil-select" title="Mes" style="max-width:160px; font-size:12px; padding:4px 8px;"></select>
      <select id="selCliente" class="itil-select" title="Cliente" style="max-width:220px; font-size:12px; padding:4px 8px;"></select>
    </div>
    <div class="kpi-row" id="kpiCliente" style="grid-template-columns: repeat(5, 1fr);"></div>
    <div class="grid" id="gridCliente" style="margin-top: 18px;"></div>
  </div>

  <div class="tab-panel" id="tabOneOnOne">
    <div class="panel" id="oneOnOneGate" style="max-width: 420px; margin: 60px auto; text-align:center;">
      <h2 style="justify-content:center;">🔒 Acesso restrito</h2>
      <div class="panel-sub" style="text-align:center; margin-bottom:14px;">Esta aba e de uso da lideranca. Informe a senha para continuar.</div>
      <input id="oneOnOnePassInput" type="password" class="itil-select" style="width:100%; text-align:center; margin-bottom:10px;" placeholder="Senha" />
      <div><span class="export-btn" style="padding:8px 22px; font-size:13px;" onclick="checkOneOnOnePassword()">Entrar</span></div>
      <div id="oneOnOneError" style="color:var(--danger); font-size:12px; margin-top:10px; display:none;">Senha incorreta.</div>
    </div>
    <div id="oneOnOneContent" style="display:none;">
      <div class="panel">
        <h2>🎯 Atingimento das metas — <span id="metasNivelBadge"></span></h2>
        <div class="panel-sub">Historico mensal de cada indicador contra a meta do nivel. Cada celula mostra o atingimento (resultado do mes ÷ meta; 100% = meta batida, maximo 120%) e, em numero pequeno, o resultado real do mes. Verde = meta batida, amarelo = ao menos 50%, vermelho = abaixo de 50%. Indicadores com 🤖 sao calculados sozinhos a partir do Movidesk; os demais (FAQs, comportamentais, visao do gestor) sao lancados clicando na celula e ficam salvos neste navegador.</div>
        <div style="display:flex; gap:8px; flex-wrap:wrap; margin: 10px 0 14px;">
          <select id="selColaboradorMetas" class="itil-select" style="max-width:260px; font-size:12px; padding:4px 8px;"></select>
          <select id="selHorizonteMetas" class="itil-select" style="max-width:150px; font-size:12px; padding:4px 8px;">
            <option value="3">Nota s/ media 3M</option>
            <option value="6">Nota s/ media 6M</option>
          </select>
        </div>
        <div class="kpi-row" id="kpiMetasResumo" style="grid-template-columns: repeat(4, 1fr); margin-bottom: 14px;"></div>
        <div id="metasGridWrap" style="overflow-x:auto;"></div>
      </div>
    </div>
  </div>

  <div class="tab-panel" id="tabGamificacao">
    <div class="panel" id="gamificacaoGate" style="max-width: 420px; margin: 60px auto; text-align:center;">
      <h2 style="justify-content:center;">🔒 Acesso restrito</h2>
      <div class="panel-sub" style="text-align:center; margin-bottom:14px;">Esta aba e de uso da lideranca. Informe a senha para continuar.</div>
      <input id="gamificacaoPassInput" type="password" class="itil-select" style="width:100%; text-align:center; margin-bottom:10px;" placeholder="Senha" />
      <div><span class="export-btn" style="padding:8px 22px; font-size:13px;" onclick="checkGamificacaoPassword()">Entrar</span></div>
      <div id="gamificacaoError" style="color:var(--danger); font-size:12px; margin-top:10px; display:none;">Senha incorreta.</div>
    </div>
    <div id="gamificacaoContent" style="display:none;">
      <div style="display:flex; justify-content:flex-end; margin-bottom: 10px;">
        <select id="selMesGamificacao" class="itil-select" title="Mes / periodo" style="max-width:220px; font-size:12px; padding:4px 8px;"></select>
      </div>
      <div class="kpi-row" id="kpiGamificacao" style="grid-template-columns: repeat(3, 1fr);"></div>
      <div class="grid" id="gridGamificacao" style="margin-top: 18px;"></div>
    </div>
  </div>

  <div class="tab-panel" id="tabReuniaoMensal">
    <div class="panel" id="reuniaoMensalGate" style="max-width: 420px; margin: 60px auto; text-align:center;">
      <h2 style="justify-content:center;">🔒 Acesso restrito</h2>
      <div class="panel-sub" style="text-align:center; margin-bottom:14px;">Esta aba e de uso da lideranca. Informe a senha para continuar.</div>
      <input id="reuniaoMensalPassInput" type="password" class="itil-select" style="width:100%; text-align:center; margin-bottom:10px;" placeholder="Senha" />
      <div><span class="export-btn" style="padding:8px 22px; font-size:13px;" onclick="checkReuniaoMensalPassword()">Entrar</span></div>
      <div id="reuniaoMensalError" style="color:var(--danger); font-size:12px; margin-top:10px; display:none;">Senha incorreta.</div>
    </div>
    <div id="reuniaoMensalContent" style="display:none;">
      <div class="kpi-row" id="kpiReuniaoMensalMeta" style="grid-template-columns: repeat(1, 1fr);"></div>
      <div class="kpi-row" id="kpiReuniaoMensalSla" style="grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); margin-top:-4px;"></div>
      <div class="panel" style="margin-top: 18px;">
        <h2>📋 Chamados resolvidos por categoria (por mes)
          <span class="seg-toggle" id="reuniaoMensalModoToggle" role="group" aria-label="Exibir categorias como">
            <button type="button" class="active" data-modo="qtd" onclick="setReuniaoMensalModo('qtd')">Quantidade</button>
            <button type="button" data-modo="sla" onclick="setReuniaoMensalModo('sla')">% SLA</button>
            <button type="button" data-modo="tempo" onclick="setReuniaoMensalModo('tempo')">Tempo</button>
            <button type="button" data-modo="satisfacao" onclick="setReuniaoMensalModo('satisfacao')">Satisfação</button>
            <button type="button" data-modo="felicidade" onclick="setReuniaoMensalModo('felicidade')" title="Felicidade do cliente x meta de 95%: quantas respostas positivas faltam por categoria">😊 Felicidade</button>
          </span>
        </h2>
        <div class="panel-sub" id="reuniaoMensalSub">Todos os meses desde jan/2026 — time Suporte</div>
        <div id="tabelaReuniaoMensal"></div>
      </div>
      <div class="panel" style="margin-top: 18px;">
        <h2>😊 Felicidade do cliente x meta (95%) x chamados abertos
          <select id="felCatSel" class="itil-select" style="margin-left:12px; font-size:12px;" onchange="setFelCat(this.value)"></select>
        </h2>
        <div class="panel-sub" id="felSub"></div>
        <div id="graficoFelicidade"></div>
        <div class="panel-sub" id="felSubTempo" style="margin-top:14px;"></div>
        <div id="graficoFelTempo"></div>
        <div id="resumoFelicidade" style="margin-top:10px; font-size:13px;"></div>
      </div>
      <div class="panel" style="margin-top: 18px;">
        <h2>🎯 O que melhorar no mês
          <select id="melMes" class="itil-select" style="margin-left:12px; font-size:12px;" onchange="setMelFiltro()"></select>
        </h2>
        <div class="panel-sub" id="melSub">Categorias com algum indicador abaixo do que é preciso para os clientes ficarem 95% felizes. Marque os indicadores que quer olhar.</div>
        <div style="display:flex; gap:18px; flex-wrap:wrap; margin:8px 0 10px 0; font-size:13px;">
          <label style="cursor:pointer;"><input type="checkbox" id="melF" checked onchange="setMelFiltro()"> 😊 Felicidade abaixo de 95%</label>
          <label style="cursor:pointer;"><input type="checkbox" id="melS" checked onchange="setMelFiltro()"> SLA abaixo do necessário ou da meta de 95%</label>
          <label style="cursor:pointer;"><input type="checkbox" id="melT" checked onchange="setMelFiltro()"> ⏱ Tempo acima do necessário ou da meta</label>
          <label style="cursor:pointer;"><input type="checkbox" id="melTodas" onchange="setMelFiltro()"> Mostrar também as categorias que estão dentro</label>
        </div>
        <div id="tabelaMelhorar"></div>
      </div>
      <div class="panel" style="margin-top: 18px;">
        <h2>📈 Emissoes x Chamados — comparativo com o ano anterior
          <span class="seg-toggle" id="emissoesModoToggle" role="group" aria-label="Periodo">
            <button type="button" class="active" data-modo="mes" onclick="setEmissoesModo('mes')">Mensal</button>
            <button type="button" data-modo="tri" onclick="setEmissoesModo('tri')">Trimestre</button>
            <button type="button" data-modo="ytd" onclick="setEmissoesModo('ytd')">YTD</button>
            {'<button type="button" data-modo="ytdmm" onclick="setEmissoesModo(' + chr(39) + 'ytdmm' + chr(39) + ')" title="Acumulado do ano, mes a mes, contra o mesmo acumulado de 2025">YTD mês a mês</button>' if HOMOLOG else ''}
          </span>
        </h2>
        <div class="panel-sub" id="emissoesSub"></div>
        <div id="tabelaEmissoes"></div>
      </div>
    </div>
  </div>

  <div class="tab-panel" id="tabGestaoMelhorias">
    <div class="panel-sub" style="display:flex; align-items:center; gap:12px; margin-bottom:12px;">
      <span>Reunião de alinhamento de melhorias com Produto — quartas, 14:00</span>
      <span class="seg-toggle" id="gmSubToggle" role="group" aria-label="Visão">
        <button type="button" class="active" data-sub="acomp" onclick="setGmSub('acomp')">Acompanhamento</button>
        <button type="button" data-sub="indic" onclick="setGmSub('indic')">Indicadores</button>
      </span>
    </div>
    <div id="gmAcomp">
      <div class="kpi-row" id="gmKpis" style="grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));"></div>
      <div class="panel" id="gmVencBox" style="margin-top:18px;"></div>
      <div class="panel" id="gmReuniaoBox" style="margin-top:18px;"></div>
      <div class="panel" id="gmKanbanBox" style="margin-top:18px;"></div>
    </div>
    <div id="gmIndic" style="display:none;"></div>
  </div>

  <div class="tab-panel" id="tabFluxo">
    <div class="flow-search-row">
      <input id="fluxoBuscaProtocolo" class="itil-select" style="max-width:220px;" placeholder="Buscar por numero do chamado" />
      <span class="export-btn" style="padding:9px 18px; font-size:12px;" onclick="buscarChamadoFluxoPorProtocolo()">Buscar</span>
      <span id="fluxoLimparBusca" class="export-btn" style="padding:9px 18px; font-size:12px; display:none;" onclick="limparBuscaFluxo()">Limpar</span>
      <span style="color:var(--text3); font-size:11px; margin-left:6px;">dados gerais de:</span>
      <select id="selMesFluxo" class="itil-select" title="Mes" style="max-width:160px; font-size:12px; padding:4px 8px;"></select>
      <select id="selClienteFluxo" class="itil-select" title="Cliente" style="max-width:220px; font-size:12px; padding:4px 8px;"></select>
    </div>
    <div id="fluxoErro" style="display:none; color:var(--danger); font-size:12.5px; margin-bottom:10px;"></div>

    <div class="grid" id="fluxoCardsContainer" style="margin-top: 18px;">
      <div class="panel" id="fluxoDiagramPanel" style="flex-basis:100%; width:100%;">
        <h2>🧭 Fluxo de atendimento — Central de Suporte EmiteAi</h2>
        <div class="panel-sub" id="fluxoChamadoInfo">Dados gerais (nenhum chamado selecionado) — busque pelo numero do protocolo ou clique num card do fluxo pra ver os chamados naquela etapa.</div>
        <div class="flow-wrap" id="flowDiagram"></div>
      </div>

      <div class="panel">
        <h2>📥 Entrada — por canal</h2>
        <div class="panel-sub" id="fluxoEntradaSub">Chamados abertos agora, por forma de abertura</div>
        <div id="fluxoEntradaBars"></div>
      </div>
      <div class="panel">
        <h2>🐞 Em desenvolvimento — por categoria</h2>
        <div class="panel-sub">Chamados abertos agora na fila de desenvolvimento, por categoria</div>
        <div id="fluxoDevBars"></div>
      </div>

      <div class="panel">
        <h2>⏱️ SLA de repasse para N2</h2>
        <div class="panel-sub">Prazo a partir do momento em que o N1 aciona o N2 · tempo medio observado no periodo/cliente selecionado</div>
        <table class="flow-sla-table">
          <thead><tr><th>Classificacao</th><th>Prazo (SLA)</th><th>Tempo medio observado</th><th>Observacao</th></tr></thead>
          <tbody id="fluxoSlaTbody"></tbody>
        </table>
      </div>
      <div class="panel">
        <h2>📍 Chamado selecionado — proximos passos</h2>
        <div id="fluxoProximosPassos"><div class="empty-msg">Nenhum chamado selecionado — dados gerais acima</div></div>
      </div>

      <div class="panel" id="fluxoTimelinePanel" style="flex-basis:100%; width:100%;">
        <h2 id="fluxoTimelineTitle">🕒 Linha do tempo</h2>
        <div class="panel-sub" id="fluxoTimelineSub">Media geral do periodo/cliente selecionado — busque um chamado pra ver a linha do tempo real dele</div>
        <div id="fluxoGantt"></div>
        <div class="flow-timeline" id="fluxoTimeline"></div>
        <div class="panel-sub" id="fluxoResumoEtapasSub" style="margin-top:14px; text-transform:uppercase; letter-spacing:0.4px; font-weight:700;">Soma de tempo por etapa</div>
        <div id="fluxoResumoEtapas"></div>
      </div>
    </div>
  </div>

  <div class="footer-note">
    Board gerado a partir do Movidesk (chamados nao fechados/cancelados/resolvidos) · Atualizacao agendada a cada 5 minutos · "Aging" = Em atendimento, fila N2 ou Aguardando Terceiros sem update ha 48h+ · "Contraturno" = chamados em atendimento com Alife Caetano dos Santos ou Vinicius Campestrini
  </div>
</div>

<div class="modal-overlay" id="painelExecOverlay">
  <div class="modal-box modal-box-lg">
    <div class="modal-head">
      <div>
        <h3 id="painelExecTitle">Painel executivo</h3>
        <div class="modal-count" id="painelExecCount"></div>
      </div>
      <div style="display:flex; align-items:center; gap:10px;">
        <span class="export-btn" title="Exportar para Excel (.txt)" onclick="exportCurrentModal()">⬇ Excel</span>
        <button class="modal-close" id="painelExecCloseBtn" aria-label="Fechar">✕</button>
      </div>
    </div>
    <div class="modal-body">
      <div class="kpi-row" id="painelExecKpis" style="grid-template-columns: repeat(5, 1fr);"></div>
      <div class="grid" id="painelExecCharts" style="margin-top: 4px;"></div>
      <div class="panel" style="margin-top: 18px; flex-basis:100%; width:100%; min-height:unset;">
        <h2>📋 Chamados (amostra)</h2>
        <div class="panel-sub" id="painelExecTbodySub">Lista completa disponivel pelo botao "Exportar Excel" acima</div>
        <table><thead><tr><th>Chamado</th><th>Assunto</th><th>Cliente</th><th>Tecnico</th><th>Categoria</th><th>Resolvido em</th></tr></thead>
          <tbody id="painelExecTbody"></tbody></table>
      </div>
    </div>
  </div>
</div>

<div class="modal-overlay" id="modalOverlay">
  <div class="modal-box">
    <div class="modal-head">
      <div>
        <h3 id="modalTitle">Chamados</h3>
        <div class="modal-count" id="modalCount"></div>
      </div>
      <div style="display:flex; align-items:center; gap:10px;">
        <span class="export-btn" title="Exportar para Excel (.txt)" onclick="exportCurrentModal()">⬇ Excel</span>
        <button class="modal-close" id="modalCloseBtn" aria-label="Fechar">✕</button>
      </div>
    </div>
    <div class="modal-body">
      <table>
        <thead><tr><th>Chamado</th><th>Assunto</th><th>Cliente</th><th>Tecnico</th><th>Status</th><th id="modalTimeHeader">Tempo</th><th class="inc-acao-th">Alerta</th></tr></thead>
        <tbody id="modalTbody"></tbody>
      </table>
    </div>
  </div>
</div>

<script>
const MOVIDESK_BASE = 'https://emiteai.movidesk.com/Ticket/Edit/';
// ===== TMS Admin: clientes tratados a parte =====
// A lista e as abas vem de painel_config.json (branch "config" do GitHub, lido pelo carregador em window.__CFG).
// 'abertos' = Ao Vivo, Gestao de Melhorias e Fluxograma (chamados em aberto e resolvidos de hoje);
// 'historico' = Historico, Clientes, One-on-One, Gamificacao, Reuniao Mensal (resolvidos por mes e abertos por mes).
// Os clientes da lista sempre aparecem no card "TMS Admin" (Ao Vivo), com todos os indicadores so' deles.
const TMS = (function () {{
  const c = (window.__CFG && window.__CFG.tms_admin) || {{}};
  const norm = s => String(s || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase().replace(/[^a-z0-9]+/g, '');
  const set = new Set((c.clientes || []).map(norm).filter(Boolean));
  const ex = c.excluir || {{ abertos: true, historico: true }};
  const eh = org => set.size > 0 && set.has(norm(org));
  return {{ cfg: c, set: set, norm: norm, eh: eh, abertosOn: set.size > 0 && ex.abertos !== false, histOn: set.size > 0 && ex.historico !== false,
           foraAbertos: org => set.size > 0 && ex.abertos !== false && eh(org), foraHist: org => set.size > 0 && ex.historico !== false && eh(org) }};
}})();
const TICKETS_TODOS = {DATA_REF['tickets']};
const TICKETS = TICKETS_TODOS.filter(t => !TMS.foraAbertos(t.clientOrg));
// Emissoes mensais (planilha de faturamento -> emissoes_mensal.json, via build_emissoes.py) e chamados
// ABERTOS por mes (Suporte, sem Cancelados — chamados_abertos_mensal.json, mantido pelo fetch_data.py).
let EMISSOES = {DATA_REF['emissoes']};
// Na Vercel, as emissoes vem da rotina diaria de faturamento (/api/emissoes); o arquivo estatico vira so' o plano B.
let _emissoesVivas = false;
function carregaEmissoesVivas() {{
  if (_emissoesVivas || !/\.vercel\.app$/.test(location.hostname)) return;
  fetch('/api/emissoes').then(r => r.ok ? r.json() : null).then(j => {{
    if (!j || !j.meses || !Object.keys(j.meses).length) return;
    _emissoesVivas = true;
    EMISSOES = j;
    if (typeof renderEmissoes === 'function') renderEmissoes();
  }}).catch(() => {{}});
}}
const CHAMADOS_ABERTOS = (function () {{
  const base = {DATA_REF['chamados_abertos']};
  if (!TMS.histOn) return base;
  const cli = {DATA_REF['chamados_abertos_cli']};
  const o = Object.assign({{}}, base);
  Object.keys(cli).forEach(k => {{
    if (o[k] === undefined) return;
    let sub = 0;
    Object.keys(cli[k]).forEach(n => {{ if (TMS.eh(n)) sub += cli[k][n]; }});
    o[k] = Math.max(0, o[k] - sub);
  }});
  return o;
}})();
// NPS do Sensedata (sensedata_nps.json: so' mes da pesquisa + nota 0-10) e AAAA-MM de cada offset de mes.
const SENSEDATA_NPS = {DATA_REF['sensedata_nps']};
// Respostas da pesquisa de satisfacao nativa do Movidesk: [id do chamado, tipo (1 satisfeito/insatisfeito, 2 faces, 3 NPS, 4 sim/nao), valor].
const PESQUISA_MOVIDESK = {DATA_REF['pesquisa_movidesk']};
const MONTH_YM = {DATA_REF['month_ym']};
// ---- Regras unicas de resolucao / SLA / equipe (usadas por TODAS as telas) ----
// 'Suporte' = Suporte + Suporte N2 + Suporte N3: o N2/N3 virou equipe propria no Movidesk em ago/2026, mas e' o mesmo trabalho;
// contar so' 'Suporte' abria um buraco na serie a partir de agosto.
function isSuporte(r) {{ return String((r && r.ownerTeam) || '').indexOf('Suporte') === 0; }}
// resolvedIn dos chamados resolvidos passa a ser a data de resolucao de REFERENCIA calculada no robo (resolucao.py): a 1a
// resolucao — ou o 1o Fechado, se foi fechado direto — e a resolucao seguinte quando o chamado voltou por NAO ter sido
// resolvido. O valor bruto do Movidesk (sempre a ultima resolucao) fica em resolvedInMovidesk.
function normRes(arr) {{ (arr || []).forEach(r => {{ if (r && r.resolvidoEm && !r._rn) {{ r._rn = 1; r.resolvedInMovidesk = r.resolvedIn; r.resolvedIn = r.resolvidoEm; }} }}); return arr; }}
function normResMeses(o) {{ Object.keys(o || {{}}).forEach(k => normRes(o[k])); return o; }}
// SLA: uma regra so'. Fora do SLA: Servicos, Terceiros e Melhoria; chamados que esperaram orgao governamental; e quem nao tem
// prazo de SLA ou data de resolucao (nao entram nem como 'no prazo' nem como 'fora').
const CATEGORIAS_FORA_SLA = ['Serviços', 'Terceiros', 'Melhoria'];
function entraSla(r) {{ return !!(r.slaSolutionDate && r.resolvedIn && CATEGORIAS_FORA_SLA.indexOf(r.category || '') === -1 && !aguardouOrgaoGovernamental(r)); }}
function slaNoPrazo(r) {{ return parseDt(r.resolvedIn) <= parseDt(r.slaSolutionDate); }}
// Historico (resolvidos por tecnico, SLA, indicadores) considera somente o time de Suporte
const RESOLVED_TODAY_TODOS = ({DATA_REF['resolved']}).filter(isSuporte);
const RESOLVED_TODAY = RESOLVED_TODAY_TODOS.filter(r => !TMS.foraAbertos(r.clientOrg));
const RESOLVED_MONTH_ALL = normRes({DATA_REF['resolved_month']}).filter(r => isSuporte(r) && !TMS.foraHist(r.clientOrg));
// RESOLVED_MONTH e chatsMes ficam mutaveis (let) porque a aba Historico pode filtrar por cliente
// e reatribui-los em renderHistoricoMes() — assim os modais de drill-down (openModalHist*) sempre
// refletem o filtro de cliente atualmente selecionado.
let RESOLVED_MONTH = RESOLVED_MONTH_ALL;
let chatsMes = [];
const RESOLVED_MONTHS_RAW = normResMeses({DATA_REF['resolved_months']});
const MONTH_LABELS = {DATA_REF['month_labels']};
// Notas/acoes dos chamados tecnicos (Bug/Melhoria/Servicos) resolvidos no mes corrente, indexadas por
// id do chamado — usadas so' pra achar, no log do DevOps/Azure, o comentario que marca a task em
// validacao/impedimento (o Movidesk nao tem status proprio pra isso).
const ACTIONS_BY_ID = {DATA_REF['actions_by_id']};
// Notas/acoes completas dos chamados candidatos a expurgo retroativo de SLA por indisponibilidade de
// orgao governamental (resolvidos em 2026 e fora do prazo, ou ainda abertos) — ver fetch_data.py.
const GOV_ACTIONS_BY_ID = {DATA_REF['gov_actions_by_id']};
// Todos os meses desde janeiro/2026 (offset 0 = corrente, crescendo mes a mes — ver fetch_data.py),
// ja restritos ao time de Suporte, sem chamados Cancelados, e sem chamados reabertos INDEVIDAMENTE
// pelo Azure (reaberturas legitimas continuam contando normalmente). Esse filtro fica aqui na
// origem dos dados porque TODAS as abas (Historico, Clientes, One-on-One, Gamificacao, Reuniao
// Mensal) partem de RESOLVED_MONTHS — um unico lugar garante consistencia.
const RESOLVED_MONTHS = {{}};
Object.keys(RESOLVED_MONTHS_RAW).forEach(k => {{
  RESOLVED_MONTHS[k] = RESOLVED_MONTHS_RAW[k].filter(r => isSuporte(r) && !TMS.foraHist(r.clientOrg));
}});
// Chaves dos 3 meses mais recentes (menor offset = mais recente) — usado so' pelas baselines de
// meta "media dos ultimos 3 meses" (One-on-One/Gamificacao antigo), que devem continuar sendo
// literalmente 3 meses mesmo com o historico completo (desde jan/2026) crescendo em RESOLVED_MONTHS.
const ULTIMOS_3_KEYS = Object.keys(MONTH_LABELS).sort((a,b) => Number(a) - Number(b)).slice(0, 3);
const NOW = new Date({DATA_REF['now_iso']});
// Timestamps do Movidesk vem em UTC, mas o time trabalha no horario de Brasilia (UTC-3) — "hoje"
// precisa ser o dia de calendario em Brasilia, senao chamados com vencimento tarde da noite (ex.:
// 22h-23h59 Brasilia = 01h-02h59 UTC do dia seguinte) ficam incorretamente marcados como "amanha".
function brasiliaDateStr(d) {{ return new Date(d.getTime() - 3*3600000).toISOString().slice(0,10); }}
const TODAY_STR = brasiliaDateStr(NOW);

function parseDt(s) {{ return s ? new Date(s.split('.')[0] + 'Z') : null; }}
TICKETS.forEach(t => {{
  t._created = parseDt(t.createdDate);
  // "Ultima atualizacao" usa lastActionDate (ultima ACAO/mensagem real no chamado) em vez do
  // lastUpdate bruto do Movidesk — confirmado (2026-08-25, protocolo 202605001799) que lastUpdate
  // tambem e' atualizado por eventos puramente administrativos sem nenhuma acao real (ex.: troca
  // de responsavel/reatribuicao em massa), fazendo um chamado dormente desde maio "parecer" mexido
  // hoje e escapar do Aging (48h+ sem atualizacao) mesmo sem ninguem ter tocado nele de verdade.
  // Cai pro lastUpdate so' se lastActionDate nao vier preenchido (chamado sem nenhuma acao ainda).
  t._lastUpdate = parseDt(t.lastActionDate) || parseDt(t.lastUpdate);
  t._sla = parseDt(t.slaSolutionDate);
  t._hoursOpen = t._created ? (NOW - t._created) / 3600000 : null;
  t._hoursSinceUpdate = t._lastUpdate ? (NOW - t._lastUpdate) / 3600000 : null;
  t._slaHoursLeft = t._sla ? (t._sla - NOW) / 3600000 : null;
  t._slaVencido = t._slaHoursLeft !== null && t._slaHoursLeft < 0;
  t._updatedToday = t._lastUpdate ? brasiliaDateStr(t._lastUpdate) === TODAY_STR : false;
  // Priorizado = tag 'Priorizado' OU o campo customizado "Motivo de Priorizacao" preenchido —
  // alguns chamados so tem a tag, outros so o campo (ex.: motivo 'Carga parada (saida de
  // veiculo)' sem a tag), entao qualquer um dos dois conta.
  t._isPriorizado = (t.tags || []).some(tg => (tg||'').toLowerCase().indexOf('priorizado') !== -1) || !!t.motivoPriorizacao;
}});

// Alife e Vinicius sao os tecnicos do turno de contraturno
const CONTRATURNO_TECNICOS = ['Alife Caetano dos Santos', 'Vinicius Campestrini'];

// "Chamados alto impacto": usa SO' o campo customizado "Motivo de Priorizacao" marcado no
// chamado — nao mais o texto livre do assunto/descricao (gerava falso positivo em qualquer
// chamado que so' mencionasse CIOT/MDFe/CTe sem ter carga parada de fato). Motivo e' multi-
// selecao (ver extract_motivo_priorizacao/motivosDoTicket) — conta quando QUALQUER motivo
// marcado for diferente de Whatsapp (Carga parada (saida de veiculo), Posto fiscal, Impacto
// financeiro, Outros); Whatsapp sozinho cai so' no card "Priorizados (WhatsApp)".

// Classificacao incorreta: Melhoria, Bug e (alguns) Servicos legitimamente tem task associada
// (passam pela fila de dev). Duvida, Erro Operacional e Terceiros NAO deveriam ter task —
// se um desses tiver passado pela fila de dev, e sinal real de categoria errada.
// O Movidesk unificou os status "Aguardando Desenvolvimento" (produto/bug/GNRE etc.) em um so —
// mantemos tambem o nome antigo ('...- fila Bugs') pra continuar reconhecendo chamados historicos.
function isDevQueueStatus(status) {{
  return status === 'Aguardando Desenvolvimento' || status === 'Aguardando Desenvolvimento - fila Bugs';
}}
// Status criado para o repasse N1 -> N2: quando o N1 (ou CS/Implantacao) muda o chamado pra este
// status, o N2 passa a monitorar a fila; o chamado so muda de dono quando o N2 efetivamente assume.
const N2_HANDOFF_STATUS = 'Em atendimento - N2';
const DEVOPS_STATUS_RE = /Usuario:\s*([^\n\r]+?)\s*[\r\n]+\s*Status:\s*([^\n\r]+?)\s*[\r\n]+\s*Comentario:\s*([\s\S]*?)\s*$/;
// A partir desta troca de status, o SLA fica pausado enquanto o chamado depende de orgao governamental
// (SEFAZ, ANTT, Portal Nacional da GNRE) — conforme contrato com o cliente.
function isGovWaitStatus(status) {{
  return /sefaz|antt/i.test(status || '');
}}
const CATEGORIAS_SEM_TASK = ['Dúvida', 'Erro Operacional', 'Terceiros'];
TICKETS.forEach(t => {{
  const passouPorFilaBugs = (t.statusHistories||[]).some(h => isDevQueueStatus(h.status));
  t._classificacaoIncorreta = CATEGORIAS_SEM_TASK.indexOf(t.category) !== -1 && passouPorFilaBugs;
  t._motivoClassificacao = 'categoria "' + t.category + '" com task associada (fila de dev)';
}});
// Chamados resolvidos que passaram pelo status de espera de orgao governamental (SEFAZ/ANTT/GNRE) tem
// o tempo nesse status excluido do calculo de SLA — so detectavel via historico de status, disponivel
// apenas para o mes corrente (RESOLVED_MONTHS['0']).
// Texto de log/comentario indicando indisponibilidade de orgao governamental (usado como fallback
// retroativo, pra chamados de antes do status 'Aguardando Sefaz/ANTT' existir).
const GOV_LOG_RE = /sefaz|antt|prefeitura|portal nacional da gnre/i;
function aguardouOrgaoGovernamental(r) {{
  if ((r.statusHistories || []).some(h => isGovWaitStatus(h.status))) return true;
  const acoes = GOV_ACTIONS_BY_ID[String(r.id)] || [];
  return acoes.some(a => GOV_LOG_RE.test(a.description || ''));
}}

const AGING_EQUIPES = ['Suporte', 'Suporte N2'];
const AGING_STATUS = ['Em atendimento', N2_HANDOFF_STATUS, 'Aguardando Terceiros'];
const FILTERS = {{
  novos: t => t.status === 'Novo',
  emAtendimento: t => t.status === 'Em atendimento',
  aguardandoCliente: t => t.status === 'Aguardando Cliente',
  // KPIs do topo trocaram de "status atual" pra "urgencia de SLA": vence em 1h (ainda nao vencido,
  // mas faltam <=60min) e vence hoje (data-limite do SLA cai no dia de hoje, vencido ou nao).
  // Somente chamados com a equipe de Suporte (Suporte e fila do N2): Implantacao, CS e demais equipes nao entram.
  venceEm1Hora: t => AGING_EQUIPES.indexOf(t.ownerTeam) !== -1 && t._slaHoursLeft !== null && t._slaHoursLeft > 0 && t._slaHoursLeft <= 1,
  venceHoje: t => AGING_EQUIPES.indexOf(t.ownerTeam) !== -1 && t._sla !== null && brasiliaDateStr(t._sla) === TODAY_STR,
  slaVencidos: t => AGING_EQUIPES.indexOf(t.ownerTeam) !== -1 && t._slaVencido,
  // Aging (22/10/2026): alem do Suporte, inclui a fila do N2 (equipe 'Suporte N2') e os chamados 'Aguardando Terceiros'.
  bouncing: t => AGING_EQUIPES.indexOf(t.ownerTeam) !== -1 && AGING_STATUS.indexOf(t.status) !== -1 && t._hoursSinceUpdate !== null && t._hoursSinceUpdate >= 48,
  priorizados: t => isSuporte(t) && t._isPriorizado
    && !isDevQueueStatus(t.status) && t.status !== 'Aguardando Cliente' && t.status !== 'Em atendimento - CS',
  contraturno: t => t.status === 'Em atendimento' && CONTRATURNO_TECNICOS.indexOf(t.ownerName) !== -1,
  naoAtualizadosHoje: t => (t.status === 'Em atendimento' || t.status === 'Aguardando Cliente' || t.status === N2_HANDOFF_STATUS) && !t._updatedToday,
  cargaParada: t => (t.status === 'Em atendimento' || t.status === N2_HANDOFF_STATUS) && !!t.motivoPriorizacao && t.motivoPriorizacao.split('; ').some(m => m !== 'Whatsapp'),
  // Realizar reuniao com cliente: em atendimento (N1 ou N2) com MAIS de 5 interacoes publicas com o cliente e ainda sem solucao.
  // Fora do card: chamado com task associada (campo "Task Devops" preenchido, passou pela fila de desenvolvimento ou tem log do devops) e chamados do cliente Shopee.
  incidenteGeral: t => INC_STATUS.includes(t.status) && (t._incR1 || t._incPico),
  reuniaoCliente: t => (t.status === 'Em atendimento' || t.status === N2_HANDOFF_STATUS) && typeof t.interacoesCliente === 'number' && t.interacoesCliente > 5
    && !t.taskDevops && !(t.statusHistories || []).some(h => isDevQueueStatus(h.status)) && !devopsStatusLogs(t).length && !/shopee/i.test(t.clientOrg || ''),
  classificacaoIncorreta: t => t._classificacaoIncorreta,
  chatsEmAtendimento: t => t.status === 'Em atendimento' && (t.origin === 24 || !!t.chatGroup),
  chatsAguardando: t => t.status === 'Novo' && (t.origin === 24 || !!t.chatGroup),
}};

// --- Priorizacao operacional ---
// Ordem de atendimento pedida: 1) bloqueio operacional (MDFe/CIOT/GNRE/integracoes/carga travada,
// cadeia logistica conectada) -> 2) risco fiscal (possiveis multas). Niveis 3/4 (recorrencia/outros)
// foram removidos — chamados que nao se encaixam em 1 ou 2 nao aparecem mais nesta fila.
const OPERACIONAL_RE = /mdf[-\s]?e|\bciot\b|\bgnre\b|integra[cç][aã]o|carga\s*(trava|parad)|travad/i;
const FISCAL_RISCO_RE = /multa|risco fiscal|imposto|difal|\bicms\b|vencimento.*guia|guia.*vencid/i;

// Niveis 3 (Recorrencia/melhoria) e 4 (Outros) foram removidos a pedido — a fila agora so' lista
// chamados que se encaixam em bloqueio operacional ou risco fiscal (niveis 1 e 2).
function priorityTier(t) {{
  const s = t.subject || '';
  const isFiscal = FISCAL_RISCO_RE.test(s);
  const isOperacional = OPERACIONAL_RE.test(s);
  if (isOperacional && !isFiscal) return 1;
  if (isFiscal) return 2;
  return null;
}}
const TIER_INFO = {{
  1: {{ label: 'Bloqueio operacional', cls: 'tier-1' }},
  2: {{ label: 'Risco fiscal (multas)', cls: 'tier-2' }},
}};
const ATIVOS = TICKETS; // todos os TICKETS ja sao nao-fechados (o filtro antigo era um no-op)
ATIVOS.forEach(t => {{ t._tier = priorityTier(t); }});
const filaPriorizada = ATIVOS.filter(t => t._tier !== null).slice().sort((a,b) => {{
  if (a._tier !== b._tier) return a._tier - b._tier;
  return (b._hoursOpen||0) - (a._hoursOpen||0);
}});


// ===== Possivel incidente geral =====
// Regra 1: chamado Novo/Em atendimento (aberto nas ultimas 12 h) cujo assunto ou primeira mensagem cita sistema inoperante,
//          fora do ar, instabilidade no sistema/portal, lentidao no sistema, "todas as cargas/LTs", "nenhuma carga".
// Regra 2: pico - em 60 min, 3+ clientes diferentes com chamados de instabilidade/lentidao (termos estreitos) OU
//          5+ clientes diferentes com "travada"/nao emite/nao carrega (termos amplos). Calibrado com novembro/2026.
const INC_STATUS = ['Novo', 'Em atendimento', 'Em atendimento - N2'];
// Chamados que a equipe tirou do alerta ("Remover do painel"): lista no GitHub (branch config, lida pelo carregador) + o que este navegador acabou de remover.
const INC_REMOVIDOS = (function () {{
  const m = Object.assign({{}}, (window.__REM && window.__REM.removidos) || {{}});
  try {{ Object.assign(m, JSON.parse(localStorage.getItem('incRemovidos') || '{{}}')); }} catch (e) {{}}
  return new Set(Object.keys(m));
}})();
const INC_MIN_REMOVER_MIN = 5;
const INC_R1_HORAS = 12, INC_JANELA_MIN = 60, INC_MIN_ESTREITO = 3, INC_MIN_AMPLO = 5;
const INC_FORTE = /inoperan|fora do ar|sistema\s+(esta\s+|estao\s+)?(parado|caiu|lento|fora)|instabilidade\s+(no|do|na|de)\s+(sistema|portal|emite)|lentidao\s+(no\s+sistema|no\s+portal|emite)|todas\s+(as\s+)?(cargas|lts?)\b|nenhuma\s+carga|travamento\s+geral/;
const INC_PICO_ESTREITO = /instabilidade|lentidao|fora do ar|inoperan|sistema\s+(esta\s+|estao\s+)?(parado|caiu|lento)|indisponibilidade|todas\s+(as\s+)?(cargas|lts)/;
const INC_PICO_AMPLO = /travad|trava\b|travou|instabilidade|lentidao|fora do ar|inoperan|parado|indisponi|nao emit|nao carrega/;
function incNorm(s) {{ return String(s || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase(); }}
const INC_EVENTOS = (() => {{
  const fim = NOW.getTime(), lim = fim - INC_JANELA_MIN * 60000, vistos = new Set(), out = [];
  const add = t => {{
    const c = t._created || parseDt(t.createdDate); if (!c) return;
    const ms = c.getTime(); if (ms < lim || ms > fim + 60000) return;
    if (vistos.has(t.protocol) || INC_REMOVIDOS.has(String(t.protocol))) return; vistos.add(t.protocol);
    out.push({{ t: t, cli: t.clientOrg || '?', txt: incNorm((t.subject || '') + ' ' + String(t.description || '').slice(0, 400) + ' ' + String(t.printTexto || '')) }});
  }};
  TICKETS.forEach(add); RESOLVED_MONTH_ALL.forEach(add);
  return out;
}})();
function incPico(re, minimo) {{
  const ev = INC_EVENTOS.filter(e => re.test(e.txt)), clientes = new Set(ev.map(e => e.cli));
  return clientes.size >= minimo ? {{ ev: ev, clientes: clientes }} : null;
}}
const INC_P1 = incPico(INC_PICO_ESTREITO, INC_MIN_ESTREITO), INC_P2 = incPico(INC_PICO_AMPLO, INC_MIN_AMPLO);
// Pico por TEMA: clientes diferentes com erro no mesmo servico na ultima hora (ex.: vale-pedagio com 'erro VPO', 'erro VLP',
// '417 - VPR ... Sem Parar'), mesmo sem palavras de 'instabilidade'. Precisa do tema E de uma palavra de erro no mesmo chamado.
const INC_ERRO = /erro|rejeit|falha|problema|nao consegu|nao gera|nao emit|nao funciona|segue dando|dando esse|fora do ar|travad|travou/;
const INC_TEMAS = [
  {{ nome: 'vale-pedágio', re: /vale\s*-?\s*pedagio|pedagio|\bvp[orl]\b|sem\s*parar|veloe|conectcar|move\s*mais|repom|ticket\s*log|ambipar/ }},
  {{ nome: 'CIOT', re: /\bciot\b/ }},
  {{ nome: 'SEFAZ/rejeição', re: /sefaz|rejeicao|rejeitad|rejeitou/ }},
];
const INC_MIN_TEMA = 3;
const INC_PT = INC_TEMAS.map(tm => {{
  const ev = INC_EVENTOS.filter(e => tm.re.test(e.txt) && INC_ERRO.test(e.txt)), clientes = new Set(ev.map(e => e.cli));
  return clientes.size >= INC_MIN_TEMA ? {{ nome: tm.nome, ev: ev, clientes: clientes }} : null;
}}).filter(Boolean);
const INC_PICO_PROTOCOLOS = new Set([].concat(INC_P1 ? INC_P1.ev : [], INC_P2 ? INC_P2.ev : [], ...INC_PT.map(p => p.ev)).map(e => e.t.protocol));
const INC_PICO_CLIENTES = new Set([].concat(INC_P1 ? Array.from(INC_P1.clientes) : [], INC_P2 ? Array.from(INC_P2.clientes) : []));
TICKETS.forEach(t => {{
  const recente = t._created && (NOW - t._created) <= INC_R1_HORAS * 3600000;
  t._incR1 = !!recente && !INC_REMOVIDOS.has(String(t.protocol)) && INC_FORTE.test(incNorm((t.subject || '') + ' ' + String(t.description || '').slice(0, 600) + ' ' + String(t.printTexto || '')));
  t._incPico = INC_PICO_PROTOCOLOS.has(t.protocol);
}});

function apply(name) {{ return TICKETS.filter(FILTERS[name]); }}
function fmtH(h) {{
  if (h === null || h === undefined) return '-';
  if (h < 24) return h.toFixed(1) + 'h';
  return (h/24).toFixed(1) + 'd';
}}
function esc(s) {{
  return (s === null || s === undefined) ? '' : String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}}
// String literal em aspas simples para uso dentro de atributos onclick="..." (que usam aspas duplas) —
// evita que nomes de cliente/categoria com aspas duplas quebrem o parsing do atributo HTML.
function jsStr(s) {{
  return "'" + String(s == null ? '' : s).replace(/\\/g, '\\\\').replace(/'/g, "\\'") + "'";
}}

function byTecnico(items) {{
  const agg = {{}};
  items.forEach(t => {{ agg[t.ownerName] = (agg[t.ownerName]||0) + 1; }});
  return Object.entries(agg).sort((a,b) => b[1]-a[1]);
}}

function barsHtml(aggEntries, filterName, maxRows) {{
  maxRows = maxRows || 10;
  if (!aggEntries.length) return '<div class="empty-msg">Nenhum registro</div>';
  const top = Math.max(...aggEntries.map(e => e[1]));
  return aggEntries.slice(0, maxRows).map(([name, count]) => `
    <div class="bar-row" onclick="openModalTecnico('${{filterName}}', '${{name.replace(/'/g, "\\\\'")}}')">
      <div class="bar-label">${{esc(name)}}</div>
      <div class="bar-track"><div class="bar-fill" style="width:${{(count/top*100).toFixed(0)}}%"></div></div>
      <div class="bar-value">${{count}}</div>
    </div>`).join('');
}}

// Agrupa chamados priorizados pelo motivo (campo customizado "Motivo de Priorizacao" — MULTI-
// SELECAO: um chamado pode ter mais de um motivo marcado ao mesmo tempo, ex.: 'Whatsapp' E 'Carga
// parada (saida de veiculo)' juntos). O valor vem como string "Motivo A; Motivo B" (ver
// extract_motivo_priorizacao no lado Python) — cada chamado conta em CADA motivo que tiver
// marcado (nao so' no primeiro), entao a soma das barras pode passar do total de chamados
// priorizados. Chamados so com a tag e sem o campo caem em 'Sem motivo informado'.
function motivosDoTicket(t) {{
  return t.motivoPriorizacao ? t.motivoPriorizacao.split('; ') : ['Sem motivo informado'];
}}
function porMotivoPriorizacaoHtml(items) {{
  const agg = {{}};
  items.forEach(t => {{
    motivosDoTicket(t).forEach(motivo => {{ (agg[motivo] = agg[motivo] || []).push(t); }});
  }});
  const entries = Object.entries(agg).sort((a,b) => b[1].length - a[1].length);
  if (!entries.length) return '<div class="empty-msg">Nenhum chamado priorizado agora</div>';
  const top = Math.max(...entries.map(e => e[1].length));
  return entries.map(([motivo, lista]) => `
    <div class="bar-row" onclick="renderModal(${{jsStr(motivo + ' — priorizados')}}, TICKETS.filter(t=>motivosDoTicket(t).indexOf(${{jsStr(motivo)}})!==-1 && t._isPriorizado), 'open')">
      <div class="bar-label">${{esc(motivo)}}</div>
      <div class="bar-track"><div class="bar-fill" style="width:${{(lista.length/top*100).toFixed(0)}}%"></div></div>
      <div class="bar-value">${{lista.length}}</div>
    </div>`).join('');
}}

function ticketLink(id, protocol) {{
  return `<a href="${{MOVIDESK_BASE}}${{id}}" target="_blank" rel="noopener" class="ticket-link">${{esc(protocol)}}</a>`;
}}
function rowHtml(t, timeField) {{
  const timeVal = timeField === 'update' ? t._hoursSinceUpdate : t._hoursOpen;
  const cls = (timeField === 'update' && timeVal !== null && timeVal >= 48) ? 'stalest' : '';
  return `<tr>
    <td class="col-id">${{ticketLink(t.id, t.protocol)}}</td>
    <td class="col-subject">${{esc((t.subject||'').slice(0,60))}}</td>
    <td class="col-team">${{esc(t.clientOrg || '-')}}</td>
    <td class="col-team">${{esc(t.ownerName)}}</td>
    <td class="col-status">${{esc(t.status)}}</td>
    <td class="col-time ${{cls}}">${{fmtH(timeVal)}}</td>
  </tr>`;
}}

function tableHtml(items, timeField, maxRows) {{
  maxRows = maxRows || 12;
  if (!items.length) return '<tr><td colspan="6" class="empty-msg">Nenhum chamado</td></tr>';
  return items.slice(0, maxRows).map(t => rowHtml(t, timeField)).join('');
}}

function rowHtmlTier(t) {{
  const info = TIER_INFO[t._tier];
  return `<tr>
    <td class="col-tier"><span class="tier-badge ${{info.cls}}">${{info.label}}</span></td>
    <td class="col-id">${{ticketLink(t.id, t.protocol)}}</td>
    <td class="col-subject">${{esc((t.subject||'').slice(0,55))}}</td>
    <td class="col-team">${{esc(t.ownerName)}}</td>
    <td class="col-status">${{esc(t.status)}}</td>
    <td class="col-time">${{fmtH(t._hoursOpen)}}</td>
  </tr>`;
}}
function tableHtmlTier(items, maxRows) {{
  maxRows = maxRows || 20;
  if (!items.length) return '<tr><td colspan="6" class="empty-msg">Nenhum chamado</td></tr>';
  return items.slice(0, maxRows).map(rowHtmlTier).join('');
}}

function rowHtmlMisclass(t) {{
  return `<tr>
    <td class="col-id">${{ticketLink(t.id, t.protocol)}}</td>
    <td class="col-subject">${{esc((t.subject||'').slice(0,50))}}</td>
    <td class="col-status">${{esc(t.category)}}</td>
    <td class="col-team">${{esc(t._motivoClassificacao)}}</td>
    <td class="col-team">${{esc(t.ownerName)}}</td>
  </tr>`;
}}
function tableHtmlMisclass(items, maxRows) {{
  maxRows = maxRows || 14;
  if (!items.length) return '<tr><td colspan="5" class="empty-msg">Nenhum chamado sinalizado</td></tr>';
  return items.slice(0, maxRows).map(rowHtmlMisclass).join('');
}}

const LABELS = {{
  novos: 'Chamados novos',
  emAtendimento: 'Em atendimento',
  aguardandoCliente: 'Aguardando cliente',
  venceEm1Hora: 'Vencem em 1 hora',
  venceHoje: 'Vencem hoje',
  slaVencidos: 'SLA vencido agora',
  bouncing: 'Aging — parado ha mais de 2 dias (Em atendimento, fila N2 e terceiros)',
  priorizados: 'Priorizados (WhatsApp)',
  naoAtualizadosHoje: 'Nao atualizados hoje',
  contraturno: 'Contraturno (Alife e Vinicius) — em atendimento',
  cargaParada: 'Alto impacto',
  incidenteGeral: 'Indisponibilidade',
  reuniaoCliente: 'Realizar reuniao com cliente',
  classificacaoIncorreta: 'Possível classificação incorreta',
  chatsEmAtendimento: 'Chats em atendimento (aproximado)',
  chatsAguardando: 'Chats aguardando atendimento (aproximado)',
}};

function openModal(name) {{
  const items = apply(name);
  renderModal(LABELS[name] || name, items, name === 'bouncing' ? 'update' : 'open');
  if (name === 'incidenteGeral') incColunaRemover(items);
}}
// Coluna "Alerta" do modal de indisponibilidade: botao para tirar da lista um chamado que nao e' indisponibilidade geral.
// So' libera depois de 5 min da abertura; grava um log interno no Movidesk e a remocao vale para todos (api/removerindisp).
function incColunaRemover(items) {{
  const tab = document.querySelector('#modalOverlay table'); if (!tab) return;
  tab.classList.add('inc-acao');
  const linhas = document.querySelectorAll('#modalTbody tr');
  items.forEach((t, i) => {{
    const tr = linhas[i]; if (!tr) return;
    const min = t._created ? Math.floor((NOW - t._created) / 60000) : 999;
    const td = document.createElement('td'); td.className = 'col-time inc-acao-td';
    if (min < INC_MIN_REMOVER_MIN) td.innerHTML = '<button type="button" class="inc-rem" disabled title="Disponível 5 minutos após a abertura">Remover do painel</button><br><small>em ' + (INC_MIN_REMOVER_MIN - min) + ' min</small>';
    else td.innerHTML = '<button type="button" class="inc-rem" onclick="incRemover(' + jsStr(String(t.protocol)) + ', this)">Remover do painel</button>';
    tr.appendChild(td);
  }});
}}
async function incRemover(protocolo, btn) {{
  if (!confirm('O chamado ' + protocolo + ' NÃO se trata de indisponibilidade geral?\n\nEle sai da lista de alerta e um log interno é registrado no Movidesk.')) return;
  btn.disabled = true; btn.textContent = 'Removendo...';
  try {{
    const resp = await fetch('/api/removerindisp', {{ method: 'POST', headers: {{ 'Content-Type': 'application/json' }}, body: JSON.stringify({{ protocolo: protocolo }}) }});
    const d = await resp.json().catch(() => ({{}}));
    if (!resp.ok && !d.logGravado) {{ btn.disabled = false; btn.textContent = 'Remover do painel'; alert(d.erro || ('Não foi possível remover (' + resp.status + ').')); return; }}
    try {{ const m = JSON.parse(localStorage.getItem('incRemovidos') || '{{}}'); m[protocolo] = new Date().toISOString(); localStorage.setItem('incRemovidos', JSON.stringify(m)); }} catch (e) {{}}
    if (d.erro || d.aviso) alert(d.erro || d.aviso);
    location.reload();
  }} catch (e) {{ btn.disabled = false; btn.textContent = 'Remover do painel'; alert('Falha de conexão ao remover.'); }}
}}
(function () {{
  const ov = document.getElementById('modalOverlay'); if (!ov) return;
  new MutationObserver(() => {{ if (!ov.classList.contains('open')) {{ const t = ov.querySelector('table'); if (t) t.classList.remove('inc-acao'); }} }}).observe(ov, {{ attributes: true, attributeFilter: ['class'] }});
}})();
function openModalTecnico(name, tecnico) {{
  const items = apply(name).filter(t => t.ownerName === tecnico);
  renderModal((LABELS[name]||name) + ' — ' + tecnico, items, name === 'bouncing' ? 'update' : 'open');
}}
// --- Exportacao para Excel ---
// No site (Vercel) baixa um .csv pelo proprio navegador: separador ';' e BOM, que o Excel em portugues abre direto em
// colunas e com acentos. Dentro de um Artifact do Claude (window.claude.downloads) continua o .txt por tabulacao.
function exportTxt(filename, headers, rows) {{
  const limpa = v => String(v === null || v === undefined ? '' : v).replace(/\r?\n/g, ' ');
  if (window.claude && window.claude.downloads) {{
    const linhas = [headers.join('\t')].concat(rows.map(r => headers.map(h => limpa(r[h]).replace(/\t/g, ' ')).join('\t')));
    window.claude.downloads.save({{filename, data: '\ufeff' + linhas.join('\r\n')}}).catch(err => {{
      console.error('export failed', err);
      if (err && err.code !== 'declined') alert('Não foi possível exportar: ' + (err.message || err.code));
    }});
    return;
  }}
  // celula que comeca com = + - @ ganha apostrofo: evita o Excel interpretar texto de chamado como formula
  const cel = v => {{ let t = limpa(v); if (/^[=+\-@]/.test(t)) t = "'" + t; return '"' + t.replace(/"/g, '""') + '"'; }};
  const linhas = [headers.map(cel).join(';')].concat(rows.map(r => headers.map(h => cel(r[h])).join(';')));
  try {{
    const blob = new Blob(['\ufeff' + linhas.join('\r\n')], {{type: 'text/csv;charset=utf-8'}});
    const url = URL.createObjectURL(blob), a = document.createElement('a');
    a.href = url; a.download = String(filename || 'chamados.csv').replace(/\.txt$/i, '.csv');
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
  }} catch (err) {{
    console.error('export failed', err);
    alert('Não foi possível exportar: ' + (err.message || err));
  }}
}}
function exportLiveList(items, filename) {{
  const headers = ['Protocolo','Assunto','Tecnico','Status','AbertoHoras'];
  const rows = items.map(t => ({{
    Protocolo: t.protocol, Assunto: t.subject, Tecnico: t.ownerName, Status: t.status,
    AbertoHoras: (t._hoursOpen != null ? t._hoursOpen.toFixed(1) : '')
  }}));
  exportTxt(filename, headers, rows);
}}
function exportHistListToExcel(items, filename) {{
  const headers = ['Protocolo','Assunto','Tecnico','Categoria','ResolvidoEm'];
  const rows = items.map(r => ({{
    Protocolo: r.protocol, Assunto: r.subject, Tecnico: r.ownerName, Categoria: r.category, ResolvidoEm: fmtDate(r.resolvedIn)
  }}));
  exportTxt(filename, headers, rows);
}}
function exportButtonHtml(onclickExpr, title) {{
  return `<span class="export-btn" title="${{title || 'Exportar para Excel (.csv)'}}" onclick="${{onclickExpr}}">⬇ Excel</span>`;
}}

let CURRENT_MODAL_ITEMS = [];
let CURRENT_MODAL_KIND = 'live';
function exportCurrentModal() {{
  const fname = 'chamados_' + Date.now() + '.txt';
  if (CURRENT_MODAL_KIND === 'hist') exportHistListToExcel(CURRENT_MODAL_ITEMS, fname);
  else exportLiveList(CURRENT_MODAL_ITEMS, fname);
}}

function renderModal(title, items, timeField) {{
  document.getElementById('modalTitle').textContent = title;
  document.getElementById('modalCount').textContent = items.length + ' chamado(s)';
  document.getElementById('modalTimeHeader').textContent = timeField === 'update' ? 'Parado ha' : 'Aberto ha';
  document.getElementById('modalTbody').innerHTML = tableHtml(items.sort((a,b) => (b._hoursOpen||0)-(a._hoursOpen||0)), timeField, 200);
  document.getElementById('modalOverlay').classList.add('open');
  CURRENT_MODAL_ITEMS = items;
  CURRENT_MODAL_KIND = 'live';
}}

// --- Historico: modal com os chamados por tras de cada media/barra/categoria ---
function fmtDate(s) {{
  const d = parseDt(s);
  if (!d) return '-';
  return d.toLocaleDateString('pt-BR') + ' ' + d.toLocaleTimeString('pt-BR', {{hour:'2-digit', minute:'2-digit'}});
}}
function rowHtmlHist(r) {{
  return `<tr class="hist-row">
    <td class="col-id">${{ticketLink(r.id, r.protocol)}}</td>
    <td class="col-subject">${{esc((r.subject||'').slice(0,60))}}</td>
    <td class="col-team">${{esc(r.clientOrg || '-')}}</td>
    <td class="col-team">${{esc(r.ownerName)}}</td>
    <td class="col-status">${{esc(r.category)}}</td>
    <td class="col-time">${{fmtDate(r.resolvedIn)}}</td>
  </tr>`;
}}
function tableHtmlHist(items, maxRows) {{
  maxRows = maxRows || 300;
  if (!items.length) return '<tr><td colspan="6" class="empty-msg">Nenhum chamado</td></tr>';
  return items.slice(0, maxRows).map(rowHtmlHist).join('');
}}
// Status de SLA de UM chamado — mesmo criterio usado nos KPIs agregados de SLA no resto do painel
// (desconsidera reabertura indevida do Azure e espera por orgao governamental).
function slaStatusHtml(r) {{
  if (!r.slaSolutionDate) return `<span style="color:var(--text3)">– Sem SLA</span>`;
  if (!entraSla(r)) return `<span style="color:var(--text3)">– Fora do SLA</span>`;
  const noPrazo = slaNoPrazo(r), est = r.slaEstimado ? ' <small style="color:var(--text3)">(prazo estimado)</small>' : '';
  return (noPrazo ? `<span style="color:var(--ok); font-weight:700;">✓ No prazo</span>` : `<span style="color:var(--danger); font-weight:700;">✗ Fora do prazo</span>`) + est;
}}
// Tabela de chamados resolvidos da aba Clientes — mesma base do tableHtmlHist, mas com Data de
// abertura e status de SLA por chamado (pedido do usuario 2026-08-25).
function rowHtmlHistCliente(r) {{
  return `<tr class="hist-row">
    <td class="col-id">${{ticketLink(r.id, r.protocol)}}</td>
    <td class="col-subject">${{esc((r.subject||'').slice(0,60))}}</td>
    <td class="col-team">${{esc(r.clientOrg || '-')}}</td>
    <td class="col-team">${{esc(r.ownerName)}}</td>
    <td class="col-status">${{esc(r.category)}}</td>
    <td class="col-time">${{fmtDate(r.createdDate)}}</td>
    <td class="col-time">${{slaStatusHtml(r)}}</td>
    <td class="col-time">${{fmtDate(r.resolvedIn)}}</td>
  </tr>`;
}}
function tableHtmlHistCliente(items, maxRows) {{
  maxRows = maxRows || 300;
  if (!items.length) return '<tr><td colspan="8" class="empty-msg">Nenhum chamado</td></tr>';
  return items.slice(0, maxRows).map(rowHtmlHistCliente).join('');
}}
function renderModalHist(title, items) {{
  document.getElementById('modalTitle').textContent = title;
  document.getElementById('modalCount').textContent = items.length + ' chamado(s)';
  document.getElementById('modalTimeHeader').textContent = 'Resolvido em';
  const sorted = items.slice().sort((a,b) => new Date(b.resolvedIn) - new Date(a.resolvedIn));
  document.getElementById('modalTbody').innerHTML = tableHtmlHist(sorted);
  document.getElementById('modalOverlay').classList.add('open');
  CURRENT_MODAL_ITEMS = sorted;
  CURRENT_MODAL_KIND = 'hist';
}}
function openModalHistTecnico(source, tecnico) {{
  const items = (source === 'chats' ? chatsMes : RESOLVED_MONTH).filter(r => r.ownerName === tecnico);
  const label = source === 'chats' ? 'Chats resolvidos' : 'Chamados resolvidos';
  renderModalHist(`${{label}} — ${{tecnico}} (mes)`, items);
}}

// --- Painel executivo: indicadores e graficos (KPIs + ranking por tecnico/cliente/categoria) por
// tras de um numero, em vez de uma lista simples de chamados — usado nos drill-downs gerenciais
// (ex.: tabela "Chamados fechados por categoria" da Reuniao Mensal).
let PAINEL_EXEC_ITEMS = [];
let PAINEL_EXEC_TITLE = '';
let PAINEL_EXEC_GRUPOS = {{}};
function topNPorChave(items, keyFn, n) {{
  const counts = {{}};
  items.forEach(r => {{ const k = keyFn(r) || 'Nao informado'; counts[k] = (counts[k] || 0) + 1; }});
  return Object.entries(counts).sort((a,b) => b[1] - a[1]).slice(0, n || 10);
}}
function painelExecBarsHtml(pares, dim) {{
  if (!pares.length) return '<div class="empty-msg">Sem dados</div>';
  const top = Math.max(...pares.map(e => e[1]));
  return pares.map(([nome, count], i) => `
    <div class="bar-row" onclick="abrirPainelExecDrill('${{dim}}', ${{i}})">
      <div class="bar-label">${{esc(nome)}}</div>
      <div class="bar-track"><div class="bar-fill" style="width:${{(count/top*100).toFixed(0)}}%"></div></div>
      <div class="bar-value">${{count}}</div>
    </div>`).join('');
}}
function abrirPainelExecDrill(dim, idx) {{
  const grupo = PAINEL_EXEC_GRUPOS[dim];
  if (!grupo || !grupo[idx]) return;
  const nome = grupo[idx][0];
  const keyFn = dim === 'tecnico' ? (r => r.ownerName || 'Nao informado')
    : dim === 'cliente' ? (r => r.clientOrg || 'Nao informado')
    : (r => r.category || 'Sem categoria');
  renderModalHist(`${{PAINEL_EXEC_TITLE}} — ${{nome}}`, PAINEL_EXEC_ITEMS.filter(r => keyFn(r) === nome));
}}
function renderPainelExecutivo(title, items, opts) {{
  opts = opts || {{}};
  PAINEL_EXEC_ITEMS = items;
  PAINEL_EXEC_TITLE = title;
  document.getElementById('painelExecTitle').textContent = title;
  document.getElementById('painelExecCount').textContent = items.length + ' chamado(s)';

  const ind = computeIndicadores(items);
  const pctPrimeira = items.length ? Math.round(items.filter(isPrimeiraResposta).length / items.length * 100) : 0;
  document.getElementById('painelExecKpis').innerHTML =
    kpiTileStatic('neutral', items.length, 'Total de chamados', '', {{ t: title, i: items }}) +
    kpiTileStatic('warn', ind.mttrH !== null ? fmtH(ind.mttrH) : '-', 'Tempo medio de atendimento', `${{items.filter(r=>r.createdDate && r.resolvedIn).length}} com tempo calculavel`, {{ t: title + ' — com tempo calculável', i: items.filter(r=>r.createdDate && r.resolvedIn) }}) +
    kpiTileStatic(ind.pctSla !== null && ind.pctSla < 70 ? 'danger' : 'ok', ind.pctSla !== null ? `${{ind.pctSla}}%` : '-', 'SLA no prazo', `${{ind.comSlaLength}} com SLA definido`, {{ t: title + ' — com SLA definido', i: items.filter(entraSla) }}) +
    kpiTileStatic('neutral', `${{pctPrimeira}}%`, '% 1a resposta', '', {{ t: title + ' — 1ª resposta', i: items.filter(isPrimeiraResposta) }}) +
    kpiTileStatic(ind.reincidencia > 0 ? 'danger' : 'ok', ind.reincidencia, 'Reincidencia (reabertos)', `${{ind.pctReincidencia}}% do total`, {{ t: title + ' — reabertos', i: items.filter(r => foiReaberto(r)) }});

  const porTecnico = topNPorChave(items, r => r.ownerName, 10);
  const porCliente = topNPorChave(items, r => r.clientOrg, 10);
  const porCategoria = topNPorChave(items, r => r.category, 10);
  PAINEL_EXEC_GRUPOS = {{ tecnico: porTecnico, cliente: porCliente, categoria: porCategoria }};

  document.getElementById('painelExecCharts').innerHTML = `
    <div class="panel" style="flex:1 1 320px; min-height:unset;">
      <h2>👤 Por tecnico</h2>
      <div>${{painelExecBarsHtml(porTecnico, 'tecnico')}}</div>
    </div>
    <div class="panel" style="flex:1 1 320px; min-height:unset;">
      <h2>🏢 Por cliente</h2>
      <div>${{painelExecBarsHtml(porCliente, 'cliente')}}</div>
    </div>
    ${{opts.ocultarCategoria ? '' : `<div class="panel" style="flex:1 1 320px; min-height:unset;">
      <h2>🏷 Por categoria</h2>
      <div>${{painelExecBarsHtml(porCategoria, 'categoria')}}</div>
    </div>`}}
  `;

  const amostra = items.slice().sort((a,b) => new Date(b.resolvedIn) - new Date(a.resolvedIn));
  document.getElementById('painelExecTbodySub').textContent = `Mostrando ${{Math.min(15, amostra.length)}} de ${{amostra.length}} — lista completa disponivel pelo botao "Exportar Excel" acima`;
  document.getElementById('painelExecTbody').innerHTML = tableHtmlHist(amostra, 15);
  document.getElementById('painelExecOverlay').classList.add('open');
  CURRENT_MODAL_ITEMS = items;
  CURRENT_MODAL_KIND = 'hist';
}}
document.getElementById('painelExecCloseBtn').addEventListener('click', () => {{
  document.getElementById('painelExecOverlay').classList.remove('open');
}});
document.getElementById('painelExecOverlay').addEventListener('click', (e) => {{
  if (e.target.id === 'painelExecOverlay') e.currentTarget.classList.remove('open');
}});
// Situacoes recorrentes no mes: agrupa os chamados resolvidos por assunto normalizado, listando os
// que se repetiram 2+ vezes e quais clientes ("ofensores") tiveram esse mesmo problema.
function normalizeSubjectHist(s) {{
  return (s || '').toLowerCase().replace(/[^a-z0-9à-ü ]/g, '').replace(/\s+/g, ' ').trim();
}}
function chamadosRecorrentesDoMes(items) {{
  const grupos = {{}};
  items.forEach(r => {{
    const key = normalizeSubjectHist(r.subject);
    if (!key) return;
    if (!grupos[key]) grupos[key] = {{ subject: r.subject, protocolos: new Set(), clientes: new Set(), count: 0 }};
    grupos[key].protocolos.add(r.protocol);
    grupos[key].clientes.add(r.clientOrg || 'Sem cliente');
    grupos[key].count++;
  }});
  return Object.values(grupos).filter(g => g.count >= 2).sort((a,b) => b.count - a.count);
}}
function renderRecorrenciasHtml(grupos) {{
  if (!grupos.length) return '<div class="empty-msg">Nenhuma situacao recorrente identificada no mes</div>';
  return grupos.map((g, i) => `
    <div class="bar-row" onclick="abrirModalRecorrencia(${{i}})">
      <div class="bar-label" style="width:auto; flex:1;">${{esc(g.subject)}} <span style="color:var(--text3); font-size:10.5px;">(${{Array.from(g.clientes).slice(0,3).map(esc).join(', ')}}${{g.clientes.size>3 ? ' +'+(g.clientes.size-3) : ''}})</span></div>
      <div class="bar-value">${{g.count}}</div>
    </div>
  `).join('');
}}
function abrirModalRecorrencia(idx) {{
  const grupos = chamadosRecorrentesDoMes(RESOLVED_MONTH);
  const g = grupos[idx];
  if (!g) return;
  const items = RESOLVED_MONTH.filter(r => g.protocolos.has(r.protocol));
  renderModalHist(`Recorrencia — ${{g.subject}}`, items);
}}
function openModalHistCategoria(cat) {{
  const items = RESOLVED_MONTH.filter(r => (r.category || 'Sem categoria') === cat && entraSla(r));
  renderModalHist(`SLA — ${{cat}} (mes)`, items);
}}
function openModalHistSimple(kind) {{
  if (kind === 'primeiraRespostaHoje') renderModalHist('Resolvidos c/ 1a resposta (hoje)', RESOLVED_TODAY.filter(isPrimeiraResposta));
  else if (kind === 'primeiraRespostaMes') renderModalHist('Resolvidos c/ 1a resposta (mes)', RESOLVED_MONTH.filter(isPrimeiraResposta));
  else if (kind === 'slaNoPrazoMes') renderModalHist('Fora do SLA (mes) — todas categorias', RESOLVED_MONTH.filter(r => {{
    if (!entraSla(r)) return false;
    return !slaNoPrazo(r);
  }}));
  else if (kind === 'chatsMes') renderModalHist('Chats resolvidos (mes)', chatsMes);
}}
document.getElementById('modalCloseBtn').addEventListener('click', () => {{
  document.getElementById('modalOverlay').classList.remove('open');
}});
document.getElementById('modalOverlay').addEventListener('click', (e) => {{
  if (e.target.id === 'modalOverlay') e.currentTarget.classList.remove('open');
}});
document.addEventListener('keydown', (e) => {{
  if (e.key === 'Escape') {{
    document.getElementById('modalOverlay').classList.remove('open');
    document.getElementById('painelExecOverlay').classList.remove('open');
  }}
}});

// Titulos/nomes dos cards principais podem ser editados (duplo clique) — a alteracao fica
// salva no localStorage deste navegador e sobrevive a atualizacoes automaticas dos dados.
function labelKey(rawLabel) {{
  let h = 0;
  for (let i = 0; i < rawLabel.length; i++) {{ h = (h * 31 + rawLabel.charCodeAt(i)) | 0; }}
  return 'labelOverride_' + h;
}}
function saveLabelOverride(el, key) {{
  el.contentEditable = 'false';
  const text = el.textContent.trim();
  if (text) localStorage.setItem(key, text); else localStorage.removeItem(key);
}}
function editableLabel(rawLabel) {{
  const key = labelKey(rawLabel);
  const saved = localStorage.getItem(key);
  const displayHtml = saved ? esc(saved) : rawLabel;
  return `<div class="label" title="Duplo clique para renomear"
    ondblclick="event.stopPropagation(); this.contentEditable='true'; this.focus();"
    onmousedown="if(this.isContentEditable) event.stopPropagation();"
    onblur="saveLabelOverride(this, '${{key}}')"
    onkeydown="if(event.key==='Enter'){{event.preventDefault(); this.blur();}} event.stopPropagation();"
  >${{displayHtml}}</div>`;
}}

function kpiTile(cls, count, label, filterName, hint) {{
  return `<div class="kpi ${{cls}}" tabindex="0" role="button" onclick="openModal('${{filterName}}')" onkeydown="if(event.key==='Enter')openModal('${{filterName}}')">
    <div class="value">${{count}}</div>
    ${{editableLabel(label)}}
    ${{hint ? `<div class="hint">${{hint}}</div>` : ''}}
  </div>`;
}}
function kpiTileStatic(cls, count, label, hint) {{
  return `<div class="kpi ${{cls}}">
    <div class="value">${{count}}</div>
    ${{editableLabel(label)}}
    ${{hint ? `<div class="hint">${{hint}}</div>` : ''}}
  </div>`;
}}
function kpiTileClick(cls, count, label, onclickExpr, hint) {{
  return `<div class="kpi ${{cls}}" tabindex="0" role="button" onclick="${{onclickExpr}}" onkeydown="if(event.key==='Enter'){{${{onclickExpr}}}}">
    <div class="value">${{count}}</div>
    ${{editableLabel(label)}}
    ${{hint ? `<div class="hint">${{hint}}</div>` : ''}}
  </div>`;
}}
function kpiTileHist(cls, count, label, kind, hint) {{
  return `<div class="kpi ${{cls}}" tabindex="0" role="button" onclick="openModalHistSimple('${{kind}}')" onkeydown="if(event.key==='Enter')openModalHistSimple('${{kind}}')">
    <div class="value">${{count}}</div>
    ${{editableLabel(label)}}
    ${{hint ? `<div class="hint">${{hint}}</div>` : ''}}
  </div>`;
}}

function showTab(name, skipSave) {{
  document.getElementById('tabLive').classList.toggle('active', name === 'live');
  document.getElementById('tabHist').classList.toggle('active', name === 'hist');
  document.getElementById('tabClientes').classList.toggle('active', name === 'clientes');
  document.getElementById('tabOneOnOne').classList.toggle('active', name === 'oneOnOne');
  document.getElementById('tabGamificacao').classList.toggle('active', name === 'gamificacao');
  document.getElementById('tabReuniaoMensal').classList.toggle('active', name === 'reuniaoMensal');
  document.getElementById('tabGestaoMelhorias').classList.toggle('active', name === 'gestaoMelhorias');
  document.getElementById('tabFluxo').classList.toggle('active', name === 'fluxo');
  document.getElementById('tabBtnLive').classList.toggle('active', name === 'live');
  document.getElementById('tabBtnHist').classList.toggle('active', name === 'hist');
  document.getElementById('tabBtnClientes').classList.toggle('active', name === 'clientes');
  document.getElementById('tabBtnOneOnOne').classList.toggle('active', name === 'oneOnOne');
  document.getElementById('tabBtnGamificacao').classList.toggle('active', name === 'gamificacao');
  document.getElementById('tabBtnReuniaoMensal').classList.toggle('active', name === 'reuniaoMensal');
  document.getElementById('tabBtnGestaoMelhorias').classList.toggle('active', name === 'gestaoMelhorias');
  document.getElementById('tabBtnFluxo').classList.toggle('active', name === 'fluxo');
  if (!skipSave) localStorage.setItem('activeTab', name);
}}
// Restaura a aba ativa apos o auto-refresh da pagina (nunca restaura direto em abas com senha, exige senha de novo)
const _savedTab = localStorage.getItem('activeTab') || 'live';
const _abasComSenha = ['oneOnOne', 'gamificacao', 'reuniaoMensal'];
showTab(_abasComSenha.indexOf(_savedTab) !== -1 ? 'live' : _savedTab, true);

// Resolvidos com 1a resposta (hoje e no mes)
// Regra: chamado aberto e resolvido com no maximo 2 respostas (abertura + 1 retorno que ja resolveu),
// ou seja actionCount <= 3 (abertura do cliente + retorno automatico + a resposta que resolveu).
// Isso substitui o campo nativo resolvedInFirstCall do Movidesk, que usa outro criterio.
const FIRST_RESPONSE_MAX_ACTIONS = 3;
function isPrimeiraResposta(r) {{
  return typeof r.actionCount === 'number' && r.actionCount <= FIRST_RESPONSE_MAX_ACTIONS;
}}

const resolvidosHoje = RESOLVED_TODAY.length;
const resolvidosPrimeiraRespostaHoje = RESOLVED_TODAY.filter(isPrimeiraResposta).length;
const pctPrimeiraRespostaHoje = resolvidosHoje ? Math.round(resolvidosPrimeiraRespostaHoje / resolvidosHoje * 100) : 0;

const resolvidosMes = RESOLVED_MONTH.length;
const resolvidosPrimeiraRespostaMes = RESOLVED_MONTH.filter(isPrimeiraResposta).length;
const pctPrimeiraRespostaMes = resolvidosMes ? Math.round(resolvidosPrimeiraRespostaMes / resolvidosMes * 100) : 0;

// SLA por categoria — somente chamados RESOLVIDOS dentro do mes corrente,
// comparando data de resolucao contra o prazo de SLA (slaSolutionDate).
// So exclui os reabertos INDEVIDAMENTE (integracao do Azure) — reaberturas legitimas contam normalmente.
const slaPorCategoria = {{}};
RESOLVED_MONTH.filter(r => entraSla(r)).forEach(r => {{
  const cat = r.category || 'Sem categoria';
  if (!slaPorCategoria[cat]) slaPorCategoria[cat] = {{ total: 0, noPrazo: 0 }};
  slaPorCategoria[cat].total++;
  const resolvedIn = parseDt(r.resolvedIn);
  const slaDate = parseDt(r.slaSolutionDate);
  if (resolvedIn && slaDate && resolvedIn <= slaDate) slaPorCategoria[cat].noPrazo++;
}});
const slaCategoriasOrdenadas = Object.entries(slaPorCategoria).sort((a,b) => (a[1].noPrazo/a[1].total) - (b[1].noPrazo/b[1].total));
const totalComSla = Object.values(slaPorCategoria).reduce((s,v)=>s+v.total,0);
const totalSlaNoPrazo = Object.values(slaPorCategoria).reduce((s,v)=>s+v.noPrazo,0);
const pctSlaNoPrazoGeral = totalComSla ? Math.round(totalSlaNoPrazo/totalComSla*100) : 0;

// Chats — historico (origin 24 no Movidesk), resolvidos no mes e hoje
chatsMes = RESOLVED_MONTH.filter(r => r.origin === 24);
const chatsHoje = RESOLVED_TODAY.filter(r => r.origin === 24);
const pctChatsMes = RESOLVED_MONTH.length ? Math.round(chatsMes.length / RESOLVED_MONTH.length * 100) : 0;
const chatsPorTecnico = byTecnicoResolved(chatsMes);
const resolvidosPorTecnicoMes = byTecnicoResolved(RESOLVED_MONTH);

function byTecnicoResolved(items) {{
  const agg = {{}};
  items.forEach(r => {{ agg[r.ownerName] = (agg[r.ownerName]||0) + 1; }});
  return Object.entries(agg).sort((a,b) => b[1]-a[1]);
}}

// --- Ciclo de atendimento tecnico (N1 -> N2 -> dev), usado no ciclo de vida do Bug (Historico) e
// nos indicadores tecnicos N1/N2 (One-on-One) ---
// Baseado no historico de status (statusHistories) de cada chamado, com 3 etapas:
// - "tempo de repasse - N1": tempo UTIL (permanencyTimeWorkingTime, exclui 'Aguardando Cliente') desde
//   a abertura do chamado ate ele ser passado pro status 'Em atendimento - N2' (repasse do N1 pro N2).
// - "tempo abertura task": tempo (corrido) desde o repasse pro N2 ate o chamado entrar na fila de
//   desenvolvimento ('Aguardando Desenvolvimento') — ou seja, ate a task ser de fato aberta/vinculada.
// - "tempo aberto no devops": desde a task aberta ate o devops registrar (via nota/comentario do
//   Azure, buscada em ACTIONS_BY_ID) que o chamado foi pra validacao ou ficou em impedimento; quando
//   nao ha essa nota (integracao nao logou, ou chamado antigo), cai no fallback de somar o tempo
//   corrido em todas as passagens pela fila de desenvolvimento (comportamento anterior a este ajuste).
function calcularCicloAtendimentoTecnico(r) {{
  if (!(r.statusHistories || []).length) return null;
  const hist = r.statusHistories.map(h => ({{ ...h, _d: parseDt(h.changedDate) }})).sort((a,b) => a._d - b._d);

  const idxN2 = hist.findIndex(h => h.status === N2_HANDOFF_STATUS);
  const tempoRepasseN1H = idxN2 > 0
    ? hist.slice(0, idxN2).filter(h => h.status !== 'Aguardando Cliente').reduce((s,h) => s + (h.permanencyTimeWorkingTime || 0), 0) / 3600
    : (idxN2 === 0 ? 0 : null);

  // "passou por task" (gerou task de dev) nao depende do repasse pro N2 ter acontecido — chamados do
  // fluxo antigo (antes do status 'Em atendimento - N2' existir) tambem geram task normalmente.
  const idxDevQueueAny = hist.findIndex(h => isDevQueueStatus(h.status));
  // Ja o "tempo abertura task" (repasse -> task) so faz sentido quando existe o repasse pro N2 —
  // usamos a primeira entrada na fila de dev QUE VEM DEPOIS do repasse.
  let idxDevQueueAposN2 = -1;
  if (idxN2 !== -1) {{
    for (let i = idxN2; i < hist.length; i++) {{
      if (isDevQueueStatus(hist[i].status)) {{ idxDevQueueAposN2 = i; break; }}
    }}
  }}
  const tempoAberturaTaskH = (idxN2 !== -1 && idxDevQueueAposN2 !== -1)
    ? hist.slice(idxN2, idxDevQueueAposN2).reduce((s,h) => s + (h.permanencyTimeFullTime || 0), 0) / 3600
    : null;

  // Ancora do tempo em devops: prefere a entrada na fila de dev POS-repasse (fluxo novo); se nao houver
  // repasse pro N2 registrado (chamado do fluxo antigo), usa a primeira entrada na fila de dev, igual
  // ao calculo anterior a este ajuste.
  const idxDevQueueAncora = idxDevQueueAposN2 !== -1 ? idxDevQueueAposN2 : idxDevQueueAny;
  let devopsSeconds = null;
  if (idxDevQueueAncora !== -1) {{
    const devEntryDate = hist[idxDevQueueAncora]._d;
    const acoes = ACTIONS_BY_ID[String(r.id)] || [];
    const logDevops = acoes
      .map(a => ({{ ...a, _d: parseDt(a.createdDate) }}))
      .filter(a => a._d && devEntryDate && a._d > devEntryDate && /valida|impedimento/i.test(a.description || ''))
      .sort((a,b) => a._d - b._d)[0];
    devopsSeconds = logDevops
      ? (logDevops._d - devEntryDate) / 1000
      : hist.filter(h => isDevQueueStatus(h.status)).reduce((s,h) => s + (h.permanencyTimeFullTime || 0), 0);
  }}

  // "tempo pra assumir" (N2): statusHistories so' diz QUANDO o chamado entrou na fila N2, nao QUEM/
  // QUANDO um tecnico de fato assumiu a titularidade — por isso usa ownerHistories (troca de dono),
  // pegando a primeira troca de dono que aconteceu NA OU DEPOIS da entrada no status N2. "tempo de
  // atendimento depois que assumiu" e' so' resolvedIn menos essa data de assuncao.
  let tempoAssumirN2H = null;
  let assumirN2Date = null;
  if (idxN2 !== -1 && (r.ownerHistories || []).length) {{
    const entradaN2Date = hist[idxN2]._d;
    const assumiu = r.ownerHistories
      .map(h => ({{ ...h, _d: parseDt(h.changedDate) }}))
      .filter(h => h._d && entradaN2Date && h._d >= entradaN2Date)
      .sort((a,b) => a._d - b._d)[0];
    if (assumiu) {{
      tempoAssumirN2H = (assumiu._d - entradaN2Date) / 3600000;
      assumirN2Date = assumiu._d;
    }}
  }}
  const resolvidoDate = parseDt(r.resolvedIn);
  const tempoAtendimentoAposAssumirH = (assumirN2Date && resolvidoDate) ? (resolvidoDate - assumirN2Date) / 3600000 : null;

  // Assertividade de analise (N1): o chamado foi mandado pro N2 como Bug mas devolvido sem chegar
  // a virar task de dev (ou seja, o N2 olhou e decidiu que nao era bug de verdade) — sinal usado no
  // indicador "Assertividade de analise (nao devolvido pelo N2)". null = nunca foi pro N2 (nao se
  // aplica); true = foi devolvido (voltou pro 'Em atendimento' sem passar pela fila de dev antes);
  // false = seguiu o fluxo normal (virou task, ou ficou/terminou em N2).
  let foiDevolvidoPeloN2 = null;
  if (idxN2 !== -1) {{
    foiDevolvidoPeloN2 = false;
    for (let i = idxN2 + 1; i < hist.length; i++) {{
      if (isDevQueueStatus(hist[i].status)) break; // avancou pra fila de dev -> nao foi devolvido
      if (hist[i].status === 'Em atendimento') {{ foiDevolvidoPeloN2 = true; break; }}
    }}
  }}

  return {{
    protocol: r.protocol,
    urgency: r.urgency,
    ownerName: r.ownerName,
    tempoRepasseN1H,
    tempoAberturaTaskH,
    tempoAssumirN2H,
    tempoAtendimentoAposAssumirH,
    devopsH: devopsSeconds !== null ? devopsSeconds / 3600 : null,
    passouPorN2: idxN2 !== -1,
    passouPorTask: idxDevQueueAny !== -1,
    foiDevolvidoPeloN2,
  }};
}}
// bugsMes/bugMetrics ficam mutaveis (let) porque a aba Historico pode filtrar por cliente e reatribui-los
// em renderHistoricoMes() — assim o clique nos cards (abrirModalBugMetrica) sempre reflete o filtro atual.
let bugsMes = RESOLVED_MONTH.filter(r => r.category === 'Bug' && (r.statusHistories||[]).length);
let bugMetrics = bugsMes.map(calcularCicloAtendimentoTecnico).filter(Boolean);
function avg(arr) {{ return arr.length ? arr.reduce((s,v)=>s+v,0) / arr.length : null; }}

// Meta = 10% de melhoria ao mes sobre a media dos ultimos 3 meses.
// Para metricas onde MENOR e melhor (tempo, quantidade de problema) a meta e a media * 0.9.
// Para metricas onde MAIOR e melhor (percentuais de qualidade/SLA) a meta e a media * 1.1 (limitado a 100%).
function metaMelhoria10(mediaBase, menorEhMelhor) {{
  if (mediaBase === null || mediaBase === undefined) return null;
  const meta = menorEhMelhor ? mediaBase * 0.9 : Math.min(100, mediaBase * 1.1);
  return meta;
}}
function bateMeta(atual, meta, menorEhMelhor) {{
  if (atual === null || meta === null) return null;
  return menorEhMelhor ? atual <= meta : atual >= meta;
}}

// Detecta reabertura INDEVIDA (integracao com o Azure reabrindo o chamado logo apos ele ja ter sido
// marcado Resolvido/Fechado, sem uma pessoa envolvida) — diferente de uma reabertura legitima feita
// por cliente/agente. So' e possivel verificar quando o historico de status esta disponivel (mes
// corrente); nos demais meses nao ha como confirmar, entao o chamado e tratado como reabertura
// legitima por padrao (conta normalmente no SLA), a favor de nao penalizar avaliacoes antigas por engano.
// Heuristica: reaberto em menos de 60 minutos apos a transicao anterior ter sido Resolvido/Fechado —
// tempo curto demais para ser uma acao manual de cliente/agente.
function reaberturaIndevidaAzure(r) {{
  // Flag calculada no robo com o historico COMPLETO de status (resolucao.py), valida em todos os meses. O chamado NAO e' mais
  // descartado dos indicadores: ele conta na data da 1a resolucao (a reabertura do Azure nao muda essa data). A flag so' tira
  // a reabertura do indicador de 'reabertos'.
  if (r.reaberturaIndevida !== undefined) return !!r.reaberturaIndevida;
  if (!r.reopenedIn || !(r.statusHistories || []).length) return false;
  const hist = r.statusHistories.map(h => ({{ ...h, _d: parseDt(h.changedDate) }})).sort((a,b) => a._d - b._d);
  const reopenDt = parseDt(r.reopenedIn);
  let idxReopen = -1;
  for (let i = 0; i < hist.length; i++) {{
    if (hist[i]._d && Math.abs(hist[i]._d - reopenDt) < 5000) {{ idxReopen = i; break; }}
  }}
  if (idxReopen <= 0) return false;
  const anterior = hist[idxReopen - 1];
  if (anterior.status !== 'Resolvido' && anterior.status !== 'Fechado') return false;
  return (reopenDt - anterior._d) / 60000 < 60;
}}
function foiReaberto(r) {{ return !!r.reopenedIn && !reaberturaIndevidaAzure(r); }}

// Media dos ultimos 3 meses (usada como referencia em varios cards) — so' cobre campos
// disponiveis em todos os meses (statusHistories so' fica no mes corrente, entao metricas
// de ciclo de vida do Bug nao entram aqui).
function statsForMonth(items) {{
  // Desconsidera em TODOS os indicadores (nao so no SLA) os chamados reabertos INDEVIDAMENTE pela
  // integracao do Azure (reaberto em menos de 60min apos ja estar Resolvido/Fechado, sem acao
  // humana) — reaberturas legitimas (cliente/agente) continuam contando normalmente.
  const validos = items;
  const total = validos.length;
  const primeira = validos.filter(isPrimeiraResposta).length;
  const pctPrimeira = total ? Math.round(primeira / total * 100) : 0;
  const comSla = validos.filter(r => entraSla(r));
  const noPrazo = comSla.filter(r => slaNoPrazo(r)).length;
  const pctSla = comSla.length ? Math.round(noPrazo / comSla.length * 100) : 0;
  const chats = validos.filter(r => r.origin === 24).length;
  const mttrH = avg(validos.filter(r => r.createdDate && r.resolvedIn).map(r => (parseDt(r.resolvedIn) - parseDt(r.createdDate)) / 3600000));
  return {{ total, pctPrimeira, pctSla, chats, mttrH }};
}}
const statsPorMes3 = ULTIMOS_3_KEYS.map(k => ({{ key: k, ...statsForMonth(RESOLVED_MONTHS[k]) }}));
const media3Meses = {{
  total: Math.round(avg(statsPorMes3.map(s => s.total))),
  pctPrimeira: Math.round(avg(statsPorMes3.map(s => s.pctPrimeira))),
  pctSla: Math.round(avg(statsPorMes3.map(s => s.pctSla))),
  chats: Math.round(avg(statsPorMes3.map(s => s.chats))),
  mttrH: avg(statsPorMes3.filter(s => s.mttrH !== null).map(s => s.mttrH)),
}};
const comparativoMttr = statsPorMes3.map(s => `${{MONTH_LABELS[s.key].split('/')[0].slice(0,3)}}: ${{s.mttrH !== null ? fmtH(s.mttrH) : '-'}}`).join(' · ');

function bugMetricsFor(urgency) {{
  const subset = urgency ? bugMetrics.filter(b => b.urgency === urgency) : bugMetrics;
  const comRepasse = subset.filter(b => b.tempoRepasseN1H !== null).map(b => b.tempoRepasseN1H);
  const comAberturaTask = subset.filter(b => b.tempoAberturaTaskH !== null).map(b => b.tempoAberturaTaskH);
  const comDevops = subset.filter(b => b.devopsH !== null).map(b => b.devopsH);
  return {{
    total: subset.length,
    comRepasse, comAberturaTask, comDevops,
    mediaRepasseN1: avg(comRepasse),
    mediaAberturaTask: avg(comAberturaTask),
    mediaDevops: avg(comDevops),
  }};
}}
const bugMetricsMedia = bugMetricsFor('Média');
const bugMetricsAlta = bugMetricsFor('Alta');

// ============================================================
// N1/N2 — configuracao dos tecnicos de nivel 2 (o restante do time e considerado N1).
// Edite esta lista com os nomes exatos (iguais ao Movidesk) dos tecnicos N2.
// ============================================================
const N2_TECNICOS = ['Alife Caetano dos Santos', 'Vinicius Campestrini', 'Vitor Hugo Siegel da Silva', 'Gabriel Schmitt Müller', 'Monique A. Zeferino', 'Anderson Gustavo Fischer'];
function tierDoTecnico(tecnico) {{ return N2_TECNICOS.indexOf(tecnico) !== -1 ? 'N2' : 'N1'; }}

// ============================================================
// Apuracao mensal de Metas por nivel (One-on-One) — modelo oficial: Tecnica 70% + Comportamental
// 20% + Visao do Gestor 10%, elegibilidade minima de 50%. Reproduz a planilha
// "Modelo_Metas_Reajuste_Suporte" (abas "Metas Mensais N1/N2/N3"), SEM a parte salarial/step —
// so a apuracao e a nota. Os dados sao lancados aqui (clique na celula do mes) e ficam salvos no
// localStorage deste navegador (nao ha backend — nao sincroniza entre maquinas/pessoas).
// ============================================================
// "nome" precisa bater EXATAMENTE com o ownerName real do Movidesk (o mesmo usado em
// RESOLVED_MONTHS/TICKETS) — e' a chave usada tanto pro lancamento manual quanto pro calculo
// automatico de indicadores (ver META_AUTO_INDICADORES). Nomes corrigidos em 2026-08-24 apos
// confirmar contra os 8 meses reais de producao (varios estavam com variacoes/truncamentos que
// faziam o calculo automatico ficar silenciosamente vazio pra essas pessoas).
const ROSTER_METAS = [
  {{ nome: 'Alexander G. Junior', nivel: 'N1' }},
  {{ nome: 'Bruna Rocha', nivel: 'N1' }},
  {{ nome: 'Guilherme Paredes', nivel: 'N1' }},
  {{ nome: 'Guilherme Meyer', nivel: 'N1' }},
  {{ nome: 'Maria Paula', nivel: 'N1' }},
  {{ nome: 'João Victor Matoso', nivel: 'N1' }},
  {{ nome: 'Laura A. Machado', nivel: 'N1' }},
  {{ nome: 'Vitor Andrade', nivel: 'N1' }},
  {{ nome: 'Alife Caetano dos Santos', nivel: 'N2' }},
  {{ nome: 'Gabriel Schmitt Müller', nivel: 'N2' }},
  {{ nome: 'Vinicius Campestrini', nivel: 'N2' }},
  {{ nome: 'Monique A. Zeferino', nivel: 'N2' }},
  {{ nome: 'Vitor Hugo Siegel da Silva', nivel: 'N3' }},
];
function nivelDoColaboradorMetas(nome) {{
  const r = ROSTER_METAS.find(c => c.nome === nome);
  return r ? r.nivel : 'N1';
}}

const METAS_TECNICAS_N1 = [
  // Definicao de metas atualizada em 2026-10-19 (lista do usuario). "SLA de resposta (Em atendimento)" NAO
  // entra: ja foi confirmado em 2026-08-24 que nao existe como indicador separado (a meta real e' a de
  // resolvidos na primeira resposta). "Atendimento de X% das telas" saiu da definicao atual.
  'SLA de chamados por urgência',
  'Resolvidos na primeira resposta',
  'Assertividade de análise (não devolvido pelo N2)',
  'Pesquisa de satisfação',
  'Reabertura de chamados',
];
const METAS_TECNICAS_N2 = [
  'Tempo para assumir chamado (fila N2, em nome de um N1)',
  'Tempo de atendimento depois que assumiu',
  'Tempo de abertura de task',
];
const METAS_TECNICAS_N3 = METAS_TECNICAS_N1.concat(['Meta de cadastro de FAQs', 'Metas de proatividade de chamados']);
const METAS_TECNICAS_POR_NIVEL = {{ N1: METAS_TECNICAS_N1, N2: METAS_TECNICAS_N2, N3: METAS_TECNICAS_N3 }};
const METAS_COMPORTAMENTAIS = ['Comprometimento', 'Senso de urgência', 'Feedback positivo de cliente', 'Proatividade', 'Relacionamento com o time'];
const METAS_GESTOR = 'Visão do Gestor';
const METAS_PESO_TECNICA = 0.7;
const METAS_PESO_COMPORTAMENTAL = 0.2;
const METAS_PESO_GESTOR = 0.1;
const METAS_ELEGIBILIDADE_MIN = 0.5;

function indicadoresDoNivel(nivel) {{
  return METAS_TECNICAS_POR_NIVEL[nivel].map(nome => ({{nome, tipo: 'Técnica'}}))
    .concat(METAS_COMPORTAMENTAIS.map(nome => ({{nome, tipo: 'Comportamental'}})))
    .concat([{{nome: METAS_GESTOR, tipo: 'Gestor'}}]);
}}

// Ultimos N meses corridos (calendario real, nao "Mes 1..12" fixo da planilha) — {{key:'2026-08', label:'ago/26'}}.
// Texto da meta de cada indicador (coluna "Meta" da grade do One-on-One).
const META_TEXTOS = {{
  'SLA de chamados por urgência': '≥ 95% no prazo (todas as urgências)',
  'Resolvidos na primeira resposta': '≥ 50% (sem Melhoria, Bug e Serviços)',
  'Assertividade de análise (não devolvido pelo N2)': '10% melhor que a média do time',
  'Pesquisa de satisfação': '≥ 95% de respostas positivas',
  'Reabertura de chamados': '≤ 5% de chamados reabertos',
  'Metas de proatividade de chamados': '≥ 10% de chamados de monitoramento',
  'Tempo para assumir chamado (fila N2, em nome de um N1)': '10% melhor que a média do time N2',
  'Tempo de atendimento depois que assumiu': '10% melhor que a média do time N2',
  'Tempo de abertura de task': '10% melhor que a média do time N2',
}};
const METAS_MES_NOMES = ['jan','fev','mar','abr','mai','jun','jul','ago','set','out','nov','dez'];
function ultimosMesesMetas(n) {{
  const hoje = new Date();
  const out = [];
  for (let i = n - 1; i >= 0; i--) {{
    const d = new Date(hoje.getFullYear(), hoje.getMonth() - i, 1);
    const key = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0');
    out.push({{key, label: METAS_MES_NOMES[d.getMonth()] + '/' + String(d.getFullYear()).slice(2)}});
  }}
  return out;
}}
const METAS_MESES_12 = ultimosMesesMetas(12);

// Armazenamento local (sem backend): chave "colaborador|indicador" -> mes (AAAA-MM) -> {{v: 0.95, j: "texto"}}
const METAS_STORE_KEY = 'metasApuracaoV1';
function metasStoreLoad() {{
  try {{ return JSON.parse(localStorage.getItem(METAS_STORE_KEY) || '{{}}'); }} catch(e) {{ return {{}}; }}
}}
function metasStoreSave(store) {{ localStorage.setItem(METAS_STORE_KEY, JSON.stringify(store)); }}
function metaChave(colaborador, indicador) {{ return colaborador + '|' + indicador; }}

// Indicadores tecnicos calculados automaticamente a partir dos chamados do Movidesk, em vez de
// lancamento manual na Apuracao de Metas — decisao do usuario (2026-08-24): so' os indicadores que
// ja tem dado confiavel no pipeline viram automaticos; os demais (Azure DevOps, FAQs, etc.) seguem
// manuais por falta de fonte de dados. "alvoPct" e' a meta oficial usada pra converter o % bruto
// numa nota de atingimento (v=1.0 significa meta batida), na mesma escala 0-1+ do lancamento manual.
const META_AUTO_INDICADORES = {{
  // Meta revisada de 95% pra 50% a pedido do usuario (2026-08-24) — nao existe indicador separado de
  // "SLA de resposta", essa e' a meta real de primeira resposta.
  // Meta 50%, desconsiderando Melhoria, Bug e Serviços (definicao 2026-10-19).
  'Resolvidos na primeira resposta': {{ tipo: 'pct', alvoPct: 50, filtroDenominador: r => ['Melhoria', 'Bug', 'Serviços'].indexOf(r.category) === -1, filtro: isPrimeiraResposta, rotulo: 'de primeira resposta (sem Melhoria/Bug/Servicos)' }},
  // Pesquisa de satisfacao (Movidesk): % de respostas positivas entre os chamados do colaborador no mes. Meta 95%.
  'Pesquisa de satisfação': {{ tipo: 'pesquisa', alvoPct: 95 }},
  // Reabertura: % de chamados fechados no mes que foram reabertos (sem as reaberturas indevidas do Azure,
  // que ja saem de RESOLVED_MONTHS). Meta: no maximo 5% — quanto MENOR, melhor.
  'Reabertura de chamados': {{ tipo: 'reabertura', alvoPct: 5 }},

  // Proatividade (N3): chamados nas categorias "Monitoramento Proatívo"/"Monitoramento Shopee" (ambas
  // comecam com "Monitoramento") sobre o total resolvido no mes pelo colaborador. Meta 10% confirmada
  // com o usuario 2026-08-24.
  'Metas de proatividade de chamados': {{ tipo: 'pct', alvoPct: 10, filtro: r => (r.category || '').indexOf('Monitoramento') === 0, rotulo: 'de chamados de monitoramento (proatividade)' }},
  // SLA por urgencia — meta 95%, considerando TODAS as urgencias (confirmado 2026-08-24). Denominador
  // e' so' os chamados com SLA definido (mesmo criterio do resto do painel), nao o total de chamados.
  'SLA de chamados por urgência': {{
    tipo: 'pct', alvoPct: 95, rotulo: 'de SLA no prazo (todas urgencias)',
    filtroDenominador: r => entraSla(r),
    filtro: r => slaNoPrazo(r),
  }},
  // Indicadores de tempo do N2 — so' calculaveis pro MES CORRENTE (statusHistories/ownerHistories so'
  // sao mantidos pro mes atual, nao ha como calcular retroativo). Sem historico de meses anteriores
  // pra usar de baseline individual do proprio colaborador, a meta e' "10% melhor que a MEDIA DO TIME
  // N2 no mesmo mes" (ver mediaTimeN2ParaCampo) — decisao registrada aqui pra ficar clara caso o
  // criterio precise mudar depois.
  'Tempo para assumir chamado (fila N2, em nome de um N1)': {{ tipo: 'tempo', campo: 'tempoAssumirN2H' }},
  'Tempo de atendimento depois que assumiu': {{ tipo: 'tempo', campo: 'tempoAtendimentoAposAssumirH' }},
  'Tempo de abertura de task': {{ tipo: 'tempo', campo: 'tempoAberturaTaskH' }},
  // Assertividade de analise (N1): % de chamados de Bug mandados pro N2 que NAO voltaram pro N1 sem
  // virar task de dev (ver foiDevolvidoPeloN2 em calcularCicloAtendimentoTecnico). So' calculavel no
  // MES CORRENTE (statusHistories). Sem meta fixa combinada com o usuario pra esse indicador — usa a
  // mesma convencao dos indicadores de tempo do N2 (10% melhor que a media do time), so' que aqui
  // "melhor" e' MAIOR (mais analises corretas), nao menor. Ajustar facilmente se o usuario der um
  // numero fixo depois.
  'Assertividade de análise (não devolvido pelo N2)': {{ tipo: 'assertividade' }},
}};
// Converte a chave "AAAA-MM" da grade de Apuracao de Metas (calendario fixo, definida em
// ultimosMesesMetas) pro offset "0".."N" usado em RESOLVED_MONTHS (0 = mes corrente) — sao dois
// esquemas de chave diferentes pro mesmo conceito de mes, cada um adequado ao seu consumidor.
function offsetResolvedMonthsDeMesKey(mesKeyAnoMes) {{
  const [ano, mes] = mesKeyAnoMes.split('-').map(Number);
  const hoje = new Date();
  return String((hoje.getFullYear() - ano) * 12 + (hoje.getMonth() + 1 - mes));
}}
// Media do TIME N2 inteiro (todo mundo com nivel N2 no ROSTER_METAS) pra um campo de tempo, no mes
// corrente — usada como baseline dos indicadores de tempo do N2 (ver comentario em META_AUTO_INDICADORES).
function mediaTimeN2ParaCampo(campo, offset) {{
  offset = offset || '0';
  const nomesN2 = ROSTER_METAS.filter(c => c.nivel === 'N2').map(c => c.nome);
  const medias = nomesN2.map(nome => {{
    const items = (RESOLVED_MONTHS[offset] || []).filter(r => r.ownerName === nome && CATEGORIAS_TECNICAS_N2.indexOf(r.category) !== -1);
    const ciclos = items.map(calcularCicloAtendimentoTecnico).filter(Boolean);
    return avg(ciclos.map(c => c[campo]).filter(v => v !== null && v !== undefined));
  }}).filter(v => v !== null);
  return avg(medias);
}}
// % medio (time N1+N3, quem manda Bug pro N2) de analises NAO devolvidas pelo N2 no mes — baseline dos
// indicadores de assertividade (ver comentario em META_AUTO_INDICADORES).
function mediaAssertividadeAnaliseN1(offset) {{
  offset = offset || '0';
  const nomes = ROSTER_METAS.filter(c => c.nivel === 'N1' || c.nivel === 'N3').map(c => c.nome);
  const pcts = nomes.map(nome => {{
    const items = (RESOLVED_MONTHS[offset] || []).filter(r => r.ownerName === nome && r.category === 'Bug');
    const ciclos = items.map(calcularCicloAtendimentoTecnico).filter(c => c && c.foiDevolvidoPeloN2 !== null);
    if (!ciclos.length) return null;
    return ciclos.filter(c => !c.foiDevolvidoPeloN2).length / ciclos.length;
  }}).filter(v => v !== null);
  return avg(pcts);
}}
// Atingimento maximo de um indicador no mes (modelo de metas: 0 a 120%).
const META_V_MAX = 1.2;
function calcularMetaAutomatica(colaborador, indicador, mesKey) {{
  const cfg = META_AUTO_INDICADORES[indicador];
  if (!cfg) return undefined; // undefined = "nao e' automatico", diferente de null ("automatico mas sem dado")
  const offset = offsetResolvedMonthsDeMesKey(mesKey);
  if (!(offset in MONTH_LABELS)) return null; // mes futuro ou fora da janela de dados disponivel
  const doColab = () => (RESOLVED_MONTHS[offset] || []).filter(r => r.ownerName === colaborador);
  if (cfg.tipo === 'assertividade') {{
    // statusHistories dos chamados que passaram pelo N2 agora tambem existe nos meses anteriores.
    const items = doColab().filter(r => r.category === 'Bug');
    const ciclos = items.map(calcularCicloAtendimentoTecnico).filter(c => c && c.foiDevolvidoPeloN2 !== null);
    if (!ciclos.length) return null;
    const naoDevolvidos = ciclos.filter(c => !c.foiDevolvidoPeloN2).length;
    const pct = naoDevolvidos / ciclos.length;
    const mediaTime = mediaAssertividadeAnaliseN1(offset);
    const meta = mediaTime !== null ? Math.min(1, mediaTime * 1.1) : 1;
    const v = Math.min(META_V_MAX, meta > 0 ? pct / meta : 1);
    return {{ v, txt: Math.round(pct*100) + '%', j: `Automatico: ${{naoDevolvidos}}/${{ciclos.length}} analises de Bug nao devolvidas pelo N2 neste mes (${{Math.round(pct*100)}}%) — meta: 10% melhor que a media do time = ${{Math.round(meta*100)}}%`, automatico: true }};
  }}
  if (cfg.tipo === 'tempo') {{
    const items = doColab().filter(r => CATEGORIAS_TECNICAS_N2.indexOf(r.category) !== -1);
    const ciclos = items.map(calcularCicloAtendimentoTecnico).filter(Boolean);
    const valores = ciclos.map(c => c[cfg.campo]).filter(v => v !== null && v !== undefined);
    if (!valores.length) return null;
    const valorMedio = avg(valores);
    const mediaTime = mediaTimeN2ParaCampo(cfg.campo, offset);
    if (mediaTime === null || mediaTime <= 0) return null;
    const meta = mediaTime * 0.9;
    const v = Math.min(META_V_MAX, valorMedio > 0 ? meta / valorMedio : 1);
    return {{ v, txt: fmtH(valorMedio), j: `Automatico: media de ${{fmtH(valorMedio)}} neste mes (meta: 10% melhor que a media do time N2 = ${{fmtH(meta)}})`, automatico: true }};
  }}
  if (cfg.tipo === 'pesquisa') {{
    const pq = pesquisaDoRecorte(doColab());
    if (!pq.n) return null;
    const v = Math.min(META_V_MAX, (pq.pct / 100) / (cfg.alvoPct / 100));
    return {{ v, txt: Math.round(pq.pct) + '%', j: `Automatico: ${{pq.positivas}} de ${{pq.n}} respostas positivas na pesquisa de satisfacao (${{Math.round(pq.pct)}}%) — meta ${{cfg.alvoPct}}%`, automatico: true }};
  }}
  if (cfg.tipo === 'reabertura') {{
    const todos = doColab();
    if (!todos.length) return null;
    const reabertos = todos.filter(r => foiReaberto(r)).length;
    const pct = reabertos / todos.length * 100;
    const v = pct <= cfg.alvoPct ? 1 : cfg.alvoPct / pct;
    return {{ v, txt: pct.toFixed(1).replace('.', ',') + '%', j: `Automatico: ${{reabertos}} de ${{todos.length}} chamados resolvidos foram reabertos (${{pct.toFixed(1).replace('.', ',')}}%) — meta: no maximo ${{cfg.alvoPct}}%`, automatico: true }};
  }}
  if (cfg.apenasMesAtual && offset !== '0') return null; // depende de statusHistories, so' existe no mes corrente
  const todos = doColab();
  const items = cfg.filtroDenominador ? todos.filter(cfg.filtroDenominador) : todos;
  if (!items.length) return null;
  const pct = items.filter(cfg.filtro).length / items.length;
  const v = Math.min(META_V_MAX, pct / (cfg.alvoPct / 100));
  return {{ v, txt: Math.round(pct*100) + '%', j: `Automatico: ${{Math.round(pct*100)}}% ${{cfg.rotulo}} neste mes (meta ${{cfg.alvoPct}}%)`, automatico: true }};
}}
function getMetaEntry(colaborador, indicador, mesKey) {{
  const auto = calcularMetaAutomatica(colaborador, indicador, mesKey);
  if (auto !== undefined) return auto;
  const store = metasStoreLoad();
  const linha = store[metaChave(colaborador, indicador)];
  return (linha && linha[mesKey]) ? linha[mesKey] : null;
}}
function setMetaEntry(colaborador, indicador, mesKey, valor, justificativa) {{
  const store = metasStoreLoad();
  const k = metaChave(colaborador, indicador);
  if (!store[k]) store[k] = {{}};
  if (valor === null) {{
    delete store[k][mesKey];
  }} else {{
    store[k][mesKey] = {{v: valor, j: justificativa || ''}};
  }}
  metasStoreSave(store);
}}

// Meses preenchidos + media dos ultimos N meses preenchidos (mais recentes primeiro) — mesma logica
// da planilha (OFFSET com os ultimos 3/6 meses com dado, nao necessariamente os ultimos 3/6 do
// calendario, caso algum mes fique em branco).
function metaSerie(colaborador, indicador) {{
  return METAS_MESES_12.map(m => ({{...m, entry: getMetaEntry(colaborador, indicador, m.key)}}));
}}
function metaMediaUltimosN(serie, n) {{
  const preenchidos = serie.filter(s => s.entry !== null);
  if (!preenchidos.length) return null;
  const usados = preenchidos.slice(Math.max(0, preenchidos.length - n));
  return avg(usados.map(s => s.entry.v));
}}

// Nota tecnica/comportamental/final de UM colaborador, num horizonte (3 ou 6 meses).
function calcularNotaColaborador(colaborador, horizonteN) {{
  const nivel = nivelDoColaboradorMetas(colaborador);
  const tecnicas = METAS_TECNICAS_POR_NIVEL[nivel];
  const mediaTecnicas = tecnicas.map(ind => metaMediaUltimosN(metaSerie(colaborador, ind), horizonteN));
  const mediaComport = METAS_COMPORTAMENTAIS.map(ind => metaMediaUltimosN(metaSerie(colaborador, ind), horizonteN));
  const mediaGestor = metaMediaUltimosN(metaSerie(colaborador, METAS_GESTOR), horizonteN);
  const notaTecnica = avg(mediaTecnicas.filter(v => v !== null));
  const notaComport = avg(mediaComport.filter(v => v !== null));
  const notaGestor = mediaGestor;
  let notaFinal = null;
  if (notaTecnica !== null && notaComport !== null && notaGestor !== null) {{
    notaFinal = notaTecnica * METAS_PESO_TECNICA + notaComport * METAS_PESO_COMPORTAMENTAL + notaGestor * METAS_PESO_GESTOR;
  }}
  const elegivel = notaFinal !== null ? notaFinal >= METAS_ELEGIBILIDADE_MIN : null;
  return {{ nivel, notaTecnica, notaComport, notaGestor, notaFinal, elegivel }};
}}

function metaCellCls(v) {{
  if (v === null) return '';
  if (v >= 1) return 'meta-ok';
  if (v >= METAS_ELEGIBILIDADE_MIN) return 'meta-warn';
  return 'meta-danger';
}}

function abrirEditorMeta(colaborador, indicador, mesKey, mesLabel) {{
  const atual = getMetaEntry(colaborador, indicador, mesKey);
  const overlay = document.createElement('div');
  overlay.className = 'meta-editor-overlay';
  overlay.innerHTML = `
    <div class="meta-editor-box">
      <h4>${{esc(indicador)}}</h4>
      <div class="meta-editor-sub">${{esc(colaborador)}} · ${{esc(mesLabel)}}</div>
      <label>% de atingimento (0 a 120)</label>
      <input type="number" id="metaEditorValor" min="0" max="120" step="5" value="${{atual ? Math.round(atual.v*100) : ''}}" placeholder="Ex.: 95" />
      <label>Justificativa (opcional, mas recomendado)</label>
      <textarea id="metaEditorJust" placeholder="Explique o numero lancado — o que aconteceu no mes, evidencias, etc.">${{atual ? esc(atual.j || '') : ''}}</textarea>
      <div class="meta-editor-actions">
        ${{atual ? '<button class="meta-btn-clear" id="metaEditorClear">Limpar</button>' : ''}}
        <button class="meta-btn-cancel" id="metaEditorCancel">Cancelar</button>
        <button class="meta-btn-save" id="metaEditorSave">Salvar</button>
      </div>
    </div>
  `;
  document.body.appendChild(overlay);
  const close = () => overlay.remove();
  overlay.addEventListener('click', e => {{ if (e.target === overlay) close(); }});
  overlay.querySelector('#metaEditorCancel').addEventListener('click', close);
  const clearBtn = overlay.querySelector('#metaEditorClear');
  if (clearBtn) clearBtn.addEventListener('click', () => {{ setMetaEntry(colaborador, indicador, mesKey, null); close(); if (window._onMetaSaved) window._onMetaSaved(); }});
  overlay.querySelector('#metaEditorSave').addEventListener('click', () => {{
    const raw = overlay.querySelector('#metaEditorValor').value;
    const just = overlay.querySelector('#metaEditorJust').value;
    if (raw === '') {{ setMetaEntry(colaborador, indicador, mesKey, null); close(); if (window._onMetaSaved) window._onMetaSaved(); return; }}
    const num = Math.max(0, Math.min(120, parseFloat(raw))) / 100;
    setMetaEntry(colaborador, indicador, mesKey, num, just);
    close();
    if (window._onMetaSaved) window._onMetaSaved();
  }});
  overlay.querySelector('#metaEditorValor').focus();
}}

function metasGridHtml(colaborador) {{
  const nivel = nivelDoColaboradorMetas(colaborador);
  const linhas = indicadoresDoNivel(nivel);
  const header = `<tr><th>Indicador</th><th>Meta</th><th>Tipo</th>${{METAS_MESES_12.map(m => `<th>${{esc(m.label)}}</th>`).join('')}}<th>Preench.</th><th>Media 3M</th><th>Media 6M</th></tr>`;
  const rows = linhas.map(({{nome, tipo}}) => {{
    const serie = metaSerie(colaborador, nome);
    const preenchidos = serie.filter(s => s.entry !== null).length;
    const m3 = metaMediaUltimosN(serie, 3);
    const m6 = metaMediaUltimosN(serie, 6);
    const automatico = !!META_AUTO_INDICADORES[nome];
    const cells = serie.map(s => {{
      const v = s.entry ? s.entry.v : null;
      const temJust = s.entry && s.entry.j;
      if (automatico) {{
        return `<td><span class="meta-cell meta-auto ${{metaCellCls(v)}}" title="${{temJust ? esc(s.entry.j) : 'Calculado automaticamente — sem chamados suficientes neste mes'}}">${{v === null ? '–' : Math.round(v*100)+'%'}}${{(s.entry && s.entry.txt) ? `<span style="display:block; font-size:10px; font-weight:400; opacity:.85;">${{esc(s.entry.txt)}}</span>` : ''}}</span></td>`;
      }}
      return `<td><span class="meta-cell ${{metaCellCls(v)}} ${{temJust ? 'meta-just' : ''}}" title="${{temJust ? esc(s.entry.j) : 'Clique para lancar'}}" onclick="abrirEditorMeta(${{jsStr(colaborador)}}, ${{jsStr(nome)}}, ${{jsStr(s.key)}}, ${{jsStr(s.label)}})">${{v === null ? '–' : Math.round(v*100)+'%'}}</span></td>`;
    }}).join('');
    const rowCls = tipo === 'Gestor' ? 'metas-row-gestor' : '';
    return `<tr class="${{rowCls}}">
      <td class="metas-indicador">${{esc(nome)}}${{automatico ? ' <span title="Calculado automaticamente a partir dos chamados do Movidesk, nao e lancado manualmente" style="font-size:10px;">🤖</span>' : ''}}</td>
      <td class="metas-tipo" style="font-size:11px; color:var(--text-dim);">${{esc(META_TEXTOS[nome] || (automatico ? '' : 'Lançamento manual'))}}</td>
      <td class="metas-tipo">${{tipo}}</td>
      ${{cells}}
      <td class="metas-resumo-cell">${{preenchidos}}/12</td>
      <td class="metas-resumo-cell">${{m3 !== null ? Math.round(m3*100)+'%' : '-'}}</td>
      <td class="metas-resumo-cell">${{m6 !== null ? Math.round(m6*100)+'%' : '-'}}</td>
    </tr>`;
  }}).join('');
  return `<table class="metas-table"><thead>${{header}}</thead><tbody>${{rows}}</tbody></table>`;
}}

const CATEGORIAS_TECNICAS_N2 = ['Bug', 'Melhoria', 'Serviços'];
// So' disponivel para o mes corrente (offset 0) — statusHistories nao e mantido nos meses anteriores.
function computeN2Metrics(tecnico, periodoKey) {{
  if (periodoKey !== '0') return null;
  const items = (RESOLVED_MONTHS['0'] || []).filter(r => r.ownerName === tecnico && CATEGORIAS_TECNICAS_N2.indexOf(r.category) !== -1);
  const ciclos = items.map(calcularCicloAtendimentoTecnico).filter(Boolean);
  const total = items.length;
  const comTask = ciclos.filter(c => c.passouPorTask).length;
  return {{
    total,
    pctTask: total ? Math.round(comTask / total * 100) : null,
    devopsMedio: avg(ciclos.filter(c => c.devopsH !== null).map(c => c.devopsH)),
    validacaoMedio: avg(ciclos.filter(c => c.tempoAberturaTaskH !== null).map(c => c.tempoAberturaTaskH)),
  }};
}}
// Indicador N1: tempo desde que o chamado foi aberto ate ser repassado pro status 'Em atendimento - N2'.
// Antes disso existir no Movidesk, esta metrica usava a entrada na fila de Bugs como proxy (aproximacao);
// agora usa o repasse real de status, criado especificamente pra marcar quando o N1 aciona o N2. So'
// disponivel para o mes corrente (statusHistories).
function computeN1Metrics(tecnico, periodoKey) {{
  if (periodoKey !== '0') return null;
  const items = (RESOLVED_MONTHS['0'] || []).filter(r => r.ownerName === tecnico && CATEGORIAS_TECNICAS_N2.indexOf(r.category) !== -1);
  const ciclos = items.map(calcularCicloAtendimentoTecnico).filter(Boolean);
  const total = items.length;
  const acionaramN2 = ciclos.filter(c => c.passouPorN2);
  return {{
    total,
    qtdAcionouN2: acionaramN2.length,
    tempoAteAcionarN2Medio: avg(acionaramN2.filter(c => c.tempoRepasseN1H !== null).map(c => c.tempoRepasseN1H)),
  }};
}}

// Media da equipe (N1 ou N2) no periodo selecionado — media simples entre os tecnicos do mesmo nivel.
function mediaEquipe(periodoKey, tier) {{
  const items = RESOLVED_MONTHS[periodoKey] || [];
  const tecnicos = Array.from(new Set(items.map(r => r.ownerName).filter(Boolean))).filter(t => tierDoTecnico(t) === tier);
  const porTecnico = tecnicos.map(t => {{
    const seus = tecItens(items, t);
    const ind = computeIndicadores(seus);
    const seusRes = tecBase(seus);
    const pctPrimeira = seusRes.length ? Math.round(seusRes.filter(isPrimeiraResposta).length / seusRes.length * 100) : null;
    return {{ ...ind, pctPrimeira }};
  }});
  return {{
    total: avg(porTecnico.map(i => i.total)),
    pctPrimeira: avg(porTecnico.filter(i => i.pctPrimeira !== null).map(i => i.pctPrimeira)),
    mttrH: avg(porTecnico.filter(i => i.mttrH !== null).map(i => i.mttrH)),
    pctSla: avg(porTecnico.filter(i => i.pctSla !== null).map(i => i.pctSla)),
    qtdTecnicos: tecnicos.length,
  }};
}}

// Evolucao mensal de UM tecnico desde jan/2026 — usa RESOLVED_MONTHS (todos os meses ja
// buscados/derivados, um por um a medida que o backfill historico completa), nao apenas os
// ultimos 3 (ver ULTIMOS_3_KEYS acima, que e' so' pra baseline de meta).
function oneOnOneEvolucaoHtml(tecnico) {{
  const keys = Object.keys(MONTH_LABELS).sort((a,b) => Number(a) - Number(b));
  const linhas = keys.map(k => {{
    const items = tecItens(RESOLVED_MONTHS[k] || [], tecnico);
    const ind = computeIndicadores(items);
    const itensRes = tecBase(items);
    const pctPrimeira = itensRes.length ? Math.round(itensRes.filter(isPrimeiraResposta).length / itensRes.length * 100) : null;
    return {{ key: k, label: MONTH_LABELS[k], ...ind, pctPrimeira }};
  }});
  if (!linhas.some(l => l.total > 0)) {{
    return '<div class="empty-msg">Sem chamados resolvidos pelo tecnico no periodo (historico ainda sendo completado, ou tecnico novo no time)</div>';
  }}
  const rows = linhas.slice().reverse().map(l => `<tr>
    <td>${{esc(l.label)}}</td>
    <td>${{l.total}}</td>
    <td>${{l.pctPrimeira !== null ? l.pctPrimeira+'%' : '-'}}</td>
    <td>${{l.pctSla !== null ? l.pctSla+'%' : '-'}}</td>
    <td>${{l.mttrH !== null ? fmtH(l.mttrH) : '-'}}</td>
  </tr>`).join('');
  return `<table><thead><tr><th>Mes</th><th>Resolvidos</th><th>1a resposta</th><th>SLA no prazo</th><th>MTTR</th></tr></thead><tbody>${{rows}}</tbody></table>`;
}}

// Media (baseline) dos ultimos 3 meses de um tecnico especifico — usada tanto no One-on-One
// quanto na Gamificacao para calcular a meta de 10% de melhoria.
function indicadoresTecnico3Meses(tecnico) {{
  const porMesRaw = ULTIMOS_3_KEYS.map(k => {{
    const items = tecItens(RESOLVED_MONTHS[k]||[], tecnico);
    const ind = computeIndicadores(items);
    const itensRes = tecBase(items);
    const pctPrimeira = itensRes.length ? Math.round(itensRes.filter(isPrimeiraResposta).length / itensRes.length * 100) : null;
    return {{ ...ind, pctPrimeira, label: MONTH_LABELS[k].split('/')[0].slice(0,3) }};
  }});
  const comparativoTotal = porMesRaw.map(i => `${{i.label}}: ${{i.total}}`).join(' · ');
  return {{
    total: avg(porMesRaw.map(i => i.total)),
    pctPrimeira: avg(porMesRaw.filter(i => i.pctPrimeira !== null).map(i => i.pctPrimeira)),
    mttrH: avg(porMesRaw.filter(i => i.mttrH !== null).map(i => i.mttrH)),
    pctSla: avg(porMesRaw.filter(i => i.pctSla !== null).map(i => i.pctSla)),
    comparativoTotal,
  }};
}}

const novos = apply('novos');
const emAtendimento = apply('emAtendimento');
const aguardandoCliente = apply('aguardandoCliente');
const venceEm1Hora = apply('venceEm1Hora');
const venceHoje = apply('venceHoje');
const slaVencidos = apply('slaVencidos');
const bouncing = apply('bouncing');
const priorizados = apply('priorizados');
const naoAtualizadosHoje = apply('naoAtualizadosHoje');
const contraturno = apply('contraturno');
const cargaParada = apply('cargaParada');
const reuniaoCliente = apply('reuniaoCliente');
const classificacaoIncorreta = apply('classificacaoIncorreta');
const chatsEmAtendimentoLive = apply('chatsEmAtendimento');
const chatsAguardandoLive = apply('chatsAguardando');

// Cor por faixa de volume: verde ate okAte, amarelo ate warnAte, vermelho acima disso.
function corPorFaixa(valor, okAte, warnAte) {{
  if (valor <= okAte) return 'ok';
  if (valor <= warnAte) return 'warn';
  return 'danger';
}}

const incidenteGeral = apply('incidenteGeral');
document.getElementById('kpiRow').innerHTML =
  kpiTile('neutral', novos.length, 'Novos (aguard. atend.)', 'novos') +
  kpiTile(incidenteGeral.length === 0 ? 'ok' : 'danger', incidenteGeral.length, 'Indisponibilidade', 'incidenteGeral', 'Novos/em atendimento com sistema inoperante, instabilidade ou travamento geral; ou pico de clientes (3+ em 60 min)') +
  kpiTile(corPorFaixa(venceEm1Hora.length, 0, 5), venceEm1Hora.length, 'Vencem em 1 hora', 'venceEm1Hora') +
  kpiTile(corPorFaixa(venceHoje.length, 5, 20), venceHoje.length, 'Vencem hoje', 'venceHoje') +
  kpiTile(corPorFaixa(bouncing.length, 0, 10), bouncing.length, 'Aging (&gt;2 dias)', 'bouncing');


// ===== Alerta de possivel incidente geral (faixa vermelha + som) =====
const INC_TESTE = /[?&]incteste=1/.test(location.search);   // ?incteste=1 mostra um alerta de teste
let _incCtx = null;
function incMudo() {{ try {{ return localStorage.getItem('incMudo') === '1'; }} catch (e) {{ return false; }} }}
function incAudio() {{
  try {{
    if (!_incCtx) {{ const C = window.AudioContext || window.webkitAudioContext; if (C) _incCtx = new C(); }}
    return _incCtx;
  }} catch (e) {{ return null; }}
}}
function incBeep(c) {{
  const t0 = c.currentTime + 0.05;
  [0, 0.45, 0.9, 1.6, 2.05, 2.5].forEach((d, i) => {{
    const o = c.createOscillator(), g = c.createGain();
    o.type = 'square'; o.frequency.value = (i % 3 === 1) ? 660 : 880;
    g.gain.setValueAtTime(0.0001, t0 + d);
    g.gain.exponentialRampToValueAtTime(0.28, t0 + d + 0.03);
    g.gain.exponentialRampToValueAtTime(0.0001, t0 + d + 0.38);
    o.connect(g); g.connect(c.destination); o.start(t0 + d); o.stop(t0 + d + 0.42);
  }});
}}
function incLidos() {{ try {{ return JSON.parse(localStorage.getItem('incAlertados') || '{{}}'); }} catch (e) {{ return {{}}; }} }}
function incChavesAtuais() {{
  const set = new Set(INC_PICO_PROTOCOLOS); incidenteGeral.forEach(t => set.add(t.protocol));
  return Array.from(set);
}}
function incDica(txt) {{ const d = document.getElementById('incSomDica'); if (d) d.textContent = txt; }}
function incAtivo() {{ return INC_TESTE || incidenteGeral.length > 0 || !!INC_P1 || !!INC_P2 || INC_PT.length > 0; }}
function incTentaSom(forcar) {{
  if (!incAtivo()) return;
  if (incMudo() && !forcar) {{ incDica('Som silenciado'); return; }}
  const lidos = incLidos(), agora = Date.now();
  Object.keys(lidos).forEach(k => {{ if (agora - lidos[k] > 6 * 3600000) delete lidos[k]; }});
  const novos = INC_TESTE ? ['teste'] : incChavesAtuais().filter(p => !lidos[p]);
  if (!novos.length && !forcar) {{ incDica(''); return; }}
  const c = incAudio();
  if (c && c.state === 'suspended') c.resume().catch(() => {{}});
  if (!c || c.state !== 'running') {{ incDica('Som bloqueado pelo navegador: clique uma vez na pagina para ativar'); return; }}
  incBeep(c); incDica('');
  if (!INC_TESTE) {{ novos.forEach(p => {{ lidos[p] = agora; }}); try {{ localStorage.setItem('incAlertados', JSON.stringify(lidos)); }} catch (e) {{}} }}
}}
function incDesbloqueia() {{ const c = incAudio(); if (c && c.state === 'suspended') c.resume().then(() => incTentaSom()).catch(() => {{}}); else incTentaSom(); }}
function incAlternaMudo() {{ try {{ localStorage.setItem('incMudo', incMudo() ? '0' : '1'); }} catch (e) {{}} renderAlertaIncidente(); }}
function renderAlertaIncidente() {{
  let el = document.getElementById('alertaIncidente');
  document.documentElement.classList.toggle('inc-on', incAtivo());
  if (!incAtivo()) {{ document.documentElement.style.setProperty('--inc-h', '0px'); if (el) el.remove(); return; }}
  const partes = [];
  if (INC_TESTE) partes.push('TESTE do alerta: nenhum incidente real foi detectado');
  if (INC_PICO_CLIENTES.size) partes.push(INC_PICO_CLIENTES.size + ' clientes diferentes abriram chamados de instabilidade/travamento na última hora');
  INC_PT.forEach(p => partes.push(p.clientes.size + ' clientes diferentes com erro de ' + p.nome + ' na última hora'));
  const r1 = incidenteGeral.filter(t => t._incR1);
  if (r1.length) partes.push(r1.length + ' chamado(s) novo(s)/em atendimento citam sistema inoperante ou instabilidade');
  const html = '<span class="inc-tit">&#9888; ATENÇÃO: Possível instabilidade geral</span>'
    + '<span class="inc-det">' + partes.join(' &middot; ') + '<br><small id="incSomDica"></small></span>'
    + (incidenteGeral.length ? '<button type="button" onclick="openModal(\'incidenteGeral\')">Ver chamados (' + incidenteGeral.length + ')</button>' : '')
    + '<button type="button" onclick="incAlternaMudo()">' + (incMudo() ? 'Ativar som' : 'Silenciar som') + '</button>'
    + '<button type="button" onclick="incTentaSom(true)">Testar som</button>';
  if (!el) {{
    el = document.createElement('div'); el.id = 'alertaIncidente'; el.setAttribute('role', 'alert');
    const h = document.querySelector('.dashboard-root > .header') || document.querySelector('.header');
    if (h && h.parentNode) h.parentNode.insertBefore(el, h.nextSibling); else document.body.insertBefore(el, document.body.firstChild);
  }}
  el.innerHTML = html;
  document.documentElement.style.setProperty('--inc-h', (el.offsetHeight + 10) + 'px');   // altura que a faixa toma (o modo TV desconta)
}}
// Card "TMS Admin": so' os indicadores dos clientes da lista (aparece quando ha ao menos um cliente configurado).
function renderPainelTms() {{
  const el = document.getElementById('painelTms'); if (!el) return;
  if (!TMS.set.size) {{ el.style.display = 'none'; return; }}
  const ab = TICKETS_TODOS.filter(t => TMS.eh(t.clientOrg));
  const hojeRes = RESOLVED_TODAY_TODOS.filter(r => TMS.eh(r.clientOrg));
  const mesRes = (RESOLVED_MONTHS_RAW['0'] || []).filter(r => isSuporte(r) && TMS.eh(r.clientOrg));
  const novos = ab.filter(t => t.status === 'Novo').length;
  const emAt = ab.filter(t => /^Em atendimento/.test(t.status || '')).length;
  const aguard = ab.filter(t => t.status === 'Aguardando Cliente').length;
  const atras = ab.filter(t => t.slaSolutionDate && parseDt(t.slaSolutionDate) < NOW).length;
  const venceHoje = ab.filter(t => t.slaSolutionDate && parseDt(t.slaSolutionDate) >= NOW && brasiliaDateStr(parseDt(t.slaSolutionDate)) === TODAY_STR).length;
  const st = statsForMonth(mesRes), sla = slaDoRecorte(mesRes), tt = mttrDoRecorte(mesRes);
  const por = {{}};
  ab.forEach(t => {{ const n = t.clientOrg || 'Sem cliente'; por[n] = por[n] || {{ ab: 0, res: 0 }}; por[n].ab++; }});
  mesRes.forEach(r => {{ const n = r.clientOrg || 'Sem cliente'; por[n] = por[n] || {{ ab: 0, res: 0 }}; por[n].res++; }});
  const linhasCli = Object.keys(por).sort((a, b) => (por[b].ab + por[b].res) - (por[a].ab + por[a].res)).map(n =>
    `<tr><td>${{esc(n)}}</td><td style="text-align:center;">${{por[n].ab}}</td><td style="text-align:center;">${{por[n].res}}</td></tr>`).join('');
  const onde = [TMS.abertosOn ? 'Ao Vivo' : '', TMS.histOn ? 'Histórico, Clientes, One-on-One, Gamificação e Reunião Mensal' : ''].filter(Boolean).join(' e ');
  el.style.display = '';
  el.innerHTML = `<h2>🏢 TMS Admin <span style="font-weight:400; font-size:12px; color:var(--text3);">— ${{TMS.set.size}} cliente(s) tratados à parte</span></h2>
    <div class="panel-sub">Indicadores só dos clientes TMS Admin. ${{onde ? 'Eles não entram nos demais números de: ' + esc(onde) + '.' : 'Hoje eles continuam entrando nos demais números do painel.'}}</div>
    <div class="kpi-row" style="grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); margin-top:8px;">
      ${{kpiTileStatic('', ab.length, 'Abertos agora', `${{novos}} novos · ${{emAt}} em atendimento · ${{aguard}} aguardando cliente`, {{ t: 'TMS Admin — abertos agora', i: ab }})}}
      ${{kpiTileStatic(atras ? 'danger' : 'ok', atras, 'Fora do prazo (SLA)', `${{venceHoje}} vencem hoje`, {{ t: 'TMS Admin — fora do prazo (SLA)', i: ab.filter(t => t.slaSolutionDate && parseDt(t.slaSolutionDate) < NOW) }})}}
      ${{kpiTileStatic('', hojeRes.length, 'Resolvidos hoje', '', {{ t: 'TMS Admin — resolvidos hoje', i: hojeRes }})}}
      ${{kpiTileStatic('', mesRes.length, 'Resolvidos no mês', `${{st.pctPrimeira}}% na 1ª resposta`, {{ t: 'TMS Admin — resolvidos no mês', i: mesRes }})}}
      ${{kpiTileStatic(sla.pct !== null && sla.pct < 70 ? 'danger' : 'ok', sla.pct !== null ? sla.pct + '%' : '–', 'SLA no prazo (mês)', sla.comSla ? `${{sla.noPrazo}} de ${{sla.comSla}} com SLA` : 'sem chamados com SLA', {{ t: 'TMS Admin — SLA do mês', i: mesRes.filter(entraSla) }})}}
      ${{kpiTileStatic('', tt.mttrH !== null ? fmtH(tt.mttrH) : '–', 'Tempo médio de atendimento', 'chamados resolvidos no mês', {{ t: 'TMS Admin — tempo médio de atendimento', i: mesRes.filter(r => r.createdDate && r.resolvedIn) }})}}
    </div>
    <table style="margin-top:12px;"><thead><tr><th>Cliente</th><th style="text-align:center;">Abertos agora</th><th style="text-align:center;">Resolvidos no mês</th></tr></thead><tbody>${{linhasCli || '<tr><td colspan="3" style="color:var(--text3);">Nenhum chamado destes clientes no período.</td></tr>'}}</tbody></table>`;
}}
renderPainelTms();
['click', 'keydown', 'touchstart'].forEach(ev => document.addEventListener(ev, incDesbloqueia, {{ passive: true }}));
renderAlertaIncidente();
incTentaSom();
setInterval(incTentaSom, 15000);

// Tempo medio de resolucao: priorizados vs nao-priorizados (chamados resolvidos no mes, time Suporte)
const resolvidosComTag = RESOLVED_MONTH_ALL.map(r => ({{
  ...r,
  _isPriorizado: (r.tags || []).some(tg => (tg||'').toLowerCase().indexOf('priorizado') !== -1),
}}));
const mttrPriorizados = avg(resolvidosComTag.filter(r => r._isPriorizado && r.createdDate && r.resolvedIn).map(r => (parseDt(r.resolvedIn) - parseDt(r.createdDate)) / 3600000));
const mttrNaoPriorizados = avg(resolvidosComTag.filter(r => !r._isPriorizado && r.createdDate && r.resolvedIn).map(r => (parseDt(r.resolvedIn) - parseDt(r.createdDate)) / 3600000));
const hintPriorizados = `Tempo medio de resolucao (mes) — priorizados: ${{mttrPriorizados !== null ? fmtH(mttrPriorizados) : '-'}} · nao priorizados: ${{mttrNaoPriorizados !== null ? fmtH(mttrNaoPriorizados) : '-'}}`;

// Mesma logica, mas pro criterio de "Chamados alto impacto" (Motivo de Priorizacao != Whatsapp) —
// so' calculavel pro mes corrente, ja que motivoPriorizacao so' e' buscado pros resolvidos do mes
// corrente (ver comentario em clean_month_record).
const resolvidosComMotivo = RESOLVED_MONTH_ALL.map(r => ({{
  ...r,
  _altoImpacto: !!r.motivoPriorizacao && r.motivoPriorizacao.split('; ').some(m => m !== 'Whatsapp'),
}}));
const mttrAltoImpacto = avg(resolvidosComMotivo.filter(r => r._altoImpacto && r.createdDate && r.resolvedIn).map(r => (parseDt(r.resolvedIn) - parseDt(r.createdDate)) / 3600000));
const mttrNaoAltoImpacto = avg(resolvidosComMotivo.filter(r => !r._altoImpacto && r.createdDate && r.resolvedIn).map(r => (parseDt(r.resolvedIn) - parseDt(r.createdDate)) / 3600000));
const hintAltoImpacto = `Tempo medio de resolucao (mes) — alto impacto: ${{mttrAltoImpacto !== null ? fmtH(mttrAltoImpacto) : '-'}} · demais: ${{mttrNaoAltoImpacto !== null ? fmtH(mttrNaoAltoImpacto) : '-'}}`;

document.getElementById('kpiRow2').innerHTML =
  kpiTile('neutral', priorizados.length, 'Priorizados (WhatsApp)', 'priorizados', hintPriorizados) +
  kpiTile('neutral', contraturno.length, 'Contraturno em atendimento', 'contraturno') +
  kpiTile(cargaParada.length === 0 ? 'ok' : 'danger', cargaParada.length, 'Alto impacto', 'cargaParada', hintAltoImpacto) +
  kpiTile(classificacaoIncorreta.length === 0 ? 'ok' : 'warn', classificacaoIncorreta.length, 'Possível classificação incorreta', 'classificacaoIncorreta') +
  kpiTile(reuniaoCliente.length === 0 ? 'ok' : 'warn', reuniaoCliente.length, 'Realizar reuniao com cliente', 'reuniaoCliente', 'Em atendimento com mais de 5 interacoes com o cliente e sem solucao — sem task e fora Shopee');

document.getElementById('gridChatsLive').innerHTML = (typeof renderEscalaAgora === 'function') ? renderEscalaAgora() : '';

const metaPctPrimeira = metaMelhoria10(media3Meses.pctPrimeira, false);
const metaPctSla = metaMelhoria10(media3Meses.pctSla, false);
document.getElementById('kpiRowHist').innerHTML =
  kpiTileHist('ok', resolvidosPrimeiraRespostaHoje, 'Resolvidos c/ 1a resposta (hoje)', 'primeiraRespostaHoje', `${{pctPrimeiraRespostaHoje}}% de ${{resolvidosHoje}} resolvidos hoje`) +
  kpiTileHist(bateMeta(pctPrimeiraRespostaMes, metaPctPrimeira, false) ? 'ok' : 'warn', resolvidosPrimeiraRespostaMes, 'Resolvidos c/ 1a resposta (mes)', 'primeiraRespostaMes', `${{pctPrimeiraRespostaMes}}% de ${{resolvidosMes}} resolvidos no mes · media 3m: ${{media3Meses.pctPrimeira}}% · meta (+10%/mes): ${{metaPctPrimeira !== null ? Math.round(metaPctPrimeira)+'%' : '-'}}`) +
  kpiTileHist(bateMeta(pctSlaNoPrazoGeral, metaPctSla, false) ? 'ok' : 'danger', `${{pctSlaNoPrazoGeral}}%`, 'SLA atendido no prazo (mes)', 'slaNoPrazoMes', `${{totalSlaNoPrazo}} de ${{totalComSla}} resolvidos com SLA definido · media 3m: ${{media3Meses.pctSla}}% · meta (+10%/mes): ${{metaPctSla !== null ? Math.round(metaPctSla)+'%' : '-'}} (clique p/ ver os fora do prazo)`) +
  kpiTileHist('neutral', chatsMes.length, 'Chats resolvidos (mes)', 'chatsMes', `${{pctChatsMes}}% do total resolvido no mes · ${{chatsHoje.length}} hoje · media 3m: ${{media3Meses.chats}}`);

// MTTR desconsidera chamados de categoria 'Melhoria' (que costumam ficar muito tempo em aberto e
// distorcem a media) — os demais filtros (Suporte, sem Cancelado, sem reabertura indevida do Azure)
// ja vem de RESOLVED_MONTH/RESOLVED_MONTHS na origem.
function mttrSemMelhoria(items) {{
  const comTempo = items.filter(r => r.category !== 'Melhoria' && r.createdDate && r.resolvedIn).map(r => (parseDt(r.resolvedIn) - parseDt(r.createdDate)) / 3600000);
  return avg(comTempo);
}}
// Tempo REAL de atendimento — desconta o tempo em status 'Aguardando Cliente' (esperando resposta
// do cliente, fora do controle do time), usando o tempo corrido (permanencyTimeFullTime) de cada
// trecho do statusHistories. So' calculavel pro MES CORRENTE (statusHistories nao e' mantido nos
// meses anteriores, mesma limitacao dos indicadores de tempo do N2) — pedido do usuario 2026-08-26.
function tempoRealAtendimentoH(r) {{
  if (!(r.statusHistories || []).length) return null;
  const segundos = r.statusHistories.filter(h => h.status !== 'Aguardando Cliente').reduce((s,h) => s + (h.permanencyTimeFullTime || 0), 0);
  return segundos / 3600;
}}
function tempoRealAtendimentoMedioH(items) {{
  const valores = items.filter(r => r.category !== 'Melhoria').map(tempoRealAtendimentoH).filter(v => v !== null);
  return avg(valores);
}}
const mttrMesAtual = mttrSemMelhoria(RESOLVED_MONTH);
const mttrPorMes3 = ULTIMOS_3_KEYS.map(k => ({{ key: k, label: MONTH_LABELS[k], mttrH: mttrSemMelhoria(RESOLVED_MONTHS[k]) }}));
const mttrMedia3Meses = avg(mttrPorMes3.filter(s => s.mttrH !== null).map(s => s.mttrH));
const comparativoMttrSemMelhoria = mttrPorMes3.map(s => `${{s.label.split('/')[0].slice(0,3)}}: ${{s.mttrH !== null ? fmtH(s.mttrH) : '-'}}`).join(' · ');
const metaMttr = metaMelhoria10(mttrMedia3Meses, true);
const mttrBateMeta = bateMeta(mttrMesAtual, metaMttr, true);
const tempoRealAtendimentoMesAtual = tempoRealAtendimentoMedioH(RESOLVED_MONTH);
document.getElementById('kpiRowHistMttr').innerHTML =
  kpiTileStatic(mttrBateMeta === null ? 'warn' : (mttrBateMeta ? 'ok' : 'danger'), mttrMesAtual !== null ? fmtH(mttrMesAtual) : '-', 'Tempo medio de atendimento (MTTR)', `mes corrente: ${{MONTH_LABELS['0']}} · exclui Melhoria · media 3m: ${{mttrMedia3Meses !== null ? fmtH(mttrMedia3Meses) : '-'}} · meta (10% menor que a media 3m): ${{metaMttr !== null ? fmtH(metaMttr) : '-'}} · ultimos 3 meses: ${{comparativoMttrSemMelhoria}}`, {{ t: 'Tempo médio de atendimento — mês corrente (sem Melhoria)', i: RESOLVED_MONTH.filter(r => r.category !== 'Melhoria') }}) +
  kpiTileStatic('neutral', tempoRealAtendimentoMesAtual !== null ? fmtH(tempoRealAtendimentoMesAtual) : '-', 'Tempo real de atendimento', `mes corrente: ${{MONTH_LABELS['0']}} · exclui Melhoria e o tempo em 'Aguardando Cliente' · so' calculavel pro mes corrente (historico de status nao mantido nos demais meses)`, {{ t: 'Tempo real de atendimento — mês corrente (sem Melhoria)', i: RESOLVED_MONTH.filter(r => r.category !== 'Melhoria') }});

// Abre a lista de chamados (bugs) por tras de um dos 3 cards de ciclo de atendimento tecnico.
function abrirModalBugMetrica(urgency, metrica) {{
  const subset = bugMetrics.filter(b => b.urgency === urgency);
  let elegiveis;
  if (metrica === 'repasse') elegiveis = subset.filter(b => b.tempoRepasseN1H !== null);
  else if (metrica === 'task') elegiveis = subset.filter(b => b.tempoAberturaTaskH !== null);
  else elegiveis = subset.filter(b => b.devopsH !== null);
  const protocolos = new Set(elegiveis.map(b => b.protocol));
  const items = bugsMes.filter(r => protocolos.has(r.protocol));
  const NOMES = {{ repasse: 'Tempo de repasse - N1', task: 'Tempo abertura task', devops: 'Tempo aberto no devops' }};
  renderModalHist(`Bugs — ${{NOMES[metrica]}} (${{urgency}})`, items);
}}
function renderBugMetricsRow(elId, m, urgency) {{
  // Sem meta/limite definido para estes 3 tempos — cor neutra (nao ha "bom"/"ruim" estabelecido ainda).
  document.getElementById(elId).innerHTML =
    kpiTileClick('neutral', m.mediaRepasseN1!==null ? fmtH(m.mediaRepasseN1) : '-', 'Tempo de repasse - N1', `abrirModalBugMetrica(${{jsStr(urgency)}}, 'repasse')`, `media sobre ${{m.comRepasse.length}} de ${{m.total}} bugs · tempo util (exclui Aguardando Cliente) da abertura ate 'Em atendimento - N2'`) +
    kpiTileClick('neutral', m.mediaAberturaTask!==null ? fmtH(m.mediaAberturaTask) : '-', 'Tempo abertura task', `abrirModalBugMetrica(${{jsStr(urgency)}}, 'task')`, `media sobre ${{m.comAberturaTask.length}} bugs · de 'Em atendimento - N2' ate entrar na fila de desenvolvimento`) +
    kpiTileClick('neutral', m.mediaDevops!==null ? fmtH(m.mediaDevops) : '-', 'Tempo aberto no devops', `abrirModalBugMetrica(${{jsStr(urgency)}}, 'devops')`, `media sobre ${{m.comDevops.length}} bugs · ate log de validacao/impedimento do devops (ou, se nao houver log, tempo total na fila)`);
}}
renderBugMetricsRow('kpiRowHistBugMedia', bugMetricsMedia, 'Média');
renderBugMetricsRow('kpiRowHistBugAlta', bugMetricsAlta, 'Alta');

document.getElementById('priorityPanel').innerHTML = `
  <h2>🎯 Fila de priorizacao operacional${{exportButtonHtml("exportLiveList(filaPriorizada, 'fila_priorizacao.txt')")}}</h2>
  <div class="panel-sub">Ordem: bloqueio operacional (MDFe/CIOT/GNRE/integracoes/carga travada) → risco fiscal (multas) → recorrencia/melhoria → demais. Dentro de cada grupo, mais antigo primeiro.</div>
  <table>
    <thead><tr><th>Prioridade</th><th>Chamado</th><th>Assunto</th><th>Tecnico</th><th>Status</th><th>Aberto ha</th></tr></thead>
    <tbody>${{tableHtmlTier(filaPriorizada, 20)}}</tbody>
  </table>
`;

document.getElementById('gridTop').innerHTML = `
  <div class="panel">
    <h2>👤 Em atendimento por tecnico</h2>
    <div class="panel-sub">${{emAtendimento.length}} chamados em atendimento agora — clique num tecnico para ver a lista</div>
    <div id="barsEmAtendimento"></div>
  </div>
  <div class="panel">
    <h2>🕓 Nao atualizados hoje por tecnico</h2>
    <div class="panel-sub">${{naoAtualizadosHoje.length}} chamados (Em atendimento / Aguardando Cliente) sem update hoje</div>
    <div id="barsNaoAtualizados"></div>
  </div>
  <div class="panel">
    <h2>🌙 Contraturno — em atendimento${{exportButtonHtml("exportLiveList(contraturno, 'contraturno.txt')")}}</h2>
    <div class="panel-sub">${{contraturno.length}} chamados em atendimento com Alife Caetano dos Santos ou Vinicius Campestrini</div>
    <table><thead><tr><th>Chamado</th><th>Assunto</th><th>Tecnico</th><th>Status</th><th>Aberto ha</th></tr></thead>
      <tbody>${{tableHtml(contraturno, 'open', 10)}}</tbody></table>
  </div>
  <div class="panel">
    <h2>📌 Priorizados por motivo${{exportButtonHtml("exportLiveList(priorizados, 'priorizados_por_motivo.txt')")}}</h2>
    <div class="panel-sub">${{priorizados.length}} chamados priorizados (tag 'Priorizado' ou campo Motivo de Priorizacao preenchido) — clique num motivo para ver a lista</div>
    <div id="barsPriorizados"></div>
  </div>
`;
document.getElementById('barsEmAtendimento').innerHTML = barsHtml(byTecnico(emAtendimento), 'emAtendimento');
document.getElementById('barsNaoAtualizados').innerHTML = barsHtml(byTecnico(naoAtualizadosHoje), 'naoAtualizadosHoje');
document.getElementById('barsPriorizados').innerHTML = porMotivoPriorizacaoHtml(priorizados);

document.getElementById('gridBottom').innerHTML = `
  <div class="panel">
    <h2>🔴 Aging — parado ha mais de 2 dias${{exportButtonHtml("exportLiveList(bouncing, 'bouncing.txt')")}}</h2>
    <div class="panel-sub">${{bouncing.length}} chamados (Em atendimento, Em atendimento - N2 e Aguardando Terceiros; equipes Suporte e Suporte N2) sem nenhuma atualizacao ha 48h+</div>
    <table><thead><tr><th>Chamado</th><th>Assunto</th><th>Tecnico</th><th>Status</th><th>Parado ha</th></tr></thead>
      <tbody>${{tableHtml(bouncing.sort((a,b)=>(b._hoursSinceUpdate||0)-(a._hoursSinceUpdate||0)), 'update', 14)}}</tbody></table>
  </div>
  <div class="panel">
    <h2>🕓 Nao atualizados hoje (lista)${{exportButtonHtml("exportLiveList(naoAtualizadosHoje, 'nao_atualizados_hoje.txt')")}}</h2>
    <div class="panel-sub">${{naoAtualizadosHoje.length}} chamados Em atendimento / Aguardando Cliente sem update hoje</div>
    <table><thead><tr><th>Chamado</th><th>Assunto</th><th>Tecnico</th><th>Status</th><th>Aberto ha</th></tr></thead>
      <tbody>${{tableHtml(naoAtualizadosHoje.sort((a,b)=>(b._hoursOpen||0)-(a._hoursOpen||0)), 'open', 14)}}</tbody></table>
  </div>
  <div class="panel">
    <h2>🚛 Chamados alto impacto${{exportButtonHtml("exportLiveList(cargaParada, 'carga_parada.txt')")}}</h2>
    <div class="panel-sub">${{cargaParada.length}} chamados abertos com o campo "Motivo de Priorizacao" marcado (Carga parada, Posto fiscal, Impacto financeiro ou Outros) — nao inclui os que so tem Whatsapp marcado</div>
    <table><thead><tr><th>Chamado</th><th>Assunto</th><th>Tecnico</th><th>Status</th><th>Aberto ha</th></tr></thead>
      <tbody>${{tableHtml(cargaParada.sort((a,b)=>(b._hoursOpen||0)-(a._hoursOpen||0)), 'open', 14)}}</tbody></table>
  </div>
  <div class="panel">
    <h2>⚠️ Possível classificação incorreta${{exportButtonHtml("exportLiveList(classificacaoIncorreta, 'classificacao_incorreta.txt')")}}</h2>
    <div class="panel-sub">${{classificacaoIncorreta.length}} chamados abertos com categoria diferente de Bug, mas que ja passaram pela fila de desenvolvimento ou tem assunto de bug</div>
    <table><thead><tr><th>Chamado</th><th>Assunto</th><th>Categoria atual</th><th>Motivo</th><th>Tecnico</th></tr></thead>
      <tbody>${{tableHtmlMisclass(classificacaoIncorreta, 14)}}</tbody></table>
  </div>
`;

document.getElementById('gridHist').innerHTML = `
  <div class="panel">
    <h2>⏱️ SLA por categoria (resolvidos no mes)${{exportButtonHtml("exportHistListToExcel(RESOLVED_MONTH.filter(r=>entraSla(r)), 'sla_por_categoria.txt')")}}</h2>
    <div class="panel-sub">${{totalSlaNoPrazo}} de ${{totalComSla}} chamados resolvidos este mes com SLA definido foram resolvidos dentro do prazo (${{pctSlaNoPrazoGeral}}%)</div>
    <div class="sla-cat-row head"><div>Categoria</div><div>Resolvidos</div><div>No prazo</div><div>% no prazo</div></div>
    ${{slaCategoriasOrdenadas.map(([cat, v]) => {{
      const pct = Math.round(v.noPrazo/v.total*100);
      return `<div class="sla-cat-row hist-bar-row" onclick="openModalHistCategoria('${{cat.replace(/'/g, "\\\\'")}}')">
        <div class="sla-cat-name">${{esc(cat)}}</div>
        <div class="sla-cat-num">${{v.total}}</div>
        <div class="sla-cat-num ${{pct<50?'danger':''}}">${{v.noPrazo}}</div>
        <div class="sla-cat-num ${{pct<50?'danger':''}}">${{pct}}%</div>
      </div>`;
    }}).join('') || '<div class="empty-msg">Nenhum chamado com SLA definido</div>'}}
    <div class="sla-cat-row" style="border-top: 2px solid var(--panel-border); margin-top: 4px; padding-top: 8px; font-weight: 700;">
      <div class="sla-cat-name">Total geral</div>
      <div class="sla-cat-num">${{totalComSla}}</div>
      <div class="sla-cat-num ${{pctSlaNoPrazoGeral<50?'danger':''}}">${{totalSlaNoPrazo}}</div>
      <div class="sla-cat-num ${{pctSlaNoPrazoGeral<50?'danger':''}}">${{pctSlaNoPrazoGeral}}%</div>
    </div>
  </div>
  <div class="panel">
    <h2>💬 Chats resolvidos por tecnico (mes)${{exportButtonHtml("exportHistListToExcel(chatsMes, 'chats_resolvidos_mes.txt')")}}</h2>
    <div class="panel-sub">${{chatsMes.length}} chamados originados via chat resolvidos este mes (${{chatsHoje.length}} hoje)</div>
    <div>${{chatsPorTecnico.length ? chatsPorTecnico.map(([name,count]) => {{
      const top = Math.max(...chatsPorTecnico.map(e=>e[1]));
      return `<div class="bar-row" onclick="openModalHistTecnico('chats', '${{name.replace(/'/g, "\\\\'")}}')">
        <div class="bar-label">${{esc(name)}}</div>
        <div class="bar-track"><div class="bar-fill" style="width:${{(count/top*100).toFixed(0)}}%"></div></div>
        <div class="bar-value">${{count}}</div>
      </div>`;
    }}).join('') : '<div class="empty-msg">Nenhum chat resolvido no mes</div>'}}</div>
  </div>
  <div class="panel">
    <h2>✅ Chamados resolvidos por tecnico (mes)${{exportButtonHtml("exportHistListToExcel(RESOLVED_MONTH, 'chamados_resolvidos_mes.txt')")}}</h2>
    <div class="panel-sub">${{resolvidosMes}} chamados resolvidos este mes, por tecnico · media 3 meses: ${{media3Meses.total}}</div>
    <div>${{resolvidosPorTecnicoMes.length ? resolvidosPorTecnicoMes.map(([name,count]) => {{
      const top = Math.max(...resolvidosPorTecnicoMes.map(e=>e[1]));
      return `<div class="bar-row" onclick="openModalHistTecnico('resolvidos', '${{name.replace(/'/g, "\\\\'")}}')">
        <div class="bar-label">${{esc(name)}}</div>
        <div class="bar-track"><div class="bar-fill" style="width:${{(count/top*100).toFixed(0)}}%"></div></div>
        <div class="bar-value">${{count}}</div>
      </div>`;
    }}).join('') : '<div class="empty-msg">Nenhum chamado resolvido no mes</div>'}}</div>
  </div>
  <div class="panel" style="flex-basis:100%; width:100%;">
    <h2>🔁 Situacoes recorrentes no mes${{exportButtonHtml("exportHistListToExcel(RESOLVED_MONTH.filter(r=>chamadosRecorrentesDoMes(RESOLVED_MONTH).some(g=>g.protocolos.has(r.protocol))), 'recorrencias_mes.txt')")}}</h2>
    <div class="panel-sub">Assuntos que se repetiram 2 ou mais vezes entre os chamados resolvidos no mes, com os clientes ofensores</div>
    <div>${{renderRecorrenciasHtml(chamadosRecorrentesDoMes(RESOLVED_MONTH))}}</div>
  </div>
`;

// --- Redimensionar e reordenar paineis (arrastar pelo icone ⠿), salvo no navegador ---
// Anexa 3 alcas de redimensionar num elemento: canto (largura+altura juntas), lateral direita (so
// largura) e embaixo (so altura) — reusado tanto pelos paineis normais quanto pelos cards do
// fluxograma. onResizeEnd(el) e chamado ao soltar o mouse, pra persistir o tamanho de cada um.
// dir: 'e' (direita, cresce pra direita), 'w' (esquerda, cresce pra esquerda), 's' (embaixo, cresce
// pra baixo), 'n' (em cima, cresce pra cima), ou combinacoes tipo 'se' (canto).
function attachResizeHandles(el, minW, minH, onResizeEnd) {{
  if (Array.from(el.children).some(c => c.classList.contains('resize-handle-corner'))) return;
  const startDrag = (dir) => (e) => {{
    e.preventDefault();
    e.stopPropagation();
    const clientX0 = e.touches ? e.touches[0].clientX : e.clientX;
    const clientY0 = e.touches ? e.touches[0].clientY : e.clientY;
    const box = el.getBoundingClientRect();
    const startW = box.width, startH = box.height;
    const cs = getComputedStyle(el);
    const startML = parseFloat(cs.marginLeft) || 0;
    const startMT = parseFloat(cs.marginTop) || 0;
    // flex:1 (usado nos cards do fluxograma) fixa flex-basis:0%, que ignora o width/height explicito —
    // sem isso, o card so' conseguia encolher ate o min-width/min-height e nunca crescer de verdade.
    el.style.flexGrow = '0';
    el.style.flexShrink = '0';
    el.style.flexBasis = 'auto';
    document.body.style.userSelect = 'none';
    const onMove = e2 => {{
      const clientX = e2.touches ? e2.touches[0].clientX : e2.clientX;
      const clientY = e2.touches ? e2.touches[0].clientY : e2.clientY;
      const dx = clientX - clientX0, dy = clientY - clientY0;
      if (dir.indexOf('e') !== -1) {{
        el.style.width = Math.max(minW, startW + dx) + 'px';
      }} else if (dir.indexOf('w') !== -1) {{
        const newW = Math.max(minW, startW - dx);
        el.style.width = newW + 'px';
        el.style.marginLeft = (startML - (newW - startW)) + 'px';
      }}
      if (dir.indexOf('s') !== -1) {{
        el.style.height = Math.max(minH, startH + dy) + 'px';
      }} else if (dir.indexOf('n') !== -1) {{
        const newH = Math.max(minH, startH - dy);
        el.style.height = newH + 'px';
        el.style.marginTop = (startMT - (newH - startH)) + 'px';
      }}
    }};
    const onUp = () => {{
      document.body.style.userSelect = '';
      onResizeEnd(el);
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
      window.removeEventListener('touchmove', onMove);
      window.removeEventListener('touchend', onUp);
    }};
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
    window.addEventListener('touchmove', onMove, {{passive:false}});
    window.addEventListener('touchend', onUp);
  }};
  const cursorFor = {{ se: 'nwse-resize', e: 'ew-resize', s: 'ns-resize', w: 'ew-resize', n: 'ns-resize' }};
  const titleFor = {{ se: 'Arrastar para redimensionar', e: 'Arrastar para alargar/estreitar pela direita', s: 'Arrastar para aumentar/diminuir altura por baixo', w: 'Arrastar para alargar/estreitar pela esquerda', n: 'Arrastar para aumentar/diminuir altura por cima' }};
  [['resize-handle-corner', 'se'], ['resize-handle-r', 'e'], ['resize-handle-l', 'w'], ['resize-handle-t', 'n']].forEach(([cls, dir]) => {{
    const rh = document.createElement('div');
    rh.className = cls;
    rh.title = titleFor[dir];
    rh.style.cursor = cursorFor[dir];
    el.appendChild(rh);
    const onDown = startDrag(dir);
    rh.addEventListener('mousedown', onDown);
    rh.addEventListener('touchstart', onDown, {{passive:false}});
    rh.addEventListener('click', e => {{ e.stopPropagation(); }});
  }});
}}

function saveOrder(containerId) {{
  const container = document.getElementById(containerId);
  const order = Array.from(container.children).filter(c => c.classList.contains('panel')).map(c => c.dataset.pid);
  localStorage.setItem('panelorder_' + containerId, JSON.stringify(order));
}}
function enhancePanels(containerId, allowReorder) {{
  const container = document.getElementById(containerId);
  if (!container) return;
  const panels = Array.from(container.classList && container.classList.contains('panel') ? [container] : container.querySelectorAll(':scope > .panel'));
  panels.forEach((p, i) => {{
    p.classList.add('resizable');
    if (!p.dataset.pid) p.dataset.pid = containerId + '_' + i;
    const savedSize = localStorage.getItem('panelsize_' + p.dataset.pid);
    if (savedSize) {{
      try {{
        const s = JSON.parse(savedSize);
        if (s.w) {{ p.style.width = s.w; p.style.flexGrow = '0'; p.style.flexShrink = '0'; p.style.flexBasis = 'auto'; }}
        if (s.h) p.style.height = s.h;
        if (s.ml) p.style.marginLeft = s.ml;
        if (s.mt) p.style.marginTop = s.mt;
      }} catch(e) {{}}
    }}
    attachResizeHandles(p, 260, 180, el => localStorage.setItem('panelsize_' + p.dataset.pid, JSON.stringify({{w: el.style.width, h: el.style.height, ml: el.style.marginLeft, mt: el.style.marginTop}})));

    if (!allowReorder) return;
    const h2 = p.querySelector('h2');
    if (h2 && !h2.querySelector('.drag-handle')) {{
      const handle = document.createElement('span');
      handle.className = 'drag-handle';
      handle.textContent = '⠿';
      handle.title = 'Arrastar para reordenar';
      handle.addEventListener('mousedown', e => {{ e.stopPropagation(); p.setAttribute('draggable', 'true'); }});
      handle.addEventListener('click', e => {{ e.stopPropagation(); }});
      h2.appendChild(handle);
    }}
    p.addEventListener('dragstart', e => {{ e.dataTransfer.setData('text/plain', p.dataset.pid); p.classList.add('dragging'); }});
    p.addEventListener('dragend', () => {{ p.removeAttribute('draggable'); p.classList.remove('dragging'); saveOrder(containerId); }});
    p.addEventListener('dragover', e => {{ e.preventDefault(); p.classList.add('drag-over'); }});
    p.addEventListener('dragleave', () => p.classList.remove('drag-over'));
    p.addEventListener('drop', e => {{
      e.preventDefault();
      p.classList.remove('drag-over');
      const draggedId = e.dataTransfer.getData('text/plain');
      const dragged = container.querySelector(`[data-pid="${{draggedId}}"]`);
      if (dragged && dragged !== p) {{
        const all = Array.from(container.children);
        if (all.indexOf(dragged) < all.indexOf(p)) p.after(dragged); else p.before(dragged);
        saveOrder(containerId);
      }}
    }});
  }});
  if (allowReorder) {{
    const savedOrder = localStorage.getItem('panelorder_' + containerId);
    if (savedOrder) {{
      try {{
        JSON.parse(savedOrder).forEach(pid => {{
          const el = container.querySelector(`[data-pid="${{pid}}"]`);
          if (el) container.appendChild(el);
        }});
      }} catch(e) {{}}
    }}
  }}
}}
enhancePanels('gridTop', true);
enhancePanels('gridBottom', true);
enhancePanels('gridHist', true);
enhancePanels('priorityPanel', false);
enhancePanels('gridChatsLive', true);

// ============================================================
// Filtro de cliente na aba Historico — reaproveita a mesma logica de calculo dos cards
// (SLA, MTTR, bugs, resolvidos por tecnico), mas escopada a um unico cliente quando selecionado.
// Reatribui RESOLVED_MONTH/chatsMes (globais) para que os modais de drill-down (openModalHist*)
// tambem reflitam o filtro atual.
// ============================================================
function renderHistoricoMes(clienteFiltro) {{
  RESOLVED_MONTH = clienteFiltro ? RESOLVED_MONTH_ALL.filter(r => r.clientOrg === clienteFiltro) : RESOLVED_MONTH_ALL;

  const resolvidosMes = RESOLVED_MONTH.length;
  const resolvidosPrimeiraRespostaMes = RESOLVED_MONTH.filter(isPrimeiraResposta).length;
  const pctPrimeiraRespostaMes = resolvidosMes ? Math.round(resolvidosPrimeiraRespostaMes / resolvidosMes * 100) : 0;

  const slaPorCategoria = {{}};
  RESOLVED_MONTH.filter(r => entraSla(r)).forEach(r => {{
    const cat = r.category || 'Sem categoria';
    if (!slaPorCategoria[cat]) slaPorCategoria[cat] = {{ total: 0, noPrazo: 0 }};
    slaPorCategoria[cat].total++;
    const resolvedIn = parseDt(r.resolvedIn);
    const slaDate = parseDt(r.slaSolutionDate);
    if (resolvedIn && slaDate && resolvedIn <= slaDate) slaPorCategoria[cat].noPrazo++;
  }});
  const slaCategoriasOrdenadas = Object.entries(slaPorCategoria).sort((a,b) => (a[1].noPrazo/a[1].total) - (b[1].noPrazo/b[1].total));
  const totalComSla = Object.values(slaPorCategoria).reduce((s,v)=>s+v.total,0);
  const totalSlaNoPrazo = Object.values(slaPorCategoria).reduce((s,v)=>s+v.noPrazo,0);
  const pctSlaNoPrazoGeral = totalComSla ? Math.round(totalSlaNoPrazo/totalComSla*100) : 0;

  chatsMes = RESOLVED_MONTH.filter(r => r.origin === 24);
  const pctChatsMes = RESOLVED_MONTH.length ? Math.round(chatsMes.length / RESOLVED_MONTH.length * 100) : 0;
  const chatsPorTecnico = byTecnicoResolved(chatsMes);
  const resolvidosPorTecnicoMes = byTecnicoResolved(RESOLVED_MONTH);

  bugsMes = RESOLVED_MONTH.filter(r => r.category === 'Bug' && (r.statusHistories||[]).length);
  bugMetrics = bugsMes.map(calcularCicloAtendimentoTecnico).filter(Boolean);
  const bugMetricsMediaF = bugMetricsFor('Média');
  const bugMetricsAltaF = bugMetricsFor('Alta');

  function statsForMonthCliente(items) {{
    return statsForMonth(clienteFiltro ? items.filter(r => r.clientOrg === clienteFiltro) : items);
  }}
  const statsPorMes3F = ULTIMOS_3_KEYS.map(k => ({{ key: k, ...statsForMonthCliente(RESOLVED_MONTHS[k]) }}));
  const media3MesesF = {{
    total: Math.round(avg(statsPorMes3F.map(s => s.total))),
    pctPrimeira: Math.round(avg(statsPorMes3F.map(s => s.pctPrimeira))),
    pctSla: Math.round(avg(statsPorMes3F.map(s => s.pctSla))),
    chats: Math.round(avg(statsPorMes3F.map(s => s.chats))),
    mttrH: avg(statsPorMes3F.filter(s => s.mttrH !== null).map(s => s.mttrH)),
  }};
  const comparativoMttrF = statsPorMes3F.map(s => `${{MONTH_LABELS[s.key].split('/')[0].slice(0,3)}}: ${{s.mttrH !== null ? fmtH(s.mttrH) : '-'}}`).join(' · ');

  const metaPctPrimeiraF = metaMelhoria10(media3MesesF.pctPrimeira, false);
  const metaPctSlaF = metaMelhoria10(media3MesesF.pctSla, false);
  const filtroSufixo = clienteFiltro ? ` · cliente: ${{clienteFiltro}}` : '';
  document.getElementById('kpiRowHist').innerHTML =
    kpiTileHist('ok', resolvidosPrimeiraRespostaHoje, 'Resolvidos c/ 1a resposta (hoje)', 'primeiraRespostaHoje', `${{pctPrimeiraRespostaHoje}}% de ${{resolvidosHoje}} resolvidos hoje (nao filtra por cliente)`) +
    kpiTileHist(bateMeta(pctPrimeiraRespostaMes, metaPctPrimeiraF, false) ? 'ok' : 'warn', resolvidosPrimeiraRespostaMes, 'Resolvidos c/ 1a resposta (mes)', 'primeiraRespostaMes', `${{pctPrimeiraRespostaMes}}% de ${{resolvidosMes}} resolvidos no mes · media 3m: ${{media3MesesF.pctPrimeira}}% · meta (+10%/mes): ${{metaPctPrimeiraF !== null ? Math.round(metaPctPrimeiraF)+'%' : '-'}}${{filtroSufixo}}`) +
    kpiTileHist(bateMeta(pctSlaNoPrazoGeral, metaPctSlaF, false) ? 'ok' : 'danger', `${{pctSlaNoPrazoGeral}}%`, 'SLA atendido no prazo (mes)', 'slaNoPrazoMes', `${{totalSlaNoPrazo}} de ${{totalComSla}} resolvidos com SLA definido · media 3m: ${{media3MesesF.pctSla}}% · meta (+10%/mes): ${{metaPctSlaF !== null ? Math.round(metaPctSlaF)+'%' : '-'}}${{filtroSufixo}} (clique p/ ver os fora do prazo)`) +
    kpiTileHist('neutral', chatsMes.length, 'Chats resolvidos (mes)', 'chatsMes', `${{pctChatsMes}}% do total resolvido no mes · ${{chatsHoje.length}} hoje · media 3m: ${{media3MesesF.chats}}${{filtroSufixo}}`);

  function mttrSemMelhoriaCliente(items) {{
    const filtrados = clienteFiltro ? items.filter(r => r.clientOrg === clienteFiltro) : items;
    return mttrSemMelhoria(filtrados);
  }}
  const mttrMesAtualF = mttrSemMelhoriaCliente(RESOLVED_MONTH);
  const mttrPorMes3F = ULTIMOS_3_KEYS.map(k => ({{ key: k, label: MONTH_LABELS[k], mttrH: mttrSemMelhoriaCliente(RESOLVED_MONTHS[k]) }}));
  const mttrMedia3MesesF = avg(mttrPorMes3F.filter(s => s.mttrH !== null).map(s => s.mttrH));
  const comparativoMttrSemMelhoriaF = mttrPorMes3F.map(s => `${{s.label.split('/')[0].slice(0,3)}}: ${{s.mttrH !== null ? fmtH(s.mttrH) : '-'}}`).join(' · ');
  const metaMttrF = metaMelhoria10(mttrMedia3MesesF, true);
  const mttrBateMetaF = bateMeta(mttrMesAtualF, metaMttrF, true);
  const tempoRealAtendimentoMesAtualF = tempoRealAtendimentoMedioH(clienteFiltro ? RESOLVED_MONTH.filter(r => r.clientOrg === clienteFiltro) : RESOLVED_MONTH);
  document.getElementById('kpiRowHistMttr').innerHTML =
    kpiTileStatic(mttrBateMetaF === null ? 'warn' : (mttrBateMetaF ? 'ok' : 'danger'), mttrMesAtualF !== null ? fmtH(mttrMesAtualF) : '-', 'Tempo medio de atendimento (MTTR)', `mes corrente: ${{MONTH_LABELS['0']}} · exclui Melhoria · media 3m: ${{mttrMedia3MesesF !== null ? fmtH(mttrMedia3MesesF) : '-'}} · meta (10% menor que a media 3m): ${{metaMttrF !== null ? fmtH(metaMttrF) : '-'}} · ultimos 3 meses: ${{comparativoMttrSemMelhoriaF}}${{filtroSufixo}}`, {{ t: 'Tempo médio de atendimento — mês corrente (sem Melhoria)', i: (clienteFiltro ? RESOLVED_MONTH.filter(r => r.clientOrg === clienteFiltro) : RESOLVED_MONTH).filter(r => r.category !== 'Melhoria') }}) +
    kpiTileStatic('neutral', tempoRealAtendimentoMesAtualF !== null ? fmtH(tempoRealAtendimentoMesAtualF) : '-', 'Tempo real de atendimento', `mes corrente: ${{MONTH_LABELS['0']}} · exclui Melhoria e o tempo em 'Aguardando Cliente' · so' calculavel pro mes corrente${{filtroSufixo}}`, {{ t: 'Tempo real de atendimento — mês corrente (sem Melhoria)', i: (clienteFiltro ? RESOLVED_MONTH.filter(r => r.clientOrg === clienteFiltro) : RESOLVED_MONTH).filter(r => r.category !== 'Melhoria') }});

  renderBugMetricsRow('kpiRowHistBugMedia', bugMetricsMediaF, 'Média');
  renderBugMetricsRow('kpiRowHistBugAlta', bugMetricsAltaF, 'Alta');

  document.getElementById('gridHist').innerHTML = `
    <div class="panel">
      <h2>⏱️ SLA por categoria (resolvidos no mes)${{exportButtonHtml("exportHistListToExcel(RESOLVED_MONTH.filter(r=>entraSla(r)), 'sla_por_categoria.txt')")}}</h2>
      <div class="panel-sub">${{totalSlaNoPrazo}} de ${{totalComSla}} chamados resolvidos este mes com SLA definido foram resolvidos dentro do prazo (${{pctSlaNoPrazoGeral}}%)${{filtroSufixo}}</div>
      <div class="sla-cat-row head"><div>Categoria</div><div>Resolvidos</div><div>No prazo</div><div>% no prazo</div></div>
      ${{slaCategoriasOrdenadas.map(([cat, v]) => {{
        const pct = Math.round(v.noPrazo/v.total*100);
        return `<div class="sla-cat-row hist-bar-row" onclick="openModalHistCategoria(${{jsStr(cat)}})">
          <div class="sla-cat-name">${{esc(cat)}}</div>
          <div class="sla-cat-num">${{v.total}}</div>
          <div class="sla-cat-num ${{pct<50?'danger':''}}">${{v.noPrazo}}</div>
          <div class="sla-cat-num ${{pct<50?'danger':''}}">${{pct}}%</div>
        </div>`;
      }}).join('') || '<div class="empty-msg">Nenhum chamado com SLA definido</div>'}}
      <div class="sla-cat-row" style="border-top: 2px solid var(--panel-border); margin-top: 4px; padding-top: 8px; font-weight: 700;">
        <div class="sla-cat-name">Total geral</div>
        <div class="sla-cat-num">${{totalComSla}}</div>
        <div class="sla-cat-num ${{pctSlaNoPrazoGeral<50?'danger':''}}">${{totalSlaNoPrazo}}</div>
        <div class="sla-cat-num ${{pctSlaNoPrazoGeral<50?'danger':''}}">${{pctSlaNoPrazoGeral}}%</div>
      </div>
    </div>
    <div class="panel">
      <h2>💬 Chats resolvidos por tecnico (mes)${{exportButtonHtml("exportHistListToExcel(chatsMes, 'chats_resolvidos_mes.txt')")}}</h2>
      <div class="panel-sub">${{chatsMes.length}} chamados originados via chat resolvidos este mes (${{chatsHoje.length}} hoje)${{filtroSufixo}}</div>
      <div>${{chatsPorTecnico.length ? chatsPorTecnico.map(([name,count]) => {{
        const top = Math.max(...chatsPorTecnico.map(e=>e[1]));
        return `<div class="bar-row" onclick="openModalHistTecnico('chats', ${{jsStr(name)}})">
          <div class="bar-label">${{esc(name)}}</div>
          <div class="bar-track"><div class="bar-fill" style="width:${{(count/top*100).toFixed(0)}}%"></div></div>
          <div class="bar-value">${{count}}</div>
        </div>`;
      }}).join('') : '<div class="empty-msg">Nenhum chat resolvido no mes</div>'}}</div>
    </div>
    <div class="panel">
      <h2>✅ Chamados resolvidos por tecnico (mes)${{exportButtonHtml("exportHistListToExcel(RESOLVED_MONTH, 'chamados_resolvidos_mes.txt')")}}</h2>
      <div class="panel-sub">${{resolvidosMes}} chamados resolvidos este mes, por tecnico · media 3 meses: ${{media3MesesF.total}}${{filtroSufixo}}</div>
      <div>${{resolvidosPorTecnicoMes.length ? resolvidosPorTecnicoMes.map(([name,count]) => {{
        const top = Math.max(...resolvidosPorTecnicoMes.map(e=>e[1]));
        return `<div class="bar-row" onclick="openModalHistTecnico('resolvidos', ${{jsStr(name)}})">
          <div class="bar-label">${{esc(name)}}</div>
          <div class="bar-track"><div class="bar-fill" style="width:${{(count/top*100).toFixed(0)}}%"></div></div>
          <div class="bar-value">${{count}}</div>
        </div>`;
      }}).join('') : '<div class="empty-msg">Nenhum chamado resolvido no mes</div>'}}</div>
    </div>
    <div class="panel" style="flex-basis:100%; width:100%;">
      <h2>🔁 Situacoes recorrentes no mes${{exportButtonHtml("exportHistListToExcel(RESOLVED_MONTH.filter(r=>chamadosRecorrentesDoMes(RESOLVED_MONTH).some(g=>g.protocolos.has(r.protocol))), 'recorrencias_mes.txt')")}}</h2>
      <div class="panel-sub">Assuntos que se repetiram 2 ou mais vezes entre os chamados resolvidos no mes${{filtroSufixo}}, com os clientes ofensores</div>
      <div>${{renderRecorrenciasHtml(chamadosRecorrentesDoMes(RESOLVED_MONTH))}}</div>
    </div>
  `;
  enhancePanels('gridHist', true);
}}

const selClienteHistorico = document.getElementById('selClienteHistorico');
if (selClienteHistorico) {{
  const clientesHist = Array.from(new Set(RESOLVED_MONTH_ALL.map(r => r.clientOrg).filter(Boolean))).sort((a,b) => a.localeCompare(b));
  populateSelect(selClienteHistorico, [['', 'Todos os clientes'], ...clientesHist.map(c => [c, c])]);
  selClienteHistorico.addEventListener('change', () => {{
    renderHistoricoMes(selClienteHistorico.value || null);
  }});
}}

// ============================================================
// Aba Clientes — Status Report (indicadores ITIL por mes/cliente)
// ============================================================
// Chamados de UM tecnico. Padrao: os que ele resolveu. (homolog_v28 troca por: tempo e prazo de acordo com o trecho em que o
// chamado ficou no nome dele.) tecBase() tira os repassados (so' tempo/prazo), que nao contam como resolvidos por ele.
function tecItens(items, nome) {{ return items.filter(r => r.ownerName === nome); }}
function tecBase(arr) {{ return arr; }}
function computeIndicadores(items) {{
  const total = items.length;
  const comTempo = items.filter(r => r.createdDate && r.resolvedIn).map(r => (parseDt(r.resolvedIn) - parseDt(r.createdDate)) / 3600000);
  const mttrH = avg(comTempo);
  // So exclui do SLA os chamados reabertos INDEVIDAMENTE (integracao do Azure, apos ja estarem
  // Resolvido/Fechado) — reaberturas legitimas (cliente/agente) continuam contando normalmente.
  const comSla = items.filter(r => entraSla(r));
  const noPrazo = comSla.filter(r => slaNoPrazo(r)).length;
  const pctSla = comSla.length ? Math.round(noPrazo / comSla.length * 100) : null;
  const reincidencia = items.filter(r => foiReaberto(r)).length;
  const pctReincidencia = total ? Math.round(reincidencia / total * 100) : 0;
  return {{ total, mttrH, pctSla, comSlaLength: comSla.length, reincidencia, pctReincidencia }};
}}

function populateSelect(sel, options, selectedValue) {{
  sel.innerHTML = options.map(([val, label]) => `<option value="${{esc(val)}}">${{esc(label)}}</option>`).join('');
  if (selectedValue !== undefined) sel.value = selectedValue;
}}

const selMesCliente = document.getElementById('selMesCliente');
const selCliente = document.getElementById('selCliente');
populateSelect(selMesCliente, Object.keys(MONTH_LABELS).map(k => [k, MONTH_LABELS[k]]));

function clientesDoMes(mesKey) {{
  const set = new Set((RESOLVED_MONTHS[mesKey] || []).map(r => r.clientOrg).filter(Boolean));
  return Array.from(set).sort((a,b) => a.localeCompare(b));
}}

function refreshClienteOptions() {{
  const mesKey = selMesCliente.value;
  const clientesList = clientesDoMes(mesKey);
  const prevSelected = selCliente.value;
  populateSelect(selCliente, clientesList.map(c => [c, c]));
  if (clientesList.indexOf(prevSelected) !== -1) selCliente.value = prevSelected;
}}

function indicadores3MesesCliente(cliente) {{
  const porMes = ULTIMOS_3_KEYS.map(k => computeIndicadores((RESOLVED_MONTHS[k]||[]).filter(r => r.clientOrg === cliente)));
  return {{
    total: avg(porMes.map(i => i.total)),
    mttrH: avg(porMes.filter(i => i.mttrH !== null).map(i => i.mttrH)),
    pctSla: avg(porMes.filter(i => i.pctSla !== null).map(i => i.pctSla)),
    pctReincidencia: avg(porMes.map(i => i.pctReincidencia)),
  }};
}}

function renderClienteReport() {{
  const mesKey = selMesCliente.value;
  const cliente = selCliente.value;
  const monthItems = (RESOLVED_MONTHS[mesKey] || []).filter(r => r.clientOrg === cliente);
  const ind = computeIndicadores(monthItems);
  const backlog = TICKETS.filter(t => t.clientOrg === cliente).length;
  const m3 = indicadores3MesesCliente(cliente);

  document.getElementById('kpiCliente').innerHTML =
    kpiTileStatic('neutral', ind.total, 'Chamados no mes', `${{MONTH_LABELS[mesKey]}} · time Suporte · media 3m: ${{m3.total !== null ? Math.round(m3.total) : '-'}}`, {{ t: 'Chamados no mês — ' + cliente, i: monthItems }}) +
    kpiTileStatic('warn', ind.mttrH !== null ? fmtH(ind.mttrH) : '-', 'MTTR (tempo medio resolucao)', `${{monthItems.filter(r=>r.createdDate && r.resolvedIn).length}} chamados com tempo calculavel · media 3m: ${{m3.mttrH !== null ? fmtH(m3.mttrH) : '-'}}`, {{ t: 'MTTR — ' + cliente, i: monthItems.filter(r=>r.createdDate && r.resolvedIn) }}) +
    kpiTileStatic(ind.pctSla !== null && ind.pctSla < 70 ? 'danger' : 'ok', ind.pctSla !== null ? `${{ind.pctSla}}%` : '-', 'SLA no prazo', `${{ind.comSlaLength}} chamados com SLA definido · media 3m: ${{m3.pctSla !== null ? Math.round(m3.pctSla)+'%' : '-'}}`, {{ t: 'SLA — ' + cliente, i: monthItems.filter(entraSla) }}) +
    kpiTileStatic('neutral', backlog, 'Backlog (em aberto agora)', 'chamados atualmente nao fechados deste cliente', {{ t: 'Backlog em aberto — ' + cliente, i: TICKETS.filter(t => t.clientOrg === cliente) }}) +
    kpiTileStatic(ind.reincidencia > 0 ? 'danger' : 'ok', ind.reincidencia, 'Reincidencia (reabertos)', `${{ind.pctReincidencia}}% do total do mes · media 3m: ${{Math.round(m3.pctReincidencia)}}%`, {{ t: 'Reincidência — ' + cliente, i: monthItems.filter(r => foiReaberto(r)) }});

  // Backlog aberto por categoria e status — no mesmo formato do status report que o CS apresenta
  // ao cliente (contagem de categoria com detalhamento por status + tabela resumo Tipo/Quantidade).
  const backlogItems = TICKETS.filter(t => t.clientOrg === cliente);
  const porCategoria = {{}};
  backlogItems.forEach(t => {{
    const cat = t.category || 'Sem categoria';
    if (!porCategoria[cat]) porCategoria[cat] = {{ total: 0, status: {{}} }};
    porCategoria[cat].total++;
    const st = t.status || 'Sem status';
    porCategoria[cat].status[st] = (porCategoria[cat].status[st] || 0) + 1;
  }});
  const categoriasOrdenadas = Object.entries(porCategoria).sort((a,b) => b[1].total - a[1].total);
  const gestaoChamadosHtml = categoriasOrdenadas.length ? categoriasOrdenadas.map(([cat, info]) => `
    <div class="bar-row" style="font-weight:700; cursor:pointer;" onclick="openModalClienteCategoria(${{jsStr(cliente)}}, ${{jsStr(cat)}}, null)">
      <div class="bar-label">${{esc(cat)}}</div><div></div><div class="bar-value">${{info.total}}</div>
    </div>
    ${{Object.entries(info.status).sort((a,b)=>b[1]-a[1]).map(([st,qtd]) => `
      <div class="bar-row" style="padding-left:18px; opacity:.85; cursor:pointer;" onclick="openModalClienteCategoria(${{jsStr(cliente)}}, ${{jsStr(cat)}}, ${{jsStr(st)}})">
        <div class="bar-label">${{esc(st)}}</div><div></div><div class="bar-value">${{qtd}}</div>
      </div>`).join('')}}
  `).join('') : '<div class="empty-msg">Sem chamados em aberto</div>';
  const totalBacklogGeral = backlogItems.length;

  document.getElementById('gridCliente').innerHTML = `
    <div class="panel">
      <h2>📋 Chamados resolvidos no mes${{exportButtonHtml("exportHistListToExcel(RESOLVED_MONTHS[" + jsStr(mesKey) + "].filter(r=>r.clientOrg===" + jsStr(cliente) + "), 'cliente.txt')")}}</h2>
      <div class="panel-sub">${{ind.total}} chamados resolvidos — ${{esc(cliente)}} — ${{MONTH_LABELS[mesKey]}}</div>
      <table><thead><tr><th>Chamado</th><th>Assunto</th><th>Cliente</th><th>Tecnico</th><th>Categoria</th><th>Aberto em</th><th>SLA</th><th>Resolvido em</th></tr></thead>
        <tbody>${{tableHtmlHistCliente(monthItems.slice().sort((a,b)=>new Date(b.resolvedIn)-new Date(a.resolvedIn)), 100)}}</tbody></table>
    </div>
    <div class="panel">
      <h2>📌 Gestao de Chamados — backlog em aberto agora${{exportButtonHtml("exportLiveList(TICKETS.filter(t=>t.clientOrg===" + jsStr(cliente) + "), 'backlog_cliente.txt')")}}</h2>
      <div class="panel-sub">${{totalBacklogGeral}} chamados em aberto — ${{esc(cliente)}} — mesmo formato do status report apresentado ao cliente (categoria e status)</div>
      <div>${{gestaoChamadosHtml}}</div>
    </div>
  `;
}}
function openModalClienteCategoria(cliente, categoria, status) {{
  const items = TICKETS.filter(t => t.clientOrg === cliente && (t.category || 'Sem categoria') === categoria && (!status || (t.status || 'Sem status') === status));
  const label = status ? `${{categoria}} — ${{status}}` : categoria;
  renderModal(`${{label}} — ${{cliente}}`, items, 'open');
}}
selMesCliente.addEventListener('change', () => {{ refreshClienteOptions(); renderClienteReport(); }});
selCliente.addEventListener('change', renderClienteReport);
refreshClienteOptions();
renderClienteReport();

// ============================================================
// Aba One-on-One — protegida por senha (aviso: trava simples do lado do navegador, nao e seguranca real)
// ============================================================
const ONE_ON_ONE_PASSWORD = '3300';
function checkOneOnOnePassword() {{
  const val = document.getElementById('oneOnOnePassInput').value;
  if (val === ONE_ON_ONE_PASSWORD) {{
    document.getElementById('oneOnOneGate').style.display = 'none';
    document.getElementById('oneOnOneContent').style.display = 'block';
    sessionStorage.setItem('oneOnOneUnlocked', '1');
    initOneOnOne();
  }} else {{
    document.getElementById('oneOnOneError').style.display = 'block';
  }}
}}
document.getElementById('oneOnOnePassInput').addEventListener('keydown', e => {{ if (e.key === 'Enter') checkOneOnOnePassword(); }});
if (sessionStorage.getItem('oneOnOneUnlocked') === '1') {{
  document.getElementById('oneOnOneGate').style.display = 'none';
  document.getElementById('oneOnOneContent').style.display = 'block';
}}

let oneOnOneInited = false;
function initOneOnOne() {{
  if (oneOnOneInited) return;
  oneOnOneInited = true;
  // --- Apuracao de Metas (manual, por nivel) ---
  const selColabMetas = document.getElementById('selColaboradorMetas');
  const selHorizonte = document.getElementById('selHorizonteMetas');
  populateSelect(selColabMetas, ROSTER_METAS.map(c => [c.nome, `${{c.nome}} (${{c.nivel}})`]));
  function renderMetasPanel() {{
    const colaborador = selColabMetas.value;
    const nivel = nivelDoColaboradorMetas(colaborador);
    const horizonteN = parseInt(selHorizonte.value, 10);
    document.getElementById('metasNivelBadge').textContent = nivel;
    document.getElementById('metasGridWrap').innerHTML = metasGridHtml(colaborador);
    const nota = calcularNotaColaborador(colaborador, horizonteN);
    const fmtPct = v => v !== null ? Math.round(v*100)+'%' : '-';
    document.getElementById('kpiMetasResumo').innerHTML =
      kpiTileStatic('neutral', fmtPct(nota.notaTecnica), 'Nota Tecnica (70%)', `media dos indicadores tecnicos do ${{nivel}} — ultimos ${{horizonteN}} meses preenchidos`) +
      kpiTileStatic('neutral', fmtPct(nota.notaComport), 'Nota Comportamental (20%)', 'media dos 5 itens comportamentais') +
      kpiTileStatic('neutral', fmtPct(nota.notaFinal), 'Nota Final (70/20/10)', 'tecnica*0,7 + comportamental*0,2 + gestor*0,1') +
      kpiTileStatic(nota.elegivel === null ? 'neutral' : (nota.elegivel ? 'ok' : 'danger'), nota.elegivel === null ? '-' : (nota.elegivel ? 'Elegivel' : 'Nao elegivel'), 'Elegibilidade (>=50%)', 'regra do modelo oficial de metas');
  }}
  window._onMetaSaved = renderMetasPanel;
  selColabMetas.addEventListener('change', renderMetasPanel);
  selHorizonte.addEventListener('change', renderMetasPanel);
  renderMetasPanel();
}}
if (sessionStorage.getItem('oneOnOneUnlocked') === '1') initOneOnOne();

// ============================================================
// Aba Gamificacao — protegida por senha (mesmo esquema simples do One-on-One).
// ============================================================
const GAMIFICACAO_PASSWORD = '3300';
function checkGamificacaoPassword() {{
  const val = document.getElementById('gamificacaoPassInput').value;
  if (val === GAMIFICACAO_PASSWORD) {{
    document.getElementById('gamificacaoGate').style.display = 'none';
    document.getElementById('gamificacaoContent').style.display = 'block';
    sessionStorage.setItem('gamificacaoUnlocked', '1');
    initGamificacao();
  }} else {{
    document.getElementById('gamificacaoError').style.display = 'block';
  }}
}}
document.getElementById('gamificacaoPassInput').addEventListener('keydown', e => {{ if (e.key === 'Enter') checkGamificacaoPassword(); }});
if (sessionStorage.getItem('gamificacaoUnlocked') === '1') {{
  document.getElementById('gamificacaoGate').style.display = 'none';
  document.getElementById('gamificacaoContent').style.display = 'block';
}}

let gamificacaoInited = false;
function initGamificacao() {{
  if (gamificacaoInited) return;
  gamificacaoInited = true;
  const selMes = document.getElementById('selMesGamificacao');
  const opcoes = METAS_MESES_12.slice().reverse().map(m => [m.key, m.label]);
  opcoes.push(['3m', 'Soma dos ultimos 3 meses']);
  opcoes.push(['6m', 'Soma dos ultimos 6 meses']);
  populateSelect(selMes, opcoes);

  // Usa a MESMA base da Apuracao de Metas (One-on-One), mas so' as metas TECNICAS (nao entram
  // Comportamental/Gestor aqui), divididas em 3 secoes por nivel (N1/N2/N3) — cada nivel soma
  // apenas os indicadores tecnicos proprios dele, e so' conta niveis que tenham algum lancamento
  // no periodo (niveis sem dado nao aparecem). Meta batida = >=100% de atingimento. Sem expor nome
  // de colaborador individual.
  function renderGamificacao() {{
    const periodo = selMes.value;
    const mesesConsiderados = periodo === '3m' ? METAS_MESES_12.slice(-3) : periodo === '6m' ? METAS_MESES_12.slice(-6) : METAS_MESES_12.filter(m => m.key === periodo);
    const periodoLabel = periodo === '3m' ? 'soma dos ultimos 3 meses' : periodo === '6m' ? 'soma dos ultimos 6 meses' : (METAS_MESES_12.find(m => m.key === periodo)||{{}}).label;

    const porNivel = {{ N1: {{ batidas: 0, total: 0 }}, N2: {{ batidas: 0, total: 0 }}, N3: {{ batidas: 0, total: 0 }} }};
    ROSTER_METAS.forEach(({{nome, nivel}}) => {{
      METAS_TECNICAS_POR_NIVEL[nivel].forEach(indicador => {{
        mesesConsiderados.forEach(m => {{
          const entry = getMetaEntry(nome, indicador, m.key);
          if (!entry) return;
          porNivel[nivel].total++;
          if (entry.v >= 1) porNivel[nivel].batidas++;
        }});
      }});
    }});
    const niveisComDados = Object.entries(porNivel).filter(([,v]) => v.total > 0);
    const somaBatidas = niveisComDados.reduce((s,[,v]) => s + v.batidas, 0);
    const somaTotal = niveisComDados.reduce((s,[,v]) => s + v.total, 0);

    // Media geral dos ultimos 3 meses (independente do periodo selecionado acima — sempre a media
    // "rolante" dos ultimos 3 meses PREENCHIDOS de cada indicador, igual a coluna "Media Ult. 3M"
    // da planilha/aba de Apuracao de Metas), calculada por colaborador x indicador tecnico e depois
    // agregada por nivel.
    function mediaUlt3MPorNivel(nivel) {{
      const medias = [];
      ROSTER_METAS.filter(c => c.nivel === nivel).forEach(({{nome}}) => {{
        METAS_TECNICAS_POR_NIVEL[nivel].forEach(indicador => {{
          const m3 = metaMediaUltimosN(metaSerie(nome, indicador), 3);
          if (m3 !== null) medias.push(m3);
        }});
      }});
      return medias.length ? avg(medias) : null;
    }}
    const mediasNiveis = niveisComDados.map(([nivel]) => mediaUlt3MPorNivel(nivel)).filter(v => v !== null);
    const mediaGeral3M = mediasNiveis.length ? avg(mediasNiveis) : null;

    document.getElementById('kpiGamificacao').innerHTML =
      kpiTileStatic('ok', `${{somaBatidas}} de ${{somaTotal}}`, 'Metas tecnicas batidas (soma geral)', `${{somaTotal ? Math.round(somaBatidas/somaTotal*100) : 0}}% de aproveitamento · ${{periodoLabel}}`) +
      kpiTileStatic('neutral', mediaGeral3M !== null ? `${{Math.round(mediaGeral3M*100)}}%` : '-', 'Media geral — ultimos 3 meses', 'media do percentual de atingimento (nao apenas a contagem de batidas), rolante sobre os ultimos 3 meses preenchidos de cada indicador') +
      kpiTileStatic('neutral', niveisComDados.length, 'Niveis com lancamento', `de N1/N2/N3 — so' metas tecnicas, mesmas da Apuracao de Metas do One-on-One (meta batida = 100% ou mais de atingimento)`);

    document.getElementById('gridGamificacao').innerHTML = niveisComDados.length ? niveisComDados.map(([nivel, v]) => {{
      const porIndicador = {{}};
      ROSTER_METAS.filter(c => c.nivel === nivel).forEach(({{nome}}) => {{
        METAS_TECNICAS_POR_NIVEL[nivel].forEach(indicador => {{
          mesesConsiderados.forEach(m => {{
            const entry = getMetaEntry(nome, indicador, m.key);
            if (!entry) return;
            if (!porIndicador[indicador]) porIndicador[indicador] = {{ batidas: 0, total: 0 }};
            porIndicador[indicador].total++;
            if (entry.v >= 1) porIndicador[indicador].batidas++;
          }});
          const m3 = metaMediaUltimosN(metaSerie(nome, indicador), 3);
          if (m3 !== null) {{
            if (!porIndicador[indicador]) porIndicador[indicador] = {{ batidas: 0, total: 0 }};
            if (!porIndicador[indicador].m3vals) porIndicador[indicador].m3vals = [];
            porIndicador[indicador].m3vals.push(m3);
          }}
        }});
      }});
      const linhas = Object.entries(porIndicador);
      const mediaNivel3M = mediaUlt3MPorNivel(nivel);
      return `<div class="panel">
        <h2>🏆 Metas tecnicas batidas — Nivel ${{nivel}}</h2>
        <div class="panel-sub">${{periodoLabel}} — soma dos colaboradores ${{nivel}}, sem expor nome individual · ${{v.batidas}} de ${{v.total}} (${{v.total ? Math.round(v.batidas/v.total*100) : 0}}%) · media ult. 3M do nivel: ${{mediaNivel3M !== null ? Math.round(mediaNivel3M*100)+'%' : '-'}}</div>
        <table><thead><tr><th>Indicador tecnico</th><th>Meta batida</th><th>Total lancado</th><th>Aproveitamento</th><th>Media Ult. 3M</th></tr></thead>
          <tbody>${{linhas.map(([nome, iv]) => `
            <tr>
              <td>${{esc(nome)}}</td>
              <td>${{iv.batidas}}</td>
              <td>${{iv.total}}</td>
              <td>${{iv.total ? Math.round(iv.batidas/iv.total*100) : 0}}%</td>
              <td>${{iv.m3vals && iv.m3vals.length ? Math.round(avg(iv.m3vals)*100)+'%' : '-'}}</td>
            </tr>`).join('')}}
          </tbody></table>
      </div>`;
    }}).join('') : '<div class="panel"><div class="empty-msg">Nenhum lancamento de meta tecnica na Apuracao de Metas ainda para este periodo</div></div>';
  }}
  selMes.addEventListener('change', renderGamificacao);
  renderGamificacao();
}}
if (sessionStorage.getItem('gamificacaoUnlocked') === '1') initGamificacao();

// ============================================================
// Aba Reuniao Mensal — protegida por senha. Chamados fechados por categoria/mes + SLA mensal.
// Cobre somente os ultimos 3 meses (statusHistories/serie mensal completa nao esta disponivel
// para meses mais antigos que isso no pipeline atual).
// ============================================================
const REUNIAO_MENSAL_PASSWORD = '3300';
function checkReuniaoMensalPassword() {{
  const val = document.getElementById('reuniaoMensalPassInput').value;
  if (val === REUNIAO_MENSAL_PASSWORD) {{
    document.getElementById('reuniaoMensalGate').style.display = 'none';
    document.getElementById('reuniaoMensalContent').style.display = 'block';
    sessionStorage.setItem('reuniaoMensalUnlocked', '1');
    initReuniaoMensal();
  }} else {{
    document.getElementById('reuniaoMensalError').style.display = 'block';
  }}
}}
document.getElementById('reuniaoMensalPassInput').addEventListener('keydown', e => {{ if (e.key === 'Enter') checkReuniaoMensalPassword(); }});
if (sessionStorage.getItem('reuniaoMensalUnlocked') === '1') {{
  document.getElementById('reuniaoMensalGate').style.display = 'none';
  document.getElementById('reuniaoMensalContent').style.display = 'block';
}}

const REUNIAO_MENSAL_CATEGORIAS = ['Bloqueio Sistema', 'Bug', 'Dúvida', 'Melhoria', 'Erro Operacional', 'Terceiros', 'Serviços', 'GNRE Pagamento'];
// "% SLA EmiteAi" (geral) considera todas as categorias EXCETO Servicos (desde 26/10/2026, a pedido da
// gestao) — e' o SLA EmiteAi como um todo. "% SLA
// Suporte" e' um recorte especifico so' das categorias de atendimento direto ao cliente (Bloqueio
// Sistema, Duvida, Erro Operacional, GNRE Pagamento), desconsiderando Bug/Melhoria/Terceiros/
// Servicos — que passam pela fila de Desenvolvimento e tem dinamica de prazo diferente (nao e'
// atendimento puro de Suporte).
const CATEGORIAS_EXCLUIDAS_SLA_SUPORTE = ['Bug', 'Melhoria', 'Terceiros', 'Serviços'];
// SLA EmiteAi: sem Servicos, Melhoria e Terceiros (26/10/2026). "Tempo medio de atendimento" total da tabela: sem Melhoria e Terceiros.
const CATEGORIAS_EXCLUIDAS_SLA_EMITEAI = ['Serviços', 'Melhoria', 'Terceiros'];
const CATEGORIAS_EXCLUIDAS_TEMPO_TOTAL = ['Melhoria', 'Terceiros'];
// Meta de duvidas: baseline historico de 61% (media de ~7 meses, 3535 chamados de duvida). A
// reducao de um mes e' a diferenca em PONTOS PERCENTUAIS absolutos contra o baseline (nao relativa
// ao baseline) — confirmado pelo usuario: "61% e' a media, em janeiro foi 56%, entao tivemos
// reducao de 5%". Ex.: mes com 45% de duvidas -> 61-45 = 16pp de reducao.
// A meta de 20% e' CUMULATIVA ao longo do ano (YTD): o progresso e' a MEDIA da reducao (em pp) de
// todos os meses fechados ate agora (nao o mes mais recente isolado) — bate a meta quando essa
// media for >= 20pp.
const META_DUVIDAS_BASELINE_PCT = 61;
const META_DUVIDAS_REDUCAO_ALVO_PCT = 20;
function reducaoDuvidas(pctAtual) {{
  return Math.round(META_DUVIDAS_BASELINE_PCT - pctAtual);
}}
// Modo de exibicao das colunas de categoria da tabela: 'qtd' = quantidade de chamados fechados;
// 'sla' = % de chamados DAQUELA categoria resolvidos dentro do SLA (mesmo criterio do resto do
// painel: so' chamados com SLA definido, sem reabertura indevida do Azure e sem espera de orgao
// governamental). Sem nenhum chamado com SLA no recorte, a celula mostra '–'.
let reuniaoMensalModo = 'qtd';
function setReuniaoMensalModo(modo) {{
  reuniaoMensalModo = modo;
  document.querySelectorAll('#reuniaoMensalModoToggle button').forEach(b => b.classList.toggle('active', b.dataset.modo === modo));
  if (window._renderTabelaReuniaoMensal) window._renderTabelaReuniaoMensal();
}}
// Tempo medio de atendimento de um recorte (criacao -> resolucao, em horas) — mesmo criterio da
// coluna "Tempo medio de atendimento" da tabela: ignora so' a reabertura indevida do Azure.
function mttrDoRecorte(items) {{
  const validos = items.filter(r => r.createdDate && r.resolvedIn);
  return {{ mttrH: avg(validos.map(r => (parseDt(r.resolvedIn) - parseDt(r.createdDate)) / 3600000)), n: validos.length }};
}}
// Pesquisa de satisfacao do CHAMADO (Movidesk): resposta 'positiva' conforme o tipo — satisfeito (1),
// faces 4-5, NPS 9-10 (promotor), sim (1). Junta pelo id do chamado (1 resposta por chamado; a ultima vale).
// Mapa montado sob demanda (pode ser chamado por abas que iniciam antes desta linha executar).
function pesquisaPorChamado(id) {{
  if (!window._pesquisaMapa) {{
    window._pesquisaMapa = {{}};
    PESQUISA_MOVIDESK.forEach(r => {{ window._pesquisaMapa[r[0]] = r; }});
  }}
  return window._pesquisaMapa[id];
}}
function respostaPositiva(tipo, valor) {{
  if (tipo === 1 || tipo === 4) return valor === 1;
  if (tipo === 2) return valor >= 4;
  if (tipo === 3) return valor >= 9;
  return null;
}}
// Meta de felicidade: 95% de respostas positivas na pesquisa de satisfacao. Quantas respostas positivas a mais
// (sem nenhuma negativa nova) levam p/n a 95%: (p+x)/(n+x) >= 0,95  =>  x >= 19n - 20p.
const FEL_META = 95;
let felCat = '__geral';
function setFelCat(v) {{ felCat = v; if (window._renderGrafFel) window._renderGrafFel(); }}
function setMelFiltro() {{ if (window._renderMelhorar) window._renderMelhorar(); }}
function felNecessarias(p, n) {{ return Math.max(0, 19 * n - 20 * p); }}
// Tempo de atendimento (criacao -> resolucao, em horas) ate o qual os chamados avaliados JA chegaram a 95% de respostas positivas:
// ordena os chamados avaliados do mais rapido ao mais lento e acha o maior corte em que o acumulado ainda e' >= 95% (minimo de 5
// respostas). E' uma estimativa com os dados do ano. Sem corte = null.
function tempoMetaFelicidade(items) {{
  const pares = items.filter(r => r.createdDate && r.resolvedIn && pesquisaPorChamado(r.id) && respostaPositiva(pesquisaPorChamado(r.id)[1], pesquisaPorChamado(r.id)[2]) !== null)
    .map(r => ({{ h: (parseDt(r.resolvedIn) - parseDt(r.createdDate)) / 3600000, p: respostaPositiva(pesquisaPorChamado(r.id)[1], pesquisaPorChamado(r.id)[2]) }}))
    .sort((a, b) => a.h - b.h);
  // cortes de tempo em horas (1h ... 30 dias): vale o MAIOR corte com pelo menos 8 chamados avaliados ate ele e >= 95% de positivas
  let melhor = null;
  [1, 2, 4, 8, 12, 24, 36, 48, 72, 96, 120, 168, 240, 360, 720].forEach(c => {{
    const ate = pares.filter(x => x.h <= c);
    if (ate.length >= 8 && ate.filter(x => x.p).length / ate.length >= FEL_META / 100) melhor = {{ h: c, n: ate.length }};
  }});
  return melhor;
}}
// SLA necessario: entre os chamados avaliados com SLA, x = % de positivas dos que sairam NO prazo e y = % dos que sairam FORA.
// Misturando p no prazo: p*x + (1-p)*y = 95%  =>  p = (95 - y) / (x - y). So' existe se x >= 95 (no prazo o cliente fica feliz);
// senao o prazo, sozinho, nao leva a 95%. Minimo de 3 chamados em cada grupo.
function slaMetaFelicidade(items) {{
  const av = items.filter(r => entraSla(r) && pesquisaPorChamado(r.id) && respostaPositiva(pesquisaPorChamado(r.id)[1], pesquisaPorChamado(r.id)[2]) !== null);
  const dentro = av.filter(r => slaNoPrazo(r)), fora = av.filter(r => !slaNoPrazo(r));
  const taxa = arr => arr.filter(r => respostaPositiva(pesquisaPorChamado(r.id)[1], pesquisaPorChamado(r.id)[2])).length / arr.length * 100;
  if (dentro.length < 3) return null;
  const x = taxa(dentro), y = fora.length >= 3 ? taxa(fora) : null;
  if (x < FEL_META) return {{ pct: null, x: x, y: y, nIn: dentro.length, nOut: fora.length }};
  if (y === null || y >= FEL_META) return {{ pct: 0, x: x, y: y, nIn: dentro.length, nOut: fora.length }};
  return {{ pct: Math.min(100, Math.max(0, Math.ceil((FEL_META - y) / (x - y) * 100))), x: x, y: y, nIn: dentro.length, nOut: fora.length }};
}}
// Quando nenhum corte de tempo chega a 95%, mostra o teto: a melhor faixa de tempo (>= 8 avaliados) e o % de felizes nela.
function tetoTempoFelicidade(items) {{
  const pares = items.filter(r => r.createdDate && r.resolvedIn && pesquisaPorChamado(r.id) && respostaPositiva(pesquisaPorChamado(r.id)[1], pesquisaPorChamado(r.id)[2]) !== null)
    .map(r => ({{ h: (parseDt(r.resolvedIn) - parseDt(r.createdDate)) / 3600000, p: respostaPositiva(pesquisaPorChamado(r.id)[1], pesquisaPorChamado(r.id)[2]) }}));
  let teto = null;
  [1, 2, 4, 8, 12, 24, 36, 48, 72, 96, 120, 168, 240, 360, 720].forEach(c => {{
    const ate = pares.filter(x => x.h <= c);
    if (ate.length < 8) return;
    const pct = ate.filter(x => x.p).length / ate.length * 100;
    if (!teto || pct >= teto.pct) teto = {{ pct: pct, h: c, n: ate.length }};
  }});
  return teto;
}}
// Meta do MES: usa as respostas do proprio mes quando ha o suficiente; senao, o historico do ano da categoria (metaAno).
// A meta (tempo e SLA para 95%) e' calculada uma vez por categoria com as MEDIAS dos meses (metaMediasFelicidade); aqui so' troca
// a base "felizes" pelo proprio mes quando ele tem chamados felizes.
function metaFelicidadeMes(itensMes, metaCat) {{
  const a = metaCat || {{}};
  return {{ t: a.t, s: a.s, why: a.why, fe: felizesDoRecorte(itensMes) || a.fe }};
}}
// Meta por MEDIAS dos meses (pedido da gestao): para cada mes da categoria pega satisfacao, SLA e tempo medio. A media dos meses
// com satisfacao >= 95% (hi) e a dos < 95% (lo) formam uma reta; o valor para 95% e' o ponto da reta em 95%:
//   x95 = xLo + (95 - satLo) * (xHi - xLo) / (satHi - satLo).   Sem mes >= 95% (ou sem < 95%), usa a reta de minimos quadrados dos meses.
// SLA so' faz sentido se mais SLA = mais satisfacao (reta crescente); tempo, se menos tempo = mais satisfacao (reta decrescente).
// Conta proporcional (pedido da gestao): se com SLA de 36% a satisfacao e' 60%, para chegar a 95% o SLA teria de ser 36 x 95 / 60 = 57%.
// O tempo segue a mesma proporcao ao contrario: tempo x satisfacao / 95. Satisfacao ja >= 95%: o valor atual ja basta.
function felizProp(sat, sla, h) {{
  const out = {{ t: null, s: null, why: {{ t: '', s: '' }} }};
  if (sat === null || sat === undefined || sat <= 0) {{ out.why.t = out.why.s = 'sem satisfacao no mes'; return out; }}
  if (sla !== null && sla !== undefined) {{
    const v = sat >= FEL_META ? sla : Math.ceil(sla * FEL_META / sat);
    if (v > 100) out.why.s = 'so\' o SLA nao chega (daria ' + v + '%)';
    else out.s = {{ pct: v, det: sat >= FEL_META ? 'satisfacao ja >= ' + FEL_META + '%' : sla + '% x ' + FEL_META + ' / ' + Math.round(sat) + '%' }};
  }} else out.why.s = 'sem SLA no mes';
  if (h !== null && h !== undefined) out.t = {{ h: sat >= FEL_META ? h : h * sat / FEL_META, det: sat >= FEL_META ? 'satisfacao ja >= ' + FEL_META + '%' : fmtH(h) + ' x ' + Math.round(sat) + '% / ' + FEL_META }};
  else out.why.t = 'sem tempo no mes';
  return out;
}}
function metaPorMedias(pts, k) {{
  const v = pts.filter(p => p[k] !== null && p[k] !== undefined && p.sat !== null);
  if (v.length < 2) return {{ erro: 'poucos meses com pesquisa' }};
  const hi = v.filter(p => p.sat >= FEL_META), lo = v.filter(p => p.sat < FEL_META);
  const med = (arr, f) => arr.reduce((t, p) => t + f(p), 0) / arr.length;
  let x95 = null, met = '', det = '', incl = 0;
  if (hi.length && lo.length) {{
    const xHi = med(hi, p => p[k]), xLo = med(lo, p => p[k]), sHi = med(hi, p => p.sat), sLo = med(lo, p => p.sat);
    if (xHi === xLo || sHi === sLo) return {{ erro: 'meses acima e abaixo de 95% com o mesmo valor' }};
    incl = (sHi - sLo) / (xHi - xLo);
    x95 = xLo + (FEL_META - sLo) / incl;
    met = 'medias'; det = hi.length + ' mes(es) >= ' + FEL_META + '% (media ' + sHi.toFixed(0) + '%, valor medio ' + xHi.toFixed(k === 'sla' ? 0 : 1) + (k === 'sla' ? '%' : 'h') + ') e ' + lo.length + ' < ' + FEL_META + '% (media ' + sLo.toFixed(0) + '%, valor medio ' + xLo.toFixed(k === 'sla' ? 0 : 1) + (k === 'sla' ? '%' : 'h') + ')';
  }} else {{
    if (v.length < 3) return {{ erro: 'poucos meses com pesquisa' }};
    const n = v.length, sx = med(v, p => p[k]) * n, sy = med(v, p => p.sat) * n, sxx = v.reduce((t, p) => t + p[k] * p[k], 0), sxy = v.reduce((t, p) => t + p[k] * p.sat, 0);
    const den = n * sxx - sx * sx;
    if (den === 0) return {{ erro: 'sem variacao entre os meses' }};
    incl = (n * sxy - sx * sy) / den;
    if (incl === 0) return {{ erro: 'sem relacao com a satisfacao' }};
    x95 = ((sy - incl * sx) / n * -1 + FEL_META) / incl;
    met = 'reta'; det = 'reta dos ' + n + ' meses (' + (hi.length ? 'nenhum mes abaixo de ' : 'nenhum mes chegou a ') + FEL_META + '%)';
  }}
  if (k === 'sla' && incl <= 0) return {{ erro: 'nos meses, mais SLA nao trouxe mais satisfacao' }};
  if (k === 'h' && incl >= 0) return {{ erro: 'nos meses, menos tempo nao trouxe mais satisfacao' }};
  return {{ x95: x95, met: met, det: det, n: v.length }};
}}
function metaMediasFelicidade(pts, itensAno) {{
  const fe = felizesDoRecorte(itensAno);
  const rs = metaPorMedias(pts, 'sla'), rt = metaPorMedias(pts, 'h');
  const out = {{ t: null, s: null, why: {{ t: '', s: '' }}, fe: fe }};
  if (rs.erro) out.why.s = 'sem meta (' + rs.erro + ')';
  else if (rs.x95 > 100) out.why.s = 'so\' o SLA nao chega a ' + FEL_META + '% (daria ' + Math.round(rs.x95) + '%)';
  else out.s = {{ pct: Math.max(0, Math.ceil(rs.x95)), n: rs.n, met: rs.met, det: rs.det }};
  if (rt.erro) out.why.t = 'sem meta (' + rt.erro + ')';
  else if (rt.x95 <= 0) out.why.t = 'so\' o tempo nao chega a ' + FEL_META + '%';
  else out.t = {{ h: rt.x95, n: rt.n, met: rt.met, det: rt.det }};
  return out;
}}
// Base de comparacao: os chamados em que o cliente FICOU FELIZ (resposta positiva) — tempo medio de atendimento deles e % que saiu no prazo.
function felizesDoRecorte(items) {{
  const av = items.filter(r => r.createdDate && r.resolvedIn && pesquisaPorChamado(r.id) && respostaPositiva(pesquisaPorChamado(r.id)[1], pesquisaPorChamado(r.id)[2]) === true);
  if (!av.length) return null;
  const hs = av.map(r => (parseDt(r.resolvedIn) - parseDt(r.createdDate)) / 3600000);
  const comSla = av.filter(r => entraSla(r));
  const no = comSla.filter(r => slaNoPrazo(r)).length;
  return {{ h: avg(hs), n: av.length, sla: comSla.length ? Math.round(no / comSla.length * 100) : null }};
}}
function metaFelicidade(items) {{ const t = tempoMetaFelicidade(items); return {{ t: t, s: slaMetaFelicidade(items), tt: t ? null : tetoTempoFelicidade(items), fe: felizesDoRecorte(items) }}; }}
function pesquisaDoRecorte(items) {{
  const comResposta = items.filter(r => pesquisaPorChamado(r.id));
  const avaliadas = comResposta.filter(r => respostaPositiva(pesquisaPorChamado(r.id)[1], pesquisaPorChamado(r.id)[2]) !== null);
  const positivas = avaliadas.filter(r => respostaPositiva(pesquisaPorChamado(r.id)[1], pesquisaPorChamado(r.id)[2])).length;
  return {{ n: avaliadas.length, positivas, total: items.length, pct: avaliadas.length ? positivas / avaliadas.length * 100 : null,
           taxa: items.length ? avaliadas.length / items.length * 100 : null, itens: comResposta }};
}}
// NPS (Sensedata) dos meses AAAA-MM informados: promotores (9-10) - detratores (0-6), em pontos (-100 a +100).
function npsDosMeses(yms) {{
  const sel = ((SENSEDATA_NPS && SENSEDATA_NPS.respostas) || []).filter(r => yms.indexOf(r.m) !== -1);
  if (!sel.length) return null;
  const prom = sel.filter(r => r.s >= 9).length, det = sel.filter(r => r.s <= 6).length;
  return {{ nps: Math.round((prom - det) / sel.length * 100), n: sel.length, prom, neu: sel.length - prom - det, det,
           media: sel.reduce((a, r) => a + r.s, 0) / sel.length }};
}}
function slaDoRecorte(items) {{
  const comSla = items.filter(r => entraSla(r));
  const noPrazo = comSla.filter(r => slaNoPrazo(r)).length;
  return {{ pct: comSla.length ? Math.round(noPrazo / comSla.length * 100) : null, noPrazo, comSla: comSla.length }};
}}
let reuniaoMensalInited = false;
// ============================================================
// Emissoes x Chamados: volume de documentos emitidos (CT-e + NFS-e + Sistemico + GNRE; MDF-e fica de
// fora) contra chamados ABERTOS (Suporte, sem Cancelados), sempre o periodo de 2026 vs o MESMO periodo
// de 2025. Clientes = CNPJ matriz distintos com alguma emissao no periodo. Visoes: mes, trimestre
// (so' trimestres completos) e YTD (jan ate o ultimo mes com emissao).
// ============================================================
let emissoesModo = 'mes';
function setEmissoesModo(modo) {{
  emissoesModo = modo;
  document.querySelectorAll('#emissoesModoToggle button').forEach(b => b.classList.toggle('active', b.dataset.modo === modo));
  renderEmissoes();
}}
function agregaEmissoes(keys) {{
  const meses = (EMISSOES && EMISSOES.meses) || {{}};
  const o = {{ cte: 0, nfse: 0, sistemico: 0, gnre: 0, ciot: 0, chamados: 0, chamadosCompleto: true, emissaoCompleta: true }};
  const clientes = new Set();
  keys.forEach(k => {{
    const e = meses[k];
    if (!e) o.emissaoCompleta = false;
    if (e) {{
      o.cte += e.cte; o.nfse += e.nfse; o.sistemico += e.sistemico; o.gnre += e.gnre; o.ciot += (e.ciot || 0);
      (e.clientes || []).forEach(c => clientes.add(c));
    }}
    if (CHAMADOS_ABERTOS[k] === undefined) o.chamadosCompleto = false; else o.chamados += CHAMADOS_ABERTOS[k];
  }});
  o.total = o.cte + o.nfse + o.sistemico + o.gnre + o.ciot; // CIOT so' existe a partir de 2026 (2025 = 0)
  o.clientes = clientes.size;
  o.chamadosOk = o.chamadosCompleto && o.chamados > 0;
  o.docsPorChamado = o.chamadosOk ? o.total / o.chamados : null;
  o.chamadosPorCliente = o.chamadosOk && o.clientes ? o.chamados / o.clientes : null;
  return o;
}}
function renderEmissoes() {{
  const box = document.getElementById('tabelaEmissoes');
  const sub = document.getElementById('emissoesSub');
  const meses = (EMISSOES && EMISSOES.meses) || {{}};
  const keys26 = Object.keys(meses).filter(k => k.startsWith('2026-')).sort();
  if (!keys26.length) {{
    sub.textContent = '';
    box.innerHTML = '<div style="color:var(--text3); padding:14px;">Sem dados de emissao carregados (emissoes_mensal.json).</div>';
    return;
  }}
  const ultimoMes = Number(keys26[keys26.length - 1].slice(5));
  // Meses posteriores ao ultimo com emissao entram na visao Mensal so' com os chamados (emissoes em branco).
  const keysCham26 = Object.keys(CHAMADOS_ABERTOS).filter(k => k.startsWith('2026-')).sort();
  const ultimoMesChamados = Math.max(ultimoMes, keysCham26.length ? Number(keysCham26[keysCham26.length - 1].slice(5)) : 0);
  const NOMES = ['Janeiro','Fevereiro','Marco','Abril','Maio','Junho','Julho','Agosto','Setembro','Outubro','Novembro','Dezembro'];
  const mk = (ano, m) => `${{ano}}-${{String(m).padStart(2, '0')}}`;
  const periodo = (titulo, mesesNum, detalhaMeses) => ({{
    titulo, a26: agregaEmissoes(mesesNum.map(m => mk(2026, m))), a25: agregaEmissoes(mesesNum.map(m => mk(2025, m))),
    meses: detalhaMeses ? mesesNum.map(m => ({{ nome: NOMES[m-1], a26: agregaEmissoes([mk(2026, m)]), a25: agregaEmissoes([mk(2025, m)]) }})) : [],
    semEmissao: mesesNum.some(m => m > ultimoMes),
  }});
  const periodos = [];
  if (emissoesModo === 'mes') {{
    for (let m = 1; m <= ultimoMesChamados; m++) periodos.push(periodo(NOMES[m-1], [m], false));
  }} else if (emissoesModo === 'tri') {{
    for (let q = 1; q <= 4 && q * 3 <= ultimoMes; q++) periodos.push(periodo(`Q${{q}} · ${{NOMES[q*3-3].slice(0,3)}} a ${{NOMES[q*3-1].slice(0,3)}}`, [q*3-2, q*3-1, q*3], true));
  }} else if (emissoesModo === 'ytdmm') {{
    for (let m = 1; m <= ultimoMes; m++) periodos.push(periodo(m === 1 ? NOMES[0] : `Jan a ${{NOMES[m-1].slice(0,3)}}`, Array.from({{length: m}}, (_, i) => i + 1), false));
  }} else {{
    periodos.push(periodo(`YTD · ${{NOMES[0].slice(0,3)}} a ${{NOMES[ultimoMes-1].slice(0,3)}}`, Array.from({{length: ultimoMes}}, (_, i) => i + 1), false));
  }}
  const fmt = n => (n === null || n === undefined) ? '–' : Math.round(n).toLocaleString('pt-BR');
  const fmt1 = n => (n === null || n === undefined) ? '–' : n.toLocaleString('pt-BR', {{ minimumFractionDigits: 1, maximumFractionDigits: 1 }});
  // Colunas que dependem dos chamados / das emissoes: '–' quando algum mes do periodo ainda nao foi carregado.
  const DEPENDE_CHAMADOS = ['chamados', 'docsPorChamado', 'chamadosPorCliente'];
  const DEPENDE_EMISSAO = ['cte', 'nfse', 'sistemico', 'gnre', 'ciot', 'total', 'docsPorChamado', 'chamadosPorCliente', 'clientes'];
  const valor = (a, key) => ((DEPENDE_CHAMADOS.indexOf(key) !== -1 && !a.chamadosCompleto) || (DEPENDE_EMISSAO.indexOf(key) !== -1 && !a.emissaoCompleta)) ? null : a[key];
  // Variacao % de 2026 sobre 2025. bomSobe: true = subir e' bom (verde), false = subir e' ruim (vermelho).
  const varTxt = (a, b, bomSobe) => {{
    if (a === null || b === null || !b) return '<span style="color:var(--text3);">–</span>';
    const v = (a / b - 1) * 100;
    const cor = Math.abs(v) < 0.5 ? 'var(--text3)' : ((v > 0) === bomSobe ? 'var(--ok)' : 'var(--danger)');
    return `<span style="color:${{cor}}; font-weight:700;">${{v > 0 ? '+' : ''}}${{Math.round(v).toLocaleString('pt-BR')}}%</span>`;
  }};
  // Linhas de cada periodo: [rotulo, chave, formatador, subir e' bom?, estilo]
  const LINHAS = [
    ['Total CT-e', 'cte', fmt, true, ''],
    ['Total NFS-e', 'nfse', fmt, true, ''],
    ['Sistêmico', 'sistemico', fmt, true, ''],
    ['Total GNRE', 'gnre', fmt, true, ''],
    ['Total CIOT', 'ciot', fmt, true, ''],
    ['Total de documentos', 'total', fmt, true, 'font-weight:700; border-top:1px solid var(--panel-border);'],
    ['Chamados abertos', 'chamados', fmt, false, 'border-top:1px solid var(--panel-border);'],
    ['Documentos por chamado', 'docsPorChamado', fmt, true, ''],
    ['Chamados por cliente', 'chamadosPorCliente', fmt1, false, ''],
    ['Número de clientes', 'clientes', fmt, true, ''],
  ];
  const cel = (a, key, f) => {{
    const v = valor(a, key);
    const tip = v === null ? ` title="${{DEPENDE_EMISSAO.indexOf(key) !== -1 && !a.emissaoCompleta ? 'Emissoes deste periodo ainda nao carregadas' : 'Chamados abertos deste periodo ainda nao carregados do Movidesk'}}"` : '';
    // CIOT nao existia em 2025: zero vira '–' (e a variacao tambem, pois nao ha base de comparacao)
    if (key === 'ciot' && v === 0) return '<td class="num" style="color:var(--text3);" title="CIOT nao existia neste periodo">–</td>';
    return `<td class="num"${{tip}}>${{f(v)}}</td>`;
  }};
  const linha = (rotulo, key, f, bomSobe, estilo, p) => {{
    // mes sem emissao (parcial): nao compara chamados contra o mes cheio do ano anterior
    const a26v = (key === 'chamados' && !p.a26.emissaoCompleta) ? null : valor(p.a26, key);
    return `<tr style="${{estilo}}"><td>${{rotulo}}</td>${{cel(p.a25, key, f)}}${{cel(p.a26, key, f)}}<td class="num">${{varTxt(a26v, valor(p.a25, key), bomSobe)}}</td></tr>`;
  }};
  const linhaMes = (m) => `<tr class="mes-detalhe"><td>↳ ${{m.nome}}</td>${{cel(m.a25, 'total', fmt)}}${{cel(m.a26, 'total', fmt)}}<td class="num">${{varTxt(valor(m.a26, 'total'), valor(m.a25, 'total'), true)}}</td></tr>`;
  if (emissoesModo === 'ytdmm') {{
    const grupos = [['Documentos emitidos', 'total', fmt, true], ['Chamados abertos', 'chamados', fmt, false], ['Documentos por chamado', 'docsPorChamado', fmt, true], ['Chamados por cliente', 'chamadosPorCliente', fmt1, false]];
    const trio = (p, key, f, bom) => `<td class="num">${{f(valor(p.a25, key))}}</td><td class="num">${{f(valor(p.a26, key))}}</td><td class="num">${{varTxt(valor(p.a26, key), valor(p.a25, key), bom)}}</td>`;
    sub.textContent = 'Acumulado do ano até cada mês (jan até o mês) contra o mesmo acumulado de 2025.';
    box.innerHTML = `<div style="overflow-x:auto;"><table class="no-sort"><thead><tr><th rowspan="2">Acumulado</th>${{grupos.map(g => `<th colspan="3" style="text-align:center; border-left:1px solid var(--panel-border);">${{g[0]}}</th>`).join('')}}</tr>
      <tr>${{grupos.map(() => '<th class="num" style="border-left:1px solid var(--panel-border);">2025</th><th class="num">2026</th><th class="num">Var.</th>').join('')}}</tr></thead>
      <tbody>${{periodos.map(p => `<tr><td>${{p.titulo}}</td>${{grupos.map(g => trio(p, g[1], g[2], g[3])).join('')}}</tr>`).join('')}}</tbody></table></div>`;
    return;
  }}
  const cards = periodos.map(p => {{
    const corpo = LINHAS.map(l => {{
      const base = linha(l[0], l[1], l[2], l[3], l[4], p);
      return (l[1] === 'total' && p.meses.length) ? base + p.meses.map(linhaMes).join('') : base;
    }}).join('');
    const sufixo = p.semEmissao ? ' <span style="font-weight:400; color:var(--text3); font-size:11px;">(sem emissões; chamados parciais)</span>' : '';
    return `<div class="emis-card"><div class="emis-card-title">${{esc(p.titulo)}}${{sufixo}}</div>
      <table><thead><tr><th></th><th class="num">2025</th><th class="num">2026</th><th class="num">Variação</th></tr></thead><tbody>${{corpo}}</tbody></table></div>`;
  }}).join('');
  box.innerHTML = `<div class="emis-grid">${{cards}}</div>`;
  const faltando = periodos.some(p => !p.a25.chamadosCompleto || !p.a26.chamadosCompleto);
  const fonte = EMISSOES.fonte ? ` Fonte das emissões: ${{EMISSOES.fonte}}.` : '';
  sub.innerHTML = `Total de documentos = CT-e + NFS-e + Sistêmico + GNRE + CIOT (sem MDF-e; o CIOT só existe a partir de 2026). Chamados = abertos no período pelo Suporte, sem cancelados. Clientes = CNPJs com emissão no período. Emissões até ${{NOMES[ultimoMes-1].toLowerCase()}}/2026.${{esc(fonte)}}` +
    (faltando ? ' Chamados de alguns meses ainda estão sendo carregados do Movidesk ("–" até concluir).' : '');
}}
// ============================================================
// Gestao Semanal - Melhorias: acompanhamento do fluxo de melhorias (reuniao de alinhamento de quarta 14:00 com Produto).
// Etapas: Em atendimento N1 -> Aguardando validacao do N2 (Em atendimento - N2) -> Aguardando reuniao de alinhamento
// (TUDO que esta em 'Refinamento Suporte Melhoria'; tag 'Aprovado PO' = vai pro roadmap, aguardando data pra informar o
// cliente) -> Aguardando estimativa tecnica (Refinamento + tag 'Estimativa Tecnica' + Previsao de solucao preenchida)
// -> Aguardando orcamento (Em atendimento - CS + tags Estimativa Tecnica e Estimativa Comercial).
// Quando a data chega, vai no campo 'Previsao de solucao' (slaSolutionDate) e o chamado muda pra 'Aguardando Desenvolvimento'.
// ============================================================
const GM_ST_REFINAMENTO = 'Refinamento Suporte Melhoria';
const GM_ST_DEV = 'Aguardando Desenvolvimento';
const GM_COLS = [
  {{k: 'n1', t: 'Em atendimento N1', who: "Status 'Em atendimento' + categoria Melhoria"}},
  {{k: 'n2', t: 'Aguardando validação do N2', who: "Status 'Em atendimento - N2' + categoria Melhoria"}},
  {{k: 'refina', t: 'Aguardando reunião de alinhamento', who: "'Refinamento Suporte Melhoria' (menos os que já têm tag Estimativa Técnica + Previsão de solução) · quarta 14:00 com Produto · selo Aprovado PO = roadmap, aguardando data pro cliente", key: true}},
  {{k: 'tec', t: 'Aguardando estimativa técnica', who: "'Refinamento Suporte Melhoria' + tag Estimativa Técnica + Previsão de solução preenchida"}},
  {{k: 'orc', t: 'Aguardando orçamento', who: "'Em atendimento - CS' + tags Estimativa Técnica e Estimativa Comercial"}},
];
const GM_LIM = 8;
let gmAbertos = {{}};
let gmSub = 'acomp';

function gmTagTem(t, prefixo) {{ return (t.tags || []).some(tg => (tg || '').toLowerCase().indexOf(prefixo) !== -1); }}
function gmEtapa(t) {{
  if (t.status === GM_ST_REFINAMENTO) return (gmTagTem(t, 'estimativa t') && t._sla) ? 'tec' : 'refina';
  if (t.status === 'Em atendimento - N2') return 'n2';
  if (t.status === 'Em atendimento') return 'n1';
  if (t.status === 'Em atendimento - CS' && gmTagTem(t, 'estimativa t') && gmTagTem(t, 'estimativa c')) return 'orc';
  return null;
}}
function gmMelhorias() {{ return TICKETS.filter(t => t.category === 'Melhoria'); }}
function gmDiasParado(t) {{ return t._hoursSinceUpdate === null ? 0 : t._hoursSinceUpdate / 24; }}
function gmDiasAberto(t) {{ return t._hoursOpen === null ? 0 : t._hoursOpen / 24; }}
// dias na etapa (status) atual: a ultima mudanca pro status atual no historico; cai pra ultima atualizacao.
function gmDiasNaEtapa(t) {{
  const hs = (t.statusHistories || []).filter(h => h.status === t.status && h.changedDate);
  if (hs.length) {{
    const d = parseDt(hs[hs.length - 1].changedDate);
    if (d) return Math.max(0, (NOW - d) / 864e5);
  }}
  return gmDiasParado(t);
}}
function gmCor(d) {{ return d > 15 ? 'danger' : d > 7 ? 'warn' : 'ok'; }}
function gmFmtData(d) {{ const s = brasiliaDateStr(d); return s.slice(8, 10) + '/' + s.slice(5, 7) + '/' + s.slice(0, 4); }}
function gmFmtDataHora(iso) {{
  const d = parseDt(iso); if (!d) return '';
  const b = new Date(d.getTime() - 3 * 3600000).toISOString();
  return b.slice(8, 10) + '/' + b.slice(5, 7) + ' ' + b.slice(11, 16);
}}
function gmSelos(t) {{
  let h = '';
  if (gmTagTem(t, 'aprovado po')) h += ' <span class="gm-selo gm-ok">Aprovado PO</span>';
  if (gmTagTem(t, 'estimativa t')) h += ' <span class="gm-selo gm-info">Estimativa Técnica</span>';
  if (gmTagTem(t, 'estimativa c')) h += ' <span class="gm-selo gm-info">Estimativa Comercial</span>';
  return h;
}}
function gmComentario(t, max) {{
  const lc = t.lastComment;
  if (!lc || !lc.createdDate) return '<span style="color:var(--text3);">—</span>';
  const txt = (lc.description || '').replace(/\s+/g, ' ').trim();
  return `<div title="${{esc(txt)}}"><span style="color:var(--text3); font-size:11px;">${{gmFmtDataHora(lc.createdDate)}}${{lc.type === 2 ? ' · interno' : ''}}</span><br>${{esc(txt.slice(0, max || 140))}}${{txt.length > (max || 140) ? '…' : ''}}</div>`;
}}
function gmDias(n) {{ return Math.round(n).toLocaleString('pt-BR') + ' d'; }}
function gmMediana(v) {{ if (!v.length) return null; const s = v.slice().sort((a, b) => a - b); const m = Math.floor(s.length / 2); return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; }}
function gmMedia(v) {{ return v.length ? v.reduce((a, b) => a + b, 0) / v.length : null; }}
function gmFmtN(v) {{ return v === null ? '–' : gmDias(v); }}

function setGmSub(sub) {{
  gmSub = sub;
  document.querySelectorAll('#gmSubToggle button').forEach(b => b.classList.toggle('active', b.dataset.sub === sub));
  document.getElementById('gmAcomp').style.display = sub === 'acomp' ? '' : 'none';
  document.getElementById('gmIndic').style.display = sub === 'indic' ? '' : 'none';
}}

function gmKpi(valor, rotulo, cls, onclick) {{
  return `<div class="kpi ${{cls || ''}}" tabindex="0" role="button" onclick="${{onclick || ''}}"><div class="value">${{valor}}</div><div class="label">${{rotulo}}</div></div>`;
}}
function gmScroll(id) {{ const el = document.getElementById(id); if (el) el.scrollIntoView({{behavior: 'smooth', block: 'start'}}); }}

function renderGestaoMelhorias() {{
  const todas = gmMelhorias();
  todas.forEach(t => {{ t._gmE = gmEtapa(t); }});
  const por = k => todas.filter(t => t._gmE === k);
  const comPrev = todas.filter(t => t._sla).sort((a, b) => a._sla - b._sla);
  const vencidas = comPrev.filter(t => t._sla < NOW);
  const prox7 = comPrev.filter(t => t._sla >= NOW && (t._sla - NOW) / 864e5 <= 7);
  const refina = por('refina');
  const aprovPO = refina.filter(t => gmTagTem(t, 'aprovado po'));

  // ---------- KPIs
  document.getElementById('gmKpis').innerHTML =
    gmKpi(por('n1').length, 'Em atendimento N1', '', "gmScroll('gmKanbanBox')") +
    gmKpi(por('n2').length, 'Aguardando validação do N2', '', "gmScroll('gmKanbanBox')") +
    gmKpi(refina.length, `Aguardando reunião de alinhamento<br><span style="font-size:10.5px;">${{aprovPO.length}} já com Aprovado PO</span>`, '', "gmScroll('gmReuniaoBox')") +
    gmKpi(por('tec').length, 'Aguardando estimativa técnica', '', "gmScroll('gmKanbanBox')") +
    gmKpi(por('orc').length, 'Aguardando orçamento', '', "gmScroll('gmKanbanBox')") +
    gmKpi(prox7.length, 'Vencem em até 7 dias', prox7.length ? 'warn' : '', "gmScroll('gmVencBox')") +
    gmKpi(vencidas.length, 'Previsão vencida', vencidas.length ? 'danger' : '', "gmScroll('gmVencBox')");

  // ---------- Proximos vencimentos
  const linhasV = comPrev.map(t => {{
    const dd = (t._sla - NOW) / 864e5;
    const pill = dd < 0 ? `<span class="gm-selo gm-bad">vencida há ${{gmDias(-dd)}}</span>` : `<span class="gm-selo ${{dd <= 7 ? 'gm-warn' : 'gm-ok'}}">em ${{gmDias(dd)}}</span>`;
    return `<tr><td style="white-space:nowrap; font-weight:600;">${{gmFmtData(t._sla)}}</td><td style="text-align:center;">${{pill}}</td>
      <td class="col-id">${{ticketLink(t.id, t.protocol)}}</td><td class="col-subject">${{esc((t.subject || '').slice(0, 70))}}${{gmSelos(t)}}</td>
      <td class="col-team">${{esc(t.clientOrg || '-')}}</td><td class="col-status">${{esc(t.status)}}</td><td style="min-width:260px; font-size:11.5px;">${{gmComentario(t)}}</td></tr>`;
  }}).join('') || '<tr><td colspan="7" class="empty-msg">Nenhuma melhoria com Previsão de solução preenchida ainda.</td></tr>';
  document.getElementById('gmVencBox').innerHTML = `<h2>📅 Próximos vencimentos — Previsão de solução</h2>
    <div class="panel-sub">Melhorias abertas com o campo <b>Previsão de solução</b> preenchido, da data mais próxima para a mais distante. Depois de receber a data (com o número da melhoria associado), o chamado vai para Aguardando Desenvolvimento.</div>
    <table><thead><tr><th>Previsão</th><th>Prazo</th><th>Chamado</th><th>Melhoria</th><th>Cliente</th><th>Status</th><th>Último comentário</th></tr></thead><tbody>${{linhasV}}</tbody></table>`;

  // ---------- Lista para Produto avaliar (reuniao de quarta)
  const linhasR = refina.slice().sort((a, b) => gmDiasAberto(b) - gmDiasAberto(a)).map(t => `<tr>
      <td class="col-id">${{ticketLink(t.id, t.protocol)}}</td><td class="col-subject">${{esc((t.subject || '').slice(0, 70))}}${{gmSelos(t)}}</td>
      <td class="col-team">${{esc(t.clientOrg || '-')}}</td><td class="col-team">${{esc(t.ownerTeam || '-')}}</td>
      <td style="text-align:right;">${{gmDias(gmDiasAberto(t))}}</td><td style="text-align:right;" class="gm-t-${{gmCor(gmDiasNaEtapa(t))}}">${{gmDias(gmDiasNaEtapa(t))}}</td>
      <td style="min-width:260px; font-size:11.5px;">${{gmComentario(t)}}</td></tr>`).join('') || '<tr><td colspan="7" class="empty-msg">Nenhuma melhoria aguardando a reunião.</td></tr>';
  document.getElementById('gmReuniaoBox').innerHTML = `<h2>🗓️ Lista para Produto avaliar — reunião de alinhamento (quartas, 14:00)</h2>
    <div class="panel-sub">Todos os chamados no status Refinamento Suporte Melhoria, do mais antigo para o mais novo. Produto decide se a melhoria será gratuita (roadmap) ou cobrada (recebe a tag Estimativa Técnica e a data de solução). Selo Aprovado PO = entra no roadmap e aguarda a data para informar o cliente.</div>
    <table><thead><tr><th>Chamado</th><th>Melhoria</th><th>Cliente</th><th>Equipe</th><th>Aberto há</th><th>Na etapa há</th><th>Último comentário</th></tr></thead><tbody>${{linhasR}}</tbody></table>`;

  // ---------- Kanban
  document.getElementById('gmKanbanBox').innerHTML = `<h2>🧭 Melhorias paradas em cada etapa do fluxo</h2>
    <div class="panel-sub">Borda do cartão pelo tempo sem atualização: verde até 7 dias, amarelo de 8 a 15, vermelho acima de 15. Em cada coluna, os mais parados primeiro.</div>
    <div class="gm-board">${{GM_COLS.map(c => {{
      const it = por(c.k).sort((a, b) => gmDiasParado(b) - gmDiasParado(a));
      const mostra = gmAbertos[c.k] ? it : it.slice(0, GM_LIM);
      const med = it.length ? gmMedia(it.map(gmDiasParado)) : null;
      const cards = mostra.map(t => `<div class="gm-card gm-b-${{gmCor(gmDiasParado(t))}}">
          <div>${{ticketLink(t.id, t.protocol)}}<span style="float:right; color:var(--text3); font-size:10.5px;">${{esc(t.ownerTeam || '')}}</span></div>
          <div class="gm-t">${{esc((t.subject || '').slice(0, 80))}}${{gmSelos(t)}}</div>
          <div style="color:var(--text3); font-size:10.5px;">${{esc(t.clientOrg || '-')}}</div>
          <div class="gm-m"><span>parado há <b>${{gmDias(gmDiasParado(t))}}</b></span><span>aberto há ${{gmDias(gmDiasAberto(t))}}</span></div>
          <div class="gm-c">${{gmComentario(t, 90)}}</div></div>`).join('') || '<div class="gm-vazio">Nenhum chamado nesta etapa</div>';
      const mais = it.length > GM_LIM ? `<div class="gm-mais" onclick="gmAbertos['${{c.k}}']=!gmAbertos['${{c.k}}']; renderGestaoMelhorias();">${{gmAbertos[c.k] ? 'mostrar menos' : 'ver mais ' + (it.length - GM_LIM)}}</div>` : '';
      return `<div class="gm-col ${{c.key ? 'gm-key' : ''}}"><h3>${{c.t}}<em>${{it.length}}</em></h3><div class="gm-who">${{c.who}}${{med !== null ? ` · média parado ${{gmDias(med)}}` : ''}}</div>${{cards}}${{mais}}</div>`;
    }}).join('')}}</div>`;

  renderGmIndicadores(todas);
  setGmSub(gmSub);
}}

function renderGmIndicadores(todas) {{
  const etapas = GM_COLS.map(c => ({{nome: c.t, itens: todas.filter(t => t._gmE === c.k)}}));
  const dev = todas.filter(t => t.status === GM_ST_DEV);
  const devComPrev = dev.filter(t => t._sla);
  const csSemTag = todas.filter(t => t.status === 'Em atendimento - CS' && t._gmE !== 'orc');
  const outros = todas.filter(t => !t._gmE && t.status !== GM_ST_DEV && !(t.status === 'Em atendimento - CS'));
  const cont = (nome, itens) => ({{nome, itens}});
  const linhasQtd = etapas.concat([
    cont('Aguardando Desenvolvimento — com Previsão de solução', devComPrev),
    cont('Aguardando Desenvolvimento — sem Previsão de solução', dev.filter(t => !t._sla)),
    cont('Em atendimento - CS fora de Aguardando orçamento', csSemTag),
    cont('Outros status (Aguardando Cliente, Novo, etc.)', outros),
  ]);
  const idadeAb = todas.map(gmDiasAberto);
  const tabQtd = linhasQtd.map(l => `<tr><td>${{l.nome}}</td><td style="text-align:right;">${{l.itens.length}}</td>
    <td style="text-align:right;">${{gmFmtN(gmMedia(l.itens.map(gmDiasNaEtapa)))}}</td><td style="text-align:right;">${{gmFmtN(gmMediana(l.itens.map(gmDiasNaEtapa)))}}</td>
    <td style="text-align:right;">${{l.itens.length ? gmDias(Math.max(...l.itens.map(gmDiasNaEtapa))) : '–'}}</td>
    <td style="text-align:right;">${{gmFmtN(gmMedia(l.itens.map(gmDiasAberto)))}}</td></tr>`).join('');

  const comPrev = todas.filter(t => t._sla);
  const venc = comPrev.filter(t => t._sla < NOW).length;
  const d7 = comPrev.filter(t => t._sla >= NOW && (t._sla - NOW) / 864e5 <= 7).length;
  const d30 = comPrev.filter(t => (t._sla - NOW) / 864e5 > 7 && (t._sla - NOW) / 864e5 <= 30).length;
  const dmais = comPrev.filter(t => (t._sla - NOW) / 864e5 > 30).length;

  // por equipe e por cliente
  const contagem = (fn) => {{ const a = {{}}; todas.forEach(t => {{ const k = fn(t) || '-'; a[k] = (a[k] || 0) + 1; }}); return Object.entries(a).sort((x, y) => y[1] - x[1]); }};
  const bars = (entries, max) => {{ const top = entries.length ? entries[0][1] : 1; return entries.slice(0, max).map(([n, c]) => `<div class="bar-row"><div class="bar-label">${{esc(n)}}</div><div class="bar-track"><div class="bar-fill" style="width:${{(c / top * 100).toFixed(0)}}%"></div></div><div class="bar-value">${{c}}</div></div>`).join(''); }};

  // historico mensal: abertas ainda em aberto por mes de criacao + resolvidas no mes (tempo ate resolver)
  const criadasAb = {{}};
  todas.forEach(t => {{ const ym = brasiliaDateStr(t._created).slice(0, 7); criadasAb[ym] = (criadasAb[ym] || 0) + 1; }});
  const resolv = {{}};
  Object.keys(MONTH_YM).forEach(k => {{
    const its = (RESOLVED_MONTHS[k] || []).filter(r => r.category === 'Melhoria');
    const tempos = its.filter(r => r.createdDate && r.resolvedIn).map(r => (parseDt(r.resolvedIn) - parseDt(r.createdDate)) / 864e5);
    resolv[MONTH_YM[k]] = {{n: its.length, media: gmMedia(tempos), med: gmMediana(tempos)}};
  }});
  const yms = Array.from(new Set(Object.keys(criadasAb).concat(Object.keys(resolv)))).sort().filter(ym => ym >= '2025-01');
  const tabMes = yms.map(ym => `<tr><td>${{ym.slice(5)}}/${{ym.slice(0, 4)}}</td><td style="text-align:right;">${{criadasAb[ym] || 0}}</td>
    <td style="text-align:right;">${{resolv[ym] ? resolv[ym].n : '–'}}</td><td style="text-align:right;">${{resolv[ym] ? gmFmtN(resolv[ym].media) : '–'}}</td><td style="text-align:right;">${{resolv[ym] ? gmFmtN(resolv[ym].med) : '–'}}</td></tr>`).join('');

  document.getElementById('gmIndic').innerHTML = `
    <div class="kpi-row" style="grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));">
      ${{gmKpi(todas.length, 'Melhorias abertas', '')}}
      ${{gmKpi(gmFmtN(gmMedia(idadeAb)), 'Idade média do backlog', '')}}
      ${{gmKpi(gmFmtN(gmMediana(idadeAb)), 'Idade mediana do backlog', '')}}
      ${{gmKpi(comPrev.length, 'Com Previsão de solução', '')}}
      ${{gmKpi(venc, 'Previsão vencida', venc ? 'danger' : '')}}
    </div>
    <div class="panel" style="margin-top:18px;"><h2>⏱️ Quantidade e tempo em cada etapa</h2>
      <div class="panel-sub">'Na etapa' = tempo desde a última mudança para o status atual. 'Aberto há' = idade do chamado.</div>
      <table><thead><tr><th style="text-align:left;">Etapa</th><th>Qtd</th><th>Média na etapa</th><th>Mediana na etapa</th><th>Maior na etapa</th><th>Média aberto há</th></tr></thead><tbody>${{tabQtd}}</tbody></table></div>
    <div class="panel" style="margin-top:18px;"><h2>📅 Previsão de solução — distribuição</h2>
      <div class="kpi-row" style="grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));">
        ${{gmKpi(venc, 'Vencidas', venc ? 'danger' : '')}}${{gmKpi(d7, 'Em até 7 dias', d7 ? 'warn' : '')}}${{gmKpi(d30, 'De 8 a 30 dias', '')}}${{gmKpi(dmais, 'Acima de 30 dias', '')}}${{gmKpi(dev.filter(t => !t._sla).length, 'Aguardando Dev sem previsão', '')}}
      </div></div>
    <div class="panel" style="margin-top:18px;"><h2>📈 Por mês — abertas ainda em aberto x resolvidas</h2>
      <div class="panel-sub">'Abertas' = melhorias ainda em aberto, por mês de criação. 'Resolvidas' = melhorias resolvidas no mês (primeira resolução), com o tempo da abertura até a resolução.</div>
      <table><thead><tr><th style="text-align:left;">Mês</th><th>Abertas (ainda em aberto)</th><th>Resolvidas</th><th>Tempo médio até resolver</th><th>Mediana</th></tr></thead><tbody>${{tabMes}}</tbody></table></div>
    <div style="display:grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap:18px; margin-top:18px;">
      <div class="panel"><h2>👥 Por equipe</h2>${{bars(contagem(t => t.ownerTeam), 8)}}</div>
      <div class="panel"><h2>🏢 Por cliente (top 10)</h2>${{bars(contagem(t => t.clientOrg), 10)}}</div>
    </div>`;
}}

function initReuniaoMensal() {{
  if (reuniaoMensalInited) return;
  reuniaoMensalInited = true;

  const mesesOrdenados = Object.keys(MONTH_LABELS).sort((a,b) => Number(b) - Number(a)); // offset 2,1,0 (mais antigo primeiro)

  const linhas = mesesOrdenados.map(k => {{
    const items = RESOLVED_MONTHS[k] || [];
    const porCategoria = {{}};
    let outros = 0;
    items.forEach(r => {{
      const cat = r.category || 'Sem categoria';
      if (REUNIAO_MENSAL_CATEGORIAS.indexOf(cat) !== -1) {{
        porCategoria[cat] = (porCategoria[cat] || 0) + 1;
      }} else {{
        outros++;
      }}
    }});
    const total = items.length;
    const duvidas = porCategoria['Dúvida'] || 0;
    const pctDuvidas = total ? Math.round(duvidas / total * 100) : 0;
    const stats = statsForMonth(items);
    const statsTempo = statsForMonth(items.filter(r => CATEGORIAS_EXCLUIDAS_TEMPO_TOTAL.indexOf(r.category || 'Sem categoria') === -1));
    const statsEmiteai = statsForMonth(items.filter(r => CATEGORIAS_EXCLUIDAS_SLA_EMITEAI.indexOf(r.category || 'Sem categoria') === -1));
    const statsSuporte = statsForMonth(items.filter(r => CATEGORIAS_EXCLUIDAS_SLA_SUPORTE.indexOf(r.category || 'Sem categoria') === -1));
    const slaPorCategoria = {{}};
    REUNIAO_MENSAL_CATEGORIAS.forEach(c => {{ slaPorCategoria[c] = slaDoRecorte(items.filter(r => (r.category || 'Sem categoria') === c)); }});
    const slaOutros = slaDoRecorte(items.filter(r => REUNIAO_MENSAL_CATEGORIAS.indexOf(r.category || 'Sem categoria') === -1));
    const tempoPorCategoria = {{}};
    REUNIAO_MENSAL_CATEGORIAS.forEach(c => {{ tempoPorCategoria[c] = mttrDoRecorte(items.filter(r => (r.category || 'Sem categoria') === c)); }});
    const pesqPorCategoria = {{}};
    REUNIAO_MENSAL_CATEGORIAS.forEach(c => {{ pesqPorCategoria[c] = pesquisaDoRecorte(items.filter(r => (r.category || 'Sem categoria') === c)); }});
    const pesqOutros = pesquisaDoRecorte(items.filter(r => REUNIAO_MENSAL_CATEGORIAS.indexOf(r.category || 'Sem categoria') === -1));
    const tempoOutros = mttrDoRecorte(items.filter(r => REUNIAO_MENSAL_CATEGORIAS.indexOf(r.category || 'Sem categoria') === -1));
    const reabertos = items.filter(r => foiReaberto(r)).length;
    const nps = npsDosMeses([MONTH_YM[k]]);
    const pesquisa = pesquisaDoRecorte(items);
    return {{ mesKey: k, label: MONTH_LABELS[k], reabertos, pctReaberturas: total ? reabertos / total * 100 : null, nps, pesquisa, slaPorCategoria, slaOutros, tempoPorCategoria, tempoOutros, pesqPorCategoria, pesqOutros, porCategoria, outros, total, pctDuvidas, reducaoDuvidas: reducaoDuvidas(pctDuvidas), pctSla: statsEmiteai.pctSla, pctSlaSuporte: statsSuporte.pctSla, mttrH: statsTempo.mttrH, pctPrimeira: stats.pctPrimeira, atendidosSuporte: stats.total }};
  }});

  // KPIs de SLA mensal (um por mes, mais recente primeiro)
  const linhasParaKpi = linhas.slice().reverse();
  document.getElementById('kpiReuniaoMensalSla').innerHTML = (typeof renderMetasBonus === 'function') ? renderMetasBonus() : linhasParaKpi.map(l =>
    kpiTileStatic(l.pctSla !== null && l.pctSla < 70 ? 'danger' : 'ok', `${{l.pctSla}}%`, `SLA no prazo — ${{l.label}}`, `${{l.total}} chamados resolvidos no mes`)
  ).join('');

  // Tabela de categorias por mes (mesmo layout da planilha de reuniao)
  const totalGeral = {{}};
  REUNIAO_MENSAL_CATEGORIAS.forEach(c => totalGeral[c] = 0);
  let totalGeralOutros = 0, totalGeralFechados = 0;
  const todosItensPeriodo = [];
  linhas.forEach(l => {{
    REUNIAO_MENSAL_CATEGORIAS.forEach(c => totalGeral[c] += (l.porCategoria[c] || 0));
    totalGeralOutros += l.outros;
    totalGeralFechados += l.total;
    todosItensPeriodo.push(...(RESOLVED_MONTHS[l.mesKey] || []));
  }});
  const statsGeral = statsForMonth(todosItensPeriodo);
  const statsGeralTempo = statsForMonth(todosItensPeriodo.filter(r => CATEGORIAS_EXCLUIDAS_TEMPO_TOTAL.indexOf(r.category || 'Sem categoria') === -1));
  const statsGeralEmiteai = statsForMonth(todosItensPeriodo.filter(r => CATEGORIAS_EXCLUIDAS_SLA_EMITEAI.indexOf(r.category || 'Sem categoria') === -1));
  const reabertosGeral = todosItensPeriodo.filter(r => foiReaberto(r)).length;
  const pesquisaGeral = pesquisaDoRecorte(todosItensPeriodo);
  const npsGeral = npsDosMeses(linhas.map(l => MONTH_YM[l.mesKey]));
  const pctReaberturasGeral = todosItensPeriodo.length ? reabertosGeral / todosItensPeriodo.length * 100 : null;
  const statsGeralSuporte = statsForMonth(todosItensPeriodo.filter(r => CATEGORIAS_EXCLUIDAS_SLA_SUPORTE.indexOf(r.category || 'Sem categoria') === -1));
  const slaGeralPorCategoria = {{}};
  REUNIAO_MENSAL_CATEGORIAS.forEach(c => {{ slaGeralPorCategoria[c] = slaDoRecorte(todosItensPeriodo.filter(r => (r.category || 'Sem categoria') === c)); }});
  const slaGeralOutros = slaDoRecorte(todosItensPeriodo.filter(r => REUNIAO_MENSAL_CATEGORIAS.indexOf(r.category || 'Sem categoria') === -1));

  const tempoGeralPorCategoria = {{}};
  REUNIAO_MENSAL_CATEGORIAS.forEach(c => {{ tempoGeralPorCategoria[c] = mttrDoRecorte(todosItensPeriodo.filter(r => (r.category || 'Sem categoria') === c)); }});
  const pesqGeralPorCategoria = {{}};
  REUNIAO_MENSAL_CATEGORIAS.forEach(c => {{ pesqGeralPorCategoria[c] = pesquisaDoRecorte(todosItensPeriodo.filter(r => (r.category || 'Sem categoria') === c)); }});
  const pesqGeralOutros = pesquisaDoRecorte(todosItensPeriodo.filter(r => REUNIAO_MENSAL_CATEGORIAS.indexOf(r.category || 'Sem categoria') === -1));
  const ptsFel = (id) => linhas.map(l => {{
    const pq = id === '__geral' ? l.pesquisa : (id === '__outros' ? l.pesqOutros : l.pesqPorCategoria[id]);
    const sl = id === '__geral' ? {{ pct: l.pctSla }} : (id === '__outros' ? l.slaOutros : l.slaPorCategoria[id]);
    const tp = id === '__geral' ? {{ mttrH: l.mttrH }} : (id === '__outros' ? l.tempoOutros : l.tempoPorCategoria[id]);
    return {{ sat: pq && pq.n >= 3 ? pq.pct : null, sla: sl && sl.pct !== null && sl.pct !== undefined ? sl.pct : null, h: tp && tp.mttrH !== null && tp.mttrH !== undefined ? tp.mttrH : null }};
  }});
  const felMeta = {{ __geral: metaMediasFelicidade(ptsFel('__geral'), pesquisaGeral.itens), __outros: metaMediasFelicidade(ptsFel('__outros'), pesqGeralOutros.itens) }};
  REUNIAO_MENSAL_CATEGORIAS.forEach(c => {{ felMeta[c] = metaMediasFelicidade(ptsFel(c), pesqGeralPorCategoria[c].itens); }});
  // Meta de tempo de atendimento (a mesma regra do painel: 10% melhor que a media dos 3 meses anteriores), por categoria e mes.
  const tempoMetaMes = (id, idx) => {{
    const ant = ptsFel(id).slice(Math.max(0, idx - 3), idx).map(p => p.h).filter(h => h !== null);
    return ant.length ? avg(ant) * 0.9 : null;
  }};
  const felRow = (id, idx) => Object.assign({{}}, felMeta[id], {{ metaH: tempoMetaMes(id, idx) }});
  const tempoGeralOutros = mttrDoRecorte(todosItensPeriodo.filter(r => REUNIAO_MENSAL_CATEGORIAS.indexOf(r.category || 'Sem categoria') === -1));

  // Meta de duvidas: os 20pp de reducao sao CUMULATIVOS ao longo do ano (YTD) — o progresso e' a
  // SOMA da reducao (pp) de cada mes fechado ate agora (nao a media, nem o mes isolado). Ex.:
  // janeiro 5pp + fevereiro 6pp = YTD de 11pp. A comparacao com a meta de 20pp so' faz sentido
  // nesse acumulado — cada mes individualmente so' mostra se ficou acima (reducao) ou abaixo
  // (aumento) do baseline, sem comparar com os 20pp isoladamente.
  const pctDuvidasTotalKpi = totalGeralFechados ? Math.round((totalGeral['Dúvida']||0)/totalGeralFechados*100) : 0;
  const ytdReducaoDuvidas = linhas.length ? linhas.reduce((s, l) => s + l.reducaoDuvidas, 0) : 0;
  const metaBatida = ytdReducaoDuvidas >= META_DUVIDAS_REDUCAO_ALVO_PCT;
  document.getElementById('kpiReuniaoMensalMeta').innerHTML =
    kpiTileStatic(metaBatida ? 'ok' : (ytdReducaoDuvidas >= 0 ? 'warn' : 'danger'),
      `${{ytdReducaoDuvidas}}pp`,
      `Meta de duvidas: reduzir 20pp (baseline ${{META_DUVIDAS_BASELINE_PCT}}%) — YTD acumulado`,
      `soma da reducao (pp) de ${{linhas.length}} mes(es) fechado(s) · ${{metaBatida ? 'meta batida' : `faltam ${{META_DUVIDAS_REDUCAO_ALVO_PCT - ytdReducaoDuvidas}}pp no acumulado`}}`);

  const headerCols = REUNIAO_MENSAL_CATEGORIAS.map(c => `<th>${{esc(c)}}</th>`).join('') + `<th>Outros</th><th>Chamados atendidos (Suporte)</th><th>Tempo medio de atendimento</th><th>% 1a resposta</th><th>% Duvidas</th><th>Reducao vs baseline (${{META_DUVIDAS_BASELINE_PCT}}%)</th><th>% SLA EmiteAi</th><th>% SLA Suporte</th><th>% Reaberturas</th><th>Satisfação dos chamados (Movidesk)</th><th>NPS Sensedata (por cliente)</th>`;
  const tdClick = (onclickExpr, content, extraStyle, title) => `<td style="text-align:center; cursor:pointer;${{extraStyle||''}}" title="${{title || 'Ver detalhamento'}}" onclick="${{onclickExpr}}">${{content}}</td>`;
  // % de chamados fechados que foram reabertos. A base (RESOLVED_MONTHS) ja desconsidera os reabertos
  // INDEVIDAMENTE pelo Azure (mesma regra dos demais indicadores) — so' conta reabertura de cliente/agente.
  const celulaReaberturas = (pct, reabertos, total, mesKey) => tdClick(`openModalReuniaoMensalReaberturas(${{jsStr(mesKey)}})`,
    pct !== null ? pct.toLocaleString('pt-BR', {{ minimumFractionDigits: 1, maximumFractionDigits: 1 }}) + '%' : '-', '',
    `${{reabertos}} de ${{total}} chamados resolvidos foram reabertos (desconsidera reaberturas indevidas do Azure) — clique para ver os chamados`);
  // Satisfacao = NPS do Sensedata pelo mes da pesquisa (promotores 9-10 menos detratores 0-6). Faixas
  // classicas do NPS: >= 50 verde, 0 a 49 amarelo, negativo vermelho. Mes sem pesquisa mostra '–'.
  // Satisfacao do chamado (pesquisa nativa do Movidesk): % de respostas positivas (satisfeito / faces 4-5 /
  // NPS 9-10 / sim) entre os chamados fechados do periodo que foram avaliados. Verde >= 85, amarelo >= 70.
  const celulaPesquisa = (pq, mesKey) => {{
    if (!pq || !pq.n) return tdClick('void(0)', '–', ' cursor:default; color:var(--text3);', `Nenhum dos ${{pq ? pq.total : 0}} chamados resolvidos teve resposta na pesquisa de satisfacao`);
    const cor = pq.pct >= 85 ? 'var(--ok)' : (pq.pct >= 70 ? 'var(--warn)' : 'var(--danger)');
    const tip = `${{pq.positivas}} respostas positivas de ${{pq.n}} (${{pq.n}} de ${{pq.total}} chamados resolvidos avaliados = ${{pq.taxa.toFixed(1).replace('.', ',')}}% de taxa de resposta) — clique para ver os chamados`;
    return tdClick(`openModalReuniaoMensalPesquisa(${{jsStr(mesKey)}})`, `${{Math.round(pq.pct)}}% <span style="font-weight:400; color:var(--text3); font-size:11px;">(${{pq.n}})</span>`, ` font-weight:700; color:${{cor}};`, tip);
  }};
  const celulaNps = (nps) => {{
    if (!nps) return tdClick('void(0)', '–', ' cursor:default; color:var(--text3);', 'Sem respostas de pesquisa de satisfacao (Sensedata) neste periodo');
    const cor = nps.nps >= 50 ? 'var(--ok)' : (nps.nps >= 0 ? 'var(--warn)' : 'var(--danger)');
    const tip = `${{nps.n}} respostas · ${{nps.prom}} promotores / ${{nps.neu}} neutros / ${{nps.det}} detratores · nota media ${{nps.media.toFixed(1).replace('.', ',')}} (NPS Sensedata, por mes da pesquisa)`;
    return tdClick('void(0)', (nps.nps > 0 ? '+' : '') + nps.nps, ` cursor:default; font-weight:700; color:${{cor}};`, tip);
  }};
  // Celula de categoria (e 'Outros'): quantidade de chamados fechados ou, no modo '% SLA', o % no prazo
  // daquela categoria no mes (vermelho abaixo de 70%, mesmo limite do KPI de SLA do painel).
  const celulaCategoria = (qtd, sla, tempo, pesq, onclickExpr, metaF) => {{
    if (reuniaoMensalModo === 'felicidade') {{
      if (!pesq || !pesq.n) return tdClick(onclickExpr, '–', ' color:var(--text3);', `Nenhum dos ${{qtd}} chamados resolvidos teve resposta na pesquisa de satisfacao — clique para ver os chamados`);
      const falta = felNecessarias(pesq.positivas, pesq.n);
      const cor = pesq.pct >= FEL_META ? 'var(--ok)' : (pesq.pct >= 85 ? 'var(--warn)' : 'var(--danger)');
      const sub = falta === 0 ? '✓ meta' : `+${{falta}} p/ meta`;
      const atualH = tempo && tempo.mttrH !== null ? tempo.mttrH : null;
      const atualS = sla && sla.pct !== null && sla.pct !== undefined ? sla.pct : null;
      const prop = felizProp(pesq.pct, atualS, atualH), metaT = prop.t, metaS = prop.s, mF = {{ why: prop.why }};
      const corT = atualH !== null && metaT ? (atualH <= metaT.h ? 'var(--ok)' : 'var(--danger)') : 'var(--text3)';
      const corS = atualS !== null && metaS ? (atualS >= metaS.pct ? 'var(--ok)' : 'var(--danger)') : 'var(--text3)';
      const txtS = metaS ? '≥ ' + metaS.pct + '%' : ((mF.why && mF.why.s) || '–');
      const metaTemp = metaF && metaF.metaH !== null && metaF.metaH !== undefined ? metaF.metaH : null;
      const txtFelizT = metaT ? '≤ ' + fmtH(metaT.h) : ((mF.why && mF.why.t) || '–');
      const linhaT = `<br><span style="font-weight:600; font-size:11px; color:${{corT}};">⏱ hoje ${{atualH !== null ? fmtH(atualH) : '–'}} · p/ feliz ${{txtFelizT}} · meta ${{metaTemp !== null ? '≤ ' + fmtH(metaTemp) : '–'}}</span><br><span style="font-weight:600; font-size:11px; color:${{corS}};">SLA hoje ${{atualS !== null ? atualS + '%' : '–'}} · p/ feliz ${{txtS}} · meta ≥ 95%</span>`;
      const tip = `Felicidade ${{pesq.pct.toFixed(1).replace('.', ',')}}% (${{pesq.positivas}} positivas de ${{pesq.n}} respostas). Meta ${{FEL_META}}%: ` + (falta === 0 ? 'meta batida' : `faltam ${{falta}} resposta(s) positiva(s) a mais (sem nenhuma negativa nova) — ${{(FEL_META - pesq.pct).toFixed(1).replace('.', ',')}}pp abaixo da meta`) + ' — clique para ver os chamados';
      return tdClick(onclickExpr, `${{Math.round(pesq.pct)}}%<br><span style="font-weight:400; font-size:11px; color:var(--text3);">${{sub}} · ${{pesq.positivas}}/${{pesq.n}}</span>${{linhaT}}`, ` font-weight:700; color:${{cor}};`, tip + ` | Tempo: hoje ${{atualH !== null ? fmtH(atualH) : '–'}}; meta de tempo de atendimento ${{metaTemp !== null ? fmtH(metaTemp) + ' (10% melhor que a media dos 3 meses anteriores)' : '–'}}; para o cliente ficar ${{FEL_META}}% feliz: ` + (metaT ? `ate ${{fmtH(metaT.h)}} (${{metaT.det}})` : ((mF.why && mF.why.t) || '–')) + `. SLA: hoje ${{atualS !== null ? atualS + '%' : '–'}}; meta de SLA 95%; para o cliente ficar ${{FEL_META}}% feliz: ` + (metaS ? `${{metaS.pct}}% no prazo (${{metaS.det}})` : ((mF.why && mF.why.s) || '–')));
    }}
    if (reuniaoMensalModo === 'satisfacao') {{
      // % de respostas positivas da pesquisa de satisfacao (Movidesk) entre os chamados da categoria que foram avaliados
      if (!pesq || !pesq.n) return tdClick(onclickExpr, '–', ' color:var(--text3);', `Nenhum dos ${{qtd}} chamados resolvidos teve resposta na pesquisa de satisfacao — clique para ver os chamados`);
      const cor = pesq.pct >= 85 ? 'var(--ok)' : (pesq.pct >= 70 ? 'var(--warn)' : 'var(--danger)');
      const tip = `${{pesq.positivas}} respostas positivas de ${{pesq.n}} avaliadas (${{qtd}} chamados resolvidos, ${{pesq.taxa.toFixed(1).replace('.', ',')}}% de taxa de resposta) — clique para ver os chamados`;
      return tdClick(onclickExpr, `${{Math.round(pesq.pct)}}% <span style="font-weight:400; color:var(--text3); font-size:11px;">(${{pesq.n}})</span>`, ` font-weight:700; color:${{cor}};`, tip);
    }}
    if (reuniaoMensalModo === 'tempo') {{
      const tip = tempo.n
        ? `Tempo medio de atendimento (criacao ate resolucao) de ${{tempo.n}} chamado(s) — clique para ver os chamados`
        : `Sem chamados resolvidos (${{qtd}}) — clique para ver os chamados`;
      return tdClick(onclickExpr, tempo.mttrH !== null ? fmtH(tempo.mttrH) : '–', '', tip);
    }}
    if (reuniaoMensalModo !== 'sla') return tdClick(onclickExpr, qtd);
    const txt = sla.pct !== null ? sla.pct + '%' : '–';
    const cor = sla.pct !== null && sla.pct < 70 ? ' color:var(--danger); font-weight:700;' : '';
    const tip = sla.comSla
      ? `${{sla.noPrazo}} de ${{sla.comSla}} chamados com SLA no prazo (${{qtd}} resolvidos) — clique para ver os chamados`
      : `Sem chamados com SLA definido (${{qtd}} resolvidos) — clique para ver os chamados`;
    return tdClick(onclickExpr, txt, cor, tip);
  }};
  function renderTabela() {{
  const bodyRows = linhas.map((l, li) => {{
    const cols = REUNIAO_MENSAL_CATEGORIAS.map(c => celulaCategoria(l.porCategoria[c] || 0, l.slaPorCategoria[c], l.tempoPorCategoria[c], l.pesqPorCategoria[c], `openModalReuniaoMensalCategoria(${{jsStr(l.mesKey)}}, ${{jsStr(c)}})`, felRow(c, li))).join('');
    const corReducao = l.reducaoDuvidas > 0 ? 'var(--ok)' : (l.reducaoDuvidas === 0 ? 'var(--warn)' : 'var(--danger)');
    const reducaoTexto = l.reducaoDuvidas > 0 ? `✓ ${{l.reducaoDuvidas}}pp de reducao` : (l.reducaoDuvidas === 0 ? '– sem variacao' : `✗ ${{Math.abs(l.reducaoDuvidas)}}pp de aumento`);
    return `<tr>
      <td style="font-weight:600; cursor:pointer;" title="Ver detalhamento" onclick="openModalReuniaoMensalTotal(${{jsStr(l.mesKey)}})">${{esc(l.label)}}</td>
      ${{cols}}
      ${{celulaCategoria(l.outros, l.slaOutros, l.tempoOutros, l.pesqOutros, `openModalReuniaoMensalOutros(${{jsStr(l.mesKey)}})`, felRow('__outros', li))}}
      ${{tdClick(`openModalReuniaoMensalTotal(${{jsStr(l.mesKey)}})`, l.atendidosSuporte, ' font-weight:700;')}}
      ${{tdClick(`openModalReuniaoMensalTotal(${{jsStr(l.mesKey)}})`, l.mttrH !== null ? fmtH(l.mttrH) : '-')}}
      ${{tdClick(`openModalReuniaoMensalPrimeiraResposta(${{jsStr(l.mesKey)}})`, l.pctPrimeira+'%')}}
      ${{tdClick(`openModalReuniaoMensalCategoria(${{jsStr(l.mesKey)}}, 'Dúvida')`, l.pctDuvidas+'%')}}
      ${{tdClick(`openModalReuniaoMensalCategoria(${{jsStr(l.mesKey)}}, 'Dúvida')`, reducaoTexto, ` font-weight:700; color:${{corReducao}};`)}}
      ${{tdClick(`openModalReuniaoMensalSla(${{jsStr(l.mesKey)}}, 'geral')`, l.pctSla !== null ? l.pctSla+'%' : '-')}}
      ${{tdClick(`openModalReuniaoMensalSla(${{jsStr(l.mesKey)}}, 'suporte')`, l.pctSlaSuporte !== null ? l.pctSlaSuporte+'%' : '-')}}
      ${{celulaReaberturas(l.pctReaberturas, l.reabertos, l.total, l.mesKey)}}
      ${{celulaPesquisa(l.pesquisa, l.mesKey)}}
      ${{celulaNps(l.nps)}}
    </tr>`;
  }}).join('');
  const pctDuvidasTotal = pctDuvidasTotalKpi;
  const corReducaoTotal = metaBatida ? 'var(--ok)' : (ytdReducaoDuvidas >= 0 ? 'var(--warn)' : 'var(--danger)');
  const totalRow = `<tr style="border-top:2px solid var(--panel-border); font-weight:700;">
    <td style="cursor:pointer;" title="Ver detalhamento" onclick="openModalReuniaoMensalTotal('total')">YTD (acumulado do ano)</td>
    ${{REUNIAO_MENSAL_CATEGORIAS.map(c => celulaCategoria(totalGeral[c], slaGeralPorCategoria[c], tempoGeralPorCategoria[c], pesqGeralPorCategoria[c], `openModalReuniaoMensalCategoria('total', ${{jsStr(c)}})`, felRow(c, linhas.length))).join('')}}
    ${{celulaCategoria(totalGeralOutros, slaGeralOutros, tempoGeralOutros, pesqGeralOutros, `openModalReuniaoMensalOutros('total')`, felRow('__outros', linhas.length))}}
    ${{tdClick(`openModalReuniaoMensalTotal('total')`, totalGeralFechados)}}
    ${{tdClick(`openModalReuniaoMensalTotal('total')`, statsGeralTempo.mttrH !== null ? fmtH(statsGeralTempo.mttrH) : '-')}}
    ${{tdClick(`openModalReuniaoMensalPrimeiraResposta('total')`, statsGeral.pctPrimeira+'%')}}
    ${{tdClick(`openModalReuniaoMensalCategoria('total', 'Dúvida')`, pctDuvidasTotal+'%')}}
    ${{tdClick(`openModalReuniaoMensalCategoria('total', 'Dúvida')`, `${{ytdReducaoDuvidas}}pp (YTD) — ${{metaBatida ? '✓ meta batida' : `✗ ${{META_DUVIDAS_REDUCAO_ALVO_PCT - ytdReducaoDuvidas}}pp faltando`}}`, ` color:${{corReducaoTotal}};`)}}
    ${{tdClick(`openModalReuniaoMensalSla('total', 'geral')`, statsGeralEmiteai.pctSla !== null ? statsGeralEmiteai.pctSla+'%' : '-')}}
    ${{tdClick(`openModalReuniaoMensalSla('total', 'suporte')`, statsGeralSuporte.pctSla !== null ? statsGeralSuporte.pctSla+'%' : '-')}}
    ${{celulaReaberturas(pctReaberturasGeral, reabertosGeral, todosItensPeriodo.length, 'total')}}
    ${{celulaPesquisa(pesquisaGeral, 'total')}}
    ${{celulaNps(npsGeral)}}
  </tr>`;

  document.getElementById('tabelaReuniaoMensal').innerHTML = `
    <table><thead><tr><th>Mes</th>${{headerCols}}</tr></thead>
      <tbody>${{bodyRows}}${{totalRow}}</tbody></table>
  `;
  document.getElementById('reuniaoMensalSub').textContent = reuniaoMensalModo === 'sla'
    ? "Todos os meses desde jan/2026 — time Suporte · colunas de categoria em % de chamados dentro do SLA ('–' = nenhum chamado com SLA definido)"
    : reuniaoMensalModo === 'satisfacao'
    ? "Todos os meses desde jan/2026 — time Suporte · colunas de categoria em % de respostas positivas da pesquisa de satisfacao do Movidesk (entre parenteses: respostas; '–' = nenhuma resposta)"
    : reuniaoMensalModo === 'felicidade'
    ? "Todos os meses desde jan/2026 — time Suporte · felicidade = % de respostas positivas na pesquisa de satisfacao (meta 95%). Abaixo do %: quantas respostas positivas a mais faltam para chegar na meta e positivas/respostas; depois, tempo e SLA: hoje · media dos chamados em que o cliente ficou feliz, e o valor necessario para 95% (calculado com a media dos meses >= 95% e dos meses < 95% da categoria)"
    : reuniaoMensalModo === 'tempo'
    ? "Todos os meses desde jan/2026 — time Suporte · colunas de categoria em tempo medio de atendimento (criacao ate resolucao; '–' = nenhum chamado resolvido)"
    : 'Todos os meses desde jan/2026 — time Suporte · colunas de categoria em quantidade de chamados resolvidos';
  }}
  window._renderTabelaReuniaoMensal = renderTabela;
  function renderGrafFel() {{
    const sel = document.getElementById('felCatSel');
    if (sel && !sel.options.length) {{
      sel.innerHTML = `<option value="__geral">Geral (todas as categorias)</option>` + REUNIAO_MENSAL_CATEGORIAS.map(c => `<option value="${{esc(c)}}">${{esc(c)}}</option>`).join('') + `<option value="__outros">Outros</option>`;
    }}
    if (sel) sel.value = felCat;
    const pegaPq = (pq) => felCat === '__geral' ? pq.g : (felCat === '__outros' ? pq.o : pq.c[felCat]);
    const pts = linhas.map(l => {{
      const pq = felCat === '__geral' ? l.pesquisa : (felCat === '__outros' ? l.pesqOutros : l.pesqPorCategoria[felCat]);
      return {{ lab: l.label.split('/')[0].slice(0, 3), pct: pq && pq.n ? pq.pct : null, n: pq ? pq.n : 0, pos: pq ? pq.positivas : 0, ab: CHAMADOS_ABERTOS[MONTH_YM[l.mesKey]] || 0 }};
    }});
    const W = 920, H = 330, L = 48, R = 56, T = 24, Bt = 44, pw = W - L - R, ph = H - T - Bt;
    const maxAb = Math.max(1, ...pts.map(p => p.ab)) * 1.15;
    const yP = v => T + (1 - (Math.min(100, Math.max(50, v)) - 50) / 50) * ph;
    const yA = v => T + (1 - v / maxAb) * ph;
    const band = pw / pts.length, bw = Math.min(46, band * 0.55);
    let svg = `<svg viewBox="0 0 ${{W}} ${{H}}" style="width:100%; max-width:${{W}}px; height:auto; display:block; margin:0 auto;" role="img" aria-label="Felicidade do cliente x meta x chamados abertos por mes">`;
    [50, 60, 70, 80, 90, 100].forEach(v => {{
      svg += `<line x1="${{L}}" x2="${{W - R}}" y1="${{yP(v)}}" y2="${{yP(v)}}" stroke="var(--panel-border)" stroke-width="1"/><text x="${{L - 6}}" y="${{yP(v) + 4}}" text-anchor="end" font-size="11" fill="var(--text3)">${{v}}%</text>`;
    }});
    [0, 0.5, 1].forEach(f => {{
      const v = Math.round(maxAb / 1.15 * f * 1.15 / 100) * 100;
      svg += `<text x="${{W - R + 6}}" y="${{yA(v) + 4}}" font-size="11" fill="var(--text3)">${{v}}</text>`;
    }});
    pts.forEach((p, i) => {{
      const cx = L + band * i + band / 2;
      svg += `<rect x="${{cx - bw / 2}}" y="${{yA(p.ab)}}" width="${{bw}}" height="${{T + ph - yA(p.ab)}}" rx="3" fill="var(--text3)" opacity=".28"><title>${{p.ab}} chamados abertos</title></rect>`;
      svg += `<text x="${{cx}}" y="${{yA(p.ab) - 5}}" text-anchor="middle" font-size="10.5" fill="var(--text3)">${{p.ab}}</text>`;
      svg += `<text x="${{cx}}" y="${{H - Bt + 18}}" text-anchor="middle" font-size="11.5" fill="var(--text2, var(--text3))">${{esc(p.lab)}}</text>`;
    }});
    svg += `<line x1="${{L}}" x2="${{W - R}}" y1="${{yP(FEL_META)}}" y2="${{yP(FEL_META)}}" stroke="var(--ok)" stroke-width="2" stroke-dasharray="7 5"/><text x="${{W - R - 4}}" y="${{yP(FEL_META) - 6}}" text-anchor="end" font-size="11.5" font-weight="700" fill="var(--ok)">Meta ${{FEL_META}}%</text>`;
    const com = pts.map((p, i) => ({{ p, i }})).filter(o => o.p.pct !== null);
    const xy = o => [L + band * o.i + band / 2, yP(o.p.pct)];
    if (com.length > 1) svg += `<polyline fill="none" stroke="var(--accent, #ff4d8d)" stroke-width="3" stroke-linejoin="round" points="${{com.map(o => xy(o).join(',')).join(' ')}}"/>`;
    com.forEach(o => {{
      const [x, y] = xy(o);
      const cor = o.p.pct >= FEL_META ? 'var(--ok)' : (o.p.pct >= 85 ? 'var(--warn)' : 'var(--danger)');
      svg += `<circle cx="${{x}}" cy="${{y}}" r="5.5" fill="${{cor}}" stroke="var(--panel-bg, #1b1b30)" stroke-width="2"><title>${{o.p.pct.toFixed(1).replace('.', ',')}}% (${{o.p.pos}} positivas de ${{o.p.n}} respostas)</title></circle>`;
      svg += `<text x="${{x}}" y="${{y - 11}}" text-anchor="middle" font-size="12" font-weight="700" fill="${{cor}}">${{Math.round(o.p.pct)}}%</text>`;
    }});
    svg += `</svg>`;
    document.getElementById('graficoFelicidade').innerHTML = svg;
    const nomeCat = felCat === '__geral' ? 'todas as categorias' : (felCat === '__outros' ? 'Outros' : felCat);
    document.getElementById('felSub').innerHTML = `<b style="color:var(--accent, #ff4d8d);">●</b> Felicidade (% de respostas positivas na pesquisa de satisfacao) · <span style="color:var(--ok);">- - -</span> meta ${{FEL_META}}% · <span style="opacity:.6;">▮</span> chamados abertos no mes (eixo da direita, Suporte) — ${{esc(nomeCat)}}`;
    const acum = felCat === '__geral' ? pesquisaGeral : (felCat === '__outros' ? pesqGeralOutros : pesqGeralPorCategoria[felCat]);
    const ult = com.length ? com[com.length - 1].p : null;
    let r = '';
    if (acum && acum.n) {{
      const f = felNecessarias(acum.positivas, acum.n);
      r += `<b>Acumulado do ano (${{esc(nomeCat)}}):</b> ${{acum.pct.toFixed(1).replace('.', ',')}}% de felicidade (${{acum.positivas}} positivas de ${{acum.n}} respostas) · meta ${{FEL_META}}% — ` + (f === 0 ? `<b style="color:var(--ok);">meta batida</b>` : `faltam <b style="color:var(--danger);">${{(FEL_META - acum.pct).toFixed(1).replace('.', ',')}}pp</b>, ou <b>${{f}}</b> resposta(s) positiva(s) a mais sem nenhuma negativa nova.`);
    }}
    if (ult) {{
      const f2 = felNecessarias(ult.pos, ult.n);
      r += `<br><b>Ultimo mes com resposta (${{esc(com[com.length - 1].p.lab)}}):</b> ${{ult.pct.toFixed(1).replace('.', ',')}}% — ` + (f2 === 0 ? 'meta batida' : `faltam ${{f2}} positiva(s) para ${{FEL_META}}%`) + '.';
    }}
    // Grafico de tempo: tempo medio de atendimento de cada mes (barras) x tempo para sustentar a meta de felicidade (linha tracejada)
    const metaF = null, metaT = null, metaS = null;
    const tpts = linhas.map((l, ix) => {{
      const t = felCat === '__geral' ? {{ mttrH: l.mttrH }} : (felCat === '__outros' ? l.tempoOutros : l.tempoPorCategoria[felCat]);
      const sl = felCat === '__geral' ? {{ pct: l.pctSla }} : (felCat === '__outros' ? l.slaOutros : l.slaPorCategoria[felCat]);
      const pqm = felCat === '__geral' ? l.pesquisa : (felCat === '__outros' ? l.pesqOutros : l.pesqPorCategoria[felCat]);
      const fz = felizesDoRecorte(pqm ? pqm.itens : []);
      return {{ lab: l.label.split('/')[0].slice(0, 3), h: t && t.mttrH !== null && t.mttrH !== undefined ? t.mttrH : null, sla: sl && sl.pct !== null && sl.pct !== undefined ? sl.pct : null, fh: tempoMetaMes(felCat, ix), fsla: null, fp: felizProp(pqm && pqm.n ? pqm.pct : null, sl && sl.pct !== null && sl.pct !== undefined ? sl.pct : null, t && t.mttrH !== null && t.mttrH !== undefined ? t.mttrH : null) }};
    }});
    const maxH = Math.max(1, ...tpts.map(p => Math.max(p.h || 0, p.fh || 0, p.fp && p.fp.t ? p.fp.t.h : 0))) * 1.15;
    const yT = v => T + (1 - v / maxH) * ph;
    let s2 = `<svg viewBox="0 0 ${{W}} ${{H}}" style="width:100%; max-width:${{W}}px; height:auto; display:block; margin:0 auto;" role="img" aria-label="Tempo medio de atendimento x tempo necessario para a meta">`;
    [0, 0.25, 0.5, 0.75, 1].forEach(f => {{
      const v = maxH / 1.15 * f * 1.15;
      s2 += `<line x1="${{L}}" x2="${{W - R}}" y1="${{yT(v)}}" y2="${{yT(v)}}" stroke="var(--panel-border)" stroke-width="1"/><text x="${{L - 6}}" y="${{yT(v) + 4}}" text-anchor="end" font-size="11" fill="var(--text3)">${{fmtH(v)}}</text>`;
    }});
    tpts.forEach((p, i) => {{
      const cx = L + band * i + band / 2;
      s2 += `<text x="${{cx}}" y="${{H - Bt + 18}}" text-anchor="middle" font-size="11.5" fill="var(--text2, var(--text3))">${{esc(p.lab)}}</text>`;
      if (p.h === null) return;
      const ptf = p.fp && p.fp.t ? p.fp.t.h : null;
      const ok = ptf !== null ? p.h <= ptf : true;
      const cor = ptf !== null ? (ok ? 'var(--ok)' : 'var(--danger)') : 'var(--text3)';
      if (ptf !== null) s2 += `<line x1="${{cx - bw / 2 - 5}}" x2="${{cx + bw / 2 + 5}}" y1="${{yT(ptf)}}" y2="${{yT(ptf)}}" stroke="var(--ok)" stroke-width="3" stroke-dasharray="4 2"><title>Tempo para o cliente ficar ${{FEL_META}}% feliz: ${{fmtH(ptf)}} (${{p.fp.t.det}})</title></line>`;
      s2 += `<rect x="${{cx - bw / 2}}" y="${{yT(p.h)}}" width="${{bw}}" height="${{T + ph - yT(p.h)}}" rx="3" fill="${{cor}}" opacity=".55"><title>Tempo medio ${{fmtH(p.h)}}${{p.sla !== null ? ' · SLA ' + p.sla + '%' : ''}}</title></rect>`;
      s2 += `<text x="${{cx}}" y="${{yT(p.h) - 5}}" text-anchor="middle" font-size="11.5" font-weight="700" fill="${{cor}}">${{fmtH(p.h)}}</text>`;
      if (p.fh !== null) s2 += `<line x1="${{cx - bw / 2 - 5}}" x2="${{cx + bw / 2 + 5}}" y1="${{yT(p.fh)}}" y2="${{yT(p.fh)}}" stroke="var(--warn)" stroke-width="3"><title>Meta de tempo de atendimento do mes: ${{fmtH(p.fh)}}</title></line>`;
      if (p.sla !== null) s2 += `<text x="${{cx}}" y="${{T + ph - 6}}" text-anchor="middle" font-size="10.5" font-weight="600" fill="var(--text)">SLA ${{p.sla}}%</text>`;
    }});
    if (metaT) s2 += `<line x1="${{L}}" x2="${{W - R}}" y1="${{yT(metaT.h)}}" y2="${{yT(metaT.h)}}" stroke="var(--ok)" stroke-width="2" stroke-dasharray="7 5"/><text x="${{W - R - 4}}" y="${{yT(metaT.h) - 6}}" text-anchor="end" font-size="11.5" font-weight="700" fill="var(--ok)">Tempo p/ ${{FEL_META}}%: ≤ ${{fmtH(metaT.h)}}</text>`;
    s2 += `</svg>`;
    document.getElementById('graficoFelTempo').innerHTML = s2;
    document.getElementById('felSubTempo').innerHTML = `<b>⏱ Tempo medio de atendimento</b> de cada mes (barras; verde = dentro do tempo necessario, vermelho = acima; o SLA do mes aparece dentro da barra; o traco amarelo e' a meta de tempo de atendimento do mes: 10% melhor que a media dos 3 meses anteriores; o traco verde tracejado e' o tempo para o cliente ficar ${{FEL_META}}% feliz = tempo do mes x satisfacao / ${{FEL_META}}) x <span style="color:var(--ok);">- - -</span> tempo para o cliente ficar ${{FEL_META}}% feliz — ${{esc(nomeCat)}}. Tempo e SLA necessarios: reta entre a media dos meses com satisfacao >= ${{FEL_META}}% e a media dos meses abaixo disso (sem mes acima, reta de minimos quadrados dos meses).`;
    const tAtual = tpts.filter(p => p.h !== null);
    if (tAtual.length) {{
      const u = tAtual[tAtual.length - 1];
      const pu = felizProp(pts[pts.length - 1].pct, u.sla, u.h), metaT = pu.t, metaS = pu.s, metaF = {{ why: pu.why }};
      const mtU = tempoMetaMes(felCat, linhas.length - 1);
      r += `<br><b>Tempo:</b> atual (${{esc(u.lab)}}) ${{fmtH(u.h)}} · meta de atendimento ${{mtU !== null ? '≤ ' + fmtH(mtU) : '–'}}${{mtU !== null ? (u.h <= mtU ? ' (<b style="color:var(--ok);">dentro</b>)' : ' (<b style="color:var(--danger);">acima ' + fmtH(u.h - mtU) + '</b>)') : ''}} · para o cliente ficar feliz: ` + (metaT ? `≤ ${{fmtH(metaT.h)}} (${{metaT.det}}) — ` + (u.h <= metaT.h ? '<b style="color:var(--ok);">dentro do tempo necessario</b>' : `<b style="color:var(--danger);">precisa reduzir ${{fmtH(u.h - metaT.h)}}</b>`) : ((metaF && metaF.why && metaF.why.t) || '–'));
      r += `<br><b>SLA:</b> atual (${{esc(u.lab)}}) ${{u.sla !== null ? u.sla + '%' : '–'}} · meta de SLA 95%${{u.sla !== null ? (u.sla >= 95 ? ' (<b style="color:var(--ok);">dentro</b>)' : ' (<b style="color:var(--danger);">faltam ' + (95 - u.sla) + 'pp</b>)') : ''}} · para o cliente ficar feliz: ` + (metaS ? `≥ ${{metaS.pct}}% no prazo (${{metaS.det}})` + (u.sla !== null ? (u.sla >= metaS.pct ? ' — <b style="color:var(--ok);">dentro</b>' : ` — <b style="color:var(--danger);">faltam ${{metaS.pct - u.sla}}pp</b>`) : '') : ((metaF && metaF.why && metaF.why.s) || '–'));
    }}
    document.getElementById('resumoFelicidade').innerHTML = r || 'Sem respostas de pesquisa para esta categoria.';
  }}
  window._renderGrafFel = renderGrafFel;
  // "O que melhorar no mes": para o mes escolhido, cada categoria com felicidade, SLA e tempo atuais contra o que e' necessario
  // (tempo e SLA estimados pelo historico do ano) e o que falta fazer. Os checkboxes escolhem quais indicadores contam como "abaixo".
  function renderMelhorar() {{
    const sel = document.getElementById('melMes'); if (!sel) return;
    if (!sel.options.length) sel.innerHTML = linhas.slice().reverse().map(l => `<option value="${{esc(l.mesKey)}}">${{esc(l.label)}}</option>`).join('');
    const l = linhas.find(x => x.mesKey === sel.value) || linhas[linhas.length - 1];
    const usaF = document.getElementById('melF').checked, usaS = document.getElementById('melS').checked, usaT = document.getElementById('melT').checked, todas = document.getElementById('melTodas').checked;
    const nomes = REUNIAO_MENSAL_CATEGORIAS.concat(['__outros']);
    const linhaDe = (id) => {{
      const geral = id === '__geral', outros = id === '__outros';
      const pq = geral ? l.pesquisa : (outros ? l.pesqOutros : l.pesqPorCategoria[id]);
      const sla = geral ? {{ pct: l.pctSla }} : (outros ? l.slaOutros : l.slaPorCategoria[id]);
      const tempo = geral ? {{ mttrH: l.mttrH }} : (outros ? l.tempoOutros : l.tempoPorCategoria[id]);
      const qtd = geral ? l.total : (outros ? l.outros : (l.porCategoria[id] || 0));
      const m = felizProp(pq && pq.n ? pq.pct : null, sla && sla.pct !== undefined ? sla.pct : null, tempo && tempo.mttrH !== undefined ? tempo.mttrH : null);
      const metaTemp = tempoMetaMes(id, linhas.findIndex(z => z.mesKey === l.mesKey));
      const acoes = [];
      let abF = false, abS = false, abT = false;
      if (pq && pq.n && pq.pct < FEL_META) {{ abF = true; acoes.push(`+${{felNecessarias(pq.positivas, pq.n)}} respostas positivas (felicidade ${{Math.round(pq.pct)}}% → ${{FEL_META}}%)`); }}
      if (m.s && m.s.pct !== null && sla && sla.pct !== null && sla.pct !== undefined && sla.pct < m.s.pct) {{ abS = true; acoes.push(`SLA +${{m.s.pct - sla.pct}}pp (${{sla.pct}}% → ≥ ${{m.s.pct}}%)`); }}
      if (m.t && tempo && tempo.mttrH !== null && tempo.mttrH !== undefined && tempo.mttrH > m.t.h) {{ abT = true; acoes.push(`reduzir ${{fmtH(tempo.mttrH - m.t.h)}} no tempo (${{fmtH(tempo.mttrH)}} → ≤ ${{fmtH(m.t.h)}})`); }}
      if (sla && sla.pct !== null && sla.pct !== undefined && sla.pct < 95) {{ abS = true; acoes.push(`SLA +${{95 - sla.pct}}pp para a meta de 95% (${{sla.pct}}% → 95%)`); }}
      if (metaTemp !== null && tempo && tempo.mttrH !== null && tempo.mttrH !== undefined && tempo.mttrH > metaTemp) {{ abT = true; acoes.push(`tempo ${{fmtH(tempo.mttrH - metaTemp)}} acima da meta (${{fmtH(tempo.mttrH)}} → ≤ ${{fmtH(metaTemp)}})`); }}
      const abaixo = (usaF && abF) || (usaS && abS) || (usaT && abT);
      return {{ id, metaTemp, nome: geral ? 'Geral (todas)' : (outros ? 'Outros' : id), qtd, pq, sla, tempo, m, abF, abS, abT, abaixo, acoes }};
    }};
    let itens = ['__geral'].concat(nomes).map(linhaDe);
    if (!todas) itens = itens.filter(x => x.abaixo);
    const sinal = (ab, ok, txt) => `<td style="text-align:center; color:${{ab ? 'var(--danger)' : (ok ? 'var(--ok)' : 'var(--text3)')}}; font-weight:${{ab ? 700 : 400}};">${{txt}}</td>`;
    const corpo = itens.map(x => {{
      const aberto = x.id === '__geral' ? `openModalReuniaoMensalTotal(${{jsStr(l.mesKey)}})` : (x.id === '__outros' ? `openModalReuniaoMensalOutros(${{jsStr(l.mesKey)}})` : `openModalReuniaoMensalCategoria(${{jsStr(l.mesKey)}}, ${{jsStr(x.id)}})`);
      return `<tr>
        <td style="font-weight:600; cursor:pointer;" title="Ver os chamados" onclick="${{aberto}}">${{esc(x.nome)}} <span style="font-weight:400; color:var(--text3); font-size:11px;">(${{x.qtd}})</span></td>
        ${{sinal(x.abF, x.pq && x.pq.n, x.pq && x.pq.n ? Math.round(x.pq.pct) + '% <span style="font-weight:400; font-size:11px;">(' + x.pq.positivas + '/' + x.pq.n + ')</span>' : '–')}}
        ${{sinal(x.abS, x.sla && x.sla.pct !== null && x.sla.pct !== undefined, (x.sla && x.sla.pct !== null && x.sla.pct !== undefined ? x.sla.pct + '%' : '–') + ' <span style="font-weight:400; font-size:11px;">→ p/ feliz ' + (x.m.s ? '≥ ' + x.m.s.pct + '%' : ((x.m.why && x.m.why.s) || '–')) + ' · meta ≥ 95%</span>')}}
        ${{sinal(x.abT, x.tempo && x.tempo.mttrH !== null && x.tempo.mttrH !== undefined, (x.tempo && x.tempo.mttrH !== null && x.tempo.mttrH !== undefined ? fmtH(x.tempo.mttrH) : '–') + ' <span style="font-weight:400; font-size:11px;">→ p/ feliz ' + (x.m.t ? '≤ ' + fmtH(x.m.t.h) : ((x.m.why && x.m.why.t) || '–')) + (x.metaTemp !== null ? ' · meta ≤ ' + fmtH(x.metaTemp) : '') + '</span>')}}
        <td style="font-size:12.5px;">${{x.acoes.length ? x.acoes.map(a => esc(a)).join('<br>') : '<span style="color:var(--ok);">✓ dentro do necessário</span>'}}</td>
      </tr>`;
    }}).join('');
    document.getElementById('tabelaMelhorar').innerHTML = `<table><thead><tr><th>Categoria (chamados resolvidos)</th><th>😊 Felicidade</th><th>SLA atual → necessário</th><th>⏱ Tempo atual → necessário</th><th style="text-align:left;">O que melhorar para o mês ficar melhor</th></tr></thead>
      <tbody>${{corpo || '<tr><td colspan="5" style="color:var(--ok);">Nenhuma categoria abaixo do necessário nos indicadores marcados. 🎉</td></tr>'}}</tbody></table>`;
    document.getElementById('melSub').textContent = `${{l.label}} — ${{itens.filter(x => x.abaixo).length}} categoria(s) abaixo do necessário nos indicadores marcados. Tempo e SLA necessários são estimados pelo histórico do ano (ver o gráfico acima); clique no nome para ver os chamados.`;
  }}
  window._renderMelhorar = renderMelhorar;
  renderTabela();
  renderGrafFel();
  renderMelhorar();
  renderEmissoes();
  carregaEmissoesVivas();
}}
// Sessao ja desbloqueada (ex.: recarga automatica da pagina): o gate some, mas a tabela precisa ser montada.
if (sessionStorage.getItem('reuniaoMensalUnlocked') === '1') initReuniaoMensal();
// Todos os "numeros" da tabela de Reuniao Mensal abrem um painel de detalhamento (lista dos
// chamados por tras daquele valor) — mesKey 'total' agrega todos os meses da tabela (YTD).
function itensReuniaoMensalPorMes(mesKey) {{
  if (mesKey === 'total') {{
    return Object.keys(MONTH_LABELS).reduce((acc, k) => acc.concat(RESOLVED_MONTHS[k] || []), []);
  }}
  return RESOLVED_MONTHS[mesKey] || [];
}}
function labelReuniaoMensalMes(mesKey) {{
  return mesKey === 'total' ? 'YTD (acumulado do ano)' : MONTH_LABELS[mesKey];
}}
function openModalReuniaoMensalCategoria(mesKey, categoria) {{
  const items = itensReuniaoMensalPorMes(mesKey).filter(r => (r.category || 'Sem categoria') === categoria);
  renderPainelExecutivo(`${{categoria}} — ${{labelReuniaoMensalMes(mesKey)}}`, items, {{ ocultarCategoria: true }});
}}
function openModalReuniaoMensalOutros(mesKey) {{
  const items = itensReuniaoMensalPorMes(mesKey).filter(r => REUNIAO_MENSAL_CATEGORIAS.indexOf(r.category || 'Sem categoria') === -1);
  renderPainelExecutivo(`Outros — ${{labelReuniaoMensalMes(mesKey)}}`, items);
}}
function openModalReuniaoMensalTotal(mesKey) {{
  renderPainelExecutivo(`Chamados atendidos (Suporte) — ${{labelReuniaoMensalMes(mesKey)}}`, itensReuniaoMensalPorMes(mesKey));
}}
function openModalReuniaoMensalPrimeiraResposta(mesKey) {{
  const items = itensReuniaoMensalPorMes(mesKey).filter(isPrimeiraResposta);
  renderPainelExecutivo(`Resolvidos c/ 1a resposta — ${{labelReuniaoMensalMes(mesKey)}}`, items);
}}
function openModalReuniaoMensalReaberturas(mesKey) {{
  const items = itensReuniaoMensalPorMes(mesKey).filter(r => foiReaberto(r));
  renderPainelExecutivo(`Chamados reabertos — ${{labelReuniaoMensalMes(mesKey)}}`, items);
}}
function openModalReuniaoMensalPesquisa(mesKey) {{
  renderPainelExecutivo(`Chamados com pesquisa de satisfacao respondida — ${{labelReuniaoMensalMes(mesKey)}}`, pesquisaDoRecorte(itensReuniaoMensalPorMes(mesKey)).itens);
}}
function openModalReuniaoMensalSla(mesKey, escopo) {{
  let items = itensReuniaoMensalPorMes(mesKey);
  if (escopo === 'suporte') items = items.filter(r => CATEGORIAS_EXCLUIDAS_SLA_SUPORTE.indexOf(r.category || 'Sem categoria') === -1);
  else items = items.filter(r => CATEGORIAS_EXCLUIDAS_SLA_EMITEAI.indexOf(r.category || 'Sem categoria') === -1);
  items = items.filter(r => entraSla(r));
  const escopoLabel = escopo === 'suporte' ? 'Suporte' : 'EmiteAi';
  renderPainelExecutivo(`Chamados considerados no SLA ${{escopoLabel}} — ${{labelReuniaoMensalMes(mesKey)}}`, items);
}}

// ============================================================
// Aba Fluxograma — fluxo de atendimento (Entrada -> Triagem -> N1 -> N2 -> Task/Dev -> Validacao
// cliente -> Encerramento), com filtro por mes+cliente pros dados gerais, busca de chamado por numero
// (mostra em qual etapa esta, proximos passos clicaveis e linha do tempo por status), e paineis de
// Entrada (por canal) e Desenvolvimento (por categoria) — tudo interativo (clique abre a lista).
// ============================================================
const FLOW_MAIN_STAGES = [
  {{ key: 'entrada', title: 'Entrada', sub: 'E-mail, WhatsApp/chat ou portal Movidesk' }},
  {{ key: 'triagem', title: 'Triagem inicial', sub: 'Vendas / Implantacao / Suporte' }},
  {{ key: 'n1', title: 'N1', sub: 'Analise inicial — apoio do N3 (Multiplicador) quando necessario' }},
  {{ key: 'n2', title: 'N2', sub: "Repasse tecnico ('Em atendimento - N2')" }},
  {{ key: 'task_dev', title: 'Task / Desenvolvimento', sub: "Fila de dev ('Aguardando Desenvolvimento')" }},
  {{ key: 'validacao_impedimento', title: 'Em Validacao / Impedimento', sub: "Log do Azure DevOps: task em validacao ou com impedimento" }},
  {{ key: 'validacao_cliente', title: 'Validacao do cliente', sub: "Chamado 'Resolvido', aguardando confirmacao" }},
  {{ key: 'encerrado', title: 'Encerramento', sub: 'Manual (cliente confirma) ou automatico em 3 dias' }},
];
const FLOW_SECONDARY_STAGE = {{ key: 'pendente_usuario', title: 'Pendente Usuario', sub: "'Aguardando Cliente' — volta ao N1 quando o cliente responde, ou encerra em 3 dias sem resposta" }};
// Cor de cada etapa — usada tanto nas etiquetas quanto na barra de linha do tempo (gantt) do chamado.
const STAGE_COLORS = {{
  entrada: '#82829C', triagem: '#F87171', n1: '#ED6DA2', n2: '#F59E0B',
  task_dev: '#8B5CF6', validacao_impedimento: '#FB923C', pendente_usuario: '#38BDF8', validacao_cliente: '#34D399', encerrado: '#6B7280',
}};
// Mapeamento aproximado do codigo "origin" do Movidesk pra um rotulo legivel — o unico 100% confirmado
// no codigo e o 24 (Chat, ja usado nas metricas de chat existentes); os demais seguem a documentacao
// publica do Movidesk. Editar aqui caso algum codigo apareca com o rotulo errado.
const ORIGIN_LABELS = {{ 1: 'E-mail', 2: 'Portal', 3: 'Telefone', 9: 'WhatsApp', 10: 'Rede social', 24: 'Chat' }};
function originLabel(origin) {{
  if (origin === null || origin === undefined) return 'Nao informado';
  return ORIGIN_LABELS[origin] || `Outro (codigo ${{origin}})`;
}}

// Mapeia o status atual do Movidesk pra uma etapa do fluxo (aproximado — o Movidesk nao tem um campo
// proprio de "etapa do fluxo", so status; alguns status de espera especificos, tipo Aguardando
// Terceiros/Sefaz-ANTT/Squad GNRE, ficam agrupados dentro da etapa tecnica corrente por simplicidade).
function stageOfStatus(status) {{
  if (status === 'Novo') return 'triagem';
  if (status === 'Em atendimento') return 'n1';
  if (status === 'Aguardando Cliente') return 'pendente_usuario';
  if (status === N2_HANDOFF_STATUS) return 'n2';
  if (isDevQueueStatus(status)) return 'task_dev';
  if (status === 'Resolvido') return 'validacao_cliente';
  if (status === 'Fechado' || status === 'Cancelado') return 'encerrado';
  if (status === 'Em atendimento - CS') return 'triagem';
  return 'n1';
}}

// Proximas opcoes possiveis a partir de cada ETAPA (nao status) — usadas tanto no texto quanto nos
// pills clicaveis (cada pill abre a lista de chamados que estao hoje na etapa de destino).
const FLOW_NEXT_OPTIONS = {{
  entrada: [['triagem', 'Triagem inicial']],
  triagem: [['n1', 'N1 (Suporte)']],
  n1: [['n2', 'N2'], ['pendente_usuario', 'Pendente Usuario'], ['validacao_cliente', 'Resolver (Validacao cliente)']],
  pendente_usuario: [['n1', 'N1'], ['n2', 'N2'], ['encerrado', 'Encerrar por timeout (3 dias)']],
  n2: [['validacao_cliente', 'Resolver (task retornada)'], ['n1', 'Resolve e devolve ao N1'], ['task_dev', 'Abre task (Desenvolvimento)']],
  task_dev: [['validacao_impedimento', 'Em validacao / impedimento']],
  validacao_impedimento: [['pendente_usuario', 'Validado — Pendente Usuario'], ['task_dev', 'Retorna pro Desenvolvimento']],
  validacao_cliente: [['encerrado', 'Encerramento']],
  encerrado: [],
}};

function proximosPassosTexto(status) {{
  if (status === 'Novo') {{
    return "Chamado na fila, aguardando o N1 iniciar a analise (ou o N3 apoiar, se necessario).";
  }}
  if (status === 'Em atendimento') {{
    return "O N1 pode: <b>resolver diretamente</b> (o chamado segue para validacao do cliente), <b>colocar Aguardando Cliente</b> (Pendente Usuario, quando falta informacao do cliente), ou <b>repassar para 'Em atendimento - N2'</b> quando o caso exige um nivel tecnico mais aprofundado. O N3 (Multiplicador) pode apoiar o N1 em qualquer uma dessas etapas.";
  }}
  if (status === 'Aguardando Cliente') {{
    return "Se o cliente responder, o chamado volta para o N1 (status 'Em atendimento'). Se nao houver resposta, o chamado e <b>encerrado automaticamente em 3 dias corridos</b>.";
  }}
  if (status === N2_HANDOFF_STATUS) {{
    return "O N2 pode: <b>resolver diretamente</b>, informar o cliente e devolver o chamado ao N1 (fila 'Em atendimento'), ou <b>abrir task para o desenvolvimento</b> ('Aguardando Desenvolvimento') — nesse caso o N2 assume tanto o chamado quanto a task.";
  }}
  if (isDevQueueStatus(status)) {{
    return "A task pode retornar ao N2 de 3 formas: <b>Em validacao</b> (o N2 testa a entrega e pede ao cliente para validar), <b>Em impedimento</b> (o N2 trata o motivo antes de prosseguir), ou <b>de volta para 'A Fazer'</b> se a task nao tiver a analise de negocio e a resolucao do problema claras (o desenvolvedor responsavel e mencionado no comentario do Azure DevOps para reforco).";
  }}
  if (status === 'Resolvido') {{
    return "Chamado aguardando validacao do cliente: se o cliente confirmar a solucao, o chamado e <b>encerrado manualmente</b>; se nao houver resposta, e <b>encerrado automaticamente apos 3 dias corridos</b>.";
  }}
  if (status === 'Fechado' || status === 'Cancelado') {{
    return "Fluxo encerrado — nao ha proximos passos.";
  }}
  if (isGovWaitStatus(status)) {{
    return "Aguardando retorno de orgao governamental (SEFAZ/ANTT/Portal Nacional da GNRE) — por contrato, o SLA fica pausado enquanto o chamado estiver neste status. Ao retomar, o chamado volta pro atendimento (N1/N2).";
  }}
  if (status === 'Em atendimento - CS') {{
    return "Chamado em atendimento pelo time de Implantacao/CS (fora do fluxo de Suporte).";
  }}
  return `Aguardando retorno de terceiro ou etapa intermediaria ('${{esc(status || '-')}}') antes de prosseguir no fluxo de atendimento tecnico.`;
}}

// Tempo medio (por visita ao status) em um status especifico — direto do historico de status.
function avgTimeInStatus(items, status) {{
  const durs = [];
  items.forEach(r => (r.statusHistories || []).forEach(h => {{
    if (h.status === status && h.permanencyTimeFullTime) durs.push(h.permanencyTimeFullTime / 3600);
  }}));
  return avg(durs);
}}

// --- Log do Azure DevOps embutido em notas do chamado ---
// O Movidesk nao tem status proprio de "task em validacao/impedimento" — essa informacao chega como
// uma nota automatica no formato "Usuario: X \n Status: Validacao/Impedimento/... \n Comentario: Y".
// getFullActions busca o historico completo de acoes do chamado, priorizando o que ja vier junto no
// proprio registro (campo actions) e caindo pro GOV_ACTIONS_BY_ID/ACTIONS_BY_ID (que ja cobrem, hoje,
// todo chamado aberto + os tecnicos resolvidos no mes corrente).
function getFullActions(ticket) {{
  if (ticket.actions && ticket.actions.length) return ticket.actions;
  const key = String(ticket.id);
  return GOV_ACTIONS_BY_ID[key] || ACTIONS_BY_ID[key] || [];
}}
// Retorna todos os logs de status do devops (ordenados do mais antigo pro mais recente).
function devopsStatusLogs(ticket) {{
  return getFullActions(ticket)
    .map(a => {{
      const m = DEVOPS_STATUS_RE.exec((a.description || '').trim());
      return m ? {{ usuario: m[1].trim(), status: m[2].trim(), comentario: m[3].trim(), createdDate: a.createdDate }} : null;
    }})
    .filter(Boolean)
    .sort((a,b) => new Date(a.createdDate) - new Date(b.createdDate));
}}
// O log mais recente = o status atual da task no board do devops.
function devopsSubStatusForTicket(ticket) {{
  const logs = devopsStatusLogs(ticket);
  return logs.length ? logs[logs.length - 1] : null;
}}
// Etapa efetiva do chamado: igual ao stageOfStatus, mas com override quando o log do devops indicar
// que a task esta em validacao ou impedimento (o status do Movidesk pode continuar "Em atendimento").
function effectiveStageForTicket(ticket) {{
  const sub = devopsSubStatusForTicket(ticket);
  if (sub) {{
    const s = sub.status.toLowerCase();
    if (s.indexOf('valida') !== -1 || s.indexOf('impediment') !== -1) return 'validacao_impedimento';
  }}
  return stageOfStatus(ticket.status);
}}
// Ha quanto tempo a task esta no sub-status atual do devops (desde o log mais recente ate agora).
function devopsSubStatusDurationH(sub) {{
  if (!sub) return null;
  return (new Date() - new Date(sub.createdDate)) / 3600000;
}}

// Quanto tempo o N2 levou pra agir depois do ultimo log de Validacao/Impedimento do devops: mede do
// log ate a PROXIMA mudanca de status do chamado, e classifica o desfecho — "validado" quando o N2
// confirmou que corrigiu e colocou Pendente Usuario ('Aguardando Cliente'), ou "retornou_dev" quando
// devolveu pra fila de desenvolvimento (task nao estava pronta).
function n2ReactionAfterDevopsLog(ticket) {{
  const logs = devopsStatusLogs(ticket).filter(l => l.status.toLowerCase().indexOf('valida') !== -1 || l.status.toLowerCase().indexOf('impediment') !== -1);
  if (!logs.length) return null;
  const lastLog = logs[logs.length - 1];
  const logDate = new Date(lastLog.createdDate);
  const hist = (ticket.statusHistories || []).slice().sort((a,b) => new Date(a.changedDate) - new Date(b.changedDate));
  const next = hist.find(h => new Date(h.changedDate) > logDate);
  if (!next) return null;
  const durH = (new Date(next.changedDate) - logDate) / 3600000;
  const outcome = next.status === 'Aguardando Cliente' ? 'validado' : (isDevQueueStatus(next.status) ? 'retornou_dev' : 'outro');
  return {{ durH, outcome, nextStatus: next.status }};
}}
// Media do tempo de reacao do N2 apos o log do devops, separada por desfecho — usada no card
// "Em Validacao / Impedimento" da visao geral. So calculavel pra chamados cujas acoes completas estao
// disponiveis (hoje: todo chamado aberto, mais os tecnicos resolvidos no mes corrente).
function computeN2ReactionStats(items) {{
  const durs = {{ validado: [], retornou_dev: [] }};
  items.forEach(r => {{
    const reaction = n2ReactionAfterDevopsLog(r);
    if (reaction && durs[reaction.outcome]) durs[reaction.outcome].push(reaction.durH);
  }});
  return {{
    mediaValidado: avg(durs.validado), nValidado: durs.validado.length,
    mediaRetornouDev: avg(durs.retornou_dev), nRetornouDev: durs.retornou_dev.length,
  }};
}}

// Tempo que o usuario ficou na conversa de chat antes de virar chamado — aproximado, parseando os
// horarios (DD/MM/AAAA HH:MM) que aparecem no texto da transcricao (1a acao do chamado). So funciona
// pra chamados abertos (RESOLVED_MONTHS nao guarda a descricao da 1a acao).
function tempoNoChatH(ticket) {{
  if (ticket.origin !== 24 && !ticket.chatGroup) return null;
  const desc = ticket.description || '';
  const matches = Array.from(desc.matchAll(/(\d{{2}})\/(\d{{2}})\/(\d{{4}}) (\d{{2}}):(\d{{2}})/g));
  if (matches.length < 2) return null;
  const times = matches.map(m => new Date(+m[3], +m[2]-1, +m[1], +m[4], +m[5]).getTime());
  return (Math.max(...times) - Math.min(...times)) / 3600000;
}}

// Tempo REAL (nao media) que ESTE chamado passou em cada etapa, somando o historico de status dele —
// usado quando um chamado especifico e carregado, pra anotar cada card com o tempo daquele chamado.
function stageDurationsForTicket(hist) {{
  const totals = {{}};
  const now = new Date();
  hist.forEach((h,i) => {{
    const key = stageOfStatus(h.status);
    let durH;
    if (h.permanencyTimeFullTime) durH = h.permanencyTimeFullTime / 3600;
    else if (i === hist.length - 1) durH = (now - new Date(h.changedDate)) / 3600000;
    else durH = 0;
    totals[key] = (totals[key] || 0) + durH;
  }});
  return totals;
}}

// --- Filtros de mes/cliente para os dados GERAIS da aba (times/contagens agregadas) ---
const selMesFluxo = document.getElementById('selMesFluxo');
const selClienteFluxo = document.getElementById('selClienteFluxo');
populateSelect(selMesFluxo, Object.keys(MONTH_LABELS).map(k => [k, MONTH_LABELS[k]]));

function fluxoResolvedScope() {{
  const items = RESOLVED_MONTHS[selMesFluxo.value] || [];
  return selClienteFluxo.value ? items.filter(r => r.clientOrg === selClienteFluxo.value) : items;
}}
function fluxoOpenScope() {{
  return selClienteFluxo.value ? TICKETS.filter(t => t.clientOrg === selClienteFluxo.value) : TICKETS;
}}
function refreshClienteFluxoOptions() {{
  const clientes = new Set([
    ...(RESOLVED_MONTHS[selMesFluxo.value] || []).map(r => r.clientOrg),
    ...TICKETS.map(t => t.clientOrg),
  ].filter(Boolean));
  const clientesList = Array.from(clientes).sort((a,b) => a.localeCompare(b));
  const prev = selClienteFluxo.value;
  populateSelect(selClienteFluxo, [['', 'Todos os clientes'], ...clientesList.map(c => [c, c])]);
  if (clientesList.indexOf(prev) !== -1) selClienteFluxo.value = prev;
}}

// Contagem AO VIVO (respeitando o filtro de cliente) de chamados abertos em cada etapa — clicar abre a
// lista. Usa a etapa EFETIVA (considera o log do devops), entao um chamado com task em impedimento
// aparece em "Em Validacao / Impedimento", nao em "Task / Desenvolvimento".
function ticketsNaEtapa(key) {{
  return fluxoOpenScope().filter(t => effectiveStageForTicket(t) === key);
}}
function abrirModalEtapaFluxo(key, titulo) {{
  renderModal(`${{titulo}} — chamados abertos agora`, ticketsNaEtapa(key), 'open');
}}

// Pills com as proximas etapas possiveis a partir de uma etapa — aparecem em TODOS os cards, com ou
// sem chamado selecionado (sem chamado: mostra o fluxo generico; com chamado: os pills continuam
// clicaveis abrindo a lista de chamados na etapa de destino).
// takenKey = a etapa de destino que o chamado REALMENTE seguiu a partir daqui (quando ha um chamado
// selecionado) — o pill correspondente ganha destaque (borda solida + fundo na cor da etapa).
function flowNextPillsHtml(key, takenKey) {{
  const opcoes = FLOW_NEXT_OPTIONS[key] || [];
  if (!opcoes.length) return '';
  return `<div class="flow-next-options">${{opcoes.map(([k, label]) => {{
    const cor = STAGE_COLORS[k] || '#878799';
    const taken = takenKey && k === takenKey;
    const style = taken ? `border-color:${{cor}}; background:${{cor}}; color:#1B1B33; font-weight:700;` : `border-color:${{cor}};`;
    return `<span class="flow-next-pill" style="${{style}}" onclick="event.stopPropagation(); abrirModalEtapaFluxo(${{jsStr(k)}}, ${{jsStr(label)}})">${{taken ? '✓' : '→'}} ${{esc(label)}}</span>`;
  }}).join('')}}</div>`;
}}

// extras[key] = HTML adicional pra anexar dentro do card daquela etapa (ex.: canal de entrada + tempo
// no chat, ou o comentario do devops) — so preenchido quando ha um chamado especifico carregado.
// takenNextMap[key] = etapa de destino que o chamado selecionado realmente seguiu a partir de "key".
// Reconstroi, pra UM chamado, o caminho de etapas ja percorridas (na ordem em que aconteceram) e a
// etapa efetiva atual — mesma logica usada em varios pontos, isolada aqui pra ser reaproveitada tanto
// no card individual quanto na grade inteira.
function computeTicketFlowPath(ticket) {{
  const curStage = effectiveStageForTicket(ticket);
  const devopsSub = devopsSubStatusForTicket(ticket);
  const hist = (ticket.statusHistories || []).slice().sort((a,b) => new Date(a.changedDate) - new Date(b.changedDate));
  const rawSeq = ['entrada', ...hist.map(h => stageOfStatus(h.status))];
  devopsStatusLogs(ticket).forEach(l => {{
    const s = l.status.toLowerCase();
    if (s.indexOf('valida') !== -1 || s.indexOf('impediment') !== -1) rawSeq.push('validacao_impedimento');
  }});
  const path = [];
  rawSeq.forEach(k => {{ if (path[path.length - 1] !== k) path.push(k); }});
  if (path[path.length - 1] !== curStage) path.push(curStage);
  return {{ curStage, devopsSub, hist, path: Array.from(new Set(path)) }};
}}

const FLOW_CLICKAVEL = ['n1', 'n2', 'task_dev', 'validacao_impedimento', 'pendente_usuario', 'validacao_cliente', 'encerrado', 'triagem'];

// Diagrama central — um card por etapa (nao por chamado), no visual claro do EmiteAi (mesma paleta
// da grade de cargas do sistema real): verde = ja passou, ambar = etapa atual, vermelho = impedimento,
// cinza = ainda nao chegou. extras[key] = HTML extra pra anexar dentro do card daquela etapa (ex.:
// canal de entrada + tempo no chat, ou o comentario do devops) — so preenchido com chamado carregado.
// takenNextMap[key] = etapa de destino que o chamado selecionado realmente seguiu a partir de "key".
function renderFlowDiagram(currentKey, stageTimes, extras, perTicket, visitedKeys, takenNextMap, blockedKey) {{
  extras = extras || {{}};
  visitedKeys = visitedKeys || [];
  takenNextMap = takenNextMap || {{}};
  const boxHtml = (s) => {{
    const clickavel = FLOW_CLICKAVEL.indexOf(s.key) !== -1;
    const tempo = stageTimes[s.key];
    const qtd = clickavel ? ticketsNaEtapa(s.key).length : null;
    const isCurrent = s.key === currentKey;
    const isBlocked = isCurrent && s.key === blockedKey;
    const isDone = !isCurrent && visitedKeys.indexOf(s.key) !== -1;
    const attrs = clickavel ? `tabindex="0" role="button" onclick="abrirModalEtapaFluxo(${{jsStr(s.key)}}, ${{jsStr(s.title)}})" onkeydown="if(event.key==='Enter')abrirModalEtapaFluxo(${{jsStr(s.key)}}, ${{jsStr(s.title)}})"` : '';
    return `<div class="flow-box ${{isBlocked ? 'flow-blocked' : (isCurrent ? 'flow-current' : '')}} ${{isDone ? 'flow-done' : ''}} ${{clickavel ? 'flow-clickable' : ''}}" id="flowbox-${{s.key}}" data-pid="${{s.key}}" ${{attrs}}>
      <div class="flow-title">${{esc(s.title)}}</div>
      <div class="flow-sub">${{esc(s.sub)}}</div>
      ${{tempo !== undefined && tempo !== null ? `<div class="flow-time">⏱ ${{perTicket ? 'tempo' : 'media'}}: ${{fmtH(tempo)}}</div>` : ''}}
      ${{qtd !== null ? `<div class="flow-count">${{qtd}} agora</div>` : ''}}
      ${{extras[s.key] || ''}}
      ${{flowNextPillsHtml(s.key, takenNextMap[s.key])}}
    </div>`;
  }};
  const mainRow = FLOW_MAIN_STAGES.map(boxHtml).join('');
  document.getElementById('flowDiagram').innerHTML = `
    <div class="flow-row" id="flowRowMain">${{mainRow}}</div>
    <div class="flow-row" id="flowRowSecundaria" style="max-width:280px;">${{boxHtml(FLOW_SECONDARY_STAGE)}}</div>
  `;
  enhanceFlowBoxes('flowRowMain');
  enhanceFlowBoxes('flowRowSecundaria');
}}

// Permite arrastar (reordenar) e redimensionar os cards do fluxograma, igual ao enhancePanels() usado
// nas outras abas, mas adaptado pros .flow-box (identificados pela propria chave da etapa, que e
// estavel entre re-renders — assim a ordem/tamanho salvos sobrevivem a toda busca/filtro novo).
function enhanceFlowBoxes(containerId) {{
  const container = document.getElementById(containerId);
  if (!container) return;
  const boxes = Array.from(container.querySelectorAll(':scope > .flow-box'));
  boxes.forEach(p => {{
    p.classList.add('resizable');
    const savedSize = localStorage.getItem('flowboxsize_' + p.dataset.pid);
    if (savedSize) {{
      try {{
        const s = JSON.parse(savedSize);
        if (s.w) {{ p.style.width = s.w; p.style.flexGrow = '0'; p.style.flexShrink = '0'; p.style.flexBasis = 'auto'; }}
        if (s.h) p.style.height = s.h;
        if (s.ml) p.style.marginLeft = s.ml;
        if (s.mt) p.style.marginTop = s.mt;
      }} catch(e) {{}}
    }}

    attachResizeHandles(p, 140, 90, el => localStorage.setItem('flowboxsize_' + p.dataset.pid, JSON.stringify({{w: el.style.width, h: el.style.height, ml: el.style.marginLeft, mt: el.style.marginTop}})));

    const titleEl = p.querySelector('.flow-title');
    if (titleEl && !titleEl.querySelector('.drag-handle')) {{
      const handle = document.createElement('span');
      handle.className = 'drag-handle';
      handle.textContent = '⠿';
      handle.title = 'Arrastar para reordenar';
      handle.addEventListener('mousedown', e => {{ e.stopPropagation(); p.setAttribute('draggable', 'true'); }});
      handle.addEventListener('click', e => {{ e.stopPropagation(); }});
      titleEl.appendChild(handle);
    }}
    p.addEventListener('dragstart', e => {{ e.dataTransfer.setData('text/plain', p.dataset.pid); p.classList.add('dragging'); }});
    p.addEventListener('dragend', () => {{ p.removeAttribute('draggable'); p.classList.remove('dragging'); saveFlowBoxOrder(containerId); }});
    p.addEventListener('dragover', e => {{ e.preventDefault(); p.classList.add('drag-over'); }});
    p.addEventListener('dragleave', () => p.classList.remove('drag-over'));
    p.addEventListener('drop', e => {{
      e.preventDefault();
      p.classList.remove('drag-over');
      const draggedId = e.dataTransfer.getData('text/plain');
      const dragged = container.querySelector(`[data-pid="${{draggedId}}"]`);
      if (dragged && dragged !== p) {{
        const all = Array.from(container.children);
        if (all.indexOf(dragged) < all.indexOf(p)) p.after(dragged); else p.before(dragged);
        saveFlowBoxOrder(containerId);
      }}
    }});
  }});
  const savedOrder = localStorage.getItem('flowboxorder_' + containerId);
  if (savedOrder) {{
    try {{
      JSON.parse(savedOrder).forEach(pid => {{
        const el = container.querySelector(`[data-pid="${{pid}}"]`);
        if (el) container.appendChild(el);
      }});
    }} catch(e) {{}}
  }}
}}
function saveFlowBoxOrder(containerId) {{
  const container = document.getElementById(containerId);
  if (!container) return;
  const order = Array.from(container.querySelectorAll(':scope > .flow-box')).map(p => p.dataset.pid);
  localStorage.setItem('flowboxorder_' + containerId, JSON.stringify(order));
}}

// Barras clicaveis genericas (reaproveita o estilo .bar-row ja usado em outras abas).
function fluxoBarsHtml(grupos, onclickFor) {{
  if (!grupos.length) return '<div class="empty-msg">Sem dados no periodo/cliente selecionado</div>';
  const top = Math.max(...grupos.map(([,items]) => items.length), 1);
  return grupos.map(([label, items]) => `
    <div class="bar-row" onclick="${{onclickFor(label, items)}}">
      <div class="bar-label" style="width:auto; flex:1;">${{esc(label)}}</div>
      <div class="bar-track"><div class="bar-fill" style="width:${{(items.length/top*100).toFixed(0)}}%"></div></div>
      <div class="bar-value">${{items.length}}</div>
    </div>`).join('');
}}

// ---- Renderiza os dados GERAIS da aba (nada selecionado) — respeitando mes+cliente ----
function renderFluxoAgregado() {{
  const resolvedScope = fluxoResolvedScope();
  const openScope = fluxoOpenScope();
  const comHistorico = resolvedScope.filter(r => (r.statusHistories || []).length);
  const ciclos = comHistorico.map(calcularCicloAtendimentoTecnico).filter(Boolean);
  // Tempo em Validacao/Impedimento: como isso vem de um log de nota (nao um status do Movidesk),
  // calcula em cima dos chamados ABERTOS que estao la agora — "ha quanto tempo esta parado nessa
  // etapa", que e a pergunta que importa no dia a dia (diferente de uma media historica de meses).
  const emValidacaoImpedimento = openScope.filter(t => effectiveStageForTicket(t) === 'validacao_impedimento');
  const stageTimes = {{
    triagem: avgTimeInStatus(comHistorico, 'Novo'),
    n1: avg(ciclos.filter(c => c.tempoRepasseN1H !== null).map(c => c.tempoRepasseN1H)),
    n2: avg(ciclos.filter(c => c.tempoAberturaTaskH !== null).map(c => c.tempoAberturaTaskH)),
    task_dev: avg(ciclos.filter(c => c.devopsH !== null).map(c => c.devopsH)),
    validacao_impedimento: avg(emValidacaoImpedimento.map(t => devopsSubStatusDurationH(devopsSubStatusForTicket(t))).filter(v => v !== null)),
    pendente_usuario: avgTimeInStatus(comHistorico, 'Aguardando Cliente'),
    encerrado: avgTimeInStatus(comHistorico, 'Resolvido'),
  }};
  // Tempo que o N2 leva pra agir depois do log de Validacao/Impedimento do devops — separado por
  // desfecho (validou e colocou Pendente Usuario, ou devolveu pra fila de dev). So calculavel pra
  // chamados com acoes completas disponiveis (hoje: abertos + tecnicos resolvidos no mes corrente).
  const n2Reaction = computeN2ReactionStats(comHistorico.concat(openScope));
  renderFlowDiagram(null, stageTimes, {{}});
  renderFluxoGanttAgregado(stageTimes);
  renderResumoEtapasHtml(stageTimes);
  document.getElementById('fluxoTimelineSub').textContent = `Media geral (${{selClienteFluxo.value || 'todos os clientes'}}, ${{MONTH_LABELS[selMesFluxo.value]}}) — busque um chamado pra ver a linha do tempo real dele`;
  document.getElementById('fluxoResumoEtapasSub').textContent = 'Soma de tempo por etapa (media geral)';

  // Entrada por canal — AO VIVO (backlog atual), respeitando o filtro de cliente.
  const porOrigem = {{}};
  openScope.forEach(t => {{ const l = originLabel(t.origin); (porOrigem[l] = porOrigem[l] || []).push(t); }});
  const gruposOrigem = Object.entries(porOrigem).sort((a,b) => b[1].length - a[1].length);
  document.getElementById('fluxoEntradaSub').textContent = `${{openScope.length}} chamados abertos agora, por forma de abertura`;
  document.getElementById('fluxoEntradaBars').innerHTML = fluxoBarsHtml(gruposOrigem,
    (label) => `renderModal(${{jsStr(label + ' — chamados abertos agora')}}, TICKETS.filter(t=>originLabel(t.origin)===${{jsStr(label)}}${{selClienteFluxo.value ? ' && t.clientOrg===' + jsStr(selClienteFluxo.value) : ''}}), 'open')`);

  // Em desenvolvimento por categoria — AO VIVO, respeitando o filtro de cliente.
  const emDev = ticketsNaEtapa('task_dev');
  const porCategoria = {{}};
  emDev.forEach(t => {{ const c = (t.category || 'Sem categoria').toUpperCase(); (porCategoria[c] = porCategoria[c] || []).push(t); }});
  const gruposCategoria = Object.entries(porCategoria).sort((a,b) => b[1].length - a[1].length);
  document.getElementById('fluxoDevBars').innerHTML = fluxoBarsHtml(gruposCategoria,
    (label) => `renderModal(${{jsStr(label + ' em desenvolvimento')}}, ticketsNaEtapa('task_dev').filter(t=>(t.category||'Sem categoria').toUpperCase()===${{jsStr(label)}}), 'open')`);

  // SLA de repasse N2 — tempo medio observado (repasse N1) por classificacao, no escopo selecionado.
  const slaLinhas = [
    {{ nome: 'Urgente', prazo: '15 minutos', obs: 'Atendimento imediato', filtro: r => r.urgency === 'Urgente' }},
    {{ nome: 'Bug alto', prazo: '1 hora', obs: 'Atendimento prioritario', filtro: r => r.category === 'Bug' && r.urgency === 'Alta' }},
    {{ nome: 'Bug medio', prazo: '8 horas', obs: 'Desde que fornecida solucao de contorno ao usuario', filtro: r => r.category === 'Bug' && r.urgency === 'Média' }},
  ];
  const slaRows = slaLinhas.map(l => {{
    const subset = ciclos.filter((c,i) => l.filtro(comHistorico[i]) && c.tempoRepasseN1H !== null);
    const media = avg(subset.map(c => c.tempoRepasseN1H));
    return `<tr><td>${{l.nome}}</td><td>${{l.prazo}}</td><td>${{media !== null ? fmtH(media) + ` (${{subset.length}})` : '-'}}</td><td>${{l.obs}}</td></tr>`;
  }});
  if (n2Reaction.nValidado || n2Reaction.nRetornouDev) {{
    slaRows.push(`<tr><td>N2 apos log do Azure</td><td>—</td><td>${{n2Reaction.mediaValidado !== null ? fmtH(n2Reaction.mediaValidado) : '-'}} p/ validar (${{n2Reaction.nValidado}})</td><td>${{n2Reaction.mediaRetornouDev !== null ? fmtH(n2Reaction.mediaRetornouDev) : '-'}} p/ devolver ao dev (${{n2Reaction.nRetornouDev}})</td></tr>`);
  }}
  document.getElementById('fluxoSlaTbody').innerHTML = slaRows.join('');
}}

function findTicketByProtocol(protocol) {{
  protocol = String(protocol || '').trim();
  if (!protocol) return null;
  let t = TICKETS.find(x => String(x.protocol) === protocol);
  if (t) return t;
  for (const k of ['0', '1', '2']) {{
    t = (RESOLVED_MONTHS[k] || []).find(x => String(x.protocol) === protocol);
    if (t) return t;
  }}
  t = RESOLVED_TODAY.find(x => String(x.protocol) === protocol);
  if (t) return t;
  return null;
}}

// Barra colorida (gantt) com o tempo em cada etapa do historico de status do chamado.
function renderFluxoGantt(hist) {{
  if (!hist.length) {{ document.getElementById('fluxoGantt').innerHTML = ''; return; }}
  const now = new Date();
  const dursH = hist.map((h,i) => {{
    if (h.permanencyTimeFullTime) return h.permanencyTimeFullTime / 3600;
    if (i === hist.length - 1) return Math.max(0.1, (now - new Date(h.changedDate)) / 3600000);
    return 0.1;
  }});
  const total = dursH.reduce((s,v) => s+v, 0) || 1;
  const segs = hist.map((h,i) => {{
    const key = stageOfStatus(h.status);
    const pct = (dursH[i] / total * 100).toFixed(2);
    return `<div class="flow-gantt-seg" style="width:${{pct}}%; background:${{STAGE_COLORS[key] || '#82829C'}};" title="${{esc(h.status)}} — ${{fmtH(dursH[i])}}"></div>`;
  }}).join('');
  const legendKeys = Array.from(new Set(hist.map(h => stageOfStatus(h.status))));
  const legend = legendKeys.map(k => {{
    const def = [...FLOW_MAIN_STAGES, FLOW_SECONDARY_STAGE].find(s => s.key === k);
    return `<div class="flow-gantt-legend-item"><span class="flow-gantt-swatch" style="background:${{STAGE_COLORS[k]}};"></span>${{esc(def ? def.title : k)}}</div>`;
  }}).join('');
  document.getElementById('fluxoGantt').innerHTML = `<div class="flow-gantt">${{segs}}</div><div class="flow-gantt-legend">${{legend}}</div>`;
}}

// Barra geral (sem chamado selecionado): mesma barra colorida, mas com a proporcao das MEDIAS de
// tempo por etapa (nao o historico real de um chamado especifico).
function renderFluxoGanttAgregado(stageTimes) {{
  const todasEtapas = [...FLOW_MAIN_STAGES, FLOW_SECONDARY_STAGE];
  const comTempo = todasEtapas.filter(s => stageTimes[s.key] !== undefined && stageTimes[s.key] !== null && stageTimes[s.key] > 0);
  if (!comTempo.length) {{ document.getElementById('fluxoGantt').innerHTML = ''; return; }}
  const total = comTempo.reduce((s,e) => s + stageTimes[e.key], 0) || 1;
  const segs = comTempo.map(s => {{
    const pct = (stageTimes[s.key] / total * 100).toFixed(2);
    return `<div class="flow-gantt-seg" style="width:${{pct}}%; background:${{STAGE_COLORS[s.key] || '#82829C'}};" title="${{esc(s.title)}} — media ${{fmtH(stageTimes[s.key])}}"></div>`;
  }}).join('');
  const legend = comTempo.map(s => `<div class="flow-gantt-legend-item"><span class="flow-gantt-swatch" style="background:${{STAGE_COLORS[s.key]}};"></span>${{esc(s.title)}}</div>`).join('');
  document.getElementById('fluxoGantt').innerHTML = `<div class="flow-gantt">${{segs}}</div><div class="flow-gantt-legend">${{legend}}</div>`;
}}

// Lista de barras (nao a barra unica de linha do tempo) com a SOMA de tempo por etapa — usada tanto
// pro chamado especifico (soma o historico dele) quanto pro geral (media do periodo/cliente).
function renderResumoEtapasHtml(stageTimes) {{
  const todasEtapas = [...FLOW_MAIN_STAGES, FLOW_SECONDARY_STAGE];
  const comTempo = todasEtapas
    .filter(s => stageTimes[s.key] !== undefined && stageTimes[s.key] !== null && stageTimes[s.key] > 0)
    .sort((a,b) => stageTimes[b.key] - stageTimes[a.key]);
  if (!comTempo.length) {{
    document.getElementById('fluxoResumoEtapas').innerHTML = '<div class="empty-msg">Sem dados de tempo por etapa</div>';
    return;
  }}
  const top = Math.max(...comTempo.map(s => stageTimes[s.key]));
  document.getElementById('fluxoResumoEtapas').innerHTML = comTempo.map(s => `
    <div class="bar-row" style="cursor:default;">
      <div class="bar-label" style="width:170px;"><span class="flow-gantt-swatch" style="background:${{STAGE_COLORS[s.key]}}; margin-right:6px;"></span>${{esc(s.title)}}</div>
      <div class="bar-track"><div class="bar-fill" style="width:${{(stageTimes[s.key]/top*100).toFixed(0)}}%; background:${{STAGE_COLORS[s.key]}};"></div></div>
      <div class="bar-value" style="width:auto;">${{fmtH(stageTimes[s.key])}}</div>
    </div>`).join('');
}}

function carregarChamadoFluxo(ticket) {{
  if (!ticket) return;
  document.getElementById('fluxoErro').style.display = 'none';
  document.getElementById('fluxoLimparBusca').style.display = '';
  const {{ curStage, hist, path }} = computeTicketFlowPath(ticket);

  // Anota cada card com o tempo REAL deste chamado naquela etapa (nao a media geral).
  const stageTimes = hist.length ? stageDurationsForTicket(hist) : {{}};
  const devopsSub = devopsSubStatusForTicket(ticket);
  const isBlocked = devopsSub && devopsSub.status.toLowerCase().indexOf('impediment') !== -1 && curStage === 'validacao_impedimento';
  if (devopsSub && curStage === 'validacao_impedimento') {{
    stageTimes.validacao_impedimento = devopsSubStatusDurationH(devopsSub);
  }}

  // Extras por card: Entrada mostra o canal e o tempo no chat; Em Validacao/Impedimento mostra o log
  // do devops (quem, quando, comentario).
  const extras = {{}};
  const chatH = tempoNoChatH(ticket);
  extras.entrada = `<div class="flow-sub" style="margin-top:6px;"><b>${{esc(originLabel(ticket.origin))}}</b>${{chatH !== null ? ` · ${{fmtH(chatH)}} no chat` : ''}}</div>`;
  if (devopsSub) {{
    extras.validacao_impedimento = `<div class="flow-sub" style="margin-top:6px;"><b>${{esc(devopsSub.status)}}</b> — ${{esc(devopsSub.usuario)}} em ${{new Date(devopsSub.createdDate).toLocaleString('pt-BR')}}${{devopsSub.comentario ? `<br>"${{esc(devopsSub.comentario)}}"` : ''}}</div>`;
  }}

  // Etapas ja percorridas pelo chamado ate agora (verde no diagrama, exceto a atual que fica ambar ou
  // vermelha se em impedimento) — base pra saber qual pill de "proximo passo" foi realmente seguida.
  const visitedKeys = path;
  const takenNextMap = {{}};
  for (let i = 0; i < path.length - 1; i++) {{ takenNextMap[path[i]] = path[i + 1]; }}

  renderFlowDiagram(curStage, stageTimes, extras, true, visitedKeys, takenNextMap, isBlocked ? curStage : null);
  renderResumoEtapasHtml(stageTimes);
  document.getElementById('fluxoResumoEtapasSub').textContent = 'Soma de tempo por etapa (deste chamado)';
  const catTag = ['Bug','Melhoria','Serviços'].indexOf(ticket.category) !== -1 ? `<span class="flow-stage-tag">${{esc(ticket.category)}}</span>` : '';
  const tempoNaEtapaAtualH = hist.length ? (new Date() - new Date(hist[hist.length-1].changedDate)) / 3600000 : null;
  document.getElementById('fluxoChamadoInfo').innerHTML =
    `Chamado <b>${{ticketLink(ticket.id, ticket.protocol)}}</b> — ${{esc(ticket.subject || '')}} · categoria: ${{esc(ticket.category || '-')}}${{catTag}} · status atual: <b>${{esc(ticket.status || '-')}}</b>${{tempoNaEtapaAtualH !== null ? ` (ha ${{fmtH(tempoNaEtapaAtualH)}} nesta etapa)` : ''}} · tecnico: ${{esc(ticket.ownerName || '-')}} · cliente: ${{esc(ticket.clientOrg || '-')}} · entrada: ${{esc(originLabel(ticket.origin))}}`;

  document.getElementById('fluxoProximosPassos').innerHTML = `<div class="flow-next-steps">${{proximosPassosTexto(ticket.status)}}</div>${{flowNextPillsHtml(curStage)}}`;

  if (hist.length) {{
    renderFluxoGantt(hist);
    document.getElementById('fluxoTimelineSub').textContent = 'Historico de status e tempo em cada etapa (tempo corrido)';
    document.getElementById('fluxoTimeline').innerHTML = hist.map((h,i) => {{
      const durH = (h.permanencyTimeFullTime || 0) / 3600;
      const isLast = i === hist.length - 1;
      return `<div class="flow-timeline-item ${{isLast ? 'is-last' : ''}}">
        <div class="flow-timeline-status">${{esc(h.status)}}</div>
        <div class="flow-timeline-dur">desde ${{new Date(h.changedDate).toLocaleString('pt-BR')}} · ${{durH > 0 ? fmtH(durH) : (isLast ? 'em andamento' : '-')}}</div>
      </div>`;
    }}).join('');
  }} else {{
    document.getElementById('fluxoGantt').innerHTML = '';
    document.getElementById('fluxoTimelineSub').textContent = 'Historico detalhado de status nao disponivel para este chamado (so e mantido para chamados abertos e resolvidos no mes corrente)';
    document.getElementById('fluxoTimeline').innerHTML = `<div class="flow-timeline-item is-last">
        <div class="flow-timeline-status">${{esc(ticket.status || '-')}}</div>
        <div class="flow-timeline-dur">criado em ${{ticket.createdDate ? new Date(ticket.createdDate).toLocaleString('pt-BR') : '-'}}${{ticket.resolvedIn ? (' · resolvido em ' + new Date(ticket.resolvedIn).toLocaleString('pt-BR')) : ''}}</div>
      </div>`;
  }}
}}

function limparBuscaFluxo() {{
  document.getElementById('fluxoBuscaProtocolo').value = '';
  document.getElementById('fluxoErro').style.display = 'none';
  document.getElementById('fluxoLimparBusca').style.display = 'none';
  document.getElementById('fluxoChamadoInfo').textContent = 'Dados gerais (nenhum chamado selecionado) — busque pelo numero do protocolo ou clique num card do fluxo pra ver os chamados naquela etapa.';
  document.getElementById('fluxoProximosPassos').innerHTML = '<div class="empty-msg">Nenhum chamado selecionado — dados gerais acima</div>';
  document.getElementById('fluxoGantt').innerHTML = '';
  document.getElementById('fluxoTimelineSub').textContent = 'Busque um chamado para ver a linha do tempo por status';
  document.getElementById('fluxoTimeline').innerHTML = '';
  renderFluxoAgregado();
}}

function buscarChamadoFluxoPorProtocolo() {{
  const val = document.getElementById('fluxoBuscaProtocolo').value;
  const found = findTicketByProtocol(val);
  const erroEl = document.getElementById('fluxoErro');
  if (!found) {{
    erroEl.style.display = '';
    erroEl.textContent = `Chamado "${{val}}" nao encontrado (busca entre chamados abertos e resolvidos nos ultimos 3 meses).`;
    return;
  }}
  carregarChamadoFluxo(found);
}}
document.getElementById('fluxoBuscaProtocolo').addEventListener('keydown', (e) => {{ if (e.key === 'Enter') buscarChamadoFluxoPorProtocolo(); }});
selMesFluxo.addEventListener('change', () => {{ refreshClienteFluxoOptions(); renderFluxoAgregado(); }});
selClienteFluxo.addEventListener('change', renderFluxoAgregado);
refreshClienteFluxoOptions();
renderFluxoAgregado();
enhancePanels('fluxoCardsContainer', true);

renderGestaoMelhorias();

function tick() {{
  const el = document.getElementById('clock');
  if (el) el.textContent = new Date().toLocaleTimeString('pt-BR');
}}
setInterval(tick, 1000);
tick();

// Auto-refresh da pagina a cada 5 minutos (mesmo ciclo da atualizacao automatica dos dados).
// Nao recarrega se um modal estiver aberto, pra nao interromper quem esta olhando uma lista.
// Usa uma URL com timestamp (em vez de location.reload()) para forcar o navegador a buscar
// a versao mais nova do HTML na rede, sem risco de servir uma copia antiga do cache.
setInterval(() => {{
  const modalOpen = (document.getElementById('modalOverlay') && document.getElementById('modalOverlay').classList.contains('open'))
    || (document.getElementById('painelExecOverlay') && document.getElementById('painelExecOverlay').classList.contains('open'));
  if (!modalOpen) location.href = location.pathname + '?t=' + Date.now();
}}, 5 * 60 * 1000);
</script>
"""

# Producao e homologacao usam o mesmo visual/abas (Gestao de Indicadores, Melhorias, Bugs, tema escuro/claro); so' a homologacao
# leva a etiqueta. Se a aplicacao falhar por qualquer motivo, publica o painel sem a v2 em vez de quebrar a atualizacao.
try:
    from homolog_extras import aplicar_homologacao
    html = aplicar_homologacao(html, badge=HOMOLOG)
except Exception as e:
    print(f"[aviso] visual v2 nao aplicado: {e}", flush=True)

if DADOS_EXTERNOS:
    from dados_externos import externalizar, montar_dados
    html = externalizar(html)
    with open(DADOS_PATH, 'w', encoding='utf-8', newline=chr(10)) as f:
        json.dump(montar_dados({k: json.loads(v) for k, v in _DADOS_VALS.items() if k not in ('now_br', 'now_iso')},
                               now_brasilia.strftime('%d/%m/%Y %H:%M'), now_iso + 'Z', BASE_DIR),
                  f, ensure_ascii=False, separators=(',', ':'))
    print("Dados salvos em:", DADOS_PATH)

with open(OUT_PATH, 'w', encoding='utf-8', newline=chr(10)) as f:
    f.write(html)

print("Dashboard salvo em:", OUT_PATH)
