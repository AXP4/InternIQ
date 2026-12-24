// The dashboard page: asks the local server for data (GET) and sends button presses (POST).
// Every piece of text goes in with textContent, never as HTML, because posting text comes
// from other websites.

const main = document.getElementById("main");
let timer = null;

function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (v !== false && v != null) el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat(Infinity)) if (kid != null && kid !== false) el.append(kid instanceof Node ? kid : String(kid));
  return el;
}

async function get(path) {
  const r = await fetch(path);
  if (!r.ok) throw new Error(`${path}: ${r.status}`);
  return r.json();
}

async function post(path, body = {}) {
  const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json", "X-InternIQ": "1" }, body: JSON.stringify(body) });
  const data = await r.json().catch(() => ({ ok: false, message: `Error ${r.status}` }));
  toast(data.message, !data.ok);
  return data;
}

function toast(text, bad = false) {
  const t = document.getElementById("toast");
  t.textContent = text; t.className = bad ? "bad" : ""; t.style.display = "block";
  clearTimeout(t.hide); t.hide = setTimeout(() => (t.style.display = "none"), 4000);
}

function stamp() { document.getElementById("updated").textContent = "Updated " + new Date().toLocaleTimeString(); }
function hhmm(iso) { return iso ? new Date(iso).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : ""; }

// ---- Home ------------------------------------------------------------------------------

async function home() {
  const [health, now] = await Promise.all([get("/api/health"), get("/api/now")]);
  const job = now.job || {};
  const steps = job.steps || [];
  const hour = new Date().getHours();
  const hello = hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";

  const working = job.id
    ? h("div", { class: "panel" },
        h("div", { class: "row spread" }, h("h2", {}, "Working on now"),
          h("span", { class: "tag live" }, job.alive ? "Live · updates every 5 s" : "Worker stopped")),
        h("div", {}, h("div", { style: "font-size:20px;font-weight:600" }, job.company || job.label),
          h("div", { class: "muted" }, `${job.role || ""} · ${job.id}`)),
        h("ol", { class: "steps" }, steps.map((s, i) =>
          h("li", { class: i === steps.length - 1 ? "now" : "" }, h("span", { class: "mark" }), s.text, h("span", { class: "time" }, hhmm(s.at))))))
    : h("div", { class: "panel" }, h("h2", {}, "Working on now"),
        h("div", { style: "font-size:18px;font-weight:600" }, now.held ? `Queue held on ${now.held}` : "Nothing right now"),
        h("div", { class: "muted" }, now.held ? "Retry or Skip it in Settings or on Discord." : "Tap Apply on a Discord card, or queue a posting in Settings."));
  working.classList.add("wide");

  main.replaceChildren(
    h("div", { class: "row spread" },
      h("div", {}, h("h1", {}, `${hello}, Ali`),
        h("div", { class: "sub" }, now.paused ? "Paused: the daily check is skipping" : now.daily_on ? `Next daily check: ${now.next_check}` : "Daily check is off")),
      h("div", { class: "row" },
        h("button", { class: "btn", onclick: async () => { await post(now.paused ? "/api/resume" : "/api/pause"); render(); } }, now.paused ? "Resume" : "Pause"),
        h("button", { class: "btn primary", onclick: () => post("/api/run-check") }, "Run check now"))),
    h("section", { class: "cards", "aria-label": "Health" }, health.map(i =>
      h("div", { class: `card ${i.level}` },
        h("div", { class: "name" }, h("span", { class: `dot ${i.level}` }), i.name),
        h("div", { class: "state" }, i.state), h("div", { class: "detail" }, i.detail)))),
    h("div", { class: "split" }, working,
      h("div", { class: "panel narrow" }, h("h2", {}, "Queue"),
        now.queue.length ? now.queue.map(q => h("div", { class: "qitem" }, h("div", { style: "font-weight:500" }, q.company),
          h("div", { class: "muted", style: "font-size:12px" }, `${q.role}${q.due ? " · due " + q.due : ""}`)))
          : h("div", { class: "muted" }, "Empty"),
        h("div", { class: "row", style: "gap:24px;margin-top:auto" },
          h("div", { class: "stat" }, h("b", {}, now.submitted), h("span", {}, "Submitted")),
          h("div", { class: "stat" }, h("b", {}, now.queue.length), h("span", {}, "In queue")),
          h("div", { class: "stat" }, h("b", {}, now.drivers_waiting), h("span", {}, "Drivers waiting"))))));
  stamp();
}

// ---- Applications ----------------------------------------------------------------------

