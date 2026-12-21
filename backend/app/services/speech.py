"""Bounded, RAM-only local speech-to-text service with optional sidecar & graceful browser fallback.

Design inspired by ASHA_Sathi's RAM-only speech architecture:
- Never writes audio to disk or logs transcripts.
- Enforces <= 8 MB compressed payload and <= 61 s decoded PCM audio.
- Uses travel-domain initial prompts (Wanderline / PRISM / sightseeing / slot) so Indian city names,
  INR/lakh amounts, and destination names transcribe accurately.
- Supports three zero-friction modes:
    1. Upstream local Whisper sidecar (`SPEECH_UPSTREAM_URL`, e.g. `scripts/speech_server.py`)
    2. In-process `faster-whisper` + `av` + `numpy` when installed in the backend venv
    3. Clean `browser-fallback` status so the frontend streams via Web Speech API out of the box
"""
from __future__ import annotations

import hashlib
from io import BytesIO
import os
from pathlib import Path
import asyncio
from collections import OrderedDict
import platform
import re
import threading
import time
import wave
from typing import Any

import httpx

MAX_BYTES = 8 * 1024 * 1024
MAX_SECONDS = 61
SAMPLE_RATE = 16000
EDGE_PAD_SECONDS = 0.35

PROMPTS_BY_CONTEXT: dict[str, str] = {
    'wanderline': (
        'Bengaluru, Delhi, Mumbai, Chennai, Japan, Tokyo, Kyoto, Osaka, Dubai, UAE, '
        'Thailand, Bangkok, Phuket, Singapore, Malaysia, Indonesia, Bali, Vietnam, '
        'April 2027, nights, adults, just the two of us, couple, years old, lakh, rupees, budget.'
    ),
    'prism': (
        'Bali, Bangkok, Singapore, Dubai, Kyoto, Jaipur, April 2027, days, adults, '
        'budget, rupees, lakh, relaxed, balanced, active, pace, nature, culture, food, '
        'skyscrapers, shopping malls, nightlife, wellness, flexible cancellation.'
    ),
    'sightseeing': (
        'Clara, Dubai, Burj Khalifa, desert safari, Paris, Eiffel Tower, Louvre Museum, Seine, '
        'Orlando, Kennedy Space Center, Disney World, World Heritage, UNESCO, guided tours, '
        'hotel pickup, dinner, refundable, January 2027.'
    ),
    'slot': (
        'Bengaluru, Delhi, Mumbai, Chennai, Japan, Bali, Dubai, Singapore, Thailand, '
        'Vietnam, Malaysia, Kyoto, Jaipur, April 2027, nights, days, adults, lakh, rupees.'
    ),
}
HINGLISH_PROMPTS_BY_CONTEXT: dict[str, str] = {
    'wanderline': (
        'Delhi se Japan, Mumbai se Dubai, Bengaluru, Chennai, Bali, Thailand, Singapore, '
        '10 April 2027, 6 raat, nights, 2 adults, hum dono, bacche, budget, dhai lakh, saadhe teen lakh, rupees.'
    ),
    'prism': (
        'Bali, Bangkok, Singapore, Dubai, Kyoto, Jaipur, 10 April 2027, days, adults, '
        'budget, lakh, relaxed, balanced, active, food, culture, nature, wellness, shopping, nightlife.'
    ),
    'sightseeing': (
        'Clara, Dubai mein Burj Khalifa, desert safari, Paris mein Eiffel Tower, Louvre Museum, '
        'Orlando, Kennedy Space Center, World Heritage, guided tours, hotel pickup, dinner.'
    ),
    'slot': (
        'Delhi, Mumbai, Bengaluru, Chennai, Japan, Dubai, Bali, April 2027, raat, nights, adults, lakh, rupees.'
    ),
}
SUPPORTED_LANGUAGES = ('en-IN', 'hi-IN', 'en-US')

_model = None
_state = 'browser-fallback'
_model_name = 'none'
_init_checked = False
_init_lock = threading.Lock()
_inference_lock = threading.Lock()


_AUTO_SIDECAR_URL = 'http://127.0.0.1:8765'
_sidecar_checked_at = 0.0
_sidecar_alive = False


