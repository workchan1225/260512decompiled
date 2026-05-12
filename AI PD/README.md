# AI PD v2.0.33 디컴파일 작업 보고서

- **작업일:** 2026-05-12
- **대상:** `C:\Users\User\Desktop\ai-pd` (Electron 패키징 데스크톱 앱)

---

## 1. 작업 개요

AI PD는 **Electron 기반 데스크톱 앱**으로, **Node.js 메인 프로세스 + React 렌더러**로 구성된 AI 영상 제작 도구입니다. electron-builder로 패키징되어 `app.asar` 단일 아카이브 + `app.asar.unpacked` 네이티브 모듈 형태로 배포됩니다.

내부 코드는 `electron-vite` 기반으로 번들링되어, 메인/프리로드/렌더러가 각각 하나의 큰 JS 파일로 합쳐져 있는 구조입니다. 다행히 **메인 프로세스와 프리로드는 변수명·한국어 주석이 그대로 보존**되어 있어 가독성이 매우 높고, 렌더러만 변수명이 축약(minify)되어 있습니다.

이번 작업에서는 아래 과정을 통해 최대한의 소스코드를 복원했습니다.

1. `@electron/asar`로 `app.asar`(250MB)에서 전체 소스 트리 추출
2. `app.asar.unpacked/node_modules`에서 네이티브 바이너리(.node/.exe) 모듈 추출
3. 번들된 JS/CSS/HTML 파일을 `js-beautify`로 포맷팅
4. 패키지 메타(package.json, app-update.yml, logo.png) 원본 복사
5. 추출 결과를 영역별(메인/프리로드/렌더러/패키지/네이티브)로 재구성

---

## 2. 디컴파일 성공 항목

### [HIGH 품질] 메인 프로세스 — 총 2개 파일 (470KB → 13,485줄)

`electron-vite` 번들 결과로 단일 파일에 모든 로직이 합쳐져 있으나, **변수명·함수명·한국어 주석이 그대로 살아 있어** 원본 소스에 가까운 수준으로 읽힙니다.

- **`01_메인프로세스/index.js`** — 13,105줄 / 497KB
  - Electron 앱 초기화 (`BrowserWindow`, `session`, IPC)
  - **98개 IPC 핸들러** 등록:
    - `window:*` 윈도우 컨트롤 (3개)
    - `auth:*` 구글 OAuth 로그인 (5개)
    - `subscription:*` SaaS 구독/크레딧 관리 (16개)
    - `settings:*` 사용자 설정 / 테마 / LLM 선택 (8개)
    - `file:*` / `dialog:*` 파일 시스템 + 폴더/파일 다이얼로그
    - `youtube:*` 키워드 분석 / 영상 정보 / 업로드 / 자막 번역 (16개)
    - `image:*` AI 이미지 생성 (썸네일/씬/4컷/캐릭터 시트/캐릭터 부착) (6개)
    - `tts:*` 음성 합성, 프리뷰 캐시, 배치 생성 (5개)
    - `subtitle:translate` 자막 번역
    - `library:*` 에셋 라이브러리 (저장/조회/삭제) (5개)
    - `project:*` 프로젝트 CRUD + 이미지 마이그레이션 (7개)
    - `render:*` Remotion 영상 렌더링 + SRT + 프리미어 XML 내보내기 (7개)
    - `video:*` AI 비디오 생성 + 프롬프트 빌더 (5개)
    - `updater:*` 자동 업데이트 + 롤백 (7개)
    - `typography:*` 타이포그래피 템플릿 + Whisper 동기화 (5개)
    - `feedback:collectDiagnostics` 사용자 진단 수집
- **`01_메인프로세스/premiereXml.js`** — 380줄 / 13KB
  - Premiere Pro XML 시퀀스 익스포터 (FPS 25 고정)
  - Ken Burns 효과 모션 필터 빌더
- **`01_메인프로세스/integrity.dat`** — 120B (electron-vite 무결성 메타데이터)

### [HIGH 품질] 프리로드 스크립트 — 1개 파일 (489줄 / 24KB)

`contextBridge`로 렌더러에 노출되는 모든 IPC API의 명세서. 한국어 주석으로 각 API의 도입 날짜와 용도가 명시되어 있습니다.

