"use strict";
const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const S = {page: "dash", pid: "", tab: "scenes", state: null, view: null, choices: null, settings: null, engines: null, setup: null, prompts: null, sel: "", draft: {}, html: ""};
const STAGES = {new: "New", script: "Writing", review_script: "Check the script", images: "Drawing", gemini: "Needs pictures", review_images: "Check the pictures", clips: "Making clips", film: "Editing", done: "Finished", stuck: "Needs you"};
const KINDS = ["ollama", "freevideo", "comfy", "kokoro", "ltx", "fasth3", "vulkan", "model"];
const isDeck = o => o && o.kind === "slides";
const REMOTE = !!document.documentElement.dataset.remote;          // a phone or another computer
const main = $("#main"), dlg = $("#dlg");

async function api(name, body = {}) {
  let r;
  try { r = await fetch("/api/" + name, {method: "POST", headers: {"X-Studio": "1", "Content-Type": "application/json"}, body: JSON.stringify(body)}); }
  catch { throw new Error(REMOTE ? "The computer can't be reached. Is Adatech AI Gen open there, and are you on the same Wi-Fi?" : "The app has closed. Open Adatech AI Gen again."); }
  const v = await r.json();
  if (v.sign_in) location.reload();
  if (!r.ok) throw new Error(v.error || "Something went wrong.");
  return v;
}
async function send(kind, target, file, name) {
  const q = new URLSearchParams({id: S.pid, kind, target, name: name || file.name || "picture.png"});
  const r = await fetch("/api/upload?" + q, {method: "POST", headers: {"X-Studio": "1"}, body: file});
  const v = await r.json();
  if (!r.ok) throw new Error(v.error);
  return v;
}
let toastT;
function toast(t, bad) { const e = $("#toast"); e.textContent = t; e.className = "on" + (bad ? " bad" : ""); clearTimeout(toastT); toastT = setTimeout(() => e.className = "", bad ? 8000 : 2800); }
async function copy(text, say = "Copied") {
  try { await navigator.clipboard.writeText(text); }
  catch { const t = document.createElement("textarea"); t.value = text; (dlg.open ? dlg : document.body).append(t); t.select(); document.execCommand("copy"); t.remove(); }
  toast(say);
}
function pick(accept, multiple = false) {
  return new Promise(ok => { const p = $("#picker"); p.accept = accept; p.multiple = multiple; p.value = ""; p.onchange = () => ok([...p.files]); p.click(); });
}
const media = f => `/media/${S.pid}/${f.split("/").map(encodeURIComponent).join("/")}`;
const pct = v => Math.round(100 * v);
const span = s => s < 90 ? "about a minute" : s < 5400 ? `about ${Math.round(s / 60)} minutes` : `about ${(s / 3600).toFixed(s < 36000 ? 1 : 0)} hours`;
const clock = s => `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}`;
const opt = (rows, now) => rows.map(([v, t]) => `<option value="${esc(v)}"${v === now ? " selected" : ""}>${esc(t)}</option>`).join("");
const bar = j => `<div class="bar${j.progress ? "" : " wait"}" role="progressbar" aria-valuemin="0" aria-valuemax="100" ${j.progress ? `aria-valuenow="${pct(j.progress)}"` : ""}><i style="width:${pct(j.progress)}%"></i></div>`;
const short = s => s < 60 ? `${Math.max(5, Math.round(s / 5) * 5)} s` : s < 5400 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} h`;
const ends = s => new Date(Date.now() + 1000 * s).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"});
// how far a job is and how long it still needs, in words
const pace = j => [j.progress ? `${pct(j.progress)}%` : "", j.left ? `${short(j.left)} left` : ""].filter(Boolean).join(", ");
const live = j => j.status === "queued" || j.status === "running";

// ---- pages ------------------------------------------------------------------------------------------------------
function projectCards(rows) {
  return `<div class="pgrid">${rows.map(p => `<button class="pcard" data-open="${p.id}"><div class="th" style="${p.thumb ? `background-image:url('/media/${p.id}/${esc(p.thumb)}')` : ""}"><span class="pill ${p.stage === "done" ? "ok" : /review|gemini|stuck/.test(p.stage) ? "warn" : "acc"}">${STAGES[p.stage]}</span></div>
   <div class="bd"><b>${esc(p.title)}</b><span class="mut small">${p.shots ? `${p.scenes} ${p.scenes === 1 ? "scene" : "scenes"}, ${p.images}/${p.shots} pictures, ${p.clips} clips` : "No script yet"}</span>${p.forecast && p.stage !== "done" ? `${bar({progress: p.forecast.done})}<span class="mut small">${filmPace(p.forecast, true)}</span>` : ""}</div></button>`).join("")}</div>`;
}
const filmPace = (f, brief) => `${pct(f.done)}%${f.left > 5 ? `, ${brief ? "" : "about "}${short(f.left)} left` : ""}`;
function filmBar(p, v, busy) {
  const f = v.forecast;
  if (!f || p.stage === "done" || !(p.scenes.length || busy.length)) return "";
  const going = busy.some(j => j.status === "running"), names = {script: "script", pictures: "pictures", clips: "clips", film: "putting it together"};
  const rest = Object.entries(f.parts).filter(([, s]) => s > 5).map(([k, s]) => `${names[k]} ${short(s)}`);
  return `<div class="whole"><div class="row"><b class="grow">Whole project: ${filmPace(f)}</b>${going && f.left > 30 ? `<span class="small">Ready around ${ends(f.left)}</span>` : ""}</div>${bar({progress: f.done || 0.004})}
   <div class="small mut">${rest.length ? `Still to do: ${rest.join(", ")}.` : ""}${f.measured ? "" : " A first guess. It gets exact once this computer has made a few."}${going ? "" : " Time you spend checking isn't counted."}</div></div>`;
}
function setupBanner() {
  const e = S.engines;
  if (!e) return "";
  const busy = S.state.jobs.find(j => live(j) && KINDS.includes(j.kind));
  if (busy) return `<div class="notice"><div class="grow"><b>${esc(busy.title)}</b><div class="small mut">${esc(busy.note)}</div>${bar(busy)}</div><span class="small pace">${pace(busy)}</span><button class="sm" data-go="setup">Open Setup</button></div>`;
  const s = S.settings, need = [];
  if (s && s.director === "ollama" && !e.ollama.models.length && !e.ollama.installed) need.push("the AI director");
  if (/full|comfy|vulkan/.test(e.hardware.level) && !e.clips) need.push("the video engine");
  if (!need.length) return "";
  return `<div class="notice"><div class="grow"><b>Finish setting up</b><div class="small mut">Not installed yet: ${need.join(" and ")}. The computer picks what suits it.</div></div><button class="acc" data-go="models">Install the models</button></div>`;
}
const pages = {
  dash() {
    const st = S.state, jobs = st.jobs.filter(j => j.status === "running");
    return `${updateNotice()}${REMOTE ? phoneUpdate() : ""}${setupBanner()}<div class="hero">${kindSwitch()}<h1>${isDeck(S.draft.options) ? "What should the presentation explain?" : "What's your movie about?"}</h1><textarea id="quick" aria-label="${isDeck(S.draft.options) ? "Your topic or notes" : "Your story"}" placeholder="${isDeck(S.draft.options) ? DECK_HINT : `Emeka loses his job. His girlfriend Linda leaves him for a rich chief, not knowing the house she lives in is in Emeka's name...`}">${esc(S.draft.story)}</textarea>
     <div class="row" style="margin-top:12px"><button class="acc big" data-do="quick">Continue</button>${isDeck(S.draft.options) ? `<button class="big ghost" data-do="openDoc" data-to="quick">Open a document</button>` : `<button class="big ghost" data-go="find">Get a story</button>`}</div></div>
     ${st.projects.length ? "" : `<div class="notice"><div class="grow"><b>New here?</b><div class="small mut">A one-minute tour shows where everything is.</div></div><button data-do="tour">Show me around</button><button class="ghost" data-go="learn">Read the guide</button></div>`}
     ${jobs.length ? `<div class="card"><h2>Working now</h2>${jobs.map(jobRow).join("")}</div>` : ""}
     <div class="head" style="margin-bottom:12px"><h2 style="margin:0">Recent projects</h2>${st.projects.length > 8 ? `<button class="sm ghost" data-go="projects">See all</button>` : ""}</div>
     ${st.projects.length ? projectCards(st.projects.slice(0, 8)) : `<div class="empty"><b>Nothing here yet</b>Write a story or a topic above to make the first one.</div>`}${madeHere()}`;
  },
  projects() {
    const p = S.state.projects;
    return `<div class="head"><h1>Projects</h1><button class="acc" data-go="new">New</button></div>${p.length ? projectCards(p) : `<div class="empty"><b>No movies yet</b><button class="acc" data-go="new">Make the first one</button></div>`}`;
  },
  new() {
    const o = {...S.choices.options, ...S.draft.options};
    if (isDeck(o)) return `<div class="head"><h1>New presentation</h1>${kindSwitch()}</div><form id="newForm"><div class="card"><label class="f" for="n-story" style="margin-top:0">Your topic or notes</label>
     <textarea id="n-story" class="story" name="story" required placeholder="${DECK_HINT}">${esc(S.draft.story)}</textarea>
     <div class="row"><button type="button" class="sm" data-do="openDoc" data-to="n-story">Open a document</button><span class="small mut">Word or text. Numbers in your notes can become charts.</span></div>
     <label class="f" for="n-title">Title</label><input id="n-title" name="title" placeholder="Leave empty and the AI chooses one" value="${esc(S.draft.title)}"></div>
     <div class="card"><h2>Look and sound</h2>${optionFields(o)}</div>
     <div class="row end"><button type="button" data-do="create" data-auto="0">Save without starting</button><button class="acc big" type="button" data-do="create" data-auto="1">Make the presentation</button></div></form>`;
    return `<div class="head"><h1>New movie</h1>${kindSwitch()}</div><form id="newForm"><div class="card"><label class="f" for="n-story" style="margin-top:0">Your story</label>
     <textarea id="n-story" class="story" name="story" required placeholder="One paragraph is enough. Say who is in it, what goes wrong and how it ends.">${esc(S.draft.story)}</textarea>
     <div class="row"><button type="button" class="sm" data-do="openDoc" data-to="n-story">Open a document</button><span class="small mut">Word or text</span></div>
     <label class="f" for="n-title">Title</label><input id="n-title" name="title" placeholder="Leave empty and the director chooses one" value="${esc(S.draft.title)}"></div>
     <div class="card"><h2>Look and sound</h2>${optionFields(o)}</div>
     <div class="row end"><button type="button" data-do="create" data-auto="0">Save without starting</button><button class="acc big" type="button" data-do="create" data-auto="1">Make the movie</button></div></form>`;
  },
  queue() {
    const j = [...S.state.jobs].reverse(), a = j.filter(live).reverse(), d = j.filter(x => !live(x)).slice(0, 40);
    const off = S.state.paused;
    return `<div class="head"><h1>Queue</h1><div class="row">${d.length ? `<button class="ghost" data-do="clearQueue">Clear finished</button>` : ""}<button class="${off ? "acc" : ""}" data-do="pauseQueue" data-op="${off ? "resume" : "pause"}">${off ? "Go on" : "Pause"}</button></div></div>${off ? `<div class="notice"><div class="grow"><b>The queue is paused</b><div class="small mut">Downloads go on. Press Go on to continue with your films.</div></div></div>` : ""}<div class="card">${a.length ? a.map(jobRow).join("") : `<p class="mut">Nothing is waiting.</p>`}</div>${d.length ? `<div class="card"><h2>Finished</h2>${d.map(jobRow).join("")}</div>` : ""}`;
  },
  find: findPage, learn: learnPage, models: modelsPage, setup: setupPage, settings: settingsPage, project: projectPage
};
function jobRow(j) {
  const film = S.state.projects.find(p => p.id === j.pid), k = {done: "ok", failed: "bad", running: "warn"}[j.status] || "";
  return `<div class="item"><span class="dot ${k}"></span><div class="grow"><b>${esc(j.title)}</b> <span class="mut small">${esc(film ? film.title : "")}</span>
   ${j.status === "running" ? bar(j) : ""}<div class="small ${j.error ? "err" : "mut"}">${esc(j.error || j.note || {queued: j.wait > 20 ? `Starts in about ${short(j.wait)}` : "Waiting", cancelled: "Stopped", done: "Done"}[j.status] || "")}</div></div>
   ${j.status === "running" && pace(j) ? `<span class="small pace">${pace(j)}</span>` : j.status === "queued" && j.left ? `<span class="mut small pace">Takes ${short(j.left)}</span>` : ""}
   ${j.status === "queued" && S.page === "queue" && S.state.jobs.some(x => x !== j && x.status === "queued" && x.lane === j.lane && x.added < j.added) ? `<button class="sm ghost" data-do="firstJob" data-id="${j.id}">Do this next</button>` : ""}${/failed|cancelled/.test(j.status) && S.page === "queue" ? `<button class="sm" data-do="retryJob" data-id="${j.id}">Try again</button>` : ""}
   ${live(j) ? `<button class="sm" data-do="cancel" data-id="${j.id}">Stop</button>` : j.status === "done" && j.ended > j.started ? `<span class="mut small">${clock(j.ended - j.started)}</span>` : ""}</div>`;
}

const DECK_HINT = "How to save money on a small income. Three habits: save first, buy together, avoid quick loans. For market women in Kaduna.";
const kindSwitch = () => `<div class="switch" role="group" aria-label="What to make"><button type="button" data-do="kind" data-id="movie" class="${isDeck(S.draft.options) ? "" : "on"}" aria-pressed="${!isDeck(S.draft.options)}">Movie</button><button type="button" data-do="kind" data-id="slides" class="${isDeck(S.draft.options) ? "on" : ""}" aria-pressed="${isDeck(S.draft.options)}">Presentation</button></div>`;
const theme = o => S.choices.themes[o.theme] || S.choices.themes.night;
function deckFields(o, sel, chk) {
  const styles = Object.entries(S.choices.styles), mins = [["1", "Summary, about 1 minute"], ["3", "Normal, about 3 minutes"], ["8", "Long, about 8 minutes"], ["15", "Lesson, about 15 minutes"], ["30", "Course, about 30 minutes"]];
  if (!mins.some(m => +m[0] === o.minutes)) mins.push([String(o.minutes), `${o.minutes} minutes`]);
  return `<div class="cols">${sel("minutes", "Length", mins)}${sel("theme", "Colours", Object.entries(S.choices.themes).map(([k, v]) => [k, v[0]]))}
   ${sel("style", "Pictures look like", [...styles.filter(x => /^slide/.test(x[0])), ...styles.filter(x => !/^slide/.test(x[0]))])}
   ${sel("drawn_by", "Who makes the pictures", [["auto", "This app"], ["hand", "I bring them (Gemini, my photos)"], ["none", "No pictures, words only (fastest)"]])}
   ${sel("aspect", "Shape", [["16:9", "Wide 16:9 (screen, YouTube)"], ["9:16", "Tall 9:16 (TikTok, Reels)"], ["1:1", "Square 1:1"]])}
   ${sel("export", "Finished video", [["1080p", "1080p"], ["720p", "720p"]])}
   <div><label class="f" for="o-presenter">Presented by</label><input id="o-presenter" data-opt="presenter" placeholder="Your name (optional)" value="${esc(o.presenter)}"></div>
   <div><label class="f" for="o-language">Language</label><input id="o-language" data-opt="language" value="${esc(o.language)}"></div>
   ${sel("narrator_voice", "Voice", Object.entries(S.choices.voices))}
   ${o.moving ? sel("quality", "Clip quality", [["draft", "Draft, fastest"], ["balanced", "Balanced"], ["quality", "High, slowest"]]) : ""}</div>
   <div class="themes">${Object.entries(S.choices.themes).map(([k, t]) => `<button type="button" data-do="theme" data-id="${k}" class="${k === o.theme ? "on" : ""}" style="background:#${t[1]};color:#${t[2]}"><i style="background:#${t[4]}"></i>${t[0]}</button>`).join("")}</div>
   ${o.style === "custom" ? `<label class="f" for="o-style_text">Describe your style</label><textarea id="o-style_text" data-opt="style_text">${esc(o.style_text)}</textarea>` : ""}
   <div class="cols" style="margin-top:8px"><div>${chk("moving", "Bring the pictures to life with AI clips (much slower)")}${chk("subtitles", "Subtitles")}</div>
   <div>${chk("approve_script", "Let me check the slides first")}${chk("approve_images", "Let me check the pictures before the video is made")}</div></div>
   <p class="mut small">Words, charts and pictures move in as the voice explains them. You also get a PowerPoint file.</p>`;
}
function optionFields(o) {
  const sel = (k, name, rows) => `<div><label class="f" for="o-${k}">${name}</label><select id="o-${k}" data-opt="${k}">${opt(rows, String(o[k]))}</select></div>`;
  const chk = (k, t) => `<label class="c"><input type="checkbox" data-opt="${k}"${o[k] ? " checked" : ""}><span>${t}</span></label>`;
  if (isDeck(o)) return deckFields(o, sel, chk);
  const mins = [0.5, 1, 2, 3, 5, 8, 10, 15, 20, 30, 45, 60].map(m => [String(m), m < 1 ? "30 seconds" : m === 1 ? "1 minute" : `${m} minutes`]);
  if (!mins.some(m => +m[0] === o.minutes)) mins.push([String(o.minutes), `${o.minutes} minutes`]);
  return `<div class="cols">${sel("style", "Style", Object.entries(S.choices.styles).filter(x => !/^slide/.test(x[0]) || x[0] === o.style))}
   ${sel("minutes", "Length", mins)}${sel("aspect", "Shape", [["16:9", "Wide 16:9 (YouTube)"], ["9:16", "Tall 9:16 (TikTok, Reels)"], ["1:1", "Square 1:1"]])}
   ${sel("quality", "Clip quality", [["draft", "Draft, fastest"], ["balanced", "Balanced"], ["quality", "High, slowest"]])}
   ${sel("budget", "Time for making clips", [["0", "As long as it takes"], ["30", "About 30 minutes"], ["60", "About 1 hour"], ["120", "About 2 hours"], ["480", "Overnight, 8 hours"]])}
   ${sel("drawn_by", "Who makes the pictures", [["auto", "This app"], ["hand", "I bring them (faster)"]])}
   ${sel("pictures", "How many pictures", [["all", "One for every shot"], ["few", "Fewer, shots carry on (faster)"]])}
   ${sel("export", "Finished film", [["1080p", "1080p"], ["720p", "720p"]])}
   <div><label class="f" for="o-language">Spoken language</label><input id="o-language" data-opt="language" value="${esc(o.language)}"></div>
   <div><label class="f" for="o-accent">Accent</label><input id="o-accent" data-opt="accent" value="${esc(o.accent)}"></div>
   ${sel("sound", "Character voices", [["model", "Spoken in the video, lips match"], ["kokoro", "Kokoro voices, lips don't match"], ["silent", "No voices"]])}
   ${sel("narrator_voice", "Narrator", Object.entries(S.choices.voices))}</div>
   <details class="small"><summary>What makes it faster?</summary><ul class="mut"><li><b>I bring them:</b> make the pictures free in Gemini and paste them in. The graphics card then only makes clips.</li><li><b>Fewer pictures:</b> when the same people stay on screen, the next shot starts from the last frame of the one before.</li><li><b>Time for making clips:</b> shots where people talk are animated first. What doesn't fit becomes a moving picture.</li></ul></details>
   ${o.style === "custom" ? `<label class="f" for="o-style_text">Describe your style</label><textarea id="o-style_text" data-opt="style_text">${esc(o.style_text)}</textarea>` : ""}
   <div class="cols" style="margin-top:8px"><div>${chk("narration", "A narrator tells the story between lines")}${chk("subtitles", "Subtitles")}${chk("title_card", "Title and end card")}</div>
   <div>${chk("approve_script", "Let me check the script first")}${chk("approve_images", "Let me check the pictures before clips are made")}${chk("same_voices", "Keep each character's voice the same (slower)")}</div></div>`;
}
function readOptions(root) {
  const o = {};
  for (const e of $$("[data-opt]", root)) o[e.dataset.opt] = e.type === "checkbox" ? e.checked : /minutes|budget/.test(e.dataset.opt) ? +e.value : e.type === "range" ? +e.value : e.value;
  return o;
}

// ---- one project ------------------------------------------------------------------------------------------------
function projectPage() {
  const v = S.view;
  if (!v || v.project.id !== S.pid) return `<p class="mut">Opening…</p>`;
  const p = v.project, deck = isDeck(p.options), shots = p.scenes.flatMap(s => s.shots), busy = v.jobs.filter(live), n = f => shots.filter(f).length;
  const made = [p.scenes.length && p.scenes.every(s => s.shots.length) && (p.script_ok || !p.options.approve_script), shots.length && (!n(s => !s.image) || p.options.drawn_by === "none"), ...(deck && !n(s => s.animate) ? [] : [shots.length && !n(s => s.animate && !s.clip)]), p.films.length];
  const now = made.findIndex(x => !x), word = deck ? "Slides" : "Shots", tabs = [["story", deck ? "Topic" : "Story"], ...(deck ? [] : [["cast", p.characters.length ? `Cast (${p.characters.length})` : "Cast"]]), ["scenes", shots.length ? `${word} (${shots.length})` : word], ["gemini", "Gemini pictures"], ["film", deck ? "Video and PowerPoint" : "Film"], ["options", "Options"]];
  const steps = [[deck ? "Slides" : "Script", p.scenes.length ? `${p.scenes.filter(s => s.shots.length).length} of ${p.scenes.length} ${deck ? "parts" : "scenes"}` : "Not written"], ["Pictures", p.options.drawn_by === "none" ? "Not used" : shots.length ? `${n(s => s.image)} of ${shots.length}` : ""], ...(deck && !n(s => s.animate) ? [] : [["Clips", shots.length ? `${n(s => s.clip)} of ${n(s => s.animate)}` : ""]]), [deck ? "Video" : "Film", p.films.length ? "Ready" : ""]];
  let act = "";
  if (p.stage === "review_script") act = `<div class="notice"><div class="grow"><b>Check the ${deck ? "slides" : "script"}</b><div class="small mut">Change anything you like, then continue.${p.options.drawn_by === "none" ? "" : " Pictures come next."}</div></div><button class="go" data-do="approve" data-what="script">${p.options.drawn_by === "none" ? "Approve and make the video" : p.options.drawn_by === "hand" ? "Approve and bring pictures" : "Approve and draw pictures"}</button></div>`;
  else if (p.stage === "review_images") act = `<div class="notice"><div class="grow"><b>Check the pictures</b><div class="small mut">Redraw or replace any you don't like.${deck && !n(s => s.animate) ? "" : ` Clips take the longest${v.estimate.seconds ? `: ${span(v.estimate.seconds)} for this film${v.estimate.measured ? "" : " (a rough guess until the first clips are done)"}` : ""}.`}</div></div><button class="go" data-do="approve" data-what="images">${deck && !n(s => s.animate) ? "Approve and make the video" : "Approve and make clips"}</button></div>`;
  else if (p.notice) act = `<div class="notice ${/stuck/.test(p.stage) || /stopped|couldn't/.test(p.notice) ? "bad" : ""}"><div class="grow">${esc(p.notice)}</div>${p.stage === "gemini" && S.tab !== "gemini" ? `<button class="sm acc" data-tab="gemini">Open Gemini pictures</button>` : /Setup/.test(p.notice) ? `<button class="sm" data-go="setup">Open Setup</button>` : ""}</div>`;
  const run = busy.find(j => j.status === "running") || busy[0];
  return `<div class="head"><div class="grow"><button class="link" data-go="projects">Projects</button><h1>${esc(p.title || (deck ? "Untitled presentation" : "Untitled movie"))}</h1><p>${esc(p.logline)}</p></div>
    <div class="row">${busy.length ? `<button data-do="stop">Stop</button>` : p.stage !== "done" && !/review/.test(p.stage) ? `<button class="acc" data-do="autopilot">${p.scenes.length ? "Carry on" : "Start"} automatically</button>` : ""}${REMOTE ? "" : `<button class="ghost" data-do="folder">Show files</button>`}<button class="ghost del" data-do="deleteProject">Delete</button></div></div>
   <div class="card"><div class="steps" style="--n:${steps.length}">${steps.map(([t, d], i) => `<div class="step ${made[i] ? "done" : i === now ? "now" : ""}"><b>${t}</b><span class="mut small">${d || "&nbsp;"}</span></div>`).join("")}</div>${filmBar(p, v, busy)}
   ${run ? `<div style="margin-top:12px" class="small"><b>${esc(run.title)}</b> <span class="mut">${esc(run.note)}${busy.length > 1 ? `, ${busy.length - 1} more waiting` : ""}</span>${bar(run)}<div class="mut">${pace(run)}</div></div>` : ""}</div>${act}
   <div class="tabs" role="tablist">${tabs.map(([k, t]) => `<button role="tab" data-tab="${k}" class="${S.tab === k ? "on" : ""}" aria-selected="${S.tab === k}">${t}</button>`).join("")}</div>${tabsHtml[S.tab](p, v)}`;
}
const who = (p, id) => (p.characters.find(c => c.id === id) || {name: "?"}).name;
const working = (v, id) => v.jobs.find(j => live(j) && j.target === id);
const tabsHtml = {
  story: p => `<div class="card"><label class="f" for="p-title" style="margin-top:0">Title</label><input id="p-title" value="${esc(p.title)}"><label class="f" for="p-story">${isDeck(p.options) ? "Topic or notes" : "Story"}</label><textarea id="p-story" class="story">${esc(p.story)}</textarea>
    <div class="row" style="margin-top:12px"><button data-do="saveStory">Save</button><button data-do="rewrite">${isDeck(p.options) ? (p.scenes.length ? "Write the slides again" : "Write the slides") : p.scenes.length ? "Write the script again" : "Write the script"}</button></div></div>
    <div class="card"><h2>Use Gemini or another chatbot as the writer</h2><p class="mut">Copy the instructions into ChatGPT, Gemini or Claude, then paste its whole answer here.</p>
    <div class="row" style="margin:10px 0"><button data-do="handoff">Copy instructions</button></div><textarea id="paste" aria-label="The chatbot's answer" placeholder="Paste the answer here"></textarea><div class="row" style="margin-top:10px"><button data-do="importScript">Use this answer</button></div></div>
    ${p.scenes.length ? `<div class="card"><h2>${isDeck(p.options) ? "All words on one page" : "Screenplay"}</h2><div class="row"><button data-do="screenplay">Read it</button></div></div>` : ""}`,
  cast: (p, v) => p.characters.length ? `<div class="row" style="margin-bottom:14px"><button data-do="make" data-what="cast">Draw everyone missing</button></div><div class="cast">${p.characters.map(c => `<div class="shot"><button class="pic" data-do="see" data-file="${esc(c.image)}" ${c.image ? "" : "disabled"}>${c.image ? `<img src="${media(c.image)}" alt="${esc(c.name)}">` : working(v, c.id) ? "Drawing…" : "No picture yet"}</button>
     <div class="tx"><b>${esc(c.name)}</b><span class="mut">${esc(c.role)}</span><span>${esc([c.look, c.clothes].filter(Boolean).map(t => t.replace(/[.\s]+$/, "")).join(". "))}.</span><span class="mut small">${esc(S.choices.voices[c.voice_id] || "")}${c.voice_file ? ", has a voice sample" : ""}</span>
     <div class="acts"><button class="sm" data-do="editCast" data-id="${c.id}">Edit</button><button class="sm" data-do="one" data-what="cast" data-id="${c.id}">${c.image ? "Redraw" : "Draw"}</button><button class="sm" data-do="own" data-id="${c.id}">Use my picture</button><button class="sm" data-do="tryVoice" data-id="${c.id}">Hear voice</button></div></div></div>`).join("")}</div>` : none(),
  scenes: (p, v) => p.scenes.length ? `<div class="row" style="margin-bottom:14px"><button data-do="make" data-what="images">Draw missing pictures</button>${!isDeck(p.options) || p.options.moving ? `<button data-do="make" data-what="clips">Make missing clips</button>` : ""}</div>` + p.scenes.map((s, i) => `<div class="card"><div class="row top"><div class="grow"><h2 style="margin-bottom:2px">${isDeck(p.options) ? "Part" : "Scene"} ${i + 1}: ${esc(s.title)}</h2><p class="mut small">${isDeck(p.options) ? "" : `${esc((p.locations.find(l => l.id === s.location) || {}).name)}, ${esc(s.time)}. `}${esc(s.summary)}</p></div>
     ${isDeck(p.options) ? "" : `<button class="sm" data-do="editScene" data-id="${s.id}">Edit scene</button>`}<button class="sm" data-do="rewriteScene" data-id="${s.id}">Rewrite</button><button class="sm" data-do="addShot" data-id="${s.id}">${isDeck(p.options) ? "Add slide" : "Add shot"}</button></div>
     ${s.shots.length ? `<div class="shots" style="margin-top:12px">${s.shots.map(x => shotCard(p, v, x)).join("")}</div>` : `<p class="mut">${working(v, s.id) ? "Writing…" : "Nothing here yet."}</p>`}</div>`).join("") : none(),
  gemini: geminiTab, film: filmTab,
  options: p => `<div class="card">${optionFields(p.options)}<div class="row" style="margin-top:14px"><button class="acc" data-do="saveOptions">Save options</button></div><p class="mut small">Pictures and clips that are already made stay as they are.</p></div>`
};
const none = () => `<div class="empty"><b>${isDeck(proj().options) ? "No slides yet" : "No script yet"}</b><button class="acc" data-do="autopilot">Write it for me</button></div>`;
function slideCard(p, v, x) {
  const j = working(v, x.id), bad = (p.failed || {})[x.id], d = x.slide, t = theme(p.options), full = /cover|end|quote|picture/.test(d.layout), top = Math.max(1, ...d.bars.map(b => b.value));
  const words = `${d.layout === "number" ? `<b class="big" style="color:#${t[4]}">${esc(d.number)}</b>` : ""}<b>${esc(d.heading)}</b>${d.layout === "chart" ? d.bars.map(b => `<span class="b">${esc(b.label)}<i style="width:${100 * b.value / top}%;background:#${t[4]}"></i></span>`).join("") : d.points.map(q => `<span>${esc(q)}</span>`).join("")}`;
  return `<div class="shot"><button class="pic slide ${full ? "full" : ""} ${d.layout}" data-do="editSlide" data-id="${x.id}" aria-label="Edit slide: ${esc(d.heading)}" style="background-color:#${t[1]};color:#${t[2]}">${x.image ? `<img loading="lazy" src="${media(x.image)}" alt="">` : ""}<span class="w">${words}</span>${j ? `<span class="pill acc">${j.status === "running" ? `${pct(j.progress)}%` : "waiting"}</span>` : ""}</button>
   <div class="tx"><span class="mut small">${esc(S.choices.layouts[d.layout])}, ${Math.round(x.seconds)} s${x.image || p.options.drawn_by === "none" ? "" : ", no picture yet"}</span><span class="line">${esc(x.narration)}</span>${bad ? `<span class="err small">${esc(bad)}</span>` : ""}
   <div class="acts"><button class="sm" data-do="editSlide" data-id="${x.id}">Edit</button><button class="sm" data-do="one" data-what="images" data-id="${x.id}">${x.image ? "Redraw" : "Draw"}</button><button class="sm" data-do="own" data-id="${x.id}">Use my picture</button>${x.image ? `<button class="sm" data-do="versions" data-id="${x.id}">Versions</button>` : ""}${x.image && p.options.moving ? `<button class="sm" data-do="one" data-what="clips" data-id="${x.id}">${x.clip ? "Remake clip" : "Make clip"}</button>` : ""}</div></div></div>`;
}
function shotCard(p, v, x) {
  if (x.slide) return slideCard(p, v, x);
  const j = working(v, x.id), bad = (p.failed || {})[x.id];
  return `<div class="shot"><button class="pic" data-do="see" data-file="${esc(x.clip || x.image)}" ${x.image ? "" : "disabled"}>${x.image ? `<img loading="lazy" src="${media(x.image)}" alt="${esc(x.label)}">` : j ? "" : x.follows ? "Carries on from the shot before" : "No picture yet"}<span class="pill ${j ? "acc" : x.clip_kind === "ai" ? "ok" : ""}">${x.label}${j ? (j.status === "running" ? ` ${pct(j.progress)}%` : " waiting") : x.clip ? (x.clip_kind === "ai" ? " clip" : " moving still") : ""}</span></button>
   <div class="tx"><span class="mut small">${esc(x.framing)}, ${esc(x.camera)}, ${x.seconds.toFixed(1)} s${x.animate ? "" : x.cut_for_time ? ", still to save time" : ", still"}</span><span>${esc(x.action || x.picture)}</span>
   ${x.lines.map(l => `<span class="line"><b>${esc(who(p, l.speaker))}</b> ${esc(l.text)}</span>`).join("")}${x.narration ? `<span class="line"><b>Narrator</b> ${esc(x.narration)}</span>` : ""}${bad ? `<span class="err small">${esc(bad)}</span>` : ""}
   <div class="acts"><button class="sm" data-do="editShot" data-id="${x.id}">Edit</button><button class="sm" data-do="one" data-what="images" data-id="${x.id}">${x.image ? "Redraw" : "Draw"}</button><button class="sm" data-do="own" data-id="${x.id}">Use my picture</button>${x.image ? `<button class="sm" data-do="versions" data-id="${x.id}">Versions</button><button class="sm" data-do="one" data-what="clips" data-id="${x.id}">${x.clip ? "Remake clip" : "Make clip"}</button>` : ""}</div></div></div>`;
}
function geminiTab(p) {
  if (!p.scenes.length) return none();
  if (!S.prompts) { api("prompts", {id: S.pid}).then(r => { S.prompts = r.prompts; draw(true); }).catch(e => toast(e.message, 1)); return `<p class="mut">Loading prompts…</p>`; }
  const left = S.prompts.filter(r => !r.image).length, rows = S.missing ? S.prompts.filter(r => !r.image) : S.prompts;
  return `<div class="card"><ol style="margin:0 0 12px;padding-left:20px"><li>Copy a prompt and paste it into Gemini. Where faces are shown, add those pictures too so people look the same.</li><li>In Gemini, copy or download the picture.</li><li>Come back and press Ctrl+V. It goes to the outlined row. You can also drop files on a row.</li></ol>
   <div class="row"><a class="btn" href="https://gemini.google.com/app" target="_blank" rel="noopener">Open Gemini</a><button data-do="copyAll">Copy all prompts</button><button data-do="bulk">Add many pictures</button><label class="c" style="margin:0"><input type="checkbox" data-do="missing"${S.missing ? " checked" : ""}>Only missing</label><span class="mut">${left ? `${left} pictures to go` : "All pictures are here"}</span></div>
   <p class="mut small">Files named like S01_SH02 find their own shot. Others fill the empty rows in order.</p></div>
   ${rows.map(r => `<div class="gem ${r.id === S.sel ? "sel" : ""}" data-row="${r.id}"><button class="drop" data-do="own" data-id="${r.id}">${r.image ? `<img src="${media(r.image)}" alt="">` : `<span>Drop, paste or click to choose</span>`}</button>
    <div class="grow"><div class="row"><b>${esc(r.kind === "cast" ? r.title : r.label)}</b><span class="mut small">${r.kind === "cast" ? "Character" : esc(r.title)}</span></div><div class="prompt" style="margin:8px 0">${esc(r.prompt)}</div>
    <div class="row"><button class="sm acc" data-do="copyPrompt" data-id="${r.id}">Copy prompt</button><button class="sm" data-do="link" data-id="${r.id}">Paste a link</button>${r.video ? `<button class="sm" data-do="copyVideo" data-id="${r.id}">Copy video prompt</button>` : ""}
    ${r.attach.map(a => `<button class="att" data-do="copyPic" data-file="${esc(a.image)}" title="Copy this picture for Gemini"><img src="${media(a.image)}" alt="">Copy ${esc(a.name.replace("CAST_", ""))}</button>`).join("")}</div></div></div>`).join("")}`;
}
function filmTab(p, v) {
  const deck = isDeck(p.options), f = p.films[0], shots = p.scenes.flatMap(s => s.shots);
  if (!shots.length) return none();
  return `<div class="two"><div>${f ? `<video class="film" controls preload="metadata" src="${media(f.file)}#t=0.8"></video><div class="row" style="margin:12px 0"><b>${esc(p.title)}</b><span class="mut">${clock(f.seconds)}</span><span class="grow"></span>${REMOTE ? `<a class="btn" href="/media/${S.pid}/${esc(f.file)}" download="${esc(f.file.split("/").pop())}">Save to this device</a>` : `<button data-do="showFile" data-file="${esc(f.file)}">Show the file</button>`}</div>` : `<div class="empty"><b>${deck ? "The video isn't made yet" : "The film isn't made yet"}</b>${deck ? "You can make it now, even without pictures." : "It is put together when the clips are ready."}</div>`}
    ${p.films.length > 1 ? `<div class="card"><h2>Earlier versions</h2>${p.films.slice(1, 8).map(x => `<div class="item"><span class="grow">${esc(x.file.split("/").pop())}, ${clock(x.seconds)}</span><button class="sm" data-do="see" data-file="${esc(x.file)}">Watch</button></div>`).join("")}</div>` : ""}</div>
   <div class="card"><h2>Put it together</h2><button class="acc" data-do="makeFilm">${deck ? (f ? "Make the video again" : "Make the video now") : f ? "Make the film again" : "Make the film now"}</button><p class="mut small">${deck ? "Uses the slides as they are now." : "Shots without a clip use a moving picture."}</p>
    ${deck ? `<h2 style="margin-top:18px">PowerPoint</h2><button data-do="powerpoint">Save as PowerPoint</button><p class="mut small">The same slides, which you can change in PowerPoint, Google Slides or LibreOffice. What the voice says is in the notes.</p>` : ""}
    ${v.parts > 1 ? `<label class="f" for="part">Only one part</label><div class="row"><select id="part" class="grow" style="width:auto">${Array.from({length: v.parts}, (_, i) => `<option value="${i + 1}">Part ${i + 1}</option>`).join("")}</select><button data-do="makePart">Make part</button></div>` : ""}
    <label class="f">Music</label><div class="row"><span class="grow mut">${p.options.music ? "Added" : "None"}</span><button class="sm" data-do="music">${p.options.music ? "Replace" : "Add music"}</button>${p.options.music ? `<button class="sm" data-do="noMusic">Remove</button>` : ""}</div>
    ${p.options.music ? `<label class="f" for="mv">Music volume</label><input id="mv" type="range" min="2" max="60" value="${p.options.music_volume}" data-do="musicVolume">` : ""}</div></div>`;
}

