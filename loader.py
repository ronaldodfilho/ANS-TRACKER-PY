import csv
import io
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Tuple

from config import CODIFICACAO, COLUNA_CHAVE, SEPARADOR

MAPA_REGIOES = {
    "1": "Nacional",
    "2": "Grupo de Estados",
    "3": "Estadual",
    "4": "Grupo de Municípios",
    "5": "Intermunicipal",
    "6": "Municipal",
}

VALORES_NULOS = frozenset({
    "", "#N/A", "#N/A N/A", "#NA", "-1.#IND", "-1.#QNAN", "-NaN", "-nan",
    "1.#IND", "1.#QNAN", "<NA>", "N/A", "NA", "NULL", "NaN", "None",
    "n/a", "nan", "null",
})


def _remover_acentos(texto: str) -> str:
    normalizado = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in normalizado if not unicodedata.combining(c))


def _normalizar_nome_coluna(coluna: str) -> str:
    nome = coluna.lstrip("\ufeff").strip().lower().replace(" ", "_").replace("-", "_")
    nome = _remover_acentos(nome)
    if nome == "registro_operadora":
        return COLUNA_CHAVE
    return nome


@lru_cache(maxsize=32)
def _carregar_snapshot_cacheado(caminho_str: str, mtime_ns: int, tamanho: int) -> Tuple[Dict[str, str], ...]:
    conteudo = Path(caminho_str).read_bytes()
    try:
        texto = conteudo.decode("utf-8-sig")
    except UnicodeDecodeError:
        texto = conteudo.decode(CODIFICACAO)

    leitor = csv.reader(io.StringIO(texto), delimiter=SEPARADOR)
    try:
        cabecalho_bruto = next(leitor)
    except StopIteration:
        return ()

    cabecalho = [_normalizar_nome_coluna(col) for col in cabecalho_bruto]
    total_colunas = len(cabecalho)
    idx_chave = cabecalho.index(COLUNA_CHAVE) if COLUNA_CHAVE in cabecalho else -1
    idx_regiao = (
        cabecalho.index("regiao_de_comercializacao")
        if "regiao_de_comercializacao" in cabecalho
        else -1
    )

    registros: List[Dict[str, str]] = []
    nulos = VALORES_NULOS
    mapa_regioes = MAPA_REGIOES

    for linha in leitor:
        if not linha:
            continue
        if len(linha) < total_colunas:
            linha.extend([""] * (total_colunas - len(linha)))
        valores = ["" if val in nulos else val.strip() for val in linha[:total_colunas]]
        if idx_chave >= 0:
            valores[idx_chave] = valores[idx_chave].zfill(6)
        if idx_regiao >= 0:
            regiao = valores[idx_regiao]
            valores[idx_regiao] = mapa_regioes.get(regiao, regiao)
        registros.append(dict(zip(cabecalho, valores)))

    return tuple(registros)


def carregar_snapshot(caminho: Path) -> List[Dict[str, str]]:
    caminho_obj = Path(caminho)
    stat = caminho_obj.stat()
    return list(_carregar_snapshot_cacheado(str(caminho_obj.resolve()), stat.st_mtime_ns, stat.st_size))
