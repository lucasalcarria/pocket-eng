"""Testes das calculadoras.

Valores de referência conferidos manualmente. Cálculo sem teste não entra
no projeto — ver CLAUDE.md §6.
"""

import pytest

from app.engineering import (
    ErroDeEntrada,
    corrente_projeto,
    dimensionar_condutor,
    dimensionar_disjuntor,
    queda_de_tensao,
)


class TestCorrenteProjeto:
    def test_monofasico(self):
        # 5500 W / (220 V x 0,92) = 27,17 A
        assert corrente_projeto(5500, 220, 0.92, 1) == pytest.approx(27.17, abs=0.01)

    def test_trifasico(self):
        # 10000 / (1,732 x 380 x 0,92) = 16,52 A
        assert corrente_projeto(10000, 380, 0.92, 3) == pytest.approx(16.52, abs=0.05)

    def test_potencia_negativa(self):
        with pytest.raises(ErroDeEntrada):
            corrente_projeto(-100, 220)


class TestQuedaDeTensao:
    def test_monofasico(self):
        # 2 x (1/56) x 30 x 20 / 4 = 5,36 V -> 2,44% de 220 V
        r = queda_de_tensao(4.0, 20, 30, 220, fases=1)
        assert r["queda_v"] == pytest.approx(5.36, abs=0.05)
        assert r["queda_percent"] == pytest.approx(2.44, abs=0.05)

    def test_trifasico_menor_que_monofasico(self):
        mono = queda_de_tensao(4.0, 20, 30, 380, fases=1)
        tri = queda_de_tensao(4.0, 20, 30, 380, fases=3)
        assert tri["queda_v"] < mono["queda_v"]

    def test_secao_invalida(self):
        with pytest.raises(ErroDeEntrada):
            queda_de_tensao(0, 20, 30, 220)


class TestDisjuntor:
    def test_coordenacao(self):
        # Ib = 27,17 -> primeiro padronizado >= 27,17 e <= 36 é 32 A
        assert dimensionar_disjuntor(27.17, 36) == 32

    def test_sem_solucao(self):
        with pytest.raises(ErroDeEntrada):
            dimensionar_disjuntor(50, 21)


class TestDimensionarCondutor:
    def test_chuveiro_5500w(self):
        r = dimensionar_condutor(
            potencia_w=5500, tensao_v=220, comprimento_m=20, tipo_circuito="forca"
        )
        assert r.secao_mm2 == 6.0
        assert r.corrente_projeto_a == pytest.approx(27.17, abs=0.01)
        assert r.disjuntor_a == 32
        assert r.premissas

    def test_iluminacao_respeita_secao_minima(self):
        # Carga mínima: nenhum critério elétrico pediria 1,5 mm², mas a norma sim.
        r = dimensionar_condutor(
            potencia_w=100, tensao_v=127, comprimento_m=10, tipo_circuito="iluminacao"
        )
        assert r.secao_mm2 == 1.5
        assert "seção mínima" in r.criterio_determinante

    def test_tomadas_secao_minima_2_5(self):
        r = dimensionar_condutor(
            potencia_w=200, tensao_v=127, comprimento_m=5, tipo_circuito="tomadas"
        )
        assert r.secao_mm2 == 2.5

    def test_circuito_longo_puxado_por_queda_de_tensao(self):
        curto = dimensionar_condutor(3000, 220, 10, "forca")
        longo = dimensionar_condutor(3000, 220, 120, "forca")
        assert longo.secao_mm2 > curto.secao_mm2
        assert "queda de tensão" in longo.criterio_determinante
        assert longo.queda_tensao_percent <= 4.0

    def test_agrupamento_aumenta_secao(self):
        sozinho = dimensionar_condutor(5500, 220, 15, "forca", circuitos_agrupados=1)
        agrupado = dimensionar_condutor(5500, 220, 15, "forca", circuitos_agrupados=6)
        assert agrupado.secao_mm2 >= sozinho.secao_mm2
        assert agrupado.alertas

    def test_temperatura_alta_gera_alerta(self):
        r = dimensionar_condutor(5500, 220, 15, "forca", temperatura_ambiente_c=45)
        assert any("Temperatura" in a for a in r.alertas)

    def test_temperatura_interpolada(self):
        # 32 °C não está tabelado; deve interpolar sem erro
        r = dimensionar_condutor(5500, 220, 15, "forca", temperatura_ambiente_c=32)
        assert r.secao_mm2 > 0

    def test_temperatura_fora_da_faixa(self):
        with pytest.raises(ErroDeEntrada):
            dimensionar_condutor(5500, 220, 15, "forca", temperatura_ambiente_c=90)

    def test_metodo_nao_tabelado(self):
        with pytest.raises(ErroDeEntrada):
            dimensionar_condutor(5500, 220, 15, "forca", metodo_instalacao="D")

    def test_carga_acima_da_tabela(self):
        with pytest.raises(ErroDeEntrada):
            dimensionar_condutor(100000, 220, 10, "forca")

    def test_sempre_declara_premissas(self):
        r = dimensionar_condutor(5500, 220, 20)
        assert len(r.premissas) >= 5
        assert r.criterio_determinante


