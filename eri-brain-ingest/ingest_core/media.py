# SPDX-License-Identifier: MPL-2.0
"""Audio and video extraction: ffmpeg helpers, transcription and video frame description."""

import asyncio
import base64
import logging
import os
import tempfile

import httpx

from ingest_core.procs import run_bounded
from ingest_core.config import ASR_MODEL, LLM_API_KEY, LLM_MODEL, SPEACHES_URL, VISION_URL
from ingest_core.files import (
    AUDIO_EXTS,
    MEDIA_MAX_SECONDS,
    MEDIA_TRANSCRIBE_TIMEOUT,
    VIDEO_EXTS,
    VIDEO_FRAME_COUNT,
    VIDEO_FRAME_INTERVAL_SECONDS,
    VIDEO_FRAME_PROMPT,
    _file_ext,
    _guess_mime,
)
from brain_core import llm_guard
from brain_core.llm_text import completion_text

log = logging.getLogger("ingest")

# The input is always a LOCAL file that someone else wrote (Nextcloud, an attachment): a
# playlist/concat/dref inside it must not be able to make ffmpeg open http://, tcp:// or
# any other protocol (SSRF into the Docker network) — only plain files. ffmpeg already
# narrows this to file,crypto,data for a file input (measured on the pinned 7.1.5), this
# makes it explicit and tighter, and does not depend on the build.
_PROTOCOLS = ('-protocol_whitelist', 'file')

async def _run_ffmpeg(args: list[str], fname: str, timeout: int = 300) -> bool:
    try:
        returncode, stdout, stderr = await run_bounded(args, timeout)
        if returncode == 0:
            return True
        msg = (stderr or stdout).decode(errors='ignore').strip().splitlines()[-3:]
        log.warning(f"ffmpeg failed for '{fname}': {' | '.join(msg)}")
        return False
    except asyncio.TimeoutError:
        log.warning(f"ffmpeg timeout for '{fname}'")
        return False
    except FileNotFoundError:
        log.warning("ffmpeg not found, media extraction disabled")
        return False
    except Exception as e:
        log.warning(f"ffmpeg error for '{fname}': {e}")
        return False

async def _media_to_wav(src_path: str, dst_path: str, fname: str) -> bool:
    args = [
        'ffmpeg', '-nostdin', '-y', '-hide_banner', '-loglevel', 'error',
        *_PROTOCOLS, '-i', src_path, '-vn', '-map', '0:a:0?', '-ac', '1', '-ar', '16000',
        '-t', str(MEDIA_MAX_SECONDS), dst_path,
    ]
    ok = await _run_ffmpeg(args, fname, timeout=MEDIA_TRANSCRIBE_TIMEOUT)
    return ok and os.path.exists(dst_path) and os.path.getsize(dst_path) > 1000

async def _transcribe_audio_path(path: str, fname: str) -> str:
    if not SPEACHES_URL:
        log.warning(f"audio transcription is off (SPEACHES_URL is not set): '{fname}' is indexed without a transcript")
        return ""
    try:
        async with httpx.AsyncClient(timeout=MEDIA_TRANSCRIBE_TIMEOUT) as c:
            with open(path, 'rb') as f:
                files = {'file': (fname, f, _guess_mime(fname, 'audio/wav'))}
                data = {'model': ASR_MODEL}
                r = await c.post(f"{SPEACHES_URL.rstrip('/')}/v1/audio/transcriptions",
                                 data=data, files=files)
            r.raise_for_status()
            payload = r.json()
            if isinstance(payload, dict):
                return str(payload.get('text') or payload.get('transcript') or '').strip()
            return str(payload).strip()
    except Exception as e:
        log.warning(f"Audio transcription failed for '{fname}': {e}")
        return ""

