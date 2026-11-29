"""24 V HF front panel: compare requests with independent wire words, not their own encoder."""
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ha-srne-modbus" / "app"))
import inverter_mqtt as app
import settings_csv as csv_io
from lcd_parameters import LCD_BY_NUMBER
from panel import CURRENT_LIMITS, LIMIT_BY_COMMAND, catalog

PROFILE = dict(serial_number="SIMULATED", model_code=21, fw_app_version=6.64, fw_boot_version=2.01)
PACK = dict(bat_nominal_volt_v=24, bat_type_code=9, bms_link="configured")


class RegisterImage:
    def __init__(self, words):
        self.words = {0xE003: 24, 0xE004: 9, 0xE215: 1, 0xE21B: 7, **words}
        self.frames = []

    def read_registers(self, addr, count):
        self.frames.append((3, addr, count))
        return [self.words.get(addr + offset, 0xFFFF) for offset in range(count)]

    def write_register(self, addr, word):
        self.frames.append((6, addr, word))
        self.words[addr] = word
        return True


class ManualLCDTests(unittest.TestCase):
    def test_field_07_immediate_receipt_is_not_a_persistent_limit_or_the_lcd_reading(self):
        setting = LIMIT_BY_COMMAND["total_charge_limit"]
        mb = RegisterImage({0xE20A: 380})
        first = app.change_setting(mb, setting, 800, lambda: True)
        self.assertEqual((first.status, first.before, first.after, first.ack), ("applied", 380, 800, True))
        self.assertIn("80 A la recitirea imediată", first.message)

        # The physical LCD separately showed 35 A. Do not change the scale,
        # synthesize that value, or reassert 80 A after a normal FC03 poll.
        mb.words[0xE20A] = 380
        self.assertEqual(app.read_panel(mb)["max_chg_current_a"], 38)
        self.assertEqual([f for f in mb.frames if f[0] != 3], [(6, 0xE20A, 800)])
        mb.write_register = Mock(return_value=True)  # second operator request: ACK without a change
        second = app.change_setting(mb, setting, 800, lambda: True)
        self.assertEqual((second.status, second.before, second.after, second.ack), ("unchanged", 380, 380, True))
        self.assertIn("cerut: 80 A; recitit: 38 A", second.message)
        mb.write_register.assert_called_once_with(0xE20A, 800)

    def test_observed_lcd_legend_is_not_a_modbus_value_or_a_write_target(self):
        mb = RegisterImage({0xE215: 0x7FFF, 0xE21B: 7})
        sample = PROFILE | app.read_bms_state(mb, app.BLOCKS, [0] * 4)
        self.assertEqual(mb.frames, [(3, 0xE214, 2), (3, 0xE215, 1), (3, 0xE21B, 1)])
        self.assertEqual((sample["bms_link"], sample["bms_protocol_name"]), ("unknown", "SRNE/WOW"))
        with patch.object(app.mqtt, "Client"):
            bridge = app.MqttBridge(app.DEFAULTS)
        bridge.client.is_connected.return_value = True
        bridge.publish(sample, PROFILE)
        token = bridge.set_access(True)["token"]
        self.addCleanup(bridge.set_access, False)
        rows = {r["number"]: r for group in bridge.snapshot(token)["menu"].values() for r in group}
        self.assertIn("SLA / 485", rows["32"]["lcd_legend"])
        self.assertNotIn("options", rows["32"])
        self.assertNotIn("command", rows["32"])
        with self.assertRaises(ValueError):
            bridge.submit_panel("lcd_32", "RS485 (485)", token)
        self.assertIsNone(bridge.wait_command(0))
        self.assertIn("Transcriere aproximativă", rows["33"]["lcd_legend"])
        with self.assertRaises(ValueError):
            bridge.submit_panel("lcd_33", "d19", token)
        bus = csv_io.fields("32", sample, app.DEFAULTS)
        self.assertEqual(bus[2:4], ["", "Valoare indisponibilă (0x7FFF)"])
        self.assertIn("SLA / 485", bus[4])
        self.assertNotIn("CAN", bus[4])
        self.assertEqual(csv_io.fields("33", sample, app.DEFAULTS)[2:4], ["7", "Cod 07 · SRNE/WOW"])
        # A valid E215 (including zero) on another unit remains diagnostic;
        # neither its family word nor a transcribed token authorizes a write.
        for code in (0, 1, 2):
            observed = app.provenance(code, 7, [0] * 4)
            row = next(r for r in catalog(app.DEFAULTS, observed)["Acumulator"] if r["number"] == "32")
            self.assertNotIn("command", row)
            self.assertNotIn("options", row)
            self.assertEqual(observed["bms_interface_code"], code)
            mb = RegisterImage({0xE215: code})
            self.assertEqual(app.change_setting(mb, LCD_BY_NUMBER["32"], 1, lambda: True).status, "blocked")
            self.assertEqual(mb.frames, [])
        readable = PROFILE | app.provenance(1, 7, [0] * 4)
        text = csv_io.export_csv(readable, app.DEFAULTS).decode("utf-8-sig").replace(";485;", ";SLA;")
        plan, changes = csv_io.preview_csv(text, readable, app.DEFAULTS)
        self.assertEqual(next(r for r in plan["rows"] if r["number"] == "32")["status"], "Numai citire")
        self.assertNotIn("32", changes)
        for label in ("SLA", "485", "RS485 (485)", "CAN (CAN)", "Dezactivat (DIS)"):
            with self.assertRaises(ValueError):
                app.command_value("lcd_32", label, app.DEFAULTS, source="panel")

    def test_each_added_menu_reads_the_address_it_writes_and_decodes_real_units(self):
        # LCD, address, FC03 before, operator input, FC06 target. LF09 field values, not setpoint advice.
        cases = [
            ("04", 0xE01B, 125, "24,8", 124), ("05", 0xE022, 142, "28,6", 143),
            ("08", 0xE004, 9, "Personalizat (USE)", 0), ("09", 0xE008, 156, "31.4", 157),
            ("10", 0xE012, 365, "370", 370), ("11", 0xE009, 158, "31,4", 157),
            ("12", 0xE00D, 121, "24.4", 122), ("13", 0xE010, 10, "15", 15),
            ("14", 0xE00C, 120, "24.2", 121), ("15", 0xE00E, 119, "24", 120),
            ("16", 0xE206, 0, "Activat (ENA)", 1), ("17", 0xE007, 144, "29.2", 146),
            ("18", 0xE011, 120, "125", 125), ("19", 0xE023, 240, "245", 245),
            ("20", 0xE013, 30, "0", 0),
            ("33", 0xE21B, 7, "8", 8), ("35", 0xE00B, 122, "25", 125),
            ("37", 0xE00A, 135, "27.2", 136), ("38", 0xE208, 2300, "220", 2200),
        ]
        self.assertEqual(set(LCD_BY_NUMBER), {c[0] for c in cases} | {"32"})
        for number, address, before, payload, word in cases:
            with self.subTest(lcd=number):
                mb = RegisterImage({address: before})
                if 16 <= int(number) <= 20:
                    mb.words[0xE004] = 2  # FLd on this simulated unit
                setting = LCD_BY_NUMBER[number]
                target = app.command_value(setting.command, payload, app.DEFAULTS, source="panel")
                self.assertEqual(target, word)
                self.assertIn("verificat prin recitire", app.change_setting(mb, setting, target, lambda: True).message)
                self.assertEqual([f for f in mb.frames if f[0] != 3], [(6, address, word)])
                pos = mb.frames.index((6, address, word))
                for fc, base, count in (mb.frames[pos - 1], mb.frames[pos + 1]):
                    self.assertTrue(fc == 3 and base <= address < base + count)
                # Manual LCD enablement never creates an arbitrary MQTT command.
                with self.assertRaises(ValueError):
                    app.command_value(setting.command, payload, app.DEFAULTS)

    def test_after_ack_unchanged_adjusted_unreadable_and_after_missing_ack(self):
        for ack, after, words in [(True, 158, ("neschimbată", "31,6 V")),
                                  (True, 156, ("ACK", "31,2 V")),
                                  (True, 0xFFFF, ("ACK", "necunoscută")),
                                  (True, 190, ("ACK", "190 brut")),
                                  (False, 157, ("fără ACK", "31,4 V"))]:
            with self.subTest(ack=ack, observed=after):
                mb = RegisterImage({0xE009: 158})
                def apply(addr, word):
                    mb.words[addr] = after
                    return ack
                mb.write_register = Mock(side_effect=apply)
                mb.last_write_error = "fără ACK"
                mb.last_write_exception = None
                mb.last_write_sent = True
                outcome = app.change_setting(mb, LCD_BY_NUMBER["11"], 157, lambda: True)
                expected = "unchanged" if ack and after == 158 else "adjusted" if ack and after == 156 else "unverified"
                self.assertEqual((outcome.status, outcome.ack, outcome.after), (expected, ack, after))
                result = outcome.message
                self.assertIn("neconfirmat", result)
                self.assertIn("cerut: 31,4 V", result)
                self.assertIn(words[0], result)
                self.assertIn("recitit: " + words[1], result)
                mb.write_register.assert_called_once_with(0xE009, 157)
                self.assertEqual(mb.frames[-1], (3, 0xE005, 10))

    def test_no_write_at_all_on_invalid_word_wrong_pack_equal_target_expiry_or_chemistry(self):
        for number, values, payload, permit, reason in [
            ("11", {0xE009: 158, 0xE003: 48}, "31.4", True, "24 V"),
            ("11", {0xE009: 0xFFFF}, "31.4", True, "necitită"),
            ("11", {0xE009: 158}, "31.6", True, "deja"),
            ("11", {0xE009: 158}, "31.4", False, "expirată"),
            ("11", {0xE004: 8, 0xE009: 142}, "31.4", True, "limita profilului"),
            ("16", {0xE206: 0}, "Activat (ENA)", True, "Egalizare"),
            ("17", {0xE007: 142}, "29.2", True, "Egalizare"),
            ("08", {0xE004: 0x7FFF}, "Personalizat (USE)", True, "nesuportat"),
        ]:
            with self.subTest(lcd=number, values=values):
                mb = RegisterImage(values)
                setting = LCD_BY_NUMBER[number]
                self.assertIn(reason, app.change_setting(mb, setting, setting.decode(payload), lambda: permit).message)
                self.assertFalse([frame for frame in mb.frames if frame[0] != 3])
        for n, text in [("09", "31.51"), ("09", "nan"), ("11", "31.9"), ("12", "121"), ("16", "1"),
                        ("08", "4"), ("10", "362"), ("33", "31"), ("38", "2300"), ("20", "-1")]:
            with self.subTest(lcd=n, value=text), self.assertRaises(ValueError):
                LCD_BY_NUMBER[n].decode(text)

    def test_closed_loop_has_no_global_threshold_lock_and_manual_currents_are_not_csv_limits(self):
        rows = {r["number"]: r for group in catalog(app.DEFAULTS, PACK).values() for r in group}
        self.assertEqual(len(rows), 34)
        for nr in ("04", "05", "07", "08", "09", "10", "11", "12", "13", "14", "15", "28", "35", "36", "37"):
            self.assertTrue(rows[nr]["name"].startswith(nr + "_"))
            self.assertTrue(rows[nr]["command"])
            self.assertNotIn("blocked", rows[nr])
        for setting in CURRENT_LIMITS:
            key, nr = setting.command, setting.number
            self.assertEqual((rows[nr]["min"], rows[nr]["max"], rows[nr]["step"]), (0, 80, 1))
            for value in (0, 5, 78, 80):
                self.assertEqual(app.command_value(key, str(value), app.DEFAULTS, source="panel"), value * 10)
            cfg = app.DEFAULTS | {setting.ceiling: 18}
            for source in ("mqtt", "csv"):
                with self.assertRaises(ValueError):
                    app.command_value(key, "5", app.DEFAULTS, source=source)
                with self.assertRaises(ValueError):
                    app.command_value(key, "18", cfg, source=source)
            for val in ("19", "80", "-5", "18.1"):
                with self.assertRaises(ValueError):
                    app.command_value(key, val, cfg, source="panel")
        self.assertEqual(app.command_value("output_priority", "Solar, apoi baterie, apoi rețea (SBU)", app.DEFAULTS), 2)

    def test_csv_float_restore_compare_and_set_pack_and_permissions(self):
        data = PROFILE | PACK | dict(bat_float_chg_volt_v=31.6)
        text = csv_io.export_csv(data, app.DEFAULTS).decode("utf-8-sig").replace(";31.6;", ";31,4;")
        with patch.object(app.mqtt, "Client"):
            bridge = app.MqttBridge(app.DEFAULTS)
        bridge.client.is_connected.return_value = True
        bridge.publish(data, PROFILE)
        preview = bridge.panel.preview(text, data, app.DEFAULTS, bridge.generation)["preview"]
        with self.assertRaises(RuntimeError):
            bridge.panel.apply_row(bridge, None, preview, "11")
        lease = bridge.set_access(True)["token"]
        self.addCleanup(bridge.set_access, False)
        bridge.panel.apply_row(bridge, lease, preview, "11")
        req = bridge.wait_command(0)
        self.assertEqual((req.key, req.value, req.expected, req.chemistry), ("lcd_11", 157, 158, 9))
        for old, kind, count in [(156, 9, 0), (158, 8, 0), (158, 9, 1)]:
            mb = RegisterImage({0xE009: old, 0xE004: kind})
            app.perform_command(mb, bridge, req, None)
            self.assertEqual(len([f for f in mb.frames if f[0] != 3]), count)
        with self.assertRaises(ValueError):
            bridge.panel.apply_row(bridge, lease, preview, "11")
        for cmd, val in [("lcd_08", "Personalizat (USE)"), ("lcd_12", "24.4"), ("lcd_16", "Activat (ENA)"),
                         ("lcd_32", "Dezactivat (DIS)"), ("pv_charge_limit", "10"), ("clear_faults", "1")]:
            with self.assertRaises(ValueError):
                bridge.submit_import(csv_io.Change(cmd, val, 0), lease)

    def test_poll_replaces_threshold_snapshot_immediately_even_if_relocked_after_change(self):
        mb = RegisterImage({0xE009: 158, 0xE00D: 121, 0xE022: 141, 0xE023: 200})
        basic = {"battery_soc": 71, "battery_voltage": 29, "pv_voltage": 312}
        b = Mock()
        b.panel.active_lease.return_value = None
        b.permits.return_value = True
        req = app.Request("lcd_11", 157, 0, 0)
        def update(_):
            # Between the 1st and 2nd poll. ACK is no excuse to publish target data.
            if b.publish.call_count != 1:
                return None
            mb.words[0xE023] = 0xFFFF
            return req
        b.wait_command.side_effect = update
        with patch.object(app, "read_fast", side_effect=[basic.copy(), basic.copy(), None]), \
             patch.object(app, "read_product_info", return_value=PROFILE), patch.object(app, "read_slow", return_value={}), \
             patch.object(app, "FaultHistory"), patch.object(app, "BatteryEnergy"), patch.object(app, "GridImportMeter"), \
             patch.object(app, "BackupSupply"):
            with self.assertRaises(app.serial.SerialException):
                app.poll_session(mb, b, app.DEFAULTS)
        first, second = [c.args[0] for c in b.publish.call_args_list]
        self.assertNotIn("bat_float_chg_volt_v", first)
        self.assertEqual((second["bat_float_chg_volt_v"], second["bat_switch_to_inverter_v"]), (31.4, 28.2))
        self.assertNotIn("bat_equal_timeout_min", second)
        self.assertEqual([f for f in mb.frames if f[0] != 3], [(6, 0xE009, 157)])


