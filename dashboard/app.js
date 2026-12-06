"use strict";
// Read-only dashboard. All task/event content is rendered via textContent only.
const REFRESH_MS = 5000;
const S = {
  events: new Map(), after: 0, tasks: [], nextCursor: null, cursor: 0, health: null, agents: null, metrics: null,
  lastOk: null, failures: 0, busy: false, selected: null, detail: null, gap: false,
  filters: { q: "", status: "", target: "", created_by: "", project_id: "" },
  commsFilter: { dir: "", task: "" }, actFilter: { task: "", actor: "", kind: "" }, period: "all",
};

const $ = (s) => document.querySelector(s);
function el(tag, attrs, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (k === "class") e.className = v; else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null) e.setAttribute(k, v);
  }
  for (const k of kids.flat()) if (k !== null && k !== undefined) e.append(k instanceof Node ? k : document.createTextNode(String(k)));
  return e;
}
const fmt = (s) => (s ? new Date(s).toLocaleString(undefined, { timeZoneName: "short" }) : "—");
const who = (a) => el("span", { class: "who " + a }, a === "runner" ? "claude (runner)" : a);
const stBadge = (s) => el("span", { class: "st " + s }, s);

async function api(path) {
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), 10000);
  try {
    const r = await fetch("/api/" + path, { signal: ctl.signal, credentials: "same-origin" });
    if (r.status === 401) throw new Error("sessão expirada: reabra pelo link de login");
    const j = await r.json();
    if (!r.ok) throw new Error(j.error + (j.code ? " " + j.code : "") + (j.status ? " (" + j.status + ")" : ""));
    return j;
  } finally { clearTimeout(t); }
}

function periodFrom() {
  const h = { "24h": 24, "7d": 168, "30d": 720 }[S.period];
  return h ? new Date(Date.now() - h * 3600e3).toISOString().replace(/\.\d+Z$/, "Z") : "";
}

async function refresh() {
  if (S.busy) return; // never overlap requests
  S.busy = true;
  try {
    S.health = await api("health");
    // incremental events by cursor
    let more = true, guard = 0;
    while (more && guard++ < 20) {
      const r = await api("events?after=" + S.after + "&limit=500");
      if (r.truncated) S.gap = true;
      for (const e of r.events) S.events.set(e.sequence, e);
      S.after = r.next_after; more = r.has_more;
    }
    const qs = new URLSearchParams(Object.entries(S.filters).filter(([, v]) => v));
    qs.set("limit", "25"); qs.set("cursor", String(S.cursor));
    const t = await api("tasks?" + qs);
    S.tasks = t.tasks; S.nextCursor = t.next_cursor;
    S.agents = await api("agents");
    const f = periodFrom();
    S.metrics = await api("metrics" + (f ? "?from=" + encodeURIComponent(f) : ""));
    if (S.selected) S.detail = await api("tasks/" + encodeURIComponent(S.selected));
    S.lastOk = new Date(); S.failures = 0;
  } catch (e) {
    S.failures++; S.error = e.message;
  } finally {
    S.busy = false;
    header(); render();
    const delay = S.failures ? Math.min(60000, REFRESH_MS * 2 ** S.failures) : REFRESH_MS;
    setTimeout(refresh, delay);
  }
}

function agentState(comp) {
  if (!comp) return ["sem sinal", "bad"];
  const age = (Date.now() - new Date(comp.last_seen)) / 1000;
  const cad = (S.agents?.cadence?.poll_seconds || 30);
  if (age <= cad * 2.5) return ["ativo (" + Math.round(age) + "s)", "ok"];
  if (age <= cad * 10) return ["atrasado (" + Math.round(age) + "s)", "warn"];
  return ["sem sinal há " + Math.round(age / 60) + " min", "bad"];
}
function latestFor(role) {
  return (S.agents?.agents || []).filter((a) => a.role === role).sort((a, b) => (a.last_seen < b.last_seen ? 1 : -1))[0];
}

