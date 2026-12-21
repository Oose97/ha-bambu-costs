// Every configurable column. The grip, the ON/OFF toggle and the delete button
// are structural and always present, so they are not listed here.
const BTE_COLS = [
  { key: "swatch",     label: "",         width: "34px",  tight: true },
  { key: "filament",   label: "Filament" },
  { key: "hex",        label: "Hex",      width: "100px" },
  { key: "color_name", label: "Color" },
  { key: "tray_uuid",  label: "Spool ID", width: "150px" },
  { key: "remaining",  label: "Left",     width: "44px",  tight: true },
  { key: "price",      label: "PRICE",    width: "120px", tight: true },
];
const BTE_DEFAULT_ORDER = BTE_COLS.map(c => c.key);

class BambuCostsTagsEditor extends HTMLElement {
  setConfig(cfg) {
    if (!cfg.entity) throw new Error("Define an entity (sensor.bambu_costs_tag_library)");
    this._cfg = Object.assign({
      title: "Filament tags",
      save_service: "bambu_costs.write_tags",
      default_price_entity: "number.bambu_costs_default_filament_price",
      unit: null,      // null → take the currency from the integration
    }, cfg);
    this._rows = [];
    this._baseSig = null;
    this._dirty = false;
    this._justSaved = false;
    this._filter = "";
    this._showDisabled = false;
    this._showLoaded = true;
    // A pair renders as one spool row with its second tag as a child row.
    // The default state is a persisted setting; per-spool toggles are kept as
    // deviations from it, so a newly formed pair follows the default.
    this._expandDefault = false;
    this._expandOverrides = new Set();
    this._nextKey = 1;
    // Display only. The payload sent on save always carries every field in
    // its canonical order, so hiding or reordering a column here can never
    // change what is written.
    this._order = BTE_DEFAULT_ORDER.slice();
    this._hidden = new Set();
    // Table height as vh; 0 = grow with the page. Bounding it is what makes
    // the sticky header stick on a long library.
    this._maxH = 70;
    this._restoreCols();
    this._built = false;
    this._busy = false;
    this._mode = (window.matchMedia && window.matchMedia("(pointer: coarse)").matches)
      ? "arrows" : "drag";
  }

  set hass(hass) {
    this._hass = hass;
    const st = hass.states[this._cfg.entity];
    if (!this._cfg.unit) {
      const cur = st && st.attributes && st.attributes.currency;
      this._cfg.unit = cur ? `${cur}/kg` : "EUR/kg";
    }
    // The palette's colour names, published by the integration for the
    // colour cell's dropdown.
    const names = st && st.attributes && st.attributes.color_names;
    if (Array.isArray(names)) this._colorNames = names;
    if (!this._built) { this._load(); this._render(); return; }
    if (this._busy) return;

    // The chips ride the sensor's live attributes — which slot holds which
    // tag, and which slots the running print feeds from — not the tag data.
    // Track them separately, or a print starting would never light a dot.
    const live = JSON.stringify([
      (st && st.attributes && st.attributes.loaded) || {},
      (st && st.attributes && st.attributes.printing) || [],
      (st && st.attributes && st.attributes.external) || "",
      (st && st.attributes && st.attributes.external_loaded) ?? null,
      (st && st.attributes && st.attributes.holders) || null,
    ]);
    // A repaint renders the in-memory rows, so unsaved edits survive it —
    // but it would steal the caret from a cell mid-keystroke, so a focused
    // card defers instead. The signature is only committed when a paint
    // happens, so a deferred change is retried on the next update rather
    // than lost.
    const chipRepaint = () => {
      if (live === this._liveSig) return;
      if (this.contains(document.activeElement)) return;
      this._liveSig = live;
      this._paint();
    };

    const sig = JSON.stringify(this._sensorData());
    if (sig === this._baseSig) { chipRepaint(); return; }

    if (this._justSaved) {
      // Our own write coming back from the sensor, not an external change:
      // adopt it as the new baseline. The table already shows exactly this
      // data, so there is nothing to revert to or flash through.
      this._justSaved = false;
      this._baseSig = sig;
      if (!this._dirty) { this._liveSig = live; this._load(); this._paint(); }
      else chipRepaint();
      return;
    }

    if (this._dirty) { chipRepaint(); return; }
    this._liveSig = live;
    this._load();
    // Repaint rather than rebuild: a full render would wipe the filter box
    // and any status banner just because a tag was scanned in the background.
    this._paint();
  }

  getCardSize() { return 12; }

  static getConfigElement() {
    return document.createElement("bambu-costs-tags-card-editor");
  }

  // Found by what the sensor carries rather than by its entity id, so adding
  // the card from the picker lands on a working entity even where the sensor
  // was renamed or a second entry is loaded.
  static getStubConfig(hass) {
    const states = (hass && hass.states) || {};
    const hit = Object.keys(states).find(id => {
      const a = states[id].attributes || {};
      return id.startsWith("sensor.") && Array.isArray(a.data) && Array.isArray(a.color_names);
    });
    return { entity: hit || "sensor.bambu_costs_tag_library" };
  }

  // ── data ─────────────────────────────────────────────────
  _sensorData() {
    const st = this._hass && this._hass.states[this._cfg.entity];
    return (st && st.attributes && st.attributes.data) || [];
  }

  _load() {
    const d = this._sensorData();
    this._baseSig = JSON.stringify(d);
    this._rows = d.map(r => ({
      _k: this._nextKey++,
      filament: r.filament || "",
      color_code: this._norm(r.color_code),
      color_name: r.color_name || "",
      serial: r.serial || "",
      serial_2: r.serial_2 || "",
      tray_uuid: r.tray_uuid || "",
      remaining_g: r.remaining_g === undefined ? "" : String(r.remaining_g),
      cost_per_kg: Number(r.cost_per_kg) || 0,
      disabled: this._isDisabled(r.disabled),
      // Not edited here (SET declares it) but carried, so a save keeps it.
      external: !!r.external,
      // A dual-hotend printer's second holder, carried the same way.
      external_2: !!r.external_2,
    }));
    this._rows = this._grouped();
    this._dirty = false;
  }

  // ── spool pairs ──────────────────────────────────────────────────────────
  // A spool carries a tag on each side. When one row names the other's serial
  // they are two halves of the same spool, and are kept adjacent and moved
  // together so they cannot drift apart in the list.
  // "NO OTHER SIDE" in the second-serial field declares a one-tag spool:
  // not a serial, never a link, and the backend's spool-id pairing leaves
  // the row alone. Matched loosely — case and spacing do not matter.
  _isNoOtherSide(v) {
    return String(v || "").split(/\s+/).join(" ").trim().toLowerCase() === "no other side";
  }

  _groups() {
    const bySerial = new Map();
    for (const r of this._rows) {
      const s = String(r.serial || "").trim().toLowerCase();
      if (s) bySerial.set(s, r);
    }
    const seen = new Set();
    const groups = [];
    for (const r of this._rows) {
      if (seen.has(r._k)) continue;
      seen.add(r._k);
      const group = [r];
      const other = String(r.serial_2 || "").trim().toLowerCase();
      const partner = other && !this._isNoOtherSide(other) ? bySerial.get(other) : null;
      if (partner && partner !== r && !seen.has(partner._k)) {
        seen.add(partner._k);
        group.push(partner);
      }
      groups.push(group);
    }
    return groups;
  }

  _grouped() { return this._groups().flat(); }

  // Every bambu_costs service call names the entity's own config entry, so
  // a second loaded entry — another printer, a test setup — never makes the
  // call ambiguous. An older backend without the attribute just resolves its
  // single entry, as before.
  _withEntry(data) {
    const st = this._hass && this._hass.states[this._cfg.entity];
    const id = st && st.attributes && st.attributes.entry_id;
    return id ? Object.assign({ entry_id: id }, data) : data;
  }

  // One colour per AMS unit, so A1..A4 read as one device and HT as
  // another at a glance. Units are the labels with their tray digits
  // stripped, coloured in sorted order so the mapping never shuffles.
  _amsColor(label) {
    const palette = ["#2196F3", "#F44336", "#4CAF50", "#9C27B0", "#FF9800", "#00BCD4"];
    const unitOf = l => String(l).replace(/\s*\d+$/, "").trim().toUpperCase() || String(l);
    const st = this._hass && this._hass.states[this._cfg.entity];
    const loaded = (st && st.attributes && st.attributes.loaded) || {};
    const units = [...new Set(Object.values(loaded).map(unitOf))].sort();
    const i = units.indexOf(unitOf(label));
    return palette[(i >= 0 ? i : 0) % palette.length];
  }

  // The slots the running print is drawing from right now — their chips
  // carry a live dot on top of the slot colour. Empty while idle.
  _printingSlots() {
    const st = this._hass && this._hass.states[this._cfg.entity];
    return (st && st.attributes && st.attributes.printing) || [];
  }

  // One chip: the slot label on its AMS colour, plus the pulsing dot when
  // the current print is feeding from that slot. `lead` opens the tooltip
  // ("This spool…" on the spool row, "This tag…" on a tag row).
  _chipHtml(slot, lead) {
    const busy = this._printingSlots().includes(slot);
    return `<span class="ldchip${busy ? " busy" : ""}" style="background:${this._amsColor(slot)}"
       title="${lead} — slot ${this._esc(slot)}${
         busy ? ", printing from it right now" : ""}">${this._esc(slot)}${
       busy ? '<span class="live"></span>' : ""}</span>`;
  }

  // The spool declared to be on the external holder — a spool-level fact,
  // so its chip stays on the spool row even when the tags are unfolded.
  _externalSerial() {
    const st = this._hass && this._hass.states[this._cfg.entity];
    return String((st && st.attributes && st.attributes.external) || "").trim().toLowerCase();
  }

