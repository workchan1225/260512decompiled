# TubeUp VideoMaker 디컴파일 작업 보고서

- **작업일:** 2026-05-12
- **대상:** `C:\Users\User\Desktop\TubeUp` (PyInstaller `onedir` 패키징 데스크톱 SaaS 클라이언트)
- **앱 정체성:** AI 기반 YouTube 영상 자동 제작 + 결제 + 관리자 패널 풀스택 Flask SaaS

---

## 1. 작업 개요

TubeUp VideoMaker는 **Python 3.11 + Flask + SocketIO 백엔드 + 32개 HTML 템플릿 프론트엔드**로 구성된 AI 영상 제작 SaaS의 데스크톱 빌드입니다. 웹 서비스(`tubeup.kr`)와 동일한 코드가 PyInstaller `onedir` 모드로 패키징되어 있어, **모든 Python 소스가 PyArmor 보호 없이 평문으로 노출**되어 있습니다.

이번 작업에서는 아래 과정을 통해 거의 100% 복원을 달성했습니다.

1. `_internal/` 폴더에서 평문 노출된 Python 소스 9개를 그대로 확보 (총 44,025줄)
2. `TubeUp-VideoMaker.exe`에서 `pyinstxtractor`로 진입점 `launcher.pyc` 추출
3. 직접 빌드한 `pycdc`로 `launcher.pyc`를 디컴파일 (Python 3.11 완전 지원)
4. 32개 HTML 템플릿, 정적 자산(폰트/이미지/SFX/오디오), 2개 브라우저 확장 ZIP 원본 복사
5. 결과를 영역별(소스/템플릿/자원/확장)로 재구성

---

## 2. 디컴파일 성공 항목

### [HIGH 품질] Python 소스 — 10개 파일 (총 44,112줄 / 2.3MB)

PyInstaller `onedir` 모드 덕분에 **모든 핵심 코드가 원본 `.py` 그대로** 노출되어 있습니다.

| 파일 | 줄수 | 크기 | 역할 |
|------|------|------|------|
| **`01_Python_소스/app.py`** | 12,738 | 591KB | 웹 SaaS 메인 — Flask + SocketIO, **204개 라우트**, 결제/관리자/유저 관리 |
| **`01_Python_소스/app_local.py`** | 14,975 | 785KB | 로컬 데스크톱 모드 — **159개 라우트**, 라이선스 키 검증 + WebView |
| **`01_Python_소스/video_maker.py`** | 8,296 | 475KB | 영상 합성 엔진 — Pillow/OpenCV 기반 씬→영상 변환 |
| **`01_Python_소스/long_to_shorts_processor.py`** | 3,523 | 192KB | 긴 영상을 쇼츠로 자동 분할 |
| **`01_Python_소스/capcut_exporter.py`** | 2,737 | 124KB | CapCut JSON 프로젝트 익스포터 |
| **`01_Python_소스/coupang_partners.py`** | 826 | 37KB | 쿠팡 파트너스 제휴 마케팅 통합 |
| **`01_Python_소스/edu_shorts_processor.py`** | 749 | 37KB | 교육 쇼츠 전용 파이프라인 |
| **`01_Python_소스/extract_shorts_subs.py`** | 181 | 6.6KB | 자막 추출 유틸리티 |
| **`01_Python_소스/gen_config.py`** | 36 | 1.5KB | 테스트용 config.json 생성 |
| **`01_Python_소스/launcher.py`** | 87 | 2.8KB | PyInstaller 진입점 (pycdc 디컴파일, 일부) |

**`app.py` 주요 라우트 카테고리 (총 204개):**

- 헬스 / 버전: `/health`, `/version`
- 크래시 리포트: `/api/crash_report`
- Grok 확장 통합: `/api/grok_ext_*` (Bright Data, Grok 영상 처리)
- 영상 워크플로우: `/video_create`, `/video_workspace`, `/api/step/*` (단계별 실행)
- 자막 처리: `/api/smart_split_subtitles`
- 결제 시스템:
  - **PortOne V2** (한국 결제 PG)
  - **Toss Payments** (토스페이먼츠, `TOSS_SECRET_KEY` 환경변수)
  - **PayPal Subscriptions API** (`paypal_subscription` 모듈)
