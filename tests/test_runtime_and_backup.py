"""3.4: forward-only energy, observed AC supply and runtime R/W. No real hardware."""

import hashlib
import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ha-srne-modbus" / "app"))
import inverter_mqtt as app
from backup_supply import BackupSupply, input_status
from meter_math import VoltageInterval
from panel import BY_COMMAND

PROFILE = dict(serial_number="SIM-34", model_code=21, fw_app_version=6.64, fw_boot_version=2.01)


class EnergyTests(unittest.TestCase):
    def test_weighting_clipping_and_no_stale_interpolation(self):
        w = VoltageInterval()
        for t, v in [(0, 20), (10, 30), (30, 30)]:
            w.sample(t, v, 50)
        self.assertAlmostEqual(w.conversion("interval", 27.9)[0], 850 / 30)
        self.assertEqual(w.conversion("fixed", 27.9)[0], 27.9)
        for t in range(60, 361, 30):
            w.sample(t, 30, 50)
        self.assertEqual(w.conversion("interval", 27.9)[0], 30)  # old idle voltage no longer in window
        w.sample(460, 31, 50)
        self.assertEqual(w.conversion("interval", 27.9)[0], 27.9)  # just returned after a gap
        w.sample(490, 29, 50)
        self.assertEqual(w.conversion("interval", 27.9)[0], 30)
        w.boundary()
        w.sample(510, 27, 50)
        self.assertEqual(w.conversion("interval", 27.9)[0], 28)
        w.sample(520, 0, 50)
        self.assertEqual(w.conversion("interval", 27.9)[0], 27.9)

    def test_v33_grid_index_keeps_all_old_wh_and_direct_ac_kwh(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            h = hashlib.sha256(PROFILE["serial_number"].encode()).hexdigest()[:24]
            path = folder / f"ac-in-meter-{h}.json"
            old = dict(
                source="total",
                since="2026-11-29T08:45:00",
                day="",
                vref=27.9,
                last_ah=50,
                last_load=100,
                sum_ah=10,
                sum_load=15,
                ah_at=1000,
                load_at=1000,
            )
            path.write_text(json.dumps(old))
            meter = app.GridImportMeter(folder)

            def at(t, ah, load, voltage, mode="interval", efficiency_pct=100, **extra):
                d = PROFILE | {"protocol_version_raw": 196, "battery_voltage": voltage, **extra}
                meter.apply(
                    d, lambda: [ah, 0, load, 0], now=t, mode=mode, max_gap=60, efficiency_pct=efficiency_pct
                )
                return d

            self.assertEqual(at(1010, 50, 100, 30, efficiency_pct=90)["neighbor_import_total_kwh"], 1.779)
            self.assertEqual(at(1040, 50, 101, 32)["neighbor_import_total_kwh"], 1.879)  # load only
            d = at(1070, 51, 101, 30)
            self.assertEqual(d["neighbor_conversion_v"], 31)
            self.assertEqual(d["neighbor_import_total_kwh"], 1.91)
            self.assertEqual(json.loads(path.read_text())["version"], 2)
            self.assertEqual(at(1100, 51, 101, 25)["neighbor_import_total_kwh"], 1.91)
            self.assertEqual(at(1130, 52, 101, 25, mode="fixed")["neighbor_import_total_kwh"], 1.938)
            meter = app.GridImportMeter(folder)
            d = at(2130, 53, 101, 33)
            self.assertIn("rezervă", d["neighbor_conversion"])
            self.assertEqual(d["neighbor_import_total_kwh"], 1.966)
            d = at(2160, 54, 101, 35, bms_link="lost")
            self.assertEqual(d["neighbor_conversion_v"], 27.9)
            self.assertEqual(d["neighbor_meter_since"], old["since"])
            at(2190, 54, 101, 27, bms_link="unknown")
            self.assertEqual(at(2220, 55, 101, 31, bms_link="unknown")["neighbor_conversion_v"], 29)

    def test_battery_independent_ticks_no_repricing_reset_or_cross_device_transfer(self):
        with TemporaryDirectory() as tmp:
            meter = app.BatteryEnergy(Path(tmp))

            def at(t, c, d, v, **extra):
                state = PROFILE | dict(
                    bat_nominal_volt_v=24,
                    bat_float_chg_volt_v=31.6,
                    bat_over_dischg_volt_v=24.2,
                    battery_voltage=v,
                    battery_discharge_total_ah=d,
                    **extra,
                )
                if c is not None:
                    state["battery_charge_total_ah"] = c
                meter.apply(state, now=t, max_gap=50)
                return state

            d = at(100, 100, 100, 30)
            self.assertEqual(d["battery_charge_total_kwh"], 2.79)
            d = at(130, 102, 100, 32)
            self.assertEqual((d["battery_charge_conversion_v"], d["battery_charge_total_kwh"]), (31, 2.85))
            d = at(160, 102, 103, 28)
            self.assertEqual(
                (d["battery_discharge_conversion_v"], d["battery_discharge_total_kwh"]), (30.5, 2.88)
            )
            self.assertNotIn("battery_charge_total_kwh", at(190, None, 103, 20))
            d = at(220, 103, 103, 29)
            self.assertEqual(d["battery_charge_conversion_v"], 27.9)
            meter = app.BatteryEnergy(Path(tmp))
            old = d["battery_charge_total_kwh"]
            self.assertEqual(at(400, 103, 103, 25)["battery_charge_total_kwh"], old)
            self.assertNotIn("battery_charge_total_kwh", at(430, 1, 103, 25))
            self.assertEqual(
                at(460, 2, 103, 25)["battery_charge_total_kwh"], old
            )  # rebase, no historical increment
            self.assertEqual(at(490, 50, 0, 26, serial_number="OTHER")["battery_charge_total_kwh"], 1.4)

    def test_damaged_battery_index_or_missing_saved_reference_cannot_reseed(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            sample = PROFILE | dict(
                battery_voltage=29,
                battery_charge_total_ah=200,
                bat_nominal_volt_v=24,
                bat_float_chg_volt_v=31.6,
                bat_over_dischg_volt_v=24.2,
            )
            app.BatteryEnergy(folder).apply(sample.copy())
            index = next(folder.glob("battery-energy-*.json"))
            original = index.read_bytes()
            for corrupt in (
                "[]",
                '{"version":1,"channels":["charge"]}',
                '{"version":2,"channels":{"charge":{}}}',
            ):
                index.write_text(corrupt)
                data = sample.copy()
                with self.assertLogs("energy", level="ERROR"):
                    app.BatteryEnergy(folder).apply(data)
                self.assertNotIn("battery_charge_total_kwh", data)
                self.assertEqual(index.read_text(), corrupt)
            index.write_bytes(original)
            next(folder.glob("battery-reference-*.json")).unlink()
            data = sample.copy()
            with self.assertLogs("energy", level="ERROR"):
                app.BatteryEnergy(folder).apply(data)
            self.assertNotIn("battery_charge_total_kwh", data)
            self.assertEqual(index.read_bytes(), original)


class BackupTests(unittest.TestCase):
    def test_confirm_each_edge_and_elapsed_not_bypass_or_output(self):
        m = BackupSupply()
        wall = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)

        def at(t, v, hz):
            d = PROFILE | dict(
                grid_voltage=v,
                grid_frequency=hz,
                machine_state_code=5,
                ac_output_voltage=230,
                grid_load_today_kwh=0,
            )
            m.apply(d, 50, now=t, wall=wall)
            return d

        self.assertIsNone(at(0, 230, 49.99)["backup_missing"])
        self.assertIs(at(30, 230, 50)["backup_missing"], False)  # PV/inverter mode doesn't mean missing grid
        self.assertIs(at(60, 0, 0)["backup_missing"], False)
        self.assertEqual(at(90, 230, 50)["backup_outage_s"], 0)  # glitch, not an outage
        at(120, 0, 0)
        d = at(150, 0, 0)
        self.assertTrue(d["backup_missing"])
        self.assertEqual(d["backup_outage_s"], 30)
        self.assertIn("+00:00", d["backup_outage_since"])
        self.assertEqual(at(180, 0, 0)["backup_outage_s"], 60)
        at(210, 229, 50)
        d = at(240, 230, 50)
        self.assertIs(d["backup_missing"], False)
        self.assertEqual(d["backup_outage_s"], 0)
        self.assertNotIn("backup_outage_since", d)
        at(270, 0, 0)
        at(300, 0, 0)
        self.assertIsNone(at(330, None, None)["backup_outage_s"])
        self.assertIsNone(at(360, 0, 0)["backup_missing"])
        self.assertEqual(at(390, 0, 0)["backup_outage_s"], 30)
        self.assertIsNone(at(500, 0, 0)["backup_missing"])  # unobserved period

    def test_filters_use_only_valid_input_registers_and_lcd_range(self):
        for regs in ([0xFFFF] * 16, [0x7FFF] * 16, []):
            data = app.parse_p02_ac_v196(regs)
            self.assertIsNone(data["grid_voltage"])
            self.assertIsNone(input_status(data)[0])
        d = dict(grid_voltage=150, grid_frequency=50)
        self.assertIsNone(input_status(d)[0])
        for raw, missing in ((1, True), (0, False)):
            self.assertIs(
                input_status(d | {"panel": {"03": BY_COMMAND["input_range"].options[raw]}})[0], missing
            )
        self.assertIs(input_status(dict(grid_voltage=230, grid_frequency=70))[0], True)
        self.assertIs(
            input_status(dict(grid_voltage=230, grid_frequency=50, fault_codes_raw=[0, 12, 0, 0]))[0], True
        )
        self.assertIsNone(input_status(dict(grid_voltage=230, grid_frequency=655.35))[0])

    def test_late_sample_wrong_profile_and_change_of_device_need_new_observation(self):
        m = BackupSupply()
        d = PROFILE | dict(grid_voltage=0, grid_frequency=0)
        for t in (30, 60):
            m.apply(d, 50, sampled_at=t, now=t + 1)
        self.assertTrue(d["backup_missing"])
        m.apply(d, 50, sampled_at=90, now=151)
        self.assertIsNone(d["backup_missing"])
        self.assertNotIn("backup_outage_since", d)
        for t in (160, 190):
            m.apply(d, 50, now=t)
        self.assertEqual(d["backup_outage_s"], 30)
        d["serial_number"] = "NEW"
        m.apply(d, 50, now=220)
        self.assertIsNone(d["backup_missing"])
        d["fw_app_version"] = 6.63
        m.apply(d, 50, now=250)
        self.assertIsNone(d["backup_outage_s"])


class AccessTests(unittest.TestCase):
    def bridge(self, **options):
        with patch.object(app.mqtt, "Client"):
            b = app.MqttBridge(app.DEFAULTS | options)
        b.client.is_connected.return_value = True
        b.publish(PROFILE.copy(), PROFILE)
        self.addCleanup(b.stop)
        return b

    def test_default_manual_unlock_not_remote_and_strict_override(self):
        b = self.bridge()
        self.assertTrue(b.snapshot()["can_unlock"])
        self.assertFalse(b.snapshot()["mode_on"])
        token = b.set_access(True)["token"]
        self.assertTrue(b.snapshot(token)["writable"])
        self.assertFalse(b.snapshot()["writable"])
        b.submit_panel("buzzer", "Activat (ENA)", token)
        self.assertTrue(b.permits(b.wait_command(0)))
        for command in (lambda: b.submit("chg_source", "1"), lambda: b.set_access(True, mqtt_request=True)):
            with self.assertRaises(RuntimeError):
                command()
        locked = self.bridge(write_lock=True, read_only=False)
        for remote in (False, True):
            with self.assertRaises(RuntimeError):
                locked.set_access(True, mqtt_request=remote)
        self.assertIsNone(locked.wait_command(0))
        self.assertFalse(locked.snapshot()["can_unlock"])

    def test_ha_switch_actual_state_ttl_and_queued_request_invalidation(self):
        b = self.bridge(read_only=False)

        def msg(key, val, retained=False):
            b.on_message(
                b.client,
                None,
                SimpleNamespace(topic=f"srne/cmd/{key}", payload=val.encode(), retain=retained),
            )

        msg("write_mode", "ON", True)
        msg("chg_source", "1")
        self.assertIsNone(b.wait_command(0))
        msg("write_mode", "ON")
        self.assertTrue(b.snapshot()["mode_on"])
        self.assertFalse(b.snapshot()["writable"])
        msg("chg_source", "1")
        req = b.wait_command(0)
        self.assertTrue(b.permits(req))
        msg("write_mode", "ON")
        self.assertTrue(b.permits(req))  # duplicate ON not a new lease
        msg("write_mode", "OFF")
        self.assertFalse(b.permits(req))
        self.assertFalse(b.snapshot()["mode_on"])
        b.client.publish.assert_called_with("srne/write_mode", "OFF", qos=1, retain=True)
        token = b.set_access(True)["token"]
        self.assertFalse(b.permits(req))
        b.submit_panel("chg_source", "2", token)
        b.set_access(False)
        self.assertIsNone(b.wait_command(0))
        token = b.set_access(True)["token"]
        msg("chg_source", "0")
        req = b.wait_command(0)
        with patch("panel_session.time.monotonic", return_value=b.panel.until + 1):
            b.expire(token)
            self.assertFalse(b.permits(req))
        b.client.publish.assert_called_with("srne/write_mode", "OFF", qos=1, retain=True)
        b.set_access(True)
        b.on_disconnect(b.client, None, {}, 128, None)
        self.assertFalse(b.snapshot()["mode_on"])
        self.assertFalse(b.snapshot()["can_unlock"])

    def test_discovery_distinguishes_no_ac_sample_offline_and_disarmed(self):
        for allowed in (True, False):
            client = Mock()
            app.publish_discovery(client, app.DEFAULTS | {"read_only": not allowed}, PROFILE)
            configs = {c.args[0].split("/")[2]: json.loads(c.args[1]) for c in client.publish.call_args_list}
            for name in ("srne_backup_missing", "srne_backup_outage_s", "srne_backup_status"):
                self.assertEqual(configs[name]["expire_after"], app.DEFAULTS["poll_interval"] + 20)
                self.assertEqual(configs[name]["availability_topic"], "srne/availability")
            switch = configs["srne_write_mode"]
            self.assertIs(switch["optimistic"], False)
            self.assertIs(switch["retain"], False)
            self.assertEqual(switch.get("availability_template"), None if allowed else "offline")
            self.assertIn("none", configs["srne_backup_missing"]["value_template"])
            self.assertEqual(configs["srne_panel_buzzer"]["availability_mode"], "all")
            self.assertIn(
                "srne/write_mode", [v["topic"] for v in configs["srne_panel_buzzer"]["availability"]]
            )

    def test_fc06_and_fc16_are_blocked_at_transmit_after_revocation(self):
        m = app.ModbusRTU(
            "not-open", read_only=False, write_guard=Mock(side_effect=[True, False, True, False])
        )
        m._ser = Mock()
        with patch.object(app.time, "sleep"):
            self.assertFalse(m.write_register(0xE210, 1))
            self.assertFalse(m.write_registers(0x20C, [1, 2, 3]))
        m._ser.write.assert_not_called()


if __name__ == "__main__":
    unittest.main()
