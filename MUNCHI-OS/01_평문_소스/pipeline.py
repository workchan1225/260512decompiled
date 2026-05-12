# MUNCHI-OS Pipeline v11
# 변경: narrator_gender script.json에 저장 (resume 버그 4번 수정)
#       비용 계산 Gemini 단가 $0.039 기준
#       SSE 로그 누락 방지 (버그 1번)
#       파이프라인 버전 v9

import os
import sys
import json
import glob
import random
import re
import subprocess
import tempfile
import shutil
from datetime import datetime
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import BASE_DIR, OUTPUT_DIR, BGM_DIR
OUT_DIR = OUTPUT_DIR
load_dotenv(os.path.join(BASE_DIR, ".env"))

FFPROBE_PATH = os.path.join(BASE_DIR, "ffmpeg", "ffprobe.exe")
FFMPEG_PATH  = os.path.join(BASE_DIR, "ffmpeg", "ffmpeg.exe")

sys.path.insert(0, BASE_DIR)
from scripting import generate_script, make_output_dir, save_script, print_script_preview
from image_gen import generate_images_from_script
from tts_gen   import generate_tts_from_script
from video_gen import generate_videos_from_script, apply_speed

VIDEO_SPEED   = 1.25
COST_PER_IMG  = 0.039  # Gemini 단가


def extract_subtitle_text(tts_text: str) -> str:
    clean = re.sub(r"^\[.+?\]\s*", "", tts_text.strip())
    return clean.strip()


def split_subtitle_fallback(text: str, max_chars: int = 13) -> list:
    if not text:
        return []
    words = text.split()
    result, current = [], ""
    for word in words:
        test = (current + " " + word).strip() if current else word
        if len(test) <= max_chars:
            current = test
        else:
            if current:
                result.append(current)
            current = word
    if current:
        result.append(current)
    return [p for p in result if p]


def get_subtitle_phrases(scene: dict) -> list:
    breaks = scene.get("subtitle_breaks", [])
    if breaks:
        return breaks
    text = extract_subtitle_text(scene.get("tts_text", ""))
    return split_subtitle_fallback(text)


def get_phrase_timings(phrases: list, total_duration: float) -> list:
    if not phrases:
        return []
    total_chars = sum(len(p) for p in phrases)
    if total_chars == 0:
        return []
    timings, current = [], 0.3
    available = total_duration - 0.3
    for phrase in phrases:
        ratio    = len(phrase) / total_chars
        duration = max(0.8, available * ratio)
        timings.append((current, current + duration, phrase))
        current += duration
    return timings


def get_duration(path: str, fallback: float = 6.0) -> float:
    cmd = [FFPROBE_PATH, "-v", "error", "-show_entries", "format=duration",
           "-of", "default=noprint_wrappers=1:nokey=1", path]
    r = subprocess.run(cmd, capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW,
                       encoding='utf-8', errors='ignore')
    try:
        return float(r.stdout.strip())
    except:
        return fallback


def find_korean_font() -> str:
    candidates = [
        r"C:\Windows\Fonts\malgunbd.ttf",
        r"C:\Windows\Fonts\malgun.ttf",
        r"C:\Windows\Fonts\NanumGothicBold.ttf",
        r"C:\Windows\Fonts\NanumGothic.ttf",
        r"C:\Windows\Fonts\gulim.ttc",
    ]
    for f in candidates:
        if os.path.exists(f):
            return f
    return ""


def escape_ffmpeg_text(text: str) -> str:
    text = text.replace("\\", "")
    text = text.replace("'", "")
    text = text.replace(":", "\\:")
    text = text.replace(",", "\\,")
    text = text.replace("[", "\\[")
    text = text.replace("]", "\\]")
    text = text.replace("%", "퍼센트")
    return text


def burn_subtitles_timed(video: str, phrases: list, total_duration: float,
                         out: str, is_hook: bool = False) -> bool:
    if not phrases:
        return False
    fontfile = find_korean_font()
    if not fontfile:
        return False
    fontfile_ff = fontfile.replace("\\", "/").replace("C:/", "C\\\\:/")
    timings     = get_phrase_timings(phrases, total_duration)
    if not timings:
        return False
    font_color = "yellow" if is_hook else "white"
    drawtext_filters = []
    for start, end, phrase in timings:
        safe_text = escape_ffmpeg_text(phrase)
        dt = (
            f"drawtext=text='{safe_text}':"
            f"fontfile={fontfile_ff}:"
            f"fontsize=72:"
            f"fontcolor={font_color}:"
            f"bordercolor=black:"
            f"borderw=8:"
            f"x=(w-text_w)/2:"
            f"y=h*0.85:"
            f"enable='between(t,{start:.2f},{end:.2f})'"
        )
        drawtext_filters.append(dt)
    vf  = ",".join(drawtext_filters)
    cmd = [FFMPEG_PATH, "-y", "-i", video, "-vf", vf,
           "-c:v", "libx264", "-preset", "fast", "-crf", "23",
           "-c:a", "copy", out]
    r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    return r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0