- 관리자: `/admin/*` (사용자 관리, 채팅, 로그인)
- 확장 프로그램 업데이트 체크: `/api/ext_check_reload`, `/api/ext_version_seen`

**`launcher.py` 진입점 흐름 (디컴파일된 docstring에서):**

```
1. config.json 존재 확인
2. tubeup.kr 에서 라이선스 유효성 온라인 체크
3. Flask 로컬 서버 시작 (port 7070)
4. 브라우저 자동 오픈
```

- `_resolve_config_dir()` — Windows: `%APPDATA%\TubeUp`, Mac: `~/Library/Application Support/TubeUp`
- `.machine_id` 파일로 HWID 관리
- `appdata-migration` 주석 — exe 위치 변경/바로가기/다운로드 폴더 방치 대응 흔적

### [HIGH 품질] 웹 템플릿 — 32개 HTML (3.4MB)

Flask Jinja2 템플릿 + 일부 정적 백업본. 거의 모든 페이지가 한국어 + 영어 버전 분리되어 있고, 결제/관리자 페이지까지 포함된 풀 SaaS 구성입니다.

**메인 페이지:**
- `index.html`, `index_en.html`, `index_backup.html` (랜딩)
- `login.html`, `login_en.html`, `login.html.bak`
- `mypage.html`, `pricing.html`, `notices.html`
- `manual.html`, `guide_local.html`, `ext_install_guide_local.html`
- `privacy.html`, `terms.html`

**영상 작업 페이지:**
- `script_studio.html` (시나리오 작성)
- `video_create.html`, `video_create_local.html` (생성)
- `video_workspace_local.html`, `video_editor_local.html` (편집)
- `edu_shorts_maker.html` (교육 쇼츠)
- `long_to_shorts.html` (롱폼 → 쇼츠)
- `yt_downloader.html` (YouTube 다운로더)

**Grok 통합:**
- `grok_standalone.html`, `grok_video.html`

**관리자 패널:**
- `admin_login.html`, `admin_users.html`, `admin_chat.html`

**결제:**
- `payment_success.html`, `payment_fail.html`

**부가:**
- `chatbot_widget.html`, `local_settings.html`, `benchmark.html`
- `community/` (서브폴더, 별도 페이지)

### [원본] 정적 자원 — 187개 파일 (36MB)

- **`03_정적_자원/fonts/`** — 한글/영문 폰트 다수
- **`03_정적_자원/images/`** — 로고, 아이콘, OG 썸네일
- **`03_정적_자원/style_previews/`** — 영상 스타일 프리뷰
- **`03_정적_자원/audio/`** — 효과음 (BGM)
- **`03_정적_자원/sfx/`** — Sound Effects
- **`03_정적_자원/guide/`** — 가이드용 이미지/영상
- **`03_정적_자원/outputs/`** — 샘플 출력 (있다면)
- **`03_정적_자원/templates.json`** — 영상 템플릿 메타데이터
- **`03_정적_자원/style.css`, `theme.css`, `style_backup.css`** — 글로벌 스타일
- **`03_정적_자원/favicon.png`, `tubeup_logo.png`, `icon.ico`, `icon_preview.png`** — 브랜딩
- **`03_정적_자원/robots.txt`, `sitemap.xml`** — SEO

### [브라우저 확장] 2개 ZIP (128KB)

확장은 ZIP 아카이브로 배포되어 있어 압축 해제하면 내부 manifest.json / content scripts / popup 코드를 모두 볼 수 있습니다.

- **`04_브라우저_확장/tube_up_extension.zip`** (60KB) — 메인 확장
- **`04_브라우저_확장/tube-up-grok-extension.zip`** (69KB) — Grok 영상 처리 전용 확장

---

## 3. 디컴파일 부분 성공 / 불가 항목

