"""The command's serial receipt is not the history, and the history is not the LCD."""

import itertools
import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ha-srne-modbus" / "app"))
import inverter_mqtt as app
from battery_source import provenance, read_bms_state
from panel import active_faults, fault_text


class HistoryWire:
    """RTU device with one active alarm and an independent, optionally slow P10 erase."""

    def __init__(
        self, *, erase_at=2, reject=False, wrong_ack=False, lost_ack=False, new_fault=False, upper="normal", revision=196
    ):
        self.wrong_ack, self.lost_ack, self.new_fault = wrong_ack, lost_ack, new_fault
        self.revision = revision
        self.reads = []
        self.scan = 0
        self.erase_at, self.reject, self.upper = erase_at, reject, upper
        self.writes = []
        self.reply = b""
        self.active = [14, 0, 0, 0]

    def reset_input_buffer(self):
        self.reply = b""

    def read(self, size):
        data, self.reply = self.reply[:size], self.reply[size:]
        return data

    def write(self, frame):
        unit, fc, addr, count = struct.unpack(">BBHH", frame[:6])
        assert unit == 1 and app._crc16(frame[:-2]) == int.from_bytes(frame[-2:], "little")
        if fc == 3:
            self.reads.append((addr, count))
            if addr == 0x001C:
                assert count == 1
                words = [self.revision]
            elif addr == 0x0204:
                words = self.active
            else:
                assert addr in range(0xF800, 0xF900 if self.revision == 170 else 0xFA00, 16) and count == 16
                if addr == 0xF800:
                    self.scan += 1
                empty = self.writes and not self.reject and self.scan >= self.erase_at
                words = [0] * 16
                if addr == 0xF820 and not empty:
                    words[:4] = [21, (24 << 8) + 11, (29 << 8) + 10, 1]
                if addr == 0xF810 and empty and self.new_fault:
                    words[0] = 14
            if addr >= 0xF900 and self.upper == "illegal":
                pdu = bytes([1, 0x83, 2])
            else:
                if addr >= 0xF900 and (self.upper == "padding" or self.upper == "lost" and self.writes):
                    words = [0xFFFF] * count
                pdu = struct.pack(f">BBB{count}H", unit, 3, count * 2, *words)
        else:
            # Only the single expected erase for this simulated revision.
            self.writes.append(frame)
            expected = "01 06 DF 05 00 01" if self.revision == 170 else "01 10 DF 02 00 01 02 00 CC"
            assert frame[:-2] == bytes.fromhex(expected)
            pdu = bytes([1, fc | 0x80, 3]) if self.reject else frame[:6]
            if self.lost_ack:
                return  # command applied, but no response on the wire
            if self.wrong_ack:
                pdu = frame[:5] + b"\x02"  # valid CRC but wrong FC06 value / FC16 count
        self.reply = pdu + struct.pack("<H", app._crc16(pdu))


