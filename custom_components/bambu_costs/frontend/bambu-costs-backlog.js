// The filament backlog: spools bought and not opened yet, counted per type.
//
// A line is a product and a colour with a count — no price, because a type
// is bought at different times for different money; the price belongs to a
// spool and is asked for when it is loaded. Every change saves by itself a
// moment later: this is a counter one reaches for with a spool in the other
// hand, not a table to review before committing.
class BambuCostsBacklog extends HTMLElement {
  setConfig(cfg) {
    if (!cfg.entity) throw new Error("Define an entity (sensor.bambu_costs_filament_backlog)");
    this._cfg = Object.assign({ title: "Filament backlog" }, cfg);
    this._rows = [];
    // Lines removed here whose removal has not reached the file yet.
    this._gone = new Set();
    this._goneSending = new Set();
    this._baseSig = null;
    this._libSig = null;
    this._saving = false;
    this._deferred = false;
    this._timer = null;
    this._nextKey = 1;
    this._built = false;
    // The order of the lines is theirs to choose, the way the tags editor's
    // is: a handle to drag with a mouse, arrow buttons under a finger.
    this._mode = (window.matchMedia && window.matchMedia("(pointer: coarse)").matches)
      ? "arrows" : "drag";
    // An order made here that has not reached the file yet.
    this._orderTouched = false;
    this._orderSending = false;
    this._dragging = false;
    // True while the sensor has no lines to show: not there, or unavailable.
    this._away = false;
  }

  getCardSize() { return 6; }

  static getConfigElement() {
    return document.createElement("bambu-costs-backlog-editor");
  }

  static getStubConfig(hass) {
    const states = (hass && hass.states) || {};
    const hit = Object.keys(states).find(id => {
      const a = states[id].attributes || {};
      return id.startsWith("sensor.") && Array.isArray(a.data) && Array.isArray(a.library_types);
    });
    return { entity: hit || "sensor.bambu_costs_filament_backlog" };
  }

  set hass(hass) {
    this._hass = hass;
    const server = this._sensorRows();
    if (!this._built) {
      this._away = !server;
      this._baseSig = server ? this._sig(server) : null;
      this._libSig = JSON.stringify(this._library());
      if (server) this._adopt(server);
      this._render();
      return;
    }

    // The sensor is away — the integration is reloading, Home Assistant is
    // starting. That is not an empty backlog: what is on screen stays, and
    // nothing is saved until the sensor is back to be measured against.
    if (!server) {
      if (!this._away) {
        this._away = true;
        this._status("Waiting for the backlog sensor…");
      }
      return;
    }
    let repaint = false;
    if (this._away) {
      this._away = false;
      this._status("");
      repaint = true;
      // What could not be saved meanwhile goes out now.
      if (this._pending()) this._changed();
    }

    const sig = this._sig(server);
    const lib = JSON.stringify(this._library());
    if (sig !== this._baseSig) {
      this._baseSig = sig;
      // Our own save coming back reads the same as what is on screen:
      // nothing to take in, and nothing to redraw.
      if (sig !== this._sig(this._rows)) {
        const before = JSON.stringify(this._payload(this._rows));
        this._adopt(server);
        // Often nothing visible moved — the file is merely one edit behind
        // this card — and then the lines are left alone, buttons and all.
        repaint = repaint || JSON.stringify(this._payload(this._rows)) !== before;
      }
    }
    if (lib !== this._libSig) {
      this._libSig = lib;
      repaint = true;
    }
    // A redraw that was held back is owed until it happens: the caret leaving
    // the card normally settles it, and any later update does if that was
    // missed.
    if (!repaint && !this._deferred) return;
    // The data is in step either way; only the redraw waits, so a field
    // that has the caret keeps it and a line being dragged stays in hand.
    if (this._editing() || this._dragging) this._deferred = true;
    else this._paint();
  }

  // ── data ─────────────────────────────────────────────────────────────────
  _state() { return this._hass && this._hass.states[this._cfg.entity]; }

  // The lines the sensor publishes; null when there is nothing to go by —
  // no sensor, or one that is unavailable and carries no lines at all.
  _sensorRows() {
    const st = this._state();
    const data = st && st.attributes && st.attributes.data;
    return Array.isArray(data) ? data : null;
  }

  // Anything made here that the file does not have yet.
  _pending() {
    return this._orderTouched || this._gone.size > 0
      || this._rows.some(r => r._touched && this._clean(r.filament));
  }

  _library() {
    const st = this._state();
    return (st && st.attributes && st.attributes.library_types) || [];
  }

