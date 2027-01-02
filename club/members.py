"""Club members: who may log in, what they may do, and where their licence lets them transmit.

Bands and powers are from Ofcom's Amateur Radio Licence Conditions Booklet OFW611, 21 February 2024, Schedule 1.
Condition 6(7): under a club licence only a Full licence holder may operate unsupervised. That is what rule "club" means.
The app is given these rights when it connects. ShackPanel cannot transmit yet, so for now it only shows them.
"""
import hmac
import json
import logging
import os
import re
import secrets
import threading
import time

from shackpanel.passwords import hash_password, password_ok

log = logging.getLogger("members")
LISTEN = "Listen only"                                  # no licence needed: may tune and listen, and never transmit
LICENCES, ROLES, RULES = ("Foundation", "Intermediate", "Full"), ("member", "admin"), ("club", "own")
SESSION = {"web": 7 * 86400, "app": 90 * 86400}        # how long a login lasts in a browser, and in a member's ShackPanel
TEMPORARY = 7 * 86400                                   # a temporary password not used by then stops working
LOG_KEEP = 500
# band: [(from Hz, to Hz, most watts for Foundation, Intermediate, Full)]
_K = 1000
BANDS = {
    "1.8": [(1810 * _K, 1850 * _K, 25, 100, 1000), (1850 * _K, 2000 * _K, 25, 32, 32)],
    "3.5": [(3500 * _K, 3800 * _K, 25, 100, 1000)],
    "5": [(int(a * _K), int(b * _K), 0, 0, 100) for a, b in (
        (5258.5, 5264), (5276, 5284), (5288.5, 5292), (5298, 5307), (5313, 5323), (5333, 5338), (5354, 5358),
        (5362, 5374.5), (5378, 5382), (5395, 5401.5), (5403.5, 5406.5))],
    "7": [(7000 * _K, 7200 * _K, 25, 100, 1000)],
    "10": [(10100 * _K, 10150 * _K, 25, 100, 400)],
    "14": [(14000 * _K, 14350 * _K, 25, 100, 1000)],
    "18": [(18068 * _K, 18168 * _K, 25, 100, 1000)],
    "21": [(21000 * _K, 21450 * _K, 25, 100, 1000)],
    "24": [(24890 * _K, 24990 * _K, 25, 100, 1000)],
    "28": [(28000 * _K, 29700 * _K, 25, 100, 1000)],
    "50": [(50000 * _K, 51000 * _K, 25, 100, 1000), (51000 * _K, 52000 * _K, 25, 100, 100)],
    "70": [(70000 * _K, 70500 * _K, 25, 100, 160)],
    "144": [(144000 * _K, 146000 * _K, 25, 100, 1000)],
    # 431 to 432 is left out: it may not be used within 100 km of London, and we do not know where the radio is
    "430": [(430000 * _K, 431000 * _K, 25, 40, 40), (432000 * _K, 440000 * _K, 25, 100, 400)],
    "1200": [(1240000 * _K, 1300000 * _K, 0, 100, 400)],
}
OWNER = {"call": "", "name": "Site password", "licence": "", "role": "admin", "bands": None}


def callsign(v):
    v = str(v or "").strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{1,3}[0-9][A-Z0-9]{0,3}[A-Z]", v):
        raise ValueError("that does not look like a callsign")
    return v


def username(v):
    """What a listen only member logs in with, as they may have no callsign. Others can see it while they have the radio."""
    v = str(v or "").strip().upper()
    if not re.fullmatch(r"(?=.*[A-Z])[A-Z0-9][A-Z0-9-]{1,14}[A-Z0-9]", v):
        raise ValueError("a username is 3 to 16 letters and numbers, with no spaces")
    return v


NOBODY = hash_password(secrets.token_hex(16))       # so an unknown callsign takes as long to refuse as a known one


def rights(user, rule):
    """([(from Hz, to Hz, watts)], why): where this person may transmit, and the reason if it is nowhere."""
    if user["licence"] == LISTEN:
        return [], "this is a listen only account"
    if user["licence"] not in LICENCES:
        return [], "log in with your callsign to transmit"
    if rule == "club" and user["licence"] != "Full":
        return [], "under the club licence only a Full licence holder may operate unsupervised"
    col = 2 + LICENCES.index(user["licence"])
    return [(seg[0], seg[1], seg[col]) for band, segs in BANDS.items() if user["bands"] is None or band in user["bands"]
            for seg in segs if seg[col]], ""


def tuning(bands):
    """[(from Hz, to Hz)] the radio may be tuned to, with neighbouring pieces joined."""
    out = []
    for a, b in sorted(seg[:2] for band in bands for seg in BANDS[band]):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(b, out[-1][1]))
        else:
            out.append((a, b))
    return out


