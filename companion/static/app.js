"use strict";

// Mirrors the subtitles playing on any Jellyfin client as plain text that Yomitan can scan.
// The server sends a position estimate every second; we extrapolate locally between polls.

const POLL_MS = 1000;
const OFFSET_STEP_MS = 250;
const SEEK_LEAD_MS = 300; // replay a line slightly before it starts
const SCROLL_KEYS = ["PageUp", "PageDown", "ArrowUp", "ArrowDown", "Home", "End"];

const $ = (id) => document.getElementById(id);
const els = {
  dot: $("dot"),
  title: $("title"),
  device: $("device"),
  track: $("track"),
  offset: $("offset"),
  offsetMinus: $("offset-minus"),
  offsetPlus: $("offset-plus"),
  replay: $("replay"),
  playpause: $("playpause"),
  transcript: $("transcript"),
  follow: $("follow"),
  banner: $("banner"),
};

let state = null; // last /api/state payload
let receivedAt = 0; // performance.now() when it arrived
let cues = [];
let cueKey = ""; // "<item>:<track>" of the cues on screen
let tracksKey = "";
let userTrack = null; // track picked in the dropdown...
let userTrackItem = null; // ...for this item only
let current = -1; // index of the highlighted cue
let follow = true;
let offsetMs = loadOffset();

function loadOffset() {
  try {
    return Number(localStorage.getItem("offsetMs")) || 0;
  } catch {
    return 0;
  }
}

function saveOffset() {
  try {
    localStorage.setItem("offsetMs", String(offsetMs));
  } catch {
    // Storage unavailable: the offset lives for this tab only.
  }
}

async function api(path, options) {
  const resp = await fetch(path, options);
  const body = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(body.error || `${path}: HTTP ${resp.status}`);
  return body;
}

function showBanner(message) {
  els.banner.textContent = message;
  els.banner.hidden = !message;
}

async function poll() {
  try {
    state = await api("/api/state");
    receivedAt = performance.now();
    renderHeader();
    await syncTrack();
    showBanner(state.error ? `Jellyfin: ${state.error}` : "");
  } catch (err) {
    showBanner(err.message);
  } finally {
    setTimeout(poll, POLL_MS);
  }
}

function renderHeader() {
  els.dot.className = `dot ${state.status}`;
  els.title.textContent = state.item ? state.item.title : "Waiting for playback…";
  const s = state.session;
  els.device.textContent = s ? [s.device, s.client, s.user].filter(Boolean).join(" · ") : "";
  const remote = Boolean(s && s.remote_control);
  for (const button of [els.playpause, els.replay]) {
    button.disabled = !remote;
    button.title = remote ? button.dataset.title : "This client does not accept remote control";
  }
  renderTrackOptions();
}

function renderTrackOptions() {
  const key = JSON.stringify([state.item && state.item.id, state.tracks]);
  if (key === tracksKey) return;
  tracksKey = key;
  els.track.replaceChildren(
    ...state.tracks.map((t) => {
      const option = document.createElement("option");
      option.value = String(t.index);
      option.textContent = t.title || `${t.language || "?"} (${t.codec})`;
      return option;
    }),
  );
  els.track.disabled = state.tracks.length === 0;
}

function selectedTrack() {
  if (!state || !state.item) return null;
  const picked = userTrackItem === state.item.id && state.tracks.some((t) => t.index === userTrack);
  return picked ? userTrack : state.default_track;
}

async function syncTrack() {
  const index = selectedTrack();
  if (index !== null) els.track.value = String(index);
  const key = index !== null ? `${state.item.id}:${index}` : "";
  if (key === cueKey) return;
  cueKey = key; // set before fetching: the next poll must not start the same fetch again
  if (!key) {
    setCues([]);
    return;
  }
  try {
    const data = await api(`/api/cues?item=${encodeURIComponent(state.item.id)}&index=${index}`);
    if (cueKey === key) setCues(data.cues);
  } catch (err) {
    cueKey = ""; // retry on the next poll
    throw err;
  }
}

