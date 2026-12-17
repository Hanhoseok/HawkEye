# scripts — 무엇이 어디 있나

명령은 모두 `experiments/tracking` 폴더에서 실행한다 (예: `python scripts/regress.py check`).

맨 위에는 **판정 · 실시간 · 세팅의 실행 파일과 그것들이 함께 쓰는 모듈**만 둔다.
그 밖의 도구는 용도별 하위 폴더에 있다 (2026-12-08, 후속 106 에서 나눔).

## 설정은 어디에 있나

| 무엇 | 어디 |
|---|---|
| 설정 칸과 기본값 (한 카메라 흐름 · 옛 실험의 값) | `src/core/config.py` · `config.yaml` |
| **최종 판정이 쓰는 규칙 값** | `src/core/profile.py` |
| 회차마다 다른 경로 · 그 카메라 자리에 맞춘 값 | `scripts/shoots.py` |
| 분석 도구의 수치 조정에서 적용한 값 | `configs/store01_shoot<N>_judge.yaml` (있을 때만) |
| 이번 실행만 바꾸는 값 | `--set 절.키=값` |

뒤의 것이 앞의 것을 덮는다. `dual_eval.py` 에는 설정 값이 없다 — 위의 것을 차례로 얹기만 한다 (`dual_config`, 후속 107).

## 맨 위 — 판정 · 실시간 · 세팅

| 묶음 | 파일 | 하는 일 |
|---|---|---|
| 판정 | `dual_eval.py` | 카메라 2대 녹화본을 돌려 기록 · 저장된 기록으로 판정 · 채점 |
| | `regress.py` | 회귀 검사 — 모든 회차 · 모든 판정 방식을 돌려 `baselines/` 와 견준다 |
| | `shoots.py` | 회차별 경로 · 기준 기록 · 그 자리에 맞춘 값 (2 ~ 5차) |
| | `clip_inputs.py` | 영상(짝)마다 준비하는 판정 입력 (3차부터): 구역을 그 영상의 카메라 자리로 옮기기 · 실제 장면 시각 · 센서 로그 읽기 |
| | `lane_zones.py` | 카메라 맞추기 표 읽기 · 레인 구역을 영상에 겹쳐 보는 확인 그림 |
| | `sync_pair.py` · `sync_floor.py` | 두 카메라 시차 맞추기 (사람이 확정 · 발 자리로 자동 추정) |
| | `calibrate_floor.py` | 바닥 지도 행렬 만들기 |
| 실시간 | `live_run.py` | 실시간 카메라 2대 판정 — 팀 서버가 이 경로로 부른다 |
| | `live_sim.py` | 녹화본을 카메라 속도로 흘려 실시간 길을 시험 |
| | `live_align.py` | 시작할 때 카메라 자리 맞추기 |
| 세팅 | `live_setup.py` · `live_setup_serve.py` · `live_setup.html` | 매장 세팅 화면과 그 서버 — 관리자 앱이 이 화면을 연다 |
| 함께 쓰는 모듈 | `label_payments.py` | 결제 라벨 도구 (판정이 결제 라벨 읽기를 가져다 쓴다) |
| | `split_sensor_events.py` · `fake_sensor.py` | 센서 로그를 영상별로 나누기 · 가짜 센서 기록 |
| | `product_frames.py` | 상품 탐지 학습용 장면 뽑기 |
| | `review_export.py` · `review_serve.py` · `review_viewer.html` · `review_cases.js` | 오판 장면 보기 페이지 (분석 도구가 데이터를 가져다 쓴다) |
| | `zone_editor.py` · `zone_editor.html` | 구역 편집 페이지 |

## 하위 폴더

| 폴더 | 무엇 | 파일 |
|---|---|---|
| `diagnose/` | 판정 · 기록을 재 보는 진단 도구 | `link_diagnose` (두 화면 짝) · `identity_hold` (신원 설정 켜고 끄기) · `confusion_count` (한 카메라만 헷갈린 순간) · `count_source_check` (개수를 가져올 카메라) · `floor_check` (바닥 좌표 검증) · `eval_lanes3` (레인 그림 비교) · `eval_takes` (집기 후보 채점) · `log_balance` (센서 − 결제 검산) · `truth_check` (정답표 확인) |
| `labeling/` | 정답 · 결제 라벨 만들기 | `label_takes` (선반 행동 정답) · `beep_payments` (삑 소리로 결제 초안) · `pos_payments` (결제 로그를 영상별로) |
| `products/` | 상품 탐지 모델의 데이터 · 기록 | `product_coco` · `product_model_check` · `product_overview_items` · `product_shelf_cache` · `product_shelf_report` |
| `legacy/` | 카메라 1대 · 공개 데이터(MERL · RetailAction) 단계의 도구. 지금 판정 길에서는 안 쓴다 | 옛 결과 문서(`docs/merl-evaluation.md` · `docs/retailaction-eval.md` · `docs/store-test.md` 등)가 가리켜서 남겨 둔다 |

