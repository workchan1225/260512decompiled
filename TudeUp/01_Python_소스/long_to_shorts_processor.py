import os
import time
import uuid
import json
import subprocess
from pathlib import Path

# [v7.4.8] edu_shorts와 동일한 chunk 최소 노출시간 - 0.5초 미만 chunk 는 인접 chunk 와 병합.
MIN_CHUNK_DUR = 0.5


def get_ffmpeg_path():
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except:
        return 'ffmpeg'


# [v4.7.2] Gemini Pass 2 응답 JSON 복구 - 응답이 토큰 한도로 잘리거나 escape 깨진 경우
# 마지막 완전한 utterance 까지 잘라서 파싱 시도. edu_shorts 와 동일한 방어 패턴.
def _parse_utterances_with_repair(text: str):
    """Gemini Pass 2 응답 텍스트 → (utterances, words) 튜플.
    1차 json.loads 실패 시 마지막 완전한 } 위치까지 잘라서 재시도.
    [v4.7.7] words 도 함께 추출 - chunk 단위 DP 정렬용. words 없으면 [] 반환.
    """
    text = (text or '').strip()
    if not text:
        return [], []
    # 코드펜스 제거 (response_mime_type=json 이라도 가끔 ``` 붙임)
    if text.startswith('```'):
        text = text.replace('```json', '').replace('```', '').strip()
    # 1차 시도
    try:
        data = json.loads(text)
        # [bugfix] Gemini 가 가끔 top-level JSON 을 list 로 반환 (예: [{...}, {...}]).
        #   기존 코드가 .get() 무조건 호출 → AttributeError → outer try 가 Pass 2 통째 실패로 처리 →
        #   multi-segment 모드에서 해당 후보 결과 누락 (사용자 사고: 3개 선택했는데 2개만 추출).
        # 방어: dict 면 정상 키 접근, list 면 utterances 자체로 간주, 그 외엔 빈 결과.
        if isinstance(data, dict):
            return (data.get('utterances') or []), (data.get('words') or [])
        if isinstance(data, list):
            _lsp_log('Pass 2 응답이 dict 가 아닌 list - utterances 배열로 간주 (words 없음)')
            return data, []
        return [], []
    except json.JSONDecodeError as je:
        _lsp_log(f'Pass 2 JSON 1차 파싱 실패: {je} - 복구 시도')

    # 2차 복구: utterances/words 각 배열을 독립적으로 마지막 완전한 객체까지 잘라서 파싱.
    # 응답이 토큰 한도로 어디서 잘렸는지에 따라 한쪽만 살릴 수도 있음.
    def _extract_array(key):
        try:
            k_pos = text.find(f'"{key}"')
            if k_pos < 0:
                return []
            arr_start = text.find('[', k_pos)
            if arr_start < 0:
                return []
            # 같은 깊이의 닫는 ] 찾기 (없으면 잘린 것 → 마지막 완전 객체로 복구)
            depth = 0
            in_str = False
            esc = False
            arr_end = -1
            for i in range(arr_start, len(text)):
                ch = text[i]
                if esc:
                    esc = False
                    continue
                if ch == '\\':
                    esc = True
                    continue
                if ch == '"':
                    in_str = not in_str
                    continue
                if in_str:
                    continue
                if ch == '[':
                    depth += 1
                elif ch == ']':
                    depth -= 1
                    if depth == 0:
                        arr_end = i
                        break
            if arr_end >= 0:
                return json.loads(text[arr_start:arr_end+1])
            # 잘렸음 - 마지막 완전한 } 까지 자르고 닫음
            last_complete = -1
            for i in range(len(text) - 1, arr_start, -1):
                if text[i] == '}':
                    rest = text[i+1:].strip()
                    if not rest or rest.startswith(',') or rest.startswith(']') or rest.startswith('}'):
                        last_complete = i
                        break
            if last_complete < 0:
                return []
            repaired = text[arr_start:last_complete+1] + ']'
            return json.loads(repaired)
        except Exception:
            return []

    utts = _extract_array('utterances')
    words = _extract_array('words')
    if utts:
        _lsp_log(f'Pass 2 JSON 복구 성공 - utterances {len(utts)}개, words {len(words)}개 살림')
    return utts, words


# [v4.7.7] chunk text ↔ word timeline DP 글로벌 정렬.
# 이전: chunk weight 비율 분배 → 발화 안에서 chunk 경계가 음성 경계와 어긋남.
# 변경: Gemini 가 준 어절별 timestamp 를 활용해 chunk 텍스트와 어절 시퀀스를 DP 정렬 →
#       각 chunk 가 차지하는 어절 범위의 실제 timestamp 사용.
# 폴백: words 부족/품질 미달 시 None 반환 → 호출부에서 weight 분배로 폴백.
def _align_chunks_to_words(chunks_text, all_words, u_start, u_end):
    """DP 정렬: chunks (텍스트만) ↔ words (텍스트 + timing).

    chunks_text: list[str]   - 한 발화의 chunk 텍스트들 (순서대로)
    all_words: list[dict]    - 전체 words [{text, start, duration}, ...]
    u_start, u_end: float    - 발화의 클립-상대 시간 범위 (offset 적용 전 raw)

    반환: list[(chunk_text, start_sec, end_sec)] 또는 None (정렬 실패 시).
    시간은 입력 words 와 같은 좌표계 (점프컷/오프셋 적용 전).
    """
    import re

    if not chunks_text or not all_words:
        return None

    # 발화 범위 안의 words 만 필터.
    # [v4.7.7-rev2] tolerance 0.4 → 0.1 - 0.4 가 너무 넓어서 인접 발화 단어가 leak 됨.
    # Gemini 의 utterance/word timestamp 오차 흡수에는 0.1 도 충분.
    # 그래도 leak 되는 케이스는 DP 의 leading/trailing skip 으로 안전하게 무시.
    tol = 0.1
    words = []
    for w in all_words:
        if not isinstance(w, dict):
            continue
        try:
            ws = float(w.get('start', -1))
            wd = float(w.get('duration', 0))
        except (TypeError, ValueError):
            continue
        if ws < 0 or wd <= 0:
            continue
        if (u_start - tol) <= ws <= (u_end + tol):
            words.append((str(w.get('text', '')), ws, wd))

    n = len(chunks_text)
    m = len(words)
    if m < n:
        # 어절 수가 chunk 수보다 적으면 1:N 매핑 불가능 → 폴백
        return None

    # 정규화: 공백/구두점 제거 후 비교
    _PUNCT = re.compile(r'[\s\.,!?\'"…\-:;()\[\]\{\}「」『』·]+')
    def _norm(s):
        return _PUNCT.sub('', str(s).strip().lower())

    chunk_norm = [_norm(c) for c in chunks_text]
    word_norm = [_norm(w[0]) for w in words]

    # 빈 chunk/word 가 있으면 정렬 불안정 → 폴백
    if any(not c for c in chunk_norm) or any(not w for w in word_norm):
        return None

    # Levenshtein 편집거리 (짧은 한국어 문자열용 단순 구현)
    def _edit(a, b):
        if a == b:
            return 0
        la, lb = len(a), len(b)
        if not la:
            return lb
        if not lb:
            return la
        prev = list(range(lb + 1))
        for i in range(1, la + 1):
            cur = [i] + [0] * lb
            ai = a[i - 1]
            for j in range(1, lb + 1):
                cost = 0 if ai == b[j - 1] else 1
                cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            prev = cur
        return prev[lb]

    # DP[i][j] = 첫 i개 chunk 를 j-1 번째 word 까지 사용해 정렬한 최소 (정규화된) 비용.
    # 전이: chunk i-1 이 word[k..j-1] 를 흡수, k ∈ [0, j-1] (단, 이전 chunks 가 ≥ i-1 word 사용).
    # 비용: 정규화 편집거리 / max(len(chunk_text), 1)
    # [v4.7.7-rev2] leading skip 허용: dp[0][j] = 0 for all j → chunk 0 이 word k 부터 시작 가능
    #               (앞쪽 leak 단어들을 무료로 건너뜀).
    # [v4.7.7-rev2] trailing skip 허용: 최종 비용 = min(dp[n][j]) for j ∈ [n, m]
    #               (끝쪽 leak 단어들을 무료로 건너뜀).
    INF = float('inf')
    dp = [[INF] * (m + 1) for _ in range(n + 1)]
    back = [[0] * (m + 1) for _ in range(n + 1)]
    # leading skip: 앞에서 0~m 개 word 를 건너뛰어도 비용 0
    for j in range(m + 1):
        dp[0][j] = 0.0

    MAX_WORDS_PER_CHUNK = 30  # chunk 1개가 흡수할 수 있는 최대 어절 수 (폭주 방지)

    for i in range(1, n + 1):
        ctext = chunk_norm[i - 1]
        clen = max(len(ctext), 1)
        for j in range(i, m + 1):  # i 개 chunk 에는 최소 i 개 word 필요
            best = INF
            best_k = i - 1
            k_min = max(i - 1, j - MAX_WORDS_PER_CHUNK)
            for k in range(k_min, j):
                if dp[i - 1][k] >= INF:
                    continue
                concat = ''.join(word_norm[k:j])
                cost = _edit(concat, ctext) / clen
                total = dp[i - 1][k] + cost
                if total < best:
                    best = total
                    best_k = k
            dp[i][j] = best
            back[i][j] = best_k

    # trailing skip: dp[n][n..m] 중 최소값을 최종 비용으로. 뒤쪽 leak 무료 무시.
    final_j = n
    final_cost = INF
    for j in range(n, m + 1):
        if dp[n][j] < final_cost:
            final_cost = dp[n][j]
            final_j = j
    if final_cost >= INF:
        return None

    avg_cost = final_cost / n
    # 평균 chunk 당 정규화 편집거리 0.5 이상이면 정렬 신뢰 못함 → 폴백.
    # 0.5 = 절반 이상의 글자가 다름 (텍스트 mismatch 심각).
    if avg_cost > 0.5:
        # [v4.7.7] 폴백 진단 로그 - chunk 텍스트와 words 텍스트를 같이 남겨서
        # mismatch 원인 추적 가능하게 함 (Gemini 누락? 표기차? 범위어긋남?).
        _chunk_dump = ' | '.join(f'[{i}]"{t}"' for i, t in enumerate(chunks_text))
        _word_dump = ' | '.join(f'[{i}]"{w[0]}"@{w[1]:.2f}' for i, w in enumerate(words))
        _lsp_log(f'DP 정렬 품질 미달 (avg_cost={avg_cost:.3f}, u_range={u_start:.2f}~{u_end:.2f}) → weight 폴백')
        _lsp_log(f'  ↳ chunks ({n}): {_chunk_dump}')
        _lsp_log(f'  ↳ words   ({m}): {_word_dump}')
        return None

    # 역추적 - trailing skip 반영해서 final_j 부터 시작.
    # 끝나면 j 가 leading skip 의 끝 위치 (chunk 0 이 시작한 word 인덱스).
    result = []
    j = final_j
    for i in range(n, 0, -1):
        k = back[i][j]
        # chunk i-1 이 words[k..j-1] 를 흡수
        c_start = words[k][1]                        # 첫 어절의 start
        c_end = words[j - 1][1] + words[j - 1][2]    # 마지막 어절의 end
        if c_end <= c_start:
            return None
        result.append((chunks_text[i - 1], c_start, c_end))
        j = k

    result.reverse()
    skip_lead = j           # chunk 0 시작 전에 건너뛴 leak 단어 수
    skip_trail = m - final_j  # 마지막 chunk 이후 건너뛴 leak 단어 수
    skip_info = f', skip_lead={skip_lead}, skip_trail={skip_trail}' if (skip_lead or skip_trail) else ''
    _lsp_log(f'DP 정렬 OK (n={n} chunks ↔ m={m} words, avg_cost={avg_cost:.3f}{skip_info})')
    return result


# [v4.7.7-rev3] Gemini 응답 진단 - text 가 비어있을 때 원인 식별 (RECITATION / SAFETY / candidates 등).
# Pass 1 / Pass 2 둘 다에서 사용.
def _diag_response(resp):
    _diag = []
    try:
        _pf = getattr(resp, 'prompt_feedback', None)
        if _pf and getattr(_pf, 'block_reason', None):
            _diag.append(f'block_reason={_pf.block_reason}')
        _c = getattr(resp, 'candidates', None) or []
        if _c:
            _fr = getattr(_c[0], 'finish_reason', None)
            if _fr:
                _diag.append(f'finish_reason={_fr}')
        else:
            _diag.append('candidates=0')
    except Exception:
        pass
    return ', '.join(_diag) if _diag else 'unknown'


# [recitation-retry] finish_reason 직접 추출 - RECITATION 100% 확실 감지용.
# _diag_response 는 string 으로 합쳐 반환하지만 retry 결정은 명확한 enum 비교가 필요.
def _response_finish_reason(resp):
    """Gemini 응답의 finish_reason 을 문자열로 반환. 없으면 빈 문자열."""
    try:
        _c = getattr(resp, 'candidates', None) or []
        if _c:
            _fr = getattr(_c[0], 'finish_reason', None)
            if _fr is not None:
                # enum 일 수도 string 일 수도 있어서 문자열화 후 추출
                _s = str(_fr)
                # "FinishReason.RECITATION" 같은 형식이면 마지막 . 이후만
                if '.' in _s:
                    _s = _s.rsplit('.', 1)[-1]
                return _s.upper()
    except Exception:
        pass
    return ''


def _response_block_reason(resp):
    """입력 단계 block_reason. 빈 문자열이면 차단 없음."""
    try:
        _pf = getattr(resp, 'prompt_feedback', None)
        if _pf:
            _br = getattr(_pf, 'block_reason', None)
            if _br is not None:
                _s = str(_br)
                if '.' in _s:
                    _s = _s.rsplit('.', 1)[-1]
                return _s.upper()
    except Exception:
        pass
    return ''


# [recitation-retry] Pass 2 응답이 RECITATION/실패 인지 종합 판단.
# 반환: (status, reason)
#   status: 'good' | 'recitation' | 'safety' | 'low_coverage' | 'too_few_chunks' | 'empty'
#   reason: 사용자에게 보여줄 한국어 설명 (UI 배지용)
def _pass2_quality_check(resp, utterances, words, audio_dur):
    fr = _response_finish_reason(resp)
    br = _response_block_reason(resp)
    # ① 명시적 RECITATION/SAFETY (Google API 가 enum 으로 알려줌 - 100% 확실)
    if fr == 'RECITATION' or br == 'RECITATION' or br == 'BLOCKED_REASON_RECITATION':
        return ('recitation', '🎵 노래 가사 / 저작권 보호 콘텐츠로 감지되어 받아쓰기가 차단됐습니다')
    if fr == 'SAFETY' or br == 'SAFETY':
        return ('safety', '⚠️ Gemini 안전 필터에 걸려 받아쓰기가 차단됐습니다')
    # ② 응답 자체가 비어있음 (utterances 0개 또는 words 0개)
    if not utterances:
        return ('empty', f'⚠️ Pass 2 응답이 비어있습니다 (finish_reason={fr or "unknown"})')
    if not words:
        return ('empty', f'⚠️ Pass 2 가 단어별 timestamp 를 못 만들었습니다 (finish_reason={fr or "unknown"})')
    # ③ 휴리스틱 - coverage 너무 낮음 (조용한 RECITATION 의심)
    try:
        last = utterances[-1]
        end = float(last.get('start', 0)) + float(last.get('duration', 0))
        coverage = (end / audio_dur * 100) if audio_dur > 0 else 0.0
    except Exception:
        coverage = 0.0
    if coverage < 40:
        return ('low_coverage', f'⚠️ 자막 커버리지 {coverage:.0f}% — 노래 가사 등으로 후반부 받아쓰기 누락 의심')
    # [recitation-retry-fix] too_few_chunks 휴리스틱 제거 - 발라드 노래는 정상적으로 chunk 가 적음.
    # 정상 노래 (커버리지 80%+ 인데 chunk 가 6개) 도 false positive 로 차단되는 문제 발생.
    # 진짜 RECITATION 차단은 finish_reason / coverage < 40% 두 신호로 충분히 잡힘.
    return ('good', '')


# [v4.7.2] 503/429/UNAVAILABLE fallback - 과부하 시 모델 swap.
# [v7.6.7] Generator 변환 + 5단계 backoff retry.
#   사고: 사용자가 "일시적 과부하" 에러 신고 → pro/flash 둘 다 같은 시점 과부하면 즉시 실패하던 사고.
#   처방: 1차→backup 즉시 swap (기존) + 5초/15초/30초 backoff 로 3번 더 재시도. 합 5회 시도.
#         호출 측은 `result = yield from _gemini_call_with_fallback(...)` 로 받아서 retry 진행 메시지를
#         SSE 로 사용자에게 실시간 노출 (답답함 해소).
def _gemini_call_with_fallback(client, model, contents, config=None):
    """Generator. 진행 메시지 yield + 결과는 return (yield from 의 value).

    시도 시퀀스 (5회):
      1차 즉시 → 1차 모델
      2차 즉시 → backup (pro↔flash swap)
      3차 5초 대기 → 1차
      4차 15초 대기 → backup
      5차 30초 대기 → 1차
    overload 외 에러 (RECITATION/SAFETY 등) 는 즉시 raise (retry 의미 없음).
    """
    import time as _time
    # backup: pro 계열이면 flash, 아니면 pro
    if model in ('gemini-2.5-pro', 'gemini-3.1-pro-preview'):
        backup = 'gemini-2.5-flash'
    else:
        backup = 'gemini-2.5-pro'

    def _build_kwargs(m):
        kw = {'model': m, 'contents': contents}
        if config is not None:
            kw['config'] = config
        return kw

    def _is_overload(err_str):
        return ('503' in err_str or '429' in err_str
                or 'UNAVAILABLE' in err_str or 'RESOURCE_EXHAUSTED' in err_str)

    schedule = [
        (0, model, 1),     # 1차: 즉시
        (0, backup, 2),    # 2차: 즉시 backup
        (5, model, 3),     # 3차: 5초 후
        (15, backup, 4),   # 4차: 15초 후
        (30, model, 5),    # 5차: 30초 후
    ]
    last_err = None
    for wait, m, step in schedule:
        if wait > 0:
            yield {
                'status': 'gemini_retrying',
                'message': f'⏳ Gemini 일시 과부하 — {wait}초 후 재시도 ({step}/5)',
                'retry_step': step,
                'retry_total': 5,
                'wait_sec': wait,
            }
            _time.sleep(wait)
            yield {
                'status': 'gemini_retrying',
                'message': f'🔄 Gemini 재시도 중... ({step}/5, {m})',
                'retry_step': step,
                'retry_total': 5,
            }
        try:
            return client.models.generate_content(**_build_kwargs(m))
        except Exception as e:
            err = str(e)
            last_err = e
            if not _is_overload(err):
                _lsp_log(f'Gemini {step}/5 비-overload 에러 ({m}) → 즉시 raise: {err[:150]}')
                raise
            _lsp_log(f'Gemini {step}/5 overload ({m}): {err[:120]}')

    # 5번 모두 실패
    yield {
        'status': 'gemini_retrying',
        'message': '❌ Gemini 일시 과부하 — 잠시 후 다시 시도해 주세요',
        'retry_step': 5,
        'retry_total': 5,
        'final_failure': True,
    }
    err_tail = (str(last_err)[:120]) if last_err else 'unknown'
    raise Exception(
        f'Gemini 일시 과부하 — 5회 재시도 모두 실패. 잠시 후 다시 시도해 주세요. ({err_tail})'
    )


# [v7.4.8] 진단 로그 - 무음 컷/Gemini 호출/자막 매핑 단계별 기록.
# download_dir 안에 _long_shorts_log.txt 누적 기록 (사용자가 처리 결과 확인 가능).
_LSP_LOG_PATH = None  # process_video_generator 시작 시 세팅됨

def _lsp_log(msg):
    """롱폼→숏폼 파이프라인 진단 로그. 파일 + stdout 양쪽에 기록."""
    from datetime import datetime
    ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    line = f'[{ts}] [LongToShorts] {msg}'
    print(line)
    if _LSP_LOG_PATH:
        try:
            with open(_LSP_LOG_PATH, 'a', encoding='utf-8') as f:
                f.write(line + '\n')
        except Exception:
            pass


# [v7.4.8] 영상 총 길이 probe - ffmpeg -i 의 stderr 에서 Duration: HH:MM:SS.cc 파싱.
# ffprobe 별도 바이너리 의존 없이 imageio_ffmpeg 의 ffmpeg.exe 만으로 동작.
# [v4.7.7] sub_segments 의 trim+concat pre-stitch 헬퍼.
# Stage 2 에서 chosen_sub_segments 가 제공되면 영상/오디오를 미리 stitch 해 단일 클립으로 만들고,
# 다운스트림 (Pass 2 자막, cropping, jump_cut) 은 stitched 클립을 단일 구간으로 처리 → 기존 코드 변경 최소화.
def _stitch_segments(ffmpeg_exe, src_video_path, src_audio_path, sub_segments,
                     out_video_path, out_audio_path):
    """sub_segments = [(start_sec, end_sec), ...] 시간 순 정렬되어야 함.
    src_video_path 에서 [s,e] 구간들만 잘라 concat 한 stitched 영상/오디오 생성.
    실패 시 RuntimeError. 반환: stitched_duration (probed)."""
    if not sub_segments:
        raise ValueError('sub_segments 가 비어있음')

    # Video + audio stitch (트랙 동기화를 위해 한 번에)
    _vf_parts = []
    for _i, (_s, _e) in enumerate(sub_segments):
        _vf_parts.append(f'[0:v]trim=start={_s:.3f}:end={_e:.3f},setpts=PTS-STARTPTS[v{_i}]')
        _vf_parts.append(f'[0:a]atrim=start={_s:.3f}:end={_e:.3f},asetpts=PTS-STARTPTS[a{_i}]')
    _concat_inputs = ''.join(f'[v{_i}][a{_i}]' for _i in range(len(sub_segments)))
    _vf_parts.append(f'{_concat_inputs}concat=n={len(sub_segments)}:v=1:a=1[outv][outa]')
    _vfilter = ';'.join(_vf_parts)
    _video_cmd = [
        ffmpeg_exe, '-y', '-i', src_video_path,
        '-filter_complex', _vfilter,
        '-map', '[outv]', '-map', '[outa]',
        '-c:v', 'libx264', '-preset', 'fast', '-crf', '20',
        '-c:a', 'aac',
        out_video_path,
    ]
    _proc = subprocess.run(_video_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                           text=True, encoding='utf-8', errors='replace')
    if _proc.returncode != 0 or not os.path.exists(out_video_path):
        raise RuntimeError(f'영상 stitch 실패: {(_proc.stderr or "")[:300]}')

    # Audio-only stitch (Pass 2 클립 오디오용 - 무손실에 가깝게 aac 재인코딩)
    _af_parts = []
    for _i, (_s, _e) in enumerate(sub_segments):
        _af_parts.append(f'[0:a]atrim=start={_s:.3f}:end={_e:.3f},asetpts=PTS-STARTPTS[a{_i}]')
    _ac_inputs = ''.join(f'[a{_i}]' for _i in range(len(sub_segments)))
    _af_parts.append(f'{_ac_inputs}concat=n={len(sub_segments)}:v=0:a=1[outa]')
    _afilter = ';'.join(_af_parts)
    _audio_cmd = [
        ffmpeg_exe, '-y', '-i', src_audio_path,
        '-filter_complex', _afilter,
        '-map', '[outa]',
        '-c:a', 'aac',
        out_audio_path,
    ]
    _proc_a = subprocess.run(_audio_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                             text=True, encoding='utf-8', errors='replace')
    if _proc_a.returncode != 0 or not os.path.exists(out_audio_path):
        raise RuntimeError(f'오디오 stitch 실패: {(_proc_a.stderr or "")[:300]}')

    _stitched_dur = probe_video_duration(ffmpeg_exe, out_video_path)
    if not _stitched_dur or _stitched_dur < 1:
        # probe 실패 시 단순 합으로 fallback
        _stitched_dur = sum(_e - _s for _s, _e in sub_segments)
    return _stitched_dur


