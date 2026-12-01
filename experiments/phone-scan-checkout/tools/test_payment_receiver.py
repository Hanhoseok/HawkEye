"""payment_receiver.py 테스트 (표준 라이브러리 unittest).
실행: python -m unittest discover -s tools -p "test_*.py"
"""
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import payment_receiver as pr


def sample(order_id=1, device="dev-a"):
    return {
        "v": 1, "device_id": device, "order_id": order_id, "session_id": "S1",
        "paid_at": "2026-12-02T14:03:05.123+09:00", "paid_at_epoch_ms": 1764651785123,
        "total": 4200, "count": 2,
        "items": [{"barcode": "4710128023022", "name": "애플사이다", "price": 1800, "qty": 1},
                  {"barcode": "8801056018900", "name": "칸타타", "price": 2400, "qty": 1}],
    }


class ReceiverTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)
        self.store = pr.PaymentStore(self.out)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), pr.make_handler(self.store, echo=lambda m: None))
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.tmp.cleanup()

    def post(self, obj, raw=None):
        body = raw if raw is not None else json.dumps(obj).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}/payments", data=body,
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def lines(self):
        f = self.out / "2026-12-02" / "payments.jsonl"
        return [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []

    def test_saves_and_acks(self):
        code, body = self.post(sample())
        self.assertEqual(code, 200)
        self.assertEqual(body, {"ok": True, "key": "dev-a:1", "duplicate": False, "recv": body["recv"]})
        rows = self.lines()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["data"]["items"][0]["name"], "애플사이다")
        latest = json.loads((self.out / "latest_payment.json").read_text(encoding="utf-8"))
        self.assertEqual(latest["key"], "dev-a:1")

    def test_duplicate_is_acked_but_not_stored_twice(self):
        self.post(sample())
        code, body = self.post(sample())
        self.assertEqual(code, 200)
        self.assertTrue(body["duplicate"])
        self.assertEqual(len(self.lines()), 1)
        code, body = self.post(sample(device="dev-b"))       # 다른 노트북의 같은 주문번호는 별개
        self.assertFalse(body["duplicate"])
        self.assertEqual(len(self.lines()), 2)

    def test_duplicates_survive_restart(self):
        self.post(sample())
        again = pr.PaymentStore(self.out)
        self.assertIn("dev-a:1", again.keys)

    def test_rejects_bad_payloads(self):
        bad_total = sample(); bad_total["total"] = 1
        no_items = sample(); no_items["items"] = []
        bad_ver = sample(); bad_ver["v"] = 2
        for obj in (bad_total, no_items, bad_ver):
            code, body = self.post(obj)
            self.assertEqual(code, 400)
            self.assertFalse(body["ok"])
        code, _ = self.post(None, raw=b"not json")
        self.assertEqual(code, 400)
        self.assertEqual(self.lines(), [])

    def test_health(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/health", timeout=5) as r:
            self.assertEqual(json.loads(r.read())["ok"], True)


if __name__ == "__main__":
    unittest.main()
