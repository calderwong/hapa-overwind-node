(function (root, factory) {
  const api = factory();
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  root.HapaCardConsole = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  "use strict";
  class Client {
    constructor(options) { options = options || {}; this.baseUrl = (options.baseUrl || "http://127.0.0.1:8788").replace(/\/$/, ""); this.token = options.token || ""; this.originNode = options.originNode || ""; this.fetch = options.fetch || globalThis.fetch; }
    async request(method, path, body, admin) {
      const headers = { "Content-Type": "application/json" };
      if (this.token) headers.Authorization = `Bearer ${this.token}`;
      if (this.originNode) headers["X-Hapa-Origin-Node"] = this.originNode;
      if (admin) headers["X-Hapa-Admin"] = "true";
      const response = await this.fetch(this.baseUrl + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), cache: "no-store" });
      const data = await response.json(); if (!response.ok) throw Object.assign(new Error(data.message || data.error), { status: response.status, payload: data }); return data;
    }
    get(cardId) { return this.request("GET", `/v1/cards/${encodeURIComponent(cardId)}`); }
    search(query, params) { const q = new URLSearchParams(Object.assign({ q: query || "" }, params || {})); return this.request("GET", `/v1/cards/search?${q}`); }
    history(cardId, params) { return this.request("GET", `/v1/cards/${encodeURIComponent(cardId)}/history?${new URLSearchParams(params || {})}`); }
    comments(cardId, params) { return this.request("GET", `/v1/cards/${encodeURIComponent(cardId)}/comments?${new URLSearchParams(params || {})}`); }
    lineage(cardId, params) { return this.request("GET", `/v1/cards/${encodeURIComponent(cardId)}/lineage?${new URLSearchParams(params || {})}`); }
    observability() { return this.request("GET", "/v1/cards/observability"); }
    mutate(operation, cardId, body, confirm) { const privileged = ["tombstone", "restore", "comment_moderate", "relationship_tombstone"]; if (privileged.includes(operation) && confirm !== true) throw new Error(`${operation} requires explicit confirmation`); const id = encodeURIComponent(cardId || ""); const paths = { create: "/v1/cards", revise: `/v1/cards/${id}/revisions`, tombstone: `/v1/cards/${id}/tombstone`, restore: `/v1/cards/${id}/restore`, comment: `/v1/cards/${id}/comments`, comment_moderate: `/v1/cards/${id}/comments`, relationship: `/v1/cards/${id}/relationships`, relationship_tombstone: `/v1/cards/${id}/relationships` }; if (!paths[operation]) throw new Error("unsupported mutation"); return this.request("POST", paths[operation], body); }
    adminStatus() { return this.request("GET", "/v1/admin/cards/sync", undefined, true); }
    adminRepair(body, confirm) { if (confirm !== true) throw new Error("admin repair requires explicit confirmation"); return this.request("POST", "/v1/admin/cards/repair", body, true); }
  }
  function render(element, options) {
    const client = new Client(options || {});
    element.innerHTML = `<section class="how-card how-wide" data-intent="cyan"><div class="how-label">Universal Hapa Card Console</div><div class="how-row"><input data-card-query placeholder="Search Cards"><button class="how-btn" data-card-search>Search</button></div><pre data-card-output>Authoritative reads show revision, watermark, consistency, and backend.</pre></section>`;
    element.querySelector("[data-card-search]").addEventListener("click", async () => { const output = element.querySelector("[data-card-output]"); try { output.textContent = JSON.stringify(await client.search(element.querySelector("[data-card-query]").value, { limit: 10 }), null, 2); } catch (error) { output.textContent = error.message; } });
    return client;
  }
  return { Client, render };
});
