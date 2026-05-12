import json, os, random, re, shutil, sys, shutil as _shutil, time, uuid
from pathlib import Path


# ── CapCut 설치 버전 자동 감지 ──────────────────────────────────────────────
_CAPCUT_VERSION_MODERN = 360000      # CapCut 8.x+ (common_keyframes 지원)
_CAPCUT_VERSION_LEGACY = 130000      # CapCut 구버전 (키프레임 미지원)
_CAPCUT_MIN_APP_VERSION = (8, 0, 0)  # 이 버전 이상이면 360000 사용


# [mac] CapCut 사용자 데이터 루트 경로 헬퍼 (cross-platform)
#   Windows: %LOCALAPPDATA%/CapCut/User Data/
#   macOS:   ~/Movies/CapCut/User Data/   (CapCut 8.x for Mac)
def _get_capcut_user_data_dir() -> str:
    """CapCut 의 'User Data' 디렉토리 경로 반환. 환경변수가 없거나 폴더가 없어도 경로는 반환."""
    if sys.platform == 'darwin':
        return os.path.expanduser('~/Movies/CapCut/User Data')
    appdata = os.environ.get('LOCALAPPDATA', '')
    return os.path.join(appdata, 'CapCut', 'User Data') if appdata else ''


def _detect_capcut_version():
    """설치된 CapCut 앱 버전을 감지하여 (draft_version, new_version, app_version_str, is_legacy) 반환.

    Returns:
        tuple: (draft_version_int, new_version_str, app_version_str, is_legacy_bool)
    """
    best_version = (0, 0, 0)

    if sys.platform == 'darwin':
        # [mac] /Applications/CapCut.app/Contents/Info.plist 의 CFBundleShortVersionString 읽기
        plist = '/Applications/CapCut.app/Contents/Info.plist'
        if os.path.exists(plist):
            try:
                import subprocess as _sp_v
                out = _sp_v.run(
                    ['defaults', 'read', plist.removesuffix('.plist'), 'CFBundleShortVersionString'],
                    capture_output=True, text=True, timeout=5,
                )
                ver_str = (out.stdout or '').strip()
                parts = ver_str.split('.')
                if len(parts) >= 1 and parts[0].isdigit():
                    best_version = tuple(int(p) for p in (parts + ['0', '0', '0'])[:3])
            except Exception:
                pass
    else:
        # Windows: %LOCALAPPDATA%/CapCut/Apps/X.Y.Z/ 폴더명에서 버전 추출
        appdata = os.environ.get('LOCALAPPDATA', '')
        apps_dir = os.path.join(appdata, 'CapCut', 'Apps')

        if os.path.isdir(apps_dir):
            for name in os.listdir(apps_dir):
                parts = name.split('.')
                try:
                    ver = tuple(int(p) for p in parts[:3])
                    if ver > best_version:
                        best_version = ver
                except (ValueError, IndexError):
                    continue

    if best_version >= _CAPCUT_MIN_APP_VERSION:
        app_ver_str = '.'.join(str(v) for v in best_version)
        return (_CAPCUT_VERSION_MODERN, '161.0.0', app_ver_str, False)
    else:
        return (_CAPCUT_VERSION_LEGACY, '63.0.0', '5.0.0', True)


def _get_capcut_draft_root():
    """CapCut draft 폴더 경로 반환 (사용자 설정 경로 우선 탐색)"""
    # [mac] 플랫폼별 후보 경로 분리
    if sys.platform == 'darwin':
        # macOS: ~/Movies/CapCut/User Data/Projects/com.lveditor.draft 가 표준
        candidates = [
            os.path.expanduser('~/Movies/CapCut/User Data/Projects/com.lveditor.draft'),
            os.path.expanduser('~/Documents/CapCut Drafts'),
            os.path.expanduser('~/Desktop/CapCut Drafts'),
        ]
    else:
        appdata = os.environ.get('LOCALAPPDATA', '')
        userprofile = os.environ.get('USERPROFILE', '')

        # 탐색 후보 경로 (우선순위 순)
        candidates = [
            os.path.join(userprofile, 'Desktop', 'CapCut Drafts'),
            os.path.join(userprofile, 'Documents', 'CapCut Drafts'),
            os.path.join(userprofile, 'Documents', 'CapCut', 'User Data', 'Projects', 'com.lveditor.draft'),
            os.path.join(appdata, 'CapCut', 'User Data', 'Projects', 'com.lveditor.draft'),
        ]

    def _is_capcut_root(path):
        """해당 폴더가 CapCut draft root인지 판별"""
        if not os.path.isdir(path):
            return False
        try:
            entries = os.listdir(path)
            # .cloud_cache 파일 이거나 root_meta_info.json이 있으면 CapCut root
            for e in entries:
                if e.startswith('.cloud_cache') or e == 'root_meta_info.json':
                    return True
        except Exception:
            pass
        return False

    # 1) root_meta_info.json의 root_path 필드 먼저 확인
    # [mac] 기본 default 경로는 후보 첫 번째로 잡음
    default_meta = os.path.join(candidates[-1] if candidates else '', 'root_meta_info.json')
    # Windows 는 appdata 기반 경로가 마지막 후보 → 그게 표준 default
    # macOS 는 ~/Movies/CapCut/... 가 첫 번째 후보 → 그게 표준 default
    if sys.platform == 'darwin' and candidates:
        default_meta = os.path.join(candidates[0], 'root_meta_info.json')
    if os.path.exists(default_meta):
        try:
            with open(default_meta, 'r', encoding='utf-8') as f:
                root_meta = json.load(f)
            rp = root_meta.get('root_path', '').replace('/', os.sep)
            if rp and os.path.isdir(rp) and rp != os.path.dirname(default_meta):
                return rp  # 사용자가 바꾼 경로가 있으면 그걸 씀
        except Exception:
            pass

    # 2) 후보 중 .cloud_cache 또는 root_meta_info.json이 있는 곳 선택
    for path in candidates:
        if _is_capcut_root(path):
            return path

    # 3) 폴더가 존재하는 첫 번째 후보
    for path in candidates:
        if os.path.isdir(path):
            return path

    return None



def _us(seconds):
    """초 → 마이크로초 변환 (CapCut 내부 단위)"""
    return int(seconds * 1_000_000)


def _new_id():
    """UUID 스타일 ID 생성 (CapCut 형식)"""
    return str(uuid.uuid4()).upper()


def _get_media_duration_seconds(filepath):
    """ffmpeg로 미디어 길이(초) 가져오기 (ffprobe가 환경변수에 없는 경우 대비)"""
    import subprocess, re, os
    try:
        import imageio_ffmpeg
        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()

        cflags = 0
        if os.name == 'nt':
            cflags = subprocess.CREATE_NO_WINDOW

        result = subprocess.run(
            [ffmpeg_exe, '-i', filepath],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=10, creationflags=cflags
        )
        # text=True 대신 bytes로 받아서 utf-8(errors=replace)로 디코딩
        # → 한글 경로가 있어도 cp949 UnicodeDecodeError 방지
        output = result.stderr.decode('utf-8', errors='replace')
        match = re.search(r"Duration:\s*(\d{2}):(\d{2}):(\d{2}\.\d+)", output)
        if match:
            h, m, s = match.groups()
            return int(h) * 3600 + int(m) * 60 + float(s)
    except Exception:
        pass
    return 0


def _get_video_dimensions(filepath):
    """ffmpeg로 영상 크기 가져오기"""
    import subprocess, re, os
    try:
        import imageio_ffmpeg
        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()

        cflags = 0
        if os.name == 'nt':
            cflags = subprocess.CREATE_NO_WINDOW

        result = subprocess.run(
            [ffmpeg_exe, '-i', filepath],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=10, creationflags=cflags
        )
        output = result.stderr.decode('utf-8', errors='replace')
        match = re.search(r"Video:.*?,\s*(\d+)x(\d+)", output)
        if match:
            return int(match.group(1)), int(match.group(2))
    except Exception:
        pass
    return 1080, 1920


def _merge_audio_files(audio_files, output_dir):
    """여러 MP3 파일을 ffmpeg concat으로 하나로 합치기"""
    import subprocess, os, tempfile
    if not audio_files:
        return None
    if len(audio_files) == 1:
        dest = os.path.join(output_dir, 'merged_tts.mp3')
        shutil.copy2(audio_files[0], dest)
        return dest

    try:
        import imageio_ffmpeg
        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()

        # concat 파일 목록 생성 (임시 파일)
        list_path = os.path.join(output_dir, '_concat_list.txt')
        with open(list_path, 'w', encoding='utf-8') as f:
            for ap in audio_files:
                # 경로의 따옴표/역슬래시 이스케이프
                escaped = ap.replace('\\', '/').replace("'", "\\'")
                f.write(f"file '{escaped}'\n")

        merged_path = os.path.join(output_dir, 'merged_tts.mp3')
        cflags = 0
        if os.name == 'nt':
            cflags = subprocess.CREATE_NO_WINDOW

        result = subprocess.run(
            [ffmpeg_exe, '-y', '-f', 'concat', '-safe', '0',
             '-i', list_path, '-c', 'copy', merged_path],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=60, creationflags=cflags
        )
        # 임시 파일 삭제
        try:
            os.remove(list_path)
        except Exception:
            pass

        if result.returncode == 0 and os.path.exists(merged_path):
            return merged_path
    except Exception:
        pass

    # fallback: 바이트 그냥 이어붙이기 (mp3 스펙 상 허용되지만 품질 손실 없음)
    try:
        merged_path = os.path.join(output_dir, 'merged_tts.mp3')
        with open(merged_path, 'wb') as out_f:
            for ap in audio_files:
                with open(ap, 'rb') as in_f:
                    out_f.write(in_f.read())
        return merged_path
    except Exception:
        return None



def _capcut_log(msg):
    """[v7.3.6] 캡컷 내보내기 로그를 logs/capcut_export.log 에 기록.
    EXE 모드에서 콘솔 창이 없어도 파일로 남도록. print 와 파일 기록 둘 다 수행.
    """
    import os, sys, datetime
    try:
        if getattr(sys, 'frozen', False):
            _base = os.path.dirname(sys.executable)
        else:
            _base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        log_dir = os.path.join(_base, 'logs')
        os.makedirs(log_dir, exist_ok=True)
        log_path = os.path.join(log_dir, 'capcut_export.log')
        with open(log_path, 'a', encoding='utf-8') as _f:
            _f.write(f"[{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception:
        pass
    try:
        print(msg)
    except Exception:
        pass


def _strip_metadata_inplace(filepath):
    """[v7.3.6] 미디어 파일의 메타데이터 태그만 제거 (픽셀·오디오 데이터는 무손실 유지).
    캡컷 내보내기 시 씬별 소스 파일들(video/audio/image)에 일괄 적용하여
    encoder·creation_time·handler_name 등 AI 자동 생성 단서가 남지 않도록 함.

    처리 방식:
        - mp4/webm/mov/mp3/wav/m4a/aac: ffmpeg -c copy (비트 복사, 100% 무손실)
        - png: PIL 재저장 (PNG는 무손실 압축이라 픽셀 동일, iTXt/tEXt 청크만 제거)
        - jpg/webp: 스킵 (재인코딩하면 픽셀이 바뀌어 '영상 결과물 불변' 원칙 위배)

    실패해도 export 흐름은 끊지 않음 (원본 유지).
    """
    import subprocess, os
    if not filepath or not os.path.exists(filepath):
        return False

    ext = os.path.splitext(filepath)[1].lower()

    # 영상/오디오: ffmpeg -c copy 로 컨테이너 메타만 제거
    if ext in ('.mp4', '.webm', '.mov', '.mp3', '.wav', '.m4a', '.aac', '.ogg'):
        try:
            import imageio_ffmpeg
            ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
            cflags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0

            tmp_out = filepath + '.nometa.tmp' + ext
            cmd = [ffmpeg_exe, '-y', '-i', filepath,
                   '-map', '0', '-c', 'copy',
                   '-map_metadata', '-1',
                   '-map_chapters', '-1',
                   '-fflags', '+bitexact']
            if ext == '.mp4' or ext == '.mov':
                cmd += ['-movflags', '+faststart']
            cmd += [tmp_out]

            result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                    timeout=120, creationflags=cflags)
            if result.returncode == 0 and os.path.exists(tmp_out) and os.path.getsize(tmp_out) > 0:
                os.replace(tmp_out, filepath)
                return True
            if os.path.exists(tmp_out):
                try: os.remove(tmp_out)
                except Exception: pass
        except Exception:
            pass
        return False

    # PNG: PIL 로 재저장 (lossless, 픽셀 동일)
    if ext == '.png':
        try:
            from PIL import Image
            with Image.open(filepath) as im:
                # 원본 모드 유지하며 픽셀만 추출 (메타 청크는 자동 제외됨 — pnginfo 인자 미지정)
                data = list(im.getdata())
                mode = im.mode
                size = im.size
            new_im = Image.new(mode, size)
            new_im.putdata(data)
            tmp_out = filepath + '.nometa.tmp.png'
            new_im.save(tmp_out, format='PNG', optimize=False)
            if os.path.exists(tmp_out) and os.path.getsize(tmp_out) > 0:
                os.replace(tmp_out, filepath)
                return True
            if os.path.exists(tmp_out):
                try: os.remove(tmp_out)
                except Exception: pass
        except Exception:
            pass
        return False

    # JPG/WebP 등 손실 포맷: 재인코딩 시 픽셀이 달라지므로 스킵
    return False


def _strip_metadata_from_scenes(scenes, task_dir):
    """[v7.3.6] _collect_scenes 결과 + task_dir 보조 파일들에 메타 스트립 일괄 적용.
    이미 스트립된 파일을 재처리해도 문제없음 (ffmpeg -c copy 는 멱등).
    """
    import os
    processed = 0
    skipped = 0
    for s in scenes:
        for key in ('video', 'image', 'audio'):
            p = s.get(key)
            if p and os.path.exists(p):
                if _strip_metadata_inplace(p):
                    processed += 1
                else:
                    skipped += 1

    # 공유 나레이션 파일도 함께 처리
    full_narr = os.path.join(task_dir, '_full_narration.mp3')
    if os.path.exists(full_narr):
        if _strip_metadata_inplace(full_narr):
            processed += 1
        else:
            skipped += 1

    _capcut_log(f"[CapCut] 메타데이터 스트립: 처리 {processed}, 스킵 {skipped}")


def _strip_audio_from_video(src, dst):
    """-an -c:v copy 명령으로 그록 동영상의 오디오 트랙을 제거하여 dst에 복사.
    재인코딩 없이 막스 오마엯이라 거의 즈시 완료.
    ffmpeg 실행 실패 시 shutil.copy2로 fallback.
    """
    import subprocess, os
    try:
        import imageio_ffmpeg
        ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
        cflags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
        result = subprocess.run(
            [ffmpeg_exe, '-y', '-i', src, '-an', '-c:v', 'copy', dst],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=60, creationflags=cflags
        )
        if result.returncode == 0 and os.path.exists(dst) and os.path.getsize(dst) > 0:
            return True
    except Exception:
        pass
    # fallback: 오디오가 있는 원사본 그대로 복사
    shutil.copy2(src, dst)
    return False


