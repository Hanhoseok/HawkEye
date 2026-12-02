# 관리자 앱 · 경보 서버 · 영상 중계 설계

담당: 한호석 · 작성: 2026-10-01

파이프라인이 낸 경보를 관리자 폰으로 전달하고, 관리자가 처리한 결과를 기록한다.
매장 카메라 영상은 RTSP로 중계해 앱에서 실시간으로 본다.

## 1. 범위

| 포함 (한호석) | 포함하지 않음 (다른 팀원) |
|---|---|
| 경보 서버 (`server/`) + PC 웹 대시보드 (`server/hawkeye_server/dashboard`) | 사람·물건 탐지, 추적 (왕규원) |
| 안드로이드 관리자 앱 (`app/`) | 모의 결제 시스템, 결제 개수 대조 (왕규원) |
| RTSP 중계기 설정 (`relay/`) | 행동 인식 모델 (정준우) |
| 경보 전송 클라이언트·시뮬레이터 (`client/`) | |

## 2. 결정 사항

> **탐지 방식과 분리한다 (2026-10-01).** 팀의 최종 탐지 방식(정준우 모델 / 왕규원 파이프라인 / 혼합)이 아직 정해지지 않아,
> 다른 팀원 폴더는 수정하지 않는다. 경보 전송은 이 폴더의 독립 클라이언트(`client/`, 표준 라이브러리만 사용)로 두고,
> 방식이 정해지면 `final/` 통합 때 붙인다. 앱·서버가 아는 것은 §5의 경보 JSON 형식 하나뿐이다.

| 항목 | 결정 | 이유 |
|---|---|---|
| 시연 | 녹화 영상으로 끝까지 연결 → 이후 실시간 카메라로 교체 | 녹화/실시간을 같은 구조로 교체 가능하게 설계 |
| 앱 | Kotlin + Jetpack Compose (안드로이드) | RTSP 기본 재생(Media3), 개발 PC에서 빌드·에뮬레이터 검증 가능 |
| 서버 | Python 3.11 + FastAPI + SQLite | 파이프라인과 같은 언어, 파일 하나로 저장 |
| 알림 | 앱이 서버와 WebSocket 연결 유지 (포그라운드 서비스) | Firebase 계정 불필요 |
| 영상 | MediaMTX 중계기 → 파이프라인·앱에 분배 | 카메라 동시 접속 제한 회피, 카메라 계정을 앱에 넣지 않음 |
| 장면 사진 | 파이프라인이 경보 순간 프레임을 JPEG로 첨부 | 녹화·실시간 모두 같은 방식. 클립은 2차 |
| 배포 위치 | 개발은 노트북, 서버는 나중에 AWS로 옮길 수 있게 | 앱은 서버 주소를 설정에서 바꾼다 |

## 3. 구성

```
[카메라 옆 PC]
 카메라 ─RTSP─▶ MediaMTX ─┬─▶ 파이프라인 ──경보 POST(JSON+사진)──▶ 경보 서버 ──WebSocket──▶ 앱
 (녹화 단계: 영상 파일)    │                                      (FastAPI+SQLite)
                           └──────────────── RTSP (라이브 화면) ───────────────────────▶ 앱
```

## 4. 사건(case) 규칙

파이프라인은 한 손님에 대해 경보를 여러 번 낸다 (출구 접근 `WARNING` → 퇴장 `HIGH_RISK`, 또는 `REVIEW`/`CLEAR`).
서버는 **(실행 번호 `run_id`, 카메라 `camera_id`, 손님 번호 `person_id`) 하나를 사건 하나**로 묶는다.
`run_id`가 필요한 이유: 파이프라인을 다시 켜면 손님 번호가 1부터 다시 시작한다.

| 단계 | 순위 | 뜻 |
|---|---|---|
| `CLEAR` | 0 | 집은 것 없음 또는 그만큼 결제 |
| `WARNING` | 1 | 미결제로 출구에 다가섬 (아직 안 나감) |
| `REVIEW` | 2 | 일부만 결제 또는 신원 뒤바뀜 의심 — 관리자 확인 필요 |
| `HIGH_RISK` | 3 | 미결제로 나감 (확정) |

