#!/usr/bin/env python3
"""셀프 계산대 결제 기록 수신기 (서버용). 표준 라이브러리만 쓴다 — 이 파일 하나만 복사하면 된다.

  서버  : python3 payment_receiver.py                 (기본: TCP 4230, 모든 인터페이스)
  노트북: npm start  (PAYMENT_SINK 기본값 http://100.118.214.101:4230)

TCP 위의 HTTP 로 받는다. 디스크에 저장(fsync)한 뒤에만 200 + {"ok": true} 로 응답하므로,
노트북은 이 응답을 받아야만 "전송 완료"로 표시한다. 응답이 없거나 실패면 노트북이 다시 보낸다.
같은 결제(device_id + order_id)가 다시 오면 저장하지 않고 {"ok": true, "duplicate": true} 로 응답한다.

  POST /payments   결제 1건 (JSON)
  GET  /health     {"ok": true}

옵션
  --port 4230          수신 포트
  --bind 0.0.0.0       이 주소로만 받기 (예: Tailscale 주소 100.118.214.101)
  --out payment_relay  저장 폴더. <결제 날짜>/payments.jsonl, latest_payment.json

접근 제어(방화벽·Tailscale ACL)는 이 프로그램에 없다. 서버 쪽에서 따로 설정한다.

저장 형식 (한 줄 = JSON 하나):
  {"recv": "서버 수신 시각", "src": "보낸 주소", "key": "device_id:order_id", "data": {결제 원본}}
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MAX_BODY = 256 * 1024


def iso_now() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def validate(p) -> str | None:
    """문제가 있으면 이유 문자열, 없으면 None."""
    if not isinstance(p, dict):
        return "JSON 객체가 아님"
    if p.get("v") != 1:
        return "지원하지 않는 형식 버전 (v != 1)"
    if not isinstance(p.get("device_id"), str) or not p["device_id"]:
        return "device_id 없음"
    if not isinstance(p.get("order_id"), int) or isinstance(p.get("order_id"), bool):
        return "order_id 가 정수가 아님"
    if not isinstance(p.get("paid_at"), str):
        return "paid_at 없음"
    items = p.get("items")
    if not isinstance(items, list) or not items:
        return "items 가 비어 있음"
    total = 0
    for i, it in enumerate(items):
        if not isinstance(it, dict):
            return f"items[{i}] 가 객체가 아님"
        for k in ("price", "qty"):
            if not isinstance(it.get(k), int) or isinstance(it.get(k), bool):
                return f"items[{i}].{k} 가 정수가 아님"
        if not isinstance(it.get("name"), str):
            return f"items[{i}].name 없음"
        total += it["price"] * it["qty"]
    if p.get("total") != total:
        return f"total({p.get('total')}) 이 품목 합계({total}) 와 다름"
    return None


class PaymentStore:
    def __init__(self, out_dir: Path):
        self.out_dir = Path(out_dir)
        self.lock = threading.Lock()
        self.keys: set[str] = set()
        self.count = 0
        self._load_keys()

    def _load_keys(self) -> None:
        """이미 저장된 결제의 키를 읽어 둔다 → 서버를 다시 켜도 중복을 막는다."""
        if not self.out_dir.exists():
            return
        for f in sorted(self.out_dir.glob("*/payments.jsonl")):
            with open(f, encoding="utf-8") as fh:
                for line in fh:
                    try:
                        self.keys.add(json.loads(line)["key"])
                    except (ValueError, KeyError, TypeError):
                        pass

    def save(self, payload: dict, src: str) -> tuple[bool, str, str]:
        """(새로 저장했는지, 키, 수신 시각)."""
        key = f"{payload['device_id']}:{payload['order_id']}"
        recv = iso_now()
        with self.lock:
            if key in self.keys:
                return False, key, recv
            day = payload["paid_at"][:10] if len(payload["paid_at"]) >= 10 else datetime.now().strftime("%Y-%m-%d")
            d = self.out_dir / day
            d.mkdir(parents=True, exist_ok=True)
            rec = {"recv": recv, "src": src, "key": key, "data": payload}
            with open(d / "payments.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                fh.flush()
                os.fsync(fh.fileno())            # 디스크에 쓴 뒤에만 응답한다
            tmp = self.out_dir / "latest_payment.json.tmp"
            tmp.write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(tmp, self.out_dir / "latest_payment.json")
            self.keys.add(key)
            self.count += 1
            return True, key, recv


def make_handler(store: PaymentStore, echo=print):
    class Handler(BaseHTTPRequestHandler):
        server_version = "payment-receiver/1"

        def _reply(self, code: int, obj: dict) -> None:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):            # 기본 접속 로그는 끄고 아래에서 필요한 것만 출력
            pass

        def do_GET(self):
            if self.path.split("?")[0] == "/health":
                return self._reply(200, {"ok": True, "stored": store.count})
            self._reply(404, {"ok": False, "error": "not_found"})

        def do_POST(self):
            if self.path.split("?")[0] != "/payments":
                return self._reply(404, {"ok": False, "error": "not_found"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if n <= 0 or n > MAX_BODY:
                return self._reply(400, {"ok": False, "error": "본문 길이가 잘못됨"})
            try:
                payload = json.loads(self.rfile.read(n).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return self._reply(400, {"ok": False, "error": "JSON 이 아님"})
            err = validate(payload)
            if err:
                echo(f"[{datetime.now():%H:%M:%S}] 거부 ({self.client_address[0]}): {err}")
                return self._reply(400, {"ok": False, "error": err})
            try:
                new, key, recv = store.save(payload, self.client_address[0])
            except OSError as e:
                echo(f"[{datetime.now():%H:%M:%S}] 저장 실패: {e}")
                return self._reply(500, {"ok": False, "error": f"저장 실패: {e}"})
            if new:
                items = ", ".join(f"{it['name']} x{it['qty']}" for it in payload["items"])
                echo(f"[{datetime.now():%H:%M:%S}] 결제 #{payload['order_id']} {payload['paid_at']} "
                     f"{payload['total']:,}원 · {items} (from {self.client_address[0]})")
            self._reply(200, {"ok": True, "key": key, "duplicate": not new, "recv": recv})

    return Handler


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description="셀프 계산대 결제 기록 수신기 (TCP/HTTP)")
    ap.add_argument("--port", type=int, default=4230)
    ap.add_argument("--bind", default="0.0.0.0")
    ap.add_argument("--out", default="payment_relay")
    args = ap.parse_args()
    store = PaymentStore(Path(args.out))
    httpd = ThreadingHTTPServer((args.bind, args.port), make_handler(store, lambda m: print(m, flush=True)))
    print(f"결제 수신 대기: TCP {args.bind}:{args.port} → {Path(args.out).resolve()} "
          f"(이미 저장된 결제 {len(store.keys)}건)", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
