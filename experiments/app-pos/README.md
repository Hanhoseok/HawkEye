# app-pos — 관리자 앱 · 모의 결제 · 테스트 기록

담당: 한호석

## 하는 일

1. **관리자 앱 (모바일)**: Figma로 화면을 설계한 뒤, 카메라의 RTSP 영상을 모바일에서
   볼 수 있는 앱을 만든다. 알림을 받으면 고객 번호, 확인이 필요한 상품, 관련 영상을 보여주고
   "결제 확인 완료" / "잘못된 알림"으로 처리할 수 있게 한다.
2. **모의 결제 시스템**: 영상 처리 결과와 바로 연결해 시험할 수 있도록 결제 성공·실패를
   만들어내는 모의 계산대를 구현한다.
3. **테스트 기록**: 다른 팀원들의 테스트 결과를 받아 기록·정리하고 다음 테스트 방법을 정한다.

## 폴더 구성 (권장)

```
app-pos/
├─ design/        # Figma 링크, 화면 설계 캡처
├─ app/           # 모바일 앱
├─ pos-mock/      # 모의 결제 시스템
└─ test-log/      # 팀 테스트 결과 기록
```

## 설계

`docs/design.md` — 구성, 사건(case) 규칙, API, 오류 처리.

## 경보 서버 실행

```bash
cd experiments/app-pos/server
python -m venv .venv
.venv\Scripts\activate                 # Windows
pip install -r requirements.txt
python -m pytest -q                     # 테스트
python -m hawkeye_server --host 0.0.0.0 --port 8000
```

설정은 환경변수로 준다 (`hawkeye_server/__main__.py` 참고).

| 변수 | 뜻 | 기본값 |
|---|---|---|
| `HAWKEYE_DB` | SQLite 파일 | `data/hawkeye.db` |
| `HAWKEYE_SNAPSHOTS` | 장면 사진 폴더 | `data/snapshots` |
| `HAWKEYE_API_KEY` | 설정하면 `X-API-Key` 헤더 필요 | 없음 |
| `HAWKEYE_STREAMS` | 앱에 내려줄 RTSP 주소 `cam1=rtsp://...,cam2=...` | 없음 |
| `HAWKEYE_PUBLISH_STREAMS` | 앱 촬영 탭이 영상을 보낼 SRT 주소 `cam1=srt://...,cam2=...`. 송출 계정이 들어 있어 `HAWKEYE_API_KEY` 가 있을 때만 내려준다 | 없음 |

`server/data/`(DB·장면 사진)는 사람이 찍힌 사진이 있어 커밋되지 않는다.

## 경보 전송 클라이언트 · AI 화면 송출 · 시뮬레이터

`client/hawkeye_client` — 어떤 탐지 방식이든 경보 서버로 경보를 보내고, 그린 화면을 관리자 앱 AI 화면으로 송출할 수 있는 작은 모듈 (표준 라이브러리만 사용).
팀 방식이 정해지면 `final/` 에서 아래처럼 붙인다.

```python
from hawkeye_client import AlertPublisher, build_event

alerts = AlertPublisher("http://127.0.0.1:8000", camera_id="cam1")   # 또는 AlertPublisher.from_env(os.environ)
alerts.publish(build_event(person_id=3, level="HIGH_RISK", taken=2, paid=1,
                           items=[{"name": "과자", "taken": 1, "paid": 0}]), jpeg=jpeg_bytes)
alerts.close()   # 끝날 때 남은 경보를 모두 보낸다
```

AI 화면(앱 라이브의 'AI 탐지 화면 보기')은 파이프라인이 그린 이미지를 넘기기만 하면 된다. `push` 는 바로 돌아오고, 밀리면 최신 장면만 남긴다.

```python
from hawkeye_client import FrameStreamer

ai = FrameStreamer()             # 서버 안에서: rtsp://<Tailscale IP>:8554/<카메라>_ai 로 계정 없이 송출 (HAWKEYE_AI_RTSP 로 바꿈)
ai.push("cam1", annotated_bgr)   # numpy BGR (높이, 폭, 3) uint8 — 처리한 장면마다
ai.close()
```

- 송출은 초당 10장 고정(새 장면이 없으면 직전 장면 반복), 폭 1280 이하로 줄임, H.264 Main · yuv420p · B-프레임 없음 · 1초 키프레임.
- 인코더는 처음에 `h264_nvenc` 를 시험해 보고 안 되면 `libx264` (`HAWKEYE_AI_ENCODER=libx264` 로 고정).
- 새 장면이 10초 없으면 송출을 멈춘다 (앱은 "AI 화면을 받을 수 없음"). ffmpeg 가 죽으면 1초부터 최대 30초 간격으로 다시 띄운다.
- 파이프라인 없이 확인: `python -m hawkeye_client.stream_demo [--camera cam1 --camera cam2] [--seconds 60]` — 시계·움직이는 상자를 그려 보낸다. 화면 아래 시계로 AI 화면 지연을 잴 수 있다.

