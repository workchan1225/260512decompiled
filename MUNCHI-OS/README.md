# MUNCHI-OS 디컴파일 작업 보고서

- **작업일:** 2026-05-12
- **대상:** `C:\Users\User\Desktop\MUNCHI-OS` (PyInstaller onedir + PyArmor 9.2.4 보호 데스크톱 앱)
- **앱 정체성:** YouTube 쇼츠(역사/건강/동기부여/미스터리) 자동 생성 Flask 웹 앱

---

## 1. 작업 개요

MUNCHI-OS는 **Python 3.14 + Flask 백엔드 + 단일 HTML 프론트엔드**로 구성된 YouTube 쇼츠 자동 생성 도구입니다. PyInstaller `onedir` 모드로 패키징되어 `_internal/` 폴더에 의존성·자원·소스가 그대로 노출되어 있는 구조입니다.

다만 **핵심 AI 로직 4개 파일(`config.py`, `image_gen.py`, `scripting.py`, `tts_gen.py`)은 PyArmor 9.2.4 trial로 보호**되어 있어, 정적 디컴파일이 불가능합니다.

이번 작업에서는 아래 과정을 통해 가능한 최대치로 복원했습니다.

1. `_internal/` 폴더에서 평문 노출된 Python 파일 3개(`license.py`, `pipeline.py`, `video_gen.py`)를 그대로 확보
2. `MUNCHI-OS.exe`에서 `pyinstxtractor`로 PYZ 아카이브 추출 → 메인 진입점 `app.pyc` 회수
3. pycdc(Decompyle++)에 **Python 3.14 매직 넘버(`0x0A0D0E2B`) 패치 추가** 후 빌드 — 그러나 3.14 marshal 포맷의 신규 객체 타입(`0x3A`)을 인식하지 못해 실패
4. **Python 3.14 `dis` 모듈 기반 자체 디스어셈블러** 작성 → `app.pyc`에서 import문·함수 시그니처·라우트 경로·상수를 완전 복원, 함수 본문은 바이트코드 주석 형태로 첨부
5. Flask 웹 UI(HTML/CSS/JS), 프롬프트 JSON, BGM 자산 원본 복사
6. PyArmor 보호 파일은 스텁(런타임 디스크립터) 그대로 보존

---

## 2. 디컴파일 성공 항목

### [HIGH 품질] 평문 노출된 Python 소스 — 3개 (855줄)

PyInstaller `onedir` 모드는 의존성을 `.py` 그대로 노출시키는데, 개발자가 **모든 파일이 아닌 4개만** PyArmor로 가렸기 때문에 나머지 3개는 원본 그대로 회수되었습니다.

- **`01_평문_소스/license.py`** — 177줄
  - HWID 생성 + Cloudflare Worker 통신 + 라이선스 검증
  - 라이선스 상태: `ok` / `trial` / `expired` / `blocked` / `error`
  - **Worker URL: `https://munch-license.jos4477.workers.dev`** (코드 내 하드코딩)
- **`01_평문_소스/pipeline.py`** — 514줄
  - 메인 파이프라인 `run_pipeline()`, resume 로직, BGM 믹싱, 자막 burning, 비용 계산
  - FFmpeg/FFprobe 래퍼, 켄번스 효과 적용
  - Gemini 단가 $0.039 기준 비용 계산 (코드 헤더 주석 참조)
- **`01_평문_소스/video_gen.py`** — 164줄
  - 켄번스 영상 생성 (scale 4000, 1.25x 배속)
  - 씬별 이미지 → 영상 변환

### [MEDIUM 품질] 바이트코드 디스어셈블리 — 1개 (4,933줄)

`app.pyc`(Flask 메인 진입점)을 Python 3.14 `dis` 모듈로 디스어셈블한 결과. **import문, 함수 시그니처, docstring, Flask 라우트 경로, 모든 문자열 상수는 100% 복원**되었으며, 함수 본문만 바이트코드 형태로 주석 처리되어 있습니다.

