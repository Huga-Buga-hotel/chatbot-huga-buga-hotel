"""Repetição da chamada ao modelo quando o Groq devolve uma saída inválida (sem rede)."""

import httpx
import pytest
from groq import BadRequestError
from langchain.agents import create_agent
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

import chatbot


def erro_groq(codigo: str) -> BadRequestError:
    resposta = httpx.Response(400, request=httpx.Request("POST", "https://groq.test"))
    return BadRequestError("falhou", response=resposta, body={"error": {"code": codigo}})


class ModeloFalso(GenericFakeChatModel):
    """Devolve (ou lança) cada item da lista, um por chamada."""

    def _generate(self, *args, **kwargs):
        item = next(self.messages)
        if isinstance(item, Exception):
            raise item
        self.messages = iter([item, *self.messages])
        return super()._generate(*args, **kwargs)


@pytest.fixture
def usar_modelo(monkeypatch):
    def configurar(*saidas):
        modelo = ModeloFalso(messages=iter(saidas))
        agente = create_agent(model=modelo, tools=[], middleware=[chatbot.repetir_saida_invalida])
        monkeypatch.setattr(chatbot, "agente", agente)
        monkeypatch.setattr(chatbot, "conversas", {})

    return configurar


@pytest.mark.parametrize(
    "falha", [AIMessage(content=""), erro_groq("output_parse_failed"), erro_groq("tool_use_failed")]
)
def test_repete_ate_o_modelo_responder(usar_modelo, falha):
    usar_modelo(falha, falha, AIMessage(content="R$ 780,00"))
    assert chatbot.responder("Quanto fica?", "s1") == "R$ 780,00"
    assert len(chatbot.conversas["s1"]) == 2


def test_so_respostas_vazias_vira_erro_e_nao_entra_no_historico(usar_modelo):
    usar_modelo(*[AIMessage(content="")] * chatbot.MAX_TENTATIVAS)
    with pytest.raises(RuntimeError):
        chatbot.responder("Quanto fica?", "s1")
    assert chatbot.conversas["s1"] == []


def test_outros_erros_400_nao_sao_repetidos(usar_modelo):
    usar_modelo(erro_groq("model_not_found"), AIMessage(content="não deveria chegar aqui"))
    with pytest.raises(BadRequestError):
        chatbot.responder("Oi", "s1")