- **`02_프리로드/index.mjs`**
  - `window` / `subscription` / `auth` / `settings` / `youtube` / `image` / `tts` / `subtitle` / `library` / `project` / `render` / `video` / `updater` / `typography` / `feedback` 네임스페이스
  - 보안 허용 채널 화이트리스트 (`auth:deepLinkToken`, `credits-updated`, `youtube:upload:progress`, `updater:status`, `render:progress`, `ai:segmentPromptProgress`, `tts:batchPreviewProgress`, `auth:suspended`, `typography:progress`, `typography:whisperProgress`)

### [MEDIUM 품질] 렌더러 (React + Vite) — 1개 번들 (1.27MB / 40,207줄)

Vite로 번들·민파이된 React 앱. 변수명은 축약된 상태(a, b, e, n2, k2 등)이지만 **JSX 구조, 라우팅, React Hooks 패턴, 상태 관리는 그대로 파악 가능**합니다.

- **`03_렌더러/index.html`** — 58줄
  - Korean lang, Content-Security-Policy 헤더, 한국어 주석 보존 (예: `[2026-04-24] script-src에 'unsafe-inline' 추가`)
- **`03_렌더러/assets/index.js`** — 40,207줄 / 1.3MB
  - React 18 + react-router (path 기반 라우팅)
  - 식별된 라우트: `/login`, `/thumbnail`, `/script`, `/media`, `/render`, `/upload`, `/settings`, `/subscription`, `/library`
  - 통합 라이브러리: Remotion Player, wavesurfer 등
- **`03_렌더러/assets/index.css`** — 5,714줄 / 99KB
  - Tailwind / 커스텀 컴포넌트 스타일
- **`03_렌더러/assets/`** 정적 자산 14개:
  - 썸네일 8장 (`2d-character`, `3d-character`, `character`, `classic-painting`, `japan-anime`, `paper-doll`, `realistic`, `sketch`, `stickman`)
  - 폰트 2개 (Pretendard Regular/SemiBold)
  - 로고 1장

### [데이터/메타] 원본 그대로 복사 — 3개

- **`04_패키지정보/package.json`** — 의존성 명세 (16개 직접 의존성)
- **`04_패키지정보/app-update.yml`** — electron-updater 설정 (provider: generic, url: `http://158.247.225.43/updates/`)
- **`04_패키지정보/logo.png`** — 앱 아이콘

### [네이티브 모듈] 원본 그대로 복사 — 11개 패키지 (770MB)

`app.asar.unpacked/node_modules` 전체. 네이티브 바이너리(.node)와 외부 실행 파일(.exe)을 포함하기 때문에 asar에 패킹되지 않고 별도로 배포됩니다.

- **`05_언팩된_네이티브/`**
  - `sharp` + `@img/sharp-win32-x64` — 이미지 처리 (libvips 바인딩, 1× .node)
  - `onnxruntime-node` — 온디바이스 ML 추론 (darwin/linux/win32 × arm64/x64 = 5× .node)
  - `@rspack/binding-win32-x64-msvc` — Rust 기반 번들러 바인딩 (1× .node)
  - `@esbuild/win32-x64` — esbuild 바이너리 (1× .exe)
  - `ffmpeg-static`, `ffprobe-static` — FFmpeg/FFprobe 바이너리 (1× ffmpeg.exe + 2× ffprobe.exe)
  - `@remotion/compositor-win32-x64-msvc` — Remotion 컴포지터 (ffmpeg/ffprobe/remotion.exe)
  - `@remotion/bundler`, `@huggingface/transformers`, `wavefile`, `remotion` 등 순수 JS 부속

---

## 3. 디컴파일 불가능 항목

### 네이티브 바이너리 — `.node` / `.exe` / `.dll`

| 항목 | 개수 | 비고 |
|------|------|------|
| `.node` (Node 네이티브 애드온) | 7 | sharp, onnxruntime, @rspack 등 — C/C++/Rust 컴파일 산출물 |
| `.exe` (외부 실행 파일) | 7 | ffmpeg, ffprobe, esbuild, remotion |
| Electron 런타임 DLL | 다수 | `ffmpeg.dll`, `libEGL.dll`, `libGLESv2.dll`, `vulkan-1.dll`, `vk_swiftshader.dll`, `d3dcompiler_47.dll`, `dxcompiler.dll`, `dxil.dll` 등 |
| `AI PD.exe` | 1 | Electron 런처 래퍼 (내부 JS는 이미 app.asar에서 추출 완료) |
| `Uninstall AI PD.exe` | 1 | NSIS 언인스톨러 |
| `elevate.exe` | 1 | electron-updater 권한 상승용 |

