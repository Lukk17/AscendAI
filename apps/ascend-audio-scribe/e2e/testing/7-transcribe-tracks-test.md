# Transcribe a zip of speaker tracks: e2e test

## What this verifies

- `POST /api/v1/transcribe/tracks` with `meeting-tracks.zip` (multipart-form `file`), `provider=openai`, `model=whisper-1`, `language=en` and `stream=false` returns HTTP 200.
- The response `Content-Type` header is `text/markdown` and `Content-Disposition` names `transcript_tracks.md`.
- Every line of the body has the layout `[HH:MM:SS] [Speaker] text`, the same layout `/api/v1/transcribe/audacity` answers with.
- The speaker names are the file names without their extension, used as is: the two tracks `Adam.m4a` and `Beata.m4a` give the speakers `Adam` and `Beata`.
- `info.txt` inside the zip is ignored and adds no speaker.
- The lines of both speakers are merged in time order.
- Both tracks are the canary recording of `meeting-clip.wav`, so on the lines of each speaker the text after the `[Speaker] ` tag contains at least one of the canary substrings `Q3`, `Acme`, `Adam`, `Friday` or `migration` (case-insensitive). This proves each track was transcribed through the OpenAI Whisper API.
- The request consumes paid OpenAI quota, two Whisper calls of about 9.5 seconds of audio each.

## Prerequisites

Check Bruno CLI is installed.

```bash
bru --version
```

Expect a version string.

Check the ascend-audio-scribe server is reachable.

```bash
curl -fsS http://localhost:7017/health
```

Expect HTTP 200 with `{"status":"ok","service":"ascend-audio-scribe"}`.

Check the ascend-audio-scribe container has `OPENAI_API_KEY` configured.

```bash
docker exec ascend-audio-scribe sh -c '[ -s /run/secrets/openai_api_key ] && echo present || echo missing'
```

Expect `present`. Never print the raw value. This check proves the secret file holds a key without printing it.

Check outbound HTTPS to OpenAI works from the ascend-audio-scribe container.

```bash
docker exec ascend-audio-scribe curl -sS -o /dev/null -w "%{http_code}\n" https://api.openai.com/v1/models
```

Expect HTTP 401. The probe sends no key and proves egress only.

Check the fixture is present.

PowerShell:

```powershell
dir apps\ascend-audio-scribe\e2e\fixtures\meeting-tracks.zip
```

Unix:

```bash
ls -lh apps/ascend-audio-scribe/e2e/fixtures/meeting-tracks.zip
```

Expect the file to exist and be at least 50 KB.

## Reset state

The `stream=false` answer writes no transcript file, so this only removes leftovers of earlier streamed runs.

```bash
docker exec ascend-audio-scribe sh -c "rm -f /tmp/transcript_*.md"
```

## Run

Single Bruno request.

```bash
cd docs/api/request/AscendAI
```

```bash
bru run "transcribe/testing/transcribe-tracks-canary.yml" --env ascend-local
```

## Expected

The Bruno call returns HTTP 200.

The response matches:

- `Content-Type` response header starts with `text/markdown`.
- `Content-Disposition` response header is `attachment; filename="transcript_tracks.md"`.
- The body has at least 2 lines, and every line matches `^\[\d{2}:\d{2}:\d{2}\] \[(Adam|Beata)\] \S`.
- The body contains `] [Adam] ` and `] [Beata] `, and does not contain `[info]`.
- On the lines of `Adam`, the text after the `[Adam] ` tag, lowercased, contains at least one canary substring, and so does the text after the `[Beata] ` tag on the lines of `Beata`. The tag itself is not checked, because the canary substring `adam` is in the tag `[Adam]`.
- The time tags of the lines never go down from one line to the next.

## Fixtures

- `apps/ascend-audio-scribe/e2e/fixtures/meeting-tracks.zip`: a zip of `Adam.m4a`, `Beata.m4a` and `info.txt`. Both `.m4a` files are AAC encodings of `meeting-clip.wav` (mono, 24 kHz, 9.48 s). See [../fixtures/README.md](../fixtures/README.md).
