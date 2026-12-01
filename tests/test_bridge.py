"""Tests without a physical inverter, HA instance, or MQTT credentials."""
import json
import os
from pathlib import Path
import select
import struct
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ha-srne-modbus" / "app"))
import inverter_mqtt as srne

PROFILE = {"serial_number": "SN-TEST", "model_code": 21, "fw_app_version": 6.64}


class ModbusTests(unittest.TestCase):
    @unittest.skipUnless(hasattr(os, "openpty"), "requires a POSIX pseudo-terminal")
    def test_dc_over_serial(self):
        master, slave = os.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        mb = srne.ModbusRTU(os.ttyname(slave))
        mb.connect()
        self.addCleanup(mb.disconnect)
        with ThreadPoolExecutor(1) as executor:
            result = executor.submit(mb.read_registers, *srne.BLOCKS["dc"])
            self.assertTrue(select.select([master], [], [], 2)[0])
            request = os.read(master, 8)
            self.assertEqual(request[:6], bytes.fromhex("01 03 01 00 00 0F"))
            self.assertEqual(srne._crc16(b"123456789"), 0x4B37)
            self.assertEqual(request[6:], struct.pack("<H", srne._crc16(request[:6])))
            regs = [0] * 15
            regs[0], regs[1], regs[2], regs[7] = 71, 287, 0xFFEF, 3120
            body = struct.pack(">BBB15H", 1, 3, 30, *regs)
            os.write(master, body + struct.pack("<H", srne._crc16(body)))
            data = srne.parse_p01_dc(result.result(timeout=4))
        self.assertEqual((data["battery_soc"], data["battery_voltage"], data["battery_current"],
                          data["pv_voltage"]), (71, 28.7, -1.7, 312.0))

    def test_boundaries_and_legacy_options(self):
        self.assertTrue(all(1 <= length <= 32 for _, length in srne.BLOCKS.values()))
        mb = srne.ModbusRTU("unused")
        for count in (0, 33):
            with self.assertRaises(ValueError):
                mb.read_registers(0x100, count)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "options.json"
            saved = {"serial_port": "/dev/serial/by-path/example", "modbus_address": 7,
                     "mqtt_topic_prefix": "existing", "mqtt_user": "existing"}
            path.write_text(json.dumps(saved))
            self.assertEqual(srne.load_config(path), srne.DEFAULTS | saved)
            self.assertTrue(srne.load_config(path)["read_only"])
            self.assertEqual(srne.load_config(path)["baud_rate"], 9600)
            path.write_text("{}")
            with self.assertRaises(ValueError):
                srne.load_config(path)

    def test_read_only_blocks_both_write_functions(self):
        mb = srne.ModbusRTU("unused")
        with patch.object(mb, "_send") as send:
            self.assertFalse(mb.write_register(0xE204, 0))
            self.assertFalse(mb.write_registers(0x020C, [1, 2, 3]))
            send.assert_not_called()

    def test_write_ack_is_for_our_request(self):
        mb = srne.ModbusRTU("unused", read_only=False)
        mb._ser = Mock()
        mb._ser.read.side_effect = [srne._fc06(2, 0xE204, 1), srne._fc06(1, 0xE204, 1)]
        with patch.object(srne.time, "sleep"):
            self.assertFalse(mb.write_register(0xE204, 1))
            self.assertTrue(mb.write_register(0xE204, 1))
            echo = bytes.fromhex("01 10 02 0C 00 03")
            mb._ser.read.side_effect = [echo + struct.pack("<H", srne._crc16(echo))]
            self.assertTrue(mb.write_registers(0x020C, [1, 2, 3]))


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.client.is_connected.return_value = True
        self.mb = Mock(spec=srne.ModbusRTU, last_read_exception=None)
        self.enterContext(patch.object(srne.mqtt, "Client", return_value=self.client))
        self.cfg = srne.DEFAULTS | {"serial_port": "unused"}
        self.bridge = srne.MqttBridge(self.cfg)

    def connect(self):
        self.client.on_connect(self.client, None, {}, 0, None)

    def discovery_configs(self):
        return {c.args[0]: json.loads(c.args[1]) for c in self.client.publish.call_args_list
                if c.args[0].endswith("/config")}

    def test_critical_timeout_does_not_discover_scan_or_write(self):
        self.mb.read_registers.return_value = None
        with self.assertRaises(srne.serial.SerialException):
            srne.poll_session(self.mb, self.bridge, self.cfg)
        self.mb.read_registers.assert_called_once_with(0x0100, 15)
        self.client.publish.assert_not_called()
        self.mb.sync_rtc.assert_not_called()

    def test_serial_number_retry_does_not_create_a_model_based_device(self):
        self.mb.read_registers.return_value = None  # optional BMS config unreadable
        sample = {"battery_soc": 70, "battery_voltage": 28.7, "pv_voltage": 312}
        self.connect()
        self.enterContext(patch.object(srne, "read_fast", side_effect=[sample.copy(), sample.copy(), None]))
        info = self.enterContext(patch.object(srne, "read_product_info", side_effect=[{}, PROFILE]))
        self.enterContext(patch.object(srne, "read_panel", return_value={}))
        self.enterContext(patch.object(srne, "read_slow", return_value={}))
        self.enterContext(patch.object(srne.time, "sleep"))
        self.enterContext(patch.object(self.bridge, "wait_command", return_value=None))
        with self.assertRaises(srne.serial.SerialException):
            srne.poll_session(self.mb, self.bridge, self.cfg)
        self.assertEqual(info.call_count, 2)
        self.mb.sync_rtc.assert_not_called()
        deliveries = self.client.publish.call_args_list
        state_calls = [c for c in deliveries if c.args[0] == "srne/state"]
        self.assertEqual(len(state_calls), 2)
        self.assertFalse(state_calls[0].kwargs["retain"])
        unidentified, identified = (json.loads(c.args[1]) for c in state_calls)
        self.assertFalse(unidentified["profile_eligible"])
        self.assertIsNone(unidentified["profile_model"])
        self.assertNotIn("bms_reads", unidentified)  # no BMS probe before exact profile identification
        self.assertTrue(identified["profile_eligible"])
        self.assertEqual(identified["profile_model"], "HF2430S80-H")
        self.assertEqual(identified["bms_reads"]["32"]["problem"], "Fără răspuns FC03 valid")
        bms_calls = [c for c in self.mb.read_registers.call_args_list if c.args[0] in (0xE214, 0xE215, 0xE21B)]
        self.assertEqual(bms_calls, [call(0xE215, 1), call(0xE214, 2), call(0xE21B, 1)])
        self.assertNotIn("battery_charge_total_kwh", identified)
        configs = [c for c in deliveries if c.args[0].endswith("/config")]
        self.assertLess(deliveries.index(state_calls[0]), deliveries.index(configs[0]))
        for c in configs:
            self.assertEqual(json.loads(c.args[1])["device"]["identifiers"], ["srne_SN-TEST"])
            self.assertTrue(c.kwargs["retain"])
        sensor = self.discovery_configs()["homeassistant/sensor/srne_battery_voltage/config"]
        self.assertEqual((sensor["unique_id"], sensor["state_topic"]), ("srne_battery_voltage", "srne/state"))
        self.assertEqual(sensor["availability_topic"], "srne/availability")
        button = self.discovery_configs()["homeassistant/button/srne_power_off/config"]
        self.assertEqual(button["availability_template"], "offline")

    def test_model_correction_preserves_serial_identity_without_labelling_another_profile(self):
        for info, expected in [(PROFILE, "HF2430S80-H"), (PROFILE | {"fw_app_version": 6.63}, None),
                               (PROFILE | {"model_code": 22}, None), ({"serial_number": "SN-TEST"}, None)]:
            with self.subTest(info=info):
                self.client.reset_mock()
                srne.publish_discovery(self.client, self.cfg, info)
                configs = self.discovery_configs()
                self.assertTrue(configs)
                for cfg in configs.values():
                    self.assertEqual(cfg["device"]["identifiers"], ["srne_SN-TEST"])
                    self.assertEqual(cfg["device"].get("model"), expected)

    def test_late_mqtt_and_reconnect(self):
        publish = lambda: self.bridge.publish({"battery_soc": 42}, {"serial_number": "SN-TEST"})
        self.client.will_set.assert_called_once_with("srne/availability", "offline", qos=1, retain=True)
        self.client.is_connected.return_value = False
        publish()
        self.client.publish.assert_not_called()
        self.client.is_connected.return_value = True
        self.connect()
        publish()
        before = self.discovery_configs()
        self.assertIn("homeassistant/sensor/srne_battery_soc/config", before)
        self.client.publish.reset_mock()
        self.client.on_disconnect(self.client, None, {}, 128, None)  # Paho VERSION2
        self.connect()
        publish()
        self.assertEqual(self.discovery_configs(), before)
        self.assertIn(call("srne/availability", "online", qos=1, retain=True), self.client.publish.call_args_list)
        self.bridge.offline()
        self.assertEqual(self.client.publish.call_args_list[-1], call("srne/availability", "offline", qos=1, retain=True))

    def test_commands_require_opt_in_live_serial_and_nonretained_message(self):
        msg = SimpleNamespace(topic="srne/cmd/output_priority", payload=b"1.0", retain=False)
        self.connect()
        self.client.subscribe.assert_not_called()
        self.client.on_message(self.client, None, msg)
        self.mb.write_register.assert_not_called()
        # Explicitly opt in, but a broker connection alone is not a serial connection.
        self.cfg["read_only"] = False
        self.bridge = srne.MqttBridge(self.cfg)  # like an options restart, create an MQTT 5 client
        self.connect()
        self.client.subscribe.assert_called_once()
        subscription = self.client.subscribe.call_args
        self.assertEqual(subscription.args, ("srne/cmd/+",))
        options = subscription.kwargs["options"]
        self.assertEqual((options.QoS, options.retainAsPublished, options.retainHandling), (0, True, 2))
        self.client.on_message(self.client, None, msg)
        self.mb.write_register.assert_not_called()
        self.bridge.publish({}, {**PROFILE, "fw_app_version": 6.63})
        self.client.on_message(self.client, None, msg)
        self.assertIsNone(self.bridge.wait_command(0))
        self.bridge.publish({}, PROFILE)
        self.client.on_message(self.client, None, msg)
        self.assertIsNone(self.bridge.wait_command(0))  # remote opt-in alone does not arm R/W
        self.bridge.set_access(True, mqtt_request=True)
        msg.retain = True
        self.client.on_message(self.client, None, msg)
        self.assertIsNone(self.bridge.wait_command(0))
        msg.retain = False
        self.client.on_message(self.client, None, msg)
        self.mb.write_register.assert_not_called()  # not on Paho's thread
        request = self.bridge.wait_command(0)
        self.mb.read_registers.side_effect = [[0] * 10, [0] * 4 + [1] + [0] * 5]
        srne.perform_command(self.mb, self.bridge, request, None)
        self.mb.write_register.assert_called_once_with(0xE204, 1)
        self.assertIn("verificat prin recitire", self.bridge.last_result)
        self.assertIn("(UTI)", self.bridge.last_result)
        self.bridge.offline()
        self.client.on_message(self.client, None, msg)
        self.assertIsNone(self.bridge.wait_command(0))
        self.assertFalse(self.bridge.snapshot()["writable"])

    def test_usb_unplug_during_read_reopens_same_port(self):
        self.enterContext(patch.object(srne, "load_config", return_value=self.cfg))
        make_serial = self.enterContext(patch.object(srne, "ModbusRTU", return_value=self.mb))
        self.enterContext(patch.object(srne, "start_ingress"))
        bridge = self.enterContext(patch.object(srne, "MqttBridge")).return_value
        self.enterContext(patch.object(srne.time, "sleep"))
        self.mb.read_registers.side_effect = srne.TTYError(5, "Input/output error")
        self.mb.connect.side_effect = [None, KeyboardInterrupt]
        with self.assertRaises(KeyboardInterrupt):
            srne.main()
        make_serial.assert_called_once_with("unused", 9600, 1, read_only=False, write_guard=srne.deny_write)
        self.assertEqual(self.mb.connect.call_count, 2)
        bridge.offline.assert_called_once()
        bridge.stop.assert_called_once()

    def test_derived_energy_requires_real_totals_and_settings(self):
        with tempfile.TemporaryDirectory() as folder:
            reference = srne.BatteryEnergy(Path(folder))
            data = dict(PROFILE, battery_charge_total_ah=26240, bat_nominal_volt_v=24)
            reference.apply(data)
            self.assertNotIn("battery_charge_total_kwh", data)
            data.update(bat_float_chg_volt_v=31.6, bat_over_dischg_volt_v=24.2)
            reference.apply(data)
            self.assertEqual(data["battery_charge_total_kwh"], 732.10)
            self.assertNotIn("battery_discharge_total_kwh", data)
            # No false 0 on F034 timeout, no rescaling after threshold change or restart.
            new = dict(PROFILE, bat_float_chg_volt_v=30.0, bat_over_dischg_volt_v=21.0)
            new_session = srne.BatteryEnergy(Path(folder))
            new_session.apply(new)
            self.assertEqual(new["battery_v_ref_v"], 27.9)
            self.assertNotIn("battery_charge_total_kwh", new)
            new["battery_charge_total_ah"] = 26240
            new_session.apply(new)
            self.assertEqual(new["battery_charge_total_kwh"], 732.10)
            next(Path(folder).glob("*.json")).write_text("{bad")
            corrupt = dict(data); del corrupt["battery_charge_total_kwh"]
            srne.BatteryEnergy(Path(folder)).apply(corrupt)
            self.assertNotIn("battery_charge_total_kwh", corrupt)


if __name__ == "__main__":
    unittest.main()