// ---- setup and settings -----------------------------------------------------------------------------------------
function setupPage() {
  const v = S.setup;
  if (!v) { load.setup(); return `<div class="head"><h1>Setup</h1></div><p class="mut">Checking this computer…</p>`; }
  const s = v.setup, usb = s.drives.find(d => s.folder.toUpperCase().startsWith(d.drive) && d.usb), hw = s.hardware, jobs = S.state.jobs, busy = jobs.filter(j => live(j) && s.components.some(c => c.id === j.kind));
  S.parts ??= Object.fromEntries(s.components.map(c => [c.id, c.pick && !c.ready]));
  const want = s.components.filter(c => S.parts[c.id] && !c.ready && c.possible), dl = want.reduce((a, c) => a + c.download_gb, 0), disk = want.reduce((a, c) => a + c.disk_gb, 0), short = disk > s.free_gb;
  const lic = want.some(c => c.license) && !v.license_ok;
  return `<div class="head"><div><h1>Setup</h1><p>Everything installs here and runs in the background. You don't need to open any other app.</p></div><button data-go="models">Choose models one by one</button></div>
   ${s.lost ? `<div class="notice bad"><div class="grow"><b>Disk ${s.lost} isn't connected</b><div class="small">Your models are on it. Plug it in and open this page again, or choose another disk below and install there.</div></div></div>` : ""}
   ${cardsCard(hw, v, busy)}
   <div class="card">${s.components.map(c => {
     const j = jobs.filter(x => x.kind === c.id).pop(), on = j && live(j);
     return `<div class="item"><input type="checkbox" aria-label="Install ${esc(c.name)}" data-part="${c.id}" ${c.ready ? "checked disabled" : !c.possible || busy.length ? "disabled" : ""} ${S.parts[c.id] ? "checked" : ""}><div class="grow"><b>${esc(c.name)}</b> <span class="mut small">${esc(c.what)}</span>${on ? `${j.status === "running" ? bar(j) : ""}<div class="small mut">${esc(j.note || "Waiting")}</div>` : j && j.status === "failed" && !c.ready ? `<div class="small err pre">${esc(j.error)}</div>` : c.why && !c.ready ? `<div class="small mut">${esc(c.why)}</div>` : ""}${c.key && !c.ready && c.possible && !on ? hfKey() : ""}</div>
      ${c.ready ? `<span class="pill ok">Installed</span>${c.own ? `<button class="sm ghost" data-do="uninstall" data-id="${c.id}">Remove</button>` : ""}` : on ? `<button class="sm" data-do="cancel" data-id="${j.id}">Stop</button>` : `<span class="mut small">${c.download_gb} GB</span>`}</div>`; }).join("")}
    <div class="row" style="margin-top:14px">${s.drives.length > 1 ? `<label class="small" for="drive">Install on</label><select id="drive" style="width:auto" ${busy.length ? "disabled" : ""}>${s.drives.map(d => `<option value="${d.drive}" ${s.folder.toUpperCase().startsWith(d.drive) ? "selected" : ""}>${d.drive} ${d.free_gb} GB free${d.usb ? " (USB)" : ""}${d.fat32 ? ", FAT32" : ""}</option>`).join("")}</select>` : ""}<span class="grow mut small">${want.length ? `${dl.toFixed(1)} GB to download, about ${disk} GB of disk space. ` : ""}<span class="${short ? "err" : ""}">${s.free_gb} GB free.</span>${usb ? " This is a USB disk: keep it plugged in while you make films. Loading takes longer than from a built-in disk." : ""}</span></div>
    ${lic ? `<label class="c"><input type="checkbox" id="lic" ${S.lic ? "checked" : ""}><span>I have read and accept the ${s.licenses.map(l => `<a href="${esc(l[1])}" target="_blank" rel="noopener">${esc(l[0])}</a>`).join(" and the ")}. The MiniMax licence limits use in some countries, so check that yours is allowed.</span></label>` : ""}
    <div class="row" style="margin-top:8px"><button class="acc big" data-do="install" ${!want.length || busy.length ? "disabled" : ""}>${busy.length ? "Installing…" : want.length ? "Install" : "Nothing to install"}</button></div>
    ${busy.length ? allDownloads(s, v, busy) : ""}
    <p class="mut small">You can close the app during a download. It carries on next time.</p></div>${enginesCard()}`;
}
function allDownloads(s, v, busy) {
  const size = Object.fromEntries(s.components.map(c => [c.id, c.download_gb])), all = S.state.jobs.filter(j => size[j.kind] && (live(j) || j.status === "done" && j.ended * 1000 > Date.now() - 864e5));
  const total = all.reduce((a, j) => a + size[j.kind], 0), left = busy.reduce((a, j) => a + size[j.kind] * (1 - j.progress), 0), secs = v.speed ? left * 2 ** 30 / v.speed : 0;
  return `<div class="whole"><div class="row"><b class="grow">All downloads: ${pct(1 - left / total)}%${secs ? `, about ${short(secs)} left` : ""}</b>${secs ? `<span class="small">Ready around ${ends(secs)}</span>` : ""}</div>${bar({progress: Math.max(0.004, 1 - left / total)})}<div class="small mut">${left.toFixed(1)} GB still to come${v.speed ? ` at ${(v.speed / 2 ** 20).toFixed(1)} MB/s` : ""}.</div></div>`;
}
const ROUTE = {full: ["Runs everything", "ok"], comfy: ["Clips with speech, through ComfyUI", "ok"], vulkan: ["Pictures and clips, through Vulkan", "ok"], light: ["No AI video", ""]};
const CARDS = [["NVIDIA RTX 30, 40 and 50-series, A2, L4, RTX A2000 to A6000, RTX Ada and PRO", "Everything", "Best choice"], ["Tesla T4", "Clips with speech", "Needs its own fan"], ["GTX 10-series 8 GB, Quadro P4000 and P5000, Tesla P4, P40, P100, V100", "Clips with speech", "Older, so slower"], ["AMD RX 6000, 7000, 9000, PRO W6000 and W7000", "Clips with speech", "Windows 11 and AMD's newest driver"], ["Intel Arc", "Clips with speech", "Least tested"], ["AMD RX 5700, RX 580 8 GB, Vega, PRO W5700, Tesla M40 and M60", "Pictures and clips, voices added after", "Vulkan engine"], ["AMD BC-250", "Pictures and clips, voices added after", "Linux only: it has no Windows graphics driver"], ["Cards with 4 to 6 GB", "Pictures and short clips, voices added after", "Slow, good for trying"]];
function cardsCard(hw, v, busy) {
  const t = v.test, job = S.state.jobs.filter(j => j.kind === "test").pop(), on = job && live(job), chosen = S.settings || {};
  return `<div class="card"><div class="row top"><span class="dot big ${/full|comfy|vulkan/.test(hw.level) ? "ok" : "warn"}"></span><div class="grow"><b>${esc(hw.headline)}</b><div class="mut small">${hw.ram_gb} GB memory. ${hw.notes.map(esc).join(" ")}</div></div></div>
   ${hw.cards.length ? `<div class="gpus">${hw.cards.map(g => `<button class="gpu ${hw.gpu && g.id === hw.gpu.id ? "on" : ""}" data-do="useCard" data-id="${esc(g.id)}" aria-pressed="${!!hw.gpu && g.id === hw.gpu.id}" ${busy.length ? "disabled" : ""}><b>${esc(g.name)}</b><span class="mut small">${g.vram_mb ? `${(g.vram_mb / 1024).toFixed(0)} GB` : "Shared memory"}${g.temp ? `, ${g.temp} °C` : ""}</span><span class="pill ${ROUTE[g.tier][1]}">${ROUTE[g.tier][0]}</span></button>`).join("")}</div>` : ""}
   <div class="row" style="margin-top:12px"><button data-do="cardTest" ${on || busy.length ? "disabled" : ""}>${on ? "Testing…" : "Test my card"}</button><div class="grow small mut">${on ? `${esc(job.note || "Waiting")} ${pace(job)}` : t ? `${esc(t.card)} drew this picture in ${short(t.seconds)}.` : job && job.status === "failed" ? `<span class="err">${esc(job.error)}</span>` : "Draws one small picture, so you know the card works before you start a film. Install a picture engine first."}</div>${t && !on ? `<img class="tested" src="${t.image}" alt="The test picture">` : ""}</div>${on ? bar(job) : ""}
   <details class="small"><summary>Which cards work?</summary><div class="scroll"><table><thead><tr><th>Card</th><th>What it makes</th><th>Good to know</th></tr></thead><tbody>${CARDS.map(r => `<tr>${r.map(x => `<td>${x}</td>`).join("")}</tr>`).join("")}</tbody></table></div></details>
   <details class="small" ${chosen.card_as ? "open" : ""}><summary>Is your card treated wrongly?</summary><p class="mut">Choose how the app should use it. This helps with new, rare or workstation cards.</p><select id="cardAs" aria-label="How to use this card" ${busy.length ? "disabled" : ""}>${opt([["", "Work it out for me"], ["full", "RTX-class NVIDIA: everything"], ["comfy", "ComfyUI: clips with speech"], ["vulkan", "Vulkan: needs only the graphics driver"], ["light", "Don't use it for AI"]], chosen.card_as || "")}</select></details></div>`;
}
function hfKey() {
  if (S.settings && S.settings.hf_key_set) return `<div class="small mut">Your Hugging Face key is saved.</div>`;
  return `<details class="small"><summary>This one needs a free key. How to get it</summary><ol><li>Make a free account at <a href="https://huggingface.co/join" target="_blank" rel="noopener">Hugging Face</a>.</li><li>Open the <a href="https://huggingface.co/Lightricks/LTX-2.5" target="_blank" rel="noopener">LTX-2.5 page</a>, read the terms and accept them. It's free unless your company earns $10 million a year or more.</li><li>Make a <a href="https://huggingface.co/settings/tokens" target="_blank" rel="noopener">read key</a> and paste it here.</li></ol><div class="row"><input id="hf" class="grow" style="width:auto" type="password" autocomplete="off" aria-label="Hugging Face key" placeholder="hf_…"><button class="sm acc" data-do="saveHf">Save key</button></div></details>`;
}
function enginesCard() {
  const e = S.engines;
  if (!e) return "";
  const row = (id, name, x) => `<div class="item"><span class="dot ${x.running ? "ok" : ""}"></span><div class="grow"><b>${name}</b> <span class="mut small">${x.running ? "Running" : x.installed ? "Starts when it's needed" : "Not installed"}</span>${e.errors[id] ? `<div class="small err pre">${esc(e.errors[id])}</div>` : ""}</div>${x.installed && !x.running ? `<button class="sm" data-do="engine" data-id="${id}" data-on="1">Start</button>` : x.ours ? `<button class="sm" data-do="engine" data-id="${id}">Stop</button>` : ""}</div>`;
  return `<div class="card"><h2>Engines</h2>${row("ollama", "AI Director", e.ollama)}${row("freevideo", "Video engine", e.freevideo)}${row("comfy", "ComfyUI", e.comfy)}</div>`;
}
function settingsPage() {
  const s = S.settings, e = S.engines;
  if (!s) return `<p class="mut">Loading…</p>`;
  const f = (k, name, ph = "") => `<div><label class="f" for="s-${k}">${name}</label><input id="s-${k}" data-set="${k}" value="${esc(s[k])}" placeholder="${esc(ph)}"></div>`;
  const key = (k, name) => `<div><label class="f" for="s-${k}">${name}</label><input id="s-${k}" type="password" autocomplete="off" data-key="${k}" placeholder="${s[k + "_set"] ? "Saved. Type a new one to replace it" : "Paste your key"}"></div>`;
  const sel = (k, name, rows) => `<div><label class="f" for="s-${k}">${name}</label><select id="s-${k}" data-set="${k}">${opt(rows, s[k])}</select></div>`;
  const chk = (k, t) => `<label class="c"><input type="checkbox" data-set="${k}"${s[k] ? " checked" : ""}><span>${t}</span></label>`;
  const models = [["", "Choose the best one"], ...(e ? e.ollama.models : []).map(m => [m, m])];
  return `<div class="head"><h1>Settings</h1><button class="acc" data-do="saveSettings">Save</button></div>${updateCard()}<div class="card row"><div class="grow"><h2 style="margin:0 0 2px">Phone and other computers</h2><div class="mut">${REMOTE ? "You're using the app from another device." : S.share && S.share.on ? "Phone access is on." : "Use this app from your phone."}</div></div><button data-go="phone">${REMOTE ? "More" : "Connect a phone"}</button></div>
   <div class="card"><h2>AI Director</h2><div class="cols">${sel("director", "Who writes the script", [["ollama", "This computer (free)"], ["gemini", "Gemini"], ["claude", "Claude"]])}${sel("ollama_model", "Model on this computer", models)}${key("gemini_key", "Gemini key")}${key("claude_key", "Claude key")}${key("hf_key", "Hugging Face key (for fast clips)")}</div><p class="mut small">Gemini writes scripts for free within its daily limit. Drawing pictures through the Gemini key costs money; the Gemini website is free.</p></div>
   <div class="card"><h2>Pictures and video</h2><div class="cols">${sel("image_engine", "Who draws the pictures", [["auto", "Choose for me"], ["freevideo", "Video engine (Qwen-Image)"], ["comfy", "ComfyUI"], ["vulkan", "Vulkan engine"], ["gemini", "Gemini key (paid)"], ["manual", "I bring them from Gemini"]])}${sel("video_engine", "Who makes the clips", [["auto", "Choose for me"], ["ltx", "Fast clips (LTX-2.5)"], ["vulkan", "Vulkan engine (no speech)"], ["freevideo", "Video engine (MiniMax H3)"], ["fasth3", "Light video engine (FastH3)"], ["comfy", "My own ComfyUI setup"], ["motion", "Moving pictures, no AI video"]])}</div>
    ${chk("still_fallback", "If a clip fails twice, use a moving picture and finish the film")}${chk("free_vram_between_stages", "Free graphics memory between steps (needed for 8 GB)")}${chk("cool_down", "Let the graphics card rest between clips when it gets hot")}<div class="cols"><div><label class="f" for="s-max_temp">Rest above (°C)</label><input id="s-max_temp" type="number" min="60" max="95" data-set="max_temp" value="${s.max_temp}"></div></div></div>
   <details class="card"><summary><b>Advanced</b></summary><div class="cols" style="margin-top:8px">${f("projects_dir", "Movies folder")}${f("gemini_text_model", "Gemini script model")}${f("gemini_image_model", "Gemini picture model")}${f("claude_model", "Claude model")}${f("comfy_dir", "Your own ComfyUI folder", "C:\\ComfyUI")}${f("comfy_url", "ComfyUI address")}${sel("comfy_image_model", "ComfyUI picture model", [["klein", "FLUX.2 Klein"], ["zimage", "Z-Image Turbo"], ["custom", "My own workflow"]])}${sel("comfy_video_model", "ComfyUI video model", [["h3", "MiniMax H3"], ["custom", "My own workflow"]])}${f("comfy_image_workflow", "Picture workflow file (API format)")}${f("comfy_video_workflow", "Video workflow file (API format)")}</div></details>`;
}

