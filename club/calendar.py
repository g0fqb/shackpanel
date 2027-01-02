"""Bookings for the radio. A booking holds the radio for one member. With no booking, anyone may use it."""
import json
import os
import secrets
import time

SLOT, LENGTHS, MOST = 1800, (1800, 3600), 2     # bookings start on the half hour, last this long, and each member may have this many ahead
NO_SHOW = 600                                   # seconds without its owner on the radio before a booking is released
FAR = 366 * 86400


class Calendar:
    def __init__(self, path, note):
        self.path, self.note = path, note
        self.all = json.loads(path.read_text(encoding="utf-8")) if path and path.exists() else []
        self.seen = {}                          # booking id: when its owner was last on the radio

    def _save(self, new):
        """Saved before it takes effect, so a full disk changes nothing."""
        new = sorted(new, key=lambda b: b["start"])
        if self.path:
            part = self.path.with_name("bookings-new.json")
            part.write_text(json.dumps(new, indent=1), encoding="utf-8")
            os.replace(part, self.path)
        self.all = new
        self.seen = {k: v for k, v in self.seen.items() if any(b["id"] == k for b in new)}

    def _drop(self, gone):
        self._save([b for b in self.all if b not in gone])

    def active(self):
        now = time.time()
        return next((b for b in self.all if b["start"] <= now < b["end"]), None)

    def tidy(self, on="", seen=0):
        """Clears away finished bookings, and one whose owner has not come. on: who has the radio, last heard from at seen."""
        now, b = time.time(), self.active()
        if b and b["call"] == on:
            self.seen[b["id"]] = seen
        if b and now - max(b["start"], b["made"], self.seen.get(b["id"], 0)) > NO_SHOW:
            self._drop([b])
            self.note(b["call"], "was not on the radio for 10 minutes: booking released")
        if any(b["end"] <= now for b in self.all):
            self._drop([b for b in self.all if b["end"] <= now])

    def next_other(self, call):
        """The next booking, from now on, by somebody else."""
        return next((b for b in self.all if b["call"] != call and b["end"] > time.time()), None)

    def book(self, call, start, length, in_use_by=""):
        now = time.time()
        if type(start) is not int or start % SLOT or length not in LENGTHS:
            raise ValueError("bookings start on the hour or half hour, and last half an hour or an hour")
        if start + SLOT <= now:
            raise ValueError("that time has gone")
        if start > now + FAR:
            raise ValueError("that is more than a year away")
        clash = next((b for b in self.all if b["start"] < start + length and start < b["end"]), None)
        if clash:
            raise ValueError("you have already booked that time" if clash["call"] == call else
                             f"{clash['call']} has booked part of that hour. Choose half an hour, or another time" if clash["start"] > start
                             else f"{clash['call']} has just booked that time")
        if start <= now and in_use_by and in_use_by != call:
            raise ValueError(f"{in_use_by} is on the radio now. Choose a later time")
        if sum(b["call"] == call for b in self.all) >= MOST:
            raise ValueError("you already have two bookings. Cancel one, or wait until one has finished")
        self._save([*self.all, {"id": secrets.token_hex(8), "call": call, "start": start, "end": start + length, "made": int(now)}])
        self.note(call, f"booked {self.words(start)}, {length // 60} minutes")

    def cancel(self, who, ident, admin=False):
        b = next((b for b in self.all if b["id"] == ident), None)
        if not b:
            raise ValueError("that booking is no longer there")
        if b["call"] != who and not admin:
            raise ValueError("only the person who made a booking can cancel it")
        self._drop([b])
        self.note(who, f"cancelled {'their' if b['call'] == who else b['call'] + chr(39) + 's'} booking, {self.words(b['start'])}")

    def rename(self, old, new=None):
        """A member has a new callsign, or has gone."""
        if any(b["call"] == old for b in self.all):
            self._save([{**b, "call": new} if b["call"] == old else b for b in self.all if new or b["call"] != old])

    @staticmethod
    def words(at):
        return time.strftime("%d %b %H:%M UTC", time.gmtime(at))