async def _probe_media_duration(src_path: str, fname: str) -> float:
    try:
        returncode, stdout, stderr = await run_bounded(
            ['ffprobe', '-v', 'error', _PROTOCOLS[0], _PROTOCOLS[1], '-show_entries', 'format=duration',
             '-of', 'default=noprint_wrappers=1:nokey=1', src_path], timeout=30)
        if returncode != 0:
            msg = (stderr or stdout).decode(errors='ignore').strip()
            log.debug(f"ffprobe failed for '{fname}': {msg}")
            return 0.0
        return max(float(stdout.decode().strip() or 0), 0.0)
    except Exception as e:
        log.debug(f"ffprobe error for '{fname}': {e}")
        return 0.0

async def _sample_video_frames(src_path: str, tmpdir: str, fname: str) -> list[str]:
    duration = await _probe_media_duration(src_path, fname)
    if duration > 1:
        count = max(1, VIDEO_FRAME_COUNT)
        timestamps = [duration * (i + 0.5) / count for i in range(count)]
    else:
        timestamps = [i * max(VIDEO_FRAME_INTERVAL_SECONDS, 1) for i in range(VIDEO_FRAME_COUNT)]

    frames = []
    for idx, timestamp in enumerate(timestamps, start=1):
        out = os.path.join(tmpdir, f'frame_{idx:02d}.jpg')
        args = [
            'ffmpeg', '-nostdin', '-y', '-hide_banner', '-loglevel', 'error',
            '-ss', f'{timestamp:.3f}', *_PROTOCOLS, '-i', src_path, '-an', '-frames:v', '1',
            '-vf', 'scale=768:-2', out,
        ]
        ok = await _run_ffmpeg(args, fname, timeout=60)
        if ok and os.path.exists(out) and os.path.getsize(out) > 1000:
            frames.append(out)
    return frames[:VIDEO_FRAME_COUNT]

async def _describe_video_frames(frame_paths: list[str], fname: str) -> str:
    if not frame_paths:
        return ""
    content = [{"type": "text", "text": VIDEO_FRAME_PROMPT}]
    try:
        for path in frame_paths:
            with open(path, 'rb') as f:
                b64 = base64.b64encode(f.read()).decode()
            content.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
            })
        async with httpx.AsyncClient(timeout=300) as c:
            r = await c.post(f"{VISION_URL}/chat/completions",
                headers={"Authorization": f"Bearer {LLM_API_KEY}"},
                json={
                    "model": LLM_MODEL,
                    "messages": [{"role": "user", "content": content}],
                    "max_tokens": 8000,
                    "metadata": llm_guard.service_tag("media"),
                    "chat_template_kwargs": llm_guard.no_thinking(),
                })
            r.raise_for_status()
            msg = r.json()["choices"][0]["message"]
            return completion_text(msg).strip()
    except Exception as e:
        log.warning(f"Video frame analysis failed for '{fname}': {e}")
        return ""

async def extract_media_file(path: str, fname: str) -> str:
    ext = _file_ext(fname)
    with tempfile.TemporaryDirectory() as tmpdir:
        wav_path = os.path.join(tmpdir, 'audio.wav')
        parts = []

        if ext in VIDEO_EXTS:
            log.info(f"extract: '{fname}' -> video audio+vision")
            if await _media_to_wav(path, wav_path, fname):
                transcript = await _transcribe_audio_path(wav_path, 'audio.wav')
                if transcript:
                    parts.append(f"[Audio transcript]\n{transcript}")
            frames = await _sample_video_frames(path, tmpdir, fname)
            visual = await _describe_video_frames(frames, fname)
            if visual:
                parts.append(f"[Visual summary]\n{visual}")
            return "\n\n".join(parts).strip()

        if ext in AUDIO_EXTS:
            log.info(f"extract: '{fname}' -> audio transcription")
            audio_path = wav_path if await _media_to_wav(path, wav_path, fname) else path
            transcript = await _transcribe_audio_path(audio_path, fname)
            if transcript:
                return f"[Audio transcript]\n{transcript}"
            return ""

    return ""