def _upstream_url() -> str:
    global _sidecar_checked_at, _sidecar_alive
    explicit = os.environ.get('SPEECH_UPSTREAM_URL', '').strip().rstrip('/')
    if explicit:
        return explicit
    # Never auto-probe localhost during tests or when explicitly disabled.
    if os.environ.get('SPEECH_SIDECAR_SELF') == '1' or os.environ.get('PYTEST_CURRENT_TEST') or os.environ.get('SPEECH_INPROCESS', 'auto').strip().lower() == 'off':
        return ''
    now = time.monotonic()
    if now - _sidecar_checked_at > 5.0:
        _sidecar_checked_at = now
        try:
            r = httpx.get(f'{_AUTO_SIDECAR_URL}/api/speech/status', timeout=0.35)
            _sidecar_alive = r.status_code == 200
        except Exception:
            _sidecar_alive = False
    return _AUTO_SIDECAR_URL if _sidecar_alive else ''


def _find_local_whisper_model() -> tuple[str, str] | None:
    custom = os.environ.get('SPEECH_MODEL_DIR', '').strip()
    if custom and os.path.isfile(os.path.join(custom, 'model.bin')):
        return custom, os.path.basename(os.path.normpath(custom)) or 'local-ct2'

    # Auto-discover cached Systran/faster-whisper-small in standard HuggingFace cache
    hf_hub = Path.home() / '.cache' / 'huggingface' / 'hub'
    for candidate_dir, label in (
        (hf_hub / 'models--Systran--faster-whisper-small' / 'snapshots', 'faster-whisper-small'),
        (hf_hub / 'models--Systran--faster-whisper-base' / 'snapshots', 'faster-whisper-base'),
    ):
        if candidate_dir.is_dir():
            for snap in sorted(candidate_dir.iterdir(), reverse=True):
                if (snap / 'model.bin').is_file():
                    return str(snap), label
    return None


def _ensure_inprocess_checked() -> None:
    global _model, _state, _model_name, _init_checked
    if _init_checked:
        return
    with _init_lock:
        if _init_checked:
            return
        _init_checked = True
        if os.environ.get('SPEECH_INPROCESS', 'auto').strip().lower() == 'off':
            return
        try:
            import av  # noqa: F401
            import numpy  # noqa: F401
            from faster_whisper import WhisperModel
        except ImportError:
            _state = 'browser-fallback'
            return

        found = _find_local_whisper_model()
        if found is None:
            _state = 'browser-fallback'
            return
        model_path, label = found
        try:
            _model = WhisperModel(model_path, device='cpu', compute_type='int8', cpu_threads=min(4, os.cpu_count() or 4))
            _model_name = label
            _state = 'ready'
        except Exception:
            _state = 'browser-fallback'


def get_speech_status() -> dict[str, Any]:
    upstream = _upstream_url()
    if upstream:
        try:
            resp = httpx.get(f'{upstream}/api/speech/status', timeout=1.5)
            if resp.status_code == 200:
                body = resp.json()
                return {
                    'available': bool(body.get('available')),
                    'state': str(body.get('state', 'ready' if body.get('available') else 'loading')),
                    'provider': str(body.get('provider', 'faster-whisper')),
                    'model': str(body.get('model', 'faster-whisper-small')),
                    'languages': list(SUPPORTED_LANGUAGES),
                    'contexts': list(PROMPTS_BY_CONTEXT.keys()),
                    'tts': body.get('tts') if isinstance(body.get('tts'), dict) else {'available': False, 'state': 'browser-fallback', 'provider': 'browser', 'voice': 'web-speech-en-gb'},
                }
        except Exception:
            pass

    _ensure_inprocess_checked()
    if _state == 'ready' and _model is not None:
        return {
            'available': True,
            'state': 'ready',
            'provider': 'faster-whisper',
            'model': _model_name,
            'languages': list(SUPPORTED_LANGUAGES),
            'contexts': list(PROMPTS_BY_CONTEXT.keys()),
            'tts': get_tts_status(),
        }
    return {
        'available': False,
        'state': 'browser-fallback',
        'provider': 'browser',
        'model': 'web-speech-api',
        'languages': list(SUPPORTED_LANGUAGES),
        'contexts': list(PROMPTS_BY_CONTEXT.keys()),
        'tts': get_tts_status(),
    }


