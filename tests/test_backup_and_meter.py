"""No grid connection, BMS, HA or physical inverter is required."""

import csv
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ha-srne-modbus" / "app"))
import inverter_mqtt as app
import settings_csv as backup
from battery_source import provenance
from grid_meter import GridImportMeter, lifetime_counts

PROFILE = {"serial_number": "TEST-ONLY", "model_code": 21, "fw_app_version": 6.64, "fw_boot_version": 2.01}
CFG = app.DEFAULTS | {"read_only": False, "write_limit_total_a": 25}
SAMPLE = PROFILE | {
    "timestamp": "2026-11-29T10:29:49",
    "panel": {"01": "Prioritate rețea (UTI)", "02": "50 Hz (50.0)", "06": "Prioritate panouri (CSO)"},
    "max_chg_current_a": 20,
    "bat_float_chg_volt_v": 31.6,
    "bat_nominal_volt_v": 24, "bat_type_code": 9,
    "bat_pv_chg_max_a": 50,
}


def file_with(values=(), metadata=(), extra=()):
    text = backup.export_csv(SAMPLE, CFG).decode("utf-8-sig")
    rows = list(csv.reader(io.StringIO(text), delimiter=";"))
    for row in rows[1:]:
        if row[0] == "#meta":
            row[2] = dict(metadata).get(row[1], row[2])
        else:
            row[2] = dict(values).get(row[0], row[2])
    f = io.StringIO(newline="")
    csv.writer(f, delimiter=";").writerows([*rows, *extra])
    return f.getvalue()


def make_bridge(cfg=CFG):
    with patch.object(app.mqtt, "Client"):
        bridge = app.MqttBridge(cfg.copy())
    bridge.client.is_connected.return_value = True
    bridge.publish(SAMPLE.copy(), PROFILE)
    return bridge


class BatterySourceTests(unittest.TestCase):
    def test_mode_and_current_faults_not_protocol_or_history(self):
        for mode, faults, key in [
            (1, [0, 0, 0, 0], "configured"),
            (2, [21, 0, 0, 0], "configured"),
            (1, [14, 58, 0, 0], "lost"),
            (0, [0] * 4, "open"),
            (0, None, "open"),
            (0, [58, 0, 0, 0], "open"),
            (1, None, "unknown"),
            (1, [0xFFFF] * 4, "unknown"),
            (0x7FFF, [0] * 4, "unknown"),
        ]:
            with self.subTest(mode=mode, faults=faults):
                data = provenance(mode, 7, faults, 196)
                self.assertEqual(data["bms_link"], key)
                self.assertEqual("estimat" in data["battery_soc_label"], key == "open")
                if key == "configured":
                    self.assertIn("BMS prin invertor", data["battery_voltage_label"])
                self.assertNotIn("estimat", data["battery_voltage_label"])
        self.assertEqual(provenance(None, None, [0] * 4)["bms_link"], "unknown")

    def test_transition_republishes_only_two_names_with_same_entity_ids(self):
        bridge = make_bridge()
        bridge.discovery_pending.set()
        configs = []
        for mode in (0, 1, 1):
            bridge.client.publish.reset_mock()
            bridge.publish(provenance(mode, 7, [0] * 4, 196), PROFILE)
            configs.append(
                {
                    c.args[0]: json.loads(c.args[1])
                    for c in bridge.client.publish.call_args_list
                    if c.args[0].endswith("/config")
                }
            )
        self.assertGreater(len(configs[0]), 2)
        self.assertEqual(len(configs[1]), 2)
        self.assertFalse(configs[2])
        for topic, conf in configs[1].items():
            self.assertIn("BMS", conf["name"])
            self.assertNotIn("estimat", conf["name"])
            self.assertEqual(conf["unique_id"], configs[0][topic]["unique_id"])
            self.assertEqual(conf["default_entity_id"], configs[0][topic]["default_entity_id"])
        meter = configs[0]["homeassistant/sensor/srne_neighbor_import_total_kwh/config"]
        self.assertEqual(
            (meter["unit_of_measurement"], meter["device_class"], meter["state_class"]),
            ("kWh", "energy", "total_increasing"),
        )


class MeterTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.meter = GridImportMeter(self.directory)
        self.now = 100000.0
        self.data = dict(
            PROFILE, protocol_version_raw=196, timestamp="2026-11-29T10:29:49", rtc_day="24-11-29", battery_v_ref_v=27.9
        )

    def sample(self, words, *, efficiency_pct=100.0, **fields):
        data = self.data | fields
        self.now += 1800
        self.meter.apply(data, lambda: words, now=self.now, efficiency_pct=efficiency_pct)
        return data

    def test_inverter_day_estimate_and_ha_index_without_battery_lifetime_ah(self):
        battery = app.BatteryEnergy(self.directory)
        totals = Mock(side_effect=AssertionError("001C=0: no F046 read"))
        base = self.data | dict(protocol_version_raw=0, bat_nominal_volt_v=24,
                                bat_float_chg_volt_v=31.6, bat_over_dischg_volt_v=24.2)
        del base["battery_v_ref_v"]

        def poll(at, ah, load, v):
            d = base | dict(grid_charge_today_ah=ah, grid_load_today_kwh=load, battery_voltage=v)
            battery.apply(d, now=at)
            self.meter.apply(d, totals, now=at)
            return d

        for settings in ({"bat_nominal_volt_v": 48}, {"bat_float_chg_volt_v": None}, {"bat_float_chg_volt_v": 23}):
            d = base | settings
            battery.apply(d, now=900)
            self.assertNotIn("battery_v_ref_v", d)
            self.assertFalse(list(self.directory.iterdir()))
        first = poll(1000, 10, 2, 29)
        self.assertEqual(first["battery_v_ref_v"], 27.9)
        self.assertNotIn("battery_charge_total_kwh", first)
        self.assertFalse(list(self.directory.glob("battery-energy-*.json")))
        self.assertEqual((first["grid_charge_today_est_kwh"], first["grid_import_today_est_kwh"]), (0.279, 2.279))
        self.assertEqual(first["neighbor_import_total_kwh"], 0)  # not seeded with today's kWh
        second = poll(1040, 11, 2.1, 31)
        self.assertEqual(second["grid_import_today_est_kwh"], 2.407)  # today's 11 Ah at fixed Vref
        self.assertEqual(second["neighbor_import_total_kwh"], 0.130)  # 0.1 kWh + one NEW Ah at mean 30 V
        totals.assert_not_called()

    def test_daily_missing_is_not_zero_and_status_names_the_missing_input(self):
        for ah, load, day, missing in [(0, None, "26-12-01", "F03D"), (None, 0, "26-12-01", "F03C"),
                                        (0, 0, None, "RTC"), (1, 2, "invalid", "RTC")]:
            with self.subTest(ah=ah, load=load, day=day):
                d = self.sample(None, protocol_version_raw=0, grid_charge_today_ah=ah, grid_load_today_kwh=load, rtc_day=day)
                self.assertIn(missing, d["neighbor_meter_status"])
                self.assertNotIn("neighbor_import_total_kwh", d)
                self.assertEqual("grid_charge_today_est_kwh" in d, ah is not None)
                self.assertEqual("grid_import_today_est_kwh" in d, None not in (ah, load))
        self.assertFalse(list(self.directory.iterdir()))
        d = self.sample(None, battery_v_ref_v=None, grid_charge_today_ah=10, grid_load_today_kwh=2)
        self.assertIn("Vref", d["neighbor_meter_status"])
        self.assertNotIn("grid_import_today_est_kwh", d)
        self.assertNotIn("neighbor_import_total_kwh", d)
        d = self.sample(None, protocol_version_raw=0, grid_charge_today_ah=0, grid_load_today_kwh=0)
        self.assertEqual((d["grid_import_today_est_kwh"], d["neighbor_import_total_kwh"]), (0, 0))

    def test_lifetime_not_past_consumption_survives_restart_and_gap(self):
        self.assertEqual(lifetime_counts([0xFFFE, 1, 1, 2]), (131070, 131073))
        self.assertIsNone(lifetime_counts([1, 0, 0xFFFF, 0xFFFF]))
        self.assertEqual(self.sample([100, 0, 500, 0])["neighbor_import_total_kwh"], 0)
        # 2 kWh to AC loads plus 10 Ah of AC charging; PV and *all-source* load counters are irrelevant.
        d = self.sample([110, 0, 520, 0], pv_energy_total_kwh=999, load_energy_total_kwh=12345)
        self.assertEqual(d["neighbor_import_total_kwh"], 2.279)
        self.assertEqual(self.sample([120, 0, 520, 0])["neighbor_import_total_kwh"], 2.558)  # charging only
        self.meter = GridImportMeter(self.directory)
        self.assertNotIn(
            "neighbor_import_total_kwh", self.sample(None, grid_charge_today_ah=42, grid_load_today_kwh=88)
        )
        self.assertEqual(
            self.sample([120, 0, 530, 0], battery_v_ref_v=31)["neighbor_import_total_kwh"], 3.558
        )
        self.assertEqual(self.sample([20, 0, 56, 0], serial_number="OTHER")["neighbor_import_total_kwh"], 0)

    def test_lifetime_charge_at_new_efficiency_preserves_previous_ac_kwh(self):
        self.sample([100, 0, 500, 0])
        self.assertEqual(self.sample([110, 0, 520, 0])["neighbor_import_total_kwh"], 2.279)
        self.meter = GridImportMeter(self.directory)
        self.assertEqual(self.sample([110, 0, 520, 0], efficiency_pct=90)["neighbor_import_total_kwh"], 2.279)
        # Just the next 10 Ah draw an estimated 0.279 / 0.90 = 0.310 kWh.
        more = self.sample([120, 0, 520, 0], efficiency_pct=90)
        self.assertEqual((more["neighbor_import_total_kwh"], more["neighbor_charge_kwh"]), (2.589, 0.589))
        self.assertEqual(self.sample([120, 0, 530, 0], efficiency_pct=92.5)["neighbor_import_total_kwh"], 3.589)

    def test_daily_fallback_never_switches_source_or_bridges_an_unseen_midnight(self):
        d = self.sample(None, grid_charge_today_ah=20, grid_load_today_kwh=5.5)
        self.assertEqual(d["neighbor_import_total_kwh"], 0)
        self.meter = GridImportMeter(self.directory)

        def day(date, ah, kwh):
            d = self.data | {"rtc_day": date, "grid_charge_today_ah": ah, "grid_load_today_kwh": kwh}
            self.now += 1800
            self.meter.apply(d, Mock(side_effect=AssertionError("must stay on daily counters")), now=self.now)
            return d.get("neighbor_import_total_kwh")

        self.assertEqual(day("24-11-29", 20, 6.5), 1)
        self.assertIsNone(day(None, 22, 7))
        self.assertEqual(day("24-11-30", 1, 0.3), 1)
        self.assertEqual(day("24-11-30", 3, 0.8), 1.556)
        self.assertIsNone(day("24-11-28", 22, 7))

    def test_regression_missing_or_corrupt_index_never_create_spike(self):
        self.sample([100, 0, 500, 0])
        self.sample([102, 0, 510, 0])
        self.assertNotIn("neighbor_import_total_kwh", self.sample([0] * 4))
        self.assertNotIn("neighbor_import_total_kwh", self.sample([0] * 4))
        self.assertEqual(self.sample([102, 0, 510, 0])["neighbor_import_total_kwh"], 1.056)
        self.assertNotIn("neighbor_import_total_kwh", self.sample([2, 0, 1, 0]))
        self.assertEqual(self.sample([2, 0, 2, 0])["neighbor_import_total_kwh"], 1.056)
        next(self.directory.glob("*.json")).write_text("{bad}")
        self.meter = GridImportMeter(self.directory)
        self.assertNotIn("neighbor_import_total_kwh", self.sample([99, 0, 999, 0]))
        self.assertNotIn("grid_load_today_kwh", app.parse_f03c([3, 0x7FFF, 0, 0]))

    def test_missing_inputs_or_implausible_recovered_lifetime_never_add_history(self):
        read = Mock(side_effect=AssertionError("no reference, no usable index"))
        d = self.data | {"battery_v_ref_v": None}
        self.meter.apply(d, read)
        self.assertNotIn("neighbor_import_total_kwh", d)
        self.assertNotIn(
            "neighbor_import_total_kwh",
            self.sample(None, rtc_day=None, grid_charge_today_ah=0, grid_load_today_kwh=2),
        )
        self.assertFalse(list(self.directory.iterdir()))
        # Zero-filled optional words alone don't identify lifetime counters or create a file.
        self.assertNotIn("neighbor_import_total_kwh", self.sample([0, 0, 0, 0]))
        self.assertFalse(list(self.directory.iterdir()))
        self.assertEqual(self.sample([6000, 0, 9000, 0])["neighbor_import_total_kwh"], 0)
        self.assertEqual(self.sample([6000, 0, 9001, 0])["neighbor_import_total_kwh"], 0.1)
        self.assertEqual(self.sample([6001, 0, 9001, 0])["neighbor_import_total_kwh"], 0.128)
        self.assertIsNone(lifetime_counts([0x7FFF] * 4))
        self.assertEqual(app.parse_f034([0xFFFF, 0x7FFF, 0xFFFF, 0]), {"battery_discharge_total_ah": 65535})

    def test_charge_and_bypass_counters_have_independent_update_times(self):
        def at(seconds, ah, load):
            data = self.data.copy()
            self.meter.apply(data, lambda: [ah, 0, load, 0], now=self.now + seconds)
            return data["neighbor_import_total_kwh"]

        self.assertEqual(at(0, 50, 100), 0)
        for i in range(1, 11):
            at(i * 60, 50 + i, 100)
        # Firmware batches 1 kWh since baseline despite a recent charging Ah tick.
        self.assertEqual(at(601, 60, 110), 1.279)

    def test_fallback_from_inconsistent_lifetime_and_no_flash_write_on_idle(self):
        base = self.sample([0, 0, 1, 0], grid_charge_today_ah=2, grid_load_today_kwh=1.2)
        self.assertEqual(base["neighbor_import_total_kwh"], 0)
        self.assertIn("zilnice", base["neighbor_meter_status"])
        with patch.object(Path, "write_text", side_effect=AssertionError("no write on idle")):
            flat = self.sample(None, grid_charge_today_ah=2, grid_load_today_kwh=1.2)
        self.assertEqual(flat["neighbor_import_total_kwh"], 0)
        self.assertEqual(
            self.sample(None, grid_charge_today_ah=2, grid_load_today_kwh=1.5)["neighbor_import_total_kwh"],
            0.3,
        )