위 파일들은 IDA Pro, Ghidra 같은 전문 리버스 엔지니어링 도구가 필요하며, 복원하더라도 어셈블리/의사코드 수준입니다.

### Chromium / Electron 정적 자산

| 파일 | 설명 |
|------|------|
| `chrome_100_percent.pak`, `chrome_200_percent.pak`, `resources.pak` | Chromium 리소스 번들 |
| `icudtl.dat` | ICU 유니코드 데이터 |
| `snapshot_blob.bin`, `v8_context_snapshot.bin` | V8 엔진 초기 스냅샷 |
| `locales/*.pak` | 100+ 언어 리소스 팩 (af, am, ar, ..., zh-TW) |
| `resources/voice_previews/` | TTS 음성 미리듣기 샘플 (.m4a 등) |
| `LICENSES.chromium.html`, `LICENSE.electron.txt` | 라이선스 문서 |

> Chromium/Electron 표준 자산으로 디컴파일 대상이 아닙니다. 앱 실행 시 그대로 동봉되어 배포됩니다.

### 소스맵 (.map)

빌드 산출물에 **소스맵이 포함되어 있지 않습니다**. 따라서 원본 파일 단위(component/service별)로의 분리 복원은 불가능하며, 번들된 단일 파일 형태로만 복원됩니다.

---

## 4. 수치 요약

| 구분 | 파일 수 | 품질 | 비고 |
|------|---------|------|------|
| 메인 프로세스 JS 복원 | 2개 (13,485줄) | HIGH | 변수명·주석 보존 |
| 프리로드 JS 복원 | 1개 (489줄) | HIGH | IPC API 명세 그대로 |
| 렌더러 JS 복원 | 1개 (40,207줄) | MEDIUM | Vite minify, 구조는 파악 가능 |
| 렌더러 CSS/HTML 복원 | 2개 (5,772줄) | HIGH | 정상 포맷팅 |
| 정적 자산 복사 | 14개 | 원본 | JPG/PNG/TTF |
| 메타데이터 복사 | 3개 | 원본 | package.json, app-update.yml, logo.png |
| **디컴파일 성공 계** | **22개 파일** | | |
| 네이티브 모듈 동봉 | 11 패키지 (770MB) | 해당없음 | 실행에 필요 |
| `.node` (네이티브 애드온) | 7개 | 불가 | C/C++/Rust |
| `.exe` (외부 바이너리) | 7개 | 불가 | ffmpeg, esbuild 등 |
| Chromium .pak / DLL | 다수 | 해당없음 | Electron 런타임 |

- **JS 파일 기준 디컴파일 성공률:** 4 / 4 = **100%** (전량 처리)
- **이 중 HIGH 품질 비율:** 3 / 4 = **75%** (렌더러만 MEDIUM)

---

## 5. 결과물 폴더 구조

```
AI PD/                                       (1.9GB)
│
├── 01_메인프로세스/                         (497KB)  — 가독성 우선 분리본
│   ├── index.js                  Electron 메인 진입점 (13,105줄, IPC 98개)
│   ├── premiereXml.js            Premiere Pro XML 익스포터 (380줄)
│   └── integrity.dat             electron-vite 무결성 메타데이터
│
├── 02_프리로드/                             (24KB)
│   └── index.mjs                 contextBridge IPC API (489줄)
│
├── 03_렌더러/                               (6.9MB)
│   ├── index.html                CSP 헤더 + 한국어 루트 (58줄)
│   └── assets/
│       ├── index.js              React + Vite 번들 (40,207줄)
│       ├── index.css             Tailwind + 커스텀 (5,714줄)
│       ├── *.jpg                 스타일 썸네일 8장
│       ├── *.png                 로고 1장
│       └── *.ttf                 Pretendard 폰트 2개
│
├── 04_패키지정보/                           (25KB)
│   ├── package.json              v2.0.33, ESM, 의존성 16개
│   ├── app-update.yml            electron-updater 설정
│   └── logo.png                  앱 아이콘
│
├── 05_언팩된_네이티브/                      (770MB)
│   ├── @esbuild/                 esbuild.exe
│   ├── @huggingface/transformers
│   ├── @img/sharp-win32-x64      sharp 네이티브 (.node)
│   ├── @remotion/                Remotion 번들러 + 컴포지터
│   ├── @rspack/                  Rust 번들러 바인딩 (.node)
│   ├── ffmpeg-static/            ffmpeg.exe
│   ├── ffprobe-static/           ffprobe.exe (x64/ia32)
│   ├── onnxruntime-node/         5종 플랫폼 .node
│   ├── remotion/
│   ├── sharp/
│   └── wavefile/
│
├── 06_실행가능_구조/                        (1.1GB)  — 자립 실행 산출물
│   ├── package.json              원본 메타 그대로
│   ├── out/
│   │   ├── main/                 beautify된 메인 (원본 파일명 유지)
│   │   │   ├── index.js
│   │   │   ├── premiereXml-DrM0XYUM.js
│   │   │   └── integrity.dat
│   │   ├── preload/index.mjs
│   │   └── renderer/             beautify된 렌더러 + 정적 자산
│   │       ├── index.html
│   │       └── assets/{index-tR1OYr_V.js, index-CvdkkooA.css, *.jpg, *.png, *.ttf}
│   ├── node_modules/             asar 내부(272개) + unpacked 네이티브(11개) 병합
│   └── HOW_TO_RUN.md             실행 안내문
│
└── README.md                     이 문서
```

