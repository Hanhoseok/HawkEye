# HawkEye — 무인매장 절도 위험 탐지

2026 2학기 캡스톤

> **위치:** 이 README는 저장소의 `experiments/tracking/` 폴더 문서다 (담당: 왕규원).
> 아래의 설치·실행 명령은 모두 **이 폴더에서** 실행한다 → `cd experiments/tracking`

> CCTV 영상에서 고객을 **매장 입장부터 퇴장까지** 추적하고, 선반에서 상품을 집는 행동을 탐지해
> **미결제 상태로 출구에 접근하는 상황**을 위험으로 표시하는 시스템.
> 사람을 "절도범"으로 확정하는 것이 아니라 위험 상황을 표시하는 것이 목적이다.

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
  fusion/                  ⑦ 두 화면 사람 잇기(cross_view.py), 선반 사건 묶기·센서(shelf_events.py), 합친 판정(judge.py)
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
| | `diagnose/link_diagnose.py` | 두 화면 짝이 왜 끊기나 — 조각마다 이유(`why`) · 위치값 견주기(`fit`) · 해결 후보 견주기(`try`). `--shoot 3` 은 바닥 위 거리 방식: 허용 거리의 근거(`fit`) · 띠/바닥 견주기(`try`) · 두 명 장면에서 맺은 짝이 맞는 사람인가(`check`). `gate` = 매장 안 바닥을 밟은 신원만 짝 후보로 삼기를 끔/켬으로 견줌(2·3차), `keep` · `hidden` = 같은 표로 직전 짝 가산점 · 가린 발목 규칙. 기록만 다시 돌리고 아무것도 고치지 않음 |
| | `diagnose/floor_check.py` | 3차: 두 카메라의 바닥 지도가 같은 좌표인가 — 타일 줄눈 어긋남(`tiles`) · 같은 사람의 두 카메라 발목 거리(`feet`) |
| | `diagnose/identity_hold.py` | 신원 보류(포개진 상자 · 낮은 탐지 점수) · 관절로 가르기 · 건너뛴 번호 다시 판정 · 한 신원 한 상자를 저장분으로 켜고 끄며 견줌 — 기준 후보 한꺼번에(`grid` · `posegrid`) · 한 조합(`try`) · 한 짝의 신원 흐름(`who`) · 두 화면 짝(`links`) · 보류된 상자가 그 뒤 무엇이 됐나(`held`) · 포개진 두 상자의 관절 거리(`gaps`). 저장분(`dual_eval.py run --record-cache`) 필요 |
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

## 8. 실험 기록

무엇을 바꿨고 결과가 어땠는지. 자세한 수치와 근거는 오른쪽 문서에 있다.

| 날짜 | 무엇을 | 결과 | 문서 |
|---|---|---|---|
| 2026-09 | 집기(TAKE) 판정을 MERL 공개 데이터로 평가 (train 1~20번 / test 27~41번 분리) | 정밀도 0.75 / 재현율 0.62 / F1 0.68. 카메라 각도마다 쓸 수 있는 단서가 정반대임을 확인 | `docs/merl-evaluation.md` |
| 2026-09-29 | 천장 시점 신원 쪼개짐 → "나중에 합치기" + 화면 가장자리 규칙 | 재현율 0.62 → **0.71**, F1 0.68 → **0.73**. 여러 사람 영상 4편에서 오병합 없음 | `docs/identity-registry.md` §3-D |
| 2026-09-29 | 손님 장부 · 결제 연결 · 출구 판정 추가 (입장~경보 처음 연결) | store-aisle 에서 결제 조건별 HIGH_RISK / REVIEW / CLEAR 가 의도대로. TAKE 후보 수 ≠ 물건 수라 REVIEW 단계 추가 | `docs/risk-pipeline.md` |
| 2026-09-29 | UCF-Crime 실제 절도 CCTV 3편 (031, 039, 047) | 031: 문이 안 보여 출구 판정 검증 불가. 039: BoT-SORT 는 정답 일치, ByteTrack 은 번호 뒤바뀜으로 오경보. 047(혼잡): 아무도 안 나갔는데 HIGH_RISK 2건 | `docs/risk-pipeline.md` §6 |
| 2026-09-29 | 경보 두 단계 + 판정 직전 신원 확인 + 문 밖(OUTSIDE) 구역 | 039 정답 유지(도둑만 WARNING → HIGH_RISK), 047 오경보 2 → **0** (한 건은 기준에 아슬아슬). 두 영상은 규칙을 만드는 데 쓰여 독립 검증 아님 | `docs/risk-pipeline.md` §5-A·B |

