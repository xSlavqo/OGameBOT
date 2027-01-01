/* Jeden stan panelu: ustawienia, pauzy planet, ostatnie odpowiedzi API. */

const store = {
  settings: {},
  pauses: {
    autobuild_paused_planets: [],
    dispatch_paused_planets: [],
  },
  api: {
    status: null,
    planets: null,
    account: null,
    fleets: null,
    fs: null,
    dispatch: null,
    schedule: null,
    timeline: null,
    research: null,
  },
  shipCatalog: [],
  _subs: [],
  _bound: typeof WeakSet === "function" ? new WeakSet() : null,
  _pollTimer: 0,
  _saveHint: null,
  _loadSeq: 0,

  flag(key) {
    return !!this.settings[key];
  },

  pausedIds(kind) {
    const key = kind === "dispatch" ? "dispatch_paused_planets" : "autobuild_paused_planets";
    const raw = this.settings[key] || this.pauses[key] || [];
    return new Set((Array.isArray(raw) ? raw : []).map(String));
  },

  subscribe(fn) {
    if (typeof fn === "function") this._subs.push(fn);
  },

  notify(reason) {
    for (const fn of this._subs) {
      try {
        fn(this, reason || "update");
      } catch (_) {}
    }
  },

  setApi(key, value) {
    if (!key) return;
    this.api[key] = value;
    this.notify("api:" + key);
  },

  applyValues(values) {
    const v = values && typeof values === "object" ? values : {};
    this.settings = Object.assign({}, this.settings, v);
    if ("autobuild_paused_planets" in v) {
      this.pauses.autobuild_paused_planets = Array.isArray(v.autobuild_paused_planets)
        ? v.autobuild_paused_planets.map(String)
        : [];
    }
    if ("dispatch_paused_planets" in v) {
      this.pauses.dispatch_paused_planets = Array.isArray(v.dispatch_paused_planets)
        ? v.dispatch_paused_planets.map(String)
        : [];
    }
    this.refreshBindings();
    this.notify("settings");
  },

  isTypingField(el) {
    if (!el || el !== document.activeElement) return false;
    if (el.type === "checkbox" || el.tagName === "SELECT") return false;
    return el.tagName === "INPUT" || el.tagName === "TEXTAREA";
  },

  writeEl(el, value) {
    if (!el || this.isTypingField(el)) return;
    if (el.type === "checkbox") {
      el.checked = Boolean(value);
      return;
    }
    if (value != null && typeof value === "object") return;
    el.value = value == null ? "" : String(value);
  },

  readEl(el) {
    if (!el) return null;
    if (el.type === "checkbox") return Boolean(el.checked);
    if (el.type === "number") {
      const n = Number(el.value);
      return Number.isFinite(n) ? n : 0;
    }
    return String(el.value ?? "");
  },

  refreshBindings() {
    const nodes = document.querySelectorAll("[data-setting]");
    for (const el of nodes) {
      const key = el.getAttribute("data-setting");
      if (!key || !(key in this.settings)) continue;
      this.writeEl(el, this.settings[key]);
      this.bindEl(el);
    }
    this.refreshModUi();
  },

  bindEl(el) {
    if (!el || !this._bound) return;
    if (this._bound.has(el)) return;
    this._bound.add(el);
    const save = () => {
      const key = el.getAttribute("data-setting");
      if (!key) return;
      this.set(key, this.readEl(el));
    };
    el.addEventListener("change", save);
    if (el.tagName === "INPUT" && el.type !== "checkbox") {
      let timer = 0;
      el.addEventListener("input", () => {
        if (timer) clearTimeout(timer);
        timer = setTimeout(save, 350);
      });
    }
  },

  refreshModUi() {
    const map = {
      expedition_enabled: "expo",
      continuous_fs_enabled: "fs",
      dispatch_enabled: "dosyl",
      autobuild_enabled: "build",
      lf_build_enabled: "lf",
      lf_discovery_enabled: "lfdisc",
      autoresearch_enabled: "res",
    };
    for (const [key, mod] of Object.entries(map)) {
      const on = this.flag(key);
      document.querySelectorAll(`[data-mod="${mod}"]`).forEach((row) => {
        row.classList.toggle("is-on", on);
        row.classList.toggle("is-off", !on);
      });
    }
    document.querySelectorAll("[data-mod-dot]").forEach((dot) => {
      const key = dot.getAttribute("data-mod-dot");
      const on = this.flag(key);
      dot.classList.toggle("is-on", on);
      dot.classList.toggle("is-off", !on);
    });
  },

  async load() {
    const seq = ++this._loadSeq;
    const data = await (await fetch("/api/settings", { cache: "no-store" })).json();
    if (seq !== this._loadSeq) return data;
    const values = (data && data.values) || {};
    this.shipCatalog = (data && data.ship_catalog) || this.shipCatalog || [];
    this.applyValues(values);
    return data;
  },

  async set(key, value) {
    if (!key) return { ok: false, message: "brak klucza" };
    return this.setPatch({ [key]: value });
  },

  async setPatch(patch) {
    const body = patch && typeof patch === "object" ? patch : {};
    try {
      const res = await fetch("/api/settings", {
        method: "POST",
        cache: "no-store",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = await res.json();
      if (!data || !data.ok) {
        const msg = (data && data.message) || "błąd zapisu";
        if (this._saveHint) this._saveHint(msg, "err");
        return data || { ok: false, message: msg };
      }
      await this.load();
      if (this._saveHint) this._saveHint("zapisano", "ok");
      return data;
    } catch (_) {
      if (this._saveHint) this._saveHint("błąd zapisu", "err");
      return { ok: false, message: "błąd zapisu" };
    }
  },

  startPolling(ms) {
    const wait = Number(ms) || 10000;
    if (this._pollTimer) clearInterval(this._pollTimer);
    this._pollTimer = setInterval(() => {
      this.load().catch(() => {});
    }, wait);
  },

  scanNewBindings() {
    this.refreshBindings();
  },
};

if (typeof MutationObserver === "function" && typeof document !== "undefined") {
  const obs = new MutationObserver(() => {
    store.scanNewBindings();
  });
  if (document.documentElement) {
    obs.observe(document.documentElement, { childList: true, subtree: true });
  }
}