function header() {
  const hb = $("#h-bridge");
  if (S.health) { hb.textContent = "bridge: ok · " + S.health.latency_ms + " ms"; hb.className = "pill ok"; }
  if (S.failures) { hb.textContent = "bridge: falha (" + S.error + ")"; hb.className = "pill bad"; }
  $("#h-mode").textContent = "modo: " + (S.health?.mode || "?");
  const box = $("#h-agents"); box.replaceChildren();
  for (const role of ["claude", "muse", "runner"]) {
    const [txt, cls] = role === "runner" && !S.agents?.runner_enabled && !latestFor("runner") ? ["desativado", "warn"] : agentState(latestFor(role));
    box.append(el("span", { class: "pill " + cls, title: "último sinal autenticado" }, role + ": " + txt), " ");
  }
  $("#h-sync").textContent = S.lastOk ? "última sincronização: " + S.lastOk.toLocaleTimeString() : "sem sincronização";
  const stale = S.failures > 0 && S.lastOk;
  const ban = $("#banner");
  ban.hidden = !(stale || S.gap);
  ban.textContent = (stale ? "Dados desatualizados desde " + S.lastOk.toLocaleTimeString() + " — tentando reconectar. " : "") +
    (S.gap ? "Histórico anterior indisponível (retenção); exibindo a partir do mais antigo existente." : "");
}

const views = { overview, tasks, comms, activity, diag };
function render() {
  const v = (location.hash.slice(1) || "overview").split("/")[0];
  document.querySelectorAll("nav a").forEach((a) => a.classList.toggle("active", a.dataset.view === v));
  const root = $("#view");
  const scroll = root.scrollTop;
  const focusId = document.activeElement?.id;
  root.replaceChildren((views[v] || overview)());
  if (focusId && document.getElementById(focusId)) {
    const f = document.getElementById(focusId); f.focus();
    if (f.setSelectionRange && f.value) f.setSelectionRange(f.value.length, f.value.length);
  }
  root.scrollTop = scroll;
}

function overview() {
  const m = S.metrics || { by_status: {}, by_direction: {} };
  const card = (n, l) => el("div", { class: "card" }, el("div", { class: "n" }, n ?? "—"), el("div", { class: "l" }, l));
  const sec = (x) => (x === null || x === undefined ? "sem amostras" : x + " s");
  const recent = [...S.events.values()].slice(-10).reverse();
  return el("div", null,
    el("h1", null, "Visão geral"),
    el("div", { class: "filters" }, el("label", null, "Período ",
      el("select", { id: "period", onchange: (e) => { S.period = e.target.value; refresh(); } },
        ...["all", "24h", "7d", "30d"].map((p) => { const o = el("option", { value: p }, p === "all" ? "tudo" : p); if (p === S.period) o.selected = true; return o; })))),
    el("div", { class: "cards" },
      card(m.total, "total"), card(m.by_status.pending || 0, "pendentes"), card(m.by_status.doing || 0, "em execução"),
      card(m.by_status.done || 0, "concluídas"), card(m.by_status.blocked || 0, "bloqueadas"),
      card(m.by_direction["claude->muse"] || 0, "Claude → Muse"), card(m.by_direction["muse->claude"] || 0, "Muse → Claude")),
    el("h2", null, "Tempos medidos"),
    el("p", { class: "muted" }, "Fila (criação→claim): " + sec(m.queue_seconds_avg) + " · n=" + (m.queue_samples || 0) +
      " | Execução (claim→fim): " + sec(m.exec_seconds_avg) + " · n=" + (m.exec_samples || 0)),
    el("h2", null, "Últimas atividades"),
    recent.length ? timeline(recent) : el("div", { class: "empty" }, "Nenhum evento registrado ainda. Crie uma tarefa via MCP (delegate_to_muse) para começar."));
}