// ---- finding a story --------------------------------------------------------------------------------------------
S.find = {site: "write", words: "", rows: null, story: null, was: ""};
S.write = {title: "", rough: "", feel: "", place: "", end: "", size: "medium"};
const SITES = [["write", "Write mine"], ["shelf", "Ready stories"], ["films", "Example films"], ["ideas", "New ideas"], ["tales", "Old tales"], ["wikipedia", "Wikipedia"]];
const HINT = {ideas: "The AI director invents five stories about your subject.", tales: "Folk tales and old books on Wikisource. Most are free to adapt, but check the page before you publish.", wikipedia: "History, legends, places and events. Use it for facts and write your own version."};
const TRY = {ideas: ["A family fight over land", "A pastor with a secret", "Village girl in Lagos", "A twin who comes back"], tales: ["Folk stories Nigeria", "Tortoise", "Anansi", "Fairy tales"], wikipedia: ["Queen Amina", "Moremi Ajasoro", "Yaa Asantewaa", "Benin Expedition 1897"]};
const ORIGIN = {written: "Written with AI", internet: "From the internet", mine: "Yours", ready: "Sample"};
const opening = t => t.length > 230 ? t.slice(0, 230).replace(/\s+\S*$/, "") + "…" : t;
function writeTab() {
  const w = S.write, j = S.shelfJob && S.state.jobs.find(x => x.id === S.shelfJob.id) || S.shelfJob, on = j && live(j);
  const inp = (k, name, ph) => `<div><label class="f" for="w-${k}">${name}</label><input id="w-${k}" data-w="${k}" value="${esc(w[k])}" placeholder="${esc(ph)}"></div>`;
  const sel = (k, name, rows) => `<div><label class="f" for="w-${k}">${name}</label><select id="w-${k}" data-w="${k}">${opt(rows, w[k])}</select></div>`;
  return `<div class="card">${inp("title", "Title", "The House on Palm Street")}
   <label class="f" for="w-rough">Your rough idea</label><textarea id="w-rough" class="story" data-w="rough" placeholder="A man loses his job, his girlfriend leaves him for a rich chief. Later she finds out the house belongs to him. Make it emotional, he forgives her at the end.">${esc(w.rough)}</textarea>
   <div class="row"><button class="sm" data-do="openDoc" data-to="w-rough">Open a document</button></div><p class="mut small">A title is enough. Anything you add here is kept, and the AI writes the rest.</p>
   <div class="cols">${sel("feel", "Feeling", [["", "Let the story decide"], ["emotional family drama", "Emotional drama"], ["suspense and betrayal", "Suspense"], ["romantic", "Romance"], ["funny", "Comedy"], ["scary", "Horror"], ["inspiring, with a moral lesson", "Moral lesson"], ["epic village legend", "Village epic"]])}${inp("place", "Where it happens", "Lagos, a village, Accra")}${sel("end", "Ending", [["", "Let the story decide"], ["happy", "Happy"], ["sad", "Sad"], ["a shocking twist", "Shocking twist"], ["open, for a part two", "To be continued"]])}${sel("size", "Length", [["short", "Short, for up to 1 minute"], ["medium", "Medium, for 2 to 3 minutes"], ["long", "Long, for 5 minutes or more"]])}</div>
   <div class="row" style="margin-top:14px"><button class="acc" data-do="writeStory" ${on ? "disabled" : ""}>${on ? "Writing…" : "Write the story"}</button>${on ? `<span class="small mut">${esc(j.note || "Waiting for the current work to finish")} ${pace(j)}</span>` : ""}</div>${on ? bar(j) : j && j.status === "failed" ? `<div class="err small" style="margin-top:8px">${esc(j.error)}</div>` : ""}</div>`;
}
function shelfTab() {
  const rows = S.shelf;
  if (!rows) return `<p class="mut">Loading stories…</p>`;
  return `<div class="card row"><div class="grow"><b>Get more from the internet</b><div class="small mut">Eight African stories at a time from African Storybook. They're free to adapt, also for money, if you name the writer.</div></div><button class="acc" data-do="pullStories">Get new stories</button></div>
   <div class="ideas">${rows.map(s => `<div class="card">${s.image ? `<img class="cover" src="/${esc(s.image)}" alt="" loading="lazy">` : ""}<div class="row top" style="margin:0;padding:0"><h2 class="grow">${esc(s.title)}</h2><span class="pill">${ORIGIN[s.from] || ""}</span></div><p>${esc(opening(s.text))}</p>${s.from === "internet" ? `<p class="mut small">${esc(s.credit)}</p>` : ""}<div class="row"><button class="acc sm" data-do="useShelf" data-id="${s.id}">Make this movie</button><button class="sm" data-do="openShelf" data-id="${s.id}">Read or change</button><button class="sm ghost del" data-do="dropShelf" data-id="${s.id}">Remove</button></div></div>`).join("")}</div>`;
}
function findPage() {
  const f = S.find, job = S.state.jobs.filter(j => j.kind === "ideas").pop(), busy = f.site === "ideas" && job && live(job) ? job : null;
  const list = f.rows && f.rows.length ? `<div class="ideas">${f.rows.map((r, i) => `<div class="card"><h2>${esc(r.title)}</h2><p>${esc(r.text)}</p><div class="row">${f.site === "ideas" ? `<button class="acc sm" data-do="useIdea" data-i="${i}">Use this story</button><button class="sm" data-do="growIdea" data-i="${i}">Write it in full</button>` : `<button class="sm" data-do="readStory" data-id="${r.id}">Read</button><a class="small" href="${esc(r.url)}" target="_blank" rel="noopener">Open the page</a>`}</div></div>`).join("")}</div>` : f.rows && !busy ? `<div class="empty"><b>${f.site === "ideas" ? "No ideas yet" : "Nothing found"}</b>${f.site === "ideas" ? "Type a subject and press Search." : "Try fewer or simpler words."}</div>` : "";
  const search = () => `<div class="card"><form id="findForm" class="row"><input id="words" class="grow" style="width:auto" aria-label="What should the story be about?" placeholder="What should the story be about?" value="${esc(f.words)}"><button class="acc" data-do="search" ${busy || f.busy ? "disabled" : ""}>${busy || f.busy ? "Searching…" : "Search"}</button></form>
    <div class="row chips">${TRY[f.site].map(t => `<button class="sm" data-do="tryWords" data-id="${esc(t)}">${esc(t)}</button>`).join("")}</div><p class="mut small">${HINT[f.site]}</p>
    ${busy ? `${bar(busy)}<div class="small mut">${esc(busy.note || "Waiting for the current work to finish")} ${pace(busy)}</div>` : f.site === "ideas" && job && job.status === "failed" ? `<div class="err small">${esc(job.error)}</div>` : ""}</div>${f.story ? storyCard(f.story) : list}`;
  return `<div class="head"><div><h1>Stories</h1><p>Write one from a rough idea, or start from one that's ready.</p></div></div>
   <div class="tabs" role="tablist">${SITES.map(([k, t]) => `<button role="tab" data-do="site" data-id="${k}" class="${f.site === k ? "on" : ""}" aria-selected="${f.site === k}">${t}</button>`).join("")}</div>
   ${f.site === "write" ? writeTab() : f.site === "shelf" ? shelfTab() : f.site === "films" ? samplesTab() : search()}`;
}
function storyWindow(s) {
  editing = s.id; actions._story = s;
  show(`<h2>${s.from === "ready" ? "Story" : "Your story"}</h2>${field("title", "Title", s.title)}<label class="f" for="e-text">Story</label><textarea id="e-text" data-e="text" style="min-height:46vh">${esc(s.text)}</textarea>${s.credit && s.from === "internet" ? `<p class="mut small">${esc(s.credit)}. Name the writer when you publish. <a href="${esc(s.url)}" target="_blank" rel="noopener">Source</a></p>` : ""}
   <div class="row end" style="margin-top:16px"><button data-do="close">Close</button><button data-do="saveStoryText">Save</button><button class="acc" data-do="filmStory">Make this movie</button></div>`);
}
const storyCard = s => `<div class="card"><div class="row"><h2 class="grow" style="margin:0">${esc(s.title)}</h2><button data-do="backToList">Back to the list</button>${s.text ? `<button class="acc" data-do="useStory">Use this story</button>` : ""}</div>
   ${s.inside.length ? `<p class="mut">This book has ${s.inside.length} parts. Choose one.</p><div class="row chips">${s.inside.map(x => `<button class="sm" data-do="readStory" data-id="${x.id}">${esc(x.title)}</button>`).join("")}</div>` : `<div class="pre story-text">${esc(s.text)}</div>`}</div>`;