파이프라인 없이 앱을 시험·시연할 때는 시뮬레이터를 쓴다.

```bash
cd experiments/app-pos/client
python -m hawkeye_client.simulate --server http://127.0.0.1:8000 --scenario all
# theft(결제 없이 퇴장) / partial(일부만 결제) / paid(결제 후 통과) / came_back(되돌아가 결제)
python -m pytest -q    # 테스트 (서버 venv 로 실행: fastapi 가 필요)
```

## RTSP 중계기

`relay/README.md` — 카메라(또는 녹화 영상) → `rtsp://<PC>:9554/cam1` 로 파이프라인·앱에 나눠 준다.

렌탈 GPU 서버(촬영 폰 SRT 송출 · 녹화 · 재생 · Tailscale)는 `relay/README.md` 의 '렌탈 서버 (Linux)' 절과 `deploy/start.sh`.

## 관리자 앱 (안드로이드)

```bash
cd experiments/app-pos/app
echo sdk.dir=C:/Users/<사용자>/AppData/Local/Android/Sdk > local.properties   # 처음 한 번
gradlew.bat :admin:testDebugUnitTest      # 단위 테스트
gradlew.bat :admin:assembleDebug          # APK: admin/build/outputs/apk/debug/admin-debug.apk
adb install -r admin/build/outputs/apk/debug/admin-debug.apk
```

- 앱 설정 화면에서 경보 서버 주소를 넣는다. 에뮬레이터는 `http://10.0.2.2:8000`, 실제 폰은 노트북 IP (같은 와이파이).
- 아래 탭은 경보 · 라이브 · 지난 영상 · 촬영 · 설정.
- **설정 > 매장 세팅**: 바닥에 놓은 4개를 짚고 구역을 그려 그날의 기준을 잡은 뒤 탐지를 시작하는 세팅 화면을 앱 안에서 연다.
  화면은 앱이 아니라 서버의 세팅 서버가 준다 (`experiments/tracking/scripts/live_setup_serve.py`, 포트 8780). `deploy/start.sh` 는 세팅 서버를 켜지 않으므로 pipeline 창에서 따로 켠다.
  주소는 설정의 서버 주소에서 기기만 읽어 `http://<기기>:8780/` 로 만든다 (`domain/SetupLink.kt`, `docs/design.md` §13).
- 라이브 화면 주소는 서버의 `HAWKEYE_STREAMS` 에서 받는다.
- **촬영 탭**: 폰 뒤쪽 카메라 영상을 서버로 보낸다 (Larix 대신). 카메라(cam1 전체 · cam2 선반)만 고르고 폰을 가로로 눕혀 '송출 시작'.
  주소는 서버의 `HAWKEYE_PUBLISH_STREAMS` 에서 받고, 화질은 1920x1080 · 30fps · H.264 · 5Mbps 로 고정이다.
  미리보기를 두 손가락으로 벌리면 확대, 누르면 그 자리에 초점 · 밝기를 맞춘다 (보내는 영상도 같이 바뀐다. 배율은 폰이 기억한다).
  다른 탭 · 앱을 뒤로 · 화면을 꺼도 송출은 이어진다. 카메라 하나에 폰 하나 (`relay/README.md` 의 '촬영 폰', `docs/design.md` §12).
  에뮬레이터 뒤쪽 카메라는 1280x720 까지라 미리보기 없이 "1080p 30fps 송출을 지원하지 않아요" 가 뜬다 — 송출은 실제 폰에서 확인한다.