| 2026-10-01 | RetailAction(실제 편의점 10곳, 천장)으로 "선반 구역 없이 자세만으로" 집기 찾기 | 집는 순간 짚기 45% (아무 순간 36%), 행동 80% 잡을 때 아무것도 안 한 손님 40% 헛잡음. **자세만으로는 선반 구역을 대신 못 함** | `docs/retailaction-eval.md` |
| 2026-10-01 | 선반 지도 1단계: 선반 물건 배치를 기억했다가 사람이 다녀간 뒤 어느 자리가 비었는지 찾아 그 사람에게 붙임 (일반 YOLO) | 스톡 영상 2편에서 사라진 물건 자리 모두 정답. 1편은 손님까지 정답, 1편은 팔만 보여 주인 미정 | `docs/shelf-map.md` |
| 2026-10-06 | 위험 판정을 app-pos 경보 서버·대시보드로 전송 (장면 사진 포함) | UCF-Crime 039 전체 파이프라인: 판정 6건 전송, 도둑만 HIGH_RISK 사건·나머지 통과로 대시보드에 표시 | `docs/risk-pipeline.md` §6-B |
| 2026-10-06 | 선반 확인 개수를 손님 기록에 연결 — '몇 번 집었나' 대신 '몇 개 가져갔나' | Pexels 2편 전체 파이프라인: 가져간 병을 손님 1 에게 1개로 붙임, 들었다 놓은 통은 안 셈. CPU 13.8 → 4.8 FPS | `docs/shelf-map.md` 손님 기록 연결 |
| 2026-10-06 | 한계 총정리 문서 — 문서 13개의 한계·실패 기록을 모아 상태로 관리 (해결돼도 지우지 않음) | 항목 69개, 시도했지만 접은 방법 10개 | `docs/limitations.md` |
| 2026-10-06 | 검증 영상 선정 — 사람 추적 / 집기 / 선반 물건 개수별 기준을 정하고 가진 영상 149편을 자동 거름망 + 눈으로 분류 | 개수 세기 검증 가능한 영상은 Pexels 같은 촬영본 3편뿐(새로 추가한 10566653 도 정답 일치). 실제 CCTV(UCF·MERL)는 일반 YOLO 로 상품을 하나씩 못 잡음 → 촬영 장면 10개 제안 | `docs/validation-set.md` |
| 2026-10-07 | 집음 / 놓음 / 만짐 행동 판정 — 손 뻗기 + 선반 변화를 합쳐 손님 행동을 기록 (`actions.jsonl`) | Pexels 3편 모두 '집음 1개' 정답 일치. 놓음·만지기만은 영상이 없어 테스트로만 확인, 방문 안의 들었다 놓기는 안 보임 | `docs/shelf-map.md` 1-C |
| 2026-10-07 | 손에 물건이 있나(손 부분 사진, DINOv2-small)로 집음/놓음 가르기 — RetailAction test | 손 자리 특징 AUC 0.71 (관절만 0.60). 놓음 절반 잡을 때 집음 29% 오판으로 아직 못 씀. 학습 데이터가 늘수록 계속 오름 → train 필요 | `docs/retailaction-eval.md` 2차 |
| 2026-10-07 | 실시간 상황판(`--show`/`--panel`) + UCF 039 재검증, 촬영 설계 개편 | 039: 도둑만 WARNING(75.2초) → HIGH_RISK(80.5초), 4명 CLEAR — 이전과 같음. 촬영 설계: 세트·카메라·진열 조건 + 장면 24개(★★★ 7개) + 정답표 3장 | `docs/filming-guide.md` |
| 2026-10-07 | 촬영 설계를 실제 무인매장 촬영으로 개편 | 카메라 2대(매장 CCTV 그대로 + 우리 카메라), 시험 선반 한 칸, 손님 카드 16장(★★★ 7장), 매장 결제 기록·CCTV 녹화 받기 | `docs/filming-guide.md` |
| 2026-10-14 | 선반 물건 탐지를 필요할 때만 + 선반 지도 화면 표시 | Pexels 3편 판정 같음, 4.8 → 10~11 FPS (탐지 58~81% 건너뜀). 화면에 확정 물건·가림·사라진 자리(TAKEN) 표시 | `docs/shelf-map.md` 속도 개선 |
| 2026-10-14 | 직접 찍은 무인매장 영상 첫 시험 (정상 N01·N01-1 로 설정, 절도 T01·T02 는 설정 그대로 시험) | 정상 2편 CLEAR(결제 연결), T01 HIGH_RISK ✅, **T02 놓침**(선반 유령 '놓음'이 집기를 지움). 영상 끝 규칙·구역 옮기기 도구 추가 | `docs/store-test.md` |
| 2026-10-14 | 같은 매장 40편 평가 — 정상 13편으로 보정·고정, 절도 10·복합 정상 17편 시험 (`scripts/legacy/store_eval.py`) | **절도 4/10, 복합 정상 4/17 (거짓 경보 13)**. 원인: 선반 '그대로'가 진짜 집기를 지움(6), 구경도 머묾으로 경보(11). 선반 없이 손 뻗기만이면 절도 9/10 이지만 거짓 경보는 그대로 | `docs/store-test.md` 2차 |
| 2026-10-14 | 기능별 평가 (C 는 추적용, 결제 = 계산대 체류·선반으로 돌아가면 취소) | 추적: N·T 23/23, C 깨끗 9/17(뒤바뀜 5·쪼개짐 3, 재입장 2/4). 손 뻗기 21/25. 선반 사라짐: 병 8/8·흰 상자 4/10·흰 카드 0/5. 절도 4/10 (선반이 못 보는 물건이면 손 뻗기를 지움) | `docs/store-test.md` 3차 |
| 2026-11-03 | 카메라 2대 구조 설계(논문 6편 근거)와 1단계 구현 — 카메라 작업자, 바닥 지도 구역, 두 화면 사람 잇기, 칸 그림 비교, 선반 사건 묶기, 가짜 센서, 실시간 입력. 2차 촬영 38쌍 평가 (`scripts/dual_eval.py`) | 정상 11/12 · 절도 6/9 · 복합 정상 15/17, 손님 수 12/38. '매장 안 바닥 1초 = 손님'으로 손님 수 36/38, 절도는 5/9 (T2 는 우연히 맞았던 것) | `docs/multiview-design.md`, `docs/multiview-progress.md` |
| 2026-11-04 | 재입장·신원 조각 조사 — 카메라별 가장자리 변 + 되살아난 번호 다시 판정. 전체 카메라 관절·팔 뻗기 시험 | 손님 수 36 → **38/38**, 판정 그대로 → 기본 채택. 팔 뻗기는 복합 정상 거짓 경보 4개라 기본 꺼짐 | `docs/multiview-progress.md` 후속 2·3 |
| 2026-11-05 | 오판 장면 보기 페이지 — 기록을 원본 영상 위에 그려 틀린 장면 확인. 겹침 뒤바뀜·가짜 사람 점검, 임시 신원 시험 | T2 는 가림이 아니라 병 무리 중 1개 변화가 기준(8%)에 0.7%p 모자람. 겹친 62곳 모두 번호 그대로. T9 는 맞혔지만 이유가 틀림. 임시 신원은 C11 좋아지고 C14 나빠져 기본 끔 | `docs/multiview-progress.md` 후속 4·5 |
| 2026-11-07 | 두 화면 짝: 선반 앞 후보가 한 명이면 외형 0.85 이상으로 잇기 | 짝 47 → 55%, 판정 그대로, C14·N5 방문 주인 고쳐짐 | `docs/multiview-progress.md` 후속 6 |
| 2026-11-08 ~ 09 | 구역 편집 페이지, 발목 발 점, 관절 모델로 38쌍 다시 돌리기 | 구역을 실제 자리에 맞추면 상자 발 점으로는 27/38, 발목과 함께 31/38. **카메라 2대 기본을 관절 모델 + 발목 + 직접 그린 구역으로 바꿈** — 31/38 (절도 4/9, T8 은 결제 연동 때) | `docs/multiview-progress.md` 후속 7, `docs/zones-store01.md` |
| 2026-11-10 | (한호석) 결제 라벨 도구로 38쌍 결제 시각·개수와 시차 32쌍을 적고 다시 판정 | 계산대 체류 31/38, 결제 라벨 30/38 — 결제가 정확해도 집은 개수를 틀리면 판정이 틀림. 틀린 8쌍 원인 정리 | `docs/multiview-progress.md` 후속 8 |
| 2026-11-10 | 채점 고치기 — `dual_eval.py` 가 정답표(`truth.csv`)를 읽고, 판정 없는 쌍을 따로 세고, 손님별 마지막 판정 기준 점수를 함께 냄 | 점수는 그대로 31/38 · 결제 라벨 30/38 (그 전 화면에는 30 · 29 로 찍힘). 판정이 나와서 맞은 것은 25 · 24, 마지막 판정 기준 32 · 31 (C12) | `docs/multiview-progress.md` 후속 9 |
| 2026-11-10 | 분석 도구 1단계 (`workbench/`) — 확인용 페이지를 하나로 모으기 시작. 갤러리 + 한 쌍 분석(사람 추적 / 두 화면 같은 사람 / 물건 집기 / 결제·판정) | 38쌍 보기 데이터 1분 남짓에 만듦, 갤러리 숫자는 채점과 같음(31/38 · 판정이 나와서 맞음 25 · 판정 없음 8 · 손님 수 38/38). 수치 조정·정답 적기·새 영상 추가는 다음 단계 | [`workbench/README.md`](workbench/README.md), `docs/multiview-progress.md` 후속 10 |
| 2026-11-10 | 분석 도구 2단계 — 수치 조정(판정 값 16개를 초안으로 바꿔 다시 판정, 정상 영상으로만 맞추고 절도·복합 채점은 잠금, 적용) | 정상 12편 초안 판정 약 4초, 38편 약 6초. 예: 손님 조건 1초 → 0초면 손님 수 38 → 30/38 (시험 뒤 되돌림). `--set risk.inside_seconds` 가 무시되던 것도 고침 | [`workbench/README.md`](workbench/README.md), `docs/multiview-progress.md` 후속 11 |
| 2026-11-10 | 분석 도구 3단계 — 정답 적기(집음·놓음, 경보가 나야 하는 사람, 두 화면 같은 사람, 결제)와 그 정답으로 채점 | 도구만 만듦 — **정답은 아직 한 편도 적지 않았다.** 적으면 '물건 집기'·'두 화면 같은 사람'에 맞음·틀림이 붙고, 경보가 다른 사람에게 난 것(A-14)이 드러난다 | [`workbench/README.md`](workbench/README.md), `docs/multiview-progress.md` 후속 12 |
| 2026-11-10 | 분석 도구 4단계 — 새 영상 추가(갤러리에서 두 각도 영상을 올리면 뒤에서 처리해 카드로), 시차를 화면에서 맞추기 | 기존 영상 한 쌍(N1 의 두 파일)을 N13 이라는 새 영상으로 올려 끝까지 돌려 봄: 올리기 → 등록(정답표·추가 기록에 한 줄씩, 있던 줄은 그대로) → 처리 약 3분 20초 → 시차 자동 추정 −100ms(손님 위치 상관 0.78) → 카드 '정상 통과'(원본 N1 과 같은 판정, 집음 1개), 갤러리 묶음 '추가한 영상 1/1' · '2차 촬영 31/38'. 시차를 −67ms 로 고쳐 저장 → manual 로 적히고 다시 판정됨. **시험 뒤 영상·기록·표의 줄을 모두 지웠다 — 지금 추가한 영상은 없다.** 시험 7개 추가, 전체 234 통과 | [`workbench/README.md`](workbench/README.md), `docs/multiview-progress.md` 후속 13 |
| 2026-11-10 | 두 화면 짝이 자주 끊기는 이유 다시 재기 (`scripts/diagnose/link_diagnose.py`, 사용자가 분석 도구를 써 보고 지적) | 짝 53%, 끊김 114번. 못 맺은 조각의 92% 가 선반 카메라 위치식(상자 가운데 가로 1차, 오차 약 29cm) 탓. 골반 가로·세로 식은 오차 약 8cm, 짝 유지와 함께 76% — **실험만, 적용 안 함** | `docs/multiview-progress.md` 후속 13-1 |
| 2026-11-13 | 3차 촬영: 두 화면 짝을 바닥 위 거리로 맺기 (`fusion.position_mode: floor`, `dual_eval.py --shoot 3` 기본) + 바닥 통일 검증 (`scripts/diagnose/floor_check.py`) | 39쌍에서 짝 94.5 → 99.6%, 끊김 23 → 2번. 두 명 장면에서 맞는 사람과 맺힌 조각 85 → 97%, 다른 사람과 맺힌 조각은 17개 그대로. 바닥 통일: 타일 줄눈 어긋남 중앙 0.5cm, 같은 사람 발목 거리 중앙 4cm · 90% 8cm (메모지 둘레 50cm 안에서만 확인). **판정 점수는 그대로** — 이 컴퓨터에서 만든 기록으로 영상만 26/39 (팀원 기록은 27/39, 기록 차이). 진행 기록 후속 39 |
| 2026-11-13 | 분석 도구가 3차 촬영 영상도 봄 — 촬영 회차 고르기, 실제 장면 시각, 바닥 지도, 회차별 수치 조정·정답·시차 | 3차 39장 영상만 26/39 (이 컴퓨터 기록, `dual_eval.py --shoot 3 judge` 와 같음), 2차 31/38 그대로. 3차 정답은 아직 안 적음 | `docs/multiview-progress.md` 후속 40 |
| 2026-11-13 | 3차: 가짜 사람 상자를 두 화면 짝 후보에서 빼기 (`fusion.link_customers_only`, `dual_eval.py --shoot 3` 기본) — 손님으로 센 신원이거나 그 조각에 발목이 매장 안 바닥에 보인 신원만 후보 | 39쌍(이 컴퓨터 기록)에서 손님 아닌 번호와 맺힌 3조각 → 0, 짝 바뀜 13 → 7번, 짝 99.6 → 99.7%, 판정 26/39 그대로. 2차는 문 앞 손님의 짝 6조각을 잃어 안 켬(31/38 그대로) | `docs/multiview-progress.md` 후속 43 |
| 2026-11-14 | 남은 두 화면 짝 문제 가르기 + 직전 짝 가산점은 바로 앞 조각의 짝에게만 (`fusion.keep_bonus_recent_only`, 2·3차 기본) | 3차에 남은 짝 바뀜 7번 · 의심 조각 대부분은 짝짓기가 아니라 전체 카메라 번호(겹칠 때 서로 바뀜 C20, 가린 뒤 새 번호 C03·C14, 0.1~0.3초 뒤섞임). 짝짓기 탓 2조각 중 1조각 고침. 가린 상자의 발목 안 믿기는 해 보고 버림. 판정 3차 26/39 · 2차 31/38 그대로 | `docs/multiview-progress.md` 후속 44 |
| 2026-11-14 | 신원 보류 두 가지 시험 (`identity.nested_hold_overlap` · `identity.min_identity_score`, 둘 다 꺼 둠) + 이 컴퓨터의 2·3차 기록을 저장분과 함께 다시 만듦 (`scripts/diagnose/identity_hold.py`) | 새 기록은 기준과 같음(3차 28·29·29·29 / 39, 2차 32·32 / 38). 포개진 상자 보류: 3차 판정 그대로 · 손님 수 38 → 39/39(C03) · 손님 아닌 번호와 맺힌 짝 3 → 0, 그러나 2차 C15 에서 포개 선 두 사람을 한 신원으로 합쳐 틀림(0.7 이하, 0.9 는 무사). 낮은 점수 보류: 3차 정상 영상에서 신원이 붙은 줄 −9%(0.4) · C14 손님 수 틀림, 2차는 무해. 정상 영상이 한 명뿐이라 기준을 N 으로 못 정함 | `docs/multiview-progress.md` 후속 45 |
| 2026-11-14 | 포개진 두 상자를 관절로 가르기 (`identity.nested_pose_gap`) — 공통 관절 거리(중앙값 ÷ 작은 상자 폭)가 0.5 를 넘으면 다른 사람으로 보고 보류하지 않음. `dual_eval.py --shoot 3` 기본으로 켬(포개짐 0.7 · 관절 0.5) | 기준은 3차 정상 영상에서: 같은 사람의 두 상자 0.05~0.17, 다른 상자 0.91 이상. 2차 C15 가 더는 안 틀려짐(2차 32·32 · 38/38 그대로), 3차 판정 28·29·29·29 그대로 · **손님 수 38 → 39/39** · 짝 바뀜 8 → 6 · 손님 아닌 번호와 맺힌 짝 3 → 0. 2차는 이득이 없어 안 켬. 공통 관절이 없으면 여전히 포개짐만으로 판단 | `docs/multiview-progress.md` 후속 46 |
| 2026-11-21 | 4차 촬영(42편)을 실제 결제 로그 + 센서 로그로 판정 — 회차 값 한 곳에(`scripts/shoots.py`), 소리로 시차 맞추기, 결제 로그 나누기(`scripts/labeling/pos_payments.py`), 센서와 카메라를 종류별로 합치기, 일부만 결제 = 경보 · 남는 결제 메우기, 선반 지도 윗변 묶기(4차만), 겹친 상자에 붙은 번호 버리기 | 4차 센서 + 결제 **40 / 42** (기록 `outputs/dual_eval_shoot4`, 정답 초안, 절도 9/9), 3차 센서 + 결제 31 → 37 / 39 (기록 `outputs/dual_eval_shoot3_prod`) | `docs/multiview-progress.md` 후속 61 |
| 2026-11-23 | 두 카메라 보완 1단계 — 전체 카메라가 두 사람을 헷갈린 구간은 선반 카메라로 정한다 (`fusion.swap_since_confusion`) | 4차 C05 · C06 의 물건 주인이 바로잡힘. 4차 영상만 · 센서만 37 → 38, 센서 + 결제 40 그대로, 2 · 3차 그대로 | `docs/multiview-progress.md` 후속 66 ~ 68 |
| 2026-11-23 | 두 카메라 보완 2단계 — 전체 카메라에서 합쳐졌던 상자가 다시 생긴 순간 선반 카메라의 앞뒤 순서로 번호를 정한다 (`fusion.swap_ask_detail`) | 4차 C05 를 1.8초 일찍, C06 의 두 번 바뀜을 새로 봄. 판정 · 점수는 세 회차 그대로 | `docs/multiview-progress.md` 후속 69 |
| 2026-11-23 | 물건 단위 장부 — 손님끼리 건넨 물건은 든 손님의 것으로 세고, 결제 안 된 채 나가면 든 손님이 경보 · 건넨 손님은 확인 필요 (`fusion.handover`) | 4차 T09 · 3차 T09 의 경보가 받은 손님에게 감. 3차 영상만 · 센서 32 → 33 / 39, 나머지 그대로 | `docs/multiview-progress.md` 후속 70 |
| 2026-11-23 | 주인을 정한 선반 방문도, 전체 카메라가 다른 손님이 그 상품을 먼저 든 것을 봤으면 그 손님 몫으로 나눈다 (`fusion.holder_over_owner`) | 4차 C12 의 '집음 2개'가 1개 · 1개로, 잘못 적힌 건넴 0번. 점수 그대로 | `docs/multiview-progress.md` 후속 71 |
| 2026-11-24 | 손에 든 것을 사람 · 종류마다 한 번이 아니라 든 구간마다 따진다 — 선반 앞에서 시작하지 않은 든 구간은 버린다 (`fusion.hold_per_run`) | 들어오는 길에 잘못 읽힌 든 것(4차 16편)이 뒤의 진짜 든 것을 안 막는다. 새로 센 것 10건 중 9건 맞음. 판정 · 점수 그대로 | `docs/multiview-progress.md` 후속 72 |
| 2026-11-25 | 손에 든 것을 물건 단위로 센다 — 상품 상자를 장면마다 이어 따라가 선반에서 나온 것만 +1, 선반에 도로 놓으면 −1, 종류는 가장 많이 읽힌 것 (`fusion.item_tracks`, `src/fusion/item_tracks.py`) | 사용자 제안: 개수와 종류를 가른다 · 자리로 거르는 임시방편이 아니라 일관된 기준. 문 옆 유리 스티커 · 손님 소지품 · 한 물건의 두 종류가 한 기준으로 빠진다. 4차 결제 로그 38 → 40 / 42, 나머지 그대로 | `docs/multiview-progress.md` 후속 73 |
| 2026-11-26 | 선반 카메라도 손에 든 것을 물건 단위로 센다 — 선반 카메라의 모든 장면에서 상품 상자를 뽑아 (`scripts/products/product_overview_items.py --camera angle0`) 전체 카메라와 같은 기준으로 따라가고, 두 카메라가 장부 하나를 쓴다 (`fusion.item_tracks_detail`). '선반에 있다' = 물건이 놓여 있던 자리와 겹침 | 사용자 제안: 전체 카메라만으로 손에 든 것을 판단하기에는 불안정하다. 판정 · 최종 개수는 그대로. 정답보다 적게 알던 시간이 3차 59.3 → 43.2초, 4차 53.9 → 48.5초 (4차 선반 카메라는 손님을 등 뒤에서 봐 이득이 없다) | `docs/multiview-progress.md` 후속 74 |
| 2026-11-26 | 4차 여덟 편(N03 · N04 · N05 · N08-2 · T02 · T04 · T05 · T08)에서 손에 든 것 세기가 틀리는 이유를 코드 규칙과 모델 · 보이는 것의 한계로 갈라 적음. 정답 없이 오류를 아는 법 문헌 정리 (`docs/self-check-literature.md`). 코드는 안 고침 | 사용자 요청. 찾은 것: '놓음'을 한 장면으로 읽음 · 줄이 진열 상자로 건너뜀 · 나란히 든 둘째 물건 버림 · 센서와 선반 지도가 갈릴 때 늘 맞는 규칙 없음 (한계 D-33 · D-34 · E-17 · F-10) | `docs/multiview-progress.md` 후속 75 |
| 2026-11-26 | 든 물건의 '놓음' = 선반 밖에서 본 뒤에 선반 자리에 5장면 (`src/fusion/item_tracks.py`) — 집기 전의 장면은 안 친다 | 집은 뒤 한 장면만 진열 자리와 겹쳐도 놓음이 됐다 (4차 N05). 판정 · 최종 개수 그대로, 정답보다 적게 안 시간 4차 48.5 → 42.3초 · 3차 43.2 → 36.9초 | `docs/multiview-progress.md` 후속 76 |
| 2026-11-26 | 든 물건 옆에 나타난 상자는 서로 품을 때만 한 물건 (`src/fusion/item_tracks.py` `NESTED`) — 나란히 든 둘째 물건을 센다 | '바로 옆이면 붙은 상자'로 버려 둘째 물건을 방문이 끝날 때까지 못 셌다 (4차 N04 · N05 · N08-2 · T04 · T08). 판정 · 최종 개수 그대로, 정답보다 적게 안 시간 4차 42.3 → 17.8초. 3차 N11 한 편은 나빠짐 (한계 D-35) | `docs/multiview-progress.md` 후속 77 |
| 2026-11-27 | 진열 자리들 안에 (0.9 이상) 든 상자는 든 장면으로 안 친다 (`src/fusion/item_tracks.py` `IN_PLACES` · `covered`) | 손님 몸에 가린 진열 상자의 끝만 드러나면 겹침이 작아 '선반 밖'이 되고 집은 물건으로 세어졌다 (3차 N11). 판정 · 최종 개수 그대로, 3차 많이 안 시간 32.7 → 29.9초, 4차는 그대로 | `docs/multiview-progress.md` 후속 78 |
| 2026-11-27 | 든 물건의 줄이 진열 상자로 건너뛰는 것을 재 봄 — 코드는 안 바꿈 | 건너뜀을 막으면 틀린 '놓음'이 지우던 틀린 '집음'이 드러나 더 많이 센다 (3차 많이 안 시간 29.9 → 52.5초). 틀린 놓음과 틀린 집음은 짝으로 생긴다 | `docs/multiview-progress.md` 후속 79 |
| 2026-11-27 | 물건 추적을 이을 때 크기 · 움직임까지 보고, '선반 위'는 자리에 멈춰 있는 것 (`src/fusion/item_tracks.py` `changed` · `Track.ahead`) | 거리만 보고 이어, 든 물건이 진열 상자 앞을 지날 때 두 추적이 서로 바뀌었다 (든 물건은 '놓음', 진열 상자는 '집음'). 틀린 놓음 32 → 17번, 최종 개수 · 판정은 그대로. 4차 N11 한 편은 잠깐 하나 더 센다 | `docs/multiview-progress.md` 후속 80 |
| 2026-11-27 | 시작을 아는 물건 추적은 안 끊는다 — 진열 상자는 가려진 동안, 든 물건은 놓을 때까지 (`src/fusion/item_tracks.py` `_alive` · `_may_link`) | 0.6초 안 보이면 끊어, 다시 보인 든 물건을 진열 상자의 추적이 가져가 하나 더 집은 것으로 읽었다 (4차 N11). 4차 N11 최대 개수 3 → 2, 틀린 놓음 17 → 16번, 최종 개수 · 판정은 그대로 | `docs/multiview-progress.md` 후속 81 |
| 2026-11-27 | 놓음 = 진열 자리에 멈췄고 손이 떠났다 (`src/fusion/item_tracks.py` `_touched` · `Track.waiting`) | 자리에 다섯 장면 멈추면 놓음이라, 든 채 진열 상자 앞에 멈춘 것 · 건네는 것을 놓음으로 읽었고 놓은 때도 0.4 ~ 2초 일렀다. 틀린 놓음 16 → 10번, 맞는 놓음 13 → 15번, 최종 개수 · 판정은 그대로 | `docs/multiview-progress.md` 후속 82 · 83 |
| 2026-11-27 | 3차 점수 · 회귀 검사 · 분석 도구에서 센서 방식을 뺌 — 센서 로그는 4차에만 해당 (`scripts/shoots.py` `Shoot.sensor`, `scripts/regress.py`, `workbench/data.py`) | 3차는 영상만 33 · 결제 37 / 39 로만 잰다 (판정 · 최종 개수는 39편 모두 그대로). `--shoot 3 judge --sensor` 는 돌리지 않고 까닭을 말한다. 4차 · 2차 그대로 | `docs/multiview-progress.md` 후속 84 |
| 2026-11-30 | 집음 · 놓음이 틀린 곳을 원인으로 가름 — 코드는 안 바꿈 (한계 D-37) | 물건 추적기의 틀린 109번 (3차 + 4차, 카메라마다): 못 봄 44 · 규칙의 가정 40 · 경계값 10 · 안 가름 15. 기준값을 하나씩 옮겨도 맞음이 느는 만큼 없는 것이 는다. 최종 판정은 그대로 | `docs/multiview-progress.md` 후속 85 |
| 2026-12-01 | 두 카메라의 든 물건 묶기: 본 순서 → 같은 시각에 함께 봄 + 손이 어긋나지 않음 (`src/fusion/judge.py` `_seen_together` · `_join_items`, `item_tracks.py` `Item.sights` · `wrist_side`) | 함께 본 적 없는 것끼리 묶인 것 3차 3 → 1 · 4차 2 → 0. 최종 개수 · 판정 81편 그대로. 임시 개수의 많이 안 시간은 늘어남 (3차 25.3 → 34.1초, 4차 57.1 → 86.6초 — 한계 D-39) | `docs/multiview-progress.md` 후속 86 |

**다음에 확인할 것** (2026-10-14 에 적은 것): 계산하고 나가는 손님을 통과시키는가(직접 촬영 필요), 선반 지도 2단계(상품 탐지 모델), 선반 확인 속도.
→ 2026-11-10: 계산하고 나가는 손님은 1차·2차 촬영 정상 영상으로 확인(정상 11/12). 상품 탐지 모델은 아직 안 함. **지금의 다음 단계는 `docs/results-summary.md` §0-5.**
