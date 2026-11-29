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
const hexWords = (words) => words?.map((w) => w.toString(16).toUpperCase().padStart(4, "0")).join(" / ");
let snapshot = { data: {}, menu: {}, writable: false },
  group = null,
  menuSignature = "",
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
  if (name === "Energie") renderWeek();
  rows.clear();
  $("rows").replaceChildren();
  for (const item of snapshot.menu[name] || []) {
    const row = el("div", null, "row"),
      label = el("div"),
      current = el("span", "Necitit", "current");
    label.append(el("strong", item.name), current);
    row.append(label);
    const r = { item, current };
    if (["32", "33"].includes(item.number)) {
      r.diagnostic = el("details");
      r.trace = el("p");
      r.diagnostic.append(el("summary", "Detalii citire FC03"), r.trace);
      label.append(r.diagnostic);
    }
    if (item.lcd_legend || item.options) {
      const legend = el("details");
      if (item.lcd_legend) {
        legend.append(el("summary", "Opțiuni raportate pe LCD"), el("p", item.lcd_legend));
      } else {
        const list = el("ul");
        for (const opt of item.options) list.append(el("li", opt));
        legend.append(el("summary", "Vezi opțiunile LCD"), list);
      }
      label.append(legend);
    }
    if (item.number === "07") {
      r.pollTime = el("small", null, "note");
      label.append(r.pollTime);
    }
    if (item.command) {
      const controls = el("div", null, "row-controls"),
        button = el("button", "Aplică…");
      let input;
      if (item.options) {
        input = el("select");
        input.append(new Option("Alege o opțiune…", ""));
        for (const opt of item.options) {
          const option = new Option(opt, opt);
          option.disabled = item.disabled_options?.includes(opt) || false;
          input.append(option);
        }
      } else {
        input = el("input");
        if (item.step < 1) {
          // Native number inputs discard commas in some browser locales.
          input.type = "text";
          input.inputMode = "decimal";
          input.maxLength = 16;
        } else input.type = "number";
        input.min = item.min;
        input.step = item.step;
        input.max = item.max;
        input.placeholder = item.unit || "Cod";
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
          `Modifici ${item.name}?\n${current.textContent} → ${input.value} ${item.unit || ""}` +
            (item.number === "08"
              ? "\nSchimbarea profilului poate modifica pragurile acumulatorului."
              : item.number === "33"
                ? "\nSchimbarea poate întrerupe comunicația BMS."
                : ""),
        );
    } else if (item.number === "39") {
      r.clockInfo = el("small", null, "note");
      label.append(r.clockInfo);
      const button = el("button", "Sincronizează ceasul…");
      button.onclick = () =>
        send(
          "sync_clock",
          "1",
          `Înlocuiești ora RTC ${snapshot.data.rtc_datetime} (baza aleasă: ${snapshot.data.rtc_year_base}) cu ora add-on-ului?`,
        );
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
  if (r.pollTime) {
    // timestamp is the start of this poll. It may still PRECEDE the receipt
    // while the post-command poll is in flight; never infer a rollback here.
    r.pollTime.textContent =
      value != null && d.timestamp
        ? `Limita E20A · sondaj ${d.timestamp.slice(0, 19).replace("T", " ")}. Curent baterie măsurat separat (0102): ${fmt(d.battery_current, "A")}.`
        : "";
  }
  if (r.diagnostic) {
    const read = d.bms_reads?.[item.number];
    r.trace.textContent = read?.trace || "";
    if (item.number === "32" && read?.raw === 0x7fff)
      r.trace.textContent += " · iPower afișează «Disable» pentru acest cuvânt; nu confirmă SLA sau 485.";
    r.diagnostic.hidden = !read;
    if (value == null)
      current.textContent =
        read?.problem ||
        (!d.timestamp
          ? "Aștept date USB recente"
          : !d.profile_eligible
            ? "Profil neidentificat sau nesuportat"
            : "În așteptarea citirii");
  }
  if (item.number === "32" && value != null) current.textContent = `E215 · ${value}`;
  if (item.number === "33" && Number.isInteger(value))
    current.textContent = `Cod ${String(value).padStart(2, "0")}${d.bms_protocol_name && !d.bms_protocol_name.startsWith("protocol ") ? " · " + d.bms_protocol_name : ""}`;
  if (r.sync) {
    const raw = hexWords(d.rtc_words);
    r.sync.disabled = !snapshot.writable || !d.rtc_datetime;
    if (!d.rtc_datetime && d.rtc_raw_time) current.textContent = d.rtc_raw_time;
    if (raw && !d.rtc_raw_time) current.textContent = "Dată RTC nevalidă";
    let note = d.rtc_year_base ? `Bază aleasă: ${d.rtc_year_base} + YY.` : "An calendaristic neconfirmat.";
    if (d.rtc_raw_time && !d.rtc_year_base) {
      const yy = d.rtc_words[0] >> 8;
      note += ` Compară cu anul de pe LCD 39: ${2002 + yy} cu baza 2002 sau ${2000 + yy} cu baza 2000 (iPower). Nu sincroniza pentru probă.`;
    }
    r.clockInfo.textContent = raw ? `020C–020E: ${raw} · ${note}` : "";
  }
  if (!input) return;
  const reason =
    item.blocked ||
    (value == null || (item.options && !item.options.includes(value))
      ? "Valoare necitită sau necunoscută"
      : "");
  input.disabled = !snapshot.writable || Boolean(reason);
  let target = item.options ? input.value : input.valueAsNumber;
  if (input.inputMode === "decimal") {
    // These HF voltages have one significant decimal place. Compare integer
    // tenths; never round e.g. 26.81 to a writable threshold. Python checks again.
    const match = /^(\d{1,3})(?:[.,](\d)0{0,11})?$/.exec(input.value);
    const tenths = match ? 10 * Number(match[1]) + Number(match[2] || 0) : NaN;
    target = tenths / 10;
    const valid =
      target >= item.min && target <= item.max && (tenths - 10 * item.min) % (10 * item.step) === 0;
    input.setCustomValidity(valid ? "" : "Valoare în afara intervalului sau a pasului permis.");
  }
  const same = value === target;
  const unusable = item.options && input.selectedOptions[0]?.disabled;
  button.disabled = input.disabled || !input.value || !input.checkValidity() || same || unusable;
  r.note.textContent =
    reason ||
    (snapshot.writable && !item.options
      ? `${fmt(Number(input.min))}–${fmt(Number(input.max), item.unit)} · pas ${fmt(item.step)}${input.inputMode === "decimal" ? " · punct sau virgulă" : ""}`
      : "");
}

function renderWeek() {
  const series = $("week-series").selectedOptions[0];
  const { unit, today } = series.dataset;
  const days = Array.from({ length: 8 }, (_, i) => {
    const ago = 7 - i;
    const label = ago === 0 ? "Azi" : ago === 1 ? "Ieri" : `Acum ${ago} zile`;
    const key =
      ago === 0 ? today : `${series.value}_${ago === 1 ? "yesterday" : `${ago}d_ago`}_${unit.toLowerCase()}`;
    return [label, snapshot.data[key]];
  });
  const max = Math.max(1, ...days.map(([, value]) => value ?? 0));
  $("week-values").replaceChildren(
    ...days.map(([label, value]) => {
      const row = el("li");
      const bar = el("meter");
      bar.max = max;
      bar.value = value ?? 0;
      bar.hidden = value == null;
      bar.setAttribute("aria-hidden", "true");
      row.append(el("span", label), bar, el("strong", fmt(value, unit)));
      return row;
    }),
  );
}
$("week-series").onchange = renderWeek;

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
        ? "MQTT: doar citire."
        : "MQTT: comenzi permise numai în R/W.";
  $("backup").dataset.state =
    d.backup_missing === true ? "absent" : d.backup_missing === false ? "present" : "unknown";
  $("backup-readings").textContent =
    `${fmt(d.grid_voltage ?? "—", "V")} / ${fmt(d.grid_frequency ?? "—", "Hz")}`;
  const backupNote =
    d.backup_missing === true
      ? `Indisponibilă · ${duration(d.backup_outage_s)}`
      : d.backup_missing == null && d.timestamp
        ? "Stare în verificare"
        : "";
  $("backup-duration").textContent = backupNote;
  $("backup-duration").hidden = !backupNote;
  $("backup").title = d.backup_status || "";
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
    ["Sarcină AC", "ac_active_power", "W"],
    [d.battery_voltage_label || "Tensiune acumulator", "battery_voltage", "V"],
    [d.battery_soc_label || "SOC acumulator", "battery_soc", "%"],
    ["Import energie AC", "neighbor_import_total_kwh", "kWh"],
  ];
  $("metrics").replaceChildren(
    ...metrics.map(([label, key, unit]) => {
      const n = el("div", null, "metric");
      n.append(el("small", label), el("strong", fmt(d[key], unit)));
      if (key === "ac_active_power") n.append(el("small", d.ac_load_source || "Sursă nedeterminată"));
      return n;
    }),
  );
  const signature = JSON.stringify(snapshot.menu);
  if (Object.keys(snapshot.menu).length && signature !== menuSignature) {
    menuSignature = signature;
    const tabs = [...Object.keys(snapshot.menu), "Erori", "Energie", "Setări CSV"];
    $("tabs").replaceChildren();
    for (const name of tabs) {
      const b = el("button", name);
      b.onclick = () => showTab(name);
      $("tabs").append(b);
    }
    showTab(tabs.includes(group) ? group : tabs[0]);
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
  if (history?.length)
    $("history-summary").textContent += d.rtc_year_base
      ? ` Date RTC cu baza aleasă: ${d.rtc_year_base} + YY.`
      : " An calendaristic neconfirmat. YY este octetul citit din fiecare înregistrare, nu anul de pe PC.";
  if (d.fault_clear_held)
    $("history-summary").textContent +=
      " Invertorul a dat ACK, dar a păstrat aceleași înregistrări. Poți reciti lista; ștergerea nu se repetă cât timp este neschimbată.";
  $("history").replaceChildren(
    ...(history?.length
      ? history.map((r) =>
          el("li", `${r.time || r.time_raw || `Dată RTC nevalidă (${hexWords(r.rtc_words)})`} — ${r.desc}`),
        )
      : [el("li", d.fault_count === 0 ? "Nicio înregistrare." : "Istoricul nu a fost citit integral.")]),
  );
  $("clear").textContent = snapshot.clearing_history ? "Verific istoricul…" : "Șterge doar istoricul…";
  $("clear").disabled =
    !snapshot.writable || snapshot.clearing_history || d.fault_clear_held || !(d.fault_count > 0);
  $("history-read").disabled = !snapshot.can_read_history;
  $("import-index").textContent = fmt(d.neighbor_import_total_kwh, "kWh") + " · estimat";
  $("meter-info").textContent =
    (d.neighbor_meter_status || "În așteptarea contoarelor AC-in.") +
    (d.neighbor_meter_since ? ` · de la ${d.neighbor_meter_since.slice(0, 19).replace("T", " ")}` : "");
  $("csv-export").disabled = !(d.serial_number && d.fw_boot_version);
  for (const b of $("csv-plan").querySelectorAll("button"))
    b.disabled = !snapshot.writable || b.dataset.sent === "true";
  $("conversion-help").textContent =
    snapshot.energy_voltage_mode === "fixed"
      ? "Conversie la Vref fixă."
      : "Conversie la tensiunea medie; Vref dacă lipsesc citiri.";
  const values = (id, list) =>
    $(id).replaceChildren(
      ...list.flatMap(([label, key, unit]) => [el("dt", label), el("dd", fmt(d[key], unit))]),
    );
  if (group === "Energie") renderWeek();
  values("counters", [
    ["Sarcină alimentată din rețea", "neighbor_load_kwh", "kWh"],
    ["Încărcare din rețea (estimată)", "neighbor_charge_kwh", "kWh"],
    ["Producție PV totală", "pv_energy_total_kwh", "kWh"],
    ["Energie totală la ieșire", "load_energy_total_kwh", "kWh"],
    ["Încărcare acumulator", "battery_charge_total_ah", "Ah"],
    ["Descărcare acumulator", "battery_discharge_total_ah", "Ah"],
    ["Energie încărcată (estimată)", "battery_charge_total_kwh", "kWh"],
    ["Energie descărcată (estimată)", "battery_discharge_total_kwh", "kWh"],
    ["Timp total pe invertor", "inv_work_total_h", "h"],
    ["Timp total pe rețea", "grid_work_total_h", "h"],
  ]);
  values("conversion-values", [
    ["Încărcare din rețea", "neighbor_charge_ah", "Ah"],
    ["Conversie AC", "neighbor_conversion", ""],
    ["Tensiune de conversie AC", "neighbor_conversion_v", "V"],
    ["Vref contor AC", "neighbor_meter_vref_v", "V"],
    ["Sarcină din rețea astăzi", "grid_load_today_kwh", "kWh"],
    ["Încărcare din rețea astăzi", "grid_charge_today_ah", "Ah"],
    ["Conversie la încărcare", "battery_charge_conversion", ""],
    ["Tensiune la conversie", "battery_charge_conversion_v", "V"],
    ["Conversie la descărcare", "battery_discharge_conversion", ""],
    ["Tensiune la conversie", "battery_discharge_conversion_v", "V"],
    ["Vref acumulator", "battery_v_ref_v", "V"],
    ["Factor de putere la ieșire", "power_factor", ""],
  ]);
  const receipt = snapshot.setting_result;
  $("receipt").hidden = !receipt;
  if (receipt)
    $("receipt-words").textContent =
      `${receipt.register} · cuvinte brute: înainte ${receipt.before_raw ?? "—"} / cerut ${receipt.requested_raw ?? "—"} / recitit ${receipt.readback_raw ?? "—"}.`;
  if (snapshot.result && $("result").textContent !== snapshot.result) {
    $("result").textContent = snapshot.result;
    $("notice").textContent = "";
  }
}
$("history-read").onclick = async () => {
  $("history-read").disabled = true;
  try {
    $("notice").textContent = (await post("history-read", {})).message;
  } catch (e) {
    $("notice").textContent = e.message;
  }
  await getState();
};
$("clear").onclick = () =>
  send(
    "clear_faults",
    "1",
    "Soliciți ștergerea definitivă a istoricului? Verificăm efectul prin recitire; un ACK nu confirmă ștergerea. Alarmele active și contoarele nu se șterg.",
  );
async function setMode(write) {
  if (
    write &&
    !window.confirm(
      "Activezi editarea LCD pentru 5 minute? Confirmi separat fiecare schimbare din panou." +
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
    tr.append(el("td", r.name), el("td", r.current || "—"), el("td", r.desired || "—"), action);
    if (r.ready) {
      const b = el("button", `Aplică ${r.number}…`);
      b.disabled = !snapshot.writable;
      action.replaceChildren(b);
      b.onclick = async () => {
        if (
          sending ||
          !snapshot.writable ||
          !window.confirm(`Aplici din CSV: ${r.name}?\n${r.current} → ${r.desired}`)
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
    snapshot = {
      ...snapshot,
      data: {},
      writable: false,
      can_unlock: false,
      can_read_history: false,
      mode_on: false,
      mqtt: false,
    };
  }
  render();
}
async function refresh() {
  await getState();
  setTimeout(refresh, 2500);
}
refresh();