function taskRow(t) {
  const tr = el("tr", { class: "click" + (t.id === S.selected ? " sel" : ""), tabindex: "0",
    onclick: () => select(t.id), onkeydown: (e) => e.key === "Enter" && select(t.id) },
  el("td", null, el("div", null, t.title), el("div", { class: "muted" }, t.id)),
  el("td", null, who(t.created_by), " → ", who(t.target === "claude" ? "runner" : t.target)),
  el("td", null, stBadge(t.status)), el("td", null, t.priority), el("td", null, t.project_id), el("td", { class: "muted" }, fmt(t.updated_at)));
  return tr;
}
async function select(id) {
  S.selected = id; location.hash = "tasks/" + id;
  try { S.detail = await api("tasks/" + encodeURIComponent(id)); } catch (e) { S.detail = { error: e.message }; }
  render();
}

function tasks() {
  const sel = location.hash.split("/")[1];
  if (sel && sel !== S.selected) { select(sel); }
  const inp = (k, ph) => el("input", { id: "f-" + k, placeholder: ph, value: S.filters[k],
    oninput: (e) => { S.filters[k] = e.target.value; S.cursor = 0; clearTimeout(S.deb); S.deb = setTimeout(refresh, 400); } });
  const sl = (k, opts) => { const s = el("select", { id: "f-" + k, onchange: (e) => { S.filters[k] = e.target.value; S.cursor = 0; refresh(); } },
    ...opts.map(([v, l]) => { const o = el("option", { value: v }, l); if (v === S.filters[k]) o.selected = true; return o; })); return s; };
  const list = el("div", null,
    el("div", { class: "filters" }, inp("q", "buscar ID ou título"),
      sl("status", [["", "status: todos"], ["pending", "pending"], ["doing", "doing"], ["done", "done"], ["blocked", "blocked"]]),
      sl("created_by", [["", "origem: todas"], ["claude", "claude"], ["muse", "muse"]]),
      sl("target", [["", "destino: todos"], ["muse", "muse"], ["claude", "claude"]]), inp("project_id", "projeto")),
    S.tasks.length ? el("table", null, el("thead", null, el("tr", null, ...["Tarefa", "Direção", "Estado", "Prioridade", "Projeto", "Atualizada"].map((h) => el("th", null, h)))),
      el("tbody", null, S.tasks.map(taskRow))) : el("div", { class: "empty" }, "Nenhuma tarefa com estes filtros."),
    el("div", { class: "pager" },
      el("button", { disabled: S.cursor === 0 ? "" : null, onclick: () => { S.cursor = Math.max(0, S.cursor - 25); refresh(); } }, "← anterior"),
      el("span", { class: "muted" }, "página " + (S.cursor / 25 + 1) + " · ordenado por atualização"),
      el("button", { disabled: S.nextCursor ? null : "", onclick: () => { S.cursor = Number(S.nextCursor); refresh(); } }, "próxima →")));
  return el("div", null, el("h1", null, "Tarefas"), el("div", { class: "split" }, list, detail()));
}