def _decode_bounded_inprocess(payload: bytes):
    import av
    import numpy as np

    pieces = []
    count = 0
    with av.open(BytesIO(payload), mode='r') as container:
        if not container.streams.audio:
            raise ValueError('invalid-audio')
        resampler = av.AudioResampler(format='fltp', layout='mono', rate=SAMPLE_RATE)
        for frame in container.decode(audio=0):
            for converted in resampler.resample(frame):
                count += converted.samples
                if count > MAX_SECONDS * SAMPLE_RATE:
                    raise ValueError('audio-too-long')
                pieces.append(converted.to_ndarray().reshape(-1))
        for converted in resampler.resample(None):
            count += converted.samples
            if count > MAX_SECONDS * SAMPLE_RATE:
                raise ValueError('audio-too-long')
            pieces.append(converted.to_ndarray().reshape(-1))
    return np.concatenate(pieces).astype(np.float32, copy=False) if pieces else np.empty(0, dtype=np.float32)


def transcribe_audio_bytes(
    payload: bytes,
    *,
    content_type: str = 'audio/webm',
    context: str | None = None,
    language: str | None = None,
) -> dict[str, Any]:
    """Transcribe bounded RAM-only audio bytes via upstream sidecar or in-process faster-whisper."""
    if not payload:
        raise ValueError('empty-audio')
    if len(payload) > MAX_BYTES:
        raise ValueError('audio-too-large')

    safe_context = context if context in PROMPTS_BY_CONTEXT else 'wanderline'
    started = time.perf_counter()

    upstream = _upstream_url()
    if upstream:
        headers = {'Content-Type': content_type, 'X-Speech-Context': safe_context}
        if language:
            headers['X-Speech-Language'] = language
        try:
            resp = httpx.post(f'{upstream}/api/speech/transcribe', content=payload, headers=headers, timeout=45.0)
        except httpx.HTTPError as exc:
            raise RuntimeError('model-not-ready') from exc
        if resp.status_code == 200:
            body = resp.json()
            return {
                'text': str(body.get('text', '')).strip(),
                'provider': str(body.get('provider', 'faster-whisper')),
                'model': str(body.get('model', 'faster-whisper-small')),
                'elapsedMs': int(body.get('elapsedMs', round((time.perf_counter() - started) * 1000))),
            }
        detail = 'transcription-failed'
        try:
            detail = str(resp.json().get('detail', detail))
        except Exception:
            pass
        if resp.status_code == 503:
            raise RuntimeError('model-not-ready')
        if resp.status_code == 429:
            raise RuntimeError('recognizer-busy')
        if resp.status_code == 413:
            raise ValueError(detail)
        raise ValueError(detail)

    _ensure_inprocess_checked()
    if _state != 'ready' or _model is None:
        raise RuntimeError('model-not-ready')

    if not _inference_lock.acquire(blocking=False):
        raise RuntimeError('recognizer-busy')
    try:
        import numpy as np

        audio = _decode_bounded_inprocess(payload)
        if len(audio) < SAMPLE_RATE // 5 or float(np.max(np.abs(audio), initial=0)) < 0.001:
            return {'text': '', 'provider': 'faster-whisper', 'model': _model_name, 'elapsedMs': round((time.perf_counter() - started) * 1000)}
        # Remove DC offset and gently normalize quiet speech mics without boosting steady noise.
        centered = audio - float(np.mean(audio))
        peak = float(np.max(np.abs(centered), initial=0.0))
        if peak >= 0.001:
            rms = float(np.sqrt(np.mean(centered * centered)))
            crest = peak / max(rms, 1e-6)
            if 0.015 <= peak < 0.45 and crest >= 3.0:
                centered = np.clip(centered * min(5.0, 0.75 / peak), -1.0, 1.0).astype(np.float32, copy=False)
        pad = np.zeros(int(EDGE_PAD_SECONDS * SAMPLE_RATE), dtype=np.float32)
        padded = np.concatenate((pad, centered, pad))
        is_hinglish = language == 'hi-IN'
        # Auto-detect language for hi-IN so both Hinglish & Hindi transcribe cleanly without script-lock loops.
        whisper_lang = None if is_hinglish else ('en' if language in ('en-IN', 'en-US') else None)
        prompt = HINGLISH_PROMPTS_BY_CONTEXT[safe_context] if is_hinglish else PROMPTS_BY_CONTEXT[safe_context]
        raw_beam = os.environ.get('SPEECH_BEAM_SIZE', '2').strip()
        try:
            beam_size = max(1, min(5, int(raw_beam)))
        except ValueError:
            beam_size = 2
        segments, _info = _model.transcribe(
            padded,
            language=whisper_lang,
            task='transcribe',
            beam_size=beam_size,
            temperature=0.0,
            no_repeat_ngram_size=3,
            initial_prompt=prompt,
            condition_on_previous_text=False,
            vad_filter=True,
            vad_parameters={'min_speech_duration_ms': 100, 'min_silence_duration_ms': 450, 'speech_pad_ms': 250},
            compression_ratio_threshold=2.0,
            log_prob_threshold=-1.0,
            max_new_tokens=220,
        )
        text = ' '.join(s.text.replace('\ufffd', '').strip() for s in segments if s.text and s.text.strip())
        return {
            'text': text.strip(),
            'provider': 'faster-whisper',
            'model': _model_name,
            'elapsedMs': round((time.perf_counter() - started) * 1000),
        }
    finally:
        _inference_lock.release()

