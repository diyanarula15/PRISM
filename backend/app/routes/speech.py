"""Bounded, same-origin, RAM-only speech-to-text endpoints (/api/speech/*)."""
from __future__ import annotations

import asyncio
import os
from urllib.parse import urlsplit

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictStr, ValidationError

from app.services.speech import (
    MAX_BYTES,
    MAX_TTS_CHARS,
    PROMPTS_BY_CONTEXT,
    get_speech_status,
    synthesize_speech_bytes,
    transcribe_audio_bytes,
)

router = APIRouter()


@router.get('/speech/status')
def speech_status():
    return get_speech_status()


@router.post('/speech/transcribe')
async def speech_transcribe(request: Request):
    origin = request.headers.get('origin')
    if origin:
        origin_host = urlsplit(origin).netloc.lower()
        req_host = (request.headers.get('host') or '').lower()
        allowed = {h.strip().lower() for h in os.environ.get('SPEECH_ALLOWED_ORIGINS', '').split(',') if h.strip()}
        # Allow local dev proxy origins (Vite 5173 -> FastAPI 8000)
        local_dev = origin_host.startswith(('localhost:', '127.0.0.1:')) and req_host.startswith(('localhost:', '127.0.0.1:'))
        if origin_host != req_host and origin_host not in allowed and not local_dev:
            raise HTTPException(status_code=403, detail='origin-not-allowed')

    content_type = request.headers.get('content-type', '').split(';', 1)[0].strip().lower()
    if not content_type.startswith('audio/'):
        raise HTTPException(status_code=415, detail='audio-required')

    raw_context = (request.headers.get('x-speech-context') or '').strip()
    speech_context = raw_context if raw_context in PROMPTS_BY_CONTEXT else 'wanderline'
    language = (request.headers.get('x-speech-language') or '').strip() or None

    chunks = bytearray()
    try:
        async for chunk in request.stream():
            if len(chunks) + len(chunk) > MAX_BYTES:
                raise HTTPException(status_code=413, detail='audio-too-large')
            chunks.extend(chunk)
        if not chunks:
            raise HTTPException(status_code=400, detail='empty-audio')
        payload = bytes(chunks)
        chunks.clear()
        return await asyncio.to_thread(
            transcribe_audio_bytes,
            payload,
            content_type=content_type,
            context=speech_context,
            language=language,
        )
    except HTTPException:
        raise
    except RuntimeError as err:
        code = str(err)
        if code == 'recognizer-busy':
            raise HTTPException(status_code=429, detail='recognizer-busy') from None
        raise HTTPException(status_code=503, detail='model-not-ready') from None
    except ValueError as err:
        code = str(err)
        if code in ('audio-too-long', 'audio-too-large'):
            raise HTTPException(status_code=413, detail=code) from None
        raise HTTPException(status_code=400, detail=code or 'invalid-audio') from None
    except Exception:
        raise HTTPException(status_code=422, detail='transcription-failed') from None
    finally:
        chunks.clear()


class SpeakRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    text: StrictStr = Field(min_length=1, max_length=MAX_TTS_CHARS)
    voice: StrictStr = Field(default='velvet_british', max_length=40)
    speed: float = Field(default=0.93, ge=0.75, le=1.25)


def _check_origin(request: Request) -> None:
    origin = request.headers.get('origin')
    if origin:
        origin_host = urlsplit(origin).netloc.lower()
        req_host = (request.headers.get('host') or '').lower()
        allowed = {h.strip().lower() for h in os.environ.get('SPEECH_ALLOWED_ORIGINS', '').split(',') if h.strip()}
        local_dev = origin_host.startswith(('localhost:', '127.0.0.1:')) and req_host.startswith(('localhost:', '127.0.0.1:'))
        if origin_host != req_host and origin_host not in allowed and not local_dev:
            raise HTTPException(status_code=403, detail='origin-not-allowed')


@router.post('/speech/speak')
async def speech_speak(request: Request, body=Body(None)):
    _check_origin(request)
    try:
        req = SpeakRequest.model_validate(body)
        if not req.text.strip():
            raise ValueError('empty-text')
    except (ValidationError, ValueError):
        raise HTTPException(status_code=422, detail='invalid-tts-request') from None
    try:
        audio_bytes, mime, meta = await asyncio.to_thread(
            synthesize_speech_bytes,
            req.text,
            voice=req.voice,
            speed=req.speed,
        )
    except RuntimeError:
        raise HTTPException(status_code=503, detail='tts-not-ready') from None
    except ValueError as err:
        raise HTTPException(status_code=400, detail=str(err) or 'tts-failed') from None
    except Exception:
        raise HTTPException(status_code=503, detail='tts-failed') from None
    return Response(
        content=audio_bytes,
        media_type=mime,
        headers={
            'Cache-Control': 'no-store',
            'X-TTS-Provider': str(meta.get('provider', 'kokoro-onnx')),
            'X-TTS-Voice': str(meta.get('voice', req.voice)),
            'X-TTS-Elapsed-Ms': str(meta.get('elapsedMs', 0)),
        },
    )