function detail() {
  const d = S.detail;
  if (!S.selected || !d) return el("div", { class: "empty" }, "Selecione uma tarefa para ver detalhes.");
  if (d.error) return el("div", { class: "empty" }, "Erro: " + d.error);
  const t = d.task;
  const kv = (k, v) => [el("dt", null, k), el("dd", null, v ?? "—")];
  const arts = (t.artifacts || []).map((a) => el("li", null,
    el("a", { href: "/api/tasks/" + encodeURIComponent(t.id) + "/artifacts/" + a.id, download: a.name }, a.name),
    el("span", { class: "muted" }, " · " + a.size_bytes + " B · sha256 " + a.sha256.slice(0, 16) + "…")));
  return el("section", { class: "card" },
    el("h2", null, t.title),
    el("dl", { class: "kv" }, ...kv("ID", t.id), ...kv("trace", t.trace_id), ...kv("Direção", t.created_by + " → " + t.target),
      ...kv("Estado", stBadge(t.status)), ...kv("Tentativa", t.attempt + " / " + t.max_attempts), ...kv("Progresso", t.progress),
      ...kv("Criada", fmt(t.created_at)), ...kv("Claim", fmt(t.claimed_at)), ...kv("Finalizada", fmt(t.finished_at)),
      ...kv("Lease até", fmt(t.lease_expires_at)), ...kv("Pai", t.parent_task_id), ...kv("Profundidade", t.depth),
      ...kv("Bloqueio", t.block_reason), ...kv("Projeto", t.project_id)),
    el("h2", null, "Objetivo"), el("pre", null, t.objective),
    t.context ? [el("h2", null, "Contexto"), el("pre", null, t.context)] : null,
    el("h2", null, "Critérios de aceite"), el("pre", null, t.acceptance_criteria || "—"),
    el("h2", null, "Resultado"), el("pre", null, t.result || (t.status === "done" ? "(vazio)" : "ainda sem resultado")),
    t.error ? [el("h2", null, "Erro"), el("pre", null, t.error.code + ": " + t.error.message)] : null,
    el("h2", null, "Artefatos"), arts.length ? el("ul", null, arts) : el("p", { class: "muted" }, "nenhum"),
    (t.result_files || []).length ? el("p", { class: "muted" }, "Caminhos informados pelo executor (metadado, não acessível): " + t.result_files.join(", ")) : null,
    el("h2", null, "Linha do tempo"), timeline(d.events));
}

function timeline(evs) {
  if (!evs.length) return el("div", { class: "empty" }, "Sem eventos.");
  // collapse consecutive heartbeats/progress of same task into one line
  const out = []; let last = null;
  for (const e of evs) {
    if (last && e.type === "task.progress" && last.e.type === "task.progress" && last.e.task_id === e.task_id && last.e.summary === e.summary) { last.n++; continue; }
    last = { e, n: 1 }; out.push(last);
  }
  return el("ul", { class: "tl" }, out.map(({ e, n }) => el("li", { class: e.kind },
    el("span", { class: "muted" }, fmt(e.occurred_at) + " · #" + e.sequence + " "), who(e.actor), " ",
    el("code", null, e.type), " — ", e.summary || "", n > 1 ? el("span", { class: "muted" }, " (×" + n + ")") : null,
    e.task_id ? el("span", { class: "muted" }, " · ", el("a", { href: "#tasks/" + e.task_id }, e.task_id.slice(0, 8))) : null)));
}

function comms() {
  const f = S.commsFilter;
  let msgs = [...S.events.values()].filter((e) => e.kind === "message");
  if (f.dir) msgs = msgs.filter((e) => (e.actor === "runner" ? "claude" : e.actor) + "->" + e.recipient === f.dir || (f.dir === "muse->claude" && e.actor === "muse") || (f.dir === "claude->muse" && (e.actor === "claude" || e.actor === "runner")));
  if (f.task) msgs = msgs.filter((e) => (e.task_id || "").includes(f.task) || (e.trace_id || "").includes(f.task));
  const bubbles = msgs.map((e) => el("div", { class: "bubble " + e.actor },
    el("div", { class: "meta" }, who(e.actor), " → " + (e.recipient || "—") + " · " + e.type + " · " + fmt(e.occurred_at) + " · ",
      el("a", { href: "#tasks/" + e.task_id }, "tarefa " + (e.task_id || "").slice(0, 8))),
    el("div", null, el("strong", null, e.summary || "")), e.body ? el("div", { class: "body" }, e.body) : null));
  return el("div", null, el("h1", null, "Comunicação"),
    el("p", { class: "muted" }, "Somente mensagens publicadas na bridge (solicitações, atualizações, respostas, bloqueios). Entrega por polling, não em tempo real."),
    el("div", { class: "filters" },
      el("select", { id: "c-dir", onchange: (e) => { f.dir = e.target.value; render(); } },
        ...[["", "ambas direções"], ["claude->muse", "Claude → Muse"], ["muse->claude", "Muse → Claude"]].map(([v, l]) => { const o = el("option", { value: v }, l); if (v === f.dir) o.selected = true; return o; })),
      el("input", { id: "c-task", placeholder: "task_id ou trace_id", value: f.task, oninput: (e) => { f.task = e.target.value; render(); } })),
    bubbles.length ? el("div", { class: "chat" }, bubbles) : el("div", { class: "empty" }, "Nenhuma mensagem trocada ainda."));
}