## 쓰임별로 자세히

2026-12-18 까지 `README.md` 에 있던 표다 (그대로 옮김). 하위 폴더의 파일은 폴더 이름을 붙여 적었다.

| 쓰임 | 파일 | 한 줄 |
|---|---|---|
| **카메라 2대 평가** | `dual_eval.py` | 2차 촬영 38쌍 · `--shoot 3` 3차 39쌍 · `--shoot 4` 4차 42쌍: `run`(기록) · `replay`(저장분으로 다시) · `sync`(시차) · `calibrate`(띠 축) · `judge`(판정만 다시). `judge --sensor --sensor-lanes L1,L2 --payments` = 센서 로그 + 결제 기록으로 판정 (최종 흐름 — 센서 로그는 4차에만 있어 `--sensor` 는 `--shoot 4` 에서만) |
| | `regress.py` | 고친 뒤 점수가 떨어졌는지 — 2 · 3 · 4차를 방식별(영상만 · 센서 · 결제 · 센서 + 결제)로 다시 판정해 기준과 견줌 (`check` · `update`) |
| | `sync_pair.py` · `calibrate_floor.py` | 두 화면을 보며 시차 확정 · 바닥 보정점으로 바닥 지도 만들기 |
| | `label_payments.py` | 두 화면을 보며 결제 시각·개수·시차를 적는 도구 (`labels/store01_dual/payments.csv`) |
| | `fake_sensor.py` · `live_sim.py` | 가짜 선반 센서 기록 만들기 · 녹화본을 카메라 속도로 흘리는 실시간 흉내 |
| | `live_run.py` | 실시간 카메라 2대로 판정 돌리기 (팀 서버용) — `--camera angle1=rtsp://… --camera angle0=rtsp://…`, 경보 `--alert-server`, 서버 기록 `--sensor-dir` · `--payment-dir` (후속 87). 시작할 때 첫 장면으로 카메라 자리를 맞춘다 (`live_align.py`, 후속 88). `--setup latest` 로 그날 잡은 기준을 쓴다 (후속 90). `--ai-stream` 을 주면 사람 상자 · 번호 · 경보 단계를 그린 화면을 `cam1_ai` · `cam2_ai` 로 보내 관리자 앱 라이브의 'AI 탐지 화면'에 나온다 (`src/sinks/ai_view.py`). 경보에는 그 손님이 가진 물품의 종류별 개수(`kinds`)가 실리고, 끝날 때 못 보낸 경보는 `alerts_unsent.jsonl` 에 남는다 |
| | `live_setup.py` | 실시간 실행 전에 그날의 기준 잡기 — 두 스트림에서 기준 화면 · 바닥 표시를 받아 그날 자리의 구역과 확인 그림을 남긴다 (`outputs/live_setup/<이름>/`, 후속 90) |
| | `live_setup_serve.py` · `live_setup.html` | 매장에서 하는 세팅 화면 (폰 · 노트북 브라우저) — 빈 바닥 찍기 → 바닥에 물건 4개 놓고 두 화면에서 짚기 · 가로 세로 cm → 그날 화면 위에서 바닥 구역 · 선반 · 레인 맞추기 → 저장(세팅 끝) → 탐지 시작. cm 는 놓은 4개가 정하고 구역은 그날 화면 위에 둔다 (후속 91). 관리자 앱의 설정 탭 '매장 세팅'에서도 열린다 (후속 92) |
| **확인 페이지** | `review_serve.py` | 오판 장면 보기·구역 편집 페이지를 여는 로컬 서버 (내 컴퓨터에서만 열림) |
| | `review_export.py` · `review_viewer.html` · `review_cases.js` | 오판 장면 보기 — 기록을 다시 판정하며 상자·신원·관절·짝·판정을 원본 영상 위에 그림 |
| | `zone_editor.py` · `zone_editor.html` | 구역 편집 — 영상 위에서 구역을 고치고 초안으로 38쌍 판정을 돌려 비교한 뒤 적용 |
| | `legacy/review_swapcheck.py` | 두 손님이 겹친 전후로 신원이 뒤바뀌었는지 몸통 색으로 점검 |
| | `diagnose/link_diagnose.py` | 두 화면 짝이 왜 끊기나 — 조각마다 이유(`why`) · 위치값 견주기(`fit`) · 해결 후보 견주기(`try`). `--shoot 3` 은 바닥 위 거리 방식: 허용 거리의 근거(`fit`) · 띠/바닥 견주기(`try`) · 두 명 장면에서 맺은 짝이 맞는 사람인가(`check`). `gate` = 매장 안 바닥을 밟은 신원만 짝 후보로 삼기를 끔/켬으로 견줌(2·3차), `keep` = 같은 표로 직전 짝 가산점 규칙. 기록만 다시 돌리고 아무것도 고치지 않음 |
| | `diagnose/floor_check.py` | 3차: 두 카메라의 바닥 지도가 같은 좌표인가 — 타일 줄눈 어긋남(`tiles`) · 같은 사람의 두 카메라 발목 거리(`feet`) |
| | `diagnose/identity_hold.py` | 신원 보류(포개진 상자) · 관절로 가르기 · 한 신원 한 상자를 저장분으로 켜고 끄며 견줌 — 기준 후보 한꺼번에(`grid` · `posegrid`) · 한 조합(`try`) · 한 짝의 신원 흐름(`who`) · 두 화면 짝(`links`) · 보류된 상자가 그 뒤 무엇이 됐나(`held`) · 포개진 두 상자의 관절 거리(`gaps`). 저장분(`dual_eval.py run --record-cache`) 필요 |
| **3 · 4차 촬영 준비** | `shoots.py` | 촬영 회차별 경로 · 값 한 곳 (영상 · 구역 · 라벨 폴더 · 기준 기록, 바닥 표시, 센서 레인의 상품 종류, 개수를 어느 카메라에서 셀지 · 선반 지도 묶기 값 — 카메라 자리에 맞춘 값). 판정 규칙 값은 `src/core/profile.py` |
| | `sync_floor.py` · `lane_zones.py` · `clip_inputs.py` | 영상마다 카메라 움직임 맞추기 · 바닥 지도 · 소리로 두 카메라 시차(4차) · 구역을 영상별로 옮기기 (`--shoot 4`) |
| | `labeling/pos_payments.py` | 4차: 결제 로그(`payment-log.csv`)와 센서 로그를 영상별로 갈라 `labels/store01_shoot4/` 에 — 결제 시각은 영상의 결제 소리로 맞춤 |
| | `diagnose/log_balance.py` | 센서 로그와 결제 로그만으로 영상마다 '꺼낸 것 - 결제한 것' — 카메라 없이 보는 정답 검산 (정답표와 어긋나는 영상을 알림) |
| | `diagnose/count_source_check.py` | 선반 방문의 개수를 어느 카메라에서 가져올지 — 정상(N) 영상에서 선반 지도와 전체 카메라 개수를 정답과 견줌 (카메라를 옮기면 다시) |
| **1차 매장 영상 (카메라 1대)** | `legacy/store_eval.py` | 1차 촬영 40편 일괄 평가: `run` · `judge` |
| | `legacy/transfer_zones.py` · `legacy/screen_videos.py` | 카메라가 조금 움직였을 때 구역 옮기기 · 검증 영상 고르기(사람·물건이 얼마나 보이나) |
| **기록으로 다시 돌리기 (영상 없이)** | `legacy/replay_identity.py` · `legacy/replay_risk.py` | 저장된 추적 기록으로 신원만 · 신원 기록으로 판정만 다시 |
| | `legacy/identity_calibration.py` · `legacy/remap_identities.py` | 신원 판정 방식 비교 · 두 실행 사이 손님 번호 대응표 |
| **공개 데이터 평가** | `legacy/merl_to_labels.py` · `legacy/merl_batch.py` · `legacy/merl_eval.py` · `legacy/merl_feature_check.py` | MERL: 라벨 변환 · 묶어 돌리기 · train/test 평가 · 자세 특징 판별력 |
| | `legacy/retailaction_eval.py` · `legacy/retailaction_hands.py` · `diagnose/eval_takes.py` | RetailAction: 자세만으로 집기 · 손 사진으로 집음/놓음 · 손 뻗기 후보를 라벨과 대조 |
| **라벨·구역 준비** | `legacy/label_actions.py` · `legacy/export_frame.py` · `legacy/zone_report.py` | 행동 구간 라벨링 · 격자 입힌 장면 저장 · 신원별 구역 체류 집계 |
| **상품 탐지 데이터 (3차)** | `product_frames.py` | 학습용 장면 고르기(`plan`) · 그림으로 뽑기(`extract`, `--batch 2` 는 상품을 들고 옮기는 구간 — Roboflow 에 올릴 것) · 모아보기(`sheet`) · 찍은 라벨을 YOLO 학습용으로 내보내기(`export`) — 표 · 라벨은 `labels/products_shoot3/`, 그림은 `outputs/` 에만. 라벨은 분석 도구의 '상품 라벨' 화면에서 찍는다 |
| | `products/product_shelf_cache.py` | 3차 평가 저장분에서 선반 물건 탐지만 상품 모델로 바꾼 저장분 만들기 — 선반 지도에 상품 모델을 끼워 보는 길 (그 뒤 `dual_eval.py replay`) |
| | `products/product_overview_items.py` | 전체 카메라(angle1) 영상에서도 상품을 찾아 기록에 남기기 — 분석 도구가 전체 카메라 화면에 상품 상자를 그린다 (기본 판정에는 안 씀 — `fusion.overview_count` 를 켜면 선반 방문의 개수에 쓴다). `--report` 로 사람 정답과 견줘 세고, `--count` 로 전체 카메라의 종류별 개수(처음 - 끝)를 꺼냄 정답 · 선반 지도와 견준다. `--visits` 로 선반 방문마다 개수 변화를 세어 정답과 견준다 (판정의 `fusion.overview_count` 와 같은 세기 — `src/fusion/overview_count.py`) |
| | `products/product_shelf_report.py` | 선반 지도가 센 것을 사람 정답(`takes.csv`)과 견주기 — 개수 · 종류 · 주인, `--judge` 로 판정 점수도 기준과 견줌 |
| | `products/product_model_check.py` | 받은 상품 탐지 모델을 이 컴퓨터에서 확인 — '움직인 상품'(주로 손에 든 것)을 몇 개 찾는지 · CPU 에서 한 장에 몇 초인지 · 놓친 것 / 찾은 것 모아보기 → `outputs/` |
| | `products/product_coco.py` | Roboflow 로 찍은 데이터셋(COCO, `source/labeling_object/`)을 YOLO 학습용으로 바꾸기 — 영상 단위로 다시 나누고 · 종류 번호를 맞추고 · 카메라를 갈라 이름에 넣는다 → `outputs/products_rf/`. `--publish` 는 그 가운데 라벨 · 목록만(그림 빼고) 학습 폴더 `training/products/dataset/` 으로 낸다 |
| **추적 분석 (초기 단계)** | `legacy/analyze_observations.py` · `legacy/detect_id_jumps.py` · `legacy/find_crossings.py` | 추적 번호 단위 요약 · 번호가 남에게 옮겨 간 지점 · 두 사람이 겹친 구간 |
| **시연·시험용** | `legacy/shelf_demo.py` · `legacy/make_sample_video.py` | 선반 지도 1단계 시연 · 영상 입출력만 확인하는 합성 영상 |
| **그 밖 (표에 없던 것)** | `labeling/label_takes.py` · `labeling/beep_payments.py` | 선반 행동 정답 라벨링 도구 (3 · 4차) · 삑 소리로 만든 3차 결제 초안 |
| | `diagnose/confusion_count.py` · `diagnose/eval_lanes3.py` · `diagnose/truth_check.py` | 한 카메라만 사람을 헷갈린 순간 세기 · 레인 그림 비교를 정답과 대조 · 정답표를 영상으로 확인하는 표 |
| | `legacy/migrate_takes_axis.py` | 3차 정답 시각을 angle1 → angle0 로 옮긴 일회성 도구 |

## 규칙

- 하위 폴더의 모듈을 가져다 쓸 때는 꾸러미 꼴로 쓴다: `from scripts.diagnose import link_diagnose`.
- 맨 위의 모듈은 지금처럼 이름만으로 쓴다: `import dual_eval` (`scripts/` 를 `sys.path` 에 넣은 뒤).
  같은 모듈을 두 이름으로 가져오면 전역 값(회차 설정)이 둘로 갈리므로 섞어 쓰지 않는다 — 테스트도 같다.
- 회차 번호를 코드에서 견주지 않는다 (`SHOOT >= 3`). 방식을 묻는다: `shoots.per_clip(n)`. 회차마다 다른 값은 `shoots.py` 에 칸을 만든다.
- 새 도구는 하위 폴더에 넣는다. 맨 위에는 판정 · 실시간 · 세팅이 직접 쓰는 것만 둔다.