function useText(title, text, adapt) {
  S.draft.story = adapt ? `Adapt this into a dramatic short film. Give the people fictional names and invent new dialogue.\n\n${title}\n${text}` : text;
  S.draft.title = adapt ? "" : title; go("new"); toast("Added. Change anything you like");
}

// ---- learning the app -------------------------------------------------------------------------------------------
// ---- models -----------------------------------------------------------------------------------------------------
function modelRow(r) {
  const j = S.state.jobs.filter(x => r.id.startsWith("write:") || /^(klein8|zimage)$/.test(r.id) ? x.kind === "model" && x.target === r.id : x.kind === r.part).pop(), on = j && live(j) && !r.ready;
  const tag = r.using ? `<span class="pill ok">In use</span>` : r.ready && r.id !== "hand" && r.id !== "still" ? `<span class="pill">Installed</span>` : "";
  const extra = r.id.startsWith("write:") || /^(klein8|zimage)$/.test(r.id);
  return `<div class="item model ${r.why && !r.ready ? "off" : ""}"><div class="grow"><b>${esc(r.name)}</b> ${tag}${r.best ? ` <span class="pill acc">Best for this computer</span>` : ""}<div class="small mut">${esc(r.good)}</div>
    ${on ? `${j.status === "running" ? bar(j) : ""}<div class="small mut">${esc(j.note || "Waiting")} ${pace(j)}</div>` : j && j.status === "failed" && !r.ready ? `<div class="small err pre">${esc(j.error)}</div>` : r.why && !r.ready ? `<div class="small warnt">${esc(r.why)}</div>` : r.slow ? `<div class="small warnt">${esc(r.slow)}</div>` : ""}</div>
    <span class="mut small pace">${!r.ready && r.gb ? `${r.gb} GB` : ""}</span>
    ${on ? `<button class="sm" data-do="cancel" data-id="${j.id}">Stop</button>` : r.ready ? `${!r.using && r.id !== "kokoro" ? `<button class="sm acc" data-do="modelUse" data-id="${esc(r.id)}">Use this</button>` : ""}${extra ? `<button class="sm ghost" data-do="modelRemove" data-id="${esc(r.id)}">Remove</button>` : ""}`
      : r.why ? "" : `<button class="sm acc" data-do="modelGet" data-id="${esc(r.id)}">Install</button>`}${!r.ready && !on ? `<button class="sm ghost" data-do="modelHand" data-id="${esc(r.id)}">By hand</button>` : ""}</div>`;
}
function modelsPage() {
  const v = S.models;
  if (!v) { load.models().catch(e => toast(e.message, 1)); return `<div class="head"><h1>Models</h1></div><p class="mut">Checking this computer…</p>`; }
  const missing = v.models.filter(r => r.best && !r.ready && !r.why);
  return `<div class="head"><div><h1>Models</h1><p>A model is the AI that does one job. All of these are free. Install one, choose it, or let the computer decide.</p></div><button data-do="modelsAgain">Look again</button></div>
   <div class="card pickme"><div class="grow"><h2>Let the computer choose</h2><p class="mut">${missing.length ? `It picked ${esc(missing.map(r => r.name).join(", "))} for your graphics card.` : "Everything that suits your graphics card best is installed."}</p></div>${missing.length ? `<button class="acc big" data-do="modelsBest">Install the best for me</button>` : ""}</div>
   ${Object.entries(v.jobs).map(([k, t]) => `<div class="card"><div class="row"><h2 class="grow" style="margin:0">${t}</h2>${k in v.auto ? (v.auto[k] ? `<span class="small okt">The computer chooses</span>` : `<button class="sm" data-do="modelUse" data-id="auto:${k}">Let the computer choose</button>`) : ""}</div>${k === "write" && v.director !== "ollama" ? `<p class="small mut">You chose ${esc(v.director)} in Settings as the writer. Use a model below to write on this computer instead.</p>` : ""}${v.models.filter(r => r.job === k).map(modelRow).join("")}</div>`).join("")}
   <div class="card"><h2>What do I need?</h2><p class="mut">One model for each job is enough. The app loads them one after another, so they never have to fit on the card together. No room or slow internet? Choose Gemini by hand and Moving pictures: then only the writer and the voices are needed, or let a chatbot write too, and only the voices.</p></div>`;
}

const LESSONS = [
  ["Install the models", "Open Models and press Install the best for me. The app looks at your graphics card and picks what suits it. You can also choose each one yourself. You can close the app during a download; it carries on next time.", "models", "Open Models"],
  ["Get a story", "Write one paragraph: who is in it, what goes wrong and how it ends. No idea? In Stories, type a title or a rough idea and the AI writes it, or pick a ready one.", "find", "Open Stories"],
  ["Choose how it looks", "In New, pick the style, length and shape. For your first film choose 30 seconds and Draft, so you see a result quickly.", "new", "Open New"],
  ["Check the script", "The director writes the cast, scenes and shots, then waits for you. Click Edit on a shot to change its words, camera or action. Then press Approve and draw pictures.", "projects", "Open Projects"],
  ["Check the pictures", "Redraw any picture you don't like, or make it in Gemini, which also makes the film faster: copy the prompt in the Gemini pictures tab, copy the picture there, come back and press Ctrl+V.", "projects", "Open Projects"],
  ["Make the clips", "This is the long part. The movie page shows how far the whole film is and when it will be ready. Set Time for making clips if you're in a hurry.", "queue", "Open Queue"],
  ["Watch and share", "Open the Film tab to watch it, add music or make it again. Show the file opens the folder with your MP4.", "projects", "Open Projects"],
  ["Make a presentation", "In New, choose Presentation. Type a topic or open your notes, pick a length and press Make the presentation. The AI writes the slides and the voice explains them while words, charts and pictures move in. Take it as a video or a PowerPoint file.", "new", "Open New"],
  ["See how it all connects", "The Workflow page shows every step as a box: who does it, whether it works and how far your movie is. If something is missing, press Connect everything.", "workflow", "Open Workflow"],
  ["Use your phone", "Turn on phone access, scan the code, and follow your film from the sofa. The computer does the work.", "phone", "Open Phone"]];
