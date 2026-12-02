"""Opt-in local AC-in rebuild. Counts in fixtures: (Ah from AC, tenths of grid-to-load kWh)."""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ha-srne-modbus" / "app"))
import inverter_mqtt as app
from grid_history import WEEK_DAYS, day_distance
from grid_meter import GridImportMeter

# The two AC series in the field screenshots, yesterday first. PV's 1.7 kWh
# today and the duplicate picture of the charging series are NOT import.
FIELD = [(0, 0), (0, 1), (2, 0), (0, 0), (0, 0), (0, 0), (0, 0)]
DAY = "26-12-01"


def readings(day=DAY, days=FIELD, today=(4, 0), **fields):
    d = dict(
        serial_number="SIM-AC",
        rtc_day=day,
        rtc_year_base=2000,
        protocol_version_raw=0,
        battery_v_ref_v=27.9,
        battery_voltage=29,
        timestamp="2026-12-01T22:52:00",
        pv_energy_today_kwh=1.7,
        load_energy_total_kwh=12345,
    )
    for key, (ah, ticks) in zip((*WEEK_DAYS, "today"), (*days, today)):
        if ah is not None:
            d[f"grid_charge_{key}_ah"] = ah
        if ticks is not None:
            d[f"grid_load_{key}_kwh"] = ticks / 10
    return d | fields


class RebuildTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.meter = GridImportMeter(self.folder)
        self.forbidden = Mock(side_effect=AssertionError("must not probe F046 or another source"))

    def apply(self, data=None, at=20000, **opts):
        data = readings() if data is None else data.copy()
        opts = {"rebuild": True, "history_day": data["rtc_day"], **opts}
        self.meter.apply(data, self.forbidden, now=at, **opts)
        return data

    def legacy(self, load_ticks):
        for t, word in [(0, 100), (7200, 100 + load_ticks)]:
            d = readings(protocol_version_raw=196)
            self.meter.apply(d, lambda: [30, 0, word, 0], now=t)
        (path,) = self.folder.glob("*.json")
        return path, path.read_bytes()

    def test_field_preview_and_explicit_rebuild_of_suspended_meter_once(self):
        original, before = self.legacy(1)
        preview = self.apply(rebuild=False)
        self.assertIn("suspendat", preview["neighbor_meter_status"])
        self.assertEqual(preview["neighbor_rebuild_preview_kwh"], 0.267)
        self.assertEqual(preview["neighbor_saved_index_kwh"], 0.1)
        self.assertNotIn("neighbor_import_total_kwh", preview)
        first = self.apply(readings(battery_v_ref_v=None), offset_kwh=12.5)
        self.assertEqual(
            (first["neighbor_load_kwh"], first["neighbor_charge_ah"], first["neighbor_charge_kwh"]),
            (0.1, 6, 0.167),
        )
        self.assertEqual(
            first["neighbor_import_total_kwh"], 12.767
        )  # not +0.1 legacy; not the sum of rounded days
        self.assertEqual(first["neighbor_meter_vref_v"], 27.9)
        self.assertEqual(first["neighbor_meter_offset_kwh"], 12.5)
        self.assertEqual(original.read_bytes(), before)
        (path,) = self.folder.glob("*.history.json")
        self.assertEqual(
            json.loads(path.read_bytes())["last_ah"], 4
        )  # checkpoint is today, NOT the whole 6 Ah
        self.meter = GridImportMeter(self.folder)
        with patch("grid_meter.save_index", side_effect=AssertionError("no flash write on idle")):
            for enabled, offset in [(True, 12.5), (False, 0), (True, 99)]:
                d = self.apply(
                    readings(protocol_version_raw=204, battery_v_ref_v=31),
                    at=20030,
                    rebuild=enabled,
                    offset_kwh=offset,
                    history_day=None,
                )
                self.assertEqual(
                    (d["neighbor_import_total_kwh"], d["neighbor_meter_offset_kwh"]), (12.767, 12.5)
                )
                self.assertEqual(d["neighbor_meter_since"], first["neighbor_meter_since"])
        more = self.apply(readings(today=(5, 1), battery_voltage=31), at=20060, rebuild=False)
        self.assertEqual(more["neighbor_conversion_v"], 30)  # only one NEW Ah uses interval voltage
        self.assertEqual(more["neighbor_import_total_kwh"], 12.897)
        self.assertEqual(original.read_bytes(), before)
        self.forbidden.assert_not_called()

    def test_charger_efficiency_in_preview_seed_and_new_ah_after_restart(self):
        self.legacy(1)  # suspended old index, not an additional load or offset
        opts = dict(offset_kwh=12.5, efficiency_pct=90)
        preview = self.apply(rebuild=False, **opts)
        self.assertNotIn("neighbor_import_total_kwh", preview)
        # Six Ah at 27.9 V = 167.4 Wh DC = 186 Wh AC. Neither the 0.1 kWh
        # direct load nor the 12.5 kWh offset goes through the charger.
        self.assertEqual(preview["neighbor_rebuild_preview_kwh"], 12.786)
        self.assertEqual(preview["grid_import_today_est_kwh"], 0.124)  # 4 Ah today
        built = self.apply(**opts)
        self.assertEqual(built["neighbor_import_total_kwh"], preview["neighbor_rebuild_preview_kwh"])
        self.assertEqual((built["neighbor_charge_kwh"], built["neighbor_load_kwh"]), (0.186, 0.1))
        self.meter = GridImportMeter(self.folder)
        with patch("grid_meter.save_index", side_effect=AssertionError("no rewrite on config change")):
            idle = self.apply(at=20030, efficiency_pct=75, rebuild=False, history_day=None)
        self.assertEqual(idle["neighbor_import_total_kwh"], 12.786)
        self.assertEqual(idle["grid_import_today_est_kwh"], 0.149)  # separate, current estimate
        self.assertEqual(idle["ac_charger_efficiency_pct"], 75)
        more = self.apply(readings(today=(5, 1), battery_voltage=31), at=20060, efficiency_pct=75)
        # One new Ah at the sampled mean of 30 V adds 40 Wh AC, plus 0.1 kWh to load.
        self.assertEqual((more["neighbor_conversion_v"], more["neighbor_charge_kwh"]), (30, 0.226))
        self.assertEqual(more["neighbor_import_total_kwh"], 12.926)

    def test_incomplete_stale_invalid_and_real_zero(self):
        for fields, history_day, missing in [
            ({"grid_load_7d_ago_kwh": None}, DAY, "6/7"),
            ({"grid_charge_2d_ago_ah": 0xFFFF}, DAY, "6/7"),
            ({"grid_load_3d_ago_kwh": 0.15}, DAY, "6/7"),
            ({"grid_load_yesterday_kwh": float("nan")}, DAY, "6/7"),
            ({}, "26-11-30", "0/7"),
            ({"grid_charge_today_ah": None}, DAY, "F03C"),
            ({"grid_charge_today_ah": 0x7FFF}, DAY, "F03C"),
            ({"grid_load_today_kwh": 6553.5}, DAY, "F03D"),
            ({"grid_load_today_kwh": None}, DAY, "F03D"),
            ({"rtc_day": None}, DAY, "RTC"),
            ({"battery_v_ref_v": None}, DAY, "Vref"),
            ({"battery_v_ref_v": float("inf")}, DAY, "Vref"),
        ]:
            with self.subTest(fields=fields):
                d = self.apply(readings(**fields), history_day=history_day)
                self.assertIn(missing, d["neighbor_meter_status"])
                self.assertNotIn("neighbor_import_total_kwh", d)
                self.assertNotIn("neighbor_rebuild_preview_kwh", d)
                self.assertFalse(list(self.folder.iterdir()))
        d = self.apply(readings(days=[(0, 0)] * 7, today=(0, 0)))
        self.assertEqual(d["neighbor_import_total_kwh"], 0)
        self.assertEqual(d["neighbor_meter_offset_kwh"], 0)

    def test_no_backwards_reset_or_addition_to_legacy_statistic(self):
        original, before = self.legacy(20)
        for option in (0, 1.5):
            d = self.apply(readings(protocol_version_raw=196), offset_kwh=option)
            self.assertIn("sub cel salvat", d["neighbor_meter_status"])
            self.assertEqual(d["neighbor_saved_index_kwh"], 2)
            self.assertNotIn("neighbor_import_total_kwh", d)
            self.assertEqual(list(self.folder.iterdir()), [original])
            self.assertEqual(original.read_bytes(), before)
        self.assertEqual(self.apply(offset_kwh=2)["neighbor_import_total_kwh"], 2.267)

    def test_existing_daily_deltas_are_replaced_not_counted_again(self):
        self.apply(readings(today=(1, 0)), at=100, rebuild=False)
        prior = self.apply(at=4600, rebuild=False, mode="fixed")
        self.assertEqual(prior["neighbor_import_total_kwh"], 0.084)
        self.assertEqual(prior["neighbor_saved_index_kwh"], 0.084)
        (original,) = self.folder.glob("*.json")
        before = original.read_bytes()
        self.meter = GridImportMeter(self.folder)
        rollback = self.apply(readings("26-11-30"))
        self.assertNotIn("neighbor_import_total_kwh", rollback)
        self.assertIn("trecut", rollback["neighbor_meter_status"])
        d = self.apply()
        self.assertEqual(d["neighbor_import_total_kwh"], 0.267)
        self.assertEqual(original.read_bytes(), before)

    def test_midnight_only_uncounted_tail_plus_new_today_not_a_rolling_total(self):
        self.apply()
        self.apply(readings(today=(5, 1)), at=20060, mode="fixed")
        # Oldest slots need not be readable after seeding. Yesterday ended
        # at 7 Ah/0.3 kWh, of which 5 Ah/0.1 kWh are already in the index.
        day = readings("26-12-02", days=[(7, 3)] + [(None, None)] * 6, today=(2, 1), battery_voltage=32)
        (path,) = self.folder.glob("*.history.json")
        before = path.read_bytes()
        for bad, tag in [
            ({"grid_charge_yesterday_ah": None}, "26-12-02"),
            ({}, DAY),
            ({"grid_charge_yesterday_ah": 4}, "26-12-02"),
        ]:
            self.assertNotIn("neighbor_import_total_kwh", self.apply(day | bad, at=26000, history_day=tag))
            self.assertEqual(path.read_bytes(), before)
        self.meter = GridImportMeter(self.folder)
        d = self.apply(day, at=26000, rebuild=False)
        self.assertEqual(
            (d["neighbor_charge_ah"], d["neighbor_load_kwh"], d["neighbor_import_total_kwh"]),
            (11, 0.5, 0.807),
        )
        self.assertEqual(d["neighbor_conversion_v"], 27.9)
        again = self.apply(day, at=26060, history_day=None)
        self.assertEqual(again["neighbor_import_total_kwh"], 0.807)

    def test_seven_day_gap_reconciled_longer_gap_adds_only_disjoint_visible_days(self):
        for gap, expected in [(7, (2 + 7 * 5 + 2, 1 + 7 * 2 + 1)), (8, (6 + 7 * 5 + 2, 1 + 7 * 2 + 1))]:
            with self.subTest(gap=gap), TemporaryDirectory() as tmp:
                self.meter = GridImportMeter(Path(tmp))
                self.apply()
                self.meter = GridImportMeter(Path(tmp))
                d = self.apply(readings(f"26-12-{gap + 1:02}", [(5, 2)] * 7, (2, 1)), at=20000 + gap * 86400)
                self.assertEqual(
                    (d["neighbor_charge_ah"], d["neighbor_load_kwh"]), (expected[0], expected[1] / 10)
                )
                self.assertEqual("omis" in d["neighbor_meter_status"], gap > 7)

    def test_no_duplicate_on_rtc_correction_counter_regression_or_implausible_delta(self):
        self.apply()
        (path,) = self.folder.glob("*.history.json")
        before = path.read_bytes()
        for d in [
            readings("26-11-30"),
            readings("28-12-01"),
            readings(today=(0, 0)),
            readings(today=(2000, 1000)),
        ]:
            self.assertNotIn("neighbor_import_total_kwh", self.apply(d, at=20030))
            self.assertEqual(path.read_bytes(), before)
        self.assertEqual(self.apply(at=20100)["neighbor_import_total_kwh"], 0.267)
        for base, delta in [(2000, 2), (2002, 1)]:
            self.assertEqual(day_distance("24-02-28", "24-03-01", base), delta)
        with self.assertRaisesRegex(ValueError, "ambiguă"):
            day_distance("24-02-28", "24-03-01", None)
        self.assertEqual(day_distance("25-12-31", "26-01-01", None), 1)

    def test_failed_save_corruption_and_different_serial_do_not_reseed(self):
        original, before = self.legacy(0)
        with (
            patch("grid_meter.save_index", side_effect=OSError("full")),
            self.assertLogs("grid_meter", level="ERROR"),
        ):
            d = self.apply()
            self.assertNotIn("neighbor_import_total_kwh", d)
            self.assertEqual(list(self.folder.iterdir()), [original])
        self.apply()
        (path,) = self.folder.glob("*.history.json")
        saved = path.read_bytes()
        with (
            patch("grid_meter.save_index", side_effect=OSError("full")),
            self.assertLogs("grid_meter", level="ERROR"),
        ):
            self.assertNotIn("neighbor_import_total_kwh", self.apply(readings(today=(5, 1)), at=20100))
        self.assertEqual(path.read_bytes(), saved)
        self.assertEqual(
            self.apply(readings(today=(5, 1)), at=20100, mode="fixed")["neighbor_import_total_kwh"], 0.395
        )
        corrupt = json.loads(saved) | {"offset_kwh": -1}
        path.write_text(json.dumps(corrupt))
        self.meter = GridImportMeter(self.folder)
        with self.assertLogs("grid_meter", level="ERROR"):
            d = self.apply()
        self.assertNotIn("neighbor_import_total_kwh", d)
        self.assertEqual(json.loads(path.read_text()), corrupt)
        self.assertEqual(original.read_bytes(), before)
        d = self.apply(readings(serial_number="OTHER"), rebuild=False, offset_kwh=100)
        self.assertEqual(d["neighbor_import_total_kwh"], 0)
        self.assertNotIn("neighbor_meter_offset_kwh", d)

    def test_fast_poll_straddling_midnight_does_not_date_new_words_to_yesterday(self):
        for second, elapsed, expected in [
            (57, 0.5, (4, 0.1)),
            (57, 2.1, (None, None)),
            (59, 0.01, (None, None)),
        ]:
            with self.subTest(second=second, elapsed=elapsed):
                mb = Mock()

                def read(reg, n):
                    if reg == 0x0204:
                        return [0] * 8 + [0x1A0C, 0x0117, (59 << 8) + second] + [0] * 20
                    if reg == 0xF03C:
                        return [4, 1, 0, 0, 0, 0]
                    return [0] * n

                mb.read_registers.side_effect = read
                # No extra midnight probe: use only elapsed time between the
                # FC03 RTC request and receiving this poll's daily words.
                with (
                    patch.object(app.time, "sleep"),
                    patch.object(app.time, "monotonic", side_effect=[10, 10, 10 + elapsed]),
                ):
                    data = app.read_fast(mb, year_base=2000)
                self.assertEqual(data["rtc_day"], DAY)
                self.assertEqual(
                    (data.get("grid_charge_today_ah"), data.get("grid_load_today_kwh")), expected
                )
                mb.write_register.assert_not_called()

    def test_serial_poll_to_mqtt_rebuild_uses_only_ac_history_for_its_own_rtc_day(self):
        n = 0
        samples = []
        profile = dict(serial_number="SIM-AC", model_code=21, fw_app_version=6.64, fw_boot_version=2.01)

        # Register responses based on the screenshots; no equipment, writable
        # session or real broker. Exercise real read_fast, read_slow and publish.
        def read(reg, count):
            self.assertNotEqual(reg, 0xF046)
            if reg == 0x001C:
                return [0]
            if reg == 0x0100:
                return [41, 293] + [0] * 13
            if reg == 0x0204 and count == 31:
                return [0] * 8 + [0x1A0C, 0x0116 if n < 2 else 0x0200, 0] + [0] * 20
            if (reg, count) == (0xF015, 7):
                return [0, 0, 2, 0, 0, 0, 0] if n < 2 else [4, 0, 0, 2, 0, 0, 0]
            if (reg, count) == (0xF023, 7):
                return [0, 1, 0, 0, 0, 0, 0] if n < 2 else [0, 0, 1, 0, 0, 0, 0]
            if reg == 0xF03C:
                return ([4, 0] if n < 2 else [1, 1]) + [0] * 4
            if (reg, count) == (0xF034, 8):
                return [100, 0, 200, 0, 345, 0, 678, 0]  # all-source DC, PV and load, no charger correction
            if reg in (0xF000, 0xF007, 0xF00E, 0xF01C):
                return [200] * count  # catching accidental use of even one other history series
            if reg == 0xE000:
                return [0, 50, 100, 24, 9]
            if reg == 0xE005:
                return [0xFFFF] * 4 + [158] + [0xFFFF] * 3 + [121, 0xFFFF]
            return [0xFFFF] * count

        def next_sample(_):
            nonlocal n
            samples.append(
                json.loads(
                    [c for c in bridge.client.publish.call_args_list if c.args[0] == "srne/state"][-1].args[1]
                )
            )
            n += 1
            if n == 4:
                raise StopIteration

        mb = Mock(last_read_exception=None)
        mb.read_registers.side_effect = read
        cfg = app.DEFAULTS | dict(
            write_lock=True,
            ac_import_rebuild_from_history=True,
            ac_import_offset_kwh=10.0,
            ac_charger_efficiency_pct=90,
        )
        self.enterContext(patch.object(app.mqtt, "Client"))
        bridge = app.MqttBridge(cfg)
        bridge.client.is_connected.return_value = True
        bridge.wait_command = next_sample
        with (
            patch.object(app, "read_product_info", return_value=profile),
            patch.object(app.time, "sleep"),
            patch.object(app, "BatteryEnergy", return_value=app.BatteryEnergy(self.folder)),
            patch.object(app, "GridImportMeter", return_value=self.meter),
            self.assertRaises(StopIteration),
        ):
            app.poll_session(mb, bridge, cfg)
        self.assertEqual([d.get("neighbor_import_total_kwh") for d in samples], [None, 10.286, None, 10.417])
        state = samples[-1]
        self.assertEqual(
            (state["grid_charge_today_est_kwh"], state["grid_import_today_est_kwh"]), (0.031, 0.131)
        )
        self.assertEqual(
            (state["battery_charge_total_kwh"], state["battery_discharge_total_kwh"]), (2.79, 5.58)
        )
        self.assertEqual((state["pv_energy_total_kwh"], state["load_energy_total_kwh"]), (34.5, 67.8))
        self.assertEqual(mb.read_registers.call_args_list.count(call(0xF015, 7)), 2)
        self.assertEqual(mb.read_registers.call_args_list.count(call(0xF023, 7)), 2)
        self.assertEqual(samples[-1]["neighbor_meter_offset_kwh"], 10)
        self.assertFalse(bridge.snapshot()["can_unlock"])
        mb.write_register.assert_not_called()
        mb.write_registers.assert_not_called()
        mb.sync_rtc.assert_not_called()

    def test_config_validates_import_options_even_with_rebuild_disabled(self):
        path = self.folder / "options.json"
        for key, invalid in [
            ("ac_import_rebuild_from_history", [1, "true", None]),
            ("ac_charger_efficiency_pct", [True, "90", None, -1, 0, 0.9, 100.01, float("nan"), float("inf")]),
            ("ac_import_offset_kwh", [-1, True, "12,5", None, float("nan"), float("inf"), 1_000_000_001]),
        ]:
            for value in invalid:
                with self.subTest(key=key, value=value):
                    path.write_text(json.dumps({"serial_port": "sim", key: value}))
                    with self.assertRaisesRegex(ValueError, key):
                        app.load_config(path)
        path.write_text(
            json.dumps(
                {"serial_port": "sim", "ac_import_offset_kwh": 12.5, "ac_import_rebuild_from_history": True}
            )
        )
        self.assertEqual(app.load_config(path)["ac_import_offset_kwh"], 12.5)


if __name__ == "__main__":
    unittest.main()