function activity() {
  const f = S.actFilter;
  let evs = [...S.events.values()];
  if (f.task) evs = evs.filter((e) => (e.task_id || "").includes(f.task) || (e.trace_id || "").includes(f.task));
  if (f.actor) evs = evs.filter((e) => e.actor === f.actor);
  if (f.kind) evs = evs.filter((e) => e.kind === f.kind);
  return el("div", null, el("h1", null, "Atividades"),
    el("div", { class: "filters" },
      el("input", { id: "a-task", placeholder: "task_id ou trace_id", value: f.task, oninput: (e) => { f.task = e.target.value; render(); } }),
      el("select", { id: "a-actor", onchange: (e) => { f.actor = e.target.value; render(); } },
        ...["", "claude", "muse", "runner", "bridge", "operator"].map((v) => { const o = el("option", { value: v }, v || "todos agentes"); if (v === f.actor) o.selected = true; return o; })),
      el("select", { id: "a-kind", onchange: (e) => { f.kind = e.target.value; render(); } },
        ...[["", "todos"], ["message", "mensagens"], ["activity", "técnicos"]].map(([v, l]) => { const o = el("option", { value: v }, l); if (v === f.kind) o.selected = true; return o; }))),
    el("p", { class: "muted" }, evs.length + " eventos carregados · cursor #" + S.after),
    timeline(evs.slice().reverse().slice(0, 500)));
}

function diag() {
  const rows = (S.agents?.agents || []).map((a) => { const [t, c] = agentState(a);
    return el("tr", null, el("td", null, a.component), el("td", null, who(a.role)), el("td", null, fmt(a.last_seen)), el("td", null, el("span", { class: "pill " + c }, t))); });
  const errs = [...S.events.values()].filter((e) => e.type === "task.blocked").slice(-10).reverse();
  return el("div", null, el("h1", null, "Diagnóstico"),
    el("dl", { class: "kv card" },
      el("dt", null, "Bridge"), el("dd", null, S.health ? "ok · " + S.health.latency_ms + " ms · schema v" + S.health.bridge.schema_version : "indisponível"),
      el("dt", null, "URL"), el("dd", null, S.health?.bridge_url || "—"),
      el("dt", null, "Modo"), el("dd", null, S.health?.mode || "—"),
      el("dt", null, "Cadência"), el("dd", null, "poll " + (S.agents?.cadence?.poll_seconds ?? "?") + " s · heartbeat " + (S.agents?.cadence?.heartbeat_seconds ?? "?") + " s · painel " + REFRESH_MS / 1000 + " s"),
      el("dt", null, "Runner"), el("dd", null, S.agents?.runner_enabled ? "habilitado neste PC" : "desativado (opt-in)"),
      el("dt", null, "Última atualização"), el("dd", null, S.lastOk ? S.lastOk.toLocaleString() : "nunca"),
      el("dt", null, "Falhas seguidas"), el("dd", null, String(S.failures) + (S.error && S.failures ? " · " + S.error : ""))),
    el("h2", null, "Último sinal autenticado por componente"),
    rows.length ? el("table", null, el("thead", null, el("tr", null, ...["Componente", "Papel", "Último sinal", "Estado"].map((h) => el("th", null, h)))), el("tbody", null, rows))
      : el("div", { class: "empty" }, "Nenhum componente se autenticou ainda."),
    el("h2", null, "Bloqueios recentes"), errs.length ? timeline(errs) : el("p", { class: "muted" }, "nenhum"));
}

window.addEventListener("hashchange", () => { const p = location.hash.split("/"); if (p[0] === "#tasks" && p[1]) select(p[1]); else render(); });
render(); refresh();
