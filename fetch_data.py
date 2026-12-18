# -*- coding: utf-8 -*-
"""Busca os dados do Movidesk usados pelo build_dashboard.py.

Le o token da variavel de ambiente MOVIDESK_TOKEN (nunca hardcoded), pra poder
rodar tanto localmente quanto no GitHub Actions (via repository secret).
"""
import html as _html
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from datetime import datetime, timedelta

import requests

import resolucao

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BASE_URL = "https://api.movidesk.com/public/v1/tickets"
# /tickets/past: endpoint documentado separadamente pela Movidesk especificamente pra dados
# historicos ("retorna todos os chamados no formato D-1, com base na data de ultima atualizacao —
# chamados atualizados no dia corrente devem ser buscados pela rota /tickets"). Aceita os mesmos
# parametros OData ($select/$filter/$top/$skip). Usado pra meses historicos (nao o mes corrente/
# anterior) porque a rota /tickets normal parecia devolver so' uma fracao dos chamados realmente
# existentes pra meses antigos (confirmado comparando com uma exportacao direta do Movidesk de
# chamados resolvidos desde jan/2026 — a maioria dos protocolos antigos simplesmente nao aparecia
# via /tickets, mesmo filtrando por createdDate/protocol corretamente).
PAST_URL = "https://api.movidesk.com/public/v1/tickets/past"
TOKEN = os.environ["MOVIDESK_TOKEN"]

MONTH_SELECT = "id,protocol,category,urgency,resolvedIn,slaSolutionDate,status,origin,createdDate,resolvedInFirstCall,actionCount,subject,ownerTeam,reopenedIn,tags"
# clients($expand=organization): quando o contato do chamado e' uma PESSOA (personType 1, ex.: o
# usuario que abriu o chamado) em vez da propria organizacao (personType 2), o Movidesk so' devolve
# a empresa vinculada a esse contato (campo "organization" dentro do client) se ela for
# explicitamente expandida — mesmo padrao ja confirmado com customFieldValues($expand=items): sem
# o expand aninhado, o campo simplesmente vem ausente/null, nao com erro nenhum.
# ownerHistories($expand=owner): mesmo padrao de novo — confirmado 2026-08-24 que o endpoint de
# listagem devolve ownerTeam certo mas owner.businessName vazio/null dentro de ownerHistories sem o
# expand aninhado.
MONTH_EXPAND = "owner($select=businessName),clients($expand=organization),statusHistories,ownerHistories($expand=owner)"


def fetch(params, retries=2, base_url=BASE_URL):
    params = dict(params)
    params["token"] = TOKEN
    last_exc = None
    n429 = 0
    attempt = 0
    while attempt < retries:
        try:
            resp = requests.get(base_url, params=params, timeout=90)
            if resp.status_code == 429 and n429 < 6:
                # Limite do Movidesk (10 req/min por token): espera a janela abrir e tenta de novo,
                # sem gastar as tentativas normais (desde 2026-11-27 18:39 isso derrubava todo o ciclo).
                n429 += 1
                try:
                    espera = int(resp.headers.get("Retry-After", 0))
                except ValueError:
                    espera = 0
                time.sleep(min(max(espera, 20 * n429), 90))
                continue
            resp.raise_for_status()
            return resp.json()
        except requests.exceptions.RequestException as exc:
            last_exc = exc
            attempt += 1
            if attempt < retries:
                time.sleep(2)
    raise last_exc


# Teto de tempo total pra bisecao de uma pagina problematica — se um erro nao for um registro
# isolado mas algo sistemico (ex.: a API rejeitando por outro motivo, nao um dado corrompido),
# bisectar ate top=1 pode significar centenas de sub-requisicoes. Depois desse teto, desiste do
# resto da pagina (loga um aviso) em vez de travar o job inteiro por muito tempo.
BISECT_DEADLINE_S = 150


def fetch_page_resilient(base_params, skip, top, deadline=None, base_url=BASE_URL):
    """Busca uma pagina ($skip/$top); se a API devolver erro (ex.: 500 por um registro
    corrompido especifico numa das paginas — o que vinha travando TODA a sincronizacao desde
    2026-08-03 ~19h), particiona a pagina em blocos menores pra isolar e pular so' o(s) registro(s)
    problematicos, em vez de abortar a busca inteira dos chamados abertos.

    Retorna (items, completo). completo=False significa que parte da pagina foi desistida (erro
    persistente ou teto de tempo) — quem chama NAO pode usar len(items) pra decidir se chegou ao
    fim da paginacao, senao uma pagina incompleta (menor que $top so' por ter desistido, nao por
    ser genuinamente a ultima) faz o loop parar cedo demais e perder chamados (foi o que aconteceu:
    parou em ~500, escondendo justamente os chamados mais novos/'Novo'/'Em atendimento')."""
    if deadline is None:
        deadline = time.time() + BISECT_DEADLINE_S
    if time.time() > deadline:
        print(f"[aviso] tempo de bisecao esgotado — pulando o restante da pagina em $skip={skip} $top={top}", flush=True)
        return [], False
    try:
        return fetch({**base_params, "$top": top, "$skip": skip}, base_url=base_url), True
    except requests.exceptions.RequestException:
        if top <= 1:
            print(f"[aviso] pulando registro problematico em $skip={skip} (a API rejeitou mesmo isolado)", flush=True)
            return [], False
        half = top // 2
        first, ok1 = fetch_page_resilient(base_params, skip, half, deadline, base_url)
        second, ok2 = fetch_page_resilient(base_params, skip + half, top - half, deadline, base_url)
        return first + second, ok1 and ok2