const QUICK = [["Install", "Open Models, press Install the best for me, and wait until it's done.", "models"], ["Write", "Open New, choose Movie or Presentation, and type a paragraph.", "new"], ["Check", "Read the script, change what you like, press Approve. Do the same with the pictures.", "projects"], ["Watch", "Open your project and its Film or Video tab. Your finished video is there.", "projects"]];
const ASKED = [
  ["Do I have to pay for anything?", "No. The app and all its models are free and run on your computer, without an account. Gemini's website is free too: the app writes the prompts, you paste them there and bring the pictures back. Only a Gemini or Claude API key, which you never need, can cost money."],
  ["The pictures don't look good. What can I do?", "Four things help. Open Versions on a picture and draw three more, then take the best. Install FLUX.2 Klein, finer, or for presentations Z-Image Turbo, in Models. Choose Balanced or High instead of Draft. Or make that one picture in Gemini and paste it in. Pictures with one or two people, close by, come out better than crowds."],
  ["Which model should I choose?", "Leave it on The computer chooses. For faces that stay the same through a movie, FLUX.2 Klein is best. For lifelike single pictures in a presentation, Z-Image Turbo. For people who really speak, LTX-2.5, FastH3 or MiniMax H3, which need 8 GB."],
  ["My internet is slow. Can I bring the models on a USB stick?", "Yes. In Models, press By hand next to a model. It shows which files, where to get them and which folder they go into. Download them anywhere, copy them there, and press Look again."],
  ["My disk is full. Where do the models go?", "To the disk with the most room, which the app chooses the first time. You can choose another in Setup before you install. A USB disk works, but must stay plugged in and loads more slowly."],
  ["How do I update the app?", "Press Check for updates at the bottom left, or in Settings. If there is a new version, press Update: it is fetched from GitHub, checked and installed, and the app opens again. Your movies, settings and engines stay."],
  ["My phone can't connect. What now?", "Both must be on the same Wi-Fi, and the app must be open on the computer. On Windows, open Phone and press Let phones through, then choose Yes. A VPN on the computer or phone can also block it, so switch it off for a moment. Guest Wi-Fi often keeps devices apart."],
  ["Can I use a ComfyUI workflow from the internet?", "Yes. Open it in ComfyUI and make sure it runs there. Then choose Workflow, Export (API), and bring the file to the Workflow page here. The app connects the prompt, picture, size and seed by itself."],
  ["Can I turn a document into a film or into speech?", "Yes. Press Open a document in New, Stories or Voices and choose a Word or text file."],
  ["How do I change the order of the work?", "Open Queue. Do this next moves a job to the front, Pause waits after the current job, and Try again repeats one that failed."],
  ["Which graphics cards work?", "Most cards with 8 GB from NVIDIA, AMD and Intel. RTX 30-series and newer run everything. AMD RX 5700 and older cards use the Vulkan engine, which makes clips without speech. Setup has the full list and a button that tests your card."],
  ["Which small server card should I buy?", "Low-profile cards that fit: T4 (16 GB), A2 (16 GB) and L4 (24 GB) for servers, or RTX A2000 (12 GB) and RTX 4000 SFF Ada (20 GB), which have their own fan. L4 and RTX 4000 SFF Ada are the fast ones. P4 (8 GB) works on paper but is the slowest. Server cards need a fan blowing through them, have no screen output, and need Above 4G Decoding turned on in the BIOS."],
  ["How do I finish a 2-minute film in about 30 minutes?", "Install Fast clips and bring the pictures from Gemini, so the card only makes clips. Choose Draft, Fewer pictures, and 30 minutes for making clips. One person measured 30 seconds of film in about 8 minutes on an RTX 5060 with 8 GB and 32 GB of memory. Older cards are slower."],
  ["Why is it slow even though the card isn't full?", "The models are bigger than 8 GB, so parts of them wait in the computer's memory and move over when needed. 32 GB of memory and an SSD help most."],
  ["Can I sell my films?", "Read the licence of the engine you used first. MiniMax H3 limits use in some countries. LTX-2.5 is free unless your company earns $10 million a year or more."]];
function learnPage() {
  const full = S.guide === "full";
  return `<div class="head"><div><h1>Learn</h1><p>From a paragraph to a finished film or presentation.</p></div><div class="row"><div class="switch" role="group" aria-label="How much to read"><button data-do="guide" data-id="short" class="${full ? "" : "on"}" aria-pressed="${!full}">Short</button><button data-do="guide" data-id="full" class="${full ? "on" : ""}" aria-pressed="${full}">Everything</button></div><button class="acc" data-do="tour">Show me around</button></div></div>
   <div class="two learn"><div><video class="film" controls preload="none" playsinline poster="/samples/guide/${full ? "full" : "short"}.webp" src="/samples/guide/${full ? "full" : "short"}.mp4"></video><p class="mut small">This video was made with the presentation maker in this app.</p></div>
   <div class="card">${QUICK.map(([t, d, to], i) => `<div class="item"><span class="num">${i + 1}</span><div class="grow"><b>${t}</b><div class="small mut">${d}</div></div><button class="sm" data-go="${to}">Open</button></div>`).join("")}</div></div>
   ${full ? "" : `<div class="row" style="margin-bottom:16px"><button data-do="guide" data-id="full">Show every step</button></div>`}<ol class="lessons" ${full ? "" : "hidden"}>${LESSONS.map(([t, d, to, b], i) => `<li class="card"><span class="num">${i + 1}</span><div class="grow"><h2>${t}</h2><p>${d}</p></div><button data-go="${to}">${b}</button></li>`).join("")}</ol>
   <div class="card"><div class="row"><h2 class="grow" style="margin:0">Common questions</h2><input id="helpFind" type="search" style="width:min(280px,100%)" aria-label="Search the questions" placeholder="Search the questions"></div>${ASKED.map(([q, a]) => `<details data-help><summary>${q}</summary><p class="mut">${a}</p></details>`).join("")}</div>`;
}
const TOUR = [["dash", "Start here", "Type a story and press Continue. Your recent movies are below it."], ["find", "No story yet?", "Type a title or a rough idea and the AI writes the story, or pick a ready one."], ["new", "Movie or presentation", "Style, length, shape, voices and how much time the clips may take."], ["projects", "Your movies", "Each movie has its script, cast, shots, Gemini pictures and finished film."], ["queue", "What's happening", "Everything the app is making or downloading, with its progress."], ["models", "Install the models", "Do this first. The computer picks the best ones for your card, or you choose."], ["learn", "Come back any time", "The full steps and common questions are here."]];
let tourAt = -1;
function tour(i) {
  $("#tour")?.remove(); $$("#nav .lit").forEach(b => b.classList.remove("lit")); tourAt = i;
  if (i < 0 || i >= TOUR.length) { tourAt = -1; return; }
  const [to, t, d] = TOUR[i]; go(to);
  const b = $(`#nav [data-go="${to}"]`), r = b.getBoundingClientRect(); b.classList.add("lit");
  document.body.insertAdjacentHTML("beforeend", `<div id="tour" role="dialog" aria-label="${esc(t)}" style="left:${r.right + 14}px;top:${Math.min(r.top - 6, innerHeight - 190)}px"><b>${t}</b><p>${d}</p><div class="row"><span class="mut small grow">${i + 1} of ${TOUR.length}</span><button class="sm ghost" data-do="tourEnd">Close</button><button class="sm acc" data-do="tourNext">${i + 1 < TOUR.length ? "Next" : "Done"}</button></div></div>`);
  $("#tour .acc").focus();
}

