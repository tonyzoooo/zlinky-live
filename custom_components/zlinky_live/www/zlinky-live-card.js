/**
 * ZLinky Live Lovelace card.
 *
 * Vanilla JS custom element, no build step. Serve it from the
 * integration (registered automatically as a Lovelace resource on
 * setup) and add it to a dashboard:
 *
 *   type: custom:zlinky-live-card
 *   entity: sensor.zlinky_today_color   # any ZLinky Live entity
 *   name: My Linky                      # optional
 *   max_power: 9000                     # optional gauge max, VA
 *
 * Entity discovery uses stable unique_ids, so renamed entities keep
 * working: the anchor entity identifies the device, then every entity
 * sharing its unique_id prefix is picked up. Individual entities can
 * be overridden with the `entities` map (keys below).
 *
 * Resource usage: renders are coalesced with requestAnimationFrame,
 * skipped entirely when no displayed value changed, and entity
 * discovery is cached (refreshed at most once a minute).
 */

const COLOR_STYLE = {
  blue: { bg: "#1565c0", fg: "#ffffff", label: "Blue" },
  white: { bg: "#e0e0e0", fg: "#212121", label: "White" },
  red: { bg: "#c62828", fg: "#ffffff", label: "Red" },
};

// Known unique_id suffixes after the device prefix, longest first so
// multi-word keys match before their prefixes.
const KNOWN_KEYS = [
  "red_days_remaining",
  "white_days_remaining",
  "blue_days_remaining",
  "subscription_price",
  "power_exceedance",
  "tempo_coherence",
  "tomorrow_color",
  "current_period",
  "today_color",
  "energy_price",
  "tempo_calendar",
  "apparent_power",
  "linky_status",
  "tic_mode",
];

const INDEX_NAMES = {
  bbrhcjb: "Blue off-peak",
  bbrhpjb: "Blue peak",
  bbrhcjw: "White off-peak",
  bbrhpjw: "White peak",
  bbrhcjr: "Red off-peak",
  bbrhpjr: "Red peak",
  base: "Base",
  hchc: "Off-peak",
  hchp: "Peak",
  ejphn: "EJP normal",
  ejphpm: "EJP mobile peak",
};

const DISCOVERY_TTL_MS = 60000;

const CARD_STYLES = `
  ha-card {
    padding: 16px;
    display: block;
  }
  .card-header {
    display: flex;
    justify-content: space-between;
    align-items: baseline;
    margin-bottom: 12px;
  }
  .card-title {
    font-size: 1.15rem;
    font-weight: 500;
    color: var(--primary-text-color);
  }
  .mode {
    font-size: 0.75rem;
    color: var(--secondary-text-color);
    text-transform: uppercase;
    letter-spacing: 0.05em;
  }
  .chips {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    margin-bottom: 16px;
  }
  .chip {
    flex: 1;
    min-width: 90px;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 8px 10px;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .chip.outline {
    border-width: 1px;
  }
  .chip.unknown {
    background: var(--secondary-background-color);
    color: var(--secondary-text-color);
    border-color: var(--divider-color);
  }
  .chip.period {
    background: var(--secondary-background-color);
    color: var(--primary-text-color);
    border-color: var(--divider-color);
  }
  .chip-label {
    font-size: 0.7rem;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    opacity: 0.8;
  }
  .chip-value {
    font-size: 1rem;
    font-weight: 500;
  }
  .power {
    margin-bottom: 16px;
  }
  .power-value {
    font-size: 2rem;
    font-weight: 400;
    color: var(--primary-text-color);
  }
  .power-value .unit {
    font-size: 1rem;
    color: var(--secondary-text-color);
  }
  .bar {
    height: 6px;
    border-radius: 3px;
    background: var(--secondary-background-color);
    overflow: hidden;
    margin: 6px 0 4px;
  }
  .bar-fill {
    height: 100%;
    border-radius: 3px;
    transition: width 0.5s ease;
  }
  .power-caption {
    font-size: 0.75rem;
    color: var(--secondary-text-color);
  }
  .summary {
    display: flex;
    gap: 16px;
    flex-wrap: wrap;
    margin-bottom: 8px;
  }
  .summary-item {
    flex: 1;
    min-width: 100px;
  }
  .summary-value {
    font-size: 1.3rem;
    color: var(--primary-text-color);
  }
  .summary-label {
    font-size: 0.75rem;
    color: var(--secondary-text-color);
  }
  .indexes {
    margin-top: 8px;
    border-top: 1px solid var(--divider-color);
    padding-top: 8px;
  }
  .index-row {
    display: flex;
    justify-content: space-between;
    font-size: 0.85rem;
    color: var(--primary-text-color);
    padding: 2px 0;
  }
  .index-value {
    color: var(--secondary-text-color);
    font-variant-numeric: tabular-nums;
  }
`;