class ACEnergyTests(unittest.TestCase):
    def test_current_path_from_fresh_0210_only_not_grid_voltage_priority_or_pv(self):
        data = PROFILE | dict(pv_power=519, ac_active_power=177, battery_current=-12.6, grid_voltage=235.7,
                              neighbor_import_total_kwh=0, output_priority_code=1)
        with patch.object(app.time, "monotonic", return_value=40):
            for code, label in [(4, "Rețea (bypass)"), (5, "Invertor (PV/acumulator)"),
                                (6, "Transfer spre rețea"), (7, "Transfer spre invertor"), (0x105, None), (0, None)]:
                self.assertEqual(app.ac_load_source(data | {"machine_state_code": code}, 39, 30), label)
            for at in (None, 0, 45):
                self.assertIsNone(app.ac_load_source(data | {"machine_state_code": 5}, at, 30))
            self.assertIsNone(app.ac_load_source(data | {"machine_state_code": 5, "fw_app_version": 6.63}, 39, 30))
        self.assertEqual(app.parse_p01_dc([50, 294, 0xFFFF])["battery_current"], -0.1)
        for sentinel in (0xFFFF, 0x7FFF):
            self.assertIsNone(app.parse_p01_dc([sentinel] * 15)["pv_power"])
            bad = app.parse_p02_ac_v196([sentinel] * 16)
            for k in ("machine_state_code", "ac_active_power", "power_factor", "ac_apparent_power"):
                self.assertIsNone(bad[k])
            self.assertEqual(app.parse_f02c([sentinel] * 8), {})
        self.assertEqual(app.parse_f02c([0] * 8)["pv_energy_today_kwh"], 0)
        ac = [0] * 16
        ac[11:13] = 177, 230
        self.assertEqual(app.parse_p02_ac_v196(ac)["power_factor"], 0.770)

    def test_energy_classes_on_emitted_discovery_not_inferred_from_entity_names(self):
        pub = Mock()
        app.publish_discovery(pub, app.DEFAULTS, PROFILE, "configured")
        configs = {c.args[0]: json.loads(c.args[1]) for c in pub.publish.call_args_list}
        def sensor(key):
            return configs[f"homeassistant/sensor/srne_{key}/config"]
        for key in ("pv_energy_total_kwh", "load_energy_total_kwh", "neighbor_import_total_kwh",
                    "battery_charge_total_kwh", "battery_discharge_total_kwh"):
            conf = sensor(key)
            self.assertEqual((conf["unit_of_measurement"], conf["device_class"], conf["state_class"]),
                             ("kWh", "energy", "total_increasing"))
        for key, unit, cls in [("pv_power", "W", "power"), ("ac_active_power", "W", "power"),
                               ("battery_soc", "%", "battery"), ("ac_apparent_power", "VA", "apparent_power"),
                               ("power_factor", None, "power_factor")]:
            conf = sensor(key)
            self.assertEqual((conf.get("unit_of_measurement"), conf["device_class"], conf["state_class"]),
                             (unit, cls, "measurement"))
        self.assertEqual(sensor("neighbor_import_total_kwh")["name"], "Import energie AC")
        self.assertEqual(sensor("neighbor_import_total_kwh")["default_entity_id"], "sensor.srne_invertor_import_vecin_estimat")
        self.assertNotIn("device_class", sensor("battery_charge_total_ah"))
        self.assertNotIn("state_class", sensor("ac_load_source"))
        self.assertEqual(sensor("ac_load_source")["expire_after"], app.freshness_limit(app.DEFAULTS))
        lcd_cmds = {c["command_topic"].split("/")[-1] for c in configs.values() if "/cmd/lcd_" in c.get("command_topic", "")}
        self.assertEqual(lcd_cmds, {f"lcd_{n}" for n in ("04", "05", "09", "10", "11", "37", "38")})
