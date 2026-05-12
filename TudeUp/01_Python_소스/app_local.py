"""
TubeUp 로컬 영상 생성기 - Flask 앱
───────────────────────────────────
launcher.py 가 이 모듈을 import 한 뒤 아래 전역변수를 주입합니다:
    GEMINI_API_KEY : str
    USER_EMAIL     : str
    CONFIG_PATH    : str
"""

import sys
import os
import uuid
import json
import time
import traceback
import threading
from datetime import datetime
from flask import Flask, render_template, request, jsonify, send_from_directory, redirect, url_for, make_response

# ── 경로 ──────────────────────────────────────────────────────────────────
if getattr(sys, 'frozen', False):
    BASE_DIR = sys._MEIPASS          # PyInstaller 압축 해제 경로
    APP_DIR  = os.path.dirname(sys.executable)
    # [data-dir-isolation] launcher.py 가 결정한 영속 데이터 폴더 사용. APP_DIR(이동 가능한 exe 자리)
    # 대신 DATA_DIR 에 logs/static/완성물 을 모음. 환경변수 미설정시 APP_DIR 폴백.
    _env_dd = os.environ.get('TUBEUP_DATA_DIR', '').strip()
    DATA_DIR = _env_dd if (_env_dd and os.path.isdir(_env_dd)) else APP_DIR
    LOG_DIR  = os.path.join(DATA_DIR, 'logs')
    os.makedirs(LOG_DIR, exist_ok=True)
    # frozen: 템플릿/스태틱은 sys._MEIPASS 안에 번들됨
    _template_dir = os.path.join(BASE_DIR, 'templates')
    _static_dir   = os.path.join(BASE_DIR, 'static')

    # ─── 시작 시 templates 경로 디버그 로그 ─────────────────────────────────
    try:
        _dbg_path = os.path.join(LOG_DIR, 'template_debug.log')
        _tmpl_exists = os.path.exists(_template_dir)
        _files = sorted(os.listdir(_template_dir)) if _tmpl_exists else []
        _vcl_ok = 'video_create_local.html' in _files
        from datetime import datetime as _dt
        with open(_dbg_path, 'a', encoding='utf-8') as _dbg_f:
            _dbg_f.write(f"[{_dt.now().isoformat()}]\n")
            _dbg_f.write(f"  _MEIPASS    = {BASE_DIR}\n")
            _dbg_f.write(f"  template_dir= {_template_dir}\n")
            _dbg_f.write(f"  dir_exists  = {_tmpl_exists}\n")
            _dbg_f.write(f"  vcl.html OK = {_vcl_ok}\n")
            _dbg_f.write(f"  files       = {_files}\n\n")
    except Exception as _dbg_e:
        try:
            with open(os.path.join(LOG_DIR, 'template_debug.log'), 'a') as _f2:
                _f2.write(f"DEBUG ERR: {_dbg_e}\n")
        except Exception:
            pass
    # ────────────────────────────────────────────────────────────────────────
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    APP_DIR  = os.path.dirname(BASE_DIR)   # local_app/ 의 부모 = 프로젝트 루트
    DATA_DIR = APP_DIR  # [data-dir-isolation] 개발 모드는 분리 없음 (DATA_DIR == APP_DIR)
    LOG_DIR  = os.path.join(DATA_DIR, 'logs')
    os.makedirs(LOG_DIR, exist_ok=True)
    # 개발: 프로젝트 루트의 templates/static 사용
    _template_dir = os.path.join(APP_DIR, 'templates')
    _static_dir   = os.path.join(APP_DIR, 'static')

# 프로젝트 루트를 sys.path 에 추가 (video_maker 등 import)
if APP_DIR not in sys.path:
    sys.path.insert(0, APP_DIR)
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

# video_maker는 import 시점이 아닌 첫 영상 생성 요청 시 lazy import
# 이유: PIL, ffmpeg, openai, genai 등 무거운 라이브러리를 앱 시작 시 로딩하면
#       Flask 서버 준비까지 30초+ 소요 → ERR_CONNECTION_RESET 발생
_video_maker_module = None

def _get_video_maker():
    """video_maker 모듈을 첫 호출 시에만 import (lazy loading)"""
    global _video_maker_module
    if _video_maker_module is None:
        import video_maker as _vm
        _video_maker_module = _vm
    return _video_maker_module

# ── Flask 앱 초기화 ────────────────────────────────────────────────────────
app = Flask(
    __name__,
    template_folder=_template_dir,
    static_folder=_static_dir,
)
app.secret_key = 'local-tubeup-secret-do-not-expose'
app.config['MAX_CONTENT_LENGTH'] = 500 * 1024 * 1024  # 500MB (Grok 영상 업로드용)

# ── HTML 캐시 방지 (WebView가 항상 최신 HTML 로드) ─────────────────────
@app.after_request
def _no_cache_html(response):
    if response.content_type and 'text/html' in response.content_type:
        response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'
    return response


# [v7.9.3] Backspace 로 webview 뒤로가기 → LOADING_HTML 노출 사고 차단.
#   Why: 이전엔 launcher.py 에서 pywebview events.loaded 훅으로 주입했는데, events.loaded 가
#         첫 로드 때만 fire 하는 케이스가 있어 Flask 페이지 navigate 후 가드가 안 박힘.
#         결과: 사용자 PC 에선 백스페이스 여전히 뒤로가기 작동 → 보고됨.
#   How: Flask 가 내보내는 모든 text/html 응답의 </body> 직전에 keydown 가드 자동 주입.
#         InGet/POST/AJAX 모든 라우트가 이 훅을 통과하므로 누락 없음. INPUT/TEXTAREA/contentEditable 안에선
#         정상 동작 (글자 삭제 영향 X).
@app.after_request
def _inject_backspace_guard(response):
    try:
        if response.content_type and 'text/html' in response.content_type and response.direct_passthrough is False:
            data = response.get_data(as_text=True)
            if data and '</body>' in data and '__tubeup_backspace_guarded' not in data:
                _guard_script = (
                    '<script>(function(){'
                    'if(window.__tubeup_backspace_guarded)return;'
                    'window.__tubeup_backspace_guarded=true;'
                    "document.addEventListener('keydown',function(e){"
                    "if(e.key!=='Backspace'&&e.keyCode!==8)return;"
                    'var t=e.target||{};'
                    "var tag=(t.tagName||'').toUpperCase();"
                    "var editable=(tag==='INPUT'||tag==='TEXTAREA'||t.isContentEditable===true);"
                    'if(!editable)e.preventDefault();'
                    '},true);'
                    '})();</script>'
                )
                data = data.replace('</body>', _guard_script + '</body>', 1)
                response.set_data(data)
    except Exception:
        pass
    return response

@app.errorhandler(Exception)
def _handle_unhandled_exception(e):
    import traceback as _tb
    _full_tb = _tb.format_exc()
    app.logger.error(f'[unhandled] {e}\n{_full_tb}')
    # [crash-report] 서버에 자동 보고 (실패 무시) — sys.excepthook 이 못 잡는 Flask 핸들러 에러 캐치
    try:
        from werkzeug.exceptions import HTTPException
        # 4xx 같은 의도적 HTTP 에러는 보고 안 함 (404 등 노이즈)
        if not isinstance(e, HTTPException):
            _send_crash_report_to_server(
                report_type='flask_handler',
                error_class=type(e).__name__,
                error_msg=str(e),
                tb_str=_full_tb,
                extra={'route': str(getattr(request, 'path', '')), 'method': str(getattr(request, 'method', ''))},
            )
    except Exception:
        pass
    return jsonify({'success': False, 'error': str(e)}), 500


# [crash-report] launcher.py 의 _report_crash 와 동일 동작 — 모듈 단독으로도 호출 가능하게 복제.
#   Why: Flask 가 background thread 에서 돌고 launcher 와 다른 모듈 네임스페이스라
#        _report_crash 직접 import 어려움. 동일한 endpoint 로 POST 만 하면 OK.
def _send_crash_report_to_server(report_type: str, error_class: str = '', error_msg: str = '',
                                 tb_str: str = '', task_id: str = '', extra: dict = None) -> None:
    try:
        import requests as _rq, threading as _th_cr, sys as _sys_cr, platform as _plat_cr, json as _json_cr, os as _os_cr
        # 사용자 이메일 — 모듈 전역 USER_EMAIL 우선, 없으면 config.json 에서
        _email = USER_EMAIL or ''
        if not _email and CONFIG_PATH and _os_cr.path.exists(CONFIG_PATH):
            try:
                with open(CONFIG_PATH, 'r', encoding='utf-8') as _cf:
                    _email = _json_cr.load(_cf).get('user_email', '')
            except Exception:
                pass
        payload = {
            'type':        str(report_type)[:100],
            'error_class': str(error_class)[:100],
            'error_msg':   str(error_msg)[:500],
            'traceback':   str(tb_str)[-3000:],
            'app_version': str(APP_VERSION)[:32],
            'platform':    str(_sys_cr.platform)[:32],
            'os_version':  str(_plat_cr.platform())[:128],
            'user_email':  str(_email)[:128],
            'task_id':     str(task_id)[:64],
            'extra':       (extra if isinstance(extra, dict) else {}),
        }
        def _send():
            try:
                _rq.post('https://tubeup.kr/api/crash_report', json=payload, timeout=5)
            except Exception:
                pass
        _th_cr.Thread(target=_send, daemon=True).start()
    except Exception:
        pass

# ── Launcher 가 주입하는 전역 상태 ─────────────────────────────────────────
GEMINI_API_KEY        = ''   # config.json 에서 로드
ELEVENLABS_API_KEY    = ''   # config.json 에서 로드 (선택적)
CLAUDE_API_KEY        = ''   # config.json 에서 로드 (선택적)
COUPANG_ACCESS_KEY    = ''   # config.json 에서 로드 (선택적, 상품 소개 하이라이트 모드용)
COUPANG_SECRET_KEY    = ''   # config.json 에서 로드 (선택적, 상품 소개 하이라이트 모드용)
WHISK_SESSION_COOKIE  = ''   # config.json 에서 로드 (Whisk 로그인 세션) — [DEPRECATED] Whisk 서비스 종료. Flow가 동일 쿠키 재사용
FLOW_PROJECT_ID       = ''   # config.json 에서 로드 (Google Flow 프로젝트 UUID — Whisk 세션 쿠키 재사용)
AWS_POLLY_ACCESS_KEY  = ''   # config.json 에서 로드 (시스템 키)
AWS_POLLY_SECRET_KEY  = ''   # config.json 에서 로드 (시스템 키)
AWS_POLLY_REGION      = 'ap-northeast-2'  # Seoul
USER_EMAIL            = ''
USER_NAME             = ''   # 이메일 앞부분 (@ 앞)
USER_PLAN             = 'creator'  # 서버에서 가져온 플랜
USER_REMAINING_DAYS   = 0          # 남은 구독 일수
CONFIG_PATH           = ''
APP_VERSION           = ''         # launcher.py 가 주입

# ── 파일 락 ───────────────────────────────────────────────────────────────
_file_lock = threading.Lock()

# ── Whisk WebView2 인증 창 ─────────────────────────────────────────────────
_whisk_auth_window = None

# ── Grok 확장 프로그램 상태 ────────────────────────────────────────────────
grok_ext_queue_store = []
grok_ext_stop_flag   = False

# [Step D v4.6.0] Grok 이미지 생성 큐 — 비디오 큐와 분리 (확장이 이미지용으로 별도 폴링)
grok_ext_image_queue_store = []
_grok_ext_image_lock = threading.Lock()
grok_ext_alert       = {'alert_type': 'none', 'message': '', 'timestamp': 0}

# ── 확장프로그램 자동 업데이트 리로드 플래그 ─────────────────────────────────
ext_reload_pending = False
ext_update_message = ''  # 업데이트 완료 시 UI 알림 메시지

# ── Grok 확장프로그램 마지막 폴링 시간 (활성 여부 확인용) ────────────────
import time as _time
_grok_ext_last_poll = 0.0  # 확장프로그램이 마지막으로 폴링한 시간

# ── Grok 확장프로그램 버전 추적 (UI 배지 표시용) ────────────────────────
# 확장이 ext_check_reload poll 시 ?v=<버전> 으로 보고 → 아래에 저장
_grok_ext_version = ''       # 확장프로그램이 보고한 최근 버전 (예: '1.3.0')
_grok_ext_version_seen_at = 0.0  # 마지막 보고 시각

# ── [최적화] Flask 시작 후 video_maker 백그라운드 사전 로딩 ────────────────
# 이유: video_maker import 시 PIL/ffmpeg/openai/genai 등 무거운 모듈이 로딩됨
# 사용자가 메뉴 탐색하는 동안 백그라운드에서 미리 import → 영상 생성 시 지연 0초
def _preload_video_maker():
    """Flask 시작 2초 후 video_maker를 백그라운드에서 미리 import."""
    _time.sleep(2)  # Flask가 안정화된 후 시작
    try:
        _get_video_maker()
    except Exception:
        pass  # 실패해도 나중에 실제 사용 시 재시도됨

threading.Thread(target=_preload_video_maker, daemon=True).start()

def _ping_cloud_active():
    """60초마다 tubeup.kr에 로컬앱 접속 중임을 알림 (관리자 실시간 집계용)."""
    import requests as _req
    while True:
        try:
            if USER_EMAIL:
                with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
                    secret = json.load(f).get('scheduler_secret', '')
                if secret:
                    _req.post(
                        'https://tubeup.kr/api/ping-local',
                        json={'token': secret, 'email': USER_EMAIL},
                        timeout=5
                    )
        except Exception:
            pass
        import time as _time_mod
        _time_mod.sleep(300)

threading.Thread(target=_ping_cloud_active, daemon=True).start()

# ── 헬퍼: 에러 로그 ───────────────────────────────────────────────────────
def _log_error(msg, tb=''):
    log_path = os.path.join(LOG_DIR, 'local_errors.log')
    try:
        with open(log_path, 'a', encoding='utf-8') as f:
            f.write(f"\n{'='*50}\n[{datetime.now().isoformat()}] {msg}\n{tb}\n")
    except Exception:
        pass
    print(f"[ERROR] {msg}")

def _log(msg):
    """일반 정보 로그 - flask_error.log에 기록"""
    try:
        log_path = os.path.join(LOG_DIR, 'flask_error.log')
        with open(log_path, 'a', encoding='utf-8') as f:
            f.write(f"[{datetime.now().isoformat()}] {msg}\n")
    except Exception:
        pass
    print(f"[INFO] {msg}")

def _log_charref(msg):
    """[근본원인 진단] 캐릭터/화풍 레퍼런스 데이터 흐름 추적 전용 로그.
    위치: dist/logs/char_ref_diag.log (또는 dev 모드: logs/char_ref_diag.log)
    init/save/run/load 모든 시점의 character_ref / character_keywords / style_ref 길이 기록"""
    try:
        log_path = os.path.join(LOG_DIR, 'char_ref_diag.log')
        with open(log_path, 'a', encoding='utf-8') as f:
            f.write(f"[{datetime.now().isoformat()}] {msg}\n")
    except Exception:
        pass
    print(f"[CHARREF] {msg}")

def _log_script(msg):
    """대본 스튜디오 전용 로그 - logs/script_studio.log에 기록"""
    try:
        log_path = os.path.join(LOG_DIR, 'script_studio.log')
        with open(log_path, 'a', encoding='utf-8') as f:
            f.write(f"[{datetime.now().isoformat()}] {msg}\n")
    except Exception:
        pass
    print(f"[SCRIPT] {msg}")

# ── 헬퍼: task 폴더 정리 ──────────────────────────────────────────────────
def cleanup_old_task_folders(keep=2):
    """static/outputs 폴더에서 오래된 task 폴더를 정리 (최근 N개 유지)."""
    outputs_dir = os.path.join(DATA_DIR, 'static', 'outputs')
    if not os.path.exists(outputs_dir):
        return
    try:
        folders = [(f, os.path.getmtime(os.path.join(outputs_dir, f)))
                   for f in os.listdir(outputs_dir)
                   if os.path.isdir(os.path.join(outputs_dir, f))]
        folders.sort(key=lambda x: x[1], reverse=True)
        for folder, _ in folders[keep:]:
            import shutil
            shutil.rmtree(os.path.join(outputs_dir, folder), ignore_errors=True)
    except Exception as e:
        print(f"[cleanup] {e}")

# ═══════════════════════════════════════════════════════════
# ── PAGES ───────────────────────────────────────────────────
# ═══════════════════════════════════════════════════════════

@app.route('/api/tubeup-ping')
def api_tubeup_ping():
    """크롬 확장프로그램이 포트 자동탐색 시 사용하는 엔드포인트.
    7071~7080 범위에서 이 응답을 찾으면 해당 포트를 TubeUp 서버로 인식.
    """
    from flask import jsonify as _j
    return _j({'ok': True, 'service': 'tubeup', 'version': APP_VERSION})


@app.route('/version')
def api_version():
    """크롬 확장프로그램 popup.js checkServerConnection()이 사용하는 엔드포인트."""
    from flask import jsonify as _j
    return _j({'status': 'ok', 'version': APP_VERSION, 'service': 'tubeup'})


# ═══════════════════════════════════════════════════════════
# ── Grok 이미지 생성 정찰(Phase 0) ──────────────────────────
# [Phase0] 목적: 그록에서 이미지 생성 시 어떤 URL 패턴·DOM·응답이 오는지 파악.
# 확장프로그램이 일괄로 POST → JSONL 라인 단위로 logs/grok_image_probe_<session>.jsonl 에 적재.
# 나중에 분석해서 inject_interceptor.js 의 IMAGE_URL_PATTERNS 와 content.js 의 셀렉터를 결정.
# ═══════════════════════════════════════════════════════════

_grok_probe_lock = threading.Lock()

def _grok_probe_path(session_id: str) -> str:
    safe = ''.join(c for c in (session_id or 'default') if c.isalnum() or c in ('-', '_'))[:40] or 'default'
    return os.path.join(LOG_DIR, f'grok_image_probe_{safe}.jsonl')

@app.route('/api/grok_probe_log', methods=['POST', 'OPTIONS'])
def api_grok_probe_log():
    """확장프로그램 inject_probe.js/content.js 가 보내는 이벤트를 JSONL 로 누적 기록.
    요청 body: {session: "<id>", events: [{t, kind, ...payload}, ...]}
    kind 종류: 'fetch', 'xhr', 'img', 'dom_click', 'mark'
    """
    if request.method == 'OPTIONS':
        resp = jsonify({'ok': True})
        resp.headers['Access-Control-Allow-Origin'] = '*'
        resp.headers['Access-Control-Allow-Methods'] = 'POST, OPTIONS'
        resp.headers['Access-Control-Allow-Headers'] = 'Content-Type'
        return resp
    try:
        data = request.get_json(silent=True) or {}
        session_id = str(data.get('session') or 'default')
        events = data.get('events') or []
        if not isinstance(events, list):
            events = [events]
        path = _grok_probe_path(session_id)
        with _grok_probe_lock:
            with open(path, 'a', encoding='utf-8') as f:
                for ev in events:
                    try:
                        f.write(json.dumps(ev, ensure_ascii=False) + '\n')
                    except Exception:
                        # 개별 이벤트 직렬화 실패는 무시 (정찰용이므로 best-effort)
                        pass
        resp = jsonify({'ok': True, 'count': len(events), 'path': path})
        resp.headers['Access-Control-Allow-Origin'] = '*'
        return resp
    except Exception as e:
        _log_error(f"[grok_probe_log] 실패: {e}")
        resp = jsonify({'ok': False, 'error': str(e)}), 500
        return resp

@app.route('/api/grok_probe_summary', methods=['GET'])
def api_grok_probe_summary():
    """현재 저장된 probe 세션 목록과 이벤트 수 반환 (디버깅용)."""
    try:
        sessions = []
        for fn in os.listdir(LOG_DIR):
            if fn.startswith('grok_image_probe_') and fn.endswith('.jsonl'):
                full = os.path.join(LOG_DIR, fn)
                try:
                    with open(full, 'r', encoding='utf-8') as f:
                        n = sum(1 for _ in f)
                except Exception:
                    n = -1
                sessions.append({
                    'file': fn,
                    'session': fn[len('grok_image_probe_'):-len('.jsonl')],
                    'events': n,
                    'size': os.path.getsize(full),
                    'mtime': int(os.path.getmtime(full)),
                })
        sessions.sort(key=lambda s: s['mtime'], reverse=True)
        resp = jsonify({'ok': True, 'sessions': sessions, 'log_dir': LOG_DIR})
        resp.headers['Access-Control-Allow-Origin'] = '*'
        return resp
    except Exception as e:
        return jsonify({'ok': False, 'error': str(e)}), 500


@app.route('/')
def index():
    return redirect_to_video_create()

def redirect_to_video_create():
    from flask import redirect
    return redirect('/video_create')

@app.route('/video_create')
def video_create():
    """로컬 앱: /video_create = 영상 생성 폼 전용 페이지 (video_create_local.html)
    웹: /video_create = 다운로드 페이지 (app.py의 video_create.html)
    """
    try:
        plan_label = '크리에이터' if USER_PLAN == 'creator' else ('크리에이터 체험' if USER_PLAN == 'trial' else '프리미엄')
        return render_template('video_create_local.html',
            user_info={'email': USER_EMAIL, 'name': USER_NAME},
            saved_api_key=GEMINI_API_KEY,
            remaining_days=USER_REMAINING_DAYS,
            plan_info={'plan': USER_PLAN, 'label': plan_label},
            is_creator=True,
            is_local=True,
            app_version=APP_VERSION
        )
    except Exception as _e:
        _tb = traceback.format_exc()
        _err_path = os.path.join(LOG_DIR, 'local_errors.log')
        try:
            with open(_err_path, 'a', encoding='utf-8') as _f:
                _f.write(f"[{datetime.now().isoformat()}] /video_create 500 ERROR:\n{_tb}\n")
        except Exception:
            pass
        raise  # re-raise → Flask 500 응답

@app.route('/script_studio')
def script_studio():
    """고품질 대본 스튜디오 페이지.
    [고품질 통합] embed=1 쿼리 파라미터가 없으면 video_create 위자드로 리다이렉트.
    이유: 사이드바 메뉴에서 삭제됐지만 북마크/직접 URL 입력 대비.
          video_create 의 Step 1 '고품질 대본 생성 Pro' 탭에서 iframe 으로 임베드(embed=1)되어 호출됨.
    """
    if request.args.get('embed') != '1':
        return redirect(url_for('video_create') + '?studio=1')
    plan_label = '크리에이터' if USER_PLAN == 'creator' else '프리미엄'
    return render_template('script_studio.html',
        user_info={'email': USER_EMAIL, 'name': USER_NAME},
        saved_api_key=GEMINI_API_KEY,
        remaining_days=USER_REMAINING_DAYS,
        plan_info={'plan': USER_PLAN, 'label': plan_label},
        is_creator=True,
        is_local=True,
        app_version=APP_VERSION
    )

# [편집모달] 롱폼→숏폼 산출물(`~/Downloads/TubeUp_Downloads/long_to_shorts/`) 을 브라우저에서
# 재생/편집할 수 있도록 download_dir 절대경로 ↔ /long_shorts_files/<basename> URL 매핑.
# Why: cropped_video_path 는 static/outputs/ 가 아닌 download_dir 에 떨어지므로 기본 정적 라우트로
#      서빙 안 됨. 별도 경량 라우트로 노출 (Range 지원 → HTML5 video 시킹 OK).
def _lsp_download_dir():
    return os.path.join(os.path.expanduser('~'), 'Downloads', 'TubeUp_Downloads', 'long_to_shorts')

def _lsp_disk_to_url(disk_path: str) -> str:
    """download_dir 안 파일이면 /long_shorts_files/<basename> URL 반환. 아니면 빈 문자열."""
    if not disk_path or not isinstance(disk_path, str):
        return ''
    try:
        base = os.path.basename(disk_path)
        if not base:
            return ''
        # download_dir 하위 파일이라고 가정 (cropped_video_path 는 모두 평면 구조)
        return f'/long_shorts_files/{base}'
    except Exception:
        return ''

# [v7.4.8] 롱폼→숏폼 자동 변환 라우트 - 이전엔 stale fork(app_local_v711.py)에만 등록되어
# 사이드바 클릭 시 404 발생. canonical 빌드 진입점인 본 파일로 이식.
@app.route('/long_to_shorts')
def long_to_shorts():
    """롱폼 -> 숏폼 변환기 페이지"""
    plan_label = '크리에이터' if USER_PLAN == 'creator' else '프리미엄'
    return render_template('long_to_shorts.html',
        user_info={'email': USER_EMAIL, 'name': USER_NAME},
        remaining_days=USER_REMAINING_DAYS,
        plan_info={'plan': USER_PLAN, 'label': plan_label},
        is_local=True,
        app_version=APP_VERSION
    )

@app.route('/api/long_to_shorts/upload', methods=['POST'])
def api_long_to_shorts_upload():
    """롱폼 -> 숏폼 변환기: 로컬 비디오 파일 업로드"""
    try:
        if 'video' not in request.files:
            return jsonify({'success': False, 'error': '영상 파일이 첨부되지 않았습니다.'})
        f = request.files['video']
        if not f or not f.filename:
            return jsonify({'success': False, 'error': '파일명이 비어 있습니다.'})

        import hashlib
        f.stream.seek(0)
        head = f.stream.read(1024 * 1024)
        f.stream.seek(0, 2)
        total_size = f.stream.tell()
        f.stream.seek(0)

        h = hashlib.md5()
        h.update(head)
        h.update(str(total_size).encode())
        cache_key = 'ls_' + h.hexdigest()[:12]

        cache_dir = os.path.join(DATA_DIR, 'static', 'outputs', '_long_shorts_cache', cache_key)
        os.makedirs(cache_dir, exist_ok=True)

        ext = os.path.splitext(f.filename)[1].lower()
        video_path = os.path.join(cache_dir, f'original{ext}')
        if not os.path.exists(video_path):
            f.save(video_path)

        return jsonify({'success': True, 'cache_key': cache_key})
    except Exception as e:
        import traceback
        _log_error(f'[/api/long_to_shorts/upload] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/process_long_to_short')
def api_process_long_to_short():
    """롱폼 -> 숏폼 SSE 파이프라인 (center / fit / smart / raw 크롭 분기)"""
    from flask import Response
    url = request.args.get('url', '').strip()
    cache_key = request.args.get('cache_key', '').strip()
    crop_mode = request.args.get('crop_mode', 'center').strip()
    # [v7.10.0] 결과 영상 비율 — 9:16 (default), 1:1, 2:3, 3:4 만 허용. 그 외는 9:16 으로 클램프.
    aspect_ratio = (request.args.get('aspect_ratio', '9:16') or '9:16').strip()
    if aspect_ratio not in ('9:16', '1:1', '2:3', '3:4'):
        aspect_ratio = '9:16'
    # [v7.4.8] 영상생성기와 동일한 자막 글자수 설정 - localStorage 'tubeup_subtitle_max_chars_shorts' 값 전달
    try:
        max_chars = int(request.args.get('max_chars', '8'))
    except ValueError:
        max_chars = 8
    max_chars = max(4, min(15, max_chars))  # 범위 클램프

    # [v7.4.8] 무음 자동 컷 옵션 - jump_cut=on/off + 민감도(약/보통/강)
    jump_cut = request.args.get('jump_cut', '0') in ('1', 'true', 'on')
    sensitivity = request.args.get('jc_sensitivity', 'medium').strip().lower()

    # [v7.4.8] 수동 후보 선택 모드 (Stage 1 종료 시 candidates_ready 이벤트 반환)
    manual_select = request.args.get('manual_select', '0') in ('1', 'true', 'on')
    # [v4.7.2] 상품 소개 하이라이트 모드 - Pass 1 이 상품 언급 구간을 찾고 product_name 추출
    product_mode = request.args.get('product_mode', '0') in ('1', 'true', 'on')
    # [v4.7.7] 편집 모드 - single (기존, 한 구간 통째) / single_idea (한 구간 + 편집 아이디어 trim)
    # multi 모드 (여러 부분 합치기) 는 컨텍스트 끊김 / 매력 부족 사유로 제거됨.
    # 구 클라이언트가 edit_mode=multi 보내도 single 로 폴백 (조용히 무시).
    edit_mode = request.args.get('edit_mode', 'single').strip().lower()
    if edit_mode not in ('single', 'single_idea'):
        edit_mode = 'single'
    # [v4.7.7] single_idea 강제 manual_select 제거 - 사용자가 "후보 직접 선택" 체크 안 하면
    # AI 가 첫 후보 자동 선택해서 sub_segments 자동 적용. 일관성 유지 (단일 통째와 동일 UX).

    # [v7.4.8] Stage 2 진입 - 사용자가 후보를 골라서 다시 호출. cache 에서 영상/오디오 재사용.
    # 다중 선택 지원: chosen_starts/chosen_ends 콤마 구분. 각각 별도 CapCut 프로젝트 생성.
    stage2_task_id = request.args.get('stage2_task_id', '').strip() or None
    chosen_starts_str = request.args.get('chosen_starts', '').strip()
    chosen_ends_str = request.args.get('chosen_ends', '').strip()
    # 하위호환: 단일 chosen_start/chosen_end 도 받음
    if not chosen_starts_str:
        chosen_starts_str = request.args.get('chosen_start', '').strip()
    if not chosen_ends_str:
        chosen_ends_str = request.args.get('chosen_end', '').strip()

    chosen_segments = []  # [(start, end), ...]
    try:
        if chosen_starts_str and chosen_ends_str:
            starts = [float(s) for s in chosen_starts_str.split(',') if s.strip()]
            ends = [float(e) for e in chosen_ends_str.split(',') if e.strip()]
            chosen_segments = list(zip(starts, ends))
    except ValueError:
        chosen_segments = []

    # [v4.7.7] chosen_sub_segments_list - 각 chosen_segment 에 대응하는 sub_segments 리스트.
    # JSON 형식: [[[s1,e1],[s2,e2],...], [[s1,e1],...], ...] (chosen_segments 와 인덱스 매칭).
    # 빈 sub_segments 면 해당 chosen_segment 는 단일 구간으로 처리 (기존 동작).
    chosen_sub_segments_list = []
    _sub_segs_str = request.args.get('chosen_sub_segments', '').strip()
    if _sub_segs_str:
        try:
            _parsed = json.loads(_sub_segs_str)
            if isinstance(_parsed, list):
                for _per_cand in _parsed:
                    _norm_subs = []
                    if isinstance(_per_cand, list):
                        for _ss in _per_cand:
                            if isinstance(_ss, (list, tuple)) and len(_ss) == 2:
                                try:
                                    _norm_subs.append((float(_ss[0]), float(_ss[1])))
                                except (TypeError, ValueError):
                                    pass
                    chosen_sub_segments_list.append(_norm_subs)
        except (ValueError, json.JSONDecodeError):
            chosen_sub_segments_list = []
    # 민감도 → (threshold_db, min_silence_duration) 매핑
    _sens_map = {
        'soft':   (-35, 0.8),  # 약하게 - 0.8초 이상 무음만 자름
        'medium': (-30, 0.5),  # 보통
        'strong': (-25, 0.3),  # 강하게 - 짧은 무음도 자름
    }
    silence_threshold_db, min_silence_duration = _sens_map.get(sensitivity, _sens_map['medium'])

    file_path = None
    if cache_key:
        cache_dir = os.path.join(DATA_DIR, 'static', 'outputs', '_long_shorts_cache', cache_key)
        if os.path.isdir(cache_dir):
            for fname in os.listdir(cache_dir):
                if fname.startswith('original'):
                    file_path = os.path.join(cache_dir, fname)
                    break

    def generate():
        import json
        try:
            import long_to_shorts_processor as lsp

            # [v7.4.8] Stage 2 다중 segment 모드: 사용자가 N개(1~3개) 후보 선택 → 각각 별도 capcut 생성.
            if stage2_task_id and chosen_segments:
                drafts = []
                total = len(chosen_segments)
                for i, (s, e) in enumerate(chosen_segments):
                    yield f"data: {json.dumps({'status': 'segment_start', 'current': i+1, 'total': total, 'segment_range': [s, e]})}\n\n"
                    # [v4.7.7] 이 후보의 sub_segments 가 있으면 process_video_generator 에 전달.
                    _sub_segs_for_cand = chosen_sub_segments_list[i] if i < len(chosen_sub_segments_list) else []
                    for step_event in lsp.process_video_generator(
                        url, GEMINI_API_KEY,
                        file_path=file_path, crop_mode=crop_mode, aspect_ratio=aspect_ratio, max_chars=max_chars,
                        jump_cut=jump_cut,
                        silence_threshold_db=silence_threshold_db,
                        min_silence_duration=min_silence_duration,
                        manual_select=False,
                        stage2_task_id=stage2_task_id,
                        chosen_start=s,
                        chosen_end=e,
                        segment_suffix=f'seg{i+1}',  # [v7.4.8] 각 segment 별 독립 출력 경로/프로젝트
                        product_mode=product_mode,
                        edit_mode=edit_mode,
                        chosen_sub_segments=_sub_segs_for_cand if _sub_segs_for_cand else None,
                    ):
                        # 각 segment 의 'completed' 는 segment_done 으로 번역. 그 외는 segment 컨텍스트 추가하여 그대로 전달.
                        if step_event.get('status') == 'completed':
                            # [pass2-pro] 타이밍 확인 UI 용 - 각 segment 의 subtitle_timeline 도 누적해서
                            # 다중 결과 카드에서도 segment 별 "대본 타이밍 확인" 버튼이 동작하게.
                            # [편집모달] shorts_url 도 같이 전달 → 결과 카드에서 미리보기/편집 가능.
                            _shorts_url_seg = _lsp_disk_to_url(step_event.get('shorts_file') or '')
                            drafts.append({
                                'draft_path': step_event.get('draft_path'),
                                'shorts_file': step_event.get('shorts_file'),
                                'shorts_url': _shorts_url_seg,
                                'timestamp': step_event.get('timestamp'),
                                'segment_range': [s, e],
                                'subtitle_timeline': step_event.get('subtitle_timeline') or [],
                                'timeline_meta': step_event.get('timeline_meta') or {},
                            })
                            yield f"data: {json.dumps({'status': 'segment_done', 'current': i+1, 'total': total, 'draft_path': step_event.get('draft_path'), 'shorts_url': _shorts_url_seg, 'timestamp': step_event.get('timestamp'), 'subtitle_timeline': step_event.get('subtitle_timeline') or [], 'timeline_meta': step_event.get('timeline_meta') or {}})}\n\n"
                        else:
                            evt = dict(step_event)
                            evt['current'] = i + 1
                            evt['total'] = total
                            yield f"data: {json.dumps(evt)}\n\n"
                # 전체 완료
                yield f"data: {json.dumps({'status': 'all_completed', 'drafts': drafts})}\n\n"
                return

            # [recitation-retry] manual_select 모드는 후보 반환만 하므로 retry 불필요 - 기존 path
            if manual_select:
                for step_event in lsp.process_video_generator(
                    url, GEMINI_API_KEY,
                    file_path=file_path, crop_mode=crop_mode, max_chars=max_chars,
                    jump_cut=jump_cut,
                    silence_threshold_db=silence_threshold_db,
                    min_silence_duration=min_silence_duration,
                    manual_select=True,
                    product_mode=product_mode,
                    edit_mode=edit_mode,
                ):
                    yield f"data: {json.dumps(step_event)}\n\n"
                return

            # [recitation-retry] 자동 모드 - 후보 자동 retry 루프
            # 1단계: manual_select=True 로 호출해서 후보 3개와 cache key 받기 (사용자에겐 stage 1 진행 상황 그대로 보임)
            # 2단계: 후보별 stage2 호출. Pass 2 quality fail 시 다음 후보로 자동 전환.
            collected_candidates = []
            stage1_cache_key = None
            for step_event in lsp.process_video_generator(
                url, GEMINI_API_KEY,
                file_path=file_path, crop_mode=crop_mode, max_chars=max_chars,
                jump_cut=jump_cut,
                silence_threshold_db=silence_threshold_db,
                min_silence_duration=min_silence_duration,
                manual_select=True,  # 강제로 후보만 받고 종료
                product_mode=product_mode,
                edit_mode=edit_mode,
            ):
                if step_event.get('status') == 'candidates_ready':
                    # 사용자 UI 에 노출 안 함 (auto mode 에선 후보 패널 띄우지 않음)
                    collected_candidates = step_event.get('candidates', [])
                    stage1_cache_key = step_event.get('task_id')
                else:
                    yield f"data: {json.dumps(step_event)}\n\n"

            if not collected_candidates or not stage1_cache_key:
                yield f"data: {json.dumps({'status': 'error', 'message': 'Pass 1 후보를 받지 못했습니다.'})}\n\n"
                return

            # 후보별 retry 루프 (최대 3회)
            max_attempts = min(3, len(collected_candidates))
            success = False
            for attempt_idx in range(max_attempts):
                cand = collected_candidates[attempt_idx]
                is_last_attempt = (attempt_idx == max_attempts - 1)
                cand_start = float(cand.get('start_time', 0))
                cand_end = float(cand.get('end_time', cand_start + 60))
                cand_subs_raw = cand.get('sub_segments') or []
                cand_subs = [(float(s['start']), float(s['end'])) for s in cand_subs_raw
                             if isinstance(s, dict) and 'start' in s and 'end' in s] or None

                # 시도 알림 (첫 시도는 조용히, 2번째부터 명확히 표시)
                if attempt_idx > 0:
                    yield f"data: {json.dumps({'status': 'trying_candidate', 'attempt': attempt_idx + 1, 'total_attempts': max_attempts, 'candidate_range': [cand_start, cand_end]})}\n\n"

                quality_failed_event = None
                # 후보 처리 (stage2 mode)
                for step_event in lsp.process_video_generator(
                    url, GEMINI_API_KEY,
                    file_path=file_path, crop_mode=crop_mode, max_chars=max_chars,
                    jump_cut=jump_cut,
                    silence_threshold_db=silence_threshold_db,
                    min_silence_duration=min_silence_duration,
                    manual_select=False,
                    stage2_task_id=stage1_cache_key,
                    chosen_start=cand_start,
                    chosen_end=cand_end,
                    chosen_sub_segments=cand_subs,
                    product_mode=product_mode,
                    edit_mode=edit_mode,
                    force_complete_on_failure=is_last_attempt,
                ):
                    st = step_event.get('status')
                    if st == 'pass2_quality_failed':
                        quality_failed_event = step_event
                        break  # 다음 후보로
                    if st == 'completed':
                        # 성공 - 어느 후보가 사용됐는지 표시 + 그대로 yield
                        evt = dict(step_event)
                        evt['used_candidate_idx'] = attempt_idx + 1
                        evt['total_candidates_tried'] = attempt_idx + 1
                        evt['candidates_skipped_reasons'] = []  # (이전 시도 실패 사유 누적은 향후 개선)
                        # [편집모달] disk path 는 브라우저가 못 쓰므로 URL 추가 (단일 모드 result-panel 에서 재생/편집)
                        evt['shorts_url'] = _lsp_disk_to_url(step_event.get('shorts_file') or '')
                        yield f"data: {json.dumps(evt)}\n\n"
                        success = True
                        break
                    yield f"data: {json.dumps(step_event)}\n\n"

                if success:
                    return
                if quality_failed_event:
                    # 다음 후보 시도 안내
                    next_idx = attempt_idx + 2 if (attempt_idx + 1) < max_attempts else None
                    yield f"data: {json.dumps({'status': 'recitation_retry', 'attempt': attempt_idx + 1, 'total_attempts': max_attempts, 'reason': quality_failed_event.get('reason', ''), 'quality': quality_failed_event.get('quality', ''), 'finish_reason': quality_failed_event.get('finish_reason', ''), 'failed_candidate_range': [cand_start, cand_end], 'next_attempt': next_idx})}\n\n"
                    continue
                # quality_failed 도 success 도 아닌 채로 generator 가 끝났음 (예외 등) - 다음 후보 시도
                continue

            if not success:
                yield f"data: {json.dumps({'status': 'all_candidates_failed', 'message': f'{max_attempts}개 후보 모두 노래 가사 / Gemini RECITATION 차단으로 자막 받아쓰기에 실패했습니다.'})}\n\n"
        except Exception as e:
            # [friendly-error] 사용자친화적 에러 메시지 변환 - raw exception 대신 원인+조치 안내 형태로.
            # Why: 기존엔 "503 UNAVAILABLE. {'error': {...}}" 같은 raw API 에러를 그대로 alert 에 띄워서
            #      사용자가 뭐가 문제인지 / 뭘 해야할지 알 수 없었음.
            # 패턴 매칭 - exception 메시지에 특정 키워드 있으면 친화적 멘트로 치환.
            err_raw = str(e)
            err_friendly = _friendly_lsp_error(err_raw)
            yield f"data: {json.dumps({'status': 'error', 'message': err_friendly, 'detail': err_raw})}\n\n"

    return Response(generate(), mimetype='text/event-stream')


def _friendly_lsp_error(raw_msg: str) -> str:
    """[friendly-error] 롱폼→숏폼 파이프라인 RuntimeError/Exception 메시지를
    사용자에게 보여줄 한국어 친화적 안내로 변환. 매칭 안 되면 원문 일부 + 일반 안내.

    원칙:
      - 원인을 한 줄로 (왜 안 됐는지)
      - 조치를 한 줄로 (사용자가 뭘 해야 하는지)
      - 너무 길게 쓰지 않음 (alert 한 화면)
    """
    s = (raw_msg or '').lower()

    # Gemini API 서버 과부하 (가장 흔한 케이스)
    if '503' in s or 'unavailable' in s or 'high demand' in s or 'overloaded' in s or 'spikes in demand' in s:
        return ('Gemini AI 서버가 일시적으로 과부하 상태입니다.\n\n'
                '5~10분 후 다시 시도해 주세요. (시간대를 바꾸면 더 빨리 풀리는 경우가 많습니다)')

    # 사용량 한도 초과
    if '429' in s or 'resource_exhausted' in s or 'quota' in s or 'rate limit' in s:
        return ('Gemini AI 일일 사용량 한도를 초과했습니다.\n\n'
                '내일 다시 시도하시거나, 설정에서 본인의 Gemini API 키를 등록해 주세요.')

    # API 키 문제
    if ('permission_denied' in s or 'api_key_invalid' in s or 'api key not valid' in s
            or 'unauthenticated' in s or '401' in s or '403' in s):
        return ('Gemini API 키가 유효하지 않거나 권한이 없습니다.\n\n'
                '설정 → API 키 항목에서 키를 확인하거나 재발급해 주세요.')

    # 저작권 / RECITATION 차단
    if 'recitation' in s or '저작권' in raw_msg or '가사' in raw_msg:
        return ('이 영상에 노래/가사 등 저작권 보호 콘텐츠가 많아 AI 분석이 차단되었습니다.\n\n'
                '대화·강연·리뷰 위주의 다른 영상으로 시도해 주세요.')

    # AI 응답 JSON 손상 (flash 응답 잘림 등)
    if ('json' in s and ('parse' in s or 'decode' in s or 'unterminated' in s or '손상' in raw_msg)) \
            or '응답 손상' in raw_msg or 'JSON으로 해석' in raw_msg or 'JSON 으로 해석' in raw_msg:
        return ('AI 응답이 손상되어 분석 결과를 읽을 수 없습니다.\n\n'
                '같은 영상으로 다시 시도하거나, 영상 길이를 줄여 보세요. '
                '(긴 영상일수록 응답이 잘릴 가능성이 큽니다)')

    # 응답 비어있음 (안전 필터 / 모델 거부)
    if '응답 비어있음' in raw_msg or '응답 없음' in raw_msg or 'empty response' in s or 'no candidates' in s:
        return ('AI 가 이 영상에 대해 응답을 거부했습니다.\n\n'
                '(저작권·민감 콘텐츠 필터에 걸렸을 가능성). 다른 영상으로 시도해 주세요.')

    # 타임아웃
    if 'timeout' in s or 'timed out' in s or '타임아웃' in raw_msg or '시간 초과' in raw_msg:
        return ('AI 응답 대기 시간이 초과되었습니다.\n\n'
                '영상 길이를 줄이거나, 잠시 후 다시 시도해 주세요.')

    # 다운로드 실패 (yt-dlp)
    if ('yt-dlp' in s or 'yt_dlp' in s or 'unable to extract' in s or 'video unavailable' in s
            or 'private video' in s or 'sign in to confirm' in s or '다운로드' in raw_msg and ('실패' in raw_msg or 'fail' in s)):
        return ('영상 다운로드에 실패했습니다.\n\n'
                'URL 이 올바른지, 영상이 비공개/연령제한/지역제한이 아닌지 확인해 주세요.')

    # 영상 길이 / 형식 문제
    if 'duration' in s and ('0' in s or 'invalid' in s) or '영상 길이' in raw_msg:
        return ('영상 길이를 확인할 수 없거나 너무 짧습니다.\n\n'
                '최소 1분 이상의 영상을 사용해 주세요.')

    # 디스크 / 권한 문제
    if 'permission' in s and ('denied' in s or 'forbidden' in s) or '권한' in raw_msg or 'disk' in s and 'full' in s:
        return ('파일 저장 권한이 없거나 디스크 용량이 부족합니다.\n\n'
                '다운로드 폴더 권한과 디스크 여유 공간을 확인해 주세요.')

    # ffmpeg 관련
    if 'ffmpeg' in s and ('fail' in s or 'error' in s):
        return ('영상/오디오 처리 중 오류가 발생했습니다.\n\n'
                '영상 파일이 손상되지 않았는지 확인하고, 다른 영상으로 시도해 주세요.')

    # 기본 fallback - 원문 일부 노출 + 일반 안내
    short = raw_msg.strip().split('\n')[0][:200]
    return (f'처리 중 오류가 발생했습니다.\n\n'
            f'다시 시도하거나 다른 영상으로 시도해 주세요.\n\n'
            f'(상세: {short})')

# [v7.4.8] 캡컷 안내 - 자동 실행/폴더 열기 없이 알림만 띄움 (사용자 요청).
# 캡컷의 드래프트 자동 감지를 신뢰하고 사용자가 캡컷을 직접 실행하도록 안내.
@app.route('/api/long_to_shorts/open_capcut', methods=['POST'])
def api_long_to_shorts_open_capcut():
    return jsonify({
        'success': True,
        'message': '캡컷 프로젝트가 생성되었습니다. CapCut을 실행하시면 "초안" 목록 맨 위에 새 프로젝트가 보입니다.'
    })

@app.route('/edu_shorts_maker')
def edu_shorts_maker():
    plan_label = '크리에이터' if USER_PLAN == 'creator' else '프리미엄'
    return render_template('edu_shorts_maker.html',
        user_info={'email': USER_EMAIL, 'name': USER_NAME},
        saved_api_key=GEMINI_API_KEY,
        remaining_days=USER_REMAINING_DAYS,
        plan_info={'plan': USER_PLAN, 'label': plan_label},
        is_creator=True,
        is_local=True,
        app_version=APP_VERSION)

# [v7.4.2] 영상 파일 직접 업로드 지원 — URL 다운로드 흐름과 동일한 캐시 구조로 저장
ALLOWED_VIDEO_EXTS = {'.mp4', '.mov', '.webm', '.mkv', '.avi'}

@app.route('/api/edu_shorts/upload', methods=['POST'])
def api_edu_shorts_upload():
    """[v7.4.2] 영상 파일 첨부 엔드포인트.
    업로드된 영상을 캐시에 저장하고 ffmpeg로 오디오만 추출 → cache_key 반환.
    이후 /api/edu_shorts/extract 가 동일한 cache_key 로 분석 진행."""
    try:
        if 'video' not in request.files:
            return jsonify({'success': False, 'error': '영상 파일이 첨부되지 않았습니다.'})
        f = request.files['video']
        if not f or not f.filename:
            return jsonify({'success': False, 'error': '파일명이 비어 있습니다.'})

        # 확장자 화이트리스트 — 보안 + 지원포맷 명시
        original_name = f.filename
        ext = os.path.splitext(original_name)[1].lower()
        if ext not in ALLOWED_VIDEO_EXTS:
            return jsonify({'success': False,
                'error': f'지원하지 않는 포맷입니다. 지원: {", ".join(sorted(ALLOWED_VIDEO_EXTS))}'})

        import sys
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        import edu_shorts_processor
        import hashlib, uuid

        # 캐시 키: 파일 stream에서 첫 1MB + 전체 크기 해시 → 동일 파일 재업로드 시 재사용
        # (전체 해시는 200MB 기준 디스크 I/O 부담 → 1MB+size 조합으로 충분히 유니크)
        f.stream.seek(0)
        head = f.stream.read(1024 * 1024)
        f.stream.seek(0, 2)  # end
        total_size = f.stream.tell()
        f.stream.seek(0)
        h = hashlib.md5()
        h.update(head)
        h.update(str(total_size).encode())
        cache_key = 'up_' + h.hexdigest()[:12]  # 'up_' 프리픽스로 업로드/URL 구분

        cache_dir = os.path.join(DATA_DIR, 'static', 'outputs', '_edu_cache', cache_key)
        os.makedirs(cache_dir, exist_ok=True)

        # 원본 영상 저장 (export 단계에서 yt_dlp 대신 이 파일 사용)
        video_path = os.path.join(cache_dir, f'original_video{ext}')
        if not os.path.exists(video_path):
            f.save(video_path)
            _log(f'[edu_shorts_upload] 영상 저장 완료: key={cache_key} size={total_size} name={original_name}')
        else:
            _log(f'[edu_shorts_upload] 캐시된 영상 재사용: key={cache_key}')

        # 업로드 표식 + 원본 파일명 저장 (export 시 검색 용이)
        try:
            with open(os.path.join(cache_dir, 'source_url.txt'), 'w', encoding='utf-8') as f2:
                f2.write(f'[uploaded] {original_name}')
        except Exception:
            pass

        # 오디오 추출 — 이미 audio.m4a 있으면 재사용
        audio_path = edu_shorts_processor.extract_audio_from_video_file(video_path, cache_dir)
        _log(f'[edu_shorts_upload] 오디오 추출 완료: {audio_path}')

        return jsonify({
            'success': True,
            'cache_key': cache_key,
            'filename': original_name,
            'size': total_size,
        })
    except Exception as e:
        import traceback
        _log_error(f'[/api/edu_shorts/upload] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/edu_shorts/extract', methods=['POST'])
def api_edu_shorts_extract():
    try:
        data = request.get_json() or {}
        url = (data.get('url', '') or '').strip()
        # [v7.4.2] 업로드 흐름: cache_key 가 들어오면 URL 다운로드 단계 건너뜀
        cache_key_in = (data.get('cache_key', '') or '').strip()
        # [v7.4.4] 번역 방향 — 'foreign_to_ko'(영상 수입) | 'ko_to_foreign'(영상 수출)
        # 잘못된 값이 와도 기본값(수입)으로 폴백 → 기존 사용 흐름 무중단
        direction = (data.get('direction') or 'foreign_to_ko').strip()
        if direction not in ('foreign_to_ko', 'ko_to_foreign'):
            direction = 'foreign_to_ko'
        # 영상 수출 모드일 때만 의미 있음 (수입은 항상 ko 고정)
        target_lang = (data.get('target_lang') or 'en').strip()
        if target_lang not in ('en', 'ja', 'zh', 'es'):
            target_lang = 'en'

        if not url and not cache_key_in:
            return jsonify({'success': False, 'error': 'URL 또는 업로드된 영상이 필요합니다.'})

        import sys, os
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        import edu_shorts_processor

        # 안정 캐시 키: 업로드면 그대로 사용, URL이면 video_id/md5 산출
        if cache_key_in:
            cache_key = cache_key_in
        else:
            cache_key = edu_shorts_processor.get_cache_key(url)

        # 오디오 캐시 (같은 URL/파일 재추출 시 재처리 방지)
        cache_dir = os.path.join(DATA_DIR, 'static', 'outputs', '_edu_cache', cache_key)
        os.makedirs(cache_dir, exist_ok=True)

        # URL 흐름에서만 source_url 저장 (업로드 흐름은 upload 엔드포인트에서 이미 기록)
        if url:
            try:
                with open(os.path.join(cache_dir, 'source_url.txt'), 'w', encoding='utf-8') as f:
                    f.write(url)
            except Exception:
                pass

        existing_audio = None
        for ext in ('m4a', 'webm', 'opus', 'mp3', 'mp4', 'aac'):
            p = os.path.join(cache_dir, f'audio.{ext}')
            if os.path.exists(p):
                existing_audio = p
                break

        if existing_audio:
            audio_path = existing_audio
            _log(f'[edu_shorts_extract] 캐시 오디오 재사용: {audio_path}')
        elif cache_key_in:
            # 업로드 흐름에서 audio.m4a 가 반드시 존재해야 함 (upload 단계에서 추출됨)
            return jsonify({'success': False, 'error': '업로드된 영상의 오디오 캐시를 찾지 못했습니다. 다시 첨부해 주세요.'})
        else:
            _log(f'[edu_shorts_extract] 오디오 다운로드 시작: key={cache_key} url={url[:80]}')
            audio_path = edu_shorts_processor.download_youtube_audio(url, cache_dir)
            _log(f'[edu_shorts_extract] 오디오 다운로드 완료: {audio_path}')

        _log(f'[edu_shorts_extract] Gemini 멀티모달 분석 시작 (direction={direction}, target_lang={target_lang})')
        # [v7.4.4] 방향/대상언어 전달 — processor 가 프롬프트 동적 생성
        master_timeline = edu_shorts_processor.extract_timeline_from_audio_with_gemini(
            audio_path, GEMINI_API_KEY,
            direction=direction, target_lang=target_lang)
        _log(f'[edu_shorts_extract] 완료: {len(master_timeline)}개 자막 행')

        return jsonify({
            'success': True,
            'video_id': cache_key,        # 호환성: 기존 frontend 변수명 유지
            'video_url': url,             # 업로드 흐름이면 빈 문자열
            'timeline': master_timeline,
            'direction': direction,       # [v7.4.4] 프론트가 다시 받아서 화면 표시에 활용 가능
            'target_lang': target_lang,
        })
    except Exception as e:
        import traceback
        _log_error(f'[/api/edu_shorts/extract] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/edu_shorts/export_capcut', methods=['POST'])
def api_edu_shorts_export_capcut():
    try:
        data = request.get_json() or {}
        video_id = data.get('video_id', '')
        video_url = (data.get('video_url') or '').strip()
        timeline = data.get('timeline', [])

        if not video_id or not timeline:
            return jsonify({'success': False, 'error': '데이터가 부족합니다.'})

        # video_url 미전송 시(레거시 호환): 캐시에 저장된 원본 URL 우선, 없으면 YouTube URL 가정
        if not video_url:
            cached_url_path = os.path.join(DATA_DIR, 'static', 'outputs', '_edu_cache', video_id, 'source_url.txt')
            if os.path.exists(cached_url_path):
                try:
                    with open(cached_url_path, 'r', encoding='utf-8') as f:
                        video_url = f.read().strip()
                except Exception:
                    video_url = ''
            if not video_url:
                # 마지막 폴백 — YouTube ID 11자 형식이면 YouTube URL 생성
                video_url = f'https://www.youtube.com/watch?v={video_id}'

        # [v7.4.2 fix] os는 모듈 최상단에 이미 import됨 — 여기 다시 import하면
        # 함수 전체에서 os가 local 변수로 잡혀 위쪽 line 553의 os.path.join이
        # UnboundLocalError("local variable 'os' referenced before assignment")로 실패
        import time, uuid, subprocess, shutil
        task_id = f'edu_{uuid.uuid4().hex[:8]}'
        task_dir = os.path.join(DATA_DIR, 'static', 'outputs', task_id)
        os.makedirs(task_dir, exist_ok=True)

        # [v7.4.2] 업로드된 영상이 캐시에 있으면 yt_dlp 다운로드 건너뜀
        cache_dir = os.path.join(DATA_DIR, 'static', 'outputs', '_edu_cache', video_id)
        uploaded_video = None
        if os.path.isdir(cache_dir):
            for fname in os.listdir(cache_dir):
                if fname.startswith('original_video.'):
                    uploaded_video = os.path.join(cache_dir, fname)
                    break

        if uploaded_video and os.path.exists(uploaded_video):
            _log(f'[edu_shorts_export] 업로드된 영상 사용: {uploaded_video}')
            src_ext = os.path.splitext(uploaded_video)[1].lower()
            dst_path = os.path.join(task_dir, 'scene_1_video.mp4')
            import imageio_ffmpeg
            if src_ext == '.mp4':
                # mp4면 그대로 복사 — 빠름, 재인코딩 X
                shutil.copy2(uploaded_video, dst_path)
            else:
                # mov/webm/mkv/avi → mp4 변환 (CapCut 호환성). -c copy 가능하면 무손실, 안 되면 재인코딩
                ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
                # 우선 stream copy 시도 (빠름) — 실패 시 H.264 재인코딩 폴백
                cmd_copy = [ffmpeg, '-y', '-i', uploaded_video, '-c', 'copy', dst_path]
                proc = subprocess.run(cmd_copy, capture_output=True, text=True, encoding='utf-8', errors='replace')
                if proc.returncode != 0 or not os.path.exists(dst_path) or os.path.getsize(dst_path) == 0:
                    _log(f'[edu_shorts_export] stream copy 실패 → 재인코딩 폴백')
                    cmd_enc = [ffmpeg, '-y', '-i', uploaded_video,
                               '-c:v', 'libx264', '-preset', 'fast', '-crf', '23',
                               '-c:a', 'aac', '-b:a', '128k', dst_path]
                    proc2 = subprocess.run(cmd_enc, capture_output=True, text=True, encoding='utf-8', errors='replace')
                    if proc2.returncode != 0:
                        _log_error(f'[edu_shorts_export ffmpeg 변환] {proc2.stderr[-500:]}')
        else:
            _log(f'[edu_shorts_export] 영상 다운로드 시작: key={video_id} url={video_url[:80]}')
            out_template = os.path.join(task_dir, 'scene_1_video.%(ext)s')
            import yt_dlp
            import imageio_ffmpeg
            ydl_opts = {
                'format': 'bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best',
                'outtmpl': out_template,
                'merge_output_format': 'mp4',
                'quiet': True,
                'no_warnings': True,
                'ffmpeg_location': imageio_ffmpeg.get_ffmpeg_exe(),
            }
            try:
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    ydl.download([video_url])
            except Exception as e:
                _log_error(f'[edu_shorts_export yt_dlp] {e}')
        
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        try:
            from local_app.capcut_exporter import export_to_capcut
        except ImportError:
            try:
                from capcut_exporter import export_to_capcut
            except ImportError:
                return jsonify({'success': False, 'error': 'CapCut exporter 모듈을 찾을 수 없습니다.'})
                
        # 1. 캡컷 프로젝트 기본 생성 (영상 추가 등)
        export_result = export_to_capcut(
            task_dir=task_dir,
            project_name=f"EduShorts - {video_id[:6]}",
            scene_subtitle_phrases=None,
            global_subtitle_phrases=None,
        )
        
        if not export_result or not export_result.get('success'):
            return jsonify({'success': False, 'error': export_result.get('message', '캡컷 프로젝트 생성 실패')})
            
        capcut_draft_dir = export_result.get('draft_path')
        if not capcut_draft_dir or not os.path.exists(capcut_draft_dir):
            return jsonify({'success': False, 'error': '생성된 캡컷 프로젝트 경로를 찾을 수 없습니다.'})
        
        # 2. draft_content.json 파일 읽기
        import json
        draft_content_path = os.path.join(capcut_draft_dir, 'draft_content.json')
        with open(draft_content_path, 'r', encoding='utf-8') as f:
            content = json.load(f)
            
        # 3. 텍스트 트랙 및 자료 주입
        from local_app.capcut_exporter import _make_text_material, _make_text_segment
        
        track_en = {"attribute": 0, "flag": 0, "id": str(uuid.uuid4()), "is_default_name": True, "name": "", "segments": [], "type": "text"}
        track_ko = {"attribute": 0, "flag": 0, "id": str(uuid.uuid4()), "is_default_name": True, "name": "", "segments": [], "type": "text"}
        track_vocab = {"attribute": 0, "flag": 0, "id": str(uuid.uuid4()), "is_default_name": True, "name": "", "segments": [], "type": "text"}
        
        content['tracks'].extend([track_en, track_ko, track_vocab])
        
        if 'texts' not in content['materials']:
            content['materials']['texts'] = []
            
        def add_text_segment(text_content, start_sec, duration_sec, font_color, y_pos, target_track, font_size=5.0, bg_alpha=0.0, bg_color="#000000"):
            mat_id = str(uuid.uuid4())
            start_us = int(float(start_sec) * 1_000_000)
            dur_us = int(float(duration_sec) * 1_000_000)

            # Create text material and segment using capcut_exporter's built-in format
            mat = _make_text_material(mat_id, text_content, is_shorts=True)
            # [v7.5.11] bg_alpha > 0 이면 background_style=1 (둥근 박스), color 도 같이 박음.
            # 이전: alpha 만 바꾸고 style=0 그대로 → 캡컷에서 박스 안 보임 (style 0 = bg 비활성).
            mat['background_alpha'] = bg_alpha
            if bg_alpha > 0:
                mat['background_style'] = 1
                mat['background_color'] = bg_color
                mat['background_round_radius'] = 0.4
            else:
                mat['background_style'] = 0
            
            # CapCut text color and size parsing
            cc = font_color.lstrip('#')
            if len(cc) == 6:
                mat['text_color'] = '#' + cc.upper()
                try:
                    c_obj = json.loads(mat['content'])
                    r, g, b = int(cc[0:2], 16)/255.0, int(cc[2:4], 16)/255.0, int(cc[4:6], 16)/255.0
                    c_obj['styles'][0]['fill']['content']['solid']['color'] = [r, g, b]
                    c_obj['styles'][0]['size'] = font_size
                    mat['content'] = json.dumps(c_obj, ensure_ascii=False)
                    
                    b_obj = json.loads(mat['base_content'])
                    b_obj['styles'][0]['size'] = font_size
                    mat['base_content'] = json.dumps(b_obj, ensure_ascii=False)
                except Exception:
                    pass

            seg = _make_text_segment(mat_id, start_us, dur_us, y_pos=y_pos, is_shorts=True)
            
            content['materials']['texts'].append(mat)
            target_track['segments'].append(seg)

        # Get actual video duration to clamp subtitles
        video_duration_us = 0
        if content['materials'].get('videos'):
            for v in content['materials']['videos']:
                if 'duration' in v:
                    video_duration_us = max(video_duration_us, v['duration'])

        for i, item in enumerate(timeline):
            start = float(item['start'])
            dur = float(item['duration'])
            
            # 클리핑 1: 다음 자막 시작 시간을 넘지 않도록 (겹침 방지 -> 트랙 분할 방지)
            if i + 1 < len(timeline):
                next_start = float(timeline[i+1]['start'])
                if start + dur > next_start:
                    dur = max(0.1, next_start - start)
            
            # 클리핑 2: 영상 전체 길이를 넘지 않도록
            if video_duration_us > 0:
                max_dur = (video_duration_us / 1_000_000) - start
                if max_dur <= 0:
                    continue  # 이미 영상 끝남
                dur = min(dur, max_dur)
            
            # [v7.4.2] 캡컷 자막 폰트 크기 약 2배 확대 (5/6/6.5 → 10/12/13)
            # 사용자 피드백: 화면 대비 글자가 너무 작아 가독성 떨어짐
            # [v7.5.11] 트랙별 배경 박스 + 글자색 통일 정리:
            #   원문(en)  : 흰 글자 + 검정 반투명 박스   - 가독성 기본
            #   번역(ko)  : 노란 글자 + 검정 반투명 박스 - 메인 자막
            #   단어장    : 청록 글자 + 짙은 청록 박스   - 학습 포인트 (눈에 확 띄게)
            #   셋 다 색·박스 다르게 → 캡컷 화면에서 한눈에 구분.
            add_text_segment(item['en'], start, dur, "#FFFFFF", -0.4, track_en,
                             font_size=10.0, bg_alpha=0.6, bg_color="#000000")
            add_text_segment(item['ko'], start, dur, "#FFE73A", -0.6, track_ko,
                             font_size=12.0, bg_alpha=0.65, bg_color="#000000")
            # [v7.5.10] vocab_export 플래그 - UI 체크박스 ON 인 행만 캡컷 단어장 트랙에 포함.
            # 기본값 True (구버전 호환). 비어있는 행은 어차피 텍스트 자체가 없어 popup 안 만들어짐.
            _vocab_on = item.get('vocab_export', True)
            if _vocab_on and (item['edu_vocab'] or item['edu_meaning']):
                popup_text = f"{item['edu_vocab']}\n{item['edu_meaning']}"
                # [v7.5.11] 단어장 청록 글자 + 짙은 남색 박스로 차별화 (이전: 초록 글자 + 진녹 박스)
                add_text_segment(popup_text, start, dur, "#7DF9FF", 0.35, track_vocab,
                                 font_size=13.0, bg_alpha=0.85, bg_color="#0B1A4A")

        with open(draft_content_path, 'w', encoding='utf-8') as f:
            json.dump(content, f, ensure_ascii=False)
            
        return jsonify({'success': True, 'folder_url': capcut_draft_dir})
    except Exception as e:
        import traceback
        _log_error(f'[/api/edu_shorts/export_capcut] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/video_workspace')
def video_workspace():
    plan_label = '크리에이터' if USER_PLAN == 'creator' else '프리미엄'
    return render_template('video_workspace_local.html',
        user_info={'email': USER_EMAIL, 'name': USER_NAME},
        saved_api_key='',
        remaining_days=USER_REMAINING_DAYS,
        plan_info={'plan': USER_PLAN, 'label': plan_label},
        is_creator=True,
        is_local=True
    )

@app.route('/video_editor')
def video_editor():
    # [v7.3.9] WebView2 캐시 때문에 HTML 변경이 반영 안 되는 증상 방지 - 강제 no-cache
    #   원인: pywebview on Windows = Edge WebView2. 기본적으로 HTTP 캐시가 공격적이라
    #         EXE 를 재빌드해도 편집기 HTML 은 이전 세션 버전을 계속 씀 → 사용자 민원 반복
    #   해결: 매 요청마다 Cache-Control/Pragma/Expires 로 캐시 무력화
    plan_label = '크리에이터' if USER_PLAN == 'creator' else '프리미엄'
    resp = make_response(render_template('video_editor_local.html',
        user_info={'email': USER_EMAIL, 'name': USER_NAME},
        remaining_days=USER_REMAINING_DAYS,
        plan_info={'plan': USER_PLAN, 'label': plan_label},
        is_local=True,
        app_version=APP_VERSION
    ))
    resp.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    resp.headers['Pragma'] = 'no-cache'
    resp.headers['Expires'] = '0'
    return resp


@app.route('/grok_video')
def grok_video():
    return render_template('grok_video.html',
        user_info={'email': USER_EMAIL, 'name': USER_NAME},
        saved_api_key='',
        remaining_days=9999,
        plan_info={'plan': 'creator'}
    )

@app.route('/guide')
def guide_page():
    """영상생성기 가이드 페이지 (로컬앱 전용)"""
    plan_label = '크리에이터' if USER_PLAN == 'creator' else '프리미엄'
    return render_template('guide_local.html',
        user_info={'email': USER_EMAIL, 'name': USER_NAME},
        remaining_days=USER_REMAINING_DAYS,
        plan_info={'plan': USER_PLAN, 'label': plan_label},
        is_local=True,
        app_version=APP_VERSION
    )

@app.route('/yt_downloader')
def yt_downloader():
    """유튜브 영상 다운로드 페이지 (로컬앱 전용)"""
    plan_label = '크리에이터' if USER_PLAN == 'creator' else '프리미엄'
    return render_template('yt_downloader.html',
        user_info={'email': USER_EMAIL, 'name': USER_NAME},
        remaining_days=USER_REMAINING_DAYS,
        plan_info={'plan': USER_PLAN, 'label': plan_label},
        is_local=True,
        app_version=APP_VERSION
    )

@app.route('/api/yt_download/info', methods=['POST'])
def api_yt_download_info():
    """유튜브 영상 정보 조회 (제목, 썸네일, 화질 목록)"""
    data = request.get_json() or {}
    url = data.get('url', '').strip()
    if not url:
        return jsonify({'success': False, 'error': 'URL을 입력해주세요.'})
    try:
        import yt_dlp
        ydl_opts = {
            'quiet': True,
            'no_warnings': True,
            'extract_flat': False,
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
        # 화질 목록 정리
        formats = []
        seen = set()
        for f in (info.get('formats') or []):
            ext = f.get('ext', '')
            height = f.get('height')
            vcodec = f.get('vcodec', 'none')
            acodec = f.get('acodec', 'none')
            # 영상+음성 둘 다 있는 포맷만 (mp4 우선)
            if vcodec != 'none' and acodec != 'none' and height and ext == 'mp4':
                label = f"{height}p (MP4)"
                if label not in seen:
                    seen.add(label)
                    formats.append({'format_id': f['format_id'], 'label': label, 'height': height})
        # 영상만 있는 포맷 (고화질 병합용)
        for f in (info.get('formats') or []):
            ext = f.get('ext', '')
            height = f.get('height')
            vcodec = f.get('vcodec', 'none')
            if vcodec != 'none' and height and ext in ('mp4', 'webm'):
                label = f"{height}p (고화질 병합)"
                if label not in seen and height >= 1080:
                    seen.add(label)
                    formats.append({'format_id': f['format_id'], 'label': label, 'height': height})
        formats.sort(key=lambda x: x['height'], reverse=True)
        # 음원 전용 옵션 추가
        formats.append({'format_id': 'bestaudio/best', 'label': '음원만 (MP3)', 'height': 0})
        return jsonify({
            'success': True,
            'title': info.get('title', ''),
            'thumbnail': info.get('thumbnail', ''),
            'duration': info.get('duration', 0),
            'uploader': info.get('uploader', ''),
            'formats': formats,
        })
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/yt_download/start', methods=['POST'])
def api_yt_download_start():
    """유튜브 영상 다운로드 실행 → 다운로드 폴더에 저장"""
    data = request.get_json() or {}
    url = data.get('url', '').strip()
    format_id = data.get('format_id', 'bestvideo+bestaudio/best')
    save_dir = data.get('save_dir', '').strip()

    if not url:
        return jsonify({'success': False, 'error': 'URL을 입력해주세요.'})

    # 저장 폴더 결정: 사용자 지정 > 기본 다운로드 폴더
    if not save_dir or not os.path.isdir(save_dir):
        import pathlib
        save_dir = str(pathlib.Path.home() / 'Downloads' / 'TubeUp_Downloads')
    os.makedirs(save_dir, exist_ok=True)

    task_id = str(uuid.uuid4())[:8]

    def _run_download():
        try:
            import yt_dlp
            import imageio_ffmpeg

            # imageio_ffmpeg에 번들된 ffmpeg 바이너리 경로 가져오기
            # PyInstaller EXE 환경에서도 ffmpeg를 별도 설치 없이 사용 가능
            try:
                ffmpeg_path = imageio_ffmpeg.get_ffmpeg_exe()
            except Exception:
                ffmpeg_path = None

            is_audio = format_id == 'bestaudio/best'
            if is_audio:
                ydl_opts = {
                    'format': 'bestaudio/best',
                    'outtmpl': os.path.join(save_dir, '%(title)s.%(ext)s'),
                    'postprocessors': [{'key': 'FFmpegExtractAudio', 'preferredcodec': 'mp3', 'preferredquality': '192'}],
                    'quiet': True,
                    'no_warnings': True,
                }
            else:
                ydl_opts = {
                    'format': f'{format_id}+bestaudio/best' if '+' not in format_id else format_id,
                    'outtmpl': os.path.join(save_dir, '%(title)s.%(ext)s'),
                    'merge_output_format': 'mp4',
                    'quiet': True,
                    'no_warnings': True,
                }

            # ffmpeg 경로 설정 (1080p+ 병합 및 MP3 추출에 필수)
            # ⚠️ ffmpeg_location은 디렉토리가 아닌 파일 풀경로를 줘야 함
            # imageio_ffmpeg 번들 파일명이 ffmpeg-win-x86_64-v7.1.exe처럼 비표준이라
            # 디렉토리만 넘기면 yt-dlp가 'ffmpeg.exe'를 못 찾음
            if ffmpeg_path and os.path.isfile(ffmpeg_path):
                ydl_opts['ffmpeg_location'] = ffmpeg_path

            progress_store[task_id] = {'status': 'downloading', 'percent': 0, 'filename': '', 'error': ''}

            def progress_hook(d):
                if d['status'] == 'downloading':
                    pct = d.get('_percent_str', '0%').strip().replace('%', '')
                    try:
                        progress_store[task_id]['percent'] = float(pct)
                    except Exception:
                        pass
                elif d['status'] == 'finished':
                    progress_store[task_id]['percent'] = 100
                    progress_store[task_id]['filename'] = os.path.basename(d.get('filename', ''))

            ydl_opts['progress_hooks'] = [progress_hook]
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([url])
            progress_store[task_id]['status'] = 'done'
            progress_store[task_id]['save_dir'] = save_dir
        except Exception as e:
            progress_store[task_id] = {'status': 'error', 'error': str(e), 'percent': 0, 'filename': ''}


    # 진행상황 저장소 초기화
    if not hasattr(api_yt_download_start, '_store_init'):
        api_yt_download_start._store_init = True
    progress_store[task_id] = {'status': 'starting', 'percent': 0, 'filename': '', 'error': ''}
    threading.Thread(target=_run_download, daemon=True).start()
    return jsonify({'success': True, 'task_id': task_id, 'save_dir': save_dir})

# 전역 다운로드 진행상황 저장소
progress_store = {}

@app.route('/api/yt_download/progress/<task_id>', methods=['GET'])
def api_yt_download_progress(task_id):
    """다운로드 진행상황 폴링"""
    info = progress_store.get(task_id, {'status': 'not_found', 'percent': 0, 'filename': '', 'error': ''})
    return jsonify(info)

@app.route('/api/yt_download/open_folder', methods=['POST'])
def api_yt_download_open_folder():
    """다운로드 완료 폴더를 탐색기로 열기"""
    data = request.get_json() or {}
    path = data.get('path', '').strip()
    import pathlib
    if not path or not os.path.isdir(path):
        path = str(pathlib.Path.home() / 'Downloads' / 'TubeUp_Downloads')
    os.makedirs(path, exist_ok=True)
    try:
        # [mac] os.startfile 은 Windows 전용 → _open_folder_native 헬퍼로 통일
        _open_folder_native(path)
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})
    return jsonify({'success': True})

@app.route('/grok_standalone')
def grok_standalone():
    """Grok 영상만 따로 뽑기 페이지"""
    plan_label = '크리에이터' if USER_PLAN == 'creator' else '프리미엄'
    return render_template('grok_standalone.html',
        user_info={'email': USER_EMAIL, 'name': USER_NAME},
        saved_api_key='',
        remaining_days=USER_REMAINING_DAYS,
        plan_info={'plan': USER_PLAN, 'label': plan_label},
        is_creator=True,
        is_local=True,
        app_version=APP_VERSION
    )

# ── 설정 페이지 (Gemini 키 변경) ──────────────────────────────────────────
@app.route('/settings')
def settings_page():
    # [v7.4.4] API 키 보안 강화 - 고정 12자 별표 + 마지막 4자리. 키 길이가 다양해도 UI 깨짐 없음
    def _mask_tail4(k):
        return ('*' * 12 + k[-4:]) if k and len(k) > 4 else '(미설정)'
    masked = _mask_tail4(GEMINI_API_KEY)
    el_masked = _mask_tail4(ELEVENLABS_API_KEY)
    claude_masked = _mask_tail4(CLAUDE_API_KEY)
    coupang_access_masked = _mask_tail4(COUPANG_ACCESS_KEY)
    coupang_secret_masked = _mask_tail4(COUPANG_SECRET_KEY)
    return render_template('local_settings.html',
        masked_key=masked,
        el_masked_key=el_masked,
        claude_masked_key=claude_masked,
        coupang_access_masked=coupang_access_masked,
        coupang_secret_masked=coupang_secret_masked,
        user_email=USER_EMAIL
    )

@app.route('/api/local/update_gemini_key', methods=['POST'])
def api_update_gemini_key():
    """로컬 앱 전용: Gemini API 키 변경 → config.json 업데이트"""
    global GEMINI_API_KEY
    data = request.get_json() or {}
    new_key = data.get('gemini_api_key', '').strip()

    if not new_key:
        return jsonify({'success': False, 'error': '키를 입력해주세요.'})

    # Gemini API 유효성 테스트
    try:
        from google import genai as _g
        from google.genai import types as _t
        client = _g.Client(api_key=new_key)
        _gemini_generate_with_retry(
            client, 'gemini-2.5-flash',
            contents='ping',
            config=_t.GenerateContentConfig(max_output_tokens=5)
        )
    except Exception as e:
        return jsonify({'success': False, 'error': f'API 키 검증 실패: {e}'})

    # config.json 업데이트
    try:
        with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
            cfg = json.load(f)
        cfg['gemini_api_key'] = new_key
        with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        GEMINI_API_KEY = new_key
    except Exception as e:
        return jsonify({'success': False, 'error': f'config.json 저장 실패: {e}'})

    return jsonify({'success': True, 'message': 'Gemini API 키가 업데이트되었습니다.'})

def _sync_key_to_server(**keys):
    """로컬에서 저장한 API 키를 서버에 동기화 (비동기, 실패해도 무시)."""
    def _do_sync():
        try:
            import requests as _req
            with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
                cfg = json.load(f)
            secret = cfg.get('scheduler_secret', '')
            email = cfg.get('user_email', '')
            if not secret or not email:
                return
            payload = {'token': secret, 'email': email}
            payload.update(keys)
            _req.post('https://tubeup.kr/api/sync-local-keys', json=payload, timeout=10)
        except Exception:
            pass
    threading.Thread(target=_do_sync, daemon=True).start()

@app.route('/api/local/update_elevenlabs_key', methods=['POST'])
def api_update_elevenlabs_key():
    """로컬 앱 전용: ElevenLabs API 키 변경 → config.json 업데이트"""
    global ELEVENLABS_API_KEY
    data = request.get_json() or {}
    new_key = data.get('elevenlabs_api_key', '').strip()

    if not new_key:
        return jsonify({'success': False, 'error': '키를 입력해주세요.'})

    # ElevenLabs API 유효성 테스트
    try:
        import requests as _req
        resp = _req.get(
            'https://api.elevenlabs.io/v1/user',
            headers={'xi-api-key': new_key},
            timeout=10
        )
        if resp.status_code != 200:
            return jsonify({'success': False, 'error': f'API 키 검증 실패: HTTP {resp.status_code}'})
    except Exception as e:
        return jsonify({'success': False, 'error': f'API 키 검증 실패: {e}'})

    # config.json 업데이트
    try:
        with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
            cfg = json.load(f)
        cfg['elevenlabs_api_key'] = new_key
        with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        ELEVENLABS_API_KEY = new_key
    except Exception as e:
        return jsonify({'success': False, 'error': f'config.json 저장 실패: {e}'})

    # 서버에도 동기화 (config.json 재발급 시 키 유실 방지)
    _sync_key_to_server(elevenlabs_api_key=new_key)
    return jsonify({'success': True, 'message': 'ElevenLabs API 키가 업데이트되었습니다.'})

@app.route('/api/local/update_claude_key', methods=['POST'])
def api_update_claude_key():
    """로컬 앱 전용: Claude API 키 변경 → config.json 업데이트"""
    global CLAUDE_API_KEY
    data = request.get_json() or {}
    new_key = data.get('claude_api_key', '').strip()

    if not new_key:
        return jsonify({'success': False, 'error': '키를 입력해주세요.'})

    # Anthropic API 유효성 테스트 (haiku로 최소 토큰)
    try:
        import anthropic as _anthropic
        _ac = _anthropic.Anthropic(api_key=new_key)
        _ac.messages.create(
            model='claude-haiku-4-5-20251001',
            max_tokens=5,
            messages=[{'role': 'user', 'content': 'ping'}]
        )
    except Exception as e:
        return jsonify({'success': False, 'error': f'API 키 검증 실패: {e}'})

    # config.json 업데이트
    try:
        with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
            cfg = json.load(f)
        cfg['claude_api_key'] = new_key
        with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        CLAUDE_API_KEY = new_key
    except Exception as e:
        return jsonify({'success': False, 'error': f'config.json 저장 실패: {e}'})

    # 서버에도 동기화 (config.json 재발급 시 키 유실 방지)
    _sync_key_to_server(claude_api_key=new_key)
    return jsonify({'success': True, 'message': 'Claude API 키가 업데이트되었습니다.'})

# ── 쿠팡 파트너스 API 키 관리 ──────────────────────────────────────────────
# [v4.7.2] 상품 소개 하이라이트 모드용. 사용자 본인 수익 키이므로 server sync 안 함 (local-only).
@app.route('/api/local/update_coupang_keys', methods=['POST'])
def api_update_coupang_keys():
    global COUPANG_ACCESS_KEY, COUPANG_SECRET_KEY
    data = request.get_json() or {}
    access_key = data.get('coupang_access_key', '').strip()
    secret_key = data.get('coupang_secret_key', '').strip()

    if not access_key or not secret_key:
        return jsonify({'success': False, 'error': 'Access Key 와 Secret Key 둘 다 입력해주세요.'})

    # 검증: 실제 검색 호출 1회 (테스트 키워드)
    try:
        import sys
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        import coupang_partners
        result = coupang_partners.search_products(access_key, secret_key, '테스트', limit=1, timeout=8)
        if not result.get('success'):
            return jsonify({'success': False, 'error': f'키 검증 실패: {result.get("error", "알 수 없는 오류")}'})
    except Exception as e:
        return jsonify({'success': False, 'error': f'키 검증 중 오류: {e}'})

    try:
        with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
            cfg = json.load(f)
        cfg['coupang_access_key'] = access_key
        cfg['coupang_secret_key'] = secret_key
        with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        COUPANG_ACCESS_KEY = access_key
        COUPANG_SECRET_KEY = secret_key
    except Exception as e:
        return jsonify({'success': False, 'error': f'config.json 저장 실패: {e}'})

    return jsonify({'success': True, 'message': '쿠팡 파트너스 API 키가 저장되었습니다.'})


@app.route('/api/coupang/identify_from_image', methods=['POST'])
def api_coupang_identify_from_image():
    """[v7.10.0] 사용자 업로드 이미지 → Gemini Vision + google_search grounding 으로 상품 식별.
    오디오에 상품 언급이 없는 영상에서도 사용자가 상품 사진을 직접 올려 쿠팡 매칭 가능하도록.
    응답의 product_name + brand + queries + keyframe_path 를 그대로 /api/coupang/search 에 넣으면
    검색 + vision rerank 까지 자동으로 이어짐 (search endpoint 의 keyframe_path 검증도 그대로 통과).

    [v7.10.0] 두 가지 입력 모드:
    1. multipart 'image' 파일 — 사용자가 직접 업로드 (B flow)
    2. JSON {'image_path': '...'} — 후보 카드의 자동 추출 keyframe 으로 검색 (A2 flow)
       이 경우 path 는 long_to_shorts download_dir 안에 있어야만 허용 (서버 임의 파일 읽기 방지)."""
    if not GEMINI_API_KEY:
        return jsonify({'success': False, 'error': 'Gemini API 키가 등록되지 않았습니다. 설정 페이지에서 등록하세요.'})
    try:
        save_path = ''
        hint = ''

        # [v7.10.0] JSON 모드 — image_path 로 기존 keyframe 재사용
        if request.is_json or (request.content_type and 'application/json' in (request.content_type or '')):
            data = request.get_json(silent=True) or {}
            image_path = (data.get('image_path') or '').strip()
            hint = (data.get('hint') or '').strip()[:300]
            if not image_path:
                return jsonify({'success': False, 'error': 'image_path 가 비어있습니다.'})
            try:
                _abs = os.path.abspath(image_path)
                _allowed = os.path.abspath(_lsp_download_dir())
                if not (_abs.startswith(_allowed + os.sep) or _abs == _allowed):
                    return jsonify({'success': False, 'error': '허용된 폴더 밖의 path 입니다.'})
                if not os.path.exists(_abs) or os.path.getsize(_abs) <= 0:
                    return jsonify({'success': False, 'error': '이미지 파일이 없거나 비어있습니다.'})
                save_path = _abs
            except Exception as _pe:
                return jsonify({'success': False, 'error': f'path 검증 실패: {_pe}'})
        else:
            # multipart 모드 (기존)
            f = request.files.get('image')
            if not f or not f.filename:
                return jsonify({'success': False, 'error': '이미지 파일이 없습니다.'})
            ext = os.path.splitext(f.filename)[1].lower()
            if ext not in ('.png', '.jpg', '.jpeg', '.webp'):
                return jsonify({'success': False, 'error': '지원하지 않는 이미지 형식 (.png/.jpg/.jpeg/.webp 만 가능)'})
            # 저장 위치는 long_to_shorts download_dir — keyframe_path 검증의 허용 root 와 동일
            directory = _lsp_download_dir()
            os.makedirs(directory, exist_ok=True)
            safe_name = f'coupang_user_img_{uuid.uuid4().hex[:12]}{ext}'
            save_path = os.path.join(directory, safe_name)
            f.save(save_path)
            hint = (request.form.get('hint') or '').strip()[:300]

        import sys
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        import coupang_partners
        result = coupang_partners.identify_product_from_image(
            gemini_api_key=GEMINI_API_KEY,
            image_path=save_path,
            hint_text=hint,
        )
        if not result.get('success'):
            return jsonify({
                'success': False,
                'error': result.get('error', '상품 식별 실패'),
                'reasoning': result.get('reasoning', ''),
                'keyframe_path': save_path,  # 저장 path 는 줘서 클라이언트가 직접 keyword 로 재시도 가능
            })
        return jsonify({
            'success': True,
            'product_name': result.get('product_name', ''),
            'brand': result.get('brand', ''),
            'queries': result.get('queries', []),
            'reasoning': result.get('reasoning', ''),
            'keyframe_path': save_path,  # 클라이언트가 그대로 /api/coupang/search 에 keyframe_path 로 전달
        })
    except Exception as e:
        _log_error(f'[coupang/identify_from_image] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': f'식별 중 오류: {e}'})


@app.route('/api/coupang/search', methods=['POST'])
def api_coupang_search():
    """상품명으로 쿠팡 파트너스 검색 → affiliate-tracked 상품 리스트 반환.
    long_to_shorts 후보 카드의 '쿠팡 링크 생성' 버튼이 호출."""
    if not COUPANG_ACCESS_KEY or not COUPANG_SECRET_KEY:
        return jsonify({
            'success': False,
            'error': '쿠팡 파트너스 API 키가 설정되지 않았습니다. 설정 페이지에서 등록하세요.',
            'products': [],
        })

    data = request.get_json() or {}
    keyword = (data.get('keyword') or '').strip()
    brand = (data.get('brand') or '').strip()  # [v4.7.2] 브랜드 별도 → 결과 필터링
    context = (data.get('context') or '').strip()  # [v4.7.2] 영상 맥락 → Gemini 리랭커
    # [v4.7.2] Gemini 가 짜준 쿠팡 검색어 후보들 (다중 시도용). keyword + 합쳐서 시도.
    queries_raw = data.get('queries') or []
    if not isinstance(queries_raw, list):
        queries_raw = []
    extra_queries = [str(q).strip() for q in queries_raw if str(q).strip()]
    limit = int(data.get('limit', 5))
    if not keyword and not extra_queries:
        return jsonify({'success': False, 'error': '상품 키워드가 비어있습니다.', 'products': []})

    auto_fallback = data.get('auto_fallback', True)

    # [v7.10.0] Vision rerank 용 레퍼런스 이미지 path.
    # long_to_shorts 후보 카드에서 함께 전송되며, gemini_rerank 가 첨부 이미지 ↔ 후보 productImage 시각 비교.
    # Why: 텍스트만 비교하면 "다이슨 V15 호환필터" 등 짝퉁/액세서리 false positive. 시각 대조로 차단.
    # 보안: 임의 path 가 서버 파일을 읽지 못하도록 long_to_shorts download_dir / static/uploads 안에 있을 때만 허용.
    keyframe_path = (data.get('keyframe_path') or '').strip()
    if keyframe_path:
        try:
            _kf_abs = os.path.abspath(keyframe_path)
            _allowed_roots = []
            try:
                _ls_root = os.path.abspath(
                    os.path.join(os.path.expanduser('~'), 'Downloads', 'TubeUp_Downloads', 'long_to_shorts')
                )
                _allowed_roots.append(_ls_root)
            except Exception:
                pass
            try:
                _up_root = os.path.abspath(os.path.join(APP_DIR, 'static', 'uploads'))
                _allowed_roots.append(_up_root)
            except Exception:
                pass
            _ok = any(_kf_abs.startswith(_r + os.sep) or _kf_abs == _r for _r in _allowed_roots)
            if not (_ok and os.path.exists(_kf_abs) and os.path.getsize(_kf_abs) > 0):
                keyframe_path = ''  # 허용 root 밖 / 존재 X → 무시 (vision 모드 비활성)
            else:
                keyframe_path = _kf_abs
        except Exception:
            keyframe_path = ''

    try:
        import sys
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        import coupang_partners

        if not auto_fallback:
            # 정확검색 — 키워드 그대로 1회 호출, fallback 없음
            result = coupang_partners.search_products(
                COUPANG_ACCESS_KEY, COUPANG_SECRET_KEY, keyword, limit=limit, timeout=10,
            )
            return jsonify(result)

        # [v4.7.2] auto_fallback 자동 모드:
        # 1) Gemini 가 짜준 검색어 후보 + 사용자 keyword 를 순서대로 시도
        # 2) 각 시도마다 brand-filter + Gemini rerank
        # 3) gemini_verified=True 이면 즉시 반환, no_match 면 다음 query 로
        # 4) 모두 no_match 면 마지막 결과 + no_match 라벨
        search_limit = max(limit, 10)

        # [v7.10.0] canonicalize 옵션 — keyframe + Gemini google_search grounding 으로 정식 모델명 보정.
        # 기본 ON (사용자가 명시 OFF 안 하면 항상 시도). Gemini 키 없으면 자동 스킵.
        # 결과 queries 를 try_queries 맨 앞에 삽입해 1순위로 시도.
        # Why: Pass 1 이 영상에서 들은 "다이슨 V15" 만으로 쿠팡 검색하면 호환필터/액세서리 노이즈가 1순위로 잡힘.
        #      구글 검색해서 "Dyson V15 Detect Absolute SV22" 같은 정식명을 얻어 검색하면 본품이 1순위.
        canonical_info = None  # 응답에 디버그용으로 같이 노출
        use_canonical = data.get('use_canonical', True) and bool(GEMINI_API_KEY)
        canonical_queries = []
        if use_canonical and (keyword or extra_queries):
            try:
                _seed_name = keyword or (extra_queries[0] if extra_queries else '')
                canonical_info = coupang_partners.canonicalize_product_name(
                    gemini_api_key=GEMINI_API_KEY,
                    product_name=_seed_name,
                    brand=brand,
                    reference_image_path=keyframe_path,  # 1단계 검증한 path 그대로 재사용
                )
                if canonical_info and canonical_info.get('success'):
                    canonical_queries = list(canonical_info.get('queries') or [])
            except Exception as _ce:
                canonical_info = {'success': False, 'error': f'canonicalize 예외: {_ce}'}

        # 시도할 쿼리 순서: canonical 먼저 (정식 모델명) → 사용자 입력 keyword → Pass 1 Gemini queries
        try_queries = []
        seen = set()
        for q in canonical_queries + [keyword] + extra_queries:
            q_norm = (q or '').strip()
            if q_norm and q_norm.lower() not in seen:
                try_queries.append(q_norm)
                seen.add(q_norm.lower())
        if not try_queries:
            return jsonify({'success': False, 'error': '검색할 키워드가 없습니다.', 'products': []})

        last_result = None
        attempt_log = []  # 디버그용 시도 기록
        if canonical_info and canonical_info.get('success') and canonical_queries:
            attempt_log.append(f'canonical:"{canonical_queries[0]}"({len(canonical_queries)}개)')
        for q_idx, q in enumerate(try_queries):
            if brand:
                result = coupang_partners.search_with_brand_filter(
                    COUPANG_ACCESS_KEY, COUPANG_SECRET_KEY, q, brand=brand,
                    limit=search_limit, min_results=3, timeout=10,
                )
            else:
                result = coupang_partners.search_with_fallback(
                    COUPANG_ACCESS_KEY, COUPANG_SECRET_KEY, q,
                    limit=search_limit, min_results=3, timeout=10,
                )
            products = result.get('products') or []
            attempt_log.append(f'try{q_idx+1}:"{q}"={len(products)}개')

            if not result.get('success') or len(products) < 2 or not GEMINI_API_KEY:
                # rerank 못 함 — 그래도 결과 있으면 last_result 로 후보 보존
                last_result = dict(result)
                last_result['products'] = products[:limit]
                continue

            # Gemini rerank
            # [v7.10.0] keyframe_path 있으면 vision 모드로 — 영상 키프레임 ↔ 후보 productImage 시각 비교.
            rerank = coupang_partners.gemini_rerank(
                gemini_api_key=GEMINI_API_KEY,
                product_name=keyword,  # 사용자가 보는 상품명 기준 판단
                brand=brand,
                context=context,
                products=products,
                reference_image_path=keyframe_path,
            )
            best_idx = rerank.get('best_index')
            if best_idx is not None and 0 <= best_idx < len(products):
                # 매칭 성공 — 즉시 반환
                picked = products[best_idx]
                rest = [p for i, p in enumerate(products) if i != best_idx]
                final_products = [picked] + rest[:limit - 1]
                return jsonify({
                    **result,
                    'products': final_products,
                    'gemini_pick_idx': 0,
                    'gemini_reasoning': rerank.get('reasoning', ''),
                    'gemini_verified': True,
                    'gemini_used_vision': bool(rerank.get('used_vision', False)),  # [v7.10.0] 시각 비교 사용 여부
                    'gemini_confidence': rerank.get('confidence', 'medium'),  # [v7.10.0] high/medium/low
                    'canonical': canonical_info,  # [v7.10.0] grounding 정보 (디버그/UI 표시용)
                    'used_query': q,
                    'attempt_log': attempt_log,
                })
            elif rerank.get('no_match'):
                # 이 쿼리로는 매칭 X — 다음 쿼리 시도. 결과는 보존.
                last_result = {
                    **result,
                    'products': products[:limit],
                    'gemini_no_match': True,
                    'gemini_reasoning': rerank.get('reasoning', ''),
                    'gemini_used_vision': bool(rerank.get('used_vision', False)),  # [v7.10.0]
                    'gemini_confidence': rerank.get('confidence', 'low'),  # [v7.10.0]
                    'used_query': q,
                }
                continue
            else:
                # rerank 실패 (예외 등) — 결과 그대로 보존하고 다음 쿼리 시도
                last_result = {
                    **result,
                    'products': products[:limit],
                    'used_query': q,
                }
                continue

        # 모든 시도 끝 - 마지막 결과 반환 (보통 no_match 라벨 붙어있음)
        if last_result is None:
            return jsonify({'success': False, 'error': '검색 결과 없음',
                            'products': [], 'attempt_log': attempt_log,
                            'canonical': canonical_info})
        last_result['attempt_log'] = attempt_log
        last_result['canonical'] = canonical_info  # [v7.10.0]
        return jsonify(last_result)
    except Exception as e:
        return jsonify({'success': False, 'error': f'쿠팡 검색 오류: {e}', 'products': []})


# ── Whisk 인증 관리 ────────────────────────────────────────────────────────
# [DEPRECATED] Whisk 서비스 종료됨. 아래 API들 모두 미사용. Flow가 동일 쿠키(WHISK_SESSION_COOKIE) 재사용.
@app.route('/api/local/whisk_status', methods=['GET'])
def api_whisk_status():
    """[DEPRECATED] Whisk 서비스 종료 — 미사용. Whisk 로그인 상태 반환.
    ?verify=1 파라미터 시 실제 Whisk API 호출로 토큰 유효성까지 검증."""
    import requests as _ws_req
    result = bool(WHISK_SESSION_COOKIE)
    verified = None  # None=검증 안 함, True=유효, False=만료

    # [v7.3.0] verify=1: Bearer 발급 + 실제 API 테스트로 진짜 유효한지 확인
    def _wlog(msg):
        try:
            _p = os.path.join(LOG_DIR if LOG_DIR else APP_DIR, 'whisk_debug.log')
            with open(_p, 'a', encoding='utf-8') as _f:
                from datetime import datetime as _dt
                _f.write(f"[{_dt.now().isoformat()}] [verify] {msg}\n")
        except Exception:
            pass

    if request.args.get('verify') == '1' and WHISK_SESSION_COOKIE:
        try:
            _r = _ws_req.get('https://labs.google/fx/api/auth/session',
                             headers={'cookie': WHISK_SESSION_COOKIE, 'user-agent': 'Mozilla/5.0'}, timeout=8)
            _wlog(f"session API status={_r.status_code}")
            _d = _r.json()
            _token = (_d.get('access_token') or _d.get('accessToken')
                      or _d.get('bearer') or _d.get('token'))
            _wlog(f"session 응답 keys={list(_d.keys())}, token={'있음('+str(len(_token))+'자)' if _token else '없음'}")
            if _token:
                # [v7.3.0] session API에서 access_token이 발급되고 user 정보가 있으면 유효
                # 기존 listProjects API가 404 반환(엔드포인트 변경)되어 session 응답 자체로 검증
                _has_user = bool(_d.get('user'))
                _has_expires = bool(_d.get('expires'))
                verified = _has_user and _has_expires
                _wlog(f"session 검증: user={_has_user}, expires={_d.get('expires','없음')}, verified={verified}")
            else:
                verified = False
                _wlog(f"토큰 없음 → verified=False, session body={str(_d)[:300]}")
        except Exception as _ve:
            verified = False
            _wlog(f"예외: {_ve}")

    try:
        _log_path = os.path.join(LOG_DIR if LOG_DIR else APP_DIR, 'whisk_debug.log')
        with open(_log_path, 'a', encoding='utf-8') as _f:
            from datetime import datetime as _dt
            _f.write(f"[{_dt.now().isoformat()}] whisk_status called: logged_in={result}, cookie_len={len(WHISK_SESSION_COOKIE)}, verified={verified}\n")
    except Exception:
        pass
    resp = {'logged_in': result}
    if verified is not None:
        resp['verified'] = verified
    return jsonify(resp)

@app.route('/api/local/whisk_save_auth', methods=['POST'])
def api_whisk_save_auth():
    """[DEPRECATED] Whisk 서비스 종료 — 미사용. Whisk 세션 쿠키 저장 (로그인 웹뷰에서 추출)"""
    global WHISK_SESSION_COOKIE
    data = request.get_json() or {}
    cookie = data.get('cookie', '').strip()
    if not cookie:
        return jsonify({'success': False, 'error': '쿠키가 없습니다.'})
    try:
        with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
            cfg = json.load(f)
        cfg['whisk_session_cookie'] = cookie
        with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        WHISK_SESSION_COOKIE = cookie
        # [v7.4.7] Whisk 재인증 시 Flow Bearer 캐시 강제 무효화
        # Why: 401 발생 → 사용자가 Whisk 재인증해도, _FLOW_BEARER_CACHE 가 옛 Bearer 를
        #      50분간 들고 있어서 다음 Flow 호출이 또 401. 새 쿠키로 Bearer 재발급되도록 캐시 비움.
        try:
            with _FLOW_BEARER_LOCK:
                _FLOW_BEARER_CACHE['token']      = None
                _FLOW_BEARER_CACHE['expires_at'] = 0
        except Exception:
            pass
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/local/whisk_logout', methods=['POST'])
def api_whisk_logout():
    """[DEPRECATED] Whisk 서비스 종료 — 미사용. Whisk 로그아웃 (저장된 쿠키 삭제)"""
    global WHISK_SESSION_COOKIE
    try:
        with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
            cfg = json.load(f)
        cfg.pop('whisk_session_cookie', None)
        with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        WHISK_SESSION_COOKIE = ''
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/local/whisk_get_bearer', methods=['GET'])
def api_whisk_get_bearer():
    """[DEPRECATED] Whisk 서비스 종료 — 미사용. 저장된 세션 쿠키로 Bearer 토큰 발급"""
    import requests as _req
    if not WHISK_SESSION_COOKIE:
        return jsonify({'success': False, 'error': 'Whisk 로그인이 필요합니다.'})
    try:
        resp = _req.get(
            'https://labs.google/fx/api/auth/session',
            headers={'cookie': WHISK_SESSION_COOKIE, 'user-agent': 'Mozilla/5.0'},
            timeout=8
        )
        data = resp.json()
        token = (data.get('access_token') or data.get('accessToken')
                 or data.get('bearer') or data.get('token'))
        if token:
            return jsonify({'success': True, 'bearer': token, 'cookie': WHISK_SESSION_COOKIE})
        return jsonify({'success': False, 'error': '세션이 만료되었습니다. 재로그인 해주세요.'})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

@app.route('/whisk_auth')
def whisk_auth_page():
    """더 이상 사용하지 않는 페이지 — WebView2 방식으로 전환됨"""
    return '<html><body style="background:#0f172a;color:#94a3b8;font-family:sans-serif;display:flex;align-items:center;justify-content:center;height:100vh;margin:0"><p>이 페이지는 더 이상 사용되지 않습니다. TubeUp 앱에서 인증해주세요.</p></body></html>', 410

def whisk_auth_page_old():
    """[삭제됨] 구버전 Chrome 쿠키 추출 페이지"""
    port = request.host.split(':')[-1] if ':' in request.host else '80'
    html = f"""<!DOCTYPE html>
<html><head><meta charset="UTF-8"><title>Whisk 인증</title>
<style>
  body{{font-family:-apple-system,sans-serif;background:#0f172a;color:#e2e8f0;
       display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0}}
  .card{{background:#1e293b;border:1px solid #334155;border-radius:16px;padding:32px;
        max-width:400px;width:90%;text-align:center}}
  h2{{font-size:18px;font-weight:700;margin-bottom:12px}}
  p{{color:#94a3b8;font-size:13px;line-height:1.6;margin-bottom:8px}}
  .spinner{{width:32px;height:32px;border:3px solid #334155;border-top-color:#10b981;
           border-radius:50%;animation:spin 0.8s linear infinite;margin:0 auto 16px}}
  @keyframes spin{{to{{transform:rotate(360deg)}}}}
  .status{{font-size:13px;color:#94a3b8;min-height:20px}}
  .ok{{color:#34d399}} .err{{color:#f87171}} .warn{{color:#fbbf24}}
  .btn{{background:#10b981;color:#fff;border:none;padding:10px 20px;border-radius:10px;
       font-size:14px;font-weight:700;cursor:pointer;margin-top:12px;width:100%}}
  .btn:hover{{background:#059669}}
  .btn-gray{{background:#334155}}.btn-gray:hover{{background:#475569}}
  details{{margin-top:16px;text-align:left}}
  summary{{font-size:12px;color:#64748b;cursor:pointer}}
  textarea{{width:100%;background:#0f172a;border:1px solid #334155;color:#e2e8f0;
           border-radius:8px;padding:8px;font-size:11px;resize:none;margin-top:8px;box-sizing:border-box}}
</style></head>
<body><div class="card">
  <div class="spinner" id="spinner"></div>
  <h2>Whisk 인증 중...</h2>
  <p id="msg">Chrome에서 labs.google 쿠키를 가져오는 중...</p>
  <div class="status" id="status"></div>
  <button class="btn" id="retryBtn" style="display:none" onclick="startAuth()">다시 시도</button>
  <details id="manualSection" style="display:none">
    <summary>▶ 수동 입력</summary>
    <div style="margin-top:8px">
      <p style="font-size:11px;color:#64748b;margin:0">
        <a href="https://labs.google/fx/tools/whisk" target="_blank" style="color:#60a5fa">Whisk</a> 접속 후 로그인 →
        F12 → Network → 아무 요청 클릭 → Headers → <b>cookie</b> 값 전체 복사 후 붙여넣기
      </p>
      <textarea id="manual-cookie" rows="4" placeholder="cookie 값 붙여넣기..."></textarea>
      <button class="btn" onclick="manualSave()" style="margin-top:6px">저장</button>
    </div>
  </details>
</div>
<script>
var _port = '{port}';

function setStatus(msg, cls) {{
  var el = document.getElementById('status');
  el.textContent = msg; el.className = 'status ' + (cls||'');
}}
function setMsg(msg) {{ document.getElementById('msg').textContent = msg; }}
function showRetry(show) {{ document.getElementById('retryBtn').style.display = show ? '' : 'none'; }}
function showManual(show) {{ document.getElementById('manualSection').style.display = show ? '' : 'none'; }}

async function startAuth() {{
  showRetry(false); showManual(false); setStatus('');
  setMsg('Chrome에서 labs.google 쿠키를 가져오는 중...');
  document.getElementById('spinner').style.display = '';
  try {{
    var r = await fetch('http://127.0.0.1:' + _port + '/api/local/whisk_extract_cookies', {{method:'POST'}});
    var d = await r.json();
    document.getElementById('spinner').style.display = 'none';
    if (d.success) {{
      setMsg('');
      setStatus('✅ 인증 완료! (' + d.count + '개 쿠키) TubeUp 앱이 자동으로 감지합니다.', 'ok');
    }} else {{
      setMsg('자동 추출 실패');
      setStatus('⚠️ ' + (d.error||'오류') + ' — 수동 입력을 이용해주세요.', 'warn');
      showRetry(true); showManual(true);
    }}
  }} catch(e) {{
    document.getElementById('spinner').style.display = 'none';
    setMsg('연결 오류');
    setStatus('TubeUp 앱이 실행 중인지 확인하세요: ' + e.message, 'err');
    showRetry(true); showManual(true);
  }}
}}

async function manualSave() {{
  var cookie = document.getElementById('manual-cookie').value.trim();
  if (!cookie) {{ alert('쿠키를 입력해주세요.'); return; }}
  try {{
    var r = await fetch('http://127.0.0.1:' + _port + '/api/local/whisk_save_auth', {{
      method:'POST', headers:{{'Content-Type':'application/json'}},
      body: JSON.stringify({{cookie: cookie}})
    }});
    var d = await r.json();
    setStatus(d.success ? '✅ 저장 완료! TubeUp 앱 창을 확인하세요.' : '실패: '+(d.error||'오류'), d.success?'ok':'err');
  }} catch(e) {{ setStatus('오류: '+e.message, 'err'); }}
}}

window.addEventListener('load', startAuth);
</script></body></html>"""
    return html

@app.route('/api/local/whisk_extract_cookies', methods=['POST'])
def api_whisk_extract_cookies():
    """Chrome 쿠키 자동 추출(rookiepy) → 실패 시 WebView2 로그인 창 폴백.

    [v7.5.9] force_webview=True 면 rookiepy 단계 스킵 → 바로 WebView2 창 띄움.
    Why: 다중 Google 계정 환경에서 rookiepy 가 모든 계정 쿠키를 통째로 가져오면
         Google 이 default 계정 Bearer 를 발급 → 사용자의 Flow project_id 가 다른 계정
         소속이면 403 Sorry HTML 떨어짐. 사용자가 "Google 재인증" 명시적 클릭한
         시점은 "현재 쿠키가 틀렸다" 라는 신호이므로 rookiepy 다시 돌려봐야 같은
         잘못된 결과 → 사용자가 WebView2 창에서 직접 계정 선택하게 함.
    How to apply: 스토리보드/워크스페이스 "Google 재인증" 버튼은 force_webview=True 로 호출.
                  설정 페이지 초기 연결은 force_webview 안 넣음 → 자동 추출 우선 (기존 UX).
    """
    global _whisk_auth_window
    _req_data = request.get_json(silent=True) or {}
    _force_webview = bool(_req_data.get('force_webview'))

    # ── 1단계: rookiepy로 Chrome에서 자동 추출 (로그인 창 없음) ─────────────
    # [v7.5.9] force_webview=True 면 cookies=[] 로 두어 자동 추출 결과 무시 → WebView2 폴백 진입.
    #          (들여쓰기 보존 위해 try-블록 통째 옮기지 않고 rookiepy 호출만 조건부로 처리)
    try:
        if _force_webview:
            try: _log('[Flow/reauth] force_webview=True — rookiepy 자동 추출 건너뛰고 WebView2 직행')
            except Exception: pass
            cookies = []
        else:
            import rookiepy
            cookies = rookiepy.chrome(domains=['labs.google'])
        if cookies:
            cookie_str = '; '.join(f"{c['name']}={c['value']}" for c in cookies if c.get('name') and c.get('value'))
            if cookie_str:
                global WHISK_SESSION_COOKIE
                WHISK_SESSION_COOKIE = cookie_str
                try:
                    with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
                        cfg = json.load(f)
                    cfg['whisk_session_cookie'] = cookie_str
                    with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
                        json.dump(cfg, f, ensure_ascii=False, indent=2)
                except Exception:
                    pass
                # [v4.7.6] 재인증 시 Flow Bearer 캐시 무효화
                # Why: 스토리보드 "구글재인증" 버튼은 /api/local/whisk_save_auth 안 거치고 바로 이 라우트로 옴.
                #      쿠키만 갱신하고 _FLOW_BEARER_CACHE 안 비우면 옛 401 Bearer 가 50분간 재사용되어
                #      재인증해도 Flow API 가 계속 401 (구글 재인증 deadlock).
                # How to apply: rookiepy 성공 직후 무조건 캐시 비움 → 다음 _flow_get_bearer() 가 새 쿠키로 새 Bearer 발급.
                try:
                    with _FLOW_BEARER_LOCK:
                        _had = bool(_FLOW_BEARER_CACHE.get('token'))
                        _FLOW_BEARER_CACHE['token']      = None
                        _FLOW_BEARER_CACHE['expires_at'] = 0
                    _log(f'[Flow/reauth] rookiepy 재인증 → Bearer 캐시 무효화 (had_token={_had}, cookie_len={len(cookie_str)})')
                except Exception as _e_inv:
                    try: _log_error(f'[Flow/reauth] rookiepy 캐시 무효화 실패: {_e_inv}', '')
                    except Exception: pass
                return jsonify({'success': True, 'method': 'rookiepy', 'count': len(cookies)})
    except Exception:
        pass  # rookiepy 없거나 실패 → WebView2 폴백

    # ── 2단계: WebView2 로그인 창 (폴백) ────────────────────────────────────
    try:
        import webview

        # 이미 창이 열려있으면 포커스
        if _whisk_auth_window is not None:
            try:
                _whisk_auth_window.show()
                return jsonify({'success': True, 'pending': True})
            except Exception:
                _whisk_auth_window = None

        # [v6.4.20] WebView2 창으로 labs.google 열기 → 로그인 후 자동 쿠키 추출
        # [v7.5.1] WebView2 가 자체 쿠키 저장소를 가져서, 사용자가 시스템 Chrome 에서 계정 바꿔도
        # WebView2 에 옛 계정 세션이 그대로 남음 → 재인증해도 옛 계정으로 로그인됨.
        # 해결: WebView2 쿠키 클리어 → labs.google 직접 열면 Google 이 "세션 없음" 감지하고 로그인 화면 표시.
        # (이전 시도1: AccountChooser URL → Google 400 malformed 거부, deprecated)
        # (이전 시도2: [v7.5.9 시도] accounts.google.com/Logout?continue=labs.google → 동일하게 Google 400 거부.
        #              Google 이 외부 redirect 가 붙은 logout 요청을 차단함. 직접 URL 이어야 통과.)
        # 결론: clear_cookies() 만 의존. 이 함수가 Windows 일부 pywebview 버전에서 silent 실패할 수 있으나,
        #       force_webview=True 가 처음 호출되는 사용자는 WebView2 쿠키가 비어있어 clear_cookies 결과 무관.
        #       반복 재인증 케이스는 향후 user_data_dir 격리/private_mode 로 보강.
        try:
            webview.clear_cookies()
        except Exception:
            try:
                if _whisk_auth_window is not None:
                    _whisk_auth_window.clear_cookies()
            except Exception:
                pass
        win = webview.create_window(
            'Whisk 로그인 — Google 계정으로 로그인 후 창이 자동으로 닫힙니다',
            'https://labs.google/fx/tools/whisk',
            width=960, height=740
        )
        _whisk_auth_window = win
        # 창 생성 후에도 쿠키 한 번 더 클리어 시도 (생성 전엔 클리어가 노옵일 수 있음)
        try:
            win.clear_cookies()
        except Exception:
            pass
        _win_alive = [True]  # polling 스레드 종료 플래그

        def _on_win_closed():
            _win_alive[0] = False
            global _whisk_auth_window
            _whisk_auth_window = None

        try:
            win.events.closed += _on_win_closed
        except AttributeError:
            pass

        # 창을 앞으로 가져오기 (메인 창 뒤에 숨지 않도록)
        try:
            win.show()
        except Exception:
            pass

        def _cookie_str_from(cookies):
            # [v6.4.27] isinstance(dict) 버그 수정: SimpleCookie는 dict를 상속하므로
            # isinstance 분기 제거 → sc.items()로 직접 이터레이션
            parts = []
            for sc in cookies:
                try:
                    # SimpleCookie.items() → (cookie_name, Morsel) 쌍
                    for _k, morsel in sc.items():
                        name = _k or getattr(morsel, 'key', '') or ''
                        value = morsel.value if hasattr(morsel, 'value') else str(morsel)
                        if name:
                            parts.append(f"{name}={value}")
                except Exception:
                    # fallback: attribute 접근
                    name = getattr(sc, 'name', '') or ''
                    value = getattr(sc, 'value', '') or ''
                    if name:
                        parts.append(f"{name}={value}")
            return '; '.join(parts)

        def _save_cookies(cookie_str):
            global WHISK_SESSION_COOKIE
            WHISK_SESSION_COOKIE = cookie_str
            try:
                cfg_path = CONFIG_PATH if CONFIG_PATH else os.path.join(APP_DIR, 'config.json')
                _wlog(f'[SAVE] cfg_path={cfg_path}')
                cfg = {}
                if os.path.exists(cfg_path):
                    with open(cfg_path, 'r', encoding='utf-8') as f:
                        cfg = json.load(f)
                cfg['whisk_session_cookie'] = cookie_str
                with open(cfg_path, 'w', encoding='utf-8') as f:
                    json.dump(cfg, f, ensure_ascii=False, indent=2)
                _wlog('[SAVE] config.json 저장 완료')
            except Exception as e:
                _wlog(f'[SAVE ERROR] {e}')
            # [v4.7.6] WebView2 재인증 직후 Flow Bearer 캐시 무효화 (rookiepy 분기와 동일 이유)
            # Why: 캐시 안 비우면 옛 401 Bearer 가 50분간 재사용 → 재인증해도 Flow 계속 401.
            try:
                with _FLOW_BEARER_LOCK:
                    _had = bool(_FLOW_BEARER_CACHE.get('token'))
                    _FLOW_BEARER_CACHE['token']      = None
                    _FLOW_BEARER_CACHE['expires_at'] = 0
                _wlog(f'[Flow/reauth] WebView2 재인증 → Bearer 캐시 무효화 (had_token={_had})')
                try: _log(f'[Flow/reauth] WebView2 재인증 → Bearer 캐시 무효화 (had_token={_had}, cookie_len={len(cookie_str)})')
                except Exception: pass
            except Exception as _e_inv:
                _wlog(f'[Flow/reauth] WebView2 캐시 무효화 실패: {_e_inv}')

        def _wlog(msg):
            try:
                log_path = os.path.join(LOG_DIR if LOG_DIR else APP_DIR, 'whisk_debug.log')
                with open(log_path, 'a', encoding='utf-8') as f:
                    f.write(f"[{__import__('datetime').datetime.now().isoformat()}] {msg}\n")
            except Exception:
                pass

        def _poll_and_save():
            global _whisk_auth_window
            _wlog("poll 시작, 4초 대기")
            time.sleep(4)
            for i in range(150):
                if not _win_alive[0]:
                    _wlog("창 닫힘 감지 → poll 종료")
                    return
                try:
                    if not hasattr(win, 'get_cookies'):
                        _wlog(f"[{i}] get_cookies 없음 → JS fallback")
                        raise AttributeError('no get_cookies')
                    cookies = win.get_cookies()
                    if not cookies:
                        _wlog(f"[{i}] cookies=None/empty")
                        time.sleep(2)
                        continue
                    # __Secure-next-auth.session-token 쿠키 존재 여부로 로그인 완료 판단
                    # (hostname evaluate_js 는 빈 값 반환 빈도 높아 제거)
                    has_token = False
                    # 첫 쿠키 객체 구조 덤프 (진단용)
                    if i == 0 and cookies:
                        _sc0 = cookies[0]
                        _wlog(f"[DBG] type={type(_sc0)}, repr={repr(_sc0)[:200]}")
                        try:
                            for _k0, _m0 in _sc0.items():
                                _wlog(f"[DBG] item key={repr(_k0)}, morsel type={type(_m0)}, morsel repr={repr(_m0)[:150]}")
                                _wlog(f"[DBG]   morsel.key={repr(getattr(_m0,'key','?'))}, morsel.value={repr(getattr(_m0,'value','?'))[:80]}")
                                _wlog(f"[DBG]   morsel._key={repr(getattr(_m0,'_key','?'))}, vars={str(vars(_m0))[:200] if hasattr(_m0,'__dict__') else 'no vars'}")
                        except Exception as _de:
                            _wlog(f"[DBG] 덤프 오류: {_de}")
                    # SimpleCookie는 dict 상속 → isinstance(sc, dict) True이므로 직접 items() 사용
                    all_names = []
                    for _sc in cookies:
                        try:
                            for _k, _m in _sc.items():
                                real_name = _k or getattr(_m, 'key', '') or ''
                                all_names.append(real_name)
                                if 'session-token' in real_name:
                                    has_token = True
                        except Exception:
                            pass
                    _wlog(f"[{i}] cookies={len(cookies)}, has_token={has_token}, names={all_names}")
                    if not has_token:
                        time.sleep(2)
                        continue
                    cookie_str = _cookie_str_from(cookies)
                    _wlog(f"[{i}] 수집: '{cookie_str[:120]}'" if cookie_str else f"[{i}] 쿠키 없음")
                    if cookie_str:
                        _save_cookies(cookie_str)
                        _wlog("저장 완료 → 창 닫기")
                        try: win.destroy()
                        except Exception: pass
                        _whisk_auth_window = None
                        _win_alive[0] = False
                        return
                except Exception as e:
                    _wlog(f"[{i}] get_cookies 오류: {type(e).__name__}: {e}")
                time.sleep(2)
            _wlog("5분 타임아웃")
            _win_alive[0] = False
            try: win.destroy()
            except Exception: pass
            _whisk_auth_window = None

        threading.Thread(target=_poll_and_save, daemon=True).start()
        return jsonify({'success': True, 'pending': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/local/whisk_open_auth', methods=['POST'])
def api_whisk_open_auth():
    """[v6.4.22] 더 이상 사용하지 않음 — WebView2 방식으로 전환"""
    return jsonify({'success': False, 'error': '구버전 방식입니다. 앱 내 인증 버튼을 사용해주세요.'})


# ── [Flow v1.0] Google Flow 이미지 생성 모듈 ───────────────────────────────
# labs.google/fx/tools/flow API 통합. Whisk 세션 쿠키 재사용 (동일 Google 계정).
# reCAPTCHA Enterprise 토큰은 프론트엔드(크롬 확장)가 chrome.scripting.executeScript 로
# 발급해서 generate 호출 시 함께 전달. 백엔드는 폴링/대기 없이 stateless.
# 멀티 프롬프트 batch (1콜에 최대 8개 다른 씬) + 병렬 레퍼런스 업로드로 속도 최적화.
import threading as _flow_threading
from concurrent.futures import ThreadPoolExecutor as _FlowExecutor

_FLOW_BEARER_CACHE = {'token': None, 'expires_at': 0}
_FLOW_BEARER_LOCK  = _flow_threading.Lock()

# [Flow v1.1] reCAPTCHA polling state — 확장이 폴링해서 가져감 (pywebview ↔ Chrome 분리 회피)
# 백엔드가 토큰 필요할 때 needed=True 설정 → 확장 알람이 감지 → grecaptcha 발급 → POST 로 채움
_FLOW_RECAPTCHA_STATE = {
    'needed':     False,    # 백엔드가 토큰 필요로 함을 표시
    'action':     'IMAGE_GENERATION',
    'request_id': None,     # 매 요청마다 unique uuid (중복/만료 방지)
    'token':      None,     # 확장이 채워줌
    'error':      None,     # 또는 에러
    'created_at': 0.0,
}
_FLOW_RECAPTCHA_LOCK = _flow_threading.Lock()

_FLOW_ENDPOINT_BASE = 'https://aisandbox-pa.googleapis.com/v1'
_FLOW_MODELS = {
    'banana2':    'NARWHAL',     # Nano Banana 2 (Gemini 2.5 Flash Image) — 한글 우수, 멀티 ref 검증
    'banana-pro': 'GEM_PIX_2',   # Nano Banana Pro (Gemini 3 Pro Image)  — 더 빠르나 긴 한글 약함
    'imagen4':    'IMAGEN_3_5',  # Imagen 4 — 영문 텍스트 강점 (한글은 부정확)
}
_FLOW_ASPECT = {
    '1:1':  'IMAGE_ASPECT_RATIO_SQUARE',
    '16:9': 'IMAGE_ASPECT_RATIO_LANDSCAPE',
    '9:16': 'IMAGE_ASPECT_RATIO_PORTRAIT',
    '4:3':  'IMAGE_ASPECT_RATIO_LANDSCAPE_FOUR_THREE',
    '3:4':  'IMAGE_ASPECT_RATIO_PORTRAIT_THREE_FOUR',
}


def _flow_try_fetch_bearer(cookie_str):
    """주어진 쿠키 문자열로 Bearer 토큰 1회 발급 시도. 실패 시 None."""
    import requests as _r
    try:
        resp = _r.get(
            'https://labs.google/fx/api/auth/session',
            headers={'cookie': cookie_str, 'user-agent': 'Mozilla/5.0',
                     'referer': 'https://labs.google/'},
            timeout=10,
        )
        data = resp.json() if resp.ok else {}
        return (data.get('access_token') or data.get('accessToken')
                or data.get('bearer') or data.get('token'))
    except Exception:
        return None


def _flow_get_bearer():
    """Whisk 세션 쿠키로 Bearer 토큰 발급 + 50분 캐시.

    [v1.1 graceful fallback] 캐시 쿠키 만료 시 rookiepy 로 Chrome 의 라이브 쿠키를
    자동 재추출 → 사용자 무자각으로 갱신. Whisk 분기와 동일한 graceful 동작.
    """
    import time as _t
    global WHISK_SESSION_COOKIE
    with _FLOW_BEARER_LOCK:
        now = _t.time()
        # 1) 메모리 캐시 히트
        if _FLOW_BEARER_CACHE['token'] and _FLOW_BEARER_CACHE['expires_at'] > now:
            # [v4.7.6] 재인증 deadlock 디버깅용 — 캐시에서 가져갔는지 신규 발급인지 추적
            try:
                _remain = int(_FLOW_BEARER_CACHE['expires_at'] - now)
                _tok_tail = (_FLOW_BEARER_CACHE['token'] or '')[-8:]
                _log(f'[Flow/bearer] 캐시 HIT (잔여 {_remain}s, tok…{_tok_tail})')
            except Exception: pass
            return _FLOW_BEARER_CACHE['token']

        # 2) 저장된 쿠키로 Bearer 시도
        if WHISK_SESSION_COOKIE:
            try: _log(f'[Flow/bearer] 캐시 MISS → 저장된 쿠키로 신규 발급 시도 (cookie_len={len(WHISK_SESSION_COOKIE)})')
            except Exception: pass
            token = _flow_try_fetch_bearer(WHISK_SESSION_COOKIE)
            if token:
                _FLOW_BEARER_CACHE['token'] = token
                _FLOW_BEARER_CACHE['expires_at'] = now + 50 * 60
                try: _log(f'[Flow/bearer] 신규 발급 OK (tok…{token[-8:]})')
                except Exception: pass
                return token
            try: _log(f'[Flow/bearer] 저장된 쿠키로 발급 실패 → rookiepy 폴백 시도')
            except Exception: pass

        # 3) Bearer 실패 → rookiepy 로 Chrome 라이브 쿠키 자동 재추출
        # (사용자가 Chrome 에서 labs.google 로그인 살아있으면 자동 복구됨)
        try:
            import rookiepy as _flow_rp
            new_cookies = _flow_rp.chrome(domains=['labs.google'])
            if new_cookies:
                new_cs_str = '; '.join(
                    f"{c['name']}={c['value']}"
                    for c in new_cookies
                    if c.get('name') and c.get('value')
                )
                if new_cs_str:
                    token = _flow_try_fetch_bearer(new_cs_str)
                    if token:
                        # 성공 → 새 쿠키 영속화 (Whisk 도 함께 갱신됨)
                        WHISK_SESSION_COOKIE = new_cs_str
                        try:
                            with open(CONFIG_PATH, 'r', encoding='utf-8') as _cf:
                                _cfg = json.load(_cf)
                            _cfg['whisk_session_cookie'] = new_cs_str
                            with open(CONFIG_PATH, 'w', encoding='utf-8') as _cf:
                                json.dump(_cfg, _cf, ensure_ascii=False, indent=2)
                        except Exception as _e_save:
                            try: _log_error(f'[Flow] 갱신 쿠키 영속화 실패: {_e_save}')
                            except Exception: pass
                        _FLOW_BEARER_CACHE['token'] = token
                        _FLOW_BEARER_CACHE['expires_at'] = now + 50 * 60
                        try: _log(f'[Flow] rookiepy 자동 갱신 성공 ({len(new_cs_str)} chars)')
                        except Exception: pass
                        return token
        except Exception as _e_rp:
            try: _log_error(f'[Flow] rookiepy 추출 실패: {_e_rp}')
            except Exception: pass

        return None


def _flow_request_recaptcha_token(action='IMAGE_GENERATION', timeout_sec=60):
    """[Flow v1.1] 확장에 reCAPTCHA 토큰 요청 (HTTP 폴링 패턴).

    백엔드는 _FLOW_RECAPTCHA_STATE 에 needed=True + request_id 설정 → 대기.
    확장 service worker 가 chrome.alarms 폴링으로 needed=True 감지 →
    grecaptcha.enterprise.execute() 호출 → /api/local/flow_recaptcha_provide 에 POST.
    백엔드는 token 채워질 때까지 짧게 sleep poll (0.3s). 60초 timeout.

    Returns: 토큰 문자열 (성공)
    Raises: 타임아웃/에러 시 Exception
    """
    import time as _t, uuid as _u
    req_id = str(_u.uuid4())
    with _FLOW_RECAPTCHA_LOCK:
        _FLOW_RECAPTCHA_STATE['needed']     = True
        _FLOW_RECAPTCHA_STATE['action']     = action
        _FLOW_RECAPTCHA_STATE['request_id'] = req_id
        _FLOW_RECAPTCHA_STATE['token']      = None
        _FLOW_RECAPTCHA_STATE['error']      = None
        _FLOW_RECAPTCHA_STATE['created_at'] = _t.time()

    deadline = _t.time() + timeout_sec
    while _t.time() < deadline:
        with _FLOW_RECAPTCHA_LOCK:
            if _FLOW_RECAPTCHA_STATE['request_id'] != req_id:
                # 다른 요청이 덮어씀 (이론상 없어야 함)
                raise Exception('reCAPTCHA 요청 충돌')
            if _FLOW_RECAPTCHA_STATE['token']:
                tok = _FLOW_RECAPTCHA_STATE['token']
                # 사용 후 정리
                _FLOW_RECAPTCHA_STATE['needed']     = False
                _FLOW_RECAPTCHA_STATE['request_id'] = None
                _FLOW_RECAPTCHA_STATE['token']      = None
                return tok
            if _FLOW_RECAPTCHA_STATE['error']:
                err = _FLOW_RECAPTCHA_STATE['error']
                _FLOW_RECAPTCHA_STATE['needed']     = False
                _FLOW_RECAPTCHA_STATE['request_id'] = None
                _FLOW_RECAPTCHA_STATE['error']      = None
                raise Exception(f'reCAPTCHA 발급 실패: {err}')
        _t.sleep(0.3)
    # 타임아웃
    with _FLOW_RECAPTCHA_LOCK:
        _FLOW_RECAPTCHA_STATE['needed']     = False
        _FLOW_RECAPTCHA_STATE['request_id'] = None
    raise Exception(f'reCAPTCHA 타임아웃 ({timeout_sec}s) — 확장이 응답하지 않음. Chrome + Flow 탭 확인.')


@app.route('/api/local/flow_recaptcha_pending', methods=['GET'])
def api_flow_recaptcha_pending():
    """[Flow v1.1] 확장 service worker 가 폴링하는 엔드포인트.
    needed=True 면 확장이 grecaptcha 호출해서 토큰 발급 → flow_recaptcha_provide POST."""
    with _FLOW_RECAPTCHA_LOCK:
        return jsonify({
            'needed':     _FLOW_RECAPTCHA_STATE['needed'],
            'action':     _FLOW_RECAPTCHA_STATE['action'],
            'request_id': _FLOW_RECAPTCHA_STATE['request_id'],
        })


@app.route('/api/local/flow_recaptcha_provide', methods=['POST'])
def api_flow_recaptcha_provide():
    """[Flow v1.1] 확장이 발급한 reCAPTCHA 토큰 제공."""
    data = request.get_json() or {}
    req_id = (data.get('request_id') or '').strip()
    token  = (data.get('token') or '').strip()
    error  = data.get('error')
    with _FLOW_RECAPTCHA_LOCK:
        # 현재 요청의 request_id 와 일치할 때만 수락 (구버전 응답 무시)
        if req_id and req_id == _FLOW_RECAPTCHA_STATE['request_id']:
            if token:
                _FLOW_RECAPTCHA_STATE['token'] = token
            elif error:
                _FLOW_RECAPTCHA_STATE['error'] = str(error)[:200]
            return jsonify({'success': True, 'accepted': True})
    return jsonify({'success': True, 'accepted': False})


def _flow_upload_image(token, project_id, image_bytes_b64):
    """레퍼런스 이미지 업로드 → mediaId 반환. 60초 타임아웃."""
    import requests as _r
    resp = _r.post(
        f'{_FLOW_ENDPOINT_BASE}/flow/uploadImage',
        headers={
            'Authorization': f'Bearer {token}',
            'Content-Type':  'application/json',
            'Origin':        'https://labs.google',
        },
        json={
            'clientContext': {'projectId': project_id, 'tool': 'PINHOLE'},
            'imageBytes':    image_bytes_b64,
        },
        timeout=60,
    )
    resp.raise_for_status()
    data = resp.json()
    return data.get('media', {}).get('name')


@app.route('/api/local/flow_status', methods=['GET'])
def api_flow_status():
    """Flow 사용 가능 여부 (Whisk 쿠키 + 프로젝트 ID 필요)."""
    return jsonify({
        'logged_in':      bool(WHISK_SESSION_COOKIE),
        'has_project_id': bool(FLOW_PROJECT_ID),
        'ready':          bool(WHISK_SESSION_COOKIE and FLOW_PROJECT_ID),
        'project_id':     FLOW_PROJECT_ID or '',
    })


@app.route('/api/local/flow_save_project_id', methods=['POST'])
def api_flow_save_project_id():
    """Flow 프로젝트 UUID 저장 (사용자가 한 번만 등록).
    [v1.1] URL 전체/`project/UUID`/그냥 UUID 모두 허용 — 정규식으로 UUID 추출."""
    global FLOW_PROJECT_ID
    import re as _re
    data = request.get_json() or {}
    raw = (data.get('project_id') or '').strip()
    # 입력에서 UUID 패턴 추출 — 어디에 있든 OK (URL 전체 붙여넣어도 자동 추출)
    m = _re.search(r'([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})', raw, _re.I)
    if not m:
        return jsonify({'success': False, 'error': '입력값에서 UUID 를 찾을 수 없습니다 (예: 7c2f1287-513a-461d-8650-d53082e5949b).'})
    pid = m.group(1).lower()
    try:
        with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
            cfg = json.load(f)
        cfg['flow_project_id'] = pid
        with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        FLOW_PROJECT_ID = pid
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})


@app.route('/api/local/flow_generate_images', methods=['POST'])
def api_flow_generate_images():
    """Flow 멀티 프롬프트 batch 이미지 생성.

    Body:
        prompts:           [str] (1-8) — 각 프롬프트마다 독립 이미지 생성 (다른 씬도 OK)
        model:             'banana2' | 'banana-pro' | 'imagen4'  (기본 banana2)
        recaptcha_token:   확장(content/background)이 grecaptcha.enterprise.execute 로 발급
        reference_images:  [base64 str] — 레퍼런스 이미지 (선택, 병렬 업로드)
        aspect_ratio:      '1:1' | '16:9' | '9:16' | '4:3' | '3:4'  (기본 16:9)
        seed:              int (선택, 미지정 시 프롬프트별 랜덤)

    Returns:
        success, images: [{data: base64, format: 'jpg'}], elapsed_ms, count
    """
    import time as _t, random as _rnd, uuid as _u, base64 as _b64
    import requests as _r
    t0 = _t.time()

    data = request.get_json() or {}
    prompts         = data.get('prompts') or []
    model           = (data.get('model') or 'banana-pro').strip()
    recaptcha_token = (data.get('recaptcha_token') or '').strip()
    ref_images      = data.get('reference_images') or []
    aspect          = data.get('aspect_ratio') or '16:9'
    seed            = data.get('seed')

    # 입력 검증
    if not isinstance(prompts, list) or len(prompts) == 0:
        return jsonify({'success': False, 'error': 'prompts 배열이 필요합니다.'}), 400
    if len(prompts) > 8:
        return jsonify({'success': False, 'error': '최대 8개 프롬프트만 지원됩니다 (1콜).'}), 400
    if not recaptcha_token:
        return jsonify({'success': False, 'error': 'reCAPTCHA 토큰이 필요합니다 (확장에서 발급).'}), 400
    if not WHISK_SESSION_COOKIE:
        return jsonify({'success': False, 'error': 'Google Flow 로그인이 필요합니다 (Whisk 인증 사용).'}), 400
    if not FLOW_PROJECT_ID:
        return jsonify({'success': False, 'error': 'Flow 프로젝트 ID 가 설정되지 않았습니다. 설정에서 등록해주세요.'}), 400

    # Bearer 토큰 (캐시 또는 새로 발급)
    token = _flow_get_bearer()
    if not token:
        return jsonify({'success': False, 'error': 'Bearer 토큰 발급 실패. Whisk 재로그인 필요.'}), 401

    # 모델/비율 검증
    model_id  = _FLOW_MODELS.get(model)
    aspect_id = _FLOW_ASPECT.get(aspect)
    if not model_id:
        return jsonify({'success': False, 'error': f'지원하지 않는 모델: {model}'}), 400
    if not aspect_id:
        aspect_id = _FLOW_ASPECT['16:9']

    # 레퍼런스 이미지 병렬 업로드 (있을 때만)
    image_inputs = []
    if ref_images:
        try:
            with _FlowExecutor(max_workers=min(4, len(ref_images))) as ex:
                futures = [ex.submit(_flow_upload_image, token, FLOW_PROJECT_ID, b64)
                           for b64 in ref_images]
                for f in futures:
                    media_id = f.result(timeout=90)
                    if media_id:
                        image_inputs.append({'name': media_id})
        except Exception as e:
            return jsonify({'success': False, 'error': f'레퍼런스 이미지 업로드 실패: {e}'}), 500

    # 페이로드 — 멀티 프롬프트 batch (각 request 가 독립된 prompt + 동일 recaptcha/refs)
    session_id = ';' + str(int(_t.time() * 1000))
    batch_id   = str(_u.uuid4())
    client_ctx = {
        'recaptchaContext': {'token': recaptcha_token, 'applicationType': 'RECAPTCHA_APPLICATION_TYPE_WEB'},
        'projectId': FLOW_PROJECT_ID,
        'tool':      'PINHOLE',
        'sessionId': session_id,
    }
    requests_list = [{
        'clientContext':     client_ctx,
        'imageModelName':    model_id,
        'imageAspectRatio':  aspect_id,
        'structuredPrompt':  {'parts': [{'text': str(p)}]},
        'seed':              int(seed) if seed is not None else _rnd.randint(0, 2147483647),
        'imageInputs':       image_inputs,
    } for p in prompts]
    payload = {
        'clientContext':           client_ctx,
        'mediaGenerationContext':  {'batchId': batch_id},
        'useNewMedia':             True,
        'requests':                requests_list,
    }

    # API 호출 (서버사이드 인퍼런스 — 8장 batch 기준 25-35초)
    # [v7.5.9] 헤더 패딩 — _call_flow 와 동일 (Chrome 흉내). 봇탐지 우회용.
    try:
        resp = _r.post(
            f'{_FLOW_ENDPOINT_BASE}/projects/{FLOW_PROJECT_ID}/flowMedia:batchGenerateImages',
            headers={
                'Authorization':       f'Bearer {token}',
                'Content-Type':        'application/json',
                'Origin':              'https://labs.google',
                'Referer':             'https://labs.google/fx/tools/flow',
                'User-Agent':          'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36',
                'Accept':              '*/*',
                'Accept-Language':     'ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7',
                'Sec-Ch-Ua':           '"Chromium";v="130", "Google Chrome";v="130", "Not?A_Brand";v="99"',
                'Sec-Ch-Ua-Mobile':    '?0',
                'Sec-Ch-Ua-Platform':  '"Windows"',
                'Sec-Fetch-Dest':      'empty',
                'Sec-Fetch-Mode':      'cors',
                'Sec-Fetch-Site':      'same-origin',
            },
            json=payload,
            timeout=180,
        )
        if not resp.ok:
            return jsonify({'success': False, 'error': f'Flow API {resp.status_code}: {resp.text[:500]}'}), 500
        result = resp.json()
    except Exception as e:
        return jsonify({'success': False, 'error': f'Flow API 호출 실패: {e}'}), 500

    # 이미지 추출 (fifeUrl 다운로드 또는 base64 직접)
    images = []
    for item in result.get('media', []):
        g = (item.get('image') or {}).get('generatedImage') or {}
        if not g:
            continue
        if g.get('fifeUrl'):
            try:
                ir = _r.get(g['fifeUrl'], timeout=30)
                if ir.ok:
                    images.append({'data': _b64.b64encode(ir.content).decode('ascii'), 'format': 'jpg'})
            except Exception:
                continue
        else:
            b = g.get('encodedImage') or g.get('imageBytes')
            if b:
                images.append({'data': b, 'format': 'jpg'})

    return jsonify({
        'success':    True,
        'images':     images,
        'count':      len(images),
        'elapsed_ms': int((_t.time() - t0) * 1000),
    })


@app.route('/api/local/flow_batch_storyboard', methods=['POST'])
def api_flow_batch_storyboard():
    """[Flow v1.0] 위자드 스토리보드 배치 생성 — 1 호출에 최대 8 씬 동시 생성.

    프론트가 batch 단위로 호출 (8 씬씩) → 각 호출마다 fresh reCAPTCHA 토큰 사용.
    캐릭터 레퍼런스 / 화풍 레퍼런스 자동 첨부.

    Body:
        task_id:           작업 ID (metadata.json 위치)
        scene_indices:     [int] 이번 batch 에서 생성할 씬 0-based 인덱스 (1-8개)
        recaptcha_token:   확장 발급 토큰
        flow_model:        'banana-pro' | 'banana2' | 'imagen4' (기본 banana-pro)
        ratio:             '9:16' | '16:9' | '1:1' 등

    Returns:
        success, generated: [{scene_index, image_url}], elapsed_ms, errors?
    """
    import time as _t, random as _rnd, uuid as _u, base64 as _b64, re as _re_b
    import requests as _r_b
    from concurrent.futures import ThreadPoolExecutor as _Ex
    t0 = _t.time()

    data = request.get_json() or {}
    task_id         = (data.get('task_id') or '').strip()
    scene_indices   = data.get('scene_indices') or []
    flow_model      = (data.get('flow_model') or 'banana-pro').strip().lower()
    ratio           = data.get('ratio') or '9:16'
    # [Flow v1.1] recaptcha_token 은 백엔드가 헬퍼로 자동 발급 (확장 폴링)

    if not task_id:
        return jsonify({'success': False, 'error': 'task_id 필수'}), 400
    if not isinstance(scene_indices, list) or len(scene_indices) == 0:
        return jsonify({'success': False, 'error': 'scene_indices 비어있음'}), 400
    if len(scene_indices) > 8:
        return jsonify({'success': False, 'error': '한 번에 최대 8 씬'}), 400
    if not WHISK_SESSION_COOKIE:
        return jsonify({'success': False, 'whisk_expired': True, 'error': 'Google 로그인 필요'}), 401
    if not FLOW_PROJECT_ID:
        return jsonify({'success': False, 'error': 'Flow 프로젝트 ID 미설정'}), 400

    # [Flow v1.1] 확장에 reCAPTCHA 토큰 요청 (60초 timeout)
    try:
        recaptcha_token = _flow_request_recaptcha_token(action='IMAGE_GENERATION', timeout_sec=60)
    except Exception as _re_err:
        return jsonify({'success': False, 'error': str(_re_err)}), 500

    task_dir = os.path.join(DATA_DIR, 'static', 'outputs', task_id)
    if not os.path.isdir(task_dir):
        return jsonify({'success': False, 'error': '작업 폴더 없음'}), 404

    meta_path = os.path.join(task_dir, 'metadata.json')
    meta = {}
    try:
        if os.path.isfile(meta_path):
            with open(meta_path, 'r', encoding='utf-8') as _f:
                meta = json.load(_f)
    except Exception as _e:
        return jsonify({'success': False, 'error': f'metadata.json 읽기 실패: {_e}'}), 500

    scenes_meta     = meta.get('scenes') or []
    # [v7.5.2] 옛날 task 의 metadata.json 에 dict 가 박혀있을 수 있음 → _coerce_kw_str 통과 후 .strip().
    # dict 면 description 풀어주고 빈 dict / None 도 빈 str 폴백.
    char_keywords   = _coerce_kw_str(meta.get('character_keywords')).strip()
    style_keywords  = _coerce_kw_str(meta.get('style_keywords')).strip()
    style_mode      = (_coerce_kw_str(meta.get('style_mode')).strip() or 'preset')
    style_preset    = meta.get('style')
    char_style_kw   = _coerce_kw_str(meta.get('char_style_keywords')).strip()
    additional_p    = _coerce_kw_str(meta.get('additional_prompt')).strip()
    character_ref_b64 = ''
    style_ref_b64     = ''
    # 레퍼런스 이미지 base64 — metadata 에 저장된 char_ref / style_ref 우선
    for k in ('character_ref', 'character_image_b64', 'character_ref_cropped'):
        v = meta.get(k)
        if v and isinstance(v, str) and v.startswith('data:image'):
            character_ref_b64 = v.split(',', 1)[1] if ',' in v else v
            break
    for k in ('style_ref', 'style_image_b64'):
        v = meta.get(k)
        if v and isinstance(v, str) and v.startswith('data:image'):
            style_ref_b64 = v.split(',', 1)[1] if ',' in v else v
            break

    # style_suffix 결정 (Whisk 와 동일 규칙)
    if style_keywords:
        style_suffix = style_keywords
    elif style_mode == 'custom' and char_style_kw:
        style_suffix = char_style_kw
    elif style_preset:
        style_suffix = style_preset
    else:
        style_suffix = ''

    # 씬별 full_prompt 빌드 — image_prompt 의 [CHAR] 를 char_keywords 로 치환 + style_suffix 추가
    # [v1.1 fix] 씬은 scene_number (1-based) 만 있을 수도 있음 → 위치 기반 lookup 사용
    target_scenes = []
    for si in scene_indices:
        try:
            si_int = int(si)
        except Exception:
            continue
        if si_int < 0 or si_int >= len(scenes_meta):
            continue
        s = scenes_meta[si_int]  # 위치(0-based) 기반 직접 lookup
        if not isinstance(s, dict):
            continue
        base_prompt = (s.get('image_prompt') or s.get('prompt') or '').strip()
        if not base_prompt:
            _log_error(f'[flow_batch] 씬 {si_int} image_prompt 없음 (keys={list(s.keys())})', '')
            continue
        # [v7.x bug fix] character_on=False 명시면 캐릭터 강제 제외 (잔여 [CHAR] 제거 + ref 차단)
        _user_off = (s.get('character_on') is False)
        if _user_off:
            has_char = False
            base_prompt = base_prompt.replace('[CHAR]', '').replace('  ', ' ').strip()
        else:
            has_char = ('[CHAR]' in base_prompt) or bool(s.get('character_on'))
            if '[CHAR]' in base_prompt:
                base_prompt = base_prompt.replace('[CHAR]', char_keywords or 'the main character')
        full = base_prompt
        if style_suffix:
            full = f"{full}, {style_suffix}"
        if additional_p:
            full = f"{full}, {additional_p}"
        # [v7.5.1] Nano Banana 계열은 한글 텍스트 출력이 깔끔 → "no text" 제한 제거 (사용자 의도된 한글 텍스트 살림).
        # imagen4 는 한글 깨짐 → 기존대로 "no text" 유지.
        if flow_model not in ('banana-pro', 'banana2'):
            full = f"{full}, no text or letters in image"
        # scene_number: metadata 에 있으면 사용, 없으면 si+1
        scene_number = s.get('scene_number', si_int + 1)
        try:
            scene_number = int(scene_number)
        except Exception:
            scene_number = si_int + 1
        target_scenes.append({
            'scene_index': si_int,
            'scene_number': scene_number,
            'prompt': full,
            'has_char': has_char,
        })

    if not target_scenes:
        # 진단 정보
        first_scene_keys = list(scenes_meta[0].keys()) if scenes_meta else []
        return jsonify({
            'success': False,
            'error': f'대상 씬에 image_prompt 없음 (씬 {len(scenes_meta)}개, 인덱스 {scene_indices}, 첫 씬 키: {first_scene_keys})',
        }), 400

    # Bearer 토큰
    token = _flow_get_bearer()
    if not token:
        return jsonify({'success': False, 'whisk_expired': True, 'error': 'Bearer 발급 실패'}), 401

    # [v1.4 fix] 캐릭터 ref 만 imageInputs 로 넘김. 화풍 ref 는 텍스트(style_keywords) 로만 처리.
    # 이유: 화풍 레퍼런스 이미지에 캐릭터/사물이 있으면 모델이 그걸 같이 복사 (bleed) 함.
    # Whisk pipeline 도 같은 이유로 style_ref 이미지는 안 넘기고 style_keywords 텍스트만 사용.
    char_media_id  = None
    has_any_char = any(s['has_char'] for s in target_scenes)
    if has_any_char and character_ref_b64:
        try:
            char_media_id = _flow_upload_image(token, FLOW_PROJECT_ID, character_ref_b64)
        except Exception as e:
            _log_error(f'[flow_batch_storyboard] char ref upload 실패: {e}', '')

    # Flow API 호출
    aspect_id = _FLOW_ASPECT.get(ratio or '9:16', _FLOW_ASPECT['9:16'])
    model_id  = _FLOW_MODELS.get(flow_model, _FLOW_MODELS['banana-pro'])
    # [v1.4 fix] 씬별 image_inputs — 캐릭터 ref 만 첨부 (has_char 시).
    # 화풍 ref 는 imageInputs 에 안 넣음 (텍스트 style_keywords 만 사용 → 캐릭터 bleed 방지)
    def _build_inputs(ts):
        out = []
        if ts['has_char'] and char_media_id:
            out.append({'name': char_media_id})
        return out
    # [Flow v1.5] payload 는 _call_flow 헬퍼 안에서 매번 새로 생성 (씬 subset 대응 + fresh batchId)

    # [Flow v1.5 — Plan A] batch 호출을 helper 로 분리. 실패 시 per-scene 폴백 가능.
    def _call_flow(scenes_subset, _recaptcha_token):
        """주어진 씬 리스트에 대해 1번 Flow API 호출. (media_list, error_body) 반환."""
        _ctx = {
            'recaptchaContext': {'token': _recaptcha_token, 'applicationType': 'RECAPTCHA_APPLICATION_TYPE_WEB'},
            'projectId': FLOW_PROJECT_ID, 'tool': 'PINHOLE',
            'sessionId': ';' + str(int(_t.time() * 1000)),
        }
        _payload = {
            'clientContext': _ctx,
            'mediaGenerationContext': {'batchId': str(_u.uuid4())},
            'useNewMedia': True,
            'requests': [{
                'clientContext':    _ctx,
                'imageModelName':   model_id,
                'imageAspectRatio': aspect_id,
                'structuredPrompt': {'parts': [{'text': ts['prompt']}]},
                'seed':             _rnd.randint(0, 2147483647),
                'imageInputs':      _build_inputs(ts),
            } for ts in scenes_subset],
        }
        try:
            # [v7.5.9] 헤더 패딩 — Chrome 흉내. Google 봇탐지가 빈약한 헤더(3개)만으로 자동화 도구로 분류하던 케이스 대응.
            # Why: 2026-05-06 형님 PC + 사용자 PC 동시 403 + Sorry HTML 발생. 다른 계정/IP 인데 같은 응답 →
            #      공통 분모는 "TubeUp 의 요청 형식". 진짜 Chrome 이 보내는 헤더 (User-Agent / Sec-Ch-Ua / Referer / Accept-Language)
            #      를 흉내내서 reCAPTCHA Enterprise 가 사람으로 인식하도록.
            _resp = _r_b.post(
                f'{_FLOW_ENDPOINT_BASE}/projects/{FLOW_PROJECT_ID}/flowMedia:batchGenerateImages',
                headers={
                    'Authorization':       f'Bearer {token}',
                    'Content-Type':        'application/json',
                    'Origin':              'https://labs.google',
                    'Referer':             'https://labs.google/fx/tools/flow',
                    'User-Agent':          'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36',
                    'Accept':              '*/*',
                    'Accept-Language':     'ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7',
                    'Sec-Ch-Ua':           '"Chromium";v="130", "Google Chrome";v="130", "Not?A_Brand";v="99"',
                    'Sec-Ch-Ua-Mobile':    '?0',
                    'Sec-Ch-Ua-Platform':  '"Windows"',
                    'Sec-Fetch-Dest':      'empty',
                    'Sec-Fetch-Mode':      'cors',
                    'Sec-Fetch-Site':      'same-origin',
                },
                json=_payload, timeout=240,
            )
            if not _resp.ok:
                # [v4.7.6] 401 deadlock 디버깅: Flow API 응답 코드 + Bearer 꼬리 8자 + 사용 쿠키 길이 기록
                # [v7.5.9] reCAPTCHA 토큰 길이/꼬리도 함께 기록 — 빈 토큰 / 짧은 토큰 / 정상 길이 토큰 구분.
                #          정상 reCAPTCHA Enterprise 토큰은 보통 600~1500자 범위. 100자 이하면 발급 실패 의심.
                try:
                    _tok_tail = (token or '')[-8:]
                    _ck_len = len(WHISK_SESSION_COOKIE) if WHISK_SESSION_COOKIE else 0
                    _rc_tok = _recaptcha_token or ''
                    _rc_len = len(_rc_tok)
                    _rc_tail = _rc_tok[-12:] if _rc_tok else ''
                    _log(f'[Flow/api] FAIL status={_resp.status_code} size={len(scenes_subset)} tok…{_tok_tail} cookie_len={_ck_len} recaptcha_len={_rc_len} recaptcha…{_rc_tail} body={_resp.text[:200]}')
                except Exception: pass
                return [], _resp.text[:1000]
            try: _log(f'[Flow/api] OK size={len(scenes_subset)}')
            except Exception: pass
            return (_resp.json().get('media') or []), None
        except Exception as _e:
            try: _log_error(f'[Flow/api] EXCEPTION: {_e}', '')
            except Exception: pass
            return [], f'exception: {_e}'

    media_list = []
    failed_scenes = []  # PROMINENT_PEOPLE 등으로 개별 실패한 씬

    # [Flow v1.6 — Binary Search] 콘텐츠 필터 실패 시 이진 분할로 나쁜 씬 분리.
    # 평균 3-5회 호출로 끝 (완전 sequential 1+8=9회 대비 빠름).
    # 동작: batch 실패 → 절반씩 나눠 재시도 → 좋은 절반은 한 번에 통과, 나쁜 절반만 더 분할.
    def _is_filter_error(err):
        return err and ('PROMINENT_PEOPLE_FILTER' in err or 'SAFETY_FILTER' in err or 'BLOCKED' in err)

    # [v7.4.6] Flow 분당 throttle 감지 — 첫 batch 성공 후 두 번째 batch 에서 429 나는 케이스 처리
    # USER_REQUESTS_THROTTLED 는 빈도 제한이지 일일한도 소진이 아니므로 잠시 대기 후 재시도하면 통과 가능
    def _is_throttle_error(err):
        if not err: return False
        return ('RESOURCE_EXHAUSTED' in err
                or 'USER_REQUESTS_THROTTLED' in err
                or '"code": 429' in err
                or "'code': 429" in err)

    def _filter_reason(err):
        if not err:
            return 'API'
        if 'PROMINENT_PEOPLE' in err: return 'PROMINENT_PEOPLE'
        if 'SAFETY' in err or 'BLOCKED' in err: return 'SAFETY'
        return 'API'

    def _try_batch_recursive(subset, depth=0):
        """이진 분할로 batch 시도. (성공한 (ts, media_item) 리스트, 실패 dict 리스트) 반환."""
        if not subset:
            return [], []
        try:
            _tok = _flow_request_recaptcha_token(action='IMAGE_GENERATION', timeout_sec=60)
        except Exception as _re:
            return [], [{'scene_number': ts['scene_number'], 'reason': 'recaptcha', 'detail': str(_re)[:200]} for ts in subset]
        _media, _err = _call_flow(subset, _tok)
        if not _err:
            # 전체 성공
            _log(f'[flow_batch/binary] depth={depth} size={len(subset)} OK')
            pairs = []
            for i, ts in enumerate(subset):
                pairs.append((ts, _media[i] if i < len(_media) else None))
            return pairs, []
        # 실패 분석
        if _is_filter_error(_err):
            if len(subset) == 1:
                # 단일 씬이 차단 — 더 분할 불가
                _log(f'[flow_batch/binary] depth={depth} single scene 차단: scene={subset[0]["scene_number"]} reason={_filter_reason(_err)}')
                return [], [{'scene_number': subset[0]['scene_number'], 'reason': _filter_reason(_err), 'detail': _err[:200]}]
            # 분할
            mid = len(subset) // 2
            _log(f'[flow_batch/binary] depth={depth} size={len(subset)} 차단 → {mid}+{len(subset)-mid} 분할')
            left_ok, left_fail   = _try_batch_recursive(subset[:mid], depth + 1)
            right_ok, right_fail = _try_batch_recursive(subset[mid:], depth + 1)
            return left_ok + right_ok, left_fail + right_fail
        # 비-필터 에러 (Bearer 만료, 네트워크 등) — 더 진행 못 함
        return [], [{'scene_number': ts['scene_number'], 'reason': 'API', 'detail': _err[:200]} for ts in subset]

    # 메인 batch 시도
    _initial_media, _initial_err = _call_flow(target_scenes, recaptcha_token)

    # [v7.4.6] throttle 시 서버측 60초 대기 후 1회 재시도 — 분당 한도는 시간 지나면 풀림
    if _initial_err and _is_throttle_error(_initial_err):
        _log(f'[flow_batch] 분당 throttle 감지 → 60초 대기 후 1회 재시도 (씬 {len(target_scenes)}개)')
        _t.sleep(60)
        try:
            _retry_token = _flow_request_recaptcha_token(action='IMAGE_GENERATION', timeout_sec=60)
            _initial_media, _initial_err = _call_flow(target_scenes, _retry_token)
            if not _initial_err:
                _log(f'[flow_batch] 60초 재시도 성공')
        except Exception as _re_err:
            _initial_err = f'recaptcha 재발급 실패: {_re_err}'

    if not _initial_err:
        media_list = _initial_media
    else:
        if _is_filter_error(_initial_err):
            _log(f'[flow_batch] 첫 batch 차단 → binary search 폴백 시작 (총 {len(target_scenes)}개)')
            ok_pairs, failed_scenes = _try_batch_recursive(target_scenes, depth=0)
            # ok_pairs 를 target_scenes 순서로 재정렬 + media_list 구성
            ok_map = {id(ts): media_item for ts, media_item in ok_pairs}
            media_list = [ok_map.get(id(ts)) for ts in target_scenes]
        elif _is_throttle_error(_initial_err):
            # [v7.4.6] 60초 대기 후 재시도도 throttle → 프런트에 throttled 플래그 전달
            # 프런트가 90초 더 대기 후 같은 batch 재시도 (최대 2회)
            _log(f'[flow_batch] 60초 재시도 후에도 throttle 지속 → 프런트로 throttled 응답')
            return jsonify({
                'success': False,
                'throttled': True,
                'retry_after': 90,
                'error': 'Google Flow 분당 한도 — 잠시 후 자동 재시도'
            }), 200
        else:
            # 다른 에러 (네트워크/Bearer 만료 등) — 즉시 반환
            return jsonify({'success': False, 'error': f'Flow API: {_initial_err[:500]}'}), 500
    generated = []
    for i, item in enumerate(media_list):
        if i >= len(target_scenes):
            break
        ts = target_scenes[i]
        # [v1.4] binary search 폴백 시 차단된 씬은 media_list[i] = None
        # → item.get(...) 크래시 방지. 해당 씬은 더미로 남기고 skip.
        if not item:
            continue
        g = (item.get('image') or {}).get('generatedImage') or {}
        img_bytes = None
        if g.get('fifeUrl'):
            try:
                ir = _r_b.get(g['fifeUrl'], timeout=30)
                if ir.ok:
                    img_bytes = ir.content
            except Exception:
                pass
        if not img_bytes and (g.get('encodedImage') or g.get('imageBytes')):
            try:
                img_bytes = _b64.b64decode(g.get('encodedImage') or g.get('imageBytes'))
            except Exception:
                pass
        if not img_bytes:
            continue
        out_path = os.path.join(task_dir, f"scene_{ts['scene_number']}.png")
        try:
            with open(out_path, 'wb') as wf:
                wf.write(img_bytes)
            generated.append({
                'scene_index': ts['scene_index'],
                'scene_number': ts['scene_number'],
                'image_url': f"/static/outputs/{task_id}/scene_{ts['scene_number']}.png?v={int(_t.time())}",
            })
        except Exception as e:
            _log_error(f'[flow_batch_storyboard] 저장 실패 scene_{ts["scene_number"]}: {e}', '')

    # metadata.json 의 image_url 갱신
    # [v1.3 root fix] scene_number (1-based) 만 사용 — TubeUp 기본 식별자.
    # scene_index 같은 자체 정의 키 제거. 씬에 scene_number 없으면 위치+1 로 폴백.
    try:
        for g_item in generated:
            target_sn = g_item['scene_number']
            for i, s in enumerate(scenes_meta):
                sn = s.get('scene_number')
                if sn is None:
                    sn = i + 1  # 위치 기반 폴백 (1-based)
                try:
                    if int(sn) == target_sn:
                        s['image_url']    = g_item['image_url']
                        s['image_failed'] = False
                        break
                except Exception:
                    continue
        meta['scenes'] = scenes_meta
        with open(meta_path, 'w', encoding='utf-8') as wf:
            json.dump(meta, wf, ensure_ascii=False, indent=2)
    except Exception as e:
        _log_error(f'[flow_batch_storyboard] metadata 갱신 실패: {e}', '')

    # task_status_store 갱신 — 프론트 폴링(_pollStep) 이 scene_assets 으로 실시간 그리드 갱신
    try:
        from video_maker import task_status_store
    except Exception:
        task_status_store = {}
    st = task_status_store.get(task_id) or {}
    if st:
        existing_assets = st.get('scene_assets') or []
        # [Flow v1.5] 실패한 씬도 image_failed=true + 사유와 함께 scene_assets 에 추가
        # 프론트가 scene_assets 에서 image_failed 보고 "더미" 표시 + 이유 툴팁
        seen_nums = {a.get('scene_number') for a in existing_assets}
        for fs in failed_scenes:
            sn = fs.get('scene_number')
            reason = fs.get('reason', 'API')
            reason_msg = {
                'PROMINENT_PEOPLE': '공인 인물 콘텐츠 필터 차단 (대본의 인물 이름 일반화 필요)',
                'SAFETY':           'Google 안전 필터 차단 (프롬프트 내용 다듬기 필요)',
                'API':              'Flow API 호출 실패',
            }.get(reason, reason)
            entry = {
                'scene_number':       sn,
                'image':              '',  # 실패 → URL 없음
                'image_failed':       True,
                'image_fail_reason':  reason,
                'image_fail_message': reason_msg,
            }
            if sn in seen_nums:
                for a in existing_assets:
                    if a.get('scene_number') == sn:
                        a.update(entry)
                        break
            else:
                existing_assets.append(entry)
                seen_nums.add(sn)
        for g_item in generated:
            if g_item['scene_number'] in seen_nums:
                # 갱신
                for a in existing_assets:
                    if a.get('scene_number') == g_item['scene_number']:
                        a['image']        = g_item['image_url']
                        a['image_failed'] = False
                        break
            else:
                existing_assets.append({
                    'scene_number': g_item['scene_number'],
                    'image':        g_item['image_url'],
                    'image_failed': False,
                })
        st['scene_assets'] = existing_assets
        prev_done = int(st.get('flow_done', 0))
        new_done  = prev_done + len(generated)
        total     = int(st.get('flow_total', 0)) or 1
        st['flow_done'] = new_done
        st['progress']  = min(95, 10 + int(85 * new_done / total))
        st['message']   = f'Flow 이미지 생성 중... ({new_done}/{total})'
        if new_done >= total:
            st['status']    = 'done'
            st['completed'] = True
            st['progress']  = 100
            st['message']   = f'Flow 스토리보드 완료: {total}장'
            # [Flow v1.2 fix] 'done' 상태일 때 frontend _pollStep 이 d.scenes 를 사용함 →
            # metadata.json 의 최신 scenes 를 task_status_store 에 포함시켜 빈 그리드 방지.
            try:
                if os.path.isfile(meta_path):
                    with open(meta_path, 'r', encoding='utf-8') as _mf:
                        _final_meta = json.load(_mf)
                    st['scenes'] = _final_meta.get('scenes') or []
            except Exception as _e_st:
                _log_error(f'[flow_batch] status scenes 채움 실패: {_e_st}', '')
        task_status_store[task_id] = st

    # [Flow v1.5] 부분 성공 정보 — 일부 씬이 콘텐츠 필터로 실패한 경우
    _resp_obj = {
        'success':    True,
        'generated':  generated,
        'count':      len(generated),
        'requested':  len(target_scenes),
        'elapsed_ms': int((_t.time() - t0) * 1000),
    }
    if failed_scenes:
        _resp_obj['partial']        = True
        _resp_obj['failed_scenes']  = failed_scenes
        _bad_nums = ', '.join(f"씬 {f['scene_number']}" for f in failed_scenes)
        _reason_kinds = sorted({f['reason'] for f in failed_scenes})
        _resp_obj['warning']        = (
            f'⚠️ {len(failed_scenes)}개 씬이 콘텐츠 필터에 차단됐습니다 ({_bad_nums}). '
            f'이유: {", ".join(_reason_kinds)}. 해당 씬에서 "AI 프롬프트" 클릭 → 인물 이름 일반화 후 "재생성" 해주세요.'
        )
    return jsonify(_resp_obj)


# ── [Flow v1.0 끝] ─────────────────────────────────────────────────────────


@app.route('/api/local/get_ai_keys_status', methods=['GET'])
def api_get_ai_keys_status():
    """설정된 AI 키 상태 반환"""
    return jsonify({
        'gemini': bool(GEMINI_API_KEY),
        'claude': bool(CLAUDE_API_KEY),
    })

@app.route('/api/local/get_tts_providers', methods=['GET'])
def api_get_tts_providers():
    """현재 사용 가능한 TTS 제공자 목록 반환"""
    providers = [{'id': 'aws_polly', 'name': 'AWS Polly', 'available': bool(AWS_POLLY_ACCESS_KEY)}]
    if ELEVENLABS_API_KEY:
        providers.append({'id': 'elevenlabs', 'name': 'ElevenLabs', 'available': True})
    else:
        providers.append({'id': 'elevenlabs', 'name': 'ElevenLabs (키 미설정)', 'available': False})
    return jsonify({
        'providers': providers,
        'has_aws_polly': bool(AWS_POLLY_ACCESS_KEY),
        'has_elevenlabs': bool(ELEVENLABS_API_KEY),
    })

@app.route('/api/local/elevenlabs_voices', methods=['GET'])
def api_elevenlabs_voices():
    """ElevenLabs 음성 목록 반환 — 한국어 라벨 + 커뮤니티 한국어 음성 포함"""
    if not ELEVENLABS_API_KEY:
        return jsonify({'success': False, 'error': 'ElevenLabs API 키가 설정되지 않았습니다.', 'voices': []})

    # 한국어 번역 매핑
    GENDER_KR = {'male': '남성', 'female': '여성', 'non-binary': '논바이너리'}
    AGE_KR = {'young': '젊은', 'middle aged': '중년', 'middle-aged': '중년', 'old': '노년', 'young adult': '청년'}
    ACCENT_KR = {
        'american': '미국', 'british': '영국', 'australian': '호주',
        'irish': '아일랜드', 'indian': '인도', 'african': '아프리카',
        'korean': '한국', 'japanese': '일본', 'chinese': '중국',
        'swedish': '스웨덴', 'german': '독일', 'french': '프랑스',
        'italian': '이탈리아', 'spanish': '스페인', 'portuguese': '포르투갈',
    }
    DESC_KR = {
        'calm': '차분한', 'deep': '깊은', 'warm': '따뜻한', 'soft': '부드러운',
        'strong': '강렬한', 'confident': '자신감 있는', 'gentle': '온화한',
        'crisp': '또렷한', 'smooth': '매끄러운', 'bright': '밝은',
        'expressive': '표현력 풍부한', 'authoritative': '권위 있는',
        'casual': '편안한', 'friendly': '친근한', 'serious': '진지한',
        'energetic': '활기찬', 'soothing': '편안한', 'raspy': '허스키한',
        'husky': '허스키한', 'melodic': '감미로운', 'clear': '맑은',
        'pleasant': '쾌활한', 'cheerful': '밝고 쾌활한',
        'narrative': '내레이션', 'narration': '내레이션',
    }
    USE_CASE_KR = {
        'narration': '내레이션', 'audiobook': '오디오북', 'news': '뉴스',
        'conversational': '대화', 'characters': '캐릭터', 'meditation': '명상',
        'interactive': '인터랙티브', 'informative': '정보전달', 'social media': '소셜미디어',
        'animation': '애니메이션', 'gaming': '게임', 'documentary': '다큐멘터리',
    }
    # 한국어 발음 추천 음성 ID 목록 (premade 중 한국어 잘하는 음성)
    KR_RECOMMENDED = {
        'nPczCjzI2devNBz1zQrb': '한국어 추천⭐',  # Brian
        'pFZP5JQI7iQjnR478szs': '한국어 추천⭐',  # Lily
        'JBFqnCBsd6RMkjVDRZzb': '한국어 추천⭐',  # George
        'EXAVITQu4vr4xnSDxMaL': '한국어 추천⭐',  # Sarah
        'onwK4e9ZLuTAKqWW03F9': '한국어 추천⭐',  # Daniel
        'XB0fDUnXU5powFXDhCwa': '한국어 추천⭐',  # Charlotte
        'cgSgspJ2msm6clMCkdEp': '한국어 추천⭐',  # Jessica
        'iP95p4xoKVk53GoZ742B': '한국어 추천⭐',  # Chris
    }

    def translate_label(val, mapping):
        if not val:
            return ''
        return mapping.get(val.lower().strip(), val)

    def build_desc_kr(labels, voice_id):
        """한국어 설명 문자열 조합"""
        parts = []
        gender = translate_label(labels.get('gender', ''), GENDER_KR)
        age = translate_label(labels.get('age', ''), AGE_KR)
        accent = translate_label(labels.get('accent', ''), ACCENT_KR)
        desc = translate_label(labels.get('description', ''), DESC_KR)
        use_case = translate_label(labels.get('use_case', ''), USE_CASE_KR)
        if age:
            parts.append(age)
        if gender:
            parts.append(gender)
        if desc:
            parts.append(desc)
        if accent:
            parts.append(f'({accent})')
        if use_case:
            parts.append(f'· {use_case}')
        kr_tag = KR_RECOMMENDED.get(voice_id, '')
        if kr_tag:
            parts.append(kr_tag)
        return ' '.join(parts)

    try:
        import requests as _req

        # CURATED 음성의 preview_url만 API에서 조회
        resp = _req.get(
            'https://api.elevenlabs.io/v1/voices',
            headers={'xi-api-key': ELEVENLABS_API_KEY},
            timeout=15
        )
        preview_map = {}
        if resp.status_code == 200:
            for v in resp.json().get('voices', []):
                preview_map[v['voice_id']] = v.get('preview_url', '')

        # ── 사용자 선정 19개 음성만 반환 (그룹 구분 없이 나열) ──
        CURATED_KR_VOICES = [
            {'voice_id': '5XgfKMHL4qnyg2mabE5t', 'name': 'Steven', 'gender': '남성',
             'desc_kr': '🎙️ 남성 · 안정적이고 따뜻한 강의/팟캐스트 톤'},
            {'voice_id': '8jHHF8rMqMlg8if2mOUe', 'name': 'Han', 'gender': '여성',
             'desc_kr': '🌟 여성 · 자연스럽고 캐주얼한 대화체'},
            {'voice_id': '4JJwo477JUAx3HV0T7n7', 'name': 'Yohan Koo', 'gender': '남성',
             'desc_kr': '📊 남성 · 자신감 있고 명확한 권위 있는 톤'},
            {'voice_id': 'uyVNoMrnUku1dZyVEXwD', 'name': 'Anna Kim', 'gender': '여성',
             'desc_kr': '💜 여성 · 따뜻하고 차분한 한국 여성 내레이션'},
            {'voice_id': 'ZZ4xhVcc83kZBfNIlIIz', 'name': 'Manbo', 'gender': '남성',
             'desc_kr': '🌟 남성 · 밝고 유쾌한 중년 남성 캐릭터'},
            {'voice_id': 'UmYoqGlufKxhJ6NCx5Mv', 'name': 'Jang Ho', 'gender': '남성',
             'desc_kr': '🎭 남성 · 허스키하고 강렬한 동기부여 톤'},
            {'voice_id': 'iWLjl1zCuqXRkW6494ve', 'name': 'Jisoo', 'gender': '여성',
             'desc_kr': '🌟 여성 · 밝고 또렷한 젊은 한국 여성 목소리'},
            {'voice_id': 'QPFsEL6IBxlT15xfiD6C', 'name': 'Hana Lee', 'gender': '여성',
             'desc_kr': '🌟 여성 · 자연스럽고 명랑한 한국 표준 발음'},
            {'voice_id': 'm3gJBS8OofDJfycyA2Ip', 'name': 'Taehyung', 'gender': '남성',
             'desc_kr': '🌟 남성 · 친근하고 자연스러운 젊은 남성 목소리'},
            {'voice_id': 'r2b2z8wPmZeh7CQksHSs', 'name': 'Brian', 'gender': '남성',
             'desc_kr': '📊 남성 · 중립적이고 안정감 있는 설명형 톤'},
            {'voice_id': 'UBZMF8M0D0idRqxTQDY7', 'name': 'Jerry B.', 'gender': '남성',
             'desc_kr': '🌟 남성 · 밝고 에너지 넘치는 상업용 보이스'},
            {'voice_id': '4wf10lgibMnboGJGCLrP', 'name': 'Farah', 'gender': '여성',
             'desc_kr': '🌟 여성 · 부드럽고 따뜻한 아랍어/다국어 음성'},
            {'voice_id': 'Rwqd9wksd18jej9ZWfbo', 'name': 'Christian', 'gender': '남성',
             'desc_kr': '🌟 남성 · 역동적인 엔터테인먼트/방송 스타일'},
            {'voice_id': 'k8cFOyAg7B9qwBlDDNTC', 'name': 'Miguel', 'gender': '남성',
             'desc_kr': '🌟 남성 · 깊고 풍성한 영화/광고 내레이션'},
            {'voice_id': 'RBnMinrYKeccY3vaUxlZ', 'name': 'Sakura', 'gender': '여성',
             'desc_kr': '🌟 여성 · 젊고 자연스러운 일본어 스타일'},
            {'voice_id': '8FuuqoKHuM48hIEwni5e', 'name': 'Shohei', 'gender': '남성',
             'desc_kr': '🌟 남성 · 따뜻하고 허스키한 일본어 스타일'},
            {'voice_id': 'gARvXPexe5VF3cKZBian', 'name': 'Mitsuki', 'gender': '여성',
             'desc_kr': '🌟 여성 · 활기차고 또렷한 일본어 스타일'},
            {'voice_id': 'B8gJV1IhpuegLxdpXFOE', 'name': 'Kuon', 'gender': '여성',
             'desc_kr': '🌟 여성 · 명랑하고 안정적인 일본어 스타일'},
            {'voice_id': '9pDzHy2OpOgeXM8SeL0t', 'name': 'Borges', 'gender': '남성',
             'desc_kr': '🌟 남성 · 차분하고 자신감 있는 브라질 남성 목소리'},
        ]

        voices = []
        for cv in CURATED_KR_VOICES:
            voices.append({
                'voice_id': cv['voice_id'],
                'name': cv['name'],
                'preview_url': preview_map.get(cv['voice_id'], ''),
                'desc_kr': cv['desc_kr'],
                'gender': cv['gender'],
                'group': 'curated',
            })

        return jsonify({'success': True, 'voices': voices,
                        'counts': {'curated': len(voices)}})
    except Exception as e:
        _log_error(f"[elevenlabs_voices] {e}", traceback.format_exc())
        return jsonify({'success': False, 'error': str(e), 'voices': []})




# ═══════════════════════════════════════════════════════════
# ── GEMINI KEY API (기존 UI 호환용) ────────────────────────
# ═══════════════════════════════════════════════════════════

@app.route('/api/gemini_key', methods=['GET'])
def api_get_gemini_key():
    return jsonify({'success': True, 'gemini_api_key': GEMINI_API_KEY})

@app.route('/api/gemini_key', methods=['POST'])
def api_save_gemini_key():
    """기존 웹 UI 호환 - 로컬에서는 config.json 업데이트"""
    global GEMINI_API_KEY
    data = request.json or {}
    new_key = data.get('gemini_api_key', '').strip()
    if new_key:
        GEMINI_API_KEY = new_key
        try:
            with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
                cfg = json.load(f)
            cfg['gemini_api_key'] = new_key
            with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
                json.dump(cfg, f, ensure_ascii=False, indent=2)
        except Exception as e:
            print(f"[config] 저장 실패: {e}")
    return jsonify({'success': True})

@app.route('/api/validate_gemini_key', methods=['POST'])
def api_validate_gemini_key():
    data = request.json or {}
    key = data.get('api_key', '').strip()
    if not key:
        return jsonify({'valid': False, 'error': '키를 입력해주세요.'})
    try:
        from google import genai as _g
        from google.genai import types as _t
        client = _g.Client(api_key=key)
        _gemini_generate_with_retry(
            client, 'gemini-2.5-flash',
            contents='ping',
            config=_t.GenerateContentConfig(max_output_tokens=5)
        )
        return jsonify({'valid': True})
    except Exception as e:
        return jsonify({'valid': False, 'error': str(e)})

# ── keys API (기존 UI 호환) ────────────────────────────────────────────────
@app.route('/api/keys', methods=['GET'])
def api_keys_get():
    keys_file = os.path.join(DATA_DIR, 'api_keys.json')
    stored = []
    if os.path.exists(keys_file):
        try:
            with open(keys_file, 'r', encoding='utf-8') as f:
                stored = json.load(f)
        except Exception:
            stored = []

    key_details = []
    for k in stored:
        key_details.append({
            'key': k,
            'usage': 0,
            'is_exhausted': False,
            'is_active': (k == GEMINI_API_KEY),
        })
    return jsonify({'keys': stored, 'key_details': key_details, 'system_key': None})

@app.route('/api/keys', methods=['POST'])
def api_keys_post():
    data = request.get_json(silent=True) or {}
    new_key = data.get('api_key', '').strip()
    if not new_key:
        return jsonify({'status': 'error', 'message': '키를 입력하세요.'}), 400

    keys_file = os.path.join(DATA_DIR, 'api_keys.json')
    stored = []
    if os.path.exists(keys_file):
        try:
            with open(keys_file, 'r', encoding='utf-8') as f:
                stored = json.load(f)
        except Exception:
            stored = []

    if new_key in stored:
        return jsonify({'status': 'error', 'message': '이미 등록된 키입니다.'})

    stored.append(new_key)
    with open(keys_file, 'w', encoding='utf-8') as f:
        json.dump(stored, f)

    return jsonify({'status': 'success'})

@app.route('/api/keys', methods=['DELETE'])
def api_keys_delete():
    data = request.get_json(silent=True) or {}
    del_key = data.get('api_key', '').strip()

    keys_file = os.path.join(DATA_DIR, 'api_keys.json')
    stored = []
    if os.path.exists(keys_file):
        try:
            with open(keys_file, 'r', encoding='utf-8') as f:
                stored = json.load(f)
        except Exception:
            stored = []

    stored = [k for k in stored if k != del_key]
    with open(keys_file, 'w', encoding='utf-8') as f:
        json.dump(stored, f)

    return jsonify({'status': 'success'})

@app.route('/api/keys/select', methods=['POST'])
def api_keys_select():
    return jsonify({'success': True})

@app.route('/api/plan_info')
def api_plan_info():
    # [v1.0.72] 하드코딩 제거 → launcher에서 주입된 실제 서버 값 사용
    # 이전: {'plan': 'creator', 'remaining_days': 9999} → 항상 고정값
    # 수정: USER_PLAN / USER_REMAINING_DAYS는 서버 verify-license API에서 받은 실제 값
    return jsonify({
        'plan': USER_PLAN,
        'remaining_days': USER_REMAINING_DAYS,
        'is_creator': USER_PLAN in ('creator', 'premium')
    })

# ═══════════════════════════════════════════════════════════
# ── 영상 생성 API ──────────────────────────────────────────
# ═══════════════════════════════════════════════════════════

# 로컬 앱 전용: ref 이미지를 즉시 서버에 저장, 토큰으로만 payload 전달
# (localStorage / fetch body 크기 문제 우회)
_ref_image_store: dict = {}


def _coerce_kw_str(v) -> str:
    """[v7.5.2] character_keywords / style_keywords / char_style_keywords / analyzed_text 자리에
    dict 가 흘러들어오는 사고를 무력화하는 강제 문자열 변환 헬퍼.

    Why: v7.3.14 에서 _analyze_character_image 가 str → dict {description, face_bbox, image_size}
         로 바뀌었는데 [v7.4.4] 의 _coerce_str 방어선은 video_maker.py 의 image_prompt 자리만 막고
         keywords 자리는 비어 있었음. saved_assets POST sync fallback (라인 3928) 이 dict 를
         analyzed_text 에 그대로 박아 saved_assets.json + 클라우드 동기화 → 이후 Flow batch 에서
         meta.get('character_keywords').strip() 호출 시 'dict' object has no attribute 'strip' 폭탄.
    How to apply: keywords 류 값을 metadata/progress 에 쓰거나 .strip() 같은 str 메서드를 부르기 직전에 통과시킴.
                  dict 면 description 키 → 빈 str 폴백, 그 외는 str() 캐스팅."""
    if v is None:
        return ''
    if isinstance(v, str):
        return v
    if isinstance(v, dict):
        # _analyze_character_image dict 형태 우선 처리
        for _k in ('description', 'text', 'value'):
            _val = v.get(_k)
            if isinstance(_val, str):
                return _val
        return ''
    try:
        return str(v)
    except Exception:
        return ''

def _analyze_style_image(image_data: str) -> str:
    """화풍 이미지를 Gemini Vision으로 분석하여 스타일 키워드 텍스트 반환"""
    try:
        import base64 as _b64
        from google import genai as _genai
        from google.genai import types as _types
        api_key = GEMINI_API_KEY
        if not api_key:
            _log_error('[analyze_style_image] GEMINI_API_KEY 없음 → 분석 불가', '')
            return ''
        client = _genai.Client(api_key=api_key)
        b64 = image_data.split(',')[1] if ',' in image_data else image_data
        img_bytes = _b64.b64decode(b64)
        # MIME 감지
        mime = 'image/jpeg'
        if img_bytes[:8] == b'\x89PNG\r\n\x1a\n':
            mime = 'image/png'
        elif img_bytes[:4] == b'RIFF' and img_bytes[8:12] == b'WEBP':
            mime = 'image/webp'
        _log_error(f'[analyze_style_image] 분석 시작: mime={mime}, size={len(img_bytes)}', '')
        # [v7.2.9] 스타일 분석 프롬프트 개선: 'artistic style' → 'art TECHNIQUE'
        # 이전: lighting style, color palette 등 씬 종속 키워드까지 추출 → 모든 씬에 동일 조명 적용됨
        # 변경: rendering method, linework, shading 등 재사용 가능한 기법만 추출 (5-10개 → 5-8개)
        response = _gemini_generate_with_retry(
            client, 'gemini-2.5-flash',
            contents=[
                _types.Part.from_bytes(data=img_bytes, mime_type=mime),
                (
                    # [v7.3.11] 화풍 분석 격리 강화: 인물 외형(얼굴/옷/성별/나이/종족)은 캐릭터 채널 담당이므로
                    # 여기선 절대 언급 금지. 캐릭터 이미지 위에서 실행될 때 인물 설명이 style_keywords 에 섞여
                    # 배경 씬까지 인물이 튀어나오는 부작용 방지.
                    # [v7.5.10] 문화·언어·국적 식별자 금지 룰 추가.
                    # Why: 일본 애니풍 화풍 이미지 분석 시 "Japanese anime, manga, kawaii" 같은 문화 식별 키워드가
                    #      추출돼 Grok 한테 Style 로 전달되면, Grok 이 "Japanese" 보고 한자/히라가나 텍스트를 이미지에 자동 삽입함
                    #      (사용자가 화풍만 원하는데 일본어 자막까지 나오는 사고).
                    # 해법: 순수 기법(렌더링·색·셰이딩·라인) 키워드만 뽑게 강제. 문화·언어·국적·지역 단어 explicit 금지.
                    "Analyze this image and extract ONLY pure visual technique keywords in English. "
                    "Focus on: rendering method (e.g., 3D render, watercolor, pixel art, cel-shaded illustration, sketch, flat illustration, oil painting), "
                    "color palette type (e.g., vibrant, pastel, muted, monochrome), shading method (e.g., soft shading, hard cel-shading, gradient), "
                    "linework (e.g., clean linework, bold outlines, no outlines, sketchy lines). "
                    "DO NOT include: scene-specific lighting (sunset, night, ambient light, warm/cool lighting), "
                    "weather, time of day, atmosphere, mood, background descriptions, or composition. "
                    "STRICT EXCLUSIONS (격리): Do NOT mention any character or person — "
                    "no face, no gender, no age, no species, no clothing, no headwear, no accessories, no hairstyle. "
                    "Even if the image is a character portrait, describe ONLY the rendering technique, not the subject. "
                    "🚫 ABSOLUTELY FORBIDDEN — DO NOT use cultural, regional, ethnic, or language identifier words: "
                    "no 'Japanese', no 'Korean', no 'Chinese', no 'American', no 'European', no 'Asian', no 'Western', "
                    "no 'anime', no 'manga', no 'manhwa', no 'manhua', no 'kanji', no 'kawaii', no 'chibi' (as cultural label), "
                    "no 'Studio Ghibli', no 'Pixar', no 'Disney', no 'Marvel', no country/region/studio names. "
                    "Reason: such identifiers cause downstream image generators to inject text/script of that culture into the output. "
                    "Describe the technique using ONLY culture-neutral vocabulary "
                    "(e.g. say 'cel-shaded illustration with bold outlines' instead of 'anime style', "
                    "'soft watercolor with pastel tones' instead of 'Japanese watercolor', "
                    "'stylized 2D animation rendering' instead of 'manga art'). "
                    "Extract only the reusable art STYLE that can apply to ANY scene with any subject. "
                    "NO sentences, NO explanations, ONLY keywords. Output as a comma-separated list of 5-8 keywords."
                )
            ]
        )
        result = response.text.strip()
        _log_error(f'[analyze_style_image] 분석 성공: "{result[:100]}"', '')
        return result
    except Exception as e:
        _log_error(f'[analyze_style_image] 실패: {type(e).__name__}: {e}', '')
        return ''

def _crop_character_face(image_data_url: str, bbox: dict, padding_ratio: float = 0.15) -> str:
    """[v7.3.14] bbox 영역을 padding 추가해 크롭 → data URL 반환. 실패 시 원본 그대로.
    Whisk subject 업로드 전에 호출. 4컷 시트 환각 방지."""
    if not image_data_url or not bbox:
        return image_data_url
    try:
        from PIL import Image as _PIL
        import io as _io
        import base64 as _b64
        b64 = image_data_url.split(',')[1] if ',' in image_data_url else image_data_url
        img_bytes = _b64.b64decode(b64)
        with _PIL.open(_io.BytesIO(img_bytes)) as im:
            W, H = im.size
            x = max(0, int(bbox.get('x', 0)))
            y = max(0, int(bbox.get('y', 0)))
            w = int(bbox.get('width', 0))
            h = int(bbox.get('height', 0))
            if w <= 0 or h <= 0:
                return image_data_url
            # bbox 가 이미지 거의 전체면 크롭 의미 없음 → 원본 사용
            if w * h >= W * H * 0.85:
                return image_data_url
            # padding 추가
            pad_w = int(w * padding_ratio)
            pad_h = int(h * padding_ratio)
            left   = max(0, x - pad_w)
            top    = max(0, y - pad_h)
            right  = min(W, x + w + pad_w)
            bottom = min(H, y + h + pad_h)
            if right - left < 50 or bottom - top < 50:
                return image_data_url
            crop = im.crop((left, top, right, bottom))
            if crop.mode != 'RGB':
                crop = crop.convert('RGB')
            out = _io.BytesIO()
            crop.save(out, format='JPEG', quality=92)
            new_b64 = _b64.b64encode(out.getvalue()).decode('utf-8')
            _log_error(f'[crop_character_face] 크롭 성공: {W}x{H} → {right-left}x{bottom-top} (bbox={bbox})', '')
            return f"data:image/jpeg;base64,{new_b64}"
    except Exception as e:
        _log_error(f'[crop_character_face] 실패 → 원본 사용: {e}', '')
        return image_data_url


def _analyze_character_image(image_data: str):
    """캐릭터 이미지를 Gemini Vision으로 분석.
    [v7.3.14] 반환 타입 변경: str → dict {'description': str, 'face_bbox': dict|None, 'image_size': (w,h)|None}.
    - description: 인물 외형 묘사 (negative inclusion 포함)
    - face_bbox: 캐릭터 시트일 때 가장 정면+선명한 얼굴 컷의 bbox {x,y,width,height} (px 단위, None 가능)
    - image_size: 원본 이미지 (w, h) — bbox 검증 fallback 용
    Whisk subject 업로드 시 face_bbox 로 크롭한 단일 컷을 사용 (4컷 시트 환각 방지).
    """
    try:
        import base64 as _b64
        from google import genai as _genai
        from google.genai import types as _types
        api_key = GEMINI_API_KEY
        if not api_key:
            _log_error('[analyze_character_image] GEMINI_API_KEY 없음 → 분석 불가', '')
            return {'description': '', 'face_bbox': None, 'image_size': None}
        client = _genai.Client(api_key=api_key)
        b64 = image_data.split(',')[1] if ',' in image_data else image_data
        img_bytes = _b64.b64decode(b64)
        mime = 'image/jpeg'
        if img_bytes[:8] == b'\x89PNG\r\n\x1a\n':
            mime = 'image/png'
        elif img_bytes[:4] == b'RIFF' and img_bytes[8:12] == b'WEBP':
            mime = 'image/webp'
        # 원본 이미지 크기 (bbox 검증/크롭에 필요)
        _img_size = None
        try:
            from PIL import Image as _PIL
            import io as _io
            with _PIL.open(_io.BytesIO(img_bytes)) as _im:
                _img_size = _im.size  # (w, h)
        except Exception:
            pass
        _log_error(f'[analyze_character_image] 분석 시작: mime={mime}, size={len(img_bytes)}, dims={_img_size}', '')
        response = _gemini_generate_with_retry(
            client, 'gemini-2.5-flash',
            contents=[
                _types.Part.from_bytes(data=img_bytes, mime_type=mime),
                (
                    # [v7.3.14] 환각 방지 + 나이 정확도 + 길이 압축 동시 적용.
                    # 이전 v7.3.11 (1096자, "late teens to early twenties"): 너무 길어 핵심 정보 노이즈,
                    # 나이 부정확, 안경 같은 흔한 환각을 negative 로 차단 못 함.
                    # 변경: 핵심 식별 정보만 + 얼굴 비율 기반 나이 + 흔한 환각 요소 negative 명시.
                    "This image may contain one character shown ONCE, or the SAME character from MULTIPLE angles/poses/cuts (a character sheet). "
                    "If multiple cuts of the same character are visible, cross-reference them and extract ONLY the INVARIANT identifying features that remain consistent across all cuts.\n\n"

                    # [v7.4.4-revert] FACE 섹션 디테일 강화 → 회귀 발생 (Whisk 가 디테일 키워드를
                    #   인간 얼굴로 해석하며 안경 환각·캐릭터 정체성 손실 → 졸라맨 같은 비전형 캐릭터엔
                    #   더 모호한 묘사가 오히려 효과 좋음). 원래의 짧은 FACE 섹션으로 원복.
                    #   다만 중복 STRICT EXCLUSIONS 정리는 유지.
                    "Write a single English paragraph (300-500 characters total) that includes EXACTLY these layers in order:\n"
                    "1. AGE: Use FACE PROPORTIONS (not clothing) to estimate. State explicitly as one of: "
                    "'young child (around 6-9 years old)', 'pre-teen child (around 10-12 years old)', "
                    "'young teenager (around 13-15 years old)', 'older teenager (around 16-18 years old)', "
                    "'young adult (around 19-25 years old)', 'adult (around 26-40 years old)', "
                    "'middle-aged (around 40-55 years old)', 'elderly (60+ years old)'. "
                    "Childlike face = round soft cheeks, larger eye-to-face ratio, smaller nose, no jawline definition.\n"
                    "2. FACE: head shape, jawline (round/square/pointed), eyes (shape/size/color), eyebrows, nose, mouth — concise.\n"
                    "3. HAIR & SKIN: hair color/length (or 'mostly hidden by headwear'), skin tone.\n"
                    "4. CLOTHING: specific garment with key colors and decorative motifs (e.g. 'deep purple hanbok robe with embroidered golden dragon roundels').\n"
                    "5. HEADWEAR: exact shape and color if present.\n\n"

                    "🚫 ABSENCE STATEMENTS (CRITICAL — prevents AI hallucination): "
                    "After describing what IS present, append a comma-separated NEGATIVE list of features that are NOT present "
                    "but are commonly hallucinated by image generators. Always check and explicitly include 'no' for any of these "
                    "that are absent: glasses/eyewear, facial hair (beard/mustache/stubble), facial scars/moles/tattoos, earrings, "
                    "necklaces, face paint/makeup, gray/white hair, wrinkles, weapons in hand. "
                    "Format: 'Absent features: no glasses, no facial hair, no earrings, no facial scars, no makeup'. "
                    "If the character DOES wear something from this list, omit that item from the absence list (don't contradict).\n\n"

                    "STRICT EXCLUSIONS (격리): Do NOT mention pose, expression, action, gaze direction, background, "
                    "lighting, weather, atmosphere, mood, rendering technique, art style, color palette type, shading method, or linework.\n\n"

                    # [v7.3.14] face_bbox: 4컷 시트일 때 가장 정면+선명+클로즈업된 얼굴 컷의 좌표.
                    # Whisk subject 업로드 시 이 영역만 크롭해서 보내 환각 방지.
                    "ALSO return a face_bbox: pixel coordinates of the cut/region containing the BEST face shot "
                    "(most frontal, clearest, largest face area). If the image is a single character (not a sheet), "
                    "use the bounding box of the upper body including the full head. "
                    "Coordinates are in image pixels with origin at top-left.\n\n"

                    "Output STRICT JSON ONLY (no markdown fences, no prose). Schema:\n"
                    '{"description": "<500-700 char paragraph ending with absence statement>", '
                    '"face_bbox": {"x": <int>, "y": <int>, "width": <int>, "height": <int>}}'
                )
            ]
        )
        raw = (response.text or '').strip()
        # [v7.3.14] JSON 파싱 (Gemini 가 ```json 블록을 감싸는 경우도 대응)
        import json as _json, re as _re
        _txt = raw
        _m = _re.search(r'```(?:json)?\s*(\{.*?\})\s*```', _txt, _re.DOTALL)
        if _m:
            _txt = _m.group(1)
        else:
            # 첫 { 부터 마지막 } 까지 추출
            _s = _txt.find('{'); _e = _txt.rfind('}')
            if _s >= 0 and _e > _s:
                _txt = _txt[_s:_e+1]
        try:
            parsed = _json.loads(_txt)
        except Exception as _je:
            _log_error(f'[analyze_character_image] JSON 파싱 실패 → 전체를 description 으로 사용: {_je}; raw[:200]={raw[:200]}', '')
            return {'description': raw, 'face_bbox': None, 'image_size': _img_size}
        desc = (parsed.get('description') or '').strip()
        bbox = parsed.get('face_bbox')
        # bbox 검증: 정수 4개 + 합리적 범위
        if isinstance(bbox, dict):
            try:
                bx, by, bw, bh = int(bbox.get('x', 0)), int(bbox.get('y', 0)), int(bbox.get('width', 0)), int(bbox.get('height', 0))
                if bw < 50 or bh < 50:
                    bbox = None  # 너무 작으면 무시
                else:
                    bbox = {'x': max(0, bx), 'y': max(0, by), 'width': bw, 'height': bh}
            except Exception:
                bbox = None
        else:
            bbox = None
        _log_error(f'[analyze_character_image] 분석 성공: desc len={len(desc)}, bbox={bbox}, img={_img_size}', '')
        return {'description': desc, 'face_bbox': bbox, 'image_size': _img_size}
    except Exception as e:
        _log_error(f'[analyze_character_image] 실패: {type(e).__name__}: {e}', '')
        return {'description': '', 'face_bbox': None, 'image_size': None}

@app.route('/api/store_ref_image', methods=['POST'])
def api_store_ref_image():
    try:
        data = request.json or {}
        image_type = data.get('type', 'style')
        image_data = data.get('data', '')
        if not image_data:
            return jsonify({'success': False, 'error': '이미지 데이터가 없습니다.'}), 400
        token = f"{image_type}_{uuid.uuid4().hex[:12]}"

        # [v2.9.4] 토큰을 즉시 반환 후 분석은 백그라운드에서 실행
        # 이전: 분석이 끝날 때까지 블로킹 → JS가 charRefToken을 늦게 받아 None 전송 버그 발생
        # [v7.3.10] 비동기 분석 완료 신호용 Event 추가 — INIT 가 wait 으로 받아서 Gemini 중복 호출 방지
        import threading as _threading
        _analysis_event = _threading.Event()
        _ref_image_store[token] = {
            'data': image_data, 'text': '', 'type': image_type,
            'style_text': '', 'char_style_text': '',
            'face_bbox': None,  # [v7.3.14] 캐릭터 시트 → 정면 컷 bbox (Gemini 가 채움)
            'analysis_event': _analysis_event,
        }
        # [추적] token 발급 시점 (text='' 빈 상태) — init 빨리 호출되면 이 채로 settings 박제됨
        _log_charref(f'━━━ [STORE_REF/{image_type}] token={token} (즉시 반환, text=빈문자열, b64 len={len(image_data)})')

        # 최대 20개 유지
        while len(_ref_image_store) > 20:
            old_key = next(iter(_ref_image_store))
            del _ref_image_store[old_key]

        # 분석 백그라운드 실행
        if GEMINI_API_KEY and image_type in ('style', 'character'):
            import threading
            def _run_analysis():
                try:
                    _log_charref(f'  [STORE_REF/{image_type}] 비동기 분석 시작 token={token}')
                    if image_type == 'style':
                        analyzed_text = _analyze_style_image(image_data)
                        _log_error(f'[store_ref_image] token={token}, size={len(image_data)}, style="{analyzed_text[:80]}"', '')
                        if token in _ref_image_store:
                            _ref_image_store[token]['text'] = analyzed_text
                            _ref_image_store[token]['style_text'] = analyzed_text
                            _log_charref(f'  [STORE_REF/{image_type}] 분석 완료 token={token} text len={len(analyzed_text)} preview={analyzed_text[:60]!r}')
                        else:
                            _log_charref(f'  [STORE_REF/{image_type}] !!! 분석 끝났지만 token 이 store 에서 사라짐 (LRU 20개 초과 가능성) token={token}')
                    elif image_type == 'character':
                        # [v7.3.14] dict 반환: {'description', 'face_bbox', 'image_size'}
                        char_result = _analyze_character_image(image_data)
                        analyzed_text = (char_result.get('description') if isinstance(char_result, dict) else char_result) or ''
                        face_bbox = char_result.get('face_bbox') if isinstance(char_result, dict) else None
                        _log_error(f'[store_ref_image] token={token}, size={len(image_data)}, char="{analyzed_text[:80]}", bbox={face_bbox}', '')
                        char_style_text = _analyze_style_image(image_data)
                        _log_error(f'[store_ref_image] char_style="{char_style_text[:80]}"', '')
                        if token in _ref_image_store:
                            _ref_image_store[token]['text'] = analyzed_text
                            _ref_image_store[token]['style_text'] = char_style_text or analyzed_text
                            _ref_image_store[token]['char_style_text'] = char_style_text
                            _ref_image_store[token]['face_bbox'] = face_bbox
                            _log_charref(f'  [STORE_REF/{image_type}] 분석 완료 token={token} char_text len={len(analyzed_text)} char_style_text len={len(char_style_text)} bbox={face_bbox}')
                        else:
                            _log_charref(f'  [STORE_REF/{image_type}] !!! 분석 끝났지만 token 이 store 에서 사라짐 token={token}')
                except Exception as e:
                    _log_error(f'[store_ref_image] background analysis error: {e}', '')
                    _log_charref(f'  [STORE_REF/{image_type}] !!! 분석 예외 token={token} err={e}')
                finally:
                    # [v7.3.10] 성공/실패 무관하게 완료 신호 → INIT 가 wait 에서 벗어나 결과 사용
                    _analysis_event.set()
            threading.Thread(target=_run_analysis, daemon=True).start()
        else:
            _log_error(f'[store_ref_image] token={token}, size={len(image_data)}', '')

        return jsonify({'success': True, 'token': token})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/user/saved_assets', methods=['GET', 'POST', 'DELETE'])
def api_saved_assets():
    CLOUD_MAX_STYLES = 5
    CLOUD_MAX_CHARACTERS = 5
    CLOUD_MAX_IMAGE_BYTES = int(1.5 * 1024 * 1024)  # 1.5 MB

    saved_assets_path = os.path.join(DATA_DIR, 'saved_assets.json')
    assets_dir = os.path.join(DATA_DIR, 'static', 'outputs', 'saved_assets')
    os.makedirs(assets_dir, exist_ok=True)

    def _load_assets():
        if os.path.exists(saved_assets_path):
            try:
                with open(saved_assets_path, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception:
                return []
        return []

    def _save_assets(data_list):
        with open(saved_assets_path, 'w', encoding='utf-8') as f:
            json.dump(data_list, f, ensure_ascii=False, indent=2)

    def _get_cloud_auth():
        """cfg_secret + USER_EMAIL for cloud API auth."""
        try:
            with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
                secret = json.load(f).get('scheduler_secret', '')
            if not secret:
                _log_error('[CLOUD_AUTH] scheduler_secret이 config.json에 없음 → 클라우드 동기화 불가', '')
            if not USER_EMAIL:
                _log_error('[CLOUD_AUTH] USER_EMAIL이 비어있음 → 클라우드 동기화 불가', '')
            return secret, USER_EMAIL
        except Exception as e:
            _log_error(f'[CLOUD_AUTH] config.json 읽기 실패: {e} (CONFIG_PATH={CONFIG_PATH})', '')
            return '', USER_EMAIL

    def _cloud_sync_upload(asset_data, image_b64):
        """Background thread: upload asset to cloud."""
        def _do():
            try:
                secret, email = _get_cloud_auth()
                if not secret or not email:
                    # [v5.3.7] 인증 실패 원인 로깅 (이전: 조용히 return → 동기화 실패 원인 파악 불가)
                    _log_error(f'[CLOUD_ASSETS] 동기화 skip: secret={bool(secret)}, email={bool(email)}', '')
                    return
                import requests as _req
                resp = _req.post(
                    'https://tubeup.kr/api/cloud/saved_assets',
                    json={
                        'token': secret,
                        'email': email,
                        'type': asset_data.get('type', 'style'),
                        'name': asset_data.get('name', ''),
                        'id': asset_data.get('id', ''),
                        'image_b64': image_b64,
                        'analyzed_text': asset_data.get('analyzed_text', ''),
                        'char_style_text': asset_data.get('char_style_text', ''),
                    },
                    timeout=30
                )
                # [v5.3.7] 응답 상태 확인 (이전: 응답 무시 → 403/500 실패도 성공으로 오인)
                if resp.status_code == 200:
                    _log_error(f'[CLOUD_ASSETS] ✅ 클라우드 동기화 성공: {asset_data.get("id")}', '')
                else:
                    _log_error(f'[CLOUD_ASSETS] ❌ 동기화 실패 HTTP {resp.status_code}: {resp.text[:200]}', '')
            except Exception as e:
                _log_error(f'[CLOUD_ASSETS] 동기화 에러: {e}', '')
        threading.Thread(target=_do, daemon=True).start()

    def _cloud_sync_delete(asset_id):
        """Background thread: delete asset from cloud."""
        def _do():
            try:
                secret, email = _get_cloud_auth()
                if not secret or not email:
                    _log_error(f'[CLOUD_ASSETS] 삭제 동기화 skip: secret={bool(secret)}, email={bool(email)}', '')
                    return
                import requests as _req
                resp = _req.delete(
                    'https://tubeup.kr/api/cloud/saved_assets',
                    json={'token': secret, 'email': email, 'id': asset_id},
                    timeout=15
                )
                if resp.status_code == 200:
                    _log_error(f'[CLOUD_ASSETS] ✅ 클라우드 삭제 성공: {asset_id}', '')
                else:
                    _log_error(f'[CLOUD_ASSETS] ❌ 삭제 실패 HTTP {resp.status_code}: {resp.text[:200]}', '')
            except Exception as e:
                _log_error(f'[CLOUD_ASSETS] 삭제 에러: {e}', '')
        threading.Thread(target=_do, daemon=True).start()

    def _cloud_fetch_assets():
        """Fetch assets from cloud and merge into local cache."""
        try:
            secret, email = _get_cloud_auth()
            if not secret or not email:
                _log_error(f'[CLOUD_ASSETS] fetch skip: secret={bool(secret)}, email={bool(email)}', '')
                return None
            import requests as _req
            resp = _req.get(
                'https://tubeup.kr/api/cloud/saved_assets',
                params={'token': secret, 'email': email},
                timeout=15
            )
            if resp.status_code != 200:
                _log_error(f'[CLOUD_ASSETS] fetch 실패 HTTP {resp.status_code}: {resp.text[:200]}', '')
                return None
            data = resp.json()
            if data.get('success'):
                _log_error(f'[CLOUD_ASSETS] ✅ 클라우드에서 {len(data.get("assets",[]))}개 에셋 로드', '')
                return data
            return None
        except Exception as e:
            _log_error(f'[CLOUD_ASSETS] fetch 에러: {e}', '')
            return None

    try:
        if request.method == 'GET':
            local_assets = _load_assets()

            # [v5.3.9] 클라우드에서 에셋 가져오기 (빈 로컬 또는 이미지 누락 시)
            need_cloud_fetch = not local_assets
            if not need_cloud_fetch and local_assets:
                # 로컬 이미지 파일 존재 여부 확인 — 하나라도 누락 시 클라우드 fetch
                for a in local_assets:
                    a_url = a.get('url', '')
                    if a_url.startswith('/static/'):
                        local_path = os.path.join(DATA_DIR, a_url.lstrip('/'))
                        if not os.path.exists(local_path):
                            need_cloud_fetch = True
                            _log_error(f"[CLOUD_ASSETS] 로컬 이미지 누락 감지: {a_url}", "")
                            break

            if need_cloud_fetch:
                cloud_data = _cloud_fetch_assets()
                if cloud_data and cloud_data.get('assets'):
                    cloud_assets = cloud_data['assets']
                    # [v5.3.9] 클라우드 이미지를 로컬로 다운로드
                    for ca in cloud_assets:
                        cloud_url = ca.get('url', '')
                        if cloud_url and cloud_url.startswith('http'):
                            try:
                                import requests as _req
                                img_resp = _req.get(cloud_url, timeout=15)
                                if img_resp.status_code == 200:
                                    # Content-Type 기반 확장자 감지 (Firebase Storage URL은 확장자 없을 수 있음)
                                    ct = img_resp.headers.get('Content-Type', '')
                                    if 'jpeg' in ct or 'jpg' in ct:
                                        ext = '.jpg'
                                    elif 'webp' in ct:
                                        ext = '.webp'
                                    elif 'png' in ct:
                                        ext = '.png'
                                    elif cloud_url.endswith('.jpg') or cloud_url.endswith('.jpeg'):
                                        ext = '.jpg'
                                    elif cloud_url.endswith('.webp'):
                                        ext = '.webp'
                                    else:
                                        ext = '.png'
                                    local_filename = f"{ca['id']}{ext}"
                                    local_filepath = os.path.join(assets_dir, local_filename)
                                    with open(local_filepath, 'wb') as f:
                                        f.write(img_resp.content)
                                    ca['url'] = f"/static/outputs/saved_assets/{local_filename}"
                                    ca['thumbnail'] = ca['url']
                                    _log_error(f"[CLOUD_ASSETS] ✅ 이미지 다운로드 성공: {ca['id']}", "")
                                else:
                                    _log_error(f"[CLOUD_ASSETS] ❌ 이미지 다운로드 실패 HTTP {img_resp.status_code}: {cloud_url[:100]}", "")
                            except Exception as e:
                                _log_error(f"[CLOUD_ASSETS] ❌ 이미지 다운로드 에러: {e}", "")
                    _save_assets(cloud_assets)
                    local_assets = cloud_assets

            # Always fetch limits from cloud (if available)
            style_count = sum(1 for a in local_assets if a.get('type') == 'style')
            char_count = sum(1 for a in local_assets if a.get('type') == 'character')

            return jsonify({
                'success': True,
                'assets': local_assets,
                'limits': {
                    'max_styles': CLOUD_MAX_STYLES,
                    'max_characters': CLOUD_MAX_CHARACTERS,
                    'styles_used': style_count,
                    'characters_used': char_count,
                }
            })

        elif request.method == 'POST':
            assets = _load_assets()
            data = request.json or {}

            if data and 'data' in data:
                asset_type = data.get('type', 'style')
                name = data.get('name', f'Saved {asset_type}')
                token_or_b64 = data.get('data', '')

                # ── Limit check ──
                type_count = sum(1 for a in assets if a.get('type') == asset_type)
                max_count = CLOUD_MAX_STYLES if asset_type == 'style' else CLOUD_MAX_CHARACTERS
                if type_count >= max_count:
                    label = '화풍' if asset_type == 'style' else '캐릭터'
                    return jsonify({
                        'success': False,
                        'error': f'{label} 저장 한도({max_count}개)에 도달했습니다. 기존 항목을 삭제 후 저장해주세요.'
                    }), 400

                analyzed_text = ""
                char_style_text = ""
                image_data = token_or_b64

                # Resolve session token if present
                if token_or_b64.startswith('style_') or token_or_b64.startswith('character_'):
                    stored = _ref_image_store.get(token_or_b64)
                    if stored:
                        image_data = stored.get('data', '')
                        # [v7.5.2] in-memory store 에 혹시 dict 가 들어가있어도 무력화
                        analyzed_text = _coerce_kw_str(stored.get('text', ''))
                        char_style_text = _coerce_kw_str(stored.get('char_style_text', ''))

                if not image_data:
                    return jsonify({'success': False, 'error': 'Invalid asset data'}), 400

                import base64 as _b64
                try:
                    b64_str = image_data.split(',')[1] if ',' in image_data else image_data
                    img_bytes = _b64.b64decode(b64_str)
                except Exception as e:
                    return jsonify({'success': False, 'error': 'Failed to decode base64'}), 400

                # ── Size check → 초과 시 자동 리사이즈 ──
                if len(img_bytes) > CLOUD_MAX_IMAGE_BYTES:
                    try:
                        from PIL import Image as _PILImg
                        import io as _io
                        _pil = _PILImg.open(_io.BytesIO(img_bytes))
                        # RGBA → RGB 변환 (JPEG 저장 필요)
                        if _pil.mode in ('RGBA', 'P'):
                            _pil = _pil.convert('RGB')
                        # 비율 유지하며 축소 (긴 변 1024px 이하)
                        _max_side = 1024
                        if max(_pil.size) > _max_side:
                            _pil.thumbnail((_max_side, _max_side), _PILImg.LANCZOS)
                        # JPEG quality 조절하며 1.5MB 이하가 될 때까지
                        for _q in (85, 70, 55, 40):
                            _buf = _io.BytesIO()
                            _pil.save(_buf, format='JPEG', quality=_q)
                            if _buf.tell() <= CLOUD_MAX_IMAGE_BYTES:
                                break
                        img_bytes = _buf.getvalue()
                        b64_str = _b64.b64encode(img_bytes).decode('utf-8')
                        image_data = f'data:image/jpeg;base64,{b64_str}'
                        _log(f'[saved_assets] 이미지 자동 리사이즈: {_pil.size}, quality={_q}, {len(img_bytes)//1024}KB')
                    except Exception as _resize_e:
                        _log_error(f'[saved_assets] 이미지 리사이즈 실패: {_resize_e}', '')
                        return jsonify({
                            'success': False,
                            'error': f'이미지 크기({len(img_bytes)//1024}KB)가 1.5MB를 초과하고 자동 축소에 실패했습니다.'
                        }), 400

                # ── Fallback Analysis ──
                if not analyzed_text and GEMINI_API_KEY:
                    try:
                        if asset_type == 'style':
                            analyzed_text = _analyze_style_image(image_data)
                        elif asset_type == 'character':
                            # [v7.5.2] _analyze_character_image 는 v7.3.14 부터 dict 반환.
                            # 여기서 그대로 받아 저장하면 saved_assets.json + 클라우드에 dict 가 박혀
                            # 이후 Flow batch 에서 .strip() 호출 시 'dict' object has no attribute 'strip' 폭탄.
                            # → 다른 호출자처럼 description 만 풀어서 str 로 정규화.
                            _ar = _analyze_character_image(image_data)
                            analyzed_text = _coerce_kw_str(_ar)
                            char_style_text = _coerce_kw_str(_analyze_style_image(image_data))
                        analyzed_text = _coerce_kw_str(analyzed_text)
                        _log_error(f'[save_asset] Sync analysis computed for {asset_type}, len={len(analyzed_text)}', '')
                    except Exception as e:
                        _log_error(f'[save_asset] AI sync analysis fail: {e}', '')

                # Detect extension
                ext = '.jpg'
                if img_bytes[:8] == b'\x89PNG\r\n\x1a\n': ext = '.png'
                elif img_bytes[:4] == b'RIFF' and img_bytes[8:12] == b'WEBP': ext = '.webp'

                saved_id = f"savedasset_{uuid.uuid4().hex[:12]}"
                filename = f"{saved_id}{ext}"
                filepath = os.path.join(assets_dir, filename)
                with open(filepath, 'wb') as f:
                    f.write(img_bytes)

                url = f"/static/outputs/saved_assets/{filename}"
                new_asset = {
                    'id': saved_id,
                    'type': asset_type,
                    'name': name,
                    'url': url,
                    'thumbnail': url,
                    'token': saved_id,
                    'analyzed_text': analyzed_text,
                    'char_style_text': char_style_text,
                    'created_at': __import__('time').time()
                }
                assets.append(new_asset)
                _save_assets(assets)

                # ★ 메모리 캐시에도 등록 — 저장 직후 즉시 사용 시 파일 읽기 실패 방지
                _ref_image_store[saved_id] = {
                    'data': image_data,
                    'text': analyzed_text,
                    'type': asset_type,
                    'style_text': analyzed_text if asset_type == 'style' else char_style_text,
                    'char_style_text': char_style_text,
                }

                # ── Cloud sync (background) ──
                _cloud_sync_upload(new_asset, image_data)

                style_count = sum(1 for a in assets if a.get('type') == 'style')
                char_count = sum(1 for a in assets if a.get('type') == 'character')
                return jsonify({
                    'success': True,
                    'id': saved_id,
                    'asset': new_asset,
                    'limits': {
                        'styles_used': style_count,
                        'characters_used': char_count,
                        'max_styles': CLOUD_MAX_STYLES,
                        'max_characters': CLOUD_MAX_CHARACTERS,
                    }
                })

            return jsonify({'success': False, 'error': 'Invalid request format. Provide base64 data.'}), 400

        elif request.method == 'DELETE':
            asset_id = request.args.get('id', '')
            if not asset_id:
                return jsonify({'success': False, 'error': 'id parameter is required'}), 400

            assets = _load_assets()
            new_assets = [a for a in assets if a.get('id') != asset_id]
            if len(assets) != len(new_assets):
                _save_assets(new_assets)
                # ── Cloud sync delete (background) ──
                _cloud_sync_delete(asset_id)
                return jsonify({'success': True})
            return jsonify({'success': False, 'error': 'Asset not found'}), 404

    except Exception as e:
        _log_error(f"[/api/user/saved_assets] {e}", traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

# 이미 보고된 task_id 추적 (중복 보고 방지)
_reported_video_tasks: set = set()

def _report_gemini_use_to_cloud():
    """비디오 생성 완료 시 클라우드에 Gemini 사용 1회 보고 (비동기)."""
    def _do_report():
        try:
            if not USER_EMAIL:
                return
            # SCHEDULER_SECRET은 config.json에 저장
            cfg_secret = ''
            try:
                with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
                    cfg_secret = json.load(f).get('scheduler_secret', '')
            except Exception:
                pass
            if not cfg_secret:
                return
            import requests as _req
            _req.post(
                'https://tubeup.kr/api/report_gemini_use',
                json={'email': USER_EMAIL, 'token': cfg_secret},
                timeout=10
            )
        except Exception as e:
            print(f"[REPORT] cloud report error: {e}")
    threading.Thread(target=_do_report, daemon=True).start()

@app.route('/api/video_status/<task_id>', methods=['GET'])
def api_video_status(task_id):
    status_data = _get_video_maker().get_task_status(task_id)
    # 처음으로 완료된 경우에만 클라우드에 보고
    if status_data.get('status') in ('done', 'complete') and task_id not in _reported_video_tasks:
        _reported_video_tasks.add(task_id)
        _report_gemini_use_to_cloud()
    return jsonify(status_data)


@app.route('/api/cancel_video/<task_id>', methods=['POST'])
def api_cancel_video(task_id):
    global grok_ext_stop_flag
    result = _get_video_maker().cancel_task(task_id)
    grok_ext_queue_store.clear()
    grok_ext_stop_flag = True
    return jsonify(result)

# ── previews_v2 전용 라우트 ──────────────────────────────────────────────────
# static_folder는 BASE_DIR(MEIPASS)를 가리키지만, previews_v2/outputs는 APP_DIR(쓰기 가능)에 저장됨
# Flask 기본 /static/ 라우트로는 접근 불가 → 별도 라우트로 서빙
@app.route('/static/audio/previews_v2/<path:filename>')
def serve_previews_v2(filename):
    directory = os.path.join(DATA_DIR, 'static', 'audio', 'previews_v2')
    return send_from_directory(directory, filename)

@app.route('/static/outputs/<path:filename>')
def serve_outputs(filename):
    # [v1.0.79] MP4 파일은 Range Request 지원 (206 Partial Content)
    # 이유: HTML <video> 태그와 WebView2(pywebview)는 영상 탐색·재생 시
    #       Range 헤더로 부분 요청을 보냄. send_from_directory()는 Range를
    #       지원하지 않아 검은화면 발생 → 직접 Range 처리로 해결.
    directory = os.path.join(DATA_DIR, 'static', 'outputs')
    file_path = os.path.join(directory, filename)

    # MP4가 아닌 파일은 기존 방식으로 서빙
    if not filename.lower().endswith('.mp4'):
        return send_from_directory(directory, filename)

    if not os.path.isfile(file_path):
        from flask import abort
        abort(404)

    file_size = os.path.getsize(file_path)
    range_header = request.headers.get('Range', None)

    from flask import Response

    if range_header:
        # Range: bytes=START-END 파싱
        byte_start = 0
        byte_end = file_size - 1
        try:
            ranges = range_header.replace('bytes=', '').split('-')
            byte_start = int(ranges[0]) if ranges[0] else 0
            byte_end = int(ranges[1]) if ranges[1] else file_size - 1
        except Exception:
            pass

        byte_end = min(byte_end, file_size - 1)
        length = byte_end - byte_start + 1

        def generate_chunk(path, start, end):
            with open(path, 'rb') as f:
                f.seek(start)
                remaining = end - start + 1
                chunk_size = 64 * 1024  # 64KB
                while remaining > 0:
                    data = f.read(min(chunk_size, remaining))
                    if not data:
                        break
                    remaining -= len(data)
                    yield data

        rv = Response(
            generate_chunk(file_path, byte_start, byte_end),
            status=206,
            mimetype='video/mp4',
            direct_passthrough=True,
        )
        rv.headers['Content-Range'] = f'bytes {byte_start}-{byte_end}/{file_size}'
        rv.headers['Accept-Ranges'] = 'bytes'
        rv.headers['Content-Length'] = str(length)
        rv.headers['Content-Disposition'] = 'inline'
        rv.headers['Cache-Control'] = 'no-cache'
        return rv
    else:
        # Range 헤더 없으면 전체 파일 반환 (Accept-Ranges는 항상 명시)
        # [v1.0.80] send_from_directory 대신 직접 Response 생성
        # 이유: WebView2/pywebview에서 send_from_directory의 Content-Type이
        #       application/octet-stream으로 잘못 설정되어 검은화면 발생 가능
        def generate_full(path):
            with open(path, 'rb') as f:
                while True:
                    chunk = f.read(64 * 1024)
                    if not chunk:
                        break
                    yield chunk

        rv = Response(
            generate_full(file_path),
            status=200,
            mimetype='video/mp4',
            direct_passthrough=True,
        )
        rv.headers['Content-Length'] = str(file_size)
        rv.headers['Accept-Ranges'] = 'bytes'
        rv.headers['Content-Disposition'] = 'inline'
        rv.headers['Cache-Control'] = 'no-cache'
        return rv

# [편집모달] 롱폼→숏폼 산출물 (cropped*.mp4, 편집 결과 *_edited.mp4 등) 서빙.
# Range 헤더 지원 (HTML5 video 시킹) - serve_outputs 와 동일 패턴.
@app.route('/long_shorts_files/<path:filename>')
def serve_long_shorts_file(filename):
    directory = _lsp_download_dir()
    # 디렉터리 escape 방지
    safe_name = os.path.basename(filename)
    if safe_name != filename or not safe_name:
        from flask import abort
        abort(400)
    file_path = os.path.join(directory, safe_name)
    if not os.path.isfile(file_path):
        from flask import abort
        abort(404)

    # 영상이 아닌 파일(예: 업로드된 오버레이 PNG) 은 단순 서빙
    if not safe_name.lower().endswith('.mp4'):
        return send_from_directory(directory, safe_name)

    file_size = os.path.getsize(file_path)
    range_header = request.headers.get('Range', None)
    from flask import Response

    if range_header:
        byte_start = 0
        byte_end = file_size - 1
        try:
            ranges = range_header.replace('bytes=', '').split('-')
            byte_start = int(ranges[0]) if ranges[0] else 0
            byte_end = int(ranges[1]) if ranges[1] else file_size - 1
        except Exception:
            pass
        byte_end = min(byte_end, file_size - 1)
        length = byte_end - byte_start + 1

        def generate_chunk(path, start, end):
            with open(path, 'rb') as f:
                f.seek(start)
                remaining = end - start + 1
                while remaining > 0:
                    data = f.read(min(64 * 1024, remaining))
                    if not data:
                        break
                    remaining -= len(data)
                    yield data

        rv = Response(generate_chunk(file_path, byte_start, byte_end),
                      status=206, mimetype='video/mp4', direct_passthrough=True)
        rv.headers['Content-Range'] = f'bytes {byte_start}-{byte_end}/{file_size}'
        rv.headers['Accept-Ranges'] = 'bytes'
        rv.headers['Content-Length'] = str(length)
        rv.headers['Content-Disposition'] = 'inline'
        rv.headers['Cache-Control'] = 'no-cache'
        return rv

    def generate_full(path):
        with open(path, 'rb') as f:
            while True:
                chunk = f.read(64 * 1024)
                if not chunk:
                    break
                yield chunk

    rv = Response(generate_full(file_path), status=200,
                  mimetype='video/mp4', direct_passthrough=True)
    rv.headers['Content-Length'] = str(file_size)
    rv.headers['Accept-Ranges'] = 'bytes'
    rv.headers['Content-Disposition'] = 'inline'
    rv.headers['Cache-Control'] = 'no-cache'
    return rv

# [konva-text-cleanup] 오버레이 이미지 디렉토리 정리 — keep_filenames 에 없는 overlay_*.png / text_cap_*.png 삭제.
#   Why: 텍스트 합성용 PNG 가 누적되어 download_dir 이 커짐. 사용자 업로드 이미지는 saved state 에서 참조하므로
#         keep 목록에 포함시켜 보존하고, 그 외 매칭 파일은 모두 정리.
#   호출: 클라이언트가 합성 직후 + 편집기 진입 시 호출. payload: { keep_filenames: ['overlay_xxx.png', ...] }.
@app.route('/api/long_to_shorts/cleanup_overlay_images', methods=['POST'])
def api_lsp_cleanup_overlay_images():
    try:
        data = request.get_json(silent=True) or {}
        raw = data.get('keep_filenames') or []
        keep = set()
        for x in raw:
            if isinstance(x, str) and x:
                keep.add(os.path.basename(x))
        directory = _lsp_download_dir()
        if not os.path.isdir(directory):
            return jsonify({'success': True, 'deleted': 0})
        import re as _re
        # text_cap_* (신규 텍스트 캡처) + overlay_* (legacy 텍스트 캡처 + 사용자 업로드 이미지) 매칭.
        # 매칭되더라도 keep 안에 있으면 보존.
        pattern = _re.compile(r'^(overlay_|text_cap_)[A-Fa-f0-9]+\.(png|jpe?g|webp|bmp)$', _re.IGNORECASE)
        deleted = 0
        try:
            files = os.listdir(directory)
        except Exception:
            files = []
        for fn in files:
            if not pattern.match(fn):
                continue
            if fn in keep:
                continue
            try:
                os.remove(os.path.join(directory, fn))
                deleted += 1
            except Exception:
                pass
        return jsonify({'success': True, 'deleted': deleted})
    except Exception as e:
        _log_error(f'[cleanup_overlay_images] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


# [편집모달] 오버레이 이미지 업로드 - download_dir 에 uuid_prefix 로 저장 후 같은 라우트로 서빙.
@app.route('/api/long_to_shorts/upload_overlay_image', methods=['POST'])
def api_lsp_upload_overlay_image():
    try:
        f = request.files.get('image')
        if not f or not f.filename:
            return jsonify({'success': False, 'error': '이미지 파일이 없습니다.'}), 400
        ext = os.path.splitext(f.filename)[1].lower()
        if ext not in ('.png', '.jpg', '.jpeg', '.webp', '.bmp'):
            return jsonify({'success': False, 'error': '지원하지 않는 이미지 형식입니다.'}), 400
        directory = _lsp_download_dir()
        os.makedirs(directory, exist_ok=True)
        safe_name = f'overlay_{uuid.uuid4().hex[:12]}{ext}'
        f.save(os.path.join(directory, safe_name))
        return jsonify({'success': True, 'filename': safe_name,
                        'url': f'/long_shorts_files/{safe_name}'})
    except Exception as e:
        _log_error(f'[upload_overlay_image] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


# [편집모달] 텍스트/이미지 오버레이를 ffmpeg 으로 합성해서 새 MP4 생성.
# 입력: { source: 'task123_shorts.mp4', player_w, player_h, overlays: [...] }
# 출력: { success, output_url, filename }
@app.route('/api/long_to_shorts/open_folder', methods=['POST'])
def api_lsp_open_folder():
    """[v7.10.0] 완성된 mp4 가 있는 폴더를 OS 파일 탐색기로 열기.
    filename 주면 그 파일 선택 상태로 (Windows: explorer /select, Mac: open -R).
    filename 없으면 폴더만 열림."""
    try:
        data = request.get_json(silent=True) or {}
        filename = os.path.basename((data.get('filename') or '').strip())
        directory = _lsp_download_dir()
        os.makedirs(directory, exist_ok=True)
        full = os.path.join(directory, filename) if filename else ''
        import subprocess as _sp
        if sys.platform == 'win32':
            if full and os.path.exists(full):
                # explorer /select,"<path>" — 파일 선택 상태로 폴더 열림
                _sp.Popen(['explorer.exe', '/select,', full])
            else:
                os.startfile(directory)
        elif sys.platform == 'darwin':
            if full and os.path.exists(full):
                _sp.Popen(['open', '-R', full])
            else:
                _sp.Popen(['open', directory])
        else:
            _sp.Popen(['xdg-open', directory])
        return jsonify({'success': True})
    except Exception as e:
        _log_error(f'[open_folder] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/long_to_shorts/render_edited', methods=['POST'])
def api_lsp_render_edited():
    try:
        data = request.get_json(force=True) or {}
        source = data.get('source') or ''
        # 디렉터리 escape 차단
        source = os.path.basename(source)
        if not source or not source.lower().endswith('.mp4'):
            return jsonify({'success': False, 'error': 'source 가 올바르지 않습니다.'}), 400
        directory = _lsp_download_dir()
        src_path = os.path.join(directory, source)
        if not os.path.isfile(src_path):
            return jsonify({'success': False, 'error': '원본 영상을 찾을 수 없습니다.'}), 404

        player_w = max(1, int(data.get('player_w') or 0))
        player_h = max(1, int(data.get('player_h') or 0))
        overlays = data.get('overlays') or []
        # [v7.10.0] 영상 위치 (편집기에서 사용자 위아래 드래그 결과, 0~100%, 50%=가운데)
        try:
            video_y_offset_pct = float(data.get('video_y_offset', 50))
        except (TypeError, ValueError):
            video_y_offset_pct = 50.0
        video_y_offset_pct = max(0.0, min(100.0, video_y_offset_pct))
        if not isinstance(overlays, list) or not overlays:
            return jsonify({'success': False, 'error': '편집할 오버레이가 없습니다.'}), 400

        # 실제 비디오 해상도 추출 (영상이 9:16 이 아닐 수 있음 — 1:1, 2:3, 3:4)
        import subprocess
        from long_to_shorts_processor import get_ffmpeg_path
        ffmpeg_exe = get_ffmpeg_path()
        # ffprobe 가 없을 수 있으므로 ffmpeg 자체로 해상도 파싱
        try:
            probe = subprocess.run([ffmpeg_exe, '-i', src_path],
                                   stdout=subprocess.DEVNULL,
                                   stderr=subprocess.PIPE,
                                   text=True, encoding='utf-8', errors='ignore')
            import re as _re
            m = _re.search(r'(\d{2,5})x(\d{2,5})', probe.stderr or '')
            if m:
                video_w = int(m.group(1)); video_h = int(m.group(2))
            else:
                video_w, video_h = 1080, 1920
        except Exception:
            video_w, video_h = 1080, 1920

        # [v7.10.0] 출력 캔버스는 항상 9:16 (편집기 stage 와 동일).
        # 영상이 9:16 이면 캔버스 가득, 아니면 캔버스 width 가득 + 위아래 빈 공간.
        # 영상 비율 측정 → 캔버스 안 영상 표시 크기 계산 → y offset 위치.
        canvas_w = 1080
        canvas_h = 1920
        # 영상이 캔버스 width 1080 으로 scale 됐을 때 height
        try:
            video_aspect = video_w / max(1, video_h)
        except ZeroDivisionError:
            video_aspect = 9 / 16
        display_video_h = int(round(canvas_w / video_aspect))
        if display_video_h % 2:  # libx264 짝수 강제
            display_video_h += 1
        if display_video_h > canvas_h:
            # 영상이 9:16 보다 세로로 길면 (드문 케이스) height 1920 맞추고 width 줄임 — 좌우 빈 공간
            display_video_h = canvas_h
        blank_total = max(0, canvas_h - display_video_h)
        # y offset (0% = 영상 위쪽 정렬, 100% = 아래쪽, 50% = 가운데)
        video_y_pos = int(round(blank_total * video_y_offset_pct / 100.0))

        # 오버레이 좌표 스케일 — player 9:16 stage → canvas 1080x1920
        sx = canvas_w / player_w
        sy = canvas_h / player_h

        # 한글 가능 폰트 (drawtext 용)
        try:
            from video_maker import _find_system_korean_font
            font_path = _find_system_korean_font(prefer_bold=True)
        except Exception:
            font_path = ''
        # ffmpeg drawtext 의 fontfile 경로는 슬래시 / 사용 + 콜론 escape (Windows c\:/...)
        def _ff_path(p: str) -> str:
            if not p:
                return ''
            q = p.replace('\\', '/')
            if len(q) > 1 and q[1] == ':':  # c:/... -> c\:/...
                q = q[0] + '\\:' + q[2:]
            return q

        # textfile 들을 임시로 저장 (drawtext 가 UTF-8 multibyte 에 안전)
        tmp_files = []
        def _write_text_tmp(text: str) -> str:
            tp = os.path.join(directory, f'_ovl_txt_{uuid.uuid4().hex[:10]}.txt')
            with open(tp, 'w', encoding='utf-8') as fp:
                fp.write(text or '')
            tmp_files.append(tp)
            return tp

        # 색상 #RRGGBB → ffmpeg 0xRRGGBB
        def _hex_to_ff(c: str, default='FFFFFF') -> str:
            try:
                s = (c or '').lstrip('#')
                if len(s) == 6:
                    int(s, 16)
                    return s.upper()
            except Exception:
                pass
            return default

        # 오버레이 분류 (type 별)
        # - blur: crop+gblur+overlay (영역에만 블러 — 영상 자체 자막 가리기)  [v7.10.0]
        # - rect: drawbox (배경)
        # - image: overlay 필터 (별도 -i 로 추가)
        # - text: drawtext (전경)
        # 각 오버레이는 time_start/time_end 가 있으면 enable='between(t,s,e)' 로 시간구간 적용.
        blur_overlays = []
        rect_overlays = []
        image_inputs = []  # [(filename, ovl_dict)]
        text_overlays = []
        # [v7.10.0] 자동 삭제 대상 — 클라이언트 html2canvas 캡처 PNG (_was_text=True 표시).
        # 사용자가 직접 업로드한 이미지는 보존, 텍스트 캡처 이미지만 합성 후 자동 정리.
        capture_garbage = []
        for ovl in overlays:
            if not isinstance(ovl, dict):
                continue
            t = ovl.get('type')
            if t == 'blur':
                blur_overlays.append(ovl)
            elif t == 'rect':
                rect_overlays.append(ovl)
            elif t == 'image':
                fn = os.path.basename(ovl.get('filename') or '')
                if fn and os.path.isfile(os.path.join(directory, fn)):
                    image_inputs.append((fn, ovl))
                    if ovl.get('_was_text'):  # [v7.10.0] 텍스트 캡처 PNG 는 합성 후 삭제 예약
                        capture_garbage.append(os.path.join(directory, fn))
            elif t == 'text':
                if (ovl.get('text') or '').strip():
                    text_overlays.append(ovl)

        if not (blur_overlays or rect_overlays or image_inputs or text_overlays):
            return jsonify({'success': False, 'error': '유효한 오버레이가 없습니다.'}), 400

        # 시간구간 enable 식 (없으면 빈 문자열)
        def _enable_expr(ovl):
            ts = ovl.get('time_start')
            te = ovl.get('time_end')
            try:
                if ts is None or te is None:
                    return ''
                ts = float(ts); te = float(te)
                if te <= ts:
                    return ''
                return f"enable='between(t,{ts:.3f},{te:.3f})'"
            except Exception:
                return ''

        # filter_complex 구성
        # [v7.10.0] 시작 단계: 9:16 검정 캔버스 + 영상을 width 가득 + y_offset 위치에 overlay.
        #   - 영상이 9:16 이면 display_video_h == canvas_h → 빈 공간 0 (기존 동작과 동일)
        #   - 1:1·2:3·3:4 영상이면 위아래 빈 공간이 검은색으로 남고, 그 위에 사용자 오버레이
        # 순서 (back → front): canvas → video → rect → image → text
        filter_parts = []
        # color filter 의 duration 은 ffmpeg 가 source 길이 따라 trim 하도록 큰 값 (3600초) 으로.
        # 최종 결과는 -shortest 또는 -t source_duration 으로 영상 길이에 맞춤.
        filter_parts.append(f"color=black:s={canvas_w}x{canvas_h}:r=30:d=3600[v_canvas]")
        filter_parts.append(f"[0:v]scale={canvas_w}:{display_video_h}[v_scaled]")
        filter_parts.append(f"[v_canvas][v_scaled]overlay=0:{video_y_pos}:shortest=1[v_base]")
        cur_label = 'v_base'

        # [v7.10.0] 블러 박스 — 영역만 잘라서 gblur 적용 후 다시 overlay.
        # 패턴: [base]split[base_a][base_b]; [base_b]crop=W:H:X:Y,gblur=N[blurred]; [base_a][blurred]overlay=X:Y[next]
        # 여러 개 있으면 chain.
        for b_idx, ovl in enumerate(blur_overlays):
            bx = max(0, int(round(float(ovl.get('x') or 0) * sx)))
            by = max(0, int(round(float(ovl.get('y') or 0) * sy)))
            bw = max(2, int(round(float(ovl.get('w') or 100) * sx)))
            bh = max(2, int(round(float(ovl.get('h') or 30) * sy)))
            # 캔버스 안으로 클램프 (crop 이 캔버스 밖이면 ffmpeg 에러)
            if bx + bw > canvas_w: bw = canvas_w - bx
            if by + bh > canvas_h: bh = canvas_h - by
            if bw < 2 or bh < 2:
                continue
            blur_radius = float(ovl.get('blurRadius') if ovl.get('blurRadius') is not None else 16)
            # [v7.10.0] CSS backdrop-filter: blur(N) 는 표준편차 N px (player 좌표).
            # ffmpeg gblur sigma 도 표준편차 N px (영상 좌표). 영상 좌표 변환 = N * sy.
            # 이전 (sx+sy)/2/4 는 약 2.67/4 ≈ 0.67 로 비례 → 결과 너무 옅음. 이제 1:1 비례.
            sigma = max(1.0, blur_radius * sy)
            split_a = f'b{b_idx}_a'
            split_b = f'b{b_idx}_b'
            crop_label = f'b{b_idx}_crop'
            blur_label = f'b{b_idx}_blur'
            next_label = f'v_blur{b_idx}'
            filter_parts.append(f"[{cur_label}]split[{split_a}][{split_b}]")
            filter_parts.append(f"[{split_b}]crop={bw}:{bh}:{bx}:{by},gblur=sigma={sigma:.2f}[{blur_label}]")
            ov_parts = [f"overlay=x={bx}", f"y={by}"]
            en = _enable_expr(ovl)
            if en:
                ov_parts.append(en)
            filter_parts.append(f"[{split_a}][{blur_label}]" + ":".join(ov_parts) + f"[{next_label}]")
            cur_label = next_label

        # 1. rect (drawbox) — 단일 chain 으로 묶음
        if rect_overlays:
            box_chain = []
            for ovl in rect_overlays:
                rx = int(round(float(ovl.get('x') or 0) * sx))
                ry = int(round(float(ovl.get('y') or 0) * sy))
                rw = max(1, int(round(float(ovl.get('w') or 100) * sx)))
                rh = max(1, int(round(float(ovl.get('h') or 30) * sy)))
                color = _hex_to_ff(ovl.get('color'), '000000')
                opacity = float(ovl.get('opacity') if ovl.get('opacity') is not None else 1.0)
                opacity = max(0.0, min(1.0, opacity))
                parts = [
                    f"drawbox=x={rx}",
                    f"y={ry}",
                    f"w={rw}",
                    f"h={rh}",
                    f"color=0x{color}@{opacity:.2f}",
                    "t=fill",
                ]
                en = _enable_expr(ovl)
                if en:
                    parts.append(en)
                box_chain.append(":".join(parts))
            filter_parts.append(f"[{cur_label}]" + ",".join(box_chain) + "[v_box]")
            cur_label = 'v_box'

        # 2. images (overlay 체인) — 각 input scale + overlay
        for idx, (fn, ovl) in enumerate(image_inputs):
            in_idx = idx + 1  # -i 0 은 source
            ix = int(round(float(ovl.get('x') or 0) * sx))
            iy = int(round(float(ovl.get('y') or 0) * sy))
            iw = max(1, int(round(float(ovl.get('w') or 100) * sx)))
            ih = max(1, int(round(float(ovl.get('h') or 100) * sy)))
            opacity = float(ovl.get('opacity') if ovl.get('opacity') is not None else 1.0)
            opacity = max(0.0, min(1.0, opacity))
            scaled_label = f'img{idx}_s'
            filter_parts.append(
                f"[{in_idx}:v]scale={iw}:{ih},format=rgba,colorchannelmixer=aa={opacity:.2f}[{scaled_label}]"
            )
            next_label = f'v_img{idx}'
            ov_parts = [f"overlay=x={ix}", f"y={iy}"]
            en = _enable_expr(ovl)
            if en:
                ov_parts.append(en)
            filter_parts.append(f"[{cur_label}][{scaled_label}]" + ":".join(ov_parts) + f"[{next_label}]")
            cur_label = next_label

        # 3. text (drawtext) — 단일 chain. 정렬(align) 처리 포함.
        if text_overlays:
            dt_chain = []
            for ovl in text_overlays:
                txt = str(ovl.get('text') or '').strip()
                if not txt:
                    continue
                ex = float(ovl.get('x') or 0)
                ey = float(ovl.get('y') or 0)
                ew = float(ovl.get('w') or 100)
                eh = float(ovl.get('h') or 30)
                L = int(round(ex * sx))
                T = int(round(ey * sy))
                W = int(round(ew * sx))
                H = int(round(eh * sy))
                fs = max(8, int(round(float(ovl.get('fontSize') or 24) * sy)))
                color = _hex_to_ff(ovl.get('color'), 'FFFFFF')
                stroke = bool(ovl.get('stroke'))
                stroke_color = _hex_to_ff(ovl.get('strokeColor'), '000000')
                # 외곽선 굵기는 player 좌표라 sy 로 스케일 (영상 해상도가 커도 비례 유지)
                stroke_w = max(1, int(round(float(ovl.get('strokeW') or 3) * sy)))
                shadow = bool(ovl.get('shadow'))
                shadow_color = _hex_to_ff(ovl.get('shadowColor'), '000000')
                shadow_x = int(round(float(ovl.get('shadowX') or 4) * sx))
                shadow_y = int(round(float(ovl.get('shadowY') or 4) * sy))
                bg_en = bool(ovl.get('bg'))
                bg_color = _hex_to_ff(ovl.get('bgColor'), '000000')
                bg_alpha = float(ovl.get('bgAlpha') or 0.5)
                bg_alpha = max(0.0, min(1.0, bg_alpha))
                align = (ovl.get('align') or 'center').lower()
                # [v7.10.0] CSS line-height: 1.0 으로 통일 — element height = 글자 영역 = ffmpeg drawtext 영역.
                # padding 만 정확 보정 (line-height 보정 제거).
                _pad_x = max(0, int(round(10 * sx)))
                _pad_y = max(2, int(round(6 * sy)))
                if align == 'center':
                    cx = L + W // 2
                    x_expr = f"({cx}-text_w/2)"
                elif align == 'right':
                    rt = L + W - _pad_x
                    x_expr = f"({rt}-text_w)"
                else:
                    x_expr = str(L + _pad_x)
                y_expr = str(T + _pad_y)
                tfile = _write_text_tmp(txt)
                parts = []
                if font_path:
                    parts.append(f"fontfile='{_ff_path(font_path)}'")
                parts.append(f"textfile='{_ff_path(tfile)}'")
                parts.append("expansion=none")
                parts.append("text_shaping=1")
                parts.append(f"fontsize={fs}")
                parts.append(f"fontcolor=0x{color}")
                parts.append(f"x={x_expr}")
                parts.append(f"y={y_expr}")
                # [v7.10.0] CSS line-height: 1.2 → 추가 행간 = 0.2 * fontSize. ffmpeg line_spacing 동일.
                parts.append(f"line_spacing={max(2, int(round(fs * 0.2)))}")
                if stroke:
                    parts.append(f"bordercolor=0x{stroke_color}")
                    parts.append(f"borderw={stroke_w}")
                if shadow:
                    parts.append(f"shadowcolor=0x{shadow_color}")
                    parts.append(f"shadowx={shadow_x}")
                    parts.append(f"shadowy={shadow_y}")
                if bg_en:
                    parts.append("box=1")
                    parts.append(f"boxcolor=0x{bg_color}@{bg_alpha:.2f}")
                    parts.append("boxborderw=10")
                en = _enable_expr(ovl)
                if en:
                    parts.append(en)
                dt_chain.append("drawtext=" + ":".join(parts))
            if dt_chain:
                filter_parts.append(f"[{cur_label}]" + ",".join(dt_chain) + "[v_text]")
                cur_label = 'v_text'

        # [v7.10.0] cur_label 이 v_base 면 오버레이 0개 — 그래도 9:16 캔버스로 영상 변환은 실행 (영상 비율 변경 의미).
        # 단 처음 호출이 "오버레이 없음" 으로 들어왔으면 위에서 이미 400 반환됨.
        filter_complex = ";".join(filter_parts)

        # [v7.10.0] 디버그 — 사용자 텍스트 오버레이 상태 + filter_complex 로그
        try:
            _dbg = []
            for _o in text_overlays[:5]:
                _dbg.append({
                    'text': (_o.get('text') or '')[:30],
                    'color': _o.get('color'),
                    'fontSize': _o.get('fontSize'),
                    'stroke': _o.get('stroke'),
                    'strokeColor': _o.get('strokeColor'),
                    'strokeW': _o.get('strokeW'),
                })
            _log(f'[render_edited] text_overlays sample: {_dbg}')
            _log(f'[render_edited] filter_complex (first 500): {filter_complex[:500]}')
        except Exception:
            pass

        # 출력 파일 (download_dir 안)
        out_name = f'{os.path.splitext(source)[0]}_edited_{uuid.uuid4().hex[:6]}.mp4'
        out_path = os.path.join(directory, out_name)

        # [v7.10.0] filter_complex 가 길면 Windows cmd line 한계(8192자) 넘어 일부 옵션 잘림.
        # 25개 이상 image overlay 면 거의 확실히 넘으므로 -filter_complex_script (파일 경로) 로 분리.
        filter_script_path = None
        if len(filter_complex) > 4000 or len(image_inputs) > 5:
            try:
                filter_script_path = os.path.join(directory, f'_fc_{uuid.uuid4().hex[:10]}.txt')
                with open(filter_script_path, 'w', encoding='utf-8') as _fcf:
                    _fcf.write(filter_complex)
                tmp_files.append(filter_script_path)
                _log(f'[render_edited] filter_complex 길어서 script 파일로 분리: {len(filter_complex)} chars')
            except Exception as _fce:
                _log_error(f'[render_edited] filter script 작성 실패, inline 으로 진행: {_fce}', '')
                filter_script_path = None

        cmd = [ffmpeg_exe, '-y', '-i', src_path]
        for fn, _ in image_inputs:
            cmd += ['-i', os.path.join(directory, fn)]
        if filter_script_path:
            cmd += ['-filter_complex_script', filter_script_path]
        else:
            cmd += ['-filter_complex', filter_complex]
        cmd += [
            '-map', f'[{cur_label}]', '-map', '0:a?',
            '-c:v', 'libx264', '-preset', 'medium', '-crf', '20',
            '-c:a', 'copy',
            '-movflags', '+faststart',
            out_path,
        ]
        proc = subprocess.run(cmd, stdout=subprocess.DEVNULL,
                              stderr=subprocess.PIPE, text=True,
                              encoding='utf-8', errors='ignore')
        # 임시 textfile 정리 (성공/실패 무관)
        for tp in tmp_files:
            try: os.remove(tp)
            except Exception: pass
        # [v7.10.0] html2canvas 캡처 PNG 자동 정리 — 합성에 사용된 후 보관 불필요. 사용자 업로드 이미지는 보존.
        for _gp in capture_garbage:
            try: os.remove(_gp)
            except Exception: pass

        if proc.returncode != 0 or not os.path.isfile(out_path):
            err = (proc.stderr or '').strip().split('\n')[-1][:300]
            _log_error(f'[render_edited] ffmpeg fail: {err}', '')
            return jsonify({'success': False, 'error': f'영상 합성 실패: {err}'}), 500

        return jsonify({'success': True,
                        'filename': out_name,
                        'output_url': f'/long_shorts_files/{out_name}'})
    except Exception as e:
        _log_error(f'[render_edited] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/tts_correct', methods=['POST'])
def api_tts_correct():
    """Gemini Flash로 대본의 TTS 읽기 문제를 교정"""
    from google import genai as _g
    from google.genai import types as _t
    data = request.get_json() or {}
    script = data.get('script', '').strip()
    if not script:
        return jsonify({'success': False, 'error': '대본이 없습니다.'})
    if not GEMINI_API_KEY:
        return jsonify({'success': False, 'error': 'Gemini API 키가 설정되지 않았습니다.'})
    try:
        client = _g.Client(api_key=GEMINI_API_KEY)
        prompt = f"""너는 한국어 TTS(Text-to-Speech) 교정 전문가야.
아래 대본을 TTS가 자연스럽게 읽을 수 있도록 교정해줘.

교정 규칙:
1. 【필수】 모든 아라비아 숫자는 반드시 한글로 변환:
   - 일반 수: 1 → 일, 18 → 십팔, 60 → 육십, 100 → 백, 224 → 이백이십사, 1000 → 천, 10000 → 만
   - 퍼센트: "18%" → "십팔퍼센트", "2%" → "이퍼센트", "0.5%" → "영점오퍼센트"
   - 연도: "2024년" → "이천이십사년", "1990년대" → "천구백구십년대"
   - 날짜: "3월 2일" → "삼월 이일", "9.11" → "구월 십일일"
   - 배수/순위: "4배" → "네배", "1위" → "일위", "3배" → "세배"
   - 금액: "1억" → "일억", "500만" → "오백만", "1,000원" → "천원"
   - 소수: "9.5" → "구점오", "1.2배" → "일점이배"
   - 범위/비율: "50:50" → "오십 대 오십", "2:1" → "이 대 일"

2. 【필수】 숫자 뒤에 한국어 단위/조사가 바로 붙는 경우 반드시 띄어쓰기 없이 붙여쓸 것:
   - 나이/세대: "60대" → "육십대", "20대" → "이십대", "64세" → "육십사세", "30대" → "삼십대"
   - 사람/사물: "1,000명" → "천명", "3개" → "세개", "2명" → "두명"
   - 시간: "3시간" → "세시간", "10분" → "십분", "5초" → "오초"
   - 금액단위: "1억원" → "일억원", "500만원" → "오백만원"
   - 배수: "4배나" → "네배나", "3배나" → "세배나"
   - 퍼센트포인트: "2퍼센트포인트" → "이퍼센트포인트"
   ※ 절대로 "육십 대", "이십 대", "육십사 세" 처럼 숫자한글과 단위 사이에 띄어쓰기하지 말 것
3. 영문 약어 → 한국어 발음: "GDP" → "지디피", "CEO" → "씨이오", "AI" → "에이아이", "vs" → "대", "SNS" → "에스엔에스", "IT" → "아이티"
4. 특수기호: "..." → ".", "~" → " ", "&" → "앤", "#" → "번", ":" (비율 외) → " "
5. 인터넷 표현: "ㅋㅋ", "ㅎㅎ", "ㄷㄷ" 등 → 제거
6. TTS가 이상하게 읽을 영어 단어 → 한국어 발음으로 변환 (단, 고유명사·브랜드명은 유지)

절대 금지:
- 내용 요약하거나 변경하지 말 것
- 문장 구조나 표현 바꾸지 말 것
- 불필요한 설명 추가하지 말 것

교정된 대본 텍스트만 반환해. 다른 설명 없이.

[대본]
{script}"""
        resp = _gemini_generate_with_retry(
            client, 'gemini-2.5-flash',
            contents=prompt,
            config=_t.GenerateContentConfig(temperature=0, max_output_tokens=16384)
        )
        corrected = resp.text.strip()
        _used_model = getattr(resp, '_model', None) or 'unknown'
        # [v7.3.14] TTS 교정본은 줄바꿈/빈 줄 없이 연속 텍스트로 정리
        # 이유: TTS 엔진은 줄바꿈/빈 줄에서 부자연스럽게 끊어 읽음 → 교정 효과 무효화.
        # 자막은 별도(원본 대본) 사용하므로 줄바꿈은 음성용 텍스트엔 불필요.
        import re as _re_n
        corrected = _re_n.sub(r'\s+', ' ', corrected).strip()
        _log(f'[tts_correct] 원본 {len(script)}자 → 교정본 {len(corrected)}자 (비율: {len(corrected)/max(len(script),1)*100:.0f}%, model={_used_model})')
        # [v7.x.x] 교정본이 원본의 70% 미만이면 Gemini가 요약한 것으로 판단 → 원본 반환
        if len(corrected) < len(script) * 0.7:
            _log(f'[tts_correct] ⚠️ 교정본이 원본의 {len(corrected)/max(len(script),1)*100:.0f}%로 너무 짧음 → 원본 반환')
            return jsonify({'success': False, 'error': f'교정 실패: Gemini가 대본을 요약했습니다 (원본 {len(script)}자 → {len(corrected)}자). 다시 시도해주세요.'})
        # [v7.3.14] 단어 단위 diff 계산 — frontend 가 "X개 부분 교정" + 변경 목록 표시
        try:
            from difflib import SequenceMatcher as _SM
            o_words = script.split()
            c_words = corrected.split()
            sm = _SM(None, o_words, c_words)
            changes = []
            for tag, i1, i2, j1, j2 in sm.get_opcodes():
                if tag == 'equal':
                    continue
                changes.append({
                    'type': tag,  # 'replace' | 'insert' | 'delete'
                    'original': ' '.join(o_words[i1:i2]),
                    'corrected': ' '.join(c_words[j1:j2]),
                })
            change_count = len(changes)
        except Exception as _de:
            _log(f'[tts_correct] diff 계산 실패: {_de}')
            changes, change_count = [], 0
        return jsonify({
            'success': True, 'corrected': corrected, 'original': script,
            'change_count': change_count, 'changes': changes,
        })
    except Exception as e:
        _log_error(f'[tts_correct] {e}', '')
        return jsonify({'success': False, 'error': str(e)})


@app.route('/api/tts_preview', methods=['POST'])
def api_tts_preview_local():
    """로컬 앱 전용 TTS 미리듣기: OpenAI gpt-4o-mini-tts 직접 호출"""
    try:
        data = request.get_json() or {}
        voice_type = data.get('voice', 'nova')
        preview_text = data.get('text', '안녕하세요! 이 목소리로 나레이션이 생성됩니다.')
        tts_speed = float(data.get('speed', 1.0))
        tts_speed = max(0.25, min(4.0, tts_speed))

        # 캐시 파일 경로
        preview_dir = os.path.join(DATA_DIR, 'static', 'audio', 'previews_v2')
        os.makedirs(preview_dir, exist_ok=True)
        safe_voice = voice_type.replace('-', '_')
        speed_tag = f'_spd{int(tts_speed * 100)}' if tts_speed != 1.0 else ''
        filepath = os.path.join(preview_dir, f'{safe_voice}{speed_tag}.mp3')
        url = f'/static/audio/previews_v2/{safe_voice}{speed_tag}.mp3'

        # v2 캐시 히트
        if os.path.exists(filepath) and os.path.getsize(filepath) > 100:
            return jsonify({'success': True, 'url': url, 'cached': True})

        # 구 previews/ 폴더 fallback 헬퍼 (echo 등 v2 캐시 없는 목소리 대비)
        # ⚠️ frozen 모드: 번들된 정적 파일은 BASE_DIR(MEIPASS)에 있음
        def _old_preview_url():
            old = os.path.join(BASE_DIR, 'static', 'audio', 'previews', f'{safe_voice}.mp3')
            if os.path.exists(old) and os.path.getsize(old) > 100:
                return f'/static/audio/previews/{safe_voice}.mp3'
            return None

        # OpenAI API 키 확인 → 없으면 구 previews/ fallback
        api_key = os.getenv('OPENAI_API_KEY', '')
        if not api_key:
            fallback = _old_preview_url()
            if fallback:
                return jsonify({'success': True, 'url': fallback, 'cached': True})
            return jsonify({'success': False, 'error': 'OpenAI API 키가 설정되지 않았습니다.'}), 500

        # OpenAI TTS 생성
        from openai import OpenAI
        client = OpenAI(api_key=api_key)
        with client.audio.speech.with_streaming_response.create(
            model='gpt-4o-mini-tts',
            voice=voice_type,
            input=preview_text,
            response_format='mp3',
            speed=tts_speed,
        ) as response:
            response.stream_to_file(filepath)

        return jsonify({'success': True, 'url': url})

    except Exception as e:
        # API 생성 실패 시 → 구 previews/ fallback
        # ⚠️ frozen 모드: 번들된 정적 파일은 BASE_DIR(MEIPASS)에 있음
        try:
            _sv = voice_type.replace('-', '_')
            _old = os.path.join(BASE_DIR, 'static', 'audio', 'previews', f'{_sv}.mp3')
            if os.path.exists(_old) and os.path.getsize(_old) > 100:
                return jsonify({'success': True, 'url': f'/static/audio/previews/{_sv}.mp3', 'cached': True})
        except Exception:
            pass
        _log_error(f'[tts_preview_local] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/heartbeat', methods=['POST'])
def api_heartbeat():
    """pywebview 전환으로 하트비트 불필요 — 호환성 유지용 no-op"""
    return jsonify({'ok': True})


# [v1.2.12] 중복 라우트 제거 — 아래 api_list_task_folders_local (2809행)이 
# thumb_ 필터링 + scene_count 검증이 포함된 올바른 버전임.
# 이전에 동일 URL 라우트가 2개 있어서 Flask가 이 (필터링 없는) 버전을 우선 사용,
# thumb_ 폴더가 반환되어 "씬 파일이 없습니다" 에러 발생했음.




@app.route('/api/render_video', methods=['POST'])
def api_render_video():
    try:
        data = request.json
        if not data:
            return jsonify({'success': False, 'error': '전송된 데이터가 없습니다.'}), 400

        scenes  = data.get('scenes', [])
        ratio   = data.get('ratio', '9:16')
        speed   = float(data.get('speed', 1.0))
        sfx_type = data.get('sfx_type', 'none')
        task_id = data.get('task_id', str(uuid.uuid4()))

        if not scenes:
            return jsonify({'success': False, 'error': '편집된 씬 데이터가 없습니다.'}), 400

        # ── 백엔드 안전 정렬: tl_start 기준 (프론트에서 이미 정렬되어 오지만 2중 보장) ──
        scenes.sort(key=lambda s: float(s.get('tl_start') or 0))

        # ── 렌더 순서 로그 ──
        _log(f"[render_video] 씬 렌더 순서 ({len(scenes)}개):")
        for _i, _sc in enumerate(scenes):
            _narr = (_sc.get('narration', '') or '').strip()[:20]
            _ts   = _sc.get('tl_start', '?')
            _vurl = _sc.get('video_url') or _sc.get('custom_video_url') or ''
            _log(f"  [{_i}] tl={_ts} idx={_sc.get('index','?')} motion={_sc.get('image_motion','(none)')} video_url={_vurl} \"{_narr}\"")

        import threading as _th

        # ── full_audio_start_sec 강제 재계산 ──
        # 프론트에서 넘어온 값은 캐시된 오래된 값일 수 있으므로 항상 백엔드에서 재계산
        # tl_start 기준으로 절대 시간 설정 (편집기 타임라인 = 실제 오디오 순서)
        _abs_audio_cur = 0.0
        for _sc in scenes:
            # ★ 항상 덮어쓰기 (if 조건 제거)
            _sc['full_audio_start_sec'] = _abs_audio_cur
            # 오디오 실제 길이: tl_duration > duration 순 (audio_duration은 구 형식)
            _sc_dur = float(
                _sc.get('tl_duration') or
                _sc.get('audio_duration') or
                _sc.get('duration') or 3.0
            )
            _sc['_render_dur'] = _sc_dur  # 디버그용
            _abs_audio_cur += _sc_dur
        _log(f"[render_video] full_audio_start_sec 재계산: {[round(s.get('full_audio_start_sec',0),2) for s in scenes]}")
        _log(f"[render_video] scene durations: {[round(s.get('_render_dur',0),2) for s in scenes]}")

        global_subtitle_phrases = data.get('global_subtitle_phrases') or []
        subtitle_style          = data.get('subtitle_style') or {}

        def _run():
            try:
                _get_video_maker().render_from_scenes(
                    task_id, scenes, ratio=ratio, sfx_type=sfx_type, speed=speed,
                    global_subtitle_phrases=global_subtitle_phrases,
                    subtitle_style=subtitle_style,
                )
            except Exception as e:
                import traceback as _tb
                _log_error(f"[render_video thread] {e}", _tb.format_exc())
                _get_video_maker().task_status_store[task_id] = {
                    'status': 'error', 'error': str(e), 'completed': True
                }
        _get_video_maker().task_status_store[task_id] = {
            'status': 'running', 'progress': 0, 'message': '렌더링 준비 중...', 'completed': False
        }
        _th.Thread(target=_run, daemon=True).start()
        return jsonify({'success': True, 'task_id': task_id})
    except Exception as e:
        _log_error(f"[/api/render_video] {e}", traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

def _strip_meta_commentary(text: str) -> str:
    """AI가 대본 중간/뒤에 붙이는 메타 설명(글자수 안내, 체크포인트, 준수 여부 등)을 제거"""
    import re as _re
    # 줄 단위로 제거할 패턴 (중간 포함)
    _LINE_PATTERNS = [
        r'^[¼½¾]\s*[\(\(]?\s*\d',          # ¼ (82자), ½ (165자) 등
        r'^\s*[¼½¾]\s*$',                   # 분수 기호만 있는 줄
        r'\([0-9,]+자\)\s*$',               # 줄 끝 (숫자자)
        r'총\s*글자\s*수',
        r'초당\s*[\d.]+\s*글자',
        r'글자\s*/\s*초',
        r'분량\s*규칙',
        r'준수\s*했습니다',
        r'나레이션\s*대본\s*텍스트만\s*출력',
        r'씬\s*구분\s*없이.*나레이션',
        r'제약\s*사항.*준수',
        r'목표\s*범위.*자',
        r'\d[\d,]+\s*자\s*[/／]\s*[\d.]+\s*글자',
        r'^\s*[-*]\s*(나레이션|씬\s*구분|메타|출력|대본)',
    ]
    # [v7.2.9] 분수 기호(¼½¾)를 줄 시작부에서 제거 (Gemini가 체크포인트 마커로 삽입하는 케이스)
    text = _re.sub(r'^[¼½¾]\s*', '', text, flags=_re.MULTILINE)
    # [v7.3.8] 괄호 퍼센트 체크포인트 마커 제거 — "(50%) 흥미로운..." → "흥미로운..."
    # - 나레이션은 TTS 용이라 괄호 병기 자체가 금지 → 모든 `(숫자%)` 패턴은 마커로 간주 안전
    # - 비괄호 "50% ..." 는 정상 본문 가능성 있어 건드리지 않음
    text = _re.sub(r'[\(（]\s*\d{1,3}\s*[%％]\s*[\)）]\s*', '', text)
    lines = text.split('\n')
    filtered = []
    for line in lines:
        stripped = line.strip()
        if any(_re.search(p, stripped) for p in _LINE_PATTERNS):
            continue
        filtered.append(line)
    # 후미 메타 줄 제거
    i = len(filtered) - 1
    while i >= 0:
        line = filtered[i].strip()
        if not line or _re.match(r'^[-*=]{2,}$', line):
            i -= 1
            continue
        break
    return '\n'.join(filtered[:i + 1]).strip()


@app.route('/api/generate_script', methods=['POST'])
def api_generate_script():
    """대본 생성 - app.py 와 동일한 상세 프롬프트 규칙 적용 (직접 내장)"""
    import re as _re
    try:
        data = request.json or {}
        keyword = data.get('keyword', '').strip()
        video_ratio = data.get('ratio', '9:16')

        # 진단 로그
        _log_error(f"[generate_script v3] keyword={repr(keyword)}, ratio={video_ratio}, data_keys={list(data.keys())}", "")

        if not keyword:
            return jsonify({'success': False, 'error': '[v3] 주제 또는 키워드를 입력해주세요.'}), 400

        user_minutes = int(data.get('duration_minutes', 0))
        user_seconds = int(data.get('duration_seconds', 0))
        total_seconds = user_minutes * 60 + user_seconds
        voice_lang = data.get('voice_lang', 'ko')  # ko / en / ja / zh
        _CPS = {'ko': 5.5, 'en': 10.0, 'ja': 7.0, 'zh': 5.5}
        _LANG_NAME = {'ko': '한국어', 'en': 'English', 'ja': '日本語', 'zh': '中文'}
        _LANG_INSTR = {
            'ko': '대본을 한국어로 작성하세요.',
            'en': 'Write the script in English.',
            'ja': '台本を日本語で書いてください。',
            'zh': '请用中文写脚本。',
        }
        cps = _CPS.get(voice_lang, 5.5)
        lang_name = _LANG_NAME.get(voice_lang, '한국어')
        lang_instr = _LANG_INSTR.get(voice_lang, '대본을 한국어로 작성하세요.')
        target_chars = 0

        # [v7.3.9] 1:1 정사각형 추가 - 썰쇼츠 템플릿 소재용이라 숏폼과 동일 분량 규칙 적용
        if video_ratio == '9:16':
            format_desc = '숏폼(세로형, 60초 이내)'
            duration_guide = f'약 60초 ({lang_name} 약 {int(60 * cps)}자)'
        elif video_ratio == '1:1':
            format_desc = '정사각형(썰쇼츠 템플릿용, 60초 이내)'
            duration_guide = f'약 60초 ({lang_name} 약 {int(60 * cps)}자)'
        else:
            format_desc = '롱폼(가로형, 3~5분)'
            duration_guide = f'약 3~5분 ({lang_name} 약 {int(180 * cps):,}~{int(300 * cps):,}자)'

        if total_seconds > 0:
            target_chars = int(total_seconds * cps)
            time_label = f'{user_minutes}분 {user_seconds}초' if user_seconds > 0 else f'{user_minutes}분'
            duration_guide = f'정확히 {time_label} ({lang_name} {target_chars:,}자)'
        else:
            time_match = _re.search(r'(\d+)\s*분\s*(\d+)?\s*초?', keyword)
            if time_match:
                um = int(time_match.group(1))
                us = int(time_match.group(2)) if time_match.group(2) else 0
                total_seconds = um * 60 + us
                target_chars = int(total_seconds * cps)
                tl = f'{um}분 {us}초' if us else f'{um}분'
                duration_guide = f'정확히 {tl} ({lang_name} {target_chars:,}자)'

        from google import genai as _genai
        from google.genai import types as _gtypes
        from datetime import datetime, timezone, timedelta as _tdd
        _kst = timezone(_tdd(hours=9))
        _today = datetime.now(_kst).strftime('%Y년 %m월 %d일')
        client = _require_gemini_client()

        # ── Step 1: Google Search로 리서치 자료 수집 ─────────────────────────
        _research_prompt = (
            f'[오늘: {_today}]\n'
            f'다음 주제에 대해 유튜브 대본 작성을 위한 핵심 정보를 조사해주세요.\n'
            f'주제: {keyword}\n\n'
            f'- 최신 사실, 수치, 사례, 배경을 최대한 풍부하게 수집하세요\n'
            f'- 대본에 쓸 수 있는 흥미로운 에피소드·반전·구체적 사례 위주로\n'
            f'- 수집한 정보를 항목별로 정리해주세요 (요약 금지, 상세히)'
        )
        _research_text = ''
        try:
            _r_resp = _gemini_generate_with_grounding(
                client, 'gemini-2.5-flash', _research_prompt,
                max_output_tokens=8192, thinking_budget=0,
            )
            _research_text = (_r_resp.text or '').strip()
            _log_error(f'[generate_script] 리서치 완료: {len(_research_text)}자', '')
        except Exception as _re:
            _log_error(f'[generate_script] 리서치 실패 ({_re}), 키워드만으로 진행', '')

        # ── Step 2: 리서치 자료 기반 대본 작성 ──────────────────────────────
        # [v7.2.9] 체크포인트 기호 ¼½¾ → 25%/50%/75% 변경
        # [v7.3.8] 25%/50%/75% 문자열이 프롬프트에 6번 등장 → Gemini가 본문에 (50%)/(75%) 베끼는 문제 재발
        # → 프롬프트에서 "25%/50%/75%" 리터럴 제거하고 "초반/중반/후반" 한국어로 전환
        # → 동시에 _strip_meta_commentary 에 `(숫자%)` 퍼센트 마커 스트립 패턴 추가 (이중 방어)
        _source_section = (
            f'[리서치 자료 — 아래 내용을 바탕으로 대본을 작성하세요]\n{_research_text}\n\n'
            if _research_text else
            f'[주제]\n{keyword}\n\n'
        )
        _write_prompt = f"""[오늘: {_today}]
당신은 유튜브 대본 전문 작가입니다. 아래 리서치 자료를 바탕으로 나레이션 대본을 작성하세요.
{lang_instr}

{_source_section}[작성 조건]
주제: {keyword}
형식: YouTube {format_desc} / TTS 나레이션 전용

[★★★ 분량 — 반드시 준수 ★★★]
목표: {duration_guide}
TTS 속도: 초당 {cps}글자 ({lang_name} 기준)
허용 범위: {int(target_chars * 0.90):,}~{int(target_chars * 1.10):,}자 — 이 범위 미달은 실패입니다
진행 기준(내부 점검용): 초반 {int(target_chars * 0.25):,}자 / 중반 {int(target_chars * 0.5):,}자 / 후반 진입 {int(target_chars * 0.75):,}자
↳ 각 지점에서 글자 수를 스스로 점검하고, 부족하면 소재를 더 구체적인 예시·배경·맥락으로 깊게 전개하세요. 요약하거나 마무리하려는 충동을 억제하고 끝까지 밀도를 유지하세요.
↳ 위 기준은 내부 점검용이며 어떤 형태로도 대본 본문에 드러내지 마세요.

[제약]
1. 팩트: 리서치에 있는 사실·수치만 사용. 없는 내용 추가 금지.
2. TTS 규칙: 한글(영어) 괄호 병기 금지 / 날짜·시점 대본 삽입 금지
3. 출력: 나레이션만. 씬 구분·메타 정보·설명 일절 없이.
4. ❌ 절대 금지: "글자 수:", "총 글자 수:", "준수했습니다", 퍼센트 마커(예: (50%)), 진행 기준 수치, "(숫자자)" 등 메타 문구·진행 마커 일체 — 나레이션 텍스트만 출력
5. ❌ 인물명 금지: 유튜버·채널명·방송인 이름 삽입 금지
6. ❌ 자기소개·인터뷰 형식 금지

[품질]
- 첫 문장: 강한 후크 / 중반: 궁금증·반전 배치 / 마무리: 인상적인 문장
- 독창적 관점·해석 포함 (단순 정보 나열 금지)
- 대화체, 팩트가 강하면 수식어 절제

나레이션 대본만 출력하세요."""

        try:
            _w_resp = _gemini_generate_with_retry(
                client, 'gemini-2.5-flash',
                contents=_write_prompt,
                config=_gtypes.GenerateContentConfig(
                    max_output_tokens=65536,
                    thinking_config=_gtypes.ThinkingConfig(thinking_budget=0),
                )
            )
            generated_script = _strip_meta_commentary((_w_resp.text or '').strip())
        except Exception as _we:
            _log_error(f'[generate_script] 대본 작성 실패: {_we}', traceback.format_exc())
            return jsonify({'success': False, 'error': f'대본 작성 중 오류: {_we}'}), 500

        if not generated_script:
            return jsonify({'success': False, 'error': '대본 생성에 실패했습니다. 다시 시도해주세요.'}), 500

        _log_error(f'[generate_script] 완료: {len(generated_script)}자 (목표 {target_chars}자)', '')
        return jsonify({'success': True, 'script': generated_script, 'generated_length': len(generated_script)})

    except Exception as e:
        _log_error(f'[/api/generate_script] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

# ═══════ Script Studio APIs ═══════

def _extract_subtitles(url):
    """YouTube URL에서 자막 추출 (스타일 분석용)"""
    import re
    try:
        match = re.search(r'(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})', url)
        if not match:
            return None
        vid_id = match.group(1)
        from youtube_transcript_api import YouTubeTranscriptApi
        ytt_api = YouTubeTranscriptApi()
        transcript_list = ytt_api.fetch(vid_id, languages=['ko', 'en'])
        return ' '.join([item.text for item in transcript_list])[:5000]
    except Exception:
        return None


def _crawl_url(url):
    """웹 URL에서 텍스트 추출 (뉴스 기사 등)"""
    try:
        import requests as _req
        from bs4 import BeautifulSoup as _BS
        resp = _req.get(url, timeout=10, headers={'User-Agent': 'Mozilla/5.0'})
        resp.raise_for_status()
        soup = _BS(resp.text, 'html.parser')
        # Remove script/style
        for tag in soup(['script', 'style', 'nav', 'footer', 'header', 'aside']):
            tag.decompose()
        text = soup.get_text(separator='\n', strip=True)
        # Clean up
        lines = [l.strip() for l in text.split('\n') if l.strip()]
        return '\n'.join(lines)[:5000]
    except Exception:
        return None


@app.route('/api/script_studio/extract_file', methods=['POST'])
def api_script_studio_extract_file():
    """PDF/TXT 파일에서 텍스트 추출"""
    try:
        if 'file' not in request.files:
            return jsonify({'success': False, 'error': '파일이 없습니다.'}), 400
        f = request.files['file']
        fname = f.filename.lower()
        if fname.endswith('.txt') or fname.endswith('.text'):
            text = f.read().decode('utf-8', errors='ignore')
        elif fname.endswith('.pdf'):
            try:
                import pdfplumber
                import io
                pdf_bytes = f.read()
                text_parts = []
                with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
                    for page in pdf.pages[:50]:  # max 50 pages
                        page_text = page.extract_text()
                        if page_text:
                            text_parts.append(page_text)
                text = '\n'.join(text_parts)
            except ImportError:
                # fallback: PyPDF2
                try:
                    import PyPDF2, io
                    pdf_bytes = f.read()
                    reader = PyPDF2.PdfReader(io.BytesIO(pdf_bytes))
                    text_parts = []
                    for page in reader.pages[:50]:
                        t = page.extract_text()
                        if t:
                            text_parts.append(t)
                    text = '\n'.join(text_parts)
                except Exception:
                    return jsonify({'success': False, 'error': 'PDF 라이브러리가 설치되어 있지 않습니다.'}), 500
        else:
            return jsonify({'success': False, 'error': '지원하지 않는 파일 형식입니다. (PDF, TXT만 가능)'}), 400

        text = text[:15000]
        return jsonify({'success': True, 'text': text})
    except Exception as e:
        _log_error(f'[/api/script_studio/extract_file] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


def _require_gemini_client():
    # [v7.3.8] GEMINI_API_KEY 미설정 시 SDK 가 'Missing key inputs argument!' 영문 에러를 던져
    # 사용자가 원인을 알 수 없던 문제 방지. 호출부에서 이 헬퍼를 쓰면 친절한 한국어 메시지가
    # jsonify 로 전달됨 (상위 try/except 또는 _handle_unhandled_exception 이 catch).
    from google import genai as _genai
    if not GEMINI_API_KEY:
        raise ValueError('Gemini API 키가 설정되지 않았습니다. 좌측 사이드바 "API 키 변경" 메뉴에서 Gemini API 키를 입력해주세요.')
    return _genai.Client(api_key=GEMINI_API_KEY)


def _gemini_generate_with_retry(client, model, contents, config=None, max_retries=3):
    """Gemini API 호출 + 503/429 자동 재시도 (지수 백오프).
    모든 retry 실패 시 → 4단계 fallback 체인 (이미지 생성 모델 제외):
    2.5 Flash → 3 Flash → 2.5 Pro → 3.1 Pro Preview"""
    import time as _rt
    # [v7.x.x] 2.5 Flash/Pro 2단계 → 4단계 fallback 확장 (503 high demand 대응 강화)
    # 이미지 생성 모델(gemini-*-image)은 텍스트 모델로 fallback 불가하므로 제외
    _FALLBACK_CHAIN = ['gemini-2.5-flash', 'gemini-2.5-pro', 'gemini-3.1-pro-preview']

    def _is_retriable(err_str):
        return '503' in err_str or '429' in err_str or 'UNAVAILABLE' in err_str or 'RESOURCE_EXHAUSTED' in err_str

    def _try_model(_model, _config=config):
        _last_err = None
        _cfg = _config
        for attempt in range(max_retries):
            try:
                kwargs = {'model': _model, 'contents': contents}
                if _cfg:
                    kwargs['config'] = _cfg
                return client.models.generate_content(**kwargs)
            except Exception as e:
                err_str = str(e)
                _last_err = e
                # [v7.x.x] thinking_budget=0 미지원 모델 대응: config에서 thinking_config 제거 후 즉시 재시도
                if 'Budget 0 is invalid' in err_str or 'budget' in err_str.lower() and 'invalid' in err_str.lower():
                    if _cfg and hasattr(_cfg, 'thinking_config') and _cfg.thinking_config is not None:
                        print(f"[Gemini] {_model} thinking_budget=0 미지원 → thinking_config 제거 후 재시도")
                        try:
                            _cfg = type(_cfg)(**{k: v for k, v in _cfg.__dict__.items() if k != 'thinking_config' and v is not None})
                        except Exception:
                            _cfg = None
                        continue
                if _is_retriable(err_str) and attempt < max_retries - 1:
                    wait = (attempt + 1) * 10  # 10초, 20초
                    print(f"[Gemini Retry] {_model} {attempt+1}/{max_retries} - waiting {wait}s: {err_str[:100]}")
                    _rt.sleep(wait)
                else:
                    break
        return _last_err

    # 1차: 원본 모델 시도
    result = _try_model(model)
    if not isinstance(result, Exception):
        _log(f'[Gemini] {model} 성공')
        return result

    # 이미지 생성 모델은 텍스트 모델로 fallback 불가 → 바로 raise
    if 'image' in model:
        raise result

    # 2차~: fallback 체인 순회 (원본 모델 이후부터)
    last_err = result
    try:
        start_idx = _FALLBACK_CHAIN.index(model) + 1
    except ValueError:
        start_idx = 0  # 체인에 없는 모델이면 처음부터

    for fb_model in _FALLBACK_CHAIN[start_idx:]:
        if fb_model == model:
            continue
        _log(f'[Gemini Fallback] {model} 실패 → {fb_model} 시도')
        result = _try_model(fb_model)
        if not isinstance(result, Exception):
            _log(f'[Gemini] {fb_model} fallback 성공')
            return result
        last_err = result
        err_str = str(last_err)
        if not _is_retriable(err_str):
            break  # 503/429가 아닌 에러면 다음 fallback도 같은 에러일 가능성 높음
        _log(f'[Gemini Fallback 실패] {fb_model}도 안 됨: {err_str[:100]}')

    raise last_err


def _gemini_generate_with_grounding(client, model, contents, max_retries=3,
                                     max_output_tokens=None, thinking_budget=None):
    """Gemini API 호출 + Google Search grounding 선호.
    1) grounding 성공(chunks>0) → 해당 응답 반환
    2) grounding 실패지만 텍스트는 생성됨 → best-effort로 응답 반환 (sources 빈 배열)
       → 호출부가 그대로 다음 단계로 넘어갈 수 있게 (리서치/대본 생성 끊김 방지)
    3) 텍스트도 없이 예외만 발생 → RuntimeError raise
    Flash 503 모두 실패 시 → gemini-2.5-pro 자동 fallback.
    max_output_tokens, thinking_budget 추가 파라미터 지원."""
    import time as _rt
    from google.genai import types as _gtypes

    def _build_config():
        kwargs = {'tools': [_gtypes.Tool(google_search=_gtypes.GoogleSearch())]}
        if max_output_tokens is not None:
            kwargs['max_output_tokens'] = max_output_tokens
        if thinking_budget is not None:
            kwargs['thinking_config'] = _gtypes.ThinkingConfig(thinking_budget=thinking_budget)
        return _gtypes.GenerateContentConfig(**kwargs)

    def _has_grounding(res):
        for candidate in (res.candidates or []):
            gm = getattr(candidate, 'grounding_metadata', None)
            if gm:
                chunks = getattr(gm, 'grounding_chunks', None) or []
                if len(chunks) > 0:
                    return True
        return False

    def _has_text(res):
        try:
            return bool(res and res.text and res.text.strip())
        except Exception:
            return False

    # [v7.3.0] per-call 타임아웃: generate_content가 hang되면 무한대기 방지
    import concurrent.futures as _cf
    _PER_CALL_TIMEOUT = 60  # 초

    def _try_one_model(_model, _max_retries):
        """Returns: (res_with_grounding, res_text_only_best_effort, last_error)"""
        last_error = None
        best_effort = None  # grounding 없지만 텍스트는 있는 응답 (최후의 보루)
        for attempt in range(_max_retries):
            try:
                # [v7.3.0] 60초 per-call 타임아웃 — API hang 시 무한대기 방지
                with _cf.ThreadPoolExecutor(max_workers=1) as _pool:
                    _fut = _pool.submit(
                        client.models.generate_content,
                        model=_model, contents=contents, config=_build_config()
                    )
                    res = _fut.result(timeout=_PER_CALL_TIMEOUT)
                if _has_grounding(res):
                    return res, None, None
                # 텍스트는 있는데 grounding만 없으면 일단 보관
                if _has_text(res) and best_effort is None:
                    best_effort = res
                last_error = 'Google Search grounding 메타데이터 없음 (검색 결과 미반영)'
                print(f"[Grounding/{_model}] attempt {attempt+1}/{_max_retries}: grounding metadata 없음, 재시도...")
                if attempt < _max_retries - 1:
                    _rt.sleep((attempt + 1) * 6)  # 6초, 12초 (high demand 피크 대응 강화)
            except Exception as e:
                last_error = str(e)
                # [v7.3.0] 타임아웃 시 명확한 메시지
                if isinstance(e, (_cf.TimeoutError, TimeoutError)):
                    last_error = f'API 응답 타임아웃 ({_PER_CALL_TIMEOUT}초 초과)'
                if attempt < _max_retries - 1:
                    wait = (attempt + 1) * 10  # 10초, 20초 (high demand 피크 대응 강화)
                    print(f"[Grounding/{_model} Retry] {attempt+1}/{_max_retries} - waiting {wait}s: {last_error[:100]}")
                    _rt.sleep(wait)
        return None, best_effort, last_error

    # [v7.x.x] 2단계 → 4단계 fallback 체인 확장 (503 high demand 대응 강화)
    _FALLBACK_CHAIN = ['gemini-2.5-flash', 'gemini-2.5-pro', 'gemini-3.1-pro-preview']

    def _is_retriable_err(e):
        # [v7.3.0] 타임아웃도 retriable 에러로 처리
        return e and ('503' in e or '429' in e or 'UNAVAILABLE' in e or 'RESOURCE_EXHAUSTED' in e or 'metadata 없음' in e or '타임아웃' in e)

    # fallback 순서 결정: 원본 모델 이후부터
    try:
        start_idx = _FALLBACK_CHAIN.index(model) + 1
    except ValueError:
        start_idx = 0

    # 1차: 원본 모델
    res, best_effort_1, err = _try_one_model(model, max_retries)
    if res is not None:
        return res

    # 2차~: fallback 체인 순회
    best_effort_last = best_effort_1
    for fb_model in _FALLBACK_CHAIN[start_idx:]:
        if fb_model == model:
            continue
        if not _is_retriable_err(err):
            break  # 503/429가 아닌 에러면 다음 fallback도 같은 에러일 가능성 높음
        print(f"[Grounding Fallback] {model} 실패 → {fb_model} 시도")
        res_fb, best_effort_fb, err_fb = _try_one_model(fb_model, max_retries)
        if res_fb is not None:
            return res_fb
        if best_effort_fb is not None:
            best_effort_last = best_effort_fb
        err = err_fb or err

    # 최후: grounding은 못 받았지만 텍스트라도 있으면 best-effort로 반환
    # (검색 결과 미반영 상태지만 리서치/대본 생성이 아예 끊기는 것보다 낫다)
    if best_effort_last is not None:
        print(f"[Grounding] ⚠️ grounding 메타데이터 없이 best-effort 응답 반환 (sources 없음, 텍스트는 생성됨)")
        return best_effort_last

    raise RuntimeError(f'Google Search 연결 실패 ({max_retries}회 시도, 4단계 fallback 포함): {err}')


# ── Gemini 비용 계산 ──────────────────────────────────────────────────────────
# 단가: USD / 토큰, 2026년 3월 기준 (≤200k 프롬프트 기준)
# thinking 토큰은 output 단가로 청구 (별도 단가 없음)
_GEMINI_PRICING = {
    'gemini-2.5-flash':       {'input': 0.30e-6, 'output': 2.50e-6},
    # gemini-3-flash-preview 제거: 대본 요약 문제 발생 (v7.x.x)
    'gemini-2.5-pro':         {'input': 1.25e-6, 'output': 10.00e-6},
    'gemini-3.1-pro-preview': {'input': 2.00e-6, 'output': 12.00e-6},
}

def _calc_gemini_cost(response, model):
    """Gemini API usage_metadata 기반 호출 비용 계산. 토큰 정보 없으면 None 반환.
    thinking 토큰은 output 단가로 청구되므로 output에 합산."""
    try:
        usage = getattr(response, 'usage_metadata', None)
        if not usage:
            return None
        inp   = getattr(usage, 'prompt_token_count',     0) or 0
        out   = getattr(usage, 'candidates_token_count', 0) or 0
        think = getattr(usage, 'thoughts_token_count',   0) or 0
        rates = _GEMINI_PRICING.get(model, _GEMINI_PRICING['gemini-2.5-pro'])
        usd   = inp * rates['input'] + (out + think) * rates['output']
        return {
            'model':           model,
            'input_tokens':    inp,
            'output_tokens':   out,
            'thinking_tokens': think,
            'usd':             round(usd, 6),
        }
    except Exception:
        return None


@app.route('/api/script_studio/extract_topics', methods=['POST'])
def api_script_studio_extract_topics():
    """벤치마킹 전략 텍스트에서 주제 4~5개 추출"""
    try:
        data = request.json or {}
        strategy = data.get('benchmark_strategy', '').strip()
        fmt = data.get('format', 'short')
        if not strategy:
            return jsonify({'success': False, 'error': '전략 내용을 입력해주세요.'}), 400

        from google import genai as _genai
        client = _require_gemini_client()
        format_label = '숏폼(60초 이내 쇼츠)' if fmt == 'short' else '롱폼(3~10분)'

        extract_prompt = f"""아래는 해외 유튜브 영상 벤치마킹 분석 결과입니다.
이 전략을 바탕으로 한국 유튜브 {format_label}에 적합한 대본 주제를 4~5개 추출해주세요.

[벤치마킹 전략]
{strategy[:6000]}

[출력 규칙]
- JSON 배열만 출력하세요. 다른 텍스트 일절 금지.
- 형식: [{{"title": "주제 제목", "reason": "이 주제를 선택한 이유(1~2문장)"}}]
- title은 유튜브 영상 주제처럼 구체적으로 (예: '500원만 들고 국밥집 찾아갔더니 20년 뒤 벌어진 일')
- 전략에서 언급된 구체적 아이디어(국밥집, 분식집, 택시 기사 등)를 적극 활용
- 4~5개 출력"""

        response = _gemini_generate_with_retry(client, 'gemini-2.5-flash', extract_prompt)
        raw = response.text.strip() if response.text else ''
        # JSON 파싱
        import json as _json, re as _re
        m = _re.search(r'\[.*\]', raw, _re.DOTALL)
        if not m:
            return jsonify({'success': False, 'error': '주제 추출 실패. 다시 시도해주세요.'}), 500
        topics = _json.loads(m.group())
        return jsonify({'success': True, 'topics': topics})

    except Exception as e:
        _log_error(f'[/api/script_studio/extract_topics] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/script_studio/research', methods=['POST'])
def api_script_studio_research():
    """Step 1→2: 레퍼런스 스타일 분석 + 주제 리서치"""
    import time as _time
    try:
        data = request.json or {}
        topic = data.get('topic', '').strip()
        ai_request = data.get('ai_request', '').strip()
        ref_urls = data.get('ref_urls', [])
        news_urls = data.get('news_urls', [])
        extra_materials = data.get('extra_materials', '').strip()
        benchmark_strategy = data.get('benchmark_strategy', '').strip()
        target_chars = data.get('target_chars', 300)
        fmt = data.get('format', 'short')

        if not topic:
            return jsonify({'success': False, 'error': '주제를 입력해주세요.'}), 400

        from google import genai as _genai
        from google.genai import types as _gtypes
        from datetime import datetime, timezone, timedelta as _tdd
        _kst = timezone(_tdd(hours=9))
        _today = datetime.now(_kst).strftime('%Y년 %m월 %d일')
        client = _require_gemini_client()

        # ── 1) 레퍼런스 영상 스타일 분석 ──
        style_analysis = ''
        _style_cost = None
        if ref_urls:
            subtitles = []
            for url in ref_urls[:3]:
                sub = _extract_subtitles(url)
                if sub:
                    subtitles.append(sub)

            if subtitles:
                style_prompt = f"""당신은 유튜브 대본 포맷 분석 전문가입니다.
아래 영상 자막을 보고, 이 영상의 대본 구조를 새 대본 작가가 바로 따라 쓸 수 있는 '구체적인 템플릿'으로 정리해주세요.

{chr(10).join([f'[영상 {i+1} 자막]{chr(10)}{s[:3000]}' for i, s in enumerate(subtitles)])}

[추출해야 할 항목]

1. 서술 포맷 (가장 중요)
   - 반복되는 문장/단락 구조가 있으면 그 패턴을 추출하세요.
   - 예: "**N째 날,** [당신은 ~를 합니다. 한편 상대방은 ~를 합니다.]" 반복
   - 예: "**[소제목] —** [설명] → [반전/결과]" 반복
   - 자막에서 실제 패턴을 찾아 그 형태 그대로 써주세요.

2. 화자 시점
   - 2인칭 직접화법 ("당신은 ~"), 1인칭, 3인칭 관찰자 등 중 어떤 형태인지

3. 진행 구조
   - 어떤 축으로 이야기가 전개되는지 (예: 시간 경과형, A vs B 대비형, 원인→결과형, 목록형 등)

4. 오프닝 패턴
   - 첫 1~2문장 형태 (질문형? 상황 설정형? 주장 먼저?)

5. 마무리 패턴
   - 결론을 어떻게 내리는지 (역설적 메시지? 행동 촉구? 여운 남기기?)

6. 문장 스타일
   - 문장 길이, 단락 구분 방식, 강조 표현 사용 여부

[주의]
- 자막이 외국어라면 언어 특성(어미, 조사)은 무시하고 구조만 분석하세요.
- 추상적인 설명("구어체", "친근함") 대신, 새 작가가 바로 따라 쓸 수 있는 구체적 템플릿 형태로 써주세요.
- 500자 이내로 간결하게."""

                try:
                    style_res = _gemini_generate_with_retry(
                        client, 'gemini-2.5-flash',
                        contents=style_prompt
                    )
                    style_analysis = style_res.text.strip() if style_res.text else ''
                    _style_cost = _calc_gemini_cost(style_res, 'gemini-2.5-flash')
                except Exception as _se:
                    _log_error(f'[script_studio/research] style analysis failed: {_se}', '')
                    _style_cost = None

        # ── 2) 길이에 따른 리서치 분량 자동 조정 ──
        if target_chars <= 1800:      # 5.5분 이하
            _extra_limit = 8000
            _all_extra_limit = 8000
            format_label = '숏폼 (60초 이내)' if fmt == 'short' else '롱폼 (5분 이내)'
        elif target_chars <= 3600:    # 5.5~11분
            _extra_limit = 12000
            _all_extra_limit = 12000
            format_label = f'롱폼 (약 {target_chars // 330}분)'
        elif target_chars <= 5400:    # 11~16분
            _extra_limit = 18000
            _all_extra_limit = 18000
            format_label = f'롱폼 (약 {target_chars // 330}분)'
        else:                         # 16분 초과
            _extra_limit = 25000
            _all_extra_limit = 25000
            format_label = f'롱폼 (약 {target_chars // 330}분)'

        # ── 3) 뉴스 URL 크롤링 (기존대로 3개 고정) ──
        crawled_materials = []
        if news_urls:
            for nurl in news_urls[:3]:
                crawled = _crawl_url(nurl)
                if crawled:
                    crawled_materials.append(f'[뉴스/웹: {nurl[:60]}]\n{crawled[:3000]}')

        # ── 4) 참고 자료 합치기 ──
        all_extra = ''
        parts = []
        if crawled_materials:
            parts.extend(crawled_materials)
        if extra_materials:
            parts.append(extra_materials)
        if parts:
            all_extra = '\n\n'.join(parts)[:_all_extra_limit]

        # ── 4-1) 벤치마킹 전략 섹션 ──
        benchmark_section = ''
        if benchmark_strategy:
            benchmark_section = f"""
[★ 해외 벤치마킹 전략 — 리서치 방향 가이드]
이 전략의 핵심 아이디어(스토리 구조, 감정 포인트, 한국화 방법)를 반영하여 리서치하세요:
{benchmark_strategy[:3000]}
"""

        # ── 5) 주제 리서치 (Google Search 포함) ──
        extra_section = ''
        if all_extra:
            extra_section = f"""\n[사용자 제공 참고 자료 — 반드시 활용]
아래 자료의 핵심 팩트, 수치, 사례를 리서치에 통합하세요:
{all_extra[:_extra_limit]}
"""

        ai_req_section = ''
        if ai_request:
            ai_req_section = f"\n[💡 사용자 추가 요청사항]\n이 요청사항의 맥락을 고려하여 리서치 방향을 잡으세요:\n{ai_request[:1000]}\n"

        # 롱폼 분량에 따라 리서치 항목·깊이 동적 조정
        if target_chars >= 5500:  # 약 17분 이상
            _research_items = """1. 📊 핵심 팩트 & 최신 통계 (수치 포함)
2. 💡 흥미로운 사례/에피소드 (시청자가 "와!" 할 만한 내용)
3. ⚡ 논쟁 포인트/반전 사실 (기존 상식을 뒤집는 내용)
4. 🏛️ 역사적 배경 & 맥락 (이 문제가 왜 지금 일어났는가)
5. 🌍 글로벌/비교 관점 (해외 사례, 국가 간 비교)
6. 🎯 시청자가 얻을 핵심 가치 (이 영상을 봐야 하는 이유)"""
            _research_depth = "각 리서치 항목마다 **최소 5~8개의 구체적인 단락과 풍부한 예시, 세부 데이터**를 꽉 채워 작성하세요."
        elif target_chars >= 3300:  # 약 10분 이상
            _research_items = """1. 📊 핵심 팩트 & 최신 통계 (수치 포함)
2. 💡 흥미로운 사례/에피소드 (시청자가 "와!" 할 만한 내용)
3. ⚡ 논쟁 포인트/반전 사실 (기존 상식을 뒤집는 내용)
4. 🏛️ 역사적 배경 & 맥락
5. 🎯 시청자가 얻을 핵심 가치 (이 영상을 봐야 하는 이유)"""
            _research_depth = "각 리서치 항목마다 **최소 4~6개의 구체적인 단락과 풍부한 예시, 세부 데이터**를 꽉 채워 작성하세요."
        else:
            _research_items = """1. 📊 핵심 팩트 & 최신 통계 (수치 포함)
2. 💡 흥미로운 사례/에피소드 (시청자가 "와!" 할 만한 내용)
3. ⚡ 논쟁 포인트/반전 사실 (기존 상식을 뒤집는 내용)
4. 🎯 시청자가 얻을 핵심 가치 (이 영상을 봐야 하는 이유)"""
            _research_depth = "각 리서치 항목마다 **최소 3~5개의 구체적인 단락과 풍부한 예시, 세부 데이터**를 꽉 채워 작성하세요."

        research_prompt = f"""[★★★ 현재 시점: {_today} ★★★]
[필수] 당신의 학습 데이터가 이 시점 이전에 끝나더라도, 오늘은 {_today}입니다.
- {_today} 이전에 발생한 사건(전쟁, 경제 위기, 정치 변동 등)은 실제로 일어난 사실입니다. "가상 시나리오"라고 표현하지 마세요.
- {_today} 이후의 일은 예측/전망으로 표현해도 됩니다.
- Google 검색 결과를 당신의 학습 데이터보다 우선하여 신뢰하세요.
- 반드시 {_today} 기준 가장 최신 정보를 검색하여 반영하세요. 오래된 정보보다 최신 정보를 우선합니다.

⚠️ 당신의 역할은 리서치 자료 수집입니다. 대본·나레이션을 작성하지 마세요.
- ❌ 절대 금지: "나레이션:", "[영상 전환:]", "(배경 음악:", "[후킹 요소]", "내레이션:" 등 대본 형식
- ❌ 절대 금지: 대화체·이야기 형식으로 정보를 재구성하는 것
- ✅ 올바른 출력: 팩트, 수치, 사례를 목록·항목 형식으로 정리한 리서치 자료

당신은 유튜브 영상 대본을 위한 리서치 전문가입니다.
다음 주제에 대해 {_today} 기준 최신 정보를 포함한 리서치 자료를 작성해주세요.

[주제] {topic}
[영상 형식] {format_label} (약 {target_chars}자 나레이션)
{extra_section}{benchmark_section}{ai_req_section}
[리서치 항목]
{_research_items}

[★★★ 분량 및 디테일 지시 — 매우 중요 ★★★]
이 영상은 약 {target_chars}자의 나레이션이 필요한 {format_label}입니다.
영상의 길이를 충분히 채울 수 있도록, {_research_depth} 수박 겉핥기식 요약은 안 됩니다.

[★★★ 출처 표기 — 필수 ★★★]
모든 핵심 팩트, 수치, 통계, 사건에 대해 반드시 출처를 표기하세요:
- 형식: 내용 [출처: URL 또는 매체명]
- 검색으로 확인한 모든 정보에 출처를 달아주세요

⚠️ 반드시 항목별 리서치 자료 형식으로만 출력하세요. 나레이션/대본 형식은 완전히 금지입니다. 불필요한 서론 없이 바로 내용만."""

        try:
            research_res = _gemini_generate_with_grounding(
                client, 'gemini-2.5-flash', research_prompt
            )
        except RuntimeError as _ge:
            return jsonify({
                'success': False,
                'error': f'⚠️ 실시간 검색 연결에 실패했습니다. 잠시 후 다시 시도해주세요.\n({_ge})'
            }), 500

        research = research_res.text.strip() if research_res.text else ''
        _research_cost = _calc_gemini_cost(research_res, 'gemini-2.5-flash')

        # ── 출처 URL 추출 (Gemini grounding metadata) ──
        grounding_sources = []
        try:
            for candidate in (research_res.candidates or []):
                gm = getattr(candidate, 'grounding_metadata', None)
                if not gm:
                    continue
                chunks = getattr(gm, 'grounding_chunks', None) or []
                for chunk in chunks:
                    web = getattr(chunk, 'web', None)
                    if web:
                        uri = getattr(web, 'uri', '')
                        title = getattr(web, 'title', '')
                        if uri:
                            grounding_sources.append({'url': uri, 'title': title})
                # Also check grounding_supports for inline citations
                supports = getattr(gm, 'grounding_supports', None) or []
                for sup in supports:
                    pass  # grounding_chunk_indices — already covered by chunks above
        except Exception as _src_e:
            _log_error(f'[script_studio/research] source extraction: {_src_e}', '')

        # 중복 제거
        seen_urls = set()
        unique_sources = []
        for s in grounding_sources:
            if s['url'] not in seen_urls:
                seen_urls.add(s['url'])
                unique_sources.append(s)

        # 비용 합산 (style + research)
        _total_usd = sum(
            c['usd'] for c in [_style_cost, _research_cost] if c is not None
        )
        return jsonify({
            'success': True,
            'research': research,
            'style_analysis': style_analysis,
            'sources': unique_sources,
            # grounding_ok=False: 실시간 검색 실패(chunks=0), AI 내부 지식으로만 생성된 best-effort 응답
            # → 프론트엔드가 노란 경고 박스 표시
            'grounding_ok': len(unique_sources) > 0,
            'cost': {'usd': round(_total_usd, 6)},
        })

    except Exception as e:
        _log_error(f'[/api/script_studio/research] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/script_studio/factcheck', methods=['POST'])
def api_script_studio_factcheck():
    """Step 2→3: 강화 팩트체크 — 반증 검색 + 날짜 강제 + 동적 항목 수 + 출처 반환"""
    try:
        data = request.json or {}
        research = data.get('research', '').strip()
        topic = data.get('topic', '').strip()
        ai_request = data.get('ai_request', '').strip()
        sources = data.get('sources', [])
        benchmark_strategy = data.get('benchmark_strategy', '').strip()
        target_chars = data.get('target_chars', 300)

        if not research:
            return jsonify({'success': False, 'error': '리서치 결과가 없습니다.'}), 400

        from google import genai as _genai
        from google.genai import types as _gtypes
        from datetime import datetime, timezone, timedelta as _tdd
        _kst = timezone(_tdd(hours=9))
        _today = datetime.now(_kst).strftime('%Y년 %m월 %d일')
        client = _require_gemini_client()

        # [v5.8.5] 동적 검증 항목 수 + 리서치 입력량: 대본 분량에 비례
        if target_chars <= 400:       # 숏폼 (~1분)
            _check_min, _check_max = 5, 8
            _fc_research_limit = 5000
        elif target_chars <= 1800:    # 5분 이하
            _check_min, _check_max = 8, 12
            _fc_research_limit = 8000
        elif target_chars <= 3600:    # 10분 이하
            _check_min, _check_max = 10, 15
            _fc_research_limit = 12000
        else:                         # 10분 초과
            _check_min, _check_max = 12, 20
            _fc_research_limit = 15000

        source_summary = ''
        if sources:
            src_lines = [f'- {s.get("title", s.get("url", ""))} ({s.get("url", "")})' for s in sources[:5]]
            source_summary = '\n[리서치에 사용된 출처]\n' + '\n'.join(src_lines)

        benchmark_ctx = ''
        if benchmark_strategy:
            benchmark_ctx = f"""
[벤치마킹 전략 맥락 — 팩트체크 시 참고]
아래 한국 시장 전략의 관점에서, 이 대본이 한국 시청자에게 공감될 수 있는지도 함께 판단하세요:
{benchmark_strategy[:1000]}
"""

        ai_req_section = ''
        if ai_request:
            ai_req_section = f"\n[💡 사용자 추가 요청사항]\n{ai_request[:1000]}\n"

        factcheck_prompt = f"""[★★★ 현재 시점: {_today} ★★★]

당신은 꼼꼼한 편집장입니다. 아래 리서치 요약이 원본 출처를 정확히 반영했는지 검증하세요.

⚠️ 역할은 오직 팩트체크입니다. 대본/나레이션/이야기 형식 출력 절대 금지.

[핵심 원칙]
- 이 리서치는 Google 실시간 검색으로 수집된 자료입니다. 출처 자체를 의심하지 마세요.
- 당신의 역할은 AI가 출처를 올바르게 요약/해석했는지 확인하는 것입니다.
- 출처에 없는 내용을 AI가 추가(할루시네이션)한 경우를 잡아내세요.

[주제] {topic}
{benchmark_ctx}{ai_req_section}
[리서치 요약 — 검증 대상]
{research[:_fc_research_limit]}
{source_summary}

[판정 기준]
✅ [정확] — 요약이 출처 내용과 일치하거나, 상식적으로 타당한 해석
⚠️ [확인 필요] — 출처에 직접 언급되지 않은 수치/통계를 AI가 추가한 것으로 보임. 대본 작성 시 해당 부분을 빼거나 완화할 것을 권장
❌ [오류] — 요약이 출처 내용과 명백히 모순되거나, 수치/날짜/인명 등이 잘못됨

[검증 초점]
1. 수치/통계 정확성: 리서치에 나온 숫자가 출처와 일치하는가?
2. 맥락 왜곡 여부: 출처의 맥락을 벗어나 과장하거나 축소하지 않았는가?
3. 할루시네이션 탐지: 출처에 없는 내용을 AI가 자체 생성하지 않았는가?
4. 시점 정확성: 과거 데이터를 현재로 제시하거나, 날짜가 잘못되지 않았는가?

[출력 형식]
1. 핵심 팩트 검증 ({_check_min}~{_check_max}개)
   각 항목: 판정 + 근거

2. [종합 신뢰도] — ✅/⚠️/❌ 각 건수 집계

한국어로 작성하세요."""

        try:
            # [v5.8.7] 소스 기반 요약 검증 — Google Search 재검색 제거
            # 리서치 단계에서 이미 그라운딩된 자료이므로, 재검색 대신 요약 정확성만 판단
            fc_res = _gemini_generate_with_retry(
                client, 'gemini-2.5-flash', factcheck_prompt
            )
        except RuntimeError as _ge:
            return jsonify({
                'success': False,
                'error': f'⚠️ 팩트체크에 실패했습니다. 잠시 후 다시 시도해주세요.\n({_ge})'
            }), 500

        factcheck_result = fc_res.text.strip() if fc_res.text else ''

        # [v5.8.7] 리서치 출처를 그대로 반환 (재검색하지 않으므로 별도 grounding 출처 없음)
        verified_research = research

        return jsonify({
            'success': True,
            'factcheck_result': factcheck_result,
            'verified_research': verified_research,
            'sources_checked': len(sources),
            'factcheck_sources': sources[:10]  # 리서치 단계에서 받은 출처 그대로 반환
        })

    except Exception as e:
        _log_error(f'[/api/script_studio/factcheck] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/script_studio/outline', methods=['POST'])
def api_script_studio_outline():
    """Step 3→4: 대본 구조 설계 (후킹, 재미포인트 포함)"""
    try:
        data = request.json or {}
        topic = data.get('topic', '').strip()
        ai_request = data.get('ai_request', '').strip()
        research = data.get('research', '')
        style_analysis = data.get('style_analysis', '')
        target_chars = data.get('target_chars', 300)
        fmt = data.get('format', 'short')
        duration_seconds = data.get('duration_seconds', 60)

        from google import genai as _genai
        client = _require_gemini_client()

        format_label = '숏폼 (60초 이내)' if fmt == 'short' else '롱폼'
        time_label = f'{duration_seconds // 60}분 {duration_seconds % 60}초' if duration_seconds % 60 else f'{duration_seconds // 60}분'

        style_instruction = ''
        if style_analysis:
            style_instruction = f"""
[★★ 레퍼런스 영상 구조 템플릿 — 최우선 적용 ★★]
아래는 사용자가 참고한 영상의 대본 구조 분석입니다.
이 구조 템플릿을 최우선으로 따르세요. 같은 서술 포맷, 화자 시점, 단락 패턴을 재현하세요.
단, 오프닝은 인사/자기소개가 아닌 '강한 후크'로 시작하세요. 레퍼런스가 인사로 시작하더라도 후크로 대체합니다.
새로운 주제에 맞게 내용만 바꾸고, 형식(포맷)은 가능한 한 그대로 유지하세요.

[레퍼런스 구조 분석]
{style_analysis}
단, 과장된 수사("소름 돋는", "충격적인")는 실제 내용에 맞을 때만 사용하세요.
"""

        ai_req_section = ''
        if ai_request:
            ai_req_section = f"\n[💡 사용자 추가 요청사항 - 톤/매너/구조에 필수 반영]\n{ai_request[:1000]}\n"

        # 아웃라인 입력 리서치 분량: 분량에 비례, 최대 14000자
        _outline_research_limit = min(14000, max(3000, target_chars * 2))

        outline_prompt = f"""당신은 유튜브 대본 구성 작가입니다.
아래 리서치 자료를 읽고, 대본 작가가 바로 집필에 쓸 수 있도록 두 가지를 출력하세요.

[주제] {topic}
[목표 분량] {time_label} (약 {target_chars}자 / 한국어 TTS 초당 5.5자)
{style_instruction}{ai_req_section}
[리서치 자료]
{research[:_outline_research_limit]}

## 1. 핵심 소재 (압축)
리서치에서 실제 대본에 쓸 팩트·수치·사례만 추려서 파트별로 정리하세요.
- 중복 제거, 약한 정보 생략, 강한 팩트(수치·사례)만 남기기
- 각 파트에 배치할 소재를 구체적으로 명시 (수치·출처 보존)
- ⚠️ 리서치에 명시된 내용만 포함. 리서치에 없는 수치·사실·정책은 절대 추가하지 마세요.

## 2. 대본 구조
전체 흐름: 후크 → 본론(점점 강하게) → 강력한 마무리
각 파트:
- 제목 + 목표 분량 (초)
- 이 파트에서 쓸 핵심 소재 (위에서 추린 것 중 해당 파트 것)
- 감정/흐름 포인트 (궁금증·반전·공감 등)

불필요한 서론 없이 바로 출력하세요."""

        response = _gemini_generate_with_retry(
            client, 'gemini-2.5-flash', outline_prompt
        )
        outline = response.text.strip() if response.text else ''

        return jsonify({'success': True, 'outline': outline})

    except Exception as e:
        _log_error(f'[/api/script_studio/outline] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/script_studio/write', methods=['POST'])
def api_script_studio_write():
    """Step 3→4: 대본 집필 (간소화 — 자동퇴고/논리검토 제거, 저작권 보호)"""
    import re as _re
    try:
        data = request.json or {}
        topic = data.get('topic', '').strip()
        ai_request = data.get('ai_request', '').strip()
        research = data.get('research', '')
        outline = data.get('outline', '').strip()  # 아웃라인 단계 결과 (있으면 리서치 대신 사용)
        style_analysis = data.get('style_analysis', '')
        target_chars = data.get('target_chars', 300)
        fmt = data.get('format', 'short')
        duration_seconds = data.get('duration_seconds', 60)
        benchmark_strategy = data.get('benchmark_strategy', '').strip()
        ai_provider = data.get('ai_provider', 'gemini')  # 'gemini' or 'claude'

        from datetime import datetime, timezone, timedelta as _tdd
        _kst = timezone(_tdd(hours=9))
        _today = datetime.now(_kst).strftime('%Y년 %m월 %d일')

        format_label = '숏폼 (60초 이내)' if fmt == 'short' else '롱폼'
        time_label = f'{duration_seconds // 60}분 {duration_seconds % 60}초' if duration_seconds % 60 else f'{duration_seconds // 60}분'

        style_instruction = ''
        if style_analysis:
            style_instruction = f"""
[말투/어투 가이드]
아래 스타일의 '말투, 어투, 구성 패턴'을 적용하세요:
{style_analysis}
단, 과장된 수사("소름 돋는", "충격적인")는 실제 내용에 맞을 때만 사용하세요.
"""

        verified = research  # 기본값, 아래에서 outline으로 교체될 수 있음


        # 벤치마킹 전략 섹션 — 항목별 활용/무시 가이드 명시
        benchmark_write_section = ''
        if benchmark_strategy:
            benchmark_write_section = f"""
[★ 해외 벤치마킹 전략 — 대본 작성 참고]
아래는 해외 영상 벤치마킹 분석 결과입니다. 대본 작성과 직접 관련된 요소만 추출하여 활용하세요.

[✅ 대본에 반영할 요소 (이것만 활용)]
- '주제 변형 전략' / '방법' 섹션: 한국화 방향, 배경 설정, 등장 소재 (국밥집·분식집·택시기사 등)
- '구체적인 예시 주제': 제안된 스토리 구조나 소재
- 스토리 전개 방식 (보은 구조, 반전 타이밍 등이 언급된 경우)
- 감정 포인트, 한국 시청자 공감 요소

[❌ 대본 작성 시 완전히 무시할 요소]
- 활용 가능성 점수 (예: 7/10점) — 대본과 무관
- 한국형 제목 후보 — 제목이지 대본 내용이 아님
- 썸네일 전략, 촬영/편집 스타일, 배경음악 추천 — 대본과 무관
- 번역/더빙 활용 여부 — 대본과 무관

[벤치마킹 전략 전문]
{benchmark_strategy[:4000]}
"""

        # ═══════════════════════════════════════════════════════════
        # [설계 의도] 팩트체크 단계 제거 (v5.8.7 이후)
        # ─────────────────────────────────────────────────────────
        # 기존: Research → Factcheck(gemini-2.5-flash) → Write(3.1 Pro)
        # 현재: Research → Write(3.1 Pro)
        #
        # [제거 이유 — 사용자 확인]
        # 1. 리서치 단계에서 Google Grounding으로 이미 충분히 조사한 자료를
        #    Factcheck가 다시 조사/검증 → 불필요한 리소스 중복 소모
        # 2. 근거 있는 실제 자료를 Factcheck가 "미검증"으로 오판단하는 오류 발생
        #    → 사용자가 "검증되지 않았다"는 잘못된 경고 받는 문제 제거
        #
        # [속도 보정 — 입력 토큰 제한]
        # - Factcheck 제거로 write 입력이 15000자로 늘어남 → 생성 시간 증가
        # - 분량별 _research_limit으로 적정량만 전달 (맥락 보존, 토큰 절감)
        # ═══════════════════════════════════════════════════════════
        # 아웃라인이 있으면 압축된 아웃라인 사용, 없으면 날것 리서치를 분량에 맞게 제한
        if outline:
            verified = outline
            _research_limit = len(outline)  # 아웃라인은 이미 압축됐으므로 전체 사용
        else:
            _research_limit = min(18000, max(4000, target_chars * 2 + 4000))

        # [v5.8.7] 사용자 요청을 의도 기반으로 해석하도록 가이드 추가
        ai_req_section = ''
        if ai_request:
            ai_req_section = f"""\n[⭐⭐ 사용자 추가 요청사항 (최우선 반영) ⭐⭐]
{ai_request[:1000]}

[⚠️ 요청 해석 가이드 — 문자 그대로가 아닌 의도를 파악하세요]
사용자의 요청을 표면적으로 해석하지 말고, 대본 품질 관점에서 의도를 파악하세요.
예시:
- "숫자를 적게 써" → ❌ 아라비아 숫자를 한글로 바꾸라는 뜻이 아님 → ✅ 통계/수치 인용 빈도를 줄이고, 서사와 스토리텔링 중심으로 쓰라는 뜻
- "딱딱하지 않게" → ❌ 경어를 빼라는 뜻이 아님 → ✅ 친근하고 대화하듯 풀어쓰라는 뜻
- "쉽게 써줘" → ❌ 내용을 빼라는 뜻이 아님 → ✅ 전문 용어를 풀어 설명하라는 뜻
"""

        _source_label = '아웃라인 & 핵심 소재 — 이 내용만 사용하세요. 여기에 없는 사실·수치는 추가하지 마세요.' if outline else f'리서치 자료 — Google 실시간 검색 수집, {_today} 기준'
        write_prompt = f"""[오늘: {_today}]
당신은 유튜브 대본 작가입니다. 아래 자료를 바탕으로 나레이션 대본을 작성하세요.

[{_source_label}]
{verified[:_research_limit]}

[작성 조건]
주제: {topic}
형식: YouTube {format_label} / TTS 나레이션 전용
{style_instruction}{ai_req_section}{benchmark_write_section}
[★★★ 분량 — 반드시 준수 ★★★]
목표: {target_chars}자 (공백 제외) / {time_label} / 한국어 TTS 초당 5.5자
허용 범위: {int(target_chars * 0.90)}~{int(target_chars * 1.10)}자 — 이 범위 미달은 실패입니다
체크포인트: ¼={target_chars // 4}자 / ½={target_chars // 2}자 / ¾={target_chars * 3 // 4}자
↳ 각 체크포인트마다 자신의 글자 수를 확인하세요. 부족하면 각 소재를 더 구체적인 예시·배경·맥락으로 깊게 전개하세요. 요약하거나 정리하려는 충동을 억제하고 끝까지 밀도를 유지하세요.

[제약 — 반드시 준수]
1. 팩트: 리서치에 있는 사실·수치만 사용. 수치·단위·기관명 변경 및 추가 금지. 확정 사실과 주장 구분.
   ↳ 정책·제도·규제는 실제로 발표되거나 시행된 것만. 리서치에 없는 대책이나 조치는 언급하지 않는다.
2. 중복 금지: 한 번 언급한 내용(사실·수치·표현) 반복 금지. 유사 정보는 가장 강한 것 하나만 선택.
3. TTS 규칙: 한글(영어) 괄호 병기 금지 / 날짜·시점 대본 삽입 금지 / 시각 자료 참조 문구 금지.
4. 출력: 나레이션만. 씬 구분·메타 정보·설명 일절 없이. ❌ "글자 수:", "¼", "½", "¾", "(숫자자)" 등 메타 문구 절대 금지.
5. 소숫점: 금액 반올림 / 퍼센트 5% 이상 반올림, 미만 유지.
6. 오프닝 중복 금지: 인사·자기소개·시청자 호칭("여러분", "안녕하세요" 등)은 대본 전체에서 최대 1회. 후크가 곧 오프닝이다 — 후크와 별도로 인사를 넣지 않는다.

[품질]
- 첫 문장: 강한 후크 (=오프닝). 별도 인사 없이 후크로 바로 시작한다. / 중반: 궁금증·반전 배치 / 마무리: 인상적인 문장
- 흐름: 같은 장소·주체에 대한 이야기는 한 곳에서 끝낸다. 한 번 마무리된 주제로 다시 돌아오면 시청자의 집중이 끊긴다.
  서사는 '가까운 것 → 현장 → 구조적 원인'처럼 점점 크고 무거워지는 방향으로 흘러갈 때 가장 강한 인상을 남긴다.
- 어투: 대화체, 팩트가 강하면 수식어 절제
- 독창적 관점·해석 포함 (단순 정보 나열 금지)
- 강조 부사(아주·정말·매우·진짜·무서운·엄청 등)는 쓸 때마다 '이 단어가 없어도 문장이 충분히 강한가?' 한 번 확인한다. 같은 단어가 자주 반복되면 효과가 희석되므로 '가파르게', '거침없이', '섬뜩한' 등으로 바꾸거나 그냥 빼는 게 더 날카롭다.

나레이션 대본만 출력하세요."""

        import time as _wt
        _w_start = _wt.time()
        _used_fallback = False
        _write_cost = None

        if ai_provider == 'claude':
            # ── Claude (Anthropic) 경로 ──────────────────────────────────────
            if not CLAUDE_API_KEY:
                return jsonify({'success': False, 'error': 'Claude API 키가 설정되지 않았습니다. 설정 페이지에서 키를 입력해주세요.'}), 400
            import anthropic as _anthropic
            _claude_model = 'claude-sonnet-4-6'
            _claude_max_tokens = min(64000, max(8192, int(target_chars * 2) + 4096))
            print(f"[ScriptStudio/write] Claude 모드: 모델={_claude_model}, max_tokens={_claude_max_tokens}")
            _ac = _anthropic.Anthropic(api_key=CLAUDE_API_KEY)
            _claude_resp = _ac.messages.create(
                model=_claude_model,
                max_tokens=_claude_max_tokens,
                temperature=1.0,
                system=f'당신은 유튜브 대본 전문 작가입니다. 오늘 날짜는 {_today}입니다. 주어진 조건을 정확히 따르며 나레이션 대본만 출력합니다.',
                messages=[{'role': 'user', 'content': write_prompt}]
            )
            _write_model = _claude_model
            script = _claude_resp.content[0].text.strip() if _claude_resp.content else ''
            _w_elapsed = _wt.time() - _w_start
            _in_tok = _claude_resp.usage.input_tokens if _claude_resp.usage else 0
            _out_tok = _claude_resp.usage.output_tokens if _claude_resp.usage else 0
            # claude-sonnet-4-6: $3/M input, $15/M output
            _usd = round(_in_tok * 3 / 1_000_000 + _out_tok * 15 / 1_000_000, 6)
            _write_cost = {'usd': _usd, 'input_tokens': _in_tok, 'output_tokens': _out_tok}
            print(f"[ScriptStudio/write] Claude 완료: {_w_elapsed:.1f}초, 대본 {len(script)}자, 비용 ${_usd}")

        else:
            # ── Gemini 단일호출 ───────────────────────────────────────────────
            from google import genai as _genai
            from google.genai import types as _wtypes
            import threading as _threading
            client = _require_gemini_client()

            _write_model = 'gemini-3.1-pro-preview'
            _fallback_model = 'gemini-2.5-pro'
            _TIMEOUT_SEC = 300
            _max_tokens = min(65536, max(8192, int(target_chars * 2) + 4096))
            _gen_config = _wtypes.GenerateContentConfig(
                max_output_tokens=_max_tokens,
                temperature=1.0,
            )

            def _call_write(model, result_box, cfg):
                try:
                    result_box['response'] = _gemini_generate_with_retry(
                        client, model, write_prompt, config=cfg
                    )
                except Exception as e:
                    result_box['error'] = e

            _log_script(f"[ScriptStudio/write] 시작: 모델={_write_model}, target_chars={target_chars}, 프롬프트={len(write_prompt)}자")
            _wresult = {}
            _wt2 = _threading.Thread(target=_call_write, args=(_write_model, _wresult, _gen_config), daemon=True)
            _wt2.start()
            _wt2.join(timeout=_TIMEOUT_SEC)

            _need_fallback = False
            if _wt2.is_alive():
                _need_fallback = True
                _used_fallback = True
                _log_script(f"[ScriptStudio/write] {_TIMEOUT_SEC}초 타임아웃 → {_fallback_model} fallback")
            elif 'error' in _wresult:
                _err_str = str(_wresult['error'])
                if '503' in _err_str or 'UNAVAILABLE' in _err_str or 'RESOURCE_EXHAUSTED' in _err_str:
                    _need_fallback = True
                    _used_fallback = True
                    _log_script(f"[ScriptStudio/write] 오류 → {_fallback_model} fallback: {_err_str[:80]}")
                else:
                    raise _wresult['error']

            if _need_fallback:
                _fallback_config = _wtypes.GenerateContentConfig(
                    max_output_tokens=min(65536, max(8192, int(target_chars * 2) + 4096)),
                    temperature=1.0,
                )
                _wresult2 = {}
                _call_write(_fallback_model, _wresult2, _fallback_config)
                if 'error' in _wresult2:
                    raise _wresult2['error']
                response = _wresult2['response']
                _write_model = _fallback_model
            else:
                response = _wresult['response']

            script = response.text.strip() if response.text else ''
            _write_cost = _calc_gemini_cost(response, _write_model)
            _w_elapsed = _wt.time() - _w_start
            _log_script(f"[ScriptStudio/write] 완료: {_w_elapsed:.1f}초, 대본={len(script)}자, 모델={_write_model}, 비용=${_write_cost['usd'] if _write_cost else '?'}")

        # ── 후처리: 한글(영어) 병기 패턴 자동 제거 ──
        script = _re.sub(r'([\uac00-\ud7a3]+)\s*\([A-Za-z][A-Za-z0-9\s&\'\-\.]*\)', r'\1', script)
        script = _re.sub(r'\([A-Za-z][A-Za-z0-9\s&\'\-\.]*\)\s*([\uac00-\ud7a3]+)', r'\1', script)
        # ── 후처리: Claude가 출력하는 구분선 제거 (---, ***, ===)
        script = _re.sub(r'^\s*[-*=]{2,}\s*$', '', script, flags=_re.MULTILINE)
        script = _re.sub(r'\n{3,}', '\n\n', script).strip()
        # ── 후처리: AI 메타 설명 제거 (글자수 안내, 준수 확인 등)
        script = _strip_meta_commentary(script)

        if not script:
            return jsonify({'success': False, 'error': '대본 생성에 실패했습니다.'}), 500

        # 분량 로그만 기록 (보정 없음 — 팩트 왜곡 방지)
        if target_chars > 0:
            _actual = len(_re.sub(r'\s+', '', script))
            print(f"[ScriptStudio/write] 분량 결과: {_actual}자 / 목표 {target_chars}자")

        _report_gemini_use_to_cloud()  # 환불 체크용 AI 사용 카운터 증가
        return jsonify({
            'success': True,
            'script': script,
            'logic_review': '',
            'cost': {'usd': _write_cost['usd'] if _write_cost else None,
                     'tokens': _write_cost if _write_cost else None},
            'model_used': _write_model,
            'model_fallback': _used_fallback,
        })


    except Exception as e:
        _log_error(f'[/api/script_studio/write] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/script_studio/revise', methods=['POST'])
def api_script_studio_revise():
    """수동 퇴고 요청 — 간소화 (논리 재검토 제거, 저작권 보호 추가)"""
    try:
        data = request.json or {}
        script = data.get('script', '').strip()
        ai_request = data.get('ai_request', '').strip()
        style_analysis = data.get('style_analysis', '')
        target_chars = data.get('target_chars', 300)
        if not script:
            return jsonify({'success': False, 'error': '대본이 없습니다.'}), 400

        from google import genai as _genai
        import re as _re
        client = _require_gemini_client()

        actual_chars = len(_re.sub(r'\s+', '', script))
        style_note = f'\n[스타일 유지]\n{style_analysis}\n※ 단, 과장 수사는 실제 내용에 맞을 때만 유지하세요.' if style_analysis else ''

        ai_req_section = ''
        if ai_request:
            ai_req_section = f"\n[⭐⭐ 사용자 추가 요청사항 (최우선 반영) ⭐⭐]\n{ai_request[:1000]}\n"

        revise_prompt = f"""당신은 유튜브 대본 전문 에디터입니다.
아래 대본을 전문적으로 퇴고해주세요.

[현재 글자 수] 약 {actual_chars}자 (목표: {target_chars}자 이내)
{style_note}{ai_req_section}

[퇴고 기준]
1. 후크 강화: 첫 1~2문장이 시청자를 확실히 잡는지 확인. 약하면 재작성
2. 군더더기 제거: 불필요한 수식어, 반복 표현 제거
3. 전환 자연스럽게: 파트 간 연결이 어색하면 수정
4. 감정 곡선 점검: 중간에 처지는 구간이 있으면 재미/긴장 요소 추가
5. 마무리 강화: 여운이 남는 마무리인지 점검
6. 분량 조절: {target_chars}자 이내
7. 대본만 출력 (수정사항 설명, 메타 정보 절대 금지)
8. ★★★ 한글(영어) 병기 절대 금지 ★★★ — TTS용이므로 괄호 안에 영어 넣지 마세요
   - ❌ 금지: "코스피(KOSPI)", "서킷브레이커(Circuit Breaker)"
   - ✅ 올바른: "코스피", "서킷브레이커", "ETF", "S&P 500"
9. ★★★ 어문저작권 보호 ★★★ — 다른 영상/기사 문장 복사 금지. 모든 문장을 독창적으로 재작성

[원본 대본]
{script}"""

        response = _gemini_generate_with_retry(
            client, 'gemini-2.5-flash', revise_prompt
        )
        revised = response.text.strip() if response.text else ''

        # ── 후처리: 한글(영어) 병기 패턴 자동 제거 ──
        revised = _re.sub(r'([\uac00-\ud7a3]+)\s*\([A-Za-z][A-Za-z0-9\s&\'\-\.]*\)', r'\1', revised)
        revised = _re.sub(r'\([A-Za-z][A-Za-z0-9\s&\'\-\.]*\)\s*([\uac00-\ud7a3]+)', r'\1', revised)

        if not revised:
            return jsonify({'success': False, 'error': '퇴고 결과가 비어있습니다.'}), 500

        return jsonify({'success': True, 'script': revised, 'logic_review': ''})

    except Exception as e:
        _log_error(f'[/api/script_studio/revise] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/script_studio/translate', methods=['POST'])
def api_script_studio_translate():
    """완성 대본을 다른 언어로 번역"""
    import re as _re
    try:
        data = request.json or {}
        script = data.get('script', '').strip()
        target_language = data.get('target_language', '영어').strip()

        if not script:
            return jsonify({'success': False, 'error': '번역할 대본이 없습니다.'}), 400

        from google import genai as _genai
        client = _require_gemini_client()

        translate_prompt = f"""아래 유튜브 나레이션 대본을 {target_language}로 번역해주세요.

[번역 규칙]
- 단어 대 단어 직역이 아닌, {target_language} 유튜브 시청자에게 자연스럽게 들리는 구어체로 번역
- 원본의 감정 흐름, 톤, 구성 패턴 유지
- TTS용 대본이므로 읽기 쉽고 귀에 잘 들리는 표현 사용
- 번역 결과 대본만 출력 (설명이나 메타 정보 없이)

[원본 대본]
{script}"""

        response = _gemini_generate_with_retry(client, 'gemini-2.5-flash', translate_prompt)
        translated = response.text.strip() if response.text else ''

        if not translated:
            return jsonify({'success': False, 'error': '번역 결과가 비어있습니다.'}), 500

        return jsonify({'success': True, 'script': translated, 'target_language': target_language})

    except Exception as e:
        _log_error(f'[/api/script_studio/translate] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/script_studio/suggest_topics', methods=['POST'])
def api_script_studio_suggest_topics():
    """채널 설명 기반 AI 주제 추천"""
    import json as _json
    try:
        data = request.json or {}
        channel_desc = data.get('channel_description', '').strip()
        fmt = data.get('format', 'short')

        if not channel_desc:
            return jsonify({'success': False, 'error': '채널 설명을 입력해주세요.'}), 400

        from google import genai as _genai
        from google.genai import types as _gtypes
        from datetime import datetime, timezone, timedelta as _tdd
        _kst = timezone(_tdd(hours=9))
        _today = datetime.now(_kst).strftime('%Y년 %m월 %d일')
        client = _require_gemini_client()

        format_label = '숏폼 (60초 이내 Shorts)' if fmt == 'short' else '롱폼 (3~10분)'

        suggest_prompt = f"""[오늘 날짜: {_today}]

당신은 YouTube 콘텐츠 전략가입니다.
아래 채널 설명을 바탕으로, 지금 만들면 조회수가 잘 나올 트렌디한 영상 주제를 추천해주세요.

[채널 설명]
{channel_desc[:2000]}

[영상 형식] {format_label}

[추천 규칙]
1. 최신 트렌드, 시사 이슈, 계절 이벤트를 반영한 주제
2. 채널의 방향성과 타겟 시청자에 맞는 주제
3. 검색량이 높고 경쟁이 적은 틈새 주제 포함
4. 각 주제마다 왜 지금 만들면 좋은지 이유 설명
5. 5~8개 추천

아래 JSON 형식으로만 출력하세요. 다른 텍스트는 절대 쓰지 마세요:

{{
  "topics": [
    {{
      "title": "영상 제목/주제 (구체적으로)",
      "reason": "왜 지금 이 주제가 좋은지 (1줄)"
    }}
  ]
}}

JSON만 출력하세요."""

        try:
            response = _gemini_generate_with_grounding(
                client, 'gemini-2.5-flash', suggest_prompt
            )
        except Exception as _ge:
            _log_error(f'[suggest_topics] grounding failed ({_ge}), fallback', '')
            response = _gemini_generate_with_retry(
                client, 'gemini-2.5-flash',
                contents=suggest_prompt
            )

        raw = response.text.strip() if response.text else ''

        json_text = raw
        if '```json' in json_text:
            json_text = json_text.split('```json')[1].split('```')[0].strip()
        elif '```' in json_text:
            json_text = json_text.split('```')[1].split('```')[0].strip()

        try:
            parsed = _json.loads(json_text)
            topics = parsed.get('topics', [])
        except _json.JSONDecodeError:
            topics = [{'title': raw[:200], 'reason': 'JSON 파싱 실패 — 원본 텍스트'}]

        return jsonify({'success': True, 'topics': topics})

    except Exception as e:
        _log_error(f'[/api/script_studio/suggest_topics] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/script_studio/youtube_metadata', methods=['POST'])
def api_script_studio_youtube_metadata():
    """대본 기반 YouTube 제목/태그/설명 자동 생성"""
    import json as _json
    try:
        data = request.json or {}
        script = data.get('script', '').strip()
        topic = data.get('topic', '').strip()
        fmt = data.get('format', 'short')

        if not script:
            return jsonify({'success': False, 'error': '대본이 없습니다.'}), 400

        from google import genai as _genai
        client = _require_gemini_client()

        format_label = '숏폼 (Shorts)' if fmt == 'short' else '롱폼'

        # [v7.3.6] 프롬프트 랜덤화 - 동일 프롬프트 반복 사용 시 생성 결과가 일정한 패턴(제목 전략/이모지/태그 개수/설명 톤)을 띠어
        # 채널 전체가 "AI 양산" 티가 나는 것을 완화. 매 호출마다 아래 풀에서 랜덤 선택해 프롬프트 조건을 달라지게 함.
        import random as _rd
        _title_strategies_pool = [
            "질문형 (호기심 유발)",
            "구체적 수치/통계 앞세우기",
            "반전·결론 일부 노출",
            "리스트·순위 구조 (N가지, TOP 등)",
            "권위/통념 부정 (사실은, 알고보면)",
            "대비/비교 구조 (A vs B, 전후)",
            "시간 강조 (드디어, 결국, 이제는)",
            "개인 경험/고백 톤",
            "경고·주의 톤",
            "스토리 도입부 후킹",
            "핵심 키워드 직설 조합",
            "감정·감탄 표현 활용",
            "역설·의외성 강조",
            "숨겨진 이유/배경 공개",
        ]
        _desc_open_pool = [
            "대본 핵심 결론을 압축 요약",
            "질문형 문장으로 시작해 시청자 참여 유도",
            "충격적 팩트를 첫 줄에 배치",
            "대본 핵심 문장을 인용구처럼 제시",
            "스토리 도입부(사건의 시작)로 시작",
            "통계·수치 한 줄로 강렬하게 시작",
        ]
        _cta_pool = [
            "구독·알림 설정 요청",
            "다음 영상 예고로 자연스럽게 연결",
            "댓글로 의견 공유 유도",
            "좋아요·공유 요청",
            "관련 영상 시청 유도",
            "CTA 없이 담백하게 마무리",
        ]

        _chosen_strategies = _rd.sample(_title_strategies_pool, 5)
        _emoji_count = _rd.choice([0, 0, 1, 1, 1, 2])  # 0개 확률도 의도적으로 포함
        _emoji_rule = "이모지는 사용하지 말 것" if _emoji_count == 0 else f"이모지 {_emoji_count}개 적절히 사용"
        _title_max_len = _rd.choice([32, 36, 38, 40, 42, 45])
        _tag_min = _rd.randint(12, 17)
        _tag_max = _tag_min + _rd.randint(3, 7)
        _english_tag_rule = _rd.choice([
            "한국어 태그만 사용 (영어 키워드 포함 금지)",
            "한국어 위주, 영어 키워드 1~2개 포함",
            "한국어 위주, 영어 키워드 2~3개 포함",
            "한국어 위주, 영어 키워드 3~4개 포함",
        ])
        _desc_open = _rd.choice(_desc_open_pool)
        _body_min = _rd.randint(2, 4)
        _body_max = _body_min + _rd.randint(1, 3)
        _ts_min = _rd.randint(3, 4)
        _ts_max = _ts_min + _rd.randint(1, 3)
        _ht_min = _rd.randint(3, 5)
        _ht_max = _ht_min + _rd.randint(2, 4)
        _cta = _rd.choice(_cta_pool)
        _ts_include = _rd.random() < 0.7  # 30% 확률로 타임스탬프 생략 (숏폼은 더 자주 생략 가능)
        if fmt == 'short':
            _ts_include = _rd.random() < 0.3  # 숏폼은 타임스탬프 거의 불필요

        _title_strategy_block = "\n".join(f"  - 제목{i+1}: {s}" for i, s in enumerate(_chosen_strategies))
        _ts_rule = (f"{_ts_min}~{_ts_max}개의 타임스탬프 포함 (0:00 형식, 대본 흐름 기반)"
                    if _ts_include else "타임스탬프 생략")

        meta_prompt = f"""당신은 YouTube SEO 전문가입니다.
아래 **완성된 대본 전문**을 꼼꼼히 읽고, 대본의 실제 내용·소재·주장·수치를 기반으로 YouTube 업로드 메타데이터를 생성하세요.
주제명이 아닌, 대본 본문에 등장하는 구체적 내용(팩트, 스토리, 핵심 주장)을 제목·태그·설명에 반영해야 합니다.

[주제] {topic}
[영상 형식] {format_label}

[★ 대본 전문 — 이 내용이 메타데이터의 핵심 소스입니다]
{script[:8000]}

아래 JSON 형식으로만 출력하세요. 다른 텍스트는 절대 쓰지 마세요:

{{
  "titles": [
    "제목1", "제목2", "제목3", "제목4", "제목5"
  ],
  "tags": ["태그1", "태그2", "..."],
  "description": "영상 설명란 전체 텍스트"
}}

[제목 규칙]
1. 한국어, {_title_max_len}자 이내
2. 대본에 실제로 나오는 팩트·수치·사례·반전을 제목에 녹여야 함 (주제만 반복하는 뻔한 제목 금지)
3. 핵심 키워드를 앞쪽에 배치
4. {_emoji_rule}
5. 5개 제목은 각각 아래 전략을 하나씩 사용 (같은 전략 반복 금지):
{_title_strategy_block}

[태그 규칙]
1. 대본에 등장하는 구체적 키워드(인물, 장소, 사건, 수치, 개념) 위주로 {_tag_min}~{_tag_max}개
2. 대분류(넓은 키워드) + 중분류 + 대본 속 세부 키워드 혼합
3. {_english_tag_rule}

[영상 설명란 규칙]
1. 도입 2줄: {_desc_open}
2. 본문: 대본에서 다루는 소재·논점 상세 설명 ({_body_min}~{_body_max}줄)
3. {_ts_rule}
4. 해시태그: 대본 내용 기반 {_ht_min}~{_ht_max}개
5. 마무리: {_cta}

JSON만 출력하세요."""

        response = _gemini_generate_with_retry(
            client, 'gemini-2.5-flash',
            contents=meta_prompt
        )
        raw = response.text.strip() if response.text else ''

        # JSON 파싱 (```json ... ``` 블록 처리)
        json_text = raw
        if '```json' in json_text:
            json_text = json_text.split('```json')[1].split('```')[0].strip()
        elif '```' in json_text:
            json_text = json_text.split('```')[1].split('```')[0].strip()

        try:
            parsed = _json.loads(json_text)
        except _json.JSONDecodeError:
            # JSON 파싱 실패 시 원본 텍스트 반환
            return jsonify({
                'success': True,
                'titles': [f'[파싱 실패] {topic}'],
                'tags': [],
                'description': raw
            })

        return jsonify({
            'success': True,
            'titles': parsed.get('titles', []),
            'tags': parsed.get('tags', []),
            'description': parsed.get('description', '')
        })

    except Exception as e:
        _log_error(f'[/api/script_studio/youtube_metadata] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/script_studio/save_metadata_local', methods=['POST'])
def api_save_metadata_local():
    """메타데이터를 텍스트 파일로 저장하고 해당 폴더 열기 (로컬앱 전용)
    # [v3.2.0] 저장 경로를 ~/Downloads/TubeUp_Downloads → APP_DIR/static/outputs/ScriptStudio 로 변경
    # 영상 완성물(static/outputs/{task_id}/)과 같은 레벨에 위치하도록 통일
    """
    data = request.get_json() or {}
    filename = data.get('filename', 'youtube_metadata.txt')
    text = data.get('text', '')

    if not text:
        return jsonify({'success': False, 'error': '저장할 내용이 없습니다.'})

    # 영상 완성물 폴더(static/outputs/{task_id}/)와 같은 레벨:
    # static/outputs/ScriptStudio/
    save_dir = os.path.join(DATA_DIR, 'static', 'outputs', 'ScriptStudio')
    os.makedirs(save_dir, exist_ok=True)

    filepath = os.path.join(save_dir, filename)
    try:
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(text)
        # [mac] os.startfile 은 Windows 전용 → _open_folder_native 헬퍼로 통일
        _open_folder_native(save_dir)
        return jsonify({'success': True, 'path': filepath})
    except Exception as e:
        _log_error(f'[/api/script_studio/save_metadata_local] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


# ── 이미지 재생성 (직접 구현) ───────────────────────────────────────────────
@app.route('/api/translate_prompt', methods=['POST'])
def api_translate_prompt():
    """[v7.2.9] 스토리보드 이미지 프롬프트 양방향 번역.
    POST { "text": "...", "to": "ko" | "en" }
      → { "success": true, "translated": "..." }

    to='ko': 영어 프롬프트를 자연스러운 한국어로 번역 (사용자 이해/편집용).
    to='en': 한국어로 편집된 프롬프트를 이미지 생성용 영어 프롬프트로 재번역.

    Gemini Flash 사용 (thinking_budget=0, 지연 최소화).
    """
    try:
        data = request.get_json() or {}
        text = (data.get('text') or '').strip()
        to = (data.get('to') or 'ko').lower()
        if not text:
            return jsonify({'success': False, 'error': 'text 가 비어있습니다.'}), 400
        if to not in ('ko', 'en'):
            return jsonify({'success': False, 'error': 'to 는 ko 또는 en 이어야 합니다.'}), 400

        api_key = GEMINI_API_KEY
        if not api_key:
            return jsonify({'success': False, 'error': 'Gemini API 키가 설정되지 않았습니다.'}), 400

        from google import genai as _genai
        from google.genai import types as _gtypes
        client = _genai.Client(api_key=api_key)

        if to == 'ko':
            instruction = (
                'You are translating an English image-generation prompt to natural Korean '
                'so that a Korean user can read and edit it easily. '
                'Return ONLY the Korean translation, no explanation, no quotes, no markdown. '
                'Keep the visual/cinematic feel — do not summarize or drop details. '
                'If a term is already a well-known Korean word, use it directly.\n\n'
                + text
            )
        else:
            instruction = (
                'You are translating a Korean image-generation prompt back to natural English '
                'so it can be sent to an image generation model (Imagen/Whisk). '
                'Return ONLY the English translation, no explanation, no quotes, no markdown. '
                'Preserve cinematic/visual details (camera angle, lighting, composition, mood). '
                'If the Korean already contains English words or proper nouns, keep them as-is.\n\n'
                + text
            )

        try:
            resp = _gemini_generate_with_retry(
                client, 'gemini-2.5-flash',
                contents=instruction,
                config=_gtypes.GenerateContentConfig(
                    max_output_tokens=800,
                    temperature=0.3,
                    thinking_config=_gtypes.ThinkingConfig(thinking_budget=0),
                )
            )
            translated = (resp.text or '').strip()
            # 따옴표/마크다운 제거 (모델이 가끔 붙임)
            translated = translated.strip('"\'`')
            if translated.startswith('```'):
                translated = translated.split('\n', 1)[1] if '\n' in translated else translated[3:]
                if translated.endswith('```'):
                    translated = translated[:-3]
                translated = translated.strip()
            if not translated:
                return jsonify({'success': False, 'error': '번역 결과가 비어있습니다.'}), 500
            return jsonify({'success': True, 'translated': translated})
        except Exception as _te:
            _log_error(f'[translate_prompt] Gemini 호출 실패: {_te}', traceback.format_exc())
            return jsonify({'success': False, 'error': f'번역 실패: {_te}'}), 500
    except Exception as e:
        _log_error(f'[/api/translate_prompt] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/check_whisk_prompt', methods=['POST'])
def api_check_whisk_prompt():
    """[DEPRECATED] Whisk 서비스 종료 — 미사용. [v7.2.9] 스토리보드 씬 프롬프트에 Whisk 금지어가 있는지 확인.
    POST { "prompt": "..." } → { "found": ["Trump","gun"], "sanitized": "...", "count": 2 }
    """
    try:
        data = request.get_json() or {}
        prompt = (data.get('prompt') or '').strip()
        if not prompt:
            return jsonify({'found': [], 'sanitized': '', 'count': 0})
        try:
            from video_maker import sanitize_whisk_prompt as _vm_san_chk
            sanitized, found = _vm_san_chk(prompt)
        except Exception as _e:
            _log_error(f'[check_whisk_prompt] sanitize import 실패: {_e}', '')
            return jsonify({'found': [], 'sanitized': prompt, 'count': 0})
        return jsonify({
            'found': found,
            'sanitized': sanitized,
            'count': len(found),
            'changed': sanitized != prompt,
        })
    except Exception as e:
        _log_error(f'[/api/check_whisk_prompt] {e}', traceback.format_exc())
        return jsonify({'found': [], 'sanitized': '', 'count': 0, 'error': str(e)}), 500


@app.route('/api/regenerate_scene_image', methods=['POST'])
def api_regenerate_scene_image_local():
    """씬 이미지 재생성 - app.py 로직 직접 구현 (프록시 없이 안정적)"""
    global WHISK_SESSION_COOKIE
    try:
        data = request.get_json()
        if not data:
            _log_error('[regen_image] 요청 데이터 없음 (JSON 파싱 실패)', '')
            return jsonify({'success': False, 'error': '데이터가 없습니다.'}), 400

        task_id       = data.get('task_id', '')
        scene_index   = data.get('scene_index', 0)
        prompt        = data.get('prompt', '')
        style         = data.get('style', None)
        ratio         = data.get('ratio', None)
        character_ref = data.get('character_ref', None)
        ref_scene_index = data.get('ref_scene_index', -1)
        additional_prompt = data.get('additional_prompt', '')
        # [Flow v1.0] Flow 전용 — 모델 + 확장 발급 reCAPTCHA 토큰 (provider='flow' 일 때만 사용)
        flow_model      = (data.get('flow_model') or 'banana-pro').strip().lower()
        recaptcha_token = (data.get('recaptcha_token') or '').strip()

        _log_error(f'[regen_image] 요청 수신: task={task_id[:16]}... scene_index={scene_index} prompt_len={len(prompt)} provider 감지 전', '')

        if not task_id or not prompt:
            _log_error(f'[regen_image] 조기 반환: task_id={bool(task_id)} prompt_len={len(prompt)}', '')
            return jsonify({'success': False, 'error': 'task_id와 prompt가 필요합니다.'}), 400

        task_dir = os.path.join(DATA_DIR, 'static', 'outputs', task_id)
        os.makedirs(task_dir, exist_ok=True)

        api_key = GEMINI_API_KEY

        from PIL import Image
        import io as _io
        import base64
        import glob

        # metadata.json에서 ratio/style/image_provider 자동 감지
        metadata_path = os.path.join(task_dir, 'metadata.json')
        image_provider = 'gemini'  # default
        _meta_char_keywords = ''
        _meta_style_mode = 'preset'
        _meta_char_style_kw = ''
        # [v7.4.7] metadata.json 미존재시 NameError 방지 — 기본 빈 문자열로 초기화
        _meta_style_keywords = ''
        if os.path.exists(metadata_path):
            try:
                with open(metadata_path, 'r', encoding='utf-8') as f:
                    meta = json.load(f)
                if not ratio and meta.get('ratio'):
                    ratio = meta['ratio']
                if not style and meta.get('style'):
                    style = meta['style']
                if not additional_prompt and meta.get('additional_prompt'):
                    additional_prompt = meta['additional_prompt']
                image_provider = meta.get('image_provider', 'gemini')
                # [v7.5.2] 옛날 task metadata 에 dict 가 박혀있어도 안전 (Whisk 경로도 동일 사고 방지)
                _meta_style_keywords = _coerce_kw_str(meta.get('style_keywords', ''))
                _meta_char_keywords = _coerce_kw_str(meta.get('character_keywords', ''))
                _meta_style_mode = _coerce_kw_str(meta.get('style_mode', 'preset')) or 'preset'
                _meta_char_style_kw = _coerce_kw_str(meta.get('char_style_keywords', ''))
            except Exception:
                pass

        # 기존 이미지에서 ratio 추론 (fallback)
        if not ratio:
            existing_images = sorted(glob.glob(os.path.join(task_dir, 'scene_*.png')))
            ratio_votes = {'16:9': 0, '9:16': 0, '1:1': 0}
            for img_path in existing_images:
                if os.path.basename(img_path) == f'scene_{scene_index}.png':
                    continue
                try:
                    with Image.open(img_path) as ei:
                        w, h = ei.size
                        if w > h: ratio_votes['16:9'] += 1
                        elif h > w: ratio_votes['9:16'] += 1
                        else: ratio_votes['1:1'] += 1
                except Exception:
                    continue
            if any(v > 0 for v in ratio_votes.values()):
                ratio = max(ratio_votes, key=ratio_votes.get)
            else:
                ratio = '9:16'

        if not style:
            style = 'lowpoly'

        if ratio == '16:9':
            target_w, target_h = 1920, 1080
            ratio_desc = 'wide landscape 16:9 aspect ratio (1920x1080)'
        elif ratio == '1:1':
            target_w, target_h = 1080, 1080
            ratio_desc = 'square 1:1 aspect ratio (1080x1080)'
        else:
            target_w, target_h = 1080, 1920
            ratio_desc = 'vertical portrait 9:16 aspect ratio (1080x1920)'

        # [v7.4.7] 위자드에서 저장된 화풍 키워드(style_keywords)를 우선 사용
        # 이전: STYLE_PROMPTS.get(style, style) 만 사용 → 위자드에서 사용자가 직접 입력한 커스텀 화풍은
        # metadata 의 style_keywords 에만 들어가고 style 은 None → 'lowpoly' 로 fallback → 화풍 미적용 버그
        # Whisk 분기(line ~5840)는 별도 처리해서 멀쩡했지만 Flow/Gemini/Grok 분기가 이 full_prompt 를
        # 그대로 사용했기 때문에 영향 받음.
        if _meta_style_keywords:
            style_suffix = _meta_style_keywords
        elif _meta_style_mode == 'custom' and _meta_char_style_kw:
            style_suffix = _meta_char_style_kw
        else:
            style_suffix = _get_video_maker().STYLE_PROMPTS.get(style, style)
        full_prompt = (
            prompt +
            f' Generate this image in {ratio_desc}. Art style: {style_suffix}.'
            ' IMPORTANT: Do not include any text, letters, numbers, or writing'
            ' of any language in the image. The image must be purely visual with no text overlays.'
        )
        
        if additional_prompt:
            full_prompt += f' Additional Request: {additional_prompt}'

        # [v7.2.9] 레퍼런스 가이드: 'visual atmosphere/lighting mood' → 'art TECHNIQUE'
        # 이전: "MAINTAIN lighting mood, visual atmosphere" → 모든 재생성 이미지가 동일 조명/분위기
        # 변경: 렌더링 기법만 유지하고 조명/배경은 씬 프롬프트에 맡김
        _ref_style_guide = (
            'The above images are style reference images from the same video project. '
            'MAINTAIN the same art TECHNIQUE: rendering method, linework, shading, and color palette. '
            'DO NOT copy the same background, lighting condition, weather, time of day, or composition. '
            'The new scene should have its OWN lighting and background appropriate to its description. '
            'Generate a COMPLETELY NEW scene based on the description below. '
            'No text, letters, or numbers in the image.'
        )
        
        # [v2.7.3] 강화된 캐릭터 레퍼런스 가이드
        _ref_character_guide = (
            'The above image is ONLY a character reference for appearance consistency. '
            'CRITICAL RULES for generating the new image:\n'
            '1. The main character of the story is the character in this reference image.\n'
            '2. Do not use the character image exactly as is; draw the image flexibly and dynamically to fit the current situation of the story.\n'
            '3. However, strict character consistency must be maintained (face, hair, clothing style).\n'
            '4. CRITICAL: Do not add any extra people or characters regardless of the story. Only the main character should exist.\n'
            'Generate a COMPLETELY NEW and DIFFERENT image based on the scene description below matching these rules.'
        )

        char_keywords = ''
        character_ref_token = data.get('character_ref_token', None)
        # [v7.3.9] 이 씬이 주인공 등장 씬인지 판정 ([CHAR] 토큰 유무 기준)
        # 배경/타인/개념 씬에는 캐릭터 키워드·레퍼런스 이미지 주입 안 함
        _has_char_in_scene = '[CHAR]' in prompt

        if character_ref_token:
            if character_ref_token.startswith('savedasset_'):
                # [v5.3.9] 라이브러리(클라우드/로컬)에 영구 저장된 에셋 처리
                s_assets = _load_assets()
                asset = next((a for a in s_assets if a.get('id') == character_ref_token), None)
                if asset:
                    # saved_assets.json의 url은 보통 /static/... 또는 http...
                    # 로컬 파일 경로로 변환하여 읽음
                    c_url = asset.get('url', '')
                    if c_url.startswith('/static/') and _has_char_in_scene:
                        # [v7.3.9] 레퍼런스 이미지도 [CHAR] 씬에만 로드
                        c_path = os.path.join(DATA_DIR, c_url.lstrip('/'))
                        if os.path.exists(c_path):
                            with open(c_path, 'rb') as cf:
                                b64 = base64.b64encode(cf.read()).decode('utf-8')
                                character_ref = f"data:image/png;base64,{b64}"
                    # AI 분석 텍스트 주입 — [CHAR] 씬일 때만
                    if asset.get('analyzed_text') and _has_char_in_scene:
                        char_keywords = asset['analyzed_text']
                        full_prompt = full_prompt.replace('[CHAR]', char_keywords)
                        full_prompt = f"Main Character Appearance: {char_keywords}. Action/Scene: {full_prompt}"
                        _log_error(f"[regenerate_image] saved asset character keywords 주입 완료 (has_char=True)", "")
                    elif asset.get('analyzed_text'):
                        # [CHAR] 없음 → 키워드 저장은 해두되 프롬프트에 주입은 하지 않음
                        char_keywords = asset['analyzed_text']
                        _log_error(f"[regenerate_image] saved asset: [CHAR] 없음 → 키워드 주입 생략", "")
            elif character_ref_token in _ref_image_store:
                # [기존 로직] 일회성 업로드 이미지 처리
                stored = _ref_image_store[character_ref_token]
                stored_data = stored['data'] if isinstance(stored, dict) else stored
                if _has_char_in_scene:
                    # [v7.3.9] 레퍼런스 이미지도 [CHAR] 씬에만 로드
                    character_ref = stored_data
                if isinstance(stored, dict) and stored.get('text'):
                    if _has_char_in_scene:
                        char_keywords = stored['text']
                        full_prompt = full_prompt.replace('[CHAR]', char_keywords)
                        full_prompt = f"Main Character Appearance: {char_keywords}. Action/Scene: {full_prompt}"
                        _log_error(f"[regenerate_image] temp asset character keywords 주입 완료 (has_char=True)", "")
                    else:
                        char_keywords = stored['text']  # 보존 — Grok/Whisk 분기에서 참조용
                        _log_error(f"[regenerate_image] temp asset: [CHAR] 없음 → 키워드 주입 생략", "")

        # [v7.3.9] 안전망: 토큰 미설정·메타 fallback 케이스에서도 [CHAR] 리터럴이 이미지 생성 API로 흘러가지 않도록 정리
        # 예: character_ref_token 없이 프롬프트에만 [CHAR] 포함된 경우 → metadata.json 의 character_keywords 로 치환
        if '[CHAR]' in full_prompt:
            _fallback_kw = char_keywords or _meta_char_keywords or 'the main character'
            full_prompt = full_prompt.replace('[CHAR]', _fallback_kw)
            _log_error(f"[regenerate_image] 잔여 [CHAR] → '{_fallback_kw[:40]}' 치환", "")

        # ── [Step D v4.6.0] Grok 분기: provider='grok' → 확장 큐에 enqueue 후 대기 ──
        if image_provider == 'grok':
            _log(f"[regen_image grok] enqueue: task={task_id[:12]} scene={int(scene_index)+1} prompt_len={len(full_prompt)} has_char={_has_char_in_scene}")
            task_key = f"{task_id}|{int(scene_index)+1}"
            # [v7.3.9] 레퍼런스 이미지 첨부는 [CHAR] 씬에만 (배경 씬엔 주인공 합성 방지)
            _grok_ref_b64 = (character_ref if _has_char_in_scene and isinstance(character_ref, str)
                             and character_ref.startswith('data:image') else None)
            # 기존 동일 키 제거 후 추가
            with _grok_ext_image_lock:
                grok_ext_image_queue_store[:] = [
                    t for t in grok_ext_image_queue_store if t.get('key') != task_key
                ]
                grok_ext_image_queue_store.append({
                    'key': task_key,
                    'task_id': task_id,
                    'scene_number': str(int(scene_index) + 1),
                    'prompt': full_prompt,
                    'ratio': ratio or '9:16',
                    'image_ref_base64': _grok_ref_b64,
                    'status': 'pending',
                    'enqueued_at': time.time(),
                })
            # 완료 대기 (최대 3분) — 확장이 큐 처리해서 /task_done 찍을 때까지 폴링
            # [v1.6.1] 서버 폴링 간격 축소 2s → 0.5s (빠른 응답)
            deadline = time.time() + 180
            result_url = None
            result_err = None
            while time.time() < deadline:
                time.sleep(0.5)
                with _grok_ext_image_lock:
                    for t in grok_ext_image_queue_store:
                        if t.get('key') == task_key:
                            if t.get('status') == 'done':
                                result_url = t.get('image_url')
                            elif t.get('status') == 'error':
                                result_err = t.get('error') or 'Grok 확장 실패'
                            break
                if result_url or result_err:
                    break
            if result_url:
                # 이미 /api/grok_ext_image_upload 가 metadata.json image_url 업데이트 했음
                # [v7.4.6] 프론트엔드 regenImage() 가 d.url 만 보므로 호환을 위해 url 도 같이 반환
                # (이전엔 image_url 만 반환 → 프론트가 d.url 찾음 → undefined → "알 수 없는 오류" 토스트)
                return jsonify({'success': True, 'url': result_url, 'image_url': result_url, 'provider': 'grok'})
            return jsonify({
                'success': False,
                'error': result_err or 'Grok 이미지 생성 타임아웃 (3분)',
                'provider': 'grok',
            }), 500

        # ── [Flow v1.0] Flow 분기 — 씬 이미지 재생성 (단일 프롬프트, 단일 이미지) ─
        if image_provider == 'flow':
            if not WHISK_SESSION_COOKIE:
                return jsonify({'success': False, 'whisk_expired': True,
                                'error': 'Google 로그인 필요 (Whisk 인증 사용).', 'provider': 'flow'}), 400
            if not FLOW_PROJECT_ID:
                return jsonify({'success': False, 'error': 'Flow 프로젝트 ID 미설정. 설정에서 등록해주세요.', 'provider': 'flow'}), 400

            # [Flow v1.1] flow_model 우선순위: body → metadata.json → 'banana-pro'
            if not flow_model or flow_model == 'banana2':
                try:
                    if os.path.isfile(metadata_path):
                        with open(metadata_path, 'r', encoding='utf-8') as _mf:
                            _meta_for_model = json.load(_mf)
                        if _meta_for_model.get('flow_model'):
                            flow_model = _meta_for_model['flow_model']
                except Exception:
                    pass
            if not flow_model:
                flow_model = 'banana-pro'

            # [Flow v1.1] body 에 recaptcha_token 없으면 폴링 헬퍼로 자동 발급 (확장 → 서비스워커)
            if not recaptcha_token:
                try:
                    recaptcha_token = _flow_request_recaptcha_token(action='IMAGE_GENERATION', timeout_sec=60)
                except Exception as _re:
                    return jsonify({'success': False, 'error': f'reCAPTCHA 발급 실패: {_re}', 'provider': 'flow'}), 500

            import time as _flow_re_t, random as _flow_re_rnd, uuid as _flow_re_u, base64 as _flow_re_b64
            import requests as _flow_re_req

            _log(f'[regen_image flow] 시작: scene={int(scene_index)+1} model={flow_model} prompt_len={len(full_prompt)}')

            token = _flow_get_bearer()
            if not token:
                return jsonify({'success': False, 'whisk_expired': True,
                                'error': 'Flow Bearer 발급 실패. 재로그인 필요.', 'provider': 'flow'}), 400

            # 캐릭터 레퍼런스 업로드 (있을 때만, [CHAR] 씬에 한해)
            image_inputs = []
            if _has_char_in_scene and isinstance(character_ref, str) and character_ref.startswith('data:image'):
                try:
                    # data:image/jpeg;base64,XXXX → XXXX 만 추출
                    b64_part = character_ref.split(',', 1)[1] if ',' in character_ref else character_ref
                    media_id = _flow_upload_image(token, FLOW_PROJECT_ID, b64_part)
                    if media_id:
                        image_inputs.append({'name': media_id})
                except Exception as _e_ref:
                    _log_error(f'[regen_image flow] 레퍼런스 업로드 실패 (계속 진행): {_e_ref}', '')

            # 비율 매핑 (씬 비율 → Flow aspect)
            aspect_id = _FLOW_ASPECT.get(ratio or '9:16', _FLOW_ASPECT['9:16'])

            session_id = ';' + str(int(_flow_re_t.time() * 1000))
            client_ctx = {
                'recaptchaContext': {'token': recaptcha_token, 'applicationType': 'RECAPTCHA_APPLICATION_TYPE_WEB'},
                'projectId': FLOW_PROJECT_ID, 'tool': 'PINHOLE', 'sessionId': session_id,
            }
            payload = {
                'clientContext': client_ctx,
                'mediaGenerationContext': {'batchId': str(_flow_re_u.uuid4())},
                'useNewMedia': True,
                'requests': [{
                    'clientContext':    client_ctx,
                    'imageModelName':   _FLOW_MODELS.get(flow_model, _FLOW_MODELS['banana-pro']),
                    'imageAspectRatio': aspect_id,
                    'structuredPrompt': {'parts': [{'text': full_prompt}]},
                    'seed':             _flow_re_rnd.randint(0, 2147483647),
                    'imageInputs':      image_inputs,
                }],
            }
            try:
                # [v7.6.0] 헤더 패딩 누락 보강 — v7.5.9 에서 _call_flow / api_flow_generate_images 두 곳은
                #          Chrome 흉내 헤더로 봇탐지 우회했지만 이 단일 씬 재생성 분기만 누락 → 403 Sorry HTML 지속.
                #          batch 가능한 다른 두 경로와 동일한 헤더 세트로 통일.
                _r = _flow_re_req.post(
                    f'{_FLOW_ENDPOINT_BASE}/projects/{FLOW_PROJECT_ID}/flowMedia:batchGenerateImages',
                    headers={
                        'Authorization':       f'Bearer {token}',
                        'Content-Type':        'application/json',
                        'Origin':              'https://labs.google',
                        'Referer':             'https://labs.google/fx/tools/flow',
                        'User-Agent':          'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36',
                        'Accept':              '*/*',
                        'Accept-Language':     'ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7',
                        'Sec-Ch-Ua':           '"Chromium";v="130", "Google Chrome";v="130", "Not?A_Brand";v="99"',
                        'Sec-Ch-Ua-Mobile':    '?0',
                        'Sec-Ch-Ua-Platform':  '"Windows"',
                        'Sec-Fetch-Dest':      'empty',
                        'Sec-Fetch-Mode':      'cors',
                        'Sec-Fetch-Site':      'same-origin',
                    },
                    json=payload, timeout=180)
                if not _r.ok:
                    return jsonify({'success': False, 'error': f'Flow API {_r.status_code}: {_r.text[:300]}', 'provider': 'flow'}), 500
                result = _r.json()
            except Exception as _e_api:
                return jsonify({'success': False, 'error': f'Flow 호출 실패: {_e_api}', 'provider': 'flow'}), 500

            # 첫 이미지 추출
            img_bytes = None
            for item in result.get('media', []):
                g = (item.get('image') or {}).get('generatedImage') or {}
                if g.get('fifeUrl'):
                    try:
                        ir = _flow_re_req.get(g['fifeUrl'], timeout=30)
                        if ir.ok:
                            img_bytes = ir.content
                            break
                    except Exception:
                        continue
                elif g.get('encodedImage') or g.get('imageBytes'):
                    img_bytes = _flow_re_b64.b64decode(g.get('encodedImage') or g.get('imageBytes'))
                    break
            if not img_bytes:
                return jsonify({'success': False, 'error': 'Flow 응답에 이미지 데이터 없음', 'provider': 'flow'}), 500

            # 저장: scene_{N}.png 덮어쓰기 (기존 Whisk/Gemini 와 동일 위치)
            scene_num = int(scene_index) + 1
            out_path = os.path.join(task_dir, f'scene_{scene_num}.png')
            try:
                with open(out_path, 'wb') as _wf:
                    _wf.write(img_bytes)
                # metadata.json 의 image_url 갱신
                try:
                    if os.path.exists(metadata_path):
                        with open(metadata_path, 'r', encoding='utf-8') as f:
                            _meta = json.load(f)
                        for _s in _meta.get('scenes', []):
                            if int(_s.get('scene_index', -1)) == int(scene_index):
                                _s['image_url'] = f'/static/outputs/{task_id}/scene_{scene_num}.png?v={int(_flow_re_t.time())}'
                                break
                        with open(metadata_path, 'w', encoding='utf-8') as f:
                            json.dump(_meta, f, ensure_ascii=False, indent=2)
                except Exception as _e_meta:
                    _log_error(f'[regen_image flow] metadata 갱신 실패: {_e_meta}', '')
            except Exception as _e_save:
                return jsonify({'success': False, 'error': f'이미지 저장 실패: {_e_save}', 'provider': 'flow'}), 500

            # [v7.4.6] 프론트엔드 regenImage() 가 d.url 만 보므로 호환을 위해 url 도 같이 반환
            # (이전엔 image_url 만 반환 → 프론트가 d.url 찾음 → undefined → "알 수 없는 오류" 토스트)
            _flow_img_url = f'/static/outputs/{task_id}/scene_{scene_num}.png?v={int(_flow_re_t.time())}'
            return jsonify({
                'success': True,
                'url': _flow_img_url,
                'image_url': _flow_img_url,
                'provider': 'flow',
                'flow_model': flow_model,
            })

        # ── Whisk 분기: 자동영상생성 때 Whisk를 선택했으면 재생성도 Whisk로 ──────────
        if image_provider == 'whisk':
            import requests as _wreq
            import time as _wtime

            _log_error(f'[regen_image] Whisk 분기 진입: scene_index={scene_index}, scene_num={int(scene_index)+1}', '')

            # [v7.2.10] 위자드와 동일한 Whisk 인증: Bearer 발급 실패 시 rookiepy 자동 재추출
            whisk_cookie = WHISK_SESSION_COOKIE
            if not whisk_cookie:
                _log_error('[regen_image] Whisk 쿠키 없음 → 조기 반환', '')
                return jsonify({'success': False, 'whisk_expired': True, 'error': 'Whisk 인증이 필요합니다. 설정에서 Google 로그인을 해주세요.'}), 400

            def _regen_fetch_bearer(cookie_str):
                try:
                    _br = _wreq.get('https://labs.google/fx/api/auth/session',
                        headers={'cookie': cookie_str, 'user-agent': 'Mozilla/5.0', 'referer': 'https://labs.google/'}, timeout=10)
                    _brd = _br.json()
                    return (_brd.get('access_token') or _brd.get('accessToken')
                            or _brd.get('bearer') or _brd.get('token'))
                except Exception:
                    return None

            whisk_bearer = _regen_fetch_bearer(whisk_cookie)

            if not whisk_bearer:
                _log_error('[regen_image] Bearer 발급 실패, rookiepy 재추출 시도...', '')
                try:
                    import rookiepy as _regen_rp
                    _new_cs = _regen_rp.chrome(domains=['labs.google'])
                    if _new_cs:
                        _new_cs_str = '; '.join(
                            f"{c['name']}={c['value']}" for c in _new_cs if c.get('name') and c.get('value'))
                        if _new_cs_str:
                            WHISK_SESSION_COOKIE = _new_cs_str
                            try:
                                with open(CONFIG_PATH, 'r', encoding='utf-8') as _f:
                                    _cfg = json.load(_f)
                                _cfg['whisk_session_cookie'] = _new_cs_str
                                with open(CONFIG_PATH, 'w', encoding='utf-8') as _f:
                                    json.dump(_cfg, _f, ensure_ascii=False, indent=2)
                            except Exception:
                                pass
                            whisk_cookie = _new_cs_str
                            whisk_bearer = _regen_fetch_bearer(_new_cs_str)
                except Exception as _regen_rke:
                    _log_error(f'[regen_image] rookiepy 실패: {_regen_rke}', '')

            if not whisk_bearer:
                _log_error('[regen_image] Whisk Bearer 최종 실패', '')
                return jsonify({'success': False, 'whisk_expired': True,
                                'error': 'Whisk 인증이 만료되었습니다. 재로그인 후 다시 시도해주세요.'}), 400

            # aspect ratio
            if ratio == '16:9':
                _w_tw, _w_th = 1920, 1080
                _w_aspect = 'IMAGE_ASPECT_RATIO_LANDSCAPE'
            elif ratio == '1:1':
                _w_tw, _w_th = 1080, 1080
                _w_aspect = 'IMAGE_ASPECT_RATIO_SQUARE'
            else:
                _w_tw, _w_th = 1080, 1920
                _w_aspect = 'IMAGE_ASPECT_RATIO_PORTRAIT'

            # style suffix (video_maker._generate_images_whisk와 동일 로직)
            _vm_inst = _get_video_maker()
            if _meta_style_keywords:
                _w_style_suffix = _meta_style_keywords
            elif _meta_style_mode == 'custom' and _meta_char_style_kw:
                _w_style_suffix = _meta_char_style_kw
            else:
                _w_style_suffix = _vm_inst.STYLE_PROMPTS.get(style, style) if style else None

            # prompt 조합
            _w_char_kw = char_keywords or _meta_char_keywords
            if _w_char_kw:
                _w_prompt = f"Main Character: {_w_char_kw}. Scene: {prompt}"
            else:
                _w_prompt = prompt
            if _w_style_suffix:
                _w_prompt += f". Art style: {_w_style_suffix}"
            if additional_prompt:
                _w_prompt += f". {additional_prompt}"
            _w_prompt += f". Generate in {ratio} aspect ratio."

            _w_gen_headers = {
                'authorization': f'Bearer {whisk_bearer}',
                'content-type': 'application/json',
                'origin': 'https://labs.google',
                'referer': 'https://labs.google/',
                'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
                'x-browser-channel': 'stable',
                'x-browser-year': '2026',
            }
            _w_labs_headers = {
                'cookie': whisk_cookie,
                'content-type': 'application/json',
                'origin': 'https://labs.google',
                'referer': 'https://labs.google/fx/tools/whisk',
                'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
            }

            # 캐릭터 레퍼런스 업로드
            _w_subject_id = None
            if character_ref:
                try:
                    _cb64 = character_ref.split(',')[1] if ',' in character_ref else character_ref
                    with Image.open(_io.BytesIO(base64.b64decode(_cb64))) as _cimg:
                        if _cimg.mode != 'RGB':
                            _cimg = _cimg.convert('RGB')
                        _cimg.thumbnail((1024, 1024), Image.LANCZOS)
                        _cbuf = _io.BytesIO()
                        _cimg.save(_cbuf, format='JPEG', quality=85)
                        _w_char_b64 = base64.b64encode(_cbuf.getvalue()).decode('utf-8')
                    _w_up = _wreq.post('https://labs.google/fx/api/trpc/backbone.uploadImage',
                        headers=_w_labs_headers,
                        json={'json': {'uploadMediaInput': {
                            'mediaCategory': 'MEDIA_CATEGORY_SUBJECT',
                            'rawBytes': _w_char_b64,
                            'caption': _w_char_kw or 'character reference'
                        }}}, timeout=30)
                    if _w_up.status_code == 200:
                        _w_subject_id = _w_up.json()['result']['data']['json']['result']['uploadMediaGenerationId']
                except Exception as _ue:
                    _log_error(f'[regen_whisk] 캐릭터 업로드 실패: {_ue}', '')

            _w_recipe_inputs = []
            if _w_subject_id:
                _w_recipe_inputs.append({
                    'caption': _w_char_kw or 'character reference',
                    'mediaInput': {'mediaCategory': 'MEDIA_CATEGORY_SUBJECT', 'mediaGenerationId': _w_subject_id}
                })

            # [v7.2.9][FIX-1] scene_index 는 프런트에서 0-based 로 옴 → 초기 생성은 1-based (scene_1.png~).
            # 이전: scene_index 를 그대로 파일명에 사용 → scene_0.png 생성되어 편집기 로드 시 idx=-1 오류
            # 1-based 로 올바른 파일명 사용 (덮어쓰기만, 다른 파일 건드리지 않음).
            _w_scene_num = int(scene_index) + 1
            _w_img_path = os.path.join(task_dir, f'scene_{_w_scene_num}.png')

            _w_delays = [5, 10, 15, 20]
            _w_400_filter_done = False  # [v7.2.9][FIX-2] 400 필터 치환 1회 제한 플래그
            for _w_attempt in range(5):
                try:
                    _use_recipe = bool(_w_recipe_inputs) and _w_attempt <= 2
                    if _use_recipe:
                        _w_payload = {
                            'clientContext': {'workflowId': str(task_id), 'tool': 'BACKBONE'}, 'seed': 0,
                            # [v7.2.10] GEM_PIX → IMAGEN_3_5: GEM_PIX는 9:16 비율 미지원(좌우 크롭 발생), Whisk 웹 UI와 동일 모델로 변경
                            'imageModelSettings': {'imageModel': 'IMAGEN_3_5', 'aspectRatio': _w_aspect},
                            'userInstruction': _w_prompt, 'recipeMediaInputs': _w_recipe_inputs
                        }
                        _w_resp = _wreq.post('https://aisandbox-pa.googleapis.com/v1/whisk:runImageRecipe',
                            headers=_w_gen_headers, json=_w_payload, timeout=60)
                    else:
                        _w_payload = {
                            'clientContext': {'workflowId': str(task_id)}, 'seed': 0,
                            # [v7.2.10] GEM_PIX → IMAGEN_3_5: 동일 사유 (비율 정확도 개선)
                            'imageModelSettings': {'imageModel': 'IMAGEN_3_5', 'aspectRatio': _w_aspect},
                            'prompt': _w_prompt, 'mediaCategory': 'MEDIA_CATEGORY_BOARD'
                        }
                        _w_resp = _wreq.post('https://aisandbox-pa.googleapis.com/v1/whisk:generateImage',
                            headers=_w_gen_headers, json=_w_payload, timeout=60)

                    # [v7.2.9][FIX-2] 400 콘텐츠 필터 → 인라인 필터 단어 치환 후 1회 재시도.
                    # Whisk/Imagen3가 실존 인물명·폭력 용어에 400 반환 → 안전 대체어로 치환하여 재시도.
                    # _w_prompt 를 직접 re.sub 로 수정 → style_suffix 자동 유지.
                    if _w_resp.status_code == 400:
                        _log_error(f'[regen_whisk] 씬{_w_scene_num} 400 응답: {_w_resp.text[:300]}', '')
                        if not _w_400_filter_done:
                            _w_400_filter_done = True
                            import re as _re
                            _FILTER_SUBS = [
                                (r'\bWhite House\b', 'large formal building'),
                                (r'\bPentagon\b', 'large formal building'),
                                (r'\bKremlin\b', 'large formal building'),
                                (r'\bCapitol\b', 'large formal building'),
                                (r'\bDonald Trump\b', 'an elderly businessman'),
                                (r'\bTrump\b', 'an elderly businessman'),
                                (r'\bBiden\b', 'an elderly politician'),
                                (r'\bXi Jinping\b', 'a senior official'),
                                (r'\bKim Jong.un\b', 'a stern-looking official'),
                                (r'\bPutin\b', 'a stern-looking official'),
                                (r'\bZelensky\b', 'a formally dressed official'),
                                (r'\bfinancial documents?\b', 'business papers'),
                                (r'\bpolitical (?:figure|leader)\b', 'prominent executive'),
                                (r'\bworld leader\b', 'prominent executive'),
                                (r'\bgovernment official\b', 'senior executive'),
                                (r'\bfight(?:ing|s)?\b', 'encounter'),
                                (r'\bbattle(?:s|field)?\b', 'scene'),
                                (r'\battack(?:s|ing|ed)?\b', 'approach'),
                                (r'\bwar(?:fare)?\b', 'conflict'),
                                (r'\bblood(?:y|shed)?\b', 'intense'),
                                (r'\bkill(?:s|ing|ed|er)?\b', 'overcome'),
                                (r'\bdeath\b', 'moment'),
                                (r'\bdead\b', 'still'),
                                (r'\bweapon(?:s|ry)?\b', 'object'),
                                (r'\bgun(?:s|fire|shot)?\b', 'device'),
                                (r'\bsword(?:s|fight)?\b', 'blade'),
                                (r'\bknife\b|\bknives\b', 'tool'),
                                (r'\bstab(?:s|bing|bed)?\b', 'strike'),
                                (r'\bshoot(?:s|ing|er)?\b', 'action'),
                                (r'\bexplosion(?:s)?\b', 'burst of light'),
                                (r'\bbomb(?:s|ing)?\b', 'impact'),
                                (r'\bviolen(?:t|ce)\b', 'intense'),
                                (r'\bmurder(?:s|ed|ous)?\b', 'dramatic'),
                            ]
                            _san = _w_prompt
                            for _pat, _rep in _FILTER_SUBS:
                                _san = _re.sub(_pat, _rep, _san, flags=_re.IGNORECASE)
                            _san = _re.sub(r'\s+', ' ', _san).strip()
                            _log_error(f'[regen_whisk] 씬{_w_scene_num} 필터 치환 후 재시도\n  원본: {_w_prompt[:120]}\n  치환: {_san[:120]}', '')
                            _w_prompt = _san
                            continue
                        # 이미 치환했는데도 400 → 아래 raise 로 재시도 루프 진입 (동일 프롬프트로)
                        raise Exception(f"HTTP 400 콘텐츠 필터 - {_w_resp.text[:200]}")

                    if _w_resp.status_code == 401:
                        try:
                            _rbr = _wreq.get('https://labs.google/fx/api/auth/session',
                                headers={'cookie': whisk_cookie, 'user-agent': 'Mozilla/5.0', 'referer': 'https://labs.google/'}, timeout=10)
                            _rbd = _rbr.json()
                            _nb = (_rbd.get('access_token') or _rbd.get('accessToken') or _rbd.get('bearer') or _rbd.get('token') or '')
                            if _nb:
                                whisk_bearer = _nb
                                _w_gen_headers['authorization'] = f'Bearer {whisk_bearer}'
                        except Exception:
                            pass
                        raise Exception("HTTP 401 - Bearer 갱신 후 재시도")

                    _w_resp.raise_for_status()
                    _w_imgs = _w_resp.json().get('imagePanels', [{}])[0].get('generatedImages', [])
                    if not _w_imgs:
                        raise Exception("응답에 이미지 데이터가 없습니다.")

                    _w_img = Image.open(_io.BytesIO(base64.b64decode(_w_imgs[0]['encodedImage'])))
                    # [v7.2.9] resize+crop to target size (인라인 구현 — _resize_and_crop 은 VideoMaker 인스턴스 메서드라 직접 호출 불가)
                    # 이전: _vm_inst._resize_and_crop 호출 → _vm_inst 가 None이거나 다른 파라미터로 초기화된 경우 실패
                    _wr = _w_img.width / _w_img.height
                    _tr = _w_tw / _w_th
                    if _wr > _tr:
                        _nh = _w_th; _nw = int(_nh * _wr)
                    else:
                        _nw = _w_tw; _nh = int(_nw / _wr)
                    _w_img = _w_img.resize((_nw, _nh), Image.LANCZOS)
                    _lf = (_nw - _w_tw) // 2; _tp = (_nh - _w_th) // 2
                    _w_img = _w_img.crop((_lf, _tp, _lf + _w_tw, _tp + _w_th))
                    _w_img.save(_w_img_path)

                    import time as _tc2
                    _w_url = f'/static/outputs/{task_id}/scene_{_w_scene_num}.png?t={int(_tc2.time())}'
                    try:
                        if os.path.exists(metadata_path):
                            with open(metadata_path, 'r', encoding='utf-8') as _wmf:
                                _wmeta = json.load(_wmf)
                            # [v7.2.9] metadata 의 index 는 0-based — 이전: scene_index-1 비교 → off-by-one으로 잘못된 씬 업데이트
                            for _wsc in _wmeta.get('scenes', []):
                                if _wsc.get('index', -1) == scene_index:
                                    _wsc['image_url'] = f'/static/outputs/{task_id}/scene_{_w_scene_num}.png'
                                    break
                            with open(metadata_path, 'w', encoding='utf-8') as _wmf:
                                json.dump(_wmeta, _wmf, ensure_ascii=False, indent=2)
                    except Exception:
                        pass
                    return jsonify({'success': True, 'url': _w_url})

                except Exception as _we:
                    _log_error(f'[regen_whisk] 씬{_w_scene_num} attempt={_w_attempt} 실패: {_we}', '')
                    if _w_attempt < 4:
                        _wtime.sleep(_w_delays[_w_attempt] if _w_attempt < len(_w_delays) else 20)
                        continue
                    _log_error(f'[regen_whisk] 씬{_w_scene_num} 모든 재시도 실패', traceback.format_exc())
                    return jsonify({'success': False, 'error': f'Whisk 이미지 생성 실패: {_we}'}), 500

        # ── Gemini 분기 (기존) ──────────────────────────────────────────────────
        _log_error(f'[regen_image] Gemini 분기 진입: scene_index={scene_index}, scene_num={int(scene_index)+1}', '')
        if not api_key:
            _log_error('[regen_image] Gemini API 키 없음 → 조기 반환', '')
            return jsonify({'success': False, 'error': 'Gemini API 키가 설정되지 않았습니다.'}), 400
        from google import genai
        from google.genai import types
        client = genai.Client(api_key=api_key)

        contents = [full_prompt]
        ref_attached = False

        # Reference: explicit base64 (character ref takes priority)
        if character_ref:
            try:
                b64_data = character_ref.split(',')[1] if ',' in character_ref else character_ref
                ref_image = Image.open(_io.BytesIO(base64.b64decode(b64_data)))
                # [v2.8.1] 캐릭터 규칙을 별도 content 항목이 아닌 prompt 텍스트에 합침
                # Gemini 이미지 생성 모델은 마지막 텍스트를 실제 생성 지시로 처리하므로
                # 별도 content 항목으로 두면 규칙이 무시됨
                _char_rules = (
                    '[CHARACTER REFERENCE RULES - MUST FOLLOW]\n'
                    '1. The main character of the story is the character in this reference image.\n'
                    '2. Do NOT copy the reference image as-is; draw the character flexibly to fit the story situation.\n'
                    '3. MAINTAIN strict character consistency: same face, hair, and clothing style as the reference.\n'
                    '4. CRITICAL: Do NOT add any extra people or characters. Only the single main character should exist.\n'
                    '[SCENE TO GENERATE]\n'
                )
                contents = [ref_image, _char_rules + full_prompt]
                ref_attached = True
            except Exception as e:
                _log_error(f'[regenerate_image] character_ref 첨부 실패: {e}', '')

        # Reference: 명시적 ref_scene_index가 있으면 해당 씬 우선 사용
        if not ref_attached and ref_scene_index >= 0:
            ref_path = os.path.join(task_dir, f'scene_{ref_scene_index}.png')
            if os.path.exists(ref_path):
                try:
                    contents = [Image.open(ref_path), _ref_style_guide, full_prompt]
                    ref_attached = True
                except Exception:
                    pass

        # [v7.2.9][FIX-1] scene_index 는 프런트에서 0-based 로 옴 → 초기 생성은 1-based (scene_1.png~).
        # Whisk 분기와 동일한 off-by-one 수정 적용. cleanup 코드는 넣지 않음 (덮어쓰기만).
        _g_scene_num = int(scene_index) + 1

        # Reference: 다른 씬 이미지들 최대 3장 (스타일 일관성 강화)
        if not ref_attached:
            all_imgs = sorted(glob.glob(os.path.join(task_dir, 'scene_*.png')))
            ref_images = []
            for img_path in all_imgs:
                # 자기 자신은 레퍼런스에서 제외 (1-based 파일명 기준)
                if os.path.basename(img_path) == f'scene_{_g_scene_num}.png':
                    continue
                try:
                    ref_images.append(Image.open(img_path))
                    if len(ref_images) >= 3:  # 최대 3장
                        break
                except Exception:
                    continue
            if ref_images:
                contents = ref_images + [_ref_style_guide, full_prompt]
                ref_attached = True
                _log_error(f'[regenerate_image] 참조 이미지 {len(ref_images)}장 첨부', '')


        image_filepath = os.path.join(task_dir, f'scene_{_g_scene_num}.png')
        # [v7.x.x] 이미지 모델 2단계 fallback: 2.5-flash-image 3회 실패 → 3.1-flash-image-preview
        _IMG_MODELS = ['gemini-2.5-flash-image', 'gemini-3.1-flash-image-preview']
        last_error = None
        for _img_model in _IMG_MODELS:
            _model_failed = False
            for attempt in range(3):
                try:
                    if attempt > 0:
                        import time as _t; _t.sleep(15 * (2 ** attempt))
                    response = client.models.generate_content(
                        model=_img_model,
                        contents=contents,
                        config=types.GenerateContentConfig(response_modalities=['IMAGE'])
                    )
                    for part in response.parts:
                        if part.inline_data:
                            image = Image.open(_io.BytesIO(part.inline_data.data))
                            # resize+crop to target size
                            img_ratio = image.width / image.height
                            tgt_ratio = target_w / target_h
                            if img_ratio > tgt_ratio:
                                new_h = target_h
                                new_w = int(new_h * img_ratio)
                            else:
                                new_w = target_w
                                new_h = int(new_w / img_ratio)
                            image = image.resize((new_w, new_h), Image.LANCZOS)
                            left = (new_w - target_w) // 2
                            top = (new_h - target_h) // 2
                            image = image.crop((left, top, left + target_w, top + target_h))
                            image.save(image_filepath)
                            import time as _tc
                            url = f'/static/outputs/{task_id}/scene_{_g_scene_num}.png?t={int(_tc.time())}'
                            # ★ metadata.json의 image_url도 업데이트 (재로드 시 유지)
                            try:
                                if os.path.exists(metadata_path):
                                    with open(metadata_path, 'r', encoding='utf-8') as mf:
                                        meta_data = json.load(mf)
                                    scenes_meta = meta_data.get('scenes', [])
                                    # metadata 의 index 는 0-based — scene_index 와 동일 스케일
                                    for s_meta in scenes_meta:
                                        if s_meta.get('index', -1) == scene_index:
                                            s_meta['image_url'] = f'/static/outputs/{task_id}/scene_{_g_scene_num}.png'
                                            break
                                    with open(metadata_path, 'w', encoding='utf-8') as mf:
                                        json.dump(meta_data, mf, ensure_ascii=False, indent=2)
                                    _log(f'[regen_image] metadata.json image_url 업데이트: scene_{_g_scene_num} (model={_img_model})')
                            except Exception as meta_err:
                                _log(f'[regen_image] metadata.json 업데이트 실패(무시): {meta_err}')
                            return jsonify({'success': True, 'url': url})
                    raise Exception('응답에 이미지 데이터가 없습니다.')
                except Exception as e:
                    last_error = str(e)
                    low = last_error.lower()
                    if any(k in low for k in ['503', '429', 'unavailable', 'capacity', 'quota']) and attempt < 2:
                        continue
                    _model_failed = True
                    break
            if not _model_failed:
                break  # 성공했으면 외부 루프도 종료
            # 503/429 계열 에러일 때만 다음 모델로 fallback
            if last_error:
                low = last_error.lower()
                if any(k in low for k in ['503', '429', 'unavailable', 'capacity', 'quota']):
                    print(f"[Image Fallback] {_img_model} 실패 → 다음 모델 시도: {last_error[:100]}")
                    continue
            break  # 503/429가 아닌 에러면 fallback 불필요

        return jsonify({'success': False, 'error': f'이미지 생성 실패: {last_error}'}), 500

    except Exception as e:
        _log_error(f'[/api/regenerate_scene_image] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


# ── 영상 재생성 (직접 구현) ───────────────────────────────────────────────
@app.route('/api/regenerate_scene_video', methods=['POST'])
def api_regenerate_scene_video_local():
    """씬 영상 재생성 - Grok 크롬 확장 큐에 추가 (직접 구현)"""
    global grok_ext_stop_flag
    try:
        data = request.get_json()
        if not data:
            return jsonify({'success': False, 'error': '데이터가 없습니다.'}), 400

        task_id     = data.get('task_id', '')
        scene_index = data.get('scene_index', 0)
        prompt      = data.get('prompt', '')

        if not task_id:
            return jsonify({'success': False, 'error': 'task_id가 필요합니다.'}), 400

        task_dir = os.path.join(DATA_DIR, 'static', 'outputs', task_id)
        if not os.path.exists(task_dir):
            return jsonify({'success': False, 'error': 'Task 폴더를 찾을 수 없습니다.'}), 404

        scene_number = scene_index + 1

        # ★ 이미지 경로: 프론트에서 넘긴 image_url 기준으로만 찾음 (fallback 없음)
        image_url_param = (data.get('image_url') or '').strip()
        if not image_url_param:
            return jsonify({'success': False, 'error': f'씬 {scene_number}에 이미지가 없습니다. 먼저 이미지를 생성하거나 재생성해주세요.'}), 400

        # URL에서 파일명 추출 ('?t=...' 캐시버스터 제거)
        url_path = image_url_param.split('?')[0]
        filename = os.path.basename(url_path)
        image_path = os.path.join(task_dir, filename)

        if not os.path.exists(image_path):
            return jsonify({'success': False, 'error': f'이미지 파일을 찾을 수 없습니다 ({filename}). 이미지를 다시 재생성한 후 영상 재생성을 시도해주세요.'}), 404

        import base64 as _b64
        with open(image_path, 'rb') as f:
            img_b64 = _b64.b64encode(f.read()).decode('utf-8')
        ext = os.path.splitext(image_path)[1].lower()
        mime = 'image/png' if ext == '.png' else 'image/jpeg'
        image_data_url = f'data:{mime};base64,{img_b64}'

        # ★ 이미지 크기로 ratio 자동 감지 (숏폼/롱폼 비율 맞춤)
        try:
            from PIL import Image as _PIL_Image
            with _PIL_Image.open(image_path) as _img:
                _w, _h = _img.size
            if _w > _h:
                grok_ratio = '16:9'   # 롱폼 가로
            elif _h > _w:
                grok_ratio = '9:16'   # 숏폼 세로
            else:
                grok_ratio = '1:1'    # 정사각형
        except Exception as _re:
            grok_ratio = '9:16'       # fallback
            _log(f'[regenerate_video] ratio 감지 실패(fallback 9:16): {_re}')
        _log(f'[regenerate_video] 이미지 비율 감지: {grok_ratio} (image: {image_path})')

        motion_prompt = (prompt or 'Gentle scene animation') + ' Gentle cinematic camera movement, slow and smooth animation.'

        grok_ext_stop_flag = False

        # 같은 task_id + scene_number의 기존 항목 제거 (중복/오래된 항목이 남아 엉뚱한 씬에 영상 배치되는 버그 방지)
        grok_ext_queue_store[:] = [
            item for item in grok_ext_queue_store
            if not (item.get('task_id') == task_id and item.get('scene_number') == scene_number)
        ]

        scene_duration = float(data.get('scene_duration', 5))
        grok_duration = 10 if scene_duration >= 7 else 6
        _log(f'[regenerate_video] scene_duration={scene_duration:.1f}s → Grok duration={grok_duration}s')

        queue_item = {
            'task_id': task_id,
            'scene_number': scene_number,
            'image_url': image_data_url,
            'prompt': motion_prompt,
            'duration': grok_duration,
            'ratio': grok_ratio,
            'resolution': '480p',
            'status': 'pending'
        }
        grok_ext_queue_store.append(queue_item)
        _log(f'[regenerate_video] Scene {scene_number} enqueued for Chrome extension (task: {task_id}, ratio: {grok_ratio})')

        return jsonify({
            'success': True,
            'message': '크롬 확장프로그램 큐에 추가되었습니다.',
            'queued': True
        })

    except Exception as e:
        _log_error(f'[/api/regenerate_scene_video] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500



# ── TTS 재생성 (직접 구현, OpenAI + ElevenLabs 모두 지원) ────────────────
@app.route('/api/regenerate_scene_tts', methods=['POST'])
def api_regenerate_scene_tts_local():
    """씬 TTS 재생성 - OpenAI 또는 ElevenLabs, 원본과 동일한 설정으로 재생성"""
    try:
        data = request.get_json()
        if not data:
            return jsonify({'success': False, 'error': '데이터가 없습니다.'}), 400

        task_id      = data.get('task_id', '')
        scene_index  = int(data.get('scene_index', 0))
        narration    = (data.get('narration') or '').strip()
        voice        = data.get('voice', 'nova')
        tts_provider = data.get('tts_provider', 'openai')
        tts_speed    = float(data.get('tts_speed', 1.0))

        if not task_id:
            return jsonify({'success': False, 'error': 'task_id가 필요합니다.'}), 400
        if not narration:
            return jsonify({'success': False, 'error': '나레이션이 비어 있습니다.'}), 400

        task_dir = os.path.join(DATA_DIR, 'static', 'outputs', task_id)
        if not os.path.exists(task_dir):
            return jsonify({'success': False, 'error': 'Task 폴더를 찾을 수 없습니다.'}), 404

        scene_number   = scene_index + 1
        
        # 1. 고유한 파일명 생성 (브라우저 캐시 방지 및 이전작업 불러오기 지원)
        import time
        import glob
        timestamp = int(time.time())
        audio_filename = f'scene_{scene_number}.mp3'
        audio_path     = os.path.join(task_dir, audio_filename)

        # 1.5 기존 해당 씬의 오디오 파일 모두 삭제 (scene_{n}.mp3, scene_{n}_123.mp3 등)
        try:
            old_audio_pattern = os.path.join(task_dir, f'scene_{scene_number}*.mp3')
            for f in glob.glob(old_audio_pattern):
                if os.path.isfile(f) and not f.endswith('.tmp.mp3'):
                    os.remove(f)
                    _log(f'[regen_tts] 기존 오디오 삭제: {f}')
        except Exception as del_err:
            _log(f'[regen_tts] 기존 오디오 삭제 실패(무시): {del_err}')

        tts_speed = max(0.25, min(4.0, tts_speed))

        # ElevenLabs 판별: tts_provider 또는 voice ID 접두사 'el_'
        use_elevenlabs = (tts_provider == 'elevenlabs') or (voice and voice.startswith('el_'))

        if use_elevenlabs:
            # ── ElevenLabs TTS ──────────────────────────────────────────
            el_api_key = ELEVENLABS_API_KEY or os.getenv('ELEVENLABS_API_KEY', '')
            if not el_api_key:
                return jsonify({'success': False, 'error': 'ElevenLabs API 키가 설정되지 않았습니다.'}), 400

            voice_id = voice.replace('el_', '') if voice and voice.startswith('el_') else voice
            import requests as _req
            url = f'https://api.elevenlabs.io/v1/text-to-speech/{voice_id}'
            headers = {
                'xi-api-key': el_api_key,
                'Content-Type': 'application/json',
                'Accept': 'audio/mpeg',
            }
            _el_model = data.get('elevenlabs_model', 'eleven_multilingual_v2')
            payload = {
                'text': narration,
                'model_id': _el_model,
                'voice_settings': {
                    'stability': 0.5,
                    'similarity_boost': 0.75,
                    'style': 0.0,
                    'use_speaker_boost': True,
                }
            }
            resp = _req.post(url, json=payload, headers=headers, timeout=120)
            if resp.status_code != 200:
                return jsonify({'success': False, 'error': f'ElevenLabs API 오류: HTTP {resp.status_code} - {resp.text[:200]}'}), 500
            with open(audio_path, 'wb') as f:
                f.write(resp.content)
            _log(f'[regen_tts] ElevenLabs 완료: voice_id={voice_id}, {len(resp.content)} bytes')

        else:
            # ── OpenAI TTS ──────────────────────────────────────────────
            api_key = os.getenv('OPENAI_API_KEY', '')
            if not api_key:
                return jsonify({'success': False, 'error': 'OpenAI API 키가 설정되지 않았습니다.'}), 400

            import openai as _openai_mod
            openai_voice_map = {
                'alloy': 'alloy', 'ash': 'ash', 'ballad': 'ballad', 'coral': 'coral',
                'echo': 'echo', 'fable': 'fable', 'nova': 'nova', 'onyx': 'onyx',
                'sage': 'sage', 'shimmer': 'shimmer', 'verse': 'verse',
                'edge-male-calm': 'onyx', 'edge-female-bright': 'nova',
                'male-calm': 'onyx', 'female-vlog': 'nova', 'female-news': 'shimmer',
            }
            voice_name = openai_voice_map.get(voice, 'nova')
            oai_client = _openai_mod.OpenAI(api_key=api_key)
            tts_response = oai_client.audio.speech.create(
                model='gpt-4o-mini-tts',
                voice=voice_name,
                input=narration,
                speed=tts_speed,
            )
            tts_response.stream_to_file(audio_path)
            _log(f'[regen_tts] OpenAI 완료: voice={voice_name}, speed={tts_speed}')

        # 1.5. 음량 정규화 (loudnorm -16 LUFS) 추가
        try:
            import subprocess
            import imageio_ffmpeg
            ffmpeg_lib_path = imageio_ffmpeg.get_ffmpeg_exe()
            try:
                import ffmpeg
                probe = ffmpeg.probe(audio_path)
                duration = float(probe['format']['duration'])
            except Exception:
                duration = 5.0
            loudnorm_ext = "loudnorm=I=-16:TP=-1.5:LRA=11:linear=true"
            if duration < 3.0:
                loudnorm_ext = f"apad=pad_dur=3,loudnorm=I=-16:TP=-1.5:LRA=11:linear=true,atrim=end={duration}"

            # [핵심] 원본을 건드리지 말고 별도 normalized 파일로 출력
            normalized_path = audio_path + ".normalized.mp3"
            result = subprocess.run([
                ffmpeg_lib_path, '-y', '-i', audio_path,
                '-af', loudnorm_ext, '-c:a', 'libmp3lame', '-q:a', '2', normalized_path
            ], stdout=subprocess.PIPE, stderr=subprocess.PIPE)

            if result.returncode == 0 and os.path.exists(normalized_path) and os.path.getsize(normalized_path) > 500:
                # 정규화 성공 → 원본을 정규화된 파일로 교체
                os.replace(normalized_path, audio_path)
                _log(f'[regen_tts] FFmpeg loudnorm 정규화 완료')
            else:
                # 정규화 실패 → 원본 그대로 사용 (파일 소실 없음)
                if os.path.exists(normalized_path):
                    os.remove(normalized_path)
                _log_error(f"[regen_tts] FFmpeg 정규화 실패 (원본 사용)", result.stderr.decode('utf-8', errors='replace')[:300])
        except Exception as norm_err:
            _log_error(f"[regen_tts] FFmpeg 정규화 예외 (원본 사용): {norm_err}", '')

        if not os.path.exists(audio_path) or os.path.getsize(audio_path) < 500:
            return jsonify({'success': False, 'error': 'TTS 파일 생성 실패 (파일 크기 이상)'}), 500

        audio_url = f'/static/outputs/{task_id}/{audio_filename}'
        frontend_audio_url = f'{audio_url}?t={timestamp}'
        _log(f'[regen_tts] scene={scene_number}, {os.path.getsize(audio_path)} bytes → {audio_url}')

        # 2. metadata.json narration + audio_url 업데이트
        try:
            import json as _json
            meta_path = os.path.join(task_dir, 'metadata.json')
            if os.path.exists(meta_path):
                with open(meta_path, 'r', encoding='utf-8') as mf:
                    meta = _json.load(mf)
                scenes_meta = meta.get('scenes', [])
                if scene_index < len(scenes_meta):
                    scenes_meta[scene_index]['narration'] = narration
                    scenes_meta[scene_index]['audio_url'] = audio_url
                    # ★ 씬별 TTS provider/voice 저장 (재생성 시 올바른 provider 유지)
                    scenes_meta[scene_index]['tts_provider'] = tts_provider
                    scenes_meta[scene_index]['voice'] = voice
                    with open(meta_path, 'w', encoding='utf-8') as mf:
                        _json.dump(meta, mf, ensure_ascii=False, indent=2)
        except Exception as me:
            _log(f'[regen_tts] metadata 업데이트 실패(무시): {me}')

        return jsonify({'success': True, 'url': frontend_audio_url})

    except Exception as e:
        _log_error(f'[/api/regenerate_scene_tts] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


# ── 전체 TTS 한 청크 재생성 (VideoMaker 파이프라인 재사용 — OpenAI + ElevenLabs 모두 지원) ──
@app.route('/api/regenerate_all_tts', methods=['POST'])
def api_regenerate_all_tts():
    """전체 TTS를 자동영상생성과 동일한 방식으로 재생성.
    - 전체 나레이션을 한 청크로 TTS 생성 (OpenAI 또는 ElevenLabs)
    - _full_narration.mp3 덮어씀 (캡컷 내보내기 기준 파일)
    - 씬별 scene_N.mp3도 분할 업데이트
    - metadata.json audio_url도 갱신
    """
    try:
        import json as _json
        data = request.get_json()
        if not data:
            return jsonify({'success': False, 'error': '데이터가 없습니다.'}), 400

        task_id       = data.get('task_id', '')
        scenes_data   = data.get('scenes', [])   # [{index, narration}, ...]
        voice         = data.get('voice', 'nova')
        tts_provider  = data.get('tts_provider', 'openai')
        tts_speed     = float(data.get('tts_speed', 1.0))

        if not task_id:
            return jsonify({'success': False, 'error': 'task_id가 필요합니다.'}), 400
        if not scenes_data:
            return jsonify({'success': False, 'error': '씬 데이터가 없습니다.'}), 400

        task_dir = os.path.join(DATA_DIR, 'static', 'outputs', task_id)
        if not os.path.exists(task_dir):
            return jsonify({'success': False, 'error': 'Task 폴더를 찾을 수 없습니다.'}), 404

        # VideoMaker 형식으로 변환: {scene_number, narration}
        vm_scenes = []
        for item in scenes_data:
            idx = item.get('index', 0)
            narr = (item.get('narration') or '').strip()
            if narr:
                vm_scenes.append({
                    'scene_number': idx + 1,
                    'narration': narr,
                })

        if not vm_scenes:
            return jsonify({'success': False, 'error': '나레이션이 있는 씬이 없습니다.'}), 400

        # ElevenLabs API key 준비
        el_api_key = ELEVENLABS_API_KEY or os.getenv('ELEVENLABS_API_KEY', '')

        # VideoMaker 인스턴스 생성 (TTS 파이프라인만 사용)
        # __init__이 task_id, _aborted, status 등 필수 속성을 초기화하므로 정상 생성
        from video_maker import VideoMaker
        vm_params = {
            'tts_provider': tts_provider,
            'tts_speed': tts_speed,
            'elevenlabs_api_key': el_api_key,
        }
        vm_task_id = f'__regen_tts_{task_id}'
        vm = VideoMaker(vm_task_id, vm_params)


        _log(f'[regenerate_all_tts] {len(vm_scenes)}씬, provider={tts_provider}, voice={voice}')

        # 자동영상생성과 동일한 TTS 파이프라인 실행
        # → _full_narration.mp3, 씬별 scene_N.mp3, _full_narration_timing.json 자동 생성
        vm._synthesize_audio_scenes(vm_scenes, voice, task_dir)

        # metadata.json audio_url 갱신
        try:
            meta_path = os.path.join(task_dir, 'metadata.json')
            if os.path.exists(meta_path):
                with open(meta_path, 'r', encoding='utf-8') as mf:
                    meta = _json.load(mf)
                meta_scenes = meta.get('scenes', [])
                for item in scenes_data:
                    idx = item.get('index', 0)
                    scene_num = idx + 1
                    audio_url = f'/static/outputs/{task_id}/scene_{scene_num}.mp3'
                    if idx < len(meta_scenes):
                        meta_scenes[idx]['narration'] = (item.get('narration') or '').strip()
                        meta_scenes[idx]['audio_url'] = audio_url
                        meta_scenes[idx]['tts_provider'] = tts_provider
                        meta_scenes[idx]['voice'] = voice
                with open(meta_path, 'w', encoding='utf-8') as mf:
                    _json.dump(meta, mf, ensure_ascii=False, indent=2)
        except Exception as me:
            _log(f'[regenerate_all_tts] metadata 업데이트 실패(무시): {me}')

        full_narr_path = os.path.join(task_dir, '_full_narration.mp3')
        full_size = os.path.getsize(full_narr_path) if os.path.exists(full_narr_path) else 0

        # 씬별 audio_url 목록 반환 (프론트엔드 갱신용)
        audio_urls = {}
        for item in scenes_data:
            idx = item.get('index', 0)
            scene_num = idx + 1
            import time as _time
            ts = int(_time.time())
            audio_urls[idx] = f'/static/outputs/{task_id}/scene_{scene_num}.mp3?t={ts}'

        _log(f'[regenerate_all_tts] 완료: full_narration={full_size} bytes')
        return jsonify({
            'success': True,
            'message': f'TTS {len(vm_scenes)}개 씬 재생성 완료',
            'audio_urls': audio_urls,
            'full_narration_size': full_size,
        })

    except Exception as e:
        _log_error(f'[/api/regenerate_all_tts] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500



def _charpos_map_phrases(phrase_texts, full_narration, timed_words, offset=0.0, search_texts=None):
    """[DP] DP 기반 글로벌 phrase ↔ word 정렬.

    핵심:
      - substring + cursor cascade 폐기 (이 방식은 phrase 사이 cascade로 자막이 어긋남)
      - 모든 phrase ↔ word 매핑을 한 번에 글로벌 최적화 (Levenshtein 비용)
      - 단조성은 DP 정의로 자동 보장 (cascade 불가능)
      - 발화형 변환 후보 + 원본 정규화 후보 둘 다 시도

    실측 (사용자 대본 41 phrase + Polly Korean 발화형):
      - 기존 substring 방식: 일부 phrase 매칭 실패 (cascade)
      - DP 방식: 모든 phrase cost=0 매칭, 사용자 청취 검증 통과

    timed_words: {text, start, end}
    search_texts: 검색용 텍스트 후보 (있으면 추가 후보로 사용)
    """
    import re as _re_cp

    n = len(timed_words)
    if not n or not phrase_texts:
        return [{'text': p, 'start': round(offset, 3), 'end': round(offset + 0.3, 3)}
                for p in phrase_texts]

    # ── 한국어 숫자/영문 발화형 변환 ──
    _DIGIT = ['', '일', '이', '삼', '사', '오', '육', '칠', '팔', '구']
    _SMALL = ['', '십', '백', '천']
    _BIG   = ['', '만', '억', '조']

    def _read_under_10000(num):
        if num == 0:
            return ''
        s = ''
        digits = []
        while num > 0:
            digits.append(num % 10)
            num //= 10
        for i, d in enumerate(digits):
            if d == 0:
                continue
            if d == 1 and i > 0:
                s = _SMALL[i] + s
            else:
                s = _DIGIT[d] + _SMALL[i] + s
        return s

    def _num_to_hangul(num):
        if num == 0:
            return '영'
        parts = []
        bi = 0
        while num > 0 and bi < len(_BIG):
            chunk = num % 10000
            if chunk > 0:
                parts.append(_read_under_10000(chunk) + _BIG[bi])
            num //= 10000
            bi += 1
        return ''.join(reversed(parts))

    _WORD_DICT = {
        'AI': '에이아이', 'GPT': '지피티', 'CEO': '씨이오', 'CTO': '씨티오',
        'CFO': '씨에프오', 'API': '에이피아이', 'IT': '아이티', 'GDP': '지디피',
        'TV': '티브이', 'PC': '피씨', 'IQ': '아이큐', 'OK': '오케이',
        'CHATGPT': '챗지피티', 'OPENAI': '오픈에이아이',
    }
    _ALPHA = {'A': '에이', 'B': '비', 'C': '씨', 'D': '디', 'E': '이', 'F': '에프',
              'G': '지', 'H': '에이치', 'I': '아이', 'J': '제이', 'K': '케이',
              'L': '엘', 'M': '엠', 'N': '엔', 'O': '오', 'P': '피', 'Q': '큐',
              'R': '알', 'S': '에스', 'T': '티', 'U': '유', 'V': '브이', 'W': '더블유',
              'X': '엑스', 'Y': '와이', 'Z': '제트'}

    def _eng_to_hangul(s):
        u = s.upper()
        if u in _WORD_DICT:
            return _WORD_DICT[u]
        return ''.join(_ALPHA.get(c, c) for c in u)

    def _to_phonetic(text):
        t = text
        t = t.replace("'", '').replace('"', '')
        t = _re_cp.sub(r'\n+', ' ', t)
        t = t.replace('·', ' ')
        for k, v in _WORD_DICT.items():
            t = t.replace(k, v)
        t = _re_cp.sub(r'%', '퍼센트', t)
        t = _re_cp.sub(r'\+', '플러스', t)
        t = t.replace('$', '달러')
        t = _re_cp.sub(r'[A-Za-z]+', lambda m: _eng_to_hangul(m.group()), t)
        def _rn(m):
            try:
                return _num_to_hangul(int(m.group()))
            except Exception:
                return m.group()
        t = _re_cp.sub(r'\d+', _rn, t)
        t = _re_cp.sub(r'\s+', ' ', t).strip()
        return t

    def _cp_norm(t):
        # \w (unicode mode default) → 한국어/영어/일본어/중국어 + 숫자 모두 keep
        return _re_cp.sub(r'\W', '', t or '')

    def _edit_distance(s1, s2):
        if len(s1) < len(s2):
            s1, s2 = s2, s1
        if not s2:
            return len(s1)
        prev = list(range(len(s2) + 1))
        for i, c1 in enumerate(s1):
            cur = [i + 1]
            for j, c2 in enumerate(s2):
                ins = prev[j + 1] + 1
                delete = cur[j] + 1
                sub = prev[j] + (0 if c1 == c2 else 1)
                cur.append(min(ins, delete, sub))
            prev = cur
        return prev[-1]

    # ── phrase 후보 (원본 + 발화형 + search_texts) ──
    P = len(phrase_texts)
    p_candidates = []
    for i, ph in enumerate(phrase_texts):
        cands = []
        cands.append(_cp_norm(ph))
        cands.append(_cp_norm(_to_phonetic(ph)))
        if search_texts and i < len(search_texts) and search_texts[i]:
            cands.append(_cp_norm(search_texts[i]))
            cands.append(_cp_norm(_to_phonetic(search_texts[i])))
        # 빈 거 제외 + 중복 제거
        cands = list(dict.fromkeys(c for c in cands if c))
        if not cands:
            cands = ['']
        p_candidates.append(cands)

    # ── word 정규화 + prefix 합 (range sum 빠르게) ──
    w_norms = [_cp_norm(w.get('text', '')) for w in timed_words]
    w_prefix = ['']
    for wn in w_norms:
        w_prefix.append(w_prefix[-1] + wn)

    def _w_text(j, k):
        return w_prefix[k][len(w_prefix[j]):]

    def _cost(p_i, j, k):
        wt = _w_text(j, k)
        if not wt:
            return 1000
        # 빠른 거부: 길이 차이 너무 크면 substring/edit distance 시도 안 함
        min_p_len = min(len(c) for c in p_candidates[p_i])
        max_p_len = max(len(c) for c in p_candidates[p_i])
        if len(wt) < min_p_len // 2 or len(wt) > max_p_len * 3 + 5:
            return 1000
        # 1차: substring 시도 (cost 0이거나 작은 페널티)
        for c in p_candidates[p_i]:
            if c and c in wt:
                return abs(len(wt) - len(c))
            if c and wt in c:
                return abs(len(c) - len(wt)) + 1
        # 2차: edit distance
        return min(_edit_distance(c, wt) for c in p_candidates[p_i])

    # ── DP ──
    W = n
    INF = float('inf')
    MAX_K = 15  # phrase 하나가 최대 cover하는 word 수
    dp = [[INF] * (W + 1) for _ in range(P + 1)]
    parent = [[0] * (W + 1) for _ in range(P + 1)]
    dp[0][0] = 0

    for i in range(P):
        for j in range(W + 1):
            if dp[i][j] == INF:
                continue
            for k in range(j + 1, min(j + MAX_K + 1, W + 1)):
                c = _cost(i, j, k)
                new_cost = dp[i][j] + c
                if new_cost < dp[i + 1][k]:
                    dp[i + 1][k] = new_cost
                    parent[i + 1][k] = j

    # 최적 종료 위치 (보통 j=W)
    best_j = W
    best_cost = dp[P][W]
    for j in range(W, max(W - 5, 0), -1):
        if dp[P][j] < best_cost:
            best_cost = dp[P][j]
            best_j = j

    if best_cost == INF:
        # DP 실패 → 균등 분할 폴백
        total_dur = timed_words[-1]['end'] - timed_words[0]['start']
        return [{'text': p,
                 'start': round(offset + timed_words[0]['start'] + (i / P) * total_dur, 3),
                 'end': round(offset + timed_words[0]['start'] + ((i + 1) / P) * total_dur, 3)}
                for i, p in enumerate(phrase_texts)]

    # ── backtrack ──
    results = [None] * P
    cover_ranges = [None] * P  # (wi0, wi1) per phrase, char interpolate용
    i = P
    j = best_j
    while i > 0:
        prev_j = parent[i][j]
        wi0 = prev_j
        wi1 = max(prev_j, j - 1)
        s = timed_words[wi0]['start'] + offset
        e = timed_words[wi1]['end'] + offset
        if e <= s:
            e = s + 0.3
        results[i - 1] = {
            'text': phrase_texts[i - 1],
            'start': round(s, 3),
            'end': round(e, 3),
        }
        cover_ranges[i - 1] = (wi0, wi1)
        i -= 1
        j = prev_j

    # ── char-level 비례 보간 ──
    # phrase phonetic이 cover word 합에 substring으로 들어가는지 검증.
    # 안 들어가면 (= phrase가 다음 word에 침범) → 다음 word들 점진적으로 흡수,
    # substring 발견 시점에서 word 안의 char 비례로 phrase end 계산.
    # ElevenLabs 발화형 교정본 케이스에서 자막이 일찍 사라지는 문제 해결.
    for i in range(P):
        if cover_ranges[i] is None:
            continue
        wi0, wi1 = cover_ranges[i]
        # phrase phonetic 정규화 (가장 긴 후보 사용)
        p_phon = max(p_candidates[i], key=len) if p_candidates[i] else ''
        if not p_phon:
            continue
        # cover word 합 텍스트
        cover_text = ''.join(w_norms[k] for k in range(wi0, min(wi1 + 1, n)))
        if not cover_text:
            continue
        # phrase phonetic이 cover에 이미 substring으로 있으면 → 보간 안 함 (그대로)
        if p_phon in cover_text:
            continue
        # phrase가 cover를 벗어남 → 다음 word들 점진적으로 흡수
        extended = cover_text
        cur_j = wi1 + 1
        new_end = None
        while cur_j < n:
            wj_text = w_norms[cur_j]
            if not wj_text:
                cur_j += 1
                continue
            extended_new = extended + wj_text
            if p_phon in extended_new:
                # word cur_j 안에서 phrase phonetic이 끝나는 char 위치
                end_pos = extended_new.index(p_phon) + len(p_phon)
                in_word_chars = end_pos - len(extended)
                wj_len = len(wj_text)
                wj_start = timed_words[cur_j]['start']
                wj_end = timed_words[cur_j]['end']
                wj_dur = wj_end - wj_start
                if in_word_chars >= wj_len:
                    new_end = wj_end
                else:
                    ratio = max(in_word_chars, 1) / wj_len
                    new_end = wj_start + ratio * wj_dur
                break
            extended = extended_new
            cur_j += 1
        if new_end is not None:
            new_end_rounded = round(new_end + offset, 3)
            results[i]['end'] = new_end_rounded
            # 다음 phrase의 start가 새 end보다 작으면 같이 옮김 (후처리 덮어쓰기 방지)
            if i + 1 < len(results) and results[i + 1]['start'] < new_end_rounded:
                results[i + 1]['start'] = new_end_rounded

    # ── 후처리: 겹침 제거 + 최소 0.3s ──
    for i in range(len(results) - 1):
        if results[i]['end'] > results[i + 1]['start']:
            results[i]['end'] = max(round(results[i + 1]['start'] - 0.02, 3),
                                    round(results[i]['start'] + 0.02, 3))
    for i in range(len(results) - 1):
        if results[i]['end'] - results[i]['start'] < 0.3:
            cap = round(results[i + 1]['start'] - 0.02, 3)
            new_end = round(results[i]['start'] + 0.3, 3)
            results[i]['end'] = min(new_end, cap) if cap > results[i]['start'] else results[i]['end']
    if results and results[-1]['end'] - results[-1]['start'] < 0.3:
        results[-1]['end'] = round(results[-1]['start'] + 0.3, 3)

    try:
        _log(f'[dp_align] {len(results)}/{P} phrase 매핑 완료 (cost={best_cost})')
    except Exception:
        pass
    return results


@app.route('/api/local/smart_split_subtitles', methods=['POST'])
@app.route('/api/smart_split_subtitles', methods=['POST'])
def api_smart_split_subtitles_local():
    """씬별 subtitle_phrases(이미 분할된 구절) → _full_narration_timing.json(ElevenLabs/Polly) 타이밍 매핑.
    전역 순차 검색으로 씬 경계 오버랩 문제 해결."""
    import re as _re_norm
    data = request.get_json(silent=True) or {}
    task_id = data.get('task_id', '')
    scenes  = data.get('scenes', [])
    ratio   = data.get('ratio', '9:16')

    if not task_id:
        return jsonify({'success': False, 'error': 'task_id 필요'})

    # ─── Step 1: _full_narration_timing.json 로드 ──
    _full_timing_path = os.path.join(DATA_DIR, 'static', 'outputs', task_id, '_full_narration_timing.json')
    full_timing_words = None
    if os.path.isfile(_full_timing_path):
        try:
            with open(_full_timing_path, 'r', encoding='utf-8') as _ftf:
                _raw_ft = json.load(_ftf)
            full_timing_words = [
                {'text': e['text'].strip(),
                 'start': e['offset'] / 10_000_000,
                 'end': (e['offset'] + e['duration']) / 10_000_000}
                for e in _raw_ft if e.get('text', '').strip()
            ]
            _log(f"[SmartSplit] TTS 타이밍 로드: {len(full_timing_words)}개 단어")
        except Exception as _te:
            _log_error(f"[SmartSplit] _full_narration_timing.json 로드 실패: {_te}", '')

    if not full_timing_words:
        return jsonify({'success': False, 'error': 'TTS 타이밍 데이터가 없습니다. 먼저 음성을 생성해주세요.'})

    _log(f"[SmartSplit] 전체 TTS 단어: {len(full_timing_words)}개, 구간: {full_timing_words[0]['start']:.3f}s ~ {full_timing_words[-1]['end']:.3f}s")
    _log(f"[SmartSplit] 처리할 씬 수: {len(scenes)}개")

    # ─── Step 2: v7.1.1 편집기오픈 방식 — 전체 구절 × 전체 TTS 단어 전역 단일 호출 ──
    sorted_scenes = sorted(scenes, key=lambda s: (s.get('full_audio_start_sec') or 0, s.get('index', 0)))

    # 전체 구절을 씬 순서대로 수집 (씬 index 추적)
    all_phrase_texts_ss = []
    phrase_scene_map_ss = []  # 각 구절이 속한 씬 index
    for scene in sorted_scenes:
        idx = scene.get('index', 0)
        for p in scene.get('subtitle_phrases', []):
            t = (p.get('text') if isinstance(p, dict) else str(p)).strip()
            if t:
                all_phrase_texts_ss.append(t)
                phrase_scene_map_ss.append(idx)
        _log(f"[SmartSplit] 씬{idx}: subtitle_phrases {len(scene.get('subtitle_phrases', []))}개")

    _log(f"[SmartSplit] 전체 구절: {len(all_phrase_texts_ss)}개, TTS 단어: {len(full_timing_words)}개")

    results = []
    global_subtitle_phrases = []

    if all_phrase_texts_ss:
        _full_narration = ' '.join(all_phrase_texts_ss)
        _mapped_global_ss = _charpos_map_phrases(all_phrase_texts_ss, _full_narration, full_timing_words)
        
        mapped_global_ss = []
        for _mi, _m in enumerate(_mapped_global_ss):
            _m['_sc_idx'] = phrase_scene_map_ss[_mi]
            mapped_global_ss.append(_m)


        # 씬별로 절대 타임 그룹화
        scene_abs_map_ss = {s.get('index', 0): [] for s in sorted_scenes}
        for _m in mapped_global_ss:
            scene_abs_map_ss[_m['_sc_idx']].append(_m)

        # 씬별 결과 구성
        for scene in sorted_scenes:
            idx = scene.get('index', 0)
            t0_ss = float(scene.get('full_audio_start_sec') or 0)
            abs_phrases = scene_abs_map_ss.get(idx, [])

            if not abs_phrases:
                results.append({'index': idx, 'phrases': [], 'method': 'none'})
                continue

            # 씬 상대 타임스탬프 (editor: tl_start + phrase.start → 절대 표시 위치)
            phrases_ss = [
                {'text': _m['text'], 'effect': 'fadein',
                 'start': round(_m['start'] - t0_ss, 3),
                 'end':   round(_m['end']   - t0_ss, 3)}
                for _m in abs_phrases
            ]
            global_subtitle_phrases.extend(
                [{'text': _m['text'], 'start': _m['start'], 'end': _m['end']} for _m in abs_phrases]
            )
            results.append({'index': idx, 'phrases': phrases_ss, 'method': 'tts'})

            for _pi, _pm in enumerate(phrases_ss):
                _log(f"[SmartSplit]   씬{idx}[{_pi}] '{_pm['text']}' 상대={_pm['start']:.3f}s~{_pm['end']:.3f}s 절대={abs_phrases[_pi]['start']:.3f}s~{abs_phrases[_pi]['end']:.3f}s")
    else:
        for scene in sorted_scenes:
            results.append({'index': scene.get('index', 0), 'phrases': [], 'method': 'none'})

    _log(f"[SmartSplit] ✅ 완료: {len(global_subtitle_phrases)}개 구절, {len([r for r in results if r['phrases']])}개 씬 처리")
    return jsonify({'success': True, 'results': results, 'global_subtitle_phrases': global_subtitle_phrases})



@app.route('/api/resync_subtitle_timing', methods=['POST'])
def api_resync_subtitle_timing():
    """[v5.0] faster-whisper 절대 타이밍 기반 자막 싱크 재조정.
    
    ★ 자동생성/이전작업불러오기와 동일한 로직:
    - _full_narration_timing.json (절대 타이밍) 사용
    - 모든 구절을 char-ratio + snap으로 절대 타이밍 매핑
    - 씬 경계 무관
    """
    data        = request.get_json(silent=True) or {}
    task_id     = data.get('task_id', '')
    scenes_data = data.get('scenes', [])

    if not task_id:
        return jsonify({'success': False, 'error': 'task_id 필요'})

    task_dir = os.path.join(DATA_DIR, 'static', 'outputs', task_id)

    # ── 1) _full_narration_timing.json 로드 ──
    _full_path = os.path.join(task_dir, '_full_narration_timing.json')
    if not os.path.isfile(_full_path):
        return jsonify({'success': False, 'error': '_full_narration_timing.json 없음'})

    try:
        with open(_full_path, encoding='utf-8') as _ff:
            raw = json.load(_ff)
    except Exception as e:
        return jsonify({'success': False, 'error': f'타이밍 파일 로드 실패: {e}'})

    if not raw:
        return jsonify({'success': False, 'error': '타이밍 데이터가 비어있음'})

    # 단어 타이밍 파싱
    timed_words = []
    try:
        for e in raw:
            if not e.get('text', '').strip():
                continue
            w_start = e['offset'] / 10_000_000
            w_end = (e['offset'] + e['duration']) / 10_000_000
            timed_words.append({'text': e['text'].strip(), 'start': w_start, 'end': w_end})
    except Exception as e:
        return jsonify({'success': False, 'error': f'타이밍 파싱 실패 (포맷 불일치): {e}'})

    if not timed_words:
        return jsonify({'success': False, 'error': '단어 타이밍이 비어있음'})

    audio_start = timed_words[0]['start']
    audio_end   = timed_words[-1]['end']

    # [v6.0.10] 비디오 총 길이 로드 (자막 클램핑용)
    _video_total_dur = 0.0
    try:
        _meta_path = os.path.join(task_dir, 'metadata.json')
        if os.path.isfile(_meta_path):
            with open(_meta_path, encoding='utf-8') as _mf:
                _meta = json.load(_mf)
            _video_total_dur = sum(float(s.get('duration', 0)) for s in _meta.get('scenes', []))
    except Exception:
        _video_total_dur = 0.0


    global_subtitles = data.get('global_subtitles', [])

    # ── 2) 모든 구절을 순서대로 모으기 ──
    # [v6.4.2] _subtitle_phrases.json에서 직접 로드 → localStorage 손상 무관하게 원본 전체 사용
    all_phrase_texts = []
    phrase_scene_map = []  # (scene_index, phrase_index_in_scene) - 하위 호환용

    _sp_path = os.path.join(task_dir, '_subtitle_phrases.json')
    if os.path.isfile(_sp_path):
        try:
            with open(_sp_path, encoding='utf-8') as _spf:
                _sp_data = json.load(_spf)
            for _sp in _sp_data:
                _t = (_sp.get('text', '') if isinstance(_sp, dict) else str(_sp)).strip()
                if _t:
                    all_phrase_texts.append(_t)
            app.logger.info(f'[resync] _subtitle_phrases.json에서 {len(all_phrase_texts)}개 로드')
        except Exception as _spe:
            app.logger.warning(f'[resync] _subtitle_phrases.json 로드 실패: {_spe}')

    if not all_phrase_texts:
        # fallback: 프론트엔드 전송 데이터 사용
        if global_subtitles:
            for p in global_subtitles:
                if isinstance(p, dict) and p.get('text', '').strip():
                    all_phrase_texts.append(p['text'].strip())
                elif isinstance(p, str) and p.strip():
                    all_phrase_texts.append(p.strip())
        else:
            sorted_scenes = sorted(scenes_data, key=lambda s: s.get('index', 0))
            for sc in sorted_scenes:
                idx = sc.get('index', 0)
                phrases = sc.get('phrases', [])
                for pi, p in enumerate(phrases):
                    if isinstance(p, dict) and p.get('text', '').strip():
                        all_phrase_texts.append(p['text'].strip())
                        phrase_scene_map.append((idx, pi))

    if not all_phrase_texts:
        return jsonify({'success': True, 'global_subtitles': [], 'results': [{'index': sc.get('index', 0), 'phrases': sc.get('phrases', [])} for sc in sorted_scenes] if not global_subtitles else []})

    # ── 3) Whisper 텍스트 위치 기반 정렬 + 글로벌 매핑 [v6.4.2] ──
    # 근본 원인: 이전 resync 타이밍이 손상되면 abs_time 정렬도 틀려짐
    #   + 프론트엔드 씬 경계 필터링으로 잘못된 타이밍의 구절들이 누락
    # 해결: (1) 전체 globalSubPhrases를 global_subtitles로 수신 (필터링 없음)
    #       (2) 각 구절의 whisper_text 내 위치로 직접 정렬 → 이전 타이밍 무관
    import re as _re42
    import bisect as _bisect42

    def _n42(t): return _re42.sub(r'[^가-힣a-zA-Z0-9]', '', t)

    # whisper_text 빌드
    _wn42 = [_n42(w.get('text', '')) for w in timed_words]
    _wcs42 = []
    _c42 = 0
    for _wt42 in _wn42:
        _wcs42.append(_c42)
        _c42 += len(_wt42)
    _wtext42 = ''.join(_wn42)
    _wtotal42 = max(1, len(_wtext42))

    # tl_start 순 나레이션 구성 (fallback용)
    _has_tl = any(s.get('tl_start') is not None for s in scenes_data)
    _resync_sorted_sd = sorted(
        scenes_data,
        key=lambda s: float(s.get('tl_start', 0)) if _has_tl else s.get('index', 0)
    )
    _full_narration_resync = ' '.join(
        s.get('narration', '').strip() for s in _resync_sorted_sd
        if s.get('narration', '').strip()
    ) or ' '.join(all_phrase_texts)
    _narr_norm42 = _n42(_full_narration_resync)
    _ntotal42 = max(1, len(_narr_norm42))

    # 각 구절에 대해 whisper_text 위치 계산 (정렬 키)
    _phrase_pos42 = []
    _search_pos42 = 0
    for _pt42 in all_phrase_texts:
        _pn42 = _n42(_pt42)
        if not _pn42:
            _phrase_pos42.append(_search_pos42)
            continue
        _wp42 = _wtext42.find(_pn42, _search_pos42)
        if _wp42 >= 0:
            _phrase_pos42.append(_wp42)
            _search_pos42 = _wp42 + len(_pn42)
        else:
            # whisper_text에서 못 찾으면 전체에서 재시도
            _wp42b = _wtext42.find(_pn42)
            if _wp42b >= 0:
                _phrase_pos42.append(_wp42b)
            else:
                # narration char-ratio로 추정
                _np42 = _narr_norm42.find(_pn42)
                if _np42 < 0: _np42 = _search_pos42 * _ntotal42 // max(1, _wtotal42)
                _phrase_pos42.append(int(_np42 / _ntotal42 * _wtotal42))

    # whisper_text 위치 기준 정렬 → 오디오 순서
    _sorted_pairs42 = sorted(zip(_phrase_pos42, range(len(all_phrase_texts))), key=lambda x: x[0])
    all_phrase_texts = [all_phrase_texts[idx] for _, idx in _sorted_pairs42]
    phrase_scene_map = [phrase_scene_map[idx] if idx < len(phrase_scene_map) else (0, idx)
                        for _, idx in _sorted_pairs42]

    _mapped5 = _charpos_map_phrases(all_phrase_texts, _full_narration_resync, timed_words)
    mapped_phrases = [{'text': m['text'], 'start': m['start'], 'end': m['end']} for m in _mapped5]

    if mapped_phrases:
        mapped_phrases[-1]['end'] = round(audio_end, 3)

    # ── [DEBUG v6.3.0] 실제 매핑 결과 로그 ──
    try:
        import re as _re_dbg
        def _dn(t): return _re_dbg.sub(r'[^가-힣a-zA-Z0-9]', '', t)
        _wt_norms = [_dn(w.get('text','')) for w in timed_words]
        _wt_joined = ''.join(_wt_norms)
        _dbg_lines = [
            f'[resync-debug] task={task_id}',
            f'  timed_words: {len(timed_words)}개, audio={audio_start:.2f}~{audio_end:.2f}s',
            f'  whisper_text 앞50자: {_wt_joined[:50]}',
            f'  all_phrase_texts: {len(all_phrase_texts)}개',
            f'  mapped_phrases: {len(mapped_phrases)}개',
        ]
        _hit = _miss = _rev = _gap = _tiny = 0
        for _i, (_ph, _mp) in enumerate(zip(all_phrase_texts, mapped_phrases)):
            _pn = _dn(_ph)
            _found = _pn in _wt_joined
            if _found: _hit += 1
            else: _miss += 1
            _dur = _mp['end'] - _mp['start']
            _flag = ''
            if _dur < 0.1: _tiny += 1; _flag += ' [TINY]'
            if _i > 0:
                _prev = mapped_phrases[_i - 1]
                _g = _mp['start'] - _prev['end']
                if _g > 0.5: _gap += 1; _flag += f' [GAP+{_g:.2f}s]'
                if _mp['start'] < _prev['start']: _rev += 1; _flag += ' [REV]'
            _dbg_lines.append(
                f'  [{_i:03d}] {"HIT" if _found else "MISS"} {_mp["start"]:.2f}~{_mp["end"]:.2f}s{_flag} | {_ph[:25]}'
            )
        _dbg_lines.append(f'  HIT={_hit} MISS={_miss} REV={_rev} GAP(>0.5s)={_gap} TINY={_tiny} (전체 {len(all_phrase_texts)}개)')
        _dbg_path = os.path.join(task_dir, '_resync_debug.log')
        with open(_dbg_path, 'w', encoding='utf-8') as _df:
            _df.write('\n'.join(_dbg_lines))
        app.logger.info(f'[resync-debug] 로그 저장: {_dbg_path}')
    except Exception as _de:
        app.logger.warning(f'[resync-debug] 로그 실패: {_de}')

    # ── 4) 결과를 씬별로 그룹핑하여 반환 (하위 호환) 및 글로벌로 반환 ──
    results_map = {}
    if not global_subtitles:
        for i, (sc_idx, pi) in enumerate(phrase_scene_map):
            if sc_idx not in results_map:
                results_map[sc_idx] = {'index': sc_idx, 'phrases': []}
            results_map[sc_idx]['phrases'].append(mapped_phrases[i])

    results = []
    if not global_subtitles:
        for sc in sorted_scenes:
            idx = sc.get('index', 0)
            if idx in results_map:
                results.append(results_map[idx])
            else:
                results.append({'index': idx, 'phrases': sc.get('phrases', [])})

    # [v6.4.5] 자막 클램핑: 비디오보다 TTS가 길면 TTS 끝 기준으로 클램핑 (세 트랙 동기화)
    _clamp_dur = max(_video_total_dur, audio_end) if _video_total_dur > 0 else audio_end
    if _clamp_dur > 0:
        _before = len(mapped_phrases)
        mapped_phrases = [
            {**p, 'end': round(min(p['end'], _clamp_dur), 3)}
            for p in mapped_phrases
            if p['start'] < _clamp_dur
        ]
        _removed = _before - len(mapped_phrases)
        if _removed > 0:
            app.logger.info(f'[resync][v6.4.5] 범위 초과 자막 {_removed}개 제거 '
                            f'(clamp={_clamp_dur:.2f}s, video={_video_total_dur:.2f}s, audio={audio_end:.2f}s)')

    app.logger.info(f'[resync] faster-whisper 절대 타이밍 매핑: {len(mapped_phrases)}개 구절 ({audio_start:.2f}~{audio_end:.2f}s)')

    return jsonify({
        'success': True,
        'global_subtitles': mapped_phrases,
        'results': results,
        'global_subtitle_phrases': mapped_phrases,
    })




# ── 썸네일 배경 AI 생성 (Gemini 이미지 생성) ────────────────────────────
# [v7.1.4] 동시 실행 방지: 이전 요청이 hang 중인 상태에서 새 요청이 같은 Whisk 세션에 충돌하는 것 방지
import threading as _thumb_threading
_thumb_gen_lock_map = {}  # task_id -> threading.Lock
_thumb_gen_inflight = set()  # 현재 진행중인 task_id 집합
_thumb_gen_global_lock = _thumb_threading.Lock()

@app.route('/api/generate_thumbnail', methods=['POST'])
def api_generate_thumbnail_local():
    """[v1.3.0] Gemini AI로 썸네일 배경 이미지 생성 (씬 참조 → 캐릭터 일관성 유지)"""
    global WHISK_SESSION_COOKIE
    _gen_key = None  # finally에서 정리용
    try:
        data = request.json or {}
        task_id_for_ref = data.get('task_id', '')
        scene_index = data.get('scene_index', None)  # 특정 씬 선택 가능
        user_request = data.get('user_request', '').strip()  # 사용자 요청사항
        # [v7.x.x] 프론트에서 선택한 이미지 프로바이더 (gemini/whisk/grok/flow)
        _user_provider = (data.get('image_provider') or '').strip().lower()
        # [Flow v1.0] Flow 전용 — 모델 (banana2/banana-pro) + 확장이 발급한 reCAPTCHA 토큰
        flow_model      = (data.get('flow_model') or 'banana-pro').strip().lower()
        recaptcha_token = (data.get('recaptcha_token') or '').strip()
        # [v7.1.5] 프롬프트 미리보기/수정 모드
        mode = (data.get('mode') or '').strip().lower()  # 'preview' → 프롬프트만 반환
        custom_prompt = (data.get('custom_prompt') or '').strip()  # 사용자가 수정한 프롬프트로 강제 사용
        # [v7.3.1] 썸네일 캐릭터 참조 토큰 — 위자드와 동일한 포맷 (character_XXX 또는 savedasset_XXX)
        # Why: 썸네일에서도 캐릭터 일관성을 유지할 수 있게 위자드 업로드와 연결
        character_ref_token = (data.get('character_ref_token') or '').strip() or None

        # [v7.1.4] 같은 작업/세션의 중복 실행 차단 — 이전 요청이 아직 hang 중이면 즉시 거부
        # preview 모드는 AI 호출 안 하므로 lock 면제
        _gen_key = task_id_for_ref or '__auto__'
        if mode != 'preview':
            with _thumb_gen_global_lock:
                if _gen_key in _thumb_gen_inflight:
                    _log_error(f'[thumb] 중복 요청 차단: key={_gen_key} (이전 요청이 아직 진행 중)', '')
                    return jsonify({'success': False, 'error': '이전 썸네일 생성 요청이 아직 진행 중입니다. 잠시 후 다시 시도해주세요. (앱을 재시작하면 강제 초기화됩니다)'}), 429
                _thumb_gen_inflight.add(_gen_key)
        else:
            _gen_key = None  # preview 모드는 finally에서 해제 안 함

        import uuid as _uuid
        from PIL import Image
        import glob
        import io as _io
        import base64  # [v7.1.5] Whisk 분기에서 base64.b64encode/decode 사용 (NameError 수정)

        outputs_base = os.path.join(DATA_DIR, 'static', 'outputs')
        thumb_task_id = str(_uuid.uuid4())[:8]
        output_dir = os.path.join(outputs_base, f'thumb_{thumb_task_id}')
        os.makedirs(output_dir, exist_ok=True)
        bg_path = os.path.join(output_dir, 'bg.png')
        available_scenes = []  # 선택 가능한 씬 목록

        # ── 1. 씬 이미지 탐색 (참조용) ──────────────────────────────
        ref_task_dir = None
        scene_images = []

        if task_id_for_ref:
            ref_task_dir = os.path.join(outputs_base, task_id_for_ref)
            if os.path.exists(ref_task_dir):
                # 1) Try to load from metadata.json to respect editor changes (regenerated images)
                meta_path = os.path.join(ref_task_dir, 'metadata.json')
                if os.path.exists(meta_path):
                    try:
                        import json as _json
                        with open(meta_path, 'r', encoding='utf-8') as f:
                            meta = _json.load(f)
                        for i, sc in enumerate(meta.get('scenes', [])):
                            img_url = sc.get('image_url')
                            if img_url:
                                img_path = os.path.join(DATA_DIR, img_url.lstrip('/'))
                                if os.path.exists(img_path):
                                    scene_images.append(img_path)
                            else:
                                fallback = os.path.join(ref_task_dir, f'scene_{i+1}.png')
                                if os.path.exists(fallback):
                                    scene_images.append(fallback)
                    except Exception: pass
                
                # 2) Fallback to globbing if metadata empty or missing
                if not scene_images:
                    scene_images = sorted(
                        glob.glob(os.path.join(ref_task_dir, 'scene_*.png')),
                        key=lambda x: int(''.join(filter(str.isdigit, os.path.basename(x).split('.')[0])) or '0')
                    )

        # fallback: 최근 작업 폴더 자동 탐색
        if not scene_images:
            try:
                task_folders = []
                if os.path.isdir(outputs_base):
                    for d in os.listdir(outputs_base):
                        fp = os.path.join(outputs_base, d)
                        if os.path.isdir(fp) and not d.startswith('thumb_'):
                            meta_p = os.path.join(fp, 'metadata.json')
                            spngs = glob.glob(os.path.join(fp, 'scene_*.png'))
                            if os.path.exists(meta_p) or spngs:
                                task_folders.append((os.path.getmtime(fp), fp, spngs, d, meta_p))
                if task_folders:
                    task_folders.sort(key=lambda x: x[0], reverse=True)
                    _, ref_task_dir, spngs, best_tid, best_meta = task_folders[0]
                    task_id_for_ref = best_tid
                    
                    if os.path.exists(best_meta):
                        try:
                            import json as _json
                            with open(best_meta, 'r', encoding='utf-8') as f:
                                meta = _json.load(f)
                            for i, sc in enumerate(meta.get('scenes', [])):
                                img_url = sc.get('image_url')
                                if img_url:
                                    img_path = os.path.join(DATA_DIR, img_url.lstrip('/'))
                                    if os.path.exists(img_path):
                                        scene_images.append(img_path)
                                else:
                                    fallback = os.path.join(ref_task_dir, f'scene_{i+1}.png')
                                    if os.path.exists(fallback):
                                        scene_images.append(fallback)
                        except Exception: pass
                        
                    if not scene_images:
                        scene_images = sorted(spngs,
                            key=lambda x: int(''.join(filter(str.isdigit, os.path.basename(x).split('.')[0])) or '0'))
            except Exception:
                pass

        if not scene_images:
            return jsonify({'success': False, 'error': '사용 가능한 씬 이미지가 없습니다. 영상을 먼저 생성해주세요.'}), 400

        # 씬 목록 반환용
        for sp in scene_images:
            fname = os.path.basename(sp)
            available_scenes.append(f'/static/outputs/{task_id_for_ref}/{fname}')

        # ── 2. 참조 이미지 선택 ──────────────────────────────────
        if scene_index is not None and 0 <= scene_index < len(scene_images):
            chosen_path = scene_images[scene_index]
        else:
            chosen_path = scene_images[len(scene_images) // 2]

        # ── 3. 썸네일 배경 생성 (provider는 metadata.json 기반으로 분기) ────
        # 참조 이미지 로드 (선택된 씬 + 추가 2장)
        ref_images = []
        try:
            ref_images.append(Image.open(chosen_path))
        except Exception:
            pass

        # 추가 참조 이미지 (스타일 일관성 강화, 최대 2장 더)
        for sp in scene_images:
            if sp == chosen_path:
                continue
            try:
                ref_images.append(Image.open(sp))
                if len(ref_images) >= 3:
                    break
            except Exception:
                continue

        if not ref_images:
            return jsonify({'success': False, 'error': '참조 이미지를 로드할 수 없습니다.'}), 400

        # [v7.3.1] 사용자가 첨부한 캐릭터 레퍼런스 해석 (위자드 /api/regenerate_image 와 동일 로직)
        # Why: 썸네일도 위자드처럼 '주인공 얼굴 고정' 기능 지원 → 토큰으로부터 이미지/키워드 추출
        # How: savedasset_* 는 saved_assets.json 에서 / 일회성 character_* 는 _ref_image_store 메모리에서
        thumb_char_image = None     # PIL Image (Gemini 참조용)
        thumb_char_b64 = None       # JPEG base64 (Whisk MEDIA_CATEGORY_SUBJECT 업로드용)
        thumb_char_keywords = ''    # AI 가 분석한 캐릭터 외형 설명
        if character_ref_token:
            try:
                _char_raw = None
                if character_ref_token.startswith('savedasset_'):
                    # saved_assets.json 직접 로드 (api_saved_assets 내부 _load_assets 는 외부 접근 불가)
                    _saved_path = os.path.join(DATA_DIR, 'saved_assets.json')
                    _s_assets = []
                    if os.path.exists(_saved_path):
                        try:
                            with open(_saved_path, 'r', encoding='utf-8') as _f:
                                _s_assets = json.load(_f) or []
                        except Exception:
                            _s_assets = []
                    _asset = next((a for a in _s_assets if a.get('id') == character_ref_token), None)
                    if _asset:
                        _c_url = _asset.get('url', '')
                        if _c_url.startswith('/static/'):
                            _c_path = os.path.join(DATA_DIR, _c_url.lstrip('/'))
                            if os.path.exists(_c_path):
                                with open(_c_path, 'rb') as _cf:
                                    _char_raw = _cf.read()
                        if _asset.get('analyzed_text'):
                            thumb_char_keywords = _asset['analyzed_text']
                elif character_ref_token in _ref_image_store:
                    _stored = _ref_image_store[character_ref_token]
                    _stored_data = _stored['data'] if isinstance(_stored, dict) else _stored
                    if isinstance(_stored_data, str) and _stored_data.startswith('data:'):
                        _, _b64 = _stored_data.split(',', 1)
                        _char_raw = base64.b64decode(_b64)
                    if isinstance(_stored, dict) and _stored.get('text'):
                        thumb_char_keywords = _stored['text']

                if _char_raw:
                    try:
                        import io as _cio
                        thumb_char_image = Image.open(_cio.BytesIO(_char_raw))
                        # Whisk 업로드용 JPEG base64 (1024px, 85% quality)
                        _cimg2 = thumb_char_image.copy()
                        if _cimg2.mode != 'RGB':
                            _cimg2 = _cimg2.convert('RGB')
                        _cimg2.thumbnail((1024, 1024), Image.LANCZOS)
                        _cbuf2 = _cio.BytesIO()
                        _cimg2.save(_cbuf2, format='JPEG', quality=85)
                        thumb_char_b64 = base64.b64encode(_cbuf2.getvalue()).decode('utf-8')
                        _log_error(f'[thumb] 캐릭터 참조 로드 성공: token={character_ref_token[:20]}, keywords_len={len(thumb_char_keywords)}', '')
                    except Exception as _pie:
                        _log_error(f'[thumb] 캐릭터 이미지 파싱 실패: {_pie}', '')
                        thumb_char_image = None
                        thumb_char_b64 = None
            except Exception as _cre:
                _log_error(f'[thumb] 캐릭터 참조 해석 실패: {_cre}', traceback.format_exc())

        # metadata.json에서 style + thumbnail_prompt + 나레이션 읽기
        style = 'lowpoly'
        saved_thumb_prompt = ''
        full_narration = ''
        custom_style_kw = ''
        # [v7.x.x] 프론트에서 선택한 provider 우선, 없으면 metadata에서 읽기
        image_provider = _user_provider or 'gemini'
        if ref_task_dir:
            meta_path = os.path.join(ref_task_dir, 'metadata.json')
            if os.path.exists(meta_path):
                try:
                    with open(meta_path, 'r', encoding='utf-8') as f:
                        meta = json.load(f)
                    style = meta.get('style', style)
                    # [v7.5.2] dict 흘러들어오는 사고 차단 (썸네일 경로)
                    custom_style_kw = _coerce_kw_str(meta.get('style_keywords', ''))
                    if not _user_provider:  # [v7.x.x] 프론트에서 선택 안 했으면 metadata에서 읽기
                        image_provider = meta.get('image_provider', 'gemini')
                    # Gemini가 대본 분석 후 생성한 썸네일 프롬프트
                    saved_thumb_prompt = meta.get('thumbnail_prompt', '')
                    # 나레이션 전문 (대본 내용 참조용)
                    scenes_data = meta.get('scenes', [])
                    if scenes_data:
                        full_narration = ' '.join(
                            s.get('narration', '') for s in scenes_data if s.get('narration')
                        )
                except Exception:
                    pass

        # task_status_store에서 thumbnail_prompt 확인 (방금 생성된 영상)
        if not saved_thumb_prompt:
            try:
                from video_maker import task_status_store as _tss
                ts = _tss.get(task_id_for_ref, {})
                saved_thumb_prompt = ts.get('thumbnail_prompt', '')
            except Exception:
                pass

        if custom_style_kw:
            style_suffix = custom_style_kw
        else:
            style_suffix = _get_video_maker().STYLE_PROMPTS.get(style, style)

        # [v7.1.5] custom_prompt가 있으면 자동 생성 대신 사용자 수정본 사용
        if custom_prompt:
            thumb_prompt = custom_prompt
            _log_error(f'[thumb] custom_prompt 사용 (len={len(custom_prompt)})', '')
        else:
            # [v7.3.3] 씬 프롬프트와 동일한 간결 구조로 전면 재작성
            # Why: 기존 프롬프트가 "YouTube thumbnail", "KEY MOMENT", "hooking/shocking", "click-through rate" 등
            #      영화/시네마 언어로 범벅 → IMAGEN_3_5 가 영화 스틸컷으로 해석 → 상/하 letterbox 자동 추가
            #      씬 생성 프롬프트는 "Main Character: X. Scene: Y. Art style: Z" 패턴으로 단순해서 letterbox 발생 안 함
            # How: 씬 프롬프트와 동일 패턴 사용. 영화 메타지시어(KEY MOMENT, shocking, 등) 전부 제거
            _char_part = f'Main Character: {thumb_char_keywords}. ' if thumb_char_keywords else ''

            # 장면 묘사: saved_thumb_prompt(씬 분석 결과) 우선, 없으면 나레이션 앞부분
            _scene_part = ''
            if saved_thumb_prompt:
                _scene_part = f'Scene: {saved_thumb_prompt}. '
            elif full_narration:
                _scene_part = f'Scene: {full_narration[:300]}. '

            # 사용자 요청은 그냥 한 문장으로 추가 (HIGHEST PRIORITY 같은 강조 제거)
            _user_part = f'{user_request}. ' if user_request else ''

            # [v7.3.3] 씬 프롬프트와 동일 수준으로 간결화
            # Why: 이전엔 긴 텍스트 금지 절 + 캐릭터 emphasis + 가로 구도 지시 등으로 복잡 → IMAGEN_3_5 가 캐릭터 충실성 우선순위를 낮게 잡음
            # How: 씬 프롬프트 패턴 ("Main Character: X. Scene: Y. Art style: Z") 그대로 따르고, 썸네일 필수 차이만 최소 추가
            # [v7.6.7] "Generate in 16:9 landscape aspect ratio." 줄 제거
            #   Why: 스토리보드 prompt 패턴은 비율 지시 없는데 16:9 잘 나옴. 비율은 그록 toggle UI 가 결정.
            #   prompt 의 비율 키워드는 무시되거나 toggle 과 충돌해서 그록을 헷갈리게 만들 가능성.
            #   스토리보드와 prompt 패턴 100% 통일.
            thumb_prompt = (
                f'{_char_part}'
                f'{_scene_part}'
                f'{_user_part}'
                f'Art style: {style_suffix}. '
                'No text, no labels, no signs of any language (no Korean, no Chinese, no English).'
            )

        # [v7.1.5] preview 모드: AI 호출 없이 프롬프트만 반환 → 사용자가 미리보고 수정 가능
        if mode == 'preview':
            return jsonify({
                'success': True,
                'prompt': thumb_prompt,
                'provider': image_provider,
                'available_scenes': available_scenes,
                'task_id': task_id_for_ref,
            })

        # [Step H v4.6.5] Grok 분기 — 썸네일 생성
        if image_provider == 'grok':
            import uuid as _thu_uuid, shutil as _thu_shutil
            thumb_task_id = 'thumb_' + _thu_uuid.uuid4().hex[:12]
            _log(f'[thumb_grok] 시작: task={thumb_task_id} prompt_len={len(thumb_prompt)}')
            url, err = _grok_single_image_generate(
                thumb_task_id, 1, thumb_prompt,
                ratio='16:9',  # 썸네일은 항상 16:9
                image_ref_base64=None,  # 썸네일은 레퍼런스 없이 프롬프트로만
                timeout_sec=300,  # [v7.3.4] 180s → 300s (Grok 생성 지연 대응)
            )
            if not url:
                return jsonify({'success': False, 'error': err or 'Grok 썸네일 생성 실패', 'provider': 'grok'}), 500
            # 저장된 scene_1.jpg 를 bg.png 로 복사 → 기존 응답 포맷 호환
            thumb_dir = os.path.join(DATA_DIR, 'static', 'outputs', thumb_task_id)
            scene1_path = None
            for ext in ('jpg', 'jpeg', 'png', 'webp'):
                cand = os.path.join(thumb_dir, f'scene_1.{ext}')
                if os.path.exists(cand):
                    scene1_path = cand
                    break
            if scene1_path:
                bg_path = os.path.join(thumb_dir, 'bg.png')
                # [v7.6.3] aspect 미스매치 시 crop 대신 fit-to-canvas (블러 배경 + 원본 전체)
                #   이전: 그록이 ratio=16:9 요청 무시하고 9:16 portrait 로 생성하면, 1280x720
                #         캔버스에 가운데 크롭 → 위/아래 핵심 콘텐츠 (텍스트 등) 잘림.
                #   수정: 원본 비율과 16:9 차이가 ±5% 초과면 letterbox/pillarbox 패턴으로
                #         원본 전체를 안에 fit + 빈 공간은 같은 이미지의 블러 확대본으로 채움
                #         (유튜브 썸네일 컴포지트 흔한 패턴). 거의 일치하면 기존처럼 정확 크롭.
                #   이전 7.3.4 정규화 의도(텍스트 레이어 좌표 정합) 는 1280x720 출력 보장으로 유지.
                try:
                    from PIL import Image as _ThuImg, ImageFilter as _ThuFilter
                    _g_img = _ThuImg.open(scene1_path)
                    if _g_img.mode != 'RGB':
                        _g_img = _g_img.convert('RGB')
                    _g_w, _g_h = _g_img.size
                    _g_ratio = (_g_w / _g_h) if _g_h else (1280 / 720)
                    _tgt_ratio = 1280 / 720
                    _aspect_mismatch = abs(_g_ratio - _tgt_ratio) / _tgt_ratio > 0.05  # 5% 초과 차이
                    if _aspect_mismatch:
                        # 1) 원본 전체가 들어가도록 fit (긴 쪽 기준)
                        if _g_ratio > _tgt_ratio:
                            fit_w = 1280; fit_h = max(1, int(round(1280 / _g_ratio)))
                        else:
                            fit_h = 720;  fit_w = max(1, int(round(720 * _g_ratio)))
                        fitted = _g_img.resize((fit_w, fit_h), _ThuImg.LANCZOS)
                        # 2) 같은 이미지를 1280x720 으로 cover crop 후 강하게 블러 → 배경
                        if _g_ratio > _tgt_ratio:
                            cov_h = 720; cov_w = int(round(cov_h * _g_ratio))
                        else:
                            cov_w = 1280; cov_h = int(round(cov_w / _g_ratio))
                        bg_layer = _g_img.resize((cov_w, cov_h), _ThuImg.LANCZOS)
                        bg_left = (cov_w - 1280) // 2; bg_top = (cov_h - 720) // 2
                        bg_layer = bg_layer.crop((bg_left, bg_top, bg_left + 1280, bg_top + 720))
                        bg_layer = bg_layer.filter(_ThuFilter.GaussianBlur(radius=24))
                        # 3) 블러 배경 위에 fitted 원본을 가운데 합성
                        canvas = bg_layer
                        paste_x = (1280 - fit_w) // 2; paste_y = (720 - fit_h) // 2
                        canvas.paste(fitted, (paste_x, paste_y))
                        canvas.save(bg_path, 'PNG')
                        _log(f'[thumb_grok] bg.png aspect 미스매치 → fit+블러배경 (원본 {_g_w}x{_g_h}, ratio={_g_ratio:.3f} vs 1.778)')
                    else:
                        # 비율 거의 일치 → 기존처럼 정확 크롭 (1280x720 보장)
                        if _g_ratio > _tgt_ratio:
                            new_h = 720; new_w = int(new_h * _g_ratio)
                        else:
                            new_w = 1280; new_h = int(new_w / _g_ratio)
                        resized = _g_img.resize((new_w, new_h), _ThuImg.LANCZOS)
                        left = (new_w - 1280) // 2; top = (new_h - 720) // 2
                        resized.crop((left, top, left + 1280, top + 720)).save(bg_path, 'PNG')
                        _log(f'[thumb_grok] bg.png 1280x720 정규화 (원본 {_g_w}x{_g_h})')
                except Exception as _ce:
                    _log_error(f'[thumb_grok] crop 실패 → 원본 그대로 복사: {_ce}')
                    try:
                        _thu_shutil.copy2(scene1_path, bg_path)
                    except Exception as _cce:
                        _log_error(f'[thumb_grok] fallback 복사도 실패: {_cce}')
            else:
                _log_error(f'[thumb_grok] scene_1 파일 못 찾음: dir={thumb_dir}')
                return jsonify({'success': False, 'error': 'Grok 이미지 저장 실패 (scene_1 없음)', 'provider': 'grok'}), 500
            bg_url = f'/static/outputs/{thumb_task_id}/bg.png'
            return jsonify({
                'success': True,
                'bg_url': bg_url,
                'thumb_id': thumb_task_id,
                'available_scenes': available_scenes,
                'provider': 'grok',
            })

        # ── [Flow v1.0] Flow 분기 — 썸네일 생성 (banana2/banana-pro/imagen4) ─
        if image_provider == 'flow':
            if not WHISK_SESSION_COOKIE:
                return jsonify({'success': False, 'whisk_expired': True,
                                'error': 'Google 로그인 필요 (Whisk 인증 사용).', 'provider': 'flow'}), 400
            if not FLOW_PROJECT_ID:
                return jsonify({'success': False, 'error': 'Flow 프로젝트 ID 미설정. 설정에서 등록해주세요.', 'provider': 'flow'}), 400

            # [Flow v1.1] body 에 recaptcha_token 없으면 폴링 헬퍼로 자동 발급 (확장 → SW)
            if not recaptcha_token:
                try:
                    recaptcha_token = _flow_request_recaptcha_token(action='IMAGE_GENERATION', timeout_sec=60)
                except Exception as _re:
                    return jsonify({'success': False, 'error': f'reCAPTCHA 발급 실패: {_re}', 'provider': 'flow'}), 500

            import uuid as _flow_thu_uuid, time as _flow_thu_t, random as _flow_thu_rnd, base64 as _flow_thu_b64
            import requests as _flow_thu_req
            thumb_task_id = 'thumb_flow_' + _flow_thu_uuid.uuid4().hex[:12]
            _log(f'[thumb_flow] 시작: task={thumb_task_id} model={flow_model} prompt_len={len(thumb_prompt)}')

            token = _flow_get_bearer()
            if not token:
                return jsonify({'success': False, 'whisk_expired': True,
                                'error': 'Flow Bearer 발급 실패. 재로그인 필요.', 'provider': 'flow'}), 400

            # 캐릭터 레퍼런스 업로드 (썸네일은 1장만, 있으면)
            image_inputs = []
            if chosen_path and os.path.exists(chosen_path):
                try:
                    with open(chosen_path, 'rb') as _rf:
                        ref_b64 = _flow_thu_b64.b64encode(_rf.read()).decode('ascii')
                    media_id = _flow_upload_image(token, FLOW_PROJECT_ID, ref_b64)
                    if media_id:
                        image_inputs.append({'name': media_id})
                except Exception as _e_ref:
                    _log_error(f'[thumb_flow] 레퍼런스 업로드 실패 (계속 진행): {_e_ref}', '')

            # 페이로드 — 썸네일은 16:9 1장만
            session_id = ';' + str(int(_flow_thu_t.time() * 1000))
            client_ctx = {
                'recaptchaContext': {'token': recaptcha_token, 'applicationType': 'RECAPTCHA_APPLICATION_TYPE_WEB'},
                'projectId': FLOW_PROJECT_ID, 'tool': 'PINHOLE', 'sessionId': session_id,
            }
            payload = {
                'clientContext': client_ctx,
                'mediaGenerationContext': {'batchId': str(_flow_thu_uuid.uuid4())},
                'useNewMedia': True,
                'requests': [{
                    'clientContext':    client_ctx,
                    'imageModelName':   _FLOW_MODELS.get(flow_model, _FLOW_MODELS['banana-pro']),
                    'imageAspectRatio': _FLOW_ASPECT['16:9'],
                    'structuredPrompt': {'parts': [{'text': thumb_prompt}]},
                    'seed':             _flow_thu_rnd.randint(0, 2147483647),
                    'imageInputs':      image_inputs,
                }],
            }
            try:
                # [v7.6.0] 헤더 패딩 — Flow 썸네일 생성 분기. 다른 호출지(line 2575, 2826)와 동일 헤더 세트.
                _r = _flow_thu_req.post(
                    f'{_FLOW_ENDPOINT_BASE}/projects/{FLOW_PROJECT_ID}/flowMedia:batchGenerateImages',
                    headers={
                        'Authorization':       f'Bearer {token}',
                        'Content-Type':        'application/json',
                        'Origin':              'https://labs.google',
                        'Referer':             'https://labs.google/fx/tools/flow',
                        'User-Agent':          'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36',
                        'Accept':              '*/*',
                        'Accept-Language':     'ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7',
                        'Sec-Ch-Ua':           '"Chromium";v="130", "Google Chrome";v="130", "Not?A_Brand";v="99"',
                        'Sec-Ch-Ua-Mobile':    '?0',
                        'Sec-Ch-Ua-Platform':  '"Windows"',
                        'Sec-Fetch-Dest':      'empty',
                        'Sec-Fetch-Mode':      'cors',
                        'Sec-Fetch-Site':      'same-origin',
                    },
                    json=payload, timeout=180)
                if not _r.ok:
                    return jsonify({'success': False, 'error': f'Flow API {_r.status_code}: {_r.text[:300]}', 'provider': 'flow'}), 500
                result = _r.json()
            except Exception as _e_api:
                return jsonify({'success': False, 'error': f'Flow 호출 실패: {_e_api}', 'provider': 'flow'}), 500

            # 첫 이미지 추출
            img_bytes = None
            for item in result.get('media', []):
                g = (item.get('image') or {}).get('generatedImage') or {}
                if g.get('fifeUrl'):
                    try:
                        ir = _flow_thu_req.get(g['fifeUrl'], timeout=30)
                        if ir.ok:
                            img_bytes = ir.content
                            break
                    except Exception:
                        continue
                elif g.get('encodedImage') or g.get('imageBytes'):
                    img_bytes = _flow_thu_b64.b64decode(g.get('encodedImage') or g.get('imageBytes'))
                    break
            if not img_bytes:
                return jsonify({'success': False, 'error': 'Flow 응답에 이미지 데이터 없음', 'provider': 'flow'}), 500

            # 저장 + 1280x720 정규화 (Grok/Whisk 분기와 동일 패턴)
            thumb_dir = os.path.join(DATA_DIR, 'static', 'outputs', thumb_task_id)
            os.makedirs(thumb_dir, exist_ok=True)
            raw_path = os.path.join(thumb_dir, 'scene_1.jpg')
            with open(raw_path, 'wb') as _wf:
                _wf.write(img_bytes)
            bg_path = os.path.join(thumb_dir, 'bg.png')
            try:
                from PIL import Image as _ThuImg
                _g_img = _ThuImg.open(raw_path)
                _g_w, _g_h = _g_img.size
                _g_ratio = _g_w / _g_h if _g_h else (1280 / 720)
                _tgt_ratio = 1280 / 720
                if _g_ratio > _tgt_ratio:
                    new_h = 720; new_w = int(new_h * _g_ratio)
                else:
                    new_w = 1280; new_h = int(new_w / _g_ratio)
                _g_img = _g_img.resize((new_w, new_h), _ThuImg.LANCZOS)
                left = (new_w - 1280) // 2; top = (new_h - 720) // 2
                _g_img = _g_img.crop((left, top, left + 1280, top + 720))
                if _g_img.mode != 'RGB':
                    _g_img = _g_img.convert('RGB')
                _g_img.save(bg_path, 'PNG')
                _log(f'[thumb_flow] bg.png 1280x720 정규화 완료')
            except Exception as _ce:
                _log_error(f'[thumb_flow] 정규화 실패 → 원본 복사: {_ce}', '')
                try:
                    import shutil as _shu
                    _shu.copy2(raw_path, bg_path)
                except Exception:
                    pass

            return jsonify({
                'success': True,
                'bg_url': f'/static/outputs/{thumb_task_id}/bg.png',
                'thumb_id': thumb_task_id,
                'available_scenes': available_scenes,
                'provider': 'flow',
                'flow_model': flow_model,
            })

        # ── Whisk 분기 ──────────────────────────────────────────────────────
        if image_provider == 'whisk':
            import requests as _wreq
            import time as _wtime
            _UA_FULL = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'

            _log_error(f'[thumb_whisk] 시작: task={task_id_for_ref}, ref={os.path.basename(chosen_path)}, prompt_len={len(thumb_prompt)}', '')

            # [v7.2.10] 위자드와 동일한 Whisk 인증: Bearer 발급 실패 시 rookiepy 자동 재추출
            whisk_cookie = WHISK_SESSION_COOKIE
            if not whisk_cookie:
                _log_error('[thumb_whisk] WHISK_SESSION_COOKIE 비어있음', '')
                return jsonify({'success': False, 'whisk_expired': True,
                                'error': 'Whisk 인증이 필요합니다. 설정에서 Google 로그인을 해주세요.'}), 400

            def _thumb_fetch_bearer(cookie_str):
                try:
                    _br = _wreq.get('https://labs.google/fx/api/auth/session',
                        headers={'cookie': cookie_str, 'user-agent': _UA_FULL, 'referer': 'https://labs.google/'}, timeout=10)
                    _brd = _br.json()
                    return (_brd.get('access_token') or _brd.get('accessToken')
                            or _brd.get('bearer') or _brd.get('token'))
                except Exception:
                    return None

            whisk_bearer = _thumb_fetch_bearer(whisk_cookie)

            if not whisk_bearer:
                _log_error('[thumb_whisk] Bearer 발급 실패, rookiepy 재추출 시도...', '')
                try:
                    import rookiepy as _thumb_rp
                    _new_cs = _thumb_rp.chrome(domains=['labs.google'])
                    if _new_cs:
                        _new_cs_str = '; '.join(
                            f"{c['name']}={c['value']}" for c in _new_cs if c.get('name') and c.get('value'))
                        if _new_cs_str:
                            WHISK_SESSION_COOKIE = _new_cs_str
                            try:
                                with open(CONFIG_PATH, 'r', encoding='utf-8') as _f:
                                    _cfg = json.load(_f)
                                _cfg['whisk_session_cookie'] = _new_cs_str
                                with open(CONFIG_PATH, 'w', encoding='utf-8') as _f:
                                    json.dump(_cfg, _f, ensure_ascii=False, indent=2)
                            except Exception:
                                pass
                            whisk_cookie = _new_cs_str
                            whisk_bearer = _thumb_fetch_bearer(_new_cs_str)
                except Exception as _thumb_rke:
                    _log_error(f'[thumb_whisk] rookiepy 실패: {_thumb_rke}', '')

            if not whisk_bearer:
                return jsonify({'success': False, 'whisk_expired': True,
                                'error': 'Whisk Bearer 토큰 갱신 실패. 설정에서 다시 로그인해주세요.'}), 400

            _w_gen_headers = {
                'authorization': f'Bearer {whisk_bearer}',
                'content-type': 'application/json',
                'origin': 'https://labs.google',
                'referer': 'https://labs.google/',
                'user-agent': _UA_FULL,
                'x-browser-channel': 'stable',
                'x-browser-year': '2026',
            }
            _w_labs_headers = {
                'cookie': whisk_cookie,
                'content-type': 'application/json',
                'origin': 'https://labs.google',
                'referer': 'https://labs.google/fx/tools/whisk',
                'user-agent': _UA_FULL,
            }

            # 씬 이미지 또는 사용자가 첨부한 캐릭터 레퍼런스를 SUBJECT 로 업로드
            # [v7.3.1] 사용자가 캐릭터를 첨부한 경우 그 이미지를 우선 사용 (없으면 씬 이미지로 fallback)
            subject_media_id = None
            try:
                import io as _io2
                if thumb_char_b64:
                    _cb64 = thumb_char_b64
                    _log_error(f'[thumb_whisk] 사용자 캐릭터 레퍼런스 사용 (token={character_ref_token[:20] if character_ref_token else ""})', '')
                else:
                    with open(chosen_path, 'rb') as _cf:
                        _cdata = _cf.read()
                    _cimg = Image.open(_io2.BytesIO(_cdata))
                    if _cimg.mode != 'RGB':
                        _cimg = _cimg.convert('RGB')
                    _cimg.thumbnail((1024, 1024), Image.LANCZOS)
                    _cbuf = _io2.BytesIO()
                    _cimg.save(_cbuf, format='JPEG', quality=85)
                    _cb64 = base64.b64encode(_cbuf.getvalue()).decode('utf-8')
                # [v7.3.3] caption 에 캐릭터 외형 키워드 주입 → Whisk 가 구체 외형 정보로 더 정확히 재현
                # Why: 기존 'character reference' 는 포괄적이라 세부(입/표정/몸 비율) 정보 부족 → 결과에서 달라짐
                _subject_caption = thumb_char_keywords if thumb_char_keywords else 'character reference'
                _up_payload = {'json': {'uploadMediaInput': {
                    'mediaCategory': 'MEDIA_CATEGORY_SUBJECT',
                    'rawBytes': _cb64,
                    'caption': _subject_caption
                }}}
                _up_r = _wreq.post(
                    'https://labs.google/fx/api/trpc/backbone.uploadImage',
                    headers=_w_labs_headers, json=_up_payload, timeout=30
                )
                if _up_r.status_code == 200:
                    subject_media_id = _up_r.json()['result']['data']['json']['result']['uploadMediaGenerationId']
                    _log_error(f'[thumb_whisk] 캐릭터 업로드 성공: media_id={subject_media_id[:40]}...', '')
                else:
                    _log_error(f'[thumb_whisk] 캐릭터 업로드 실패 status={_up_r.status_code} body={_up_r.text[:300]}', '')
            except Exception as _ue:
                _log_error(f'[thumb_whisk] 캐릭터 업로드 예외: {_ue}', traceback.format_exc())

            # 콘텐츠 모더레이션 필터 단어 치환 (씬 생성 로직과 동일)
            def _sanitize_thumb_prompt(p):
                import re as _re
                _SUBS = [
                    (r'\bWhite House\b', 'large formal building'),
                    (r'\bPentagon\b', 'large formal building'),
                    (r'\bDonald Trump\b', 'an elderly businessman'),
                    (r'\bTrump\b', 'an elderly businessman'),
                    (r'\bBiden\b', 'an elderly politician'),
                    (r'\bPutin\b', 'a stern-looking official'),
                    (r'\bKim Jong.un\b', 'a stern-looking official'),
                    (r'\bworld leader\b', 'prominent executive'),
                    (r'\bpolitical (?:figure|leader)\b', 'prominent executive'),
                    (r'\bgovernment official\b', 'senior executive'),
                    (r'\bfight(?:ing|s)?\b', 'encounter'),
                    (r'\battack(?:s|ing|ed)?\b', 'approach'),
                    (r'\bwar(?:fare)?\b', 'conflict'),
                    (r'\bblood(?:y|shed)?\b', 'intense'),
                    (r'\bkill(?:s|ing|ed)?\b', 'overcome'),
                    (r'\bweapon(?:s|ry)?\b', 'object'),
                    (r'\bgun(?:s|fire|shot)?\b', 'device'),
                    (r'\bshocking\b', 'striking'),
                    (r'\bviolen(?:t|ce)\b', 'intense'),
                ]
                out = p
                for _pat, _rep in _SUBS:
                    out = _re.sub(_pat, _rep, out, flags=_re.IGNORECASE)
                return _re.sub(r'\s+', ' ', out).strip()

            _w_project_id = str(uuid.uuid4())
            # [v7.3.3] Whisk 전용 — 프롬프트 맨 앞에 캐릭터 참조 이미지 정확 재현 강제 문구 추가 (Gemini 에는 영향 없음)
            # Why: 현재 캐릭터 첨부 시 얼굴/몸 비율이 원본과 다르게 그려지는 경우 있음
            # How: Whisk 에게만 "reference image EXACTLY 동일" 명시. thumb_prompt 는 그대로 두고 _w_prompt 만 증강
            _w_prompt = thumb_prompt
            if thumb_char_b64:
                _w_char_emphasis = (
                    'CRITICAL: The main character must EXACTLY match the attached reference image — '
                    'same face shape, same eye style, same mouth/expression, same body proportions, same limb thickness, same overall silhouette. '
                    'Only the pose and background may change; the character identity/design stays identical. '
                )
                _w_prompt = _w_char_emphasis + _w_prompt
            _w_last_err = None
            _400_same_retry_done = False
            _use_simplified = False
            _max_attempts = 4

            # [v7.1.4] 위험 키워드 사전 감지 → 첫 시도부터 sanitize된 프롬프트 사용
            # Whisk가 정치/폭력 키워드에 대해 400 대신 silent timeout으로 응답하는 경우가 많아,
            # 4번 재시도하면서 매번 60초씩 hang하는 문제를 방지
            import re as _risk_re
            _RISK_PATTERNS = [
                r'\bTrump\b', r'\bBiden\b', r'\bPutin\b', r'\bXi Jinping\b',
                r'\bKim Jong.un\b', r'\bZelensky\b', r'\bWhite House\b',
                r'\bPentagon\b', r'\bKremlin\b',
                r'\bkill(?:ed|ing|er)?\b', r'\bdead\b', r'\bdeath\b',
                r'\bblood(?:y|shed)?\b', r'\bweapon\b', r'\bgun(?:s|fire)?\b',
                r'\bbomb\b', r'\bmurder\b', r'\bviolen(?:t|ce)\b',
            ]
            _has_risk = any(_risk_re.search(_p, _w_prompt, _risk_re.IGNORECASE) for _p in _RISK_PATTERNS)
            if _has_risk:
                _orig_len = len(_w_prompt)
                _w_prompt = _sanitize_thumb_prompt(_w_prompt)
                _use_simplified = True
                _log_error(f'[thumb_whisk] 위험 키워드 사전 감지 → 첫 시도부터 sanitize 적용 (orig_len={_orig_len}, new_len={len(_w_prompt)})', '')
            for _w_attempt in range(_max_attempts):
                try:
                    if _w_attempt > 0:
                        _wtime.sleep([3, 6, 10][min(_w_attempt - 1, 2)])
                    use_recipe = subject_media_id and _w_attempt <= 2
                    _log_error(f'[thumb_whisk] attempt={_w_attempt} use_recipe={bool(use_recipe)} simplified={_use_simplified}', '')
                    if use_recipe:
                        _w_payload = {
                            'clientContext': {'workflowId': _w_project_id, 'tool': 'BACKBONE'},
                            'seed': 0,
                            # [v7.2.10] GEM_PIX → IMAGEN_3_5: 비율 정확도 개선
                            'imageModelSettings': {'imageModel': 'IMAGEN_3_5', 'aspectRatio': 'IMAGE_ASPECT_RATIO_LANDSCAPE'},
                            'userInstruction': _w_prompt,
                            # [v7.3.3] recipe caption 도 외형 키워드로 (업로드 caption 과 동일 변수 사용)
                            'recipeMediaInputs': [{'caption': _subject_caption, 'mediaInput': {
                                'mediaCategory': 'MEDIA_CATEGORY_SUBJECT',
                                'mediaGenerationId': subject_media_id
                            }}]
                        }
                        _w_resp = _wreq.post(
                            'https://aisandbox-pa.googleapis.com/v1/whisk:runImageRecipe',
                            headers=_w_gen_headers, json=_w_payload, timeout=45
                        )
                    else:
                        _w_payload = {
                            'clientContext': {'workflowId': _w_project_id},
                            # [v7.2.10] GEM_PIX → IMAGEN_3_5: 비율 정확도 개선
                            'imageModelSettings': {'imageModel': 'IMAGEN_3_5', 'aspectRatio': 'IMAGE_ASPECT_RATIO_LANDSCAPE'},
                            'seed': 0,
                            'prompt': _w_prompt,
                            'mediaCategory': 'MEDIA_CATEGORY_BOARD'
                        }
                        _w_resp = _wreq.post(
                            'https://aisandbox-pa.googleapis.com/v1/whisk:generateImage',
                            headers=_w_gen_headers, json=_w_payload, timeout=45
                        )

                    _log_error(f'[thumb_whisk] attempt={_w_attempt} resp status={_w_resp.status_code}', '')

                    # 400 콘텐츠 모더레이션
                    if _w_resp.status_code == 400:
                        _log_error(f'[thumb_whisk] 400 body={_w_resp.text[:400]}', '')
                        if not _400_same_retry_done:
                            _400_same_retry_done = True
                            _w_last_err = f'HTTP 400 (1차 동일 프롬프트 재시도)'
                            continue
                        if not _use_simplified:
                            _use_simplified = True
                            _w_prompt = _sanitize_thumb_prompt(_w_prompt)
                            _log_error(f'[thumb_whisk] 400 → 단어 치환 후 재시도, new_prompt[:120]={_w_prompt[:120]}', '')
                            _w_last_err = 'HTTP 400 (단어 치환 후 재시도)'
                            continue
                        _w_last_err = f'HTTP 400 콘텐츠 필터: {_w_resp.text[:200]}'
                        break

                    # 401 Bearer 만료 → 갱신 후 즉시 재시도 (단, 갱신해도 401 반복되면 즉시 break)
                    if _w_resp.status_code == 401:
                        # [v7.1.5] 401 응답 본문 로깅 + _w_last_err 항상 set
                        _401_body = (_w_resp.text or '')[:300]
                        _w_last_err = f'HTTP 401 - Whisk 인증 거부 (body: {_401_body})'
                        _log_error(f'[thumb_whisk] 401 body={_401_body}', '')
                        # bearer 재갱신은 첫 attempt에서만 시도, 그 후에도 401이면 즉시 break (무한 재시도 방지)
                        if _w_attempt == 0:
                            _log_error('[thumb_whisk] 401 → bearer 재갱신 시도 (1회만)', '')
                            try:
                                _rbr = _wreq.get('https://labs.google/fx/api/auth/session',
                                    headers={'cookie': whisk_cookie, 'user-agent': _UA_FULL, 'referer': 'https://labs.google/'}, timeout=10)
                                _nb = (_rbr.json().get('access_token') or _rbr.json().get('accessToken')
                                       or _rbr.json().get('bearer') or _rbr.json().get('token') or '')
                                if _nb and _nb != whisk_bearer:
                                    whisk_bearer = _nb
                                    _w_gen_headers['authorization'] = f'Bearer {whisk_bearer}'
                                    _log_error(f'[thumb_whisk] bearer 재갱신 성공 (token_len={len(_nb)}), 즉시 재시도', '')
                                    continue
                                else:
                                    _log_error(f'[thumb_whisk] bearer 재갱신했지만 동일/빈 토큰 (nb_len={len(_nb)}) → 갱신 무효', '')
                            except Exception as _re:
                                _log_error(f'[thumb_whisk] bearer 재갱신 예외: {_re}', '')
                        else:
                            _log_error(f'[thumb_whisk] 401 반복 (attempt={_w_attempt}) → 재갱신 스킵, break', '')
                        _w_last_err = ('HTTP 401 - Whisk 인증 만료. 설정에서 Whisk 재로그인 후 다시 시도해주세요. '
                                       f'(응답: {_401_body[:150]})')
                        break

                    if _w_resp.status_code != 200:
                        _w_last_err = f'HTTP {_w_resp.status_code}: {_w_resp.text[:200]}'
                        _log_error(f'[thumb_whisk] non-200: {_w_last_err}', '')
                        continue

                    _w_json = _w_resp.json()
                    _panels = _w_json.get('imagePanels') or []
                    if not _panels:
                        _w_last_err = f'imagePanels 비어있음: {str(_w_json)[:200]}'
                        _log_error(f'[thumb_whisk] {_w_last_err}', '')
                        continue
                    _w_imgs = _panels[0].get('generatedImages') or []
                    if not _w_imgs:
                        _w_last_err = f'generatedImages 비어있음: {str(_panels[0])[:200]}'
                        _log_error(f'[thumb_whisk] {_w_last_err}', '')
                        continue
                    import io as _io3
                    _w_img_data = base64.b64decode(_w_imgs[0]['encodedImage'])
                    _w_image = Image.open(_io3.BytesIO(_w_img_data))
                    img_ratio = _w_image.width / _w_image.height
                    tgt_ratio = 1280 / 720
                    if img_ratio > tgt_ratio:
                        new_h = 720; new_w = int(new_h * img_ratio)
                    else:
                        new_w = 1280; new_h = int(new_w / img_ratio)
                    _w_image = _w_image.resize((new_w, new_h), Image.LANCZOS)
                    left = (new_w - 1280) // 2; top = (new_h - 720) // 2
                    _w_image = _w_image.crop((left, top, left + 1280, top + 720))
                    _w_image.save(bg_path)
                    _log_error(f'[thumb_whisk] ✅ 성공: {bg_path}', '')
                    return jsonify({
                        'success': True,
                        'bg_url': f'/static/outputs/thumb_{thumb_task_id}/bg.png',
                        'thumb_id': thumb_task_id,
                        'available_scenes': available_scenes
                    })
                except _wreq.exceptions.Timeout as _te:
                    _w_last_err = f'타임아웃 (45초 초과): {_te}'
                    _log_error(f'[thumb_whisk] {_w_last_err}', '')
                except Exception as _we:
                    _w_last_err = str(_we)
                    _log_error(f'[thumb_whisk] attempt={_w_attempt} 예외: {_we}', traceback.format_exc())
            _log_error(f'[thumb_whisk] 모든 시도 실패: {_w_last_err}', '')
            # [v7.1.5] 401 에러면 whisk_expired=True → 프런트에서 재로그인 모달 자동 호출
            _err_str = str(_w_last_err or '')
            _is_expired = ('401' in _err_str) or ('인증 만료' in _err_str) or ('인증 거부' in _err_str)
            return jsonify({
                'success': False,
                'whisk_expired': _is_expired,
                'error': f'Whisk 썸네일 생성 실패: {_w_last_err}'
            }), 500

        # ── Gemini 분기 ──────────────────────────────────────────────────────
        api_key = GEMINI_API_KEY
        if not api_key:
            return jsonify({'success': False, 'error': 'Gemini API 키가 설정되지 않았습니다. 설정에서 API 키를 등록해주세요.'}), 400
        from google import genai
        from google.genai import types
        client = genai.Client(api_key=api_key)

        # [v7.3.1] 사용자가 캐릭터 첨부 시 가장 앞에 배치 (Gemini 가 가장 강하게 참조)
        if thumb_char_image is not None:
            contents = [thumb_char_image] + ref_images + [thumb_prompt]
            _log_error(f'[thumb_gemini] 사용자 캐릭터 레퍼런스 사용 (contents 맨 앞 배치)', '')
        else:
            contents = ref_images + [thumb_prompt]

        # [v7.x.x] 이미지 모델 2단계 fallback: 2.5-flash-image 3회 실패 → 3.1-flash-image-preview
        _IMG_MODELS = ['gemini-2.5-flash-image', 'gemini-3.1-flash-image-preview']
        last_error = None
        for _img_model in _IMG_MODELS:
            _model_failed = False
            for attempt in range(3):
                try:
                    if attempt > 0:
                        import time as _t; _t.sleep(15 * (2 ** attempt))
                    response = client.models.generate_content(
                        model=_img_model,
                        contents=contents,
                        config=types.GenerateContentConfig(response_modalities=['IMAGE'])
                    )
                    for part in response.parts:
                        if part.inline_data:
                            image = Image.open(_io.BytesIO(part.inline_data.data))
                            # resize+crop to 1280x720 (YouTube thumbnail)
                            img_ratio = image.width / image.height
                            tgt_ratio = 1280 / 720
                            if img_ratio > tgt_ratio:
                                new_h = 720
                                new_w = int(new_h * img_ratio)
                            else:
                                new_w = 1280
                                new_h = int(new_w / img_ratio)
                            image = image.resize((new_w, new_h), Image.LANCZOS)
                            left = (new_w - 1280) // 2
                            top = (new_h - 720) // 2
                            image = image.crop((left, top, left + 1280, top + 720))
                            image.save(bg_path)

                            return jsonify({
                                'success': True,
                                'bg_url': f'/static/outputs/thumb_{thumb_task_id}/bg.png',
                                'thumb_id': thumb_task_id,
                                'available_scenes': available_scenes
                            })
                    raise Exception('응답에 이미지 데이터가 없습니다.')
                except Exception as e:
                    last_error = str(e)
                    low = last_error.lower()
                    if any(k in low for k in ['503', '429', 'unavailable', 'capacity', 'quota']) and attempt < 2:
                        continue
                    _model_failed = True
                    break
            if not _model_failed:
                break
            if last_error:
                low = last_error.lower()
                if any(k in low for k in ['503', '429', 'unavailable', 'capacity', 'quota']):
                    print(f"[Thumb Image Fallback] {_img_model} 실패 → 다음 모델 시도: {last_error[:100]}")
                    continue
            break

        return jsonify({'success': False, 'error': f'썸네일 배경 생성 실패: {last_error}'}), 500

    except Exception as e:
        _log_error(f'[/api/generate_thumbnail] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': f'배경 이미지 생성 중 오류: {str(e)[:200]}'}), 500
    finally:
        # [v7.1.4] inflight 해제 (성공/실패/예외 모두)
        if _gen_key is not None:
            try:
                with _thumb_gen_global_lock:
                    _thumb_gen_inflight.discard(_gen_key)
            except Exception:
                pass


@app.route('/api/save_thumbnail', methods=['POST'])
def api_save_thumbnail_local():
    """[v1.2.13] Canvas에서 완성된 썸네일을 저장"""
    try:
        data = request.json or {}
        image_data = data.get('image_data', '')  # base64 data URI
        thumb_id = data.get('thumb_id', '')

        if not image_data:
            return jsonify({'success': False, 'error': '이미지 데이터가 없습니다.'}), 400

        import base64
        from PIL import Image as _PILImage
        import io as _io

        # data:image/png;base64,xxx → xxx
        if ',' in image_data:
            image_data = image_data.split(',', 1)[1]

        img_bytes = base64.b64decode(image_data)
        img = _PILImage.open(_io.BytesIO(img_bytes)).convert('RGB')
        # 1280x720으로 보장
        if img.size != (1280, 720):
            img = img.resize((1280, 720), _PILImage.LANCZOS)

        outputs_base = os.path.join(DATA_DIR, 'static', 'outputs')
        if thumb_id:
            output_dir = os.path.join(outputs_base, f'thumb_{thumb_id}')
        else:
            import uuid as _uuid
            thumb_id = str(_uuid.uuid4())[:8]
            output_dir = os.path.join(outputs_base, f'thumb_{thumb_id}')
        os.makedirs(output_dir, exist_ok=True)

        thumb_path = os.path.join(output_dir, 'thumbnail.png')
        img.save(thumb_path, quality=95)

        thumb_url = f'/static/outputs/thumb_{thumb_id}/thumbnail.png'

        # 완성물 폴더에 자동 복사
        try:
            import shutil
            from datetime import datetime
            done_dir = os.path.join(DATA_DIR, '완성물')
            os.makedirs(done_dir, exist_ok=True)
            ts = datetime.now().strftime('%Y%m%d_%H%M%S')
            dst = os.path.join(done_dir, f'{ts}_thumbnail.png')
            shutil.copy2(thumb_path, dst)
            _log(f'[save_thumbnail] 완성물 폴더에 저장: {dst}')
        except Exception as e:
            _log(f'[save_thumbnail] 완성물 저장 실패 (무시): {e}')

        return jsonify({
            'success': True,
            'thumbnail_url': thumb_url,
            'thumb_id': thumb_id
        })

    except Exception as e:
        _log_error(f'[/api/save_thumbnail] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': f'썸네일 저장 중 오류: {str(e)[:200]}'}), 500


# ── 기타 영상 관련 API (app.py 위임) ─────────────────────────────────────

_PROXY_ROUTES = [
    '/api/upload_scene_asset',
    '/api/download_text',
    '/api/save_narrations',
    '/api/extract_script',
    '/api/rewrite_script',
    # '/api/generate_thumbnail',  ← 직접 구현으로 이전
    '/api/thumbnail_preview',
    '/api/suggest_thumbnail_text',
    '/api/tts_preview',
    # '/api/smart_split_subtitles' → 직접 구현으로 이전
]

def _make_proxy(route):
    """app.py 의 해당 뷰 함수를 직접 바인드하는 프록시 생성"""
    import app as _orig_app
    # 원본 app 의 뷰 함수 이름 매핑
    func_map = {
        '/api/upload_scene_asset': 'api_upload_scene_asset',
        '/api/download_text': 'api_download_text',
        '/api/save_narrations': 'api_save_narrations',
        '/api/load_task_assets/<task_id>': 'api_load_task_assets',
        '/api/list_task_folders': 'api_list_task_folders',
        '/api/extract_script': 'api_extract_script',
        '/api/rewrite_script': 'api_rewrite_script',
        # '/api/generate_thumbnail': 직접 구현으로 이전
        '/api/thumbnail_preview': 'api_thumbnail_preview',
        '/api/suggest_thumbnail_text': 'api_suggest_thumbnail_text',
        '/api/tts_preview': 'api_tts_preview',
        '/api/smart_split_subtitles': 'api_smart_split_subtitles',
    }
    return func_map.get(route)

# ── 원본 app.py 함수를 로컬 Flask 에 등록 ─────────────────────────────────
def _register_proxied_routes():
    """app.py 의 영상 관련 뷰 함수를 local Flask 에 등록"""
    try:
        import types
        import sys

        # ── flask_compress 더미 ────────────────────────────────────────
        if 'flask_compress' not in sys.modules:
            dummy = types.ModuleType('flask_compress')
            dummy.Compress = lambda *a, **kw: None
            sys.modules['flask_compress'] = dummy

        # ── flask_socketio 더미 ───────────────────────────────────────
        # frozen 환경에서 eventlet/gevent 가 없어 ValueError 발생하는 것 방지
        if 'flask_socketio' not in sys.modules:
            def _noop(*a, **kw): return None
            def _deco(*a, **kw): return lambda f: f

            class _FakeSocketIO:
                def __init__(self, *a, **kw): pass
                def init_app(self, *a, **kw): pass
                def on(self, *a, **kw): return lambda f: f
                def on_error(self, *a, **kw): return lambda f: f
                def on_error_default(self, *a, **kw): return lambda f: f
                def emit(self, *a, **kw): pass
                def send(self, *a, **kw): pass
                def run(self, app, *a, **kw): app.run(*a, **kw)
                def __getattr__(self, name): return _noop

            dummy_sio = types.ModuleType('flask_socketio')
            dummy_sio.SocketIO      = _FakeSocketIO
            dummy_sio.emit          = _noop
            dummy_sio.send          = _noop
            dummy_sio.join_room     = _noop
            dummy_sio.leave_room    = _noop
            dummy_sio.close_room    = _noop
            dummy_sio.rooms         = lambda: []
            dummy_sio.disconnect    = _noop
            dummy_sio.ConnectionRefusedError = Exception
            sys.modules['flask_socketio'] = dummy_sio


        import app as _orig_app
        from flask import session as _flask_session

        routes_to_proxy = [
            ('/api/upload_scene_asset',          ['POST'], 'api_upload_scene_asset'),
            ('/api/download_text',                ['POST'], 'api_download_text'),
            ('/api/save_narrations',              ['POST'], 'api_save_narrations'),
            ('/api/extract_script',               ['POST'], 'api_extract_script'),
            ('/api/rewrite_script',               ['POST'], 'api_rewrite_script'),
            # ('/api/generate_thumbnail', ...) → 직접 구현으로 이전
            ('/api/thumbnail_preview',            ['POST'], 'api_thumbnail_preview'),
            ('/api/suggest_thumbnail_text',       ['POST'], 'api_suggest_thumbnail_text'),
            # smart_split_subtitles → 로콜 앛 직접 구현
        ]

        for route, methods, func_name in routes_to_proxy:
            orig_func = getattr(_orig_app, func_name, None)
            if orig_func is None:
                print(f"[proxy] 함수 없음: {func_name}")
                continue

            def make_wrapper(fn, fname):
                def wrapper(*args, **kwargs):
                    # app.py 의 session 에 로컬 유저 정보 주입
                    with _orig_app.app.test_request_context(
                        request.path,
                        method=request.method,
                        data=request.get_data(),
                        content_type=request.content_type,
                        query_string=request.query_string,
                    ):
                        from flask import session as _s, g as _g, request as _r
                        _s['user_info'] = {'email': USER_EMAIL, 'name': USER_NAME}
                        # Gemini 키를 app.py 함수가 참조할 수 있도록
                        _g.local_gemini_key = GEMINI_API_KEY
                        try:
                            return fn(*args, **kwargs)
                        except Exception as e:
                            _log_error(f"[proxy:{fname}] {e}", traceback.format_exc())
                            return jsonify({'success': False, 'error': str(e)}), 500
                wrapper.__name__ = f'local_{fname}'
                return wrapper

            app.add_url_rule(route, f'local_{func_name}',
                             make_wrapper(orig_func, func_name),
                             methods=methods)
            print(f"[proxy] 등록 완료: {route}")

    except Exception as e:
        print(f"[proxy] 라우트 등록 실패: {e}")
        traceback.print_exc()

# 프록시 라우트 등록 실행 (앱 하단에서 실행되므로 중복 방지)
# _register_proxied_routes()

# ═══════════════════════════════════════════════════════════
# ══════════════════════════════════════════════════════════════
# ── 이전 작업 불러오기 (직접 구현 - proxy 없이 안정적) ────────────────
# ══════════════════════════════════════════════════════════════

@app.route('/api/list_task_folders', methods=['GET'])
def api_list_task_folders_local():
    """저장된 작업 폴더 목록 반환 (직접 구현)"""
    debug_lines = []
    try:
        outputs_dir = os.path.join(DATA_DIR, 'static', 'outputs')
        debug_lines.append(f"outputs_dir={outputs_dir}")
        debug_lines.append(f"exists={os.path.isdir(outputs_dir)}")

        if not os.path.isdir(outputs_dir):
            _write_debug(debug_lines, "dir_not_found")
            return jsonify({'success': True, 'folders': []})

        # 폴더 목록 가져오기 (mtime 정렬 실패 방지)
        try:
            all_names = os.listdir(outputs_dir)
        except Exception as e:
            all_names = []
            debug_lines.append(f"listdir_error={e}")

        debug_lines.append(f"all_names_count={len(all_names)}")

        def safe_mtime(name):
            try:
                return os.path.getmtime(os.path.join(outputs_dir, name))
            except Exception:
                return 0

        try:
            sorted_names = sorted(all_names, key=safe_mtime, reverse=True)
        except Exception as e:
            sorted_names = all_names
            debug_lines.append(f"sort_error={e}")

        folders = []
        for name in sorted_names:
            folder_path = os.path.join(outputs_dir, name)
            if not os.path.isdir(folder_path) or name.startswith('thumb_'):
                continue
            try:
                files = os.listdir(folder_path)
            except Exception:
                continue

            # 고유 씬 번호 추출 (scene_N.png + scene_N.mp4 → 1씬으로 카운트)
            import re as _re
            scene_nums = set()
            for f in files:
                fl = f.lower()
                if fl.startswith('scene_') and fl.endswith(('.png', '.jpg', '.jpeg', '.mp4')):
                    m = _re.match(r'scene_(\d+)', fl)
                    if m:
                        scene_nums.add(int(m.group(1)))
            scene_count = len(scene_nums)

            # metadata.json에서 대본 앞부분 추출 → title로 사용
            _title = ''
            _meta_path = os.path.join(folder_path, 'metadata.json')
            if os.path.isfile(_meta_path):
                try:
                    import json as _jj
                    with open(_meta_path, 'r', encoding='utf-8') as _mf:
                        _meta = _jj.load(_mf)
                    _scenes_meta = _meta.get('scenes', [])
                    if _scenes_meta:
                        _first_narr = (_scenes_meta[0].get('narration') or '').strip()
                        if _first_narr:
                            _title = _first_narr[:40] + ('…' if len(_first_narr) > 40 else '')
                    if not _title and _meta.get('topic'):
                        _title = str(_meta['topic'])[:40]
                except Exception:
                    pass

            debug_lines.append(f"folder={name} scene_count={scene_count} files={files[:5]}")
            if scene_count > 0 or any(f.lower().endswith('.mp4') for f in files):
                folders.append({
                    'task_id': name,
                    'title': _title or name,
                    'scene_count': scene_count,
                    'has_video': any(f.lower().endswith('.mp4') for f in files),
                })

        debug_lines.append(f"final_folders={len(folders)}")
        _write_debug(debug_lines, "ok")
        return jsonify({'success': True, 'folders': folders[:5]})
    except Exception as e:
        debug_lines.append(f"Exception={e}")
        _write_debug(debug_lines, "exception")
        _log_error(f"[list_task_folders] {e}", traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

def _write_debug(lines, status):
    """디버그 파일에 결과 기록"""
    try:
        p = os.path.join(LOG_DIR, 'debug_list_task.txt')
        with open(p, 'a', encoding='utf-8') as f:
            from datetime import datetime as _dt
            f.write(f"\n[{_dt.now().isoformat()}] status={status}\n")
            for l in lines:
                f.write(f"  {l}\n")
    except Exception:
        pass


def _merge_timing_to_phrases(timing_data, max_chars=12, pause_threshold=0.25):
    """timing.json의 단어 단위 데이터를 읽기 좋은 자막 구절로 병합.
    
    Args:
        timing_data: [{text, offset(100ns), duration(100ns)} ...] 또는 [{text, start(s), end(s)} ...]
        max_chars: 구절 최대 글자 수 (한글 기준 12자 권장). 9999이면 글자 수 제한 없음.
        pause_threshold: 단어 간 공백이 이 초 이상이면 구절 강제 종료 (기본 0.25초)
    Returns:
        [{text, start(s), end(s)}] 형태의 phrase 목록
    """
    import re as _re

    # 단어 목록 정규화 (단위: 초)
    words = []
    for item in timing_data:
        txt = item.get('text', '').strip()
        if not txt:
            continue
        if 'offset' in item:
            start = item['offset'] / 10000000.0
            end = (item['offset'] + item.get('duration', 0)) / 10000000.0
        else:
            start = item.get('start', 0.0)
            end = item.get('end', start + 0.3)
        words.append({'text': txt, 'start': start, 'end': end})

    if not words:
        return []

    phrases = []
    buf_texts = []
    buf_start = words[0]['start']
    buf_end = words[0]['end']

    PUNCT_BREAK = _re.compile(r'[,，。.!?！？]$')  # 구두점 끝 단어 → phrase 강제 종료

    for idx, w in enumerate(words):
        txt = w['text']
        new_len = len(''.join(buf_texts)) + len(txt)

        # pause 감지 (이전 단어 end ~ 현재 단어 start)
        pause = (w['start'] - buf_end) if buf_texts else 0

        if buf_texts and (
            new_len > max_chars
            or PUNCT_BREAK.search(buf_texts[-1])
            or pause >= pause_threshold
        ):
            # 현재 버퍼를 phrase로 확정
            phrases.append({
                'text': ' '.join(buf_texts),
                'start': round(buf_start, 3),
                'end': round(buf_end, 3),
            })
            buf_texts = [txt]
            buf_start = w['start']
            buf_end = w['end']
        else:
            buf_texts.append(txt)
            buf_end = w['end']

    # 남은 버퍼 처리
    if buf_texts:
        phrases.append({
            'text': ' '.join(buf_texts),
            'start': round(buf_start, 3),
            'end': round(buf_end, 3),
        })

    return phrases


# ── 편집기 로딩 진행률 ────────────────────────────────────────────────────
_load_task_progress = {}  # {task_id: {'percent': 0, 'message': '...'}}

@app.route('/api/load_task_progress/<task_id>', methods=['GET'])
def api_load_task_progress(task_id):
    p = _load_task_progress.get(task_id, {'percent': 0, 'message': '준비 중...'})
    return jsonify(p)

@app.route('/api/load_task_scenes/<task_id>', methods=['GET'])
def api_load_task_scenes(task_id):
    """디스크에 저장된 task 폴더에서 씬 데이터를 재구성해 반환"""
    import json as _json, glob as _glob

    def _lp(pct, msg):
        _load_task_progress[task_id] = {'percent': pct, 'message': msg}

    _lp(0, '작업 폴더 확인 중...')
    try:
        task_dir = os.path.join(DATA_DIR, 'static', 'outputs', task_id)
        if not os.path.isdir(task_dir):
            return jsonify({'success': False, 'error': '작업 폴더를 찾을 수 없습니다'}), 404

        _lp(5, '메타데이터 로드 중...')
        # metadata.json 있으면 ratio 등 읽기
        meta = {}
        meta_path = os.path.join(task_dir, 'metadata.json')
        if os.path.isfile(meta_path):
            try:
                with open(meta_path, encoding='utf-8') as f:
                    meta = _json.load(f)
            except Exception:
                pass

        ratio = meta.get('ratio', '9:16')

        _lp(10, '씬 이미지 스캔 중...')
        # scene_N.png 파일 수집 (N=1,2,...)
        img_files = sorted(
            _glob.glob(os.path.join(task_dir, 'scene_*.png')) +
            _glob.glob(os.path.join(task_dir, 'scene_*.jpg')) +
            _glob.glob(os.path.join(task_dir, 'scene_*.jpeg')),
            key=lambda p: int(''.join(filter(str.isdigit, os.path.basename(p).replace('scene_','').split('.')[0])) or '0')
        )

        scenes = []
        for img_path in img_files:
            fname = os.path.basename(img_path)
            # Extract scene number
            num_str = ''.join(filter(str.isdigit, fname.replace('scene_','').split('.')[0]))
            if not num_str:
                continue
            n = int(num_str)
            # [v7.2.9] 1-based 규칙: scene_1.png ~ scene_N.png 만 유효.
            # 과거 편집기 regen 버그로 scene_0.png 가 남아있으면 무시 (idx=-1 방지)
            if n < 1:
                continue
            idx = n - 1

            img_url = f'/static/outputs/{task_id}/{fname}'
            audio_url = ''
            duration = 3.0
            narration = ''

            # ── 1) metadata.json에서 narration(원본 대본) 로드 ──
            scene_meta = {}
            if meta.get('scenes') and idx < len(meta['scenes']):
                try:
                    scene_meta = meta['scenes'][idx]
                    narration = scene_meta.get('narration', '')
                    if scene_meta.get('duration'):
                        duration = scene_meta['duration']
                except Exception:
                    pass

            # ── 2) TTS audio URL: _full_narration.mp3는 top-level로만, per씬은 빈값 ──
            # (per-scene audio_url이 _full_narration.mp3면 편집기에서 씬마다 TTS 반복 발생)
            full_narr_p = os.path.join(task_dir, '_full_narration.mp3')
            mp3_path    = os.path.join(task_dir, f'scene_{n}.mp3')
            if os.path.isfile(full_narr_p):
                audio_url = ''  # full narration은 top-level full_narration_url로만 제공
            elif os.path.isfile(mp3_path):
                audio_url = f'/static/outputs/{task_id}/scene_{n}.mp3'

            # ── 3) timing.json → duration 보정 ──
            timing_path = os.path.join(task_dir, f'scene_{n}_timing.json')
            _meta_has_duration = bool(scene_meta.get('duration'))  # metadata에 이미 duration이 있는지
            if os.path.isfile(timing_path):
                try:
                    with open(timing_path, encoding='utf-8') as f:
                        timing = _json.load(f)
                    if timing:
                        last = timing[-1]
                        total_ms = (last.get('offset', 0) + last.get('duration', 0)) / 10000
                        if total_ms > 0:
                            timing_dur = round(total_ms / 1000, 2)
                            # ★ timing 기반 duration은 metadata duration이 없을 때만 보정
                            if not _meta_has_duration and timing_dur > duration and timing_dur < 60:
                                duration = timing_dur
                        if not narration:
                            narration = ' '.join(t.get('text', '') for t in timing if t.get('text'))
                except Exception:
                    pass


            # duration fallback: use meta scene data if available
            if meta.get('scenes'):
                try:
                    scene_meta = meta['scenes'][idx] if idx < len(meta['scenes']) else {}
                    if not narration and scene_meta.get('narration'):
                        narration = scene_meta['narration']
                    if scene_meta.get('duration') and duration == 3.0:
                        duration = scene_meta['duration']
                except Exception:
                    pass

            scenes.append({
                'index': idx,
                'narration': narration,
                'tts_narration': scene_meta.get('tts_narration', ''),
                'image_prompt': scene_meta.get('image_prompt', ''),
                'image_url': img_url,
                'audio_url': audio_url,
                'video_url': next(
                    (f'/static/outputs/{task_id}/{vf}' for vf in [
                        f'scene_{n}_grok.mp4', f'scene_{n}.mp4',
                        f'scene_{n}_video.mp4', f'scene_{n}_kling.mp4',
                    ] if os.path.isfile(os.path.join(task_dir, vf))),
                    ''
                ),
                'duration': duration,
                'ratio': ratio,
                'image_motion': scene_meta.get('image_motion', ''),
                # ★ 음성 절대 시간 경계 (대본맞춤에서 자막 → 씬 배정에 사용)
                'full_audio_start_sec': scene_meta.get('full_audio_start_sec'),
                'full_audio_end_sec':   scene_meta.get('full_audio_end_sec'),
            })

        if not scenes:
            return jsonify({'success': False, 'error': '씬 이미지 파일이 없습니다'}), 404

        _lp(20, f'{len(scenes)}개 씬 구성 완료...')
        # ── 씬 duration / full_audio_start_sec 로드 확인 로그 ──
        _cum = 0.0
        for _sc in scenes:
            _sc_dur = float(_sc.get('duration') or 3.0)
            _fa_start = _sc.get('full_audio_start_sec')
            _fa_end   = _sc.get('full_audio_end_sec')
            _log(f"[load_task_scenes] 씬{_sc['index']}: duration={_sc_dur:.2f}s  "
                 f"video_start={_cum:.3f}s  "
                 f"full_audio={_fa_start}~{_fa_end}s")
            _cum += _sc_dur

        _lp(25, '음성 타이밍 데이터 로드 중...')
        # ── _full_narration.mp3 + _full_narration_timing.json 처리 ──
        full_narr_url = None
        global_sub_phrases = []

        full_narr_path = os.path.join(task_dir, '_full_narration.mp3')
        if os.path.isfile(full_narr_path):
            full_narr_url = f'/static/outputs/{task_id}/_full_narration.mp3'
            _log(f'[load_task_scenes] ✅ _full_narration.mp3 편집기 전달: {os.path.getsize(full_narr_path)//1024}KB → {full_narr_url}')
        else:
            _log(f'[load_task_scenes] ❌ _full_narration.mp3 없음 → full_narration_url=None (편집기 오디오 없음): {full_narr_path}')

        # ── 자막 싱크: _full_narration_timing.json + _char_to_wi 비례 매핑 (Whisper 없음) ──
        global_sub_phrases = []
        _timing_json_path = os.path.join(task_dir, '_full_narration_timing.json')
        _fwords = []
        if os.path.isfile(_timing_json_path):
            try:
                with open(_timing_json_path, encoding='utf-8') as _tf:
                    _saved_timing = _json.load(_tf)
                for _tw in _saved_timing:
                    _tw_text = _tw.get('text', '').strip()
                    if not _tw_text:
                        continue
                    if 'offset' in _tw:  # Polly 포맷 (100ns 단위)
                        _tw_s = _tw['offset'] / 10_000_000
                        _tw_e = (_tw['offset'] + _tw.get('duration', 0)) / 10_000_000
                    else:  # ElevenLabs 포맷 (초 단위)
                        _tw_s = float(_tw.get('start', 0))
                        _tw_e = float(_tw.get('end', _tw_s + 0.05))
                    if _tw_e <= _tw_s:
                        _tw_e = _tw_s + 0.1
                    _fwords.append({'text': _tw_text, 'start': _tw_s, 'end': _tw_e})
                _log(f'[load_task_scenes] _full_narration_timing.json 로드: {len(_fwords)}개 단어')
            except Exception as _te:
                _log(f'[load_task_scenes] _full_narration_timing.json 로드 실패: {_te}')
                _fwords = []

        _lp(30, '자막 싱크 계산 중...')
        # [v7.3.5] DP 정렬 결과 디스크 캐시 — 입력 파일 mtime 동일하면 DP 스킵 후 캐시 반환
        # 이유: 편집기 진입(위자드/이전작업/썸네일/합성 복귀)마다 DP가 수초 걸려 체감 느림
        _subs_cache_path = os.path.join(task_dir, '_editor_subs_cache.json')
        def _subs_cache_fp():
            # [v7.3.6] metadata.json 통째 mtime 금지 — save_editor_scenes 가 되돌아가기/자동저장 때마다
            # metadata.json 을 재작성해 mtime 이 계속 변해 캐시가 매번 무효화되던 버그.
            # DP 입력에 실제로 영향을 주는 필드만 해시로 감싸서 fingerprint 생성.
            import hashlib as _hl
            _fp = {'files': {}}
            for _fn in ('_full_narration_timing.json', '_global_subtitles.json'):
                _p = os.path.join(task_dir, _fn)
                if os.path.isfile(_p):
                    _fp['files'][_fn] = os.path.getmtime(_p)
            _dp_meta = {
                'global_subtitles': meta.get('global_subtitles'),
                'scenes': [{
                    'narration': s.get('narration'),
                    'tts_narration': s.get('tts_narration'),
                    'full_audio_start_sec': s.get('full_audio_start_sec'),
                    'full_audio_end_sec': s.get('full_audio_end_sec'),
                } for s in meta.get('scenes', [])]
            }
            _fp['meta_hash'] = _hl.sha1(
                _json.dumps(_dp_meta, sort_keys=True, ensure_ascii=False).encode('utf-8')
            ).hexdigest()
            return _fp
        _subs_cur_fp = _subs_cache_fp()
        _subs_cache_hit = False
        if os.path.isfile(_subs_cache_path):
            try:
                with open(_subs_cache_path, encoding='utf-8') as _scf:
                    _cached_subs = _json.load(_scf)
                if _cached_subs.get('fingerprint') == _subs_cur_fp and isinstance(_cached_subs.get('global_subtitle_phrases'), list):
                    global_sub_phrases = _cached_subs['global_subtitle_phrases']
                    _subs_cache_hit = True
                    _lp(80, f'자막 캐시 히트 ({len(global_sub_phrases)}개) — DP 스킵')
                    _log(f'[load_task_scenes] ✅ 자막 캐시 히트: {len(global_sub_phrases)}개 phrase (DP 재계산 스킵)')
                else:
                    _log(f'[load_task_scenes] 자막 캐시 무효 (입력 mtime 변경) — DP 재계산')
            except Exception as _sce:
                _log(f'[load_task_scenes] 자막 캐시 로드 실패(무시, DP 재계산): {_sce}')

        if not _subs_cache_hit and _fwords and meta.get('scenes'):
            try:
                import re as _re_map
                import bisect as _bisect_sp
                def _norm_lts(t):
                    return _re_map.sub(r'[\s\W]+', '', t, flags=_re_map.UNICODE)

                _sorted_sc = sorted(meta['scenes'],
                    key=lambda s: (s.get('tl_start') if s.get('tl_start') is not None else s.get('index', 0)))

                _ratio_type = meta.get('ratio', '9:16')
                # [v7.3.9] 1:1 정사각형도 숏폼과 동일 자막 길이 규칙
                _MAX_CHARS = 8 if _ratio_type in ('9:16', '1:1') else 34

                def _build_scene_phrases(narr, tts_narr):
                    """씬 나레이션을 MAX_CHARS 구절로 분할, (phrase_texts, search_texts) 반환.
                    narration/tts_narration은 씬 단위 쌍 매칭이므로 word-count ratio로 tts 단어 추출.
                    Polly Korean 1토큰→1 speech mark이면 완벽히 1:1 매핑."""
                    _orig_words = narr.split()
                    _tts_words  = (tts_narr or narr).split()
                    _n_orig = max(1, len(_orig_words))
                    _n_tts  = max(1, len(_tts_words))

                    def _tts_slice(wi_start, wi_end_excl):
                        """narr word index [wi_start, wi_end_excl) → tts 단어 추출"""
                        tw0 = int(wi_start / _n_orig * _n_tts)
                        tw1 = int((wi_end_excl - 1) / _n_orig * _n_tts)
                        tw0 = max(0, min(tw0, _n_tts - 1))
                        tw1 = max(tw0, min(tw1, _n_tts - 1))
                        return ' '.join(_tts_words[tw0:tw1 + 1])

                    _ptexts, _stexts = [], []
                    _buf, _wi_start = [], 0
                    for _i, _ow in enumerate(_orig_words):
                        if _buf and len(_norm_lts(' '.join(_buf))) + len(_norm_lts(_ow)) > _MAX_CHARS:
                            _ptexts.append(' '.join(_buf))
                            _stexts.append(_tts_slice(_wi_start, _i) or ' '.join(_buf))
                            _wi_start = _i
                            _buf = [_ow]
                        else:
                            _buf.append(_ow)
                    if _buf:
                        _ptexts.append(' '.join(_buf))
                        _stexts.append(_tts_slice(_wi_start, _n_orig) or ' '.join(_buf))
                    return _ptexts, _stexts

                # ★ 우선순위 0: _global_subtitles.json (video_maker._generate_subtitle_phrases가 저장)
                # StepByStepPipeline 흐름에서는 run_images가 metadata.json을 새로 만들어 global_subtitles를
                # 날려버리지만, _global_subtitles.json은 별도 파일이라 보존됨. 위자드/이전작업불러오기 모두 안전.
                _meta_global_subs = []
                _gs_path = os.path.join(task_dir, '_global_subtitles.json')
                if os.path.isfile(_gs_path):
                    try:
                        with open(_gs_path, 'r', encoding='utf-8') as _gsf:
                            _meta_global_subs = _json.load(_gsf)
                        _log(f'[load_task_scenes] _global_subtitles.json 로드: {len(_meta_global_subs)}개 phrase')
                    except Exception as _gse:
                        _log(f'[load_task_scenes] _global_subtitles.json 로드 실패: {_gse}')

                # 우선순위 1: metadata.global_subtitles (구버전 task 호환)
                if not _meta_global_subs:
                    _meta_global_subs = meta.get('global_subtitles', [])
                _sc_mapped = 0
                # [v7.6.3] 캐시 hit 최적화 — _global_subtitles.json 이 이미 timing 까지 갖고 있으면 DP 재계산 생략.
                # Why: 위자드 마지막 단계에서 DP 매핑(_charpos_map_phrases)이 끝나고 결과를 _global_subtitles.json
                #      에 저장 (video_maker.py:3446). 그런데 이전엔 로더가 캐시에서 text 만 빼서 다시 DP 돌림 →
                #      255 구절급 케이스에서 [이전 작업 불러오기] 진입에 수~수십 초 소요. audio 안 바뀐
                #      일반 케이스(99%)에서 동일 결과 나오는 계산을 매번 반복.
                # How: _meta_global_subs 의 모든 항목에 start/end 가 유효하면 → 그대로 사용 (DP 생략).
                #      timing 빠진 구버전 캐시는 기존처럼 DP fallback.
                _has_cached_timing = bool(_meta_global_subs) and all(
                    isinstance(_s.get('start'), (int, float)) and isinstance(_s.get('end'), (int, float))
                    and (_s.get('end') is not None) and (_s.get('start') is not None)
                    for _s in _meta_global_subs
                )
                if _has_cached_timing:
                    _lp(80, f'자막 캐시 hit ({len(_meta_global_subs)}개 구절) — DP 재계산 생략')
                    global_sub_phrases = list(_meta_global_subs)
                    _sc_mapped = len(_meta_global_subs)
                    _log(f'[load_task_scenes] _global_subtitles.json 캐시 hit — DP 재계산 생략 ({len(global_sub_phrases)}개)')
                elif _meta_global_subs and _fwords:
                    _lp(35, f'자막 {len(_meta_global_subs)}개 구절 타이밍 매핑 준비...')
                    _global_phrase_texts = [s.get('text', '').strip() for s in _meta_global_subs if s.get('text', '').strip()]
                    if _global_phrase_texts:
                        # 전체 narration (search 폴백용)
                        _full_narration_all = ' '.join(
                            (_sc.get('narration') or '').strip()
                            for _sc in _sorted_sc
                            if (_sc.get('narration') or '').strip()
                        )
                        _lp(40, f'자막 {len(_global_phrase_texts)}개 구절 타이밍 계산 중... (DP 매핑)')
                        global_sub_phrases = _charpos_map_phrases(
                            phrase_texts=_global_phrase_texts,
                            full_narration=_full_narration_all,
                            timed_words=_fwords,
                            offset=0.0,
                            search_texts=None,  # phrase 자체에 phonetic 변환 적용
                        )
                        _lp(80, f'자막 매핑 완료 ({len(global_sub_phrases)}개)')
                        _sc_mapped = len(_meta_global_subs)
                        _log(f'[load_task_scenes] metadata.global_subtitles 기반 재매핑: {len(global_sub_phrases)}개 phrase')

                # 우선순위 2: per-scene 매핑 (metadata.global_subtitles 없을 때)
                if _sc_mapped == 0:
                    _lp(40, f'씬별 자막 타이밍 매핑 중...')
                    _total_sc_m = len(_sorted_sc)
                    for _si_m, _sc in enumerate(_sorted_sc):
                        _lp(40 + int(40 * _si_m / max(_total_sc_m, 1)), f'자막 싱크 계산 중... ({_si_m+1}/{_total_sc_m})')
                        _narr = (_sc.get('narration') or '').strip()
                        _tts_narr = (_sc.get('tts_narration') or _narr).strip()
                        if not _narr:
                            continue
                        _fa_start = _sc.get('full_audio_start_sec')
                        _fa_end   = _sc.get('full_audio_end_sec')
                        if _fa_start is None or _fa_end is None:
                            continue
                        _sc_words = [w for w in _fwords if w['start'] >= _fa_start - 0.05 and w['start'] < _fa_end + 0.05]
                        if not _sc_words:
                            continue
                        _ptexts, _stexts = _build_scene_phrases(_narr, _tts_narr)
                        if not _ptexts:
                            continue
                        _sc_phrases = _charpos_map_phrases(
                            phrase_texts=_ptexts,
                            full_narration=_tts_narr,
                            timed_words=_sc_words,
                            offset=0.0,
                            search_texts=_stexts if _stexts else None,
                        )
                        global_sub_phrases.extend(_sc_phrases)
                        _sc_mapped += 1
                        _log(f'[load_task_scenes][씬{_sc.get("index","?")}] per-scene: {len(_sc_phrases)}개 '
                             f'({_fa_start:.2f}~{_fa_end:.2f}s, words={len(_sc_words)})')

                if _sc_mapped > 0:
                    _log(f'[load_task_scenes] per-scene 총 매핑: {len(global_sub_phrases)}개 ({_sc_mapped}씬)')
                else:
                    # 폴백: full_audio_start/end_sec 없는 구버전 task → 전역 매핑
                    _all_phrase_texts, _all_search_texts = [], []
                    for _sc in _sorted_sc:
                        _narr = (_sc.get('narration') or '').strip()
                        _tts_narr = (_sc.get('tts_narration') or _narr).strip()
                        if not _narr:
                            continue
                        _pt, _st = _build_scene_phrases(_narr, _tts_narr)
                        _all_phrase_texts.extend(_pt)
                        _all_search_texts.extend(_st)
                    _full_tts_narration = ' '.join(
                        (_sc.get('tts_narration') or _sc.get('narration') or '').strip()
                        for _sc in _sorted_sc
                        if (_sc.get('tts_narration') or _sc.get('narration') or '').strip()
                    )
                    if _all_phrase_texts and _full_tts_narration:
                        global_sub_phrases = _charpos_map_phrases(
                            phrase_texts=_all_phrase_texts,
                            full_narration=_full_tts_narration,
                            timed_words=_fwords,
                            offset=0.0,
                            search_texts=_all_search_texts if _all_search_texts else None,
                        )
                        _log(f'[load_task_scenes] 전역 폴백 매핑: {len(global_sub_phrases)}개 '
                             f'(full_audio_start/end_sec 없는 구버전 task)')

                for _pi, _pp in enumerate(global_sub_phrases):
                    _log(f'[자막] [{_pi}] {_pp.get("start","?")}~{_pp.get("end","?")}s: {str(_pp.get("text",""))[:20]}')

                # [v7.3.5] DP 결과 디스크 캐시 저장 — 다음 편집기 진입 시 DP 스킵용
                if global_sub_phrases:
                    try:
                        with open(_subs_cache_path, 'w', encoding='utf-8') as _scf:
                            _json.dump({
                                'fingerprint': _subs_cur_fp,
                                'global_subtitle_phrases': global_sub_phrases,
                            }, _scf, ensure_ascii=False)
                        _log(f'[load_task_scenes] 💾 자막 캐시 저장: {len(global_sub_phrases)}개 phrase → _editor_subs_cache.json')
                    except Exception as _cse:
                        _log(f'[load_task_scenes] 자막 캐시 저장 실패(무시): {_cse}')

            except Exception as _e:
                _log(f'[load_task_scenes] 자막 싱크 실패: {_e}')


        _lp(85, '오디오 길이 보정 중...')
        # [v7.4.0] 마지막 씬 duration 보정: MP3 실제 길이 기준 (trailing silence 포함)
        # ffmpeg으로 측정 (mutagen은 concat -c copy MP3의 XING 헤더를 오독해 짧게 반환하는 버그 있음)
        if scenes and os.path.isfile(full_narr_path):
            try:
                import subprocess as _subp_mp3, re as _re_mp3, shutil as _shutil_mp3
                _ffmpeg_mp3 = _shutil_mp3.which('ffmpeg') or 'ffmpeg'
                try:
                    import imageio_ffmpeg as _ioff; _ffmpeg_mp3 = _ioff.get_ffmpeg_exe()
                except Exception:
                    pass
                _r_mp3 = _subp_mp3.run(
                    [_ffmpeg_mp3, '-i', full_narr_path, '-hide_banner'],
                    capture_output=True, timeout=10
                )
                _m_mp3 = _re_mp3.search(
                    r'Duration:\s*(\d+):(\d+):(\d+\.\d+)',
                    _r_mp3.stderr.decode('utf-8', errors='replace')
                )
                _mp3_dur = (int(_m_mp3.group(1)) * 3600 + int(_m_mp3.group(2)) * 60 +
                            float(_m_mp3.group(3))) if _m_mp3 else 0.0
                _scene_total_dur = sum(float(s.get('duration') or 0) for s in scenes)
                if _mp3_dur > _scene_total_dur + 0.02:
                    _gap = _mp3_dur - _scene_total_dur
                    scenes[-1]['duration'] = round(scenes[-1].get('duration', 3.0) + _gap, 2)
                    _log(f'[load_task_scenes] 마지막 씬 duration 보정: +{_gap:.2f}s → {scenes[-1]["duration"]:.2f}s '
                         f'(MP3={_mp3_dur:.2f}s, scene합계={_scene_total_dur:.2f}s)')
            except Exception as _me:
                _log(f'[load_task_scenes] MP3 duration 조회 실패: {_me}')

        _lp(95, '편집기 데이터 전송 중...')
        # [v7.3.9] 썰쇼츠 템플릿 상태도 편집기에 복원 (이전작업불러오기 시 레이아웃 유지)
        result = jsonify({
            'success': True,
            'scenes': scenes,
            'task_id': task_id,
            'ratio': ratio,
            'full_narration_url': full_narr_url,
            'global_subtitle_phrases': global_sub_phrases,
            'global_subtitle_style': meta.get('global_subtitle_style', {}),
            'template': meta.get('template'),
        })
        _lp(100, '완료')
        # 진행률 데이터 정리 (5초 후)
        def _cleanup():
            import time; time.sleep(5)
            _load_task_progress.pop(task_id, None)
        threading.Thread(target=_cleanup, daemon=True).start()
        return result
    except Exception as e:
        _log_error(f'[load_task_scenes] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/debug_log', methods=['POST'])
def api_debug_log():
    """프론트엔드 → 서버 단방향 로그"""
    try:
        data = request.get_json(force=True) or {}
        msg = data.get('msg', '')
        _log(f'[JS] {msg}')
        return jsonify({'success': True})
    except Exception:
        return jsonify({'success': False})

@app.route('/api/subtitle_debug_log', methods=['POST'])
def api_subtitle_debug_log():
    """프론트엔드 Step5 변환 결과를 subtitle_debug.log에 기록"""
    try:
        data = request.get_json(force=True)
        task_id = data.get('task_id', '')
        lines = data.get('lines', [])
        task_dir = os.path.join(OUTPUTS_DIR, task_id)
        log_path = os.path.join(task_dir, 'subtitle_debug.log')
        with open(log_path, 'a', encoding='utf-8') as f:
            for line in lines:
                f.write(str(line) + '\n')
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500
@app.route('/api/save_editor_scenes', methods=['POST'])
def api_save_editor_scenes():
    """편집기에서 수정한 씬 데이터를 디스크에 저장 (렌더링 시 반영)"""
    import json as _json
    try:
        data = request.get_json()
        task_id = (data or {}).get('task_id', '')
        scenes_data = (data or {}).get('scenes', [])
        if not task_id or not scenes_data:
            return jsonify({'success': False, 'error': 'task_id와 scenes가 필요합니다'}), 400
        task_dir = os.path.join(DATA_DIR, 'static', 'outputs', task_id)
        if not os.path.exists(task_dir):
            return jsonify({'success': False, 'error': f'폴더 없음: {task_id}'}), 404
        # 1) metadata.json 업데이트
        meta_path = os.path.join(task_dir, 'metadata.json')
        meta = {}
        if os.path.isfile(meta_path):
            try:
                with open(meta_path, encoding='utf-8') as f: meta = _json.load(f)
            except Exception: pass
        meta_scenes = meta.get('scenes', [{}] * len(scenes_data))
        while len(meta_scenes) < len(scenes_data): meta_scenes.append({})
        for i, sc in enumerate(scenes_data):
            if meta_scenes[i] is None: meta_scenes[i] = {}
            for k in ('image_effect', 'image_motion', 'narration', 'image_prompt', 'subtitle_phrases'):
                if k in sc: meta_scenes[i][k] = sc[k]
            _sp_count = len(sc.get('subtitle_phrases') or [])
            _log(f"[save_editor_scenes] 씬{i}: subtitle_phrases {_sp_count}개 저장")
            if 'image_effect' in sc: meta_scenes[i]['effect'] = sc['image_effect']
            dur = sc.get('tl_duration') or sc.get('duration')
            if dur: meta_scenes[i]['duration'] = dur
        meta['scenes'] = meta_scenes
        with open(meta_path, 'w', encoding='utf-8') as f:
            _json.dump(meta, f, ensure_ascii=False, indent=2)
        # 2) scene_N_timing.json 업데이트 (subtitle_phrases) + subtitle_style to metadata
        for i, sc in enumerate(scenes_data):
            phrases = sc.get('subtitle_phrases', [])
            if phrases:
                timing_path = os.path.join(task_dir, f'scene_{i+1}_timing.json')
                timing = [{'text': p.get('text',''), 'offset': int(p.get('start',0)*10000000), 'duration': int(max(0.1,(p.get('end',0)-p.get('start',0)))*10000000)} for p in phrases if p.get('text')]
                try:
                    with open(timing_path, 'w', encoding='utf-8') as f:
                        _json.dump(timing, f, ensure_ascii=False, indent=2)
                except Exception: pass
            # save subtitle_style to metadata scene entry
            sub_style = sc.get('subtitle_style')
        meta['scenes'] = meta_scenes
        
        # [v5.1] 글로벌 자막 저장
        global_subtitles = data.get('global_subtitles')
        if global_subtitles is not None:
            # 씬 속성에 저장하던 기존 자막 로직 대신 metadata의 루트에 global_subtitles 리스트 하나로 저장
            meta['global_subtitles'] = global_subtitles
            
        # 글로벌 자막 스타일 저장
        global_subtitle_style = data.get('global_subtitle_style')
        if global_subtitle_style is not None:
            meta['global_subtitle_style'] = global_subtitle_style

        # [v7.3.9] 썰쇼츠 템플릿 상태 저장 - FFmpeg 최종합성과 capcut_exporter 가 읽어가서 동일하게 적용
        # template 필드 포맷: { "id": "sulshorts_basic", "texts": { "title": "...", "caption": "..." } } 또는 null
        if 'template' in (data or {}):
            tpl = data.get('template')
            if tpl and isinstance(tpl, dict) and tpl.get('id'):
                meta['template'] = tpl
            else:
                # null 또는 빈 값이면 템플릿 해제 처리
                meta.pop('template', None)

        with open(meta_path, 'w', encoding='utf-8') as f:
            _json.dump(meta, f, ensure_ascii=False, indent=2)
            
        return jsonify({'success': True, 'saved': len(scenes_data), 'global_subtitles_saved': global_subtitles is not None})
    except Exception as e:
        _log_error(f'[save_editor_scenes] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


# ── [Flow v1.0] 스토리보드만 → 캡컷 내보내기 (음성/영상 합성 건너뛰기) ─────────
@app.route('/api/export_capcut_storyboard_only', methods=['POST'])
def api_export_capcut_storyboard_only():
    """스토리보드 이미지만 캡컷으로 내보내기. 음성/영상 합성 단계 건너뛰고 바로 export.

    Body:
        task_id: 필수. 스토리보드 이미지가 들어있는 task 폴더.
        duration_mode: 'auto' | 'fixed' ([v7.4.6])
            - auto:  씬별 narration 글자수 → 한글 5.5자/초·기타 10자/초로 추정 (TTS 속도 보정)
            - fixed: scene_duration_sec 값을 모든 씬에 동일 적용 (기본/하위호환)
        scene_duration_sec: fixed 모드 또는 auto 모드의 narration-empty 폴백. 기본 3.0.
        tts_speed: ([v7.4.6]) auto 모드 속도 배수. 1.0 기본. 1.2배속이면 추정 길이 1/1.2.

    Returns:
        성공 시 capcut export_to_capcut 동일 결과 (draft_path 포함).

    Note:
        - 모든 이미지 프로바이더 (Gemini/Whisk/Grok/Flow) 가 만든 스토리보드 모두 지원.
        - capcut_exporter 의 image-extend 패치로 사용자가 캡컷에서 이미지 길이 자유 조절 가능.
        - UI5 시점에는 실측 audio_duration 이 없음 (TTS 미실행). auto 는 어디까지나 추정.
    """
    try:
        data = request.json or {}
        task_id = (data.get('task_id') or '').strip()
        # [v7.4.6] mode 파라미터 — 미지정 시 'fixed' 로 폴백 (구버전 클라이언트 호환)
        duration_mode = (data.get('duration_mode') or 'fixed').strip().lower()
        if duration_mode not in ('auto', 'fixed'):
            duration_mode = 'fixed'
        try:
            scene_dur = float(data.get('scene_duration_sec') or 3.0)
        except Exception:
            scene_dur = 3.0
        scene_dur = max(0.5, min(scene_dur, 30.0))  # 0.5초 ~ 30초 사이로 제한
        # [v7.4.6] TTS 속도 — auto 추정공식의 분모 (속도 빠를수록 짧아짐)
        try:
            tts_speed = float(data.get('tts_speed') or 1.0)
        except Exception:
            tts_speed = 1.0
        if tts_speed <= 0.1:
            tts_speed = 1.0

        if not task_id:
            return jsonify({'success': False, 'error': 'task_id가 필요합니다.'}), 400
        task_dir = os.path.join(DATA_DIR, 'static', 'outputs', task_id)
        if not os.path.isdir(task_dir):
            return jsonify({'success': False, 'error': '작업 폴더가 존재하지 않습니다.'}), 404

        # metadata.json 의 각 씬에 duration 채워넣기 (스토리보드만일 때 audio 가 없으니 명시 필요)
        meta_path = os.path.join(task_dir, 'metadata.json')
        meta = {}
        if os.path.isfile(meta_path):
            try:
                with open(meta_path, 'r', encoding='utf-8') as _f:
                    meta = json.load(_f)
            except Exception:
                meta = {}
        if not isinstance(meta, dict):
            meta = {}

        # 씬 파일 스캔 → metadata.json 의 scenes 와 동기화
        scenes_in_meta = meta.get('scenes') or []

        # 파일 시스템에서 scene_*.{png,jpg,jpeg,webp} 직접 스캔 (metadata 미동기화 케이스 대응)
        import re as _re_sob, glob as _glob_sob
        scene_files = []
        for ext in ('png', 'jpg', 'jpeg', 'webp'):
            scene_files.extend(_glob_sob.glob(os.path.join(task_dir, f'scene_*.{ext}')))
        scene_nums = set()
        for fp in scene_files:
            m = _re_sob.match(r'scene_(\d+)\.(?:png|jpg|jpeg|webp)$', os.path.basename(fp), _re_sob.I)
            if m:
                scene_nums.add(int(m.group(1)))
        if not scene_nums:
            return jsonify({'success': False, 'error': '스토리보드 이미지가 없습니다 (scene_*.png/jpg).'}), 404

        sorted_nums = sorted(scene_nums)

        # metadata.scenes 보정: 누락된 씬 채우고, 모든 씬에 duration 설정
        # 키 비교는 0-based vs 1-based 모두 고려.
        # [bugfix] 원본 metadata.json 은 'scene_number' (1-based) 만 들어있는 케이스가 많음.
        #         이전에는 'scene_index' 또는 'index' 만 봐서 narration 매칭 실패 → 빈 문자열 →
        #         _estimate_dur_from_text 가 None 반환 → 모든 씬이 scene_dur(3초) 폴백되는 증상.
        #         scene_number(1-based) 도 수용하고, 모두 빠지면 enumerate 순서를 사용.
        existing_by_idx = {}
        for _i_s, s in enumerate(scenes_in_meta):
            idx = -1
            for _k in ('scene_index', 'index'):  # 0-based 우선
                _v = s.get(_k)
                if _v is not None:
                    try:
                        idx = int(_v)
                        break
                    except (ValueError, TypeError):
                        pass
            if idx < 0:
                # scene_number 는 1-based → 0-based 변환
                _v = s.get('scene_number')
                if _v is not None:
                    try:
                        idx = int(_v) - 1
                    except (ValueError, TypeError):
                        pass
            if idx < 0:
                idx = _i_s  # 최후 폴백: 리스트 순서
            existing_by_idx[idx] = s

        # [v7.4.6] auto 모드 글자수→초 추정 함수
        #   공식: 한글 5.5자/초, 기타(영문/숫자/기호) 10자/초 (templates/video_create_local.html:2341-2348 동일)
        #   TTS 속도 보정 후 [0.5, 30] 범위로 클램프. 빈 텍스트면 None 반환 → 호출부에서 fallback.
        def _estimate_dur_from_text(text):
            t = ''.join(ch for ch in (text or '') if not ch.isspace())
            if not t:
                return None
            korean_n = sum(
                1 for ch in t
                if ('가' <= ch <= '힣')  # 가-힣
                or ('ㄱ' <= ch <= 'ㆎ')  # ㄱ-ㅎ ㅏ-ㅣ
                or ('ᄀ' <= ch <= 'ᇿ')  # 한글 자모
            )
            other_n = len(t) - korean_n
            base = (korean_n / 5.5) + (other_n / 10.0)
            est = base / max(0.1, tts_speed)
            return round(max(0.5, min(30.0, est)), 2)

        rebuilt_scenes = []
        for n in sorted_nums:
            zero_idx = n - 1
            existing = existing_by_idx.get(zero_idx) or existing_by_idx.get(n) or {}
            new_s = dict(existing) if isinstance(existing, dict) else {}
            new_s['scene_index']  = zero_idx
            # [v7.4.6] mode 별 duration 산정 — narration 은 아래에서 비우기 전에 텍스트 추출
            if duration_mode == 'auto':
                _narr = ''
                if isinstance(existing, dict):
                    _narr = (existing.get('narration') or existing.get('tts_narration') or '')
                _est = _estimate_dur_from_text(_narr)
                new_s['duration'] = _est if _est is not None else scene_dur
            else:
                new_s['duration'] = scene_dur                  # fixed: 모든 씬에 동일 duration
            new_s['narration']    = ''                          # 음성 없음 (스토리보드만)
            new_s['tts_narration'] = ''
            new_s['audio_url']    = ''                          # 오디오 참조 제거
            new_s['subtitle_phrases'] = None                    # 자막 없음
            rebuilt_scenes.append(new_s)
        meta['scenes'] = rebuilt_scenes
        meta['storyboard_only'] = True
        # global_subtitles 도 비우기 (스토리보드 모드)
        meta['global_subtitles'] = []

        # [중요] metadata.json 도 백업 → 풀 영상 모드로 다시 진행할 때 narration 손실 방지
        meta_backup = os.path.join(task_dir, 'metadata.json.bak_storyboard')
        meta_was_backed_up = False
        try:
            if os.path.isfile(meta_path):
                import shutil as _shu
                _shu.copy2(meta_path, meta_backup)
                meta_was_backed_up = True
        except Exception as _e:
            _log_error(f'[export_storyboard_only] metadata.json 백업 실패: {_e}', '')

        try:
            with open(meta_path, 'w', encoding='utf-8') as _f:
                json.dump(meta, _f, ensure_ascii=False, indent=2)
        except Exception as _e:
            _log_error(f'[export_storyboard_only] metadata.json 임시 저장 실패: {_e}', '')

        # _full_narration.mp3 가 있으면 임시 rename 으로 export 가 무시하게 함
        full_narr = os.path.join(task_dir, '_full_narration.mp3')
        backup    = os.path.join(task_dir, '_full_narration.mp3.bak_storyboard')
        narr_was_renamed = False
        try:
            if os.path.isfile(full_narr):
                os.rename(full_narr, backup)
                narr_was_renamed = True
        except Exception as _e:
            _log_error(f'[export_storyboard_only] _full_narration.mp3 백업 실패: {_e}', '')

        # capcut export 호출 (자막/오디오 없이 이미지 + duration 만)
        try:
            from capcut_exporter import export_to_capcut
            result = export_to_capcut(
                task_dir,
                project_name=f"TubeUp Storyboard - {task_id[:8]}",
                scene_subtitle_phrases=None,
                global_subtitle_phrases=[],  # 빈 자막
            )
        finally:
            # 백업한 _full_narration.mp3 복원
            if narr_was_renamed:
                try:
                    if os.path.isfile(backup):
                        os.rename(backup, full_narr)
                except Exception as _e_r:
                    _log_error(f'[export_storyboard_only] _full_narration.mp3 복원 실패: {_e_r}', '')
            # 백업한 metadata.json 복원 (원본 narration/duration 등 보존)
            if meta_was_backed_up:
                try:
                    import shutil as _shu2
                    _shu2.copy2(meta_backup, meta_path)
                    os.remove(meta_backup)
                except Exception as _e_mr:
                    _log_error(f'[export_storyboard_only] metadata.json 복원 실패: {_e_mr}', '')

        if result.get('success'):
            # [v7.4.6] mode 별 로그 — auto 는 씬별 duration 분포, fixed 는 균등값
            if duration_mode == 'auto':
                _durs = [round(float(s.get('duration') or 0), 2) for s in rebuilt_scenes]
                _total = round(sum(_durs), 2)
                _log(f"[export_storyboard_only] 성공(auto): {len(rebuilt_scenes)}개 씬, 총 {_total}s, durs={_durs}, tts_speed={tts_speed} → {result.get('draft_path', '')}")
            else:
                _log(f"[export_storyboard_only] 성공(fixed): {len(rebuilt_scenes)}개 씬 ({scene_dur}s/씬) → {result.get('draft_path', '')}")
        else:
            _log_error(f"[export_storyboard_only] 실패: {result.get('message', '')}", '')

        return jsonify(result)

    except Exception as e:
        _log_error(f'[/api/export_capcut_storyboard_only] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/export_capcut', methods=['POST'])
def api_export_capcut():
    """에셋을 CapCut draft로 내보내기"""
    try:
        data = request.json or {}
        task_id = data.get('task_id', '').strip()
        if not task_id:
            return jsonify({'success': False, 'error': 'task_id가 필요합니다.'}), 400

        task_dir = os.path.join(DATA_DIR, 'static', 'outputs', task_id)
        if not os.path.isdir(task_dir):
            return jsonify({'success': False, 'error': '작업 폴더가 존재하지 않습니다.'}), 404

        # 프론트엔드에서 전달된 AI 자막분할 결과 (메모리에만 있고 disk에 없을 수 있음)
        scene_subtitle_phrases  = data.get('scene_subtitle_phrases',  None)
        global_subtitle_phrases = data.get('global_subtitle_phrases', None)  # 절대시간 직접 배치

        from capcut_exporter import export_to_capcut
        result = export_to_capcut(
            task_dir,
            project_name=f"TubeUp - {task_id[:8]}",
            scene_subtitle_phrases=scene_subtitle_phrases,
            global_subtitle_phrases=global_subtitle_phrases,
        )

        if result['success']:
            _log(f"[export_capcut] 성공: {result.get('scene_count', 0)}개 씬 → {result.get('draft_path', '')}")
        else:
            _log_error(f"[export_capcut] 실패: {result.get('message', '')}")

        return jsonify(result)

    except Exception as e:
        _log_error(f'[/api/export_capcut] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/load_task_assets/<task_id>', methods=['GET'])
def api_load_task_assets_local(task_id):
    """이전 작업 에셋 로드 - app.py api_load_task_assets와 동일 로직"""
    import re as _re, json as _json
    try:
        task_dir = os.path.join(DATA_DIR, 'static', 'outputs', task_id)
        _log(f"[load_task_assets] task_dir={task_dir}")
        if not os.path.isdir(task_dir):
            return jsonify({'success': False, 'error': '작업 폴더가 존재하지 않습니다.'}), 404

        task_files = os.listdir(task_dir)

        # 1) metadata.json 우선 로드 (TTS 텍스트, image_prompt 등 포함)
        metadata_path = os.path.join(task_dir, 'metadata.json')
        if os.path.exists(metadata_path):
            try:
                with open(metadata_path, 'r', encoding='utf-8') as mf:
                    metadata = _json.loads(mf.read())
                scenes = metadata.get('scenes', [])
                if scenes:
                    for si, s in enumerate(scenes):
                        s['image'] = s.get('image_url', '')
                        s['audio'] = s.get('audio_url', '')
                        s['video'] = s.get('video_url', '')
                        if not s.get('video_url'):
                            scene_num = s.get('index', si) + 1
                            import re as _re2
                            for fname in task_files:
                                if _re2.match(rf'scene_{scene_num}(_(?:video|grok|kling|clip))?\.(mp4|webm)$', fname):
                                    vid_url = f'/static/outputs/{task_id}/{fname}'
                                    s['video_url'] = vid_url
                                    s['video'] = vid_url
                                    break
                        
                        # ★ timing.json에서 subtitle_phrases 로드하여 워크스페이스에 전달 ★
                        scene_num = s.get('index', si) + 1
                        timing_path = os.path.join(task_dir, f'scene_{scene_num}_timing.json')
                        if os.path.exists(timing_path):
                            try:
                                with open(timing_path, 'r', encoding='utf-8') as tf:
                                    timing_data = _json.load(tf)
                                # ★ 단어 단위 → 읽기 좋은 크기의 구절로 병합 ★
                                phrases = _merge_timing_to_phrases(timing_data, max_chars=12)
                                s['subtitle_phrases'] = phrases
                            except Exception as e:
                                _log(f"[load_task_assets] 타이밍 파싱 실패 (scene_{scene_num}): {e}")
                    _log(f"[load_task_assets] metadata.json에서 {len(scenes)}개 씬 로드")
                    ratio = metadata.get('ratio', '9:16')
                    script_text = metadata.get('script_text', '')
                    tts_provider = metadata.get('tts_provider', 'openai')
                    voice = metadata.get('voice', 'nova')
                    # [v7.3.9] 썰쇼츠 템플릿 상태도 편집기에 복원하도록 응답에 포함
                    template = metadata.get('template')
                    return jsonify({'success': True, 'task_id': task_id, 'scenes': scenes, 'count': len(scenes),
                                    'ratio': ratio, 'script_text': script_text,
                                    'tts_provider': tts_provider, 'voice': voice,
                                    'template': template})
            except Exception as e:
                _log(f"[load_task_assets] metadata.json 파싱 실패: {e}")

        # 2) Fallback: 파일 스캔
        scene_map = {}
        for f in task_files:
            m = _re.match(r'scene_(\d+)\.(png|jpg|jpeg|webp)', f)
            if m:
                n = int(m.group(1))
                scene_map.setdefault(n, {})['image'] = f'/static/outputs/{task_id}/{f}'

            m = _re.match(r'scene_(\d+)\.(wav|mp3|ogg|m4a)', f)
            if m:
                n = int(m.group(1))
                scene_map.setdefault(n, {})['audio'] = f'/static/outputs/{task_id}/{f}'

            m = _re.match(r'scene_(\d+)(?:_(?:video|grok|kling|clip))?\.(mp4|webm)', f)
            if m:
                n = int(m.group(1))
                scene_map.setdefault(n, {})['video'] = f'/static/outputs/{task_id}/{f}'

            m = _re.match(r'scene_(\d+)\.txt', f)
            if m:
                n = int(m.group(1))
                try:
                    with open(os.path.join(task_dir, f), 'r', encoding='utf-8') as tf:
                        scene_map.setdefault(n, {})['narration'] = tf.read().strip()
                except Exception:
                    pass

            m = _re.match(r'scene_(\d+)_timing\.json', f)
            if m:
                n = int(m.group(1))
                if 'narration' not in scene_map.get(n, {}):
                    try:
                        with open(os.path.join(task_dir, f), 'r', encoding='utf-8') as tf:
                            words = _json.loads(tf.read())
                        if isinstance(words, list) and words:
                            nar_text = ' '.join(w.get('text', '') for w in words if w.get('text'))
                            scene_map.setdefault(n, {})['narration'] = nar_text.strip()
                    except Exception:
                        pass

        if not scene_map:
            return jsonify({'success': False, 'error': '씬 파일이 없습니다.'}), 404

        scenes = []
        for num in sorted(scene_map.keys()):
            d = scene_map[num]
            audio = d.get('audio', '')
            scenes.append({
                'scene_number': num,
                'index': len(scenes),
                'image': d.get('image', ''),
                'audio': audio,
                'video': d.get('video', ''),
                'image_url': d.get('image', ''),
                'audio_url': audio,
                'video_url': d.get('video', ''),
                'narration': d.get('narration', ''),
                'image_prompt': '',
                'duration': 3.0,
            })

        _log(f"[load_task_assets] fallback으로 {len(scenes)}개 씬 반환")
        # fallback: 이미지 URL로 ratio 추정 (scene_1.png 파일명 기준)
        fallback_ratio = '9:16'  # 기본값
        for s in scenes:
            img = s.get('image_url', '') or s.get('image', '')
            if img:
                # 파일 크기로 확인하거나, outputs 폴더의 이미지를 직접 열어 확인
                try:
                    from PIL import Image as _PILImage
                    img_path = os.path.join(DATA_DIR, img.lstrip('/'))
                    with _PILImage.open(img_path) as im:
                        w, h = im.size
                        fallback_ratio = '16:9' if w > h else ('1:1' if w == h else '9:16')
                except Exception:
                    pass
                break
        return jsonify({'success': True, 'task_id': task_id, 'scenes': scenes, 'count': len(scenes), 'ratio': fallback_ratio})

    except Exception as e:
        _log_error(f"[load_task_assets] {e}", traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

# ═══════════════════════════════════════════════════════════
# ── GROK 크롬 확장 API ─────────────────────────────────────
# ═══════════════════════════════════════════════════════════

@app.route('/api/grok_ext_status', methods=['GET', 'POST'])
def api_grok_ext_status():
    global grok_ext_alert
    if request.method == 'POST':
        data = request.get_json(silent=True) or {}
        grok_ext_alert = {
            'alert_type': data.get('alert_type', 'none'),
            'message': data.get('message', ''),
            'timestamp': time.time(),
        }
        resp = jsonify({'success': True})
    else:
        resp = jsonify({'success': True, 'alert': grok_ext_alert})
    resp.headers['Access-Control-Allow-Origin'] = '*'
    return resp

@app.route('/api/grok_quota_exceeded', methods=['POST', 'OPTIONS'])
def api_grok_quota_exceeded():
    global grok_ext_alert
    if request.method == 'OPTIONS':
        resp = jsonify({'ok': True})
        resp.headers['Access-Control-Allow-Origin'] = '*'
        resp.headers['Access-Control-Allow-Headers'] = 'Content-Type'
        return resp
    data = request.get_json(silent=True) or {}
    grok_ext_alert = {
        'alert_type': 'quota_exceeded',
        'message': data.get('message', 'Grok 할당량 초과'),
        'timestamp': time.time(),
    }
    resp = jsonify({'success': True})
    resp.headers['Access-Control-Allow-Origin'] = '*'
    return resp

# ── 확장프로그램 자동 리로드 API ──────────────────────────────────────────
def _read_disk_ext_version():
    """[v7.3.4] launcher 가 관리하는 chrome_extension/manifest.json 의 버전 읽기.
    Chrome SW 폴링과 disk 버전을 매번 비교하기 위함 — deadlock 자동 복구의 핵심."""
    try:
        manifest_path = os.path.join(DATA_DIR, 'chrome_extension', 'manifest.json')
        if os.path.exists(manifest_path):
            with open(manifest_path, 'r', encoding='utf-8') as f:
                return (json.load(f).get('version') or '').strip()
    except Exception:
        pass
    return ''

def _ver_tuple(v):
    try:
        return tuple(int(x) for x in str(v).split('.'))
    except Exception:
        return (0, 0, 0)

@app.route('/api/ext_check_reload', methods=['GET'])
def api_ext_check_reload():
    """확장프로그램이 주기적으로 폴링하여 리로드 필요 여부 확인.
    또한 확장이 ?v=<버전> 으로 자신의 버전을 보고 → UI 배지 표시용으로 저장.
    """
    global ext_reload_pending, _grok_ext_version, _grok_ext_version_seen_at
    ver = (request.args.get('v') or '').strip()
    # [v7.3.4 DEBUG] 진단용: v1.6.15 SW 가 이 엔드포인트를 실제로 호출하는지 확인
    _log(f"[ExtUpdate DEBUG] /api/ext_check_reload 호출됨: v={ver!r} UA={(request.headers.get('User-Agent') or '')[:60]}")
    if ver:
        _grok_ext_version = ver
        _grok_ext_version_seen_at = _time.time()
    should_reload = ext_reload_pending
    if ext_reload_pending:
        ext_reload_pending = False

    # [v7.3.4] 서버사이드 버전 비교 — deadlock 영구 차단.
    # 이전: launcher 가 .last_ext_reload_version 에 "리로드 보냈음" 만 기록 → Chrome 잠들어
    #       있어서 신호 못 받았는데도 launcher 는 완료로 간주 → 영원히 deadlock.
    # 현재: 매 SW 폴링마다 ?v=<현재버전> 받아서 disk 와 비교 → 구버전이면 reload 응답.
    #       SW 가 reload 후 새 manifest 로 다시 폴링하면 v==disk 이 되어 자동 종료.
    #       state 파일/in-memory 플래그/타이밍 race 모두 무관.
    if not should_reload and ver:
        disk_ver = _read_disk_ext_version()
        if disk_ver and _ver_tuple(disk_ver) > _ver_tuple(ver):
            should_reload = True
            _log(f"[ExtUpdate] Chrome v{ver} < disk v{disk_ver} → 자동 reload 응답 (deadlock 복구)")

    resp = jsonify({'reload': should_reload})
    resp.headers['Access-Control-Allow-Origin'] = '*'
    return resp

@app.route('/api/ext_version_seen', methods=['GET'])
def api_ext_version_seen():
    """UI 가 폴링하여 확장프로그램 버전 + 연결 상태를 표시.
    - version: 확장이 보고한 최근 버전
    - connected: 60초 이내 보고 있었으면 True
    - last_seen_sec_ago: 마지막 보고로부터 경과 초
    """
    now = _time.time()
    elapsed = (now - _grok_ext_version_seen_at) if _grok_ext_version_seen_at else None
    resp = jsonify({
        'version': _grok_ext_version or '',
        'connected': bool(_grok_ext_version) and (elapsed is not None and elapsed < 60),
        'last_seen_sec_ago': round(elapsed, 1) if elapsed is not None else None,
    })
    resp.headers['Access-Control-Allow-Origin'] = '*'
    return resp

@app.route('/api/ext_reload_trigger', methods=['POST'])
def api_ext_reload_trigger():
    """launcher가 확장프로그램 파일 업데이트 완료 후 호출 → 리로드 플래그 + 알림 메시지 설정."""
    global ext_reload_pending, ext_update_message
    ext_reload_pending = True
    data = request.get_json(silent=True) or {}
    ver = data.get('version', '?')
    ext_update_message = f'크롬 확장프로그램이 v{ver}로 자동 업데이트되었습니다.'
    _log(f"[ExtUpdate] 리로드 트리거 수신 (v{ver})")
    resp = jsonify({'success': True})
    resp.headers['Access-Control-Allow-Origin'] = '*'
    return resp

# ── [v8.0.0-beta] Chrome 확장 설치 도우미 API ──────────────────────────────
# Why: 인스톨러 도입 후 chrome_extension 폴더가 %LOCALAPPDATA% 깊은 자리에 있어
#   사용자가 직접 찾기 어려움. 가이드 페이지에서 클릭 한 번으로 폴더 + Chrome 확장
#   페이지 자동으로 열어 등록 부담 최소화.
def _find_chrome_exe_inline():
    """Chrome 실행파일 경로 검색. launcher._find_chrome_exe 와 동일 로직 (import 의존 회피)."""
    if sys.platform == 'win32':
        candidates = [
            os.path.expandvars(r'%PROGRAMFILES%\Google\Chrome\Application\chrome.exe'),
            os.path.expandvars(r'%PROGRAMFILES(X86)%\Google\Chrome\Application\chrome.exe'),
            os.path.expandvars(r'%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe'),
        ]
    elif sys.platform == 'darwin':
        candidates = [
            '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
            os.path.expanduser('~/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'),
        ]
    else:
        candidates = ['/usr/bin/google-chrome', '/usr/bin/chromium-browser']
    for p in candidates:
        if p and os.path.exists(p):
            return p
    return None


@app.route('/api/ext_install/check_chrome', methods=['GET'])
def api_ext_install_check_chrome():
    """Chrome 설치 여부 확인."""
    exe = _find_chrome_exe_inline()
    return jsonify({'installed': bool(exe), 'path': exe or ''})


@app.route('/api/ext_install/open_folder', methods=['POST'])
def api_ext_install_open_folder():
    """Explorer 로 chrome_extension 폴더 자체를 선택 상태로 보여줌.
    [bugfix] 이전엔 폴더를 통째 열어 내용물이 펼쳐졌는데, Chrome 의 "압축해제된 확장 로드"
        다이얼로그는 폴더 자체를 선택해야 함 → 부모 폴더를 열고 chrome_extension 폴더 아이콘이
        선택된 상태(파란색 highlight)로 표시되게 하면 사용자가 path 를 직관적으로 인식 가능.
    """
    ext_dir = os.path.join(DATA_DIR, 'chrome_extension')
    if not os.path.isdir(ext_dir):
        return jsonify({'success': False, 'error': f'확장프로그램 폴더 없음: {ext_dir}'}), 404
    try:
        import subprocess as _sp
        if sys.platform == 'win32':
            # /select 플래그: 부모 폴더 열고 지정 항목 선택 (highlight)
            _sp.Popen(f'explorer.exe /select,"{ext_dir}"')
        elif sys.platform == 'darwin':
            _sp.Popen(['open', '-R', ext_dir])  # -R: Reveal in Finder
        else:
            # Linux: 부모 폴더만 열기 (xdg-open 은 select 플래그 없음)
            _sp.Popen(['xdg-open', os.path.dirname(ext_dir)])
        return jsonify({'success': True, 'path': ext_dir})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/ext_install/open_chrome_extensions', methods=['POST'])
def api_ext_install_open_chrome_extensions():
    """Chrome 으로 chrome://extensions/ 자동 열기 (Chrome 안 켜져 있으면 켜짐)."""
    chrome = _find_chrome_exe_inline()
    if not chrome:
        return jsonify({
            'success': False,
            'error': 'Chrome 이 설치되어 있지 않습니다. Chrome 을 먼저 설치해주세요.',
            'chrome_download_url': 'https://www.google.com/chrome/'
        }), 404
    try:
        import subprocess as _sp
        if sys.platform == 'win32':
            DETACHED_PROCESS = 0x00000008
            CREATE_NO_WINDOW = 0x08000000
            _sp.Popen([chrome, 'chrome://extensions/'],
                      creationflags=DETACHED_PROCESS | CREATE_NO_WINDOW,
                      close_fds=True)
        else:
            _sp.Popen([chrome, 'chrome://extensions/'], start_new_session=True)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/ext-install-guide', methods=['GET'])
def ext_install_guide_page():
    """Chrome 확장 설치 도우미 페이지 — 폴더 자동 열기 + Chrome 확장 페이지 자동 열기."""
    return render_template('ext_install_guide_local.html')


def _get_launcher_module():
    """launcher 모듈 반환 (sys.modules 통해 — circular import 회피)."""
    import sys as _sys
    for _name in ('__main__', 'launcher', 'local_app.launcher'):
        _mod = _sys.modules.get(_name)
        if _mod and hasattr(_mod, '_pending_update_info'):
            return _mod
    return None


@app.route('/api/local/legacy_exe_pending', methods=['GET'])
def api_local_legacy_exe_pending():
    """[v7.8.3] 옛 EXE 정리 후보 정보 — 메인 페이지 모달용."""
    try:
        launcher_mod = _get_launcher_module()
        if not launcher_mod:
            return jsonify({'pending': False})
        info = getattr(launcher_mod, '_pending_legacy_exe_cleanup', None)
        return jsonify({
            'pending': info is not None,
            'info': info,
        })
    except Exception as e:
        return jsonify({'pending': False, 'error': str(e)})


@app.route('/api/local/trigger_legacy_exe_cleanup', methods=['POST'])
def api_local_trigger_legacy_exe_cleanup():
    """[v7.8.3] 사용자 동의 시 옛 EXE 만 삭제 (옆 폴더 / 작업물 절대 안 건드림)."""
    try:
        launcher_mod = _get_launcher_module()
        if not launcher_mod or not hasattr(launcher_mod, '_trigger_legacy_exe_cleanup'):
            return jsonify({'success': False, 'error': 'function not found'}), 500
        ok = launcher_mod._trigger_legacy_exe_cleanup()
        return jsonify({'success': bool(ok)})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/local/migration_pending', methods=['GET'])
def api_local_migration_pending():
    """[v7.8.1] launcher 의 _pending_migration_info 노출 — 메인 페이지 마이그레이션 모달용."""
    try:
        launcher_mod = _get_launcher_module()
        if not launcher_mod:
            return jsonify({'pending': False, 'error': 'launcher module not found'})
        info = getattr(launcher_mod, '_pending_migration_info', None)
        in_progress = getattr(launcher_mod, '_migration_in_progress', False)
        return jsonify({
            'pending': info is not None,
            'info': info,
            'in_progress': in_progress,
        })
    except Exception as e:
        return jsonify({'pending': False, 'error': str(e)})


@app.route('/api/local/trigger_migration', methods=['POST'])
def api_local_trigger_migration():
    """[v7.8.1] 사용자 동의 시 옛 DATA_DIR → 표준 자리 robocopy /MOVE 트리거."""
    try:
        launcher_mod = _get_launcher_module()
        if not launcher_mod or not hasattr(launcher_mod, '_trigger_data_migration'):
            return jsonify({'success': False, 'error': 'function not found'}), 500
        ok = launcher_mod._trigger_data_migration()
        return jsonify({'success': bool(ok)})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/local/migration_progress', methods=['GET'])
def api_local_migration_progress():
    """[v7.8.1] 마이그레이션 진행률 (모달 폴링용)."""
    try:
        launcher_mod = _get_launcher_module()
        if not launcher_mod:
            return jsonify({'percent': 0, 'current_step': '', 'done': False, 'error': 'launcher not found'})
        progress = getattr(launcher_mod, '_migration_progress', {'percent': 0, 'current_step': '', 'done': False, 'error': None})
        return jsonify(progress)
    except Exception as e:
        return jsonify({'percent': 0, 'error': str(e)})


@app.route('/api/local/update_pending', methods=['GET'])
def api_local_update_pending():
    """[v7.7.2] launcher 의 _pending_update_info 노출 — 메인 페이지 HTML 모달용."""
    try:
        import sys as _sys
        launcher_mod = None
        for _name in ('__main__', 'launcher', 'local_app.launcher'):
            _mod = _sys.modules.get(_name)
            if _mod and hasattr(_mod, '_pending_update_info'):
                launcher_mod = _mod
                break
        if not launcher_mod:
            return jsonify({'pending': False, 'error': 'launcher module not found'})
        info = getattr(launcher_mod, '_pending_update_info', None)
        in_progress = getattr(launcher_mod, '_update_in_progress', False)
        return jsonify({
            'pending': info is not None,
            'info': info,
            'in_progress': in_progress,
        })
    except Exception as e:
        return jsonify({'pending': False, 'error': str(e)})


@app.route('/api/local/trigger_update', methods=['POST'])
def api_local_trigger_update():
    """[v7.7.2] HTML 모달에서 "지금 업데이트" 클릭 시 호출 — silent install 트리거."""
    try:
        import sys as _sys
        launcher_mod = None
        for _name in ('__main__', 'launcher', 'local_app.launcher'):
            _mod = _sys.modules.get(_name)
            if _mod and hasattr(_mod, '_trigger_installer_update'):
                launcher_mod = _mod
                break
        if not launcher_mod:
            return jsonify({'success': False, 'error': 'launcher module not found'}), 500
        ok = launcher_mod._trigger_installer_update()
        return jsonify({'success': bool(ok)})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/open_data_folder', methods=['POST'])
def api_open_data_folder():
    """[v8.0.0-beta] DATA_DIR (작업물 부모 폴더) 열기.
    Why: 인스톨러 도입 후 데이터 폴더가 %LOCALAPPDATA%\\TubeUp\\ 또는 사용자 휴리스틱 위치라
         사용자가 직접 찾기 어려움. 메인 페이지 버튼 한 번 클릭으로 작업물 전체 부모(완성물,
         static/outputs/<task>/, 그록영상결과물 등)를 Explorer 로 자동 열기.
    """
    try:
        _open_folder_native(DATA_DIR)
        return jsonify({'success': True, 'folder': DATA_DIR})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/ext_install/open_guide_in_browser', methods=['POST'])
def api_ext_install_open_guide_in_browser():
    """가이드 페이지를 OS 기본 브라우저(Chrome 또는 사용자 기본) 새 탭으로 열기.
    Why: pywebview(영상생성기 창) 안에서 가이드를 보면 → STEP 2 의 chrome://extensions/
         은 같은 Chrome 인스턴스에 새 탭으로 가야 자연스러움. 외부 브라우저에서 가이드를
         보는 게 클립보드 붙여넣기도 같은 Chrome 안에서 처리되어 흐름이 깔끔함.
    """
    import webbrowser
    url = f"http://{request.host}/ext-install-guide"
    try:
        webbrowser.open(url, new=2)  # new=2: 새 탭
        return jsonify({'success': True, 'url': url})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/ext_wake', methods=['GET'])
def ext_wake():
    # [v7.3.4 진단] Chrome 이 이 페이지를 실제로 가져갔는지 증명 (로그 없으면 chrome.exe 호출 자체 실패).
    _log(f"[ExtUpdate DEBUG] /ext_wake 페이지 요청 수신 UA={(request.headers.get('User-Agent') or '')[:80]}")
    """[v7.3.4] Chrome 확장 service worker 강제 wake 페이지.

    배경: Chrome memory-saver 가 확장 SW 를 kill 하면 alarm 이 안 울려서
    /api/ext_check_reload 폴링이 중단됨 → 로컬앱이 "확장 미연결" 로 표시되고
    자동 업데이트 신호도 못 받음. launcher 가 grok.com 탭을 열어봤자
    기존 manifest 에 grok.com matches 가 없어서 bridge.js 주입 안 됨 → SW wake 실패.

    해결: launcher 가 chrome.exe 로 이 페이지를 열면 127.0.0.1 매치로 bridge.js
    주입 → window.postMessage 로 SW 에 sendMessage → SW wake → IIFE 가 바로
    /api/ext_check_reload 호출 → disk_ver > chrome_ver 이면 reload 응답 → 자동 업데이트.
    2초 후 자동 창닫힘 (UX 방해 최소).
    """
    html = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Tube-Up 확장 연결</title>
<style>body{font-family:system-ui,sans-serif;padding:24px;background:#0f172a;color:#e2e8f0;}</style>
</head><body>
<h3>Tube-Up 확장 프로그램 연결 중...</h3>
<p>잠시 후 이 창은 자동으로 닫힙니다.</p>
<script>
function _wake(){
  window.postMessage({target:'tube-up-extension',message:{type:'ext_wake'},id:'wake-'+Date.now()},'*');
}
// bridge.js 는 document_idle 에 주입되므로 여러 번 시도 (race 방지)
_wake();
setTimeout(_wake,200);
setTimeout(_wake,600);
setTimeout(_wake,1200);
setTimeout(function(){try{window.close();}catch(e){}},2000);
</script></body></html>"""
    return html, 200, {'Content-Type': 'text/html; charset=utf-8'}


@app.route('/api/ext_update_notice', methods=['GET'])
def api_ext_update_notice():
    """로컬앱 UI가 폴링하여 확장프로그램 업데이트 알림을 표시."""
    global ext_update_message
    msg = ext_update_message
    if msg:
        ext_update_message = ''  # 한 번 읽으면 리셋
    resp = jsonify({'message': msg})
    resp.headers['Access-Control-Allow-Origin'] = '*'
    return resp

@app.route('/api/grok_ext_queue', methods=['GET'])
def api_grok_ext_queue():
    global _grok_ext_last_poll
    _grok_ext_last_poll = _time.time()  # 확장프로그램이 폴링 → 활성 상태 기록
    resp = jsonify({'success': True, 'queue': grok_ext_queue_store, 'stop': grok_ext_stop_flag})
    resp.headers['Access-Control-Allow-Origin'] = '*'
    return resp

@app.route('/api/grok_ext_active', methods=['GET'])
def api_grok_ext_active():
    """확장프로그램 활성 여부 확인 - Grok 영상 생성 전 체크용.
    확장프로그램이 최근 15초 이내에 폴링했으면 active=True."""
    elapsed = _time.time() - _grok_ext_last_poll
    active = elapsed < 15
    return jsonify({'active': active, 'last_poll_sec_ago': round(elapsed, 1)})

@app.route('/api/grok_ext_queue_done', methods=['POST'])
def api_grok_ext_queue_done():
    data = request.get_json() or {}
    task_id = data.get('task_id', '')
    scene_number = str(data.get('scene_number', ''))
    grok_ext_queue_store[:] = [
        item for item in grok_ext_queue_store
        if not (item.get('task_id') == task_id and
                str(item.get('scene_number')) == scene_number and
                item.get('status') == 'done')
    ]
    _report_gemini_use_to_cloud()  # 환불 체크용 카운터 증가
    return jsonify({'success': True})

@app.route('/api/grok_ext_should_stop', methods=['GET'])

def api_grok_ext_should_stop():
    resp = jsonify({'stop': grok_ext_stop_flag})
    resp.headers['Access-Control-Allow-Origin'] = '*'
    return resp

@app.route('/api/grok_ext_upload', methods=['POST', 'OPTIONS'])
def api_grok_ext_upload():
    if request.method == 'OPTIONS':
        resp = jsonify({'status': 'ok'})
        resp.headers['Access-Control-Allow-Origin'] = '*'
        resp.headers['Access-Control-Allow-Methods'] = 'POST, OPTIONS'
        resp.headers['Access-Control-Allow-Headers'] = 'Content-Type'
        return resp
    try:
        video_file = request.files.get('video')
        task_id = request.form.get('task_id', '')
        scene_number = request.form.get('scene_number', '')
        _log(f"[grok_ext_upload] 수신: task_id={task_id!r}, scene={scene_number!r}, file={video_file.filename if video_file else None}")
        if not video_file:
            return jsonify({'success': False, 'error': '파일이 없습니다.'}), 400

        task_dir = os.path.join(DATA_DIR, 'static', 'outputs', task_id or f'grok_{uuid.uuid4().hex[:8]}')
        os.makedirs(task_dir, exist_ok=True)
        filename = f"scene_{scene_number}_grok.mp4" if scene_number else f"grok_{int(time.time())}.mp4"
        save_path = os.path.join(task_dir, filename)
        video_file.save(save_path)
        file_size = os.path.getsize(save_path)
        import time as _tc
        file_url = f"/static/outputs/{os.path.basename(task_dir)}/{filename}?t={int(_tc.time())}"
        base_url = f"/static/outputs/{os.path.basename(task_dir)}/{filename}"
        _log(f"[grok_ext_upload] 저장 완료: {save_path} ({file_size:,} bytes) → {file_url}")

        # [v7.3.9] Grok 영상을 task ratio(9:16/16:9)에 맞춰 ffmpeg 재인코딩(scale+crop).
        #   이유: Grok 은 종종 3:4·5:9 등 타겟 비율과 어긋난 해상도로 반환 →
        #         CapCut 내보내기 시 캔버스(1080x1920)에 원본 크기 그대로 배치되어 좌우 검은 공백.
        #         Gemini/Whisk 이미지 경로는 이미 _resize_and_crop 으로 타겟 해상도 보장.
        #         scale=increase + crop 로 cover 효과 (중앙 기준 채움).
        try:
            _target_ratio = '9:16'
            _prog_path = os.path.join(task_dir, 'progress.json')
            if os.path.exists(_prog_path):
                try:
                    with open(_prog_path, 'r', encoding='utf-8') as _pf:
                        _prog_json = json.load(_pf)
                    _target_ratio = (_prog_json.get('settings') or {}).get('ratio') or '9:16'
                except Exception:
                    pass
            if _target_ratio == '16:9':
                _tw, _th = 1920, 1080
            elif _target_ratio == '1:1':
                _tw, _th = 1080, 1080
            else:
                _tw, _th = 1080, 1920

            # 현재 크기 확인 — 이미 타겟이면 재인코딩 스킵
            import subprocess as _sp_g, re as _re_g
            import imageio_ffmpeg as _ioff_g
            _ffmpeg_bin = _ioff_g.get_ffmpeg_exe()
            _creationflags = 0
            if sys.platform == 'win32':
                _creationflags = getattr(_sp_g, 'CREATE_NO_WINDOW', 0)
            _probe = _sp_g.run(
                [_ffmpeg_bin, '-i', save_path],
                stdout=_sp_g.PIPE, stderr=_sp_g.PIPE, timeout=10,
                creationflags=_creationflags
            )
            _out = _probe.stderr.decode('utf-8', errors='replace')
            _m = _re_g.search(r'Video:.*?,\s*(\d+)x(\d+)', _out)
            _sw, _sh = (int(_m.group(1)), int(_m.group(2))) if _m else (0, 0)
            if _sw and _sh and (_sw != _tw or _sh != _th):
                _tmp_path = save_path + '.resized.mp4'
                _vf = (
                    f"scale={_tw}:{_th}:force_original_aspect_ratio=increase,"
                    f"crop={_tw}:{_th}"
                )
                _enc = _sp_g.run(
                    [_ffmpeg_bin, '-y', '-i', save_path,
                     '-vf', _vf,
                     '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20',
                     '-c:a', 'copy',
                     '-movflags', '+faststart',
                     _tmp_path],
                    stdout=_sp_g.PIPE, stderr=_sp_g.PIPE, timeout=120,
                    creationflags=_creationflags
                )
                if _enc.returncode == 0 and os.path.exists(_tmp_path) and os.path.getsize(_tmp_path) > 1024:
                    try:
                        os.replace(_tmp_path, save_path)
                        file_size = os.path.getsize(save_path)
                        _log(f"[grok_ext_upload] resize+crop {_sw}x{_sh} → {_tw}x{_th} (ratio={_target_ratio})")
                    except Exception as _rerr:
                        _log_error(f"[grok_ext_upload] 파일 교체 실패(원본 유지): {_rerr}", '')
                        try: os.remove(_tmp_path)
                        except Exception: pass
                else:
                    _log_error(f"[grok_ext_upload] ffmpeg 재인코딩 실패(원본 유지): rc={_enc.returncode}", _enc.stderr.decode('utf-8', errors='replace')[:500])
                    try:
                        if os.path.exists(_tmp_path): os.remove(_tmp_path)
                    except Exception: pass
        except Exception as _vrerr:
            _log_error(f"[grok_ext_upload] 비디오 resize 전체 예외(원본 유지): {_vrerr}", '')

        # ★ metadata.json의 video_url 업데이트 (에디터/렌더링 반영)
        try:
            meta_path = os.path.join(task_dir, 'metadata.json')
            if os.path.exists(meta_path):
                import json as _meta_json
                with open(meta_path, 'r', encoding='utf-8') as mf:
                    meta_data = _meta_json.load(mf)
                scenes_meta = meta_data.get('scenes', [])
                for s_meta in scenes_meta:
                    if str(s_meta.get('index', -1)) == str(int(scene_number) - 1):
                        s_meta['video_url'] = base_url
                        break
                with open(meta_path, 'w', encoding='utf-8') as mf:
                    _meta_json.dump(meta_data, mf, ensure_ascii=False, indent=2)
                _log(f"[grok_ext_upload] metadata.json video_url 업데이트 완료 (scene_{scene_number})")
        except Exception as meta_err:
            _log(f"[grok_ext_upload] metadata.json 업데이트 실패(무시): {meta_err}")

        matched = False
        for item in grok_ext_queue_store:
            if item.get('task_id') == task_id and str(item.get('scene_number')) == str(scene_number):
                item['status'] = 'done'
                item['video_url'] = file_url
                item['video_local_path'] = save_path  # standalone monitor가 파일 복사에 사용
                item['done_at'] = time.time()
                matched = True
                _log(f"[grok_ext_upload] 큐 업데이트 완료: task={task_id}, scene={scene_number}")
                break
        if not matched:
            _log(f"[grok_ext_upload] ⚠️ 큐 아이템 매칭 실패: task_id={task_id!r}, scene={scene_number!r}, 큐={[{i.get('task_id'),i.get('scene_number')} for i in grok_ext_queue_store]}")

        resp = jsonify({'success': True, 'url': file_url})
        resp.headers['Access-Control-Allow-Origin'] = '*'
        return resp
    except Exception as e:
        _log_error(f"[grok_ext_upload] {e}", traceback.format_exc())
        resp = jsonify({'success': False, 'error': str(e)})
        resp.headers['Access-Control-Allow-Origin'] = '*'
        return resp, 500

# ═══════════════════════════════════════════════════════════
# [v1.5.27 Step B] Grok 이미지 업로드 엔드포인트
# 확장이 생성한 data:image/jpeg;base64,... URL 을 받아서
# static/outputs/{task_id}/scene_{N}.jpg 로 저장 + metadata.json image_url 업데이트
# ═══════════════════════════════════════════════════════════
@app.route('/api/grok_ext_image_upload', methods=['POST', 'OPTIONS'])
def api_grok_ext_image_upload():
    if request.method == 'OPTIONS':
        resp = jsonify({'status': 'ok'})
        resp.headers['Access-Control-Allow-Origin'] = '*'
        resp.headers['Access-Control-Allow-Methods'] = 'POST, OPTIONS'
        resp.headers['Access-Control-Allow-Headers'] = 'Content-Type'
        return resp
    try:
        import base64 as _b64, time as _tc
        data = request.get_json(silent=True) or {}
        task_id = str(data.get('task_id', '')).strip()
        scene_number = str(data.get('scene_number', '')).strip()
        data_url = data.get('data_url', '') or ''
        _log(f"[grok_ext_image_upload] 수신: task_id={task_id!r}, scene={scene_number!r}, data_url_len={len(data_url)}")

        if not data_url or not data_url.startswith('data:image'):
            return jsonify({'success': False, 'error': 'data_url 이 올바르지 않음'}), 400
        # "data:image/jpeg;base64,...." → 헤더 + payload 분리
        comma = data_url.find(',')
        if comma < 0:
            return jsonify({'success': False, 'error': 'data_url 포맷 이상'}), 400
        header = data_url[:comma]
        b64_payload = data_url[comma + 1:]
        # MIME 에서 확장자 추출 (jpeg/png/webp)
        ext = 'jpg'
        if 'png' in header: ext = 'png'
        elif 'webp' in header: ext = 'webp'
        try:
            img_bytes = _b64.b64decode(b64_payload)
        except Exception as be:
            return jsonify({'success': False, 'error': 'base64 decode 실패: ' + str(be)}), 400

        task_dir = os.path.join(DATA_DIR, 'static', 'outputs', task_id or f'grok_img_{uuid.uuid4().hex[:8]}')
        os.makedirs(task_dir, exist_ok=True)
        filename = f"scene_{scene_number}.{ext}" if scene_number else f"grok_{int(time.time())}.{ext}"
        save_path = os.path.join(task_dir, filename)
        with open(save_path, 'wb') as f:
            f.write(img_bytes)
        file_size = os.path.getsize(save_path)
        file_url = f"/static/outputs/{os.path.basename(task_dir)}/{filename}?t={int(_tc.time())}"
        base_url = f"/static/outputs/{os.path.basename(task_dir)}/{filename}"
        _log(f"[grok_ext_image_upload] 저장: {save_path} ({file_size:,}B) → {file_url}")

        # [v7.3.9] Grok 이미지를 task ratio(9:16/16:9)에 맞춰 resize+crop.
        #   이유: Grok 은 종종 3:4 등 9:16 과 어긋난 비율로 반환 → CapCut 으로 내보내면
        #         좌우(또는 상하) 검은 공백 발생. Gemini/Whisk 경로는 이미 _resize_and_crop 적용됨.
        #         Grok 만 원본 크기 그대로 저장되어 일관성 깨짐.
        try:
            _target_ratio = '9:16'
            # [v7.6.7] 썸네일 task (thumb_xxx) 는 항상 16:9.
            #   사고: 2026-05-08 — 썸네일 폴더엔 progress.json 없어서 default 9:16 적용 →
            #         그록이 정확히 16:9 (1280×720) 만들어 보냈는데 백엔드가 1080×1920 으로 강제 crop+resize →
            #         scene_1.jpg = 9:16, bg.png(fit-to-canvas) 도 9:16 박힌 16:9 캔버스 → 작은 가로 + 블러배경 사고.
            #   처방: thumb_ 로 시작하는 task 는 16:9 강제. 다른 케이스(스토리보드 등)는 progress.json 그대로 사용.
            if task_id and task_id.startswith('thumb_'):
                _target_ratio = '16:9'
            else:
                _prog_path = os.path.join(task_dir, 'progress.json')
                if os.path.exists(_prog_path):
                    try:
                        with open(_prog_path, 'r', encoding='utf-8') as _pf:
                            _prog_json = json.load(_pf)
                        _target_ratio = (_prog_json.get('settings') or {}).get('ratio') or '9:16'
                    except Exception:
                        pass
            if _target_ratio == '16:9':
                _tw, _th = 1920, 1080
            elif _target_ratio == '1:1':
                _tw, _th = 1080, 1080
            else:
                _tw, _th = 1080, 1920
            from PIL import Image as _PIL
            import io as _io_grok
            _gi = _PIL.open(_io_grok.BytesIO(img_bytes))
            _sw, _sh = _gi.size
            if _sw != _tw or _sh != _th:
                _wr = _sw / _sh
                _tr = _tw / _th
                if _wr > _tr:
                    _nh = _th; _nw = int(round(_nh * _wr))
                else:
                    _nw = _tw; _nh = int(round(_nw / _wr))
                _gi = _gi.resize((_nw, _nh), _PIL.LANCZOS)
                _lf = (_nw - _tw) // 2; _tp = (_nh - _th) // 2
                _gi = _gi.crop((_lf, _tp, _lf + _tw, _tp + _th))
                # RGBA→RGB (JPEG 저장 호환)
                if _gi.mode in ('RGBA', 'LA', 'P') and ext in ('jpg', 'jpeg'):
                    _gi = _gi.convert('RGB')
                _gi.save(save_path)
                file_size = os.path.getsize(save_path)
                _log(f"[grok_ext_image_upload] resize+crop {_sw}x{_sh} → {_tw}x{_th} (ratio={_target_ratio})")
        except Exception as _rcerr:
            _log_error(f"[grok_ext_image_upload] resize+crop 실패(원본 유지): {_rcerr}", '')

        # metadata.json image_url 업데이트 (에디터/렌더링 반영)
        try:
            meta_path = os.path.join(task_dir, 'metadata.json')
            if os.path.exists(meta_path):
                import json as _mj
                with open(meta_path, 'r', encoding='utf-8') as mf:
                    meta_data = _mj.load(mf)
                for s_meta in meta_data.get('scenes', []):
                    if str(s_meta.get('index', -1)) == str(int(scene_number) - 1):
                        s_meta['image_url'] = base_url
                        break
                with open(meta_path, 'w', encoding='utf-8') as mf:
                    _mj.dump(meta_data, mf, ensure_ascii=False, indent=2)
                _log(f"[grok_ext_image_upload] metadata.json image_url 업데이트 (scene_{scene_number})")
        except Exception as mx:
            _log(f"[grok_ext_image_upload] metadata 업데이트 실패(무시): {mx}")

        resp = jsonify({'success': True, 'url': file_url, 'size': file_size})
        resp.headers['Access-Control-Allow-Origin'] = '*'
        return resp
    except Exception as e:
        _log_error(f"[grok_ext_image_upload] {e}", traceback.format_exc())
        resp = jsonify({'success': False, 'error': str(e)})
        resp.headers['Access-Control-Allow-Origin'] = '*'
        return resp, 500


# ═══════════════════════════════════════════════════════════
# [Step D v4.6.0] Grok 이미지 생성 큐 엔드포인트
# 흐름: 백엔드 enqueue → 확장이 주기적으로 /queue 폴링 → 생성+업로드 후 /done POST
# ═══════════════════════════════════════════════════════════

@app.route('/api/grok_ext_image_enqueue', methods=['POST', 'OPTIONS'])
def api_grok_ext_image_enqueue():
    """로컬앱 → 확장 이미지 큐에 작업 추가. 반환: task_key (task_id|scene_number)."""
    if request.method == 'OPTIONS':
        resp = jsonify({'ok': True})
        resp.headers['Access-Control-Allow-Origin'] = '*'
        return resp
    try:
        data = request.get_json(silent=True) or {}
        task_id = str(data.get('task_id', '')).strip()
        scene_number = str(data.get('scene_number', '')).strip()
        prompt = str(data.get('prompt', '')).strip()
        ratio = str(data.get('ratio', '9:16')).strip() or '9:16'
        image_ref_base64 = data.get('image_ref_base64') or None  # 옵션: 캐릭터 레퍼런스
        image_ref_name = data.get('image_ref_name') or None
        image_ref_type = data.get('image_ref_type') or None
        if not task_id or not scene_number or not prompt:
            return jsonify({'success': False, 'error': 'task_id/scene_number/prompt 필수'}), 400

        task_key = f"{task_id}|{scene_number}"
        with _grok_ext_image_lock:
            # 동일 key 있으면 기존 것 덮어쓰기 (재시도 케이스)
            grok_ext_image_queue_store[:] = [
                t for t in grok_ext_image_queue_store if t.get('key') != task_key
            ]
            grok_ext_image_queue_store.append({
                'key': task_key,
                'task_id': task_id,
                'scene_number': scene_number,
                'prompt': prompt,
                'ratio': ratio,
                'image_ref_base64': image_ref_base64,
                'image_ref_name': image_ref_name,
                'image_ref_type': image_ref_type,
                'status': 'pending',
                'enqueued_at': time.time(),
            })
        _log(f"[grok_img_queue] enqueue: {task_key} prompt={prompt[:40]!r} ratio={ratio}")
        resp = jsonify({'success': True, 'task_key': task_key})
        resp.headers['Access-Control-Allow-Origin'] = '*'
        return resp
    except Exception as e:
        _log_error(f"[grok_img_queue] enqueue 실패: {e}")
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/grok_ext_image_queue_get', methods=['GET'])
def api_grok_ext_image_queue_get():
    """확장이 폴링 — pending 태스크 반환."""
    global _grok_ext_last_poll
    _grok_ext_last_poll = time.time()  # [v4.6.2] 활성 여부 체크에 사용
    with _grok_ext_image_lock:
        pending = [t for t in grok_ext_image_queue_store if t.get('status') == 'pending']
    resp = jsonify({'success': True, 'queue': pending})
    resp.headers['Access-Control-Allow-Origin'] = '*'
    return resp

@app.route('/api/grok_ext_image_task_done', methods=['POST', 'OPTIONS'])
def api_grok_ext_image_task_done():
    """확장이 생성+업로드 완료 후 호출 — 큐 상태 업데이트."""
    if request.method == 'OPTIONS':
        resp = jsonify({'ok': True})
        resp.headers['Access-Control-Allow-Origin'] = '*'
        return resp
    try:
        data = request.get_json(silent=True) or {}
        task_key = str(data.get('task_key', '')).strip()
        image_url = data.get('image_url')
        error = data.get('error')
        with _grok_ext_image_lock:
            for t in grok_ext_image_queue_store:
                if t.get('key') == task_key:
                    t['status'] = 'done' if image_url else 'error'
                    t['image_url'] = image_url
                    t['error'] = error
                    t['done_at'] = time.time()
                    _log(f"[grok_img_queue] done: {task_key} url={image_url}")
                    break
        resp = jsonify({'success': True})
        resp.headers['Access-Control-Allow-Origin'] = '*'
        return resp
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/grok_ext_image_task_status', methods=['GET'])
def api_grok_ext_image_task_status():
    """frontend/backend 가 특정 task_key 의 상태 확인."""
    task_key = request.args.get('task_key', '')
    with _grok_ext_image_lock:
        for t in grok_ext_image_queue_store:
            if t.get('key') == task_key:
                resp = jsonify({
                    'success': True,
                    'status': t.get('status'),
                    'image_url': t.get('image_url'),
                    'error': t.get('error'),
                })
                resp.headers['Access-Control-Allow-Origin'] = '*'
                return resp
    resp = jsonify({'success': False, 'error': 'task not found'})
    resp.headers['Access-Control-Allow-Origin'] = '*'
    return resp, 404


def _bring_chrome_to_front():
    """Chrome 창을 pywebview 위로 가져오기.
    Windows: win32 API (EnumWindows + SetForegroundWindow)
    [mac] macOS: AppleScript 다단 시도
      1) System Events frontmost 설정 (가장 강력 — 일부 케이스 무시될 수 있음)
      2) Chrome activate + 모든 윈도우 raise
      3) `open -a Google Chrome` (macOS 표준 활성화)
      ※ macOS 는 Mojave 이후 focus stealing 방지로 100% 보장은 어렵고, 사용자가
        Cmd+Tab 으로 전환해야 하는 경우도 있음. 동시 호출로 성공률 최대화.
    """
    if sys.platform == 'darwin':
        try:
            import subprocess as _sp_mac
            _script = (
                'tell application "Google Chrome"\n'
                '  activate\n'
                '  reopen\n'  # 윈도우가 minimize 돼있으면 띄움
                '  if (count of windows) > 0 then set index of window 1 to 1\n'
                'end tell\n'
                'tell application "System Events"\n'
                '  set frontmost of process "Google Chrome" to true\n'
                'end tell'
            )
            _sp_mac.run(
                ['osascript', '-'], input=_script, text=True,
                check=False, timeout=5,
                stdout=_sp_mac.DEVNULL, stderr=_sp_mac.DEVNULL,
            )
            # 폴백: open -a (macOS 표준)
            _sp_mac.run(
                ['open', '-a', 'Google Chrome'],
                check=False, timeout=3,
                stdout=_sp_mac.DEVNULL, stderr=_sp_mac.DEVNULL,
            )
            _log('[grok_ext] Chrome 창 앞으로 이동 (macOS osascript + open)')
        except Exception as _e:
            _log(f'[grok_ext] Chrome 창 앞으로 이동 실패 (mac): {_e}')
        return
    if sys.platform != 'win32':
        return  # Linux 등은 미지원
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        EnumWindows = user32.EnumWindows
        GetWindowTextW = user32.GetWindowTextW
        IsWindowVisible = user32.IsWindowVisible
        SetForegroundWindow = user32.SetForegroundWindow
        ShowWindow = user32.ShowWindow
        SW_RESTORE = 9
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        _found = []
        def _enum_cb(hwnd, _):
            if IsWindowVisible(hwnd):
                buf = ctypes.create_unicode_buffer(256)
                GetWindowTextW(hwnd, buf, 256)
                title = buf.value
                if 'grok' in title.lower() or ('chrome' in title.lower() and 'grok' in title.lower()):
                    _found.append(hwnd)
            return True
        EnumWindows(WNDENUMPROC(_enum_cb), 0)
        if _found:
            hwnd = _found[0]
            ShowWindow(hwnd, SW_RESTORE)
            SetForegroundWindow(hwnd)
            _log(f'[grok_ext] Chrome 창 앞으로 이동: hwnd={hwnd}')
    except Exception as _e:
        _log(f'[grok_ext] Chrome 창 앞으로 이동 실패: {_e}')

@app.route('/api/grok_ext_enqueue', methods=['POST'])
def api_grok_ext_enqueue():
    try:
        global grok_ext_stop_flag
        data = request.get_json()
        items = data.get('items', [])
        grok_ext_stop_flag = False
        for item in items:
            item.setdefault('status', 'pending')
            grok_ext_queue_store.append(item)
        # ★ 그록 큐 시작 시 Chrome 창을 pywebview 위로 가져오기
        threading.Thread(target=_bring_chrome_to_front, daemon=True).start()
        return jsonify({'success': True, 'queued': len(items)})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/grok_ext_clear', methods=['POST'])
def api_grok_ext_clear():
    global grok_ext_stop_flag
    grok_ext_queue_store.clear()
    grok_ext_stop_flag = False
    return jsonify({'success': True})


@app.route('/api/health')
def api_health():
    return jsonify({'status': 'ok', 'mode': 'local', 'email': USER_EMAIL})


# [mac] 외부 URL 을 Chrome 으로 강제 오픈 (Safari 폴백 차단)
# Why: pywebview WebKit 안의 target="_blank" 링크는 macOS 기본 브라우저로 위임.
#      사용자가 Safari 가 기본이면 grok/whisk/flow 페이지가 Safari 에서 열리는데,
#      Chrome 확장이 Safari 에는 없어 자동화/인증 흐름이 깨짐.
# How: Whisk/Flow/Grok 인증 등 "Chrome 필수" 링크는 이 엔드포인트로 보내서
#      subprocess 로 직접 Chrome 실행파일 호출 → 기본 브라우저 무관하게 Chrome.
@app.route('/api/open_url_in_chrome', methods=['POST'])
def api_open_url_in_chrome():
    try:
        data = request.get_json(silent=True) or {}
        url = (data.get('url') or '').strip()
        if not url or not (url.startswith('http://') or url.startswith('https://')):
            return jsonify({'success': False, 'error': '유효한 URL 아님'}), 400
        import subprocess as _sp_chr
        if sys.platform == 'darwin':
            # macOS: open -a "Google Chrome" URL → Chrome.app 으로 바로 보냄
            _sp_chr.Popen(['open', '-a', 'Google Chrome', url],
                          stdout=_sp_chr.DEVNULL, stderr=_sp_chr.DEVNULL)
        elif sys.platform == 'win32':
            # Windows: Chrome 경로 탐색 (launcher 와 동일 후보)
            import os as _os_chr
            _candidates = [
                _os_chr.path.expandvars(r'%PROGRAMFILES%\Google\Chrome\Application\chrome.exe'),
                _os_chr.path.expandvars(r'%PROGRAMFILES(X86)%\Google\Chrome\Application\chrome.exe'),
                _os_chr.path.expandvars(r'%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe'),
            ]
            _chrome = next((p for p in _candidates if p and _os_chr.path.exists(p)), None)
            if not _chrome:
                return jsonify({'success': False, 'error': 'Chrome 설치 경로 못 찾음'}), 404
            _sp_chr.Popen([_chrome, url], close_fds=True)
        else:
            # Linux 폴백
            _sp_chr.Popen(['google-chrome', url], stdout=_sp_chr.DEVNULL, stderr=_sp_chr.DEVNULL)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500

# ── 앱 시작 시 프록시 라우트 등록 ─────────────────────────────────────────
_register_proxied_routes()

# ── 완성물 전용 폴더 관리 ──────────────────────────────────────────────────
def _get_completed_dir():
    """완성물 폴더 경로 반환 (없으면 생성)."""
    d = os.path.join(DATA_DIR, '완성물')
    os.makedirs(d, exist_ok=True)
    return d

# [mac] 크로스플랫폼 폴더 열기 헬퍼.
#   Windows: os.startfile / explorer.exe
#   macOS:   open <path>  (Finder 가 폴더 띄움)
#   Linux:   xdg-open <path>
def _open_folder_native(path: str) -> None:
    """파일 매니저로 폴더 열기. macOS/Windows/Linux 호환."""
    if sys.platform == 'win32':
        try:
            os.startfile(path)  # type: ignore[attr-defined]
        except Exception:
            import subprocess as _sp_w
            _sp_w.Popen(['explorer', path])
    elif sys.platform == 'darwin':
        import subprocess as _sp_m
        _sp_m.Popen(['open', path])
    else:
        import subprocess as _sp_l
        _sp_l.Popen(['xdg-open', path])

@app.route('/api/open_completed_folder', methods=['POST'])
def api_open_completed_folder():
    """완성물 폴더를 파일 매니저(Windows: 탐색기, macOS: Finder)로 엽니다."""
    try:
        # [mac] explorer 직접 호출은 Windows 전용 → _open_folder_native 헬퍼로 통일
        folder = _get_completed_dir()
        _open_folder_native(folder)
        return jsonify({'success': True, 'folder': folder})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

@app.route('/api/save_to_completed', methods=['POST'])
def api_save_to_completed():
    """지정된 URL의 파일을 완성물 폴더에 복사합니다 (영상/썸네일 공용)."""
    try:
        from datetime import datetime
        import shutil
        data = request.get_json(silent=True) or {}
        file_url  = data.get('url', '')    # e.g. /static/outputs/{task_id}/xxx.mp4
        label     = data.get('label', '')  # 'video' or 'thumbnail'

        if not file_url:
            return jsonify({'success': False, 'error': 'url 필요'})

        src_path = os.path.join(DATA_DIR, file_url.lstrip('/').replace('/', os.sep))
        if not os.path.exists(src_path):
            return jsonify({'success': False, 'error': f'파일 없음: {src_path}'})

        done_dir = _get_completed_dir()
        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        prefix = f"{ts}_{label}_" if label else f"{ts}_"
        dst_path = os.path.join(done_dir, prefix + os.path.basename(src_path))
        shutil.copy2(src_path, dst_path)

        return jsonify({'success': True, 'saved_path': dst_path, 'folder': done_dir})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})


# ══════════════════════════════════════════════════════════════════════════════
# Grok Standalone Video Generation API
# ══════════════════════════════════════════════════════════════════════════════
_grok_standalone_tasks = {}  # task_id → { status, error, video_path }
_grok_standalone_stop = False
_grok_standalone_output_dir = os.path.join(DATA_DIR, '그록영상결과물')


def _ensure_grok_output_dir():
    os.makedirs(_grok_standalone_output_dir, exist_ok=True)
    return _grok_standalone_output_dir


@app.route('/api/grok_standalone_generate', methods=['POST'])
def api_grok_standalone_generate():
    """Start a single Grok video generation by enqueuing to Chrome extension."""
    global _grok_standalone_stop
    _grok_standalone_stop = False

    data = request.get_json(silent=True) or {}
    image_base64 = data.get('imageBase64', '')
    image_name   = data.get('imageName', 'image.png')
    image_type   = data.get('imageType', 'image/png')
    prompt       = data.get('prompt', 'Generate a cinematic video from this image')
    ratio        = data.get('ratio', '9:16')
    duration     = data.get('duration', '10')
    card_index   = data.get('cardIndex', 0)

    if not image_base64:
        return jsonify({'success': False, 'error': '이미지가 없습니다'}), 400

    import uuid
    task_id = f"grok_standalone_{uuid.uuid4().hex[:8]}"

    _grok_standalone_tasks[task_id] = {
        'status': 'queued',
        'error': None,
        'video_path': None,
        'card_index': card_index,
    }

    # Enqueue to Grok extension queue (same mechanism as AI video generation)
    # image_url: background.js processQueueAsync expects 'image_url' key
    # data URI 형태로 넣으면 background.js가 startsWith('data:') 체크 후 직접 사용
    _mime = image_type or 'image/png'
    # image_base64가 이미 data URI면 그대로, 아니면 data URI로 변환
    if image_base64.startswith('data:'):
        _data_uri = image_base64
    else:
        _data_uri = f"data:{_mime};base64,{image_base64}"

    queue_item = {
        'task_id': task_id,
        'scene_number': 1,
        'image_url': _data_uri,
        'prompt': prompt,
        'ratio': ratio,
        'duration': duration,
        'resolution': '720p',
        'status': 'pending',
    }
    grok_ext_queue_store.append(queue_item)
    _log(f"[Grok Standalone] Enqueued task {task_id}, prompt: {prompt[:60]}...")

    # Start background thread to monitor completion
    threading.Thread(target=_grok_standalone_monitor, args=(task_id, queue_item, image_name), daemon=True).start()

    return jsonify({'success': True, 'task_id': task_id})


def _grok_standalone_monitor(task_id, queue_item, image_name):
    """Monitor a standalone Grok generation task until done/error."""
    import time
    _ensure_grok_output_dir()
    max_wait = 360  # 6 minutes max
    for _ in range(max_wait):
        if _grok_standalone_stop:
            _grok_standalone_tasks[task_id]['status'] = 'error'
            _grok_standalone_tasks[task_id]['error'] = '사용자에 의해 중지됨'
            return
        time.sleep(1)
        if queue_item.get('status') == 'done':
            video_url = queue_item.get('video_url', '')
            video_path = queue_item.get('video_local_path', '')

            # Try to save video to output directory
            if video_path and os.path.exists(video_path):
                import shutil
                from datetime import datetime
                ts = datetime.now().strftime('%Y%m%d_%H%M%S')
                base_name = os.path.splitext(image_name)[0]
                dst = os.path.join(_grok_standalone_output_dir, f"{ts}_{base_name}.mp4")
                shutil.copy2(video_path, dst)
                _grok_standalone_tasks[task_id]['video_path'] = dst
            elif video_url:
                # Download from URL
                try:
                    import requests as _req
                    from datetime import datetime
                    r = _req.get(video_url, timeout=60)
                    if r.status_code == 200 and len(r.content) > 50000:
                        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
                        base_name = os.path.splitext(image_name)[0]
                        dst = os.path.join(_grok_standalone_output_dir, f"{ts}_{base_name}.mp4")
                        with open(dst, 'wb') as f:
                            f.write(r.content)
                        _grok_standalone_tasks[task_id]['video_path'] = dst
                except Exception as e:
                    _log(f"[Grok Standalone] Video download error: {e}")

            _grok_standalone_tasks[task_id]['status'] = 'done'
            _report_gemini_use_to_cloud()  # 환불 체크용 카운터 증가
            _log(f"[Grok Standalone] Task {task_id} completed!")
            return

        if queue_item.get('status') == 'error':
            _grok_standalone_tasks[task_id]['status'] = 'error'
            _grok_standalone_tasks[task_id]['error'] = queue_item.get('error', '생성 실패')
            return

        if queue_item.get('status') == 'quota_exceeded':
            _grok_standalone_tasks[task_id]['status'] = 'quota_exceeded'
            _grok_standalone_tasks[task_id]['error'] = 'Grok 할당량 초과'
            return

    _grok_standalone_tasks[task_id]['status'] = 'error'
    _grok_standalone_tasks[task_id]['error'] = '시간 초과 (6분)'


@app.route('/api/grok_standalone_status/<task_id>', methods=['GET'])
def api_grok_standalone_status(task_id):
    """Check status of a standalone Grok generation task."""
    task = _grok_standalone_tasks.get(task_id)
    if not task:
        return jsonify({'status': 'error', 'error': 'Task not found'})
    return jsonify(task)


@app.route('/api/grok_standalone_stop', methods=['POST'])
def api_grok_standalone_stop():
    """Stop all standalone Grok generation."""
    global _grok_standalone_stop, grok_ext_stop_flag
    _grok_standalone_stop = True
    grok_ext_stop_flag = True
    # Clear queue items for standalone tasks
    grok_ext_queue_store[:] = [
        item for item in grok_ext_queue_store
        if not str(item.get('task_id', '')).startswith('grok_standalone_')
    ]
    return jsonify({'success': True})


@app.route('/api/grok_standalone_open_folder', methods=['POST'])
def api_grok_standalone_open_folder():
    """Open the Grok standalone output folder in file manager (cross-platform)."""
    try:
        # [mac] explorer 직접 호출은 Windows 전용 → _open_folder_native 헬퍼로 통일
        folder = _ensure_grok_output_dir()
        _open_folder_native(folder)
        return jsonify({'success': True, 'folder': folder})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})


# ═══════════════════════════════════════════════════════════════════════════
# ★ AI 자막분할 API - 대본 텍스트 + Whisper pause 경계 조합
# ═══════════════════════════════════════════════════════════════════════════
@app.route('/api/split_subtitles/<task_id>', methods=['POST'])
def api_split_subtitles(task_id):
    try:
        data = request.get_json(force=True) or {}
        ratio = data.get('ratio', '9:16')
        pause_threshold = 0.35 if ratio == '16:9' else 0.25
        # [v5.2.3] smart_split 기준으로 통일: 한글 기준 숏폼 8자 / 롱폼 34자 (기존: 12/20자로 불일치)
        # [v7.3.9] 1:1 정사각형은 숏폼과 동일 자막 규칙
        is_shorts = (ratio == '9:16' or ratio == '1:1')
        max_chars = 8 if is_shorts else 34
        task_dir = os.path.join(DATA_DIR, 'static', 'outputs', task_id)
        meta_path = os.path.join(task_dir, 'metadata.json')
        if not os.path.exists(meta_path):
            return jsonify({'success': False, 'error': 'metadata.json 없음'}), 404
        with open(meta_path, 'r', encoding='utf-8') as f:
            meta = json.load(f)
        result_scenes = []
        for sc in meta.get('scenes', []):
            sc_idx = sc.get('index', 0)
            sc_num = sc_idx + 1
            narration = (sc.get('narration') or '').strip()
            if not narration:
                result_scenes.append({'scene_index': sc_idx, 'phrases': []}); continue
            timing_data = None
            for cand in [os.path.join(task_dir, f'scene_{sc_num}_timing.json'),
                         os.path.join(task_dir, f'scene_{sc_num:02d}_timing.json')]:
                if os.path.exists(cand):
                    try:
                        with open(cand, 'r', encoding='utf-8') as f: timing_data = json.load(f)
                    except Exception: timing_data = None
                    break
            words_nar = narration.split()
            sc_start = float(sc.get('full_audio_start_sec') or 0)
            sc_dur = float(sc.get('audio_duration') or sc.get('duration') or 3)
            if not timing_data:
                phrases, buf = [], []
                for ww in words_nar:
                    buf.append(ww)
                    if len(' '.join(buf)) >= max_chars:
                        phrases.append(' '.join(buf)); buf = []
                if buf: phrases.append(' '.join(buf))
                seg = sc_dur / max(len(phrases), 1)
                result_scenes.append({'scene_index': sc_idx, 'phrases': [
                    {'text': p, 'start': round(sc_start + i*seg, 3), 'end': round(sc_start + (i+1)*seg, 3)}
                    for i, p in enumerate(phrases)]}); continue
            timed = []
            for item in timing_data:
                if 'offset' in item:
                    s = item['offset'] / 10_000_000; d = item.get('duration', 0) / 10_000_000
                    timed.append({'start': s, 'end': s + d})
                else:
                    timed.append({'start': item.get('start', 0), 'end': item.get('end', 0)})
            groups = []
            if timed:
                gs, ge = timed[0]['start'], timed[0]['end']
                for w in timed[1:]:
                    if w['start'] - ge >= pause_threshold:
                        groups.append({'start': round(gs, 3), 'end': round(ge, 3)}); gs = w['start']
                    ge = w['end']
                groups.append({'start': round(gs, 3), 'end': round(ge, 3)})
            n = max(len(groups), 1)
            total_words = max(len(words_nar), 1)
            phrases = []; wi = 0
            for gi, grp in enumerate(groups):
                target = max(1, round(total_words * (gi + 1) / n) - wi)
                seg_words = words_nar[wi: wi + target]
                if gi == n - 1: seg_words = words_nar[wi:]
                wi += len(seg_words)
                if seg_words: phrases.append({'text': ' '.join(seg_words), 'start': grp['start'], 'end': grp['end']})
            result_scenes.append({'scene_index': sc_idx, 'phrases': phrases})
        return jsonify({'success': True, 'scenes': result_scenes})
    except Exception as e:
        import traceback as _tb; _log_error(f'[split_subtitles] {e}', _tb.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


# ═══════════════════════════════════════════════════════════════════════════
# ★ 영상생성 중단 API
# ═══════════════════════════════════════════════════════════════════════════
@app.route('/api/stop_generation/<task_id>', methods=['POST'])
def api_stop_generation(task_id):
    global grok_ext_stop_flag
    try:
        before = len(grok_ext_queue_store)
        grok_ext_queue_store[:] = [i for i in grok_ext_queue_store if i.get('task_id') != task_id]
        grok_ext_stop_flag = True
        task_dir = os.path.join(DATA_DIR, 'static', 'outputs', task_id)
        meta_path = os.path.join(task_dir, 'metadata.json')
        if os.path.exists(meta_path):
            try:
                with open(meta_path, 'r', encoding='utf-8') as f: meta = json.load(f)
                if meta.get('status') not in ('done', 'error'):
                    meta['status'] = 'stopped'
                    with open(meta_path, 'w', encoding='utf-8') as f: json.dump(meta, f, ensure_ascii=False, indent=2)
            except Exception: pass
        removed = before - len(grok_ext_queue_store)
        _log(f'[stop_generation] task={task_id}, removed={removed}, stop_flag=True')
        return jsonify({'success': True, 'removed_from_queue': removed})
    except Exception as e:
        import traceback as _tb; _log_error(f'[stop_generation] {e}', _tb.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

@app.route('/api/abort_render/<task_id>', methods=['POST'])
def api_abort_render(task_id):
    """영상 합성(render_from_scenes) 중단 - VideoMaker.abort() 호출"""
    try:
        vm = _get_video_maker()
        # task_instance_store에서 해당 VideoMaker 인스턴스 찾아 abort
        maker = vm.task_instance_store.get(task_id)
        if maker:
            maker.abort()
            _log(f'[abort_render] task={task_id} aborted')
            return jsonify({'success': True})
        else:
            _log(f'[abort_render] task={task_id} - no active maker found')
            return jsonify({'success': True, 'note': 'no active maker'})
    except Exception as e:
        import traceback as _tb; _log_error(f'[abort_render] {e}', _tb.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


# ═══════════════════════════════════════════════════════════════════════════
# ── 6단계 위자드 StepPipeline API (/api/step/*)
# ═══════════════════════════════════════════════════════════════════════════

@app.route('/api/step/init', methods=['POST'])
def api_step_init():
    """6단계 위자드: task 생성 + settings 저장 → progress.json"""
    try:
        data = request.get_json() or {}
        vm = _get_video_maker()

        # 이미지 토큰 해석 (generate_video 와 동일 로직)
        saved_assets_path = os.path.join(DATA_DIR, 'saved_assets.json')
        session_upload_store = getattr(app, '_session_upload_store', {})

        for key in ('style_ref', 'character_ref'):
            token = data.get(f'{key}_token')
            if not token:
                continue
            # 저장된 라이브러리에서 탐색
            resolved = False
            if os.path.exists(saved_assets_path):
                try:
                    with open(saved_assets_path, 'r', encoding='utf-8') as f:
                        saved = json.load(f)
                    # saved_assets.json은 최상위 리스트 형식 [...]
                    asset_list = saved if isinstance(saved, list) else saved.get('assets', [])
                    for asset in asset_list:
                        if asset.get('token') == token or asset.get('id') == token:
                            # 이미지 데이터: JSON에 직접 있으면 우선, 없으면 파일에서 로드
                            img_data = asset.get('image_data', '')
                            if not img_data and asset.get('url'):
                                try:
                                    img_path = os.path.join(DATA_DIR, asset['url'].lstrip('/'))
                                    if os.path.exists(img_path):
                                        import base64 as _b64
                                        with open(img_path, 'rb') as _f:
                                            _b64_str = _b64.b64encode(_f.read()).decode('utf-8')
                                        ext = os.path.splitext(img_path)[1].lower()
                                        mime = 'image/png' if ext == '.png' else ('image/webp' if ext == '.webp' else 'image/jpeg')
                                        img_data = f"data:{mime};base64,{_b64_str}"
                                except Exception:
                                    pass
                            if img_data:
                                data[key] = img_data
                            # [v7.5.2] 클라우드/saved_assets 에 박혀있는 dict 형 analyzed_text 무력화 (재발 차단)
                            if key == 'style_ref' and asset.get('analyzed_text'):
                                data['style_keywords'] = _coerce_kw_str(asset['analyzed_text'])
                            elif key == 'character_ref':
                                if asset.get('analyzed_text'):
                                    data['character_keywords'] = _coerce_kw_str(asset['analyzed_text'])
                                if asset.get('char_style_text'):
                                    data['char_style_keywords'] = _coerce_kw_str(asset['char_style_text'])
                            resolved = True
                            break
                except Exception:
                    pass
            # 임시 업로드(전역 _ref_image_store 또는 구 session_upload_store)에서 탐색
            if not resolved:
                stored = None
                if token in _ref_image_store:
                    _src = _ref_image_store[token]
                    # [v7.3.10] 비동기 분석이 진행 중이면 완료까지 대기 → Gemini 중복 호출 방지
                    # 이전: 분석 미완료 상태에서 INIT 이 stored.text='' 로 채웠다가 아래 동기 fallback 이
                    #       또 Gemini 를 호출 → 1 이미지당 2 회 과금. wait 로 비동기 결과 재사용.
                    _evt = _src.get('analysis_event')
                    if _evt and not _src.get('text') and not _evt.is_set():
                        import time as _time_wait
                        _t0 = _time_wait.time()
                        _log_charref(f'  [INIT] {key} 비동기 분석 진행 중 → wait(max 30s) 으로 결과 재사용')
                        _evt.wait(timeout=30)
                        _src = _ref_image_store.get(token, _src)  # 갱신된 결과 재조회
                        _log_charref(f'  [INIT] {key} wait 종료: {_time_wait.time()-_t0:.1f}s, text len={len(_src.get("text",""))}')
                    stored = {
                        'image_data': _src.get('data', ''),
                        'text': _src.get('text', ''),
                        'char_style_text': _src.get('char_style_text', ''),
                        'face_bbox': _src.get('face_bbox'),  # [v7.3.14] Whisk 크롭 좌표
                    }
                else:
                    token_key = f'upload_{token}'
                    stored = session_upload_store.get(token_key)

                if stored:
                    img_data = stored.get('image_data', '')
                    if img_data:
                        data[key] = img_data
                    # [v7.5.2] dict 흘러들어오는 사고 차단
                    if key == 'style_ref':
                        data['style_keywords'] = _coerce_kw_str(stored.get('text', ''))
                    elif key == 'character_ref':
                        data['character_keywords'] = _coerce_kw_str(stored.get('text', ''))
                        if stored.get('char_style_text'):
                            data['char_style_keywords'] = _coerce_kw_str(stored['char_style_text'])
                        # [v7.3.14] Whisk subject 용 크롭본 생성 (4컷 시트 → 정면 컷)
                        _bbox = stored.get('face_bbox')
                        if img_data and _bbox:
                            try:
                                data['character_ref_cropped'] = _crop_character_face(img_data, _bbox)
                                _log_charref(f'  [INIT] character_ref_cropped 생성 (bbox={_bbox})')
                            except Exception as _ce:
                                _log_charref(f'  [INIT] character_ref_cropped 생성 실패: {_ce}')

        # [근본원인 수정] character_ref / style_ref b64 는 있는데 분석 텍스트(keywords) 가 비어있으면
        # 즉시 동기 분석 실행. 이전엔 비동기 분석 미완료 상태로 init 호출되면 keywords 누락된 채 영구 저장.
        # 결과: 씬 분할/이미지 생성 시 [CHAR] 안 들어가고 화풍/캐릭터 reference 무시됨.
        try:
            _cref_data = data.get('character_ref') or data.get('character_image_b64') or ''
            if _cref_data and not data.get('character_keywords') and GEMINI_API_KEY:
                _log_charref(f'  [INIT] character_keywords 비어있음 → 즉시 동기 분석 시도 (b64 len={len(_cref_data)})')
                try:
                    # [v7.3.14] dict 반환: {'description', 'face_bbox', 'image_size'}
                    _ar = _analyze_character_image(_cref_data)
                    _adesc = (_ar.get('description') if isinstance(_ar, dict) else _ar) or ''
                    _abbox = _ar.get('face_bbox') if isinstance(_ar, dict) else None
                    if _adesc:
                        data['character_keywords'] = _adesc
                        _log_charref(f'  [INIT] 분석 성공: character_keywords len={len(_adesc)} preview={_adesc[:80]} bbox={_abbox}')
                        # 동기 분석으로 얻은 bbox 로 Whisk 용 크롭본 생성
                        if _abbox and not data.get('character_ref_cropped'):
                            try:
                                data['character_ref_cropped'] = _crop_character_face(_cref_data, _abbox)
                                _log_charref(f'  [INIT] character_ref_cropped 생성 (sync, bbox={_abbox})')
                            except Exception as _ce:
                                _log_charref(f'  [INIT] character_ref_cropped 생성 실패: {_ce}')
                    else:
                        _log_charref(f'  [INIT] 분석 결과 빈 문자열')
                except Exception as _ace:
                    _log_charref(f'  [INIT] 캐릭터 분석 실패: {_ace}')
            _sref_data = data.get('style_ref') or data.get('style_image_b64') or ''
            if _sref_data and not data.get('style_keywords') and GEMINI_API_KEY:
                _log_charref(f'  [INIT] style_keywords 비어있음 → 즉시 동기 분석 시도 (b64 len={len(_sref_data)})')
                try:
                    _analyzed_s = _analyze_style_image(_sref_data)
                    if _analyzed_s:
                        data['style_keywords'] = _analyzed_s
                        _log_charref(f'  [INIT] 분석 성공: style_keywords len={len(_analyzed_s)} preview={_analyzed_s[:80]}')
                    else:
                        _log_charref(f'  [INIT] style 분석 결과 빈 문자열')
                except Exception as _ase:
                    _log_charref(f'  [INIT] 화풍 분석 실패: {_ase}')
        except Exception as _enrichErr:
            _log_charref(f'  [INIT] keywords enrich 예외: {_enrichErr}')

        data['gemini_api_key'] = GEMINI_API_KEY
        data['aws_polly_access_key'] = AWS_POLLY_ACCESS_KEY
        data['aws_polly_secret_key'] = AWS_POLLY_SECRET_KEY
        data['aws_polly_region'] = AWS_POLLY_REGION
        data['elevenlabs_api_key'] = ELEVENLABS_API_KEY
        if data.get('image_provider') == 'whisk' and WHISK_SESSION_COOKIE:
            data['whisk_cookie'] = WHISK_SESSION_COOKIE

        # task_id 생성
        task_id = str(uuid.uuid4())
        cleanup_old_task_folders(keep=3)

        # [v7.5.2] data 어디서든 keywords 자리에 dict 가 박혀있어도 progress.json 으로 새지 않게 마지막 관문.
        for _kw_key in ('character_keywords', 'style_keywords', 'char_style_keywords', 'additional_prompt'):
            if _kw_key in data:
                data[_kw_key] = _coerce_kw_str(data.get(_kw_key))

        # progress.json 초기 저장
        pipeline = vm.StepByStepPipeline(task_id, data)
        pipeline._save_progress(current_step=3, scenes=[], settings=data)

        # [근본원인 진단] 3단계 검증
        # 1) init 으로 들어온 data 자체에 character_ref/keywords 가 있는가
        # 2) progress.json 파일에 실제 영구 저장됐는가
        try:
            _cref_init = data.get('character_ref') or data.get('character_image_b64') or ''
            _ckwd_init = data.get('character_keywords') or ''
            _sref_init = data.get('style_ref') or data.get('style_image_b64') or ''
            _ctok_init = data.get('character_ref_token') or ''
            _stok_init = data.get('style_ref_token') or ''
            _log_charref(f'━━━ [INIT] task_id={task_id}')
            _log_charref(f'  [INIT] data 들어온 값: char_ref_len={len(_cref_init)} char_keywords_len={len(_ckwd_init)} style_ref_len={len(_sref_init)}')
            _log_charref(f'  [INIT] 토큰: char_token={_ctok_init} style_token={_stok_init}')
            # 저장 직후 progress.json 다시 읽어 실제 영구 저장 여부 검증
            import json as _json2
            _ppath = os.path.join(DATA_DIR, 'static', 'outputs', task_id, 'progress.json')
            if os.path.exists(_ppath):
                with open(_ppath, 'r', encoding='utf-8') as _pf:
                    _saved = _json2.load(_pf)
                _ssettings = _saved.get('settings', {}) or {}
                _scref = _ssettings.get('character_ref') or _ssettings.get('character_image_b64') or ''
                _sckwd = _ssettings.get('character_keywords') or ''
                _ssref = _ssettings.get('style_ref') or _ssettings.get('style_image_b64') or ''
                _log_charref(f'  [INIT] progress.json 검증: char_ref_len={len(_scref)} char_keywords_len={len(_sckwd)} style_ref_len={len(_ssref)}')
                _log_charref(f'  [INIT] progress.json 파일 크기: {os.path.getsize(_ppath)} bytes')
            else:
                _log_charref(f'  [INIT] progress.json 파일 없음! 경로={_ppath}')
        except Exception as _diage:
            _log_charref(f'  [INIT] 진단 예외: {_diage}')
        _log(f'[step/init] task_id={task_id}')
        return jsonify({'success': True, 'task_id': task_id})
    except Exception as e:
        _log_error(f'[step/init] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/client_log', methods=['POST'])
def api_client_log():
    """프론트엔드 JS 로그를 flask_error.log에 기록"""
    data = request.get_json(silent=True) or {}
    msg = data.get('msg', '')
    if msg:
        _log(f'[CLIENT] {msg}')
    return jsonify({'ok': True})


@app.route('/api/step/resplit_audio/<task_id>', methods=['POST'])
def api_step_resplit_audio(task_id):
    """[v7.x.x] 기존 전체 음성에서 씬별 클립을 다시 추출 (TTS 재생성 없이).
    _full_narration.mp3 + _full_narration_timing.json이 있으면,
    씬별 narration 길이 기준으로 타이밍을 재계산하고 ffmpeg로 클립 재추출."""
    import subprocess as _sp
    try:
        task_dir = os.path.join(DATA_DIR, 'static', 'outputs', task_id)
        full_audio = os.path.join(task_dir, '_full_narration.mp3')
        timing_path = os.path.join(task_dir, '_full_narration_timing.json')

        if not os.path.exists(full_audio):
            return jsonify({'success': False, 'error': '전체 음성 파일이 없습니다.'}), 404
        if not os.path.exists(timing_path):
            return jsonify({'success': False, 'error': '타이밍 파일이 없습니다.'}), 404

        data = request.get_json(silent=True) or {}
        scenes = data.get('scenes', [])
        if not scenes:
            return jsonify({'success': False, 'error': '씬 데이터가 없습니다.'}), 400

        # 타이밍 데이터 로드
        with open(timing_path, 'r', encoding='utf-8') as f:
            raw_timings = json.load(f)
        timed_words = []
        for w in raw_timings:
            if not w.get('text', '').strip():
                continue
            if 'offset' in w:
                s = w['offset'] / 10_000_000
                e = (w['offset'] + w.get('duration', 0)) / 10_000_000
            else:
                s = float(w.get('start', 0))
                e = float(w.get('end', s + 0.05))
            timed_words.append({'text': w['text'], 'start': s, 'end': e})

        if not timed_words:
            return jsonify({'success': False, 'error': '타이밍 데이터가 비어있습니다.'}), 400

        total_duration = timed_words[-1]['end']

        # ffmpeg 경로 (루프 밖에서 1회만)
        vm = _get_video_maker()
        ffmpeg_bin = vm._get_ffmpeg_bin() if hasattr(vm, '_get_ffmpeg_bin') else None
        if not ffmpeg_bin or not os.path.exists(ffmpeg_bin):
            # imageio_ffmpeg fallback
            try:
                import imageio_ffmpeg
                ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()
            except Exception:
                ffmpeg_bin = 'ffmpeg'
        _log(f'[resplit_audio] ffmpeg_bin={ffmpeg_bin}')

        # 씬별 나레이션 글자수 비율로 타이밍 할당
        narrations = [(sc.get('narration', '').strip(), sc.get('scene_number', i+1)) for i, sc in enumerate(scenes)]
        total_chars = sum(len(n.replace(' ', '')) for n, _ in narrations) or 1
        result_scenes = []
        cursor = 0.0
        for i, (narr, sn) in enumerate(narrations):
            char_len = len(narr.replace(' ', ''))
            ratio_pct = char_len / total_chars
            dur = total_duration * ratio_pct
            start_sec = cursor
            end_sec = cursor + dur
            if i == len(narrations) - 1:
                end_sec = total_duration
            cursor = end_sec

            # ffmpeg 클립 추출
            clip_path = os.path.join(task_dir, f'step_scene_{sn}.mp3')
            _sp.run([
                ffmpeg_bin, '-y',
                '-ss', str(round(start_sec, 3)), '-to', str(round(end_sec, 3)),
                '-i', full_audio, '-c', 'copy', clip_path
            ], capture_output=True, timeout=30)

            audio_url = f'/static/outputs/{task_id}/step_scene_{sn}.mp3' if os.path.exists(clip_path) else ''
            result_scenes.append({
                'scene_number': sn,
                'narration': narr,
                'audio_url': audio_url,
                'audio_duration': round(end_sec - start_sec, 2),
                'full_audio_start_sec': round(start_sec, 3),
                'full_audio_end_sec': round(end_sec, 3),
            })
            _log(f'[resplit_audio] 씬{sn}: {start_sec:.2f}s ~ {end_sec:.2f}s ({round(end_sec-start_sec,1)}s)')

        return jsonify({'success': True, 'scenes': result_scenes})
    except Exception as e:
        _log_error(f'[resplit_audio] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/step/subtitle_split', methods=['POST'])
def api_step_subtitle_split():
    """위자드 step4→5 전환 시 씬별 narration을 Gemini 배치 호출로 자막 구절 분할.
    [v7.x.x] video_maker.py와 동일한 [씬N] 배치 방식 — 1회 API 호출로 전체 씬 분할.
    Gemini 실패 시 단어 경계 기준 기계 분할로 폴백."""
    import re as _re_ss
    data = request.get_json(silent=True) or {}
    scenes = data.get('scenes', [])
    max_chars = int(data.get('max_chars', 12))
    ratio = data.get('ratio', '9:16')

    # Gemini API 키
    _gemini_key = GEMINI_API_KEY
    if not _gemini_key:
        try:
            vm = _get_video_maker()
            _gemini_key = vm._get_gemini_key() if hasattr(vm, '_get_gemini_key') else None
        except Exception:
            pass

    def _mechanical_split(narration, mc):
        """단어 경계 기준 기계 분할 (폴백)"""
        phrases = []
        for line in narration.split('\n'):
            t = line.strip()
            if not t:
                continue
            if len(t.replace(' ', '')) <= mc:
                phrases.append(t)
                continue
            words = t.split()
            chunk = ''
            chunk_ns = 0
            for w in words:
                wns = len(w.replace(' ', ''))
                if chunk and chunk_ns + wns > mc:
                    phrases.append(chunk)
                    chunk = w
                    chunk_ns = wns
                else:
                    chunk = (chunk + ' ' + w).strip() if chunk else w
                    chunk_ns += wns
            if chunk:
                phrases.append(chunk)
        return phrases

    # ── 씬별 나레이션 수집 ──
    scene_narrations = []  # [(index, narration)]
    for sc in scenes:
        idx = sc.get('index', 0)
        narr = sc.get('narration', '').strip()
        scene_narrations.append((idx, narr))

    # ── Gemini 배치 분할 시도 (1회 API 호출) ──
    gemini_success = False
    _gemini_error = ''
    scene_phrases_map = {}  # index → [phrase_text, ...]

    if _gemini_key and any(narr for _, narr in scene_narrations):
        try:
            from google import genai
            from google.genai import types

            # [씬N] 구분자로 묶기 (video_maker.py와 동일)
            scene_block = '\n'.join(f'[씬{si+1}] {narr}' for si, narr in scene_narrations if narr)

            prompt = f"""자막 줄 나누기. 반드시 아래 규칙대로만.

[규칙]
- 한 줄 = 공백 제외 최대 {max_chars}자 (절대 초과 금지)
- ★★★ 핵심: 한 줄에 최대한 많이 담아 {max_chars}자에 가깝게 채울 것. 10자 이하 짧은 줄 금지. 줄 수를 최소화
- 조사·의존명사는 앞 단어에 붙여서 같은 줄 유지
- 단어 변경·누락 절대 금지
- [씬N] 안에서만 분할. 씬 경계를 넘기지 말 것
- [씬N] 태그 유지, 그 아래에 분할 줄 출력

{scene_block}"""

            client = genai.Client(api_key=_gemini_key)
            response = _gemini_generate_with_retry(
                client, 'gemini-2.5-flash',
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=0.1,
                    thinking_config=types.ThinkingConfig(thinking_budget=0),
                )
            )

            if response and response.text:
                raw = response.text.strip()
                # [씬N] 태그로 씬별 분리 (video_maker.py와 동일 파싱)
                current_idx = -1
                for line in raw.split('\n'):
                    clean = _re_ss.sub(r'[\u2018\u2019\u201c\u201d\u00ab\u00bb\u300c\u300d\u300e\u300f]', '', line).strip()
                    if not clean:
                        continue
                    m = _re_ss.match(r'^\[씬\s*(\d+)\]\s*(.*)', clean)
                    if m:
                        sn = int(m.group(1))
                        # scene_narrations에서 해당 씬 찾기
                        for _sni, (_si, _) in enumerate(scene_narrations):
                            if _si + 1 == sn:
                                current_idx = _si
                                break
                        remainder = m.group(2).strip()
                        if remainder and not _re_ss.match(r'^[\s.,!?]+$', remainder):
                            scene_phrases_map.setdefault(current_idx, []).append(remainder)
                        continue
                    if current_idx >= 0 and not _re_ss.match(r'^[\s.,!?\u3002\uff01\uff1f]+$', clean):
                        scene_phrases_map.setdefault(current_idx, []).append(clean)

                total_phrases = sum(len(v) for v in scene_phrases_map.values())
                _log(f'[subtitle_split] Gemini 배치 분할: {total_phrases}개 구절 ({len(scene_phrases_map)}개 씬)')
                if total_phrases > 0:
                    gemini_success = True
                    # [admin] 영상생성기 흐름의 첫 Gemini 호출 — 환불 분쟁 근거 + 활성도 모니터링용.
                    #   씬분할은 영상 생성 시 반드시 한 번 거치는 단계라 "최근 영상생성기 사용" 신호로 적합.
                    #   try/except 로 격리 — 보고 실패가 본 기능 못 깨뜨리게.
                    try:
                        _report_gemini_use_to_cloud()
                    except Exception:
                        pass

        except Exception as _e:
            _gemini_error = str(_e)[:200]
            _log(f'[subtitle_split] Gemini 배치 분할 실패: {_e}')
    else:
        _gemini_error = 'Gemini API 키가 설정되지 않았습니다.'
        _log(f'[subtitle_split] Gemini API 키 없음 — 기계 분할로 진행')

    # ── 결과 조립 (Gemini 성공 씬 + 기계 분할 폴백) ──
    result_scenes = []
    for idx, narr in scene_narrations:
        if gemini_success and idx in scene_phrases_map:
            phrases = scene_phrases_map[idx]
            method = 'gemini'
        else:
            phrases = _mechanical_split(narr, max_chars)
            method = 'mechanical'
        subtitle_phrases = [{'text': p, 'effect': 'fadein'} for p in phrases if p.strip()]
        _log(f'[subtitle_split] 씬{idx}: {method} 분할 → {len(subtitle_phrases)}개 구절')
        result_scenes.append({'index': idx, 'subtitle_phrases': subtitle_phrases, 'split_method': method})

    # [v7.x.x] Gemini 실패 시 에러 메시지 포함 — 프론트에서 표시용
    _resp = {'success': True, 'scenes': result_scenes}
    if not gemini_success:
        _resp['gemini_error'] = _gemini_error if '_gemini_error' in dir() else 'Gemini 분할 실패 (원인 불명)'
    return jsonify(_resp)


# ═══════════════════════════════════════════════════════════
# [Step F/G/H v4.6.5] 단일 이미지 Grok 생성 공통 헬퍼
# enqueue → 확장 처리 대기 → image_url 반환 (타임아웃 3분)
# 사용처: 씬 재생성(regenerate_scene_image, step_regen_image), 썸네일(generate_thumbnail)
# ═══════════════════════════════════════════════════════════
def _grok_single_image_generate(task_id, scene_number, prompt, ratio=None,
                                 image_ref_base64=None, timeout_sec=300):
    """단일 Grok 이미지 생성 요청 — 동기적으로 대기 후 (url, error) 반환"""
    task_key = f"{task_id}|{scene_number}"
    with _grok_ext_image_lock:
        grok_ext_image_queue_store[:] = [
            t for t in grok_ext_image_queue_store if t.get('key') != task_key
        ]
        grok_ext_image_queue_store.append({
            'key': task_key,
            'task_id': task_id,
            'scene_number': str(scene_number),
            'prompt': prompt,
            'ratio': ratio or '9:16',
            'image_ref_base64': image_ref_base64 if isinstance(image_ref_base64, str) and image_ref_base64.startswith('data:image') else None,
            'status': 'pending',
            'enqueued_at': time.time(),
        })
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        time.sleep(0.5)
        with _grok_ext_image_lock:
            for t in grok_ext_image_queue_store:
                if t.get('key') == task_key:
                    if t.get('status') == 'done':
                        return t.get('image_url'), None
                    elif t.get('status') == 'error':
                        return None, t.get('error') or 'Grok 확장 실패'
                    break
    return None, f'Grok 이미지 생성 타임아웃 ({timeout_sec}s)'


# ═══════════════════════════════════════════════════════════
# [Step D batch v4.6.4] Grok 배치 이미지 생성 — pipeline.start_images() 대체
# 흐름: 모든 씬을 grok_ext_image_queue_store 에 enqueue → 확장이 순서대로 처리 → 완료 시 metadata.json 업데이트
# 모니터 스레드가 task_status_store 업데이트해서 프론트 progress 폴링에 반영
# ═══════════════════════════════════════════════════════════
def _start_flow_storyboard_prep(task_id, scenes, settings, app_dir):
    """[Flow v1.0] Flow 스토리보드 batch 사전 준비 — metadata.json 에 settings 저장.

    Flow 는 reCAPTCHA 토큰이 필요해서 백엔드 단독 처리 불가.
    이 함수는 metadata.json 에 char_keywords/style_keywords/style_ref/character_ref/additional_prompt 등을
    저장 → 프론트가 batch 로 /api/local/flow_batch_storyboard 호출 시 즉시 사용 가능.
    task_status_store 에 'awaiting_flow_batches' 상태 + batches 정보 표시 → 프론트 폴링이 감지.
    """
    try:
        from video_maker import task_status_store
    except Exception:
        task_status_store = {}

    total = len(scenes)
    task_dir = os.path.join(DATA_DIR, 'static', 'outputs', task_id)
    os.makedirs(task_dir, exist_ok=True)
    meta_path = os.path.join(task_dir, 'metadata.json')

    # 기존 metadata 읽고 settings 머지
    meta = {}
    try:
        if os.path.isfile(meta_path):
            with open(meta_path, 'r', encoding='utf-8') as f:
                meta = json.load(f)
    except Exception:
        meta = {}
    if not isinstance(meta, dict):
        meta = {}

    # Flow batch 가 사용할 정보들 metadata 에 저장
    # [v7.5.2] keywords 류는 _coerce_kw_str 통과시켜 dict 가 metadata 에 박히는 사고 원천 차단.
    # Flow batch_storyboard 가 .strip() 호출 시 'dict' object has no attribute 'strip' 폭탄 방지.
    meta['scenes']            = scenes
    meta['ratio']             = settings.get('ratio', '9:16')
    meta['style_keywords']    = _coerce_kw_str(settings.get('style_keywords', ''))
    meta['style_mode']        = _coerce_kw_str(settings.get('style_mode', 'preset')) or 'preset'
    meta['style']             = settings.get('style')
    meta['char_style_keywords'] = _coerce_kw_str(settings.get('char_style_keywords', ''))
    meta['character_keywords'] = _coerce_kw_str(settings.get('character_keywords', ''))
    meta['additional_prompt']  = _coerce_kw_str(settings.get('additional_prompt', ''))
    if settings.get('character_ref'):
        meta['character_ref'] = settings['character_ref']
    if settings.get('character_ref_cropped'):
        meta['character_ref_cropped'] = settings['character_ref_cropped']
    if settings.get('style_ref'):
        meta['style_ref'] = settings['style_ref']
    meta['image_provider'] = 'flow'
    meta['flow_model']     = settings.get('flow_model') or 'banana-pro'

    try:
        with open(meta_path, 'w', encoding='utf-8') as f:
            json.dump(meta, f, ensure_ascii=False, indent=2)
    except Exception as e:
        _log_error(f'[flow_prep] metadata 저장 실패: {e}', '')

    # [Flow v1.3] progress.json 도 current_step=6 으로 저장 — 이어서 작업 시 스토리보드 단계 복구
    # (Grok 패턴 그대로 — _start_grok_batch_image_generation 의 progress.json 저장 로직 동일)
    try:
        from datetime import datetime as _flow_dt
        prog_path = os.path.join(task_dir, 'progress.json')
        existing_prog = {}
        if os.path.isfile(prog_path):
            try:
                with open(prog_path, 'r', encoding='utf-8') as _pf:
                    existing_prog = json.load(_pf)
            except Exception:
                pass
        prog_obj = {
            'task_id':      task_id,
            'current_step': 6,
            'settings':     settings or existing_prog.get('settings', {}),
            'scenes':       scenes,
            'created_at':   existing_prog.get('created_at', _flow_dt.now().isoformat()),
            'updated_at':   _flow_dt.now().isoformat(),
        }
        with open(prog_path, 'w', encoding='utf-8') as _pf:
            json.dump(prog_obj, _pf, ensure_ascii=False, indent=2)
        _log(f'[flow_prep] progress.json 저장 (step=6, scenes={len(scenes)})')
    except Exception as e:
        _log_error(f'[flow_prep] progress.json 저장 실패: {e}', '')

    # 배치 분할 (8씩)
    BATCH_SIZE = 8
    batches = []
    for i in range(0, total, BATCH_SIZE):
        chunk_indices = list(range(i, min(i + BATCH_SIZE, total)))
        batches.append({'scene_indices': chunk_indices, 'size': len(chunk_indices)})

    task_status_store[task_id] = {
        'status':          'awaiting_flow_batches',  # 프론트가 감지하는 특수 상태
        'progress':        10,
        'message':         f'Flow 스토리보드 batch 준비 완료: 씬 {total}개 → {len(batches)} batches',
        'completed':       False,
        'scene_assets':    [],
        'flow_batches':    batches,
        'flow_total':      total,
        'flow_done':       0,
        'flow_model':      meta['flow_model'],
        'ratio':           meta['ratio'],
    }
    _log(f'[flow_prep] task={task_id[:12]} scenes={total} batches={len(batches)} model={meta["flow_model"]}')


def _start_grok_batch_image_generation(task_id, scenes, settings, app_dir):
    import threading
    try:
        from video_maker import task_status_store
    except Exception:
        task_status_store = {}

    total = len(scenes)
    task_status_store[task_id] = {
        "status": "processing",
        "progress": 20,
        "message": f"Grok 이미지 생성 시작: 씬 {total}개 큐 적재...",
        "completed": False,
        "scene_assets": [],  # [v7.3.3] 실시간 에셋 업데이트용 (프론트 폴링)
    }

    ratio = settings.get('ratio', '9:16')
    char_ref = settings.get('character_ref', None)
    char_keywords = settings.get('character_keywords', '')
    # [v7.5.10] 화풍 폴백 추가 — Flow/regen 분기와 동일 규칙으로 통일
    # Why: 기존엔 settings.style_keywords (화풍 이미지 업로드 시에만 채워짐) 만 봤음.
    #      사용자가 프리셋만 고른 경우 → 비어있어 Grok 큐 프롬프트에 'Style: ...' 미부착 →
    #      Gemini Step2 가 image_prompt 끝에 화풍 토큰 빼먹은 씬은 화풍 0 적용 (14중 2만 되는 사고).
    # 해법: Flow(line 2711-2719) / regen(line 6326-6331) 와 동일 폴백 — keywords → char_style → preset 확장.
    _style_keywords_raw = (settings.get('style_keywords') or '').strip()
    _style_mode_g       = (settings.get('style_mode') or 'preset').strip()
    _char_style_kw_g    = (settings.get('char_style_keywords') or '').strip()
    _style_preset_g     = settings.get('style') or ''
    if _style_keywords_raw:
        style_keywords = _style_keywords_raw
    elif _style_mode_g == 'custom' and _char_style_kw_g:
        style_keywords = _char_style_kw_g
    elif _style_preset_g:
        try:
            style_keywords = _get_video_maker().STYLE_PROMPTS.get(_style_preset_g, _style_preset_g)
        except Exception:
            style_keywords = _style_preset_g
    else:
        style_keywords = ''

    # [Step E] 이어서 작업: 이미 생성된 씬 스킵
    task_out_dir = os.path.join(DATA_DIR, 'static', 'outputs', task_id)
    skipped = 0
    enqueued_keys = []
    with _grok_ext_image_lock:
        for idx, scene in enumerate(scenes):
            scene_num = idx + 1
            task_key = f"{task_id}|{scene_num}"

            # 이미 파일 있으면 스킵
            existing = None
            for ext in ('jpg', 'jpeg', 'png', 'webp'):
                cand = os.path.join(task_out_dir, f'scene_{scene_num}.{ext}')
                if os.path.exists(cand) and os.path.getsize(cand) > 1024:
                    existing = cand
                    break
            if existing:
                skipped += 1
                _log(f'[grok_batch] scene_{scene_num} 이미 존재 ({os.path.basename(existing)}) — 스킵')
                continue

            prompt_text = (scene.get('image_prompt') or scene.get('prompt')
                           or scene.get('narration') or '').strip()
            if not prompt_text:
                continue
            # [v7.3.9] [CHAR] 포함 씬에만 캐릭터 주입 (텍스트 prefix + 레퍼런스 이미지)
            # 이전: char_keywords 있으면 모든 씬에 강제 prefix + char_ref 강제 첨부
            #       → 배경/타인/개념 씬에도 주인공 강제 합성
            # 변경: 씬 프롬프트에 [CHAR] 있을 때만 주인공 관련 정보 주입
            _has_char_in_scene = '[CHAR]' in prompt_text
            if _has_char_in_scene and char_keywords:
                # [CHAR] placeholder → char_keywords 로 치환 (Grok 은 [CHAR] 리터럴을 이해 못 함)
                # [bugfix] 이전: Main Character: {kw}. Scene: {kw가 이미 들어간 프롬프트} → char_keywords 중복으로 고양이 두마리 등 캐릭터 두 개 생성
                # 변경: prefix 제거, [CHAR] 치환만 → char_keywords 한 번만 등장
                prompt_text = prompt_text.replace('[CHAR]', char_keywords)
            elif _has_char_in_scene:
                # char_keywords 가 비어있지만 [CHAR] 토큰만 있는 경우: 일반 명사로 치환
                prompt_text = prompt_text.replace('[CHAR]', 'the main character')
            # [CHAR] 없으면 순수 씬 프롬프트 그대로 사용 (주인공 등장 안 함)
            if style_keywords:
                prompt_text = f"{prompt_text}. Style: {style_keywords}"
            # 동일 키 제거 후 추가
            grok_ext_image_queue_store[:] = [
                t for t in grok_ext_image_queue_store if t.get('key') != task_key
            ]
            grok_ext_image_queue_store.append({
                'key': task_key,
                'task_id': task_id,
                'scene_number': str(scene_num),
                'prompt': prompt_text,
                'ratio': ratio,
                # [v7.3.9] 캐릭터 레퍼런스 이미지도 [CHAR] 씬에만 첨부 — 배경 씬엔 미첨부
                'image_ref_base64': (char_ref if _has_char_in_scene and isinstance(char_ref, str) and char_ref.startswith('data:image') else None),
                'status': 'pending',
                'enqueued_at': time.time(),
            })
            enqueued_keys.append(task_key)

    _log(f'[grok_batch] enqueued {len(enqueued_keys)}/{total} scenes (skipped={skipped}) for task={task_id[:12]}')

    # [v7.3.3] 완료된 씬을 scene_assets 로 모아 프론트가 실시간/최종 렌더 가능하게 함
    def _collect_finished_assets():
        assets = []
        scenes_out = []
        for idx, scene in enumerate(scenes):
            sn = idx + 1
            found = None
            for ext in ('jpg', 'jpeg', 'png', 'webp'):
                cand = os.path.join(task_out_dir, f'scene_{sn}.{ext}')
                if os.path.exists(cand) and os.path.getsize(cand) > 1024:
                    found = f"/static/outputs/{task_id}/scene_{sn}.{ext}"
                    break
            entry_scene = dict(scene)
            entry_scene['scene_number'] = sn
            if found:
                entry_scene['image_url'] = found
                entry_scene['image_path'] = found
                assets.append({
                    "scene_number": sn,
                    "image": found,
                    "narration": scene.get('narration') or scene.get('script') or '',
                    "duration": scene.get('duration', 3.0),
                })
            scenes_out.append(entry_scene)
        return assets, scenes_out

    # 전부 이미 존재하면 즉시 완료
    if not enqueued_keys:
        _a, _s = _collect_finished_assets()
        task_status_store[task_id] = {
            "status": "completed",
            "progress": 100,
            "message": f"모든 씬 이미 생성됨 ({skipped}/{total})",
            "completed": True,
            "scene_assets": _a,
            "scenes": _s,
        }
        return

    # 모니터 스레드: 큐 상태 감시 + task_status_store 갱신
    def _monitor():
        n = len(enqueued_keys)
        per_scene_timeout = 90
        deadline = time.time() + per_scene_timeout * max(3, n)
        last_done = -1
        while time.time() < deadline:
            time.sleep(1.5)
            done = 0
            errors = 0
            err_msg = None
            with _grok_ext_image_lock:
                for t in grok_ext_image_queue_store:
                    if t.get('key') in enqueued_keys:
                        if t.get('status') == 'done':
                            done += 1
                        elif t.get('status') == 'error':
                            errors += 1
                            err_msg = t.get('error') or err_msg
            if done != last_done:
                last_done = done
                progress = 20 + int(70 * (done + skipped) / max(1, total))
                _a, _s = _collect_finished_assets()
                task_status_store[task_id] = {
                    "status": "processing",
                    "progress": progress,
                    "message": f"이미지 생성 중... (씬 {done + errors + skipped}/{total})",
                    "completed": False,
                    "scene_assets": _a,  # [v7.3.3] 실시간 표시용
                }
            if done + errors >= n:
                break
        # 최종 상태
        with _grok_ext_image_lock:
            finals = [t for t in grok_ext_image_queue_store if t.get('key') in enqueued_keys]
        done_final = sum(1 for t in finals if t.get('status') == 'done')
        total_ok = done_final + skipped
        _a, _s = _collect_finished_assets()
        # [v7.3.4] 편집기 호환 데이터 작성 — Grok 흐름이 pipeline.start_images() 우회로 빠뜨린 부분 복구.
        #   문제: image_provider=='grok' 분기는 pipeline.start_images() 우회(app_local.py:8877) →
        #         StepPipeline 이 하던 다음 작업이 모두 누락됨.
        #         (a) image_motion 랜덤 할당 (video_maker.py:7343-7348) → 편집기 모션 효과 없음
        #         (b) metadata.json 저장 (video_maker.py:7383-7421) → 편집기 자막 블록 안 뜸
        #         (c) progress.json current_step=6 저장 (video_maker.py:7381) → 이어서 작업 시 step 이력 손실
        #   수정: _monitor() 완료 시점에 (a),(b),(c) 모두 표준 흐름과 동일 스키마로 작성.
        #         scenes 입력(_s)은 step5(TTS) 후 progress.json 에 저장된 데이터라 narration /
        #         full_audio_start_sec / full_audio_end_sec / subtitle_phrases 모두 포함됨.

        # (a) image_motion 랜덤 할당 — 편집기 [video_editor_local.html:1308,1412,1653,2116] 에서 sc.image_motion 사용.
        #     표준 흐름과 동일한 7가지 후보 중 미할당 씬에 random 부여.
        try:
            import random as _grok_rnd
            _MOTIONS = ['zoom_in', 'zoom_out', 'pan_right', 'pan_left', 'pan_up', 'pan_down', 'ken_burns']
            for sc in _s:
                if not sc.get('image_motion'):
                    sc['image_motion'] = _grok_rnd.choice(_MOTIONS)
        except Exception as _moe:
            _log_error(f'[grok_batch] image_motion 할당 실패(무시): {_moe}')

        # (b) metadata.json 저장 — 편집기 자막/이미지/오디오 트랙 로드용
        try:
            import json as _grok_meta_json
            meta_path = os.path.join(task_out_dir, 'metadata.json')
            scene_data = []
            for i, sc in enumerate(_s):
                scene_data.append({
                    'index': i,
                    'narration': sc.get('narration', '') or sc.get('script', ''),
                    'tts_narration': sc.get('tts_narration', ''),
                    'image_prompt': sc.get('image_prompt', '') or sc.get('prompt', ''),
                    'visual_direction': sc.get('visual_direction', ''),
                    'image_url': sc.get('image_url', '') or sc.get('image_path', ''),
                    'audio_url': sc.get('audio_url', ''),
                    # video_maker.py:7373 과 동일하게 round(2) 적용
                    'duration': round(float(sc.get('duration', sc.get('audio_duration', 3.0)) or 3.0), 2),
                    'image_motion': sc.get('image_motion', 'zoom_in'),
                    'tts_provider': settings.get('tts_provider', 'aws'),
                    'voice': settings.get('voice', ''),
                    'full_audio_start_sec': sc.get('full_audio_start_sec'),
                    'full_audio_end_sec':   sc.get('full_audio_end_sec'),
                    'subtitle_phrases': sc.get('subtitle_phrases', []),
                })
            meta_obj = {
                'scenes': scene_data,
                'ratio': ratio,
                'style': settings.get('style', ''),
                'style_keywords': settings.get('style_keywords', ''),
                'character_keywords': settings.get('character_keywords', ''),
                'style_mode': settings.get('style_mode', 'preset'),
                'char_style_keywords': settings.get('char_style_keywords', ''),
                'additional_prompt': settings.get('additional_prompt', ''),
                'tts_provider': settings.get('tts_provider', 'aws'),
                'voice': settings.get('voice', ''),
                'image_provider': 'grok',
                'script_text': settings.get('script', ''),
            }
            with open(meta_path, 'w', encoding='utf-8') as _mf:
                _grok_meta_json.dump(meta_obj, _mf, ensure_ascii=False, indent=2)
            _log(f'[grok_batch] metadata.json 저장 ({len(scene_data)}씬, subtitle_phrases 포함) → {meta_path}')
        except Exception as _me:
            _log_error(f'[grok_batch] metadata.json 저장 실패(자막 누락 위험): {_me}')

        # (c) progress.json current_step=6 저장 — 이어서 작업 / 재진입 복구용.
        #     StepByStepPipeline._save_progress(video_maker.py:6877-6902) 와 동일한 스키마로 직접 작성.
        #     pipeline 객체를 _start_grok_batch_image_generation 까지 끌고 오지 않으려고 inline.
        try:
            import json as _grok_prog_json
            from datetime import datetime as _grok_dt
            prog_path = os.path.join(task_out_dir, 'progress.json')
            existing = {}
            if os.path.exists(prog_path):
                try:
                    with open(prog_path, 'r', encoding='utf-8') as _pf:
                        existing = _grok_prog_json.load(_pf)
                except Exception:
                    pass
            prog_obj = {
                'task_id': task_id,
                'current_step': 6,
                'settings': settings or existing.get('settings', {}),
                'scenes': _s,
                'created_at': existing.get('created_at', _grok_dt.now().isoformat()),
                'updated_at': _grok_dt.now().isoformat(),
            }
            with open(prog_path, 'w', encoding='utf-8') as _pf:
                _grok_prog_json.dump(prog_obj, _pf, ensure_ascii=False, indent=2)
            _log(f'[grok_batch] progress.json 저장 (step=6, scenes={len(_s)})')
        except Exception as _pe:
            _log_error(f'[grok_batch] progress.json 저장 실패(이어서 작업 영향): {_pe}')
        if total_ok == total:
            task_status_store[task_id] = {
                "status": "completed",
                "progress": 100,
                "message": f"Grok 이미지 생성 완료: {total_ok}/{total}",
                "completed": True,
                "scene_assets": _a,
                "scenes": _s,  # [v7.3.3] 프론트가 _showStep6Done 에 전달 — 빈 배열이면 스토리보드 사라짐
            }
            _log(f'[grok_batch] ✅ 완료: {total_ok}/{total} (skip={skipped}) task={task_id[:12]} — scenes={len(_s)} assets={len(_a)}')
        else:
            task_status_store[task_id] = {
                "status": "error",
                "progress": 100,
                "message": f"일부 실패: {total_ok}/{total}",
                "completed": True,
                "error": err_msg or f"Grok 이미지 생성 일부 실패 ({total_ok}/{total})",
                "scene_assets": _a,
                "scenes": _s,
            }
            _log_error(f'[grok_batch] 부분 실패: {total_ok}/{total} (task={task_id[:12]}) — scenes={len(_s)} assets={len(_a)}')

    threading.Thread(target=_monitor, daemon=True).start()


@app.route('/api/step/run/<task_id>/<int:step_num>', methods=['POST'])
def api_step_run(task_id, step_num):
    """단계 실행 (step_num: 4=씬분할, 5=TTS, 6=이미지생성)"""
    global WHISK_SESSION_COOKIE
    try:
        vm = _get_video_maker()
        data = request.get_json() or {}

        # progress.json 에서 settings 로드
        progress = vm.load_step_progress(task_id, DATA_DIR)
        if not progress:
            return jsonify({'success': False, 'error': '진행 데이터가 없습니다. 처음부터 다시 시작해주세요.'}), 404

        settings = progress.get('settings', {})
        # [v7.5.2] 옛날 progress.json 에 dict 형 keywords 가 박혀있어도 즉시 정화.
        # 이거 안 하면 이어하기 task 가 dict 인 채로 video_maker.params 까지 흘러가서 Gemini 경로도 같은 폭탄.
        for _kw_key in ('character_keywords', 'style_keywords', 'char_style_keywords', 'additional_prompt'):
            if _kw_key in settings:
                settings[_kw_key] = _coerce_kw_str(settings.get(_kw_key))
        # [근본원인 진단] step run 시점 settings 검증 — 이어하기 후 progress.json 의 character_ref 가 살아있는지
        try:
            _cref_val = settings.get('character_ref') or settings.get('character_image_b64') or ''
            _ckwd_val = settings.get('character_keywords') or ''
            _sref_val = settings.get('style_ref') or settings.get('style_image_b64') or ''
            _skwd_val = settings.get('style_keywords') or ''
            _log_charref(f'━━━ [STEP/RUN/{step_num}] task={task_id}')
            _log_charref(f'  [STEP/RUN/{step_num}] progress.settings 로드: char_ref_len={len(_cref_val)} char_keywords_len={len(_ckwd_val)} style_ref_len={len(_sref_val)} style_keywords_len={len(_skwd_val)}')
            _ppath2 = os.path.join(DATA_DIR, 'static', 'outputs', task_id, 'progress.json')
            if os.path.exists(_ppath2):
                _log_charref(f'  [STEP/RUN/{step_num}] progress.json 파일 크기: {os.path.getsize(_ppath2)} bytes')
            # [근본원인 복구] 이어하기 task 가 keywords 비어있으면 즉시 동기 분석 + progress.json 덮어쓰기
            # 이 경로가 기존 저장된 task (이어하기) 를 살림. init 수정만으로는 기존 task 복구 안 됨.
            _needs_resave = False
            if _cref_val and not _ckwd_val and GEMINI_API_KEY:
                _log_charref(f'  [STEP/RUN/{step_num}] character_keywords 비어있음 → 즉시 분석 (이어하기 복구)')
                try:
                    # [v7.3.14] dict 반환: {'description', 'face_bbox', 'image_size'}
                    _rr = _analyze_character_image(_cref_val)
                    _new_ckwd = (_rr.get('description') if isinstance(_rr, dict) else _rr) or ''
                    _new_bbox = _rr.get('face_bbox') if isinstance(_rr, dict) else None
                    if _new_ckwd:
                        settings['character_keywords'] = _new_ckwd
                        _needs_resave = True
                        _log_charref(f'  [STEP/RUN/{step_num}] 복구 성공: character_keywords len={len(_new_ckwd)} preview={_new_ckwd[:80]} bbox={_new_bbox}')
                        # 이어작업 복구 시에도 Whisk 용 크롭본 생성
                        if _new_bbox and not settings.get('character_ref_cropped'):
                            try:
                                settings['character_ref_cropped'] = _crop_character_face(_cref_val, _new_bbox)
                                _log_charref(f'  [STEP/RUN/{step_num}] character_ref_cropped 생성 (resume, bbox={_new_bbox})')
                            except Exception as _ce:
                                _log_charref(f'  [STEP/RUN/{step_num}] character_ref_cropped 생성 실패: {_ce}')
                except Exception as _rerr:
                    _log_charref(f'  [STEP/RUN/{step_num}] 캐릭터 분석 실패: {_rerr}')
            if _sref_val and not _skwd_val and GEMINI_API_KEY:
                _log_charref(f'  [STEP/RUN/{step_num}] style_keywords 비어있음 → 즉시 분석 (이어하기 복구)')
                try:
                    _new_skwd = _analyze_style_image(_sref_val)
                    if _new_skwd:
                        settings['style_keywords'] = _new_skwd
                        _needs_resave = True
                        _log_charref(f'  [STEP/RUN/{step_num}] 복구 성공: style_keywords len={len(_new_skwd)} preview={_new_skwd[:80]}')
                except Exception as _srerr:
                    _log_charref(f'  [STEP/RUN/{step_num}] 화풍 분석 실패: {_srerr}')
            if _needs_resave:
                # progress.json 에 복구된 keywords 영구 저장 (다음 단계에서도 사용)
                try:
                    _resave_pipeline = vm.StepByStepPipeline(task_id, settings)
                    _resave_pipeline._save_progress(
                        current_step=progress.get('current_step', step_num),
                        scenes=progress.get('scenes'),
                        settings=settings
                    )
                    _log_charref(f'  [STEP/RUN/{step_num}] progress.json 복구 저장 완료')
                except Exception as _saverr:
                    _log_charref(f'  [STEP/RUN/{step_num}] progress 복구 저장 실패: {_saverr}')
        except Exception as _diage2:
            _log_charref(f'  [STEP/RUN/{step_num}] 진단 예외: {_diage2}')
        # API 키 보장
        settings['gemini_api_key'] = GEMINI_API_KEY
        settings['aws_polly_access_key'] = AWS_POLLY_ACCESS_KEY
        settings['aws_polly_secret_key'] = AWS_POLLY_SECRET_KEY
        settings['aws_polly_region'] = AWS_POLLY_REGION
        settings['elevenlabs_api_key'] = ELEVENLABS_API_KEY
        if settings.get('image_provider') == 'whisk' and WHISK_SESSION_COOKIE:
            # [v6.6.1] step 6(이미지생성) 전 Bearer 토큰 유효성 검증 + 만료 시 rookiepy 자동 재추출
            # 기존: 토큰 검증 없이 진행 → 전 씬 더미이미지 → 사용자가 뒤늦게 인지
            if step_num == 6:
                import requests as _sw_req
                def _sw_fetch_bearer(cookie):
                    try:
                        _r = _sw_req.get('https://labs.google/fx/api/auth/session',
                                         headers={'cookie': cookie, 'user-agent': 'Mozilla/5.0'}, timeout=8)
                        _d = _r.json()
                        return (_d.get('access_token') or _d.get('accessToken')
                                or _d.get('bearer') or _d.get('token'))
                    except Exception:
                        return None
                # [v7.3.0] session API에서 access_token + user 반환되면 유효
                # 기존 listProjects API가 404 반환(엔드포인트 변경)되어 session 응답 자체로 검증
                _sw_cookie = WHISK_SESSION_COOKIE
                _sw_token = _sw_fetch_bearer(_sw_cookie)

                if not _sw_token:
                    _log_error('[step/run whisk] Bearer 토큰 발급 실패, rookiepy 재추출 시도...', '')
                    try:
                        import rookiepy as _sw_rp
                        _new_cs = _sw_rp.chrome(domains=['labs.google'])
                        if _new_cs:
                            _new_cs_str = '; '.join(
                                f"{c['name']}={c['value']}" for c in _new_cs if c.get('name') and c.get('value'))
                            if _new_cs_str:
                                WHISK_SESSION_COOKIE = _new_cs_str
                                try:
                                    with open(CONFIG_PATH, 'r', encoding='utf-8') as _f:
                                        _cfg = json.load(_f)
                                    _cfg['whisk_session_cookie'] = _new_cs_str
                                    with open(CONFIG_PATH, 'w', encoding='utf-8') as _f:
                                        json.dump(_cfg, _f, ensure_ascii=False, indent=2)
                                except Exception:
                                    pass
                                _sw_cookie = _new_cs_str
                                _sw_token = _sw_fetch_bearer(_new_cs_str)
                    except Exception as _sw_rke:
                        _log_error(f'[step/run whisk] rookiepy 실패: {_sw_rke}', '')

                if not _sw_token:
                    return jsonify({'success': False, 'whisk_expired': True,
                                    'error': 'Whisk 인증이 만료되었습니다. 재로그인 후 다시 시도해주세요.'})

                settings['whisk_cookie'] = _sw_cookie
                settings['whisk_bearer'] = _sw_token
            else:
                settings['whisk_cookie'] = WHISK_SESSION_COOKIE
        settings['_server_port'] = request.host.split(':')[-1] if ':' in request.host else '7070'

        pipeline = vm.StepByStepPipeline(task_id, settings)

        if step_num == 4:
            # 씬 분할
            pipeline.start_scene_split()
        elif step_num == 5:
            # TTS: 프론트가 수정한 씬 데이터를 body 에서 받음
            scenes = data.get('scenes') or progress.get('scenes', [])
            # 교정본(tts_script)이 body에 있으면 settings에 반영 (init 이후 교정 시에도 적용)
            if data.get('tts_script'):
                settings['tts_script'] = data['tts_script']
                _log(f'[step5] tts_script 적용: {len(data["tts_script"])}자')
            # [v7.3.9] init 이후 사용자가 Step 3 목소리 설정을 바꾼 경우 body 로 받은 값을 반영.
            #   이전: _runStep(5) 가 tts_provider/voice 를 안 보내 init 시점 값만 사용 →
            #         UI 에서 ElevenLabs 선택해도 AWS Polly 로 음성 생성되는 버그.
            #   이후: body 에 들어온 tts_provider/voice/elevenlabs_model/tts_speed 로 settings 덮어쓰고
            #         progress.json 에도 영구 저장 (이어하기 시에도 유지).
            _tts_overrides = {}
            for _k in ('tts_provider', 'voice', 'elevenlabs_model', 'tts_speed'):
                if data.get(_k) is not None:
                    _tts_overrides[_k] = data[_k]
            if _tts_overrides:
                settings.update(_tts_overrides)
                _log(f'[step5] TTS settings override: {_tts_overrides}')
                # [v7.3.9] 중요: 여기서 새 StepByStepPipeline 을 만들면 안 됨.
                #   VideoMaker.__init__ 이 task_status_store[task_id] = self.status 로 덮어써서
                #   기존 pipeline 의 진행 상태가 끊어지고 프론트 폴링이 "시작 준비 중..." 에서 멈춤.
                #   기존 pipeline 객체로 _save_progress 호출 (settings 는 참조 공유이므로 pipeline.params 에도 반영됨).
                try:
                    pipeline._save_progress(
                        current_step=progress.get('current_step', step_num),
                        scenes=progress.get('scenes'),
                        settings=settings
                    )
                except Exception as _override_save_err:
                    _log_error(f'[step5] settings override 저장 실패: {_override_save_err}', '')
            _log(f'[step5/subtitle_phrases] 수신 씬 {len(scenes)}개')
            for _si, _sc in enumerate(scenes):
                _sp = _sc.get('subtitle_phrases') or []
                _narr = (_sc.get('narration') or '')[:30]
                _log(f'[step5/subtitle_phrases] 씬{_si}: subtitle_phrases {len(_sp)}개, narration="{_narr}"')
                for _pi, _ph in enumerate(_sp):
                    _pt = _ph.get('text') if isinstance(_ph, dict) else str(_ph)
                    _log(f'[step5/subtitle_phrases]   [{_pi}] "{_pt}"')
            pipeline.start_tts(scenes)
        elif step_num == 6:
            # 이미지 생성: 프론트가 확인한 씬 데이터를 body 에서 받음
            scenes = data.get('scenes') or progress.get('scenes', [])
            # [v4.6.4 Step D batch] image_provider=='grok' 이면 pipeline 우회, 큐 batch enqueue
            _provider = settings.get('image_provider', 'gemini')
            if _provider == 'grok':
                _log(f'[step/run step6 grok] 씬 {len(scenes)}개 batch 큐 enqueue')
                _start_grok_batch_image_generation(task_id, scenes, settings, DATA_DIR)
            elif _provider == 'flow':
                # [Flow v1.0] Flow 는 reCAPTCHA 토큰이 필요해서 백엔드 단독 처리 불가 → 프론트가 batch orchestration.
                # 여기서는 metadata.json 에 씬 + 설정 저장하고 task_status 를 'awaiting_flow_batches' 로 표시.
                # 프론트는 status 폴링 시 이 상태를 보고 /api/local/flow_batch_storyboard 를 batch 단위로 호출.
                _log(f'[step/run step6 flow] 씬 {len(scenes)}개 — frontend batch orchestration 위임')
                _start_flow_storyboard_prep(task_id, scenes, settings, DATA_DIR)
            else:
                pipeline.start_images(scenes)
        else:
            return jsonify({'success': False, 'error': f'알 수 없는 단계: {step_num}'}), 400

        _log(f'[step/run] task_id={task_id} step={step_num} started')
        return jsonify({'success': True, 'task_id': task_id})
    except Exception as e:
        _log_error(f'[step/run] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/step/status/<task_id>', methods=['GET'])
def api_step_status(task_id):
    """단계 실행 상태 폴링"""
    vm = _get_video_maker()
    status = vm.get_task_status(task_id)
    return jsonify(status)


@app.route('/api/step/save/<task_id>', methods=['POST'])
def api_step_save(task_id):
    """수동 저장 (사용자가 '저장 후 나가기' 클릭)
    누락 필드는 기존 progress.json 값을 보존한다 (빈 body 호출로 인한 파손 방지)."""
    try:
        vm = _get_video_maker()
        data = request.get_json() or {}

        progress = vm.load_step_progress(task_id, DATA_DIR) or {}

        # current_step: 요청에 없으면 기존 값 유지
        current_step = data.get('current_step') or progress.get('current_step') or 3
        # scenes: 요청에 없으면 None 으로 두어 _save_progress 가 기존 씬을 유지하도록
        scenes = data.get('scenes') if 'scenes' in data else None

        # settings: 요청 settings 가 있으면 사용, 없으면 기존 settings
        settings = dict(data.get('settings') or progress.get('settings') or {})
        # 교정본은 별도 필드로 받아 settings 에 병합 (위자드 step5 textarea 내용)
        if data.get('tts_script'):
            settings['tts_script'] = data['tts_script']

        pipeline = vm.StepByStepPipeline(task_id, settings)
        pipeline._save_progress(current_step=current_step, scenes=scenes, settings=settings)

        # [근본원인 진단] save 시점에 character_ref 보존 여부
        try:
            _scref = settings.get('character_ref') or settings.get('character_image_b64') or ''
            _sckwd = settings.get('character_keywords') or ''
            _ssref = settings.get('style_ref') or settings.get('style_image_b64') or ''
            _log_charref(f'━━━ [STEP/SAVE] task={task_id} step={current_step}')
            _log_charref(f'  [STEP/SAVE] settings 보존 후: char_ref_len={len(_scref)} char_keywords_len={len(_sckwd)} style_ref_len={len(_ssref)}')
            _ppath3 = os.path.join(DATA_DIR, 'static', 'outputs', task_id, 'progress.json')
            if os.path.exists(_ppath3):
                _log_charref(f'  [STEP/SAVE] progress.json 파일 크기: {os.path.getsize(_ppath3)} bytes')
        except Exception as _diage3:
            _log_charref(f'  [STEP/SAVE] 진단 예외: {_diage3}')

        _log(f'[step/save] task_id={task_id} step={current_step} scenes={"keep" if scenes is None else len(scenes)} tts_script={"yes" if settings.get("tts_script") else "no"}')
        return jsonify({'success': True})
    except Exception as e:
        _log_error(f'[step/save] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/step/check_resume', methods=['GET'])
def api_step_check_resume():
    """미완료 작업 탐색"""
    try:
        vm = _get_video_maker()
        progress = vm.find_latest_step_progress(DATA_DIR)
        if progress:
            step = progress.get('current_step', 0)
            task_id = progress.get('task_id', '')
            updated = progress.get('updated_at', '')
            script_preview = (progress.get('settings', {}).get('script', '') or '')[:60]
            scene_count = len(progress.get('scenes', []))
            return jsonify({
                'found': True,
                'task_id': task_id,
                'current_step': step,
                'updated_at': updated,
                'script_preview': script_preview,
                'scene_count': scene_count,
                'settings': progress.get('settings', {}),
            })
        return jsonify({'found': False})
    except Exception as e:
        _log_error(f'[step/check_resume] {e}', traceback.format_exc())
        return jsonify({'found': False, 'error': str(e)})


@app.route('/api/step/load/<task_id>', methods=['GET'])
def api_step_load(task_id):
    """저장된 progress.json 전체 로드"""
    try:
        vm = _get_video_maker()
        progress = vm.load_step_progress(task_id, DATA_DIR)
        if not progress:
            return jsonify({'success': False, 'error': '저장된 데이터가 없습니다.'}), 404

        # [v7.3.15] progress.json 의 scenes 가 비어있으면 metadata.json + 실제 audio 파일에서 보강.
        # 이유: 편집기 → 뒤로 진입 시 progress.scenes 가 비어있는 케이스(위자드 미경유 task / 편집기 저장이
        #       metadata.json 만 갱신) 에서 _resumeTask 가 stepAudio 채우지 못해 idle 패널만 표시됨.
        try:
            _scenes = progress.get('scenes') or []
            _need_fallback = (not _scenes) or all(not (s.get('audio_url') or s.get('audio_path')) for s in _scenes)
            if _need_fallback:
                _meta_path = os.path.join(DATA_DIR, 'static', 'outputs', task_id, 'metadata.json')
                if os.path.exists(_meta_path):
                    with open(_meta_path, 'r', encoding='utf-8') as _mf:
                        _meta = json.load(_mf)
                    _meta_scenes = _meta.get('scenes') or []
                    if _meta_scenes:
                        # audio_url 보강: 파일시스템 스캔 후 step_scene_N.mp3 / scene_N.mp3 매칭
                        _task_dir = os.path.join(DATA_DIR, 'static', 'outputs', task_id)
                        for _i, _ms in enumerate(_meta_scenes):
                            if not _ms.get('audio_url'):
                                _candidates = [
                                    f'step_scene_{_i+1}.mp3',
                                    f'scene_{_i+1}.mp3',
                                    f'audio_{_i+1}.mp3',
                                ]
                                for _cand in _candidates:
                                    if os.path.exists(os.path.join(_task_dir, _cand)):
                                        _ms['audio_url'] = f'/static/outputs/{task_id}/{_cand}'
                                        break
                            # image_url 보강: scene_N.png 매칭
                            if not _ms.get('image_url') and not _ms.get('image_path'):
                                for _ext in ('png', 'jpg', 'jpeg', 'webp'):
                                    _img = f'scene_{_i+1}.{_ext}'
                                    if os.path.exists(os.path.join(_task_dir, _img)):
                                        _ms['image_url'] = f'/static/outputs/{task_id}/{_img}'
                                        break
                            # scene_number 보장
                            _ms.setdefault('scene_number', _i + 1)
                        progress['scenes'] = _meta_scenes
                        # current_step 도 metadata 기준으로 음성 완료 단계(5) 이상으로 보정
                        _has_audio_now = any(s.get('audio_url') for s in _meta_scenes)
                        if _has_audio_now and (progress.get('current_step') or 0) < 5:
                            progress['current_step'] = 5
                        _log_charref(f'  [STEP/LOAD] scenes 보강: metadata.json {len(_meta_scenes)}개 사용, audio_매칭={_has_audio_now}')
        except Exception as _fbe:
            _log_charref(f'  [STEP/LOAD] scenes 보강 실패: {_fbe}')

        # [추적] 이어작업 진입 시점 keywords 길이 확인 (영구 저장된 progress.json 의 상태)
        try:
            _s = progress.get('settings', {}) or {}
            _log_charref(
                f'━━━ [STEP/LOAD] task={task_id} '
                f'char_ref_len={len(_s.get("character_ref","") or "")} '
                f'char_keywords_len={len(_s.get("character_keywords","") or "")} '
                f'style_ref_len={len(_s.get("style_ref","") or "")} '
                f'style_keywords_len={len(_s.get("style_keywords","") or "")} '
                f'char_token={_s.get("character_ref_token","")} '
                f'style_token={_s.get("style_ref_token","")} '
                f'current_step={progress.get("current_step")}'
            )
        except Exception as _le:
            _log_charref(f'  [STEP/LOAD] 진단 로그 예외: {_le}')
        return jsonify({'success': True, 'data': progress})
    except Exception as e:
        _log_error(f'[step/load] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/step/regen_image/<task_id>/<int:scene_idx>', methods=['POST'])
def api_step_regen_image(task_id, scene_idx):
    """스토리보드 단계에서 특정 씬 이미지만 재생성
    - Gemini / Whisk / Flow 분기 그대로 사용
    - character_ref / style_ref / style_keywords 원본 설정 그대로 적용
    """
    global WHISK_SESSION_COOKIE
    try:
        vm = _get_video_maker()
        data = request.get_json() or {}

        progress = vm.load_step_progress(task_id, DATA_DIR)
        if not progress:
            return jsonify({'success': False, 'error': '진행 데이터가 없습니다.'}), 404

        settings = progress.get('settings', {})
        scenes = data.get('scenes') or progress.get('scenes', [])

        # [Flow v1.2] progress.json 에 scenes 비어있으면 metadata.json 으로 폴백
        # (_start_flow_storyboard_prep 가 metadata 만 갱신하는 케이스 대응)
        if not scenes:
            try:
                _meta_path_re = os.path.join(DATA_DIR, 'static', 'outputs', task_id, 'metadata.json')
                if os.path.isfile(_meta_path_re):
                    with open(_meta_path_re, 'r', encoding='utf-8') as _mf:
                        _meta = json.load(_mf)
                    scenes = _meta.get('scenes') or []
                    if scenes:
                        progress['scenes'] = scenes
                        if _meta.get('image_provider') and not settings.get('image_provider'):
                            settings['image_provider'] = _meta['image_provider']
                        if _meta.get('flow_model') and not settings.get('flow_model'):
                            settings['flow_model'] = _meta['flow_model']
            except Exception as _e_mf:
                _log_error(f'[step/regen_image] metadata 폴백 실패: {_e_mf}', '')

        # ── 1. ref 이미지 복원 (progress.json에 누락된 경우 토큰으로 재해석) ─
        saved_assets_path = os.path.join(DATA_DIR, 'saved_assets.json')
        for key in ('style_ref', 'character_ref'):
            if settings.get(key):
                continue  # 이미 이미지 데이터 있음
            token = settings.get(f'{key}_token')
            if not token:
                continue
            resolved = False
            if os.path.exists(saved_assets_path):
                try:
                    with open(saved_assets_path, 'r', encoding='utf-8') as _f:
                        asset_list = json.load(_f)
                    if isinstance(asset_list, dict):
                        asset_list = asset_list.get('assets', [])
                    for asset in asset_list:
                        if asset.get('token') == token or asset.get('id') == token:
                            img_data = asset.get('image_data', '')
                            if not img_data and asset.get('url'):
                                try:
                                    img_path = os.path.join(DATA_DIR, asset['url'].lstrip('/'))
                                    if os.path.exists(img_path):
                                        import base64 as _b64
                                        with open(img_path, 'rb') as _bf:
                                            _b64_str = _b64.b64encode(_bf.read()).decode('utf-8')
                                        ext = os.path.splitext(img_path)[1].lower()
                                        mime = 'image/png' if ext == '.png' else ('image/webp' if ext == '.webp' else 'image/jpeg')
                                        img_data = f"data:{mime};base64,{_b64_str}"
                                except Exception:
                                    pass
                            if img_data:
                                settings[key] = img_data
                            # [v7.5.2] dict 흘러들어오는 사고 차단 (saved_assets 클라우드 복구 경로)
                            if key == 'style_ref' and asset.get('analyzed_text'):
                                settings['style_keywords'] = _coerce_kw_str(asset['analyzed_text'])
                            elif key == 'character_ref':
                                if asset.get('analyzed_text') and not settings.get('character_keywords'):
                                    settings['character_keywords'] = _coerce_kw_str(asset['analyzed_text'])
                                if asset.get('char_style_text') and not settings.get('char_style_keywords'):
                                    settings['char_style_keywords'] = _coerce_kw_str(asset['char_style_text'])
                            resolved = True
                            break
                except Exception:
                    pass
            if not resolved and token in _ref_image_store:
                stored = _ref_image_store[token]
                if stored.get('data'):
                    settings[key] = stored['data']
                # [v7.5.2] dict 흘러들어오는 사고 차단
                if key == 'style_ref' and stored.get('text') and not settings.get('style_keywords'):
                    settings['style_keywords'] = _coerce_kw_str(stored['text'])
                elif key == 'character_ref':
                    if stored.get('text') and not settings.get('character_keywords'):
                        settings['character_keywords'] = _coerce_kw_str(stored['text'])
                    if stored.get('char_style_text') and not settings.get('char_style_keywords'):
                        settings['char_style_keywords'] = _coerce_kw_str(stored['char_style_text'])

        # ── 2. API 키 주입 ───────────────────────────────────────────────────
        settings['gemini_api_key'] = GEMINI_API_KEY
        settings['aws_polly_access_key'] = AWS_POLLY_ACCESS_KEY
        settings['aws_polly_secret_key'] = AWS_POLLY_SECRET_KEY
        settings['aws_polly_region'] = AWS_POLLY_REGION
        settings['elevenlabs_api_key'] = ELEVENLABS_API_KEY

        # ★ 프론트에서 씬별 provider 오버라이드 가능 (whisk 실패 시 gemini로 전환 등)
        image_provider = data.get('provider_override') or settings.get('image_provider', 'gemini')

        # [Step F v4.6.5] Grok 분기 — 스토리보드 씬별 재생성
        if image_provider == 'grok':
            target_scene = None
            for sc in scenes:
                if int(sc.get('scene_number', 0)) == int(scene_idx) + 1 or int(sc.get('index', -1)) == int(scene_idx):
                    target_scene = sc
                    break
            if not target_scene and scene_idx < len(scenes):
                target_scene = scenes[scene_idx]
            scene_num = int(scene_idx) + 1
            # [v7.5.4] 이전: data.get('prompt') 만 봄 → 프론트가 image_prompt 키로 보내므로 항상 None
            #               → fallback 으로 progress.json 의 옛 image_prompt 사용 → textarea 한글편집/재번역 무시
            # 변경: image_prompt 키 우선, prompt 키도 호환 유지 → 프론트 편집값이 정상 반영
            # 왜: 다른 분기(Flow line 12722 / Whisk·Gemini line 12873)는 이미 image_prompt 받는데 Grok 만 누락
            prompt_text = (data.get('image_prompt') or data.get('prompt') or
                           (target_scene.get('image_prompt') if target_scene else '') or
                           (target_scene.get('prompt') if target_scene else '') or
                           (target_scene.get('narration') if target_scene else '') or '').strip()
            char_kw = settings.get('character_keywords', '')
            # [v7.5.4] 향후 프론트가 화풍 편집 UI 를 추가해 style_keywords 를 body 에 보낼 때 대비.
            # 지금은 UI 가 없어 클라이언트 값이 안 들어오지만, Grok/Flow 분기 일관성 + 같은 결의 키 불일치 사고 방지.
            # [v7.5.10] 화풍 폴백 추가 — 사용자가 프리셋만 고른 경우 settings.style_keywords 비어있어
            #            'Style: ...' 미부착 → 단일 씬 재생성 시 화풍 미적용. _start_grok_batch_image_generation 와 동일 폴백.
            style_kw = data.get('style_keywords') or (settings.get('style_keywords') or '').strip()
            if not style_kw:
                _csk = (settings.get('char_style_keywords') or '').strip()
                _sm  = (settings.get('style_mode') or 'preset').strip()
                _sp  = settings.get('style') or ''
                if _sm == 'custom' and _csk:
                    style_kw = _csk
                elif _sp:
                    try:
                        style_kw = _get_video_maker().STYLE_PROMPTS.get(_sp, _sp)
                    except Exception:
                        style_kw = _sp
            # [v7.3.9] [CHAR] 포함 씬에만 캐릭터·레퍼런스 주입 (배경/타인/개념 씬엔 순수 씬 프롬프트)
            _has_char_in_scene = '[CHAR]' in prompt_text
            if _has_char_in_scene and char_kw:
                # [bugfix] 이전: Main Character: {kw}. Scene: {kw가 이미 들어간 프롬프트} → char_kw 중복으로 캐릭터 두 개 생성
                # 변경: prefix 제거, [CHAR] 치환만 → char_kw 한 번만 등장
                prompt_text = prompt_text.replace('[CHAR]', char_kw)
            elif _has_char_in_scene:
                prompt_text = prompt_text.replace('[CHAR]', 'the main character')
            # [CHAR] 없으면 순수 씬 프롬프트 그대로 사용
            if style_kw:
                prompt_text = f"{prompt_text}. Style: {style_kw}"
            _log(f'[step_regen_image grok] task={task_id[:12]} scene={scene_num} prompt_len={len(prompt_text)} has_char={_has_char_in_scene}')
            url, err = _grok_single_image_generate(
                task_id, scene_num, prompt_text,
                ratio=settings.get('ratio', '9:16'),
                # [v7.3.9] 레퍼런스 이미지도 [CHAR] 씬에만 전달 — 배경 씬엔 None
                image_ref_base64=(settings.get('character_ref') if _has_char_in_scene else None),
                timeout_sec=300,  # [v7.3.4] 180s → 300s (Grok 생성 지연 대응)
            )
            if url:
                return jsonify({'success': True, 'image_url': url, 'provider': 'grok'})
            return jsonify({'success': False, 'error': err or 'Grok 실패', 'provider': 'grok'}), 500

        # ── 3. Whisk: Bearer 토큰 재검증 (만료 시 rookiepy 재추출) ───────────
        if image_provider == 'whisk':
            if not WHISK_SESSION_COOKIE:
                return jsonify({'success': False, 'whisk_expired': True, 'error': 'Whisk 인증 정보가 없습니다. 설정에서 Google 로그인을 해주세요.'}), 400
            import requests as _sw_req
            def _sw_fetch_bearer(cookie):
                try:
                    _r = _sw_req.get('https://labs.google/fx/api/auth/session',
                                     headers={'cookie': cookie, 'user-agent': 'Mozilla/5.0'}, timeout=8)
                    _log_error(f'[regen_image/whisk] session API 응답: status={_r.status_code}, body={_r.text[:200]}', '')
                    _d = _r.json()
                    return (_d.get('access_token') or _d.get('accessToken')
                            or _d.get('bearer') or _d.get('token'))
                except Exception as _e:
                    _log_error(f'[regen_image/whisk] session API 예외: {_e}', '')
                    return None
            # [v7.2.10] tokeninfo 검증 제거: session API에서 Bearer 발급되면 유효한 것
            # 기존: tokeninfo API 추가 호출 → 타임아웃/네트워크 문제 시 유효한 토큰도 거부됨
            # video_maker.py도 tokeninfo 없이 Bearer 직접 사용 중
            _sw_cookie = WHISK_SESSION_COOKIE
            _sw_token = _sw_fetch_bearer(_sw_cookie)

            if not _sw_token:
                _log_error('[regen_image/whisk] Bearer 토큰 발급 실패, rookiepy 재추출 시도...', '')
                try:
                    import rookiepy as _sw_rp
                    _new_cs = _sw_rp.chrome(domains=['labs.google'])
                    if _new_cs:
                        _new_cs_str = '; '.join(
                            f"{c['name']}={c['value']}" for c in _new_cs if c.get('name') and c.get('value'))
                        if _new_cs_str:
                            WHISK_SESSION_COOKIE = _new_cs_str
                            try:
                                with open(CONFIG_PATH, 'r', encoding='utf-8') as _f:
                                    _cfg = json.load(_f)
                                _cfg['whisk_session_cookie'] = _new_cs_str
                                with open(CONFIG_PATH, 'w', encoding='utf-8') as _f:
                                    json.dump(_cfg, _f, ensure_ascii=False, indent=2)
                            except Exception:
                                pass
                            _sw_cookie = _new_cs_str
                            _sw_token = _sw_fetch_bearer(_new_cs_str)
                except Exception as _sw_rke:
                    _log_error(f'[regen_image/whisk] rookiepy 실패: {_sw_rke}', '')

            if not _sw_token:
                return jsonify({'success': False, 'whisk_expired': True,
                                'error': 'Whisk 인증이 만료되었습니다. 재로그인 후 다시 시도해주세요.'})

            settings['whisk_cookie'] = _sw_cookie
            settings['whisk_bearer'] = _sw_token or ''

        # ── [Flow v1.0] Flow 분기 — 스토리보드 단일 씬 재생성 ───────────────────
        if image_provider == 'flow':
            if scene_idx < 0 or scene_idx >= len(scenes):
                return jsonify({'success': False, 'error': '잘못된 씬 인덱스입니다.'}), 400
            target_scene = scenes[scene_idx]
            if not WHISK_SESSION_COOKIE:
                return jsonify({'success': False, 'whisk_expired': True,
                                'error': 'Google 로그인 필요 (Whisk 인증 사용).', 'provider': 'flow'}), 400
            if not FLOW_PROJECT_ID:
                return jsonify({'success': False, 'error': 'Flow 프로젝트 ID 미설정.', 'provider': 'flow'}), 400

            import time as _flow_re_t, random as _flow_re_rnd, uuid as _flow_re_u, base64 as _flow_re_b64
            import requests as _flow_re_req

            # flow_model: data → settings → metadata → 기본 banana-pro
            _flow_model_re = (data.get('flow_model') or settings.get('flow_model') or 'banana-pro').strip().lower()
            ratio_re = settings.get('ratio', '9:16')

            # 프롬프트 빌드 ([CHAR] 치환 + style suffix)
            _char_kw  = settings.get('character_keywords', '') or ''
            _style_kw = settings.get('style_keywords', '') or ''
            _addl     = settings.get('additional_prompt', '') or ''
            base_pr = (data.get('prompt') or data.get('image_prompt') or target_scene.get('image_prompt') or '').strip()
            # [v7.x bug fix] character_on 결정 우선순위: body → target_scene
            # (progress.json 의 stale 데이터 회피 — 프론트의 최신 토글 상태 절대 우선)
            _body_char_on = data.get('character_on')
            if isinstance(_body_char_on, bool):
                _scene_char_on = _body_char_on
            else:
                _scene_char_on = target_scene.get('character_on')
            _user_off = (_scene_char_on is False)
            if _user_off:
                _has_char = False
                # 잔여 [CHAR] 제거 (AI 프롬프트 버튼 안 누른 케이스 대응)
                base_pr = base_pr.replace('[CHAR]', '').replace('  ', ' ').strip()
            else:
                _has_char = '[CHAR]' in base_pr or bool(_scene_char_on)
                if '[CHAR]' in base_pr:
                    base_pr = base_pr.replace('[CHAR]', _char_kw or 'the main character')
            full_pr = base_pr
            if _style_kw: full_pr = f"{full_pr}, {_style_kw}"
            if _addl:     full_pr = f"{full_pr}, {_addl}"
            # [v7.5.1] Nano Banana 계열은 한글 텍스트 출력 깔끔 → "no text" 제한 제거.
            # imagen4 는 한글 깨짐 → 기존대로 "no text" 유지.
            if _flow_model_re not in ('banana-pro', 'banana2'):
                full_pr = f"{full_pr}, no text or letters in image"

            # reCAPTCHA 토큰 (확장 폴링)
            try:
                _re_token = _flow_request_recaptcha_token(action='IMAGE_GENERATION', timeout_sec=60)
            except Exception as _re_err:
                return jsonify({'success': False, 'error': f'reCAPTCHA 발급 실패: {_re_err}', 'provider': 'flow'}), 500

            _re_bearer = _flow_get_bearer()
            if not _re_bearer:
                return jsonify({'success': False, 'whisk_expired': True,
                                'error': 'Flow Bearer 발급 실패.', 'provider': 'flow'}), 400

            # 캐릭터 레퍼런스 업로드 (있을 때만)
            _re_image_inputs = []
            _char_ref_b64 = settings.get('character_ref') or ''
            if _has_char and isinstance(_char_ref_b64, str) and _char_ref_b64.startswith('data:image'):
                try:
                    _b64_part = _char_ref_b64.split(',', 1)[1] if ',' in _char_ref_b64 else _char_ref_b64
                    _mid = _flow_upload_image(_re_bearer, FLOW_PROJECT_ID, _b64_part)
                    if _mid:
                        _re_image_inputs.append({'name': _mid})
                except Exception as _e_ref:
                    _log_error(f'[step/regen_image flow] ref upload 실패: {_e_ref}', '')

            # Flow API 호출
            _re_session_id = ';' + str(int(_flow_re_t.time() * 1000))
            _re_client_ctx = {
                'recaptchaContext': {'token': _re_token, 'applicationType': 'RECAPTCHA_APPLICATION_TYPE_WEB'},
                'projectId': FLOW_PROJECT_ID, 'tool': 'PINHOLE', 'sessionId': _re_session_id,
            }
            _re_payload = {
                'clientContext': _re_client_ctx,
                'mediaGenerationContext': {'batchId': str(_flow_re_u.uuid4())},
                'useNewMedia': True,
                'requests': [{
                    'clientContext': _re_client_ctx,
                    'imageModelName': _FLOW_MODELS.get(_flow_model_re, _FLOW_MODELS['banana-pro']),
                    'imageAspectRatio': _FLOW_ASPECT.get(ratio_re or '9:16', _FLOW_ASPECT['9:16']),
                    'structuredPrompt': {'parts': [{'text': full_pr}]},
                    'seed': _flow_re_rnd.randint(0, 2147483647),
                    'imageInputs': _re_image_inputs,
                }],
            }
            try:
                # [v7.6.0] 헤더 패딩 — 편집기/단계별 Flow 재생성 분기. 다른 호출지와 동일 헤더 세트.
                _re_resp = _flow_re_req.post(
                    f'{_FLOW_ENDPOINT_BASE}/projects/{FLOW_PROJECT_ID}/flowMedia:batchGenerateImages',
                    headers={
                        'Authorization':       f'Bearer {_re_bearer}',
                        'Content-Type':        'application/json',
                        'Origin':              'https://labs.google',
                        'Referer':             'https://labs.google/fx/tools/flow',
                        'User-Agent':          'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36',
                        'Accept':              '*/*',
                        'Accept-Language':     'ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7',
                        'Sec-Ch-Ua':           '"Chromium";v="130", "Google Chrome";v="130", "Not?A_Brand";v="99"',
                        'Sec-Ch-Ua-Mobile':    '?0',
                        'Sec-Ch-Ua-Platform':  '"Windows"',
                        'Sec-Fetch-Dest':      'empty',
                        'Sec-Fetch-Mode':      'cors',
                        'Sec-Fetch-Site':      'same-origin',
                    },
                    json=_re_payload, timeout=180,
                )
                if not _re_resp.ok:
                    return jsonify({'success': False, 'error': f'Flow API {_re_resp.status_code}: {_re_resp.text[:300]}', 'provider': 'flow'}), 500
                _re_result = _re_resp.json()
            except Exception as _e_api:
                return jsonify({'success': False, 'error': f'Flow 호출 실패: {_e_api}', 'provider': 'flow'}), 500

            # 첫 이미지 추출
            _re_img_bytes = None
            for _re_item in _re_result.get('media', []):
                _g = (_re_item.get('image') or {}).get('generatedImage') or {}
                if _g.get('fifeUrl'):
                    try:
                        _ir = _flow_re_req.get(_g['fifeUrl'], timeout=30)
                        if _ir.ok:
                            _re_img_bytes = _ir.content
                            break
                    except Exception:
                        continue
                elif _g.get('encodedImage') or _g.get('imageBytes'):
                    _re_img_bytes = _flow_re_b64.b64decode(_g.get('encodedImage') or _g.get('imageBytes'))
                    break
            if not _re_img_bytes:
                return jsonify({'success': False, 'error': 'Flow 응답에 이미지 데이터 없음', 'provider': 'flow'}), 500

            # 저장
            _scene_num = int(target_scene.get('scene_number', scene_idx + 1))
            _task_dir_re = os.path.join(DATA_DIR, 'static', 'outputs', task_id)
            _out_path = os.path.join(_task_dir_re, f'scene_{_scene_num}.png')
            try:
                with open(_out_path, 'wb') as _wf:
                    _wf.write(_re_img_bytes)
            except Exception as _e_save:
                return jsonify({'success': False, 'error': f'이미지 저장 실패: {_e_save}', 'provider': 'flow'}), 500

            # metadata.json image_url 갱신
            try:
                _meta_p = os.path.join(_task_dir_re, 'metadata.json')
                if os.path.isfile(_meta_p):
                    with open(_meta_p, 'r', encoding='utf-8') as _mf:
                        _md = json.load(_mf)
                    for _ms in _md.get('scenes', []):
                        if int(_ms.get('scene_number', 0)) == _scene_num:
                            _ms['image_url']    = f'/static/outputs/{task_id}/scene_{_scene_num}.png?v={int(_flow_re_t.time())}'
                            _ms['image_failed'] = False
                            break
                    with open(_meta_p, 'w', encoding='utf-8') as _mf:
                        json.dump(_md, _mf, ensure_ascii=False, indent=2)
            except Exception:
                pass

            return jsonify({
                'success': True,
                'image_url': f'/static/outputs/{task_id}/scene_{_scene_num}.png?v={int(_flow_re_t.time())}',
                'provider': 'flow',
                'flow_model': _flow_model_re,
            })

        if scene_idx < 0 or scene_idx >= len(scenes):
            return jsonify({'success': False, 'error': '잘못된 씬 인덱스입니다.'}), 400

        target_scene = scenes[scene_idx]
        task_id_str = str(uuid.uuid4())[:8]

        # 독립 task_id로 파이프라인 생성 (메인 task 상태 덮어쓰기 방지)
        pipeline = vm.StepByStepPipeline(task_id_str, settings)

        ratio = settings.get('ratio', '9:16')
        task_dir = os.path.join(DATA_DIR, 'static', 'outputs', task_id)

        # audio_path 복원
        audio_url = target_scene.get('audio_url', '')
        audio_path_abs = ''
        if audio_url:
            fname = os.path.basename(audio_url)
            audio_path_abs = os.path.join(task_dir, fname)

        # 프론트에서 수정된 프롬프트 수신 → 없으면 원본 사용
        custom_prompt = data.get('image_prompt', '').strip()
        scene_obj = [{
            'scene_number': target_scene.get('scene_number', scene_idx + 1),
            'narration': target_scene.get('narration', ''),
            'image_prompt': custom_prompt or target_scene.get('image_prompt', ''),
            'visual_direction': target_scene.get('visual_direction', ''),
            'audio_path': audio_path_abs if os.path.exists(audio_path_abs) else '',
            'audio_duration': target_scene.get('audio_duration', 3.0),
        }]

        def _do_regen():
            try:
                # ★ 재생성 시 기존 이미지 삭제 (더미 이미지가 있으면 "이미 존재 → 스킵" 방지)
                _scene_num = scene_obj[0].get('scene_number', scene_idx + 1)
                _old_img = os.path.join(task_dir, f'scene_{_scene_num}.png')
                if os.path.exists(_old_img):
                    try:
                        os.remove(_old_img)
                        _log(f'[regen_image] 기존 이미지 삭제: {_old_img}')
                    except Exception:
                        pass

                if image_provider == 'whisk':
                    result = pipeline._generate_images_whisk(scene_obj, ratio, task_dir)
                else:
                    result = pipeline._generate_images_gemini_flash(scene_obj, ratio, task_dir)
                sc = result[0] if result else {}
                image_path = sc.get('image_path', '')
                image_url = ''
                if image_path and os.path.exists(image_path):
                    image_url = f"/static/outputs/{task_id}/{os.path.basename(image_path)}"
                vm.task_status_store[task_id_str] = {
                    'status': 'done', 'completed': True, 'progress': 100,
                    'scenes': [{
                        'image_url': image_url,
                        'image_path': image_path,
                        'image_prompt': scene_obj[0]['image_prompt'],
                    }],
                    'scene_idx': scene_idx,
                }
            except Exception as _e:
                _log_error(f'[regen_image/_do_regen] {_e}', traceback.format_exc())
                vm.task_status_store[task_id_str] = {
                    'status': 'error', 'completed': True,
                    'error': str(_e), 'scene_idx': scene_idx,
                }

        vm.task_status_store[task_id_str] = {'status': 'running', 'completed': False, 'progress': 0}
        import threading as _th
        _th.Thread(target=_do_regen, daemon=True).start()

        return jsonify({'success': True, 'regen_task_id': task_id_str})
    except Exception as e:
        _log_error(f'[step/regen_image] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/step/regen_audio/<task_id>/<int:scene_idx>', methods=['POST'])
def api_step_regen_audio(task_id, scene_idx):
    """음성 확인 단계에서 특정 씬 오디오만 재생성"""
    try:
        vm = _get_video_maker()
        data = request.get_json() or {}

        progress = vm.load_step_progress(task_id, DATA_DIR)
        if not progress:
            return jsonify({'success': False, 'error': '진행 데이터가 없습니다.'}), 404

        settings = progress.get('settings', {})
        scenes = data.get('scenes') or progress.get('scenes', [])
        settings['gemini_api_key'] = GEMINI_API_KEY
        settings['aws_polly_access_key'] = AWS_POLLY_ACCESS_KEY
        settings['aws_polly_secret_key'] = AWS_POLLY_SECRET_KEY
        settings['aws_polly_region'] = AWS_POLLY_REGION
        settings['elevenlabs_api_key'] = ELEVENLABS_API_KEY

        if scene_idx < 0 or scene_idx >= len(scenes):
            return jsonify({'success': False, 'error': '잘못된 씬 인덱스입니다.'}), 400

        target_scene = scenes[scene_idx]
        voice = settings.get('voice', 'nova')
        task_dir = os.path.join(DATA_DIR, 'static', 'outputs', task_id)
        task_id_str = str(uuid.uuid4())[:8]
        pipeline = vm.StepByStepPipeline(task_id, settings)

        scene_obj = [{
            'scene_number': target_scene.get('scene_number', scene_idx + 1),
            'narration': target_scene.get('narration', ''),
            'image_prompt': target_scene.get('image_prompt', ''),
        }]

        def _do_regen_audio():
            try:
                result = pipeline._synthesize_audio_scenes(scene_obj, voice, task_dir)
                sc = result[0] if result else {}
                audio_path = sc.get('audio_path', '')
                audio_url = ''
                if audio_path and os.path.exists(audio_path):
                    audio_url = f"/static/outputs/{task_id}/{os.path.basename(audio_path)}"
                vm.task_status_store[task_id_str] = {
                    'status': 'completed', 'completed': True, 'progress': 100,
                    'audio_url': audio_url,
                    'audio_duration': round(float(sc.get('audio_duration', 3.0)), 2),
                    'scene_idx': scene_idx,
                }
            except Exception as _e:
                vm.task_status_store[task_id_str] = {
                    'status': 'error', 'completed': True,
                    'error': str(_e), 'scene_idx': scene_idx,
                }

        vm.task_status_store[task_id_str] = {'status': 'running', 'completed': False, 'progress': 0}
        import threading as _th
        _th.Thread(target=_do_regen_audio, daemon=True).start()

        return jsonify({'success': True, 'regen_task_id': task_id_str})
    except Exception as e:
        _log_error(f'[step/regen_audio] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/step/regen_prompt_for_scene', methods=['POST'])
def api_step4_regen_prompt():
    """씬 합치기/나누기/AI재생성 후 이미지 프롬프트 재생성 (Gemini)
    context_scenes: [{'role': 'prev'|'next', 'narration': '...', 'image_prompt': '...'}, ...]
    """
    try:
        import json as _json
        data = request.get_json() or {}
        task_id = data.get('task_id', '')
        narrations = data.get('narrations', [])
        context_scenes = data.get('context_scenes', [])  # 전후 씬 컨텍스트
        user_direction = data.get('user_direction', '').strip()  # 사용자 한글 방향 입력
        # [v7.3.9] 캐릭터 토글: None=AI 자동 판정, True=이 씬에 강제 포함, False=이 씬에서 강제 제거
        # 이유: 4단계 UI 에서 사용자가 "👤 캐릭터 넣기/빼기" 토글로 Gemini 판정을 덮어쓸 수 있어야 함
        force_character = data.get('force_character', None)

        if not narrations:
            return jsonify({'success': False, 'error': '나레이션이 없습니다.'}), 400

        api_key = GEMINI_API_KEY
        if not api_key:
            return jsonify({'success': False, 'error': 'Gemini API 키가 없습니다.'}), 400

        ratio = '9:16'
        style_keywords = 'cinematic, photorealistic'
        character_keywords = ''
        char_style_keywords = ''
        image_provider = 'gemini'
        # [근본원인 수정] 초기 씬 분할과 판정 통일: character_ref (이미지 b64) 존재만으로도
        # [CHAR] 지시 활성화. 이전엔 character_keywords (분석 텍스트)만 봐서, 이미지 분석 실패
        # 또는 타이밍 이슈로 keywords 가 비면 합치기 재생성 시 Gemini 가 [CHAR] 지시 못 받고
        # 일반 묘사 생성 → 캐릭터 사라짐.
        has_char_ref = False
        # [Phase1] 캐릭터 역할 기본값 (progress 없거나 미설정 시 protagonist)
        character_role = 'protagonist'
        if task_id:
            vm = _get_video_maker()
            progress = vm.load_step_progress(task_id, DATA_DIR)
            if progress:
                settings = progress.get('settings', {})
                ratio = settings.get('ratio', '9:16')
                style_keywords = settings.get('style_keywords', 'cinematic, photorealistic')
                character_keywords = settings.get('character_keywords', '')
                char_style_keywords = settings.get('char_style_keywords', '')
                image_provider = settings.get('image_provider', 'gemini')
                # 이미지 b64 존재 여부 (초기 씬 분할과 동일 키 사용)
                has_char_ref = bool(settings.get('character_ref') or settings.get('character_image_b64'))
                # [Phase1] 캐릭터 역할: 'protagonist' / 'companion' (재생성 char_block 분기용)
                character_role = (settings.get('character_role') or 'protagonist').strip().lower()
                if character_role not in ('protagonist', 'companion'):
                    character_role = 'protagonist'
            # metadata.json fallback (style_keywords가 비어있는 경우)
            meta_path = os.path.join(DATA_DIR, 'static', 'outputs', task_id, 'metadata.json')
            _meta_style_preset = ''  # [v7.5.10] 프리셋 폴백용 — meta.json 의 'style' 키
            if os.path.exists(meta_path):
                try:
                    with open(meta_path, 'r', encoding='utf-8') as mf:
                        meta = _json.load(mf)
                    if not style_keywords or style_keywords == 'cinematic, photorealistic':
                        style_keywords = meta.get('style_keywords', style_keywords)
                    if not character_keywords:
                        character_keywords = meta.get('character_keywords', '')
                    if not char_style_keywords:
                        char_style_keywords = meta.get('char_style_keywords', '')
                    if image_provider == 'gemini':
                        image_provider = meta.get('image_provider', 'gemini')
                    _meta_style_preset = meta.get('style', '') or ''
                except Exception:
                    pass

            # [v7.5.10] 화풍 최종 폴백 — settings/meta 모두 비어있고 default 'cinematic, photorealistic' 인 경우
            # 사용자가 프리셋만 고르고 화풍 이미지는 안 올렸을 때 settings.style_keywords 비어있어
            # default 가 그대로 Gemini 한테 가서 사용자 의도 화풍 무시당함 (AI 프롬프트 재생성 화풍 미적용 사고).
            # 해법: settings.style (프리셋) 또는 meta.style 을 STYLE_PROMPTS 로 풀어서 채움.
            if not style_keywords or style_keywords == 'cinematic, photorealistic':
                _settings_dict = (progress.get('settings', {}) if (task_id and progress) else {}) or {}
                _preset_name = _settings_dict.get('style') or _meta_style_preset
                if _preset_name:
                    try:
                        _expanded = _get_video_maker().STYLE_PROMPTS.get(_preset_name, _preset_name)
                        if _expanded:
                            style_keywords = _expanded
                    except Exception:
                        style_keywords = _preset_name

        from google import genai as _genai
        from google.genai import types as _gtypes

        # [v7.3.14] 근본 리팩터: force_character=False 전용 경로
        #   사용자 피드백: "땜빵으로 단어 삭제하지 말고, 아예 캐릭터 필요없는 다른 장면을 생성하라"
        #   = 나레이션을 '환경·사물·상징' 중심으로 재상상(reimagine). context_scenes 도 안 넣음
        #     (이전 씬의 인물 설명 오염 방지).
        if force_character is False:
            _reimagine_items = '\n'.join([f'{i+1}. Korean narration: "{n}"' for i, n in enumerate(narrations)])
            _reimagine_prompt = f"""You are a cinematographer reimagining story scenes as "still-life" or "environmental portraits" — NO people, NO characters, NO humanoid figures of any kind.

For each Korean narration below, create ONE cinematic English image_prompt that conveys the same narrative meaning using ONLY:
• environment (empty rooms, landscapes, buildings, nature)
• symbolic objects (scrolls, thrones without people, crowns on stands, candles, banners, weapons without bearers, tools, paintings, books)
• architectural details (doors, windows, pillars, arches, patterns)
• atmospheric elements (lighting, shadows, weather, time of day, textures)

🚫 ABSOLUTELY FORBIDDEN WORDS (do not use any of these or synonyms):
king, queen, prince, princess, emperor, empress, lord, lady, noble, boy, girl, man, woman, child, mother, father, brother, sister, son, daughter, family, couple, parent, character, person, figure, protagonist, hero, heroine, individual, people, someone, anyone, he, she, his, her, him, they, their, them, warrior, knight, soldier, samurai, monk, priest, official, minister, attendant, servant, guard, maid, scholar, merchant, doctor, teacher, crowd, audience, worshipper, worshippers.

✅ REIMAGINE EXAMPLES (use this style):
  Narration: "왕이 왕자에게 왕위를 물려주었다"
  ❌ BAD: "An elderly king hands a scroll to his young son"
  ✅ GOOD: "A ceremonial scroll resting on a jade stand in an empty Joseon throne room, soft candlelight glinting off lacquered columns, symbolic still-life"

  Narration: "왕자가 외롭게 왕위에 올랐다"
  ❌ BAD: "A lonely young prince sits on a throne"
  ✅ GOOD: "An ornate empty throne casting a long shadow across polished marble floor in a vast palace hall, dim melancholic lighting, solitary atmosphere"

  Narration: "군대가 전진했다"
  ❌ BAD: "Soldiers march across the field"
  ✅ GOOD: "Rows of abandoned banners and pikes on an empty parade ground, dust rising in low afternoon sun, stark composition"

Style: cinematic, concrete, filmable. Each prompt under 50 words.
Art style (for reference only, do not include): {style_keywords}

Ratio: {ratio}

Narrations to reimagine:
{_reimagine_items}

Return ONLY valid JSON: {{"prompts": ["prompt 1", "prompt 2", ...]}}"""

            _reimg_client = _genai.Client(api_key=api_key)
            try:
                _reimg_resp = _gemini_generate_with_retry(
                    _reimg_client, 'gemini-2.5-flash',
                    contents=_reimagine_prompt,
                    config=_gtypes.GenerateContentConfig(response_mime_type='application/json', temperature=0.7),
                )
                _reimg_result = _json.loads((_reimg_resp.text or '').strip())
                _reimg_prompts = _reimg_result.get('prompts', [])
                # 결과 보정: 부족하면 빈 문자열로 패딩
                while len(_reimg_prompts) < len(narrations):
                    _reimg_prompts.append('')
                # 각 결과를 trim 하고 반환
                _reimg_prompts = [(p or '').strip() for p in _reimg_prompts[:len(narrations)]]
                _log(f'[regen_prompt/OFF] {len(_reimg_prompts)}개 씬 재상상 완료')
                return jsonify({'success': True, 'image_prompts': _reimg_prompts})
            except Exception as _rerr:
                _log_error(f'[regen_prompt/OFF] 재상상 실패: {_rerr}', traceback.format_exc())
                return jsonify({'success': False, 'error': f'OFF 재생성 실패: {_rerr}'}), 500

        # 전후 씬 컨텍스트 블록 구성
        # [v7.3.11] 컨텍스트 살균: 이전 씬 프롬프트에 캐릭터 설명문("A young Joseon king...") 이 있으면
        #   Gemini 가 시각 연속성 명목으로 같은 스타일을 복사 → [CHAR] 리터럴 회피.
        #   해결: 컨텍스트 프롬프트도 character_keywords 의 이름/설명 조각을 [CHAR] 로 미리 치환해서 전달
        prev_scenes = [s for s in context_scenes if s.get('role') == 'prev']
        next_scenes = [s for s in context_scenes if s.get('role') == 'next']

        def _sanitize_context_prompt(text):
            """컨텍스트 이미지 프롬프트에서 캐릭터 설명 조각을 [CHAR] 로 치환."""
            if not text:
                return text
            if '[CHAR]' in text:
                return text  # 이미 [CHAR] 규약 따름
            if not character_keywords:
                return text
            import re as _re_ctx
            _out = text
            _pieces = [p.strip() for p in _re_ctx.split(r'[,.\n]', character_keywords)[:3]]
            _pieces = [p for p in _pieces if p and 3 <= len(p) <= 40]
            for _pc in _pieces:
                # 단어 경계로 매칭 (대소문자 무시)
                try:
                    _out = _re_ctx.sub(r'\b' + _re_ctx.escape(_pc) + r'\b', '[CHAR]', _out, flags=_re_ctx.IGNORECASE)
                except Exception:
                    pass
            return _out

        context_block = ''
        if prev_scenes:
            lines = []
            for s in prev_scenes:
                lines.append(f'  Narration: "{s.get("narration", "")}"')
                _ip = _sanitize_context_prompt(s.get('image_prompt'))
                if _ip:
                    lines.append(f'  Visual: {_ip}')
            context_block += 'PREVIOUS SCENE(S) for visual continuity:\n' + '\n'.join(lines) + '\n\n'
        if next_scenes:
            lines = []
            for s in next_scenes:
                lines.append(f'  Narration: "{s.get("narration", "")}"')
                _ip = _sanitize_context_prompt(s.get('image_prompt'))
                if _ip:
                    lines.append(f'  Visual: {_ip}')
            context_block += 'NEXT SCENE(S) for visual continuity:\n' + '\n'.join(lines) + '\n\n'

        # 캐릭터/화풍 블록 구성
        # [v7.3.11] 근본 리팩터: character_keywords (설명문) 를 Gemini 에 노출하지 않음.
        #   이전 문제: "Main character appearance: A young Joseon boy king ..." 을 Gemini 에 주면
        #             Gemini 가 자연스럽게 그 설명문을 씬 프롬프트에 녹여서 [CHAR] 리터럴을 안 씀.
        #             (나에게는 모순된 지시 — 설명을 주면서 그걸 쓰지 말라는 것)
        #   해법: Gemini 는 "[CHAR] 플레이스홀더만 써라" 만 알면 됨. 외모/설명은 몰라도 됨
        #        (행위·배경만 쓰면 됨). 실제 외모는 Whisk/Grok/Gemini-image 가 [CHAR] 치환 시점에 주입.
        #   관심사 분리: 프롬프트 작성자(Gemini) = 씬 구성만 / 이미지 생성기 = 외모 주입
        style_block = f"Art style: {style_keywords}" if style_keywords else ''
        char_block = ''
        # [근본원인 수정] 초기 씬 분할과 판정 통일 — character_ref 이미지 존재만으로도 [CHAR] 지시 활성
        # [v7.x bug fix] force_character=True (사용자가 명시적 토글) 인 경우 _char_exists 체크 우회 →
        #   character_ref/keywords 가 비어있어도 [CHAR] 지시 강제 (초기 분석 실패/누락 케이스 대응)
        _char_exists = bool(character_keywords) or has_char_ref
        # [Phase1] companion 모드 보조 룰 — protagonist/자동판정 블록 끝에 append
        # Why: 사용자가 [CHAR]=펫·동반자로 첨부했을 때 사람=주인공('당신/너')은 손·실루엣·POV 만,
        #      같은 종 두 마리 절대 금지. force_character=False (인물 전면 제거) 에는 무관.
        # protagonist 모드에서도 "두 마리 같은 종 추가 금지" + "2인칭=뷰어POV" 룰은 항상 적용.
        if character_role == 'companion':
            _role_addon = (
                "\n\n═══ COMPANION/PET MODE (CRITICAL) ═══\n"
                "[CHAR] = SUPPORTING CHARACTER (pet/companion) from the reference image.\n"
                "PROTAGONIST = the human implied by 2nd-person pronouns (당신/너/우리/we/you/사람들/집사) — the VIEWER themselves.\n"
                "\n"
                "🚫 NEVER draw the protagonist's full face or whole body.\n"
                "🚫 NEVER add a SECOND character of the SAME species as [CHAR] (no 'a small cat', 'another cat', 'two cats' if [CHAR] is a cat).\n"
                "🚫 NEVER name or describe the protagonist's appearance.\n"
                "✅ Show the protagonist ONLY as: off-frame hand/arm, silhouette/back view, partial body fragments, or first-person POV.\n"
                "\n"
                "✅ \"A hand gently strokes [CHAR] curled on a cozy bed, warm bedside lamp, intimate POV\"\n"
                "✅ \"[CHAR] sleeps on a pillow, silhouette of a person reading in the dim background\"\n"
                "❌ WRONG: \"[CHAR] sleeps next to a small kitten\" (duplicated species)\n"
                "❌ WRONG: \"[CHAR] cuddles with a young woman in bed\" (protagonist face/body shown)"
            )
        else:
            _role_addon = (
                "\n\n🚫 ANTI-DUPLICATION: NEVER add a SECOND character of the SAME species as [CHAR].\n"
                "🚫 SECOND-PERSON PRONOUNS (당신/너/우리/we/you) = IMPLIED VIEWER (camera POV, off-screen). NEVER draw as separate figure.\n"
                "✅ For companionship/intimacy use environmental cues (empty pillow, off-frame hand, warm bedside light) instead of a second figure."
            )
        if _char_exists or force_character is True:
            if force_character is True:
                # 사용자가 "캐릭터 넣기" 토글: 이 씬에 [CHAR] 강제 포함
                char_block = (
                    f"═══ MAIN CHARACTER PRESENT IN THIS SCENE ═══\n"
                    f"The story has a main character. Their appearance is handled by the image generator's reference system.\n"
                    f"You MUST use the LITERAL STRING \"[CHAR]\" (with square brackets, exactly 6 characters) as the placeholder.\n"
                    f"\n"
                    f"🚫 DO NOT describe the character's species, age, clothing, hairstyle, or any physical feature.\n"
                    f"🚫 DO NOT write the character's name or title.\n"
                    f"✅ Write only WHAT THE CHARACTER IS DOING, WHERE, and the MOOD/LIGHTING.\n"
                    f"\n"
                    f"✅ CORRECT: \"[CHAR] sits on a golden throne in a grand hall, solemn mood, bright ceremonial lighting\"\n"
                    f"✅ CORRECT: \"[CHAR] walks down a palace corridor at dusk, wide shot, warm candlelight\"\n"
                    f"❌ WRONG:  \"A young Joseon boy king sits on a golden throne...\"  (described instead of using [CHAR])\n"
                    f"❌ WRONG:  \"Danjong sits on the throne...\"  (used name)\n"
                    f"\n"
                    f"MANDATORY: This scene's image_prompt MUST contain the exact substring [CHAR] at least once.\n"
                    f"Even if the narration is ambiguous, treat the main character as present and visible."
                    + _role_addon
                )
            elif force_character is False:
                # 사용자가 "캐릭터 빼기" 토글: 이 씬은 인물 전면 제거
                # [v7.3.14] 이전 "only other subjects" 허용 → Gemini 가 다른 왕·왕자 등 인물 삽입 → OFF 취지 훼손
                #           변경: 인간·인물 카테고리 전면 금지. 환경·건축·조명·사물·분위기만 묘사
                char_block = (
                    f"═══ ABSOLUTELY NO PEOPLE IN THIS SCENE ═══\n"
                    f"This scene must focus ONLY on environment, architecture, objects, or atmosphere.\n"
                    f"\n"
                    f"🚫 DO NOT include ANY human figures or humanoid characters of any kind.\n"
                    f"🚫 DO NOT use any of these words: king, queen, prince, princess, emperor, empress, "
                    f"lord, lady, noble, boy, girl, man, woman, child, mother, father, brother, sister, "
                    f"character, person, figure, protagonist, hero, warrior, knight, soldier, monk, "
                    f"priest, official, minister, servant, attendant, guard, people.\n"
                    f"🚫 DO NOT use [CHAR] token.\n"
                    f"🚫 DO NOT describe anyone's face, body, clothing, or action.\n"
                    f"\n"
                    f"✅ DO describe: architectural details, landscapes, empty rooms, symbolic objects "
                    f"(scrolls, thrones, candles, flags, weapons without bearers), weather, lighting, "
                    f"textures, colors, atmospheric mood.\n"
                    f"\n"
                    f"✅ CORRECT (no people): \"An empty grand throne room at dusk, a ceremonial scroll resting on a jade stand, soft candlelight, long shadows on stone floor\"\n"
                    f"❌ WRONG (contains people): \"An elderly king passes a scroll to a prince\"  ← bans: king, prince\n"
                    f"❌ WRONG (contains people): \"A royal attendant holds the scroll\"  ← bans: attendant"
                )
            else:
                # AI 자동 판정 (최초/합치기/나누기): 나레이션 내용에 따라 Gemini 가 판단
                char_block = (
                    f"═══ [CHAR] PLACEHOLDER CONVENTION (MAIN CHARACTER EXISTS) ═══\n"
                    f"The story has a main character. Their appearance is handled by the image generator's reference system.\n"
                    f"When the main character appears in a scene, use the LITERAL STRING \"[CHAR]\" as placeholder.\n"
                    f"🚫 DO NOT describe the character's species, age, clothing, or any physical feature.\n"
                    f"🚫 DO NOT write the character's name or title.\n"
                    f"✅ Write only WHAT THE CHARACTER IS DOING, WHERE, and the MOOD/LIGHTING.\n"
                    f"\n"
                    f"SELECTIVE INCLUSION RULE: Include [CHAR] in image_prompt ONLY when the Korean narration directly refers to "
                    f"the main character's action, presence, inner state, or POV. OMIT [CHAR] entirely in scenes "
                    f"describing background, setting, other characters' actions, abstract concepts, or narrator summary.\n"
                    f"✅ Character scene: \"[CHAR] walks through a palace hall, dim candlelight\"\n"
                    f"✅ Background only: \"An empty palace hall at dusk, long shadows on stone floor\"\n"
                    f"✅ Other character: \"An elderly queen kneels on stone floor, weeping\""
                    + _role_addon
                )
            # Note: char_style_keywords 도 Gemini 에 노출 안 함 (화풍은 style_block 으로 이미 전달됨)

        # 사용자 한글 방향 입력 → 번역 블록 구성
        user_direction_block = ''
        if user_direction:
            user_direction_block = f'USER DIRECTION (highest priority, override defaults if needed): {user_direction}\n\n'

        # [v7.2.9] Whisk 사용 시: video_maker.py 초기 생성과 동일한 규칙 구조로 통일
        # 이전: 별도의 장문 safety rules → 초기 생성과 재생성 프롬프트 스타일 불일치
        # 변경: 실존 인물/장소명 금지 + 시각 구조 규칙을 간결하게 정리
        # [Flow v1.4] Flow 도 동일한 Google 콘텐츠 필터 적용됨 (PROMINENT_PEOPLE_FILTER) →
        #             Whisk 와 같은 안전 블록 적용해서 프롬프트 생성 시점에 인물명 차단.
        whisk_safety_block = ''
        if image_provider in ('whisk', 'flow'):
            _provider_label = 'WHISK/IMAGEN3' if image_provider == 'whisk' else 'FLOW/IMAGEN-NANO BANANA'
            _word_cap_line = (
                '⚠️ EACH image_prompt MUST be UNDER 50 WORDS. Shorter is better. Long prompts WILL FAIL.\n'
                if image_provider == 'whisk' else
                '⚠️ EACH image_prompt under 80 words. Concise descriptions work better.\n'
            )
            # [v7.6.0] "화풍 빼라" 룰을 Whisk 전용으로 분리.
            # Why: Flow 는 recipe 업로드 안 쓰고 prompt 텍스트로만 화풍 전달. 초기 씬분할(video_maker Step2)
            #      은 Flow 한테 화풍을 baked-in 시키는데, AI 프롬프트 재생성은 Whisk 와 같이 묶여서 화풍을 빼고 있었음
            #      → 다른 씬과 화풍 inconsistency. Whisk 만 빼고, Flow 는 화풍 포함하도록.
            _no_style_line = (
                '⚠️ DO NOT include art style keywords in image_prompt (appended automatically).\n'
                if image_provider == 'whisk' else
                f"✅ Apply art style: '{style_keywords}' at the end of image_prompt — keeps style consistent with other scenes.\n"
            )
            whisk_safety_block = (
                f'\n═══ {_provider_label} FORMAT (CRITICAL) ═══\n'
                f'{_word_cap_line}'
                '⚠️ Describe ONE single frozen moment only. No sequences or transitions.\n'
                '⚠️ Be purely CONCRETE and VISUAL — only things a camera can capture.\n'
                '⚠️ NO abstract concepts, metaphors, symbolism, or emotional narration.\n'
                f'{_no_style_line}'
                '⚠️ DO NOT include "no text" instructions (handled separately).\n'
                '⚠️ Structure: [Subject] + [Action/Pose] + [Setting] + [Camera] + [Lighting]\n'
                '\n'
                '❌ Do NOT use real people\'s names (politicians, celebrities, athletes, public figures) in image_prompt\n'
                '   → Google content filter blocks "prominent people" — request will fail with PROMINENT_PEOPLE_FILTER error.\n'
                '   → Instead describe generically by role/appearance:\n'
                '     • "Eliud Kipchoge" → "a male Kenyan marathon runner with lean build, dark skin"\n'
                '     • "윤석열 대통령" → "the leader" / "an elderly Asian male executive in dark suit"\n'
                '     • "Tigist Assefa" → "a female Ethiopian marathon runner with braided hair"\n'
                '     • "단종왕" → "a young Joseon king in royal robes"\n'
                '❌ Do NOT use specific landmark building names (White House, Pentagon, Kremlin, Capitol, etc.)\n'
                '   → Instead use generic descriptions: "conference hall", "official building interior", etc.\n'
                '❌ Do NOT use brand product names that depict identifiable people on packaging (Nike Kipchoge edition, etc.)\n'
                '   → Instead describe the product generically: "a professional running shoe with carbon plate"\n'
            )

        narr_list = '\n'.join([f'{i+1}. "{n}"' for i, n in enumerate(narrations)])

        # Whisk/Flow vs Gemini: 프롬프트 생성 규칙 (video_maker.py 초기 생성과 동일 구조)
        # [Flow v1.4] Flow 도 Whisk 와 동일한 룰 적용 (Google 콘텐츠 필터 동일)
        if image_provider in ('whisk', 'flow'):
            prompt_rules = f"""Rules (same as initial generation):
- WHO + DOING WHAT + WHERE + EMOTION + camera angle + lighting
- Match the image to what the Korean narration describes
- Keep image_prompt UNDER 50 words — short, concrete, visual only
- Cinematic, specific, filmable (like a storyboard frame)
- Logical visual continuity between consecutive scenes
- NO text/letters/numbers in the image
- NO abstract or metaphorical imagery
- NO vague descriptions ("beautiful scene", "dramatic atmosphere")
- If USER DIRECTION is given (may be Korean), translate and reflect with highest priority
- Return ONLY valid JSON: {{"scenes": [{{"image_prompt": "..."}}]}}"""
        else:
            prompt_rules = f"""Rules:
- WHO + DOING WHAT + WHERE + EMOTION + camera angle + lighting
- Match visually to what the narration describes
- If USER DIRECTION is given (may be Korean), translate it and reflect it in the prompt with highest priority
- Maintain visual continuity with the previous/next scenes above
- Keep the same character appearance and art style throughout
- NO text/letters in the image
- Return ONLY valid JSON: {{"scenes": [{{"image_prompt": "..."}}]}}"""

        # [v7.6.0] 비율(aspect ratio) 기반 구도 강제 룰 — video_maker.py Step2 와 동일 정책.
        # Why: AI 프롬프트 재생성 시에도 같은 트리거(`looking up`/`wide shot`/`split screen`) 막아야
        #      재생성 결과가 9:16 안에서 누운 구도/가로 구도로 안 깨짐.
        if ratio == '9:16':
            _aspect_block = (
                '\n═══ ASPECT RATIO (9:16 VERTICAL SHORTFORM) ═══\n'
                '⚠️ Target canvas is VERTICAL 9:16. Compose every scene to fit a TALL VERTICAL frame.\n'
                '✅ USE: close-up, medium close-up, portrait framing, single-subject focus, '
                'eye-level shots of standing/sitting characters facing the camera, vertical stacking.\n'
                '🚫 ABSOLUTELY FORBIDDEN — HORIZONTAL keywords: "wide shot", "extreme wide shot", '
                '"panoramic view", "panorama", "split screen", "side-by-side", "horizontal layout", '
                '"letterbox", "cinematic widescreen", "landscape view", "establishing wide".\n'
                '🚫 ALSO FORBIDDEN — CAMERA-ANGLE / GAZE keywords causing top-down or rotated framing: '
                '"looking up", "looking upwards", "looking down", "gazing upward", "gazing downward", '
                '"from above", "from below", "bird\'s eye view", "top-down view", "overhead shot", '
                '"high angle", "ground view", "worm\'s eye view".\n'
                '✅ For emotional gaze, use facial expression words instead of gaze-direction camera words: '
                '"surprised wide-eyed expression facing the camera", "concerned eyes at eye level", '
                '"determined gaze toward camera at eye level".\n'
                '✅ Example: "a person looking upwards in shock" → "a person with shocked wide-eyed expression facing the camera at eye level, head tilted slightly back, medium close-up"\n'
                '✅ Example: "split screen showing graph and hands exchanging money" → "a steep rising graph on a screen above, hands exchanging dollar bills below it, vertical composition, medium shot at eye level"\n'
            )
        elif ratio == '16:9':
            _aspect_block = (
                '\n═══ ASPECT RATIO (16:9 HORIZONTAL LONGFORM) ═══\n'
                '⚠️ Target canvas is HORIZONTAL 16:9. Use cinematic wide framing.\n'
                '✅ USE: wide shot, establishing shot, two-shot, cinematic landscape, panoramic view.\n'
                '🚫 AVOID: narrow vertical compositions, tall stacks, portrait-only framing.\n'
            )
        elif ratio == '1:1':
            _aspect_block = (
                '\n═══ ASPECT RATIO (1:1 SQUARE) ═══\n'
                '⚠️ Target canvas is SQUARE 1:1. Use balanced centered composition.\n'
                '✅ USE: medium shot, centered subject, balanced framing, symmetrical composition.\n'
            )
        else:
            _aspect_block = ''

        prompt = f"""You are an AI video director creating a visually consistent story video.
For each numbered Korean narration below, create ONE cinematic English image prompt.

{"=" * 50}
VISUAL STYLE (apply to ALL scenes):
{style_block}
{char_block}
{_aspect_block}
{"=" * 50}
{whisk_safety_block}{user_direction_block}{context_block}{prompt_rules}

Narrations to generate prompts for:
{narr_list}"""

        client = _genai.Client(api_key=api_key)
        resp = _gemini_generate_with_retry(
            client, 'gemini-2.5-flash',
            contents=prompt,
            config=_gtypes.GenerateContentConfig(response_mime_type='application/json', temperature=0.7)
        )
        raw_text = (resp.text or '').strip()
        _log(f'[regen_prompt] Gemini 응답 원문 ({len(raw_text)}자): {raw_text[:300]}')
        result = _json.loads(raw_text)

        scenes_out = result.get('scenes', [])
        image_prompts = [s.get('image_prompt', '') for s in scenes_out]
        while len(image_prompts) < len(narrations):
            image_prompts.append('')

        # [v7.2.9] Whisk: 금지어 탐지 → 금지어 있으면 Gemini 에게 해당 단어 피해서 재생성 요청
        if image_provider == 'whisk':
            try:
                from video_maker import detect_whisk_forbidden as _detect_forbidden
                _need_regen = []
                for _pi, _p in enumerate(image_prompts):
                    _found = _detect_forbidden(_p)
                    if _found:
                        _need_regen.append((_pi, _p, _found))
                        _log(f'[regen_prompt] 씬{_pi+1} 금지어 탐지: {_found}')

                if _need_regen:
                    _log(f'[regen_prompt] 금지어 포함 {len(_need_regen)}개 씬 → 재생성 요청')
                    # 금지어가 포함된 프롬프트만 골라서 Gemini 에 "이 단어 피해서 다시 써줘" 요청
                    _regen_instructions = []
                    for _ri, (_pi, _orig, _words) in enumerate(_need_regen):
                        _regen_instructions.append(
                            f'{_ri+1}. Original: "{_orig}"\n'
                            f'   Forbidden words found: {", ".join(_words)}\n'
                            f'   → Rewrite to convey the SAME visual scene WITHOUT these words.'
                        )
                    _regen_prompt = (
                        'The following image prompts contain words that are blocked by the image generator.\n'
                        'Rewrite each prompt to describe the SAME visual scene, but naturally avoid the forbidden words.\n'
                        'Do NOT just delete the words — replace them with visual descriptions that convey the same meaning.\n'
                        'Keep each prompt UNDER 50 words, concrete and visual.\n'
                        'Return ONLY valid JSON: {"prompts": ["rewritten prompt 1", "rewritten prompt 2", ...]}\n\n'
                        + '\n'.join(_regen_instructions)
                    )
                    try:
                        _regen_resp = _gemini_generate_with_retry(
                            client, 'gemini-2.5-flash',
                            contents=_regen_prompt,
                            config=_gtypes.GenerateContentConfig(response_mime_type='application/json', temperature=0.7)
                        )
                        _regen_raw = (_regen_resp.text or '').strip()
                        _regen_result = _json.loads(_regen_raw)
                        _new_prompts = _regen_result.get('prompts', [])
                        for _ni, (_pi, _orig, _words) in enumerate(_need_regen):
                            if _ni < len(_new_prompts) and _new_prompts[_ni]:
                                _log(f'[regen_prompt] 씬{_pi+1} 금지어 우회 재생성:\n  원본: {_orig[:80]}\n  신규: {_new_prompts[_ni][:80]}')
                                image_prompts[_pi] = _new_prompts[_ni]
                    except Exception as _rge:
                        _log_error(f'[regen_prompt] 금지어 우회 재생성 실패(무시): {_rge}', '')
            except Exception as _de:
                _log_error(f'[regen_prompt] 금지어 탐지 실패(무시): {_de}', '')

        # [v7.3.10] 최종 [CHAR] 토큰 후처리 안전망 — Whisk 금지어 우회 재생성 이후 마지막에 1회 보정.
        # 이전 v7.3.10 버그: 후처리를 Whisk 우회 '앞' 에 두어 우회 단계에서 [CHAR] 가 날아가도 방치됨
        # 원인: regen_prompt_for_scene 가 이미지 프롬프트를 2단계로 생성(초안 → Whisk 금지어 우회 재생성)
        #       → 후처리를 가장 마지막(반환 직전) 에 둬야 어떤 경로를 타도 [CHAR] 보장
        # [v7.3.11] 3단계 치환 전략:
        #   1) character_keywords 이름 조각 매칭 (Joseon boy king → [CHAR])
        #   2) 일반 주어 패턴 (A/An/The <형용사>* <캐릭터명사>) → [CHAR] (ex: "A young Joseon king" → [CHAR])
        #   3) 모두 실패 → [CHAR] — 맨 앞 prepend (최후의 수단)
        # [v7.3.13] BUG FIX: _char_nouns 를 True 블록 밖으로 빼서 False 블록과 공유
        #   이전 v7.3.12: True 블록에만 정의 → False 블록에서 NameError → 500 에러 → OFF 후처리 한 번도 실행 안 됨
        # [v7.3.14] 근본 문제 2건 해결:
        #   (a) 이전 패턴이 문장 시작 anchored → 중간 이후 캐릭터("... to a young prince") 못 잡음 → unanchored 화
        #   (b) 가족·친척 명사 추가 (mother/father/brother/sister 등) — OFF 시 모든 인물 완전 제거
        # [v7.3.15] 캐릭터 레퍼런스 없는 영상 방어: character_keywords 없으면 post-process 전체 스킵.
        #   이유: character_keywords 없다는 건 사용자가 캐릭터 이미지 업로드 안 했다는 뜻 → [CHAR] 플레이스홀더
        #         치환할 대상 없음. 이 상태에서 [CHAR] 삽입하면 Whisk/Grok 이 literal "[CHAR]" 을 프롬프트로
        #         해석해서 깨진 이미지 생성. force_character 가 실수로 true 로 들어와도 무시.
        # [근본원인 수정] 이전엔 character_keywords 만 보고 스킵 → character_ref 있고 keywords 만 비면
        # 씬 합치기/토글 재생성 시 [CHAR] 치환 전혀 안 됨. 이제 이미지 b64 존재도 같이 보고,
        # keywords 없어도 일반 명사 패턴 치환은 진행. (이름 매칭 부분만 keywords 필요 → 내부에서 조건 체크)
        if not character_keywords and not has_char_ref:
            _log(f'[regen_prompt] character_keywords/character_ref 모두 없음 → post-process 스킵 (force_character={force_character} 무시)')
            return jsonify({'success': True, 'image_prompts': image_prompts})
        import re as _re_pp  # post-process 공용
        _char_nouns = (
            r'king|queen|prince|princess|emperor|empress|lord|lady|noble|'
            r'boy|girl|man|woman|child|youth|elder|adult|baby|infant|teen|teenager|'
            r'mother|father|mom|dad|brother|sister|son|daughter|uncle|aunt|'
            r'grandfather|grandmother|grandpa|grandma|'
            r'husband|wife|bride|groom|couple|family|parent|grandparent|'
            r'warrior|knight|soldier|samurai|ninja|monk|priest|priestess|shaman|witch|wizard|mage|sorcerer|'
            r'character|protagonist|hero|heroine|figure|person|individual|'
            r'detective|doctor|student|teacher|artist|musician|traveler|wanderer|merchant|scholar|'
            r'prisoner|slave|servant|maid|official|magistrate|minister|attendant|guard|'
            r'dog|cat|hamster|rabbit|bear|wolf|fox|lion|tiger|dragon|creature|beast'
        )
        if force_character is True:
            _re_char = _re_pp
            # character_keywords 에서 이름 후보 추출 (콤마/마침표/개행 기준 앞 3 조각, 3~40자)
            _name_candidates = []
            if character_keywords:
                for _piece in _re_char.split(r'[,.\n]', character_keywords)[:3]:
                    _piece = _piece.strip()
                    if _piece and 3 <= len(_piece) <= 40:
                        _name_candidates.append(_piece)
            _subject_pattern = _re_char.compile(
                r'(?:^|(?<=[\.\n]\s))'                  # 문장 시작
                r'(?:A|An|The)\s+'                       # 관사
                r'(?:[\w\-]+\s+){0,4}'                   # 형용사 0~4개
                r'(?:' + _char_nouns + r')'              # 캐릭터 명사
                r'(?:\s+(?:of|from|named|called)\s+[\w\s]+?)?',  # 선택 수식구
                _re_char.IGNORECASE
            )
            # [v7.3.12] [CHAR] 주변 설명 정리 패턴 — Gemini 가 "A young king [CHAR]" 처럼 앞에 설명을 붙이거나
            #           "[CHAR] in royal robes" 처럼 뒤에 외모 modifier 를 붙이는 경우 제거
            # (a) 앞 설명: "(A|An|The) <adj*> <char_noun>  [CHAR]" → "[CHAR]"
            _pre_desc_pattern = _re_char.compile(
                r'(?:(?:^|(?<=[\.\n\s]))(?:A|An|The)\s+(?:[\w\-]+\s+){0,4}(?:' + _char_nouns + r')[,\s]+)(?=\[CHAR\])',
                _re_char.IGNORECASE
            )
            # (b) 뒤 외모 modifier: "[CHAR] <in|wearing|clad in|dressed in|with> <외모>" → "[CHAR]"
            #     외모 구가 다음 동사(sitting/sits/...) 나 문장부호 전까지 잡힘
            # [v7.3.14] comma 허용: "[CHAR], dressed in royal robes" 같은 apposition 도 매칭
            _post_modifier_pattern = _re_char.compile(
                r'\[CHAR\][\s,]+(?:in|wearing|clad\s+in|dressed\s+in|with)\s+[^,.]+?'
                r'(?=\s*(?:,|\.|$|\s+(?:sitting|standing|walking|running|sits|stands|walks|runs|looks|looking|gazes|gazing|holds|holding|kneels|kneeling|lies|lying|watches|watching|speaks|speaking)\b))',
                _re_char.IGNORECASE
            )

            for _pi in range(len(image_prompts)):
                _p = image_prompts[_pi] or ''
                if '[CHAR]' not in _p:
                    _replaced = False
                    # 1) character_keywords 조각 매칭
                    for _nm in _name_candidates:
                        if _nm and _re_char.search(r'\b' + _re_char.escape(_nm) + r'\b', _p, _re_char.IGNORECASE):
                            _p = _re_char.sub(r'\b' + _re_char.escape(_nm) + r'\b', '[CHAR]', _p, count=1, flags=_re_char.IGNORECASE)
                            _replaced = True
                            _log(f'[regen_prompt] [CHAR] 보정 1단계: "{_nm}" → [CHAR] (씬{_pi+1})')
                            break
                    # 2) 일반 주어 패턴 매칭
                    if not _replaced:
                        _m = _subject_pattern.search(_p)
                        if _m:
                            _matched = _m.group(0)
                            _p = _p.replace(_matched, '[CHAR]', 1)
                            _replaced = True
                            _log(f'[regen_prompt] [CHAR] 보정 2단계: "{_matched[:50]}" → [CHAR] (씬{_pi+1})')
                    # 3) 최후의 수단
                    if not _replaced:
                        _p = f'[CHAR] — {_p}'
                        _log(f'[regen_prompt] [CHAR] 보정 3단계: 맨 앞 삽입 (씬{_pi+1}, 패턴 매칭 실패)')

                # [v7.3.12] 이미 [CHAR] 있어도 주변 잔여 설명 정리 (Gemini apposition 대응)
                _before = _p
                _p = _pre_desc_pattern.sub('', _p)
                if _p != _before:
                    _log(f'[regen_prompt] [CHAR] 앞 설명 제거 (씬{_pi+1}): "{_before[:60]}" → "{_p[:60]}"')
                _before = _p
                _p = _post_modifier_pattern.sub('[CHAR]', _p)
                if _p != _before:
                    _log(f'[regen_prompt] [CHAR] 뒤 modifier 제거 (씬{_pi+1}): "{_before[:60]}" → "{_p[:60]}"')

                # 중복 [CHAR] / 잔여 콤마·공백 정리
                _p = _re_char.sub(r'(\[CHAR\]\s*[\-—,]?\s*){2,}', '[CHAR] ', _p)
                _p = _re_char.sub(r'\s+', ' ', _p).strip(' ,.-')
                image_prompts[_pi] = _p

        # [v7.3.10] 최종 force_character=False 후처리 — Whisk 우회 재생성 이후에도 캐릭터 잔여물 제거
        # [v7.3.12] 중요 강화: 단순 이름·[CHAR] 제거 + 일반 캐릭터 주어 패턴("A young king sits...")도 함께 제거
        #   사용자 피드백: "캐릭터 OFF 씬에 설명이 남으면 이미지 생성기가 그 설명으로 다른 캐릭터 합성함"
        #   → 레퍼런스와 다른 제3의 캐릭터가 생기는 부작용 방지. 잔존 시 필요하면 Gemini 재호출로 깔끔히 재작성.
        if force_character is False:
            _re_nochar = _re_pp
            _name_candidates_off = []
            if character_keywords:
                for _piece in _re_nochar.split(r'[,.\n]', character_keywords)[:3]:
                    _piece = _piece.strip()
                    if _piece and 3 <= len(_piece) <= 40:
                        _name_candidates_off.append(_piece)
            # [v7.3.14] 캐릭터 주어 패턴 — UNANCHORED (문장 어디든 매칭)
            #   이전 v7.3.12: 문장 시작만 매칭 → 중간 이후 "... to a young prince" 못 잡음
            #   변경: 문서 어디든 "A/An/The + 형용사* + char_noun" 패턴 제거
            _off_subject_pattern = _re_nochar.compile(
                r'\b(?:A|An|The)\s+'
                r'(?:[\w\-]+\s+){0,4}'
                r'(?:' + _char_nouns + r')'
                r'(?:\'s|s)?\b',
                _re_nochar.IGNORECASE,
            )
            # [v7.3.14] 단독 캐릭터 명사 (관사 없이) 도 제거 — "ministers bowing" / "princes gather"
            _off_bare_noun_pattern = _re_nochar.compile(
                r'\b(?:' + _char_nouns + r')(?:\'s|s)?\b',
                _re_nochar.IGNORECASE,
            )
            # 잔존한 외모 modifier 패턴 ("in royal robes", "wearing golden crown")
            _off_modifier_pattern = _re_nochar.compile(
                r',?\s*(?:in|wearing|clad\s+in|dressed\s+in|with)\s+(?:royal|golden|silver|crimson|traditional|ornate|ceremonial|majestic|elegant|simple|tattered|exile)\s+[\w\s]+?'
                r'(?=[,.]|$|\s+(?:sitting|standing|walking|running|sits|stands|walks|runs))',
                _re_nochar.IGNORECASE,
            )
            _residue_detected = []  # Gemini 재호출 대상
            for _pi in range(len(image_prompts)):
                _p = image_prompts[_pi] or ''
                # 1) [CHAR] 리터럴 제거
                _p = _p.replace('[CHAR]', '')
                # 2) character_keywords 조각 제거
                for _nm in _name_candidates_off:
                    if _nm:
                        _p = _re_nochar.sub(r'\b' + _re_nochar.escape(_nm) + r'\b', '', _p, flags=_re_nochar.IGNORECASE)
                # 3) 관사 포함 캐릭터 주어 제거 (문장 어디든)
                _p_before = _p
                _p = _off_subject_pattern.sub('', _p)
                if _p != _p_before:
                    _log(f'[regen_prompt] OFF 주어 제거 (씬{_pi+1}): 관사+캐릭터 패턴 삭제됨')
                # 4) 잔존 외모 modifier 제거
                _p_before = _p
                _p = _off_modifier_pattern.sub('', _p)
                if _p != _p_before:
                    _log(f'[regen_prompt] OFF 외모 modifier 제거 (씬{_pi+1})')
                # 5) 관사 없는 캐릭터 명사도 제거 ("ministers bowing" → " bowing")
                _p_before = _p
                _p = _off_bare_noun_pattern.sub('', _p)
                if _p != _p_before:
                    _log(f'[regen_prompt] OFF 맨 명사 제거 (씬{_pi+1})')
                # 6) 공백·구두점 정리
                _p = _re_nochar.sub(r'\s+', ' ', _p).strip(' ,.-')
                # 7) 정리 후에도 캐릭터 명사가 어딘가 남았거나 결과가 너무 짧으면 Gemini 재호출
                if _off_bare_noun_pattern.search(_p) or (len(_p) < 15):
                    _residue_detected.append((_pi, narrations[_pi] if _pi < len(narrations) else ''))
                image_prompts[_pi] = _p

            # 7) Gemini 재호출 — 잔존이 감지되면 "인물 없이 환경만" 으로 재작성
            # [v7.3.14] character_keywords 없어도 재작성 가능하게 완화 (이전 조건: and character_keywords)
            if _residue_detected:
                _log(f'[regen_prompt] OFF 잔존 감지 {len(_residue_detected)}개 → Gemini 재작성 요청')
                try:
                    _rewrite_items = '\n'.join([
                        f'{i+1}. Korean narration: "{narr}"' for i, (_, narr) in enumerate(_residue_detected)
                    ])
                    _rewrite_prompt = (
                        'Rewrite each Korean narration below into an English image_prompt that focuses EXCLUSIVELY '
                        'on environment, architecture, objects, atmosphere, lighting, and textures.\n'
                        '\n'
                        '🚫 ABSOLUTELY NO HUMANS OR HUMANOID FIGURES of any kind. Banned words include:\n'
                        'king, queen, prince, princess, emperor, empress, lord, lady, noble, boy, girl, man, woman, '
                        'child, mother, father, brother, sister, son, daughter, family, couple, parent, '
                        'character, person, figure, protagonist, hero, heroine, individual, people, someone, '
                        'warrior, knight, soldier, samurai, monk, priest, official, minister, attendant, '
                        'servant, guard, maid, scholar, merchant, doctor, teacher.\n'
                        '\n'
                        '✅ DO describe: empty rooms, architectural details, symbolic objects (scrolls, thrones, '
                        'crowns on stands, candles, banners, weapons without bearers), landscapes, weather, '
                        'lighting, shadows, textures, atmospheric mood.\n'
                        '\n'
                        'Style: cinematic, concrete, filmable. Each prompt under 50 words.\n'
                        f'Art style (for reference only, do not include in prompt): {style_keywords}\n\n'
                        'EXAMPLES:\n'
                        '  Narration: "왕이 아들에게 왕위를 물려주었다"\n'
                        '  ❌ BAD: "An elderly king hands a scroll to his young son"\n'
                        '  ✅ GOOD: "A ceremonial scroll rests on a jade stand in an empty throne room, soft candlelight, ornate Joseon architecture, symbolic still-life composition"\n'
                        '\n'
                        f'{_rewrite_items}\n\n'
                        'Return ONLY valid JSON: {"prompts": ["prompt 1", "prompt 2", ...]}'
                    )
                    _rewrite_resp = _gemini_generate_with_retry(
                        client, 'gemini-2.5-flash',
                        contents=_rewrite_prompt,
                        config=_gtypes.GenerateContentConfig(response_mime_type='application/json', temperature=0.7),
                    )
                    _rewrite_json = _json.loads((_rewrite_resp.text or '').strip())
                    _rewrites = _rewrite_json.get('prompts', [])
                    for _ri, (_pi, _) in enumerate(_residue_detected):
                        if _ri < len(_rewrites) and _rewrites[_ri]:
                            # 재작성 결과도 다시 검증 — 또 인물 나오면 regex 로 제거
                            _new_p = _rewrites[_ri].strip()
                            _new_p = _off_subject_pattern.sub('', _new_p)
                            _new_p = _off_bare_noun_pattern.sub('', _new_p)
                            _new_p = _re_nochar.sub(r'\s+', ' ', _new_p).strip(' ,.-')
                            image_prompts[_pi] = _new_p
                            _log(f'[regen_prompt] OFF 재작성 성공 (씬{_pi+1}): "{_new_p[:60]}"')
                except Exception as _rw_err:
                    _log_error(f'[regen_prompt] OFF 재작성 실패(무시, regex 결과 유지): {_rw_err}', '')

        _log(f'[regen_prompt] 최종 프롬프트 {len(image_prompts)}개: {[p[:60] for p in image_prompts]}')

        return jsonify({'success': True, 'image_prompts': image_prompts})
    except Exception as e:
        _log_error(f'[step4/regen_prompt] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/step/finalize/<task_id>', methods=['POST'])
def api_step_finalize(task_id):
    """스토리보드 확인 완료 → step=7 저장 + 편집기 로드용 씬 데이터 반환"""
    try:
        vm = _get_video_maker()
        data = request.get_json() or {}
        scenes = data.get('scenes', [])

        progress = vm.load_step_progress(task_id, DATA_DIR)
        settings = (progress or {}).get('settings', {})

        pipeline = vm.StepByStepPipeline(task_id, settings)
        pipeline._save_progress(current_step=7, scenes=scenes, settings=settings)

        _log(f'[step/finalize] task_id={task_id} scenes={len(scenes)}')
        return jsonify({'success': True, 'task_id': task_id, 'scenes': scenes})
    except Exception as e:
        _log_error(f'[step/finalize] {e}', traceback.format_exc())
        return jsonify({'success': False, 'error': str(e)}), 500