// ---- small windows ----------------------------------------------------------------------------------------------
function show(html) { dlg.innerHTML = html; if (!dlg.open) dlg.showModal(); }
const close = () => dlg.close();
dlg.addEventListener("close", () => { dlg.innerHTML = ""; draw(true); });
const field = (k, name, v, area) => `<label class="f" for="e-${k}">${name}</label>${area ? `<textarea id="e-${k}" data-e="${k}">${esc(v)}</textarea>` : `<input id="e-${k}" data-e="${k}" value="${esc(v)}">`}`;
const choose = (k, name, rows, v) => `<div><label class="f" for="e-${k}">${name}</label><select id="e-${k}" data-e="${k}">${opt(rows, v)}</select></div>`;
const values = () => Object.fromEntries($$("[data-e]", dlg).map(e => [e.dataset.e, e.type === "checkbox" ? e.checked : e.type === "number" ? +e.value : e.value]));
const foot = (ok, more = "") => `<div class="row end" style="margin-top:16px">${more}<span class="grow"></span><button data-do="close">Cancel</button><button class="acc" data-do="${ok}">Save</button></div>`;
const proj = () => S.view.project;
const shotOf = id => proj().scenes.flatMap(s => s.shots).find(x => x.id === id);
function lineRow(l = {}) {
  return `<div class="row lrow" style="margin-bottom:8px"><select style="width:150px" aria-label="Who speaks">${opt(proj().characters.map(c => [c.id, c.name]), l.speaker)}</select><input class="grow" style="width:auto" aria-label="Words" value="${esc(l.text)}"><input style="width:130px" aria-label="Feeling" placeholder="Feeling" value="${esc(l.emotion)}"><button class="sm" type="button" data-do="dropLine">Remove</button></div>`;
}
let editing = "";
const actions = {
  close,
  tour() { tour(0); }, tourNext() { tour(tourAt + 1); }, tourEnd() { tour(-1); },
  async site(b) { Object.assign(S.find, {site: b.dataset.id, rows: null, story: null, words: $("#words") ? $("#words").value : S.find.words}); if (S.find.site === "ideas") await load.ideas(); if (S.find.site === "shelf") await load.shelf(); draw(true); },
  async tryWords(b) { S.find.words = b.dataset.id; $("#words").value = b.dataset.id; await actions.search(); },
  async search() {
    const f = S.find; f.words = $("#words").value.trim(); f.story = null;
    if (!f.words) throw new Error("Type what the story should be about.");
    if (f.site === "ideas") { f.was = ""; await api("ideas", {words: f.words}); f.rows = null; document.activeElement.blur(); await poll(); draw(true); return; }
    f.busy = true; draw(true);
    try { f.rows = (await api("find", {site: f.site, words: f.words})).rows; } finally { f.busy = false; draw(true); }
  },
  async readStory(b) { S.find.story = (await api("read_story", {site: S.find.site, page: +b.dataset.id})).story; draw(true); main.scrollTop = 0; },
  growIdea(b) { const r = S.find.rows[+b.dataset.i]; Object.assign(S.write, {title: r.title, rough: r.text}); S.find.site = "write"; draw(true); main.scrollTop = 0; },
  async writeStory() { await api("story_write", S.write); S.find.awaiting = true; await load.shelf(); await poll(); },
  async pullStories(b) { b.textContent = "Getting stories…"; const r = await api("stories_pull"); await load.shelf(); toast(`${r.added} stories added`); },
  openShelf(b) { storyWindow(S.shelf.find(s => s.id === b.dataset.id)); },
  useShelf(b) { const s = S.shelf.find(x => x.id === b.dataset.id); useText(s.title, s.text, s.from === "internet"); },
  async dropShelf(b) { await api("story_delete", {story: b.dataset.id}); await load.shelf(); },
  async saveStoryText() { const s = actions._story, v = values(); await api("story_save", {story: {...(s.from === "ready" ? {from: "mine"} : s), ...v}}); close(); await load.shelf(); toast("Saved in Ready stories"); },
  filmStory() { const s = actions._story, v = values(); close(); useText(v.title, v.text, s.from === "internet"); },
  async useCard(b) { S.settings = (await api("settings", {values: {gpu: b.dataset.id, card_as: ""}})).settings; S.parts = null; await load.setup(); },
  async cardTest() { await api("card_test"); await poll(); },
  backToList() { S.find.story = null; draw(true); },
  useIdea(b) { const r = S.find.rows[+b.dataset.i]; useText(r.title, r.text, false); },
  useStory() { const s = S.find.story; useText(s.title, s.text.slice(0, 6000), true); },
  async saveHf() { const v = $("#hf").value.trim(); if (!v) throw new Error("Paste your key first."); S.settings = (await api("settings", {values: {hf_key: v}})).settings; S.parts.ltx = true; await load.setup(); toast("Key saved"); },
  quick() { S.draft.story = $("#quick").value; go("new"); },
  async create(b) {
    const form = $("#newForm"); keepDraft();
    if (!form.reportValidity()) return;
    const r = await api("create", {title: S.draft.title, story: S.draft.story, options: S.draft.options, autopilot: b.dataset.auto === "1"});
    S.draft = {options: S.draft.options}; open(r.id, b.dataset.auto === "1" ? "scenes" : "story");
  },
  async cancel(b) { await api("cancel", {job: b.dataset.id}); },
  async stop() { await api("autopilot", {id: S.pid, on: false}); toast("Stopped"); },
  async autopilot() { await api("autopilot", {id: S.pid}); },
  kind(b) { if ($("#newForm")) keepDraft(); else if ($("#quick")) S.draft.story = $("#quick").value; const deck = b.dataset.id === "slides"; if (deck !== isDeck(S.draft.options)) S.draft.options = {...S.draft.options, kind: b.dataset.id, style: deck ? "slidephoto" : S.choices.options.style, minutes: deck ? 3 : S.choices.options.minutes, subtitles: !deck, drawn_by: "auto"}; draw(true); },
  theme(b) { const e = $("#o-theme"); e.value = b.dataset.id; e.dispatchEvent(new Event("change", {bubbles: true})); },
  guide(b) { S.guide = b.dataset.id; draw(true); },
  async modelsAgain() { S.models = await api("models", {fresh: true}); await load.engines(); draw(true); toast("Checked"); },
  async modelsBest() {
    const rows = S.models.models.filter(r => r.best && !r.ready && !r.why), ask = rows.filter(r => r.license || r.key), parts = new Set();
    for (const r of rows) if (!ask.includes(r)) { const k = r.id.startsWith("write:") || /^(klein8|zimage)$/.test(r.id) ? r.id : r.part; if (!parts.has(k)) { parts.add(k); await api("model_get", {model: r.id}); } }
    if (ask.length) return actions.toSetup(ask);
    toast("Installing. You can keep working"); await poll(); await load.models();
  },
  toSetup(rows) { S.parts = null; go("setup"); S.partsAfter = rows.map(r => r.part); toast(rows.some(r => r.license) ? "Read and accept the licence here, then press Install" : "Add your free key here, then press Install"); },
  async modelGet(b) { const r = S.models.models.find(x => x.id === b.dataset.id); if (r.license || r.key) return actions.toSetup([r]); await api("model_get", {model: r.id}); toast("Installing. You can keep working"); await poll(); await load.models(); },
  async modelUse(b) { S.models = await api("model_use", {model: b.dataset.id}); await load.settings(); draw(true); toast(b.dataset.id.startsWith("auto:") ? "The computer chooses" : "Chosen"); },
  modelRemove(b) { const r = S.models.models.find(x => x.id === b.dataset.id); actions._yes = async () => { await api("model_remove", {model: r.id}); await load.models(); };
    show(`<h2>Remove ${esc(r.name)}?</h2><p>This frees disk space. You can install it again later. Your projects stay.</p><div class="row end" style="margin-top:16px"><button data-do="close">Keep it</button><button class="del" data-do="yes">Remove</button></div>`); },
  async modelHand(b) {
    const r = S.models.models.find(x => x.id === b.dataset.id), h = await api("model_hand", {model: r.id});
    show(`<h2>Install ${esc(r.name)} by hand</h2><ol>${h.steps.map(t => `<li>${esc(t)}</li>`).join("")}</ol>${h.folder ? `<label class="f">Folder</label><div class="prompt sel">${esc(h.folder)}</div>` : ""}
     ${h.files.length ? `<label class="f">Files</label>${h.files.map(f => `<div class="item"><div class="grow"><a href="${esc(f.url)}" target="_blank" rel="noopener">${esc(f.name)}</a>${f.to && f.to !== "." ? `<div class="small mut">into ${esc(f.to)}</div>` : ""}</div></div>`).join("")}` : ""}
     <div class="row end" style="margin-top:16px">${h.folder && !REMOTE ? `<button data-do="modelFolder" data-id="${esc(r.id)}">Open the folder</button>` : ""}<span class="grow"></span><button class="acc" data-do="handDone">Look again</button></div>`);
  },
  async modelFolder(b) { await api("model_folder", {model: b.dataset.id}); },
  async handDone() { close(); await actions.modelsAgain(); },
  async powerpoint() { toast("Making the PowerPoint file…"); const r = await api("powerpoint", {id: S.pid}); if (REMOTE) { const a = document.createElement("a"); a.href = media(r.file); a.download = r.file.split("/").pop(); a.click(); } else await api("open", {id: S.pid, file: r.file}); toast("PowerPoint file saved"); },
  async versions(b) {
    const id = b.dataset.id, x = shotOf(id), r = (await api("versions", {id: S.pid, target: id})).versions, busy = S.view.jobs.some(j => live(j) && j.target === id);
    show(`<div class="row"><h2 class="grow">Versions of this picture</h2><button data-do="close">Close</button></div><p class="mut">Take the one you like best. Nothing is thrown away.</p>
     <div class="vers">${r.map(f => `<button data-do="takeVersion" data-id="${id}" data-file="${esc(f)}" class="${f === x.image ? "on" : ""}" aria-label="${f === x.image ? "In use" : "Use this picture"}"><img src="${media(f)}" alt=""><span>${f === x.image ? "In use" : "Use this"}</span></button>`).join("")}</div>
     <div class="row" style="margin-top:14px">${busy ? `<span class="mut">New versions are being drawn. Open this window again in a moment.</span>` : `<button class="acc" data-do="moreVersions" data-id="${id}">Draw 3 more</button><button data-do="own" data-id="${id}">Use my own picture</button>`}</div>`);
  },
  async takeVersion(b) { await api("versions", {id: S.pid, target: b.dataset.id, use: b.dataset.file}); S.prompts = null; close(); toast("Picture changed"); },
  async moreVersions(b) { await api("make", {id: S.pid, what: "more", targets: [b.dataset.id]}); close(); toast("Drawing 3 more. The picture in use stays"); },
  editSlide(b) {
    const x = shotOf(b.dataset.id), d = x.slide, deck = proj(); editing = x.id;
    show(`<h2>Slide</h2><div class="cols">${choose("layout", "Kind of slide", Object.entries(S.choices.layouts), d.layout)}<div>${field("number", "Big number (for that kind)", d.number)}</div></div>${field("heading", "Heading", d.heading)}
     ${field("points", "Points, one on each line", d.points.join("\n"), 1)}${field("bars", "Chart, one on each line: name = number", d.bars.map(b => `${b.label} = ${b.value}`).join("\n"), 1)}
     ${field("narration", "What the voice says", x.narration, 1)}${field("picture", "What the picture shows", x.picture, 1)}
     ${deck.options.moving ? `<label class="c"><input type="checkbox" data-e="animate" ${x.animate ? "checked" : ""}><span>Make an AI clip of this picture</span></label>` : ""}
     <details><summary>Write the picture prompt myself</summary>${field("image_prompt", "Picture prompt (empty = written for you)", x.image_prompt, 1)}</details>
     ${foot("saveSlide", `<button data-do="shotOp" data-op="up">Earlier</button><button data-do="shotOp" data-op="down">Later</button><button data-do="shotOp" data-op="add">Add after</button><button class="del" data-do="shotOp" data-op="delete">Delete slide</button>`)}`);
  },
  async saveSlide() {
    const {layout, number, heading, points, bars, ...rest} = values(), rows = t => t.split("\n").map(x => x.trim()).filter(Boolean);
    const chart = rows(bars).map(t => { const m = t.match(/^(.*?)[\s=:]+(-?[\d.,]+)\s*%?$/); return m && {label: m[1], value: +m[2].replace(/,/g, "")}; }).filter(Boolean);
    if (layout === "chart" && chart.length < 2) throw new Error("A chart needs at least two lines such as: Food = 45");
    if (layout === "number" && !number.trim()) throw new Error("Type the big number, or choose another kind of slide.");
    await api("edit", {id: S.pid, kind: "shot", target: editing, values: {...rest, slide: {layout, number, heading, points: rows(points), bars: chart}}}); close();
  },
  async approve(b) { await api("approve", {id: S.pid, what: b.dataset.what}); },
  async share(b) { S.share = (await api("share", {on: b.dataset.id !== "off", fresh: b.dataset.id === "new"})).share; draw(true); if (b.dataset.id !== "off") main.scrollTop = 0; },
  async folder() { await api("open", {id: S.pid}); },
  async showFile(b) { await api("open", {id: S.pid, file: b.dataset.file}); },
  deleteProject() { show(`<h2>Delete this movie?</h2><p>"${esc(proj().title || "Untitled movie")}" moves to the .trash folder inside your movies folder.</p><div class="row end" style="margin-top:16px"><button data-do="close">Keep it</button><button class="del" data-do="reallyDelete">Delete</button></div>`); },
  async reallyDelete() { await api("delete", {id: S.pid}); close(); go("projects"); },
  async saveStory() { await api("options", {id: S.pid, title: $("#p-title").value, story: $("#p-story").value}); toast("Saved"); },
  rewrite() {
    const go2 = async () => { await api("options", {id: S.pid, title: $("#p-title").value, story: $("#p-story").value}); await api("make", {id: S.pid, what: "bible"}); };
    if (!proj().scenes.length) return go2();
    actions._yes = go2; show(`<h2>Write the whole script again?</h2><p>The cast, scenes and shots are replaced. Their pictures and clips will no longer be used.</p><div class="row end" style="margin-top:16px"><button data-do="close">Keep this one</button><button class="acc" data-do="yes">Write it again</button></div>`);
  },
  async yes() { const f = actions._yes; await f(); close(); },
  async handoff() { copy((await api("handoff", {id: S.pid})).text, "Copied. Paste it into your chatbot"); },
  async importScript() { const r = await api("import_script", {id: S.pid, text: $("#paste").value}); $("#paste").value = ""; S.tab = "scenes"; toast(`${r.scenes} scenes and ${r.shots} shots added`); },
  async screenplay() { const t = (await api("screenplay", {id: S.pid})).text; actions._text = t; show(`<div class="row"><h2 class="grow">Screenplay</h2><button data-do="copyText">Copy</button><button data-do="close">Close</button></div><div class="pre">${esc(t)}</div>`); },
  copyText() { copy(actions._text); },
  async make(b) { const r = await api("make", {id: S.pid, what: b.dataset.what}); toast(r.queued ? `${r.queued} added to the queue` : "Nothing is missing"); },
  async one(b) { await api("make", {id: S.pid, what: b.dataset.what, targets: [b.dataset.id]}); toast("Added to the queue"); },
  see(b) { const f = b.dataset.file; show(`${/\.mp4$/.test(f) ? `<video controls autoplay src="${media(f)}"></video>` : `<img class="full" src="${media(f)}" alt="">`}<div class="row end" style="margin-top:12px"><button data-do="close">Close</button></div>`); },
  async own(b) { S.sel = b.dataset.id; const f = await pick("image/*"); if (f[0]) await bring(b.dataset.id, f[0]); },
  editCast(b) {
    const c = proj().characters.find(x => x.id === b.dataset.id); editing = c.id;
    show(`<h2>${esc(c.name)}</h2><div class="cols"><div>${field("name", "Name", c.name)}</div><div>${field("role", "Role", c.role)}</div>${choose("gender", "Gender", [["male", "Male"], ["female", "Female"]], c.gender)}${choose("voice_id", "Kokoro voice", Object.entries(S.choices.voices), c.voice_id)}</div>
     ${field("look", "Face, age, body and hair", c.look, 1)}${field("clothes", "Clothes", c.clothes, 1)}${field("tag", "Short description used in video prompts", c.tag)}${field("voice", "How they sound", c.voice)}
     <label class="f">Voice sample</label><div class="row"><span class="mut grow">${c.voice_file ? "Added. Used when 'Keep each character's voice the same' is on." : "None"}</span>${c.voice_file ? `<audio controls src="${media(c.voice_file)}" style="height:32px"></audio><button class="sm" data-do="voiceOff">Remove</button>` : ""}<button class="sm" data-do="voiceFile">Choose a recording</button></div><p class="mut small">Only use a voice you have permission to use.</p>${foot("saveCast")}`);
  },
  async saveCast() { await api("edit", {id: S.pid, kind: "character", target: editing, values: values()}); close(); },
  async voiceFile() { const f = await pick("audio/*"); if (f[0]) { await send("voice", editing, f[0]); close(); toast("Voice sample added"); } },
  async voiceOff() { await api("voice_clear", {id: S.pid, target: editing}); close(); },
  async tryVoice(b) { const c = proj().characters.find(x => x.id === b.dataset.id); toast("Preparing the voice…"); const r = await api("voice_try", {id: S.pid, voice: c.voice_id}); new Audio(media(r.file) + "?" + Date.now()).play(); },
  editScene(b) {
    const s = proj().scenes.find(x => x.id === b.dataset.id); editing = s.id;
    show(`<h2>Scene</h2>${field("title", "Title", s.title)}${field("summary", "What happens", s.summary, 1)}<div class="cols"><div>${field("mood", "Mood", s.mood)}</div><div>${field("time", "Time of day", s.time)}</div>${choose("location", "Place", proj().locations.map(l => [l.id, l.name]), s.location)}</div>${foot("saveScene")}`);
  },
  async saveScene() { await api("edit", {id: S.pid, kind: "scene", target: editing, values: values()}); close(); },
  rewriteScene(b) { editing = b.dataset.id; show(`<h2>Rewrite this scene</h2><p class="mut">Its shots, pictures and clips are replaced.</p>${field("note", "What should change?", "", 1)}<div class="row end" style="margin-top:16px"><button data-do="close">Cancel</button><button class="acc" data-do="doRewrite">Rewrite</button></div>`); },
  async doRewrite() { await api("make", {id: S.pid, what: "scenes", targets: [editing], note: values().note || "Write it differently."}); close(); },
  async addShot(b) { await api("shot_op", {id: S.pid, op: "add", scene: b.dataset.id}); },
  editShot(b) {
    const x = shotOf(b.dataset.id), p = proj(); editing = x.id;
    show(`<h2>${x.label}</h2><div class="cols">${choose("framing", "Framing", S.choices.framings.map(v => [v, v]), x.framing)}${choose("camera", "Camera", S.choices.cameras.map(v => [v, v]), x.camera)}<div><label class="f" for="e-seconds">Seconds</label><input id="e-seconds" type="number" min="2" max="10" step="0.5" data-e="seconds" value="${x.seconds}"></div></div>
     <label class="f">Who is in it</label><div class="row">${p.characters.map(c => `<label class="c" style="margin:0"><input type="checkbox" data-who="${c.id}" ${x.characters.includes(c.id) ? "checked" : ""}>${esc(c.name)}</label>`).join("")}</div>
     ${field("picture", "What the picture shows", x.picture, 1)}${field("action", "What happens", x.action, 1)}<label class="f">Dialogue</label><div id="lines">${x.lines.map(lineRow).join("")}</div><button class="sm" data-do="addLine">Add a line</button>
     ${field("narration", "Narrator says", x.narration)}${field("sound", "Sounds", x.sound)}<label class="c"><input type="checkbox" data-e="animate" ${x.animate ? "checked" : ""}><span>Make an AI clip for this shot</span></label>
     <details><summary>Write the prompts myself</summary>${field("image_prompt", "Picture prompt (empty = written for you)", x.image_prompt, 1)}${field("video_prompt", "Video prompt (empty = written for you)", x.video_prompt, 1)}</details>
     ${foot("saveShot", `<button data-do="shotOp" data-op="up">Earlier</button><button data-do="shotOp" data-op="down">Later</button><button data-do="shotOp" data-op="add">Add after</button><button class="del" data-do="shotOp" data-op="delete">Delete shot</button>`)}`);
  },
  addLine() { $("#lines").insertAdjacentHTML("beforeend", lineRow()); $("#lines .lrow:last-child input").focus(); },
  dropLine(b) { b.closest(".lrow").remove(); },
  async saveShot() {
    const v = values(), old = shotOf(editing);
    v.characters = $$("[data-who]:checked", dlg).map(e => e.dataset.who);
    v.lines = $$(".lrow", dlg).map(r => { const [t, e] = $$("input", r); return {speaker: $("select", r).value, text: t.value, emotion: e.value}; });
    if (v.seconds === old.seconds) delete v.seconds;
    await api("edit", {id: S.pid, kind: "shot", target: editing, values: v}); close();
  },
  async shotOp(b) { await api("shot_op", {id: S.pid, op: b.dataset.op, target: editing}); close(); },
  async saveOptions() { await api("options", {id: S.pid, options: readOptions(main)}); toast("Saved"); },
  copyPrompt(b) { S.sel = b.dataset.id; copy(S.prompts.find(r => r.id === S.sel).prompt, "Copied. Come back and press Ctrl+V with the picture"); draw(true); },
  copyVideo(b) { copy(S.prompts.find(r => r.id === b.dataset.id).video); },
  copyAll() { copy(S.prompts.filter(r => !S.missing || !r.image).map(r => `${r.label}\n${r.prompt}`).join("\n\n----------\n\n"), "All prompts copied"); },
  async copyPic(b) {
    const img = new Image(); img.src = media(b.dataset.file); await img.decode();
    const c = document.createElement("canvas"); c.width = img.naturalWidth; c.height = img.naturalHeight; c.getContext("2d").drawImage(img, 0, 0);
    await navigator.clipboard.write([new ClipboardItem({"image/png": new Promise(ok => c.toBlob(ok, "image/png"))})]); toast("Picture copied. Paste it into Gemini");
  },
  link(b) { S.sel = b.dataset.id; show(`<h2>Bring a picture from a link</h2>${field("url", "Picture address", "")}<p class="mut small">It must lead to the picture itself, not to a Gemini chat page.</p><div class="row end" style="margin-top:16px"><button data-do="close">Cancel</button><button class="acc" data-do="getLink">Bring it in</button></div>`); },
  async getLink() { await api("image_link", {id: S.pid, target: S.sel, url: values().url}); S.prompts = null; close(); toast("Picture added"); },
  async bulk() { await many(await pick("image/*", true)); },
  missing(b) { S.missing = b.checked; draw(true); },
  async makeFilm() { await api("make", {id: S.pid, what: "film"}); toast("Making the film"); },
  async makePart() { await api("make", {id: S.pid, what: "film", targets: +$("#part").value}); toast("Making that part"); },
  async music() { const f = await pick("audio/*"); if (f[0]) { await send("music", "", f[0]); toast("Music added"); } },
  async noMusic() { await api("music_clear", {id: S.pid}); },
  async musicVolume(b) { await api("options", {id: S.pid, options: {music_volume: +b.value}}); },
  async install() {
    const r = S.setup.setup.components.filter(c => S.parts[c.id] && !c.ready && c.possible).map(c => c.id);
    await api("install", {parts: r, license: !!S.lic}); toast("Installing. You can keep working"); await load.setup();
  },
  uninstall(b) { const c = S.setup.setup.components.find(x => x.id === b.dataset.id); actions._yes = async () => { await api("uninstall", {part: c.id}); S.parts = null; await load.setup(); };
    show(`<h2>Remove ${esc(c.name)}?</h2><p>This deletes the copy this app installed, with its models. Your movies stay.</p><div class="row end" style="margin-top:16px"><button data-do="close">Keep it</button><button class="del" data-do="yes">Remove</button></div>`); },
  async engine(b) { await api("engine", {name: b.dataset.id, on: b.dataset.on === "1"}); toast(b.dataset.on ? "Starting…" : "Stopped"); setTimeout(load.engines, 1500); },
  async saveSettings() {
    const v = {};
    for (const e of $$("[data-set]")) v[e.dataset.set] = e.type === "checkbox" ? e.checked : e.type === "number" ? Math.min(95, Math.max(60, +e.value || 82)) : e.value;
    for (const e of $$("[data-key]")) if (e.value.trim()) v[e.dataset.key] = e.value.trim();
    if (v.projects_dir === S.settings.projects_dir) delete v.projects_dir;
    S.settings = (await api("settings", {values: v})).settings; await load.engines(); draw(true); toast("Saved");
  }
};
async function bring(id, file) { await send("picture", id, file); S.prompts = null; toast("Picture added"); await poll(); }
async function many(files) {
  if (!files.length) return;
  const rows = (await api("prompts", {id: S.pid})).prompts, used = new Set(), jobs = [], rest = [];
  for (const f of files) {
    const n = f.name.toUpperCase().replace(/[\s-]+/g, "_"), hit = rows.find(r => !used.has(r.id) && new RegExp(`(^|[^A-Z0-9])${r.label.toUpperCase()}([^0-9]|$)`).test(n));
    if (hit) { used.add(hit.id); jobs.push([hit, f]); } else rest.push(f);
  }
  const empty = rows.filter(r => !r.image && !used.has(r.id));
  rest.sort((a, b) => a.lastModified - b.lastModified || a.name.localeCompare(b.name, undefined, {numeric: true})).forEach((f, i) => empty[i] && jobs.push([empty[i], f]));
  let n = 0;
  for (const [r, f] of jobs) { await send("picture", r.id, f); toast(`${++n} of ${jobs.length} pictures added`); }
  if (jobs.length < files.length) toast(`${files.length - jobs.length} pictures had no empty shot left`, 1);
  S.prompts = null; await poll();
}
function keepDraft() { const f = $("#newForm"); if (f) { S.draft.story = f.story.value; S.draft.title = f.title.value; S.draft.options = {...S.draft.options, ...readOptions(f)}; } }

