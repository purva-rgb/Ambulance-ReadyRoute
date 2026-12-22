"""Accounts, sessions and role rules.

dispatch: everything, including accounts. crew: only its own ambulance. hospital: only its own ER screen.
The rule is deny by default: an endpoint that is not listed in PUBLIC or SCOPED is for dispatch only.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import time
from contextvars import ContextVar
from dataclasses import dataclass

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

COOKIE = "sanjeevani_session"
# Sliding: each use pushes the end further out. ER and crew screens stay on through long shifts.
SESSION_S = {"dispatch": 12 * 3600, "crew": 7 * 86400, "hospital": 7 * 86400}
MIN_PASSWORD = 10
USERNAME = r"^[a-z0-9][a-z0-9._-]{2,31}$"
VEHICLE = re.compile(r"^[A-Z0-9][A-Z0-9-]{1,15}$")

PUBLIC = {("GET", "/v1/health"), ("GET", "/v1/family/{token}"),
          ("POST", "/v1/gateway/{partner}/events")}       # the gateway checks its own signature
# (method, path) -> role -> name of the path parameter that must equal the account's own scope.
# None: the handler checks the scope itself, because it depends on the body or on the emergency.
SCOPED: dict[tuple[str, str], dict[str, str | None]] = {
    ("GET", "/v1/crew/{vid}"): {"crew": "vid"},
    ("POST", "/v1/vehicles/{vid}/gps"): {"crew": "vid"},
    ("POST", "/v1/incidents"): {"crew": None},
    ("PATCH", "/v1/incidents/{iid}/triage"): {"crew": None},
    ("POST", "/v1/incidents/{iid}/step"): {"crew": None},
    ("POST", "/v1/incidents/{iid}/override"): {"crew": None},
    ("POST", "/v1/reports"): {"crew": None},
    ("POST", "/v1/reports/voice"): {"crew": None},
    ("GET", "/v1/hospitals/{hid}"): {"hospital": "hid"},
    ("POST", "/v1/hospitals/{hid}/status"): {"hospital": "hid"},
    ("POST", "/v1/hospitals/{hid}/mode"): {"hospital": "hid"},
    ("POST", "/v1/readycheck/{check_id}/reply"): {"hospital": None},
    ("POST", "/v1/prealerts/{iid}/ack"): {"hospital": None},
}


@dataclass(frozen=True)
class User:
    username: str
    role: str                      # dispatch | crew | hospital
    scope: str | None = None       # ambulance number or hospital id

    def public(self) -> dict:
        return {"username": self.username, "role": self.role, "scope": self.scope}


_current: ContextVar[User | None] = ContextVar("current_user", default=None)


def me() -> User | None:
    """The signed-in account of this request; None in background work (the ticker, Ready-Check)."""
    return _current.get()


def audit_actor(actor: str) -> str:
    """Name the account in the audit trail, also when dispatch presses a button for a crew or a hospital."""
    u = me()
    if u is None or u.role != "dispatch" or actor in ("system", "notification", "sandbox"):
        return actor
    who = f"dispatch:{u.username}"
    return who if actor.split(":")[0] == "dispatch" else f"{who} for {actor}"


# ------------------------------------------------------------------ passwords
def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    return f"scrypt${salt.hex()}${_scrypt(pw, salt).hex()}"


def _scrypt(pw: str, salt: bytes) -> bytes:
    return hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 15, r=8, p=1, maxmem=64 * 1024 * 1024)


def check_password(pw: str, stored: str) -> bool:
    _, salt, want = stored.split("$")
    return hmac.compare_digest(_scrypt(pw, bytes.fromhex(salt)), bytes.fromhex(want))


_DUMMY = hash_password(secrets.token_hex(8))     # so an unknown username takes as long as a wrong password


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ------------------------------------------------------------------ stores
class MemoryAccounts:
    """Tests and no-database runs."""

    def __init__(self):
        self.users: dict[str, tuple[User, str]] = {}
        self.sessions: dict[str, tuple[str, float]] = {}

    def get(self, username):
        return self.users.get(username)

    def all(self):
        return [u for u, _ in self.users.values()]

    def add(self, user, pw_hash):
        if user.username in self.users:
            return False
        self.users[user.username] = (user, pw_hash)
        return True

    def set_password(self, username, pw_hash):
        self.users[username] = (self.users[username][0], pw_hash)

    def delete(self, username):
        self.users.pop(username, None)
        self.end_all(username)

    def start(self, token_hash, username, expires):
        self.sessions = {k: v for k, v in self.sessions.items() if v[1] > time.time()}
        self.sessions[token_hash] = (username, expires)

    def session(self, token_hash):
        s = self.sessions.get(token_hash)
        return (self.users[s[0]][0], s[1]) if s and s[0] in self.users else None

    def extend(self, token_hash, expires):
        if token_hash in self.sessions:
            self.sessions[token_hash] = (self.sessions[token_hash][0], expires)

    def end(self, token_hash):
        self.sessions.pop(token_hash, None)

    def end_all(self, username, keep=None):
        self.sessions = {k: v for k, v in self.sessions.items() if v[0] != username or k == keep}


class PgAccounts:
    def __init__(self, db):
        self.db = db

    def get(self, username):
        r = self.db.execute("SELECT username, role, scope, pw_hash FROM accounts WHERE username=%s", (username,))
        return (User(*r[0][:3]), r[0][3]) if r else None

    def all(self):
        return [User(*r) for r in self.db.execute("SELECT username, role, scope FROM accounts ORDER BY role, username")]

    def add(self, user, pw_hash):
        return bool(self.db.execute("INSERT INTO accounts (username, role, scope, pw_hash) VALUES (%s,%s,%s,%s) "
                                    "ON CONFLICT DO NOTHING RETURNING username",
                                    (user.username, user.role, user.scope, pw_hash)))

    def set_password(self, username, pw_hash):
        self.db.execute("UPDATE accounts SET pw_hash=%s WHERE username=%s", (pw_hash, username))

    def delete(self, username):
        self.db.execute("DELETE FROM accounts WHERE username=%s", (username,))    # sessions go with it

    def start(self, token_hash, username, expires):
        self.db.execute("DELETE FROM account_sessions WHERE expires < %s", (time.time(),))
        self.db.execute("INSERT INTO account_sessions (token_hash, username, expires) VALUES (%s,%s,%s)",
                        (token_hash, username, expires))

    def session(self, token_hash):
        r = self.db.execute("SELECT a.username, a.role, a.scope, s.expires FROM account_sessions s "
                            "JOIN accounts a USING (username) WHERE s.token_hash=%s", (token_hash,))
        return (User(*r[0][:3]), r[0][3]) if r else None

    def extend(self, token_hash, expires):
        self.db.execute("UPDATE account_sessions SET expires=%s WHERE token_hash=%s", (expires, token_hash))

    def end(self, token_hash):
        self.db.execute("DELETE FROM account_sessions WHERE token_hash=%s", (token_hash,))

    def end_all(self, username, keep=None):
        self.db.execute("DELETE FROM account_sessions WHERE username=%s AND token_hash IS DISTINCT FROM %s",
                        (username, keep))


class Limiter:
    """Blocks a key for a while after too many wrong tries."""

    def __init__(self, tries: int = 8, window_s: float = 300):
        self.tries, self.window = tries, window_s
        self.fails: dict[str, list[float]] = {}

    def check(self, key: str) -> None:
        now = time.time()
        recent = [t for t in self.fails.get(key, []) if now - t < self.window]
        if recent:
            self.fails[key] = recent
        else:
            self.fails.pop(key, None)
        if len(recent) >= self.tries:
            raise HTTPException(429, "Too many wrong tries. Wait 5 minutes and try again")

    def fail(self, key: str) -> None:
        if len(self.fails) > 10000:
            self.fails.clear()
        self.fails.setdefault(key, []).append(time.time())

    def clear(self, key: str) -> None:
        self.fails.pop(key, None)


login_limit, family_limit = Limiter(), Limiter()
_setup_lock = threading.Lock()


# ------------------------------------------------------------------ checks
def _accounts():
    from .main import STATE
    return STATE.accounts


def user_for(token: str | None) -> User | None:
    if not token:
        return None
    th = _token_hash(token)
    found = _accounts().session(th)
    if not found:
        return None
    user, expires = found
    now, length = time.time(), SESSION_S[user.role]
    if expires <= now:
        _accounts().end(th)
        return None
    if expires - now < length * 0.9:
        _accounts().extend(th, now + length)
    return user


async def guard(request: Request) -> None:
    """Runs before every /v1 endpoint. Async on purpose: the handler then inherits `_current`."""
    user = user_for(request.cookies.get(COOKIE))
    _current.set(user)
    key = (request.method, request.scope["route"].path)
    if key in PUBLIC:
        return
    if user is None:
        raise HTTPException(401, "Sign in first")
    if user.role == "dispatch" or key == ("GET", "/v1/city"):
        return
    rule = SCOPED.get(key, {})
    if user.role not in rule:
        raise HTTPException(403, "Your account cannot do this")
    param = rule[user.role]
    if param is not None and request.path_params[param] != user.scope:
        raise HTTPException(403, "Your account is for a different " +
                            ("ambulance" if user.role == "crew" else "hospital"))


def own_hospital(hid: str) -> None:
    u = me()
    if u and u.role == "hospital" and u.scope != hid:
        raise HTTPException(403, "Your account is for a different hospital")


def own_case(world, inc) -> None:
    """A crew may only touch the emergency its ambulance is on right now."""
    u = me()
    if u and u.role == "crew":
        v = world.vehicles.get(u.scope)
        if inc.vehicle_id != u.scope or v is None or v.incident_id != inc.id:
            raise HTTPException(403, "This emergency is not with your ambulance")


def ws_allowed(ws, role: str, scope: str | None = None) -> bool:
    u = user_for(ws.cookies.get(COOKIE))
    return u is not None and (u.role == "dispatch" or (u.role == role and u.scope == scope and scope is not None))


def same_site(ws) -> bool:
    """Browsers do not apply CORS to WebSockets, so check where the page came from."""
    origin = ws.headers.get("origin")
    return origin is None or origin.split("://")[-1] == ws.headers.get("host")


# ------------------------------------------------------------------ API
router = APIRouter(prefix="/v1")


class Credentials(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=200)


class NewAccount(BaseModel):
    username: str
    role: str
    scope: str | None = None


class PasswordChange(BaseModel):
    old: str = Field(max_length=200)
    new: str = Field(max_length=200)


def _name(raw: str) -> str:
    name = raw.strip().lower()
    if not re.match(USERNAME, name):
        raise HTTPException(422, "Username: 3 to 32 letters, numbers, dots or dashes")
    return name


def _strong(pw: str, username: str) -> None:
    if len(pw) < MIN_PASSWORD:
        raise HTTPException(422, f"Use at least {MIN_PASSWORD} characters for the password")
    if pw.lower() == username or len(set(pw)) < 4:
        raise HTTPException(422, "That password is too easy to guess")


def _need() -> User:
    if (u := me()) is None:
        raise HTTPException(401, "Sign in first")
    return u


def _sign_in(request: Request, response: Response, user: User) -> dict:
    token = secrets.token_urlsafe(32)
    _accounts().start(_token_hash(token), user.username, time.time() + SESSION_S[user.role])
    https = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    response.set_cookie(COOKIE, token, max_age=30 * 86400, httponly=True, samesite="lax", secure=https, path="/")
    return user.public()


async def _identify(request: Request) -> None:
    _current.set(user_for(request.cookies.get(COOKIE)))


async def _dispatch_only(request: Request) -> None:
    await _identify(request)
    if _need().role != "dispatch":
        raise HTTPException(403, "Only dispatch can manage accounts")


_any = [Depends(_identify)]
_admin = [Depends(_dispatch_only)]


@router.get("/auth/me", dependencies=_any)
def auth_me():
    u = me()
    return {"user": u.public() if u else None,
            "setup": u is None and not any(x.role == "dispatch" for x in _accounts().all())}


@router.post("/auth/setup")
def auth_setup(body: Credentials, request: Request, response: Response):
    """First run only: create the first dispatch account."""
    name = _name(body.username)
    _strong(body.password, name)
    with _setup_lock:
        if any(x.role == "dispatch" for x in _accounts().all()):
            raise HTTPException(409, "The first account already exists. Sign in instead")
        user = User(name, "dispatch")
        if not _accounts().add(user, hash_password(body.password)):
            raise HTTPException(409, "That username is taken")
    _audit(f"dispatch:{name}", "account.created", {"username": name, "role": "dispatch", "first": True})
    return _sign_in(request, response, user)


@router.post("/auth/login")
def auth_login(body: Credentials, request: Request, response: Response):
    name = body.username.strip().lower()
    key = f"{name}|{request.headers.get('x-real-ip') or (request.client.host if request.client else '')}"
    login_limit.check(key)
    found = _accounts().get(name)
    if not check_password(body.password, found[1] if found else _DUMMY) or not found:
        login_limit.fail(key)
        raise HTTPException(401, "Wrong username or password")
    login_limit.clear(key)
    return _sign_in(request, response, found[0])


@router.post("/auth/logout")
def auth_logout(request: Request, response: Response):
    if token := request.cookies.get(COOKIE):
        _accounts().end(_token_hash(token))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.post("/auth/password", dependencies=_any)
def auth_password(body: PasswordChange, request: Request):
    u = _need()
    key = f"change|{u.username}"
    login_limit.check(key)
    if not check_password(body.old, _accounts().get(u.username)[1]):
        login_limit.fail(key)
        raise HTTPException(403, "The current password is wrong")
    _strong(body.new, u.username)
    _accounts().set_password(u.username, hash_password(body.new))
    _accounts().end_all(u.username, keep=_token_hash(request.cookies[COOKIE]))    # sign out other devices
    _audit(f"{u.role}:{u.username}", "account.password_changed", {"username": u.username})
    return {"ok": True}


@router.get("/accounts", dependencies=_admin)
def accounts_list():
    return [u.public() for u in _accounts().all()]


@router.post("/accounts", dependencies=_admin)
def accounts_add(body: NewAccount):
    from .main import STATE
    name, scope = _name(body.username), (body.scope or "").strip().upper() or None
    if body.role not in SESSION_S:
        raise HTTPException(422, "Choose dispatch, crew or hospital")
    if body.role == "dispatch":
        scope = None
    elif body.role == "crew" and not (scope and VEHICLE.match(scope)):
        raise HTTPException(422, "Choose the ambulance this crew uses")
    elif body.role == "hospital" and scope not in {h.id for h in STATE.world.pack.hospitals}:
        raise HTTPException(422, "Choose the hospital")
    user, pw = User(name, body.role, scope), _new_password()
    if not _accounts().add(user, hash_password(pw)):
        raise HTTPException(409, "That username is taken")
    _audit("dispatch", "account.created", user.public())
    return {**user.public(), "password": pw}          # shown once; only its hash is stored


@router.post("/accounts/{username}/reset", dependencies=_admin)
def accounts_reset(username: str):
    if not (found := _accounts().get(username)):
        raise HTTPException(404, "No such account")
    if username == _need().username:
        raise HTTPException(409, "Use Change password for your own account")
    pw = _new_password()
    _accounts().set_password(username, hash_password(pw))
    _accounts().end_all(username)
    _audit("dispatch", "account.password_reset", {"username": username})
    return {**found[0].public(), "password": pw}


@router.delete("/accounts/{username}", dependencies=_admin)
def accounts_delete(username: str):
    if not _accounts().get(username):
        raise HTTPException(404, "No such account")
    if username == _need().username:              # so at least one dispatch account always stays
        raise HTTPException(409, "You cannot remove your own account")
    _accounts().delete(username)
    _audit("dispatch", "account.removed", {"username": username})
    return {"ok": True}


def _new_password() -> str:
    abc = "abcdefghjkmnpqrstuvwxyz23456789"       # no l/1/o/0/i: it gets read out or copied by hand
    return "-".join("".join(secrets.choice(abc) for _ in range(4)) for _ in range(4))


def _audit(actor: str, action: str, payload: dict) -> None:
    from .main import STATE
    STATE.world.audit.append(actor, action, None, payload)
