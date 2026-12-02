"""MQTT menu permissions and field regressions. All RTU traffic goes to an in-memory device."""
from dataclasses import replace
import json
from pathlib import Path
import struct
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ha-srne-modbus" / "app"))
import inverter_mqtt as app

PROFILE = dict(serial_number="SIMULATED", model_code=21, fw_app_version=6.64, fw_boot_version=2.01)
SAMPLE = PROFILE | dict(bat_nominal_volt_v=24, bat_type_code=9, bat_switch_to_line_v=27,
                        bat_switch_to_inverter_v=29.4, bat_float_chg_volt_v=31.6)


class SettingWire:
    def __init__(self):
        self.words = {0xE003: 24, 0xE004: 9, 0xE01B: 135, 0xE022: 147, 0xE009: 158,
                      0xE001: 50, 0xE205: 200, 0xE20B: 0, 0xE210: 0, 0xE215: 1, 0xE21B: 7}
        self.deny = {0xE01B, 0xE022, 0xE001}
        self.keep = set()
        self.frames = []
        self.on_read = None

    def reset_input_buffer(self):
        self.reply = b""

    def read(self, size):
        chunk, self.reply = self.reply[:size], self.reply[size:]
        return chunk

    def write(self, frame):
        assert len(frame) == 8 and int.from_bytes(frame[6:], "little") == app._crc16(frame[:6])
        unit, fc, addr, n = struct.unpack(">BBHH", frame[:6])
        self.frames.append((fc, addr, n))
        assert unit == 1
        if fc == 3:
            assert 1 <= n <= 32
            if self.on_read:
                self.on_read(addr)
            pdu = struct.pack(f">BBB{n}H", unit, 3, 2 * n, *(self.words.get(addr + i, 0xFFFF) for i in range(n)))
        elif fc == 6:
            if addr in self.deny:
                pdu = bytes.fromhex("01 86 0b")  # SRNE §3.4: permission denied
            else:
                if addr not in self.keep:
                    self.words[addr] = n
                pdu = frame[:6]
        else:
            raise AssertionError(f"Unexpected function: {fc}")
        self.reply = pdu + struct.pack("<H", app._crc16(pdu))

    @property
    def writes(self):
        return [f for f in self.frames if f[0] != 3]