// ---- the workflow: every step, who does it, and whether it's connected ------------------------------------------
S.flowPid = "";
const STEP_ICON = {story: "✎", director: "☰", pictures: "▦", voices: "♪", clips: "▶", film: "✂", watch: "⇱"};
const STEP_WORDS = {story: "Your paragraph, or one from Stories", director: "Turns the story into cast, scenes and shots", pictures: "Draws the cast and one picture per shot", voices: "Reads the lines and the narrator", clips: "Brings each picture to life", film: "Joins clips, voices, music and subtitles", watch: "Play it, save it, send it"};
const STEP_JOBS = {director: ["bible", "scene"], pictures: ["cast", "image"], clips: ["video"], film: ["film"]};
const STEP_RUN = {pictures: ["images", "Draw missing"], clips: ["clips", "Make missing"], film: ["film", "Put together"]};
function flowNode(n, f) {
  const jobs = S.state.jobs.filter(j => live(j) && (j.pid === S.flowPid && (STEP_JOBS[n.id] || []).includes(j.kind) || n.part && j.kind === n.part)), now = jobs.find(j => j.status === "running");
  const said = f.checked ? f.checked[n.id] : undefined, why = said || n.why || "", ok = n.ok && !said, full = n.of > 0 && n.done >= n.of, before = {clips: "pictures", film: "pictures", pictures: "director"}[n.id], run = before && (f.steps.find(x => x.id === before).done || 0) > 0 ? STEP_RUN[n.id] : null;
  const cls = now ? "run" : !ok ? "bad" : full ? "full" : "ok";
  return `<section class="node ${cls}" data-node="${n.id}" aria-label="${n.name}"><div class="row nh"><span class="ico" aria-hidden="true">${STEP_ICON[n.id]}</span><b class="grow">${n.name}</b>${n.of > 0 ? `<span class="pill ${full ? "ok" : ""}">${n.of === 1 ? (full ? "Done" : "Not yet") : `${n.done} of ${n.of}`}</span>` : `<span class="pill ${ok ? "ok" : "warn"}">${ok ? said === "" && f.checked ? "Checked" : "Ready" : "Not connected"}</span>`}</div>
   <div class="small mut">${STEP_WORDS[n.id]}</div>
   ${n.pick ? `<select data-flow="${n.pick.key}" aria-label="Who does this: ${n.name}">${n.pick.rows.map(([v, t, has]) => `<option value="${v}" ${v === n.pick.value ? "selected" : ""} ${has || v === n.pick.value ? "" : "disabled"}>${esc(t)}${has ? "" : n.pick.key === "director" && v !== "ollama" ? " (needs a key)" : " (not installed)"}</option>`).join("")}</select>${n.pick.value === "auto" && n.by ? `<div class="small">Now: ${esc(n.by)}</div>` : ""}` : `<div class="small">${esc(n.by)}</div>`}
   ${now ? `${bar(now)}<div class="small mut">${esc(now.note || now.title)} ${pace(now)}</div>` : why ? `<div class="small warnt">${esc(why)}</div>` : ""}
   <div class="row nf">${!ok && !now && n.part ? `<button class="sm acc" data-go="setup">Install</button>` : ""}${ok && !now && run && S.flowPid && !full ? `<button class="sm" data-do="flowRun" data-what="${run[0]}">${run[1]}</button>` : ""}${n.go && !(REMOTE && n.go === "phone") ? `<button class="sm ghost" data-go="${n.go}">${{find: "Get a story", voices: "Try the voices", phone: "Connect a phone"}[n.go]}</button>` : ""}${n.id === "watch" && S.flowPid ? `<button class="sm" data-open="${S.flowPid}">Open the movie</button>` : ""}</div></section>`;
}
function workflowPage() {
  const f = S.flow, films = S.state.projects;
  if (!f) { load.workflow().catch(e => toast(e.message, 1)); return `<div class="head"><h1>Workflow</h1></div><p class="mut">Looking at every step…</p>`; }
  const broken = f.steps.filter(n => !n.ok || f.checked && f.checked[n.id]), p = films.find(x => x.id === S.flowPid);
  return `<div class="head"><div><h1>Workflow</h1><p>How your story becomes a film, step by step. Choose who does each one.</p></div><div class="row"><button data-do="checkFlow">Check the connections</button><button class="acc" data-do="connectAll">Connect everything</button></div></div>
   <div class="row" style="margin-bottom:14px"><label class="small" for="flowFilm">Follow a movie</label><select id="flowFilm" style="width:auto;max-width:320px">${opt([["", "None"], ...films.map(x => [x.id, x.title])], S.flowPid)}</select>${p ? `${p.stage === "done" ? `<span class="pill ok">Finished</span>` : p.autopilot && S.state.jobs.some(j => live(j) && j.pid === p.id) ? `<span class="pill acc">Working</span>` : `<button class="acc sm" data-do="flowAll">Run every step</button>`}${p.forecast && p.stage !== "done" ? `<span class="small mut">${filmPace(p.forecast)}</span>` : ""}` : ""}<span class="grow"></span><span class="small ${broken.length ? "warnt" : "okt"}">${broken.length ? `${broken.length} ${broken.length === 1 ? "step needs" : "steps need"} attention` : f.checked ? "Every connection works" : "Everything is connected"}</span></div>
   <div class="flow"><svg id="wires" aria-hidden="true"></svg>${f.steps.map(n => flowNode(n, f)).join("")}</div>
   <div class="card"><h2>Your own ComfyUI workflows</h2><p class="mut">Found a workflow you like on the internet? In ComfyUI choose Workflow, then Export (API), and bring the file here. The app finds the places for the prompt, picture, size and seed and connects them by itself.</p>
    ${["image", "video"].map(k => `<div class="item"><div class="grow"><b>${k === "image" ? "Pictures" : "Clips"}</b> <span class="mut small">${f.own[k] ? "Your workflow is connected" : "Uses the built-in workflow"}</span></div>${f.own[k] ? `<button class="sm ghost" data-do="dropFlow" data-id="${k}">Use the built-in one</button>` : ""}<button class="sm" data-do="addFlow" data-id="${k}">${f.own[k] ? "Replace" : "Bring a workflow"}</button></div>`).join("")}
    <details class="small"><summary>Save a built-in workflow as a file</summary><p class="mut">Open it in ComfyUI, change what you like, export it again and bring it back.</p><div class="row">${[["klein", "Pictures: FLUX.2 Klein"], ["zimage", "Pictures: Z-Image"], ["ltx", "Clips: LTX-2.5"], ["h3", "Clips: MiniMax H3"], ["fasth3", "Clips: FastH3"]].map(([k, t]) => `<button class="sm" data-do="saveFlow" data-id="${k}">${t}</button>`).join("")}</div></details>
    ${f.comfy_url && !REMOTE ? `<p class="small"><a href="${esc(f.comfy_url)}" target="_blank" rel="noopener">Open ComfyUI</a> to see and edit workflows as boxes and lines.</p>` : ""}</div>`;
}
function wires() {
  const box = $(".flow"), svg = $("#wires");
  if (!box || !S.flow) return;
  const o = box.getBoundingClientRect(), at = id => { const n = $(`[data-node="${id}"]`, box); return n && {r: n.getBoundingClientRect(), n}; };
  svg.setAttribute("viewBox", `0 0 ${o.width} ${o.height}`);
  svg.innerHTML = S.flow.links.map(([a, b]) => {
    const A = at(a), B = at(b); if (!A || !B) return "";
    const p = A.r, q = B.r, cls = B.n.classList.contains("run") ? "run" : A.n.classList.contains("bad") || B.n.classList.contains("bad") ? "bad" : "ok";
    if (q.left > p.right - 4) { const x1 = p.right - o.left, y1 = p.top + p.height / 2 - o.top, x2 = q.left - o.left, y2 = q.top + q.height / 2 - o.top, m = Math.max(14, (x2 - x1) / 2); return `<path class="${cls}" d="M${x1} ${y1}C${x1 + m} ${y1} ${x2 - m} ${y2} ${x2} ${y2}"/>`; }
    const x1 = p.left + p.width / 2 - o.left, y1 = p.bottom - o.top, x2 = q.left + q.width / 2 - o.left, y2 = q.top - o.top, m = Math.max(10, (y2 - y1) / 2); return `<path class="${cls}" d="M${x1} ${y1}C${x1} ${y1 + m} ${x2} ${y2 - m} ${x2} ${y2}"/>`;
  }).join("");
}
addEventListener("resize", wires);

// ---- voices -----------------------------------------------------------------------------------------------------
S.say = {text: "", voice: "bm_george", speed: 1};
function voicesPage() {
  const v = S.say, r = S.speeches;
  if (!r) { load.voices().catch(e => toast(e.message, 1)); return `<div class="head"><h1>Voices</h1></div><p class="mut">Loading…</p>`; }
  return `<div class="head"><div><h1>Voices</h1><p>Turn any text or document into speech. It works on this computer, without internet.</p></div></div>
   <div class="card"><label class="f" for="say" style="margin-top:0">Text</label><textarea id="say" class="story" data-say="text" maxlength="4000" placeholder="Long ago, in a village by a wide river, a drum sounded every night…">${esc(v.text)}</textarea>
    <div class="row"><button class="sm" data-do="openDoc" data-to="say">Open a document</button><span class="small mut">Word (.docx) or text, up to 4,000 letters at a time</span></div>
    <div class="cols"><div><label class="f" for="sayVoice">Voice</label><select id="sayVoice" data-say="voice">${opt(Object.entries(S.choices.voices), v.voice)}</select></div><div><label class="f" for="saySpeed">Speed</label><select id="saySpeed" data-say="speed">${opt([["0.8", "Slow"], ["0.9", "A little slow"], ["1", "Normal"], ["1.1", "A little fast"], ["1.25", "Fast"]], String(v.speed))}</select></div></div>
    <div class="row" style="margin-top:14px"><button class="acc" data-do="speak" ${S.speaking ? "disabled" : ""}>${S.speaking ? "Reading…" : "Read it aloud"}</button><span class="small mut">${r.ready ? "" : "The first time, the voices are fetched: about 110 MB."}</span></div></div>
   ${r.speeches.length ? `<div class="card"><h2>Recordings</h2>${r.speeches.map(x => `<div class="item"><div class="grow"><b class="one">${esc(x.text)}</b><div class="small mut">${esc((S.choices.voices[x.voice] || "").split(",")[0])}, ${clock(x.seconds)}</div><audio controls preload="none" src="/speech/${x.file}"></audio></div><a class="btn sm" href="/speech/${x.file}" download="speech-${x.id}.wav">Save</a><button class="sm ghost del" data-do="dropSpeech" data-id="${x.id}">Delete</button></div>`).join("")}</div>` : ""}`;
}

// ---- phone ------------------------------------------------------------------------------------------------------
const ago = t => { const s = Date.now() / 1000 - t; return s < 20 ? "just now" : s < 5400 ? `${Math.max(1, Math.round(s / 60))} min ago` : `${Math.round(s / 3600)} h ago`; };
function phonePage() {
  const v = S.share, u = S.state.update || {};
  if (REMOTE) return `<div class="head"><h1>Phone</h1></div><div class="card"><h2>You're connected</h2><p class="mut">This is the app on your computer. Films are made there, so keep it switched on and stay on the same Wi-Fi.</p></div>
   ${/wv\)/.test(navigator.userAgent) ? phoneUpdate() || `<div class="card"><h2>Phone app</h2><p class="mut">Your phone app is up to date. New features arrive by themselves when the computer is updated.</p></div>` : `<div class="card"><h2>Keep it on your home screen</h2><p><b>Android:</b> <a href="${esc(u.apk || "https://github.com/adamu3k/adatech-ai-gen/releases/latest")}">Get the Android app</a>, or open the browser menu and choose Add to Home screen.</p><p><b>iPhone:</b> press Share in Safari, then Add to Home Screen.</p></div>`}`;
  if (!v) { load.phone().catch(e => toast(e.message, 1)); return `<div class="head"><h1>Phone</h1></div><p class="mut">Loading…</p>`; }
  const near = v.seen.at && Date.now() / 1000 - v.seen.at < 30;
  return `<div class="head"><div><h1>Phone</h1><p>Use this app from your phone, a tablet or another computer. The work is still done here.</p></div></div>
   ${v.on ? `<div class="card" id="share"><div class="row top"><div class="grow"><h2>1. Scan this code</h2><p>Connect the phone to the same Wi-Fi, open its camera and point it at the code. The app opens, already signed in.</p><h2 style="margin-top:16px">Or use the Android app</h2><p>Open it, press <b>Find my computer</b>, then type this key:</p><p><b class="sel key">${esc(v.key)}</b></p>
     <details class="small"><summary>Type the address instead</summary>${v.urls.map(x => `<p><b class="sel">${esc(x)}</b></p>`).join("") || `<p class="err">This computer isn't on a network.</p>`}</details></div>${v.qr ? `<img class="qr" src="${v.qr}" alt="Code to open the app on a phone">` : ""}</div>
     <div class="whole row"><span class="dot ${near ? "ok" : v.seen.at ? "" : "warn"}"></span><span class="grow">${v.seen.at ? `${esc(v.seen.who)} connected ${ago(v.seen.at)}.` : "No phone has connected yet."}</span></div></div>
     ${v.windows ? `<div class="card row"><div class="grow"><h2>2. The phone can't connect?</h2><p class="mut">Windows usually blocks phones until you allow them. Press the button and choose Yes. Only devices on your own network get in.</p></div><button class="${v.seen.at ? "" : "acc"}" data-do="firewall">Let phones through</button></div>` : ""}
     <div class="card row top"><div class="grow"><h2>Get the Android app</h2><p class="mut">Scan this code with the phone, download the file and open it. If Android asks, allow your browser to install apps. On an iPhone, open the first code in Safari, press Share, then Add to Home Screen.</p></div>${v.qr_apk ? `<img class="qr small-qr" src="${v.qr_apk}" alt="Code to download the Android app">` : ""}</div>
     <div class="card"><h2>Who can use it</h2><p class="mut">Anyone on your network who has the key can use the app, so share it only with people you trust. A new key signs everyone out.</p><div class="row" style="margin-top:10px"><button data-do="share" data-id="new">Make a new key</button><button class="ghost" data-do="share" data-id="off">Turn phone access off</button></div></div>`
   : `<div class="card"><h2>Phone access is off</h2><p class="mut">Turn it on to write stories, check pictures, follow the time left and watch films on your phone.</p><button class="acc big" data-do="share" style="margin-top:12px">Turn on phone access</button></div>`}`;
}

// ---- updates ----------------------------------------------------------------------------------------------------
const older = (a, b) => { const x = a.split(".").map(Number), y = b.split(".").map(Number); for (let i = 0; i < 3; i++) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) < (y[i] || 0); return false; };
function phoneUpdate() {        // the phone app is only a frame around these pages, so it rarely needs renewing
  const m = navigator.userAgent.match(/AdatechApp\/([\d.]+)/), u = S.state.update || {};
  if (!/wv\)/.test(navigator.userAgent) || !u.apk || m && !older(m[1], "1.3.0")) return "";
  return `<div class="notice"><div class="grow"><b>There's a newer phone app</b><div class="small mut">Download it and open the file to install it over this one.</div></div><a class="btn" href="${esc(u.apk)}">Get it</a></div>`;
}
function updateNotice() {
  const u = S.state.update;
  if (!u || !u.newer || S.laterFor === u.latest) return "";
  return `<div class="notice"><div class="grow"><b>Version ${esc(u.latest)} is ready</b><div class="small mut">Your movies, settings and engines stay as they are.</div></div><button class="acc" data-do="askUpdate">Update</button><button class="ghost" data-do="laterUpdate">Later</button></div>`;
}
function updateCard() {
  const u = S.upd, s = S.settings || {};
  if (!u) { load.update().catch(() => 0); return ""; }
  return `<div class="card" id="updates"><div class="row"><div class="grow"><h2 style="margin:0 0 2px">Updates</h2><div class="mut">You have version ${esc(u.now)}.${u.newer ? ` <b class="okt">Version ${esc(u.latest)} is ready.</b>` : u.latest ? ` That's the newest one. Checked ${ago(u.checked)}.` : ""}</div></div><button data-do="checkUpdate">Check for updates</button>${u.newer ? `<button class="acc" data-do="askUpdate">Update</button>` : ""}</div>
   ${u.missed ? `<p class="err small">The update to ${esc(u.missed)} didn't finish. Try it again, or get it from the <a href="${esc(u.page)}" target="_blank" rel="noopener">download page</a>.</p>` : ""}${u.error ? `<p class="err small">${esc(u.error)}</p>` : ""}
   <label class="c"><input type="checkbox" data-now="check_updates" ${s.check_updates ? "checked" : ""}><span>Look for a new version once a day</span></label></div>`;
}
function updateWindow() {
  const u = S.state && S.state.update || {}, n = S.updating;
  if (!n) return;
  const html = u.error ? `<h2>The update didn't work</h2><p class="err">${esc(u.error)}</p><p class="mut">Nothing was changed.</p><div class="row end"><a class="btn" href="${esc(S.upd ? S.upd.page : "")}" target="_blank" rel="noopener">Download page</a><button data-do="endUpdate">Close</button></div>`
    : `<h2>Updating to version ${esc(n)}</h2>${bar({progress: u.progress || 0})}<p>${esc(u.note || "Starting")}</p><p class="mut small">The app closes and opens again by itself. This takes a minute or two.</p>`;
  if (dlg.innerHTML !== html || !dlg.open) show(html);
}

// ---- examples ---------------------------------------------------------------------------------------------------
const madeHere = () => { if (!S.samples) { load.samples().catch(() => 0); return ""; } return S.samples.length ? `<div class="head" style="margin:26px 0 12px"><h2 style="margin:0">Made with this app</h2></div><div class="ideas films">${S.samples.map(sampleCard).join("")}</div>` : ""; };
const sampleCard = x => `<div class="card sample"><video controls preload="none" playsinline poster="/${x.pictures[x.pictures.length - 1]}" src="/${x.film}"></video><h2>${esc(x.title)}</h2><p>${esc(x.logline)}</p><p class="mut small">${esc(x.made)}</p><div class="strip">${x.pictures.map(f => `<img src="/${f}" alt="" loading="lazy">`).join("")}</div><div class="row"><button class="acc sm" data-do="openSample" data-id="${x.id}">See how it was made</button><button class="sm" data-do="sampleStory" data-id="${x.id}">Use this story</button></div></div>`;
function samplesTab() {
  const r = S.samples;
  if (!r) { load.samples().catch(() => 0); return `<p class="mut">Loading…</p>`; }
  return r.length ? `<p class="mut" style="margin-bottom:14px">These short films were made with this app. Open one to see its script, pictures and clips, and change anything you like.</p><div class="ideas films">${r.map(sampleCard).join("")}</div>` : `<div class="empty"><b>No examples in this copy</b></div>`;
}