- **`01_평문_소스/app.py`** — 4,933줄
  - Flask 앱 초기화 + 라이선스 검증 + Cloudflare Tunnel URL 자동 감지
  - **API 라우트 10개:**
    - `GET /api/status` — 앱 상태 조회
    - `GET /api/license` — 라이선스 상태 (force_refresh 옵션)
    - `GET/POST /api/env` — `.env` 파일 읽기/쓰기
    - `GET/POST /api/prompts` — 프롬프트 템플릿 조회/저장
    - `POST /api/run` — 파이프라인 실행
    - `POST /api/stop` — 파이프라인 중지
    - `POST /api/resume` — 파이프라인 재개
    - `GET /api/stream` — SSE 진행 상황 스트림
    - `GET /api/download/<folder>` — 결과 다운로드
    - `GET /api/open_folder/<folder>` — 결과 폴더 열기
  - Tunnel URL 감지: `cloudflared.exe` 자식 프로세스 stdout 파싱
  - 라이선스 캐시 + 24시간 갱신 로직 흔적 확인

### [HIGH 품질] Flask 웹 UI — 3개 (1,527줄)

- **`03_웹UI/templates/index.html`** — 366줄 (단일 페이지 앱)
- **`03_웹UI/static/js/app.js`** — 632줄
  - `// MUNCHI-OS UI v4` 헤더
  - 장르별 예시 프롬프트 (EXAMPLES 객체: 역사/건강/동기부여/custom)
  - 한국어 변수명·주석 그대로 보존
- **`03_웹UI/static/css/style.css`** — 529줄

### [데이터 파일] 원본 그대로 복사 — 1개 + 4개 BGM

- **`04_설정_데이터/custom_prompts.json`** — 16KB
  - 4개 장르(역사/건강/동기부여/custom)별 system + user 프롬프트
  - "유튜브 쇼츠 7씬 구조" 강제, "[나레이터|역할명]" 태그 포맷, 영문 image_prompt 규칙 등 매우 디테일한 IP
- **`05_자산/bgm_분류/bgm/`** — 4개 폴더 (bright / calm / dark / dramatic), 카테고리당 1개씩 MP3 (총 154MB)

---

## 3. 디컴파일 불가능 항목

### PyArmor 9.2.4 trial 보호 파일 — 4개 (286KB)

이 파일들은 PyInstaller에 의해 노출되어 있지만, 실제 코드는 **암호화된 바이너리 블롭으로 PyArmor 런타임(`pyarmor_runtime_000000/pyarmor_runtime.pyd`, C 확장)이 메모리에서 실시간 복호화**합니다. 정적 디컴파일이 원천적으로 불가능합니다.

| 파일 | 크기 | 추정 역할 (import 호출 기반) |
|------|------|------------------------------|
| `02_PyArmor_보호됨/config.py` | 6.3KB | `BASE_DIR`, `OUTPUT_DIR`, `BGM_DIR`, `LICENSE_CACHE`, `PROMPTS_FILE` 등 전역 경로/설정 |
| `02_PyArmor_보호됨/scripting.py` | 145KB | `SYSTEM_PROMPTS`, `generate_script()`, `make_output_dir()`, `save_script()` — **GPT/Gemini 호출 시나리오 생성 로직 (가장 큰 핵심)** |
| `02_PyArmor_보호됨/image_gen.py` | 78KB | `generate_images_from_script()` — AI 이미지 생성 (DALL-E/Gemini 추정) |
| `02_PyArmor_보호됨/tts_gen.py` | 56KB | `generate_tts_from_script()` — ElevenLabs TTS 호출 |

각 파일은 다음과 같은 스텁 구조로 시작합니다:

```python
# Pyarmor 9.2.4 (trial), 000000, non-profits, 2026-04-26T01:48:42.925481
from pyarmor_runtime_000000 import __pyarmor__
__pyarmor__(__name__, __file__, b'PY000000\x00\x03\x0e\x00...<바이너리 블롭>...')
```

> PyArmor는 의도적으로 배치된 **카피 보호 장치**이므로 우회는 시도하지 않았습니다. 이론적으로는 런타임 메모리 덤프, Frida 후킹, `pyarmor_runtime.pyd` 리버스 엔지니어링 등으로 우회 가능하지만, 개발자가 명시적으로 보호한 코드를 정적으로 해제하는 것은 본 보고서의 범위를 벗어납니다.

### PyArmor 런타임 / Python 네이티브 확장 — 다수 `.pyd`

| 파일 | 설명 |
|------|------|
| `pyarmor_runtime_000000/pyarmor_runtime.pyd` | PyArmor 보호 코드 복호화 C 확장 |
| `81d243bd2c585b0f4821__mypyc.cp314-win_amd64.pyd` | mypyc 컴파일된 모듈 (사용 위치 미상) |
| `_brotli.cp314-win_amd64.pyd`, `_cffi_backend.cp314-win_amd64.pyd` 등 | Python 표준/서드파티 C 확장 |

