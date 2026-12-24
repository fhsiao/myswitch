#!/usr/bin/env python3
"""Pipecat bot: transcribe calls from FreeSWITCH with local Whisper.

    python bot.py --model MODEL_DIR            # listens on 127.0.0.1:8765
    python bot.py --model MODEL_DIR --file x.wav   # transcribe a WAV, no call

For each call FreeSWITCH (mod_audio_stream) opens a WebSocket and sends one text
message, "uuid=...;from=...;to=...;rate=16000", then the caller's audio as 16-bit
mono PCM. When the caller pauses, Whisper transcribes what was said, and every
sentence becomes one line in transcript.log. Everything runs on this Mac.
"""
import argparse
import asyncio
import datetime
import os
import re
import socket
import sys
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

os.environ["HF_HUB_OFFLINE"] = "1"  # never download anything

import mlx_whisper
import numpy as np
import uvicorn
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import PlainTextResponse
from loguru import logger

logger.remove()  # quiet start; main() sets up logging
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.frames.frames import (EndFrame, ErrorFrame, InputAudioRawFrame,
                                   TranscriptionFrame)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.audio.vad_processor import VADProcessor
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.serializers.base_serializer import FrameSerializer
from pipecat.services.settings import STTSettings
from pipecat.services.stt_service import SegmentedSTTService
from pipecat.transcriptions.language import Language
from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams, FastAPIWebsocketTransport
from pipecat.utils.time import time_now_iso8601
from pipecat.workers.runner import WorkerRunner

BASE = Path(__file__).resolve().parent.parent
RATE = 16000
PAUSE = float(os.getenv("PAUSE_SECS", "0.4"))  # silence that ends a phrase

# One thread does all the transcribing: calls take turns, and MLX stays on one thread.
whisper_thread = ThreadPoolExecutor(max_workers=1, thread_name_prefix="whisper")


def whisper(model, audio):
    """Return the text in float32 16 kHz audio, or an empty string."""
    result = mlx_whisper.transcribe(
        audio, path_or_hf_repo=model, language="en", temperature=0.0,
        condition_on_previous_text=False)
    # drop segments that are probably noise or a repeated phrase
    keep = [s["text"].strip() for s in result.get("segments", [])
            if s.get("no_speech_prob", 0.0) < 0.6 and s.get("compression_ratio", 0.0) < 2.4]
    return " ".join(t for t in keep if t)


def sentences(text):
    return [s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if s]


def append(name, line):
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    text = "%s %s" % (stamp, line)
    print(text, flush=True)
    with open(BASE / name, "a", encoding="utf-8") as f:
        f.write(text + "\n")


class CallAudio(FrameSerializer):
    """Binary WebSocket messages are caller audio. Nothing is sent back."""

    async def serialize(self, frame):
        return None

    async def deserialize(self, data):
        if isinstance(data, bytes) and len(data) >= 2:
            return InputAudioRawFrame(audio=data[:len(data) & ~1], sample_rate=RATE, num_channels=1)
        return None


class LocalWhisper(SegmentedSTTService):
    """Transcribe each phrase the voice detector finds, on the single Whisper thread.

    Pipecat has its own MLX Whisper service, but importing it also needs the
    faster-whisper package, which this demo does not use.
    """

    def __init__(self, model):
        super().__init__(sample_rate=RATE, ttfs_p99_latency=1.0,
                         settings=STTSettings(model=model, language=Language.EN))
        self.model = model

    @property
    def wants_wav_segments(self):
        return False  # raw PCM, no WAV header

    async def run_stt(self, audio):
        try:
            samples = np.frombuffer(audio, dtype=np.int16).astype(np.float32) / 32768.0
            began = time.monotonic()
            text = await asyncio.get_running_loop().run_in_executor(
                whisper_thread, whisper, self.model, samples)
            logger.info("{:.1f} s of speech transcribed in {:.1f} s",
                        len(samples) / RATE, time.monotonic() - began)
            if text:
                yield TranscriptionFrame(text, self._user_id, time_now_iso8601(), Language.EN)
        except Exception as e:
            logger.exception("Whisper failed")
            yield ErrorFrame(error="Whisper failed: %s" % e)


class TranscriptLog(FrameProcessor):
    """Write each sentence to transcript.log."""

    def __init__(self, caller, call_id):
        super().__init__()
        self.caller, self.call_id, self.count = caller, call_id, 0

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, TranscriptionFrame):
            for s in sentences(frame.text):
                self.count += 1
                append("transcript.log", "from=%s uuid=%s text: %s" % (self.caller, self.call_id, s))
        await self.push_frame(frame, direction)


