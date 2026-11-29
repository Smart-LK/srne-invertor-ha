"""LCD menu, write verification, fault history and HA Ingress regressions."""
import json
import struct
import sys
import time
import unittest
from datetime import datetime
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ha-srne-modbus" / "app"))
import inverter_mqtt as app
import panel
import panel_web

PROFILE = {"serial_number": "TEST", "model_code": 21, "fw_app_version": 6.64}


class PanelTests(unittest.TestCase):
    def test_catalog_roundtrip_and_discovery(self):
        cfg = app.DEFAULTS | {"mqtt_topic_prefix": "test/site", "ha_discovery_prefix": "ha"}
        groups = panel.catalog(cfg)
        numbers = [row["number"] for rows in groups.values() for row in rows]
        self.assertEqual(len(numbers), len(set(numbers)))
        self.assertEqual(set(numbers), {s.number for s in (*panel.SETTINGS, *panel.CURRENT_LIMITS)} | {s.number for s in panel.LCD_PARAMETERS} | {"39"})
        publisher = Mock()
        app.publish_discovery(publisher, cfg, PROFILE)
        configs = {c.args[0]: json.loads(c.args[1]) for c in publisher.publish.call_args_list}
        self.assertEqual(len(configs), len({c["unique_id"] for c in configs.values()}))
        for s in panel.SETTINGS:
            conf = configs[f"ha/select/srne_panel_{s.command}/config"]
            self.assertTrue(conf["name"].startswith(s.number + "_"))
            self.assertEqual(conf["options"], list(s.options.values()))
            self.assertFalse(conf["optimistic"] or conf["retain"])
            self.assertEqual(conf["command_topic"], f"test/site/cmd/{s.command}")
            self.assertEqual(conf["state_topic"], "test/site/state")
            self.assertIn(s.number, conf["value_template"])
            for word, label in s.options.items():
                self.assertEqual(app.command_value(s.command, label, cfg), word)
        self.assertEqual(panel.BY_COMMAND["chg_source"].options[3], "Numai panouri (OSO)")
        for key in ("battery_charge_total_kwh", "battery_discharge_total_kwh", "battery_v_ref_v"):
            self.assertIn("estimat", configs[f"ha/sensor/srne_{key}/config"]["name"].lower())
        self.assertNotIn("estimat", configs["ha/sensor/srne_pv_energy_total_kwh/config"]["name"].lower())
        self.assertTrue(all(c["device"]["identifiers"] == ["srne_TEST"] for c in configs.values()))

    def test_parse_options_and_units_no_guesses(self):
        output, charging = [0] * 10, [0] * 10
        output[4:10] = [2, 150, 1, 0, 2300, 5000]
        charging[:6] = [300, 1, 1, 0, 1, 3]
        state = app.parse_inverter_settings(output, charging)
        self.assertIn("(SBU)", state["panel"]["01"])
        self.assertIn("(OSO)", state["panel"]["06"])
        self.assertEqual((state["line_chg_limit_a"], state["max_chg_current_a"], state["output_volt_set_v"]), (15, 30, 230))
        output[4] = 4; charging[5] = 0x7FFF
        state = app.parse_inverter_settings(output, charging)
        self.assertEqual(state["panel_unknown"], {"01": 4})
        self.assertNotIn("01", state["panel"]); self.assertNotIn("06", state["panel"])
        self.assertEqual(app.parse_inverter_settings(None, None)["panel"], {})
        thresholds = [145] * 10; thresholds[4], thresholds[8] = 158, 121
        parsed = app.parse_battery_settings([0, 500, 200, 24, 9], thresholds, [5, 20, 120, 30])
        self.assertEqual((parsed["bat_pv_chg_max_a"], parsed["bat_float_chg_volt_v"], parsed["bat_over_dischg_volt_v"],
                          parsed["bat_improve_chg_time_min"]), (50, 31.6, 24.2, 30))
        self.assertIn("(LF09)", parsed["bat_type"])
        self.assertNotIn("bat_float_chg_volt_v", app.parse_battery_settings(None, thresholds, None))
        self.assertIsNone(app.parse_p02_ac_v196([0] * 16)["power_factor"])
        self.assertIsNone(app.parse_p01_dc([0xFFFF] * 15)["battery_soc"])

    def test_closed_command_set_and_installation_ceilings(self):
        for key, payload in [("bms_protocol", "2"), ("0xE204", "2"), ("clear_faults", "0"), ("power_onoff", "1"),
                             ("output_priority", "1.5"), ("chg_source", "NaN"), ("buzzer", "1"), ("clear_stats", "1")]:
            with self.subTest(key=key, payload=payload), self.assertRaises(ValueError):
                app.command_value(key, payload, app.DEFAULTS)
        for s in panel.CURRENT_LIMITS:
            with self.assertRaises(ValueError):
                app.command_value(s.command, "5", app.DEFAULTS)
            cfg = app.DEFAULTS | {s.ceiling: 20}
            self.assertEqual(app.command_value(s.command, "15.0", cfg), 150)
            for val in ("0", "25", "-5", "9.5", "inf", "NaN", "", "MAX"):
                with self.assertRaises(ValueError):
                    app.command_value(s.command, val, cfg)

    def test_change_precheck_ack_and_readback_including_stale_input(self):
        s = panel.BY_COMMAND["chg_source"]
        for before, after, ack, permit, expected, writes in [
                (None, None, True, True, "nu am scris", 0), (8, 3, True, True, "nesuportată", 0),
                (3, 3, True, True, "deja", 0), (0, 3, True, False, "expirată", 0),
                (0, 3, True, True, "verificat prin recitire", 1), (0, 0, True, True, "neconfirmat", 1),
                (0, None, True, True, "necunoscută", 1), (0, 3, False, True, "ACK absent", 1)]:
            with self.subTest(before=before, after=after, ack=ack, permit=permit):
                mb = Mock(last_write_error="ACK absent", last_write_exception=None); mb.write_register.return_value = ack
                mb.read_registers.side_effect = [None if v is None else [0] * 5 + [v] + [0] * 4 for v in (before, after)]
                result = app.change_setting(mb, s, 3, lambda: permit).message
                self.assertIn(expected, result)
                self.assertEqual(mb.write_register.call_count, writes)
                if writes:
                    mb.write_register.assert_called_once_with(0xE20F, 3)
                    self.assertEqual(mb.read_registers.call_args_list, [call(0xE20A, 10)] * 2)

    def test_current_changes_read_correct_block_including_pv(self):
        for s in panel.CURRENT_LIMITS:
            block = {"07": (0xE20A, 10), "28": (0xE200, 10), "36": (0xE000, 5)}[s.number]
            old, new = [0] * block[1], [0] * block[1]
            old[s.register - block[0]] = 100; new[s.register - block[0]] = 150
            mb = Mock(); mb.read_registers.side_effect = [old, new]; mb.write_register.return_value = True
            self.assertIn("15 A", app.change_setting(mb, s, 150, lambda: True).message)
            self.assertEqual(mb.read_registers.call_args_list, [call(*block)] * 2)
            mb.write_register.assert_called_once_with(s.register, 150)

    def test_transient_timeout_only_retries_dc_and_does_not_invent_other_blocks(self):
        mb = Mock(); mb.read_registers.side_effect = [None, [0]*15, None, None, None, None, None, None]
        with patch.object(app.time, "sleep"):
            result = app.read_fast(mb, retry_dc=True)
        self.assertEqual(mb.read_registers.call_args_list[:2], [call(0x100, 15)] * 2)
        self.assertNotIn("fault_active", result); self.assertNotIn("battery_charge_total_ah", result)
        self.assertNotIn("ac_active_power", result); mb.write_register.assert_not_called()

    def test_partial_echo_exception_and_no_automatic_write_retry(self):
        mb = app.ModbusRTU("unused", read_only=False); mb._ser = Mock()
        echo = app._fc06(1, 0xE204, 1)
        error = bytes.fromhex("01 86 03")
        mb._ser.read.side_effect = [echo[:1], b"", echo[1:5], echo[5:], error + struct.pack("<H", app._crc16(error))]
        with patch.object(app.time, "sleep"):
            self.assertTrue(mb.write_register(0xE204, 1))
            self.assertFalse(mb.write_register(0xE204, 1)); self.assertIn("0x03", mb.last_write_error)
        self.assertEqual(mb._ser.write.call_count, 2)

    def test_unknown_codes_and_complete_history_ordered_by_valid_rtc(self):
        state = panel.active_faults([1, 14, 121, 0])
        self.assertTrue(state["fault_active"])
        self.assertIn("01: Acumulator: alarmă de subtensiune", state["active_faults_text"])
        self.assertIn("14: Suprasarcină", state["active_faults_text"])
        self.assertIn("121: Cod nedocumentat", state["active_faults_text"])
        self.assertFalse(panel.active_faults([0] * 4)["fault_active"])
        def record(code, month, day):
            return [code, 24 << 8 | month, day << 8 | 12, 0] + [0] * 12
        mb = Mock(); mb.read_registers.side_effect = [record(21, 11, 5), record(1, 2, 31), record(14, 11, 1)] + [[0] * 16] * 29
        p10 = app.FaultHistory(mb)
        history = p10.refresh().state()
        self.assertEqual(history["fault_count"], 3)
        self.assertIn("Ventilator", history["latest_fault_desc"])
        self.assertIsNone(history["fault_history"][-1]["time"])
        mb.read_registers.side_effect = [[0] * 16, None]
        partial = p10.refresh().state()
        self.assertNotIn("fault_count", partial); self.assertNotIn("latest_fault_desc", partial)
        self.assertEqual(partial["fault_history_slots"], 1)

    def test_clear_does_not_start_without_a_live_permission(self):
        mb, bridge = Mock(), Mock(); bridge.permits.return_value = False
        app.perform_command(mb, bridge, app.Request("clear_faults", 1, 0, 100), app.FaultHistory(mb))
        mb.read_registers.assert_not_called(); mb.write_registers.assert_not_called(); mb.write_register.assert_not_called()
        self.assertIn("nu am scris", bridge.report.call_args.args[0])

    def test_service_interlock_even_after_global_opt_in(self):
        bridge, mb = Mock(), Mock(); bridge.permits.return_value = True
        mb.read_registers.return_value = [0, 600, 200, 24, 9]  # 9S LiFePO4
        app.perform_command(mb, bridge, app.Request("equalize", 1, 0, 100), None)
        mb.write_register.assert_not_called()
        self.assertIn("refuzată", bridge.report.call_args.args[0])

    def test_manual_clock_requires_valid_read_and_write_verification(self):
        mb = app.ModbusRTU("unused", read_only=False)
        now = datetime(2026, 11, 29, 10, 15, 3)
        with patch.object(app, "datetime", wraps=datetime) as clock, patch.object(mb, "read_rtc") as read, patch.object(mb, "write_registers") as write:
            clock.now.return_value = now; read.side_effect = [None, now, datetime(2020, 1, 1), now]
            self.assertIn("necitit", mb.sync_rtc(lambda: True)); self.assertIn("nu a fost necesară", mb.sync_rtc(lambda: True))
            write.assert_not_called(); write.return_value = True
            self.assertIn("verificat", mb.sync_rtc(lambda: True))
            reg, words = write.call_args.args
            self.assertEqual((reg, app.decode_clock(words)), (0x020C, now))

    def test_queue_is_bounded_does_not_survive_reconnect_or_stale_sample(self):
        with patch.object(app.mqtt, "Client"):
            bridge = app.MqttBridge(app.DEFAULTS | {"read_only": False})
        bridge.client.is_connected.return_value = True
        bridge.publish({}, PROFILE); bridge.set_access(True); bridge.submit("chg_source", "1")
        with self.assertRaises(RuntimeError):
            bridge.submit("chg_source", "2")
        request = bridge.wait_command(0)
        bridge.submit("chg_source", "0")
        bridge.on_disconnect(bridge.client, None, {}, 128, None)
        self.assertIsNone(bridge.wait_command(0)); self.assertFalse(bridge.permits(request))
        bridge.publish({}, PROFILE); bridge.set_access(True); self.assertFalse(bridge.permits(request))
        with self.assertRaises(ValueError):
            bridge.submit("chg_source", "junk")
        self.assertFalse(bridge.permits(app.Request("chg_source", 1, bridge.generation, time.monotonic() - 1)))
        bridge.sample = (time.monotonic() - 100, bridge.sample[1])
        self.assertEqual(bridge.snapshot()["data"], {})
        with self.assertRaises(RuntimeError):
            bridge.submit("clear_faults", "1")


