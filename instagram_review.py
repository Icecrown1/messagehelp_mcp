"""Offline Instagram Login candidate. No network client or application registration."""
import hashlib
import json
import re
import secrets
import time
from urllib.parse import urlencode, urlsplit

AUTH = "https://www.instagram.com/oauth/authorize"
TOKEN = "https://api.instagram.com/oauth/access_token"
GRAPH = "https://graph.instagram.com"
API = GRAPH + "/v27.0/"
SCOPES = "instagram_business_basic,instagram_business_content_publish"
NAMES = {"instagram_ru": "astro_orbi", "instagram_en": "astro_orbi_en"}


def require(ok):
    if not ok:
        raise ValueError("Instagram check failed")


def digest(value):
    require(isinstance(value, str) and 20 <= len(value) <= 512)
    return hashlib.sha256(value.encode()).hexdigest()


def number(value):
    require(re.fullmatch("[1-9][0-9]{0,30}", str(value)))
    return str(value)


class Instagram:
    """One connection per request to the same dedicated durable DB, never Threads."""
    def __init__(self, db, channel, profile_id, client_id, origin, cipher, mock, clock=time.time):
        require(channel in NAMES and mock.offline is True)
        require(re.fullmatch(r"https://[a-z0-9.-]+", origin))
        self.db, self.clock, self.cipher, self.mock = db, clock, cipher, mock
        self.uid, self.app, self.name = number(profile_id), number(client_id), NAMES[channel]
        self.redirect = origin + "/oauth/instagram/" + channel[-2:] + "/callback"
        self.key = ":".join((channel, self.app, self.uid))
        db.executescript("""
        CREATE TABLE IF NOT EXISTS ig_state(
          nonce TEXT PRIMARY KEY, binding TEXT, session TEXT, uri TEXT, expiry INTEGER);
        CREATE TABLE IF NOT EXISTS ig_token(
          binding TEXT PRIMARY KEY, sealed BLOB, issued INTEGER, expires INTEGER);
        CREATE TABLE IF NOT EXISTS ig_job(
          binding TEXT, slot TEXT, fingerprint TEXT, phase TEXT, container TEXT, media TEXT,
          PRIMARY KEY(binding,slot), UNIQUE(binding,fingerprint));
        """)

    def begin(self, session):
        state = secrets.token_urlsafe(32)
        now = self.clock()
        with self.db:
            self.db.execute("DELETE FROM ig_state WHERE expiry<=?", (now,))
            self.db.execute("INSERT INTO ig_state VALUES(?,?,?,?,?)",
                            (digest(state), self.key, digest(session), self.redirect, now+600))
        return AUTH + "?" + urlencode(dict(client_id=self.app, redirect_uri=self.redirect,
            response_type="code", scope=SCOPES, state=state, enable_fb_login="0"))

    def _call(self, method, url, **params):
        try:
            return self.mock.request(method, url, **params)
        except Exception:
            raise RuntimeError("Instagram transport failure") from None

    def _verify(self, token):
        require(isinstance(token, str) and token)
        me = self._call("GET", API+"me", bearer=token, fields="user_id,username")
        require(number(me["user_id"]) == self.uid and me["username"] == self.name)

    def _store(self, result, previous=None):
        token = result["access_token"]
        self._verify(token)
        ttl = int(result["expires_in"])
        require(0 < ttl <= 61*86400)
        now = self.clock()
        blob = self.cipher.encrypt(json.dumps([self.key, token]).encode())
        with self.db:
            if previous is None:
                self.db.execute("INSERT INTO ig_token VALUES(?,?,?,?)",
                                (self.key, blob, now, now+ttl))
            else:
                require(self.db.execute("""UPDATE ig_token SET sealed=?,issued=?,expires=?
                    WHERE binding=? AND sealed=?""", (blob, now, now+ttl, self.key, previous)).rowcount == 1)

    def callback(self, uri, session, state, code, client_secret):
        require(uri == self.redirect)
        with self.db:
            require(self.db.execute("""DELETE FROM ig_state WHERE nonce=? AND binding=?
                AND session=? AND uri=? AND expiry>?""",
                (digest(state), self.key, digest(session), uri, self.clock())).rowcount == 1)
        require(code and client_secret)
        short = self._call("POST", TOKEN, client_id=self.app, client_secret=client_secret,
                           grant_type="authorization_code", redirect_uri=uri, code=code)
        if "data" in short:
            short, = short["data"]
        require(number(short["user_id"]) == self.uid)
        require(set(short["permissions"].split(",")) == set(SCOPES.split(",")))
        self._store(self._call("GET", GRAPH+"/access_token", grant_type="ig_exchange_token",
                               client_secret=client_secret, access_token=short["access_token"]))

    def _load(self):
        row = self.db.execute("SELECT sealed,issued,expires FROM ig_token WHERE binding=?",
                              (self.key,)).fetchone()
        require(row and row[2] > self.clock()+60)
        binding, token = json.loads(self.cipher.decrypt(row[0]))
        require(binding == self.key)
        return token, row

    def refresh(self):
        token, row = self._load()
        require(self.clock()-row[1] >= 86400)
        self._verify(token)
        self._store(self._call("GET", GRAPH+"/refresh_access_token",
                    grant_type="ig_refresh_token", access_token=token), row[0])

    def dry_run(self, slot, image_url, caption):
        # Slot is a canonical editorial date from the trusted scheduler.
        from datetime import date
        require(date.fromisoformat(slot).isoformat() == slot)
        u = urlsplit(image_url)
        require(u.scheme == "https" and u.hostname and not (u.username or u.password or u.query or u.fragment))
        require(u.path.lower().endswith((".jpg", ".jpeg")) and 0 < len(caption.strip()) <= 2200)
        token, _ = self._load()
        self._verify(token)
        fp = hashlib.sha256(json.dumps([image_url, caption.strip()]).encode()).hexdigest()
        key = (self.key, slot)

        def move(old, new, container=None, media=None):
            with self.db:
                return self.db.execute("""UPDATE ig_job SET phase=?,container=coalesce(?,container),
                    media=coalesce(?,media) WHERE binding=? AND slot=? AND phase=?""",
                    (new, container, media, *key, old)).rowcount == 1

        with self.db:
            fresh = self.db.execute("INSERT OR IGNORE INTO ig_job VALUES(?,?,?,'creating',NULL,NULL)",
                                    (*key, fp)).rowcount
        if fresh:
            try:
                created = self._call("POST", API+self.uid+"/media", bearer=token,
                                     image_url=image_url, caption=caption)
                require(move("creating", "waiting", number(created["id"])))
            except Exception:
                move("creating", "review")
        row = self.db.execute("SELECT fingerprint,phase,container,media FROM ig_job WHERE binding=? AND slot=?",
                              key).fetchone()
        require(row and row[0] == fp)
        _, phase, cid, mid = row
        if phase != "waiting":
            return phase, mid
        status = self._call("GET", API+cid, bearer=token, fields="status_code")["status_code"]
        if status == "IN_PROGRESS":
            return "waiting", None
        if status != "FINISHED":
            move("waiting", "review")
            return "review", None
        if not move("waiting", "publishing"):
            return "locked", None
        try:
            result = self._call("POST", API+self.uid+"/media_publish", bearer=token, creation_id=cid)
            mid = number(result["id"])
            require(move("publishing", "published", media=mid))
            return "published", mid
        except Exception:
            move("publishing", "review")
            return "review", None


def vault_cipher(key):
    """Pass a dedicated Fernet key from the deployment secret manager only."""
    from cryptography.fernet import Fernet
    return Fernet(key)


def callback_handler(adapter, owner_session, get_secret):
    """Unregistered Starlette endpoint factory. Resolve owner from authenticated session only."""
    from starlette.responses import PlainTextResponse

    async def finish(request):
        headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
        try:
            require(request.method == "GET" and request.url.path == urlsplit(adapter.redirect).path)
            params = request.query_params
            require("error" not in params)
            state, = params.getlist("state")
            code, = params.getlist("code")
            session = await owner_session(request)
            adapter.callback(adapter.redirect, session, state, code, get_secret())
        except Exception:
            return PlainTextResponse("Instagram rejected", status_code=400, headers=headers)
        return PlainTextResponse("Offline simulation only", headers=headers)

    return finish