사건 상태(`state`):

| 상태 | 언제 |
|---|---|
| `active` | 경보 단계(WARNING/REVIEW/HIGH_RISK)이고 관리자가 아직 처리하지 않음 |
| `auto_cleared` | WARNING이었다가 CLEAR가 옴 (결제했거나 되돌아옴) |
| `pass` | 처음부터 CLEAR (경보 없이 통과, 오경보 통계용) |
| `resolved` | 관리자가 처리함 |

새 경보가 들어올 때:

1. 사건이 없으면 만든다. 경보 단계면 `active` + **알림**, CLEAR면 `pass` (알림 없음).
2. 사건이 있고 순위가 **올라가면** 단계를 올리고 `active` + **알림**. 관리자가 처리했던 사건이어도 다시 연다(처리 기록은 이력에 남는다).
3. WARNING 상태에서 CLEAR가 오면 `auto_cleared` (조용히 갱신, 폰 알림 지움).
4. 같은 순위거나 내려가면 숫자·사진만 갱신 (알림 없음). 이미 확정된 단계(REVIEW/HIGH_RISK)는 CLEAR로 내리지 않는다.

관리자 처리: `paid_confirmed`(결제 확인 완료) / `false_alarm`(잘못된 알림). 처리 이력은 모두 남긴다.

## 5. API

인증: 환경변수 `HAWKEYE_API_KEY`가 설정되면 모든 요청에 헤더 `X-API-Key` 필요 (WebSocket은 `?key=`). 비어 있으면 인증 없음(로컬 개발).

| 메서드 | 경로 | 용도 |
|---|---|---|
| `POST` | `/api/events` | 탐지 쪽 → 경보 하나 (아래 형식) |
| `GET` | `/api/cases` | 사건 목록. `state`, `updated_since`(ISO8601), `limit` |
| `GET` | `/api/cases/{id}` | 사건 상세 + 경보 이력 + 처리 이력 |
| `POST` | `/api/cases/{id}/resolution` | `{"resolution": "paid_confirmed" \| "false_alarm", "note": "..."}` |
| `GET` | `/api/events/{id}/snapshot.jpg` | 장면 사진 |
| `GET` | `/api/stats` | 상태·처리별 개수 (오경보율 계산용) |
| `GET` | `/api/config` | 앱 설정 (라이브·AI 화면 RTSP 주소, 송출 중 여부, 녹화 기능 켜짐) |
| `GET` | `/healthz` | 상태 확인 + 디스크 여유 (`degraded` = 여유 부족) |
| `GET` | `/api/recordings` | 녹화 구간 목록. `camera_id`, `start`·`end`(ISO8601+오프셋, 기본 최근 24시간) — §10 |
| `GET` | `/api/recordings/{camera_id}/video` | 지난 영상 MP4. `start`, `duration`(1~120초) — §10 |
| `GET` | `/api/cases/{id}/clips` | 사건 클립 정보 (기준 시각, 구간, 카메라별 녹화 여부) — §10 |
| `GET` | `/api/cases/{id}/clips/{camera_id}.mp4` | 사건 클립 MP4 — §10 |
| `GET` | `/api/publish` | 촬영 탭이 영상을 보낼 SRT 주소 `{targets:[{camera_id,url}]}`. API 키가 설정된 서버만 (`503 publish_unavailable`) — §12 |
| `WS` | `/ws` | 서버 → 앱 실시간 메시지 |

### 경보 입력 (`POST /api/events`)

파이프라인 `RiskEvent.to_dict()`에 세 필드를 더한다.

```json
{
  "run_id": "2026-10-01T15:20:11-a1b2",
  "camera_id": "cam1",
  "event": {
    "person_id": 3, "level": "WARNING", "zone": "EXIT", "frame": 1043,
    "timestamp": "00:00:34.766", "time_sec": 34.766, "bbox": [610, 280, 780, 700],
    "taken": 2, "paid": 1, "unpaid": 1, "take_frames": [[812, 840]],
    "reason": "...", "identity_check": 0.82,
    "items": [{"name": "과자", "taken": 2, "paid": 1}]
  },
  "snapshot_jpeg_b64": "<선택: base64 JPEG>"
}
```