class MqttSettingTests(unittest.TestCase):
    def setUp(self):
        self.client_cls = self.enterContext(patch.object(app.mqtt, "Client"))
        self.enterContext(patch.object(app.time, "sleep"))
        self.enterContext(patch.object(app, "Timer"))
        self.cfg = app.DEFAULTS | dict(read_only=False, write_limit_ac_a=30, write_limit_pv_a=60,
                                       mqtt_write_allowlist=["03", "04", "05", "11", "25", "28", "36"])
        self.b = app.MqttBridge(self.cfg)
        self.b.client.is_connected.return_value = True
        self.b.publish(SAMPLE.copy(), PROFILE)
        self.mb = app.ModbusRTU("sim", read_only=False, write_guard=app.deny_write)
        self.wire = self.mb._ser = SettingWire()

    def send(self, key, payload, **flags):
        msg = SimpleNamespace(topic="srne/cmd/" + key, payload=payload.encode(), **({"retain": False, "dup": False} | flags))
        self.b.on_message(self.b.client, None, msg)

    def process(self, req=None):
        req = req or self.b.wait_command(0)
        self.assertIsNotNone(req, self.b.last_result)
        self.mb.write_guard = lambda: self.b.permits(req)
        try:
            app.perform_command(self.mb, self.b, req, None)
        finally:
            self.mb.write_guard = app.deny_write
        msg = self.b.client.publish.call_args
        self.assertEqual((msg.args[0], msg.kwargs), ("srne/setting_result", {"retain": False}))
        result = json.loads(msg.args[1])
        self.assertEqual(result, self.b.snapshot()["setting_result"])
        return result

    def test_allowlist_schema_fail_closed_and_legacy_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "options.json"
            for value in (False, None, "04", [4], ["04", "04"], ["0xE009"], ["08"], ["12"], ["32"], ["33"], ["*"], ["write_register"]):
                p.write_text(json.dumps({"serial_port": "sim", "mqtt_write_allowlist": value}))
                with self.subTest(value=value), self.assertRaises(ValueError):
                    app.load_config(p)
            p.write_text(json.dumps({"serial_port": "sim"}))
            cfg = app.load_config(p)
            self.assertTrue(cfg["read_only"])
            self.assertEqual(set(cfg["mqtt_write_allowlist"]), set("01 02 03 06 07 22 23 24 25 26 27 28 36 39".split()))
            p.write_text(json.dumps({"serial_port": "sim", "mqtt_write_allowlist": []}))
            self.assertEqual(app.load_config(p)["mqtt_write_allowlist"], [])
        # An empty list blocks even old buttons and aliases, regardless of the separate service opt-in.
        cfg = self.cfg | dict(mqtt_write_allowlist=[], allow_service_commands=True)
        for key in app.MQTT_TARGET:
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "allowlist"):
                app.command_value(key, "1", cfg)
        cfg = self.cfg | dict(mqtt_write_allowlist=["clear_faults", "power_off"])
        self.assertEqual(app.command_value("clear_faults", "1", cfg), 1)
        with self.assertRaisesRegex(ValueError, "service"):
            app.command_value("power_off", "1", cfg)

    def test_only_fresh_nonretained_commands_in_the_current_window(self):
        self.assertEqual(self.client_cls.call_args.kwargs["protocol"], app.mqtt.MQTTv5)
        for flags in ({"retain": True}, {"dup": True}):
            self.send("write_mode", "ON", **flags)
            self.assertFalse(self.b.panel.active_lease())
        self.send("lcd_04", "26,8")
        self.assertIsNone(self.b.wait_command(0))
        self.send("write_mode", "ON")
        lease = self.b.panel.active_lease()
        for flags in ({"retain": True}, {"dup": True}):
            self.send("lcd_04", "26,8", **flags)
            self.assertIsNone(self.b.wait_command(0))
        for key, value in [("lcd_12", "24.4"), ("lcd_32", "CAN (CAN)"), ("lcd_09", "31.4"),
                           ("0xE01B", "134"), ("clear_faults", "1"), ("sync_clock", "1"),
                           ("write_register", '{"address":57353,"value":157}'), ("lcd_04", "26.81"),
                           ("ac_charge_limit", "35"), ("lcd_11", "NaN")]:
            self.send(key, value)
            self.assertIsNone(self.b.wait_command(0))
        self.send("lcd_04", "26.800000")
        old = self.b.wait_command(0)
        self.assertEqual((old.value, old.expected, old.chemistry), (134, 135, 9))
        self.assertEqual(self.process(replace(old, deadline=time.monotonic() - 1))["status"], "blocked")
        self.send("write_mode", "OFF"); self.send("write_mode", "ON")
        self.assertNotEqual(lease, self.b.panel.active_lease())
        self.assertEqual(self.process(old)["status"], "blocked")
        self.send("lcd_04", "26"); old = self.b.wait_command(0)
        self.b.offline(); self.b.publish(SAMPLE.copy(), PROFILE); self.send("write_mode", "ON")
        self.assertEqual(self.process(old)["status"], "blocked")
        self.assertEqual(self.wire.frames, [])

    def test_field_menu_04_from_panel_sends_one_fc06_not_a_block(self):
        self.wire.words[0xE01B] = 130
        self.b.publish(SAMPLE | {"bat_switch_to_line_v": 26}, PROFILE)
        lease = self.b.set_access(True)["token"]
        with patch.object(self.wire, "write", wraps=self.wire.write) as tx:
            self.b.submit_panel("lcd_04", "26,2", lease)
            receipt = self.process()
        self.assertEqual(self.wire.frames, [(3, 0xE000, 5), (3, 0xE00F, 16), (6, 0xE01B, 131), (3, 0xE00F, 16)])
        self.assertEqual(tx.call_args_list[2].args, (bytes.fromhex("01 06 E0 1B 00 83 8F AC"),))
        self.assertEqual(receipt, {"source": "panel", "menu": "04", "register": "0xE01B", "unit": "V",
            "status": "refused", "before": 26, "requested": 26.2, "readback": 26, "before_raw": 130,
            "requested_raw": 131, "readback_raw": 130, "exception": "0x0B", "ack": False})
        self.assertIsNone(self.b.wait_command(0))

    def test_four_common_setters_match_reference_fc06_bytes(self):
        # Generated independently with the four upstream Python setters at
        # edbba96 and minimalmodbus, using an in-memory transport, not a device.
        self.wire.words.update({0xE204: 0, 0xE20F: 0, 0xE20A: 380})
        lease = self.b.set_access(True)["token"]
        for key, payload, frame in [
            ("output_priority", "2", "01 06 E2 04 00 02 7F B2"),
            ("chg_source", "3", "01 06 E2 0F 00 03 CF B0"),
            ("total_charge_limit", "40", "01 06 E2 0A 01 90 9E 4C"),
            ("ac_charge_limit", "25", "01 06 E2 05 00 FA 2F F0"),
        ]:
            with self.subTest(key=key), patch.object(self.wire, "write", wraps=self.wire.write) as tx:
                self.b.submit_panel(key, payload, lease)
                self.assertEqual(self.process()["status"], "applied")
                writes = [c.args[0] for c in tx.call_args_list if c.args[0][1] != 3]
                self.assertEqual(writes, [bytes.fromhex(frame)])

    def test_thresholds_and_bms_current_refused_with_real_wire_exception_and_readback(self):
        for key, nr, text, physical, reg, word, before, actual in [
            ("lcd_04", "04", "26,8", 26.8, 0xE01B, 134, 135, 27), ("lcd_04", "04", "26", 26, 0xE01B, 130, 135, 27),
            ("lcd_05", "05", "29.2", 29.2, 0xE022, 146, 147, 29.4), ("lcd_05", "05", "29,600000", 29.6, 0xE022, 148, 147, 29.4),
            ("pv_charge_limit", "36", "60", 60, 0xE001, 600, 50, 5),
        ]:
            with self.subTest(nr=nr, text=text):
                self.send("write_mode", "ON"); self.wire.frames.clear()
                self.send(key, text); req = self.b.wait_command(0); self.send(key, text)  # even a queued duplicate
                self.assertEqual(self.wire.frames, [])  # never perform RTU I/O in the broker callback
                event = self.process(req)
                self.assertEqual(event, {"source": "mqtt", "menu": nr, "register": f"0x{reg:04X}", "status": "refused",
                    "unit": "A" if nr == "36" else "V", "requested": physical, "before": actual, "readback": actual,
                    "requested_raw": word, "before_raw": before, "readback_raw": before, "ack": False, "exception": "0x0B"})
                self.assertIn("refuzat de invertor", self.b.last_result)
                self.assertEqual(self.wire.frames[-1][0], 3)
                self.assertEqual(self.process()["status"], "blocked")
                self.send("write_mode", "ON"); self.send(key, text)  # repeated ON cannot reset hold
                self.assertIsNone(self.b.wait_command(0))
                self.assertEqual(self.wire.writes, [(6, reg, word)])
                self.send("write_mode", "OFF")
        self.assertEqual((self.wire.words[0xE004], self.wire.words[0xE215], self.wire.words[0xE21B]), (9, 1, 7))

    def test_verified_legacy_and_decimal_writes_and_noop_replay(self):
        self.send("write_mode", "ON")
        for key, value, addr, target in [("input_range", "Interval îngust, UPS (UPS)", 0xE20B, 1),
                                         ("buzzer", "Activat (ENA)", 0xE210, 1), ("ac_charge_limit", "25", 0xE205, 250),
                                         ("lcd_11", "31,400000", 0xE009, 157)]:
            with self.subTest(key=key):
                self.wire.frames.clear(); self.send(key, value); event = self.process()
                self.assertEqual((event["status"], event["ack"], event["exception"], event["readback_raw"]), ("applied", True, None, target))
                self.assertEqual(self.wire.writes, [(6, addr, target)])
                i = self.wire.frames.index((6, addr, target))
                for fc, start, n in (self.wire.frames[i-1], self.wire.frames[i+1]):
                    self.assertTrue(fc == 3 and start <= addr < start + n)
                self.send(key, value)
                self.assertEqual(self.process()["status"], "already_set")
                self.assertEqual(self.wire.writes, [(6, addr, target)])

    def test_stale_word_changed_pack_or_revocation_before_transmission(self):
        self.send("write_mode", "ON")
        self.send("lcd_11", "30.8"); self.wire.words[0xE009] = 156
        self.assertEqual(self.process()["status"], "stale")
        self.send("lcd_11", "30.8"); self.wire.words[0xE004] = 8
        self.assertEqual(self.process()["status"], "stale")
        self.wire.words.update({0xE004: 9, 0xE009: 158}); self.send("lcd_11", "30.8")
        # Revoke in the inter-frame delay AFTER the setting pre-read, just before TX.
        def revoke(_):
            if self.wire.frames and self.wire.frames[-1][:2] == (3, 0xE005):
                self.b.set_access(False)
        self.wire.frames.clear()
        with patch.object(app.time, "sleep", side_effect=revoke):
            event = self.process()
        self.assertEqual((event["status"], event["ack"]), ("blocked", None))
        self.assertEqual(self.wire.writes, [])

    def test_ack_unchanged_is_not_success_or_global_inhibit(self):
        self.wire.keep.add(0xE009)
        self.send("write_mode", "ON"); self.send("lcd_11", "31,4")
        event = self.process()
        self.assertEqual((event["status"], event["ack"], event["requested"], event["readback"]), ("unchanged", True, 31.4, 31.6))
        self.b.publish(SAMPLE.copy(), PROFILE)
        self.assertEqual(self.b.fresh_sample()["mqtt_held_commands"], ["lcd_11"])
        self.send("buzzer", "Activat (ENA)"); self.assertEqual(self.process()["status"], "applied")
        self.assertEqual(self.wire.writes, [(6, 0xE009, 157), (6, 0xE210, 1)])


if __name__ == "__main__":
    unittest.main()