class ClearTests(unittest.TestCase):
    def execute(self, *, expect_write=True, **options):
        mb = app.ModbusRTU("sim", read_only=False)
        wire = mb._ser = HistoryWire(**options)
        bridge = Mock()
        bridge.permits.return_value = True
        request = app.Request("clear_faults", 1, 0, float("inf"))
        history = app.FaultHistory(mb, protocol_raw=wire.revision, clear_map={170: "v1_7", 196: "v1_96", 204: "v2_04"}[wire.revision])
        # Advance synthetic time even when the simulated device sends no ACK.
        with (
            patch.object(app.time, "sleep"),
            patch.object(app.time, "monotonic", side_effect=itertools.count(0, 0.05).__next__),
        ):
            app.perform_command(mb, bridge, request, history)
            live = active_faults(mb.read_registers(0x0204, 4))
        self.assertEqual(len(wire.writes), int(expect_write))
        self.assertEqual(live["active_faults_lcd"], ["LCD 14: Suprasarcină la ieșirea invertorului"])
        return wire.scan, history.latest.state(), bridge.report.call_args.args[0]

    def test_delayed_erase_reads_twice_after_one_write(self):
        scans, state, msg = self.execute(erase_at=3)
        self.assertEqual(scans, 3)
        self.assertEqual(state["fault_count"], 0)
        self.assertIn("Ștergere confirmată: 1 → 0", msg)

    def test_only_the_selected_edition_specific_erase_frame_is_sent(self):
        for revision, count in [(170, 16), (196, 32), (204, 32)]:
            with self.subTest(revision=revision):
                _, state, msg = self.execute(revision=revision)
                self.assertEqual(state["fault_history_slots"], count)
                self.assertIn("Ștergere confirmată: 1 → 0", msg)
                _, _, msg = self.execute(revision=revision, wrong_ack=True)
                self.assertIn("Scriere neconfirmată", msg)  # no fallback to the other erase frame

    def test_ack_without_effect_is_failure(self):
        scans, state, msg = self.execute(erase_at=100)
        self.assertEqual(scans, 3)
        self.assertEqual(state["fault_count"], 1)
        self.assertIn("Istoric neșters: 1 → 1", msg)
        self.assertIn("aceleași înregistrări", msg)

    def test_hold_uses_occupied_slot_content_not_just_count_date_and_code(self):
        # Field case: ACK, 16 still occupied out of 32 readable. Partial reads
        # must not clear the hold, and a read-only refresh can detect real change.
        mb = Mock(last_read_exception=None)
        slots = [[31, 0x180B, 0x1C10, 0x3835] + [0] * 12 if i < 16 else [0] * 16 for i in range(32)]
        mb.read_registers.side_effect = lambda addr, n: [196] if addr == 0x001C else slots[(addr - 0xF800) // 16]
        mb.write_registers.return_value = True
        h = app.FaultHistory(mb, protocol_raw=196, clear_map="v1_96")
        with patch.object(app.time, "sleep"):
            self.assertIn("Istoric neșters: 16 → 16", h.clear(lambda: True, Mock()))
            self.assertTrue(h.state()["fault_clear_held"])
            self.assertEqual(h.state()["fault_count"], 16)
            self.assertIn("nu am repetat scrierea", h.clear(lambda: True, Mock()))
            h.observe_revision(None)
            h.refresh()
            self.assertTrue(h.state()["fault_clear_held"])
            h.observe_revision(170)
            slots[0][15] += 1  # a different map cannot release this connection's hold
            h.refresh()
            self.assertTrue(h.state()["fault_clear_held"])
            h.observe_revision(196)
            slots[0][15] -= 1
            slots[31] = None; h.refresh()
            self.assertTrue(h.state()["fault_clear_held"])
            self.assertNotIn("fault_count", h.state())
            slots[31] = [0] * 16; slots[0][15] = 42; h.refresh()
            self.assertEqual(h.state()["fault_count"], 16)
            self.assertFalse(h.state()["fault_clear_held"])
        mb.write_registers.assert_called_once_with(0xDF02, [0x00CC])
        mb.write_register.assert_not_called()

    def test_v196_short_or_disappearing_bank_is_incomplete_never_a_smaller_capacity(self):
        for upper in ("padding", "illegal"):
            with self.subTest(upper=upper):
                scans, state, msg = self.execute(upper=upper, expect_write=False)
                self.assertEqual(scans, 1)
                self.assertNotIn("fault_count", state)
                self.assertIn("16/32 poziții", msg)
        scans, state, msg = self.execute(upper="lost")
        self.assertEqual(scans, 3)
        self.assertNotIn("fault_count", state)
        self.assertIn("neverificată", msg)

    def test_exception_is_not_retried_or_reported_as_a_clear(self):
        scans, state, msg = self.execute(reject=True)
        self.assertEqual(scans, 2)
        self.assertEqual(state["fault_count"], 1)
        self.assertIn("excepție Modbus 0x03", msg)
        self.assertIn("neconfirmată", msg)

    def test_invalid_receipt_and_new_records_have_distinct_results(self):
        for receipt in ({"wrong_ack": True}, {"lost_ack": True}):
            with self.subTest(receipt=receipt):
                scans, state, msg = self.execute(**receipt)
                self.assertEqual(scans, 2)
                self.assertEqual(state["fault_count"], 0)
                self.assertIn("Istoric gol la recitire: 1 → 0", msg)
                self.assertIn("Scriere neconfirmată", msg)
        scans, state, msg = self.execute(new_fault=True)
        self.assertEqual(scans, 3)
        self.assertEqual(state["fault_history"][0]["code"], 14)
        self.assertIn("neconfirmată: 1 → 1", msg)
        self.assertIn("lista s-a schimbat", msg)

    def test_unreadable_or_empty_baseline_never_writes_even_when_permitted(self):
        mb = Mock(last_read_exception=None)
        zero, filler = [0] * 16, [0xFFFF] * 16
        for reads, slots, count in [
            ([None], 0, None),
            ([filler] * 32, 0, None),
            ([zero] * 32, 32, 0),
            ([filler] + [zero] * 31, 31, None),
            ([zero] * 16 + [None], 16, None),
            ([zero] * 16 + [[0xFFFF] + [0] * 15] + [filler] * 15, 16, None),
            ([[21] + [0] * 15, None], 1, None),
        ]:
            with self.subTest(slots=slots, count=count):
                mb.read_registers.side_effect = reads
                history = app.FaultHistory(mb, protocol_raw=196, clear_map="v1_96")
                msg = history.clear(lambda: True, Mock())
                self.assertIn("nu am scris", msg)
                self.assertEqual(history.latest.slots_read, slots)
                self.assertEqual(history.latest.state().get("fault_count"), count)
        mb.write_registers.assert_not_called()
        mb.write_register.assert_not_called()

    def test_known_upper_bank_cannot_silently_shrink_on_later_poll_or_baseline(self):
        mb = Mock(last_read_exception=None)
        history = app.FaultHistory(mb, protocol_raw=196, clear_map="v1_96")
        full = [[21] + [0] * 15] + [[0] * 16] * 31
        shortened = full[:16] + [[0x7FFF] * 16] * 16
        mb.read_registers.side_effect = full + shortened + shortened
        self.assertEqual(history.refresh().state()["fault_count"], 1)
        self.assertNotIn("fault_count", history.refresh().state())
        self.assertIn("16/32", history.clear(lambda: True, Mock()))
        mb.write_registers.assert_not_called()


class ClearAccessTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(app.mqtt, "Client"))
        self.enterContext(patch.object(app, "Timer"))
        self.b = app.MqttBridge(app.DEFAULTS | {"read_only": False, "fault_history_clear_map": "v1_96", "mqtt_write_allowlist": ["25", "clear_faults"]})
        self.b.publish({"protocol_version_raw": 196}, {"serial_number": "SIM", "model_code": 21, "fw_app_version": 6.64})
        self.token = self.b.set_access(True)["token"]

    def test_duplicate_survives_neither_queue_nor_worker_handoff(self):
        b = self.b
        b.submit_panel("clear_faults", "1", self.token)
        with self.assertRaisesRegex(RuntimeError, "deja în curs"):
            b.submit("clear_faults", "1")
        self.assertEqual(b.wait_command(0).key, "clear_faults")
        self.assertTrue(b.snapshot(self.token)["clearing_history"])
        with self.assertRaisesRegex(RuntimeError, "deja în curs"):
            b.submit_panel("clear_faults", "1", self.token)
        self.assertIsNone(b.wait_command(0))

    def test_cancellation_and_full_queue_release_busy_marker(self):
        b = self.b
        b.submit("buzzer", "Activat (ENA)")
        with self.assertRaisesRegex(RuntimeError, "așteaptă deja"):
            b.submit("clear_faults", "1")
        self.assertFalse(b.clearing_history.is_set())
        b.wait_command(0)
        b.submit("clear_faults", "1")
        b.set_access(False)
        self.assertFalse(b.snapshot()["clearing_history"])
        self.assertIsNone(b.wait_command(0))

    def test_lease_and_deadline_are_rechecked_after_the_last_baseline_slot(self):
        b = self.b
        for revoke in (False, True):
            with self.subTest(revoke=revoke):
                token = b.set_access(True)["token"]
                b.submit_panel("clear_faults", "1", token)
                req = b.wait_command(0)
                mb = Mock()
                now = req.deadline - 15

                def read(addr, size):
                    nonlocal now
                    if addr == 0xF9F0:
                        if revoke:
                            b.set_access(False)
                        else:
                            now = req.deadline
                    return [21 if addr == 0xF800 else 0] + [0] * 15

                mb.read_registers.side_effect = read
                with patch.object(app.time, "monotonic", side_effect=lambda: now):
                    app.perform_command(mb, b, req, app.FaultHistory(mb, protocol_raw=196, clear_map="v1_96"))
                self.assertEqual(mb.read_registers.call_count, 32)
                self.assertIn("nu am scris", b.last_result)
                mb.write_registers.assert_not_called()
                mb.write_register.assert_not_called()
                b.clearing_history.clear()  # serial owner's finally