class IngressTests(unittest.TestCase):
    def setUp(self):
        with patch.object(app.mqtt, "Client"):
            self.bridge = app.MqttBridge(app.DEFAULTS | {"read_only": False})
        self.bridge.client.is_connected.return_value = True
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), panel_web.PanelHandler)
        self.server.bridge = self.bridge
        thread = Thread(target=self.server.serve_forever, daemon=True); thread.start()
        self.addCleanup(self.server.server_close); self.addCleanup(self.server.shutdown)
        self.conn = HTTPConnection(*self.server.server_address, timeout=3); self.addCleanup(self.conn.close)

    def request(self, method, path, obj=None, **headers):
        self.conn.request(method, path, json.dumps(obj) if obj is not None else None, headers)
        response = self.conn.getresponse()
        return response.status, response.read()

    @patch.object(panel_web, "INGRESS_PEER", "127.0.0.1")
    def test_csv_transfer_uses_same_ingress_and_edit_interlocks(self):
        headers = {"X-SRNE-Panel": "1", "Content-Type": "application/json"}
        self.assertEqual(self.request("GET", "/api/settings.csv")[0], 409)  # no serial sample
        data = PROFILE | {"fw_boot_version": 2.01, "panel": {"06": "Prioritate panouri (CSO)"}}
        self.bridge.publish(data, PROFILE)
        status, csv_bytes = self.request("GET", "/api/settings.csv")
        self.assertEqual(status, 200)
        text = csv_bytes.decode("utf-8-sig").replace(";CSO;", ";OSO;", 1)
        self.assertEqual(self.request("POST", "/api/import-preview", {"csv":text})[0], 403)
        self.assertEqual(self.request("POST", "/api/import-preview", {"csv":"x"*50000}, **headers)[0], 400)
        status, response = self.request("POST", "/api/import-preview", {"csv":text}, **headers)
        self.assertEqual(status, 200)
        plan = json.loads(response)
        self.assertEqual([r["number"] for r in plan["rows"] if r["ready"]], ["06"])
        row = {"preview":plan["preview"], "number":"06"}
        self.assertEqual(self.request("POST", "/api/import-row", row, **headers)[0], 409)
        self.assertIsNone(self.bridge.wait_command(0))
        status, response = self.request("POST", "/api/edit", {"write":True}, **headers)
        self.assertEqual(status, 200)
        headers["X-SRNE-Edit"] = json.loads(response)["token"]
        self.assertEqual(self.request("POST", "/api/import-row", row, **headers)[0], 202)
        req = self.bridge.wait_command(0)
        self.assertEqual((req.key, req.value, req.expected), ("chg_source",3,0))
        self.assertEqual(self.request("POST", "/api/import-row", row, **headers)[0], 400)
        self.assertTrue(self.bridge.permits(req))
        self.assertEqual(self.request("POST", "/api/edit", {"write":False}, **headers)[0], 200)
        self.assertFalse(self.bridge.permits(req))

    @patch.object(panel_web, "INGRESS_PEER", "127.0.0.1")
    def test_history_read_is_possible_in_strict_read_only_without_a_second_master(self):
        headers = {"X-SRNE-Panel": "1", "Content-Type": "application/json"}
        self.bridge.cfg["write_lock"] = True
        self.assertEqual(self.request("POST", "/api/history-read", {}, **headers)[0], 409)  # no fresh data
        self.bridge.publish({"fault_count": 16, "fault_clear_held": True}, PROFILE)
        self.assertTrue(self.bridge.snapshot()["can_read_history"])
        self.assertEqual(self.request("POST", "/api/history-read", {})[0], 403)
        self.assertEqual(self.request("POST", "/api/history-read", {}, **headers)[0], 202)
        req = self.bridge.wait_command(0)
        self.assertEqual((req.key, req.lease), ("read_history", None))
        self.assertFalse(self.bridge.permits(req))  # read request cannot authorize FC06/16
        self.assertFalse(self.bridge.snapshot()["can_read_history"])
        self.assertEqual(self.request("POST", "/api/history-read", {}, **headers)[0], 409)  # rate limited
        self.assertNotIn("read_history", app.PANEL_COMMANDS)
        self.assertNotIn("read_history", app.MQTT_TARGET)

    def test_trusted_peer_only_no_header_spoof_or_direct_write(self):
        self.assertEqual(self.request("GET", "/", **{"X-Forwarded-For": panel_web.INGRESS_PEER})[0], 403)
        headers = {"X-SRNE-Panel": "1", "Content-Type": "application/json"}
        cmd = {"command": "clear_faults", "value": "1"}
        self.assertEqual(self.request("POST", "/api/command", cmd, **headers)[0], 403)
        with patch.object(panel_web, "INGRESS_PEER", "127.0.0.1"):
            self.assertEqual(self.request("GET", "/api/command")[0], 404)
            self.assertEqual(self.request("POST", "/api/command", cmd)[0], 403)
            self.assertEqual(self.request("POST", "/api/command", cmd, **headers)[0], 409)
            self.assertEqual(self.request("GET", "/api/panel")[0], 200)
            for route in panel_web.ROUTES:
                self.assertEqual(self.request("GET", route)[0], 200)
            self.bridge.publish({"panel": {"01": "Prioritate rețea (UTI)"}}, PROFILE)
            status, response = self.request("GET", "/api/panel")
            snapshot = json.loads(response); self.assertFalse(snapshot["writable"]); self.assertIn("Acumulator", snapshot["menu"])
            self.assertTrue(snapshot["can_unlock"])
            self.assertEqual(self.request("POST", "/api/command", cmd, **headers)[0], 409)
            status, reply = self.request("POST", "/api/edit", {"write": True}, **headers)
            self.assertEqual(status, 200); headers["X-SRNE-Edit"] = json.loads(reply)["token"]
            for bad in [{"command": "power_off", "value": "1"}, dict(cmd, value="bad"), [cmd]]:
                self.assertEqual(self.request("POST", "/api/command", bad, **headers)[0], 400)
            self.assertEqual(self.request("POST", "/api/command", cmd, **headers)[0], 202)
            self.assertEqual(self.bridge.wait_command(0).key, "clear_faults")


if __name__ == "__main__":
    unittest.main()
