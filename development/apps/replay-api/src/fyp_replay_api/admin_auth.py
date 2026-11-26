"""Single-process administrator authentication, independent of all business services."""
from collections import OrderedDict
from dataclasses import dataclass, field
import hashlib
import hmac
import math
import os
import secrets
from threading import RLock
import time
from urllib.parse import urlsplit

from argon2 import extract_parameters
from argon2.low_level import Type
from fastapi import HTTPException, Request
from pwdlib import PasswordHash

COOKIE_NAME = 'fyp_admin_session'
COOKIE_PATH = '/api/v1'
IDLE_SECONDS = 30 * 60
ABSOLUTE_SECONDS = 8 * 60 * 60
PASSWORDS = PasswordHash.recommended()


def hash_password(password: str) -> str:
    if not isinstance(password, str) or not 8 <= len(password) <= 128:
        raise ValueError('PASSWORD_LENGTH')
    return PASSWORDS.hash(password)


def verify_password(password: str, encoded: str) -> bool:
    try:
        return PASSWORDS.verify(password, encoded)
    except Exception:
        return False


def valid_username(value):
    return isinstance(value, str) and 1 <= len(value) <= 128 and value == value.strip() and value.isprintable()


@dataclass(frozen=True)
class AdminSettings:
    username: str
    password_hash: str = field(repr=False)
    frontend_origin: str
    loopback_http: bool = False

    @classmethod
    def from_environment(cls):
        flag = os.environ.get('FYP_ADMIN_LOOPBACK_HTTP', '0')
        if flag not in ('0', '1'):
            raise ValueError('ADMIN_CONFIGURATION_INVALID')
        return cls(os.environ.get('FYP_ADMIN_USERNAME', ''), os.environ.get('FYP_ADMIN_PASSWORD_HASH', ''),
                   os.environ.get('FYP_ADMIN_ORIGIN', ''), flag == '1')

    def validate(self):
        try:
            if not valid_username(self.username) or type(self.loopback_http) is not bool:
                raise ValueError()
            if not isinstance(self.password_hash, str) or len(self.password_hash) > 256:
                raise ValueError()
            params = extract_parameters(self.password_hash)
            # Accept the pinned library's recommended Argon2id profile only, with bounded cost.
            if (params.type, params.version, params.memory_cost, params.time_cost, params.parallelism,
                params.salt_len, params.hash_len) != (Type.ID, 19, 65536, 3, 4, 16, 32):
                raise ValueError()
            PASSWORDS.verify(secrets.token_urlsafe(32), self.password_hash)  # validates encoding, no plaintext retained
            origin = urlsplit(self.frontend_origin)
            required_scheme = 'http' if self.loopback_http else 'https'
            if (origin.scheme != required_scheme or not origin.hostname or origin.username or origin.password
                    or origin.path or origin.query or origin.fragment or origin.port == 0
                    or self.frontend_origin != f'{origin.scheme}://{origin.netloc}'
                    or '*' in origin.netloc or any(c.isspace() for c in origin.netloc)):
                raise ValueError()
            if self.loopback_http and origin.hostname not in ('127.0.0.1', 'localhost', '::1'):
                raise ValueError()
        except Exception:
            raise ValueError('ADMIN_CONFIGURATION_INVALID') from None


@dataclass(frozen=True)
class Identity:
    username: str
    role: str

    def public(self):
        return {'authenticated': True, 'identity': {'username': self.username, 'role': self.role}}


@dataclass
class Session:
    identity: Identity
    created: float
    touched: float