  _withEntry(data) {
    const st = this._state();
    const id = st && st.attributes && st.attributes.entry_id;
    return id ? Object.assign({ entry_id: id }, data) : data;
  }

  _clean(v) { return String(v == null ? "" : v).replace(/\s+/g, " ").trim(); }

  // #RRGGBB, or "" for a line that means any colour of the product.
  _colour(v) {
    const m = /^#?([0-9a-fA-F]{6})/.exec(String(v == null ? "" : v).trim());
    return m ? "#" + m[1].toUpperCase() : "";
  }

  _count(v) {
    const n = Math.round(Number(v));
    return Number.isFinite(n) && n > 0 ? n : 0;
  }

  // The server gives a line without an id a new one on every save, so a line
  // made here gets its id here: it is then the same line from its first save
  // on, which is what a notification button holding the id needs.
  _newId() {
    const bytes = new Uint8Array(4);
    (window.crypto || window.msCrypto).getRandomValues(bytes);
    return Array.from(bytes, b => b.toString(16).padStart(2, "0")).join("");
  }

  _payload(rows) {
    return rows.map(r => ({
      id: r.id,
      filament: this._clean(r.filament),
      color_code: this._colour(r.color_code),
      color_name: this._clean(r.color_name),
      quantity: this._count(r.quantity),
      note: this._clean(r.note),
    }));
  }

  // What a list amounts to once saved: lines with no product do not exist.
  _sig(rows) {
    return JSON.stringify(this._payload(rows).filter(r => r.filament));
  }

  // Take in what the file holds now, keeping what is still in hand here.
  //
  // The list is saved whole, and it changes from outside too — a button on
  // a notification takes a spool off a line. So a line untouched here always
  // follows the file, even while another field has the caret: otherwise the
  // next save would quietly put an old count back. Only a line with an edit
  // that has not been saved yet keeps this card's version.
  //
  // The order works the same way: the file's, unless the lines were put in
  // an order here that has not been saved yet — then that order stands, and
  // a line added elsewhere joins at the end.
  _adopt(server) {
    const mine = new Map(this._rows.map(r => [r.id, r]));
    const theirs = new Map(server.map(s => [s.id, s]));
    const pending = r => r._touched || r._sending;
    const removed = id => this._gone.has(id) || this._goneSending.has(id);
    const merged = s => {
      const local = mine.get(s.id);
      if (local && pending(local)) return local;
      return Object.assign(local || { _k: this._nextKey++ }, {
        id: s.id || this._newId(),
        filament: s.filament || "",
        color_code: this._colour(s.color_code),
        color_name: s.color_name || "",
        quantity: this._count(s.quantity),
        note: s.note || "",
        _touched: false,
        _sending: false,
      });
    };

    if (this._orderTouched || this._orderSending) {
      // A line the file no longer has was removed somewhere else, unless it
      // was made here and is not saved yet.
      const out = this._rows.filter(r => theirs.has(r.id) || pending(r))
        .map(r => (theirs.has(r.id) ? merged(theirs.get(r.id)) : r));
      for (const s of server) {
        if (!mine.has(s.id) && !removed(s.id)) out.push(merged(s));
      }
      this._rows = out;
      return;
    }

    const out = server.filter(s => !removed(s.id)).map(merged);
    // A line the file does not have: one made here and not saved yet stays,
    // one that was saved before has been removed somewhere else.
    for (const r of this._rows) {
      if (!theirs.has(r.id) && pending(r)) out.push(r);
    }
    this._rows = out;
  }

  _row(k) { return this._rows.find(r => String(r._k) === String(k)); }

  _editing() {
    const el = document.activeElement;
    return !!el && this.contains(el) && el.tagName === "INPUT" && el.type !== "color";
  }

  // The same product in the same colour, however it was capitalised.
  _same(a, b) {
    return this._clean(a.filament).toLowerCase() === this._clean(b.filament).toLowerCase()
      && this._colour(a.color_code) === this._colour(b.color_code);
  }

  // How many spools of a line's type the filament table has open; null when
  // the table does not know the type at all. A line that stands for any
  // colour counts every colour of its product.
  _openCount(row) {
    const product = this._clean(row.filament).toLowerCase();
    const colour = this._colour(row.color_code);
    const hits = this._library().filter(t =>
      this._clean(t.filament).toLowerCase() === product
      && (!colour || this._colour(t.color_code) === colour));
    return product && hits.length ? hits.reduce((n, t) => n + (Number(t.open) || 0), 0) : null;
  }

