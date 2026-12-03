from typing import Any, Dict, Iterable, List

from config import COLUNA_CHAVE, COLUNAS_MONITORADAS
from models import Alteracao, ResumoDiff


def _extrair_registros(dados: Any) -> Iterable[Dict[str, Any]]:
    if isinstance(dados, (list, tuple)):
        return dados
    if hasattr(dados, "to_dict"):
        return dados.to_dict("records")
    return list(dados)


def _indexar_por_chave(dados: Any) -> Dict[str, Dict[str, Any]]:
    chave_col = COLUNA_CHAVE
    return {registro[chave_col]: registro for registro in _extrair_registros(dados)}


def _detectar_adicionados(anterior: dict, atual: dict) -> List[dict]:
    chaves_novas = set(atual) - set(anterior)
    return [atual[chave] for chave in sorted(chaves_novas)]


def _detectar_removidos(anterior: dict, atual: dict) -> List[dict]:
    chaves_removidas = set(anterior) - set(atual)
    return [anterior[chave] for chave in sorted(chaves_removidas)]


def _detectar_alteracoes(anterior: dict, atual: dict) -> List[Alteracao]:
    chaves_comuns = sorted(set(anterior) & set(atual))
    alteracoes: List[Alteracao] = []
    colunas = COLUNAS_MONITORADAS

    for chave in chaves_comuns:
        registro_antes = anterior[chave]
        registro_depois = atual[chave]
        razao_social = registro_depois.get("razao_social", "")

        for campo in colunas:
            valor_antes = registro_antes.get(campo, "")
            valor_depois = registro_depois.get(campo, "")
            if type(valor_antes) is not str:
                valor_antes = str(valor_antes)
            if type(valor_depois) is not str:
                valor_depois = str(valor_depois)

            if valor_antes != valor_depois:
                alteracoes.append(
                    Alteracao(
                        registro_ans=chave,
                        razao_social=razao_social,
                        campo=campo,
                        valor_anterior=valor_antes,
                        valor_atual=valor_depois,
                    )
                )

    return alteracoes


def comparar(
    df_anterior: Any,
    df_atual: Any,
    periodo_anterior: str,
    periodo_atual: str,
) -> ResumoDiff:
    registros_anterior = _indexar_por_chave(df_anterior)
    registros_atual = _indexar_por_chave(df_atual)

    return ResumoDiff(
        periodo_anterior=periodo_anterior,
        periodo_atual=periodo_atual,
        adicionados=_detectar_adicionados(registros_anterior, registros_atual),
        removidos=_detectar_removidos(registros_anterior, registros_atual),
        alteracoes=_detectar_alteracoes(registros_anterior, registros_atual),
    )

