# 옛 README (2026-12-18 이전)

`README.md` 를 처음 보는 사람이 읽는 순서로 다시 쓰면서 (후속 109) 그 전의 내용을 **그대로** 옮겨 둔 것이다.
카메라 1대 단계 (2026-09 ~ 10) 의 실행법 · 공개 데이터 · 층별 상태표와, 2026-11-10 에 멈춘 '현재 상태' 가 들어 있다 — 지금 상태가 아니다.
지금 상태는 `README.md`, 스크립트별 쓰임 표는 `scripts/README.md` 로 갔다 (아래에도 그대로 있다). '8. 실험 기록' 표는 `README.md` 에 그대로 있다.

---

## 현재 상태

> **최신 결과 종합: [`docs/results-summary.md`](docs/results-summary.md)** — 지금 상태(카메라 2대, 2차 촬영 38쌍)와 1차 평가(카메라 1대, 40편), 다음 단계를 한 장에.
> **구현 설명: [`docs/architecture.md`](docs/architecture.md)** — 프로그램이 어떻게 돌아가는지 (구조·모델·판단 규칙, 카메라 2대는 §6).

**지금 (2026-11-10)**: 카메라 2대(전체 카메라 + 선반 카메라) 구조로 2차 촬영 38쌍을 평가하고 있다.
기본 설정은 관절 모델 + 발목 + 직접 그린 구역(11-09). 판정은 **31/38** (정상 11/12 · 절도 4/9 · 복합 정상 16/17, 손님 수 38/38),
사람이 적은 결제 라벨을 넣으면 30/38 — 결제가 정확해도 집은 개수를 틀리면 판정이 틀린다.

| 카메라 2대 (2차 촬영 38쌍) | 상태 | 문서 |
|---|---|---|
| 두 영상 함께 처리 · 시차 · 바닥 지도 구역 | ✅ 시차는 32쌍을 사람이 맞춤, 바닥 보정점은 추정값 | `docs/multiview-progress.md`, `docs/zones-store01.md` |
| 손님 수 · 신원 | ✅ 38/38 쌍 (가장자리 변 + 되살아난 번호 다시 판정). 비슷한 옷 2명은 약함 | `docs/multiview-progress.md` 후속 1·2 |
| 두 화면 사람 잇기 | 🔶 0.5초 조각의 55% 가 짝을 맺음. 프레임 단위 정답이 없어 정확도는 못 잼 | `docs/multiview-progress.md` 후속 6 |
| 선반 사건 (손-칸 접촉 · 선반 지도 · 칸 그림 비교) | 🔶 병 무리에서 1개 빠진 것을 놓침(T2) | `docs/multiview-progress.md` 후속 4 |
| 절도 판정 | 🔶 절도 4/9. 판정이 안 나온 쌍 8개(영상 끝) | `docs/results-summary.md` §0 |
| 결제 | 🔶 계산대 체류 = 결제. 결제 라벨 도구(`scripts/label_payments.py`)로 재평가, 실제 결제 연동은 아직 | `docs/multiview-progress.md` 후속 8 |
| 선반 센서 | ⬜ 입력 자리와 가짜 기록 시험만. 실제 센서(`experiments/arduino`) 미연결 | `docs/multiview-design.md` M-8 |
| 실시간 | 🔶 녹화본을 카메라 속도로 흘린 흉내만. 실제 카메라 미확인, 카메라당 초당 4~5장. 팀 서버에서 돌리는 실행(`scripts/live_run.py` — rtsp 입력 · 경보 · 상품 상자 · 서버 센서 · 결제 기록)은 만들었고 서버에서는 아직 안 돌림. 실행 전에 그날의 기준을 잡는 단계(`scripts/live_setup.py`)와 매장에서 하는 세팅 화면(`scripts/live_setup_serve.py` — 바닥에 놓은 4개로 cm, 구역은 그날 화면 위에서)이 있다. 세팅 화면은 관리자 앱 안에서도 열린다 (에뮬레이터에서 확인). 둘 다 실제 폰 스트림에서는 아직 안 돌림 | `docs/multiview-progress.md` 1-7 · 후속 87 · 88 · 90 · 91 · 92 |
| 확인 도구 | ✅ **분석 도구** (`python workbench/server.py`) — 갤러리 + 질문별 한 쌍 분석 + 수치 조정 + 정답 적기 + 새 영상 추가. 2차·3차 촬영을 위에서 골라 본다(3차는 바닥 지도 포함). 예전 페이지: 오판 장면 보기 · 구역 편집 (`python scripts/review_serve.py`) | [`workbench/README.md`](workbench/README.md), `docs/multiview-progress.md` 후속 4·7·10·11·12·13·40 |