def probe_video_duration(ffmpeg_exe, video_path):
    """초 단위 float 반환. 실패 시 None."""
    import re
    try:
        proc = subprocess.run(
            [ffmpeg_exe, '-i', video_path],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            text=True, encoding='utf-8', errors='replace',
            timeout=30,
        )
        # ffmpeg는 출력 옵션 없으면 returncode=1 + stderr 에 메타정보 출력
        m = re.search(r'Duration:\s+(\d+):(\d+):(\d+)\.(\d+)', proc.stderr or '')
        if not m:
            return None
        h, mi, s, cs = m.groups()
        return int(h) * 3600 + int(mi) * 60 + int(s) + int(cs) / 100.0
    except Exception:
        return None


# [v7.4.8] 무음 자동 컷 (jump cut) - 데시크립트/Premiere Auto-Cut 식 빠른 편집.
# ffmpeg silencedetect 로 무음 구간을 찾아서 비-무음만 concat 으로 이어붙임.
# 부수 효과: 영상 길이 단축 + 저작권 fingerprint 일부 변형 (transformative use 강화).
def apply_silence_cut(input_path, output_path, ffmpeg_exe,
                      silence_threshold_db=-30, min_silence_duration=0.5):
    """무음 구간을 자동으로 잘라낸 영상을 output_path 에 저장.

    Returns: keep_ranges = [(start, end), ...] (초 단위, 원본 timeline 기준)
             자막 timestamp 재매핑에 사용.
    실패 또는 무음 구간이 없으면: input 을 그대로 output 으로 복사하고 [(0, total_dur)] 반환.
    """
    import re
    import shutil

    total_dur = probe_video_duration(ffmpeg_exe, input_path)
    if not total_dur or total_dur <= 0:
        shutil.copy2(input_path, output_path)
        return [(0.0, total_dur or 0.0)]

    # 1. silencedetect 로 무음 구간 추출
    detect = subprocess.run(
        [ffmpeg_exe, '-i', input_path,
         '-af', f'silencedetect=noise={silence_threshold_db}dB:duration={min_silence_duration}',
         '-f', 'null', '-'],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        text=True, encoding='utf-8', errors='replace', timeout=300,
    )
    stderr = detect.stderr or ''
    starts = [float(m) for m in re.findall(r'silence_start:\s*([\d.]+)', stderr)]
    ends = [float(m) for m in re.findall(r'silence_end:\s*([\d.]+)', stderr)]

    # silence_start 와 silence_end 짝맞춤 (마지막 silence 가 영상 끝까지 가면 silence_end 가 없을 수 있음)
    silence_ranges = []
    for i, s in enumerate(starts):
        e = ends[i] if i < len(ends) else total_dur
        if e > s:
            silence_ranges.append((s, e))

    # 2. keep ranges = 전체에서 silence 빼기
    keep_ranges = []
    cursor = 0.0
    for s, e in silence_ranges:
        if s > cursor:
            keep_ranges.append((cursor, s))
        cursor = max(cursor, e)
    if cursor < total_dur:
        keep_ranges.append((cursor, total_dur))

    # 짧은 keep range (0.1초 미만) 제거
    keep_ranges = [(s, e) for s, e in keep_ranges if (e - s) >= 0.1]
    if not keep_ranges:
        # 전부 무음으로 인식된 비정상 케이스 - 원본 그대로 사용
        shutil.copy2(input_path, output_path)
        return [(0.0, total_dur)]

    # 3. 무음 구간 0개거나 keep ranges 가 단일이면 그냥 복사 (속도 절약)
    if len(keep_ranges) == 1 and keep_ranges[0][0] == 0.0 and abs(keep_ranges[0][1] - total_dur) < 0.05:
        shutil.copy2(input_path, output_path)
        return keep_ranges

    # 4. ffmpeg trim+concat filter chain 으로 keep range 만 이어붙임
    # 각 range 마다 [v_i][a_i] trim → concat=n=N:v=1:a=1
    parts = []
    for i, (s, e) in enumerate(keep_ranges):
        parts.append(f'[0:v]trim=start={s}:end={e},setpts=PTS-STARTPTS[v{i}];')
        parts.append(f'[0:a]atrim=start={s}:end={e},asetpts=PTS-STARTPTS[a{i}];')
    concat_inputs = ''.join(f'[v{i}][a{i}]' for i in range(len(keep_ranges)))
    parts.append(f'{concat_inputs}concat=n={len(keep_ranges)}:v=1:a=1[v][a]')
    filter_complex = ''.join(parts)

    cmd = [
        ffmpeg_exe, '-y', '-i', input_path,
        '-filter_complex', filter_complex,
        '-map', '[v]', '-map', '[a]',
        '-c:v', 'libx264', '-preset', 'fast', '-crf', '22',
        '-c:a', 'aac',
        output_path,
    ]
    proc = subprocess.run(
        cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        text=True, encoding='utf-8', errors='replace', timeout=600,
    )
    if proc.returncode != 0 or not os.path.exists(output_path):
        # 실패 시 원본 그대로 fallback
        shutil.copy2(input_path, output_path)
        return [(0.0, total_dur)]

    return keep_ranges


def apply_vad_cut(input_path, output_path, ffmpeg_exe,
                  threshold=0.5, min_silence_duration_ms=500,
                  min_speech_duration_ms=250,
                  micro_cut_interval_min=3.0, micro_cut_interval_max=5.0,
                  micro_cut_thickness_ms=120,
                  video_output=True):
    """[v4.7.2] VAD 무음 제거 + 마이크로 스텔스 컷 통합.

    1. webrtcvad 로 발화/무음 구간 검출
    2. 큰 무음(>=min_silence_duration_ms) → 통째로 제거 (실제 무음 컷)
    3. 발화가 micro_cut_interval_min초 끊김 없이 길면 → 그 안에서 RMS 최저 골짜기 찾아
       micro_cut_thickness_ms 만큼 얇게 컷 (저작권 회피용 마이크로 컷)
    4. 두 종류 컷 통합 → keep_ranges → ffmpeg trim+concat

    Args:
        video_output: True (기본) → output_path 에 .mp4 (concat 된 비디오+오디오) 생성
                      False → output_path 에 .m4a (audio-only concat) 생성. CapCut 으로
                              multi-segment 던질 때 영상은 원본 유지하고 자막용 audio 만 필요.

    Returns: keep_ranges = [(start, end), ...] 남길 구간 (초, 원본 timeline 기준).
    """
    import shutil
    import wave
    import struct
    import random

    # [v4.7.7-rev3] audio_only mode 용 fallback - input → output 으로 그대로 옮기되,
    # video_output=False 면 audio 만 추출해서 output_path 에 m4a 로 저장.
    def _fallback_passthrough():
        if video_output:
            shutil.copy2(input_path, output_path)
            return
        # audio 만 추출 (stream copy 시도 → 실패 시 aac 재인코딩)
        _p = subprocess.run([
            ffmpeg_exe, '-y', '-i', input_path,
            '-vn', '-c:a', 'copy', output_path,
        ], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
           text=True, encoding='utf-8', errors='replace', timeout=120)
        if _p.returncode != 0 or not os.path.exists(output_path):
            subprocess.run([
                ffmpeg_exe, '-y', '-i', input_path,
                '-vn', '-c:a', 'aac', '-b:a', '128k', output_path,
            ], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
               text=True, encoding='utf-8', errors='replace', timeout=120)

    total_dur = probe_video_duration(ffmpeg_exe, input_path)
    if not total_dur or total_dur <= 0:
        _fallback_passthrough()
        return [(0.0, total_dur or 0.0)]

    # 1. 16kHz mono s16 wav 임시 추출 (webrtcvad + RMS 분석 공통 입력)
    tmp_wav = output_path + '.vad_in.wav'
    proc_a = subprocess.run([
        ffmpeg_exe, '-y', '-i', input_path,
        '-vn', '-ar', '16000', '-ac', '1', '-sample_fmt', 's16',
        tmp_wav,
    ], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
       text=True, encoding='utf-8', errors='replace', timeout=300)
    if proc_a.returncode != 0 or not os.path.exists(tmp_wav):
        _lsp_log(f'컷 입력 wav 추출 실패 - 원본 그대로: {proc_a.stderr[:200]}')
        _fallback_passthrough()
        return [(0.0, total_dur)]

    # 2. webrtcvad + RMS 한 번에 계산 (같은 30ms 프레임 그리드 공유)
    try:
        import webrtcvad
        if threshold <= 0.4:
            aggressiveness = 3
        elif threshold <= 0.5:
            aggressiveness = 2
        else:
            aggressiveness = 1
        vad = webrtcvad.Vad(aggressiveness)

        with wave.open(tmp_wav, 'rb') as wf:
            sr = wf.getframerate()
            n_channels = wf.getnchannels()
            n_frames = wf.getnframes()
            raw = wf.readframes(n_frames)

        if sr != 16000 or n_channels != 1:
            _lsp_log(f'잘못된 wav 형식 (sr={sr}, ch={n_channels}) - 원본 그대로')
            _fallback_passthrough()
            return [(0.0, total_dur)]

        # 30ms 프레임 = 480 샘플 = 960 bytes (s16)
        frame_dur_sec = 0.03
        frame_bytes = int(sr * frame_dur_sec) * 2
        samples_per_frame = frame_bytes // 2
        n_total_frames = len(raw) // frame_bytes

        # 각 프레임 음성 여부 + RMS 동시 계산
        speech_flags = []
        rms_values = []
        unpack_fmt = f'{samples_per_frame}h'
        for i in range(n_total_frames):
            chunk = raw[i * frame_bytes:(i + 1) * frame_bytes]
            if len(chunk) < frame_bytes:
                break
            # VAD
            try:
                speech_flags.append(vad.is_speech(chunk, sr))
            except Exception:
                speech_flags.append(False)
            # RMS (마이크로 컷의 자연 골짜기 탐지용)
            try:
                samples = struct.unpack(unpack_fmt, chunk)
                # sum of squares / N → 평균 파워 → sqrt = RMS
                ss = 0
                for s in samples:
                    ss += s * s
                rms_values.append((ss / samples_per_frame) ** 0.5)
            except Exception:
                rms_values.append(0.0)

        # 발화 구간 그룹화 (기존 로직)
        min_speech_frames = max(1, int(min_speech_duration_ms / 1000.0 / frame_dur_sec))
        min_silence_frames = max(1, int(min_silence_duration_ms / 1000.0 / frame_dur_sec))

        speech_segments = []  # [(start_sec, end_sec)]
        in_speech = False
        seg_start = 0
        silence_count = 0
        for i, sp in enumerate(speech_flags):
            if sp:
                if not in_speech:
                    seg_start = i
                    in_speech = True
                silence_count = 0
            else:
                if in_speech:
                    silence_count += 1
                    if silence_count >= min_silence_frames:
                        seg_end = i - silence_count + 1
                        if seg_end - seg_start >= min_speech_frames:
                            speech_segments.append((
                                seg_start * frame_dur_sec,
                                seg_end * frame_dur_sec
                            ))
                        in_speech = False
                        silence_count = 0
        if in_speech:
            seg_end = len(speech_flags)
            if seg_end - seg_start >= min_speech_frames:
                speech_segments.append((
                    seg_start * frame_dur_sec,
                    seg_end * frame_dur_sec
                ))

        _lsp_log(f'VAD(agg={aggressiveness}) 검출 - 발화 구간 {len(speech_segments)}개')
    except Exception as e:
        import traceback
        _lsp_log(f'VAD 검출 실패 - 원본 그대로: {e}\n{traceback.format_exc()[:500]}')
        try:
            os.remove(tmp_wav)
        except Exception:
            pass
        _fallback_passthrough()
        return [(0.0, total_dur)]
    finally:
        try:
            os.remove(tmp_wav)
        except Exception:
            pass

    if not speech_segments:
        _lsp_log('발화 구간 0개 - 원본 그대로 (대사 없는 영상?)')
        _fallback_passthrough()
        return [(0.0, total_dur)]

    # 3. 컷 마크 수집 - (start, end, type)
    cuts = []  # [(start_sec, end_sec, 'silence'|'micro')]
    # [v4.7.7-rev3] 리딩 패딩 제거 (트레일링만 유지) - 자막 sync 보정.
    # Why: 이전엔 발화 양끝에 100ms padding 을 둬서 cut audio 안에서 각 발화 앞에 silence 가 생겼음.
    #      Gemini Pass 2 가 그 silence 를 단어의 일부로 인식 → word_start 가 phoneme onset 보다
    #      ~100ms 일찍 보고됨 → 자막이 음성보다 일찍 떴다 일찍 끝나는 현상.
    # Fix: 리딩 패딩 0 = keep_range 가 정확히 speech_start 부터 시작. cut audio 첫 sample = 실제
    #      phoneme onset. Gemini word_start 와 video frame 이 같은 좌표.
    # 트레일링은 유지 = 발화 끝 자연스러움 + 마이크로 컷 안전영역 보존.
    trail_pad = 0.10  # 트레일링 패딩 (발화 끝부분 보호)

    # 3-1. 무음 컷: 발화 사이의 큰 무음 구간만 제거
    min_silence_sec = min_silence_duration_ms / 1000.0
    prev_end = 0.0
    for seg_start, seg_end in speech_segments:
        # 컷 시작: 이전 발화의 트레일링 패딩 끝 (또는 0).  컷 끝: 다음 발화 시작 (리딩 패딩 0).
        effective_gap_start = prev_end + (trail_pad if prev_end > 0 else 0)
        effective_gap_end = seg_start
        effective_gap = effective_gap_end - effective_gap_start
        if effective_gap >= min_silence_sec:
            cuts.append((effective_gap_start, effective_gap_end, 'silence'))
        prev_end = seg_end
    # 끝부분 trailing 무음
    tail_start = prev_end + trail_pad
    if total_dur - tail_start >= min_silence_sec:
        cuts.append((tail_start, total_dur, 'silence'))

    # 3-2. 마이크로 컷: 발화 구간이 micro_cut_interval_min 초 넘게 길면
    #      그 안에서 RMS 최저점(자연스러운 골짜기) 찾아서 얇게 컷
    rng = random.Random()  # 실행마다 다른 패턴 (저작권 회피 목적)
    thickness_sec = micro_cut_thickness_ms / 1000.0
    for seg_start, seg_end in speech_segments:
        seg_dur = seg_end - seg_start
        if seg_dur < micro_cut_interval_min:
            continue
        # 발화 양끝 0.3초는 안전영역으로 제외
        cursor = seg_start + rng.uniform(micro_cut_interval_min, micro_cut_interval_max)
        while cursor < seg_end - 0.5:
            # cursor 주변 ±0.4s 윈도우에서 RMS 최저 프레임 탐색
            win_lo = max(seg_start + 0.2, cursor - 0.4)
            win_hi = min(seg_end - 0.2, cursor + 0.4)
            lo_idx = int(win_lo / frame_dur_sec)
            hi_idx = int(win_hi / frame_dur_sec)
            if hi_idx > lo_idx and lo_idx < len(rms_values):
                hi_idx = min(hi_idx, len(rms_values))
                min_idx = lo_idx
                min_rms = rms_values[lo_idx]
                for k in range(lo_idx + 1, hi_idx):
                    if rms_values[k] < min_rms:
                        min_rms = rms_values[k]
                        min_idx = k
                cut_center = min_idx * frame_dur_sec
                cut_start = max(seg_start + 0.1, cut_center - thickness_sec / 2)
                cut_end = min(seg_end - 0.1, cut_center + thickness_sec / 2)
                if cut_end > cut_start + 0.02:
                    cuts.append((cut_start, cut_end, 'micro'))
            cursor += rng.uniform(micro_cut_interval_min, micro_cut_interval_max)

    # 4. 컷 정렬 + 겹치는 컷 병합 (silence 끼리 또는 micro 끼리 인접 시)
    cuts.sort(key=lambda x: x[0])
    merged_cuts = []
    for s, e, ct in cuts:
        if merged_cuts and s <= merged_cuts[-1][1] + 0.01:
            # 겹치면 type은 silence 우선 (강한 컷)
            prev_s, prev_e, prev_ct = merged_cuts[-1]
            new_ct = 'silence' if (prev_ct == 'silence' or ct == 'silence') else 'micro'
            merged_cuts[-1] = (prev_s, max(prev_e, e), new_ct)
        else:
            merged_cuts.append((s, e, ct))

    # 5. 컷 상세 로그 (사용자가 어디 잘렸는지 확인 가능)
    n_silence = sum(1 for c in merged_cuts if c[2] == 'silence')
    n_micro = sum(1 for c in merged_cuts if c[2] == 'micro')
    total_silence_dur = sum(c[1] - c[0] for c in merged_cuts if c[2] == 'silence')
    total_micro_dur = sum(c[1] - c[0] for c in merged_cuts if c[2] == 'micro')

    _lsp_log(f'─── 컷편집 상세 (원본 {total_dur:.1f}s) ───')
    s_idx = 0
    m_idx = 0
    for s, e, ct in merged_cuts:
        if ct == 'silence':
            s_idx += 1
            _lsp_log(f'  [무음 #{s_idx}] {s:.2f}s ~ {e:.2f}s ({e-s:.2f}s 제거)')
        else:
            m_idx += 1
            mid = (s + e) / 2
            _lsp_log(f'  [마이크로 #{m_idx}] {mid:.2f}s 중심 ±{(e-s)*1000/2:.0f}ms ({e-s:.3f}s 제거, RMS 최저 골짜기)')
    _lsp_log(f'요약 - 무음컷 {n_silence}개({total_silence_dur:.2f}s) | 마이크로컷 {n_micro}개({total_micro_dur:.2f}s)')

    if not merged_cuts:
        _lsp_log('컷 마크 0개 - 원본 그대로 사용')
        _fallback_passthrough()
        return [(0.0, total_dur)]

    # 6. cuts → keep_ranges 변환 (cuts 의 보집합)
    keep_ranges = []
    cursor = 0.0
    for s, e, _ct in merged_cuts:
        if s > cursor:
            keep_ranges.append((cursor, s))
        cursor = max(cursor, e)
    if cursor < total_dur:
        keep_ranges.append((cursor, total_dur))

    if not keep_ranges:
        _fallback_passthrough()
        return [(0.0, total_dur)]

    kept_total = sum(e - s for s, e in keep_ranges)
    _lsp_log(f'최종 영상 길이: {total_dur:.1f}s → {kept_total:.1f}s '
             f'({total_dur - kept_total:.2f}s 제거, {(total_dur - kept_total) / total_dur * 100:.1f}%)')

    # 7. ffmpeg trim+concat 으로 keep 구간만 이어붙임
    # [v4.7.7-rev3] video_output=False 면 audio 만 concat (CapCut multi-segment 모드용)
    parts = []
    if video_output:
        for i, (s, e) in enumerate(keep_ranges):
            parts.append(f'[0:v]trim=start={s}:end={e},setpts=PTS-STARTPTS[v{i}];')
            parts.append(f'[0:a]atrim=start={s}:end={e},asetpts=PTS-STARTPTS[a{i}];')
        concat_inputs = ''.join(f'[v{i}][a{i}]' for i in range(len(keep_ranges)))
        parts.append(f'{concat_inputs}concat=n={len(keep_ranges)}:v=1:a=1[v][a]')
        filter_complex = ''.join(parts)
        cmd = [
            ffmpeg_exe, '-y', '-i', input_path,
            '-filter_complex', filter_complex,
            '-map', '[v]', '-map', '[a]',
            '-c:v', 'libx264', '-preset', 'fast', '-crf', '22',
            '-c:a', 'aac',
            output_path,
        ]
    else:
        # audio-only concat - Pass 2 자막 받아쓰기용 (cut timeline 좌표).
        for i, (s, e) in enumerate(keep_ranges):
            parts.append(f'[0:a]atrim=start={s}:end={e},asetpts=PTS-STARTPTS[a{i}];')
        concat_inputs = ''.join(f'[a{i}]' for i in range(len(keep_ranges)))
        parts.append(f'{concat_inputs}concat=n={len(keep_ranges)}:v=0:a=1[a]')
        filter_complex = ''.join(parts)
        cmd = [
            ffmpeg_exe, '-y', '-i', input_path,
            '-filter_complex', filter_complex,
            '-map', '[a]',
            '-c:a', 'aac', '-b:a', '128k',
            output_path,
        ]
    proc = subprocess.run(
        cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        text=True, encoding='utf-8', errors='replace', timeout=600,
    )
    if proc.returncode != 0 or not os.path.exists(output_path):
        _lsp_log(f'컷 ffmpeg concat 실패 - 원본 그대로: {proc.stderr[:200]}')
        _fallback_passthrough()
        return [(0.0, total_dur)]

    return keep_ranges


def remap_time_to_jumpcut(orig_t, keep_ranges):
    """원본 timeline 의 시간 orig_t (초) 를 jump-cut 적용 후 새 timeline 시간으로 매핑.

    orig_t 가 keep range 안이면: 해당 range 내 위치 + 이전 range 길이 누적.
    orig_t 가 무음 구간(keep 사이)에 있으면: 다음 keep range 시작점으로 시프트 (또는 None).
    """
    if not keep_ranges:
        return None
    accumulated = 0.0
    for s, e in keep_ranges:
        if orig_t < s:
            # 무음 구간 안 - 다음 keep range 시작점으로 매핑
            return accumulated
        if orig_t <= e:
            return accumulated + (orig_t - s)
        accumulated += (e - s)
    # orig_t 가 마지막 keep range 보다 늦으면 끝점으로 매핑
    return accumulated


# [pass2-pro][asd-phase1] ffmpeg silencedetect → 발화 구간 추출.
# smart_crop 의 active speaker 분기에서 사용 - 음성 없는 구간엔 카메라 안 움직이게 (BGM/박수 휘청 방지).
# 외부 라이브러리 0개 추가 (이미 ffmpeg 사용 중) - silero-vad ONNX 도 안 씀.
def _ffmpeg_speech_intervals(audio_path, ffmpeg_exe, noise_db=-30, min_silence=0.20):
    """ffmpeg silencedetect 로 발화 구간 [(start, end), ...] 반환.
    noise_db: 이 값보다 작으면 silence 로 판정 (-30dB 가 일반적인 토크쇼 발화 임계).
    min_silence: 이 길이 이상의 silence 만 인정 (짧은 호흡 끊김은 발화로 유지).
    실패 시 빈 리스트 반환 → 호출 측은 "발화 구간 정보 없음" 으로 폴백.
    """
    import re
    try:
        proc = subprocess.run([
            ffmpeg_exe, '-hide_banner', '-nostats',
            '-i', audio_path,
            '-af', f'silencedetect=noise={noise_db}dB:duration={min_silence}',
            '-f', 'null', '-',
        ], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
           text=True, encoding='utf-8', errors='replace', timeout=60)
    except Exception:
        return []
    if proc.returncode != 0:
        return []
    text = proc.stderr or ''
    # silence_start: 1.234  /  silence_end: 5.678 | silence_duration: 4.444
    starts = [float(m) for m in re.findall(r'silence_start:\s*([\d.]+)', text)]
    ends = [float(m) for m in re.findall(r'silence_end:\s*([\d.]+)', text)]
    # silence intervals → speech intervals (역변환)
    silence = []
    for i, s in enumerate(starts):
        e = ends[i] if i < len(ends) else None
        silence.append((s, e))
    if not silence:
        # silence 0개 = 전체가 발화 (또는 검출 실패) - 호출 측이 None vs [] 구분하게 설계됐으면 좋겠지만
        # 여기선 그냥 빈 리스트 반환하고 호출 측이 "정보 없음" 으로 처리.
        return []
    speech = []
    cur = 0.0
    for s, e in silence:
        if s > cur:
            speech.append((cur, s))
        if e is not None:
            cur = e
        else:
            cur = None
            break
    # 마지막 silence 가 영상 끝까지면 cur=None → 더 추가 안 함
    # 마지막 silence 가 중간에 끝났으면 cur 부터 영상 끝까지 발화 → 영상 길이 모르므로 큰 값으로
    if cur is not None:
        speech.append((cur, 1e9))
    return speech


