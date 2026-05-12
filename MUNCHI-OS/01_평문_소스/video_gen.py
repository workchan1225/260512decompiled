# MUNCHI-OS Video Generator v11
# 변경: 켄번스 scale 8000 → 4000 (OOM 방지, 버그 2번)
#       배속 1.25x 유지

import os
import sys
import subprocess
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import BASE_DIR
load_dotenv(os.path.join(BASE_DIR, ".env"))
VIDEO_SPEED = 1.25

FFMPEG_PATH  = os.path.join(BASE_DIR, "ffmpeg", "ffmpeg.exe")
FFPROBE_PATH = os.path.join(BASE_DIR, "ffmpeg", "ffprobe.exe")

DEFAULT_MOTIONS = {
    1: "zoom_in", 2: "zoom_in", 3: "pan_left",
    4: "zoom_out", 5: "zoom_out", 6: "pan_right", 7: "zoom_in",
}


def get_audio_duration(audio_path: str) -> float:
    cmd = [FFPROBE_PATH, "-v", "error", "-show_entries", "format=duration",
           "-of", "default=noprint_wrappers=1:nokey=1", audio_path]
    r = subprocess.run(cmd, capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW,
                       encoding='utf-8', errors='ignore')
    try:
        return float(r.stdout.strip())
    except:
        return 5.0


def get_motion_from_camera(camera_movement: str) -> str:
    cm = camera_movement.lower()
    if "zoom in" in cm or "push in" in cm:   return "zoom_in"
    if "zoom out" in cm or "pull back" in cm: return "zoom_out"
    if "pan left" in cm or "left" in cm:      return "pan_left"
    if "pan right" in cm or "right" in cm:    return "pan_right"
    return "zoom_in"


def make_kenburns(img_path: str, duration: float, motion: str,
                  strength: int, output_path: str) -> bool:
    fps        = 30
    frames     = max(1, int(duration * fps))
    zoom_speed = 0.0005 + (strength / 10) * 0.002

    if motion == "zoom_in":
        z = f"min(zoom+{zoom_speed:.4f},1.4)"
        x = "iw/2-(iw/zoom/2)"
        y = "ih/2-(ih/zoom/2)"
    elif motion == "zoom_out":
        z = f"if(lte(zoom,1.0),1.4,max(zoom-{zoom_speed:.4f},1.0))"
        x = "iw/2-(iw/zoom/2)"
        y = "ih/2-(ih/zoom/2)"
    elif motion == "pan_left":
        z = "1.2"
        x = f"iw/2-(iw/zoom/2)+((iw/zoom*0.3)*(on/{frames}))"
        y = "ih/2-(ih/zoom/2)"
    else:
        z = "1.2"
        x = f"iw/2-(iw/zoom/2)-((iw/zoom*0.3)*(on/{frames}))"
        y = "ih/2-(ih/zoom/2)"

    # 버그2 수정: scale 8000 → 4000 (OOM 방지)
    kb_filter = (
        f"scale=4000:-1,"
        f"zoompan=z='{z}':x='{x}':y='{y}':"
        f"d={frames}:s=1080x1920:fps={fps}"
    )
    cmd = [FFMPEG_PATH, "-y", "-loop", "1", "-i", img_path,
           "-vf", kb_filter, "-t", str(duration),
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", str(fps),
           output_path]
    r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)

    if r.returncode == 0 and os.path.exists(output_path) and os.path.getsize(output_path) > 0:
        return True

    # 폴백: 단순 스케일
    cmd2 = [FFMPEG_PATH, "-y", "-loop", "1", "-i", img_path,
            "-t", str(duration),
            "-vf", "scale=1080:1920:force_original_aspect_ratio=decrease,"
                   "pad=1080:1920:(ow-iw)/2:(oh-ih)/2",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "30",
            output_path]
    subprocess.run(cmd2, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    return os.path.exists(output_path) and os.path.getsize(output_path) > 0


def apply_speed(input_path: str, output_path: str, speed: float = 1.25) -> bool:
    cmd = [
        FFMPEG_PATH, "-y", "-i", input_path,
        "-filter_complex",
        f"[0:v]setpts=PTS/{speed}[v];[0:a]atempo={speed}[a]",
        "-map", "[v]", "-map", "[a]",
        "-c:v", "libx264", "-preset", "fast", "-crf", "23",
        "-c:a", "aac", "-b:a", "192k",
        output_path
    ]
    r = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
    return r.returncode == 0 and os.path.exists(output_path) and os.path.getsize(output_path) > 0


def generate_videos_from_script(script_data: dict, output_dir: str,
                                 topic_type: str = "",
                                 narrator_gender: str = "남") -> list:
    title      = script_data.get("title", "untitled")
    topic_type = topic_type or script_data.get("topic_type", "unknown")
    scenes     = script_data["scenes"]
    images_dir = os.path.join(output_dir, "images")
    tts_dir    = os.path.join(output_dir, "tts")
    videos_dir = os.path.join(output_dir, "videos")
    os.makedirs(videos_dir, exist_ok=True)

    print(f"\n🎬 영상 생성: [{topic_type}] {title}")
    print(f"📁 {videos_dir}")
    print(f"   🎞️  전 씬 켄번스 | 배속: {VIDEO_SPEED}x")
    print("-" * 50)

    saved_paths = []

    for scene in scenes:
        scene_no = scene["scene_no"]
        img_path = os.path.join(images_dir, f"scene_{scene_no:02d}.png")
        tts_path = os.path.join(tts_dir,    f"scene_{scene_no:02d}.mp3")
        out_path = os.path.join(videos_dir, f"scene_{scene_no:02d}.mp4")

        if not os.path.exists(img_path):
            print(f"\n❌ 씬 {scene_no} 이미지 없음: {img_path}")
            saved_paths.append(None)
            continue

        duration = max(4.0, get_audio_duration(tts_path)) if os.path.exists(tts_path) else 5.0
        strength = scene.get("motion_strength", 5)
        cam_mov  = scene.get("camera_movement", "")
        motion   = get_motion_from_camera(cam_mov) if cam_mov else DEFAULT_MOTIONS.get(scene_no, "zoom_in")

        print(f"\n🎥 씬 {scene_no}/7 | {duration:.1f}초 | {motion} | 강도:{strength}")

        success = make_kenburns(img_path, duration, motion, strength, out_path)

        if success and os.path.exists(tts_path):
            tmp_mux = out_path.replace(".mp4", "_mux.mp4")
            cmd_mux = [FFMPEG_PATH, "-y",
                       "-i", out_path, "-i", tts_path,
                       "-map", "0:v", "-map", "1:a",
                       "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                       "-shortest", tmp_mux]
            r = subprocess.run(cmd_mux, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
            if r.returncode == 0 and os.path.exists(tmp_mux):
                os.replace(tmp_mux, out_path)

        if success:
            saved_paths.append(out_path)
            size_mb = os.path.getsize(out_path) / (1024 * 1024)
            print(f"   ✅ scene_{scene_no:02d}.mp4 ({size_mb:.1f}MB)")
        else:
            print(f"   ❌ 씬 {scene_no} 실패")
            saved_paths.append(None)

    print(f"\n✅ {sum(1 for p in saved_paths if p)}/7 완료")
    return saved_paths