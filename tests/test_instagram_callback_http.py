"""In-process ASGI only. No listener, real credentials, or production route registration."""
import secrets
import sqlite3
import unittest
from urllib.parse import parse_qs, urlsplit

from starlette.routing import Route, Router
from instagram_review import Instagram, callback_handler
from test_instagram_review import Fake

ORIGIN = "https://stella-messagehelp-mcp.onrender.com"


class CallbackHTTP(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        db = self.db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        self.session = secrets.token_urlsafe()
        self.clients, self.states, routes = {}, {}, []

        async def owner(request):
            return self.session if request.scope["owner"] else None

        for lang, uid, name in (("en", "101", "astro_orbi_en"), ("ru", "102", "astro_orbi")):
            client = self.clients[lang] = Fake()
            client.uid, client.name = uid, name
            adapter = Instagram(db, "instagram_"+lang, uid, "500", ORIGIN, client, client)
            path = "/oauth/instagram/"+lang+"/callback"
            query = parse_qs(urlsplit(adapter.begin(self.session)).query)
            self.assertEqual(query["redirect_uri"], [ORIGIN+path])
            self.assertEqual(query["scope"], ["instagram_business_basic,instagram_business_content_publish"])
            self.states[lang] = query["state"][0]
            routes.append(Route(path, callback_handler(adapter, owner, lambda: "fake"), methods=["GET"]))
        self.router = Router(routes, redirect_slashes=False)

    async def request(self, lang, state, extra="", owner=True, method="GET", suffix=""):
        events = []

        async def send(event):
            events.append(event)

        scope = dict(type="http", method=method, scheme="https", owner=owner,
                     headers=[(b"host", urlsplit(ORIGIN).netloc.encode())],
                     path="/oauth/instagram/"+lang+"/callback"+suffix,
                     query_string=("code=opaque-test-code&state="+state+extra).encode())
        await self.router(scope, None, send)
        self.assertNotIn("opaque-test-code", repr(events))
        self.assertNotIn(state, repr(events))
        status = events[0]["status"]
        if status in (200, 400):
            headers = dict(events[0]["headers"])
            self.assertEqual(headers[b"cache-control"], b"no-store")
            self.assertEqual(headers[b"referrer-policy"], b"no-referrer")
        return status

    async def test_dispatch(self):
        en = self.states["en"]
        self.assertEqual(await self.request("ru", en), 400)
        self.assertEqual(await self.request("en", en, owner=False), 400)
        self.assertEqual(await self.request("en", en, suffix="/"), 404)
        self.assertEqual(await self.request("en", en, method="POST"), 405)
        for extra in ("&state="+en, "&code=second", "&error=access_denied"):
            self.assertEqual(await self.request("en", en, extra), 400)
        self.assertFalse(any(c.calls for c in self.clients.values()))
        for lang in ("en", "ru"):
            self.assertEqual(await self.request(lang, self.states[lang]), 200)
        self.assertEqual(set(self.db.execute("SELECT binding FROM ig_token")),
                         {("instagram_en:500:101",), ("instagram_ru:500:102",)})
        self.assertEqual(self.db.execute("SELECT count(*) FROM ig_job").fetchone(), (0,))