class ZLinkyLiveCard extends HTMLElement {
  constructor() {
    super();
    // Shadow DOM keeps the card styles scoped to the card.
    this.attachShadow({ mode: "open" });
    this._entities = null;
    this._discoveredAt = 0;
    this._signature = null;
    this._frame = null;
  }

  setConfig(config) {
    if (!config.entity && !config.entities) {
      throw new Error("Define an anchor entity (any ZLinky Live entity)");
    }
    this._config = config;
    this._entities = null;
    this._signature = null;
    this._scheduleRender();
  }

  set hass(hass) {
    this._hass = hass;
    this._scheduleRender();
  }

  getCardSize() {
    return 4;
  }

  /** Coalesce bursts of state changes into one render per frame. */
  _scheduleRender() {
    if (!this._config || !this._hass) return;
    if (this._frame !== null) return;
    this._frame = requestAnimationFrame(() => {
      this._frame = null;
      this._render();
    });
  }

  /** Map of role -> entity_id for this device, via unique_id prefix. */
  _discover() {
    const hass = this._hass;
    const now = Date.now();
    const anchor = this._config.entity;
    // Cached, refreshed at most once a minute or when the anchor
    // disappeared (device removed, integration reloaded).
    if (
      this._entities !== null &&
      now - this._discoveredAt < DISCOVERY_TTL_MS &&
      (!anchor || hass.states[anchor])
    ) {
      return this._entities;
    }

    const result = {};
    const overrides = this._config.entities || {};
    const registry = hass.entities || {};

    // Unique_id prefix from the anchor (stable across entity renames).
    let uidPrefix = null;
    let anchorKey = null;
    if (anchor && registry[anchor] && registry[anchor].unique_id) {
      const uid = registry[anchor].unique_id;
      for (const key of KNOWN_KEYS) {
        if (uid.endsWith("_" + key)) {
          uidPrefix = uid.slice(0, uid.length - key.length);
          anchorKey = key;
          break;
        }
      }
      if (uidPrefix === null) {
        const i = uid.indexOf("_energy_");
        if (i >= 0) {
          uidPrefix = uid.slice(0, i + 1);
          anchorKey = uid.slice(i + 1);
        }
      }
    }

    // Object-id prefix from the anchor (fallback when the entity
    // registry is unavailable). Only covers entities whose default
    // object id ends with their key; index sensors need the registry.
    let oidPrefix = null;
    if (anchor) {
      const objectId = anchor.split(".")[1] || "";
      for (const key of KNOWN_KEYS) {
        if (objectId.endsWith("_" + key)) {
          oidPrefix = objectId.slice(0, objectId.length - key.length + 1);
          if (anchorKey === null) anchorKey = key;
          break;
        }
      }
    }

    const assign = (key, entityId) => {
      if (!key) return;
      // Known keys first: "energy_price" is a known key but also starts
      // with the "energy_" index namespace, so order matters here.
      if (KNOWN_KEYS.includes(key)) {
        result[key] = entityId;
        return;
      }
      if (key === "energy_total") {
        result.total = entityId;
        return;
      }
      if (key.startsWith("energy_")) {
        result["index_" + key.slice("energy_".length)] = entityId;
      }
    };

    if (uidPrefix !== null) {
      for (const [entityId, entry] of Object.entries(registry)) {
        const uid = entry.unique_id || "";
        if (uid.startsWith(uidPrefix))
          assign(uid.slice(uidPrefix.length), entityId);
      }
    }
    if (oidPrefix !== null) {
      for (const entityId of Object.keys(hass.states)) {
        const objectId = entityId.split(".")[1] || "";
        if (objectId.startsWith(oidPrefix))
          assign(objectId.slice(oidPrefix.length), entityId);
      }
    }

    for (const [role, entityId] of Object.entries(overrides)) {
      result[role] = entityId;
    }
    // Make sure the anchor itself is represented under its own role.
    if (anchor && anchorKey && !result[anchorKey]) {
      assign(anchorKey, anchor);
    }

    this._entities = result;
    this._discoveredAt = now;
    return result;
  }

  _state(entityId) {
    if (!entityId) return null;
    const state = this._hass.states[entityId];
    if (!state) return null;
    if (state.state === "unknown" || state.state === "unavailable")
      return null;
    return state;
  }

  _num(entityId) {
    const state = this._state(entityId);
    if (!state) return null;
    const value = parseFloat(state.state);
    return Number.isNaN(value) ? null : value;
  }