  // ── saving ───────────────────────────────────────────────────────────────
  _changed(row) {
    if (row) row._touched = true;
    this._status("…");
    this._summary();
    clearTimeout(this._timer);
    this._timer = setTimeout(() => this._save(), 700);
  }

  async _save() {
    if (this._saving) { this._changed(); return; }
    if (!this._hass) return;
    // The list is saved whole, so it is only ever saved against a sensor
    // that says what the file holds. Without one, this card may be showing
    // less than the file has, and saving would write that over it. The
    // changes stay marked and go out when the sensor is back.
    if (!this._sensorRows()) {
      this._away = true;
      this._status("Not saved yet: waiting for the backlog sensor", "err");
      return;
    }
    // What goes out with this save. An edit made while it is under way is
    // marked afresh and goes out with the next one.
    const sending = this._rows.filter(r => r._touched && this._clean(r.filament));
    sending.forEach(r => { r._touched = false; r._sending = true; });
    const gone = this._gone;
    this._gone = new Set();
    this._goneSending = gone;
    const order = this._orderTouched;
    this._orderTouched = false;
    this._orderSending = order;
    this._saving = true;
    this._status("Saving…");
    try {
      await this._hass.callService("bambu_costs", "write_backlog",
        this._withEntry({ rows: this._payload(this._rows).filter(r => r.filament) }));
      sending.forEach(r => { r._sending = false; });
      this._status("Saved", "ok");
    } catch (err) {
      // Still on screen and still unsaved: the next change sends it again.
      sending.forEach(r => { r._sending = false; r._touched = true; });
      gone.forEach(id => this._gone.add(id));
      this._orderTouched = this._orderTouched || order;
      this._status("Could not save: " + (err && err.message ? err.message : err), "err");
    } finally {
      this._goneSending = new Set();
      this._orderSending = false;
      this._saving = false;
    }
  }

  // The lines were put in another order: it is saved like any other change.
  _reordered() {
    this._orderTouched = true;
    this._changed();
  }

  _status(text, kind) {
    const el = this.querySelector(".bbl-status");
    if (!el) return;
    el.textContent = text || "";
    el.className = "bbl-status" + (kind ? " " + kind : "");
    clearTimeout(this._statusTimer);
    if (kind === "ok") this._statusTimer = setTimeout(() => { el.textContent = ""; }, 2500);
  }

