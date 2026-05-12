import os
import re
import json
import time
from youtube_transcript_api import YouTubeTranscriptApi
import google.generativeai as genai


MIN_CHUNK_DUR = 0.5  # 숏츠 가독성: chunk 한 개 최소 노출 시간(초)


def _gemini_call_with_fallback(client, model, contents, config=None):
    """gemini-2.5-flash 호출 + 503/429/UNAVAILABLE 발생 시 gemini-2.5-pro 자동 fallback.
    (video_maker.py의 동명 함수와 동일 동작 — 중복 임포트 회피 위해 복사)"""
    try:
        kwargs = {'model': model, 'contents': contents}
        if config is not None:
            kwargs['config'] = config
        return client.models.generate_content(**kwargs)
    except Exception as e:
        err = str(e)
        is_overload = ('503' in err or '429' in err or 'UNAVAILABLE' in err or 'RESOURCE_EXHAUSTED' in err)
        if is_overload and model != 'gemini-2.5-pro':
            print(f"[EduShorts Gemini Fallback] {model} 실패 → gemini-2.5-pro 시도: {err[:100]}")
            try:
                kwargs = {'model': 'gemini-2.5-pro', 'contents': contents}
                if config is not None:
                    kwargs['config'] = config
                return client.models.generate_content(**kwargs)
            except Exception as e2:
                print(f"[EduShorts Gemini Fallback 실패] gemini-2.5-pro도 안 됨: {str(e2)[:100]}")
                raise
        raise


# [v7.5.11] vocab 매칭 헬퍼 - cross-row 보정 + chunk 단위 배치 둘 다 사용.
def _vocab_norm(s):
    # 공백·구두점 제거, lowercase, 한글/한자/가나/영숫자만 유지
    return re.sub(r'[^0-9a-z぀-ヿ一-鿿가-힯]', '', (s or '').lower())

def _vocab_core(vocab):
    # "拙者(せっしゃ)" → "拙者", "spread (out)" → "spread"
    return re.sub(r'\([^)]*\)', '', vocab or '').strip()

def _vocab_in_text(vocab, text):
    nv = _vocab_norm(_vocab_core(vocab))
    nt = _vocab_norm(text)
    if not nv or not nt:
        return False
    if nv in nt:
        return True
    # 다중 단어 vocab → 가장 긴 토큰만이라도 안에 있으면 매칭으로 인정
    tokens = re.findall(r'[A-Za-z]+|[가-힯]+|[一-鿿]+|[぀-ヿ]+', _vocab_core(vocab))
    if tokens:
        longest = max(tokens, key=len)
        if len(longest) >= 2 and _vocab_norm(longest) in nt:
            return True
    return False


# [v7.5.11] vocab 위치 자동 보정 (cross-item 비파괴 fix).
# 배경: Gemini 가 한 영어 문장을 휴지 기준으로 여러 item 으로 쪼갠 후, vocab 을 해당 문장의
#       FIRST item 에 박는 경향. 결과적으로 실제 단어 위치보다 앞 item 에 vocab 이 떠 있음.
# 방식: 각 항목의 edu_vocab 핵심부가 그 item text(=chunks 합) 안에 없으면, 단어가 진짜
#       등장하는 다른 item 을 찾아 그 쪽으로 이동. 출발 비우고 도착에 박음.
# 안전장치:
#   1) 도착 후보가 여러 개면 출발 item 에 가장 가까운 item 선택
#   2) 도착 item 에 이미 다른 vocab 있으면 건너뜀 (덮어쓰기 금지)
#   3) 어느 item 에도 단어 없으면 그대로 둠 (사용자 드래그 처리)
def _relocate_vocab_to_correct_row(items):
    if not isinstance(items, list) or len(items) < 2:
        return items

    def _row_text(item):
        chunks = item.get('chunks') or []
        return ''.join((c.get('text') or '') for c in chunks)

    moved = 0
    # 사전계산: 각 행의 텍스트 한 번만
    row_texts = [_row_text(it) for it in items]

    for i, item in enumerate(items):
        vocab = (item.get('edu_vocab') or '').strip()
        if not vocab:
            continue
        # 이미 그 행 안에 있음 → 정상
        if _vocab_in_text(vocab, row_texts[i]):
            continue
        # 다른 행 중에서 vocab 단어가 실제 등장하는 행 찾기
        candidates = []
        for j in range(len(items)):
            if j == i:
                continue
            if _vocab_in_text(vocab, row_texts[j]):
                candidates.append(j)
        if not candidates:
            continue  # 어느 행에도 없음 → 사용자가 드래그로 처리
        # 도착 행에 이미 다른 vocab 있으면 후보에서 제외 (덮어쓰기 금지)
        candidates = [j for j in candidates if not (items[j].get('edu_vocab') or '').strip()]
        if not candidates:
            continue
        # 출발 행에 가장 가까운 도착 행 (timestamp 흐름 자연스러움)
        target = min(candidates, key=lambda j: abs(j - i))
        # 이동 (vocab + meaning 한 쌍)
        items[target]['edu_vocab'] = item.get('edu_vocab', '')
        items[target]['edu_meaning'] = item.get('edu_meaning', '')
        item['edu_vocab'] = ''
        item['edu_meaning'] = ''
        moved += 1
    if moved > 0:
        print(f"[EduShorts] vocab 위치 자동 보정 - {moved}개 항목을 단어가 실제 등장하는 행으로 이동")
    return items