`items`는 선택 항목이다. 왕규원 선반 지도 3단계(품목별 개수)가 들어오면 채워지고, 앱은 있을 때만 품목별로 보여준다.

### 실시간 메시지 (`WS /ws`)

```json
{"type": "case.updated", "notify": true, "case": { ...사건 요약... }}
```

`notify`가 `true`일 때만 앱이 폰 알림을 띄운다. 연결이 끊겼다 붙으면 앱은 `GET /api/cases?updated_since=<마지막 수신 시각>`으로 놓친 사건을 받는다.

## 6. 오류 처리

| 상황 | 처리 |
|---|---|
| 서버가 꺼져 있음 | 전송 클라이언트는 별도 스레드에서 재시도하고, 호출한 쪽(영상 처리)은 멈추지 않는다 |
| 전송 대기열이 가득 참 | 가장 오래된 것을 버리고 경고 로그 |
| 잘못된 경보 형식 | 422 응답, 저장하지 않음 |
| 앱 연결 끊김 | 지수 백오프로 재연결, 재연결 후 놓친 사건 조회 |
| 사진 없음 | 사건은 저장하고 사진만 비움 |

## 7. 시험

- 서버: 사건 규칙(순수 함수), API, WebSocket 알림을 pytest로 시험
- 전송 클라이언트: 재시도·대기열·비차단·실제 HTTP 시험, 시뮬레이터 시나리오를 실제 서버 코드에 통과시켜 사건 상태 확인
- 앱: 서버 응답 파싱·상태 갱신 단위 시험 + 에뮬레이터에서 화면 확인
- 연결 시험: 시뮬레이터 → 서버 → 에뮬레이터 앱 알림 (실제 파이프라인 연결은 `final/` 통합 때)

## 8. PC 웹 대시보드

폰 없이 PC 화면(또는 발표 프로젝터)에서 라이브와 경보를 함께 본다. 경보 서버가 같은 주소(`http://127.0.0.1:8000`)로 띄운다.

| 항목 | 결정 |
|---|---|
| 데이터 | 앱과 같은 REST·WebSocket API. PC와 폰 어느 쪽에서 처리해도 서로 반영 |
| 라이브 | 브라우저는 RTSP를 못 틀어서 중계기가 WebRTC(WHEP)로도 내보낸다. 주소는 `/api/config`의 `web_url` (`HAWKEYE_WEB_STREAMS`) |
| 보안 | 페이지(HTML·JS)는 공개, 데이터 API는 API 키로 보호. 중계기 WebRTC는 127.0.0.1에서만 열고 대시보드 출처만 허용 |
| 규칙 | 앱과 같다: 최신 갱신만 반영, 새 사건·단계 상승 시 알림 띠+소리, 처리·자동 해제 시 띠 내림, 재연결 시 놓친 사건 다시 받기, 끊긴 동안 '연결 끊김' 유지 |
| 구현 | 빌드 도구·외부 라이브러리 없음 (HTML·CSS·ES 모듈). 화면 로직(`store.js`)은 `node --test`로 시험 |

`/api/config`의 카메라 항목은 `url`(RTSP, 앱용)과 `web_url`(WebRTC, 대시보드용)을 각각 선택적으로 가진다. 앱은 `url`이 있는 카메라만 재생한다.

## 9. 나중에 할 것

- 서버 AWS 배포 (Docker)
- FCM 푸시 (앱이 꺼져 있어도 알림)

## 10. 녹화 · 사건 클립 · 지난 영상 (2026-11-24)

렌탈 서버 구성(`relay/README.md` '렌탈 서버')에서 MediaMTX 가 촬영 폰 영상(`cam1`, `cam2`)을 녹화하고,
경보 서버가 MediaMTX 재생 API(127.0.0.1 에서만 열림)를 대신 불러 앱에 MP4 로 준다. 앱은 API 키 하나로만 인증한다.