  // ── render ───────────────────────────────────────────────────────────────
  _esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, c =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  _render() {
    this.innerHTML = `
      <ha-card header="${this._esc(this._cfg.title)}">
        <style>
          .bbl-wrap { padding: 0 16px 16px; container-type:inline-size; }
          .bbl-tools { display:flex; gap:6px; align-items:center; flex-wrap:wrap; margin-bottom:6px; }
          .bbl-tools .modeBtn { background:none; border:1px solid var(--divider-color);
            border-radius:8px; color:var(--secondary-text-color); font-size:13px; line-height:1;
            padding:6px 8px; cursor:pointer; }
          .bbl-tools .modeBtn:hover { border-color:var(--primary-color); color:var(--primary-color); }
          .bbl-tools .tbtn { background:none; border:1px solid var(--divider-color);
            color:var(--primary-text-color); border-radius:8px; padding:6px 10px;
            font-size:12px; cursor:pointer; white-space:nowrap; }
          .bbl-tools .tbtn:hover { border-color:var(--primary-color); color:var(--primary-color); }
          .bbl-sum { margin-left:auto; font-size:12.5px; color:var(--secondary-text-color);
            white-space:nowrap; }
          .bbl-status { font-size:11.5px; color:var(--secondary-text-color); min-width:44px;
            text-align:right; }
          .bbl-status.ok { color:var(--success-color, #4CAF50); }
          .bbl-status.err { color:var(--error-color, #F44336); white-space:normal; }
          .bbl-row { display:flex; gap:8px; align-items:center; padding:7px 0;
            border-top:1px solid var(--divider-color); }
          .bbl-row.zero .bbl-main { opacity:.55; }
          .bbl-row.dragging { opacity:.55; background:rgba(var(--rgb-primary-color),.12); }
          .bbl-handle { flex:none; width:24px; display:flex; flex-direction:column;
            align-items:center; gap:2px; }
          .bbl-grip { cursor:grab; touch-action:none; user-select:none; font-size:16px;
            line-height:1; color:var(--secondary-text-color); padding:4px; }
          .bbl-grip:active { cursor:grabbing; }
          .bbl-handle button { width:24px; height:22px; padding:0; border-radius:6px;
            font-size:10px; line-height:1; border:1px solid var(--divider-color);
            background:none; color:var(--secondary-text-color); cursor:pointer; }
          .bbl-handle button:hover:not([disabled]) { border-color:var(--primary-color);
            color:var(--primary-color); }
          .bbl-handle button[disabled] { opacity:.25; cursor:default; }
          /* What the library says about the line, and its count, side by side. */
          .bbl-foot { flex:none; display:flex; align-items:center; gap:8px; }
          .bbl-meta { display:flex; align-items:center; gap:2px; }
          /* On a narrow card the product name gets the whole first line: the
             count moves under it instead of squeezing it. */
          @container (max-width: 540px) {
            .bbl-row { display:grid; grid-template-columns:auto auto minmax(0,1fr) auto;
              grid-template-areas:"h s m d" "h s f f"; column-gap:8px; row-gap:2px; }
            .bbl-handle { grid-area:h; }
            .bbl-row input.sw { grid-area:s; }
            .bbl-main { grid-area:m; }
            .bbl-row button.del { grid-area:d; }
            .bbl-foot { grid-area:f; flex-wrap:wrap; row-gap:2px; }
            .bbl-qty { margin-left:auto; }
          }
          .bbl-row input.sw { flex:none; width:28px; height:28px; padding:0; border:none;
            background:none; border-radius:6px; cursor:pointer;
            box-shadow:0 0 0 1px var(--divider-color); }
          /* No colour chosen: the line stands for any colour of the product. */
          .bbl-row input.sw.any { opacity:.35; box-shadow:0 0 0 1px var(--secondary-text-color);
            outline:1px dashed var(--secondary-text-color); outline-offset:2px; }
          .bbl-main { flex:1; min-width:0; }
          .bbl-row input.cell { width:100%; box-sizing:border-box; padding:4px 6px; border-radius:7px;
            border:1px solid transparent; background:transparent;
            color:var(--primary-text-color); font-size:13px; }
          .bbl-row input.cell:hover { border-color:var(--divider-color); }
          .bbl-row input.cell:focus { border-color:var(--primary-color);
            background:var(--card-background-color); outline:none; }
          .bbl-row input.name { font-weight:500; }
          .bbl-sub { display:flex; gap:4px; align-items:center; flex-wrap:wrap; }
          /* Narrow enough that the two share a line on a phone-width card. */
          .bbl-sub input.cell { flex:1 1 56px; width:auto; min-width:52px; font-size:12px;
            color:var(--secondary-text-color); }
          .bbl-open, .bbl-any { flex:none; font-size:11px; color:var(--secondary-text-color);
            white-space:nowrap; }
          .bbl-open { padding:0 4px; }
          .bbl-any { background:none; border:none; padding:2px 4px; cursor:pointer;
            text-decoration:underline dotted; }
          .bbl-any:hover { color:var(--primary-color); }
          .bbl-qty { flex:none; display:flex; align-items:center; gap:2px; }
          .bbl-qty button { width:30px; height:30px; border-radius:8px; font-size:17px; line-height:1;
            border:1px solid var(--divider-color); background:none;
            color:var(--primary-text-color); cursor:pointer; padding:0; }
          .bbl-qty button:hover { border-color:var(--primary-color); color:var(--primary-color); }
          .bbl-qty input.q { width:42px; text-align:center; font-size:15px; font-weight:600;
            padding:4px 0; border-radius:7px; border:1px solid transparent; background:transparent;
            color:var(--primary-text-color); -moz-appearance:textfield; }
          .bbl-qty input.q::-webkit-outer-spin-button,
          .bbl-qty input.q::-webkit-inner-spin-button { -webkit-appearance:none; margin:0; }
          .bbl-qty input.q:focus { border-color:var(--primary-color); outline:none;
            background:var(--card-background-color); }
          .bbl-row button.del { flex:none; background:none; border:none; cursor:pointer;
            color:var(--secondary-text-color); font-size:14px; padding:6px; border-radius:6px; }
          .bbl-row button.del:hover { color:var(--error-color, #F44336); }
          .bbl-empty { padding:18px 4px 6px; font-size:13px; color:var(--secondary-text-color); }
          .bbl-modal { position:fixed; inset:0; z-index:99999; background:rgba(0,0,0,.6);
            display:flex; align-items:center; justify-content:center; padding:20px; }
          .bbl-sheet { width:min(94vw,420px); max-height:80vh; display:flex; flex-direction:column;
            background:var(--card-background-color); color:var(--primary-text-color);
            border:1px solid var(--divider-color); border-radius:14px; overflow:hidden;
            box-shadow:0 12px 48px rgba(0,0,0,.5); }
          .bbl-sheet-head { padding:14px 16px 10px; border-bottom:1px solid var(--divider-color); }
          .bbl-sheet-title { font-size:15px; font-weight:600; margin-bottom:8px; }
          .bbl-sheet-head input { width:100%; box-sizing:border-box; padding:7px 10px;
            border-radius:8px; border:1px solid var(--divider-color); font-size:13px;
            background:var(--card-background-color); color:var(--primary-text-color); }
          .bbl-sheet-body { overflow-y:auto; }
          .bbl-pick { display:flex; align-items:center; gap:10px; width:100%; text-align:left;
            padding:9px 16px; background:none; border:none; cursor:pointer;
            border-top:1px solid var(--divider-color); color:var(--primary-text-color); }
          .bbl-pick:first-child { border-top:none; }
          .bbl-pick:hover { background:rgba(var(--rgb-primary-color),.10); }
          .bbl-dot { flex:none; width:18px; height:18px; border-radius:5px;
            box-shadow:0 0 0 1px var(--divider-color); }
          .bbl-pick-name { flex:1; min-width:0; font-size:13px; overflow:hidden;
            text-overflow:ellipsis; white-space:nowrap; }
          .bbl-pick-name small { color:var(--secondary-text-color); }
          .bbl-pick-meta { flex:none; font-size:11px; color:var(--secondary-text-color);
            text-align:right; white-space:nowrap; }
          .bbl-sheet-foot { padding:10px 16px; border-top:1px solid var(--divider-color);
            display:flex; justify-content:flex-end; }
          .bbl-sheet-foot button { background:none; border:1px solid var(--divider-color);
            color:var(--primary-text-color); border-radius:8px; padding:6px 12px;
            font-size:12px; cursor:pointer; }
        </style>
        <div class="bbl-wrap">
          <div class="bbl-tools">
            <button class="tbtn add-lib" title="Pick a product and colour the filament table already knows">+ From library</button>
            <button class="tbtn add-new" title="A product the filament table has never seen">+ New type</button>
            <button class="modeBtn"></button>
            <span class="bbl-sum"></span>
            <span class="bbl-status"></span>
          </div>
          <div class="bbl-list"></div>
        </div>
      </ha-card>`;

    this.querySelector(".add-lib").addEventListener("click", () => this._openPicker());
    this.querySelector(".add-new").addEventListener("click", () => this._addNew());
    this.querySelector(".modeBtn").addEventListener("click", () => {
      this._mode = this._mode === "drag" ? "arrows" : "drag";
      this._paint();
    });

    const list = this.querySelector(".bbl-list");
    list.addEventListener("change", e => this._onChange(e));
    list.addEventListener("click", e => this._onClick(e));
    list.addEventListener("pointerdown", e => {
      const grip = e.target.closest(".bbl-grip");
      if (grip) this._drag(e, grip);
    });
    // A redraw that was held back while a field had the caret happens once
    // the caret has left the card.
    this.addEventListener("focusout", () => setTimeout(() => {
      if (this._deferred && !this._editing() && !this._dragging) this._paint();
    }, 0));

    this._built = true;
    this._paint();
  }