def _is_in_intervals(t, intervals):
    """t 가 intervals 의 어느 구간 안에 있으면 True. 빈 리스트면 항상 True (정보 없음 = 다 발화로 간주)."""
    if not intervals:
        return True
    for s, e in intervals:
        if s <= t <= e:
            return True
    return False


# [v4.7.2] AI 오토 리프레임 - OpenCV YuNet (face_detection_yunet_2023mar.onnx)로 얼굴 추적
# → 이동 평균 스무딩 → cv2 VideoWriter로 9:16 동적 크롭 렌더 → ffmpeg로 원본 오디오 mux.
# Haar Cascade(정면만, 50~60% 정확도) → YuNet(옆얼굴/회전/부분가림 검출, 95%+ 정확도) 교체.
# 모델 232KB 만 추가 (mediapipe 의 PyInstaller 호환성 이슈 회피).
def smart_crop_video(
    input_path,
    output_path,
    ffmpeg_exe,
    start_time,
    duration,
    target_w=1080,
    target_h=1920,
    aspect_w=9,   # [v7.10.0] 결과 비율 분자/분모. 9:16 (default), 1:1, 2:3, 3:4 지원.
    aspect_h=16,  #          crop box width = src_h * aspect_w / aspect_h (위아래 콘텐츠 보존, 좌우만 자름).
    detect_every_n=3,
    smooth_window=15,           # [v4.7.2] 0.5초 이동평균 - 빠른 반응 (지터는 deadzone 이 잡음)
    deadzone_norm=0.04,         # [v4.7.2] 0→0.04 부활 - 화자 미세 흔들림 무시(프레임 너비의 4%). 진짜 움직일 때만 카메라 이동.
    lerp_alpha=0.4,             # [v4.7.2] 0.25→0.4 - deadzone 벗어나면 빠르게 catch-up (~0.2초 안에 따라잡음)
    # [pass2-pro] 무대/관객 wide shot 등에서 카메라가 좌우로 휘청거리는 문제 해결용 파라미터.
    group_spread_norm=0.30,     # 검출된 얼굴들 좌우 spread 가 이 값(프레임 너비 30%) 넘으면 group framing 모드 (centroid 추적)
    group_min_count=3,          # 얼굴 3명 이상 검출되면 무조건 group framing (개별 화자 추적 포기)
    sticky_max_jump_norm=0.25,  # 직전 추적 위치 대비 25% 이상 떨어진 얼굴은 다른 사람일 가능성 - sticky 모드에서 거리 페널티
    velocity_max_per_frame=0.02,  # 카메라가 프레임당 이동 가능한 최대 거리 (정규화) - 30fps 기준 초당 60% (전체 너비 ~1.7초에 횡단)
):
    """얼굴 추적 기반 동적 9:16 크롭.

    1) ffmpeg로 [start_time, start_time+duration] 구간을 임시 영상/오디오로 분리 추출
    2) cv2 Haar Cascade로 N프레임마다 얼굴 중심 x 검출 → 선형 보간 → 이동 평균 스무딩
    3) 매 프레임 동적으로 9:16 박스 크롭 후 target 해상도로 리사이즈, mp4v로 저장
    4) ffmpeg로 원본 오디오와 mux하여 최종 H.264 mp4 생성
    """
    try:
        import cv2
    except ImportError:
        raise RuntimeError(
            "smart 크롭에는 opencv-python 패키지가 필요합니다. "
            "터미널에서 `pip install opencv-python` 실행 후 다시 시도해 주세요."
        )
    import numpy as np

    # [v4.7.2] YuNet (face_detection_yunet_2023mar.onnx) - Haar 대비 정확도 95%+, 옆얼굴/회전 검출 가능.
    # PyInstaller frozen 환경에선 sys._MEIPASS 안에 번들된 경로 사용.
    import sys
    if hasattr(sys, '_MEIPASS'):
        model_path = os.path.join(sys._MEIPASS, 'models', 'face_detection_yunet_2023mar.onnx')
    else:
        model_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'models', 'face_detection_yunet_2023mar.onnx')
    if not os.path.isfile(model_path):
        raise RuntimeError(f"smart 크롭: YuNet 모델 파일을 찾을 수 없습니다 ({model_path})")
    try:
        face_detector = cv2.FaceDetectorYN.create(
            model=model_path,
            config="",
            input_size=(320, 320),  # 임시값 - 아래에서 영상 크기로 setInputSize 재설정
            score_threshold=0.6,
            nms_threshold=0.3,
            top_k=50,
        )
    except AttributeError:
        raise RuntimeError("smart 크롭: cv2.FaceDetectorYN 가 없습니다 (OpenCV 4.5.4 이상 필요)")

    work_dir = os.path.dirname(output_path) or '.'
    tag = uuid.uuid4().hex[:8]
    seg_path = os.path.join(work_dir, f'_smart_seg_{tag}.mp4')
    silent_out = os.path.join(work_dir, f'_smart_silent_{tag}.mp4')
    audio_path = os.path.join(work_dir, f'_smart_audio_{tag}.aac')

    try:
        # [v7.4.8] 구간 영상 추출 - cv2로 빠르게 디코딩하기 위해 ultrafast 재인코딩 (오디오 제외).
        # -ss 를 -i 뒤로 → 정확 seek (자막 sync 정확도 향상).
        proc = subprocess.run([
            ffmpeg_exe, '-y',
            '-i', input_path,
            '-ss', str(start_time), '-t', str(duration),
            '-an', '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '20',
            seg_path,
        ], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
           text=True, encoding='utf-8', errors='replace')
        if proc.returncode != 0 or not os.path.exists(seg_path):
            raise RuntimeError(f"smart 크롭: 세그먼트 추출 실패 - {proc.stderr[:300]}")

        # [v7.4.8] 동일 구간의 오디오만 별도 추출 - 마지막에 영상과 mux 용
        proc_a = subprocess.run([
            ffmpeg_exe, '-y',
            '-i', input_path,
            '-ss', str(start_time), '-t', str(duration),
            '-vn', '-c:a', 'aac', '-b:a', '192k',
            audio_path,
        ], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
           text=True, encoding='utf-8', errors='replace')
        # 오디오 추출 실패는 치명적이지 않음 (무음 영상 출력 가능)
        has_audio = (proc_a.returncode == 0 and os.path.exists(audio_path))

        # [v7.4.8] 1차 패스: 얼굴 검출
        cap = cv2.VideoCapture(seg_path)
        if not cap.isOpened():
            raise RuntimeError("smart 크롭: cv2가 세그먼트 영상을 열지 못함")
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        src_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        src_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        n_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if n_frames <= 0 or src_w <= 0 or src_h <= 0:
            cap.release()
            raise RuntimeError(f"smart 크롭: 잘못된 영상 메타 (frames={n_frames}, {src_w}x{src_h})")

        # [v7.10.0] aspect_w/aspect_h 기반 크롭 박스 크기 산정 (9:16 하드코딩 제거).
        # 소스가 가로형이면 높이 기준 (위아래 콘텐츠 보존, 좌우만 잘림 — 사용자 요구사항).
        # 결과 박스가 소스 안에 들어가야 하므로 클램프.
        crop_w = int(round(src_h * aspect_w / aspect_h))
        crop_h = src_h
        if crop_w > src_w:
            crop_w = src_w
            crop_h = int(round(src_w * aspect_h / aspect_w))
            if crop_h > src_h:
                crop_h = src_h
        max_x = max(0, src_w - crop_w)

        # [v4.7.2] YuNet 입력 크기 = 영상 해상도 (해상도 그대로 검출하면 정확도 ↑).
        # 너무 크면 느려지므로 max edge 640 으로 다운스케일.
        det_scale = 1.0
        det_w, det_h = src_w, src_h
        if max(src_w, src_h) > 640:
            det_scale = 640.0 / max(src_w, src_h)
            det_w = int(src_w * det_scale)
            det_h = int(src_h * det_scale)
        face_detector.setInputSize((det_w, det_h))

        # [pass2-pro] 무대/관객 wide shot 휘청거림 방지 - 모든 얼굴 보존 (이전엔 best 1개만).
        # [asd-phase1] 입꼬리 landmark (Y 좌표) 도 같이 수집 - active speaker 추정용 입 움직임 계산.
        # detected_faces[idx] = [(cx_norm, area_norm, mouth_y_norm, fh_norm), ...]
        #   mouth_y_norm: (입꼬리 Y 평균) / src_h - 입 벌림/닫힘 따라 미세하게 변동
        #   fh_norm: 얼굴 높이 / src_h - 입 움직임 정규화 분모로 사용 (큰 얼굴은 변동폭도 큼)
        detected_faces = {}
        idx = 0
        while True:
            ret, frame = cap.read()
            if not ret:
                break
            if idx % detect_every_n == 0:
                # YuNet 은 BGR 입력 직접 처리 (gray 변환 불필요).
                if det_scale != 1.0:
                    det_frame = cv2.resize(frame, (det_w, det_h), interpolation=cv2.INTER_LINEAR)
                else:
                    det_frame = frame
                _retval, faces = face_detector.detect(det_frame)
                if faces is not None and len(faces) > 0:
                    # faces row = [x, y, w, h, x_re, y_re, x_le, y_le, x_ne, y_ne, x_mr, y_mr, x_ml, y_ml, score]
                    frame_faces = []
                    src_area = float(src_w * src_h)
                    for f in faces:
                        fx, fy, fw, fh = float(f[0]), float(f[1]), float(f[2]), float(f[3])
                        cx_px = (fx + fw / 2.0) / det_scale
                        cx_norm = max(0.0, min(1.0, cx_px / float(src_w)))
                        # 얼굴 면적 (원본 픽셀 기준) 정규화 - 큰 얼굴 = 메인 화자 가능성 ↑
                        face_area_src = (fw / det_scale) * (fh / det_scale)
                        area_norm = face_area_src / src_area if src_area > 0 else 0.0
                        # 입꼬리 landmark - YuNet row[10:14] = (x_mr, y_mr, x_ml, y_ml). 검출 영상 좌표.
                        try:
                            mr_y = float(f[11]) / det_scale
                            ml_y = float(f[13]) / det_scale
                            mouth_y_norm = (mr_y + ml_y) / 2.0 / float(src_h)
                        except Exception:
                            mouth_y_norm = 0.0
                        fh_norm = (fh / det_scale) / float(src_h) if src_h > 0 else 0.0
                        frame_faces.append((cx_norm, area_norm, mouth_y_norm, fh_norm))
                    if frame_faces:
                        detected_faces[idx] = frame_faces
            idx += 1
        # 실제 디코딩된 프레임 수로 갱신 (메타값보다 신뢰)
        actual_frames = max(idx, n_frames)
        cap.release()

        # [asd-phase1] VAD - audio 에서 발화 구간 추출. 음성 없는 프레임은 카메라 안 움직이게.
        speech_intervals = []
        if has_audio:
            speech_intervals = _ffmpeg_speech_intervals(audio_path, ffmpeg_exe)
            _lsp_log(f'smart_crop VAD: 발화 구간 {len(speech_intervals)}개 검출')

        # [asd-phase1] 얼굴 추적 - 검출 프레임 간 spatial proximity 로 같은 사람 묶기.
        # 각 face track 에 입꼬리 Y 히스토리 저장 → 분산이 큰 face = 입 움직임 큼 = active speaker.
        # 추적 임계값: 직전 위치 대비 face 너비/높이의 50% 이내면 같은 사람으로 간주.
        MOUTH_HISTORY_LEN = 10  # detect_every_n=3, 30fps 가정 시 ~1초치
        TRACK_DIST_THRESHOLD = 0.15  # 정규화 frame 너비 15% 이내면 같은 face
        TRACK_STALE_FRAMES = detect_every_n * 10  # 약 1초 이상 미검출 시 stale
        face_tracks = []  # [{ 'last_idx', 'last_x', 'mouth_history' }, ...]
        # detected_with_tracks[idx] = [(cx, area, fh_norm, track_idx), ...]
        detected_with_tracks = {}
        for idx_key in sorted(detected_faces.keys()):
            faces_list = detected_faces[idx_key]
            assigned = []
            used_tracks = set()
            for face in faces_list:
                cx, area, mouth_y, fh_norm = face
                # 가장 가까운 미사용 track 찾기
                best_ti = -1
                best_dist = TRACK_DIST_THRESHOLD
                for ti, tr in enumerate(face_tracks):
                    if ti in used_tracks:
                        continue
                    if idx_key - tr['last_idx'] > TRACK_STALE_FRAMES:
                        continue
                    dist = abs(cx - tr['last_x'])
                    if dist < best_dist:
                        best_dist = dist
                        best_ti = ti
                if best_ti >= 0:
                    tr = face_tracks[best_ti]
                    tr['last_idx'] = idx_key
                    tr['last_x'] = cx
                    tr['mouth_history'].append(mouth_y)
                    if len(tr['mouth_history']) > MOUTH_HISTORY_LEN:
                        tr['mouth_history'] = tr['mouth_history'][-MOUTH_HISTORY_LEN:]
                    used_tracks.add(best_ti)
                    assigned.append((cx, area, fh_norm, best_ti))
                else:
                    new_ti = len(face_tracks)
                    face_tracks.append({
                        'last_idx': idx_key,
                        'last_x': cx,
                        'mouth_history': [mouth_y],
                    })
                    used_tracks.add(new_ti)
                    assigned.append((cx, area, fh_norm, new_ti))
            detected_with_tracks[idx_key] = assigned

        def _mouth_motion(track_idx, fh_norm):
            tr = face_tracks[track_idx]
            if len(tr['mouth_history']) < 3:
                return 0.0
            arr = np.array(tr['mouth_history'], dtype=np.float32)
            std_ = float(np.std(arr))
            # face 높이로 정규화 - 큰 얼굴 ↔ 작은 얼굴 입 움직임 비교 가능하게
            return std_ / max(fh_norm, 1e-6)

        # [pass2-pro][asd-phase1] 검출 결과 → 프레임별 target x 결정.
        # 우선순위:
        #   ① 발화 없는 구간 (VAD silent): 직전 target 유지 (목표 = last_x). 카메라 멈춤.
        #   ② 발화 구간:
        #      - 1명: 그대로
        #      - 2+ 명, 입 움직임 1.5배 이상 차이 나는 화자 있음: 그 사람 (active speaker)
        #      - 2+ 명, 움직임 비슷 + spread <30%: sticky
        #      - 2+ 명, 움직임 비슷 + spread ≥30% OR 3명+: centroid (group framing)
        detected_dict = {}
        last_x = None
        n_group_frames = 0
        n_sticky_frames = 0
        n_single_frames = 0
        n_asd_frames = 0
        n_silent_frames = 0
        for idx_key in sorted(detected_with_tracks.keys()):
            t_sec = idx_key / max(fps, 1.0)
            faces_list = detected_with_tracks[idx_key]
            n = len(faces_list)
            # ① VAD silent: 직전 위치 유지 (없으면 첫 얼굴로)
            if speech_intervals and not _is_in_intervals(t_sec, speech_intervals):
                cx = last_x if last_x is not None else faces_list[0][0]
                n_silent_frames += 1
                detected_dict[idx_key] = float(cx)
                last_x = cx
                continue
            if n == 1:
                cx = faces_list[0][0]
                n_single_frames += 1
            else:
                # 입 움직임 측정
                motions = [(f[3], _mouth_motion(f[3], f[2])) for f in faces_list]  # (track_idx, motion)
                motions_sorted = sorted(motions, key=lambda x: x[1], reverse=True)
                top_motion = motions_sorted[0][1]
                second_motion = motions_sorted[1][1] if len(motions_sorted) > 1 else 0.0
                # active speaker - 1.5배 이상 두드러지면 그 화자 채택
                if top_motion > 0.005 and top_motion > 1.5 * max(second_motion, 1e-6):
                    active_track = motions_sorted[0][0]
                    speaker_face = next((f for f in faces_list if f[3] == active_track), None)
                    cx = speaker_face[0] if speaker_face else faces_list[0][0]
                    n_asd_frames += 1
                else:
                    xs_arr = [f[0] for f in faces_list]
                    spread = max(xs_arr) - min(xs_arr)
                    if n >= group_min_count or spread >= group_spread_norm:
                        total_w = sum(f[1] for f in faces_list) or float(n)
                        cx = sum(f[0] * (f[1] or 1e-6) for f in faces_list) / total_w
                        n_group_frames += 1
                    else:
                        if last_x is None:
                            best = max(faces_list, key=lambda f: f[1])
                            cx = best[0]
                        else:
                            def _score(f):
                                cx_, area_, fh_, ti_ = f
                                dist = abs(cx_ - last_x)
                                penalty = (dist / sticky_max_jump_norm) ** 2 if sticky_max_jump_norm > 0 else 0.0
                                return (area_ or 1e-6) / (1.0 + penalty)
                            best = max(faces_list, key=_score)
                            cx = best[0]
                        n_sticky_frames += 1
            detected_dict[idx_key] = float(cx)
            last_x = cx

        if detected_faces:
            _lsp_log(f'smart_crop tracking 모드: 단일 {n_single_frames} / ASD {n_asd_frames} / sticky {n_sticky_frames} / group {n_group_frames} / silent-hold {n_silent_frames} 프레임')

        # [v7.4.8] 결측 보간 + 스무딩 - dict 기반(actual_frames 길이)
        if not detected_dict:
            # 얼굴이 한 번도 안 잡히면 가운데 고정 (center crop과 동일 동작으로 fallback)
            xs = np.full(actual_frames, 0.5, dtype=np.float32)
        else:
            sorted_keys = sorted(detected_dict.keys())
            ks = np.array(sorted_keys, dtype=np.float32)
            vs = np.array([detected_dict[k] for k in sorted_keys], dtype=np.float32)
            all_idx = np.arange(actual_frames, dtype=np.float32)
            # np.interp는 양 끝 외삽 시 가장 가까운 값으로 클램프 - 우리가 원하는 동작
            xs = np.interp(all_idx, ks, vs).astype(np.float32)
            # 이동 평균 스무딩 - 카메라 흔들림(jitter) 제거
            if smooth_window > 1 and actual_frames > smooth_window:
                kernel = np.ones(smooth_window, dtype=np.float32) / smooth_window
                xs = np.convolve(xs, kernel, mode='same')

        # [v7.4.8] Deadzone + Lerp (개선판) - 화자가 데드존 안에 들어오면 카메라 정착하도록.
        # 카메라를 target 까지 끌지 말고 "데드존 경계"까지만 이동 = target 한 자리에 머물면 카메라도 정착.
        # 이전 버전은 lerp_alpha 가 작아서 화자가 가운데로 이동해도 카메라가 영영 따라잡지 못해
        # 화자가 화면 한쪽에 치우쳐 보이는 부작용 → 데드존 경계 이동 로직으로 자연 정착.
        # [pass2-pro] velocity clamp 추가 - 어떤 검출 결과든 카메라가 프레임당 일정 거리 이상 못 움직이게.
        # sticky/group 으로 wrong target 자체를 줄이고, clamp 가 안전망으로 잔여 휘청거림 차단.
        if deadzone_norm > 0 and len(xs) > 0:
            xs_smoothed = xs
            xs = np.empty_like(xs_smoothed)
            cam = float(xs_smoothed[0])
            for i in range(len(xs_smoothed)):
                target = float(xs_smoothed[i])
                diff = target - cam
                if abs(diff) > deadzone_norm:
                    # 데드존 경계까지 이동 (target에서 deadzone_norm 만큼 cam 방향으로 떨어진 지점)
                    sign = 1.0 if diff > 0 else -1.0
                    boundary = target - sign * deadzone_norm
                    desired_step = (boundary - cam) * lerp_alpha
                    # velocity clamp - 한 프레임에 velocity_max_per_frame 이상 못 움직임
                    if velocity_max_per_frame > 0:
                        if desired_step > velocity_max_per_frame:
                            desired_step = velocity_max_per_frame
                        elif desired_step < -velocity_max_per_frame:
                            desired_step = -velocity_max_per_frame
                    cam += desired_step
                xs[i] = cam

        # [v7.4.8] 2차 패스: 동적 크롭 + 9:16 리사이즈 → 무음 mp4 작성
        cap = cv2.VideoCapture(seg_path)
        fourcc = cv2.VideoWriter_fourcc(*'mp4v')
        writer = cv2.VideoWriter(silent_out, fourcc, fps, (target_w, target_h))
        if not writer.isOpened():
            cap.release()
            raise RuntimeError("smart 크롭: cv2 VideoWriter 열기 실패")

        idx = 0
        xs_len = len(xs)
        while True:
            ret, frame = cap.read()
            if not ret:
                break
            i = idx if idx < xs_len else xs_len - 1
            cx_src = float(xs[i]) * src_w
            x0 = int(round(cx_src - crop_w / 2.0))
            x0 = max(0, min(max_x, x0))
            cropped = frame[0:crop_h, x0:x0 + crop_w]
            # 안전망: 슬라이스 결과 크기가 다르면 가운데로 fallback
            if cropped.shape[0] != crop_h or cropped.shape[1] != crop_w:
                fx0 = max(0, (src_w - crop_w) // 2)
                cropped = frame[0:crop_h, fx0:fx0 + crop_w]
            scaled = cv2.resize(cropped, (target_w, target_h), interpolation=cv2.INTER_LINEAR)
            writer.write(scaled)
            idx += 1
        cap.release()
        writer.release()

        # [v7.4.8] 오디오 mux + H.264 재인코딩 - 다운스트림(capcut_exporter)이 mp4v 보다 H.264 호환성 좋음
        mux_cmd = [ffmpeg_exe, '-y', '-i', silent_out]
        if has_audio:
            mux_cmd += ['-i', audio_path, '-c:a', 'aac', '-shortest']
        mux_cmd += [
            '-c:v', 'libx264', '-preset', 'fast', '-crf', '22',
            '-pix_fmt', 'yuv420p',
            output_path,
        ]
        proc_m = subprocess.run(mux_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                text=True, encoding='utf-8', errors='replace')
        if proc_m.returncode != 0 or not os.path.exists(output_path):
            raise RuntimeError(f"smart 크롭: 최종 mux/인코딩 실패 - {proc_m.stderr[:300]}")
    finally:
        # 임시파일 정리
        for p in (seg_path, silent_out, audio_path):
            try:
                if os.path.exists(p):
                    os.remove(p)
            except Exception:
                pass

# [v4.7.7] 자막 silence-snap - 최종 영상 audio 의 실제 speech boundary 로 chunk timing 보정.
# 이유: 롱폼 → 쇼츠 파이프라인은 stitch + smart_crop + jump_cut 다단 재인코딩으로 누적 drift 발생.
# Pass 2 의 word timestamp (원본 오디오 기준) 와 최종 영상 오디오 (재인코딩 됨) 사이에 ~30~80ms 차이.
# 이 함수가 ffmpeg silencedetect 으로 final audio 의 speech 경계를 찾아 chunk start/end 를 snap → 영상 생성기 수준 sync.
def _detect_speech_regions_ffmpeg(video_path, ffmpeg_exe, noise_db=-30, min_silence_dur=0.1):
    """ffmpeg silencedetect 로 영상 오디오의 speech regions 검출.
    반환: list[(speech_start_sec, speech_end_sec)] - 시간 순 정렬."""
    cmd = [ffmpeg_exe, '-i', video_path,
           '-af', f'silencedetect=noise={noise_db}dB:duration={min_silence_dur}',
           '-f', 'null', '-']
    proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                          text=True, encoding='utf-8', errors='replace')
    import re as _re
    silences = []
    cur_start = None
    for line in (proc.stderr or '').split('\n'):
        m = _re.search(r'silence_start:\s*([\-\d.]+)', line)
        if m:
            try:
                cur_start = float(m.group(1))
            except ValueError:
                cur_start = None
            continue
        m = _re.search(r'silence_end:\s*([\d.]+)', line)
        if m and cur_start is not None:
            try:
                silences.append((max(0.0, cur_start), float(m.group(1))))
            except ValueError:
                pass
            cur_start = None

    total_dur = probe_video_duration(ffmpeg_exe, video_path) or 0.0
    if total_dur <= 0:
        return []

    # silence regions → speech regions (complement)
    speech_regions = []
    prev_end = 0.0
    for sil_s, sil_e in silences:
        if sil_s > prev_end:
            speech_regions.append((prev_end, sil_s))
        prev_end = max(prev_end, sil_e)
    if total_dur > prev_end:
        speech_regions.append((prev_end, total_dur))
    return speech_regions