| 항목 | 결정 |
|---|---|
| 켜기 | 환경변수 `HAWKEYE_PLAYBACK_URL` (예: `http://127.0.0.1:9996`). 없으면 녹화 API 는 `503 recordings_unavailable`, `/api/config` 의 `recordings: false` |
| 클립 기준 시각 | 사건의 마지막 경보(CLEAR 제외)의 `event.timestamp` 가 **오프셋 있는 절대 시각**이면 그것(실시간 입력은 프레임 받은 시각) → `anchor: "event"`. 상대 시각(녹화 파일·시뮬레이터)이면 서버가 받은 시각 → `anchor: "received"`. 경보 전송이 늦어도 클립은 원래 장면을 가리킨다 |
| 클립 구간 | 기준 시각 −20초 ~ +10초, 설정의 모든 카메라 (사건 카메라는 `is_case_camera: true`) |
| 아직 녹화 중 | 구간 끝 + 2초 전이면 `202` + `Retry-After` (0단계 시험: 1초 지난 구간은 온전히 받음) |
| 녹화 없음 | `404 no_recording`. 일부만 있으면 있는 만큼 (`partial: true`, `covered_sec`) |
| 클립 상태 | 목록의 카메라별 `status`: `cached`(이미 만든 클립 — 원본 녹화를 지웠거나 MediaMTX 가 꺼져도 재생), `recorded`, `no_recording`, `unavailable`(MediaMTX 에 닿지 않음 — 목록 전체를 실패시키지 않음). MP4·목록 모두 캐시를 먼저 본다 |
| 실제 시작 시각 | MediaMTX `/get` 은 요청 시작 시각이 녹화 안에 있어야 한다 (앞에 이전 녹화가 있으면 404). 그래서 구간 안에서 녹화가 처음 시작되는 시각부터 요청하고, 응답 헤더 `X-Video-Start`·목록의 `video_start` 로 알려 준다 |
| 캐시 | 사건 클립 `HAWKEYE_CLIPS` (20GB · 7일), 지난 영상 조각 `HAWKEYE_CLIPS/chunks` (5GB · 1시간). 같은 파일을 한 번만 받고 임시 파일에 쓴 뒤 이름을 바꾼다. 앱이 앞뒤로 넘길 때 `Range` 요청(206)이 되도록 응답 후 바로 지우지 않는다 |
| 송출 중 여부 | `/api/config` 카메라별 `live: {streaming, since}` — 마지막 녹화 구간 끝이 5초 안이면 송출 중, 이어진 녹화 파일을 거슬러 시작 시각을 구한다 (폰을 켜 둔 채 잊음 알아채기) |
| 디스크 | `/healthz` 가 `HAWKEYE_RECORDINGS` 폴더의 여유가 `HAWKEYE_MIN_FREE_GB`(기본 100) 미만이면 `degraded`. 녹화는 자동 삭제하지 않는다 |
| AI 화면 | `/api/config` 카메라 항목의 `ai_url` (`HAWKEYE_AI_STREAMS`) — 파이프라인이 그린 영상 `cam1_ai`. 송출은 `hawkeye_client.FrameStreamer` (카메라별 최신 장면 1칸 → 고정 10장/초로 ffmpeg, nvenc 안 되면 libx264, 새 장면 10초 없으면 멈춤). 녹화하지 않는다 |

`/api/cases/{id}/clips` 응답:

```json
{"case_id": 1, "anchor": "event", "anchor_time": "2026-11-24T00:19:26.033627Z",
 "start": "...", "end": "...", "delay_sec": 0.42,
 "clips": [{"camera_id": "cam1", "url": "/api/cases/1/clips/cam1.mp4", "is_case_camera": true,
            "status": "recorded", "retry_after": 0, "covered_sec": 24.9, "partial": true, "has_recording": true,
            "video_start": "2026-11-24T00:19:11.138344Z"}]}
```

## 11. 보관함 — 촬영 영상 폴더 (2026-11-24)

라이브가 안 될 때를 대비해 미리 찍은 촬영 영상(1~4차)을 서버에 두고 앱 '지난 영상 > 보관함'에서 본다. 녹화(§10)와 별개.