def _build_subtitles_from_timing(timing_path, max_chars=18, max_duration_us=4_500_000):
    """
    _full_narration_timing.json (단어별 offset/duration/text 목록)을 읽어
    자막용 (text, start_us, end_us) 튜플 목록으로 반환.
    문장 부호(. ! ? 등) 또는 max_chars 초과 시 자막 줄 분할.
    한국어 기준: 단어 사이 공백 없이 글자 수 기준 분할.
    """
    try:
        with open(timing_path, encoding='utf-8') as f:
            timing = json.load(f)
    except Exception:
        return []

    if not timing:
        return []

    # 한국어/영어 문장 종결 부호
    ENDINGS = {'.', '!', '?', '。', '！', '？', '…', ','}
    # 쉼표 뒤에도 분할하되 분할 우선순위는 낮게 처리 (over_chars 함께 충족시만)
    COMMA_CHARS = {','}

    subtitles = []
    cur_text = ''
    cur_start = None
    cur_end = None

    def _flush():
        nonlocal cur_text, cur_start, cur_end
        t = cur_text.strip()
        if t and cur_start is not None:
            subtitles.append((t, cur_start, cur_end))
        cur_text = ''
        cur_start = None
        cur_end = None

    for idx, item in enumerate(timing):
        offset = item.get('offset', 0)
        dur    = item.get('duration', 0)
        text   = item.get('text', '')
        end    = offset + dur

        if cur_start is None:
            cur_start = offset

        # 단어 이어붙이기: text 앞에 공백이 있으면 그대로, 없으면 적절히 처리
        if not cur_text:
            cur_text = text
        else:
            # faster-whisper 토큰이 이미 앞에 공백을 포함하는 경우가 있음 (" 안녕" 형태)
            # text가 공백으로 시작하면 그냥 붙이기, 아니면 공백 추가 (영어) 또는 그냥 붙이기 (한국어 등)
            if text.startswith(' '):
                cur_text += text
            else:
                # 직전 문자가 공백이면 그냥 붙이기
                if cur_text.endswith(' '):
                    cur_text += text
                else:
                    # 공백 필요 여부: 영문/숫자면 공백 추가, 한글이면 공백 없이 붙이기
                    prev_is_cjk = cur_text and '\uAC00' <= cur_text[-1] <= '\uD7A3'
                    next_is_cjk = text and '\uAC00' <= text[0] <= '\uD7A3'
                    if prev_is_cjk and next_is_cjk:
                        cur_text += text  # 한글+한글: 공백 없이
                    else:
                        cur_text += ' ' + text  # 영문 or 혼합: 공백 추가
        cur_end   = end

        # 공백 제외 글자 수 계산
        char_count = len(cur_text.replace(' ', ''))

        # 분할 조건
        ends_hard   = any(c in (ENDINGS - COMMA_CHARS) for c in text)  # .!?등 강종결
        ends_comma  = any(c in COMMA_CHARS for c in text)               # 쉼표 (약종결)
        over_chars  = char_count >= max_chars
        over_time   = (cur_end - cur_start) >= max_duration_us
        is_last     = (idx == len(timing) - 1)

        # 강종결 or (쉼표 + 글자수 충족) or 시간/글자 강제 분할
        if ends_hard or (ends_comma and over_chars) or over_chars or over_time or is_last:
            _flush()

    _flush()  # 남은 것 마무리
    return subtitles


