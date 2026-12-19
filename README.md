# Automação — Monitor de Serviços em Python

Projeto de automação em Python (apenas biblioteca padrão, Python 3.10+) que verifica periodicamente se sites e APIs estão a responder, regista o histórico e calcula disponibilidade e latência — pensado para correr sozinho com `cron`, Agendador de Tarefas ou CI.

## Funcionalidades

- Verificações HTTP/HTTPS em paralelo com `ThreadPoolExecutor` (configurável).
- Novas tentativas com espera exponencial e *jitter* antes de declarar um serviço em baixo.
- Critérios por serviço: código HTTP esperado, texto obrigatório no corpo e latência máxima.
- Configuração em JSON validada, com mensagens de erro claras (ver `servicos.exemplo.json`).
- Histórico append-only em JSONL (uma linha por verificação) para análise posterior.
- Estatísticas a partir do histórico: disponibilidade %, latência média/p95 e última falha.
- Relatório em Markdown pronto a colar num issue ou a enviar por correio.
- Código de saída `0` (tudo bem), `1` (algum serviço em baixo) ou `2` (erro de configuração) — ideal para automatizar alertas.

## Estrutura

```text
.
├── monitor.py              # CLI + motor de verificação
├── servicos.exemplo.json   # configuração de exemplo
├── test_monitor.py         # testes com unittest (sem rede real)
└── README.md
```

## Utilização

```bash
cp servicos.exemplo.json servicos.json   # e edite os seus serviços
python monitor.py servicos.json
python monitor.py servicos.json --historico historico.jsonl --relatorio relatorio.md
python monitor.py servicos.json --trabalhadores 20 --tentativas 3

# Só estatísticas do histórico, sem verificar nada:
python monitor.py --estatisticas historico.jsonl
```

### Configuração (`servicos.json`)

```json
{
  "servicos": [
    {"nome": "site", "url": "https://exemplo.pt", "codigo_esperado": 200},
    {"nome": "api", "url": "https://api.exemplo.pt/saude",
     "texto_esperado": "\"ok\"", "latencia_max_ms": 1500, "timeout_s": 5}
  ]
}
```

| Campo | Obrigatório | Descrição |
| --- | --- | --- |
| `nome` | sim | Nome curto e único do serviço |
| `url` | sim | URL `http://` ou `https://` |
| `codigo_esperado` | não | Por omissão `200` |
| `texto_esperado` | não | Texto que tem de aparecer no corpo da resposta |
| `latencia_max_ms` | não | Acima disto, o serviço conta como degradado/em baixo |
| `timeout_s` | não | Por omissão `10` segundos |

## Exemplo de saída

```text
[OK]    site  200  183 ms
[FALHA] api   timeout após 3 tentativas
Resumo: 1/2 serviços operacionais.
```

## Agendamento (exemplo cron, a cada 5 minutos)

```cron
*/5 * * * * cd /opt/monitor && python3 monitor.py servicos.json --historico historico.jsonl >> monitor.log 2>&1
```

## Testes

```bash
python -m unittest -v
```

Os testes usam um transporte falso injetável — não fazem pedidos de rede — e cobrem sucesso, código errado, texto em falta, latência excessiva, novas tentativas, validação da configuração e estatísticas.

## Ideias para evoluir

- Alertas por webhook/e-mail apenas quando o estado muda; gráficos a partir do JSONL; verificações TCP/DNS/certificado TLS; página de estado estática.
