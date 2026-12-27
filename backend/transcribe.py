"""Turns a short voice recording into text for the chat box.

The browser's own speech recognition fails in some browsers, so the web app records the
microphone and faster-whisper (open-source Whisper) writes it down on this server. The
audio is not stored or sent to any outside service, and nothing goes to Genie: the words
go back to the input box for the user to check.
"""

import io
import os
from functools import cache
from threading import Lock
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.concurrency import run_in_threadpool

from .common import failure, resolve_http_owner

PATH = "/api/transcribe"
MAX_BYTES = 2_000_000  # Far more than the 30 seconds the web app records.
MAX_SECONDS = 60
# What browsers' recorders produce. Safari records MP4, the others WebM or Ogg.
FORMATS = {"audio/webm", "audio/mp4", "audio/ogg", "audio/wav"}
# Words Whisper would otherwise tend to mishear.
HINTS = "Food order: masala dosa, idli, paneer butter masala, biryani, roti, rupees."

router = APIRouter()
bearer = HTTPBearer(auto_error=False)
# One recording at a time, so that voice never takes every core from the server.
busy = Lock()


@cache
def model():
    # Imported here: it is large, and only voice needs it. The first use downloads the model.
    from faster_whisper import WhisperModel

    return WhisperModel(
        os.getenv("WHISPER_MODEL", "base"), device="cpu", compute_type="int8"
    )


class TooLong(Exception):
    pass


def transcript(audio):
    with busy:
        segments, info = model().transcribe(
            io.BytesIO(audio),
            # English, so that Hinglish comes back in Latin letters, as Genie reads it.
            language="en",
            hotwords=HINTS,
            # Drops silence, where Whisper would otherwise invent words.
            vad_filter=True,
        )
        if info.duration > MAX_SECONDS:
            raise TooLong
        return " ".join(s.text.strip() for s in segments)


@router.post(PATH)
async def transcribe(
    req: Request,
    cred: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
):
    await resolve_http_owner(req, cred)
    kind = req.headers.get("content-type", "").split(";")[0].strip().lower()
    if kind not in FORMATS:
        failure(415, "AUDIO_REQUIRED")
    audio = await req.body()
    if not audio:
        failure(422, "EMPTY_RECORDING")
    try:
        text = await run_in_threadpool(transcript, audio)
    except TooLong:
        failure(413, "BODY_TOO_LARGE")
    except Exception:  # A broken recording, or a model that couldn't be loaded.
        failure(503, "TRANSCRIPTION_UNAVAILABLE")
    return {"text": text.strip()[:1000]}
