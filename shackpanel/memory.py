"""Memory banks, kept on the shack PC and shared by every panel."""
import json
import logging
import os
import secrets
import threading

log = logging.getLogger("memory")
MAX_BANKS, MAX_ITEMS = 40, 300


def _name(v):
    v = " ".join(str(v).split())[:40]
    if not v:
        raise ValueError("a name is needed")
    return v


class Memories:
    def __init__(self, path):
        self.path, self.lock = path, threading.Lock()
        self.banks = [{"id": "general", "name": "General", "items": []}]
        if path and path.exists():
            try:
                self.banks = json.loads(path.read_text(encoding="utf-8"))["banks"]
            except (ValueError, KeyError, OSError) as e:    # never overwrite a file we could not read
                spare = path.with_name(f"memories-unreadable-{secrets.token_hex(3)}.json")
                os.replace(path, spare)
                log.error("memories could not be read (%s); kept as %s", e, spare.name)

    def _bank(self, bid):
        for b in self.banks:
            if b["id"] == bid:
                return b
        raise ValueError("no such bank")

    def find(self, mid):
        for b in self.banks:
            for m in b["items"]:
                if m["id"] == mid:
                    return b, m
        raise ValueError("no such memory")

    def change(self, d, now):
        """`now` is the radio's present {freq, mode}, used when storing."""
        op = d["op"]
        with self.lock:
            if op == "addbank":
                if len(self.banks) >= MAX_BANKS:
                    raise ValueError("no room for more banks")
                self.banks.append({"id": secrets.token_hex(4), "name": _name(d["name"]), "items": []})
            elif op == "renamebank":
                self._bank(d["bank"])["name"] = _name(d["name"])
            elif op == "delbank":
                b = self._bank(d["bank"])
                if b["items"]:
                    raise ValueError("empty the bank first")
                if len(self.banks) == 1:
                    raise ValueError("the last bank has to stay")
                self.banks.remove(b)
            elif op == "add":
                b, name = self._bank(d["bank"]), _name(d["name"])
                if len(b["items"]) >= MAX_ITEMS:
                    raise ValueError("this bank is full")
                if not now:
                    raise ValueError("radio is not connected")
                b["items"].append({"id": secrets.token_hex(4), "name": name, **now})
            elif op == "edit":
                old, m = self.find(d["id"])
                new, name = self._bank(d["bank"]), _name(d["name"])
                if d.get("restore") and not now:
                    raise ValueError("radio is not connected")
                m["name"] = name
                if d.get("restore"):
                    m.update(now)
                if new is not old:
                    old["items"].remove(m)
                    new["items"].append(m)
            elif op == "del":
                b, m = self.find(d["id"])
                b["items"].remove(m)
            else:
                raise ValueError("unknown request")
            self._save()

    def _save(self):
        if self.path:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"banks": self.banks}, indent=1, ensure_ascii=False), encoding="utf-8")
            if self.path.exists():
                os.replace(self.path, self.path.with_suffix(".bak"))
            os.replace(tmp, self.path)