def save(filename, data):
    with open(os.path.join(BASE_DIR, filename), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


def add_months(dt, delta):
    total = dt.month - 1 + delta
    year = dt.year + total // 12
    month = total % 12 + 1
    return dt.replace(year=year, month=month, day=1)


def month_window(year, month):
    start = datetime(year, month, 1)
    end = datetime(year + 1, 1, 1) if month == 12 else datetime(year, month + 1, 1)
    mid = start + timedelta(days=10)
    return start, mid, end


def fetch_paginated(base_params, page_size=500, deadline_s=25, base_url=BASE_URL):
    """Busca TODAS as paginas de um filtro, com $skip — um $top fixo sem paginacao (usado antes
    pra meses resolvidos) pode voltar incompleto silenciosamente (ex.: por rate-limit da API
    devolvendo menos itens sem erro). Confirmado que a API pode devolver MENOS itens que o $top
    pedido mesmo sem ter chegado ao fim de verdade (ex.: abril/2026 sempre voltava exatamente 89
    chamados criados no mes, mesmo pedindo $top=500 ou $top=5000 — a API aplica um teto proprio,
    bem menor, pra essa consulta pesada com $expand=statusHistories). Por isso NAO da pra usar
    'pagina veio menor que o $top' como sinal de fim — so' avanca $skip pela quantidade REAL
    recebida, e so para quando uma pagina de verdade vier vazia. Usa fetch_page_resilient (com
    bisecao) pra tambem sobreviver a erros 500 pontuais numa pagina especifica. deadline_s baixo
    (bem menor que o usado pros chamados abertos) pra nao deixar um mes com problema comer o tempo
    de todos os outros."""
    items = []
    skip = 0
    while skip < 50000:
        page, completo = fetch_page_resilient(base_params, skip, page_size, time.time() + deadline_s, base_url)
        items += page
        if not completo:
            # pagina incompleta (erro/tempo esgotado) nao pode ser confundida com "acabou" — avanca
            # pelo tamanho pedido mesmo sem saber quanto realmente existia ali, pra nao travar.
            skip += page_size
            continue
        if not page:
            break
        skip += len(page)
    return items


def fetch_created_month(year, month, historico=False):
    """Busca TODOS os chamados CRIADOS num mes (qualquer status), com historico de status
    completo. Diferente de filtrar por resolvedIn (ver comentario grande abaixo sobre o porque),
    createdDate e' um campo estavel — uma vez criado, nunca muda — entao essa busca nao sofre
    o mesmo problema de 'encolher' com o tempo.

    historico=True usa a rota /tickets/past (ver comentario no PAST_URL acima) em vez de /tickets —
    usada pros meses que NAO sao o corrente/anterior. A Movidesk documenta /tickets/past como a
    rota certa pra dados historicos (baseada em D-1/lastUpdate); confirmado que /tickets sozinha
    devolvia so' uma fracao dos chamados de meses antigos comparando com uma exportacao direta do
    Movidesk (chamados resolvidos desde jan/2026) — a maioria dos protocolos dessa exportacao pra
    meses antigos simplesmente nao existia via /tickets, mesmo com o filtro correto."""
    start, mid, end = month_window(year, month)
    url = PAST_URL if historico else BASE_URL

    def fetch_window(a, b):
        return fetch_paginated({
            "$select": MONTH_SELECT,
            "$expand": MONTH_EXPAND,
            "$filter": f"createdDate ge {a.strftime('%Y-%m-%d')}T00:00:00Z and createdDate lt {b.strftime('%Y-%m-%d')}T00:00:00Z",
            # $orderby estavel (id nunca muda) — mesma razao do open_tickets_base_params: sem isso
            # a API ordena por lastUpdate desc, e um chamado desse mes que for tocado durante a
            # propria busca (ex.: reaberto ou atualizado hoje) pode reordenar a lista e escapar da
            # paginacao por $skip.
            "$orderby": "id asc",
        }, base_url=url)

    result = fetch_window(start, mid) + fetch_window(mid, end)
    time.sleep(3)  # respiro generoso — a API parece degradar (devolver poucos itens, sem erro) apos
    # muitas requisicoes seguidas; isso ajuda o proximo mes/janela nao herdar esse estado.
    return result


ABERTOS_MENSAL_FILE = "chamados_abertos_mensal.json"
# Meses de 2025 sem cache de created_raw (o buffer so' vai ate jul/2025) — contados direto da
# rota /tickets/past, uma unica vez, pra comparacao ano contra ano na Reuniao Mensal.
MESES_ABERTOS_2025 = [f"2025-{m:02d}" for m in range(1, 13)]


CRITERIO_ABERTOS = "suporte_n1_n2_n3_sem_cancelado_sem_melhoria"


def contar_abertos_suporte(chamados):
    """Chamados ABERTOS (= criados) no mes pelo time Suporte, sem os Cancelados e SEM a categoria
    Melhoria (a pedido da gestao, 2026-10-20) — base do comparativo Emissoes x Chamados."""
    return sum(1 for t in chamados if str(t.get("ownerTeam") or "").startswith("Suporte") and t.get("status") != "Cancelado"
               and t.get("category") != "Melhoria")


def contar_abertos_mes_historico(year, month):
    start, mid, end = month_window(year, month)
    total = []
    for a, b in ((start, mid), (mid, end)):
        total += fetch_paginated({
            "$select": "id,status,ownerTeam,category",
            "$filter": f"createdDate ge {a.strftime('%Y-%m-%d')}T00:00:00Z and createdDate lt {b.strftime('%Y-%m-%d')}T00:00:00Z",
            "$orderby": "id asc",
        }, base_url=PAST_URL)
    return contar_abertos_suporte(total)


def atualizar_chamados_abertos_mensal(contagem_atual, max_backfill):
    """Mantem chamados_abertos_mensal.json ({'AAAA-MM': n}): os meses ja buscados neste ciclo
    sobrescrevem o valor anterior, e os meses de 2025 ainda ausentes sao contados (max_backfill por
    ciclo; cada contagem so' vale se repetir numa 2a tentativa independente, como no backfill dos
    created_raw). Falha aqui nunca derruba o job — a secao so' mostra '-' pro mes que faltar."""
    path = os.path.join(BASE_DIR, ABERTOS_MENSAL_FILE)
    try:
        with open(path, encoding="utf-8") as f:
            dados = json.load(f)
    except (FileNotFoundError, ValueError):
        dados = {}
    # Mudou o criterio (agora sem Melhoria): as contagens de jan-jun/2025 gravadas no criterio antigo (nao
    # vem do cache de created_raw) sao descartadas e refeitas aos poucos; os meses com cache sao
    # recalculados em todo ciclo por contagem_atual.
    if dados.get("_criterio") != CRITERIO_ABERTOS:
        for key in MESES_ABERTOS_2025:
            if key not in contagem_atual:
                dados.pop(key, None)
        dados["_criterio"] = CRITERIO_ABERTOS
    dados.update(contagem_atual)
    feitos = 0
    for key in MESES_ABERTOS_2025:
        if key in dados or feitos >= max_backfill:
            continue
        feitos += 1
        ano, mes = int(key[:4]), int(key[5:])
        try:
            n1 = contar_abertos_mes_historico(ano, mes)
            time.sleep(3)
            n2 = contar_abertos_mes_historico(ano, mes)
        except Exception as exc:  # noqa: BLE001
            print(f"[aviso] contagem de chamados abertos {key} falhou ({exc}) — tenta no proximo ciclo", flush=True)
            continue
        if n1 == n2 and n1 > 0:
            dados[key] = n1
            print(f"[info] chamados abertos {key}: {n1} (confirmado em 2 tentativas)", flush=True)
        else:
            print(f"[aviso] chamados abertos {key} inconsistente ({n1} vs {n2}) — tenta no proximo ciclo", flush=True)
    save(ABERTOS_MENSAL_FILE, dict(sorted(dados.items())))


SATISFACAO_FILE = "pesquisa_satisfacao.json"
SURVEY_URL = "https://api.movidesk.com/public/v1/survey/responses"


def atualizar_pesquisa_satisfacao(max_paginas=40):
    """Respostas da pesquisa de satisfacao NATIVA do Movidesk (/survey/responses — ver artigo 75374 da
    base de conhecimento). Guarda so' o essencial por resposta, sem comentario:
    {"respostas": {id_resposta: {"i": id_do_chamado, "t": tipo, "v": valor, "d": AAAA-MM-DD}}, "cursor": ...,
    "completo": bool}. tipo: 1 satisfeito/insatisfeito, 2 faces, 3 NPS, 4 sim/nao. ticketId da API e'
    o id numerico do chamado (nao o protocolo, que estoura int32). A 1a carga pagina tudo (limit 100,
    startingAfter) e retoma do cursor nos ciclos seguintes se nao couber; depois so' busca as respostas
    dos ultimos 45 dias (responseDateGreaterThan). Respeita o limite de 10 req/min. Falha so' loga."""
    path = os.path.join(BASE_DIR, SATISFACAO_FILE)
    try:
        with open(path, encoding="utf-8") as f:
            dados = json.load(f)
    except (FileNotFoundError, ValueError):
        dados = {}
    if not isinstance(dados.get("respostas"), dict):
        dados = {"respostas": {}, "cursor": None, "completo": False}
    params_base = {"limit": 100}
    if dados.get("completo"):
        params_base["responseDateGreaterThan"] = (datetime.utcnow() - timedelta(days=45)).strftime("%Y-%m-%d")
        cursor = None
    else:
        cursor = dados.get("cursor")
    novas = 0
    try:
        for _ in range(max_paginas):
            params = dict(params_base)
            if cursor:
                params["startingAfter"] = cursor
            pagina = fetch(params, base_url=SURVEY_URL)
            itens = pagina.get("items") or []
            for r in itens:
                if r.get("id") is None or r.get("ticketId") is None or r.get("value") is None:
                    continue
                chave = str(r["id"])
                if chave not in dados["respostas"]:
                    novas += 1
                dados["respostas"][chave] = {"i": int(r["ticketId"]), "t": r.get("type"), "v": r.get("value"),
                                             "d": str(r.get("responseDate") or "")[:10]}
            if itens:
                cursor = str(itens[-1]["id"])
            if not pagina.get("hasMore") or not itens:
                if not dados.get("completo"):
                    dados["completo"] = True
                    cursor = None
                break
            time.sleep(6.5)  # 10 req/min
        if not dados.get("completo"):
            dados["cursor"] = cursor
    except Exception as exc:  # noqa: BLE001
        print(f"[aviso] pesquisa de satisfacao do Movidesk falhou ({exc}) — mantendo o que ja foi coletado", flush=True)
        if not dados.get("completo"):
            dados["cursor"] = cursor
    save(SATISFACAO_FILE, dados)
    print(f"[info] pesquisa de satisfacao Movidesk: {len(dados['respostas'])} respostas ({novas} novas), "
          f"completo={dados.get('completo')}", flush=True)


SENSEDATA_URL = "https://api.sensedata.io/v2/nps"
SENSEDATA_NPS_FILE = "sensedata_nps.json"


def atualizar_sensedata_nps():
    """NPS do Sensedata (pesquisa de satisfacao por cliente, nota 0-10) -> sensedata_nps.json, so' com
    mes da pesquisa (survey_date) e nota — sem nome/CNPJ/respondente — usado na coluna de satisfacao
    da Reuniao Mensal. O token vem do secret SENSEDATA_TOKEN (nunca no repo). Se faltar o token ou a
    API falhar, mantem o arquivo anterior e so' loga: nunca derruba o job."""
    token = os.environ.get("SENSEDATA_TOKEN", "").strip()
    if not token:
        print("[aviso] SENSEDATA_TOKEN ausente — pulando NPS do Sensedata", flush=True)
        return
    if not token.lower().startswith("bearer "):
        token = "Bearer " + token
    respostas = []
    page = 1
    try:
        while page < 50:
            resp = requests.get(SENSEDATA_URL, params={"limit": 5000, "page": page, "order_by": "asc"},
                                headers={"Authorization": token, "Accept": "application/json"}, timeout=90)
            resp.raise_for_status()
            corpo = resp.json()
            for r in corpo.get("nps", []):
                if r.get("score") is not None and r.get("survey_date"):
                    respostas.append({"m": str(r["survey_date"])[:7], "s": int(r["score"])})
            if not corpo.get("next_page"):
                break
            page = corpo["next_page"]
    except (requests.exceptions.RequestException, ValueError) as exc:
        print(f"[aviso] NPS do Sensedata falhou ({exc}) — mantendo o arquivo anterior", flush=True)
        return
    save(SENSEDATA_NPS_FILE, {"atualizadoEm": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"), "respostas": respostas})
    print(f"[info] NPS do Sensedata: {len(respostas)} respostas", flush=True)


CLASSES_REAB = {}  # reabertura_classes.json (carregado em main): {id: {dataReabertura: classe}} — ver resolucao.py


def first_resolution_month(ticket):
    """Mes (ano, mes) em que o chamado foi DE FATO resolvido, pela regra unica de resolucao.py:
    1a resolucao (Resolvido, ou Fechado direto sem nunca ter sido Resolvido) — a menos que ele tenha voltado por NAO
    ter sido resolvido, caso em que vale a resolucao seguinte (e, se esta aberto de novo, ainda nao conta). Reaberturas
    do Azure, apos fechamento automatico, so' de agradecimento ou de outro assunto NAO mudam a data.

    Por que nao usar resolvedIn direto: esse campo reflete a resolucao MAIS RECENTE do Movidesk — um chamado resolvido em
    abril e reaberto/resolvido de novo em julho por qualquer motivo trocaria de mes. A busca e' por MES DE CRIACAO
    (campo estavel) e o mes de resolucao e' derivado do historico de status de cada chamado."""
    ref = resolucao.ref_resolucao(ticket, CLASSES_REAB)
    if not ref:
        return None
    dt = datetime.fromisoformat(ref.split('.')[0])
    return dt.year, dt.month


# Chamados criados/mes historicamente sempre passam de umas poucas centenas — se um mes voltar
# bem abaixo disso e' sinal de que a API devolveu uma resposta 200 incompleta (sem lancar erro,
# entao nem a bisecao nem os retries do fetch() percebem). Um mes suspeito NAO e salvo/cacheado —
# fica pra tentar de novo no proximo ciclo, em vez de congelar um numero errado pra sempre.
MES_TOTAL_MINIMO_SANIDADE = 700


# Busca customFieldValues (campo "Motivo de Priorizacao", customFieldId 248215) em lotes pequenos
# por id ("id eq X or id eq Y or ..."). IMPORTANTE: precisa de $expand=customFieldValues($expand=
# items) — expand ANINHADO — pra popular a colecao "items" dentro de cada customFieldValues
# (confirmado na documentacao da Movidesk). So' "customFieldValues" (sem o expand aninhado de
# items) faz campos que tem SOMENTE items (sem "value"), como esse (multi-selecao), saírem vazios
# da resposta do endpoint de listagem — mesmo aparecendo certo no endpoint de chamado unico
# (get_ticket), que nao depende desse mecanismo de expand. Usado tanto pros chamados abertos
# quanto pros resolvidos do mes corrente (ver main()).
def fetch_custom_field_values_por_id(ids, chunk_size=20):
    ids = sorted(set(ids))
    out = {}
    for i in range(0, len(ids), chunk_size):
        chunk = ids[i:i + chunk_size]
        filt = " or ".join(f"id eq {tid}" for tid in chunk)
        pagina = fetch({
            "$select": "id",
            "$expand": "customFieldValues($expand=items)",
            "$filter": filt,
            "$top": chunk_size,
        })
        for t in pagina:
            out[t['id']] = t.get('customFieldValues') or []
    return out


def fetch_interacoes_cliente_por_id(ids, chunk_size=20):
    """Interacoes com o cliente por chamado: acoes PUBLICAS (type 2) que tem autor — mensagens do cliente e
    respostas do agente. A resposta automatica de abertura (publica, sem autor) nao conta. Usado no card
    'Realizar reuniao com cliente' do Ao Vivo. So' busca os chamados em atendimento (lotes de 20 ids)."""
    ids = sorted(set(ids))
    out = {}
    for i in range(0, len(ids), chunk_size):
        chunk = ids[i:i + chunk_size]
        pagina = fetch({
            "$select": "id",
            "$expand": "actions($select=id,type;$expand=createdBy($select=id,profileType))",
            "$filter": " or ".join(f"id eq {tid}" for tid in chunk),
            "$top": chunk_size,
        })
        for t in pagina:
            out[t['id']] = sum(1 for a in (t.get('actions') or []) if a.get('type') == 2 and a.get('createdBy'))
    return out


PRINT_URL_RE = re.compile(r'https://s3\.amazonaws\.com/movidesk-files/[^"\'\s<>]+')
PRINT_JANELA_H = 12          # so' chamados criados nas ultimas 12 h (os novos, onde o alerta de incidente importa)
PRINT_MAX_POR_CHAMADO = 4
PRINT_MIN_BYTES = 3000       # logos de assinatura de e-mail sao menores que isso
PRINT_MAX_BYTES = 6 * 1024 * 1024


def ler_texto_da_imagem(caminho):
    """OCR com o tesseract do sistema (instalado no GitHub Actions). Sem o programa, devolve '' e o painel segue so' com o texto."""
    exe = shutil.which("tesseract")
    if not exe:
        return ""
    for lang in ("por+eng", "eng"):
        try:
            r = subprocess.run([exe, caminho, "stdout", "-l", lang, "--psm", "6"], capture_output=True, text=True, timeout=60)
            if r.returncode == 0:
                return " ".join(r.stdout.split())
        except (subprocess.TimeoutExpired, OSError):
            return ""
    return ""


def anexar_texto_dos_prints(open_tickets):
    """Chamados NOVOS: se o corpo tem print (imagem colada, link assinado do S3 do Movidesk), baixa a imagem, le o texto
    (OCR) e guarda em t['printTexto'] — o painel junta isso ao texto do chamado nas regras de incidente. Sem print, nada
    muda (so' o texto). Cache por chamado em prints_ocr.json (nao le o mesmo chamado duas vezes). Falha nunca derruba o painel."""
    cache_path = os.path.join(BASE_DIR, "prints_ocr.json")
    try:
        with open(cache_path, encoding="utf-8") as f:
            cache = json.load(f)
    except (FileNotFoundError, ValueError):
        cache = {}
    limite = datetime.utcnow() - timedelta(hours=PRINT_JANELA_H)

    def criado(t):
        try:
            return datetime.strptime((t.get("createdDate") or "")[:19], "%Y-%m-%dT%H:%M:%S")
        except ValueError:
            return None
    # so' chamados em Novo ou Em atendimento (nao le print de chamado aguardando cliente, pausado etc.)
    novos = [t for t in open_tickets
             if (t.get("status") or "").startswith(("Novo", "Em atendimento"))
             and (criado(t) or datetime.min) >= limite]
    pendentes = [t['id'] for t in novos if str(t['id']) not in cache]
    CHUNK = 20
    for i in range(0, len(pendentes), CHUNK):
        lote = pendentes[i:i + CHUNK]
        pagina = fetch({"$select": "id", "$expand": "actions($select=htmlDescription,type;$top=1)",
                        "$filter": " or ".join(f"id eq {tid}" for tid in lote), "$top": CHUNK})
        for r in pagina:
            html = ((r.get("actions") or [{}])[0].get("htmlDescription")) or ""
            urls = []
            for u in PRINT_URL_RE.findall(html):
                u = _html.unescape(u)
                if u not in urls:
                    urls.append(u)
            textos = []
            with tempfile.TemporaryDirectory() as tmp:
                for n, u in enumerate(urls[:PRINT_MAX_POR_CHAMADO]):
                    try:
                        resp = requests.get(u, timeout=30)
                        if resp.status_code != 200 or not (PRINT_MIN_BYTES <= len(resp.content) <= PRINT_MAX_BYTES):
                            continue
                        if not (resp.headers.get("Content-Type") or "").startswith("image/"):
                            continue
                        arq = os.path.join(tmp, f"p{n}")
                        with open(arq, "wb") as f:
                            f.write(resp.content)
                        txt = ler_texto_da_imagem(arq)
                        if txt:
                            textos.append(txt)
                    except requests.exceptions.RequestException:
                        continue
            cache[str(r['id'])] = {"imagens": len(urls), "texto": " | ".join(textos)[:600]}
    ids_abertos = {str(t['id']) for t in open_tickets}
    cache = {k: v for k, v in cache.items() if k in ids_abertos}
    with open(cache_path, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False)
    com_print = 0
    for t in novos:
        c = cache.get(str(t['id']))
        if c and c.get("imagens"):
            t['temPrint'] = True
            t['printTexto'] = c.get("texto") or ""
            com_print += 1
    print(f"[info] prints: {len(novos)} chamados novos, {len(pendentes)} lidos agora, {com_print} com print "
          f"({sum(1 for t in novos if t.get('printTexto'))} com texto lido)", flush=True)


STATUS_FINAIS = ("Resolvido", "Fechado", "Cancelado")
REFRESH_CHUNK = 15
REFRESH_MAX_REQ = 150     # requisicoes por ciclo (limite do Movidesk: 100/min; fetch() ja espera no 429)
CLASSES_MAX_REQ = 120
CLASSES_CHUNK = 5


def buscar_chamados_por_id(ids, max_req):
    """Busca chamados por id com o mesmo select/expand dos meses (lotes pequenos; tenta /tickets e depois /tickets/past).
    Devolve ({id: registro}, requisicoes_usadas)."""
    achados, usadas = {}, 0
    for i in range(0, len(ids), REFRESH_CHUNK):
        lote = ids[i:i + REFRESH_CHUNK]
        for base in (BASE_URL, PAST_URL):
            faltam = [x for x in lote if x not in achados]
            if not faltam or usadas >= max_req:
                break
            usadas += 1
            filt = " or ".join(f"id eq {x}" for x in faltam)
            for r in fetch({"$select": MONTH_SELECT, "$expand": MONTH_EXPAND, "$filter": filt, "$top": REFRESH_CHUNK}, base_url=base):
                achados[str(r["id"])] = r
        if usadas >= max_req:
            break
    return achados, usadas


def refresca_cache_obsoleto(por_mes, ids_abertos, frescos):
    """Os meses de criacao antigos sao buscados UMA vez e ficam em cache (created_raw_*.json): um chamado que estava aberto
    naquele dia e foi resolvido/fechado/cancelado depois ficava congelado como aberto (e nunca entrava em 'resolvidos'),
    e um chamado fechado que foi REABERTO depois ficava congelado como fechado. Aqui, a cada ciclo, reconsulta por id so':
      - cache nao-final que JA NAO esta na lista de abertos de agora (saiu do aberto);
      - cache final que AGORA esta na lista de abertos (foi reaberto).
    Atualiza o registro no lugar e regrava so' os meses alterados. Mais recentes primeiro; limite de requisicoes por ciclo."""
    pend = []  # (mes, registro)
    for key in sorted(por_mes, reverse=True):
        if key in frescos:
            continue
        for r in por_mes[key]:
            sid = str(r.get("id"))
            final = r.get("status") in STATUS_FINAIS
            if (not final and sid not in ids_abertos) or (final and r.get("status") != "Cancelado" and sid in ids_abertos):
                pend.append((key, r))
    if not pend:
        print("[info] cache de meses antigos: nenhum chamado desatualizado", flush=True)
        return
    ids = [str(r["id"]) for _, r in pend]
    novos, usadas = buscar_chamados_por_id(ids, REFRESH_MAX_REQ)
    alterados = set()
    for key, r in pend:
        n = novos.get(str(r["id"]))
        if n:
            r.clear()
            r.update(n)
            alterados.add(key)
    for key in alterados:
        save(f"created_raw_{key}.json", por_mes[key])
    print(f"[info] cache de meses antigos: {len(pend)} chamados desatualizados, {len(novos)} atualizados agora em {usadas} requisicoes "
          f"(meses regravados: {', '.join(sorted(alterados)) or '-'})", flush=True)


def atualizar_classes_reabertura(chamados):
    """Le, nos chamados que foram reabertos por uma pessoa (nao pelo Azure, nao depois de fechado), a primeira mensagem
    publica apos a reabertura e guarda so' a CLASSE (agradecimento / outro assunto / nao resolvido) em
    reabertura_classes.json — nunca o texto. Mais recentes primeiro; ate CLASSES_MAX_REQ requisicoes por ciclo."""
    global CLASSES_REAB
    classes = resolucao.carrega_classes(BASE_DIR)
    pend = []
    for t in chamados:
        if not str(t.get("ownerTeam") or "").startswith("Suporte"):
            continue
        ds = resolucao.reaberturas_pendentes(t, classes)
        if ds:
            pend.append((str(t["id"]), ds))
    pend.sort(key=lambda x: x[0], reverse=True)
    total_pend, usadas, feitos = len(pend), 0, 0
    for i in range(0, len(pend), CLASSES_CHUNK):
        if usadas >= CLASSES_MAX_REQ:
            break
        lote = dict(pend[i:i + CLASSES_CHUNK])
        achados = set()
        for base in (BASE_URL, PAST_URL):
            faltam = [x for x in lote if x not in achados]
            if not faltam or usadas >= CLASSES_MAX_REQ:
                break
            usadas += 1
            filt = " or ".join(f"id eq {x}" for x in faltam)
            for r in fetch({"$select": "id", "$expand": "actions($select=id,type,createdDate,description;$expand=createdBy($select=id,profileType))",
                            "$filter": filt, "$top": CLASSES_CHUNK}, base_url=base):
                sid = str(r["id"])
                achados.add(sid)
                acoes = sorted((a for a in (r.get("actions") or []) if a.get("createdDate") and a.get("type") == 1), key=lambda a: a["createdDate"])
                for data in lote.get(sid, []):
                    limite = (datetime.fromisoformat(data) - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%S")
                    a = next((x for x in acoes if x["createdDate"][:19] >= limite), None)
                    cliente = a and ((a.get("createdBy") or {}).get("profileType") == 2)
                    classes.setdefault(sid, {})[data] = resolucao.classifica_texto(a.get("description")) if cliente else "nao_resolvido"
                    feitos += 1
    if feitos:
        with open(os.path.join(BASE_DIR, resolucao.ARQUIVO_CLASSES), "w", encoding="utf-8") as f:
            json.dump(classes, f, ensure_ascii=False, separators=(",", ":"))
    CLASSES_REAB = classes
    print(f"[info] reaberturas: {total_pend} chamados com reabertura sem classe, {feitos} classificadas agora em {usadas} requisicoes", flush=True)


def main():
    global CLASSES_REAB
    CLASSES_REAB = resolucao.carrega_classes(BASE_DIR)
    now_utc = datetime.utcnow()
    # "hoje" = dia de calendario em Brasilia (UTC-3): o dia comeca as 03:00Z. Antes usava o dia UTC e o "Resolvidos hoje" perdia 21h-23h59 BRT.
    today_str = (now_utc - timedelta(hours=3)).strftime("%Y-%m-%d")

    # 1. Chamados abertos (com clients/organizacao, reopenedIn, e a 1a acao/descricao do chamado —
    # usada para detectar "carga parada" tambem pelo texto da descricao, nao so pelo assunto).
    # Pagina com $skip ate a API retornar menos que $top — um $top fixo (usado antes) corta
    # silenciosamente os chamados abertos mais recentes assim que o backlog passa desse numero
    # (foi o que aconteceu: com $top=500 e ~744 chamados abertos, os ~244 mais novos sumiam do
    # painel inteiro, nao so' da busca do Fluxograma).
    # customFieldValues (campo customizado "Motivo de Priorizacao", customFieldId 248215) NAO entra
    # no $expand combinado abaixo — confirmado que o endpoint de LISTAGEM devolve essa colecao
    # vazia ([]) pra chamados que genuinamente tem o campo marcado (confirmado comparando com
    # get_ticket, o endpoint de chamado unico, que mostra os valores certos pro mesmo id). E' uma
    # divergencia real da API entre os dois endpoints pra essa colecao especifica, nao um erro
    # nosso. Por isso customFieldValues e' buscado numa segunda passada, em lotes pequenos por id
    # (mesmo padrao usado em fetch_actions_for_ids/gov_check_ids, que nunca apresentou esse
    # problema) — ver bloco apos o fetch principal de chamados abertos.
    open_tickets_base_params = {
        # lastActionDate: ultima ACAO/mensagem real no chamado (diferente de lastUpdate, que tambem
        # muda por eventos administrativos como troca de responsavel — ver comentario no dashboard,
        # em TICKETS.forEach, sobre o caso real que motivou isso: protocolo 202605001799).
        "$select": "id,protocol,subject,category,urgency,status,ownerTeam,createdDate,lastUpdate,lastActionDate,tags,slaSolutionDate,reopenedIn,origin",
        # clients($expand=organization) — ver comentario em MONTH_EXPAND: sem o expand aninhado, a
        # empresa vinculada a um contato pessoa fisica (personType 1) vem ausente, e o dashboard cai
        # no fallback (dominio do email) que gera um nome diferente do nome oficial da organizacao,
        # fragmentando o mesmo cliente em dois grupos distintos na aba Clientes (caso real: 3ZX).
        "$expand": "owner($select=businessName),clients($expand=organization),statusHistories,actions($select=description,type,origin;$top=1)",
        "$filter": "status ne 'Fechado' and status ne 'Cancelado' and status ne 'Resolvido'",
        # $orderby explicito por id (campo estavel, nunca muda) — sem isso a API ordena por
        # lastUpdate desc por padrao, e como chamados abertos tem lastUpdate mudando o tempo todo
        # (agentes respondendo em tempo real enquanto a paginacao roda), a lista inteira reordena
        # entre uma pagina e outra: um chamado dormente (sem update ha semanas) pode ser empurrado
        # pra frente da posicao que o $skip da proxima pagina espera, e nunca aparecer em pagina
        # nenhuma. Confirmado no caso do cliente 3ZX: 4 chamados dormentes em 'Aguardando
        # Desenvolvimento' desapareciam do backlog mesmo sendo encontrados na hora ao filtrar por
        # protocolo direto — nao era limite do endpoint, era paginacao instavel por falta de ordem
        # fixa.
        "$orderby": "id asc",
    }
    def fetch_all_pages(base_params, page_size, base_url):
        items = []
        skip = 0
        paginas_incompletas = 0
        while skip < 20000:  # teto de seguranca — evita loop infinito se a API estiver persistentemente fora
            page, completo = fetch_page_resilient(base_params, skip, page_size, base_url=base_url)
            items += page
            if not completo:
                # Pagina incompleta (desistiu por erro/tempo) NAO pode ser confundida com "chegou ao
                # fim" — senao os chamados das paginas seguintes (tipicamente os mais novos) somem do
                # painel inteiro em silencio, como aconteceu antes. Continua avancando mesmo assim.
                paginas_incompletas += 1
                print(f"[aviso] pagina em $skip={skip} ({base_url}) ficou incompleta — seguindo para a proxima mesmo assim", flush=True)
                skip += page_size
                continue
            if not page:
                break
            # Igual ao fetch_paginated: uma pagina menor que $top NAO significa fim de verdade — a API
            # pode aplicar um teto proprio menor que o pedido. So avanca pelo tamanho REAL recebido.
            skip += len(page)
        if paginas_incompletas:
            print(f"[aviso] total de paginas incompletas nesta sincronizacao ({base_url}): {paginas_incompletas}", flush=True)
        return items

    # page_size reduzido de 200 pra 50: confirmado (caso 3ZX) que com $top=200 alguns chamados
    # somem da resposta SEM erro nenhum logado (nao e' bisecao pulando registro problematico —
    # foi conferido que nao ha aviso de bisecao no log) mesmo aparecendo normalmente numa consulta
    # simples sem $expand. O payload combinado de statusHistories+actions+customFieldValues de 200
    # chamados de uma vez parece estourar algum limite de tamanho de resposta da API, que trunca
    # silenciosamente QUAIS chamados entram na pagina (nao necessariamente os ultimos por posicao).
    # Paginas menores reduzem o payload por requisicao e evitam esse truncamento.
    page_size = 50
    open_tickets_fresco = fetch_all_pages(open_tickets_base_params, page_size, BASE_URL)
    # Um chamado aberto ha muito tempo mas SEM atividade recente (ex.: parado na fila de
    # Desenvolvimento ha semanas) sofre da mesma limitacao do /tickets normal ja identificada pros
    # meses historicos — so' fica visivel via /tickets/past. Sem isso, chamados abertos antigos e
    # dormentes (ex.: parados em 'Aguardando Desenvolvimento' desde 2024/2025, so' tocados numa
    # atualizacao em lote ha algumas semanas) desapareciam do backlog/Fluxograma/aba Clientes,
    # mesmo estando genuinamente abertos ainda. Busca tambem por /tickets/past com o mesmo filtro
    # e junta (por id) com o que o /tickets normal ja trouxe.
    open_tickets_historico = fetch_all_pages(open_tickets_base_params, page_size, PAST_URL)
    vistos = {t['id'] for t in open_tickets_fresco}
    open_tickets = open_tickets_fresco + [t for t in open_tickets_historico if t['id'] not in vistos]
    print(f"[info] chamados abertos: {len(open_tickets_fresco)} via /tickets + "
          f"{len(open_tickets) - len(open_tickets_fresco)} adicionais via /tickets/past "
          f"= {len(open_tickets)} no total", flush=True)
    custom_fields_por_id = fetch_custom_field_values_por_id([t['id'] for t in open_tickets])
    for t in open_tickets:
        t['customFieldValues'] = custom_fields_por_id.get(t['id'], [])
    com_motivo = sum(1 for v in custom_fields_por_id.values()
                      if any(cf.get('customFieldId') == 248215 and cf.get('items') for cf in v))
    print(f"[info] customFieldValues buscado em lotes por id: {com_motivo} chamados com "
          f"Motivo de Priorizacao marcado", flush=True)
    # Prints dos chamados novos (OCR) para o alerta de incidente. Falha aqui nunca derruba o painel.
    try:
        anexar_texto_dos_prints(open_tickets)
    except Exception as exc:  # noqa: BLE001
        print(f"[aviso] leitura dos prints falhou ({exc}) — alerta segue so' com o texto dos chamados", flush=True)
    # Interacoes com o cliente (card 'Realizar reuniao com cliente'). Falha aqui nunca derruba o painel.
    try:
        em_atend = [t['id'] for t in open_tickets if t.get('status') in ('Em atendimento', 'Em atendimento - N2')]
        interacoes = fetch_interacoes_cliente_por_id(em_atend)
        for t in open_tickets:
            if t['id'] in interacoes:
                t['interacoesCliente'] = interacoes[t['id']]
        print(f"[info] interacoes com o cliente: {len(interacoes)} chamados em atendimento consultados, "
              f"{sum(1 for v in interacoes.values() if v > 5)} com mais de 5", flush=True)
    except Exception as exc:  # noqa: BLE001
        print(f"[aviso] contagem de interacoes com o cliente falhou ({exc}) — card fica vazio neste ciclo", flush=True)
    # Ultimo comentario (acao) das Melhorias e Bugs abertos — alimenta as abas de Gestao Semanal.
    # CACHE por chamado (ultimo_comentario.json, commitado no repo): so' busca de novo o chamado cujo
    # lastActionDate mudou desde a ultima vez. Sem isso, cada sincronizacao fazia dezenas de requisicoes
    # (limite de 10/min) e o passo de busca passou de ~3 min pra ~17 min, empilhando as execucoes agendadas.
    # Falha aqui nunca derruba o painel: sem o campo, a coluna fica vazia.
    try:
        cache_path = os.path.join(BASE_DIR, "ultimo_comentario.json")
        try:
            with open(cache_path, encoding="utf-8") as f:
                cache_uc = json.load(f)
        except (FileNotFoundError, ValueError):
            cache_uc = {}
        alvo = [t for t in open_tickets if t.get('category') in ('Melhoria', 'Bug')]
        pendentes = [t['id'] for t in alvo
                     if str(t['id']) not in cache_uc or cache_uc[str(t['id'])].get('lad') != t.get('lastActionDate')]
        lad_por_id = {t['id']: t.get('lastActionDate') for t in alvo}
        CHUNK = 20  # 25 devolve 400 (Bad Request) com o expand de actions; 20 e o tamanho que funcionava
        for i in range(0, len(pendentes), CHUNK):
            lote = pendentes[i:i + CHUNK]
            filt = " or ".join(f"id eq {tid}" for tid in lote)
            achados = set()
            for base in (BASE_URL, PAST_URL):
                faltam = [tid for tid in lote if tid not in achados]
                if not faltam:
                    break
                filt = " or ".join(f"id eq {tid}" for tid in faltam)
                for r in fetch({"$select": "id", "$expand": "actions($select=description,createdDate,type)",
                                "$filter": filt, "$top": CHUNK}, base_url=base):
                    achados.add(r['id'])
                    acoes = [x for x in (r.get('actions') or []) if x.get('createdDate')]
                    if acoes:
                        ac = max(acoes, key=lambda x: x['createdDate'])
                        cache_uc[str(r['id'])] = {'lad': lad_por_id.get(r['id']), 'description': (ac.get('description') or '')[:600],
                                                  'createdDate': ac['createdDate'], 'type': ac.get('type')}
        ids_abertos = {str(t['id']) for t in alvo}
        cache_uc = {k: v for k, v in cache_uc.items() if k in ids_abertos}  # nao deixa o cache crescer com chamados ja fechados
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(cache_uc, f, ensure_ascii=False)
        for t in alvo:
            c = cache_uc.get(str(t['id']))
            if c:
                t['lastComment'] = {'description': c['description'], 'createdDate': c['createdDate'], 'type': c['type']}
        print(f"[info] ultimo comentario: {len(pendentes)} buscados agora, {len(cache_uc)} no cache, de {len(alvo)} Melhorias/Bugs abertos", flush=True)
    except Exception as e:
        print(f"[aviso] ultimo comentario nao carregado: {e}", flush=True)
    save("tickets_full.json", open_tickets)

    # 2. Resolvidos hoje
    resolved_today = fetch({
        "$select": "id,protocol,subject,category,status,resolvedIn,resolvedInFirstCall,actionCount,createdDate,origin,ownerTeam",
        "$expand": "owner($select=businessName),clients($expand=organization),statusHistories",
        "$filter": f"resolvedIn ge {today_str}T03:00:00Z",
        "$top": 200,
    })
    # 'Resolvidos hoje' = passou para 'Resolvido' hoje, ou foi fechado hoje sem nunca ter passado por 'Resolvido'.
    # Resolvido antes e so' fechado hoje nao conta de novo.
    def _resolvido_hoje(t):
        hs = t.get('statusHistories')
        if not hs:
            return True  # sem historico: mantem o comportamento antigo
        ini = f"{today_str}T03:00:00"
        if t.get('status') == 'Cancelado' and not any(h.get('status') in ('Resolvido', 'Fechado') for h in hs):
            return False  # cancelado direto nao e' resolucao
        if any(h.get('status') == 'Resolvido' for h in hs):
            return any(h.get('status') == 'Resolvido' and (h.get('changedDate') or '') >= ini for h in hs)
        return any(h.get('status') == 'Fechado' and (h.get('changedDate') or '') >= ini for h in hs)
    antes_rh = len(resolved_today)
    resolved_today = [t for t in resolved_today if _resolvido_hoje(t)]
    for t in resolved_today:
        t.pop('statusHistories', None)
    print(f"[info] resolvidos hoje: {len(resolved_today)} (descartados {antes_rh - len(resolved_today)} ja resolvidos antes)", flush=True)
    save("resolved_today.json", resolved_today)

    # 3. Resolvidos desde janeiro/2026, agrupados pelo MES DA 1a RESOLUCAO (nao pelo resolvedIn
    # atual — ver o comentario grande na funcao first_resolution_month acima sobre o porque).
    #
    # Passo A: busca os chamados por MES DE CRIACAO (createdDate, campo estavel) — offsets aqui
    # sao relativos ao mes de criacao. offsets 0/1 (mes corrente + anterior) sao buscados de novo
    # em toda sincronizacao; mais antigos que isso sao buscados uma unica vez e ficam em cache
    # (created_raw_N.json, commitado no repo) — uma vez criado, um chamado nunca muda de mes de
    # criacao, entao esse cache nunca fica desatualizado nesse sentido. So' faz o backfill de UM
    # mes de criacao sem cache por execucao (nao todos de uma vez): buscar tudo numa unica
    # execucao levou quase 40 minutos e ainda assim vinha truncado — um mes por vez, com folego
    # entre requisicoes, mantem cada execucao rapida.
    #
    # Passo B: com todos os chamados criados desde jan/2026 disponiveis (cache + frescos), calcula
    # o mes da 1a resolucao de cada um (a partir do statusHistories) e agrupa nesses baldes — essa
    # parte e' recalculada do zero a cada execucao (rapida, em memoria, sem chamada de API), entao
    # os baldes de resolucao sempre refletem o que ja foi buscado ate agora por criacao.
    JAN_2026 = datetime(2026, 1, 1)
    meses_desde_jan2026 = (now_utc.year - JAN_2026.year) * 12 + (now_utc.month - JAN_2026.month) + 1
    # Um chamado CRIADO antes de jan/2026 mas RESOLVIDO pela 1a vez dentro de jan/2026-atual
    # (backlog antigo sendo fechado) teria seu balde de resolucao correto (ex.: Janeiro) mas nunca
    # aparece, porque so' buscamos chamados criados a partir de jan/2026 — o chamado em si nunca e'
    # buscado, entao seu statusHistories nunca e' visto. MESES_BUFFER_ANTERIOR busca ALGUNS meses
    # de criacao ANTES de jan/2026 so' pra capturar esse backlog; esses meses extras nao viram
    # colunas visiveis (MONTH_LABELS/resolved_month_N.json continuam so' jan/2026-atual) — so'
    # alimentam o balde de resolucao certo quando a 1a resolucao cair dentro do periodo exibido.
    MESES_BUFFER_ANTERIOR = 6
    total_meses_busca = meses_desde_jan2026 + MESES_BUFFER_ANTERIOR
    MESES_SEMPRE_FRESCOS = 2

    def month_key(dt):
        return f"{dt.year}-{dt.month:02d}"

    # IMPORTANTE: o cache em disco e' identificado pelo MES ABSOLUTO (ex.: "2026-06"), nao pelo
    # offset relativo a agora. offset=2 hoje pode ser Junho/2026, mas offset=2 no mes que vem sera'
    # Julho/2026 — se o arquivo fosse salvo como "created_raw_2.json" (nome baseado so' no offset),
    # na virada do mes o codigo acharia que esse arquivo (na verdade Junho) ja' e' o cache de Julho
    # e nunca buscaria Julho de verdade, reintroduzindo silenciosamente o mesmo tipo de buraco que
    # motivou toda a reescrita desta busca (um mes inteiro nunca chega a ser buscado). Por isso o
    # nome do arquivo usa o mes/ano de verdade — ele so' e' considerado cache valido pro mes que
    # genuinamente representa, nao importa quantos ciclos ou meses se passem.
    # Quantos meses historicos sem cache buscar POR EXECUCAO (nao so' 1) — cada execucao roda a
    # cada ~10-15min, entao com so' 1/ciclo um backfill grande (ex.: estender o buffer mais pra
    # tras) levaria muitas horas. 3/ciclo acelera bastante (cabe tranquilo no tempo do job — cada
    # mes leva uns 20-60s + 3s de folego) sem sobrecarregar a API com uma rajada gigante.
    MESES_BACKFILL_POR_CICLO = 3
    todos_criados = []
    por_mes = {}
    contagem_abertos = {}
    backfill_feitos = 0
    for offset in range(total_meses_busca):
        target = add_months(now_utc, -offset)
        key = month_key(target)
        path = os.path.join(BASE_DIR, f"created_raw_{key}.json")
        if offset < MESES_SEMPRE_FRESCOS:
            print(f"[info] buscando mes de criacao {key} (offset={offset}, sempre fresco)...", flush=True)
            data = fetch_created_month(target.year, target.month)
            save(f"created_raw_{key}.json", data)
            print(f"[info] mes de criacao {key}: {len(data)} chamados", flush=True)
        elif os.path.exists(path):
            with open(path, encoding='utf-8-sig') as f:
                data = json.load(f)
        elif backfill_feitos < MESES_BACKFILL_POR_CICLO:
            backfill_feitos += 1
            print(f"[info] backfill: buscando mes de criacao historico {key} (offset={offset})...", flush=True)
            data = fetch_created_month(target.year, target.month, historico=True)
            if len(data) < MES_TOTAL_MINIMO_SANIDADE:
                # Um mes com poucos chamados PODE ser real (ex.: abril/2026 sempre voltou
                # exatamente 89, mesmo apos endurecer a paginacao pra so' parar numa pagina
                # vazia de verdade — confirmado com uma consulta direta que o total escala
                # proporcionalmente com o intervalo de datas, ou seja, nao e' truncamento).
                # Em vez de descartar pra sempre (o que travava o backfill nesse mes
                # eternamente, sem nunca chegar nos meses mais antigos), confirma com uma
                # segunda tentativa independente: se o numero repetir, e' real (um glitch de
                # rede/truncamento dificilmente devolveria o MESMO numero duas vezes).
                print(f"[aviso] mes de criacao {key} voltou com so' {len(data)} chamados (< {MES_TOTAL_MINIMO_SANIDADE}) — "
                      f"confirmando com uma segunda tentativa antes de aceitar ou descartar...", flush=True)
                time.sleep(3)
                data2 = fetch_created_month(target.year, target.month, historico=True)
                if len(data2) == len(data):
                    save(f"created_raw_{key}.json", data)
                    print(f"[info] mes de criacao {key}: confirmado em {len(data)} chamados nas duas tentativas "
                          f"(volume real baixo, nao truncamento) — cacheado", flush=True)
                else:
                    print(f"[aviso] mes de criacao {key} inconsistente entre tentativas ({len(data)} vs {len(data2)}) — "
                          f"NAO cacheando, tenta de novo no proximo ciclo", flush=True)
                    data = []
            else:
                save(f"created_raw_{key}.json", data)
                print(f"[info] mes de criacao {key}: {len(data)} chamados — cacheado", flush=True)
        else:
            data = []  # ainda sem cache e o backfill deste ciclo ja foi usado noutro mes
        todos_criados.extend(data)
        por_mes[key] = data
        if data:
            contagem_abertos[key] = contar_abertos_suporte(data)

    # Item 1 da auditoria: meses em cache que ficaram desatualizados (resolvidos/fechados/reabertos depois do congelamento).
    try:
        frescos = {month_key(add_months(now_utc, -o)) for o in range(MESES_SEMPRE_FRESCOS)}
        refresca_cache_obsoleto(por_mes, {str(t['id']) for t in open_tickets}, frescos)
        contagem_abertos = {k: contar_abertos_suporte(d) for k, d in por_mes.items() if d}
    except Exception as exc:  # noqa: BLE001
        print(f"[aviso] atualizacao do cache de meses antigos falhou ({exc}) — segue com o cache como esta", flush=True)
    try:
        atualizar_classes_reabertura(todos_criados)
    except Exception as exc:  # noqa: BLE001
        print(f"[aviso] leitura das reaberturas falhou ({exc}) — usa as classes ja guardadas", flush=True)

    atualizar_sensedata_nps()
    atualizar_chamados_abertos_mensal(contagem_abertos, 2)
    atualizar_pesquisa_satisfacao()

    # Passo B: agrupa por mes da 1a resolucao (offset relativo ao mes CORRENTE, mesma numeracao
    # 0=corrente/1=anterior/etc. usada pelo resto do painel).
    resolved_months = {offset: [] for offset in range(meses_desde_jan2026)}
    fora_do_periodo = 0
    sem_resolucao = 0
    fechados_sem_resolver = 0
    for t in todos_criados:
        ym = first_resolution_month(t)
        if ym is None:
            sem_resolucao += 1
            if t.get('status') == 'Fechado':
                fechados_sem_resolver += 1
            continue
        ano, mes = ym
        offset_resolucao = (now_utc.year - ano) * 12 + (now_utc.month - mes)
        if 0 <= offset_resolucao < meses_desde_jan2026:
            resolved_months[offset_resolucao].append(t)
        else:
            fora_do_periodo += 1  # resolvido antes de jan/2026 (chamado antigo reaberto ha pouco) ou no futuro
    print(f"[info] chamados buscados ate agora (inclui {MESES_BUFFER_ANTERIOR} meses de buffer antes de jan/2026 "
          f"so' pra pegar backlog antigo resolvido no periodo exibido): {len(todos_criados)} "
          f"({sem_resolucao} ainda sem resolucao ({fechados_sem_resolver} fechados sem data); "
          f"{fora_do_periodo} resolvidos fora do periodo jan/2026-atual)", flush=True)
    # customFieldValues (Motivo de Priorizacao) so' e' buscado pro mes CORRENTE (offset 0) dos
    # resolvidos — usado pro hint de tempo medio de resolucao "alto impacto vs demais" no card
    # Ao Vivo. Nao busca pra todos os meses/anos de historico (custo alto demais, milhares de
    # chamados) — so' faz sentido pro mes corrente, igual ao resto do painel (N1/N2 tecnico etc.)
    # ja so' calcula pro mes corrente por causa do mesmo tipo de limitacao de custo.
    if resolved_months.get(0):
        custom_fields_resolvidos_mes0 = fetch_custom_field_values_por_id([t['id'] for t in resolved_months[0]])
        for t in resolved_months[0]:
            t['customFieldValues'] = custom_fields_resolvidos_mes0.get(t['id'], [])
    for offset in range(meses_desde_jan2026):
        save(f"resolved_month_{offset}.json", resolved_months[offset])

    # 4. Acoes/notas dos chamados tecnicos (Bug/Melhoria/Servicos) resolvidos no mes corrente — usadas
    # pra achar, no log do DevOps/Azure, o comentario que marca quando a task foi para validacao ou
    # ficou em impedimento (o Movidesk nao tem um status proprio pra isso, e uma info que vem via nota).
    target = now_utc
    start, mid, end = month_window(target.year, target.month)

    def fetch_actions_window(a, b):
        return fetch({
            "$select": "id,protocol",
            "$expand": "actions($select=description,createdDate,type)",
            "$filter": (
                f"resolvedIn ge {a.strftime('%Y-%m-%d')}T00:00:00Z and resolvedIn lt {b.strftime('%Y-%m-%d')}T00:00:00Z"
                " and (ownerTeam eq 'Suporte' or ownerTeam eq 'Suporte N2' or ownerTeam eq 'Suporte N3')"
                " and (category eq 'Bug' or category eq 'Melhoria' or category eq 'Serviços')"
            ),
            "$top": 1000,
        })

    bug_actions = fetch_actions_window(start, mid) + fetch_actions_window(mid, end)
    save("resolved_month_0_actions.json", bug_actions)

    # 5. Acoes/notas completas dos chamados candidatos a expurgo retroativo de SLA por indisponibilidade
    # de orgao governamental (SEFAZ/ANTT/prefeitura/GNRE) — o Movidesk so criou o status dedicado
    # 'Aguardando Sefaz/ANTT' recentemente, entao pra chamados de antes disso a unica forma de saber e
    # lendo o log/comentario do chamado. Restrito, a pedido, a chamados atendidos (resolvidos) em 2026
    # que estouraram o SLA, mais todos os chamados que ainda estao abertos — nao busca acao de TODOS os
    # chamados resolvidos (custo de payload alto demais), so dos candidatos reais a essa exclusao.
    def fetch_actions_for_ids(ids, chunk_size=20, base_url=BASE_URL):
        ids = sorted(set(ids))
        out = []
        for i in range(0, len(ids), chunk_size):
            chunk = ids[i:i + chunk_size]
            filt = " or ".join(f"id eq {tid}" for tid in chunk)
            out += fetch({
                "$select": "id,protocol",
                "$expand": "actions($select=description,createdDate,type)",
                "$filter": filt,
                "$top": chunk_size,
            }, base_url=base_url)
        return out

    # Mesma logica do backfill de meses: chamados de offsets antigos (>= MESES_SEMPRE_FRESCOS) so
    # sao visiveis de forma completa via /tickets/past, nao /tickets — senao esse lookup por id
    # perderia silenciosamente os candidatos a expurgo de SLA dos meses mais antigos (jan-mar/2026,
    # por exemplo), do mesmo jeito que a busca por mes de criacao perdia a maioria dos chamados
    # antes da correcao.
    gov_check_ids_fresco = set()
    gov_check_ids_historico = set()
    for offset, data in resolved_months.items():
        for r in data:
            if (str(r.get('ownerTeam') or '').startswith('Suporte') and r.get('resolvedIn') and r.get('slaSolutionDate')
                    and r['resolvedIn'] > r['slaSolutionDate']
                    and (r.get('resolvedIn') or '').startswith('2026')):
                if offset < MESES_SEMPRE_FRESCOS:
                    gov_check_ids_fresco.add(r['id'])
                else:
                    gov_check_ids_historico.add(r['id'])
    for t in open_tickets:
        if t.get('id') is not None:
            gov_check_ids_fresco.add(t['id'])

    gov_actions = (
        fetch_actions_for_ids(gov_check_ids_fresco, base_url=BASE_URL)
        + fetch_actions_for_ids(gov_check_ids_historico, base_url=PAST_URL)
    )
    save("gov_check_actions.json", gov_actions)


if __name__ == "__main__":
    main()