| 항목 | 결정 |
|---|---|
| 켜기 | `HAWKEYE_LIBRARY` (기본 `data/library`, 렌탈 `run-alert.sh` 는 `$HAWKEYE_DATA/library`). 안에 `library.db` · `files/<uuid>.mp4` · `thumbs/<장면 id>.jpg`. 꺼져 있으면 `503 library_unavailable` |
| 구조 | 폴더(한 단계) → 장면 → 카메라 영상(cam1 전체 · cam2 선반). 파일은 넣은 뒤 옮기지 않고 폴더·이름·소속은 DB 만 바꾼다 |
| 이름 | 앞뒤 공백 빼고 1~40자, 줄바꿈 없음 (`422 invalid_name`). 폴더 이름은 대소문자 무시하고 겹치지 않음 (`409 duplicate_name`). 장면 이름은 겹쳐도 됨 — 가져온 회차(`origin`)를 함께 보여 준다 |
| 정렬 | 폴더 · 장면 모두 자연 정렬 (C2 < C10) |
| 옮기기 · 지우기 | 한 트랜잭션. 없는 장면·폴더가 하나라도 있으면 `404` + `missing` 이고 아무것도 바꾸지 않음. 장면을 지우면 영상·썸네일 파일도 지움 (되돌릴 수 없음 — 앱이 확인을 받는다). 장면이 있는 폴더는 `?with_scenes=true` 일 때만 지움 (`409 not_empty` + `scene_count`) |
| 카메라 시차 | 영상마다 `offset_ms` — 공통 시각 = 재생 위치 + offset_ms (전체 카메라 0). 가져올 때 `--sync experiments/tracking/labels/<촬영>/sync.csv`. 앱은 카메라를 바꿀 때 `위치 + 이전 offset − 새 offset` 으로 이어 보고, 범위를 벗어나면 처음·끝에서 시작하며 알린다 |
| 썸네일 | cam1 의 1초 장면 320px. 장면 `media_at`(영상을 넣거나 바꾼 시각)이 바뀌면 앱이 새로 받는다 |
| 가져오기 | `python -m hawkeye_server.library import --folder "2차 촬영" --camera cam1=<angle1 폴더> --camera cam2=<angle0 폴더> --sync <sync.csv>`. 파일 이름으로 장면을 짝짓는다 (`20261028_C1` = `C01`). H.264 · yuv420p · 폭 1280 · 30fps 이하면 다시 인코딩 없이 담고, 아니면 720p H.264 Main (nvenc → libx264). 소리는 뺀다. 다시 실행해도 겹치지 않고(있는 영상은 건너뜀) 시차만 갱신. `prepare` 는 DB 없이 변환만, `gc` 는 DB 에 없는 오래된 파일 정리 |
| 동시 실행 | 가져오기 · gc 는 `.maintenance.lock`(flock)으로 하나씩만. gc 는 `.part.` 임시 파일과 10분 안에 바뀐 파일을 남긴다 |
| 정리 | `deploy/cleanup.sh` 가 보관함 폴더도 지운다 (사람 얼굴이 찍힌 영상) |
| AI 탐지 화면 | 원본 영상마다 AI 화면 영상 하나 (`ai_videos`, 같은 시간축 — 길이가 1초 넘게 다르면 거부). PC 에서 `tools/ai_render.py` 가 저장된 추적 기록(2차 `dual_eval_pose3` · 3차 `dual_eval_shoot3_prod` · 4차 `dual_eval_shoot4`)으로 사람 상자 · '손님 N' 을 그리고(합침 · 번호 맞바뀜 되돌림 · 두 카메라 짝을 추적 도구 보기와 같은 규칙으로 반영, 판정 결과는 그리지 않음), `import --ai` 로 붙인다. 원본을 바꾸거나 지우면 AI 영상도 지운다. 1차는 기록이 없어 없음 |
| AI 판정 | 영상 위에 그리지 않고 재생 화면 아래 시간표로 (시각 · 단계 · 손님 · 이유 · 가져감/결제/미결제, 누르면 3초 전부터). 원천은 추적 도구가 지금 설정으로 다시 낸 판정 (`experiments/tracking/workbench/data.py --shoot N` → `tools/export_verdicts.py` → `import --verdicts`). 장면 응답의 `verdicts`(ms = 전체 카메라 시각) · `verdict_source`. 장면을 지우면 함께 지움 |