- 렌탈 서버에 붙일 때: 폰에 Tailscale 을 켜고 서버 주소 `http://<서버 Tailscale IP>:8000`, API 키는 서버 `deploy/.env` 의 `HAWKEYE_API_KEY`.
- 화면 (서버가 녹화를 지원할 때 — `docs/design.md` §10):
  - 경보 목록 위: 카메라 송출 중 표시(2시간 넘으면 주황 — 켜 둔 채 잊음), 서버 디스크 부족 경고
  - 라이브: 카메라 전환(cam1 전체 · cam2 선반)과 두 카메라를 위아래로 같이 보는 **함께**(카메라가 2대 이상일 때, 선택 기억), **AI 탐지 화면** 체크박스(사람 상자·번호, 선택 기억), 끊기면 자동 재접속(화면마다 따로). 주소(보기 계정 포함)는 화면에 표시하지 않는다.
    함께 볼 때는 영상 두 개를 동시에 받아 데이터를 한 화면의 두 배 쓴다. 알림에서 특정 카메라의 라이브를 열어도 함께 보기는 그대로다 (요청한 카메라가 이미 화면에 있다)
  - 영상 조작 (라이브 · 사건 클립 · 지난 영상 · 보관함 공통): 영상을 한 번 누르면 조작부가 나온다. **전체 화면**(가로, 보던 곳에서 이어짐). 녹화 영상은 동그란 손잡이가 있는 재생바를 끌어 옮기고, 화면 왼쪽 · 오른쪽을 **두 번 누르면 5초 뒤로 · 앞으로**
  - 사건 상세 '관련 영상': 경보 전 30초 ~ 후 5초 카메라별 클립 (녹화 중이면 기다렸다 재생), '경보 1분 전부터 지난 영상 보기'
  - 사건 상세 '결제하지 않은 물품': 탐지가 경보에 실어 보낸 물품 종류와 개수 (`kinds`). 일부만 미결제면 '가져간 물품 · 이 중 N개 미결제' 로 적는다 — 결제는 종류별로 알 수 없다
  - 지난 영상: 날짜 막대 · 녹화 목록 · 시각을 고르면 그 시각이 든 **10분 조각**을 받아 그 시각부터 재생. 재생 중에는 이어진 녹화 전체가 타임라인으로 나오고, 누르거나 끌면 그 자리의 조각으로 간다. 조각이 끝나면 다음 조각으로 넘어간다. 보고 있는 장면의 실제 시각 표시
  - 지난 영상 > 보관함: 미리 찍은 촬영 영상을 회차 폴더 → 장면으로 보고, 전체 · 선반 카메라를 같은 순간으로 바꿔 봄. 길게 눌러 여러 장면을 다른 폴더로 옮기거나 지우고, 폴더를 만들고 이름을 바꾼다. 'AI 탐지 화면' 을 켜면 저장된 추적 기록으로 그린 사람 상자 · 번호 영상으로 바꿔 봄. 아래 'AI 판정' 시간표(언제 · 어떤 판정 · 누구)를 누르면 그 순간 3초 전부터 (`docs/design.md` §11)
- 개발 PC 확인 환경: JDK 21, Android SDK 37(compileSdk), AGP 9.2.1, Kotlin 2.4.10, Gradle 9.5.1 (Gradle 은 JDK 25 로 돌지 않는다 — `JAVA_HOME` 을 JDK 21 로)

## PC 웹 대시보드

경보 서버를 띄우면 브라우저에서 `http://127.0.0.1:8000` 으로 연다. 왼쪽에 카메라 라이브(크게·전체화면), 오른쪽에 경보 목록·상세·처리.
경보가 오면 화면 위에 알림 띠가 뜨고 소리가 난다. 앱과 같은 서버를 쓰므로 PC·폰 어느 쪽에서 처리해도 서로 반영된다.

라이브를 보려면 서버에 브라우저용 주소를 알려 준다: `HAWKEYE_WEB_STREAMS=cam1=http://127.0.0.1:8889/cam1`

화면 로직 테스트: `cd server && node --test "tests/js/*.test.mjs"`

## PC 한 대로 시험하기 (폰·에뮬레이터 없이)

모든 구성 요소가 이 PC 안(127.0.0.1)에서만 통신한다. 방화벽 설정이 필요 없다.

```powershell
# 1) 중계기 — 카메라 (또는 카메라가 없으면 .\run-replay.ps1 로 시험 화면)
cd experiments\app-pos\relay
$env:MTX_RTSPADDRESS = "127.0.0.1:9554"
.\run-camera.ps1     # 카메라 IP·RTSP 계정·비밀번호를 물어본다 (비밀번호는 화면에 안 보이고 저장 안 됨)

# 2) 경보 서버 + 대시보드 (다른 터미널)
cd experiments\app-pos\server
$env:HAWKEYE_WEB_STREAMS = "cam1=http://127.0.0.1:8889/cam1"
python -m hawkeye_server --port 8000
#   → 브라우저에서 http://127.0.0.1:8000

# 3) 경보 보내기 (다른 터미널, 시뮬레이터)
cd experiments\app-pos\client
python -m hawkeye_client.simulate --scenario all
```

## 한 번에 시험하기 (개발 PC + 안드로이드 에뮬레이터)

```bash
# 1) 중계기 (녹화 모드, 시험 화면)
relay
un-replay.ps1
# 2) 경보 서버 (에뮬레이터용 라이브 주소)
set HAWKEYE_STREAMS=cam1=rtsp://10.0.2.2:9554/cam1
python -m hawkeye_server --port 8000
# 3) 경보 보내기 (시뮬레이터. 실제 탐지 방식은 final/ 통합 때 연결)
python -m hawkeye_client.simulate --server http://127.0.0.1:8000 --scenario all
# 4) 에뮬레이터에 앱 설치·실행
```

## 주의

RTSP 주소, 카메라 계정, API 키는 코드에 넣지 않고 `.env`에 둔다 (커밋되지 않음).

## 실험 기록

| 날짜 | 대상 | 시험 내용 | 결과 | 다음 할 일 |
|---|---|---|---|---|
| | | | | |
