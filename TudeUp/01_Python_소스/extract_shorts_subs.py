import os
import re
import json
import time
from dotenv import load_dotenv
from youtube_transcript_api import YouTubeTranscriptApi
import google.generativeai as genai

# 환경 변수 로드
load_dotenv()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")

if not GEMINI_API_KEY:
    print("Error: GEMINI_API_KEY가 .env 파일에 없습니다.")
    exit(1)

# Gemini 초기화 (신규 SDK 방식 지원, 실패시 구버전 호환)
try:
    client = genai.Client(api_key=GEMINI_API_KEY)
    USE_NEW_SDK = True
except AttributeError:
    genai.configure(api_key=GEMINI_API_KEY)
    USE_NEW_SDK = False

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
    print(f"[{video_id}] 자막 추출 중...")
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
        print(f"자막 추출 실패: {e}")
        return None

def translate_subtitles_with_gemini(transcript_data):
    """Gemini API를 사용하여 한국어 번역 및 교육적 영단어(팝업용) 추출"""
    print(f"{len(transcript_data)}개의 영어 자막 구절 분석 및 번역 중 (Gemini API)...")
    
    payload_for_translation = []
    for i, item in enumerate(transcript_data):
        text_val = item['text'] if isinstance(item, dict) else getattr(item, 'text', '')
        payload_for_translation.append({
            "id": i,
            "text": text_val.replace('\n', ' ')
        })
    
    prompt = f"""
당신은 일타 외국어 강사입니다. 다음은 해외 유튜브 영상의 원어(영어, 일본어 등) 자막 배열입니다.
각 자막 구절을 한국어로 자연스럽게 번역(ko)하고,
해당 구절을 시청할 때 학습자가 배울 만한 가장 중요한 '핵심 단어 또는 숙어(edu_vocab)' 1개와 그 '한국어 뜻(edu_meaning)'을 뽑아주세요. (일본어의 경우 한자/히라가나와 요미가나, 영어의 경우 영단어)
뽑을 단어가 마땅치 않으면 빈 문자열("")로 두어도 됩니다.
반드시 아래 JSON 배열 구조로 응답하세요. 마크다운을 제외한 순수 JSON만 반환하세요.

[입력 데이터]
{json.dumps(payload_for_translation, ensure_ascii=False)}

[출력 JSON 포맷 예시]
[
  {{
    "id": 0,
    "ko": "이건 정말 충격적이네요.",
    "edu_vocab": "mind-blowing (또는 衝撃的)",
    "edu_meaning": "너무나 놀라운, 충격적인"
  }},
  ...
]
"""

    try:
        if USE_NEW_SDK:
            response = client.models.generate_content(
                model='gemini-2.5-flash',
                contents=prompt,
                config={'temperature': 0.1}
            )
            response_text = response.text
        else:
            model = genai.GenerativeModel('gemini-2.5-flash')
            response = model.generate_content(prompt, generation_config={'temperature': 0.1})
            response_text = response.text

        response_text = response_text.strip().replace('```json', '').replace('```', '')
        translated_data = json.loads(response_text)
        
        master_timeline = []
        for i, original in enumerate(transcript_data):
            translation = next((item for item in translated_data if item["id"] == i), {"ko": "", "edu_vocab": "", "edu_meaning": ""})
            
            start_val = original['start'] if isinstance(original, dict) else getattr(original, 'start', 0)
            duration_val = original['duration'] if isinstance(original, dict) else getattr(original, 'duration', 0)
            text_val = original['text'] if isinstance(original, dict) else getattr(original, 'text', '')
            
            master_timeline.append({
                "start": start_val,
                "duration": duration_val,
                "en": text_val.replace('\n', ' '),
                "ko": translation.get('ko', ''),
                "edu_vocab": translation.get('edu_vocab', ''),
                "edu_meaning": translation.get('edu_meaning', '')
            })
            
        return master_timeline

    except Exception as e:
        print(f"Gemini 번역 실패: {e}")
        return None

if __name__ == "__main__":
    test_url = input("유튜브 쇼츠(또는 일반) URL을 입력하세요: ").strip()
    if not test_url:
        print("URL이 입력되지 않았습니다.")
        exit(1)
        
    vid = extract_video_id(test_url)
    if not vid:
        print("올바른 유튜브 URL이 아닙니다.")
        exit(1)
        
    start_time = time.time()
    
    # 1. 자막 추출
    transcript = fetch_transcript(vid)
    if not transcript:
        exit(1)
        
    # 2. 번역 및 병합
    final_data = translate_subtitles_with_gemini(transcript)
    
    if final_data:
        # 3. 결과 저장
        output_file = f"multilingual_subs_{vid}.json"
        with open(output_file, 'w', encoding='utf-8') as f:
            json.dump(final_data, f, ensure_ascii=False, indent=2)
            
        print(f"\n✅ 성공적으로 완료되었습니다! (소요 시간: {time.time() - start_time:.2f}초)")
        print(f"결과물 저장 위치: {output_file}")
        
        # 미리보기 2개 출력
        print("\n[결과물 미리보기]")
        print(json.dumps(final_data[:2], ensure_ascii=False, indent=2))
