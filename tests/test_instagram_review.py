import secrets
import sqlite3
import unittest
from urllib.parse import parse_qs, urlsplit

from instagram_review import Instagram, TOKEN, API, GRAPH, SCOPES


class Fake:
    offline = True

    def __init__(self):
        self.uid, self.name = "101", "astro_orbi_en"
        self.calls, self.sealed = [], {}
        self.status, self.fail = "FINISHED", None
        self.scope = SCOPES

    def encrypt(self, data):
        key = secrets.token_bytes(32)
        self.sealed[key] = data
        return key

    def decrypt(self, key):
        return self.sealed[key]

    def request(self, method, url, **args):
        self.calls.append(url)
        if self.fail == url:
            raise TimeoutError("sensitive detail")
        if url == TOKEN:
            assert method == "POST"
            return {"data": [dict(access_token="temporary", user_id=self.uid, permissions=self.scope)]}
        if url in (GRAPH+"/access_token", GRAPH+"/refresh_access_token"):
            return dict(access_token="mock-only", expires_in=5184000)
        if url == API+"me":
            return dict(username=self.name, user_id=self.uid)
        if url == API+"101/media":
            return {"id": "301"}
        if url == API+"301":
            return {"status_code": self.status}
        if url == API+"101/media_publish":
            assert args["creation_id"] == "301"
            return {"id": "401"}
        raise AssertionError("unrecognized request")


class Review(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.f = Fake()
        self.now = 100
        self.session = secrets.token_urlsafe()
        self.en = self.build()
        self.ru = self.build("instagram_ru", "102")
        self.state = parse_qs(urlsplit(self.en.begin(self.session)).query)["state"][0]

    def build(self, channel="instagram_en", uid="101"):
        return Instagram(self.db, channel, uid, "500", "https://example.invalid",
                         self.f, self.f, lambda: self.now)

    def auth(self, target=None, session=None, state=None, uri=None):
        adapter = target or self.en
        adapter.callback(uri or adapter.redirect, session or self.session,
                         state or self.state, "fixture", "mock")

    def post(self, target=None, day="2026-12-27", caption="Hi"):
        return (target or self.en).dry_run(day, "https://example.invalid/card.jpg", caption)

    def test_csrf_and_replay(self):
        for kwargs in [dict(state=secrets.token_urlsafe()), dict(session=secrets.token_urlsafe()),
                       dict(uri=self.ru.redirect), dict(target=self.ru), dict(target=self.build(uid="103"))]:
            self.assertRaises(ValueError, self.auth, **kwargs)
        self.assertFalse(self.f.calls)
        self.auth()
        self.assertRaises(ValueError, self.auth)
        self.assertEqual(self.f.calls.count(TOKEN), 1)

    def test_expired_state(self):
        self.now += 600
        self.assertRaises(ValueError, self.auth)
        self.assertFalse(self.f.calls)

    def test_wrong_profile(self):
        self.f.uid = "102"
        self.assertRaises(ValueError, self.auth)
        self.assertRaises(ValueError, self.post)

    def test_wrong_name(self):
        self.f.name = "astro_orbi"
        self.assertRaises(ValueError, self.auth)

    def test_extra_permission(self):
        self.f.scope += ",extra"
        self.assertRaises(ValueError, self.auth)

    def test_no_threads(self):
        self.assertRaises(ValueError, self.build, "threads_ru")

    def test_separate_profile(self):
        self.auth()
        self.assertRaises(ValueError, self.post, self.ru)
        self.f.uid, self.f.name = "102", "astro_orbi"
        self.assertRaises(ValueError, self.post)
        self.assertNotIn(API+"101/media", self.f.calls)

    def test_refresh(self):
        self.auth()
        self.assertRaises(ValueError, self.en.refresh)
        self.now += 86400
        self.en.refresh()
        self.assertEqual(self.f.calls.count(GRAPH+"/refresh_access_token"), 1)
        self.now += 5184000
        self.assertRaises(ValueError, self.post)

    def test_resume_and_duplicate(self):
        self.auth()
        self.f.status = "IN_PROGRESS"
        self.assertEqual(self.post(), ("waiting", None))
        self.f.status = "FINISHED"
        self.assertEqual(self.post(self.build()), ("published", "401"))
        self.assertEqual(self.post(), ("published", "401"))
        self.assertRaises(ValueError, self.post, caption="changed")
        self.assertRaises(ValueError, self.post, day="2026-12-28")
        self.assertEqual(self.f.calls.count(API+"101/media"), 1)
        self.assertEqual(self.f.calls.count(API+"101/media_publish"), 1)

    def ambiguous(self, path):
        self.auth()
        self.f.fail = API+"101/"+path
        self.assertEqual(self.post(), ("review", None))
        self.assertEqual(self.post(self.build()), ("review", None))
        self.assertEqual(self.f.calls.count(self.f.fail), 1)

    def test_unknown_create(self):
        self.ambiguous("media")

    def test_unknown_publish(self):
        self.ambiguous("media_publish")

    def test_already_published(self):
        self.auth()
        self.f.status = "PUBLISHED"
        self.assertEqual(self.post(), ("review", None))
        self.assertNotIn(API+"101/media_publish", self.f.calls)


if __name__ == "__main__":
    unittest.main()
