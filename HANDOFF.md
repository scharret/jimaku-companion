# Handoff: first PR of jimaku-companion

Temporary file: delete it in the PR once everything below is done.

## Why

Yomitan is a browser extension, so it cannot run inside Moonfin (Flutter apps, React/Enact on
LG webOS / Tizen, Roku) or any native Jellyfin client. Instead of a client plugin, this service
follows the Jellyfin playback session through the server API and mirrors the subtitles on a
second screen (PC or tablet browser), where Yomitan works. It works with any client.

## Status

Written and passing `ruff check` / `ruff format --check`, **not tested yet**:
`companion/` (config, jellyfin client, clock, subtitles, tracker, server, `__main__`,
healthcheck, static page), `pyproject.toml`, `.gitignore`, `CLAUDE.md`.

## Jellyfin API facts (verified in the jellyfin/jellyfin server sources)

- Auth: `Authorization: MediaBrowser Token="<key>"`. `X-Emby-Token` and `?api_key=` only work
  when `EnableLegacyAuthorization` is on: do not use them.
- `GET /Sessions?activeWithinSeconds=N` → `SessionInfoDto[]`: `Id`, `UserId`, `UserName`,
  `DeviceName`, `Client`, `LastActivityDate`, `LastPlaybackCheckIn`, `SupportsRemoteControl`,
  `NowPlayingItem` (`Id`, `Name`, `SeriesName`, `ParentIndexNumber`, `IndexNumber`),
  `PlayState` (`PositionTicks`, `IsPaused`, `MediaSourceId`, `SubtitleStreamIndex`).
  `PositionTicks` only changes when the client reports progress: hence `PlaybackClock`.
- `GET /Items/{itemId}/PlaybackInfo?userId=` → `MediaSources[].MediaStreams[]` with `Index`, `Type`,
  `Language`, `Codec`, `DisplayTitle`, `IsTextSubtitleStream`, `IsForced`, `IsHearingImpaired`,
  `IsExternal`.
- `GET /Videos/{itemId}/{mediaSourceId}/Subtitles/{index}/Stream.js` → `{"TrackEvents": [{"Id",
  "Text", "StartPositionTicks", "EndPositionTicks"}]}` (`js` is mapped to the server's JSON writer;
  the server converts any text track, embedded or external).
- `POST /Sessions/{sessionId}/Playing/{command}` (`PlayPause`, `Pause`, `Unpause`, `Seek` with
  `?seekPositionTicks=`) → 204. 1 ms = 10,000 ticks.

## Design decisions already taken

- Stdlib `ThreadingHTTPServer` + `requests`, like jimaku-llm (no framework).
- One poller thread hits `/Sessions` every `POLL_INTERVAL_S` (1 s); the page polls `/api/state`
  every second and extrapolates locally with `performance.now()`.
- Session choice: most recent `LastActivityDate` among playing sessions, optional
  `JELLYFIN_USER` / `JELLYFIN_DEVICE` filters.
- Default track: `SUB_LANGS` order (`jpn,ja`), non-forced first, **non-ASS first** (jimaku-llm's
  `*.ja.ass` is a furigana layout, one positioned event per reading: unreadable as a transcript),
  then the track shown on the TV, then the first text track. Image tracks (PGS) are ignored.
- API: `GET /api/state`, `GET /api/cues?item=&index=` (current item only, 409 otherwise),
  `POST /api/command` (JSON only), `GET /healthz` (liveness, always 200), `GET /readyz`
  (503 if Jellyfin has not answered for `max(5 s, 3 × poll interval)`).
- Page: sticky header (title, device, track select, offset ±250 ms saved in localStorage,
  replay line, play/pause), transcript of all cues, current line centered and highlighted,
  manual scroll pauses auto-follow. Keys: Space play/pause, R replay line, `[` `]` offset.

## Remaining work, in order

Done: 1 (tests, 160 passing) and 2 (CI, plus a minimal `Dockerfile` / `.dockerignore` so the
`image` job has something to build). Step 3 still needs `docker-compose.yml` and `.env.example`.

1. **Tests** (`tests/`): `conftest.py` with a `FakeJellyfin` in-process HTTP server (port 0) that
   implements the 4 routes above, records each request and rejects a wrong `Authorization` header;
   a fake monotonic time. Cover:
   - `PlaybackClock`: extrapolation, new report re-anchors, stale report keeps extrapolating,
     pause/resume without a new report freezes/resumes from the estimate (no jump back).
   - `subtitles`: `clean_text` (ASS overrides, `\N`, `\h`, `<i>`, `<br/>`, entities, blank lines),
     `cues_from_events` (ticks → ms, drops blank, sorted), `subtitle_tracks` (drops PGS),
     `pick_track` (srt over ass, non-forced, language order, fallbacks, None).
   - `config`: required vars, langs parsing, interval floor, `repr` hides the key.
   - `Tracker`: idle, session choice and filters, tracks loaded once per item, state payload
     (title with S01E05), extrapolation, error + `ready()`, cues only for the current item,
     cue cache (one `Stream.js` request), command validation, remote-control check,
     `seekPositionTicks` conversion, API key never in any URL.
   - `server` (real HTTP via `make_server(..., port=0)`): static files + CSP header, path
     traversal → 404, `/api/cues` 400/409/200, `/api/command` 415/400/413/409/502/200,
     `/healthz`, `/readyz` 503 then 200.
2. **CI** `.github/workflows/ci.yml`: jobs `lint` (blocking `ruff check --output-format=github`
   + `ruff format --check`), `test` (pytest, Python 3.11 and 3.12), `image` (needs both; builds on
   PRs without pushing and smoke-tests `python -c "import companion.server"` in the image; pushes
   `ghcr.io/scharret/jimaku-companion` on `main` and `v*` tags, same metadata/cache setup as
   jimaku-llm). Copy `conventional-commits.yml` and `commitlint.config.mjs` from jimaku-llm.
3. **Packaging**: `Dockerfile` (python:3.12-slim, `requests==2.32.*`, uid 1000, `EXPOSE 8099`,
   `HEALTHCHECK CMD python -m companion.healthcheck`), `.dockerignore`, `docker-compose.yml`
   (API key in `.env` via `env_file`), `.env.example`.
4. **README**: what/why, diagram, quick start (create an API key in Dashboard → API Keys,
   warn it is admin-level), config table (`JELLYFIN_URL`, `JELLYFIN_API_KEY`, `JELLYFIN_USER`,
   `JELLYFIN_DEVICE`, `SUB_LANGS`, `POLL_INTERVAL_S`, `HOST`, `PORT`, `LOG_LEVEL`), shortcuts,
   sync accuracy, security notes, TrueNAS custom app hint.
5. **Check on the real setup** (Jellyfin on TrueNAS + Moonfin on the LG TV): how often Moonfin
   reports progress (sync quality), whether it sets `SupportsRemoteControl`, the language code of
   jimaku-llm's external `*.ja.srt` in Jellyfin (`jpn` vs `ja`), what `Text` looks like in
   `Stream.js` for ASS sources.
6. Delete this file, push `feat/initial-companion`, open the PR
   (`feat: second-screen subtitle transcript for Yomitan`).