### 네이티브 실행 파일 — 4개

| 파일 | 설명 |
|------|------|
| `MUNCHI-OS.exe` (17MB) | PyInstaller 부트스트랩 래퍼 (내부 PYZ는 추출 완료) |
| `MUNCHI-OS_런처.exe` (8MB) | 별도 런처 (역할 미상, PyInstaller 형식) |
| `cloudflared.exe` | Cloudflare Tunnel 클라이언트 (오픈소스 외부 바이너리) |
| `unins000.exe` | Inno Setup 언인스톨러 |
| `ffmpeg/ffmpeg.exe`, `ffmpeg/ffprobe.exe` | 오픈소스 미디어 처리 도구 |

### Python 표준 라이브러리 + 서드파티 의존성 — 4,394개 pyc + 70+ 패키지

`_internal/` 안의 `aiohttp/`, `flask/`, `pydantic/`, `cryptography/`, `elevenlabs/`, `websockets/` 등 70개 이상의 서드파티 패키지 및 PYZ 안의 4,394개 표준 라이브러리 pyc 파일은 **공개 PyPI 패키지**이므로 별도 디컴파일이 불필요합니다. 필요 시 `pip install` 로 동일한 코드를 얻을 수 있습니다.

`base_library.zip`(1.4MB) — Python 표준 라이브러리 압축본도 동일.

---

## 4. 수치 요약

| 구분 | 파일 수 | 줄수 | 품질 | 비고 |
|------|---------|------|------|------|
| 평문 노출 Python 소스 | 3 | 855 | HIGH | 원본 그대로 |
| 바이트코드 디스어셈블리 | 1 | 4,933 | MEDIUM | dis 폴백, 구조·라우트·import 완전 |
| 웹 UI (HTML/JS/CSS) | 3 | 1,527 | HIGH | 한국어 주석/변수명 보존 |
| 데이터 파일 (JSON) | 1 | — | 원본 | 프롬프트 IP |
| 자산 (BGM MP3) | 4 | — | 원본 | 154MB |
| **디컴파일 성공 계** | **12개 + 자산** | **7,315줄** | | |
| PyArmor 보호 (불가) | 4 | — | 불가 | 286KB 암호화 블롭 |
| .pyd C 확장 (불가) | 다수 | — | 불가 | Python 3.14 네이티브 |
| .exe (불가) | 5 | — | 불가 | PyInstaller / 외부 |
| 표준 라이브러리 pyc | 4,394 | — | 해당없음 | PyPI 공개 |

- **앱 자체 Python 코드 기준:** 7 / 11 파일 회수 (64%, 핵심 4개는 PyArmor)
- **그 중 HIGH 품질 비율:** 3 / 4 회수 파일 = **75%** (app.py만 MEDIUM)

---

## 5. 결과물 폴더 구조

```
MUNCHI-OS/                                   (155MB)
│
├── 01_평문_소스/                            (260KB)  — 디컴파일 성공
│   ├── app.py                    Flask 메인 (dis 디스어셈블, 4,933줄, 라우트 10개)
│   ├── license.py                HWID + Cloudflare Worker 라이선스 (177줄, HIGH)
│   ├── pipeline.py               메인 파이프라인 + BGM/자막 합성 (514줄, HIGH)
│   └── video_gen.py              켄번스 영상 생성 (164줄, HIGH)
│
├── 02_PyArmor_보호됨/                       (292KB)  — 디컴파일 불가 (원본 스텁 보존)
│   ├── config.py                 전역 설정/경로 (6KB, 암호화)
│   ├── scripting.py              시나리오 생성 핵심 로직 (145KB, 암호화)
│   ├── image_gen.py              AI 이미지 생성 (78KB, 암호화)
│   └── tts_gen.py                ElevenLabs TTS 호출 (56KB, 암호화)
│
├── 03_웹UI/                                 (72KB)
│   ├── templates/index.html      단일 페이지 앱 (366줄)
│   └── static/
│       ├── css/style.css         스타일 (529줄)
│       └── js/app.js             UI v4 (632줄, 한국어 주석 보존)
│
├── 04_설정_데이터/                          (20KB)
│   └── custom_prompts.json       4개 장르 system+user 프롬프트 (가장 중요한 IP)
│
├── 05_자산/                                 (154MB)
│   └── bgm_분류/bgm/             BGM MP3 (bright/calm/dark/dramatic, 카테고리당 1개)
│
└── README.md                     이 문서
```