app = FastAPI()


@app.get("/")
async def health():  # demo.sh uses this to test the path from FreeSWITCH
    return PlainTextResponse("bot ok\n")


@app.websocket("/")
async def call(websocket: WebSocket):
    await websocket.accept()
    try:
        first = await asyncio.wait_for(websocket.receive_text(), 10)
    except (asyncio.TimeoutError, WebSocketDisconnect, KeyError):
        return
    info = dict(p.split("=", 1) for p in first.split(";") if "=" in p)
    caller = re.sub(r"[^0-9A-Za-z+]", "", info.get("from", "")) or "unknown"
    call_id = re.sub(r"[^0-9A-Za-z-]", "", info.get("uuid", "")) or "nouuid"
    if info.get("rate", str(RATE)) != str(RATE):
        logger.error("Call {} sends {} Hz, expected {}", call_id, info["rate"], RATE)
        await websocket.close()
        return
    append("calls.log", "START from=%s to=%s uuid=%s rate=%d" % (caller, info.get("to", "?"), call_id, RATE))
    began = time.monotonic()
    ended = []

    transport = FastAPIWebsocketTransport(websocket, FastAPIWebsocketParams(
        audio_in_enabled=True, audio_out_enabled=False, serializer=CallAudio()))
    # phone audio is quieter than a desktop microphone, hence the lower volume limit
    vad = VADProcessor(vad_analyzer=SileroVADAnalyzer(
        params=VADParams(confidence=0.6, start_secs=0.2, stop_secs=PAUSE, min_volume=0.3)))
    stt = LocalWhisper(app.state.model)
    log = TranscriptLog(caller, call_id)
    worker = PipelineWorker(
        Pipeline([transport.input(), vad, stt, log]),
        params=PipelineParams(audio_in_sample_rate=RATE),
        cancel_on_idle_timeout=False, enable_rtvi=False, enable_turn_tracking=False)

    @transport.event_handler("on_client_disconnected")
    async def hung_up(_transport, _websocket):
        # If the caller was cut off mid-sentence, the voice detector closes the
        # phrase after 1 s without audio. EndFrame then waits for the last transcript.
        ended.append(time.monotonic())
        await asyncio.sleep(1.5)
        await worker.queue_frames([EndFrame()])

    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)
    await runner.run()
    append("calls.log", "END   from=%s uuid=%s seconds=%.1f sentences=%d" % (
        caller, call_id, (ended or [time.monotonic()])[0] - began, log.count))


def transcribe_file(model, path):
    with wave.open(path, "rb") as w:
        if (w.getnchannels(), w.getsampwidth(), w.getframerate()) != (1, 2, RATE):
            sys.exit("PROBLEM: %s must be 16-bit mono at %d Hz" % (path, RATE))
        audio = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
    began = time.monotonic()
    text = whisper_thread.submit(whisper, model, audio).result()
    print("%.1f s of audio transcribed in %.1f s" % (len(audio) / RATE, time.monotonic() - began), file=sys.stderr)
    print("\n".join(sentences(text)))


def main():
    ap = argparse.ArgumentParser(description="Transcribe FreeSWITCH calls with local Whisper")
    ap.add_argument("--model", required=True, help="folder made by convert_model.py")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--file", help="transcribe one WAV and exit")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args()
    logger.add(sys.stderr, level="DEBUG" if args.verbose else "WARNING")
    logger.add(BASE / "bot.log", level="DEBUG" if args.verbose else "INFO", rotation="5 MB")
    if not (Path(args.model) / "config.json").is_file():
        sys.exit("PROBLEM: no converted model in %s. Run ./demo.sh convert" % args.model)
    if not args.file:
        with socket.socket() as probe:
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind((args.host, args.port))
            except OSError:
                sys.exit("PROBLEM: port %d is in use. Is another bot or the receiver still running?" % args.port)
    # load the model now, so the first caller does not wait
    print("Loading Whisper from %s ..." % args.model, file=sys.stderr, flush=True)
    whisper_thread.submit(whisper, args.model, np.zeros(RATE, dtype=np.float32)).result()
    if args.file:
        transcribe_file(args.model, args.file)
        return
    app.state.model = args.model
    print("Bot listening on ws://%s:%d  (Ctrl-C to stop)" % (args.host, args.port), flush=True)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
