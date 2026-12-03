from contextlib import asynccontextmanager
from datetime import datetime
import hashlib
import json
from pathlib import Path
import threading
import time
from typing import Dict, List, Optional, Tuple

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from analyzer import enriquecer_diff
from comparator import comparar
from config import PASTA_SNAPSHOTS
from fetcher import baixar_snapshot, garantir_snapshot_recente, obter_identificador_recente, snapshot_existe
from github_sync import sincronizar_snapshots_github
from loader import carregar_snapshot
from models import ResumoDiff
from reporter import exportar_csv_diff

MARCADOR_BOOTSTRAP = "<!-- __ANS_BOOTSTRAP__ -->"

cache_resumos: Dict[Tuple[str, str], ResumoDiff] = {}
cache_respostas_json: Dict[Tuple[str, str], Tuple[bytes, str]] = {}
_tentativas_download_recentes: Dict[str, float] = {}
_cache_template_html: Dict[str, object] = {"mtime_ns": -1, "conteudo": ""}
_cache_lista_snapshots: Dict[str, object] = {"mtime_ns": -1, "lista": []}


def _listar_periodos() -> List[str]:
    pasta = Path(PASTA_SNAPSHOTS)
    if not pasta.exists():
        return []
    try:
        mtime_ns = pasta.stat().st_mtime_ns
    except OSError:
        return []
    if _cache_lista_snapshots["mtime_ns"] == mtime_ns:
        return list(_cache_lista_snapshots["lista"])
    arquivos = sorted(p.stem for p in pasta.glob("*.csv"))
    _cache_lista_snapshots["mtime_ns"] = mtime_ns
    _cache_lista_snapshots["lista"] = arquivos
    return list(arquivos)


def _invalidar_cache_lista_snapshots() -> None:
    _cache_lista_snapshots["mtime_ns"] = -1


def _obter_ultimo_periodo() -> str:
    arquivos = _listar_periodos()
    if arquivos:
        return arquivos[-1]
    return obter_identificador_recente()


def _obter_periodo_base_padrao(arquivos: List[str]) -> str:
    if "2026-06" in arquivos:
        return "2026-06"
    return arquivos[0] if arquivos else "2026-06"


def _validar_nome_periodo(periodo: str) -> None:
    if not periodo or "/" in periodo or "\\" in periodo or ".." in periodo:
        raise HTTPException(status_code=400, detail="Período inválido.")


def _resolver_periodo(periodo: Optional[str]) -> str:
    arquivos = _listar_periodos()
    if not periodo:
        if arquivos:
            return arquivos[-1]
        identificador = garantir_snapshot_recente()
        _invalidar_cache_lista_snapshots()
        return identificador

    _validar_nome_periodo(periodo)

    if snapshot_existe(periodo):
        return periodo

    # Se foi passado um prefixo mensal (ex.: "2026-10"), usa o snapshot mais recente daquele mês
    prefixo = f"{periodo}-"
    do_mes = [arq for arq in arquivos if arq.startswith(prefixo)]
    if do_mes:
        return do_mes[-1]

    hoje = datetime.now().strftime("%Y-%m-%d")
    mes_hoje = hoje[:7]
    pode_tentar_remoto = (not arquivos) or periodo in (hoje, mes_hoje)

    if pode_tentar_remoto:
        agora = time.monotonic()
        ultima_tentativa = _tentativas_download_recentes.get(periodo, 0.0)
        if agora - ultima_tentativa > 600.0:
            _tentativas_download_recentes[periodo] = agora
            try:
                caminho = baixar_snapshot(periodo if len(periodo) == 10 else hoje)
                _invalidar_cache_lista_snapshots()
                if caminho is not None and caminho.exists():
                    return caminho.stem
            except Exception as erro:
                if not arquivos:
                    raise HTTPException(
                        status_code=400,
                        detail=f"Erro ao obter snapshot {periodo}: {erro}",
                    )
        arquivos_atuais = _listar_periodos()
        if arquivos_atuais:
            return arquivos_atuais[-1]

    raise HTTPException(status_code=404, detail=f"Snapshot '{periodo}' não encontrado.")