  _render() {
    if (!this._config || !this._hass) return;
    const entities = this._discover();
    const cfg = this._config;

    const today = this._state(entities.today_color);
    const tomorrow = this._state(entities.tomorrow_color);
    const period = this._state(entities.current_period);
    const power = this._num(entities.apparent_power);
    const total = this._num(entities.total);
    const price = this._num(entities.energy_price);
    const subscription = this._num(entities.subscription_price);
    const mode = this._state(entities.tic_mode);

    const indexes = [];
    for (const [role, entityId] of Object.entries(entities)) {
      if (!role.startsWith("index_")) continue;
      const value = this._num(entityId);
      if (value === null) continue;
      const key = role.slice(6);
      indexes.push({
        name: INDEX_NAMES[key] || key.toUpperCase(),
        value: value,
      });
    }
    indexes.sort((a, b) => a.name.localeCompare(b.name));

    // Skip the DOM rebuild entirely when nothing displayed changed.
    const signature = JSON.stringify([
      today && today.state,
      tomorrow && tomorrow.state,
      period && period.state,
      power,
      total,
      price,
      subscription,
      mode && mode.state,
      indexes.map((idx) => idx.value),
      Object.keys(entities).sort(),
      cfg.name,
      cfg.max_power,
    ]);
    if (signature === this._signature) return;
    this._signature = signature;

    const maxPower = cfg.max_power || 9000;
    const powerPct =
      power === null ? 0 : Math.min(100, Math.round((power / maxPower) * 100));
    const powerColor =
      powerPct >= 90 ? "#c62828" : powerPct >= 70 ? "#ef6c00" : "#2e7d32";

    const chip = (label, state, outline) => {
      if (!state) {
        return `<div class="chip unknown ${outline ? "outline" : ""}">
          <span class="chip-label">${label}</span>
          <span class="chip-value">Unknown</span>
        </div>`;
      }
      const style = COLOR_STYLE[state.state] || {
        bg: "var(--secondary-background-color)",
        fg: "var(--primary-text-color)",
        label: state.state,
      };
      return `<div class="chip ${outline ? "outline" : ""}"
        style="background:${outline ? "transparent" : style.bg};
               color:${style.fg};
               border-color:${style.bg}">
        <span class="chip-label">${label}</span>
        <span class="chip-value">${style.label}</span>
      </div>`;
    };

    const indexRows = indexes
      .map(
        (idx) => `<div class="index-row">
          <span>${idx.name}</span>
          <span class="index-value">${idx.value.toFixed(2)} kWh</span>
        </div>`
      )
      .join("");

    this.shadowRoot.innerHTML = `
      <style>${CARD_STYLES}</style>
      <ha-card>
        <div class="card-header">
          <span class="card-title">${cfg.name || "ZLinky Live"}</span>
          ${mode ? `<span class="mode">${mode.state}</span>` : ""}
        </div>
        <div class="card-content">
          <div class="chips">
            ${chip("Today", today, false)}
            ${chip("Tomorrow", tomorrow, true)}
            ${
              period
                ? `<div class="chip period"><span class="chip-label">Period</span>
                     <span class="chip-value">${period.state}</span></div>`
                : ""
            }
          </div>
          ${
            power !== null
              ? `<div class="power">
                  <div class="power-value">${Math.round(power)}
                    <span class="unit">VA</span>
                  </div>
                  <div class="bar"><div class="bar-fill"
                    style="width:${powerPct}%;background:${powerColor}">
                  </div></div>
                  <div class="power-caption">Live consumption</div>
                </div>`
              : ""
          }
          <div class="summary">
            ${
              total !== null
                ? `<div class="summary-item">
                    <div class="summary-value">${total.toFixed(2)}</div>
                    <div class="summary-label">Grid energy (kWh)</div>
                  </div>`
                : ""
            }
            ${
              price !== null
                ? `<div class="summary-item">
                    <div class="summary-value">${price.toFixed(4)}</div>
                    <div class="summary-label">Price (EUR/kWh)</div>
                  </div>`
                : ""
            }
            ${
              subscription !== null
                ? `<div class="summary-item">
                    <div class="summary-value">${subscription.toFixed(2)}</div>
                    <div class="summary-label">Subscription (EUR/year)</div>
                  </div>`
                : ""
            }
          </div>
          ${indexRows ? `<div class="indexes">${indexRows}</div>` : ""}
        </div>
      </ha-card>
    `;
  }
}

customElements.define("zlinky-live-card", ZLinkyLiveCard);

window.customCards = window.customCards || [];
window.customCards.push({
  type: "zlinky-live-card",
  name: "ZLinky Live",
  description: "Linky live consumption, Tempo colors, grid energy and prices",
  preview: true,
});
