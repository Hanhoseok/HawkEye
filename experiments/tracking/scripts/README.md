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

## 규칙

- 하위 폴더의 모듈을 가져다 쓸 때는 꾸러미 꼴로 쓴다: `from scripts.diagnose import link_diagnose`.
- 맨 위의 모듈은 지금처럼 이름만으로 쓴다: `import dual_eval` (`scripts/` 를 `sys.path` 에 넣은 뒤).
  같은 모듈을 두 이름으로 가져오면 전역 값(회차 설정)이 둘로 갈리므로 섞어 쓰지 않는다 — 테스트도 같다.
- 회차 번호를 코드에서 견주지 않는다 (`SHOOT >= 3`). 방식을 묻는다: `shoots.per_clip(n)`. 회차마다 다른 값은 `shoots.py` 에 칸을 만든다.
- 새 도구는 하위 폴더에 넣는다. 맨 위에는 판정 · 실시간 · 세팅이 직접 쓰는 것만 둔다.