const appsView = { tab: "all", q: "", rows: [] };
const TABS = [["all", "All"], ["submitted", "Submitted"], ["active", "In progress"], ["waiting", "Waiting on you"], ["skip", "Skipped"], ["expired", "Expired"]];
const ACTIVE = ["queued", "pending", "fixing", "approved"];

async function applications() {
  appsView.rows = await get("/api/applications");
  const search = h("input", { type: "search", placeholder: "Company, role, site or posting ID", value: appsView.q, "aria-label": "Search", style: "flex:1 1 280px" });
  search.addEventListener("input", () => { appsView.q = search.value; drawApps(); });
  const pills = h("div", { class: "row", style: "gap:6px" });
  appsView.pills = pills;
  appsView.count = h("div", { class: "sub" });
  appsView.body = h("tbody");
  main.replaceChildren(
    h("div", {}, h("h1", {}, "Applications"), appsView.count),
    h("div", { class: "row" }, search, pills),
    h("div", { class: "tablebox" }, h("table", { class: "t" },
      h("thead", {}, h("tr", {}, ["Company", "Role", "Site", "Status", "Date", "Due"].map((c, i) =>
        h("th", { scope: "col", style: `width:${[24, 30, 12, 12, 11, 11][i]}%` }, c)))),
      appsView.body)));
  drawApps();
  stamp();
}

function drawApps() {
  const q = appsView.q.toLowerCase();
  const rows = appsView.rows.filter(r =>
    (appsView.tab === "all" || r.status === appsView.tab || (appsView.tab === "active" && ACTIVE.includes(r.status))) &&
    (!q || `${r.company} ${r.role} ${r.id} ${r.site}`.toLowerCase().includes(q)));
  appsView.count.textContent = `${appsView.rows.length} postings in the database · ${rows.length} shown`;
  appsView.pills.replaceChildren(...TABS.map(([k, label]) =>
    h("button", { class: "pill" + (appsView.tab === k ? " on" : ""), onclick: () => { appsView.tab = k; drawApps(); } }, label)));
  appsView.body.replaceChildren(...rows.slice(0, 500).map(r => h("tr", { onclick: () => detail(r.id), tabindex: "0", onkeydown: e => e.key === "Enter" && detail(r.id) },
    h("th", { scope: "row" }, h("div", {}, r.company), h("div", { class: "muted", style: "font-size:12px;font-weight:400" }, r.id)),
    h("td", {}, r.role), h("td", { class: "muted" }, r.site),
    h("td", {}, h("span", { class: `tag ${r.status}` }, r.status)),
    h("td", { class: "muted" }, r.date), h("td", { class: "muted" }, r.deadline))));
}

