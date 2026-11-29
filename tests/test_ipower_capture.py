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
        days = ("2024-11-29", "2024-11-29", "2024-11-30", "2024-11-30")
        polls = [dict(rtc_datetime=day, battery_soc=44, battery_voltage=29.3, pv_voltage=0) for day in days]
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

    def test_live_rtc_and_p10_use_ipower_year_not_pc_year(self):
        rtc = [0x180B, 0x1D13, 0x2F0D]
        block = [0] * 31
        block[8:11] = rtc
        sample = app.parse_p02_old_temps(block)
        self.assertEqual((sample["rtc_words"], sample["rtc_datetime"]), (rtc, "2024-11-29T19:47:13"))
        mb = Mock(last_read_exception=None)
        mb.read_registers.side_effect = [[1, 0x180B, 0x0712, 0x1938] + [0] * 12] + [[0] * 16] * 15 + [None]
        history = app.FaultHistory(mb).refresh().state()
        self.assertEqual(history["fault_history"][0]["time"], "2024-11-07 18:25:56")
        self.assertEqual(history["fault_history_slots"], 16)
        self.assertNotIn("fault_count", history)  # no evidence for the upper bank in this example
        self.assertFalse(app.active_faults(block[:4])["fault_active"])
        mb.write_register.assert_not_called()
        mb.write_registers.assert_not_called()
        for invalid in (
            None,
            [],
            [1, 2],
            [0xFF0B, *rtc[1:]],
            [0x1802, 0x1E13, 0],
            [0xFFFF] * 3,
        ):
            self.assertIsNone(app.decode_clock(invalid))
        self.assertEqual(app.decode_clock([0x1802, 0x1D00, 0]), datetime(2024, 2, 29))

    def test_manual_sync_encodes_host_year_once_and_requires_readback(self):
        mb = app.ModbusRTU("sim", read_only=False)
        now = datetime(2026, 11, 29, 19, 47, 13)
        captured = [0x180B, 0x1D13, 0x2F0D]
        target = [
            0x1A0B,
            0x1D13,
            0x2F0D,
        ]  # independently specified; not a round trip through the encoder
        with (
            patch.object(app, "datetime", wraps=datetime) as clock,
            patch.object(
                mb,
                "read_registers",
                side_effect=[captured, captured, captured, target, captured],
            ),
            patch.object(mb, "write_registers", return_value=True) as write,
        ):
            clock.now.return_value = now
            self.assertIn("nu a fost scris", mb.sync_rtc(lambda: False))
            write.assert_not_called()
            self.assertIn("nu a fost confirmată", mb.sync_rtc(lambda: True))
            write.assert_called_once_with(0x020C, target)
            self.assertIn("nu a fost necesară", mb.sync_rtc(lambda: True))
            clock.now.return_value = now.replace(year=2100)
            self.assertIn("nu poate fi reprezentat", mb.sync_rtc(lambda: True))
            self.assertEqual(write.call_count, 1)

    def test_old_daily_import_index_rebased_once_without_changing_energy_or_source(
        self,
    ):
        for old_version in (2, None):
            with self.subTest(version=old_version), TemporaryDirectory() as tmp:
                directory = Path(tmp)
                meter = app.GridImportMeter(directory)
                base = dict(
                    PROFILE,
                    timestamp="2026-11-29T19:00:00",
                    battery_v_ref_v=28,
                    grid_charge_today_ah=5,
                    grid_load_today_kwh=4,
                    rtc_datetime="2026-11-29T19:00:00",
                )
                meter.apply(base, lambda: None, now=0)
                (path,) = directory.glob("*.json")
                old = json.loads(path.read_text())
                old.update(version=old_version, sum_ah=10, sum_load=20, charge_wh=280)
                if old_version is None:
                    for key in ("version", "charge_wh", "used_v", "method"):
                        del old[key]
                path.write_text(json.dumps(old))
                resumed = app.GridImportMeter(directory)
                no_total = Mock(side_effect=AssertionError("a daily meter must stay daily"))

                def sample(clock, load, t):
                    d = PROFILE | dict(
                        rtc_datetime=clock,
                        grid_load_today_kwh=load,
                        grid_charge_today_ah=15,
                    )
                    resumed.apply(d, no_total, now=t)
                    return d

                self.assertNotIn("neighbor_import_total_kwh", sample(None, 8, 10))
                self.assertEqual(json.loads(path.read_text()), old)
                first = sample("2024-11-29T19:01:00", 8, 60)
                self.assertEqual(first["neighbor_import_total_kwh"], 2.28)
                self.assertEqual(first["neighbor_meter_since"], base["timestamp"])
                self.assertIn("migrată", first["neighbor_meter_status"])
                self.assertEqual(json.loads(path.read_text())["version"], 3)
                resumed = app.GridImportMeter(directory)
                self.assertEqual(
                    sample("2024-11-29T20:01:00", 9, 3660)["neighbor_import_total_kwh"],
                    3.28,
                )
                self.assertNotIn("neighbor_import_total_kwh", sample("2024-11-28", 10, 7200))


if __name__ == "__main__":
    unittest.main()