| 메서드 | 경로 | 내용 |
|---|---|---|
| GET | `/api/library` | `{folders:[{id,name,scene_count,total_sec}]}` |
| POST | `/api/library/folders` | `{name}` → 201 폴더 |
| GET · PATCH · DELETE | `/api/library/folders/{id}` | 폴더 안(`{folder, scenes:[{id,folder_id,name,origin,duration,media_at,videos:[{id,camera_id,duration,width,height,offset_ms}],has_thumb}]}`) · 이름 바꾸기 · 지우기(`?with_scenes=true`) |
| PATCH | `/api/library/scenes/{id}` | `{name}` |
| POST | `/api/library/scenes/move` | `{scene_ids, folder_id}` → `{moved}` |
| POST | `/api/library/scenes/delete` | `{scene_ids}` → `{deleted}` (1~500개) |
| GET | `/api/library/videos/{id}.mp4` | 영상 (Range → 206) |
| GET | `/api/library/videos/{id}/ai.mp4` | 그 영상의 AI 화면 (Range). 장면 응답의 영상마다 `has_ai` |
| GET | `/api/library/scenes/{id}/thumb.jpg` | 썸네일 |

## 12. 촬영 탭 — 폰 카메라 송출 (2026-12-02)

촬영 폰마다 Larix 를 깔고 주소 · 화질을 손으로 넣던 것을 관리자 앱 '촬영' 탭으로 옮겼다. 폰에서는 카메라만 고른다. Larix 는 예비로 남긴다.

| 항목 | 결정 |
|---|---|
| 송출 설정 | 1920x1080 가로 · 30fps · H.264 · 5Mbps(자동 조절 없음) · 키프레임 1초 · 소리 없음 · 뒤쪽 카메라 (`domain/Capture.kt` 의 `CaptureProfile`). Larix 에 넣던 값이고 추적 설정 · 구역이 이 해상도 기준이라 화면에서 바꾸지 않는다. 못 하는 폰은 낮춰 보내지 않고 알린다 |
| 라이브러리 | StreamPack 3.2.1 (core · ui · srt). 카메라 → H.264 → MPEG-TS → SRT. 3.2.1 미만으로 내리지 않는다 (3.2.0 은 폰 가동 95시간쯤부터 영상이 깨진다). 이 때문에 빌드 도구를 올렸다 (AGP 9.2.1 · compileSdk 37) |
| 주소 | 경보 서버가 `GET /api/publish` 로 준다 (`HAWKEYE_PUBLISH_STREAMS`). 주소에 송출 계정이 들어 있어 API 키가 설정된 서버에서만 주고, `/api/config` 에는 넣지 않는다. 폰은 메모리에만 두고 화면 · 알림 · 로그 · 저장소에 남기지 않는다 |
| 카메라 수 | 서버 설정이 정한다 (지금 cam1 전체 · cam2 선반). 카메라 하나에 폰 하나, 서로 다른 카메라는 동시에 받는다 |
| 같은 카메라에 두 폰 | 먼저 송출한 폰이 이긴다. MediaMTX `overridePublisher: no` 가 뒤에 온 송출을 거절한다 — 기본값은 새 송출이 기존 송출을 밀어내는데, 밀려난 폰이 자동 재접속으로 다시 빼앗아 두 폰이 번갈아 끊긴다. 앱은 서버가 그 카메라를 받고 있으면 시작을 막는다 (방금 멈춘 내 송출은 15초 봐준다) |
| 뒤에서 송출 | 포그라운드 서비스(유형 camera) + CPU · 와이파이 잠금. 다른 탭 · 앱을 뒤로 · 화면 끔에도 이어진다. 시스템이 앱을 죽이면 다시 켜지지 않는다 (뒤에서는 카메라 서비스를 시작할 수 없다) |
| 끊김 | 1초부터 30초까지 간격을 늘려 다시 붙는다 (StreamPack 은 스스로 다시 붙지 않는다). 붙은 뒤 1.5초를 버텨야 '송출 중' 으로 본다 — 계정이 틀리거나 겹치면 서버가 붙은 직후 끊는다. 60초 넘게 못 붙는데 서버가 그 카메라를 계속 받고 있으면 다른 폰이 차지한 것으로 보고 멈춘다 |
| 서버 수신 확인 | 송출 중 5초마다 `/api/config` 의 `live.streaming` (녹화가 켜진 서버만). 표시만 하고 이것으로 끊거나 다시 붙지 않는다 |
| 방향 | 가로로 눕혔을 때만 시작한다. 촬영 탭에서는 자동 회전이 꺼져 있어도 눕히면 가로가 되고, 송출 중에는 시작한 방향으로 묶는다 |
| 카메라를 놓는 때 | 촬영 탭이 보이는 동안만 연다. 가려질 때 송출 중이 아니면 놓고, 가려진 동안 송출이 끝나면 그때 놓는다 |
| 경보 알림 | 송출 중인 폰은 경보 알림을 울리지 않는다 (거치한 폰이 떨리지 않게). 목록은 계속 갱신된다 |