class MenuAndLCDTests(unittest.TestCase):
    def test_independent_short_reads_for_lcd_32_and_33(self):
        # Like iPower, prefer direct one-word reads; a real zero IS a value.
        for mode, label in [(0, "Dezactivat (DIS)"), (1, "RS485 (485)"), (2, "CAN (CAN)")]:
            with self.subTest(mode=mode):
                mb = Mock(last_read_exception=None)
                mb.read_registers.side_effect = lambda addr, n: {(0xE215, 1): [mode], (0xE21B, 1): [7]}[addr, n]
                state = read_bms_state(mb, app.BLOCKS, [21, 0, 0, 0], 196)
                self.assertEqual(mb.read_registers.call_args_list, [call(0xE215, 1), call(0xE21B, 1)])
                self.assertEqual((state["lcd_bms_bus"], state["bms_interface_code"], state["bms_protocol"]), (label, mode, 7))
                self.assertEqual(state["bms_link"], "configured" if mode else "open")
                self.assertIsNone(state["bms_reads"]["32"]["problem"])
                self.assertEqual(state["bms_reads"]["32"]["trace"], f"FC03 0xE215 × 1 → 0xE215 = 0x{mode:04X}")
                mb.write_register.assert_not_called()
                mb.write_registers.assert_not_called()

    def test_pair_compatibility_only_when_direct_read_has_no_word(self):
        mb = Mock(last_read_exception=2)
        for missing in (None, [], [1, 2]):
            with self.subTest(direct=missing):
                mb.read_registers.reset_mock()
                mb.read_registers.side_effect = [missing, [0, 1], [7]]
                state = read_bms_state(mb, app.BLOCKS, [21, 0, 0, 0], 196)
                self.assertEqual(mb.read_registers.call_args_list, [call(0xE215, 1), call(0xE214, 2), call(0xE21B, 1)])
                self.assertEqual(state["bms_loop_status"], "Buclă închisă (RS485 · SRNE/WOW)")
                self.assertIn("BMS prin invertor", state["battery_soc_label"])
                self.assertIn("BMS prin invertor", state["battery_voltage_label"])
                self.assertIn("; FC03 0xE214 × 2 → 0xE215 = 0x0001", state["bms_reads"]["32"]["trace"])
        self.assertEqual(provenance(1, 0, [0] * 4)["bms_protocol_name"], "PACE")

    def test_missing_or_unmapped_interface_is_not_inferred_from_protocol_or_previous_sample(self):
        mb = Mock(last_read_exception=None)
        mb.read_registers.side_effect = [[1], [7]]
        self.assertEqual(read_bms_state(mb, app.BLOCKS, [0]*4, 196)["lcd_bms_bus"], "RS485 (485)")
        for reads, exc, raw, problem in [
            ([[0x7FFF]], None, 0x7FFF, "indisponibilă (0x7FFF)"),
            ([[0xFFFF]], None, 0xFFFF, "indisponibilă (0xFFFF)"),
            ([[0x0101]], None, 257, "nedocumentat: 257"),
            ([None, [0, 0xFFFF]], 2, 0xFFFF, "indisponibilă (0xFFFF)"),
            ([None, None], 2, None, "Excepție Modbus 0x02"),
            ([None, None], None, None, "Fără răspuns FC03 valid"),
        ]:
            with self.subTest(reads=reads, exc=exc):
                mb.last_read_exception = exc
                mb.read_registers.reset_mock()
                mb.read_registers.side_effect = [*reads, [7]]
                state = read_bms_state(mb, app.BLOCKS, [0]*4, 196)
                info = state["bms_reads"]["32"]
                self.assertEqual(info["raw"], raw)
                self.assertIn(problem, info["problem"])
                self.assertEqual(mb.read_registers.call_count, len(reads) + 1)
                self.assertEqual("0xE214 × 2" in info["trace"], len(reads) == 2)
                self.assertEqual(state["bms_protocol"], 7)
                self.assertEqual(state["bms_link"], "unknown")
                self.assertNotIn("lcd_bms_bus", state)
                self.assertNotIn("bms_interface_code", state)
                outcome = app.change_setting(mb, app.LCD_BY_NUMBER["32"], 1, lambda: True)
                self.assertEqual(outcome.status, "blocked")
        mb.write_register.assert_not_called()
        mb.write_registers.assert_not_called()

    def test_each_bms_exception_belongs_to_its_own_rtu_request(self):
        mb = app.ModbusRTU("simulated")
        wire = mb._ser = Mock()
        replies = [bytes.fromhex(s) for s in ("01 83 02", "01 83 04", "01 03 02 00 07")]
        wire.read.side_effect = [pdu + struct.pack("<H", app._crc16(pdu)) for pdu in replies]
        with patch.object(app.time, "sleep"):
            state = read_bms_state(mb, app.BLOCKS, [0] * 4, 196)
        self.assertEqual([c.args[0] for c in wire.write.call_args_list],
                         [app._fc03(1, addr, n) for addr, n in [(0xE215, 1), (0xE214, 2), (0xE21B, 1)]])
        self.assertEqual(state["bms_reads"]["32"]["trace"],
                         "FC03 0xE215 × 1 → Excepție Modbus 0x02; FC03 0xE214 × 2 → Excepție Modbus 0x04")
        self.assertEqual(state["bms_protocol"], 7)
        self.assertIsNone(mb.last_read_exception)  # the last FC03 succeeded; earlier evidence survived

    def test_bad_protocol_does_not_hide_a_readable_interface(self):
        mb = Mock(last_read_exception=2)
        mb.read_registers.side_effect = [[2], None]
        state = read_bms_state(mb, app.BLOCKS, [0] * 4, 196)
        self.assertEqual(state["lcd_bms_bus"], "CAN (CAN)")
        self.assertEqual(state["bms_link"], "unknown")
        self.assertNotIn("bms_protocol", state)
        self.assertEqual(state["bms_reads"]["33"]["problem"], "Excepție Modbus 0x02")
        mb.read_registers.reset_mock()
        mb.read_registers.side_effect = [[0]]
        self.assertEqual(app.read_setting(mb, 0xE21B), 0)  # readback of menu 33 needs only E21B
        mb.read_registers.assert_called_once_with(0xE21B, 1)

    def test_no_false_healthy_or_unconfirmed_nag_from_missing_menus_or_faults(self):
        for mode, proto, faults in [
            (None, 7, [0] * 4),
            (1, None, [0] * 4),
            (1, 0xFFFF, [0] * 4),
            (1, 7, None),
            (1, 7, [0, 0, 0, 0xFFFF]),
        ]:
            state = provenance(mode, proto, faults, 196)
            self.assertIsNone(state["bms_loop_status"])
            self.assertEqual(state["bms_link"], "unknown")
            self.assertEqual(
                (state["battery_voltage_label"], state["battery_soc_label"]),
                ("Tensiune acumulator", "SOC acumulator"),
            )
        self.assertEqual(provenance(None, None, [58, 0xFFFF, 0, 0])["bms_link"], "lost")
        self.assertIn("LCD 58", provenance(1, 7, [58, 0, 0, 0])["bms_loop_status"])

    def test_short_fault_read_repairs_filler_but_failed_read_keeps_known_alarm(self):
        for original, short, want in [
            ([0xFFFF] * 4, [1, 21, 21, 111], [1, 21, 111]),
            ([14, 0xFFFF, 0, 0], None, [14]),
            ([14, 0xFFFF, 0xFFFF, 0], [0xFFFF, 58, 0xFFFF, 0], [14, 58]),
            ([0xFFFF] * 4, None, []),
        ]:
            mb = Mock()
            mb.read_registers.side_effect = [[0] * 15, [0] * 16, original + [0] * 27, short, None, None, None]
            with patch.object(app.time, "sleep"):
                data = app.read_fast(mb)
            self.assertEqual(data["active_faults_lcd"], [f"LCD {fault_text(code)}" for code in want])
            self.assertIs(data["fault_active"], True if want else None)
            self.assertIn(call(0x0204, 4), mb.read_registers.call_args_list)
        self.assertEqual(active_faults([0] * 4)["active_faults_lcd"], [])


if __name__ == "__main__":
    unittest.main()