def _snap_chunks_to_speech(normalized, speech_regions, snap_window_sec=0.2):
    """각 chunk 의 start/end 를 가장 가까운 speech region 경계로 snap.
    normalized = [(start_us, dur_us, text), ...] (microseconds).
    snap_window_sec: ±이 시간 안의 boundary 만 snap (너무 멀면 무시 - 잘못 snap 방지).
    반환: 같은 형식, snap 적용된 timing."""
    if not speech_regions or not normalized:
        return normalized
    refined = []
    snap_count = 0
    for start_us, dur_us, text in normalized:
        start_sec = start_us / 1_000_000.0
        end_sec = start_sec + dur_us / 1_000_000.0

        # start: 가장 가까운 speech onset 으로 snap
        best_start = start_sec
        best_d = snap_window_sec + 1e-6
        for sp_s, _sp_e in speech_regions:
            d = abs(sp_s - start_sec)
            if d < best_d:
                best_d = d
                best_start = sp_s

        # end: 가장 가까운 speech offset 으로 snap
        best_end = end_sec
        best_d = snap_window_sec + 1e-6
        for _sp_s, sp_e in speech_regions:
            d = abs(sp_e - end_sec)
            if d < best_d:
                best_d = d
                best_end = sp_e

        if abs(best_start - start_sec) > 0.001 or abs(best_end - end_sec) > 0.001:
            snap_count += 1
        if best_end > best_start + 0.05:  # 최소 50ms 길이 보장
            refined.append((int(best_start * 1_000_000),
                            int((best_end - best_start) * 1_000_000),
                            text))
        else:
            refined.append((start_us, dur_us, text))

    _lsp_log(f'silence-snap: {snap_count}/{len(normalized)} chunk 가 ±{snap_window_sec*1000:.0f}ms 안에서 보정됨')
    return refined


# [v4.7.7] 화자/주요 피사체 가시성 점수 - cv2 YuNet 얼굴 감지로 후보 구간에서 사람이 화면에 있는 비율 측정.
# Gemini 의 의도 판단 (Pass 1 영상 보냄) 을 보완하는 정량 지표 (사용자가 직접 참고하도록 UI 표시).
# 영상 종류에 따라 얼굴 비중이 달라야 정상이지만 (요리/튜토리얼은 낮을 수 있음), 토크쇼류에선 높아야 함.
def _check_face_visibility(video_path, time_ranges):
    """time_ranges = [(start_sec, end_sec), ...] 원본 video_path 좌표.
    각 range 마다 N 개 frame 을 샘플하여 YuNet 얼굴 감지 적용.
    반환: list[float] 각 range 의 (얼굴 감지 frame) / (샘플 frame) 비율 (0.0~1.0).
    cv2/YuNet 모델 로드 실패 시 모든 점수를 -1.0 으로 반환 (UI 에서 "측정 불가" 처리)."""
    if not time_ranges:
        return []
    try:
        import cv2
    except ImportError:
        return [-1.0] * len(time_ranges)

    import sys as _sys
    if hasattr(_sys, '_MEIPASS'):
        model_path = os.path.join(_sys._MEIPASS, 'models', 'face_detection_yunet_2023mar.onnx')
    else:
        model_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   'models', 'face_detection_yunet_2023mar.onnx')
    if not os.path.isfile(model_path):
        _lsp_log(f'얼굴 감지 모델 없음 - 점수 측정 스킵 ({model_path})')
        return [-1.0] * len(time_ranges)

    try:
        face_detector = cv2.FaceDetectorYN.create(
            model=model_path, config="",
            input_size=(320, 320),  # setInputSize 로 영상 크기에 맞게 재조정
            score_threshold=0.6, nms_threshold=0.3, top_k=5,
        )
    except Exception as e:
        _lsp_log(f'YuNet 로드 실패 - 점수 측정 스킵: {e}')
        return [-1.0] * len(time_ranges)

    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        return [-1.0] * len(time_ranges)
    src_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    src_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    if src_w <= 0 or src_h <= 0:
        cap.release()
        return [-1.0] * len(time_ranges)
    try:
        face_detector.setInputSize((src_w, src_h))
    except Exception:
        pass

    SAMPLES_PER_RANGE = 5  # 각 구간 5 frame 균등 샘플 - 짧은 구간(5s)도 1초당 1 frame 정도 봄
    scores = []
    for s, e in time_ranges:
        if e - s <= 0.1:
            scores.append(0.0)
            continue
        n = SAMPLES_PER_RANGE
        sample_times = [s + (e - s) * (i + 0.5) / n for i in range(n)]
        face_count = 0
        valid = 0
        for t in sample_times:
            try:
                cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000.0)
                ret, frame = cap.read()
                if not ret or frame is None:
                    continue
                valid += 1
                _, faces = face_detector.detect(frame)
                if faces is not None and len(faces) > 0:
                    face_count += 1
            except Exception:
                continue
        if valid == 0:
            scores.append(-1.0)
        else:
            scores.append(face_count / valid)

    cap.release()
    return scores


def _stage1_cache_dir(task_id):
    """Stage 1 후 사용자가 후보를 선택할 때까지 video/audio 를 보관하는 폴더."""
    return os.path.join(os.path.expanduser('~'), 'Downloads', 'TubeUp_Downloads',
                        'long_to_shorts', '_stage1_cache', task_id)


def _save_stage1_cache(task_id, video_path, audio_path, total_duration, download_dir):
    """Stage 2 가 task_id 로 다시 들어왔을 때 video/audio 를 찾을 수 있도록 메타 저장."""
    cache_dir = _stage1_cache_dir(task_id)
    os.makedirs(cache_dir, exist_ok=True)
    meta = {
        'video_path': video_path,
        'audio_path': audio_path,
        'total_duration': total_duration,
        'download_dir': download_dir,
    }
    try:
        with open(os.path.join(cache_dir, 'meta.json'), 'w', encoding='utf-8') as f:
            json.dump(meta, f, ensure_ascii=False)
    except Exception:
        pass


