/* Hapa Overwind Telemetry Panel — dependency-free admin panel module. */
(function () {
  "use strict";

  function fmt(n) {
    if (n === null || n === undefined || n === "") return "—";
    if (typeof n === "number") return n.toLocaleString();
    const maybe = Number(n);
    return Number.isFinite(maybe) && String(n).match(/^\d+$/) ? maybe.toLocaleString() : String(n);
  }

  function humanBytes(obj) {
    if (!obj) return "—";
    if (typeof obj === "string") return obj;
    return obj.human || (obj.bytes ? fmt(obj.bytes) : "—");
  }

  function row(k, v) {
    return `<div class="how-row"><span>${k}</span><span>${fmt(v)}</span></div>`;
  }

  function card(label, value, sub, intent, rows) {
    return `<section class="how-card" data-intent="${intent || "cyan"}">
      <div class="how-label">${label}</div><div class="how-readout">${fmt(value)}</div>
      <div class="how-sub">${sub || ""}</div>${rows ? `<div class="how-list">${rows}</div>` : ""}
    </section>`;
  }

  function serviceIntent(s) { return s && s.ok ? "green" : "red"; }

  function render(root, data) {
    const sys = data.system || {};
    const mem = sys.memory || {};
    const services = data.services || {};
    const redis = services.redis || {};
    const loaded = (data.overwind || {}).memoryLoaded || redis.loaded || {};
    const pg = services.postgres || {};
    const es = services.elasticsearch || {};
    const storage = data.storage || {};
    const overwatch = ((data.hapa || {}).overwatch || {});
    const pool = loaded.music_viz_pool_summary || {};
    const cpu = sys.cpu || {};
    const cores = sys.cores || {};
    const projects = overwatch.projects || [];

    const storageRows = (storage.volumes || []).slice(0, 5).map((v) =>
      `<tr><td>${v.path}</td><td>${v.used_pct}%</td><td>${humanBytes(v.free)}</td><td>${humanBytes(v.total)}</td></tr>`
    ).join("");
    const projectRows = projects.slice(0, 12).map((p) =>
      `<tr><td>${p.id}</td><td>${fmt(p.events)}</td><td>${fmt(p.task_created_events)}</td><td>${fmt(p.block_events)}</td></tr>`
    ).join("");

    root.innerHTML = `<div class="hapa-overwind-panel">
      <header class="how-head">
        <div class="how-title"><div class="how-kicker">Hapa Overwind Admin</div><strong>Telemetry / I/O / Memory Pool</strong><span>${data.generatedAt || "—"} · ${sys.host || "local"}</span></div>
        <div class="how-actions"><span class="how-status"><i class="how-dot ${data.ok ? "ok" : ""}"></i>${data.ok ? "live" : "degraded"}</span><button class="how-btn" data-how-refresh>Refresh</button></div>
      </header>
      <div class="how-grid">
        ${card("CPU", cpu.idle_pct === null || cpu.idle_pct === undefined ? "—" : `${Math.max(0, 100 - cpu.idle_pct).toFixed(1)}%`, `logical cores ${fmt(cores.logical)} · load ${(sys.load_average || []).map((x) => Number(x).toFixed(2)).join(" / ")}`, "cyan", row("user", cpu.user_pct === null ? "—" : `${cpu.user_pct}%`) + row("system", cpu.system_pct === null ? "—" : `${cpu.system_pct}%`))}
        ${card("Memory", humanBytes(mem.used), `total ${humanBytes(mem.total)} · free ${humanBytes(mem.free_estimate)}`, "violet")}
        ${card("GPU", ((data.gpu || {}).devices || [])[0]?.name || "GPU", (data.gpu || {}).utilization || "utilization unavailable", "magenta", (((data.gpu || {}).devices || []).map((g) => row(g.name || "GPU", g.vram || g.metal || "registered")).join("")))}
        ${card("Redis Loaded", fmt(loaded.overwind_entity_keys || 0), "overwind:entity keys", serviceIntent(redis), row("avatar packs", loaded.avatar_attach_packs || 0) + row("scene packs", loaded.scene_attach_packs || 0) + row("used", (redis.memory || {}).used_memory_human) + row("ops/sec", (redis.io || {}).instantaneous_ops_per_sec))}
        ${card("Director Pool", `${fmt(pool.avatarCount || 0)} / ${fmt(pool.sceneCount || 0)}`, "avatars / scenes hot for Music Viz", "gold", row("avatar videos", pool.avatarVideoCount || 0) + row("scene videos", pool.sceneVideoCount || 0) + row("target", pool.target || "—"))}
        ${card("Postgres", pg.ok ? "OK" : "DOWN", pg.status || "hapa_overwind", serviceIntent(pg), row("entities", (pg.counts || {}).entities) + row("edges", (pg.counts || {}).edges) + row("media", (pg.counts || {}).media) + row("db size", (pg.counts || {}).database_size_human))}
        ${card("Elasticsearch", es.ok ? "OK" : "DOWN", es.cluster || es.error || "hapa indexes", serviceIntent(es), row("entities", (es.counts || {}).hapa_entities_v1) + row("media", (es.counts || {}).hapa_media_v1) + row("version", es.version))}
        ${card("Hapa Boards", fmt(overwatch.project_count || 0), "Overwatch projects / queues", "blue", row("events shown", projects.reduce((sum, p) => sum + (p.events || 0), 0)))}
        <section class="how-card how-wide" data-intent="green"><div class="how-label">Storage</div><table class="how-table"><thead><tr><th>Path</th><th>Used</th><th>Free</th><th>Total</th></tr></thead><tbody>${storageRows}</tbody></table></section>
        <section class="how-card how-wide" data-intent="violet"><div class="how-label">Hapa Nodes / Queues / Flows</div><table class="how-table"><thead><tr><th>Board</th><th>Events</th><th>Tasks</th><th>Blocks</th></tr></thead><tbody>${projectRows}</tbody></table></section>
      </div>
    </div>`;
    const btn = root.querySelector("[data-how-refresh]");
    if (btn) btn.addEventListener("click", () => window.HapaOverwindTelemetry.load(root));
  }

  async function load(root, options) {
    options = options || {};
    const endpoint = options.endpoint || root.dataset.endpoint || "/v1/admin/overwind-telemetry";
    const token = options.token || (window.__HAPA_MUSIC_VIZ__ && window.__HAPA_MUSIC_VIZ__.token) || root.dataset.token || "";
    root.innerHTML = `<div class="hapa-overwind-panel"><div class="how-label">Hapa Overwind Admin</div><div class="how-readout">Loading…</div></div>`;
    try {
      const res = await fetch(endpoint, { headers: token ? { Authorization: `Bearer ${token}` } : {}, cache: "no-store" });
      const data = await res.json();
      if (!res.ok || data.ok === false) throw new Error(data.error || `HTTP ${res.status}`);
      render(root, data);
    } catch (err) {
      root.innerHTML = `<div class="hapa-overwind-panel"><div class="how-label">Hapa Overwind Admin</div><div class="how-error">${err.message}</div><button class="how-btn" data-how-refresh>Retry</button></div>`;
      const btn = root.querySelector("[data-how-refresh]");
      if (btn) btn.addEventListener("click", () => load(root, options));
    }
  }

  window.HapaOverwindTelemetry = { load, render };
  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("[data-hapa-overwind-telemetry][data-autoload='true']").forEach((root) => load(root));
  });
})();
