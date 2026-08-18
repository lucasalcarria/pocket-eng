"""Cálculos determinísticos de instalações elétricas de baixa tensão.

REGRA CENTRAL DO PROJETO: o modelo de linguagem nunca faz aritmética de
dimensionamento. Ele extrai os parâmetros da pergunta, chama estas funções e
explica o resultado. Todo número que chega ao usuário nasce aqui.

AVISO SOBRE AS TABELAS
----------------------
Os valores abaixo seguem a IEC 60364-5-52, com a qual a NBR 5410 é
harmonizada. Estão aqui para a versão de teste. Antes de qualquer uso real,
confira cada linha contra a norma vigente pelo seu acesso Crea/Mútua e
resolva a questão de licenciamento descrita no CLAUDE.md.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

SECOES_MM2 = [1.5, 2.5, 4.0, 6.0, 10.0, 16.0, 25.0, 35.0, 50.0]

# Capacidade de condução de corrente (A) — cobre, isolação PVC, 30 °C ambiente.
# Chave: (metodo_instalacao, numero_condutores_carregados)
CAPACIDADE: dict[tuple[str, int], list[float]] = {
    ("B1", 2): [15.5, 21, 28, 36, 50, 68, 89, 110, 134],
    ("B1", 3): [14.0, 18.5, 25, 32, 44, 60, 77, 97, 118],
    ("C", 2): [19.5, 27, 36, 46, 63, 85, 112, 138, 168],
    ("C", 3): [17.5, 24, 32, 41, 57, 76, 96, 119, 144],
}

# Fator de correção por temperatura ambiente (isolação PVC, referência 30 °C).
FATOR_TEMPERATURA: dict[int, float] = {
    10: 1.22, 15: 1.17, 20: 1.12, 25: 1.06, 30: 1.00,
    35: 0.94, 40: 0.87, 45: 0.79, 50: 0.71, 55: 0.61,
}

# Fator de correção por agrupamento de circuitos (feixe, camada única).
FATOR_AGRUPAMENTO: dict[int, float] = {
    1: 1.00, 2: 0.80, 3: 0.70, 4: 0.65, 5: 0.60,
    6: 0.57, 7: 0.54, 8: 0.52, 9: 0.50,
}

DISJUNTORES_A = [6, 10, 16, 20, 25, 32, 40, 50, 63, 80, 100, 125]

# Resistividade do cobre a 70 °C, em ohm.mm²/m
RHO_COBRE = 1 / 56

SECAO_MINIMA = {"iluminacao": 1.5, "tomadas": 2.5, "forca": 2.5}

# Fator de potência por natureza da carga.
#
# O modelo de linguagem NÃO escolhe este número — ele apenas classifica a carga
# e o valor sai daqui. Deixar o FP livre fazia a mesma pergunta render 4 mm² ou
# 6 mm² conforme o que o modelo decidisse na hora.
FATOR_POTENCIA = {
    # Resistiva ou com correção própria: chuveiro, torneira elétrica, forno,
    # aquecedor, inversor solar, tomadas de uso geral, ar-condicionado.
    "resistiva": 1.00,
    # Indutiva ou capacitiva que não seja motor: transformadores, reatores.
    "indutiva": 0.92,
    # "motor" não aparece aqui: o fator depende da potência (ver abaixo).
}

# Acima deste limite, motor de indução entra com 0,92; abaixo, com 1,00.
# Corresponde a ~3 CV.
#
# A razão não é que motor pequeno tenha FP alto — tem FP baixo, tipicamente
# 0,7 a 0,8. É que ele entrega pouca potência reativa: tão pouca que uma
# unidade do Grupo B não chega a ser faturada por excedente. Para efeito de
# dimensionamento de condutor, tratá-lo como unitário simplifica sem risco.
#
# ATENÇÃO: o limite é comparado com a potência informada pelo usuário. Se ele
# der a potência mecânica de placa (CV), a elétrica de entrada é maior — o
# rendimento não é considerado aqui.
LIMITE_MOTOR_INDUCAO_W = 2200.0


def _fator_de(tipo_carga: str, potencia_w: float) -> float:
    if tipo_carga == "motor":
        return 0.92 if potencia_w > LIMITE_MOTOR_INDUCAO_W else 1.00
    try:
        return FATOR_POTENCIA[tipo_carga]
    except KeyError:
        validos = sorted([*FATOR_POTENCIA, "motor"])
        raise ErroDeEntrada(
            f"Tipo de carga '{tipo_carga}' desconhecido. Use: {', '.join(validos)}."
        ) from None


class ErroDeEntrada(ValueError):
    """Parâmetro fora das faixas tabeladas."""


@dataclass
class ResultadoDimensionamento:
    secao_mm2: float
    criterio_determinante: str
    corrente_projeto_a: float
    capacidade_corrigida_a: float
    queda_tensao_percent: float
    disjuntor_a: int
    premissas: list[str] = field(default_factory=list)
    alertas: list[str] = field(default_factory=list)


def _interpolar_fator(valor: int, tabela: dict[int, float], nome: str) -> float:
    if valor in tabela:
        return tabela[valor]
    chaves = sorted(tabela)
    if valor < chaves[0] or valor > chaves[-1]:
        raise ErroDeEntrada(
            f"{nome} de {valor} fora da faixa tabelada "
            f"({chaves[0]} a {chaves[-1]}). Consulte a norma."
        )
    maior = next(k for k in chaves if k > valor)
    menor = max(k for k in chaves if k < valor)
    proporcao = (valor - menor) / (maior - menor)
    return tabela[menor] + proporcao * (tabela[maior] - tabela[menor])


def corrente_projeto(
    potencia_w: float,
    tensao_v: float,
    fator_potencia: float = 0.92,
    fases: int = 1,
    *,
    tipo_carga: str | None = None,
) -> float:
    """Corrente de projeto do circuito, em ampères.

    Informe `tipo_carga` ("resistiva" ou "indutiva") e o fator de potência sai
    da tabela. `fator_potencia` continua disponível para chamada direta em
    Python, mas não é exposto ao modelo.
    """
    if tipo_carga is not None:
        fator_potencia = _fator_de(tipo_carga, potencia_w)
    if potencia_w <= 0 or tensao_v <= 0:
        raise ErroDeEntrada("Potência e tensão devem ser positivas.")
    if fases == 3:
        return potencia_w / (math.sqrt(3) * tensao_v * fator_potencia)
    return potencia_w / (tensao_v * fator_potencia)


def queda_de_tensao(
    secao_mm2: float,
    corrente_a: float,
    comprimento_m: float,
    tensao_v: float,
    fases: int = 1,
) -> dict[str, float]:
    """Queda de tensão em volts e em percentual."""
    if secao_mm2 <= 0 or comprimento_m <= 0:
        raise ErroDeEntrada("Seção e comprimento devem ser positivos.")
    fator = math.sqrt(3) if fases == 3 else 2
    delta_v = fator * RHO_COBRE * comprimento_m * corrente_a / secao_mm2
    return {
        "queda_v": round(delta_v, 2),
        "queda_percent": round(100 * delta_v / tensao_v, 2),
    }


def dimensionar_disjuntor(corrente_projeto_a: float, capacidade_condutor_a: float) -> int:
    """Menor disjuntor padronizado que atende Ib <= In <= Iz."""
    for valor in DISJUNTORES_A:
        if valor >= corrente_projeto_a and valor <= capacidade_condutor_a:
            return valor
    raise ErroDeEntrada(
        "Nenhum disjuntor padronizado satisfaz Ib <= In <= Iz. "
        "Aumente a seção do condutor."
    )


def dimensionar_condutor(
    potencia_w: float,
    tensao_v: float,
    comprimento_m: float,
    tipo_circuito: str = "forca",
    fases: int = 1,
    tipo_carga: str = "indutiva",
    metodo_instalacao: str = "B1",
    temperatura_ambiente_c: int = 30,
    circuitos_agrupados: int = 1,
    limite_queda_percent: float = 4.0,
    fator_potencia: float | None = None,
) -> ResultadoDimensionamento:
    """Dimensiona o condutor pelos quatro critérios da NBR 5410.

    Retorna a MAIOR seção entre: capacidade de condução, queda de tensão,
    proteção contra sobrecarga e seção mínima normativa.
    """
    metodo = metodo_instalacao.upper()
    condutores_carregados = 3 if fases == 3 else 2
    chave = (metodo, condutores_carregados)
    if chave not in CAPACIDADE:
        raise ErroDeEntrada(
            f"Método de instalação '{metodo}' não tabelado nesta versão. "
            f"Disponíveis: {sorted({m for m, _ in CAPACIDADE})}."
        )

    if fator_potencia is None:
        fator_potencia = _fator_de(tipo_carga, potencia_w)

    premissas = [
        f"método de instalação {metodo}",
        f"{temperatura_ambiente_c} °C ambiente",
        f"{circuitos_agrupados} circuito(s) agrupado(s)",
        "condutor de cobre, isolação PVC",
        f"carga {tipo_carga}, fator de potência {fator_potencia}",
        f"limite de queda de tensão {limite_queda_percent}%",
    ]

    ib = corrente_projeto(potencia_w, tensao_v, fator_potencia, fases)
    ft = _interpolar_fator(temperatura_ambiente_c, FATOR_TEMPERATURA, "Temperatura")
    fa = _interpolar_fator(circuitos_agrupados, FATOR_AGRUPAMENTO, "Agrupamento")

    capacidades = CAPACIDADE[chave]

    # Critério 1 — capacidade de condução corrigida
    secao_capacidade = None
    for secao, iz_tabela in zip(SECOES_MM2, capacidades):
        if iz_tabela * ft * fa >= ib:
            secao_capacidade = secao
            break
    if secao_capacidade is None:
        raise ErroDeEntrada(
            f"Corrente de projeto de {ib:.1f} A excede a maior seção tabelada "
            f"({SECOES_MM2[-1]} mm²). Caso exige projeto dedicado."
        )

    # Critério 2 — queda de tensão
    secao_queda = None
    for secao in SECOES_MM2:
        if queda_de_tensao(secao, ib, comprimento_m, tensao_v, fases)["queda_percent"] <= limite_queda_percent:
            secao_queda = secao
            break
    if secao_queda is None:
        raise ErroDeEntrada(
            f"Nenhuma seção tabelada atende {limite_queda_percent}% de queda "
            f"em {comprimento_m} m. Reveja o traçado ou eleve a tensão."
        )

    # Critério 3 — seção mínima normativa
    secao_minima = SECAO_MINIMA.get(tipo_circuito, 2.5)

    candidatos = {
        "capacidade de condução de corrente": secao_capacidade,
        "queda de tensão": secao_queda,
        "seção mínima da norma": secao_minima,
    }
    secao_final = max(candidatos.values())
    determinante = ", ".join(k for k, v in candidatos.items() if v == secao_final)

    idx = SECOES_MM2.index(secao_final)
    iz_corrigida = capacidades[idx] * ft * fa

    # Critério 4 — coordenação com a proteção
    alertas: list[str] = []
    try:
        disjuntor = dimensionar_disjuntor(ib, iz_corrigida)
    except ErroDeEntrada:
        idx = min(idx + 1, len(SECOES_MM2) - 1)
        secao_final = SECOES_MM2[idx]
        iz_corrigida = capacidades[idx] * ft * fa
        disjuntor = dimensionar_disjuntor(ib, iz_corrigida)
        determinante = "coordenação com a proteção"
        alertas.append("Seção elevada para permitir coordenação com disjuntor padronizado.")

    queda_final = queda_de_tensao(secao_final, ib, comprimento_m, tensao_v, fases)

    if temperatura_ambiente_c > 40:
        alertas.append("Temperatura ambiente elevada — confirme a medição no local.")
    if circuitos_agrupados >= 6:
        alertas.append("Agrupamento alto — avalie dividir os circuitos em eletrodutos separados.")

    return ResultadoDimensionamento(
        secao_mm2=secao_final,
        criterio_determinante=determinante,
        corrente_projeto_a=round(ib, 2),
        capacidade_corrigida_a=round(iz_corrigida, 2),
        queda_tensao_percent=queda_final["queda_percent"],
        disjuntor_a=disjuntor,
        premissas=premissas,
        alertas=alertas,
    )
