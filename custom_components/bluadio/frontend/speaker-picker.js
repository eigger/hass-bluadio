// The live speaker list of Bluadio's "Add speaker" dialog. ha-selector creates
// this element for the selector type "bluadio_speaker". No dependencies.
(() => {
  const TAG = "ha-selector-bluadio_speaker";
  if (customElements.get(TAG)) return;

  const TEXT = {
    en: { scanning: "Scanning for speakers…", stopped: "Scan stopped.", done: "Scan finished.", stop: "Stop", again: "Scan again", left: (n) => `${n} s left`,
      empty: "Speakers appear here as they are found.",
      reloaded: "Bluadio was reloaded. Close this window and open Add speaker again." },
    ko: { scanning: "스피커를 검색하고 있습니다…", stopped: "검색을 중지했습니다.", done: "검색을 마쳤습니다.", stop: "중지", again: "다시 검색", left: (n) => `${n}초 남음`,
      empty: "발견한 스피커가 여기에 나옵니다.",
      reloaded: "Bluadio를 다시 불러왔습니다. 이 창을 닫고 스피커 추가를 다시 여세요." },
  };
  const ERRORS = "component.bluadio.config_subentries.speaker.error.";
  const STYLE = `
    :host { display: block; color: var(--primary-text-color); }
    fieldset { border: 0; margin: 0; padding: 0; min-width: 0; }
    legend { padding: 0; font-weight: 500; }
    /* A fixed height: arriving rows must not move the dialog or each other. */
    .list { height: 164px; overflow-y: auto; }
    .empty { margin: 0; padding: 10px 0; color: var(--secondary-text-color); }
    [hidden] { display: none; }
    label { display: flex; align-items: center; gap: 12px; min-height: 40px; cursor: pointer;
      border-bottom: 1px solid var(--divider-color); overflow-wrap: anywhere; }
    input { margin: 0; flex: none; accent-color: var(--primary-color); }
    :disabled, :disabled label { cursor: default; opacity: 0.6; }
    .bar { display: flex; align-items: center; gap: 8px; margin-top: 12px; min-height: 48px; }
    .status { flex: 1; min-width: 0; color: var(--secondary-text-color); }
    button { flex: none; font: inherit; padding: 6px 16px; cursor: pointer; background: transparent;
      color: var(--primary-color); border: 1px solid var(--divider-color); border-radius: 18px; }
  `;

  class SpeakerPicker extends HTMLElement {
    constructor() {
      super();
      this._rows = new Map();
      const root = this.attachShadow({ mode: "open" });
      const style = document.createElement("style");
      style.textContent = STYLE;
      this._group = document.createElement("fieldset");
      this._legend = document.createElement("legend");
      this._list = document.createElement("div");
      this._list.className = "list";
      this._empty = document.createElement("p");
      this._empty.className = "empty";
      this._list.append(this._empty);
      this._group.append(this._legend, this._list);
      const bar = document.createElement("div");
      bar.className = "bar";
      const status = document.createElement("div");
      status.className = "status";
      this._message = document.createElement("span");
      this._message.setAttribute("aria-live", "polite");
      this._count = document.createElement("span"); // Changes every second: not announced.
      status.append(this._message, " ", this._count);
      this._button = document.createElement("button");
      this._button.type = "button";
      this._button.hidden = true;
      this._button.addEventListener("click", () => this._toggle());
      // Home Assistant's form would submit on this Enter too. The click stays.
      this._button.addEventListener("keydown", (event) => {
        if (event.key === "Enter") event.stopPropagation();
      });
      bar.append(status, this._button);
      root.append(style, this._group, bar);
      // Properties set before this script defined the element hide the setters.
      for (const name of ["hass", "selector", "value", "label", "disabled"]) {
        if (Object.prototype.hasOwnProperty.call(this, name)) {
          const value = this[name];
          delete this[name];
          this[name] = value;
        }
      }
    }

    // Newer frontends no longer pass hass to selectors. Take the app's then.
    get hass() { return this._given || document.querySelector("home-assistant")?.hass; }
    set hass(hass) { this._given = hass; this._subscribe(); this._render(); }
    get selector() { return this._selector; }
    set selector(selector) { this._selector = selector; this._subscribe(); }
    get value() { return this._value; }
    set value(value) { this._value = value; this._check(); }
    get label() { return this._label; }
    set label(label) { this._label = label; this._render(); }
    get disabled() { return this._disabled; }
    set disabled(disabled) { this._disabled = disabled; this._render(); }

    connectedCallback() {
      this._subscribe();
      this._render();
    }

    disconnectedCallback() {
      this._unsubscribe();
      clearInterval(this._timer);
      this._timer = undefined;
      clearTimeout(this._retry);
      this._retry = undefined;
    }

    focus() {
      (this._group.querySelector("input") || this._button).focus();
    }

    get _flowId() { return this._selector?.bluadio_speaker?.flow_id; }

    // The connection renews its subscriptions after a reconnect by itself.
    _subscribe() {
      const connection = this.hass?.connection;
      const flowId = this._flowId;
      if (!this.isConnected || !flowId) return;
      if (!connection) {
        // Without a hass setter nothing tells when it arrives.
        this._retry ??= setTimeout(() => {
          this._retry = undefined;
          this._subscribe();
          this._render();
        }, 200);
        return;
      }
      if (this._sub?.connection === connection && this._sub.flowId === flowId) return;
      this._unsubscribe();
      if (this._rows.size && this._stateFlow !== flowId) {
        for (const row of this._rows.values()) row.element.remove();
        this._rows.clear();
        this._state = undefined;
      }
      const sub = (this._sub = { connection, flowId });
      sub.done = connection.subscribeMessage(
        (state) => sub === this._sub && this._update(state, flowId),
        { type: "bluadio/scan/subscribe", flow_id: flowId },
      );
      sub.done.catch(() => sub === this._sub && this._lost());
    }

    _unsubscribe() {
      this._sub?.done.then((unsubscribe) => unsubscribe()).catch(() => {});
      this._sub = undefined;
    }

    _lost() {
      this._update({ running: false, remaining: 0, stopped: false, reason: "not_loaded", options: [] }, this._flowId);
    }

    async _toggle() {
      if (this._busy || this._disabled || !this._state) return;
      this._busy = true;
      try {
        const action = this._state.running ? "stop" : "start";
        await this.hass.connection.sendMessagePromise({ type: `bluadio/scan/${action}`, flow_id: this._flowId });
      } catch (err) {
        // Other failures keep the list. The button can be pressed again.
        if (["not_found", "not_loaded", "unknown_command"].includes(err?.code)) this._lost();
      } finally {
        this._busy = false;
      }
    }

    _update(state, flowId) {
      this._state = state;
      this._stateFlow = flowId;
      this._end = Date.now() + state.remaining * 1000;
      const listed = new Set(state.options.map((option) => option.value));
      for (const [value, row] of this._rows) {
        if (!listed.has(value)) {
          row.element.remove();
          this._rows.delete(value);
        }
      }
      // Rows are added at the end and never rebuilt, so focus and selection stay.
      for (const { value, label } of state.options) {
        const row = this._rows.get(value) || this._add(value);
        if (row.text.textContent !== label) row.text.textContent = label;
      }
      if (this._value && !listed.has(this._value)) this._select("");
      this._check();
      this._render();
    }

    _add(value) {
      const element = document.createElement("label");
      const input = document.createElement("input");
      input.type = "radio";
      input.name = "speaker";
      input.value = value;
      input.addEventListener("change", () => this._select(value));
      const text = document.createElement("span");
      element.append(input, text);
      this._list.append(element);
      const row = { element, input, text };
      this._rows.set(value, row);
      return row;
    }

    _select(value) {
      this._value = value;
      this.dispatchEvent(new CustomEvent("value-changed", { detail: { value }, bubbles: true, composed: true }));
    }

    _check() {
      for (const [value, row] of this._rows) row.input.checked = value === this._value;
    }

    _render() {
      const state = this._state;
      const text = TEXT[this.hass?.language?.startsWith("ko") ? "ko" : "en"];
      this._legend.textContent = this._label || "";
      this._group.disabled = !!this._disabled;
      // Kept in place after a reload, so the dialog keeps its size.
      this._empty.textContent = state?.reason === "not_loaded" ? "" : text.empty;
      this._empty.hidden = this._rows.size > 0;
      if (!state) return;
      let message = state.running ? text.scanning : state.stopped ? text.stopped : text.done;
      if (state.reason === "not_loaded") {
        message = text.reloaded;
      } else if (state.reason) {
        message = (this.hass?.localize(ERRORS + state.reason) || state.reason).replaceAll("`", "");
      }
      // Writing the same text again would announce it again.
      if (this._message.textContent !== message) this._message.textContent = message;
      this._button.hidden = state.reason === "not_loaded";
      this._button.disabled = !!this._disabled;
      const action = state.running ? text.stop : text.again;
      if (this._button.textContent !== action) this._button.textContent = action;
      this._tick(text);
      if (state.running && this.isConnected) {
        this._timer ??= setInterval(() => this._render(), 1000);
      } else {
        clearInterval(this._timer);
        this._timer = undefined;
      }
    }

    _tick(text) {
      const left = Math.max(0, Math.ceil((this._end - Date.now()) / 1000));
      this._count.textContent = this._state.running ? text.left(left) : "";
    }
  }

  customElements.define(TAG, SpeakerPicker);
})();
