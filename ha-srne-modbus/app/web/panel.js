"use strict";
const $ = (id) => document.getElementById(id);
const el = (tag, text, cls) => {
  const n = document.createElement(tag);
  if (text != null) n.textContent = text;
  if (cls) n.className = cls;
  return n;
};
const fmt = (v, unit = "") =>
  v == null ? "Necitit" : `${typeof v === "number" ? v.toLocaleString("ro-RO") : v}${unit ? " " + unit : ""}`;
let snapshot = { data: {}, menu: {}, writable: false },
  group = null,
  sending = false;
const rows = new Map();

async function send(command, value, question) {
  if (sending || !snapshot.writable || !window.confirm(question)) return;
  sending = true;
  $("notice").textContent = "Se trimite cererea…";
  try {
    const response = await fetch("api/command", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-SRNE-Panel": "1" },
      body: JSON.stringify({ command, value }),
    });
    const answer = await response.json();
    $("notice").textContent = answer.message;
    if (response.ok) {
      const card = [...rows.values()].find((r) => r.item.command === command);
      if (card && card.input) {
        card.input.value = "";
        card.button.disabled = true;
      }
    }
  } catch {
    $("notice").textContent =
      "Rezultat necunoscut: conexiune întreruptă. Verifică valoarea citită înainte de altă comandă.";
  } finally {
    sending = false;
  }
}

function showTab(name) {
  group = name;
  for (const b of $("tabs").children)
    b.setAttribute("aria-current", b.textContent === group ? "page" : "false");
  $("parameters").hidden = !(name in snapshot.menu);
  $("faults").hidden = name !== "Erori";
  $("energy").hidden = name !== "Energie";
  $("group").textContent = name;
  rows.clear();
  $("rows").replaceChildren();
  for (const item of snapshot.menu[name] || []) {
    const row = el("div", null, "row"),
      label = el("div"),
      current = el("span", "Necitit", "current");
    label.append(el("strong", item.name), current);
    row.append(label);
    const r = { item, current };
    if (item.command) {
      const controls = el("div", null, "row-controls"),
        button = el("button", "Aplică…");
      let input;
      if (item.options) {
        input = el("select");
        input.append(new Option("Alege o opțiune…", ""));
        for (const opt of item.options) input.append(new Option(opt, opt));
        // The LCD legend is browsable even in the default read-only mode.
        const legend = el("details"),
          list = el("ul");
        for (const opt of item.options) list.append(el("li", opt));
        legend.append(el("summary", "Vezi opțiunile LCD"), list);
        label.append(legend);
      } else {
        input = el("input");
        input.type = "number";
        input.min = item.step;
        input.step = item.step;
        input.max = item.ceiling;
        input.placeholder = "A";
      }
      const note = el("small", null, "note");
      input.setAttribute("aria-label", "Valoare nouă: " + item.name);
      controls.append(input, button, note);
      row.append(controls);
      Object.assign(r, { input, button, note });
      input.oninput = () => updateRow(r);
      button.onclick = () =>
        send(
          item.command,
          input.value,
          `Modifici ${item.name}?\nCitit: ${current.textContent}\nSolicitat: ${input.value} ${item.unit || ""}`,
        );
    } else if (item.number === "39") {
      const button = el("button", "Sincronizează ceasul…");
      button.onclick = () => send("sync_clock", "1", "Sincronizezi ceasul invertorului cu ora add-on-ului?");
      row.append(button);
      r.sync = button;
    } else row.append(el("small", "Doar afișare", "note"));
    rows.set(item.number, r);
    $("rows").append(row);
    updateRow(r);
  }
}

function updateRow(r) {
  const { item, current, input, button } = r,
    d = snapshot.data;
  const value = item.field ? d[item.field] : d.panel?.[item.number];
  const unknown = d.panel_unknown?.[item.number];
  current.textContent =
    value == null && unknown != null ? `Cod necunoscut: ${unknown}` : fmt(value, item.unit);
  if (r.sync) r.sync.disabled = !snapshot.writable || value == null;
  if (!input) return;
  const limitOff = item.ceiling != null && item.ceiling < item.step;
  input.disabled = !snapshot.writable || value == null || limitOff;
  button.disabled = input.disabled || !input.value || !input.checkValidity() || String(value) === input.value;
  r.note.textContent = limitOff
    ? "Plafon de scriere neactivat"
    : item.ceiling
      ? `Plafon local ${item.ceiling} A`
      : "";
}