아래 표는 층별 상태다 (카메라 1대 기준, 2026-10-14 까지).

| 계층 | 상태 | 문서 |
|---|---|---|
| 영상 입력 | ✅ | |
| 사람 탐지 (YOLO / YOLO-pose) | ✅ | `docs/scale-limits.md` |
| 추적 (ByteTrack / BoT-SORT + ReID) | ✅ | `docs/tracker-comparison.md` |
| 매장 단위 신원 (계층 2) | ✅ tracker 버퍼의 3.3배(10초) 공백 복원 · 천장 시점 분열을 "나중에 합치기"로 해결 | `docs/identity-registry.md` |
| 구역 (SHELF / EXIT) | ✅ | `docs/zones.md` |
| TAKE 후보 (계층 3) | 🔶 MERL test 정밀도 0.75 / 재현율 0.71 / F1 0.73 / 국소화 37% | `docs/merl-evaluation.md` |
| 손님 상태 · 결제 연결 · 출구 판정 | 🔶 경보 두 단계(WARNING → HIGH_RISK) + 판정 직전 신원 확인. 실제 CCTV 2편에서 정답 일치, 계산하고 나가는 경우는 미검증 | `docs/risk-pipeline.md` |
| 경보 전송 (관리자 앱·대시보드) | ✅ app-pos 경보 서버로 판정 + 장면 사진 전송. UCF 039 로 끝까지 확인 | `docs/risk-pipeline.md` §6-B |
| 선반 지도 (물건 수) | 🔶 선반에서 줄어든 개수를 손님 기록에 연결. 매장 영상: 병 8/8, 작은 흰 물건 4/15 (2026-10-14) | `docs/shelf-map.md`, `docs/store-test.md` |
| 집음 / 놓음 / 만짐 판정 | 🔶 손 뻗기 + 선반 변화. 매장 영상 손 뻗기 21/25 | `docs/shelf-map.md` 1-C |
| 결제 (기록 없는 매장) | ✅ 계산대 체류 = 결제, 선반으로 돌아가면 취소 (`--pay-by-dwell`) | `docs/store-test.md` 3차 |
| RETURN (되돌려놓기) | ⬜ 미착수 → 🔶 2026-10-06: 지켜보는 선반에서는 '다시 참'으로 개수에서 뺌. 그 밖은 미착수 | `docs/shelf-map.md` |

**처음 보는 사람이 읽는 순서**: `docs/results-summary.md`(지금 결과) → `docs/architecture.md`(어떻게 돌아가나) → `docs/limitations.md`(무엇이 안 되나).
왜 이런 구조가 됐는지는 `docs/진행경과-정리.md` — 9월 추적기 단계까지 자세히, 그 뒤는 맨 끝 §12 의 날짜표로 각 문서를 가리킨다.
**지금 무엇이 안 되는지는 `docs/limitations.md`** — 부딪힌 한계와 실패를 모두 모아 상태(미해결·우회·해결)로 관리한다.

---

## 설치

Python 3.11 기준. GPU(CUDA)가 없으면 CPU 휠로 설치한다.

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows
# source .venv/bin/activate         # macOS / Linux