def export_to_capcut(task_dir, project_name="TubeUp Export",
                     scene_subtitle_phrases=None, global_subtitle_phrases=None):
    """
    task_dir 안의 영상/오디오 에셋을 CapCut draft로 변환.

    Args:
        task_dir: static/outputs/{task_id} 절대 경로
        project_name: CapCut에 표시될 프로젝트 이름
        scene_subtitle_phrases: 씬 상대시간 자막 (레거시, 하위호환용)
        global_subtitle_phrases: 편집기 절대시간 자막 [{text, start, end}]
            ← 이게 있으면 pre_scene_durs/t_acc_audio 계산을 완전히 우회
            (편집기 타임라인 타임스탬프 그대로 CapCut에 배치)

    Returns:
        dict: {"success": bool, "draft_path": str, "message": str}
    """
    capcut_root = _get_capcut_draft_root()
    if not capcut_root:
        return {"success": False, "message": "CapCut이 설치되어 있지 않습니다."}

    if not os.path.isdir(task_dir):
        return {"success": False, "message": f"작업 폴더가 존재하지 않습니다: {task_dir}"}

    # ─── 1) 씬 파일 수집 ───
    scenes = _collect_scenes(task_dir)
    if not scenes:
        return {"success": False, "message": "내보낼 영상/오디오 파일이 없습니다."}

    # [v7.3.6] 씬별 미디어 파일 메타데이터 일괄 스트립
    # 캡컷은 원본 경로를 참조하므로 여기서 in-place 스트립하면 타임라인·픽셀·오디오 불변
    try:
        _strip_metadata_from_scenes(scenes, task_dir)
    except Exception as _e_strip_all:
        _capcut_log(f"[CapCut] ⚠️ 메타 스트립 예외 (export는 계속 진행): {_e_strip_all}")

    # ─── 2) Draft 폴더 생성 ───
    # 프로젝트 이름을 폴더명으로 사용하되, 파일 시스템 금지문자 제거
    safe_project_name = re.sub(r'[\\/*?:"<>|]', "", project_name).strip()
    if not safe_project_name:
        safe_project_name = str(int(time.time() * 1000))

    # draft_id는 캡컷 규격에 맞는 UUID 대문자 문자열이어야 합니다 ("비정상적인 경로" 에러의 원인)
    draft_id = str(uuid.uuid4()).upper()
    draft_dir = os.path.join(capcut_root, safe_project_name)
    
    # 만약 동일한 이름의 폴더가 이미 있다면 (충돌 방지) _숫자 붙이기
    counter = 1
    original_draft_dir = draft_dir
    while os.path.exists(draft_dir):
        draft_dir = f"{original_draft_dir} ({counter})"
        counter += 1

    resources_dir = os.path.join(draft_dir, 'Resources')
    os.makedirs(resources_dir, exist_ok=True)

    # 필수 빈 폴더들
    for subdir in ['adjust_mask', 'common_attachment', 'matting', 'qr_upload', 'smart_crop', 'subdraft']:
        os.makedirs(os.path.join(draft_dir, subdir), exist_ok=True)

    # [mac] CapCut 샌드박스 권한 우회: 원본 자산이 사용자 홈 디렉토리(특히 .gemini 같은
    #       숨김 폴더)에 있으면 CapCut 이 "File not accessible" 로 거부함.
    #       해결: 모든 자산을 draft 폴더 안 Resources/ 로 복사하고 path 도 그쪽으로 갱신.
    #       (Windows 는 sandbox 가 없어 원본 경로 그대로 사용 — 기존 동작 유지)
    def _copy_to_resources_if_mac(src_path: str) -> str:
        if sys.platform != 'darwin':
            return src_path  # Windows: 원본 경로 그대로
        if not src_path or not os.path.isfile(src_path):
            return src_path
        # 이미 resources_dir 내부면 스킵
        try:
            if os.path.commonpath([os.path.abspath(src_path), os.path.abspath(resources_dir)]) == os.path.abspath(resources_dir):
                return src_path
        except (ValueError, OSError):
            pass
        # 동일 파일명 충돌 방지: 동일 basename 이 이미 다른 src 에서 복사된 경우 prefix 추가
        base = os.path.basename(src_path)
        dest = os.path.join(resources_dir, base)
        if os.path.exists(dest):
            try:
                if os.path.getsize(dest) == os.path.getsize(src_path):
                    return dest  # 이미 동일 크기로 복사됨
            except OSError:
                pass
            # 충돌 → 짧은 hash prefix
            import hashlib as _hl_cap
            _h = _hl_cap.md5(src_path.encode('utf-8')).hexdigest()[:6]
            dest = os.path.join(resources_dir, f'{_h}_{base}')
        try:
            shutil.copy2(src_path, dest)
        except Exception:
            return src_path  # 실패 시 원본 사용 (이후 CapCut Link media 다이얼로그)
        return dest

    # ─── 3) 에셋 복사 + materials/tracks 생성 ───
    video_materials = []
    audio_materials = []
    video_segments = []
    audio_segments = []
    canvas_materials = []
    speed_materials = []
    animation_materials = []
    text_materials = []   # 자막 material
    text_segments = []    # 자막 segment

    current_time = 0  # 마이크로초 단위 누적 시간
    audio_files_in_order = []  # 씬 순서대로 오디오 파일 수집 (나중에 합치기 위해)

    # metadata.json에서 나레이션 + subtitle_phrases 읽기
    narrations = []       # 씬별 나레이션 텍스트
    scene_sub_phrases = []  # 씬별 subtitle_phrases [{text, start, end}] (Gemini+Whisper 분할)
    meta_path = os.path.join(task_dir, 'metadata.json')
    if os.path.exists(meta_path):
        try:
            with open(meta_path, 'r', encoding='utf-8') as _mf:
                _meta = json.load(_mf)
            for _s in _meta.get('scenes', []):
                narrations.append(_s.get('narration', '').strip())
                # subtitle_phrases: [{text, start, end, effect}] 또는 [str] 두 가지 형식이 올 수 있음
                sp = _s.get('subtitle_phrases', None)
                scene_sub_phrases.append(sp)
        except Exception:
            narrations = []
            scene_sub_phrases = []

    # ★ 프론트엔드에서 전달된 AI 자막분할 결과가 있으면 완전 우선 사용
    # (메모리의 최신 AI 분할 결과 > disk의 metadata.json 구형 데이터)
    if scene_subtitle_phrases and isinstance(scene_subtitle_phrases, list):
        frontend_phrases_map = {item['index']: item['subtitle_phrases']
                                for item in scene_subtitle_phrases
                                if isinstance(item, dict) and 'index' in item}
        # scene_sub_phrases 전체를 프론트 데이터로 대체 (metadata 구형 데이터 무시)
        # (metadata에 구형 subtitle_phrases가 있어도 AI 분할 결과가 최신이므로 덮어씌움)
        max_idx = max(frontend_phrases_map.keys(), default=-1)
        needed = max(len(scenes), max_idx + 1)
        # 먼저 전부 None으로 초기화 → metadata.json 구형 데이터가 섞이지 않도록
        scene_sub_phrases = [None] * needed
        # narrations는 유지 (씬별 fallback 자막에 필요)
        for idx, phrases in frontend_phrases_map.items():
            if 0 <= idx < needed and phrases:
                scene_sub_phrases[idx] = phrases
        print(f"[CapCut] 프론트 AI 분할 적용: {len(frontend_phrases_map)}개 씬, has_start={any(isinstance(v,list) and v and 'start' in v[0] for v in frontend_phrases_map.values() if isinstance(v,list) and v and isinstance(v[0],dict))}")

    # ── 오디오 길이 pre-scan: metadata.json duration 필드 우선, fallback으로 파일 스캔 ──
    # ★ 중요: audio_url이 _full_narration.mp3(전체 파일)를 가리키면 43초가 모든 씬에 적용됨 →
    #          metadata.json의 duration 필드(씬별 실제 TTS 길이)를 사용해야 정확함
    full_narr_path = os.path.join(task_dir, '_full_narration.mp3')
    full_narr_dur = _get_media_duration_seconds(full_narr_path) if os.path.exists(full_narr_path) else 0.0

    # metadata.json에서 씬별 duration 직접 읽기 (audio 파일 길이보다 정확)
    # [bugfix] 키 이름 불일치: 스토리보드-only export 핸들러는 'scene_index' 로 저장하는데
    #         이 코드는 'index' 만 읽어서 meta_scene_durs 가 항상 비어 있었음
    #         → "글자수 기반(auto) 모드"로 export 했는데도 모든 씬이 5초 폴백되는 증상.
    #         scene_index / index / 0-based enumerate 순서 모두 수용. duration 도 두 키 수용.
    meta_scene_durs = {}  # {scene_index(0-based): duration_sec}
    if os.path.exists(meta_path):
        try:
            with open(meta_path, 'r', encoding='utf-8') as _md:
                _mdata = json.load(_md)
            for _i, _ms in enumerate(_mdata.get('scenes', [])):
                _raw_idx = _ms.get('scene_index', _ms.get('index', _i))
                try:
                    _midx = int(_raw_idx)
                except (ValueError, TypeError):
                    _midx = _i
                _mdur = float(_ms.get('duration') or _ms.get('duration_sec') or 0)
                if _midx >= 0 and _mdur > 0:
                    meta_scene_durs[_midx] = _mdur
        except Exception:
            pass

    pre_scene_durs = []  # 씬별 원본 길이 (초)
    for i, scene in enumerate(scenes):
        # 1순위: metadata.json duration (씬별 실제 TTS 길이, _full_narration.mp3 혼동 없음)
        if i in meta_scene_durs:
            pre_scene_durs.append(meta_scene_durs[i])
            continue
        # 2순위: 개별 scene_N.mp3 파일 (공유 파일 제외)
        af = scene.get('audio')
        full_narr_basename = os.path.basename(full_narr_path) if full_narr_path else ''
        if af and os.path.exists(af) and os.path.basename(af) != full_narr_basename:
            d = _get_media_duration_seconds(af)
            if d > 0:
                pre_scene_durs.append(d)
                continue
        # 3순위: 비디오/이미지 (이미지는 0 → 5초 fallback)
        vf = scene.get('video') or scene.get('image')
        if vf and os.path.exists(vf):
            d = _get_media_duration_seconds(vf)
            pre_scene_durs.append(d if d > 0 else 5.0)
        else:
            pre_scene_durs.append(5.0)

    pre_total = sum(pre_scene_durs)
    # full_narration이 있고 합계가 다르면 비례 스케일 적용
    time_scale = (full_narr_dur / pre_total) if (full_narr_dur > 0 and pre_total > 0 and abs(full_narr_dur - pre_total) > 0.5) else 1.0
    print(f"[CapCut] pre_scene_durs={[round(d,2) for d in pre_scene_durs]}, time_scale={time_scale:.4f}")

    # 이미지 애니메이션(랜덤 zoom/pan 켄번즈) 스킵 여부 — 씬 루프 전에 한 번만 판정.
    # [v7.3.9] 기존: 1:1 + 템플릿 적용된 경우만 스킵
    # [mac/v7.4.x] 변경: 1:1 비율이면 무조건 스킵 (사용자 요청)
    #   - 9:16, 16:9 는 기존대로 켄번즈 적용
    #   - 1:1 정사각형은 가장자리 잘림이 두드러져 애니메이션이 부자연스러움
    _is_tpl_mode_early = False
    try:
        if os.path.exists(meta_path):
            with open(meta_path, encoding='utf-8') as _mfe:
                _m_early = json.load(_mfe)
            _is_tpl_mode_early = (_m_early.get('ratio') == '1:1')
    except Exception:
        _is_tpl_mode_early = False
    print(f"[CapCut] _is_tpl_mode_early={_is_tpl_mode_early} (1:1 → 이미지 애니메이션 스킵)")

    for i, scene in enumerate(scenes):
        video_file = scene.get('video') or scene.get('image')
        audio_file = scene.get('audio')
        is_image   = not bool(scene.get('video')) and bool(scene.get('image'))  # 이미지인지 비디오인지 판별

        if not video_file:
            continue

        # [mac] 자산을 Resources/ 로 복사 → CapCut 샌드박스 권한 회피
        video_file = _copy_to_resources_if_mac(video_file)
        if audio_file:
            audio_file = _copy_to_resources_if_mac(audio_file)

        # ── Grok 영상 오디오 제거: 그록 동영상에 내장된 음성을 제거하여 TTS와 겹치지 않도록 ──
        if not is_image and '_grok' in os.path.basename(video_file).lower():
            stripped_name = os.path.basename(video_file).replace('.mp4', '_noaudio.mp4')
            stripped_path = os.path.join(resources_dir, stripped_name)
            ok = _strip_audio_from_video(video_file, stripped_path)
            if ok:
                print(f"[CapCut] Scene {i+1}: Grok 영상 오디오 제거 완료 → {stripped_name}")
                video_file = stripped_path
            else:
                print(f"[CapCut] Scene {i+1}: Grok 영상 오디오 제거 실패 (원본 사용)")


        # duration: 사전 계산값 × time_scale (full_narration 비례 보정)
        duration_sec = pre_scene_durs[i] * time_scale
        if duration_sec <= 0:
            duration_sec = 5.0

        duration_us = _us(duration_sec)
        width, height = _get_video_dimensions(video_file)

        # ── Video material ──
        # [Flow v1.0 + image-extend] 이미지인 경우 material/source duration 을 매우 크게 설정 →
        # 캡컷 타임라인에서 사용자가 드래그로 자유롭게 이미지 길이 늘릴 수 있게 됨.
        # 이전: duration_us 그대로 박아서 "원본 3초" 처럼 인식 → 늘리려고 하면 한계 발생.
        # 현재: 이미지면 IMAGE_MATERIAL_DURATION_US (3시간) 으로 설정. 영상은 실제 길이 유지.
        IMAGE_MATERIAL_DURATION_US = 10_800_000_000  # 3시간 (μs) — 이미지 자유 확장 한계
        mat_duration_us = IMAGE_MATERIAL_DURATION_US if is_image else duration_us

        # [v7.6.1] 이미지는 type='photo', 영상은 type='video' 로 분기.
        # Why: CapCut 8.x (8.5.0 검증) 가 strict 해지면서 jpg 인데 type='video' 박힌 material 을
        #      디코더가 mp4 로 시도 → 실패 → 미리보기 빈 박스. 신버전 native 가 jpg 를 'photo' 로 박음.
        #      이전 [v7.x] 코멘트는 옛 CapCut 의 관대한 동작 기반 가정이었고, 8.x 에서 깨짐.
        # 검증: fecb1350 draft 의 type 만 video→photo 로 patch → CapCut 8.5.0 미리보기 정상 복구 확인.
        v_mat_id = _new_id()
        v_mat = _make_video_material(
            v_mat_id, video_file, mat_duration_us, width, height,
            type_val=("photo" if is_image else "video")
        )
        video_materials.append(v_mat)

        # ── Speed material (1x) ──
        speed_id = _new_id()
        speed_materials.append({
            "curve_speed": None,
            "id": speed_id,
            "mode": 0,
            "speed": 1.0,
            "type": "speed"
        })

        # ── Canvas material ──
        canvas_id = _new_id()
        canvas_materials.append({
            "album_image": "",
            "blur": 0.0,
            "color": "",
            "id": canvas_id,
            "image": "",
            "image_id": "",
            "image_name": "",
            "source_platform": 0,
            "team_id": "",
            "type": "canvas_color"
        })

        # ── 이미지인 경우 랜덤 애니메이션 키프레임 추가 ──
        # [v7.3.9] 1:1 템플릿 모드면 스킵 (_is_tpl_mode_early 는 루프 전 판정됨)
        anim_id = None
        if is_image and not _is_tpl_mode_early:
            anim_id = _new_id()
            anim_mat = _random_keyframe_animation(anim_id, duration_us)
            animation_materials.append(anim_mat)

        # ── Video segment ──
        extra = [speed_id, canvas_id]
        if anim_id:
            extra.append(anim_id)
        # [Flow v1.0 + image-extend] 이미지면 source_duration 도 크게 → 사용자 드래그로 자유 확장 가능.
        # target/render duration 은 실제 표시 시간 그대로 (초기 길이는 변하지 않음).
        seg_source_dur = mat_duration_us if is_image else duration_us
        v_seg = _make_segment(
            material_id=v_mat_id,
            target_start=current_time,
            duration=duration_us,
            source_duration=seg_source_dur,
            extra_refs=extra,
            render_index=0,
            is_image=is_image,
            keyframes=(_make_zoom_keyframes(duration_us) if is_image and not _is_tpl_mode_early else None)
        )
        # 그록 영상은 이미 ffmpeg로 오디오를 제거했으므로 JSON volume 설정 불필요
        video_segments.append(v_seg)

        current_time += duration_us

    # ── 자막 생성 우선순위 ──────────────────────────────────────────────────
    # 1순위: metadata.json의 subtitle_phrases (Gemini+Whisper 분할, 씬 상대 시간 초 단위)
    # 2순위: _full_narration_timing.json (word-level, 단위 자동 감지)
    # 3순위: 씬별 나레이션 텍스트 (전체 씬 길이로 1개 자막)
    timing_path = os.path.join(task_dir, '_full_narration_timing.json')

    # ── ratio 판별 (숏폼 9:16 vs 롱폼 16:9 vs 1:1 정사각형) ──
    # ★ 기본값은 '16:9' (롱폼). 명시적으로 '9:16'이어야만 숏폼 처리.
    # [v7.3.9] 1:1 정사각형 + 썰쇼츠 템플릿은 숏폼과 동일한 자막 규칙 + 템플릿 오버레이 추가
    _meta_obj = {}
    try:
        if os.path.exists(meta_path):
            with open(meta_path, encoding='utf-8') as _mfx:
                _meta_obj = json.load(_mfx)
    except Exception:
        _meta_obj = {}
    _ratio = _meta_obj.get('ratio', '16:9')
    _tpl_state = _meta_obj.get('template') or {}
    _tpl_id = _tpl_state.get('id') if isinstance(_tpl_state, dict) else None
    _is_shorts = (_ratio == '9:16' or _ratio == '1:1')  # 1:1도 숏폼 자막 규칙 사용
    _is_template_mode = (_ratio == '1:1' and bool(_tpl_id))
    print(f"[CapCut] ratio={_ratio!r}, is_shorts={_is_shorts}, template_mode={_is_template_mode} (id={_tpl_id})")

    # [v7.3.9] 템플릿 정의 로드 (static/templates.json) - video_maker 와 동일한 좌표계 사용
    _tpl_def = None
    if _is_template_mode:
        _here = os.path.dirname(os.path.abspath(__file__))
        _tpl_lib_candidates = [
            os.path.join(_here, '..', 'static', 'templates.json'),
            os.path.join(_here, 'static', 'templates.json'),
        ]
        for _p in _tpl_lib_candidates:
            _pn = os.path.normpath(_p)
            if os.path.isfile(_pn):
                try:
                    with open(_pn, encoding='utf-8') as _tf:
                        _lib = json.load(_tf)
                    for _t in (_lib.get('templates') or []):
                        if _t.get('id') == _tpl_id:
                            _tpl_def = _t
                            break
                    if _tpl_def:
                        break
                except Exception:
                    continue
        if not _tpl_def:
            print(f"[CapCut] ⚠️ 템플릿 '{_tpl_id}' 정의 미발견 — 템플릿 없이 export 진행")
            _is_template_mode = False

    # 템플릿 배경색으로 각 비디오 segment 의 canvas_color 를 채움 (1:1 영상 주변 영역)
    # [v7.3.9] 사용자가 배경색 피커로 지정한 canvas_bg_override 우선, 없으면 template def 기본값
    if _is_template_mode and _tpl_def:
        _override_bg = (_tpl_state.get('canvas_bg_override') or '').strip()
        _bg_src = _override_bg if _override_bg else (_tpl_def.get('canvas', {}).get('bg') or '#ffffff')
        _tpl_bg_hex = _bg_src.lstrip('#')
        if len(_tpl_bg_hex) != 6:
            _tpl_bg_hex = 'ffffff'
        # CapCut color format: "#rrggbbaa" (소문자 hex + alpha)
        _cc_color = f"#{_tpl_bg_hex.lower()}ff"
        for _cm in canvas_materials:
            _cm['color'] = _cc_color
            _cm['type'] = 'canvas_color'

    # 숏폼 자막 max_chars: video_maker.py _get_subtitle_filter_shorts와 동일 (8자, 한국어)
    SHORTS_MAX_CHARS = 8

    def _split_phrase_for_shorts(text, max_chars=SHORTS_MAX_CHARS):
        """숏폼 자막용: 텍스트를 max_chars 이하로 기계적 분할. (start/end는 비례 재배분)"""
        import re as _re_sh
        words = text.split()
        parts = []
        buf = ''
        for w in words:
            test = w.strip() if not buf else buf + ' ' + w
            clean = _re_sh.sub(r'[\s,.?!]+', '', test)
            if len(clean) <= max_chars:
                buf = test
            else:
                if buf:
                    parts.append(buf.strip())
                buf = w
        if buf.strip():
            parts.append(buf.strip())
        return parts if parts else [text]

    # --- 0순위: _subtitle_phrases.json (video_maker.py가 영상 생성 시 저장한 절대 타임스탬프) ---
    # ★ 프론트엔드에서 scene_subtitle_phrases를 제공한 경우: 0순위 완전 스킵
    #   (편집기에서 사용자가 맞춘 타이밍이 가장 정확 → 영상 합성/스탠드얼론 파일보다 우선)
    _sub_phrases_path = os.path.join(task_dir, '_subtitle_phrases.json')
    _skip_zero_priority = bool(scene_subtitle_phrases)  # 프론트 데이터 있으면 항상 스킵
    if _is_shorts and (not _skip_zero_priority) and os.path.exists(_sub_phrases_path):
        try:
            with open(_sub_phrases_path, encoding='utf-8') as _spf:
                _sub_phrases = json.load(_spf)
            if _sub_phrases and isinstance(_sub_phrases, list) and 'start' in _sub_phrases[0]:
                print(f"[CapCut] 0순위: _subtitle_phrases.json 사용 ({len(_sub_phrases)} phrases)")
                for _sp_item in _sub_phrases:
                    _sp_text = _sp_item.get('text', '').replace('.', '').strip()
                    _sp_s = _sp_item.get('start', 0.0)
                    _sp_e = _sp_item.get('end', 0.0)
                    if not _sp_text:
                        continue
                    _sp_start_us = _us(float(_sp_s))
                    _sp_dur_us = max(_us(float(_sp_e) - float(_sp_s)), _us(0.1))
                    t_mat = _new_id()
                    text_materials.append(_make_text_material(t_mat, _sp_text, is_shorts=True))
                    text_segments.append(_make_text_segment(t_mat, _sp_start_us, _sp_dur_us, is_shorts=True))
        except Exception as _sp_err:
            print(f"[CapCut] _subtitle_phrases.json 읽기 실패: {_sp_err} → 1순위로 폴백")
            # 실패하면 아래 1순위로 진행
            _sub_phrases = []

    # _subtitle_phrases.json으로 자막을 생성했으면 1/2순위 스킵 (text_segments가 이미 있음)
    _used_zero_priority = _is_shorts and os.path.exists(_sub_phrases_path) and bool(text_segments)

    # ★ global_subtitle_phrases (편집기 절대시간, 최우선) ─────────────────────
    # pre_scene_durs/t_acc_audio 계산을 완전히 우회하여 편집기 타임라인 그대로 배치
    if global_subtitle_phrases and isinstance(global_subtitle_phrases, list) and len(global_subtitle_phrases) > 0:
        print(f"[CapCut] global_subtitle_phrases 직접 배치: {len(global_subtitle_phrases)}개")
        text_segments.clear()   # 0순위 데이터 있으면 초기화 후 덮어씌움
        text_materials_global = []
        
        # ★ CapCut은 트랙 내 세그먼트가 시간순 정렬되지 않으면 오류 발생/누락되므로 반드시 정렬
        sorted_globals = sorted(global_subtitle_phrases, key=lambda x: float(x.get('start', 0) if isinstance(x, dict) else 0))
        
        for _gp in sorted_globals:
            if not isinstance(_gp, dict): continue
            _gtext = _gp.get('text', '').strip()
            _gs    = float(_gp.get('start', 0) or 0)
            _ge    = float(_gp.get('end',   _gs + 0.5) or _gs + 0.5)
            if not _gtext or _ge <= _gs: continue
            _gs_us = _us(_gs)
            _gd_us = max(_us(_ge - _gs), _us(0.1))
            _t_mat = _new_id()
            text_materials_global.append(_make_text_material(_t_mat, _gtext, is_shorts=_is_shorts))
            text_segments.append(_make_text_segment(_t_mat, _gs_us, _gd_us, is_shorts=_is_shorts))
        # text_materials에 추가 (뒤에 병합)
        text_materials.extend(text_materials_global)
        print(f"[CapCut] global 자막 배치 완료: {len(text_segments)}개 세그먼트")
        _used_zero_priority = True  # 이하 1/2순위 모두 스킵

    # --- 1순위: subtitle_phrases 기반 자막 ---

    # 씬 누적 시간을 추적하며 씬 상대 start/end를 절대 타임라인(μs)으로 변환
    has_subtitle_phrases = (not _used_zero_priority) and any(
        sp and isinstance(sp, list) and len(sp) > 0
        and isinstance(sp[0], dict) and 'start' in sp[0]
        for sp in scene_sub_phrases
    )

    if has_subtitle_phrases:
        # pre_scene_durs 기반으로 씬별 절대 시작 시간 계산
        # ★ 자막 싱크: 오디오(full_narration.mp3)는 time_scale 없이 자연 재생되므로
        #   subtitle 시간= 순수 오디오 길이 누적(t_acc_audio)으로 계산해야 싱크가 맞음
        #   비디오 클립 t_acc는 time_scale 적용되어 있어서 subtitle에 쓰면 어긋남
        t_acc = 0        # 비디오 클립 기준 (time_scale 적용)
        t_acc_audio = 0  # 오디오(TTS) 기준 (time_scale 미적용) ← subtitle 싱크용
        for i, scene in enumerate(scenes):
            dur_us = _us(pre_scene_durs[i] * time_scale) if i < len(pre_scene_durs) else _us(5.0)
            audio_dur_us = _us(pre_scene_durs[i]) if i < len(pre_scene_durs) else _us(5.0)  # 순수 오디오 길이
            sp = scene_sub_phrases[i] if i < len(scene_sub_phrases) else None
            if sp and isinstance(sp, list):
                for phrase in sp:
                    if not isinstance(phrase, dict):
                        continue
                    ptext = phrase.get('text', '').strip()
                    ps = phrase.get('start', None)
                    pe = phrase.get('end', None)
                    if not ptext or ps is None or pe is None:
                        continue
                    # 씬 상대 Whisper 시간 → 절대 타임라인 μs
                    # ps/pe는 해당 씬 TTS 파일의 자연 재생 시간 → time_scale 곱하지 않음
                    abs_start_us = t_acc_audio + _us(float(ps))
                    abs_end_us   = t_acc_audio + _us(float(pe))
                    dur_phrase_us = max(abs_end_us - abs_start_us, _us(0.1))

                    # ★ 숏폼: 구문이 max_chars 초과면 비례 재분할 후 각각 세그먼트 생성
                    import re as _re_sh2
                    _clean_len = len(_re_sh2.sub(r'[\s,.?!]+', '', ptext))
                    if _is_shorts and _clean_len > SHORTS_MAX_CHARS:
                        sub_parts = _split_phrase_for_shorts(ptext)
                        n_sub = len(sub_parts)
                        sub_dur = dur_phrase_us // n_sub
                        for si, sub_text in enumerate(sub_parts):
                            sub_start = abs_start_us + si * sub_dur
                            sub_d = sub_dur if si < n_sub - 1 else (abs_end_us - sub_start)
                            sub_d = max(sub_d, _us(0.1))
                            t_mat = _new_id()
                            text_materials.append(_make_text_material(t_mat, sub_text, is_shorts=_is_shorts))
                            text_segments.append(_make_text_segment(t_mat, sub_start, sub_d, is_shorts=_is_shorts))
                    else:
                        t_mat = _new_id()
                        text_materials.append(_make_text_material(t_mat, ptext, is_shorts=_is_shorts))
                        text_segments.append(_make_text_segment(t_mat, abs_start_us, dur_phrase_us, is_shorts=_is_shorts))
            t_acc += dur_us
            t_acc_audio += audio_dur_us

    elif (not _used_zero_priority) and any(
        sp and isinstance(sp, list) and len(sp) > 0
        and isinstance(sp[0], dict) and 'text' in sp[0] and 'start' not in sp[0]
        for sp in scene_sub_phrases
    ):
        # --- 1.5순위: text-only subtitle_phrases (이전 작업 불러오기 시) ---
        # _quickSplitNarration은 {text, effect}만 생성 (start/end 없음)
        # → 씬 오디오 길이를 구문 수로 균등 분배
        print("[CapCut] 1.5순위: text-only subtitle_phrases → 씬 길이 균등 분배")
        t_acc_audio = 0
        for i, scene in enumerate(scenes):
            audio_dur_us = _us(pre_scene_durs[i]) if i < len(pre_scene_durs) else _us(5.0)
            sp = scene_sub_phrases[i] if i < len(scene_sub_phrases) else None
            if sp and isinstance(sp, list):
                valid_phrases = [p.get('text', '').strip() for p in sp
                                 if isinstance(p, dict) and p.get('text', '').strip()]
                if valid_phrases:
                    n_ph = len(valid_phrases)
                    each_dur_us = audio_dur_us // n_ph
                    for pi, ptext in enumerate(valid_phrases):
                        abs_start_us = t_acc_audio + pi * each_dur_us
                        dur_phrase_us = each_dur_us if pi < n_ph - 1 else (audio_dur_us - pi * each_dur_us)
                        dur_phrase_us = max(dur_phrase_us, _us(0.1))
                        t_mat = _new_id()
                        text_materials.append(_make_text_material(t_mat, ptext, is_shorts=_is_shorts))
                        text_segments.append(_make_text_segment(t_mat, abs_start_us, dur_phrase_us, is_shorts=_is_shorts))
            t_acc_audio += audio_dur_us

    elif (not _used_zero_priority) and os.path.exists(timing_path):
        # --- 2순위: video_maker.py와 동일한 character-level sequential matching ---
        # 전체 narration을 구문 분할 → _full_narration_timing.json Whisper 단어와
        # character-count 기반 순차 매칭 → 원본 대본 텍스트 + Whisper 시작/끝 시간
        import re as _re_capcut

        # _full_narration_timing.json 로드
        try:
            with open(timing_path, encoding='utf-8') as _tf:
                _raw_timing = json.load(_tf)
            full_audio_word_list = []
            if _raw_timing:
                max_offset = max(item.get('offset', 0) for item in _raw_timing)
                for w in _raw_timing:
                    if max_offset > 100_000_000:
                        full_audio_word_list.append({
                            'text': w.get('text', ''),
                            'start': w['offset'] / 10_000_000,
                            'end': (w['offset'] + w['duration']) / 10_000_000
                        })
                    else:
                        full_audio_word_list.append({
                            'text': w.get('text', ''),
                            'start': w['offset'] / 1_000_000,
                            'end': (w['offset'] + w['duration']) / 1_000_000
                        })
        except Exception:
            full_audio_word_list = []

        if full_audio_word_list and narrations:
            n_wh = len(full_audio_word_list)

            # 롱폼/숏폼 판별 (_is_shorts는 이미 위에서 설정됨)
            full_narration = ' '.join(n.strip() for n in narrations if n.strip())
            _is_ko = any('\uac00' <= c <= '\ud7a3' for c in full_narration[:50])
            # _is_shorts is already set above from metadata.json ratio

            if _is_shorts:
                # ════════════════════════════════════════════════════════════
                # 숏폼 전용: video_maker.py _get_subtitle_filter_shorts와 동일
                # 씬별로 Whisper 단어를 시간 범위 필터링 + 누적 텍스트 매칭(v1.0.99)
                # ════════════════════════════════════════════════════════════
                _mc_sh = 8 if _is_ko else 18

                def _strip_sh(t):
                    return _re_capcut.sub(r'[()\'\"\\s,.?!:;~]+', '', t)

                def _split_sh(text, mc=_mc_sh):
                    """mc자 이하로 기계적 분할"""
                    words = text.split()
                    parts = []
                    buf = ''
                    for w in words:
                        test = w if not buf else buf + ' ' + w
                        if len(_strip_sh(test)) <= mc:
                            buf = test
                        else:
                            if buf: parts.append(buf.strip())
                            buf = w
                    if buf.strip(): parts.append(buf.strip())
                    return parts or [text]

                # 씬별 절대 오디오 시작 시간 계산
                scene_abs_starts = []
                _t_cur = 0.0
                for _dur in pre_scene_durs:
                    scene_abs_starts.append(_t_cur)
                    _t_cur += _dur

                for i, scene in enumerate(scenes):
                    nar = narrations[i] if i < len(narrations) else ''
                    if not nar.strip():
                        continue

                    _t_start = scene_abs_starts[i] if i < len(scene_abs_starts) else 0.0
                    _scene_dur = pre_scene_durs[i] if i < len(pre_scene_durs) else 5.0
                    _t_end = _t_start + _scene_dur

                    # 이 씬 시간 범위의 Whisper 단어 필터링 (absolute timestamps)
                    _margin = 0.05 if _t_start > 0 else 0.0
                    sw = [(w['text'], w['start'], w['end'])
                          for w in full_audio_word_list
                          if (_t_start + _margin) <= w['start'] < _t_end and w['text'].strip()]

                    # 나레이션 분할
                    _clean_nar = _re_capcut.sub(r'[()]', '', nar.strip().rstrip('.'))
                    phrases = _split_sh(_clean_nar)
                    if not phrases:
                        continue

                    phrase_timings = []

                    if sw:
                        n_sw = len(sw)
                        # 누적 텍스트 매칭 (video_maker.py v1.0.99)
                        sw_clean = [_strip_sh(w[0]) for w in sw]
                        sw_cumul = []
                        _acc = 0
                        for wt in sw_clean:
                            _acc += max(1, len(wt))
                            sw_cumul.append(_acc)
                        total_sw_chars = _acc

                        ph_clean = [_strip_sh(_re_capcut.sub(r'[()]+', '', p)) for p in phrases]
                        ph_cumul = []
                        _acc2 = 0
                        for pc in ph_clean:
                            _acc2 += max(1, len(pc))
                            ph_cumul.append(_acc2)
                        total_ph_chars = _acc2

                        sw_cursor = 0
                        for pi, phrase in enumerate(phrases):
                            ph_end_ratio = ph_cumul[pi] / max(1, total_ph_chars)
                            target_chars = ph_end_ratio * total_sw_chars

                            sw_end_idx = sw_cursor
                            for j in range(sw_cursor, n_sw):
                                sw_end_idx = j
                                if sw_cumul[j] >= target_chars:
                                    break

                            if pi == len(phrases) - 1:
                                sw_end_idx = n_sw - 1
                            sw_end_idx = max(sw_cursor, min(sw_end_idx, n_sw - 1))

                            _s = sw[sw_cursor][1]
                            _e = sw[sw_end_idx][2]
                            phrase_timings.append((phrase, max(0.0, _s), _e))

                            sw_cursor = sw_end_idx + 1
                            if sw_cursor >= n_sw:
                                # Whisper 단어 소진 → 남은 구문은 마지막 단어 타이밍
                                for j2 in range(pi + 1, len(phrases)):
                                    phrase_timings.append((phrases[j2], sw[-1][1], sw[-1][2]))
                                break
                    else:
                        # Fallback: 씬 시간 범위 내 균등 분배
                        n_ph = len(phrases)
                        _dur_each = _scene_dur / n_ph
                        for pi2, ph in enumerate(phrases):
                            _s = _t_start + pi2 * _dur_each
                            _e = _t_start + (pi2 + 1) * _dur_each
                            phrase_timings.append((ph, _s, _e))

                    # 겹침 방지 + 최소 0.2초
                    for k in range(1, len(phrase_timings)):
                        p, s, e = phrase_timings[k]
                        prev_e = phrase_timings[k-1][2]
                        if s < prev_e: s = prev_e
                        if e <= s: e = s + 0.2
                        phrase_timings[k] = (p, s, e)

                    # CapCut 텍스트 세그먼트 생성 (절대 timestamp 그대로 사용)
                    for ph_text, abs_s, abs_e in phrase_timings:
                        abs_s_us = _us(abs_s)
                        dur_us = max(_us(abs_e - abs_s), _us(0.1))
                        t_mat = _new_id()
                        text_materials.append(_make_text_material(t_mat, ph_text, is_shorts=True))
                        text_segments.append(_make_text_segment(t_mat, abs_s_us, dur_us, is_shorts=True))

            else:
                # ════════════════════════════════════════════════════════════
                # 롱폼: 기존 character-level sequential matching 유지
                # ════════════════════════════════════════════════════════════
                _max_ch = 34 if _is_ko else 60

                # 구문 분할
                nar_phrases = []
                _sentences = _re_capcut.split(r'(?<=\D[.!?。])\s*', full_narration)
                _sentences = [s.strip() for s in _sentences if s.strip()]
                for _sent in _sentences:
                    if len(_sent) <= _max_ch:
                        nar_phrases.append(_sent)
                    else:
                        _sub_parts = _re_capcut.split(r'(?<=[,，])\s*', _sent)
                        for _sub in _sub_parts:
                            _sub = _sub.strip()
                            if not _sub: continue
                            if len(_sub) <= _max_ch:
                                nar_phrases.append(_sub)
                            else:
                                _words = _sub.split()
                                _buf = ""
                                for _wd in _words:
                                    _test = (_buf + " " + _wd).strip() if _buf else _wd
                                    if len(_test) > _max_ch and _buf:
                                        nar_phrases.append(_buf)
                                        _buf = _wd
                                    else:
                                        _buf = _test
                                if _buf: nar_phrases.append(_buf)
                if not nar_phrases:
                    nar_phrases = [full_narration]

                # Character-level sequential matching
                def _clean_chars_cc(text):
                    return _re_capcut.sub(r'[^가-힣a-zA-Z0-9]', '', text)

                def _match_score_cc(phrase_word, wh_word):
                    a = _clean_chars_cc(phrase_word)
                    b = _clean_chars_cc(wh_word.get('text', ''))
                    if not a or not b: return 0.0
                    if a == b: return 1.0
                    if a in b or b in a: return 0.8
                    match_len = 0
                    for ca, cb in zip(a, b):
                        if ca == cb: match_len += 1
                        else: break
                    if match_len >= 2:
                        return match_len / max(len(a), len(b))
                    return 0.0

                _total_nar_chars = sum(len(_clean_chars_cc(p)) for p in nar_phrases)
                _total_audio_dur = full_audio_word_list[-1]['end'] if n_wh > 0 else 1.0
                _cumulative_chars = 0
                wh_cursor = 0

                def _find_wh_by_time_cc(target_time):
                    best_idx, best_diff = 0, abs(full_audio_word_list[0]['start'] - target_time)
                    for i in range(n_wh):
                        diff = abs(full_audio_word_list[i]['start'] - target_time)
                        if diff < best_diff:
                            best_diff, best_idx = diff, i
                    return best_idx

                global_phrase_timings = []

                for _pi, phrase in enumerate(nar_phrases):
                    phrase_words = _re_capcut.sub(r'[^\w\s]', '', phrase).strip().split()
                    if not phrase_words:
                        if global_phrase_timings:
                            _last_e = global_phrase_timings[-1][2]
                            global_phrase_timings.append((phrase, _last_e, _last_e + 0.3))
                        else:
                            global_phrase_timings.append((phrase, 0.0, 0.3))
                        continue

                    _phrase_chars = len(_clean_chars_cc(phrase))

                    # Step 1: 커서 기반 1차 매칭
                    best_start, best_score = wh_cursor, 0.0
                    for _wi in range(wh_cursor, min(wh_cursor + 15, n_wh)):
                        sc = _match_score_cc(phrase_words[0], full_audio_word_list[_wi])
                        if sc > best_score:
                            best_score, best_start = sc, _wi
                        if sc >= 1.0: break

                    # Step 2: 매칭 실패 시 시간 비례 재탐색
                    if best_score < 0.5 and _total_nar_chars > 0:
                        _char_ratio = _cumulative_chars / _total_nar_chars
                        _estimated_time = _char_ratio * _total_audio_dur
                        _time_center = _find_wh_by_time_cc(_estimated_time)
                        _ts_start = max(wh_cursor, _time_center - 10)
                        _ts_end = min(_time_center + 15, n_wh)
                        _tb_start, _tb_score = _time_center, 0.0
                        for _wi in range(_ts_start, _ts_end):
                            sc = _match_score_cc(phrase_words[0], full_audio_word_list[_wi])
                            if sc > _tb_score:
                                _tb_score, _tb_start = sc, _wi
                            if sc >= 1.0: break
                        if _tb_score > best_score:
                            best_start, best_score = _tb_start, _tb_score
                        elif best_score < 0.3:
                            best_start = max(wh_cursor, _time_center)

                    # Step 3: 마지막 단어 매칭
                    if len(phrase_words) > 1:
                        _expected_end = best_start + len(phrase_words) - 1
                        best_end = min(_expected_end, n_wh - 1)
                        best_end_score = 0.0
                        _es = max(best_start, _expected_end - 3)
                        _ee = min(_expected_end + 5, n_wh)
                        for _wi in range(_es, _ee):
                            sc = _match_score_cc(phrase_words[-1], full_audio_word_list[_wi])
                            if sc > best_end_score:
                                best_end_score, best_end = sc, _wi
                            if sc >= 1.0: break
                    else:
                        best_end = best_start

                    best_start = max(0, min(best_start, n_wh - 1))
                    best_end = max(best_start, min(best_end, n_wh - 1))

                    s = full_audio_word_list[best_start]['start']
                    e = full_audio_word_list[best_end]['end']

                    # 비정상 짧은 duration 보정
                    _dur = e - s
                    _min_expected_dur = max(0.5, _phrase_chars * 0.08)
                    if _dur < _min_expected_dur and _phrase_chars >= 5:
                        if _total_nar_chars > 0:
                            _est_wh = max(2, int(n_wh * _phrase_chars / _total_nar_chars))
                        else:
                            _est_wh = max(2, len(phrase_words))
                        _new_end = min(best_start + _est_wh, n_wh - 1)
                        if _new_end > best_end:
                            best_end = _new_end
                            e = full_audio_word_list[best_end]['end']

                    global_phrase_timings.append((phrase, max(0.0, s), e))
                    wh_cursor = best_end + 1
                    _cumulative_chars += _phrase_chars

                # 겹침 방지 + 최소 0.3초
                for i in range(1, len(global_phrase_timings)):
                    p, s, e = global_phrase_timings[i]
                    prev_end = global_phrase_timings[i-1][2]
                    if s < prev_end: s = prev_end
                    if e <= s: e = s + 0.3
                    global_phrase_timings[i] = (p, s, e)
                global_phrase_timings = [(p, s, max(e, s + 0.3)) for p, s, e in global_phrase_timings]

                # CapCut 텍스트 세그먼트 생성
                for phrase, abs_start_s, abs_end_s in global_phrase_timings:
                    abs_s_us = _us(abs_start_s)
                    dur_us = max(_us(abs_end_s - abs_start_s), _us(0.1))
                    t_mat = _new_id()
                    text_materials.append(_make_text_material(t_mat, phrase, is_shorts=_is_shorts))
                    text_segments.append(_make_text_segment(t_mat, abs_s_us, dur_us, is_shorts=_is_shorts))

    elif not _used_zero_priority:
        # --- 3순위: 씬별 나레이션 텍스트 (fallback) ---
        t_acc = 0
        for i, scene in enumerate(scenes):
            dur_us = _us(pre_scene_durs[i] * time_scale) if i < len(pre_scene_durs) else _us(5.0)
            narration_text = narrations[i] if i < len(narrations) else ''
            if not narration_text:
                narration_text = scene.get('narration', '').strip()
            if narration_text:
                t_mat = _new_id()
                text_materials.append(_make_text_material(t_mat, narration_text, is_shorts=_is_shorts))
                text_segments.append(_make_text_segment(t_mat, t_acc, dur_us, is_shorts=_is_shorts))
            t_acc += dur_us

    # ── 오디오: 단일 통합 오디오 트랙 배치 ──────────────────────────────────
    # 우선순위 1: _full_narration.mp3 (원본 합본 파일, 이음새 없음, 파열음 없음)
    # 우선순위 2: 씬별 mp3 → ffmpeg concat (원본 없을 때 fallback)
    total_duration_us = current_time
    merged_audio_path = None

    full_narr = os.path.join(task_dir, '_full_narration.mp3')
    if os.path.exists(full_narr):
        # 원본 파일을 Resources에 복사해서 사용
        dest = os.path.join(resources_dir, '_full_narration.mp3')
        if not os.path.exists(dest):
            shutil.copy2(full_narr, dest)
        merged_audio_path = dest
    elif audio_files_in_order:
        merged_audio_path = _merge_audio_files(audio_files_in_order, resources_dir)

    if merged_audio_path and os.path.exists(merged_audio_path):
        merged_dur_us = _us(_get_media_duration_seconds(merged_audio_path))
        if merged_dur_us <= 0:
            merged_dur_us = total_duration_us

        # ── 마지막 비디오 및 자막 길이 보정 (오디오 길이에 맞춤) ──
        if merged_dur_us > total_duration_us:
            diff = merged_dur_us - total_duration_us
            if video_segments:
                last_v_seg = video_segments[-1]
                last_v_seg['target_timerange']['duration'] += diff
                last_v_seg['render_timerange']['duration'] += diff
                last_v_seg['source_timerange']['duration'] += diff
                # material의 duration도 갱신
                v_mat_id = last_v_seg['material_id']
                for vm in video_materials:
                    if vm['id'] == v_mat_id:
                        vm['duration'] += diff
                        if vm.get('video_algorithm') and vm['video_algorithm'].get('time_range'):
                            vm['video_algorithm']['time_range']['duration'] += diff
                        break
            
            # 자막 확장
            # ※ text segment 의 source_timerange 는 CapCut 8.x 사양상 None (null) 이므로
            #    target_timerange 만 늘린다. None 에 접근하면 TypeError 발생.
            if text_segments:
                last_t_seg = text_segments[-1]
                t_end = last_t_seg['target_timerange']['start'] + last_t_seg['target_timerange']['duration']
                if merged_dur_us > t_end:
                    last_t_seg['target_timerange']['duration'] += (merged_dur_us - t_end)
                    if last_t_seg.get('source_timerange') is not None:
                        last_t_seg['source_timerange']['duration'] += (merged_dur_us - t_end)
            
            current_time = merged_dur_us

        a_mat_id = _new_id()
        a_mat = _make_audio_material(a_mat_id, merged_audio_path, merged_dur_us)
        audio_materials.append(a_mat)

        a_speed_id = _new_id()
        speed_materials.append({
            "curve_speed": None,
            "id": a_speed_id,
            "mode": 0,
            "speed": 1.0,
            "type": "speed"
        })

        a_seg = _make_segment(
            material_id=a_mat_id,
            target_start=0,
            duration=merged_dur_us,
            source_duration=merged_dur_us,
            extra_refs=[a_speed_id],
            render_index=0
        )
        a_seg['volume'] = 1.0
        audio_segments.append(a_seg)


    # [v7.3.9] 썰쇼츠 템플릿 제목/출처 텍스트 레이어 추가 (1:1 + template 선택된 경우에만)
    # - 편집기 프리뷰와 동일한 template JSON 좌표 참조
    # - 영상 전체 duration 동안 노출 (씬 경계 무관)
    # - y_pos 변환: 캔버스 height 1920, 중심=960, 상단 y=210 → (960-210)/960 = +0.78 (CapCut: 위쪽=양수)
    # [v7.3.9] 사용자 스타일(state) 을 CapCut segment/material 에 반영
    #  - 레이어마다 텍스트/색상/정렬/x_pct/y_pct 상태가 다를 수 있음 (씬속성 자막스타일 유사)
    #  - 레거시(문자열) 상태도 허용 - 그 경우 template def 의 기본값 사용
    if _is_template_mode and _tpl_def and current_time > 0:
        _cw_tpl = int(_tpl_def.get('canvas', {}).get('w', 1080))
        _ch_tpl = int(_tpl_def.get('canvas', {}).get('h', 1920))
        _center_x = _cw_tpl / 2.0
        _center_y = _ch_tpl / 2.0
        for _text_def in (_tpl_def.get('texts') or []):
            _tid = _text_def.get('id', '')
            _user_st = (_tpl_state.get('texts') or {}).get(_tid)
            # state 정규화 - 문자열/None/객체 3가지 경우 모두 수용
            # 정렬(align)은 CapCut _make_text_material 구조에 직접 반영 지점이 없어 현재 스킵
            # (캡컷 텍스트 material 이 line_max_width + 자동 wrap 기반이라 사용자 정렬값은 생략)
            if isinstance(_user_st, dict):
                _txt = str(_user_st.get('text') or _text_def.get('default_text') or '').strip()
                _color_hex = (_user_st.get('color') or _text_def.get('color') or '#000000')
                # 위치: x_pct/y_pct (0~100) 가 있으면 사용, 없으면 template def 픽셀 값에서 계산
                if _user_st.get('x_pct') is not None:
                    _tx = float(_user_st['x_pct']) / 100.0 * _cw_tpl
                else:
                    _tx = float(_text_def.get('x', _center_x))
                if _user_st.get('y_pct') is not None:
                    _ty = float(_user_st['y_pct']) / 100.0 * _ch_tpl
                else:
                    _ty = float(_text_def.get('y', _center_y))
            else:
                _txt = str(_user_st if _user_st is not None else _text_def.get('default_text') or '').strip()
                _color_hex = _text_def.get('color') or '#000000'
                _tx = float(_text_def.get('x', _center_x))
                _ty = float(_text_def.get('y', _center_y))
            if not _txt:
                continue
            # 정규화 좌표 (CapCut: 중심 0, 위쪽=양수, -1~+1 범위)
            _y_norm = (_center_y - _ty) / _center_y
            _y_norm = max(-1.0, min(1.0, _y_norm))
            _x_norm = (_tx - _center_x) / _center_x
            _x_norm = max(-1.0, min(1.0, _x_norm))
            _tm_id = _new_id()
            text_materials.append(_make_text_material(_tm_id, _txt, is_shorts=True))
            _seg = _make_text_segment(_tm_id, 0, current_time, y_pos=_y_norm, is_shorts=True)
            # x 좌표도 설정 (기본 0 → _x_norm 으로 교체)
            try:
                _seg['clip']['transform']['x'] = float(_x_norm)
            except Exception:
                pass
            # 텍스트 색상: _make_text_material 은 기본 흰색. CapCut 머티리얼의 text_color 를 사용자값으로 override
            try:
                _cc = _color_hex.lstrip('#')
                if len(_cc) == 6:
                    text_materials[-1]['text_color'] = '#' + _cc.upper()
            except Exception:
                pass
            text_segments.append(_seg)

    # ─── 4) draft_content.json 조립 ───
    # 텍스트 트랗 재활성화 - 실제 CapCut 8.x 포맷 분석 완료
    draft_content = _build_draft_content(
        video_materials, audio_materials,
        video_segments, audio_segments,
        canvas_materials, speed_materials,
        animation_materials,
        total_duration=current_time,
        text_mats=text_materials,
        text_segs=text_segments
    )

    # ─── 4-1) SRT 자막 파일 생성 (타이밍 파일 기반 / fallback: 씬별) ───
    srt_path = None

    def _us_to_srt(us):
        """마이크로초 → SRT 타임스탬프 HH:MM:SS,mmm"""
        total_ms = us // 1000
        ms = total_ms % 1000
        s  = (total_ms // 1000) % 60
        m  = (total_ms // 60000) % 60
        h  = total_ms // 3600000
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    srt_lines = []
    if has_subtitle_phrases:
        # ✅ 1순위: subtitle_phrases 기반 SRT (CapCut 자막 트랙과 동일)
        seg_idx = 0
        t_acc = 0
        for i, scene in enumerate(scenes):
            dur_us = _us(pre_scene_durs[i] * time_scale) if i < len(pre_scene_durs) else _us(5.0)
            sp = scene_sub_phrases[i] if i < len(scene_sub_phrases) else None
            if sp and isinstance(sp, list):
                for phrase in sp:
                    if not isinstance(phrase, dict):
                        continue
                    ptext = phrase.get('text', '').strip()
                    ps = phrase.get('start', None)
                    pe = phrase.get('end', None)
                    if not ptext or ps is None or pe is None:
                        continue
                    abs_start_us = t_acc + _us(float(ps) * time_scale)
                    abs_end_us   = t_acc + _us(float(pe) * time_scale)
                    seg_idx += 1
                    srt_lines.append(f"{seg_idx}")
                    srt_lines.append(f"{_us_to_srt(abs_start_us)} --> {_us_to_srt(abs_end_us)}")
                    srt_lines.append(ptext)
                    srt_lines.append("")
            t_acc += dur_us
    elif os.path.exists(timing_path):
        # ✅ 2순위: 타이밍 파일 기반 정밀 분할 SRT
        _tp_srt = locals().get('_timing_path_to_use', timing_path)
        timing_subs = _build_subtitles_from_timing(_tp_srt)
        for seg_idx, (sub_text, sub_start, sub_end) in enumerate(timing_subs, 1):
            srt_lines.append(f"{seg_idx}")
            srt_lines.append(f"{_us_to_srt(sub_start)} --> {_us_to_srt(sub_end)}")
            srt_lines.append(sub_text)
            srt_lines.append("")
    elif narrations and any(n.strip() for n in narrations):
        # fallback: 씬별 나레이션 텍스트
        seg_idx = 0
        t = 0
        for i, scene in enumerate(scenes):
            ntext = narrations[i] if i < len(narrations) else ''
            dur_us = _us(pre_scene_durs[i] * time_scale) if i < len(pre_scene_durs) else _us(5.0)
            if ntext.strip():
                seg_idx += 1
                srt_lines.append(f"{seg_idx}")
                srt_lines.append(f"{_us_to_srt(t)} --> {_us_to_srt(t + dur_us)}")
                srt_lines.append(ntext.strip())
                srt_lines.append("")
            t += dur_us

    if srt_lines:
        srt_content = "\n".join(srt_lines)
        srt_path = os.path.join(draft_dir, 'TubeUp_subtitles.srt')
        with open(srt_path, 'w', encoding='utf-8-sig') as f:  # utf-8-sig: BOM 포함 (CapCut 호환)
            f.write(srt_content)

    # 저장
    # [mac] CapCut Windows 는 draft_content.json, CapCut Mac 은 draft_info.json 사용.
    #       Mac 빌드는 draft_info.json + .bak 으로 저장. 둘 다 만들어두면 양 OS 호환성↑.
    _content_filename = 'draft_info.json' if sys.platform == 'darwin' else 'draft_content.json'
    content_path = os.path.join(draft_dir, _content_filename)
    with open(content_path, 'w', encoding='utf-8') as f:
        json.dump(draft_content, f, ensure_ascii=False)
    # CapCut이 내부적으로 자동 생성하는 백업/롤백 파일 (없으면 "비정상 경로" 오류 발생)
    content_json_str = json.dumps(draft_content, ensure_ascii=False)
    with open(os.path.join(draft_dir, _content_filename + '.bak'), 'w', encoding='utf-8') as f:
        f.write(content_json_str)
    with open(os.path.join(draft_dir, 'template.tmp'), 'w', encoding='utf-8') as f:
        f.write(content_json_str)
    with open(os.path.join(draft_dir, 'template-2.tmp'), 'w', encoding='utf-8') as f:
        f.write(content_json_str)

    # ─── 5) draft_meta_info.json ───
    tm_draft_modified = int(time.time() * 1000000) # 16자리 마이크로초
    meta_info = {
        'cloud_draft_cover': False,
        'cloud_draft_sync': False,
        'cloud_package_completed_time': '',
        'draft_cloud_capcut_purchase_info': '',
        'draft_cloud_last_action_download': False,
        'draft_cloud_package_type': '',
        'draft_cloud_purchase_info': '',
        'draft_cloud_template_id': '',
        'draft_cloud_tutorial_info': '',
        'draft_cloud_videocut_purchase_info': '',
        'draft_cover': 'draft_cover.jpg',
        'draft_deeplink_url': '',
        'draft_enterprise_info': {'draft_enterprise_extra': '', 'draft_enterprise_id': '', 'draft_enterprise_name': '', 'enterprise_material': []},
        'draft_fold_path': draft_dir.replace('\\', '/'),
        'draft_id': draft_id,
        'draft_is_ae_produce': False,
        'draft_is_ai_packaging_used': False,
        'draft_is_ai_shorts': False,
        'draft_is_ai_translate': False,
        'draft_is_article_video_draft': False,
        'draft_is_cloud_temp_draft': False,
        'draft_is_from_deeplink': 'false',
        'draft_is_invisible': False,
        'draft_is_web_article_video': False,
        'draft_materials': [{'type': 0, 'value': []}, {'type': 1, 'value': []}, {'type': 2, 'value': []}, {'type': 3, 'value': []}, {'type': 6, 'value': []}, {'type': 7, 'value': []}, {'type': 8, 'value': []}],
        'draft_materials_copied_info': [],
        'draft_name': project_name,
        'draft_need_rename_folder': False,
        'draft_new_version': '',
        'draft_removable_storage_device': '',
        'draft_root_path': capcut_root.replace('\\', '/'),
        'draft_segment_extra_info': [],
        'draft_timeline_materials_size_': 0,
        'draft_type': '',
        'draft_web_article_video_enter_from': '',
        'tm_draft_cloud_completed': '',
        'tm_draft_cloud_entry_id': -1,
        'tm_draft_cloud_modified': 0,
        'tm_draft_cloud_parent_entry_id': -1,
        'tm_draft_cloud_space_id': -1,
        'tm_draft_cloud_user_id': -1,
        'tm_draft_create': tm_draft_modified,
        'tm_draft_modified': tm_draft_modified,
        'tm_draft_removed': 0,
        'tm_duration': current_time
    }

    meta_path = os.path.join(draft_dir, 'draft_meta_info.json')
    with open(meta_path, 'w', encoding='utf-8') as f:
        json.dump(meta_info, f, ensure_ascii=False)

    # ─── 필수 파일들 생성 (네이티브 캡컷과 동일한 구조) ───
    # 이 파일들이 없으면 "비정상적인 경로" 에러가 발생함
    
    # draft_agency_config.json (native 형식)
    agency_config = {
        "is_auto_agency_enabled": False,
        "is_auto_agency_popup": False,
        "is_single_agency_mode": False,
        "marterials": None,
        "use_converter": True,
        "video_resolution": 720
    }
    with open(os.path.join(draft_dir, 'draft_agency_config.json'), 'w', encoding='utf-8') as f:
        json.dump(agency_config, f, ensure_ascii=False)

    with open(os.path.join(draft_dir, 'draft_biz_config.json'), 'w') as f:
        f.write('')
    with open(os.path.join(draft_dir, 'draft_virtual_store.json'), 'w') as f:
        f.write('{}')

    # attachment_editing.json (CapCut v13 필수)
    attachment_editing = {
        "editing_draft": {
            "ai_remove_filter_words": {"enter_source": "", "right_id": ""},
            "ai_shorts_info": {"report_params": "", "type": 0},
            "crop_info_extra": {"crop_mirror_type": 0, "crop_rotate": 0.0, "crop_rotate_total": 0.0},
            "digital_human_template_to_video_info": {"has_upload_material": False, "template_type": 0},
            "draft_used_recommend_function": "",
            "edit_type": 0,
            "eye_correct_enabled_multi_face_time": 0,
            "has_adjusted_render_layer": False,
            "image_ai_chat_info": {"before_chat_edit": False, "draft_modify_time": 0, "message_id": ""},
            "is_ai_generate_content": False,
            "is_change_speed_lock_pitch": False
        }
    }
    with open(os.path.join(draft_dir, 'attachment_editing.json'), 'w', encoding='utf-8') as f:
        json.dump(attachment_editing, f, ensure_ascii=False)

    # common_attachment/ 폴더와 하위 파일들
    ca_dir = os.path.join(draft_dir, 'common_attachment')
    os.makedirs(ca_dir, exist_ok=True)
    with open(os.path.join(ca_dir, 'attachment_action_scene.json'), 'w', encoding='utf-8') as f:
        json.dump({"action_scene": {"removed_segments": [], "segment_infos": []}}, f, ensure_ascii=False)
    with open(os.path.join(ca_dir, 'attachment_gen_ai_info.json'), 'w', encoding='utf-8') as f:
        json.dump({"gen_ai": {"ai_func_config": {"ai_common_configs": [], "ai_effect_configs": [], "ai_func_list": [], "aigc_generation_configs": []}, "cc_agent_info": {"agent_stringent_used_tool_list": [], "is_agent_stringent_used": False, "is_agent_used": False, "tool_list": []}, "id": "", "scene": "", "version": "1.0.0"}}, f, ensure_ascii=False)
    with open(os.path.join(ca_dir, 'attachment_pc_timeline.json'), 'w', encoding='utf-8') as f:
        json.dump({"reference_lines_config": {"horizontal_lines": [], "is_lock": False, "is_visible": False, "vertical_lines": []}, "safe_area_type": 0}, f, ensure_ascii=False)
    with open(os.path.join(ca_dir, 'attachment_script_video.json'), 'w', encoding='utf-8') as f:
        json.dump({"script_video": {"attachment_valid": False, "language": "", "overdub_recover": [], "overdub_sentence_ids": [], "parts": [], "sync_subtitle": False, "translate_segments": [], "translate_type": "", "version": "1.0.0"}}, f, ensure_ascii=False)

    # key_value.json
    with open(os.path.join(draft_dir, 'key_value.json'), 'w', encoding='utf-8') as f:
        json.dump({"draft_common_info_key": {"enterSource": "browser", "funcFeature": "", "videoCollapsedFlag": 0}}, f, ensure_ascii=False)

    # performance_opt_info.json
    with open(os.path.join(draft_dir, 'performance_opt_info.json'), 'w', encoding='utf-8') as f:
        json.dump({"manual_cancle_precombine_segs": None, "need_auto_precombine_segs": None}, f, ensure_ascii=False)

    # timeline_layout.json (track_id 사용)
    timeline_id = _new_id()
    with open(os.path.join(draft_dir, 'timeline_layout.json'), 'w', encoding='utf-8') as f:
        json.dump({"dockItems": [{"dockIndex": 0, "ratio": 1, "timelineIds": [timeline_id], "timelineNames": [timeline_id]}], "layoutOrientation": 1}, f, ensure_ascii=False)

    # draft_cover.jpg - 빈 1x1 JPEG 생성 (캡컷이 나중에 덮어씀)
    # 최소 유효 JPEG 바이트 (1x1 흰색)
    minimal_jpg = bytes([
        0xFF,0xD8,0xFF,0xE0,0x00,0x10,0x4A,0x46,0x49,0x46,0x00,0x01,0x01,0x00,0x00,0x01,
        0x00,0x01,0x00,0x00,0xFF,0xDB,0x00,0x43,0x00,0x08,0x06,0x06,0x07,0x06,0x05,0x08,
        0x07,0x07,0x07,0x09,0x09,0x08,0x0A,0x0C,0x14,0x0D,0x0C,0x0B,0x0B,0x0C,0x19,0x12,
        0x13,0x0F,0x14,0x1D,0x1A,0x1F,0x1E,0x1D,0x1A,0x1C,0x1C,0x20,0x24,0x2E,0x27,0x20,
        0x22,0x2C,0x23,0x1C,0x1C,0x28,0x37,0x29,0x2C,0x30,0x31,0x34,0x34,0x34,0x1F,0x27,
        0x39,0x3D,0x38,0x32,0x3C,0x2E,0x33,0x34,0x32,0xFF,0xC0,0x00,0x0B,0x08,0x00,0x01,
        0x00,0x01,0x01,0x01,0x11,0x00,0xFF,0xC4,0x00,0x1F,0x00,0x00,0x01,0x05,0x01,0x01,
        0x01,0x01,0x01,0x01,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x01,0x02,0x03,0x04,
        0x05,0x06,0x07,0x08,0x09,0x0A,0x0B,0xFF,0xC4,0x00,0xB5,0x10,0x00,0x02,0x01,0x03,
        0x03,0x02,0x04,0x03,0x05,0x05,0x04,0x04,0x00,0x00,0x01,0x7D,0x01,0x02,0x03,0x00,
        0x04,0x11,0x05,0x12,0x21,0x31,0x41,0x06,0x13,0x51,0x61,0x07,0x22,0x71,0x14,0x32,
        0x81,0x91,0xA1,0x08,0x23,0x42,0xB1,0xC1,0x15,0x52,0xD1,0xF0,0x24,0x33,0x62,0x72,
        0x82,0x09,0x0A,0x16,0x17,0x18,0x19,0x1A,0x25,0x26,0x27,0x28,0x29,0x2A,0x34,0x35,
        0x36,0xFF,0xDA,0x00,0x08,0x01,0x01,0x00,0x00,0x3F,0x00,0xFB,0xD2,0x8A,0x28,0x03,
        0xFF,0xD9
    ])
    with open(os.path.join(draft_dir, 'draft_cover.jpg'), 'wb') as f:
        f.write(minimal_jpg)


    # ─── 6) root_meta_info.json 업데이트 ───
    # 최신 캡컷 버전에서는 이 파일에 등록되어야 프로젝트 이름이 정상적으로 보입니다.
    # [mac] _get_capcut_user_data_dir 헬퍼 사용 (Windows: %LOCALAPPDATA%, macOS: ~/Movies)
    _user_data = _get_capcut_user_data_dir()
    root_meta_dir = os.path.join(_user_data, 'Projects', 'com.lveditor.draft') if _user_data else ''
    root_meta_path = os.path.join(root_meta_dir, 'root_meta_info.json')
    if os.path.exists(root_meta_path):
        try:
            with open(root_meta_path, 'r', encoding='utf-8') as f:
                root_meta = json.load(f)
            
            # 새로 생성한 프로젝트의 얕은 정보를 최상단에 추가
            cover_path = draft_dir.replace('\\', '/') + '/draft_cover.jpg'
            content_path_fwd = content_path.replace('\\', '/')
            new_draft_store = {
                "cloud_draft_cover": False,
                "cloud_draft_sync": False,
                "draft_cloud_last_action_download": False,
                "draft_cloud_purchase_info": "",
                "draft_cloud_template_id": "",
                "draft_cloud_tutorial_info": "",
                "draft_cloud_videocut_purchase_info": "",
                "draft_cover": cover_path,
                "draft_fold_path": draft_dir.replace('\\', '/'),
                "draft_id": draft_id,
                "draft_is_ai_shorts": False,
                "draft_is_cloud_temp_draft": False,
                "draft_is_invisible": False,
                "draft_is_web_article_video": False,
                "draft_json_file": content_path_fwd,
                "draft_name": project_name,
                "draft_new_version": "",
                "draft_root_path": capcut_root.replace('\\', '/'),
                "draft_timeline_materials_size": 0,
                "draft_type": "",
                "draft_web_article_video_enter_from": "",
                "streaming_edit_draft_ready": True,
                "tm_draft_cloud_completed": "",
                "tm_draft_cloud_entry_id": -1,
                "tm_draft_cloud_modified": 0,
                "tm_draft_cloud_parent_entry_id": -1,
                "tm_draft_cloud_space_id": -1,
                "tm_draft_cloud_user_id": -1,
                "tm_draft_create": tm_draft_modified,
                "tm_draft_modified": tm_draft_modified,
                "tm_draft_removed": 0,
                "tm_duration": current_time
            }
            
            # all_draft_store 배열 맨 앞에 삽입
            if "all_draft_store" not in root_meta:
                root_meta["all_draft_store"] = []
            
            # 중복 방지를 위해 기존 항목 중 같은 폴더를 제거 (재설치/복사 등 예외 상황 방어)
            root_meta["all_draft_store"] = [d for d in root_meta["all_draft_store"] if d.get("draft_fold_path", "").replace('\\', '/') != new_draft_store["draft_fold_path"]]
            
            root_meta["all_draft_store"].insert(0, new_draft_store)

            # 저장
            with open(root_meta_path, 'w', encoding='utf-8') as f:
                json.dump(root_meta, f, ensure_ascii=False)
        except Exception as e:
            # 실패하더라도 개별 프로젝트 생성 자체는 완료된 상태이므로 무시
            pass

    srt_msg = ""
    if srt_path and os.path.exists(srt_path):
        srt_msg = f"\n자막 파일(TubeUp_subtitles.srt)이 프로젝트 폴더에 저장됐습니다. CapCut에서 자막 탭 → 가져오기로 불러오세요."

    # 구버전 CapCut 경고
    _, _, _, is_legacy_capcut = _detect_capcut_version()
    legacy_warning = ""
    if is_legacy_capcut:
        legacy_warning = "\n\n⚠️ 설치된 CapCut이 구버전입니다. 이미지 애니메이션(켄번즈 효과)이 적용되지 않을 수 있습니다. CapCut을 최신 버전으로 업데이트하시는 것을 권장합니다."

    return {
        "success": True,
        "draft_path": draft_dir,
        "srt_path": srt_path,
        "message": f"CapCut 프로젝트 '{project_name}'이 생성되었습니다. CapCut을 열면 프로젝트 목록에서 확인할 수 있습니다.{srt_msg}{legacy_warning}",
        "scene_count": len(scenes)
    }


def _collect_scenes(task_dir):
    """task_dir에서 씬별 video/image/audio 매핑 수집"""
    task_dir = os.path.abspath(task_dir)

    # ── 1) 항상 task_dir 파일 스캔 먼저 수행 ────────────────────────────────
    # (audio 파일이 있으면 무조건 찾아야 함)
    scene_map = {}
    try:
        files = os.listdir(task_dir)
    except Exception:
        files = []

    for f in sorted(files):
        # scene_1.mp4 / scene_1_video.mp4 / scene_1_grok.mp4 등
        m = re.match(r'scene_(\d+)(?:_(?:video|grok|kling|clip))?\.(mp4|webm|mov)$', f, re.IGNORECASE)
        if m:
            n = int(m.group(1))
            scene_map.setdefault(n, {})['video'] = os.path.join(task_dir, f)
            continue

        # scene_1.png / scene_1.jpg
        m = re.match(r'scene_(\d+)\.(png|jpg|jpeg|webp)$', f, re.IGNORECASE)
        if m:
            n = int(m.group(1))
            if 'video' not in scene_map.get(n, {}):
                scene_map.setdefault(n, {})['image'] = os.path.join(task_dir, f)
            continue

        # scene_1.mp3 / scene_1.wav / scene_1_tts.mp3 등
        m = re.match(r'scene_(\d+)(?:_(?:tts|voice|audio|narr|narration))?\.(?:mp3|wav|ogg|m4a)$', f, re.IGNORECASE)
        if m:
            n = int(m.group(1))
            scene_map.setdefault(n, {})['audio'] = os.path.join(task_dir, f)
            continue

    # ── 2) metadata.json으로 video URL / audio URL 보완 ────────────────────
    # (파일 스캔으로 못 찾은 항목만 metadata.json으로 보완)
    meta_path = os.path.join(task_dir, 'metadata.json')
    if os.path.exists(meta_path):
        try:
            with open(meta_path, 'r', encoding='utf-8') as f:
                metadata = json.load(f)
            scenes_data = metadata.get('scenes', [])

            def _url_to_abs(url):
                if not url:
                    return None
                rel = url.lstrip('/').replace('/', os.sep)
                # 파일명만으로 task_dir에서 먼저 찾기
                fname = os.path.basename(rel)
                local_p = os.path.join(task_dir, fname)
                if os.path.exists(local_p):
                    return local_p
                # 2~5단계 상위에서 rel 경로로 찾기
                parent = task_dir
                for _ in range(5):
                    parent = os.path.dirname(parent)
                    candidate = os.path.join(parent, rel)
                    if os.path.exists(candidate):
                        return candidate
                return None

            for idx, s in enumerate(scenes_data):
                # 씬 번호: index(0-based)+1 또는 scene_number(1-based)
                n1 = s.get('scene_number', idx + 1)
                n0 = s.get('index', idx) + 1  # 0-indexed → 1-indexed
                # 두 번호 중 scene_map에 있는 것 찾기
                n = n1 if n1 in scene_map else (n0 if n0 in scene_map else None)
                if n is None:
                    # 없으면 추가
                    n = n1
                entry = scene_map.setdefault(n, {})
                # 미디어가 없는 경우만 보완
                if 'video' not in entry and 'image' not in entry:
                    vp = _url_to_abs(s.get('video_url') or s.get('video'))
                    ip = _url_to_abs(s.get('image_url') or s.get('image'))
                    if vp:
                        entry['video'] = vp
                    elif ip:
                        entry['image'] = ip
                # audio가 없는 경우만 보완
                if 'audio' not in entry:
                    ap = _url_to_abs(s.get('audio_url') or s.get('audio'))
                    if ap:
                        entry['audio'] = ap
        except Exception:
            pass

    return [scene_map[k] for k in sorted(scene_map.keys())]







def _make_video_material(mat_id, path, duration_us, width, height, type_val="video"):
    """CapCut video material 트랙 노드 생성 (V13 Clone)"""
    import os
    return {
        "aigc_history_id": "",
        "aigc_item_id": "",
        "aigc_type": "none",
        "audio_fade": None,
        "beauty_body_preset_id": "",
        "beauty_face_auto_preset": {"name": "", "preset_id": "", "rate_map": "", "scene": ""},
        "beauty_face_auto_preset_infos": [],
        "beauty_face_preset_infos": [],
        "cartoon_path": "",
        "category_id": "",
        "category_name": "local",
        "check_flag": 62978047,
        "content_feature_info": None,
        "corner_pin": None,
        "crop": {"lower_left_x": 0.0, "lower_left_y": 1.0, "lower_right_x": 1.0, "lower_right_y": 1.0, "upper_left_x": 0.0, "upper_left_y": 0.0, "upper_right_x": 1.0, "upper_right_y": 0.0},
        "crop_ratio": "free",
        "crop_scale": 1.0,
        "duration": duration_us,
        "extra_type_option": 0,
        "formula_id": "",
        "freeze": None,
        "has_audio": False,
        "has_sound_separated": False,
        "height": height,
        "id": mat_id,
        "intensifies_audio_path": "",
        "intensifies_path": "",
        "is_ai_generate_content": False,
        "is_copyright": False,
        "is_text_edit_overdub": False,
        "is_unified_beauty_mode": False,
        "live_photo_cover_path": "",
        "live_photo_timestamp": -1,
        "local_id": "",
        "local_material_from": "",
        "local_material_id": "",
        "material_id": "",
        "material_name": os.path.basename(path),
        "material_url": "",
        "matting": {"custom_matting_id": "", "enable_matting_stroke": False, "expansion": 0, "feather": 0, "flag": 0, "has_use_quick_brush": False, "has_use_quick_eraser": False, "interactiveTime": [], "path": "", "reverse": False, "strokes": []},
        "media_path": "",
        "multi_camera_info": None,
        "object_locked": None,
        "origin_material_id": "",
        "path": str(path).replace('\\', '/'),
        "picture_from": "none",
        "picture_set_category_id": "",
        "picture_set_category_name": "",
        "request_id": "",
        "reverse_intensifies_path": "",
        "reverse_path": "",
        "smart_match_info": None,
        "smart_motion": None,
        "source": 0,
        "source_platform": 0,
        "stable": {"matrix_path": "", "stable_level": 0, "time_range": {"duration": 0, "start": 0}},
        "team_id": "",
        "type": type_val,
        "video_algorithm": {"ai_background_configs": [], "ai_expression_driven": None, "ai_in_painting_config": [], "ai_motion_driven": None, "aigc_generate": None, "algorithms": [], "complement_frame_config": None, "deflicker": None, "gameplay_configs": [], "image_interpretation": None, "motion_blur_config": None, "mouth_shape_driver": None, "noise_reduction": None, "path": "", "quality_enhance": None, "smart_complement_frame": None, "story_video_modify_video_config": {"is_overwrite_last_video": False, "task_id": "", "tracker_task_id": ""}, "super_resolution": None, "time_range": {"duration": duration_us, "start": 0}},
        "width": width
    }

def _make_audio_material(mat_id, path, duration_us):
    """CapCut audio material 엔트리 생성"""
    return {
        "app_id": 0,
        "category_id": "",
        "category_name": "local",
        "check_flag": 1,
        "duration": duration_us,
        "effect_id": "",
        "formula_id": "",
        "id": mat_id,
        "intensifies_path": "",
        "is_ugc": False,
        "local_material_id": "",
        "music_id": "",
        "name": os.path.basename(path),
        # [mac] CapCut Mac 은 Unix 경로(/Users/...) 를 그대로 받고, Windows 는 백슬래시 형식 선호.
        #       이전: 무조건 '/' → '\\' 변환 (Windows 경로 형식). Mac 에서 잘못된 경로가 됨.
        "path": (path if sys.platform == 'darwin' else path.replace('/', '\\')),
        "query": "",
        "request_id": "",
        "resource_id": "",
        "source_from": "",
        "source_platform": 0,
        "team_id": "",
        "tone_category_id": "",
        "tone_category_name": "",
        "tone_platform": "tts",
        "tone_speaker": "",
        "tone_type": "",
        "type": "extract_music",
        "wave_points": []
    }


# 11종 애니메이션 목록
_ANIM_TYPES = [
    'zoom_in', 'zoom_out',                           # 기본 줌
    'pan_left', 'pan_right', 'pan_up', 'pan_down',   # 기본 팬
    'kenburns_top_left', 'kenburns_bottom_right',     # 켄번즈 (코너 줌)
    'kenburns_center_deep',                           # 켄번즈 (중앙 깊은 줌)
    'zoom_in_pan_left', 'zoom_in_pan_right',          # 줌+팬 조합
]


def _get_anim_params(anim_type):
    """애니메이션 타입별 파라미터 반환 (공백 없도록 scale/pos 안전 범위)"""
    params = {
        'zoom_in':             (1.0,  1.15, 0.0,   0.0,   0.0,   0.0),
        'zoom_out':            (1.15, 1.0,  0.0,   0.0,   0.0,   0.0),
        'pan_left':            (1.1,  1.1,  0.05,  -0.05, 0.0,   0.0),
        'pan_right':           (1.1,  1.1,  -0.05, 0.05,  0.0,   0.0),
        'pan_up':              (1.1,  1.1,  0.0,   0.0,   0.05,  -0.05),
        'pan_down':            (1.1,  1.1,  0.0,   0.0,   -0.05, 0.05),
        'kenburns_top_left':   (1.0,  1.2,  0.0,   -0.03, 0.0,   -0.03),
        'kenburns_bottom_right':(1.0, 1.2,  0.0,   0.03,  0.0,   0.03),
        'kenburns_center_deep':(1.0,  1.25, 0.0,   0.0,   0.0,   0.0),
        'zoom_in_pan_left':    (1.02, 1.18, 0.01,  -0.03, 0.0,   0.0),
        'zoom_in_pan_right':   (1.02, 1.18, -0.01, 0.03,  0.0,   0.0),
    }
    return params.get(anim_type, params['zoom_in'])


def _random_keyframe_animation(anim_id, duration_us):
    """이미지용 랜덤 줌/팬 애니메이션 material 생성 (CapCut v13 native 형식)"""
    # CapCut의 material_animations 항목은 'in', 'loop', 'out' 중 하나의 type을 갖는다
    # 이미지에는 'loop' 타입의 pan/zoom 애니메이션이 가장 자연스럽게 적용됨
    anim_type = random.choice(['zoom_in', 'zoom_out', 'pan_left', 'pan_right', 'kenburns_top_left', 'kenburns_bottom_right'])
    # CapCut 네이티브 탑재 애니메이션 ID 매핑 (v13 기준)
    native_anim_ids = {
        'zoom_in':              '3a31e576-f4df-4f03-8a10-12d6fd56e7f3',
        'zoom_out':             'f2342847-cd1f-4db0-baa7-0f0e8dcc7f02',
        'pan_left':             'b5e5e1f6-0e94-4e90-961e-dfdf85be4f24',
        'pan_right':            'b5e5e1f6-0e94-4e90-961e-dfdf85be4f25',
        'kenburns_top_left':    '3a31e576-f4df-4f03-8a10-12d6fd56e7f4',
        'kenburns_bottom_right':'3a31e576-f4df-4f03-8a10-12d6fd56e7f5',
    }
    return {
        "id": anim_id,
        "type": "material_animation",
        "multi_language_current": "none",
        "animations": [
            {
                "anim_adjust_params": None,
                "category_id": "",
                "category_name": "",
                "duration": duration_us,
                "id": native_anim_ids.get(anim_type, native_anim_ids['zoom_in']),
                "is_combine_animate": False,
                "material_id": "",
                "name": anim_type,
                "panel": "in",
                "platform": "all",
                "property_depth_infos": [],
                "request_id": "",
                "resource_id": native_anim_ids.get(anim_type, native_anim_ids['zoom_in']),
                "start": 0,
                "type": "in"
            }
        ]
    }


def _make_zoom_keyframes(duration_us):
    """이미지에 줌/팬 효과를 주는 키프레임 배열 생성 (CapCut v13 네이티브 형식)"""
    anim_type = random.choice(_ANIM_TYPES)
    ss, es, sx, ex, sy, ey = _get_anim_params(anim_type)

    def _kf(t, v):
        return {
            "curveType": "Line",
            "graphID": "",
            "id": _new_id(),
            "left_control": {"x": 0.0, "y": 0.0},
            "right_control": {"x": 0.0, "y": 0.0},
            "time_offset": t,
            "values": [v]
        }

    result = [
        {
            "id": _new_id(),
            "keyframe_list": [_kf(0, ss), _kf(duration_us, es)],
            "material_id": "",
            "property_type": "KFTypeScaleX",
            "title": "scale_x",
            "total_bezier_length": 0
        },
        {
            "id": _new_id(),
            "keyframe_list": [_kf(0, ss), _kf(duration_us, es)],
            "material_id": "",
            "property_type": "KFTypeScaleY",
            "title": "scale_y",
            "total_bezier_length": 0
        },
    ]
    # Pan X 키프레임 (팬 효과가 있는 경우만)
    if sx != ex:
        result.append({
            "id": _new_id(),
            "keyframe_list": [_kf(0, sx), _kf(duration_us, ex)],
            "material_id": "",
            "property_type": "KFTypePositionX",
            "title": "position_x",
            "total_bezier_length": 0
        })
    # Pan Y 키프레임 (팬 효과가 있는 경우만)
    if sy != ey:
        result.append({
            "id": _new_id(),
            "keyframe_list": [_kf(0, sy), _kf(duration_us, ey)],
            "material_id": "",
            "property_type": "KFTypePositionY",
            "title": "position_y",
            "total_bezier_length": 0
        })
    return result




def _make_text_material(mat_id, text, is_shorts=False):
    """CapCut 8.x 자막 material - 실제 CapCut이 생성하는 포맷으로 생성
    is_shorts=True: 숏폼 전용 설정 (폰트 크기 크게, 좁은 폭)
    """
    n = len(text)
    # 숏폼: 폰트 크게(9.0), line_max_width 좁게(0.6) → 중앙에 큰 자막
    # 롱폼: 기본값(7.0, 0.82)
    _font_size = 9.0 if is_shorts else 7.0
    _line_max_width = 0.6 if is_shorts else 0.82

    # CapCut 8.x content 포맷: fill/solid/color 배열 사용 (fill_color 문자열 X)
    fill_obj = {
        "alpha": 1.0,
        "content": {
            "render_type": "solid",
            "solid": {"alpha": 1.0, "color": [1.0, 1.0, 1.0]}  # 흰색
        }
    }
    style = {
        "fill": fill_obj,
        "font": {"id": "", "path": ""},
        "range": [0, n],
        "size": _font_size
    }
    base_content_obj = {"styles": [style], "text": text}
    style_with_letter = dict(style, useLetterColor=True)
    content_obj = {"styles": [style_with_letter], "text": text}

    return {
        "add_type": 1,             # CapCut 실제 값
        "alignment": 1,            # center
        "background_alpha": 1.0,
        "background_color": "#000000",
        "background_fill": "",
        "background_height": 0.28,
        "background_horizontal_offset": 0.0,
        "background_round_radius": 0.4,
        "background_style": 1,     # 1 = 둥근 박스 배경 (CapCut 실제 값)
        "background_vertical_offset": 0.0,
        "background_width": 0.28,
        "base_content": json.dumps(base_content_obj, ensure_ascii=False),
        "bold_width": 0.0,
        "border_alpha": 1.0,
        "border_color": "",
        "border_mode": 0,
        "border_width": 0.08,
        "caption_template_info": {
            "category_id": "", "category_name": "", "effect_id": "",
            "is_new": False, "path": "", "request_id": "", "resource_id": "",
            "resource_name": "", "source_platform": 0, "third_resource_id": ""
        },
        "check_flag": 23,          # CapCut 8.x 실제 값 (7이 아님)
        "combo_info": {"text_templates": []},
        "content": json.dumps(content_obj, ensure_ascii=False),
        "current_words": {"end_time": [], "start_time": [], "text": []},
        "cutoff_postfix": "",
        "enable_path_typesetting": False,
        "fixed_height": -1.0,
        "fixed_width": -1.0,
        "font_category_id": "",
        "font_category_name": "",
        "font_id": "",
        "font_name": "",
        "font_path": "",
        "font_resource_id": "",
        "font_size": _font_size,
        "font_source_platform": 0,
        "font_team_id": "",
        "font_third_resource_id": "",
        "font_title": "none",
        "font_url": "",
        "fonts": [],
        "force_apply_line_max_width": False,
        "global_alpha": 1.0,
        "group_id": "",
        "has_shadow": False,
        "id": mat_id,
        "initial_scale": 1.0,
        "inner_padding": -1.0,
        "is_batch_replace": False,
        "is_lyric_effect": False,
        "is_rich_text": False,
        "is_words_linear": False,
        "italic_degree": 0,
        "ktv_color": "",
        "language": "ko-KR",
        "layer_weight": 1,
        "letter_spacing": 0.0,
        "line_feed": 1,
        "line_max_width": _line_max_width,
        "line_spacing": 0.02,
        "lyric_group_id": "",
        "lyrics_template": {
            "category_id": "", "category_name": "", "effect_id": "",
            "panel": "", "path": "", "request_id": "",
            "resource_id": "", "resource_name": ""
        },
        "multi_language_current": "none",
        "name": "",
        "offset_on_path": 0.0,
        "oneline_cutoff": False,
        "operation_type": 0,
        "original_size": [],
        "preset_category": "",
        "preset_category_id": "",
        "preset_has_set_alignment": False,
        "preset_id": "",
        "preset_index": 0,
        "preset_name": "",
        "punc_model": "",
        "recognize_model": "",
        "recognize_task_id": "",
        "recognize_text": text,
        "recognize_type": 0,
        "relevance_segment": [],
        "shadow_alpha": 0.9,
        "shadow_angle": -45.0,
        "shadow_color": "",
        "shadow_distance": 5.0,
        "shadow_point": {"x": 0.6363961030678928, "y": -0.6363961030678928},
        "shadow_smoothing": 0.45,
        "shadow_thickness_projection_angle": 0.0,
        "shadow_thickness_projection_distance": 0.0,
        "shadow_thickness_projection_enable": False,
        "shape_clip_x": False,
        "shape_clip_y": False,
        "single_char_bg_alpha": 1.0,
        "single_char_bg_color": "",
        "single_char_bg_enable": False,
        "single_char_bg_height": 0.0,
        "single_char_bg_horizontal_offset": 0.0,
        "single_char_bg_round_radius": 0.3,
        "single_char_bg_vertical_offset": 0.0,
        "single_char_bg_width": 0.0,
        "source_from": "",
        "ssml_content": "",
        "style_name": "",
        "sub_template_id": -1,
        "sub_type": 0,
        "subtitle_keywords": {"range": []},
        "subtitle_keywords_config": None,
        "subtitle_template_original_fontsize": 0.0,
        "text_alpha": 1.0,
        "text_color": "#ffffff",
        "text_curve": None,
        "text_exceeds_path_process_type": 0,
        "text_loop_on_path": False,
        "text_preset_resource_id": "",
        "text_size": 30,
        "text_to_audio_ids": [],
        "text_typesetting_path_index": 0,
        "text_typesetting_paths": None,
        "text_typesetting_paths_file": "",
        "translate_original_text": "",
        "tts_auto_update": False,
        "type": "subtitle",        # CapCut 8.x 실제 값 ("text" 아님!)
        "typesetting": 0,
        "underline": False,
        "underline_offset": 0.22,
        "underline_width": 0.05,
        "use_effect_default_color": True,
        "words": {"end_time": [], "start_time": [], "text": []}
    }

    # content: JSON-encoded 스타일 문자열 (CapCut 보유 형식)
    content_obj = {
        "styles": [{
            "bold": False,
            "italic": False,
            "text": text,
            "font": {"id": "", "title": ""},
            "size": 9,
            "range": [0, len(text)],
            "fill_color": "FFFFFFFF"
        }],
        "alignment": 1  # 1 = center
    }
    return {
        "add_type": 0,
        "alignment": 1,
        "background_alpha": 1.0,
        "background_color": "",
        "background_height": 0.14,
        "background_horizontal_offset": 0.0,
        "background_round_radius": 0,
        "background_style": 0,          # 0 = 자막 배경 없음
        "background_vertical_offset": 0.0,
        "background_width": 0.82,
        "bold_width": 0.0,
        "border_alpha": 1.0,
        "border_color": "",
        "border_width": 0.08,
        "content": json.dumps(content_obj, ensure_ascii=False),
        "fixed_height": -1.0,
        "fixed_width": -1.0,
        "font_category_id": "",
        "font_category_name": "",
        "font_id": "",
        "font_name": "",
        "font_path": "",
        "font_resource_id": "",
        "font_size": 15.0,
        "font_source_platform": 0,
        "font_team_id": "",
        "font_title": "Default",
        "font_url": "",
        "force_apply_line_max_width": False,
        "global_alpha": 1.0,
        "group_id": "",
        "has_shadow": False,
        "id": mat_id,
        "inner_padding": -1.0,
        "is_rich_text": False,
        "italic_degree": 0,
        "ktv_color": "",
        "language": "",
        "layer_weight": 1,
        "letter_spacing": 0.0,
        "line_feed": 1,
        "line_max_width": 0.82,
        "line_spacing": 0.02,
        "name": "",
        "original_size": [],
        "preset_id": "",
        "recognition_id": "",
        "recognition_type": 0,
        "relevance_segment": [],
        "shadow_alpha": 0.9,
        "shadow_angle": -45.0,
        "shadow_color": "",
        "shadow_distance": 0.0,
        "shadow_point": {"x": 0.6214396, "y": -0.7851855},
        "shadow_smoothing": 1.0,
        "shape_clip_x": False,
        "shape_clip_y": False,
        "style_name": "",
        "sub_type": 0,
        "subtitle_keywords": None,
        "subtitle_template_original_fontsize": 0.0,
        "text_alpha": 1.0,
        "text_color": "#FFFFFF",
        "text_curve": None,
        "text_preset_resource_id": "",
        "text_size": 30,
        "text_to_audio_ids": [],
        "tts_auto_update": False,
        "type": "text",
        "typesetting": 0,
        "underline": False,
        "underline_offset": 0.22,
        "underline_width": 0.05,
        "use_effect_default_color": True,
        "words": {"end_time": [], "start_time": [], "text": []}
    }


def _make_text_segment(mat_id, target_start, duration, y_pos=None, is_shorts=False):
    """자막 segment (CapCut 8.x 실제 포맷 기반).
    is_shorts=True  → y_pos=0.0 (화면 중앙, 숏폼 기본 위치)
    is_shorts=False → y_pos=-0.73 (화면 하단, 롱폼 기본 위치)
    """
    if y_pos is None:
        y_pos = 0.0 if is_shorts else -0.73
    return {
        "caption_info": None,
        "cartoon": False,
        "clip": {
            "alpha": 1.0,
            "flip": {"horizontal": False, "vertical": False},
            "rotation": 0.0,
            "scale": {"x": 1.0, "y": 1.0},
            "transform": {"x": 0.0, "y": y_pos}
        },
        "color_correct_alg_result": "",
        "common_keyframes": [],
        "desc": "",
        "digital_human_template_group_id": "",
        "enable_adjust": False,        # CapCut 실제값 False
        "enable_adjust_mask": False,
        "enable_color_correct_adjust": False,
        "enable_color_curves": True,
        "enable_color_match_adjust": False,
        "enable_color_wheels": True,
        "enable_hsl": False,
        "enable_hsl_curves": True,
        "enable_lut": False,           # CapCut 실제값 False
        "enable_mask_shadow": False,   # CapCut 8.x 실제 필드
        "enable_mask_stroke": False,   # CapCut 8.x 실제 필드
        "enable_smart_color_adjust": False,
        "enable_video_mask": True,
        "extra_material_refs": [],
        "group_id": "",
        "hdr_settings": None,          # CapCut 실제값 null
        "id": _new_id(),
        "intensifies_audio": False,
        "is_loop": False,
        "is_placeholder": False,
        "is_tone_modify": False,
        "keyframe_refs": [],
        "last_nonzero_volume": 1.0,
        "lyric_keyframes": None,
        "material_id": mat_id,
        "raw_segment_id": "",
        "render_index": 14000,         # CapCut 실제값 14000
        "render_timerange": {"duration": 0, "start": 0},  # CapCut 실제값
        "responsive_layout": {
            "enable": False,
            "horizontal_pos_layout": 0,
            "size_layout": 0,
            "target_follow": "",
            "vertical_pos_layout": 0
        },
        "reverse": False,
        "source": "segmentsourcenormal",
        "source_timerange": None,      # CapCut 실제값 null
        "speed": 1.0,
        "state": 0,
        "target_timerange": {"duration": duration, "start": target_start},
        "template_id": "",
        "template_scene": "default",   # CapCut 실제값 "default"
        "track_attribute": 0,
        "track_render_index": 0,
        "uniform_scale": {"on": True, "value": 1.0},
        "visible": True,
        "volume": 1.0
    }

    return {
        "caption_info": None,
        "cartoon": False,
        "clip": {
            "alpha": 1.0,
            "flip": {"horizontal": False, "vertical": False},
            "rotation": 0.0,
            "scale": {"x": 1.0, "y": 1.0},
            "transform": {"x": 0.0, "y": y_pos}
        },
        "color_correct_alg_result": "",
        "common_keyframes": [],
        "desc": "",
        "digital_human_template_group_id": "",
        "enable_adjust": True,
        "enable_adjust_mask": False,
        "enable_color_correct_adjust": False,
        "enable_color_curves": True,
        "enable_color_match_adjust": False,
        "enable_color_wheels": True,
        "enable_hsl": False,
        "enable_hsl_curves": True,
        "enable_lut": True,
        "enable_smart_color_adjust": False,
        "enable_video_mask": True,
        "extra_material_refs": [],
        "group_id": "",
        "hdr_settings": {"intensity": 1.0, "mode": 1, "nits": 1000},
        "id": _new_id(),
        "intensifies_audio": False,
        "is_loop": False,
        "is_placeholder": False,
        "is_tone_modify": False,
        "keyframe_refs": [],
        "last_nonzero_volume": 1.0,
        "lyric_keyframes": None,
        "material_id": mat_id,
        "raw_segment_id": "",
        "render_index": 0,
        "render_timerange": {"duration": duration, "start": 0},
        "responsive_layout": {
            "enable": False,
            "horizontal_pos_layout": 0,
            "size_layout": 0,
            "target_follow": "",
            "vertical_pos_layout": 0
        },
        "reverse": False,
        "source": "segmentsourcenormal",
        "source_timerange": {"start": 0, "duration": duration},
        "speed": 1.0,
        "state": 0,
        "target_timerange": {"duration": duration, "start": target_start},
        "template_id": "",
        "template_scene": "",
        "track_attribute": 0,
        "track_render_index": 0,
        "uniform_scale": {"on": True, "value": 1.0},
        "visible": True,
        "volume": 1.0
    }


def _make_segment(material_id, target_start, duration, source_duration, extra_refs=None, render_index=0, is_image=False, keyframes=None):
    """CapCut segment 트랙조각 (V13 Clone)"""
    return {
        "caption_info": None, 
        "cartoon": False, 
        "clip": {"alpha": 1.0, "flip": {"horizontal": False, "vertical": False}, "rotation": 0.0, "scale": {"x": 1.0, "y": 1.0}, "transform": {"x": 0.0, "y": 0.0}}, 
        "color_correct_alg_result": "", 
        "common_keyframes": keyframes or [], 
        "desc": "", 
        "digital_human_template_group_id": "", 
        "enable_adjust": True, 
        "enable_adjust_mask": False, 
        "enable_color_correct_adjust": False, 
        "enable_color_curves": True, 
        "enable_color_match_adjust": False, 
        "enable_color_wheels": True, 
        "enable_hsl": False, 
        "enable_hsl_curves": True, 
        "enable_lut": True, 
        "enable_smart_color_adjust": False, 
        "enable_video_mask": True, 
        "extra_material_refs": extra_refs or [], 
        "group_id": "", 
        "hdr_settings": {"intensity": 1.0, "mode": 1, "nits": 1000}, 
        "id": _new_id(), 
        "intensifies_audio": False, 
        "is_loop": False, 
        "is_placeholder": False, 
        "is_tone_modify": False, 
        "keyframe_refs": [], 
        "last_nonzero_volume": 1.0, 
        "lyric_keyframes": None, 
        "material_id": material_id, 
        "raw_segment_id": "", 
        "render_index": render_index, 
        "render_timerange": {"duration": duration, "start": 0}, 
        "responsive_layout": {"enable": False, "horizontal_pos_layout": 0, "size_layout": 0, "target_follow": "", "vertical_pos_layout": 0}, 
        "reverse": False, 
        "source": "segmentsourcenormal", 
        "source_timerange": {"duration": source_duration, "start": 0}, 
        "speed": 1.0, 
        "state": 0, 
        "target_timerange": {"duration": duration, "start": target_start}, 
        "template_id": "", 
        "template_scene": "default", 
        "track_attribute": 0, 
        "track_render_index": 0, 
        "uniform_scale": {"on": True, "value": 1.0}, 
        "visible": True, 
        "volume": 1.0
    }

def _build_draft_content(video_mats, audio_mats, video_segs, audio_segs, canvas_mats, speed_mats, anim_mats, total_duration, text_mats=None, text_segs=None):
    """최종 draft_content.json 객체 조립"""
    tracks = []

    # Video track
    if video_segs:
        tracks.append({
            "attribute": 0,
            "flag": 0,
            "id": _new_id(),
            "is_default_name": True,
            "name": "",
            "segments": video_segs,
            "type": "video"
        })

    # Audio track
    if audio_segs:
        tracks.append({
            "attribute": 0,
            "flag": 0,
            "id": _new_id(),
            "is_default_name": True,
            "name": "",
            "segments": audio_segs,
            "type": "audio"
        })

    # Text (subtitle) track
    if text_segs:
        tracks.append({
            "attribute": 0,
            "flag": 0,
            "id": _new_id(),
            "is_default_name": True,
            "name": "",
            "segments": text_segs,
            "type": "text"
        })

    # materials 빈 배열 기본값
    materials = {
        "ai_translates": [],
        "audio_balances": [],
        "audio_effects": [],
        "audio_fades": [],
        "audio_track_indexes": [],
        "audios": audio_mats,
        "beats": [],
        "canvases": canvas_mats,
        "chromas": [],
        "color_curves": [],
        "digital_humans": [],
        "drafts": [],
        "effects": [],
        "flowers": [],
        "green_screens": [],
        "handwrites": [],
        "hsl": [],
        "images": [],
        "log_color_wheels": [],
        "loudnesses": [],
        "manual_deformations": [],
        "material_animations": anim_mats,
        "material_colors": [],
        "multi_language_refs": [],
        "placeholder_infos": [],
        "placeholders": [],
        "plugin_effects": [],
        "primary_color_wheels": [],
        "realtime_denoises": [],
        "shapes": [],
        "smart_crops": [],
        "smart_relights": [],
        "sound_channel_mappings": [],
        "speeds": speed_mats,
        "stickers": [],
        "tail_leaders": [],
        "text_templates": [],
        "texts": text_mats or [],
        "time_marks": [],
        "transitions": [],
        "video_effects": [],
        "video_trackings": [],
        "videos": video_mats,
        "vocal_beautifys": [],
        "vocal_separations": []
    }

    _draft_ver, _new_ver, _app_ver, _ = _detect_capcut_version()

    return {
        "canvas_config": {"height": 1920, "ratio": "original", "width": 1080},
        "color_space": 0,
        "config": {"adjust_max_index": 1, "attachment_info": [], "combination_max_index": 1, "export_range": None, "extract_audio_last_index": 1, "lyrics_recognition_id": "", "lyrics_sync": True, "lyrics_taskinfo": [], "maintrack_adsorb": True, "material_save_mode": 0, "original_sound_last_index": 1, "record_audio_last_index": 1, "sticker_max_index": 1, "subtitle_keywords_config": None, "subtitle_recognition_id": "", "subtitle_sync": True, "subtitle_taskinfo": [], "system_font_list": [], "text_template_tab": 0, "video_mute": False, "zoom_info_params": None},
        "cover": "",
        "create_time": 0,
        "duration": total_duration,
        "extra_info": "",
        "fps": 30.0,
        "free_render_index_mode_on": False,
        "group_container": None,
        "id": _new_id(),
        "keyframe_graph_list": [],
        # [mac] os 필드: CapCut Mac 은 'mac' 표기 draft 만 정상 로드 (windows 표기는 무시 또는 빈 트랙으로 열림)
        "last_modified_platform": {"app_id": 359289, "app_source": "cc", "app_version": _app_ver, "device_id": "", "hard_disk_id": "", "mac_address": "", "os": ('mac' if sys.platform == 'darwin' else 'windows'), "os_version": ""},
        "materials": materials,
        "mutable_config": None,
        "name": "",
        "new_version": _new_ver,
        "platform": {"app_id": 359289, "app_source": "cc", "app_version": _app_ver, "device_id": "", "hard_disk_id": "", "mac_address": "", "os": ('mac' if sys.platform == 'darwin' else 'windows'), "os_version": ""},
        "render_index_track_mode_on": False,
        "retouch_cover": None,
        "source": "default",
        "static_cover_image_path": "",
        "tracks": tracks,
        "update_time": 0,
        "version": _draft_ver,
        "draft_type": "video",
        "is_drop_frame_timecode": False,
        "path": "",
        "uneven_animation_template_info": {
            "composition": "",
            "content": "",
            "order": "",
            "sub_template_info_list": []
        },
        "lyrics_effects": [],
        "relationships": [],
        "function_assistant_info": {
            "audio_noise_segid_list": [],
            "auto_adjust": False,
            "auto_adjust_fixed": False
        },
        "smart_ads_info": {
            "draft_url": "",
            "page_from": "",
            "routine": ""
        },
        "keyframes": {
            "adjusts": [],
            "audios": [],
            "effects": [],
            "filters": [],
            "handwrites": [],
            "stickers": [],
            "texts": [],
            "videos": []
        }
    }