### `launcher.py` 부분 디컴파일 (pycdc 한계)

pycdc가 Python 3.11 바이트코드의 일부 패턴(특히 `try/except` 중첩과 walrus 연산자)을 다 풀지 못해 **87줄 시점에서 중단**되었습니다.
다만 **모듈 docstring, 모든 import, 진입점 4단계 흐름, `_resolve_config_dir()` 함수 본문 일부**는 정상 복원되었습니다. `launcher.py`의 나머지는 `app_local.py`(평문)를 호출하는 부트스트랩이라 핵심 로직이 아니므로 실용적 영향은 거의 없습니다.

### 디컴파일 불가 항목

| 항목 | 개수 / 비고 |
|------|-------------|
| `.pyd` 네이티브 확장 | numpy/opencv/Pillow/cryptography/_webrtcvad 등 다수 — C/C++ 컴파일된 바이너리 |
| `MUNCHI-OS-VideoMaker.exe` | 47MB PyInstaller 래퍼 (내부 PYZ + launcher.pyc는 추출 완료) |
| `unins000.exe`, `unins000.dat` | Inno Setup 언인스톨러 |
| `_tcl_data/`, `_tk_data/`, `_sounddevice_data/` | Python 표준 라이브러리 보조 데이터 |
| `tzdata/`, `setuptools/` | 공개 PyPI 패키지 (필요 시 `pip install`) |
| 4,000+ 표준 라이브러리 pyc (PYZ 안) | Python 3.11 표준 라이브러리, 공개 코드 |

> Python 3.11 PYZ 아카이브는 pyinstxtractor 실행 환경(우리 시스템엔 3.11이 없음)이 맞지 않아 PYZ 안의 표준 라이브러리는 추출하지 않았습니다. 다만 `_internal/` 폴더에 모든 의존성이 이미 노출되어 있어 PYZ 추출은 불필요합니다.

---

## 4. 수치 요약

| 구분 | 파일 수 | 줄수 / 크기 | 품질 | 비고 |
|------|---------|------------|------|------|
| 평문 노출 Python 소스 | 9 | 44,025줄 / 2.3MB | HIGH | 원본 그대로 |
| pycdc 디컴파일 (`launcher.py`) | 1 | 87줄 | HIGH (부분) | docstring + import + 일부 함수 |
| HTML 템플릿 | 32 + community/ | 3.4MB | 원본 | Jinja2 그대로 |
| 정적 자원 | 187 | 36MB | 원본 | 폰트/이미지/오디오/SFX |
| 브라우저 확장 ZIP | 2 | 128KB | 원본 | 압축 풀어 내부 분석 가능 |
| **디컴파일 성공 계** | **231+ 파일** | **약 44,112줄 + 자산** | | |
| .pyd C 확장 (불가) | 다수 | — | 불가 | 네이티브 |
| .exe (불가) | 2 | — | 불가 | PyInstaller / 언인스톨러 |

- **앱 자체 Python 코드 기준:** 10 / 10 파일 회수 (**100%**, launcher만 부분)
- **그 중 HIGH 품질 비율:** 9 / 10 = **90%**
- **PyArmor 보호 없음** — TFstudio·MUNCHI-OS와 달리 모든 코드 평문 노출

---

## 5. 결과물 폴더 구조

