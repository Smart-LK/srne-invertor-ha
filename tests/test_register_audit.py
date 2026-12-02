"""HF field words vs. *synthetic* edition differences. No serial hardware or service writes."""

import json
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ha-srne-modbus" / "app"))
import inverter_mqtt as app
from battery_source import read_bms_state
from protocol_revision import clear_blocked, read_revision, version_text
from register_diagnostics import DiagnosticSurvey, blocks_for, dc_observations, observation

PROFILE = {"serial_number": "SIM", "model_code": 21, "fw_app_version": 6.64, "fw_boot_version": 2.01}
# Same offsets as the iPower 0204×31 read, not the ASP sequential-probe values.
AC = [5, 0, 4217, 2327, 0, 5000, 2297, 11, 5000, 5, 0, 109, 114, 0, 0, 3]
DC = [44, 293, 42, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0, 0, 0]
CLOCK_TEMPS = [0] * 8 + [0x180B, 0x1D13, 0x2F0D, 0] + AC + [405, 432, 597]


def blocks(raw):
    return {b.start: b for b in blocks_for(raw)}


class RegisterAuditTests(unittest.TestCase):
    def test_revision_is_its_own_optional_decimal_word(self):
        for words, raw, text in (
            (None, None, None),
            ([], None, None),
            ([196, 0], None, None),
            ([0], 0, None),  # actual HF / APP 6.64: a reply, but no edition
            ([0xFFFF], 0xFFFF, None),
            ([107], 107, "1.07"),
            ([170], 170, "1.70"),
            ([204], 204, "2.04"),
        ):
            mb = Mock()
            mb.read_registers.return_value = words
            self.assertEqual(read_revision(mb), raw)
            mb.read_registers.assert_called_once_with(0x001C, 1)
            self.assertEqual(version_text(raw), text)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "options.json"
            for option, value in (("read_extended_diagnostics", "true"), ("fault_history_clear_map", "auto")):
                path.write_text(json.dumps({"serial_port": "sim", option: value}))
                with self.assertRaisesRegex(ValueError, option):
                    app.load_config(path)

    def test_legacy_form_can_save_write_lock_without_new_options(self):
        root = Path(__file__).resolve().parents[1]
        manifest = yaml.safe_load((root / "ha-srne-modbus/config.yaml").read_text())
        defaults = {
            "ac_import_rebuild_from_history": False,
            "ac_import_offset_kwh": 0.0,
            "ac_charger_efficiency_pct": 100.0,
            "rtc_year_mode": "unconfirmed",
            "fault_history_clear_map": "disabled",
            "read_extended_diagnostics": False,
        }
        for key, value in defaults.items():
            # Supervisor checks the schema suffix on save, before load_config can supply defaults.
            self.assertTrue(manifest["schema"][key].endswith("?"), key)
            self.assertEqual(manifest["options"][key], value)
        saved = {k: v for k, v in manifest["options"].items() if k not in defaults}
        saved.update(
            serial_port="sim", write_lock=True, mqtt_topic_prefix="existing", mqtt_write_allowlist=[]
        )
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "options.json"
            for explicit in (
                {},
                {"rtc_year_mode": "base_2002"},
                {"ac_charger_efficiency_pct": 93.5},
                {"fault_history_clear_map": "v1_7", "read_extended_diagnostics": True},
            ):
                path.write_text(json.dumps(saved | explicit))
                self.assertEqual(app.load_config(path), saved | defaults | explicit)

    def test_ac_words_fallback_signed_temperatures_and_missing_blocks(self):
        for short in (AC, None, [0xFFFF] * 16):
            mb = Mock(last_read_exception=None)
            mb.read_registers.side_effect = [DC, short, CLOCK_TEMPS, None, None, None]
            with patch.object(app.time, "sleep"):
                d = app.read_fast(mb)
            self.assertEqual(
                [
                    d[k]
                    for k in (
                        "bus_voltage",
                        "grid_voltage",
                        "grid_current",
                        "inverter_inductive_current",
                        "ac_output_current",
                        "line_chg_current",
                        "temp_dc_side",
                        "power_factor",
                    )
                ],
                [421.7, 232.7, 0, 1.1, 0.5, 0, 40.5, 0.956],
            )
            self.assertIn("_ac_at", d)
            self.assertEqual(mb.read_registers.call_count, 6)
        self.assertEqual(
            app.parse_p02_old_temps(CLOCK_TEMPS[:28] + [0xFFEC, 0xFFFF, 0x7FFF])["temp_ac_side"], -0.1
        )
        self.assertEqual(app.parse_p02_old_temps(CLOCK_TEMPS[:28] + [0xFFEC])["temp_dc_side"], -2)
        for words in ([], [0xFFFF] * 31, [0x7FFF] * 31):
            self.assertIsNone(app.parse_p02_old_temps(words)["temp_dc_side"])
            self.assertIsNone(app.parse_p02_ac_v196(words)["inverter_inductive_current"])
            self.assertIsNone(app.parse_p01_dc(words)["battery_current"])
        self.assertEqual(app.parse_p01_dc([44, 293, 0xFFFF])["battery_current"], -0.1)
        dc = DC.copy()
        dc[11] = 0x0101
        self.assertEqual(app.parse_p01_dc(dc)["battery_charge_step_code"], 0x0101)
        self.assertNotEqual(app.parse_p01_dc(dc)["battery_charge_step"], "Quick charge")

    def test_p05_and_p07_do_not_turn_invalid_or_out_of_range_into_an_option(self):
        p05 = app.parse_battery_settings([0, 50, 0, 0xFF, 9], [140] * 10, [0x6405])
        self.assertEqual((p05["bat_pv_chg_max_a"], p05["bat_stop_soc_raw"]), (5, 0x6405))
        for absent in (
            "bat_nominal_volt_v",
            "bat_float_chg_volt_v",
            "bat_nominal_cap_ah",
            "bat_dischg_stop_soc",
        ):
            self.assertNotIn(absent, p05)
        p07 = app.parse_inverter_settings(
            [1, 0x0060, 1234, 5678, 2, 250, 0, 0, 2300, 5000], [780] + [0] * 8 + [1]
        )
        self.assertEqual(
            (p07["rs485_address_setting"], p07["parallel_mode_raw"], p07["fault_recording_enabled"]),
            (1, 96, True),
        )
        self.assertNotIn("1234", str(p07))
        self.assertNotIn("5678", str(p07))
        self.assertNotIn("fault_recording_enabled", app.parse_inverter_settings(None, [0x7FFF] * 10))

    def test_modern_and_old_bms_words_are_not_the_same_transport(self):
        for raw, word, link, label in [
            (170, 1, "unknown", "BMS activat (ENA)"),
            (None, 2, "unknown", None),
            (107, 1, "unknown", "BMS activat (ENA)"),
            (204, 1, "configured", "RS485 (485)"),
            (204, 0x7FFF, "unknown", None),
        ]:
            mb = Mock(last_read_exception=None)
            mb.read_registers.side_effect = [[word], [7]]
            d = read_bms_state(mb, app.BLOCKS, [0] * 4, raw)
            self.assertEqual(
                (d["bms_link"], d.get("lcd_bms_bus"), d["bms_protocol_name"]), (link, label, "SRNE/WOW")
            )
            self.assertEqual(mb.read_registers.call_args_list, [call(0xE215, 1), call(0xE21B, 1)])

    def test_extended_addresses_and_time_power_scales_follow_dated_additions(self):
        ratings = {0xE118, 0xE11F, 0xE120}
        for raw in (None, 107, 0, 0xFFFF, 201, 209):
            self.assertEqual(set(blocks(raw)), ratings)  # no guessed map even for a 'high' number
        self.assertEqual(set(blocks(170)), ratings | {0xE026, 0xE02D})
        self.assertNotIn(0xE039, blocks(190))
        self.assertIn(0xE039, blocks(191))
        for raw in (194, 195, 196, 197, 198, 199, 200, 204):
            group = blocks(raw)
            for start, since in [
                (0xE03B, 194),
                (0xE041, 195),
                (0xE047, 195),
                (0xE04A, 196),
                (0x0112, 199),
                (0xE021, 199),
                (0xF04D, 200),
                (0xF050, 200),
                (0xF054, 204),
            ]:
                self.assertEqual(start in group, raw >= since)
            self.assertTrue(all(1 <= b.size <= 10 for b in group.values()))
            if raw >= 195:
                power = observation(group[0xE047], [125, 0, 0xFFFF], None)
                self.assertEqual(list(power["values"].values()), [1250 if raw < 197 else 125, 0, None])
                self.assertEqual(
                    list(observation(group[0xE041], [550] * 6, None)["values"].values()), [550] * 6
                )
        periods = blocks(170)[0xE026]
        row = observation(periods, [0, 0x173B, 0x1830, 0x073C, 0x0100, 0x7FFF, 1], None)
        self.assertEqual(list(row["values"].values()), ["00:00", "23:59", None, None, "01:00", None, 1])
        for fill in (0, 0x7FFF, 0xFFFF):
            row = observation(periods, [fill] * 7, None)
            self.assertNotIn("values", row)
            self.assertEqual(row["words"], [fill] * 7)

    def test_optional_native_counters_rtc_and_dc_evidence(self):
        group = blocks(204)
        vals = observation(group[0xF050], [0xFFFF, 1, 0xFFFF, 0x7FFF], None)["values"]
        self.assertEqual(list(vals.values()), [13107.1, None])  # 32-bit, low word first
        vals = observation(group[0xF040], [0x180B, 0x0712, 0x1938, 0, 0, 0], None)["values"]
        self.assertEqual(list(vals.values()), ["07.11. 18:25:56 · YY brut 24", None])
        for raw in (170, 196, 204):
            self.assertNotIn("values", dc_observations([0, 0, 0, 0], raw))
        words = [0xFFEC, 99, 300, 120]
        self.assertNotIn("values", dc_observations(words, 170))
        self.assertEqual(list(dc_observations(words, 196)["values"].values()), [-2.0])
        self.assertEqual(list(dc_observations(words, 204)["values"].values()), [-2.0, 99, 300, 120])
        self.assertNotIn("values", dc_observations([0, 99, 100, 101], 204))

    def test_survey_bounded_retries_replaces_failed_row_and_resets_on_revision_change(self):
        mb = Mock(last_read_exception=None)
        mb.read_registers.side_effect = [[36], [500], [800], None, [500], [0xFFFF], [36]]
        s = DiagnosticSurvey()
        s.select(None)
        for now in (1, 2, 3, 4, 12):
            s.step(mb, now, 10)
        self.assertEqual(
            mb.read_registers.call_args_list, [call(addr, 1) for addr in (0xE118, 0xE11F, 0xE120)]
        )
        self.assertEqual([next(iter(row["values"].values())) for row in s.rows.values()], [3.6, 500, 80.0])
        mb.last_read_exception = 2
        s.step(mb, 13, 10)
        self.assertIn("0x02", s.rows["E118"]["status"])
        self.assertNotIn("values", s.rows["E118"])
        self.assertNotIn("words", s.rows["E118"])
        s.select(204)
        self.assertEqual(s.rows, {})
        s.step(mb, 14, 10)
        self.assertEqual(mb.read_registers.call_args, call(0xE118, 1))
        mb.write_register.assert_not_called()
        mb.write_registers.assert_not_called()

    def test_poll_requires_opt_in_exact_profile_24v_and_read_mode(self):
        for enabled, model, nominal, editing, raw in [
            (False, 21, 24, False, 204),
            (True, 22, 24, False, 204),
            (True, 21, None, False, 204),
            (True, 21, 24, True, 204),
            (True, 21, 24, False, 107),
            (True, 21, 24, False, 204),
        ]:
            with self.subTest(enabled=enabled, model=model, nominal=nominal, editing=editing, raw=raw):
                mb, bridge = Mock(last_read_exception=None), Mock()
                mb.read_registers.side_effect = lambda a, n, r=raw: (
                    [r] if a == 0x001C else ([36] if a == 0xE118 else [0] * n)
                )
                bridge.panel.active_lease.return_value = "active" if editing else None
                bridge.wait_command.return_value = None
                polls = [
                    {
                        "battery_soc": 44,
                        "battery_voltage": 29.3,
                        "pv_voltage": 0,
                        "pv_to_grid_today_kwh": 12.5,
                        "pv_total_power": 99,
                        "_dc_variant": [0] * 4,
                    }
                    for _ in range(2)
                ]
                with (
                    patch.object(app, "read_product_info", return_value=PROFILE | {"model_code": model}),
                    patch.object(app, "read_fast", side_effect=polls + [None]) as fast,
                    patch.object(app, "read_panel", return_value={"bat_nominal_volt_v": nominal}),
                    patch.object(app, "read_lcd_thresholds", return_value={"bat_stop_soc_raw": 0x6405}),
                    patch.object(app, "read_slow", return_value={}),
                    patch.object(app, "GridImportMeter"),
                    patch.object(app, "BatteryEnergy"),
                    self.assertRaises(app.serial.SerialException),
                ):
                    app.poll_session(mb, bridge, app.DEFAULTS | {"read_extended_diagnostics": enabled})
                sample = bridge.publish.call_args.args[0]
                self.assertEqual([c.kwargs["recover_grid"] for c in fast.call_args_list], [False, model == 21, model == 21])
                allowed = enabled and model == 21 and nominal == 24 and not editing
                self.assertEqual(call(0xE118, 1) in mb.read_registers.call_args_list, allowed)
                self.assertEqual("E118" in sample.get("register_diagnostics", {}), allowed)
                self.assertEqual("pv_to_grid_today_kwh" in sample, model == 21 and raw == 204)
                self.assertNotIn("bat_dischg_stop_soc", sample)
                self.assertNotIn("_dc_variant", sample)
                self.assertEqual(
                    call(0xF900, 16) in mb.read_registers.call_args_list, model == 21 and raw == 204
                )
                mb.write_register.assert_not_called()
                mb.write_registers.assert_not_called()

    def test_new_entities_are_read_only_and_have_distinct_dimensions(self):
        client = Mock()
        app.publish_discovery(client, app.DEFAULTS, PROFILE)
        cfgs = {c.args[0]: json.loads(c.args[1]) for c in client.publish.call_args_list}
        for key, unit in [
            ("bus_voltage", "V"),
            ("grid_current", "A"),
            ("inverter_inductive_current", "A"),
            ("protocol_version", None),
        ]:
            cfg = cfgs[f"homeassistant/sensor/srne_{key}/config"]
            self.assertEqual(cfg.get("unit_of_measurement"), unit)
            self.assertNotIn("command_topic", cfg)
            self.assertEqual(cfg["entity_category"], "diagnostic")
            self.assertIn(key, cfg["value_template"])
        self.assertNotIn("schedule", app.MQTT_TARGET)


