import base64
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
from typing import Dict, Optional

import requests

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

_SESSAO = requests.Session()


def _obter_cabecalhos(token: str) -> dict:
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "ANS-TRACKER-PY",
    }


def _listar_arquivos_remotos(repositorio: str, cabecalhos: dict) -> Optional[Dict[str, str]]:
    url = f"https://api.github.com/repos/{repositorio}/contents/data/snapshots"
    try:
        resposta = _SESSAO.get(url, headers=cabecalhos, timeout=(4, 10))
        if resposta.status_code != 200:
            return None
        itens = resposta.json()
        if not isinstance(itens, list):
            return None
        return {
            item["name"]: item.get("download_url", "")
            for item in itens
            if isinstance(item, dict) and item.get("name", "").endswith(".csv")
        }
    except Exception:
        return None


def salvar_snapshot_github(
    nome_arquivo: str,
    conteudo: bytes,
    checar_existencia: bool = True,
) -> bool:
    token = os.getenv("GITHUB_TOKEN")
    repositorio = os.getenv("GITHUB_REPO")

    if not token or not repositorio:
        return False

    url = f"https://api.github.com/repos/{repositorio}/contents/data/snapshots/{nome_arquivo}"
    cabecalhos = _obter_cabecalhos(token)

    try:
        if checar_existencia:
            resposta_checagem = _SESSAO.get(url, headers=cabecalhos, timeout=(4, 10))
            if resposta_checagem.status_code == 200:
                return True

        dados = {
            "message": f"backup: {nome_arquivo}",
            "content": base64.b64encode(conteudo).decode("utf-8"),
        }

        resposta_envio = _SESSAO.put(url, headers=cabecalhos, json=dados, timeout=(5, 25))
        return resposta_envio.status_code in (200, 201)
    except Exception:
        return False


def _baixar_arquivo_remoto(caminho_arquivo: Path, download_url: str, cabecalhos: dict) -> bool:
    try:
        resposta = _SESSAO.get(download_url, headers=cabecalhos, timeout=(4, 20))
        if resposta.status_code == 200:
            caminho_arquivo.write_bytes(resposta.content)
            return True
    except Exception:
        pass
    return False


def sincronizar_snapshots_github(pasta: str = "data/snapshots") -> bool:
    """Sincroniza snapshots locais e remotos fazendo apenas 1 listagem na API do GitHub.
    Retorna True se algum novo snapshot remoto foi baixado localmente.
    """
    token = os.getenv("GITHUB_TOKEN")
    repositorio = os.getenv("GITHUB_REPO")

    if not token or not repositorio:
        return False

    cabecalhos = _obter_cabecalhos(token)
    remotos = _listar_arquivos_remotos(repositorio, cabecalhos)
    if remotos is None:
        return False

    caminho_pasta = Path(pasta)
    caminho_pasta.mkdir(parents=True, exist_ok=True)
    locais = {arq.name: arq for arq in caminho_pasta.glob("*.csv")}

    faltando_local = [
        (caminho_pasta / nome, url)
        for nome, url in remotos.items()
        if nome not in locais and url
    ]

    baixou_novo = False
    if faltando_local:
        with ThreadPoolExecutor(max_workers=min(6, len(faltando_local))) as pool:
            resultados = list(
                pool.map(
                    lambda item: _baixar_arquivo_remoto(item[0], item[1], cabecalhos),
                    faltando_local,
                )
            )
            baixou_novo = any(resultados)

    faltando_remoto = [arq for nome, arq in sorted(locais.items()) if nome not in remotos]
    for arquivo in faltando_remoto:
        salvar_snapshot_github(arquivo.name, arquivo.read_bytes(), checar_existencia=False)

    return baixou_novo


def baixar_snapshots_github(pasta_destino: str = "data/snapshots") -> None:
    token = os.getenv("GITHUB_TOKEN")
    repositorio = os.getenv("GITHUB_REPO")

    if not token or not repositorio:
        return

    cabecalhos = _obter_cabecalhos(token)
    remotos = _listar_arquivos_remotos(repositorio, cabecalhos)
    if not remotos:
        return

    caminho_pasta = Path(pasta_destino)
    caminho_pasta.mkdir(parents=True, exist_ok=True)

    pendentes = [
        (caminho_pasta / nome, url)
        for nome, url in remotos.items()
        if not (caminho_pasta / nome).exists() and url
    ]
    if pendentes:
        with ThreadPoolExecutor(max_workers=min(6, len(pendentes))) as pool:
            list(pool.map(lambda item: _baixar_arquivo_remoto(item[0], item[1], cabecalhos), pendentes))


def enviar_snapshots_locais_github(pasta_origem: str = "data/snapshots") -> None:
    token = os.getenv("GITHUB_TOKEN")
    repositorio = os.getenv("GITHUB_REPO")

    if not token or not repositorio:
        return

    caminho_pasta = Path(pasta_origem)
    if not caminho_pasta.exists():
        return

    cabecalhos = _obter_cabecalhos(token)
    remotos = _listar_arquivos_remotos(repositorio, cabecalhos)
    if remotos is None:
        return

    for arquivo in sorted(caminho_pasta.glob("*.csv")):
        if arquivo.name not in remotos:
            salvar_snapshot_github(arquivo.name, arquivo.read_bytes(), checar_existencia=False)

