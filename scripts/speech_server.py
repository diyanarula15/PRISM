#!/usr/bin/env python3
"""Optional standalone local faster-whisper + offline Kokoro British TTS server.

Run with any Python 3.11/3.12 env that has `faster-whisper`, `kokoro-onnx`, `av`, `numpy`, `fastapi`, `uvicorn`:
    python scripts/speech_server.py --port 8765
Then start the main backend with:
    SPEECH_UPSTREAM_URL=http://127.0.0.1:8765 ./start.sh
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))

from fastapi import FastAPI
import uvicorn

from app.routes.speech import router as speech_router
from app.services.speech import get_speech_status, synthesize_speech_bytes

os.environ.pop('SPEECH_UPSTREAM_URL', None)
os.environ['SPEECH_SIDECAR_SELF'] = '1'

speech_app = FastAPI(title='Wanderline & PRISM Local Speech Server', docs_url=None, redoc_url=None)
speech_app.include_router(speech_router, prefix='/api')

_COUNTRIES = ('Japan', 'United Arab Emirates', 'Thailand', 'Singapore', 'Malaysia', 'Indonesia', 'Vietnam')
_CITIES = ('Bengaluru', 'Delhi', 'Mumbai', 'Chennai')

_CORE_PHRASES = (
    "Hello, tell me where you're dreaming of going, and I'll arrange the details for you.",
    "Lovely, I've updated those details for you.",
    "Done, I've cleared that for you.",
    "All cleared, a fresh canvas. Tell me about the trip you have in mind whenever you're ready.",
    "Please, could you tell me which city you're planning to leave from?",
    "I'll open the flexible date prices next. Please, could you tell me which city you're planning to leave from?",
    "Do you have a first day in mind, or would you like me to show you the flexible date prices so you can pick the best fare?",
    "Where are you dreaming of flying off to?",
    "How many nights were you hoping to stay?",
    "Who will be joining you: how many adults, and any children?",
    "And what total budget in rupees would you like me to stay comfortably within?",
    "When would you like to arrive, or are you flexible with your dates?",
    "Everything is beautifully in place. Whenever you're ready, tap Find Holidays and I'll arrange the best options.",
    *(f"Lovely, I've noted your trip to {c}." for c in _COUNTRIES),
    *(f"Lovely, leaving from {city}." for city in _CITIES),
    *(f"Opening the flexible date prices for {c} right now so you can pick the best fare." for c in _COUNTRIES),
    *(f"Lovely, {city} noted." for city in _CITIES),
)


def _warm_phrase_cache_background() -> None:
    """Populate ~/.cache/kokoro-onnx/phrase_cache in the background so startup is instant
    and every common British concierge sentence plays in <15ms offline."""
    for preset in ('velvet_british', 'bf_isabella', 'bf_lily'):
        try:
            _, _, meta = synthesize_speech_bytes('Hello, Clara here.', voice=preset, background=True)
            if not meta.get('cached'):
                time.sleep(0.15)
        except Exception:
            pass
    for phrase in _CORE_PHRASES:
        try:
            _, _, meta = synthesize_speech_bytes(phrase, voice='velvet_british', background=True)
            if not meta.get('cached'):
                time.sleep(0.15)
        except Exception:
            pass
    print(f'Concierge offline phrase cache ready ({len(_CORE_PHRASES) + 3} phrases).', flush=True)


@speech_app.get('/')
def root():
    return {'service': 'wanderline-speech', **get_speech_status()}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Run local faster-whisper speech server.')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8765)
    args = parser.parse_args()
    print('Loading local faster-whisper STT & British neural TTS...', flush=True)
    status = get_speech_status()
    print(f'Speech status: {status}', flush=True)
    if status.get('tts', {}).get('available'):
        threading.Thread(target=_warm_phrase_cache_background, daemon=True).start()
    uvicorn.run(speech_app, host=args.host, port=args.port, log_level='warning')
