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

// The lease lives only in this tab's memory, never in a URL or browser storage.
let lease = null;
const editHeader = () => (lease ? { "X-SRNE-Edit": lease } : {});
async function post(path, obj) {
  let response, answer;
  try {
    response = await fetch("api/" + path, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-SRNE-Panel": "1", ...editHeader() },
      body: JSON.stringify(obj),
      signal: AbortSignal.timeout(8000),
    });
    answer = await response.json();
  } catch {
    throw new Error(
      path === "command" || path === "import-row"
        ? "Rezultat necunoscut: conexiune întreruptă. Verifică valoarea citită înainte de altă comandă."
        : "Nu am primit răspuns de la panou. Verifică legătura prin Home Assistant.",
    );
  }
  if (!response.ok) throw new Error(answer.message);
  return answer;
}

async function send(command, value, question) {
  if (sending || !snapshot.writable || !window.confirm(question)) return;
  sending = true;
  $("notice").textContent = "Se trimite cererea…";
  try {
    const answer = await post("command", { command, value });
    $("notice").textContent = answer.message;
    if (command === "clear_faults") await getState(); // show verification in progress at the button, too
    const card = [...rows.values()].find((r) => r.item.command === command);
    if (card && card.input) {
      card.input.value = "";
      card.button.disabled = true;
    }
  } catch (e) {
    $("notice").textContent = e.message;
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
  $("transfer").hidden = name !== "Setări CSV";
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

function duration(seconds) {
  if (seconds == null) return "durată necunoscută";
  if (seconds < 60) return `${seconds} s`;
  const minutes = Math.floor(seconds / 60);
  return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`;
}

function render() {
  const d = snapshot.data;
  $("access").textContent = !d.timestamp
    ? "Fără date seriale recente"
    : !snapshot.mqtt
      ? "MQTT deconectat"
      : snapshot.writable
        ? `Panou R/W · ${Math.ceil(snapshot.edit_seconds / 60)} min`
        : snapshot.mode_on
          ? "R/W activ în altă sesiune · fila este în R"
          : "Panou R · doar citire";
  $("edit-mode").disabled = !snapshot.can_unlock;
  $("edit-mode").setAttribute("aria-pressed", String(snapshot.writable));
  $("edit-mode").textContent = snapshot.writable
    ? "Revino la R"
    : snapshot.mode_on
      ? "Preia editarea R/W…"
      : "Activează R/W…";
  $("lock-mode").hidden = !snapshot.mode_on || snapshot.writable;
  $("mode-help").textContent = snapshot.write_lock
    ? "Doar FC03: blocarea strictă este activă în Configurare."
    : !snapshot.can_unlock
      ? "Editarea necesită profil identificat, USB și MQTT conectate."
      : snapshot.read_only
        ? "R/W se activează aici, pentru 5 min. Comenzile prin MQTT sunt blocate."
        : "R/W se activează aici sau din HA. Cât este activ, sunt permise și comenzile MQTT autorizate.";
  $("backup").dataset.state =
    d.backup_missing === true ? "absent" : d.backup_missing === false ? "present" : "unknown";
  $("backup-status").textContent = d.backup_status || "Disponibilitate necunoscută · fără citire recentă";
  $("backup-readings").textContent = `Intrare: ${fmt(d.grid_voltage, "V")} · ${fmt(d.grid_frequency, "Hz")}`;
  $("backup-duration").textContent =
    d.backup_missing === true
      ? `Fără rezervă de ${duration(d.backup_outage_s)} · observat din ${d.backup_outage_since?.slice(0, 19).replace("T", " ") || "—"}`
      : d.backup_missing === false
        ? "Prezența nu înseamnă consum din rețea."
        : "Durată necunoscută";
  const bms = d.bms_loop_status || (d.bms_menu_info ? `BMS (${d.bms_menu_info})` : "");
  $("bms-status").textContent = bms;
  $("bms-status").hidden = !bms;
  $("bms-status").dataset.state = d.bms_link || "unknown";
  $("link").textContent =
    `USB-B · Modbus RTU${d.fw_app_version ? " · APP " + d.fw_app_version : ""}${d.fw_boot_version ? " · BootApp " + d.fw_boot_version : ""}`;
  $("sample").textContent = d.timestamp
    ? `Telemetrie: ${d.timestamp.slice(0, 19).replace("T", " ")} · Praguri: ${(d.slow_read_at || "necitite").replace("T", " ")}`
    : "Aștept o citire nouă de la invertor.";
  const metrics = [
    ["Putere PV", "pv_power", "W"],
    ["Ieșire AC", "ac_active_power", "W"],
    [d.battery_voltage_label || "Tensiune baterie", "battery_voltage", "V"],
    [d.battery_soc_label || "SOC baterie", "battery_soc", "%"],
    ["Import AC-in de la vecin (estimat)", "neighbor_import_total_kwh", "kWh"],
  ];
  $("metrics").replaceChildren(
    ...metrics.map(([label, key, unit]) => {
      const n = el("div", null, "metric");
      n.append(el("small", label), el("strong", fmt(d[key], unit)));
      return n;
    }),
  );
  if (group === null && Object.keys(snapshot.menu).length) {
    for (const name of [...Object.keys(snapshot.menu), "Erori", "Energie", "Setări CSV"]) {
      const b = el("button", name);
      b.onclick = () => showTab(name);
      $("tabs").append(b);
    }
    showTab(Object.keys(snapshot.menu)[0]);
  }
  for (const r of rows.values()) updateRow(r);
  // Only *current* LCD codes belong in the overview. Don't re-announce the
  // same alert to screen readers every time this tab polls the HTTP endpoint.
  const alerts = d.fault_active === true ? d.active_faults_lcd || [] : [];
  const warning = $("live-faults");
  if (warning.dataset.codes !== JSON.stringify(alerts)) {
    $("live-fault-list").replaceChildren(...alerts.map((text) => el("li", text)));
    warning.hidden = !alerts.length;
    warning.dataset.codes = JSON.stringify(alerts);
  }
  $("active").textContent = d.active_faults_text ?? "Starea erorilor active nu a fost citită.";
  $("active").dataset.alarm = String(d.fault_active === true);
  const history = d.fault_history;
  $("history-summary").textContent = !history
    ? ""
    : d.fault_count == null
      ? `Citire incompletă: ${d.fault_history_slots}/${d.fault_history_capacity} poziții lizibile.`
      : `Înregistrări: ${d.fault_count} · ${d.fault_history_slots} poziții verificate.`;
  $("history").replaceChildren(
    ...(history?.length
      ? history.map((r) => el("li", `${r.time || "Dată nevalidă"} — ${r.desc}`))
      : [el("li", d.fault_count === 0 ? "Nicio înregistrare." : "Istoricul nu a fost citit integral.")]),
  );
  $("clear").textContent = snapshot.clearing_history ? "Verific istoricul…" : "Șterge doar istoricul…";
  $("clear").disabled = !snapshot.writable || snapshot.clearing_history || !(d.fault_count > 0);
  $("neighbor-index").textContent = fmt(d.neighbor_import_total_kwh, "kWh") + " · estimat";
  $("meter-info").textContent =
    (d.neighbor_meter_status || "În așteptarea contoarelor AC-in.") +
    (d.neighbor_meter_since ? ` · de la ${d.neighbor_meter_since.slice(0, 19).replace("T", " ")}` : "");
  $("csv-export").disabled = !(d.serial_number && d.fw_boot_version);
  for (const b of $("csv-plan").querySelectorAll("button"))
    b.disabled = !snapshot.writable || b.dataset.sent === "true";
  $("conversion-help").textContent =
    snapshot.energy_voltage_mode === "fixed"
      ? "Mod fix: numai creșterile noi în Ah se convertesc la Vref."
      : "Mod pe interval: pentru noii Ah folosim media Vbat observată (maximum 5 min) sau Vref dacă lipsesc citiri. Indexul acumulat nu se recalculează.";
  const counters = [
    ["Consumatori din AC-in de la pornirea contorului", "neighbor_load_kwh", "kWh"],
    ["Încărcare din AC-in de la pornirea contorului", "neighbor_charge_ah", "Ah"],
    ["Încărcare din AC-in (estimată)", "neighbor_charge_kwh", "kWh"],
    ["Conversie la ultimul increment de încărcare AC-in", "neighbor_conversion", ""],
    ["Tensiune folosită la conversia AC-in", "neighbor_conversion_v", "V"],
    ["Vref de rezervă a contorului AC-in", "neighbor_meter_vref_v", "V"],
    ["Consumatori din AC-in astăzi", "grid_load_today_kwh", "kWh"],
    ["Încărcare din AC-in astăzi", "grid_charge_today_ah", "Ah"],
    ["Energie PV totală", "pv_energy_total_kwh", "kWh"],
    ["Energie totală la consumatori", "load_energy_total_kwh", "kWh"],
    ["Încărcare totală baterie", "battery_charge_total_ah", "Ah"],
    ["Descărcare totală baterie", "battery_discharge_total_ah", "Ah"],
    ["Energie încărcată (estimată)", "battery_charge_total_kwh", "kWh"],
    ["Energie descărcată (estimată)", "battery_discharge_total_kwh", "kWh"],
    ["Ultima conversie pentru încărcarea bateriei", "battery_charge_conversion", ""],
    ["Tensiune folosită la încărcarea bateriei", "battery_charge_conversion_v", "V"],
    ["Ultima conversie pentru descărcarea bateriei", "battery_discharge_conversion", ""],
    ["Tensiune folosită la descărcarea bateriei", "battery_discharge_conversion_v", "V"],
    ["Vref fixă de rezervă (estimată)", "battery_v_ref_v", "V"],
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
async function setMode(write) {
  if (
    write &&
    !window.confirm(
      "Activezi R/W pentru 5 minute? Modificarea unui meniu din panou cere o confirmare separată." +
        (snapshot.read_only
          ? " MQTT rămâne doar pentru citire."
          : " Și automatizările MQTT autorizate vor putea scrie în această fereastră."),
    )
  )
    return;
  try {
    const answer = await post("edit", { write });
    lease = answer.token || null;
    $("notice").textContent = answer.message;
    await getState();
  } catch (e) {
    $("notice").textContent = e.message;
  }
}
$("edit-mode").onclick = () => setMode(!snapshot.writable);
$("lock-mode").onclick = () => setMode(false);

$("csv-export").onclick = async () => {
  try {
    const r = await fetch("api/settings.csv", { cache: "no-store" });
    if (!r.ok) throw new Error((await r.json()).message);
    const a = el("a"),
      url = URL.createObjectURL(await r.blob());
    a.href = url;
    a.download = `srne-lcd-${new Date().toISOString().slice(0, 10)}.csv`;
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    $("csv-state").textContent = "Fișier CSV pregătit pentru descărcare.";
  } catch (e) {
    $("csv-state").textContent = e.message;
  }
};

function renderPlan(plan) {
  const table = el("table"),
    head = el("tr");
  for (const h of ["Meniu", "Citit", "Din CSV", "Validare / aplicare"]) head.append(el("th", h));
  table.append(head);
  for (const r of plan.rows) {
    const tr = el("tr"),
      action = el("td", r.status);
    tr.append(
      el("td", `${r.number} · ${r.name}`),
      el("td", r.current || "—"),
      el("td", r.desired || "—"),
      action,
    );
    if (r.ready) {
      const b = el("button", `Aplică _${r.number}…`);
      b.disabled = !snapshot.writable;
      action.replaceChildren(b);
      b.onclick = async () => {
        if (
          sending ||
          !snapshot.writable ||
          !window.confirm(`Aplici din CSV: ${r.name}_${r.number}?\n${r.current} → ${r.desired}`)
        )
          return;
        sending = true;
        b.disabled = true;
        try {
          const answer = await post("import-row", { preview: plan.preview, number: r.number });
          b.dataset.sent = "true";
          b.textContent = "Trimis";
          $("csv-state").textContent = $("notice").textContent = answer.message;
        } catch (e) {
          $("csv-state").textContent = e.message;
        } finally {
          sending = false;
          b.disabled = !snapshot.writable || b.dataset.sent === "true";
        }
      };
    }
    table.append(tr);
  }
  $("csv-plan").replaceChildren(table);
}
$("csv-file").onchange = async (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  $("csv-plan").replaceChildren();
  if (!file) return;
  try {
    if (file.size > 48 * 1024) throw new Error("Fișier prea mare (maximum 48 KiB).");
    let text;
    try {
      text = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer());
    } catch {
      throw new Error("Fișierul trebuie salvat ca CSV UTF-8.");
    }
    const plan = await post("import-preview", { csv: text });
    $("csv-state").textContent =
      `Export din ${plan.exported} · Modificări aplicabile: ${plan.rows.filter((r) => r.ready).length}. Nu s-a scris nimic.`;
    renderPlan(plan);
  } catch (error) {
    $("csv-state").textContent = error.message;
  }
};

async function getState() {
  const token = lease;
  try {
    const res = await fetch("api/panel", {
      headers: editHeader(),
      cache: "no-store",
      signal: AbortSignal.timeout(7000),
    });
    if (!res.ok) throw Error();
    const fresh = await res.json();
    if (token !== lease) return;
    snapshot = fresh;
  } catch {
    if (token !== lease) return;
    snapshot = { ...snapshot, data: {}, writable: false, can_unlock: false, mode_on: false, mqtt: false };
  }
  render();
}
async function refresh() {
  await getState();
  setTimeout(refresh, 2500);
}
refresh();