  _rowHtml(r, i) {
    const any = !r.color_code;
    const open = this._openCount(r);
    const handle = this._mode === "drag"
      ? `<span class="bbl-grip" title="Drag to reorder">⠿</span>`
      : `<button class="up" title="Move up" aria-label="Move up"${i === 0 ? " disabled" : ""}>▲</button>
         <button class="down" title="Move down" aria-label="Move down"${
           i === this._rows.length - 1 ? " disabled" : ""}>▼</button>`;
    return `
      <div class="bbl-row${r.quantity ? "" : " zero"}" data-k="${r._k}">
        <span class="bbl-handle">${handle}</span>
        <input class="sw${any ? " any" : ""}" type="color" data-f="color_code"
               value="${this._esc((r.color_code || "#808080").toLowerCase())}"
               title="${any ? "Any colour. Click to pick one" : "Colour"}">
        <div class="bbl-main">
          <input class="cell name" type="text" data-f="filament"
                 placeholder="Product, for example Bambu PETG Matte" value="${this._esc(r.filament)}">
          <div class="bbl-sub">
            <input class="cell" type="text" data-f="color_name" placeholder="Colour name"
                   value="${this._esc(r.color_name)}">
            <input class="cell" type="text" data-f="note" placeholder="Note"
                   value="${this._esc(r.note)}">
          </div>
        </div>
        <div class="bbl-foot">
          <div class="bbl-meta">
            ${any ? "" : `<button class="bbl-any" title="Let this line stand for any colour of the product">any colour</button>`}
            ${open === null ? "" : `<span class="bbl-open" title="Spools of this type in the filament table that are not disabled">${open} open</span>`}
          </div>
          <div class="bbl-qty">
            <button class="minus" title="One fewer" aria-label="One fewer">−</button>
            <input class="q" type="number" min="0" step="1" data-f="quantity" value="${r.quantity}"
                   aria-label="Spools in the backlog">
            <button class="plus" title="One more" aria-label="One more">+</button>
          </div>
        </div>
        <button class="del" title="Remove this type from the backlog" aria-label="Remove">✕</button>
      </div>`;
  }

