"""P10 history on a single serial connection. Never acknowledge a live alarm here."""

import logging
import time
from dataclasses import dataclass

from panel import fault_text
from rtc import decode_clock

_LOG = logging.getLogger(__name__)
BASE, SLOT_WORDS, BANK = 0xF800, 16, 16


@dataclass(frozen=True)
class Scan:
    records: list[dict]
    slots_read: int
    capacity: int
    signature: tuple  # slot + all 16 words of each occupied slot (serial owner only)

    @property
    def complete(self):
        return self.slots_read == self.capacity

    def state(self):
        # Packed YY/month, day/hour, minute/second sort without choosing an epoch.
        ordered = sorted(self.records, key=lambda r: r["rtc_words"] if r["time_raw"] else [], reverse=True)
        data = {
            "fault_history": ordered,
            "fault_history_slots": self.slots_read,
            "fault_history_capacity": self.capacity,
        }
        if self.complete:  # otherwise neither the total nor the latest record is known
            data["fault_count"] = len(ordered)
            if ordered and ordered[0]["time_raw"]:
                data["latest_fault_desc"] = ordered[0]["desc"]
                if ordered[0]["time"]:  # never publish a guessed absolute timestamp to HA
                    data["latest_fault_time"] = ordered[0]["time"]
        return data


class FaultHistory:
    def __init__(self, mb, year_base=None):
        self.mb = mb
        self.year_base = year_base
        self.latest: Scan | None = None
        self.upper_bank_seen = False
        self.unchanged_signature = None  # scoped to this connection, not inferred from firmware version

    def state(self):
        return {**self.latest.state(), "fault_clear_held": self.unchanged_signature is not None}

    def refresh(self) -> Scan:
        records, signature = [], []
        readable = unsupported_upper = 0
        for slot in range(2 * BANK):
            address = BASE + slot * SLOT_WORDS
            words = self.mb.read_registers(address, SLOT_WORDS)
            if words is None and slot >= BANK and self.mb.last_read_exception == 2:
                unsupported_upper += 1  # CRC-checked illegal address, NOT timeout
                continue
            if not words or len(words) != SLOT_WORDS:
                break  # keep what was read; do not spend 32 timeouts on a broken link
            code = words[0]
            if code in (0xFFFF, 0x7FFF):
                if slot >= BANK and all(word == code for word in words):
                    unsupported_upper += 1
                continue  # missing header is neither a real LCD code nor a verified empty slot
            readable += 1
            if slot >= BANK:
                self.upper_bank_seen = True
            if code:  # zero is the protocol's explicit invalid/empty record
                signature.append((slot, tuple(words)))
                clock_words = list(words[1:4])
                stamp = decode_clock(clock_words, self.year_base)
                records.append(
                    {
                        "record": slot,
                        "code": code,
                        "desc": fault_text(code),
                        "time": stamp.when.isoformat(sep=" ") if stamp and stamp.when else None,
                        "time_raw": stamp.raw_label if stamp else None,
                        "rtc_words": clock_words,
                    }
                )
        # Both 16- and 32-slot layouts are documented. Once an upper slot has
        # been readable on this connection, never downgrade because it vanished.
        short = not self.upper_bank_seen and readable == BANK and unsupported_upper == BANK
        self.latest = Scan(records, readable, BANK if short else 2 * BANK, tuple(signature))
        if self.latest.complete and self.latest.signature != self.unchanged_signature:
            self.unchanged_signature = None
        _LOG.info(
            "P10: %d înregistrări, %d/%d poziții lizibile", len(records), readable, self.latest.capacity
        )
        return self.latest

    def clear(self, permitted, report) -> str:
        """Single guarded FC16 (one word). Retry only reads, never the command."""
        report("Citesc istoricul înainte de ștergere. Nu am trimis încă scrierea.")
        before = self.refresh()
        if not before.complete:
            return f"Istoric necitit integral ({before.slots_read}/{before.capacity} poziții); nu am scris."
        count = len(before.records)
        if not count:
            return f"Istoric deja gol ({before.slots_read} poziții verificate); nu am scris."
        if before.signature == self.unchanged_signature:
            return f"Istoric neschimbat ({count} înregistrări). ACK-ul anterior nu a avut efect; nu am repetat scrierea."
        if not permitted():  # P10 takes time: recheck lease, deadline and connection
            return "Comandă expirată sau R/W revocat înainte de ștergere; nu am scris."
        ack = self.mb.write_registers(0xDF02, [0x00CC])
        receipt = "ACK primit" if ack else self.mb.last_write_error
        report(
            f"Verific ștergerea în istoricul invertorului ({count} înainte; {receipt}). Așteaptă recitirea."
        )
        after = self.refresh()
        if ack and (not after.complete or after.records):
            time.sleep(1)  # allow for a deferred erase; the second pass is FC03 only
            after = self.refresh()
        if not after.complete:
            return (
                f"Ștergere neverificată: {after.slots_read}/{after.capacity} poziții recitite "
                f"({count} înregistrări înainte; {receipt})."
            )
        if not after.records:
            observation = f"{count} → 0 înregistrări ({after.slots_read} poziții recitite)."
            if ack:
                return f"Ștergere confirmată: {observation} Erorile LCD active nu se șterg."
            return f"Istoric gol la recitire: {observation} Scriere neconfirmată: {receipt}."
        if after.signature == before.signature:
            if ack:
                self.unchanged_signature = after.signature
                return (f"Istoric neșters: {count} → {count} înregistrări, aceleași înregistrări "
                        "(ACK primit, fără efect la recitire).")
            detail = "aceleași înregistrări"
        else:
            detail = "lista s-a schimbat, dar nu este goală"
        return f"Ștergere neconfirmată: {count} → {len(after.records)} înregistrări, {detail} ({receipt})."