알아 둘 것

- 송출 중에 촬영 탭을 드나들거나 화면을 끄고 켜면 영상이 잠깐 멈칫한다. 미리보기가 붙고 떨어질 때 StreamPack 이 카메라 세션을 다시 만든다 (에뮬레이터에서 0.4~1.5초). 연결은 끊기지 않는다.
- 송출 중에는 미리보기 뷰를 스트리머에서 떼지 않는다 (`PreviewView.setVideoSourceProvider(null)` 을 부르지 않는다). 떼면 그 카메라에 해제 예약이 걸려 다음에 미리보기를 붙이는 순간 송출이 끊긴다. 카메라를 놓기 직전에만 뗀다.
- 송출 중에 촬영 탭을 떠나면 그 미리보기 뷰는 스트리머에서 떼지 못한 채 메모리에 남는다 (위 규칙 때문에). 탭에 다시 들어오면 새 뷰를 만들고, 남은 뷰는 카메라를 놓을 때 함께 사라진다. 거치해 두고 쓰는 폰에서는 드나들 일이 적어 그대로 둔다.
  뷰 하나를 앱 컨텍스트로 만들어 다시 넣어 쓰는 방식도 해 봤다 — 뷰는 늘지 않았지만 에뮬레이터에서 시작 뒤 22초 동안 영상이 가지 않았고 네 번째 재진입에서 카메라 세션이 멎어 중지도 듣지 않았다. 같은 시험을 지금 방식은 통과해서 쓰지 않는다.
- 송출 중에 설정에서 서버 주소를 바꿔도 송출은 그대로 간다. 수신 확인과 '다른 폰이 차지했는가' 도 그 송출이 끝날 때까지 주소를 준 서버에 묻는다 (`CaptureServer`).
- 계정이 틀렸을 때와 겹쳐서 거절될 때는 폰에서 일반 끊김과 구분되지 않는다. 잇달아 3번 못 붙으면 계정 · 와이파이 · 겹침을 확인하라고 알린다.
- 녹화가 꺼진 서버는 `live` 값이 없어 시작 전에 겹침을 알 수 없다. 이때도 뒤에 온 송출은 MediaMTX 가 거절한다.

확인 (2026-12-02, 에뮬레이터 API 34 + 저장소의 `mediamtx.server.yml`)

- 에뮬레이터 뒤쪽 카메라는 1280x720 까지라 앱이 송출을 막는다. 송출 경로는 해상도만 720p 로 바꾼 임시 빌드로 확인했다.
- 계정으로 SRT 송출 → 녹화 → RTSP 로 H.264 · 키프레임 1초 수신, 앱에 '서버 수신 확인됨'.
- 다른 탭 · 앱을 뒤로 · 복귀에도 연결 유지. 같은 카메라 두 번째 송출은 거절되고 먼저 온 송출은 그대로. 서로 다른 카메라 두 송출을 동시에 받음.
- 중계를 죽였다 살리면 몇 초 안에 다시 붙음. 화면 · 알림의 중지 뒤 서비스 · 알림 · 카메라 정리.
- 실제 폰(1080p 30fps, 장시간, 발열, 폰 두 대 인계)과 렌탈 서버의 MediaMTX v1.21.4 는 아직 확인하지 않았다.