class Members:
    def __init__(self, path=None):
        self.path, self.lock = path, threading.RLock()
        self.key, self.rule, self.people, self.log = secrets.token_hex(32), "club", {}, []
        if path and path.exists():          # if it cannot be read, stop rather than start with nobody barred
            d = json.loads(path.read_text(encoding="utf-8"))
            self.key, self.rule, self.people = d["key"], d["rule"], d["members"]
        self.logfile = path.with_name("members-log.jsonl") if path else None
        if self.logfile and self.logfile.exists():
            for line in self.logfile.read_text(encoding="utf-8").splitlines()[-LOG_KEEP:]:
                try:
                    self.log.append(json.loads(line))
                except ValueError:
                    pass

    def __bool__(self):
        return bool(self.people)

    def _save(self, people=None, rule=None):
        """Saved before it takes effect, so a full disk changes nothing."""
        people, rule = self.people if people is None else people, rule or self.rule
        if self.path:
            part = self.path.with_name("members-new.json")
            part.touch(0o600)
            part.write_text(json.dumps({"key": self.key, "rule": rule, "members": people}, indent=1), encoding="utf-8")
            os.replace(part, self.path)
        self.people, self.rule = people, rule

    def note(self, who, what):
        e = {"at": int(time.time()), "who": who or "site password", "what": what}
        with self.lock:
            self.log = [*self.log[-LOG_KEEP + 1:], e]
            if self.logfile:
                try:
                    with self.logfile.open("a", encoding="utf-8") as f:
                        f.write(json.dumps(e) + "\n")
                except OSError as err:
                    log.warning("could not write the activity log: %s", err)

    # ---- logging in
    def user(self, call):
        p = self.people.get(call)
        return {"call": call, **{k: p[k] for k in ("name", "licence", "role", "bands", "must_change")}} if p and p["active"] else None

    def check(self, call, password):
        try:
            call = username(call)           # every callsign is a good username too
        except ValueError:
            call = ""
        p = self.people.get(call)
        good = password_ok(password, p["hash"] if p else NOBODY)
        if good and p["must_change"] and time.time() > p.get("expires", 0):
            raise ValueError("that temporary password has expired. Ask an administrator for a new one")
        return call if good and p and p["active"] else None

    def _sign(self, call, until, kind):
        # the password is part of it, so changing the password ends every session
        return hmac.new(self.key.encode(), f"{kind}|{call}|{until}|{self.people[call]['hash']}".encode(), "sha256").hexdigest()

    def session(self, call, kind):
        """A key that stands in for the password. One for the app does not open the website, nor the other way round."""
        until = int(time.time()) + SESSION[kind]
        return f"{call}.{until}.{self._sign(call, until, kind)}"

    def from_session(self, cookie, kind):
        call, _, rest = cookie.partition(".")
        until, _, sig = rest.partition(".")
        if call not in self.people or not until.isdecimal() or len(until) > 12 or int(until) < time.time() or not sig.isascii():
            return None
        return self.user(call) if hmac.compare_digest(sig, self._sign(call, until, kind)) else None

    # ---- the admin page
    def save(self, old, d):
        """Adds or changes a member. A new one also gets a temporary password, which is returned and not kept."""
        with self.lock:
            call = (username if d.get("licence") == LISTEN else callsign)(d.get("call"))
            if old is not None and old not in self.people:
                raise ValueError("that member is no longer in the list. Reload this page")
            if call != old and call in self.people:
                raise ValueError(f"{call} is already in the list")
            licence, role, bands = d.get("licence"), d.get("role"), d.get("bands")
            if licence not in (*LICENCES, LISTEN):
                raise ValueError("choose the licence class")
            if role not in ROLES:
                raise ValueError("choose what they may do")
            if bands is not None:
                bands = [b for b in BANDS if b in bands]
            was = self.people.get(old, {})
            new = {"name": " ".join(str(d.get("name") or "").split())[:40], "licence": licence, "role": role, "bands": bands,
                   "under18": bool(d.get("under18", was.get("under18", False))),
                   "active": bool(d.get("active", True)), "hash": was.get("hash"), "must_change": was.get("must_change", True),
                   "expires": was.get("expires", int(time.time()) + TEMPORARY)}
            password = None
            if not new["hash"]:
                password = temporary()
                new["hash"] = hash_password(password)
            people = {(call if c == old else c): (new if c == old else p) for c, p in self.people.items()}
            people[call] = new
            self._save(people)
            return call, password

    def reset(self, call):
        with self.lock:
            password = temporary()
            self._save({**self.people, call: {**self.people[call], "hash": hash_password(password), "must_change": True,
                                                 "expires": int(time.time()) + TEMPORARY}})
            return password

    def remove(self, call):
        with self.lock:
            self._save({c: p for c, p in self.people.items() if c != call})

    def set_rule(self, rule):
        if rule not in RULES:
            raise ValueError("unknown rule")
        with self.lock:
            self._save(rule=rule)

    def change_password(self, call, old, new):
        if len(new) < 10:
            raise ValueError("the new password needs 10 or more characters")
        if len(new) > 200:
            raise ValueError("that password is too long")
        if new.upper().replace(" ", "") == call or new == old:
            raise ValueError("choose a different new password")
        with self.lock:
            if call not in self.people or not password_ok(old, self.people[call]["hash"]):
                raise ValueError("the present password was not right")
            self._save({**self.people, call: {**self.people[call], "hash": hash_password(new), "must_change": False}})


def temporary():
    letters = "abcdefghjkmnpqrstuvwxyz23456789"        # none that look alike
    return "-".join("".join(secrets.choice(letters) for _ in range(4)) for _ in range(3))