Object.assign(actions, {
  async checkFlow() { S.flow = await api("workflow", {id: S.flowPid, check: true}); draw(true); const n = Object.values(S.flow.checked).filter(Boolean).length; toast(n ? `${n} ${n === 1 ? "step needs" : "steps need"} attention` : "Every connection works", n > 0); },
  async connectAll() {
    const r = await api("connect"); await load.engines(); await load.workflow(); await poll();
    if (!r.fixed.length && !r.installing.length && !r.asks.length) return actions.checkFlow();
    show(`<h2>Connecting everything</h2>${r.fixed.map(t => `<p>✓ ${esc(t)}</p>`).join("")}${r.installing.length ? `<p>The missing parts are being installed now. You can follow them in Setup.</p>` : ""}${r.asks.length ? `<p>${esc(r.asks.join(" and "))} can also run on this computer. Read and accept its licence in Setup first.</p>` : ""}<div class="row end" style="margin-top:16px"><button data-do="close">Close</button><button class="acc" data-do="toSetup">Open Setup</button></div>`);
  },
  toSetup() { close(); go("setup"); },
  async flowRun(b) { const r = await api("make", {id: S.flowPid, what: b.dataset.what}); toast(r.queued ? `${r.queued} added to the queue` : "Nothing is missing"); await load.workflow(); },
  async flowAll() { await api("autopilot", {id: S.flowPid}); toast("Started. It stops when it needs your approval"); await poll(); },
  async addFlow(b) { const f = await pick(".json,application/json"); if (!f[0]) return; const r = await send("workflow", b.dataset.id, f[0]); await load.workflow(); toast("Connected: " + r.found.join(", ")); },
  async dropFlow(b) { await api("workflow_drop", {kind: b.dataset.id}); await load.workflow(); toast("The built-in workflow is used again"); },
  async saveFlow(b) { const r = await api("workflow_file", {which: b.dataset.id}), a = document.createElement("a"); a.href = URL.createObjectURL(new Blob([JSON.stringify(r.workflow, null, 1)], {type: "application/json"})); a.download = r.name; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 5000); },
  async speak() {
    if (!S.say.text.trim()) throw new Error("Type or open some text first.");
    S.speaking = true; draw(true);
    try { const r = await api("speak", S.say); await load.voices(); new Audio("/speech/" + r.speech.file).play().catch(() => 0); } finally { S.speaking = false; draw(true); }
  },
  async dropSpeech(b) { S.speeches = await api("speeches", {drop: b.dataset.id}); draw(true); },
  async openDoc(b) {
    const f = await pick(".docx,.txt,.md,.srt"); if (!f[0]) return;
    const d = (await send("document", "", f[0])).document, to = b.dataset.to, most = to === "say" ? 4000 : to === "w-rough" ? 3000 : 6000, t = d.text.slice(0, most), e = $("#" + to);
    e.value = t; if (to === "say") S.say.text = t; else if (to === "w-rough") S.write.rough = t; else { const n = $("#n-title"); if (n && !n.value) n.value = d.title; keepDraft(); }
    toast(d.text.length > most ? `Added the first ${most.toLocaleString()} letters` : "Added");
  },
  async firewall() { await api("firewall"); toast("Done. Try the phone again"); },
  async checkUpdate() { S.upd = (await api("update", {check: true})).update; await poll(); draw(true); toast(S.upd.newer ? `Version ${S.upd.latest} is ready` : "You have the newest version"); },
  laterUpdate() { S.laterFor = S.state.update.latest; draw(true); },
  async askUpdate() {
    await load.update(); const u = S.upd, busy = S.state.jobs.some(j => j.status === "running");
    show(`<h2>Update to version ${esc(u.latest)}</h2><p>${u.can ? `This downloads ${u.size > 2 ** 20 ? Math.round(u.size / 2 ** 20) + " MB" : "a small file"} from GitHub, then the app closes and opens again. Your movies, settings and engines stay as they are.` : u.kind === "source" ? "This copy runs from its source code. Get the new version with git pull." : "This portable copy can't replace itself. Download the new version and unpack it over this one."}</p>${busy ? `<p class="warnt">Something is being made right now. It starts again after the update.</p>` : ""}${u.notes ? `<details><summary>What's new</summary><div class="pre small">${esc(u.notes.replace(/[*#`]/g, ""))}</div></details>` : ""}<div class="row end" style="margin-top:16px"><button data-do="close">Not now</button>${u.can ? `<button class="acc" data-do="doUpdate">Update now</button>` : `<a class="btn" href="${esc(u.page)}" target="_blank" rel="noopener">Open the download page</a>`}</div>`);
  },
  async doUpdate() { await api("update_install"); S.updating = S.upd.latest; await poll(); updateWindow(); },
  endUpdate() { S.updating = ""; close(); load.update(); },
  async openSample(b) { const r = await api("sample_open", {sample: b.dataset.id}); open(r.id, "scenes"); toast("Copied into your projects"); },
  sampleStory(b) { const x = S.samples.find(s => s.id === b.dataset.id); useText(x.title, x.story, false); },
  async pauseQueue(b) { await api("queue", {op: b.dataset.op}); await poll(); draw(true); toast(b.dataset.op === "pause" ? "Paused. What is running finishes first" : "Going on"); },
  async clearQueue() { await api("queue", {op: "clear"}); await poll(); draw(true); },
  async firstJob(b) { await api("queue", {op: "first", job: b.dataset.id}); await poll(); draw(true); toast("It's next"); },
  async retryJob(b) { await api("queue", {op: "retry", job: b.dataset.id}); await poll(); draw(true); toast("Added to the queue again"); }
});
Object.assign(pages, {workflow: workflowPage, voices: voicesPage, phone: phonePage});
document.addEventListener("change", async e => {
  const t = e.target;
  try {
    if (t.dataset.flow) { S.settings = (await api("settings", {values: {[t.dataset.flow]: t.value}})).settings; t.blur(); await load.workflow(); toast("Saved"); }
    if (t.id === "flowFilm") { S.flowPid = t.value; t.blur(); await load.workflow(); }
    if (t.dataset.now) S.settings = (await api("settings", {values: {[t.dataset.now]: t.checked}})).settings;
    if (t.dataset.say) S.say[t.dataset.say] = t.dataset.say === "speed" ? +t.value : t.value;
  } catch (x) { toast(x.message, 1); }
});
document.addEventListener("input", e => {
  if (e.target.dataset.say === "text") S.say.text = e.target.value;
  if (e.target.id === "helpFind") { const w = e.target.value.toLowerCase().split(/\s+/).filter(Boolean); $$("[data-help]").forEach(d => { d.hidden = !w.every(x => d.textContent.toLowerCase().includes(x)); }); }
});

// ---- drawing and polling ----------------------------------------------------------------------------------------
function draw(force) {
  if (!S.state || !S.choices || dlg.open) return;
  const run = S.state.jobs.find(j => j.status === "running"), side = $("#sideJob");
  side.hidden = !run;
  if (run) side.innerHTML = `<b>${esc(run.title)}</b>${bar(run)}${esc(run.note)}${pace(run) ? `<span class="pace">${pace(run)}</span>` : ""}`;
  const u = S.state.update || {}, ver = $("#ver"); ver.innerHTML = `<span>Version ${esc(S.state.version)}</span><button class="${u.newer ? "acc" : "ghost"} sm" data-do="${u.newer ? "askUpdate" : "checkUpdate"}">${u.newer ? "Update" : "Check for updates"}</button>`;
  $$("#nav button").forEach(b => { const on = b.dataset.go === (S.page === "project" ? "projects" : S.page); b.classList.toggle("on", on); on ? b.setAttribute("aria-current", "page") : b.removeAttribute("aria-current"); });
  const a = document.activeElement, typing = main.contains(a) && /INPUT|TEXTAREA|SELECT/.test(a.tagName) && a.type !== "checkbox";
  const form = S.page === "new" || S.page === "settings" || S.page === "voices" || (S.page === "project" && /story|options/.test(S.tab));
  const video = $("video.film", main);
  if (!force && (typing || (form && main.innerHTML && S.shown === S.page + S.tab) || (video && !video.paused) || $$("video,audio", main).some(x => !x.paused))) return;
  const html = pages[S.page]();
  if (html === S.html && S.shown === S.page + S.tab) return wires();
  const fresh = S.shown !== S.page + S.tab, top = main.scrollTop, focus = a && a.dataset && a.dataset.do ? `[data-do="${a.dataset.do}"]${a.dataset.id ? `[data-id="${a.dataset.id}"]` : ""}` : "";
  main.innerHTML = S.html = html; S.html = html; S.shown = S.page + S.tab; main.scrollTop = fresh ? 0 : top;
  wires();
  if (focus && !fresh) $(focus, main)?.focus({preventScroll: true});
}
function go(page) { if (S.page === "new") keepDraft(); S.page = page; S.shown = ""; if (page === "setup") load.setup(); if (page === "models") load.models().catch(e => toast(e.message, 1)); if (page === "find") (S.find.site === "ideas" ? load.ideas() : load.shelf()).catch(() => 0); if (page === "settings") { load.settings(); load.update().catch(() => 0); } if (page === "phone" || page === "settings") load.phone().catch(() => 0); if (page === "workflow") { if (S.flow) S.flow.checked = null; S.flowPid ||= (S.state.projects.find(p => p.stage !== "done") || {}).id || ""; load.workflow().catch(e => toast(e.message, 1)); } location.hash = page; draw(true); poll(); }
function open(id, tab = "scenes") { S.pid = id; S.view = null; S.prompts = null; S.sel = ""; S.tab = tab; S.page = "project"; S.shown = ""; location.hash = "project/" + id; draw(true); poll(); }
const load = {
  async workflow() { const old = S.flow && S.flow.checked, id = S.flowPid; const r = await api("workflow", {id}).catch(e => { if (id) { S.flowPid = ""; return api("workflow"); } throw e; }); S.flow = {...r, checked: old || null}; if (S.page === "workflow") draw(); },
  async voices() { S.speeches = await api("speeches"); if (S.page === "voices") draw(true); },
  async phone() { if (REMOTE) return; S.share = (await api("share")).share; if (S.page === "phone") draw(); else if (S.page === "settings") draw(true); },
  async update() { S.upd = (await api("update")).update; if (S.page === "settings") draw(true); },
  async samples() { S.samples = (await api("samples")).samples; if (S.page === "find" || S.page === "dash") draw(true); },
  async ideas() { const r = await api("ideas"); if (S.find.site === "ideas") { S.find.rows = r.ideas; if (!S.find.words) S.find.words = r.words; } if (S.page === "find") draw(true); },
  async shelf() { const r = await api("stories"); S.shelf = r.stories; S.shelfJob = r.job; if (S.page === "find") draw(true); },
  async models() { S.models = await api("models"); if (S.page === "models") draw(true); },
  async setup() { S.setup = await api("setup"); if (S.partsAfter && S.setup) { S.parts = Object.fromEntries(S.setup.setup.components.map(c => [c.id, S.partsAfter.includes(c.id)])); S.partsAfter = null; } if (S.page === "setup") draw(true); },
  async engines() { S.engines = await api("engines", {fresh: true}); draw(); },
  async settings() { S.settings = (await api("settings")).settings; if (S.page === "settings") draw(true); }
};
let timer, polling = false, ticks = 0, wasInstalling = false;
async function poll() {
  if (polling) return;
  polling = true; clearTimeout(timer);
  try {
    S.state = await api("state");
    if (S.page === "project") {
      const id = S.pid, v = await api("project", {id});
      if (id === S.pid) {
        const key = p => JSON.stringify([p.characters, p.scenes, p.options]);
        if (S.prompts && S.view && key(S.view.project) !== key(v.project)) S.prompts = null;
        S.view = v;
      }
    }
    if (ticks++ % 6 === 0 && ["dash", "setup", "settings"].includes(S.page)) api("engines").then(e => { S.engines = e; draw(); }).catch(() => 0);
    const inst = S.state.jobs.some(j => live(j) && KINDS.includes(j.kind));
    if (S.page === "find" && S.find.site === "ideas") { const i = S.state.jobs.filter(j => j.kind === "ideas").pop(); if (i && i.status !== S.find.was) { S.find.was = i.status; await load.ideas(); } }
    const w = S.state.jobs.filter(j => j.kind === "story").pop();
    if (w && S.find.awaiting && !live(w)) { S.find.awaiting = false; await load.shelf(); if (w.status === "done" && S.page === "find" && !dlg.open) storyWindow(S.shelf[0]); else if (w.status === "done") toast("Your story is ready in Stories"); }
    const ct = S.state.jobs.filter(j => j.kind === "test").pop();
    if (S.page === "setup" && ct && S.tested !== ct.id + ct.status) { S.tested = ct.id + ct.status; await load.setup(); }
    if (S.page === "models" && (wasInstalling !== inst || inst && ticks % 6 === 0)) await load.models();
    if (S.page === "setup" && wasInstalling !== inst) { S.parts = null; load.setup(); }
    else if (S.page === "setup" && inst && ticks % 6 === 0) await load.setup();
    wasInstalling = inst;
    if (S.page === "workflow" && ticks % 2 === 0) await load.workflow();
    if (S.page === "phone") await load.phone();
    if (S.updating) { if (S.state.version === S.updating) return location.reload(); updateWindow(); }
    draw();
  } catch (e) { if (S.updating) { if (S.state) S.state.update = {...S.state.update, progress: 1, note: "The new version is being installed"}; updateWindow(); } else if (S.page === "project" && /can't be found/.test(e.message)) go("projects"); else toast(e.message, 1); }
  polling = false; timer = setTimeout(poll, document.hidden ? 6000 : S.updating ? 1000 : S.state && S.state.jobs.some(live) ? 1500 : 4000);
}

// ---- events -----------------------------------------------------------------------------------------------------
async function act(el) {
  const f = actions[el.dataset.do];
  if (!f) return;
  const b = el.tagName === "BUTTON"; if (b) el.disabled = true;
  try { await f(el); if (S.page === "project" || el.dataset.do === "cancel") { polling = false; await poll(); } }
  catch (e) { toast(e.message, 1); }
  finally { if (b) el.disabled = false; }
}
document.addEventListener("click", e => {
  const b = e.target.closest("[data-go],[data-open],[data-tab],button[data-do]");
  const row = e.target.closest("[data-row]");
  if (row && S.sel !== row.dataset.row) { S.sel = row.dataset.row; $$(".gem").forEach(g => g.classList.toggle("sel", g === row)); S.html = ""; }
  if (!b) return;
  if (b.dataset.go) go(b.dataset.go); else if (b.dataset.open) open(b.dataset.open);
  else if (b.dataset.tab) { S.tab = b.dataset.tab; draw(true); }
  else act(b);
});
document.addEventListener("change", async e => {
  const t = e.target;
  if (t.matches("input[data-do]")) act(t);
  if (t.dataset.part) { S.parts[t.dataset.part] = t.checked; draw(true); }
  if (t.id === "lic") S.lic = t.checked;
  if (t.id === "cardAs") { try { S.settings = (await api("settings", {values: {card_as: t.value}})).settings; t.blur(); S.parts = null; await load.setup(); } catch (x) { toast(x.message, 1); } }
  if (t.dataset.w) S.write[t.dataset.w] = t.value;
  if (t.id === "drive") { try { S.setup = await api("setup", {drive: t.value}); } catch (x) { toast(x.message, 1); } t.blur(); S.html = ""; draw(true); }
  if (S.page === "new" && ["style", "aspect", "theme", "moving"].includes(t.dataset.opt)) { keepDraft(); const id = t.id; draw(true); $("#" + id).focus(); }
  if (S.page === "project" && S.tab === "options" && ["style", "aspect", "theme", "moving"].includes(t.dataset.opt)) { S.view.project.options = {...proj().options, ...readOptions(main)}; draw(true); $("#" + t.id).focus(); }
});
document.addEventListener("input", e => { if (e.target.dataset.w) S.write[e.target.dataset.w] = e.target.value; });
document.addEventListener("submit", e => { e.preventDefault(); if (e.target.id === "findForm") actions.search().catch(x => toast(x.message, 1)); });
document.addEventListener("keydown", e => { if (e.key === "Escape" && tourAt >= 0) tour(-1); });
const onRow = e => e.target.closest && e.target.closest("[data-row]");
document.addEventListener("dragover", e => { if (S.page === "project") { e.preventDefault(); $$(".drop.over").forEach(d => d.classList.remove("over")); const r = onRow(e); if (r) $(".drop", r).classList.add("over"); } });
document.addEventListener("drop", async e => {
  if (S.page !== "project") return;
  e.preventDefault(); $$(".drop.over").forEach(d => d.classList.remove("over"));
  const files = [...e.dataTransfer.files].filter(f => f.type.startsWith("image/")), r = onRow(e), url = e.dataTransfer.getData("text/uri-list");
  try {
    if (r && files.length === 1) await bring(r.dataset.row, files[0]);
    else if (files.length) await many(files);
    else if (r && url) { await api("image_link", {id: S.pid, target: r.dataset.row, url}); S.prompts = null; await poll(); toast("Picture added"); }
  } catch (x) { toast(x.message, 1); }
});
document.addEventListener("paste", async e => {
  if (S.page !== "project" || S.tab !== "gemini" || dlg.open) return;
  const f = [...e.clipboardData.files].find(x => x.type.startsWith("image/"));
  if (!f) return;
  e.preventDefault();
  const id = S.sel || (S.prompts || []).find(r => !r.image)?.id;
  if (!id) return toast("Click the row this picture belongs to first", 1);
  try { await bring(id, f); const n = (await api("prompts", {id: S.pid})).prompts; S.prompts = n; S.sel = n.find(r => !r.image)?.id || ""; draw(true); $(".gem.sel")?.scrollIntoView({block: "center", behavior: "smooth"}); }
  catch (x) { toast(x.message, 1); }
});
(async () => {
  try {
    [S.choices, S.settings] = await Promise.all([api("choices"), api("settings").then(r => r.settings)]);
    const [p, id] = location.hash.slice(1).split("/");
    if (p === "project" && id) return open(id);
    if (pages[p] && p !== "project") S.page = p;
    if (S.page === "setup") load.setup().catch(e => toast(e.message, 1));
    if (S.page === "find") load.shelf().catch(() => 0);
    await poll();
  } catch (e) { main.innerHTML = `<div class="empty"><b>The app couldn't start</b>${esc(e.message)}</div>`; }
})();