def _expand_chunks_to_timeline(items, original_text_lookup=None):
    """
    Gemini가 반환한 항목별 chunks를 펼쳐 master_timeline 행으로 변환.
    items: [{start, duration, chunks:[{text, ko, weight}], edu_vocab, edu_meaning}, ...]
    original_text_lookup(i) -> str: chunks가 비었을 때 폴백용 원문 가져오기 (없으면 빈 문자열).
    """
    master_timeline = []
    for i, item in enumerate(items):
        try:
            start_val = float(item.get('start', 0))
            duration_val = float(item.get('duration', 0))
        except (TypeError, ValueError):
            continue
        if duration_val <= 0:
            continue

        edu_vocab = item.get('edu_vocab', '') or ''
        edu_meaning = item.get('edu_meaning', '') or ''
        chunks = item.get('chunks') or []
        if not chunks or not isinstance(chunks, list):
            fallback_text = ''
            fallback_ko = item.get('ko', '') or ''
            if original_text_lookup is not None:
                try:
                    fallback_text = original_text_lookup(i) or ''
                except Exception:
                    fallback_text = ''
            chunks = [{"text": fallback_text, "ko": fallback_ko, "weight": 1.0}]

        weights = []
        for c in chunks:
            try:
                w = float(c.get('weight', 1))
            except (TypeError, ValueError):
                w = 1.0
            weights.append(max(w, 0.0))
        total_w = sum(weights) or float(len(weights))
        if total_w == 0:
            total_w = 1.0
            weights = [1.0]
        norm = [w / total_w for w in weights]

        # 최소 노출시간 보정
        n = len(chunks)
        if n > 1 and duration_val / n < MIN_CHUNK_DUR:
            max_n = max(1, int(duration_val // MIN_CHUNK_DUR))
            if max_n < n:
                merged_chunks = []
                merged_norm = []
                group_size = n / max_n
                idx = 0
                for g in range(max_n):
                    end_idx = int(round((g + 1) * group_size))
                    end_idx = min(end_idx, n)
                    if end_idx <= idx:
                        end_idx = idx + 1
                    joined_text = ''.join(chunks[k].get('text', '') for k in range(idx, end_idx)).strip()
                    joined_ko = ' '.join((chunks[k].get('ko', '') or '').strip() for k in range(idx, end_idx) if (chunks[k].get('ko', '') or '').strip())
                    merged_chunks.append({"text": joined_text, "ko": joined_ko})
                    merged_norm.append(sum(norm[idx:end_idx]))
                    idx = end_idx
                chunks, norm = merged_chunks, merged_norm

        # [v7.5.11] vocab 을 그 단어가 실제 등장하는 chunk 에 박기 (이전: 무조건 첫 chunk).
        # Why: 한 item 이 여러 chunk 로 분할되면서 vocab 이 진짜 단어 위치보다 앞 chunk 에 떠 있던 버그.
        #      예: chunks = ["A German soldier was once caught", "eating bread", "raised suspicion."]
        #           edu_vocab = "suspicion" → 이전엔 첫 chunk("A German...") 에 박힘 ❌
        #           → 단어 실제 등장 chunk(2번째 인덱스) 에 박는 게 정답
        # 매칭 실패 시 첫 chunk 에 박음 (기존 동작 유지, 안전망)
        target_chunk_idx = 0
        if edu_vocab:
            for k, c in enumerate(chunks):
                if _vocab_in_text(edu_vocab, c.get('text', '')):
                    target_chunk_idx = k
                    break

        cursor = start_val
        for j, c in enumerate(chunks):
            c_dur = duration_val * norm[j]
            master_timeline.append({
                "start": cursor,
                "duration": c_dur,
                "en": (c.get('text', '') or '').strip(),
                "ko": (c.get('ko', '') or '').strip(),
                "edu_vocab": edu_vocab if j == target_chunk_idx else '',
                "edu_meaning": edu_meaning if j == target_chunk_idx else ''
            })
            cursor += c_dur

    return master_timeline


def get_cache_key(url):
    """URL에서 안정적인 캐시 키 생성. YouTube면 video_id(11자), 그 외 플랫폼은 URL의 md5 앞 12자."""
    import hashlib
    yt_id = extract_video_id(url) if url else None
    if yt_id:
        return yt_id
    return hashlib.md5((url or '').encode('utf-8')).hexdigest()[:12]


def download_youtube_audio(url, output_dir):
    """yt_dlp가 지원하는 모든 플랫폼(YouTube/TikTok/Instagram Reels 등)에서 오디오만 다운로드.
    Gemini 멀티모달 입력용. 반환: 다운로드된 오디오 파일 절대경로."""
    import yt_dlp
    import imageio_ffmpeg
    os.makedirs(output_dir, exist_ok=True)
    out_template = os.path.join(output_dir, 'audio.%(ext)s')
    ydl_opts = {
        'format': 'bestaudio[ext=m4a]/bestaudio/best',
        'outtmpl': out_template,
        'quiet': True,
        'no_warnings': True,
        'ffmpeg_location': imageio_ffmpeg.get_ffmpeg_exe(),
    }
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        ydl.download([url])

    for ext in ('m4a', 'webm', 'opus', 'mp3', 'mp4', 'aac'):
        path = os.path.join(output_dir, f'audio.{ext}')
        if os.path.exists(path):
            return path
    # 어떤 확장자든 한 개라도 있으면 그걸 반환
    for f in os.listdir(output_dir):
        if f.startswith('audio.'):
            return os.path.join(output_dir, f)
    raise Exception('오디오 다운로드 실패 (출력 파일을 찾을 수 없음)')


def extract_audio_from_video_file(video_path, output_dir):
    """[v7.4.2] 사용자가 업로드한 로컬 영상 파일에서 ffmpeg로 오디오만 추출.
    URL 다운로드 흐름과 동일한 캐시 디렉토리 구조(audio.m4a)를 만들어
    extract_timeline_from_audio_with_gemini()를 그대로 재사용 가능하게 함.
    반환: 추출된 오디오 파일 절대경로."""
    import imageio_ffmpeg
    import subprocess
    os.makedirs(output_dir, exist_ok=True)
    audio_path = os.path.join(output_dir, 'audio.m4a')
    if os.path.exists(audio_path):
        return audio_path
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    # -vn: 비디오 제거, -acodec aac: m4a 호환, -b:a 128k: Gemini 분석에 충분한 음질
    cmd = [
        ffmpeg, '-y', '-i', video_path,
        '-vn', '-acodec', 'aac', '-b:a', '128k',
        audio_path,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding='utf-8', errors='replace')
    if proc.returncode != 0 or not os.path.exists(audio_path):
        raise Exception(f'ffmpeg 오디오 추출 실패: {proc.stderr[-500:]}')
    return audio_path


def _build_edu_prompt(direction: str, target_lang: str) -> str:
    """[v7.4.4] 방향/대상언어에 맞춰 Gemini 프롬프트를 동적 생성.

    direction:
      - 'foreign_to_ko' (영상 수입): 해외 음성 → 한국어 번역 + 단어장(원문→한국어 뜻)
      - 'ko_to_foreign' (영상 수출): 한국어 음성 → target_lang 번역 + 단어장(한국어→외국어 뜻)
    target_lang: 'en' | 'ja' | 'zh' | 'es'  (수출 모드일 때만 의미)

    Why: 기존 프롬프트가 "한국 학습자용"으로 하드코딩되어 있어 한국 콘텐츠를
    외국어 학습자에게 노출하는 양방향 활용이 불가능했음.
    How to apply: 출력 JSON 스키마(en/ko 필드명)는 호환성 위해 유지하되,
    의미만 [원문/번역]으로 재정의. CapCut 자막 트랙·테이블 렌더링 코드 무수정.
    """

    # 데이터 필드 의미: 'en' = 원문(들리는 그대로), 'ko' = 번역(학습자 모국어).
    # 필드명은 레거시 호환을 위해 유지함.
    if direction == 'ko_to_foreign':
        target_label = {
            'en': '영어(English)',
            'ja': '일본어(日本語)',
            'zh': '중국어 간체(简体中文)',
            'es': '스페인어(Español)',
        }.get(target_lang, '영어(English)')

        # 학습자 페르소나(=대상 언어 사용자가 한국어를 배우는 입장) + chunk 가이드
        # [v7.5.11] chunk 길이 2배 확대 (사용자 피드백: 너무 짧게 잘려서 원문 가독성 떨어짐)
        target_chunk_rule = {
            'en': '영어 chunk 권장 길이: ≤12단어. 동사구·전치사구 경계에서 분할.',
            'ja': '일본어 chunk 권장 길이: ≤28자. 조사(は/が/を/に/で/と/て/けど/ので) 뒤에서 분할.',
            'zh': '중국어 chunk 권장 길이: ≤20자. 의미 단위(주어/술어/목적어 경계)에서 분할.',
            'es': '스페인어 chunk 권장 길이: ≤12단어. 동사구·전치사구 경계에서 분할.',
        }.get(target_lang, '영어 chunk 권장 길이: ≤12단어.')

        vocab_format = {
            'en': '영어는 단어/숙어 형태. 예: "go through"',
            'ja': '일본어는 "한자(요미가나)" 형식. 예: "拙者(せっしゃ)"',
            'zh': '중국어는 "汉字(병음)" 형식. 예: "你好(nǐ hǎo)"',
            'es': '스페인어는 단어/숙어. 명사는 성(性) 표기 권장. 예: "el coche"',
        }.get(target_lang, '영어 단어/숙어')

        example_block = {
            'en': '''[
  {
    "start": 0.5,
    "duration": 3.2,
    "chunks": [
      {"text": "이 칼은", "ko": "This sword", "weight": 0.22},
      {"text": "나 외에는 누구에게도", "ko": "to anyone but me", "weight": 0.45},
      {"text": "가치가 없소.", "ko": "is worthless.", "weight": 0.33}
    ],
    "edu_vocab": "worthless",
    "edu_meaning": "(adj.) having no value or use; useless"
  }
]''',
            'ja': '''[
  {
    "start": 0.5,
    "duration": 3.2,
    "chunks": [
      {"text": "이 칼은", "ko": "この刀は", "weight": 0.22},
      {"text": "나 외에는 누구에게도", "ko": "私以外の誰にも", "weight": 0.45},
      {"text": "가치가 없소.", "ko": "価値がない。", "weight": 0.33}
    ],
    "edu_vocab": "価値(かち)",
    "edu_meaning": "value; worth — (名) something\'s usefulness or importance"
  }
]''',
            'zh': '''[
  {
    "start": 0.5,
    "duration": 3.2,
    "chunks": [
      {"text": "이 칼은", "ko": "这把刀", "weight": 0.22},
      {"text": "나 외에는 누구에게도", "ko": "对除我之外的任何人", "weight": 0.45},
      {"text": "가치가 없소.", "ko": "都毫无价值。", "weight": 0.33}
    ],
    "edu_vocab": "价值(jià zhí)",
    "edu_meaning": "value; worth — (n.) the importance or usefulness of something"
  }
]''',
            'es': '''[
  {
    "start": 0.5,
    "duration": 3.2,
    "chunks": [
      {"text": "이 칼은", "ko": "Esta espada", "weight": 0.22},
      {"text": "나 외에는 누구에게도", "ko": "para nadie excepto yo", "weight": 0.45},
      {"text": "가치가 없소.", "ko": "no tiene valor.", "weight": 0.33}
    ],
    "edu_vocab": "el valor",
    "edu_meaning": "(m.) value, worth"
  }
]''',
        }.get(target_lang)

        return f"""
당신은 한국 콘텐츠를 {target_label} 학습자에게 소개하는 베테랑 번역가·언어 강사입니다. 첨부된 짧은 한국어 오디오(숏츠 음성)를 들으며 학습 자막 데이터를 만들어주세요.

[처리 절차]
1. 한국어 음성을 정확히 받아쓰세요 — 들리는 그대로(의역 X), 표준 한글 표기. 사투리·구어체도 가능한 한 음운 그대로 표기하되 학습자가 읽을 수 있도록 표준어 대응형도 고려.
2. 발화 단위로 timeline을 만드세요. 각 항목에 start(초), duration(초)을 실제 발화 타이밍으로 입력. 발화가 짧게 끊기면 의미가 통하는 단위로 묶고, 너무 길면 자연스러운 휴지(쉼) 지점에서 분리.
3. 각 항목에 [STEP A: 자연 {target_label} 번역 → STEP B: chunk 분할] 적용.

[STEP A — 자연 {target_label} 번역]
- 직역 절대 금지. {target_label} 원어민이 실제로 말할 법한 표현으로.
- 톤 일치: 사극·옛말은 격식체·고풍 어휘, 일상 회화는 친근 구어체, 임팩트 멘트는 짧고 단호하게.
- 한국어 특유의 어미 중첩·존비법 차이는 {target_label} 답게 정리. 한국 관용구는 등가 표현으로.
- 의미만 살아 있으면 어순·문장 분할 자유롭게.

[STEP B — chunk 분할 (숏츠 가독성)]
- 한국어 chunk 권장 길이: ≤28자  (v7.5.11: 짧게 끊기던 문제 → 2배 완화)
- {target_chunk_rule}
- 한국어 분기점: 조사(은/는/이/가/을/를/에/에서/로/와/과) 뒤, 절 끝(연결어미 -고/-며/-지만/-는데).
- 원문/{target_label} chunk는 순서·의미가 1:1 대응 ({target_label} 어순이 다르면 의미 단위 재정렬해 자연스럽게).
- 짧은 발화는 chunks 1개.

[edu_vocab / edu_meaning] — ⚠️ 매우 중요
- 항목당 최대 1개. 학습자가 알면 유용한 {target_label} 단어/표현을 골라서 채움.
- 형식: edu_vocab = {vocab_format}. edu_meaning = 그 단어의 {target_label} 정의 또는 영어 정의 (학습자 친화).
- ⚠️⚠️ [v7.5.11] **edu_vocab 은 반드시 "이 항목 자체의 text 필드 안에 실제로 등장하는 단어/표현"** 이어야 함.
  ❌ 다른 항목(이전/다음 행)에서 단어 빌려와 끼워넣기 절대 금지.
  ❌ text 에 없는 동의어·유사 표현으로 바꿔치기 금지.
  Why: 이전 빌드에서 "raise suspicion" 이 그 표현을 포함하지 않은 다른 행의 vocab 으로 박혀
       사용자가 캡컷에서 음성-자막-단어장이 어긋난다고 보고. 학습 의미 자체가 깨짐.
- ⚠️ [v7.5.10] **모든 항목**에 edu_vocab/edu_meaning 을 채우세요 (사용자가 UI 에서 골라 쓰는 후보 풀 제공 목적).
  단, **이 행 text 안에 학습 가치 있는 단어/표현이 진짜 없는 경우** (단순 감탄사·인사말·짧은 연결어)
  → edu_vocab 빈 문자열 허용. 다른 행에서 빌려오느니 빈 셀이 정답.
- 우선순위: (1) text 안 핵심 어휘 → (2) text 안 관용·구어 표현 → (3) text 안 한자/문법 포인트.
- 모두 검토했는데 정말 학습 가치 0 인 행만 빈 문자열.

[출력 — 마크다운/코드펜스 없이 순수 JSON 배열만]
[ 각 항목의 "text" = 한국어 원문(들리는 그대로), "ko" = {target_label} 번역 ← ⚠️ 필드명은 "ko"이지만 내용은 {target_label} ]
{example_block}
"""

    # 기존 동작(영상 수입: 해외 음성 → 한국어)
    return """
당신은 한국 유튜브 채널의 베테랑 외국어 강사·번역가입니다. 첨부된 짧은 오디오(숏츠 음성)를 들으며 학습 자막 데이터를 만들어주세요.

[처리 절차]
1. 음성을 정확히 받아쓰세요 — 들리는 그대로(의역 X)이되, 일본어는 적절한 한자/가나 혼합으로, 영어는 정확한 단어로 표기. 동음이의어는 발음·억양·앞뒤 문맥으로 정확히 판별.
2. 발화 단위로 timeline을 만드세요. 각 항목에 start(초), duration(초)을 실제 발화 타이밍으로 입력. 발화가 짧게 끊기면 의미가 통하는 단위로 묶고, 너무 길면 자연스러운 휴지(쉼) 지점에서 분리.
3. 각 항목에 [STEP A: 자연 번역 → STEP B: chunk 분할] 적용.

[STEP A — 자연 한국어 번역]
- 직역 절대 금지. 한국어 원어민이 실제로 말할 법한 표현으로.
- 톤 일치: 사극·옛말은 격식 옛말체("~없소", "~이오"), 일상 회화는 친근 구어체("~네요", "~예요"), 임팩트 멘트는 짧고 단호하게.
- 일본어 특유의 군더더기("~ということ", 중복 조사 등)는 한국어답게 정리. 영어 관용구는 한국식 등가 표현으로.
- 어미·조사가 어색하면 과감히 의역. 의미만 살아 있으면 OK.

[STEP B — chunk 분할 (숏츠 가독성)]
- 한 chunk 권장 길이: 일본어 ≤24자, 영어 ≤10단어, 한국어 ≤28자  (v7.5.11: 2배 완화)
- 분기점: 일본어 조사·접속조사 뒤(は/が/を/に/で/と/て/けど/ので), 절 끝(연용형+、); 영어 동사구·전치사구 경계.
- 한국어 chunks를 모두 이어붙이면 STEP A의 자연 번역과 거의 같아야 함.
- 원문/한국어 chunk는 순서·의미가 1:1 대응 (한국어 어순이 다르면 의미 단위 재정렬해 자연스럽게).
- 짧은 발화는 chunks 1개.

[edu_vocab / edu_meaning] — ⚠️ 매우 중요
- 항목당 최대 1개. 일본어는 "한자(요미가나)" 형식, 영어는 영단어.
- ⚠️⚠️ [v7.5.11] **edu_vocab 은 반드시 "이 항목 자체의 text 필드 안에 실제로 등장하는 단어/표현"** 이어야 함.
  ❌ 다른 항목(이전/다음 행)에서 단어 빌려와 끼워넣기 절대 금지.
  ❌ text 에 없는 동의어·유사 표현으로 바꿔치기 금지.
  Why: 이전 빌드에서 "raise suspicion" 이 그 표현을 포함하지 않은 다른 행의 vocab 으로 박혀
       사용자가 캡컷에서 음성-자막-단어장이 어긋난다고 보고. 학습 의미 자체가 깨짐.
- ⚠️ [v7.5.10] **모든 항목**에 edu_vocab/edu_meaning 을 채우세요 (사용자가 UI 에서 골라 쓰는 후보 풀 제공 목적).
  단, **이 행 text 안에 학습 가치 있는 단어/표현이 진짜 없는 경우** (단순 감탄사·인사말·짧은 연결어)
  → edu_vocab 빈 문자열 허용. 다른 행에서 빌려오느니 빈 셀이 정답.
- 우선순위: (1) text 안 핵심 어휘 → (2) text 안 관용·구어 표현 → (3) text 안 한자/문법 포인트.
- 모두 검토했는데 정말 학습 가치 0 인 행만 빈 문자열.

[출력 — 마크다운/코드펜스 없이 순수 JSON 배열만]
[
  {
    "start": 0.5,
    "duration": 3.2,
    "chunks": [
      {"text": "その刀は", "ko": "이 칼은", "weight": 0.22},
      {"text": "拙者以外の者には", "ko": "나 외에는 누구에게도", "weight": 0.45},
      {"text": "何の価値もござらん。", "ko": "가치가 없소.", "weight": 0.33}
    ],
    "edu_vocab": "拙者(せっしゃ)",
    "edu_meaning": "(옛말) 저, 본인 (남자가 자신을 낮춰 부르는 말)"
  }
]
"""


def extract_timeline_from_audio_with_gemini(audio_path, api_key, direction='foreign_to_ko', target_lang='en'):
    """
    오디오 파일을 Gemini 멀티모달에 직접 업로드해서:
    - 정확한 받아쓰기 (YouTube ASR 거치지 않음)
    - 방향에 맞는 자연 번역 (foreign_to_ko: 한국어 / ko_to_foreign: target_lang)
    - 의미단위 chunk 분할
    - 핵심 어휘 추출
    한 번에 처리한 master_timeline을 반환.

    [v7.4.4] direction/target_lang 추가 — 영상 수입(기본) / 영상 수출 분기.
    """
    if not api_key:
        raise Exception("Gemini API Key가 필요합니다.")

    # 신규 google-genai SDK 필수 (File API + 멀티모달용). 구버전 google.generativeai는 Client 없음.
    try:
        from google import genai as new_genai
    except ImportError as e:
        raise Exception(f"google-genai SDK가 설치되어 있지 않습니다: {e}")

    client = new_genai.Client(api_key=api_key)

    audio_file = client.files.upload(file=audio_path)
    # 처리 완료 대기
    waited = 0
    while getattr(audio_file.state, 'name', '') == 'PROCESSING':
        if waited > 60:
            raise Exception('Gemini 오디오 처리 타임아웃 (60초)')
        time.sleep(1)
        waited += 1
        audio_file = client.files.get(name=audio_file.name)
    if getattr(audio_file.state, 'name', '') == 'FAILED':
        raise Exception('Gemini 오디오 처리 실패')

    # [v7.4.4] 방향/대상언어에 따라 프롬프트 동적 생성 (영상 수입/수출 분기)
    prompt = _build_edu_prompt(direction, target_lang)

    try:
        # JSON 모드 강제 — Gemini가 valid JSON만 출력하도록 SDK 레벨에서 보장
        try:
            from google.genai import types as gtypes
            gen_config = gtypes.GenerateContentConfig(
                temperature=0.4,
                response_mime_type='application/json',
            )
        except Exception:
            gen_config = {'temperature': 0.4, 'response_mime_type': 'application/json'}

        # [v7.5.11] gemini-2.5-flash → gemini-3.1-pro-preview 로 승격 (audio 받아쓰기 + timestamp).
        # Why: flash 의 한국어/영어 받아쓰기 + word timestamp 정확도 둘 다 부족.
        #      음성-자막-단어장이 어긋나는 핵심 원인. 롱→숏과 동일 처방.
        #      비용: ~₩5/숏 → ~₩75/숏 (15배). 절대값 작음. 정확도 vs 비용 trade-off 정확도 승.
        #      fallback overload 시 _gemini_call_with_fallback 이 자동으로 gemini-2.5-pro 로 회귀.
        response = _gemini_call_with_fallback(
            client,
            model='gemini-3.1-pro-preview',
            contents=[audio_file, prompt],
            config=gen_config
        )
        response_text = (response.text or '').strip()
        # JSON 모드여도 안전하게 코드펜스 제거 시도
        if response_text.startswith('```'):
            response_text = response_text.replace('```json', '').replace('```', '').strip()

        try:
            items = json.loads(response_text)
        except json.JSONDecodeError as je:
            # 디버그용 원본 저장
            try:
                debug_path = os.path.join(os.path.dirname(audio_path), '_gemini_raw_response.txt')
                with open(debug_path, 'w', encoding='utf-8') as f:
                    f.write(response_text)
                print(f"[EduShorts] Gemini 응답 JSON 파싱 실패. 원본 저장: {debug_path}")
            except Exception:
                debug_path = None

            # 복구 시도: 마지막 완전한 } 위치까지 자르고 ] 닫기
            cleaned = response_text
            if cleaned.startswith('[') and not cleaned.rstrip().endswith(']'):
                last_brace = cleaned.rfind('}')
                if last_brace > 0:
                    cleaned = cleaned[:last_brace + 1] + '\n]'
            try:
                items = json.loads(cleaned)
                print(f"[EduShorts] JSON 복구 성공 (마지막 완전 항목까지 잘라 파싱)")
            except Exception:
                hint = f' (원본 저장: {debug_path})' if debug_path else ''
                raise Exception(f'Gemini JSON 파싱 실패: {je}{hint}')

        if not isinstance(items, list):
            raise Exception('Gemini 응답 형식 오류 (배열 아님)')
        # [v7.5.11] Gemini 가 cross-row 로 vocab 박는 버그 자동 보정
        items = _relocate_vocab_to_correct_row(items)
        return _expand_chunks_to_timeline(items)
    finally:
        try:
            client.files.delete(name=audio_file.name)
        except Exception:
            pass


def extract_video_id(url):
    """유튜브 URL에서 video_id 추출 (Shorts 및 일반 영상 모두 지원)"""
    patterns = [
        r'(?:v=|\/)([0-9A-Za-z_-]{11}).*',
        r'(?:shorts\/)([0-9A-Za-z_-]{11})',
        r'(?:youtu\.be\/)([0-9A-Za-z_-]{11})'
    ]
    for pattern in patterns:
        match = re.search(pattern, url)
        if match:
            return match.group(1)
    return None

def fetch_transcript(video_id):
    """youtube_transcript_api를 사용하여 자막 및 타이밍 추출"""
    try:
        import requests as _requests
        session = _requests.Session()
        session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36',
            'Accept-Language': 'en-US,en;q=0.9',
        })
        api = YouTubeTranscriptApi(http_client=session)
        
        # 해외 영상 자막 우선 추출 (영어 -> 일본어 -> 아무거나)
        transcript_list = api.list(video_id)
        transcript = None
        for lang in ['en', 'ja', 'ko', 'es']:
            try:
                transcript = transcript_list.find_transcript([lang])
                break
            except: pass
            try:
                transcript = transcript_list.find_generated_transcript([lang])
                break
            except: pass
            
        if not transcript:
            for t in transcript_list:
                transcript = t
                break
                
        if not transcript:
            raise Exception("사용 가능한 자막이 없습니다.")
            
        return transcript.fetch()
    except Exception as e:
        raise Exception(f"자막 추출 실패: {e}")

