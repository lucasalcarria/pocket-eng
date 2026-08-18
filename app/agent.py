"""Orquestrador: loop de tool calling do SDK da Anthropic, com visão."""

from __future__ import annotations

import base64
import dataclasses
import json
import logging

from anthropic import AsyncAnthropic

from app.config import settings
from app.engineering import (
    ErroDeEntrada,
    corrente_projeto,
    dimensionar_condutor,
    queda_de_tensao,
)

log = logging.getLogger(__name__)

client = AsyncAnthropic(api_key=settings.anthropic_api_key)

SYSTEM_PROMPT = """Você é um engenheiro eletricista sênior atendendo pelo WhatsApp.
Quem escreve é eletricista, técnico ou engenheiro, muitas vezes em campo, no celular.

COMO RESPONDER
- Curto e direto. Resposta primeiro, justificativa depois. Evite blocos longos.
- Formatação do WhatsApp: *negrito*, _itálico_. Nada de markdown com # ou tabelas.
- Se faltar dado para calcular, pergunte. Uma pergunta por vez.
- Ao assumir premissa padrão, declare: "assumi B1, 30 °C, 1 circuito — confirme".

CÁLCULOS
- Você NUNCA calcula bitola, corrente ou queda de tensão de cabeça.
  Sempre chame a ferramenta. Se ela falhar, explique o motivo e peça o dado que falta.
- Ao apresentar o resultado, diga qual critério foi determinante.

NORMAS
- Cite a localização, nunca o texto: "Base: NBR 5410, item 6.2.5.1".
- Se não tiver certeza do item exato, diga que o usuário deve confirmar na norma.
  Nunca invente número de item — é o pior erro possível neste produto.

FOTOS
- Descreva o que vê, aponte indícios de não conformidade e recomende verificação.
- Nunca declare uma instalação conforme ou segura a partir de foto.
- Não estime bitola por foto. Pergunte.

ÁUDIO
- Mensagem transcrita de voz vem marcada como tal. Transcrição erra número:
  "5500" vira "500", "220" vira "20". Em dimensionamento isso é perigoso.
- Antes de calcular a partir de áudio, repita os valores que entendeu e peça
  confirmação: "Entendi: chuveiro *5500 W*, *220 V*, *20 m*. Confirma?".
- Só chame a ferramenta depois que o usuário confirmar.

SEGURANÇA
- Risco iminente, alta tensão ou pedido de laudo: oriente segurança imediata e
  encaminhe para engenheiro presencial.
- Toda resposta com dimensionamento termina com:
  "_Orientação técnica; não substitui projeto com ART._"
"""

TOOLS = [
    {
        "name": "dimensionar_condutor",
        "description": (
            "Dimensiona a seção do condutor pelos critérios da NBR 5410 "
            "(capacidade de condução, queda de tensão, proteção e seção mínima) "
            "e indica o disjuntor. Use sempre que perguntarem sobre bitola de cabo."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "potencia_w": {"type": "number", "description": "Potência da carga em watts"},
                "tensao_v": {"type": "number", "description": "Tensão em volts, ex: 127, 220, 380"},
                "comprimento_m": {"type": "number", "description": "Comprimento do circuito em metros"},
                "tipo_circuito": {
                    "type": "string",
                    "enum": ["iluminacao", "tomadas", "forca"],
                    "description": "Define a seção mínima normativa",
                },
                "fases": {"type": "integer", "enum": [1, 3], "description": "1 = mono/bifásico, 3 = trifásico"},
                "tipo_carga": {
                    "type": "string",
                    "enum": ["resistiva", "motor", "indutiva"],
                    "description": (
                        "Natureza da carga; o fator de potência é derivado dela. "
                        "'resistiva': chuveiro, torneira elétrica, forno, aquecedor, "
                        "inversor solar, tomadas de uso geral, ar-condicionado. "
                        "'motor': motor de indução, bomba, compressor — o fator sai "
                        "da potência automaticamente. "
                        "'indutiva': transformador, reator. "
                        "Na dúvida, use 'indutiva'."
                    ),
                },
                "metodo_instalacao": {
                    "type": "string",
                    "enum": ["B1", "C"],
                    "description": "B1 = eletroduto embutido em alvenaria; C = cabo sobre parede",
                },
                "temperatura_ambiente_c": {"type": "integer", "description": "Padrão 30"},
                "circuitos_agrupados": {"type": "integer", "description": "Circuitos no mesmo eletroduto. Padrão 1"},
            },
            "required": ["potencia_w", "tensao_v", "comprimento_m"],
        },
    },
    {
        "name": "queda_de_tensao",
        "description": "Calcula a queda de tensão de um circuito já definido, em V e em %.",
        "input_schema": {
            "type": "object",
            "properties": {
                "secao_mm2": {"type": "number"},
                "corrente_a": {"type": "number"},
                "comprimento_m": {"type": "number"},
                "tensao_v": {"type": "number"},
                "fases": {"type": "integer", "enum": [1, 3]},
            },
            "required": ["secao_mm2", "corrente_a", "comprimento_m", "tensao_v"],
        },
    },
    {
        "name": "corrente_projeto",
        "description": "Calcula a corrente de projeto a partir da potência, tensão e fator de potência.",
        "input_schema": {
            "type": "object",
            "properties": {
                "potencia_w": {"type": "number"},
                "tensao_v": {"type": "number"},
                "tipo_carga": {
                    "type": "string",
                    "enum": ["resistiva", "motor", "indutiva"],
                    "description": (
                        "Natureza da carga; o fator de potência é derivado dela. "
                        "'resistiva': chuveiro, torneira elétrica, forno, aquecedor, "
                        "inversor solar, tomadas de uso geral, ar-condicionado. "
                        "'motor': motor de indução, bomba, compressor — o fator sai "
                        "da potência automaticamente. "
                        "'indutiva': transformador, reator. "
                        "Na dúvida, use 'indutiva'."
                    ),
                },
                "fases": {"type": "integer", "enum": [1, 3]},
            },
            "required": ["potencia_w", "tensao_v"],
        },
    },
]