pip install --extra-index-url https://download.pytorch.org/whl/cpu -r requirements.txt
python -m pytest tests -q          # 설치 확인
```

모델 가중치(`yolov8n.pt`, `yolov8n-pose.pt`, ReID `osnet_x0_25_msmt17.pt`)는 처음 실행할 때 자동으로 받아진다.

> 프로젝트 폴더가 OneDrive 같은 동기화 폴더 안에 있으면, 가상환경은 **폴더 밖**에 만드는 편이 낫다.
> torch 가 수천 개 파일이라 동기화가 매우 느려진다.

---

## 테스트 데이터

영상은 저장소에 포함하지 않는다. 출처마다 라이선스가 달라 재배포하지 않고, 각자 받는다.

| 파일 | 출처 | 용도 | 라이선스 |
|---|---|---|---|
| `store-aisle-detection.mp4` | [intel-iot-devkit/sample-videos](https://github.com/intel-iot-devkit/sample-videos) | 매장 통로 (주 실험, 비스듬한 각도) | 저장소 라이선스 참조 |
| `people-detection.mp4` | 위와 동일 | 사람 교차 실험 | 위와 동일 |
| `ThreePastShop2cor.mpg` | [CAVIAR](https://homepages.inf.ed.ac.uk/rbf/CAVIARDATA1/) | 쇼핑센터 실제 CCTV | CC BY-SA |
| `topdown-plaza.mp4` | [saimj7/People-Counting-in-Real-Time](https://github.com/saimj7/People-Counting-in-Real-Time) `utils/data/tests/test_1.mp4` | 거의 수직 하향 시점 | 저장소 라이선스 참조 |
| MERL Shopping (106개) | [MERL](https://www.merl.com/research/downloads/MERL_Shopping_Dataset) | **라벨 5,377건. 평가의 기준** | **비상업 연구용** |

```bash
# 매장 통로 / 교차 실험
curl -L -o data/videos/store-aisle-detection.mp4 https://github.com/intel-iot-devkit/sample-videos/raw/master/store-aisle-detection.mp4
curl -L -o data/videos/people-detection.mp4      https://github.com/intel-iot-devkit/sample-videos/raw/master/people-detection.mp4

# MERL Shopping (영상 1.76GB + 라벨 0.1MB) -> data/merl/ 에 압축 해제
curl -LO https://www.merl.com/pub/tmarks/MERL_Shopping_Dataset/Labels_MERL_Shopping_Dataset.zip
curl -LO https://www.merl.com/pub/tmarks/MERL_Shopping_Dataset/Videos_MERL_Shopping_Dataset.zip
```

`labels/store-aisle.csv` 는 store-aisle 영상에 직접 찍은 행동 라벨(TAKE 19 / BROWSE 14 / RETURN 19)이다.

---

## 1. 빠른 실행

기본값이 `botsort`(외형 ReID 포함)라 별도 인자 없이 그대로 쓰면 된다.
빠른 반복이 필요할 때만 가벼운 tracker 로 바꾼다:

```bash
python run_tracking.py --source data/videos/store-aisle-detection.mp4 --tracker bytetrack
```

| tracker | 매칭 근거 | 재등장 재식별 | 교차 시 ID 유지 | 속도 |
|---|---|---|---|---|
| `bytetrack` | 칼만 예측 + IoU | ❌ | ❌ | 8.3 FPS |
| `botsort` (boxmot 기본값) | 위 + 외형(ReID) | ❌ | ✅ | 5.9 FPS |
| **`botsort` (현재 기본값)** | 위 + 외형(ReID) | ✅ | ✅ | 5.9 FPS |

`--lost-buffer` 는 **재등장 공백보다 커야** 한다. 위 실험에서는 90 이 필요했다.

```bash
# 1) 가상환경 활성화 (위 "설치" 참조)

# 2) 테스트 영상을 data/videos/ 에 넣고
python run_tracking.py --source data/videos/sample.mp4

# 3) 빠르게 확인만 하고 싶을 때
python run_tracking.py --source data/videos/sample.mp4 --max-frames 100 --show