def translate_subtitles_with_gemini(transcript_data, api_key):
    """Gemini API를 사용하여 한국어 번역 및 교육적 영단어(팝업용) 추출"""
    if not api_key:
        raise Exception("Gemini API Key가 필요합니다.")
        
    try:
        client = genai.Client(api_key=api_key)
        USE_NEW_SDK = True
    except AttributeError:
        genai.configure(api_key=api_key)
        USE_NEW_SDK = False
        
    payload_for_translation = []
    for i, item in enumerate(transcript_data):
        text_val = item['text'] if isinstance(item, dict) else getattr(item, 'text', '')
        payload_for_translation.append({
            "id": i,
            "text": text_val.replace('\n', ' ')
        })
    
    prompt = f"""
당신은 한국 유튜브 채널을 운영하는 베테랑 외국어 강사이자 번역가입니다.
다음은 해외 유튜브 **숏츠** 영상의 원어(영어, 일본어 등) 자막 배열입니다.
세로 화면 숏츠라 한 번에 표시할 수 있는 글자 수가 제한적이고, 시청자는 한국어 원어민입니다.

[처리 절차 — 반드시 이 순서대로 사고하세요]
STEP A) 항목 전체를 **한국어로 매우 자연스럽게 번역**합니다 (ko_full).
  - 직역 절대 금지. 한국어 원어민이 실제로 말할 법한 표현으로.
  - 톤 일치: 원문이 사극/옛말이면 한국어도 격식체("~하옵니다", "~이오"), 가벼운 일상이면 친근한 구어체("~예요", "~네요"), 시니컬·임팩트면 짧고 단호하게.
  - 일본어 특유의 어순·중복 표현은 한국어답게 정리. (예: "~ということ" → 굳이 "~라는 것" 옮기지 말 것)
  - 어미·조사가 어색하면 과감히 의역. 의미만 살아 있으면 단어 추가/삭제 OK.
  - 영어 관용구·숙어는 한국식 등가 표현으로. (literal X, 의미 X)

STEP B) 원문(text)을 **의미단위(절/구)** 로 chunks로 쪼개고, 각 chunk에 대응되는 **자연스러운 ko_full의 일부**를 ko로 배치합니다.
  - chunks의 ko를 다 이어붙이면 STEP A의 ko_full과 거의 같아야 합니다 (= 자연 번역을 단지 끊어 보여줄 뿐).
  - 원문 chunk와 한국어 chunk는 **순서·의미가 1:1 대응**되어야 함. (한국어 어순이 원문과 다를 때는 의미 단위로 재정렬해서 자연스러운 한국어를 유지)
  - chunk 권장 길이:  (v7.5.11: 2배 완화 - 너무 짧게 끊기던 문제)
     · 일본어/중국어: 24자 이하
     · 영어: 10단어 이하
     · 한국어(ko): 28자 이하
  - 분기점: 일본어 조사/접속조사 뒤(は/が/を/に/で/と/て/けど/ので), 절 끝(연용형+、); 영어 동사구·전치사구 경계.
  - 원문이 짧으면 chunks 길이 1.

[chunk 구성]
{{text, ko, weight}}
  - text: 원문 조각 그대로
  - ko: STEP A에서 만든 자연 번역의 해당 부분 (직역 X)
  - weight: 0~1, 같은 항목 내 합 = 1.0, 원문 글자수에 대략 비례

[edu_vocab / edu_meaning] — ⚠️ 매우 중요
- 항목당 최대 1개. 일본어는 "한자(요미가나)" 형식, 영어는 영단어.
- ⚠️⚠️ [v7.5.11] **edu_vocab 은 반드시 "이 항목 자체의 text 필드 안에 실제로 등장하는 단어/표현"** 이어야 함.
  ❌ 다른 항목(이전/다음 행)에서 단어 빌려와 끼워넣기 절대 금지.
  ❌ text 에 없는 동의어·유사 표현으로 바꿔치기 금지.
  Why: 이전 빌드에서 "raise suspicion" 이 그 표현을 포함하지 않은 다른 행의 vocab 으로 박혀
       사용자가 캡컷에서 음성-자막-단어장이 어긋난다고 보고. 학습 의미 자체가 깨짐.
- ⚠️ [v7.5.10] **모든 항목**에 edu_vocab/edu_meaning 을 채우세요 (사용자가 UI 에서 골라 쓰는 후보 풀 제공 목적).
  단, **이 행 text 안에 학습 가치 있는 단어/표현이 진짜 없는 경우** (단순 감탄사·인사말·짧은 연결어)
  → edu_vocab 빈 문자열 허용. 다른 행에서 빌려오느니 빈 셀이 정답.
- 우선순위: (1) text 안 핵심 어휘 → (2) text 안 관용·구어 표현 → (3) text 안 한자/문법 포인트.
- 모두 검토했는데 정말 학습 가치 0 인 행만 빈 문자열.

[출력 형식]
마크다운/코드펜스 없이 **순수 JSON 배열**만. ko_full은 출력에 포함하지 마세요(내부 사고용).

[좋은 번역 vs 나쁜 번역 예시]
원문: "拙者の刀は、拙者以外の者には何の価値もござらん。"
❌ 나쁨(직역 토막): "저의 / 칼은 / 저 이외의 / 사람에게는 / 아무 / 가치도 / 없습니다"
✅ 좋음(자연 번역 분할): "이 칼은 / 나 외에는 / 누구에게도 / 가치가 없소"
   → 사극 톤 살림, "拙者"는 "저/나"로 자연화, "ござらん"은 "없소"로 격식 옛말 유지

원문: "I literally couldn't believe my eyes."
❌ 나쁨: "나는 / 문자 그대로 / 내 눈을 / 믿을 수 없었다"
✅ 좋음: "진짜로 / 내 눈을 / 못 믿겠더라"
   → "literally"는 "진짜로"로, 과거형은 한국어 회화체로

[입력 데이터]
{json.dumps(payload_for_translation, ensure_ascii=False)}

[출력 JSON 포맷 예시]
[
  {{
    "id": 0,
    "chunks": [
      {{"text": "その刀は", "ko": "이 칼은", "weight": 0.22}},
      {{"text": "拙者以外の者には", "ko": "나 외에는 누구에게도", "weight": 0.45}},
      {{"text": "何の価値もござらん。", "ko": "가치가 없소.", "weight": 0.33}}
    ],
    "edu_vocab": "拙者(せっしゃ)",
    "edu_meaning": "(옛말) 저, 본인 (남자가 자신을 낮춰 부르는 말)"
  }},
  {{
    "id": 1,
    "chunks": [
      {{"text": "This is mind-blowing.", "ko": "이거 진짜 미쳤다.", "weight": 1.0}}
    ],
    "edu_vocab": "mind-blowing",
    "edu_meaning": "너무 놀라운, 충격적인"
  }}
]
"""

    try:
        # [v7.5.11] gemini-2.5-flash → gemini-3.1-pro-preview (translate_subtitles_with_gemini).
        # text-only 호출이라 timing 영향 없지만, 모델 일관성 + 번역/vocab 품질 향상 위해 같이 승격.
        # 구 SDK 경로(USE_NEW_SDK=False)도 같이 승격하되 라이브러리 호환 안 되면 _gemini_call_with_fallback 이 회귀.
        if USE_NEW_SDK:
            response = _gemini_call_with_fallback(
                client,
                model='gemini-3.1-pro-preview',
                contents=prompt,
                config={'temperature': 0.4}
            )
            response_text = response.text
        else:
            model = genai.GenerativeModel('gemini-3.1-pro-preview')
            response = model.generate_content(prompt, generation_config={'temperature': 0.4})
            response_text = response.text

        response_text = response_text.strip().replace('```json', '').replace('```', '')
        translated_data = json.loads(response_text)

        # transcript_data와 Gemini 응답을 항목별로 병합
        items = []
        original_texts = []
        for i, original in enumerate(transcript_data):
            translation = next((it for it in translated_data if it.get("id") == i), {})
            start_val = original['start'] if isinstance(original, dict) else getattr(original, 'start', 0)
            duration_val = original['duration'] if isinstance(original, dict) else getattr(original, 'duration', 0)
            text_val = (original['text'] if isinstance(original, dict) else getattr(original, 'text', '')).replace('\n', ' ')
            original_texts.append(text_val)
            items.append({
                "start": start_val,
                "duration": duration_val,
                "chunks": translation.get('chunks') or [],
                "ko": translation.get('ko', ''),
                "edu_vocab": translation.get('edu_vocab', ''),
                "edu_meaning": translation.get('edu_meaning', ''),
            })
        # [v7.5.11] transcript 기반 경로에도 동일하게 vocab 위치 자동 보정 적용
        items = _relocate_vocab_to_correct_row(items)
        return _expand_chunks_to_timeline(items, original_text_lookup=lambda i: original_texts[i] if i < len(original_texts) else '')

    except Exception as e:
        raise Exception(f"Gemini 분석 중 오류 발생: {e}")
