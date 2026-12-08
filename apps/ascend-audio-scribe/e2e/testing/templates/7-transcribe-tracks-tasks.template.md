# Transcribe a zip of speaker tracks: run tasks template

Spec: [../7-transcribe-tracks-test.md](../7-transcribe-tracks-test.md)

Copy this file to `../runs/<UTC-timestamp>_7-transcribe-tracks-tasks.md` before starting a run. Tick boxes as you go. Add anything you did beyond the spec under Additional tasks I did.

## Tasks

### Prerequisites

- [ ] Bruno CLI present (`bru --version` returns a version)
- [ ] ascend-audio-scribe `/health` returns HTTP 200 with `{"status":"ok","service":"ascend-audio-scribe"}`
- [ ] `docker exec ascend-audio-scribe sh -c '[ -s /run/secrets/openai_api_key ] && echo present || echo missing'` prints `present`
- [ ] ascend-audio-scribe container can reach `https://api.openai.com/v1/models` (HTTP 401, the probe carries no key and proves egress only)
- [ ] `apps/ascend-audio-scribe/e2e/fixtures/meeting-tracks.zip` exists and is at least 50 KB

### Reset state

- [ ] `docker exec ascend-audio-scribe sh -c "rm -f /tmp/transcript_*.md"` succeeds

### Run

- [ ] Send `transcribe-tracks-canary.yml` via `bru run` and wait for HTTP 200

### Expected

- [ ] HTTP status code is 200
- [ ] Response `Content-Type` starts with `text/markdown`
- [ ] Response `Content-Disposition` equals `attachment; filename="transcript_tracks.md"`
- [ ] The body has at least 2 lines and every line matches `^\[\d{2}:\d{2}:\d{2}\] \[(Adam|Beata)\] \S`
- [ ] The body contains `] [Adam] ` and `] [Beata] ` and no `[info]`
- [ ] On the lines of each speaker, the text after the `[Speaker] ` tag contains at least one of `Q3`, `Acme`, `Adam`, `Friday` or `migration` (case-insensitive)
- [ ] The time tags never go down from one line to the next

### Verdict

- [ ] Verdict: PASS / FAIL (delete the wrong one)

## Result summary



Input tokens: 0

Output tokens: 0

Start (UTC):

End (UTC):

Duration:

---

## Additional tasks I did

<!-- Optional. List anything outside the spec, e.g. diagnostic curls, manual log inspection, retries with different inputs. Leave empty if nothing extra. -->
