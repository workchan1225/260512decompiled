import sys
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
sys.stderr.reconfigure(encoding='utf-8', errors='replace')

try:
    from flask import Flask, render_template, request, jsonify, session, redirect, url_for, send_from_directory, make_response
    from dotenv import load_dotenv
    import os
    import traceback
    import uuid
    import youtube_api
    import subscription
    import paypal_subscription  # [v4.7.0] PayPal Subscriptions API 직접 연동
    import video_maker
    import thumbnail_maker
    from datetime import datetime, timedelta, timezone
    import base64
    import json
    import threading
    import time
    import google_auth_oauthlib.flow
    import googleapiclient.discovery
    import googleapiclient.errors
    import google.oauth2.credentials
    import requests # For fetching user info
    import db
    database = db
    
    load_dotenv()
except ImportError as e:
    print("================================================================")
    print("CRITICAL ERROR: Failed to import required modules.")
    print(f"Error details: {e}")
    print("Please ensure all dependencies are installed by running:")
    print("pip install -r requirements.txt")
    print("================================================================")
    sys.exit(1)
except Exception as e:
    print(f"CRITICAL ERROR during startup imports: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)

from werkzeug.middleware.proxy_fix import ProxyFix

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

# Gzip compress responses (reduces HTML/JSON size 60-80%)
from flask_compress import Compress
Compress(app)

# Use a strong secret key for session security (MUST be set in .env)
app.secret_key = os.getenv("FLASK_SECRET_KEY")
if not app.secret_key:
    import secrets
    app.secret_key = secrets.token_hex(32)
    print("[WARNING] FLASK_SECRET_KEY not set - using temporary random key. Sessions will not persist across restarts.")


# Session cookie security settings
app.config['SESSION_COOKIE_NAME'] = '__session'   # Firebase Hosting 쿠키 필터링 통과를 위해 필수
app.config['SESSION_COOKIE_HTTPONLY'] = True      # JS에서 쿠키 접근 차단
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'     # CSRF 방어

# ─── CORS: 허용된 출처에서만 API 접근 가능 ───────────────────
_ALLOWED_ORIGINS = {
    'https://tubeup.kr',
    'https://www.tubeup.kr',
    'http://localhost:5000',
    'http://127.0.0.1:5000',
}

@app.after_request
def add_cors_headers(response):
    origin = request.headers.get('Origin', '')
    if origin in _ALLOWED_ORIGINS:
        response.headers['Access-Control-Allow-Origin'] = origin
        response.headers['Access-Control-Allow-Credentials'] = 'true'
        response.headers['Access-Control-Allow-Methods'] = 'GET, POST, OPTIONS, DELETE, PUT'
        response.headers['Access-Control-Allow-Headers'] = 'Content-Type, Authorization'
    return response

@app.after_request
def inject_heartbeat_script(response):
    """HTML 응답 하단에 ping 스크립트를 삽입하여 실시간 접속 상태를 추적합니다."""
    if response.content_type and 'text/html' in response.content_type:
        user_info = session.get('user_info')
        if user_info and user_info.get('email'):
            try:
                html = response.get_data(as_text=True)
                if '</body>' in html:
                    script = '''
<script>
    (function() {
        function sendPing() {
            fetch('/api/ping', {method: 'POST'}).catch(e => {});
        }
        setTimeout(sendPing, 2000);
        setInterval(sendPing, 60000);
    })();
</script>
</body>'''
                    html = html.replace('</body>', script)
                    response.set_data(html)
            except Exception as e:
                pass
    return response

# ─── Rate Limiter (인메모리, 외부 의존성 없음) ──────────────────
import threading as _threading
_rate_limit_store = {}   # {key: [timestamp, ...]}
_rate_limit_lock = _threading.Lock()

# ─── 구독 해지 동시 요청 차단 (race condition 방지) ──────────────────
# [bugfix 2026-05-06] cddmh11@gmail.com 환불 사고:
#   사용자가 "구독해지" 버튼을 빠르게 두 번 클릭 → 두 요청이 동시 실행 →
#   요청 A: PortOne 환불 성공 후 plan='free' 저장
#   요청 B: A가 저장하기 전에 stale plan='creator' 로 load → 환불 거부됨 → cancel_subscription 가
#          plan='creator' 가 들어있는 dict 를 통째로 save → A의 plan='free' 덮어씀
#   결과: 돈은 환불됐는데 우리 DB 엔 plan='creator' 그대로 → 무료로 Creator 혜택 사용
# 차단 방법: 같은 이메일에 대한 cancel/delete 요청은 한 번에 하나만 처리
_cancel_locks_global = _threading.Lock()
_cancel_locks = {}  # {email: threading.Lock}

def _acquire_cancel_lock(email: str):
    """같은 이메일에 대한 cancel API 동시 호출을 차단.
    Returns: lock 객체 (acquire 성공 시) or None (이미 다른 요청이 처리 중이면)
    호출 측에서 finally 로 lock.release() 필수."""
    key = (email or '').lower().strip()
    with _cancel_locks_global:
        lock = _cancel_locks.get(key)
        if lock is None:
            lock = _threading.Lock()
            _cancel_locks[key] = lock
    if not lock.acquire(blocking=False):
        return None
    return lock

def _check_rate_limit(key: str, limit: int, window: int = 60) -> bool:
    """True면 허용, False면 초과."""
    import time
    now = time.time()
    with _rate_limit_lock:
        timestamps = _rate_limit_store.get(key, [])
        # 윈도우 밖 항목 제거
        timestamps = [t for t in timestamps if now - t < window]
        if len(timestamps) >= limit:
            _rate_limit_store[key] = timestamps
            return False
        timestamps.append(now)
        _rate_limit_store[key] = timestamps
        return True

# ─────────────────────────────────────────────────────────
# /health — Cloud Run 스타트업/라이브니스 프로브
# Firebase Firestore 연결이 정상인지 확인 후 200 반환.
# 5초 이내 응답 못하면 → 배포 직후 hang 감지 가능.
# ─────────────────────────────────────────────────────────
# ─────────────────────────────────────────────────────────
# /api/crash_report — 로컬앱(Win EXE / Mac .app) 에서 자동 전송하는 크래시 리포트 수신.
# Why: Sentry 같은 외부 서비스 가입 없이 자체 인프라로 사용자 크래시 패턴 추적.
#     베타 단계엔 자체 시스템이 충분 (외부 의존 X, 무료, 데이터 자체 보관).
# How to apply: launcher.py 의 sys.excepthook + threading.excepthook + Flask error handler +
#     video_maker render 실패 지점에서 이 엔드포인트로 POST.
# 보안: 인증 없이 누구나 호출 가능 (악의적 스팸 가능). 양 폭주 시 rate limit 추가 필요.
#       지금은 베타라 폭주 가능성 낮음 + Firestore 무료 티어 한도 안에서 자연스러운 가드.
# 저장 형식: collection 'crash_reports', document key = uuid4. 본인이 admin 페이지에서 조회.
@app.route('/api/crash_report', methods=['POST', 'OPTIONS'])
def api_crash_report():
    """로컬앱 크래시 리포트 수신 (CORS 허용 — 로컬앱 다른 출처에서도 호출 가능)"""
    if request.method == 'OPTIONS':
        resp = make_response('', 204)
        resp.headers['Access-Control-Allow-Origin'] = '*'
        resp.headers['Access-Control-Allow-Methods'] = 'POST, OPTIONS'
        resp.headers['Access-Control-Allow-Headers'] = 'Content-Type'
        return resp
    try:
        data = request.get_json(silent=True) or {}
        # 필수 필드 검증 — 빈 요청은 거부 (최소 type + error_msg 있어야 의미있음)
        _type = (data.get('type') or '').strip()[:100]
        _msg  = (data.get('error_msg') or '').strip()[:500]
        if not _type and not _msg:
            return jsonify({'success': False, 'error': 'type 또는 error_msg 필요'}), 400

        # 길이 제한 (DoS / Firestore 1MB 도큐먼트 한계 방어)
        report_id = uuid.uuid4().hex
        now_ts = int(time.time())
        # 클라이언트가 보낸 필드 + 서버 자동 채움 (received_at, ip)
        record = {
            'received_at':   now_ts,
            'received_at_iso': datetime.now().isoformat(),
            'type':          _type,
            'error_class':   (data.get('error_class') or '')[:100],
            'error_msg':     _msg,
            'traceback':     (data.get('traceback') or '')[:5000],   # 최대 5KB
            'app_version':   (data.get('app_version') or '')[:32],
            'platform':      (data.get('platform') or '')[:32],
            'os_version':    (data.get('os_version') or '')[:128],
            'user_email':    (data.get('user_email') or '')[:128],
            'task_id':       (data.get('task_id') or '')[:64],
            'extra':         {k: str(v)[:500] for k, v in (data.get('extra') or {}).items()
                              if isinstance(k, str)}
                              if isinstance(data.get('extra'), dict) else {},
            # 서버 자동 채움 — 클라이언트가 위조 못 함
            'remote_addr':   request.headers.get('X-Forwarded-For', request.remote_addr or ''),
            'user_agent':    (request.headers.get('User-Agent') or '')[:256],
        }
        try:
            database.set_data('crash_reports', report_id, record)
        except Exception as _e:
            # DB 저장 실패해도 200 반환 — 클라이언트(이미 크래시 중)에 부담 X
            print(f'[crash_report] Firestore 저장 실패: {_e}')
        resp = jsonify({'success': True, 'report_id': report_id})
        resp.headers['Access-Control-Allow-Origin'] = '*'
        return resp
    except Exception as e:
        # 어떤 에러가 나도 200 으로 빠르게 응답 (크래시 중인 클라이언트에 추가 부담 X)
        try:
            print(f'[crash_report] 처리 실패: {e}')
        except Exception:
            pass
        resp = jsonify({'success': False, 'error': 'internal'})
        resp.headers['Access-Control-Allow-Origin'] = '*'
        return resp, 200


@app.route('/health')
def health_check_root():
    try:
        # Firestore 연결 확인 (타임아웃 4초)
        import concurrent.futures
        def _ping_firestore():
            return db.get_data('_health', 'ping')
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(_ping_firestore)
            future.result(timeout=4)
        return jsonify({'status': 'ok', 'firebase': 'connected'}), 200
    except concurrent.futures.TimeoutError:
        return jsonify({'status': 'error', 'firebase': 'timeout'}), 503
    except Exception as e:
        # Firebase 연결 실패해도 앱 자체는 실행 중이면 200 반환
        return jsonify({'status': 'ok', 'firebase': str(e)}), 200

# --- Single Session Lock: Validate session token on every request ---
SKIP_SESSION_CHECK_ENDPOINTS = {
    'login', 'oauth2callback', 'logout', 'static',
    'login_en', 'debug_login', 'privacy', 'terms', 'ping',
    'email_login', 'email_signup'
}

# In-memory cache: {email: {'token': str, 'expires': float}}
# Avoids hitting Firebase on EVERY request (major latency source)
_session_cache = {}
# [v4.5.2] 실시간 접속 집계를 웹/로컬앱으로 분리
#   - 웹: /api/ping (브라우저에서 5분마다)
#   - 로컬앱: /api/ping-local (영상생성기 EXE에서 5분마다)
# 기존에는 같은 dict를 썼기 때문에 관리자페이지에서 "실시간접속"이
# 웹 사용자인지 영상생성기 사용자인지 구분이 안 됐음
realtime_active_web_users = {}
realtime_active_local_users = {}
# [admin] 영상생성기 실행 = 로컬앱 heartbeat 기준. ping 마다 Firebase write 하면 폭주하므로
#   email → 마지막 persist 시각(epoch) 캐시. 5분 throttle.
_last_local_run_persist = {}
_SESSION_CACHE_TTL = 60  # seconds

@app.before_request
def validate_session():
    """Check if this session is still the active one for this user."""
    # Skip for non-authenticated or auth-flow routes
    if request.endpoint in SKIP_SESSION_CHECK_ENDPOINTS:
        return None
    if request.path.startswith('/static/'):
        return None
    
    user_info = session.get('user_info')
    session_token = session.get('session_token')
    
    # No user logged in or no token (legacy session) - skip check
    if not user_info or not session_token:
        return None
    
    user_email = user_info.get('email', '')
    if not user_email:
        return None
    
    # Check in-memory cache first (avoids Firebase on every request)
    now = time.time()
    cached = _session_cache.get(user_email)
    if cached and cached['expires'] > now:
        active_token = cached['token']
    else:
        # Cache miss → query Firebase and cache the result
        try:
            active_session = database.get_data('active_sessions', user_email.replace('.', '_dot_'))
            active_token = active_session.get('token') if active_session else None
            _session_cache[user_email] = {'token': active_token, 'expires': now + _SESSION_CACHE_TTL}
        except Exception as e:
            print(f"[SESSION] Error validating session: {e}")
            return None  # On DB error, don't block the user

    if active_token and active_token != session_token:
        # Another device logged in - invalidate this session
        print(f"[SESSION] Session invalidated for {user_email}")
        _session_cache.pop(user_email, None)  # clear stale cache
        session.clear()
        if request.is_json or request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            return jsonify({
                "error": "SESSION_INVALIDATED",
                "message": "다른 기기에서 로그인되어 현재 세션이 종료되었습니다."
            }), 401
        else:
            return redirect('/?reason=session_expired')
    
    return None


from flask_socketio import SocketIO, emit, join_room, leave_room
socketio = SocketIO(app, cors_allowed_origins=[
    "https://tubeup.kr",
    "https://www.tubeup.kr",
    "http://localhost:5000",
    "http://127.0.0.1:5000",
])

USAGE_FILE = 'usage_data.json'
USER_PREFS_FILE = 'user_prefs.json'
TREND_CACHE_FILE = 'trend_cache.json'
SHOPPING_CACHE_FILE = 'shopping_cache.json'

# Version marker to confirm code is up-to-date
APP_VERSION = "5.6.4"

import sys
import time

# --- Chatbot Memory & Handoff State ---
from google import genai
from chatbot_prompt import SYSTEM_PROMPT

# Chat sessions: { session_id: { 'mode': 'AI'|'HUMAN', 'history': [] } }
chat_sessions = {}


# File-based debug tracing (stdout may not be visible)
# TUBEUP_OUTPUTS_BASE: when running as frozen exe (local app), launcher injects
# the correct APP_DIR so all file I/O goes to dist/ instead of _MEIPASS temp dir.
_APP_DIR = os.path.dirname(os.path.abspath(__file__))
_APP_DIR = os.environ.get('TUBEUP_OUTPUTS_BASE', _APP_DIR)
_DEBUG_TRACE_FILE = os.path.join(_APP_DIR, 'debug_trace.log')
def _debug_trace(msg):
    """Write debug message to file AND stdout."""
    try:
        line = f"[{datetime.now().isoformat()}] {msg}"
        with open(_DEBUG_TRACE_FILE, 'a', encoding='utf-8') as f:
            f.write(line + '\n')
            f.flush()
        print(line)
        sys.stdout.flush()
    except Exception:
        pass  # Don't crash on logging failure

print(f"[INFO] App Version: {APP_VERSION}")
_debug_trace(f"App initialization, version={APP_VERSION}")
_debug_trace(f"App starting, version={APP_VERSION}")

# Thread lock for file I/O to prevent Errno 22 on Windows
_file_lock = threading.Lock()

@app.route('/version')
def version_check():
    return jsonify({"version": APP_VERSION, "status": "ok"})

# ═══════════ GROK CHROME EXTENSION APIs ═══════════
# In-memory queue for Chrome extension Grok video generation
# Each item: { task_id, scene_number, image_url, prompt, duration, ratio, resolution, status }
grok_ext_queue_store = []
grok_ext_stop_flag = False  # Set to True when user cancels; extension polls this
# Grok extension alert state — surfaced to Tube-Up frontend
# { alert_type: 'none'|'quota_exceeded'|'waiting_login', message: str, timestamp: float }
grok_ext_alert = { 'alert_type': 'none', 'message': '', 'timestamp': 0 }

# [v4.5.10] 보안: grok_ext_* 는 로컬앱(EXE) 내부 localhost 통신용.
# Cloud Run에서는 외부 공격자가 메모리 큐/디스크를 더럽힐 수 있어 차단.
# K_SERVICE는 Cloud Run에서 자동 설정되는 환경변수. 로컬앱에는 없음.
def _is_cloud_run() -> bool:
    return bool(os.getenv('K_SERVICE'))

def _grok_ext_reject_if_cloud():
    if _is_cloud_run():
        resp = jsonify({"success": False, "error": "이 엔드포인트는 로컬앱 전용입니다."})
        resp.headers['Access-Control-Allow-Origin'] = '*'
        return resp, 503
    return None

# [v4.5.10] 보안: task_id 경로 traversal 방어 — 영문/숫자/하이픈/언더스코어만 허용.
import re as _re_secpath
_TASK_ID_RE = _re_secpath.compile(r'^[A-Za-z0-9_\-]{1,64}$')
def _safe_task_id(task_id: str) -> bool:
    return bool(task_id) and bool(_TASK_ID_RE.match(task_id))

@app.route('/api/grok_ext_status', methods=['GET', 'POST'])
def api_grok_ext_status():
    """GET: Frontend polls for Grok alert state. POST: Extension reports alerts."""
    _r = _grok_ext_reject_if_cloud()
    if _r: return _r
    global grok_ext_alert
    if request.method == 'POST':
        data = request.get_json(silent=True) or {}
        import time
        grok_ext_alert = {
            'alert_type': data.get('alert_type', 'none'),
            'message': data.get('message', ''),
            'timestamp': time.time(),
        }
        print(f"[Grok Alert] {grok_ext_alert['alert_type']}: {grok_ext_alert['message']}")
        resp = jsonify({"success": True})
        resp.headers['Access-Control-Allow-Origin'] = '*'
        return resp
    else:
        resp = jsonify({"success": True, "alert": grok_ext_alert})
        resp.headers['Access-Control-Allow-Origin'] = '*'
        return resp

@app.route('/api/grok_quota_exceeded', methods=['POST', 'OPTIONS'])
def api_grok_quota_exceeded():
    """Called by Chrome extension when Grok quota is exceeded."""
    global grok_ext_alert
    if request.method == 'OPTIONS':
        resp = jsonify({"ok": True})
        resp.headers['Access-Control-Allow-Origin'] = '*'
        resp.headers['Access-Control-Allow-Headers'] = 'Content-Type'
        return resp
    import time
    data = request.get_json(silent=True) or {}
    grok_ext_alert = {
        'alert_type': 'quota_exceeded',
        'message': data.get('message', 'Grok 할당량 초과'),
        'timestamp': time.time(),
    }
    print(f"[Grok Alert] QUOTA EXCEEDED: {grok_ext_alert['message']}")
    resp = jsonify({"success": True})
    resp.headers['Access-Control-Allow-Origin'] = '*'
    return resp


@app.route('/api/smart_split_subtitles', methods=['POST'])
def api_smart_split_subtitles():
    """Split subtitles using Gemini (semantic) + Whisper (timing) hybrid approach."""
    data = request.get_json(silent=True) or {}
    task_id = data.get('task_id', '')
    scenes = data.get('scenes', [])
    max_chars = int(data.get('max_chars', 70))
    print(f"[SmartSplit] Received max_chars={max_chars}, scenes={len(scenes)}")

    if not task_id:
        return jsonify({"success": False, "error": "task_id 필요"})

    base_dir = _APP_DIR
    user_info = session.get('user_info')
    user_email = user_info.get('email', '') if user_info else ''
    api_key = get_user_gemini_key(user_email)
    if not api_key:
        return jsonify({"success": False, "error": "Gemini API Key를 마이페이지에서 먼저 등록해주세요."})
    
    # ═══ Step 1: Gemini batch semantic split ═══
    gemini_splits = {}  # index -> list of phrase strings
    if api_key:
        try:
            from google import genai
            from google.genai import types
            import re as _re
            
            batch_parts = []
            scene_indices = []
            for scene in scenes:
                idx = scene.get('index', 0)
                narration = scene.get('narration', '').strip()
                if narration:
                    batch_parts.append(f"[씬 {idx}]\n{narration}")
                    scene_indices.append(idx)
            
            if batch_parts:
                batch_text = "\n\n".join(batch_parts)
                prompt = f"""다음 나레이션들을 숏폼 영상 자막용으로 줄 나누기 해주세요.

[줄 나누기 규칙]
1. 한 줄에 2~4단어 (최대 {max_chars}자), 말하는 호흡 단위로 짧게 끊기
2. ★ 한 줄에 하나의 의미만! 서로 다른 의미를 절대 한 줄에 합치지 마세요
3. 마침표(.), 쉼표(,), 물음표(?), 느낌표(!) 뒤에서 반드시 줄바꿈
4. 조사(은/는/이/가/을/를/에서/의/에 등)는 앞 단어에 붙여서 같은 줄에 유지
5. 숫자와 단위는 붙여서 같은 줄에 유지 (예: "6000시대에" → 한 줄)
6. 원문의 단어를 절대 바꾸거나 빠뜨리지 말 것
7. 줄 번호, 설명, 따옴표 없이 순수 텍스트만 출력
8. 각 씬은 [씬 N] 헤더로 구분해서 출력

예시:
[씬 1]
국내 증시폭락 후
반등
[씬 2]
대부분 지금처럼
불안정한 장에서
뭘 해야할지 몰라
혼란스럽죠.
중요한 기회를
놓치기도 하고요.

{batch_text}"""

                client = genai.Client(api_key=api_key)
                response = client.models.generate_content(
                    model="gemini-2.5-flash",
                    contents=prompt,
                    config=types.GenerateContentConfig(temperature=0.1)
                )
                
                if response and response.text:
                    current_idx = None
                    current_lines = []
                    for line in response.text.strip().split('\n'):
                        line = line.strip()
                        match = _re.match(r'\[씬\s*(\d+)\]', line)
                        if match:
                            if current_idx is not None and current_lines:
                                gemini_splits[current_idx] = current_lines
                            current_idx = int(match.group(1))
                            current_lines = []
                        elif current_idx is not None:
                            # Strip quotes and filter punctuation-only lines
                            clean = _re.sub(r'[\'\'\"\"\u201c\u201d\u2018\u2019\u300c\u300d\u300e\u300f]', '', line)
                            clean = clean.strip()
                            if clean and not _re.match(r'^[\s.,!?。！？]+$', clean):
                                current_lines.append(clean)
                    if current_idx is not None and current_lines:
                        gemini_splits[current_idx] = current_lines
                    
                    print(f"[SmartSplit] Gemini batch split: {len(gemini_splits)} scenes processed")
        except Exception as e:
            print(f"[SmartSplit] Gemini split failed: {e}, falling back to text-based")

    # ═══ Step 2: Map timing for each scene ═══
    results = []
    for scene in scenes:
        idx = scene.get('index', 0)
        narration = scene.get('narration', '').strip()
        scene_num = idx + 1

        # Load Whisper timing
        timing_path = os.path.join(base_dir, 'static', 'outputs', task_id, f'scene_{scene_num}_timing.json')
        timed_words = None
        if os.path.exists(timing_path):
            try:
                with open(timing_path, 'r', encoding='utf-8') as f:
                    timed_words = []
                    for w in json.loads(f.read()):
                        timed_words.append({
                            'text': w['text'],
                            'start': w['offset'] / 10000000.0,
                            'end': (w['offset'] + w['duration']) / 10000000.0
                        })
            except Exception:
                timed_words = None

        # Get phrase texts (Gemini or fallback)
        phrase_texts = gemini_splits.get(idx, None)
        
        if not phrase_texts and narration:
            import re
            # Pre-process: remove quotes that cause fragmentation
            _narr = re.sub(r'[\u2018\u2019\u201c\u201d\u300c\u300d\u300e\u300f]', '', narration)
            _narr = re.sub(r"^[\"']|[\"']$", '', _narr)
            phrase_texts = []
            for sent in re.split(r'(?<=[.!?])(?!\d)\s*', _narr):
                sent = sent.strip()
                if not sent: continue
                # Skip punctuation-only fragments
                if re.match(r'^[\s.\'\".,!?。！？]+$', sent): continue
                if len(sent) <= max_chars:
                    phrase_texts.append(sent)
                else:
                    remaining = sent
                    while len(remaining) > max_chars:
                        brk = remaining.rfind(',', 5, max_chars)
                        if brk < 0: brk = remaining.rfind(' ', 3, max_chars)
                        if brk < 0: brk = max_chars
                        else: brk += 1
                        chunk = remaining[:brk].strip()
                        if chunk and not re.match(r'^[\s.\'\".,!?。！？]+$', chunk):
                            phrase_texts.append(chunk)
                        remaining = remaining[brk:].strip()
                    if remaining and not re.match(r'^[\s.\'\".,!?。！？]+$', remaining):
                        phrase_texts.append(remaining)
            # Merge very short fragments (≤2 chars) into previous
            i = len(phrase_texts) - 1
            while i > 0:
                if len(phrase_texts[i]) <= 2:
                    phrase_texts[i-1] += phrase_texts[i]
                    phrase_texts.pop(i)
                i -= 1

        if not phrase_texts:
            results.append({'index': idx, 'phrases': [], 'method': 'none'})
            continue
        
        # Post-process: merge phrases that are too short
        # If total text fits in max_chars, use single phrase
        total_text = ' '.join(phrase_texts)
        if len(total_text) <= max_chars:
            phrase_texts = [total_text]
        else:
            # Merge consecutive phrases that fit within max_chars
            merged = [phrase_texts[0]]
            for pt in phrase_texts[1:]:
                combined = merged[-1] + ' ' + pt
                if len(combined) <= max_chars:
                    merged[-1] = combined
                else:
                    merged.append(pt)
            phrase_texts = merged
        
        # Post-process: fix orphaned dependent morphemes (건/것/걸/게/점/데 등)
        import re as _re_dep
        dependent_morphemes = {'건', '것', '걸', '게', '점', '데', '줄', '수', '듯', '때', '거'}
        if len(phrase_texts) > 1:
            fixed = [phrase_texts[0]]
            for pt in phrase_texts[1:]:
                first_word = _re_dep.split(r'[,\s]+', pt.strip())[0] if pt.strip() else ''
                first_clean = _re_dep.sub(r'[,.]$', '', first_word)
                if first_clean in dependent_morphemes:
                    # Move morpheme to previous phrase, keep rest
                    rest_parts = _re_dep.split(r'[,\s]+', pt.strip(), maxsplit=1)
                    fixed[-1] = fixed[-1] + rest_parts[0]
                    if len(rest_parts) > 1:
                        remaining = rest_parts[1].strip().lstrip(',').strip()
                        if remaining:
                            fixed.append(remaining)
                    print(f"[SmartSplit] Merged orphaned morpheme '{first_clean}' to prev: '{fixed[-1]}'")
                else:
                    fixed.append(pt)
            phrase_texts = fixed

        # Determine method label
        method = 'gemini+whisper' if idx in gemini_splits and timed_words else (
                 'gemini' if idx in gemini_splits else (
                 'whisper' if timed_words else 'text'))

        # ═══ Map Whisper timing to phrases using fuzzy sequential matching ═══
        # IMPORTANT: Whisper timing files may contain trailing words from the 
        # PREVIOUS scene at the beginning (due to TTS audio overlap/silence).
        # We must find where the actual narration starts by fuzzy-matching.
        phrases = []
        if timed_words:
            import re as _re_local
            w_list = [(tw['text'], tw['start'], tw['end']) for tw in timed_words if tw['text'].strip()]
            total_words_orig = len(w_list)
            
            if total_words_orig > 0:
                # ── Step 1: Filter out previous-scene words ──
                # Find the first Whisper word that matches the narration's first word
                narr_words = [w for w in _re_local.split(r'[\s,.\u3000\?\!]+', narration.strip()) if w.strip()]
                if narr_words:
                    first_narr_word = narr_words[0]
                    # Simple fuzzy match helper
                    def _fuzz(a, b):
                        a_c = a.strip().lower().replace(' ', '')
                        b_c = b.strip().lower().replace(' ', '')
                        if not a_c or not b_c: return 0.0
                        if a_c in b_c or b_c in a_c: return 0.9
                        common = sum(1 for c in a_c if c in b_c)
                        return common / max(len(a_c), len(b_c))
                    
                    skip_to = 0
                    for wi, (wt, ws, we) in enumerate(w_list):
                        if _fuzz(first_narr_word, wt) >= 0.4:
                            skip_to = wi
                            break
                    
                    if skip_to > 0:
                        print(f"[SmartSplit] Scene {scene_num}: Skipping {skip_to} leading words (prev scene residue)")
                        w_list = w_list[skip_to:]
                
                total_words = len(w_list)
                total_phrase_chars = sum(len(pt.replace(' ', '')) for pt in phrase_texts)
                
                if total_words > 0 and total_phrase_chars > 0:
                    # ── Step 2: Sequential fuzzy word matching ──
                    # Match each phrase's words to Whisper words sequentially
                    whisper_idx = 0
                    for pi, pt in enumerate(phrase_texts):
                        phrase_words = [w for w in _re_local.split(r'[\s,.\u3000\?\!]+', pt) if w.strip()]
                        if not phrase_words:
                            phrase_words = [pt.strip()]
                        
                        first_start = None
                        last_end = None
                        for pw in phrase_words:
                            best_idx = None
                            best_sim = 0.0
                            search_end = min(whisper_idx + len(phrase_words) * 3 + 5, total_words)
                            for wi in range(whisper_idx, search_end):
                                sim = _fuzz(pw, w_list[wi][0])
                                if sim > best_sim:
                                    best_sim = sim
                                    best_idx = wi
                            if best_idx is not None and best_sim >= 0.3:
                                if first_start is None:
                                    first_start = w_list[best_idx][1]
                                last_end = w_list[best_idx][2]
                                whisper_idx = best_idx + 1
                        
                        if first_start is not None and last_end is not None:
                            phrases.append({'text': pt, 'effect': 'fadein',
                                          'start': round(first_start, 3), 'end': round(last_end, 3)})
                        else:
                            # Fallback: estimate from previous phrase end
                            fb = phrases[-1]['end'] if phrases else (w_list[0][1] if w_list else 0)
                            remaining_phrases = len(phrase_texts) - pi
                            remaining_time = (w_list[-1][2] if w_list else 3.0) - fb
                            est_dur = max(0.5, remaining_time / max(remaining_phrases, 1))
                            phrases.append({'text': pt, 'effect': 'fadein',
                                          'start': round(fb, 3), 'end': round(fb + est_dur, 3)})
        else:
            for pt in phrase_texts:
                phrases.append({'text': pt, 'effect': 'fadein'})
        
        results.append({'index': idx, 'phrases': phrases, 'method': method})

    return jsonify({"success": True, "results": results})

@app.route('/grok_video')
def grok_video():
    user_info = session.get('user_info')
    if not user_info:
        return render_template('login.html')
    saved_api_key = ""
    remaining_days = 0
    plan_info = None
    if 'email' in user_info:
        saved_api_key = get_user_api_key(user_info['email'])
        remaining_days = subscription.get_remaining_days(user_info['email'])
        plan_info = subscription.get_plan_info(user_info['email'])
    return render_template('grok_video.html', user_info=user_info, saved_api_key=saved_api_key, remaining_days=remaining_days, plan_info=plan_info)

@app.route('/api/grok_ext_queue', methods=['GET'])
def api_grok_ext_queue():
    """Return pending Grok video conversion items for the Chrome extension."""
    _r = _grok_ext_reject_if_cloud()
    if _r: return _r
    resp = jsonify({"success": True, "queue": grok_ext_queue_store, "stop": grok_ext_stop_flag})
    resp.headers['Access-Control-Allow-Origin'] = '*'
    return resp

@app.route('/api/grok_ext_queue_done', methods=['POST'])
def api_grok_ext_queue_done():
    """Remove a completed item from the queue (called by frontend after video is applied)."""
    _r = _grok_ext_reject_if_cloud()
    if _r: return _r
    data = request.get_json() or {}
    task_id = data.get('task_id', '')
    scene_number = str(data.get('scene_number', ''))
    grok_ext_queue_store[:] = [
        item for item in grok_ext_queue_store
        if not (item.get('task_id') == task_id and str(item.get('scene_number')) == scene_number and item.get('status') == 'done')
    ]
    return jsonify({"success": True})

@app.route('/api/grok_ext_should_stop', methods=['GET'])
def api_grok_ext_should_stop():
    """Chrome extension polls this during active generation to detect cancellation."""
    _r = _grok_ext_reject_if_cloud()
    if _r: return _r
    resp = jsonify({"stop": grok_ext_stop_flag})
    resp.headers['Access-Control-Allow-Origin'] = '*'
    return resp

@app.route('/api/grok_ext_upload', methods=['POST', 'OPTIONS'])
def api_grok_ext_upload():
    """Receive completed video from Chrome extension and save to task folder."""
    if request.method == 'OPTIONS':
        resp = jsonify({"status": "ok"})
        resp.headers['Access-Control-Allow-Origin'] = '*'
        resp.headers['Access-Control-Allow-Methods'] = 'POST, OPTIONS'
        resp.headers['Access-Control-Allow-Headers'] = 'Content-Type'
        return resp
    _r = _grok_ext_reject_if_cloud()
    if _r: return _r

    try:
        video_file = request.files.get('video')
        task_id = request.form.get('task_id', '')
        scene_number = request.form.get('scene_number', '')
        source = request.form.get('source', 'extension')

        # [v4.5.10] 보안: task_id/scene_number 화이트리스트 검증 (경로 traversal 방어)
        if task_id and not _safe_task_id(task_id):
            resp = jsonify({"success": False, "error": "잘못된 task_id 형식입니다."})
            resp.headers['Access-Control-Allow-Origin'] = '*'
            return resp, 400
        if scene_number and not _re_secpath.match(r'^\d{1,6}$', str(scene_number)):
            resp = jsonify({"success": False, "error": "잘못된 scene_number 형식입니다."})
            resp.headers['Access-Control-Allow-Origin'] = '*'
            return resp, 400

        if not video_file:
            resp = jsonify({"success": False, "error": "동영상 파일이 없습니다."})
            resp.headers['Access-Control-Allow-Origin'] = '*'
            return resp, 400

        # Validate file extension
        allowed_video_ext = {'mp4', 'webm', 'mov'}
        ext = video_file.filename.rsplit('.', 1)[-1].lower() if '.' in (video_file.filename or '') else ''
        if ext not in allowed_video_ext:
            resp = jsonify({"success": False, "error": f"허용되지 않는 파일 형식입니다. ({ext})"})
            resp.headers['Access-Control-Allow-Origin'] = '*'
            return resp, 400

        # Determine save location
        if task_id:
            task_dir = os.path.join(_APP_DIR, "static", "outputs", task_id)
        else:
            task_id = str(uuid.uuid4())
            task_dir = os.path.join(_APP_DIR, "static", "outputs", f"grok_{task_id[:8]}")

        os.makedirs(task_dir, exist_ok=True)

        if scene_number:
            filename = f"scene_{scene_number}_grok.mp4"
        else:
            filename = f"grok_video_{int(time.time())}.mp4"

        save_path = os.path.join(task_dir, filename)
        video_file.save(save_path)

        file_url = f"/static/outputs/{os.path.basename(task_dir)}/{filename}"
        print(f"[Grok Extension] Video saved: {save_path} from {source}")

        # Update queue item status
        for item in grok_ext_queue_store:
            if item.get('task_id') == task_id and str(item.get('scene_number')) == str(scene_number):
                item['status'] = 'done'
                item['video_url'] = file_url
                item['done_at'] = time.time()
                break

        resp = jsonify({"success": True, "url": file_url, "path": save_path})
        resp.headers['Access-Control-Allow-Origin'] = '*'
        return resp

    except Exception as e:
        _log_error_to_file(f"[/api/grok_ext_upload] Error: {e}", traceback.format_exc())
        resp = jsonify({"success": False, "error": f"업로드 오류: {str(e)}"})
        resp.headers['Access-Control-Allow-Origin'] = '*'
        return resp, 500

@app.route('/api/grok_ext_enqueue', methods=['POST'])
def api_grok_ext_enqueue():
    """Add items to the Grok extension conversion queue (called by video_maker)."""
    _r = _grok_ext_reject_if_cloud()
    if _r: return _r
    try:
        data = request.get_json()
        items = data.get('items', [])
        global grok_ext_stop_flag
        grok_ext_stop_flag = False  # Reset stop flag for new generation
        for item in items:
            item.setdefault('status', 'pending')
            grok_ext_queue_store.append(item)
        return jsonify({"success": True, "queued": len(items)})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500

@app.route('/api/grok_ext_clear', methods=['POST'])
def api_grok_ext_clear():
    """Clear all items from the Grok extension queue."""
    _r = _grok_ext_reject_if_cloud()
    if _r: return _r
    global grok_ext_stop_flag
    grok_ext_queue_store.clear()
    grok_ext_stop_flag = False  # Queue is empty, no need for stop signal
    print("[Grok Extension] Queue cleared + stop flag reset")
    return jsonify({"success": True, "message": "큐가 초기화되었습니다."})

@app.route('/video_create')
def video_create():
    user_info = session.get('user_info')
    if not user_info:
        return render_template('login.html')

    saved_api_key = ""
    remaining_days = 0
    plan_info = None
    is_creator_plan = False
    if 'email' in user_info:
        saved_api_key = get_user_api_key(user_info['email'])
        remaining_days = subscription.get_remaining_days(user_info['email'])
        plan_info = subscription.get_plan_info(user_info['email'])
        is_creator_plan = subscription.is_creator(user_info['email'])

    # 무료 사용자는 AI 영상 생성 페이지 접근 차단 → 요금제 페이지로 리다이렉트
    if not plan_info or plan_info.get('plan') not in ('premium', 'creator', 'trial'):
        return redirect('/pricing')

    return render_template('video_create.html', user_info=user_info, saved_api_key=saved_api_key,
                           remaining_days=remaining_days, plan_info=plan_info, is_creator=is_creator_plan)

@app.route('/video_workspace')
def video_workspace():
    return redirect('/video_create')

# [v4.5.4] 웹 영상생성기용 heartbeat + 확장프로그램 버전 폴링
@app.route('/api/heartbeat', methods=['GET', 'POST'])
def api_heartbeat():
    return jsonify({"success": True})

import time as _time_mod
_grok_ext_version = ''
_grok_ext_version_seen_at = 0.0

# [v4.5.4] 확장프로그램이 주기적으로 폴링하여 버전을 보고하는 엔드포인트
@app.route('/api/ext_check_reload', methods=['GET'])
def api_ext_check_reload():
    """확장프로그램이 ?v=<버전>으로 자신의 버전을 보고. 웹에서는 reload 항상 False."""
    global _grok_ext_version, _grok_ext_version_seen_at
    ver = (request.args.get('v') or '').strip()
    if ver:
        _grok_ext_version = ver
        _grok_ext_version_seen_at = _time_mod.time()
    resp = jsonify({'reload': False})
    resp.headers['Access-Control-Allow-Origin'] = '*'
    return resp

@app.route('/api/ext_version_seen', methods=['GET'])
def api_ext_version_seen():
    """UI가 폴링하여 확장프로그램 버전 + 연결 상태를 표시."""
    now = _time_mod.time()
    elapsed = (now - _grok_ext_version_seen_at) if _grok_ext_version_seen_at else None
    resp = jsonify({
        'version': _grok_ext_version or '',
        'connected': bool(_grok_ext_version) and (elapsed is not None and elapsed < 60),
        'last_seen_sec_ago': round(elapsed, 1) if elapsed is not None else None,
    })
    resp.headers['Access-Control-Allow-Origin'] = '*'
    return resp

@app.route('/api/ext_update_notice', methods=['GET'])
def api_ext_update_notice():
    """확장프로그램 업데이트 알림 (웹에서는 항상 빈 응답)"""
    return jsonify({"message": ""})

# ══════════════════════════════════════════════════════════════════════════════
# ── [v4.5.4] 웹 영상생성기용 API 엔드포인트 ─────────────────────────────────
# app_local.py의 로컬앱 전용 엔드포인트를 웹 서버용으로 이식.
# - APP_DIR → _WEB_APP_DIR (프로젝트 루트)
# - GEMINI_API_KEY 등 → os.environ.get() 사용
# - rookiepy / config.json / WHISK_SESSION_COOKIE → 제거
# - _log() / _log_error() → print() 사용
# ══════════════════════════════════════════════════════════════════════════════

# ── 웹 영상생성기 헬퍼 변수 ──────────────────────────────────────────────
# [v4.5.4] 웹 영상생성기용 전역 변수
_WEB_APP_DIR = os.path.dirname(os.path.abspath(__file__))
_ref_image_store = {}
_load_task_progress = {}


# ── 웹 영상생성기 헬퍼 함수 ──────────────────────────────────────────────

def _gemini_generate_with_retry(client, model, contents, config=None, max_retries=3):
    """[v4.5.x] 웹 영상생성기용 Gemini API 호출 + 503/429 자동 재시도 (지수 백오프).
    모든 retry 실패 시 → 4단계 fallback 체인 (이미지 생성 모델 제외):
    2.5 Flash → 3 Flash → 2.5 Pro → 3.1 Pro Preview"""
    import time as _rt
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
                if 'Budget 0 is invalid' in err_str or 'budget' in err_str.lower() and 'invalid' in err_str.lower():
                    if _cfg and hasattr(_cfg, 'thinking_config') and _cfg.thinking_config is not None:
                        print(f"[Gemini] {_model} thinking_budget=0 미지원 → thinking_config 제거 후 재시도")
                        try:
                            _cfg = type(_cfg)(**{k: v for k, v in _cfg.__dict__.items() if k != 'thinking_config' and v is not None})
                        except Exception:
                            _cfg = None
                        continue
                if _is_retriable(err_str) and attempt < max_retries - 1:
                    wait = (attempt + 1) * 10
                    print(f"[Gemini Retry] {_model} {attempt+1}/{max_retries} - waiting {wait}s: {err_str[:100]}")
                    _rt.sleep(wait)
                else:
                    break
        return _last_err

    result = _try_model(model)
    if not isinstance(result, Exception):
        return result
    if 'image' in model:
        raise result
    last_err = result
    try:
        start_idx = _FALLBACK_CHAIN.index(model) + 1
    except ValueError:
        start_idx = 0
    for fb_model in _FALLBACK_CHAIN[start_idx:]:
        if fb_model == model:
            continue
        print(f"[Gemini Fallback] {model} 실패 → {fb_model} 시도")
        result = _try_model(fb_model)
        if not isinstance(result, Exception):
            return result
        last_err = result
        err_str = str(last_err)
        if not _is_retriable(err_str):
            break
        print(f"[Gemini Fallback 실패] {fb_model}도 안 됨: {err_str[:100]}")
    raise last_err


def _gemini_generate_with_grounding(client, model, contents, max_retries=3,
                                     max_output_tokens=None, thinking_budget=None):
    """[v4.5.4] 웹 영상생성기용 Gemini API 호출 + Google Search grounding 선호.
    1) grounding 성공(chunks>0) → 해당 응답 반환
    2) grounding 실패지만 텍스트는 생성됨 → best-effort로 응답 반환
    3) 텍스트도 없이 예외만 발생 → RuntimeError raise
    Flash 503 모두 실패 시 → gemini-2.5-pro 자동 fallback."""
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

    def _try_one_model(_model, _max_retries):
        last_error = None
        best_effort = None
        for attempt in range(_max_retries):
            try:
                res = client.models.generate_content(
                    model=_model,
                    contents=contents,
                    config=_build_config()
                )
                if _has_grounding(res):
                    return res, None, None
                if _has_text(res) and best_effort is None:
                    best_effort = res
                last_error = 'Google Search grounding 메타데이터 없음'
                print(f"[Grounding/{_model}] attempt {attempt+1}/{_max_retries}: grounding metadata 없음, 재시도...")
                if attempt < _max_retries - 1:
                    _rt.sleep((attempt + 1) * 6)
            except Exception as e:
                last_error = str(e)
                if attempt < _max_retries - 1:
                    wait = (attempt + 1) * 10
                    print(f"[Grounding/{_model} Retry] {attempt+1}/{_max_retries} - waiting {wait}s: {last_error[:100]}")
                    _rt.sleep(wait)
        return None, best_effort, last_error

    res, best_effort_1, err = _try_one_model(model, max_retries)
    if res is not None:
        return res

    best_effort_2 = None
    is_503_like = err and ('503' in err or '429' in err or 'UNAVAILABLE' in err or 'RESOURCE_EXHAUSTED' in err or '메타데이터 없음' in err)
    if model != 'gemini-2.5-pro' and is_503_like:
        print(f"[Grounding Fallback] {model} 실패 → gemini-2.5-pro 시도")
        res2, best_effort_2, err2 = _try_one_model('gemini-2.5-pro', max_retries)
        if res2 is not None:
            return res2
        err = err2 or err

    best_effort = best_effort_2 or best_effort_1
    if best_effort is not None:
        print(f"[Grounding] grounding 메타데이터 없이 best-effort 응답 반환")
        return best_effort

    raise RuntimeError(f'Google Search 연결 실패 ({max_retries}회 시도, fallback 포함): {err}')


def _analyze_style_image(image_data):
    """[v4.5.4] 웹 영상생성기용 화풍 이미지 Gemini Vision 분석"""
    try:
        import base64 as _b64
        from google import genai as _genai
        from google.genai import types as _types
        api_key = os.environ.get('GEMINI_API_KEY', '')
        if not api_key:
            print('[analyze_style_image] GEMINI_API_KEY 없음')
            return ''
        client = _genai.Client(api_key=api_key)
        b64 = image_data.split(',')[1] if ',' in image_data else image_data
        img_bytes = _b64.b64decode(b64)
        mime = 'image/jpeg'
        if img_bytes[:8] == b'\x89PNG\r\n\x1a\n':
            mime = 'image/png'
        elif img_bytes[:4] == b'RIFF' and img_bytes[8:12] == b'WEBP':
            mime = 'image/webp'
        # [v7.2.9] 스타일 분석: rendering method, linework, shading 등 재사용 가능한 기법만 추출
        response = _gemini_generate_with_retry(
            client, 'gemini-2.5-flash',
            contents=[
                _types.Part.from_bytes(data=img_bytes, mime_type=mime),
                (
                    "Analyze this image and extract ONLY the art TECHNIQUE keywords in English. "
                    "Focus on: rendering method (e.g., 3D render, watercolor, pixel art, anime cel-shading, sketch, flat illustration, oil painting), "
                    "color palette type (e.g., vibrant, pastel, muted, monochrome), shading method (e.g., soft shading, hard cel-shading, gradient), "
                    "linework (e.g., clean linework, bold outlines, no outlines, sketchy lines). "
                    "DO NOT include: scene-specific lighting (sunset, night, ambient light, warm/cool lighting), "
                    "weather, time of day, atmosphere, mood, background descriptions, or composition. "
                    "Extract only the reusable art STYLE that can apply to ANY scene. "
                    "NO sentences, NO explanations, ONLY keywords. Output as a comma-separated list of 5-8 keywords."
                )
            ]
        )
        result = response.text.strip()
        print(f'[analyze_style_image] 분석 성공: "{result[:100]}"')
        return result
    except Exception as e:
        print(f'[analyze_style_image] 실패: {type(e).__name__}: {e}')
        return ''


def _analyze_character_image(image_data):
    """[v4.5.4] 웹 영상생성기용 캐릭터 이미지 Gemini Vision 분석"""
    try:
        import base64 as _b64
        from google import genai as _genai
        from google.genai import types as _types
        api_key = os.environ.get('GEMINI_API_KEY', '')
        if not api_key:
            print('[analyze_character_image] GEMINI_API_KEY 없음')
            return ''
        client = _genai.Client(api_key=api_key)
        b64 = image_data.split(',')[1] if ',' in image_data else image_data
        img_bytes = _b64.b64decode(b64)
        mime = 'image/jpeg'
        if img_bytes[:8] == b'\x89PNG\r\n\x1a\n':
            mime = 'image/png'
        elif img_bytes[:4] == b'RIFF' and img_bytes[8:12] == b'WEBP':
            mime = 'image/webp'
        response = _gemini_generate_with_retry(
            client, 'gemini-2.5-flash',
            contents=[
                _types.Part.from_bytes(data=img_bytes, mime_type=mime),
                (
                    "Analyze this character image and describe its physical appearance in exquisite detail in English. "
                    "Focus strictly on defining features: species, breed, age, body type, coat/hair colors, unique physical traits, "
                    "distinctive facial features, and specific clothing/accessories. "
                    "Do NOT describe the pose, expression, action, background, or lighting. "
                    "Important: Return ONLY a concise visual description paragraph under 50 words. No intros, no pleasantries."
                )
            ]
        )
        result = response.text.strip()
        print(f'[analyze_character_image] 분석 성공: "{result[:100]}"')
        return result
    except Exception as e:
        print(f'[analyze_character_image] 실패: {type(e).__name__}: {e}')
        return ''


def _web_cleanup_old_task_folders(keep=2):
    """[v4.5.4] 웹 영상생성기용 static/outputs 폴더 오래된 task 정리"""
    outputs_dir = os.path.join(_WEB_APP_DIR, 'static', 'outputs')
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


def _strip_meta_commentary(text):
    """[v4.5.4] 웹 영상생성기용 AI 메타 설명 제거"""
    import re as _re
    _LINE_PATTERNS = [
        r'^[\xbc\xbd\xbe]\s*[\(\(]?\s*\d',
        r'^\s*[\xbc\xbd\xbe]\s*$',
        r'\([0-9,]+자\)\s*$',
        r'총\s*글자\s*수',
        r'초당\s*[\d.]+\s*글자',
        r'글자\s*/\s*초',
        r'분량\s*규칙',
        r'준수\s*했습니다',
        r'나레이션\s*대본\s*텍스트만\s*출력',
        r'씬\s*구분\s*없이.*나레이션',
        r'제약\s*사항.*준수',
        r'목표\s*범위.*자',
        r'\d[\d,]+\s*자\s*[/\uff0f]\s*[\d.]+\s*글자',
        r'^\s*[-*]\s*(나레이션|씬\s*구분|메타|출력|대본)',
    ]
    text = _re.sub(r'^[\xbc\xbd\xbe]\s*', '', text, flags=_re.MULTILINE)
    lines = text.split('\n')
    filtered = []
    for line in lines:
        stripped = line.strip()
        if any(_re.search(p, stripped) for p in _LINE_PATTERNS):
            continue
        filtered.append(line)
    i = len(filtered) - 1
    while i >= 0:
        line = filtered[i].strip()
        if not line or _re.match(r'^[-*=]{2,}$', line):
            i -= 1
            continue
        break
    return '\n'.join(filtered[:i + 1]).strip()


def _merge_timing_to_phrases(timing_data, max_chars=12, pause_threshold=0.25):
    """[v4.5.4] 웹 영상생성기용 timing.json 단어 -> 자막 구절 병합."""
    import re as _re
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
    PUNCT_BREAK = _re.compile(r'[,\uff0c\u3002.!?\uff01\uff1f]$')
    for idx, w in enumerate(words):
        txt = w['text']
        new_len = len(''.join(buf_texts)) + len(txt)
        pause = (w['start'] - buf_end) if buf_texts else 0
        if buf_texts and (
            new_len > max_chars
            or PUNCT_BREAK.search(buf_texts[-1])
            or pause >= pause_threshold
        ):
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
    if buf_texts:
        phrases.append({
            'text': ' '.join(buf_texts),
            'start': round(buf_start, 3),
            'end': round(buf_end, 3),
        })
    return phrases


# ── [v4.5.4] 웹 영상생성기용 API 라우트 ─────────────────────────────────────

@app.route('/api/step/init', methods=['POST'])
def api_web_step_init():
    """[v4.5.4] 웹 영상생성기: 6단계 위자드 task 생성 + progress.json 초기 저장"""
    try:
        data = request.get_json() or {}
        for key in ('style_ref', 'character_ref'):
            token = data.get(f'{key}_token')
            if not token:
                continue
            if token in _ref_image_store:
                _src = _ref_image_store[token]
                img_data = _src.get('data', '')
                if img_data:
                    data[key] = img_data
                if key == 'style_ref':
                    data['style_keywords'] = _src.get('text', '') or _src.get('style_text', '')
                elif key == 'character_ref':
                    data['character_keywords'] = _src.get('text', '')
                    if _src.get('char_style_text'):
                        data['char_style_keywords'] = _src['char_style_text']
        data['gemini_api_key'] = os.environ.get('GEMINI_API_KEY', '')
        data['aws_polly_access_key'] = os.environ.get('AWS_POLLY_ACCESS_KEY', '')
        data['aws_polly_secret_key'] = os.environ.get('AWS_POLLY_SECRET_KEY', '')
        data['aws_polly_region'] = os.environ.get('AWS_POLLY_REGION', 'ap-northeast-2')
        data['elevenlabs_api_key'] = os.environ.get('ELEVENLABS_API_KEY', '')
        task_id = str(uuid.uuid4())
        _web_cleanup_old_task_folders(keep=3)
        pipeline = video_maker.StepByStepPipeline(task_id, data)
        pipeline._save_progress(current_step=3, scenes=[], settings=data)
        print(f'[web/step/init] task_id={task_id}')
        return jsonify({'success': True, 'task_id': task_id})
    except Exception as e:
        print(f'[web/step/init] {e}')
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/step/subtitle_split', methods=['POST'])
def api_web_step_subtitle_split():
    """[v4.5.4] 웹 영상생성기: 씬별 narration을 Gemini로 자막 구절 분할"""
    data = request.get_json(silent=True) or {}
    scenes = data.get('scenes', [])
    max_chars = int(data.get('max_chars', 12))
    ratio = data.get('ratio', '9:16')
    _gemini_key = os.environ.get('GEMINI_API_KEY', '')

    def _gemini_split(narration, mc):
        if not _gemini_key or len(narration.replace(' ', '')) <= mc:
            return None
        try:
            from google import genai
            from google.genai import types
            if ratio == '9:16':
                _prompt = (
                    f"다음 나레이션을 숏폼 자막용으로 줄 나누기 해주세요.\n\n"
                    f"[줄 나누기 규칙]\n"
                    f"1. 의미 단위(주어/목적어/서술어)로 짧게 끊을 것\n"
                    f"2. 한 줄당 공백 제외 {mc}자를 절대 넘지 말 것\n"
                    f"3. 각 줄을 한 줄에 하나씩 출력할 것\n"
                    f"4. 줄 번호, 설명, 따옴표 등 없이 순수 텍스트만 출력\n"
                    f"5. 원문의 단어를 절대 바꾸거나 빠뜨리지 말 것\n"
                    f"6. 조사(은/는/이/가/을/를/에서/의 등)는 앞 단어와 같은 줄에 유지\n"
                    f"7. 줄 시작이 조사나 의존 형태소로 시작하면 안 됨\n\n"
                    f"[나레이션]\n{narration}"
                )
            else:
                _prompt = (
                    f"다음 나레이션을 롱폼(16:9) 자막용으로 줄 나누기 해주세요.\n\n"
                    f"[줄 나누기 규칙]\n"
                    f"1. 의미가 완성되는 절 또는 문장 단위로 끊을 것\n"
                    f"2. 한 줄당 공백 제외 {mc}자를 절대 넘지 말 것 (최우선)\n"
                    f"3. 각 줄을 한 줄에 하나씩 출력할 것\n"
                    f"4. 줄 번호, 설명, 따옴표 등 없이 순수 텍스트만 출력\n"
                    f"5. 원문의 단어를 절대 바꾸거나 빠뜨리지 말 것\n"
                    f"6. 조사(은/는/이/가/을/를/에서/의 등)는 앞 단어와 같은 줄에 유지\n\n"
                    f"[나레이션]\n{narration}"
                )
            client = genai.Client(api_key=_gemini_key)
            response = _gemini_generate_with_retry(
                client, 'gemini-2.5-flash', contents=_prompt,
                config=types.GenerateContentConfig(
                    temperature=0.1,
                    thinking_config=types.ThinkingConfig(thinking_budget=0),
                )
            )
            if response and response.text:
                lines = [l.strip() for l in response.text.strip().split('\n') if l.strip()]
                combined = ''.join(lines).replace(' ', '')
                original_ns = narration.replace(' ', '')
                if lines and all(len(l.replace(' ', '')) <= mc + 3 for l in lines) and len(original_ns) * 0.85 <= len(combined) <= len(original_ns) * 1.15:
                    return lines
        except Exception as _e:
            print(f'[web/subtitle_split] Gemini 실패: {_e}')
        return None

    def _mechanical_split(narration, mc):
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

    result_scenes = []
    for sc in scenes:
        idx = sc.get('index', 0)
        narration = sc.get('narration', '').strip()
        phrases = _gemini_split(narration, max_chars)
        method = 'gemini'
        if not phrases:
            phrases = _mechanical_split(narration, max_chars)
            method = 'mechanical'
        subtitle_phrases = [{'text': p, 'effect': 'fadein'} for p in phrases if p.strip()]
        print(f'[web/subtitle_split] scene{idx}: {method} -> {len(subtitle_phrases)} phrases')
        result_scenes.append({'index': idx, 'subtitle_phrases': subtitle_phrases})
    return jsonify({'success': True, 'scenes': result_scenes})


@app.route('/api/step/run/<task_id>/<int:step_num>', methods=['POST'])
def api_web_step_run(task_id, step_num):
    """[v4.5.4] 웹 영상생성기: 단계 실행 (4=씬분할, 5=TTS, 6=이미지생성).
    Whisk은 웹에서 미지원."""
    try:
        data = request.get_json() or {}
        progress = video_maker.load_step_progress(task_id, _WEB_APP_DIR)
        if not progress:
            return jsonify({'success': False, 'error': '진행 데이터가 없습니다. 처음부터 다시 시작해주세요.'}), 404
        settings = progress.get('settings', {})
        settings['gemini_api_key'] = os.environ.get('GEMINI_API_KEY', '')
        settings['aws_polly_access_key'] = os.environ.get('AWS_POLLY_ACCESS_KEY', '')
        settings['aws_polly_secret_key'] = os.environ.get('AWS_POLLY_SECRET_KEY', '')
        settings['aws_polly_region'] = os.environ.get('AWS_POLLY_REGION', 'ap-northeast-2')
        settings['elevenlabs_api_key'] = os.environ.get('ELEVENLABS_API_KEY', '')
        # [v4.5.4] 웹에서 Whisk 미지원
        if step_num == 6 and settings.get('image_provider') == 'whisk':
            return jsonify({'success': False, 'error': '웹 버전에서는 Whisk을 지원하지 않습니다. Gemini Flash를 사용해주세요.'}), 400
        settings['_server_port'] = request.host.split(':')[-1] if ':' in request.host else '8080'
        pipeline = video_maker.StepByStepPipeline(task_id, settings)
        if step_num == 4:
            pipeline.start_scene_split()
        elif step_num == 5:
            scenes = data.get('scenes') or progress.get('scenes', [])
            if data.get('tts_script'):
                settings['tts_script'] = data['tts_script']
            pipeline.start_tts(scenes)
        elif step_num == 6:
            scenes = data.get('scenes') or progress.get('scenes', [])
            pipeline.start_images(scenes)
        else:
            return jsonify({'success': False, 'error': f'알 수 없는 단계: {step_num}'}), 400
        print(f'[web/step/run] task_id={task_id} step={step_num} started')
        return jsonify({'success': True, 'task_id': task_id})
    except Exception as e:
        print(f'[web/step/run] {e}')
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/step/status/<task_id>', methods=['GET'])
def api_web_step_status(task_id):
    """[v4.5.4] 웹 영상생성기: 단계 실행 상태 폴링"""
    status = video_maker.get_task_status(task_id)
    return jsonify(status)


@app.route('/api/step/save/<task_id>', methods=['POST'])
def api_web_step_save(task_id):
    """[v4.5.4] 웹 영상생성기: 수동 저장"""
    try:
        data = request.get_json() or {}
        progress = video_maker.load_step_progress(task_id, _WEB_APP_DIR) or {}
        current_step = data.get('current_step') or progress.get('current_step') or 3
        scenes = data.get('scenes') if 'scenes' in data else None
        settings = dict(data.get('settings') or progress.get('settings') or {})
        if data.get('tts_script'):
            settings['tts_script'] = data['tts_script']
        pipeline = video_maker.StepByStepPipeline(task_id, settings)
        pipeline._save_progress(current_step=current_step, scenes=scenes, settings=settings)
        print(f'[web/step/save] task_id={task_id} step={current_step}')
        return jsonify({'success': True})
    except Exception as e:
        print(f'[web/step/save] {e}')
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/step/check_resume', methods=['GET'])
def api_web_step_check_resume():
    """[v4.5.4] 웹 영상생성기: 미완료 작업 탐색"""
    try:
        progress = video_maker.find_latest_step_progress(_WEB_APP_DIR)
        if progress:
            return jsonify({
                'found': True,
                'task_id': progress.get('task_id', ''),
                'current_step': progress.get('current_step', 0),
                'updated_at': progress.get('updated_at', ''),
                'script_preview': (progress.get('settings', {}).get('script', '') or '')[:60],
                'scene_count': len(progress.get('scenes', [])),
                'settings': progress.get('settings', {}),
            })
        return jsonify({'found': False})
    except Exception as e:
        print(f'[web/step/check_resume] {e}')
        return jsonify({'found': False, 'error': str(e)})


@app.route('/api/step/load/<task_id>', methods=['GET'])
def api_web_step_load(task_id):
    """[v4.5.4] 웹 영상생성기: 저장된 progress.json 전체 로드"""
    try:
        progress = video_maker.load_step_progress(task_id, _WEB_APP_DIR)
        if not progress:
            return jsonify({'success': False, 'error': '저장된 데이터가 없습니다.'}), 404
        return jsonify({'success': True, 'data': progress})
    except Exception as e:
        print(f'[web/step/load] {e}')
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/step/regen_image/<task_id>/<int:scene_idx>', methods=['POST'])
def api_web_step_regen_image(task_id, scene_idx):
    """[v4.5.4] 웹 영상생성기: 특정 씬 이미지만 재생성 (Gemini Flash only)"""
    try:
        data = request.get_json() or {}
        progress = video_maker.load_step_progress(task_id, _WEB_APP_DIR)
        if not progress:
            return jsonify({'success': False, 'error': '진행 데이터가 없습니다.'}), 404
        settings = progress.get('settings', {})
        scenes = data.get('scenes') or progress.get('scenes', [])
        # ref 이미지 복원
        for key in ('style_ref', 'character_ref'):
            if settings.get(key):
                continue
            token = settings.get(f'{key}_token')
            if not token or token not in _ref_image_store:
                continue
            stored = _ref_image_store[token]
            if stored.get('data'):
                settings[key] = stored['data']
            if key == 'style_ref' and stored.get('text') and not settings.get('style_keywords'):
                settings['style_keywords'] = stored['text']
            elif key == 'character_ref':
                if stored.get('text') and not settings.get('character_keywords'):
                    settings['character_keywords'] = stored['text']
                if stored.get('char_style_text') and not settings.get('char_style_keywords'):
                    settings['char_style_keywords'] = stored['char_style_text']
        settings['gemini_api_key'] = os.environ.get('GEMINI_API_KEY', '')
        settings['aws_polly_access_key'] = os.environ.get('AWS_POLLY_ACCESS_KEY', '')
        settings['aws_polly_secret_key'] = os.environ.get('AWS_POLLY_SECRET_KEY', '')
        settings['aws_polly_region'] = os.environ.get('AWS_POLLY_REGION', 'ap-northeast-2')
        settings['elevenlabs_api_key'] = os.environ.get('ELEVENLABS_API_KEY', '')
        if scene_idx < 0 or scene_idx >= len(scenes):
            return jsonify({'success': False, 'error': '잘못된 씬 인덱스입니다.'}), 400
        target_scene = scenes[scene_idx]
        task_id_str = str(uuid.uuid4())[:8]
        pipeline = video_maker.StepByStepPipeline(task_id_str, settings)
        ratio = settings.get('ratio', '9:16')
        task_dir = os.path.join(_WEB_APP_DIR, 'static', 'outputs', task_id)
        audio_url = target_scene.get('audio_url', '')
        audio_path_abs = ''
        if audio_url:
            fname = os.path.basename(audio_url)
            audio_path_abs = os.path.join(task_dir, fname)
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
                _scene_num = scene_obj[0].get('scene_number', scene_idx + 1)
                _old_img = os.path.join(task_dir, f'scene_{_scene_num}.png')
                if os.path.exists(_old_img):
                    try:
                        os.remove(_old_img)
                    except Exception:
                        pass
                result = pipeline._generate_images_gemini_flash(scene_obj, ratio, task_dir)
                sc = result[0] if result else {}
                image_path = sc.get('image_path', '')
                image_url = ''
                if image_path and os.path.exists(image_path):
                    image_url = f"/static/outputs/{task_id}/{os.path.basename(image_path)}"
                video_maker.task_status_store[task_id_str] = {
                    'status': 'done', 'completed': True, 'progress': 100,
                    'scenes': [{'image_url': image_url, 'image_path': image_path, 'image_prompt': scene_obj[0]['image_prompt']}],
                    'scene_idx': scene_idx,
                }
            except Exception as _e:
                print(f'[web/regen_image] {_e}')
                traceback.print_exc()
                video_maker.task_status_store[task_id_str] = {'status': 'error', 'completed': True, 'error': str(_e), 'scene_idx': scene_idx}
        video_maker.task_status_store[task_id_str] = {'status': 'running', 'completed': False, 'progress': 0}
        threading.Thread(target=_do_regen, daemon=True).start()
        return jsonify({'success': True, 'regen_task_id': task_id_str})
    except Exception as e:
        print(f'[web/step/regen_image] {e}')
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/step/regen_audio/<task_id>/<int:scene_idx>', methods=['POST'])
def api_web_step_regen_audio(task_id, scene_idx):
    """[v4.5.4] 웹 영상생성기: 특정 씬 오디오만 재생성"""
    try:
        data = request.get_json() or {}
        progress = video_maker.load_step_progress(task_id, _WEB_APP_DIR)
        if not progress:
            return jsonify({'success': False, 'error': '진행 데이터가 없습니다.'}), 404
        settings = progress.get('settings', {})
        scenes = data.get('scenes') or progress.get('scenes', [])
        settings['gemini_api_key'] = os.environ.get('GEMINI_API_KEY', '')
        settings['aws_polly_access_key'] = os.environ.get('AWS_POLLY_ACCESS_KEY', '')
        settings['aws_polly_secret_key'] = os.environ.get('AWS_POLLY_SECRET_KEY', '')
        settings['aws_polly_region'] = os.environ.get('AWS_POLLY_REGION', 'ap-northeast-2')
        settings['elevenlabs_api_key'] = os.environ.get('ELEVENLABS_API_KEY', '')
        if scene_idx < 0 or scene_idx >= len(scenes):
            return jsonify({'success': False, 'error': '잘못된 씬 인덱스입니다.'}), 400
        target_scene = scenes[scene_idx]
        voice = settings.get('voice', 'nova')
        task_dir = os.path.join(_WEB_APP_DIR, 'static', 'outputs', task_id)
        task_id_str = str(uuid.uuid4())[:8]
        pipeline = video_maker.StepByStepPipeline(task_id, settings)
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
                video_maker.task_status_store[task_id_str] = {
                    'status': 'completed', 'completed': True, 'progress': 100,
                    'audio_url': audio_url,
                    'audio_duration': round(float(sc.get('audio_duration', 3.0)), 2),
                    'scene_idx': scene_idx,
                }
            except Exception as _e:
                print(f'[web/regen_audio] {_e}')
                video_maker.task_status_store[task_id_str] = {'status': 'error', 'completed': True, 'error': str(_e), 'scene_idx': scene_idx}
        video_maker.task_status_store[task_id_str] = {'status': 'running', 'completed': False, 'progress': 0}
        threading.Thread(target=_do_regen_audio, daemon=True).start()
        return jsonify({'success': True, 'regen_task_id': task_id_str})
    except Exception as e:
        print(f'[web/step/regen_audio] {e}')
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/step/regen_prompt_for_scene', methods=['POST'])
def api_web_step_regen_prompt():
    """[v4.5.4] 웹 영상생성기: 이미지 프롬프트 재생성 (Gemini)"""
    try:
        import json as _json
        data = request.get_json() or {}
        task_id = data.get('task_id', '')
        narrations = data.get('narrations', [])
        context_scenes = data.get('context_scenes', [])
        user_direction = data.get('user_direction', '').strip()
        if not narrations:
            return jsonify({'success': False, 'error': '나레이션이 없습니다.'}), 400
        api_key = os.environ.get('GEMINI_API_KEY', '')
        if not api_key:
            return jsonify({'success': False, 'error': 'Gemini API 키가 없습니다.'}), 400
        ratio = '9:16'
        style_keywords = 'cinematic, photorealistic'
        character_keywords = ''
        char_style_keywords = ''
        if task_id:
            progress = video_maker.load_step_progress(task_id, _WEB_APP_DIR)
            if progress:
                settings = progress.get('settings', {})
                ratio = settings.get('ratio', '9:16')
                style_keywords = settings.get('style_keywords', 'cinematic, photorealistic')
                character_keywords = settings.get('character_keywords', '')
                char_style_keywords = settings.get('char_style_keywords', '')
            meta_path = os.path.join(_WEB_APP_DIR, 'static', 'outputs', task_id, 'metadata.json')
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
                except Exception:
                    pass
        from google import genai as _genai
        from google.genai import types as _gtypes
        prev_scenes = [s for s in context_scenes if s.get('role') == 'prev']
        next_scenes = [s for s in context_scenes if s.get('role') == 'next']
        context_block = ''
        if prev_scenes:
            lines = []
            for s in prev_scenes:
                lines.append(f'  Narration: "{s.get("narration", "")}"')
                if s.get('image_prompt'):
                    lines.append(f'  Visual: {s["image_prompt"]}')
            context_block += 'PREVIOUS SCENE(S) for visual continuity:\n' + '\n'.join(lines) + '\n\n'
        if next_scenes:
            lines = []
            for s in next_scenes:
                lines.append(f'  Narration: "{s.get("narration", "")}"')
                if s.get('image_prompt'):
                    lines.append(f'  Visual: {s["image_prompt"]}')
            context_block += 'NEXT SCENE(S) for visual continuity:\n' + '\n'.join(lines) + '\n\n'
        style_block = f"Art style: {style_keywords}" if style_keywords else ''
        char_block = ''
        if character_keywords:
            char_block = f"Character reference (keep consistent): {character_keywords}"
            if char_style_keywords:
                char_block += f"\nCharacter art style: {char_style_keywords}"
        user_direction_block = ''
        if user_direction:
            user_direction_block = f'USER DIRECTION (highest priority, override defaults if needed): {user_direction}\n\n'
        narr_list = '\n'.join([f'{i+1}. "{n}"' for i, n in enumerate(narrations)])
        prompt_rules = ('Rules:\n'
            '- WHO + DOING WHAT + WHERE + EMOTION + camera angle + lighting\n'
            '- Match visually to what the narration describes\n'
            '- If USER DIRECTION is given (may be Korean), translate it and reflect it in the prompt with highest priority\n'
            '- Maintain visual continuity with the previous/next scenes above\n'
            '- Keep the same character appearance and art style throughout\n'
            '- NO text/letters in the image\n'
            '- Return ONLY valid JSON: {"scenes": [{"image_prompt": "..."}]}')
        prompt = (f'You are an AI video director creating a visually consistent story video.\n'
            f'For each numbered Korean narration below, create ONE cinematic English image prompt.\n\n'
            f'{"=" * 50}\nVISUAL STYLE (apply to ALL scenes):\n{style_block}\n{char_block}\n{"=" * 50}\n'
            f'{user_direction_block}{context_block}{prompt_rules}\n\nNarrations to generate prompts for:\n{narr_list}')
        client = _genai.Client(api_key=api_key)
        resp = _gemini_generate_with_retry(
            client, 'gemini-2.5-flash', contents=prompt,
            config=_gtypes.GenerateContentConfig(response_mime_type='application/json', temperature=0.7)
        )
        raw_text = (resp.text or '').strip()
        result = _json.loads(raw_text)
        scenes_out = result.get('scenes', [])
        image_prompts = [s.get('image_prompt', '') for s in scenes_out]
        while len(image_prompts) < len(narrations):
            image_prompts.append('')
        return jsonify({'success': True, 'image_prompts': image_prompts})
    except Exception as e:
        print(f'[web/step/regen_prompt] {e}')
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/step/finalize/<task_id>', methods=['POST'])
def api_web_step_finalize(task_id):
    """[v4.5.4] 웹 영상생성기: 스토리보드 확인 완료 -> step=7 저장"""
    try:
        data = request.get_json() or {}
        scenes = data.get('scenes', [])
        progress = video_maker.load_step_progress(task_id, _WEB_APP_DIR)
        settings = (progress or {}).get('settings', {})
        pipeline = video_maker.StepByStepPipeline(task_id, settings)
        pipeline._save_progress(current_step=7, scenes=scenes, settings=settings)
        print(f'[web/step/finalize] task_id={task_id} scenes={len(scenes)}')
        return jsonify({'success': True, 'task_id': task_id, 'scenes': scenes})
    except Exception as e:
        print(f'[web/step/finalize] {e}')
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


# ── C. Additional routes ─────────────────────────────────────────────────────

@app.route('/api/generate_script', methods=['POST'])
def api_web_generate_script():
    """[v4.5.4] 웹 영상생성기: 대본 생성 (리서치 + 대본 작성 2단계)"""
    import re as _re
    try:
        data = request.json or {}
        keyword = data.get('keyword', '').strip()
        video_ratio = data.get('ratio', '9:16')
        if not keyword:
            return jsonify({'success': False, 'error': '주제 또는 키워드를 입력해주세요.'}), 400
        user_minutes = int(data.get('duration_minutes', 0))
        user_seconds = int(data.get('duration_seconds', 0))
        total_seconds = user_minutes * 60 + user_seconds
        voice_lang = data.get('voice_lang', 'ko')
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
        if video_ratio == '9:16':
            format_desc = '숏폼(세로형, 60초 이내)'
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
        gemini_key = os.environ.get('GEMINI_API_KEY', '')
        if not gemini_key:
            return jsonify({'success': False, 'error': 'Gemini API 키가 설정되지 않았습니다.'}), 400
        from google import genai as _genai
        from google.genai import types as _gtypes
        from datetime import timezone, timedelta as _tdd
        _kst = timezone(_tdd(hours=9))
        _today = datetime.now(_kst).strftime('%Y년 %m월 %d일')
        client = _genai.Client(api_key=gemini_key)
        # Step 1: Google Search 리서치
        _research_prompt = (
            f'[오늘: {_today}]\n'
            f'다음 주제에 대해 유튜브 대본 작성을 위한 핵심 정보를 조사해주세요.\n'
            f'주제: {keyword}\n\n'
            f'- 최신 사실, 수치, 사례, 배경을 최대한 풍부하게 수집하세요\n'
            f'- 대본에 쓸 수 있는 흥미로운 에피소드·반전·구체적 사례 위주로\n'
            f'- 수집한 정보를 항목별로 정리해주세요 (요약 금지, 상세히)')
        _research_text = ''
        try:
            _r_resp = _gemini_generate_with_grounding(
                client, 'gemini-2.5-flash', _research_prompt,
                max_output_tokens=8192, thinking_budget=0)
            _research_text = (_r_resp.text or '').strip()
            print(f'[web/generate_script] 리서치 완료: {len(_research_text)}자')
        except Exception as _re_err:
            print(f'[web/generate_script] 리서치 실패 ({_re_err}), 키워드만으로 진행')
        # Step 2: 대본 작성
        _source_section = (
            f'[리서치 자료]\n{_research_text}\n\n' if _research_text else f'[주제]\n{keyword}\n\n')
        _write_prompt = (
            f'[오늘: {_today}]\n'
            f'당신은 유튜브 대본 전문 작가입니다. 아래 리서치 자료를 바탕으로 나레이션 대본을 작성하세요.\n'
            f'{lang_instr}\n\n'
            f'{_source_section}'
            f'[작성 조건]\n주제: {keyword}\n형식: YouTube {format_desc} / TTS 나레이션 전용\n\n'
            f'[분량]\n목표: {duration_guide}\nTTS 속도: 초당 {cps}글자 ({lang_name} 기준)\n'
            f'허용 범위: {int(target_chars * 0.90):,}~{int(target_chars * 1.10):,}자\n'
            f'체크포인트: 25%={int(target_chars * 0.25):,}자 / 50%={int(target_chars * 0.5):,}자 / 75%={int(target_chars * 0.75):,}자\n'
            f'체크포인트 기호나 글자수 정보를 대본 안에 절대 삽입하지 마세요.\n\n'
            f'[제약]\n1. 팩트: 리서치에 있는 사실·수치만 사용\n'
            f'2. TTS 규칙: 한글(영어) 괄호 병기 금지\n'
            f'3. 출력: 나레이션만. 씬 구분·메타 정보 없이.\n'
            f'4. 절대 금지: 메타 문구·체크포인트 마커\n'
            f'5. 인물명 금지: 유튜버·채널명·방송인 이름 삽입 금지\n'
            f'6. 자기소개·인터뷰 형식 금지\n\n'
            f'[품질]\n- 첫 문장: 강한 후크 / 중반: 궁금증·반전 배치 / 마무리: 인상적인 문장\n'
            f'- 독창적 관점·해석 포함 (단순 정보 나열 금지)\n'
            f'- 대화체, 팩트가 강하면 수식어 절제\n\n'
            f'나레이션 대본만 출력하세요.')
        try:
            _w_resp = _gemini_generate_with_retry(
                client, 'gemini-2.5-flash', contents=_write_prompt,
                config=_gtypes.GenerateContentConfig(
                    max_output_tokens=65536,
                    thinking_config=_gtypes.ThinkingConfig(thinking_budget=0)))
            generated_script = _strip_meta_commentary((_w_resp.text or '').strip())
        except Exception as _we:
            print(f'[web/generate_script] 대본 작성 실패: {_we}')
            traceback.print_exc()
            return jsonify({'success': False, 'error': f'대본 작성 중 오류: {_we}'}), 500
        if not generated_script:
            return jsonify({'success': False, 'error': '대본 생성에 실패했습니다.'}), 500
        print(f'[web/generate_script] 완료: {len(generated_script)}자 (목표 {target_chars}자)')
        return jsonify({'success': True, 'script': generated_script, 'generated_length': len(generated_script)})
    except Exception as e:
        print(f'[web/generate_script] {e}')
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/store_ref_image', methods=['POST'])
def api_web_store_ref_image():
    """[v4.5.4] 웹 영상생성기: 레퍼런스 이미지 저장 + 비동기 분석"""
    try:
        data = request.json or {}
        image_type = data.get('type', 'style')
        image_data = data.get('data', '')
        if not image_data:
            return jsonify({'success': False, 'error': '이미지 데이터가 없습니다.'}), 400
        token = f"{image_type}_{uuid.uuid4().hex[:12]}"
        _ref_image_store[token] = {'data': image_data, 'text': '', 'type': image_type, 'style_text': '', 'char_style_text': ''}
        while len(_ref_image_store) > 20:
            old_key = next(iter(_ref_image_store))
            del _ref_image_store[old_key]
        gemini_key = os.environ.get('GEMINI_API_KEY', '')
        if gemini_key and image_type in ('style', 'character'):
            def _run_analysis():
                try:
                    if image_type == 'style':
                        analyzed_text = _analyze_style_image(image_data)
                        if token in _ref_image_store:
                            _ref_image_store[token]['text'] = analyzed_text
                            _ref_image_store[token]['style_text'] = analyzed_text
                    elif image_type == 'character':
                        analyzed_text = _analyze_character_image(image_data)
                        char_style_text = _analyze_style_image(image_data)
                        if token in _ref_image_store:
                            _ref_image_store[token]['text'] = analyzed_text
                            _ref_image_store[token]['style_text'] = char_style_text or analyzed_text
                            _ref_image_store[token]['char_style_text'] = char_style_text
                except Exception as e:
                    print(f'[web/store_ref_image] background analysis error: {e}')
            threading.Thread(target=_run_analysis, daemon=True).start()
        return jsonify({'success': True, 'token': token})
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/tts_correct', methods=['POST'])
def api_web_tts_correct():
    """[v4.5.4] 웹 영상생성기: Gemini Flash로 TTS 교정"""
    from google import genai as _g
    from google.genai import types as _t
    data = request.get_json() or {}
    script = data.get('script', '').strip()
    if not script:
        return jsonify({'success': False, 'error': '대본이 없습니다.'})
    gemini_key = os.environ.get('GEMINI_API_KEY', '')
    if not gemini_key:
        return jsonify({'success': False, 'error': 'Gemini API 키가 설정되지 않았습니다.'})
    try:
        client = _g.Client(api_key=gemini_key)
        prompt = (
            "너는 한국어 TTS(Text-to-Speech) 교정 전문가야.\n"
            "아래 대본을 TTS가 자연스럽게 읽을 수 있도록 교정해줘.\n\n"
            "교정 규칙:\n"
            "1. 모든 아라비아 숫자는 반드시 한글로 변환\n"
            "2. 숫자 뒤에 한국어 단위/조사가 바로 붙는 경우 반드시 띄어쓰기 없이 붙여쓸 것\n"
            "3. 영문 약어 -> 한국어 발음: GDP->지디피, CEO->씨이오, AI->에이아이\n"
            "4. 특수기호: ...->., ~-> , &->앤\n"
            "5. 인터넷 표현 제거\n"
            "6. TTS가 이상하게 읽을 영어 단어 -> 한국어 발음으로 변환 (고유명사 유지)\n\n"
            "절대 금지: 내용 요약/변경, 문장 구조 변경, 불필요한 설명 추가\n\n"
            "교정된 대본 텍스트만 반환해. 다른 설명 없이.\n\n"
            f"[대본]\n{script}")
        resp = _gemini_generate_with_retry(
            client, 'gemini-2.5-flash', contents=prompt,
            config=_t.GenerateContentConfig(temperature=0, max_output_tokens=16384))
        corrected = resp.text.strip()
        return jsonify({'success': True, 'corrected': corrected, 'original': script})
    except Exception as e:
        print(f'[web/tts_correct] {e}')
        return jsonify({'success': False, 'error': str(e)})


@app.route('/api/translate_prompt', methods=['POST'])
def api_web_translate_prompt():
    """[v4.5.4] 웹 영상생성기: 스토리보드 이미지 프롬프트 양방향 번역"""
    try:
        data = request.get_json() or {}
        text = (data.get('text') or '').strip()
        to = (data.get('to') or 'ko').lower()
        if not text:
            return jsonify({'success': False, 'error': 'text 가 비어있습니다.'}), 400
        if to not in ('ko', 'en'):
            return jsonify({'success': False, 'error': 'to 는 ko 또는 en 이어야 합니다.'}), 400
        api_key = os.environ.get('GEMINI_API_KEY', '')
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
                'If a term is already a well-known Korean word, use it directly.\n\n' + text)
        else:
            instruction = (
                'You are translating a Korean image-generation prompt back to natural English '
                'so it can be sent to an image generation model (Imagen/Whisk). '
                'Return ONLY the English translation, no explanation, no quotes, no markdown. '
                'Preserve cinematic/visual details (camera angle, lighting, composition, mood). '
                'If the Korean already contains English words or proper nouns, keep them as-is.\n\n' + text)
        resp = _gemini_generate_with_retry(
            client, 'gemini-2.5-flash', contents=instruction,
            config=_gtypes.GenerateContentConfig(
                max_output_tokens=800, temperature=0.3,
                thinking_config=_gtypes.ThinkingConfig(thinking_budget=0)))
        translated = (resp.text or '').strip()
        translated = translated.strip('"\'`')
        if translated.startswith('```'):
            translated = translated.split('\n', 1)[1] if '\n' in translated else translated[3:]
            if translated.endswith('```'):
                translated = translated[:-3]
            translated = translated.strip()
        if not translated:
            return jsonify({'success': False, 'error': '번역 결과가 비어있습니다.'}), 500
        return jsonify({'success': True, 'translated': translated})
    except Exception as e:
        print(f'[web/translate_prompt] {e}')
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/check_whisk_prompt', methods=['POST'])
def api_web_check_whisk_prompt():
    """[v4.5.4] 웹 영상생성기: Whisk 금지어 확인"""
    try:
        data = request.get_json() or {}
        prompt = (data.get('prompt') or '').strip()
        if not prompt:
            return jsonify({'found': [], 'sanitized': '', 'count': 0})
        try:
            from video_maker import sanitize_whisk_prompt as _vm_san_chk
            sanitized, found = _vm_san_chk(prompt)
        except Exception as _e:
            print(f'[web/check_whisk_prompt] sanitize import 실패: {_e}')
            return jsonify({'found': [], 'sanitized': prompt, 'count': 0})
        return jsonify({'found': found, 'sanitized': sanitized, 'count': len(found), 'changed': sanitized != prompt})
    except Exception as e:
        print(f'[web/check_whisk_prompt] {e}')
        return jsonify({'found': [], 'sanitized': '', 'count': 0, 'error': str(e)}), 500


@app.route('/api/export_capcut', methods=['POST'])
def api_web_export_capcut():
    """[v4.5.4] 웹 영상생성기: CapCut 내보내기 (모듈 존재 여부 확인)"""
    try:
        data = request.json or {}
        task_id = data.get('task_id', '').strip()
        if not task_id:
            return jsonify({'success': False, 'error': 'task_id가 필요합니다.'}), 400
        task_dir = os.path.join(_WEB_APP_DIR, 'static', 'outputs', task_id)
        if not os.path.isdir(task_dir):
            return jsonify({'success': False, 'error': '작업 폴더가 존재하지 않습니다.'}), 404
        try:
            from capcut_exporter import export_to_capcut
        except ImportError:
            return jsonify({'success': False, 'error': '웹 서버에서는 CapCut 내보내기를 지원하지 않습니다.'}), 400
        scene_subtitle_phrases = data.get('scene_subtitle_phrases', None)
        global_subtitle_phrases = data.get('global_subtitle_phrases', None)
        result = export_to_capcut(
            task_dir, project_name=f"TubeUp - {task_id[:8]}",
            scene_subtitle_phrases=scene_subtitle_phrases,
            global_subtitle_phrases=global_subtitle_phrases)
        return jsonify(result)
    except Exception as e:
        print(f'[web/export_capcut] {e}')
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/load_task_progress/<task_id>', methods=['GET'])
def api_web_load_task_progress(task_id):
    """[v4.5.4] 웹 영상생성기: 편집기 로딩 진행률"""
    p = _load_task_progress.get(task_id, {'percent': 0, 'message': '준비 중...'})
    return jsonify(p)


@app.route('/api/load_task_scenes/<task_id>', methods=['GET'])
def api_web_load_task_scenes(task_id):
    """[v4.5.4] 웹 영상생성기: 디스크 task 폴더에서 씬 데이터 재구성"""
    import json as _json, glob as _glob

    def _lp(pct, msg):
        _load_task_progress[task_id] = {'percent': pct, 'message': msg}

    _lp(0, '작업 폴더 확인 중...')
    try:
        task_dir = os.path.join(_WEB_APP_DIR, 'static', 'outputs', task_id)
        if not os.path.isdir(task_dir):
            return jsonify({'success': False, 'error': '작업 폴더를 찾을 수 없습니다'}), 404
        _lp(5, '메타데이터 로드 중...')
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
        img_files = sorted(
            _glob.glob(os.path.join(task_dir, 'scene_*.png')) +
            _glob.glob(os.path.join(task_dir, 'scene_*.jpg')) +
            _glob.glob(os.path.join(task_dir, 'scene_*.jpeg')),
            key=lambda p: int(''.join(filter(str.isdigit, os.path.basename(p).replace('scene_', '').split('.')[0])) or '0'))
        scenes = []
        for img_path in img_files:
            fname = os.path.basename(img_path)
            num_str = ''.join(filter(str.isdigit, fname.replace('scene_', '').split('.')[0]))
            if not num_str:
                continue
            n = int(num_str)
            if n < 1:
                continue
            idx = n - 1
            img_url = f'/static/outputs/{task_id}/{fname}'
            audio_url = ''
            duration = 3.0
            narration = ''
            scene_meta = {}
            if meta.get('scenes') and idx < len(meta['scenes']):
                try:
                    scene_meta = meta['scenes'][idx]
                    narration = scene_meta.get('narration', '')
                    if scene_meta.get('duration'):
                        duration = scene_meta['duration']
                except Exception:
                    pass
            full_narr_p = os.path.join(task_dir, '_full_narration.mp3')
            mp3_path = os.path.join(task_dir, f'scene_{n}.mp3')
            if os.path.isfile(full_narr_p):
                audio_url = ''
            elif os.path.isfile(mp3_path):
                audio_url = f'/static/outputs/{task_id}/scene_{n}.mp3'
            timing_path = os.path.join(task_dir, f'scene_{n}_timing.json')
            _meta_has_duration = bool(scene_meta.get('duration'))
            if os.path.isfile(timing_path):
                try:
                    with open(timing_path, encoding='utf-8') as f:
                        timing = _json.load(f)
                    if timing:
                        last = timing[-1]
                        total_ms = (last.get('offset', 0) + last.get('duration', 0)) / 10000
                        if total_ms > 0:
                            timing_dur = round(total_ms / 1000, 2)
                            if not _meta_has_duration and timing_dur > duration and timing_dur < 60:
                                duration = timing_dur
                        if not narration:
                            narration = ' '.join(t.get('text', '') for t in timing if t.get('text'))
                except Exception:
                    pass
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
                'index': idx, 'narration': narration,
                'tts_narration': scene_meta.get('tts_narration', ''),
                'image_prompt': scene_meta.get('image_prompt', ''),
                'image_url': img_url, 'audio_url': audio_url,
                'video_url': next(
                    (f'/static/outputs/{task_id}/{vf}' for vf in [
                        f'scene_{n}_grok.mp4', f'scene_{n}.mp4',
                        f'scene_{n}_video.mp4', f'scene_{n}_kling.mp4',
                    ] if os.path.isfile(os.path.join(task_dir, vf))), ''),
                'duration': duration, 'ratio': ratio,
                'image_motion': scene_meta.get('image_motion', ''),
                'full_audio_start_sec': scene_meta.get('full_audio_start_sec'),
                'full_audio_end_sec': scene_meta.get('full_audio_end_sec'),
            })
        if not scenes:
            return jsonify({'success': False, 'error': '씬 이미지 파일이 없습니다'}), 404
        _lp(20, f'{len(scenes)}개 씬 구성 완료...')
        _lp(25, '음성 타이밍 데이터 로드 중...')
        full_narr_url = None
        global_sub_phrases = []
        full_narr_path = os.path.join(task_dir, '_full_narration.mp3')
        if os.path.isfile(full_narr_path):
            full_narr_url = f'/static/outputs/{task_id}/_full_narration.mp3'
        _fwords = []
        _timing_json_path = os.path.join(task_dir, '_full_narration_timing.json')
        if os.path.isfile(_timing_json_path):
            try:
                with open(_timing_json_path, encoding='utf-8') as _tf:
                    _saved_timing = _json.load(_tf)
                for _tw in _saved_timing:
                    _tw_text = _tw.get('text', '').strip()
                    if not _tw_text:
                        continue
                    if 'offset' in _tw:
                        _tw_s = _tw['offset'] / 10_000_000
                        _tw_e = (_tw['offset'] + _tw.get('duration', 0)) / 10_000_000
                    else:
                        _tw_s = float(_tw.get('start', 0))
                        _tw_e = float(_tw.get('end', _tw_s + 0.05))
                    if _tw_e <= _tw_s:
                        _tw_e = _tw_s + 0.1
                    _fwords.append({'text': _tw_text, 'start': _tw_s, 'end': _tw_e})
            except Exception as _te:
                print(f'[web/load_task_scenes] timing 로드 실패: {_te}')
        _lp(30, '자막 싱크 계산 중...')
        if _fwords:
            _meta_global_subs = []
            _gs_path = os.path.join(task_dir, '_global_subtitles.json')
            if os.path.isfile(_gs_path):
                try:
                    with open(_gs_path, 'r', encoding='utf-8') as _gsf:
                        _meta_global_subs = _json.load(_gsf)
                except Exception:
                    pass
            if not _meta_global_subs:
                _meta_global_subs = meta.get('global_subtitles', [])
            if _meta_global_subs:
                global_sub_phrases = _meta_global_subs
                _lp(80, f'자막 {len(global_sub_phrases)}개 로드 완료')
            else:
                _ratio_type = meta.get('ratio', '9:16')
                _MAX_CHARS = 8 if _ratio_type == '9:16' else 34
                global_sub_phrases = _merge_timing_to_phrases(_fwords, max_chars=_MAX_CHARS)
                _lp(80, f'자막 {len(global_sub_phrases)}개 생성 완료')
        _lp(85, '오디오 길이 보정 중...')
        if scenes and os.path.isfile(full_narr_path):
            try:
                import subprocess as _subp_mp3, re as _re_mp3, shutil as _shutil_mp3
                _ffmpeg_mp3 = _shutil_mp3.which('ffmpeg') or 'ffmpeg'
                try:
                    import imageio_ffmpeg as _ioff
                    _ffmpeg_mp3 = _ioff.get_ffmpeg_exe()
                except Exception:
                    pass
                _r_mp3 = _subp_mp3.run(
                    [_ffmpeg_mp3, '-i', full_narr_path, '-hide_banner'],
                    capture_output=True, timeout=10)
                _m_mp3 = _re_mp3.search(
                    r'Duration:\s*(\d+):(\d+):(\d+\.\d+)',
                    _r_mp3.stderr.decode('utf-8', errors='replace'))
                _mp3_dur = (int(_m_mp3.group(1)) * 3600 + int(_m_mp3.group(2)) * 60 +
                            float(_m_mp3.group(3))) if _m_mp3 else 0.0
                _scene_total_dur = sum(float(s.get('duration') or 0) for s in scenes)
                if _mp3_dur > _scene_total_dur + 0.02:
                    _gap = _mp3_dur - _scene_total_dur
                    scenes[-1]['duration'] = round(scenes[-1].get('duration', 3.0) + _gap, 2)
            except Exception as _me:
                print(f'[web/load_task_scenes] MP3 duration 조회 실패: {_me}')
        _lp(95, '편집기 데이터 전송 중...')
        result = jsonify({
            'success': True, 'scenes': scenes, 'task_id': task_id,
            'ratio': ratio, 'full_narration_url': full_narr_url,
            'global_subtitle_phrases': global_sub_phrases,
            'global_subtitle_style': meta.get('global_subtitle_style', {}),
        })
        _lp(100, '완료')
        def _cleanup():
            time.sleep(5)
            _load_task_progress.pop(task_id, None)
        threading.Thread(target=_cleanup, daemon=True).start()
        return result
    except Exception as e:
        print(f'[web/load_task_scenes] {e}')
        traceback.print_exc()
        return jsonify({'success': False, 'error': str(e)}), 500


@app.route('/api/save_to_completed', methods=['POST'])
def api_web_save_to_completed():
    """[v4.5.4] 웹 영상생성기: 완성물 저장 (웹에서 미지원)"""
    return jsonify({'success': False, 'error': '웹 버전에서는 지원되지 않습니다.'})


@app.route('/api/open_completed_folder', methods=['POST'])
def api_web_open_completed_folder():
    """[v4.5.4] 웹 영상생성기: 완성물 폴더 열기 (웹에서 미지원)"""
    return jsonify({'success': False, 'error': '웹 버전에서는 지원되지 않습니다.'})


@app.route('/api/user/saved_assets', methods=['GET', 'POST', 'DELETE'])
def api_web_saved_assets():
    """[v4.5.4] 웹 영상생성기: 저장된 에셋 관리 (in-memory only)"""
    if request.method == 'GET':
        assets = []
        for token, store in _ref_image_store.items():
            assets.append({
                'token': token, 'type': store.get('type', 'style'),
                'analyzed_text': store.get('text', ''),
                'style_text': store.get('style_text', ''),
                'char_style_text': store.get('char_style_text', ''),
                'has_image': bool(store.get('data')),
            })
        return jsonify({'success': True, 'assets': assets})
    elif request.method == 'POST':
        data = request.get_json() or {}
        image_data = data.get('image_data', '') or data.get('data', '')
        image_type = data.get('type', 'style')
        if not image_data:
            return jsonify({'success': False, 'error': '이미지 데이터가 없습니다.'}), 400
        token = f"{image_type}_{uuid.uuid4().hex[:12]}"
        _ref_image_store[token] = {
            'data': image_data, 'text': data.get('analyzed_text', ''),
            'type': image_type, 'style_text': data.get('style_text', ''),
            'char_style_text': data.get('char_style_text', ''),
        }
        while len(_ref_image_store) > 20:
            old_key = next(iter(_ref_image_store))
            del _ref_image_store[old_key]
        return jsonify({'success': True, 'token': token})
    elif request.method == 'DELETE':
        data = request.get_json() or {}
        token = data.get('token', '') or data.get('id', '')
        if token and token in _ref_image_store:
            del _ref_image_store[token]
        return jsonify({'success': True})
    return jsonify({'success': False, 'error': '지원하지 않는 메서드'}), 405


# ══════════════════════════════════════════════════════════════════════════════
# ── [v4.5.4] 웹 영상생성기용 API 끝 ─────────────────────────────────────────
# ══════════════════════════════════════════════════════════════════════════════

# ── API 키 암호화 (Firestore 저장 시 평문 방지) ───────────────────────────
# Fernet 대칭 암호화. 키는 env var API_KEY_ENCRYPT_SECRET 에서 파생.
# 저장 형식: "enc:<base64-ciphertext>"  (enc: 접두사 없으면 평문 하위호환)
_API_KEY_ENCRYPT_SECRET = os.environ.get('API_KEY_ENCRYPT_SECRET', '')
_fernet_instance = None

def _get_fernet():
    global _fernet_instance
    if _fernet_instance:
        return _fernet_instance
    if not _API_KEY_ENCRYPT_SECRET:
        return None
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    from cryptography.hazmat.primitives import hashes
    from cryptography.fernet import Fernet
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b'tubeup-api-key-v1',
        iterations=100_000,
    )
    key = base64.urlsafe_b64encode(kdf.derive(_API_KEY_ENCRYPT_SECRET.encode()))
    _fernet_instance = Fernet(key)
    return _fernet_instance

def _encrypt_api_key(plaintext: str) -> str:
    if not plaintext:
        return ''
    f = _get_fernet()
    if not f:
        return plaintext  # 암호화 키 미설정 시 평문 저장 (하위호환)
    return 'enc:' + f.encrypt(plaintext.encode()).decode()

def _decrypt_api_key(stored: str) -> str:
    if not stored:
        return ''
    if not stored.startswith('enc:'):
        return stored  # 평문 (하위호환)
    f = _get_fernet()
    if not f:
        return ''  # 암호화 키 없으면 복호화 불가
    try:
        return f.decrypt(stored[4:].encode()).decode()
    except Exception:
        return ''  # 복호화 실패 (키 변경 등)

# --- Gemini API Key helpers ---
def _get_user_key_with_auto_migrate(email, field):
    """[v4.5.10] 사용자 API 키 조회 + 평문 잔존 시 자동 재암호화 (1회만 발생).
    API_KEY_ENCRYPT_SECRET 도입 이전에 평문으로 저장된 레거시 키를 자연스럽게 마이그레이션."""
    if not email:
        return ''
    prefs = load_user_prefs()
    raw = prefs.get(email, {}).get(field, '')
    decrypted = _decrypt_api_key(raw)
    if decrypted and raw and not raw.startswith('enc:') and _get_fernet():
        try:
            if email not in prefs:
                prefs[email] = {}
            prefs[email][field] = _encrypt_api_key(decrypted)
            save_user_prefs(prefs)
        except Exception:
            pass
    return decrypted

def get_user_gemini_key(email):
    """Return the user's personal Gemini API key from user_prefs, or empty string."""
    return _get_user_key_with_auto_migrate(email, 'gemini_api_key')

def get_user_elevenlabs_key(email):
    """Return the user's personal ElevenLabs API key from user_prefs, or empty string."""
    return _get_user_key_with_auto_migrate(email, 'elevenlabs_api_key')

def get_user_claude_key(email):
    """Return the user's personal Claude API key from user_prefs, or empty string."""
    return _get_user_key_with_auto_migrate(email, 'claude_api_key')

# --- Gemini API Key save/load per user ---
@app.route('/api/gemini_key', methods=['GET'])
def api_get_gemini_key():
    user_info = session.get('user_info')
    if not user_info:
        return jsonify({"success": False, "error": "로그인이 필요합니다."}), 401
    email = user_info.get('email', '')
    gemini_key = get_user_gemini_key(email)
    # [v4.5.10] 보안: 평문 키 응답 금지. 클라이언트는 마지막 4자리만 받음.
    # mypage.html 등 기존 클라이언트가 다시 마스킹해도 결과 동일 (이미 마스킹됨).
    if gemini_key:
        masked = '*' * max(4, len(gemini_key) - 4) + gemini_key[-4:]
    else:
        masked = ''
    return jsonify({"success": True, "gemini_api_key": masked, "has_key": bool(gemini_key)})

@app.route('/api/gemini_key', methods=['POST'])
def api_save_gemini_key():
    user_info = session.get('user_info')
    if not user_info:
        return jsonify({"success": False, "error": "로그인이 필요합니다."}), 401
    email = user_info.get('email', '')
    data = request.json or {}
    gemini_key = data.get("gemini_api_key", "").strip()
    
    prefs = load_user_prefs()
    if email not in prefs:
        prefs[email] = {}
    prefs[email]["gemini_api_key"] = _encrypt_api_key(gemini_key)
    save_user_prefs(prefs)
    return jsonify({"success": True})

@app.route('/api/sync-local-keys', methods=['POST'])
def api_sync_local_keys():
    """로컬 앱에서 ElevenLabs/Claude API 키를 서버에 동기화.
    인증: scheduler_secret (config.json에 저장된 공유 시크릿)"""
    data = request.get_json(silent=True) or {}
    token = data.get('token', '')
    scheduler_secret = os.environ.get('SCHEDULER_SECRET', '')
    if not scheduler_secret or token != scheduler_secret:
        return jsonify({'success': False, 'error': 'Unauthorized'}), 401

    email = data.get('email', '').strip()
    if not email:
        return jsonify({'success': False, 'error': 'email required'}), 400

    prefs = load_user_prefs()
    if email not in prefs:
        prefs[email] = {}

    changed = False
    for key_name in ('elevenlabs_api_key', 'claude_api_key'):
        val = data.get(key_name)
        if val is not None:
            prefs[email][key_name] = _encrypt_api_key(val.strip())
            changed = True

    if changed:
        save_user_prefs(prefs)
    return jsonify({'success': True})

@app.route('/api/validate_youtube_key', methods=['POST'])
def api_validate_youtube_key():
    """Test if a YouTube API key is valid by making a minimal API call."""
    data = request.json or {}
    key = data.get("api_key", "").strip()
    if not key:
        return jsonify({"valid": False, "error": "키를 입력해주세요."})
    if not key.startswith("AIza"):
        return jsonify({"valid": False, "error": "YouTube API Key는 AIza로 시작해야 합니다."})
    try:
        import urllib.request
        import json as _json
        url = f"https://www.googleapis.com/youtube/v3/videos?part=id&id=dQw4w9WgXcQ&key={key}"
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=5) as resp:
            body = _json.loads(resp.read())
            if "items" in body or "pageInfo" in body:
                return jsonify({"valid": True})
            return jsonify({"valid": False, "error": "API 응답이 예상과 다릅니다."})
    except Exception as e:
        err_str = str(e)
        if "403" in err_str:
            return jsonify({"valid": False, "error": "API가 활성화되지 않았거나 권한이 없습니다. (403)\nGoogle Cloud Console에서 YouTube Data API v3를 활성화했는지 확인해주세요."})
        if "400" in err_str:
            return jsonify({"valid": False, "error": "잘못된 API Key 형식입니다. (400)"})
        return jsonify({"valid": False, "error": f"키 검증 실패: {err_str[:80]}"})

@app.route('/api/validate_gemini_key', methods=['POST'])
def api_validate_gemini_key():
    """Test if a Gemini API key is valid by making a minimal generate_content call."""
    data = request.json or {}
    key = data.get("gemini_api_key", "").strip()
    if not key:
        return jsonify({"valid": False, "error": "키를 입력해주세요."})
    if not key.startswith("AIza"):
        return jsonify({"valid": False, "error": "Gemini API Key는 AIza로 시작해야 합니다."})
    try:
        from google import genai as _genai
        client = _genai.Client(api_key=key)
        resp = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[{"role": "user", "parts": [{"text": "hi"}]}]
        )
        if resp and resp.text:
            return jsonify({"valid": True})
        return jsonify({"valid": False, "error": "응답이 없습니다. 키를 확인해주세요."})
    except Exception as e:
        err_str = str(e)
        if "API_KEY_INVALID" in err_str or "INVALID_ARGUMENT" in err_str or "400" in err_str:
            return jsonify({"valid": False, "error": "유효하지 않은 API Key입니다."})
        if "PERMISSION_DENIED" in err_str or "403" in err_str:
            return jsonify({"valid": False, "error": "권한이 없습니다. Gemini API가 프로젝트에서 활성화되어 있는지 확인해주세요."})
        if "RESOURCE_EXHAUSTED" in err_str or "429" in err_str:
            # 429는 키가 유효하지만 쿼터 소진 → 사실상 유효한 키
            return jsonify({"valid": True, "warning": "키는 유효하지만 오늘 할당량이 소진되었습니다."})
        return jsonify({"valid": False, "error": f"키 검증 실패: {err_str[:80]}"})


@app.route('/api/regenerate_scene_image', methods=['POST'])
def api_regenerate_scene_image():
    """Regenerate a single scene's image via Gemini API.
    
    Auto-detects ratio from existing scene images in the task folder.
    Uses ref_scene_index to read a reference image directly from disk for character consistency.
    Falls back to explicit style/ratio/character_ref if provided.
    """
    user_info = session.get('user_info')
    if not user_info:
        return jsonify({"success": False, "error": "로그인이 필요합니다."}), 401

    try:
        data = request.get_json()
        task_id = data.get('task_id', '')
        scene_index = data.get('scene_index', 0)
        prompt = data.get('prompt', '')
        style = data.get('style', None)  # May be None from workspace
        ratio = data.get('ratio', None)  # May be None from workspace
        character_ref = data.get('character_ref', None)
        ref_scene_index = data.get('ref_scene_index', -1)  # Auto-ref from another scene

        if not task_id or not prompt:
            return jsonify({"success": False, "error": "task_id와 prompt가 필요합니다."}), 400

        task_dir = os.path.join(_APP_DIR, "static", "outputs", task_id)
        os.makedirs(task_dir, exist_ok=True)

        api_key, key_err = get_gemini_key_for_creator()
        if not api_key:
            return jsonify({"success": False, "error": key_err}), 400

        from google import genai
        from google.genai import types
        from PIL import Image
        import io as _io
        import base64
        import glob

        client = genai.Client(api_key=api_key)

        # ── Auto-detect ratio and style from metadata.json first ──
        metadata_path = os.path.join(task_dir, "metadata.json")
        if os.path.exists(metadata_path):
            try:
                import json
                with open(metadata_path, 'r', encoding='utf-8') as f:
                    meta = json.load(f)
                if not ratio and meta.get('ratio'):
                    ratio = meta['ratio']
                    print(f"[Regenerate] Auto-detected ratio={ratio} from metadata.json")
                if not style and meta.get('style'):
                    style = meta['style']
                    print(f"[Regenerate] Auto-detected style={style} from metadata.json")
            except Exception:
                pass

        # ── Fallback: detect ratio from existing scene images (skip the one being regenerated) ──
        if not ratio:
            existing_images = sorted(glob.glob(os.path.join(task_dir, "scene_*.png")))
            ratio_votes = {'16:9': 0, '9:16': 0, '1:1': 0}
            for img_path in existing_images:
                # Skip the scene being regenerated to avoid cascading wrong ratios
                if os.path.basename(img_path) == f"scene_{scene_index}.png":
                    continue
                try:
                    with Image.open(img_path) as existing_img:
                        w, h = existing_img.size
                        if w > h:
                            ratio_votes['16:9'] += 1
                        elif h > w:
                            ratio_votes['9:16'] += 1
                        else:
                            ratio_votes['1:1'] += 1
                except Exception:
                    continue
            # Use majority vote
            if any(v > 0 for v in ratio_votes.values()):
                ratio = max(ratio_votes, key=ratio_votes.get)
                print(f"[Regenerate] Fallback ratio={ratio} from image majority vote: {ratio_votes}")
            else:
                ratio = '9:16'

        # ── Fallback: default style ──
        if not style:
            style = 'lowpoly'

        # Determine resolution
        if ratio == '16:9':
            target_w, target_h = 1920, 1080
            ratio_desc = "wide landscape 16:9 aspect ratio (1920x1080)"
        elif ratio == '1:1':
            target_w, target_h = 1080, 1080
            ratio_desc = "square 1:1 aspect ratio (1080x1080)"
        else:
            target_w, target_h = 1080, 1920
            ratio_desc = "vertical portrait 9:16 aspect ratio (1080x1920)"

        from video_maker import STYLE_PROMPTS
        style_suffix = STYLE_PROMPTS.get(style, style)
        full_prompt = prompt + f" Generate this image in {ratio_desc}. Art style: {style_suffix}. IMPORTANT: Do not include any text, letters, numbers, or writing of any language in the image. The image must be purely visual with no text overlays."

        contents = [full_prompt]

        # ── Attach reference image for character consistency ──
        ref_attached = False

        _ref_anti_echo = (
            "The above image is ONLY a character reference for appearance consistency. "
            "DO NOT copy, reproduce, or return this reference image. "
            "DO NOT use the same composition, background, or pose from the reference. "
            "Generate a COMPLETELY NEW and DIFFERENT image based on the scene description below. "
            "Use the reference ONLY to match the character's face, hair, body type, and clothing style."
        )

        # Priority 1: explicit character_ref from frontend (base64 data URL)
        if character_ref:
            try:
                if "," in character_ref:
                    b64_data = character_ref.split(",")[1]
                else:
                    b64_data = character_ref
                img_bytes = base64.b64decode(b64_data)
                ref_image = Image.open(_io.BytesIO(img_bytes))
                contents = [ref_image, _ref_anti_echo, full_prompt]
                ref_attached = True
                print(f"[Regenerate] Attached explicit character reference (base64)")
            except Exception as e:
                print(f"[Regenerate] WARNING: Failed to attach explicit reference: {e}")

        # Priority 2: auto-reference from another scene image in the task folder
        if not ref_attached and ref_scene_index >= 0:
            ref_path = os.path.join(task_dir, f"scene_{ref_scene_index}.png")
            if os.path.exists(ref_path):
                try:
                    ref_image = Image.open(ref_path)
                    contents = [ref_image, _ref_anti_echo, full_prompt]
                    ref_attached = True
                    print(f"[Regenerate] Attached auto-reference from scene_{ref_scene_index}.png")
                except Exception as e:
                    print(f"[Regenerate] WARNING: Failed to attach auto-reference: {e}")

        # Priority 3: if no ref_scene_index provided, try to find any other scene image
        if not ref_attached:
            existing_images = sorted(glob.glob(os.path.join(task_dir, "scene_*.png")))
            for img_path in existing_images:
                if os.path.basename(img_path) == f"scene_{scene_index}.png":
                    continue  # Skip the scene being regenerated
                try:
                    ref_image = Image.open(img_path)
                    contents = [ref_image, _ref_anti_echo, full_prompt]
                    ref_attached = True
                    print(f"[Regenerate] Attached fallback auto-reference from {os.path.basename(img_path)}")
                    break
                except Exception as e:
                    continue

        image_filepath = os.path.join(task_dir, f"scene_{scene_index}.png")

        max_retries = 2
        last_error = None
        for attempt in range(max_retries + 1):
            try:
                if attempt > 0:
                    import time as _time
                    _time.sleep(15 * (2 ** attempt))

                response = client.models.generate_content(
                    model="gemini-2.5-flash-image",
                    contents=contents,
                    config=types.GenerateContentConfig(
                        response_modalities=["IMAGE"]
                    )
                )

                for part in response.parts:
                    if part.inline_data:
                        image_data = part.inline_data.data
                        image = Image.open(_io.BytesIO(image_data))
                        # Resize/crop
                        from video_maker import VideoMaker
                        image = VideoMaker._resize_and_crop(None, image, target_w, target_h)
                        image.save(image_filepath)
                        file_url = f"/static/outputs/{task_id}/scene_{scene_index}.png?t={int(import_time())}"
                        return jsonify({"success": True, "url": file_url})

                raise Exception("응답에 이미지 데이터가 없습니다.")

            except Exception as e:
                last_error = str(e)
                error_lower = last_error.lower()
                is_retryable = any(kw in error_lower for kw in ['503', '429', 'unavailable', 'capacity', 'quota'])
                if is_retryable and attempt < max_retries:
                    continue
                break

        return jsonify({"success": False, "error": f"이미지 생성 실패: {last_error}"}), 500

    except Exception as e:
        _log_error_to_file(f"[/api/regenerate_scene_image] Error: {e}", traceback.format_exc())
        return jsonify({"success": False, "error": f"오류: {str(e)}"}), 500


def import_time():
    import time as _t
    return _t.time()


@app.route('/api/regenerate_scene_video', methods=['POST'])
def api_regenerate_scene_video():
    """Enqueue a single scene for video generation via Chrome Extension."""
    user_info = session.get('user_info')
    if not user_info:
        return jsonify({"success": False, "error": "로그인이 필요합니다."}), 401

    try:
        if not subscription.is_creator(user_info.get('email', '')):
            return jsonify({"success": False, "error": "크리에이터 요금제 전용 기능입니다."}), 400

        data = request.get_json()
        task_id = data.get('task_id', '')
        scene_index = data.get('scene_index', 0)
        prompt = data.get('prompt', '')

        if not task_id:
            return jsonify({"success": False, "error": "task_id가 필요합니다."}), 400

        task_dir = os.path.join(_APP_DIR, "static", "outputs", task_id)
        if not os.path.exists(task_dir):
            return jsonify({"success": False, "error": "Task 폴더를 찾을 수 없습니다."}), 404

        # Find the scene's image file (frontend uses 0-indexed, files are 1-indexed)
        scene_number = scene_index + 1
        image_path = os.path.join(task_dir, f"scene_{scene_number}.png")
        if not os.path.exists(image_path):
            # Fallback: try 0-indexed filename
            image_path = os.path.join(task_dir, f"scene_{scene_index}.png")
        if not os.path.exists(image_path):
            return jsonify({"success": False, "error": f"씬 {scene_index} 이미지를 찾을 수 없습니다."}), 404

        # Read image as base64 for extension queue
        import base64 as _b64
        with open(image_path, "rb") as f:
            img_b64 = _b64.b64encode(f.read()).decode('utf-8')
        ext = os.path.splitext(image_path)[1].lower()
        mime = 'image/png' if ext == '.png' else 'image/jpeg'
        image_data_url = f"data:{mime};base64,{img_b64}"

        motion_prompt = (prompt or "Gentle scene animation") + " Gentle cinematic camera movement, slow and smooth animation."

        # Add to Chrome extension queue (and reset stop flag for new work)
        global grok_ext_stop_flag
        grok_ext_stop_flag = False
        queue_item = {
            'task_id': task_id,
            'scene_number': scene_number,
            'image_url': image_data_url,
            'prompt': motion_prompt,
            'duration': 5,
            'status': 'pending'
        }
        grok_ext_queue_store.append(queue_item)
        print(f"[Regenerate Video] Scene {scene_number} enqueued for Chrome extension (task: {task_id})")

        return jsonify({
            "success": True,
            "message": "크롬 확장프로그램 큐에 추가되었습니다. grok.com에서 자동 변환됩니다.",
            "queued": True
        })

    except Exception as e:
        _log_error_to_file(f"[/api/regenerate_scene_video] Error: {e}", traceback.format_exc())
        return jsonify({"success": False, "error": f"오류: {str(e)}"}), 500


@app.route('/api/download_assets_zip', methods=['GET'])
def api_download_assets_zip():
    """Download all scene assets (images, TTS, prompts, narrations) as a ZIP file."""
    user_info = session.get('user_info')
    if not user_info:
        return jsonify({"success": False, "error": "로그인이 필요합니다."}), 401

    task_id = request.args.get('task_id', '')
    if not task_id:
        return jsonify({"success": False, "error": "task_id가 필요합니다."}), 400

    task_dir = os.path.join(_APP_DIR, "static", "outputs", task_id)
    if not os.path.exists(task_dir):
        return jsonify({"success": False, "error": "Task 폴더를 찾을 수 없습니다."}), 404

    import zipfile
    import io as _io
    from flask import send_file

    zip_buffer = _io.BytesIO()
    with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zf:
        files_added = 0
        for filename in sorted(os.listdir(task_dir)):
            filepath = os.path.join(task_dir, filename)
            if not os.path.isfile(filepath):
                continue

            # Include: images, audio, text/prompt files, videos
            ext = os.path.splitext(filename)[1].lower()
            if ext in ['.png', '.jpg', '.jpeg', '.mp3', '.wav', '.txt', '.json', '.mp4']:
                # Organize into subfolders by type
                if ext in ['.png', '.jpg', '.jpeg']:
                    arcname = f"images/{filename}"
                elif ext in ['.mp3', '.wav']:
                    arcname = f"audio/{filename}"
                elif ext in ['.mp4']:
                    arcname = f"videos/{filename}"
                elif ext in ['.txt', '.json']:
                    arcname = f"scripts/{filename}"
                else:
                    arcname = filename

                zf.write(filepath, arcname)
                files_added += 1

        # Also include a summary of scene data if status.json exists
        status_path = os.path.join(task_dir, "status.json")
        if os.path.exists(status_path):
            try:
                import json as _json
                with open(status_path, 'r', encoding='utf-8') as f:
                    status_data = _json.load(f)
                scenes = status_data.get('scene_assets', [])
                if scenes:
                    summary_lines = []
                    for s in scenes:
                        sn = s.get('scene_number', '?')
                        narration = s.get('narration', '')
                        prompt = s.get('image_prompt', '')
                        summary_lines.append(f"=== Scene {sn} ===")
                        summary_lines.append(f"대본(Narration): {narration}")
                        summary_lines.append(f"이미지 프롬프트(Image Prompt): {prompt}")
                        summary_lines.append("")
                    zf.writestr("scripts/scene_summary.txt", "\n".join(summary_lines))
            except Exception:
                pass

    if files_added == 0:
        return jsonify({"success": False, "error": "다운로드할 에셋이 없습니다."}), 404

    zip_buffer.seek(0)
    zip_filename = f"ai_assets_{task_id[:8]}.zip"
    return send_file(
        zip_buffer,
        mimetype='application/zip',
        as_attachment=True,
        download_name=zip_filename
    )


@app.route('/api/download_text', methods=['POST'])
def api_download_text():
    """Download text content as a file (Support for PyWebview native Save-As dialog)."""
    text = request.form.get('text', '')
    filename = request.form.get('filename', 'download.txt')
    import io
    from flask import send_file
    mem = io.BytesIO()
    # Add UTF-8 BOM so Excel/Notepad on Windows reads it naturally
    mem.write(b'\xef\xbb\xbf')
    mem.write(text.encode('utf-8', errors='replace'))
    mem.seek(0)
    return send_file(
        mem,
        mimetype='text/plain',
        as_attachment=True,
        download_name=filename
    )


@app.route('/api/save_narrations', methods=['POST'])
def api_save_narrations():
    """Save narration texts as scene_N.txt files in the task folder."""
    data = request.get_json()
    task_id = data.get('task_id', '')
    scenes = data.get('scenes', [])
    if not task_id or not scenes:
        return jsonify({"success": False, "error": "task_id와 scenes 필요"}), 400
    task_dir = os.path.join(_APP_DIR, "static", "outputs", task_id)
    os.makedirs(task_dir, exist_ok=True)
    saved = 0
    for s in scenes:
        idx = s.get('index', 0)
        narration = s.get('narration', '').strip()
        if narration:
            txt_path = os.path.join(task_dir, f"scene_{idx + 1}.txt")
            with open(txt_path, 'w', encoding='utf-8') as f:
                f.write(narration)
            saved += 1
    return jsonify({"success": True, "saved": saved})


def _probe_audio_duration(audio_rel_path, task_dir=None):
    """Probe actual audio duration from file using ffmpeg. Returns 3.0 on error."""
    import subprocess, re, shutil
    try:
        audio_file = os.path.join(_APP_DIR, audio_rel_path.lstrip('/'))
        if not os.path.exists(audio_file):
            return 3.0
        # Find ffmpeg binary (same logic as video_maker.py)
        ffmpeg_path = None
        try:
            import imageio_ffmpeg
            ffmpeg_path = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            pass
        if not ffmpeg_path:
            for name in ["ffmpeg.exe", "ffmpeg"]:
                local = os.path.join(_APP_DIR, name)
                if os.path.isfile(local):
                    ffmpeg_path = local
                    break
        if not ffmpeg_path:
            ffmpeg_path = shutil.which("ffmpeg") or "ffmpeg"
        # Use ffmpeg -i to get duration from stderr
        result = subprocess.run(
            [ffmpeg_path, "-i", audio_file, "-hide_banner"],
            capture_output=True, timeout=10
        )
        stderr = result.stderr.decode('utf-8', errors='replace')
        m = re.search(r'Duration:\s*(\d+):(\d+):(\d+)\.(\d+)', stderr)
        if m:
            h, mi, s, cs = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
            return h * 3600 + mi * 60 + s + cs / 100.0
    except Exception:
        pass
    return 3.0


@app.route('/api/load_task_assets/<task_id>', methods=['GET'])
def api_load_task_assets(task_id):
    """Load previously generated scene assets from a task folder."""
    import re
    task_dir = os.path.join(_APP_DIR, "static", "outputs", task_id)
    if not os.path.isdir(task_dir):
        return jsonify({"success": False, "error": "작업 폴더가 존재하지 않습니다."}), 404

    # Try loading from metadata.json first (has narration + image_prompt)
    metadata_path = os.path.join(task_dir, "metadata.json")
    if os.path.exists(metadata_path):
        try:
            with open(metadata_path, 'r', encoding='utf-8') as mf:
                metadata = json.loads(mf.read())
            scenes = metadata.get('scenes', [])
            if scenes:
                import re as _re_load
                task_files = os.listdir(task_dir) if os.path.isdir(task_dir) else []
                # Probe audio durations and scan for missing video files
                for si, s in enumerate(scenes):
                    s['image'] = s.get('image_url', '')
                    s['audio'] = s.get('audio_url', '')
                    s['video'] = s.get('video_url', '')
                    
                    # If video_url is empty, scan for video files on disk
                    if not s.get('video_url'):
                        scene_num = si + 1
                        for fname in task_files:
                            m = _re_load.match(rf'scene_{scene_num}(?:_(?:video|grok|kling|clip))?\.(mp4|webm)', fname)
                            if m:
                                vid_url = f"/static/outputs/{task_id}/{fname}"
                                s['video_url'] = vid_url
                                s['video'] = vid_url
                                break
                    
                    # Always probe actual audio duration from file
                    audio_rel = s.get('audio_url', '') or s.get('audio', '')
                    if audio_rel:
                        probed = _probe_audio_duration(audio_rel)
                        if probed != 3.0 or not s.get('duration'):
                            s['duration'] = probed
                return jsonify({"success": True, "task_id": task_id, "scenes": scenes, "count": len(scenes)})
        except Exception as e:
            print(f"[load_task] metadata.json parse error: {e}")

    # Fallback: scan for scene files
    files = os.listdir(task_dir)
    scene_map = {}
    for f in files:
        m = re.match(r'scene_(\d+)\.(png|jpg|jpeg|webp)', f)
        if m:
            num = int(m.group(1))
            scene_map.setdefault(num, {})['image'] = f"/static/outputs/{task_id}/{f}"
        m = re.match(r'scene_(\d+)\.(wav|mp3|ogg|m4a)', f)
        if m:
            num = int(m.group(1))
            scene_map.setdefault(num, {})['audio'] = f"/static/outputs/{task_id}/{f}"
        m = re.match(r'scene_(\d+)(?:_(?:video|grok|kling|clip))?\.(mp4|webm)', f)
        if m:
            num = int(m.group(1))
            scene_map.setdefault(num, {})['video'] = f"/static/outputs/{task_id}/{f}"
        m = re.match(r'scene_(\d+)\.txt', f)
        if m:
            num = int(m.group(1))
            txt_path = os.path.join(task_dir, f)
            try:
                with open(txt_path, 'r', encoding='utf-8') as tf:
                    scene_map.setdefault(num, {})['narration'] = tf.read().strip()
            except:
                pass
        # Also read timing.json to reconstruct narration from word timestamps
        m = re.match(r'scene_(\d+)_timing\.json', f)
        if m:
            num = int(m.group(1))
            if 'narration' not in scene_map.get(num, {}):  # Don't override .txt narration
                timing_path = os.path.join(task_dir, f)
                try:
                    with open(timing_path, 'r', encoding='utf-8') as tf:
                        words = json.loads(tf.read())
                    if isinstance(words, list) and words:
                        narration_text = ' '.join(w.get('text', '') for w in words if w.get('text'))
                        scene_map.setdefault(num, {})['narration'] = narration_text.strip()
                except:
                    pass

    if not scene_map:
        return jsonify({"success": False, "error": "씬 파일이 없습니다."}), 404

    # Build gallery-compatible and editor-compatible data
    scenes = []
    for num in sorted(scene_map.keys()):
        data = scene_map[num]
        scenes.append({
            'scene_number': num,
            'index': len(scenes),
            'image': data.get('image', ''),
            'audio': data.get('audio', ''),
            'video': data.get('video', ''),
            'image_url': data.get('image', ''),
            'audio_url': data.get('audio', ''),
            'video_url': data.get('video', ''),
            'narration': data.get('narration', ''),
            'image_prompt': '',
            'duration': _probe_audio_duration(data.get('audio', ''), task_dir) if data.get('audio') else 3.0,
        })

    return jsonify({"success": True, "task_id": task_id, "scenes": scenes, "count": len(scenes)})


@app.route('/api/list_task_folders', methods=['GET'])
def api_list_task_folders():
    """List available task output folders (only the most recent one)."""
    outputs_dir = os.path.join(_APP_DIR, "static", "outputs")
    if not os.path.isdir(outputs_dir):
        return jsonify({"success": True, "folders": []})

    folders = []
    for name in sorted(os.listdir(outputs_dir), key=lambda x: os.path.getmtime(os.path.join(outputs_dir, x)), reverse=True):
        folder_path = os.path.join(outputs_dir, name)
        if os.path.isdir(folder_path) and not name.startswith('thumb_'):
            files = os.listdir(folder_path)
            img_count = sum(1 for f in files if f.startswith('scene_') and f.endswith(('.png', '.jpg')))
            if img_count > 0:
                folders.append({
                    'task_id': name,
                    'scene_count': img_count,
                    'has_video': any(f.endswith('.mp4') for f in files),
                })
    # Only return the most recent task
    return jsonify({"success": True, "folders": folders[:1]})


def cleanup_old_task_folders():
    """Delete all task output folders except the most recent one."""
    import shutil
    outputs_dir = os.path.join(_APP_DIR, "static", "outputs")
    if not os.path.isdir(outputs_dir):
        return
    
    # Get all task folders (exclude thumb_ folders)
    task_folders = []
    for name in os.listdir(outputs_dir):
        folder_path = os.path.join(outputs_dir, name)
        if os.path.isdir(folder_path) and not name.startswith('thumb_'):
            task_folders.append((name, os.path.getmtime(folder_path)))
    
    if len(task_folders) <= 1:
        return
    
    # Sort by modification time, newest first
    task_folders.sort(key=lambda x: x[1], reverse=True)
    
    # Delete all except the newest
    for name, _ in task_folders[1:]:
        folder_path = os.path.join(outputs_dir, name)
        try:
            shutil.rmtree(folder_path)
            print(f"[Cleanup] Deleted old task folder: {name}")
        except Exception as e:
            print(f"[Cleanup] Failed to delete {name}: {e}")


def _gemini_generate_with_retry(client, model, contents, config=None, max_retries=3):
    """Gemini API 호출 + 503/429 자동 재시도 (지수 백오프).
    모든 retry 실패 시 → 4단계 fallback 체인 (이미지 생성 모델 제외):
    2.5 Flash → 3 Flash → 2.5 Pro → 3.1 Pro Preview"""
    import time as _rt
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
                if 'Budget 0 is invalid' in err_str or 'budget' in err_str.lower() and 'invalid' in err_str.lower():
                    if _cfg and hasattr(_cfg, 'thinking_config') and _cfg.thinking_config is not None:
                        print(f"[Gemini] {_model} thinking_budget=0 미지원 → thinking_config 제거 후 재시도")
                        try:
                            _cfg = type(_cfg)(**{k: v for k, v in _cfg.__dict__.items() if k != 'thinking_config' and v is not None})
                        except Exception:
                            _cfg = None
                        continue
                if _is_retriable(err_str) and attempt < max_retries - 1:
                    wait = (attempt + 1) * 10
                    print(f"[Gemini Retry] {_model} {attempt+1}/{max_retries} - waiting {wait}s: {err_str[:100]}")
                    _rt.sleep(wait)
                else:
                    break
        return _last_err

    result = _try_model(model)
    if not isinstance(result, Exception):
        return result
    if 'image' in model:
        raise result
    last_err = result
    try:
        start_idx = _FALLBACK_CHAIN.index(model) + 1
    except ValueError:
        start_idx = 0
    for fb_model in _FALLBACK_CHAIN[start_idx:]:
        if fb_model == model:
            continue
        print(f"[Gemini Fallback] {model} 실패 → {fb_model} 시도")
        result = _try_model(fb_model)
        if not isinstance(result, Exception):
            return result
        last_err = result
        err_str = str(last_err)
        if not _is_retriable(err_str):
            break
        print(f"[Gemini Fallback 실패] {fb_model}도 안 됨: {err_str[:100]}")
    raise last_err


@app.route('/api/extract_script', methods=['POST'])
def api_extract_script():
    """Extracts YouTube subtitles from 1-3 URLs and rewrites them into an original narration script using Gemini."""
    try:
        data = request.json
        # Support both single url and multiple urls
        urls = data.get('urls', [])
        if not urls:
            single_url = data.get('url', '')
            if single_url:
                urls = [single_url]
        urls = [u.strip() for u in urls if u.strip()]
        
        video_ratio = data.get('ratio', '9:16')
        video_length = data.get('length', '30')
        voice_lang = data.get('voice_lang', 'ko')  # ko / en / ja / zh
        
        if not urls:
            return jsonify({"success": False, "error": "URL을 1개 이상 입력해주세요."}), 400
        if len(urls) > 3:
            return jsonify({"success": False, "error": "URL은 최대 3개까지 입력 가능합니다."}), 400
        
        import re
        video_ids = []
        for video_url in urls:
            video_id = None
            # [v4.5.x] /shorts/ URL도 지원 (기존: v=, /v/, youtu.be/, /embed/만 매칭)
            patterns = [r'(?:v=|\/v\/|youtu\.be\/|\/embed\/|\/shorts\/)([a-zA-Z0-9_-]{11})']
            for pattern in patterns:
                match = re.search(pattern, video_url)
                if match:
                    video_id = match.group(1)
                    break
            if not video_id:
                return jsonify({"success": False, "error": f"올바른 YouTube URL이 아닙니다: {video_url[:50]}"}), 400
            video_ids.append(video_id)
        
        from youtube_transcript_api import YouTubeTranscriptApi
        all_subtitles = []
        for i, vid_id in enumerate(video_ids):
            try:
                ytt_api = YouTubeTranscriptApi()
                transcript_list = ytt_api.fetch(vid_id, languages=['ko', 'en'])
                subtitle_text = ' '.join([item.text for item in transcript_list])
                if subtitle_text.strip():
                    all_subtitles.append({"index": i + 1, "text": subtitle_text})
            except Exception as sub_err:
                if len(urls) == 1:
                    return jsonify({"success": False, "error": f"자막을 추출할 수 없습니다. ({str(sub_err)[:80]})"}), 400
                all_subtitles.append({"index": i + 1, "text": f"(자막 추출 실패: {str(sub_err)[:50]})"})

        
        valid_subs = [s for s in all_subtitles if not s["text"].startswith("(자막")]
        if not valid_subs:
            return jsonify({"success": False, "error": "어떤 영상에서도 자막을 추출할 수 없습니다."}), 400
        
        from google import genai
        api_key, key_err = get_gemini_key_for_creator()
        if not api_key:
            return jsonify({"success": False, "error": key_err}), 400
        
        format_desc = "숏폼(세로형, 60초 이내)" if video_ratio == '9:16' else "롱폼(가로형)"
        
        if len(valid_subs) == 1:
            subtitle_section = f"[원본 자막]\n{valid_subs[0]['text'][:5000]}"
        else:
            max_chars_per = 4000 // len(valid_subs)
            parts = [f"[원본 영상 {s['index']} 자막]\n{s['text'][:max_chars_per]}" for s in valid_subs]
            subtitle_section = "\n\n".join(parts)
        
        multi_source_guide = ""
        if len(valid_subs) > 1:
            multi_source_guide = f"""
[★ 다중 소스 활용 — {len(valid_subs)}개 영상 복합 재창작]
- {len(valid_subs)}개 영상의 핵심 내용을 자연스럽게 융합하여 하나의 새로운 대본을 만드세요
- 각 영상에서 가장 흥미로운 포인트를 골라 엮으세요
- 출처를 명시하지 말고 처음부터 하나의 이야기인 것처럼 자연스럽게 연결하세요
- 서로 다른 관점을 대비시키면 더 풍성한 대본이 됩니다
"""
        
        total_seconds = int(float(video_length))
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
        target_chars = int(total_seconds * cps)
        dur_min, dur_sec = divmod(total_seconds, 60)
        time_label = f'{dur_min}분 {dur_sec}초' if dur_sec else f'{dur_min}분'
        duration_guide = f'정확히 {time_label} ({lang_name} {target_chars:,}자)'

        source_chars = sum(len(s["text"]) for s in valid_subs)
        expansion_ratio = target_chars / max(source_chars, 1)
        expansion_guide = ""
        if expansion_ratio > 3:
            expansion_guide = f"""
[★★★ 확장 필수 지시 ★★★]
원본 자막은 약 {source_chars}자로 짧습니다. 목표 {target_chars}자를 채우려면 약 {expansion_ratio:.0f}배 확장이 필요합니다.
- 원본 주제를 핵심으로 삼되, 관련 배경지식·역사·데이터·사례·전문가 견해·미래 전망 등을 풍부하게 추가 작성하세요
- 원본 자막의 분량에 절대 맞추지 마세요 — 목표 글자수가 최우선입니다
- 각 핵심 포인트마다 충분한 설명, 비유, 예시를 들어 깊이 있게 서술하세요
"""

        prompt = f"""당신은 YouTube {format_desc} 영상의 나레이션 대본 작가입니다.
아래 YouTube 자막을 주제 참고용으로만 활용하여, 원본의 흔적이 전혀 없는 완전히 새로운 대본을 작성해주세요.
원본 영상의 채널명·진행자명·진행 방식·고유 표현은 완전히 삭제하고, 새로운 시각과 화법으로 재창작하세요.
자막이 짧더라도 주제를 깊이 파고들어 목표 분량을 반드시 채워야 합니다.
{lang_instr}

[★★★ 분량 — 절대 준수 ★★★]
{duration_guide}
- TTS 속도: 초당 {cps}글자 ({lang_name} 기준)
- ⚠️ 목표 범위: {int(target_chars * 0.9):,}자 ~ {int(target_chars * 1.1):,}자 (±10% 이내로 맞출 것)
- 원본 자막 분량과 관계없이 목표 글자수를 채워야 합니다
{expansion_guide}
[출력 규칙 — 반드시 준수]
1. 나레이션 대본 텍스트만 출력하세요. 그 외 모든 것은 절대 금지입니다.
2. 씬 구분 없이 하나의 연속된 나레이션으로 작성하세요.
3. ❌ 절대 금지: 구분선(---), "Character count:", "글자 수:", "I have made sure to" 등 메타 정보
4. ❌ 인물명 금지: 원본 영상의 채널명·유튜버 이름(예: "사냥꾼님", "경제사냥꾼" 등)을 대본에 절대 삽입 금지
5. ❌ 인터뷰 형식 금지: "~님, 그럼..." 처럼 특정 인물에게 말을 거는 형식 절대 금지
6. ❌ 자기소개 금지: 채널명·유튜버명을 임의로 만들어 자기소개하는 형식 금지
7. ❌ 영어 메타 출력 금지: 영어로 된 자기 작업 확인·설명 텍스트 절대 출력 금지

[★ 어문저작권 방어 — 반드시 준수]
1. 원본의 문장을 절대 그대로 사용하지 마세요 — 모든 문장을 새로 작성
2. 원본만의 독특한 비유, 은유, 조어(신조어), 고유 표현은 반드시 완전히 다른 표현으로 대체
3. 사건의 전개 순서를 재배열하세요 — 원본과 동일한 흐름 금지
4. 동일 정보를 전달하되, 완전히 다른 화법·어조·문체 사용
5. 원본에 없는 자신만의 해석, 분석, 추가 정보를 전체의 30% 이상 포함

[★ YouTube 정책 준수 — 반드시 준수]
1. 고유한 관점·해석·분석을 반드시 포함 (단순 정보 재탕 금지)
2. "왜 이게 중요한지", "시청자에게 어떤 의미인지" 독창적 가치 추가
3. 창작자만의 시각으로 재해석 — 원본의 단순 번역/요약이 되지 않게
4. 템플릿처럼 반복되는 패턴 표현 피하기

{multi_source_guide}
{subtitle_section}"""

        from google.genai import types as genai_types
        client = genai.Client(api_key=api_key)
        response = _gemini_generate_with_retry(
            client,
            "gemini-2.5-flash",
            prompt,
            config=genai_types.GenerateContentConfig(
                max_output_tokens=65536,
                thinking_config=genai_types.ThinkingConfig(thinking_budget=0)
            )
        )

        generated_script = response.text.strip() if response.text else ""
        if not generated_script:
            return jsonify({"success": False, "error": "대본 생성에 실패했습니다. 다시 시도해주세요."}), 500
        
        total_original = sum(len(s["text"]) for s in all_subtitles)
        user_info = session.get('user_info', {})
        if user_info.get('email'):
            _increment_gemini_use(user_info['email'])
            _log_usage(
                user_info['email'], 'extract_script',
                input_length=total_original,
                output_length=len(generated_script),
                source_count=len(valid_subs),
            )
        return jsonify({
            "success": True,
            "script": generated_script,
            "original_length": total_original,
            "generated_length": len(generated_script),
            "source_count": len(valid_subs)
        })
        
    except Exception as e:
        _log_error_to_file(f"[/api/extract_script] Error: {e}", traceback.format_exc())
        return jsonify({"success": False, "error": f"대본 추출 중 오류: {str(e)[:100]}"}), 500

@app.route('/api/rewrite_script', methods=['POST'])
def api_rewrite_script():
    """Rewrites user-provided text into an original script with copyright protection."""
    try:
        data = request.json
        original_text = data.get('text', '').strip()
        video_ratio = data.get('ratio', '9:16')
        
        if not original_text:
            return jsonify({"success": False, "error": "재창작할 텍스트를 입력해주세요."}), 400
        
        from google import genai
        api_key, key_err = get_gemini_key_for_creator()
        if not api_key:
            return jsonify({"success": False, "error": key_err}), 400
        
        format_desc = "숏폼(세로형, 60초 이내)" if video_ratio == '9:16' else "롱폼(가로형)"
        
        # Calculate duration from text length
        text_len = len(original_text)
        est_seconds = max(30, int(text_len / 5.5))
        
        prompt = f"""당신은 100만 구독자 유튜버의 전속 대본 작가입니다.
다음 텍스트를 {format_desc} YouTube 영상 나레이션 대본으로 완전히 재창작해주세요.

[출력 규칙]
1. 대본만 출력하세요. 제목, 설명, 코멘트, 씬 번호 등은 절대 넣지 마세요.
2. 씬 구분 없이 하나의 연속된 나레이션으로 작성하세요.
3. 원본과 비슷한 분량(약 {est_seconds}초)으로 작성하세요.

[★ 어문저작권 방어 — 반드시 준수]
1. 원본의 문장을 절대 그대로 사용하지 마세요 — 모든 문장을 새로 작성
2. 원본만의 독특한 비유, 은유, 조어(신조어), 고유 표현은 완전히 다른 표현으로 대체
3. 사건의 전개 순서를 재배열 — 원본과 동일한 흐름 금지
4. 동일 정보를 전달하되, 완전히 다른 화법·어조·문체 사용
5. 원본에 없는 자신만의 해석, 분석, 추가 정보를 전체의 30% 이상 포함

[★ YouTube 정책 준수]
1. 고유한 관점·해석·분석을 반드시 포함
2. 독창적 가치 추가 — 단순 번역/요약/패러프레이징 금지
3. 창작자만의 시각으로 재해석
4. 매번 고유한 어투와 구성으로 작성

[원본 텍스트]
{original_text[:5000]}"""
        
        client = genai.Client(api_key=api_key)
        response = _gemini_generate_with_retry(
            client,
            "gemini-2.5-flash",
            prompt
        )

        generated_script = response.text.strip() if response.text else ""
        if not generated_script:
            return jsonify({"success": False, "error": "재창작에 실패했습니다. 다시 시도해주세요."}), 500
        
        user_info = session.get('user_info', {})
        if user_info.get('email'):
            _increment_gemini_use(user_info['email'])
            _log_usage(
                user_info['email'], 'rewrite_script',
                input_length=len(original_text),
                output_length=len(generated_script),
                ratio=video_ratio,
            )
        return jsonify({
            "success": True,
            "script": generated_script,
            "original_length": len(original_text),
            "generated_length": len(generated_script)
        })
        
    except Exception as e:
        _log_error_to_file(f"[/api/rewrite_script] Error: {e}", traceback.format_exc())
        return jsonify({"success": False, "error": f"재창작 중 오류: {str(e)[:100]}"}), 500

@app.route('/api/generate_thumbnail', methods=['POST'])
def api_generate_thumbnail():
    """Generates a YouTube thumbnail with AI background + text overlay."""
    try:
        data = request.json
        text = data.get('text', '').strip()
        template = data.get('template', 'A')
        keywords = data.get('keywords', [])
        topic = data.get('topic', '')
        style = data.get('style', 'cinematic')
        thumbnail_prompt_from_video = data.get('thumbnail_prompt', '')  # From video generation
        font_key = data.get('font', 'nanumgothic')
        text_bg_opacity = int(data.get('text_bg_opacity', 0))
        task_id_for_ref = data.get('task_id', '')  # Task ID for reference image consistency
        print(f"[Thumbnail] Received task_id_for_ref='{task_id_for_ref}'")
        
        if not text:
            return jsonify({"success": False, "error": "썸네일 텍스트를 입력해주세요."}), 400
        
        # Parse keywords from comma-separated string
        if isinstance(keywords, str):
            keywords = [k.strip() for k in keywords.split(',') if k.strip()]
        
        from PIL import Image
        import glob
        
        # Generate background
        thumb_task_id = str(uuid.uuid4())[:8]
        output_dir = os.path.join(_APP_DIR, "static", "outputs", f"thumb_{thumb_task_id}")
        os.makedirs(output_dir, exist_ok=True)
        bg_path = os.path.join(output_dir, "bg.png")
        
        bg_saved = False
        fail_reason = ""
        outputs_base = os.path.join(_APP_DIR, "static", "outputs")
        
        # ═══ Strategy 1: Use task_id from frontend to find scene images ═══
        if task_id_for_ref:
            ref_task_dir = os.path.join(outputs_base, task_id_for_ref)
            if os.path.exists(ref_task_dir):
                scene_images = sorted(glob.glob(os.path.join(ref_task_dir, "scene_*.png")),
                                      key=lambda x: int(''.join(filter(str.isdigit, os.path.basename(x).split('.')[0])) or '0'))
                if scene_images:
                    best_idx = len(scene_images) // 2
                    chosen_scene = scene_images[best_idx]
                    try:
                        scene_img = Image.open(chosen_scene).convert('RGB')
                        src_w, src_h = scene_img.size
                        target_ratio = 1280 / 720
                        src_ratio = src_w / src_h
                        if src_ratio > target_ratio:
                            new_h = 720; new_w = int(720 * src_ratio)
                        else:
                            new_w = 1280; new_h = int(1280 / src_ratio)
                        scene_img = scene_img.resize((new_w, new_h), Image.LANCZOS)
                        left = (new_w - 1280) // 2; top = (new_h - 720) // 2
                        scene_img = scene_img.crop((left, top, left + 1280, top + 720))
                        scene_img.save(bg_path)
                        bg_saved = True
                        print(f"[Thumbnail] ✅ Strategy 1 SUCCESS: Using {os.path.basename(chosen_scene)} from task {task_id_for_ref}")
                    except Exception as e:
                        fail_reason = f"씬 이미지 로드 실패: {e}"
                        print(f"[Thumbnail] ❌ Strategy 1 FAILED: {e}")
                else:
                    fail_reason = f"작업 폴더({task_id_for_ref})에 씬 이미지가 없습니다."
                    print(f"[Thumbnail] ❌ Strategy 1: No scene_*.png found in {ref_task_dir}")
            else:
                fail_reason = f"작업 폴더를 찾을 수 없습니다: {task_id_for_ref}"
                print(f"[Thumbnail] ❌ Strategy 1: Task dir not found: {task_id_for_ref}")
        else:
            fail_reason = "영상을 먼저 생성해주세요. (씬 이미지가 필요합니다)"
            print(f"[Thumbnail] ⚠️ Strategy 1 SKIPPED: No task_id received from frontend")
        
        # ═══ Strategy 2: Auto-find most recent task folder with scene images ═══
        if not bg_saved:
            print(f"[Thumbnail] Trying Strategy 2: Auto-find recent task folder...")
            try:
                task_folders = []
                for d in os.listdir(outputs_base):
                    full_path = os.path.join(outputs_base, d)
                    if os.path.isdir(full_path) and not d.startswith('thumb_'):
                        scene_pngs = glob.glob(os.path.join(full_path, "scene_*.png"))
                        if scene_pngs:
                            mtime = os.path.getmtime(full_path)
                            task_folders.append((mtime, full_path, scene_pngs))
                
                if task_folders:
                    task_folders.sort(key=lambda x: x[0], reverse=True)  # Most recent first
                    _, best_dir, best_pngs = task_folders[0]
                    best_pngs_sorted = sorted(best_pngs,
                                              key=lambda x: int(''.join(filter(str.isdigit, os.path.basename(x).split('.')[0])) or '0'))
                    best_idx = len(best_pngs_sorted) // 2
                    chosen_scene = best_pngs_sorted[best_idx]
                    try:
                        scene_img = Image.open(chosen_scene).convert('RGB')
                        src_w, src_h = scene_img.size
                        target_ratio = 1280 / 720
                        src_ratio = src_w / src_h
                        if src_ratio > target_ratio:
                            new_h = 720; new_w = int(720 * src_ratio)
                        else:
                            new_w = 1280; new_h = int(1280 / src_ratio)
                        scene_img = scene_img.resize((new_w, new_h), Image.LANCZOS)
                        left = (new_w - 1280) // 2; top = (new_h - 720) // 2
                        scene_img = scene_img.crop((left, top, left + 1280, top + 720))
                        scene_img.save(bg_path)
                        bg_saved = True
                        print(f"[Thumbnail] ✅ Strategy 2 SUCCESS: Using {os.path.basename(chosen_scene)} from {os.path.basename(best_dir)}")
                    except Exception as e:
                        fail_reason = f"씬 이미지 로드 실패: {e}"
                        print(f"[Thumbnail] ❌ Strategy 2 FAILED: {e}")
                else:
                    fail_reason = "사용 가능한 씬 이미지가 없습니다. 영상을 먼저 생성해주세요."
                    print(f"[Thumbnail] ❌ Strategy 2: No task folders with scene images found!")
            except Exception as e:
                fail_reason = f"씬 이미지 탐색 오류: {e}"
                print(f"[Thumbnail] ❌ Strategy 2 ERROR: {e}")
        
        # ═══ 배경 이미지를 찾지 못한 경우 에러 반환 ═══
        if not bg_saved:
            print(f"[Thumbnail] ❌ FAILED: No scene images available. Reason: {fail_reason}")
            return jsonify({
                "success": False,
                "error": f"배경 이미지를 찾을 수 없습니다. {fail_reason}"
            }), 400
        
        # Overlay text using thumbnail_maker
        thumb_path = os.path.join(output_dir, "thumbnail.png")
        thumbnail_maker.generate_thumbnail(
            bg_image_path=bg_path,
            text=text,
            template=template,
            keywords=keywords,
            output_path=thumb_path,
            font_key=font_key,
            text_bg_opacity=text_bg_opacity
        )
        
        return jsonify({
            "success": True,
            "thumbnail_url": f"/static/outputs/thumb_{thumb_task_id}/thumbnail.png",
            "bg_url": f"/static/outputs/thumb_{thumb_task_id}/bg.png"
        })
        
    except Exception as e:
        _log_error_to_file(f"[/api/generate_thumbnail] Error: {e}", traceback.format_exc())
        return jsonify({"success": False, "error": f"썸네일 생성 중 오류: {str(e)[:100]}"}), 500

@app.route('/api/thumbnail_preview', methods=['POST'])
def api_thumbnail_preview():
    """Fast thumbnail preview with text + background effect (no AI background)."""
    try:
        data = request.json
        text = data.get('text', '').strip() or '"예시 텍스트를 입력하세요\n여기에 강조 키워드"'
        template = data.get('template', 'A')
        keywords = data.get('keywords', [])
        font_key = data.get('font', 'nanumgothic')
        text_bg_opacity = int(data.get('text_bg_opacity', 0))
        
        if isinstance(keywords, str):
            keywords = [k.strip() for k in keywords.split(',') if k.strip()]
        
        from thumbnail_maker import generate_thumbnail_preview, TEMPLATES, _current_font_key, FONTS
        import thumbnail_maker
        from PIL import Image, ImageDraw
        import io, base64
        
        # Set font
        thumbnail_maker._current_font_key = font_key if font_key in FONTS else 'nanumgothic'
        
        # Create dark neutral background for preview
        THUMB_W, THUMB_H = 1280, 720
        bg = Image.new('RGB', (THUMB_W, THUMB_H), (40, 40, 45))
        draw_bg = ImageDraw.Draw(bg)
        for y_pos in range(THUMB_H):
            r = int(40 + (y_pos / THUMB_H) * 15)
            g = int(40 + (y_pos / THUMB_H) * 12)
            b = int(45 + (y_pos / THUMB_H) * 15)
            draw_bg.line([(0, y_pos), (THUMB_W, y_pos)], fill=(r, g, b))
        
        # Render with text_bg_opacity
        renderer = TEMPLATES.get(template.upper(), TEMPLATES['A'])['render']
        result = renderer(bg, text, keywords, text_bg_opacity=text_bg_opacity)
        
        # Return as base64 data URL
        buf = io.BytesIO()
        result.save(buf, format='PNG', quality=85)
        buf.seek(0)
        img_b64 = base64.b64encode(buf.read()).decode('utf-8')
        
        return jsonify({
            "success": True,
            "preview_data": f"data:image/png;base64,{img_b64}"
        })
    except Exception as e:
        _log_error_to_file(f"[/api/thumbnail_preview] Error: {e}", traceback.format_exc())
        return jsonify({"success": False, "error": str(e)[:100]}), 500

@app.route('/api/suggest_thumbnail_text', methods=['POST'])
def api_suggest_thumbnail_text():
    """Uses Gemini to analyze the script and generate click-worthy thumbnail text suggestions."""
    try:
        data = request.json
        script = data.get('script', '').strip()
        
        if not script:
            return jsonify({"success": False, "error": "대본을 먼저 입력해주세요."}), 400
        
        api_key, key_err = get_gemini_key_for_creator()
        if not api_key:
            return jsonify({"success": False, "error": key_err}), 400
        
        from google import genai
        from google.genai import types
        
        prompt = f"""당신은 유튜브 롱폼 영상의 썸네일 텍스트를 만드는 전문가입니다.

다음 대본을 분석하여 **시청자가 클릭하고 싶은 충동을 느끼는** 썸네일 텍스트를 3가지 제안해주세요.

## 클릭을 부르는 썸네일 텍스트 패턴 (학습 자료)
1. **충격/반전형**: "XX했더니 결국..." / "XX 뒤에 숨겨진 진실"
2. **감정 자극형**: 핵심 대사를 따옴표로 감싸기 "이 집에 배신자가 있어요"  
3. **궁금증 유발형**: 결말을 숨기고 호기심 자극 "결국 XXX가..." / "아무도 몰랐던 비밀"
4. **숫자/구체성형**: "5냥에 사온 천재아이" / "3년간 숨긴 비밀"
5. **대비/갈등형**: 두 가지를 대비시킴 "암수술날 내 친구와 결혼한 남편"

## 핵심 규칙
- 한국어로 작성
- 각 제안은 2~3줄로 구성 (줄바꿈 \\n 사용)
- 한 줄에 최대 12글자 이내 (한국어 기준)
- 빨간색으로 강조할 핵심 키워드을 2~3개 선정
- 스토리의 가장 충격적/감정적/호기심 유발 부분을 포착

## 대본
{script[:2000]}

## 출력 형식 (JSON)
{{
  "suggestions": [
    {{
      "text": "첫째줄\\n둘째줄\\n셋째줄",
      "keywords": ["키워드1", "키워드2"],
      "style": "감정자극형"
    }},
    {{
      "text": "첫째줄\\n둘째줄",
      "keywords": ["키워드1", "키워드2"],
      "style": "충격반전형"
    }},
    {{
      "text": "첫째줄\\n둘째줄\\n셋째줄",
      "keywords": ["키워드1", "키워드2", "키워드3"],
      "style": "궁금증유발형"
    }}
  ]
}}
"""
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model='gemini-2.5-flash',
            contents=[prompt],
            config=types.GenerateContentConfig(
                response_mime_type="application/json"
            )
        )
        
        result = json.loads(response.text)
        return jsonify({"success": True, "suggestions": result.get("suggestions", [])})
        
    except Exception as e:
        _log_error_to_file(f"[/api/suggest_thumbnail_text] Error: {e}", traceback.format_exc())
        return jsonify({"success": False, "error": f"텍스트 제안 중 오류: {str(e)[:100]}"}), 500

@app.route('/api/tts_preview', methods=['POST'])
def api_tts_preview():
    """Generates a short TTS preview audio clip using OpenAI gpt-4o-mini-tts."""
    # 로그인 체크: 비로그인 유저는 시스템 OpenAI 키 사용 불가
    if not session.get('user_info'):
        return jsonify({"success": False, "error": "로그인이 필요합니다."}), 401
    try:
        data = request.json
        voice_type = data.get('voice', 'nova')
        preview_text = data.get('text', '안녕하세요! 이 목소리로 나레이션이 생성됩니다.')
        tts_speed = float(data.get('speed', 1.0))
        tts_speed = max(0.25, min(4.0, tts_speed))  # Clamp to valid range
        
        preview_dir = os.path.join(_APP_DIR, "static", "audio", "previews_v2")
        os.makedirs(preview_dir, exist_ok=True)
        safe_voice = voice_type.replace('-', '_')
        
        # Include speed in cache key (avoid serving wrong-speed previews)
        speed_tag = f"_spd{int(tts_speed * 100)}" if tts_speed != 1.0 else ""
        filepath = os.path.join(preview_dir, f"{safe_voice}{speed_tag}.mp3")
        url = f"/static/audio/previews_v2/{safe_voice}{speed_tag}.mp3"
        
        # CACHE HIT: If file already exists, return instantly
        if os.path.exists(filepath) and os.path.getsize(filepath) > 100:
            return jsonify({"success": True, "url": url, "cached": True})
        
        # CACHE MISS: Generate preview using OpenAI TTS
        api_key = os.getenv("OPENAI_API_KEY")
        if not api_key:
            return jsonify({"success": False, "error": "OPENAI_API_KEY 미설정"}), 500
        
        from openai import OpenAI
        client = OpenAI(api_key=api_key)
        
        # Voice instruction for preview
        instruction = "자연스럽게 나레이션하세요."
        
        # 1. Stream TTS to temporary file first
        tmp_filepath = filepath + ".tmp.mp3"
        with client.audio.speech.with_streaming_response.create(
            model="gpt-4o-mini-tts",
            voice=voice_type,
            input=preview_text,
            response_format="mp3",
            speed=tts_speed,
        ) as response:
            response.stream_to_file(tmp_filepath)
        
        # 2. Normalize volume using FFmpeg loudnorm (-16 LUFS)
        import subprocess
        import imageio_ffmpeg
        ffmpeg_lib_path = imageio_ffmpeg.get_ffmpeg_exe()
        
        # Note: loudnorm requires >= 3s for accurate LRA estimation.
        # Pad with 3s of silence, normalize, then trim back.
        try:
            import ffmpeg
            probe = ffmpeg.probe(tmp_filepath)
            duration = float(probe['format']['duration'])
        except Exception:
            duration = 5.0
            
        loudnorm_ext = "loudnorm=I=-16:TP=-1.5:LRA=11:linear=true"
        if duration < 3.0:
            loudnorm_ext = f"apad=pad_dur=3,loudnorm=I=-16:TP=-1.5:LRA=11:linear=true,atrim=end={duration}"
            
        try:
            subprocess.run([
                ffmpeg_lib_path,
                '-y',
                '-i', tmp_filepath,
                '-af', loudnorm_ext,
                '-c:a', 'libmp3lame',
                '-q:a', '2',
                filepath
            ], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except subprocess.CalledProcessError as e:
            _log_error_to_file(f"[/api/tts_preview] FFmpeg loudnorm error: {e}", e.stderr.decode('utf-8', errors='ignore'))
            # Fallback: rename tmp to final if normalization fails
            if os.path.exists(filepath): os.remove(filepath)
            os.rename(tmp_filepath, filepath)
            
        # Clean up tmp file
        if os.path.exists(tmp_filepath):
            os.remove(tmp_filepath)
        
        return jsonify({"success": True, "url": url})
    except Exception as e:
        _log_error_to_file(f"[/api/tts_preview] Error: {e}", traceback.format_exc())
        return jsonify({"success": False, "error": f"미리듣기 생성 실패: {str(e)}"}), 500

@app.before_request
def log_every_request():
    """Log EVERY incoming request to debug_trace.log."""
    _debug_trace(f"BEFORE_REQUEST: {request.method} {request.path}")

@app.errorhandler(500)
def handle_500_error(e):
    """Global Flask error handler - catches ANY unhandled 500 error."""
    import traceback as tb
    error_traceback = tb.format_exc()
    _debug_trace(f"ERRORHANDLER 500: {e}")
    _debug_trace(f"ERRORHANDLER traceback: {error_traceback}")
    _log_error_to_file(f"Global 500: {e}", error_traceback)
    return jsonify({"error": "서버 내부 오류가 발생했습니다.", "version": APP_VERSION}), 500

@app.errorhandler(Exception)
def handle_any_error(e):
    """Catch absolutely ANY exception Flask encounters."""
    import traceback as tb
    import werkzeug.exceptions
    
    error_traceback = tb.format_exc()
    
    # If 404, just return simple message (don't expose route list)
    if isinstance(e, werkzeug.exceptions.NotFound):
        _debug_trace(f"404 Error: {request.url}")
        return jsonify({
            "error": "404 Not Found",
            "message": "요청하신 페이지를 찾을 수 없습니다.",
            "version": APP_VERSION
        }), 404

    _debug_trace(f"ERRORHANDLER Exception: {type(e).__name__}: {e}")
    _debug_trace(f"ERRORHANDLER traceback: {error_traceback}")
    _log_error_to_file(f"Any Exception: {e}", error_traceback)
    return jsonify({"error": "서버 내부 오류가 발생했습니다.", "version": APP_VERSION}), 500

def _log_error_to_file(error_msg, error_traceback):
    """Write errors to debug_errors.log for post-mortem debugging."""
    try:
        log_path = os.path.join(_APP_DIR, 'debug_errors.log')
        with open(log_path, 'a', encoding='utf-8') as f:
            f.write(f"\n{'='*60}\n")
            f.write(f"TIME: {datetime.now().isoformat()}\n")
            f.write(f"ERROR: {error_msg}\n")
            f.write(f"TRACEBACK:\n{error_traceback}\n")
        print(f"[DEBUG] Error logged to: {log_path}")
    except Exception as log_err:
        print(f"[DEBUG] Failed to write log: {log_err}")

# PortOne V2 Configuration
PORTONE_API_SECRET = os.getenv("PORTONE_API_SECRET", "")
PORTONE_STORE_ID = os.getenv("PORTONE_STORE_ID", "")
PORTONE_CHANNEL_KEY = os.getenv("PORTONE_CHANNEL_KEY", "")  # NHN KCP
PORTONE_CHANNEL_KEY_TOSS = os.getenv("PORTONE_CHANNEL_KEY_TOSS", "")  # 토스페이먼츠
PORTONE_CHANNEL_KEY_PAYPAL = os.getenv("PORTONE_CHANNEL_KEY_PAYPAL", "")  # [v4.6.0] PayPal RT (해외결제)
TOSS_SECRET_KEY = os.getenv("TOSS_SECRET_KEY", "")  # 토스 시크릿키 (빌링키 발급용)
if not PORTONE_API_SECRET:
    print("[WARNING] PORTONE_API_SECRET 환경변수가 설정되지 않았습니다. 결제 기능이 작동하지 않습니다.")

def _increment_gemini_use(email, touch_video_maker_run=False):
    """Gemini 프리미엄 기능 사용 시 호출 — 환불 조건 체크용 카운터 증가.

    Args:
        email: 사용자 이메일
        touch_video_maker_run: True면 영상생성기 최근 실행일(last_video_maker_run) 을
            오늘 날짜(KST)로 갱신. 로컬앱의 대본작성/영상생성 이벤트에서만 True.
    """
    try:
        data = subscription.load_data()
        key = email.lower().strip()
        if key in data:
            data[key]['gemini_use_count'] = (data[key].get('gemini_use_count', 0) or 0) + 1
            if touch_video_maker_run:
                # [admin] 이전: '%Y-%m-%d' 날짜만 저장 → 같은 날 안에서 "몇 시간 전 사용"이 안 보임
                # → ISO 8601 (KST 오프셋 포함) 로 저장. 관리자 페이지에서 "2시간 전" 식으로 렌더.
                #   기존 YYYY-MM-DD 값과 lexical 비교 호환 (앞 10자가 동일 포맷이라 sort 깨지지 않음).
                from datetime import datetime as _dt_vm, timezone as _tz_vm, timedelta as _td_vm
                _kst_vm = _tz_vm(_td_vm(hours=9))
                data[key]['last_video_maker_run'] = _dt_vm.now(_kst_vm).isoformat(timespec='seconds')
            subscription.save_data(data)
    except Exception as e:
        print(f"[GEMINI USE] Counter increment error for {email}: {e}")


def _log_usage(email, feature, **metadata):
    """Gemini AI 기능 사용 시 상세 로그 기록 (fire-and-forget).

    환불 분쟁 시 근거 자료 + 어드민 사용 내역 조회용.
    Firestore 컬렉션: usage_logs (TTL: expires_at 필드 기준 90일 자동 삭제 — 콘솔에서 정책 1회 설정 필요)

    Args:
        email: 사용자 이메일
        feature: 기능 식별자 (예: 'extract_script', 'rewrite_script', 'recommend_topics',
                              'analyze_video', 'analyze_transcript', 'local_app_gemini')
        **metadata: 추가 메타데이터 (video_id, input_length, output_length 등)

    실패해도 본 기능에 영향 주지 않음 (try/except 내부에서 모두 처리).
    """
    try:
        import uuid as _uuid_log
        from datetime import datetime as _dt_log, timezone as _tz_log, timedelta as _td_log
        kst = _tz_log(_td_log(hours=9))
        now = _dt_log.now(kst)
        log_id = _uuid_log.uuid4().hex
        log_data = {
            "email": email.lower().strip(),
            "feature": feature,
            "timestamp": now,  # Firebase Admin SDK가 Firestore Timestamp로 자동 변환
            "expires_at": now + _td_log(days=90),  # TTL 정책 적용 필드
        }
        # None 값은 제외하고 메타데이터 병합
        for k, v in metadata.items():
            if v is not None:
                log_data[k] = v
        database.set_data('usage_logs', log_id, log_data)
    except Exception as e:
        print(f"[USAGE LOG] Error logging {feature} for {email}: {e}")


def _check_refund_eligibility(email):
    """환불 가능 여부 체크 공통 함수.
    조건: 결제일로부터 7일 이내 AND 구독 이후 Gemini 기능 미사용.
    데이터는 subscription.load_data() (youtube_analyzer/subscription_data)에서 읽음.
    Returns: (eligible: bool, amount: int, payment_key: str)
    """
    try:
        # subscription.py 데이터 사용 (검증된 저장소)
        all_subs = subscription.load_data()
        user_sub = all_subs.get(email.lower().strip(), {})

        # PortOne V2 취소 API: /payments/{paymentId}/cancel
        # order_id = PortOne paymentId (merchant's order ID) → 취소에 사용
        # payment_key = pgTxId (PG 거래 ID) → 취소에 사용 불가, fallback만
        payment_key = user_sub.get('order_id', '') or user_sub.get('payment_key', '')
        amount = user_sub.get('last_payment_amount', 0)
        premium_since = user_sub.get('premium_since', '')  # 'YYYY-MM-DD' 형식
        plan = str(user_sub.get('plan', '')).lower().strip()

        # 구독 중이 아니거나 필수 정보 없으면 불가
        if not (payment_key and amount and premium_since and plan in ('premium', 'creator')):
            return False, 0, ''

        from datetime import datetime, timezone, timedelta
        kst = timezone(timedelta(hours=9))
        created_dt = datetime.strptime(premium_since, '%Y-%m-%d').replace(tzinfo=kst)
        days_since = (datetime.now(kst) - created_dt).days
        if days_since > 7:
            return False, 0, ''

        # Gemini 사용량 delta 체크 (구독 이후 Gemini 기능 사용 여부)
        # snap이 없으면(기존 가입자) → 현재값을 baseline = delta 0 = 미사용으로 간주
        cur_gemini = user_sub.get('gemini_use_count', 0) or 0
        snap_gemini = user_sub.get('gemini_use_count_at_subscribe')
        baseline = cur_gemini if snap_gemini is None else (snap_gemini or 0)

        if (cur_gemini - baseline) > 0:
            return False, 0, ''

        return True, int(amount), payment_key
    except Exception as e:
        print(f"[REFUND CHECK] Error for {email}: {e}")
        return False, 0, ''



os.environ['OAUTHLIB_RELAX_TOKEN_SCOPE'] = '1'
# OAUTHLIB_INSECURE_TRANSPORT: 개발 환경에서만 활성화 (HTTP 허용)
# Cloud Run 등 프로덕션 환경(K_SERVICE 환경변수 존재)은 HTTPS이므로 불필요
if not os.getenv('K_SERVICE'):
    os.environ['OAUTHLIB_INSECURE_TRANSPORT'] = '1'

# --- API Key Management (User Prefs) ---
def is_valid_api_key(api_key):
    """Basic check to ensure key is not an email and looks like a YouTube key."""
    if not api_key: return False
    # Reject placeholders
    if "PLACEHOLDER" in api_key:
        return False
    # YouTube API keys usually start with 'AIza' and are around 39 chars.
    # At minimum, ensure it's not an email address.
    if '@' in api_key and '.' in api_key:
        return False
    # Basic structural check
    if api_key.startswith('AIza') and len(api_key) > 20:
        return True
    return False

# --- Robust File I/O with retry (Windows Errno 22 fix) ---
import time

# Use absolute paths to avoid working directory issues
_APP_DIR = _APP_DIR
_USAGE_FILE_PATH = os.path.join(_APP_DIR, USAGE_FILE)
_USER_PREFS_FILE_PATH = os.path.join(_APP_DIR, USER_PREFS_FILE)
_TREND_CACHE_FILE_PATH = os.path.join(_APP_DIR, TREND_CACHE_FILE)
_SHOPPING_CACHE_FILE_PATH = os.path.join(_APP_DIR, SHOPPING_CACHE_FILE)

def _safe_read_json(filepath):
    """Read a JSON file safely with lock."""
    with _file_lock:
        try:
            if not os.path.exists(filepath):
                return {}
            with open(filepath, 'r', encoding='utf-8') as f:
                content = f.read().strip()
                if not content:
                    return {}
                return json.loads(content)
        except Exception as e:
            print(f"[WARN] Failed to read {filepath}: {e}")
            return {}

def _safe_write_json(filepath, data, max_retries=3):
    """Write a JSON file safely with lock and retry."""
    with _file_lock:
        for attempt in range(max_retries):
            try:
                content = json.dumps(data, ensure_ascii=False, indent=2)
                with open(filepath, 'w', encoding='utf-8') as f:
                    f.write(content)
                    f.flush()
                    os.fsync(f.fileno())
                return  # success
            except OSError as e:
                print(f"[WARN] Write attempt {attempt+1}/{max_retries} failed for {filepath}: {e}")
                if attempt < max_retries - 1:
                    time.sleep(0.1 * (attempt + 1))  # backoff
                else:
                    print(f"[ERROR] All write attempts failed for {filepath}")
            except Exception as e:
                print(f"[ERROR] Unexpected write error for {filepath}: {e}")
                break

def load_user_prefs():
    data = database.get_data("youtube_analyzer", "user_prefs")
    return data if data is not None else {}

def save_user_prefs(data):
    database.set_data("youtube_analyzer", "user_prefs", data)

def load_usage_data():
    data = database.get_data("youtube_analyzer", "usage_data")
    if data is None:
        return {}
    # Cleanup: filter out keys that look like emails
    cleaned_data = {k: v for k, v in data.items() if is_valid_api_key(k)}
    # [v4.5.10] 보안: 디스크에 평문 키 백업 저장 제거. Firestore가 SSOT이므로 디스크 백업 불필요.
    return cleaned_data

def save_usage_data(data):
    database.set_data("youtube_analyzer", "usage_data", data)

def get_user_api_keys(email):
    prefs = load_user_prefs()
    user_data = prefs.get(email, {})
    keys = user_data.get("api_keys", [])
    
    # Backward compatibility checking
    if not keys:
        single_key = user_data.get("api_key")
        if single_key:
            keys = [single_key]
            # Auto-migrate
            user_data["api_keys"] = keys
            if "api_key" in user_data:
                del user_data["api_key"]
            prefs[email] = user_data
            save_user_prefs(prefs)
            
    return keys

def get_user_api_key(email):
    """Legacy/Helper: Get the first available key or active key."""
    keys = get_user_api_keys(email)
    return keys[0] if keys else ""

def get_gemini_key_for_creator():
    """Get Gemini API key for creator features: checks creator subscription + user's key.
    Returns (api_key, error_message) tuple."""
    # 로컬 앱(exe)에서 프록시 호출 시 g.local_gemini_key 우선 사용
    from flask import g as _g
    try:
        local_key = getattr(_g, 'local_gemini_key', None)
        if local_key:
            return local_key, None
    except RuntimeError:
        pass

    user_info = session.get('user_info')
    if not user_info or 'email' not in user_info:
        return None, "로그인이 필요합니다."
    
    email = user_info['email']
    
    # Check creator subscription
    if not subscription.is_creator(email):
        return None, "크리에이터 요금제 전용 기능입니다. 요금제를 업그레이드해주세요."
    
    user_key = get_user_api_key(email)
    if user_key:
        return user_key, None
    
    # No user key found
    return None, "Gemini API 키를 먼저 등록해주세요. (AI 영상 생성 페이지 상단에서 등록 가능)"

def add_user_api_key(email, api_key):
    prefs = load_user_prefs()
    if email not in prefs:
        prefs[email] = {}
        
    keys = prefs[email].get("api_keys", [])
    # Migrate if needed
    if not keys and "api_key" in prefs[email]:
        keys = [prefs[email]["api_key"]]
        del prefs[email]["api_key"]
        
    if api_key in keys:
        keys.remove(api_key)
    keys.insert(0, api_key)
        
    prefs[email]["api_keys"] = keys
    save_user_prefs(prefs)

def remove_user_api_key(email, api_key):
    prefs = load_user_prefs()
    if email in prefs:
        keys = prefs[email].get("api_keys", [])
        if api_key in keys:
            keys.remove(api_key)
            prefs[email]["api_keys"] = keys
            save_user_prefs(prefs)

def set_user_api_key(email, api_key):
    """Legacy: Adds key if not exists (preserves old behavior of 'setting' a key)"""
    add_user_api_key(email, api_key)

# OAuth Configuration
CLIENT_SECRETS_FILE = "client_secret.json"
SCOPES = [
    "https://www.googleapis.com/auth/userinfo.profile", 
    "https://www.googleapis.com/auth/userinfo.email",
    "openid"
]
os.environ['OAUTHLIB_INSECURE_TRANSPORT'] = '1'
os.environ['OAUTHLIB_RELAX_TOKEN_SCOPE'] = '1'

def credentials_to_dict(credentials):
    return {'token': credentials.token,
            'refresh_token': credentials.refresh_token,
            'token_uri': credentials.token_uri,
            'client_id': credentials.client_id,
            'client_secret': credentials.client_secret,
            'scopes': credentials.scopes}

def get_today_str():
    # YouTube quota resets at Midnight Pacific Time (PT).
    # PT is UTC-8 (Standard) or UTC-7 (Daylight).
    # We approximate to UTC-8 to align with 5 PM KST reset.
    # This ensures our local usage counter resets when YouTube's does.
    pst_time = datetime.now(timezone.utc) - timedelta(hours=8)
    return pst_time.strftime("%Y-%m-%d")

def update_usage(api_key, cost):
    data = load_usage_data()
    today = get_today_str()
    
    if api_key not in data:
        data[api_key] = {"date": today, "count": 0}
    
    # Reset if new day
    if data[api_key]["date"] != today:
        data[api_key] = {"date": today, "count": 0}
        
    data[api_key]["count"] += cost
    save_usage_data(data)
    return data[api_key]["count"]

def get_current_usage(api_key):
    data = load_usage_data()
    today = get_today_str()
    if api_key in data and data[api_key]["date"] == today:
        return data[api_key]["count"]
    return 0

@app.route('/download_extension')
def download_extension():
    return send_from_directory('static', 'tube_up_extension.zip', as_attachment=True, download_name='tube_up_extension.zip')

# Route for the home page
@app.route('/')
def index():
    user_info = session.get('user_info')
    
    # If not logged in, show login page
    if not user_info:
        from flask import make_response
        resp = make_response(render_template('login.html'))
        resp.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        resp.headers['Pragma'] = 'no-cache'
        resp.headers['Expires'] = '0'
        return resp

    # If logged in, show the analysis tool
    saved_api_key = ""
    saved_gemini_key = ""
    remaining_days = 0
    plan_info = None
    onboarding_survey_completed = True  # [v5.1.6] 기본 True (이메일 없으면 팝업 안 뜨도록 안전판)
    if 'email' in user_info:
        saved_api_key = get_user_api_key(user_info['email'])
        saved_gemini_key = get_user_gemini_key(user_info['email'])
        remaining_days = subscription.get_remaining_days(user_info['email'])
        plan_info = subscription.get_plan_info(user_info['email'])
        # [v5.1.6] 온보딩 설문(마케팅 동의 + 유입경로) 완료 여부 — 미완료 시 다른 공지보다 먼저 띄움
        try:
            _, _u = subscription._get_user(user_info['email'])
            onboarding_survey_completed = bool(_u.get('onboarding_survey_completed_at'))
        except Exception:
            onboarding_survey_completed = True

    return render_template('index.html', user_info=user_info, saved_api_key=saved_api_key, saved_gemini_key=saved_gemini_key, remaining_days=remaining_days, plan_info=plan_info, onboarding_survey_completed=onboarding_survey_completed)

@app.route('/notices')
def notices_page():
    user_info = session.get('user_info')
    remaining_days = 0
    plan_info = None
    saved_api_key = ""
    if user_info and 'email' in user_info:
        remaining_days = subscription.get_remaining_days(user_info['email'])
        plan_info = subscription.get_plan_info(user_info['email'])
        saved_api_key = get_user_api_key(user_info['email'])
    return render_template('notices.html', user_info=user_info, remaining_days=remaining_days, plan_info=plan_info, saved_api_key=saved_api_key)

@app.route('/benchmark')
def benchmark_page():
    user_info = session.get('user_info')
    if not user_info:
        return redirect('/login')
    saved_api_key = ""
    remaining_days = 0
    plan_info = None
    if 'email' in user_info:
        saved_api_key = get_user_api_key(user_info['email'])
        remaining_days = subscription.get_remaining_days(user_info['email'])
        plan_info = subscription.get_plan_info(user_info['email'])
    return render_template('benchmark.html', user_info=user_info, saved_api_key=saved_api_key,
                           remaining_days=remaining_days, plan_info=plan_info)



# ─── Benchmark Async Task Store ────────────────────────────────────────────
# In-memory task store: {task_id: {status, result, error, created_at}}
import uuid as _uuid
import threading as _threading
import time as _time

_benchmark_tasks = {}
_benchmark_lock = _threading.Lock()

def _run_benchmark_task(task_id, video_id, gemini_key, yt_api_key, email):
    """백그라운드 스레드: Gemini 분석 실행 후 결과 저장"""
    import re as _re, datetime as _dt
    from google import genai
    from google.genai import types as genai_types

    def _update(status, result=None, error=None):
        with _benchmark_lock:
            _benchmark_tasks[task_id].update({'status': status, 'result': result, 'error': error})

    try:
        client = genai.Client(api_key=gemini_key)
        yt_url = f"https://www.youtube.com/watch?v={video_id}"

        # Step 1: 영상 기본 정보 (YT API)
        video_info = {}
        try:
            if yt_api_key:
                import googleapiclient.discovery
                yt = googleapiclient.discovery.build('youtube', 'v3', developerKey=yt_api_key, cache_discovery=False)
                vr = yt.videos().list(part='snippet,statistics,contentDetails', id=video_id).execute()
                if vr.get('items'):
                    item = vr['items'][0]
                    snip = item['snippet']
                    stats = item.get('statistics', {})
                    dur_raw = item.get('contentDetails', {}).get('duration', '')
                    dur_match = _re.match(r'PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?', dur_raw)
                    if dur_match:
                        h, m, s = (int(dur_match.group(i) or 0) for i in (1, 2, 3))
                        dur_str = f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
                    else:
                        dur_str = ''
                    video_info = {
                        'title': snip.get('title', ''),
                        'channel': snip.get('channelTitle', ''),
                        'thumbnail': snip.get('thumbnails', {}).get('high', {}).get('url', ''),
                        'views': int(stats.get('viewCount', 0)),
                        'duration': dur_str,
                    }
        except Exception as e_info:
            print(f"[Benchmark/{task_id}] Video info failed (non-critical): {e_info}")

        # Step 2: Gemini 분석
        today_str = _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=9))).strftime('%Y년 %m월 %d일')
        combined_prompt = f"""당신은 유튜브 콘텐츠 전략 전문가입니다. 이 영상을 직접 시청하고 아래 항목을 분석해주세요.

### 1. 영상 기본 정보
- 주제 및 장르
- 영상 형식 (숏폼/롱폼, 튜토리얼/브이로그/정보전달 등)
- 길이와 구성

### 2. 후킹 전략
- 첫 5~10초 후킹 방법
- 시청 유지를 위한 구성 전략

### 3. 편집 스타일
- 전반적인 편집 톤과 스타일
- 자막/텍스트/그래픽 활용 방식
- BGM 및 사운드 특징

### 4. 핵심 메시지 & 가치
- 이 영상이 주는 핵심 가치 (정보/오락/감동 등)
- 왜 바이럴이 되었는지 분석

### 5. 타겟 오디언스
- 주 시청자층 분석

분석은 한국어로 작성하되, 간결하고 명확하게 작성해주세요.

---

위 분석을 마쳤다면, 이어서 아래 한국 시장 전략도 함께 작성해주세요.
응답은 반드시 아래 구분자로 두 섹션을 나눠주세요:

===ANALYSIS===
(영상 분석 결과를 여기에)

===KOREA_STRATEGY===
(한국 시장 전략을 여기에)

오늘은 {today_str}입니다. 방금 분석한 이 해외 바이럴 영상을 한국 유튜브 시장에 활용하는 방법을 제안해주세요.

### 1. 그대로 활용 가능성 (0~10점)
- 점수와 이유

### 2. 주제 변형 전략
- 구체적인 예시 주제 3개 제안

### 3. 완전 한국화 전략
- 핵심 아이디어를 한국 버전으로 재창조하는 방법

### 4. 제작 난이도 & 우선순위
- 혼자 제작 가능 여부, 예상 조회수 포텐셜 (상/중/하)

### 5. 한국 타이틀 예시
- 바로 사용 가능한 한국어 제목 3개 제안

구체적이고 실행 가능한 조언을 한국어로 작성해주세요."""

        print(f"[Benchmark/{task_id}] Starting Gemini analysis for video: {video_id}")
        models_to_try = ["gemini-2.5-flash", "gemini-2.5-pro"]
        combined_response = None
        last_error = None
        for model_name in models_to_try:
            try:
                print(f"[Benchmark/{task_id}] Trying model: {model_name}")
                combined_response = client.models.generate_content(
                    model=model_name,
                    contents=[
                        genai_types.Part.from_uri(file_uri=yt_url, mime_type="video/*"),
                        combined_prompt
                    ]
                )
                print(f"[Benchmark/{task_id}] Success with model: {model_name}")
                break
            except Exception as model_err:
                err_str = str(model_err)
                print(f"[Benchmark/{task_id}] Model {model_name} failed: {err_str[:200]}")
                last_error = model_err
                if 'INTERNAL' in err_str or '500' in err_str or 'ServerError' in type(model_err).__name__:
                    continue
                else:
                    raise

        if combined_response is None:
            raise last_error

        combined_text = combined_response.text if combined_response.text else ''
        print(f"[Benchmark/{task_id}] Gemini response received, length={len(combined_text)}")

        if '===KOREA_STRATEGY===' in combined_text:
            parts = combined_text.split('===KOREA_STRATEGY===')
            analysis_text = parts[0].replace('===ANALYSIS===', '').strip()
            korea_text = parts[1].strip()
        else:
            analysis_text = combined_text.strip() or '분석 결과를 받지 못했습니다.'
            korea_text = '한국 전략을 생성하지 못했습니다. 다시 시도해주세요.'

        _update('done', result={
            'success': True,
            'video_info': video_info,
            'analysis': analysis_text,
            'korea_strategy': korea_text,
        })

    except Exception as e:
        import traceback
        print(f"[Benchmark/{task_id}] Error: {e}")
        print(traceback.format_exc())
        err_str = str(e)
        if 'API_KEY_INVALID' in err_str or 'API key' in err_str:
            msg = 'Gemini API Key가 유효하지 않습니다. 마이페이지에서 확인해주세요.'
        elif 'quota' in err_str.lower() or 'RESOURCE_EXHAUSTED' in err_str:
            msg = 'Gemini API 할당량이 초과되었습니다. 잠시 후 다시 시도해주세요.'
        elif 'INTERNAL' in err_str or '500' in err_str:
            msg = 'Gemini 서버 오류가 발생했습니다. 잠시 후 다시 시도해주세요.'
        else:
            msg = f'분석 중 오류: {err_str[:300]}'
        _update('error', error=msg)


@app.route('/api/benchmark_analyze', methods=['POST'])
def benchmark_analyze():
    """벤치마킹 분석 시작 → task_id 즉시 반환 (비동기)"""
    user_info = session.get('user_info')
    if not user_info or 'email' not in user_info:
        return jsonify({'error': '로그인이 필요합니다.'}), 401

    if not subscription.is_premium(user_info['email']):
        return jsonify({'error': '프리미엄 플랜 전용 기능입니다.'}), 403

    data = request.get_json()
    video_url = (data or {}).get('url', '').strip()
    if not video_url:
        return jsonify({'error': '영상 URL을 입력해주세요.'}), 400

    import re as _re
    vid_match = _re.search(r'(?:v=|youtu\.be/|/shorts/)([A-Za-z0-9_-]{11})', video_url)
    if not vid_match:
        return jsonify({'error': '유효한 유튜브 URL이 아닙니다.'}), 400
    video_id = vid_match.group(1)

    gemini_key = get_user_gemini_key(user_info['email'])
    if not gemini_key:
        return jsonify({'error': 'Gemini API Key가 등록되지 않았습니다. 마이페이지에서 등록해주세요.'}), 400

    yt_api_key = get_user_api_key(user_info['email'])

    # task_id 생성 및 등록
    task_id = str(_uuid.uuid4())
    with _benchmark_lock:
        _benchmark_tasks[task_id] = {'status': 'pending', 'result': None, 'error': None,
                                     'created_at': _time.time()}
        # 오래된 태스크 정리 (30분 이상)
        old_keys = [k for k, v in _benchmark_tasks.items()
                    if _time.time() - v.get('created_at', 0) > 1800 and k != task_id]
        for k in old_keys:
            del _benchmark_tasks[k]

    # 백그라운드 스레드 시작 (daemon=True → 서버 종료 시 자동 정리)
    t = _threading.Thread(target=_run_benchmark_task,
                          args=(task_id, video_id, gemini_key, yt_api_key, user_info['email']),
                          daemon=True)
    t.start()

    print(f"[Benchmark] Task {task_id} started for video {video_id}")
    return jsonify({'task_id': task_id}), 202


@app.route('/api/benchmark_status/<task_id>', methods=['GET'])
def benchmark_status(task_id):
    """벤치마킹 분석 상태/결과 폴링"""
    with _benchmark_lock:
        task = _benchmark_tasks.get(task_id)
    if not task:
        return jsonify({'error': '태스크를 찾을 수 없습니다. 다시 시도해주세요.'}), 404
    if task['status'] == 'pending':
        return jsonify({'status': 'pending'}), 202
    if task['status'] == 'error':
        return jsonify({'status': 'error', 'error': task['error']}), 200
    return jsonify({'status': 'done', **task['result']}), 200





@app.route('/mypage')
def mypage():
    user_info = session.get('user_info')

    # If not logged in, show login page
    if not user_info:
        from flask import make_response
        resp = make_response(render_template('login.html'))
        resp.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        resp.headers['Pragma'] = 'no-cache'
        resp.headers['Expires'] = '0'
        return resp

    # free 플랜도 마이페이지 진입 허용 (회원 탈퇴 등 계정 관리 기능 접근 보장)
    # 이전: free/만료 사용자는 /pricing 으로 강제 리다이렉트되어 탈퇴 자체가 불가능했음
    # 유료 전용 섹션은 템플릿(plan_info.plan / remaining_days 가드)과 API(PREMIUM_REQUIRED 체크) 양쪽에서 이미 차단됨
    # If logged in, show the analysis tool
    saved_api_key = ""
    remaining_days = 0
    plan_info = None
    refund_eligible = False
    refund_amount = 0
    if 'email' in user_info:
        email = user_info['email']
        saved_api_key = get_user_api_key(email)
        plan_info = subscription.get_plan_info(email)
        # trial 플랜이면 trial 잔여일수, 아니면 유료 잔여일수
        if plan_info and str(plan_info.get('plan', '')).lower().strip() == 'trial':
            remaining_days = subscription.get_trial_remaining_days(email)
        else:
            remaining_days = subscription.get_remaining_days(email)
        # 환불 가능 여부 계산 (구독 이후 사용량 delta 기반)
        refund_eligible, refund_amount, _ = _check_refund_eligibility(email)

    # [v5.1.2] mypage 표시 폴백은 LEGACY_PLAN_PRICES 사용.
    #   last_payment_amount 누락된 기존 구독자에게 새 가격(14900/29900)이 보여
    #   "왜 가격이 올랐지?" 혼란 일으키는 것 방지. 자동갱신도 동일 폴백 사용.
    return render_template('mypage.html', user_info=user_info, saved_api_key=saved_api_key,
                           remaining_days=remaining_days, plan_info=plan_info,
                           refund_eligible=refund_eligible, refund_amount=refund_amount,
                           plan_prices=subscription.LEGACY_PLAN_PRICES)



# API endpoint for saving a video
@app.route('/api/save_video', methods=['POST'])
def api_save_video():
    user_info = session.get('user_info')
    if not user_info or 'email' not in user_info:
        return jsonify({"error": "Unauthorized"}), 401
    
    # Premium check
    if not subscription.is_premium(user_info['email']):
        return jsonify({"error": "PREMIUM_REQUIRED", "message": "프리미엄 사용자만 영상 저장이 가능합니다."}), 403
    
    video_data = request.json
    if not video_data or 'video_id' not in video_data:
        return jsonify({"error": "Invalid request parameters"}), 400
        
    user_email = user_info['email']
    video_id = video_data['video_id']
    
    # Store in Firebase under youtube_saved_videos collection, document is user_email
    import datetime
    video_data['saved_at'] = datetime.datetime.now().isoformat()
    
    saved_data = database.get_data('youtube_saved_videos', user_email) or {}
    saved_data[video_id] = video_data
    database.set_data('youtube_saved_videos', user_email, saved_data)
    
    return jsonify({"success": True})

@app.route('/api/add_video_by_url', methods=['POST'])
def api_add_video_by_url():
    user_info = session.get('user_info')
    if not user_info or 'email' not in user_info:
         return jsonify({"error": "Unauthorized"}), 401
         
    if not subscription.is_premium(user_info['email']):
         return jsonify({"error": "PREMIUM_REQUIRED", "message": "프리미엄 사용자만 영상 저장이 가능합니다."}), 403

    data = request.json
    video_id = data.get('video_id')
    if not video_id:
         return jsonify({"error": "No video ID provided"}), 400

    # Early check for duplicate
    user_email = user_info['email']
    saved_data = database.get_data('youtube_saved_videos', user_email) or {}
    if video_id in saved_data:
        return jsonify({
             "success": False, 
             "error": "DUPLICATE_VIDEO", 
             "message": "이미 저장된 영상입니다."
        }), 409
    
    keys_to_try = get_user_api_keys(user_email)

    # 개인 키만 사용 (시스템 키 폴백 없음)
    if not keys_to_try:
        return jsonify({"error": "NO_API_KEY", "message": "YouTube API 키를 등록해야 이 기능을 사용할 수 있습니다."}), 403

    active_key = None
    for k in keys_to_try:
         if is_valid_api_key(k) and get_current_usage(k) < 10000:
              active_key = k
              break

    if not active_key:
         return jsonify({"error": "QUOTA_EXCEEDED", "message": "등록된 API 키의 할당량이 모두 소진됐습니다. 새 키를 등록해주세요."}), 429

    try:
         import isodate
         stats_map, _ = youtube_api.get_video_stats([video_id], active_key)
         if video_id not in stats_map:
              return jsonify({"error": "NOT_FOUND", "message": "영상을 찾을 수 없거나 비공개 상태입니다."}), 404
              
         vid_stats = stats_map[video_id]
         channel_id = vid_stats.get('channel_id')
         
         # Fetch channel stats
         subscriber_count = 0
         if channel_id:
              channel_stats, _ = youtube_api.get_channel_subscribers([channel_id], active_key)
              subscriber_count = channel_stats.get(channel_id, 0)
         
         view_count = int(vid_stats.get('view_count', 0))
         surge_factor = 0.0
         if subscriber_count > 0:
              surge_factor = round(view_count / subscriber_count, 2)
              
         duration_iso = vid_stats.get('duration', '')
         duration_sec = 0
         is_short = False
         if duration_iso:
              try:
                   duration_sec = int(isodate.parse_duration(duration_iso).total_seconds())
                   if 0 < duration_sec <= 60:
                        is_short = True
              except: pass
         elif isinstance(vid_stats.get('duration_sec'), (int, float)):
              duration_sec = int(vid_stats['duration_sec'])
              if 0 < duration_sec <= 60:
                   is_short = True
                   
         thumbnails = vid_stats.get('thumbnails', {})
         best_thumb = ""
         for res in ['maxres', 'standard', 'high', 'medium', 'default']:
              if res in thumbnails and 'url' in thumbnails[res]:
                   best_thumb = thumbnails[res]['url']
                   break
         
         import datetime
         video_data = {
              "video_id": video_id,
              "title": vid_stats.get('title', 'Unknown Title'),
              "channel_title": vid_stats.get('channel_title', 'Unknown Channel'),
              "channel_id": channel_id,
              "published_at": vid_stats.get('published_at', ''),
              "thumbnail": best_thumb,
              "thumbnails": thumbnails,
              "view_count": view_count,
              "subscriber_count": subscriber_count,
              "surge_factor": surge_factor,
              "duration": duration_iso,
              "duration_sec": duration_sec,
              "is_short": is_short,
              "form_factor": "Shorts" if is_short else "Long-form",
              "saved_at": datetime.datetime.now().isoformat(),
              "manual_add": True
         }
         
         saved_data = database.get_data('youtube_saved_videos', user_email) or {}
         saved_data[video_id] = video_data
         database.set_data('youtube_saved_videos', user_email, saved_data)
         
         return jsonify({"success": True, "video": video_data})

    except Exception as e:
         print(f"Error fetching URL video: {e}")
         return jsonify({"error": "API_ERROR", "message": str(e)}), 500

# [v5.2.0] 채널 저장 기능 — 카테고리 분류 가능, 자유입력 + 자동완성
#   Firestore: youtube_saved_channels/{email_safe} 문서
#     {channel_id: {channel_id, name, handle, thumbnail, subscriber_count_at_save,
#                   video_count_at_save, category, memo, saved_at}}
#   "최신 구독자 수" 는 사용자 요청에 따라 저장하지 않음 (저장 시점 스냅샷만)
def _channels_doc_key(email: str) -> str:
    """Firestore 문서 키 — 이메일에 . 등 특수문자 안전 처리는 database 모듈이 담당."""
    return email.lower().strip()


@app.route('/api/save_channel', methods=['POST'])
def api_save_channel():
    """검색 결과 등에서 채널 객체를 직접 받아 저장. 중복은 덮어쓰기."""
    user_info = session.get('user_info')
    if not user_info or 'email' not in user_info:
        return jsonify({"error": "Unauthorized"}), 401
    if not subscription.is_premium(user_info['email']):
        return jsonify({"error": "PREMIUM_REQUIRED", "message": "프리미엄 사용자만 채널 저장이 가능합니다."}), 403

    data = request.get_json(silent=True) or {}
    channel_id = (data.get('channel_id') or '').strip()
    if not channel_id:
        return jsonify({"error": "MISSING_CHANNEL_ID"}), 400

    user_email = user_info['email']
    key = _channels_doc_key(user_email)
    saved_data = database.get_data('youtube_saved_channels', key) or {}

    import datetime
    record = {
        "channel_id": channel_id,
        "name": (data.get('name') or '').strip()[:200] or 'Unknown Channel',
        "handle": (data.get('handle') or '').strip()[:100],
        "thumbnail": (data.get('thumbnail') or '').strip()[:500],
        # 저장 시점 스냅샷만 보관 — 최신 갱신은 안 함
        "subscriber_count_at_save": int(data.get('subscriber_count') or 0),
        "video_count_at_save": int(data.get('video_count') or 0),
        "category": (data.get('category') or '미분류').strip()[:30] or '미분류',
        "memo": (data.get('memo') or '').strip()[:500],
        "saved_at": datetime.datetime.now().isoformat(),
    }
    # 기존이 있으면 saved_at / 스냅샷은 유지 (덮어쓰기 시 최초 저장 시각 보존)
    if channel_id in saved_data:
        existing = saved_data[channel_id]
        record['saved_at'] = existing.get('saved_at', record['saved_at'])
        # 스냅샷은 사용자가 다시 호출했을 때만 갱신되도록 — 새 값이 있으면 갱신, 없으면 보존
        if not data.get('subscriber_count'):
            record['subscriber_count_at_save'] = existing.get('subscriber_count_at_save', 0)
        if not data.get('video_count'):
            record['video_count_at_save'] = existing.get('video_count_at_save', 0)

    saved_data[channel_id] = record
    database.set_data('youtube_saved_channels', key, saved_data)
    return jsonify({"success": True, "channel": record})


@app.route('/api/saved_channels', methods=['GET'])
def api_saved_channels():
    """저장된 채널 전체 + 사용자가 사용중인 카테고리 목록(자동완성용)."""
    user_info = session.get('user_info')
    if not user_info or 'email' not in user_info:
        return jsonify({"error": "Unauthorized"}), 401
    user_email = user_info['email']
    key = _channels_doc_key(user_email)
    saved_data = database.get_data('youtube_saved_channels', key) or {}
    channels = list(saved_data.values())
    # 최근 저장 순
    channels.sort(key=lambda c: c.get('saved_at', ''), reverse=True)
    # 카테고리 빈도순 (자동완성 추천을 자주 쓴 것 우선으로)
    from collections import Counter
    cat_counter = Counter(c.get('category', '미분류') for c in channels)
    categories = [{"name": n, "count": cnt} for n, cnt in cat_counter.most_common()]
    return jsonify({"success": True, "channels": channels, "categories": categories})


@app.route('/api/saved_channel/<channel_id>', methods=['DELETE'])
def api_delete_saved_channel(channel_id):
    user_info = session.get('user_info')
    if not user_info or 'email' not in user_info:
        return jsonify({"error": "Unauthorized"}), 401
    user_email = user_info['email']
    key = _channels_doc_key(user_email)
    saved_data = database.get_data('youtube_saved_channels', key) or {}
    if channel_id not in saved_data:
        return jsonify({"success": False, "error": "NOT_FOUND"}), 404
    del saved_data[channel_id]
    database.set_data('youtube_saved_channels', key, saved_data)
    return jsonify({"success": True})


@app.route('/api/saved_channel/<channel_id>', methods=['PATCH'])
def api_update_saved_channel(channel_id):
    """카테고리/메모 수정만 허용 (스냅샷·이름·썸네일은 보존)."""
    user_info = session.get('user_info')
    if not user_info or 'email' not in user_info:
        return jsonify({"error": "Unauthorized"}), 401
    user_email = user_info['email']
    key = _channels_doc_key(user_email)
    saved_data = database.get_data('youtube_saved_channels', key) or {}
    if channel_id not in saved_data:
        return jsonify({"success": False, "error": "NOT_FOUND"}), 404
    body = request.get_json(silent=True) or {}
    rec = saved_data[channel_id]
    if 'category' in body:
        rec['category'] = (body.get('category') or '미분류').strip()[:30] or '미분류'
    if 'memo' in body:
        rec['memo'] = (body.get('memo') or '').strip()[:500]
    saved_data[channel_id] = rec
    database.set_data('youtube_saved_channels', key, saved_data)
    return jsonify({"success": True, "channel": rec})


@app.route('/api/save_channel_by_url', methods=['POST'])
def api_save_channel_by_url():
    """URL 또는 @handle 또는 raw channel_id 를 받아 채널 정보 조회 후 저장.
    지원 입력 형태:
      - https://www.youtube.com/channel/UCxxxx
      - https://www.youtube.com/@HandleName  (또는 youtube.com/@HandleName)
      - https://www.youtube.com/c/CustomName
      - https://www.youtube.com/user/LegacyName
      - @HandleName
      - UCxxxxxxx (raw ID)
    """
    user_info = session.get('user_info')
    if not user_info or 'email' not in user_info:
        return jsonify({"error": "Unauthorized"}), 401
    if not subscription.is_premium(user_info['email']):
        return jsonify({"error": "PREMIUM_REQUIRED", "message": "프리미엄 사용자만 채널 저장이 가능합니다."}), 403

    data = request.get_json(silent=True) or {}
    raw = (data.get('url') or data.get('input') or '').strip()
    if not raw:
        return jsonify({"error": "MISSING_INPUT", "message": "채널 URL 또는 @handle 을 입력해주세요."}), 400

    user_email = user_info['email']
    keys_to_try = get_user_api_keys(user_email)
    if not keys_to_try:
        return jsonify({"error": "NO_API_KEY", "message": "YouTube API 키를 등록해야 이 기능을 사용할 수 있습니다."}), 403
    active_key = None
    for k in keys_to_try:
        if is_valid_api_key(k) and get_current_usage(k) < 10000:
            active_key = k
            break
    if not active_key:
        return jsonify({"error": "QUOTA_EXCEEDED", "message": "등록된 API 키 할당량이 모두 소진됐습니다."}), 429

    # 입력 파싱 — channel_id / handle / customUrl / username / video_url(→채널 추출)
    import re as _re
    channel_id = None
    handle = None
    custom_or_user = None   # /c/Foo or /user/Foo
    video_id_from_url = None  # [v5.2.1] 영상 URL 입력 시 → 그 영상의 채널을 저장

    # [v5.2.1] 영상 URL 도 허용 — 사용자가 영상 URL 을 채널 저장 칸에 그대로 넣는 경우 흔함.
    # 지원: youtube.com/watch?v=, youtu.be/, youtube.com/shorts/, /embed/, /live/
    vmatch = _re.search(
        r'(?:youtube\.com/(?:watch\?v=|shorts/|embed/|live/)|youtu\.be/)([A-Za-z0-9_-]{11})',
        raw)
    if vmatch:
        video_id_from_url = vmatch.group(1)

    if not video_id_from_url:
        # 1) youtube.com/channel/UCxxx
        m = _re.search(r'youtube\.com/channel/([A-Za-z0-9_-]{20,})', raw)
        if m:
            channel_id = m.group(1)
        else:
            # 2) youtube.com/@Handle  or  raw @Handle
            m2 = _re.search(r'(?:youtube\.com/)?@([A-Za-z0-9._-]{3,})', raw)
            if m2:
                handle = '@' + m2.group(1)
            else:
                # 3) /c/Custom or /user/Legacy
                m3 = _re.search(r'youtube\.com/(?:c|user)/([A-Za-z0-9._-]+)', raw)
                if m3:
                    custom_or_user = m3.group(1)
                else:
                    # 4) raw UCxxxxxx (24자) 또는 그냥 핸들 이름
                    if _re.fullmatch(r'UC[A-Za-z0-9_-]{22}', raw):
                        channel_id = raw
                    elif _re.fullmatch(r'[A-Za-z0-9._-]{3,}', raw):
                        # 핸들로 추정 — @ 자동 부착
                        handle = '@' + raw

    # YouTube Data API 로 channel_id 해석
    try:
        from googleapiclient.discovery import build
        yt = build('youtube', 'v3', developerKey=active_key)

        # [v5.2.1] 영상 URL 입력 → 영상 메타데이터에서 channel_id 추출
        if video_id_from_url and not channel_id:
            try:
                vresp = yt.videos().list(part='snippet', id=video_id_from_url).execute()
                vitems = vresp.get('items', [])
                if vitems:
                    channel_id = vitems[0]['snippet'].get('channelId')
            except Exception as _ve:
                print(f"[save_channel_by_url] video lookup fail: {_ve}")
            if not channel_id:
                return jsonify({
                    "error": "VIDEO_NOT_FOUND",
                    "message": "영상을 찾을 수 없거나 비공개입니다. 영상 URL을 다시 확인해주세요."
                }), 404

        if not channel_id:
            if handle:
                # handle 검색 — channels.list 의 forHandle (newer API field)
                try:
                    resp = yt.channels().list(part='id', forHandle=handle).execute()
                    items = resp.get('items', [])
                    if items:
                        channel_id = items[0]['id']
                except Exception:
                    # forHandle 미지원 환경 폴백: search.list
                    pass
            if not channel_id and (handle or custom_or_user):
                # search.list 로 핸들/커스텀URL 첫 매치 시도
                q = handle or custom_or_user
                resp = yt.search().list(part='snippet', q=q, type='channel', maxResults=1).execute()
                items = resp.get('items', [])
                if items:
                    channel_id = items[0]['snippet']['channelId']

        if not channel_id:
            return jsonify({"error": "NOT_FOUND", "message": "채널을 찾을 수 없습니다. URL/핸들을 확인해주세요."}), 404

        # 채널 상세 조회
        cresp = yt.channels().list(part='snippet,statistics', id=channel_id).execute()
        citems = cresp.get('items', [])
        if not citems:
            return jsonify({"error": "NOT_FOUND", "message": "채널 상세 조회 실패"}), 404
        c = citems[0]
        snip = c.get('snippet', {})
        stats = c.get('statistics', {})
        thumbs = snip.get('thumbnails', {})
        thumb_url = ''
        for res in ('high', 'medium', 'default'):
            if res in thumbs and thumbs[res].get('url'):
                thumb_url = thumbs[res]['url']
                break

        # 저장 (api_save_channel 의 본 로직과 동일)
        key = _channels_doc_key(user_email)
        saved_data = database.get_data('youtube_saved_channels', key) or {}
        if channel_id in saved_data:
            return jsonify({
                "success": False, "error": "DUPLICATE",
                "message": "이미 저장된 채널입니다.",
                "channel": saved_data[channel_id]
            }), 409

        import datetime
        record = {
            "channel_id": channel_id,
            "name": snip.get('title', 'Unknown Channel')[:200],
            "handle": (snip.get('customUrl') or handle or '')[:100],
            "thumbnail": thumb_url[:500],
            "subscriber_count_at_save": int(stats.get('subscriberCount', 0)) if not stats.get('hiddenSubscriberCount') else 0,
            "video_count_at_save": int(stats.get('videoCount', 0)),
            "category": (data.get('category') or '미분류').strip()[:30] or '미분류',
            "memo": (data.get('memo') or '').strip()[:500],
            "saved_at": datetime.datetime.now().isoformat(),
        }
        saved_data[channel_id] = record
        database.set_data('youtube_saved_channels', key, saved_data)
        return jsonify({"success": True, "channel": record})

    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({"error": "API_ERROR", "message": str(e)}), 500


# Synchronous topic recommendation endpoint (text-only = fast, no job queue needed)
import uuid
import threading

@app.route('/api/recommend_topics', methods=['POST'])
def recommend_topics():
    """파생 주제 추천 - 유튜브 메타데이터 기반 텍스트 분석 (동기식)"""
    user_info = session.get('user_info')
    if not user_info or 'email' not in user_info:
        return jsonify({'error': '로그인이 필요합니다.'}), 401

    if not subscription.is_premium(user_info['email']):
        return jsonify({'error': '프리미엄 플랜 전용 기능입니다.'}), 403

    data = request.get_json()
    video_url = (data or {}).get('url', '').strip()
    if not video_url:
        return jsonify({'error': '유튜브 URL을 입력해주세요.'}), 400

    import re as _re
    vid_match = _re.search(r'(?:v=|youtu\.be/|/shorts/)([A-Za-z0-9_-]{11})', video_url)
    if not vid_match:
        return jsonify({'error': '유효한 유튜브 URL이 아닙니다.'}), 400
    video_id = vid_match.group(1)

    gemini_key = get_user_gemini_key(user_info['email'])
    if not gemini_key:
        return jsonify({'error': 'Gemini API Key가 등록되지 않았습니다. 내 지갑에서 등록해주세요.'}), 400

    try:
        # Step 1: YouTube 메타데이터 가져오기
        yt_api_key = get_user_api_key(user_info['email']) or os.getenv('YOUTUBE_API_KEY') or os.getenv('ADMIN_API_KEY')
        meta = {}
        if yt_api_key:
            try:
                r = requests.get(
                    "https://www.googleapis.com/youtube/v3/videos",
                    params={'part': 'snippet,statistics', 'id': video_id, 'key': yt_api_key},
                    timeout=10
                )
                items = r.json().get('items', [])
                if items:
                    snip = items[0].get('snippet', {})
                    stats = items[0].get('statistics', {})
                    meta = {
                        'title': snip.get('title', ''),
                        'description': snip.get('description', '')[:1500],
                        'tags': ', '.join(snip.get('tags', [])[:30]),
                        'channel': snip.get('channelTitle', ''),
                        'views': stats.get('viewCount', ''),
                        'likes': stats.get('likeCount', ''),
                        'published': snip.get('publishedAt', '')[:10],
                    }
            except Exception as e_meta:
                print(f"[TopicRecommend] Metadata fetch error: {e_meta}")

        import datetime as _dt
        today_str = _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=9))).strftime('%Y년 %m월 %d일')

        meta_text = f"""오늘 날짜: {today_str}
영상 제목: {meta.get('title', '(알 수 없음)')}
채널명: {meta.get('channel', '')}
업로드일: {meta.get('published', '')}
조회수: {meta.get('views', '')} / 좋아요: {meta.get('likes', '')}
태그: {meta.get('tags', '(없음)')}
설명: {meta.get('description', '(없음)')}"""

        prompt = f"""오늘은 {today_str}입니다. 아래 유튜브 영상의 메타데이터를 분석하여, 지금 이 시점 기준으로 파생해서 만들 수 있는 창의적이고 참신한 유튜브 영상 주제 아이디어 3~5개를 추천해주세요.

{meta_text}

[필수 조건]
1. 오늘 날짜({today_str}) 기준 최신 트렌드와 화제성을 반영하여 주제를 선정할 것
2. 마크다운 특수기호(##, **, * 등)를 절대 쓰지 않고 일반 텍스트로만 작성할 것
3. 간결하고 요점만 담아 전체 분량을 짧게 유지할 것

[출력 형식]
주제 1. (클릭을 유도하는 창의적인 제목)
타겟: (예상 타겟층)
기획포인트: (간단한 추천 사유/포인트)

주제 2. ... (반복)"""

        from google import genai
        from google.genai import types as _genai_types
        client = genai.Client(api_key=gemini_key)
        search_tool = _genai_types.Tool(google_search=_genai_types.GoogleSearch())
        print(f"[TopicRecommend] Calling Gemini (with Search Grounding) for video: {video_id}")
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=[prompt],
            config=_genai_types.GenerateContentConfig(tools=[search_tool])
        )
        rec = response.text if response.text else '추천 주제를 생성하지 못했습니다.'
        print(f"[TopicRecommend] Done (grounded), length={len(rec)}")
        _increment_gemini_use(user_info['email'])
        _log_usage(
            user_info['email'], 'recommend_topics',
            video_id=video_id,
            video_title=meta.get('title', ''),
            channel=meta.get('channel', ''),
            output_length=len(rec),
        )
        return jsonify({'success': True, 'recommendation': rec})

    except Exception as e:
        err_str = str(e)
        print(f"[TopicRecommend] Error: {err_str}")
        if 'API_KEY_INVALID' in err_str or 'API key' in err_str:
            return jsonify({'error': 'Gemini API Key가 유효하지 않습니다.'}), 400
        elif 'quota' in err_str.lower() or 'RESOURCE_EXHAUSTED' in err_str:
            return jsonify({'error': 'Gemini API 할당량이 초과됐습니다. 잠시 후 다시 시도해주세요.'}), 429
        return jsonify({'error': f'분석 중 오류: {err_str[:200]}'}), 500




# API endpoint for retrieving saved videos
@app.route('/api/saved_videos', methods=['GET'])
def api_saved_videos():
    user_info = session.get('user_info')
    if not user_info or 'email' not in user_info:
        return jsonify({"error": "Unauthorized"}), 401
        
    user_email = user_info['email']
    
    # Retrieve from Firebase
    saved_data = database.get_data('youtube_saved_videos', user_email) or {}
    videos = []
    
    if saved_data:
        # Convert dict to sorted list (newest first)
        videos = list(saved_data.values())
        videos.sort(key=lambda x: x.get('saved_at', ''), reverse=True)
        
    return jsonify({"videos": videos})

# API endpoint for removing a saved video
@app.route('/api/remove_video', methods=['POST'])
def api_remove_video():
    user_info = session.get('user_info')
    if not user_info or 'email' not in user_info:
        return jsonify({"error": "Unauthorized"}), 401
        
    video_data = request.json
    if not video_data or 'video_id' not in video_data:
        return jsonify({"error": "Invalid request parameters"}), 400
        
    user_email = user_info['email']
    video_id = video_data['video_id']
    
    # Remove from Firebase
    try:
        saved_data = database.get_data('youtube_saved_videos', user_email) or {}
        if video_id in saved_data:
            del saved_data[video_id]
            database.set_data('youtube_saved_videos', user_email, saved_data)
        return jsonify({"success": True})
    except Exception as e:
        print(f"Error removing video: {e}")
        return jsonify({"error": "Failed to remove video", "details": str(e)}), 500

# API endpoint for trend keywords
@app.route('/api/trend-keywords', methods=['GET'])
def api_trend_keywords():
    region_code = request.args.get('region', 'KR')
    
    # 1. Read Cache
    import db as database
    cache_data = _safe_read_json(_TREND_CACHE_FILE_PATH)
    region_cache = cache_data.get(region_code, {})
    
    now = time.time()
    
    # Check if local cache is still valid (12 hours = 43200 seconds) AND has actual data
    is_valid = region_cache and (now - region_cache.get('timestamp', 0) < 43200) and region_cache.get('keywords')
    
    if not is_valid:
        # Check Firebase
        try:
            fb_cache = database.get_data('trend_cache', region_code) or {}
            if fb_cache and (now - fb_cache.get('timestamp', 0) < 43200) and fb_cache.get('keywords'):
                cache_data[region_code] = fb_cache
                _safe_write_json(_TREND_CACHE_FILE_PATH, cache_data)
                region_cache = fb_cache
                is_valid = True
        except Exception as e:
            print(f"[CACHE] Error reading Firebase trend cache: {e}")

    if is_valid:
        # Cache hit (has valid, non-empty data)
        return jsonify({
            "keywords": region_cache['keywords'], 
            "cached": True,
            "updated_at": region_cache.get('timestamp', 0)
        })
        
    # 2. Cache expired or missing, fetch fresh data
    user_info = session.get('user_info')
    if not user_info:
        return jsonify({"error": "Unauthorized"}), 401
        
    # We need an API key. Prefer TREND_API_KEY, fallback to admin/personal
    from quota_manager import QuotaManager
    user_email = user_info.get('email', '')
    
    available_keys = get_user_api_keys(user_email)
    keys_to_try = []
    
    # Priority 1: TREND_API_KEY (dedicated key for trend analysis)
    trend_key = os.getenv("TREND_API_KEY")
    if trend_key and is_valid_api_key(trend_key):
        keys_to_try.append(trend_key)
    
    # Priority 2: Admin key
    admin_key = os.getenv("ADMIN_API_KEY")
    if admin_key and is_valid_api_key(admin_key) and admin_key not in keys_to_try:
        if QuotaManager.check_admin_quota(user_email):
            keys_to_try.append(admin_key)
            
    for k in available_keys:
        if is_valid_api_key(k) and k not in keys_to_try:
            keys_to_try.append(k)

    if not keys_to_try:
        if os.getenv("YOUTUBE_API_KEY") and is_valid_api_key(os.getenv("YOUTUBE_API_KEY")):
            keys_to_try.append(os.getenv("YOUTUBE_API_KEY"))

    active_key = None
    is_admin_key_used = False
    
    keywords, cost = [], 0
    last_error = None
    success = False
    
    for try_key in keys_to_try:
        if try_key != admin_key and get_current_usage(try_key) >= 10000:
            continue
            
        active_key = try_key
        if try_key == admin_key:
             is_admin_key_used = True
             
        try:
             credentials = None
             if 'credentials' in session:
                  try:
                      import google.oauth2.credentials
                      credentials = google.oauth2.credentials.Credentials(**session['credentials'])
                  except: pass
                  
             keywords, cost = youtube_api.get_trending_keywords(
                  api_key=active_key, region_code=region_code, credentials=credentials
             )
             
             if cost > 0:
                  update_usage(active_key, cost)
                  if is_admin_key_used:
                       QuotaManager.increment_admin_usage(user_email, cost)
             
             success = True
             break
        except Exception as e:
             last_error = str(e)
             if "QUOTA_EXCEEDED" in last_error or "quotaExceeded" in last_error or "quota" in last_error.lower():
                  print(f"[Trends] Key Quota Exceeded. Trying next...")
                  update_usage(active_key, 10000)
                  continue
             else:
                  break
                  
    if not success:
         print(f"Error fetching trending keywords: {last_error}")
         return jsonify({"error": "Failed to fetch trending keywords", "details": last_error}), 500

    # Only cache non-empty results
    if keywords:
         cache_data[region_code] = {
              "timestamp": now,
              "keywords": keywords
         }
         _safe_write_json(_TREND_CACHE_FILE_PATH, cache_data)
         try:
              import db as database
              database.set_data('trend_cache', region_code, cache_data[region_code])
         except Exception as e:
              print(f"[CACHE] Error writing Firebase trend cache: {e}")
         
    return jsonify({"keywords": keywords, "cached": False, "updated_at": now})

# API endpoint for global shopping video discovery (cached, like trend-keywords)
@app.route('/api/shopping-trends', methods=['GET'])
def api_shopping_trends():
    region_code = request.args.get('region', 'EN')
    print(f"[Shopping] Request received, region={region_code}")
    
    user_info = session.get('user_info')
    if not user_info:
        return jsonify({"error": "Unauthorized"}), 401
    
    # 1. Check cache first (local file → Firebase)
    import db as database
    cache_data = _safe_read_json(_SHOPPING_CACHE_FILE_PATH)
    region_cache = cache_data.get(region_code, {})
    
    now = time.time()
    
    # Cache valid for 12 hours (43200 seconds) AND has actual data
    is_valid = region_cache and (now - region_cache.get('timestamp', 0) < 43200) and region_cache.get('videos')
    
    if not is_valid:
        # Check Firebase backup
        try:
            fb_cache = database.get_data('shopping_cache', region_code) or {}
            if fb_cache and (now - fb_cache.get('timestamp', 0) < 43200) and fb_cache.get('videos'):
                cache_data[region_code] = fb_cache
                _safe_write_json(_SHOPPING_CACHE_FILE_PATH, cache_data)
                region_cache = fb_cache
                is_valid = True
                print(f"[Shopping] Restored {region_code} cache from Firebase")
        except Exception as e:
            print(f"[Shopping] Error reading Firebase shopping cache: {e}")

    if is_valid:
        # Cache hit
        print(f"[Shopping] Cache hit for {region_code}: {len(region_cache.get('videos', []))} videos")
        return jsonify({
            "videos": region_cache['videos'],
            "cost": 0,
            "key_type": "캐시",
            "cached": True,
            "updated_at": region_cache.get('timestamp', 0)
        })
    
    # 2. Cache expired or missing — fetch fresh data using server key
    # Priority: TREND_API_KEY > ADMIN_API_KEY (never use user's keys)
    trend_key = os.getenv("TREND_API_KEY")
    admin_key = os.getenv("ADMIN_API_KEY")
    fallback_key = os.getenv("YOUTUBE_API_KEY")
    
    keys_to_try = []
    if trend_key and is_valid_api_key(trend_key): keys_to_try.append(("TREND_API_KEY", trend_key))
    if admin_key and is_valid_api_key(admin_key): keys_to_try.append(("ADMIN_API_KEY", admin_key))
    if fallback_key and is_valid_api_key(fallback_key): keys_to_try.append(("YOUTUBE_API_KEY", fallback_key))
    
    if not keys_to_try:
        return jsonify({
            "error": "NO_SERVER_KEY",
            "message": "서버 API 키가 설정되지 않았습니다. 곧 자동으로 데이터가 수집될 예정입니다.",
            "videos": []
        }), 503

    credentials = None
    if 'credentials' in session:
        try:
            import google.oauth2.credentials
            credentials = google.oauth2.credentials.Credentials(**session['credentials'])
        except: pass

    videos, cost = [], 0
    last_error = None
    success = False
    
    for key_label, try_key in keys_to_try:
        if get_current_usage(try_key) >= 10000:
            continue
            
        print(f"[Shopping] Cache miss for {region_code}, fetching fresh with {key_label}...")
        try:
            videos, cost = youtube_api.fetch_global_shopping_videos(
                api_key=try_key, region_code=region_code, credentials=credentials
            )
            print(f"[Shopping] Fetched {len(videos)} videos, cost={cost}")
            if cost > 0:
                update_usage(try_key, cost)
            success = True
            break
        except Exception as e:
            last_error = str(e)
            if "QUOTA_EXCEEDED" in last_error or "quotaExceeded" in last_error or "quota" in last_error.lower():
                print(f"[Shopping] {key_label} Quota Exceeded. Trying next...")
                update_usage(try_key, 10000)
                continue
            else:
                break
                
    if not success:
        print(f"[Shopping] Error fetching: {last_error}")
        return jsonify({"error": "Failed to fetch shopping trends", "details": last_error}), 500
        
    # Save to cache (local + Firebase)
    if videos:
        new_cache = {
             "timestamp": time.time(),
             "videos": videos
        }
        cache_data[region_code] = new_cache
        _safe_write_json(_SHOPPING_CACHE_FILE_PATH, cache_data)
        try:
            database.set_data('shopping_cache', region_code, new_cache)
        except Exception as e:
            print(f"[Shopping] Error writing Firebase shopping cache: {e}")
            
    return jsonify({
        "videos": videos,
        "cost": 0,
        "key_type": "서버",
        "cached": False,
        "updated_at": time.time()
    })

@app.route('/en')
def index_en():
    user_info = session.get('user_info')
    
    # If not logged in, show login page
    if not user_info:
         from flask import make_response
         resp = make_response(render_template('login_en.html'))
         resp.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
         resp.headers['Pragma'] = 'no-cache'
         resp.headers['Expires'] = '0'
         return resp

    # If logged in, show the ENGLISH analysis tool
    saved_api_key = ""
    remaining_days = 0
    plan_info = None
    if 'email' in user_info:
        saved_api_key = get_user_api_key(user_info['email'])
        remaining_days = subscription.get_remaining_days(user_info['email'])
        plan_info = subscription.get_plan_info(user_info['email'])
        
    return render_template('index_en.html', user_info=user_info, saved_api_key=saved_api_key, remaining_days=remaining_days, plan_info=plan_info)


@app.route('/manual')
def manual():
    return render_template('manual.html')

@app.route('/debug_login')
def debug_login():
    session['user_info'] = {
        'id': 'debug123',
        'email': 'kgb8905@gmail.com', # Use the admin user email to test features
        'verified_email': True,
        'name': 'Debug User',
        'given_name': 'Debug',
        'family_name': 'User',
        'picture': 'https://via.placeholder.com/150',
        'locale': 'ko'
    }
    return redirect(url_for('index'))

@app.route('/login')
def login():
    # --- Render Deployment Support: Create client_secret.json from ENV if missing ---
    if not os.path.exists(CLIENT_SECRETS_FILE):
        client_secret_env = os.getenv("CLIENT_SECRET_JSON")
        if client_secret_env:
            try:
                # If it's a string representation of JSON, write it to file
                with open(CLIENT_SECRETS_FILE, "w", encoding="utf-8") as f:
                    f.write(client_secret_env)
                print(f"[INFO] Created {CLIENT_SECRETS_FILE} from environment variable.")
            except Exception as e:
                print(f"[ERROR] Failed to create client_secret.json from env: {e}")

    if not os.path.exists(CLIENT_SECRETS_FILE):
        return "client_secret.json 파일이 없습니다. 서버 관리자에게 문의하세요.", 500
        
    flow = google_auth_oauthlib.flow.Flow.from_client_secrets_file(
        CLIENT_SECRETS_FILE, scopes=SCOPES)
    flow.redirect_uri = f"https://{request.host}/oauth2callback"
    authorization_url, state = flow.authorization_url(
        access_type='offline',
        include_granted_scopes='true')
    session['state'] = state
    session['code_verifier'] = flow.code_verifier
    return redirect(authorization_url)

@app.route('/oauth2callback')
def oauth2callback():
    state = session['state']
    flow = google_auth_oauthlib.flow.Flow.from_client_secrets_file(
        CLIENT_SECRETS_FILE, scopes=SCOPES, state=state)
    flow.redirect_uri = f"https://{request.host}/oauth2callback"
    flow.code_verifier = session.get('code_verifier')

    authorization_response = request.url.replace('http://', 'https://', 1)
    try:
        flow.fetch_token(authorization_response=authorization_response)
    except Exception as e:
        return f"로그인 에러: {e}", 500

    credentials = flow.credentials
    session['credentials'] = credentials_to_dict(credentials)
    
    # Fetch User Info
    try:
        resp = requests.get(
            "https://www.googleapis.com/oauth2/v1/userinfo", 
            headers={"Authorization": f"Bearer {credentials.token}"}
        )
        if resp.status_code == 200:
            session['user_info'] = resp.json()

            # --- Single Session Lock ---
            # Generate unique session token and store in Firebase
            user_email = session['user_info'].get('email', '')

            # [v5.0.9 / bugfix 2026-05-06] 같은 이메일로 이미 일반회원가입한 사람이면 거절.
            # 한 이메일에 로그인 방식 1개만 — 중복 가입 방지.
            if user_email:
                try:
                    email_doc_key = 'email_' + user_email.lower().replace('.', '_dot_').replace('@', '_at_')
                    _em_doc = database.get_data('email_users', email_doc_key)
                    # 구글 로그인 허용 여부 판단:
                    #   1순위 (명시): login_providers 가 비어있지 않으면 그게 source of truth.
                    #                'google' 들어있으면 허용, 없으면 차단.
                    #   2순위 (백필): login_providers 비어있을 때 timeline 으로 판단.
                    #                subscription 이 email_users 보다 먼저 생성됐으면 Case C → 허용.
                    _allow_google = True
                    if _em_doc:
                        _allow_google = False  # default: 일반 가입자면 구글 차단
                        try:
                            _sub_all = subscription.load_data()
                            _sub_rec = _sub_all.get(user_email.lower().strip(), {})
                            _explicit = _sub_rec.get('login_providers') or []
                            if _explicit:
                                # 명시 박혀있으면 그게 정답
                                _allow_google = ('google' in _explicit)
                            else:
                                # 백필: 타임라인으로 Case C 판단
                                _sub_created = (_sub_rec.get('created_at') or '')[:10]
                                _em_created = (_em_doc.get('created_at') or '')[:10]
                                if _sub_created and _em_created and _sub_created < _em_created:
                                    _allow_google = True
                        except Exception:
                            pass
                    if _em_doc and not _allow_google:
                        # 일반 전용 가입자 → 구글 로그인 거부
                        session.clear()
                        return ("""<!DOCTYPE html><html lang="ko"><head><meta charset="UTF-8">
<title>로그인 차단 - TubeUp</title>
<style>body{background:#09090b;color:#fff;font-family:sans-serif;display:flex;align-items:center;justify-content:center;height:100vh;margin:0;text-align:center}
.box{max-width:480px;padding:2rem;background:#111;border:1px solid #333;border-radius:1rem}
h1{color:#f87171;margin-bottom:1rem}p{color:#a1a1aa;line-height:1.6}
a{display:inline-block;margin-top:1.5rem;background:linear-gradient(135deg,#FF0000,#ff6b35);color:#fff;padding:.75rem 1.5rem;border-radius:.5rem;text-decoration:none;font-weight:600}
</style></head><body><div class="box">
<h1>⚠️ 로그인 방식이 다릅니다</h1>
<p>이 이메일은 이미 <strong>이메일/비밀번호 회원가입</strong>으로 등록되어 있습니다.<br>
하나의 이메일은 한 가지 로그인 방식만 사용할 수 있어요.</p>
<p style="margin-top:1rem">아래 버튼을 눌러 일반 로그인으로 들어와 주세요.</p>
<a href="/">로그인 페이지로 이동</a>
</div></body></html>""", 403)
                except Exception as e:
                    print(f"[oauth2callback] dup-check error for {user_email}: {e}")

            if user_email:
                session_token = str(uuid.uuid4())
                session['session_token'] = session_token
                try:
                    database.set_data('active_sessions', user_email.replace('.', '_dot_'), {
                        'token': session_token,
                        'login_time': datetime.now(timezone.utc).isoformat(),
                        'ip': request.remote_addr or 'unknown',
                        'user_agent': request.headers.get('User-Agent', 'unknown')[:100]
                    })
                    print(f"[SESSION] New session for {user_email}: {session_token[:8]}...")
                except Exception as e:
                    print(f"[SESSION] Error storing session token: {e}")
                # [v5.0.9] 구글 로그인 표기
                subscription.record_login(user_email, provider='google')
    except Exception as e:
        print(f"Error fetching user info: {e}")

    return redirect(url_for('index'))

@app.route('/logout')
def logout():
    # Clear Firebase session token before clearing session
    user_info = session.get('user_info')
    if user_info:
        user_email = user_info.get('email', '')
        if user_email:
            try:
                database.delete_data('active_sessions', user_email.replace('.', '_dot_'))
                _session_cache.pop(user_email, None)
                print(f"[SESSION] Cleared session for {user_email}")
            except Exception as e:
                print(f"[SESSION] Error clearing session: {e}")
    session.clear()
    return redirect(url_for('index'))


def send_verification_email(to_email, code):
    """지정된 이메일로 6자리 인증 코드를 발송합니다. (Resend API 사용)"""
    import urllib.request
    import json as _json

    resend_api_key = os.getenv("RESEND_API_KEY")
    if not resend_api_key:
        print("[EmailSignup] RESEND_API_KEY가 설정되지 않았습니다.")
        return False

    body_text = f"""안녕하세요,
TubeUp 서비스 회원가입 인증 코드입니다.

인증 코드 : {code}

이 코드는 10분 동안만 유효합니다.
해당 숫자를 복사하여 인증 화면에 입력해주세요.

감사합니다.
"""
    payload = _json.dumps({
        "from": "TubeUp <noreply@tubeup.kr>",
        "to": [to_email],
        "subject": "[TubeUp] 회원가입 인증 코드 안내",
        "text": body_text
    }).encode("utf-8")

    try:
        req = urllib.request.Request(
            "https://api.resend.com/emails",
            data=payload,
            headers={
                "Authorization": f"Bearer {resend_api_key}",
                "Content-Type": "application/json",
                "User-Agent": "Mozilla/5.0 (compatible; TubeUp/1.0)"
            },
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            result = _json.loads(resp.read().decode())
            print(f"[EmailSignup] Resend 발송 성공: id={result.get('id')}, to={to_email}")
            return True
    except urllib.error.HTTPError as e:
        body = e.read().decode('utf-8', errors='replace')
        print(f"[EmailSignup] Resend HTTP {e.code} 에러: {body}")
        return False
    except Exception as e:
        print(f"[EmailSignup] Resend 발송 실패: {e}")
        return False

# ─── 이메일 회원가입 / 로그인 ──────────────────────────────────────────────
@app.route('/email_signup', methods=['GET', 'POST'])
def email_signup():
    """이메일/비밀번호로 회원가입. 1단계: 인증 번호 발송 및 임시 저장"""
    if request.method == 'GET':
        from flask import make_response
        resp = make_response(render_template('login.html', show_signup=True))
        resp.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        resp.headers['Pragma'] = 'no-cache'
        resp.headers['Expires'] = '0'
        return resp

    import hashlib
    import random
    data = request.get_json(silent=True) or {}
    email = data.get('email', '').strip().lower()
    password = data.get('password', '').strip()
    name = data.get('name', '').strip() or email.split('@')[0]

    if not email or not password:
        return jsonify({'success': False, 'error': '이메일과 비밀번호를 입력해주세요.'})
    if len(password) < 6:
        return jsonify({'success': False, 'error': '비밀번호는 6자 이상이어야 합니다.'})

    doc_key = 'email_' + email.replace('.', '_dot_').replace('@', '_at_')

    # 이미 가입된 사용자인지 확인
    existing = database.get_data('email_users', doc_key)
    if existing:
        return jsonify({'success': False, 'error': '이미 가입된 이메일입니다. 로그인해주세요.'})

    # [v5.0.9 / bugfix 2026-05-06] 같은 이메일로 이미 구글 로그인 가입자가 있는지 확인.
    # cddmh11 사고: 구글 결제 → 환불 → 즉시 일반가입 → race로 plan='creator' 굳음.
    # 한 이메일에 두 종류 로그인 계정이 동시 존재하지 않게 차단.
    # 판별: subscription_data 에 기존 활동 기록이 있고, login_providers 에 'google' 이 있거나
    #      (legacy 백필) login_providers 가 비어있어도 last_login/premium_since 가 있으면 → 구글 가입자로 간주.
    try:
        sub_all = subscription.load_data()
        existing_sub = sub_all.get(email)
        if existing_sub:
            providers = existing_sub.get('login_providers') or []
            has_google = ('google' in providers)
            # 백필: providers 기록 전 가입자라도 활동 흔적 + email_users 없음 → 구글 가입자로 추정
            legacy_google = (
                not providers
                and not existing
                and (existing_sub.get('last_login') or existing_sub.get('premium_since'))
            )
            if has_google or legacy_google:
                return jsonify({
                    'success': False,
                    'error': '이미 구글 계정으로 가입된 이메일입니다. 구글로 로그인해 주세요.'
                })
    except Exception as e:
        print(f"[EmailSignup] dup-check error for {email}: {e}")

    # 6자리 랜덤 코드 생성
    code = f"{random.randint(0, 999999):06d}"
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=5)

    # 임시 DB(verification_codes)에 저장
    pw_hash = hashlib.sha256(password.encode()).hexdigest()
    verify_key = 'verify_' + email.replace('.', '_dot_').replace('@', '_at_')
    database.set_data('verification_codes', verify_key, {
        'email': email,
        'name': name,
        'pw_hash': pw_hash,
        'code': code,
        'expires_at': expires_at.isoformat()
    })

    # 이메일 발송
    sent = send_verification_email(email, code)
    if not sent:
        return jsonify({'success': False, 'error': '인증 이메일 발송에 실패했습니다. 관리자에게 문의하세요.'})
        
    print(f"[EmailSignup] 발송된 코드 [{email}]: {code}")    
    return jsonify({'success': True, 'message': '인증 코드가 이메일로 발송되었습니다.', 'require_verification': True})


@app.route('/email_verify', methods=['POST'])
def email_verify():
    """발송된 6자리 인증 코드를 확인하고 최종 회원가입 및 로그인 처리"""
    data = request.get_json(silent=True) or {}
    email = data.get('email', '').strip().lower()
    input_code = data.get('code', '').strip()
    
    if not email or not input_code:
        return jsonify({'success': False, 'error': '이메일 또는 코드가 누락되었습니다.'})
        
    verify_key = 'verify_' + email.replace('.', '_dot_').replace('@', '_at_')
    verify_data = database.get_data('verification_codes', verify_key)
    
    if not verify_data:
        return jsonify({'success': False, 'error': '인증 요청 내역이 없습니다. 처음부터 다시 진행해주세요.'})
        
    # 만료 시간(5분) 체크
    expires_at = datetime.fromisoformat(verify_data.get('expires_at'))
    if datetime.now(timezone.utc) > expires_at:
        return jsonify({'success': False, 'error': '인증 시간이 만료되었습니다. 처음부터 다시 진행해주세요.'})
        
    if verify_data.get('code') != input_code:
        return jsonify({'success': False, 'error': '인증 번호가 올바르지 않습니다.'})
        
    # 인증 성공 -> email_users DB에 최종 저장
    doc_key = 'email_' + email.replace('.', '_dot_').replace('@', '_at_')
    database.set_data('email_users', doc_key, {
        'email': verify_data.get('email'),
        'name': verify_data.get('name'),
        'pw_hash': verify_data.get('pw_hash'),
        'created_at': datetime.now(timezone.utc).isoformat(),
        'email_verified': True
    })
    
    # 임시 인증 정보 삭제
    database.delete_data('verification_codes', verify_key)
    print(f"[EmailSignup] 최종 가입 완료: {email}")
    
    # ── 자동 로그인 처리 (email_login 처럼) ──
    user_info = {
        'id': doc_key,
        'email': verify_data.get('email'),
        'name': verify_data.get('name'),
        'picture': None
    }
    import uuid
    import time
    session_token = str(uuid.uuid4())
    session.clear()
    session['user_info'] = user_info
    session['session_token'] = session_token
    session['logged_in_at'] = time.time()
    try:
        active_session_data = {
            'email': user_info['email'],
            'token': session_token,
            'user_agent': request.headers.get('User-Agent', ''),
            'ip': request.remote_addr,
            'last_active': datetime.now(timezone.utc).isoformat()
        }
        database.set_data('active_sessions', user_info['email'].replace('.', '_dot_'), active_session_data)
        _session_cache[user_info['email']] = {'token': session_token, 'expires': time.time() + _SESSION_CACHE_TTL}
    except Exception as e:
        print(f"[SESSION] ERROR: Failed to save active session to Firebase: {e}")
        return jsonify({'success': False, 'error': '세션 초기화 실패'})
    subscription.record_login(user_info['email'], provider='email')
    return jsonify({'success': True, 'message': '인증이 완료되어 자동으로 로그인되었습니다.'})


# ─── 비밀번호 재설정 (일반 가입자 전용) ──────────────────────────────────────
# [v5.1.0] 일반(이메일/비번) 가입자가 비밀번호 잊었을 때 재설정.
# 흐름: /email_password_reset (이메일 입력 → 코드 발송)
#       → /email_password_reset_verify (코드 + 새 비밀번호)
# 보안:
#   - email_users 에 doc 없으면 거절 (구글 가입자는 비번 자체가 없음)
#   - 5분 만료 6자리 코드 (signup 과 동일 정책)
#   - verification_codes 컬렉션 재사용, key prefix 'pwreset_' 로 signup 과 분리
def send_password_reset_email(to_email, code):
    """비밀번호 재설정 6자리 코드 발송 (Resend API)."""
    import urllib.request
    import json as _json

    resend_api_key = os.getenv("RESEND_API_KEY")
    if not resend_api_key:
        print("[PasswordReset] RESEND_API_KEY가 설정되지 않았습니다.")
        return False

    body_text = f"""안녕하세요,
TubeUp 비밀번호 재설정 인증 코드입니다.

인증 코드 : {code}

이 코드는 5분 동안만 유효합니다.
해당 숫자를 복사하여 비밀번호 재설정 화면에 입력해주세요.

본인이 요청하지 않으셨다면 이 메일을 무시하셔도 됩니다.

감사합니다.
"""
    payload = _json.dumps({
        "from": "TubeUp <noreply@tubeup.kr>",
        "to": [to_email],
        "subject": "[TubeUp] 비밀번호 재설정 인증 코드",
        "text": body_text
    }).encode("utf-8")

    try:
        req = urllib.request.Request(
            "https://api.resend.com/emails",
            data=payload,
            headers={
                "Authorization": f"Bearer {resend_api_key}",
                "Content-Type": "application/json",
                "User-Agent": "Mozilla/5.0 (compatible; TubeUp/1.0)"
            },
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            result = _json.loads(resp.read().decode())
            print(f"[PasswordReset] Resend 발송 성공: id={result.get('id')}, to={to_email}")
            return True
    except urllib.error.HTTPError as e:
        body = e.read().decode('utf-8', errors='replace')
        print(f"[PasswordReset] Resend HTTP {e.code} 에러: {body}")
        return False
    except Exception as e:
        print(f"[PasswordReset] Resend 발송 실패: {e}")
        return False


@app.route('/email_password_reset', methods=['POST'])
def email_password_reset():
    """비밀번호 재설정 1단계 — 이메일 입력 받고 인증 코드 발송."""
    import random
    data = request.get_json(silent=True) or {}
    email = data.get('email', '').strip().lower()

    if not email:
        return jsonify({'success': False, 'error': '이메일을 입력해주세요.'})

    # 일반 가입자(email_users 에 doc 있음) 만 가능. 구글 가입자는 비번이 없음.
    doc_key = 'email_' + email.replace('.', '_dot_').replace('@', '_at_')
    user_data = database.get_data('email_users', doc_key)
    if not user_data:
        # 보안: 가입 여부 자체를 노출하지 않으려면 항상 success 응답하는 패턴도 있으나,
        # 본 서비스는 구글 가입자에게 적절한 안내가 더 중요 → 명시적 메시지 제공
        # 추가로 구글 가입자인지도 확인해서 안내
        try:
            sub_all = subscription.load_data()
            existing_sub = sub_all.get(email)
            if existing_sub:
                providers = existing_sub.get('login_providers') or []
                if 'google' in providers or (not providers and (existing_sub.get('last_login') or existing_sub.get('premium_since'))):
                    return jsonify({
                        'success': False,
                        'error': '이 이메일은 구글 계정으로 가입되었습니다. 구글로 로그인해 주세요.'
                    })
        except Exception:
            pass
        return jsonify({'success': False, 'error': '가입되지 않은 이메일입니다.'})

    # 6자리 코드 생성 + 5분 만료 + verification_codes 에 저장
    code = f"{random.randint(0, 999999):06d}"
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=5)
    reset_key = 'pwreset_' + email.replace('.', '_dot_').replace('@', '_at_')
    database.set_data('verification_codes', reset_key, {
        'email': email,
        'code': code,
        'expires_at': expires_at.isoformat(),
        'purpose': 'password_reset'
    })

    sent = send_password_reset_email(email, code)
    if not sent:
        return jsonify({'success': False, 'error': '인증 이메일 발송에 실패했습니다. 잠시 후 다시 시도해 주세요.'})

    print(f"[PasswordReset] 발송된 코드 [{email}]: {code}")
    return jsonify({'success': True, 'message': '인증 코드가 이메일로 발송되었습니다.'})


@app.route('/email_password_reset_verify', methods=['POST'])
def email_password_reset_verify():
    """비밀번호 재설정 2단계 — 인증코드 + 새 비밀번호 검증 후 pw_hash 갱신."""
    import hashlib
    data = request.get_json(silent=True) or {}
    email = data.get('email', '').strip().lower()
    input_code = data.get('code', '').strip()
    new_password = data.get('password', '').strip()

    if not email or not input_code or not new_password:
        return jsonify({'success': False, 'error': '이메일, 인증코드, 새 비밀번호를 모두 입력해주세요.'})
    if len(new_password) < 6:
        return jsonify({'success': False, 'error': '비밀번호는 6자 이상이어야 합니다.'})

    reset_key = 'pwreset_' + email.replace('.', '_dot_').replace('@', '_at_')
    reset_data = database.get_data('verification_codes', reset_key)
    if not reset_data:
        return jsonify({'success': False, 'error': '인증 요청 내역이 없습니다. 처음부터 다시 진행해주세요.'})

    # 만료 체크
    try:
        expires_at = datetime.fromisoformat(reset_data.get('expires_at'))
    except Exception:
        return jsonify({'success': False, 'error': '인증 데이터가 손상되었습니다. 처음부터 다시 진행해주세요.'})
    if datetime.now(timezone.utc) > expires_at:
        return jsonify({'success': False, 'error': '인증 시간이 만료되었습니다. 처음부터 다시 진행해주세요.'})
    if reset_data.get('code') != input_code:
        return jsonify({'success': False, 'error': '인증 번호가 올바르지 않습니다.'})

    # email_users doc 갱신 (pw_hash 만 교체)
    doc_key = 'email_' + email.replace('.', '_dot_').replace('@', '_at_')
    user_data = database.get_data('email_users', doc_key)
    if not user_data:
        return jsonify({'success': False, 'error': '가입 정보를 찾을 수 없습니다.'})
    user_data['pw_hash'] = hashlib.sha256(new_password.encode()).hexdigest()
    user_data['pw_reset_at'] = datetime.now(timezone.utc).isoformat()
    database.set_data('email_users', doc_key, user_data)

    # 임시 코드 삭제
    database.delete_data('verification_codes', reset_key)

    # 보안: 비밀번호 변경 시 기존 활성 세션 무효화 (다른 기기에서 자동 로그아웃)
    try:
        database.delete_data('active_sessions', email.replace('.', '_dot_'))
        _session_cache.pop(email, None)
        print(f"[PasswordReset] active_sessions 삭제 완료: {email}")
    except Exception as e:
        print(f"[PasswordReset] active_sessions 삭제 실패 (무시): {e}")

    print(f"[PasswordReset] 비밀번호 재설정 완료: {email}")
    return jsonify({'success': True, 'message': '비밀번호가 재설정되었습니다. 새 비밀번호로 로그인해 주세요.'})


@app.route('/email_login', methods=['POST'])
def email_login():
    """이메일/비밀번호 로그인. Google OAuth와 동일한 세션 구조 사용."""
    import hashlib
    data = request.get_json(silent=True) or {}
    email = data.get('email', '').strip().lower()
    password = data.get('password', '').strip()

    if not email or not password:
        return jsonify({'success': False, 'error': '이메일과 비밀번호를 입력해주세요.'})

    doc_key = 'email_' + email.replace('.', '_dot_').replace('@', '_at_')
    user_data = database.get_data('email_users', doc_key)
    if not user_data:
        return jsonify({'success': False, 'error': '가입되지 않은 이메일입니다.'})

    pw_hash = hashlib.sha256(password.encode()).hexdigest()
    if user_data.get('pw_hash') != pw_hash:
        return jsonify({'success': False, 'error': '비밀번호가 틀렸습니다.'})

    user_info = {
        'id': doc_key,
        'email': email,
        'verified_email': True,
        'name': user_data.get('name', email.split('@')[0]),
        'given_name': user_data.get('name', ''),
        'family_name': '',
        'picture': f'https://ui-avatars.com/api/?name={user_data.get("name", "U")}&background=e53e3e&color=fff',
        'locale': 'ko',
        'login_type': 'email',
    }
    session['user_info'] = user_info

    # 세션 토큰 발급 (단일 세션 잠금 동일하게 적용)
    session_token = str(uuid.uuid4())
    session['session_token'] = session_token
    try:
        database.set_data('active_sessions', email.replace('.', '_dot_'), {
            'token': session_token,
            'login_time': datetime.now(timezone.utc).isoformat(),
            'ip': request.remote_addr or 'unknown',
            'user_agent': request.headers.get('User-Agent', 'unknown')[:100],
        })
        print(f"[EmailLogin] Login: {email}, token={session_token[:8]}...")
    except Exception as e:
        print(f"[EmailLogin] Session store error: {e}")
    # [v5.0.9] 일반 로그인 표기
    subscription.record_login(email, provider='email')
    return jsonify({'success': True, 'redirect': '/'})


# --- SEO: robots.txt & sitemap.xml ---
@app.route('/robots.txt')
def robots_txt():
    return send_from_directory('static', 'robots.txt', mimetype='text/plain')

@app.route('/sitemap.xml')
def sitemap_xml():
    return send_from_directory('static', 'sitemap.xml', mimetype='application/xml')

# --- Legal Pages ---
@app.route('/privacy')
def privacy():
    return render_template('privacy.html')

@app.route('/terms')
def terms():
    return render_template('terms.html')

# --- Pricing & Payment Routes ---
@app.route('/pricing')
def pricing():
    user_info = session.get('user_info')
    if not user_info:
        return redirect(url_for('index'))
    email = user_info.get('email', '')
    user_name = user_info.get('name', '')
    # [v4.9.8] 만료된 구독 즉시 처리 — pricing 페이지 진입 시 plan='creator' 잔존 방지
    subscription.expire_trial_if_needed(email)
    subscription.expire_subscription_if_needed(email)
    plan_info = subscription.get_plan_info(email)
    # [v5.1.3] 옛 가격 화이트리스트 사용자는 /pricing 화면도 옛 가격으로 표시.
    #   화면 가격과 결제 가격이 달라지면 사용자 혼란 → 화면부터 옛 가격으로 통일.
    #   /billing/activate 결제 흐름도 같은 화이트리스트 기준으로 옛 가격 청구.
    _legacy_priced = subscription.is_legacy_priced(email)
    _plan_prices_view = (
        subscription.LEGACY_PLAN_PRICES if _legacy_priced else subscription.PLAN_PRICES
    )
    resp = render_template('pricing.html',
                           current_plan=plan_info['plan'],
                           current_plan_type=plan_info.get('plan_type'),
                           # [v4.9.8] 베타/무료체험 creator는 결제 가능하도록 실결제 여부 전달
                           has_payment_method=plan_info.get('has_payment_method', False),
                           gifted=plan_info.get('gifted', False),
                           # [v4.9.9] 3일 무료체험 진행 중이면 결제 버튼 활성화
                           is_in_trial=plan_info.get('is_in_trial', False),
                           portone_store_id=PORTONE_STORE_ID,
                           portone_channel_key=PORTONE_CHANNEL_KEY,
                           portone_channel_key_toss=PORTONE_CHANNEL_KEY_TOSS,
                           portone_channel_key_paypal=PORTONE_CHANNEL_KEY_PAYPAL,
                           plan_prices_usd=subscription.PLAN_PRICES_USD,
                           plan_list_prices_usd=subscription.PLAN_LIST_PRICES_USD,
                           user_email=email,
                           user_name=user_name,
                           plan_prices=_plan_prices_view,
                           plan_names=subscription.PLAN_NAMES,
                           plan_list_prices=subscription.PLAN_LIST_PRICES,
                           # [v4.7.0] PayPal Subscriptions API 직접 연동 (포트원 RT 우회)
                           paypal_client_id=paypal_subscription.PAYPAL_CLIENT_ID,
                           paypal_plan_id_premium=paypal_subscription.plan_id_for('premium_monthly'),
                           paypal_plan_id_creator=paypal_subscription.plan_id_for('creator_monthly'))
    from flask import make_response as _mr
    r = _mr(resp)
    r.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    r.headers['Pragma'] = 'no-cache'
    r.headers['Expires'] = '0'
    return r

@app.route('/payment/success')
def payment_success():
    """Handle PortOne payment success callback."""
    user_info = session.get('user_info')
    if not user_info:
        return redirect(url_for('index'))
    
    payment_id = request.args.get('paymentId')
    order_id = request.args.get('orderId')
    amount = request.args.get('amount')
    
    if not all([payment_id, order_id, amount]):
        return "결제 정보가 올바르지 않습니다.", 400
    
    # Verify payment with PortOne V2 API
    try:
        headers = {
            "Authorization": f"PortOne {PORTONE_API_SECRET}",
            "Content-Type": "application/json",
        }
        
        # 1. Verify Payment by querying PortOne
        resp = requests.get(
            f"https://api.portone.io/payments/{payment_id}",
            headers=headers
        )
        
        if resp.status_code == 200:
            payment_data = resp.json()
            
            # Check payment status is PAID
            if payment_data.get('status') != 'PAID':
                return f"결제가 완료되지 않았습니다. 상태: {payment_data.get('status')}", 400
            
            email = user_info.get('email', '')
            
            # 2. Check for Refund (Upgrade Scenario)
            if int(amount) >= 89000:
                refund_info = subscription.get_refund_info(email)
                if refund_info:
                    print(f"Refund Needed: {refund_info}")
                    try:
                        cancel_payload = {
                            "reason": "연간 플랜 업그레이드로 인한 부분 환불",
                            "amount": refund_info['refund_amount']
                        }
                        old_payment_id = refund_info.get('payment_key', '')
                        cancel_resp = requests.post(
                            f"https://api.portone.io/payments/{old_payment_id}/cancel",
                            json=cancel_payload,
                            headers=headers
                        )
                        if cancel_resp.status_code == 200:
                            print("Refund Successful")
                        else:
                            print(f"Refund Failed: {cancel_resp.text}")
                    except Exception as e:
                        print(f"Refund Error: {e}")

            # 3. Activate Premium (Saves payment id)
            subscription.activate_premium(email, order_id, amount, payment_id)
            return redirect(url_for('index'))
        else:
            error_data = resp.json()
            return f"결제 확인 실패: {error_data.get('message', '알 수 없는 오류')}", 400
    except Exception as e:
        import traceback
        error_traceback = traceback.format_exc()
        print(f"Payment verification error: {e}")
        print(error_traceback)
        return f"결제 처리 중 오류: {str(e)}<br><pre>{error_traceback}</pre>", 500

# ═══════════ 토스페이먼츠 결제 콜백 (카드사 심사용) ═══════════
@app.route('/billing/toss-success')
def toss_payment_success():
    """토스페이먼츠 결제 성공 콜백 (레거시 - 단건결제 때 사용, 현재는 정기결제로 전환)"""
    payment_key = request.args.get('paymentKey', '')
    order_id = request.args.get('orderId', '')
    amount = request.args.get('amount', '')
    print(f"[TOSS-LEGACY] Payment Success - paymentKey={payment_key}, orderId={order_id}, amount={amount}")
    return f"""<!DOCTYPE html>
<html><head><meta charset="UTF-8"><title>결제 완료</title>
<style>body{{font-family:'Inter',sans-serif;background:#0f1117;color:#fff;display:flex;align-items:center;justify-content:center;height:100vh;margin:0}}
.box{{text-align:center;background:#1e2130;border:1px solid #2d3348;border-radius:16px;padding:40px;max-width:400px}}
h2{{margin:0 0 12px;font-size:24px}} p{{color:#8892a8;font-size:14px;margin:8px 0}}
a{{display:inline-block;margin-top:20px;padding:12px 32px;background:#e53e3e;color:#fff;border-radius:10px;text-decoration:none;font-weight:600}}</style></head>
<body><div class="box"><h2>✅ 결제가 완료되었습니다</h2>
<p>주문번호: {order_id}</p><p>결제금액: {amount}원</p>
<a href="/">메인으로 돌아가기</a></div></body></html>"""

@app.route('/billing/toss-fail')
def toss_payment_fail():
    """토스페이먼츠 결제 실패 콜백 (레거시 - 단건결제 때 사용)"""
    code = request.args.get('code', '')
    message = request.args.get('message', '')
    print(f"[TOSS-LEGACY] Payment Failed - code={code}, message={message}")
    return f"""<!DOCTYPE html>
<html><head><meta charset="UTF-8"><title>결제 실패</title>
<style>body{{font-family:'Inter',sans-serif;background:#0f1117;color:#fff;display:flex;align-items:center;justify-content:center;height:100vh;margin:0}}
.box{{text-align:center;background:#1e2130;border:1px solid #2d3348;border-radius:16px;padding:40px;max-width:400px}}
h2{{margin:0 0 12px;font-size:24px}} p{{color:#8892a8;font-size:14px;margin:8px 0}}
a{{display:inline-block;margin-top:20px;padding:12px 32px;background:#e53e3e;color:#fff;border-radius:10px;text-decoration:none;font-weight:600}}</style></head>
<body><div class="box"><h2>❌ 결제에 실패했습니다</h2>
<p>에러 코드: {code}</p><p>{message}</p>
<a href="/pricing">다시 시도하기</a></div></body></html>"""

@app.route('/billing/activate', methods=['POST'])
def billing_activate():
    """Handle PortOne billing key activation: receive billing key from frontend, charge first payment, activate premium."""
    user_info = session.get('user_info')
    if not user_info:
        return jsonify({"error": "로그인이 필요합니다."}), 401
    
    data = request.json
    billing_key = data.get('billingKey')
    customer_key = data.get('customerKey', '')
    plan_type = data.get('planType', 'premium_monthly')
    currency = data.get('currency', 'KRW')  # [v4.6.0] PayPal=USD, KCP/토스=KRW

    if not billing_key:
        return jsonify({"error": "빌링키가 없습니다."}), 400

    email = user_info.get('email', '')

    try:
        headers = {
            "Authorization": f"PortOne {PORTONE_API_SECRET}",
            "Content-Type": "application/json",
        }

        # Plan configuration — subscription.py SSOT 사용 (월간 전용)
        # [v4.6.0] PayPal(USD) vs KCP/토스(KRW) 분기
        # [v5.1.3] KRW 결제이고 옛 가격 화이트리스트면 LEGACY_PLAN_PRICES 사용.
        #   화면 가격과 청구 가격 일관성 유지 + last_payment_amount 자동 락(9900/19900)
        #   → 다음달부터는 일반 그랜드파더링과 동일하게 작동. (USD/PayPal은 옛 Plan ID
        #    사용을 위한 별도 처리가 필요하므로 현재는 KRW 결제만 화이트리스트 적용.)
        if currency == 'USD':
            amount = subscription.PLAN_PRICES_USD.get(plan_type, subscription.PLAN_PRICES_USD['premium_monthly'])
        elif subscription.is_legacy_priced(email):
            amount = subscription.LEGACY_PLAN_PRICES.get(plan_type, subscription.LEGACY_PLAN_PRICES['premium_monthly'])
        else:
            amount = subscription.PLAN_PRICES.get(plan_type, subscription.PLAN_PRICES['premium_monthly'])
        order_name = subscription.PLAN_NAMES.get(plan_type, '튜브업 월간 정기결제')
        # KCP 주문번호: 영문+숫자만 허용 (언더스코어 등 특수문자 불가), 최대 40자
        email_prefix = ''.join(c for c in email.split('@')[0] if c.isalnum())[:10]
        plan_code = 'PRM' if plan_type.startswith('premium') else 'CRT'
        payment_id = f"SUB{plan_code}{int(time.time())}{email_prefix}"[:40]
        
        # Determine the actual plan tier (월간 전용)
        if plan_type.startswith('creator'):
            actual_plan = 'creator'
        else:
            actual_plan = 'premium'
        actual_interval = 'monthly'
        
        _debug_trace(f"Billing Key received for {email}: {billing_key[:8]}...")
        
        # Charge First Payment using Billing Key via PortOne V2 API
        charge_payload = {
            "billingKey": billing_key,
            "orderName": order_name,
            "customer": {
                "email": email,
            },
            "amount": {
                "total": amount,
            },
            "currency": currency,  # [v4.6.0] PayPal=USD, KCP/토스=KRW
        }
        
        charge_resp = requests.post(
            f"https://api.portone.io/payments/{payment_id}/billing-key",
            json=charge_payload,
            headers=headers
        )
        
        if charge_resp.status_code == 200:
            charge_data = charge_resp.json()
            payment_key = charge_data.get('payment', {}).get('pgTxId', payment_id)
            
            # ── Refund previous plan if upgrading tiers ──
            try:
                refund_info = subscription.get_refund_info(email, upgrade_to_tier=actual_plan)
                if refund_info and refund_info['refund_amount'] > 0:
                    old_payment_id = refund_info.get('payment_key', '')
                    cancel_payload = {
                        "reason": f"{refund_info['from_plan']} → {actual_plan} 업그레이드로 인한 부분 환불 (잔여 {refund_info['remaining_days']}일)",
                        "amount": refund_info['refund_amount']
                    }
                    cancel_resp = requests.post(
                        f"https://api.portone.io/payments/{old_payment_id}/cancel",
                        json=cancel_payload,
                        headers=headers
                    )
                    if cancel_resp.status_code == 200:
                        print(f"[UPGRADE REFUND] {email}: {refund_info['from_plan']}→{actual_plan}, refunded {refund_info['refund_amount']}원 ({refund_info['remaining_days']}일 잔여)")
                    else:
                        print(f"[UPGRADE REFUND] Failed: {cancel_resp.text}")
            except Exception as e:
                print(f"[UPGRADE REFUND] Error: {e}")
            
            # Activate plan with Billing Key stored
            subscription.activate_premium_billing(
                email=email,
                order_id=payment_id,
                amount=amount,
                payment_key=payment_key,
                billing_key=billing_key,
                customer_key=customer_key,
                plan_type=actual_interval,
                plan_tier=actual_plan,
                currency=currency,  # [v4.6.0] PayPal=USD, KCP/토스=KRW
            )

            # ── 구독 캐시 즉시 무효화 (결제 직후 mypage에서 plan=free 캐시 방지) ──
            try:
                import subscription as _sub_mod
                _sub_mod._sub_cache['data'] = None
                _sub_mod._sub_cache['expires'] = 0
            except Exception:
                pass

            _debug_trace(f"First billing charge successful for {email}. Plan: {actual_plan}/{actual_interval}")

            # 환불 조건 체크용 gemini_use_count_at_subscribe 스냅샷은
            # subscription.activate_premium_billing() 내부에서 atomic하게 갱신됨

            # [v4.5.4] 신규 결제 시 텔레그램 알림 전송
            plan_label = '크리에이터' if actual_plan == 'creator' else '프리미엄'
            # [v4.6.0] 통화에 따라 금액 표시 분기
            amount_display = f"${amount/100:.2f}" if currency == 'USD' else f"{amount:,}원"
            tg_msg = (
                f"💰 <b>[신규 결제]</b>\n"
                f"👤 {email}\n"
                f"📋 {plan_label} ({actual_interval})\n"
                f"💵 {amount_display}"
            )
            threading.Thread(target=send_telegram_notification, args=(tg_msg,), daemon=True).start()
            success_url = url_for('billing_success', amount=amount, orderId=payment_id, plan=plan_label)
            return jsonify({"status": "success", "redirect": success_url})

        else:
            error_data = charge_resp.json()
            _debug_trace(f"[BILLING] First Charge Failed (status={charge_resp.status_code}): {error_data}")
            err_msg = error_data.get('message') or error_data.get('code') or str(error_data)
            return jsonify({"error": f"첫 결제 승인 실패: {err_msg}", "detail": error_data}), 400
            
    except Exception as e:
        import traceback
        error_traceback = traceback.format_exc()
        _debug_trace(f"Billing Error: {e}")
        _debug_trace(f"Traceback: {error_traceback}")
        return jsonify({"error": f"결제 처리 중 오류: {str(e)}"}), 500

@app.route('/billing/success')
def billing_success():
    """정기결제 성공 후 리디렉션되는 확인 페이지."""
    amount = request.args.get('amount', '')
    order_id = request.args.get('orderId', '')
    plan = request.args.get('plan', '프리미엄')
    # 금액 포맷 (숫자면 쉼표 포함)
    try:
        amount_fmt = f"{int(amount):,}"
    except Exception:
        amount_fmt = amount
    return render_template('payment_success.html', amount=amount_fmt, orderId=order_id, plan=plan)

@app.route('/payment/fail')
def payment_fail():
    error_code = request.args.get('code', '')
    error_msg = request.args.get('message', '결제에 실패했습니다.')
    return render_template('payment_fail.html', error_code=error_code, error_msg=error_msg)


@app.route('/webhook/portone', methods=['POST'])
def portone_webhook():
    """PortOne 웹훅 수신 엔드포인트.
    결제 취소(Transaction.Cancelled) 등 상태 변경 시 구독 자동 해지.
    PortOne 콘솔 → 웹훅 설정 → URL: https://tubeup.kr/webhook/portone
    """
    try:
        payload = request.get_json(silent=True) or {}
        event_type = payload.get('type', '')
        data = payload.get('data', {})

        print(f"[WEBHOOK] PortOne event: {event_type}, data: {str(data)[:200]}")

        # ── 결제 취소 / 실패 이벤트 처리 ──
        if event_type in ('Transaction.Cancelled', 'Transaction.Failed', 'Transaction.PartialCancelled'):
            payment_id = data.get('paymentId', '')
            status = data.get('status', '')

            if not payment_id:
                return jsonify({"ok": True, "note": "no paymentId"}), 200

            # payment_id로 사용자 찾기.
            # [bugfix 2026-05-06] PortOne webhook 의 paymentId 는 우리 order_id 와 같음.
            #   기존: payment_key 우선 매칭 → payment_key(=PG 거래 ID, 'bill_xxx')가 항상 더 우선
            #         되어 webhook paymentId('SUBCRT_xxx') 와 매칭 실패 → 모든 사용자에 대해
            #         "No user found" 발생 (webhook 전체 무력화).
            #   수정: order_id 와 payment_key 둘 다 비교 (어느 쪽이든 일치하면 매칭).
            try:
                all_subs = subscription.load_data()
                matched_email = None
                for email_key, user_data in all_subs.items():
                    candidate_keys = [
                        user_data.get('order_id', ''),
                        user_data.get('payment_key', ''),
                    ]
                    for ck in candidate_keys:
                        if ck and (ck == payment_id or ck.endswith(payment_id)):
                            matched_email = email_key
                            break
                    if matched_email:
                        break

                if matched_email:
                    print(f"[WEBHOOK] Cancelling subscription for {matched_email} due to {event_type}")
                    subscription.cancel_subscription(matched_email)
                    # plan을 free로 다운그레이드
                    sub_data_all = subscription.load_data()
                    if matched_email in sub_data_all:
                        sub_data_all[matched_email]['plan'] = 'free'
                        sub_data_all[matched_email]['auto_renew'] = False
                        subscription.save_data(sub_data_all)
                    print(f"[WEBHOOK] Subscription cancelled for {matched_email}")
                else:
                    print(f"[WEBHOOK] No user found for payment_id={payment_id}")
            except Exception as e:
                print(f"[WEBHOOK] User lookup error: {e}")

        return jsonify({"ok": True}), 200

    except Exception as e:
        print(f"[WEBHOOK] Error: {e}")
        return jsonify({"ok": False, "error": str(e)}), 200  # PortOne은 200 반환 필요


# ─────────────────────────────────────────────────────────────────
# [v4.7.0] PayPal Subscriptions API 직접 연동 (포트원 RT와 별개)
# 포트원 RT 승인 보류 중 임시 결제 수단. RT 승인되면 양쪽 병행 운영.
# ─────────────────────────────────────────────────────────────────
@app.route('/paypal/subscription/activate', methods=['POST'])
def paypal_subscription_activate():
    """프론트에서 PayPal 팝업 승인 후 호출. subscription_id를 페이팔 API로 검증 후 Firestore 활성화."""
    user_info = session.get('user_info')
    if not user_info:
        return jsonify({"error": "로그인이 필요합니다."}), 401

    payload = request.get_json(silent=True) or {}
    subscription_id = (payload.get('subscriptionID') or payload.get('subscription_id') or '').strip()
    plan_type = (payload.get('planType') or 'premium_monthly').strip()

    if not subscription_id:
        return jsonify({"error": "subscriptionID가 없습니다."}), 400
    if plan_type not in ('premium_monthly', 'creator_monthly'):
        return jsonify({"error": f"잘못된 plan_type: {plan_type}"}), 400

    email = user_info.get('email', '').lower().strip()
    if not email:
        return jsonify({"error": "이메일을 확인할 수 없습니다."}), 400

    try:
        # 페이팔에서 구독 상세 조회 → 위변조 방지 (프론트가 가짜 ID 보내도 막힘)
        sub = paypal_subscription.get_subscription(subscription_id)
        status = (sub.get('status') or '').upper()
        if status not in ('ACTIVE', 'APPROVAL_PENDING', 'APPROVED'):
            return jsonify({"error": f"PayPal 구독 상태 비정상: {status}"}), 400

        # Plan ID 매칭 검증 (프론트 plan_type ↔ 페이팔 plan_id 일치)
        paypal_pid = sub.get('plan_id', '')
        expected_pid = paypal_subscription.plan_id_for(plan_type)
        if expected_pid and paypal_pid != expected_pid:
            return jsonify({"error": f"Plan ID 불일치: paypal={paypal_pid}, expected={expected_pid}"}), 400

        # ── 기존 PayPal 구독이 있으면 먼저 취소 (이중 청구 방지) ──
        # 케이스: 사용자가 Premium 가입 → 업그레이드/재가입으로 Creator 가입 시
        #        기존 Premium 구독이 살아있으면 매월 양쪽 모두 청구됨
        _, _existing_user = subscription._get_user(email)
        old_sub_id = _existing_user.get('paypal_subscription_id', '')
        if old_sub_id and old_sub_id != subscription_id:
            try:
                # 기존 구독에 대해 환불 가능 시 환불도 같이 (업그레이드 잔여 환불)
                old_refund_eligible, old_refund_amount, _ = _check_refund_eligibility(email)
                if old_refund_eligible:
                    paypal_subscription.cancel_and_refund_latest(
                        old_sub_id,
                        amount_usd_cents=old_refund_amount,
                        reason=f"Replaced by new subscription {subscription_id}"
                    )
                else:
                    paypal_subscription.cancel_subscription(
                        old_sub_id,
                        reason=f"Replaced by new subscription {subscription_id}"
                    )
                print(f"[PayPal] Cancelled old subscription {old_sub_id} for {email} (replaced by {subscription_id})")
            except Exception as ce:
                # 기존 구독 취소 실패해도 신규는 활성화 진행 (사용자가 페이팔에서 수동 취소 가능)
                print(f"[PayPal] WARN: Failed to cancel old subscription {old_sub_id}: {ce}")

        # 가격 (cents 단위로 저장: $6.99 → 699)
        amount_usd_cents = subscription.PLAN_PRICES_USD.get(plan_type, subscription.PLAN_PRICES_USD['premium_monthly'])

        # 다음 청구일 (PayPal billing_info.next_billing_time → 'YYYY-MM-DDTHH:MM:SSZ')
        next_billing = (sub.get('billing_info', {}) or {}).get('next_billing_time', '')

        plan_tier = 'creator' if plan_type.startswith('creator') else 'premium'
        subscription.activate_paypal_subscription(
            email=email,
            paypal_subscription_id=subscription_id,
            amount_usd=amount_usd_cents,
            plan_tier=plan_tier,
            next_billing_iso=next_billing,
        )

        # 구독 캐시 무효화
        subscription._sub_cache['data'] = None
        subscription._sub_cache['expires'] = 0

        # 텔레그램 알림 (기존 패턴과 동일)
        try:
            plan_label = '크리에이터' if plan_tier == 'creator' else '프리미엄'
            tg_msg = (
                f"💰 <b>[신규 결제 - PayPal Subs]</b>\n"
                f"👤 {email}\n"
                f"📋 {plan_label} (monthly)\n"
                f"💵 ${amount_usd_cents/100:.2f}\n"
                f"🆔 {subscription_id}"
            )
            threading.Thread(target=send_telegram_notification, args=(tg_msg,), daemon=True).start()
        except Exception:
            pass

        success_url = url_for('billing_success', amount=amount_usd_cents, orderId=subscription_id, plan=plan_label)
        return jsonify({"status": "success", "redirect": success_url})

    except Exception as e:
        import traceback as _tb
        _tb.print_exc()
        print(f"[PayPal] activate error for {email}: {e}")
        return jsonify({"error": f"PayPal 구독 활성화 실패: {str(e)}"}), 500


@app.route('/paypal/subscription/cancel', methods=['POST'])
def paypal_subscription_cancel():
    """사용자가 마이페이지에서 PayPal 구독 취소 요청 시 호출."""
    user_info = session.get('user_info')
    if not user_info:
        return jsonify({"error": "로그인이 필요합니다."}), 401

    email = user_info.get('email', '').lower().strip()
    _, user = subscription._get_user(email)
    sub_id = user.get('paypal_subscription_id', '')
    if not sub_id:
        return jsonify({"error": "PayPal 구독을 찾을 수 없습니다."}), 404

    ok, err = paypal_subscription.cancel_subscription(sub_id, reason="User requested cancellation")
    if not ok:
        return jsonify({"error": f"PayPal 취소 실패: {err}"}), 500

    # 우리 시스템에서도 auto_renew 끔 (현재 청구 주기 끝까지는 plan 유지)
    subscription.cancel_subscription(email)
    return jsonify({"status": "success", "message": "구독이 해지되었습니다. 남은 기간 동안 계속 이용 가능합니다."})


@app.route('/paypal/webhook', methods=['POST'])
def paypal_webhook():
    """PayPal에서 보내는 구독 이벤트 수신.
    PayPal Developer Dashboard > Activation_App > Webhooks 에서 등록:
      URL: https://tubeup.kr/paypal/webhook
      Events: PAYMENT.SALE.COMPLETED, BILLING.SUBSCRIPTION.CANCELLED,
              BILLING.SUBSCRIPTION.SUSPENDED, BILLING.SUBSCRIPTION.PAYMENT.FAILED
    """
    try:
        payload = request.get_json(silent=True) or {}
        if not paypal_subscription.verify_webhook(request.headers, payload):
            print(f"[PayPal Webhook] Signature verify failed")
            return jsonify({"ok": False, "error": "invalid signature"}), 401

        event_type = payload.get('event_type', '')
        resource = payload.get('resource', {}) or {}
        print(f"[PayPal Webhook] event={event_type}, resource_id={resource.get('id', '')[:30]}")

        # 자동 갱신 결제 성공 → next_billing_date 업데이트
        if event_type == 'PAYMENT.SALE.COMPLETED':
            # PAYMENT.SALE.COMPLETED 의 resource는 sale 객체. billing_agreement_id가 subscription_id
            sub_id = resource.get('billing_agreement_id', '')
            if sub_id:
                email = subscription.find_user_by_paypal_subscription_id(sub_id)
                if email:
                    # 다음 청구일 다시 조회
                    try:
                        sub = paypal_subscription.get_subscription(sub_id)
                        next_billing = (sub.get('billing_info', {}) or {}).get('next_billing_time', '')
                        subscription.update_paypal_next_billing(email, next_billing)
                        print(f"[PayPal Webhook] Renewed {email}, next={next_billing[:10]}")
                    except Exception as e:
                        print(f"[PayPal Webhook] renewal lookup error: {e}")

        # 구독 취소/일시정지/결제실패 → plan을 free로 (단, 이미 결제한 기간은 유지)
        elif event_type in ('BILLING.SUBSCRIPTION.CANCELLED', 'BILLING.SUBSCRIPTION.SUSPENDED'):
            sub_id = resource.get('id', '')
            if sub_id:
                email = subscription.find_user_by_paypal_subscription_id(sub_id)
                if email:
                    subscription.cancel_subscription(email)
                    print(f"[PayPal Webhook] Cancelled {email} (sub_id={sub_id})")

        elif event_type == 'BILLING.SUBSCRIPTION.PAYMENT.FAILED':
            sub_id = resource.get('id', '')
            if sub_id:
                email = subscription.find_user_by_paypal_subscription_id(sub_id)
                print(f"[PayPal Webhook] Payment FAILED for {email or sub_id}")

        return jsonify({"ok": True}), 200

    except Exception as e:
        import traceback as _tb
        _tb.print_exc()
        print(f"[PayPal Webhook] Error: {e}")
        return jsonify({"ok": False, "error": str(e)}), 200  # 페이팔도 200 반환 권장


@app.route('/api/report_gemini_use', methods=['POST'])
def report_gemini_use():
    """로컬앱에서 Gemini 기능 사용 후 카운터 증가 보고 엔드포인트.
    인증: SCHEDULER_SECRET (로컬앱 config.json에 저장된 공유 시크릿)
    """
    try:
        data = request.get_json(silent=True) or {}
        token = data.get('token', '')
        email = data.get('email', '').strip().lower()
        # 로컬앱이 어떤 기능을 사용했는지 식별 (옵션, 기본값 'local_app_gemini')
        feature = (data.get('feature') or 'local_app_gemini').strip()
        scheduler_secret = os.environ.get('SCHEDULER_SECRET', '')

        if not scheduler_secret or token != scheduler_secret:
            return jsonify({"ok": False, "error": "unauthorized"}), 403
        if not email:
            return jsonify({"ok": False, "error": "no email"}), 400

        # [v4.5.2] 로컬앱(영상생성기) 경로로 호출된 것이므로
        # gemini_use_count 증가 + last_video_maker_run 갱신을 한 트랜잭션으로 수행
        _increment_gemini_use(email, touch_video_maker_run=True)
        # 로컬앱에서 보낸 옵션 메타데이터 (추후 로컬앱 업데이트 시 활용)
        _log_usage(
            email, feature,
            source='local_app',
            video_id=data.get('video_id'),
            input_length=data.get('input_length'),
            output_length=data.get('output_length'),
        )
        print(f"[REPORT] gemini_use incremented for {email} (local app, feature={feature})")
        return jsonify({"ok": True}), 200
    except Exception as e:
        print(f"[REPORT] Error: {e}")
        return jsonify({"ok": False, "error": str(e)}), 200


# ── Cloud Saved Assets (Firestore + Firebase Storage) ────────────────
CLOUD_ASSETS_MAX_STYLES = 5
CLOUD_ASSETS_MAX_CHARACTERS = 5
CLOUD_ASSETS_MAX_IMAGE_BYTES = 1.5 * 1024 * 1024  # 1.5 MB

def _get_firebase_bucket():
    """Firebase Storage 버킷 가져오기 (lazy init).
    [v5.3.7] firebasestorage.app / appspot.com 버킷이 프로젝트에 미존재 → 404 에러 발생
    기존 GCS 버킷(dducksang-b209b_cloudbuild)을 사용하도록 수정
    """
    from firebase_admin import storage as _fb_storage
    try:
        return _fb_storage.bucket('dducksang-b209b_cloudbuild')
    except Exception as e:
        print(f"[CLOUD_ASSETS] Firebase Storage bucket error: {e}")
        return None

@app.route('/api/cloud/saved_assets', methods=['GET', 'POST', 'DELETE'])
def api_cloud_saved_assets():
    """로컬앱에서 화풍/캐릭터를 Firestore + Firebase Storage에 클라우드 저장.
    Auth: SCHEDULER_SECRET (로컬앱 config.json의 cfg_secret)
    """
    import db as database

    try:
        # ── Auth ──
        scheduler_secret = os.environ.get('SCHEDULER_SECRET', '')
        if request.method == 'GET':
            token = request.args.get('token', '')
            email = request.args.get('email', '').strip().lower()
        else:
            data = request.get_json(silent=True) or {}
            token = data.get('token', '')
            email = data.get('email', '').strip().lower()

        if not scheduler_secret or token != scheduler_secret:
            return jsonify({'success': False, 'error': 'unauthorized'}), 403
        if not email:
            return jsonify({'success': False, 'error': 'email required'}), 400

        # Firestore document path: cloud_saved_assets/{email}
        doc_id = email.replace('.', '_dot_').replace('@', '_at_')

        # ── GET: 유저의 에셋 목록 반환 ──
        if request.method == 'GET':
            doc = database.get_data('cloud_saved_assets', doc_id)
            assets = (doc or {}).get('assets', [])
            return jsonify({
                'success': True,
                'assets': assets,
                'limits': {
                    'max_styles': CLOUD_ASSETS_MAX_STYLES,
                    'max_characters': CLOUD_ASSETS_MAX_CHARACTERS,
                    'max_image_bytes': int(CLOUD_ASSETS_MAX_IMAGE_BYTES),
                }
            })

        # ── POST: 에셋 저장 ──
        elif request.method == 'POST':
            import base64 as _b64

            asset_type = data.get('type', 'style')
            name = data.get('name', f'Saved {asset_type}')
            image_b64 = data.get('image_b64', '')
            analyzed_text = data.get('analyzed_text', '')
            char_style_text = data.get('char_style_text', '')
            asset_id = data.get('id', '')

            if not image_b64:
                return jsonify({'success': False, 'error': 'image_b64 required'}), 400

            # Decode image
            try:
                b64_str = image_b64.split(',')[1] if ',' in image_b64 else image_b64
                img_bytes = _b64.b64decode(b64_str)
            except Exception:
                return jsonify({'success': False, 'error': 'invalid base64'}), 400

            # Size check
            if len(img_bytes) > CLOUD_ASSETS_MAX_IMAGE_BYTES:
                return jsonify({
                    'success': False,
                    'error': f'이미지 크기가 {len(img_bytes)//1024}KB로 제한(1.5MB)을 초과합니다.'
                }), 400

            # Load existing assets
            doc = database.get_data('cloud_saved_assets', doc_id)
            assets = (doc or {}).get('assets', [])

            # Count check
            type_count = sum(1 for a in assets if a.get('type') == asset_type)
            max_count = CLOUD_ASSETS_MAX_STYLES if asset_type == 'style' else CLOUD_ASSETS_MAX_CHARACTERS
            if type_count >= max_count:
                label = '화풍' if asset_type == 'style' else '캐릭터'
                return jsonify({
                    'success': False,
                    'error': f'{label} 저장 한도({max_count}개)에 도달했습니다. 기존 항목을 삭제 후 저장해주세요.'
                }), 400

            # Detect extension
            ext = 'jpg'
            content_type = 'image/jpeg'
            if img_bytes[:8] == b'\x89PNG\r\n\x1a\n':
                ext = 'png'
                content_type = 'image/png'
            elif img_bytes[:4] == b'RIFF' and img_bytes[8:12] == b'WEBP':
                ext = 'webp'
                content_type = 'image/webp'

            # Upload to Firebase Storage
            if not asset_id:
                import uuid
                asset_id = f"savedasset_{uuid.uuid4().hex[:12]}"
            storage_path = f"saved_assets/{doc_id}/{asset_id}.{ext}"

            bucket = _get_firebase_bucket()
            if not bucket:
                return jsonify({'success': False, 'error': 'Firebase Storage unavailable'}), 500

            blob = bucket.blob(storage_path)
            blob.upload_from_string(img_bytes, content_type=content_type)
            blob.make_public()
            image_url = blob.public_url

            # Save metadata to Firestore
            new_asset = {
                'id': asset_id,
                'type': asset_type,
                'name': name,
                'url': image_url,
                'thumbnail': image_url,
                'token': asset_id,
                'analyzed_text': analyzed_text,
                'char_style_text': char_style_text,
                'storage_path': storage_path,
                'created_at': time.time(),
            }

            # Remove duplicate if exists
            assets = [a for a in assets if a.get('id') != asset_id]
            assets.append(new_asset)

            database.set_data('cloud_saved_assets', doc_id, {'assets': assets, 'email': email})

            styles_count = sum(1 for a in assets if a.get('type') == 'style')
            chars_count = sum(1 for a in assets if a.get('type') == 'character')

            return jsonify({
                'success': True,
                'asset': new_asset,
                'counts': {'styles': styles_count, 'characters': chars_count}
            })

        # ── DELETE: 에셋 삭제 ──
        elif request.method == 'DELETE':
            asset_id = data.get('id', '')
            if not asset_id:
                return jsonify({'success': False, 'error': 'id required'}), 400

            doc = database.get_data('cloud_saved_assets', doc_id)
            assets = (doc or {}).get('assets', [])

            target = next((a for a in assets if a.get('id') == asset_id), None)
            if not target:
                return jsonify({'success': False, 'error': 'asset not found'}), 404

            # Delete from Firebase Storage
            storage_path = target.get('storage_path', '')
            if storage_path:
                try:
                    bucket = _get_firebase_bucket()
                    if bucket:
                        bucket.blob(storage_path).delete()
                except Exception as e:
                    print(f"[CLOUD_ASSETS] Storage delete failed (ignored): {e}")

            new_assets = [a for a in assets if a.get('id') != asset_id]
            database.set_data('cloud_saved_assets', doc_id, {'assets': new_assets, 'email': email})

            return jsonify({'success': True})

    except Exception as e:
        import traceback
        print(f"[CLOUD_ASSETS] Error: {e}\n{traceback.format_exc()}")
        return jsonify({'success': False, 'error': str(e)[:200]}), 500


@app.route('/billing/renew-all', methods=['POST'])

def billing_renew_all():
    """Cloud Scheduler에서 매일 호출: 만료된 구독 자동 갱신."""
    # 보안: Cloud Scheduler가 보내는 시크릿 헤더 검증
    scheduler_secret = os.getenv("SCHEDULER_SECRET", "")
    provided = request.headers.get("X-Scheduler-Secret", "")
    if not scheduler_secret or provided != scheduler_secret:
        return jsonify({"error": "Unauthorized"}), 401

    due_users = subscription.get_users_due_for_renewal()
    results = {"success": [], "failed": [], "total": len(due_users)}

    headers = {
        "Authorization": f"PortOne {PORTONE_API_SECRET}",
        "Content-Type": "application/json",
    }

    for user in due_users:
        email = user["email"]
        billing_key = user["billing_key"]
        plan_tier = user.get("plan_tier", "premium")
        plan_type = user.get("plan_type", "monthly")
        # 그랜드파더링: 기존 결제자는 가입 시 가격으로 갱신, 레거시는 현재 가격
        amount = subscription.get_renewal_amount(user, plan_tier, plan_type)
        # [v4.6.0] PayPal 사용자는 USD로 자동갱신
        currency = user.get("payment_currency", "KRW")
        order_name = subscription.PLAN_NAMES.get(f"{plan_tier}_{plan_type}", '튜브업 월간 정기결제')
        payment_id = f"RENEW_{int(time.time())}_{email.split('@')[0]}"

        try:
            charge_payload = {
                "billingKey": billing_key,
                "orderName": order_name,
                "customer": {"email": email},
                "amount": {"total": amount},
                "currency": currency,  # [v4.6.0] PayPal=USD, KCP/토스=KRW
            }
            resp = requests.post(
                f"https://api.portone.io/payments/{payment_id}/billing-key",
                json=charge_payload,
                headers=headers,
                timeout=30,
            )

            if resp.status_code == 200:
                charge_data = resp.json()
                payment_key = charge_data.get("payment", {}).get("pgTxId", payment_id)
                subscription.renew_subscription(email, payment_key, payment_id)
                results["success"].append(email)
                # [v4.6.0] 통화에 따라 금액 표시 분기
                amount_display = f"${amount/100:.2f}" if currency == 'USD' else f"{amount:,}원"
                print(f"[AUTO-RENEW] ✅ {email}: {amount_display} 재결제 성공")
                # [v4.5.4] 자동갱신 결제 시 텔레그램 알림 전송
                tier_label = '크리에이터' if plan_tier == 'creator' else '프리미엄'
                tg_msg = (
                    f"🔄 <b>[자동갱신 결제]</b>\n"
                    f"👤 {email}\n"
                    f"📋 {tier_label} ({plan_type})\n"
                    f"💵 {amount_display}"
                )
                threading.Thread(target=send_telegram_notification, args=(tg_msg,), daemon=True).start()
            else:
                err = resp.json().get("message", resp.text)
                results["failed"].append({"email": email, "error": err})
                print(f"[AUTO-RENEW] ❌ {email}: 재결제 실패 - {err}")

        except Exception as e:
            results["failed"].append({"email": email, "error": str(e)})
            print(f"[AUTO-RENEW] ❌ {email}: 예외 - {e}")

    print(f"[AUTO-RENEW] 완료: 성공 {len(results['success'])}명, 실패 {len(results['failed'])}명")
    return jsonify(results)

# --- Cloud Scheduler endpoints for Trend & Shopping (서버 재시작과 무관하게 외부에서 12시간마다 호출) ---
@app.route('/scheduler/trend-fetch', methods=['POST'])
def scheduler_trend_fetch():
    """Cloud Scheduler에서 12시간마다 호출: 트렌드 키워드 자동 갱신."""
    scheduler_secret = os.getenv("SCHEDULER_SECRET", "")
    provided = request.headers.get("X-Scheduler-Secret", "")
    if not scheduler_secret or provided != scheduler_secret:
        return jsonify({"error": "Unauthorized"}), 401
    try:
        scheduled_trend_fetch()
        return jsonify({"status": "ok", "message": "Trend fetch completed"})
    except Exception as e:
        _debug_trace(f"[SCHEDULER-HTTP] Trend fetch error: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/scheduler/shopping-fetch', methods=['POST'])
def scheduler_shopping_fetch_endpoint():
    """Cloud Scheduler에서 12시간마다 호출: 쇼핑 영상 자동 갱신."""
    scheduler_secret = os.getenv("SCHEDULER_SECRET", "")
    provided = request.headers.get("X-Scheduler-Secret", "")
    if not scheduler_secret or provided != scheduler_secret:
        return jsonify({"error": "Unauthorized"}), 401
    try:
        scheduled_shopping_fetch()
        return jsonify({"status": "ok", "message": "Shopping fetch completed"})
    except Exception as e:
        _debug_trace(f"[SCHEDULER-HTTP] Shopping fetch error: {e}")
        return jsonify({"status": "error", "message": str(e)}), 500

@app.route('/api/plan_info')
def api_plan_info():
    user_info = session.get('user_info')
    if not user_info:
        return jsonify({"error": "로그인이 필요합니다."}), 401
    email = user_info.get('email', '')
    return jsonify(subscription.get_plan_info(email))

# API endpoint to get current usage
@app.route('/get_usage', methods=['GET'])
def get_usage():
    user_info = session.get('user_info')
    if not user_info:
        return jsonify({"error": "로그인이 필요합니다."}), 401
    api_key = request.args.get('api_key')
    
    # IMPORTANT: Always use email for QuotaManager (it tracks by email, NOT by API key)
    user_email = user_info.get('email', '')
    _debug_trace(f"get_usage called. email={user_email}, api_key_provided={bool(api_key)}")
    
    current_usage = 0
    limit = 10000
    usage_type = "personal"
    
    from quota_manager import QuotaManager
    
    # Always check system quota by EMAIL (not api key!)
    sys_usage, sys_limit = QuotaManager.get_user_status(user_email)
    _debug_trace(f"get_usage: sys_usage={sys_usage}, sys_limit={sys_limit} for {user_email}")
    
    # Priority 1: Show Personal Key usage if user has keys
    user_keys = get_user_api_keys(user_email)
    if user_keys:
        active_key = None
        active_usage = 0
        for uk in user_keys:
            uk_usage = get_current_usage(uk)
            if uk_usage < 10000:
                active_key = uk
                active_usage = uk_usage
                break
        if active_key:
            current_usage = active_usage
        else:
            current_usage = 10000
        usage_type = "personal"
        limit = 10000
        _debug_trace(f"get_usage: Showing PERSONAL gauge (active key ...{active_key[-4:] if active_key else 'NONE'}): {current_usage}/{limit}")
    elif api_key and is_valid_api_key(api_key):
        current_usage = get_current_usage(api_key)
        usage_type = "personal"
        limit = 10000
        _debug_trace(f"get_usage: Showing PERSONAL gauge (provided key): {current_usage}/{limit}")
    else:
        # No personal keys -> Show empty gauge, prompt to register
        current_usage = 0
        limit = 10000
        usage_type = "no_key"
        _debug_trace(f"get_usage: No keys registered, showing empty gauge")

    # Determine if personal keys exist
    user_keys = get_user_api_keys(user_email)
    has_personal = bool(user_keys)
    
    return jsonify({
        "current_usage": current_usage,
        "limit": limit,
        "type": usage_type,
        "has_personal_keys": has_personal
    })

@app.route('/update_usage_manual')
def update_usage_manual():
    user_info = session.get('user_info')
    if not user_info:
        return jsonify({"error": "로그인이 필요합니다."}), 401
    api_key = request.args.get('api_key')
    cost = int(request.args.get('cost', 0))
    
    current_key = None
    if user_info and 'email' in user_info:
         current_key = user_info['email']
    elif api_key:
         current_key = api_key
    
    if current_key:
         # Force set to 10000 if cost is high? Or just add?
         # If cost is 10000, we just adding to block it.
         new_usage = update_usage(current_key, cost)
         return jsonify({"status": "success", "new_usage": new_usage})
    return jsonify({"status": "error", "message": "No key found"}), 400

# --- API Key Management Routes ---
@app.route('/api/keys', methods=['GET'])
def list_api_keys():
    user_info = session.get('user_info')
    if not user_info:
        return jsonify({"error": "로그인이 필요합니다."}), 401
    email = user_info['email']
    keys = get_user_api_keys(email)
    
    # Build key info with usage status
    today = get_today_str()
    key_details = []
    active_key_found = False
    for key in keys:
        raw_usage = get_current_usage(key)
        usage = min(raw_usage, 10000)  # Cap display at 10,000
        is_exhausted = raw_usage >= 10000
        is_active = not is_exhausted and not active_key_found
        if is_active:
            active_key_found = True
        key_details.append({
            "key": key,
            "key_preview": key[:8] + "..." + key[-4:] if len(key) > 12 else key[:8] + "...",
            "usage": usage,
            "limit": 10000,
            "is_exhausted": is_exhausted,
            "is_active": is_active
        })
    
    # System Key disabled until YouTube quota increase is approved
    # To re-enable: uncomment the block below
    system_key_info = None
    # try:
    #     from quota_manager import QuotaManager
    #     admin_key = os.getenv("ADMIN_API_KEY")
    #     if admin_key:
    #         is_premium = subscription.is_premium(email)
    #         sys_usage, sys_limit = QuotaManager.get_user_status(email)
    #         can_use = QuotaManager.check_admin_quota(email) and is_premium
    #         system_key_info = {
    #             "usage": sys_usage, "limit": sys_limit,
    #             "is_exhausted": not can_use, "is_available": is_premium
    #         }
    # except Exception as e:
    #     print(f"[WARN] Failed to get system key info: {e}")

    return jsonify({"keys": keys, "key_details": key_details, "system_key": system_key_info})

@app.route('/api/keys', methods=['POST'])
def add_api_key_route():
    user_info = session.get('user_info')
    if not user_info:
        return jsonify({"error": "로그인이 필요합니다."}), 401
    data = request.get_json()
    new_key = (data.get('api_key') or '').strip()
    if not new_key:
        return jsonify({"status": "error", "error": "API Key를 입력해주세요."}), 400

    # ── 1) 형식 검증 ──
    if not new_key.startswith('AIza'):
        return jsonify({"status": "error", "error": "올바른 Gemini/YouTube API 키는 'AIza'로 시작합니다."}), 400
    if len(new_key) != 39:
        return jsonify({"status": "error", "error": f"API 키 길이가 올바르지 않습니다. (입력: {len(new_key)}자, 정상: 39자)"}), 400

    # ── 2) 실제 API 호출로 유효성 검증 (YouTube API만 — Gemini는 별도 /api/gemini_key에서 관리) ──
    import requests as _req
    errors = []

    # YouTube Data API v3 검증
    try:
        yt_url = f'https://www.googleapis.com/youtube/v3/videos?part=id&id=dQw4w9WgXcQ&key={new_key}'
        r = _req.get(yt_url, timeout=10)
        if r.status_code in (400, 403):
            try:
                err_detail = r.json().get('error', {}).get('message', '')
            except Exception:
                err_detail = ''
            errors.append(f"YouTube API: {err_detail or '유효하지 않음'}")
        elif r.status_code != 200:
            errors.append(f"YouTube API: HTTP {r.status_code}")
    except Exception:
        pass  # 네트워크 오류 시 통과

    if errors:
        return jsonify({"status": "error", "error": "API 키 검증 실패:\n" + "\n".join(errors)}), 400

    add_user_api_key(user_info['email'], new_key)
    return jsonify({"status": "success", "keys": get_user_api_keys(user_info['email'])})

@app.route('/api/keys', methods=['DELETE'])
def remove_api_key_route():
    user_info = session.get('user_info')
    if not user_info:
        return jsonify({"error": "로그인이 필요합니다."}), 401
    data = request.get_json()
    key_to_remove = data.get('api_key')
    key_preview = data.get('key_preview', '')
    
    # Support deletion by key_preview (partial match from frontend)
    if not key_to_remove and key_preview:
        email = user_info['email']
        keys = get_user_api_keys(email)
        for k in keys:
            preview = k[:8] + "..." + k[-4:] if len(k) > 12 else k[:8] + "..."
            if preview == key_preview:
                key_to_remove = k
                break
    
    if key_to_remove:
        remove_user_api_key(user_info['email'], key_to_remove)
        return jsonify({"status": "success", "keys": get_user_api_keys(user_info['email'])})
    return jsonify({"status": "error", "error": "해당 키를 찾을 수 없습니다."}), 400

@app.route('/api/keys/select', methods=['POST'])
def select_api_key_route():
    user_info = session.get('user_info')
    if not user_info:
        return jsonify({"error": "로그인이 필요합니다."}), 401
    data = request.get_json()
    key_to_select = data.get('api_key')
    if not key_to_select:
        return jsonify({"error": "API Key is required"}), 400
    
    # add_user_api_key inserts the key at index 0, making it the highest priority (active) key
    add_user_api_key(user_info['email'], key_to_select)
    return jsonify({"status": "success", "keys": get_user_api_keys(user_info['email'])})

# API endpoint to analyze trends
@app.route('/analyze', methods=['POST'])
def analyze():
  _debug_trace(f"analyze() ENTERED")
  try:
    user_info = session.get('user_info')
    _debug_trace(f"Step 1: user_info={bool(user_info)}")
    if not user_info:
        return jsonify({"error": "로그인이 필요합니다."}), 401
    
    # Check subscription search limit
    user_email = user_info.get('email', '')
    _debug_trace(f"Step 2: checking subscription for {user_email}")
    can_do, limit_msg = subscription.can_search(user_email)
    _debug_trace(f"Step 3: can_search={can_do}")
    if not can_do:
        return jsonify({"error": "SEARCH_LIMIT", "message": limit_msg}), 403
    
    try:
        data = request.get_json()
        channel_input = data.get('channel_id')
        keyword = data.get('keyword')
        min_subs = data.get('min_subs')
        if min_subs is None: min_subs = 0
        
        max_subs = data.get('max_subs')
        if max_subs is None: max_subs = float('inf')
        date_filter = data.get('date_filter', 'all')
        country_code = data.get('country_code', 'all')
        video_duration = data.get('video_duration', 'any') # 'any', 'short', 'medium', 'long'
        target_count = min(1000, max(10, int(data.get('target_count', 50))))  # [v4.1.4] 사용자 결과개수 직접입력 지원: 최소10, 최대1000 클램핑
        skip_spellcheck = data.get('skip_spellcheck', False)
        next_page_token = data.get('next_page_token')
        search_order = data.get('order', 'relevance')  # 'relevance', 'viewCount', 'date'
        
        # --- Pre-processing (No API Cost) ---

        # 1. Spell Check (Korean only)
        if keyword and youtube_api.is_contains_korean(keyword) and not skip_spellcheck:
            try:
                import spell_checker
                corrected = spell_checker.check_spelling(keyword)
                if corrected != keyword:
                    return jsonify({
                        "status": "confirmation_needed",
                        "original": keyword,
                        "corrected": corrected
                    }), 200
            except Exception as e:
                print(f"Spell check failed: {e}")

        # 2. Translation Setup
        auto_translate = data.get('auto_translate', True)
        search_keyword = keyword
        corrected_keyword = None # Logic for corrected keyword handling above needs better flow but keeping simple
        
        target_lang = None
        exclude_korean = False
        region_params = None
        
        if auto_translate:
            if country_code == 'KR':
                region_params = {"relevanceLanguage": "ko", "regionCode": "KR"}
                target_lang = 'ko'
            elif country_code == 'US':
                region_params = {"relevanceLanguage": "en", "regionCode": "US"}
                target_lang = 'en'
            elif country_code == 'JP':
                region_params = {"relevanceLanguage": "ja", "regionCode": "JP"}
                target_lang = 'ja'
            elif country_code == 'foreign':
                region_params = None
                exclude_korean = True 
                target_lang = 'en' 
        else:
             if country_code == 'KR':
                region_params = {"relevanceLanguage": "ko", "regionCode": "KR"}
             elif country_code == 'US':
                region_params = {"relevanceLanguage": "en", "regionCode": "US"}
             elif country_code == 'JP':
                region_params = {"relevanceLanguage": "ja", "regionCode": "JP"}
             elif country_code == 'foreign':
                exclude_korean = True

        # Helper: detect if keyword already matches target language
        def _is_already_target_lang(text, lang):
            if not text: return False
            if lang == 'ko':
                return any('\uac00' <= ch <= '\ud7af' or '\u3131' <= ch <= '\u318e' for ch in text)
            elif lang == 'en':
                ascii_chars = sum(1 for ch in text if ch.isascii() and ch.isalpha())
                return ascii_chars > 0 and ascii_chars / max(len(text.replace(' ', '')), 1) > 0.7
            elif lang == 'ja':
                return any('\u3040' <= ch <= '\u309f' or '\u30a0' <= ch <= '\u30ff' or '\u4e00' <= ch <= '\u9fff' for ch in text)
            return False

        # Translation Execution
        if target_lang and search_keyword:
            # Note: We don't have 'corrected_keyword' fully populated from the spellcheck block above in 'data' 
            # unless we restructure. Assuming 'keyword' is what we use.
            to_translate = keyword

            if _is_already_target_lang(to_translate, target_lang):
                print(f"Skipping translation (Already {target_lang})")
            else:
                try:
                    from deep_translator import GoogleTranslator
                    confirm_translation = data.get('confirm_translation', False)
                    
                    if not confirm_translation:
                        translated = GoogleTranslator(source='auto', target=target_lang).translate(to_translate)
                        if translated.lower() != to_translate.lower():
                             return jsonify({
                                "status": "translation_needed",
                                "original": to_translate,
                                "translated": translated,
                                "target_lang": target_lang
                            }), 200
                        else:
                            search_keyword = translated
                    else:
                        search_keyword = keyword # User edited/confirmed
                except Exception as e:
                    print(f"Translation failed: {e}")

        # 3. Date Filter Setup
        now = datetime.now(timezone.utc)
        published_after = None
        keyword_published_after = None
        published_before = None
        keyword_published_before = None
        
        delta_map = {
            '1d': timedelta(days=1), '2d': timedelta(days=2), '3d': timedelta(days=3),
            '1w': timedelta(weeks=1), '2w': timedelta(weeks=2), '3w': timedelta(weeks=3),
            '1m': timedelta(days=30), '3m': timedelta(days=90),
            '6m': timedelta(days=180), '1y': timedelta(days=365)
        }
        
        if date_filter == 'custom':
            custom_start = data.get('custom_date_start')
            custom_end = data.get('custom_date_end')
            
            if custom_start:
                try:
                    published_after = datetime.strptime(custom_start, "%Y-%m-%d").replace(tzinfo=timezone.utc)
                    keyword_published_after = published_after.strftime("%Y-%m-%dT%H:%M:%SZ")
                except: pass
            
            if custom_end:
                try:
                    # 일(Day)의 끝자락인 23:59:59로 맞춰줌
                    published_before = datetime.strptime(custom_end, "%Y-%m-%d").replace(hour=23, minute=59, second=59, tzinfo=timezone.utc)
                    keyword_published_before = published_before.strftime("%Y-%m-%dT%H:%M:%SZ")
                except: pass
                
        elif date_filter in delta_map:
            cutoff = now - delta_map[date_filter]
            published_after = cutoff
            # Standard YouTube ISO format: YYYY-MM-DDThh:mm:ssZ (No microseconds)
            keyword_published_after = cutoff.strftime("%Y-%m-%dT%H:%M:%SZ")


        # 4. Duration Params - Use YouTube's native Shorts/Long-form distinction
        search_video_duration = 'any'
        search_filter_mode = 'none'
        if video_duration == 'short':
             # API pre-filter (<4min) + strict <=60sec post-filter
             # [CRITICAL BUGFIX] MUST keep search_video_duration='any' here!
             # If we pass 'short', YouTube API suddenly drops the 'nextPageToken' when combined with dates.
             # We will instead append '#shorts' to the keyword later to force short videos.
             search_video_duration = 'any'
             search_filter_mode = 'short_strict'  # Post-filter: keep only <= 60sec
        elif video_duration == 'long':
             search_video_duration = 'any'  # Fetch all, then post-filter > 60sec
             search_filter_mode = 'long_strict'  # Keep only > 60sec (guaranteed non-Shorts)

        # --- KEY ROTATION STRATEGY (User Key First, Admin Fallback) ---
        from quota_manager import QuotaManager
        
        api_key_input = data.get('api_key')
        available_keys = get_user_api_keys(user_email)
        keys_to_try = []
        admin_key = os.getenv("ADMIN_API_KEY")

        # 1. USER INPUT KEY (Priority 1 - freshly entered key)
        if api_key_input:
            if not is_valid_api_key(api_key_input):
                 return jsonify({"error": "올바른 API Key 형식이 아닙니다. 이메일 주소가 아닌 발급받으신 API Key를 입력해주세요."}), 400
            
            keys_to_try.append(api_key_input)
            
            # Save if new
            if api_key_input != admin_key:
                add_user_api_key(user_email, api_key_input) 

        # 2. EXISTING USER KEYS (Priority 2 - saved in key wallet)
        for k in available_keys:
            if is_valid_api_key(k) and k not in keys_to_try:
                keys_to_try.append(k)
        
        _debug_trace(f"Step 9: User keys count: {len(keys_to_try)} for {user_email}")
        
        if not keys_to_try:
             return jsonify({"error": "API_KEY_REQUIRED", "message": "YouTube API Key를 등록해주세요. 키 지갑에서 개인 API Key를 추가할 수 있습니다."}), 401

        # Context for the analysis function
        analysis_context = {
            'channel_input': channel_input,
            'search_keyword': search_keyword,
            'corrected_keyword': corrected_keyword, # None for now
            'min_subs': min_subs, 'max_subs': max_subs, 
            'target_count': target_count,
            'region_params': region_params,
            'exclude_korean': exclude_korean,
            'country_code': country_code,
            'keyword_published_after': keyword_published_after,
            'published_after': published_after,
            'video_duration': video_duration,
            'search_video_duration': search_video_duration, # api param
            'search_filter_mode': search_filter_mode,       # post-filter param
            'user_email': user_email,
            'target_lang': target_lang,
            'next_page_token': next_page_token,
            'order': search_order,
            'keyword_published_before': keyword_published_before,
            'published_before': published_before
        }

        last_error_resp = None
        

# ... (inside analyze function)

        for idx, try_key in enumerate(keys_to_try):
            try:
                is_admin_key_used = (try_key == admin_key)
                masked_key = "SYSTEM_KEY" if is_admin_key_used else (try_key[-4:] if len(try_key)>4 else try_key)
                _debug_trace(f"Step 10: trying key {idx+1}/{len(keys_to_try)}: ...{masked_key}")
                
                # Check usage limit locally before calling
                if not is_admin_key_used and get_current_usage(try_key) >= 10000:
                    _debug_trace("Key quota full. Skipping.")
                    last_error_resp = (jsonify({
                        "error": "QUOTA_EXCEEDED", 
                        "message": "해당 키의 사용량이 초과되었습니다.",
                        "current_usage": 10000
                    }), 403)
                    continue

                # EXECUTE ANALYSIS
                _debug_trace(f"Step 11: calling _execute_analysis with key ending in ...{try_key[-4:]}")
                result, status_code = _execute_analysis(try_key, analysis_context)
                _debug_trace(f"Step 12: _execute_analysis returned status={status_code}")
                
                if status_code != 200:
                    _debug_trace(f"Key failed with status {status_code}. Result: {result}")
                    last_error_resp = (jsonify(result), status_code)
                    # If it's a quota error or invalid key, continue to next key
                    # If it's a critical error (like bad request params), maybe stop? 
                    # For now, simplistic approach: try next key if 403/401
                    if status_code in [403, 401, 429]:
                        if is_admin_key_used and status_code == 403:
                            QuotaManager.exhaust_admin_quota(user_email)
                            _debug_trace(f"Admin key 403 → marked exhausted for {user_email}")
                        continue
                    else:
                         # Other errors (500, etc) might not be solved by switching keys, but let's try anyway
                         continue

                # --- Key Rotation Persistence (Moved here) ---
                if status_code == 200:
                    if is_admin_key_used:
                        # Increment Fairness Quota with actual API cost (NOT cumulative usage)
                        search_api_cost = result.get('api_cost', 0)
                        QuotaManager.increment_admin_usage(user_email, search_api_cost)
                        _debug_trace(f"Admin Key used. Added {search_api_cost} units for {user_email}")
                        
                        # MASK THE KEY in response so frontend doesn't see it
                        result['active_api_key'] = "System Key (Premium)"
                    else:
                        # If we used a key that isn't the first custom one, promote it
                        if try_key != keys_to_try[0]: # Note: keys_to_try[0] might be Admin Key
                             # Logic: If we used a user key, and it wasn't the first user key...
                             # Simplification: Just ensure it's at the top of user prefs
                             try:
                                prefs = load_user_prefs()
                                if user_email in prefs:
                                    u_keys = prefs[user_email].get("api_keys", [])
                                    if try_key in u_keys:
                                         u_keys.remove(try_key)
                                         u_keys.insert(0, try_key)
                                         prefs[user_email]["api_keys"] = u_keys
                                         save_user_prefs(prefs)
                                         _debug_trace(f"Promoted key ...{try_key[-4:]} to primary.")
                             except Exception as p_err:
                                 print(f"[WARN] Failed to prioritize key: {p_err}")

                return jsonify(result), status_code

            except googleapiclient.errors.HttpError as e:
                import traceback
                error_traceback = traceback.format_exc()
                _debug_trace(f"HttpError: {e}")
                # Catch 403 Quota Errors
                if e.resp.status == 403 and "quota" in str(e).lower():
                    _debug_trace(f"Quota exceeded for key")
                    update_usage(try_key, 10000) # Mark as full
                    if is_admin_key_used:
                        QuotaManager.exhaust_admin_quota(user_email)
                        _debug_trace(f"Admin key quota exhausted. Marked in QuotaManager for {user_email}")
                    last_error_resp = (jsonify({
                        "error": "QUOTA_EXCEEDED", 
                        "message": "일일 API 사용량이 초과되었습니다."
                    }), 403)
                    continue # Try next key
                else:
                    _debug_trace(f"Fatal HTTP Error: {e}")
                    _log_error_to_file(f"HTTP Error: {e}", error_traceback)
                    return jsonify({"error": f"YouTube API Error: {str(e)}", "traceback": error_traceback}), 500
            except Exception as e:
                import traceback
                error_traceback = traceback.format_exc()
                # Check if this is a quota error raised by youtube_api.py
                if "QUOTA_EXCEEDED" in str(e) or "quota" in str(e).lower():
                    _debug_trace(f"Quota exceeded (Exception) for key ...{try_key[-4:]}. Trying next key.")
                    update_usage(try_key, 10000)  # Mark as full
                    if is_admin_key_used:
                        QuotaManager.exhaust_admin_quota(user_email)
                        _debug_trace(f"Admin key quota exhausted (Exception handler) for {user_email}")
                    last_error_resp = (jsonify({
                        "error": "QUOTA_EXCEEDED", 
                        "message": "일일 API 사용량이 초과되었습니다. 다음 키를 시도합니다."
                    }), 403)
                    continue  # Try next key!
                
                # --- NEW HANDLER FOR QUOTA_EXCEEDED from _execute_analysis internal checks ---
                if "QUOTA_EXCEEDED" in str(e): # Explicit check if exception message IS the string
                     # [NEW] Check for "Key disabled" specific message
                     if "Key disabled" in str(e):
                         _debug_trace(f"API Key Disabled detected for ...{try_key[-4:]}. Stopping analysis.")
                         return jsonify({
                             "error": "API_KEY_DISABLED",
                             "message": f"현재 사용 중인 API 키(...{try_key[-4:]})가 유튜브 API 사용 설정이 되어있지 않습니다. 구글 클라우드 콘솔에서 'YouTube Data API v3'를 사용 설정해주세요."
                         }), 403

                     _debug_trace(f"Quota exceeded (Explicit) for key ...{try_key[-4:]}. Trying next key.")
                     update_usage(try_key, 10000)
                     if is_admin_key_used:
                         QuotaManager.exhaust_admin_quota(user_email)
                         _debug_trace(f"Admin key quota exhausted (Explicit handler) for {user_email}")
                     last_error_resp = (jsonify({
                        "error": "QUOTA_EXCEEDED", 
                        "message": "일일 API 사용량이 초과되었습니다."
                    }), 403)
                     continue

                _debug_trace(f"Exception in analysis loop: {e}")
                _debug_trace(f"Traceback: {error_traceback}")
                _log_error_to_file(f"Analysis Error: {e}", error_traceback)
                return jsonify({"error": str(e), "traceback": error_traceback}), 500

        # If loop finishes without success
        if last_error_resp:
            return last_error_resp
        else:
            return jsonify({"error": "사용 가능한 API 키가 없습니다. 키를 추가해주세요."}), 403

    except Exception as general_e:
        import traceback
        error_traceback = traceback.format_exc()
        _debug_trace(f"General Error: {general_e}")
        _debug_trace(f"Traceback: {error_traceback}")
        _log_error_to_file(f"General Error: {general_e}", error_traceback)
        return jsonify({"error": str(general_e), "traceback": error_traceback}), 500

  except Exception as outermost_e:
    import traceback
    error_traceback = traceback.format_exc()
    _debug_trace(f"OUTERMOST Error: {outermost_e}")
    _debug_trace(f"Traceback: {error_traceback}")
    _log_error_to_file(f"OUTERMOST Error: {outermost_e}", error_traceback)
    return jsonify({"error": str(outermost_e), "traceback": error_traceback}), 500

def _execute_analysis(api_key, ctx):
    """
    Helper function to perform the actual YouTube API calls.
    Returns (result_dict, status_code).
    """
    _debug_trace("_execute_analysis ENTERED")
    api_cost = 0
    videos = []
    
    # Unpack Context
    search_keyword = ctx.get('search_keyword')
    channel_input = ctx.get('channel_input')
    region_params = ctx.get('region_params')
    keyword_published_after = ctx.get('keyword_published_after')
    keyword_published_before = ctx.get('keyword_published_before')
    search_video_duration = ctx.get('search_video_duration')
    exclude_korean = ctx.get('exclude_korean', False)
    country_code = ctx.get('country_code', 'all')
    target_count = int(ctx.get('target_count', 50))
    
    # Robust numeric conversion for subscriber filters
    def _to_int(val, default):
        if val is None or val == "" or val == "null": return default
        try: return int(val)
        except: return default

    min_subs = _to_int(ctx.get('min_subs'), 0)
    max_subs = ctx.get('max_subs')
    if max_subs is None or max_subs == "" or max_subs == "null" or max_subs == "inf":
        max_subs = float('inf')
    else:
        try: max_subs = int(max_subs)
        except: max_subs = float('inf')

    search_filter_mode = ctx.get('search_filter_mode', 'none')
    video_duration = ctx.get('video_duration', 'any')
    published_after = ctx.get('published_after')
    published_before = ctx.get('published_before')
    user_email = ctx.get('user_email', '')
    next_page_token = ctx.get('next_page_token')
    search_order = ctx.get('order') # Extract order from context
    
    # --- Iterative Loop Start ---
    final_analyzed_videos = []
    cumulative_fetched = 0
    cumulative_filtered = 0
    average_views = 0
    
    # [ADAPTIVE FETCHING & UNIFIED LOOP]
    # [v4.1.8] target_count 기반으로 루프 횟수 동적 조절 (기존 고정 3회 → target_count/50 기반)
    target_candidates = 50
    adaptive_attempts = 0
    max_adaptive_attempts = max(3, target_count // target_candidates + 2)  # target_count=200→6회, 500→12회
    
    # [OPTIMIZATION RESTORED] Append '#shorts' to the keyword when searching for shorts.
    # This prevents overcalling the API by ensuring the initial 50 candidates are predominantly shorts.
    if search_filter_mode == 'short_strict' and search_keyword:
         if "#shorts" not in search_keyword.lower():
             search_keyword = f"{search_keyword} #shorts"
             _debug_trace(f"Injected #shorts into keyword: {search_keyword}")
    _debug_trace(f"ADAPTIVE UNIFIED LOOP START: target={target_candidates} candidates/page, token={next_page_token}")
    
    import isodate
    
    valid_videos = []
    filter_stats = {} # Shared stats across all loops
    current_token = next_page_token
    total_fetched = 0
    subscriber_filtered_count = 0
    
    while total_fetched < target_count and adaptive_attempts < max_adaptive_attempts:
        adaptive_attempts += 1
        _debug_trace(f"--- LOOP ITERATION {adaptive_attempts} | Valid so far: {len(valid_videos)} ---")
        
        videos = []
        cost = 0
        loop_stats = {}
        next_token = None
        
        # 1. SEARCH PHASE
        if not channel_input:
            if not search_keyword:
                # Trending
                videos, next_token, cost, loop_stats = youtube_api.search_trending_videos(
                    api_key=api_key,
                    limit=target_candidates,
                    region_params=region_params,
                    published_after=keyword_published_after,
                    published_before=keyword_published_before,
                    video_duration=search_video_duration,
                    exclude_korean=exclude_korean,
                    require_korean=(country_code == 'KR'),
                    page_token=current_token
                )
                api_cost += cost
            else:
                # Keyword
                videos, next_token, cost, loop_stats = youtube_api.search_videos_by_keyword(
                    search_keyword,
                    api_key=api_key,
                    target_count=target_candidates, 
                    published_after=keyword_published_after,
                    published_before=keyword_published_before,
                    region_params=region_params,
                    require_korean=(country_code == 'KR'),
                    exclude_korean=exclude_korean,
                    video_duration=search_video_duration,
                    page_token=current_token,
                    order=search_order if search_order else 'relevance'
                )
                api_cost += cost
                
            # Merge search-level stats
            for k, v in loop_stats.items():
                filter_stats[k] = filter_stats.get(k, 0) + v
                
            total_fetched += loop_stats.get('fetched', len(videos))
            
            # --- Early Exit if Search fails ---
            if not videos:
                _debug_trace("Search returned no more videos, breaking loop.")
                current_token = next_token
                break
                
            # 2. DURATION FILTER PHASE (Only if shorts/long strict)
            if search_filter_mode in ('short_strict', 'long_strict'):
                v_ids = [v['video_id'] for v in videos]
                video_details_stats, s_cost = youtube_api.get_video_stats(v_ids, api_key=api_key)
                api_cost += s_cost
                filtered_by_duration = []
                for v in videos:
                    s = video_details_stats.get(v['video_id'])
                    if s:
                        try:
                            dur_str = s.get('duration','')
                            v['duration'] = dur_str
                            dur = isodate.parse_duration(dur_str).total_seconds()
                            v['duration_sec'] = dur
                            if search_filter_mode == 'short_strict' and dur <= 60:
                                filtered_by_duration.append(v)
                            elif search_filter_mode == 'long_strict' and dur > 60:
                                filtered_by_duration.append(v)
                            else:
                                filter_stats["duration_filtered"] = filter_stats.get("duration_filtered", 0) + 1
                        except:
                            filtered_by_duration.append(v)
                    else:
                        filter_stats["unavailable_filtered"] = filter_stats.get("unavailable_filtered", 0) + 1
                videos = filtered_by_duration
            
        else:
            # Channel Search (usually doesn't loop adaptive, but kept compatible)
            channel_id = youtube_api.resolve_channel_id(channel_input, api_key=api_key)
            if not channel_id:
                return ({"error": "유효하지 않은 채널명 또는 ID입니다."}, 400)
            
            videos, next_token, cost = youtube_api.get_recent_videos(
                api_key, channel_id, max_results=target_candidates, page_token=current_token
            )
            api_cost += cost
            total_fetched += len(videos)
            
            if published_after or published_before:
                from datetime import datetime, timezone
                published_filtered_count = 0
                for v in videos:
                    if isinstance(v.get('published_at'), str) and v['published_at']:
                        try: v['dt'] = isodate.parse_datetime(v['published_at'])
                        except: v['dt'] = datetime.min.replace(tzinfo=timezone.utc)
                    elif 'published_at' in v:
                        v['dt'] = v['published_at']
                    else:
                        v['dt'] = datetime.min.replace(tzinfo=timezone.utc)
                
                original_videos_count = len(videos)
                def is_in_range(v):
                    dt = v.get('dt', datetime.min.replace(tzinfo=timezone.utc))
                    if published_after and dt < published_after: return False
                    if published_before and dt > published_before: return False
                    return True
                    
                videos = [v for v in videos if is_in_range(v)]
                published_filtered_count = original_videos_count - len(videos)
                filter_stats["published_after_filtered"] = filter_stats.get("published_after_filtered", 0) + published_filtered_count
                
        # Update token for next loop BEFORE we skip due to empty videos
        current_token = next_token
        
        # If videos are empty after duration/channel filter, continue to get next page
        if not videos:
            if not current_token: 
                _debug_trace("No more pages available AND current batch empty. Breaking loop.")
                break # No more pages
            _debug_trace("Current batch empty after filtering. Continuing to next page.")
            continue

        # 3. ANALYSIS PHASE (Stats & Subs)
        v_ids = [v['video_id'] for v in videos]
        stats_map, cost = youtube_api.get_video_stats(v_ids, api_key) # Might be redundant if duration filtered, but cached in API or needed for non-duration searches
        api_cost += cost
        
        c_ids = list(set([v['channel_id'] for v in videos]))
        c_subs_map = {}
        for i in range(0, len(c_ids), 50):
            chunk = c_ids[i:i+50]
            subs, cost = youtube_api.get_channel_subscribers(chunk, api_key)
            api_cost += cost
            c_subs_map.update(subs)
            
        # Apply final Subscriber & Language filters
        current_valid = []
        subscriber_filtered_chunk_count = 0
        for v in videos:
            # Inject stats for later use
            stat = stats_map.get(v['video_id'], {})
            if stat:
                v['view_count'] = stat.get('view_count', 0)
                v['like_count'] = stat.get('like_count', 0)
                v['comment_count'] = stat.get('comment_count', 0)
                if 'duration' in stat:
                    v['duration'] = stat['duration']
                    try:
                        import isodate
                        v['duration_sec'] = isodate.parse_duration(stat['duration']).total_seconds()
                    except:
                        pass
                
            subs = c_subs_map.get(v['channel_id'])
            if subs is not None:
                v['subscriber_count'] = subs
                if not (min_subs <= subs <= max_subs):
                    subscriber_filtered_chunk_count += 1
                    continue
                    
            # Move language checking out of the subs block
            if exclude_korean and youtube_api.is_contains_korean(v['title']):
                filter_stats["language_filtered"] = filter_stats.get("language_filtered", 0) + 1
                continue
                    
            current_valid.append(v)
            
        filter_stats["subscriber_filtered"] = filter_stats.get("subscriber_filtered", 0) + subscriber_filtered_chunk_count
        filter_stats["raw_valid_candidates"] = filter_stats.get("raw_valid_candidates", 0) + len(current_valid)

        # 3. ANALYSIS PHASE (Stats & Subs) - NOW INSIDE THE LOOP
        if current_valid:
            if not channel_input:
                res = youtube_api.analyze_search_results(current_valid, {}, api_key=api_key) # stats_map already injected
            else:
                res = youtube_api.analyze_trends(current_valid, {})
                average_views = res['average_views']
                
            surging_chunk = res['surging_videos']
            surge_filtered_count = len(current_valid) - len(surging_chunk)
            filter_stats["low_efficiency_filtered"] = filter_stats.get("low_efficiency_filtered", 0) + surge_filtered_count
            
            valid_videos.extend(surging_chunk)

        filter_stats["valid"] = len(valid_videos) # Update final tracked valid count
        _debug_trace(f"Surge-filtered this loop: added {len(surging_chunk) if current_valid else 0} surging videos. Total valid: {len(valid_videos)}")

        # Stop loop early if we ran out of pages
        if not current_token:
            _debug_trace("No more next_token, ending adaptive loop.")
            break

    # --- End of Unified Adaptive Fetching Loop ---

    stats = filter_stats
    _debug_trace(f"ADAPTIVE FETCH COMPLETED. Final Stats: {stats}")

    analyzed_videos = valid_videos # Already analyzed and filtered in the loop

    if not analyzed_videos:
        # Return empty but with next token and stats to explain why
        return ({
            "average_views": 0,
            "videos": [],
            "current_usage": update_usage(api_key, api_cost),
            "api_cost": api_cost,
            "total_candidates": total_fetched, # Raw candidates
            "filtered_count": stats.get("raw_valid_candidates", 0), # Analyze able
            "stats": stats, # Pass breakdown
            "next_page_token": current_token
        }, 200)

    # Sort based on user selection
    if search_order == 'viewCount' and analyzed_videos:
        # Sort by actual view count descending
        analyzed_videos.sort(key=lambda x: x.get('view_count', 0), reverse=True)
    elif analyzed_videos:
        # Default: sort by surge_factor descending (None = unknown → put at end)
        analyzed_videos.sort(key=lambda x: x.get('surge_factor') or 0, reverse=True)
    
    # --- Free Plan Result Limit ---
    result_limit = subscription.get_result_limit(user_email)
    videos_to_return = analyzed_videos
    plan_info = subscription.get_plan_info(user_email)
    
    if result_limit and len(analyzed_videos) > result_limit:
        _debug_trace(f"Free Plan Limit: Truncating results from {len(analyzed_videos)} to {result_limit}")
        videos_to_return = analyzed_videos[:result_limit]
    _debug_trace(f"ANALYSIS COMPLETE: analyzed_count={len(analyzed_videos)}, returning={len(videos_to_return)}, total_candidates={total_fetched}, token={current_token}")

    try:
        subscription.increment_usage(user_email)
        current_usage = update_usage(api_key, api_cost)
    except Exception as e:
        print(f"[WARN] Error during final usage update: {e}")
        current_usage = 0
    
    return ({
        "average_views": average_views,
        "videos": videos_to_return,
        "current_usage": current_usage,
        "api_cost": api_cost,
        "total_candidates": total_fetched,
        "filtered_count": len(valid_videos),
        "stats": stats, # RETURN STATS TO FRONTEND
        "corrected_keyword": ctx.get('corrected_keyword'),
        "translated_keyword": ctx.get('search_keyword') if ctx.get('target_lang') else None,
        "next_page_token": current_token,
        "active_api_key": api_key, # Return the key that was actually used
        "plan_info": plan_info, # Include plan info for frontend UI
        "total_analyzed": len(analyzed_videos) # Total before plan limit truncation
    }, 200)

    # --- Iterative Loop End ---

@app.route('/analyze_video', methods=['POST'])
def analyze_video():
    """
    Analyzes a specific video for details (transcript, duration, etc).
    """
    if not session.get('user_info'):
        return jsonify({"error": "로그인이 필요합니다."}), 401
    # Premium check
    user_email = session['user_info'].get('email', '')
    if not subscription.is_premium(user_email):
        return jsonify({"error": "PREMIUM_REQUIRED", "message": "프리미엄 사용자만 영상 분석이 가능합니다."}), 403
    data = request.get_json()
    video_id = data.get('video_id')
    api_key_input = data.get('api_key')
    
    if not video_id:
        return jsonify({"status": "error", "message": "동영상 ID가 제공되지 않았습니다."}), 400

    # 1. Try to get credentials from session
    credentials = None
    if 'credentials' in session:
        credentials = google.oauth2.credentials.Credentials(**session['credentials'])

    # 2. Try to get API Key
    api_key = None
    
    # Priority: Input -> Session User Prefs -> Env
    if api_key_input:
        api_key = api_key_input
    
    if not api_key:
        user_info = session.get('user_info')
        if user_info and 'email' in user_info:
             api_key = get_user_api_key(user_info['email'])
    
    if not api_key:
        api_key = os.getenv("YOUTUBE_API_KEY")

    if not credentials and not api_key:
        return jsonify({"status": "error", "message": "로그인이 필요하거나 API Key가 없습니다."}), 401
        
    try:
        _user_gemini = get_user_gemini_key(session.get('user_info', {}).get('email', ''))
        details = youtube_api.get_video_details(video_id, api_key=api_key, credentials=credentials, gemini_key=_user_gemini)
        
        # Record 1 quota point for video details/transcript call
        if api_key:
            update_usage(api_key, 1)
        _increment_gemini_use(user_email)  # 환불 체크용 Gemini 사용 카운터
        _log_usage(
            user_email, 'analyze_video',
            video_id=video_id,
            has_transcript=bool(details.get('transcript')) if isinstance(details, dict) else None,
        )
        return jsonify({"status": "success", "details": details})
    except Exception as e:
        import traceback
        error_traceback = traceback.format_exc()
        print(f"Video analysis error: {e}")
        print(error_traceback)
        return jsonify({
            "status": "error", 
            "message": f"동영상 분석 중 오류가 발생했습니다: {str(e)}",
            "traceback": error_traceback
        }), 500

@app.route('/api/analyze_transcript', methods=['POST'])
def analyze_transcript():
    """
    Analyzes a YouTube video transcript using Gemini.
    """
    if not session.get('user_info'):
        return jsonify({"error": "로그인이 필요합니다."}), 401
    # Premium check
    user_email = session['user_info'].get('email', '')
    if not subscription.is_premium(user_email):
        return jsonify({"error": "PREMIUM_REQUIRED", "message": "프리미엄 사용자만 AI 분석이 가능합니다."}), 403
        
    data = request.get_json()
    transcript = data.get('transcript')
    
    if not transcript or len(transcript.strip()) < 10:
        return jsonify({"status": "error", "message": "분석할 대본 내용이 부족합니다."}), 400

    user_email = session['user_info'].get('email', '')
    gemini_api_key = get_user_gemini_key(user_email)
    if not gemini_api_key:
        return jsonify({"status": "error", "message": "Gemini API Key를 마이페이지에서 먼저 등록해주세요."}), 400

    try:
        from google import genai
        client = genai.Client(api_key=gemini_api_key)
        
        prompt = f"""
        다음은 유튜브 영상의 자막(대본)입니다. 내용을 분석하여 다음 JSON 양식에 맞게 반환해 주세요.

        1. language: 원본 자막의 주요 언어 (예: "Korean", "English", "Japanese" 등)
        2. translation_needed: 원본이 한국어가 아니라면 true, 한국어라면 false
        3. style_format: 영상의 형식과 어조 (다큐멘터리, 브이로그, 강의, 리뷰, 빠른 템포, 차분함 등)
        4. summary_ko: 전체 내용의 핵심 요약 (한국어로 3~4문장)
        5. key_points: 가장 중요한 핵심 내용 3가지 (한국어로 배열 형태)

        [대본 내용 시작]
        {transcript[:15000]} # 최대 15000자까지만 분석 (비용/성능 최적화)
        [대본 내용 끝]
        """
        
        # Using structured output feature
        from pydantic import BaseModel
        class TranscriptAnalysis(BaseModel):
            language: str
            translation_needed: bool
            style_format: str
            summary_ko: str
            key_points: list[str]

        response = client.models.generate_content(
            model='gemini-2.5-flash',
            contents=prompt,
            config={
                'response_mime_type': 'application/json',
                'response_schema': TranscriptAnalysis,
                'temperature': 0.2
            }
        )
        
        # Already validated JSON string matching the schema if we use structured outputs
        import json
        analysis_result = json.loads(response.text)
        _increment_gemini_use(user_email)
        _log_usage(
            user_email, 'analyze_transcript',
            input_length=len(transcript or ''),
            language=analysis_result.get('language') if isinstance(analysis_result, dict) else None,
        )
        return jsonify({"status": "success", "analysis": analysis_result})

    except Exception as e:
        print(f"Gemini Analysis Error: {e}")
        return jsonify({"status": "error", "message": f"AI 분석 중 오류 발생: {str(e)}"}), 500

@app.route('/api/translate_transcript', methods=['POST'])
def translate_transcript():
    """
    Translates a YouTube video transcript to Korean using Gemini.
    """
    if not session.get('user_info'):
        return jsonify({"error": "로그인이 필요합니다."}), 401
    
    # Premium check
    user_email = session['user_info'].get('email', '')
    if not subscription.is_premium(user_email):
        return jsonify({"error": "PREMIUM_REQUIRED", "message": "프리미엄 사용자만 AI 대본 번역이 가능합니다."}), 403
        
    data = request.get_json()
    transcript = data.get('transcript')
    
    if not transcript or len(transcript.strip()) < 10:
        return jsonify({"status": "error", "message": "번역할 대본 내용이 부족합니다."}), 400

    gemini_api_key = get_user_gemini_key(user_email)
    if not gemini_api_key:
        return jsonify({"status": "error", "message": "Gemini API Key를 마이페이지에서 먼저 등록해주세요."}), 400

    try:
        from google import genai
        client = genai.Client(api_key=gemini_api_key)
        
        prompt = f"""
        다음은 유튜브 영상의 자막(대본)입니다. 내용을 읽기 쉽고 자연스러운 한국어로 번역해 주세요.
        - 전문 용어는 문맥에 맞게 번역하세요.
        - 대화체나 구어체가 섞여 있다면 그 느낌을 최대한 살려주세요.
        - 내용이 너무 길 경우 끊어서 읽기 편하게 적절히 문단 나누기를 해주세요.

        [대본 내용 시작]
        {transcript[:15000]} # 최대 15000자까지만 번역 (비용/성능 최적화)
        [대본 내용 끝]
        """
        
        response = client.models.generate_content(
            model='gemini-2.5-flash',
            contents=prompt,
            config={
                'temperature': 0.1
            }
        )

        translation_result = response.text

        # 환불 조건 체크용 Gemini 사용 카운터 + 상세 로그
        _increment_gemini_use(user_email)
        _log_usage(
            user_email, 'translate_transcript',
            input_length=len(transcript or ''),
            output_length=len(translation_result or ''),
        )

        return jsonify({"status": "success", "translation": translation_result})
        
    except Exception as e:
        import traceback
        error_traceback = traceback.format_exc()
        print(f"Gemini API Error: {e}")
        print(error_traceback)
        
        # 할당량 초과(429) 에러 처리
        error_str = str(e).lower()
        if "429" in error_str or "quota" in error_str or "rate limit" in error_str:
            friendly_msg = "현재 접속자가 많아 AI가 답변을 준비하기 바쁩니다 (일시적 사용량 초과). 약 1분 뒤에 다시 시도해 주세요 ⏳"
        else:
            friendly_msg = f"AI 분석 중 오류가 발생했습니다: {str(e)}"
            
        return jsonify({
            "status": "error",
            "message": friendly_msg
        }), 500

@app.route('/api/health')
def health_check():
    """Health check endpoint to verify DB connection and Environment."""
    status = {
        "status": "ok",
        "db": "connected" if database.db else "disconnected",
        "firebase_config_present": bool(os.getenv("FIREBASE_CONFIG")),
        "api_key_present": bool(os.getenv("YOUTUBE_API_KEY")),
        "client_secret_present": os.path.exists(CLIENT_SECRETS_FILE)
    }
    return jsonify(status)

# --- Chatbot REST API ---
@app.route('/api/contact_inquiry', methods=['POST'])
def contact_inquiry_api():
    """챗봇 문의 폼 제출 → 텔레그램 알림"""
    data = request.get_json() or {}
    name = data.get('name', '').strip() or '(미입력)'
    email = data.get('email', '').strip()
    message = data.get('message', '').strip()

    if not email or not message:
        return jsonify({'ok': False, 'error': 'missing fields'}), 400

    tg_msg = (
        f"📬 <b>챗봇 문의 접수</b>\n"
        f"━━━━━━━━━━━━━━\n"
        f"👤 이름: {name}\n"
        f"📧 이메일: {email}\n"
        f"━━━━━━━━━━━━━━\n"
        f"💬 문의내용:\n{message[:500]}\n"
        f"━━━━━━━━━━━━━━\n"
        f"👉 위 이메일로 직접 답변해주세요!"
    )
    threading.Thread(target=send_telegram_notification, args=(tg_msg,), daemon=True).start()
    print(f"[ContactInquiry] 문의 접수: email={email}, name={name}")
    return jsonify({'ok': True})

@app.route('/api/chatbot_history', methods=['GET'])
def chatbot_history_api():
    """챗봇 이전 대화 이력 반환 — 페이지 새로고침 후 복원용"""
    visitor_id = request.args.get('visitor_id', '')
    if not visitor_id:
        return jsonify({'history': []}), 200
    try:
        chat_data = db.get_chat_session(visitor_id)
    except Exception:
        chat_data = None
    if not chat_data:
        return jsonify({'history': []}), 200

    result = []
    for h in chat_data.get('history', []):
        role = h.get('role', 'user')
        parts = h.get('parts', [])
        text = ''
        image = None
        for p in parts:
            if isinstance(p, str):
                text += p
            elif isinstance(p, dict) and p.get('type') == 'image':
                image = p.get('data', '')
        result.append({
            'role': role,  # 'user' or 'model'
            'text': text,
            'image': image,
            'timestamp': h.get('timestamp', 0)
        })
    return jsonify({'history': result}), 200

@app.route('/api/chatbot', methods=['POST'])
def chatbot_api():
    import traceback as _tb
    data = request.get_json() or {}
    visitor_id = data.get('visitor_id', request.remote_addr)
    user_msg = data.get('message', '').strip()
    image_b64 = data.get('image')

    # Rate Limit: visitor_id 기준 분당 20회
    if not _check_rate_limit(f'chatbot:{visitor_id}', limit=20, window=60):
        return jsonify({'reply': '잠시 후 다시 시도해 주세요. (분당 20회 제한)'}), 429

    if not user_msg and not image_b64:
        return jsonify({'reply': ''}), 200

    # Load or create session from DB
    session_id = visitor_id
    try:
        chat_data = db.get_chat_session(session_id)
    except Exception as e:
        print(f"[Chatbot DB Error] {e}")
        chat_data = None
    if not chat_data:
        chat_data = {'mode': 'AI', 'history': [], 'status': 'online',
                     'created_at': int(time.time()), 'last_active': int(time.time())}

    # Append user message to history (text + image)
    user_parts = []
    if user_msg:
        user_parts.append(user_msg)
    if image_b64:
        user_parts.append({'type': 'image', 'data': image_b64})
    if user_parts:
        chat_data['history'].append({'role': 'user', 'parts': user_parts, 'timestamp': int(time.time())})
    chat_data['last_active'] = int(time.time())

    gemini_api_key = os.getenv("GEMINI_API_KEY")
    if not gemini_api_key:
        return jsonify({'reply': '시스템 오류: AI API Key가 설정되지 않았습니다.'}), 200

    def _build_gemini_part(p):
        """히스토리 파트를 Gemini API 형식으로 변환"""
        if isinstance(p, str):
            return {"text": p} if p else None
        if isinstance(p, dict) and p.get('type') == 'image':
            raw = p.get('data', '')
            if ',' in raw:
                header, b64 = raw.split(',', 1)
                mime = header.split(':')[1].split(';')[0] if ':' in header else 'image/jpeg'
            else:
                b64, mime = raw, 'image/jpeg'
            return {"inline_data": {"mime_type": mime, "data": b64}}
        return None

    try:
        # Build multimodal contents from history
        contents = []
        for h in chat_data['history'][-10:]:
            r = 'user' if h['role'] == 'user' else 'model'
            parts = [_build_gemini_part(p) for p in h.get('parts', [])]
            parts = [p for p in parts if p]  # None 제거
            if parts:
                contents.append({"role": r, "parts": parts})

        if not contents:
            contents = [{"role": "user", "parts": [{"text": user_msg or "안녕"}]}]

        from google import genai as _g
        from google.genai import types as _t
        _client = _g.Client(api_key=gemini_api_key)
        response = _client.models.generate_content(
            model='gemini-2.5-flash',
            contents=contents,
            config=_t.GenerateContentConfig(system_instruction=SYSTEM_PROMPT)
        )
        reply = response.text if response and response.text else '죄송합니다, 잠시 후 다시 시도해주세요.'
        reply = reply.replace('**', '').replace('## ', '').replace('# ', '')
    except Exception as e:
        print(f"[Chatbot REST Error] {type(e).__name__}: {e}")
        _tb.print_exc()
        reply = '죄송합니다, 처리 중 오류가 발생했습니다. 잠시 후 다시 시도해주세요.'

    # Save history
    chat_data['history'].append({'role': 'model', 'parts': [reply], 'timestamp': int(time.time())})
    chat_data['last_active'] = int(time.time())
    try:
        db.save_chat_session(session_id, chat_data)
    except Exception as e:
        print(f"[Chatbot DB Save Error] {e}")

    # ── 관리자에게 실시간 emit ──────────────────────────────────────
    nickname = chat_data.get('nickname', '')
    try:
        # 1) 사용자 메시지 전달
        if user_msg or image_b64:
            socketio.emit('new_message_to_admin', {
                'session_id': session_id,
                'sender': 'user',
                'message': user_msg,
                'image': image_b64,
                'mode': chat_data.get('mode', 'AI'),
                'nickname': nickname,
                'email': chat_data.get('email', data.get('email', '')),
                'timestamp': int(time.time())
            }, room='admin_room')
        # 2) 봇 응답 전달
        socketio.emit('new_message_to_admin', {
            'session_id': session_id,
            'sender': 'bot',
            'message': reply,
            'mode': 'AI',
            'nickname': nickname,
            'email': chat_data.get('email', data.get('email', '')),
            'timestamp': int(time.time())
        }, room='admin_room')
    except Exception as e:
        print(f"[Admin Emit Error] {e}")

    return jsonify({'reply': reply}), 200

# --- Telegram Notification Helper ---
def send_telegram_notification(message):
    """텔레그램 봇으로 알림 메시지 전송"""
    bot_token = os.getenv('TELEGRAM_BOT_TOKEN')
    chat_id = os.getenv('TELEGRAM_CHAT_ID')
    if not bot_token or not chat_id:
        _debug_trace("[Telegram] BOT_TOKEN or CHAT_ID not configured. Skipping.")
        return
    try:
        url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
        payload = {
            'chat_id': chat_id,
            'text': message,
            'parse_mode': 'HTML'
        }
        resp = requests.post(url, json=payload, timeout=5)
        if resp.status_code == 200:
            _debug_trace("[Telegram] Notification sent successfully.")
        else:
            _debug_trace(f"[Telegram] Failed: {resp.status_code} {resp.text}")
    except Exception as e:
        _debug_trace(f"[Telegram] Error sending notification: {e}")

# --- Chatbot & SocketIO Logic ---
sid_to_visitor = {}

@socketio.on('connect')
def handle_connect():
    role = request.args.get('role', '')
    if role == 'admin':
        # Admin connections should NOT create chat sessions
        _debug_trace(f"[Chatbot] Admin socket connected {request.sid}")
        return
    
    visitor_id = request.args.get('visitor_id')
    nickname = request.args.get('nickname', '')
    email = request.args.get('email', '')
    if not visitor_id:
        visitor_id = request.sid
    
    join_room(visitor_id)
    sid_to_visitor[request.sid] = visitor_id
    session_id = visitor_id
    # Check if this session already exists in DB
    existing_session = db.get_chat_session(session_id)
    if existing_session:
        # Restore session
        chat_sessions[session_id] = existing_session
        chat_sessions[session_id]['status'] = 'online'
        if nickname:
            chat_sessions[session_id]['nickname'] = nickname
        if email:
            chat_sessions[session_id]['email'] = email
        _debug_trace(f"[Chatbot] User reconnected {session_id}")
    else:
        # Initialize session state for user
        new_session = {
            'mode': 'AI',
            'history': [],
            'status': 'online',
            'nickname': nickname,
            'email': email,
            'created_at': int(time.time()),
            'last_active': int(time.time())
        }
        chat_sessions[session_id] = new_session
        db.save_chat_session(session_id, new_session)
        # 관리자에게 신규 유저 연결 알림 (첫 메시지 전에도 사이드바에 즉시 표시)
        socketio.emit('user_connected', {
            'session_id': session_id,
            'nickname': nickname,
            'email': email
        }, room='admin_room')
        _debug_trace(f"[Chatbot] User connected {session_id} nickname={nickname}")
        emit('bot_reply', {'message': '안녕하세요! 튜브업 고객센터입니다. 무엇을 도와드릴까요? 😊'})

@socketio.on('disconnect')
def handle_disconnect():
    # Skip if this was an admin socket
    if request.sid not in sid_to_visitor:
        return
    visitor_id = sid_to_visitor.pop(request.sid, None)
    if not visitor_id:
        return
    session_id = visitor_id
    if session_id in chat_sessions:
        chat_sessions[session_id]['last_active'] = int(time.time())
        db.save_chat_session(session_id, chat_sessions[session_id])
    _debug_trace(f"[Chatbot] Socket disconnected (polling) {session_id} - no offline alert")

@socketio.on('user_closed_chat')
def handle_user_closed_chat():
    """사용자가 X 버튼으로 챗봇을 명시적으로 닫을 때만 오프라인 알림 전송"""
    visitor_id = sid_to_visitor.get(request.sid)
    if not visitor_id:
        return
    session_id = visitor_id
    if session_id in chat_sessions:
        chat_sessions[session_id]['status'] = 'offline'
        chat_sessions[session_id]['last_active'] = int(time.time())
        db.save_chat_session(session_id, chat_sessions[session_id])
    socketio.emit('user_disconnected', {'session_id': session_id}, room='admin_room')
    _debug_trace(f"[Chatbot] User closed chat {session_id}")

@socketio.on('ping_alive')
def handle_ping_alive(data):
    """Heartbeat - 소켓 연결 유지 및 세션 온라인 상태 갱신"""
    visitor_id = data.get('visitor_id') or sid_to_visitor.get(request.sid)
    if not visitor_id:
        return
    # sid_to_visitor 매핑 보장
    sid_to_visitor[request.sid] = visitor_id
    if visitor_id not in (s for s in [visitor_id] if visitor_id in chat_sessions):
        existing = db.get_chat_session(visitor_id)
        if existing:
            chat_sessions[visitor_id] = existing
    if visitor_id in chat_sessions:
        chat_sessions[visitor_id]['status'] = 'online'
        chat_sessions[visitor_id]['last_active'] = int(time.time())
    # visitor_id 방에 join (재연결 후 방 복원)
    join_room(visitor_id)

@socketio.on('user_message')
def handle_user_message(data):
    visitor_id = sid_to_visitor.get(request.sid, request.sid)
    session_id = visitor_id
    user_msg = data.get('message', '')
    image_b64 = data.get('image')
    
    if not user_msg and not image_b64:
        return

    chat_data = chat_sessions.get(session_id)
    if not chat_data:
        chat_data = {'mode': 'AI', 'history': [], 'status': 'online', 'created_at': int(time.time()), 'last_active': int(time.time())}
        chat_sessions[session_id] = chat_data

    # Add to history
    user_parts = []
    if user_msg:
        user_parts.append(user_msg)
    if image_b64:
        user_parts.append({'type': 'image', 'data': image_b64})

    chat_data['history'].append({'role': 'user', 'parts': user_parts, 'timestamp': int(time.time())})
    chat_data['last_active'] = int(time.time())
    db.save_chat_session(session_id, chat_data)

    # Notify admin
    socketio.emit('new_message_to_admin', {
        'session_id': session_id,
        'sender': 'user',
        'message': user_msg,
        'image': image_b64,
        'mode': chat_data['mode'],
        'timestamp': int(time.time())
    }, room='admin_room')

    if chat_data['mode'] == 'AI':
        # Generate AI reply
        gemini_api_key = os.getenv("GEMINI_API_KEY")
        if not gemini_api_key:
            reply = "시스템 오류: AI API Key가 없습니다."
        else:
            try:
                from google.genai import types
                client = genai.Client(api_key=gemini_api_key)
                
                config = types.GenerateContentConfig(
                    system_instruction=SYSTEM_PROMPT
                )
                
                contents = []
                # Append recent dialogue
                for h in chat_data['history'][-10:]:
                    role = h['role']
                    r = 'user' if role == 'user' else 'model'
                    
                    parts_to_send = []
                    for part in h['parts']:
                        if isinstance(part, dict) and part.get('type') == 'image':
                            try:
                                b64_str = part['data'].split(',')[1] if ',' in part['data'] else part['data']
                                img_bytes = base64.b64decode(b64_str)
                                parts_to_send.append(types.Part.from_bytes(data=img_bytes, mime_type="image/jpeg"))
                            except Exception as em:
                                _debug_trace(f"[Image Decode Error] {em}")
                        else:
                            parts_to_send.append(types.Part.from_text(text=str(part)))
                            
                    contents.append(
                        types.Content(role=r, parts=parts_to_send)
                    )

                response = client.models.generate_content(
                    model='gemini-2.5-flash',
                    contents=contents,
                    config=config
                )
                reply = response.text
                
                # Check for handoff trigger text in AI reply
                if "[상담원 연결]" in reply or "상담원 연결을 도와드릴까요" in reply or "직접 문의해 주시면" in reply:
                    emit('handoff_suggested', {})
            except Exception as e:
                _debug_trace(f"[Chatbot AI Error] {e}")
                reply = "죄송합니다, 처리 중 오류가 발생했습니다. 잠시 후 다시 시도해주세요."
        
        chat_data['history'].append({'role': 'model', 'parts': [reply], 'timestamp': int(time.time())})
        chat_data['last_active'] = int(time.time())
        db.save_chat_session(session_id, chat_data)
        
        emit('bot_reply', {'message': reply})
        
        # Notify admin of the bot's reply
        socketio.emit('new_message_to_admin', {
            'session_id': session_id,
            'sender': 'bot',
            'message': reply,
            'mode': 'AI',
            'timestamp': int(time.time())
        }, room='admin_room')

@socketio.on('request_handoff')
def handle_request_handoff():
    visitor_id = sid_to_visitor.get(request.sid, request.sid)
    session_id = visitor_id
    # 메모리에 없으면 DB에서 로드
    chat_data = chat_sessions.get(session_id)
    if not chat_data:
        chat_data = db.get_chat_session(session_id)
        if chat_data:
            chat_sessions[session_id] = chat_data
    if not chat_data:
        chat_data = {'mode': 'AI', 'history': [], 'status': 'online',
                     'nickname': '', 'created_at': int(time.time()), 'last_active': int(time.time())}
        chat_sessions[session_id] = chat_data

    chat_data['mode'] = 'HUMAN'
    chat_data['last_active'] = int(time.time())
    db.save_chat_session(session_id, chat_data)
    emit('bot_reply', {'message': '상담원 연결을 요청하셨습니다. 곧 관리자가 배정됩니다. 잠시만 기다려주세요! 🎧'})
    socketio.emit('handoff_requested', {
        'session_id': session_id,
        'nickname': chat_data.get('nickname', ''),
        'history': chat_data.get('history', [])
    }, room='admin_room')

    # --- 텔레그램 알림 전송 ---
    try:
        nickname = chat_data.get('nickname', '익명')
        # 최근 대화 요약 (최대 3개)
        recent_msgs = []
        for h in chat_data.get('history', [])[-3:]:
            role = '👤 고객' if h['role'] == 'user' else '🤖 봇'
            text = ' '.join(str(p) for p in h.get('parts', []) if isinstance(p, str))
            if text:
                recent_msgs.append(f"{role}: {text[:100]}")
        chat_preview = '\n'.join(recent_msgs) if recent_msgs else '(대화 내역 없음)'
        
        tg_msg = (
            f"🔔 <b>상담원 연결 요청</b>\n"
            f"━━━━━━━━━━━━━━\n"
            f"👤 방문자: {nickname}\n"
            f"🕐 시간: {datetime.now(timezone(timedelta(hours=9))).strftime('%H:%M:%S')}\n"
            f"━━━━━━━━━━━━━━\n"
            f"💬 최근 대화:\n{chat_preview}\n"
            f"━━━━━━━━━━━━━━\n"
            f"👉 관리자 페이지에서 응답해주세요!"
        )
        # 비동기로 전송 (응답 속도에 영향 없도록)
        threading.Thread(target=send_telegram_notification, args=(tg_msg,), daemon=True).start()
    except Exception as e:
        _debug_trace(f"[Telegram Handoff] Error: {e}")

@socketio.on('developer_suggestion')
def handle_developer_suggestion(data):
    suggestion = data.get('suggestion', '')
    image_b64 = data.get('image')
    visitor_id = sid_to_visitor.get(request.sid, request.sid)
    session_id = visitor_id
    _debug_trace(f"[Suggestion] From {session_id}: {suggestion}")
    
    suggestion_data = {
        'session_id': session_id,
        'suggestion': suggestion,
        'image': image_b64,
        'nickname': chat_sessions.get(session_id, {}).get('nickname', ''),
        'timestamp': int(time.time()),
        'status': 'new'
    }
    db.save_suggestion(session_id, suggestion_data)
    
    socketio.emit('new_suggestion', suggestion_data, room='admin_room')
    emit('bot_reply', {'message': '소중한 건의사항 감사합니다! 개발팀에 잘 전달되었습니다. 💡 개선을 위해 꼼꼼히 검토하겠습니다!'})

# --- Admin Chat Logic ---
@socketio.on('admin_join')
def handle_admin_join():
    join_room('admin_room')
    emit('active_sessions', {'sessions': {k: v['mode'] for k, v in chat_sessions.items()}})
    _debug_trace("[Chatbot] Admin connected to admin_room")

@socketio.on('admin_message')
def handle_admin_message(data):
    target_sid = data.get('session_id')
    msg = data.get('message')
    if target_sid and msg:
        chat_data = chat_sessions.get(target_sid)
        if chat_data:
            chat_data['mode'] = 'HUMAN' # Lock into human mode
            chat_data['history'].append({'role': 'admin', 'parts': [msg], 'timestamp': int(time.time()), 'sender': 'Admin'})
            chat_data['last_active'] = int(time.time())
            db.save_chat_session(target_sid, chat_data)
            socketio.emit('admin_reply', {'message': msg}, to=target_sid)

# --- Admin Chat Route & APIs ---
@app.route('/api/ping', methods=['POST'])
def api_ping():
    user_info = session.get('user_info')
    if user_info and user_info.get('email'):
        # [v4.5.2] 웹 접속 전용 dict에 기록
        realtime_active_web_users[user_info['email'].lower().strip()] = time.time()
    return jsonify({"status": "ok"})

@app.route('/api/ping-local', methods=['POST'])
def api_ping_local():
    """로컬앱(영상생성기)에서 실시간 접속 집계용 ping."""
    data = request.get_json(silent=True) or {}
    token = data.get('token', '')
    email = data.get('email', '').strip().lower()
    scheduler_secret = os.environ.get('SCHEDULER_SECRET', '')
    if not scheduler_secret or token != scheduler_secret:
        return jsonify({"status": "unauthorized"}), 403
    if not email:
        return jsonify({"status": "no email"}), 400
    # [v4.5.2] 영상생성기 접속 전용 dict에 기록 (웹과 분리)
    _now_ts = time.time()
    realtime_active_local_users[email] = _now_ts

    # [admin] 영상생성기 "실행 중" 최신 시각도 함께 persist.
    #   기존엔 대본생성/영상완료 같은 특정 API 트리거에만 박혔는데, 형님 요청대로
    #   로컬앱(=영상생성기) heartbeat 자체를 "실행" 기준으로 잡음.
    #   Firebase write 폭주 방지 — 5분(300초) throttle.
    try:
        if _now_ts - _last_local_run_persist.get(email, 0) >= 300:
            _last_local_run_persist[email] = _now_ts
            _data_pl = subscription.load_data()
            if email in _data_pl:
                from datetime import datetime as _dt_pl, timezone as _tz_pl, timedelta as _td_pl
                _kst_pl = _tz_pl(_td_pl(hours=9))
                _data_pl[email]['last_video_maker_run'] = _dt_pl.now(_kst_pl).isoformat(timespec='seconds')
                subscription.save_data(_data_pl)
    except Exception as _e_pl:
        print(f"[PING-LOCAL] last_run persist error for {email}: {_e_pl}")

    return jsonify({"status": "ok"})

@app.route('/admin_users')
def admin_users_page():
    if not session.get('is_admin'):
        return redirect('/admin_login')
    return render_template('admin_users.html')

@app.route('/api/admin/users')
def api_admin_users():
    if not session.get('is_admin'):
        return jsonify({"success": False, "error": "unauthorized"}), 401
    try:
        # 캐시 강제 무효화 — 항상 최신 데이터 사용
        subscription._sub_cache['data'] = None
        subscription._sub_cache['expires'] = 0
        data = subscription.load_data()
        # ★ 전체 사용자 만료 체크 — 체험권 + 취소된 유료 구독 모두
        for _email in list(data.keys()):
            subscription.expire_trial_if_needed(_email)
            subscription.expire_subscription_if_needed(_email)  # [v4.9.7] auto_renew=False + 기간 만료 → free
            subscription.clean_stale_payment_fields(_email)  # [v5.0.1] 체험권+결제필드 불일치 자동 정리
        # 만료 처리 후 최신 데이터 다시 로드
        subscription._sub_cache['data'] = None
        subscription._sub_cache['expires'] = 0
        data = subscription.load_data()
        # user_prefs: YouTube API 키, Gemini API 키 등록 여부 확인용
        user_prefs = load_user_prefs()

        # [v5.0.9] email_users 메타 — 일반(이메일/비번) 가입 여부 + 가입 시점.
        # 신호 의미:
        #   email_users doc 존재 = pw_hash 가 있다 = 비밀번호를 친 적 있다 = 일반 가입함 (확정)
        #   email_users 가 subscription_data 보다 늦게 생성됐다 = 그 전엔 구글로 들어왔다 (Case C)
        # → 이 두 신호 조합으로 모든 사용자를 정확히 google/email/둘다 로 분류 가능.
        email_users_meta = {}  # {email: 'YYYY-MM-DD'(created_at)}
        try:
            for _doc in database._ensure_initialized().collection('email_users').stream():
                _did = _doc.id
                if _did.startswith('email_'):
                    _restored = _did[len('email_'):].replace('_at_', '@').replace('_dot_', '.').lower().strip()
                    _d = _doc.to_dict() or {}
                    email_users_meta[_restored] = (_d.get('created_at') or '')[:10]
        except Exception as _e:
            print(f"[admin_users] email_users 조회 실패 (무시): {_e}")

        users = []
        for email, info in data.items():
            plan = str(info.get("plan", "free")).lower().strip()
            # 체험권 사용자: trial_used=True이면 trial 잔여일 확인
            if info.get('trial_used') and not info.get('next_billing_date'):
                remaining = subscription.get_trial_remaining_days(email)
            elif plan in ("premium", "creator"):
                remaining = subscription.get_remaining_days(email)
            else:
                remaining = 0
            # [v5.0.5] 재가입 자동 감지: last_login > withdrawn_at 이면 재가입한 것 → withdrawn_at 제거
            withdrawn_at = info.get('withdrawn_at')
            last_login = info.get('last_login')
            if withdrawn_at and last_login and last_login > withdrawn_at:
                info.pop('withdrawn_at', None)
                _wd, _wu = subscription._get_user(email)
                _wu.pop('withdrawn_at', None)
                subscription.save_data(_wd)
                withdrawn_at = None

            # 가입일: created_at 필드 > daily_usage 최초 키 > premium_since
            created_at = info.get("created_at")
            daily_keys = sorted(info.get("daily_usage", {}).keys()) if info.get("daily_usage") else []
            if not created_at:
                created_at = daily_keys[0] if daily_keys else info.get("premium_since")
            # 마지막 접속일: daily_usage 최신 키 > last_login > active_sessions login_time
            last_active = daily_keys[-1] if daily_keys else None
            if not last_active:
                last_active = info.get('last_login')
            if not last_active:
                try:
                    sess = database.get_data('active_sessions', email.replace('.', '_dot_'))
                    if sess and sess.get('login_time'):
                        last_active = sess['login_time'][:10]  # ISO format → YYYY-MM-DD
                except Exception:
                    pass
            # API 키 등록 여부
            prefs_data = user_prefs.get(email, {})
            youtube_keys = prefs_data.get('api_keys', [])
            # 하위 호환: 단일 api_key 필드
            if not youtube_keys and prefs_data.get('api_key'):
                youtube_keys = [prefs_data['api_key']]
            has_youtube_key = bool(youtube_keys)
            has_gemini_key = bool(prefs_data.get('gemini_api_key', '').strip())
            has_elevenlabs_key = bool(prefs_data.get('elevenlabs_api_key', '').strip())
            has_claude_key = bool(prefs_data.get('claude_api_key', '').strip())

            # [v4.5.2] 실시간 접속: 웹/영상생성기 분리
            _now_ts = time.time()
            is_online_web = (
                email in realtime_active_web_users
                and _now_ts - realtime_active_web_users[email] < 360
            )
            is_online_local = (
                email in realtime_active_local_users
                and _now_ts - realtime_active_local_users[email] < 360
            )
            # 하위호환: 기존 is_online은 둘 중 하나라도 온라인이면 True
            is_online = is_online_web or is_online_local

            # [v5.0.9] 로그인 방식 판별 — 어드민 배지용
            # 1순위 (명시): subscription_data.login_providers 가 비어있지 않으면 그게 source of truth.
            #              관리자가 명시 락 걸어둔 상태이거나 신규 가입자가 자동 기록한 정확한 값.
            # 2순위 (백필): 빈 경우만 pw_hash + 타임라인으로 추정.
            _explicit = info.get('login_providers')
            if _explicit:
                _providers = sorted(set(_explicit))
            else:
                _providers = []
                _em_created = email_users_meta.get(email)  # 일반 가입 시점 (없으면 None)
                _sub_created = (info.get('created_at') or '')[:10]
                if _em_created is not None:
                    _providers.append('email')
                # 구글 신호: email_users 가 없거나, 있어도 subscription 이 더 먼저 생성됐으면 (Case C)
                _has_google_signal = (
                    _em_created is None
                    and (info.get('last_login') or info.get('premium_since') or _sub_created)
                ) or (
                    _em_created and _sub_created and _sub_created < _em_created
                )
                if _has_google_signal:
                    _providers.append('google')
                _providers.sort()

            users.append({
                "email": email,
                "plan": plan,
                "plan_type": info.get("plan_type"),
                "remaining_days": remaining,
                "created_at": created_at,
                "last_active": last_active,
                "premium_since": info.get("premium_since"),
                "auto_renew": info.get("auto_renew", False),
                "cancelled_at": info.get("cancelled_at"),
                # [v5.0.9] 로그인 방식 ('google' / 'email' / 둘 다)
                "login_providers": _providers,
                # [v4.5.9] 탈퇴자 표기용: withdrawn_at 있으면 관리자 페이지에 "탈퇴" 배지 표시
                "withdrawn_at": info.get("withdrawn_at"),
                "has_youtube_key": has_youtube_key,
                "has_gemini_key": has_gemini_key,
                "has_elevenlabs_key": has_elevenlabs_key,
                "has_claude_key": has_claude_key,
                "is_online": is_online,
                "is_online_web": is_online_web,
                "is_online_local": is_online_local,
                # [v4.5.2] 영상생성기에서 대본작성/영상생성을 마지막으로 실행한 날짜
                "last_video_maker_run": info.get("last_video_maker_run"),
                "trial_used": info.get("trial_used", False),
                "trial_machine_id": info.get("trial_machine_id", ""),
                # [v4.8.9] 3일체험 후 실결제 전환 여부 판별용 — 있으면 유료결제 완료
                "next_billing_date": info.get("next_billing_date"),
                "last_payment_amount": info.get("last_payment_amount"),
                # [v4.9.4] 실결제 여부: 포트원 billing_key 또는 PayPal subscription 있으면 실제 결제한 유저
                "has_payment_method": bool(info.get("billing_key") or info.get("paypal_subscription_id")),
                # [v4.9.6] gifted=True 이면 실결제 제외 (무료 증정 계정)
                "gifted": bool(info.get("gifted")),
                # [v5.1.6] 온보딩 설문 — 마케팅 동의 + 유입경로
                "marketing_consent": info.get("marketing_consent"),  # True/False/None(미응답)
                "marketing_consent_at": info.get("marketing_consent_at"),
                "acquisition_source": info.get("acquisition_source"),
                "acquisition_source_other": info.get("acquisition_source_other"),
                "onboarding_survey_completed_at": info.get("onboarding_survey_completed_at"),
            })
        users.sort(key=lambda u: (0 if u['plan'] in ('creator', 'trial') else 1 if u['plan'] == 'premium' else 2, u['email']))
        return jsonify({"success": True, "users": users})
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/admin/usage_logs')
def api_admin_usage_logs():
    """특정 사용자의 Gemini 사용 내역 조회 (어드민 전용).

    Query params:
        email (필수): 조회 대상 이메일
        limit (옵션): 최대 반환 건수 (기본 200, 최대 1000)
    Returns:
        {success, email, count, logs: [{timestamp, feature, ...}, ...]} 최신순
    """
    if not session.get('is_admin'):
        return jsonify({"success": False, "error": "unauthorized"}), 401
    try:
        target_email = (request.args.get('email') or '').strip().lower()
        if not target_email:
            return jsonify({"success": False, "error": "email is required"}), 400
        try:
            limit = min(1000, max(1, int(request.args.get('limit', 200))))
        except (TypeError, ValueError):
            limit = 200

        # Firestore에서 해당 이메일의 로그 조회
        _db = database._ensure_initialized()
        if _db is None:
            return jsonify({"success": False, "error": "db unavailable"}), 503

        from google.cloud.firestore_v1 import Query
        # [v4.7.8] Firestore Timestamp는 항상 UTC로 저장됨 → 클라이언트가 그대로 표시하면 KST 새벽 사용분이 어제로 보임
        # → 응답 단계에서 KST(UTC+9)로 변환하여 isoformat 반환 (관리자페이지 모달에서 KST로 정확히 표시)
        from datetime import timezone as _tz_log, timedelta as _td_log
        _kst_log = _tz_log(_td_log(hours=9))

        def _ts_to_kst_iso(ts):
            if hasattr(ts, 'astimezone'):
                return ts.astimezone(_kst_log).isoformat()
            if hasattr(ts, 'isoformat'):
                return ts.isoformat()
            return ts

        logs = []
        try:
            # 우선 composite index 사용 (email + timestamp DESC) — 가장 효율적
            query = (
                _db.collection('usage_logs')
                .where('email', '==', target_email)
                .order_by('timestamp', direction=Query.DESCENDING)
                .limit(limit)
            )
            for doc in query.stream():
                d = doc.to_dict() or {}
                d['timestamp'] = _ts_to_kst_iso(d.get('timestamp'))
                d.pop('expires_at', None)
                logs.append(d)
        except Exception as idx_err:
            # Composite index가 아직 빌드 중이거나 없으면 fallback:
            # email 필터만 적용 후 Python에서 정렬 (인덱스 없이도 동작)
            err_str = str(idx_err)
            if 'index' in err_str.lower() or 'FAILED_PRECONDITION' in err_str:
                print(f"[USAGE LOGS] Index not ready, falling back to client-side sort: {err_str[:200]}")
                fallback_query = (
                    _db.collection('usage_logs')
                    .where('email', '==', target_email)
                    .limit(min(limit * 2, 2000))
                )
                raw = []
                for doc in fallback_query.stream():
                    d = doc.to_dict() or {}
                    d['timestamp'] = _ts_to_kst_iso(d.get('timestamp'))
                    d.pop('expires_at', None)
                    raw.append(d)
                # ISO 문자열은 lexicographic 정렬 = 시간순 정렬과 동일
                raw.sort(key=lambda x: x.get('timestamp', ''), reverse=True)
                logs = raw[:limit]
            else:
                raise

        return jsonify({
            "success": True,
            "email": target_email,
            "count": len(logs),
            "logs": logs,
        })
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/admin_chat')
def admin_chat_page():
    if not session.get('is_admin'):
        return redirect('/admin_login')
    return render_template('admin_chat.html')

@app.route('/admin_login', methods=['GET', 'POST'])
def admin_login():
    error = ''
    if request.method == 'POST':
        pw = request.form.get('password', '')
        if pw == os.getenv('ADMIN_PASSWORD', '890504'):
            session['is_admin'] = True
            return redirect('/admin_users')
        error = '비밀번호가 올바르지 않습니다.'
    return render_template('admin_login.html', error=error)

@app.route('/admin_logout')
def admin_logout():
    session.pop('is_admin', None)
    return redirect('/admin_login')

@app.route('/api/admin/chats', methods=['GET'])
def api_admin_chats():
    # Only allow if admin, assuming session security or IP restrictions in real app
    # For now, returning all for the admin dashboard
    chats = db.get_all_chat_sessions()
    
    # Merge with in-memory sessions to get real-time online status if needed
    for sid, chat in chats.items():
        if sid in chat_sessions and chat_sessions[sid].get('status') == 'online':
            chat['status'] = 'online'
            
    return jsonify({"status": "success", "chats": chats})

@app.route('/api/admin/suggestions', methods=['GET'])
def api_admin_suggestions():
    suggestions = db.get_all_suggestions()
    return jsonify({"status": "success", "suggestions": suggestions})

@app.route('/api/admin/chats/<session_id>', methods=['DELETE'])
def api_admin_delete_chat(session_id):
    success = db.delete_chat_session(session_id)
    if session_id in chat_sessions:
        del chat_sessions[session_id]
        
    if success:
        return jsonify({"status": "success"})
    return jsonify({"status": "error"}), 500

@app.route('/api/admin/suggestions/<doc_id>', methods=['DELETE'])
def api_admin_delete_suggestion(doc_id):
    success = db.delete_suggestion(doc_id)
    if success:
        return jsonify({"status": "success"})
    return jsonify({"status": "error"}), 500

@app.route('/api/admin/cancel_subscription', methods=['POST'])
def api_admin_cancel_subscription():
    """관리자가 특정 유저 자동갱신 해제 (잔여일수/플랜 유지)"""
    if not session.get('is_admin'):
        return jsonify({"success": False, "error": "unauthorized"}), 401
    data = request.get_json() or {}
    email = data.get('email', '').lower().strip()
    if not email:
        return jsonify({"success": False, "error": "이메일을 입력하세요"}), 400
    try:
        ok, msg = subscription.cancel_subscription(email)
        remaining = subscription.get_remaining_days(email)
        return jsonify({"success": ok, "message": msg, "remaining_days": remaining})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/admin/clear_withdrawn', methods=['POST'])
def api_admin_clear_withdrawn():
    """[v5.0.5] 탈퇴 마킹 수동 해제 — 재가입한 사용자 탈퇴 라벨 제거"""
    if not session.get('is_admin'):
        return jsonify({"success": False, "error": "unauthorized"}), 401
    data = request.get_json() or {}
    email = data.get('email', '').lower().strip()
    if not email:
        return jsonify({"success": False, "error": "이메일을 입력하세요"}), 400
    try:
        _data, _user = subscription._get_user(email)
        if not _user.get('withdrawn_at'):
            return jsonify({"success": True, "cleared": False, "email": email})
        _user.pop('withdrawn_at', None)
        subscription.save_data(_data)
        return jsonify({"success": True, "cleared": True, "email": email})
    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/admin/reset_payment', methods=['POST'])
def api_admin_reset_payment():
    """[v5.0.1] 체험권+결제필드 불일치 계정 수동 정리 — 관리자 전용"""
    if not session.get('is_admin'):
        return jsonify({"success": False, "error": "unauthorized"}), 401
    data = request.get_json() or {}
    email = data.get('email', '').lower().strip()
    if not email:
        return jsonify({"success": False, "error": "이메일을 입력하세요"}), 400
    try:
        cleaned = subscription.clean_stale_payment_fields(email)
        return jsonify({"success": True, "cleaned": cleaned, "email": email})
    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/admin/grant_beta', methods=['POST'])
def api_admin_grant_beta():
    """관리자가 지정 이메일에 베타 크리에이터 n일 권한 부여"""
    if not session.get('is_admin'):
        return jsonify({"success": False, "error": "unauthorized"}), 401
    data = request.get_json() or {}
    email = data.get('email', '').lower().strip()
    days  = int(data.get('days', 10))
    if not email:
        return jsonify({"success": False, "error": "이메일을 입력하세요"}), 400
    try:
        from grant_beta import grant_beta_tester
        grant_beta_tester(email, days)
        from datetime import datetime, timedelta, timezone
        kst = timezone(timedelta(hours=9))
        expires = (datetime.now(kst) + timedelta(days=days)).strftime('%Y-%m-%d')
        return jsonify({"success": True, "email": email, "days": days, "expires": expires})
    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500

def check_stop_file():
    """Background thread to check for stop signal file."""
    # Using 'stop_server' as the trigger file
    stop_file = "stop_server"
    while True:
        if os.path.exists(stop_file):
            print("\n[STOP SIGNAL] Stop file detected. Shutting down server...")
            try:
                os.remove(stop_file)
            except:
                pass
            os._exit(0)
        time.sleep(2)

# --- Auto-Renewal Background Scheduler ---
def _auto_renewal_worker():
    """Background thread: every 6 hours, check for users due for billing and charge them."""
    _debug_trace("[BILLING SCHEDULER] Auto-renewal worker started.")
    while True:
        try:
            time.sleep(6 * 60 * 60)  # Run every 6 hours
            _debug_trace("[BILLING SCHEDULER] Checking for users due for renewal...")
            
            due_users = subscription.get_users_due_for_renewal()
            if not due_users:
                _debug_trace("[BILLING SCHEDULER] No users due for renewal.")
                continue
            
            _debug_trace(f"[BILLING SCHEDULER] Found {len(due_users)} users due for renewal.")
            
            headers = {
                "Authorization": f"PortOne {PORTONE_API_SECRET}",
                "Content-Type": "application/json",
            }

            for user in due_users:
                try:
                    email = user['email']
                    billing_key = user['billing_key']
                    plan_type = user.get('plan_type', 'monthly')
                    plan_tier = user.get('plan_tier', 'premium')
                    # 그랜드파더링: 기존 결제자는 가입 시 가격으로 갱신
                    amount = subscription.get_renewal_amount(user, plan_tier, plan_type)
                    order_name = subscription.PLAN_NAMES.get(f"{plan_tier}_{plan_type}", '튜브업 월간 정기결제') + ' (자동갱신)'
                    # KCP 주문번호: 영문+숫자만 허용, 최대 40자
                    email_prefix = ''.join(c for c in email.split('@')[0] if c.isalnum())[:10]
                    tier_code = 'PRM' if plan_tier == 'premium' else 'CRT'
                    payment_id = f"RNW{tier_code}{int(time.time())}{email_prefix}"[:40]
                    
                    charge_payload = {
                        "billingKey": billing_key,
                        "orderName": order_name,
                        "customer": {
                            "email": email,
                        },
                        "amount": {
                            "total": amount,
                        },
                        "currency": "KRW",
                    }
                    
                    resp = requests.post(
                        f"https://api.portone.io/payments/{payment_id}/billing-key",
                        json=charge_payload,
                        headers=headers
                    )
                    
                    if resp.status_code == 200:
                        data = resp.json()
                        payment_key = data.get('payment', {}).get('pgTxId', payment_id)
                        subscription.renew_subscription(email, payment_key, payment_id)
                        _debug_trace(f"[BILLING SCHEDULER] Successfully renewed {plan_type} for {email}")
                        # [v4.5.4] 백그라운드 자동갱신 결제 시 텔레그램 알림 전송
                        tier_label = '크리에이터' if plan_tier == 'creator' else '프리미엄'
                        tg_msg = (
                            f"🔄 <b>[자동갱신 결제]</b>\n"
                            f"👤 {email}\n"
                            f"📋 {tier_label} ({plan_type})\n"
                            f"💵 {amount:,}원"
                        )
                        threading.Thread(target=send_telegram_notification, args=(tg_msg,), daemon=True).start()
                    else:
                        error = resp.json()
                        _debug_trace(f"[BILLING SCHEDULER] FAILED to renew for {email}: {error.get('message', 'Unknown')}")
                        # If card declined, deactivate auto-renew
                        if resp.status_code in [400, 403]:
                            subscription.cancel_subscription(email)
                            _debug_trace(f"[BILLING SCHEDULER] Auto-renew cancelled for {email} due to payment failure.")
                            
                except Exception as user_err:
                    _debug_trace(f"[BILLING SCHEDULER] Error processing {user.get('email', '?')}: {user_err}")
                    
        except Exception as e:
            _debug_trace(f"[BILLING SCHEDULER] Worker error: {e}")

# --- Cancel Subscription API ---
@app.route('/api/cancel_subscription', methods=['POST'])
def api_cancel_subscription():
    """구독 해지 + 조건 충족 시 전액 자동 환불.
    환불 조건: 결제일로부터 7일 이내 AND 유료 기능 미사용 (usage_count == 0, video_count == 0).
    [v4.7.0] PayPal Subscriptions 가입자도 동일하게 처리 (PayPal API로 분기).
    [bugfix 2026-05-06] per-email lock 추가 — 사용자가 빠르게 두 번 클릭 시 race condition으로
        plan='free' 다운그레이드가 두 번째 요청에 의해 plan='creator' 로 덮어써지던 사고 방지.
    """
    user_info = session.get('user_info')
    if not user_info:
        return jsonify({"error": "로그인이 필요합니다."}), 401

    email = user_info.get('email', '')

    # [bugfix 2026-05-06] 동시 요청 차단: 이미 처리 중이면 즉시 거절.
    # 환불은 PortOne/PayPal 측에 영구적 영향(돈 이동)을 주므로 절대 두 번 실행되면 안 됨.
    _cancel_lock = _acquire_cancel_lock(email)
    if _cancel_lock is None:
        return jsonify({
            "status": "error",
            "message": "이미 해지 처리 중입니다. 잠시만 기다려주세요."
        }), 409
    try:
        return _do_cancel_subscription(email)
    finally:
        _cancel_lock.release()


def _force_downgrade_to_free_after_refund(email, refund_amount_display, payment_provider):
    """[bugfix 2026-05-06] 환불 성공 후 plan='free' 다운그레이드 + 결제필드 정리.
    silent fail 금지 — 실패 시 즉시 Telegram 비상 알림 + 호출자에게 예외 전파.

    환불은 PortOne/PayPal 측에 이미 일어난 상태(돈 이동 완료) 이므로,
    여기서 DB 동기화에 실패하면 사용자가 돈 받고 혜택도 그대로 보유하는 사고가 됨.
    조용히 print 만 찍고 넘어가지 말고, 운영자가 즉시 알 수 있게 한다.

    Args:
        email: 대상 사용자 이메일
        refund_amount_display: Telegram 알림에 표시할 금액 문자열 (예: '$6.99', '19,900원')
        payment_provider: 'PortOne' or 'PayPal' — Telegram 알림에 표시
    Raises:
        Exception: save 실패 시 (호출자가 500 응답 + 비상 알림 책임)
    """
    try:
        sub_data = subscription.load_data()
        key = email.lower().strip()
        if key in sub_data:
            sub_data[key]['plan'] = 'free'
            sub_data[key]['auto_renew'] = False
            sub_data[key]['cancelled_at'] = datetime.now(timezone(timedelta(hours=9))).date().isoformat()
            # 결제 메타 정리 — 자동갱신 워커가 다시 긁어가지 않도록.
            for f in ('billing_key', 'customer_key', 'next_billing_date',
                      'paypal_subscription_id', 'payment_provider'):
                sub_data[key].pop(f, None)
            subscription.save_data(sub_data)
            print(f"[CANCEL] Plan immediately downgraded to free for {email}")
        else:
            # 환불은 PortOne/PayPal 에서 됐는데 우리 DB 에 키가 없는 모순 상태
            raise RuntimeError(f"refund issued but subscription key missing: {email}")
    except Exception as de:
        # 비상 알림: 환불은 됐는데 DB 동기화 실패 → 운영자 즉시 수동 정정 필요
        try:
            tg_emergency = (
                f"🚨 <b>[환불 후 DB 동기화 실패 — 즉시 수동 정정 필요]</b>\n"
                f"👤 {email}\n"
                f"💸 환불액: {refund_amount_display} ({payment_provider})\n"
                f"⚠️ plan='free' 다운그레이드 실패 — 사용자가 환불받고도 혜택 유지 중\n"
                f"❌ Error: {de}"
            )
            threading.Thread(target=send_telegram_notification, args=(tg_emergency,), daemon=True).start()
        except Exception:
            pass
        print(f"[CANCEL] CRITICAL: Downgrade error for {email}: {de}")
        raise


def _do_cancel_subscription(email):
    """api_cancel_subscription 의 본체. lock 안에서 호출됨."""

    # ── 1. 결제 수단 식별 (PayPal Subs vs PortOne) ──
    _, _user_sub = subscription._get_user(email)
    is_paypal_subs = (
        _user_sub.get('payment_provider') == 'paypal_subs'
        or bool(_user_sub.get('paypal_subscription_id'))
    )

    # ── 2. 환불 가능 여부 체크 (구독 이후 사용량 delta 기반) ──
    refund_eligible, refund_amount, payment_key = _check_refund_eligibility(email)
    refund_issued = False

    if is_paypal_subs:
        # ── PayPal Subscriptions 분기 ──
        sub_id = _user_sub.get('paypal_subscription_id', '') or payment_key
        if not sub_id:
            return jsonify({"status": "error", "message": "PayPal 구독 ID를 찾을 수 없습니다."}), 400

        if refund_eligible:
            # 7일 이내 미사용 → 취소 + 환불 한 번에 처리
            cancelled, refunded, refunded_amount_cents, err = paypal_subscription.cancel_and_refund_latest(
                sub_id,
                amount_usd_cents=refund_amount,
                reason="7일 이내 미사용 청약철회 환불"
            )
            # 핵심: 페이팔 측 "취소"가 무조건 성공해야 함. 환불은 베스트 에포트.
            if not cancelled:
                # 취소 자체가 실패하면 사용자에게 에러 반환 — 페이팔이 계속 청구하는데
                # 우리 시스템만 free로 바꾸면 안 됨
                print(f"[CANCEL] PayPal cancel failed for {email}: {err}")
                return jsonify({"status": "error", "message": f"PayPal 구독 취소 실패. 잠시 후 다시 시도해 주세요.\n({err})"}), 500
            if refunded:
                refund_issued = True
                refund_amount = refunded_amount_cents
                print(f"[CANCEL] PayPal full refund issued for {email}: ${refunded_amount_cents/100:.2f}")
                # [bugfix 2026-05-06] silent fail 금지 — 실패 시 비상 알림 + 500 응답
                try:
                    _force_downgrade_to_free_after_refund(
                        email,
                        f"${refunded_amount_cents/100:.2f}",
                        "PayPal"
                    )
                except Exception as de:
                    return jsonify({
                        "status": "error",
                        "message": (
                            "환불은 정상 처리되었으나 회원 등급 변경 중 오류가 발생했습니다. "
                            "운영자에게 자동 통보되었으니 잠시만 기다려주세요."
                        ),
                        "refund_issued": True,
                        "downgrade_failed": True
                    }), 500
            else:
                # 취소 OK + 환불 실패 → 잔여기간 plan 유지하고 다음 갱신 안 됨
                # (PayPal이 더 이상 청구 안 하니까 안전)
                refund_eligible = False
                print(f"[CANCEL] PayPal cancelled but refund failed for {email}: {err}")
        else:
            # 환불 조건 미충족 → 구독만 취소 (잔여기간까지 plan 유지)
            ok, err = paypal_subscription.cancel_subscription(
                sub_id,
                reason="User requested cancellation (no refund eligible)"
            )
            if not ok:
                print(f"[CANCEL] PayPal cancel failed for {email}: {err}")
                # 페이팔 취소 실패 시에도 우리 시스템의 auto_renew는 끄지 말 것
                # (페이팔이 계속 청구하는데 우리 시스템은 free로 표시되면 사용자 혼란)
                return jsonify({"status": "error", "message": f"PayPal 구독 취소 실패. 잠시 후 다시 시도해 주세요.\n({err})"}), 500

    elif refund_eligible and payment_key:
        # ── PortOne 분기 (기존 로직) ──
        try:
            headers = {
                "Authorization": f"PortOne {PORTONE_API_SECRET}",
                "Content-Type": "application/json",
            }
            cancel_payload = {
                "reason": "7일 이내 미사용 청약철회 환불",
                "amount": refund_amount
            }
            cancel_resp = requests.post(
                f"https://api.portone.io/payments/{payment_key}/cancel",
                json=cancel_payload,
                headers=headers
            )
            if cancel_resp.status_code == 200:
                refund_issued = True
                print(f"[CANCEL] Full refund issued for {email}: {refund_amount}원")
                # [bugfix 2026-05-06] silent fail 금지 — 실패 시 비상 알림 + 500 응답
                try:
                    _force_downgrade_to_free_after_refund(
                        email,
                        f"{refund_amount:,}원",
                        "PortOne"
                    )
                except Exception as de:
                    return jsonify({
                        "status": "error",
                        "message": (
                            "환불은 정상 처리되었으나 회원 등급 변경 중 오류가 발생했습니다. "
                            "운영자에게 자동 통보되었으니 잠시만 기다려주세요."
                        ),
                        "refund_issued": True,
                        "downgrade_failed": True
                    }), 500
            else:
                err = cancel_resp.json()
                print(f"[CANCEL] Refund failed for {email}: {err}")
                refund_eligible = False  # 환불 실패 → 그냥 해지만
        except Exception as e:
            print(f"[CANCEL] Refund API error: {e}")
            refund_eligible = False

    # ── 3. 우리 시스템 구독 해지 (공통) ─ 전액환불 시 이미 free로 설정됐지만 cancel도 호출하여 정리
    success, message = subscription.cancel_subscription(email)
    # 전액환불 → plan이 free여서 cancel_subscription이 "현재 활성 구독 없음" 반환 가능 → 성공으로 처리
    if refund_issued:
        success = True

    if success:
        # [v4.5.4] 구독 해지 시 텔레그램 알림 전송
        # [v4.7.0] PayPal=USD vs PortOne=KRW 금액 표시 분기
        amount_display = f"${refund_amount/100:.2f}" if is_paypal_subs else f"{refund_amount:,}원"
        if refund_issued:
            tg_msg = (
                f"❌ <b>[구독 해지 + 환불]</b>\n"
                f"👤 {email}\n"
                f"💸 {amount_display} 환불"
                + (f"\n🅿️ PayPal" if is_paypal_subs else "")
            )
        else:
            tg_msg = (
                f"❌ <b>[구독 해지]</b>\n"
                f"👤 {email}"
                + (f"\n🅿️ PayPal" if is_paypal_subs else "")
            )
        threading.Thread(target=send_telegram_notification, args=(tg_msg,), daemon=True).start()

        if refund_issued:
            return jsonify({
                "status": "success",
                "message": f"구독이 해지되고 {amount_display}이 전액 환불되었습니다.",
                "refund_issued": True,
                "refund_amount": refund_amount
            })
        else:
            return jsonify({
                "status": "success",
                "message": message,
                "refund_issued": False,
                "refund_eligible": refund_eligible
            })
    else:
        return jsonify({"status": "error", "message": message}), 400

@app.route('/api/delete_account', methods=['POST'])
def api_delete_account():
    """Delete user account and all associated data from Firebase.
    [v4.7.0] PayPal Subscriptions 가입자도 동일하게 처리 (PayPal API로 분기).
    """
    user_info = session.get('user_info')
    if not user_info:
        return jsonify({"error": "로그인이 필요합니다."}), 401

    email = user_info.get('email', '')
    try:
        # 1. 결제 수단 식별 후 환불 시도
        # ⚠️ PayPal 가입자: 구독 취소가 무조건 성공해야 계정 삭제 진행 (orphan 방지)
        _, _user_sub = subscription._get_user(email)
        is_paypal_subs = (
            _user_sub.get('payment_provider') == 'paypal_subs'
            or bool(_user_sub.get('paypal_subscription_id'))
        )
        refund_eligible, refund_amount, payment_key = _check_refund_eligibility(email)

        if is_paypal_subs:
            # PayPal: 구독 취소 (필수) + 환불 가능 시 환불 (베스트 에포트)
            sub_id = _user_sub.get('paypal_subscription_id', '') or payment_key
            if sub_id:
                try:
                    if refund_eligible:
                        cancelled, refunded, refunded_cents, err = paypal_subscription.cancel_and_refund_latest(
                            sub_id,
                            amount_usd_cents=refund_amount,
                            reason="회원 탈퇴 환불 (7일 이내 미사용)"
                        )
                        print(f"[DELETE] PayPal cancel={cancelled}, refund={refunded} (${refunded_cents/100:.2f}), err={err}")
                        if not cancelled:
                            # 취소 실패 = 페이팔이 계속 청구하는데 계정은 사라짐 = orphan
                            return jsonify({
                                "status": "error",
                                "message": f"PayPal 구독 취소에 실패했습니다. 잠시 후 다시 시도해 주세요.\n계속 실패 시 PayPal 사이트에서 직접 취소 후 다시 시도해 주세요.\n({err})"
                            }), 500
                    else:
                        ok, err = paypal_subscription.cancel_subscription(
                            sub_id,
                            reason="Account deleted by user"
                        )
                        print(f"[DELETE] PayPal cancel only (no refund eligible) for {email}: ok={ok}, err={err}")
                        if not ok:
                            return jsonify({
                                "status": "error",
                                "message": f"PayPal 구독 취소에 실패했습니다. 잠시 후 다시 시도해 주세요.\n계속 실패 시 PayPal 사이트에서 직접 취소 후 다시 시도해 주세요.\n({err})"
                            }), 500
                except Exception as paypal_err:
                    # 네트워크 오류 등 예외 발생 시에도 안전하게 차단
                    print(f"[DELETE] PayPal cancel exception for {email}: {paypal_err}")
                    return jsonify({
                        "status": "error",
                        "message": f"PayPal 통신 오류로 구독 취소에 실패했습니다. 잠시 후 다시 시도해 주세요.\n({str(paypal_err)})"
                    }), 500
        elif refund_eligible and payment_key:
            # PortOne: 기존 환불 로직 (실패해도 진행 — 빌링키 갱신은 우리 워커가 멈추므로 orphan 위험 없음)
            try:
                headers = {"Authorization": f"PortOne {PORTONE_API_SECRET}", "Content-Type": "application/json"}
                cancel_resp = requests.post(
                    f"https://api.portone.io/payments/{payment_key}/cancel",
                    json={"reason": "회원 탈퇴 환불 (7일 이내 미사용)", "amount": refund_amount},
                    headers=headers
                )
                print(f"[DELETE] PortOne refund for {email}: {cancel_resp.status_code} {cancel_resp.text[:100]}")
            except Exception as refund_err:
                print(f"[DELETE] PortOne refund error: {refund_err}")

        # 2. 구독 해지 (로컬)
        try:
            subscription.cancel_subscription(email)
        except Exception:
            pass  # Continue even if cancel fails

        # [v4.5.9] 탈퇴 마킹: subscription_data 레코드에 withdrawn_at 찍고 plan=free 로 전환
        # 이유: 이전엔 cancelled_at 만 세팅돼서 관리자 페이지에 "자동갱신 해지"로만 표시 → 탈퇴자와 단순 구독해지자 구별 불가
        # subscription_data 에서 레코드를 완전히 지우지 않는 이유: 텔레그램 환불 추적/재가입 시 중복 트라이얼 차단용 이력 유지
        try:
            _data, _user = subscription._get_user(email)
            _user['withdrawn_at'] = subscription._get_today_str()
            _user['plan'] = 'free'
            _user['auto_renew'] = False
            # 탈퇴자는 잔여 체험/구독 즉시 무효화 (추가 사용 차단)
            _user['next_billing_date'] = None
            subscription.save_data(_data)
        except Exception as _we:
            print(f"[DELETE] withdrawn_at mark failed for {email}: {_we}")

        # 2. Delete user data from Firebase
        if db:
            safe_email = email.replace('.', '_dot_').replace('@', '_at_')

            # Delete saved videos
            try:
                videos_ref = db.reference(f'saved_videos/{safe_email}')
                videos_ref.delete()
            except Exception:
                pass

            # Delete API keys
            try:
                keys_ref = db.reference(f'api_keys/{safe_email}')
                keys_ref.delete()
            except Exception:
                pass

            # Delete user preferences
            try:
                prefs_ref = db.reference(f'user_prefs/{safe_email}')
                prefs_ref.delete()
            except Exception:
                pass
            # [v4.5.9] subscriptions/{safe_email} 경로 삭제 제거:
            # 이 경로는 실제 사용된 적 없는 더미 경로. 실제 구독 데이터는 youtube_analyzer/subscription_data 에 있음 → 위에서 withdrawn_at 마킹으로 처리.
        
        # 3. Clear session
        session.clear()

        # [v4.5.4] 회원 탈퇴 시 텔레그램 알림 전송
        tg_msg = f"🚪 <b>[회원 탈퇴]</b>\n👤 {email}"
        threading.Thread(target=send_telegram_notification, args=(tg_msg,), daemon=True).start()

        return jsonify({"status": "success", "message": "회원 탈퇴가 완료되었습니다."})
    except Exception as e:
        return jsonify({"status": "error", "message": f"탈퇴 처리 중 오류가 발생했습니다: {str(e)}"}), 500

# --- Background Scheduler for V3 Trends ---
import atexit
from apscheduler.schedulers.background import BackgroundScheduler

def scheduled_trend_fetch():
    """Fetches V3 trends automatically and caches them."""
    _debug_trace("[SCHEDULER] Starting V3 Trends background fetch...")
    # Priority: TREND_API_KEY > ADMIN_API_KEY
    trend_key = os.getenv("TREND_API_KEY")
    admin_key = os.getenv("ADMIN_API_KEY")
    active_key = None
    key_label = ""
    if trend_key and is_valid_api_key(trend_key):
        active_key = trend_key
        key_label = "TREND_API_KEY"
    elif admin_key and is_valid_api_key(admin_key):
        active_key = admin_key
        key_label = "ADMIN_API_KEY"
    
    if not active_key:
        _debug_trace("[SCHEDULER] Missing or invalid API key (TREND_API_KEY / ADMIN_API_KEY). Skipping.")
        return
        
    try:
        from quota_manager import QuotaManager
        now = time.time()
        total_cost = 0
        regions_to_fetch = ['KR', 'US', 'JP']
        
        cache_data = _safe_read_json(_TREND_CACHE_FILE_PATH)
        
        for region in regions_to_fetch:
            region_cache = cache_data.get(region, {})
            import db as database
            
            # 41400 seconds = 11.5 hours; also skip if cache has non-empty results
            is_valid = region_cache and (now - region_cache.get('timestamp', 0) < 41400) and region_cache.get('keywords')
            
            if not is_valid:
                try:
                    fb_cache = database.get_data('trend_cache', region) or {}
                    if fb_cache and (now - fb_cache.get('timestamp', 0) < 41400) and fb_cache.get('keywords'):
                        cache_data[region] = fb_cache
                        _safe_write_json(_TREND_CACHE_FILE_PATH, cache_data)
                        region_cache = fb_cache
                        is_valid = True
                except Exception as e:
                    _debug_trace(f"[SCHEDULER] Error reading Firebase cache for {region}: {e}")

            if is_valid:
                _debug_trace(f"[SCHEDULER] {region} cache is still fresh (<11.5h). Skipping.")
                continue
            
            _debug_trace(f"[SCHEDULER] Fetching trends for {region}...")
            try:
                keywords, cost = youtube_api.get_trending_keywords(api_key=active_key, region_code=region)
                if keywords:
                    cache_data = _safe_read_json(_TREND_CACHE_FILE_PATH)
                    new_cache = {
                        "timestamp": time.time(),
                        "keywords": keywords
                    }
                    cache_data[region] = new_cache
                    _safe_write_json(_TREND_CACHE_FILE_PATH, cache_data)
                    try:
                        database.set_data('trend_cache', region, new_cache)
                    except Exception as e:
                        _debug_trace(f"[SCHEDULER] Error writing Firebase cache for {region}: {e}")
                    
                    _debug_trace(f"[SCHEDULER] OK {region}: {len(keywords)} keywords fetched using {key_label}. Cost={cost}")
                else:
                    _debug_trace(f"[SCHEDULER] WARN {region}: No keywords returned.")
                total_cost += cost
            except Exception as region_err:
                _debug_trace(f"[SCHEDULER] ERROR {region} fetch error: {region_err}")
        
        if total_cost > 0:
            update_usage(active_key, total_cost)
            if active_key == admin_key:
                QuotaManager.increment_admin_usage("system_scheduler")
        
        _debug_trace(f"[SCHEDULER] All regions done. Total cost={total_cost}")
            
    except Exception as e:
        _debug_trace(f"[SCHEDULER] Error during automated trend fetch: {e}")

def scheduled_shopping_fetch():
    """Fetches global shopping videos automatically and caches them."""
    _debug_trace("[SCHEDULER] Starting Shopping background fetch...")
    # Priority: TREND_API_KEY > ADMIN_API_KEY
    trend_key = os.getenv("TREND_API_KEY")
    admin_key = os.getenv("ADMIN_API_KEY")
    active_key = None
    key_label = ""
    if trend_key and is_valid_api_key(trend_key):
        active_key = trend_key
        key_label = "TREND_API_KEY"
    elif admin_key and is_valid_api_key(admin_key):
        active_key = admin_key
        key_label = "ADMIN_API_KEY"
    
    if not active_key:
        fallback_key = os.getenv("YOUTUBE_API_KEY")
        if fallback_key and is_valid_api_key(fallback_key):
            active_key = fallback_key
            key_label = "YOUTUBE_API_KEY"
    
    if not active_key:
        _debug_trace("[SCHEDULER] Missing or invalid API key for Shopping. Skipping.")
        return
        
    try:
        now = time.time()
        total_cost = 0
        regions_to_fetch = ['EN', 'JA', 'ZH']
        
        cache_data = _safe_read_json(_SHOPPING_CACHE_FILE_PATH)
        
        for region in regions_to_fetch:
            region_cache = cache_data.get(region, {})
            import db as database
            
            # 41400 seconds = 11.5 hours; skip if cache is still fresh
            is_valid = region_cache and (now - region_cache.get('timestamp', 0) < 41400) and region_cache.get('videos')
            
            if not is_valid:
                try:
                    fb_cache = database.get_data('shopping_cache', region) or {}
                    if fb_cache and (now - fb_cache.get('timestamp', 0) < 41400) and fb_cache.get('videos'):
                        cache_data[region] = fb_cache
                        _safe_write_json(_SHOPPING_CACHE_FILE_PATH, cache_data)
                        region_cache = fb_cache
                        is_valid = True
                except Exception as e:
                    _debug_trace(f"[SCHEDULER] Error reading Firebase shopping cache for {region}: {e}")

            if is_valid:
                _debug_trace(f"[SCHEDULER] Shopping {region} cache is still fresh (<11.5h). Skipping.")
                continue
            
            _debug_trace(f"[SCHEDULER] Fetching shopping videos for {region}...")
            try:
                videos, cost = youtube_api.fetch_global_shopping_videos(api_key=active_key, region_code=region)
                if videos:
                    cache_data = _safe_read_json(_SHOPPING_CACHE_FILE_PATH)
                    new_cache = {
                        "timestamp": time.time(),
                        "videos": videos
                    }
                    cache_data[region] = new_cache
                    _safe_write_json(_SHOPPING_CACHE_FILE_PATH, cache_data)
                    try:
                        database.set_data('shopping_cache', region, new_cache)
                    except Exception as e:
                        _debug_trace(f"[SCHEDULER] Error writing Firebase shopping cache for {region}: {e}")
                    
                    _debug_trace(f"[SCHEDULER] OK Shopping {region}: {len(videos)} videos fetched using {key_label}. Cost={cost}")
                else:
                    _debug_trace(f"[SCHEDULER] WARN Shopping {region}: No videos returned.")
                total_cost += cost
            except Exception as region_err:
                _debug_trace(f"[SCHEDULER] ERROR Shopping {region} fetch error: {region_err}")
        
        if total_cost > 0:
            update_usage(active_key, total_cost)
        
        _debug_trace(f"[SCHEDULER] Shopping all regions done. Total cost={total_cost}")
            
    except Exception as e:
        _debug_trace(f"[SCHEDULER] Error during automated shopping fetch: {e}")

# [v1.0.78] APScheduler 제거 — Cloud Scheduler로 완전 이전
# 트렌드/쇼핑은 이제 Google Cloud Scheduler가 12시간마다
# POST /scheduler/trend-fetch, /scheduler/shopping-fetch 를 호출합니다.
# 서버 재시작과 완전히 독립적으로 동작합니다.
_debug_trace(f"[INFO] APScheduler disabled. Using Cloud Scheduler HTTP endpoints instead. PID={os.getpid()}")


# ─── 로컬 PC 앱 라이선스 API ───────────────────────────────────────────────
import hmac as _hmac
import hashlib as _hashlib
import base64 as _base64

_LICENSE_SECRET = os.getenv('LICENSE_SECRET_KEY', 'tubeup-local-license-secret-2024')


def _generate_license_token(email: str) -> str:
    """HMAC 서명된 라이선스 토큰 생성 (30일 유효)"""
    expires_at = int(time.time()) + 30 * 24 * 3600
    payload = json.dumps({'email': email, 'expires': expires_at}, separators=(',', ':'))
    sig = _hmac.new(_LICENSE_SECRET.encode(), payload.encode(), _hashlib.sha256).hexdigest()
    token = _base64.urlsafe_b64encode(f"{payload}|{sig}".encode()).decode()
    return token


def _verify_license_token(token: str) -> tuple:
    """토큰 검증. (email, expires_at) 또는 (None, '오류메시지') 반환"""
    try:
        decoded = _base64.urlsafe_b64decode(token.encode()).decode()
        payload_str, sig = decoded.rsplit('|', 1)
        expected = _hmac.new(_LICENSE_SECRET.encode(), payload_str.encode(), _hashlib.sha256).hexdigest()
        if not _hmac.compare_digest(sig, expected):
            return None, '토큰 서명이 유효하지 않습니다.'
        payload = json.loads(payload_str)
        if int(time.time()) > payload.get('expires', 0):
            return None, '토큰이 만료되었습니다. tubeup.kr 에서 config.json 을 다시 다운로드해주세요.'
        return payload.get('email'), payload.get('expires')
    except Exception as e:
        return None, f'토큰 파싱 오류: {e}'


@app.route('/api/verify-license', methods=['GET'])
def api_verify_license():
    """로컬 PC 앱 실행 시 라이선스 유효성 체크 (온라인 실시간 확인)"""
    token      = request.args.get('token', '')
    machine_id = request.args.get('machine_id', '')
    hostname   = request.args.get('hostname', '')

    if not token:
        return jsonify({'valid': False, 'message': '토큰이 없습니다.'}), 400

    email, result = _verify_license_token(token)
    if email is None:
        return jsonify({'valid': False, 'message': result}), 200

    # DB에서 실시간 구독 상태 + 플랜 정보 가져오기
    try:
        plan_info  = subscription.get_plan_info(email)
        real_plan  = plan_info.get('plan', 'free')
        plan_type  = plan_info.get('plan_type', 'monthly')
        # [v4.7.7] 이전: premium 도 통과 → 다운로드 게이트(is_creator)와 불일치로 다운그레이드 사용자가 계속 실행됨
        # → 로컬앱은 크리에이터 전용(pricing.html 비교표) 정책에 맞춰 creator 만 통과시키도록 변경
        is_paid    = real_plan == 'creator'
        is_trial   = real_plan == 'trial'
    except Exception:
        is_paid, is_trial, real_plan, plan_type = False, False, 'free', 'monthly'

    # [v3.3.0] trial 플랜 처리: trial 기간 내면 valid, 만료 시 별도 메시지
    if is_trial:
        trial_remaining = subscription.get_trial_remaining_days(email)
        if trial_remaining <= 0:
            return jsonify({
                'valid': False,
                'message': f'무료이용권 기간이 종료되었습니다.\n'
                           f'tubeup.kr 에서 요금제를 구독하고 계속 이용하세요.',
                'trial_expired': True,
            }), 200

        # ── [v3.6.5] trial PC 잠금: 로컬앱이 실제 machine_id를 전달한 경우 ──
        # web 임시 ID(web_trial_*)는 무시하고, 실제 machine_id만 처리
        if machine_id and machine_id != 'unknown' and not machine_id.startswith('web_trial_'):
            try:
                existing = database.get_data('trial_machines', machine_id)
                if existing:
                    # 이 PC에서 이미 다른 계정이 trial을 사용한 경우 차단
                    existing_account = existing.get('account', '')
                    if existing_account and existing_account.lower() != email.lower():
                        return jsonify({
                            'valid': False,
                            'message': '⚠️ 이 PC에서는 이미 무료이용권이 사용되었습니다.\n\n'
                                       '무료이용권은 계정당 1회, PC당 1회만 사용 가능합니다.\n'
                                       'tubeup.kr 에서 요금제를 구독해주세요.',
                            'trial_machine_blocked': True,
                        }), 200
                    # 같은 계정이 재접속 → OK, 별도 처리 불필요
                else:
                    # 최초 로컬앱 실행 → 실제 machine_id를 trial_machines에 기록
                    kst_now = __import__('datetime').datetime.now(
                        __import__('datetime').timezone(__import__('datetime').timedelta(hours=9))
                    ).strftime('%Y-%m-%d')
                    try:
                        database.set_data('trial_machines', machine_id, {
                            'used_at': kst_now,
                            'account': email,
                            'label': 'trial_app',
                        })
                        print(f'[TRIAL] PC registered: {machine_id[:12]}... → {email}')
                    except Exception as e:
                        print(f'[TRIAL] trial_machines 기록 실패 (무시): {e}')
            except Exception:
                pass  # DB 조회 실패 시 관대하게 허용

        # trial 유효 → valid 처리
        # [v3.8.9] 로컬 subscription_data에 plan 동기화 (로컬앱 is_creator 체크용)
        try:
            from datetime import datetime as _dt, timezone as _tz, timedelta as _td
            _kst = _tz(_td(hours=9))
            _expires_date = (_dt.now(_kst) + _td(days=trial_remaining)).strftime('%Y-%m-%d')
            _sdata, _suser = subscription._get_user(email)
            if _suser.get('plan') != 'trial' or not _suser.get('trial_expires_at'):
                _suser['plan'] = 'trial'
                _suser['trial_used'] = True
                _suser['trial_expires_at'] = _suser.get('trial_expires_at') or _expires_date
                subscription.save_data(_sdata)
        except Exception as _e:
            print(f'[SYNC] Local plan sync failed (trial): {_e}')
        return jsonify({
            'valid': True,
            'email': email,
            'plan': 'trial',
            'plan_type': 'trial',
            'expires': result,
            'remaining_days': trial_remaining,
            'openai_key': os.environ.get('OPENAI_API_KEY', ''),
            'scheduler_secret': os.environ.get('SCHEDULER_SECRET', ''),
            'aws_polly_access_key': os.environ.get('AWS_POLLY_ACCESS_KEY', ''),
            'aws_polly_secret_key': os.environ.get('AWS_POLLY_SECRET_KEY', ''),
            'aws_polly_region': os.environ.get('AWS_POLLY_REGION', 'ap-northeast-2'),
            'elevenlabs_api_key': get_user_elevenlabs_key(email),
            'claude_api_key': get_user_claude_key(email),
        }), 200


    if not is_paid:
        return jsonify({
            'valid': False,
            'message': f'{email} 계정의 크리에이터 구독이 만료되었거나 존재하지 않습니다.\n'
                       f'tubeup.kr 에서 요금제를 확인해주세요.'
        }), 200

    # ── 기기 바인딩 체크 (유료 사용자 전용) ─────────────────────────────────
    _ADMIN_EMAILS = {'kgb8905@gmail.com'}  # 개발자 계정: 기기 체크 생략
    if email.lower() in _ADMIN_EMAILS:
        pass  # admin → 기기 바인딩 스킵
    elif machine_id and machine_id != 'unknown':
        try:
            registered = subscription.get_registered_device(email)
            if registered:
                if registered.get('machine_id') != machine_id:
                    return jsonify({
                        'valid': False,
                        'message': '⚠️ 다른 기기에서 실행 중입니다.\n\n'
                                   'tubeup.kr 마이페이지에서\n'
                                   '"PC 앱 다운로드"를 다시 클릭하여\n'
                                   'config.json을 재발급받으세요.'
                    }), 200
            else:
                # 최초 실행 → 기기 자동 등록
                subscription.register_device(email, machine_id, hostname)
        except Exception:
            pass  # 기기 체크 실패해도 서비스는 허용 (관대한 fallback)

    try:
        remaining = subscription.get_remaining_days(email)
    except Exception:
        remaining = 0

    # [v3.8.9] 로컬 subscription_data에 plan 동기화 (로컬앱 is_creator 체크용)
    try:
        _sdata2, _suser2 = subscription._get_user(email)
        if _suser2.get('plan') != real_plan:
            _suser2['plan'] = real_plan
            subscription.save_data(_sdata2)
    except Exception as _e2:
        print(f'[SYNC] Local plan sync failed (paid): {_e2}')

    # [token-rolling] 유료 사용자에게는 매 검증마다 새 30일 토큰을 발급해서 응답에 포함
    # 이전: 토큰이 30일 만료되면 사용자가 tubeup.kr에서 config.json 수동 재다운 필요
    # 이유: 연간 구독자라도 토큰 만료(30일)마다 수동 재발급은 UX 마이너스
    # 동작: 클라이언트(launcher.py)가 new_token 받으면 config.json의 license_token 덮어씀
    # 안전성: 만료/미결제 사용자는 위쪽 is_paid=False 분기에서 차단되므로 여기 도달 못함
    _new_token = _generate_license_token(email)
    return jsonify({
        'valid': True,
        'email': email,
        'plan': real_plan,
        'plan_type': plan_type,
        'expires': result,
        'new_token': _new_token,  # [token-rolling] 30일 갱신용
        'remaining_days': remaining,
        'openai_key': os.environ.get('OPENAI_API_KEY', ''),
        'scheduler_secret': os.environ.get('SCHEDULER_SECRET', ''),
        'aws_polly_access_key': os.environ.get('AWS_POLLY_ACCESS_KEY', ''),
        'aws_polly_secret_key': os.environ.get('AWS_POLLY_SECRET_KEY', ''),
        'aws_polly_region': os.environ.get('AWS_POLLY_REGION', 'ap-northeast-2'),
        'elevenlabs_api_key': get_user_elevenlabs_key(email),
        'claude_api_key': get_user_claude_key(email),
    }), 200


@app.route('/api/download-config', methods=['GET'])
def api_download_config():
    """로그인한 Creator 사용자에게 config.json 생성 및 반환"""
    user_info = session.get('user_info')
    if not user_info:
        return jsonify({'error': '로그인이 필요합니다.'}), 401

    email = user_info.get('email', '')
    if not subscription.is_creator(email):
        return jsonify({'error': '크리에이터 요금제 전용 기능입니다.'}), 403

    gemini_key = get_user_gemini_key(email) or ''
    elevenlabs_key = get_user_elevenlabs_key(email) or ''
    claude_key = get_user_claude_key(email) or ''
    token = _generate_license_token(email)

    config = {
        'gemini_api_key': gemini_key,
        'elevenlabs_api_key': elevenlabs_key,
        'claude_api_key': claude_key,
        'license_token': token,
        'user_email': email,
        'issued_at': int(time.time()),
        'note': 'TubeUp 로컬 영상 생성기 설정 파일. exe 와 같은 폴더에 놓아주세요.'
    }

    from flask import Response
    resp = Response(
        json.dumps(config, ensure_ascii=False, indent=2),
        mimetype='application/json',
        headers={'Content-Disposition': 'attachment; filename=config.json'}
    )
    # config.json 재발급 시 기기 등록 초기화 → 새 PC에서 자동 재등록됨
    try:
        subscription.clear_registered_device(email)
    except Exception:
        pass
    return resp



@app.route('/send-config', methods=['GET'])
def send_config_redirect():
    """레거시 /send-config → /pair 페이지로 리다이렉트."""
    return redirect('/pair')


# ── 디바이스 페어링: EXE ↔ 웹 config 자동 설정 ──────────────────────────
# Netflix TV 로그인처럼 EXE가 4자리 코드를 표시하고,
# 사용자가 이미 로그인된 브라우저에서 tubeup.kr/pair에 코드를 입력하면
# config 데이터가 Firestore를 통해 EXE로 전달됩니다.
# 새 브라우저 안 열림, 세션 안 끊김, 파일 이동 없음, 추가 비용 0원.

@app.route('/api/pair/register', methods=['POST'])
def api_pair_register():
    """EXE가 4자리 페어링 코드를 등록합니다 (세션 불필요).
    코드는 5분간 유효하며, Firestore pair_codes/{code}에 저장됩니다."""
    data = request.get_json(silent=True) or {}
    code = data.get('code', '').strip().upper()
    if not code or len(code) != 4:
        return jsonify({'error': '4자리 코드가 필요합니다.'}), 400
    try:
        database.set_data('pair_codes', code, {
            'status': 'pending',
            'config': None,
            'created_at': int(time.time()),
            'expires_at': int(time.time()) + 300,  # 5분 유효
        })
        return jsonify({'success': True, 'code': code})
    except Exception as e:
        return jsonify({'error': f'코드 등록 실패: {e}'}), 500


@app.route('/api/pair/status', methods=['GET'])
def api_pair_status():
    """EXE가 폴링하여 config 수신 여부를 확인합니다 (세션 불필요).
    status가 'confirmed'이면 config 데이터를 반환합니다."""
    code = request.args.get('code', '').strip().upper()
    if not code:
        return jsonify({'error': '코드가 필요합니다.'}), 400
    try:
        pair_data = database.get_data('pair_codes', code)
    except Exception as e:
        return jsonify({'error': str(e)}), 500

    if not pair_data:
        return jsonify({'status': 'not_found'}), 404

    if int(time.time()) > pair_data.get('expires_at', 0):
        return jsonify({'status': 'expired'}), 410

    if pair_data.get('status') == 'confirmed' and pair_data.get('config'):
        # 코드 사용 완료 → Firestore에서 삭제 (일회용)
        try:
            database.delete_data('pair_codes', code)
        except Exception:
            pass
        return jsonify({'status': 'confirmed', 'config': pair_data['config']})

    return jsonify({'status': 'pending'})


@app.route('/api/pair/confirm', methods=['POST'])
def api_pair_confirm():
    """웹에서 코드를 입력하여 config 데이터를 확정합니다 (로그인 필요).
    사용자의 세션 정보로 config를 생성하고 Firestore에 저장합니다."""
    user_info = session.get('user_info')
    if not user_info:
        return jsonify({'error': '로그인이 필요합니다.'}), 401

    email = user_info.get('email', '')
    if not subscription.is_creator(email):
        return jsonify({'error': '크리에이터 요금제 전용 기능입니다.'}), 403

    data = request.get_json(silent=True) or {}
    code = data.get('code', '').strip().upper()
    if not code or len(code) != 4:
        return jsonify({'error': '4자리 코드를 입력해주세요.'}), 400

    # 코드 확인
    try:
        pair_data = database.get_data('pair_codes', code)
    except Exception as e:
        return jsonify({'error': f'코드 조회 실패: {e}'}), 500

    if not pair_data:
        return jsonify({'error': '존재하지 않는 코드입니다. 앱 화면을 확인해주세요.'}), 404

    if int(time.time()) > pair_data.get('expires_at', 0):
        return jsonify({'error': '만료된 코드입니다. 앱을 다시 실행해주세요.'}), 410

    if pair_data.get('status') == 'confirmed':
        return jsonify({'error': '이미 사용된 코드입니다.'}), 409

    # config 데이터 생성
    gemini_key = get_user_gemini_key(email) or ''
    elevenlabs_key = get_user_elevenlabs_key(email) or ''
    claude_key = get_user_claude_key(email) or ''
    token = _generate_license_token(email)
    config_data = {
        'gemini_api_key': gemini_key,
        'elevenlabs_api_key': elevenlabs_key,
        'claude_api_key': claude_key,
        'license_token': token,
        'user_email': email,
        'issued_at': int(time.time()),
        'note': 'TubeUp 로컬 영상 생성기 설정 파일.'
    }

    # 기기 등록 초기화
    try:
        subscription.clear_registered_device(email)
    except Exception:
        pass

    # Firestore 업데이트: config 저장 + status → confirmed
    try:
        database.set_data('pair_codes', code, {
            **pair_data,
            'status': 'confirmed',
            'config': config_data,
        })
    except Exception as e:
        return jsonify({'error': f'저장 실패: {e}'}), 500

    return jsonify({'success': True, 'email': email})


@app.route('/pair', methods=['GET'])
def pair_page():
    """디바이스 페어링 코드 입력 페이지.
    EXE 화면에 표시된 4자리 코드를 입력하면 config가 자동 전송됩니다."""
    user_info = session.get('user_info')
    if not user_info:
        return redirect('/login?next=/pair')

    email = user_info.get('email', '')
    is_creator = subscription.is_creator(email)

    return f'''<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<title>TubeUp - 앱 연결</title>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;600;700;800&display=swap" rel="stylesheet">
<style>
* {{ margin:0; padding:0; box-sizing:border-box; }}
body {{ background:#0f0f13; color:#fff; font-family:Inter,sans-serif;
    display:flex; justify-content:center; align-items:center; min-height:100vh; padding:20px; }}
.card {{ background:linear-gradient(135deg,#1a1a2e 0%,#16162a 100%); border:1px solid #2d2d3b;
    border-radius:20px; padding:48px 40px; text-align:center; max-width:440px; width:100%;
    box-shadow:0 20px 60px rgba(0,0,0,0.5); }}
.icon {{ font-size:56px; margin-bottom:16px; }}
h1 {{ font-size:24px; font-weight:800; margin-bottom:8px; }}
.sub {{ color:#94a3b8; font-size:14px; line-height:1.6; margin-bottom:32px; }}
.code-input {{ display:flex; gap:10px; justify-content:center; margin-bottom:24px; }}
.code-input input {{ width:56px; height:64px; text-align:center; font-size:28px; font-weight:800;
    background:#0f0f18; border:2px solid #2d2d3b; border-radius:12px; color:#fff;
    text-transform:uppercase; outline:none; transition:border-color 0.2s; }}
.code-input input:focus {{ border-color:#e53e3e; box-shadow:0 0 0 3px rgba(229,62,62,0.2); }}
.btn {{ width:100%; padding:14px; background:linear-gradient(135deg,#e53e3e,#c53030); color:#fff;
    border:none; border-radius:12px; font-size:16px; font-weight:700; cursor:pointer;
    transition:transform 0.1s,opacity 0.2s; }}
.btn:hover {{ opacity:0.9; }}
.btn:active {{ transform:scale(0.98); }}
.btn:disabled {{ opacity:0.5; cursor:not-allowed; }}
.status {{ margin-top:20px; padding:12px 16px; border-radius:10px; font-size:13px; font-weight:600; display:none; }}
.status.ok {{ display:block; background:rgba(74,222,128,0.1); border:1px solid rgba(74,222,128,0.3); color:#4ade80; }}
.status.err {{ display:block; background:rgba(248,113,113,0.1); border:1px solid rgba(248,113,113,0.3); color:#f87171; }}
.status.warn {{ display:block; background:rgba(251,191,36,0.1); border:1px solid rgba(251,191,36,0.3); color:#fbbf24; }}
.user {{ color:#64748b; font-size:12px; margin-top:16px; }}
</style>
</head>
<body>
<div class="card">
    <div class="icon">🔗</div>
    <h1>앱 연결</h1>
    <p class="sub">TubeUp 앱 화면에 표시된<br><strong>4자리 코드</strong>를 입력해주세요.</p>
    {"" if is_creator else '<div class="status warn">⚠️ 크리에이터 요금제에서만 사용 가능합니다. <a href="/pricing" style="color:#fbbf24;">업그레이드 →</a></div>'}
    <div class="code-input" id="code-inputs">
        <input type="text" maxlength="1" autofocus>
        <input type="text" maxlength="1">
        <input type="text" maxlength="1">
        <input type="text" maxlength="1">
    </div>
    <button class="btn" id="confirm-btn" onclick="confirmCode()" {"disabled" if not is_creator else ""}>연결하기</button>
    <div class="status" id="status"></div>
    <p class="user">로그인: {email}</p>
</div>
<script>
// 코드 입력 UX — 자동 포커스 이동 + 붙여넣기 지원
const inputs = document.querySelectorAll('.code-input input');
inputs.forEach((inp, i) => {{
    inp.addEventListener('input', () => {{
        inp.value = inp.value.toUpperCase().replace(/[^A-Z0-9]/g, '');
        if (inp.value && i < 3) inputs[i+1].focus();
        if (getCode().length === 4) confirmCode();
    }});
    inp.addEventListener('keydown', (e) => {{
        if (e.key === 'Backspace' && !inp.value && i > 0) inputs[i-1].focus();
    }});
    inp.addEventListener('paste', (e) => {{
        e.preventDefault();
        const text = (e.clipboardData.getData('text') || '').toUpperCase().replace(/[^A-Z0-9]/g, '');
        for (let j = 0; j < 4; j++) inputs[j].value = text[j] || '';
        if (text.length >= 4) confirmCode();
    }});
}});
function getCode() {{ return Array.from(inputs).map(i => i.value).join(''); }}
async function confirmCode() {{
    const code = getCode();
    if (code.length !== 4) return;
    const btn = document.getElementById('confirm-btn');
    const st = document.getElementById('status');
    btn.disabled = true; btn.textContent = '연결 중...';
    st.className = 'status'; st.style.display = 'none';
    try {{
        const resp = await fetch('/api/pair/confirm', {{
            method: 'POST',
            headers: {{'Content-Type': 'application/json'}},
            body: JSON.stringify({{code}}),
        }});
        const data = await resp.json();
        if (data.success) {{
            st.className = 'status ok'; st.textContent = '✅ 연결 완료! 앱이 자동으로 시작됩니다.';
            st.style.display = 'block';
            btn.textContent = '완료!';
        }} else {{
            throw new Error(data.error || '알 수 없는 오류');
        }}
    }} catch(e) {{
        st.className = 'status err'; st.textContent = '❌ ' + e.message;
        st.style.display = 'block';
        btn.disabled = false; btn.textContent = '다시 시도';
    }}
}}
</script>
</body></html>'''



@app.route('/api/download-app-bundle', methods=['GET'])
def api_download_app_bundle():
    """config.json을 ZIP으로 반환 (로그인한 크리에이터 전용).
    EXE(190MB)는 GCS 공개 URL에서 직접 다운로드하고,
    이 엔드포인트는 인증 파일(config.json)만 경량 ZIP으로 제공합니다."""
    import io as _io
    import zipfile as _zf

    user_info = session.get('user_info')
    if not user_info:
        return redirect('/login')

    email = user_info.get('email', '')
    if not subscription.is_creator(email):
        return jsonify({'error': '크리에이터 요금제 전용 기능입니다.'}), 403

    # config.json 생성
    gemini_key = get_user_gemini_key(email) or ''
    elevenlabs_key = get_user_elevenlabs_key(email) or ''
    claude_key = get_user_claude_key(email) or ''
    token = _generate_license_token(email)
    config_data = json.dumps({
        'gemini_api_key': gemini_key,
        'elevenlabs_api_key': elevenlabs_key,
        'claude_api_key': claude_key,
        'license_token': token,
        'user_email': email,
        'issued_at': int(time.time()),
        'note': 'TubeUp 로컬 영상 생성기 설정 파일. exe 와 같은 폴더에 놓아주세요.'
    }, ensure_ascii=False, indent=2).encode('utf-8')

    # 기기 등록 초기화 (재발급 시 새 PC 자동 등록 가능하도록)
    try:
        subscription.clear_registered_device(email)
    except Exception:
        pass

    # config.json + 가이드 파일 포함 ZIP 생성
    # EXE(190MB)는 별도 GCS 직접 링크로 제공 (서버 메모리 절약)
    zip_buf = _io.BytesIO()
    with _zf.ZipFile(zip_buf, 'w', _zf.ZIP_DEFLATED) as zf:
        zf.writestr('config.json', config_data)
        # 가이드 파일 포함 (static/guide/)
        guide_dir = os.path.join(_APP_DIR, 'static', 'guide')
        if os.path.isdir(guide_dir):
            for _gf in os.listdir(guide_dir):
                _gf_path = os.path.join(guide_dir, _gf)
                if os.path.isfile(_gf_path):
                    with open(_gf_path, 'rb') as _f:
                        zf.writestr(_gf, _f.read())

    zip_buf.seek(0)
    from flask import Response
    return Response(
        zip_buf.read(),
        mimetype='application/zip',
        headers={'Content-Disposition': 'attachment; filename=TubeUp-config.zip'}
    )



@app.route('/api/activate-trial', methods=['POST'])
def api_activate_trial():
    """[v3.3.0] 신규 가입자 5일 무료이용권 활성화.
    - 이미 유료 구독 중이거나 trial 사용 이력이 있으면 거부
    - 동일 machine_id가 다른 계정에서 사용됐으면 거부 (PC 중복 방지)
    """
    user_info = session.get('user_info')
    if not user_info:
        return jsonify({'error': '로그인이 필요합니다.'}), 401

    email      = user_info.get('email', '')
    data       = request.get_json(silent=True) or {}
    machine_id = data.get('machine_id', '').strip()

    if not machine_id:
        return jsonify({'error': 'machine_id가 필요합니다.'}), 400

    success, message = subscription.activate_trial(email, machine_id)
    if success:
        remaining = subscription.get_trial_remaining_days(email)
        return jsonify({'success': True, 'message': message, 'remaining_days': remaining})
    else:
        return jsonify({'success': False, 'error': message}), 400


@app.route('/api/reset-device', methods=['POST'])
def api_reset_device():
    """마이페이지: 등록된 기기를 초기화 (기기 분실/교체 시)"""
    user_info = session.get('user_info')
    if not user_info:
        return jsonify({'error': '로그인이 필요합니다.'}), 401
    email = user_info.get('email', '')
    try:
        subscription.clear_registered_device(email)
        return jsonify({'success': True, 'message': '기기 등록이 초기화되었습니다.\nconfig.json을 재다운로드하면 새 기기에서 사용할 수 있습니다.'})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@app.route('/api/get-registered-device', methods=['GET'])
def api_get_registered_device():
    """마이페이지: 현재 등록된 기기 정보 조회"""
    user_info = session.get('user_info')
    if not user_info:
        return jsonify({'error': '로그인이 필요합니다.'}), 401
    email = user_info.get('email', '')
    try:
        device = subscription.get_registered_device(email)
        return jsonify({'device': device})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ─── Keepalive endpoint (UptimeRobot pings this every 5 min to prevent cold starts) ───
@app.route('/ping')
def ping():
    return 'OK', 200


# [v5.1.6] 온보딩 설문 — 마케팅 수신 동의 + 유입경로 (정보통신망법 §50, 개인정보보호법 §22 준수)
#   필드 위치: subscription_data 의 user doc 안에 함께 저장 (별도 컬렉션 X)
#   - marketing_consent: bool (영리목적 광고성 정보 수신 동의)
#   - marketing_consent_at: ISO timestamp (KST) — 동의 시각 법적 증거
#   - marketing_consent_method: 'web_popup'
#   - acquisition_source: 'youtube' | 'instagram' | 'threads' | 'other'
#   - acquisition_source_other: str (other 일 때 자유입력 원문, 50자 제한)
#   - onboarding_survey_completed_at: ISO timestamp — 제출 완료 시각 (팝업 다시 안 띄우는 트리거)
@app.route('/api/user/onboarding_survey', methods=['GET'])
def api_get_onboarding_survey():
    """현재 로그인한 유저의 온보딩 설문 상태 조회. 팝업 표시 여부 판단용."""
    user_info = session.get('user_info')
    if not user_info or not user_info.get('email'):
        return jsonify({"success": False, "error": "unauthorized"}), 401
    email = user_info['email'].lower().strip()
    try:
        _, u = subscription._get_user(email)
        return jsonify({
            "success": True,
            "completed": bool(u.get('onboarding_survey_completed_at')),
            "marketing_consent": u.get('marketing_consent'),
            "marketing_consent_at": u.get('marketing_consent_at'),
            "acquisition_source": u.get('acquisition_source'),
            "acquisition_source_other": u.get('acquisition_source_other'),
            "completed_at": u.get('onboarding_survey_completed_at'),
        })
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/user/onboarding_survey', methods=['POST'])
def api_post_onboarding_survey():
    """온보딩 설문 제출. 마케팅 동의 + 유입경로 저장.
    정보통신망법 §50 ② — 동의 시점 + 방법 기록 필수 (분쟁 시 입증 책임이 사업자에게 있음).
    """
    user_info = session.get('user_info')
    if not user_info or not user_info.get('email'):
        return jsonify({"success": False, "error": "unauthorized"}), 401
    email = user_info['email'].lower().strip()
    try:
        body = request.get_json(silent=True) or {}
        # 마케팅 동의: 명시적 bool. None/누락 → 거부 (의도되지 않은 동의 방지)
        if 'marketing_consent' not in body or not isinstance(body.get('marketing_consent'), bool):
            return jsonify({"success": False, "error": "marketing_consent_required"}), 400
        marketing_consent = bool(body['marketing_consent'])

        # 유입경로: 화이트리스트 검증
        source = str(body.get('acquisition_source', '')).strip().lower()
        if source not in ('youtube', 'instagram', 'threads', 'other'):
            return jsonify({"success": False, "error": "invalid_source"}), 400
        source_other = ''
        if source == 'other':
            source_other = str(body.get('acquisition_source_other', '')).strip()[:50]

        # KST ISO timestamp
        from datetime import datetime, timezone, timedelta
        now_kst = datetime.now(timezone(timedelta(hours=9))).isoformat(timespec='seconds')

        data, u = subscription._get_user(email)
        u['marketing_consent'] = marketing_consent
        u['marketing_consent_at'] = now_kst
        u['marketing_consent_method'] = 'web_popup'
        u['acquisition_source'] = source
        u['acquisition_source_other'] = source_other
        u['onboarding_survey_completed_at'] = now_kst
        subscription.save_data(data)

        return jsonify({"success": True, "completed_at": now_kst})
    except Exception as e:
        import traceback; traceback.print_exc()
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/user/marketing_consent', methods=['POST'])
def api_update_marketing_consent():
    """마케팅 수신 동의 철회/변경. 정보통신망법 §50 ④ — 사용자가 언제든 철회할 수 있어야 함."""
    user_info = session.get('user_info')
    if not user_info or not user_info.get('email'):
        return jsonify({"success": False, "error": "unauthorized"}), 401
    email = user_info['email'].lower().strip()
    try:
        body = request.get_json(silent=True) or {}
        if not isinstance(body.get('marketing_consent'), bool):
            return jsonify({"success": False, "error": "invalid_value"}), 400
        from datetime import datetime, timezone, timedelta
        now_kst = datetime.now(timezone(timedelta(hours=9))).isoformat(timespec='seconds')
        data, u = subscription._get_user(email)
        u['marketing_consent'] = bool(body['marketing_consent'])
        # 변경 이력 — 마지막 변경 시각만 갱신 (감사 로그는 별도)
        u['marketing_consent_at'] = now_kst
        subscription.save_data(data)
        return jsonify({"success": True, "marketing_consent": u['marketing_consent'], "updated_at": now_kst})
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/app-version', methods=['GET'])
def api_app_version():
    """PC 앱 버전 체크용 엔드포인트.
    GCS EXE 커스텀 메타데이터(x-goog-meta-version)에서 자동 읽기.
    → 로컬앱 빌드 후 GCS 업로드만 하면 웹 배지가 자동으로 바뀜 (Cloud Run 재배포 불필요)
    """
    import requests as _req
    GCS_EXE_URL = 'https://storage.googleapis.com/dducksang-b209b_cloudbuild/downloads/TubeUp-VideoMaker.exe'
    try:
        r = _req.head(GCS_EXE_URL, timeout=5)
        latest = r.headers.get('x-goog-meta-version', '').strip()
        if not latest:
            latest = '0.0.0'
    except Exception:
        latest = '0.0.0'
    return latest, 200, {'Content-Type': 'text/plain; charset=utf-8'}


# ============================================================================
# [community-v1] 튜브업 광장 (커뮤니티 게시판)
# ----------------------------------------------------------------------------
# Firestore 컬렉션 구조:
#   community_users/{email_safe}        — 사용자별 닉네임/강사여부
#       email, nickname, nickname_lower, is_instructor, created_at_ts
#   community_nicknames/{nickname_lower} — 닉네임 유일성 인덱스
#       email, reserved_at_ts
#   community_posts/{post_id}            — 게시글
#       board (brag/slump/review/tip), platform (yt/shorts/reels/tiktok/all/etc),
#       title, content, preview, author_email, author_nickname, is_instructor,
#       likes_count, comments_count, created_at_ts (int seconds), deleted (bool)
#
# Why 별도 community_users / community_nicknames:
#   - 기존 사용자 시스템(email_users 등)을 건드리지 않고 커뮤니티 자산만 분리
#   - 닉네임 변경/탈퇴 시에도 게시글 메타는 유지 (author_nickname 캐시)
# ============================================================================

import db as _community_db  # 재바인딩 충돌 방지를 위한 alias
import re as _community_re

_COMMUNITY_BOARDS = {'brag', 'slump', 'review', 'tip'}
# [community-v1] 'shorts' 는 'yt' 로 통합 (사용자 요구). 'all' 은 legacy 데이터 호환용 유지.
_COMMUNITY_PLATFORMS = {'yt', 'reels', 'tiktok', 'all', 'etc'}
_COMMUNITY_NICKNAME_RE = _community_re.compile(r'^[가-힣a-zA-Z0-9_]+$')
_COMMUNITY_NICK_MIN_KO = 2
_COMMUNITY_NICK_MIN_EN = 3
_COMMUNITY_NICK_MAX = 15
# 운영자/시스템 등 도용 방지 금칙어 (소문자 비교)
_COMMUNITY_NICK_BANNED = {
    'admin', 'administrator', 'root', 'system', 'tubeup', 'tube-up', 'tubeupofficial',
    'operator', '운영자', '관리자', '튜브업', '튜브업공식', 'official',
    'support', 'help', 'staff', '스태프', 'sysop',
}

def _community_email_safe(email: str) -> str:
    """이메일을 Firestore 문서 ID 로 사용하기 위해 변환 (점 → _dot_).
    기존 코드(active_sessions)와 동일한 패턴."""
    return (email or '').lower().strip().replace('.', '_dot_')

def _community_validate_nickname(nick: str):
    """(ok, error_msg) 반환. 형식/금칙어/길이 체크."""
    if not nick:
        return False, '닉네임을 입력하세요.'
    nick = nick.strip()
    if len(nick) > _COMMUNITY_NICK_MAX:
        return False, f'닉네임은 최대 {_COMMUNITY_NICK_MAX}자까지 가능합니다.'
    # 한글 / 영숫자 / 언더스코어만 허용
    if not _COMMUNITY_NICKNAME_RE.match(nick):
        return False, '한글, 영문, 숫자, _ 만 사용할 수 있습니다.'
    # 한글이 1자라도 있으면 한글 모드 (최소 2자), 아니면 영문 모드 (최소 3자)
    has_korean = any('가' <= ch <= '힯' for ch in nick)
    if has_korean and len(nick) < _COMMUNITY_NICK_MIN_KO:
        return False, f'한글 닉네임은 {_COMMUNITY_NICK_MIN_KO}자 이상이어야 합니다.'
    if not has_korean and len(nick) < _COMMUNITY_NICK_MIN_EN:
        return False, f'영문 닉네임은 {_COMMUNITY_NICK_MIN_EN}자 이상이어야 합니다.'
    if nick.lower() in _COMMUNITY_NICK_BANNED:
        return False, '사용할 수 없는 닉네임입니다.'
    return True, ''

def _community_get_user_doc(email: str):
    """사용자의 community 정보 (없으면 None)."""
    if not email:
        return None
    db_client = _community_db._ensure_initialized()
    if db_client is None:
        return None
    snap = db_client.collection('community_users').document(_community_email_safe(email)).get()
    return snap.to_dict() if snap.exists else None

def _community_extract_first_image(content: str) -> str:
    """[v5.5.9] 본문 HTML 에서 첫 번째 <img src="..."> 의 URL 추출 — OG 미리보기 이미지용.
    절대 URL (http/https) 만 반환. data: URL 이나 빈 값은 제외. 없으면 빈 문자열."""
    if not content:
        return ''
    m = _community_re.search(r'<img[^>]+src=["\']([^"\']+)["\']', content, flags=_community_re.I)
    if not m:
        return ''
    url = (m.group(1) or '').strip()
    if not url or url.startswith('data:'):
        return ''
    return url


def _community_extract_preview(content: str, max_len: int = 200) -> str:
    """본문에서 미리보기 텍스트 생성 (HTML 태그/마크다운 모두 제거).
    Quill HTML / legacy markdown 둘 다 처리 가능."""
    if not content:
        return ''
    txt = _community_re.sub(r'<[^>]+>', ' ', content)  # HTML 태그 제거
    txt = _community_re.sub(r'^#+\s*', '', txt, flags=_community_re.M)
    txt = _community_re.sub(r'!\[.*?\]\(.*?\)', '', txt)
    txt = _community_re.sub(r'\[(.*?)\]\(.*?\)', r'\1', txt)
    # HTML entity decode
    txt = txt.replace('&nbsp;', ' ').replace('&amp;', '&').replace('&lt;', '<').replace('&gt;', '>').replace('&quot;', '"').replace('&#39;', "'")
    txt = _community_re.sub(r'\s+', ' ', txt).strip()
    if len(txt) > max_len:
        txt = txt[:max_len] + '…'
    return txt


# [community-v1] HOT 점수 — '인기순' 정렬 가중치.
# 공식: likes + comments*2 + views*0.1 - reports*5 + freshness_bonus + verified_bonus
# - 댓글 가중치 높음 (참여도 = 진짜 인기 신호)
# - 조회수 약함 (단순 클릭 = 약한 신호)
# - 신고는 강한 페널티 (악성/스팸 글 베스트 진입 차단)
# - 신선도: 24시간 이내 +10, 7일까지 점진 감소 → 묵은 글 영원히 1위 차지 방지
# - verified +5 (검증된 자랑글 약간 우대)
def _community_compute_hot_score(post: dict, now_ts: int = None) -> float:
    if now_ts is None:
        import time as _t
        now_ts = int(_t.time())
    likes = int(post.get('likes_count', 0) or 0)
    comments = int(post.get('comments_count', 0) or 0)
    views = int(post.get('views_count', 0) or 0)
    reports = int(post.get('reports_count', 0) or 0)

    base = likes + comments * 2.0 + views * 0.1 - reports * 5.0

    age_hours = max(0, (now_ts - int(post.get('created_at_ts', 0) or 0)) / 3600.0)
    if age_hours <= 24:
        freshness = 10.0
    elif age_hours <= 168:
        freshness = 10.0 * (1 - (age_hours - 24) / 144.0)
    else:
        freshness = 0.0

    if post.get('verified'):
        base += 5.0

    return base + freshness


# [community-v1] 글 검색 키워드 매칭 — Firestore native full-text 미지원이라 Python 단계 substring.
# search_in: 'title' / 'content' / 'nickname' / 'all'.
def _community_match_post_keyword(post: dict, q: str, search_in: str = 'all') -> bool:
    if not q:
        return True
    q = q.lower()
    title = (post.get('title') or '').lower()
    nickname = (post.get('author_nickname') or '').lower()
    # content/preview — HTML 태그 제거 후 검색
    raw_content = post.get('content') or post.get('preview') or ''
    content = _community_re.sub(r'<[^>]+>', ' ', raw_content).lower() if raw_content else ''

    if search_in == 'title':
        return q in title
    if search_in == 'content':
        return q in content
    if search_in == 'nickname':
        return q in nickname
    # all — 어디든 매칭되면 통과
    return q in title or q in content or q in nickname


# [community-v1] 해시태그 추출 — 본문 텍스트 + 사용자 입력 태그 모두 수집.
# 추출 규칙: #한글영숫자_ 1자 이상, 최대 20자. 글당 최대 10개.
def _community_extract_hashtags(content: str, manual_tags=None) -> list:
    tags = set()
    if content:
        text = _community_re.sub(r'<[^>]+>', ' ', content)
        for m in _community_re.finditer(r'#([가-힣A-Za-z0-9_]{1,20})', text):
            tags.add(m.group(1).lower())
    if manual_tags:
        for t in manual_tags:
            t = (t or '').strip().lstrip('#').lower()
            if t and 1 <= len(t) <= 20 and _community_re.match(r'^[가-힣a-z0-9_]+$', t):
                tags.add(t)
    return sorted(tags)[:10]


# [community-v1] Quill 에디터 HTML sanitize (XSS 방어).
# Why: Quill 출력은 안전하지만 클라이언트 조작 가능 → bleach 화이트리스트 검증.
def _community_sanitize_html(html: str) -> str:
    if not html:
        return ''
    try:
        import bleach
    except ImportError:
        # bleach 없으면 fallback — 위험한 태그만 제거
        return _community_re.sub(r'<(script|object|embed|style|link|meta)\b[^>]*>.*?</\1>',
                                  '', html, flags=_community_re.IGNORECASE | _community_re.DOTALL)

    ALLOWED_TAGS = [
        'p', 'br', 'span', 'div', 'strong', 'em', 'u', 's', 'sub', 'sup', 'b', 'i',
        'h1', 'h2', 'h3', 'h4', 'ul', 'ol', 'li', 'blockquote', 'pre', 'code', 'hr',
        'a', 'img', 'iframe', 'figure', 'figcaption',
    ]
    ALLOWED_ATTRS = {
        '*': ['class'],
        'a': ['href', 'target', 'rel', 'title'],
        'img': ['src', 'alt', 'width', 'height', 'style'],
        'iframe': ['src', 'width', 'height', 'frameborder', 'allowfullscreen', 'allow', 'style'],
        'span': ['style'],
        'p': ['style'],
        'div': ['style'],
        'h1': ['style'], 'h2': ['style'], 'h3': ['style'], 'h4': ['style'],
        'li': ['style'],
        'figure': ['class', 'style'],
    }
    cleaned = bleach.clean(
        html,
        tags=ALLOWED_TAGS,
        attributes=ALLOWED_ATTRS,
        protocols=['http', 'https'],
        strip=True,
        strip_comments=True,
    )
    # iframe src — youtube/vimeo 만 허용
    def _check_iframe(m):
        full = m.group(0)
        src_match = _community_re.search(r'src="([^"]+)"', full)
        if not src_match:
            return ''
        src = src_match.group(1)
        if _community_re.match(r'^https?://(www\.)?(youtube\.com/embed/|youtu\.be/|player\.vimeo\.com/)', src):
            return full
        return ''
    cleaned = _community_re.sub(r'<iframe[^>]*>.*?</iframe>', _check_iframe, cleaned, flags=_community_re.DOTALL)
    return cleaned

def _community_time_ago(ts: int) -> str:
    """초 타임스탬프 → '3시간 전' 등."""
    import time as _t
    now = int(_t.time())
    diff = max(0, now - int(ts or 0))
    if diff < 60:
        return '방금'
    if diff < 3600:
        return f'{diff // 60}분 전'
    if diff < 86400:
        return f'{diff // 3600}시간 전'
    if diff < 86400 * 7:
        return f'{diff // 86400}일 전'
    if diff < 86400 * 30:
        return f'{diff // (86400*7)}주 전'
    return f'{diff // (86400*30)}달 전'


# [community-v1] context_processor: 모든 템플릿에 community_nickname + saved_api_key 자동 주입.
@app.context_processor
def _inject_community_nickname():
    user_info = session.get('user_info')
    if not (user_info and user_info.get('email')):
        return {'community_nickname': None, 'saved_api_key': ''}
    nick = session.get('community_nickname')
    if 'community_nickname' not in session:
        try:
            udoc = _community_get_user_doc(user_info['email'])
            nick = (udoc or {}).get('nickname')
        except Exception as e:
            print(f"[COMMUNITY] context nickname lookup failed: {e}")
            nick = None
        session['community_nickname'] = nick
    api_key = ''
    try:
        api_key = get_user_api_key(user_info['email']) or ''
    except Exception:
        pass
    return {'community_nickname': nick, 'saved_api_key': api_key}


def _community_get_nickname_for_session():
    """현재 세션 사용자의 닉네임 + 플랜 + saved_api_key 반환.
    [community-v1] saved_api_key 추가: community 사이드바 키 지갑 모달이 다른 페이지와 동일 작동.
    """
    user_info = session.get('user_info')
    nickname = None
    remaining_days = 0
    plan_info = None
    saved_api_key = ''
    if user_info and user_info.get('email'):
        email = user_info['email']
        if 'community_nickname' in session:
            nickname = session.get('community_nickname')
        else:
            try:
                udoc = _community_get_user_doc(email)
                if udoc:
                    nickname = udoc.get('nickname')
                session['community_nickname'] = nickname
            except Exception as e:
                print(f"[COMMUNITY] get_user_doc failed: {e}")
        try:
            remaining_days = subscription.get_remaining_days(email)
            plan_info = subscription.get_plan_info(email)
        except Exception as e:
            print(f"[COMMUNITY] subscription lookup failed: {e}")
        try:
            saved_api_key = get_user_api_key(email) or ''
        except Exception as e:
            print(f"[COMMUNITY] get_user_api_key failed: {e}")
    return user_info, nickname, remaining_days, plan_info, saved_api_key


@app.route('/community')
def community_index():
    """튜브업 광장 메인 페이지. 비로그인도 읽기는 가능."""
    user_info, nickname, remaining_days, plan_info, saved_api_key = _community_get_nickname_for_session()
    return render_template('community/index.html',
                           user_info=user_info, community_nickname=nickname,
                           remaining_days=remaining_days, plan_info=plan_info,
                           active_menu='community')


@app.route('/community/brag')
def community_brag():
    """🔥 자랑방 — board=brag 만 보여주는 카테고리 페이지."""
    user_info, nickname, remaining_days, plan_info, saved_api_key = _community_get_nickname_for_session()
    return render_template('community/brag.html',
                           user_info=user_info, community_nickname=nickname,
                           remaining_days=remaining_days, plan_info=plan_info,
                           active_menu='community')


@app.route('/community/write')
def community_write():
    """글 작성 페이지 (전용 페이지). 비로그인이면 로그인 페이지로 리다이렉트."""
    user_info, nickname, remaining_days, plan_info, saved_api_key = _community_get_nickname_for_session()
    if not user_info or not user_info.get('email'):
        return redirect('/login?next=/community/write')
    pre_board = (request.args.get('board') or '').strip().lower()
    if pre_board not in _COMMUNITY_BOARDS:
        pre_board = ''
    return render_template('community/write.html',
                           user_info=user_info, community_nickname=nickname,
                           remaining_days=remaining_days, plan_info=plan_info,
                           active_menu='community', pre_board=pre_board)


def _community_format_post_for_detail(doc_dict, post_id, viewer_email=None):
    """글 상세 페이지용 포스트 객체 변환 (KST 시간 포함)."""
    if not doc_dict:
        return None
    p = dict(doc_dict)
    p['id'] = post_id
    p['time_ago'] = _community_time_ago(p.get('created_at_ts', 0))

    # KST ISO timestamp for "작성/수정" 표시
    from datetime import datetime, timezone, timedelta
    kst = timezone(timedelta(hours=9))
    if p.get('created_at_ts'):
        p['created_at_kst'] = datetime.fromtimestamp(p['created_at_ts'], kst).strftime('%Y.%m.%d %H:%M')
    if p.get('updated_at_ts'):
        p['updated_at_kst'] = datetime.fromtimestamp(p['updated_at_ts'], kst).strftime('%Y.%m.%d %H:%M')
    return p


def _community_avatar_color(name):
    """닉네임 기반 안정적 아바타 컬러 (서버측 — Jinja 템플릿에서 사용)."""
    colors = ['#ff7a00','#1f7a4d','#3658c4','#c8205a','#7a3fb7','#0a8c8c','#b07b00','#5641a9']
    h = 0
    for ch in (name or ''):
        h = (h * 31 + ord(ch)) & 0xffff
    return colors[h % len(colors)]


@app.route('/community/post/<post_id>')
def community_post_detail(post_id):
    """글 상세 페이지. 비로그인도 읽기 가능. 조회수는 로그인 시에만 증가 (로그인 사용자별 1회)."""
    user_info, nickname, remaining_days, plan_info, saved_api_key = _community_get_nickname_for_session()
    common_ctx = dict(user_info=user_info, community_nickname=nickname,
                      remaining_days=remaining_days, plan_info=plan_info, active_menu='community')
    db_client = _community_db._ensure_initialized()
    if db_client is None:
        return render_template('community/post_detail.html', **common_ctx,
                               post=None, author_color='#7a3fb7', self_avatar_color='#7a3fb7')
    try:
        snap = db_client.collection('community_posts').document(post_id).get()
        if not snap.exists:
            return render_template('community/post_detail.html', **common_ctx,
                                   post=None, author_color='#7a3fb7', self_avatar_color='#7a3fb7')
        d = snap.to_dict() or {}
        if d.get('deleted'):
            return render_template('community/post_detail.html', **common_ctx,
                                   post=None, author_color='#7a3fb7', self_avatar_color='#7a3fb7')

        # 조회수 증가 — 로그인 사용자별 1회 (community_post_views 컬렉션으로 dedupe)
        # [v5.5.1] 작성자 본인이 자기 글 보는 건 조회수 카운트 안 함
        if user_info and user_info.get('email'):
            viewer_email_lc = (user_info.get('email') or '').lower()
            author_email_lc = (d.get('author_email') or '').lower()
            is_self_view = bool(viewer_email_lc and author_email_lc and viewer_email_lc == author_email_lc)
            if not is_self_view:
                try:
                    viewer_safe = _community_email_safe(user_info['email'])
                    view_doc_id = f"{post_id}__{viewer_safe}"
                    view_ref = db_client.collection('community_post_views').document(view_doc_id)
                    if not view_ref.get().exists:
                        import time as _t
                        view_ref.set({'post_id': post_id, 'email': user_info['email'], 'viewed_at_ts': int(_t.time())})
                        from firebase_admin import firestore as _fbfs
                        db_client.collection('community_posts').document(post_id).update({
                            'views_count': _fbfs.Increment(1)
                        })
                        d['views_count'] = (d.get('views_count', 0) or 0) + 1
                except Exception as _e_view:
                    print(f"[COMMUNITY] view increment failed: {_e_view}")

        post = _community_format_post_for_detail(d, post_id, viewer_email=(user_info or {}).get('email'))

        # 작성자 아바타 컬러
        author_color = _community_avatar_color(post.get('author_nickname'))
        self_color = _community_avatar_color(nickname or (user_info or {}).get('name') or '?')

        # [v5.6.2] OG 미리보기용 이미지 — 우선순위:
        #   1) 본문 첫 이미지가 있으면 그것 (사용자가 첨부한 스샷이 가장 정보성 높음)
        #   2) 없으면 동적 OG (글별 제목/작성자/게시판이 들어간 1200×630 자동 생성 카드)
        og_image = _community_extract_first_image(post.get('content') or '')
        if not og_image:
            og_image = f'https://tubeup.kr/api/community/og/{post_id}.png'

        # 좋아요/북마크 상태 (로그인 사용자만)
        liked = False
        bookmarked = False
        if user_info and user_info.get('email'):
            try:
                u_safe = _community_email_safe(user_info['email'])
                like_id = f"{post_id}__{u_safe}"
                liked = db_client.collection('community_post_likes').document(like_id).get().exists
                bm_id = f"{u_safe}__{post_id}"
                bookmarked = db_client.collection('community_bookmarks').document(bm_id).get().exists
            except Exception:
                pass

        return render_template('community/post_detail.html', **common_ctx,
                               post=post, author_color=author_color, self_avatar_color=self_color,
                               liked=liked, bookmarked=bookmarked, og_image=og_image)
    except Exception as e:
        print(f"[COMMUNITY] post detail failed: {e}")
        return render_template('community/post_detail.html', **common_ctx,
                               post=None, author_color='#7a3fb7', self_avatar_color='#7a3fb7')


@app.route('/instructors/<nickname>')
def community_instructor_profile(nickname):
    """강사(또는 일반 사용자) 프로필 페이지. 채널 URL 비공개 정책."""
    user_info, viewer_nick, remaining_days, plan_info, saved_api_key = _community_get_nickname_for_session()
    db_client = _community_db._ensure_initialized()
    profile = None
    if db_client is not None:
        try:
            nick_lower = (nickname or '').strip().lower()
            nick_doc = db_client.collection('community_nicknames').document(nick_lower).get()
            if nick_doc.exists:
                owner_email = (nick_doc.to_dict() or {}).get('email')
                if owner_email:
                    udoc_snap = db_client.collection('community_users').document(_community_email_safe(owner_email)).get()
                    if udoc_snap.exists:
                        profile = udoc_snap.to_dict() or {}
                        # 보안: 채널 URL 류는 절대 응답에 포함하지 않음 (애초에 저장 X 이지만 방어)
                        for blocked in ('channel_url', 'channel_id', 'youtube_url', 'instagram_url', 'tiktok_url'):
                            profile.pop(blocked, None)
        except Exception as e:
            print(f"[COMMUNITY] instructor profile lookup failed: {e}")

    avatar = _community_avatar_color((profile or {}).get('nickname') or nickname)
    return render_template('community/instructor.html',
                           user_info=user_info, community_nickname=viewer_nick,
                           remaining_days=remaining_days, plan_info=plan_info, active_menu='community',
                           profile=profile, profile_nickname=nickname, avatar_color=avatar)


@app.route('/api/community/nickname', methods=['GET', 'POST'])
def api_community_nickname():
    """닉네임 조회/등록. POST 시 트랜잭션으로 유일성 보장."""
    user_info = session.get('user_info')
    if not user_info or not user_info.get('email'):
        return jsonify({'success': False, 'error': '로그인이 필요합니다.'}), 401
    email = user_info['email'].lower().strip()
    db_client = _community_db._ensure_initialized()
    if db_client is None:
        return jsonify({'success': False, 'error': 'DB unavailable'}), 503

    if request.method == 'GET':
        udoc = _community_get_user_doc(email) or {}
        return jsonify({'success': True, 'nickname': udoc.get('nickname')})

    # POST — 닉네임 등록 (변경 포함)
    body = request.get_json(silent=True) or {}
    nick = (body.get('nickname') or '').strip()
    ok, err = _community_validate_nickname(nick)
    if not ok:
        return jsonify({'success': False, 'error': err}), 400
    nick_lower = nick.lower()

    # [community-v1] 30일 cooldown 제거 — 사용자 자유 변경 허용.
    # 안전장치: rate-limit 분당 5회 (UI 폭클릭 / 자동 어뷰징 방지)
    import time as _t
    now_ts = int(_t.time())
    if not _check_rate_limit(f'community_nick_change:{email}', limit=5, window=60):
        return jsonify({'success': False, 'error': '잠시 후 다시 시도해주세요.'}), 429
    udoc = _community_get_user_doc(email) or {}
    prev_nickname = udoc.get('nickname')

    # 트랜잭션으로 유일성 확보
    # [community-v1] firebase_admin.firestore 는 모듈 import 시점에 같이 가져와야
    #   @firestore.transactional 데코레이터가 작동함 (함수 정의 시점 평가)
    from firebase_admin import firestore as _fbfs

    user_safe = _community_email_safe(email)
    nick_ref = db_client.collection('community_nicknames').document(nick_lower)
    user_ref = db_client.collection('community_users').document(user_safe)

    transaction = db_client.transaction()

    @_fbfs.transactional
    def _claim(tx):
        nick_snap = nick_ref.get(transaction=tx)
        if nick_snap.exists:
            owner = (nick_snap.to_dict() or {}).get('email')
            if owner and owner != email:
                raise ValueError('이미 사용 중인 닉네임입니다.')
            # 본인이 이미 점유 중 → noop 처리
        # 본인이 이전 닉네임 가지고 있으면 해제
        prev_nick = (udoc or {}).get('nickname_lower')
        if prev_nick and prev_nick != nick_lower:
            tx.delete(db_client.collection('community_nicknames').document(prev_nick))
        tx.set(nick_ref, {'email': email, 'reserved_at_ts': now_ts})
        tx.set(user_ref, {
            'email': email,
            'nickname': nick,
            'nickname_lower': nick_lower,
            'nickname_changed_at_ts': now_ts,
            'is_instructor': udoc.get('is_instructor', False),
            'created_at_ts': udoc.get('created_at_ts', now_ts),
        }, merge=True)

    try:
        _claim(transaction)
        # [community-v1] 세션 캐시 즉시 갱신 — 다음 페이지 로드부터 사이트 전체에 새 닉네임 반영
        session['community_nickname'] = nick
        # [community-v1] 변경 이력 audit log — 문제 발생 시 운영자 추적용 (admin 페이지에서 조회)
        if prev_nickname and prev_nickname != nick:
            try:
                db_client.collection('community_nickname_history').add({
                    'email': email,
                    'old_nickname': prev_nickname,
                    'new_nickname': nick,
                    'changed_at_ts': now_ts,
                })
            except Exception as _e_log:
                print(f"[COMMUNITY] nickname history log failed: {_e_log}")
        return jsonify({'success': True, 'nickname': nick})
    except ValueError as ve:
        return jsonify({'success': False, 'error': str(ve)}), 409
    except Exception as e:
        print(f"[COMMUNITY] claim_nickname failed: {e}")
        return jsonify({'success': False, 'error': '닉네임 등록 실패'}), 500


@app.route('/api/community/posts', methods=['GET', 'POST'])
def api_community_posts():
    """게시글 목록 조회 / 새 글 작성."""
    db_client = _community_db._ensure_initialized()
    if db_client is None:
        return jsonify({'success': False, 'error': 'DB unavailable'}), 503

    if request.method == 'GET':
        # 필터 파라미터
        board = (request.args.get('board') or '').strip().lower()
        platform = (request.args.get('platform') or 'all').strip().lower()
        sort = (request.args.get('sort') or 'recent').strip().lower()
        try:
            limit = max(1, min(50, int(request.args.get('limit', 20))))
        except (TypeError, ValueError):
            limit = 20
        # [v5.5.1] page 기반 페이지네이션 — 더보기 무한스크롤 → 숫자 버튼 페이징으로 전환
        try:
            page = max(1, int(request.args.get('page', 1) or 1))
        except (TypeError, ValueError):
            page = 1
        period = (request.args.get('period') or '').strip().lower()
        cursor = request.args.get('cursor')  # legacy — 사용 안 하지만 호환 위해 보존
        # [community-v1] verified='1' 면 ✅ 검증된 인증 글만 (자랑방 segmented 컨트롤에서 사용)
        verified_only = (request.args.get('verified') or '').strip() in {'1', 'true', 'yes'}

        # [community-v1] author_email 필터 — 강사 프로필/작성자의 다른 글 위젯에서 사용
        author_email = (request.args.get('author_email') or '').strip().lower()
        # [community-v1] hashtag 필터 — /community?tag=쇼츠 같은 식
        hashtag = (request.args.get('hashtag') or request.args.get('tag') or '').strip().lstrip('#').lower()
        # [community-v1] 검색 파라미터 — q (키워드) + search_in (title/content/nickname/all)
        search_q = (request.args.get('q') or '').strip().lower()
        search_in = (request.args.get('search_in') or 'all').strip().lower()
        if search_in not in {'title', 'content', 'nickname', 'all'}:
            search_in = 'all'
        # [community-v1] 기간 필터 — from/to (ISO YYYY-MM-DD) 또는 period preset
        from datetime import datetime as _dt, timezone as _tz, timedelta as _td
        kst = _tz(_td(hours=9))
        custom_from_ts = None; custom_to_ts = None
        from_str = (request.args.get('from') or '').strip()
        to_str = (request.args.get('to') or '').strip()
        if from_str:
            try: custom_from_ts = int(_dt.strptime(from_str, '%Y-%m-%d').replace(tzinfo=kst).timestamp())
            except Exception: pass
        if to_str:
            try: custom_to_ts = int(_dt.strptime(to_str, '%Y-%m-%d').replace(tzinfo=kst).timestamp()) + 86400
            except Exception: pass
        # series_id 필터 — 시리즈 페이지에서 사용
        series_id_filter = (request.args.get('series_id') or '').strip() or None

        # [v5.5.1] bookmarked 필터 — 본인 북마크한 글만 모아보기
        bookmarked_only = (request.args.get('bookmarked') or '').strip() in {'1', 'true', 'yes'}
        bookmarked_post_ids = None
        if bookmarked_only:
            ui = session.get('user_info') or {}
            email_b = (ui.get('email') or '').lower().strip()
            if not email_b:
                return jsonify({'success': True, 'posts': [], 'next_cursor': None})
            try:
                u_safe_b = _community_email_safe(email_b)
                bm_iter = db_client.collection('community_bookmarks') \
                    .where('email', '==', email_b) \
                    .order_by('bookmarked_at_ts', direction='DESCENDING') \
                    .limit(200).stream()
                bookmarked_post_ids = [(b.to_dict() or {}).get('post_id') for b in bm_iter]
                bookmarked_post_ids = [pid for pid in bookmarked_post_ids if pid]
            except Exception as _e_bm:
                # 인덱스 미빌드 fallback — order_by 빼고 재시도
                try:
                    bm_iter = db_client.collection('community_bookmarks') \
                        .where('email', '==', email_b).limit(200).stream()
                    rows = [(b.to_dict() or {}) for b in bm_iter]
                    rows.sort(key=lambda r: -(r.get('bookmarked_at_ts', 0) or 0))
                    bookmarked_post_ids = [r.get('post_id') for r in rows if r.get('post_id')]
                except Exception as _e_bm2:
                    print(f"[COMMUNITY] bookmark fetch failed: {_e_bm2}")
                    bookmarked_post_ids = []
            if not bookmarked_post_ids:
                return jsonify({'success': True, 'posts': [], 'next_cursor': None})
        # [community-v1] author_nickname 필터 — 닉네임으로 강사 프로필 페이지에서 사용
        # email 은 보안 이슈로 클라이언트에 노출 안 함 → nickname 으로 서버 사이드에서 email 조회
        author_nickname = (request.args.get('author_nickname') or '').strip()
        if author_nickname and not author_email:
            try:
                nick_doc = db_client.collection('community_nicknames').document(author_nickname.lower()).get()
                if nick_doc.exists:
                    author_email = ((nick_doc.to_dict() or {}).get('email') or '').lower()
                else:
                    # 존재하지 않는 닉네임 → 빈 결과
                    return jsonify({'success': True, 'posts': [], 'next_cursor': None})
            except Exception as _e_nick:
                print(f"[COMMUNITY] nickname → email lookup failed: {_e_nick}")

        try:
            from google.cloud.firestore_v1 import Query
            q = db_client.collection('community_posts').where('deleted', '==', False)
            if board and board in _COMMUNITY_BOARDS:
                q = q.where('board', '==', board)
            if platform and platform != 'all' and platform in _COMMUNITY_PLATFORMS:
                q = q.where('platform', '==', platform)
            if verified_only:
                q = q.where('verified', '==', True)
            if author_email:
                q = q.where('author_email', '==', author_email)
            if hashtag:
                q = q.where('hashtags', 'array_contains', hashtag)
            if series_id_filter:
                q = q.where('series_id', '==', series_id_filter)

            # 기간 필터 (week / month / day / 3month / year / custom)
            if period in {'day', 'week', 'month', '3month', 'year'}:
                import time as _t
                periods_sec = {'day': 86400, 'week': 7*86400, 'month': 30*86400, '3month': 90*86400, 'year': 365*86400}
                cutoff_ts = int(_t.time()) - periods_sec[period]
                q = q.where('created_at_ts', '>=', cutoff_ts)
            elif custom_from_ts:
                q = q.where('created_at_ts', '>=', custom_from_ts)
            if custom_to_ts:
                q = q.where('created_at_ts', '<', custom_to_ts)

            # [community-v1] sort=popular 는 HOT 점수 (likes + comments*2 + views*0.1 - reports*5 + freshness)
            # 가중치 정렬은 Firestore order_by 로 못 하니 → 후보군 200개 fetch 후 Python rank.
            use_hot_rerank = (sort == 'popular')

            if sort == 'recent':
                q = q.order_by('created_at_ts', direction=Query.DESCENDING)
            elif sort == 'popular':
                # 후보 200개 — likes_count 기준으로 일단 가져온 뒤 hot_score 로 재정렬
                q = q.order_by('likes_count', direction=Query.DESCENDING)
            elif sort == 'comments':
                q = q.order_by('comments_count', direction=Query.DESCENDING)
            else:
                q = q.order_by('created_at_ts', direction=Query.DESCENDING)

            # [v5.5.1] page-based pagination — 후보군을 넉넉히 (최대 500) 가져와 Python 에서 슬라이스.
            # Why: cursor + 더보기 방식은 inline display:flex 가 hidden 속성 무력화시켜 중복 발생 + 사용자가 페이지 점프 못 함.
            CANDIDATE_CAP = 500
            q = q.limit(CANDIDATE_CAP)

            all_posts = []
            for doc in q.stream():
                d = doc.to_dict() or {}
                d['id'] = doc.id
                if d.get('hidden'):
                    continue
                # [v5.5.1] 북마크 필터 — 본인 북마크한 글만
                if bookmarked_post_ids is not None and doc.id not in bookmarked_post_ids:
                    continue
                if search_q and not _community_match_post_keyword(d, search_q, search_in):
                    continue
                d['time_ago'] = _community_time_ago(d.get('created_at_ts', 0))
                d.pop('content', None)
                all_posts.append(d)

            # HOT 점수 재정렬 (sort=popular)
            if use_hot_rerank:
                import time as _t
                _now = int(_t.time())
                all_posts.sort(key=lambda p: -_community_compute_hot_score(p, _now))

            # 고정 글 우선 (검색/태그/시리즈/북마크 필터링 시엔 적용 안 함)
            if not search_q and not hashtag and not series_id_filter and not bookmarked_only:
                pinned = [p for p in all_posts if p.get('pinned')]
                regular = [p for p in all_posts if not p.get('pinned')]
                pinned.sort(key=lambda x: -(x.get('pinned_at_ts') or 0))
                all_posts = pinned + regular

            # 페이지 단위 슬라이스
            total = len(all_posts)
            total_pages = max(1, (total + limit - 1) // limit)
            page_clamped = min(max(1, page), total_pages)
            start_i = (page_clamped - 1) * limit
            end_i = start_i + limit
            posts = all_posts[start_i:end_i]
            return jsonify({
                'success': True, 'posts': posts,
                'page': page_clamped, 'per_page': limit,
                'total': total, 'total_pages': total_pages,
                'next_cursor': None,  # legacy 호환
            })

        except Exception as e:
            err_str = str(e)
            # 인덱스 미빌드 시 fallback: 정렬 없이 가져와 Python 정렬
            if 'index' in err_str.lower() or 'FAILED_PRECONDITION' in err_str:
                print(f"[COMMUNITY] index missing, fallback: {err_str[:200]}")
                try:
                    base = db_client.collection('community_posts').where('deleted', '==', False).limit(200)
                    raw = []
                    for doc in base.stream():
                        d = doc.to_dict() or {}
                        d['id'] = doc.id
                        if board and board in _COMMUNITY_BOARDS and d.get('board') != board:
                            continue
                        if platform and platform != 'all' and platform in _COMMUNITY_PLATFORMS and d.get('platform') != platform:
                            continue
                        if verified_only and not d.get('verified', False):
                            continue
                        if author_email and d.get('author_email', '').lower() != author_email:
                            continue
                        if hashtag and hashtag not in (d.get('hashtags') or []):
                            continue
                        if series_id_filter and d.get('series_id') != series_id_filter:
                            continue
                        # 기간 필터 (fallback 도 적용)
                        if period in {'day', 'week', 'month', '3month', 'year'}:
                            import time as _t
                            periods_sec = {'day': 86400, 'week': 7*86400, 'month': 30*86400, '3month': 90*86400, 'year': 365*86400}
                            if int(d.get('created_at_ts') or 0) < int(_t.time()) - periods_sec[period]:
                                continue
                        if custom_from_ts and int(d.get('created_at_ts') or 0) < custom_from_ts:
                            continue
                        if custom_to_ts and int(d.get('created_at_ts') or 0) >= custom_to_ts:
                            continue
                        if search_q and not _community_match_post_keyword(d, search_q, search_in):
                            continue
                        raw.append(d)
                    # [v5.5.1] 북마크 필터 적용 (fallback 도)
                    if bookmarked_post_ids is not None:
                        raw = [d for d in raw if d.get('id') in bookmarked_post_ids]
                    if sort == 'popular':
                        import time as _tm
                        _n = int(_tm.time())
                        raw.sort(key=lambda x: -_community_compute_hot_score(x, _n))
                    elif sort == 'comments':
                        raw.sort(key=lambda x: -(x.get('comments_count') or 0))
                    else:
                        raw.sort(key=lambda x: -(x.get('created_at_ts') or 0))
                    # [v5.5.1] page 기반 슬라이스
                    total_fb = len(raw)
                    total_pages_fb = max(1, (total_fb + limit - 1) // limit)
                    page_fb = min(max(1, page), total_pages_fb)
                    start_fb = (page_fb - 1) * limit
                    raw_page = raw[start_fb:start_fb+limit]
                    for d in raw_page:
                        d['time_ago'] = _community_time_ago(d.get('created_at_ts', 0))
                        d.pop('content', None)
                    return jsonify({
                        'success': True, 'posts': raw_page,
                        'page': page_fb, 'per_page': limit,
                        'total': total_fb, 'total_pages': total_pages_fb,
                        'next_cursor': None,
                    })
                except Exception as e2:
                    print(f"[COMMUNITY] fallback also failed: {e2}")
                    return jsonify({'success': False, 'error': '글 불러오기 실패'}), 500
            print(f"[COMMUNITY] list failed: {e}")
            return jsonify({'success': False, 'error': '글 불러오기 실패'}), 500

    # POST — 새 글 작성
    user_info = session.get('user_info')
    if not user_info or not user_info.get('email'):
        return jsonify({'success': False, 'error': '로그인이 필요합니다.'}), 401
    email = user_info['email'].lower().strip()

    # 닉네임 등록 확인
    udoc = _community_get_user_doc(email) or {}
    nickname = udoc.get('nickname')
    if not nickname:
        return jsonify({'success': False, 'error': '먼저 닉네임을 설정하세요.'}), 400

    # [community-v1] 차단 사용자 글 작성 차단
    is_banned, ban_reason, ban_until = _community_check_ban(email)
    if is_banned:
        from datetime import datetime as _dt, timezone as _tz, timedelta as _td
        until_str = ''
        if ban_until:
            until_str = ' (만료: ' + _dt.fromtimestamp(ban_until, _tz(_td(hours=9))).strftime('%Y-%m-%d %H:%M') + ')'
        return jsonify({'success': False, 'error': f'커뮤니티 활동이 제한된 계정입니다.{until_str}\n사유: {ban_reason}'}), 403

    # 도배 방지: 1시간 sliding window 내 3개 제한
    if not _check_rate_limit(f'community_post:{email}', limit=3, window=3600):
        return jsonify({'success': False, 'error': '도배 방지: 1시간에 3개까지만 작성 가능합니다.'}), 429

    body = request.get_json(silent=True) or {}
    board = (body.get('board') or '').strip().lower()
    platform = (body.get('platform') or '').strip().lower()
    title = (body.get('title') or '').strip()
    content = (body.get('content') or '').strip()

    if board not in _COMMUNITY_BOARDS:
        return jsonify({'success': False, 'error': '게시판을 선택하세요.'}), 400
    if platform not in _COMMUNITY_PLATFORMS:
        return jsonify({'success': False, 'error': '플랫폼을 선택하세요.'}), 400
    if len(title) < 2 or len(title) > 80:
        return jsonify({'success': False, 'error': '제목은 2~80자.'}), 400

    # [community-v1] Quill HTML 본문 sanitize → 길이 검사는 sanitize 후 텍스트 기준
    content = _community_sanitize_html(content)
    text_only_len = len(_community_extract_preview(content, max_len=99999))
    if text_only_len < 20:
        return jsonify({'success': False, 'error': '본문은 20자 이상 작성해주세요.'}), 400
    if len(content) > 50000:
        return jsonify({'success': False, 'error': '본문이 너무 깁니다 (HTML 50000자 초과).'}), 400

    import time as _t
    now_ts = int(_t.time())
    post_id = uuid.uuid4().hex

    # [community-v1] 해시태그 추출 (본문 + 별도 입력 둘 다)
    manual_tags = body.get('hashtags') if isinstance(body.get('hashtags'), list) else []
    hashtags = _community_extract_hashtags(content, manual_tags)

    # [community-v1] 시리즈 연결 (선택) — 본인 소유 시리즈만 허용
    series_id = (body.get('series_id') or '').strip() or None
    series_order = None
    if series_id:
        try:
            s_snap = db_client.collection('community_series').document(series_id).get()
            if not s_snap.exists or (s_snap.to_dict() or {}).get('author_email') != email:
                series_id = None
            else:
                series_order = int((s_snap.to_dict() or {}).get('post_count', 0) or 0) + 1
        except Exception:
            series_id = None

    record = {
        'board': board,
        'platform': platform,
        'title': title[:80],
        'content': content[:50000],
        'preview': _community_extract_preview(content),
        'hashtags': hashtags,
        'author_email': email,
        'author_nickname': nickname,
        'is_instructor': bool(udoc.get('is_instructor', False)),
        'likes_count': 0,
        'comments_count': 0,
        'views_count': 0,
        'verified': False,
        'grade': None,
        'grade_label': None,
        'series_id': series_id,
        'series_order': series_order,
        'created_at_ts': now_ts,
        'updated_at_ts': now_ts,
        'deleted': False,
    }
    try:
        db_client.collection('community_posts').document(post_id).set(record)
        # 시리즈 연결 시 series 의 post_count + updated_at 갱신
        if series_id:
            try:
                from firebase_admin import firestore as _fbfs
                db_client.collection('community_series').document(series_id).update({
                    'post_count': _fbfs.Increment(1),
                    'updated_at_ts': now_ts,
                })
            except Exception:
                pass
        return jsonify({'success': True, 'id': post_id})
    except Exception as e:
        print(f"[COMMUNITY] post create failed: {e}")
        return jsonify({'success': False, 'error': '글 저장 실패'}), 500


@app.route('/api/community/stats')
def api_community_stats():
    """광장 / 카테고리 페이지 위젯용 통계.
    Why: 비용 최소화 — limit 1000 stream + Python 집계 (board 필터 시 더 적게).
    board 파라미터:
      - 없음     → 전체 광장 (오늘/총/댓글/좋아요)
      - 'brag'   → 자랑방 전용 (오늘/총/이번주/검증/평균좋아요/활성멤버)
    """
    db_client = _community_db._ensure_initialized()
    if db_client is None:
        return jsonify({'success': False, 'error': 'DB unavailable'}), 503
    try:
        import time as _t
        now_ts = int(_t.time())
        from datetime import datetime, timezone, timedelta
        kst_now = datetime.now(timezone(timedelta(hours=9)))
        kst_midnight = kst_now.replace(hour=0, minute=0, second=0, microsecond=0)
        midnight_ts = int(kst_midnight.timestamp())
        week_cutoff_ts = now_ts - 7 * 86400

        board = (request.args.get('board') or '').strip().lower()
        # [community-v1] board 필터 — 카테고리 페이지(자랑방 등)에서 해당 게시판만 집계
        valid_board = board if board in _COMMUNITY_BOARDS else None

        today_posts = 0
        total_posts = 0
        total_comments = 0
        total_likes = 0
        verified_total = 0
        this_week_posts = 0
        unique_authors = set()

        try:
            base = db_client.collection('community_posts').limit(1000)
            for d in base.stream():
                obj = d.to_dict() or {}
                if obj.get('deleted', False):
                    continue
                if valid_board and obj.get('board') != valid_board:
                    continue
                total_posts += 1
                total_comments += int(obj.get('comments_count', 0) or 0)
                total_likes += int(obj.get('likes_count', 0) or 0)
                created = int(obj.get('created_at_ts', 0) or 0)
                if created >= midnight_ts:
                    today_posts += 1
                if created >= week_cutoff_ts:
                    this_week_posts += 1
                if obj.get('verified'):
                    verified_total += 1
                ae = obj.get('author_email')
                if ae:
                    unique_authors.add(ae)
        except Exception as _e_stat:
            print(f"[COMMUNITY] stats stream failed: {_e_stat}")

        avg_likes = (total_likes // total_posts) if total_posts > 0 else 0

        return jsonify({
            'success': True,
            'today_posts': today_posts,
            'total_posts': total_posts,
            'total_comments': total_comments,
            'total_likes': total_likes,
            'verified_total': verified_total,
            'this_week_posts': this_week_posts,
            'avg_likes': avg_likes,
            'active_members': len(unique_authors),
        })
    except Exception as e:
        print(f"[COMMUNITY] stats failed: {e}")
        return jsonify({'success': False, 'error': '통계 실패'}), 500


# ============================================================================
# [community-v1] 글 좋아요 / 북마크 / 신고 / 댓글 API
# ============================================================================

def _community_require_login():
    """로그인된 사용자 정보 반환 또는 401 응답 튜플."""
    user_info = session.get('user_info')
    if not user_info or not user_info.get('email'):
        return None, (jsonify({'success': False, 'error': '로그인이 필요합니다.'}), 401)
    return user_info, None


# ============================================================================
# [community-v1] 운영자 권한 + 차단 시스템
# ----------------------------------------------------------------------------
# 부트스트랩 admin: kgb8905@gmail.com (하드코딩 — 첫 admin 보장).
# 추가 admin 은 community_users.is_admin = true 로 부여 (admin 페이지에서).
# 차단(ban): community_users.banned + banned_until_ts + banned_reason
#   → 차단 사용자는 글/댓글/좋아요 모두 차단 (조회는 가능)
# ============================================================================
_COMMUNITY_BOOTSTRAP_ADMINS = {'kgb8905@gmail.com'}

def _community_is_admin(email: str) -> bool:
    if not email:
        return False
    if email.lower().strip() in {e.lower() for e in _COMMUNITY_BOOTSTRAP_ADMINS}:
        return True
    udoc = _community_get_user_doc(email) or {}
    return bool(udoc.get('is_admin', False))


def _community_require_admin():
    """관리자만 통과. 일반 사용자/비로그인 모두 차단."""
    user_info = session.get('user_info')
    if not user_info or not user_info.get('email'):
        return None, (jsonify({'success': False, 'error': '로그인이 필요합니다.'}), 401)
    if not _community_is_admin(user_info['email']):
        return None, (jsonify({'success': False, 'error': '관리자만 접근 가능합니다.'}), 403)
    return user_info, None


def _community_check_ban(email: str):
    """차단 여부 확인. 만료된 차단은 자동 해제 효과 (응답 시점).
    Returns: (is_banned: bool, reason: str, until_ts: int)
    """
    if not email:
        return False, '', 0
    udoc = _community_get_user_doc(email) or {}
    if not udoc.get('banned'):
        return False, '', 0
    import time as _t
    until = int(udoc.get('banned_until_ts', 0) or 0)
    if until and _t.time() > until:
        return False, '', 0  # 만료됨 — 다음 admin 작업 시 정리
    return True, udoc.get('banned_reason', '커뮤니티 정책 위반'), until


@app.route('/api/community/posts/<post_id>', methods=['PATCH', 'DELETE'])
def api_community_post_edit_delete(post_id):
    """글 수정 (PATCH) / 삭제 (DELETE). 본인 글만 가능."""
    user_info, err = _community_require_login()
    if err: return err
    db_client = _community_db._ensure_initialized()
    if db_client is None:
        return jsonify({'success': False, 'error': 'DB unavailable'}), 503

    email = user_info['email'].lower().strip()
    post_ref = db_client.collection('community_posts').document(post_id)

    try:
        snap = post_ref.get()
        if not snap.exists:
            return jsonify({'success': False, 'error': '존재하지 않는 글입니다.'}), 404
        data = snap.to_dict() or {}
        if data.get('deleted'):
            return jsonify({'success': False, 'error': '삭제된 글입니다.'}), 410
        if data.get('author_email') != email:
            return jsonify({'success': False, 'error': '본인 글만 수정/삭제할 수 있습니다.'}), 403

        if request.method == 'DELETE':
            # soft-delete — 데이터는 보존 (운영자 검토용), 사용자에겐 안 보임
            post_ref.update({'deleted': True, 'deleted_at_ts': int(__import__('time').time())})
            return jsonify({'success': True})

        # PATCH — 수정
        body = request.get_json(silent=True) or {}
        update = {}
        if 'title' in body:
            title = (body.get('title') or '').strip()
            if len(title) < 2 or len(title) > 80:
                return jsonify({'success': False, 'error': '제목은 2~80자.'}), 400
            update['title'] = title[:80]
        if 'content' in body:
            content = (body.get('content') or '').strip()
            content = _community_sanitize_html(content)
            text_only_len = len(_community_extract_preview(content, max_len=99999))
            if text_only_len < 20:
                return jsonify({'success': False, 'error': '본문은 20자 이상.'}), 400
            if len(content) > 50000:
                return jsonify({'success': False, 'error': '본문이 너무 깁니다.'}), 400
            update['content'] = content
            update['preview'] = _community_extract_preview(content)
            # 해시태그 재계산
            manual_tags = body.get('hashtags') if isinstance(body.get('hashtags'), list) else []
            update['hashtags'] = _community_extract_hashtags(content, manual_tags)
        if 'board' in body:
            board = (body.get('board') or '').strip().lower()
            if board not in _COMMUNITY_BOARDS:
                return jsonify({'success': False, 'error': '잘못된 게시판.'}), 400
            update['board'] = board
        if 'platform' in body:
            platform = (body.get('platform') or '').strip().lower()
            if platform not in _COMMUNITY_PLATFORMS:
                return jsonify({'success': False, 'error': '잘못된 플랫폼.'}), 400
            update['platform'] = platform

        if not update:
            return jsonify({'success': False, 'error': '수정할 내용이 없습니다.'}), 400

        update['updated_at_ts'] = int(__import__('time').time())
        post_ref.update(update)
        return jsonify({'success': True})
    except Exception as e:
        print(f"[COMMUNITY] post edit/delete failed: {e}")
        return jsonify({'success': False, 'error': '처리 실패'}), 500


@app.route('/api/community/posts/<post_id>/like', methods=['POST'])
def api_community_post_like(post_id):
    """글 좋아요 토글. body: {liked: true/false}"""
    user_info, err = _community_require_login()
    if err: return err
    db_client = _community_db._ensure_initialized()
    if db_client is None:
        return jsonify({'success': False, 'error': 'DB unavailable'}), 503

    body = request.get_json(silent=True) or {}
    desired = bool(body.get('liked', True))
    email = user_info['email'].lower().strip()
    u_safe = _community_email_safe(email)
    like_doc_id = f"{post_id}__{u_safe}"

    # 도배/스팸 가드: 분당 30회
    if not _check_rate_limit(f'community_like:{email}', limit=30, window=60):
        return jsonify({'success': False, 'error': '잠시 후 다시 시도해주세요.'}), 429

    try:
        from firebase_admin import firestore as _fbfs
        like_ref = db_client.collection('community_post_likes').document(like_doc_id)
        post_ref = db_client.collection('community_posts').document(post_id)
        already = like_ref.get().exists

        if desired and not already:
            import time as _t
            like_ref.set({'post_id': post_id, 'email': email, 'liked_at_ts': int(_t.time())})
            post_ref.update({'likes_count': _fbfs.Increment(1)})
        elif not desired and already:
            like_ref.delete()
            post_ref.update({'likes_count': _fbfs.Increment(-1)})

        # 새 likes_count 응답
        post_snap = post_ref.get()
        likes_count = int((post_snap.to_dict() or {}).get('likes_count', 0) or 0) if post_snap.exists else 0
        return jsonify({'success': True, 'liked': desired, 'likes_count': max(0, likes_count)})
    except Exception as e:
        print(f"[COMMUNITY] like failed: {e}")
        return jsonify({'success': False, 'error': '좋아요 처리 실패'}), 500


@app.route('/api/community/posts/<post_id>/bookmark', methods=['POST'])
def api_community_post_bookmark(post_id):
    """북마크 토글."""
    user_info, err = _community_require_login()
    if err: return err
    db_client = _community_db._ensure_initialized()
    if db_client is None:
        return jsonify({'success': False, 'error': 'DB unavailable'}), 503

    body = request.get_json(silent=True) or {}
    desired = bool(body.get('bookmarked', True))
    email = user_info['email'].lower().strip()
    u_safe = _community_email_safe(email)
    bm_doc_id = f"{u_safe}__{post_id}"

    try:
        bm_ref = db_client.collection('community_bookmarks').document(bm_doc_id)
        if desired:
            import time as _t
            bm_ref.set({'email': email, 'post_id': post_id, 'bookmarked_at_ts': int(_t.time())})
        else:
            bm_ref.delete()
        return jsonify({'success': True, 'bookmarked': desired})
    except Exception as e:
        print(f"[COMMUNITY] bookmark failed: {e}")
        return jsonify({'success': False, 'error': '북마크 처리 실패'}), 500


@app.route('/api/community/posts/<post_id>/report', methods=['POST'])
def api_community_post_report(post_id):
    """글 신고. 운영자가 admin 페이지에서 검토."""
    user_info, err = _community_require_login()
    if err: return err
    db_client = _community_db._ensure_initialized()
    if db_client is None:
        return jsonify({'success': False, 'error': 'DB unavailable'}), 503

    email = user_info['email'].lower().strip()
    body = request.get_json(silent=True) or {}
    reason = (body.get('reason') or '').strip()[:1000]
    if len(reason) < 10:
        return jsonify({'success': False, 'error': '신고 사유는 10자 이상 작성해주세요.'}), 400

    # 신고 도배 방지: 한 시간 5회
    if not _check_rate_limit(f'community_report:{email}', limit=5, window=3600):
        return jsonify({'success': False, 'error': '신고는 1시간에 5회까지만 가능합니다.'}), 429

    try:
        import time as _t
        report_id = uuid.uuid4().hex
        db_client.collection('community_reports').document(report_id).set({
            'target_type': 'post',
            'target_id': post_id,
            'reporter_email': email,
            'reason': reason,
            'created_at_ts': int(_t.time()),
            'status': 'pending',
        })
        return jsonify({'success': True})
    except Exception as e:
        print(f"[COMMUNITY] report failed: {e}")
        return jsonify({'success': False, 'error': '신고 접수 실패'}), 500


@app.route('/api/community/posts/<post_id>/comments', methods=['GET', 'POST'])
def api_community_comments(post_id):
    """댓글 목록 조회 / 작성. parent_id 가 있으면 답글."""
    db_client = _community_db._ensure_initialized()
    if db_client is None:
        return jsonify({'success': False, 'error': 'DB unavailable'}), 503

    if request.method == 'GET':
        sort = (request.args.get('sort') or 'recent').strip().lower()
        try:
            limit = max(1, min(100, int(request.args.get('limit', 20))))
        except (TypeError, ValueError):
            limit = 20
        # [v5.5.1] page 기반 페이지네이션 — 댓글도 더보기 → 숫자 페이징
        try:
            page = max(1, int(request.args.get('page', 1) or 1))
        except (TypeError, ValueError):
            page = 1

        # 본인 좋아요 상태 함께 반환
        viewer_email = (session.get('user_info') or {}).get('email', '').lower().strip()
        viewer_safe = _community_email_safe(viewer_email) if viewer_email else None

        try:
            from google.cloud.firestore_v1 import Query
            base = db_client.collection('community_comments') \
                .where('post_id', '==', post_id) \
                .where('deleted', '==', False)

            if sort == 'popular':
                q = base.order_by('likes_count', direction=Query.DESCENDING)
            else:
                q = base.order_by('created_at_ts', direction=Query.DESCENDING)

            # [v5.5.1] 후보군 500개까지 가져와 Python 에서 부모/자식 분리 + 페이지 슬라이스
            all_top = []
            replies_by_parent = {}
            for doc in q.limit(500).stream():
                d = doc.to_dict() or {}
                d['id'] = doc.id
                d['time_ago'] = _community_time_ago(d.get('created_at_ts', 0))
                if viewer_safe:
                    like_doc = db_client.collection('community_comment_likes').document(f"{doc.id}__{viewer_safe}").get()
                    d['liked_by_me'] = like_doc.exists
                else:
                    d['liked_by_me'] = False

                if d.get('parent_id'):
                    replies_by_parent.setdefault(d['parent_id'], []).append(d)
                else:
                    all_top.append(d)

            # 답글 시간순
            for c in all_top:
                rs = replies_by_parent.get(c['id'], [])
                rs.sort(key=lambda x: x.get('created_at_ts', 0))
                c['replies'] = rs

            # 페이지 슬라이스 — 최상위 댓글 기준
            total = len(all_top)
            total_pages = max(1, (total + limit - 1) // limit)
            page_clamped = min(max(1, page), total_pages)
            start_i = (page_clamped - 1) * limit
            top_comments = all_top[start_i:start_i+limit]
            return jsonify({
                'success': True, 'comments': top_comments,
                'page': page_clamped, 'per_page': limit,
                'total': total, 'total_pages': total_pages,
                'next_cursor': None,
            })

        except Exception as e:
            err_str = str(e)
            if 'index' in err_str.lower() or 'FAILED_PRECONDITION' in err_str:
                # fallback: 정렬 없이 100개 가져와 Python 처리
                try:
                    raw = []
                    for doc in db_client.collection('community_comments') \
                            .where('post_id', '==', post_id).limit(200).stream():
                        d = doc.to_dict() or {}
                        if d.get('deleted'): continue
                        d['id'] = doc.id
                        d['time_ago'] = _community_time_ago(d.get('created_at_ts', 0))
                        d['liked_by_me'] = False
                        raw.append(d)
                    raw.sort(key=lambda x: -(x.get('likes_count', 0) if sort == 'popular' else x.get('created_at_ts', 0)))
                    # [v5.5.1] page 기반 슬라이스 (최상위 기준)
                    top_all, by_parent = [], {}
                    for d in raw:
                        if d.get('parent_id'):
                            by_parent.setdefault(d['parent_id'], []).append(d)
                        else:
                            top_all.append(d)
                    for c in top_all:
                        rs = by_parent.get(c['id'], [])
                        rs.sort(key=lambda x: x.get('created_at_ts', 0))
                        c['replies'] = rs
                    total_fb = len(top_all)
                    total_pages_fb = max(1, (total_fb + limit - 1) // limit)
                    page_fb = min(max(1, page), total_pages_fb)
                    start_fb = (page_fb - 1) * limit
                    top_page = top_all[start_fb:start_fb+limit]
                    return jsonify({
                        'success': True, 'comments': top_page,
                        'page': page_fb, 'per_page': limit,
                        'total': total_fb, 'total_pages': total_pages_fb,
                        'next_cursor': None,
                    })
                except Exception as e2:
                    print(f"[COMMUNITY] comments fallback failed: {e2}")
            print(f"[COMMUNITY] comments list failed: {e}")
            return jsonify({'success': False, 'error': '댓글 불러오기 실패'}), 500

    # POST — 댓글/답글 작성
    user_info, err = _community_require_login()
    if err: return err
    email = user_info['email'].lower().strip()

    udoc = _community_get_user_doc(email) or {}
    nickname = udoc.get('nickname')
    if not nickname:
        return jsonify({'success': False, 'error': '먼저 닉네임을 설정하세요.'}), 400

    # [community-v1] 차단 사용자 댓글 차단
    is_banned, ban_reason, _ = _community_check_ban(email)
    if is_banned:
        return jsonify({'success': False, 'error': f'커뮤니티 활동이 제한된 계정입니다. 사유: {ban_reason}'}), 403

    # 도배 방지: 1시간 댓글 20개
    if not _check_rate_limit(f'community_comment:{email}', limit=20, window=3600):
        return jsonify({'success': False, 'error': '댓글 도배 방지: 1시간에 20개까지 작성 가능합니다.'}), 429

    body = request.get_json(silent=True) or {}
    content = (body.get('content') or '').strip()
    parent_id = body.get('parent_id')
    if len(content) < 2 or len(content) > 1000:
        return jsonify({'success': False, 'error': '댓글은 2~1000자.'}), 400

    # 글 존재 확인
    post_ref = db_client.collection('community_posts').document(post_id)
    post_snap = post_ref.get()
    if not post_snap.exists or (post_snap.to_dict() or {}).get('deleted'):
        return jsonify({'success': False, 'error': '존재하지 않는 글입니다.'}), 404

    # parent_id 가 있으면 같은 글의 댓글인지 확인 (1단계 답글만 허용)
    if parent_id:
        parent_snap = db_client.collection('community_comments').document(parent_id).get()
        if not parent_snap.exists:
            return jsonify({'success': False, 'error': '답글 대상 댓글을 찾을 수 없습니다.'}), 404
        parent_data = parent_snap.to_dict() or {}
        if parent_data.get('post_id') != post_id:
            return jsonify({'success': False, 'error': '잘못된 답글 대상입니다.'}), 400
        if parent_data.get('parent_id'):
            # 답글에 답글 금지 (평면 1단계)
            return jsonify({'success': False, 'error': '답글에는 답글을 달 수 없습니다.'}), 400

    try:
        import time as _t
        from firebase_admin import firestore as _fbfs
        now_ts = int(_t.time())
        comment_id = uuid.uuid4().hex
        record = {
            'post_id': post_id,
            'parent_id': parent_id or None,
            'author_email': email,
            'author_nickname': nickname,
            'is_instructor': bool(udoc.get('is_instructor', False)),
            'content': content[:1000],
            'likes_count': 0,
            'created_at_ts': now_ts,
            'deleted': False,
        }
        db_client.collection('community_comments').document(comment_id).set(record)
        # 글의 comments_count 증가
        post_ref.update({'comments_count': _fbfs.Increment(1)})
        return jsonify({'success': True, 'id': comment_id})
    except Exception as e:
        print(f"[COMMUNITY] comment create failed: {e}")
        return jsonify({'success': False, 'error': '댓글 작성 실패'}), 500


@app.route('/api/community/comments/<comment_id>', methods=['DELETE'])
def api_community_comment_delete(comment_id):
    """본인 댓글 soft-delete. content → '삭제된 댓글입니다' 로 노출."""
    user_info, err = _community_require_login()
    if err: return err
    db_client = _community_db._ensure_initialized()
    if db_client is None:
        return jsonify({'success': False, 'error': 'DB unavailable'}), 503

    email = user_info['email'].lower().strip()
    try:
        ref = db_client.collection('community_comments').document(comment_id)
        snap = ref.get()
        if not snap.exists:
            return jsonify({'success': False, 'error': '댓글을 찾을 수 없습니다.'}), 404
        data = snap.to_dict() or {}
        if data.get('author_email') != email:
            return jsonify({'success': False, 'error': '본인 댓글만 삭제할 수 있습니다.'}), 403
        ref.update({'deleted': True, 'content': '삭제된 댓글입니다'})
        # 글의 comments_count 감소
        try:
            from firebase_admin import firestore as _fbfs
            db_client.collection('community_posts').document(data.get('post_id', '')).update({
                'comments_count': _fbfs.Increment(-1)
            })
        except Exception:
            pass
        return jsonify({'success': True})
    except Exception as e:
        print(f"[COMMUNITY] comment delete failed: {e}")
        return jsonify({'success': False, 'error': '삭제 실패'}), 500


@app.route('/api/community/comments/<comment_id>/like', methods=['POST'])
def api_community_comment_like(comment_id):
    """댓글 좋아요 토글."""
    user_info, err = _community_require_login()
    if err: return err
    db_client = _community_db._ensure_initialized()
    if db_client is None:
        return jsonify({'success': False, 'error': 'DB unavailable'}), 503

    body = request.get_json(silent=True) or {}
    desired = bool(body.get('liked', True))
    email = user_info['email'].lower().strip()
    u_safe = _community_email_safe(email)
    like_doc_id = f"{comment_id}__{u_safe}"

    if not _check_rate_limit(f'community_clike:{email}', limit=60, window=60):
        return jsonify({'success': False, 'error': '잠시 후 다시 시도해주세요.'}), 429

    try:
        from firebase_admin import firestore as _fbfs
        like_ref = db_client.collection('community_comment_likes').document(like_doc_id)
        comment_ref = db_client.collection('community_comments').document(comment_id)
        already = like_ref.get().exists
        if desired and not already:
            import time as _t
            like_ref.set({'comment_id': comment_id, 'email': email, 'liked_at_ts': int(_t.time())})
            comment_ref.update({'likes_count': _fbfs.Increment(1)})
        elif not desired and already:
            like_ref.delete()
            comment_ref.update({'likes_count': _fbfs.Increment(-1)})
        return jsonify({'success': True, 'liked': desired})
    except Exception as e:
        print(f"[COMMUNITY] comment like failed: {e}")
        return jsonify({'success': False, 'error': '댓글 좋아요 실패'}), 500


@app.route('/api/community/comments/<comment_id>/report', methods=['POST'])
def api_community_comment_report(comment_id):
    """댓글 신고."""
    user_info, err = _community_require_login()
    if err: return err
    db_client = _community_db._ensure_initialized()
    if db_client is None:
        return jsonify({'success': False, 'error': 'DB unavailable'}), 503

    email = user_info['email'].lower().strip()
    body = request.get_json(silent=True) or {}
    reason = (body.get('reason') or '').strip()[:1000]
    if len(reason) < 10:
        return jsonify({'success': False, 'error': '신고 사유는 10자 이상 작성해주세요.'}), 400
    if not _check_rate_limit(f'community_report:{email}', limit=5, window=3600):
        return jsonify({'success': False, 'error': '신고는 1시간에 5회까지만 가능합니다.'}), 429
    try:
        import time as _t
        report_id = uuid.uuid4().hex
        db_client.collection('community_reports').document(report_id).set({
            'target_type': 'comment',
            'target_id': comment_id,
            'reporter_email': email,
            'reason': reason,
            'created_at_ts': int(_t.time()),
            'status': 'pending',
        })
        return jsonify({'success': True})
    except Exception as e:
        print(f"[COMMUNITY] comment report failed: {e}")
        return jsonify({'success': False, 'error': '신고 접수 실패'}), 500


@app.route('/api/community/users/<nickname>')
def api_community_user_profile(nickname):
    """공개 사용자 프로필 (강사 디렉토리 / 강사 프로필 페이지에서 사용).
    채널 URL 류는 절대 응답에 포함하지 않음 (보안 정책)."""
    db_client = _community_db._ensure_initialized()
    if db_client is None:
        return jsonify({'success': False, 'error': 'DB unavailable'}), 503

    nick_lower = (nickname or '').strip().lower()
    if not nick_lower:
        return jsonify({'success': False, 'error': 'invalid nickname'}), 400

    try:
        nick_doc = db_client.collection('community_nicknames').document(nick_lower).get()
        if not nick_doc.exists:
            return jsonify({'success': False, 'error': '사용자를 찾을 수 없습니다.'}), 404
        owner_email = (nick_doc.to_dict() or {}).get('email')
        if not owner_email:
            return jsonify({'success': False, 'error': '사용자를 찾을 수 없습니다.'}), 404

        udoc = db_client.collection('community_users').document(_community_email_safe(owner_email)).get()
        if not udoc.exists:
            return jsonify({'success': False, 'error': '사용자를 찾을 수 없습니다.'}), 404
        d = udoc.to_dict() or {}

        # 게시글 수 / 좋아요 받은 수 집계 (limit 200)
        post_count = 0
        likes_received = 0
        for p in db_client.collection('community_posts') \
                .where('author_email', '==', owner_email) \
                .where('deleted', '==', False) \
                .limit(200).stream():
            obj = p.to_dict() or {}
            post_count += 1
            likes_received += int(obj.get('likes_count', 0) or 0)

        public = {
            'nickname': d.get('nickname'),
            'is_instructor': bool(d.get('is_instructor', False)),
            'verified_revenue_tier': d.get('verified_revenue_tier'),
            'verified_subscribers_tier': d.get('verified_subscribers_tier'),
            'platforms': d.get('platforms', []),
            'bio': d.get('bio', ''),
            'verified_at_kst': d.get('verified_at_kst'),
            'created_at_ts': d.get('created_at_ts'),
            'post_count': post_count,
            'likes_received': likes_received,
            # 보안: email/channel/oauth 등 일체 미반환
        }
        return jsonify({'success': True, 'profile': public})
    except Exception as e:
        print(f"[COMMUNITY] user profile failed: {e}")
        return jsonify({'success': False, 'error': '프로필 조회 실패'}), 500


# ============================================================================
# [community-v1] 이미지 업로드 — 본문에 첨부할 이미지 파일 업로드
# Why: 게시판 본문에 수익 인증 스샷 / 채널 이미지 첨부 필요.
#      Firebase Storage 버킷(dducksang-b209b_cloudbuild) 재활용하여 인프라 추가 X.
# ============================================================================

# [v5.6.2] 동적 OG 미리보기 이미지 생성 — 글에 이미지 없을 때 제목/작성자/게시판으로 카드 자동 생성.
# Why: 정적 fallback (og_thumbnail.png) 은 모든 글이 같은 이미지로 보여서 무의미.
#      글마다 제목 들어간 1200×630 OG 카드를 만들면 SNS 미리보기가 풍성해지고 클릭 유도력 ↑.
# 비용: SNS 가 OG 이미지를 캐시하기 때문에 트리거 빈도 매우 낮음 (월 수십~수백 원 수준).
def _community_wrap_text_for_og(text, font, max_width):
    """주어진 폰트로 max_width 픽셀 내에 들어가도록 한국어 텍스트를 줄 단위로 끊는다.
    한 글자 단위로 끊어서 width 검사 (한국어는 띄어쓰기 단위 줄바꿈이 부자연스러움)."""
    if not text:
        return ['']
    lines = []
    current = ''
    for ch in text:
        test = current + ch
        try:
            bbox = font.getbbox(test)
            w = bbox[2] - bbox[0]
        except Exception:
            w = len(test) * 30  # fallback
        if w > max_width and current:
            lines.append(current)
            current = ch
        else:
            current = test
    if current:
        lines.append(current)
    return lines


@app.route('/api/community/og/<post_id>.png')
def api_community_og_image(post_id):
    """[v5.6.2] 글별 동적 OG 미리보기 이미지 (1200×630 PNG).
    SNS bot 이 og:image 로 fetch — Cache-Control: max-age=3600 으로 빈번한 재생성 방지."""
    db_client = _community_db._ensure_initialized()
    if db_client is None:
        return redirect('/static/og_thumbnail.png')
    try:
        snap = db_client.collection('community_posts').document(post_id).get()
        if not snap.exists:
            return redirect('/static/og_thumbnail.png')
        d = snap.to_dict() or {}
        if d.get('deleted') or d.get('hidden'):
            return redirect('/static/og_thumbnail.png')

        title = (d.get('title') or '튜브업 광장').strip()
        author = (d.get('author_nickname') or '익명').strip()
        board = (d.get('board') or '').strip()
        board_labels = {
            'brag': '🔥 수익/성과 인증',
            'slump': '🌧 슬럼프방',
            'review': '🎬 제작후기',
            'tip': '💡 꿀팁&질문',
        }
        board_label = board_labels.get(board, '')

        from PIL import Image, ImageDraw, ImageFont
        from io import BytesIO

        W, H = 1200, 630
        # 다크 그라디언트 배경 (TubeUp 톤)
        img = Image.new('RGB', (W, H), color=(15, 15, 22))
        draw = ImageDraw.Draw(img)
        for y in range(H):
            t = y / H
            r = int(15 + 35 * t)
            g = int(15 + 6 * t)
            b = int(22 + 12 * t)
            draw.line([(0, y), (W, y)], fill=(r, g, b))

        # 좌측 빨간 액센트 바
        draw.rectangle([0, 0, 10, H], fill=(255, 0, 0))
        # 우측 하단 빨간 글로우 (decorative)
        for radius in range(180, 0, -8):
            alpha_ratio = (180 - radius) / 180
            cx, cy = W - 80, H - 80
            color = (int(255 * alpha_ratio * 0.15), 0, 0)
            draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], outline=color)

        # 폰트 로드
        font_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'fonts')
        title_font_path = os.path.join(font_dir, 'NanumGothic-ExtraBold.ttf')
        try:
            font_brand = ImageFont.truetype(title_font_path, 36)
            font_board = ImageFont.truetype(title_font_path, 26)
            font_title = ImageFont.truetype(title_font_path, 64)
            font_author = ImageFont.truetype(title_font_path, 28)
        except Exception:
            font_brand = ImageFont.load_default()
            font_board = ImageFont.load_default()
            font_title = ImageFont.load_default()
            font_author = ImageFont.load_default()

        # 상단: 브랜드 + 게시판 라벨
        draw.text((60, 50), '튜브업 광장', fill=(255, 30, 30), font=font_brand)
        if board_label:
            # 게시판 칩 배경
            chip_text = board_label
            try:
                bbox = font_board.getbbox(chip_text)
                chip_w = bbox[2] - bbox[0] + 28
            except Exception:
                chip_w = len(chip_text) * 16 + 28
            chip_x, chip_y = 60, 110
            chip_h = 42
            draw.rounded_rectangle([chip_x, chip_y, chip_x + chip_w, chip_y + chip_h],
                                   radius=20, fill=(255, 255, 255, 24), outline=(255, 80, 80))
            draw.text((chip_x + 14, chip_y + 6), chip_text, fill=(255, 200, 200), font=font_board)

        # 중앙: 제목 (최대 3줄)
        title_lines = _community_wrap_text_for_og(title, font_title, max_width=1080)
        if len(title_lines) > 3:
            title_lines = title_lines[:3]
            # 마지막 줄에 ... 표시
            last = title_lines[-1]
            while last and font_title.getbbox(last + '…')[2] - font_title.getbbox(last + '…')[0] > 1080:
                last = last[:-1]
            title_lines[-1] = last + '…'
        y = 220
        for line in title_lines:
            draw.text((60, y), line, fill=(255, 255, 255), font=font_title)
            y += 80

        # 하단: 작성자 + TubeUp 로고 텍스트
        draw.text((60, H - 80), '@' + author, fill=(180, 180, 200), font=font_author)
        draw.text((W - 220, H - 80), 'tubeup.kr', fill=(140, 140, 160), font=font_author)

        buf = BytesIO()
        img.save(buf, format='PNG', optimize=True)
        buf.seek(0)

        from flask import Response
        return Response(buf.getvalue(), mimetype='image/png', headers={
            'Cache-Control': 'public, max-age=3600',
        })
    except Exception as e:
        print(f"[COMMUNITY OG] image generation failed for {post_id}: {e}")
        return redirect('/static/og_thumbnail.png')


@app.route('/api/community/upload', methods=['POST'])
def api_community_upload():
    """이미지 파일 업로드. 글 본문 마크다운 ![](url) 삽입용."""
    user_info, err = _community_require_login()
    if err: return err
    email = user_info['email'].lower().strip()

    if 'file' not in request.files:
        return jsonify({'success': False, 'error': '파일이 없습니다.'}), 400
    f = request.files['file']
    if not f or not f.filename:
        return jsonify({'success': False, 'error': '파일이 비어있습니다.'}), 400

    # 타입 검증 (Content-Type 1차)
    content_type = (f.content_type or '').lower()
    if not content_type.startswith('image/'):
        return jsonify({'success': False, 'error': '이미지 파일만 업로드 가능합니다.'}), 400

    # 크기 검증 — 5MB 한도
    f.seek(0, 2)
    size = f.tell()
    f.seek(0)
    if size > 5 * 1024 * 1024:
        return jsonify({'success': False, 'error': '파일 크기는 5MB 까지 가능합니다.'}), 400
    if size < 100:
        return jsonify({'success': False, 'error': '파일이 너무 작습니다.'}), 400

    # 도배/스팸 방지: 1시간 30장
    if not _check_rate_limit(f'community_upload:{email}', limit=30, window=3600):
        return jsonify({'success': False, 'error': '업로드 한도 초과 (1시간 30장).'}), 429

    # 확장자 화이트리스트
    ext = (f.filename.rsplit('.', 1)[-1] if '.' in f.filename else 'png').lower()[:5]
    if ext == 'jpeg':
        ext = 'jpg'
    if ext not in {'jpg', 'png', 'gif', 'webp'}:
        ext = 'png'

    try:
        bucket = _get_firebase_bucket()
        if bucket is None:
            return jsonify({'success': False, 'error': 'Storage 서비스 오류'}), 503
        path = f"community-uploads/{_community_email_safe(email)}/{uuid.uuid4().hex}.{ext}"
        blob = bucket.blob(path)
        blob.upload_from_file(f, content_type=content_type, rewind=True)
        try:
            blob.make_public()
        except Exception:
            # uniform-bucket-level access 활성화된 경우 make_public 실패 — public_url 은 여전히 사용 가능
            pass
        return jsonify({
            'success': True,
            'url': blob.public_url,
            'markdown': f'![]({blob.public_url})',
            'size': size,
        })
    except Exception as e:
        print(f"[COMMUNITY] upload failed: {e}")
        return jsonify({'success': False, 'error': '업로드 실패'}), 500


# ============================================================================
# [community-v1] 글 시리즈 (연재 묶기)
# 컬렉션: community_series/{series_id}
#   title, description, author_email, author_nickname, post_count,
#   created_at_ts, updated_at_ts, deleted
# 글-시리즈 연결: community_posts.series_id, series_order
# ============================================================================

@app.route('/api/community/series', methods=['GET', 'POST'])
def api_community_series_list_or_create():
    """GET: 시리즈 목록 (?author_email=x 또는 본인). POST: 새 시리즈 생성."""
    db_client = _community_db._ensure_initialized()
    if db_client is None:
        return jsonify({'success': False, 'error': 'DB unavailable'}), 503

    if request.method == 'GET':
        author_email = (request.args.get('author_email') or '').strip().lower()
        # 비로그인 + author_email 없으면 빈 응답
        if not author_email:
            ui = session.get('user_info')
            if not (ui and ui.get('email')):
                return jsonify({'success': True, 'series': []})
            author_email = ui['email'].lower().strip()
        try:
            from google.cloud.firestore_v1 import Query
            q = (db_client.collection('community_series')
                 .where('author_email', '==', author_email)
                 .where('deleted', '==', False)
                 .order_by('updated_at_ts', direction=Query.DESCENDING)
                 .limit(50))
            series = []
            for doc in q.stream():
                d = doc.to_dict() or {}
                d['id'] = doc.id
                series.append(d)
            return jsonify({'success': True, 'series': series})
        except Exception as e:
            err = str(e)
            if 'index' in err.lower() or 'FAILED_PRECONDITION' in err:
                # fallback — 정렬 없이
                try:
                    raw = []
                    for doc in db_client.collection('community_series').where('author_email', '==', author_email).limit(100).stream():
                        d = doc.to_dict() or {}
                        if d.get('deleted'): continue
                        d['id'] = doc.id
                        raw.append(d)
                    raw.sort(key=lambda x: -(x.get('updated_at_ts') or 0))
                    return jsonify({'success': True, 'series': raw[:50]})
                except Exception as e2:
                    print(f"[COMMUNITY] series list fallback failed: {e2}")
            print(f"[COMMUNITY] series list failed: {e}")
            return jsonify({'success': False, 'error': '시리즈 불러오기 실패'}), 500

    # POST — 새 시리즈
    user_info, err = _community_require_login()
    if err: return err
    email = user_info['email'].lower().strip()
    udoc = _community_get_user_doc(email) or {}
    nickname = udoc.get('nickname')
    if not nickname:
        return jsonify({'success': False, 'error': '먼저 닉네임을 설정하세요.'}), 400

    body = request.get_json(silent=True) or {}
    title = (body.get('title') or '').strip()
    description = (body.get('description') or '').strip()
    if len(title) < 2 or len(title) > 60:
        return jsonify({'success': False, 'error': '시리즈 제목은 2~60자.'}), 400
    if len(description) > 500:
        description = description[:500]

    if not _check_rate_limit(f'community_series_create:{email}', limit=10, window=3600):
        return jsonify({'success': False, 'error': '시리즈는 1시간에 10개까지 생성 가능합니다.'}), 429

    try:
        import time as _t
        now_ts = int(_t.time())
        series_id = uuid.uuid4().hex
        db_client.collection('community_series').document(series_id).set({
            'title': title,
            'description': description,
            'author_email': email,
            'author_nickname': nickname,
            'post_count': 0,
            'created_at_ts': now_ts,
            'updated_at_ts': now_ts,
            'deleted': False,
        })
        return jsonify({'success': True, 'id': series_id, 'title': title})
    except Exception as e:
        print(f"[COMMUNITY] series create failed: {e}")
        return jsonify({'success': False, 'error': '시리즈 생성 실패'}), 500


@app.route('/api/community/series/<series_id>', methods=['GET', 'PATCH', 'DELETE'])
def api_community_series_detail(series_id):
    """시리즈 상세 (GET) / 수정 (PATCH) / 삭제 (DELETE)."""
    db_client = _community_db._ensure_initialized()
    if db_client is None:
        return jsonify({'success': False, 'error': 'DB unavailable'}), 503
    ref = db_client.collection('community_series').document(series_id)

    if request.method == 'GET':
        try:
            snap = ref.get()
            if not snap.exists:
                return jsonify({'success': False, 'error': '시리즈를 찾을 수 없습니다.'}), 404
            d = snap.to_dict() or {}
            if d.get('deleted'):
                return jsonify({'success': False, 'error': '삭제된 시리즈입니다.'}), 410
            d['id'] = series_id
            return jsonify({'success': True, 'series': d})
        except Exception as e:
            print(f"[COMMUNITY] series get failed: {e}")
            return jsonify({'success': False, 'error': '시리즈 조회 실패'}), 500

    # PATCH/DELETE — 본인 소유만
    user_info, err = _community_require_login()
    if err: return err
    email = user_info['email'].lower().strip()
    try:
        snap = ref.get()
        if not snap.exists:
            return jsonify({'success': False, 'error': '시리즈를 찾을 수 없습니다.'}), 404
        data = snap.to_dict() or {}
        if data.get('author_email') != email:
            return jsonify({'success': False, 'error': '본인 시리즈만 관리할 수 있습니다.'}), 403

        if request.method == 'DELETE':
            # soft-delete — 글의 series_id 도 unset (post 자체는 보존)
            import time as _t
            ref.update({'deleted': True, 'deleted_at_ts': int(_t.time())})
            try:
                from firebase_admin import firestore as _fbfs
                for p in db_client.collection('community_posts').where('series_id', '==', series_id).limit(500).stream():
                    p.reference.update({'series_id': None, 'series_order': None})
            except Exception:
                pass
            return jsonify({'success': True})

        # PATCH
        body = request.get_json(silent=True) or {}
        update = {}
        if 'title' in body:
            t = (body.get('title') or '').strip()
            if len(t) < 2 or len(t) > 60:
                return jsonify({'success': False, 'error': '제목은 2~60자.'}), 400
            update['title'] = t
        if 'description' in body:
            update['description'] = (body.get('description') or '').strip()[:500]
        if not update:
            return jsonify({'success': False, 'error': '수정할 내용이 없습니다.'}), 400
        import time as _t
        update['updated_at_ts'] = int(_t.time())
        ref.update(update)
        return jsonify({'success': True})
    except Exception as e:
        print(f"[COMMUNITY] series patch/delete failed: {e}")
        return jsonify({'success': False, 'error': '처리 실패'}), 500


@app.route('/community/series/<series_id>')
def community_series_page(series_id):
    """시리즈 상세 페이지 — 시리즈 정보 + 소속 글 순서대로 표시."""
    user_info, viewer_nick, remaining_days, plan_info, saved_api_key = _community_get_nickname_for_session()
    db_client = _community_db._ensure_initialized()
    series = None
    if db_client is not None:
        try:
            snap = db_client.collection('community_series').document(series_id).get()
            if snap.exists:
                d = snap.to_dict() or {}
                if not d.get('deleted'):
                    d['id'] = series_id
                    series = d
        except Exception as e:
            print(f"[COMMUNITY] series page lookup failed: {e}")
    return render_template('community/series.html',
                           user_info=user_info, community_nickname=viewer_nick,
                           remaining_days=remaining_days, plan_info=plan_info, active_menu='community',
                           series=series, series_id=series_id)


# ============================================================================
# [community-v1] 관리자 API — 운영자 전용 (1단계: 강제 삭제 + 신고큐 + 차단 / 2단계: 강사 승인 + 고정 + 숨김 + 통계 / 3단계: 공지 게시)
# ============================================================================

@app.route('/admin/community')
def admin_community_page():
    """관리자 페이지. 비관리자는 광장으로 redirect."""
    user_info = session.get('user_info')
    if not user_info or not _community_is_admin(user_info.get('email', '')):
        return redirect('/community')
    user_info, nickname, remaining_days, plan_info, saved_api_key = _community_get_nickname_for_session()
    # [v5.4.5] active_menu='admin' — 사이드바에서 운영자 대시보드 항목이 강조되도록.
    # 이전엔 'community' 로 넘겨서 튜브업 광장이 활성으로 보이는 버그가 있었음.
    return render_template('community/admin.html',
                           user_info=user_info, community_nickname=nickname,
                           remaining_days=remaining_days, plan_info=plan_info,
                           active_menu='admin')


@app.route('/api/admin/community/posts/<post_id>/force_delete', methods=['POST'])
def api_admin_post_force_delete(post_id):
    """관리자 강제 삭제 — 작성자 무관."""
    user_info, err = _community_require_admin()
    if err: return err
    db_client = _community_db._ensure_initialized()
    if db_client is None: return jsonify({'success': False, 'error': 'DB unavailable'}), 503
    try:
        import time as _t
        db_client.collection('community_posts').document(post_id).update({
            'deleted': True,
            'deleted_at_ts': int(_t.time()),
            'deleted_by_admin': user_info['email'],
        })
        return jsonify({'success': True})
    except Exception as e:
        print(f"[ADMIN] post force delete failed: {e}")
        return jsonify({'success': False, 'error': '삭제 실패'}), 500


@app.route('/api/admin/community/posts/<post_id>/restore', methods=['POST'])
def api_admin_post_restore(post_id):
    """삭제된 글 복원."""
    user_info, err = _community_require_admin()
    if err: return err
    db_client = _community_db._ensure_initialized()
    if db_client is None: return jsonify({'success': False, 'error': 'DB unavailable'}), 503
    try:
        db_client.collection('community_posts').document(post_id).update({
            'deleted': False, 'hidden': False,
        })
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': '복원 실패'}), 500


@app.route('/api/admin/community/posts/<post_id>/hide', methods=['POST'])
def api_admin_post_hide(post_id):
    """글 숨김 처리 (검토 중 임시 비공개). body: {hidden: true/false}"""
    user_info, err = _community_require_admin()
    if err: return err
    db_client = _community_db._ensure_initialized()
    if db_client is None: return jsonify({'success': False, 'error': 'DB unavailable'}), 503
    body = request.get_json(silent=True) or {}
    hidden = bool(body.get('hidden', True))
    try:
        db_client.collection('community_posts').document(post_id).update({'hidden': hidden})
        return jsonify({'success': True, 'hidden': hidden})
    except Exception as e:
        return jsonify({'success': False, 'error': '처리 실패'}), 500


@app.route('/api/admin/community/posts/<post_id>/pin', methods=['POST'])
def api_admin_post_pin(post_id):
    """글 고정/해제. body: {pinned: true/false}"""
    user_info, err = _community_require_admin()
    if err: return err
    db_client = _community_db._ensure_initialized()
    if db_client is None: return jsonify({'success': False, 'error': 'DB unavailable'}), 503
    body = request.get_json(silent=True) or {}
    pinned = bool(body.get('pinned', True))
    try:
        import time as _t
        update = {'pinned': pinned}
        if pinned:
            update['pinned_at_ts'] = int(_t.time())
        db_client.collection('community_posts').document(post_id).update(update)
        return jsonify({'success': True, 'pinned': pinned})
    except Exception as e:
        return jsonify({'success': False, 'error': '고정 처리 실패'}), 500


@app.route('/api/admin/community/comments/<comment_id>/force_delete', methods=['POST'])
def api_admin_comment_force_delete(comment_id):
    """관리자 강제 댓글 삭제."""
    user_info, err = _community_require_admin()
    if err: return err
    db_client = _community_db._ensure_initialized()
    if db_client is None: return jsonify({'success': False, 'error': 'DB unavailable'}), 503
    try:
        import time as _t
        ref = db_client.collection('community_comments').document(comment_id)
        snap = ref.get()
        if not snap.exists:
            return jsonify({'success': False, 'error': '댓글 없음'}), 404
        data = snap.to_dict() or {}
        ref.update({
            'deleted': True,
            'content': '운영자에 의해 삭제된 댓글입니다',
            'deleted_at_ts': int(_t.time()),
            'deleted_by_admin': user_info['email'],
        })
        # 글의 comments_count 감소
        try:
            from firebase_admin import firestore as _fbfs
            db_client.collection('community_posts').document(data.get('post_id', '')).update({
                'comments_count': _fbfs.Increment(-1)
            })
        except Exception:
            pass
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': '삭제 실패'}), 500


@app.route('/api/admin/community/users/<email>/ban', methods=['POST'])
def api_admin_user_ban(email):
    """사용자 차단. body: {duration_days: int (0=영구), reason: str}"""
    user_info, err = _community_require_admin()
    if err: return err
    db_client = _community_db._ensure_initialized()
    if db_client is None: return jsonify({'success': False, 'error': 'DB unavailable'}), 503
    body = request.get_json(silent=True) or {}
    duration = int(body.get('duration_days', 0) or 0)
    reason = (body.get('reason') or '').strip()[:300] or '커뮤니티 정책 위반'
    target_email = (email or '').lower().strip()
    if not target_email:
        return jsonify({'success': False, 'error': '이메일 필수'}), 400
    if target_email == user_info['email'].lower():
        return jsonify({'success': False, 'error': '본인 계정은 차단할 수 없습니다.'}), 400
    try:
        import time as _t
        now_ts = int(_t.time())
        until_ts = (now_ts + duration * 86400) if duration > 0 else 0  # 0 = 영구
        ref = db_client.collection('community_users').document(_community_email_safe(target_email))
        ref.set({
            'email': target_email,
            'banned': True,
            'banned_at_ts': now_ts,
            'banned_until_ts': until_ts,
            'banned_reason': reason,
            'banned_by_admin': user_info['email'],
        }, merge=True)
        return jsonify({'success': True, 'banned_until_ts': until_ts})
    except Exception as e:
        print(f"[ADMIN] ban failed: {e}")
        return jsonify({'success': False, 'error': '차단 실패'}), 500


@app.route('/api/admin/community/users/<email>/unban', methods=['POST'])
def api_admin_user_unban(email):
    """사용자 차단 해제."""
    user_info, err = _community_require_admin()
    if err: return err
    db_client = _community_db._ensure_initialized()
    if db_client is None: return jsonify({'success': False, 'error': 'DB unavailable'}), 503
    target_email = (email or '').lower().strip()
    try:
        ref = db_client.collection('community_users').document(_community_email_safe(target_email))
        ref.set({'banned': False, 'banned_until_ts': 0, 'banned_reason': ''}, merge=True)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': '해제 실패'}), 500


@app.route('/api/admin/community/users/<email>/grant_instructor', methods=['POST'])
def api_admin_user_grant_instructor(email):
    """강사 승인 — is_instructor=true 설정. body: {grade_label?, verified_revenue_tier?, ...}"""
    user_info, err = _community_require_admin()
    if err: return err
    db_client = _community_db._ensure_initialized()
    if db_client is None: return jsonify({'success': False, 'error': 'DB unavailable'}), 503
    target_email = (email or '').lower().strip()
    body = request.get_json(silent=True) or {}
    try:
        import time as _t
        update = {
            'email': target_email,
            'is_instructor': True,
            'instructor_granted_at_ts': int(_t.time()),
            'instructor_granted_by': user_info['email'],
        }
        # 검증 라벨 옵션 (강사 프로필 표시용)
        for k in ('verified_revenue_tier', 'verified_subscribers_tier', 'platforms', 'grade_tier'):
            if k in body and body[k] is not None:
                update[k] = body[k]
        if 'verified_at_kst' not in update:
            from datetime import datetime as _dt, timezone as _tz, timedelta as _td
            update['verified_at_kst'] = _dt.now(_tz(_td(hours=9))).strftime('%Y-%m')
        db_client.collection('community_users').document(_community_email_safe(target_email)).set(update, merge=True)
        return jsonify({'success': True})
    except Exception as e:
        print(f"[ADMIN] grant instructor failed: {e}")
        return jsonify({'success': False, 'error': '강사 승인 실패'}), 500


@app.route('/api/admin/community/users/<email>/revoke_instructor', methods=['POST'])
def api_admin_user_revoke_instructor(email):
    """강사 자격 취소."""
    user_info, err = _community_require_admin()
    if err: return err
    db_client = _community_db._ensure_initialized()
    if db_client is None: return jsonify({'success': False, 'error': 'DB unavailable'}), 503
    target_email = (email or '').lower().strip()
    try:
        db_client.collection('community_users').document(_community_email_safe(target_email)).set({
            'is_instructor': False,
        }, merge=True)
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': '취소 실패'}), 500


@app.route('/api/admin/community/announce', methods=['POST'])
def api_admin_announce():
    """운영자 공지 게시 — is_announcement=true + pinned=true 자동 부여."""
    user_info, err = _community_require_admin()
    if err: return err
    db_client = _community_db._ensure_initialized()
    if db_client is None: return jsonify({'success': False, 'error': 'DB unavailable'}), 503
    email = user_info['email'].lower().strip()
    udoc = _community_get_user_doc(email) or {}
    nickname = udoc.get('nickname') or '운영자'

    body = request.get_json(silent=True) or {}
    title = (body.get('title') or '').strip()
    content = _community_sanitize_html((body.get('content') or '').strip())
    board = (body.get('board') or 'tip').strip().lower()
    if board not in _COMMUNITY_BOARDS:
        board = 'tip'
    if len(title) < 2 or len(title) > 80:
        return jsonify({'success': False, 'error': '제목은 2~80자.'}), 400
    if len(content) < 20:
        return jsonify({'success': False, 'error': '본문은 20자 이상.'}), 400

    try:
        import time as _t
        now_ts = int(_t.time())
        post_id = uuid.uuid4().hex
        record = {
            'board': board,
            'platform': 'all',
            'title': title[:80],
            'content': content[:50000],
            'preview': _community_extract_preview(content),
            'hashtags': _community_extract_hashtags(content),
            'author_email': email,
            'author_nickname': nickname,
            'is_instructor': True,
            'is_announcement': True,    # 공지 표시
            'pinned': True,
            'pinned_at_ts': now_ts,
            'verified': True,
            'likes_count': 0, 'comments_count': 0, 'views_count': 0,
            'created_at_ts': now_ts,
            'updated_at_ts': now_ts,
            'deleted': False,
        }
        db_client.collection('community_posts').document(post_id).set(record)
        return jsonify({'success': True, 'id': post_id})
    except Exception as e:
        print(f"[ADMIN] announce failed: {e}")
        return jsonify({'success': False, 'error': '공지 게시 실패'}), 500


@app.route('/api/admin/community/reports')
def api_admin_reports_list():
    """신고 큐 — pending/resolved 상태별로 조회."""
    user_info, err = _community_require_admin()
    if err: return err
    db_client = _community_db._ensure_initialized()
    if db_client is None: return jsonify({'success': False, 'error': 'DB unavailable'}), 503

    status = (request.args.get('status') or 'pending').strip().lower()
    try:
        from google.cloud.firestore_v1 import Query
        q = (db_client.collection('community_reports')
             .where('status', '==', status)
             .order_by('created_at_ts', direction=Query.DESCENDING)
             .limit(100))
        reports = []
        for doc in q.stream():
            d = doc.to_dict() or {}
            d['id'] = doc.id
            d['time_ago'] = _community_time_ago(d.get('created_at_ts', 0))
            # 대상 글/댓글 미리보기 추가
            try:
                if d.get('target_type') == 'post':
                    snap = db_client.collection('community_posts').document(d.get('target_id', '')).get()
                    if snap.exists:
                        td = snap.to_dict() or {}
                        d['target_preview'] = (td.get('title') or '')[:60]
                        d['target_author'] = td.get('author_nickname')
                        d['target_deleted'] = td.get('deleted', False)
                elif d.get('target_type') == 'comment':
                    snap = db_client.collection('community_comments').document(d.get('target_id', '')).get()
                    if snap.exists:
                        td = snap.to_dict() or {}
                        d['target_preview'] = (td.get('content') or '')[:60]
                        d['target_author'] = td.get('author_nickname')
                        d['target_post_id'] = td.get('post_id')
                        d['target_deleted'] = td.get('deleted', False)
            except Exception:
                pass
            reports.append(d)
        return jsonify({'success': True, 'reports': reports})
    except Exception as e:
        err_str = str(e)
        if 'index' in err_str.lower() or 'FAILED_PRECONDITION' in err_str:
            try:
                raw = []
                for doc in db_client.collection('community_reports').limit(200).stream():
                    d = doc.to_dict() or {}
                    if d.get('status', 'pending') != status:
                        continue
                    d['id'] = doc.id
                    d['time_ago'] = _community_time_ago(d.get('created_at_ts', 0))
                    raw.append(d)
                raw.sort(key=lambda x: -(x.get('created_at_ts') or 0))
                return jsonify({'success': True, 'reports': raw[:100]})
            except Exception:
                pass
        return jsonify({'success': False, 'error': '신고 조회 실패'}), 500


@app.route('/api/admin/community/reports/<report_id>/resolve', methods=['POST'])
def api_admin_report_resolve(report_id):
    """신고 처리 완료 표시. body: {action: 'dismissed'|'deleted'|'banned'}"""
    user_info, err = _community_require_admin()
    if err: return err
    db_client = _community_db._ensure_initialized()
    if db_client is None: return jsonify({'success': False, 'error': 'DB unavailable'}), 503
    body = request.get_json(silent=True) or {}
    action = (body.get('action') or 'dismissed').strip().lower()
    try:
        import time as _t
        db_client.collection('community_reports').document(report_id).update({
            'status': 'resolved',
            'resolved_at_ts': int(_t.time()),
            'resolved_by_admin': user_info['email'],
            'resolved_action': action,
        })
        return jsonify({'success': True})
    except Exception as e:
        return jsonify({'success': False, 'error': '처리 실패'}), 500


@app.route('/api/admin/community/stats')
def api_admin_stats():
    """사이트 전체 통계 — 글/댓글/사용자/신고 추이."""
    user_info, err = _community_require_admin()
    if err: return err
    db_client = _community_db._ensure_initialized()
    if db_client is None: return jsonify({'success': False, 'error': 'DB unavailable'}), 503
    try:
        import time as _t
        now_ts = int(_t.time())
        day_ago = now_ts - 86400
        week_ago = now_ts - 7 * 86400

        # 글 통계
        total_posts = 0; today_posts = 0; week_posts = 0; deleted_posts = 0; verified_posts = 0
        for doc in db_client.collection('community_posts').limit(2000).stream():
            d = doc.to_dict() or {}
            total_posts += 1
            if d.get('deleted'): deleted_posts += 1
            if d.get('verified'): verified_posts += 1
            ts = int(d.get('created_at_ts', 0) or 0)
            if ts >= day_ago: today_posts += 1
            if ts >= week_ago: week_posts += 1

        # 사용자 통계
        total_users = 0; instructors = 0; banned = 0
        for doc in db_client.collection('community_users').limit(2000).stream():
            d = doc.to_dict() or {}
            total_users += 1
            if d.get('is_instructor'): instructors += 1
            if d.get('banned'): banned += 1

        # 신고
        pending_reports = 0; total_reports = 0
        for doc in db_client.collection('community_reports').limit(1000).stream():
            d = doc.to_dict() or {}
            total_reports += 1
            if d.get('status', 'pending') == 'pending': pending_reports += 1

        return jsonify({
            'success': True,
            'posts': {'total': total_posts, 'today': today_posts, 'week': week_posts, 'deleted': deleted_posts, 'verified': verified_posts},
            'users': {'total': total_users, 'instructors': instructors, 'banned': banned},
            'reports': {'pending': pending_reports, 'total': total_reports},
        })
    except Exception as e:
        print(f"[ADMIN] stats failed: {e}")
        return jsonify({'success': False, 'error': '통계 조회 실패'}), 500


@app.route('/api/admin/community/users/recent')
def api_admin_users_recent():
    """최근 가입/활동 사용자 목록 (관리용)."""
    user_info, err = _community_require_admin()
    if err: return err
    db_client = _community_db._ensure_initialized()
    if db_client is None: return jsonify({'success': False, 'error': 'DB unavailable'}), 503
    try:
        users = []
        for doc in db_client.collection('community_users').limit(200).stream():
            d = doc.to_dict() or {}
            d['safe_id'] = doc.id
            users.append(d)
        users.sort(key=lambda x: -(x.get('created_at_ts') or 0))
        return jsonify({'success': True, 'users': users[:100]})
    except Exception as e:
        return jsonify({'success': False, 'error': '사용자 조회 실패'}), 500


# ============================================================================
# [community-v1] 끝
# ============================================================================


if __name__ == '__main__':

    port = int(os.environ.get("PORT", 5000))
    
    # 1. Check if port is already in use (common in Windows when terminal is killed)
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("0.0.0.0", port))
        s.close()
    except socket.error as e:
        print(f"\n[CRITICAL ERROR] Port {port} is ALREADY IN USE.")
        print("Please run the following command in PowerShell to kill the existing process:")
        print(f"Stop-Process -Id (Get-NetTCPConnection -LocalPort {port}).OwningProcess -Force")
        print("\nOr simply close all Python terminal windows and try again.\n")
        sys.exit(1)

    try:
        print(f"Starting Flask Server on port {port}...")
        print(f"Check: PORTONE_API_SECRET is {'Set' if PORTONE_API_SECRET else 'NOT SET'}")
        
        # Start the stop-file monitor thread
        stop_thread = threading.Thread(target=check_stop_file, daemon=True)
        stop_thread.start()
        
        # Start the auto-renewal billing scheduler
        billing_thread = threading.Thread(target=_auto_renewal_worker, daemon=True)
        billing_thread.start()
        print("[INFO] Auto-renewal billing scheduler started (runs every 6 hours)")
        
        # Use 0.0.0.0 for external access
        # changed from app.run() to socketio.run()
        socketio.run(app, host='0.0.0.0', port=port, debug=False, allow_unsafe_werkzeug=True) 
    except Exception as e:
        print(f"CRITICAL ERROR: {e}")
        import traceback
        traceback.print_exc()