function setCues(list) {
  cues = list;
  current = -1;
  const fragment = document.createDocumentFragment();
  list.forEach((cue, i) => {
    const row = document.createElement("div");
    row.className = "cue";
    row.dataset.index = String(i);
    const time = document.createElement("button");
    time.type = "button";
    time.className = "time";
    time.title = "Seek the TV to this line";
    time.textContent = formatTime(cue.start_ms);
    const text = document.createElement("span");
    text.className = "text";
    text.textContent = cue.text;
    row.append(time, text);
    fragment.append(row);
  });
  els.transcript.replaceChildren(fragment);
}

function formatTime(ms) {
  const total = Math.floor(ms / 1000);
  const h = Math.floor(total / 3600);
  const mmss = `${String(Math.floor((total % 3600) / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
  return h ? `${h}:${mmss}` : mmss;
}

// Subtitle time on screen: server estimate, plus local drift since it arrived, minus user offset.
function subtitleTimeMs() {
  if (!state || state.position_ms === null) return 0;
  const drift = state.status === "playing" ? performance.now() - receivedAt : 0;
  return state.position_ms + drift - offsetMs;
}

// Last cue that started at or before t (-1 if none). Cues are sorted by start time.
function cueIndexAt(t) {
  let lo = 0;
  let hi = cues.length - 1;
  let found = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (cues[mid].start_ms <= t) {
      found = mid;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  return found;
}

function rowAt(i) {
  return i >= 0 ? els.transcript.children[i] : null;
}

function tick() {
  if (cues.length) {
    const t = subtitleTimeMs();
    const index = cueIndexAt(t);
    if (index !== current) {
      els.transcript.querySelector(".cue.current")?.classList.remove("current", "gap");
      current = index;
      const row = rowAt(index);
      row?.classList.add("current");
      if (row && follow) row.scrollIntoView({ block: "center", behavior: "smooth" });
    }
    rowAt(current)?.classList.toggle("gap", current >= 0 && t >= cues[current].end_ms);
  }
  requestAnimationFrame(tick);
}

function stopFollowing() {
  follow = false;
  els.follow.hidden = false;
}

function setOffset(ms) {
  offsetMs = ms;
  saveOffset();
  els.offset.textContent = `${(ms / 1000).toFixed(2)} s`;
  current = -2; // force the highlight to be recomputed
}

async function command(name, positionMs) {
  const body = { command: name };
  if (positionMs !== undefined) body.position_ms = Math.max(0, Math.round(positionMs));
  try {
    await api("/api/command", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
  } catch (err) {
    showBanner(err.message);
  }
}

// A cue shows up when the media is at cue time + offset.
function seekToCue(i) {
  if (i >= 0) command("Seek", cues[i].start_ms + offsetMs - SEEK_LEAD_MS);
}

function onClick(button, action) {
  button.addEventListener("click", () => {
    button.blur(); // so Space does not "click" it again on top of our shortcut
    action();
  });
}

onClick(els.playpause, () => command("PlayPause"));
onClick(els.replay, () => seekToCue(current));
onClick(els.offsetMinus, () => setOffset(offsetMs - OFFSET_STEP_MS));
onClick(els.offsetPlus, () => setOffset(offsetMs + OFFSET_STEP_MS));
onClick(els.follow, () => {
  follow = true;
  els.follow.hidden = true;
  rowAt(current)?.scrollIntoView({ block: "center", behavior: "smooth" });
});

els.transcript.addEventListener("click", (e) => {
  const time = e.target.closest(".time");
  if (time) seekToCue(Number(time.parentElement.dataset.index));
});
els.transcript.addEventListener("wheel", stopFollowing, { passive: true });
els.transcript.addEventListener("touchmove", stopFollowing, { passive: true });

els.track.addEventListener("change", () => {
  userTrack = Number(els.track.value);
  userTrackItem = state && state.item ? state.item.id : null;
  syncTrack().catch((err) => showBanner(err.message));
});

document.addEventListener("keydown", (e) => {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.target instanceof Element && e.target.closest("select, input, textarea")) return;
  if (e.key === " ") {
    e.preventDefault();
    command("PlayPause");
  } else if (e.key === "r" || e.key === "R") {
    seekToCue(current);
  } else if (e.key === "[") {
    setOffset(offsetMs - OFFSET_STEP_MS);
  } else if (e.key === "]") {
    setOffset(offsetMs + OFFSET_STEP_MS);
  } else if (SCROLL_KEYS.includes(e.key)) {
    stopFollowing();
  }
});

setOffset(offsetMs);
poll();
requestAnimationFrame(tick);