class CsvTests(unittest.TestCase):
    def test_export_roundtrip_bom_five_columns_metadata_and_lcd_tokens(self):
        file = backup.export_csv(SAMPLE, CFG)
        rows = list(csv.reader(io.StringIO(file.decode("utf-8-sig")), delimiter=";"))
        self.assertTrue(file.startswith(b"\xef\xbb\xbf"))
        self.assertEqual(rows[0], backup.HEADER)
        self.assertTrue(all(len(r) == 5 for r in rows))
        self.assertEqual(len(rows), 6 + len(backup.NUMBERS))
        meta = {name: v for nr, name, v, *_ in rows if nr == "#meta"}
        self.assertEqual(meta["Firmware BootApp"], "2.01")
        self.assertEqual(meta["Tip invertor"], "HF2430S80-H")
        row = next(r for r in rows if r[0] == "06")
        self.assertEqual(row[2], "CSO")
        self.assertIn("OSO", row[4])
        report, changes = backup.preview_csv(file.decode("utf-8"), SAMPLE, CFG)
        self.assertEqual(len(report["rows"]), len(backup.NUMBERS))
        self.assertFalse(changes)

    def test_old_csv_model_spelling_is_only_a_label_alias(self):
        label = "HF2450S80H (Easun ISI Max II 3.6kW/24V)"  # exact pre-3.7.1 export
        legacy = {"Tip invertor": label}
        text = file_with({"01": "SBU"}, metadata=legacy)
        _, changes = backup.preview_csv(text, SAMPLE, CFG)
        self.assertEqual(changes, backup.preview_csv(file_with({"01": "SBU"}), SAMPLE, CFG)[1])
        self.assertEqual(set(changes), {"01"})
        for mismatch in (
            {"Cod model": "22"}, {"Firmware APP": "6.63"}, {"Firmware BootApp": "2.02"},
            {"Tip invertor": "HF2430U80-H"}, {"Tip invertor": label.split()[0]},
        ):
            with self.subTest(mismatch=mismatch), self.assertRaises(ValueError):
                backup.preview_csv(file_with(metadata=legacy | mismatch), SAMPLE, CFG)
        with self.assertRaises(ValueError):  # even an otherwise matching file cannot identify a different live profile
            backup.preview_csv(text, SAMPLE | {"model_code": 22}, CFG)

    def test_unreadable_bms_word_explained_but_not_exported_as_a_setting(self):
        sample = SAMPLE | {"bms_reads": {"32": {"raw": 0x7FFF, "problem": "Valoare indisponibilă (0x7FFF)"}},
                           "bms_protocol": 7}
        row = backup.fields("32", sample, CFG)
        self.assertEqual(row[2:4], ["", "Valoare indisponibilă (0x7FFF)"])
        self.assertEqual(backup.fields("33", sample, CFG)[2], "7")
        self.assertEqual(backup.fields("32", SAMPLE | {"lcd_bms_bus": "RS485 (485)"}, CFG)[2], "485")

    def test_validation_ignores_file_permissions_and_never_imports_service(self):
        text = file_with({"01": "SBU", "07": "25,0", "36": "80", "11": "31,4", "02": "50", "06": "PWN"})
        plan, changes = backup.preview_csv(text, SAMPLE, CFG)
        self.assertEqual(set(changes), {"01", "07", "11"})
        self.assertEqual(changes["07"].expected, 200)
        flags = {r["number"]: r["status"] for r in plan["rows"]}
        self.assertEqual(flags["11"], "Modificare propusă")
        self.assertEqual((changes["11"].expected, changes["11"].chemistry), (158, 9))
        self.assertIn("blocat", flags["36"])
        self.assertEqual(flags["02"], "Identic")
        for invalid in [
            file_with(metadata={"Firmware BootApp": "9.99"}),
            file_with(metadata={"Firmware APP": "6.63"}),
            file_with(metadata={"Tip invertor": "OTHER"}),
            file_with(extra=[["#meta", "Cod model", "21", "", ""]]),
            file_with(extra=[["01", "x", "0", "", ""]]),
            file_with(extra=[["0xDF02", "x", "0xCC", "", ""]]),
            file_with(extra=[["25", "missing column"]]),
            "abc",
            "x" * 50000,
        ]:
            with self.assertRaises(ValueError):
                backup.preview_csv(invalid, SAMPLE, CFG)

    def test_unrecognized_lcd_word_exported_but_not_importable(self):
        unknown = SAMPLE | {"panel": {}, "panel_unknown": {"06": 9}}
        fields = backup.fields("06", unknown, CFG)
        self.assertEqual(fields[2], "9")
        self.assertIn("necunoscut", fields[3])
        _, changes = backup.preview_csv(file_with({"06": "OSO"}), unknown, CFG)
        self.assertFalse(changes)
        for k in ["serial_number", "fw_boot_version", "fw_app_version", "model_code"]:
            with self.assertRaises(ValueError):
                backup.export_csv(SAMPLE | {k: None}, CFG)

    def test_preview_cannot_be_replayed_after_reconnect_replacement_or_expiration(self):
        b = make_bridge()
        text = file_with({"06": "OSO"})

        def preview():
            return b.panel.preview(text, b.fresh_sample(), CFG, b.generation)["preview"]

        old, current = preview(), preview()
        token = b.set_access(True)["token"]
        with self.assertRaises(RuntimeError):
            b.panel.apply_row(b, token, old, "06")
        with patch("panel_session.time.monotonic", return_value=b.panel.plan[1] + 1):
            with self.assertRaises(RuntimeError):
                b.panel.apply_row(b, token, current, "06")
        b.offline()
        b.publish(SAMPLE.copy(), PROFILE)
        with self.assertRaises(RuntimeError):
            b.panel.apply_row(b, token, current, "06")
        self.assertIsNone(b.wait_command(0))

    def test_panel_lease_expiry_relock_and_preconditions(self):
        b = make_bridge()
        csv_text = file_with({"01": "SBU"})
        dry = b.panel.preview(csv_text, b.fresh_sample(), CFG, b.generation)

        def apply(lease):
            b.panel.apply_row(b, lease, dry["preview"], "01")

        self.assertIsNone(b.wait_command(0))
        self.assertFalse(b.snapshot()["writable"])
        with self.assertRaises(RuntimeError):
            apply(None)
        token = b.set_access(True)["token"]
        self.assertFalse(b.snapshot("wrong-token")["writable"])
        self.assertTrue(b.snapshot(token)["writable"])
        apply(token)
        req = b.wait_command(0)
        self.assertEqual((req.key, req.value, req.expected), ("output_priority", 2, 1))
        with self.assertRaises(ValueError):
            apply(token)
        mb = Mock()
        mb.read_registers.return_value = [0] * 10  # changed to SOL since preview, do not overwrite
        app.perform_command(mb, b, req, None)
        mb.write_register.assert_not_called()
        self.assertIn("după previzualizare", b.last_result)
        b.set_access(False)
        self.assertFalse(b.permits(req))
        with self.assertRaises(RuntimeError): b.submit("chg_source", "1")  # OFF closes MQTT too
        token = b.set_access(True)["token"]
        b.submit_panel("chg_source", "0", token)
        req = b.wait_command(0)
        with patch("panel_session.time.monotonic", return_value=b.panel.until + 1):
            self.assertFalse(b.permits(req))
            self.assertFalse(b.snapshot(token)["writable"])
        b.offline()
        self.assertFalse(b.permits(req))
        self.assertIsNone(b.panel.plan)
        with self.assertRaises(RuntimeError):
            b.set_access(True)
        ro = make_bridge(app.DEFAULTS)
        with self.assertRaises(RuntimeError):
            ro.set_access(True, mqtt_request=True)
        self.assertTrue(ro.snapshot(ro.set_access(True)["token"])["writable"])


if __name__ == "__main__":
    unittest.main()