# 4) 계층 분리 규칙 + 파이프라인 스모크 테스트
python -m pytest tests -q
```

결과물은 `outputs/` 에 생긴다.

| 파일 | 내용 |
|---|---|
| `outputs/tracked.mp4` | bbox + track_id + 이동 궤적이 그려진 결과 영상 |
| `outputs/observations.jsonl` | 표준 `TrackObservation` 로그 (한 줄에 하나) |

결과를 track 단위로 요약하려면:

```bash
python scripts/legacy/analyze_observations.py outputs/observations.jsonl --min-frames 10
```

구간을 지정해 실험할 때 (Phase 3):

```bash
python run_tracking.py --source data/videos/store-aisle-detection.mp4   --start-frame 1200 --stride 2 --tracker-fps 30 --max-frames 200   --out-dir outputs/store-aisle
```

`--stride` 로 프레임을 건너뛸 때는 `--tracker-fps` 도 함께 맞춘다.
`lost_track_buffer` 가 **프레임 단위**라 실효 fps 가 달라지면 의미가 바뀌기 때문이다.

---

## 2. 구조 — 한 장면이 6개 층을 지난다

> **자세한 구현 설명: [`docs/architecture.md`](docs/architecture.md)** — 모델을 어떻게 쓰는지, 층별 판단 규칙과 실제 기준값, 설정·실행, 파일 지도.

```
영상 한 장면
 ├─ ① 사람 찾기·잇기   YOLO(사람) → BoT-SORT                   → TrackObservation (추적 번호)
 ├─ ② 매장 단위 신원   끊겨도·번호가 바뀌어도 같은 손님          → IdentityObservation (손님 번호)
 ├─ ③ 손 뻗기          손목이 선반 구역 안 / 손목-선반 거리 (관절) → TakeCandidate
 └─ ④ 선반 지도        YOLO(물건) → 지도 → 가림 → 떠난 뒤 비교   → ShelfVisit (사라짐·생김·변화 없음)
      ⑤ 손님 장부      ③+④ → 집음/놓음/만지기만, 물건 수, 결제(기록 또는 계산대 체류)
      ⑥ 위험 판정      출구 접근 WARNING → 나감 확정 → HIGH_RISK / REVIEW / CLEAR → RiskEvent
      출력             기록 파일 · 결과 영상 · 상황판(--show) · 관리자 앱 경보(app-pos)
```

핵심 규칙 세 가지:

1. **층 사이에는 `src/core/types.py` 의 정해진 형식만 오간다.** 그래서 한 층을 갈아 끼워도 나머지는 그대로다
   (추적기 ByteTrack → BoT-SORT 교체 때 다른 층은 손대지 않음, 일반 YOLO → 상품 모델도 ④의 탐지기만 바꾸면 됨). 형식을 바꾸면 팀에 공유한다.
2. **`src/core/` 와 판단 층 `src/risk/` 는 cv2·torch·ultralytics 를 import 하지 않는다** (`tests/test_contract.py` 가 검사).
   그래서 판단 규칙은 영상 없이 테스트하고, 저장된 기록으로 다시 돌릴 수 있다.
3. **기준값과 모델 경로는 `config.yaml` 에만 있다.** 모델은 공개 사전학습 모델 그대로 쓰고, 판단은 규칙이다.

---

## 3. 디렉터리

```
run_tracking.py            진입점 (config.yaml + 명령행 인자, 카메라 2대는 --dual-config)
config.yaml                모든 설정값 (카메라 1대 기본)
configs/store01_dual.yaml  카메라 2대 설정 — config.yaml 위에 얹는다
configs/store01_dual_judge.yaml  (있을 때만) 분석 도구의 수치 조정에서 적용한 판정 값 — 평가·실행이 함께 읽는다
configs/store01_shoot3_judge.yaml  (있을 때만) 같은 것의 3차 촬영 몫 — `dual_eval.py --shoot 3` 과 분석 도구의 3차가 읽는다 (4차는 store01_shoot4_judge.yaml)
zones/                     카메라별 구역 파일 (SHELF / CHECKOUT / EXIT / OUTSIDE), store01_dual/ 은 카메라 2대(바닥 지도·칸), store01_shoot3/ · store01_shoot4/ 는 3 · 4차 촬영
src/
  core/                    types.py(층 사이 형식) · config.py(설정 칸과 기본값) · profile.py(**최종 판정이 쓰는 규칙 값**) · protocols.py(인터페이스) · boxes.py(상자 겹침 셈)
  inputs/                  영상 읽기, 두 카메라 시차(sync.py), 실시간 입력(live_source.py), 서버에 쌓이는 센서 · 결제 기록 읽기(live_feeds.py), 영상 파일의 소리 읽기(audio_read.py — 결제 소리 · 소리로 시차 맞추기)
  detectors/               ① 사람 탐지(YOLO / YOLO-pose), 선반 물건 탐지기, 사람 아님 영역(masked.py)
  trackers/                ① BoT-SORT / ByteTrack 어댑터, 교체 지점 factory.py
  identity/                ② 매장 단위 신원, 외형 모델 어댑터
  zones/                   구역 읽기, 사람-구역 관계, 바닥 지도(floor.py)
  interaction/             ③ 손 뻗기, 자세 특징
  shelf/                   ④ 선반 지도(monitor.py), 파이프라인 연결(watcher.py), 칸 그림 비교(slot_diff.py)
  fusion/                  ⑦ 두 화면 사람 잇기(cross_view.py), 선반 사건 묶기·센서(shelf_events.py), 합친 판정(judge/ — 파일 안내는 judge/dual.py 맨 위)
  risk/                    ⑤ 손님 장부·결제(customers.py, payments.py), ⑥ 위험 판정(engine.py)
  sinks/                   기록 파일, 결과 영상, 경보 전송(alert_sink.py)
  replay/                  탐지 · 추적 · 외형 저장분(cache.py) — 영상 없이 관찰 층을 다시 계산한다 (docs/replay-cache.md)
  viz/                     사람 상자, 선반 지도, 상황판
  camera_worker.py         카메라 한 대 몫의 ①~④
  pipeline.py              전체 조립 (카메라 1대)
  multicam.py              전체 조립 (카메라 2대)