  _isExternal(r) {
    const ext = this._externalSerial();
    if (!ext) return false;
    return [r.serial, r.serial_2].some(s => String(s || "").trim().toLowerCase() === ext);
  }

  // The chip is gated on the printer's own external-spool sensor when one
  // is configured: false = the printer reports nothing on the holder, so
  // the declaration stands but the chip stays off. Null = no sensor, no gate.
  _externalLoaded() {
    const st = this._hass && this._hass.states[this._cfg.entity];
    const v = st && st.attributes ? st.attributes.external_loaded : null;
    return v === undefined ? null : v;
  }

  _showsExternal(r) {
    return this._isExternal(r) && this._externalLoaded() !== false;
  }

  _extChipHtml() {
    return `<span class="ldchip ext" title="This spool is on the external holder — every job's External row is named and priced from it">EXT</span>`;
  }

  // A dual-hotend printer has an external holder per hotend, and the sensor
  // then lists them: the spool declared on each, and whether the printer
  // reports one there. Null on any other printer, where the single-holder
  // code above is all that runs.
  _holders() {
    const st = this._hass && this._hass.states[this._cfg.entity];
    const list = st && st.attributes && st.attributes.holders;
    return Array.isArray(list) && list.length ? list : null;
  }

  _onHolder(r, h) {
    const ext = String((h && h.serial) || "").trim().toLowerCase();
    if (!ext) return false;
    return [r.serial, r.serial_2].some(s => String(s || "").trim().toLowerCase() === ext);
  }

  // A chip naming the side, gated on that holder's own sensor the way the
  // single chip is on the one sensor.
  _holderChipsHtml(r, holders) {
    return holders.filter(h => h.loaded !== false && this._onHolder(r, h)).map(h =>
      `<span class="ldchip ext side" title="This spool is on the ${this._esc(h.side)} external holder — a job's ${this._esc(h.label)} row is named and priced from it">${this._esc(h.chip)}</span>`).join("");
  }

  // The slot holding THIS tag — own serial only, so an expanded pair chips
  // exactly the side the tray read. Falls back to serial_2 when no row owns
  // the read serial (a one-sided pairing typed by hand).
  _slotOfOwn(r) {
    const st = this._hass && this._hass.states[this._cfg.entity];
    const loaded = (st && st.attributes && st.attributes.loaded) || {};
    const bySerial = {};
    for (const [serial, label] of Object.entries(loaded)) {
      bySerial[serial.toLowerCase()] = label;
    }
    const own = String(r.serial || "").trim().toLowerCase();
    if (own && bySerial[own] !== undefined) return bySerial[own];
    const other = String(r.serial_2 || "").trim().toLowerCase();
    if (other && !this._isNoOtherSide(other) && bySerial[other] !== undefined
        && !this._rows.some(x => String(x.serial || "").trim().toLowerCase() === other)) {
      return bySerial[other];
    }
    return null;
  }

  // Which slot this row's spool sits in right now, if any — the sensor
  // publishes {serial: slot label} for every tray with a readable tag, and
  // either of a pair's serials identifies the spool.
  _slotOf(r) {
    const st = this._hass && this._hass.states[this._cfg.entity];
    const loaded = (st && st.attributes && st.attributes.loaded) || {};
    const bySerial = {};
    for (const [serial, label] of Object.entries(loaded)) {
      bySerial[serial.toLowerCase()] = label;
    }
    for (const key of ["serial", "serial_2"]) {
      const serial = String(r[key] || "").trim().toLowerCase();
      if (serial && bySerial[serial] !== undefined) return bySerial[serial];
    }
    return null;
  }

  _groupOf(k) {
    return this._groups().find(g => g.some(r => r._k === Number(k))) || [];
  }

  _payload() {
    return this._rows.map(r => ({
      filament: this._clean(r.filament),
      color_code: this._clean(r.color_code),
      color_name: this._clean(r.color_name),
      serial: this._clean(r.serial),
      serial_2: this._clean(r.serial_2),
      tray_uuid: this._clean(r.tray_uuid),
      remaining_g: this._clean(String(r.remaining_g ?? "")),
      cost_per_kg: Number(r.cost_per_kg) || 0,
      disabled: !!r.disabled,
      external: !!r.external,
      ...(this._holders() ? { external_2: !!r.external_2 } : {}),
    }));
  }

  // ── column configuration ─────────────────────────────────────────────────
  _colsKey() { return `bambu-costs-tags-cols:${this._cfg.entity}`; }

  _restoreCols() {
    try {
      const raw = localStorage.getItem(this._colsKey());
      if (!raw) return;
      const s = JSON.parse(raw);
      if (Array.isArray(s.order)) {
        // Keep only keys that still exist, then append any newly added column
        // so an upgrade never silently drops one.
        const known = new Set(BTE_DEFAULT_ORDER);
        const order = s.order.filter(k => known.has(k));
        for (const k of BTE_DEFAULT_ORDER) if (!order.includes(k)) order.push(k);
        this._order = order;
      }
      if (Array.isArray(s.hidden)) this._hidden = new Set(s.hidden);
      if (typeof s.expandDefault === "boolean") this._expandDefault = s.expandDefault;
      if (typeof s.showLoaded === "boolean") this._showLoaded = s.showLoaded;
      if (s.maxh !== undefined) this._maxH = Number(s.maxh) || 0;
    } catch (e) { /* corrupt or unavailable — fall back to defaults */ }
  }

  _saveCols() {
    try {
      localStorage.setItem(this._colsKey(),
        JSON.stringify({ order: this._order, hidden: [...this._hidden],
                         expandDefault: this._expandDefault, maxh: this._maxH,
                         showLoaded: this._showLoaded }));
    } catch (e) { /* private mode — layout just will not persist */ }
  }

  // Bounded: the table scrolls inside its own box and the header sticks.
  // Unbounded: keep the wrapper from being a vertical scroller at all —
  // overflow-x:auto alone computes overflow-y to auto, and a phantom pixel
  // of range is enough for the browser to latch wheel gestures onto it.
  _applyScrollMode() {
    const el = this.querySelector(".bte-scroll");
    if (!el) return;
    if (this._maxH > 0) {
      el.style.maxHeight = this._maxH + "vh";
      el.style.overflowY = "auto";
    } else {
      el.style.maxHeight = "";
      el.style.overflowY = "hidden";
    }
  }

  // ── pair expansion ───────────────────────────────────────────────────────
  _groupSig(group) {
    return String(group[0].serial || group[0]._k).trim().toLowerCase();
  }

  _isExpanded(sig) {
    return this._expandOverrides.has(sig) ? !this._expandDefault : this._expandDefault;
  }

  _toggleExpand(sig) {
    if (this._expandOverrides.has(sig)) this._expandOverrides.delete(sig);
    else this._expandOverrides.add(sig);
    this._paint();
  }

  _cols() {
    return this._order
      .map(k => BTE_COLS.find(c => c.key === k))
      .filter(c => c && !this._hidden.has(c.key));
  }

  _row(k) { return this._rows.find(r => r._k === Number(k)); }

  // 6th CSV column is optional — anything missing/blank/unrecognised means enabled.
  _isDisabled(v) {
    if (typeof v === "boolean") return v;
    const s = String(v == null ? "" : v).trim().toLowerCase();
    return s === "disabled" || s === "1" || s === "true" || s === "yes";
  }

  _disabledCount() { return this._rows.filter(r => r.disabled).length; }

  // The integration writes the CSV with a real writer, so commas and quotes no
  // longer have to be stripped here — only newlines, which have no place in a cell.
  _clean(v) { return String(v == null ? "" : v).replace(/[\r\n]/g, " ").trim(); }

  _norm(v) {
    const m = String(v || "").match(/([0-9a-f]{6})/i);
    return m ? "#" + m[1].toUpperCase() : "#808080";
  }