  _paint() {
    this._deferred = false;
    const list = this.querySelector(".bbl-list");
    if (!list) return;
    const modeBtn = this.querySelector(".modeBtn");
    if (modeBtn) {
      modeBtn.textContent = this._mode === "drag" ? "⠿" : "↕";
      modeBtn.title = this._mode === "drag"
        ? "Drag mode — click for ↑/↓ buttons (better on touch)"
        : "Button mode — click for drag handles";
    }
    list.innerHTML = this._rows.length
      ? this._rows.map((r, i) => this._rowHtml(r, i)).join("")
      : `<div class="bbl-empty">${this._away
        ? "Waiting for the backlog sensor."
        : "Nothing in the backlog. Add the spools that are waiting to be opened."}</div>`;
    this._summary();
  }

  // Bring one line's trimmings in step with its data without replacing its
  // inputs: a field that has just taken the caret must keep it.
  _refreshRow(rowEl, row) {
    const any = !row.color_code;
    const sw = rowEl.querySelector("input.sw");
    sw.classList.toggle("any", any);
    sw.title = any ? "Any colour. Click to pick one" : "Colour";
    if (any) sw.value = "#808080";
    rowEl.classList.toggle("zero", !row.quantity);

    const meta = rowEl.querySelector(".bbl-meta");
    let anyBtn = meta.querySelector(".bbl-any");
    let open = meta.querySelector(".bbl-open");
    if (any && anyBtn) anyBtn.remove();
    if (!any && !anyBtn) {
      anyBtn = document.createElement("button");
      anyBtn.className = "bbl-any";
      anyBtn.title = "Let this line stand for any colour of the product";
      anyBtn.textContent = "any colour";
      meta.insertBefore(anyBtn, open);
    }
    const count = this._openCount(row);
    if (count === null) {
      if (open) open.remove();
    } else {
      if (!open) {
        open = document.createElement("span");
        open.className = "bbl-open";
        open.title = "Spools of this type in the filament table that are not disabled";
        meta.appendChild(open);
      }
      open.textContent = `${count} open`;
    }
  }

  _summary() {
    const el = this.querySelector(".bbl-sum");
    if (!el) return;
    const named = this._rows.filter(r => this._clean(r.filament));
    const spools = named.reduce((n, r) => n + this._count(r.quantity), 0);
    const types = named.filter(r => this._count(r.quantity) > 0).length;
    el.textContent = `${spools} spool${spools === 1 ? "" : "s"} · ${types} type${types === 1 ? "" : "s"}`;
  }

  // ── editing ──────────────────────────────────────────────────────────────
  _onChange(e) {
    const el = e.target;
    const rowEl = el.closest(".bbl-row");
    const row = rowEl && this._row(rowEl.dataset.k);
    const field = el.dataset && el.dataset.f;
    if (!row || !field) return;
    if (field === "quantity") {
      row.quantity = this._count(el.value);
      el.value = row.quantity;
      rowEl.classList.toggle("zero", !row.quantity);
    } else if (field === "color_code") {
      row.color_code = this._colour(el.value);
      this._refreshRow(rowEl, row);
    } else {
      row[field] = el.value;
      if (field === "filament") this._refreshRow(rowEl, row);
    }
    this._changed(row);
  }