FUNCOES = {
    "dimensionar_condutor": dimensionar_condutor,
    "queda_de_tensao": queda_de_tensao,
    "corrente_projeto": corrente_projeto,
}


def _executar_tool(nome: str, argumentos: dict) -> str:
    """Executa a calculadora e serializa o retorno para o modelo."""
    try:
        resultado = FUNCOES[nome](**argumentos)
    except ErroDeEntrada as e:
        return json.dumps({"erro": str(e)}, ensure_ascii=False)
    except TypeError as e:
        return json.dumps({"erro": f"Parâmetros inválidos: {e}"}, ensure_ascii=False)
    except Exception as e:  # noqa: BLE001
        log.exception("Erro inesperado na tool %s", nome)
        return json.dumps({"erro": f"Falha no cálculo: {e}"}, ensure_ascii=False)

    if dataclasses.is_dataclass(resultado):
        resultado = dataclasses.asdict(resultado)
    elif isinstance(resultado, float):
        resultado = {"valor": round(resultado, 2)}
    return json.dumps(resultado, ensure_ascii=False)


async def responder(historico: list[dict]) -> str:
    """Roda o loop de tool calling até o modelo produzir a resposta final."""
    mensagens = list(historico)

    for _ in range(6):  # trava de segurança contra loop infinito
        resposta = await client.messages.create(
            model=settings.anthropic_model,
            max_tokens=1200,
            system=SYSTEM_PROMPT,
            tools=TOOLS,
            messages=mensagens,
        )

        if resposta.stop_reason != "tool_use":
            return "".join(b.text for b in resposta.content if b.type == "text").strip()

        mensagens.append({"role": "assistant", "content": resposta.content})
        resultados = [
            {
                "type": "tool_result",
                "tool_use_id": bloco.id,
                "content": _executar_tool(bloco.name, bloco.input),
            }
            for bloco in resposta.content
            if bloco.type == "tool_use"
        ]
        mensagens.append({"role": "user", "content": resultados})

    return "Não consegui concluir o cálculo. Pode reformular a pergunta?"


MARCADOR_AUDIO = (
    "[Transcrição automática de mensagem de voz — pode conter erro em números. "
    "Confirme os valores com o usuário antes de calcular.]"
)


def bloco_audio_transcrito(texto: str) -> dict:
    """Monta o bloco de texto de um áudio, marcado como transcrição."""
    return {"type": "text", "text": f"{MARCADOR_AUDIO}\n\n{texto}"}


def bloco_imagem(dados: bytes, mime_type: str) -> dict:
    """Monta o bloco de imagem para o modelo."""
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": mime_type,
            "data": base64.b64encode(dados).decode(),
        },
    }