def _construir_dicionario_dados(resumo: ResumoDiff) -> dict:
    return {
        "periodo_anterior": resumo.periodo_anterior,
        "periodo_atual": resumo.periodo_atual,
        "total_adicionados": len(resumo.adicionados),
        "total_removidos": len(resumo.removidos),
        "total_alterados": len(resumo.alteracoes),
        "total_inconsistencias": len(resumo.inconsistencias),
        "alteracoes_criticas": [
            {
                "registro_ans": alt.registro_ans,
                "razao_social": alt.razao_social,
                "campo": alt.campo,
                "valor_anterior": alt.valor_anterior,
                "valor_atual": alt.valor_atual,
            }
            for alt in resumo.alteracoes_criticas
        ],
        "alteracoes": [
            {
                "registro_ans": alt.registro_ans,
                "razao_social": alt.razao_social,
                "campo": alt.campo,
                "valor_anterior": alt.valor_anterior,
                "valor_atual": alt.valor_atual,
            }
            for alt in resumo.alteracoes
        ],
        "adicionados": resumo.adicionados,
        "removidos": resumo.removidos,
        "inconsistencias": [
            {
                "registro_ans": inc.registro_ans,
                "razao_social": inc.razao_social,
                "tipo": inc.tipo,
                "descricao": inc.descricao,
            }
            for inc in resumo.inconsistencias
        ],
    }


def _obter_resumo(periodo_anterior: str = "2026-06", periodo_atual: Optional[str] = None) -> ResumoDiff:
    anterior_resolvido = _resolver_periodo(periodo_anterior)
    atual_resolvido = _resolver_periodo(periodo_atual)

    chave = (anterior_resolvido, atual_resolvido)
    if chave in cache_resumos:
        return cache_resumos[chave]

    caminho_anterior = Path(PASTA_SNAPSHOTS) / f"{anterior_resolvido}.csv"
    caminho_atual = Path(PASTA_SNAPSHOTS) / f"{atual_resolvido}.csv"

    df_anterior = carregar_snapshot(caminho_anterior)
    df_atual = carregar_snapshot(caminho_atual)

    resumo = comparar(df_anterior, df_atual, anterior_resolvido, atual_resolvido)
    resultado = enriquecer_diff(resumo, df_atual)
    cache_resumos[chave] = resultado
    return resultado