  _onClick(e) {
    const btn = e.target.closest("button");
    const rowEl = btn && btn.closest(".bbl-row");
    const row = rowEl && this._row(rowEl.dataset.k);
    if (!row) return;
    if (btn.classList.contains("up") || btn.classList.contains("down")) {
      this._move(row, btn.classList.contains("up") ? -1 : 1);
    } else if (btn.classList.contains("plus") || btn.classList.contains("minus")) {
      row.quantity = Math.max(0, this._count(row.quantity) + (btn.classList.contains("plus") ? 1 : -1));
      rowEl.querySelector("input.q").value = row.quantity;
      rowEl.classList.toggle("zero", !row.quantity);
      this._changed(row);
    } else if (btn.classList.contains("bbl-any")) {
      row.color_code = "";
      this._refreshRow(rowEl, row);
      this._changed(row);
    } else if (btn.classList.contains("del")) {
      const name = [this._clean(row.filament), this._clean(row.color_name)].filter(Boolean).join(" ");
      if (row.quantity > 0 && name
          && !confirm(`Remove ${name} from the backlog? It still counts ${row.quantity}.`)) return;
      this._rows = this._rows.filter(r => r !== row);
      this._gone.add(row.id);
      this._paint();
      this._changed();
    }
  }

  // ── order ────────────────────────────────────────────────────────────────
  // One step up or down, for the arrow buttons.
  _move(row, dir) {
    const i = this._rows.indexOf(row);
    const j = i + dir;
    if (i < 0 || j < 0 || j >= this._rows.length) return;
    this._rows.splice(i, 1);
    this._rows.splice(j, 0, row);
    this._paint();
    // The same button again, so a line can be walked several steps.
    const again = this.querySelector(
      `.bbl-row[data-k="${row._k}"] button.${dir < 0 ? "up" : "down"}`);
    if (again && !again.disabled) again.focus();
    this._reordered();
  }

  // Dragging by the handle: the line follows the pointer between the others,
  // and the order is read back off the screen when it is let go.
  _drag(ev, grip) {
    if (ev.button !== undefined && ev.button !== 0) return;
    ev.preventDefault();
    const list = this.querySelector(".bbl-list");
    const moving = grip.closest(".bbl-row");
    if (!list || !moving) return;
    this._dragging = true;
    moving.classList.add("dragging");

    const move = e => {
      e.preventDefault();
      const y = e.clientY;
      const rows = [...list.querySelectorAll(".bbl-row")].filter(r => r !== moving);
      if (!rows.length) return;
      const first = rows[0];
      const last = rows[rows.length - 1];
      if (y < first.getBoundingClientRect().top) { list.insertBefore(moving, first); return; }
      if (y > last.getBoundingClientRect().bottom) { list.appendChild(moving); return; }
      for (const r of rows) {
        const box = r.getBoundingClientRect();
        if (y >= box.top && y <= box.bottom) {
          list.insertBefore(moving, y > (box.top + box.bottom) / 2 ? r.nextSibling : r);
          break;
        }
      }
    };

    const up = () => {
      document.removeEventListener("pointermove", move);
      document.removeEventListener("pointerup", up);
      document.removeEventListener("pointercancel", up);
      moving.classList.remove("dragging");
      this._dragging = false;
      const order = [...list.querySelectorAll(".bbl-row")]
        .map(r => this._row(r.dataset.k)).filter(Boolean);
      const same = order.length === this._rows.length
        && order.every((r, i) => this._rows[i] === r);
      if (!same && order.length === this._rows.length) {
        this._rows = order;
        this._reordered();
      }
      // A redraw that was held back for the drag.
      if (this._deferred && !this._editing()) this._paint();
    };

    document.addEventListener("pointermove", move, { passive: false });
    document.addEventListener("pointerup", up);
    document.addEventListener("pointercancel", up);
  }

  _addNew() {
    const row = { _k: this._nextKey++, id: this._newId(), filament: "", color_code: "",
      color_name: "", quantity: 1, note: "", _touched: true };
    this._rows.push(row);
    this._paint();
    const input = this.querySelector(`.bbl-row[data-k="${row._k}"] input.name`);
    if (input) input.focus();
    // Nothing to save until it names a product.
  }

  // One more of a type the library knows: a line of its own the first time,
  // one more on the line after that.
  _addFromLibrary(type) {
    let row = this._rows.find(r => this._same(r, type));
    if (row) {
      row.quantity = this._count(row.quantity) + 1;
    } else {
      row = { _k: this._nextKey++, id: this._newId(), filament: type.filament || "",
        color_code: this._colour(type.color_code), color_name: type.color_name || "",
        quantity: 1, note: "" };
      this._rows.push(row);
    }
    this._paint();
    this._changed(row);
  }

