"""Testes do monitor (sem rede real): python -m unittest -v"""

import json
import tempfile
import unittest
from pathlib import Path

from monitor import (Servico, carregar_config, estatisticas,
                     relatorio_markdown, verificar, verificar_todos)

SEM_ESPERA = lambda segundos: None  # noqa: E731


def transporte_fixo(codigo, corpo=""):
    return lambda servico: (codigo, corpo)


class TestMonitor(unittest.TestCase):
    def setUp(self):
        self.servico = Servico("site", "https://exemplo.pt")

    def test_sucesso(self):
        r = verificar(self.servico, transporte_fixo(200, "olá"), dormir=SEM_ESPERA)
        self.assertTrue(r.ok)
        self.assertEqual(r.tentativas, 1)

    def test_codigo_errado_falha_apos_tentativas(self):
        r = verificar(self.servico, transporte_fixo(500), tentativas=3,
                      dormir=SEM_ESPERA)
        self.assertFalse(r.ok)
        self.assertEqual(r.tentativas, 3)
        self.assertIn("500", r.erro)

    def test_recupera_na_segunda_tentativa(self):
        respostas = iter([(503, ""), (200, "ok")])
        r = verificar(self.servico, lambda s: next(respostas),
                      tentativas=3, dormir=SEM_ESPERA)
        self.assertTrue(r.ok)
        self.assertEqual(r.tentativas, 2)

    def test_texto_esperado_em_falta(self):
        servico = Servico("api", "https://api.exemplo.pt", texto_esperado='"ok"')
        r = verificar(servico, transporte_fixo(200, '{"estado": "erro"}'),
                      tentativas=1, dormir=SEM_ESPERA)
        self.assertFalse(r.ok)
        self.assertIn("texto", r.erro)

    def test_excecao_de_rede(self):
        def explode(servico):
            raise TimeoutError("demorou demasiado")
        r = verificar(self.servico, explode, tentativas=2, dormir=SEM_ESPERA)
        self.assertFalse(r.ok)
        self.assertIn("TimeoutError", r.erro)

    def test_verificar_todos_mantem_ordem(self):
        servicos = [Servico(f"s{i}", "https://exemplo.pt") for i in range(5)]
        resultados = verificar_todos(servicos, trabalhadores=3,
                                     transporte=transporte_fixo(200),
                                     dormir=SEM_ESPERA)
        self.assertEqual([r.nome for r in resultados],
                         [f"s{i}" for i in range(5)])

    def test_config_valida_e_invalida(self):
        with tempfile.TemporaryDirectory() as tmp:
            caminho = Path(tmp) / "servicos.json"
            caminho.write_text(json.dumps({"servicos": [
                {"nome": "site", "url": "https://exemplo.pt"}]}),
                encoding="utf-8")
            self.assertEqual(carregar_config(caminho)[0].nome, "site")
            caminho.write_text(json.dumps({"servicos": [
                {"nome": "x", "url": "ftp://exemplo.pt"}]}),
                encoding="utf-8")
            with self.assertRaises(ValueError):
                carregar_config(caminho)

    def test_estatisticas_e_relatorio(self):
        registos = [
            {"nome": "site", "ok": True, "latencia_ms": 100, "momento": "t1"},
            {"nome": "site", "ok": True, "latencia_ms": 300, "momento": "t2"},
            {"nome": "site", "ok": False, "latencia_ms": 900, "momento": "t3"},
        ]
        stats = estatisticas(registos)["site"]
        self.assertEqual(stats["disponibilidade_pct"], 66.67)
        self.assertEqual(stats["ultima_falha"], "t3")
        r = verificar(self.servico, transporte_fixo(200), dormir=SEM_ESPERA)
        self.assertIn("1/1 serviços operacionais", relatorio_markdown([r]))


if __name__ == "__main__":
    unittest.main()