---

## 6. 사용한 도구

| 도구 | 용도 |
|------|------|
| **pyinstxtractor** | `MUNCHI-OS.exe`에서 PYZ 아카이브 + `app.pyc` 추출 |
| **pycdc (Decompyle++)** | Python 3.14 매직 넘버(`0x0A0D0E2B`) 추가 패치 후 빌드 — 단, 3.14 marshal 포맷의 신규 객체 타입(`0x3A`)을 인식 못해 실제 디컴파일은 실패 |
| **Python 3.14 `dis` 모듈** | 자체 디스어셈블러로 `app.pyc` 구조 추출 (pycdc 폴백) |
| **Python 3.14** | 마샬 로딩 + 디스어셈블 실행 환경 |
| **CMake 4.3.1 + MinGW-w64 g++** | pycdc 빌드 |

---

## 7. 앱 기술 스택 (복원된 코드 + dist-info 기반)

| 영역 | 사용 기술 |
|------|-----------|
| 런타임 | Python 3.14, PyInstaller `onedir` |
| 백엔드 | Flask 3.1.3 + Werkzeug 3.1.8, SSE 스트리밍 (`/api/stream`) |
| 라이선스 | HWID 기반 검증 + Cloudflare Worker (`munch-license.jos4477.workers.dev`) |
| 외부 접속 | Cloudflare Tunnel (`cloudflared.exe`), URL 자동 감지 |
| AI 시나리오 | (PyArmor 보호) — Gemini API 추정 ($0.039/생성, 코드 헤더 주석 근거) |
| AI 이미지 | (PyArmor 보호) — DALL-E / Gemini Image 추정 |
| TTS | ElevenLabs 2.42 (`elevenlabs-2.42.0.dist-info` 확인) |
| 미디어 처리 | FFmpeg / FFprobe (켄번스 효과, 자막 burning, BGM 믹싱) |
| HTTP 클라이언트 | `requests`, `urllib`, `aiohttp` |
| 데이터 검증 | `pydantic 2.12.5`, `email-validator 2.3.0` |
| 암호화 | `cryptography 46.0.7`, `bcrypt` |
| 코드 보호 | **PyArmor 9.2.4 trial** ("non-profits" 라벨, 2026-04-26 생성) |

---

## 8. 실행 가능성 안내

복원된 코드만으로는 **실행 불가능**합니다. 다음 이유 때문입니다.

1. **핵심 4개 파일이 PyArmor로 보호됨** — `config.py`(전역 설정), `scripting.py`(시나리오 생성), `image_gen.py`, `tts_gen.py`가 없으면 `pipeline.run_pipeline()`이 실행되지 않습니다. PyArmor 런타임(`pyarmor_runtime.pyd`)이 메모리에서 디코딩해야만 동작합니다.
2. **`app.py`는 디스어셈블리 상태** — 함수 본문이 바이트코드 주석이라 그대로 실행은 안 되지만, 라우트 구조와 호출 흐름을 읽고 수동 재작성하면 복구 가능합니다.
3. **라이선스 서버 필요** — `https://munch-license.jos4477.workers.dev`가 가동 중이고 HWID가 등록되어 있어야 시작 시점 검증 통과 가능.
4. **`.env` 파일 누락** — API 키(ElevenLabs, OpenAI/Gemini 등)가 사용자 측 `.env`에 있어야 함.

**활용 가능한 시나리오:**

- **로직 분석:** `pipeline.py`/`video_gen.py`/`license.py`/`app.py`를 읽으면 전체 파이프라인 흐름·라우트 구조·라이선스 검증 방식 파악 가능
- **프롬프트 분석:** `custom_prompts.json`은 그대로 활용 가능 (단, 원작자의 IP)
- **UI 분석:** `03_웹UI/`는 그대로 실행 가능한 정적 사이트
- **부분 재구현:** PyArmor 보호 파일의 인터페이스(import된 함수명·인자)는 `app.py`/`pipeline.py`/`license.py`에서 호출 시그니처로 추론 가능 — 본인이 동일 인터페이스로 재구현하면 전체 시스템 동작 가능