async function detail(id) {
  const d = await get(`/api/applications/${id}`);
  document.querySelector(".drawer")?.remove();
  const close = h("button", { class: "btn", onclick: () => drawer.remove() }, "Close");
  const facts = [["Posting", d.id], ["Location", d.location], ["Deadline", (d.deadline || "").replace("T", " ")],
    ["How to apply", d.procedure], ["Site", d.site], ["Status", d.application ? d.application.state : d.status],
    ["Agent said", d.decision ? `${d.decision.agent_decision}: ${d.decision.reason || ""}` : ""],
    ["You said", d.decision?.ali_decision || ""], ["Submitted", d.application?.submitted_at || ""]];
  const drawer = h("aside", { class: "drawer", "aria-label": "Posting details" },
    h("div", { class: "row spread" }, h("h2", {}, d.company), close),
    h("div", { style: "font-size:18px;font-weight:600" }, d.role),
    h("dl", {}, facts.filter(f => f[1]).map(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
    d.link ? h("a", { href: d.link, target: "_blank", rel: "noopener" }, "Open the employer's page") : null,
    d.files.length ? h("div", {}, h("h2", { style: "margin-bottom:8px" }, "Files"),
      d.files.map(f => h("div", {}, h("a", { href: `/files/${d.id}/${encodeURIComponent(f)}`, target: "_blank" }, f)))) : null,
    d.description ? h("div", {}, h("h2", { style: "margin-bottom:8px" }, "Description"), h("div", { class: "desc" }, d.description)) : null);
  document.body.append(drawer);
  close.focus();
}

// ---- Logs ------------------------------------------------------------------------------

const logView = { source: "errors" };
const SOURCES = [["errors", "Errors"], ["daily", "Daily check"], ["worker", "Worker"]];

async function logs() {
  const { lines } = await get(`/api/logs/${logView.source}`);
  const box = h("pre", { class: "log" }, lines.length ? lines.map(l => {
    const c = /error|traceback|failed|stopped|❌|refused/i.test(l) ? "e" : /warn|unsure|held|⏸️/i.test(l) ? "w" : /✅|submitted/i.test(l) ? "ok" : "";
    return h("span", { class: c }, l + "\n");
  }) : h("span", { class: "ok" }, logView.source === "errors" ? "No errors logged. 🎉" : "Empty"));
  main.replaceChildren(
    h("div", {}, h("h1", {}, "Logs"), h("div", { class: "sub" }, "Newest at the bottom · refreshes every 10 s")),
    h("div", { class: "row", style: "gap:6px" }, SOURCES.map(([k, label]) =>
      h("button", { class: "pill" + (logView.source === k ? " on" : ""), onclick: () => { logView.source = k; logs(); } }, label))),
    box);
  box.scrollTop = box.scrollHeight;
  stamp();
}

// ---- Settings --------------------------------------------------------------------------

async function settings() {
  const [s, now] = await Promise.all([get("/api/settings"), get("/api/now")]);
  const sw = (on, label, key) => h("button", { class: "switch", role: "switch", "aria-checked": String(on), "aria-label": label,
    onclick: async () => { await post("/api/settings", { [key]: !on }); settings(); } });
  const time = h("input", { type: "time", id: "time", value: s.daily_time });
  const max = h("input", { type: "number", id: "max", min: "1", max: "30", value: s.max_new, style: "width:90px" });
  const add = h("input", { type: "text", id: "add", placeholder: "154700", style: "width:120px" });
  const setting = (title, desc, control, forId) =>
    h("div", { class: "setting" }, h(forId ? "label" : "div", { class: "what", for: forId }, h("b", {}, title), h("span", { class: "muted" }, desc)), control);

  main.replaceChildren(
    h("div", {}, h("h1", {}, "Settings"), h("div", { class: "sub" }, "Approvals still happen on Discord: nothing here can submit an application.")),
    h("section", { class: "panel" }, h("h2", {}, "Daily check"),
      h("div", {},
        setting("Run the daily check", "Crawl Elevate and screen new postings (the Windows scheduled task)", sw(s.daily_on, "Run the daily check", "daily_on")),
        setting("Paused", "Keeps the task on but skips each run (same as !pause)",
          h("button", { class: "switch", role: "switch", "aria-checked": String(s.paused), "aria-label": "Paused",
            onclick: async () => { await post(s.paused ? "/api/resume" : "/api/pause"); settings(); } })),
        setting("Check time", "When the task runs each day", h("div", { class: "row" }, time,
          h("button", { class: "btn", onclick: () => post("/api/settings", { daily_time: time.value }) }, "Save")), "time"),
        setting("New postings per check", "Keeps visits to Elevate low and polite (1 to 30)", h("div", { class: "row" }, max,
          h("button", { class: "btn", onclick: () => post("/api/settings", { max_new: max.value }) }, "Save")), "max"),
        setting("Problem alerts in #log", "A health check every 30 minutes; posts only when something breaks or recovers",
          sw(s.alerts_on, "Problem alerts", "alerts_on")))),
    h("section", { class: "panel" }, h("h2", {}, "Queue"),
      h("div", {},
        setting("Held job", now.held ? `The queue is waiting on ${now.held}` : "Nothing is held right now",
          h("div", { class: "row" },
            h("button", { class: "btn", disabled: !now.held, onclick: async () => { await post("/api/hold/retry"); settings(); } }, "Retry"),
            h("button", { class: "btn", disabled: !now.held, onclick: async () => { await post("/api/hold/skip"); settings(); } }, "Skip"))),
        setting("Queue a posting", "Same as tapping Apply on its Discord card", h("div", { class: "row" }, add,
          h("button", { class: "btn primary", onclick: async () => { const r = await post("/api/queue", { id: add.value }); if (r.ok) add.value = ""; } }, "Add")), "add"))));
  stamp();
}

// ---- routing ---------------------------------------------------------------------------

const PAGES = { home: [home, 5000], applications: [applications, 0], logs: [logs, 10000], settings: [settings, 0] };

async function render() {
  const name = (location.hash.slice(1) || "home");
  const [fn, every] = PAGES[name] || PAGES.home;
  document.querySelectorAll(".nav a").forEach(a => a.classList.toggle("on", a.dataset.page === name));
  document.querySelector(".drawer")?.remove();
  clearInterval(timer);
  try { await fn(); } catch (e) { toast("Can't reach InternIQ: " + e.message, true); }
  if (every) timer = setInterval(() => fn().catch(() => {}), every);
}

addEventListener("hashchange", render);
addEventListener("keydown", e => { if (e.key === "Escape") document.querySelector(".drawer")?.remove(); });
render();