class TestFatorPotencia:
    """O modelo classifica a carga; o fator de potência sai de tabela.

    Antes, o FP era parâmetro livre da tool e variava entre execuções: a mesma
    pergunta rendia 4 mm² numa vez e 6 mm² noutra. Estes testes existem para
    isso não voltar.
    """

    def test_carga_resistiva_usa_fp_unitario(self):
        # Chuveiro de 5500 W em 220 V: 5500 / 220 = 25,00 A exatos.
        r = dimensionar_condutor(5500, 220, 20, tipo_carga="resistiva")

        assert r.corrente_projeto_a == pytest.approx(25.00, abs=0.01)
        assert r.secao_mm2 == 4.0
        assert r.disjuntor_a == 25

    def test_carga_indutiva_usa_fp_092(self):
        # Mesma potência com motor: 5500 / (220 x 0,92) = 27,17 A.
        r = dimensionar_condutor(5500, 220, 20, tipo_carga="indutiva")

        assert r.corrente_projeto_a == pytest.approx(27.17, abs=0.01)
        assert r.secao_mm2 == 6.0
        assert r.disjuntor_a == 32

    def test_padrao_e_indutivo_por_ser_conservador(self):
        """Sem classificação, assume o FP que produz a maior seção."""
        assert dimensionar_condutor(5500, 220, 20).secao_mm2 == (
            dimensionar_condutor(5500, 220, 20, tipo_carga="indutiva").secao_mm2
        )

    def test_premissa_declara_a_carga_assumida(self):
        # O usuário precisa poder auditar a premissa, não só o resultado.
        premissas = dimensionar_condutor(5500, 220, 20, tipo_carga="resistiva").premissas
        assert any("resistiva" in p and "1.0" in p for p in premissas)

    def test_carga_desconhecida_e_recusada(self):
        with pytest.raises(ErroDeEntrada, match="Tipo de carga"):
            dimensionar_condutor(5500, 220, 20, tipo_carga="capacitiva")

    def test_corrente_projeto_aceita_tipo_de_carga(self):
        assert corrente_projeto(
            5500, 220, tipo_carga="resistiva"
        ) == pytest.approx(25.00, abs=0.01)
        assert corrente_projeto(
            5500, 220, tipo_carga="indutiva"
        ) == pytest.approx(27.17, abs=0.01)


class TestMotorDeInducao:
    """Motor tem o fator derivado da potência, não declarado pelo modelo.

    Limiar em ~3 CV: abaixo dele o motor entrega pouca potência reativa —
    insuficiente para ser faturada como excedente numa unidade do Grupo B — e
    tratá-lo como unitário não altera o dimensionamento.
    """

    def test_motor_pequeno_usa_fp_unitario(self):
        # 1500 W (~2 CV): abaixo do limiar.
        r = dimensionar_condutor(1500, 220, 20, tipo_carga="motor")
        assert r.corrente_projeto_a == pytest.approx(1500 / 220, abs=0.01)

    def test_motor_grande_usa_fp_092(self):
        # 4000 W (~5 CV): acima do limiar.
        r = dimensionar_condutor(4000, 220, 20, tipo_carga="motor")
        assert r.corrente_projeto_a == pytest.approx(4000 / (220 * 0.92), abs=0.01)

    def test_limiar_exato_ainda_e_unitario(self):
        """2200 W está no limite: só ACIMA dele entra o 0,92."""
        no_limite = dimensionar_condutor(2200, 220, 20, tipo_carga="motor")
        acima = dimensionar_condutor(2201, 220, 20, tipo_carga="motor")

        assert no_limite.corrente_projeto_a == pytest.approx(2200 / 220, abs=0.01)
        assert acima.corrente_projeto_a == pytest.approx(
            2201 / (220 * 0.92), abs=0.01
        )

    def test_ar_condicionado_e_resistiva_e_nao_motor(self):
        """Decisão do projeto: ar-condicionado entra como carga unitária."""
        r = dimensionar_condutor(3500, 220, 20, tipo_carga="resistiva")
        assert r.corrente_projeto_a == pytest.approx(3500 / 220, abs=0.01)

    def test_transformador_e_sempre_092(self):
        """Diferente de motor, não depende da potência."""
        pequeno = dimensionar_condutor(1000, 220, 20, tipo_carga="indutiva")
        assert pequeno.corrente_projeto_a == pytest.approx(
            1000 / (220 * 0.92), abs=0.01
        )
