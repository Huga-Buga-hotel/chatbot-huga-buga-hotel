"""API REST do chatbot. Só o backend Java a chama (o site e o app falam com o backend, em /api/v1/chat)."""

import logging
import os
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from pydantic import BaseModel, Field

import rag
from chatbot import limpar_conversa, responder, transcrever

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("bugao")


@asynccontextmanager
async def ciclo_de_vida(app: FastAPI):
    # Carrega o modelo de embeddings e monta o banco vetorial ao subir a API,
    # para a primeira pergunta não ficar lenta.
    rag.banco_vetorial()
    yield


app = FastAPI(title="Chatbot Huga Buga Hotel", lifespan=ciclo_de_vida)


def conferir_token(x_chatbot_token: Annotated[str | None, Header()] = None) -> None:
    """Só o backend Java conversa com esta API: ele manda o segredo CHATBOT_TOKEN no header X-Chatbot-Token.

    Sem CHATBOT_TOKEN definido (desenvolvimento local), a API fica aberta.
    """
    esperado = os.getenv("CHATBOT_TOKEN", "")
    if esperado and not secrets.compare_digest((x_chatbot_token or "").encode(), esperado.encode()):
        raise HTTPException(status_code=401, detail="Token do chatbot inválido.")


protegido = [Depends(conferir_token)]

# Sem CORS de propósito: nenhum navegador chama esta API direto (o /docs é servido na mesma origem).

# Limites do Whisper no Groq (plano gratuito: até 25 MB por arquivo)
FORMATOS_AUDIO = {".flac", ".mp3", ".mp4", ".mpeg", ".mpga", ".m4a", ".ogg", ".wav", ".webm"}
TAMANHO_MAX_AUDIO = 25 * 1024 * 1024


class PerguntaChat(BaseModel):
    mensagem: str = Field(min_length=1, max_length=1000)
    id_sessao: str = "padrao"


class RespostaChat(BaseModel):
    resposta: str


class RespostaChatAudio(BaseModel):
    transcricao: str
    resposta: str


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/chat", response_model=RespostaChat, dependencies=protegido)
def chat(pergunta: PerguntaChat):
    try:
        return RespostaChat(resposta=responder(pergunta.mensagem, pergunta.id_sessao))
    except Exception as erro:
        log.exception("Erro ao chamar o Groq (sessão %s)", pergunta.id_sessao)
        raise HTTPException(status_code=502, detail="Não foi possível obter resposta do chatbot.") from erro


@app.post("/chat/audio", response_model=RespostaChatAudio, dependencies=protegido)
def chat_audio(
    audio: Annotated[UploadFile, File(description="Mensagem de voz (m4a, mp3, ogg, wav, webm...)")],
    id_sessao: Annotated[str, Form()] = "padrao",
    idioma: Annotated[str | None, Form(description="Opcional: idioma ISO-639-1 (pt, en, es)")] = None,
):
    nome = audio.filename or "audio.m4a"
    if Path(nome).suffix.lower() not in FORMATOS_AUDIO:
        raise HTTPException(status_code=415, detail=f"Formato de áudio não suportado: {nome}")

    conteudo = audio.file.read(TAMANHO_MAX_AUDIO + 1)
    if not conteudo:
        raise HTTPException(status_code=400, detail="Arquivo de áudio vazio.")
    if len(conteudo) > TAMANHO_MAX_AUDIO:
        raise HTTPException(status_code=413, detail="Áudio maior que 25 MB.")

    try:
        texto = transcrever(conteudo, nome, idioma)
    except Exception as erro:
        log.exception("Erro ao transcrever o áudio (sessão %s)", id_sessao)
        raise HTTPException(status_code=502, detail="Não foi possível transcrever o áudio.") from erro

    # O Whisper às vezes devolve só pontuação ("." / "...") para áudio sem fala
    if not any(c.isalnum() for c in texto):
        raise HTTPException(status_code=422, detail="Não foi possível entender o áudio.")

    try:
        return RespostaChatAudio(transcricao=texto, resposta=responder(texto, id_sessao))
    except Exception as erro:
        log.exception("Erro ao chamar o Groq (sessão %s)", id_sessao)
        raise HTTPException(status_code=502, detail="Não foi possível obter resposta do chatbot.") from erro


@app.delete("/chat/{id_sessao}", dependencies=protegido)
def encerrar_conversa(id_sessao: str):
    limpar_conversa(id_sessao)
    return {"status": "conversa encerrada"}