class EraseAndIndexTests(unittest.TestCase):
    def test_map_and_coverage_are_not_erase_permission(self):
        for raw, capacity, slots in [
            (None, None, 16),
            (0, None, 16),
            (0x7FFF, None, 16),
            (107, None, 16),
            (170, 16, 16),
            (180, 32, 32),
            (195, 32, 32),
            (196, 32, 32),
            (204, 32, 32),
        ]:
            mb = Mock(last_read_exception=None)
            record = [1, 0x180B, 0x0712, 0x1938] + list(range(12))
            mb.read_registers.side_effect = lambda a, n, rec=record: rec if a == 0xF800 else [0] * n
            h = app.FaultHistory(mb, protocol_raw=raw)
            d = h.refresh().state()
            self.assertEqual((d["fault_history_capacity"], mb.read_registers.call_count), (capacity, slots))
            self.assertEqual(d["fault_history"][0]["snapshot_words"], list(range(12)))
            self.assertEqual(d.get("fault_count"), None if capacity is None else 1)
            self.assertEqual("latest_fault_desc" in d, capacity is not None)
            self.assertIsNotNone(clear_blocked(raw, "disabled"))
            self.assertIn("Nu am scris", h.clear(lambda: True, Mock()))
            self.assertEqual(mb.read_registers.call_count, slots)
            mb.write_register.assert_not_called()
            mb.write_registers.assert_not_called()
        for choice in ("v1_7", "v1_96", "v2_04"):
            self.assertIsNotNone(clear_blocked(0, choice))
        self.assertIsNotNone(clear_blocked(107, "v1_7"))
        self.assertIsNotNone(clear_blocked(195, "v1_96"))
        self.assertIsNotNone(clear_blocked(204, "v1_96"))
        self.assertIsNone(clear_blocked(204, "v2_04"))

    def test_revision_or_lease_changed_at_live_recheck_no_write(self):
        for raw, ok in [(196, True), (None, True), (170, False)]:
            mb = Mock(last_read_exception=None)

            def read(addr, n, r=raw):
                if addr == 0x001C:
                    return [r] if r is not None else None
                return [1 if addr == 0xF830 else 0] + [0] * 15

            mb.read_registers.side_effect = read
            h = app.FaultHistory(mb, protocol_raw=170, clear_map="v1_7")
            self.assertIn("nu am scris", h.clear(Mock(side_effect=[True, ok]), Mock()))
            self.assertEqual(mb.read_registers.call_args_list[-1], call(0x001C, 1))
            mb.write_register.assert_not_called()
            mb.write_registers.assert_not_called()

    def test_clear_stats_remains_a_separate_service_never_a_fallback(self):
        for raw in (None, 170, 107, 196, 204):
            mb, bridge = Mock(), Mock()
            bridge.permits.return_value = True
            mb.read_registers.return_value = [raw] if raw is not None else None
            app.perform_command(mb, bridge, app.Request("clear_stats", 1, 0, 100), None)
            mb.read_registers.assert_called_once_with(0x001C, 1)
            if raw in (196, 204):
                mb.write_register.assert_called_once_with(0xDF02, 0xBB)
            else:
                mb.write_register.assert_not_called()
            mb.write_registers.assert_not_called()
        for cmd in (
            "clear_stats",
            "0x79",
            "factory_reset",
            "arc_fault_clear",
            "set_register",
            "sleep",
            "generator",
        ):
            with self.assertRaises(ValueError):
                app.command_value(cmd, "1", app.DEFAULTS)

    def test_saved_cumulative_index_suspends_and_resumes_without_switching_sources(self):
        with TemporaryDirectory() as tmp:
            meter = app.GridImportMeter(Path(tmp))
            data = PROFILE | {
                "timestamp": "2026-11-29T12:00:00",
                "rtc_day": "24-11-29",
                "battery_v_ref_v": 28,
                "grid_charge_today_ah": 1,
                "grid_load_today_kwh": 0.1,
            }

            def sample(raw, read, now, **fields):
                d = data | {"protocol_version_raw": raw} | fields
                meter.apply(d, read, now=now)
                return d

            sample(196, lambda: [90, 0, 50, 0], 0)
            first = sample(196, lambda: [91, 0, 55, 0], 3600)
            self.assertEqual(first["neighbor_import_total_kwh"], 0.528)
            (path,) = Path(tmp).glob("ac-in-meter-*.json")
            before = path.read_bytes()
            for raw in (0, None, 170, 107, 0xFFFF):
                meter = app.GridImportMeter(Path(tmp))
                read = Mock(side_effect=AssertionError("no ambiguous F046 read"))
                d = sample(raw, read, 3700, battery_v_ref_v=None)  # use this index's saved reference
                self.assertNotIn("neighbor_import_total_kwh", d)
                self.assertIn("suspendat", d["neighbor_meter_status"])
                self.assertEqual(d["grid_import_today_est_kwh"], 0.128)
                self.assertEqual(d["neighbor_meter_since"], first["neighbor_meter_since"])
                self.assertEqual(path.read_bytes(), before)
            final = sample(204, lambda: [92, 0, 58, 0], 7200)
            self.assertEqual(final["neighbor_import_total_kwh"], 0.856)
            self.assertEqual(final["neighbor_meter_since"], first["neighbor_meter_since"])
        with TemporaryDirectory() as tmp:
            meter = app.GridImportMeter(Path(tmp))
            read = Mock(side_effect=AssertionError("stay on verified daily counters"))
            self.assertIn("zilnice", sample(170, read, 0)["neighbor_meter_status"])
            self.assertIn("zilnice", sample(204, read, 3600)["neighbor_meter_status"])
            read.assert_not_called()


if __name__ == "__main__":
    unittest.main()