def burn_title_display(video: str, title_display: dict, duration: float, out: str) -> bool:
    if not title_display:
        return False
    fontfile = find_korean_font()
    if not fontfile:
        return False
    fontfile_ff = fontfile.replace("\\", "/").replace("C:/", "C\\\\:/")
    line1 = title_display.get("line1", "")
    line2 = title_display.get("line2", "")
    if not line1:
        return False
    filters = []
    safe_line1 = escape_ffmpeg_text(line1)
    safe_line2 = escape_ffmpeg_text(line2)
    filters.append(
        f"drawtext=text='{safe_line1}':"
        f"fontfile={fontfile_ff}:"
        f"fontsize=100:"
        f"fontcolor=yellow:"
        f"bordercolor=black:"
        f"borderw=8:"
        f"x=(w-text_w)/2:"
        f"y=h*0.10:"
        f"enable='between(t,0,{duration:.2f})'"
    )
    if line2:
        filters.append(
            f"drawtext=text='{safe_line2}':"
            f"fontfile={fontfile_ff}:"
            f"fontsize=70:"
            f"fontcolor=white:"
            f"bordercolor=black:"
            f"borderw=6:"
            f"x=(w-text_w)/2:"
            f"y=h*0.18:"
            f"enable='between(t,0,{duration:.2f})'"
        )
    vf  = ",".join(filters)
    cmd = [FFMPEG_PATH, "-y", "-i", video, "-vf", vf,
           "-c:v", "libx264", "-preset", "fast", "-crf", "23",
           "-c:a", "copy", out]
    r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    return r.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0


def pick_bgm(mood: str):
    d = os.path.join(BGM_DIR, mood)
    if not os.path.exists(d):
        return None
    files = glob.glob(os.path.join(d, "*.mp3")) + glob.glob(os.path.join(d, "*.wav"))
    return random.choice(files) if files else None


def mix_bgm(video: str, bgm: str, out: str, vol: float = 0.20) -> bool:
    cmd = [FFMPEG_PATH, "-y", "-i", video, "-stream_loop", "-1", "-i", bgm,
           "-filter_complex",
           f"[1:a]volume={vol},afade=t=out:st=0:d=999[b];[0:a][b]amix=inputs=2:duration=first[aout]",
           "-map", "0:v", "-map", "[aout]",
           "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", out]
    return subprocess.run(cmd, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW).returncode == 0


def assemble(script_data: dict, output_dir: str) -> str:
    scenes     = script_data["scenes"]
    videos_dir = os.path.join(output_dir, "videos")
    tts_dir    = os.path.join(output_dir, "tts")
    tmp_dir    = tempfile.mkdtemp(prefix="munchi_")
    final_path = os.path.join(output_dir, "final.mp4")

    print(f"\n🎞  어셈블 ({len(scenes)}씬)")
    print("-" * 50)

    merged_clips = []
    try:
        for scene in scenes:
            no      = scene["scene_no"]
            is_hook = (no == 1)
            phrases = get_subtitle_phrases(scene)
            source  = "subtitle_breaks" if scene.get("subtitle_breaks") else "폴백분할"

            video_path = os.path.join(videos_dir, f"scene_{no:02d}.mp4")
            audio_path = os.path.join(tts_dir,    f"scene_{no:02d}.mp3")

            if not os.path.exists(video_path):
                print(f"   ⚠️  씬 {no} 영상 없음")
                continue
            if not os.path.exists(audio_path):
                print(f"   ℹ️  씬 {no} 오디오 없음")

            print(f"\n   🔧 씬 {no}/{len(scenes)}  {'[훅-노란자막]' if is_hook else '[흰자막]'}  [{source}]")
            print(f"      자막: {phrases}")

            merged = os.path.join(tmp_dir, f"merged_{no:02d}.mp4")
            shutil.copy(video_path, merged)

            total_dur = get_duration(merged)
            subbed    = os.path.join(tmp_dir, f"subbed_{no:02d}.mp4")

            if phrases and burn_subtitles_timed(merged, phrases, total_dur, subbed, is_hook=is_hook):
                print(f"      ✅ 자막 {len(phrases)}구절 burn 완료")
            else:
                print(f"      ⚠️  자막 burn 실패 → 자막 없이 진행")
                subbed = merged

            if no == 1:
                title_display = script_data.get("title_display", {})
                if title_display:
                    titled = os.path.join(tmp_dir, f"titled_{no:02d}.mp4")
                    if burn_title_display(subbed, title_display, total_dur, titled):
                        subbed = titled
                        print(f"      ✅ 제목 burn 완료")

            merged_clips.append(subbed)
            print(f"      ✅ 완료")

        if not merged_clips:
            raise RuntimeError("어셈블할 클립이 없습니다.")

        print(f"\n   🔗 {len(merged_clips)}개 concat...")
        concat_txt = os.path.join(tmp_dir, "list.txt")
        with open(concat_txt, "w", encoding="utf-8") as f:
            for c in merged_clips:
                f.write(f"file '{c.replace(chr(92), '/')}'\n")

        concat_out = os.path.join(tmp_dir, "concat.mp4")
        cmd = [FFMPEG_PATH, "-y", "-f", "concat", "-safe", "0", "-i", concat_txt,
               "-c:v", "libx264", "-preset", "fast", "-crf", "20",
               "-c:a", "aac", "-b:a", "192k", concat_out]
        r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        if r.returncode != 0:
            raise RuntimeError("concat 실패")
        print("   ✅ concat 완료")

        print(f"\n   ⚡ {VIDEO_SPEED}x 배속 적용 중...")
        speed_out = os.path.join(tmp_dir, "speed.mp4")
        if apply_speed(concat_out, speed_out, VIDEO_SPEED):
            concat_out = speed_out
            print(f"   ✅ {VIDEO_SPEED}x 배속 완료")
        else:
            print(f"   ⚠️  배속 실패 → 원본 속도 유지")

        bgm_mood = script_data.get("bgm_mood", "calm")
        bgm_path = pick_bgm(bgm_mood)
        if bgm_path:
            print(f"\n   🎵 BGM 믹싱... ({bgm_mood})")
            bgm_out = os.path.join(tmp_dir, "bgm.mp4")
            if mix_bgm(concat_out, bgm_path, bgm_out):
                concat_out = bgm_out
                print("   ✅ BGM 완료")

        shutil.copy(concat_out, final_path)

    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    return final_path