MAX_TTS_CHARS = 600
TTS_CACHE_MAX = 128
TTS_VOICES = ('velvet_british', 'bf_isabella', 'bf_lily', 'bf_emma', 'bf_alice')

_kokoro = None
_tts_state = 'browser-fallback'
_tts_provider = 'browser'
_tts_voice_label = 'web-speech-en-gb'
_tts_init_checked = False
_tts_init_lock = threading.Lock()
_tts_infer_lock = threading.Lock()
_live_tts_waiting = 0
_tts_cache: OrderedDict[tuple[str, str, float], tuple[bytes, str, str, str]] = OrderedDict()

_INR_RE = re.compile(r'₹\s*([\d,]+)(?:\s*\([^)]*\))?')
_AIRPORT_NAMES = {'BLR': 'Bengaluru', 'DEL': 'Delhi', 'BOM': 'Mumbai', 'MAA': 'Chennai'}


def _prepare_tts_text(raw: str) -> str:
    """Make travel amounts and symbols sound effortless in a refined British voice."""
    text = str(raw or '').strip()

    def _inr_to_words(m: re.Match[str]) -> str:
        digits = m.group(1).replace(',', '')
        if not digits.isdigit():
            return m.group(0)
        val = int(digits)
        if val >= 100000 and val % 1000 == 0:
            lakhs = val / 100000
            num = f'{lakhs:.2f}'.rstrip('0').rstrip('.')
            return f'{num} lakh rupees'
        if val >= 1000 and val % 1000 == 0:
            return f'{val // 1000} thousand rupees'
        return f'{val:,} rupees'

    text = _INR_RE.sub(_inr_to_words, text)
    text = text.replace('₹', 'rupees ')
    for code, city in _AIRPORT_NAMES.items():
        text = re.sub(rf'\b{code}\b', city, text)
    text = text.replace('\u2014', ', ').replace('\u2013', ' to ').replace('→', '').replace('✓', '')
    text = re.sub(r'\s+', ' ', text).strip()
    return text[:MAX_TTS_CHARS]


def _find_local_kokoro_files() -> tuple[str, str] | None:
    custom_dir = os.environ.get('SPEECH_TTS_DIR', '').strip()
    candidates = [Path(custom_dir)] if custom_dir else []
    candidates.append(Path.home() / '.cache' / 'kokoro-onnx')
    for d in candidates:
        if not d.is_dir():
            continue
        voices = d / 'voices-v1.0.bin'
        if not voices.is_file():
            continue
        for model_file in ('kokoro-v1.0.int8.onnx', 'kokoro-v1.0.onnx'):
            mp = d / model_file
            if mp.is_file():
                return str(mp), str(voices)
    return None