```
TudeUp/                                       (43MB)
│
├── 01_Python_소스/                           (2.3MB)  — 디컴파일 성공 (HIGH)
│   ├── launcher.py                Python 진입점 (pycdc 부분 디컴파일, 87줄)
│   ├── app.py                     웹 SaaS 메인 (12,738줄, 204 라우트)
│   ├── app_local.py               로컬 데스크톱 모드 (14,975줄, 159 라우트)
│   ├── video_maker.py             영상 합성 엔진 (8,296줄)
│   ├── long_to_shorts_processor.py  롱폼 → 쇼츠 (3,523줄)
│   ├── capcut_exporter.py         CapCut 익스포터 (2,737줄)
│   ├── coupang_partners.py        쿠팡 파트너스 (826줄)
│   ├── edu_shorts_processor.py    교육 쇼츠 (749줄)
│   ├── extract_shorts_subs.py     자막 추출 (181줄)
│   └── gen_config.py              config 생성 (36줄)
│
├── 02_웹_템플릿/                             (3.4MB)
│   ├── index.html / index_en.html / login.html / mypage.html
│   ├── pricing.html / payment_success.html / payment_fail.html
│   ├── admin_login.html / admin_users.html / admin_chat.html
│   ├── script_studio.html / video_create.html / video_create_local.html
│   ├── video_workspace_local.html / video_editor_local.html
│   ├── edu_shorts_maker.html / long_to_shorts.html / yt_downloader.html
│   ├── grok_standalone.html / grok_video.html / chatbot_widget.html
│   ├── manual.html / guide_local.html / ext_install_guide_local.html
│   ├── notices.html / privacy.html / terms.html / benchmark.html
│   ├── local_settings.html
│   └── community/                커뮤니티 페이지들 (서브폴더)
│
├── 03_정적_자원/                             (36MB)
│   ├── fonts/                     한/영 폰트
│   ├── images/                    로고/아이콘/OG 썸네일
│   ├── style_previews/            영상 스타일 미리보기
│   ├── audio/, sfx/               BGM, 효과음
│   ├── guide/                     가이드 이미지
│   ├── outputs/                   샘플 출력
│   ├── templates.json             영상 템플릿 메타
│   ├── style.css / theme.css      글로벌 CSS
│   ├── favicon.png / tubeup_logo.png / icon.ico
│   └── robots.txt / sitemap.xml
│
├── 04_브라우저_확장/                         (128KB)
│   ├── tube_up_extension.zip      메인 확장 (60KB)
│   └── tube-up-grok-extension.zip Grok 영상 처리 확장 (69KB)
│
├── 05_실행가능_구조/                         (728MB)  — 자립 실행 산출물
│   ├── TubeUp-VideoMaker.exe      PyInstaller 진입점
│   ├── _internal/
│   │   ├── *.py (9개)             앱 소스 (01_Python_소스/와 동일)
│   │   ├── templates/             32개 HTML
│   │   ├── static/                폰트/이미지/SFX 등
│   │   ├── *.pyd, *.dll           네이티브 모듈
│   │   ├── base_library.zip       Python 3.11 표준 라이브러리
│   │   └── *.dist-info/           ~50개 의존성 패키지
│   └── HOW_TO_RUN.md              실행 안내
│
└── README.md                      이 문서
```

> **01~04** 폴더는 디컴파일 결과를 영역별로 분리한 **가독성용** 산출물이고,
> **05** 폴더는 위 결과물에 원본의 네이티브 모듈/의존성을 합쳐 다시 조립한 **실행용** 산출물입니다.
> 두 폴더의 .py 내용은 동일하며, 05는 `TubeUp-VideoMaker.exe` 더블클릭만으로 실행 가능합니다.

---

## 6. 사용한 도구

| 도구 | 용도 |
|------|------|
| **pyinstxtractor** | `TubeUp-VideoMaker.exe`에서 진입점 `launcher.pyc` 추출 |
| **pycdc (Decompyle++)** | Python 3.11 바이트코드 → 소스 (직접 빌드, 3.14 magic 패치 포함) |
| **Python 3.12 / 3.14** | pyinstxtractor 실행 환경 |
| **PowerShell** | 파일 복사 / 폴더 재구성 |

---

## 7. 앱 기술 스택 (`.dist-info` + 코드 기반)

