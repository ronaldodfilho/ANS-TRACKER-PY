import re
from collections import defaultdict
from typing import Any, Dict, List

from models import Inconsistencia, ResumoDiff

PADRAO_CNPJ = re.compile(r"^\d{14}$")
NAO_DIGITOS = re.compile(r"\D")


def _extrair_registros(dados: Any) -> List[Dict[str, Any]]:
    if isinstance(dados, list):
        return dados
    if isinstance(dados, tuple):
        return list(dados)
    if hasattr(dados, "to_dict"):
        return dados.to_dict("records")
    return list(dados)


def _cnpj_valido(valor: str) -> bool:
    if len(valor) == 14 and valor.isascii() and valor.isdigit():
        return True
    apenas_numeros = NAO_DIGITOS.sub("", valor)
    return bool(PADRAO_CNPJ.match(apenas_numeros))


def analisar_inconsistencias(df: Any) -> List[Inconsistencia]:
    registros = _extrair_registros(df)
    cnpjs_invalidos: List[Inconsistencia] = []
    razoes_vazias: List[Inconsistencia] = []
    contagem_por_registro: Dict[str, List[str]] = defaultdict(list)

    for linha in registros:
        reg_ans = str(linha.get("registro_ans", ""))
        razao = str(linha.get("razao_social", ""))
        cnpj = str(linha.get("cnpj", ""))

        if cnpj and not _cnpj_valido(cnpj):
            cnpjs_invalidos.append(
                Inconsistencia(
                    registro_ans=reg_ans,
                    razao_social=razao,
                    tipo="cnpj_invalido",
                    descricao=f"CNPJ '{cnpj}' fora do formato esperado (14 digitos)",
                )
            )

        contagem_por_registro[reg_ans].append(razao)

        if not razao.strip():
            razoes_vazias.append(
                Inconsistencia(
                    registro_ans=reg_ans,
                    razao_social="",
                    tipo="razao_social_vazia",
                    descricao="Operadora sem razao social cadastrada",
                )
            )

    duplicatas = [
        Inconsistencia(
            registro_ans=reg_ans,
            razao_social=razoes[0] if razoes else "",
            tipo="registro_duplicado",
            descricao=f"Registro ANS aparece {len(razoes)}x no mesmo snapshot",
        )
        for reg_ans, razoes in sorted(contagem_por_registro.items())
        if len(razoes) > 1
    ]

    return cnpjs_invalidos + duplicatas + razoes_vazias


def enriquecer_diff(resumo: ResumoDiff, df_atual: Any) -> ResumoDiff:
    resumo.inconsistencias = analisar_inconsistencias(df_atual)
    return resumo