def detect_steps(output_dir: str) -> dict:
    def count(d, ext):
        if not os.path.exists(d):
            return 0
        return len([f for f in os.listdir(d)
                    if f.endswith(ext) and os.path.getsize(os.path.join(d, f)) > 0])
    return {
        "images": count(os.path.join(output_dir, "images"), ".png"),
        "tts":    count(os.path.join(output_dir, "tts"),    ".mp3"),
        "videos": count(os.path.join(output_dir, "videos"), ".mp4"),
        "final":  os.path.exists(os.path.join(output_dir, "final.mp4")),
    }


def select_resume():
    folders = sorted([
        d for d in glob.glob(os.path.join(OUT_DIR, "*"))
        if os.path.isdir(d) and os.path.exists(os.path.join(d, "script.json"))
    ], reverse=True)
    if not folders:
        return None

    incomplete = [f for f in folders if not detect_steps(f)["final"]]
    if not incomplete:
        return None

    print("\n미완성 작업 감지!")
    print("━" * 50)
    for i, folder in enumerate(incomplete[:5]):
        with open(os.path.join(folder, "script.json"), encoding="utf-8") as f:
            sd = json.load(f)
        steps  = detect_steps(folder)
        n      = len(sd.get("scenes", [])) or 7
        status = []
        if steps["images"] < n: status.append(f"이미지 {steps['images']}/{n}")
        if steps["tts"] < n:    status.append(f"TTS {steps['tts']}/{n}")
        if steps["videos"] < n: status.append(f"영상 {steps['videos']}/{n}")
        if not status:           status.append("어셈블 미완성")
        print(f"{i + 1}. [{sd.get('topic_type', '')}] {sd.get('title', '')[:25]}")
        print(f"   미완성: {' | '.join(status)}")
    print("━" * 50)
    print("0. 새로 시작")

    c = input("선택 ▶ ").strip()
    if c == "0" or not c:
        return None
    if c.isdigit():
        idx = int(c) - 1
        if 0 <= idx < len(incomplete[:5]):
            folder = incomplete[idx]
            with open(os.path.join(folder, "script.json"), encoding="utf-8") as f:
                return json.load(f), folder
    return None


