"""Monitor automático de serviços HTTP.

Verifica serviços em paralelo, repete em caso de falha com espera
exponencial, regista histórico JSONL e calcula disponibilidade.
Apenas biblioteca padrão; o transporte é injetável para testes.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse


@dataclass
class Servico:
    nome: str
    url: str
    codigo_esperado: int = 200
    texto_esperado: str | None = None
    latencia_max_ms: float | None = None
    timeout_s: float = 10.0


@dataclass
class Resultado:
    nome: str
    url: str
    ok: bool
    codigo: int | None
    latencia_ms: float
    tentativas: int
    erro: str | None = None
    momento: str = ""

    def para_dict(self) -> dict:
        return asdict(self)


# Um transporte devolve (código HTTP, corpo) ou levanta uma exceção.
Transporte = Callable[[Servico], tuple[int, str]]


def transporte_http(servico: Servico) -> tuple[int, str]:
    pedido = urllib.request.Request(
        servico.url, headers={"User-Agent": "monitor-servicos/1.0"})
    try:
        with urllib.request.urlopen(pedido, timeout=servico.timeout_s) as resp:
            corpo = resp.read(200_000).decode("utf-8", errors="replace")
            return resp.status, corpo
    except urllib.error.HTTPError as exc:  # 4xx/5xx também são resposta
        corpo = exc.read(200_000).decode("utf-8", errors="replace")
        return exc.code, corpo


def _avaliar(servico: Servico, codigo: int, corpo: str,
             latencia_ms: float) -> str | None:
    """Devolve a razão da falha, ou None se estiver tudo bem."""
    if codigo != servico.codigo_esperado:
        return f"código {codigo} (esperado {servico.codigo_esperado})"
    if servico.texto_esperado and servico.texto_esperado not in corpo:
        return "texto esperado não encontrado no corpo"
    if servico.latencia_max_ms is not None and latencia_ms > servico.latencia_max_ms:
        return (f"latência {latencia_ms:.0f} ms acima do máximo "
                f"{servico.latencia_max_ms:.0f} ms")
    return None


def verificar(servico: Servico, transporte: Transporte = transporte_http,
              tentativas: int = 3, espera_base_s: float = 0.5,
              dormir: Callable[[float], None] = time.sleep) -> Resultado:
    ultimo_erro: str | None = None
    ultimo_codigo: int | None = None
    latencia_ms = 0.0
    for tentativa in range(1, tentativas + 1):
        inicio = time.perf_counter()
        try:
            codigo, corpo = transporte(servico)
            latencia_ms = (time.perf_counter() - inicio) * 1000
            ultimo_codigo = codigo
            ultimo_erro = _avaliar(servico, codigo, corpo, latencia_ms)
        except Exception as exc:  # rede, DNS, timeout, TLS...
            latencia_ms = (time.perf_counter() - inicio) * 1000
            ultimo_codigo = None
            ultimo_erro = f"{type(exc).__name__}: {exc}"
        if ultimo_erro is None:
            return Resultado(servico.nome, servico.url, True, ultimo_codigo,
                             round(latencia_ms, 1), tentativa, None,
                             datetime.now(timezone.utc).isoformat(timespec="seconds"))
        if tentativa < tentativas:
            espera = espera_base_s * (2 ** (tentativa - 1))
            dormir(espera + random.uniform(0, espera_base_s))  # jitter
    return Resultado(servico.nome, servico.url, False, ultimo_codigo,
                     round(latencia_ms, 1), tentativas, ultimo_erro,
                     datetime.now(timezone.utc).isoformat(timespec="seconds"))


def verificar_todos(servicos: list[Servico], trabalhadores: int = 8,
                    **opcoes) -> list[Resultado]:
    """Verifica em paralelo, mantendo a ordem da configuração."""
    if not servicos:
        return []
    with ThreadPoolExecutor(max_workers=max(1, trabalhadores)) as pool:
        return list(pool.map(lambda s: verificar(s, **opcoes), servicos))


def carregar_config(caminho: Path) -> list[Servico]:
    """Lê e valida a configuração JSON; ValueError com mensagem clara."""
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"configuração ilegível: {exc}") from exc
    itens = dados.get("servicos") if isinstance(dados, dict) else None
    if not isinstance(itens, list) or not itens:
        raise ValueError("a configuração precisa de uma lista 'servicos' não vazia")
    servicos: list[Servico] = []
    nomes: set[str] = set()
    campos = {"nome", "url", "codigo_esperado", "texto_esperado",
              "latencia_max_ms", "timeout_s"}
    for i, item in enumerate(itens, 1):
        if not isinstance(item, dict):
            raise ValueError(f"serviço #{i}: deve ser um objeto JSON")
        desconhecidos = set(item) - campos
        if desconhecidos:
            raise ValueError(f"serviço #{i}: campos desconhecidos {sorted(desconhecidos)}")
        nome, url = item.get("nome"), item.get("url")
        if not nome or not isinstance(nome, str):
            raise ValueError(f"serviço #{i}: 'nome' é obrigatório")
        if nome in nomes:
            raise ValueError(f"nome duplicado: {nome!r}")
        nomes.add(nome)
        partes = urlparse(url) if isinstance(url, str) else None
        if not partes or partes.scheme not in {"http", "https"} or not partes.netloc:
            raise ValueError(f"{nome}: 'url' deve ser http(s) válida")
        servicos.append(Servico(
            nome=nome, url=url,
            codigo_esperado=int(item.get("codigo_esperado", 200)),
            texto_esperado=item.get("texto_esperado"),
            latencia_max_ms=item.get("latencia_max_ms"),
            timeout_s=float(item.get("timeout_s", 10)),
        ))
    return servicos


def registar_historico(caminho: Path, resultados: list[Resultado]) -> None:
    with caminho.open("a", encoding="utf-8") as ficheiro:
        for resultado in resultados:
            ficheiro.write(json.dumps(resultado.para_dict(), ensure_ascii=False) + "\n")


def ler_historico(caminho: Path) -> list[dict]:
    registos = []
    for linha in caminho.read_text(encoding="utf-8").splitlines():
        linha = linha.strip()
        if linha:
            registos.append(json.loads(linha))
    return registos


def _percentil(valores: list[float], pct: float) -> float:
    ordenados = sorted(valores)
    indice = max(0, math.ceil(pct / 100 * len(ordenados)) - 1)
    return ordenados[indice]


def estatisticas(registos: list[dict]) -> dict[str, dict]:
    por_servico: dict[str, list[dict]] = defaultdict(list)
    for registo in registos:
        por_servico[registo["nome"]].append(registo)
    resultado = {}
    for nome, itens in sorted(por_servico.items()):
        latencias = [float(i["latencia_ms"]) for i in itens]
        falhas = [i for i in itens if not i["ok"]]
        resultado[nome] = {
            "total": len(itens),
            "ok": len(itens) - len(falhas),
            "disponibilidade_pct": round(100 * (len(itens) - len(falhas)) / len(itens), 2),
            "latencia_media_ms": round(sum(latencias) / len(latencias), 1),
            "latencia_p95_ms": round(_percentil(latencias, 95), 1),
            "ultima_falha": falhas[-1]["momento"] if falhas else None,
        }
    return resultado


def relatorio_markdown(resultados: list[Resultado]) -> str:
    linhas = ["# Relatório do monitor de serviços", "",
              "| Serviço | Estado | Código | Latência | Tentativas | Erro |",
              "| --- | --- | --- | --- | --- | --- |"]
    for r in resultados:
        estado = "OK" if r.ok else "FALHA"
        linhas.append(f"| {r.nome} | {estado} | {r.codigo or '-'} | "
                      f"{r.latencia_ms:.0f} ms | {r.tentativas} | {r.erro or '-'} |")
    operacionais = sum(1 for r in resultados if r.ok)
    linhas += ["", f"**Resumo:** {operacionais}/{len(resultados)} serviços operacionais."]
    return "\n".join(linhas) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Monitoriza serviços HTTP.")
    parser.add_argument("config", type=Path, nargs="?",
                        help="Ficheiro JSON de configuração")
    parser.add_argument("--historico", type=Path, default=None)
    parser.add_argument("--relatorio", type=Path, default=None)
    parser.add_argument("--trabalhadores", type=int, default=8)
    parser.add_argument("--tentativas", type=int, default=3)
    parser.add_argument("--estatisticas", type=Path, default=None,
                        help="Só mostrar estatísticas deste histórico JSONL")
    args = parser.parse_args(argv)
    if args.estatisticas:
        try:
            dados = estatisticas(ler_historico(args.estatisticas))
        except (OSError, json.JSONDecodeError, KeyError) as exc:
            print(f"Erro a ler o histórico: {exc}", file=sys.stderr)
            return 2
        for nome, s in dados.items():
            print(f"{nome}: disponibilidade {s['disponibilidade_pct']}% "
                  f"({s['ok']}/{s['total']}), média {s['latencia_media_ms']} ms, "
                  f"p95 {s['latencia_p95_ms']} ms, última falha: {s['ultima_falha'] or '-'}")
        return 0
    if not args.config:
        parser.error("indique o ficheiro de configuração ou --estatisticas")
    try:
        servicos = carregar_config(args.config)
    except ValueError as exc:
        print(f"Erro de configuração: {exc}", file=sys.stderr)
        return 2
    resultados = verificar_todos(servicos, trabalhadores=args.trabalhadores,
                                 tentativas=max(1, args.tentativas))
    for r in resultados:
        if r.ok:
            print(f"[OK]    {r.nome}  {r.codigo}  {r.latencia_ms:.0f} ms")
        else:
            print(f"[FALHA] {r.nome}  {r.erro} (após {r.tentativas} tentativas)")
    operacionais = sum(1 for r in resultados if r.ok)
    print(f"Resumo: {operacionais}/{len(resultados)} serviços operacionais.")
    if args.historico:
        registar_historico(args.historico, resultados)
    if args.relatorio:
        args.relatorio.write_text(relatorio_markdown(resultados), encoding="utf-8")
    return 0 if operacionais == len(resultados) else 1


if __name__ == "__main__":
    sys.exit(main())
