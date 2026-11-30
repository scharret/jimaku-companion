# CLAUDE.md

Guidance for Claude Code. If `HANDOFF.md` exists, read it first: it holds the current status and
the remaining work, and is deleted once the first PR is ready.

## Project

`jimaku-companion` is a second screen for Jellyfin: it follows whatever a Jellyfin client is
playing (Moonfin on a TV, Android TV, Apple TV, Roku...) and shows the current subtitles as a
scrolling transcript in a browser, as plain DOM text that **Yomitan** can scan. It pairs with
[jimaku-llm](https://github.com/scharret/jimaku-llm), which generates the `*.ja.srt` tracks.

Python >= 3.11, one runtime dependency (`requests`), stdlib HTTP server, vanilla JS page, no build step.

| file | role |
|---|---|
| `companion/config.py` | `Config` from env vars |
| `companion/jellyfin.py` | Jellyfin API client (sessions, playback info, subtitle events, playstate commands) |
| `companion/clock.py` | position estimate between client progress reports |
| `companion/subtitles.py` | text-track selection, Jellyfin events → clean cues |
| `companion/tracker.py` | background poller, state for the page, cue cache, remote commands |
| `companion/server.py` | JSON API, static files, `/healthz` (liveness), `/readyz` (readiness) |
| `companion/static/` | the page (`index.html`, `app.js`, `style.css`) |

## Commands

```bash
pip install requests pytest "ruff==0.16.*"
ruff check . && ruff format --check .
pytest -q
```

## Invariants (do not break)

- The Jellyfin **API key** goes in the `Authorization: MediaBrowser Token="..."` header, never in
  URLs or logs (`Config.__repr__` hides it). API keys are admin-level: the companion is LAN-only.
- The page can only read subtitles of the item **being played** (`Tracker.cues` checks it).
- `POST /api/command` only accepts `application/json` (CSRF guard) and a fixed command whitelist.
- Static files are served from a fixed whitelist, never by mapping URL paths to the filesystem.
- Transcript text stays real DOM text: no canvas, no `user-select: none`.
- Tests never talk to a real Jellyfin server: use the in-process fake.

## Style

- Small, readable functions; comments explain *why*. No new dependency without a reason.
- PEP 8 enforced by ruff (line length 99); lint is blocking in CI.
- Readability limits enforced by ruff too (`pyproject.toml`): complexity <= 8, <= 4 parameters,
  <= 10 branches, <= 4 returns, <= 30 statements per function, no commented-out code.
  When ruff flags a function, extract an operation worth naming or remove a concept; a
  `noqa` with a one-line reason is acceptable only when no coherent split exists.
- Code, comments, commits, PR titles and descriptions in **English**.

## Git and PRs

- Never push to `main`. One branch per change, based on `main`: `feat/…`, `fix/…`, `ci/…`, `docs/…`.
- [Conventional Commits](https://www.conventionalcommits.org/) for commits and PR titles.
  PRs are squash-merged, so the PR title becomes the commit on `main`.
- Every bug fix comes with a test that fails without the fix.
- Never merge, never approve: the owner reviews and merges.