class SessionStore:
    def __init__(self, clock=time.monotonic, capacity=1024):
        if capacity < 1:
            raise ValueError('INVALID_CAPACITY')
        self.clock, self.capacity = clock, capacity
        self.records = OrderedDict()
        self.lock = RLock()

    @staticmethod
    def digest(session_id):
        if not isinstance(session_id, str) or not 1 <= len(session_id) <= 128:
            return None
        return hashlib.sha256(session_id.encode()).digest()

    def cleanup(self, now):
        for key, session in list(self.records.items()):
            if now - session.touched >= IDLE_SECONDS or now - session.created >= ABSOLUTE_SECONDS:
                del self.records[key]

    def create(self, identity):
        with self.lock:
            now = self.clock()
            self.cleanup(now)
            while len(self.records) >= self.capacity:
                self.records.popitem(last=False)
            session_id = secrets.token_urlsafe(32)  # 32 cryptographically random bytes, cookie only
            self.records[self.digest(session_id)] = Session(identity, now, now)
            return session_id

    def get(self, session_id):
        with self.lock:
            now = self.clock()
            self.cleanup(now)
            session = self.records.get(self.digest(session_id))
            if session is None:
                return None
            session.touched = now
            return session.identity

    def revoke(self, session_id):
        with self.lock:
            self.records.pop(self.digest(session_id), None)


class FailureLimiter:
    """Five failures per peer per rolling five minutes; full tables fail closed."""
    def __init__(self, clock=time.monotonic, capacity=1024):
        self.clock, self.capacity = clock, capacity
        self.records = {}

    def cleanup(self):
        cutoff = self.clock() - 300
        for ip, values in list(self.records.items()):
            remaining = [value for value in values if value > cutoff]
            if remaining:
                self.records[ip] = remaining
            else:
                del self.records[ip]

    def retry_after(self, ip):
        self.cleanup()
        values = self.records.get(ip, [])
        if len(values) >= 5:
            return max(1, math.ceil(values[0] + 300 - self.clock()))
        if ip not in self.records and len(self.records) >= self.capacity:
            earliest = min(values[0] for values in self.records.values())
            return max(1, math.ceil(earliest + 300 - self.clock()))
        return 0

    def failed(self, ip):
        self.cleanup()
        if ip in self.records or len(self.records) < self.capacity:
            self.records.setdefault(ip, []).append(self.clock())
            self.records[ip] = self.records[ip][-5:]


class AuthService:
    def __init__(self, settings, clock=time.monotonic):
        self.settings = settings
        self.sessions = SessionStore(clock)
        self.limiter = FailureLimiter(clock)
        self.login_lock = RLock()

    def authenticate(self, ip, username, password):
        # Serialize verification and failure accounting to bound Argon2 memory use and concurrent attempts.
        with self.login_lock:
            wait = self.limiter.retry_after(ip)
            if wait:
                raise HTTPException(429, 'RATE_LIMITED', headers={'Retry-After': str(wait)})
            verified = verify_password(password, self.settings.password_hash)
            named = hmac.compare_digest(username.encode(), self.settings.username.encode())
            if not (verified and named):
                self.limiter.failed(ip)
                raise HTTPException(401, 'INVALID_CREDENTIALS')
            return Identity(self.settings.username, 'admin')


def check_csrf(request: Request):
    _check_csrf_media_type(request, 'application/json')


def _check_csrf_media_type(request: Request, expected: str):
    settings = request.app.state.auth.settings
    media_types = [value.split(';', 1)[0].strip().lower() for value in request.headers.getlist('content-type')]
    if (request.headers.getlist('origin') != [settings.frontend_origin]
            or request.headers.getlist('x-fyp-admin') != ['1'] or media_types != [expected]):
        raise HTTPException(403, 'REQUEST_REJECTED')


def require_identity(request: Request):
    identity = request.app.state.auth.sessions.get(request.cookies.get(COOKIE_NAME))
    if identity is None:
        raise HTTPException(401, 'AUTHENTICATION_REQUIRED')
    return identity


def require_admin(request: Request):
    if request.method not in ('GET', 'HEAD', 'OPTIONS'):
        check_csrf(request)
    return _admin_identity(request)


def require_admin_zip(request: Request):
    _check_csrf_media_type(request, 'application/zip')
    return _admin_identity(request)


def _admin_identity(request: Request):
    identity = require_identity(request)
    if identity.role != 'admin':
        raise HTTPException(403, 'ADMIN_REQUIRED')
    return identity