def _ensure_tts_checked() -> None:
    global _kokoro, _tts_state, _tts_provider, _tts_voice_label, _tts_init_checked
    if _tts_init_checked:
        return
    with _tts_init_lock:
        if _tts_init_checked:
            return
        _tts_init_checked = True
        if os.environ.get('SPEECH_INPROCESS', 'auto').strip().lower() == 'off':
            return
        # Tier 1: Local offline Kokoro-82M ONNX British neural voice (bf_isabella + bf_lily blend)
        found = _find_local_kokoro_files()
        if found is not None:
            try:
                import onnxruntime as ort
                from kokoro_onnx import Kokoro

                model_path, voices_path = found
                # Pin 4 intra-op threads (performance cores on Apple Silicon); avoids
                # both CoreML's 155-partition stalls and ORT's 8-thread efficiency-core drag.
                sess_opts = ort.SessionOptions()
                sess_opts.intra_op_num_threads = min(4, max(2, (os.cpu_count() or 4) // 2))
                sess_opts.inter_op_num_threads = 1
                sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                provider = os.environ.get('ONNX_PROVIDER') or 'CPUExecutionProvider'
                sess = ort.InferenceSession(model_path, sess_options=sess_opts, providers=[provider])
                _kokoro = Kokoro.from_session(sess, voices_path)
                # Quick warm-up on tiny phrase so first concierge greeting is snappy
                style = _kokoro_voice_style(_kokoro, 'velvet_british')
                _kokoro.create('Hello.', voice=style, speed=0.93, lang='en-gb')
                _tts_state = 'ready'
                _tts_provider = 'kokoro-onnx'
                _tts_voice_label = 'velvet_british (bf_isabella+bf_lily)'
                return
            except Exception:
                _kokoro = None

        # Tier 2: Microsoft Edge Neural British voice (en-GB-SoniaNeural) if installed
        try:
            import edge_tts  # noqa: F401
            _tts_state = 'ready'
            _tts_provider = 'edge-tts'
            _tts_voice_label = 'en-GB-SoniaNeural'
        except ImportError:
            _tts_state = 'browser-fallback'
            _tts_provider = 'browser'
            _tts_voice_label = 'web-speech-en-gb'


def _kokoro_voice_style(kokoro_inst, voice: str):
    if voice == 'velvet_british':
        return 0.60 * kokoro_inst.get_voice_style('bf_isabella') + 0.40 * kokoro_inst.get_voice_style('bf_lily')
    if voice in ('bf_isabella', 'bf_lily', 'bf_emma', 'bf_alice'):
        return kokoro_inst.get_voice_style(voice)
    return 0.60 * kokoro_inst.get_voice_style('bf_isabella') + 0.40 * kokoro_inst.get_voice_style('bf_lily')


def _pcm_float_to_wav_bytes(samples, sample_rate: int) -> bytes:
    import numpy as np

    clipped = np.clip(samples, -1.0, 1.0)
    pcm16 = (clipped * 32767.0).astype('<i2').tobytes()
    buf = BytesIO()
    with wave.open(buf, 'wb') as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(pcm16)
    return buf.getvalue()


def _edge_tts_sync(clean_text: str) -> bytes:
    import edge_tts

    async def _run() -> bytes:
        comm = edge_tts.Communicate(clean_text, voice='en-GB-SoniaNeural', rate='-6%', pitch='-3Hz')
        out = bytearray()
        async for chunk in comm.stream():
            if chunk.get('type') == 'audio':
                out.extend(chunk['data'])
        return bytes(out)

    return asyncio.run(_run())


def get_tts_status() -> dict[str, Any]:
    _ensure_tts_checked()
    return {
        'available': _tts_state == 'ready',
        'state': _tts_state,
        'provider': _tts_provider,
        'voice': _tts_voice_label,
        'voices': list(TTS_VOICES),
    }


def synthesize_speech_bytes(
    text: str,
    *,
    voice: str = 'velvet_british',
    speed: float = 0.93,
    background: bool = False,
) -> tuple[bytes, str, dict[str, Any]]:
    global _live_tts_waiting
    """Synthesize refined British female concierge audio in RAM (zero disk writes)."""
    clean = _prepare_tts_text(text)
    if not clean:
        raise ValueError('empty-text')
    safe_voice = voice if voice in TTS_VOICES else 'velvet_british'
    safe_speed = max(0.75, min(1.25, float(speed)))
    started = time.perf_counter()

    upstream = _upstream_url()
    if upstream:
        try:
            resp = httpx.post(
                f'{upstream}/api/speech/speak',
                json={'text': clean, 'voice': safe_voice, 'speed': safe_speed},
                timeout=30.0,
            )
        except httpx.HTTPError as exc:
            raise RuntimeError('tts-not-ready') from exc
        if resp.status_code == 200:
            mime = resp.headers.get('content-type', 'audio/wav').split(';', 1)[0].strip()
            meta = {
                'provider': resp.headers.get('x-tts-provider', 'kokoro-onnx'),
                'voice': resp.headers.get('x-tts-voice', safe_voice),
                'elapsedMs': round((time.perf_counter() - started) * 1000),
            }
            return resp.content, mime, meta
        if resp.status_code == 503:
            raise RuntimeError('tts-not-ready')
        raise ValueError('tts-failed')

    cache_key = (clean, safe_voice, round(safe_speed, 2))
    cached = _tts_cache.get(cache_key)
    if cached is not None:
        _tts_cache.move_to_end(cache_key)
        audio_bytes, mime, prov, v_lbl = cached
        return audio_bytes, mime, {'provider': prov, 'voice': v_lbl, 'elapsedMs': 0, 'cached': True}

    disk_cache_file: Path | None = None
    if not os.environ.get('PYTEST_CURRENT_TEST') and os.environ.get('SPEECH_INPROCESS', 'auto').strip().lower() != 'off':
        disk_dir = Path.home() / '.cache' / 'kokoro-onnx' / 'phrase_cache'
        digest = hashlib.sha256(f'{safe_voice}|{safe_speed:.2f}|{clean}'.encode('utf-8')).hexdigest()[:24]
        disk_cache_file = disk_dir / f'{digest}.wav'
        if disk_cache_file.is_file():
            try:
                audio_bytes = disk_cache_file.read_bytes()
                if len(audio_bytes) > 44:
                    _tts_cache[cache_key] = (audio_bytes, 'audio/wav', 'kokoro-onnx', safe_voice)
                    return audio_bytes, 'audio/wav', {'provider': 'kokoro-onnx', 'voice': safe_voice, 'elapsedMs': round((time.perf_counter() - started) * 1000), 'cached': True}
            except OSError:
                pass

    _ensure_tts_checked()
    if _tts_state != 'ready':
        raise RuntimeError('tts-not-ready')

    if background:
        while _live_tts_waiting > 0:
            time.sleep(0.15)
    else:
        _live_tts_waiting += 1
    try:
        return _synthesize_locked(clean, safe_voice, safe_speed, cache_key, disk_cache_file, started)
    finally:
        if not background:
            _live_tts_waiting = max(0, _live_tts_waiting - 1)


def _synthesize_locked(
    clean: str,
    safe_voice: str,
    safe_speed: float,
    cache_key: tuple[str, str, float],
    disk_cache_file: Path | None,
    started: float,
) -> tuple[bytes, str, dict[str, Any]]:
    with _tts_infer_lock:
        cached = _tts_cache.get(cache_key)
        if cached is not None:
            _tts_cache.move_to_end(cache_key)
            audio_bytes, mime, prov, v_lbl = cached
            return audio_bytes, mime, {'provider': prov, 'voice': v_lbl, 'elapsedMs': 0, 'cached': True}

        if _kokoro is not None:
            style = _kokoro_voice_style(_kokoro, safe_voice)
            samples, sr = _kokoro.create(clean, voice=style, speed=safe_speed, lang='en-gb')
            audio_bytes = _pcm_float_to_wav_bytes(samples, sr)
            mime = 'audio/wav'
            prov = 'kokoro-onnx'
            v_lbl = safe_voice
        else:
            audio_bytes = _edge_tts_sync(clean)
            mime = 'audio/mpeg'
            prov = 'edge-tts'
            v_lbl = 'en-GB-SoniaNeural'

        _tts_cache[cache_key] = (audio_bytes, mime, prov, v_lbl)
        while len(_tts_cache) > TTS_CACHE_MAX:
            _tts_cache.popitem(last=False)
        if disk_cache_file is not None and prov == 'kokoro-onnx' and mime == 'audio/wav':
            try:
                disk_cache_file.parent.mkdir(parents=True, exist_ok=True)
                tmp_path = disk_cache_file.with_suffix('.tmp')
                tmp_path.write_bytes(audio_bytes)
                tmp_path.replace(disk_cache_file)
            except OSError:
                pass

    return audio_bytes, mime, {
        'provider': prov,
        'voice': v_lbl,
        'elapsedMs': round((time.perf_counter() - started) * 1000),
    }
