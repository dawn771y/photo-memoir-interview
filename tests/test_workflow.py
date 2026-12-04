import base64
from http.client import HTTPConnection
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from app import LocalServer
from store import Store, UserError, memoir_markdown


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "interviews.sqlite3"
        self.store = Store(self.path)
        self.project = self.store.create({"title": "虚构访谈"})

    def add(self, signal="normal", scope="skip", **data):
        self.store.add_turn(self.project, {"signal": signal, "use_state": scope, **data})

    def test_stop_requires_two_rounds_and_consent_to_resume(self):
        self.add(signal="pause")
        with self.assertRaises(UserError):
            self.store.resume(self.project, {"confirmed": "on"})
        self.add()
        self.assertEqual(self.store.snapshot(self.project)["interview"]["state"], "paused")
        self.add(signal="light")
        self.add(signal="light")
        with self.assertRaises(UserError):
            self.store.resume(self.project, {})
        self.store.resume(self.project, {"confirmed": "on"})
        self.assertEqual(self.store.snapshot(self.project)["interview"]["state"], "ready")
        self.add(signal="pause")
        self.assertEqual(self.store.snapshot(self.project)["interview"]["light_rounds"], 0)

    def test_slow_and_ended_are_not_cleared_by_an_ordinary_response(self):
        self.add(signal="slow")
        self.add()
        self.assertEqual(self.store.snapshot(self.project)["interview"]["state"], "slow")
        self.store.resume(self.project, {"confirmed": "on"})
        self.add(signal="end")
        with self.assertRaises(UserError):
            self.add()
        with self.assertRaises(UserError):
            self.store.resume(self.project, {"confirmed": "on"})

    def test_export_permission_and_share_permission_are_separate(self):
        self.add(scope="private", words="仅自家保存的原话", share_ai="on")
        self.add(scope="draft", words="许可给 AI 的原话", share_ai="on")
        self.add(scope="approved", words="许可入书的原话", year="约 2003 年，待确认")
        self.add(words="不应写入数据库")
        rows = self.store.snapshot(self.project)
        exported = memoir_markdown(rows)
        self.assertIn("许可入书的原话", exported)
        self.assertIn("约 2003 年，待确认", exported)
        self.assertNotIn("仅自家保存的原话", exported)
        self.assertNotIn("许可给 AI 的原话", exported)
        self.assertNotIn("不应写入数据库", str(rows))
        self.assertEqual([row["share_ai"] for row in rows["turns"]], [0, 1, 0])
        self.store.review_turn(self.project, rows["turns"][0]["id"], {"use_state": "private", "share_ai": "on"})
        with self.assertRaises(UserError):
            memoir_markdown(self.store.snapshot(self.project))

    def test_invalid_turn_rolls_back_and_dates_remain_as_given(self):
        with self.assertRaises(UserError):
            self.add(signal="pause", scope="approved", words="应被拒绝")
        self.assertEqual(self.store.snapshot(self.project)["interview"]["state"], "ready")
        self.add(scope="approved", words="甲", year="2001")
        self.add(scope="approved", words="乙", year="1999")
        self.assertLess(
            memoir_markdown(self.store.snapshot(self.project)).index("1999"),
            memoir_markdown(self.store.snapshot(self.project)).index("2001"),
        )

    def test_photo_belongs_to_one_interview_and_persists(self):
        jpeg = b"\xff\xd8\xfftest"
        self.store.add_photo(self.project, {"anchor": "课堂里的格子衬衫"}, jpeg)
        reopened = Store(self.path)
        photo = reopened.snapshot(self.project)["photos"][0]
        self.assertEqual(reopened.photo(self.project, photo["id"]), ("image/jpeg", jpeg))
        other = reopened.create({"title": "另一场访谈"})
        with self.assertRaises(UserError):
            reopened.photo(other, photo["id"])
        reopened.remove(other, "photos", photo["id"])
        self.assertEqual(reopened.photo(self.project, photo["id"])[1], jpeg)
        with self.assertRaises(UserError):
            reopened.add_photo(self.project, {"anchor": "假文件"}, b"<svg></svg>")


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.server = LocalServer(0, Store(Path(self.directory.name) / "interviews.sqlite3"))
        thread = Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, path, method="GET", data=None, *, authorized=True, host=None):
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            headers = {"Content-Type": "application/json"}
            if authorized:
                headers["X-Interview-Token"] = self.server.token
            if host:
                headers["Host"] = host
            connection.request(method, path, json.dumps(data) if data is not None else None, headers)
            result = connection.getresponse()
            return result.status, result.read(), dict(result.getheaders())
        finally:
            connection.close()

    def test_page_and_complete_interview(self):
        code, html, headers = self.request("/")
        self.assertEqual(code, 200)
        self.assertIn(self.server.token.encode(), html)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(self.request("/api/interviews", host="bad.example")[0], 403)
        self.assertEqual(self.request("/api/interviews", "POST", {"title": "未授权"}, authorized=False)[0], 403)
        code, body, _ = self.request("/api/interviews", "POST", {"title": "演示访谈"})
        self.assertEqual(code, 201)
        path = f"/api/interviews/{json.loads(body)['id']}"
        photo = base64.b64encode(b"\xff\xd8\xffsynthetic").decode()
        self.assertEqual(self.request(path + "/photos", "POST", {"anchor": "格子衬衫", "image": photo})[0], 200)
        self.assertEqual(self.request(path + "/memoir")[0], 400)
        self.assertEqual(self.request(path + "/turns", "POST", {
            "words": "我当时每天步行上学。",
            "signal": "normal",
            "use_state": "approved",
        })[0], 200)
        code, data, headers = self.request(path + "/memoir")
        self.assertEqual(code, 200)
        self.assertIn("我当时每天步行上学。", data.decode())
        self.assertIn("attachment", headers["Content-Disposition"])


    def test_saved_transcript_can_be_corrected_and_reexported(self):
        _, body, _ = self.request("/api/interviews", "POST", {"title": "口述修订"})
        path = f"/api/interviews/{json.loads(body)['id']}"
        self.request(path + "/turns", "POST", {
            "words": "以前走东边的小路。",
            "year": "2003",
            "signal": "normal",
            "use_state": "approved",
        })
        code, body, _ = self.request(path)
        self.assertEqual(code, 200)
        original = json.loads(body)["turns"][0]
        turn_path = f"{path}/turns/{original['id']}"
        response = self.request(turn_path, "POST", {
            "words": "以前走西边的小路。\n那里有一座桥。",
            "year": "约 2003 年，待确认",
            "use_state": "approved",
        })
        self.assertEqual(response[0], 200)
        code, export, _ = self.request(path + "/memoir")
        self.assertEqual(code, 200)
        self.assertIn("那里有一座桥。", export.decode())
        self.assertIn("约 2003 年，待确认", export.decode())
        self.assertNotIn("东边", export.decode())

        self.assertEqual(self.request(turn_path, "POST", {
            "words": "   ",
            "use_state": "private",
        })[0], 400)
        self.assertEqual(self.request(path + "/memoir")[0], 200)
        self.assertEqual(self.request(turn_path, "POST", {"use_state": "private"})[0], 200)
        _, body, _ = self.request(path)
        turn = json.loads(body)["turns"][0]
        self.assertEqual(turn["id"], original["id"])
        self.assertEqual(turn["words"], "以前走西边的小路。\n那里有一座桥。")
        self.assertEqual(turn["event_year"], "约 2003 年，待确认")
        self.assertEqual(self.request(path + "/memoir")[0], 400)

    def test_prompt_uses_current_permission_and_current_gate(self):
        _, body, _ = self.request("/api/interviews", "POST", {"title": "授权测试"})
        path = f"/api/interviews/{json.loads(body)['id']}"
        self.request(path + "/photos", "POST", {"anchor": "格子衬衫"})
        self.request(path + "/turns", "POST", {
            "words": "能分享的一句话",
            "signal": "normal",
            "use_state": "draft",
            "share_ai": "on",
        })
        self.request(path + "/turns", "POST", {
            "words": "不能进入提示词的一句话",
            "signal": "normal",
            "use_state": "private",
        })
        payload = {"photo_id": 1, "turn_id": 1, "share_anchor": True}
        self.assertEqual(self.request(path + "/prompt", "POST", {**payload, "share_anchor": False})[0], 400)
        code, prompt, _ = self.request(path + "/prompt", "POST", payload)
        self.assertEqual(code, 200)
        self.assertIn("能分享的一句话", prompt.decode())
        self.assertNotIn("不能进入提示词的一句话", prompt.decode())
        self.request(path + "/turns/1", "POST", {"use_state": "private", "share_ai": "on"})
        self.assertEqual(self.request(path + "/prompt", "POST", payload)[0], 400)
        self.request(path + "/turns", "POST", {"signal": "pause", "use_state": "skip"})
        self.assertEqual(self.request(path + "/prompt", "POST", {**payload, "turn_id": None})[0], 400)


if __name__ == "__main__":
    unittest.main()
