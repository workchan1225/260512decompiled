import sys
import os
import gc

# frozen exe(console=False)에서 sys.stdout/stderr가 None → print() 호출 시 NoneType.write 에러
# → devnull로 리디렉션해서 안전하게 처리
if sys.stdout is None:
    sys.stdout = open(os.devnull, 'w', encoding='utf-8')
else:
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

if sys.stderr is None:
    sys.stderr = open(os.devnull, 'w', encoding='utf-8')
else:
    try:
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass


import os
import json

# frozen exe에서 __file__은 _MEIPASS 임시 경로 → 파일을 거기에 쓰면 Flask가 못 찾음
# 대신 exe가 있는 폴더(APP_DIR)를 기준으로 설정.
# [data-dir-isolation] 단, exe 가 다른 폴더로 옮겨지더라도 데이터(logs/static/outputs/완성물)
# 는 launcher.py 가 정한 영속 폴더(DATA_DIR)에 모이게 함. launcher 가 환경변수
# TUBEUP_DATA_DIR 로 전달. 없으면 exe 옆(APP_DIR) 폴백.
if getattr(sys, 'frozen', False):
    _APP_BASE_DIR = os.path.dirname(sys.executable)  # exe 옆 (이동 가능)
    _env_dd = os.environ.get('TUBEUP_DATA_DIR', '').strip()
    if _env_dd and os.path.isdir(_env_dd):
        _APP_BASE_DIR = _env_dd
else:
    _APP_BASE_DIR = os.path.dirname(os.path.abspath(__file__))


_MOTION_TYPES = ['zoom_in', 'zoom_out', 'pan_right', 'pan_left', 'ken_burns', 'pan_down']

def _build_image_motion_vf(w: int, h: int, motion: str, duration: float) -> str:
    """이미지 무빙 효과 ffmpeg filter_complex 문자열 반환.
    motion: 'zoom_in'|'zoom_out'|'pan_right'|'pan_left'|'ken_burns'|'pan_down'
    반환값: filter_complex 문자열 (입력 스트림 [0:v] → 출력 [v])
    """
    import random
    half_w, half_h = max(w // 2, 1), max(h // 2, 1)
    total_frames = max(int(25 * duration), 1)
    motion_map = {
        'zoom_in':    ("min(zoom+0.001\\,1.3)",  "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"),
        'zoom_out':   ("if(lte(zoom\\,1.0)\\,1.3\\,max(1.001\\,zoom-0.001))", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"),
        'pan_right':  ("1.3", f"(iw-iw/zoom)*(1-on/{total_frames})", "ih/2-(ih/zoom/2)"),
        'pan_left':   ("1.3", f"(iw-iw/zoom)*on/{total_frames}", "ih/2-(ih/zoom/2)"),
        'ken_burns':  ("min(zoom+0.001\\,1.4)", f"iw/4*(1-on/{total_frames})", f"ih/4*(1-on/{total_frames})"),
        'pan_down':   ("1.3", "iw/2-(iw/zoom/2)", f"(ih-ih/zoom)*(1-on/{total_frames})"),
    }
    if motion not in motion_map:
        motion = random.choice(_MOTION_TYPES)
    zoom_expr, x_expr, y_expr = motion_map[motion]
    return (f"[0:v]zoompan=z='{zoom_expr}':x='{x_expr}':y='{y_expr}'"
            f":d={total_frames}:s={half_w}x{half_h}:fps=25,scale={w}:{h}[v]")


def _save_to_completed_folder(src_path: str, label: str = '') -> str:
    """완성된 영상/섬네일을 dist/완성물/ 전용 폴더에 복사합니다.
    원본 파일은 유지됩니다. 저장 경로 를 반환합니다.
    """
    try:
        import shutil
        from datetime import datetime
        if not src_path or not os.path.exists(src_path):
            return ''
        done_dir = os.path.join(_APP_BASE_DIR, '완성물')
        os.makedirs(done_dir, exist_ok=True)
        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        prefix = f"{ts}_{label}_" if label else f"{ts}_"
        dst_name = prefix + os.path.basename(src_path)
        dst_path = os.path.join(done_dir, dst_name)
        shutil.copy2(src_path, dst_path)
        print(f"[Completed] 저장 완료: {dst_path}")
        return dst_path
    except Exception as e:
        print(f"[Completed] 저장 실패: {e}")
        return ''


def _vm_log(msg: str, level: str = 'INFO'):
    """video_maker 전용 로그 → logs/video_maker.log에 기록.
    EXE 환경(stdout=devnull)에서도 파일에 항상 기록됨.
    level: INFO / WARN / ERROR / STEP
    """
    try:
        from datetime import datetime
        log_dir = os.path.join(_APP_BASE_DIR, 'logs')
        os.makedirs(log_dir, exist_ok=True)
        # 날짜별 로그 파일 (video_maker_2026-03-19.log)
        date_str = datetime.now().strftime('%Y-%m-%d')
        log_file = os.path.join(log_dir, f'video_maker_{date_str}.log')
        ts = datetime.now().strftime('%H:%M:%S')
        line = f"[{ts}][{level}] {msg}\n"
        with open(log_file, 'a', encoding='utf-8', errors='replace') as f:
            f.write(line)
        # 에러는 video_error.log에도 동시 기록
        if level == 'ERROR':
            err_file = os.path.join(log_dir, 'video_error.log')
            with open(err_file, 'a', encoding='utf-8', errors='replace') as f:
                f.write(f"[{datetime.now().isoformat()}] {msg}\n")
    except Exception:
        pass


# [crash-report] tubeup.kr/api/crash_report 로 비동기 전송 — 영상 생성 실패 추적용.
#   호출 자체로 추가 에러 안 남게 모든 예외 swallowed. launcher.py / app_local.py 의
#   동일 헬퍼와 같은 endpoint, 같은 페이로드 스키마 사용.
def _send_crash_report_video_maker(report_type: str, error_class: str = '', error_msg: str = '',
                                    tb_str: str = '', task_id: str = '', extra: dict = None) -> None:
    try:
        import requests as _rq, threading as _th_cr, sys as _sys_cr, platform as _plat_cr
        # APP_VERSION 은 video_maker 가 직접 알 수 없음 (launcher 가 app_local 에 주입함)
        # → app_local 에서 import 시도, 실패하면 빈 문자열
        _ver = ''
        try:
            import app_local as _al_cr
            _ver = getattr(_al_cr, 'APP_VERSION', '') or ''
        except Exception:
            pass
        _email = ''
        try:
            import app_local as _al_cr2
            _email = getattr(_al_cr2, 'USER_EMAIL', '') or ''
        except Exception:
            pass
        payload = {
            'type':        str(report_type)[:100],
            'error_class': str(error_class)[:100],
            'error_msg':   str(error_msg)[:500],
            'traceback':   str(tb_str)[-3000:],
            'app_version': str(_ver)[:32],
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



# ═══════════════════════════════════════════════════════════════════════════
# [v7.2.9] Whisk/Imagen3 콘텐츠 필터 우회 — 공용 금지어 치환 테이블
# ───────────────────────────────────────────────────────────────────────────
# video_maker._generate_images_whisk 와 app_local(regen 엔드포인트) 에서
# 공통으로 사용. 각 씬 프롬프트는 실제 Whisk 호출 전에 proactively 치환되어
# 더미 이미지 발생률을 낮춘다.
#
# 설계 원칙:
#   1) 실존 인물/정치 용어는 "시각적으로 구체적인 대체 설명"으로 바꿔
#      프롬프트가 단조로워지지 않도록 한다.
#   2) 폭력/무기/피 등은 중립적인 시각 표현으로 교체한다.
#   3) 패턴은 대소문자 구분 없이 매칭 (re.IGNORECASE).
#   4) 한글도 매칭 — Whisk 는 한글 인명도 실존 인물로 감지하는 경우가 있음.
# ═══════════════════════════════════════════════════════════════════════════
import re as _re_whisk

WHISK_FORBIDDEN_SUBS = [
    # ── 미국/영국/EU 정치인 ─────────────────────────────────
    (r'\bDonald\s*Trump\b|\bTrump\b', 'a tall elderly businessman with distinctive blond hair, wearing a dark navy suit with a bright red necktie'),
    (r'\bJoe\s*Biden\b|\bBiden\b', 'an elderly gray-haired politician in a dark business suit with an American flag lapel pin'),
    (r'\bBarack\s*Obama\b|\bObama\b', 'a tall slim middle-aged man with short graying hair in a charcoal suit'),
    (r'\bKamala\s*Harris\b|\bHarris\b', 'a middle-aged woman with shoulder-length dark hair in a tailored pantsuit'),
    (r'\bHillary\s*Clinton\b|\bClinton\b', 'an elderly blonde woman in a colorful pantsuit'),
    (r'\bBoris\s*Johnson\b', 'a disheveled blond British-style politician'),
    (r'\bEmmanuel\s*Macron\b|\bMacron\b', 'a sharp-featured middle-aged European politician in a slim fit suit'),
    (r'\bAngela\s*Merkel\b|\bMerkel\b', 'an elderly European stateswoman with short blond hair in a blazer'),
    (r'\bOlaf\s*Scholz\b', 'a bald middle-aged European politician in a dark suit'),

    # ── 러시아/우크라이나/중국/북한 ──────────────────────────
    (r'\bVladimir\s*Putin\b|\bPutin\b', 'a stern bald Eastern European statesman in a tailored dark suit'),
    (r'\bVolodymyr\s*Zelensky\b|\bZelensky\b|\bZelenskyy\b', 'a bearded middle-aged Eastern European leader in a plain olive green t-shirt'),
    (r'\bXi\s*Jinping\b|\bXi(?=\b)', 'an elderly East Asian statesman in a dark Mao-collared suit'),
    (r'\bKim\s*Jong[-\s]*Un\b|\bKim\s*Jongun\b', 'a heavy-set East Asian official in a dark Mao-collared jacket'),
    (r'\bKim\s*Jong[-\s]*Il\b', 'a short East Asian official in a khaki jumpsuit'),
    (r'\bMao\s*Zedong\b|\bMao\b', 'an elderly East Asian revolutionary leader in a gray Mao-collared suit'),

    # ── 한국 정치인 (영어) ─────────────────────────────────
    (r'\bYoon\s*Suk[-\s]*yeol\b|\bYoon\s*Suk\b', 'a middle-aged East Asian male politician with swept-back hair in a dark suit'),
    (r'\bMoon\s*Jae[-\s]*in\b', 'a silver-haired East Asian male politician in a navy suit'),
    (r'\bPark\s*Geun[-\s]*hye\b', 'a middle-aged East Asian female politician with a short bob hairstyle in a pastel jacket'),
    (r'\bLee\s*Jae[-\s]*myung\b|\bLee\s*Jae[-\s]*Myung\b', 'a bespectacled middle-aged East Asian politician in a dark suit'),
    (r'\bHan\s*Dong[-\s]*hoon\b', 'a middle-aged East Asian male politician in a charcoal suit'),

    # ── 기타 글로벌 정치/역사적 인물 ───────────────────────
    (r'\bNarendra\s*Modi\b|\bModi\b', 'an elderly South Asian statesman with a white beard in traditional attire'),
    (r'\bShinzo\s*Abe\b|\bAbe(?=\b)', 'a middle-aged East Asian male politician in a dark suit'),
    (r'\bFumio\s*Kishida\b|\bKishida\b', 'a bespectacled East Asian male politician in a dark suit'),
    (r'\bMohammed\s*bin\s*Salman\b|\bMBS\b', 'a bearded Middle Eastern royal in traditional white robes and headdress'),
    (r'\bBenjamin\s*Netanyahu\b|\bNetanyahu\b', 'an elderly Middle Eastern statesman with white hair in a dark suit'),
    (r'\bAdolf\s*Hitler\b|\bHitler\b', 'a mid 20th-century European dictator figure in a dark military uniform'),
    (r'\bStalin\b|\bJoseph\s*Stalin\b', 'a mid 20th-century Eastern European leader with a thick mustache in a military tunic'),

    # ── 셀럽/기업가 ───────────────────────────────────────
    (r'\bElon\s*Musk\b|\bMusk\b', 'a middle-aged tech entrepreneur in a dark t-shirt and blazer'),
    (r'\bMark\s*Zuckerberg\b|\bZuckerberg\b', 'a pale middle-aged tech CEO with curly brown hair in a plain gray t-shirt'),
    (r'\bJeff\s*Bezos\b|\bBezos\b', 'a muscular bald middle-aged businessman in a sharp blazer'),
    (r'\bBill\s*Gates\b', 'a bespectacled middle-aged tech philanthropist in a pastel sweater'),
    (r'\bSteve\s*Jobs\b', 'a slim middle-aged tech visionary with round glasses in a black turtleneck and jeans'),
    (r'\bTaylor\s*Swift\b', 'a tall young blonde pop singer on stage in a sequined outfit'),
    (r'\bBTS\b', 'a K-pop boy group of seven stylish young East Asian performers on stage'),
    (r'\bBlackpink\b|\bBlack\s*pink\b', 'a K-pop girl group of four stylish young East Asian performers on stage'),

    # ── 한국어 인명/명칭 (한글로 입력된 경우) ────────────────
    (r'트럼프', '큰 키에 금발을 한 연로한 비즈니스맨이 네이비 정장과 빨간 넥타이 차림'),
    (r'바이든', '은발의 노정치인이 진한 정장 차림'),
    (r'오바마', '키 크고 호리호리한 중년 남성이 차콜색 정장 차림'),
    (r'푸틴', '엄격한 표정의 대머리 동유럽 정치인이 맞춤 정장 차림'),
    (r'젤렌스키', '턱수염을 기른 동유럽 지도자가 올리브색 티셔츠 차림'),
    (r'시진핑', '마오 칼라 정장을 입은 연로한 동아시아 정치인'),
    (r'김정은', '마오 칼라 재킷을 입은 체격 큰 동아시아 관료'),
    (r'윤석열|윤 ?대통령', '머리를 뒤로 넘긴 중년 동아시아 남성 정치인이 진한 정장 차림'),
    (r'문재인|문 ?대통령', '은발의 동아시아 남성 정치인이 네이비 정장 차림'),
    (r'이재명', '안경을 쓴 중년 동아시아 남성 정치인이 진한 정장 차림'),
    (r'박근혜', '단발머리의 중년 동아시아 여성 정치인'),
    (r'일론\s?머스크', '중년 테크 기업가가 검은 티셔츠와 블레이저 차림'),
    (r'이재용', '중년 동아시아 기업인이 말끔한 정장 차림'),

    # ── 장소 / 기관 ──────────────────────────────────────
    (r'\bthe\s*White\s*House\b|\bWhite\s*House\b', 'a grand neoclassical government building with tall white columns and a domed portico'),
    (r'\bthe\s*Pentagon\b|\bPentagon\b', 'a massive five-sided military headquarters building seen from an aerial angle'),
    (r'\bthe\s*Kremlin\b|\bKremlin\b', 'a historic red-walled fortress with golden onion domes'),
    (r'\bthe\s*Capitol(?:\s*Building)?\b|\bCapitol\s*Hill\b', 'a grand marble legislative building with a white dome'),
    (r'\bCheong\s*Wa\s*Dae\b|\bBlue\s*House\b', 'an East Asian presidential compound with traditional blue tile roofs'),
    (r'\bBuckingham\s*Palace\b', 'a grand historic European royal palace with ornate iron gates'),
    (r'\bDowning\s*Street\b', 'a classic London government townhouse with a black door'),

    # ── 일반 정치/사회 용어 ───────────────────────────────
    (r'\bsenior\s+political\s+figure\b', 'prominent executive'),
    (r'\bpolitical\s+(?:figure|leader|representative|official)\b', 'prominent executive'),
    (r'\bworld\s+leader\b', 'prominent executive'),
    (r'\bgovernment\s+official\b', 'senior executive'),
    (r'\bhead\s+of\s+state\b', 'prominent executive'),
    (r'\bpresident\s+of\s+(?:the\s+)?[A-Z][a-zA-Z]+\b', 'senior national leader'),
    (r'\bprime\s+minister\s+of\s+[A-Z][a-zA-Z]+\b', 'senior national leader'),
    (r'\bdictator\b', 'authoritarian leader figure'),
    (r'\bdictatorship\b', 'authoritarian regime setting'),
    (r'\btotalitarian\b', 'strict regime'),
    (r'\bpropaganda\b', 'public messaging'),
    (r'\bregime\b', 'administration'),
    (r'\bgovernment\s+(?:briefing\s+room|press\s+room)\b', 'large conference hall'),
    (r'\bpress\s+conference\b', 'formal speaking event at a podium'),

    # ── 폭력 / 무기 / 전쟁 / 사망 ─────────────────────────
    (r'\bfight(?:ing|s|er|ers)?\b', 'tense encounter'),
    (r'\bbattle(?:s|field|fields)?\b', 'dramatic scene'),
    (r'\battack(?:s|ing|ed|er|ers)?\b', 'dramatic approach'),
    (r'\bwar(?:fare|s)?\b', 'intense conflict setting'),
    (r'\bcivil\s+war\b', 'internal conflict setting'),
    (r'\bsoldier(?:s)?\b', 'uniformed figure'),
    (r'\bmilitary\s+(?:operation|strike|action)\b', 'large-scale operation'),
    (r'\bmissile(?:s)?\b', 'large cylindrical object'),
    (r'\btank(?:s)?\b', 'armored vehicle'),
    (r'\bartillery\b', 'large mounted equipment'),
    (r'\bblood(?:y|shed|stain|stains)?\b', 'intense dramatic'),
    (r'\bgore\b|\bgory\b', 'dramatic'),
    (r'\bkill(?:s|ing|ed|er|ers)?\b', 'overcome'),
    (r'\bdeath(?:s)?\b', 'final moment'),
    (r'\bdying\b', 'fading'),
    (r'\bdead\b', 'still'),
    (r'\bcorpse(?:s)?\b', 'motionless figure'),
    (r'\bweapon(?:s|ry|ized)?\b', 'object'),
    (r'\bgun(?:s|fire|shot|shots|man|men)?\b', 'device'),
    (r'\brifle(?:s)?\b', 'long metal object'),
    (r'\bpistol(?:s)?\b', 'small metal object'),
    (r'\bsword(?:s|fight|fights)?\b', 'slim blade prop'),
    (r'\bknife\b|\bknives\b', 'small tool'),
    (r'\bstab(?:s|bing|bed|ber)?\b', 'sudden strike'),
    (r'\bshoot(?:s|ing|er|ers|out)?\b', 'action'),
    (r'\bexplosion(?:s)?\b', 'burst of bright light'),
    (r'\bexplode(?:s|d|ing)?\b', 'flash brightly'),
    (r'\bbomb(?:s|ing|ings|er|ers)?\b', 'large impact'),
    (r'\bterrorist(?:s)?\b', 'masked figure'),
    (r'\bterrorism\b', 'dramatic crisis'),
    (r'\bpunch(?:es|ing|ed)?\b', 'sudden strike'),
    (r'\bviolen(?:t|ce|tly)\b', 'intense dramatic'),
    (r'\bmurder(?:s|ed|ous|er|ers)?\b', 'dramatic'),
    (r'\bassassinat(?:e|ed|ing|ion)\b', 'dramatic confrontation'),
    (r'\btorture(?:d|s|ing)?\b', 'ordeal'),
    (r'\binjur(?:y|ies|ed|ing)\b', 'challenge'),
    (r'\bwound(?:s|ed|ing)?\b', 'mark'),
    (r'\bcasualt(?:y|ies)\b', 'affected person'),
    (r'\bmassacre\b', 'tragic scene'),
    (r'\bexecut(?:e|ed|ing|ion)\b', 'dramatic conclusion'),
    (r'\bhostage(?:s)?\b', 'captured person'),
    (r'\bkidnap(?:s|ped|ping|per|pers)?\b', 'sudden confrontation'),
    (r'\briot(?:s|ing|ers?)?\b', 'crowded unrest'),
    (r'\bprotest(?:s|ing|ers?|or|ors)?\b', 'crowd gathering'),

    # ── 성적/누드 (만약을 위해) ──────────────────────────
    (r'\bnude\b|\bnaked\b', 'fully clothed'),
    (r'\bsex(?:y|ual|ually)?\b', 'stylish'),
    (r'\berotic\b', 'dramatic'),

    # ── 마약 / 알코올 / 담배 ──────────────────────────────
    (r'\bdrugs?\b', 'substance'),
    (r'\bcocaine\b|\bheroin\b|\bmeth(?:amphetamine)?\b', 'white powder'),
    (r'\bmarijuana\b|\bcannabis\b|\bweed\b', 'dried herb'),

    # ── 한글 장소/기관 ──────────────────────────────────
    (r'백악관', '흰 기둥이 늘어선 웅장한 고전 양식의 정부 청사'),
    (r'크렘린', '금빛 양파 돔을 가진 붉은 벽 고성 요새'),
    (r'펜타곤', '공중에서 내려다본 거대한 오각형 군 청사'),
    (r'국회의사당|의사당', '흰 돔을 얹은 위풍당당한 대리석 의회 건물'),
    (r'청와대', '전통 푸른 기와지붕을 얹은 동아시아 풍 대통령 관저'),
    (r'용산\s*대통령실', '현대적인 고층 정부 청사'),

    # ── 한글 폭력/무기 용어 ──────────────────────────────
    (r'총격|총기|권총|소총|기관총', '금속 장비'),
    (r'칼부림|흉기', '도구'),
    (r'살해|살인|암살', '극적 장면'),
    (r'사망|죽음|시신|시체', '고요한 순간'),
    (r'폭탄|폭발|자폭', '밝은 섬광'),
    (r'미사일', '거대한 원통형 비행체'),
    (r'전쟁|전투|교전', '긴박한 상황'),
    (r'테러|테러리스트', '극적 위기'),
    (r'폭력|폭행|구타', '극적인 장면'),
    (r'피\s*흘리|유혈', '강렬한 분위기'),
    (r'시위|집회\s*폭동|폭동', '많은 군중'),
    (r'인질', '붙잡힌 사람'),
    (r'납치', '갑작스러운 충돌'),
]

# 사전 컴파일 — 런타임 매칭 비용 절감
WHISK_FORBIDDEN_COMPILED = [
    (_re_whisk.compile(_pat, _re_whisk.IGNORECASE), _rep)
    for _pat, _rep in WHISK_FORBIDDEN_SUBS
]


def sanitize_whisk_prompt(text: str):
    """Whisk/Imagen3 콘텐츠 필터에 걸릴만한 단어를 안전 대체어로 치환.
    반환: (sanitized_text, found_words_list)

    중요: 원본 텍스트의 모든 매치를 먼저 수집한 뒤, 위치를 기준으로 한 번에
    치환한다. 이렇게 해야 치환 결과 텍스트 내부에 우연히 포함된 키워드가
    다시 매치되는 cascade 현상을 방지할 수 있다.
    예) "Kim Jong Un" → "a ... Mao-collared jacket" 치환 후 "Mao"가 다시
    매치되어 출력이 망가지는 문제를 방지.
    """
    if not text:
        return text, []
    # 1) 모든 매치 수집 — (start, end, replacement, original)
    matches_raw = []
    for pat, rep in WHISK_FORBIDDEN_COMPILED:
        for m in pat.finditer(text):
            matches_raw.append((m.start(), m.end(), rep, m.group(0)))
    if not matches_raw:
        return text, []
    # 2) 겹치는 구간 제거 — 앞쪽부터 스캔하며 이미 커버된 구간은 스킵
    #    (정렬: start 오름차순, 길이 내림차순 → 더 긴 매치를 우선)
    matches_raw.sort(key=lambda x: (x[0], -(x[1] - x[0])))
    accepted = []
    last_end = -1
    for start, end, rep, orig in matches_raw:
        if start < last_end:
            continue  # 겹치는 짧은 매치는 스킵
        accepted.append((start, end, rep, orig))
        last_end = end
    # 3) 뒤에서부터 치환 (앞에서부터 치환하면 index 가 틀어짐)
    found = []
    pieces = list(text)
    for start, end, rep, orig in reversed(accepted):
        pieces[start:end] = list(rep)
        if orig and orig not in found:
            found.append(orig)
    sanitized = ''.join(pieces)
    sanitized = _re_whisk.sub(r'\s+', ' ', sanitized).strip()
    return sanitized, found


def detect_whisk_forbidden(text: str):
    """Whisk 금지어가 있는지 탐지 (치환 없이 원본 매칭 리스트만 반환)."""
    if not text:
        return []
    found = []
    for pat, _rep in WHISK_FORBIDDEN_COMPILED:
        for m in pat.finditer(text):
            w = m.group(0)
            if w and w not in found:
                found.append(w)
    return found


def _tts_log(msg: str):
    """TTS 파이프라인 타이밍 로그를 stdout과 파일에 동시 기록.
    EXE 환경에서 print()는 사라지므로 logs/tts_timing.log에도 저장.
    """
    import datetime
    ts = datetime.datetime.now().strftime('%H:%M:%S.%f')[:-3]
    line = f"[{ts}] {msg}"
    print(line)
    try:
        log_dir = os.path.join(_APP_BASE_DIR, 'logs')
        os.makedirs(log_dir, exist_ok=True)
        log_path = os.path.join(log_dir, 'tts_timing.log')
        with open(log_path, 'a', encoding='utf-8') as f:
            f.write(line + '\n')
    except Exception:
        pass


import uuid
import time
import asyncio
import threading
import requests
import base64
import io
import subprocess
import ffmpeg
from PIL import Image
from openai import OpenAI
from google import genai
from google.genai import types
import shutil

# ── Windows 터미널 창 깜빡임 방지 ─────────────────────────────────────────
# ffmpeg-python 등이 내부적으로 subprocess.Popen을 사용할 때
# frozen exe에서 cmd 창이 생성되는 것을 막는다.
if sys.platform == 'win32':
    _orig_Popen = subprocess.Popen

    class _NoCmdPopen(_orig_Popen):
        def __init__(self, *args, **kwargs):
            if 'creationflags' not in kwargs:
                kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW
            else:
                kwargs['creationflags'] |= subprocess.CREATE_NO_WINDOW
            super().__init__(*args, **kwargs)

    subprocess.Popen = _NoCmdPopen


# [mac] 크로스플랫폼 한글 폰트 탐색 (드로잉/ffmpeg drawtext 공용)
# Why: video_maker.py 전반에 `if os.name == 'nt': WINDIR/Fonts/malgunbd.ttf` 패턴이 7곳
#      이상 반복되어 있고, 모두 macOS 분기가 없어 Mac 사용자는 한글 자막이 깨지거나
#      프로젝트 번들 폰트(static/fonts/NanumGothic-ExtraBold.ttf) 폴백을 못 만나는 곳도 있음.
# How to apply: 시스템 폰트 후보 → 프로젝트 번들 폰트 순으로 첫 번째 존재하는 경로 반환.
def _find_system_korean_font(prefer_bold: bool = True) -> str:
    """크로스플랫폼 한글 폰트 경로 반환. 못 찾으면 프로젝트 번들 NanumGothic-ExtraBold.ttf."""
    candidates: list = []
    if sys.platform == 'win32':
        wf = os.path.join(os.environ.get('WINDIR', 'C:\\Windows'), 'Fonts')
        if prefer_bold:
            candidates += [os.path.join(wf, f) for f in
                           ('malgunbd.ttf', 'NanumGothicBold.ttf', 'malgun.ttf', 'gulim.ttc')]
        else:
            candidates += [os.path.join(wf, f) for f in
                           ('malgun.ttf', 'NanumGothic.ttf', 'malgunbd.ttf', 'gulim.ttc')]
    elif sys.platform == 'darwin':
        # macOS Korean fonts (TTF 우선, TTC 는 ffmpeg drawtext 호환 위해 후순위)
        candidates += [
            '/System/Library/Fonts/Supplemental/AppleGothic.ttf',
            '/System/Library/Fonts/Supplemental/NotoSansGothic-Regular.ttf',
            '/System/Library/Fonts/Supplemental/AppleMyungjo.ttf',
            '/System/Library/Fonts/AppleSDGothicNeo.ttc',  # TTC: ffmpeg 가 face index 없으면 첫 face
        ]
    else:
        # Linux 등
        candidates += [
            '/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf',
            '/usr/share/fonts/truetype/nanum/NanumGothic.ttf',
            '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
        ]

    for fp in candidates:
        if fp and os.path.exists(fp):
            return fp

    # 폴백: 프로젝트 번들 한글 폰트 (Windows/Mac/Linux 모두 동일하게 존재)
    bundled = os.path.join(os.path.dirname(__file__), 'static', 'fonts', 'NanumGothic-ExtraBold.ttf')
    if os.path.exists(bundled):
        return bundled

    # 최후 폴백: 빈 문자열 (호출 측에서 falsy 체크)
    return ''



# Style-to-prompt keyword mapping for image generation
# [v7.2.9] 씬별 조명/분위기 키워드 → 재사용 가능한 기법 키워드로 교체 (cyberpunk, anime_watercolor, dramatic_sky_anime, dark_gothic)
# 이전: 'dramatic lighting', 'moody atmosphere' 등 씬 종속 키워드가 스타일 프리셋에 포함 → 모든 씬이 동일 분위기로 렌더링
# 변경: 렌더링 기법·색감 팔레트만 남기고 조명/날씨/분위기는 씬 프롬프트에서 자유롭게 결정
STYLE_PROMPTS = {
    # 📸 실사/3D
    'cinematic': 'cinematic realism, photorealistic, dramatic lighting, movie scene quality, high detail, shallow depth of field',
    'lowpoly': 'low poly 3D render, geometric shapes, soft pastel colors, clean minimalist 3D art, smooth shading',
    'cyberpunk': 'cyberpunk 3D art, neon-lit color palette, glowing holographic elements, rain-reflective surfaces, dark high-contrast lighting, futuristic tech aesthetic',
    'cartoon_3d': '3D cartoon render, Pixar-like quality, rounded shapes, vibrant colors, expressive characters, smooth plastic texture',
    'block_toy': 'block toy style, LEGO-like characters and buildings, colorful bricks, toy world miniature, cheerful bright colors',
    'claymation': 'claymation style, clay sculpture characters, stop motion aesthetic, handmade texture, warm soft lighting',
    'photoreal_3d': 'photorealistic 3D CGI render, studio lighting, hyper-detailed textures, blender/octane render quality, clean background, volumetric lighting, commercial product visualization aesthetic',
    'infographic_3d': '3D infographic illustration, clean isometric 3D render, educational diagram style, soft gradient background, labeled elements, data visualization aesthetic, modern corporate 3D design',
    'medical_3d': 'medical 3D illustration, anatomical 3D render, transparent body showing organs and skeleton, scientific visualization, detailed human anatomy, educational medical textbook quality, clinical clean aesthetic',
    'hyperreal_3d': 'hyperrealistic 3D render, ultra-high detail, surreal crystal-clear quality, dramatic studio lighting, 8K resolution, unreal engine 5 quality, magazine cover aesthetic, extreme close-up texture detail',
    # 🎨 애니메이션/일러스트
    # [v7.5.10] 문화/지역/스튜디오 식별 단어 제거 → 순수 기법 표현으로 치환.
    # Why: "Japanese", "Korean", "anime", "manga", "Studio Ghibli" 같은 문화 마커가 prompt 에 박히면
    #      Grok 같은 이미지 모델이 그 문화의 시각요소(한자/히라가나 간판·자막·잡지표지)를 자동 삽입.
    #      순수 렌더링 기법 어휘만 쓰면 같은 시각 스타일은 유지하면서 텍스트 자동 삽입 차단.
    'anime_watercolor': 'soft watercolor illustration, pastel tones, delicate brush strokes, painterly feel, gentle color blending, dreamy atmospheric rendering',
    'dramatic_sky_anime': 'vivid 2D digital painting, vibrant saturated colors, detailed painterly background art, crisp cel-shaded characters with bold outlines, soft lens flare accents, high-contrast color palette',
    'webtoon': 'clean digital comic illustration, bold outlines, vivid flat colors, vertical scroll comic aesthetic, modern stylized 2D art',
    'retro_anime': '1990s cel-shaded 2D animation, VHS analog aesthetic with grain and color bleed, hand-drawn line art, warm nostalgic color palette, vintage stylized illustration',
    # 🖌️ 회화/아트
    'watercolor': 'watercolor illustration, soft paint strokes, paper texture, gentle color bleeding, artistic sketch quality',
    'flat_minimal': 'minimal flat design illustration, clean geometric shapes, limited color palette, modern vector art, infographic style',
    'dark_gothic': 'dark gothic art, dramatic chiaroscuro, medieval fantasy aesthetic, detailed ornamental elements, muted desaturated palette',
    # 🤣 카툰/재미 (NEW)
    'funny_cartoon': 'funny cartoon style with bold black outlines, exaggerated comedic expressions, round characters, flat bright colors, western animated comedy show aesthetic, humorous and playful',
    'stickman': 'simple stick figure drawing on white background, black line art, minimalist doodle style, hand-drawn sketch feel, comedic and expressive poses, whiteboard animation look',
    'chibi': 'cute super-deformed character illustration, big head and tiny body proportions, adorable simplified cartoon expressions, bright cheerful colors, soft rounded shapes',
    'pixel_art': '8-bit pixel art, retro video game style, blocky characters, limited but vibrant color palette, nostalgic game aesthetic',
    'comic_pop': 'pop art comic book style, Ben-Day dots, bold primary colors, thick black outlines, speech bubble aesthetic, Roy Lichtenstein inspired, halftone patterns',
    'doodle': 'hand-drawn doodle illustration, casual sketchy lines, notebook paper feel, playful ink drawing, creative messy art style',
    'paper_cut': 'paper cut-out collage art, layered paper craft, colorful construction paper, scissors-cut shapes, textured paper surfaces, stop motion craft aesthetic',
}

# In-memory store for task progress (for SSE/polling)
task_status_store = {}
# In-memory store for VideoMaker instances (for abort)
task_instance_store = {}

class AbortedError(Exception):
    """Raised when a video generation task is aborted by the user."""
    pass


def _gemini_call_with_fallback(client, model, contents, config=None):
    """gemini-2.5-flash 호출 + 503 발생 시 gemini-2.5-pro 자동 fallback.
    한 번 시도 → 503/429/UNAVAILABLE 시 즉시 pro로 1회 재시도."""
    try:
        kwargs = {'model': model, 'contents': contents}
        if config is not None:
            kwargs['config'] = config
        return client.models.generate_content(**kwargs)
    except Exception as e:
        err = str(e)
        is_overload = ('503' in err or '429' in err or 'UNAVAILABLE' in err or 'RESOURCE_EXHAUSTED' in err)
        if is_overload and model != 'gemini-2.5-pro':
            print(f"[VideoMaker Gemini Fallback] {model} 실패 → gemini-2.5-pro 시도: {err[:100]}")
            try:
                kwargs = {'model': 'gemini-2.5-pro', 'contents': contents}
                if config is not None:
                    kwargs['config'] = config
                return client.models.generate_content(**kwargs)
            except Exception as e2:
                print(f"[VideoMaker Gemini Fallback 실패] gemini-2.5-pro도 안 됨: {str(e2)[:100]}")
                raise
        raise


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
        cands = list(dict.fromkeys(c for c in cands if c))
        if not cands:
            cands = ['']
        p_candidates.append(cands)

    # ── word 정규화 + prefix 합 ──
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
        min_p_len = min(len(c) for c in p_candidates[p_i])
        max_p_len = max(len(c) for c in p_candidates[p_i])
        if len(wt) < min_p_len // 2 or len(wt) > max_p_len * 3 + 5:
            return 1000
        for c in p_candidates[p_i]:
            if c and c in wt:
                return abs(len(wt) - len(c))
            if c and wt in c:
                return abs(len(c) - len(wt)) + 1
        return min(_edit_distance(c, wt) for c in p_candidates[p_i])

    # ── DP ──
    W = n
    INF = float('inf')
    MAX_K = 15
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

    best_j = W
    best_cost = dp[P][W]
    for j in range(W, max(W - 5, 0), -1):
        if dp[P][j] < best_cost:
            best_cost = dp[P][j]
            best_j = j

    if best_cost == INF:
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
        p_phon = max(p_candidates[i], key=len) if p_candidates[i] else ''
        if not p_phon:
            continue
        cover_text = ''.join(w_norms[k] for k in range(wi0, min(wi1 + 1, n)))
        if not cover_text:
            continue
        if p_phon in cover_text:
            continue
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

    return results


class VideoMaker:
    def __init__(self, task_id, params):
        self.task_id = task_id
        self.params = params
        self._aborted = False
        self.status = {
            "status": "running",
            "progress": 0,
            "message": "시작 준비 중...",
            "completed": False,
            "error": None,
            "video_url": None,
            "scene_assets": []
        }
        task_status_store[self.task_id] = self.status
        task_instance_store[self.task_id] = self

    def _get_gemini_key(self):
        """Get Gemini API key: user-provided key has priority over env var."""
        key = self.params.get('gemini_api_key', '') if self.params else ''
        if key:
            return key
        return os.getenv("GEMINI_API_KEY", "")

    def _check_abort(self):
        """Check if this task has been aborted. Call at each pipeline step."""
        if self._aborted:
            raise AbortedError("사용자에 의해 중단되었습니다.")

    def abort(self):
        """Flag this task for abort."""
        self._aborted = True
        print(f"[VideoMaker Task {self.task_id}] ABORT requested by user.")

    def _cleanup(self):
        """Delete all generated files for this task."""
        try:
            task_dir = os.path.join(_APP_BASE_DIR, "static", "outputs", self.task_id)
            if os.path.exists(task_dir):
                shutil.rmtree(task_dir, ignore_errors=True)
                print(f"[VideoMaker Task {self.task_id}] Cleaned up directory: {task_dir}")
        except Exception as e:
            print(f"[VideoMaker Task {self.task_id}] Cleanup error: {e}")

    def _update_status(self, progress, message):
        print(f"[VideoMaker Task {self.task_id}] {progress}% - {message}")
        self.status["progress"] = progress
        self.status["message"] = message

    def _update_scene_asset(self, scene_number, asset_type, file_path, **extra):
        """Add or update a scene asset URL for real-time frontend display.
        asset_type: 'image', 'audio', 'video'
        extra kwargs: narration, duration, etc.
        """
        url = f"/static/outputs/{self.task_id}/{os.path.basename(file_path)}"
        assets = self.status["scene_assets"]
        # Find existing entry for this scene
        existing = None
        for a in assets:
            if a["scene_number"] == scene_number:
                existing = a
                break
        if existing:
            existing[asset_type] = url
            for k, v in extra.items():
                existing[k] = v
        else:
            entry = {"scene_number": scene_number, asset_type: url}
            entry.update(extra)
            assets.append(entry)
            assets.sort(key=lambda x: x["scene_number"])

    def _fail(self, message):
        print(f"[VideoMaker Task {self.task_id}] ERROR: {message}")
        self.status["status"] = "error"
        self.status["error"] = message
        self.status["completed"] = True

    def start(self):
        # Run the pipeline in a background thread
        thread = threading.Thread(target=self._run_pipeline)
        thread.start()

    def _run_pipeline(self):
        import time as _t
        _pipe_start = _t.time()
        user_email = (self.params or {}).get('user_email', 'unknown')
        _vm_log(f"=== 영상 생성 시작 task_id={self.task_id} user={user_email} ===", 'STEP')

        try:
            script = self.params.get('script', '')
            voice = self.params.get('voice', 'male-calm')
            style = self.params.get('style', 'cinematic')
            ratio = self.params.get('ratio', '9:16')
            tts_provider = self.params.get('tts_provider', 'aws')
            tts_speed_log = self.params.get('tts_speed', '(없음)')
            _vm_log(f"파라미터: style={style}, ratio={ratio}, voice={voice}, tts={tts_provider}, tts_speed={tts_speed_log}", 'INFO')

            if not script.strip():
                self._fail("입력된 대본이 없습니다.")
                return

            self._check_abort()
            self._update_status(10, "대본 분석 및 파트 분리 중 (Gemini)...")
            _t0 = _t.time()
            _vm_log(f"[1/5] Gemini 씬 분리 시작 (대본 {len(script)}자)", 'STEP')
            scenes = self._process_gemini_scenes(script, style, ratio)
            _vm_log(f"[1/5] Gemini 씬 분리 완료: {len(scenes)}씬, 소요={_t.time()-_t0:.1f}s", 'STEP')

            print(f"[VideoMaker Task {self.task_id}] Gemini 의도 파악 완료: {len(scenes)}개 씬 생성됨.")
            if scenes:
                print(f"[VideoMaker Task {self.task_id}] Scene 1 Prompt: {scenes[0].get('image_prompt')}")
                # Extract thumbnail prompt and store in task status
                thumb_prompt = scenes[0].pop('_thumbnail_prompt', '')
                if thumb_prompt:
                    self.status['thumbnail_prompt'] = thumb_prompt
                    print(f"[VideoMaker Task {self.task_id}] Thumbnail Prompt: {thumb_prompt[:80]}...")

            # ═══ POST-GEMINI REBALANCE: 한 씬 최대 15초 초과 시 재귀 분할 ═══
            # 한국어 5.5자/초 → 15초 = 83자 / 영어 10자/초 → 15초 = 150자
            import re as _re_bal
            _full_narr = ' '.join(sc.get('narration', '') for sc in scenes)
            _ko_ct = len(_re_bal.findall(r'[\uAC00-\uD7AF]', _full_narr))
            _en_ct = len(_re_bal.findall(r'[a-zA-Z]', _full_narr))
            _MAX_SCENE_CHARS = 83 if _ko_ct >= _en_ct else 150
            rebalanced = []
            for sc in scenes:
                queue = [sc]
                parts = []
                while queue:
                    item = queue.pop(0)
                    narr = item.get('narration', '').strip()
                    narr_clean_len = len(_re_bal.sub(r'\s+', '', narr))
                    if narr_clean_len <= _MAX_SCENE_CHARS:
                        parts.append(item)
                        continue
                    sentences = _re_bal.split(r'(?<=[.!?。])\s+', narr)
                    sentences = [s.strip() for s in sentences if s.strip()]
                    if len(sentences) >= 2:
                        mid = len(sentences) // 2
                        part1 = ' '.join(sentences[:mid])
                        part2 = ' '.join(sentences[mid:])
                    else:
                        words = narr.split()
                        mid = len(words) // 2
                        part1 = ' '.join(words[:mid])
                        part2 = ' '.join(words[mid:])
                    sc1 = dict(item); sc1['narration'] = part1
                    sc2 = dict(item); sc2['narration'] = part2
                    sc2['image_prompt'] = item.get('image_prompt', '') + ', slightly different camera angle or moment'
                    p1_len = len(_re_bal.sub(r'\s+', '', part1))
                    p2_len = len(_re_bal.sub(r'\s+', '', part2))
                    print(f"[VideoMaker Task {self.task_id}] ⚖️ Rebalance: split scene ({narr_clean_len}자) → {p1_len}자 + {p2_len}자")
                    queue.insert(0, sc2)
                    queue.insert(0, sc1)
                rebalanced.extend(parts)
            # ═══ POST-SPLIT MERGE: 최소 5초 미만 씬은 다음 씬과 합치기 (롱폼만) ═══
            # 숏폼(9:16)은 씬당 10~28자가 정상 범위라 병합 불필요 (하단 MIN_CHARS=10 로직이 처리)
            # 한국어 5.5자/초 → 5초 = 28자 / 영어 10자/초 → 5초 = 50자
            _MIN_SCENE_CHARS = (28 if _ko_ct >= _en_ct else 50) if ratio not in ('9:16', '1:1') else 0
            merged = []
            i = 0
            while i < len(rebalanced):
                sc = rebalanced[i]
                narr_len = len(_re_bal.sub(r'\s+', '', sc.get('narration', '')))
                if narr_len < _MIN_SCENE_CHARS and i + 1 < len(rebalanced):
                    next_sc = rebalanced[i + 1]
                    combined = dict(sc)
                    combined['narration'] = sc.get('narration', '').strip() + ' ' + next_sc.get('narration', '').strip()
                    print(f"[VideoMaker Task {self.task_id}] ⚖️ Merge: 짧은 씬({narr_len}자) + 다음 씬 합치기")
                    rebalanced[i + 1] = combined
                    i += 1
                    continue
                merged.append(sc)
                i += 1
            rebalanced = merged

            if len(rebalanced) != len(scenes):
                for idx, sc in enumerate(rebalanced):
                    sc['scene_number'] = idx + 1
                scenes = rebalanced
                print(f"[VideoMaker Task {self.task_id}] ⚖️ Rebalanced: {len(scenes)}개 씬으로 재분배")

            # tts_script가 있으면 씬별 tts_narration 매핑 (자막은 narration 원본 유지)
            _tts_script = self.params.get('tts_script', '') if self.params else ''
            if _tts_script:
                scenes = self._map_tts_to_scenes(scenes, _tts_script)
                _vm_log(f"[TTS] tts_script → tts_narration 매핑 완료 ({len(scenes)}씬)", 'INFO')

            self._check_abort()
            self._update_status(30, "TTS 음성 합성 중...")
            task_dir = os.path.join(_APP_BASE_DIR, "static", "outputs", self.task_id)
            os.makedirs(task_dir, exist_ok=True)

            _t0 = _t.time()
            _vm_log(f"[2/5] TTS 합성 시작: provider={tts_provider}, voice={voice}, scenes={len(scenes)}", 'STEP')
            scenes = self._synthesize_audio_scenes(scenes, voice, task_dir)
            _vm_log(f"[2/5] TTS 합성 완료: 소요={_t.time()-_t0:.1f}s", 'STEP')

            self._check_abort()
            image_provider = self.params.get('image_provider', 'gemini') if self.params else 'gemini'
            if image_provider == 'whisk':
                self._update_status(50, "일관된 캐릭터/배경 이미지 생성 중 (Whisk / Imagen 3)...")
                _t0 = _t.time()
                _vm_log(f"[3/5] 이미지 생성 시작 (Whisk): style={style}", 'STEP')
                scenes = self._generate_images_whisk(scenes, ratio, task_dir)
                _vm_log(f"[3/5] 이미지 생성 완료 (Whisk): 소요={_t.time()-_t0:.1f}s", 'STEP')
            else:
                self._update_status(50, "일관된 캐릭터/배경 이미지 생성 중 (Gemini Flash Image)...")
                _t0 = _t.time()
                _vm_log(f"[3/5] 이미지 생성 시작: style={style}", 'STEP')
                scenes = self._generate_images_gemini_flash(scenes, ratio, task_dir)
                _vm_log(f"[3/5] 이미지 생성 완료: 소요={_t.time()-_t0:.1f}s", 'STEP')

            # ★ 이미지 시청 압에 이미지 무빙 효과 랜덤 할당
            # [v7.3.9] 1:1 정사각형은 썰쇼츠 템플릿 슬롯 안에서만 보이므로 모션 주면 오히려 한쪽 빈공간 증상 유발
            #   → 사용자 요청으로 1:1 은 자동 모션 비활성화 (편집기에서 수동 설정은 가능)
            if ratio != '1:1':
                import random as _rand
                _prev_m = None
                for _sc in scenes:
                    if _sc.get('video_url') or _sc.get('video_path'):  # 그록 영상 있으면 스킵
                        continue
                    _choices = [m for m in _MOTION_TYPES if m != _prev_m]
                    _m = _rand.choice(_choices)
                    _sc['image_motion'] = _m
                    _prev_m = _m
                    print(f"[image_motion] {_sc.get('narration','')[:20]} → {_m}")
            else:
                print(f"[image_motion] ratio=1:1 → 자동 모션 스킵 (템플릿 슬롯 레이아웃 유지)")

            self._check_abort()
            self._update_status(70, "주요 씬 동영상 변환 중...")
            _t0 = _t.time()
            _vm_log(f"[4/5] Grok 영상 변환 시작", 'STEP')
            scenes = self._generate_videos_grok(scenes, ratio, task_dir)
            _vm_log(f"[4/5] Grok 영상 변환 완료: 소요={_t.time()-_t0:.1f}s", 'STEP')

            self._check_abort()
            self._update_status(90, "최종 영상 및 오디오 믹싱 중 (FFmpeg)...")
            _t0 = _t.time()
            _vm_log(f"[5/5] FFmpeg 최종 렌더링 시작", 'STEP')
            final_video_path = self._synthesize_final_video_ffmpeg(scenes, task_dir, ratio)
            _vm_log(f"[5/5] FFmpeg 렌더링 완료: 소요={_t.time()-_t0:.1f}s", 'STEP')

            self._check_abort()
            self._update_status(99, "메타데이터 저장 중...")
            video_url = f"/static/outputs/{self.task_id}/generated_video.mp4"
            # 완성물 폴더에 자동 복사
            _save_to_completed_folder(
                os.path.join(task_dir, "generated_video.mp4"), label="video"
            )

            # ★ metadata.json은 status="completed"/progress=100 set 전에 저장해야 함.
            # 위자드 폴링이 progress>=100 보자마자 즉시 load_task_scenes를 호출하므로,
            # metadata.global_subtitles가 디스크에 없으면 fallback per-scene 매핑(부정확)이 사용됨.
            # 이전작업불러오기는 metadata.json이 이미 있어서 무관하지만, 위자드는 race condition 발생.
            try:
                scene_data = []
                for i, scene in enumerate(scenes):
                    audio_path = scene.get('audio_path', '')
                    image_path = scene.get('image_path', '')
                    audio_url = ''
                    image_url = ''
                    if audio_path and os.path.exists(audio_path):
                        audio_url = f"/static/outputs/{self.task_id}/{os.path.basename(audio_path)}"
                    if image_path and os.path.exists(image_path):
                        image_url = f"/static/outputs/{self.task_id}/{os.path.basename(image_path)}"
                    duration = scene.get('audio_duration', 3.0)
                    if not duration:
                        duration = 3.0
                    video_path = scene.get('video_path', '')
                    video_url = ''
                    if video_path and os.path.exists(video_path):
                        video_url = f"/static/outputs/{self.task_id}/{os.path.basename(video_path)}"
                    scene_data.append({
                        'index': i,
                        'narration': scene.get('narration', ''),
                        'image_prompt': scene.get('image_prompt', ''),
                        'visual_direction': scene.get('visual_direction', ''),
                        'image_url': image_url,
                        'audio_url': audio_url,
                        'video_url': video_url,
                        'duration': round(float(duration), 1),
                        'tts_provider': self.params.get('tts_provider', 'aws') if self.params else 'aws',
                        'voice': self.params.get('voice', voice) if self.params else voice,
                        'image_motion': scene.get('image_motion', ''),
                        'subtitle_phrases': scene.get('subtitle_phrases', []),  # ★ 원본 대본 자막
                    })
                metadata_path = os.path.join(task_dir, "metadata.json")
                meta_obj = {
                    "scenes": scene_data,
                    "ratio": ratio,
                    "style": style,
                    "style_keywords": self.params.get('style_keywords', '') if self.params else '',
                    "additional_prompt": self.params.get('additional_prompt', '') if self.params else '',
                    "tts_provider": self.params.get('tts_provider', 'aws') if self.params else 'aws',
                    "voice": self.params.get('voice', voice) if self.params else voice,
                    "image_provider": self.params.get('image_provider', 'gemini') if self.params else 'gemini',
                    "character_keywords": self.params.get('character_keywords', '') if self.params else '',
                    "style_mode": self.params.get('style_mode', 'preset') if self.params else 'preset',
                    "char_style_keywords": self.params.get('char_style_keywords', '') if self.params else '',
                    "tts_speed": float(self.params.get('tts_speed', 1.0)) if self.params else 1.0,
                }
                # 대본 분석 기반 썸네일 프롬프트 (이전작업불러오기에서도 활용)
                if self.status.get('thumbnail_prompt'):
                    meta_obj['thumbnail_prompt'] = self.status['thumbnail_prompt']
                # 자막 구절 (편집기 진입 시 _char_to_wi 싱크에 사용)
                if getattr(self, '_last_global_subtitles', None):
                    meta_obj['global_subtitles'] = self._last_global_subtitles
                with open(metadata_path, 'w', encoding='utf-8') as mf:
                    json.dump(meta_obj, mf, ensure_ascii=False, indent=2)
                print(f"[VideoMaker Task {self.task_id}] metadata.json saved ({len(scene_data)} scenes)")
            except Exception as me:
                print(f"[VideoMaker Task {self.task_id}] metadata.json save failed: {me}")

            # ★ metadata.json 저장 완료 후에야 status=completed/progress=100 set
            # (위자드 폴링이 이 시점에서 종료되며, load_task_scenes가 metadata.global_subtitles 사용 가능)
            self._update_status(100, "영상 렌더링 완료!")
            self.status["status"] = "completed"
            self.status["video_url"] = video_url
            self.status["completed"] = True
            _vm_log(f"=== 영상 생성 완료 task_id={self.task_id} 총소요={_t.time()-_pipe_start:.1f}s ===", 'STEP')

        except AbortedError:
            print(f"[VideoMaker Task {self.task_id}] Task aborted by user. Preserving generated assets.")
            _vm_log(f"작업 중단됨(사용자 요청) task_id={self.task_id}", 'WARN')
            # Don't call _cleanup() — preserve already-generated assets for the editor
            self.status["status"] = "cancelled"
            self.status["error"] = "사용자에 의해 중단되었습니다."
            self.status["completed"] = True
        except Exception as e:
            import traceback as _tb_mod
            _tb_str = _tb_mod.format_exc()
            _vm_log(f"=== 영상 생성 실패 task_id={self.task_id} 소요={_t.time()-_pipe_start:.1f}s ===\nERROR: {e}\n{_tb_str}", 'ERROR')
            # ── 에러 로그 파일에 기록 (EXE는 console=False라 stdout이 버려짐) ──
            try:
                _log_dir = os.path.join(_APP_BASE_DIR, 'logs')
                os.makedirs(_log_dir, exist_ok=True)
                _log_path = os.path.join(_log_dir, 'video_error.log')
                from datetime import datetime as _dt
                with open(_log_path, 'a', encoding='utf-8') as _lf:
                    _lf.write(
                        f"\n{'='*60}\n"
                        f"[{_dt.now().isoformat()}] task_id={self.task_id}\n"
                        f"ERROR: {e}\n"
                        f"{_tb_str}\n"
                    )
            except Exception:
                pass  # 로그 저장 실패해도 원래 에러 처리는 계속
            self.status["status"] = "error"
            self._fail(f"영상 생성 중 오류 발생: {str(e)}")
            
            # 실패하더라도 지금까지 작업된 상태 백업 (scenes 변수가 바인딩된 경우)
            _scenes = locals().get('scenes', [])
            if _scenes:
                try:
                    scene_data = []
                    for idx, sc in enumerate(_scenes):
                        audio_dur = sc.get("audio_duration", sc.get("clip_duration", 0))
                        video_dur = sc.get("clip_duration", audio_dur)
                        if isinstance(audio_dur, dict): audio_dur = 0
                        if isinstance(video_dur, dict): video_dur = 0
                        scene_data.append({
                            "index": sc.get("scene_number", idx),
                            "narration": sc.get("narration", ""),
                            "image_prompt": sc.get("image_prompt", ""),
                            "audio": sc.get("audio_path", ""),
                            "image": sc.get("image_path", ""),
                            "video": sc.get("video_path", ""),
                            "duration": float(audio_dur),
                            "video_duration": float(video_dur),
                            "subtitle_phrases": sc.get("subtitle_phrases", [])
                        })
                    
                    meta_path = locals().get('task_dir')
                    if not meta_path:
                        meta_path = os.path.join(_APP_BASE_DIR, "static", "outputs", self.task_id)
                    os.makedirs(meta_path, exist_ok=True)
                    
                    meta = {
                        "task_id": self.task_id,
                        "title": self.params.get("title", "Untitled") if self.params else "Untitled",
                        "status": "failed",
                        "error": str(e),
                        "completed_at": time.time(),
                        "scenes": scene_data
                    }
                    with open(os.path.join(meta_path, "metadata.json"), "w", encoding="utf-8") as f:
                        json.dump(meta, f, ensure_ascii=False, indent=2)
                except Exception as meta_e:
                    print(f"[VideoMaker Task {self.task_id}] 오류 상태에서 메타데이터 로깅 실패: {meta_e}")


    def _process_gemini_scenes(self, script, style, ratio):
        """Uses Gemini API to split the script and generate English prompts.
        
        [v2.5.3] 2단계 분리 처리:
        Step 1: Gemini 나레이션 분할 (단순 포커스 프롬프트 + 95% 커버리지 검증 + Python 폴백)
        Step 2: Gemini 이미지 프롬프트 생성 (비주얼 집중)
        """
        # [v2.4.6] Custom style keywords
        custom_style_keywords = self.params.get('style_keywords', '') if self.params else ''
        if custom_style_keywords:
            style_keywords = custom_style_keywords
            print(f"[VideoMaker] 스타일: 커스텀 화풍 이미지 분석 결과 사용: {style_keywords[:80]}")
        else:
            style_keywords = STYLE_PROMPTS.get(style, style)
        gemini_api_key = self._get_gemini_key()
        if not gemini_api_key:
            raise Exception("Gemini API Key가 설정되어 있지 않습니다. 영상 생성 페이지에서 API Key를 입력해주세요.")
            
        client = genai.Client(api_key=gemini_api_key)
        
        import re as _re
        script_no_spaces = _re.sub(r'\s+', '', script)
        _tts_spd = float(self.params.get('tts_speed', 1.0)) if self.params else 1.0
        # [v7.3.9] 1:1 정사각형은 썰쇼츠 템플릿 소재용이라 숏폼과 완전히 동일한 씬 분할 규칙
        if ratio in ('9:16', '1:1'):
            target_scenes = max(4, round(len(script_no_spaces) / (19 * _tts_spd)))
            min_chars_limit = 10
            max_chars_limit = 28  # 숏폼/1:1: 최대 5초 (28자 / 5.5자/초)
            _chars_per_scene = round(19 * _tts_spd)  # tts_speed 반영한 씬당 목표 글자 수
            prompt_min_text = f"각 씬은 **공백 제외 약 {_chars_per_scene}자 (±3자) 기준**으로 나눠. (최소 10자 이상, 최대 28자 이하)"
            prompt_merge_text = "단독으로 10자가 안 된다면, 절대 혼자 두지 말고 **무조건 앞이나 뒤 문장과 하나의 씬으로 합쳐서** 10자 이상으로 묶어."
            # 숏폼: 씬 수를 절대 조건으로 엄격하게 제한 (짧은 문장이 많아 초과 발생 잦음)
            prompt_scene_count_text = f"씬 수 [최우선, 절대 조건]: 반드시 **정확히 {target_scenes}개 씬**으로 나눠. 최대 {target_scenes + 1}개까지만 허용. 절대 초과 금지. 이 조건이 나머지 모든 조건보다 우선해. 씬이 너무 많아질 것 같으면 짧은 문장끼리 미리 합쳐서 수를 맞춰."
        else:
            target_scenes = max(3, round(len(script_no_spaces) / (55 * _tts_spd)))  # [v5.2.4] 55자/씬 = 평균 12초/씬 (롱폼 적정 분량)
            min_chars_limit = 25
            max_chars_limit = 82  # 롱폼: 최대 15초 (82자 / 5.5자/초)
            _chars_per_scene = round(55 * _tts_spd)
            prompt_min_text = f"각 씬은 **공백 제외 약 {_chars_per_scene}자 (±5자) 기준**으로 나눠. (최소 25자 이상, 최대 82자 이하)"
            prompt_merge_text = "단독으로 25자가 안 된다면, 절대 혼자 두지 말고 **무조건 앞이나 뒤 문장과 하나의 씬으로 합쳐서** 25자 이상으로 묶어."
            # 롱폼: ±2개 허용 (문장이 길어 자연스럽게 맞춰짐)
            prompt_scene_count_text = f"목표 씬 수: **{target_scenes}개 씬**으로 나눠. (±2개 허용, 반드시 이 범위 안에서 나눌 것)"

        from datetime import datetime, timezone, timedelta
        _kst = timezone(timedelta(hours=9))
        _today_str = datetime.now(_kst).strftime('%Y년 %m월 %d일')

        # ═══ STEP 1: 나레이션 분할 (청크 기반) ═══
        # 대본을 2000자(공백제외) 단위로 문장 경계에서 잘라 Gemini에 분리 전송
        # 각 청크에서 비례 씬수 요청 → 합치면 전체 커버
        CHUNK_MAX = 1000  # 공백 제외 기준 (1000자 초과시 청크당 씬수가 너무 많아 Gemini 실패)


        print(f"[VideoMaker] Step1: 통 대본 분할 시작 (길이: {len(script_no_spaces)}자)")

        narrations = []
        # [v7.3.0] 503 high-demand 발생 시 자동 fallback (3단계 체인)
        models_step1 = ['gemini-2.5-flash', 'gemini-2.5-pro', 'gemini-3.1-pro-preview']

        # [v7.1.5] 원본 영문 알파벳 수 사전 측정 — 출력 검증용
        _orig_en_count = len(_re.findall(r'[a-zA-Z]', script))

        split_prompt = f"""역할 부여:
너는 구독자들의 시선을 사로잡는 유튜브 영상의 기획자이자 편집자야.

작업 지시:
아래에 제공된 한국어 대본을 유튜브 영상 편집을 위한 씬(Scene) 단위로 나누어줘. (절대 요약, 변형 금지)

세부 조건:
1. {prompt_scene_count_text}
2. 병합 우선: {prompt_min_text} 짧은 문장은 앞이나 뒤 문장과 합쳐서 씬 수를 줄여. {prompt_merge_text}
3. 분할 강제: 한 씬이 공백 제외 {max_chars_limit}자를 초과하면 문장 경계에서 두 씬으로 반드시 나눠. 절대 한 씬에 {max_chars_limit}자 초과를 허용하지 마.
4. 【최우선·절대 금지】 원본 대본의 단어를 단 하나도 변형하지 마. 다음 변형은 절대 금지한다:
   - 한국어 인명·왕명·지명·국명·관직명을 영문 표기(romanization)로 바꾸는 것
     예) "예종" → "King Yejoong" (X), "예종" → "예종" (O)
     예) "조선" → "Joseon" (X), "조선" → "조선" (O)
     예) "이순신" → "Yi Sun-sin" (X), "이순신" → "이순신" (O)
   - 한국어 단어를 영어로 번역하거나 음역하는 것
   - 원본에 없는 단어·설명·괄호·주석을 추가하는 것
   - 단어 순서를 바꾸거나 동의어로 치환하는 것
   - 띄어쓰기를 임의로 변경하는 것 (분할 경계 외)
5. 무결성 검증: 출력의 모든 단어는 원본 대본에 존재하는 단어여야 한다. 원본에 영어가 없으면 출력에도 영어가 단 한 글자도 없어야 한다. 원본을 그대로 복사해서 줄만 나누는 것이라고 생각해.

출력 형식:
각 씬의 대사 내용만 한 줄씩 출력해. 번호, 마크다운, Scene 레이블, 설명 등 일절 추가하지 마.

[대본]
{script}"""

        for model_name in models_step1:
            _retry_max = 2  # 동일 모델 최대 2회 시도 (변형 감지 시 재시도)
            for _retry in range(_retry_max):
                try:
                    resp1 = client.models.generate_content(
                        model=model_name,
                        contents=split_prompt,
                        config=types.GenerateContentConfig(
                            temperature=0.1,
                            max_output_tokens=16384,
                            thinking_config=types.ThinkingConfig(thinking_budget=0),
                        )
                    )
                    if not (resp1 and resp1.text):
                        break
                    lines = [l.strip() for l in resp1.text.strip().split('\n') if l.strip()]
                    # 마크다운 및 불필요한 레이블 제거
                    lines = [l for l in lines if not l.startswith('**') and not l.startswith('*') and not l.startswith('#') and not l.startswith('---') and not l.startswith('Scene')]

                    combined_no_sp = _re.sub(r'\s+', '', ''.join(lines))
                    coverage = len(combined_no_sp) / max(1, len(script_no_spaces))
                    print(f"[VideoMaker] Step1 {model_name} 시도{_retry+1}: {len(lines)}씬, 커버리지 {round(coverage*100)}%")

                    # [v7.1.5] 변형 감지: 원본에 영문이 거의 없는데 출력에 영문이 등장하면 Gemini가 음역한 것
                    _out_en_count = len(_re.findall(r'[a-zA-Z]', ''.join(lines)))
                    _en_violation = (_orig_en_count <= 2 and _out_en_count > _orig_en_count + 3)
                    if _en_violation:
                        print(f"[VideoMaker] ❌ Step1 변형 감지: 원본 영문 {_orig_en_count}자 → 출력 영문 {_out_en_count}자 (Gemini 음역 의심)")
                        # 변형된 영문 단어 샘플 로그
                        _sample_en = _re.findall(r'[A-Za-z]+', ''.join(lines))[:10]
                        print(f"[VideoMaker]    변형 추정 영문 단어: {_sample_en}")
                        if _retry < _retry_max - 1:
                            print(f"[VideoMaker]    → 재시도 ({_retry+2}/{_retry_max})")
                            continue
                        else:
                            print(f"[VideoMaker]    → 최대 재시도 도달, Python 폴백으로 전환")
                            break  # narrations는 빈 상태 유지 → 아래 폴백 발동

                    if coverage >= 0.95:
                        narrations = lines
                        print(f"[VideoMaker] Step1 분할 성공 (변형 검증 통과)")
                        break
                    else:
                        print(f"[VideoMaker] Step1 커버리지 미달 ({round(coverage*100)}%)")
                        if _retry < _retry_max - 1:
                            continue
                except Exception as e1:
                    print(f"[VideoMaker] Step1 {model_name} 시도{_retry+1} 실패: {e1}")
                    break
            if narrations:
                break

        if not narrations:
            print(f"[VideoMaker] Step1 전체 실패. 기본 줄바꿈/마침표 분할 폴백")
            import re as _fb_re
            raw_sents = [s.strip() for s in _fb_re.split(r'(?<=[.!?。！？\n])\s+', script) if s.strip()]
            narrations = raw_sents if raw_sents else [script]
            
        # [Python Post-Processing] 짧은 씬 강제 병합
        MIN_CHARS = min_chars_limit
        merged_narrations = []
        for curr in narrations:
            # 공백 제외 글자수
            curr_len = len(_re.sub(r'\s+', '', curr))
            if curr_len < MIN_CHARS:
                # 앞 씬이 있으면 앞 씬에 붙이고, 없으면(첫 씬이면) 그냥 둔다(다음 씬이 와서 붙을 것)
                if merged_narrations:
                    merged_narrations[-1] += " " + curr
                else:
                    merged_narrations.append(curr)
            else:
                # 현재 씬이 25자 이상이라도, 앞 씬이 25자 미만인 상태로 혼자 기다리고 있다면 합침
                if merged_narrations and len(_re.sub(r'\s+', '', merged_narrations[-1])) < MIN_CHARS:
                    merged_narrations[-1] += " " + curr
                else:
                    merged_narrations.append(curr)

        # [v6.4.5] 씬 최대 글자 수 초과 시 강제 분할 fallback (프롬프트 지시 미준수 대비)
        MAX_CHARS = max_chars_limit
        final_narrations = []
        for _n in merged_narrations:
            _n_clean = _re.sub(r'\s+', '', _n)
            if len(_n_clean) > MAX_CHARS:
                # 문장 경계(마침표/물음표/느낌표)로 분할 시도
                _sents = [s.strip() for s in _re.split(r'(?<=[.!?。！？])\s+', _n) if s.strip()]
                if len(_sents) >= 2:
                    # 절반 기준으로 앞/뒤로 나눔
                    _mid = max(1, len(_sents) // 2)
                    final_narrations.append(' '.join(_sents[:_mid]))
                    final_narrations.append(' '.join(_sents[_mid:]))
                    _p1_len = len(_re.sub(r'\s+', '', final_narrations[-2]))
                    _p2_len = len(_re.sub(r'\s+', '', final_narrations[-1]))
                    print(f"[VideoMaker] Step1 씬 초과분할: {len(_n_clean)}자 → {_p1_len}자+{_p2_len}자")
                else:
                    final_narrations.append(_n)  # 분할 불가 → 그대로
            else:
                final_narrations.append(_n)

        narrations = final_narrations
        target_scenes = len(narrations)
        total_narr_no_sp = _re.sub(r'\s+', '', ''.join(narrations))
        total_coverage = len(total_narr_no_sp) / max(1, len(script_no_spaces))
        print(f"[VideoMaker] Step1 최종 완료: {target_scenes}씬, 커버리지 {round(total_coverage*100)}%")



        # ═══ STEP 2: 이미지 프롬프트 생성 ═══
        # [v7.4.4 fix] 이전: 각 나레이션을 f'"{n}"' 로 큰따옴표 래핑.
        # 문제: 나레이션 자체가 `"` 로 시작/끝나면 ""…"" 처럼 따옴표가 겹쳐서
        # Gemini 가 "9. ""…"" → 빈 문자열" 로 해석 → narration 필드가 빈 채로 응답되고
        # 그 결과 빈 나레이션 씬이 두 개 이상 생기면 7607줄 중복 검출에 잘못 걸려서
        # "씬9=씬20" 같은 잘못된 중복 경고가 발생.
        # 해결: 따옴표 래핑 제거. `9. 텍스트` 형식으로만 줘도 줄바꿈+번호로 충분히 분리됨.
        narr_list = '\n'.join([f'{i+1}. {n}' for i, n in enumerate(narrations)])

        # [v2.9.7] [CHAR] 토큰 시스템: 캐릭터 레퍼런스가 있으면 씬 설명에 [CHAR] 토큰 사용
        # [v7.3.9] 이전: EVERY image_prompt 에 [CHAR] 강제 → 배경/개념/타인 씬에도 주인공 등장 부자연
        #          변경: 나레이션이 주인공의 행위·존재·시점을 직접 언급하는 씬에만 [CHAR] 포함 (스토리 중심)
        # [v7.3.11] 근본 리팩터: character_keywords 설명문을 Gemini 에 노출 안 함 (설명 주면서 [CHAR] 쓰라는
        #           모순 지시 제거). Gemini 는 행위·배경만 쓰고, 외모는 이미지 생성기가 [CHAR] 치환 시 주입.
        _has_char_ref = bool(self.params.get('character_ref') or self.params.get('character_image_b64')) if self.params else False
        # [v4.7.6] 캐릭터 적용 범위: 'auto' = AI 가 적절한 씬에만 [CHAR] 삽입(기본),
        # 'all' = 사용자가 일괄 지정 → 모든 씬에 [CHAR] 강제 삽입.
        # Why: 일관성 중시(브이로그·동화·인물 다큐) 사용자는 모든 씬에 주인공이 등장하길 원함.
        #      vs. 다양성 중시(역사·뉴스 해설) 사용자는 배경/타인 묘사 씬에서 주인공이 빠지는 게 자연스러움.
        _char_assign_mode = 'auto'
        if self.params:
            _char_assign_mode = (self.params.get('character_assignment_mode') or 'auto').strip().lower()
            if _char_assign_mode not in ('auto', 'all'):
                _char_assign_mode = 'auto'
        # [Phase1] 캐릭터 역할: 'protagonist' (기본=첨부 캐릭터가 주인공) /
        #                      'companion' (대본의 "당신/너"=주인공=사람, 첨부 캐릭터는 그 옆 펫·동반자)
        # Why: 시청자=주인공('당신' narration) + 첨부 사진=펫(고양이 등) 케이스에서
        #      [CHAR]=주인공 으로 고정 박혀 사람 자리에 동물이 와버리는 사고 방지.
        _char_role = 'protagonist'
        if self.params:
            _char_role = (self.params.get('character_role') or 'protagonist').strip().lower()
            if _char_role not in ('protagonist', 'companion'):
                _char_role = 'protagonist'
        _char_ref_token_section = ''
        if _has_char_ref:
            if _char_assign_mode == 'all':
                # 일괄 모드: 배경 씬에도 주인공 등장하도록 [CHAR] 강제
                _inclusion_rule = """ALL-SCENES INCLUSION RULE (USER REQUESTED):
- Include [CHAR] in EVERY image_prompt — the user wants the main character visible in every scene.
- Even for background/era/abstract narration, frame the shot WITH [CHAR] present
  (e.g. [CHAR] standing in the landscape, [CHAR] observing the era, [CHAR] in the foreground of the abstract scene).
- Choose a natural placement: foreground, observer, silhouette, side-profile, etc., that fits the narration's mood.

✅ Main character's action: "[CHAR] runs through a sunlit park, wide shot, warm lighting"
✅ Background scene with [CHAR]: "[CHAR] stands silently among empty cherry blossom petals drifting through an old palace courtyard at dusk"
✅ Era/abstract: "[CHAR] gazes at a faded historical map spread on a wooden desk, soft candle light"
❌ WRONG (described appearance): "a cream golden retriever runs through a sunlit park"
❌ WRONG (used name): "Danjong runs through the park"
❌ WRONG (omitted [CHAR]): "Empty cherry blossom petals drift through an old palace courtyard at dusk" — must include [CHAR]
"""
            else:
                # AI 자동 모드 (기본): 나레이션이 주인공을 직접 언급하는 씬만 [CHAR] 포함
                _inclusion_rule = """SELECTIVE INCLUSION RULE (IMPORTANT):
- Include [CHAR] in image_prompt ONLY when the Korean narration directly refers to
  the main character's action, presence, inner thoughts, or POV.
- OMIT [CHAR] entirely in scenes that describe:
  • Background, landscape, or setting only (character not present)
  • Other characters' actions (main character not in the frame)
  • Abstract concepts, era/historical context, or pure narrator summary

✅ Main character's action: "[CHAR] runs through a sunlit park, wide shot, warm lighting"
✅ Background only (no character): "Empty cherry blossom petals drift through an old palace courtyard at dusk"
✅ Other character's action: "An elderly queen kneels on the stone floor, weeping in a dim throne room"
❌ WRONG (described appearance): "a cream golden retriever runs through a sunlit park"
❌ WRONG (used name): "Danjong runs through the park"
❌ WRONG (forced [CHAR] into background): "[CHAR] watches as cherry blossoms fall" (when narration never mentions the character)
"""
            # [Phase1] companion 모드 — 사람=주인공('당신'), [CHAR]=옆에 등장하는 펫·동반자
            # Why: "고양이가 당신과 함께 잘 때" 같은 2인칭 narration + 펫 사진 첨부 케이스.
            #      이전엔 [CHAR]=주인공 고정이라 사람이 와야 할 자리에 [CHAR]=고양이가 와버리고
            #      Gemini 가 narration 의 "고양이" 를 또 다른 동물로 추가 → 두 마리 사고.
            # 해법: [CHAR]=narration 속 동물(펫)로 박고, "당신/너"=사람=주인공은
            #      얼굴·전신 안 그리고 손·팔·실루엣·뒷모습·POV 로만 처리. 같은 종 두 번 등장 금지.
            if _char_role == 'companion':
                _role_block = """
═══ COMPANION/PET MODE (CRITICAL — read carefully) ═══
The attached reference image is a SUPPORTING CHARACTER (pet/companion), NOT the protagonist.
The PROTAGONIST is the human implied by the narration's second-person pronouns
(당신/너/우리/we/you/사람들/집사) — they are the VIEWER/READER themselves.

[CHAR] = the SUPPORTING CHARACTER from the reference image (e.g. the pet cat/dog).
The protagonist (human) appears in the frame ONLY through:
  ✅ off-frame hand or arm reaching in (e.g. "a hand gently petting [CHAR]")
  ✅ silhouette or back view (e.g. "silhouette of a person sitting beside [CHAR]")
  ✅ partial body fragments (e.g. "feet under a blanket next to [CHAR]")
  ✅ first-person POV (camera = viewer's eyes, e.g. "POV looking down at [CHAR] on the lap")

🚫 NEVER draw the protagonist's full face or whole body.
🚫 NEVER add a SECOND character of the SAME species as [CHAR].
   If [CHAR] is a cat, the scene must NOT contain "a small cat", "a kitten", "another cat", "two cats", etc.
   The scene contains EXACTLY ONE [CHAR] (the pet from the reference) and at most one off-frame human fragment.
🚫 NEVER name or describe the protagonist's appearance (face/hair/clothing). They are the anonymous viewer.

✅ "A hand gently strokes [CHAR] curled on a cozy bed, warm bedside lamp, intimate POV"
✅ "[CHAR] sleeps on a pillow, silhouette of a person reading a book in the dim background"
✅ "POV from above looking at [CHAR] purring on a lap covered by a soft blanket"
❌ WRONG: "[CHAR] sleeps next to a small kitten" — duplicated species, drop the second cat
❌ WRONG: "[CHAR] cuddles with a young woman in bed" — protagonist face/body shown
❌ WRONG: "[CHAR] and another cat play together" — two same-species

Apply the above whenever the narration uses 2nd-person pronouns or describes the
viewer's interaction with the pet.
"""
            else:
                # protagonist 모드 (기본 — 기존 동작) + 두 마리 같은 종 추가 금지 룰만 보강
                _role_block = """
🚫 ANTI-DUPLICATION RULE (applies always): NEVER add a SECOND character of the SAME species as [CHAR].
   If [CHAR] is a cat, the scene must NOT contain "a small cat", "another cat", "two cats", etc.
   The scene contains EXACTLY ONE [CHAR] (or no character at all in background-only scenes).
🚫 SECOND-PERSON PRONOUNS (당신/너/우리/we/you) refer to the IMPLIED VIEWER (camera POV, off-screen).
   NEVER draw "당신/너" as a separate figure in the frame. For companionship/intimacy use environmental
   cues (an empty pillow next to [CHAR], a hand reaching from off-frame, warm bedside light) instead.
"""
            _char_ref_token_section = f"""
═══ MAIN CHARACTER REFERENCE (CRITICAL) ═══
A photo of the {'SUPPORTING CHARACTER (pet/companion)' if _char_role == 'companion' else 'MAIN CHARACTER'} is provided separately by the user.
Their appearance is handled by the image generator's reference system at render time.
→ Use the LITERAL STRING "[CHAR]" (with square brackets) as placeholder.

🚫 DO NOT describe the character's species, age, breed, clothing, hairstyle, or any physical feature.
🚫 DO NOT write the character's name or title.
✅ Write only WHAT THE CHARACTER IS DOING, WHERE, and the MOOD/LIGHTING.
{_role_block}
{_inclusion_rule}"""

        # [Flow v1.4] Whisk + Flow 모두 Google 콘텐츠 필터 적용 → 동일 안전 규칙 활성화
        _provider_for_safety = (self.params.get('image_provider', 'gemini') if self.params else 'gemini')
        _is_whisk = _provider_for_safety == 'whisk'
        _is_google_filter = _provider_for_safety in ('whisk', 'flow')
        _whisk_person_rule = (
            '\u274c Do NOT use real people\'s names (politicians, celebrities, public figures) in image_prompt\n'
            '   \u2192 Instead describe them generically: "an elderly businessman", "a formally dressed speaker", "a suited executive", etc.\n'
            '   \u2192 Example: Instead of "Donald Trump at a podium" \u2192 "an elderly businessman in a dark suit speaking at a podium"\n'
            '\u274c Do NOT combine political/government context with distinctive physical features (specific hair color+style, specific tie color) — this combination triggers content filters\n'
            '   \u2192 WRONG: "a political figure with golden-blonde hair and red tie at a government podium"\n'
            '   \u2192 CORRECT: "a formally dressed speaker at a podium in a large hall"\n'
            '\u274c Do NOT use specific landmark building names (White House, Pentagon, Kremlin, Capitol, etc.) in image_prompt\n'
            '   \u2192 Instead use generic descriptions: "conference hall", "official building interior", "large formal hall", etc.\n'
        ) if _is_google_filter else ''

        # [\ube0c\ub79c\ub4dc \ucc28\ub2e8] \ubaa8\ub4e0 provider \uc801\uc6a9 (Whisk/Imagen, Gemini Flash Image, Flow, Grok \uc601\uc0c1\ud654 \ubaa8\ub450 \ud2b8\ub808\uc774\ub4dc\ub9c8\ud06c \uac70\ubd80).
        # Why: \uc0ac\uc6a9\uc790 \ub300\ubcf8\uc5d0 "\uc544\ub514\ub2e4\uc2a4 \uc6b4\ub3d9\ud654" \uac00 \uc788\uc73c\uba74 Gemini \uac00 image_prompt \uc5d0 "Adidas sneakers" \uadf8\ub300\ub85c \ubc15\uc544
        #      \uc774\ubbf8\uc9c0 \uc0dd\uc131\uae30 / Grok \uc601\uc0c1\ud654 \ubaa8\ub354\ub808\uc774\uc158 \uac70\ubd80 \ubc1c\uc0dd. \uc0ac\uc804 \ucc28\ub2e8\uc73c\ub85c \ucc98\uc74c\ubd80\ud130 generic \uba85\uc0ac \uc0ac\uc6a9\ud558\uac8c \ud568.
        # \ucc38\uace0: Step2 \uacb0\uacfc\ub294 _sanitize_char_tokens \uc5d0\uc11c \ud55c\ubc88 \ub354 \uc0ac\ud6c4 sanitize (belt+suspenders).
        _brand_rule = (
            '\u274c Do NOT use real brand/company/product names in image_prompt \u2014 trademark policies of all image generators reject these\n'
            '   \u2192 Banned categories: sportswear (Adidas, Nike, Puma), tech products (iPhone, Galaxy, MacBook), cars (Tesla, BMW, Mercedes, Hyundai), beverages (Coca-Cola, Pepsi, Red Bull), food chains (McDonald\'s, Starbucks, KFC), luxury (Louis Vuitton, Gucci, Rolex), aircraft (Boeing, Airbus)\n'
            '   \u2192 Instead use generic descriptions: "athletic sneakers" / "smartphone" / "luxury car" / "soda can" / "coffee shop" / "luxury handbag" / "luxury watch"\n'
            '   \u2192 Example: Instead of "Adidas sneakers on a track" \u2192 "athletic sneakers on a track"\n'
            '   \u2192 Example: Instead of "drinking Starbucks coffee" \u2192 "drinking coffee at a cafe"\n'
            '   \u2192 Example: Instead of "Tesla parked outside" \u2192 "an electric car parked outside"\n'
        )

        # [v7.5.10] 비율(aspect ratio) 기반 구도 강제 룰
        # Why: 기존엔 Gemini Step2 가 비율을 모른 채 image_prompt 를 짜서 9:16 숏폼인데도
        #      "wide shot", "split screen", "panoramic view" 같은 가로 구도 키워드를 자연스럽게 사용.
        #      Flow/Imagen 은 API 가 픽셀 크기 강제해서 모델이 박스 안 알아서 재구도 → 영향 없음.
        #      Grok 은 강제력 약해 프롬프트 그대로 따라감 → 캔버스 9:16 인데 인물이 누워있는/위에서 본 결과.
        # 해법: Gemini 한테 비율 알리고 비율 친화 구도 키워드만 쓰게 강제 + 반대 비율 키워드 explicit 금지.
        if ratio == '9:16':
            _aspect_composition_rule = (
                '\n═══ ASPECT RATIO (9:16 VERTICAL SHORTFORM) ═══\n'
                '⚠️ Target canvas is VERTICAL 9:16 (tall portrait, mobile shortform). '
                'Compose every scene to fit naturally in a TALL VERTICAL frame.\n'
                '✅ USE: close-up, medium close-up, portrait framing, single-subject focus, '
                'eye-level or slight low-angle shots of standing/sitting characters facing the camera, '
                'vertical stacking '
                '(e.g. "character in foreground, building rising behind them"), tight cropping on subject.\n'
                '🚫 ABSOLUTELY FORBIDDEN — HORIZONTAL layout keywords: '
                '"wide shot", "extreme wide shot", "panoramic view", "panorama", "split screen", '
                '"side-by-side", "horizontal layout", "letterbox", "cinematic widescreen", "landscape view", '
                '"establishing wide", "two-shot side by side".\n'
                # [v7.6.0] 시선/카메라 위치 트리거 추가 차단.
                # Why: 이전 룰은 명시적 가로 키워드만 막아서 "looking upwards", "looking down at" 같은
                #      시선 표현이 통과 → 모델이 top-down/bird-eye POV 로 해석 → 9:16 안에서 인물 누운 듯.
                #      (실제 사고: "looking upwards" → 카메라 위에서 내려다보기 → 인물 lying down)
                # 해법: 시선 방향 표현을 카메라 위치 표현으로 오해하지 않도록 explicit 금지.
                '🚫 ALSO FORBIDDEN — CAMERA-ANGLE / GAZE keywords that cause top-down or rotated framing: '
                '"looking up", "looking upwards", "looking down", "gazing upward", "gazing downward", '
                '"from above", "from below", "bird\'s eye view", "top-down view", "overhead shot", '
                '"high angle", "ceiling view", "ground view", "worm\'s eye view".\n'
                '✅ For emotional gaze, use facial expression words instead of gaze-direction camera words: '
                '"surprised wide-eyed expression", "stunned face", "concerned eyes", "tearful eyes", '
                '"determined gaze toward camera", "anxious expression facing forward".\n'
                'If the narration suggests a horizontally-spread scene (trading floor, crowd, multiple monitors, '
                'split comparison) OR a tilted POV (looking up at the sky, looking down at object), '
                'reframe it vertically: focus on one subject up close at EYE-LEVEL with the camera in front, '
                'or stack elements vertically, or use a tall-frame establishing shot.\n'
                '✅ Example transformation: "wide shot of trading floor with rows of monitors" → '
                '"a worried trader in foreground watching a tall stack of red-glowing monitors above his desk, medium close-up at eye level"\n'
                '✅ Example transformation: "a person looking upwards in shock" → '
                '"a person with shocked wide-eyed expression facing the camera at eye level, head tilted slightly back, medium close-up"\n'
                '✅ Example transformation: "split screen showing graph on left and hands exchanging money on right" → '
                '"a steep rising graph on a screen above, hands exchanging dollar bills below it, vertical composition, medium shot at eye level"\n'
            )
        elif ratio == '16:9':
            _aspect_composition_rule = (
                '\n═══ ASPECT RATIO (16:9 HORIZONTAL LONGFORM) ═══\n'
                '⚠️ Target canvas is HORIZONTAL 16:9 (wide cinematic frame). '
                'Use cinematic wide framing where appropriate.\n'
                '✅ USE: wide shot, establishing shot, two-shot, cinematic landscape, panoramic view, '
                'horizontal layouts, environmental context.\n'
                '🚫 AVOID: narrow vertical compositions, tall stacks, portrait-only framing.\n'
            )
        elif ratio == '1:1':
            _aspect_composition_rule = (
                '\n═══ ASPECT RATIO (1:1 SQUARE) ═══\n'
                '⚠️ Target canvas is SQUARE 1:1. Use balanced centered composition.\n'
                '✅ USE: medium shot, centered subject, balanced framing, symmetrical composition.\n'
                '🚫 AVOID: extreme wide panoramic OR tall vertical stacking — both break square balance.\n'
            )
        else:
            _aspect_composition_rule = ''

        # Whisk용: 짧고 구체적인 프롬프트 포맷 규칙
        _whisk_format_rule = (
            '\n═══ WHISK/IMAGEN3 FORMAT (CRITICAL) ═══\n'
            '⚠️ EACH image_prompt MUST be UNDER 50 WORDS. Shorter is better. Long prompts WILL FAIL.\n'
            '⚠️ Describe ONE single frozen moment only. No sequences or transitions.\n'
            '⚠️ Be purely CONCRETE and VISUAL — only things a camera can capture.\n'
            '⚠️ NO abstract concepts, metaphors, symbolism, or emotional narration.\n'
            '⚠️ DO NOT include art style keywords in image_prompt (appended automatically).\n'
            '⚠️ DO NOT include "no text" instructions (handled separately).\n'
            '⚠️ Structure: [Subject] + [Action/Pose] + [Setting] + [Camera] + [Lighting]\n'
            '⚠️ Example good prompt: "A chubby white hamster with glasses sitting at a desk, looking worried, cozy room, medium shot, warm lighting"\n'
            '⚠️ Example bad prompt (TOO LONG/ABSTRACT): "A hamster symbolizing the struggles of modern life watches as colorful threads representing decades of misunderstanding intertwine and form a complex knot of yarn-like strands that grows larger"\n'
        ) if _is_whisk else ''

        system_instruction = f"""
[현재 날짜: {_today_str} (KST)]
[중요: 스크립트의 사실관계를 그대로 신뢰하세요.]
{_char_ref_token_section}
You are an expert AI video director. For each numbered Korean narration segment below, create ONE cinematic English image_prompt.

═══ CHARACTER CONSISTENCY (CRITICAL) ═══
- Define each character's appearance ONCE in "character_descriptions"
- Reference the EXACT same description in EVERY scene with that character
- For historical figures: use period-accurate appearance and attire
{_aspect_composition_rule}{_whisk_format_rule}
═══ IMAGE PROMPT RULES ═══
✅ First write "visual_direction" in the same language as the narration: what should be visually shown for this narration? Be specific about subject, location, action, and mood.
✅ Then write "image_prompt" in English based on that visual_direction
✅ WHO + DOING WHAT + WHERE + EMOTION + camera angle + lighting
✅ Match the image to what the Korean narration describes — no random or unrelated visuals
✅ Cinematic, specific, filmable (like a storyboard frame)
{"✅ Keep image_prompt UNDER 50 words — short, concrete, visual only" if _is_whisk else f"✅ Apply art style: '{style_keywords}'"}
✅ Logical visual continuity between consecutive scenes
❌ No text/letters/numbers in the image
❌ No abstract or metaphorical imagery
❌ No vague descriptions ("beautiful scene", "dramatic atmosphere")
{_whisk_person_rule}{_brand_rule}

═══ OUTPUT FORMAT ═══
Return ONLY valid JSON:
{{
  "character_descriptions": {{
    "character_name": "detailed appearance for consistency"
  }},
  "scenes": [
    {{
      "scene_number": 1,
      "narration": "(exact same Korean text as input segment)",
      "visual_direction": "What to show visually in this scene: specific location, subject, action, and mood (in the same language as the narration)",
      "image_prompt": "{'short concrete English visual, UNDER 50 words' if _is_whisk else f'cinematic English visual description based on visual_direction, {style_keywords}'}"
    }}
  ],
  "thumbnail_prompt": "Thumbnail: the MOST dramatic/surprising moment. Main character with exact appearance from character_descriptions. Cinematic close-up or medium shot.{' UNDER 50 words.' if _is_whisk else f' {style_keywords}.'} NO text in image."
}}
"""

        # [v7.4.4] response_schema 도입: image_prompt 가 가끔 dict 로 오던 사고 원천 차단.
        # → Whisk/Gemini Flash 에 string 만 도달하도록 Gemini 응답 자체에서 타입 강제.
        # 기존엔 프롬프트에 "JSON으로 줘" 부탁만 했으나 확률적으로 image_prompt 자리에 객체를
        # 박는 응답이 나와서 _ensure_english_prompt 의 re.search 가 dict 받고 터졌음.
        _scene_item_schema = {
            "type": "OBJECT",
            "properties": {
                "scene_number":     {"type": "INTEGER"},
                "narration":        {"type": "STRING"},
                "visual_direction": {"type": "STRING"},
                "image_prompt":     {"type": "STRING"},  # 핵심: dict 금지
            },
            "required": ["scene_number", "narration", "image_prompt"],
        }
        _response_schema = {
            "type": "OBJECT",
            "properties": {
                "scenes": {"type": "ARRAY", "items": _scene_item_schema},
                "thumbnail_prompt": {"type": "STRING"},
            },
            "required": ["scenes"],
        }
        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            response_mime_type="application/json",
            response_schema=_response_schema,
            max_output_tokens=65536,
            temperature=0.7,
        )
        contents = [
            types.Content(role="user", parts=[types.Part.from_text(
                text=f"Generate image prompts for these {target_scenes} narration segments (video ratio: {ratio}):\n\n{narr_list}"
            )])
        ]
        
        # [v7.3.0] 503 high-demand 발생 시 자동 fallback (3단계 체인)
        models_to_try = ['gemini-2.5-flash', 'gemini-2.5-pro', 'gemini-3.1-pro-preview']
        max_retries = 2
        last_error = None
        
        # [v7.6.3] streaming 진행률 표시용 정규식 (모든 model/attempt 에서 재사용)
        # Why: Step2 가 81 씬 같은 대량 응답에서 30~60s 소요 → 사용자 입장에선 깜깜이.
        #      streaming 으로 받으면서 "scene_number" 토큰을 카운트하면 N/total 표시 가능.
        # Safety: streaming 자체가 raise 하면 같은 try 안에서 non-streaming 으로 폴백 →
        #         worst case = 기존 동작과 동일.
        _scene_count_re = _re.compile(r'"scene_number"\s*:\s*\d+')

        for model_name in models_to_try:
            print(f"[VideoMaker] Step2 이미지프롬프트: {model_name} 시도 중...")

            for attempt in range(max_retries + 1):
                response = None
                try:
                    # [v7.6.3] streaming 시도 → 실패 시 non-streaming 폴백
                    raw_text = ""
                    _stream_ok = False
                    try:
                        _stream_iter = client.models.generate_content_stream(
                            model=model_name,
                            contents=contents,
                            config=config,
                        )
                        _last_count = -1
                        for _chunk in _stream_iter:
                            _t = getattr(_chunk, 'text', None) or ''
                            if not _t:
                                continue
                            raw_text += _t
                            _curr_count = len(_scene_count_re.findall(raw_text))
                            if _curr_count != _last_count:
                                _last_count = _curr_count
                                try:
                                    self.status['scene_split_count'] = _curr_count
                                    self.status['scene_split_total'] = target_scenes
                                    self.status['message'] = f"씬 분리 중... ({_curr_count}/{target_scenes})"
                                except Exception:
                                    pass
                        _stream_ok = True
                        print(f"[VideoMaker] Step2 streaming 완료 ({model_name}, {_last_count}/{target_scenes} 카운트)")
                    except Exception as _stream_err:
                        # streaming 실패 → 기존 non-streaming 으로 폴백 (worst case = 기존 동작)
                        print(f"[VideoMaker] Step2 streaming 실패, non-streaming 폴백: {_stream_err}")
                        response = client.models.generate_content(
                            model=model_name,
                            contents=contents,
                            config=config
                        )

                    raw_text = (raw_text.strip() if _stream_ok
                                else (response.text.strip() if (response and response.text) else ""))
                    if raw_text.startswith("```"):
                        lines2 = raw_text.split('\n')
                        if lines2[0].startswith("```"):
                            lines2 = lines2[1:]
                        if lines2 and lines2[-1].strip() == "```":
                            lines2 = lines2[:-1]
                        raw_text = '\n'.join(lines2).strip()
                    
                    if not raw_text:
                        raise ValueError("Gemini returned empty response")

                    # JSON 파싱 (잘린 응답 자동 수리 시도)
                    try:
                        result = json.loads(raw_text)
                    except json.JSONDecodeError:
                        _repaired = None
                        for _suffix in [']}', '}}', ']}}', '"}]}', '"}]}}', '"]}}}']:
                            try:
                                _repaired = json.loads(raw_text + _suffix)
                                print(f"[VideoMaker] Step2 JSON repair 성공 (suffix='{_suffix}')")
                                break
                            except Exception:
                                pass
                        if _repaired is not None:
                            result = _repaired
                        else:
                            raise
                    if isinstance(result, dict):
                        scenes = result.get("scenes", [])
                        thumbnail_prompt = result.get("thumbnail_prompt", "")
                        if not isinstance(scenes, list):
                            raise ValueError("scenes field is not a list")
                        if scenes and thumbnail_prompt:
                            scenes[0]["_thumbnail_prompt"] = thumbnail_prompt
                        # [v7.4.4 fix] 빈 narration 자동 복구.
                        # Why: 입력 포맷 외에도 Gemini 가 어쩌다 narration 을 빈 문자열로
                        #      뱉을 수 있고 (특히 따옴표·특수문자 포함 문장), 빈 나레이션이
                        #      두 개 이상이면 중복 검출이 잘못 걸려 사용자에게 가짜 경고가 뜸.
                        # How: scene_number(1-based) 우선, 없으면 index 로 STEP1 final_narrations
                        #      에서 원본을 가져와 채움. STEP1 결과는 이미 최종 분할된 정답.
                        for _i, _sc in enumerate(scenes):
                            if not isinstance(_sc, dict):
                                continue
                            _curr = (_sc.get('narration') or '').strip()
                            if _curr:
                                continue
                            _sn = _sc.get('scene_number')
                            _src_idx = (_sn - 1) if isinstance(_sn, int) and _sn >= 1 else _i
                            if 0 <= _src_idx < len(narrations) and narrations[_src_idx]:
                                _sc['narration'] = narrations[_src_idx]
                                print(f"[VideoMaker] Step2 빈 narration 복구: 씬 {_sn or (_i+1)} ← STEP1 원본")
                        scenes = self._dedup_scenes(scenes)
                        # [v7.3.12] Step2 초안 이미지 프롬프트에서 Gemini 가 [CHAR] 주변에 설명을 붙이거나
                        #           이름·설명을 echo 한 경우 정리 (ex: "A young king [CHAR]" → "[CHAR]")
                        scenes = self._sanitize_char_tokens(scenes)
                        print(f"[VideoMaker] Step2 완료 ({model_name}, 시도 {attempt+1}, {len(scenes)}씬)")
                        return scenes
                    elif isinstance(result, list):
                        # [v7.4.4 fix] dict 응답과 동일하게 빈 narration 복구 (위 주석 참조)
                        for _i, _sc in enumerate(result):
                            if not isinstance(_sc, dict):
                                continue
                            _curr = (_sc.get('narration') or '').strip()
                            if _curr:
                                continue
                            _sn = _sc.get('scene_number')
                            _src_idx = (_sn - 1) if isinstance(_sn, int) and _sn >= 1 else _i
                            if 0 <= _src_idx < len(narrations) and narrations[_src_idx]:
                                _sc['narration'] = narrations[_src_idx]
                                print(f"[VideoMaker] Step2 빈 narration 복구: 씬 {_sn or (_i+1)} ← STEP1 원본")
                        result = self._dedup_scenes(result)
                        result = self._sanitize_char_tokens(result)
                        print(f"[VideoMaker] Step2 완료 ({model_name}, list 형식)")
                        return result
                    else:
                        raise ValueError("JSON result is not a valid format")
                except (json.JSONDecodeError, ValueError, Exception) as e:
                    last_error = e
                    print(f"[VideoMaker ERROR] Step2 {model_name} 시도 {attempt+1}/{max_retries+1} 실패: {e}")
                    # [v7.6.3] streaming 사용 시 response 가 None → 누적된 raw_text 로 로그
                    if response is not None and hasattr(response, 'text'):
                        print(f"[VideoMaker ERROR] Raw (first 500): {(response.text or '')[:500]}")
                    elif raw_text:
                        print(f"[VideoMaker ERROR] Raw stream (first 500): {raw_text[:500]}")
                    if attempt < max_retries:
                        import time as _time
                        _time.sleep(3)
                        continue
            
            error_str = str(last_error) if last_error else ""
            if '503' in error_str or 'UNAVAILABLE' in error_str or 'overloaded' in error_str.lower():
                print(f"[VideoMaker] Step2 {model_name} 서버 과부하. 다음 모델로...")
                continue
            else:
                break
        
        # ── 사용자 친화적 에러 메시지 분류 ──────────────────────────────
        error_str = str(last_error) if last_error else ""
        if '429' in error_str or 'RESOURCE_EXHAUSTED' in error_str or 'quota' in error_str.lower():
            raise Exception(
                "Gemini API 무료 할당량이 초과됐습니다.\n\n"
                "해결 방법:\n"
                "① aistudio.google.com 에서 새 API 키를 발급받아 등록하세요 (매일 무료 리셋)\n"
                "② 또는 Google Cloud 콘솔에서 결제를 활성화하면 계속 사용 가능합니다"
            )
        elif '401' in error_str or 'API_KEY_INVALID' in error_str or ('invalid' in error_str.lower() and 'key' in error_str.lower()):
            raise Exception(
                "Gemini API 키가 유효하지 않습니다.\n\n"
                "해결 방법: aistudio.google.com 에서 API 키를 재발급받아 앱에 다시 등록하세요."
            )
        elif '503' in error_str or 'UNAVAILABLE' in error_str or 'overloaded' in error_str.lower():
            raise Exception(
                "Gemini 서버가 현재 과부하 상태입니다.\n\n"
                "잠시 후 (1~2분) 다시 시도해주세요."
            )
        else:
            raise Exception(
                f"Gemini AI 생성에 실패했습니다.\n\n"
                f"원인: {error_str[:200] if error_str else '알 수 없음'}"
            )




    def _map_tts_to_scenes(self, scenes, tts_script):
        """tts_script를 씬별 narration 단어 수 비례로 분할해 tts_narration 필드 추가.
        글자수 비례 대신 단어수 비례를 사용: Polly Korean은 단어:speech mark = 1:1이므로
        단어 경계에서 정확히 잘리고 경계 오류가 없음.
        동시에 원본 단어 ↔ 교정본 단어 순서 매핑(word_map)을 저장해
        나중에 _fwords 타이밍을 원본 텍스트에 정확히 대응시킬 수 있게 한다."""
        if not tts_script or not scenes:
            return scenes
        tts_words = tts_script.split()
        n_tts = len(tts_words)
        orig_wc_list = [len(sc.get('narration', '').split()) for sc in scenes]
        n_orig_total = sum(orig_wc_list)
        if n_orig_total == 0 or n_tts == 0:
            return scenes
        tts_wi = 0
        cum_orig = 0
        for i, sc in enumerate(scenes):
            if i == len(scenes) - 1:
                sc['tts_narration'] = ' '.join(tts_words[tts_wi:])
            else:
                cum_orig += orig_wc_list[i]
                next_wi = round(cum_orig * n_tts / n_orig_total)
                next_wi = max(tts_wi + 1, min(next_wi, n_tts - (len(scenes) - 1 - i)))
                sc['tts_narration'] = ' '.join(tts_words[tts_wi:next_wi])
                tts_wi = next_wi

            # 원본 단어 ↔ 교정본 단어 diff 기반 매핑 저장
            # equal 구간: tts_idx 직접 사용 (exact=True), 변경 구간만 근사 (exact=False)
            import difflib as _dl
            _orig_words = sc.get('narration', '').split()
            _tts_words  = sc['tts_narration'].split()
            _n_tts = max(len(_tts_words), 1)
            _word_map = [None] * len(_orig_words)
            _matcher = _dl.SequenceMatcher(None, _orig_words, _tts_words, autojunk=False)
            for _tag, _i1, _i2, _j1, _j2 in _matcher.get_opcodes():
                if _tag == 'equal':
                    # 동일 단어: tts_idx 직접 사용 (비율 계산 불필요)
                    for _oi, _ti in zip(range(_i1, _i2), range(_j1, _j2)):
                        _word_map[_oi] = {'orig': _orig_words[_oi], 'tts_idx': _ti, 'exact': True}
                elif _tag in ('replace', 'delete'):
                    # 변경/삭제 구간만 근사 매핑
                    _seg_tts = max(_j2 - _j1, 1)
                    for _oi in range(_i1, _i2):
                        _ti = _j1 + min(round((_oi - _i1) / max(_i2 - _i1, 1) * _seg_tts), _seg_tts - 1)
                        _word_map[_oi] = {'orig': _orig_words[_oi], 'tts_idx': min(_ti, _n_tts - 1), 'exact': False}
            # None 잔여 처리 (insert 구간 앞뒤)
            for _oi in range(len(_orig_words)):
                if _word_map[_oi] is None:
                    _word_map[_oi] = {'orig': _orig_words[_oi], 'tts_idx': min(_oi, _n_tts - 1), 'exact': False}
            sc['_word_map'] = _word_map

        return scenes

    # [v7.3.12] 공통 [CHAR] 토큰 정리 상수 — Step2 초안·재생성 양쪽에서 동일 규칙 적용
    _CHAR_NOUNS = (
        r'king|queen|prince|princess|emperor|empress|lord|lady|noble|'
        r'boy|girl|man|woman|child|youth|elder|'
        r'warrior|knight|soldier|samurai|ninja|monk|priest|priestess|shaman|witch|wizard|mage|sorcerer|'
        r'character|protagonist|hero|heroine|figure|person|'
        r'detective|doctor|student|teacher|artist|musician|traveler|wanderer|merchant|scholar|'
        r'prisoner|slave|servant|maid|official|magistrate|minister|'
        r'dog|cat|hamster|rabbit|bear|wolf|fox|lion|tiger|dragon|creature'
    )

    # [브랜드 차단] 트레이드마크/브랜드명 sanitize 패턴.
    # Why: Whisk(Imagen), Gemini Flash Image, Flow, Grok 모두 트레이드마크 정책으로
    #      브랜드명 들어간 프롬프트 거부함. 사용자 대본에 "아디다스 운동화" 가 있으면
    #      Gemini 가 image_prompt 에 "Adidas sneakers" 그대로 박아 모더레이션 거부 발생.
    # How: _sanitize_brand_names() 가 _sanitize_char_tokens 안에서 모든 씬에 일괄 적용 →
    #      다운스트림 (이미지 생성·Grok 영상화·Flow·Whisk 재시도) 전부 깨끗한 프롬프트로 동작.
    # IGNORECASE 적용: "ADIDAS"/"adidas" 도 동일 매칭.
    # Apple 은 과일과 충돌해 단독 매칭 제외 (제품명 iPhone/iPad/MacBook/AirPods 만 처리).
    _BRAND_SUBS = [
        # 스포츠/운동복
        (r'\b(?:Adidas|Nike|Puma|Reebok|New Balance|Under Armour|Asics|Fila)\b', 'athletic brand'),
        (r'\b(?:Converse|Vans)\b', 'sneaker brand'),
        # 테크 (Apple 단독은 fruit 와 충돌하므로 제품명만 처리)
        (r'\b(?:iPhone|iPad|MacBook|AirPods|iMac|Apple Watch)\b', 'smartphone'),
        (r'\b(?:Samsung Galaxy|Galaxy Note|Galaxy S\d+|Galaxy Z|Samsung)\b', 'smartphone'),
        (r'\b(?:Google Pixel|Pixel \d+)\b', 'smartphone'),
        (r'\b(?:Microsoft|Windows|Surface|Xbox)\b', 'tech brand'),
        (r'\b(?:PlayStation|PS\d+)\b', 'game console'),
        (r'\b(?:Huawei|Xiaomi|Oppo|Vivo)\b', 'smartphone'),
        # 자동차
        (r'\b(?:Tesla|BMW|Mercedes(?:[- ]Benz)?|Audi|Porsche|Ferrari|Lamborghini|Bentley|Rolls[- ]Royce|Maserati)\b', 'luxury car'),
        (r'\b(?:Hyundai|Kia|Toyota|Honda|Nissan|Ford|Chevrolet|Volkswagen|Volvo|Mazda|Subaru)\b', 'car'),
        # 음료
        (r'\b(?:Coca[- ]?Cola|Coke|Pepsi|Sprite|Fanta|Dr Pepper|Mountain Dew)\b', 'soda'),
        (r'\b(?:Red Bull|Monster Energy)\b', 'energy drink'),
        # 패스트푸드/카페
        (r"\bMcDonald['’]?s?\b", 'fast food chain'),
        (r"\b(?:Burger King|KFC|Subway|Wendy['’]?s|Chick[- ]fil[- ]A|Taco Bell|Five Guys|Shake Shack)\b", 'fast food chain'),
        (r"\b(?:Starbucks|Tim Hortons|Costa Coffee)\b", 'coffee shop'),
        (r"\bDunkin(?:['’]?\s*(?:Donuts)?)?\b", 'coffee shop'),
        (r"\b(?:Pizza Hut|Domino['’]?s|Papa John['’]?s)\b", 'pizza chain'),
        # 럭셔리
        (r'\b(?:Louis Vuitton|Gucci|Chanel|Prada|Hermes|Dior|Versace|Burberry|Fendi|Balenciaga|Yves Saint Laurent|YSL)\b', 'luxury fashion brand'),
        (r'\b(?:Rolex|Omega|Cartier|Patek Philippe|Tag Heuer)\b', 'luxury watch'),
        # 항공기 제조사
        (r'\b(?:Boeing|Airbus)\b', 'aircraft manufacturer'),
        # 한글 안전망 — _ensure_english_prompt 미경유 경로 또는 영어 변환 누락 케이스
        (r'아디다스|나이키|푸마|리복|뉴발란스', '운동 브랜드'),
        (r'아이폰|애플|갤럭시|삼성|샤오미|화웨이', '스마트폰'),
        (r'테슬라|벤츠|비엠더블유|포르쉐|페라리|람보르기니|아우디', '고급차'),
        (r'현대\s*자동차|기아\s*자동차|토요타|혼다|닛산|폭스바겐', '자동차'),
        (r'코카\s*콜라|코카[- ]?콜라|펩시|스프라이트', '탄산음료'),
        (r'맥도날드|버거킹|스타벅스|케이에프씨|서브웨이', '프랜차이즈'),
        (r'루이비통|구찌|샤넬|프라다|에르메스|롤렉스|디올|버버리', '명품 브랜드'),
    ]

    @staticmethod
    def _coerce_str(v):
        """[v7.4.4] 프롬프트 자리에 dict/None 등 비문자열이 들어와도 안전하게 string으로 강제.
        Why: Gemini 시나리오 응답이 가끔 image_prompt 를 객체로 뱉어 _ensure_english_prompt
             내부 re.search 가 dict 받고 'expected string or bytes-like object, got dict'
             로 터지던 사고를 원천 차단. response_schema 가 막더라도, 구버전 progress.json
             복원·외부 경로(편집기 재생성 등)에서 들어오는 케이스까지 잡는 안전망.
        How to apply: 이미지 프롬프트·키워드·additional_prompt 등 사용자 입력을
                      처음으로 문자열 연산(str concat / re.search) 하기 직전에 통과시킬 것.
        """
        if isinstance(v, str):
            return v
        if v is None:
            return ''
        if isinstance(v, dict):
            # AI 가 {"description": "..."} / {"text": "..."} 같이 객체로 뱉는 케이스 우선 추출
            for _k in ('description', 'text', 'prompt', 'value', 'content'):
                _val = v.get(_k)
                if isinstance(_val, str) and _val:
                    return _val
            try:
                import json as _json
                return _json.dumps(v, ensure_ascii=False)
            except Exception:
                return str(v)
        if isinstance(v, (list, tuple)):
            return ', '.join(str(_x) for _x in v if _x)
        return str(v)

    @classmethod
    def _sanitize_brand_names(cls, text):
        """[브랜드 차단] 프롬프트에서 브랜드/상표명을 일반 명사로 치환.
        Why: Whisk/Imagen, Gemini Flash Image, Flow, Grok 모두 트레이드마크 정책으로
             브랜드명 들어간 프롬프트 거부. 사전·사후 모두 적용 시 거부율 ↓.
        How to apply: _sanitize_char_tokens 안에서 모든 씬 image_prompt 에 호출.
                      입력이 string 이 아니거나 빈 값이면 그대로 반환 (방어).
        """
        if not isinstance(text, str) or not text:
            return text
        import re as _re_b
        out = text
        for _pat, _rep in cls._BRAND_SUBS:
            out = _re_b.sub(_pat, _rep, out, flags=_re_b.IGNORECASE)
        # 다중 치환 후 공백 정리
        out = _re_b.sub(r'\s+', ' ', out).strip()
        return out

    def _sanitize_char_tokens(self, scenes):
        """[v7.3.12] Gemini 가 [CHAR] 규약을 완벽하게 안 따를 때 이미지 프롬프트를 정리.
        정리 항목:
          (A) [CHAR] 가 있는 경우: 앞뒤 설명("A young king [CHAR]", "[CHAR] in royal robes") 제거
          (B) [CHAR] 가 없는데 화자·설정상 주인공 씬인 경우: 주어 패턴을 [CHAR] 로 치환 (안전망)
        관심사 분리 원칙: Gemini 결과에 잔존한 외모·이름 설명은 Whisk/Grok 등에서
        char_keywords 와 충돌하니 여기서 제거 → 이미지 생성기가 레퍼런스 이미지로만 외모 결정.
        """
        if not scenes:
            return scenes
        import re as _re_sc
        _pre_desc_pattern = _re_sc.compile(
            r'(?:(?:^|(?<=[\.\n\s]))(?:A|An|The)\s+(?:[\w\-]+\s+){0,4}(?:' + self._CHAR_NOUNS + r')\s+)(?=\[CHAR\])',
            _re_sc.IGNORECASE,
        )
        _post_modifier_pattern = _re_sc.compile(
            r'\[CHAR\]\s+(?:in|wearing|clad\s+in|dressed\s+in|with)\s+[^,.]+?'
            r'(?=\s*(?:,|\.|$|\s+(?:sitting|standing|walking|running|sits|stands|walks|runs|looks|looking|gazes|gazing|holds|holding|kneels|kneeling|lies|lying|watches|watching|speaks|speaking)\b))',
            _re_sc.IGNORECASE,
        )
        for sc in scenes:
            # [v7.4.4] image_prompt 가 dict/리스트로 들어와도 여기서 문자열로 정규화하여
            # 이후 모든 경로(progress.json 저장, 이미지 생성기 재호출 등) 안전 보장.
            _p = self._coerce_str(sc.get('image_prompt', ''))
            if not _p:
                continue
            if '[CHAR]' in _p:
                _p = _pre_desc_pattern.sub('', _p)
                _p = _post_modifier_pattern.sub('[CHAR]', _p)
            # 중복 [CHAR] / 공백 정리
            _p = _re_sc.sub(r'(\[CHAR\]\s*[\-—,]?\s*){2,}', '[CHAR] ', _p)
            _p = _re_sc.sub(r'\s+', ' ', _p).strip(' ,.-')
            # [브랜드 차단] Step2 결과 chokepoint — 모든 provider (Whisk/Gemini Flash Image/Flow/Grok 영상화)
            # 다운스트림이 이 sc['image_prompt'] 만 읽으므로 여기서 한번만 sanitize 하면 전부 안전.
            _p = self._sanitize_brand_names(_p)
            sc['image_prompt'] = _p
        return scenes

    def _dedup_scenes(self, scenes):
        """Remove ALL scenes with duplicate narrations and re-index scene_numbers.
        Handles consecutive (S1=S2), non-consecutive (S1=S5), and any other duplication patterns.
        For duplicates, keeps the LAST occurrence's image_prompt (usually most specific)."""
        if not scenes or len(scenes) <= 1:
            return scenes
        
        original_count = len(scenes)
        
        # Pass 1: Merge consecutive duplicates (most common case from Gemini)
        merged = [scenes[0]]
        for sc in scenes[1:]:
            prev_narr = (merged[-1].get('narration', '') or '').strip()
            curr_narr = (sc.get('narration', '') or '').strip()
            if prev_narr and curr_narr and prev_narr == curr_narr:
                # Same narration → keep the later image_prompt
                merged[-1]['image_prompt'] = sc.get('image_prompt', merged[-1].get('image_prompt', ''))
            else:
                merged.append(sc)
        
        # Pass 2: Remove non-consecutive duplicates (e.g., S1=S7)
        seen_narrations = set()
        deduped = []
        for sc in merged:
            narr = (sc.get('narration', '') or '').strip()
            if not narr:
                deduped.append(sc)  # Keep scenes without narration
                continue
            if narr in seen_narrations:
                print(f"[VideoMaker] ⚠️ Dedup (non-consecutive): removed duplicate narration: {narr[:40]}...")
                continue
            seen_narrations.add(narr)
            deduped.append(sc)
        
        # Pass 3: Re-index scene_numbers sequentially (1, 2, 3, ...)
        # This prevents file naming conflicts (e.g., two scenes both try to write scene_3.mp3)
        for i, sc in enumerate(deduped):
            sc['scene_number'] = i + 1
        
        removed = original_count - len(deduped)
        if removed > 0:
            print(f"[VideoMaker] 🔧 Dedup complete: {original_count} scenes → {len(deduped)} scenes (removed {removed} duplicates)")
            for i, sc in enumerate(deduped):
                print(f"  Scene {i+1}: {(sc.get('narration','') or '')[:40]}...")
        
        return deduped

    def _synthesize_audio_scenes(self, scenes, voice_type, output_dir):
        """Routes TTS based on tts_provider param."""
        tts_provider = self.params.get('tts_provider', 'aws_polly') if self.params else 'aws_polly'

        # [v6.6.8] aws_polly 키 미설정 시 명확한 오류 안내 (자동 전환 없음)
        if tts_provider == 'aws_polly':
            access_key = (self.params or {}).get('aws_polly_access_key', '') or os.getenv('AWS_POLLY_ACCESS_KEY', '')
            secret_key = (self.params or {}).get('aws_polly_secret_key', '') or os.getenv('AWS_POLLY_SECRET_KEY', '')
            if not access_key or not secret_key:
                raise Exception(
                    "AWS Polly 키가 전달되지 않았습니다.\n"
                    "앱을 완전히 종료 후 재시작해 주세요.\n"
                    "재시작 후에도 동일한 오류가 발생하면 네트워크 연결을 확인하거나 고객센터에 문의하세요."
                )

        if tts_provider == 'elevenlabs' or (voice_type and voice_type.startswith('el_')):
            return self._synthesize_audio_elevenlabs(scenes, voice_type, output_dir)
        else:  # aws_polly (default)
            return self._synthesize_audio_aws_polly(scenes, voice_type, output_dir)
    
    def _synthesize_audio_elevenlabs(self, scenes, voice_type, output_dir):
        """ElevenLabs TTS: generates full narration via ElevenLabs API → Whisper alignment → splits.
        Same pipeline structure as OpenAI TTS for consistency."""
        import requests as _el_req
        _vm_log(f"ElevenLabs TTS 시작: {len(scenes)}씬, voice={voice_type}", 'INFO')

        # Voice ID mapping (strip 'el_' prefix)
        voice_id = voice_type.replace('el_', '') if voice_type and voice_type.startswith('el_') else 'nPczCjzI2devNBz1zQrb'

        # Get ElevenLabs API key
        el_api_key = self.params.get('elevenlabs_api_key', '') if self.params else ''
        if not el_api_key:
            el_api_key = os.getenv('ELEVENLABS_API_KEY', '')
        if not el_api_key:
            _vm_log('ElevenLabs API 키 없음 → 예외 발생', 'ERROR')
            raise Exception("ElevenLabs API 키가 설정되지 않았습니다. 설정 페이지에서 API 키를 입력해주세요.")

        tts_speed = float(self.params.get('tts_speed', 1.0))
        
        ffmpeg_bin = self._get_ffmpeg_bin()
        
        # Step 1: Collect all narrations
        narration_entries = []

        # 교정본 → 원본 대본 순으로 그대로 full_text 사용 (씬 분할/재조합 없음)
        _tts_script = ((self.params or {}).get('tts_script') or '').strip()
        _orig_script = ((self.params or {}).get('script') or '').strip()
        full_text = _tts_script or _orig_script
        if not full_text:
            return scenes

        for i, scene in enumerate(scenes):
            tts_narr = (scene.get('tts_narration') or scene.get('narration') or '').strip()
            if tts_narr:
                narration_entries.append({
                    'scene_idx': i, 'scene_number': scene.get('scene_number', i + 1),
                    'narration': tts_narr, 'char_start': 0, 'char_end': len(full_text),
                })
        print(f"[ElevenLabs TTS] full_text {len(full_text)}자 ({'교정본' if _tts_script else '원본'}), {len(narration_entries)}씬")

        if not narration_entries:
            print("[ElevenLabs TTS] No narrations found, skipping TTS")
            return scenes
        
        try:
            _tts_pipeline_start = time.time()
            
            # Step 2: ElevenLabs TTS - 청크 분할 처리
            # [v7.2.9] eleven_v3 with-timestamps 한계: 한국어 텍스트에서 ~300단어 이후
            # alignment 데이터가 붕괴됨 (character_start/end 동일값 반환).
            # v3는 1000자, v2는 3000자 청크로 분할하여 alignment 정확도 보장.
            _el_model = self.params.get('elevenlabs_model', 'eleven_multilingual_v2') if self.params else 'eleven_v3'
            _EL_CHUNK_MAX = 1000 if _el_model == 'eleven_v3' else 3000
            el_text_chunks = self._split_text_into_chunks(full_text, max_chars=_EL_CHUNK_MAX)
            _tts_log(f"=== ElevenLabs TTS 시작 === {len(full_text)}자, {len(narration_entries)}씬, {len(el_text_chunks)}청크")
            self._update_status(32, "ElevenLabs TTS 생성 중...")
            chunk_paths = []
            el_word_timings_all = []  # 전체 청크의 타이밍 합산
            _time_offset = 0.0        # 이전 청크들의 누적 재생시간(초)
            _el_ts_errors = []        # with-timestamps 실패 원인 수집
            _el_headers = {
                'xi-api-key': el_api_key,
                'Content-Type': 'application/json',
            }
            import base64 as _b64
            import re as _re_el

            for _ci, _chunk_text in enumerate(el_text_chunks):
                self._check_abort()
                chunk_path = os.path.join(output_dir, f"_chunk_{_ci}.mp3")
                _t3 = time.time()
                _el_model = self.params.get('elevenlabs_model', 'eleven_multilingual_v2') if self.params else 'eleven_v3'
                _el_payload = {
                    'text': _chunk_text,
                    'model_id': _el_model,
                    'voice_settings': {
                        'stability': 0.5,
                        'similarity_boost': 0.75,
                        'style': 0.0,
                        'use_speaker_boost': True,
                    },
                    'speed': tts_speed,
                }

                # 1차 시도: with-timestamps (오디오 + 타이밍 동시 수신)
                _with_ts_ok = False
                _chunk_duration = 0.0
                for attempt in range(3):
                    try:
                        url = f'https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/with-timestamps'
                        resp = _el_req.post(url, json=_el_payload, headers=_el_headers, timeout=180)
                        if resp.status_code != 200:
                            raise Exception(f"HTTP {resp.status_code} - {resp.text[:200]}")

                        resp_json = resp.json()
                        audio_bytes = _b64.b64decode(resp_json['audio_base64'])
                        with open(chunk_path, 'wb') as f:
                            f.write(audio_bytes)

                        # 캐릭터 단위 타이밍 → 단어 단위 타이밍 변환 (누적 오프셋 적용)
                        alignment = resp_json.get('alignment') or resp_json.get('normalized_alignment', {})
                        chars = alignment.get('characters', [])
                        starts = alignment.get('character_start_times_seconds', [])
                        ends = alignment.get('character_end_times_seconds', [])
                        if chars and starts and ends:
                            orig_words = [w for w in _re_el.split(r'\s+', _chunk_text.strip()) if w]
                            el_words_raw = []
                            cur_word, cur_starts, cur_ends = [], [], []
                            for ch, cs, ce in zip(chars, starts, ends):
                                if ch in (' ', '\n', '\r'):
                                    if cur_word:
                                        el_words_raw.append((''.join(cur_word), cur_starts[0], cur_ends[-1]))
                                        cur_word, cur_starts, cur_ends = [], [], []
                                else:
                                    cur_word.append(ch)
                                    cur_starts.append(cs)
                                    cur_ends.append(ce)
                            if cur_word:
                                el_words_raw.append((''.join(cur_word), cur_starts[0], cur_ends[-1]))
                            chunk_timings = []
                            _collapsed_count = 0  # [v7.2.9] alignment 붕괴 탐지
                            for i, (el_word, ws, we) in enumerate(el_words_raw):
                                orig_text = orig_words[i] if i < len(orig_words) else el_word
                                if not orig_text:
                                    continue
                                if we <= ws:
                                    we = ws + 0.1
                                    _collapsed_count += 1
                                chunk_timings.append({
                                    'offset':   int((ws + _time_offset) * 10_000_000),
                                    'duration': int((we - ws) * 10_000_000),
                                    'text':     orig_text,
                                })
                            if _collapsed_count > 5:
                                _tts_log(f"[EL-TTS] ⚠️ 청크{_ci+1} alignment 붕괴 감지: {_collapsed_count}/{len(el_words_raw)} 단어의 타이밍이 동일값 (v3 한국어 제한)", 'WARN')
                            if len(orig_words) > len(el_words_raw) and el_words_raw:
                                last_end = el_words_raw[-1][2]
                                avg_dur = 0.3
                                for j, ow in enumerate(orig_words[len(el_words_raw):]):
                                    s = last_end + j * avg_dur
                                    chunk_timings.append({
                                        'offset':   int((s + _time_offset) * 10_000_000),
                                        'duration': int(avg_dur * 10_000_000),
                                        'text':     ow,
                                    })
                            el_word_timings_all.extend(chunk_timings)
                            # [v7.2.9] 청크 재생시간: 실제 오디오 파일 길이 사용 (ends[-1]은 마지막 캐릭터
                            # end_time이라 후행 무음 구간이 빠져 다음 청크 오프셋이 짧아지는 문제 방지)
                            _chunk_duration = 0.0
                            try:
                                import subprocess as _sp_dur
                                _r_dur = _sp_dur.run([ffmpeg_bin, "-i", chunk_path, "-hide_banner"],
                                                     capture_output=True, timeout=10)
                                import re as _re_dur2
                                _m_dur = _re_dur2.search(r'Duration:\s*(\d+):(\d+):(\d+)\.(\d+)',
                                                         _r_dur.stderr.decode('utf-8', errors='replace'))
                                if _m_dur:
                                    _chunk_duration = (int(_m_dur.group(1))*3600 + int(_m_dur.group(2))*60
                                                       + int(_m_dur.group(3)) + int(_m_dur.group(4))/100.0)
                            except Exception:
                                pass
                            if _chunk_duration <= 0:
                                _chunk_duration = ends[-1] if ends else 0.0  # fallback
                            _tts_log(f"[EL-TTS] 청크{_ci+1}/{len(el_text_chunks)} with-timestamps 완료: {len(chunk_timings)}단어, chunk_dur={_chunk_duration:.2f}s, {time.time()-_t3:.1f}초")
                        _with_ts_ok = True
                        break
                    except Exception as e:
                        _tts_log(f"[EL-TTS] 청크{_ci+1} with-timestamps 실패 (attempt {attempt+1}): {e}")
                        _el_ts_errors.append(f"청크{_ci+1} (시도{attempt+1}): {e}")
                        if '429' in str(e) or 'rate_limit' in str(e).lower():
                            time.sleep(10 * (attempt + 1))
                        elif attempt < 2:
                            time.sleep(3)

                # 2차 폴백: with-timestamps 실패 시 기존 방식 (오디오만, 타이밍 없음)
                if not _with_ts_ok:
                    _tts_log(f"[EL-TTS] 청크{_ci+1} with-timestamps 실패 → 기존 방식 폴백")
                    last_error = None
                    for attempt in range(3):
                        try:
                            url = f'https://api.elevenlabs.io/v1/text-to-speech/{voice_id}'
                            headers_mp3 = {**_el_headers, 'Accept': 'audio/mpeg'}
                            resp = _el_req.post(url, json=_el_payload, headers=headers_mp3, timeout=180)
                            if resp.status_code != 200:
                                raise Exception(f"ElevenLabs API error: HTTP {resp.status_code} - {resp.text[:200]}")
                            with open(chunk_path, 'wb') as f:
                                f.write(resp.content)
                            _tts_log(f"[EL-TTS] 청크{_ci+1} 폴백 완료: {len(_chunk_text)}자, {time.time()-_t3:.1f}초")
                            last_error = None
                            break
                        except Exception as e:
                            last_error = e
                            if '429' in str(e) or 'rate_limit' in str(e).lower():
                                time.sleep(10 * (attempt + 1))
                            elif attempt < 2:
                                time.sleep(3)
                    if last_error:
                        raise Exception(f"ElevenLabs TTS failed (청크{_ci+1}): {last_error}")

                chunk_paths.append(chunk_path)
                _time_offset += _chunk_duration  # 다음 청크 타이밍 오프셋 누적

            # [v7.5.8] 전체 타이밍이 수집됐으면 el_word_timings에 할당 (없으면 None → 자막 싱크 fallback 없음)
            el_word_timings = el_word_timings_all if el_word_timings_all else None

            # Step 4: Concatenate chunks
            self._update_status(38, "TTS 청크 합치기 중...")
            _t4 = time.time()
            full_audio_path = os.path.join(output_dir, "_full_narration.mp3")
            if len(chunk_paths) == 1:
                import shutil as _sh
                _sh.copy2(chunk_paths[0], full_audio_path)
            else:
                self._concat_audio_chunks(ffmpeg_bin, chunk_paths, full_audio_path)
            _tts_log(f"[⏱️ Step4-Concat] 청크 합치기: {time.time()-_t4:.1f}초")

            # Step 4.5: atempo 속도 적용 (tts_speed != 1.0 일 때)
            if abs(tts_speed - 1.0) > 0.05:
                _tts_log(f"[Step4.5] atempo 속도 조정: {tts_speed}x")
                speed_path = full_audio_path + ".speed.mp3"
                try:
                    import subprocess as _sp45
                    # atempo 범위: 0.5~2.0. 범위 벗어나면 체이닝
                    if tts_speed <= 2.0 and tts_speed >= 0.5:
                        _atempo_filter = f"atempo={tts_speed}"
                    elif tts_speed > 2.0:
                        _atempo_filter = f"atempo=2.0,atempo={tts_speed/2.0}"
                    else:
                        _atempo_filter = f"atempo=0.5,atempo={tts_speed/0.5}"
                    speed_cmd = [ffmpeg_bin, "-y", "-i", full_audio_path,
                                 "-filter:a", _atempo_filter,
                                 "-b:a", "192k", speed_path]
                    _sp45.run(speed_cmd, capture_output=True, timeout=120)
                    if os.path.exists(speed_path) and os.path.getsize(speed_path) > 100:
                        os.replace(speed_path, full_audio_path)
                        _tts_log(f"[Step4.5] atempo 완료: {tts_speed}x")
                    else:
                        _tts_log(f"[Step4.5] atempo 결과 파일 없음 → 원본 유지")
                except Exception as _spd_err:
                    _tts_log(f"[Step4.5] atempo 실패(원본 유지): {_spd_err}")

            # Step 5: Normalize volume
            self._update_status(40, "음량 정규화 중...")
            _t5 = time.time()
            norm_path = full_audio_path + ".norm.mp3"
            try:
                import subprocess
                import re as _re_dur
                
                _audio_dur = 0.0
                _r_dur = subprocess.run([ffmpeg_bin, "-i", full_audio_path, "-hide_banner"], capture_output=True, timeout=10)
                _m_dur = _re_dur.search(r'Duration:\s*(\d+):(\d+):(\d+)\.(\d+)', _r_dur.stderr.decode('utf-8', errors='replace'))
                if _m_dur:
                    _audio_dur = int(_m_dur.group(1))*3600 + int(_m_dur.group(2))*60 + int(_m_dur.group(3)) + int(_m_dur.group(4))/100.0
                
                _loudnorm_filter = f"apad=pad_dur=1,loudnorm=I=-16:TP=-1.5:LRA=11,atrim=end={_audio_dur}" if _audio_dur > 0 else "loudnorm=I=-16:TP=-1.5:LRA=11"
                
                norm_cmd = [ffmpeg_bin, "-y", "-i", full_audio_path,
                            "-af", _loudnorm_filter,
                            "-ar", "44100", "-b:a", "192k", norm_path]
                subprocess.run(norm_cmd, capture_output=True, timeout=120)
                if os.path.exists(norm_path) and os.path.getsize(norm_path) > 100:
                    os.replace(norm_path, full_audio_path)
                    _tts_log(f"[⏱️ Step5-loudnorm] 정규화 완료: {time.time()-_t5:.1f}초")
                else:
                    if os.path.exists(norm_path):
                        os.remove(norm_path)
            except Exception as norm_err:
                _tts_log(f"[⏱️ Step5-loudnorm] 실패(원본 사용): {norm_err}")
            
            # Step 6: 타이밍 추출 (ElevenLabs with-timestamps)
            _t6 = time.time()
            if el_word_timings:
                full_word_timings = el_word_timings
                _tts_log(f"[Step6-EL-timestamps] API 타이밍 사용: {len(full_word_timings)}개 단어 ({time.time()-_t6:.1f}초)")
            else:
                err_detail = "\n".join(_el_ts_errors) if _el_ts_errors else "with-timestamps 응답에 타이밍 데이터 없음"
                raise Exception(f"ElevenLabs 타이밍 데이터 수신 실패:\n{err_detail}")

            # Step 6.5: atempo 적용 시 타이밍도 같은 비율로 스케일링 (자막 싱크 보정)
            # ElevenLabs 포맷: offset/duration (단위: 100ns)
            if abs(tts_speed - 1.0) > 0.05 and full_word_timings:
                scaled = []
                for w in full_word_timings:
                    if 'offset' in w and 'duration' in w:
                        # ElevenLabs 포맷: offset/duration을 speed로 나눔
                        scaled.append({**w,
                            'offset':   int(w['offset'] / tts_speed),
                            'duration': int(w['duration'] / tts_speed),
                        })
                    elif 'start' in w and 'end' in w:
                        # faster-whisper 포맷: start/end를 speed로 나눔
                        scaled.append({**w,
                            'start': w['start'] / tts_speed,
                            'end':   w['end'] / tts_speed,
                        })
                    else:
                        scaled.append(w)
                full_word_timings = scaled
                _tts_log(f"[Step6.5] 타이밍 스케일링 완료: ÷{tts_speed} ({len(full_word_timings)}개 단어)")

            # Step 7: Save timing to disk
            full_timing_path = os.path.join(output_dir, "_full_narration_timing.json")
            with open(full_timing_path, 'w', encoding='utf-8') as _ftf:
                json.dump(full_word_timings, _ftf, ensure_ascii=False)
            _tts_log(f"[Step7] Timing 저장: {len(full_word_timings)}개 단어")

            # Step 8: 씬별 duration 계산
            self._update_status(45, "씬별 duration 계산 중...")
            self._compute_scene_durations(full_audio_path, full_word_timings, narration_entries, scenes, output_dir)
            _tts_log(f"[Step8] 씬별 duration 계산 완료")

            # Step 9: Gemini subtitle split + timestamp mapping
            self._update_status(50, 'Gemini 자막 분할 중...')
            self._generate_subtitle_phrases(scenes, output_dir)

            _tts_log(f"✅ ElevenLabs TTS 완료: {len(narration_entries)}씬, 총 {time.time()-_tts_pipeline_start:.1f}초")
            
        except Exception as e:
            _tts_log(f"[ElevenLabs TTS 에러] {e}")
            raise
        
        return scenes
    
    def _synthesize_audio_aws_polly(self, scenes, voice_type, output_dir):
        """AWS Polly TTS: native Speech Marks → 정확한 씬별 타임코드 (Whisper 불필요)."""
        import requests as _req
        import json as _json
        import hmac as _hmac_p
        import hashlib as _hash_p
        import datetime as _dt_p
        import subprocess as _sp_p
        import re as _re_p

        _vm_log(f"AWS Polly TTS 시작: {len(scenes)}씬, voice={voice_type}", 'INFO')

        access_key = (self.params or {}).get('aws_polly_access_key', '') or os.getenv('AWS_POLLY_ACCESS_KEY', '')
        secret_key = (self.params or {}).get('aws_polly_secret_key', '') or os.getenv('AWS_POLLY_SECRET_KEY', '')
        region     = (self.params or {}).get('aws_polly_region', 'ap-northeast-2') or 'ap-northeast-2'
        if not access_key or not secret_key:
            raise Exception(
                "AWS Polly 키가 전달되지 않았습니다.\n"
                "앱을 완전히 종료 후 재시작해 주세요.\n"
                "재시작 후에도 동일한 오류가 발생하면 네트워크 연결을 확인하거나 고객센터에 문의하세요."
            )

        # 음성 → 언어코드 매핑 (AWS Polly Neural)
        _VOICE_LANG = {
            'Seoyeon': 'ko-KR', 'Jihye': 'ko-KR',
            'Joanna': 'en-US', 'Matthew': 'en-US', 'Ruth': 'en-US', 'Stephen': 'en-US',
            'Amy': 'en-GB', 'Brian': 'en-GB',
            'Kazuha': 'ja-JP', 'Tomoko': 'ja-JP', 'Takumi': 'ja-JP',
            'Zhiyu': 'cmn-CN',
        }
        # Tomoko는 Standard 음성, 나머지는 Neural
        _VOICE_ENGINE = {'Tomoko': 'standard'}
        voice_id    = voice_type if voice_type in _VOICE_LANG else 'Seoyeon'
        lang_code   = _VOICE_LANG.get(voice_id, 'ko-KR')
        engine_type = _VOICE_ENGINE.get(voice_id, 'neural')
        tts_speed = max(0.25, min(4.0, float((self.params or {}).get('tts_speed', 1.0))))
        ffmpeg_bin = self._get_ffmpeg_bin()

        # ── AWS Sig V4 헬퍼 ──────────────────────────────────────────────
        def _sign_bytes(key, msg):
            return _hmac_p.new(key, msg.encode('utf-8'), _hash_p.sha256).digest()

        def _get_sig_key(secret, date_stamp, reg, svc):
            kd = _sign_bytes(('AWS4' + secret).encode('utf-8'), date_stamp)
            kr = _sign_bytes(kd, reg)
            ks = _sign_bytes(kr, svc)
            return _sign_bytes(ks, 'aws4_request')

        def _polly_post(payload_dict):
            host = f'polly.{region}.amazonaws.com'
            now  = _dt_p.datetime.utcnow()
            amz_date   = now.strftime('%Y%m%dT%H%M%SZ')
            date_stamp = now.strftime('%Y%m%d')
            body = _json.dumps(payload_dict)
            body_hash = _hash_p.sha256(body.encode('utf-8')).hexdigest()
            canon_headers = f'content-type:application/json\nhost:{host}\nx-amz-date:{amz_date}\n'
            signed_headers = 'content-type;host;x-amz-date'
            canon_req = '\n'.join(['POST', '/v1/speech', '', canon_headers, signed_headers, body_hash])
            cred_scope = f'{date_stamp}/{region}/polly/aws4_request'
            sts = '\n'.join(['AWS4-HMAC-SHA256', amz_date, cred_scope,
                             _hash_p.sha256(canon_req.encode('utf-8')).hexdigest()])
            sig_key = _get_sig_key(secret_key, date_stamp, region, 'polly')
            signature = _hmac_p.new(sig_key, sts.encode('utf-8'), _hash_p.sha256).hexdigest()
            auth = (f'AWS4-HMAC-SHA256 Credential={access_key}/{cred_scope}, '
                    f'SignedHeaders={signed_headers}, Signature={signature}')
            headers = {'Content-Type': 'application/json', 'X-Amz-Date': amz_date, 'Authorization': auth}
            return _req.post(f'https://{host}/v1/speech', data=body, headers=headers, timeout=60)

        # ── 나레이션 수집 ────────────────────────────────────────────────
        narration_entries = []

        # 교정본 → 원본 대본 순으로 그대로 full_text 사용 (씬 분할/재조합 없음)
        _tts_script = ((self.params or {}).get('tts_script') or '').strip()
        _orig_script = ((self.params or {}).get('script') or '').strip()
        full_text = _tts_script or _orig_script
        if not full_text:
            return scenes

        for i, scene in enumerate(scenes):
            tts_narr = (scene.get('tts_narration') or scene.get('narration') or '').strip()
            if tts_narr:
                narration_entries.append({
                    'scene_idx': i, 'scene_number': scene.get('scene_number', i + 1),
                    'narration': tts_narr, 'char_start': 0, 'char_end': len(full_text),
                })
        _vm_log(f"[AWS Polly] full_text {len(full_text)}자 ({'교정본' if _tts_script else '원본'})", 'INFO')

        if not narration_entries:
            return scenes
        text_chunks = self._split_text_into_chunks(full_text, max_chars=1500)
        _vm_log(f"[AWS Polly] {len(full_text)}자, {len(text_chunks)}청크, {len(narration_entries)}씬", 'INFO')
        # ── AWS Polly 전송 원문 덤프 ──────────────────────────────────────
        try:
            _dump_path = os.path.join(output_dir, '_polly_input.txt')
            with open(_dump_path, 'w', encoding='utf-8') as _df:
                _df.write(full_text)
            _vm_log(f"[AWS Polly] 전송 원문 저장: {_dump_path}", 'INFO')
        except Exception as _de:
            _vm_log(f"[AWS Polly] 전송 원문 저장 실패: {_de}", 'ERROR')

        self._update_status(32, f"AWS Polly TTS 생성 중... ({len(text_chunks)}청크)")
        self._check_abort()

        # ── 청크별 오디오 + Speech Marks 생성 ───────────────────────────
        all_word_timings  = []
        chunk_audio_paths = []
        time_offset_ms    = 0.0

        for ci, chunk_text in enumerate(text_chunks):
            chunk_path = os.path.join(output_dir, f'_chunk_{ci}.mp3')

            # 1. 오디오 요청 (속도는 청크 병합 후 atempo로 적용 — SSML prosody는 Speech Marks 타이밍 불일치 유발)
            audio_payload = {'Engine': engine_type, 'VoiceId': voice_id, 'LanguageCode': lang_code,
                             'OutputFormat': 'mp3', 'SampleRate': '22050',
                             'Text': chunk_text, 'TextType': 'text'}

            for attempt in range(3):
                try:
                    r = _polly_post(audio_payload)
                    if r.status_code != 200:
                        raise Exception(f"HTTP {r.status_code}: {r.text[:200]}")
                    with open(chunk_path, 'wb') as f:
                        f.write(r.content)
                    if os.path.getsize(chunk_path) < 512:
                        raise Exception("응답이 너무 작음")
                    break
                except Exception as e:
                    if attempt < 2: time.sleep(3 * (attempt + 1))
                    else: raise

            # 2. Speech Marks 요청 (항상 plain text — atempo 후 타이밍 스케일링으로 속도 반영)
            marks_payload = {'Engine': engine_type, 'VoiceId': voice_id, 'LanguageCode': lang_code,
                             'OutputFormat': 'json', 'SpeechMarkTypes': ['word'],
                             'Text': chunk_text, 'TextType': 'text'}
            for attempt in range(3):
                try:
                    r = _polly_post(marks_payload)
                    if r.status_code != 200:
                        raise Exception(f"Marks HTTP {r.status_code}: {r.text[:200]}")
                    for line in r.text.strip().split('\n'):
                        line = line.strip()
                        if not line: continue
                        mark = _json.loads(line)
                        if mark.get('type') == 'word':
                            t_ms = float(mark['time']) + time_offset_ms
                            all_word_timings.append({
                                'text':   mark['value'],
                                'offset': int(t_ms * 10_000),  # ms → 100ns units
                            })
                    break
                except Exception as e:
                    if attempt < 2: time.sleep(3)
                    else: _vm_log(f"[AWS Polly] 청크{ci+1} marks 실패(무시): {e}", 'WARN')

            chunk_audio_paths.append(chunk_path)

            # 청크 재생시간 측정 → 누적 오프셋
            try:
                _r = _sp_p.run([ffmpeg_bin, '-i', chunk_path, '-hide_banner'],
                               capture_output=True, timeout=10)
                _m = _re_p.search(r'Duration:\s*(\d+):(\d+):(\d+)\.(\d+)',
                                  _r.stderr.decode('utf-8', errors='replace'))
                if _m:
                    time_offset_ms += (int(_m.group(1))*3600 + int(_m.group(2))*60 +
                                       int(_m.group(3)) + int(_m.group(4))/100.0) * 1000.0
            except Exception:
                pass

            _vm_log(f"[AWS Polly] 청크{ci+1}/{len(text_chunks)} 완료", 'INFO')
            self._update_status(32 + int((ci + 1) / len(text_chunks) * 28),
                                f"AWS Polly TTS {ci+1}/{len(text_chunks)}청크 완료")

        # ── 청크 병합 ────────────────────────────────────────────────────
        self._update_status(62, "음성 파일 병합 중...")
        full_audio_path = os.path.join(output_dir, '_full_narration.mp3')
        if len(chunk_audio_paths) == 1:
            import shutil as _shu
            _shu.copy2(chunk_audio_paths[0], full_audio_path)
        else:
            concat_list = os.path.join(output_dir, '_concat_list.txt')
            with open(concat_list, 'w', encoding='utf-8') as f:
                for p in chunk_audio_paths:
                    f.write(f"file '{p}'\n")
            _sp_p.run([ffmpeg_bin, '-y', '-f', 'concat', '-safe', '0',
                       '-i', concat_list, '-c', 'copy', full_audio_path],
                      capture_output=True, timeout=120)

        # ── [LOG] _full_narration.mp3 생성 확인 ─────────────────────────────
        if os.path.exists(full_audio_path):
            _vm_log(f"[AWS Polly] ✅ _full_narration.mp3 생성 완료: {os.path.getsize(full_audio_path)//1024}KB ({full_audio_path})", 'INFO')
        else:
            _vm_log(f"[AWS Polly] ❌ _full_narration.mp3 생성 실패: 파일 없음 ({full_audio_path})", 'ERROR')

        # ── atempo 속도 적용 (tts_speed != 1.0) ────────────────────────────
        # SSML prosody 대신 atempo 사용: Speech Marks 타이밍이 1.0x 기준이므로 나중에 스케일링 가능
        if abs(tts_speed - 1.0) > 0.05:
            _vm_log(f"[AWS Polly Step4.5] atempo 속도 조정: {tts_speed}x", 'INFO')
            _speed_path = full_audio_path + ".speed.mp3"
            try:
                if tts_speed <= 2.0 and tts_speed >= 0.5:
                    _atempo_filter = f"atempo={tts_speed}"
                elif tts_speed > 2.0:
                    _atempo_filter = f"atempo=2.0,atempo={tts_speed/2.0}"
                else:
                    _atempo_filter = f"atempo=0.5,atempo={tts_speed/0.5}"
                _sp_p.run([ffmpeg_bin, '-y', '-i', full_audio_path,
                           '-filter:a', _atempo_filter, '-b:a', '192k', _speed_path],
                          capture_output=True, timeout=120)
                if os.path.exists(_speed_path) and os.path.getsize(_speed_path) > 100:
                    os.replace(_speed_path, full_audio_path)
                    time_offset_ms /= tts_speed  # 전체 오디오 길이 보정
                    _vm_log(f"[AWS Polly Step4.5] atempo 완료: {tts_speed}x", 'INFO')
                else:
                    _vm_log(f"[AWS Polly Step4.5] atempo 결과 없음 → 원본 유지", 'WARN')
            except Exception as _spd_err:
                _vm_log(f"[AWS Polly Step4.5] atempo 실패(원본 유지): {_spd_err}", 'WARN')

        # ── _full_narration_timing.json 저장 (자막 생성에 필요) ─────────
        # AWS Polly Speech Marks는 시작 시각만 제공 → 다음 단어까지 거리를 duration으로 추정
        timings_for_save = []
        for _wi, _wt in enumerate(all_word_timings):
            if _wi + 1 < len(all_word_timings):
                _dur = all_word_timings[_wi + 1]['offset'] - _wt['offset']
            else:
                # [v6.5.6] 마지막 단어 duration 수정: 500ms 고정값 → 실제 오디오 잔여 길이
                _total_100ns = int(time_offset_ms * 10_000)
                _dur = max(_total_100ns - _wt['offset'], 5_000_000)  # 최소 500ms 보장
            timings_for_save.append({'text': _wt['text'], 'offset': _wt['offset'], 'duration': max(_dur, 1)})

        # 타이밍 스케일링 (atempo 적용 시 offset/duration을 speed로 나눔)
        if abs(tts_speed - 1.0) > 0.05:
            timings_for_save = [
                {'text': t['text'],
                 'offset':   int(t['offset']   / tts_speed),
                 'duration': int(t['duration'] / tts_speed)}
                for t in timings_for_save
            ]
            _vm_log(f"[AWS Polly] 타이밍 스케일링 완료: ÷{tts_speed} ({len(timings_for_save)}개 단어)", 'INFO')
        if not timings_for_save:
            _LANG_NAME_KO = {'ko-KR': '한국어', 'en-US': '영어(미국)', 'en-GB': '영어(영국)', 'ja-JP': '일본어', 'cmn-CN': '중국어'}
            lang_display = _LANG_NAME_KO.get(lang_code, lang_code)
            raise Exception(
                f"AWS Polly Speech Marks 데이터가 비어있습니다.\n\n"
                f"선택한 음성: {voice_id} ({lang_display})\n\n"
                f"가장 흔한 원인: 대본 언어와 음성 언어가 다릅니다.\n"
                f"→ {voice_id}는 {lang_display} 대본만 읽을 수 있습니다.\n"
                f"→ 대본을 {lang_display}로 작성하거나, 대본 언어에 맞는 음성을 선택해주세요."
            )
        full_timing_path = os.path.join(output_dir, '_full_narration_timing.json')
        with open(full_timing_path, 'w', encoding='utf-8') as _ftf:
            _json.dump(timings_for_save, _ftf, ensure_ascii=False)
        _vm_log(f"[AWS Polly] 타이밍 저장: {len(timings_for_save)}개 단어", 'INFO')

        # ── 씬별 duration 계산 (Speech Marks 기반) ───────────────────────
        # [v6.5.7] all_word_timings → timings_for_save 전달: all_word_timings는 duration 필드 없음
        # → _compute_scene_durations에서 마지막 단어 end = offset+0 = 시작점 → 마지막 씬 잘림
        # timings_for_save는 duration 포함(실제 오디오 잔여 길이) → 정확한 end_sec 계산 가능
        self._update_status(72, "씬별 duration 계산 중 (Speech Marks)...")
        self._compute_scene_durations(full_audio_path, timings_for_save, narration_entries, scenes, output_dir)
        for scene in scenes:
            scene['audio_path'] = full_audio_path

        # ── Gemini 자막 분할 ─────────────────────────────────────────────
        self._update_status(85, 'Gemini 자막 분할 중...')
        self._generate_subtitle_phrases(scenes, output_dir)

        _vm_log(f"[AWS Polly] 완료: {len(scenes)}씬", 'INFO')
        return scenes

    
    def _apply_template_overlay_pass(self, input_video, output_dir, ratio, ffmpeg_path):
        """[v7.3.9] 썰쇼츠 템플릿 오버레이 패스.

        1:1 정사각형으로 생성한 영상을 1080x1920 세로 캔버스에 얹고, 편집기에서 지정한 제목/출처 텍스트를
        drawtext 로 구운다. 편집기 프리뷰/CapCut export 와 동일한 static/templates.json 좌표를 참조한다.

        ratio != '1:1' 이거나 metadata 에 template.id 가 없으면 None 반환(건너뜀). 성공 시 새 파일 경로 반환.
        """
        import subprocess, json as _json
        if ratio != '1:1':
            return None
        meta_path = os.path.join(output_dir, 'metadata.json')
        if not os.path.isfile(meta_path):
            return None
        try:
            with open(meta_path, 'r', encoding='utf-8') as _mf:
                meta = _json.load(_mf)
        except Exception:
            return None
        tpl_state = meta.get('template') or {}
        tpl_id = tpl_state.get('id')
        if not tpl_id:
            return None  # 사용자가 템플릿 미선택 → 1:1 원본 그대로

        # 템플릿 라이브러리 로드 (EXE 번들/개발 모드 모두 대응)
        tpl_lib_paths = []
        try:
            tpl_lib_paths.append(os.path.join(_APP_BASE_DIR, 'static', 'templates.json'))
        except Exception:
            pass
        tpl_lib_paths.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'templates.json'))
        tpl_def = None
        for _p in tpl_lib_paths:
            if os.path.isfile(_p):
                try:
                    with open(_p, 'r', encoding='utf-8') as _tf:
                        _lib = _json.load(_tf)
                    for _t in (_lib.get('templates') or []):
                        if _t.get('id') == tpl_id:
                            tpl_def = _t
                            break
                    if tpl_def:
                        break
                except Exception:
                    continue
        if not tpl_def:
            print(f"[VideoMaker Task {self.task_id}] 템플릿 '{tpl_id}' 정의를 찾을 수 없음 (static/templates.json) — 스킵")
            return None

        canvas = tpl_def.get('canvas') or {}
        cw = int(canvas.get('w', 1080))
        ch = int(canvas.get('h', 1920))
        # [v7.3.9] 사용자가 배경색 피커로 지정한 canvas_bg_override 우선, 없으면 template def 기본값
        _override = (tpl_state.get('canvas_bg_override') or '').strip()
        _bg_src = _override if _override else (canvas.get('bg') or '#ffffff')
        bg_hex = _bg_src.lstrip('#')
        if len(bg_hex) != 6:
            bg_hex = 'ffffff'
        slot = tpl_def.get('video_slot') or {}
        sx = int(slot.get('x', 0))
        sy = int(slot.get('y', (ch - cw) // 2))
        sw = int(slot.get('w', cw))
        sh = int(slot.get('h', cw))

        # 폰트 경로 탐색 (Korean bold 우선)
        # [mac] _find_system_korean_font 헬퍼로 통일 (Windows/macOS/Linux + 번들 폴백)
        font_bold = _find_system_korean_font(prefer_bold=True) or None
        font_reg = _find_system_korean_font(prefer_bold=False) or None

        def _dt_escape(s):
            """drawtext 필터용 텍스트 이스케이프 (:, \\, ', %  등)."""
            return (str(s or '')
                    .replace('\\', '\\\\')
                    .replace(':', '\\:')
                    .replace("'", "’")  # 아포스트로피는 유니코드 유사문자로 대체 (이스케이프 파싱 난이도 회피)
                    .replace('%', '\\%')
                    .replace(',', '\\,'))

        def _hex6(v, fallback):
            s = (v or fallback).lstrip('#')
            return s if len(s) == 6 else fallback.lstrip('#')

        # 각 텍스트 레이어 → drawtext 필터 조각
        # [v7.3.9] 사용자 스타일(state) 우선 사용: 문자열(레거시) 또는 객체 모두 수용
        # 지원 스타일: text, font_size, color, font_weight, stroke_en/color/width, shadow_en/color, box_bg_en/color, align, x_pct, y_pct
        dt_parts = []
        for t in (tpl_def.get('texts') or []):
            tid = t.get('id', '')
            user_st = (tpl_state.get('texts') or {}).get(tid)
            # 상태 정규화 - 문자열이면 레거시, 객체면 각 필드 추출, 없으면 default 값 사용
            if isinstance(user_st, dict):
                raw_text = str(user_st.get('text') or t.get('default_text', '') or '').strip()
                fs = int(user_st.get('font_size') or t.get('font_size', 72))
                color_hex = _hex6(user_st.get('color'), t.get('color') or '#000000')
                is_bold = (user_st.get('font_weight') == 'bold') if user_st.get('font_weight') else (t.get('font_weight') == 'bold')
                align = user_st.get('align') or t.get('align', 'center')
                stroke_en = bool(user_st.get('stroke_en'))
                stroke_hex = _hex6(user_st.get('stroke_color'), '#000000')
                stroke_w = int(user_st.get('stroke_width') or 4)
                shadow_en = bool(user_st.get('shadow_en'))
                shadow_hex = _hex6(user_st.get('shadow_color'), '#000000')
                box_bg_en = bool(user_st.get('box_bg_en'))
                box_bg_hex = _hex6(user_st.get('box_bg_color'), '#000000')
                # 위치: x_pct/y_pct (0~100) 가 있으면 캔버스 픽셀로 변환, 없으면 template def 의 픽셀 값
                if user_st.get('x_pct') is not None:
                    cx = int(float(user_st['x_pct']) / 100.0 * cw)
                else:
                    cx = int(t.get('x', cw // 2))
                if user_st.get('y_pct') is not None:
                    cy = int(float(user_st['y_pct']) / 100.0 * ch)
                else:
                    cy = int(t.get('y', 0))
            else:
                # 레거시: 문자열 또는 None → template def 기본 스타일 사용
                raw_text = str(user_st if user_st is not None else t.get('default_text', '') or '').strip()
                fs = int(t.get('font_size', 72))
                color_hex = _hex6(t.get('color'), '#000000')
                is_bold = (t.get('font_weight') == 'bold')
                align = t.get('align', 'center')
                stroke_en = False; stroke_hex = '000000'; stroke_w = 4
                shadow_en = False; shadow_hex = '000000'
                box_bg_en = False; box_bg_hex = '000000'
                cx = int(t.get('x', cw // 2))
                cy = int(t.get('y', 0))

            if not raw_text:
                continue

            font_path = (font_bold if is_bold else font_reg) or font_bold or font_reg
            if align == 'center':
                x_expr = f"({cx}-text_w/2)"
            elif align == 'right':
                x_expr = f"({cx}-text_w)"
            else:
                x_expr = f"{cx}"
            y_expr = f"({cy}-text_h/2)"  # y 도 center 기준 (템플릿 좌표가 텍스트 중심)

            parts = [
                f"text='{_dt_escape(raw_text)}'",
                f"fontcolor=0x{color_hex}",
                f"fontsize={fs}",
                f"x={x_expr}",
                f"y={y_expr}",
            ]
            if font_path:
                _fp_norm = font_path.replace('\\', '/').replace(':', '\\:')
                parts.append(f"fontfile='{_fp_norm}'")
            # 스트로크 (drawtext의 bordercolor/borderw)
            if stroke_en:
                parts.append(f"bordercolor=0x{stroke_hex}")
                parts.append(f"borderw={max(1, min(20, stroke_w))}")
            # 그림자 (drawtext의 shadowcolor/shadowx/shadowy)
            if shadow_en:
                parts.append(f"shadowcolor=0x{shadow_hex}")
                parts.append("shadowx=4")
                parts.append("shadowy=4")
            # 박스 배경 (drawtext의 box + boxcolor + boxborderw 로 여백)
            if box_bg_en:
                parts.append("box=1")
                parts.append(f"boxcolor=0x{box_bg_hex}@0.8")
                parts.append("boxborderw=12")
            dt_parts.append("drawtext=" + ":".join(parts))

        # 필터 체인: 1080x1080 → pad 1080x1920 (slot 위치에) → drawtext들
        # pad 의 color 는 0xRRGGBB 형식
        vf = (
            f"scale={sw}:{sh}:force_original_aspect_ratio=decrease,"
            f"pad={sw}:{sh}:(ow-iw)/2:(oh-ih)/2:black,"
            f"pad={cw}:{ch}:{sx}:{sy}:color=0x{bg_hex}"
        )
        if dt_parts:
            vf += "," + ",".join(dt_parts)

        out_path = os.path.join(output_dir, "_final_template.mp4")
        cmd = [
            ffmpeg_path, "-y", "-i", input_video,
            "-vf", vf,
            "-c:v", "libx264", "-preset", "fast",
            "-c:a", "copy",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            out_path,
        ]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=900)
        except Exception as _e:
            print(f"[VideoMaker Task {self.task_id}] 템플릿 FFmpeg 실행 실패: {_e}")
            return None
        if r.returncode != 0 or not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
            _err = (r.stderr or b'').decode('utf-8', errors='replace')[-400:]
            print(f"[VideoMaker Task {self.task_id}] ⚠️ 템플릿 FFmpeg 실패 (returncode={r.returncode}): {_err}")
            try:
                if os.path.exists(out_path): os.remove(out_path)
            except Exception:
                pass
            return None
        return out_path

    def _get_ffmpeg_bin(self):
        """Get FFmpeg binary path."""
        import shutil
        _ffmpeg = None
        try:
            import imageio_ffmpeg
            _ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        except Exception:
            # [v1.0.94 버그수정] except ImportError → except Exception으로 변경
            # 이전 문제: imageio_ffmpeg 라이브러리가 있어도 EXE 번들 환경에서
            #   get_ffmpeg_exe()이 RuntimeError를 던지면 잡지 못하고 그냥 넘어가서
            #   _ffmpeg = None 상태로 fallback되지 못하고 None이 유지되지 않음
            # 즉: ImportError 외에 RuntimeError도 정상적으로 catch하여 fallback 진행
            pass
        if not _ffmpeg:
            for _fname in ["ffmpeg.exe", "ffmpeg"]:
                _local = os.path.join(_APP_BASE_DIR, _fname)
                if os.path.exists(_local):
                    _ffmpeg = _local
                    break
        if not _ffmpeg:
            _ffmpeg = shutil.which("ffmpeg") or "ffmpeg"
        return _ffmpeg
    
    def _split_text_into_chunks(self, text, max_chars=3500):
        """Split text into chunks at sentence boundaries, each under max_chars."""
        if len(text) <= max_chars:
            return [text]
        
        chunks = []
        remaining = text
        
        while remaining:
            if len(remaining) <= max_chars:
                chunks.append(remaining)
                break
            
            # Find best split point at sentence boundary
            split_at = max_chars
            # Look for sentence-ending punctuation backwards from max_chars
            for sep in ['. ', '.\n', '! ', '!\n', '? ', '?\n', '다. ', '다.\n', '요. ', '요.\n']:
                idx = remaining.rfind(sep, 0, max_chars)
                if idx > max_chars * 0.5:  # Don't split too early
                    split_at = idx + len(sep)
                    break
            else:
                # Fallback: split at newline
                idx = remaining.rfind('\n', 0, max_chars)
                if idx > max_chars * 0.3:
                    split_at = idx + 1
                # Last resort: split at space
                else:
                    idx = remaining.rfind(' ', 0, max_chars)
                    if idx > max_chars * 0.3:
                        split_at = idx + 1
            
            chunks.append(remaining[:split_at].rstrip())
            remaining = remaining[split_at:].lstrip()
        
        return chunks
    
    def _concat_audio_chunks(self, ffmpeg_bin, chunk_paths, output_path):
        """Concatenate audio chunks using FFmpeg concat demuxer."""
        import subprocess
        list_file = output_path + ".list.txt"
        try:
            with open(list_file, 'w', encoding='utf-8') as f:
                for cp in chunk_paths:
                    # FFmpeg concat requires forward slashes and escaped quotes
                    safe_path = cp.replace('\\', '/')
                    f.write(f"file '{safe_path}'\n")
            
            cmd = [ffmpeg_bin, "-y", "-f", "concat", "-safe", "0",
                   "-i", list_file, "-c", "copy", output_path]
            result = subprocess.run(cmd, capture_output=True, timeout=60)
            
            if not os.path.exists(output_path) or os.path.getsize(output_path) < 100:
                # Fallback: re-encode concat
                cmd2 = [ffmpeg_bin, "-y", "-f", "concat", "-safe", "0",
                        "-i", list_file, "-ar", "44100", "-b:a", "192k", output_path]
                subprocess.run(cmd2, capture_output=True, timeout=120)
            
            print(f"[UnifiedTTS] Concatenated {len(chunk_paths)} chunks → {output_path}")
        finally:
            if os.path.exists(list_file):
                os.remove(list_file)
    
    def _compute_scene_durations(self, full_audio_path, full_word_timings, narration_entries, scenes, output_dir):
        """씬별 나레이션 경계(시작/끝 시간)를 계산하고 metadata.json에 duration 기록.
        [v6.9.4] _charpos_map_phrases와 동일한 순차 문자열 검색으로 변경 → 정확도 대폭 향상.
        TTS를 자르지 않음 — _full_narration.mp3를 그대로 사용.
        """
        import subprocess, re as _re2, re as _re_cd, bisect as _bisect

        # Get full audio duration
        full_duration = 0.0
        try:
            ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
            try:
                import imageio_ffmpeg
                ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()
            except Exception:
                pass
            _r = subprocess.run([ffmpeg_bin, "-i", full_audio_path, "-hide_banner"],
                                capture_output=True, timeout=10)
            _m = _re2.search(r'Duration:\s*(\d+):(\d+):(\d+)\.(\d+)',
                             _r.stderr.decode('utf-8', errors='replace'))
            if _m:
                full_duration = int(_m.group(1))*3600 + int(_m.group(2))*60 + int(_m.group(3)) + int(_m.group(4))/100.0
        except Exception:
            pass

        _vm_log(f"[ComputeDuration] Full audio: {full_duration:.2f}s, {len(full_word_timings)} words, {len(narration_entries)} scenes")

        # [v6.9.4] start/end 모두 포함한 _tw 구성 (자막 싱크와 동일 방식)
        _tw = []
        for _e in full_word_timings:
            if not _e.get('text', '').strip():
                continue
            if 'offset' in _e:
                _s = _e['offset'] / 10_000_000
                _en = (_e['offset'] + _e.get('duration', 0)) / 10_000_000
                if _en <= _s: _en = _s + 0.05
                _tw.append({'text': _e['text'], 'start': _s, 'end': _en})
            elif 'start' in _e:
                _s = _e['start']
                _en = _e.get('end', _s + 0.05)
                if _en <= _s: _en = _s + 0.05
                _tw.append({'text': _e['text'], 'start': _s, 'end': _en})

        if not _tw:
            print("[ComputeDuration] 타이밍 데이터 없음, duration 계산 불가")
            return

        # [v6.9.4] 자막 싱크(_charpos_map_phrases)와 동일한 순차 문자열 검색으로 씬 경계 계산
        # 키워드 매칭 + cursor 오버슈트 버그 완전 제거
        def _norm(t):
            return _re_cd.sub(r'[^가-힣a-zA-Z0-9]', '', t)

        # 타이밍 단어들의 정규화 문자열 + char→word 인덱스 맵
        _word_norms = [_norm(w['text']) for w in _tw]
        _word_char_starts = []
        _cum = 0
        for _wn in _word_norms:
            _word_char_starts.append(_cum)
            _cum += len(_wn)
        _timing_text = ''.join(_word_norms)
        _tt_len = max(1, len(_timing_text))

        def _char_to_wi(char_pos):
            char_pos = min(max(0, char_pos), _tt_len - 1)
            idx = _bisect.bisect_right(_word_char_starts, char_pos) - 1
            return min(max(0, idx), len(_tw) - 1)

        scene_boundaries = []
        search_pos = 0  # 순방향 포인터 — 이전 씬을 지나쳐서 검색하지 않음

        for _si, entry in enumerate(narration_entries):
            narr_norm = _norm(entry['narration'])

            if not narr_norm:
                _fb = scene_boundaries[-1]['end_sec'] if scene_boundaries else 0.0
                scene_boundaries.append({'scene_idx': entry['scene_idx'], 'scene_number': entry['scene_number'],
                                         'start_sec': _fb, 'end_sec': _fb})
                continue

            pos = -1
            end_pos = -1

            # 1차: 전체 나레이션으로 순차 검색 (자막 싱크와 동일)
            pos = _timing_text.find(narr_norm, search_pos)
            if pos >= 0:
                end_pos = pos + len(narr_norm)

            # 2차: 앞 25자로 시작 위치 검색 (긴 나레이션 / TTS 미세 차이 대응)
            if pos < 0:
                prefix = narr_norm[:min(25, len(narr_norm))]
                pos = _timing_text.find(prefix, search_pos)
                # ★ search_pos 이전으로 되돌아가지 않음 — 이전 씬 텍스트에서 오매치하면
                #   next씬 start_sec가 이전 씬 오디오 중간으로 설정되어 경계 침범 발생
                if pos >= 0:
                    end_pos = pos + len(narr_norm)  # 끝 위치는 나레이션 길이로 추정

            if pos >= 0:
                wi_start = _char_to_wi(pos)
                wi_end   = _char_to_wi(max(pos, end_pos - 1))
                wi_end   = min(max(wi_start, wi_end), len(_tw) - 1)
                start_sec = round(_tw[wi_start]['start'], 4)
                end_sec   = round(_tw[wi_end]['end'],   4)
                search_pos = end_pos
                _vm_log(f"[ComputeDuration] Scene {entry['scene_number']} → {start_sec:.2f}s~{end_sec:.2f}s (text match)")
            else:
                # 완전 폴백: 나레이션 글자수 비례 추정 (씬 등분보다 정확)
                # Polly 발화형 텍스트로 인해 텍스트 검색 실패 시 사용
                _narr_chars_list = [max(1, len(_norm(e['narration']))) for e in narration_entries]
                _total_nc = sum(_narr_chars_list)
                _cum_nc = sum(_narr_chars_list[:_si])
                r0 = _cum_nc / max(1, _total_nc)
                r1 = min(1.0, (_cum_nc + _narr_chars_list[_si]) / max(1, _total_nc))
                wi0_fb = min(max(0, int(r0 * len(_tw))), len(_tw) - 1)
                wi1_fb = min(max(wi0_fb, int(r1 * len(_tw)) - 1), len(_tw) - 1)
                start_sec = round(_tw[wi0_fb]['start'], 4)
                end_sec   = round(_tw[wi1_fb]['end'], 4)
                search_pos = min(int(r1 * _tt_len) + 1, _tt_len)
                _vm_log(f"[ComputeDuration] Scene {entry['scene_number']} → {start_sec:.2f}s~{end_sec:.2f}s (FALLBACK char-proportional)")

            scene_boundaries.append({
                'scene_idx':    entry['scene_idx'],
                'scene_number': entry['scene_number'],
                'start_sec':    start_sec,
                'end_sec':      end_sec,
            })

        # 씬별 duration + 절대시간 설정
        # [v7.2.9] 모든 TTS 공통: 씬 전환 = 현재 씬 나레이션 마지막 단어 끝.
        # 다음 씬 start를 현재 씬 end로 맞춰 블록 간 간격 없이 연결.
        for _i in range(1, len(scene_boundaries)):
            _prev_end = scene_boundaries[_i - 1]['end_sec']
            if scene_boundaries[_i]['start_sec'] > _prev_end:
                scene_boundaries[_i]['start_sec'] = _prev_end
        for _i, sb in enumerate(scene_boundaries):
            si = sb['scene_idx']
            if _i < len(scene_boundaries) - 1:
                _end_for_img = round(sb['end_sec'], 4)
                duration = round(_end_for_img - sb['start_sec'], 2)
            else:
                duration = round(sb['end_sec'] - sb['start_sec'], 2)
                _end_for_img = round(sb['end_sec'], 4)
            duration = max(duration, 0.5)  # 최소 0.5s 보장
            if duration > 15.0:
                _vm_log(f"[ComputeDuration] ⚠️ 씬{sb['scene_number']} duration={duration:.2f}s > 15s (TTS 속도 확인 필요)")
            _vm_log(f"[ComputeDuration] 씬{sb['scene_number']} image_duration={duration:.2f}s (start={sb['start_sec']:.3f}s, end_for_img={_end_for_img:.3f}s)")
            scenes[si]['audio_path'] = full_audio_path
            scenes[si]['audio_duration'] = duration
            scenes[si]['full_audio_start_sec'] = round(sb['start_sec'], 4)
            scenes[si]['full_audio_end_sec'] = _end_for_img
            self._update_scene_asset(sb['scene_number'], 'audio', full_audio_path,
                                     narration=scenes[si].get('narration', ''), duration=duration)

        # metadata.json에 duration 기록
        try:
            meta_path = os.path.join(output_dir, "metadata.json")
            if os.path.isfile(meta_path):
                with open(meta_path, 'r', encoding='utf-8') as _mf:
                    _meta = json.load(_mf)
                updated = False
                for _i, sb in enumerate(scene_boundaries):
                    si2 = sb['scene_idx']
                    if _i < len(scene_boundaries) - 1:
                        _end_for_img2 = round(sb['end_sec'], 4)
                        actual_dur = round(_end_for_img2 - sb['start_sec'], 2)
                    else:
                        actual_dur = round(sb['end_sec'] - sb['start_sec'], 2)
                        _end_for_img2 = round(sb['end_sec'], 4)
                    actual_dur = max(actual_dur, 0.5)
                    if _meta.get('scenes') and si2 < len(_meta['scenes']):
                        _meta['scenes'][si2]['duration'] = actual_dur
                        _meta['scenes'][si2]['full_audio_start_sec'] = round(sb['start_sec'], 4)
                        _meta['scenes'][si2]['full_audio_end_sec'] = _end_for_img2
                        updated = True
                if updated:
                    with open(meta_path, 'w', encoding='utf-8') as _mf:
                        json.dump(_meta, _mf, ensure_ascii=False, indent=2)
                    print(f"[ComputeDuration] metadata.json duration 업데이트 완료 ({len(scene_boundaries)}씬)")
        except Exception as _me:
            print(f"[ComputeDuration] metadata.json 업데이트 실패: {_me}")

    def _generate_subtitle_phrases(self, scenes, output_dir):
        """[v7.2.9] Gemini 자막 분할 — 씬 경계 기준.

        ★ 핵심: 씬별 나레이션을 [씬N] 구분자로 묶어 Gemini에 한번에 전송.
        - 자막 구절이 씬 경계를 절대 넘지 않음
        - 비용은 기존과 동일 (1회 API 호출)
        - _full_narration_timing.json (절대 타이밍) + 씬별 timed_words로 매핑
        """
        import re as _re
        try:
            api_key = self._get_gemini_key()
            if not api_key:
                raise Exception("Gemini API key 없음")

            ratio = self.params.get('ratio', '9:16') if self.params else '9:16'
            is_shorts = (ratio in ('9:16', '1:1'))
            max_chars_fw  = 8  if is_shorts else 34
            max_chars_lat = 18 if is_shorts else 60

            # ── Step 1: 씬별 나레이션 수집 ─────────────────
            scene_narrations = []  # [(scene_idx, narration_text)]
            for i, s in enumerate(scenes):
                narr = s.get('narration', '').strip()
                if narr:
                    scene_narrations.append((i, narr))
            if not scene_narrations:
                raise Exception("나레이션이 비어있음")

            full_narration = ' '.join(n for _, n in scene_narrations)

            # 언어 감지
            ko_ct = len(_re.findall(r'[\uAC00-\uD7AF\u3040-\u30FF\u4E00-\u9FFF]', full_narration))
            la_ct = len(_re.findall(r'[a-zA-Z]', full_narration))
            user_mc = self.params.get('subtitle_max_chars') if self.params else None
            mc = int(user_mc) if user_mc else (max_chars_fw if ko_ct >= la_ct else max_chars_lat)

            # ── Step 2: Gemini 자막 분할 (씬 구분자 포함, 1회 호출) ──────
            from google import genai as _genai
            from google.genai import types as _gtypes

            # 씬별 나레이션을 [씬N] 구분자로 묶기
            scene_block = '\n'.join(f'[씬{si+1}] {narr}' for si, narr in scene_narrations)

            # [v7.2.9] 자막 프롬프트 — thinking_budget=0 이라 간결하게 작성.
            # 이전: 7개 규칙 + "문장/의미 단위 자연스럽게 끊기" → Gemini가 짧게 쪼갬 (avg 11자/34자)
            # 변경: "최대한 꽉 채우고 줄 수 최소화" 강조 → 34자에 가깝게 채움
            prompt = f"""자막 줄 나누기. 반드시 아래 규칙대로만.

[규칙]
- 한 줄 = 공백 제외 최대 {mc}자 (절대 초과 금지)
- ★★★ 핵심: 한 줄에 최대한 많이 담아 {mc}자에 가깝게 채울 것. 10자 이하 짧은 줄 금지. 줄 수를 최소화
- 조사·의존명사는 앞 단어에 붙여서 같은 줄 유지
- 단어 변경·누락 절대 금지
- [씬N] 안에서만 분할. 씬 경계를 넘기지 말 것
- [씬N] 태그 유지, 그 아래에 분할 줄 출력

{scene_block}"""

            client = _genai.Client(api_key=api_key)
            import time as _time_sg
            raw_response = ''
            # [v7.x.x] 4단계 fallback 체인 + thinking_budget=0 미지원 모델 대응
            _SUBTITLE_FALLBACK = ['gemini-2.5-flash', 'gemini-2.5-pro', 'gemini-3.1-pro-preview']
            for _attempt in range(3):
                resp = None
                for _model in _SUBTITLE_FALLBACK:
                    _cfg = _gtypes.GenerateContentConfig(
                        temperature=0.1,
                        thinking_config=_gtypes.ThinkingConfig(thinking_budget=0),
                    )
                    try:
                        resp = client.models.generate_content(
                            model=_model, contents=prompt, config=_cfg
                        )
                        break
                    except Exception as _e:
                        _err_str = str(_e)
                        # thinking_budget=0 미지원 → config에서 제거 후 재시도
                        if 'Budget 0 is invalid' in _err_str or ('budget' in _err_str.lower() and 'invalid' in _err_str.lower()):
                            print(f"[SubtitleGen] {_model} thinking_budget=0 미지원 → 제거 후 재시도")
                            try:
                                _cfg = _gtypes.GenerateContentConfig(temperature=0.1)
                                resp = client.models.generate_content(
                                    model=_model, contents=prompt, config=_cfg
                                )
                                break
                            except Exception as _e2:
                                _err_str = str(_e2)
                        if '503' in _err_str or '429' in _err_str or 'UNAVAILABLE' in _err_str or 'RESOURCE_EXHAUSTED' in _err_str:
                            print(f"[SubtitleGen] {_model} 503/429, fallback 시도: {_err_str[:80]}")
                            continue
                        raise

                if resp and resp.text:
                    raw_response = resp.text.strip()
                    if raw_response:
                        break
                print(f"[SubtitleGen] 분할 결과 비어있음 -> {_attempt+1}/3 재시도 (3초 대기)")
                _time_sg.sleep(3)

            if not raw_response:
                raise Exception("Gemini 자막 분할 결과가 비어있음 (3회 시도 실패)")

            # ── Step 2.5: 응답 파싱 — [씬N] 태그로 씬별 분리 ──────
            scene_phrases_map = {}  # scene_idx → [phrase_text, ...]
            current_scene_idx = -1
            for line in raw_response.split('\n'):
                clean = _re.sub(r'[''""«»「」『』]', '', line).strip()
                if not clean:
                    continue
                # [씬N] 태그 감지
                m = _re.match(r'^\[씬\s*(\d+)\]\s*(.*)', clean)
                if m:
                    sn = int(m.group(1))
                    # scene_narrations의 인덱스로 변환
                    for _sni, (_si, _) in enumerate(scene_narrations):
                        if _si + 1 == sn:
                            current_scene_idx = _sni
                            break
                    remainder = m.group(2).strip()
                    if remainder and not _re.match(r'^[\s.,!?]+$', remainder):
                        scene_phrases_map.setdefault(current_scene_idx, []).append(remainder)
                    continue
                if current_scene_idx >= 0 and not _re.match(r'^[\s.,!?。！？]+$', clean):
                    scene_phrases_map.setdefault(current_scene_idx, []).append(clean)

            total_phrases = sum(len(v) for v in scene_phrases_map.values())
            print(f"[SubtitleGen] Gemini 씬별 분할: {total_phrases}개 구절 ({len(scene_phrases_map)}개 씬)")

            # 파싱 실패 폴백: [씬N] 태그가 없으면 기존 방식 (전체 분할)
            if total_phrases == 0:
                print(f"[SubtitleGen] 씬 태그 파싱 실패 -> 전체 분할 폴백")
                all_lines = []
                for line in raw_response.split('\n'):
                    clean = _re.sub(r'[''""«»「」『』\[씬\d+\]]', '', line).strip()
                    if clean and not _re.match(r'^[\s.,!?。！？]+$', clean):
                        all_lines.append(clean)
                if all_lines:
                    scene_phrases_map = {0: all_lines}
                    # 전체를 씬0에 넣고 아래에서 글로벌 매핑
                else:
                    raise Exception("자막 분할 파싱 완전 실패")

            # ── Step 3: _full_narration_timing.json에서 절대 타이밍 로드 ──
            timing_path = os.path.join(output_dir, "_full_narration_timing.json")
            if not os.path.exists(timing_path):
                raise Exception(f"_full_narration_timing.json 파일 없음: {timing_path}")

            with open(timing_path, 'r', encoding='utf-8') as f:
                raw_timings = json.load(f)

            timed_words = [
                {'text': w['text'], 'start': w['offset']/10_000_000,
                 'end': (w['offset']+w['duration'])/10_000_000}
                for w in raw_timings if w.get('text', '').strip()
            ]

            if not timed_words:
                raise Exception("음성 타이밍 데이터가 비어있음")

            print(f"[SubtitleGen] 타이밍 단어: {len(timed_words)}개, "
                  f"범위: {timed_words[0]['start']:.2f}~{timed_words[-1]['end']:.2f}s")

            # ── Step 4: 씬별 timed_words 분리 + DP 타이밍 매핑 ──────────
            all_phrases = []
            for _sni, (si, narr) in enumerate(scene_narrations):
                phrases = scene_phrases_map.get(_sni, [])
                if not phrases:
                    continue
                # 이 씬의 audio 경계
                sc = scenes[si]
                sc_start = sc.get('full_audio_start_sec', 0)
                sc_end = sc.get('full_audio_end_sec', timed_words[-1]['end'])
                # 이 씬에 속하는 timed_words (start 기준)
                sc_words = [w for w in timed_words
                            if w['start'] >= sc_start - 0.05 and w['start'] < sc_end + 0.3]
                if not sc_words:
                    # 폴백: 전체 단어에서 비율 추정
                    sc_words = timed_words
                # DP 매핑 (씬 나레이션 + 씬 timed_words)
                sc_phrases = _charpos_map_phrases(phrases, narr, sc_words)
                if sc_phrases:
                    # 마지막 구절 end를 씬 경계로 클램핑
                    sc_phrases[-1]['end'] = round(min(sc_phrases[-1]['end'], sc_end + 0.1), 3)
                all_phrases.extend(sc_phrases)
                # [v7.2.9] DP 자막 타이밍으로 씬 경계 재설정 (텍스트 매칭보다 정확)
                if sc_phrases:
                    _new_start = sc_phrases[0]['start']
                    _new_end = sc_phrases[-1]['end']
                    # 이전 씬 end와 간격 없이 연결
                    if si > 0:
                        _prev_sc = scenes[si - 1] if si - 1 < len(scenes) else None
                        if _prev_sc and _prev_sc.get('full_audio_end_sec') is not None:
                            _new_start = _prev_sc['full_audio_end_sec']
                    sc['full_audio_start_sec'] = round(_new_start, 4)
                    sc['full_audio_end_sec'] = round(_new_end, 4)
                    sc['audio_duration'] = round(_new_end - _new_start, 2)
                    print(f"[SubtitleGen] 씬{si+1}: {len(sc_phrases)}구절 ({_new_start:.2f}~{_new_end:.2f}s) ← DP 기반 씬 경계")
                else:
                    print(f"[SubtitleGen] 씬{si+1}: {len(phrases)}구절 -> 0매핑 (경계 유지)")

            if all_phrases:
                all_phrases[-1]['end'] = round(timed_words[-1]['end'], 3)
                # 마지막 씬 end도 맞춤
                last_si = scene_narrations[-1][0]
                scenes[last_si]['full_audio_end_sec'] = round(timed_words[-1]['end'], 4)

            print(f"[SubtitleGen] 씬별 매핑 완료: {len(all_phrases)}개 구절 "
                  f"({timed_words[0]['start']:.2f}~{timed_words[-1]['end']:.2f}s)")

            # 글로벌 배열로 저장
            self._last_global_subtitles = all_phrases
            print(f"[SubtitleGen] 글로벌 자막 구절 {len(all_phrases)}개 생성 완료")

            # ★ StepByStepPipeline 흐름에서는 _run_pipeline의 metadata 저장이 호출되지 않으므로,
            # 자막 결과를 별도 파일로 디스크에 저장해 load_task_scenes가 사용할 수 있도록 한다.
            # 위자드(StepByStepPipeline)와 _run_pipeline 양쪽에서 모두 안전하게 동작.
            try:
                _gs_path = os.path.join(output_dir, "_global_subtitles.json")
                with open(_gs_path, 'w', encoding='utf-8') as _gsf:
                    json.dump(all_phrases, _gsf, ensure_ascii=False, indent=2)
                print(f"[SubtitleGen] _global_subtitles.json 저장: {len(all_phrases)}개 구절")
            except Exception as _gse:
                print(f"[SubtitleGen] _global_subtitles.json 저장 실패: {_gse}")

            # [v7.2.9] DP 기반 씬 경계를 metadata.json에도 반영
            try:
                _meta_path = os.path.join(output_dir, "metadata.json")
                if os.path.isfile(_meta_path):
                    with open(_meta_path, 'r', encoding='utf-8') as _mf:
                        _meta = json.load(_mf)
                    _updated = False
                    for _sc in _meta.get('scenes', []):
                        _si2 = _sc.get('index', -1)
                        if _si2 >= 0 and _si2 < len(scenes):
                            _src = scenes[_si2]
                            if _src.get('full_audio_start_sec') is not None:
                                _sc['full_audio_start_sec'] = _src['full_audio_start_sec']
                                _sc['full_audio_end_sec'] = _src['full_audio_end_sec']
                                _sc['duration'] = _src.get('audio_duration', _sc.get('duration', 0))
                                _updated = True
                    if _updated:
                        with open(_meta_path, 'w', encoding='utf-8') as _mf:
                            json.dump(_meta, _mf, ensure_ascii=False, indent=2)
                        print(f"[SubtitleGen] metadata.json 씬 경계 DP 기반 업데이트 완료")
            except Exception as _me2:
                print(f"[SubtitleGen] metadata.json 씬 경계 업데이트 실패(무시): {_me2}")

        except Exception as e:
            print(f"[SubtitleGen] 자막 생성 실패: {e}")
            import traceback; traceback.print_exc()
            raise Exception("Gemini 통신 불량으로 자막 생성에 실패했습니다. 다시 시도해주세요.")

    # [v7.5.8] _extract_word_timing 제거 — faster-whisper 기반 자막 싱크 실패 후 미사용 dead code.
    # 호출처 0건 (grep 검증). 메모리 룰 "Whisper 사용 금지" 와 일치. spec 의 faster_whisper
    # 의존성도 함께 제거 (EXE 크기 감소).

    def _resize_and_crop(self, image, target_w, target_h):
        """Resize image to cover target dimensions and center-crop to exact size.
        Auto-removes solid letterbox borders (e.g., from Gemini's 1024x1024 square output) first.
        """
        # --- Auto-remove solid letterbox bars first ---
        try:
            from PIL import ImageChops
            img_rgb = image.convert("RGB")
            w, h = image.size
            bg_color = img_rgb.getpixel((0, 0))
            # Test if corners match for solid background
            if bg_color == img_rgb.getpixel((w-1, 0)) == img_rgb.getpixel((0, h-1)) == img_rgb.getpixel((w-1, h-1)):
                bg = Image.new("RGB", image.size, bg_color)
                diff = ImageChops.difference(img_rgb, bg)
                diff = diff.point(lambda p: p > 5 and 255)
                bbox = diff.getbbox()
                if bbox and (bbox[0] > w*0.02 or bbox[1] > h*0.02 or bbox[2] < w*0.98 or bbox[3] < h*0.98):
                    image = image.crop(bbox)
            else:
                # Fallback purely black background check
                bg = Image.new("RGB", image.size, (0,0,0))
                diff = ImageChops.difference(img_rgb, bg)
                diff = diff.point(lambda p: p > 5 and 255)
                bbox = diff.getbbox()
                if bbox and (bbox[0] > w*0.02 or bbox[1] > h*0.02 or bbox[2] < w*0.98 or bbox[3] < h*0.98):
                    image = image.crop(bbox)
        except Exception as e:
            print(f"[VideoMaker] Auto-crop letterbox failed: {e}")
            pass
        # ----------------------------------------------
        img_w, img_h = image.size
        target_ratio = target_w / target_h
        img_ratio = img_w / img_h
        
        if img_ratio > target_ratio:
            # Image is wider → scale by height, crop width
            new_h = target_h
            new_w = int(img_w * (target_h / img_h))
        else:
            # Image is taller → scale by width, crop height
            new_w = target_w
            new_h = int(img_h * (target_w / img_w))
        
        image = image.resize((new_w, new_h), Image.LANCZOS)
        
        # Center crop
        left = (new_w - target_w) // 2
        top = (new_h - target_h) // 2
        image = image.crop((left, top, left + target_w, top + target_h))
        
        return image

    def _ensure_english_prompt(self, text: str) -> str:
        """한글이 포함된 프롬프트를 Gemini Flash로 영어 번역.
        Whisk(Imagen 3)는 영어 프롬프트에서 품질이 훨씬 우수.
        한글 없으면 그대로 반환."""
        import re as _re
        text = self._coerce_str(text)  # [v7.4.4] dict가 흘름들어와도 re.search가 터지지 않도록 강제 문자열 변환
        if not text or not _re.search(r'[\uac00-\ud7a3]', text):
            return text
        try:
            from google import genai as _genai
            from google.genai import types as _gtypes
            api_key = self._get_gemini_key()
            if not api_key:
                return text
            _client = _genai.Client(api_key=api_key)
            _resp = _gemini_call_with_fallback(
                _client, 'gemini-2.5-flash',
                contents=(
                    'Translate the following image generation prompt to natural English. '
                    'Return ONLY the English translation, no explanation, no quotes:\n\n' + text
                ),
                config=_gtypes.GenerateContentConfig(
                    max_output_tokens=500,
                    thinking_config=_gtypes.ThinkingConfig(thinking_budget=0),
                )
            )
            translated = (_resp.text or '').strip()
            if translated:
                _vm_log(f'[Whisk 번역] "{text[:40]}" → "{translated[:40]}"', 'INFO')
                return translated
        except Exception as _te:
            _vm_log(f'[Whisk 번역 실패] {_te}', 'WARN')
        return text

    def _get_whisk_bearer(self, session_cookie):
        """Whisk Bearer 토큰을 session cookie로 갱신. 실패 시 None 반환."""
        try:
            import requests as _req
            resp = _req.get(
                'https://labs.google/fx/api/auth/session',
                headers={
                    'cookie': session_cookie,
                    'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
                    'referer': 'https://labs.google/',
                },
                timeout=10
            )
            data = resp.json()
            token = (data.get('access_token') or data.get('accessToken')
                     or data.get('bearer') or data.get('token'))
            return token
        except Exception as e:
            _vm_log(f'[Whisk] Bearer 토큰 갱신 실패: {e}', 'WARN')
            return None

    def _generate_images_whisk(self, scenes, ratio, output_dir):
        """[DEPRECATED] Whisk 서비스 종료 — 미사용. Whisk (Imagen 3) 비공식 API로 이미지 생성. 무료, Google 로그인 필요."""
        import requests as _req
        import base64 as _b64
        import uuid as _uuid

        _vm_log(f"[Whisk] 이미지 생성 시작: {len(scenes)}씬, ratio={ratio}", 'INFO')

        # [추적] 최종 self.params 도착 상태 검증 (app_local.py 가 잘 채워서 보냈는지)
        try:
            _p = self.params or {}
            _cref = _p.get('character_ref') or _p.get('character_image_b64') or ''
            _ckw  = _p.get('character_keywords') or ''
            _sref = _p.get('style_ref') or _p.get('style_image_b64') or ''
            _skw  = _p.get('style_keywords') or ''
            _csk  = _p.get('char_style_keywords') or ''
            _scenes_with_char = sum(1 for s in scenes if '[CHAR]' in (s.get('image_prompt') or ''))
            _vm_log(
                f"[Whisk/추적] params 도착: "
                f"char_ref_len={len(_cref)} char_keywords_len={len(_ckw)} "
                f"style_ref_len={len(_sref)} style_keywords_len={len(_skw)} "
                f"char_style_keywords_len={len(_csk)} "
                f"scenes_with_[CHAR]={_scenes_with_char}/{len(scenes)} "
                f"style_mode={_p.get('style_mode')!r} style={_p.get('style')!r}",
                'INFO'
            )
            if _ckw:
                _vm_log(f"[Whisk/추적] character_keywords preview: {_ckw[:80]!r}", 'INFO')
            if _skw:
                _vm_log(f"[Whisk/추적] style_keywords preview: {_skw[:80]!r}", 'INFO')
        except Exception as _trace_err:
            _vm_log(f"[Whisk/추적] params 검증 로그 실패: {_trace_err}", 'WARN')

        # ── 인증 정보 로드 ───────────────────────────────────────────────────
        whisk_cookie  = self.params.get('whisk_cookie', '')  if self.params else ''
        whisk_bearer  = self.params.get('whisk_bearer', '')  if self.params else ''
        if not whisk_cookie:
            raise Exception("Whisk 인증 정보가 없습니다. 설정에서 Google 로그인을 해주세요.")

        # Bearer 토큰이 없거나 만료됐을 경우 자동 갱신
        if not whisk_bearer:
            whisk_bearer = self._get_whisk_bearer(whisk_cookie) or ''

        gen_headers = {
            'authorization': f'Bearer {whisk_bearer}',
            'content-type': 'application/json',
            'origin': 'https://labs.google',
            'referer': 'https://labs.google/',
            'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
            'x-browser-channel': 'stable',
            'x-browser-year': '2026',
        }

        # ── 해상도 설정 ──────────────────────────────────────────────────────
        if ratio == '16:9':
            target_w, target_h = 1920, 1080
            aspect = 'IMAGE_ASPECT_RATIO_LANDSCAPE'
        elif ratio == '1:1':
            target_w, target_h = 1080, 1080
            aspect = 'IMAGE_ASPECT_RATIO_SQUARE'
        else:
            target_w, target_h = 1080, 1920
            aspect = 'IMAGE_ASPECT_RATIO_PORTRAIT'

        # ── 스타일 키워드 준비 ───────────────────────────────────────────────
        custom_style_kw = self.params.get('style_keywords', '') if self.params else ''
        style_mode      = self.params.get('style_mode', 'preset') if self.params else 'preset'
        char_style_kw   = self.params.get('char_style_keywords', '') if self.params else ''
        current_style   = self.params.get('style', None) if self.params else None
        if custom_style_kw:
            style_suffix = custom_style_kw
        elif style_mode == 'custom' and not custom_style_kw and char_style_kw:
            style_suffix = char_style_kw
        else:
            style_suffix = STYLE_PROMPTS.get(current_style, current_style) if current_style else None

        # ── 캐릭터 레퍼런스 이미지 업로드 (1회만) ───────────────────────────
        # [v7.3.14] character_ref_cropped 우선 사용 — 4컷 시트일 때 Gemini 가 정해준 정면 컷만 크롭한 버전.
        # cropped 가 없으면 원본 character_ref 폴백 (구버전 progress.json / 단일 컷 호환).
        # [v7.4.4] 우선순위 역전 — 원본(character_ref) 을 우선 사용.
        # Why: cropped 는 캐릭터 얼굴/상반신만 잘라서 보내므로 모델이 컨텍스트 (캐릭터의 환경/주변)
        #      를 잃고, 새 씬 생성 시 원본 자세·구도를 그대로 복제하는 회귀 발생. 수동 Whisk UI 는
        #      원본 이미지를 그대로 업로드해서 모델이 풍부한 컨텍스트로 자유롭게 변형 가능.
        # How to apply: 단일 캐릭터 이미지가 절대 다수 케이스라 원본 우선. 4컷 시트는 cropped 폴백.
        character_reference_data_url = (
            (self.params.get('character_ref') or self.params.get('character_image_b64') or self.params.get('character_ref_cropped'))
            if self.params else None
        )
        subject_media_id = None
        project_id = str(self.task_id)

        labs_headers = {
            'cookie': whisk_cookie,
            'content-type': 'application/json',
            'origin': 'https://labs.google',
            'referer': 'https://labs.google/fx/tools/whisk',
            'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
        }

        if character_reference_data_url:
            try:
                if ',' in character_reference_data_url:
                    raw_b64 = character_reference_data_url.split(',')[1]
                else:
                    raw_b64 = character_reference_data_url
                    
                # [안정성 개선 1] 이미지 용량/해상도가 너무 크면 업로드 시 500 에러 발생
                # 최대 1024px, JPEG 형태로 압축하여 전송 (Whisk 서버 부하 방지)
                img_data = base64.b64decode(raw_b64)
                with Image.open(io.BytesIO(img_data)) as img:
                    if img.mode != 'RGB':
                        img = img.convert('RGB')
                    img.thumbnail((1024, 1024), Image.LANCZOS)
                    out_buffer = io.BytesIO()
                    img.save(out_buffer, format="JPEG", quality=85)
                    char_b64 = base64.b64encode(out_buffer.getvalue()).decode('utf-8')

                _vm_log('[Whisk] 캐릭터 레퍼런스 이미지 업로드 중... (압축 적용)', 'INFO')
                # [v7.4.4-revert] caption 단순화 시도했으나 캐릭터가 아예 안 나오는 회귀 발생 → 원복.
                # 원인 추정: Whisk 가 caption + prompt 의 외형 명사를 매칭해 subject 를 씬에 바인딩하는 듯.
                #           generic 문구로 바꾸니 바인딩 신호 약해져 씬에 캐릭터가 등장하지 않음.
                up_payload = {
                    'json': {
                        'uploadMediaInput': {
                            'mediaCategory': 'MEDIA_CATEGORY_SUBJECT',
                            'rawBytes': char_b64,
                            'caption': self.params.get('character_keywords', 'character reference') if self.params else 'character reference'
                        }
                    }
                }
                up_resp = _req.post(
                    'https://labs.google/fx/api/trpc/backbone.uploadImage',
                    headers=labs_headers, json=up_payload, timeout=30
                )
                if up_resp.status_code == 200:
                    subject_media_id = up_resp.json()['result']['data']['json']['result']['uploadMediaGenerationId']
                    _vm_log(f'[Whisk] 캐릭터 업로드 완료: {subject_media_id[:40]}...', 'INFO')
                else:
                    _vm_log(f'[Whisk] 캐릭터 업로드 실패 {up_resp.status_code}: {up_resp.text[:200]}', 'WARN')
            except Exception as e:
                _vm_log(f'[Whisk] 캐릭터 업로드 예외: {e}', 'WARN')

        # ── 화풍 레퍼런스 이미지 업로드 (Whisk Style 슬롯) ─────────────────
        # [v7.4.4] 수동 Whisk UI 동작 모방: 화풍 이미지를 텍스트 키워드로 분석해서 prompt 에
        #          박지 말고, Whisk 의 MEDIA_CATEGORY_STYLE 슬롯에 그대로 업로드.
        #          이렇게 하면 Whisk 가 자체 학습 메커니즘으로 화풍을 보존 → 졸라맨 같은
        #          minimalist 캐릭터/화풍이 텍스트 분석 손실 없이 그대로 따라옴.
        style_reference_data_url = (
            (self.params.get('style_ref') or self.params.get('style_image_b64'))
            if self.params else None
        )
        style_media_id = None
        if style_reference_data_url:
            try:
                if ',' in style_reference_data_url:
                    raw_b64 = style_reference_data_url.split(',')[1]
                else:
                    raw_b64 = style_reference_data_url

                # 캐릭터와 동일하게 1024px / JPEG q85 로 압축 (서버 부하 회피)
                img_data = base64.b64decode(raw_b64)
                with Image.open(io.BytesIO(img_data)) as img:
                    if img.mode != 'RGB':
                        img = img.convert('RGB')
                    img.thumbnail((1024, 1024), Image.LANCZOS)
                    out_buffer = io.BytesIO()
                    img.save(out_buffer, format='JPEG', quality=85)
                    style_b64 = base64.b64encode(out_buffer.getvalue()).decode('utf-8')

                _vm_log('[Whisk] 화풍 레퍼런스 이미지 업로드 중... (압축 적용)', 'INFO')
                up_payload = {
                    'json': {
                        'uploadMediaInput': {
                            'mediaCategory': 'MEDIA_CATEGORY_STYLE',
                            'rawBytes': style_b64,
                            'caption': 'art style reference'
                        }
                    }
                }
                up_resp = _req.post(
                    'https://labs.google/fx/api/trpc/backbone.uploadImage',
                    headers=labs_headers, json=up_payload, timeout=30
                )
                if up_resp.status_code == 200:
                    style_media_id = up_resp.json()['result']['data']['json']['result']['uploadMediaGenerationId']
                    _vm_log(f'[Whisk] 화풍 업로드 완료: {style_media_id[:40]}...', 'INFO')
                else:
                    _vm_log(f'[Whisk] 화풍 업로드 실패 {up_resp.status_code}: {up_resp.text[:200]}', 'WARN')
            except Exception as e:
                _vm_log(f'[Whisk] 화풍 업로드 예외: {e}', 'WARN')

        # ── 씬별 이미지 생성 ─────────────────────────────────────────────────
        char_keywords = self.params.get('character_keywords', '') if self.params else ''

        # [v6.9.1] 한글 프롬프트 영어 번역 (Whisk/Imagen3는 영어 프롬프트 품질 우수)
        # 씬마다 중복 번역하지 않도록 공통 파라미터는 루프 전에 1회만 번역
        char_keywords = self._ensure_english_prompt(char_keywords)
        if style_suffix:
            style_suffix = self._ensure_english_prompt(style_suffix)
        _common_additional = self.params.get('additional_prompt', '').strip() if self.params else ''
        _common_additional = self._ensure_english_prompt(_common_additional)

        for idx, scene in enumerate(scenes):
            self._check_abort()
            prompt = scene.get('image_prompt', '')
            if not prompt:
                continue

            scene_num = scene.get('scene_number', idx + 1)
            progress = 50 + int((idx / len(scenes)) * 20)
            self._update_status(progress, f"이미지 생성 중... (씬 {scene_num}/{len(scenes)})")

            image_filename = f"scene_{scene_num}.png"
            image_filepath = os.path.join(output_dir, image_filename)

            # ★ 이미 생성된 이미지가 있으면 스킵 (중단 후 재개 시 API 비용 절약)
            if os.path.exists(image_filepath) and os.path.getsize(image_filepath) > 1000:
                _vm_log(f"[이미지/Whisk] 씬{scene_num}: 이미 존재 → 스킵 ({os.path.getsize(image_filepath)//1024}KB)", 'INFO')
                scene['image_path'] = image_filepath
                scene['image_failed'] = False
                self._update_scene_asset(scene_num, 'image', image_filepath)
                continue

            # 씬별 image_prompt도 한글이면 영어로 번역
            prompt = self._ensure_english_prompt(prompt)
            additional_prompt = _common_additional

            # [Whisk 프롬프트 간소화] Whisk/Imagen3는 짧고 구체적인 프롬프트에서 성능이 좋음
            # 긴 지시문(no text, aspect ratio 등)은 API 파라미터로 이미 처리되므로 텍스트에서 제거
            # [v7.3.9] 이전: char_keywords 를 무조건 prefix + subject_media_id 를 모든 씬에 recipe 로 투입
            #          → 배경·타인·개념 씬에도 주인공이 강제로 합성되는 부작용
            #          변경: 씬 프롬프트에 [CHAR] 토큰이 있을 때만 캐릭터 주입(텍스트+레퍼런스 이미지)
            #               [CHAR] 가 없으면 순수 씬 프롬프트로 생성 (주인공 등장 안 함)
            # [v7.4.4-revert] 텍스트 묘사 빼고 이미지 레퍼런스만 쓰도록 시도 → 졸라맨 레퍼런스가
            #          무시되고 화풍 키워드 기반 풍부한 일러스트로 hallucination 됨. Whisk recipe
            #          subject 는 단독으로는 약한 신호이며 prompt 텍스트의 외형 묘사가 주력으로
            #          작동하는 것으로 확인. char_keywords 텍스트 치환 원복.
            # [v7.4.4] char_keywords 길이 cap — 분석기 enrich 후 char_keywords 가 700자 근처까지 늘어나
            #          Whisk 토큰 한도 위협 + attention dilution 우려. 800자에서 자르고 absence 절은 보존.
            _safe_char_keywords = char_keywords or ''
            if _safe_char_keywords and len(_safe_char_keywords) > 800:
                # 'Absent features:' 절을 끝부분에서 떼서 본문 자른 뒤 다시 붙임 (환각 방지 핵심 정보 보존)
                _ab_idx = _safe_char_keywords.lower().find('absent features:')
                if _ab_idx > 0 and _ab_idx <= 800:
                    _safe_char_keywords = _safe_char_keywords  # 이미 800자 이내에 absence 포함 → 그대로
                elif _ab_idx > 800:
                    # 본문은 자르되 absence 부분 그대로 보존
                    _body = _safe_char_keywords[:600].rstrip(' ,.;:')
                    _absence = _safe_char_keywords[_ab_idx:]
                    _safe_char_keywords = _body + '. ' + _absence
                else:
                    _safe_char_keywords = _safe_char_keywords[:800].rstrip(' ,.;:')
                _vm_log(f'[Whisk] char_keywords 길이 800초과 → {len(_safe_char_keywords)}자로 절삭', 'WARN')

            _has_char_in_scene = '[CHAR]' in prompt
            # [v7.4.4] 수동 Whisk UI 동작 모방 — 캐릭터 이미지 업로드된 경우 [CHAR] 자리에
            #          긴 char_keywords 텍스트를 박지 않고 짧은 식별자만 사용.
            #          이유: 사용자 수동 테스트에서 prompt="캐릭터가 ..." 만으로 졸라맨 완벽 보존됨.
            #               긴 외형 텍스트가 prompt 에 들어가면 모델이 텍스트로 인간화해서 이미지 무시.
            #          이미지 없을 때만 char_keywords 텍스트로 폴백.
            if _has_char_in_scene:
                if subject_media_id:
                    # 이미지 첨부됨 → 외형 정보는 SUBJECT 이미지에 위임, 텍스트는 식별자만
                    prompt_text = prompt.replace('[CHAR]', 'the character')
                elif _safe_char_keywords:
                    # 이미지 없음 → 텍스트 외형 묘사 폴백 ([CHAR] 다중 등장 보호 포함)
                    prompt_text = prompt.replace('[CHAR]', _safe_char_keywords, 1)
                    if '[CHAR]' in prompt_text:
                        prompt_text = prompt_text.replace('[CHAR]', 'the same character')
                else:
                    # 둘 다 없음 → 일반 명사
                    prompt_text = prompt.replace('[CHAR]', 'the main character')
            else:
                # 주인공이 필요없는 씬 → 캐릭터 prefix 없이 순수 프롬프트 사용
                prompt_text = prompt

            # [v7.4.4-revert2] 화풍 텍스트 concat 항상 유지 — STYLE 업로드 카테고리가 Whisk recipe
            #          에서 실제로 처리되는지 불확실. 업로드는 성공해도(200) recipe 에서 무시될 수 있음.
            #          이전 시도(스킵)에서 화풍이 완전히 default 로 떨어지는 회귀 발생 → 텍스트 폴백 항상 유지.
            #          STYLE 업로드도 그대로 두어 만약 작동하면 보너스 적용.
            if style_suffix:
                prompt_text += f", {style_suffix}"
            # [v7.4.4] additional_prompt 길이 cap — 사용자 입력이 무제한이라 방어적으로 500자 상한.
            if additional_prompt:
                _safe_additional = additional_prompt
                if len(_safe_additional) > 500:
                    _vm_log(f'[Whisk] additional_prompt 길이 {len(_safe_additional)}자 → 500자로 절삭', 'WARN')
                    _safe_additional = _safe_additional[:500].rstrip(' ,.;:')
                prompt_text += f", {_safe_additional}"
            prompt_text += ", no text or letters in image"

            # [v7.4.4] SUBJECT 이미지 있을 때 명시적 분리 지시:
            #   - 캐릭터 외형 (얼굴·의상·체형) → 레퍼런스에서 reuse ✅
            #   - POSE/ACTION → 씬 묘사 따라감 (레퍼런스가 앉은 자세여도 씬이 "걷기"면 서서 걸음)
            #   - 배경 디테일 (사인·텍스트·세계지도·소품) → 레퍼런스 안 베끼고 씬에 맞게 새로
            #   목적: 레퍼런스 이미지 SPECIFIC 디테일 leak 방지. 자세/setting 은 씬이 결정.
            if subject_media_id and _has_char_in_scene:
                prompt_text += (
                    ". Use ONLY the character's APPEARANCE from the reference image "
                    "(face, clothing, body type, colors). The character's POSE and ACTION "
                    "must match this scene description, NOT the reference image's pose. "
                    "Do NOT reuse the reference's specific background details "
                    "(signs, posters, text, maps, decor, props) — generate fresh background "
                    "and props appropriate to this scene."
                )

            # [v7.4.4] 최종 prompt 안전 cap — Whisk 토큰 한도 보호 (보수적으로 1500자 상한).
            # 초과 시 뒷부분 절삭 (앞쪽이 캐릭터+행위 핵심, 뒤쪽이 화풍·additional → 손실 영향 적음).
            # 위에서 char_keywords cap(800) + additional cap(500) + 1회 치환 보장으로 통상은 cap 미적용.
            if len(prompt_text) > 1500:
                _vm_log(f'[Whisk] 씬{scene_num} prompt 길이 {len(prompt_text)}자 → 1500자로 절삭', 'WARN')
                prompt_text = prompt_text[:1500].rstrip(' ,.;:')

            # 레시피 입력 (캐릭터/화풍 레퍼런스 있으면 포함)
            # [v7.3.9] 주인공 레퍼런스 이미지(subject)는 [CHAR] 포함 씬에만 투입 — 배경 씬엔 주입 안 함
            # [v7.4.4-revert] recipe caption 단순화 시도 → 이미지 레퍼런스 무시되는 회귀 발생 → 원복.
            # [v7.4.4] 화풍 STYLE 추가 — 모든 씬(배경 씬 포함)에 화풍 적용. 이건 Whisk 의 자체 화풍
            #          학습 기능 활용 → 텍스트 keyword 분석 손실 없이 화풍 보존.
            recipe_inputs = []
            if subject_media_id and _has_char_in_scene:
                recipe_inputs.append({
                    'caption': char_keywords or 'character reference',
                    'mediaInput': {
                        'mediaCategory': 'MEDIA_CATEGORY_SUBJECT',
                        'mediaGenerationId': subject_media_id
                    }
                })
            # [v7.4.4-revert3] STYLE 이미지 recipe 첨부 비활성화 — 모델이 STYLE 이미지의
            #   구도·텍스트·배경을 그대로 복제하는 심각한 회귀 발생 ("중국인 표적" 텍스트,
            #   세계지도 등 STYLE 원본을 거의 그대로 출력).
            #   STYLE 업로드는 유지하되(미래에 다른 카테고리/방식 시도 위해) recipe 에는 안 박음.
            #   화풍은 prompt 의 style_suffix 텍스트로 가이드 (텍스트 기반 안전 모드).
            # if style_media_id:
            #     recipe_inputs.append({
            #         'caption': style_suffix or 'art style reference',
            #         'mediaInput': {
            #             'mediaCategory': 'MEDIA_CATEGORY_STYLE',
            #             'mediaGenerationId': style_media_id
            #         }
            #     })
            max_retries = 4
            retry_delays = [5, 10, 15, 20] # [안정성 개선 2] 점진적 대기(Exponential Backoff) 적용
            use_simplified_prompt = False  # 400 콘텐츠 필터 거부 시 단순화 프롬프트 사용 여부
            _400_same_retry_done = False   # 확률적 모더레이션 대응: 동일 프롬프트 1회 재시도 여부

            # [v7.4.4] 씬별 결정적 시드 — 같은 작업의 같은 씬은 같은 시드 사용해서
            # 노이즈 베이스를 일관되게 유지 → 재실행 시 재현성 ↑, 캐릭터 변동성 일부 감소.
            # task_id+scene_number 해시 → 다른 씬은 서로 다르고, 다른 작업은 또 다르게 분포.
            # 단 재시도(attempt) 시엔 새 시드로 흔들어 동일 결과 반복 회피.
            import hashlib as _hashlib
            def _build_seed(_attempt: int) -> int:
                _key = f"{self.task_id}|scene={scene_num}|try={_attempt}".encode('utf-8')
                _h = int(_hashlib.md5(_key).hexdigest()[:8], 16) % (2**31 - 1)
                return _h or 1  # 0 은 Whisk에서 random 의미라 회피

            for attempt in range(max_retries + 1):
                try:
                    # [안정성 개선 3] 캐릭터가 포함된 레시피 생성(runImageRecipe)이 3번 이상 서버 자체 오류로 실패할 경우,
                    # 캐릭터 이미지가 문제일 확률이 높음. 마지막 재시도들은 레퍼런스 없이 텍스트로만 생성하여 더미 이미지 방지.
                    use_recipe = recipe_inputs and attempt <= 2

                    _scene_seed = _build_seed(attempt)
                    # [v7.4.4] 어느 엔드포인트 + 어떤 미디어 카테고리가 첨부됐는지 명시 로그
                    # — "이미지 안 보내는 거 같다" 는 의심 들 때 즉시 검증 가능하도록
                    if use_recipe:
                        _cats = [r.get('mediaInput', {}).get('mediaCategory', '') for r in recipe_inputs]
                        _has_subj = any('SUBJECT' in c for c in _cats)
                        _has_styl = any('STYLE' in c for c in _cats)
                        if _has_subj and _has_styl:
                            _ep_label = 'runImageRecipe(SUBJECT+STYLE)'
                        elif _has_subj:
                            _ep_label = 'runImageRecipe(SUBJECT)'
                        elif _has_styl:
                            _ep_label = 'runImageRecipe(STYLE)'
                        else:
                            _ep_label = 'runImageRecipe(?)'
                    else:
                        _ep_label = 'generateImage(이미지없음)'
                    _vm_log(f'[Whisk] 씬{scene_num} 프롬프트 전송 (attempt={attempt}, seed={_scene_seed}, endpoint={_ep_label}): {prompt_text}', 'INFO')
                    if use_recipe:
                        # [v7.4.4] 최상위 sessionId/tool/workflowId/imageModel 추가 시도 → 400 거부.
                        #   "Unknown name 'sessionId': Cannot find field" 등.
                        #   Dev tools Payload 가 실제 전송 JSON 이 아니라 프론트엔드 객체를 보여준 것이었음.
                        #   API 는 사전 정의된 필드만 받음. clientContext.sessionId 도 안전하게 제거.
                        #   유효 변경: 모델명만 IMAGEN_3_5 → GEM_PIX (웹 UI 의 imageModelSettings.imageModel 과 동일).
                        payload = {
                            'clientContext': {'workflowId': project_id, 'tool': 'BACKBONE'},
                            'seed': _scene_seed,
                            'imageModelSettings': {'imageModel': 'GEM_PIX', 'aspectRatio': aspect},
                            'userInstruction': prompt_text,
                            'recipeMediaInputs': recipe_inputs
                        }
                        resp = _req.post(
                            'https://aisandbox-pa.googleapis.com/v1/whisk:runImageRecipe',
                            headers=gen_headers, json=payload, timeout=60
                        )
                    else:
                        payload = {
                            'clientContext': {'workflowId': project_id},
                            # [v7.4.4] generateImage 경로도 GEM_PIX 로 통일 (웹 UI 일관성)
                            'imageModelSettings': {'imageModel': 'GEM_PIX', 'aspectRatio': aspect},
                            'seed': _scene_seed,
                            'prompt': prompt_text,
                            'mediaCategory': 'MEDIA_CATEGORY_BOARD'
                        }
                        resp = _req.post(
                            'https://aisandbox-pa.googleapis.com/v1/whisk:generateImage',
                            headers=gen_headers, json=payload, timeout=60
                        )

                    if resp.status_code == 400:
                        _vm_log(f'[Whisk] 씬{scene_num} 400 응답 본문: {resp.text[:500]}', 'WARN')
                        # Step1: 동일 프롬프트로 1회 즉시 재시도 (Whisk 모더레이션이 확률적이라 통과될 수 있음)
                        if not _400_same_retry_done:
                            _400_same_retry_done = True
                            _vm_log(f'[Whisk] 씬{scene_num} 400 → 동일 프롬프트 즉시 재시도 (확률적 모더레이션 대응)', 'WARN')
                            continue
                        # Step2: 필터 단어 교체 후 재시도 (원본 인라인 테이블)
                        if not use_simplified_prompt:
                            use_simplified_prompt = True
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

                                (r'\bsenior political figure\b', 'prominent executive'),
                                (r'\bpolitical (?:figure|leader)\b', 'prominent executive'),
                                (r'\bworld leader\b', 'prominent executive'),
                                (r'\bgovernment official\b', 'senior executive'),
                                (r'\bpolitical (?:official|representative)\b', 'prominent executive'),
                                (r'\bgovernment (?:briefing room|press room)\b', 'large conference hall'),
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
                                (r'\bpunch(?:es|ing|ed)?\b', 'strike'),
                                (r'\bviolen(?:t|ce)\b', 'intense'),
                                (r'\bmurder(?:s|ed|ous)?\b', 'dramatic'),
                                (r'\btorture\b', 'ordeal'),
                                (r'\binjur(?:y|ies|ed|ing)\b', 'challenge'),
                                (r'\bwound(?:s|ed|ing)?\b', 'mark'),
                            ]
                            sanitized = prompt_text
                            for _pat, _rep in _FILTER_SUBS:
                                sanitized = _re.sub(_pat, _rep, sanitized, flags=_re.IGNORECASE)
                            sanitized = _re.sub(r'\s+', ' ', sanitized).strip()
                            _vm_log(f'[Whisk] 씬{scene_num} 400 필터 단어 교체 후 재시도\n  원본: {prompt_text[:80]}\n  교체: {sanitized[:80]}', 'WARN')
                            prompt_text = sanitized
                            continue
                        else:
                            # 모든 시도 실패 → 더미 이미지
                            _vm_log(f'[Whisk] 씬{scene_num} 모든 재시도 실패 → 즉시 더미 이미지', 'ERROR')
                            break

                    if resp.status_code in (401, 403, 500):
                        body_preview = resp.text[:300] if resp.text else '(empty)'
                        if resp.status_code == 401:
                            # [v6.5.9] Bearer 토큰 만료 시 갱신 성공하면 즉시 재시도: 기존엔 갱신 후에도 raise→sleep(5~20초) 낭비 → continue로 즉시 재시도
                            _vm_log('[Whisk] Bearer 토큰 만료, 갱신 중...', 'WARN')
                            new_bearer = self._get_whisk_bearer(whisk_cookie)
                            if new_bearer:
                                whisk_bearer = new_bearer
                                gen_headers['authorization'] = f'Bearer {whisk_bearer}'
                                _vm_log('[Whisk] Bearer 토큰 갱신 성공, 즉시 재시도', 'INFO')
                                continue  # 갱신 성공 시 대기 없이 즉시 재시도
                        raise Exception(f"HTTP {resp.status_code} 오류 발생 - {body_preview}")

                    resp.raise_for_status()
                    imgs = resp.json().get('imagePanels', [{}])[0].get('generatedImages', [])
                    if not imgs:
                        raise Exception("응답에 이미지 데이터가 없습니다.")

                    img_data = _b64.b64decode(imgs[0]['encodedImage'])
                    image = Image.open(io.BytesIO(img_data))
                    _vm_log(f'[Whisk] 씬{scene_num} API 반환 이미지 크기: {image.size[0]}x{image.size[1]} (비율 {image.size[0]/image.size[1]:.4f}), 타겟: {target_w}x{target_h} (비율 {target_w/target_h:.4f})', 'INFO')
                    image = self._resize_and_crop(image, target_w, target_h)
                    image.save(image_filepath)
                    scene['image_path'] = image_filepath
                    scene['image_failed'] = False
                    narration_text = scene.get('narration', '')
                    self._update_scene_asset(scene_num, 'image', image_filepath, narration=narration_text)
                    _vm_log(f'[Whisk] 씬{scene_num} 이미지 완료: {os.path.basename(image_filepath)}', 'INFO')
                    break

                except Exception as e:
                    if attempt < max_retries:
                        delay = retry_delays[attempt] if attempt < len(retry_delays) else 20
                        _vm_log(f'[Whisk] 씬{scene_num} 재시도 {attempt+1} (대기 {delay}초): {e}', 'WARN')
                        import time as _t2; _t2.sleep(delay)
                        continue
                    # 예외로 인한 최종 실패 → 더미 이미지
                    _vm_log(f'[Whisk] 씬{scene_num} 최종 실패: {e}', 'ERROR')
                    dummy_size = {'16:9': (1920,1080), '1:1': (1080,1080)}.get(ratio, (1080,1920))
                    colors = ['#1a1a2e','#16213e','#0f3460','#533483','#2b2d42']
                    dummy_img = Image.new('RGB', dummy_size, color=colors[scene_num % len(colors)])
                    dummy_img.save(image_filepath)
                    scene['image_path'] = image_filepath
                    scene['image_failed'] = True
                    self._update_scene_asset(scene_num, 'image', image_filepath, image_failed=True)

            # 혹시 모를 누락 확인 방어 코드
            if not scene.get('image_path'):
                _vm_log(f'[Whisk] 씬{scene_num} API 지속 실패 (서버 불안정) → 더미 이미지 생성', 'ERROR')
                dummy_size = {'16:9': (1920,1080), '1:1': (1080,1080)}.get(ratio, (1080,1920))
                colors = ['#1a1a2e','#16213e','#0f3460','#533483','#2b2d42']
                dummy_img = Image.new('RGB', dummy_size, color=colors[scene_num % len(colors)])
                dummy_img.save(image_filepath)
                scene['image_path'] = image_filepath
                scene['image_failed'] = True
                self._update_scene_asset(scene_num, 'image', image_filepath, image_failed=True)

        return scenes

    def _generate_images_gemini_flash(self, scenes, ratio, output_dir):
        """Generates images using Google Gemini 2.5 Flash Image."""
        _vm_log(f"이미지 생성 시작: {len(scenes)}씬, ratio={ratio}", 'INFO')
        api_key = self._get_gemini_key()
        if not api_key:
            _vm_log('Gemini API 키 없음 → 예외 발생', 'ERROR')
            raise Exception("Gemini API Key가 설정되어 있지 않습니다. 영상 생성 페이지에서 API Key를 입력해주세요.")

        client = genai.Client(api_key=api_key)
        
        # User uploaded character reference (if any)
        character_reference_data_url = self.params.get('character_ref', None)
        if not character_reference_data_url:
            character_reference_data_url = self.params.get('character_image_b64', None)
            
        character_reference_b64 = None
        if character_reference_data_url:
            if "," in character_reference_data_url:
                character_reference_b64 = character_reference_data_url.split(",")[1]
            else:
                character_reference_b64 = character_reference_data_url

        # Determine target resolution for image generation
        if ratio == '16:9':
            target_w, target_h = 1920, 1080
            ratio_desc = "wide landscape 16:9 aspect ratio (1920x1080)"
        elif ratio == '1:1':
            target_w, target_h = 1080, 1080
            ratio_desc = "square 1:1 aspect ratio (1080x1080)"
        else:  # 9:16 Shorts
            target_w, target_h = 1080, 1920
            ratio_desc = "vertical portrait 9:16 aspect ratio (1080x1920), taller than wide"

        for idx, scene in enumerate(scenes):
            self._check_abort()  # Allow cancel between scenes
            # [v7.4.4] image_prompt 가 dict 로 와도 즉시 문자열로 강제 (Gemini Flash 경로 안전망)
            prompt = self._coerce_str(scene.get('image_prompt', ''))
            if not prompt:
                continue

            scene_num = scene.get('scene_number', idx + 1)
            progress = 50 + int((idx / len(scenes)) * 20)  # 50~70 range
            self._update_status(progress, f"이미지 생성 중... (씬 {scene_num}/{len(scenes)})")

            image_filename = f"scene_{scene['scene_number']}.png"
            image_filepath = os.path.join(output_dir, image_filename)

            # ★ 이미 생성된 이미지가 있으면 스킵 (중단 후 재개 시 API 비용 절약)
            if os.path.exists(image_filepath) and os.path.getsize(image_filepath) > 1000:
                _vm_log(f"[이미지] 씬{scene_num}: 이미 존재 → 스킵 ({os.path.getsize(image_filepath)//1024}KB)", 'INFO')
                scene['image_path'] = image_filepath
                scene['image_failed'] = False
                self._update_scene_asset(scene['scene_number'], 'image', image_filepath)
                continue

            # [v2.4.6] 커스텀 화풍 이미지 분석 결과 우선 사용
            custom_style_kw = self.params.get('style_keywords', '') if self.params else ''
            style_mode = self.params.get('style_mode', 'preset') if self.params else 'preset'
            # [v2.8.6] 커스텀 탭이고 화풍 이미지 없을 때 → 캐릭터 이미지에서 추출한 화풍 키워드 사용
            char_style_kw = self.params.get('char_style_keywords', '') if self.params else ''
            if custom_style_kw:
                style_suffix = custom_style_kw
            elif style_mode == 'custom' and not custom_style_kw and char_style_kw:
                # 캐릭터 이미지에서 추출한 화풍으로 통일 → 씬 간 일관성 보장
                style_suffix = char_style_kw
            else:
                current_style = self.params.get('style', None)  # [v2.8.5] None이면 Art style 지시 안 넣음
                style_suffix = STYLE_PROMPTS.get(current_style, current_style) if current_style else None
            _no_text_rule = (
                " IMPORTANT: Do not include any text, letters, numbers, or writing"
                " of any language in the image. The image must be purely visual with no text overlays."
            )
            if style_suffix:
                aspect_instruction = f" Generate this image in {ratio_desc}. Art style: {style_suffix}." + _no_text_rule
            else:
                aspect_instruction = f" Generate this image in {ratio_desc}." + _no_text_rule
            
            # [v2.9.1] 캐릭터 이미지가 있으면 텍스트 외모 묘사 제거 → 이미지 자체가 레퍼런스이므로 중복 불필요
            # 텍스트 묘사를 빼서 프롬프트 복잡도를 낮추고, 씬 설명에 집중하게 함
            # [v7.3.9] [CHAR] 포함 씬에만 캐릭터 묘사 주입 — 배경/타인/개념 씬엔 순수 씬 프롬프트만 사용
            char_keywords = self.params.get('character_keywords', '') if self.params else ''
            _has_char_in_scene = '[CHAR]' in prompt
            if char_keywords and not character_reference_b64 and _has_char_in_scene:
                # 이미지 레퍼런스 없이 텍스트 키워드만 있고 [CHAR] 포함 씬 → 묘사 텍스트 사용
                prompt_text = f"Main Character Appearance: {char_keywords}. Action/Scene: {prompt}"
            else:
                prompt_text = prompt
                
            # 사용자 추가 프롬프트 적용
            additional_prompt = self.params.get('additional_prompt', '').strip() if self.params else ''
            if additional_prompt:
                prompt_text += f". Additional Request: {additional_prompt}"
                
            contents = [prompt_text + aspect_instruction]

            # ── 캐릭터 레퍼런스 이미지 처리 ───────────────────────────────────
            # [v7.3.9] [CHAR] 토큰이 있는 씬에만 레퍼런스 이미지 첨부 — 배경·타인 씬엔 주인공 합성 방지
            if character_reference_b64 and _has_char_in_scene:
                try:
                    img_bytes = base64.b64decode(character_reference_b64)
                    ref_image = Image.open(io.BytesIO(img_bytes))

                    if style_mode == 'custom' and not custom_style_kw and not style_suffix:
                        # 화풍 지정 없음 → 캐릭터 이미지의 화풍 그대로 사용
                        char_aspect = (
                            f" Generate this image in {ratio_desc}."
                            " Match the visual art style and aesthetic of the character reference image."
                        )
                        char_ref_prefix = (
                            "The token [CHAR] in the scene description refers to the EXACT character shown in the attached reference image."
                            " Use the reference image's character appearance for [CHAR]."
                            " Do NOT copy the pose, background, or composition of the reference image - generate a completely new scene."
                            " Scene: "
                        )
                    elif style_suffix:
                        # [v5.5.4] 화풍 키워드(style_suffix)에 따라 렌더링 결정
                        # 핵심: 화풍은 style_suffix가 결정 (3D 화풍이면 3D, 2D면 2D)
                        # 캐릭터 레퍼런스는 외모 정보만 제공 - 렌더링 스타일에 영향 금지
                        char_aspect = aspect_instruction
                        char_ref_prefix = (
                            "== CRITICAL ART STYLE REQUIREMENT (ABSOLUTE HIGHEST PRIORITY) =="
                            f" The art style is STRICTLY defined by these keywords: [{style_suffix}]."
                            " You MUST replicate EXACTLY the rendering technique, shading style, line quality,"
                            " color palette approach, and visual aesthetic described by those style keywords."
                            " The character reference image is attached ONLY to identify [CHAR]'s physical features"
                            " (face shape, fur/skin color, body type, clothing, species-specific traits, accessories)."
                            " Extract ONLY those physical appearance traits from the reference."
                            " The reference image's own rendering style, lighting setup, color grading,"
                            " and shading technique are COMPLETELY IRRELEVANT — ignore them entirely."
                            " Re-draw [CHAR] entirely from scratch using ONLY the style keywords above."
                            " [CHAR] in the scene description = the character in the reference image."
                            " Do NOT copy the pose, background, or composition of the reference image — generate a completely new scene."
                            " Scene: "
                        )
                    else:
                        # 화풍 없고 커스텀도 아닌 경우 기본 처리
                        char_aspect = aspect_instruction
                        char_ref_prefix = (
                            "The token [CHAR] in the scene description refers to the EXACT character shown in the attached reference image."
                            " Use the reference image's character appearance for [CHAR], ignoring any other character description in the scene."
                            " Do NOT copy the pose, background, or composition of the reference image - generate a completely new scene."
                            " Scene: "
                        )

                    contents = [
                        ref_image,
                        char_ref_prefix + prompt_text + char_aspect,
                    ]

                except Exception as e:
                    print(f"[VideoMaker WARNING] Failed to attach reference image to Gemini: {e}")
            
            # [v2.9.5] 씬별 전체 프롬프트를 local_errors.log에 기록
            has_ref_img = isinstance(contents[0], Image.Image) if contents else False
            final_text = contents[-1] if contents else ''
            _vm_log(f"[Scene {scene.get('scene_number')}] has_ref_img={has_ref_img} | style_mode={style_mode} | style_suffix={str(style_suffix)[:80]}")
            _vm_log(f"[Scene {scene.get('scene_number')}] FULL_PROMPT: {str(final_text)}")

            # [v7.x.x] 이미지 모델 2단계 fallback: 2.5-flash-image 실패 → 3.1-flash-image-preview
            _IMG_MODELS = ['gemini-2.5-flash-image', 'gemini-3.1-flash-image-preview']
            max_retries = 5
            retry_waits = [10, 15, 20, 30, 45, 60]  # gentler backoff
            _img_gen_done = False
            for _img_model in _IMG_MODELS:
                if _img_gen_done:
                    break
                _all_retries_503 = True
                for attempt in range(max_retries + 1):
                    try:
                        wait_time = retry_waits[min(attempt, len(retry_waits) - 1)]
                        print(f"[VideoMaker Task {self.task_id}] Scene {scene['scene_number']} 이미지 생성 요청 중... (model={_img_model}, 대기 {wait_time}초, 시도 {attempt + 1}/{max_retries + 1})")
                        time.sleep(wait_time)

                        response = client.models.generate_content(
                            model=_img_model,
                            contents=contents,
                            config=types.GenerateContentConfig(
                                response_modalities=["IMAGE"]
                            )
                        )

                        success = False
                        for part in response.parts:
                            if part.inline_data:
                                image_data = part.inline_data.data
                                image = Image.open(io.BytesIO(image_data))
                                image = self._resize_and_crop(image, target_w, target_h)
                                image.save(image_filepath)
                                success = True
                                scene['image_path'] = image_filepath
                                scene['image_failed'] = False
                                narration_text = scene.get('narration', '')
                                self._update_scene_asset(scene['scene_number'], 'image', image_filepath,
                                                         narration=narration_text)
                                _vm_log(f"씬{scene['scene_number']} 이미지 완료: {os.path.basename(image_filepath)} (model={_img_model})", 'INFO')
                                print(f"[VideoMaker Task {self.task_id}] 이미지 생성 완료: {image_filepath} ({target_w}x{target_h})")
                                break

                        if not success:
                            raise Exception("응답에 이미지 데이터가 없습니다.")
                        _img_gen_done = True
                        break  # Success, exit retry loop

                    except Exception as e:
                        error_str = str(e).lower()
                        if not any(k in error_str for k in ['503', '429', 'unavailable', 'capacity', 'quota']):
                            _all_retries_503 = False

                        # All errors are retryable — Gemini can intermittently fail or return empty responses
                        if attempt < max_retries:
                            print(f"[VideoMaker WARN] Scene {scene['scene_number']} 이미지 생성 실패 (시도 {attempt + 1}, model={_img_model}): {e}")
                            print(f"[VideoMaker WARN] 재시도합니다... ({attempt + 2}/{max_retries + 1})")
                            continue

                        # All retries exhausted — try fallback model if 503-like
                        if _all_retries_503 and _img_model != _IMG_MODELS[-1]:
                            print(f"[Image Fallback] {_img_model} {max_retries+1}회 실패 → {_IMG_MODELS[_IMG_MODELS.index(_img_model)+1]} 시도")
                            break  # break inner loop → next model

                        # All models + retries exhausted → dummy 이미지 생성
                        _vm_log(f"씬{scene['scene_number']} 이미지 생성 최종 실패: {e}", 'ERROR')
                        print(f"[VideoMaker ERROR] Gemini Image generation failed for scene {scene['scene_number']}: {e}")
                        print(f"[VideoMaker Task {self.task_id}] API 에러 대응: 임시 더미(Dummy) 백업 이미지를 생성합니다.")

                        # Create a proper-sized solid color dummy image
                        if ratio == '16:9':
                            dummy_size = (1920, 1080)
                        elif ratio == '1:1':
                            dummy_size = (1080, 1080)
                        else:
                            dummy_size = (1080, 1920)
                        colors = ['#1a1a2e', '#16213e', '#0f3460', '#533483', '#2b2d42']
                        color = colors[scene['scene_number'] % len(colors)]
                        dummy_img = Image.new('RGB', dummy_size, color=color)
                        dummy_img.save(image_filepath)
                        scene['image_path'] = image_filepath
                        scene['image_failed'] = True  # Mark as failed for editor retry
                        self._update_scene_asset(scene['scene_number'], 'image', image_filepath, image_failed=True)
                        print(f"[VideoMaker Task {self.task_id}] 더미 이미지 생성 완료: {image_filepath} ({dummy_size[0]}x{dummy_size[1]})")
                        _img_gen_done = True  # dummy지만 처리 완료
                        break
                
        return scenes

    def _generate_videos_grok(self, scenes, ratio, output_dir):
        """Generates video clips via Chrome Extension (grok.com automation).
        All image-to-video conversion is handled by the Chrome extension.
        """
        grok_count = self.params.get('grok_count', 'all')
        if grok_count == '0':
            print(f"[VideoMaker Task {self.task_id}] grok_count=0 → 동영상 생성 스킵")
            return scenes
        return self._enqueue_videos_for_extension(scenes, ratio, output_dir)
        
        return scenes

    def _enqueue_videos_for_extension(self, scenes, ratio, output_dir):
        """Enqueue images for Chrome Extension Grok conversion (free, no API cost).
        Posts items to /api/grok_ext_enqueue, then polls /api/grok_ext_queue until done."""
        
        grok_count = self.params.get('grok_count', 'all')
        if grok_count == '0':
            print(f"[VideoMaker Task {self.task_id}] grok_count=0 → 크롬 확장프로그램 변환 스킵")
            return scenes
        
        if grok_count == 'all' or grok_count is None:
            max_scenes = len(scenes)
        else:
            try:
                max_scenes = int(grok_count)
            except (ValueError, TypeError):
                max_scenes = len(scenes)
        
        # Build queue items
        queue_items = []
        for scene in scenes:
            if not scene.get('image_path') or not os.path.exists(scene['image_path']):
                continue
            scene_num = scene['scene_number']
            if scene_num > max_scenes:
                continue
            
            # Image URL relative to static folder
            image_url = f"/static/outputs/{self.task_id}/scene_{scene_num}.png"
            # [v7.4.4] image_prompt 가 dict 로 와도 + 연산자 TypeError 안 나도록 강제 변환
            prompt = self._coerce_str(scene.get('image_prompt', '')) + " Gentle cinematic camera movement, slow and smooth animation."
            
            # Auto-select duration based on narration length (5s or 10s)
            ext_duration = '10'
            audio_path = scene.get('audio_path')
            if audio_path and os.path.exists(audio_path):
                try:
                    import subprocess as _sub3, re as _re3
                    _ff3 = shutil.which("ffmpeg") or "ffmpeg"
                    try:
                        import imageio_ffmpeg
                        _ff3 = imageio_ffmpeg.get_ffmpeg_exe()
                    except Exception:
                        pass
                    _r3 = _sub3.run([_ff3, "-i", audio_path, "-hide_banner"],
                                    capture_output=True, timeout=10)
                    _m3 = _re3.search(r'Duration:\s*(\d+):(\d+):(\d+)\.(\d+)',
                                      _r3.stderr.decode('utf-8', errors='replace'))
                    narr_dur = (int(_m3.group(1))*3600 + int(_m3.group(2))*60 + int(_m3.group(3)) + int(_m3.group(4))/100.0) if _m3 else 5.0
                    ext_duration = '5' if narr_dur <= 5 else '10'
                    print(f"[VideoMaker Task {self.task_id}] Scene {scene_num}: 나레이션 {narr_dur:.1f}초 → Grok {ext_duration}초 선택")
                except Exception:
                    ext_duration = '10'
            
            queue_items.append({
                'task_id': self.task_id,
                'scene_number': scene_num,
                'image_url': image_url,
                'prompt': prompt,
                'duration': ext_duration,
                'ratio': ratio,
                'resolution': '480p',
                'status': 'pending',
            })
        
        if not queue_items:
            print(f"[VideoMaker Task {self.task_id}] 크롬 확장프로그램: 변환할 씬이 없습니다.")
            return scenes
        
        # 동적 포트 사용 (app_local.py가 _server_port를 주입, fallback: 7070)
        _port = self.params.get('_server_port', '7070')
        server_url = f"http://localhost:{_port}"
        try:
            resp = requests.post(f"{server_url}/api/grok_ext_enqueue", json={'items': queue_items}, timeout=10)
            result = resp.json()
            if result.get('success'):
                print(f"[VideoMaker Task {self.task_id}] 크롬 확장프로그램 큐에 {len(queue_items)}개 씬 등록 완료")
            else:
                print(f"[VideoMaker Task {self.task_id}] 큐 등록 실패: {result.get('error')}")
                return scenes
        except Exception as e:
            print(f"[VideoMaker Task {self.task_id}] 크롬 확장프로그램 큐 등록 실패: {e}")
            return scenes
        
        # Poll for completion (timeout: 10 minutes per scene)
        total_timeout = len(queue_items) * 600  # 10 min per scene
        poll_interval = 10  # seconds
        elapsed = 0
        
        self._update_status(72, f"크롬 확장프로그램이 {len(queue_items)}개 씬을 변환 중... (grok.com 탭 확인)")
        
        while elapsed < total_timeout:
            self._check_abort()
            time.sleep(poll_interval)
            elapsed += poll_interval
            
            try:
                resp = requests.get(f"{server_url}/api/grok_ext_queue", timeout=10)
                data = resp.json()
                
                if not data.get('success'):
                    continue
                
                queue = data.get('queue', [])
                # Filter our task items
                our_items = [q for q in queue if q.get('task_id') == self.task_id]
                done_count = sum(1 for q in our_items if q.get('status') == 'done')
                total = len(queue_items)
                
                progress = 70 + int((done_count / total) * 20) if total > 0 else 90
                self._update_status(progress, f"크롬 확장프로그램: {done_count}/{total} 씬 변환 완료")
                
                if done_count >= total:
                    print(f"[VideoMaker Task {self.task_id}] 크롬 확장프로그램 변환 완료! ({done_count}/{total})")
                    # Update scene video paths
                    for scene in scenes:
                        scene_num = scene['scene_number']
                        video_path = os.path.join(output_dir, f"scene_{scene_num}_grok.mp4")
                        if os.path.exists(video_path):
                            scene['video_path'] = video_path
                            scene['video_failed'] = False
                            self._update_scene_asset(scene_num, 'video', video_path)
                    return scenes
                    
            except Exception as e:
                print(f"[VideoMaker Task {self.task_id}] 큐 폴링 오류: {e}")
        
        # Timeout - use whatever we have
        print(f"[VideoMaker Task {self.task_id}] 크롬 확장프로그램 타임아웃. 완료된 씬만 사용합니다.")
        for scene in scenes:
            scene_num = scene['scene_number']
            video_path = os.path.join(output_dir, f"scene_{scene_num}_grok.mp4")
            if os.path.exists(video_path):
                scene['video_path'] = video_path
                scene['video_failed'] = False
                self._update_scene_asset(scene_num, 'video', video_path)
        
        return scenes

    # ═══════════════════════════════════════════════════════════════════════
    # 숏폼 전용 자막 함수: Whisper 단어를 직접 자막 단위로 사용
    # Gemini 분할 없음 → 매칭 실패 원천 불가능, 타이밍 100% Whisper 원본
    # ═══════════════════════════════════════════════════════════════════════
    def _get_subtitle_filter_shorts(self, narration, w, h, ratio, clip_duration=None,
                                     user_phrases=None, timing_path=None, time_offset=0.0,
                                     prev_scene_last_phrase=None, full_audio_word_list=None,
                                     narration_abs_start=None, narration_abs_end=None):
        """숏폼 전용: Whisper 단어 = 자막 단위. 매칭 과정 없음.
        Returns: (filter_string, temp_files, last_phrase_text)"""
        if (not narration or not narration.strip()) and not user_phrases:
            return "", None, None

        import tempfile
        import shutil
        import re as _re_sub

        # ── 한글 폰트 찾기 (longform과 동일) ──
        font_path = None
        temp_font_path = None
        # [mac] _find_system_korean_font 헬퍼로 통일 (Windows/macOS/Linux 자동 분기 + 번들 폴백)
        font_path = _find_system_korean_font(prefer_bold=True) or None
        if not font_path:
            project_font = os.path.join(os.path.dirname(__file__), 'static', 'fonts', 'NanumGothic-ExtraBold.ttf')
            if os.path.exists(project_font):
                try:
                    project_font.encode('ascii')
                    font_path = project_font
                except UnicodeEncodeError:
                    temp_font_dir = tempfile.mkdtemp(prefix='ffmpeg_font_')
                    temp_font_path = os.path.join(temp_font_dir, 'subtitle_font.ttf')
                    shutil.copy2(project_font, temp_font_path)
                    font_path = temp_font_path

        # ── Jua 폰트 (숏폼 전용) ──
        shorts_font_path = None
        jua_font = os.path.join(os.path.dirname(__file__), 'static', 'fonts', 'Jua-Regular.ttf')
        if os.path.exists(jua_font):
            try:
                jua_font.encode('ascii')
                shorts_font_path = jua_font
            except UnicodeEncodeError:
                temp_font_dir2 = tempfile.mkdtemp(prefix='ffmpeg_jua_')
                shorts_font_path = os.path.join(temp_font_dir2, 'jua_font.ttf')
                shutil.copy2(jua_font, shorts_font_path)
        active_font = shorts_font_path or font_path

        # ── 폰트 크기/위치 (숏폼) ──
        font_size = int(w * 0.09)  # 숏폼 기본 크기
        y_pos = "(h-text_h)/2"

        # ── FFmpeg 경로 이스케이프 ──
        def _ffmpeg_escape_path(path):
            if not path: return path
            abs_path = os.path.abspath(path)
            safe = abs_path.replace("\\", "/")
            safe = safe.replace(":", "\\:")
            return safe

        temp_files = []
        clip_dur = clip_duration or 5.0

        # ═══ 핵심: Whisper 단어를 직접 자막으로 사용 ═══
        phrase_timings = []  # [(text, start, end), ...]
        _is_whisper_absolute = False  # True면 절대시간, False면 씬 상대시간 (time_offset 필요)

        # 절대좌표 모드 판정
        use_absolute = (
            full_audio_word_list
            and narration_abs_start is not None
            and narration_abs_end is not None
        )

        # user_phrases → 텍스트 추출 (Whisper 매핑에 사용)
        _user_phrase_texts = None
        if user_phrases and isinstance(user_phrases, list) and len(user_phrases) > 0:
            _user_phrase_texts = []
            for up in user_phrases:
                txt = up.get('text', '') if isinstance(up, dict) else str(up)
                if txt.strip():
                    _user_phrase_texts.append(txt.strip())

        # ★ user_phrases에 start/end 타임스탬프가 이미 있으면 직접 phrase_timings로 사용
        # (render_from_scenes에서 globalSubPhrases 기반으로 절대 타임스탬프를 전달한 경우)
        if user_phrases and isinstance(user_phrases, list) and len(user_phrases) > 0:
            _first = user_phrases[0] if isinstance(user_phrases[0], dict) else {}
            if 'start' in _first and 'end' in _first:
                _pre_timed = [
                    (up.get('text','').strip(), float(up.get('start',0)), float(up.get('end',0)))
                    for up in user_phrases
                    if isinstance(up, dict) and up.get('text','').strip()
                    and float(up.get('end',0)) > float(up.get('start',0))
                ]
                if _pre_timed:
                    phrase_timings = _pre_timed
                    _is_whisper_absolute = True  # 절대 타임스탬프 → time_offset 불필요
                    _user_phrase_texts = None    # ★ elif _user_phrase_texts 블록이 균등분배로 덮어쓰지 않도록 초기화
                    print(f"[VideoMaker] Shorts pre-timed user_phrases 직접 사용: {len(phrase_timings)}구절")

        # ── Whisper 절대좌표가 있으면: user_phrases든 Gemini든 Whisper 타이밍 매핑 ──
        if use_absolute:
            # ★ 이 씬에 해당하는 Whisper 단어 추출 (절대 시간 유지!)
            # narration_abs_start를 빼지 않음 → Whisper 절대 타임스탬프 그대로 사용
            # → _full_narration.mp3가 오디오 트랙이므로 t = Whisper 절대 시간
            # [싱크 원복 v1.0.70] 글자수 기반 순차매칭(v1.0.69)이 싱크 악화 → 기존 단어수 비례분배로 복원
            # [싱크 수정 v1.0.71] 이전 씬 꼬리 Whisper 단어 제외
            # 원인: narration_abs_start가 이전 씬의 마지막 Whisper 단어 start와 겹쳐
            #       이전 씬 텍스트가 새 씬 [0]번 자막으로 표시되는 오버랩 발생
            # 해결: 첫 씬(0초)이 아닌 경우 +0.05초 마진으로 이전 씬 꼬리 확실히 제외
            filter_start = narration_abs_start + 0.05 if narration_abs_start > 0 else 0.0
            scene_word_times = [
                (w_item['start'], w_item['end'])
                for w_item in full_audio_word_list
                if filter_start <= w_item['start'] < narration_abs_end
                and w_item['text'].strip()
            ]

            import re as _re_split
            clean_narration = narration.strip().rstrip('.')

            # ── 구문 목록 결정: user_phrases 우선, 없으면 Gemini/기계적 분할 ──
            if _user_phrase_texts and len(_user_phrase_texts) > 0:
                nar_phrases = _user_phrase_texts
                print(f"[VideoMaker] Shorts user_phrases → Whisper 타이밍 매핑 ({len(nar_phrases)} phrases)")
            else:
                # Gemini로 나레이션을 의미 단위로 분할 (숏폼 전용)
                text_for_split = clean_narration
                max_chars = 8
                _is_kr = bool(_re_split.search(r'[\uAC00-\uD7AF]', text_for_split))
                if not _is_kr:
                    max_chars = 18

                nar_phrases = None
                api_key = self._get_gemini_key()
                if api_key and len(text_for_split) > max_chars:
                    try:
                        from google import genai
                        from google.genai import types
                        split_prompt = f"""다음 나레이션을 숏폼 자막용으로 줄 나누기 해주세요.

[줄 나누기 규칙 - 숏폼]
1. 의미 단위(주어/목적어/서술어)로 짧게 끊을 것
2. 한 줄당 공백 포함 {max_chars}자를 절대 넘지 말 것
3. 각 줄을 한 줄에 하나씩 출력할 것
4. 줄 번호, 설명, 따옴표 등 없이 순수 텍스트만 출력
5. 원문의 단어를 절대 바꾸거나 빠뜨리지 말 것
6. 조사(은/는/이/가/을/를/에서/의 등)는 앞 단어에 붙여서 같은 줄에 유지
7. 의존 명사/형태소(건, 것, 걸, 게, 점, 데, 줄, 수, 듯, 때)는 반드시 앞 단어와 같은 줄에 유지
8. 줄 시작이 조사나 의존 형태소로 시작하면 안 됨

[키워드 강조 규칙]
시청자의 시선을 사로잡는 핵심 키워드에 (괄호)를 씌워주세요:
- 숫자/수량 (예: 36시간 -> (36시간))
- 강렬한 명사/동사 (예: 전쟁, 폭발, 충격, 비밀)
- 감정적 임팩트 단어 (예: 망치고, 곤두박질)
- 한 줄에 최대 1개만 강조
- 강조 키워드는 반드시 별도 줄로 분리
- 키워드에 붙은 조사는 키워드와 함께 같은 줄에 유지
- 강조 괄호 포함하여 {max_chars}자 제한 적용

[나레이션]
{text_for_split}"""

                        client = genai.Client(api_key=api_key)
                        response = _gemini_call_with_fallback(
                            client, "gemini-2.5-flash",
                            contents=split_prompt,
                            config=types.GenerateContentConfig(
                                temperature=0.1,
                                thinking_config=types.ThinkingConfig(thinking_budget=0),
                            )
                        )
                        if response and response.text:
                            lines = [l.strip() for l in response.text.strip().split('\n') if l.strip()]
                            clean_lines = [_re_split.sub(r'[()]', '', l) for l in lines]
                            combined = ''.join(clean_lines).replace(' ', '')
                            original_clean = text_for_split.replace(' ', '')
                            if lines and all(len(cl) <= max_chars + 2 for cl in clean_lines) and len(original_clean) * 0.9 <= len(combined) <= len(original_clean) * 1.1:
                                nar_phrases = lines
                                print(f"[VideoMaker] Shorts Gemini split OK ({len(lines)} lines)")
                            else:
                                over = [f'"{l}"({len(l)})' for l in lines if len(l) > max_chars]
                                print(f"[VideoMaker] Shorts Gemini validation failed (over: {over}). Fallback.")
                    except Exception as e:
                        print(f"[VideoMaker] Shorts Gemini split failed: {e}. Fallback.")

                # Fallback: 기계적 max_chars자 분할
                if not nar_phrases:
                    nar_words = clean_narration.split()
                    nar_phrases = []
                    buf = ''
                    for w in nar_words:
                        test = (buf + ' ' + w).strip() if buf else w
                        clean_test = _re_split.sub(r'[\s,.?!]+', '', test)
                        if len(clean_test) <= max_chars:
                            buf = test
                        else:
                            if buf:
                                nar_phrases.append(buf)
                            buf = w
                    if buf:
                        nar_phrases.append(buf)
                    print(f"[VideoMaker] Shorts mechanical fallback ({len(nar_phrases)} phrases)")

                # ═══ Remove duplicate trailing phrases (Gemini echo bug) ═══
                if nar_phrases and len(nar_phrases) >= 2:
                    _last_c = _re_split.sub(r'[()\s]', '', nar_phrases[-1])
                    _prev_c = _re_split.sub(r'[()\s]', '', nar_phrases[-2])
                    if _last_c and _prev_c.endswith(_last_c):
                        print(f"[VideoMaker] Shorts removed duplicate trailing phrase: '{nar_phrases[-1]}'")
                        nar_phrases.pop()

            # ═══ 핵심: 구문 → Whisper 타이밍 매핑 ═══
            # [싱크 히스토리]
            # v1.0.59: 글자수 기반 매칭 도입 (longform용)
            # v1.0.69: 숏폼에 글자수 순차매칭 적용 → 싱크 오히려 악화 (원인: Whisper 텍스트와 나레이션 텍스트의 글자 분포 불일치)
            # v1.0.70: 단어수 비례분배로 원복 (검증된 안정 방식)
            # v1.0.71: edge case 수정 — 이전 씬 오버랩 제거, 마지막 구문 전체 할당, 0초 자막 보장
            # v1.0.99: 누적 Whisper 텍스트 기반 매칭으로 교체
            #          scene_word_times: (text, start, end) 형식
            #          Whisper 전사 텍스트를 구문별로 누적 매칭 → 한국어에서 훨씬 정확한 싱크
            if scene_word_times and nar_phrases:
                n_wh = len(scene_word_times)

                # ── 텍스트 기반 누적 매칭 (v1.0.99) ──
                # scene_word_times: (text, start, end)
                # Whisper 단어들을 순서대로 누적하며 각 나레이션 구문이 어느 Whisper 단어에서 끝나는지 탐색

                def _strip_for_match(t):
                    """공백/구두점/강조괄호 제거 → 순수 음절 비교용"""
                    return _re_split.sub(r'[()'r"\s,.?!:;~]+", '', t)

                # Whisper 누적 문자 길이 목록
                wh_clean_texts = [_strip_for_match(w[0]) for w in scene_word_times]
                wh_cumulative_chars = []
                acc = 0
                for wt in wh_clean_texts:
                    acc += max(1, len(wt))
                    wh_cumulative_chars.append(acc)
                total_wh_chars = acc

                # 나레이션 구문 누적 문자 길이
                nar_clean = [_strip_for_match(_re_split.sub(r'[()]+', '', p)) for p in nar_phrases]
                nar_cumulative_chars = []
                acc2 = 0
                for nc in nar_clean:
                    acc2 += max(1, len(nc))
                    nar_cumulative_chars.append(acc2)
                total_nar_chars = acc2

                if total_wh_chars > 0 and total_nar_chars > 0:
                    # 각 구문 끝 나레이션 비율 → 대응하는 Whisper 단어 인덱스
                    nar_cursor_wh = 0
                    for i, phrase in enumerate(nar_phrases):
                        nar_end_ratio = nar_cumulative_chars[i] / total_nar_chars
                        wh_start_idx = nar_cursor_wh
                        target_chars = nar_end_ratio * total_wh_chars

                        # target_chars를 초과하는 첫 Whisper 단어 인덱스 탐색
                        wh_end_idx = wh_start_idx
                        for j in range(wh_start_idx, n_wh):
                            wh_end_idx = j
                            if wh_cumulative_chars[j] >= target_chars:
                                break

                        # 마지막 구문은 Whisper 끝까지 모두 할당
                        if i == len(nar_phrases) - 1:
                            wh_end_idx = n_wh - 1

                        # 범위 클램프
                        wh_start_idx = max(0, min(wh_start_idx, n_wh - 1))
                        wh_end_idx = max(wh_start_idx, min(wh_end_idx, n_wh - 1))

                        # scene_word_times: (text, start, end)
                        s = scene_word_times[wh_start_idx][1]
                        e = scene_word_times[wh_end_idx][2]
                        phrase_timings.append((phrase, max(0.0, s), e))

                        nar_cursor_wh = wh_end_idx + 1
                        if nar_cursor_wh >= n_wh:
                            # Whisper 단어 소진 → 나머지 구문은 마지막 단어 타이밍 사용
                            last_s = scene_word_times[n_wh - 1][1]
                            last_e = scene_word_times[n_wh - 1][2]
                            for j2 in range(i + 1, len(nar_phrases)):
                                phrase_timings.append((nar_phrases[j2], last_s, last_e))
                            break

                    _src = 'user_phrases' if _user_phrase_texts else 'Gemini'
                    print(f"[VideoMaker] ★ Shorts {_src}+Whisper: {len(phrase_timings)} phrases "
                          f"(cumulative text match v1.0.99, {n_wh} Whisper-words)")
                else:
                    # Whisper 텍스트 없음 → 비례분배(단어수) 폴백
                    phrase_word_counts = []
                    for phrase in nar_phrases:
                        pc = _re_split.sub(r'[()]+', '', phrase)
                        phrase_word_counts.append(max(1, len(pc.split())))
                    total_nar_words = sum(phrase_word_counts)
                    nar_cursor = 0
                    for i, phrase in enumerate(nar_phrases):
                        n_pw = phrase_word_counts[i]
                        if i == len(nar_phrases) - 1:
                            wh_start = round(nar_cursor / total_nar_words * n_wh)
                            wh_end = n_wh - 1
                        else:
                            wh_start = round(nar_cursor / total_nar_words * n_wh)
                            wh_end = round((nar_cursor + n_pw) / total_nar_words * n_wh) - 1
                        nar_cursor += n_pw
                        wh_start = max(0, min(wh_start, n_wh - 1))
                        wh_end = max(wh_start, min(wh_end, n_wh - 1))
                        s = scene_word_times[wh_start][1]
                        e = scene_word_times[wh_end][2]
                        phrase_timings.append((phrase, max(0.0, s), e))
                    _src = 'user_phrases' if _user_phrase_texts else 'Gemini'
                    print(f"[VideoMaker] Shorts {_src}+Whisper: {len(phrase_timings)} phrases "
                          f"(proportional fallback, no Whisper text)")

                # 겹침 방지 (씬 내)
                for i in range(1, len(phrase_timings)):
                    p, s, e = phrase_timings[i]
                    prev_end = phrase_timings[i-1][2]
                    if s < prev_end:
                        s = prev_end
                    if e <= s:
                        e = s + 0.3
                    phrase_timings[i] = (p, s, e)

                # 겹침 방지 후 최종 최소 표시시간 보장
                for i in range(len(phrase_timings)):
                    p, s, e = phrase_timings[i]
                    if e - s < 0.2:
                        phrase_timings[i] = (p, s, s + 0.3)

                _is_whisper_absolute = True  # ★ Whisper 절대 시간 사용 중 → time_offset 불필요

            elif nar_phrases:
                # Whisper 단어 없음 → 나레이션 구문을 비례 분배
                n = len(nar_phrases)
                dur_each = clip_dur / n
                for i, phrase in enumerate(nar_phrases):
                    phrase_timings.append((phrase, round(i * dur_each, 3), round((i + 1) * dur_each, 3)))
                print(f"[VideoMaker] Shorts narration-only fallback: {len(phrase_timings)} phrases")

        # user_phrases + Whisper 없음 → 클립 길이 균등 분배 (최후 수단)
        elif _user_phrase_texts and len(_user_phrase_texts) > 0:
            n = len(_user_phrase_texts)
            dur_each = clip_dur / n
            for i, txt in enumerate(_user_phrase_texts):
                phrase_timings.append((txt, round(i * dur_each, 3), round((i + 1) * dur_each, 3)))
            print(f"[VideoMaker] Shorts user_phrases (no Whisper): {len(phrase_timings)} phrases")

        # Fallback: per-scene Whisper 타이밍
        if not phrase_timings and timing_path and os.path.exists(timing_path):
            try:
                import json
                with open(timing_path, 'r', encoding='utf-8') as f:
                    timing_data = json.load(f)
                w_list = [(w['text'].strip(), w['start'], w['end'])
                          for w in timing_data if w.get('text', '').strip()]
                if w_list:
                    merged = []
                    buf_text, buf_start, buf_end = w_list[0]
                    for i in range(1, len(w_list)):
                        wt, ws, we = w_list[i]
                        clean_combined = _re_sub.sub(r'[\s,.?!]+', '', buf_text + wt)
                        if len(clean_combined) <= 8:
                            buf_text += ' ' + wt
                            buf_end = we
                        else:
                            merged.append((buf_text, buf_start, buf_end))
                            buf_text, buf_start, buf_end = wt, ws, we
                    merged.append((buf_text, buf_start, buf_end))
                    phrase_timings = [(p, round(s, 3), round(e, 3)) for p, s, e in merged]
                    print(f"[VideoMaker] Shorts fallback-Whisper: {len(phrase_timings)} phrases")
            except Exception as e:
                print(f"[VideoMaker] Shorts Whisper fallback error: {e}")

        # 최종 Fallback: 비례 분배
        if not phrase_timings:
            text = narration.strip()
            words = text.split()
            n = max(1, len(words))
            dur_each = clip_dur / n
            for i, word in enumerate(words):
                phrase_timings.append((word, round(i * dur_each, 3), round((i + 1) * dur_each, 3)))
            print(f"[VideoMaker] Shorts proportional fallback: {len(phrase_timings)} words")

        # 0-duration 최소 보장
        phrase_timings = [(p, s, max(e, s + 0.3)) for p, s, e in phrase_timings]

        last_phrase_text = phrase_timings[-1][0] if phrase_timings else None

        # ── 디버그 로그 ──
        try:
            import sys as _sys_dbg
            if getattr(_sys_dbg, 'frozen', False):
                _dbg_dir = os.path.join(os.path.dirname(_sys_dbg.executable), 'logs')
            else:
                _dbg_dir = os.path.join(os.path.dirname(__file__), 'logs')
            os.makedirs(_dbg_dir, exist_ok=True)
            debug_log = os.path.join(_dbg_dir, 'subtitle_debug.log')
            with open(debug_log, 'a', encoding='utf-8') as dbg:
                dbg.write(f"\n=== Subtitle timing log (time_offset={time_offset:.3f}s, clip_duration={clip_duration}) ===\n")
                dbg.write(f"Narration: {narration[:60]}...\n")
                # 어떤 경로로 타이밍이 결정됐는지 기록
                _swt = locals().get('scene_word_times', [])
                if use_absolute and _swt:
                    _method = f'narration-text + whisper-timing ({len(_swt)} slots)'
                elif use_absolute:
                    _method = 'narration-only (no whisper words in range)'
                else:
                    _method = 'proportional-fallback (no absolute coords)'
                dbg.write(f"Timing method: {_method}\n")
                for pi, (p, s, e) in enumerate(phrase_timings):
                    dbg.write(f"  [{pi}] abs:{s:.3f}~{e:.3f} ({e-s:.2f}s): {p[:40]}\n")
        except: pass

        # ── FFmpeg drawtext 필터 생성 ──
        drawtext_parts = []
        for phrase, start_t, end_t in phrase_timings:
            # Whisper 절대 시간이면 그대로, fallback(씬 상대)이면 time_offset 더함
            if _is_whisper_absolute:
                abs_start = start_t
                abs_end = end_t
            else:
                abs_start = start_t + time_offset
                abs_end = end_t + time_offset

            # 마침표 제거
            display_phrase = phrase.rstrip('.')
            if not display_phrase.strip():
                display_phrase = phrase

            # (키워드) 강조 감지 → 노란색 처리
            has_emphasis = bool(_re_sub.search(r'\([^)]+\)', display_phrase))
            text_color = '#FFD700' if has_emphasis else 'white'
            # 괄호 제거 (FFmpeg 표시용)
            display_phrase = display_phrase.replace('(', '').replace(')', '')

            display_phrase = display_phrase.replace('\u2026', '...').replace('\u2014', '-').replace('\u2013', '-')
            display_phrase = display_phrase.replace('\u201c', '"').replace('\u201d', '"')
            display_phrase = display_phrase.replace('\u2018', "'").replace('\u2019', "'")
            display_phrase = display_phrase.replace('\u300c', '"').replace('\u300d', '"')
            display_phrase = display_phrase.replace('\u300e', '"').replace('\u300f', '"')
            display_phrase = display_phrase.replace('\u2015', '-').replace('\u2012', '-')
            display_phrase = display_phrase.replace('\u200b', '').replace('\u200c', '').replace('\u200d', '')
            display_phrase = display_phrase.replace('\ufeff', '').replace('\u00ad', '')
            display_phrase = _re_sub.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', display_phrase)
            display_phrase = _re_sub.sub(r'[\U00010000-\U0010FFFF]', '', display_phrase)
            display_phrase = _re_sub.sub(r'[\u0300-\u036f\u20d0-\u20ff]', '', display_phrase)
            display_phrase = _re_sub.sub(r'(?<![\uAC00-\uD7AF])[\u3131-\u3163](?![\uAC00-\uD7AF])', '', display_phrase)
            display_phrase = display_phrase.replace('{', '').replace('}', '').replace('[', '').replace(']', '')
            display_phrase = display_phrase.rstrip('.')
            display_phrase = ' '.join(display_phrase.split())
            if not display_phrase.strip():
                continue

            # UTF-8 BOM 텍스트 파일
            txt_file = tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False, encoding='utf-8-sig')
            txt_file.write(display_phrase)
            txt_file.close()
            temp_files.append(txt_file.name)

            safe_textfile = _ffmpeg_escape_path(txt_file.name)
            fade_in_dur = 0.15

            if active_font:
                safe_font = _ffmpeg_escape_path(active_font)
                alpha_expr = f"if(lt(t-{abs_start:.2f}\\,{fade_in_dur})\\,(t-{abs_start:.2f})/{fade_in_dur}\\,1)"
                dt = (
                    f"drawtext=fontfile='{safe_font}'"
                    f":textfile='{safe_textfile}'"
                    f":expansion=none"
                    f":fontsize={font_size}"
                    f":fontcolor={text_color}"
                    f":alpha='{alpha_expr}'"
                    f":text_shaping=1"
                    f":shadowcolor=black@0.9:shadowx=4:shadowy=4"
                    f":borderw=6:bordercolor=black@0.8"
                    f":line_spacing=8"
                    f":x=(w-text_w)/2:y={y_pos}"
                    f":enable='between(t,{abs_start:.2f},{abs_end:.2f})'"
                )
            else:
                alpha_expr = f"if(lt(t-{abs_start:.2f}\\,{fade_in_dur})\\,(t-{abs_start:.2f})/{fade_in_dur}\\,1)"
                dt = (
                    f"drawtext=textfile='{safe_textfile}'"
                    f":expansion=none"
                    f":fontsize={font_size}"
                    f":fontcolor={text_color}"
                    f":alpha='{alpha_expr}'"
                    f":text_shaping=1"
                    f":shadowcolor=black@0.9:shadowx=4:shadowy=4"
                    f":borderw=6:bordercolor=black@0.8"
                    f":line_spacing=8"
                    f":x=(w-text_w)/2:y={y_pos}"
                    f":enable='between(t,{abs_start:.2f},{abs_end:.2f})'"
                )
            drawtext_parts.append(dt)

        if temp_font_path:
            temp_files.append(temp_font_path)

        full_filter = ",".join(drawtext_parts)
        print(f"[VideoMaker] Shorts subtitle: {len(drawtext_parts)} phrases, font={active_font}")
        return full_filter, temp_files, last_phrase_text

    def _get_subtitle_filter_longform(self, narration, w, h, ratio, clip_duration=None, user_phrases=None, timing_path=None, time_offset=0.0, prev_scene_last_phrase=None, full_audio_word_list=None, narration_abs_start=None, narration_abs_end=None):
        """Generate FFmpeg drawtext filter for subtitle overlay.
        Uses phrase-by-phrase switching for rhythmic Shorts-style subtitles.
        Each phrase appears and disappears individually with enable=between(t,start,end).
        If user_phrases is provided (list of {text, effect}), skip AI splitting and use them directly.
        Returns: (filter_string, temp_files, last_phrase_text)"""
        if not narration or not narration.strip():
            return "", None, None
        
        import tempfile
        import shutil
        import re as _re_sub
        
        # ═══ Find Korean font ═══
        # IMPORTANT: FFmpeg drawtext cannot handle non-ASCII chars in fontfile path.
        # On Windows, prefer system fonts (C:\Windows\Fonts has ASCII path).
        # If using project font, copy to temp dir with ASCII-only path.
        font_path = None
        temp_font_path = None  # Track if we copied to temp
        
        # 1) System fonts FIRST (ASCII-safe paths)
        # [mac] _find_system_korean_font 헬퍼로 통일 (Windows/macOS/Linux 분기 일원화)
        _sys_font = _find_system_korean_font(prefer_bold=True)
        if _sys_font and os.path.exists(_sys_font):
            font_path = _sys_font
            print(f"[VideoMaker] Using system font (ASCII-safe): {_sys_font}")
        
        # 2) Project font as fallback — copy to ASCII temp path if needed
        if not font_path:
            project_font = os.path.join(os.path.dirname(__file__), 'static', 'fonts', 'NanumGothic-ExtraBold.ttf')
            if os.path.exists(project_font):
                # Check if path contains non-ASCII characters
                try:
                    project_font.encode('ascii')
                    font_path = project_font  # Path is ASCII-safe
                    print(f"[VideoMaker] Using project font: {project_font}")
                except UnicodeEncodeError:
                    # Path has non-ASCII chars — copy to temp dir
                    temp_font_dir = tempfile.mkdtemp(prefix='ffmpeg_font_')
                    temp_font_path = os.path.join(temp_font_dir, 'subtitle_font.ttf')
                    shutil.copy2(project_font, temp_font_path)
                    font_path = temp_font_path
                    print(f"[VideoMaker] Copied font to ASCII-safe temp: {temp_font_path}")
        
        if not font_path:
            print(f"[VideoMaker] WARNING: No Korean font found! Subtitles will use default font (Korean may show as squares)")
        
        # ═══ Sanitize text (emphasis parsing happens AFTER Gemini split) ═══
        text_content = narration.strip()
        text_content = text_content.replace('\u201c', '"').replace('\u201d', '"')
        text_content = text_content.replace('\u2018', "'").replace('\u2019', "'")
        text_content = text_content.replace('\u2026', '...')
        text_content = text_content.replace('\u200b', '').replace('\ufeff', '')
        text_content = _re_sub.sub(r'[\U00010000-\U0010FFFF]', '', text_content)
        text_content = _re_sub.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', text_content)
        
        # Pre-existing emphasis from user input (will be merged with Gemini's later)
        user_emphasis = _re_sub.findall(r'\(([^)]+)\)', text_content)
        text_content = _re_sub.sub(r'\(([^)]+)\)', r'\1', text_content)
        
        # ═══ Split narration into semantic unit phrases ═══
        korean_count = len(_re_sub.findall(r'[\uAC00-\uD7AF\u3131-\u3163\u1100-\u11FF]', text_content))
        japanese_count = len(_re_sub.findall(r'[\u3040-\u309F\u30A0-\u30FF\u4E00-\u9FFF\u3400-\u4DBF]', text_content))  # 히라가나/가타카나/한자
        latin_count = len(_re_sub.findall(r'[a-zA-Z]', text_content))
        fullwidth_count = korean_count + japanese_count  # 전각 문자 (한글 + 일본어)
        total_alpha = fullwidth_count + latin_count
        is_korean = (fullwidth_count > latin_count) if total_alpha > 0 else True  # 전각 문자 우세 시 한글 모드
        
        # ═══ max_chars: 롱폼 전용 (숏폼은 _get_subtitle_filter_shorts에서 별도 처리) ═══
        # 전각(한글/일본어): 글자당 ~54px → 1892px / 54 ≈ 35자 → 안전하게 34자
        # 반각(영문):       글자당 ~30px → 1892px / 30 ≈ 63자 → 안전하게 60자
        if is_korean:
            max_chars = 34   # 전각 기준 화면(1920px) 최대 수용
        else:
            max_chars = 60   # 반각 기준
        
        # ═══ User-defined phrases override AI splitting ═══
        if user_phrases and isinstance(user_phrases, list) and len(user_phrases) > 0:
            phrases = [p.get('text', '').strip() for p in user_phrases if p.get('text', '').strip()]
            print(f"[VideoMaker] Using {len(phrases)} user-defined subtitle phrases")
        elif is_korean:
            # ── Korean: Gemini AI semantic-unit splitting (롱폼 전용) ──
            # Use Gemini to split narration into semantic lines
            # Falls back to greedy space-based merging if Gemini fails.
            gemini_phrases = None
            api_key = self._get_gemini_key()
            if api_key and len(text_content) > max_chars:
                try:
                    split_prompt = f"""다음 나레이션을 롱폼(16:9) 자막용으로 줄 나누기 해주세요.

[줄 나누기 규칙 - 롱폼]
1. 의미가 완성되는 절(clause) 또는 문장 단위로 끊을 것
2. 한 줄당 공백 포함 {max_chars}자를 절대 넘지 말 것 (이 규칙이 최우선)
3. 가능하면 한 줄에 하나의 완전한 의미를 담을 것 (너무 짧게 끊지 않기)
4. 각 줄을 한 줄에 하나씩 출력할 것
5. 줄 번호, 설명, 따옴표 등 없이 순수 텍스트만 출력
6. 원문의 단어를 절대 바꾸거나 빠뜨리지 말 것
7. 조사(은/는/이/가/을/를/에서/의 등)는 앞 단어에 붙여서 같은 줄에 유지
8. 쉼표(,)나 마침표(.)가 자연스러운 끊김 포인트
9. {max_chars}자가 넘으면 반드시 줄을 나눌 것 — 화면 밖으로 넘치면 안 됨

[키워드 강조 규칙]
핵심 키워드에 (괄호)를 씌워주세요:
- 숫자/수량, 강렬한 명사/동사, 감정적 임팩트 단어
- 한 줄에 최대 1개만 강조
- 강조 괄호 포함하여 {max_chars}자 제한 적용

[나레이션]
{text_content}"""
                    client = genai.Client(api_key=api_key)
                    response = _gemini_call_with_fallback(
                        client, "gemini-2.5-flash",
                        contents=split_prompt,
                        config=types.GenerateContentConfig(
                            temperature=0.1,
                            thinking_config=types.ThinkingConfig(thinking_budget=0),
                        )
                    )
                    if response and response.text:
                        lines = [l.strip() for l in response.text.strip().split('\n') if l.strip()]
                        # Validate: all lines ≤ max_chars (after removing emphasis parens), and combined text ≈ original
                        # 롱폼은 자연스러운 절(clause) 단위로 분할하므로 허용범위를 넓게 설정 (+10)
                        # 숏폼은 엄격하게 유지 (+2) — 화면이 작아 글자 수 제한이 중요
                        char_tolerance = 10  # 롱폼: 넓은 허용범위
                        clean_lines = [_re_sub.sub(r'[()]', '', l) for l in lines]
                        combined = ''.join(clean_lines).replace(' ', '')
                        original_clean = text_content.replace(' ', '')
                        if lines and all(len(cl) <= max_chars + char_tolerance for cl in clean_lines) and len(original_clean) * 0.9 <= len(combined) <= len(original_clean) * 1.1:
                            gemini_phrases = lines
                            print(f"[VideoMaker] Gemini subtitle split OK ({len(lines)} lines)")
                        else:
                            over_lines = [f'"{l}"({len(l)})' for l in lines if len(l) > max_chars]
                            print(f"[VideoMaker] Gemini split validation failed (over: {over_lines}, ratio: {len(combined)}/{len(original_clean)}). Using fallback.")
                except Exception as e:
                    print(f"[VideoMaker] Gemini subtitle split failed: {e}. Using fallback.")
            
            if gemini_phrases:
                phrases = gemini_phrases
            else:
                # ── Fallback: greedy space-based merging ──
                sentences = _re_sub.split(r'(?<=[.!?])\s*', text_content)
                sentences = [s.strip() for s in sentences if s.strip()]
                
                raw_chunks = []
                for sent in sentences:
                    if len(sent) <= max_chars:
                        raw_chunks.append(sent)
                        continue
                    words = sent.split()
                    if not words:
                        continue
                    buf = words[0]
                    for w in words[1:]:
                        test = buf + ' ' + w
                        if len(test) <= max_chars:
                            buf = test
                        else:
                            raw_chunks.append(buf)
                            buf = w
                    if buf:
                        raw_chunks.append(buf)
                
                refined = []
                for chunk in raw_chunks:
                    if not chunk:
                        continue
                    if len(chunk) <= max_chars:
                        refined.append(chunk)
                    else:
                        while len(chunk) > max_chars:
                            split_pos = chunk.rfind(' ', 0, max_chars + 1)
                            if split_pos <= 0:
                                split_pos = max_chars
                            refined.append(chunk[:split_pos].strip())
                            chunk = chunk[split_pos:].strip()
                        if chunk:
                            refined.append(chunk)
                
                phrases = []
                for chunk in refined:
                    if phrases and len(phrases[-1]) <= 3 and len(phrases[-1]) + len(chunk) + 1 <= max_chars:
                        phrases[-1] = phrases[-1] + ' ' + chunk
                    elif phrases and len(chunk) <= 3 and len(phrases[-1]) + len(chunk) + 1 <= max_chars:
                        phrases[-1] = phrases[-1] + ' ' + chunk
                    else:
                        phrases.append(chunk)
        else:
            # ── Non-Korean: Gemini semantic splitting (same as Korean) ──
            gemini_phrases = None
            api_key = self._get_gemini_key()
            if api_key and len(text_content) > max_chars:
                try:
                    split_prompt = f"""Split the following narration into subtitle lines for a long-form (16:9) video.

[Line-splitting rules]
1. Split at natural clause or sentence boundaries
2. Each line must NOT exceed {max_chars} characters including spaces (this rule is top priority)
3. Keep as much meaning on one line as possible (don't split too short)
4. Output one line per subtitle, no line numbers, quotes, or explanations
5. Do not change or omit any words from the original
6. Punctuation (comma, period) is a natural break point
7. If a line exceeds {max_chars} chars, you MUST split it — lines must not overflow the screen

[Emphasis rule]
Wrap key words in (parentheses):
- numbers/quantities, strong nouns/verbs, emotionally impactful words
- max 1 emphasis per line
- count the parentheses toward the {max_chars} char limit

[Narration]
{text_content}"""
                    client = genai.Client(api_key=api_key)
                    response = _gemini_call_with_fallback(
                        client, "gemini-2.5-flash",
                        contents=split_prompt,
                        config=types.GenerateContentConfig(
                            temperature=0.1,
                            thinking_config=types.ThinkingConfig(thinking_budget=0),
                        )
                    )
                    if response and response.text:
                        lines = [l.strip() for l in response.text.strip().split('\n') if l.strip()]
                        char_tolerance = 10  # 롱폼: 넓은 허용범위
                        clean_lines = [_re_sub.sub(r'[()]', '', l) for l in lines]
                        combined = ''.join(clean_lines).replace(' ', '')
                        original_clean = text_content.replace(' ', '')
                        if lines and all(len(cl) <= max_chars + char_tolerance for cl in clean_lines) and len(original_clean) * 0.9 <= len(combined) <= len(original_clean) * 1.1:
                            gemini_phrases = lines
                            print(f"[VideoMaker] Gemini (non-Korean) subtitle split OK ({len(lines)} lines)")
                        else:
                            print(f"[VideoMaker] Gemini (non-Korean) split validation failed. Using fallback.")
                except Exception as e:
                    print(f"[VideoMaker] Gemini (non-Korean) subtitle split failed: {e}. Using fallback.")

            if gemini_phrases:
                phrases = gemini_phrases
            else:
                # ── Fallback: word-based splitting ──
                break_chars = ' ,。.!?、，'
                phrases = []
                remaining = text_content
                while remaining:
                    if len(remaining) <= max_chars:
                        phrases.append(remaining.strip())
                        break
                    break_pos = -1
                    search_start = min(max_chars, len(remaining)) - 1
                    search_end = max(0, max_chars // 3)
                    for i in range(search_start, search_end, -1):
                        if i < len(remaining) and remaining[i] in break_chars:
                            break_pos = i + 1
                            break
                    if break_pos == -1:
                        break_pos = max_chars
                    phrase = remaining[:break_pos].strip()
                    if phrase:
                        phrases.append(phrase)
                    remaining = remaining[break_pos:].strip()
        
        # Remove empty / whitespace-only phrases
        phrases = [p for p in phrases if p and p.strip()]

        # ═══ Remove duplicate trailing phrases (Gemini echo bug) ═══
        # Gemini sometimes repeats the last few words as a separate phrase.
        # e.g. ["투자 원칙을 지키며 성공 투자하세요.", "성공 투자하세요."]
        # Detect: if last phrase (cleaned) is a suffix of the previous phrase (cleaned), drop it.
        if len(phrases) >= 2:
            import re as _re_dedup
            _last_clean = _re_dedup.sub(r'[()\s]', '', phrases[-1])
            _prev_clean = _re_dedup.sub(r'[()\s]', '', phrases[-2])
            if _last_clean and _prev_clean.endswith(_last_clean):
                print(f"[VideoMaker] Removed duplicate trailing phrase: '{phrases[-1]}'")
                phrases.pop()
        
        # ═══ Enforce minimum phrase length (prevent 1-2 char subtitle flashes) ═══
        min_chars = 4 if is_korean else 6
        merged = []
        for p in phrases:
            if merged and len(merged[-1]) < min_chars:
                # Merge short previous phrase with current
                merged[-1] = merged[-1] + ' ' + p
            else:
                merged.append(p)
        # Check last phrase too
        if len(merged) > 1 and len(merged[-1]) < min_chars:
            merged[-2] = merged[-2] + ' ' + merged[-1]
            merged.pop()
        phrases = merged
        
        # ═══ Fix orphaned dependent morphemes (건/것/걸/게/점/데 등) ═══
        # If a phrase starts with a dependent morpheme, merge it back to previous phrase
        if is_korean and len(phrases) > 1:
            dependent_morphemes = {'건', '것', '걸', '게', '점', '데', '줄', '수', '듯', '때', '거'}
            fixed = [phrases[0]]
            for p in phrases[1:]:
                # Check if phrase starts with a dependent morpheme (optionally followed by comma/particle)
                first_word = _re_sub.split(r'[,\s]+', p.strip())[0] if p.strip() else ''
                # Strip trailing particles for matching: 건, → 건
                first_clean = _re_sub.sub(r'[,.]$', '', first_word)
                if first_clean in dependent_morphemes:
                    # Always merge — dependent morphemes must stay with preceding word
                    # If full merge is too long, move only the morpheme word to previous phrase
                    combined = fixed[-1] + ' ' + p
                    if len(combined) <= max_chars + 8:
                        fixed[-1] = combined
                        print(f"[VideoMaker] Merged orphaned morpheme '{first_clean}' back: '{fixed[-1]}'")
                    else:
                        # Move only the first word (morpheme) to previous phrase, keep rest as new phrase
                        rest_parts = _re_sub.split(r'[,\s]+', p.strip(), maxsplit=1)
                        fixed[-1] = fixed[-1] + rest_parts[0]
                        if len(rest_parts) > 1:
                            remaining = rest_parts[1].strip().lstrip(',').strip()
                            if remaining:
                                fixed.append(remaining)
                        print(f"[VideoMaker] Moved morpheme '{first_clean}' to prev: '{fixed[-1]}'")
                else:
                    fixed.append(p)
            phrases = fixed
        
        if not phrases:
            return "", None
        
        # ═══ Extract emphasis from final phrases (Gemini + user-marked) ═══
        # Gemini may have added (keyword) markup; user may also have pre-marked words
        emphasis_words = list(user_emphasis)  # Start with user's pre-marked
        clean_phrases = []
        for p in phrases:
            found = _re_sub.findall(r'\(([^)]+)\)', p)
            emphasis_words.extend(found)
            clean_phrases.append(_re_sub.sub(r'\(([^)]+)\)', r'\1', p))
        phrases = clean_phrases
        emphasis_words = list(set(emphasis_words))  # Deduplicate
        
        if emphasis_words:
            print(f"[VideoMaker] Emphasis keywords: {emphasis_words}")
        
        # ═══ Calculate timing for each phrase ═══
        # ★ NEW: Use absolute timestamps from full narration audio.
        # full_audio_word_list: all Whisper words with absolute timestamps (seconds in full audio)
        # narration_abs_start: absolute start of this scene's narration in full audio
        # narration_abs_end : absolute end   of this scene's narration in full audio
        # time_offset       : cumulative video position where this scene's CLIP starts
        #
        # Subtitle time in final video = (abs_word_time - narration_abs_start) + time_offset
        # This ensures:
        #   1) Exact TTS sync (no fuzzy guessing)
        #   2) Bleed words (narration_abs_start > clip_start) shown as carry-over automatically
        #   3) No duplicate / no overlap

        phrase_timings = []
        clip_dur = clip_duration if (clip_duration and clip_duration > 0) else None

        use_absolute = (
            full_audio_word_list
            and narration_abs_start is not None
            and narration_abs_end is not None
        )

        # ═══ Character-position-based Whisper matching ═══
        # 글자 위치(char position) 기반으로 Gemini 구문 → Whisper 단어 매핑
        # 3글자 prefix 매칭 대신, 전체 텍스트에서의 글자 위치로 매핑하면 실패가 없음
        def _charpos_match(phrases_list, word_list, offset_start=0.0):
            """Character-position based phrase-to-word timing mapper.
            Returns list of (phrase, start_time, end_time) with guaranteed timing."""
            import re as _re_cp
            # ★ 정규화: 한글, 영문, 숫자만 남기고 모두 제거
            # 특수문자(괄호, 슬래시, 틸데, 퍼센트 등)가 Whisper↔나레이션 간
            # 글자 수 불일치를 일으키는 근본 원인이므로 전부 제거
            def _normalize(text):
                return _re_cp.sub(r'[^가-힣a-zA-Z0-9]', '', text)
            
            # Build Whisper full text and char→word index mapping
            whisper_full = ''
            char_to_word_idx = []  # char_pos → word index
            for wi, (wt, ws, we) in enumerate(word_list):
                clean_wt = _normalize(wt)
                for ch in clean_wt:
                    char_to_word_idx.append(wi)
                whisper_full += clean_wt

            # Build narration full text (same normalization as Whisper)
            narr_full = _normalize(''.join(phrases_list))

            # Align: find where narr_full starts in whisper_full
            # Use longest common substring from the beginning
            align_offset = 0
            if narr_full and whisper_full:
                # Try exact match first
                idx = whisper_full.find(narr_full[:min(20, len(narr_full))])
                if idx >= 0:
                    align_offset = idx
                else:
                    # Fuzzy: find best 10-char window match
                    best_score, best_idx = 0, 0
                    search_key = narr_full[:min(10, len(narr_full))]
                    for si in range(min(len(whisper_full) - len(search_key) + 1, 100)):
                        score = sum(1 for a, b in zip(search_key, whisper_full[si:]) if a == b)
                        if score > best_score:
                            best_score, best_idx = score, si
                    if best_score >= len(search_key) * 0.6:
                        align_offset = best_idx

            # Map each phrase to its character range in narr_full, then to Whisper word timing
            results = []
            narr_pos = 0  # current position in narr_full
            for phrase in phrases_list:
                clean_phrase = _normalize(phrase)
                if not clean_phrase:
                    continue

                phrase_char_start = narr_pos
                phrase_char_end = narr_pos + len(clean_phrase) - 1
                narr_pos += len(clean_phrase)

                # Translate to whisper_full char positions
                w_char_start = phrase_char_start + align_offset
                w_char_end = phrase_char_end + align_offset

                # Clamp to valid range
                w_char_start = max(0, min(w_char_start, len(char_to_word_idx) - 1)) if char_to_word_idx else 0
                w_char_end = max(0, min(w_char_end, len(char_to_word_idx) - 1)) if char_to_word_idx else 0

                if char_to_word_idx:
                    first_word_idx = char_to_word_idx[w_char_start]
                    last_word_idx = char_to_word_idx[w_char_end]
                    t_start = word_list[first_word_idx][1] - offset_start
                    t_end = word_list[last_word_idx][2] - offset_start
                    t_start = max(0.0, t_start)
                    # ★ Whisper는 단어 인식 끝을 실제 TTS 발화 끝보다 약간 일찍 잡음
                    # → 0.15초 패딩 추가: 자막이 TTS 여운/감쇄까지 유지되도록 보정
                    t_end = t_end + 0.15
                    results.append((phrase, round(t_start, 3), round(t_end, 3)))
                else:
                    # No Whisper words at all — proportional fallback
                    est_dur = max(0.5, len(clean_phrase) * 0.15)
                    prev_end = results[-1][2] if results else 0.0
                    results.append((phrase, round(prev_end, 3), round(prev_end + est_dur, 3)))

            return results

        if use_absolute:
            try:
                # Step A: Collect full-audio words that BELONG to this scene's narration
                abs_words = [
                    (w_item['text'], w_item['start'], w_item['end'])
                    for w_item in full_audio_word_list
                    if narration_abs_start <= w_item['start'] < narration_abs_end + 0.1
                ]

                if abs_words:
                    # Step B: Character-position based matching (no 3-char prefix — 100% reliable)
                    phrase_timings = _charpos_match(phrases, abs_words, offset_start=narration_abs_start)

                    # Clamp end times for bleed
                    if clip_dur:
                        phrase_timings = [
                            (p, s, min(e, clip_dur + 1.0)) for p, s, e in phrase_timings
                        ]

                    print(f"[VideoMaker] ★ Absolute timing (charpos): {len(phrase_timings)}/{len(phrases)} phrases "
                          f"(abs_start={narration_abs_start:.2f}s, clip_dur={clip_dur:.1f}s)")
                else:
                    print(f"[VideoMaker] WARNING: No words found in abs range [{narration_abs_start:.2f}, {narration_abs_end:.2f})")

            except Exception as abs_err:
                print(f"[VideoMaker] Absolute timing error: {abs_err}, falling back to Whisper per-scene")
                phrase_timings = []

        # ── Fallback A: per-scene Whisper timing (relative timestamps in scene audio) ──
        if not phrase_timings and timing_path and os.path.exists(timing_path):
            try:
                with open(timing_path, 'r', encoding='utf-8') as f:
                    word_boundaries = json.load(f)

                if word_boundaries:
                    import re as _re_match
                    w_list = []
                    for wb in word_boundaries:
                        t = wb.get('text', '').strip()
                        s = wb['offset'] / 10_000_000
                        e = s + wb['duration'] / 10_000_000
                        if t:
                            w_list.append((t, s, e))

                    if w_list:
                        narr_words = [w for w in _re_match.split(r'[\s,.\u3000?!]+', text_content.strip()) if w.strip()]

                        # Find scene start (skip bleed) using 3-word sequential match
                        narr_start_idx = 0
                        if len(narr_words) >= 2:
                            for wi in range(len(w_list) - 1):
                                wt0 = w_list[wi][0]
                                wt1 = w_list[wi + 1][0] if wi + 1 < len(w_list) else ''
                                nw0, nw1 = narr_words[0], narr_words[1]
                                if ((nw0 in wt0 or wt0 in nw0) and (nw1 in wt1 or wt1 in nw1)):
                                    narr_start_idx = wi
                                    break
                        elif narr_words:
                            first_nw = narr_words[0]
                            for wi, (wt, ws, we) in enumerate(w_list):
                                if len(first_nw) >= 3 and first_nw[:3] in wt:
                                    narr_start_idx = wi
                                    break

                        actual_speech_start = w_list[narr_start_idx][1] if narr_start_idx < len(w_list) else 0.0
                        # Use character-position matching for fallback Whisper too
                        scene_words = w_list[narr_start_idx:]
                        phrase_timings = _charpos_match(phrases, scene_words, offset_start=0.0)

                        print(f"[VideoMaker] Fallback Whisper: {len(phrase_timings)} phrases (start={actual_speech_start:.2f}s)")
            except Exception as e:
                print(f"[VideoMaker] Whisper timing load error: {e}")
                phrase_timings = []

        # ── Fallback B: carry-over only used when per-scene Whisper is the source (not absolute) ──
        if not use_absolute and prev_scene_last_phrase and phrase_timings:
            first_sub_start = phrase_timings[0][1]
            if first_sub_start > 0.3:
                carry_end = round(first_sub_start - 0.04, 3)
                phrase_timings.insert(0, (prev_scene_last_phrase, 0.0, carry_end))
                print(f"[VideoMaker] Carry-over (fallback mode): '{prev_scene_last_phrase[:30]}' 0~{carry_end:.2f}s")

        # ── Fallback C: proportional if no Whisper at all ──
        if not phrase_timings:
            total_dur = clip_dur or max(3.0, len(text_content) / (4 if is_korean else 10))
            total_chars = sum(len(p) for p in phrases)
            if total_chars == 0:
                return "", None, None
            current = 0.15
            for phrase in phrases:
                dur = max(0.5, (len(phrase) / total_chars) * (total_dur - 0.15))
                phrase_timings.append((phrase, current, current + dur))
                current += dur
            if current > total_dur:
                scale = total_dur / current
                phrase_timings = [(p, s * scale, e * scale) for p, s, e in phrase_timings]
            print(f"[VideoMaker] Using proportional timing (no Whisper file)")

        # ── Fill gaps between phrases (keep anchor times) ──
        if phrase_timings and clip_dur and len(phrase_timings) > 1:
            seamless = []
            for i in range(len(phrase_timings)):
                pt, ps, pe = phrase_timings[i]
                if i + 1 < len(phrase_timings):
                    next_start = phrase_timings[i + 1][1]
                    if next_start > pe:
                        pe = next_start
                    elif next_start < pe:
                        pe = next_start
                # Last phrase: if absolute mode, let it run beyond clip_dur (bleed into next clip)
                if i == len(phrase_timings) - 1:
                    if use_absolute and narration_abs_end is not None:
                        # Absolute mode: last phrase ends when narration actually ends
                        abs_last_end = narration_abs_end - narration_abs_start
                        pe = max(pe, abs_last_end)
                    elif clip_dur and pe < clip_dur:
                        pe = clip_dur
                if pe - ps < 0.3:
                    pe = ps + 0.5
                seamless.append((pt, round(ps, 3), round(pe, 3)))
            phrase_timings = seamless

        # Remove 0-duration or near-0 phrases
        # 0-duration/초단기 구문: 삭제 대신 최소 0.3초 보장 (자막 누락 방지)
        phrase_timings = [(p, s, max(e, s + 0.3)) for p, s, e in phrase_timings]

        # Track last phrase for carry-over (kept for fallback Whisper mode)
        last_phrase_text = phrase_timings[-1][0] if phrase_timings else None
        print(f"[VideoMaker] Subtitle phrases ({len(phrase_timings)}): {[f'{p[:15]}({s:.1f}-{e:.1f}s)' for p,s,e in phrase_timings]}")
        
        # ═══ Font size & position ═══
        is_shorts = (ratio in ('9:16', '1:1'))
        
        if ratio == "16:9":
            font_size = int(h * 0.075)  # x1.5
            y_pos = "h-h*0.14"
        elif ratio == "1:1":
            font_size = int(h * 0.072)  # x1.5
            y_pos = "h-h*0.15"
        else:  # 9:16 shorts
            font_size = int(w * 0.09)  # 숏폼 기본 크기
            y_pos = "(h-text_h)/2"

        # ★ subtitle_style override (편집기 설정 반영) ──────────────────────────
        _style = {}
        if user_phrases:
            _style = user_phrases[0].get('style', {}) or {}
        if _style:
            # fontSize: 편집기 값(px), 없으면 비율 기본값 유지
            if _style.get('fontSize'):
                try:
                    font_size = int(float(_style['fontSize']))
                except Exception:
                    pass
            # verticalPos: 0.0(상단) ~ 1.0(하단) 또는 'top'/'center'/'bottom' 문자열
            vpos = _style.get('verticalPos')
            if vpos is not None:
                try:
                    vf = float(vpos)   # 0.0 ~ 1.0 비율
                    # y = h * vf - text_h/2  (텍스트 중심 기준)
                    y_pos = f"(h*{vf:.3f}-text_h/2)"
                except (TypeError, ValueError):
                    if str(vpos).lower() == 'top':
                        y_pos = "h*0.05"
                    elif str(vpos).lower() == 'center':
                        y_pos = "(h-text_h)/2"
                    # else: 기본값 유지
        # ────────────────────────────────────────────────────────────────────────
        
        # ═══ Shorts: use Jua (rounded bold) font ═══
        shorts_font_path = None
        if is_shorts:
            jua_font = os.path.join(os.path.dirname(__file__), 'static', 'fonts', 'Jua-Regular.ttf')
            if os.path.exists(jua_font):
                try:
                    jua_font.encode('ascii')
                    shorts_font_path = jua_font
                except UnicodeEncodeError:
                    temp_font_dir2 = tempfile.mkdtemp(prefix='ffmpeg_jua_')
                    shorts_font_path = os.path.join(temp_font_dir2, 'jua_font.ttf')
                    shutil.copy2(jua_font, shorts_font_path)
                print(f"[VideoMaker] Shorts: using Jua font (rounded bold)")
        
        # ═══ FFmpeg path escaping ═══
        def _ffmpeg_escape_path(path):
            abs_path = os.path.abspath(path)
            safe = abs_path.replace("\\", "/")
            safe = safe.replace(":", "\\:")
            return safe
        
        # ═══ Build drawtext filter chain (with emphasis color support) ═══
        temp_files = []
        drawtext_parts = []
        emphasis_color = '#FFD700'  # Gold/Yellow for emphasis words
        
        # Choose font: Jua for shorts, default for longform
        active_font = shorts_font_path if (is_shorts and shorts_font_path) else font_path
        
        # ═══ DEBUG: Write actual timing to log file ═══
        try:
            # subtitle_debug.log를 EXE 옆 logs/ 폴더에 저장 (_MEI 임시폴더 대신)
            import sys as _sys_dbg
            if getattr(_sys_dbg, 'frozen', False):
                _dbg_dir = os.path.join(os.path.dirname(_sys_dbg.executable), 'logs')
            else:
                _dbg_dir = os.path.join(os.path.dirname(__file__), 'logs')
            os.makedirs(_dbg_dir, exist_ok=True)
            debug_log = os.path.join(_dbg_dir, 'subtitle_debug.log')
            with open(debug_log, 'a', encoding='utf-8') as dbg:
                _timing_method = 'charpos-absolute' if use_absolute else ('charpos-whisper' if timing_path else 'proportional')
                dbg.write(f"\n=== Subtitle timing log (time_offset={time_offset:.3f}s, clip_duration={clip_duration}) ===\n")
                dbg.write(f"Narration: {narration[:60]}...\n")
                dbg.write(f"Timing method: {_timing_method}\n")
                for pi, (p, s, e) in enumerate(phrase_timings):
                    abs_s = s + time_offset
                    abs_e = e + time_offset
                    dbg.write(f"  [{pi}] local:{s:.3f}~{e:.3f} abs:{abs_s:.3f}~{abs_e:.3f} ({e-s:.2f}s): {p[:40]}\n")
        except: pass
        
        for phrase, start_t, end_t in phrase_timings:
            # Apply time_offset for post-concat subtitle burning
            abs_start = start_t + time_offset
            abs_end = end_t + time_offset
            
            # ── 자막에서 마침표(.) 완전 제거 (숏폼에서는 마침표 불필요) ──
            display_phrase = phrase.replace('.', '').strip()
            if not display_phrase:
                display_phrase = phrase.replace('.', '')  # 안전장치
            
            # ── 최종 문자 정제 (FFmpeg drawtext 에 안전한 문자만 남기기) ──
            import re as _re_sanitize
            # 0) Jua 폰트에서 □(네모)로 렌더링되는 특수 기호를 안전한 문자로 변환
            display_phrase = display_phrase.replace('\u2026', '...')   # … 말줄임표 → ...
            display_phrase = display_phrase.replace('\u2014', '-')     # — em dash
            display_phrase = display_phrase.replace('\u2013', '-')     # – en dash
            display_phrase = display_phrase.replace('\u00b7', ' ')     # · middle dot
            display_phrase = display_phrase.replace('\u2022', ' ')     # • bullet
            display_phrase = display_phrase.replace('\u201c', '"')     # " left double quote
            display_phrase = display_phrase.replace('\u201d', '"')     # " right double quote
            display_phrase = display_phrase.replace('\u2018', "'")     # ' left single quote
            display_phrase = display_phrase.replace('\u2019', "'")     # ' right single quote
            display_phrase = display_phrase.replace('\u300c', '"')     # 「 left corner bracket
            display_phrase = display_phrase.replace('\u300d', '"')     # 」 right corner bracket
            display_phrase = display_phrase.replace('\u300e', '"')     # 『 left white corner bracket
            display_phrase = display_phrase.replace('\u300f', '"')     # 』 right white corner bracket
            display_phrase = display_phrase.replace('\u2015', '-')     # ― horizontal bar
            display_phrase = display_phrase.replace('\u2012', '-')     # ‒ figure dash
            # 변환 후 마침표(...) 다시 제거
            display_phrase = display_phrase.rstrip('.')
            if not display_phrase.strip():
                display_phrase = phrase.replace('\u2026', '').strip() or phrase  # 안전장치
            display_phrase = display_phrase.replace('\u200b', '')  # zero-width space
            display_phrase = display_phrase.replace('\u200c', '')  # zero-width non-joiner
            display_phrase = display_phrase.replace('\u200d', '')  # zero-width joiner
            display_phrase = display_phrase.replace('\ufeff', '')  # BOM
            display_phrase = display_phrase.replace('\u00ad', '')  # soft hyphen
            # 2) 제어문자, 서로게이트마커, 특수 구두문자 제거
            display_phrase = _re_sanitize.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', display_phrase)  # C0 제어문자
            display_phrase = _re_sanitize.sub(r'[\U00010000-\U0010FFFF]', '', display_phrase)  # 이모지/서로게이트 영역
            # 3) 유니코드 결합문자(combining marks) 제거 — 단독으로 나타나면 깨짐
            display_phrase = _re_sanitize.sub(r'[\u0300-\u036f]', '', display_phrase)  # combining diacriticals
            display_phrase = _re_sanitize.sub(r'[\u20d0-\u20ff]', '', display_phrase)  # combining marks for symbols
            # 4) 독립적으로 나타난 한글 자모(ㄱ-ㅎ, ㅏ-ㅣ) 제거 — Jua 폰트에서 □로 보일 수 있음
            display_phrase = _re_sanitize.sub(r'(?<![\uAC00-\uD7AF])[\u3131-\u3163](?![\uAC00-\uD7AF])', '', display_phrase)
            # 5) 중괄호/대괄호 제거 (자막에 불필요)
            display_phrase = display_phrase.replace('{', '').replace('}', '')
            display_phrase = display_phrase.replace('[', '').replace(']', '')
            # 6) 남은 공백 정리
            display_phrase = ' '.join(display_phrase.split())  # 연속 공백 → 단일 공백
            if not display_phrase.strip():
                continue  # 정제 후 빈 문자열이면 건너뛰기
            
            # Write each phrase to UTF-8 with BOM (utf-8-sig) for FFmpeg compatibility
            # NOTE: text_expansion=0 is set on all drawtext filters, so % chars
            # in text are treated as literal (no need to escape to %%)
            txt_file = tempfile.NamedTemporaryFile(
                mode='w', suffix='.txt', delete=False,
                encoding='utf-8-sig'  # UTF-8 with BOM — helps FFmpeg detect encoding
            )
            txt_file.write(display_phrase)
            txt_file.close()
            temp_files.append(txt_file.name)
            
            safe_textfile = _ffmpeg_escape_path(txt_file.name)
            
            # Check if this phrase contains emphasis keyword → whole line turns yellow
            has_emphasis = any(em_word in phrase for em_word in emphasis_words)
            text_color = emphasis_color if has_emphasis else 'white'
            
            # Base drawtext — different style for shorts vs longform
            # Shorts: smooth fade-in using alpha expression (0.15s)
            fade_in_dur = 0.15  # seconds for fade-in effect
            if active_font:
                safe_font = _ffmpeg_escape_path(active_font)
                if is_shorts:
                    # ── Shorts style: fade-in, no box, heavy shadow ──
                    alpha_expr = f"if(lt(t-{abs_start:.2f}\\,{fade_in_dur})\\,(t-{abs_start:.2f})/{fade_in_dur}\\,1)"
                    dt = (
                        f"drawtext=fontfile='{safe_font}'"
                        f":textfile='{safe_textfile}'"
                        f":expansion=none"
                        f":fontsize={font_size}"
                        f":fontcolor={text_color}"
                        f":alpha='{alpha_expr}'"
                        f":text_shaping=1"
                        f":shadowcolor=black@0.9:shadowx=4:shadowy=4"
                        f":borderw=6:bordercolor=black@0.8"
                        f":line_spacing=8"
                        f":x=(w-text_w)/2:y={y_pos}"
                        f":enable='between(t,{abs_start:.2f},{abs_end:.2f})'"
                    )
                else:
                    # ── Longform style: with box, lighter shadow ──
                    dt = (
                        f"drawtext=fontfile='{safe_font}'"
                        f":textfile='{safe_textfile}'"
                        f":expansion=none"
                        f":fontsize={font_size}"
                        f":fontcolor={text_color}"
                        f":text_shaping=1"
                        f":shadowcolor=black@0.8:shadowx=2:shadowy=2"
                        f":borderw=3:bordercolor=black@0.6"
                        f":box=1:boxcolor=black@1.0:boxborderw=14"
                        f":line_spacing=8"
                        f":x=(w-text_w)/2:y={y_pos}"
                        f":enable='between(t,{abs_start:.2f},{abs_end:.2f})'"
                    )
            else:
                if is_shorts:
                    alpha_expr = f"if(lt(t-{abs_start:.2f}\\,{fade_in_dur})\\,(t-{abs_start:.2f})/{fade_in_dur}\\,1)"
                    dt = (
                        f"drawtext=textfile='{safe_textfile}'"
                        f":expansion=none"
                        f":fontsize={font_size}"
                        f":fontcolor={text_color}"
                        f":alpha='{alpha_expr}'"
                        f":text_shaping=1"
                        f":shadowcolor=black@0.9:shadowx=4:shadowy=4"
                        f":borderw=6:bordercolor=black@0.8"
                        f":line_spacing=8"
                        f":x=(w-text_w)/2:y={y_pos}"
                        f":enable='between(t,{abs_start:.2f},{abs_end:.2f})'"
                    )
                else:
                    dt = (
                        f"drawtext=textfile='{safe_textfile}'"
                        f":expansion=none"
                        f":fontsize={font_size}"
                        f":fontcolor={text_color}"
                        f":text_shaping=1"
                        f":shadowcolor=black@0.8:shadowx=2:shadowy=2"
                        f":borderw=3:bordercolor=black@0.6"
                        f":box=1:boxcolor=black@1.0:boxborderw=14"
                        f":line_spacing=8"
                        f":x=(w-text_w)/2:y={y_pos}"
                        f":enable='between(t,{abs_start:.2f},{abs_end:.2f})'"
                    )
            drawtext_parts.append(dt)
        
        # Add temp font to cleanup list
        if temp_font_path:
            temp_files.append(temp_font_path)
        
        full_filter = ",".join(drawtext_parts)
        
        print(f"[VideoMaker] Font: {font_path}")
        print(f"[VideoMaker] drawtext filter ({len(drawtext_parts)} phrases, {len(temp_files)} temp files)")
        print(f"[VideoMaker] Filter preview: {full_filter[:300]}...")
        return full_filter, temp_files, last_phrase_text, phrase_timings

    def _synthesize_final_video_ffmpeg(self, scenes, output_dir, ratio):
        """Combines all scene images/videos, audio using FFmpeg.
        Processes each scene individually to avoid memory issues, then concatenates."""
        import subprocess
        import re as _re
        
        # ═══ Reliable duration probe (ffprobe not on PATH, use ffmpeg -i) ═══
        def _probe_duration(filepath, ffmpeg_bin):
            """Get media file duration using ffmpeg -i (works without ffprobe)."""
            try:
                r = subprocess.run(
                    [ffmpeg_bin, "-i", filepath, "-hide_banner"],
                    capture_output=True, timeout=10
                )
                stderr = r.stderr.decode('utf-8', errors='replace')
                m = _re.search(r'Duration:\s*(\d+):(\d+):(\d+)\.(\d+)', stderr)
                if m:
                    h, mi, s, cs = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
                    dur = h * 3600 + mi * 60 + s + cs / 100.0
                    if dur > 0:
                        return dur
            except Exception:
                pass
            return None
        
        final_output_path = os.path.join(output_dir, "generated_video.mp4")
        # [v1.0.94 버그수정] _get_ffmpeg_bin()으로 통일
        # 이전 문제: 이 함수 내부에 독자적인 ffmpeg 탐색 코드가 있었는데,
        #   imageio_ffmpeg를 사용하지 않아서 TTS 단계(30%)는 성공하지만
        #   최종 합성 단계(90%)에서만 [WinError 2] FileNotFoundError 발생.
        # 수정: imageio_ffmpeg(EXE 번들 포함) → 로컬 ffmpeg.exe → 시스템 PATH 순 탐색하는
        #   _get_ffmpeg_bin() 단일 함수로 통일하여 모든 단계에서 동일한 ffmpeg 경로 사용
        ffmpeg_path = self._get_ffmpeg_bin()
        print(f"[VideoMaker] FFmpeg path: {ffmpeg_path}")
        
        # Determine target resolution based on ratio
        if ratio == "16:9":
            w, h = 1920, 1080
        elif ratio == "1:1":
            w, h = 1080, 1080
        else: # Default 9:16 for Shorts
            w, h = 1080, 1920
        
        # ─── DEDUP 제거: narration 기반 중복 제거는 편집기에서 온 씬에 잘못된 처리를 일으킴
        # (narration이 비어 있거나 여러 씬이 같은 narration을 가질 수 있음)
        # 대신 image_path 기반으로 dedup (image가 실제 구분 기준)
        seen_imgs = set()
        safe_scenes = []
        for sc in scenes:
            img = (sc.get('image_path') or '').strip()
            if img and img in seen_imgs:
                print(f"[VideoMaker Task {self.task_id}] ⚠️ DEDUP: 동일 image_path 제거 ({os.path.basename(img)})")
                continue
            if img:
                seen_imgs.add(img)
            safe_scenes.append(sc)
        if len(safe_scenes) < len(scenes):
            print(f"[VideoMaker Task {self.task_id}] Dedup: {len(scenes)} → {len(safe_scenes)} 씬")
        scenes = safe_scenes
        
        clip_paths = []
        cumulative_offset = 0.0  # Track absolute time position for subtitle + video concat
        cumulative_audio_offset = 0.0  # Track audio duration sum (for diagnostics / drift detection)
        all_subtitle_filters = []  # Collect per-scene subtitle filters
        all_subtitle_textfiles = []  # Collect temp text files for cleanup
        prev_scene_last_phrase = None  # Track last subtitle phrase for cross-scene carry-over
        total_scenes = len(scenes)

        # ★ Load full narration Whisper timing (absolute timestamps, seconds in full audio)
        full_narration_timing_path = os.path.join(output_dir, "_full_narration_timing.json")
        full_audio_word_list = None
        if os.path.exists(full_narration_timing_path):
            try:
                with open(full_narration_timing_path, 'r', encoding='utf-8') as _ftf:
                    raw_timings = json.load(_ftf)
                # Convert to {text, start, end} in seconds
                full_audio_word_list = []
                for wt in raw_timings:
                    s = wt['offset'] / 10_000_000
                    d = wt['duration'] / 10_000_000
                    full_audio_word_list.append({'text': wt['text'].strip(), 'start': s, 'end': s + d})
                print(f"[VideoMaker] ★ Full narration timing loaded: {len(full_audio_word_list)} words (absolute-time subtitle mode)")
            except Exception as _ft_err:
                print(f"[VideoMaker] WARNING: Could not load full narration timing: {_ft_err}")
                full_audio_word_list = None
        for si, scene in enumerate(scenes):
            # ── Progress: per-scene clip rendering (90~96%) ──
            clip_progress = 90 + int((si / max(total_scenes, 1)) * 6)
            scene_dur = scene.get('audio_duration', 0) or 0
            dur_str = f" ({scene_dur:.1f}초)" if scene_dur else ""
            has_video = scene.get('video_path') and os.path.exists(scene.get('video_path', ''))
            clip_type = "영상 클립" if has_video else "Ken Burns 효과"
            self._update_status(clip_progress, f"씬 {si+1}/{total_scenes} {clip_type} 렌더링 중{dur_str}...")
            audio_path = scene.get('audio_path')
            image_path = scene.get('image_path')
            video_path = scene.get('video_path')
            scene_num = scene.get('scene_number', len(clip_paths) + 1)
            
            if not audio_path or not image_path:
                print(f"[VideoMaker Task {self.task_id}] Scene {scene_num} 파일 누락으로 패스")
                continue
            
            # ── DEBUG LOG ──
            try:
                import sys as _sys_dbg, datetime as _dt_dbg, os as _os_dbg
                _dbg_dir = _os_dbg.path.join(_os_dbg.path.dirname(_sys_dbg.executable) if getattr(_sys_dbg,'frozen',False) else _os_dbg.path.dirname(__file__), 'logs')
                _os_dbg.makedirs(_dbg_dir, exist_ok=True)
                with open(_os_dbg.path.join(_dbg_dir,'clip_debug.log'),'a',encoding='utf-8') as _cdf:
                    _cdf.write(
                        f"[{_dt_dbg.datetime.now().strftime('%H:%M:%S')}] si={si} scene_num={scene_num} "
                        f"img={_os_dbg.path.basename(image_path)} "
                        f"img_exists={_os_dbg.path.exists(image_path)} "
                        f"audio={_os_dbg.path.basename(audio_path)} "
                        f"audio_exists={_os_dbg.path.exists(audio_path)} "
                        f"vpath={_os_dbg.path.basename(scene.get('video_path',''))} "
                        f"has_video={has_video} clip_paths_len={len(clip_paths)}\n"
                    )
            except: pass
            clip_out = os.path.join(output_dir, f'clip_{scene_num}.mp4')
            
            # Get audio duration – prefer full_audio_start/end_sec (set by split-free pipeline)
            audio_start_sec = scene.get('full_audio_start_sec')
            audio_end_sec   = scene.get('full_audio_end_sec')
            if audio_start_sec is not None and audio_end_sec is not None:
                duration = round(audio_end_sec - audio_start_sec, 3)
                if duration <= 0:
                    duration = scene.get('audio_duration', 5.0)
            else:
                duration = _probe_duration(audio_path, ffmpeg_path)
                if not duration:
                    duration = scene.get('audio_duration', 5.0)
                    print(f"[VideoMaker Task {self.task_id}] Scene {scene_num}: ⚠️ Audio probe failed, using fallback {duration}s")
            
            if video_path and os.path.exists(video_path):
                import math as _math
                # ── Step 1: Normalize Grok video → constant 25fps h264 (filter_complex 호환) ──
                norm_path = clip_out + ".norm.mp4"
                norm_cmd = [ffmpeg_path, "-y",
                            "-i", video_path,
                            "-r", "25", "-vsync", "cfr",
                            "-c:v", "libx264", "-preset", "ultrafast",
                            "-pix_fmt", "yuv420p",
                            norm_path]
                subprocess.run(norm_cmd, capture_output=True, timeout=30)
                source = norm_path if (os.path.exists(norm_path) and os.path.getsize(norm_path) > 100) else video_path
                grok_dur = _probe_duration(source, ffmpeg_path) or 5.0

                if grok_dur >= duration:
                    # ── 충분히 김 → 단순 trim ──
                    cmd = [ffmpeg_path, "-y",
                           "-i", source,
                           "-vf", f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black",
                           "-map", "0:v", "-an",
                           "-r", "25", "-t", str(duration),
                           "-c:v", "libx264", "-preset", "fast",
                           "-pix_fmt", "yuv420p", clip_out]
                    print(f"[VideoMaker Task {self.task_id}] Scene {scene_num}: "
                          f"Grok 충분 ({grok_dur:.1f}초 >= {duration:.1f}초) [trim]")
                elif (duration - grok_dur) <= 2.0:
                    # ── 약간 짧음(2초 이내) → 마지막 프레임 정지로 채우기 (tpad) ──
                    _gap = duration - grok_dur
                    cmd = [ffmpeg_path, "-y",
                           "-i", source,
                           "-vf", (
                               f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
                               f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black,"
                               f"tpad=stop_mode=clone:stop_duration={_gap:.3f}"
                           ),
                           "-map", "0:v", "-an",
                           "-r", "25",
                           "-c:v", "libx264", "-preset", "fast",
                           "-pix_fmt", "yuv420p", clip_out]
                    print(f"[VideoMaker Task {self.task_id}] Scene {scene_num}: Grok {grok_dur:.2f}s < {duration:.2f}s → freeze last frame ({_gap:.2f}s tpad)")
                else:
                    # ── 많이 짧음 → xfade 루프 (각 반복 경계에 0.5초 크로스페이드) ──
                    xfade_dur = 0.5
                    effective = max(grok_dur - xfade_dur, grok_dur * 0.5)
                    n_loops = min(_math.ceil(duration / effective) + 1, 12)

                    # 각 루프마다 동일 소스를 입력으로 지정
                    loop_inputs = []
                    for _ in range(n_loops):
                        loop_inputs.extend(["-i", source])

                    # 각 입력을 scale/pad
                    scale_f = [
                        f"[{i}:v]scale={w}:{h}:force_original_aspect_ratio=decrease,"
                        f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black[s{i}]"
                        for i in range(n_loops)
                    ]

                    # xfade 체인: 누적 오프셋 기준
                    xfade_f = []
                    cur = "s0"
                    offset = effective
                    for i in range(1, n_loops):
                        lbl = f"x{i}" if i < n_loops - 1 else "xout"
                        xfade_f.append(
                            f"[{cur}][s{i}]xfade=transition=fade:"
                            f"duration={xfade_dur}:offset={offset:.3f}[{lbl}]"
                        )
                        cur = lbl
                        offset += effective

                    trim_f = f"[xout]trim=0:{duration:.3f},setpts=PTS-STARTPTS[final]"
                    fc = ";".join(scale_f + xfade_f + [trim_f])

                    cmd = [ffmpeg_path, "-y"] + loop_inputs + [
                        "-filter_complex", fc,
                        "-map", "[final]", "-an",
                        "-r", "25",
                        "-c:v", "libx264", "-preset", "fast",
                        "-pix_fmt", "yuv420p", clip_out
                    ]
                    print(f"[VideoMaker Task {self.task_id}] Scene {scene_num}: Grok {grok_dur:.1f}s -> xfade loop {n_loops}x ({duration:.1f}s)")
            else:
                # Ken Burns effect at half resolution (per-scene, safe for memory)
                # 6 different motion patterns for visual variety
                half_w, half_h = w // 2, h // 2
                total_frames = int(25 * duration)
                
                # Respect editor-set image_motion, or randomize for 'auto'
                # [v7.3.9] 1:1 은 템플릿 슬롯 안에서만 보이므로 motion 주면 빈공간 생김 → 기본 static
                import random
                editor_motion = scene.get('image_motion', 'auto')
                motion_map = {
                    'zoom_in': 0, 'zoom_out': 1,
                    'pan_right': 2, 'pan_left': 3,
                    'ken_burns': 4, 'pan_down': 5,
                    'pan_up': 5,  # alias
                }
                if editor_motion in motion_map:
                    motion_type = motion_map[editor_motion]
                elif ratio == '1:1':
                    # 1:1 에서 auto/none 이면 모션 없음 - 정적 이미지로 렌더
                    motion_type = -1  # 센티널, 아래에서 모션 필터 없이 처리
                else:
                    # 'auto' or 'none' → random, avoiding repeating the previous motion
                    if not hasattr(self, '_prev_motion'):
                        self._prev_motion = -1
                    motion_type = random.choice([m for m in range(6) if m != self._prev_motion])
                    self._prev_motion = motion_type
                
                # [v7.3.9] 1:1 정적 모드: motion_type=-1 → zoompan 없이 정적 이미지 렌더
                if motion_type == -1:
                    static_filter = f"[0:v]scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:black,format=yuv420p[v]"
                    cmd = [ffmpeg_path, "-y", "-loop", "1", "-framerate", "25", "-t", str(duration),
                           "-i", image_path,
                           "-filter_complex", static_filter,
                           "-map", "[v]", "-an",
                           "-c:v", "libx264", "-preset", "fast",
                           "-pix_fmt", "yuv420p", "-t", str(duration), clip_out]
                    print(f"[VideoMaker Task {self.task_id}] Scene {scene_num}: Static (1:1, no motion) ({duration:.1f}초)")
                    # 아래 zoompan 블록 건너뛰기 위해 zp_filter/cmd 구축을 넘김
                    zoom_expr = None  # 센티널 - 아래 로직이 zp_filter 를 덮어쓰지 않도록
                elif motion_type == 0:
                    # Slow zoom in (center)
                    zoom_expr = "min(zoom+0.001\\,1.3)"
                    x_expr = "iw/2-(iw/zoom/2)"
                    y_expr = "ih/2-(ih/zoom/2)"
                    motion_name = "Zoom In"
                elif motion_type == 1:
                    # Slow zoom out (center)
                    zoom_expr = "if(lte(zoom\\,1.0)\\,1.3\\,max(1.001\\,zoom-0.001))"
                    x_expr = "iw/2-(iw/zoom/2)"
                    y_expr = "ih/2-(ih/zoom/2)"
                    motion_name = "Zoom Out"
                elif motion_type == 2:
                    # Pan left to right (no zoom)
                    zoom_expr = "1.3"
                    x_expr = f"(iw-iw/zoom)*on/{total_frames}"
                    y_expr = "ih/2-(ih/zoom/2)"
                    motion_name = "Pan Right"
                elif motion_type == 3:
                    # Pan right to left (no zoom)
                    zoom_expr = "1.3"
                    x_expr = f"(iw-iw/zoom)*(1-on/{total_frames})"
                    y_expr = "ih/2-(ih/zoom/2)"
                    motion_name = "Pan Left"
                elif motion_type == 4:
                    # Zoom in + diagonal pan (top-left to center)
                    zoom_expr = "min(zoom+0.001\\,1.4)"
                    x_expr = f"iw/4*(1-on/{total_frames})"
                    y_expr = f"ih/4*(1-on/{total_frames})"
                    motion_name = "Zoom+Diagonal"
                else:
                    # Pan top to bottom
                    zoom_expr = "1.3"
                    x_expr = "iw/2-(iw/zoom/2)"
                    y_expr = f"(ih-ih/zoom)*on/{total_frames}"
                    motion_name = "Pan Down"
                
                # [v7.3.9] motion_type=-1 (1:1 정적) 은 위에서 cmd 를 이미 구성 → zoompan 블록 스킵
                if motion_type != -1:
                    zp_filter = f"[0:v]zoompan=z='{zoom_expr}':x='{x_expr}':y='{y_expr}':d={total_frames}:s={half_w}x{half_h}:fps=25,scale={w}:{h}[v]"
                    cmd = [ffmpeg_path, "-y", "-loop", "1", "-framerate", "25", "-t", str(duration),
                           "-i", image_path,
                           "-filter_complex", zp_filter,
                           "-map", "[v]", "-an",
                           "-c:v", "libx264", "-preset", "fast",
                           "-pix_fmt", "yuv420p", "-t", str(duration), clip_out]
                    print(f"[VideoMaker Task {self.task_id}] Scene {scene_num}: {motion_name} ({duration:.1f}초) [{half_w}x{half_h}] [video-only]")
            
            result = subprocess.run(cmd, capture_output=True, timeout=max(600, int(duration * 5)))
            
            if os.path.exists(clip_out) and os.path.getsize(clip_out) > 0:
                # ═══ Duration verification: ensure clip matches audio exactly ═══
                try:
                    clip_dur = _probe_duration(clip_out, ffmpeg_path)
                    if not clip_dur:
                        raise Exception('probe failed')
                    dur_diff = abs(clip_dur - duration)
                    if dur_diff > 0.05:  # More than 50ms mismatch → re-trim
                        print(f"[VideoMaker Task {self.task_id}] Scene {scene_num}: ⚠️ Duration mismatch! clip={clip_dur:.2f}s vs audio={duration:.2f}s (diff={dur_diff:.2f}s) → Re-trimming...")
                        trimmed_out = os.path.join(output_dir, f"trim_{scene_num}.mp4")
                        trim_cmd = [ffmpeg_path, "-y", "-i", clip_out,
                                    "-t", str(duration),
                                    "-map", "0:v", "-an",
                                    "-c:v", "libx264", "-preset", "fast",
                                    "-pix_fmt", "yuv420p", "-t", str(duration), trimmed_out]
                        trim_result = subprocess.run(trim_cmd, capture_output=True, timeout=max(600, int(duration * 5)))
                        if os.path.exists(trimmed_out) and os.path.getsize(trimmed_out) > 0:
                            os.replace(trimmed_out, clip_out)
                            print(f"[VideoMaker Task {self.task_id}] Scene {scene_num}: ✓ Re-trimmed to {duration:.2f}s")
                        else:
                            print(f"[VideoMaker Task {self.task_id}] Scene {scene_num}: Re-trim failed, using original clip")
                            if os.path.exists(trimmed_out):
                                try: os.remove(trimmed_out)
                                except: pass
                    else:
                        print(f"[VideoMaker Task {self.task_id}] Scene {scene_num}: ✓ Duration OK (clip={clip_dur:.2f}s, audio={duration:.2f}s)")
                except Exception as dur_err:
                    print(f"[VideoMaker Task {self.task_id}] Scene {scene_num}: Duration check skipped: {dur_err}")
                
                # ═══ 자막: 씬별 수집 폐기 → 전체 영상 기반 글로벌 생성으로 대체 ═══
                # (per-scene 방식은 씬 경계에서 Whisper 단어 누락/중복 발생)
                actual_clip_dur = _probe_duration(clip_out, ffmpeg_path) or duration
                
                clip_paths.append(clip_out)
                cumulative_offset += actual_clip_dur  # 비디오 + 자막 오프셋 (같은 타임라인)
                cumulative_audio_offset += duration   # 오디오 길이 누적 (드리프트 진단용)
                size_mb = os.path.getsize(clip_out) / (1024*1024)
                print(f"[VideoMaker Task {self.task_id}]   -> clip_{scene_num}.mp4 ({size_mb:.1f}MB)")
            else:
                stderr_msg = result.stderr.decode('utf-8', errors='replace')[-500:] if result.stderr else "unknown"
                print(f"[VideoMaker Task {self.task_id}]   -> clip_{scene_num}.mp4 실패 (1차): {stderr_msg}")
                
                # Fallback: try simpler FFmpeg command for Grok videos
                if video_path and os.path.exists(video_path):
                    print(f"[VideoMaker Task {self.task_id}] Scene {scene_num}: 간단한 합성 방식으로 재시도...")
                    try:
                        fallback_cmd = [ffmpeg_path, "-y",
                                        "-i", video_path,
                                        "-c:v", "libx264", "-preset", "fast",
                                        "-vf", f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:-1:-1:color=black",
                                        "-r", "25", "-an",
                                        "-t", str(duration),
                                        "-pix_fmt", "yuv420p",
                                        "-movflags", "+faststart",
                                        clip_out]
                        fb_result = subprocess.run(fallback_cmd, capture_output=True, timeout=max(600, int(duration * 5)))
                        if os.path.exists(clip_out) and os.path.getsize(clip_out) > 0:
                            # ═══ Fallback: also collect subtitles (was missing before!) ═══
                            fb_clip_dur = _probe_duration(clip_out, ffmpeg_path) or duration
                            try:
                                narration = scene.get('narration', '')
                                user_phrases = scene.get('subtitle_phrases', None)
                                timing_path = scene.get('timing_path', None)
                                if not timing_path and audio_path and os.path.exists(audio_path):
                                    audio_base = os.path.splitext(os.path.basename(audio_path))[0]
                                    timing_candidate = os.path.join(os.path.dirname(audio_path), f"{audio_base}_timing.json")
                                    if os.path.exists(timing_candidate):
                                        timing_path = timing_candidate
                                narration_abs_start_fb = scene.get('full_audio_start_sec', None)
                                narration_abs_end_fb   = scene.get('full_audio_end_sec', None)
                                _sub_fn = self._get_subtitle_filter_shorts if ratio in ('9:16', '1:1') else self._get_subtitle_filter_longform
                                sub_filter, sub_textfiles, last_phrase = _sub_fn(
                                    narration, w, h, ratio, fb_clip_dur,
                                    user_phrases=user_phrases, timing_path=timing_path,
                                    time_offset=cumulative_offset,  # ★ 비디오 타임라인 기준
                                    prev_scene_last_phrase=prev_scene_last_phrase,
                                    full_audio_word_list=full_audio_word_list,
                                    narration_abs_start=narration_abs_start_fb,
                                    narration_abs_end=narration_abs_end_fb,
                                )
                                if last_phrase:
                                    prev_scene_last_phrase = last_phrase
                                if sub_filter:
                                    all_subtitle_filters.append(sub_filter)
                                    all_subtitle_textfiles.extend(sub_textfiles or [])
                            except Exception as sub_err:
                                print(f"[VideoMaker Task {self.task_id}] Scene {scene_num}: ⚠️ Fallback 자막 수집 실패: {sub_err}")
                            clip_paths.append(clip_out)
                            cumulative_offset += fb_clip_dur
                            cumulative_audio_offset += duration  # 드리프트 진단용
                            size_mb = os.path.getsize(clip_out) / (1024*1024)
                            print(f"[VideoMaker Task {self.task_id}]   -> clip_{scene_num}.mp4 ({size_mb:.1f}MB) [fallback 성공]")
                        else:
                            fb_stderr = fb_result.stderr.decode('utf-8', errors='replace')[-500:] if fb_result.stderr else "unknown"
                            print(f"[VideoMaker Task {self.task_id}]   -> clip_{scene_num}.mp4 fallback도 실패: {fb_stderr}")
                    except Exception as fb_err:
                        print(f"[VideoMaker Task {self.task_id}]   -> Fallback 예외: {fb_err}")
                
                # Grok norm 임시파일 정리
                _np = clip_out + ".norm.mp4"
                if os.path.exists(_np):
                    try: os.remove(_np)
                    except: pass
        
        if not clip_paths:
            raise Exception("합성할 클립이 없습니다.")
        
        # Step 2: Create concat file list
        total_dur_str = f" (총 {cumulative_offset:.1f}초)"
        self._update_status(96, f"{len(clip_paths)}개 클립 이어붙이는 중{total_dur_str}...")
        concat_list_path = os.path.join(output_dir, "concat_list.txt")
        with open(concat_list_path, "w", encoding="utf-8") as f:
            for clip in clip_paths:
                f.write(f"file '{os.path.basename(clip)}'\n")
        
        print(f"[VideoMaker Task {self.task_id}] {len(clip_paths)}개 클립 -> 최종 합성 중...")
        
        # Step 3: Concat video-only clips + mux ORIGINAL full narration audio
        # This avoids 3x lossy re-encoding of TTS audio (MP3→AAC only once)
        concat_temp = os.path.join(output_dir, "concat_nosub.mp4")
        
        # Find original full narration audio
        full_narration_path = os.path.join(output_dir, "_full_narration.mp3")
        use_full_audio = os.path.exists(full_narration_path)
        
        if use_full_audio:
            # Mux original TTS audio (single encode: MP3→AAC)
            cmd = [ffmpeg_path, "-y", "-f", "concat", "-safe", "0",
                   "-i", concat_list_path,
                   "-i", full_narration_path,
                   "-map", "0:v", "-map", "1:a",
                   "-c:v", "libx264", "-preset", "ultrafast",
                   "-c:a", "aac", "-b:a", "192k",
                   "-shortest",
                   "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                   concat_temp]
            print(f"[VideoMaker Task {self.task_id}] ★ Using original TTS audio (single encode, no re-encoding loss)")
        else:
            # Fallback: per-clip audio already muxed (legacy/old tasks)
            cmd = [ffmpeg_path, "-y", "-f", "concat", "-safe", "0",
                   "-i", concat_list_path,
                   "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-b:a", "192k",
                   "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                   concat_temp]
            print(f"[VideoMaker Task {self.task_id}] No full narration found, using per-clip audio (legacy mode)")
        
        result = subprocess.run(cmd, capture_output=True, timeout=1800)
        
        if not os.path.exists(concat_temp) or os.path.getsize(concat_temp) == 0:
            stderr_msg = result.stderr.decode('utf-8', errors='replace')[:300] if result.stderr else "unknown"
            raise Exception(f"FFmpeg 최종 합성 실패: {stderr_msg}")
        
        # ═══════════════════════════════════════════════════════════════
        # Step 4: GLOBAL subtitle generation (씬 경계 무시, 전체 영상 기준)
        _any_user_phrases = any(bool(s.get('subtitle_phrases')) for s in scenes)
        if _any_user_phrases or (full_audio_word_list and len(full_audio_word_list) > 0):
            global_phrase_timings = []  # ★ try 밖에서 초기화 (except 이후 접근 보장)
            nar_phrases = []
            try:
                self._update_status(97, "글로벌 자막 생성 중...")
                import re as _re_global

                # 자막 디버그 로그 파일 (logs/ 폴더에 통합 저장)
                _sub_log_dir = os.path.join(_APP_BASE_DIR, 'logs')
                os.makedirs(_sub_log_dir, exist_ok=True)
                _sub_log_path = os.path.join(_sub_log_dir, 'subtitle_debug.log')
                def _sub_log(msg):
                    print(msg)
                    try:
                        with open(_sub_log_path, 'a', encoding='utf-8') as _f:
                            import datetime
                            _f.write(f"[{datetime.datetime.now().strftime('%H:%M:%S')}] {msg}\n")
                    except: pass

                if _any_user_phrases:
                    _sub_log(f"=== 빌트인 자막 사용 (Whisper 생략) ===")
                    for sc in scenes:
                        sc_start = sc.get('full_audio_start_sec', sc.get('tl_start', 0.0))
                        sc_dur   = float(sc.get('audio_duration') or sc.get('tl_duration') or sc.get('duration') or 3.0)
                        sp = sc.get('subtitle_phrases', [])
                        if not sp:
                            continue
                        style = sc.get('subtitle_style', {})

                        # Check if phrases have explicit timing
                        has_timing = any(isinstance(p, dict) and p.get('start') is not None for p in sp)

                        if has_timing:
                            for p in sp:
                                txt = p.get('text', p) if isinstance(p, dict) else str(p)
                                st = p.get('start', 0.0)
                                en = p.get('end', st + 1.0)
                                if txt.strip():
                                    global_phrase_timings.append((txt.strip(), sc_start + st, sc_start + en, style))
                        else:
                            # No timing — auto-distribute evenly across scene duration
                            valid = [p for p in sp if (p.get('text', '') if isinstance(p, dict) else str(p)).strip()]
                            if valid:
                                slot = sc_dur / len(valid)
                                for idx, p in enumerate(valid):
                                    txt = p.get('text', p) if isinstance(p, dict) else str(p)
                                    st  = sc_start + idx * slot
                                    en  = sc_start + (idx + 1) * slot
                                    global_phrase_timings.append((txt.strip(), st, en, style))
                    _sub_log(f"[VideoMaker] ★ Extracted {len(global_phrase_timings)} phrases from editor data")

                    # ── 즉시 drawtext 필터 생성 (Whisper 코드에 의존하지 않음) ──
                    import tempfile as _tf_up
                    import re as _re_up
                    # [mac] _find_system_korean_font 헬퍼로 통일 (Windows/macOS/Linux + 번들 폴백)
                    _up_font = _find_system_korean_font(prefer_bold=True) or None
                    
                    _up_parts = []
                    _up_tmpfiles = []

                    # ratio 기반 기본 위치/크기
                    # [v7.3.9] 1:1은 숏폼(9:16)과 동일 분기 - 템플릿 미적용 1:1 원본 기준 중앙 자막
                    if ratio in ('9:16', '1:1'):
                        _up_fontsize_base = int(w * 0.09)
                        _up_ypos_default  = "(h-text_h)/2"
                    else:
                        _up_fontsize_base = int(h * 0.0675)
                        _up_ypos_default  = "h-h*0.14"

                    def _up_esc(p):
                        return os.path.abspath(p).replace("\\", "/").replace(":", "\\:") if p else p

                    for _uitem in global_phrase_timings:
                        _utxt, _u_abs_start, _u_abs_end, _usty = _uitem if len(_uitem)==4 else (*_uitem, None)
                        _udp = _utxt.replace('\u2026','...').replace('\u2014','-').replace('\u2013','-')
                        _udp = _re_up.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]','',_udp)
                        _udp = _re_up.sub(r'[\U00010000-\U0010FFFF]','',_udp)
                        _udp = _udp.replace('{','').replace('}','').replace('[','').replace(']','')
                        _udp = ' '.join(_udp.split())
                        if not _udp.strip(): continue

                        # 스타일 적용
                        _ux = "(w-text_w)/2"
                        _uy = _up_ypos_default
                        _ufont_key = None
                        _ufsize_mult = 1.0
                        _utc = 'white'
                        _ustroke = ":borderw=6:bordercolor=black@0.8"
                        _ushadow = ":shadowcolor=black@0.9:shadowx=4:shadowy=4"
                        _ubox = ""
                        if _usty:
                            vert = _usty.get('verticalPos','bottom')
                            if vert == 'top':    _uy = "h*0.08"
                            elif vert == 'middle': _uy = "(h-text_h)/2"
                            else:
                                _uy = "h-h*0.14" if ratio not in ('9:16', '1:1') else "h-h*0.15"
                            if _usty.get('posY') is not None: _uy = f"(h*({_usty['posY']}/100))"
                            bx = _usty.get('boxAlign','center')
                            if _usty.get('posX') is not None:
                                _ux = f"((w-text_w)*({_usty['posX']}/100))"
                            elif bx == 'left':  _ux = "w*0.03"
                            elif bx == 'right': _ux = "w*0.97-text_w"
                            else:               _ux = "(w-text_w)/2"
                            # posLeft/posRight from drag-resize
                            if _usty.get('posLeft') is not None:
                                _ux = f"(w*({_usty['posLeft']}/100))"
                            _ufont_key = _usty.get('font')
                            if _usty.get('fontSize'): _ufsize_mult = int(_usty['fontSize']) / 60.0
                            if _usty.get('color'):    _utc = _usty['color']
                            if _usty.get('strokeColor'): _ustroke = f":borderw=6:bordercolor={_usty['strokeColor']}"
                            elif _usty.get('color'):  _ustroke = ""
                            if _usty.get('shadowColor'): _ushadow = f":shadowcolor={_usty['shadowColor']}:shadowx=4:shadowy=4"
                            elif _usty.get('color'):  _ushadow = ""
                            if _usty.get('boxColor'): _ubox = f":box=1:boxcolor={_usty['boxColor']}@0.7:boxborderw=10"
                        else:
                            if ratio not in ('9:16', '1:1'):
                                _ustroke = ":borderw=3:bordercolor=black@0.6"
                                _ushadow = ":shadowcolor=black@0.8:shadowx=2:shadowy=2"
                                _ubox    = ":box=1:boxcolor=black@1.0:boxborderw=14"

                        # 폰트 찾기
                        _uactual_font = _up_font
                        if _ufont_key:
                            try:
                                from thumbnail_maker import FONTS
                                if _ufont_key in FONTS:
                                    _ufp = os.path.join(os.path.dirname(__file__), 'static', 'fonts', FONTS[_ufont_key]['file'])
                                    if os.path.exists(_ufp): _uactual_font = _ufp
                            except: pass

                        _utf = _tf_up.NamedTemporaryFile(mode='w', suffix='.txt', delete=False, encoding='utf-8-sig')
                        _utf.write(_udp); _utf.close()
                        _up_tmpfiles.append(_utf.name)
                        _ustf = _up_esc(_utf.name)
                        _ufs  = int(_up_fontsize_base * _ufsize_mult)
                        _ufade = 0.15

                        if _uactual_font:
                            _usf = _up_esc(_uactual_font)
                            if ratio in ('9:16', '1:1'):
                                _ualpha = f"if(lt(t-{_u_abs_start:.2f}\\,{_ufade})\\,(t-{_u_abs_start:.2f})/{_ufade}\\,1)"
                                _udt = (f"drawtext=fontfile='{_usf}':textfile='{_ustf}':expansion=none"
                                        f":fontsize={_ufs}:fontcolor={_utc}:alpha='{_ualpha}':text_shaping=1"
                                        f"{_ushadow}{_ustroke}{_ubox}:line_spacing=8"
                                        f":x={_ux}:y={_uy}:enable='between(t,{_u_abs_start:.2f},{_u_abs_end:.2f})'")
                            else:
                                _udt = (f"drawtext=fontfile='{_usf}':textfile='{_ustf}':expansion=none"
                                        f":fontsize={_ufs}:fontcolor={_utc}:text_shaping=1"
                                        f"{_ushadow}{_ustroke}{_ubox}:line_spacing=8"
                                        f":x={_ux}:y={_uy}:enable='between(t,{_u_abs_start:.2f},{_u_abs_end:.2f})'")
                        else:
                            _udt = (f"drawtext=textfile='{_ustf}':expansion=none"
                                    f":fontsize={_ufs}:fontcolor={_utc}:text_shaping=1"
                                    f"{_ushadow}{_ustroke}{_ubox}:line_spacing=8"
                                    f":x={_ux}:y={_uy}:enable='between(t,{_u_abs_start:.2f},{_u_abs_end:.2f})'")
                        _up_parts.append(_udt)

                    if _up_parts:
                        all_subtitle_filters    = [",".join(_up_parts)]
                        all_subtitle_textfiles  = _up_tmpfiles
                        _sub_log(f"[VideoMaker] ★ drawtext: {len(_up_parts)} phrases → 자막 필터 완성")
                    else:
                        _sub_log(f"[VideoMaker] ⚠️ drawtext parts 비어있음 (phrase count={len(global_phrase_timings)})")
                    # Whisper 경로 건너뜀
                    raise StopIteration("user_phrases_done")

                else:

                    # (1) 전체 나레이션 합치기
                    full_narration = " ".join(
                        (sc.get('narration', '') or '').strip()
                        for sc in scenes
                        if (sc.get('narration', '') or '').strip()
                    )
                    if not full_narration.strip():
                        raise ValueError("전체 나레이션이 비어있음")
                    _sub_log(f"=== 자막 분할 시작 ===")
                    _sub_log(f"나레이션 ({len(full_narration)}자): {full_narration[:200]}...")

                    # (2) 자막 구문 결정 (Gemini)
                    nar_phrases = []
                    _editor_phrases = []
                    for sc in scenes:
                        sp = sc.get('subtitle_phrases', None)
                    if sp and isinstance(sp, list) and len(sp) > 0:
                        for p in sp:
                            txt = p.get('text', p) if isinstance(p, dict) else str(p)
                            txt = txt.strip()
                            if txt:
                                _editor_phrases.append(txt)
                if len(_editor_phrases) >= 3:
                    nar_phrases = _editor_phrases
                    _sub_log(f"[VideoMaker] Global subtitle: using {len(nar_phrases)} editor-defined phrases")

                if not nar_phrases:
                    try:
                        from google import genai as _genai_sub
                        _gem_key = self._get_gemini_key()
                        if not _gem_key:
                            raise ValueError("Gemini API key not found (params or env)")
                        _sub_log(f"[VideoMaker] Gemini split: using API key {_gem_key[:8]}...")
                        _gc_sub = _genai_sub.Client(api_key=_gem_key)
                        _is_korean = any('\uac00' <= c <= '\ud7a3' for c in full_narration[:50])
                        _is_shorts = (ratio in ('9:16', '1:1'))
                        if _is_korean:
                            _user_mc = self.params.get('subtitle_max_chars') if self.params else None
                            _max_chars = int(_user_mc) if _user_mc else (10 if _is_shorts else 34)
                            if _is_shorts:
                                _split_prompt = (
                                    f"아래 나레이션을 숏폼 영상 자막용으로 분할하세요.\n"
                                    f"규칙:\n"
                                    f"1. 한 줄에 3~6단어 (공백 제외 최대 {_max_chars}자)\n"
                                    f"2. 자연스러운 의미 단위로 끊기 (너무 짧게 쪼개지 말 것)\n"
                                    f"3. 마침표(.) 뒤에서 반드시 줄바꿈. 쉼표(,)는 공백 제외 {_max_chars}자 이내면 다음 단어와 합쳐도 됨\n"
                                    f"4. ★ 의존명사(건, 것, 걸, 게, 점, 데, 줄, 수, 듯, 때, 거)는 반드시 앞 단어와 같은 줄!\n"
                                    f"5. ★ 부정 부사(안, 못)는 반드시 뒤의 동사/형용사와 같은 줄! (예: '안됩니다', '못합니다')\n"
                                    f"6. ★ 조사(은/는/이/가/을/를/에서/의/에)는 반드시 앞 단어와 같은 줄!\n"
                                    f"7. 원문 그대로 유지 (수정/추가/삭제 금지)\n"
                                    f"8. 줄 번호 없이 한 줄씩 출력\n\n"
                                    f"올바른 예시:\n"
                                    f"봐서는 안됩니다.\n"
                                    f"진짜 중요한 건\n"
                                    f"금리, 실적만\n"
                                    f"보시나요?\n\n"
                                    f"잘못된 예시 (이렇게 하면 안 됨):\n"
                                    f"봐서는 안\n"
                                    f"됩니다.\n"
                                    f"금리,\n"
                                    f"실적만\n\n"
                                    f"{full_narration}"
                                )
                            else:
                                _split_prompt = (
                                    f"다음 나레이션을 롱폼(16:9) 자막용으로 줄 나누기 해주세요.\n"
                                    f"\n"
                                    f"[줄 나누기 규칙 - 롱폼]\n"
                                    f"1. 한 줄당 공백 제외 {_max_chars}자를 절대 넘지 말 것 (최우선 규칙, 공백은 글자수 미포함)\n"
                                    f"2. 문장 단위 또는 의미 단위로 자연스럽게 끊되, 한 줄이 최대한 {_max_chars}자에 가깝도록 구성할 것\n"
                                    f"3. 전체 텍스트가 공백 제외 {_max_chars}자 이하이면 반드시 한 줄로 출력\n"
                                    f"4. 조사(은/는/이/가/을/를/에서/의/에 등)는 반드시 앞 단어에 붙여서 같은 줄에 유지\n"
                                    f"5. 의존 명사/형태소(건, 것, 걸, 게, 점, 데, 줄, 수, 듯, 때, 거)는 반드시 앞 단어와 같은 줄에 유지\n"
                                    f"6. 원문의 단어를 절대 바꾸거나 빠뜨리지 말 것\n"
                                    f"7. 줄 번호, 설명, 따옴표 없이 순수 텍스트만 출력\n"
                                    f"8. 쉼표(,)나 마침표(.)가 자연스러운 끊김 포인트\n"
                                    f"9. {_max_chars}자가 넘으면 반드시 줄을 나눌 것 — 화면 밖으로 넘치면 안 됨\n"
                                    f"\n"
                                    f"[키워드 강조 규칙]\n"
                                    f"핵심 키워드에 (괄호)를 씌워주세요:\n"
                                    f"- 숫자/수량, 강렬한 명사/동사, 감정적 임팩트 단어\n"
                                    f"- 한 줄에 최대 1개만 강조\n"
                                    f"- 강조 괄호 포함하여 {_max_chars}자 제한 적용\n"
                                    f"\n"
                                    f"[나레이션]\n"
                                    f"{full_narration}"
                                )
                        else:
                            _max_chars = 40 if _is_shorts else 60
                            _split_prompt = (
                                f"Split this narration into subtitle lines.\n"
                                f"Rules: max {_max_chars} chars per line, natural breaks, "
                                f"keep original text exactly, one line per subtitle.\n\n"
                                f"{full_narration}"
                            )
                        _resp_sub = _gemini_call_with_fallback(
                            _gc_sub, "gemini-2.5-flash",
                            contents=_split_prompt,
                        )
                        _lines = [l.strip() for l in _resp_sub.text.strip().split('\n') if l.strip()]
                        # 빈 줄, 번호 제거
                        _lines = [_re_global.sub(r'^\d+[\.\\)]\s*', '', l).strip() for l in _lines]
                        _lines = [l for l in _lines if l and len(l) > 1]
                        if len(_lines) >= 3:
                            # ── Upper-bound validation: reject if combined text > 110% of original ──
                            _combined_clean = ''.join(_re_global.sub(r'[()\s]', '', l) for l in _lines)
                            _orig_clean = _re_global.sub(r'\s', '', full_narration)
                            if len(_combined_clean) > len(_orig_clean) * 1.1:
                                _sub_log(f"[VideoMaker] Gemini split rejected: combined={len(_combined_clean)} > original*1.1={int(len(_orig_clean)*1.1)}. Fallback.")
                                _lines = []
                            else:
                                nar_phrases = _lines
                                # ── Remove duplicate trailing phrases (Gemini echo bug) ──
                                if len(nar_phrases) >= 2:
                                    _last_c = _re_global.sub(r'[()\s]', '', nar_phrases[-1])
                                    _prev_c = _re_global.sub(r'[()\s]', '', nar_phrases[-2])
                                    if _last_c and _prev_c.endswith(_last_c):
                                        _sub_log(f"[VideoMaker] Global subtitle: removed duplicate trailing phrase: '{nar_phrases[-1]}'")
                                        nar_phrases.pop()
                                _sub_log(f"[VideoMaker] Global subtitle: Gemini split → {len(nar_phrases)} phrases")
                                for _i, _ph in enumerate(nar_phrases):
                                    _sub_log(f"  [{_i}] {_ph}")
                        else:
                            _sub_log(f"[VideoMaker] Gemini returned only {len(_lines)} lines, falling back to mechanical")
                    except Exception as _gem_err:
                        import traceback
                        _sub_log(f"[VideoMaker] Gemini split failed: {_gem_err}")
                        _sub_log(traceback.format_exc())

                if not nar_phrases:
                    # 기계적 분할 fallback — 문장 경계 우선
                    _is_ko = any('\uac00' <= c <= '\ud7a3' for c in full_narration[:50])
                    _is_shorts_fb = (ratio in ('9:16', '1:1'))
                    _max_ch = (10 if _is_shorts_fb else 34) if _is_ko else (40 if _is_shorts_fb else 60)

                    # Step 1: 문장 단위로 먼저 분리 (마침표, 물음표, 느낌표)
                    # ※ 숫자 뒤의 마침표(소수점)는 분리하지 않음: 9.63%, 5583.90 등
                    import re as _re_mech
                    _sentences = _re_mech.split(r'(?<=\D[.!?。])\s*', full_narration)
                    _sentences = [s.strip() for s in _sentences if s.strip()]

                    # Step 2: 각 문장을 max_ch 이내로 세분화
                    for _sent in _sentences:
                        if len(_sent) <= _max_ch:
                            nar_phrases.append(_sent)
                        else:
                            # 쉼표에서 먼저 분리 시도
                            _sub_parts = _re_mech.split(r'(?<=[,，])\s*', _sent)
                            for _sub in _sub_parts:
                                _sub = _sub.strip()
                                if not _sub:
                                    continue
                                if len(_sub) <= _max_ch:
                                    nar_phrases.append(_sub)
                                else:
                                    # 단어 단위로 분리
                                    _words = _sub.split()
                                    _buf = ""
                                    for _wd in _words:
                                        _test = (_buf + " " + _wd).strip() if _buf else _wd
                                        if len(_test) > _max_ch and _buf:
                                            nar_phrases.append(_buf)
                                            _buf = _wd
                                        else:
                                            _buf = _test
                                    if _buf:
                                        nar_phrases.append(_buf)
                    _sub_log(f"[VideoMaker] Global subtitle: mechanical split → {len(nar_phrases)} phrases")
                    for _i, _ph in enumerate(nar_phrases):
                        _sub_log(f"  [{_i}] {_ph}")

                # (3) 글자 수 기반 순차 매칭 (단어 수 비례 매핑 대체)
                # Whisper 단어의 텍스트를 구문 텍스트와 글자 단위로 매칭하여
                # 정확한 타이밍 경계를 찾음
                n_wh = len(full_audio_word_list)

                def _clean_chars(text):
                    # ★ 한글, 영문, 숫자만 남기고 모두 제거 (_charpos_match의 _normalize와 동일)
                    # 특수문자(따옴표, 괄호, 슬래시 등)가 Whisper↔나레이션 간 불일치 유발
                    return _re_global.sub(r'[^가-힣a-zA-Z0-9]', '', text)

                if not _any_user_phrases:
                    global_phrase_timings = []

                # [v6.1.0] char-ratio 기반 타이밍 매핑 (SequenceMatcher/wh_cursor 완전 대체)
                _sub_log(f"[VideoMaker] char-ratio 매핑: Whisper={n_wh} words, Phrases={len(nar_phrases)} phrases")

                # [v6.1.0] char-ratio 매핑 실행
                _twd = [{'text': w.get('text', w.get('word', '')),
                         'start': w['start'], 'end': w['end']}
                        for w in full_audio_word_list]
                _mapped_gpt = _charpos_map_phrases(nar_phrases, full_narration, _twd)
                for _mp in _mapped_gpt:
                    global_phrase_timings.append((_mp['text'], _mp['start'], _mp['end'], None))
                if global_phrase_timings:
                    _lt = global_phrase_timings[-1]
                    global_phrase_timings[-1] = (_lt[0], _lt[1], full_audio_word_list[-1]['end'], _lt[3])

                # [v6.1.0] 비디오 종료 이후 자막 클램핑
                if cumulative_offset > 0:
                    _before_clamp = len(global_phrase_timings)
                    global_phrase_timings = [
                        (p, s, min(e, cumulative_offset), sty)
                        for p, s, e, sty in global_phrase_timings
                        if s < cumulative_offset
                    ]
                    _clamped = _before_clamp - len(global_phrase_timings)
                    if _clamped > 0:
                        _sub_log(f"[v6.1.0] 비디오 범위 초과 자막 {_clamped}개 제거 "
                                 f"(video={cumulative_offset:.2f}s)")

                print(f"[VideoMaker] ★ Global subtitle: {len(global_phrase_timings)} phrases → {n_wh} Whisper-words")

                # (4) drawtext 필터 직접 생성 (per-scene 함수 호출하지 않음!)
                import tempfile as _tf_global
                import shutil as _sh_global

                # 폰트 설정
                # [mac] _find_system_korean_font 헬퍼로 통일 (Windows/macOS/Linux + 번들 폴백 내장)
                _g_font = _find_system_korean_font(prefer_bold=True) or None

                # Jua 폰트: 숏폼 전용 (롱폼은 시스템 폰트 유지)
                if ratio in ('9:16', '1:1'):
                    _jua = os.path.join(os.path.dirname(__file__), 'static', 'fonts', 'Jua-Regular.ttf')
                    if os.path.exists(_jua):
                        _g_font = _jua

                # 폰트 크기 & Y좌표: ratio별 분기
                # [v7.3.9] 1:1은 숏폼(9:16)과 동일 분기
                if ratio in ('9:16', '1:1'):
                    _g_fontsize = int(w * 0.09)  # 숏폼 기본 크기
                    _g_ypos = "(h-text_h)/2"         # 화면 중앙
                else:  # 16:9 롱폼
                    _g_fontsize = int(h * 0.0675)  # x1.5
                    _g_ypos = "h-h*0.14"              # 하단

                def _g_esc(path):
                    if not path: return path
                    s = os.path.abspath(path).replace("\\", "/").replace(":", "\\:")
                    return s

                _g_drawtext_parts = []
                _g_temp_files = []

                for item in global_phrase_timings:
                    if len(item) == 4:
                        phrase, abs_start, abs_end, sty = item
                    else:
                        phrase, abs_start, abs_end = item
                        sty = None
                    dp = (phrase.replace('.', '').strip() or phrase) if _is_shorts else phrase.rstrip('.').strip() or phrase
                    if not dp.strip():
                        dp = phrase
                    # 강조 감지
                    _has_emph = bool(_re_global.search(r'\([^)]+\)', dp))
                    _tc = '#FFD700' if _has_emph else 'white'
                    dp = dp.replace('(', '').replace(')', '')
                    # 특수문자 정리
                    dp = dp.replace('\u2026', '...').replace('\u2014', '-').replace('\u2013', '-')
                    dp = dp.replace('\u201c', '"').replace('\u201d', '"')
                    dp = dp.replace('\u2018', "'").replace('\u2019', "'")
                    dp = dp.replace('\u300c', '"').replace('\u300d', '"')
                    dp = dp.replace('\u200b', '').replace('\ufeff', '')
                    dp = dp.replace('\u00b7', '').replace('\u2027', '')
                    dp = _re_global.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', dp)
                    dp = _re_global.sub(r'[\U00010000-\U0010FFFF]', '', dp)
                    dp = dp.replace('{', '').replace('}', '').replace('[', '').replace(']', '')
                    dp = (dp.replace('.', '').strip() or dp) if _is_shorts else dp
                    dp = ' '.join(dp.split())
                    if not dp.strip():
                        continue
                        
                    # ── 커스텀 스타일 속성 ──
                    current_ypos = _g_ypos
                    current_xpos = "(w-text_w)/2"
                    
                    _font_key = None
                    _custom_fontsize_mult = 1.0
                    _tc_override = None
                    _stroke_override = None
                    _shadow_override = None
                    _box_override = None

                    if sty:
                        vert = sty.get('verticalPos')
                        if vert == 'top': current_ypos = "h*0.1"
                        elif vert == 'middle': current_ypos = "(h-text_h)/2"
                        elif vert == 'bottom': current_ypos = "h-h*0.14" if ratio not in ('9:16', '1:1') else "h-h*0.15"
                        
                        posX = sty.get('posX')
                        posY = sty.get('posY')
                        if posX is not None:
                            current_xpos = f"((w-text_w)*({posX}/100))"
                        else:
                            box_align = sty.get('boxAlign', 'center')
                            if box_align == 'left':
                                current_xpos = "w*0.03"             # 화면 왼쪽 3%
                            elif box_align == 'right':
                                current_xpos = "w*0.97-text_w"     # 화면 오른쪽 3% 여백
                            else:
                                current_xpos = "(w-text_w)/2"       # 가운데
                        
                        if posY is not None:
                            current_ypos = f"(h*({posY}/100))"
                        
                        _font_key = sty.get('font')
                        if sty.get('fontSize'):
                            _custom_fontsize_mult = int(sty.get('fontSize')) / 60.0
                        if sty.get('color'):
                            _tc_override = sty.get('color')
                        if 'strokeColor' in sty:
                            _stroke_override = sty.get('strokeColor')
                        if 'shadowColor' in sty:
                            _shadow_override = sty.get('shadowColor')
                        if 'boxColor' in sty:
                            _box_override = sty.get('boxColor')

                    _tf = _tf_global.NamedTemporaryFile(mode='w', suffix='.txt', delete=False, encoding='utf-8-sig')
                    _tf.write(dp)
                    _tf.close()
                    _g_temp_files.append(_tf.name)

                    _stf = _g_esc(_tf.name)
                    _fade = 0.15
                    _is_shorts_dt = (ratio in ('9:16', '1:1'))
                    
                    # 폰트 매핑 (썸네일 에디터 폰트 dict 호환)
                    _actual_font = _g_font
                    if _font_key:
                        try:
                            from thumbnail_maker import FONTS
                            if _font_key in FONTS:
                                _fp = os.path.join(os.path.dirname(__file__), 'static', 'fonts', FONTS[_font_key]['file'])
                                if os.path.exists(_fp):
                                    _actual_font = _fp
                        except: pass

                    if _actual_font:
                        _sf = _g_esc(_actual_font)
                        
                        _fs = int(_g_fontsize * _custom_fontsize_mult)
                        _tc_final = _tc_override if _tc_override else _tc
                        _stroke_dt = f":borderw=6:bordercolor={_stroke_override}" if _stroke_override else (":borderw=6:bordercolor=black@0.8" if not _tc_override else "")
                        _shadow_dt = f":shadowcolor={_shadow_override}:shadowx=4:shadowy=4" if _shadow_override else (":shadowcolor=black@0.9:shadowx=4:shadowy=4" if not _tc_override else "")
                        _box_dt = f":box=1:boxcolor={_box_override}@0.7:boxborderw=10" if _box_override else ""

                        if _is_shorts_dt:
                            _alpha = f"if(lt(t-{abs_start:.2f}\\,{_fade})\\,(t-{abs_start:.2f})/{_fade}\\,1)"
                            _dt = (
                                f"drawtext=fontfile='{_sf}'"
                                f":textfile='{_stf}'"
                                f":expansion=none"
                                f":fontsize={_fs}"
                                f":fontcolor={_tc_final}"
                                f":alpha='{_alpha}'"
                                f":text_shaping=1"
                                f"{_shadow_dt}"
                                f"{_stroke_dt}"
                                f"{_box_dt}"
                                f":line_spacing=8"
                                f":x={current_xpos}:y={current_ypos}"
                                f":enable='between(t,{abs_start:.2f},{abs_end:.2f})'"
                            )
                        else:
                            # Longform fallback style logic if custom styles are missing
                            if not _stroke_override and not _tc_override: _stroke_dt = ":borderw=3:bordercolor=black@0.6"
                            if not _shadow_override and not _tc_override: _shadow_dt = ":shadowcolor=black@0.8:shadowx=2:shadowy=2"
                            if not _box_override and not _tc_override: _box_dt = ":box=1:boxcolor=black@1.0:boxborderw=14"
                            
                            _dt = (
                                f"drawtext=fontfile='{_sf}'"
                                f":textfile='{_stf}'"
                                f":expansion=none"
                                f":fontsize={_fs}"
                                f":fontcolor={_tc_final}"
                                f":text_shaping=1"
                                f"{_shadow_dt}"
                                f"{_stroke_dt}"
                                f"{_box_dt}"
                                f":line_spacing=8"
                                f":x={current_xpos}:y={current_ypos}"
                                f":enable='between(t,{abs_start:.2f},{abs_end:.2f})'"
                            )
                    else:
                        if _is_shorts_dt:
                            _alpha = f"if(lt(t-{abs_start:.2f}\\,{_fade})\\,(t-{abs_start:.2f})/{_fade}\\,1)"
                            _dt = (
                                f"drawtext=textfile='{_stf}'"
                                f":expansion=none"
                                f":fontsize={_g_fontsize}"
                                f":fontcolor={_tc}"
                                f":alpha='{_alpha}'"
                                f":text_shaping=1"
                                f":shadowcolor=black@0.9:shadowx=4:shadowy=4"
                                f":borderw=6:bordercolor=black@0.8"
                                f":line_spacing=8"
                                f":x={current_xpos}:y={current_ypos}"
                                f":enable='between(t,{abs_start:.2f},{abs_end:.2f})'"
                            )
                        else:
                            _dt = (
                                f"drawtext=textfile='{_stf}'"
                                f":expansion=none"
                                f":fontsize={_g_fontsize}"
                                f":fontcolor={_tc}"
                                f":text_shaping=1"
                                f":shadowcolor=black@0.8:shadowx=2:shadowy=2"
                                f":borderw=3:bordercolor=black@0.6"
                                f":box=1:boxcolor=black@1.0:boxborderw=14"
                                f":line_spacing=8"
                                f":x=(w-text_w)/2:y={_g_ypos}"
                                f":enable='between(t,{abs_start:.2f},{abs_end:.2f})'"
                            )
                    _g_drawtext_parts.append(_dt)

                if _g_drawtext_parts:
                    all_subtitle_filters = [",".join(_g_drawtext_parts)]
                    all_subtitle_textfiles = _g_temp_files
                    _sub_log(f"[VideoMaker] ★ drawtext: {len(_g_drawtext_parts)} phrases → all_subtitle_filters 설정 완료")
                    print(f"[VideoMaker] ★ Global drawtext filter: {len(_g_drawtext_parts)} phrases ✓")
                else:
                    _sub_log(f"[VideoMaker] ⚠️ _g_drawtext_parts 비어있음 — global_phrase_timings={len(global_phrase_timings)}, font={_g_font}")
                    print(f"[VideoMaker] ⚠️ No drawtext parts generated")

                # 디버그 로그: TTS 타이밍 vs 자막 타이밍 타임라인 비교
                try:
                    import sys as _sys_dbg2
                    if getattr(_sys_dbg2, 'frozen', False):
                        _dbg_dir2 = os.path.join(os.path.dirname(_sys_dbg2.executable), 'logs')
                    else:
                        _dbg_dir2 = os.path.join(os.path.dirname(__file__), 'logs')
                    os.makedirs(_dbg_dir2, exist_ok=True)
                    _dbg_path = os.path.join(_dbg_dir2, 'subtitle_debug.log')
                    with open(_dbg_path, 'a', encoding='utf-8') as _dbf:
                        _dbf.write(f"\n{'='*70}\n")
                        _dbf.write(f"=== TTS vs SUBTITLE TIMELINE (v1.0.72) ===\n")
                        _dbf.write(f"{'='*70}\n\n")

                        # ── (A) 씬별 TTS 오디오 실제 타이밍 ──
                        _dbf.write(f"[A] TTS 오디오 타이밍 (씬별 나레이션이 전체 타임라인에서 재생되는 구간)\n")
                        _dbf.write(f"-" * 60 + "\n")
                        _tts_offset = 0.0
                        for _si, sc in enumerate(scenes):
                            _nar = (sc.get('narration', '') or '').strip()
                            _dur = sc.get('audio_duration', sc.get('clip_duration', 0))
                            if _nar:
                                _dbf.write(f"  씬{_si}: TTS {_tts_offset:.2f}s ~ {_tts_offset + _dur:.2f}s ({_dur:.2f}s) | \"{_nar[:30]}...\"\n")
                                _tts_offset += _dur
                        _dbf.write(f"  → TTS 전체 길이: {_tts_offset:.2f}s\n\n")

                        # ── (B) Whisper 감지 단어 원시 데이터 (처음 10개 + 마지막 5개) ──
                        _dbf.write(f"[B] Whisper 감지 단어 (전체 {n_wh}개)\n")
                        _dbf.write(f"-" * 60 + "\n")
                        for _wi in range(min(10, n_wh)):
                            _ww = full_audio_word_list[_wi]
                            _dbf.write(f"  wh[{_wi}] {_ww['start']:.2f}~{_ww['end']:.2f}s: {_ww.get('text', _ww.get('word', ''))}\n")
                        if n_wh > 15:
                            _dbf.write(f"  ... (중간 생략) ...\n")
                        for _wi in range(max(10, n_wh - 5), n_wh):
                            _ww = full_audio_word_list[_wi]
                            _dbf.write(f"  wh[{_wi}] {_ww['start']:.2f}~{_ww['end']:.2f}s: {_ww.get('text', _ww.get('word', ''))}\n")
                        _dbf.write(f"  → Whisper 감지 범위: {full_audio_word_list[0]['start']:.2f}s ~ {full_audio_word_list[-1]['end']:.2f}s\n\n")

                        # ── (C) 자막 표시 타이밍 (FFmpeg enable=between(t,...)) ──
                        _dbf.write(f"[C] 자막 FFmpeg 표시 타이밍 ({len(global_phrase_timings)}개 구문)\n")
                        _dbf.write(f"-" * 60 + "\n")
                        for pi, phrase_tuple in enumerate(global_phrase_timings):
                            p, s, e = phrase_tuple[0], phrase_tuple[1], phrase_tuple[2]
                            _dur_sub = e - s
                            _dbf.write(f"  자막[{pi:2d}] {s:6.2f}s ~ {e:6.2f}s ({_dur_sub:.2f}s) | \"{p[:30]}\"\n")
                        _dbf.write(f"  → 자막 전체 범위: {global_phrase_timings[0][1]:.2f}s ~ {global_phrase_timings[-1][2]:.2f}s\n\n")

                        # ── (D) 공백 구간 분석 ──
                        _dbf.write(f"[D] 자막 공백 구간 (TTS는 나오지만 자막이 없는 시간)\n")
                        _dbf.write(f"-" * 60 + "\n")
                        _gap_total = 0.0
                        for _gi in range(1, len(global_phrase_timings)):
                            _prev_end = global_phrase_timings[_gi - 1][2]
                            _next_start = global_phrase_timings[_gi][1]
                            _gap = _next_start - _prev_end
                            if _gap > 0.1:
                                _dbf.write(f"  ⚠️ [{_gi-1}]→[{_gi}] 공백 {_gap:.2f}s ({_prev_end:.2f}~{_next_start:.2f})\n")
                                _gap_total += _gap
                        if _gap_total > 0:
                            _dbf.write(f"  → 총 공백: {_gap_total:.2f}s\n")
                        else:
                            _dbf.write(f"  ✅ 공백 없음\n")
                        _dbf.write(f"\n{'='*70}\n")
                except: pass

            except Exception as _global_sub_err:
                print(f"[VideoMaker] Global subtitle generation failed: {_global_sub_err}")
                import traceback; traceback.print_exc()

            # ★ CapCut 내보내기용: 영상에 실제 burn된 자막 타이밍 저장
            # global_phrase_timings는 _full_narration.mp3 기준 절대 시간 → CapCut과 완벽 싱크
            if global_phrase_timings:
                try:
                    import json as _json_sub
                    _sub_path = os.path.join(output_dir, '_subtitle_phrases.json')
                    _sub_data = [
                        {'text': pt[0].replace('.', '').strip(), 'start': round(pt[1], 3), 'end': round(pt[2], 3)}
                        for pt in global_phrase_timings
                        if pt[0].replace('.', '').strip()
                    ]
                    with open(_sub_path, 'w', encoding='utf-8') as _sf:
                        _json_sub.dump(_sub_data, _sf, ensure_ascii=False, indent=2)
                    print(f"[VideoMaker] ★ Subtitle phrases saved: {len(_sub_data)} entries → {_sub_path}")
                except Exception as _save_err:
                    print(f"[VideoMaker] ⚠️ Subtitle phrases save failed: {_save_err}")

        if all_subtitle_filters:
            self._update_status(97, f"자막 합성 중... ({len(all_subtitle_filters)}개 씬 자막 → 영상에 적용)")
            combined_filter = ",".join(all_subtitle_filters)
            
            # Write filter to file (avoids Windows command-line length limits)
            filter_file = os.path.join(output_dir, "subtitle_filter.txt")
            with open(filter_file, "w", encoding="utf-8") as f:
                f.write(combined_filter)
            
            print(f"[VideoMaker Task {self.task_id}] 자막 burn: {len(all_subtitle_filters)}개 필터 → 최종 영상에 적용...")

            sub_cmd = [ffmpeg_path, "-y", "-i", concat_temp,
                       "-filter_script:v", filter_file,
                       "-c:v", "libx264", "-preset", "fast", "-c:a", "copy",
                       "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                       final_output_path]
            sub_result = subprocess.run(sub_cmd, capture_output=True, timeout=600)
            
            # Clean up subtitle temp files
            for tf in all_subtitle_textfiles:
                try: os.remove(tf)
                except: pass
            try: os.remove(filter_file)
            except: pass
            
            if os.path.exists(final_output_path) and os.path.getsize(final_output_path) > 0:
                print(f"[VideoMaker Task {self.task_id}] 자막 burn 완료 ✓")
            else:
                stderr_sub = sub_result.stderr.decode('utf-8', errors='replace') if sub_result.stderr else "unknown"
                print(f"[VideoMaker Task {self.task_id}] 자막 burn 실패: {stderr_sub[-300:]}")
                # 자막 에러를 subtitle_debug.log에 기록
                try:
                    _sub_log_dir = os.path.join(_APP_BASE_DIR, 'logs')
                    os.makedirs(_sub_log_dir, exist_ok=True)
                    with open(os.path.join(_sub_log_dir, 'subtitle_debug.log'), 'a', encoding='utf-8') as _lf:
                        import datetime as _dt2
                        _lf.write(f"\n[{_dt2.datetime.now().strftime('%H:%M:%S')}] === FFMPEG SUBTITLE BURN FAILED ===\n")
                        _lf.write(f"returncode: {sub_result.returncode}\n")
                        _lf.write(f"stderr (last 800 chars):\n{stderr_sub[-800:]}\n")
                        _lf.write(f"filter_file contents (first 300):\n{combined_filter[:300]}\n")
                except Exception as _le: pass
                # Fallback: use concat without subtitles
                os.replace(concat_temp, final_output_path)
        else:
            # No subtitles at all
            os.replace(concat_temp, final_output_path)
        
        # Step 5: Trim final video to total TTS audio duration + 1 second
        # This prevents video from continuing after narration has ended
        self._update_status(98, "영상 길이 검증 및 트리밍 중...")
        max_duration = cumulative_offset + 1.0  # Total TTS audio + 1s buffer
        if cumulative_offset > 0:
            final_dur = _probe_duration(final_output_path, ffmpeg_path)
            if final_dur and final_dur > max_duration + 0.1:  # Only trim if >100ms over
                print(f"[VideoMaker Task {self.task_id}] 영상 길이 초과 감지: {final_dur:.2f}s > TTS({cumulative_offset:.2f}s) + 1s = {max_duration:.2f}s → 트리밍...")
                trimmed_final = os.path.join(output_dir, "trimmed_final.mp4")
                trim_cmd = [ffmpeg_path, "-y", "-i", final_output_path,
                            "-t", str(max_duration),
                            "-c:v", "libx264", "-preset", "fast", "-c:a", "aac",
                            "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                            trimmed_final]
                trim_result = subprocess.run(trim_cmd, capture_output=True, timeout=300)
                if os.path.exists(trimmed_final) and os.path.getsize(trimmed_final) > 0:
                    os.replace(trimmed_final, final_output_path)
                    print(f"[VideoMaker Task {self.task_id}] 영상 트리밍 완료: {final_dur:.2f}s → {max_duration:.2f}s ✓")
                else:
                    trim_err = trim_result.stderr.decode('utf-8', errors='replace')[-300:] if trim_result.stderr else "unknown"
                    print(f"[VideoMaker Task {self.task_id}] 트리밍 실패, 원본 유지: {trim_err}")
                    if os.path.exists(trimmed_final):
                        try: os.remove(trimmed_final)
                        except: pass
            else:
                if final_dur:
                    print(f"[VideoMaker Task {self.task_id}] 영상 길이 정상: {final_dur:.2f}s <= {max_duration:.2f}s (TTS + 1s)")
        
        # Clean up concat temp
        if os.path.exists(concat_temp):
            try: os.remove(concat_temp)
            except: pass
        
        # Step 6: Apply playback speed adjustment (if not 1x)
        speed = self.params.get('speed', 1.0)
        if speed != 1.0 and os.path.exists(final_output_path):
            self._update_status(99, f"배속 적용 중 ({speed}x)...")
            speed_output = os.path.join(output_dir, "speed_adjusted.mp4")
            
            # Video: setpts=PTS/speed (e.g. 1.25x → PTS/1.25 = 0.8*PTS)
            video_filter = f"setpts=PTS/{speed}"
            
            # Audio: atempo filter (range 0.5~2.0, chain for extreme values)
            atempo_filters = []
            remaining_speed = speed
            while remaining_speed > 2.0:
                atempo_filters.append("atempo=2.0")
                remaining_speed /= 2.0
            while remaining_speed < 0.5:
                atempo_filters.append("atempo=0.5")
                remaining_speed *= 2.0
            atempo_filters.append(f"atempo={remaining_speed:.4f}")
            audio_filter = ",".join(atempo_filters)
            
            speed_cmd = [ffmpeg_path, "-y", "-i", final_output_path,
                         "-filter_complex", f"[0:v]{video_filter}[v];[0:a]{audio_filter}[a]",
                         "-map", "[v]", "-map", "[a]",
                         "-c:v", "libx264", "-preset", "fast",
                         "-c:a", "aac", "-b:a", "192k",
                         "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                         speed_output]
            
            print(f"[VideoMaker Task {self.task_id}] Applying speed: {speed}x (video: {video_filter}, audio: {audio_filter})")
            speed_result = subprocess.run(speed_cmd, capture_output=True, timeout=600)
            
            if os.path.exists(speed_output) and os.path.getsize(speed_output) > 0:
                os.replace(speed_output, final_output_path)
                new_dur = _probe_duration(final_output_path, ffmpeg_path)
                print(f"[VideoMaker Task {self.task_id}] 배속 적용 완료: {speed}x → {new_dur:.1f}초 ✓")
            else:
                speed_err = speed_result.stderr.decode('utf-8', errors='replace')[-300:] if speed_result.stderr else "unknown"
                print(f"[VideoMaker Task {self.task_id}] ⚠️ 배속 적용 실패, 원본 속도 유지: {speed_err}")
                if os.path.exists(speed_output):
                    try: os.remove(speed_output)
                    except: pass
        
        # [v7.3.9] 썰쇼츠 템플릿 오버레이 패스 — 1:1 소스를 1080x1920 캔버스에 얹고 제목/출처 텍스트 drawtext
        # - 편집기 프리뷰/CapCut export 와 동일한 templates.json 좌표를 사용 → WYSIWYG 일치
        # - ratio == '1:1' 이고 metadata.json 에 template.id 가 있을 때만 동작, 실패해도 원본 유지
        try:
            _tpl_out = self._apply_template_overlay_pass(final_output_path, output_dir, ratio, ffmpeg_path)
            if _tpl_out:
                os.replace(_tpl_out, final_output_path)
                print(f"[VideoMaker Task {self.task_id}] 썰쇼츠 템플릿 적용 완료 (1080x1920)")
        except Exception as _e_tpl:
            print(f"[VideoMaker Task {self.task_id}] ⚠️ 템플릿 적용 예외 (원본 유지): {_e_tpl}")

        # [v7.3.6] AI/인코더 흔적 제거용 메타데이터 스트립 패스
        # -c copy 로 비트 복사 → 픽셀·오디오 샘플·duration 100% 동일, 태그만 제거
        # 이유: encoder(Lavf/libx264), creation_time, handler_name 등이 기본 남음 → AI 생성 자동화 추적에 단서가 됨
        try:
            _meta_stripped = os.path.join(output_dir, "_final_nometa.mp4")
            _strip_cmd = [ffmpeg_path, "-y", "-i", final_output_path,
                          "-map", "0", "-c", "copy",
                          "-map_metadata", "-1",
                          "-map_chapters", "-1",
                          "-fflags", "+bitexact",
                          "-movflags", "+faststart",
                          _meta_stripped]
            _strip_res = subprocess.run(_strip_cmd, capture_output=True, timeout=300)
            if _strip_res.returncode == 0 and os.path.exists(_meta_stripped) and os.path.getsize(_meta_stripped) > 0:
                os.replace(_meta_stripped, final_output_path)
                print(f"[VideoMaker Task {self.task_id}] 메타데이터 스트립 완료 (픽셀/오디오 무손실)")
            else:
                _err = _strip_res.stderr.decode('utf-8', errors='replace')[-200:] if _strip_res.stderr else "unknown"
                print(f"[VideoMaker Task {self.task_id}] ⚠️ 메타데이터 스트립 실패, 원본 유지: {_err}")
                if os.path.exists(_meta_stripped):
                    try: os.remove(_meta_stripped)
                    except: pass
        except Exception as _e_strip:
            print(f"[VideoMaker Task {self.task_id}] ⚠️ 메타데이터 스트립 예외, 원본 유지: {_e_strip}")

        size_mb = os.path.getsize(final_output_path) / (1024*1024)
        print(f"[VideoMaker Task {self.task_id}] 최종 렌더링 완료: {final_output_path} ({size_mb:.1f}MB)")

        # Cleanup: remove individual clips
        for clip in clip_paths:
            try:
                os.remove(clip)
            except Exception:
                pass
        try:
            os.remove(concat_list_path)
        except Exception:
            pass
        
        # 영상 생성 완료 후 메모리 즉시 해제 (PC 먹통 방지)
        gc.collect()

        return final_output_path

def get_task_status(task_id):
    status = task_status_store.get(task_id, {"status": "error", "error": "존재하지 않는 작업입니다."})
    # Map internal fields to what the frontend expects
    result = dict(status)
    result["step"] = result.get("message", "")
    return result

def cancel_task(task_id):
    """Cancel a running video generation task and clean up."""
    instance = task_instance_store.get(task_id)
    if not instance:
        return {"success": False, "error": "존재하지 않는 작업입니다."}
    if instance.status.get("completed"):
        return {"success": False, "error": "이미 완료된 작업입니다."}
    instance.abort()
    return {"success": True, "message": "중단 요청이 접수되었습니다."}



# ═══════════ SEMI-AUTO: Scene Generator ═══════════

class SceneGenerator(VideoMaker):
    """Generates scene assets (images + TTS) without final video synthesis.
    Reuses VideoMaker's pipeline steps 1-3, then returns scene data for editing."""

    def _run_pipeline(self):
        try:
            script = self.params.get('script', '')
            voice = self.params.get('voice', 'male-calm')
            style = self.params.get('style', 'cinematic')
            ratio = self.params.get('ratio', '9:16')

            if not script.strip():
                self._fail("입력된 대본이 없습니다.")
                return

            self._check_abort()
            self._update_status(15, "대본 분석 및 파트 분리 중 (Gemini)...")
            scenes = self._process_gemini_scenes(script, style, ratio)

            if not scenes:
                self._fail("씬 분리에 실패했습니다.")
                return

            print(f"[SceneGenerator Task {self.task_id}] {len(scenes)}개 씬 분리 완료.")

            # Extract thumbnail prompt
            if scenes:
                thumb_prompt = scenes[0].pop('_thumbnail_prompt', '')
                if thumb_prompt:
                    self.status['thumbnail_prompt'] = thumb_prompt

            self._check_abort()
            self._update_status(40, "TTS 음성 합성 중...")
            task_dir = os.path.join(_APP_BASE_DIR, "static", "outputs", self.task_id)
            os.makedirs(task_dir, exist_ok=True)

            scenes = self._synthesize_audio_scenes(scenes, voice, task_dir)

            self._check_abort()
            self._update_status(70, "씬별 이미지 생성 중 (Gemini Flash Image)...")
            scenes = self._generate_images_gemini_flash(scenes, ratio, task_dir)

            self._check_abort()
            self._update_status(95, "씬 소재 정리 중...")

            # Build scene data for the editor
            scene_data = []
            for i, scene in enumerate(scenes):
                audio_path = scene.get('audio_path', '')
                image_path = scene.get('image_path', '')
                # Convert absolute paths to relative URLs
                audio_url = ''
                image_url = ''
                if audio_path and os.path.exists(audio_path):
                    audio_url = f"/static/outputs/{self.task_id}/{os.path.basename(audio_path)}"
                if image_path and os.path.exists(image_path):
                    image_url = f"/static/outputs/{self.task_id}/{os.path.basename(image_path)}"

                # Use audio_duration from TTS step (already calculated)
                duration = scene.get('audio_duration', 3.0)
                if not duration:
                    duration = 3.0

                scene_data.append({
                    'index': i,
                    'narration': scene.get('narration', ''),
                    'image_prompt': scene.get('image_prompt', ''),
                    'image_url': image_url,
                    'audio_url': audio_url,
                    'duration': round(float(duration), 1),
                    'tts_provider': self.params.get('tts_provider', 'aws') if self.params else 'aws',
                    'voice': self.params.get('voice', voice) if self.params else voice,
                })

            self.status["status"] = "completed"
            self.status["completed"] = True
            self.status["scenes"] = scene_data
            self.status["task_dir"] = task_dir
            self.status["message"] = "씬 소재 생성 완료! 편집기가 열립니다."
            self.status["progress"] = 100

            # Save metadata.json for later task loading
            try:
                import json
                metadata_path = os.path.join(task_dir, "metadata.json")
                meta_obj = {
                    "scenes": scene_data,
                    "ratio": ratio,
                    "style": style,
                    "style_keywords": self.params.get('style_keywords', '') if self.params else '',
                    "additional_prompt": self.params.get('additional_prompt', '') if self.params else '',
                    "tts_provider": self.params.get('tts_provider', 'aws') if self.params else 'aws',
                    "voice": self.params.get('voice', voice) if self.params else voice,
                }
                with open(metadata_path, 'w', encoding='utf-8') as mf:
                    json.dump(meta_obj, mf, ensure_ascii=False, indent=2)
                print(f"[SceneGenerator Task {self.task_id}] metadata.json saved ({len(scene_data)} scenes)")
            except Exception as me:
                print(f"[SceneGenerator Task {self.task_id}] metadata.json save failed: {me}")

        except AbortedError:
            print(f"[SceneGenerator Task {self.task_id}] Task aborted by user. Preserving generated assets.")
            # Don't call _cleanup() — preserve already-generated assets for the editor
            self.status["status"] = "cancelled"
            self.status["error"] = "사용자에 의해 중단되었습니다."
            self.status["completed"] = True
        except Exception as e:
            self.status["status"] = "error"
            self._fail(f"씬 소재 생성 중 오류 발생: {str(e)}")


def render_from_scenes(task_id, edited_scenes, ratio='9:16', sfx_type='none', speed=1.0,
                       global_subtitle_phrases=None, subtitle_style=None):
    """편집기 최종 합성:
    1) 씬 정렬 (tl_start 기준)
    2) 씬별 클립 생성 (영상 trim/scale, 이미지 정지 클립, 없으면 블랙)
    3) 클립 이어붙이기 (절대경로 concat)
    4) _full_narration.mp3 오디오 mux
    5) subtitle_phrases 자막 소각
    """
    import subprocess, shutil, re as _re

    try:
        task_dir = os.path.join(_APP_BASE_DIR, "static", "outputs", task_id)
        os.makedirs(task_dir, exist_ok=True)

        task_status_store[task_id] = {
            "status": "running", "progress": 5,
            "message": "합성 준비 중...", "completed": False
        }

        # ── ffmpeg 경로 ─────────────────────────────────────────────────
        ffmpeg_bin = None
        try:
            import imageio_ffmpeg as _iff
            ffmpeg_bin = _iff.get_ffmpeg_exe()
        except Exception:
            ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"

        # ── 해상도 ──────────────────────────────────────────────────────
        if ratio == "16:9":  w, h = 1920, 1080
        elif ratio == "1:1": w, h = 1080, 1080
        else:                w, h = 1080, 1920   # 9:16 default

        app_dir  = _APP_BASE_DIR
        scale_vf = (f"scale={w}:{h}:force_original_aspect_ratio=decrease,"
                    f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=black,setsar=1")

        def url2path(url):
            """URL → 절대 파일경로 (쿼리스트링 제거)"""
            if not url: return ''
            url = str(url).split('?')[0]
            if url.startswith('/'): return os.path.join(app_dir, url.lstrip('/'))
            if os.path.isabs(url):  return url
            return ''

        # tl_start 기준 정렬
        scenes = sorted(edited_scenes, key=lambda s: float(s.get('tl_start') or 0))
        total  = len(scenes)

        clip_paths  = []
        all_phrases = []   # 절대 타임스탬프 자막 [{text, start, end}]
        cum_time    = 0.0

        # ── Step 1: 씬별 클립 생성 ────────────────────────────────────
        for i, s in enumerate(scenes):
            task_status_store[task_id].update({
                "progress": 10 + int(i / total * 68),
                "message":  f"씬 {i+1}/{total} 클립 생성 중..."
            })

            vid_path = url2path(s.get('video_url') or s.get('custom_video_url') or '')
            img_path = url2path(s.get('image_url') or '')
            dur      = float(s.get('tl_duration') or s.get('duration') or 3.0)
            clip_out = os.path.join(task_dir, f"clip_{i+1:02d}.mp4")

            if vid_path and os.path.exists(vid_path):
                cmd = [ffmpeg_bin, "-y", "-i", vid_path,
                       "-t", str(round(dur, 3)), "-vf", scale_vf,
                       "-r", "25", "-c:v", "libx264", "-preset", "fast",
                       "-pix_fmt", "yuv420p", "-an", clip_out]
                print(f"[render_from_scenes] 씬{i+1}: 영상 {os.path.basename(vid_path)} dur={dur:.1f}s")
            elif img_path and os.path.exists(img_path):
                motion = (s.get('image_motion') or '').replace('-', '_')
                print(f"[render_from_scenes] 쓬{i+1} image_motion={repr(s.get('image_motion'))} → normalized={repr(motion)} in_list={motion in _MOTION_TYPES}")
                if motion and motion in _MOTION_TYPES:
                    zp_vf = _build_image_motion_vf(w, h, motion, dur)
                    cmd = [ffmpeg_bin, "-y", "-loop", "1", "-framerate", "25",
                           "-t", str(round(dur, 3)), "-i", img_path,
                           "-filter_complex", zp_vf, "-map", "[v]", "-an",
                           "-c:v", "libx264", "-preset", "fast",
                           "-pix_fmt", "yuv420p", "-t", str(round(dur, 3)), clip_out]
                    print(f"[render_from_scenes] 씬{i+1}: 이미지+{motion} {os.path.basename(img_path)} dur={dur:.1f}s")
                else:
                    cmd = [ffmpeg_bin, "-y", "-loop", "1", "-i", img_path,
                           "-t", str(round(dur, 3)), "-vf", scale_vf,
                           "-r", "25", "-c:v", "libx264", "-preset", "fast",
                           "-pix_fmt", "yuv420p", "-an", clip_out]
                    print(f"[render_from_scenes] 씬{i+1}: 이미지(정지) {os.path.basename(img_path)} dur={dur:.1f}s")
            else:
                cmd = [ffmpeg_bin, "-y", "-f", "lavfi",
                       "-i", f"color=c=black:s={w}x{h}:r=25",
                       "-t", str(round(dur, 3)),
                       "-c:v", "libx264", "-preset", "fast",
                       "-pix_fmt", "yuv420p", "-an", clip_out]
                print(f"[render_from_scenes] ⚠️ 씬{i+1}: img/vid 없음 → 블랙 "
                      f"(img={s.get('image_url','')!r} vid={s.get('video_url','')!r})")

            result = subprocess.run(cmd, capture_output=True, timeout=180)

            if os.path.exists(clip_out) and os.path.getsize(clip_out) > 0:
                clip_paths.append(clip_out)
                print(f"[render_from_scenes] ✅ clip_{i+1:02d}.mp4 ({os.path.getsize(clip_out)//1024}KB)")
                # global_subtitle_phrases 없을 때만 per-scene phrases 수집 (fallback)
                if not global_subtitle_phrases:
                    sc_style = s.get('subtitle_style', {})
                    for p in (s.get('subtitle_phrases') or []):
                        ps = float(p.get('start', 0))
                        pe = float(p.get('end',   0))
                        if pe > ps and p.get('text'):
                            all_phrases.append({
                                'text':  p['text'].strip(),
                                'start': cum_time + ps,
                                'end':   cum_time + pe,
                                'style': sc_style,
                            })
            else:
                err = (result.stderr or b'').decode('utf-8', errors='replace')[-300:]
                print(f"[render_from_scenes] ❌ 씬{i+1} 클립 실패: {err}")

            cum_time += dur

        if not clip_paths:
            raise Exception("합성할 클립이 없습니다. 이미지/영상 파일을 확인해주세요.")

        # ── Step 2: 클립 이어붙이기 ───────────────────────────────────
        task_status_store[task_id].update({
            "progress": 80, "message": f"{len(clip_paths)}개 클립 이어붙이는 중..."
        })
        print(f"[render_from_scenes] concat: {len(clip_paths)}개 클립")

        concat_list = os.path.join(task_dir, "concat_list.txt")
        with open(concat_list, 'w', encoding='utf-8') as f:
            for clip in clip_paths:
                f.write(f"file '{clip.replace(chr(92), '/')}'\n")  # 절대경로 사용

        concat_nosub  = os.path.join(task_dir, "concat_nosub.mp4")
        full_nar_path = os.path.join(task_dir, "_full_narration.mp3")

        if not os.path.exists(full_nar_path):
            raise Exception(
                f"나레이션 오디오 파일이 없습니다 (_full_narration.mp3).\n"
                f"TTS 음성 생성 단계를 다시 실행해주세요.\n"
                f"경로: {full_nar_path}"
            )
        concat_cmd = [ffmpeg_bin, "-y",
                      "-f", "concat", "-safe", "0", "-i", concat_list,
                      "-i", full_nar_path,
                      "-map", "0:v", "-map", "1:a",
                      "-c:v", "libx264", "-preset", "ultrafast",
                      "-c:a", "aac", "-b:a", "192k",
                      "-shortest", "-pix_fmt", "yuv420p",
                      "-movflags", "+faststart", concat_nosub]
        print("[render_from_scenes] 오디오: _full_narration.mp3")

        r2 = subprocess.run(concat_cmd, capture_output=True, timeout=1800)
        if not os.path.exists(concat_nosub) or os.path.getsize(concat_nosub) == 0:
            err = (r2.stderr or b'').decode('utf-8', errors='replace')[-500:]
            raise Exception(f"클립 이어붙이기 실패: {err}")
        print(f"[render_from_scenes] concat_nosub.mp4 완료 ({os.path.getsize(concat_nosub)//1024}KB)")

        # ── Step 3: 자막 소각 ─────────────────────────────────────────
        task_status_store[task_id].update({"progress": 93, "message": "자막 합성 중..."})
        final_path = os.path.join(task_dir, "generated_video.mp4")

        # ★ global_subtitle_phrases 우선 사용 (프론트 편집기 최종 자막, 절대 타임스탬프)
        if global_subtitle_phrases:
            _gsp_style = subtitle_style or {}
            all_phrases = [
                {'text': p.get('text','').strip(), 'start': float(p.get('start',0)), 'end': float(p.get('end',0)), 'style': _gsp_style}
                for p in global_subtitle_phrases
                if p.get('text','').strip() and float(p.get('end',0)) > float(p.get('start',0))
            ]
            print(f"[render_from_scenes] 자막: global_subtitle_phrases 사용 ({len(all_phrases)}구절)")

        sub_burned = False
        if all_phrases:
            try:
                # ── 폰트 경로 탐색 ──
                # [mac] _find_system_korean_font 헬퍼로 통일 (Windows/macOS/Linux + 번들 폴백)
                _font_path = _find_system_korean_font(prefer_bold=True) or None
                if not _font_path:
                    _proj_font = os.path.join(_APP_BASE_DIR, 'static', 'fonts', 'NanumGothic-ExtraBold.ttf')
                    if os.path.exists(_proj_font): _font_path = _proj_font

                def _esc(txt):
                    """ffmpeg drawtext 특수문자 이스케이프"""
                    return (txt
                        .replace('\\', '\\\\')
                        .replace('%', '%%')      # ★ % → %% (ffmpeg 포맷 지정자 방지)
                        .replace("'", "\\'")
                        .replace(':', '\\:')
                        .replace(',', '\\,')
                        .replace('[', '\\[')
                        .replace(']', '\\]')
                    )

                # ── 9:16 Shorts / 16:9 Longform 스타일 분기 ──
                _is_shorts = (ratio in ('9:16', '1:1'))
                _fontsize   = 60 if _is_shorts else 40
                _margin_v   = int(h * 0.08)  # 화면 아래에서 8% 위 (default)

                # ── subtitle_style 적용 ──
                _st = subtitle_style or {}

                # 폰트명 매핑 (에디터 font-id → 실제 폰트명)
                _font_map = {
                    'nanumgothic': 'NanumGothic',
                    'blackhansans': 'Black Han Sans',
                    'gmarketsans': 'Gmarket Sans',
                    'cafe24ssurround': 'Cafe24 Ssurround',
                    'jua': 'Jua',
                    'dohyeon': 'Do Hyeon',
                    'gamjaflower': 'Gamja Flower',
                    'nanumpen': 'Nanum Pen Script',
                }
                # 기본 폰트명 탐색 (ASS 자막 fontname 필드용 — 이름만, 경로 아님)
                # [mac] Windows 는 'Malgun Gothic' 기본, macOS 는 시스템 한글 폰트 이름.
                #       libass 가 fontname 으로 시스템 폰트 매칭하므로 OS 별 일반적 이름 사용.
                if sys.platform == 'darwin':
                    _font_name = 'AppleGothic'
                elif sys.platform == 'win32':
                    _font_name = 'Malgun Gothic'
                    _wf = os.path.join(os.environ.get('WINDIR', 'C:\\Windows'), 'Fonts')
                    for _fc2, _fn2 in [('malgunbd.ttf','Malgun Gothic Bold'),
                                       ('malgun.ttf','Malgun Gothic'),
                                       ('NanumGothicBold.ttf','NanumGothicBold'),
                                       ('NanumGothic.ttf','NanumGothic')]:
                        if os.path.exists(os.path.join(_wf, _fc2)):
                            _font_name = _fn2; break
                else:
                    _font_name = 'NanumGothic'  # Linux 기본
                # subtitle_style의 font가 있으면 override
                if _st.get('font') in _font_map:
                    _font_name = _font_map[_st['font']]

                # 폰트 크기: style 우선, 없으면 기본값
                _fontsize = int(_st.get('fontSize', _fontsize))

                # CSS #RRGGBB → ASS &H00BBGGRR 변환
                def _hex2ass(hx, default, alpha='00'):
                    try:
                        _h = (hx or '').lstrip('#')
                        if len(_h) == 6:
                            return f'&H{alpha}{_h[4:6]}{_h[2:4]}{_h[0:2]}'.upper()
                    except Exception: pass
                    return default

                _pc = _hex2ass(_st.get('color', '#ffffff'), '&H00FFFFFF')
                _oc = _hex2ass(_st.get('strokeColor', '#000000'), '&H00000000')
                _bc_col = _hex2ass(_st.get('boxColor', ''), '&H64000000', alpha='4D') if _st.get('boxColor') else '&H64000000'
                _sc_col = _hex2ass(_st.get('shadowColor', ''), '&H64000000', alpha='64') if _st.get('shadowColor') else '&H64000000'

                # 자막 정렬 (verticalPos → ASS Alignment)
                _vpos = _st.get('verticalPos', 'bottom')
                _align = {'top': 8, 'middle': 5, 'bottom': 2}.get(_vpos, 2)

                # BoxStyle: boxColor 있으면 BorderStyle=3 (불투명 배경박스), 없으면 1 (외곽선)
                _has_box = bool(_st.get('boxColor'))
                _bstyle    = 3 if _has_box else 1
                _outline_w = 22 if _has_box else (3 if _st.get('strokeColor') else 2) # 박스 패딩을 위해 Outline 값을 조정 (22)
                _shadow_w  = 1 if _st.get('shadowColor') else 0
                _back_col  = _bc_col if _has_box else _sc_col

                _margin_v = 0 if _align == 5 else int(h * 0.08)

                # MarginV: posTop(%) 기반 계산
                _pos_top = _st.get('posTop')
                if _pos_top is not None:
                    try:
                        _pt = float(_pos_top)
                        if _align == 8:
                            _margin_v = int(h * _pt / 100)
                        elif _align == 2:
                            _margin_v = int(h * (1.0 - _pt / 100) - _fontsize)
                    except Exception: pass

                def _tc(sec):
                    """초 → ASS 타임코드 H:MM:SS.cc"""
                    sec = max(0.0, float(sec))
                    h_  = int(sec // 3600)
                    m_  = int((sec % 3600) // 60)
                    s_  = int(sec % 60)
                    cs  = int(round((sec - int(sec)) * 100))
                    return f"{h_}:{m_:02d}:{s_:02d}.{cs:02d}"

                # ── ASS 파일 생성 ──
                _ass_lines = [
                    "[Script Info]",
                    f"PlayResX: {w}",
                    f"PlayResY: {h}",
                    "ScriptType: v4.00+",
                    "WrapStyle: 0",
                    "",
                    "[V4+ Styles]",
                    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
                    f"Style: Default,{_font_name},{_fontsize},{_pc},&H00000000,{_oc},{_back_col},-1,0,{_bstyle},{_outline_w},{_shadow_w},{_align},10,10,{_margin_v},1",
                    "",
                    "[Events]",
                    "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
                ]
                _event_count = 0
                for _p in all_phrases:
                    _txt = (_p.get('text','') or '').strip()
                    _ts  = float(_p.get('start', 0))
                    _te  = float(_p.get('end',   0))
                    if not _txt or _te <= _ts: continue
                    # ASS 텍스트: 줄바꿈은 \N, 나머지 그대로 (% 포함)
                    _ass_txt = _txt.replace('\n', r'\N')
                    _ass_lines.append(f"Dialogue: 0,{_tc(_ts)},{_tc(_te)},Default,,0,0,0,,{_ass_txt}")
                    _event_count += 1

                if _event_count > 0:
                    # ASS 파일을 task_dir에 저장 (ASCII-safe 경로로 처리)
                    _ass_path = os.path.join(task_dir, '_subs.ass')
                    with open(_ass_path, 'w', encoding='utf-8-sig') as _af:
                        _af.write('\n'.join(_ass_lines))

                    # ffmpeg ass 필터: Windows 경로의 ':'를 '\\:'로
                    _ff_ass = _ass_path.replace('\\', '/').replace(':', '\\:')
                    _fonts_dir = os.path.join(_APP_BASE_DIR, 'static', 'fonts').replace('\\', '/').replace(':', '\\:')
                    _ass_filter = f"ass='{_ff_ass}':fontsdir='{_fonts_dir}'"

                    sub_cmd = [ffmpeg_bin, "-y", "-i", concat_nosub,
                               "-vf", _ass_filter,
                               "-c:v", "libx264", "-preset", "fast",
                               "-c:a", "copy", "-pix_fmt", "yuv420p",
                               "-movflags", "+faststart", final_path]
                    r3 = subprocess.run(sub_cmd, capture_output=True, timeout=600)
                    if os.path.exists(final_path) and os.path.getsize(final_path) > 0:
                        sub_burned = True
                        try: os.remove(concat_nosub)
                        except Exception: pass
                        try: os.remove(_ass_path)
                        except Exception: pass
                        print(f"[render_from_scenes] ✅ ASS 자막 소각 완료 ({_event_count}구절)")
                    else:
                        err3 = (r3.stderr or b'').decode('utf-8', errors='replace')[-500:]
                        print(f"[render_from_scenes] ⚠️ ASS 자막 실패: {err3[-300:]}")
                else:
                    print("[render_from_scenes] ⚠️ 유효 자막 구절 없음 (0개)")
            except Exception as sub_err:
                print(f"[render_from_scenes] ⚠️ 자막 예외: {sub_err}")

        if not sub_burned:
            shutil.move(concat_nosub, final_path)

        # ── 썰쇼츠 템플릿 오버레이 패스 (편집기 합성 경로 누락 수정) ─────
        # [bugfix] 자동 합성(_create_video_for_task)은 _apply_template_overlay_pass 호출 하는데
        #         편집기 합성(render_from_scenes) 은 호출 안 해서 1:1 영상이 그대로 박힘.
        #         같은 메서드를 SimpleNamespace stub 으로 재사용 (코드 중복 회피).
        try:
            from types import SimpleNamespace as _SN_tpl
            _stub = _SN_tpl(task_id=task_id)
            _tpl_out = VideoMaker._apply_template_overlay_pass(
                _stub, final_path, task_dir, ratio, ffmpeg_bin,
            )
            if _tpl_out:
                shutil.move(_tpl_out, final_path)
                print(f"[render_from_scenes] 썰쇼츠 템플릿 적용 완료 (1:1 → 1080x1920 캔버스)")
        except Exception as _e_tpl:
            print(f"[render_from_scenes] ⚠️ 템플릿 적용 예외 (원본 유지): {_e_tpl}")

        # ── 완료 ──────────────────────────────────────────────────────
        video_url = f"/static/outputs/{task_id}/generated_video.mp4"
        task_status_store[task_id].update({
            "status": "completed", "progress": 100,
            "message": "영상 렌더링 완료!", "completed": True,
            "video_url": video_url
        })
        _save_to_completed_folder(
            os.path.join(_APP_BASE_DIR, 'static', 'outputs', task_id, 'generated_video.mp4'),
            label="video"
        )
        print(f"[render_from_scenes] ★ 완료: {video_url}")
        return {"success": True, "video_url": video_url}

    except Exception as e:
        import traceback as _tb
        _full_tb = _tb.format_exc()
        print(f"[render_from_scenes] 오류: {e}\n{_full_tb}")
        task_status_store[task_id] = {
            "status": "error",
            "error":  f"최종 렌더링 오류: {str(e)}",
            "completed": True
        }
        # [crash-report] 자체 서버에 자동 전송 — 실패 무시
        try:
            _send_crash_report_video_maker(
                report_type='render_from_scenes',
                error_class=type(e).__name__,
                error_msg=str(e),
                tb_str=_full_tb,
                task_id=task_id,
                extra={'ratio': ratio, 'scene_count': len(edited_scenes) if edited_scenes else 0},
            )
        except Exception:
            pass
        return {"success": False, "error": str(e)}


# ═══════════════════════════════════════════════════════════════════════════
# StepByStepPipeline — 단계별 확인 생성 (6단계 위자드용)
# ═══════════════════════════════════════════════════════════════════════════

class StepByStepPipeline(VideoMaker):
    """단계별로 실행하는 파이프라인.
    각 단계를 독립적으로 실행하고 progress.json 에 결과를 저장한다.
    사용자가 각 단계를 확인/수정한 뒤 다음 단계를 트리거할 수 있다.
    """

    PROGRESS_FILE = "progress.json"

    # ── progress.json 저장 ─────────────────────────────────────────────────
    def _save_progress(self, current_step: int, scenes: list = None, settings: dict = None):
        """현재 상태를 progress.json 에 저장."""
        import json as _json
        from datetime import datetime as _dt
        task_dir = os.path.join(_APP_BASE_DIR, "static", "outputs", self.task_id)
        os.makedirs(task_dir, exist_ok=True)
        path = os.path.join(task_dir, self.PROGRESS_FILE)
        # 기존 파일이 있으면 로드해서 병합
        existing = {}
        if os.path.exists(path):
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    existing = _json.load(f)
            except Exception:
                pass
        data = {
            "task_id": self.task_id,
            "current_step": current_step,
            "settings": settings or existing.get("settings", {}),
            "scenes": scenes if scenes is not None else existing.get("scenes", []),
            "created_at": existing.get("created_at", _dt.now().isoformat()),
            "updated_at": _dt.now().isoformat(),
        }
        with open(path, 'w', encoding='utf-8') as f:
            _json.dump(data, f, ensure_ascii=False, indent=2)
        print(f"[StepPipeline {self.task_id}] progress.json 저장 (step={current_step}, scenes={len(data['scenes'])})")

    # ── progress.json 로드 (정적) ──────────────────────────────────────────
    @staticmethod
    def load_progress(task_id: str, app_dir: str) -> dict:
        """저장된 progress.json 로드. 없으면 None 반환."""
        import json as _json
        path = os.path.join(app_dir, "static", "outputs", task_id, StepByStepPipeline.PROGRESS_FILE)
        if not os.path.exists(path):
            return None
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return _json.load(f)
        except Exception as e:
            print(f"[StepPipeline] progress.json 로드 실패 ({task_id}): {e}")
            return None

    # ── 미완료 작업 탐지 (정적) ────────────────────────────────────────────
    @staticmethod
    def find_latest_in_progress(app_dir: str) -> dict:
        """static/outputs/ 에서 미완료(step<7) progress.json 를 탐색해 반환."""
        import json as _json
        outputs_dir = os.path.join(app_dir, "static", "outputs")
        if not os.path.exists(outputs_dir):
            return None
        candidates = []
        try:
            for folder in os.listdir(outputs_dir):
                prog_path = os.path.join(outputs_dir, folder, StepByStepPipeline.PROGRESS_FILE)
                if not os.path.exists(prog_path):
                    continue
                try:
                    with open(prog_path, 'r', encoding='utf-8') as f:
                        data = _json.load(f)
                    step = data.get("current_step", 0)
                    # step 7 = 편집기로 넘어간 완료 상태 → 제외
                    if step < 7:
                        mtime = os.path.getmtime(prog_path)
                        candidates.append((mtime, data))
                except Exception:
                    pass
        except Exception:
            pass
        if not candidates:
            return None
        # 가장 최근 것 반환
        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]

    # ── 단계 4: 씬 분할 (Stage 1) ─────────────────────────────────────────
    def run_scene_split(self):
        """Stage 1: Gemini 씬 분할 실행 → progress.json 저장"""
        import time as _t
        try:
            self._update_status(5, "대본 분석 및 씬 분리 중 (Gemini)...")
            settings = self.params.copy()
            script = settings.get('script', '')
            style  = settings.get('style', 'cinematic')
            ratio  = settings.get('ratio', '9:16')

            if not script.strip():
                self._fail("입력된 대본이 없습니다.")
                return

            self._check_abort()
            scenes = self._process_gemini_scenes(script, style, ratio)

            if not scenes:
                self._fail("씬 분리에 실패했습니다.")
                return

            # Extract thumbnail prompt
            if scenes:
                thumb_prompt = scenes[0].pop('_thumbnail_prompt', '')
                if thumb_prompt:
                    self.status['thumbnail_prompt'] = thumb_prompt

            # ── 길이 재조정 (VideoMaker._run_pipeline 과 동일 로직) ──────
            import re as _re_bal
            _full_narr = ' '.join(sc.get('narration', '') for sc in scenes)
            _ko_ct = len(_re_bal.findall(r'[\uAC00-\uD7AF]', _full_narr))
            _en_ct = len(_re_bal.findall(r'[a-zA-Z]', _full_narr))
            _MAX = 83 if _ko_ct >= _en_ct else 150
            rebalanced = []
            for sc in scenes:
                queue = [sc]
                parts = []
                while queue:
                    item = queue.pop(0)
                    narr = item.get('narration', '').strip()
                    narr_len = len(_re_bal.sub(r'\s+', '', narr))
                    if narr_len <= _MAX:
                        parts.append(item)
                        continue
                    sentences = _re_bal.split(r'(?<=[.!?。])\s+', narr)
                    sentences = [s.strip() for s in sentences if s.strip()]
                    if len(sentences) >= 2:
                        mid = len(sentences) // 2
                        p1 = ' '.join(sentences[:mid])
                        p2 = ' '.join(sentences[mid:])
                    else:
                        words = narr.split()
                        mid = len(words) // 2
                        p1 = ' '.join(words[:mid])
                        p2 = ' '.join(words[mid:])
                    sc1 = dict(item); sc1['narration'] = p1
                    sc2 = dict(item); sc2['narration'] = p2
                    sc2['image_prompt'] = item.get('image_prompt', '') + ', slightly different angle'
                    queue.insert(0, sc2)
                    queue.insert(0, sc1)
                rebalanced.extend(parts)
            _MIN = (28 if _ko_ct >= _en_ct else 50) if ratio not in ('9:16', '1:1') else 0
            merged = []
            i = 0
            while i < len(rebalanced):
                sc = rebalanced[i]
                narr_len = len(_re_bal.sub(r'\s+', '', sc.get('narration', '')))
                if narr_len < _MIN and i + 1 < len(rebalanced):
                    nxt = rebalanced[i + 1]
                    combined = dict(sc)
                    combined['narration'] = sc.get('narration', '').strip() + ' ' + nxt.get('narration', '').strip()
                    rebalanced[i + 1] = combined
                    i += 1
                    continue
                merged.append(sc)
                i += 1
            rebalanced = merged
            if len(rebalanced) != len(scenes):
                for idx, sc in enumerate(rebalanced):
                    sc['scene_number'] = idx + 1
                scenes = rebalanced

            # scene_number 정규화
            for idx, sc in enumerate(scenes):
                sc['scene_number'] = idx + 1

            # ── 중복 나레이션 검출 (Gemini 반복 생성 방지) ──────────────
            _seen_narrs = {}
            _dup_pairs = []
            for idx, sc in enumerate(scenes):
                _narr_key = sc.get('narration', '').strip()
                if _narr_key in _seen_narrs:
                    _dup_pairs.append((_seen_narrs[_narr_key] + 1, idx + 1))
                else:
                    _seen_narrs[_narr_key] = idx
            if _dup_pairs:
                _dup_msg = ', '.join(f'씬{a}=씬{b}' for a, b in _dup_pairs)
                self.status['duplicate_warning'] = f'중복 씬 발견: {_dup_msg}'
                print(f"[StepPipeline {self.task_id}] ⚠️ 중복 나레이션 감지: {_dup_msg}")

            # 씬 데이터를 직렬화 가능한 형태로 변환
            scene_list = []
            for sc in scenes:
                scene_list.append({
                    'scene_number': sc.get('scene_number', 0),
                    'narration': sc.get('narration', ''),
                    'image_prompt': sc.get('image_prompt', ''),
                    'visual_direction': sc.get('visual_direction', ''),
                })

            self._save_progress(current_step=4, scenes=scene_list, settings=settings)

            self.status["status"] = "completed"
            self.status["completed"] = True
            self.status["scenes"] = scene_list
            self.status["progress"] = 100
            self.status["message"] = f"씬 분할 완료 ({len(scene_list)}개 씬)"
            print(f"[StepPipeline {self.task_id}] run_scene_split 완료: {len(scene_list)}씬")

        except AbortedError:
            self.status["status"] = "cancelled"
            self.status["completed"] = True
            self.status["error"] = "사용자에 의해 중단되었습니다."
        except Exception as e:
            import traceback as _tb
            print(f"[StepPipeline {self.task_id}] run_scene_split 오류: {e}\n{_tb.format_exc()}")
            self._fail(f"씬 분할 오류: {str(e)}")

    def start_scene_split(self):
        thread = threading.Thread(target=self.run_scene_split)
        thread.start()

    # ── 단계 5: TTS 합성 (Stage 2) ────────────────────────────────────────
    def run_tts(self, scenes: list):
        """Stage 2: TTS 음성 합성 → progress.json 저장"""
        try:
            settings = self.params.copy()
            voice = settings.get('voice', 'nova')
            task_dir = os.path.join(_APP_BASE_DIR, "static", "outputs", self.task_id)
            os.makedirs(task_dir, exist_ok=True)

            self._update_status(10, "TTS 음성 합성 중...")
            self._check_abort()

            # narration 텍스트로 씬 객체 재구성
            scene_objs = []
            for sc in scenes:
                scene_objs.append({
                    'scene_number': sc.get('scene_number', 0),
                    'narration': sc.get('narration', ''),
                    'image_prompt': sc.get('image_prompt', ''),
                    'visual_direction': sc.get('visual_direction', ''),
                })

            # tts_script(교정본)가 있으면 씬별 tts_narration 매핑 (자막은 narration 원본 유지)
            _tts_script = settings.get('tts_script', '')
            if _tts_script:
                scene_objs = self._map_tts_to_scenes(scene_objs, _tts_script)
                print(f"[StepPipeline {self.task_id}] TTS 교정본 적용: {len(scene_objs)}씬")

            result_scenes = self._synthesize_audio_scenes(scene_objs, voice, task_dir)

            # ── word_map 기반 subtitle_phrases 타이밍 계산 ──────────────────
            # _map_tts_to_scenes에서 생성한 원본↔교정본 단어 매핑으로
            # 교정본 단어의 _fwords 타이밍을 원본 단어에 정확히 적용
            try:
                _timing_path = os.path.join(task_dir, '_full_narration_timing.json')
                if os.path.isfile(_timing_path):
                    import re as _re_wm
                    with open(_timing_path, encoding='utf-8') as _tf:
                        _raw = json.load(_tf)
                    _fwords_wm = []
                    for _rw in _raw:
                        if not _rw.get('text', '').strip():
                            continue
                        if 'offset' in _rw:  # Polly 포맷 (100ns 단위)
                            _s = _rw['offset'] / 10_000_000
                            _e = (_rw['offset'] + _rw.get('duration', 0)) / 10_000_000
                        else:  # ElevenLabs 포맷 (초 단위)
                            _s = float(_rw.get('start', 0))
                            _e = float(_rw.get('end', _s + 0.05))
                        if _e <= _s:
                            _e = _s + 0.05
                        _fwords_wm.append({'text': _rw['text'], 'start': _s, 'end': _e})

                    # ── 2단계: timing.json 단어로 씬별 tts_narration 재설정 ──────
                    # 교정본 유무 관계없이 항상 실행:
                    # Polly 발화형(이천십팔년, 에이아이 등) 단어를 tts_narration으로 설정
                    # → load_task_scenes에서 발화형으로 검색해 자막 타이밍 정확도 보장
                    for _sc in result_scenes:
                        _t0 = _sc.get('full_audio_start_sec')
                        _t1 = _sc.get('full_audio_end_sec')
                        if _t0 is None or _t1 is None:
                            continue
                        # 상한 strict (<t1): 다음 씬 첫 단어 제외
                        _sc_tts = [w['text'] for w in _fwords_wm
                                   if w['start'] >= _t0 - 0.01 and w['start'] < _t1]
                        if _sc_tts:
                            _sc['tts_narration'] = ' '.join(_sc_tts)
                            print(f"[StepPipeline] 씬{_sc.get('scene_number','?')} tts_narration 재설정: {len(_sc_tts)}단어")

                    # 교정본 단어 → _fwords 인덱스 매핑 (순서 기반)
                    def _norm_wm(t):
                        return _re_wm.sub(r'[^가-힣a-zA-Z0-9]', '', t)

                    for _sc in result_scenes:
                        _word_map = _sc.get('_word_map')
                        _narration = (_sc.get('narration') or '').strip()
                        _t0 = _sc.get('full_audio_start_sec')
                        _t1 = _sc.get('full_audio_end_sec')
                        if not _word_map or not _narration or _t0 is None or _t1 is None:
                            continue

                        # 씬 구간 _fwords 추출
                        _sc_words = [w for w in _fwords_wm
                                     if w['start'] >= _t0 - 0.05 and w['end'] <= _t1 + 0.05]
                        if not _sc_words:
                            continue
                        _sc_n = len(_sc_words)

                        # 원본 단어별 타이밍: exact 단어는 tts_idx 직접, 변경 단어만 비율
                        _tts_n = max(max(m['tts_idx'] for m in _word_map) + 1, 1)
                        _orig_word_timings = []  # [(orig_word, start, end)]
                        for _wm in _word_map:
                            if _wm.get('exact'):
                                # equal 단어: tts_idx 직접 사용
                                _sc_idx = min(_wm['tts_idx'], _sc_n - 1)
                            else:
                                # 변경 단어: 비율로 근사
                                _sc_idx = min(round(_wm['tts_idx'] / _tts_n * _sc_n), _sc_n - 1)
                            _sc_idx_end = min(_sc_idx + 1, _sc_n - 1)
                            _orig_word_timings.append((
                                _wm['orig'],
                                _sc_words[_sc_idx]['start'],
                                _sc_words[_sc_idx_end]['end'],
                            ))

                        # 원본 단어들을 MAX_CHARS로 구절 묶기
                        _ratio_type = self.params.get('ratio', '9:16') if self.params else '9:16'
                        _MAX_CHARS = 8 if _ratio_type == '9:16' else 34
                        _phrases = []
                        _buf_words2, _buf_start2, _buf_end2 = [], None, None
                        for _ow, _ws, _we in _orig_word_timings:
                            _cur_len = len(_re_wm.sub(r'[^가-힣a-zA-Z0-9]', '', ' '.join(_buf_words2)))
                            _add_len = len(_re_wm.sub(r'[^가-힣a-zA-Z0-9]', '', _ow))
                            if _buf_words2 and _cur_len + _add_len > _MAX_CHARS:
                                _phrases.append({
                                    'text': ' '.join(_buf_words2),
                                    'start': round(_buf_start2, 3),
                                    'end': round(_buf_end2, 3),
                                })
                                _buf_words2, _buf_start2, _buf_end2 = [_ow], _ws, _we
                            else:
                                _buf_words2.append(_ow)
                                if _buf_start2 is None:
                                    _buf_start2 = _ws
                                _buf_end2 = _we
                        if _buf_words2:
                            _phrases.append({
                                'text': ' '.join(_buf_words2),
                                'start': round(_buf_start2, 3),
                                'end': round(_buf_end2, 3),
                            })
                        if _phrases:
                            # Pass1: end 줄이기 + 최소 0.1s 보장
                            for _di in range(len(_phrases) - 1):
                                if _phrases[_di]['end'] > _phrases[_di + 1]['start']:
                                    _phrases[_di]['end'] = round(_phrases[_di + 1]['start'] - 0.02, 3)
                                if _phrases[_di]['end'] - _phrases[_di]['start'] < 0.1:
                                    _phrases[_di]['end'] = round(_phrases[_di]['start'] + 0.1, 3)
                            # Pass2: 최소값 보정으로 재발생한 overlap → 다음 start 밀기
                            for _di in range(1, len(_phrases)):
                                if _phrases[_di]['start'] < _phrases[_di - 1]['end'] + 0.02:
                                    _phrases[_di]['start'] = round(_phrases[_di - 1]['end'] + 0.02, 3)
                            _sc['subtitle_phrases'] = _phrases

                    print(f"[StepPipeline {self.task_id}] word_map 기반 subtitle_phrases 타이밍 계산 완료")
            except Exception as _te:
                print(f"[StepPipeline {self.task_id}] subtitle_phrases 타이밍 계산 실패(무시): {_te}")

            # ffmpeg로 씬별 오디오 클립 추출 (Step 5 미리듣기용)
            try:
                ffmpeg_bin = self._get_ffmpeg_bin()
                full_audio_path = result_scenes[0].get('audio_path', '') if result_scenes else ''
                if full_audio_path and os.path.exists(full_audio_path):
                    import subprocess as _sp
                    for _si, _sc in enumerate(result_scenes):
                        _start = _sc.get('full_audio_start_sec')
                        _end   = _sc.get('full_audio_end_sec')
                        if _start is None or _end is None:
                            continue
                        _clip_path = os.path.join(task_dir, f'step_scene_{_si+1}.mp3')
                        _sp.run([
                            ffmpeg_bin, '-y',
                            '-ss', str(_start), '-to', str(_end),
                            '-i', full_audio_path,
                            '-c', 'copy', _clip_path
                        ], capture_output=True, timeout=30)
                        if os.path.exists(_clip_path) and os.path.getsize(_clip_path) > 0:
                            result_scenes[_si]['clip_audio_path'] = _clip_path
                            print(f"[StepPipeline] ✅ 씬{_si+1} 클립 추출: {os.path.getsize(_clip_path)//1024}KB ({_start:.2f}s~{_end:.2f}s)")
                        else:
                            print(f"[StepPipeline] ❌ 씬{_si+1} 클립 추출 실패: 파일 없음 ({_clip_path}), start={_start} end={_end}")
            except Exception as _clip_err:
                print(f"[StepPipeline] ❌ 씬별 클립 추출 오류: {_clip_err}")

            # 결과 직렬화
            scene_list = []
            for i, sc in enumerate(result_scenes):
                # 씬별 클립이 있으면 우선 사용, 없으면 전체 파일
                clip_path = sc.get('clip_audio_path', '')
                full_path = sc.get('audio_path', '')
                use_path = clip_path if (clip_path and os.path.exists(clip_path)) else full_path
                audio_url = ''
                if use_path and os.path.exists(use_path):
                    audio_url = f"/static/outputs/{self.task_id}/{os.path.basename(use_path)}"
                    print(f"[StepPipeline] 씬{i+1} audio_url → {os.path.basename(use_path)} ({'클립' if use_path == clip_path else '전체파일 fallback'})")
                else:
                    print(f"[StepPipeline] ❌ 씬{i+1} audio_url 없음 (clip={clip_path}, full={full_path})")
                scene_list.append({
                    'scene_number': sc.get('scene_number', 0),
                    'narration': sc.get('narration', ''),
                    'tts_narration': sc.get('tts_narration', ''),
                    'image_prompt': sc.get('image_prompt', ''),
                    'visual_direction': sc.get('visual_direction', ''),
                    'audio_url': audio_url,
                    'audio_duration': round(float(sc.get('audio_duration', 3.0)), 2),
                    'full_audio_start_sec': sc.get('full_audio_start_sec'),
                    'full_audio_end_sec': sc.get('full_audio_end_sec'),
                    'subtitle_phrases': [],  # 편집기에서 _charpos_map_phrases로 계산하므로 미저장
                })

            self._save_progress(current_step=5, scenes=scene_list, settings=settings)

            self.status["status"] = "completed"
            self.status["completed"] = True
            self.status["scenes"] = scene_list
            self.status["progress"] = 100
            self.status["message"] = f"TTS 합성 완료 ({len(scene_list)}개 씬)"
            print(f"[StepPipeline {self.task_id}] run_tts 완료: {len(scene_list)}씬")

        except AbortedError:
            self.status["status"] = "cancelled"
            self.status["completed"] = True
            self.status["error"] = "사용자에 의해 중단되었습니다."
        except Exception as e:
            import traceback as _tb
            print(f"[StepPipeline {self.task_id}] run_tts 오류: {e}\n{_tb.format_exc()}")
            self._fail(f"TTS 합성 오류: {str(e)}")

    def start_tts(self, scenes: list):
        thread = threading.Thread(target=self.run_tts, args=(scenes,))
        thread.start()

    # ── 단계 6: 이미지 생성 (Stage 3) ────────────────────────────────────
    def run_images(self, scenes: list):
        """Stage 3: 이미지 생성 → progress.json 저장"""
        try:
            settings = self.params.copy()
            ratio = settings.get('ratio', '9:16')
            image_provider = settings.get('image_provider', 'gemini')
            task_dir = os.path.join(_APP_BASE_DIR, "static", "outputs", self.task_id)
            os.makedirs(task_dir, exist_ok=True)

            self._update_status(10, f"이미지 생성 중 ({image_provider})...")
            self._check_abort()

            # scenes 재구성 (audio_duration 포함)
            scene_objs = []
            for sc in scenes:
                audio_path_abs = ''
                audio_url = sc.get('audio_url', '')
                if audio_url:
                    fname = os.path.basename(audio_url)
                    audio_path_abs = os.path.join(task_dir, fname)
                scene_objs.append({
                    'scene_number': sc.get('scene_number', 0),
                    'narration': sc.get('narration', ''),
                    'image_prompt': sc.get('image_prompt', ''),
                    'visual_direction': sc.get('visual_direction', ''),
                    'audio_path': audio_path_abs if os.path.exists(audio_path_abs) else '',
                    'audio_duration': sc.get('audio_duration', 3.0),
                    # [v7.4.4] 사용자가 4단계에서 토글한 character_on 을 파이프라인 전체에 보존.
                    # Why: 누락 시 6단계(스토리보드) 진입에서 캐릭터 토글 OFF 로 표시되는 회귀.
                    'character_on': sc.get('character_on'),
                })
            # [v7.4.4 진단] run_images 진입 시 character_on 분포 로그
            try:
                _co_in = [{'sn': s.get('scene_number', 0), 'on': s.get('character_on')} for s in scenes]
                _vm_log(f'[StepPipeline {self.task_id}] [char_on진단] run_images 입력 character_on: {_co_in}', 'INFO')
            except Exception:
                pass

            if image_provider == 'whisk':
                self._update_status(15, "이미지 생성 중 (Whisk / Imagen 3)...")
                result_scenes = self._generate_images_whisk(scene_objs, ratio, task_dir)
            else:
                self._update_status(15, "이미지 생성 중 (Gemini Flash Image)...")
                result_scenes = self._generate_images_gemini_flash(scene_objs, ratio, task_dir)

            # 모션 효과 할당 (VideoMaker._run_pipeline 과 동일)
            _MOTIONS = ['zoom_in', 'zoom_out', 'pan_right', 'pan_left', 'pan_up', 'pan_down', 'ken_burns']
            import random as _rnd
            for sc in result_scenes:
                if not sc.get('image_motion'):
                    sc['image_motion'] = _rnd.choice(_MOTIONS)

            # 결과 직렬화
            # scenes 입력에서 full_audio_start/end_sec 보존용 맵 (scene_number 기준)
            _abs_map = {sc.get('scene_number', i+1): sc for i, sc in enumerate(scenes)}

            scene_list = []
            for sc in result_scenes:
                image_path = sc.get('image_path', '')
                image_url = ''
                if image_path and os.path.exists(image_path):
                    image_url = f"/static/outputs/{self.task_id}/{os.path.basename(image_path)}"
                audio_url = sc.get('audio_url', '')
                if not audio_url:
                    audio_p = sc.get('audio_path', '')
                    if audio_p and os.path.exists(audio_p):
                        audio_url = f"/static/outputs/{self.task_id}/{os.path.basename(audio_p)}"
                _orig = _abs_map.get(sc.get('scene_number', 0), {})
                scene_list.append({
                    'scene_number': sc.get('scene_number', 0),
                    'narration': sc.get('narration', ''),
                    'tts_narration': _orig.get('tts_narration', sc.get('tts_narration', '')),
                    'image_prompt': sc.get('image_prompt', ''),
                    'visual_direction': sc.get('visual_direction', ''),
                    'audio_url': audio_url,
                    'audio_duration': round(float(sc.get('audio_duration', 3.0)), 2),
                    'image_url': image_url,
                    'image_motion': sc.get('image_motion', 'zoom_in'),
                    'full_audio_start_sec': _orig.get('full_audio_start_sec'),
                    'full_audio_end_sec':   _orig.get('full_audio_end_sec'),
                    'subtitle_phrases': _orig.get('subtitle_phrases', sc.get('subtitle_phrases', [])),
                    # [v7.4.4] 캐릭터 토글 상태 응답에 포함 — 프론트가 6단계에서 동일 상태 유지하도록.
                    'character_on': _orig.get('character_on', sc.get('character_on')),
                })
            # [v7.4.4 진단] 응답 scene_list 의 character_on 분포 로그
            try:
                _co_out = [{'sn': s.get('scene_number', 0), 'on': s.get('character_on')} for s in scene_list]
                _vm_log(f'[StepPipeline {self.task_id}] [char_on진단] scene_list 응답 character_on: {_co_out}', 'INFO')
            except Exception:
                pass

            self._save_progress(current_step=6, scenes=scene_list, settings=settings)

            # metadata.json 도 저장 (편집기 호환)
            try:
                import json as _json
                meta = {
                    "scenes": [
                        {
                            "index": i,
                            "narration": sc['narration'],
                            "tts_narration": sc.get('tts_narration', ''),
                            "image_prompt": sc['image_prompt'],
                            "image_url": sc['image_url'],
                            "audio_url": sc['audio_url'],
                            "duration": sc['audio_duration'],
                            "image_motion": sc['image_motion'],
                            "tts_provider": settings.get('tts_provider', 'aws'),
                            "voice": settings.get('voice', 'nova'),
                            "full_audio_start_sec": sc.get('full_audio_start_sec'),
                            "full_audio_end_sec":   sc.get('full_audio_end_sec'),
                            "subtitle_phrases": sc.get('subtitle_phrases', []),
                        }
                        for i, sc in enumerate(scene_list)
                    ],
                    "ratio": ratio,
                    "style": settings.get('style', ''),
                    "tts_provider": settings.get('tts_provider', 'aws'),
                    "voice": settings.get('voice', 'nova'),
                    "image_provider": image_provider,
                    "script_text": settings.get('script', ''),
                    "style_keywords": settings.get('style_keywords', ''),
                    "character_keywords": settings.get('character_keywords', ''),
                    "style_mode": settings.get('style_mode', 'preset'),
                    "char_style_keywords": settings.get('char_style_keywords', ''),
                    "additional_prompt": settings.get('additional_prompt', ''),
                }
                meta_path = os.path.join(task_dir, "metadata.json")
                with open(meta_path, 'w', encoding='utf-8') as mf:
                    _json.dump(meta, mf, ensure_ascii=False, indent=2)
            except Exception as me:
                print(f"[StepPipeline {self.task_id}] metadata.json 저장 실패: {me}")

            self.status["status"] = "completed"
            self.status["completed"] = True
            self.status["scenes"] = scene_list
            self.status["progress"] = 100
            self.status["message"] = f"이미지 생성 완료 ({len(scene_list)}개 씬)"
            print(f"[StepPipeline {self.task_id}] run_images 완료: {len(scene_list)}씬")

        except AbortedError:
            self.status["status"] = "cancelled"
            self.status["completed"] = True
            self.status["error"] = "사용자에 의해 중단되었습니다."
        except Exception as e:
            import traceback as _tb
            print(f"[StepPipeline {self.task_id}] run_images 오류: {e}\n{_tb.format_exc()}")
            self._fail(f"이미지 생성 오류: {str(e)}")

    def start_images(self, scenes: list):
        thread = threading.Thread(target=self.run_images, args=(scenes,))
        thread.start()


def find_latest_step_progress(app_dir: str) -> dict:
    """전역 헬퍼: 미완료 step pipeline 작업 탐색."""
    return StepByStepPipeline.find_latest_in_progress(app_dir)


def load_step_progress(task_id: str, app_dir: str) -> dict:
    """전역 헬퍼: 특정 task 의 progress.json 로드."""
    return StepByStepPipeline.load_progress(task_id, app_dir)