def _obter_json_serializado(periodo_anterior: str = "2026-06", periodo_atual: Optional[str] = None) -> Tuple[bytes, str]:
    resumo = _obter_resumo(periodo_anterior, periodo_atual)
    chave = (resumo.periodo_anterior, resumo.periodo_atual)
    if chave in cache_respostas_json:
        return cache_respostas_json[chave]

    dicionario = _construir_dicionario_dados(resumo)
    conteudo = json.dumps(dicionario, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    etag = f'W/"{hashlib.md5(conteudo).hexdigest()[:16]}"'
    cache_respostas_json[chave] = (conteudo, etag)
    return conteudo, etag


def _aquecer_comparacao_padrao() -> None:
    arquivos = _listar_periodos()
    if len(arquivos) >= 2:
        base = _obter_periodo_base_padrao(arquivos)
        try:
            _obter_json_serializado(base, arquivos[-1])
        except Exception:
            pass


def _sincronizar_em_background() -> None:
    try:
        baixou_github = sincronizar_snapshots_github()
        if baixou_github:
            _invalidar_cache_lista_snapshots()
            _aquecer_comparacao_padrao()
    except Exception:
        pass

    try:
        antes = _listar_periodos()
        garantir_snapshot_recente()
        _invalidar_cache_lista_snapshots()
        depois = _listar_periodos()
        if depois != antes:
            _aquecer_comparacao_padrao()
    except Exception:
        pass


@asynccontextmanager
async def lifespan(_app: FastAPI):
    Path(PASTA_SNAPSHOTS).mkdir(parents=True, exist_ok=True)
    _aquecer_comparacao_padrao()
    thread_sync = threading.Thread(target=_sincronizar_em_background, name="ans-sync-bg", daemon=True)
    thread_sync.start()
    yield


app = FastAPI(lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=500, compresslevel=5)


@app.middleware("http")
async def adicionar_cache_estaticos(request: Request, call_next):
    resposta = await call_next(request)
    caminho = request.url.path
    if caminho.startswith("/static/"):
        if caminho.endswith(".js") and "vue" in caminho:
            resposta.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            resposta.headers["Cache-Control"] = "public, max-age=86400"
    return resposta


app.mount("/static", StaticFiles(directory="static"), name="static")


def _ler_template_index() -> str:
    caminho = Path("static/index.html")
    stat = caminho.stat()
    if _cache_template_html["mtime_ns"] != stat.st_mtime_ns:
        _cache_template_html["conteudo"] = caminho.read_text(encoding="utf-8")
        _cache_template_html["mtime_ns"] = stat.st_mtime_ns
    return str(_cache_template_html["conteudo"])


@app.get("/")
def pagina_inicial(request: Request):
    html = _ler_template_index()
    if MARCADOR_BOOTSTRAP not in html:
        return HTMLResponse(content=html)

    snapshots = _listar_periodos()
    if not snapshots:
        return HTMLResponse(content=html)

    param_ant = request.query_params.get("anterior") or request.query_params.get("periodo_anterior")
    param_atu = request.query_params.get("atual") or request.query_params.get("periodo_atual")

    periodo_ant = param_ant or _obter_periodo_base_padrao(snapshots)
    periodo_atu = param_atu or snapshots[-1]

    try:
        dados_bytes, _ = _obter_json_serializado(periodo_ant, periodo_atu)
        dados_json_seguro = dados_bytes.decode("utf-8").replace("</", "<\\/")
        snapshots_json = json.dumps(snapshots, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
        script_bootstrap = (
            '<script id="ans-bootstrap" type="application/json">'
            f'{{"snapshots":{snapshots_json},"dados":{dados_json_seguro}}}'
            "</script>"
        )
        html_injetado = html.replace(MARCADOR_BOOTSTRAP, script_bootstrap, 1)
    except HTTPException:
        snapshots_json = json.dumps(snapshots, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
        script_bootstrap = (
            '<script id="ans-bootstrap" type="application/json">'
            f'{{"snapshots":{snapshots_json},"dados":null}}'
            "</script>"
        )
        html_injetado = html.replace(MARCADOR_BOOTSTRAP, script_bootstrap, 1)

    return HTMLResponse(content=html_injetado, headers={"Cache-Control": "no-cache"})


@app.get("/api/snapshots")
def listar_snapshots():
    return _listar_periodos()


@app.get("/api/dados")
def obter_dados(
    request: Request,
    periodo_anterior: str = "2026-06",
    periodo_atual: Optional[str] = None,
):
    conteudo, etag = _obter_json_serializado(periodo_anterior, periodo_atual)
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers={"ETag": etag})
    return Response(
        content=conteudo,
        media_type="application/json",
        headers={
            "ETag": etag,
            "Cache-Control": "public, max-age=60, stale-while-revalidate=300",
        },
    )


@app.get("/api/download-csv")
def baixar_csv(periodo_anterior: str = "2026-06", periodo_atual: Optional[str] = None):
    resumo = _obter_resumo(periodo_anterior, periodo_atual)
    caminho_csv = exportar_csv_diff(resumo)
    return FileResponse(
        caminho_csv,
        filename=f"diff_{resumo.periodo_anterior}_{resumo.periodo_atual}.csv",
        media_type="text/csv",
    )


if __name__ == "__main__":
    import os
    import uvicorn

    port = int(os.getenv("PORT", 8000))
    host = "0.0.0.0" if os.getenv("PORT") else "127.0.0.1"
    uvicorn.run("api:app", host=host, port=port, reload=not os.getenv("PORT"))