def run_pipeline(topic_type: str, topic: str, direction: str = "",
                 narrator_gender: str = "남"):
    start = datetime.now()
    print("\n" + "=" * 60)
    print(f"🍌 MUNCHI-OS PIPELINE v11")
    print(f"   [{topic_type}] {topic}")
    if direction:
        print(f"   방향: {direction}")
    print(f"   나레이터: {narrator_gender}성")
    print(f"   시작: {start.strftime('%H:%M:%S')}")
    print("=" * 60)

    print("\n📝 STEP 1/4  스크립팅...")
    script_data = generate_script(
        topic_type, topic,
        direction=direction,
        narrator_gender=narrator_gender
    )
    print_script_preview(script_data)

    # ── 버그4 수정: narrator_gender script.json에 저장 ──
    script_data["narrator_gender"] = narrator_gender

    output_dir = make_output_dir(script_data)
    save_script(script_data, output_dir)
    print(f"📁 작업폴더: {output_dir}")

    print(f"\n🎨 STEP 2/4  이미지 생성... ({len(script_data['scenes'])}씬)")
    img_paths = generate_images_from_script(script_data, output_dir)
    img_ok    = sum(1 for p in img_paths if p)
    print(f"   → {img_ok}/{len(script_data['scenes'])} 완료")

    print(f"\n🎙  STEP 3/4  TTS 생성... ({len(script_data['scenes'])}씬)")
    tts_paths = generate_tts_from_script(script_data, output_dir,
                                         narrator_gender=narrator_gender)
    print(f"   → {sum(1 for p in tts_paths if p)}/{len(script_data['scenes'])} 완료")

    print(f"\n🎬 STEP 4/4  영상 생성...")
    vid_paths = generate_videos_from_script(
        script_data, output_dir,
        topic_type=topic_type,
        narrator_gender=narrator_gender
    )
    print(f"   → {sum(1 for p in vid_paths if p)}/{len(script_data['scenes'])} 완료")

    print("\n🎞  어셈블...")
    final = assemble(script_data, output_dir)

    elapsed    = (datetime.now() - start).seconds
    img_cost   = img_ok * COST_PER_IMG
    total_cost = img_cost + 0.03 + 0.01  # 이미지 + Claude + ElevenLabs 추정
    print("\n" + "=" * 60)
    print(f"🎉 완성!")
    print(f"   소요: {elapsed // 60}분 {elapsed % 60}초")
    print(f"   이미지: {img_ok}장 × ${COST_PER_IMG} = ${img_cost:.2f}")
    print(f"   총 비용: ~${total_cost:.2f}")
    print(f"   파일: {final}")
    print("=" * 60)
    return final


_stop_flag = False

def set_stop(val: bool):
    global _stop_flag
    _stop_flag = val


def run_pipeline_resume(script_data: dict, output_dir: str):
    steps           = detect_steps(output_dir)
    title           = script_data.get("title", "")
    topic_type      = script_data.get("topic_type", "")
    narrator_gender = script_data.get("narrator_gender", "남")  # 버그4 수정: 저장된 값 사용
    print(f"\n🔄 이어서: [{topic_type}] {title}")
    print(f"   나레이터: {narrator_gender}성")
    

    n = len(script_data.get("scenes", [])) or 7
    print(f"   이미지:{steps['images']}/{n} TTS:{steps['tts']}/{n} 영상:{steps['videos']}/{n}")

    if steps["images"] < n:
        print("\n🎨 이미지 이어서...")
        generate_images_from_script(script_data, output_dir)

    if steps["tts"] < n:
        print("\n🎙  TTS 이어서...")
        generate_tts_from_script(script_data, output_dir, narrator_gender=narrator_gender)

    if steps["videos"] < n:
        print("\n🎬 영상 이어서...")
        generate_videos_from_script(script_data, output_dir,
                                    topic_type=topic_type, narrator_gender=narrator_gender)

    print("\n🎞  어셈블...")
    final = assemble(script_data, output_dir)
    print(f"\n🎉 완성: {final}")


def main():
    print("🍌 MUNCHI-OS Pipeline v11")
    print("-" * 40)

    resume = select_resume()
    if resume:
        run_pipeline_resume(resume[0], resume[1])
        return

    print("\n채널 선택:")
    print("1. 역사")
    print("2. 건강")
    print("3. 동기부여")

    c        = input("\n선택 (1/2/3): ").strip()
    type_map = {"1": "역사", "2": "건강", "3": "동기부여"}
    if c not in type_map:
        print("❌ 잘못된 선택")
        sys.exit(1)

    topic_type = type_map[c]
    topic      = input(f"{topic_type} 주제: ").strip()
    if not topic:
        print("❌ 주제 입력 필요")
        sys.exit(1)

    direction = input("방향/톤 (없으면 엔터): ").strip()

    print("\n나레이터 성별:")
    print("1. 남성")
    print("2. 여성")
    g = input("선택 (1/2, 기본=1): ").strip()
    narrator_gender = "여" if g == "2" else "남"

    run_pipeline(topic_type, topic, direction=direction, narrator_gender=narrator_gender)


def resume_pipeline(folder: str):
    """app.py에서 호출하는 이어하기 진입점"""
    out_dir     = os.path.join(OUT_DIR, folder)
    script_path = os.path.join(out_dir, "script.json")
    if not os.path.exists(script_path):
        raise FileNotFoundError(f"script.json 없음: {script_path}")
    with open(script_path, encoding="utf-8") as f:
        script_data = json.load(f)
    run_pipeline_resume(script_data, out_dir)


if __name__ == "__main__":
    main()