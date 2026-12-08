# ADR-003: Whisper model singleton + GPU semaphore

**Date**: 2026-06-01
**Status**: Accepted

---

## Context

The previous local transcription path spawned a new `multiprocessing.spawn` worker per request. Each spawn paid the
full cost of: Python interpreter import, torch + CUDA init, faster-whisper model weights load (3-10 s on
`large-v3`), cuDNN warm-up. For a 30-second clip the cold-start cost easily exceeded the actual inference cost. Two
concurrent requests would each load the model independently, OOMing any consumer GPU on `large-v3`.

The streaming SSE path was also misleading: `local_speech_transcription_stream` blocked on
`result_queue.get()` until ALL segments were done, then yielded them in a batch. SSE consumers saw zero progress for
the entire job, even though the per-segment data was available inside the worker.

---

## Decision

Replace the per-request worker process with a module-level lazy `WhisperModel` singleton guarded by an
`asyncio.Semaphore(1)` so the GPU is serialised. The singleton is constructed on the first call (cold start cost
paid once) and re-loads only when `model_path` changes (rare in practice).

Streaming becomes per-chunk: the audio is sliced on disk via the shared `chunked_audio` ffmpeg-segment helper, each
chunk is transcribed via `asyncio.to_thread(_transcribe_chunk_sync, ...)`, and each resulting segment is yielded
immediately. The first SSE progress event arrives within seconds of the first chunk completing.

(`src/transcription/local_speech_to_text.py`, `src/transcription/audio_chunker.py`)

---

## Alternatives Considered

### Alternative 1: Keep per-request spawned worker for isolation

- **Pros**: A crashing inference can't take down the parent process.
- **Cons**: 3-10 s per-request cold start dominates; concurrent requests OOM the GPU.
- **Why not**: The crash isolation never paid off in practice; warmup cost did.

### Alternative 2: Pool of workers

- **Pros**: Parallel inference across GPUs.
- **Cons**: Significant added complexity. Most deployments have one GPU.
- **Why not**: Wait for measured demand. The semaphore is easy to swap for a worker-pool later.

---

## Consequences

### Positive

- p50 latency on warm requests drops 70-90% (entire cold-start budget eliminated).
- Concurrent requests serialise via the semaphore; no GPU OOM.
- Streaming actually streams; SSE consumers see real per-segment progress.

### Negative

- A crash in `WhisperModel.transcribe` now takes the process down (no worker isolation).
- Memory footprint of the parent process grows by the model size (~3 GB for `large-v3`); previously this was charged
  to the worker process only.

### Risks

- **GPU semaphore starvation**: under heavy load, an `asyncio.Semaphore(1)` queues every request. Long jobs block
  short ones. Mitigation: future deployments with multiple GPUs can bump the semaphore size.

---

## Amendment 2026-12-08: a cancelled chunk keeps the graphics card until its thread ends, and an out of memory chunk is retried once

A request on an 8 GB card, with about 2.4 GB taken by the desktop and about 3.9 GB by `large-v3` in float16, ran out of graphics card memory inside the faster-whisper decoder on the first track of a `/tracks` request. The request answered `500` with code `internal`, and the other tracks kept running after that answer, their errors lost and their wav files already removed. Three causes stood behind it, and this amendment changes all three.

First, cancelling the request did not stop the worker thread. `asyncio.to_thread` keeps its thread running when the waiting task is cancelled, and the cancelled task then left `async with _gpu_semaphore`, so the next request started on the card while the old decode still held memory. Now every provider runs its blocking work through `run_stoppable_in_thread` (`src/transcription/stoppable_thread.py`), which hands the work a `threading.Event`. On `CancelledError` the task sets the event and waits for the thread to end, also when it is cancelled again while it waits. The wait runs inside `anyio.CancelScope(shield=True)`, because Starlette cancels a streaming answer through an anyio cancel scope, which cancels the task again on every pass of the event loop and would otherwise turn the wait into a loop that keeps a processor busy until the thread ends. Only then does the cancellation go on. A thread that fails while it stops is logged as one warning that names only the error type. faster-whisper decodes lazily, one 30 second window per step, so the local decode checks the event before a decode attempt starts and after every segment, and stops there, and because the local path calls the helper inside `async with _gpu_semaphore`, the graphics card slot is held until the thread has ended. Only the local path holds that semaphore. The OpenAI and Hugging Face paths check the event before each chunk they send, so a stopped track sends no further chunk to the paid API and reads no file that was already removed. `/local`, the MCP tool `transcribe_local` and the zip routes share the local path, and the `/local` progress stream logs a refusal as one warning with its code and no traceback, like the zip routes.

Second, the zip routes ran their tracks with `asyncio.gather`, which raises the first error and leaves the other tracks running. `transcribe_and_merge_tracks` now runs them in one `asyncio.TaskGroup`, so a failing track cancels the others and waits for them to end, which with the change above includes their worker threads for every provider. The error of the first failing track is then raised as it is, never as an `ExceptionGroup`, so the error registry still maps it. The failing track frees its merger slot before the task group cancels the others, so a track waiting for that slot would start for a moment. A failing track therefore marks the run as failed before it frees the slot, and a track that gets the slot after that starts no work.

Third, the decoder settings were larger than a consumer card needs, and running out of memory had no answer of its own. `BEAM_SIZE` now defaults to `5` and `BEST_OF` to `2`, both settable through the environment and refused at startup outside `1` to `20` and `1` to `10`. When the decoder raises a `RuntimeError` whose text holds `out of memory`, `_transcribe_chunk_sync` logs one warning, with no audio content and no speaker name, and decodes that chunk once more with `LOCAL_OOM_RETRY_BEAM_SIZE` and `LOCAL_OOM_RETRY_BEST_OF` (default `1` each). Only the segments of the attempt that succeeds are kept, so none is repeated. When the retry also runs out of memory, the service raises `GpuOutOfMemoryError` with no inner exception, which answers `503` with code `gpu_out_of_memory` and a fixed detail that tells the operator to free graphics card memory or use a smaller model, since the retry already ran with the smallest decoder settings. The progress stream shows the same detail, and MCP refuses with `gpu_out_of_memory: `. It is an expected refusal, logged as one warning with no traceback. Any other decoder error is raised as before and stays `internal`.

The semaphore stays at one, and the singleton is unchanged.