function render() {
  const d = snapshot.data;
  $("access").textContent = !d.timestamp
    ? "Fără date seriale recente"
    : !snapshot.mqtt
      ? "MQTT deconectat · doar afișare"
      : d.panel_access;
  $("link").textContent = `USB-B · Modbus RTU${d.fw_app_version ? " · APP " + d.fw_app_version : ""}`;
  $("sample").textContent = d.timestamp
    ? `Telemetrie: ${d.timestamp.slice(0, 19).replace("T", " ")} · Praguri: ${(d.slow_read_at || "necitite").replace("T", " ")}`
    : "Aștept o citire nouă de la invertor.";
  const metrics = [
    ["Putere PV", "pv_power", "W"],
    ["Ieșire AC", "ac_active_power", "W"],
    ["Tensiune baterie", "battery_voltage", "V"],
    ["SOC baterie (estimat)", "battery_soc", "%"],
  ];
  $("metrics").replaceChildren(
    ...metrics.map(([label, key, unit]) => {
      const n = el("div", null, "metric");
      n.append(el("small", label), el("strong", fmt(d[key], unit)));
      return n;
    }),
  );
  if (group === null && Object.keys(snapshot.menu).length) {
    for (const name of [...Object.keys(snapshot.menu), "Erori", "Energie"]) {
      const b = el("button", name);
      b.onclick = () => showTab(name);
      $("tabs").append(b);
    }
    showTab(Object.keys(snapshot.menu)[0]);
  }
  for (const r of rows.values()) updateRow(r);
  $("active").textContent = d.active_faults_text ?? "Starea erorilor active nu a fost citită.";
  $("active").dataset.alarm = String(d.fault_active === true);
  const history = d.fault_history;
  $("history").replaceChildren(
    ...(history?.length
      ? history.map((r) => el("li", `${r.time || "Dată nevalidă"} — ${r.desc}`))
      : [el("li", history ? "Nicio înregistrare." : "Istoricul nu a fost citit integral.")]),
  );
  $("clear").disabled = !snapshot.writable || !history?.length;
  const counters = [
    ["Energie PV totală", "pv_energy_total_kwh", "kWh"],
    ["Energie totală la consumatori", "load_energy_total_kwh", "kWh"],
    ["Încărcare totală baterie", "battery_charge_total_ah", "Ah"],
    ["Descărcare totală baterie", "battery_discharge_total_ah", "Ah"],
    ["Energie încărcată (estimată)", "battery_charge_total_kwh", "kWh"],
    ["Energie descărcată (estimată)", "battery_discharge_total_kwh", "kWh"],
    ["Tensiune de referință fixă (estimată)", "battery_v_ref_v", "V"],
    ["Factor de putere (calculat P/S)", "power_factor", ""],
  ];
  $("counters").replaceChildren(
    ...counters.flatMap(([label, key, unit]) => [el("dt", label), el("dd", fmt(d[key], unit))]),
  );
  if (snapshot.result && $("result").textContent !== snapshot.result) {
    $("result").textContent = snapshot.result;
    $("notice").textContent = "";
  }
}
$("clear").onclick = () =>
  send(
    "clear_faults",
    "1",
    "Ștergi definitiv istoricul erorilor din invertor? Alarmele active și contoarele de energie nu se șterg.",
  );
async function refresh() {
  try {
    const res = await fetch("api/panel", { cache: "no-store", signal: AbortSignal.timeout(7000) });
    if (!res.ok) throw Error();
    snapshot = await res.json();
  } catch {
    snapshot = { ...snapshot, data: {}, writable: false, mqtt: false };
  }
  render();
  setTimeout(refresh, 2500);
}
refresh();