  _openPicker() {
    const types = this._library();
    const ov = document.createElement("div");
    ov.className = "bbl-modal";
    ov.innerHTML = `
      <div class="bbl-sheet" role="dialog" aria-modal="true">
        <div class="bbl-sheet-head">
          <div class="bbl-sheet-title">Add from the filament table</div>
          <input type="text" placeholder="Filter…" aria-label="Filter">
        </div>
        <div class="bbl-sheet-body"></div>
        <div class="bbl-sheet-foot"><button class="close">Close</button></div>
      </div>`;
    const body = ov.querySelector(".bbl-sheet-body");
    const filter = ov.querySelector("input");

    const draw = () => {
      const words = filter.value.toLowerCase().split(/\s+/).filter(Boolean);
      const shown = types.filter(t => {
        const text = `${t.filament} ${t.color_name} ${t.color_code}`.toLowerCase();
        return words.every(w => text.includes(w));
      });
      body.innerHTML = shown.length ? shown.map(t => {
        const have = this._rows.find(r => this._same(r, t));
        const meta = [`${Number(t.open) || 0} open`];
        if (have) meta.push(`${this._count(have.quantity)} in backlog`);
        return `
          <button class="bbl-pick" data-i="${types.indexOf(t)}">
            <span class="bbl-dot" style="background:${this._esc(this._colour(t.color_code) || "#808080")}"></span>
            <span class="bbl-pick-name">${this._esc(t.filament)}
              <small>${t.color_name ? " · " + this._esc(t.color_name) : ""}</small></span>
            <span class="bbl-pick-meta">${this._esc(meta.join(" · "))}</span>
          </button>`;
      }).join("") : `<div class="bbl-empty" style="padding:16px">${types.length
        ? "Nothing matches." : "The filament table is empty."}</div>`;
    };

    const close = () => { ov.remove(); document.removeEventListener("keydown", esc); };
    const esc = e => { if (e.key === "Escape") close(); };
    ov.addEventListener("click", e => {
      if (e.target === ov) { close(); return; }
      const pick = e.target.closest(".bbl-pick");
      if (pick) {
        this._addFromLibrary(types[Number(pick.dataset.i)]);
        draw();          // the "in backlog" count on the line just picked
      }
    });
    ov.querySelector("button.close").addEventListener("click", close);
    filter.addEventListener("input", draw);
    document.addEventListener("keydown", esc);
    draw();
    this.appendChild(ov);
    filter.focus();
  }
}

if (!customElements.get("bambu-costs-backlog")) customElements.define("bambu-costs-backlog", BambuCostsBacklog);
window.customCards = window.customCards || [];
if (!window.customCards.some(c => c.type === "bambu-costs-backlog")) window.customCards.push({
  type: "bambu-costs-backlog",
  name: "Bambu Costs: Filament Backlog",
  description: "Spools bought and not opened yet, counted per type",
});

// ── visual editor ────────────────────────────────────────────
const BBL_SCHEMA = [
  {
    name: "entity",
    required: true,
    selector: { entity: { filter: [{ integration: "bambu_costs", domain: "sensor" }] } },
  },
  { name: "title", selector: { text: {} } },
];
const BBL_LABELS = { entity: "Backlog sensor", title: "Title" };
const BBL_HELPERS = {
  entity: "The Bambu Costs sensor carrying the filament backlog.",
  title: "Card heading.",
};

class BambuCostsBacklogEditor extends HTMLElement {
  setConfig(config) {
    this._config = Object.assign({}, config);
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    if (this._form) this._form.hass = hass;
  }

  // What the card falls back to when an option is absent: shown in the form
  // so it reads as the card behaves, and left out of the YAML again when
  // untouched.
  _defaults() {
    return { entity: "sensor.bambu_costs_filament_backlog", title: "Filament backlog" };
  }

  _emit(value) {
    const defaults = this._defaults();
    const out = this._config.type ? { type: this._config.type } : {};
    for (const [k, v] of Object.entries(value || {})) {
      if (k === "type") continue;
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
      this._form.computeLabel = s => BBL_LABELS[s.name] || s.name;
      this._form.computeHelper = s => BBL_HELPERS[s.name] || "";
      this._form.addEventListener("value-changed", ev => {
        ev.stopPropagation();
        this._emit(ev.detail.value);
      });
      this.appendChild(this._form);
    }
    if (this._hass) this._form.hass = this._hass;
    this._form.schema = BBL_SCHEMA;
    this._form.data = Object.assign(this._defaults(), this._config);
  }
}

if (!customElements.get("bambu-costs-backlog-editor")) {
  customElements.define("bambu-costs-backlog-editor", BambuCostsBacklogEditor);
}
