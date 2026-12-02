"""Field regressions from IPOWER-NT-SMX-II.md. Selected words only, no captures or device IDs."""

import json
import sys
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ha-srne-modbus" / "app"))
import inverter_mqtt as app
import settings_csv

PROFILE = {
    "serial_number": "SIM",
    "model_code": 21,
    "fw_app_version": 6.64,
    "fw_boot_version": 2.01,
}


class CaptureTests(unittest.TestCase):
    def test_configure_wire_units_not_vendor_csv_widgets(self):
        words = {
            0xE001: 50,
            0xE003: 24,
            0xE004: 9,
            0xE008: 156,
            0xE009: 158,
            0xE00A: 155,
            0xE01B: 135,
            0xE022: 147,
            0xE205: 250,
            0xE20A: 780,
            0xE214: 0,
            0xE215: 0x7FFF,
            0xE21B: 7,
        }
        mb = Mock(last_read_exception=None)
        mb.read_registers.side_effect = lambda addr, size: [
            words.get(r, 0xFFFF) for r in range(addr, addr + size)
        ]
        data = PROFILE | app.read_panel(mb)
        data.update(app.read_lcd_thresholds(mb, data))
        data.update(app.read_bms_state(mb, app.BLOCKS, [0] * 4))
        self.assertEqual(
            [data[k] for k in ("max_chg_current_a", "line_chg_limit_a", "bat_pv_chg_max_a")],
            [78, 25, 5],
        )
        self.assertEqual(app.parse_p01_dc([44, 293, 42])["battery_current"], 4.2)
        expected = {"04": 27, "05": 29.4, "09": 31.2, "11": 31.6, "37": 31}
        for nr, value in expected.items():
            self.assertEqual(data[app.LCD_BY_NUMBER[nr].field], value)
            self.assertEqual(float(settings_csv.fields(nr, data, app.DEFAULTS)[2]), value)
        self.assertEqual(data["bms_reads"]["32"]["raw"], 32767)
        self.assertEqual((data["bms_link"], data["bms_protocol_name"]), ("unknown", "SRNE/WOW"))
        self.assertEqual(settings_csv.fields("32", data, app.DEFAULTS)[2], "")
        with self.assertRaisesRegex(ValueError, "iPower NT"):
            settings_csv.preview_csv(
                "\ufeffsequence;*Address;Name;*Value\n32;0xE215;BMS enable;0",
                data,
                app.DEFAULTS,
            )
        mb.write_register.assert_not_called()
        mb.write_registers.assert_not_called()

    def test_daily_ac_in_recovers_only_missing_words_as_ipower_reads_them(self):
        # Capture: F03C × 1 -> 0 Ah, F03D × 1 -> 1 (0.1 kWh).
        # Missing/partial grouped reads below are simulated, not field diagnoses.
        for recover, group, singles, calls, ah, kwh in (
            (True, None, [[0], [1]], [0xF03C, 0xF03D], 0, 0.1),
            (True, [0, 0xFFFF, 89, 5, 0, 0], [[1]], [0xF03D], 0, 0.1),
            (True, [0x7FFF, 0, 89, 5, 0, 0], [[4]], [0xF03C], 4, 0),
            (True, [0, 0, 89, 5, 0, 0], [], [], 0, 0),
            (True, None, [[0xFFFF], None], [0xF03C, 0xF03D], None, None),
            (False, None, [], [], None, None),
        ):
            with self.subTest(recover=recover, group=group, singles=singles):
                mb = Mock()
                mb.read_registers.side_effect = [group, *singles]
                data = app.read_work_today(mb, recover)
                self.assertEqual((data.get("grid_charge_today_ah"), data.get("grid_load_today_kwh")), (ah, kwh))
                self.assertEqual(data.get("inv_work_today_min"), group[2] if group else None)
                self.assertEqual(mb.read_registers.call_args_list, [call(0xF03C, 6), *(call(a, 1) for a in calls)])
                mb.write_register.assert_not_called()
                mb.write_registers.assert_not_called()

    def test_week_has_six_separate_relative_series_and_unscaled_hours(self):
        blocks = {
            0xF000: [9, 3, 0, 7, 1, 6, 6],
            0xF007: [41, 13, 2, 32, 7, 40, 38],
            0xF00E: [42, 41, 21, 17, 16, 15, 16],
            0xF015: [2, 0, 0, 0, 0, 0, 0],
            0xF01C: [13, 11, 3, 3, 3, 3, 3],
            0xF023: [0] * 7,
            0xF04A: [12870, 43],
        }
        mb = Mock()
        mb.read_registers.side_effect = lambda addr, n: blocks[addr]
        with patch.object(app.time, "sleep"):
            data = app.read_slow(mb)
            self.assertEqual(
                mb.read_registers.call_args_list,
                [call(r, 2 if r == 0xF04A else 7) for r in blocks],
            )
            self.assertEqual(len(data), 6 * 7 + 2)
            self.assertEqual(
                [
                    data[k]
                    for k in (
                        "pv_energy_yesterday_kwh",
                        "pv_energy_7d_ago_kwh",
                        "bat_chg_yesterday_ah",
                        "bat_dischg_yesterday_ah",
                        "grid_charge_yesterday_ah",
                        "load_energy_yesterday_kwh",
                        "grid_load_yesterday_kwh",
                        "inv_work_total_h",
                        "grid_work_total_h",
                    )
                ],
                [0.9, 0.6, 41, 42, 2, 1.3, 0, 12870, 43],
            )
            blocks.update(
                {
                    0xF000: None,
                    0xF015: [2] * 6,
                    0xF023: [1, 0, 0x7FFF, 0xFFFF, 0, 0, 0],
                    0xF04A: [0x7FFF, 43],
                }
            )
            data = app.read_slow(mb)
        for missing in (
            "pv_energy_yesterday_kwh",
            "grid_charge_yesterday_ah",
            "grid_load_3d_ago_kwh",
            "grid_load_4d_ago_kwh",
            "inv_work_total_h",
        ):
            self.assertNotIn(missing, data)
        self.assertEqual((data["grid_load_yesterday_kwh"], data["grid_load_2d_ago_kwh"]), (0.1, 0))
        mb.write_register.assert_not_called()
        mb.write_registers.assert_not_called()

    def test_rtc_day_change_discards_yesterday_cache_even_before_slow_interval(self):
        mb, bridge = Mock(last_read_exception=None), Mock()
        mb.read_registers.return_value = None
        bridge.wait_command.return_value = bridge.panel.active_lease.return_value = None
        snapshots = []
        bridge.publish.side_effect = lambda d, info: snapshots.append(d.copy())
        days = ("24-11-29", "24-11-29", "24-11-30", "24-11-30")
        polls = [
            dict(rtc_day=day, rtc_datetime=None, battery_soc=44, battery_voltage=29.3, pv_voltage=0)
            for day in days
        ]
        with (
            patch.object(app, "read_product_info", return_value=PROFILE),
            patch.object(app, "read_fast", side_effect=polls + [None]),
            patch.object(app, "read_panel", return_value={}),
            patch.object(app, "read_bms_state", return_value={"bms_loop_status": None}),
            patch.object(app, "read_lcd_thresholds", return_value={}),
            patch.object(
                app,
                "read_slow",
                side_effect=[{"pv_energy_yesterday_kwh": 0.9}, {"pv_energy_yesterday_kwh": 2.2}],
            ) as read,
            patch.object(app, "GridImportMeter"),
            patch.object(app, "BatteryEnergy"),
            self.assertRaises(app.serial.SerialException),
        ):
            app.poll_session(mb, bridge, app.DEFAULTS)
        self.assertEqual(read.call_count, 2)
        self.assertEqual([d.get("pv_energy_yesterday_kwh") for d in snapshots], [None, 0.9, None, 2.2])
        mb.sync_rtc.assert_not_called()

    def test_live_rtc_p10_and_csv_do_not_assign_a_year_until_a_base_is_chosen(self):
        rtc = [0x180B, 0x1D13, 0x2F0D]
        captured = [0x180B, 0x0712, 0x1938]
        block = [0] * 31
        block[8:11] = rtc
        for mode, year in (("unconfirmed", None), ("base_2002", 2026), ("base_2000", 2024)):
            with self.subTest(mode=mode):
                base = app.YEAR_BASES[mode]
                sample = app.parse_p02_old_temps(block, base)
                self.assertEqual((sample["rtc_words"], sample["rtc_day"]), (rtc, "24-11-29"))
                self.assertEqual(sample["rtc_raw_time"], "29.11. 19:47:13 · YY brut 24")
                expected = f"{year}-11-29T19:47:13" if year else None
                self.assertEqual(sample["rtc_datetime"], expected)
                row = settings_csv.fields("39", sample | {"rtc_year_base": base}, app.DEFAULTS)
                self.assertEqual(row[2], expected or sample["rtc_raw_time"])
                self.assertIn("180B / 1D13 / 2F0D", row[3])
                mb = Mock(last_read_exception=None)
                # Previous year, last month, in slot 0. Invalid date in slot 2 is still a fault.
                records = [[4, 0x170C, 0x1F00, 0], [1, *captured], [31, 0x1802, 0x1E00, 0]]
                mb.read_registers.side_effect = [r + [0] * 12 for r in records] + [[0] * 16] * 29
                # Synthetic complete 32-slot map for ordering; 001C was NOT in the captures.
                history = app.FaultHistory(mb, base, protocol_raw=196).refresh().state()
                latest, older, invalid = history["fault_history"]
                self.assertEqual([latest["code"], older["code"], invalid["code"]], [1, 4, 31])
                self.assertEqual(history["fault_count"], 3)
                self.assertEqual(history["latest_fault_desc"], latest["desc"])
                self.assertEqual(
                    (latest["rtc_words"], latest["time_raw"]), (captured, "07.11. 18:25:56 · YY brut 24")
                )
                self.assertIsNone(invalid["time_raw"])
                self.assertEqual(invalid["rtc_words"], records[2][1:4])
                if year:
                    self.assertEqual(latest["time"], f"{year}-11-07 18:25:56")
                    self.assertEqual(history["latest_fault_time"], latest["time"])
                    self.assertEqual(older["time"], f"{year - 1}-12-31 00:00:00")
                else:
                    self.assertTrue(all(r["time"] is None for r in history["fault_history"]))
                    self.assertNotIn("latest_fault_time", history)
                mb.write_register.assert_not_called()
                mb.write_registers.assert_not_called()
        self.assertFalse(app.active_faults(block[:4])["fault_active"])

    def test_raw_clock_validation_does_not_guess_a_base_even_on_leap_days(self):
        for invalid in (
            None,
            [],
            [1, 2],
            [0xFF0B, 0x1D13, 0x2F0D],
            [0x180B, 0x1D18, 0],
            [0x180B, 0x1D00, 60],
            [0x1802, 0x1E13, 0],
            [0xFFFF] * 3,
        ):
            self.assertIsNone(app.decode_clock(invalid))
        for word, valid, invalid, year in [(0x1802, 2000, 2002, 2024), (0x1602, 2002, 2000, 2024)]:
            leap = [word, 0x1D00, 0]
            self.assertIsNone(app.decode_clock(leap).when)
            self.assertEqual(app.decode_clock(leap, valid).when, datetime(year, 2, 29))
            self.assertIsNone(app.decode_clock(leap, invalid))
        leap = [0x1702, 0x1D00, 0]
        self.assertIsNone(app.decode_clock(leap).when)  # unknown epoch: no conclusion about the year
        self.assertIsNone(app.decode_clock(leap, 2002))
        self.assertIsNone(app.decode_clock(leap, 2000))

    def test_unconfirmed_config_refuses_manual_and_mqtt_sync_even_in_rw(self):
        with TemporaryDirectory() as tmp:
            p = Path(tmp) / "options.json"
            p.write_text(json.dumps({"serial_port": "sim", "read_only": False}))
            cfg = app.load_config(p)
            self.assertEqual(cfg["rtc_year_mode"], "unconfirmed")
            for invalid in (2026, [], None, "auto", "2024"):
                p.write_text(json.dumps({"serial_port": "sim", "rtc_year_mode": invalid}))
                with self.assertRaisesRegex(ValueError, "rtc_year_mode"):
                    app.load_config(p)
        mb = app.ModbusRTU("sim", read_only=False)
        bridge = Mock(cfg=cfg)
        bridge.permits.return_value = True
        for source in ("mqtt", "panel"):
            with self.assertRaisesRegex(ValueError, "An RTC neconfirmat"):
                app.command_value("sync_clock", "1", cfg, source=source)
        with patch.object(mb, "read_registers") as read, patch.object(mb, "write_registers") as write:
            app.perform_command(mb, bridge, app.Request("sync_clock", 1, 0, 15), None)
            self.assertIn("An RTC neconfirmat", bridge.report.call_args.args[0])
            read.assert_not_called()
            write.assert_not_called()
        with self.assertRaisesRegex(ValueError, "neconfirmat"):
            app.encode_clock(datetime(2026, 11, 29), None)

    def test_manual_sync_uses_only_chosen_base_and_requires_readback(self):
        now = datetime(2026, 11, 29, 19, 47, 13)
        for base, first_word in ((2002, 0x180B), (2000, 0x1A0B)):
            mb = app.ModbusRTU("sim", read_only=False)
            target = [first_word, 0x1D13, 0x2F0D]  # independent expected wire bytes
            old = [0x170B, *target[1:]]
            with (
                self.subTest(base=base),
                patch.object(app, "datetime", wraps=datetime) as clock,
                patch.object(mb, "read_registers", side_effect=[old, old, old, target, old, target, old]),
                patch.object(mb, "write_registers", return_value=True) as write,
            ):
                clock.now.return_value = now
                self.assertIn("nu a fost scris", mb.sync_rtc(lambda: False, base))
                write.assert_not_called()
                self.assertIn("nu a fost confirmată", mb.sync_rtc(lambda: True, base))
                write.assert_called_once_with(0x020C, target)
                self.assertIn("nu a fost necesară", mb.sync_rtc(lambda: True, base))
                self.assertIn("verificat", mb.sync_rtc(lambda: True, base))
                clock.now.return_value = now.replace(year=base + 100)
                self.assertIn("nu poate fi reprezentat", mb.sync_rtc(lambda: True, base))
                self.assertEqual(write.call_args_list, [call(0x020C, target)] * 2)

    def test_old_daily_indices_migrate_to_raw_days_without_changing_origin_or_losing_deltas(
        self,
    ):
        for old_version in (None, 2, 3):
            with self.subTest(version=old_version), TemporaryDirectory() as tmp:
                directory = Path(tmp)
                meter = app.GridImportMeter(directory)
                base = dict(
                    PROFILE,
                    timestamp="2026-11-29T19:00:00",
                    battery_v_ref_v=28,
                    grid_charge_today_ah=5,
                    grid_load_today_kwh=4,
                    rtc_day="24-11-29",
                )
                meter.apply(base, lambda: None, now=0)
                (path,) = directory.glob("*.json")
                old = json.loads(path.read_text())
                old.update(
                    version=old_version,
                    day="2024-11-29" if old_version == 3 else "2026-11-29",
                    sum_ah=10,
                    sum_load=20,
                    charge_wh=280,
                )
                if old_version is None:
                    for key in ("version", "charge_wh", "used_v", "method"):
                        del old[key]
                path.write_text(json.dumps(old))
                resumed = app.GridImportMeter(directory)
                no_total = Mock(side_effect=AssertionError("a daily meter must stay daily"))

                def sample(day, load, t, displayed=None):
                    d = PROFILE | dict(
                        rtc_day=day,
                        rtc_datetime=displayed,
                        grid_load_today_kwh=load,
                        grid_charge_today_ah=5,
                    )
                    resumed.apply(d, no_total, now=t)
                    return d

                self.assertNotIn("neighbor_import_total_kwh", sample(None, 8, 10))
                self.assertEqual(json.loads(path.read_text()), old)
                self.assertNotIn("neighbor_import_total_kwh", sample("24-11-28", 6, 120))
                first = sample("24-11-29", 5, 3600)  # 2.28 saved + 1 new kWh on the same device day
                self.assertEqual(first["neighbor_import_total_kwh"], 3.28)
                self.assertEqual(first["neighbor_meter_since"], base["timestamp"])
                saved = json.loads(path.read_text())
                self.assertEqual((saved["version"], saved["day"], saved["source"]), (4, "24-11-29", "daily"))
                for displayed, load, t, expected in [
                    ("2026-11-29", 6, 7200, 4.28),
                    ("2024-11-29", 7, 10800, 5.28),
                ]:
                    resumed = app.GridImportMeter(directory)
                    self.assertEqual(
                        sample("24-11-29", load, t, displayed)["neighbor_import_total_kwh"], expected
                    )
                self.assertNotIn("neighbor_import_total_kwh", sample("24-11-28", 8, 14400))


if __name__ == "__main__":
    unittest.main()