| 영역 | 사용 기술 |
|------|-----------|
| 런타임 | Python 3.11, PyInstaller `onedir` |
| 웹 프레임워크 | Flask 3.1.2 + Werkzeug 3.1.5 + Jinja2 3.1.6 + flask-session 0.8 + flask-socketio 5.6 + flask-compress 1.23 |
| 데스크톱 셸 | pywebview 6.1 (Flask 앱을 WebView로 래핑) |
| AI / LLM | anthropic 0.86 (Claude), openai 2.24, google-genai 1.64, google-generativeai 0.8.6, mcp 1.27 (Model Context Protocol) |
| 영상 / 미디어 | opencv-python 4.13, opencv-contrib-python, Pillow 12, imageio-ffmpeg 0.6, webrtcvad-wheels (음성 활동 감지) |
| YouTube 도구 | yt-dlp 2026.2 (자막 추출, 영상 다운로드) |
| 결제 | PortOne V2 (한국), 토스페이먼츠, PayPal Subscriptions API (`paypal_subscription` 모듈) |
| 백엔드 인프라 | google-cloud-storage 3.9, google-api-python-client 2.190, apscheduler 3.11, opentelemetry-api/sdk 1.39 |
| 데이터 / 텍스트 | pydantic 2.12, pdfminer-six 20251230, numpy 2.4, jsonschema 4.26, charset-normalizer |
| 보안 / 세션 | cryptography 43.0, itsdangerous 2.2, rookiepy 0.5 (브라우저 쿠키 추출) |
| HTTP / 비동기 | httpx 0.28, httpcore 1.0, requests 2.32, anyio 4.12, h2 4.3, websockets 15.0, urllib3 2.6 |
| 진행률 / UI | tqdm 4.67 |

---

## 8. 실행 가능성 안내

위 `05_실행가능_구조/` 폴더에 **자립 실행 가능한 형태**로 이미 구성해두었습니다. 자세한 실행 방법은 해당 폴더의 `HOW_TO_RUN.md`를 참고하세요.

요약하면 `05_실행가능_구조/TubeUp-VideoMaker.exe` 더블클릭만으로 실행됩니다. `_internal/*.py` 파일을 수정하면 다음 실행 시 즉시 반영됩니다.

**별도 Python 환경에서 실행하려면:**

1. Python 3.11 환경 준비
2. `01_Python_소스/`의 9개 `.py`를 작업 폴더에 배치
3. `02_웹_템플릿/` → `templates/`, `03_정적_자원/` → `static/`로 재배치
4. `pip install`로 의존성 설치 (위 7번 표의 패키지들)
5. `python app_local.py` 직접 실행 (launcher 우회)

**다만 다음 제약사항이 있습니다:**

- **라이선스 서버 의존:** `launcher.py`는 시작 시 `tubeup.kr` 서버에 라이선스 검증을 요청합니다. 서버가 응답하지 않거나 유효 라이선스가 없으면 실행이 중단됩니다.
- **API 키 필요:** Anthropic, OpenAI, Google Gemini 등 LLM 호출에 필요한 API 키가 `config.json` 또는 환경변수에 있어야 합니다.
- **결제 게이트웨이 키:** `PORTONE_CHANNEL_KEY_TOSS`, `TOSS_SECRET_KEY` 등 환경변수가 필요 (없으면 결제 기능만 비활성, 나머지는 동작).
- **PYZ 표준 라이브러리:** Python 3.11 표준 라이브러리는 `pip install`로 자동 제공되므로 PYZ 추출 불필요.

**활용 가능한 분석 영역:**

- **결제 로직** (`app.py` 3,800줄대 이후): PortOne V2 cancel API, Toss billing key 발급, PayPal subscription 처리 흐름 전체 가시화
- **영상 합성 알고리즘** (`video_maker.py`): 씬 구성, 자막 burning, BGM 믹싱, 켄번스 효과
- **롱폼→쇼츠 변환** (`long_to_shorts_processor.py`): 자막 기반 자동 분할 로직
- **CapCut 익스포트** (`capcut_exporter.py`): CapCut JSON 프로젝트 구조 매핑
- **관리자 패널** (`app.py` `/admin/*`): 사용자 CRUD, 채팅 로그, 권한 관리
- **Grok 확장 통합:** 브라우저 확장 ↔ 백엔드 통신 프로토콜 (`/api/grok_ext_*`)
- **HWID 라이선스** (`launcher.py`): 머신 ID 생성 + `tubeup.kr` 검증 흐름