def _load_stage1_cache(task_id):
    """Stage 2 진입 시 저장된 video/audio 경로 복원."""
    cache_dir = _stage1_cache_dir(task_id)
    meta_path = os.path.join(cache_dir, 'meta.json')
    if not os.path.exists(meta_path):
        return None
    try:
        with open(meta_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return None


def process_video_generator(url, gemini_api_key, file_path=None, crop_mode='center',
                            aspect_ratio='9:16',
                            max_chars=8, jump_cut=False, silence_threshold_db=-30,
                            min_silence_duration=0.5,
                            manual_select=False,
                            stage2_task_id=None, chosen_start=None, chosen_end=None,
                            segment_suffix='',
                            product_mode=False,
                            edit_mode='single',
                            chosen_sub_segments=None,
                            force_complete_on_failure=False):
    # [recitation-retry] force_complete_on_failure - True 면 Pass 2 가 RECITATION/실패 해도
    # CapCut export 까지 진행해서 결과 반환 (마지막 후보 시도용). False (기본) 면 'pass2_quality_failed'
    # 이벤트 yield 후 early return → 호출자가 다음 후보로 retry 결정.
    """롱폼 -> 숏폼 변환기 제너레이터 (SSE 용).

    [v4.7.7] edit_mode / chosen_sub_segments 추가
        edit_mode (Stage 1 에서 사용):
          'single'      = 한 구간 통째 (기존 동작, 30~60초 1개 후보 3개)
          'single_idea' = 한 큰 구간 안에서 sub_segments 로 트리밍 + 편집 아이디어 제공
        chosen_sub_segments (Stage 2 에서 사용):
          [(start_sec, end_sec), ...] - 사용자가 선택한 후보의 sub_segments.
          있으면 trim+concat 으로 stitch, 없으면 chosen_start/chosen_end 단일 구간 처리.

    동작 모드:
      - 자동 모드 (기본): URL/file → 다운로드 → Pass 1 → 첫 후보 자동 선택 → crop → Pass 2 → CapCut
      - 수동 모드 (manual_select=True): 다운로드 → Pass 1 → 후보 3개 yield 후 종료 (Stage 1)
      - Stage 2 (stage2_task_id+chosen_start+chosen_end): 캐시된 영상/오디오 재사용,
        다운로드/Pass 1 스킵하고 사용자가 고른 구간으로 바로 crop → Pass 2 → CapCut
    """
    # [v7.4.8] global 선언은 함수 최상단에서 단일 선언 (분기마다 선언하면 SyntaxError).
    global _LSP_LOG_PATH
    import yt_dlp
    import shutil

    download_dir = os.path.join(os.path.expanduser('~'), 'Downloads', 'TubeUp_Downloads', 'long_to_shorts')
    os.makedirs(download_dir, exist_ok=True)
    _LSP_LOG_PATH = os.path.join(download_dir, '_long_shorts_log.txt')

    # [v7.4.8] Stage 2 진입 분기 - task_id 가 주어지면 cache 에서 video/audio 복원하고 cropping 으로 점프.
    is_stage2 = bool(stage2_task_id and chosen_start is not None and chosen_end is not None)
    if is_stage2:
        cache_meta = _load_stage1_cache(stage2_task_id)
        if not cache_meta:
            raise RuntimeError(f"Stage 2 진입 실패 - task_id={stage2_task_id} 캐시를 찾을 수 없습니다.")
        task_id = stage2_task_id
        video_path = cache_meta.get('video_path', '')
        audio_path = cache_meta.get('audio_path', '')
        total_duration = float(cache_meta.get('total_duration', 0))
        if not (os.path.exists(video_path) and os.path.exists(audio_path)):
            raise RuntimeError("Stage 2 진입 실패 - 캐시된 영상/오디오 파일이 없습니다.")

        _lsp_log(f'=== STAGE2 RESUME task_id={task_id} chosen={chosen_start:.1f}~{chosen_end:.1f}s '
                 f'crop_mode={crop_mode} max_chars={max_chars} jump_cut={jump_cut} ===')
        # 사용자가 고른 구간을 start_time/end_time 으로 사용 (Pass 1 스킵)
        start_time = float(chosen_start)
        end_time = float(chosen_end)
        script_text = ''
        # [v4.7.7-rev2] Stage 2 진입 - download/analyze 는 캐시 재사용.
        # 다음 yield 는 cropping (실제 작업) 단계에서. transcribing 은 jump_cut 후 한 번만 (중복 방지).
        # 임시로 analyzing 한 번 보내서 download 가 completed 로 표시되게 함.
        yield {'status': 'analyzing'}
    else:
        # 1. 다운로드 준비 (자동 모드 / 수동 모드 Stage 1)
        yield {'status': 'downloading'}
        task_id = str(uuid.uuid4())[:8]
        _lsp_log(f'=== START task_id={task_id} crop_mode={crop_mode} max_chars={max_chars} '
                 f'jump_cut={jump_cut} sens={silence_threshold_db}dB/{min_silence_duration}s '
                 f'manual_select={manual_select} ===')
    
    ffmpeg_exe = get_ffmpeg_path()

    # [v7.4.8] Stage 2 진입 시 다운로드/오디오추출/Pass1 모두 스킵.
    # is_stage2=True 면 아래 큰 블록을 건너뛰고 바로 cropping 단계로 진행.
    if not is_stage2 and file_path and os.path.exists(file_path):
        ext = os.path.splitext(file_path)[1]
        video_path = os.path.join(download_dir, f'{task_id}_uploaded{ext}')
        shutil.copy2(file_path, video_path)
    elif not is_stage2:
        # yt-dlp로 정보 가져오기 및 다운로드
        # [v4.7.7-rev3] noplaylist=True - playlist URL 받아도 단일 영상만 다운로드.
        # Why: 사용자가 playlist 안의 영상 URL 을 그대로 붙여넣으면 yt-dlp 가 playlist 전체를
        #      다운로드 (수십 GB, 수십 분 소요). 사용자는 영상 1개만 처리하려는 의도.
        ydl_opts = {
            'format': 'bestvideo[height<=1080]+bestaudio/best',
            'outtmpl': os.path.join(download_dir, f'{task_id}_%(title)s.%(ext)s'),
            'merge_output_format': 'mp4',
            'quiet': True,
            'no_warnings': True,
            'noplaylist': True,
        }
        
        if os.path.isfile(ffmpeg_exe):
            ydl_opts['ffmpeg_location'] = ffmpeg_exe
            
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=True)
                video_path = ydl.prepare_filename(info)
                if video_path.endswith('.webm'):
                    video_path = video_path.rsplit('.', 1)[0] + '.mp4'
        except Exception as e:
            raise RuntimeError(f"영상 다운로드 중 오류가 발생했습니다: {e}")

    if not is_stage2:
        if not os.path.exists(video_path):
            raise RuntimeError("다운로드된/업로드된 영상 파일을 찾을 수 없습니다.")

        # [v4.7.2] 무손실 오디오 추출 - ffmpeg -c:a copy 로 원본 오디오 스트림을 그대로 컨테이너만 바꿈.
        # 이전: -q:a 0 으로 mp3 재인코딩 → 손실. Pass 2 에서 다시 클립용 mp3 재인코딩 → 2차 손실.
        # 변경: AAC 그대로 m4a 로 stream copy → Gemini 가 받는 오디오는 yt-dlp 원본 그대로 (edu_shorts 와 동일).
        audio_path = os.path.join(download_dir, f'{task_id}_audio.m4a')
        audio_proc = subprocess.run([
            ffmpeg_exe, '-y', '-i', video_path,
            '-vn', '-c:a', 'copy', '-map', 'a:0', audio_path,
        ], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
           text=True, encoding='utf-8', errors='replace')
        if audio_proc.returncode != 0 or not os.path.exists(audio_path):
            # Fallback: AAC 가 아니거나 stream copy 실패 시 mp3 재인코딩 (기존 동작)
            _lsp_log(f'무손실 audio 추출 실패 → mp3 재인코딩 폴백: {audio_proc.stderr[:200]}')
            audio_path = os.path.join(download_dir, f'{task_id}_audio.mp3')
            audio_proc = subprocess.run([
                ffmpeg_exe, '-i', video_path, '-q:a', '0', '-map', 'a', audio_path, '-y'
            ], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
               text=True, encoding='utf-8', errors='replace')
            if audio_proc.returncode != 0 or not os.path.exists(audio_path):
                err_tail = (audio_proc.stderr or '').strip().splitlines()[-3:] if audio_proc.stderr else []
                err_summary = ' | '.join(err_tail)[:300]
                raise RuntimeError(
                    f"영상에서 오디오를 추출하지 못했습니다 (무음 영상이거나 손상된 파일일 수 있습니다): {err_summary}"
                )

        # 2. AI 분석 (Gemini)
        yield {'status': 'analyzing'}

        if not gemini_api_key:
            raise RuntimeError("Gemini API Key가 설정되지 않았습니다. 설정에서 키를 등록해주세요.")

    # [v7.4.8] Stage 2 에서는 total_duration 이 cache 에서 이미 복원됨 - probe 스킵.
    if not is_stage2:
        # 영상 총 길이 측정 - Gemini 환각(영상 길이를 초과한 timestamp 추천) 방지에 필수.
        total_duration = probe_video_duration(ffmpeg_exe, video_path)
        if not total_duration or total_duration < 10:
            raise RuntimeError(f"영상 길이를 확인할 수 없거나 너무 짧습니다 (probed={total_duration}).")

    # [v4.7.7] stitch 임시파일 추적 - Stage 2 끝나면 정리 (디스크 누수 방지).
    _stitch_temp_files = []

    # [v4.7.7-rev2] pre-stitch 함수 - chosen_sub_segments 가 설정된 후 호출 (Pass 1 후 자동 모드 또는 Stage 2 진입 시).
    # 다운스트림 (cropping, jump_cut, Pass 2, CapCut) 은 stitched 클립을 단일 구간으로 처리.
    # Pass 2 도 stitched + cropping + jump_cut 끝난 최종 영상 audio 에서 단일 호출 (좌표 변환 0회).
    def _maybe_apply_prestitch():
        nonlocal video_path, audio_path, total_duration, start_time, end_time
        if not chosen_sub_segments:
            return
        _ss_list = []
        for _s, _e in chosen_sub_segments:
            try:
                _s_f = float(_s); _e_f = float(_e)
            except (TypeError, ValueError):
                continue
            _s_f = max(0.0, min(_s_f, total_duration))
            _e_f = max(0.0, min(_e_f, total_duration))
            if _e_f - _s_f >= 1.0:
                _ss_list.append((_s_f, _e_f))
        _ss_list.sort(key=lambda x: x[0])
        # 겹치는 구간 제거 (이전 end 보다 start 가 작으면 skip)
        _ss_dedup = []
        _last_end = -1.0
        for _s, _e in _ss_list:
            if _s >= _last_end:
                _ss_dedup.append((_s, _e))
                _last_end = _e
        _ss_list = _ss_dedup

        # [v4.7.7] sub_segment 경계 안전 마진 - Gemini 가 단어/문장 도중 끊어도 살릴 수 있도록.
        # start: -0.15초 (앞쪽 약간)
        # end: 일반 segment +0.4초, **마지막 segment 는 +1.5초** (한 생각 완성될 때까지 충분히)
        # 인접 segment 와 겹치지 않게, 영상 길이 안 넘게 클램프.
        # 마지막에 더 큰 버퍼 주는 이유: Gemini 가 마지막 segment 의 end 를 종종 문장 도중에 잡음.
        # 다른 segment 는 다음 segment 와 경계 때문에 +0.4 적정. 마지막은 영상 끝까지 가면 되니 넉넉히 OK.
        _START_BUFFER = 0.15
        _END_BUFFER_NORMAL = 0.4
        _END_BUFFER_LAST = 1.5
        _ss_buffered = []
        _last_idx = len(_ss_list) - 1
        for _i, (_s, _e) in enumerate(_ss_list):
            _is_last = (_i == _last_idx)
            _end_buf = _END_BUFFER_LAST if _is_last else _END_BUFFER_NORMAL
            _new_s = max(0.0, _s - _START_BUFFER)
            # 직전 segment 의 end (buffer 포함) 와 겹치지 않게
            if _ss_buffered:
                _prev_e = _ss_buffered[-1][1]
                if _new_s < _prev_e:
                    _new_s = _prev_e
            _new_e = min(total_duration, _e + _end_buf)
            # 다음 segment 의 start 와 겹치지 않게 (buffered 적용 전 원본 기준 검사)
            if not _is_last and _i + 1 < len(_ss_list):
                _next_s = _ss_list[_i + 1][0]
                if _new_e > _next_s:
                    _new_e = _next_s
            if _new_e - _new_s >= 1.0:
                _ss_buffered.append((_new_s, _new_e))
        if _ss_buffered:
            _lsp_log(f'sub_segments 경계 마진 적용 (last +{_END_BUFFER_LAST}s): '
                     + ', '.join(f'{_s:.1f}~{_e:.1f}s' for _s, _e in _ss_buffered))
            _ss_list = _ss_buffered

        if _ss_list:
            _stitched_video = os.path.join(download_dir, f'{task_id}_stitched.mp4')
            # [v4.7.7] stitched 오디오는 항상 .m4a (aac) - concat filter 가 재인코딩하므로 원본 확장자 유지 의미 없음.
            _stitched_audio = os.path.join(download_dir, f'{task_id}_stitched_audio.m4a')
            _stitch_temp_files.extend([_stitched_video, _stitched_audio])
            _lsp_log(f'sub_segments stitch 시작 - {len(_ss_list)}개 구간: '
                     + ', '.join(f'{_s:.1f}~{_e:.1f}s' for _s, _e in _ss_list))
            _new_total = _stitch_segments(
                ffmpeg_exe, video_path, audio_path, _ss_list,
                _stitched_video, _stitched_audio,
            )
            _lsp_log(f'sub_segments stitch 완료 - 새 길이 {_new_total:.1f}s '
                     f'(원본 {total_duration:.1f}s 에서 {len(_ss_list)}구간 합침)')
            video_path = _stitched_video
            audio_path = _stitched_audio
            total_duration = _new_total
            start_time = 0.0
            end_time = _new_total

    # Stage 2 진입은 chosen_sub_segments 가 함수 인자로 이미 들어옴 → 즉시 stitch.
    # Stage 1 자동 모드는 Pass 1 후 chosen_sub_segments 설정 후 다시 호출 (아래 transcribing 직전).
    if is_stage2:
        _maybe_apply_prestitch()

    try:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=gemini_api_key)

        # [v7.4.8] 2-pass 호출 - Stage 2 에서는 Pass 1 스킵하고 Pass 2 만 실행.
        # Pass 1: 25분 전체 오디오 → best clip start/end 만
        # Pass 2: 잘라낸 60s short clip → utterances+chunks (edu_shorts 와 동일 조건)

        # ─── Pass 1 / 후보 선정 (Stage 2 진입 시 스킵) ──────────────────────
        if not is_stage2:
            # [v4.7.7-rev] Pass 1 = 오디오 전용 (원래 방식 복원).
            # 영상 분석 (영상 통째 / keyframe 샘플링) 시도했으나:
            #   - Gemini 가 영상에 주의 빼앗겨 발화 분석 품질 떨어짐
            #   - 처리 시간 폭증 (5~10배)
            #   - "음성이 짤린다" 등 사용자 만족도 하락
            # 화자 가시성 판단은 로컬 cv2 얼굴 감지 (후보별 speaker_visibility 배지) 로 충분.
            _lsp_log(f'Pass 1 시작 - 오디오({total_duration:.1f}s) 업로드')
            uploaded_file = client.files.upload(file=audio_path)
            waited = 0
            while getattr(uploaded_file.state, 'name', '') == 'PROCESSING':
                if waited > 60:
                    raise RuntimeError('Gemini 오디오 처리 타임아웃 (Pass 1)')
                time.sleep(1); waited += 1
                uploaded_file = client.files.get(name=uploaded_file.name)

            total_min = int(total_duration // 60)
            total_sec = int(total_duration % 60)
            # [v4.7.7] 4가지 조합 분기 - product_mode × edit_mode (직교적, 모두 지원).
            #   (False, single)      = 일반 통째
            #   (False, single_idea) = 일반 + AI 편집 (sub_segments)
            #   (True, single)       = 상품 소개 통째
            #   (True, single_idea)  = 상품 소개 + AI 편집 (NEW)
            if product_mode and edit_mode == 'single_idea':
                # [v4.7.7] 상품 소개 + AI 편집 (조합 모드).
                # 상품 소개 큰 구간 (60~120초) 안에서 임팩트 있는 sub_segments 만 추려 컷편집.
                # 결과: 상품 정보 + sub_segments + edit_idea + 쿠팡 검색어 모두 포함.
                prompt_pass1 = f"""
            당신은 유튜브 쇼츠 편집자이자 쇼핑 큐레이터·컷편집 디렉터입니다.
            첨부된 오디오의 **총 길이는 정확히 {total_duration:.1f}초 ({total_min}분 {total_sec}초)** 입니다.

            영상 안에서 **특정 상품을 소개·추천·리뷰하는 구간 후보 3개**를 찾되,
            각 후보를 그냥 통째로 자르지 말고 컷편집 압축:
              1. 큰 구간 (60~120초) 을 먼저 정합니다 (start_time ~ end_time) - 상품 언급 시작 ~ 마무리.
              2. 그 안에서 **임팩트 있는 sub_segments 2~3개**만 추려서 컷편집.
              3. sub_segments 합산 길이 = 30~60초 (지루한 부분/필러 컷).

            ✅ sub_segments 에 포함:
              - 상품명·브랜드·모델명을 직접 언급하면서 특징/사용법/장점을 설명하는 부분
              - "이거 ○○ 제품인데..." 처럼 구체적 상품 콕 집어 보여주는 부분
              - 사용 후기·비교·추천 멘트가 명확한 부분
            ⚠️ sub_segments 에서 제외:
              - 그냥 가볍게 언급만 하고 지나가는 부분 (구매 의사 결정에 부족)
              - 채널 인사·구독 유도·아웃로
              - 어떤 상품인지 특정이 안 되는 모호한 언급
              - 의미 없는 추임새, 긴 침묵, 반복 필러
              - **노래·가창 위주 구간** (보컬+반주, 라이브 노래, 후렴구 등) — 자막 받아쓰기 시스템이 가사를 정확히 못 잡고 저작권 필터(RECITATION)에도 자주 차단됨. 토크/설명/리뷰 위주 발화 구간만 추천할 것.

            ⚠️ **단어 / 문장 중간 자르기 절대 금지** - sub_segment 의 start/end 는 반드시 **발화의 자연스러운 경계**.
              - 좋은 예: "이거 다이슨 V15 입니다." 같은 한 호흡 발화 통째 (앞뒤 0.2~0.4초 여유)
              - 나쁜 예: "이거 다이슨 V..." 도중 잘림

            ⚠️ 각 후보에는 **brand**, **product_name**, **coupang_search_queries**, **edit_idea** 를 채우세요:
              - **brand**: 브랜드명만 (예: "다이슨", "글로니 더 로데오")
              - **product_name**: 영상에서 들리는 그대로 종합 키워드 (예: "다이슨 V15 디텍트")
              - **coupang_search_queries**: 쿠팡 검색어 후보 2~3개 (배열, 다양한 표기 변형)
                  * 1순위: 가장 specific (브랜드+모델), 2순위: 중간, 3순위: 가장 일반 (브랜드+카테고리)
                  * 모델 번호 (V15, S24 Ultra 등) 영상에 보이거나 언급되면 1순위에 반드시 포함
                  * 영상에 실제 언급/표시된 단어만 사용
                  * 각 query 4~7어절
              - **edit_idea**: 왜 이 sub_segments 들을 골랐는지, 어떤 페이스/흐름을 만들려는지 1~2문장.
                  (예: "상품 소개 도입 → 핵심 기능 시연 → 마무리 추천멘트, 빠른 페이스")

            ⚠️ 모든 시간값은 **반드시 0 이상이고 {total_duration:.1f}초 이하**.
               sub_segments 의 start < end 이고 end ≤ 후보의 end_time.
            후보들은 상품 임팩트 순으로 정렬.

            [출력 — 마크다운/코드펜스 없이 순수 JSON, 다른 키 추가 금지]
            {{
                "candidates": [
                    {{
                        "start_time": 110.0,
                        "end_time": 215.0,
                        "sub_segments": [
                            {{"start": 112.5, "end": 125.0, "reason": "상품 도입"}},
                            {{"start": 145.0, "end": 165.0, "reason": "핵심 기능 시연"}},
                            {{"start": 200.0, "end": 211.0, "reason": "마무리 추천"}}
                        ],
                        "edit_idea": "상품 도입 → 핵심 기능 시연 → 마무리 추천. 빠른 페이스 컷편집.",
                        "brand": "다이슨",
                        "product_name": "다이슨 V15 무선청소기",
                        "coupang_search_queries": [
                            "다이슨 V15 디텍트 무선청소기",
                            "다이슨 V15 정품",
                            "다이슨 무선청소기"
                        ],
                        "reason": "다이슨 V15의 흡입력과 배터리를 직접 시연하며 추천하는 핵심 구간 (군더더기 컷)",
                        "script_preview": "첫 sub_segment 시작부 대사 80~120자 미리보기 (...로 끝내도 OK)"
                    }}
                ]
            }}
                """
            elif product_mode:
                # 상품 소개 모드 - 상품 언급/추천/리뷰 구간 검출 + 상품명 추출
                prompt_pass1 = f"""
            당신은 유튜브 쇼츠 편집자이자 쇼핑 큐레이터입니다.
            첨부된 오디오의 **총 길이는 정확히 {total_duration:.1f}초 ({total_min}분 {total_sec}초)** 입니다.

            영상 안에서 **특정 상품을 소개·추천·리뷰하는 구간 후보 3개 (각각 길이 30~60초)** 를 찾아주세요.

            ✅ 포함해야 할 구간:
              - 상품명·브랜드·모델명을 직접 언급하면서 특징/사용법/장점을 설명하는 구간
              - "이거 ○○ 제품인데..." 처럼 구체적인 상품을 콕 집어 보여주는 부분
              - 사용 후기·비교·추천 멘트가 명확한 부분

            ⚠️ 제외할 구간:
              - 그냥 가볍게 언급만 하고 지나가는 부분 (구매 의사 결정에 부족)
              - 채널 인사·구독 유도·아웃로
              - 어떤 상품인지 특정이 안 되는 모호한 언급
              - **노래·가창 위주 구간** (보컬+반주, 라이브 노래) — 자막 받아쓰기 부정확 + 저작권 필터 차단 위험. 토크/리뷰/설명 위주만 추천할 것.

            ⚠️ **단어/문장 중간 자르기 절대 금지** - start_time 과 end_time 은 반드시 **발화의 자연스러운 경계**.
            발화 시작 직전 0.2~0.4초 여유 두고 시작, 발화 끝난 직후 0.2~0.4초 여유 두고 끝내세요.

            ⚠️ 각 후보에는 **brand**, **product_name**, **coupang_search_queries** 를 채우세요:
              - **brand**: 브랜드명만 (예: "다이슨", "글로니 더 로데오", "닥터지", "삼성")
              - **product_name**: 영상에서 들리는 그대로 종합 키워드 (예: "다이슨 V15 디텍트", "글로니 더 로데오 로우 라이즈 부츠컷")
              - **coupang_search_queries**: 쿠팡에서 이 상품을 찾기 위한 **다양한 검색어 후보 2~3개** (배열).
                  쿠팡 셀러들이 실제로 등록할 만한 표현으로 변형해서 만드세요:
                  * 브랜드 영문 표기/한글 표기 양쪽 (예: "Dyson V15", "다이슨 V15")
                  * 셀러 제품명 패턴 ("다이슨 V15 무선청소기 정품", "다이슨 V15 디텍트 진공청소기")
                  * 브랜드 + 핵심 카테고리만 ("다이슨 청소기")
                  * 마이너 브랜드는 한국어 음차 변형도 포함 ("글로니 GLONNIE", "글로니 진스")
                  * 1순위: 가장 specific (브랜드+모델), 2순위: 중간 specificity, 3순위: 가장 일반 (브랜드+카테고리)
              - 모델 번호 (V15, S24 Ultra, 23년형 등) 영상에 보이거나 언급되면 **반드시 1순위 query 에 포함**
              - 영상에 실제로 언급/표시된 단어만 사용 (임의 추론 금지). 단 표기 변형(영/한, 띄어쓰기)은 OK
              - 각 query 길이는 4~7어절 정도 (너무 길면 쿠팡 검색에 불리)

            ⚠️ 모든 후보의 start_time/end_time 은 **반드시 0 이상이고 {total_duration:.1f}초 이하**여야 합니다.
            후보들은 상품 소개 임팩트 순서로 (가장 매력적인 것이 첫 번째) 정렬해 주세요.

            [출력 — 마크다운/코드펜스 없이 순수 JSON, 다른 키 추가 금지]
            {{
                "candidates": [
                    {{
                        "start_time": 시작시간(초),
                        "end_time": 종료시간(초),
                        "brand": "다이슨",
                        "product_name": "다이슨 V15 무선청소기",
                        "coupang_search_queries": [
                            "다이슨 V15 디텍트 무선청소기",
                            "다이슨 V15 정품",
                            "다이슨 무선청소기"
                        ],
                        "reason": "다이슨 V15의 흡입력과 배터리 성능을 직접 시연하며 추천하는 핵심 구간",
                        "script_preview": "해당 구간 시작부 대사 80~120자 미리보기 (...로 끝내도 OK)"
                    }}
                ]
            }}
                """
            elif edit_mode == 'single_idea':
                # [v4.7.7] 모드 B - 한 큰 구간 안에서 핵심 sub_segments 추출 + 편집 아이디어.
                # 기존 단일 모드와 차이: 60~120초 큰 후보 → Gemini 가 그 안에서 진짜 임팩트 있는
                # sub_segments(5~15초)만 추려서 stitch 하면 결과 영상은 30~60초로 압축됨.
                prompt_pass1 = f"""
            당신은 전문적인 유튜브 쇼츠 편집자이자 컷편집 디렉터입니다.
            첨부된 오디오의 **총 길이는 정확히 {total_duration:.1f}초 ({total_min}분 {total_sec}초)** 입니다.

            시청자의 이목을 끄는 **본 콘텐츠 핵심 구간 후보 3개**를 찾되, 각 후보를 **그냥 통째로 자르지 말고**:
              1. 큰 구간 (60~120초) 을 먼저 정합니다 (start_time ~ end_time).
              2. 그 안에서 **임팩트 있는 sub_segments 만 골라** 컷편집 했을 때 가장 매력적인 결과가 나오도록 추출하세요.
              3. sub_segments 합산 길이는 **30~60초** 사이가 되어야 합니다 (지루한 부분/필러는 컷).

            ⚠️ **sub_segment end 는 화자가 한 생각/문장을 완전히 마친 직후** — 절대 미완 상태에서 끊지 말 것.
              - 좋은 예 (end): "이 부분이 핵심이에요." 까지 완성된 문장 끝 + 0.3~0.5초 여유 후 컷
              - 나쁜 예 1: "이 부분이 핵심이..." 단어 도중 컷
              - 나쁜 예 2: "이 부분이 핵심이에요. 그래서..." 문장은 끝났지만 다음 문장 시작 직후 컷 (이어질 말이 잘림)
              - 나쁜 예 3: "이 부분이 핵심이에요. 그래서 제가 이걸..." 다음 문장 도중 컷
            ⚠️ **sub_segment start 는 발화 시작 직전 0.2~0.4초 여유**.
              - 좋은 예 (start): "이 부분이..." 시작 0.3초 전부터
              - 나쁜 예: "...부분이 핵심이에요" 처럼 첫 단어 도중부터
            ⚠️ 각 sub_segment 는 **완성된 한 호흡/한 생각 단위 (10~25초 권장)** 로 잡으세요.
              - 너무 짧으면 (3~5초) 의미 안 통함 / 너무 길면 (>30초) 중간에 흐름 흐림

            ⚠️ 다음 구간은 sub_segments 에서 **반드시 제외**:
              - 채널 인사·인트로·아웃로
              - 구독·좋아요·알림·후원 호소
              - 광고/협찬/PPL/굿즈 홍보
              - 의미 없는 추임새, 긴 침묵, 반복되는 필러
              - **노래·가창 위주 구간** (보컬+반주가 주가 되는 부분, 라이브 노래, 후렴구 등) — 우리 자막 받아쓰기 시스템이 가사를 정확히 못 받아쓰고 Gemini 저작권 필터(RECITATION)에 차단되는 경우가 많음. 가창 직전/직후 토크는 OK 지만 가창 자체는 sub_segment 에 포함 X.
            ✅ 콘텐츠 본편의 **핵심 메시지·결정적 순간·강한 감정 발화** 만 골라 담으세요 (대화·설명·인터뷰·리뷰 위주).

            ⚠️ **edit_idea**: 각 후보마다, 왜 이렇게 sub_segments 를 잘랐는지 + 어떤 페이스/흐름을 만들려는지를
            짧게 1~2문장으로 설명하세요. (예: "강한 훅으로 시작 → 핵심 주장 → 짧은 마무리, 빠른 페이스")

            ⚠️ 모든 시간값은 **반드시 0 이상이고 {total_duration:.1f}초 이하**.
               sub_segments 의 start < end 이고 end ≤ 후보의 end_time.
            후보들은 임팩트 순서로 (가장 매력적인 것이 첫 번째) 정렬해 주세요.

            [출력 — 마크다운/코드펜스 없이 순수 JSON, 다른 키 추가 금지]
            {{
                "candidates": [
                    {{
                        "start_time": 110.0,
                        "end_time": 215.0,
                        "sub_segments": [
                            {{"start": 112.5, "end": 122.0, "reason": "도입 훅"}},
                            {{"start": 145.0, "end": 158.5, "reason": "핵심 주장"}},
                            {{"start": 200.0, "end": 211.0, "reason": "마무리 임팩트"}}
                        ],
                        "edit_idea": "도입 훅으로 시청자 잡고 → 핵심 주장 강조 → 깔끔한 마무리. 빠른 페이스의 컷편집.",
                        "reason": "이 구간 추천 이유 (한국어 간략히, 본편 내용임을 확인)",
                        "script_preview": "해당 구간 시작부 대사 80~120자 미리보기 (...로 끝내도 OK)"
                    }}
                ]
            }}
                """
            else:
                # 기본 하이라이트 모드 (single, 기존 동작) - 한 구간 통째.
                prompt_pass1 = f"""
            당신은 전문적인 유튜브 쇼츠 편집자입니다.
            첨부된 오디오의 **총 길이는 정확히 {total_duration:.1f}초 ({total_min}분 {total_sec}초)** 입니다.

            시청자의 이목을 끄는 **본 콘텐츠의 핵심 구간 후보 3개 (각각 길이 30~60초)**를 찾아주세요.
            후보 간에는 **시간상 겹치지 않게** 다양한 구간을 추천하세요 (예: 영상 초반/중반/후반 또는 서로 다른 핵심 메시지).

            ⚠️ **end_time 은 화자가 한 생각/문장을 완전히 마친 직후** — 미완 상태에서 끊지 말 것.
              - 좋은 예: 문장 끝 + 0.3~0.5초 여유 후 컷
              - 나쁜 예: 다음 말 이어지는 도중 컷 ("그래서..." 이어지는데 끊김 → 시청자 답답함)
            ⚠️ **start_time 은 발화 시작 직전 0.2~0.4초 여유**.

            ⚠️ 다음 구간은 **반드시 제외**하세요:
              - 채널 인사·자기소개·인트로 (예: "안녕하세요 ○○채널입니다")
              - 구독·좋아요 호소·알림 설정 안내
              - 광고/협찬/PPL/굿즈 홍보 (자기 사업·강의·책·제품 홍보 포함)
              - 다른 영상 보기 권유, 다음 화 예고 (아웃로)
              - 후원 감사 인사
              - **노래·가창 위주 구간** (보컬+반주, 라이브 노래의 후렴구·간주 등) — 자막 받아쓰기 정확도가 본질적으로 낮고 Gemini 저작권 필터(RECITATION)에 차단됨. 노래 직전/직후의 토크 (가창 소개·소감·반응) 는 OK, 가창 자체는 후보에 포함 X.
            ✅ 콘텐츠 본편 (스토리/분석/리뷰/대사/사건의 본 내용 — 대화·인터뷰·설명 위주) 안에서만 선정하세요.

            ⚠️ 모든 후보의 start_time/end_time 은 **반드시 0 이상이고 {total_duration:.1f}초 이하**여야 합니다.
            후보들은 추천도가 높은 순서로 (가장 매력적인 것이 첫 번째) 정렬해 주세요.

            [출력 — 마크다운/코드펜스 없이 순수 JSON, 다른 키 추가 금지]
            {{
                "candidates": [
                    {{
                        "start_time": 시작시간(초),
                        "end_time": 종료시간(초),
                        "reason": "이 구간을 선택한 이유 (한국어 간략히, 본편 내용임을 확인)",
                        "script_preview": "해당 구간 시작부 대사 80~120자 미리보기 (...로 끝내도 OK)"
                    }},
                    {{
                        "start_time": ...,
                        "end_time": ...,
                        "reason": "...",
                        "script_preview": "..."
                    }},
                    {{
                        "start_time": ...,
                        "end_time": ...,
                        "reason": "...",
                        "script_preview": "..."
                    }}
                ]
            }}
                """

            # [v4.7.7] media_resolution=LOW - 영상 입력을 65 토큰/초 (기본 263 토큰/초의 1/4) 로 처리.
            # 화자 가시성 / 시연 화면 / 자료화면 구분에는 LOW 해상도로 충분하고 비용은 4배 절약.
            # [v4.7.7] media_resolution 은 영상 입력에만 적용됨 - keyframe 방식에선 inline image 라 무관.
            # 그러나 SDK 가 받아들이면 두는 게 안전 (혹시 audio 토큰량에 영향 줄 수도).
            _p1_config_kwargs = {
                'response_mime_type': "application/json",
                'temperature': 0.2,
                # [pass1-tokens] max_output_tokens 명시 - SDK 기본값(8192) 으로는 25분 영상 + 후보 3개 × sub_segments 5개씩
                # 응답이 도중 잘려 "Unterminated string" JSON 파싱 에러 발생 (실측 케이스: char 1089 에서 잘림).
                # Pass 2 가 동일하게 32768 쓰고 있어 일관성도 맞춤. flash output 토큰 비용은 무시 가능 수준이라
                # 위험 없이 truncation 자체를 차단 → flash→pro 폴백(고비용) 호출 빈도도 감소.
                'max_output_tokens': 32768,
            }
            # [v4.7.7-rev] media_resolution 옵션은 영상 전용 - 오디오 전용 호출이라 무관하지만 SDK 호환 위해 유지.
            try:
                _p1_config_kwargs['media_resolution'] = types.MediaResolution.MEDIA_RESOLUTION_LOW
            except AttributeError:
                pass

            # [v7.10.0] Pass 1 모델을 처음부터 pro 로 변경 (이전: flash 1차, pro fallback).
            # Why (이전 → 변경): flash 가 reason 은 정확히 묘사하면서 timestamp 만 환각하는
            #   "분산 환각" 케이스가 [bogus-pass1] 검출(시작점 클러스터 패턴)에 안 잡히고 통과되어
            #   사용자가 후보 reason 과 다른 영상 구간을 받는 사고 발생 (2026-05-10 재현).
            # Trade-off: 30분 영상 1회 기준 비용 약 7원 → 100원 (90원 증가, 사용자 BYOK 키 부담).
            #            응답 시간 ~30초 → ~1~2분.
            # _gemini_call_with_fallback 의 backup 은 자동으로 flash 로 떨어짐 (transient 실패 안전망).
            # [v7.6.7] yield from 로 retry 진행 메시지를 SSE 로 노출 (사용자 답답함 해소)
            response_pass1 = yield from _gemini_call_with_fallback(
                client,
                model='gemini-2.5-pro',
                contents=[uploaded_file, prompt_pass1],
                config=types.GenerateContentConfig(**_p1_config_kwargs),
            )
            pass1_text = getattr(response_pass1, 'text', None)
            if not pass1_text:
                _diag1 = _diag_response(response_pass1)
                # [v7.10.0] 메인이 pro 라 같은 pro 재시도. transient 실패 (rate limit, 일시 빈 응답) 1회 더 시도.
                _lsp_log(f'Pass 1 pro 응답 비어있음 ({_diag1}) → pro 1회 더 재시도')
                try:
                    response_pass1 = client.models.generate_content(
                        model='gemini-2.5-pro',
                        contents=[uploaded_file, prompt_pass1],
                        config=types.GenerateContentConfig(**_p1_config_kwargs),
                    )
                    pass1_text = getattr(response_pass1, 'text', None)
                except Exception as _re:
                    _lsp_log(f'Pass 1 pro 재시도 실패: {_re}')

            if not pass1_text:
                _diag2 = _diag_response(response_pass1)
                _lsp_log(f'Pass 1 응답 비어있음 - pro 2회 모두 실패 ({_diag2})')
                # 사용자 친화적 메시지 - RECITATION 이면 영상 콘텐츠 문제임을 명확히
                _user_msg = "Gemini가 영상 분석 결과를 반환하지 않았습니다."
                if 'RECITATION' in _diag2:
                    _user_msg = ("Gemini의 저작권 안전 필터가 작동했습니다 (RECITATION). "
                                 "이 영상의 발화가 학습 데이터와 너무 유사해서 분석이 차단되었습니다. "
                                 "다른 영상으로 다시 시도해 주세요.")
                elif 'SAFETY' in _diag2:
                    _user_msg = ("Gemini의 안전 필터가 작동했습니다 (SAFETY). "
                                 "영상 내용이 안전 정책에 걸릴 수 있는 부분이 있습니다. "
                                 "다른 영상으로 다시 시도해 주세요.")
                raise RuntimeError(f"{_user_msg} (진단: {_diag2})")

            # [v4.7.7-rev3] JSON 파싱 - strict=False 로 제어문자 (\n, \t 등) escape 안 된 응답도 허용.
            # Pro 가 가끔 string 안에 raw control char 를 넣어 응답을 망가뜨림 (Invalid control character 에러).
            # JSON 파싱 자체 실패 시 flash 로 재시도해서 응답 변형 유도.
            try:
                result_data = json.loads(pass1_text, strict=False)
            except json.JSONDecodeError as _je1:
                # [v7.10.0] pro 응답의 JSON 파싱 실패 → pro 1회 더 재시도 (응답 변형 유도).
                _lsp_log(f'Pass 1 pro JSON 파싱 실패 ({_je1}) → pro 재시도')
                try:
                    response_retry = client.models.generate_content(
                        model='gemini-2.5-pro',
                        contents=[uploaded_file, prompt_pass1],
                        config=types.GenerateContentConfig(**_p1_config_kwargs),
                    )
                    pass1_text2 = getattr(response_retry, 'text', None)
                    if pass1_text2:
                        try:
                            result_data = json.loads(pass1_text2, strict=False)
                        except json.JSONDecodeError as _je2:
                            _lsp_log(f'Pass 1 pro 재시도 JSON 파싱도 실패 ({_je2})')
                            raise RuntimeError(
                                f"Gemini 응답을 JSON 으로 해석할 수 없습니다 (제어문자/포맷 오류). "
                                f"같은 영상으로 다시 시도하시거나 다른 영상으로 시도해 주세요. "
                                f"(원인: {_je1})"
                            )
                    else:
                        raise RuntimeError(
                            f"Gemini flash JSON 응답 손상 + pro 재시도 응답 없음. "
                            f"다른 영상으로 시도해 주세요. (원인: {_je1})"
                        )
                except RuntimeError:
                    raise
                except Exception as _re2:
                    _lsp_log(f'Pass 1 pro JSON 재시도 호출 실패: {_re2}')
                    raise RuntimeError(
                        f"Gemini 응답 JSON 손상 + flash 재시도 실패. "
                        f"잠시 후 다시 시도해 주세요. (원인: {_je1})"
                    )
            # [v7.10.0] result_data 가 dict 가 아니라 list (Gemini 가 가끔 top-level 배열로 반환) 인 경우 안전 처리.
            # 이전: list 면 .get 호출에서 'list' object has no attribute 'get' 발생 → RuntimeError 폭발.
            #       (특히 flash 빈 응답 → pro 재시도 시 형식 어긋나는 케이스에서 자주 재현됨)
            if isinstance(result_data, list):
                candidates = result_data
            elif isinstance(result_data, dict):
                candidates = result_data.get('candidates') or []
                if not candidates and result_data.get('start_time') is not None:
                    candidates = [{
                        'start_time': result_data.get('start_time'),
                        'end_time': result_data.get('end_time'),
                        'reason': result_data.get('reason', ''),
                        'script_preview': result_data.get('script', '')[:120],
                    }]
            else:
                candidates = []
            # 각 후보 정규화 + 영상 길이로 클램프
            valid_candidates = []
            for cand in candidates:
                if not isinstance(cand, dict):
                    continue

                # [v4.7.7] sub_segments 파싱 + 검증.
                # 모드 B/C 면 필수, 모드 A 면 응답에 없을 수 있음 → start_time/end_time 으로 폴백.
                _raw_subs = cand.get('sub_segments') or []
                sub_segments = []
                if isinstance(_raw_subs, list):
                    for _ss in _raw_subs:
                        if not isinstance(_ss, dict):
                            continue
                        try:
                            _ss_s = float(_ss.get('start', -1))
                            _ss_e = float(_ss.get('end', -1))
                        except Exception:
                            continue
                        # 영상 길이로 클램프
                        _ss_s = max(0.0, min(_ss_s, total_duration))
                        _ss_e = max(0.0, min(_ss_e, total_duration))
                        if _ss_e - _ss_s < 1.5:  # 1.5초 미만 sub_segment 는 무시
                            continue
                        sub_segments.append({
                            'start': _ss_s,
                            'end': _ss_e,
                            'reason': str(_ss.get('reason', '') or '').strip(),
                        })
                # 시간 순 정렬 + 겹침 검증 (겹치면 제거)
                sub_segments.sort(key=lambda x: x['start'])
                _dedup = []
                _last_end = -1.0
                for _ss in sub_segments:
                    if _ss['start'] >= _last_end:
                        _dedup.append(_ss)
                        _last_end = _ss['end']
                sub_segments = _dedup

                # start_time/end_time 처리 - sub_segments 가 있으면 그 합산 범위로 자동 계산.
                # 없으면 응답의 start_time/end_time 사용 (모드 A).
                if sub_segments:
                    cs = sub_segments[0]['start']
                    ce = sub_segments[-1]['end']
                else:
                    try:
                        cs = float(cand.get('start_time', -1))
                        ce = float(cand.get('end_time', -1))
                    except Exception:
                        continue
                cs = max(0.0, min(cs, max(0.0, total_duration - 10.0)))
                ce = max(cs + 10.0, min(ce, total_duration))
                if ce - cs < 10:
                    continue

                # sub_segments 합산 길이 (실제 stitch 후 쇼츠 길이) 계산
                sub_total = sum(_ss['end'] - _ss['start'] for _ss in sub_segments) if sub_segments else 0.0

                # [v4.7.2] coupang_search_queries 정규화 - 배열만 받음, 각 항목 stripped, 빈 거 제거.
                _raw_queries = cand.get('coupang_search_queries') or []
                if not isinstance(_raw_queries, list):
                    _raw_queries = []
                _coupang_queries = []
                for _q in _raw_queries[:5]:  # 최대 5개까지만
                    _q_str = str(_q or '').strip()
                    if _q_str:
                        _coupang_queries.append(_q_str)
                valid_candidates.append({
                    'start_time': cs,
                    'end_time': ce,
                    'reason': str(cand.get('reason', '') or '').strip(),
                    'script_preview': str(cand.get('script_preview', '') or '').strip(),
                    # [v4.7.7] sub_segments + edit_idea (모드 B/C). 빈 배열/문자열이면 모드 A 동작.
                    'sub_segments': sub_segments,
                    'sub_total_duration': sub_total,
                    'edit_idea': str(cand.get('edit_idea', '') or '').strip(),
                    # [v4.7.2] 상품 모드일 때만 채워짐. 일반 모드에선 빈 문자열/배열.
                    'product_name': str(cand.get('product_name', '') or '').strip(),
                    'brand': str(cand.get('brand', '') or '').strip(),
                    'coupang_search_queries': _coupang_queries,  # 쿠팡 다중 검색어 시도용
                })

            # [bogus-pass1] flash 가 가끔 prompt(30~60초) 무시하고 형식적 짧은 후보(모두 ~10s, 영상 시작부 클러스터) 만 반환.
            # 사고 사례 (2026-05-09 07:10): 6분 영상인데 후보 1.3~11.3 / 3.1~13.1 / 5.2~15.2 (전부 10초, 전부 시작부).
            # 내용(reason/script_preview)은 정상이지만 timestamp 가 헛소리 → 사용자가 어떤 후보 골라도 인트로 구간만 잘림.
            # 검출: (a) 평균 길이 < 20s 또는 (b) 모든 후보가 영상 앞 10% 안 + 길이 거의 동일 (formulaic).
            # 대응: pro 모델로 1회 재시도 → 정상이면 pro 결과 사용, 여전히 의심이면 flash 결과 유지 (사용자에게 노출).
            def _is_bogus_p1(_cands):
                if not _cands or len(_cands) < 2:
                    return False
                if total_duration < 90:  # 짧은 영상은 10초 후보도 정상일 수 있음
                    return False
                _durs = [c['end_time'] - c['start_time'] for c in _cands]
                _starts = [c['start_time'] for c in _cands]
                _avg = sum(_durs) / len(_durs)
                if _avg < 20.0:
                    return True
                _formulaic = (max(_durs) - min(_durs)) < 1.0
                _clustered = all(s < total_duration * 0.1 for s in _starts)
                return _formulaic and _clustered

            if _is_bogus_p1(valid_candidates):
                _bog_durs = [round(c['end_time'] - c['start_time'], 1) for c in valid_candidates]
                _bog_starts = [round(c['start_time'], 1) for c in valid_candidates]
                _lsp_log(f'[bogus-pass1] flash 응답 의심 (시작={_bog_starts}, 길이={_bog_durs}, 영상={total_duration:.1f}s) → pro 재시도')
                try:
                    _resp_pro = client.models.generate_content(
                        model='gemini-2.5-pro',
                        contents=[uploaded_file, prompt_pass1],
                        config=types.GenerateContentConfig(**_p1_config_kwargs),
                    )
                    _pro_text = getattr(_resp_pro, 'text', None)
                    if _pro_text:
                        try:
                            _pro_data = json.loads(_pro_text, strict=False)
                            # [v7.10.0] list/dict 둘 다 안전 처리 (위 result_data 와 동일 패턴)
                            if isinstance(_pro_data, list):
                                _pro_cands_raw = _pro_data
                            elif isinstance(_pro_data, dict):
                                _pro_cands_raw = _pro_data.get('candidates') or []
                            else:
                                _pro_cands_raw = []
                            _pro_valid = []
                            for _c in _pro_cands_raw:
                                if not isinstance(_c, dict):
                                    continue
                                # sub_segments 파싱은 단순화 (pro 도 single 모드는 안 줄 수 있으므로 빈 배열 허용)
                                _ps_raw = _c.get('sub_segments') or []
                                _ps = []
                                if isinstance(_ps_raw, list):
                                    for _ss in _ps_raw:
                                        if not isinstance(_ss, dict):
                                            continue
                                        try:
                                            _ss_s = float(_ss.get('start', -1))
                                            _ss_e = float(_ss.get('end', -1))
                                        except Exception:
                                            continue
                                        _ss_s = max(0.0, min(_ss_s, total_duration))
                                        _ss_e = max(0.0, min(_ss_e, total_duration))
                                        if _ss_e - _ss_s < 1.5:
                                            continue
                                        _ps.append({'start': _ss_s, 'end': _ss_e,
                                                    'reason': str(_ss.get('reason', '') or '').strip()})
                                _ps.sort(key=lambda x: x['start'])
                                if _ps:
                                    cs = _ps[0]['start']; ce = _ps[-1]['end']
                                else:
                                    try:
                                        cs = float(_c.get('start_time', -1))
                                        ce = float(_c.get('end_time', -1))
                                    except Exception:
                                        continue
                                cs = max(0.0, min(cs, max(0.0, total_duration - 10.0)))
                                ce = max(cs + 10.0, min(ce, total_duration))
                                if ce - cs < 10:
                                    continue
                                _pro_valid.append({
                                    'start_time': cs, 'end_time': ce,
                                    'reason': str(_c.get('reason', '') or '').strip(),
                                    'script_preview': str(_c.get('script_preview', '') or '').strip(),
                                    'sub_segments': _ps,
                                    'sub_total_duration': sum(_s['end'] - _s['start'] for _s in _ps),
                                    'edit_idea': str(_c.get('edit_idea', '') or '').strip(),
                                    'product_name': str(_c.get('product_name', '') or '').strip(),
                                    'brand': str(_c.get('brand', '') or '').strip(),
                                    'coupang_search_queries': [],
                                })
                            if _pro_valid and not _is_bogus_p1(_pro_valid):
                                _lsp_log(f'[bogus-pass1] pro 재시도 OK → {len(_pro_valid)}개 정상 후보로 교체')
                                valid_candidates = _pro_valid
                            else:
                                _lsp_log(f'[bogus-pass1] pro 도 의심 패턴 또는 빈 결과 ({len(_pro_valid)}개) → flash 결과 유지')
                        except Exception as _je:
                            _lsp_log(f'[bogus-pass1] pro JSON 파싱 실패: {_je}')
                except Exception as _re:
                    _lsp_log(f'[bogus-pass1] pro 호출 실패: {_re}')

            # [v4.7.7] 상품 모드 fallback - 영상에 상품 언급이 없어 0개 응답 시 일반 하이라이트로 자동 재시도.
            # edit_mode 는 그대로 적용 (single 이면 통째, single_idea 면 AI 편집).
            _used_product_fallback = False
            if product_mode and not valid_candidates:
                _lsp_log('상품 모드 후보 0개 - 영상에 상품 언급 없음으로 판단, 일반 하이라이트로 fallback 재시도')
                if edit_mode == 'single_idea':
                    _fallback_prompt = f"""
            당신은 전문적인 유튜브 쇼츠 편집자이자 컷편집 디렉터입니다.
            첨부된 오디오의 **총 길이는 정확히 {total_duration:.1f}초 ({total_min}분 {total_sec}초)** 입니다.

            시청자의 이목을 끄는 **본 콘텐츠 핵심 구간 후보 3개**를 찾되, 각 후보를 **그냥 통째로 자르지 말고**:
              1. 큰 구간 (60~120초) 을 먼저 정합니다 (start_time ~ end_time).
              2. 그 안에서 **임팩트 있는 sub_segments 만 골라** 컷편집 했을 때 가장 매력적인 결과가 나오도록 추출하세요.
              3. sub_segments 합산 길이는 **30~60초** 사이가 되어야 합니다.

            ⚠️ **단어 / 문장 중간 자르기 절대 금지** - sub_segment start/end 는 반드시 발화 자연스러운 경계.
            ⚠️ 각 sub_segment 는 자연 발화 단위 (5~15초).
            ⚠️ 채널 인사/광고/구독 호소/필러 제외.
            ⚠️ **edit_idea**: 왜 이 sub_segments 를 골랐는지 1~2문장.
            ⚠️ 모든 시간값 0~{total_duration:.1f}초.

            [출력 - 순수 JSON]
            {{
                "candidates": [
                    {{
                        "start_time": 110.0, "end_time": 215.0,
                        "sub_segments": [
                            {{"start": 112.5, "end": 122.0, "reason": "도입 훅"}},
                            {{"start": 145.0, "end": 158.5, "reason": "핵심"}},
                            {{"start": 200.0, "end": 211.0, "reason": "마무리"}}
                        ],
                        "edit_idea": "도입 → 핵심 → 마무리 빠른 페이스",
                        "reason": "추천 이유",
                        "script_preview": "대사 미리보기 80~120자"
                    }}
                ]
            }}
                    """
                else:
                    _fallback_prompt = f"""
            당신은 전문적인 유튜브 쇼츠 편집자입니다.
            첨부된 오디오의 **총 길이는 정확히 {total_duration:.1f}초 ({total_min}분 {total_sec}초)** 입니다.

            시청자의 이목을 끄는 **본 콘텐츠의 핵심 구간 후보 3개 (각각 길이 30~60초)**를 찾아주세요.
            ⚠️ 단어/문장 중간 자르기 금지 - start/end 는 발화 자연스러운 경계 (앞뒤 0.2~0.4초 여유).
            ⚠️ 채널 인사/광고/구독 호소 제외, 본편 내용만.
            ⚠️ 모든 시간값 0~{total_duration:.1f}초.

            [출력 - 순수 JSON]
            {{
                "candidates": [
                    {{"start_time": ..., "end_time": ..., "reason": "...", "script_preview": "..."}}
                ]
            }}
                    """
                # Fallback Gemini 호출
                try:
                    # [v7.6.7] yield from — retry 진행 메시지 SSE 노출
                    response_fb = yield from _gemini_call_with_fallback(
                        client, model='gemini-2.5-pro',
                        contents=[uploaded_file, _fallback_prompt],
                        config=types.GenerateContentConfig(**_p1_config_kwargs),
                    )
                    _fb_text = getattr(response_fb, 'text', None)
                    if _fb_text:
                        _fb_data = json.loads(_fb_text)
                        # [v7.10.0] list/dict 둘 다 안전 처리 (위 result_data 와 동일 패턴)
                        if isinstance(_fb_data, list):
                            _fb_candidates = _fb_data
                        elif isinstance(_fb_data, dict):
                            _fb_candidates = _fb_data.get('candidates') or []
                        else:
                            _fb_candidates = []
                        # 재파싱 (위 valid_candidates 빌드 로직과 동일하지만 product 필드는 비움)
                        for cand in _fb_candidates:
                            if not isinstance(cand, dict):
                                continue
                            _raw_subs = cand.get('sub_segments') or []
                            sub_segments = []
                            if isinstance(_raw_subs, list):
                                for _ss in _raw_subs:
                                    if not isinstance(_ss, dict):
                                        continue
                                    try:
                                        _ss_s = float(_ss.get('start', -1))
                                        _ss_e = float(_ss.get('end', -1))
                                    except Exception:
                                        continue
                                    _ss_s = max(0.0, min(_ss_s, total_duration))
                                    _ss_e = max(0.0, min(_ss_e, total_duration))
                                    if _ss_e - _ss_s < 1.5:
                                        continue
                                    sub_segments.append({
                                        'start': _ss_s, 'end': _ss_e,
                                        'reason': str(_ss.get('reason', '') or '').strip(),
                                    })
                            sub_segments.sort(key=lambda x: x['start'])
                            _dedup = []; _last_end = -1.0
                            for _ss in sub_segments:
                                if _ss['start'] >= _last_end:
                                    _dedup.append(_ss)
                                    _last_end = _ss['end']
                            sub_segments = _dedup
                            if sub_segments:
                                cs = sub_segments[0]['start']
                                ce = sub_segments[-1]['end']
                            else:
                                try:
                                    cs = float(cand.get('start_time', -1))
                                    ce = float(cand.get('end_time', -1))
                                except Exception:
                                    continue
                            cs = max(0.0, min(cs, max(0.0, total_duration - 10.0)))
                            ce = max(cs + 10.0, min(ce, total_duration))
                            if ce - cs < 10:
                                continue
                            sub_total = sum(_ss['end'] - _ss['start'] for _ss in sub_segments) if sub_segments else 0.0
                            valid_candidates.append({
                                'start_time': cs, 'end_time': ce,
                                'reason': str(cand.get('reason', '') or '').strip(),
                                'script_preview': str(cand.get('script_preview', '') or '').strip(),
                                'sub_segments': sub_segments,
                                'sub_total_duration': sub_total,
                                'edit_idea': str(cand.get('edit_idea', '') or '').strip(),
                                'product_name': '', 'brand': '', 'coupang_search_queries': [],
                                '_fallback_from_product': True,
                            })
                        _used_product_fallback = bool(valid_candidates)
                        if _used_product_fallback:
                            _lsp_log(f'Fallback 성공 - 일반 하이라이트 후보 {len(valid_candidates)}개 수신')
                except Exception as _fbe:
                    _lsp_log(f'Fallback 호출 실패: {_fbe}')

            if not valid_candidates:
                if product_mode:
                    raise RuntimeError('상품 소개 구간을 찾지 못했고 일반 하이라이트 fallback 도 실패했습니다. 다른 영상으로 시도해 주세요.')
                raise RuntimeError('Gemini 후보 추천 실패 - 유효한 구간을 찾지 못했습니다.')

            _lsp_log(f'Pass 1 결과 (edit_mode={edit_mode}, product_fallback={_used_product_fallback}): 후보 {len(valid_candidates)}개 수신')
            for i, c in enumerate(valid_candidates):
                _ss_info = ''
                if c.get('sub_segments'):
                    _ss_info = f' | sub_segments {len(c["sub_segments"])}개 합산 {c.get("sub_total_duration", 0):.1f}s'
                _lsp_log(f'  후보{i+1}: {c["start_time"]:.1f}~{c["end_time"]:.1f}s{_ss_info} | {c["reason"][:60]}')

            # [v4.7.7] 후보별 화자/주요 피사체 가시성 점수 - cv2 YuNet 얼굴 감지로 정량 보조 지표 계산.
            # Gemini 의 의도 판단 (Pass 1 영상 LOW 해상도) 결과를 보조하는 0~1 점수.
            # 후보 카드 UI 에 표시되어 사용자가 종합 판단할 수 있게 함.
            # 영상 종류별로 의미 다름 (요리/튜토리얼은 낮을 수 있음 - 사용자가 영상 종류 보고 해석).
            try:
                _vis_log = []
                for c in valid_candidates:
                    if c.get('sub_segments'):
                        _ranges = [(ss['start'], ss['end']) for ss in c['sub_segments']]
                        _scores = _check_face_visibility(video_path, _ranges)
                        # 가중평균 (각 sub_segment 길이 비중)
                        _durs = [(e - s) for s, e in _ranges]
                        _total_dur = sum(_durs)
                        _valid_scores = [(sc, d) for sc, d in zip(_scores, _durs) if sc >= 0]
                        if _valid_scores and _total_dur > 0:
                            _v = sum(sc * d for sc, d in _valid_scores) / sum(d for _, d in _valid_scores)
                        else:
                            _v = -1.0
                    else:
                        _scores = _check_face_visibility(video_path, [(c['start_time'], c['end_time'])])
                        _v = _scores[0] if _scores else -1.0
                    c['speaker_visibility'] = _v
                    _vis_log.append(f'{_v*100:.0f}%' if _v >= 0 else 'N/A')
                _lsp_log(f'  후보별 화자 가시성: {", ".join(_vis_log)}')
            except Exception as _ve:
                _lsp_log(f'화자 가시성 점수 계산 실패 (무시하고 진행): {_ve}')
                for c in valid_candidates:
                    c.setdefault('speaker_visibility', -1.0)

            # [talk-vis-rerank] 토크 모드(single / single_idea) 한정: 화자 가시성 < 50% 후보를 뒷순위로 강등.
            # Why: Gemini 가 "내용은 핵심" 이라 판단해도 화자가 화면에 거의 안 잡히는 구간이면
            #      (1) 시청자 입장에서 토크 콘텐츠로 부적합 (대화 장면이 아님),
            #      (2) smart_crop active speaker 추적이 잡을 사람 없어 무용지물 → 카메라 흔들림.
            #      두 증상의 공통 뿌리.
            # 상품 모드(product_mode) 는 손/제품 클로즈업으로 얼굴 적게 잡히는 게 정상이라 적용 안 함.
            # 드롭이 아니라 재정렬 - 모든 후보 가시성이 낮은 영상도 있을 수 있고, 수동 선택 모드 사용자가
            # 그래도 고르고 싶을 수 있어서 후보 자체는 유지하되 순서만 바꿈.
            # N/A (-1.0, 계산 실패) 는 페널티 X - YuNet 모델 누락 같은 setup 이슈로 후보까지 강등하면 안 됨.
            if not product_mode and len(valid_candidates) > 1:
                _VIS_THRESHOLD = 0.5
                _orig_rank = {id(c): i for i, c in enumerate(valid_candidates)}
                def _rerank_key(c):
                    v = c.get('speaker_visibility', -1.0)
                    if v < 0:
                        below = 0  # 계산 실패 → 중립 (원래 순위 유지)
                    else:
                        below = 1 if v < _VIS_THRESHOLD else 0
                    return (below, _orig_rank[id(c)])
                valid_candidates.sort(key=_rerank_key)
                _new_order_log = []
                for c in valid_candidates:
                    _v = c.get('speaker_visibility', -1.0)
                    _new_order_log.append(f'{_v*100:.0f}%' if _v >= 0 else 'N/A')
                _lsp_log(f'토크 모드 후보 재정렬 (가시성 ≥{int(_VIS_THRESHOLD*100)}% 우선): {", ".join(_new_order_log)}')

            # [v4.7.7] Pass 1 후 cleanup - Gemini 서버의 오디오 파일 + 로컬 keyframe 임시 폴더 삭제.
            try:
                client.files.delete(name=uploaded_file.name)
            except Exception:
                pass

            # [v7.10.0] product_mode 한정 — 후보별 keyframe 1장 추출 후 candidate 에 keyframe_path 저장.
            # Why: 쿠팡 검색 결과 vision rerank (gemini_rerank reference_image_path) 에 사용.
            #      텍스트 매칭만 했을 때 호환 부품/짝퉁이 1순위로 잡히는 사고 방지.
            # 시점: sub_segments 가 있으면 첫 sub_segment 중간 / 없으면 outer span 중앙.
            #      후보 카드 사용자 클릭 → 클라이언트가 path 들고 /api/coupang/search 로 다시 보냄.
            # 저장: {download_dir}/{task_id}_kf_cand{idx}.jpg (작게 — 512px scale, q:v 4).
            if product_mode and valid_candidates:
                try:
                    for _idx, _c in enumerate(valid_candidates):
                        try:
                            _ss_list = _c.get('sub_segments') or []
                            if _ss_list:
                                _ss0 = _ss_list[0]
                                _t = (float(_ss0['start']) + float(_ss0['end'])) / 2.0
                            else:
                                _t = (float(_c['start_time']) + float(_c['end_time'])) / 2.0
                            _t = max(0.1, min(_t, max(0.1, total_duration - 0.1)))
                            _kf_name = f'{task_id}_kf_cand{_idx}.jpg'
                            _kf_path = os.path.join(download_dir, _kf_name)
                            _kf_cmd = [
                                ffmpeg_exe, '-y', '-ss', f'{_t:.2f}', '-i', video_path,
                                '-frames:v', '1', '-vf', 'scale=512:-2',
                                '-q:v', '4', _kf_path,
                            ]
                            _kp = subprocess.run(
                                _kf_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                text=True, encoding='utf-8', errors='replace', timeout=15,
                            )
                            if _kp.returncode == 0 and os.path.exists(_kf_path) and os.path.getsize(_kf_path) > 0:
                                _c['keyframe_path'] = _kf_path
                            else:
                                _c['keyframe_path'] = ''
                        except Exception:
                            _c['keyframe_path'] = ''
                    _kf_ok = sum(1 for _c in valid_candidates if _c.get('keyframe_path'))
                    _lsp_log(f'[v7.10.0] 후보 keyframe 추출: {_kf_ok}/{len(valid_candidates)}개 성공 (vision rerank 용)')
                except Exception as _kfe:
                    _lsp_log(f'[v7.10.0] keyframe 추출 실패 (vision rerank 비활성화로 fallback): {_kfe}')
                    for _c in valid_candidates:
                        _c.setdefault('keyframe_path', '')
            else:
                # product_mode 아니면 keyframe 불필요. 키만 빈 값으로 통일.
                for _c in valid_candidates:
                    _c.setdefault('keyframe_path', '')

            # 수동 선택 모드: 후보 3개를 클라이언트에 반환하고 SSE 종료
            if manual_select:
                _save_stage1_cache(task_id, video_path, audio_path, total_duration, download_dir)
                yield {
                    'status': 'candidates_ready',
                    'task_id': task_id,
                    'total_duration': total_duration,
                    'candidates': valid_candidates,
                }
                return

            # 자동 모드: 첫 번째 후보 (가장 매력적인 것) 자동 선택
            chosen = valid_candidates[0]
            start_time = chosen['start_time']
            end_time = chosen['end_time']
            script_text = chosen['script_preview']
            _lsp_log(f'자동 모드: 첫 번째 후보 선택 → {start_time:.1f}s ~ {end_time:.1f}s')
            # [v4.7.7] 자동 모드 + single_idea (또는 sub_segments 있는 응답): 첫 후보의 sub_segments 를
            # chosen_sub_segments 로 설정해 다운스트림 pre-stitch 가 자동 적용되도록 함.
            # 이전: 자동 모드에선 chosen_sub_segments=None 이라 pre-stitch 미작동 → outer span 으로 자르고 sub_segments 무시.
            # 변경: 후보가 sub_segments 가지면 자동으로 적용 → "단일 + AI 편집 아이디어" 자동 모드 의도대로 동작.
            _auto_subs = chosen.get('sub_segments') or []
            if _auto_subs and not chosen_sub_segments:
                chosen_sub_segments = [(ss['start'], ss['end']) for ss in _auto_subs
                                       if isinstance(ss, dict) and 'start' in ss and 'end' in ss]
                _lsp_log(f'자동 모드 - sub_segments {len(chosen_sub_segments)}개 자동 적용 (single_idea 흐름)')
                # [v4.7.7] 자동 모드 chosen_sub_segments 설정 후 즉시 pre-stitch 적용
                # (Stage 2 는 함수 진입 시 이미 적용됨 - 아래 transcribing 직전엔 중복 호출 방지로 호출 안 함)
                _maybe_apply_prestitch()

        # [v4.7.7-rev2] A안 - Pass 2 를 최종 영상(stitch+smart_crop+jump_cut 끝난 후) 의 audio 에서 호출.
        # 이전 구조: Pass 2 → cropping → jump_cut → 자막 timing 에 offset/keep_ranges 보정 (drift 발생)
        # 변경 구조: cropping → jump_cut → Pass 2 (최종 audio) → 자막 timing 그대로 (drift 0)
        # 효과: 영상 생성기 수준의 sync 정확도 달성.
        # Pass 2 호출 위치는 아래 jump_cut 완료 직후로 옮겨졌음 (yield 'transcribing' 도 거기서).
        utterances_raw = []
        words_raw = []
        legacy_subtitles_raw = []

        # [v4.7.7-rev2] flash 1차 + pro fallback config (Pass 2 가 jump_cut 후로 이동했지만 config 는 여기서 정의해둠).
        _pass2_config = types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.1,
            max_output_tokens=32768,  # [v4.7.7-rev3] 16384 → 32768. 60초+ 영상 words 배열 길어져 잘리는 케이스 대응.
        )

        # [v4.7.7] segment 단위 Pass 2 처리 함수 (병렬화용으로 분리).
        # [v4.7.7-rev2] Pass 2 의 실제 호출은 jump_cut 후 단계로 이동됨.
        # 여기서는 utterances_raw / words_raw 만 빈 리스트로 초기화하고 다음 단계로 넘어감.

    except Exception as e:
        raise RuntimeError(f"Gemini AI 분석 중 오류: {e}")

    # 3. 크롭 및 자르기 (FFmpeg)
    yield {'status': 'cropping'}

    # [v7.4.8] AI 환각 대비 클램프 - Gemini 가 프롬프트 제약을 무시하고 범위 밖 timestamp 를
    # 줄 수 있으므로(이전 사례: 25분 영상에 28-29분 추천) 실제 영상 길이로 강제 보정.
    start_time = max(0.0, min(start_time, max(0.0, total_duration - 10.0)))
    end_time = max(start_time + 10.0, min(end_time, total_duration))
    duration = end_time - start_time

    # 너무 짧거나(<10s) 너무 길면(>90s) 60초 default - 단 영상 길이를 초과 못 함
    if duration < 10 or duration > 90:
        duration = min(60.0, total_duration - start_time)
        if duration < 10:
            # 영상 거의 끝 부분 → 끝에서 역산
            duration = min(60.0, total_duration)
            start_time = max(0.0, total_duration - duration)
        end_time = start_time + duration
        
    # [v7.4.8] segment_suffix 적용 - 다중 segment 처리 시 각 segment 의 출력 경로/CapCut 프로젝트 분리.
    # suffix 가 비어 있으면 (자동/단일 모드) 기존 그대로, suffix 가 있으면 파일/폴더/프로젝트 이름에 붙임.
    suf = f'_{segment_suffix}' if segment_suffix else ''
    cropped_video_path = os.path.join(download_dir, f'{task_id}{suf}_shorts.mp4')

    # [v7.4.8] crop_mode 분기 - smart 모드는 별도 파이프라인(MediaPipe + cv2),
    # center/fit 은 기존 ffmpeg 단일 호출 유지. cropped_video_path 출력 경로는 동일하게 유지하여
    # 하단 capcut_exporter 연동 코드 변경 없이 동작하게 함.
    # [v7.10.0] aspect_ratio 파싱 — '9:16' / '1:1' / '2:3' / '3:4' → (w, h) 튜플
    # crop box width = src_height * aspect_w / aspect_h (위아래 콘텐츠 보존, 좌우만 자름).
    # smart 모드 target: height 1920 고정, width = 1920 * aspect_w / aspect_h (1080/1920/1280/1440).
    try:
        _ar_w, _ar_h = aspect_ratio.split(':')
        _ar_w = int(_ar_w); _ar_h = int(_ar_h)
        if _ar_w <= 0 or _ar_h <= 0:
            raise ValueError
    except Exception:
        _ar_w, _ar_h = 9, 16
    # smart/center 모드 출력 해상도 (height 1920 고정)
    _target_h = 1920
    _target_w = int(round(_target_h * _ar_w / _ar_h))
    # ffmpeg 짝수 강제 (libx264 필수)
    if _target_w % 2: _target_w += 1

    if crop_mode == 'smart':
        try:
            smart_crop_video(
                input_path=video_path,
                output_path=cropped_video_path,
                ffmpeg_exe=ffmpeg_exe,
                start_time=start_time,
                duration=duration,
                target_w=_target_w,
                target_h=_target_h,
                aspect_w=_ar_w,
                aspect_h=_ar_h,
            )
        except Exception as e:
            raise RuntimeError(f"AI 오토 리프레임 처리 중 오류: {e}")
    else:
        # [v4.7.8] raw 모드 - aspect 변환 없이 원본 비율 유지하고 [start, +duration] 만 잘라냄.
        # 캡컷에서 자체 오토 리프레임 메뉴를 적용해보거나 사용자가 직접 비율 조정하는 용도.
        # crop_filter=None 이면 -vf 옵션 자체를 빼서 영상 그대로 패스스루.
        crop_filter = None
        if crop_mode == 'fit':
            # 화면 전체를 넣고 빈 영역은 검정색으로 패딩 (height 1920, width 비율 따라)
            crop_filter = (f"scale={_target_w}:{_target_h}:force_original_aspect_ratio=decrease,"
                           f"pad={_target_w}:{_target_h}:(ow-iw)/2:(oh-ih)/2:black")
        elif crop_mode == 'raw':
            # 원본 비율 유지 - 필터 없이 패스스루
            crop_filter = None
        else:
            # [v7.10.0] 기본 중앙 크롭 - 위아래 보존 (height 그대로) + 좌우만 비율로 잘라냄
            crop_filter = f"crop=ih*{_ar_w}/{_ar_h}:ih"

        # [v7.4.8] 정확 seek - -ss 를 -i 뒤로 옮김 (slow but frame-accurate).
        # 이전: -ss before -i 는 fast seek (~키프레임 정렬, ±1초 오차) → 자막 sync 미스매치 원인.
        # 변경 후: -i 다음 -ss → ffmpeg 가 디코딩하면서 정확히 start_time 에서 자름.
        cmd = [
            ffmpeg_exe, '-y',
            '-i', video_path,
            '-ss', str(start_time),
            '-t', str(duration),
        ]
        if crop_filter:
            cmd += ['-vf', crop_filter]
        cmd += [
            '-c:a', 'aac',
            '-c:v', 'libx264',
            '-preset', 'fast',
            '-crf', '22',
            cropped_video_path
        ]

        # [v7.4.8] cp949 디코드 에러 fix - 윈도우 한국어 환경에서 yt-dlp가 한글 제목으로 저장한
        # 파일경로가 ffmpeg stderr에 UTF-8로 출력되면 text=True 기본 cp949 디코더가 죽음.
        # encoding='utf-8', errors='replace'로 명시하여 안전하게 디코딩.
        process = subprocess.run(
            cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            text=True, encoding='utf-8', errors='replace'
        )
        if process.returncode != 0:
            raise RuntimeError(f"영상 크롭 중 오류 발생: {process.stderr}")

    # [v4.7.7-rev3] 무음 자동 컷 (jump cut) - multi-segment CapCut 모드.
    # 이전: cropped_video_path 를 jump_cut 결과로 in-place swap → 영상 재인코딩 1번 (concat)
    # 변경: cropped_video_path 는 smart_crop 결과 그대로 유지. keep_ranges 만 산출하고
    #       Pass 2 자막용으로 audio-only concat 만 만듦. CapCut export 시 keep_ranges 로
    #       multi-segment 배치 → 영상 concat 재인코딩 0번.
    # Why: 사용자가 CapCut 에서 컷 위치 시각적으로 보이고, segment 별 미세조정 가능.
    keep_ranges_for_subs = None
    cut_audio_path = None  # Pass 2 가 사용할 audio-only concat 파일 경로
    if jump_cut:
        try:
            # [v7.4.8] silencedetect(음량 기반) → VAD(silero, 음성 인식 기반) 으로 전환.
            # BGM 깔린 드라마/영화에서도 사람 목소리만 정확히 감지 → 비-발화 구간 제거.
            # min_silence_duration / silence_threshold_db 는 이제 VAD 의 min_silence_ms / threshold 로 매핑.
            vad_threshold = 0.5
            if silence_threshold_db <= -33:        # 약하게(-35dB) → threshold 살짝 높임 (덜 자름)
                vad_threshold = 0.6
            elif silence_threshold_db >= -27:      # 강하게(-25dB) → threshold 낮춤 (더 잘게 자름)
                vad_threshold = 0.4
            min_silence_ms = int(min_silence_duration * 1000)
            _lsp_log(f'음성 감지 컷(VAD) 시작 - threshold={vad_threshold}, '
                     f'min_silence={min_silence_ms}ms, 입력 길이={duration:.1f}s')
            # [v4.7.7-rev3] video_output=False → audio-only concat 출력 (.m4a)
            cut_audio_path = os.path.join(download_dir, f'{task_id}_shorts_cut_audio.m4a')
            keep_ranges_for_subs = apply_vad_cut(
                input_path=cropped_video_path,
                output_path=cut_audio_path,
                ffmpeg_exe=ffmpeg_exe,
                threshold=vad_threshold,
                min_silence_duration_ms=min_silence_ms,
                min_speech_duration_ms=250,
                video_output=False,
            )
            # 통계 계산
            kept_total = sum(e - s for s, e in keep_ranges_for_subs) if keep_ranges_for_subs else 0
            silence_removed = duration - kept_total
            ratio_pct = (silence_removed / duration * 100) if duration > 0 else 0
            _lsp_log(f'무음 컷 결과 - keep ranges {len(keep_ranges_for_subs)}개, '
                     f'무음 제거 {silence_removed:.1f}s ({ratio_pct:.1f}%), 새 길이 ≈ {kept_total:.1f}s')

            # [v4.7.7-rev3] cropped_video_path 는 swap 안 함. duration 만 cut timeline 기준으로 갱신
            # (다운스트림 자막 clamp / Pass 2 prompt 길이 표기에 영향)
            if kept_total > 0:
                _lsp_log(f'jump cut 후 cut timeline 길이: {kept_total:.2f}s (원본 {duration:.2f}s 유지)')
                duration = kept_total

        except Exception as e:
            # jump cut 실패는 치명적 아님 - 원본 cropped 그대로 사용
            _lsp_log(f'무음 컷 실패 - 원본 영상 그대로 사용: {e}')
            keep_ranges_for_subs = None
            cut_audio_path = None

    # ─── [v4.7.7-rev2] Pass 2 (자막 받아쓰기) - 최종 영상 audio 에서 호출 ────────────────────
    # 이 시점의 cropped_video_path = stitch + smart_crop + jump_cut 모두 끝난 최종 영상.
    # 이 영상의 audio 에서 Pass 2 → timestamp 좌표 = 최종 영상 좌표 → drift 없음 (영상 생성기 수준).
    # _normalize_utterance 는 keep_ranges_remap / SUBTITLE_LEAD_OFFSET 적용 안 함 (좌표 변환 불필요).
    yield {'status': 'transcribing'}

    try:
        # [v4.7.7-rev3] cut_audio_path 가 있으면 (jump_cut multi-segment 모드) 그 audio 직접 사용.
        # cropped_video_path 는 silence 포함된 smart_crop 결과 그대로이므로,
        # cut timeline 좌표 자막을 받으려면 keep_ranges concat 한 cut_audio_path 가 필요.
        if cut_audio_path and os.path.exists(cut_audio_path):
            _final_audio_path = cut_audio_path
            _final_audio_dur = probe_video_duration(ffmpeg_exe, cut_audio_path) or duration
            _fa_proc = type('R', (), {'returncode': 0, 'stderr': ''})()  # success placeholder
            _lsp_log(f'Pass 2 audio = jump_cut audio-only concat ({_final_audio_dur:.1f}s) 사용')
        else:
            _final_audio_dur = probe_video_duration(ffmpeg_exe, cropped_video_path) or duration
            _final_audio_path = os.path.join(download_dir, f'{task_id}_final_audio.m4a')
            # cropped_video_path 의 audio 만 추출 (-vn). 우선 stream copy 시도, 실패 시 aac 재인코딩.
            _fa_proc = subprocess.run([
                ffmpeg_exe, '-y', '-i', cropped_video_path,
                '-vn', '-c:a', 'copy', _final_audio_path,
            ], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
               text=True, encoding='utf-8', errors='replace')
            if _fa_proc.returncode != 0 or not os.path.exists(_final_audio_path):
                _fa_proc = subprocess.run([
                    ffmpeg_exe, '-y', '-i', cropped_video_path,
                    '-vn', '-c:a', 'aac', '-b:a', '128k', _final_audio_path,
                ], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                   text=True, encoding='utf-8', errors='replace')
        if _fa_proc.returncode != 0 or not os.path.exists(_final_audio_path):
            _lsp_log(f'최종 audio 추출 실패 - 자막 없이 진행: {(_fa_proc.stderr or "")[:200]}')
        else:
            _lsp_log(f'Pass 2 시작 - 최종 영상 audio ({_final_audio_dur:.1f}s) 업로드 (drift 없는 sync)')
            _final_uploaded = client.files.upload(file=_final_audio_path)
            _waited = 0
            while getattr(_final_uploaded.state, 'name', '') == 'PROCESSING':
                if _waited > 60:
                    raise RuntimeError('Gemini 오디오 처리 타임아웃 (Pass 2)')
                time.sleep(1); _waited += 1
                _final_uploaded = client.files.get(name=_final_uploaded.name)

            _prompt_pass2 = f"""
            당신은 전문적인 유튜브 쇼츠 편집자·자막 전문가입니다.
            첨부된 짧은 오디오(길이 약 {_final_audio_dur:.1f}초)를 정확하게 받아쓰세요.

            [자막 작성 절차]
            1. **발화 단위(한 호흡으로 말하는 묶음, 보통 2~5초)**로 timeline을 만드세요.
               각 발화에 start(초, **클립 시작 기준 0초부터**), duration(초)을 실제 발화 타이밍으로 입력.
            2. 각 발화 안에서 **chunk(한 줄 자막 단위)**로 분할하세요.
               - 한국어 chunk 권장 길이: ≤{max_chars}자
               - 한국어 분기점: 조사(은/는/이/가/을/를/에/에서/로/와/과) 뒤, 절 끝(연결어미 -고/-며/-지만/-는데)
               - 의미 단위 우선 — 글자수 맞추려고 의미 잘리면 차라리 권장 길이 살짝 초과 OK
            3. 각 chunk의 **weight (0~1)**: 발화 안에서 차지하는 시간 비중. 모든 weight 합 1.0 (또는 정규화 가능).
            4. **words 배열 (필수)**: 어절(띄어쓰기 단위)별 timing 모두 나열.
               - 각 항목: {{"text": "어절", "start": 초, "duration": 초}} (start = 클립 0초 기준)
               - utterances chunks 텍스트 + words 텍스트 이어붙이면 같은 발화 내용.

            ⚠️ chunks 안에는 timestamp X. weight 만 사용.
            ⚠️ utterances start 와 words start 모두 **0초~{_final_audio_dur:.1f}초** 범위.
            ⚠️ 직역 X, 들리는 그대로 표준 한글 표기.

            [혼합 오디오 처리 — 중요]
            - 영상에 BGM/음악이 깔리거나 노래가 나올 수 있음. 가사도 정확히 받아쓸 것.
            - 보컬(가사) 과 대사(말소리) 모두 받아쓰되, 들리는 그대로 한국어로 표기.
            - 단순 BGM·효과음(가사 없는 음악, 박수, 웃음, 환호 등) 은 받아쓰지 말고 무시.
            - 가사·대사가 동시에 들리면 **더 또렷한 쪽** 우선 (보통 보컬이 mix 위에 올라옴).
            - 가사/대사 구분 표시는 하지 말 것 — 자막 출력은 동일.
            - ⚠️ 발음 비슷한 다른 단어로 바꿔쓰지 말 것 (예: '그래서' ↔ '근데' 혼동).
              어절 한 글자 차이가 자막 싱크 정렬을 망가뜨림. 확신 없으면 들리는 그대로.

            [출력 — 마크다운/코드펜스 없이 순수 JSON, 다른 키 추가 금지]
            {{
                "utterances": [
                    {{
                        "start": 0.5, "duration": 3.2,
                        "chunks": [
                            {{"text": "이 칼은", "weight": 0.22}},
                            {{"text": "나 외에는 누구에게도", "weight": 0.45}},
                            {{"text": "가치가 없소", "weight": 0.33}}
                        ]
                    }}
                ],
                "words": [
                    {{"text": "이",       "start": 0.50, "duration": 0.18}},
                    {{"text": "칼은",     "start": 0.71, "duration": 0.45}},
                    {{"text": "나",       "start": 1.20, "duration": 0.12}},
                    {{"text": "외에는",   "start": 1.35, "duration": 0.40}},
                    {{"text": "누구에게도", "start": 1.78, "duration": 0.65}}
                ]
            }}
            """

            try:
                # [pass2-pro] Pass 2 1차 모델: flash → pro 로 승격.
                # Why: 사용자 사이클에서 자막 싱크가 미세하게 어긋났던 root cause 가
                #      flash 의 받아쓰기 부정확 (발음 비슷한 단어 혼동, BGM 위 보컬 분리 약함).
                #      텍스트 한 글자가 틀리면 _align_phrase_words_dp 에서 정렬이 어긋나면서
                #      이후 어절 timestamp 가 줄줄이 밀림 → 자막 chunk 가 0.3~0.8s 씩 흔들림.
                #      Pass 2 audio 는 숏폼 1개 (30~60s) 라 pro 비용 영향 작음 (~10원/숏).
                #      Pass 1 (긴 영상 25분 분석) 은 그대로 flash 유지해서 메인 비용 보존.
                # [v7.5.10] gemini-2.5-pro → gemini-3.1-pro-preview 로 승격 (2026-02-19 출시).
                # Why: 2.5-pro 의 한국어 받아쓰기 정확도 + word timestamp 정확도 둘 다 부족.
                #      텍스트 자체가 화자 발화와 다르게 나오는 케이스 + 캡컷 timeline 과
                #      timestamp 어긋남 둘 다 사용자 보고. 3.1 의 음성 이해 능력 향상에 의존.
                #      모델 ID 출처: ai.google.dev/gemini-api/docs/models/gemini-3.1-pro-preview
                #      ⚠ audio input 지원 여부가 공식 문서에 명시 안 됨 - 호출 실패 시
                #      _gemini_call_with_fallback 이 gemini-2.5-pro 로 자동 회귀.
                #      ⚠ 3 Pro Preview (3.0) 는 2026-03-09 deprecated 상태이므로 사용 금지.
                # [v7.6.7] yield from — retry 진행 메시지 SSE 노출
                response_pass2 = yield from _gemini_call_with_fallback(
                    client, model='gemini-3.1-pro-preview',
                    contents=[_final_uploaded, _prompt_pass2],
                    config=_pass2_config,
                )
                pass2_text = getattr(response_pass2, 'text', None)
                # [pass2-pro] pro 가 비어있을 때 flash 백업 - RECITATION/SAFETY 필터 calibration 이
                # 모델별로 달라서 pro 가 차단해도 flash 가 통과할 수 있음. 부정확하더라도 자막 0개보다 나음.
                if not pass2_text:
                    _p2_diag = _diag_response(response_pass2)
                    _lsp_log(f'Pass 2 pro 응답 비어있음 ({_p2_diag}) → gemini-2.5-flash 백업 시도')
                    try:
                        response_pass2 = client.models.generate_content(
                            model='gemini-2.5-flash',
                            contents=[_final_uploaded, _prompt_pass2],
                            config=_pass2_config,
                        )
                        pass2_text = getattr(response_pass2, 'text', None)
                    except Exception as _e:
                        _lsp_log(f'Flash 백업 실패: {_e}')
                if pass2_text:
                    utterances_raw, words_raw = _parse_utterances_with_repair(pass2_text)

                # [pass2-pro] pro 응답 품질 검증 - 다음 조건 중 하나라도 해당하면 flash 백업 비교:
                #   (1) utterances 0개 (파싱 실패 - JSON 깨짐)
                #   (2) words 0개인데 utterances 는 있음 (JSON 잘림으로 words 배열 통째 누락)
                #   (3) 커버리지 < 80% (응답 중간에 잘려서 후반부 utterance 누락)
                # Why: pro 가 일반적으로 flash 보다 정확하지만, 출력 토큰 한도에서 잘리는 케이스는
                #      오히려 flash 가 더 짧은 응답으로 완성되기도 함. 상호 보완용 백업.
                def _compute_coverage(utts):
                    if not utts:
                        return 0.0
                    try:
                        last = utts[-1]
                        end = float(last.get('start', 0)) + float(last.get('duration', 0))
                        return (end / _final_audio_dur * 100) if _final_audio_dur > 0 else 0.0
                    except Exception:
                        return 0.0
                _pro_coverage = _compute_coverage(utterances_raw)
                _need_retry = (
                    not utterances_raw or
                    (utterances_raw and not words_raw) or
                    _pro_coverage < 80
                )
                if _need_retry:
                    _retry_reason = (
                        '파싱 실패/0개' if not utterances_raw
                        else f'words 누락 (utt {len(utterances_raw)}개, words 0개) - JSON 응답 잘림' if not words_raw
                        else f'커버리지 {_pro_coverage:.0f}% (audio {_final_audio_dur:.1f}s 중 후반 누락)'
                    )
                    _lsp_log(f'Pass 2 pro 응답 불완전 ({_retry_reason}) → gemini-2.5-flash 백업 비교')
                    try:
                        response_flash = client.models.generate_content(
                            model='gemini-2.5-flash',
                            contents=[_final_uploaded, _prompt_pass2],
                            config=_pass2_config,
                        )
                        flash_text = getattr(response_flash, 'text', None)
                        if flash_text:
                            _flash_utts, _flash_words = _parse_utterances_with_repair(flash_text)
                            _flash_coverage = _compute_coverage(_flash_utts)
                            # flash 응답이 더 좋으면 채택 (보통 pro 가 우수하지만 출력 잘림 케이스는 역전 가능)
                            if _flash_utts and (
                                len(_flash_utts) > len(utterances_raw) or
                                (_flash_words and not words_raw) or
                                _flash_coverage > _pro_coverage + 5
                            ):
                                _lsp_log(f'Flash 응답 채택 - utt {len(_flash_utts)}개 (pro {len(utterances_raw)}), '
                                         f'words {len(_flash_words)}개 (pro {len(words_raw)}), '
                                         f'커버리지 {_flash_coverage:.0f}% (pro {_pro_coverage:.0f}%)')
                                utterances_raw, words_raw = _flash_utts, _flash_words
                            else:
                                _lsp_log(f'Flash 응답 더 안 좋음 - pro 결과 유지 (utt {len(_flash_utts)}, words {len(_flash_words)}, cov {_flash_coverage:.0f}%)')
                    except Exception as _e:
                        _lsp_log(f'Flash 백업 호출 실패: {_e}')
                # [v4.7.7-rev3] 진단 로그 - 최종 utterance/word 시간 표시. 응답 잘림 / 후반부 누락 진단용.
                _last_utt_end = 0.0
                if utterances_raw:
                    try:
                        _last = utterances_raw[-1]
                        _last_utt_end = float(_last.get('start', 0)) + float(_last.get('duration', 0))
                    except Exception:
                        pass
                _last_word_end = 0.0
                if words_raw:
                    try:
                        _last_w = words_raw[-1]
                        _last_word_end = float(_last_w.get('start', 0)) + float(_last_w.get('duration', 0))
                    except Exception:
                        pass
                _coverage_pct = (_last_utt_end / _final_audio_dur * 100) if _final_audio_dur > 0 else 0
                _lsp_log(f'Pass 2 결과 (final audio 좌표): utterances {len(utterances_raw)}개 '
                         f'(마지막 utterance end={_last_utt_end:.1f}s, 영상 길이 {_final_audio_dur:.1f}s, 커버리지 {_coverage_pct:.0f}%), '
                         f'words {len(words_raw)}개 (마지막 word end={_last_word_end:.1f}s)')
                if _coverage_pct < 80:
                    _lsp_log(f'⚠️ Pass 2 커버리지 {_coverage_pct:.0f}% - pro 재시도 후에도 미달. 자막 누락 가능.')
            except Exception as _pass2_err:
                _lsp_log(f'Pass 2 실패 (자막 없이 진행): {_pass2_err}')
            finally:
                try: client.files.delete(name=_final_uploaded.name)
                except Exception: pass
            # [v4.7.7-rev3] cut_audio_path 는 silence-snap 단계까지 보존 필요 → 여기서 삭제 X.
            # 별도 _final_audio_path (cut_audio_path 와 다른 임시 파일) 만 삭제.
            if _final_audio_path and _final_audio_path != cut_audio_path:
                try: os.remove(_final_audio_path)
                except Exception: pass
    except Exception as _final_pass2_err:
        _lsp_log(f'최종 Pass 2 단계 오류 (자막 없이 진행): {_final_pass2_err}')

    # [recitation-retry] Pass 2 품질 종합 체크 - RECITATION/실패 시 호출자(app_local.py)가
    # 다음 후보로 자동 retry 가능하게 'pass2_quality_failed' 이벤트 yield 후 early return.
    # force_complete_on_failure=True (마지막 후보 시도) 면 실패해도 CapCut export 진행하여 결과 보존.
    try:
        _last_response_for_check = response_pass2 if 'response_pass2' in locals() else None
        _quality, _quality_reason = _pass2_quality_check(
            _last_response_for_check, utterances_raw, words_raw, _final_audio_dur if '_final_audio_dur' in locals() else duration
        )
    except Exception as _qe:
        _quality, _quality_reason = ('good', '')  # 체크 자체가 실패하면 진행
        _lsp_log(f'Pass 2 품질 체크 자체 오류 (그대로 진행): {_qe}')
    if _quality != 'good':
        _lsp_log(f'Pass 2 품질 체크: {_quality} - {_quality_reason}')
    if _quality != 'good' and not force_complete_on_failure:
        _fr_log = _response_finish_reason(_last_response_for_check) if _last_response_for_check else ''
        _lsp_log(f'Pass 2 quality failed → 호출자에게 retry 요청 (finish_reason={_fr_log})')
        # 클립 임시파일 정리 (다음 후보 retry 시 disk 절약)
        try:
            if cropped_video_path and os.path.exists(cropped_video_path):
                os.remove(cropped_video_path)
        except Exception:
            pass
        for _tmp in _stitch_temp_files:
            try:
                if _tmp and os.path.exists(_tmp):
                    os.remove(_tmp)
            except Exception:
                pass
        yield {
            'status': 'pass2_quality_failed',
            'quality': _quality,
            'reason': _quality_reason,
            'finish_reason': _fr_log,
            'utterances_count': len(utterances_raw),
            'words_count': len(words_raw),
            'audio_duration': float(_final_audio_dur) if '_final_audio_dur' in locals() else float(duration),
        }
        return

    # 4. 캡컷 프로젝트 내보내기 연동
    yield {'status': 'exporting'}
    
    try:
        import shutil
        try:
            from local_app.capcut_exporter import export_to_capcut, _make_text_material, _make_text_segment
        except ImportError:
            from capcut_exporter import export_to_capcut, _make_text_material, _make_text_segment
        
        # CapCut exporter expects a task directory with scenes
        task_dir = os.path.join(download_dir, f'task_{task_id}{suf}')
        os.makedirs(task_dir, exist_ok=True)
        
        # rename/copy cropped video to scene_1_video.mp4 for export_to_capcut
        scene_1_video = os.path.join(task_dir, 'scene_1_video.mp4')
        shutil.copy2(cropped_video_path, scene_1_video)
        
        export_result = export_to_capcut(
            task_dir=task_dir,
            project_name=f"TubeUp Shorts - {task_id}{suf}",
            scene_subtitle_phrases=None,
            global_subtitle_phrases=None,
        )
        
        if not export_result or not export_result.get('success'):
            raise RuntimeError(export_result.get('message', '캡컷 프로젝트 생성 실패'))
            
        capcut_draft_path = export_result.get('draft_path')
        if not capcut_draft_path or not os.path.exists(capcut_draft_path):
            raise RuntimeError("생성된 캡컷 프로젝트 경로를 찾을 수 없습니다.")
            
        # Add subtitles to draft
        draft_content_path = os.path.join(capcut_draft_path, 'draft_content.json')
        with open(draft_content_path, 'r', encoding='utf-8') as f:
            content = json.load(f)

        # [v4.7.7-rev3] multi-segment 확장 - cropped_video_path = smart_crop 결과 (silence 포함, 원본 길이).
        # capcut_exporter 는 단일 video segment (source_timerange=(0, total) → target=(0, total)) 만듦.
        # keep_ranges_for_subs 가 있으면 그 single segment 를 N segment 로 확장:
        #   각 segment 의 source_timerange = 원본 영상의 keep_range 위치
        #   각 segment 의 target_timerange = cut timeline 누적 위치 (sequential)
        # CapCut 이 timeline 위에서 keep_ranges 만 sequential 재생 → silence 자동 제거된 모양.
        # 사용자는 segment 경계 드래그로 컷 미세조정 가능.
        if keep_ranges_for_subs and len(keep_ranges_for_subs) > 1:
            try:
                import copy as _copy_mod
                _video_track = None
                for _tr in content.get('tracks', []):
                    if _tr.get('type') == 'video' and _tr.get('segments'):
                        _video_track = _tr
                        break
                if _video_track and len(_video_track['segments']) == 1:
                    _orig_seg = _video_track['segments'][0]
                    _mat_id = _orig_seg.get('material_id')
                    _new_segs = []
                    _accum_us = 0
                    for _kr_s, _kr_e in keep_ranges_for_subs:
                        _src_start_us = int(_kr_s * 1_000_000)
                        _seg_dur_us = int((_kr_e - _kr_s) * 1_000_000)
                        if _seg_dur_us <= 0:
                            continue
                        _seg = _copy_mod.deepcopy(_orig_seg)
                        _seg['id'] = str(uuid.uuid4())
                        _seg['source_timerange'] = {'start': _src_start_us, 'duration': _seg_dur_us}
                        _seg['target_timerange'] = {'start': _accum_us, 'duration': _seg_dur_us}
                        _seg['render_timerange'] = {'start': 0, 'duration': _seg_dur_us}
                        _accum_us += _seg_dur_us
                        _new_segs.append(_seg)
                    if _new_segs:
                        _video_track['segments'] = _new_segs
                        # video material duration 도 원본 전체 길이 커버하도록 보장
                        # (cropped_video_path = smart_crop 원본이므로 이미 충분하지만, 안전장치)
                        _max_src_end = max(int(_e * 1_000_000) for _, _e in keep_ranges_for_subs)
                        for _vm in content.get('materials', {}).get('videos', []):
                            if _vm.get('id') == _mat_id:
                                if _vm.get('duration', 0) < _max_src_end:
                                    _vm['duration'] = _max_src_end
                                break
                        _lsp_log(f'CapCut multi-segment 확장 완료 - {len(_new_segs)}개 segment '
                                 f'(cut timeline {_accum_us/1_000_000:.2f}s)')
            except Exception as _ms_err:
                _lsp_log(f'multi-segment 확장 실패 (단일 segment 그대로): {_ms_err}')

        track_ko = {"attribute": 0, "flag": 0, "id": str(uuid.uuid4()), "is_default_name": True, "name": "", "segments": [], "type": "text"}
        content['tracks'].append(track_ko)
        if 'texts' not in content['materials']:
            content['materials']['texts'] = []

        # [v7.4.8] Gemini 가 phrase 단위로 잘라준 자막을 정규화 - 절대시간을 클립 상대시간으로 변환,
        # 범위 클램프, 잘못된 항목 제거. 비어 있으면 script_text 단일 자막으로 fallback.
        def _styled_text_material(text):
            m_id = str(uuid.uuid4())
            mt = _make_text_material(m_id, text, is_shorts=True)
            # [v7.4.8] 검은 배경 박스 - 자막 가독성 향상
            mt['background_alpha'] = 0.7
            mt['background_color'] = "#000000"
            mt['text_color'] = "#FFE73A"
            # [v7.4.8] 텍스트 줄바꿈 방지 - text_max_line=1 + 박스 너비 충분히 (CapCut text material 필드)
            mt['text_max_line'] = 1
            try:
                c_obj = json.loads(mt['content'])
                # "#FFE73A" RGB = (1.0, 0.906, 0.227)
                c_obj['styles'][0]['fill']['content']['solid']['color'] = [1.0, 0.906, 0.227]
                # [v7.4.8] 폰트 12 → 10 (한 줄에 8자 한글이 박스 안에 들어가도록 축소)
                c_obj['styles'][0]['size'] = 10.0
                # [v7.4.8] CapCut text background 박스 - 너비를 0.14 → 0.40 으로 키워 두 줄 줄바꿈 회피
                c_obj['styles'][0]['background'] = {
                    'alpha': 0.7, 'color': [0.0, 0.0, 0.0],
                    'height': 0.14, 'horizontal_offset': 0.5,
                    'round_radius': 0.0, 'style': 1,
                    'vertical_offset': 0.5, 'width': 0.14,
                }
                mt['content'] = json.dumps(c_obj, ensure_ascii=False)
                b_obj = json.loads(mt['base_content'])
                b_obj['styles'][0]['size'] = 10.0
                b_obj['styles'][0]['background'] = {
                    'alpha': 0.7, 'color': [0.0, 0.0, 0.0],
                    'height': 0.14, 'horizontal_offset': 0.5,
                    'round_radius': 0.0, 'style': 1,
                    'vertical_offset': 0.5, 'width': 0.14,
                }
                mt['base_content'] = json.dumps(b_obj, ensure_ascii=False)
            except Exception:
                pass
            return m_id, mt

        # [v4.7.2] _split_long 강제 분할 제거 - edu_shorts 와 동일하게 Gemini chunk 그대로 사용.
        # 이전: max_chars 초과 시 글자수 비율로 시간 재분배 → 추가 추정 레이어가 sync 어긋남 유발.
        # 변경: Gemini 가 준 chunk 와 weight 만 신뢰, 강제 분할/시간 재분배 없음.
        normalized = []  # (relative_start_us, dur_us, text)

        # [v4.7.7-rev2] SUBTITLE_LEAD_OFFSET 제거 - Pass 2 가 최종 영상 audio 에서 호출됨 → drift 없음 → 보정 불필요.

        def _normalize_utterance(utt):
            """단일 발화 → normalized 항목들.
            [v4.7.7-rev2] A안 - Pass 2 가 stitch+smart_crop+jump_cut 끝난 최종 영상의 audio 에서 호출됨.
            → utt['start'] 는 이미 최종 영상 좌표 (drift 0). 좌표 변환 불필요.
            DP 정렬 시도 → 성공 시 chunk 별 timestamp 그대로 사용. 실패 시 weight 비율 분배 폴백."""
            try:
                u_start_raw = float(utt.get('start', -1))
                u_dur = float(utt.get('duration', 0))
            except Exception:
                return
            if u_start_raw < 0 or u_dur <= 0:
                return
            u_end_raw = u_start_raw + u_dur

            chunks = utt.get('chunks') or []
            if not isinstance(chunks, list) or not chunks:
                return

            # chunk 텍스트 추출 + weight 정규화 (DP 실패 시 폴백용으로도 필요)
            weights = []
            texts = []
            for c in chunks:
                if not isinstance(c, dict):
                    continue
                txt = str(c.get('text', '')).strip()
                if not txt:
                    continue
                try:
                    w = float(c.get('weight', 1.0))
                except Exception:
                    w = 1.0
                weights.append(max(0.0, w))
                texts.append(txt)
            if not texts:
                return
            total_w = sum(weights) or float(len(weights))
            if total_w <= 0:
                weights = [1.0] * len(texts)
                total_w = float(len(texts))
            norm_w = [w / total_w for w in weights]

            # [v4.7.7-rev2] A안 - Pass 2 가 최종 영상 audio 에서 호출됐으므로 timestamp 가 이미 최종 영상 좌표.
            # → SUBTITLE_LEAD_OFFSET 적용 안 함 (drift 가 없으니 보정 불필요)
            # → keep_ranges_for_subs remap 적용 안 함 (jump_cut 이 이미 audio 에 적용된 결과를 Pass 2 가 봄)
            # ① DP 정렬 시도 (words_raw 가 있으면)
            dp_result = None
            if words_raw:
                dp_result = _align_chunks_to_words(texts, words_raw, u_start_raw, u_end_raw)

            if dp_result:
                # DP 성공 - chunk 별 실제 timestamp 그대로 사용 (좌표 변환 없음)
                for txt, c_start_raw, c_end_raw in dp_result:
                    c_start_rel = c_start_raw
                    c_end_rel = min(duration, c_end_raw)
                    chunk_dur = c_end_rel - c_start_rel
                    if chunk_dur >= 0.3:
                        normalized.append((int(c_start_rel * 1_000_000),
                                           int(chunk_dur * 1_000_000),
                                           txt))
                return

            # ② 폴백: weight 비율 분배 (DP 실패 시) - 좌표 변환 없이 raw 그대로 사용
            u_start_rel = u_start_raw
            u_end_rel = min(duration, u_end_raw)
            actual_dur = u_end_rel - u_start_rel
            if actual_dur < 0.2:
                return

            # [v7.4.8] edu_shorts 와 동일: MIN_CHUNK_DUR(0.5초) 미만이 되면 인접 chunk 와 병합.
            # Gemini 가 너무 잘게 쪼개주면 화면에서 깜빡 떠서 못 읽는 문제 방지.
            n = len(texts)
            if n > 1 and actual_dur / n < MIN_CHUNK_DUR:
                max_n = max(1, int(actual_dur // MIN_CHUNK_DUR))
                if max_n < n:
                    merged_texts = []
                    merged_norm = []
                    group_size = n / max_n
                    idx = 0
                    for g in range(max_n):
                        end_idx = int(round((g + 1) * group_size))
                        end_idx = min(end_idx, n)
                        if end_idx <= idx:
                            end_idx = idx + 1
                        merged_texts.append(' '.join(texts[idx:end_idx]).strip())
                        merged_norm.append(sum(norm_w[idx:end_idx]))
                        idx = end_idx
                    texts, norm_w = merged_texts, merged_norm

            # [v4.7.2] edu_shorts 와 동일 - Gemini chunk + weight 만 사용. 강제 split 없음.
            cursor = u_start_rel
            for txt, nw in zip(texts, norm_w):
                chunk_dur = actual_dur * nw
                if chunk_dur >= 0.3:
                    normalized.append((int(cursor * 1_000_000),
                                       int(chunk_dur * 1_000_000),
                                       txt))
                cursor += chunk_dur

        if isinstance(utterances_raw, list) and utterances_raw:
            for utt in utterances_raw:
                if isinstance(utt, dict):
                    _normalize_utterance(utt)
        elif isinstance(legacy_subtitles_raw, list) and legacy_subtitles_raw:
            # 하위호환: 구 응답이 phrase 단위 start/end 만 있을 때 단일 chunk 발화로 wrap
            for sub in legacy_subtitles_raw:
                if not isinstance(sub, dict):
                    continue
                try:
                    s_abs = float(sub.get('start', -1))
                    e_abs = float(sub.get('end', -1))
                except Exception:
                    continue
                txt = str(sub.get('text', '')).strip()
                if not txt or s_abs < 0 or e_abs <= s_abs:
                    continue
                _normalize_utterance({
                    'start': s_abs,
                    'duration': e_abs - s_abs,
                    'chunks': [{'text': txt, 'weight': 1.0}],
                })

        _lsp_log(f'자막 정규화 완료 - chunk segment {len(normalized)}개 생성 (좌표 변환 없음, 최종 영상 좌표 그대로)')

        # [v4.7.7-rev3] silence-snap - 자막 chunk timing 을 실제 speech boundary 에 정렬.
        # ⚠️ 좌표계 주의: chunks(normalized) 는 CUT TIMELINE (jump_cut 후) 좌표.
        #    cropped_video_path = smart_crop 결과 (원본 timeline, silence 포함) → 좌표계 다름!
        #    cut_audio_path = atrim+concat 결과 (cut timeline) → chunks 와 같은 좌표계 ✓
        # 이전 버그: cropped_video_path 사용 → speech regions 가 원본 timeline → snap 이 chunks 를
        #          엉뚱한 시점으로 옮김 (자막이 음성과 어긋남, 사용자가 본 sync 문제의 원인).
        # 변경: cut_audio_path 사용 → chunks 와 같은 cut timeline 좌표계 → snap 이 정확.
        if normalized:
            try:
                _snap_audio_path = cut_audio_path if (cut_audio_path and os.path.exists(cut_audio_path)) else cropped_video_path
                _speech_regions = _detect_speech_regions_ffmpeg(_snap_audio_path, ffmpeg_exe)
                if _speech_regions:
                    _lsp_log(f'silence-snap 시작 - speech regions {len(_speech_regions)}개 검출 '
                             f'(audio={"cut_audio (cut timeline)" if _snap_audio_path == cut_audio_path else "cropped_video (원본 timeline, fallback)"})')
                    normalized = _snap_chunks_to_speech(normalized, _speech_regions, snap_window_sec=0.2)
            except Exception as _se:
                _lsp_log(f'silence-snap 실패 (그대로 진행): {_se}')

        if normalized:
            # phrase 별로 material+segment 1쌍씩 생성 → 숏폼 자막 효과
            for s_us, d_us, txt in normalized:
                m_id, mat = _styled_text_material(txt)
                seg = _make_text_segment(m_id, s_us, d_us, y_pos=0.0, is_shorts=True)
                content['materials']['texts'].append(mat)
                track_ko['segments'].append(seg)
        elif script_text and script_text.strip():
            # [v4.7.7-rev3] fallback: Pass 2 실패했지만 Pass 1 의 script_text 가 있으면 단일 자막으로 표시.
            # script_text 가 비어있으면 빈 자막 생성하지 않음 (CapCut 에 빈 텍스트 material 만 들어가는 거 방지).
            m_id, mat = _styled_text_material(script_text.strip())
            seg = _make_text_segment(m_id, 0, int(duration * 1_000_000), y_pos=0.0, is_shorts=True)
            content['materials']['texts'].append(mat)
            track_ko['segments'].append(seg)
            _lsp_log('Pass 2 실패 - script_text 단일 자막 fallback 사용')
        else:
            _lsp_log('Pass 2 실패 + script_text 비어있음 - 자막 트랙 비움 (CapCut 에 영상만)')

        with open(draft_content_path, 'w', encoding='utf-8') as f:
            json.dump(content, f, ensure_ascii=False)
            
    except Exception as e:
        import traceback
        print(traceback.format_exc())
        raise RuntimeError(f"캡컷 연동 중 오류: {e}")
        
    # 5. 완료
    def format_time(seconds):
        m = int(seconds // 60)
        s = int(seconds % 60)
        return f"{m:02d}:{s:02d}"
        
    timestamp_str = f"{format_time(start_time)} - {format_time(end_time)}"

    # [v4.7.7] stitch 임시파일 정리 - 디스크 누수 방지.
    # _stitched_video / _stitched_audio 가 여기까지 살아있으면 다운스트림 처리 끝났으므로 안전하게 삭제.
    # cropped_video_path 는 별개 (CapCut 프로젝트에 복사되어 들어가므로 유지).
    for _tmp in _stitch_temp_files:
        try:
            if _tmp and os.path.exists(_tmp):
                os.remove(_tmp)
        except Exception:
            pass

    # [pass2-pro] 타이밍 확인 UI / 편집 모달 자막용 - 최종 자막 chunk 들의 절대 timing 을 응답에 포함.
    # normalized 는 DP 정렬 + silence-snap 거친 자막 (jump_cut 적용된 경우 cut timeline 좌표).
    #
    # [bugfix] 좌표계 불일치 → 편집기 preview 자막 어긋남 수정:
    #   shorts_url 로 보내는 cropped_video_path = smart_crop 결과 (silence 포함, **원본 timeline**).
    #   자막은 cut_audio_path 에서 받아쓰기 → cut timeline 좌표.
    #   두 좌표계가 다르므로, 편집기에서 자막을 cropped_video_path 위에 띄우면 silence 분량만큼
    #   자막이 일찍 사라져 "마지막 자막은 짤린 채로 영상은 silence 구간 더 재생" 사고 발생.
    #   Fix: keep_ranges_for_subs (jump_cut 결과 keep ranges) 로 cut→original 좌표 remap.
    #   CapCut export 는 multi-segment 자체가 keep_ranges 기반이라 영향 없음.
    def _cut_to_original_t(cut_t: float, keep_ranges) -> float:
        """cut timeline 시간 → 원본 timeline 시간. keep_ranges 누적합 기반."""
        if not keep_ranges:
            return cut_t
        cum = 0.0
        for s, e in keep_ranges:
            seg_len = e - s
            if cum + seg_len >= cut_t:
                return s + (cut_t - cum)
            cum += seg_len
        # cut_t 가 전체 cut 길이를 넘는 경우 → 마지막 keep range 끝
        return float(keep_ranges[-1][1])

    subtitle_timeline = []
    _remap_keep = keep_ranges_for_subs if keep_ranges_for_subs else None
    try:
        for _s_us, _d_us, _txt in (normalized or []):
            _s = _s_us / 1_000_000
            _e = (_s_us + _d_us) / 1_000_000
            if _remap_keep:
                _s_o = _cut_to_original_t(_s, _remap_keep)
                _e_o = _cut_to_original_t(_e, _remap_keep)
                _d_o = max(0.05, _e_o - _s_o)
                subtitle_timeline.append({
                    'start': round(_s_o, 3),
                    'duration': round(_d_o, 3),
                    'end': round(_s_o + _d_o, 3),
                    'text': _txt,
                })
            else:
                subtitle_timeline.append({
                    'start': round(_s, 3),
                    'duration': round(_e - _s, 3),
                    'end': round(_e, 3),
                    'text': _txt,
                })
    except Exception:
        subtitle_timeline = []
    timeline_meta = {
        'clip_duration': round(duration, 2) if duration else 0.0,
        'utterances_count': len(utterances_raw) if isinstance(utterances_raw, list) else 0,
        'words_count': len(words_raw) if isinstance(words_raw, list) else 0,
        'chunks_count': len(subtitle_timeline),
    }

    yield {
        'status': 'completed',
        'timestamp': timestamp_str,
        'draft_path': capcut_draft_path,
        'shorts_file': cropped_video_path,
        'subtitle_timeline': subtitle_timeline,
        'timeline_meta': timeline_meta,
    }