scripts/                   맨 위 = 판정 · 실시간 · 세팅 (dual_eval.py · regress.py · live_run.py · live_setup_serve.py …) — 아래 표, scripts/README.md
  diagnose/ labeling/ products/ legacy/   진단 도구 · 라벨 도구 · 상품 모델 도구 · 카메라 1대와 공개 데이터 단계의 옛 도구
baselines/                 회귀 검사의 기준 (회차 · 판정 방식별 판정 결과 — scripts/regress.py 가 견준다)
workbench/                 분석 도구 — 기록을 영상 위에 그려 질문별로 보는 웹 화면 (workbench/README.md)
training/products/         상품 탐지 학습 폴더 — 다른 컴퓨터에서 이 폴더만으로 학습한다 (training/products/README.md, 그림은 git 제외)
tests/                     층별 규칙 테스트
labels/                    정답표 (store01 1차 촬영, store01_dual 2차 촬영: 정답·시차·결제 라벨·가짜 센서, events/ 는 분석 도구로 적는 집음·짝·경보 대상,
                           store01_shoot3 3차, store01_shoot4 4차: 정답 초안 · 소리로 맞춘 시차 · 결제 로그에서 뽑은 결제 · 센서 로그를 영상별로 가른 것)
data/videos/, outputs/     입력 영상·결과물 (git 제외)
```

파일별 설명은 `docs/architecture.md` 5절.

### scripts — 쓰임별로

`scripts/` 맨 위에는 판정 · 실시간 · 세팅의 실행 파일과 그것들이 함께 쓰는 모듈만 있고, 그 밖의 도구는 용도별 하위 폴더에 있다 (`diagnose/` 진단 · `labeling/` 라벨 · `products/` 상품 모델 · `legacy/` 카메라 1대 · 공개 데이터 단계) — 2026-12-08 후속 106 에서 나눴다. 폴더별 목록과 가져다 쓰는 규칙은 [`scripts/README.md`](scripts/README.md). 아래 표는 쓰임별 분류다 (하위 폴더의 파일은 폴더 이름을 붙여 적었다).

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

---

## 4. 문서

| 문서 | 내용 |
|---|---|
| **`docs/results-summary.md`** | **결과 종합 — 팀원 공유용 한 장. 지금 상태(카메라 2대)와 1차 평가** |
| **`docs/architecture.md`** | **구현 설명 — 구조, 모델 사용, 판단 규칙과 기준값, 설정·실행, 파일 지도** |
| **`docs/진행경과-정리.md`** | 9월 추적기 단계 정리 — 왜 ByteTrack에서 BoT-SORT로 갔는지, 수치 포함. 맨 끝 §12 에 그 뒤 경과 날짜표 |
| **`docs/multiview-design.md`** | **카메라 2대 + 실시간 + 선반 센서 구조 설계 (M-1~M-12, 단계별 계획)** |
| `docs/multiview-papers.md` | 위 설계의 근거 논문 6편(P1~P6) |
| **`docs/multiview-progress.md`** | **카메라 2대 1단계 진행 기록 — 2차 촬영 38쌍 결과, 후속 1~13. 맨 위에 지금 상태** |
| **`docs/limitations.md`** | **한계 총정리 — 부딪힌 한계·실패와 현재 상태. 해결돼도 지우지 않는다** |
| **`docs/store-test.md`** | **직접 찍은 무인매장 영상 첫 시험 — 정상 2편으로 설정, 절도 2편으로 시험** |
| **`docs/validation-set.md`** | **검증 영상 세트 — 기능별 고르는 기준, 가진 영상 149편 분류, 촬영할 선반 장면** |
| `docs/phase3-failure-notes.md` | tracker 실패 실험 원본 기록 |
| `docs/tracker-comparison.md` | ByteTrack vs BoT-SORT 9회 실험 비교 |
| `docs/phase5-take-return-survey.md` | TAKE/RETURN 후보 사전조사 |
| **`docs/scale-limits.md`** | **사람이 몇 px 이하면 무너지는가 → 카메라 설치 기준, 화각별 검증** |
| **`docs/identity-registry.md`** | **계층 2 — 매장 단위 신원. tracker 가 끊겨도 person_id 유지** |
| **`docs/zones.md`** | **구역 인프라 — SHELF/EXIT 정의와 판정 방식** |
| **`docs/zones-store01.md`** | **카메라 2대 구역 — 구역마다 코드에서 하는 일, 구역 편집 페이지(`scripts/zone_editor.html`)** |
| **`docs/take-candidates.md`** | **계층 3 — 선반 앞 멈춤으로 TAKE 후보 판정, 그 한계** (그 근거는 2026-11-21 코드에서 지움 — 측정 기록) |
| **`docs/labeling.md`** | **행동 라벨링 — 무엇을 왜 어떻게 찍는가** |
| **`docs/pose-signals.md`** | **Pose 신호 — 손 높이는 되고 팔 뻗음·손 위치는 안 된다** |
| **`docs/merl-evaluation.md`** | **MERL 공개 데이터로 train/test 분리 평가. 특징이 화각에 종속적임을 확인** |
| `docs/retailaction-eval.md` | RetailAction 으로 자세만의 집기 판정 확인 — 선반 구역 없이는 약함 |
| `docs/shelf-map.md` | 선반 지도 — 어느 자리의 물건이 사라졌고 그때 누가 있었나 (1단계) |
| **`docs/risk-pipeline.md`** | **손님 상태 · 결제 연결 · 출구 판정 — 입장부터 경보까지** |
| **`docs/filming-guide.md`** | **실제 무인매장 촬영 설계 — 답사·카메라 2대·시험 선반·손님 카드·정답표** |

## 5. Phase 진행 체크리스트

문서 §6 의 "권장 구현 순서와 확인 항목"을 그대로 옮긴 것이다.

> 9월 초기 단계(영상 입출력 ~ 추적기 교체)의 기록이다. 그 뒤 단계는 여기에 더하지 않았다 —
> 손 뻗기·선반 지도·판정은 위 '현재 상태' 표, 카메라 2대 1단계(1-0~1-7)와 2단계 계획은 `docs/multiview-design.md` §6 을 본다.

- [x] **Phase 0. 영상 I/O** — 원본 영상이 끝까지 처리되고 출력 영상이 생성됨
- [x] **Phase 1. YOLO** — `store-aisle-detection.mp4` 에서 person bbox 확인 (conf 0.8~0.9)
- [x] **Phase 2. ByteTrack** — 약 6.6초 동안 track 1·2 가 동일 ID 유지
- [~] **Phase 3. 실패 실험** — 두 가지 실패를 분리해 확인 (`docs/phase3-failure-notes.md`)
      - **분열**(재등장 시 ID 가 쪼개짐): ByteTrack ❌ → BoT-SORT+ReID 로 해결 ✅
      - **뒤바뀜**(교차 시 ID 가 남에게 옮겨감): ByteTrack ❌ → BoT-SORT 기본값으로 해결 ✅
      - 남은 것: 빠른 이동, **혼잡·유사 복장에서의 오병합(가장 중요)**
- [x] **Phase 4. 인터페이스 고정** — tracker 를 ByteTrack ↔ BoT-SORT 로 바꿔도
      `pipeline.py` / `TrackObservation` / 분석 스크립트가 전혀 바뀌지 않음을 실제 교체로 증명
- [~] **Phase 5. 다음 방법 탐색** — 후보를 실제 영상에서 측정해 비교 (`docs/phase5-take-return-survey.md`)
      - 상품 탐지 ✅ / 손목 keypoint ✅ (이 화각 기준) / **상품 개별 추적 ❌ (동일 상품 간 ID 건너뜀)**
      - 결론: **Zone/거리 규칙을 baseline 으로 채택**, Pose 는 2순위

Phase 3 의 기록 양식은 `docs/phase3-failure-notes.md` 에 만들어 두었다. 실험하면서 표를 채우면 된다.

---

## 6. 환경 메모

- GPU: **Intel Arc 140V** → CUDA 사용 불가. torch **CPU 휠**로 설치했고 `config.yaml` 의 `device: cpu`.
- 느리면: `stride: 2~3` 으로 프레임을 건너뛰거나, `imgsz: 480` 으로 낮추거나, 나중에 YOLO 를 **OpenVINO** 로 export 해 Intel GPU 가속을 검토한다.
- 가상환경은 동기화 폴더(OneDrive 등) 밖에 두는 편이 낫다. torch 를 동기화하면 매우 느려진다.
- 설치 확인된 버전: torch 2.14.0+cpu · ultralytics 8.3.40 · supervision 0.25.1 · opencv 4.10.0
- 측정: 720x404 실영상 / yolov8n / imgsz 640 / CPU → bytetrack 8.3 FPS, botsort(ReID) 5.9 FPS.
- 기본 tracker 는 `botsort` 다. 개발 중 빠른 반복이 필요하면 `--tracker bytetrack`.
- **설치 기준**: 모델 입력 텐서 속 사람 키가 **90px 이상**이어야 정상, 65px 미만이면 조치 필요.
  `텐서 픽셀 = 화면 속 사람 키 × imgsz ÷ 프레임 긴 변`. 자세한 근거는 `docs/scale-limits.md`.
- **`imgsz` 는 프레임의 긴 변까지만 올릴 가치가 있다.** 그 이상은 보간일 뿐이고
  실측에서 끊김이 2배 늘었다(384x288 영상, 22 → 52회).

---

## 7. 지금 구현하지 않은 것 (의도적)

상품별 tracking / TAKE·RETURN 판정 / POS 매칭 / HIGH_RISK 판정 / YOLO 재학습.
여러 문제를 동시에 섞으면 **어느 단계에서 실패했는지 판단할 수 없기 때문**이다. (문서 §5)

> 2026-10-06 갱신: 그 뒤 단계별로 검증하며 **TAKE 판정(후보)·POS 매칭·HIGH_RISK 판정**을 구현했고, 되돌려놓기는 선반 지도로 일부 다룬다.
> **상품별 tracking 과 YOLO 재학습은 여전히 하지 않았다** (상품 개별 추적은 측정 결과 실패 — `docs/limitations.md` '시도했지만 접은 방법').

---