> **01~05** 폴더는 디컴파일 결과를 영역별로 분리한 **가독성용** 산출물이고,
> **06** 폴더는 위 결과물을 원본 폴더 구조에 맞춰 다시 조립한 **실행용** 산출물입니다.
> 두 폴더의 JS 내용은 동일(beautify된 동일 코드)하며, 06은 `electron .`만으로 실행 가능합니다.

---

## 6. 사용한 도구

| 도구 | 용도 |
|------|------|
| **@electron/asar** | `app.asar`에서 소스 트리 + node_modules 추출 |
| **js-beautify** | electron-vite/Vite로 번들된 JS/CSS/HTML 포맷팅 |
| **Node.js 24.13.1** | asar/beautify 실행 환경 |
| **PowerShell + Git Bash** | 파일 복사 / 구조 재구성 |

---

## 7. 앱 기술 스택 (복원된 코드 기준)

| 영역 | 사용 기술 |
|------|-----------|
| 데스크톱 셸 | Electron (`@electron/asar` 패키징), `electron-store`, `electron-updater` |
| 메인 프로세스 | Node.js ESM, `fluent-ffmpeg` + `ffmpeg-static`/`ffprobe-static`, `sharp` (이미지), `youtube-transcript`, `node-machine-id`, `isomorphic-dompurify` |
| 프론트엔드 | React + react-router, Vite 번들 |
| AI / ML | `@google/genai` (Gemini), `@huggingface/transformers`, `onnxruntime-node` (온디바이스 추론) |
| 영상 렌더 | `remotion` + `@remotion/bundler` + `@remotion/player` + `@remotion/renderer` + 네이티브 컴포지터 |
| 백엔드 연동 | `@supabase/supabase-js` (인증 + DB), 자체 SaaS 구독 API (URL은 코드 내 하드코딩) |
| 자동 업데이트 | electron-updater (provider: generic, `http://158.247.225.43/updates/`) |

---

## 8. 실행 가능성 안내

위 `06_실행가능_구조/` 폴더에 **자립 실행 가능한 형태**로 이미 구성해두었습니다. 자세한 실행 방법은 해당 폴더의 `HOW_TO_RUN.md`를 참고하세요.

요약하면:

```powershell
cd "06_실행가능_구조"
npm install electron --save-dev
npx electron .
```

다만 다음 사항으로 인해 **완전한 실행은 보장되지 않습니다**:

- 백엔드 SaaS 서버(`http://158.247.225.43`)의 인증/구독 API가 정상 동작해야 로그인·크레딧·생성 기능이 작동함
- 구글 OAuth 클라이언트 시크릿 등 일부 자격 증명이 코드에 하드코딩되어 있을 수 있음 (실제 사용 시 자격증명 변경 권장)
- 네이티브 모듈은 **Windows x64 전용** — macOS/Linux 환경에서는 `sharp`, `onnxruntime-node`, `@rspack/binding-*` 등을 해당 플랫폼용으로 재설치해야 함
- `out/main/integrity.dat`의 무결성 해시는 beautify된 JS와 불일치 가능 (일반적으로 Electron 런타임이 강제하지 않음)
