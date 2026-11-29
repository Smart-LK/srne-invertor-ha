"""Optional MQTT 5 integration test: live RETAIN forwarding is broker behavior, not a Paho mock."""
from pathlib import Path
from queue import Queue
import json
import shutil
import socket
import subprocess
import tempfile
from threading import Event
import unittest

from test_mqtt_settings import PROFILE, SAMPLE, SettingWire, app


@unittest.skipUnless(shutil.which("mosquitto"), "optional: install Mosquitto 2 to exercise a real MQTT 5 broker")
class BrokerTest(unittest.TestCase):
    def test_v311_automation_cannot_arm_or_write_with_retain_but_can_send_a_verified_setting(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        with tempfile.TemporaryDirectory() as tmp:
            conf = Path(tmp) / "test.conf"
            conf.write_text(f"listener {port} 127.0.0.1\nallow_anonymous true\npersistence false\n")
            broker = subprocess.Popen(["mosquitto", "-c", str(conf)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.addCleanup(broker.wait, timeout=5)
            self.addCleanup(broker.terminate)
            client = app.mqtt.Client(app.mqtt.CallbackAPIVersion.VERSION2, client_id="test-automation")
            connected, subscribed = Event(), Event()
            messages = Queue()
            client.on_connect = lambda c, *_: c.subscribe([("srne/command_result", 0), ("srne/setting_result", 0), ("srne/write_mode", 0)])
            client.on_subscribe = lambda *_: connected.set()
            client.on_message = lambda c, u, msg: messages.put((msg.topic, msg.payload))
            client.connect_async("127.0.0.1", port); client.loop_start()
            self.addCleanup(client.loop_stop); self.addCleanup(client.disconnect)
            self.assertTrue(connected.wait(6), "Could not connect to the loopback test broker")

            def send(key, payload, *, retain=False):
                message = client.publish("srne/cmd/" + key, payload, qos=1, retain=retain)
                message.wait_for_publish(timeout=3)
                self.assertTrue(message.is_published())

            def wait(topic, prefix=b""):
                while True:
                    name, payload = messages.get(timeout=3)
                    if name == "srne/" + topic and payload.startswith(prefix):
                        return payload

            # Stored before the bridge subscribes. Never arm on startup.
            send("write_mode", "ON", retain=True); send("lcd_11", "31.4", retain=True)
            b = app.MqttBridge(app.DEFAULTS | dict(read_only=False, mqtt_port=port, mqtt_host="127.0.0.1", mqtt_write_allowlist=["11"]))
            b.client.on_subscribe = lambda *_: subscribed.set()
            b.start(); self.addCleanup(b.stop)
            self.assertTrue(subscribed.wait(5))
            b.publish(SAMPLE.copy(), PROFILE)
            self.assertFalse(b.panel.active_lease())
            self.assertIsNone(b.wait_command(0))
            send("write_mode", "ON"); wait("write_mode", b"ON")
            # Even a *live* retained PUBLISH from a 3.1.1 client must not change
            # the lease or enter the queue. The next error serves as a delivery fence.
            send("write_mode", "OFF", retain=True); send("lcd_11", "31.4", retain=True)
            send("write_mode", "invalid"); self.assertIn(b"ON sau OFF", wait("command_result"))
            self.assertTrue(b.panel.active_lease()); self.assertIsNone(b.wait_command(0))
            send("lcd_11", "31,400000"); req = b.wait_command(3); self.assertIsNotNone(req)
            mb = app.ModbusRTU("sim", read_only=False, write_guard=lambda: b.permits(req))
            wire = mb._ser = SettingWire()
            app.perform_command(mb, b, req, None)
            event = json.loads(wait("setting_result"))
            self.assertEqual((event["status"], event["before_raw"], event["readback"]), ("applied", 158, 31.4))
            self.assertEqual(wire.writes, [(6, 0xE009, 157)])
            send("write_mode", "OFF"); wait("write_mode", b"OFF"); self.assertFalse(b.panel.active_lease())