  // ── colors ───────────────────────────────────────────────
  _parseColor(s) {
    if (!s) return null;
    s = String(s).trim();
    let m = s.match(/^#?([0-9a-f]{6})/i);
    if (m) return [parseInt(m[1].slice(0,2),16), parseInt(m[1].slice(2,4),16), parseInt(m[1].slice(4,6),16)];
    m = s.match(/rgba?\(\s*(\d+)[,\s]+(\d+)[,\s]+(\d+)/i);
    if (m) return [+m[1], +m[2], +m[3]];
    return null;
  }

  _lum(r, g, b) {
    const f = c => { c /= 255; return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
  }

  _contrast(a, b) { return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05); }

  _css(rgb) {
    return "#" + rgb.map(v => Math.max(0, Math.min(255, v)).toString(16)
      .padStart(2, "0")).join("").toUpperCase();
  }

  _bg() {
    const cs = getComputedStyle(this);
    let c = this._parseColor(cs.getPropertyValue("--ha-card-background"))
         || this._parseColor(cs.getPropertyValue("--card-background-color"))
         || this._parseColor(cs.getPropertyValue("--primary-background-color"));
    if (c) return c;

    const card = this.querySelector("ha-card");
    if (card) {
      const cc = getComputedStyle(card).backgroundColor;
      if (cc && cc !== "transparent" && cc.indexOf("rgba(0, 0, 0, 0)") !== 0) {
        c = this._parseColor(cc);
        if (c) return c;
      }
    }

    const t = this._parseColor(cs.getPropertyValue("--primary-text-color"));
    if (t) return this._lum(...t) > 0.5 ? [0, 0, 0] : [255, 255, 255];

    if (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches)
      return [0, 0, 0];
    return [255, 255, 255];
  }

  connectedCallback() {
    requestAnimationFrame(() => this._recolor());
    setTimeout(() => this._recolor(), 400);
  }

  _recolor() {
    if (!this._built) return;
    const bg = this._bg();
    this.style.setProperty("--bte-ring", this._css(this._readable(bg, bg, 2.5)));
    this.querySelectorAll("input.hx").forEach(inp => {
      const row = this._row(inp.dataset.k);
      inp.style.color = this._textFor(row ? row.color_code : inp.value, bg);
    });
  }

  _readable(rgb, bg, min) {
    const bl = this._lum(...bg);
    const tgt = bl > 0.45 ? [0, 0, 0] : [255, 255, 255];
    let out = rgb.slice();
    for (let t = 0; t <= 1.0001; t += 0.04) {
      out = rgb.map((v, i) => Math.round(v + (tgt[i] - v) * t));
      if (this._contrast(this._lum(...out), bl) >= min) break;
    }
    return out;
  }

  _textFor(code, bg) {
    const rgb = this._parseColor(code);
    return rgb ? this._css(this._readable(rgb, bg, 4)) : "var(--primary-text-color)";
  }

  _esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, c =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  // ── render ───────────────────────────────────────────────
  _render() {
    const bg = this._bg();
    const ring = this._css(this._readable(bg, bg, 2.5));

    this.innerHTML = `
      <ha-card header="${this._esc(this._cfg.title)}">
        <style>
          .bte-wrap { padding: 0 16px 16px; }
          .bte-tools { display:flex; gap:6px; align-items:center; margin-bottom:10px; flex-wrap:wrap; }
          .bte-tools input.f { flex:1; min-width:140px; padding:7px 10px; border-radius:8px;
            border:1px solid var(--divider-color); background:var(--card-background-color);
            color:var(--primary-text-color); font-size:13px; }
          .tbtn { background:none; border:1px solid var(--divider-color);
            color:var(--primary-text-color); border-radius:8px; padding:6px 10px;
            font-size:12px; cursor:pointer; white-space:nowrap; }
          .tbtn:hover { border-color:var(--primary-color); color:var(--primary-color); }
          .tbtn.on { border-color:var(--primary-color); color:var(--primary-color);
            background:rgba(var(--rgb-primary-color),.12); }
          .bte-msg { margin:8px 0; padding:8px 10px; border-radius:8px; font-size:12.5px;
            background:rgba(var(--rgb-primary-color),.12); display:none; }
          .bte-msg.warn { background:rgba(255,152,0,.18); }
          .bte-msg.err { background:rgba(244,67,54,.18); }
          .bte-scroll { overflow-x:auto; }
          table.bte { width:100%; border-collapse:collapse; font-size:13px; }
          table.bte th { text-align:left; font-weight:500; color:var(--secondary-text-color);
            font-size:11px; text-transform:uppercase; letter-spacing:.4px; white-space:nowrap;
            padding:4px 13px; border-bottom:1px solid var(--divider-color);
            /* Sticks when the wrapper is height-bounded. The shadow redraws
               the divider: collapsed borders do not travel with sticky cells.
               Opaque background, or rows show through while scrolled. */
            position:sticky; top:0; z-index:2;
            background:var(--ha-card-background, var(--card-background-color));
            box-shadow:0 1px 0 var(--divider-color); }
          table.bte th.tight { padding:4px 6px; }
          .phead { display:inline-block; width:74px; text-align:right; padding-right:7px; }
          table.bte td { padding:4px 6px; border-bottom:1px solid var(--divider-color); }
          table.bte tr.dragging { opacity:.55; background:rgba(var(--rgb-primary-color),.12); }
          .modeBtn { background:none; border:1px solid var(--divider-color); border-radius:7px;
            color:var(--secondary-text-color); font-size:13px; line-height:1;
            padding:4px 6px; cursor:pointer; }
          .modeBtn:hover { border-color:var(--primary-color); color:var(--primary-color); }
          .grip { display:inline-block; cursor:grab; touch-action:none; user-select:none;
            font-size:16px; color:var(--secondary-text-color); padding:2px 4px; line-height:1; }
          .grip:active { cursor:grabbing; }
          .arrows { display:flex; gap:2px; }
          .arrows button { background:none; border:1px solid var(--divider-color);
            color:var(--secondary-text-color); border-radius:6px; width:24px; height:24px;
            font-size:12px; line-height:1; padding:0; cursor:pointer; }
          .arrows button:hover:not([disabled]) { border-color:var(--primary-color);
            color:var(--primary-color); }
          .arrows button[disabled] { opacity:.25; cursor:default; }
          .grip.off, .arrows.off { opacity:.25; pointer-events:none; }
          input.sw { width:26px; height:26px; padding:0; border:none; background:none;
            border-radius:5px; cursor:pointer; box-shadow:0 0 0 1px ${ring}; }
          input.cell { width:100%; min-width:90px; padding:5px 7px; border-radius:7px;
            border:1px solid transparent; background:transparent;
            color:var(--primary-text-color); font-size:13px; }
          input.cell:hover { border-color:var(--divider-color); }
          input.cell:focus { border-color:var(--primary-color); background:var(--card-background-color);
            outline:none; }
          input.hx { font-family:monospace; font-size:12px; font-weight:600; min-width:86px; width:86px; }
          input.ser { font-family:monospace; font-size:11px; min-width:140px; }
          input.p { width:74px; min-width:74px; text-align:right; }
          .pricecell { display:flex; align-items:center; gap:4px; justify-content:flex-start; }
          .setdef { background:none; border:1px solid var(--divider-color); border-radius:6px;
            color:var(--secondary-text-color); font-size:9px; font-weight:600;
            letter-spacing:.3px; padding:4px 5px; cursor:pointer; }
          .setdef:hover { border-color:var(--primary-color); color:var(--primary-color); }
          .bte-modal { position:fixed; inset:0; z-index:99999; background:rgba(0,0,0,.6);
            display:flex; align-items:center; justify-content:center; padding:20px; }
          .bte-sheet { width:min(94vw,380px); max-height:80vh; display:flex; flex-direction:column;
            background:var(--card-background-color); color:var(--primary-text-color);
            border:1px solid var(--divider-color); border-radius:14px; overflow:hidden;
            box-shadow:0 12px 48px rgba(0,0,0,.5); }
          .bte-sheet-head { padding:14px 16px 10px; border-bottom:1px solid var(--divider-color); }
          .bte-sheet-title { font-size:15px; font-weight:600; }
          .bte-sheet-sub { font-size:12px; color:var(--secondary-text-color); margin-top:2px; }
          .bte-sheet-body { overflow-y:auto; padding:6px 0; }
          .bte-target { display:flex; align-items:center; gap:10px; padding:8px 16px; }
          .bte-target + .bte-target { border-top:1px solid var(--divider-color); }
          .bte-target-label { flex:1; min-width:0; display:flex; flex-direction:column; }
          .bte-target-name { font-size:13px; overflow:hidden; text-overflow:ellipsis;
            white-space:nowrap; }
          .bte-target-cur { font-size:11px; color:var(--secondary-text-color); }
          .bte-sheet-foot { padding:10px 16px; border-top:1px solid var(--divider-color);
            display:flex; justify-content:flex-end; }
          .bte-sheet select { padding:5px 8px; border-radius:7px; font-size:12.5px;
            border:1px solid var(--divider-color); background:var(--card-background-color);
            color:var(--primary-text-color); }
          /* The colour-name dropdown: ~10 rows tall, the rest scrolls. */
          .bte-dd { position:fixed; z-index:100000; background:var(--card-background-color);
            border:1px solid var(--divider-color); border-radius:8px; padding:4px 0;
            box-shadow:0 6px 20px rgba(0,0,0,.28); font-size:12.5px;
            max-height:290px; overflow-y:auto; }
          .bte-dd .opt { padding:5px 12px; cursor:pointer; white-space:nowrap;
            color:var(--primary-text-color); }
          .bte-dd .opt:hover { background:rgba(var(--rgb-primary-color),.12); }
          .bte-dd .opt.on { color:var(--primary-color); font-weight:600; }
          .bte-dd .opt.muted { opacity:.55; cursor:default; }
          /* Child tag rows hang off their spool: inset, quiet, no divider
             between a spool and its own tags. The divider rides the TOP of
             each spool row, so blocks stay separated whether or not their
             (hidden) tag rows follow. */
          table.bte tr.sp td { border-bottom:none;
            border-top:1px solid var(--divider-color); }
          table.bte tbody tr.sp:first-child td { border-top:none; }
          table.bte tr.child td { border-bottom:none; padding-top:0; }
          table.bte td.tagline { padding-left:8px; }
          .taglabel { font-size:10px; color:var(--secondary-text-color);
            text-transform:uppercase; letter-spacing:.4px; margin-right:6px; }
          td.tagline input.ser { width:150px; margin-right:6px; }
          /* Room for the “typing it pairs the rows” hint to read in full. */
          td.tagline input.ser[data-f="serial_2"] { width:400px; max-width:60vw; }
          /* The spool is in the AMS right now — the chip names the slot,
             coloured per AMS unit, sitting beside the filament name. */
          td.flcell { white-space:nowrap; }
          td.flcell input.cell { width:calc(100% - 46px); min-width:9ch; }
          td.flcell:not(:has(.ldchip)) input.cell { width:100%; }
          .ldchip { display:inline-block; color:#fff; border-radius:9px;
            font-size:9.5px; font-weight:600; letter-spacing:.3px; padding:2px 7px;
            margin-left:4px; vertical-align:middle; white-space:nowrap; }
          /* The current print is feeding from this slot: a live dot on the
             chip, pulsing so “in use now” reads apart from merely loaded. */
          .ldchip .live { display:inline-block; width:5px; height:5px;
            border-radius:50%; background:#fff; margin-left:4px;
            vertical-align:1px; animation:bteLive 1.4s ease-in-out infinite; }
          @keyframes bteLive { 0%,100% { opacity:1; } 50% { opacity:.2; } }
          td.flcell:has(.ldchip.busy) input.cell { width:calc(100% - 56px); }
          /* The external holder's spool: a chip of its own, a colour that is
             no AMS unit's, and room for it beside a slot chip. */
          .ldchip.ext { background:#607D8B; }
          td.flcell:has(.ldchip + .ldchip) input.cell { width:calc(100% - 96px); }
          /* A dual-hotend printer's chip names the side, and is that much wider. */
          td.flcell:has(.ldchip.side) input.cell { width:calc(100% - 60px); }
          td.flcell:has(.ldchip + .ldchip.side) input.cell { width:calc(100% - 110px); }
          .exp { background:none; border:1px solid var(--divider-color); border-radius:6px;
            color:var(--secondary-text-color); font-size:10px; line-height:1;
            width:20px; height:20px; padding:0; cursor:pointer; margin-left:2px;
            vertical-align:middle; }
          .exp:hover { border-color:var(--primary-color); color:var(--primary-color); }
          table.bte tr.child td:first-child { border-left:2px solid var(--primary-color); }
          .del { background:none; border:none; color:var(--secondary-text-color);
            cursor:pointer; font-size:14px; padding:2px 4px; border-radius:6px; }
          .del:hover { color:var(--error-color,#f44336); }
          td.remcell { text-align:center; }
          .remw { background:none; border:none; padding:0; cursor:pointer;
            line-height:0; vertical-align:middle; }
          .remw.unknown { color:var(--secondary-text-color); font-size:18px;
            width:26px; height:26px; line-height:26px; }
          .remw:hover svg circle:last-child { filter:brightness(1.15); }
          .tog { background:none; border:1px solid var(--divider-color); border-radius:6px;
            color:var(--secondary-text-color); font-size:9px; font-weight:600;
            letter-spacing:.3px; padding:4px 0; width:36px; cursor:pointer; }
          .tog:hover { border-color:var(--primary-color); color:var(--primary-color); }
          .tog.isoff { border-color:var(--warning-color,#ff9800);
            color:var(--warning-color,#ff9800); }
          /* washed-out treatment for disabled rows — opacity only, so it reads
             the same way on the light PC theme and the pure-black phone theme */
          table.bte tr.dis td { opacity:.42; filter:saturate(.3); }
          table.bte tr.dis td.togcell { opacity:1; filter:none; }
          .bte-foot { display:flex; justify-content:space-between; align-items:center;
            margin-top:12px; font-size:12px; color:var(--secondary-text-color); gap:12px; }
          button.save { background:var(--primary-color); color:var(--text-primary-color);
            border:none; border-radius:9px; padding:9px 18px; font-size:13px;
            font-weight:500; cursor:pointer; }
          button.save[disabled] { opacity:.4; cursor:default; }
          input.sw { width:26px; height:26px; padding:0; border:none; background:none;
            border-radius:5px; cursor:pointer;
            box-shadow:0 0 0 1px var(--bte-ring, var(--divider-color)); }
        </style>
        <div class="bte-wrap">
          <div class="bte-tools">
            <input class="f" type="text" placeholder="Filter…">
            <button class="tbtn add">+ Row</button>
            <button class="tbtn settings" title="Table settings">⚙</button>
            <button class="tbtn reload">↻ Reload</button>
          </div>
          <div class="bte-msg"></div>
          <div class="bte-scroll">
            <table class="bte">
              <thead><tr>${this._headHtml()}</tr></thead>
              <tbody></tbody>
            </table>
          </div>
          <div class="bte-foot">
            <span class="bte-count"></span>
            <span>
              <button class="tbtn discard" style="display:none">Discard</button>
              <button class="save" disabled>Save</button>
            </span>
          </div>
        </div>
      </ha-card>`;

    this._built = true;

    const q = s => this.querySelector(s);

    q("input.f").addEventListener("input", e => {
      this._filter = e.target.value.toLowerCase();
      this._applyFilter();
    });

    q(".modeBtn").addEventListener("click", () => {
      this._mode = this._mode === "drag" ? "arrows" : "drag";
      this._paint();
      this._msg(this._mode === "drag"
        ? "Reorder mode: drag the ⠿ handle."
        : "Reorder mode: ↑ / ↓ buttons.");
    });

    q(".add").addEventListener("click", () => {
      this._rows.unshift({ _k: this._nextKey++, filament: "", color_code: "#808080",
        color_name: "", serial: "", serial_2: "", tray_uuid: "", remaining_g: "",
        cost_per_kg: 0, disabled: false });
      this._dirty = true;
      this._paint();
      const first = this.querySelector("tbody tr input.cell");
      if (first) first.focus();
    });

    q(".settings").addEventListener("click", () => this._openSettings());

    // The colour-name combo: focusing the cell drops the full palette down,
    // scrollable; typing switches it to a filter. Anything typed is accepted
    // as-is — the list is a convenience, not a constraint.
    const tbody = q("tbody");
    tbody.addEventListener("focusin", e => {
      const inp = e.target.closest('input[data-f="color_name"]');
      if (inp) this._openColorDd(inp);
    });
    tbody.addEventListener("focusout", () => this._closeColorDd());
    tbody.addEventListener("keydown", e => {
      if (e.key === "Escape") this._closeColorDd();
    });
    tbody.addEventListener("input", e => {
      const inp = e.target.closest('input[data-f="color_name"]');
      if (inp && this._dd) { this._ddTyped = true; this._fillColorDd(inp); }
    });
    q(".bte-scroll").addEventListener("scroll", () => this._closeColorDd());

    q(".reload").addEventListener("click", () => this._reload());
    q("button.save").addEventListener("click", () => this._save());
    q("button.discard").addEventListener("click", () => {
      if (!confirm("Discard unsaved changes?")) return;
      this._load();
      this._paint();
      this._msg("Changes discarded.");
    });

    this._applyScrollMode();
    this._paint();
  }

  _paint() {
    const bg = this._bg();
    const tbody = this.querySelector("tbody");
    const modeBtn = this.querySelector(".modeBtn");
    if (modeBtn) {
      modeBtn.textContent = this._mode === "drag" ? "⠿" : "↕";
      modeBtn.title = this._mode === "drag"
        ? "Drag mode — click for ↑/↓ buttons (better on touch)"
        : "Button mode — click for drag handles";
    }

    const groups = this._groups();
    const cols = this._cols();

    // One PARENT row per spool carrying everything its sides share, and one
    // CHILD row per tag underneath — shown when the spool is expanded, so
    // the serial plumbing stops widening the main grid.
    tbody.innerHTML = groups.map((group, gi) => {
      const top = group[0];
      const sig = this._groupSig(group);
      const expanded = this._isExpanded(sig);
      const key = group.map(r =>
        `${r.filament} ${r.color_name} ${r.color_code} ${r.serial} ${r.serial_2} ${r.tray_uuid}`
      ).join(" ").toLowerCase().replace(/"/g, "");

      const handle = `<td>${
        this._mode === "drag"
          ? `<span class="grip" data-k="${top._k}" title="Drag to reorder">⠿</span>`
          : `<span class="arrows">
               <button class="up" data-k="${top._k}" title="Move up" ${gi === 0 ? "disabled" : ""}>▲</button>
               <button class="down" data-k="${top._k}" title="Move down" ${
                 gi === groups.length - 1 ? "disabled" : ""}>▼</button>
             </span>`}<button class="exp" data-gs="${this._esc(sig)}" title="${
          expanded ? "Hide the spool's tags" : `Show the spool's tag${group.length > 1 ? "s" : ""}`}">${
          expanded ? "▾" : "▸"}</button></td>`;

      const cells = cols.map(c => this._cell(c, top, bg, expanded)).join("");
      const cls = [top.disabled ? "dis" : "", "sp"].filter(Boolean).join(" ");
      const parent = `<tr data-k="${top._k}" data-g="${gi}" data-gs="${this._esc(sig)}" data-s="${this._esc(key)}"${
        top.disabled ? ' data-dis="1"' : ""} class="${cls}">
        ${handle}${cells}
        <td class="togcell"><button class="tog${top.disabled ? " isoff" : ""}" data-k="${top._k}"
              title="${top.disabled ? "Disabled — click to enable" : "Enabled — click to disable"}"
              >${top.disabled ? "OFF" : "ON"}</button></td>
        <td><button class="del" data-scope="spool" data-k="${top._k}" title="Delete the spool${
          group.length > 1 ? " (both tags)" : ""}">✕</button></td>
      </tr>`;

      const children = group.map((r, ri) => {
        const ckey = `${r.serial} ${r.serial_2}`.toLowerCase().replace(/"/g, "");
        // The chip marks the tag the tray actually read — one side, not both.
        const slot = this._showLoaded ? this._slotOfOwn(r) : null;
        return `<tr class="child${r.disabled ? " dis" : ""}" data-child="1" data-ck="${r._k}"
          data-g="${gi}" data-gs="${this._esc(sig)}" data-cs="${this._esc(ckey)}"${
          r.disabled ? ' data-dis="1"' : ""}>
          <td></td>
          <td colspan="${cols.length}" class="tagline">
            <span class="taglabel">Tag ${ri + 1}</span>
            <input class="cell ser" type="text" data-k="${r._k}" data-f="serial"
              placeholder="serial" value="${this._esc(r.serial)}">${
            group.length === 1
              ? `<input class="cell ser" type="text" data-k="${r._k}" data-f="serial_2"
                  placeholder="other side — typing it pairs the rows · NO OTHER SIDE keeps it single"
                  title="The spool's other tag serial, to pair the rows — or NO OTHER SIDE for a one-tag spool the spool-id pairing must leave alone"
                  value="${this._esc(r.serial_2 || "")}">`
              : ""}${
            slot === null ? "" : this._chipHtml(slot, "This tag is the one in the AMS")}
          </td>
          <td></td>
          <td><button class="del" data-scope="tag" data-k="${r._k}" title="Delete this tag">✕</button></td>
        </tr>`;
      }).join("");

      return parent + children;
    }).join("") || `<tr><td colspan="${cols.length + 3}"
      style="text-align:center;padding:24px;opacity:.5">
      No tags — press “+ Row” to add one</td></tr>`;

    tbody.querySelectorAll("input[data-f]").forEach(inp => {
      inp.addEventListener("change", e => this._edit(e.target));
      if (inp.type === "color") inp.addEventListener("input", e => this._edit(e.target));
    });

    tbody.querySelectorAll("button.del").forEach(b => {
      b.addEventListener("click", e => {
        const k = Number(e.currentTarget.dataset.k);
        if (e.currentTarget.dataset.scope === "spool") {
          const group = this._groupOf(k);
          if (group.length > 1 && !confirm("Delete this spool — both of its tags?")) return;
          const gone = new Set(group.map(r => r._k));
          this._rows = this._rows.filter(r => !gone.has(r._k));
        } else {
          this._rows = this._rows.filter(r => r._k !== k);
        }
        this._dirty = true;
        this._paint();
      });
    });

    tbody.querySelectorAll("button.setdef").forEach(b => {
      b.addEventListener("click", e => this._openPricePicker(e.currentTarget.dataset.k));
    });

    tbody.querySelectorAll("button.remw").forEach(b => {
      b.addEventListener("click", e => this._editRemaining(e.currentTarget.dataset.k));
    });
    tbody.querySelectorAll("button.tog").forEach(b => {
      b.addEventListener("click", e => this._toggleDisabled(e.currentTarget.dataset.k));
    });

    tbody.querySelectorAll("button.up").forEach(b => {
      b.addEventListener("click", e => this._move(e.currentTarget.dataset.k, -1));
    });
    tbody.querySelectorAll("button.down").forEach(b => {
      b.addEventListener("click", e => this._move(e.currentTarget.dataset.k, 1));
    });

    tbody.querySelectorAll(".grip").forEach(g => {
      g.addEventListener("pointerdown", e => this._drag(e, g));
    });

    tbody.querySelectorAll("button.exp").forEach(b => {
      b.addEventListener("click", e => this._toggleExpand(e.currentTarget.dataset.gs));
    });

    this._applyFilter();
    requestAnimationFrame(() => this._recolor());
  }

  // ── colour-name dropdown ─────────────────────────────────────────────────
  _openColorDd(inp) {
    this._closeColorDd();
    if (!Array.isArray(this._colorNames) || !this._colorNames.length) return;

    const dd = document.createElement("div");
    dd.className = "bte-dd";
    // mousedown, not click: click would blur the input first and the
    // focusout close would eat the selection.
    dd.addEventListener("mousedown", e => {
      e.preventDefault();
      const opt = e.target.closest(".opt");
      if (!opt || !opt.dataset.v) return;
      inp.value = opt.dataset.v;
      this._closeColorDd();
      inp.dispatchEvent(new Event("change", { bubbles: true }));
    });
    this.appendChild(dd);
    this._dd = dd;
    this._ddFor = inp;
    // The full list first; filtering starts with the first keystroke.
    this._ddTyped = false;
    this._fillColorDd(inp);

    const r = inp.getBoundingClientRect();
    dd.style.left = r.left + "px";
    dd.style.minWidth = Math.max(r.width, 180) + "px";
    const h = dd.offsetHeight;
    dd.style.top = (r.bottom + h + 4 > window.innerHeight ? r.top - h - 2 : r.bottom + 2) + "px";
  }

  _fillColorDd(inp) {
    if (!this._dd) return;
    const q = this._ddTyped ? inp.value.trim().toLowerCase() : "";
    const names = q
      ? this._colorNames.filter(n => n.toLowerCase().includes(q))
      : this._colorNames;
    this._dd.innerHTML = names.map(n =>
      `<div class="opt${n === inp.value ? " on" : ""}" data-v="${this._esc(n)}">${this._esc(n)}</div>`
    ).join("") || `<div class="opt muted">no palette match — keep typing, free text is fine</div>`;
  }

  _closeColorDd() {
    if (this._dd) { this._dd.remove(); this._dd = null; this._ddFor = null; }
  }

  // How much of the spool is left, as a ring: red under 10%, orange under
  // 20%, yellow under 30%, green above — against a 1 kg spool. Clicking it
  // swaps in a grams input; the value is synced from the cloud inventory
  // when one is configured, and editable either way.
  _remainingWheel(r) {
    const g = parseFloat(r.remaining_g);
    if (isNaN(g)) {
      return `<button class="remw unknown" data-k="${r._k}"
        title="Remaining unknown — click to set grams">◌</button>`;
    }
    const pct = Math.max(0, Math.min(100, (g / 1000) * 100));
    const color = pct < 10 ? "#f44336" : pct < 20 ? "#ff9800"
      : pct < 30 ? "#fdd835" : "#4caf50";
    const R = 15.9155;
    return `<button class="remw" data-k="${r._k}"
      title="${Math.round(g)} g left (${Math.round(pct)}%) — click to edit">
      <svg viewBox="0 0 36 36" width="26" height="26">
        <circle cx="18" cy="18" r="${R}" fill="none"
          stroke="var(--divider-color)" stroke-width="4"></circle>
        <circle cx="18" cy="18" r="${R}" fill="none" stroke="${color}"
          stroke-width="4" stroke-linecap="round"
          stroke-dasharray="${pct.toFixed(1)} ${(100 - pct).toFixed(1)}"
          stroke-dashoffset="25"></circle>
      </svg></button>`;
  }

  _editRemaining(k) {
    const btn = this.querySelector(`.remw[data-k="${k}"]`);
    const row = this._row(k);
    if (!btn || !row) return;
    const cell = btn.closest("td");
    const g = parseFloat(row.remaining_g);
    cell.innerHTML = `<input class="cell num" type="number" step="any" min="0"
      data-k="${k}" data-f="remaining_g" style="width:7ch"
      value="${isNaN(g) ? "" : g}">`;
    const inp = cell.querySelector("input");
    // Cell inputs get their listeners at paint time; this one is born later.
    inp.addEventListener("change", () => this._edit(inp));
    inp.focus();
    inp.select();
    // Back to the wheel once the edit is done — the change event has fired
    // by then and the value is in the row.
    inp.addEventListener("blur", () => { cell.innerHTML = this._remainingWheel(this._row(k) || row); });
  }

  _toggleDisabled(k) {
    const row = this._row(k);
    if (!row) return;
    const off = !row.disabled;
    // A spool's two tags are one physical thing, so it is retired whole —
    // the same rule the descriptive fields follow. Disabling one side alone
    // would leave the spool still pricing a slot through its other tag.
    const group = this._groupOf(row._k);
    const rows = group.length ? group : [row];

    for (const r of rows) {
      r.disabled = off;
      const tr = this.querySelector(`tbody tr[data-k="${r._k}"]`);
      const btn = tr && tr.querySelector("button.tog");
      if (btn) {
        btn.textContent = off ? "OFF" : "ON";
        btn.classList.toggle("isoff", off);
        btn.title = off ? "Disabled — click to enable" : "Enabled — click to disable";
      }
      if (tr) {
        tr.classList.toggle("dis", off);
        if (off) tr.dataset.dis = "1"; else delete tr.dataset.dis;
      }
    }
    this._dirty = true;

    const label = `${row.filament || "Row"}${row.color_name ? " · " + row.color_name : ""}`;
    const both = rows.length > 1 ? " (both tags)" : "";
    if (off && !this._showDisabled) {
      this._msg(`${label} disabled${both} and hidden — “Show disabled” to see it. `
        + "Press Save to write it to the file.");
    } else {
      this._msg(`${label} ${off ? "disabled" : "enabled"}${both} — `
        + "press Save to write it to the file.");
    }

    this._applyFilter();
  }

  // Whether any of a group's rows is currently on screen. Reordering is always
  // allowed — hidden rows simply keep their positions — but the arrow buttons
  // must step over groups the filter or the toggles hide, or a click would
  // swap with something invisible and appear to do nothing.
  _groupVisible(group) {
    return group.some(r => {
      const tr = this.querySelector(`tbody tr[data-k="${r._k}"]`);
      return tr && tr.style.display !== "none";
    });
  }

  _openSettings() {
    const toggleRow = (cls, on, label, hint) => `
      <div class="bte-target">
        <button class="tog${on ? "" : " isoff"}" data-set="${cls}">${on ? "ON" : "OFF"}</button>
        <span class="bte-target-label">
          <span class="bte-target-name">${label}</span>${
          hint ? `<span class="bte-target-cur">${hint}</span>` : ""}
        </span>
      </div>`;

    const draw = () => {
      const dis = this._disabledCount();
      const pairs = this._groups().filter(g => g.length > 1).length;
      return toggleRow("showdis", this._showDisabled,
          `Show disabled${dis ? ` (${dis})` : ""}`,
          "Disabled rows appear washed out")
        + toggleRow("expand", this._expandDefault,
          `Expand tags by default${pairs ? ` (${pairs} pairs)` : ""}`,
          "Each spool's tag serials as child rows; ▸ on the row overrides")
        + toggleRow("showloaded", this._showLoaded,
          "Show loaded slots",
          "A chip beside the filament name, coloured per AMS; "
          + "a pulsing dot marks the slots the running print uses; "
          + "EXT marks the spool on the external holder")
        + `<div class="bte-target">
            <span class="bte-target-label">
              <span class="bte-target-name">Table height</span>
              <span class="bte-target-cur">Bounded keeps the header on screen</span>
            </span>
            <select data-maxh>${[0, 50, 60, 70, 80].map(n =>
              `<option value="${n}"${this._maxH === n ? " selected" : ""}>${
                n ? n + "% of screen" : "Unlimited"}</option>`).join("")}</select>
          </div>`
        + `<div class="bte-target">
            <span class="bte-target-label"><span class="bte-target-name">Sort rows</span></span>
            <button class="tbtn" data-sort="type">By type</button>
            <button class="tbtn" data-sort="price">By price</button>
          </div>`
        + `<div class="bte-target"><span class="bte-target-label">
            <span class="bte-target-name" style="font-weight:600">Columns</span>
            <span class="bte-target-cur">Display only — saving always writes every field.</span>
          </span></div>`
        + this._order.map(key => {
          const col = BTE_COLS.find(c => c.key === key);
          const on = !this._hidden.has(key);
          return `<div class="bte-target" data-col="${key}">
            <button class="tog${on ? "" : " isoff"}" data-toggle="${key}"
                    title="${on ? "Shown — click to hide" : "Hidden — click to show"}"
                    >${on ? "ON" : "OFF"}</button>
            <span class="bte-target-label"><span class="bte-target-name">${
              this._esc(col.label || col.key)}</span></span>
            <span class="arrows">
              <button class="cup" data-move="${key}">▲</button>
              <button class="cdown" data-move="${key}">▼</button>
            </span>
          </div>`;
        }).join("");
    };

    const ov = document.createElement("div");
    ov.className = "bte-modal";
    ov.innerHTML = `
      <div class="bte-sheet" role="dialog" aria-modal="true">
        <div class="bte-sheet-head">
          <div class="bte-sheet-title">Table settings</div>
        </div>
        <div class="bte-sheet-body"></div>
        <div class="bte-sheet-foot">
          <button class="tbtn reset-cols">Reset columns</button>
          <button class="tbtn close">Done</button>
        </div>
      </div>`;

    const body = ov.querySelector(".bte-sheet-body");
    const render = () => {
      body.innerHTML = draw();
      body.querySelectorAll("[data-set]").forEach(b => {
        b.addEventListener("click", e => {
          const which = e.currentTarget.dataset.set;
          if (which === "showdis") {
            this._showDisabled = !this._showDisabled;
            this._applyFilter();
          } else if (which === "showloaded") {
            this._showLoaded = !this._showLoaded;
            this._saveCols();
            this._paint();
          } else {
            this._expandDefault = !this._expandDefault;
            // The new default applies everywhere: per-spool overrides were
            // relative to the old one and would now mean the opposite.
            this._expandOverrides.clear();
            this._saveCols();
            this._paint();
          }
          render();
        });
      });
      const maxh = body.querySelector("[data-maxh]");
      if (maxh) maxh.addEventListener("change", e => {
        this._maxH = Number(e.target.value) || 0;
        this._saveCols(); this._applyScrollMode();
      });
      body.querySelectorAll("[data-sort]").forEach(b => {
        b.addEventListener("click", e => {
          if (e.currentTarget.dataset.sort === "type") {
            this._rows.sort((a, b) =>
              (a.filament + a.color_name).toLowerCase() < (b.filament + b.color_name).toLowerCase() ? -1 : 1);
          } else {
            this._rows.sort((a, b) => (Number(b.cost_per_kg) || 0) - (Number(a.cost_per_kg) || 0));
          }
          this._rows = this._grouped();
          this._dirty = true;
          this._paint();
          this._msg("Reordered — press Save to write it to the file.");
        });
      });
      body.querySelectorAll("[data-toggle]").forEach(b => {
        b.addEventListener("click", e => {
          const key = e.currentTarget.dataset.toggle;
          if (this._hidden.has(key)) this._hidden.delete(key); else this._hidden.add(key);
          this._saveCols(); render(); this._refreshTable();
        });
      });
      body.querySelectorAll("[data-move]").forEach(b => {
        b.addEventListener("click", e => {
          const key = e.currentTarget.dataset.move;
          const dir = e.currentTarget.classList.contains("cup") ? -1 : 1;
          const i = this._order.indexOf(key);
          const j = i + dir;
          if (i < 0 || j < 0 || j >= this._order.length) return;
          this._order.splice(j, 0, this._order.splice(i, 1)[0]);
          this._saveCols(); render(); this._refreshTable();
        });
      });
    };
    render();

    const close = () => { ov.remove(); document.removeEventListener("keydown", esc); };
    const esc = e => { if (e.key === "Escape") close(); };
    ov.addEventListener("click", e => { if (e.target === ov) close(); });
    ov.querySelector("button.close").addEventListener("click", close);
    ov.querySelector("button.reset-cols").addEventListener("click", () => {
      this._order = BTE_DEFAULT_ORDER.slice();
      this._hidden = new Set();
      this._saveCols(); render(); this._refreshTable();
    });
    document.addEventListener("keydown", esc);
    this.appendChild(ov);
  }

  _headHtml() {
    return `<th class="tight" style="width:56px"><button class="modeBtn" title="Switch reorder mode"></button></th>`
      + this._cols().map(c => `<th class="${c.tight ? "tight" : ""}"${
          c.width ? ` style="width:${c.width}"` : ""}>${
          c.key === "price"
            ? `<span class="phead">${this._esc(this._cfg.unit)}</span>`
            : this._esc(c.label)}</th>`).join("")
      + `<th class="tight" style="width:44px"></th><th class="tight" style="width:30px"></th>`;
  }

  // Header and body only. A full _render() would rebuild the card's innerHTML
  // and take any open dialog down with it.
  _refreshTable() {
    const head = this.querySelector("thead tr");
    if (!head) return;
    head.innerHTML = this._headHtml();
    const modeBtn = this.querySelector(".modeBtn");
    if (modeBtn) {
      modeBtn.addEventListener("click", () => {
        this._mode = this._mode === "drag" ? "arrows" : "drag";
        this._paint();
      });
    }
    this._paint();
  }

  _cell(col, r, bg, expanded = false) {
    const k = r._k;
    switch (col.key) {
      case "swatch":
        return `<td><input class="sw" type="color" data-k="${k}" data-f="color_code"
                value="${this._esc(this._norm(r.color_code))}"></td>`;
      case "filament": {
        // Expanded, the chip moves down to the tag that is actually in the
        // tray; collapsed, the spool row carries it.
        const slot = this._showLoaded && !expanded ? this._slotOf(r) : null;
        const holders = this._holders();
        const ext = !this._showLoaded ? ""
          : holders ? this._holderChipsHtml(r, holders)
          : this._showsExternal(r) ? this._extChipHtml() : "";
        return `<td class="flcell"><input class="cell" type="text" data-k="${k}" data-f="filament"
                value="${this._esc(r.filament)}">${slot === null ? "" :
          this._chipHtml(slot, "This spool is in the AMS now")}${ext}</td>`;
      }
      case "hex":
        return `<td><input class="cell hx" type="text" data-k="${k}" data-f="hex"
                value="${this._esc(this._norm(r.color_code))}"
                style="color:${this._textFor(r.color_code, bg)}"></td>`;
      case "color_name":
        return `<td><input class="cell" type="text" data-k="${k}" data-f="color_name"
                value="${this._esc(r.color_name)}"></td>`;
      case "tray_uuid":
        // The printer cloud's per-spool id, learned when the spool is
        // loaded. Shared by a pair like every descriptive field: one spool,
        // one id.
        return `<td><input class="cell ser" type="text" data-k="${k}" data-f="tray_uuid"
                placeholder="learned on load" title="${this._esc(r.tray_uuid || "")}"
                value="${this._esc(r.tray_uuid || "")}"></td>`;
      case "remaining":
        return `<td class="remcell">${this._remainingWheel(r)}</td>`;
      case "price":
        return `<td><span class="pricecell">
                  <input class="cell p" type="number" step="0.01" min="0" data-k="${k}"
                         data-f="cost_per_kg" value="${(Number(r.cost_per_kg) || 0).toFixed(2)}">
                  <button class="setdef" data-k="${k}"
                          title="Push this price into one of the filament price entities">SET</button>
                </span></td>`;
      default:
        return "<td></td>";
    }
  }

  _move(k, dir) {
    // Reorder by spool, so a pair steps over its neighbour intact.
    const groups = this._groups();
    const i = groups.findIndex(g => g.some(r => r._k === Number(k)));
    if (i < 0) return;
    let j = i + dir;
    while (j >= 0 && j < groups.length && !this._groupVisible(groups[j])) j += dir;
    if (j < 0 || j >= groups.length) return;
    const tmp = groups[i];
    groups[i] = groups[j];
    groups[j] = tmp;
    this._rows = groups.flat();
    this._dirty = true;
    this._paint();
  }

  // Provided by the tag-library sensor, resolved from the entity registry —
  // the default price first, then one entry per configured slot. Lost in a
  // refactor once, so the SET button died with "not a function": keep the
  // fallback so even a sensor without the attribute yields a working picker.
  _priceTargets() {
    const st = this._hass && this._hass.states[this._cfg.entity];
    const targets = (st && st.attributes && st.attributes.price_targets) || [];
    if (targets.length) return targets;
    return [{ entity_id: this._cfg.default_price_entity, label: "Default price" }];
  }

  _openPricePicker(k) {
    const row = this._row(k);
    if (!row) return;
    const val = Number(row.cost_per_kg) || 0;
    const targets = this._priceTargets();
    const isExt = this._isExternal(row);
    // On a dual-hotend printer each external target is a holder of its own.
    const holders = this._holders();
    const onTarget = t => !!t.external && (holders
      ? this._onHolder(row, holders.find(h => h.holder === t.holder))
      : isExt);
    const what = `${this._esc(row.filament || "this filament")}`
      + (row.color_name ? ` · ${this._esc(row.color_name)}` : "");

    const ov = document.createElement("div");
    ov.className = "bte-modal";
    ov.innerHTML = `
      <div class="bte-sheet" role="dialog" aria-modal="true">
        <div class="bte-sheet-head">
          <div class="bte-sheet-title">Set price ${val.toFixed(2)} ${this._esc(this._cfg.unit)}</div>
          <div class="bte-sheet-sub">${what}</div>
        </div>
        <div class="bte-sheet-body">
          ${targets.map(t => `
            <div class="bte-target">
              <span class="bte-target-label">
                <span class="bte-target-name">${this._esc(t.label)}${
                  onTarget(t) ? " · this spool" : ""}</span>
                <span class="bte-target-cur" data-cur="${this._esc(t.entity_id)}"></span>
              </span>${
              onTarget(t)
                ? `<button class="setdef unset" data-holder="${t.holder || ""}" title="Stop treating this spool as the external one — the price stays">UNSET</button>`
                : ""}
              <button class="setdef pick" data-ent="${this._esc(t.entity_id)}"${
                t.external ? ` data-ext="1" data-holder="${t.holder || ""}"` : ""}${
                t.external ? ' title="Pushes the price AND declares this the spool on the external holder"' : ""}>SET</button>
            </div>`).join("")}
        </div>
        <div class="bte-sheet-foot">
          <button class="tbtn close">Cancel</button>
        </div>
      </div>`;

    // show what each target currently holds, so a wrong click is obvious
    ov.querySelectorAll("[data-cur]").forEach(el => {
      const s = this._hass && this._hass.states[el.dataset.cur];
      const cur = s ? Number(s.state) : NaN;
      el.textContent = isNaN(cur) ? "" : `now ${cur.toFixed(2)}`;
    });

    const close = () => { ov.remove(); document.removeEventListener("keydown", esc); };
    const esc = e => { if (e.key === "Escape") close(); };
    ov.addEventListener("click", e => { if (e.target === ov) close(); });
    ov.querySelector("button.close").addEventListener("click", close);
    ov.querySelectorAll("button.pick").forEach(b => {
      b.addEventListener("click", async e => {
        const ent = e.currentTarget.dataset.ent;
        const external = !!e.currentTarget.dataset.ext;
        const holder = Number(e.currentTarget.dataset.holder) || null;
        close();
        await this._applyPrice(ent, val, row);
        // The default price is the external holder's: pushing a spool there
        // also declares it the spool on the holder.
        if (external) await this._setExternal(row, holder);
      });
    });
    const unset = ov.querySelector("button.unset");
    if (unset) unset.addEventListener("click", async () => {
      const holder = Number(unset.dataset.holder) || null;
      close();
      await this._setExternal(null, holder);
    });

    document.addEventListener("keydown", esc);
    this.appendChild(ov);
  }

  // ``holder`` is only ever given on a dual-hotend printer, which has two.
  async _setExternal(row, holder) {
    const side = holder
      ? ((this._holders() || []).find(h => h.holder === holder) || {}).side : "";
    try {
      await this._hass.callService("bambu_costs", "set_external_spool",
        this._withEntry({ serial: row ? String(row.serial || "") : "",
          ...(holder ? { holder } : {}) }));
      const name = row
        ? `${row.filament || "This spool"}${row.color_name ? " · " + row.color_name : ""}` : "";
      if (side) {
        this._msg(row
          ? `${name} is now the spool on the ${side} external holder.`
          : `No spool is marked on the ${side} external holder any more.`);
        return;
      }
      this._msg(row
        ? `${row.filament || "This spool"}${row.color_name ? " · " + row.color_name : ""} is now the external spool.`
        : "No spool is marked external any more.");
    } catch (err) {
      this._msg("Could not set the external spool: " + err, "err");
    }
  }

  async _applyPrice(entity_id, val, row) {
    try {
      await this._hass.callService(entity_id.split(".")[0], "set_value",
        { entity_id, value: val });
      const st = this._hass.states[entity_id];
      const name = (st && st.attributes && st.attributes.friendly_name) || entity_id;
      this._msg(`${name} set to ${val.toFixed(2)} ${this._cfg.unit}`
        + (row.filament ? ` (${row.filament}${row.color_name ? " · " + row.color_name : ""}).` : "."));
    } catch (err) {
      this._msg("Could not set price: " + err, "err");
    }
  }

  _edit(el) {
    const row = this._row(el.dataset.k);
    if (!row) return;
    const f = el.dataset.f;
    const bg = this._bg();

    if (f === "cost_per_kg") {
      row.cost_per_kg = Number(el.value) || 0;
    } else if (f === "hex" || f === "color_code") {
      row.color_code = this._norm(el.value);
    } else if (f === "remaining_g") {
      const g = parseFloat(String(el.value).replace(",", "."));
      row.remaining_g = isNaN(g) ? "" : String(Math.max(0, g));
    } else {
      row[f] = el.value;
    }

    // A spool's two rows describe one physical thing, so the descriptive
    // fields stay identical across the pair. Serials are what tell the two
    // tags apart, so they stay per-row.
    if (f !== "serial" && f !== "serial_2") {
      for (const other of this._groupOf(row._k)) {
        if (other._k === row._k) continue;
        if (f === "cost_per_kg") other.cost_per_kg = row.cost_per_kg;
        else if (f === "hex" || f === "color_code") other.color_code = row.color_code;
        else other[f] = row[f];
        this._syncRowDom(other, bg);
      }
    }
    this._syncRowDom(row, bg);

    this._dirty = true;

    // Changing a serial can form or dissolve a pair — regroup so the partner
    // snaps adjacent (or apart) immediately instead of on the next reload.
    if (f === "serial" || f === "serial_2") {
      this._rows = this._grouped();
      this._paint();
      return;
    }
    this._updateFoot();
  }

  // Bring a row's inputs and search key in line with its data, without a
  // repaint that would steal focus from the field being edited.
  _syncRowDom(r, bg) {
    const tr = this.querySelector(`tbody tr[data-k="${r._k}"]`);
    if (!tr) return;
    const set = (sel, v) => {
      const el = tr.querySelector(sel);
      if (el && el.value !== v) el.value = v;
    };
    set('input[data-f="filament"]', r.filament);
    set('input[data-f="color_name"]', r.color_name);
    set('input[data-f="cost_per_kg"]', (Number(r.cost_per_kg) || 0).toFixed(2));
    set("input.sw", this._norm(r.color_code));
    const rem = tr.querySelector(".remcell");
    if (rem && !rem.querySelector('input[data-f="remaining_g"]')) {
      rem.innerHTML = this._remainingWheel(r);
    }
    const hx = tr.querySelector("input.hx");
    if (hx) {
      hx.value = this._norm(r.color_code);
      hx.style.color = this._textFor(r.color_code, bg);
    }
    // The spool row's search key covers every tag in the group.
    tr.dataset.s = this._groupOf(r._k).map(x =>
      `${x.filament} ${x.color_name} ${x.color_code} ${x.serial} ${x.serial_2} ${x.tray_uuid}`
    ).join(" ").toLowerCase().replace(/"/g, "");
  }

  _drag(ev, grip) {
    if (ev.button !== undefined && ev.button !== 0) return;
    ev.preventDefault();

    const tbody = this.querySelector("tbody");
    const tr = grip.closest("tr");
    if (!tr) return;
    // The handle spans the spool, so the partner row travels with it — even
    // one hidden by “Hide related”: insertBefore moves it all the same.
    const moving = [...tbody.querySelectorAll(`tr[data-g="${tr.dataset.g}"]`)];
    moving.forEach(row => row.classList.add("dragging"));

    const move = e => {
      e.preventDefault();
      const y = e.clientY;
      const rows = [...tbody.querySelectorAll("tr[data-g]")]
        .filter(x => !moving.includes(x) && x.style.display !== "none");
      if (!rows.length) return;

      // Hit-test whole spools, not rows. Dropping between the two rows of a
      // pair would split it, only for the grouping to snap it back together
      // on the next paint — the drop would appear not to stick.
      const blocks = [];
      for (const row of rows) {
        const tail = blocks[blocks.length - 1];
        if (tail && tail.g === row.dataset.g) tail.last = row;
        else blocks.push({ g: row.dataset.g, first: row, last: row });
      }

      const place = before => moving.forEach(row => tbody.insertBefore(row, before));
      const first = blocks[0];
      const last = blocks[blocks.length - 1];
      if (y < first.first.getBoundingClientRect().top) { place(first.first); return; }
      if (y > last.last.getBoundingClientRect().bottom) { moving.forEach(r => tbody.appendChild(r)); return; }

      for (const b of blocks) {
        const top = b.first.getBoundingClientRect().top;
        const bottom = b.last.getBoundingClientRect().bottom;
        if (y >= top && y <= bottom) {
          const after = y > (top + bottom) / 2;
          place(after ? b.last.nextSibling : b.first);
          break;
        }
      }
    };

    const up = () => {
      document.removeEventListener("pointermove", move);
      document.removeEventListener("pointerup", up);
      document.removeEventListener("pointercancel", up);
      moving.forEach(row => row.classList.remove("dragging"));
      const keys = [...tbody.querySelectorAll("tr.sp")].map(x => Number(x.dataset.k));
      const next = keys.map(k => this._groupOf(k)).flat();
      const same = next.length === this._rows.length
        && next.every((r, i) => this._rows[i] === r);
      if (!same) {
        this._rows = next;
        this._dirty = true;
        // Repaint so the group indexes match the new order.
        this._paint();
      }
    };

    document.addEventListener("pointermove", move, { passive: false });
    document.addEventListener("pointerup", up);
    document.addEventListener("pointercancel", up);
  }

  _applyFilter() {
    const qs = this._filter;
    const parents = [...this.querySelectorAll("tbody tr[data-s]")];
    const children = [...this.querySelectorAll("tbody tr[data-child]")];
    let hiddenDis = 0;

    for (const tr of parents) {
      const isDis = tr.dataset.dis === "1";
      const hit = (!qs || tr.dataset.s.includes(qs)) && (this._showDisabled || !isDis);
      tr.style.display = hit ? "" : "none";
      if (!hit && isDis && !this._showDisabled) hiddenDis++;
    }

    for (const tr of children) {
      const parent = parents.find(p => p.dataset.gs === tr.dataset.gs);
      const parentShown = !!parent && parent.style.display !== "none";
      // Children follow their spool: shown when it is expanded, or when the
      // filter names one of their serials specifically.
      const serialHit = qs && tr.dataset.cs.includes(qs);
      const show = parentShown && (this._isExpanded(tr.dataset.gs) || serialHit);
      tr.style.display = show ? "" : "none";
    }

    // The expand arrow mirrors what is actually visible.
    for (const parent of parents) {
      const btn = parent.querySelector("button.exp");
      if (!btn) continue;
      const anyChild = children.some(c =>
        c.dataset.gs === parent.dataset.gs && c.style.display !== "none");
      btn.textContent = anyChild ? "▾" : "▸";
    }

    this._shown = parents.filter(tr => tr.style.display !== "none").length;
    this._hiddenDis = hiddenDis;
    this._updateFoot();
  }


  _updateFoot() {
    const c = this.querySelector(".bte-count");
    if (c) {
      // Counted from the rows as edited, so the figures track unsaved changes
      // the same way the table does. A pair is one spool; a spool is active
      // while any of its rows is still enabled.
      const groups = this._groups();
      const active = groups.filter(g => g.some(r => !r.disabled)).length;
      const shown = this._shown === undefined ? groups.length : this._shown;
      c.textContent = `${shown} of ${groups.length} spools (${active} active)`
        + ` · ${this._rows.length} tags`
        + (this._hiddenDis ? ` · ${this._hiddenDis} disabled hidden` : "")
        + (this._dirty ? " · unsaved changes" : "");
    }

    const b = this.querySelector("button.save");
    if (b && !this._busy) { b.disabled = !this._dirty; b.textContent = "Save"; }
    const d = this.querySelector("button.discard");
    if (d) d.style.display = this._dirty && !this._busy ? "" : "none";
  }

  _msg(text, kind) {
    const m = this.querySelector(".bte-msg");
    if (!m) return;
    m.className = "bte-msg" + (kind ? " " + kind : "");
    m.textContent = text;
    m.style.display = text ? "block" : "none";
  }

  _sleep(ms) { return new Promise(r => setTimeout(r, ms)); }

  async _reload() {
    if (this._dirty && !confirm("Discard unsaved changes and reload from the file?")) return;
    this._busy = true;
    this._msg("Refreshing from file…");
    try {
      await this._hass.callService("homeassistant", "update_entity",
        { entity_id: this._cfg.entity });
      await this._sleep(1500);
    } catch (err) {
      this._msg("Could not refresh: " + err, "err");
    }
    this._busy = false;
    this._load();
    this._paint();
    this._msg("Reloaded.");
  }

  async _save() {
    if (!this._dirty || this._busy) return;
    const btn = this.querySelector("button.save");
    this._busy = true;
    btn.disabled = true;
    btn.textContent = "Checking…";
    this._msg("Checking the file hasn't changed…");

    try {
      await this._hass.callService("homeassistant", "update_entity",
        { entity_id: this._cfg.entity });
      await this._sleep(1500);

      if (JSON.stringify(this._sensorData()) !== this._baseSig) {
        this._msg("The file changed on disk (a tag was probably scanned). "
          + "Press ↻ Reload and redo your edits — nothing was written.", "warn");
        this._busy = false;
        btn.textContent = "Save";
        btn.disabled = false;
        return;
      }

      btn.textContent = "Saving…";
      this._msg("Writing the tag library…");
      const [domain, service] = this._cfg.save_service.split(".");
      await this._hass.callService(domain, service, this._withEntry({ tags: this._payload() }));
    } catch (err) {
      this._msg("Save failed: " + err, "err");
      this._busy = false;
      btn.textContent = "Save";
      btn.disabled = false;
      return;
    }

    // What is on screen IS what was just written — do not reload from the
    // sensor, which lags the write and would flash the pre-save list until
    // its refresh lands. The hass setter adopts that refresh as the new
    // baseline when it arrives (_justSaved).
    this._busy = false;
    this._dirty = false;
    this._justSaved = true;
    this._updateFoot();
    this._msg(`Saved ${this._rows.length} rows. Previous version kept as tags.csv.bak.`);
  }
}

// Defensive: a card loaded twice (stale resource plus new one) would
// otherwise throw on the second define and register nothing at all.
if (!customElements.get("bambu-costs-tags-editor")) customElements.define("bambu-costs-tags-editor", BambuCostsTagsEditor);
window.customCards = window.customCards || [];
if (!window.customCards.some(c => c.type === "bambu-costs-tags-editor")) window.customCards.push({
  type: "bambu-costs-tags-editor",
  name: "Bambu Costs: Tags Editor",
  description: "Editable, reorderable filament tag library",
});
// ── visual editor ────────────────────────────────────────────
// A schema-driven <ha-form>, so the card can be set up from the dashboard's
// own card editor instead of by hand in YAML. Only what the YAML decides is
// here: the visible columns, their order and the table height are per-browser
// view settings and stay in the card's own ⚙ sheet.
const BTE_SCHEMA = [
  {
    name: "entity",
    required: true,
    selector: { entity: { filter: [{ integration: "bambu_costs", domain: "sensor" }] } },
  },
  { name: "title", selector: { text: {} } },
  { name: "unit", selector: { text: {} } },
  {
    name: "default_price_entity",
    selector: { entity: { filter: [{ integration: "bambu_costs", domain: "number" }] } },
  },
  { name: "save_service", selector: { text: {} } },
];

const BTE_LABELS = {
  entity: "Tag library sensor",
  title: "Title",
  unit: "Price unit",
  default_price_entity: "Default price entity",
  save_service: "Save service",
};

const BTE_HELPERS = {
  entity: "The Bambu Costs sensor carrying the filament tag library.",
  title: "Card heading.",
  unit: "Shown under the PRICE header — EUR/kg, USD/kg. Leave empty to follow "
    + "the currency the integration is configured with.",
  default_price_entity: "The number entity a row with no price of its own falls back to.",
  save_service: "The service the Save button calls. Only worth changing if you "
    + "have put something else in front of the writer.",
};

class BambuCostsTagsCardEditor extends HTMLElement {
  setConfig(config) {
    this._config = Object.assign({}, config);
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    if (this._form) this._form.hass = hass;
  }

  // What the card falls back to when the option is absent. Shown in the form
  // so the fields read as the card actually behaves rather than as blanks —
  // and stripped again on the way out, so an untouched default never lands
  // in the YAML. `unit` is empty on purpose: unset means "ask the
  // integration", which is not a value the form can show.
  _defaults() {
    return {
      entity: "sensor.bambu_costs_tag_library",
      title: "Filament tags",
      unit: "",
      default_price_entity: "number.bambu_costs_default_filament_price",
      save_service: "bambu_costs.write_tags",
    };
  }

  _emit(value) {
    const defaults = this._defaults();
    const out = this._config.type ? { type: this._config.type } : {};
    for (const [k, v] of Object.entries(value || {})) {
      if (k === "type") continue;
      // A cleared field comes back as "" — leaving it out lets the card's own
      // default apply again instead of writing a blank into the YAML.
      if (v === "" || v === undefined || v === null) continue;
      if (k !== "entity" && JSON.stringify(v) === JSON.stringify(defaults[k])) continue;
      out[k] = v;
    }
    this._config = out;
    this.dispatchEvent(new CustomEvent("config-changed", {
      detail: { config: out }, bubbles: true, composed: true,
    }));
  }

  _render() {
    if (!this._form) {
      this._form = document.createElement("ha-form");
      this._form.computeLabel = s => BTE_LABELS[s.name] || s.name;
      this._form.computeHelper = s => BTE_HELPERS[s.name] || "";
      this._form.addEventListener("value-changed", ev => {
        ev.stopPropagation();
        this._emit(ev.detail.value);
      });
      this.appendChild(this._form);
    }
    if (this._hass) this._form.hass = this._hass;
    this._form.schema = BTE_SCHEMA;
    this._form.data = Object.assign(this._defaults(), this._config);
  }
}

if (!customElements.get("bambu-costs-tags-card-editor")) {
  customElements.define("bambu-costs-tags-card-editor", BambuCostsTagsCardEditor);
}
