# -*- coding: utf-8 -*-
"""Atualiza bugs_azure.json: work items do tipo Bug do Azure DevOps (projeto EmiteAi) com o campo Chamado preenchido,
criados nos ultimos DIAS dias. Usado pelo painel (Historico > Bugs no Azure; Ao Vivo > Pre-analise).

So' roda se houver o token AZURE_DEVOPS_PAT (somente leitura de Work Items basta). Sem token, ou se der erro, o arquivo
que ja esta no repositorio continua valendo — nunca derruba o painel.

uso: python atualizar_bugs_azure.py
"""
import base64
import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta

ORG = 'https://dev.azure.com/emiteai'
PROJETO = 'EmiteAi'
DIAS = int(os.environ.get('BUGS_AZURE_DIAS', '200'))
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SAIDA = os.path.join(BASE_DIR, 'bugs_azure.json')

CAMPOS = {
    'System.Title': 'titulo', 'System.State': 'estado', 'System.CreatedDate': 'criado',
    'Microsoft.VSTS.Common.ClosedDate': 'fechado', 'Custom.Chamado': 'chamado', 'Custom.Funcionalidade': 'func',
    'Custom.b669586e-b128-4fa4-82ed-4105d4c10b2d': 'cliente', 'Custom.2239308a-74dc-449d-84a7-98ae88f48454': 'tipo',
    'Microsoft.VSTS.Common.Severity': 'sev',
}


def _req(url, corpo=None, pat=''):
    auth = base64.b64encode((':' + pat).encode()).decode()
    dados = json.dumps(corpo).encode() if corpo is not None else None
    r = urllib.request.Request(url, data=dados, method='POST' if dados else 'GET',
                               headers={'Authorization': 'Basic ' + auth, 'Content-Type': 'application/json'})
    with urllib.request.urlopen(r, timeout=60) as resp:
        return json.loads(resp.read().decode('utf-8'))


def main():
    pat = os.environ.get('AZURE_DEVOPS_PAT', '').strip()
    if not pat:
        print('[bugs_azure] sem AZURE_DEVOPS_PAT — mantendo bugs_azure.json do repositorio')
        return 0
    desde = (datetime.utcnow() - timedelta(days=DIAS)).strftime('%Y-%m-%d')
    wiql = ("SELECT [System.Id] FROM WorkItems WHERE [System.TeamProject] = '%s' AND [System.WorkItemType] = 'Bug' "
            "AND [System.CreatedDate] >= '%s' AND [Custom.Chamado] <> '' ORDER BY [System.Id] DESC") % (PROJETO, desde)
    res = _req(f'{ORG}/{PROJETO}/_apis/wit/wiql?api-version=7.1', {'query': wiql}, pat)
    ids = [w['id'] for w in res.get('workItems', [])]
    saida = []
    for i in range(0, len(ids), 200):
        lote = _req(f'{ORG}/{PROJETO}/_apis/wit/workitemsbatch?api-version=7.1', {'ids': ids[i:i + 200], 'fields': list(CAMPOS)}, pat)
        for w in lote.get('value', []):
            f = w.get('fields', {})
            item = {'id': w['id']}
            for campo, nome in CAMPOS.items():
                v = f.get(campo)
                item[nome] = v.strip() if isinstance(v, str) else v
            saida.append(item)
    if not saida:
        print('[bugs_azure] consulta voltou vazia — mantendo o arquivo atual')
        return 0
    with open(SAIDA, 'w', encoding='utf-8') as fh:
        json.dump(saida, fh, ensure_ascii=False)
    print(f'[bugs_azure] {len(saida)} bugs gravados')
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except Exception as exc:  # nunca derruba o robo
        print(f'[bugs_azure] falhou ({exc}) — mantendo o arquivo atual')
        sys.exit(0)
