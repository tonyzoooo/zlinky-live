/**
 * Functional smoke test for the ZLinky Live card, run with plain node:
 *   node tests/card_smoke.mjs
 * Stubs the browser globals the card needs, feeds it a fake hass object
 * and asserts discovery, rendering, rename tolerance and device
 * isolation. No DOM implementation required.
 */

import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const cardPath = join(here, "..", "custom_components", "zlinky_live", "www", "zlinky-live-card.js");

// --- Browser global stubs (must exist before the card module loads) ---
const rafQueue = [];
globalThis.requestAnimationFrame = (cb) => {
  rafQueue.push(cb);
  return rafQueue.length;
};
globalThis.window = {};
globalThis.customElements = {
  define: (name, cls) => {
    globalThis.__cardClass = cls;
  },
};
globalThis.HTMLElement = class {
  attachShadow() {
    this.shadowRoot = { innerHTML: "" };
    return this.shadowRoot;
  }
};

await import(cardPath);

const flush = async () => {
  while (rafQueue.length) {
    const cb = rafQueue.shift();
    cb();
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
};

// --- Fake hass with two devices; one entity renamed by the user ---
const IEEE = "00:11:22:33:44:55:66:77";
const registry = {};
const states = {};
const add = (entityId, uniqueId, state) => {
  registry[entityId] = { unique_id: uniqueId };
  states[entityId] = { state: String(state), attributes: {} };
};

add("sensor.zlinky_today_color", `${IEEE}_today_color`, "blue");
add("sensor.zlinky_tomorrow_color", `${IEEE}_tomorrow_color`, "unknown");
add("sensor.zlinky_current_period", `${IEEE}_current_period`, "HP");
// Renamed by the user: object id no longer matches the default name.
add("sensor.my_power_sensor", `${IEEE}_apparent_power`, "190");
add("sensor.zlinky_total", `${IEEE}_energy_total`, "28337.9");
add("sensor.zlinky_blue_off_peak", `${IEEE}_energy_bbrhcjb`, "12256.52");
add("sensor.zlinky_energy_price", `${IEEE}_energy_price`, "0.1654");
// A different device that must NOT leak into the card.
add("sensor.other_today_color", "aabbccddeeff0011_today_color", "red");
add("sensor.other_power", "aabbccddeeff0011_apparent_power", "9999");

const hass = { states, entities: registry };

let failures = 0;
const check = (label, condition) => {
  if (condition) {
    console.log(`ok - ${label}`);
  } else {
    failures += 1;
    console.error(`FAIL - ${label}`);
  }
};

const card = new globalThis.__cardClass();
card.setConfig({ entity: "sensor.zlinky_today_color", max_power: 9000 });
card.hass = hass;
await flush();

const html = card.shadowRoot.innerHTML;
check("renders something", html.length > 0);
check("shows today color Blue", html.includes(">Blue<"));
check("shows tomorrow as Unknown", html.includes(">Unknown<"));
check("shows period HP", html.includes(">HP<"));
check("shows live power 190 VA", html.includes("190"));
check("shows total 28337.90 kWh", html.includes("28337.90"));
check("shows price 0.1654", html.includes("0.1654"));
check("shows renamed power entity value", html.includes("190"));
check("shows blue off-peak index", html.includes("Blue off-peak"));
check("shows index value 12256.52", html.includes("12256.52"));
check("excludes the other device power", !html.includes("9999"));
check("excludes the other device color", !html.includes(">Red<"));

// Discovery is cached: a second identical hass changes nothing.
const firstHtml = html;
card.hass = hass;
await flush();
check("identical hass keeps identical output", card.shadowRoot.innerHTML === firstHtml);

// A changed value re-renders.
states["sensor.my_power_sensor"].state = "250";
card.hass = hass;
await flush();
check("power update re-renders", card.shadowRoot.innerHTML.includes("250"));

// Overrides win over discovery.
const card2 = new globalThis.__cardClass();
card2.setConfig({
  entity: "sensor.zlinky_today_color",
  entities: { apparent_power: "sensor.other_power" },
});
card2.hass = hass;
await flush();
check("entities override wins", card2.shadowRoot.innerHTML.includes("9999"));

// Missing anchor still renders via overrides only.
const card3 = new globalThis.__cardClass();
card3.setConfig({ entities: { today_color: "sensor.zlinky_today_color" } });
card3.hass = hass;
await flush();
check("overrides-only config renders", card3.shadowRoot.innerHTML.includes(">Blue<"));

if (failures > 0) {
  console.error(`${failures} check(s) failed`);
  process.exit(1);
}
console.log("all card smoke checks passed");
