# MUNCHI-OS License Manager v1
# HWID 생성 + Cloudflare Worker 통신 + 라이선스 검증

import os
import uuid
import json
import hashlib
import platform
import requests
from dotenv import load_dotenv

import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from config import BASE_DIR, LICENSE_CACHE
load_dotenv(os.path.join(BASE_DIR, ".env"))

# ── Cloudflare Worker URL (배포 후 여기에 입력) ──────────────────
WORKER_URL = "https://munch-license.jos4477.workers.dev"

# 라이선스 상태
STATUS_OK       = "ok"        # 정식 사용자
STATUS_TRIAL    = "trial"     # 체험판 (유효)
STATUS_EXPIRED  = "expired"   # 만료
STATUS_BLOCKED  = "blocked"   # 차단
STATUS_ERROR    = "error"     # 네트워크 오류 등


import hashlib
import time

CACHE_TTL = 86400  # 24시간


def _cache_key(hwid: str) -> str:
    return hashlib.sha256(hwid.encode()).hexdigest()[:16]


def _save_cache(hwid: str, result: dict):
    """라이선스 결과 로컬 암호화 저장 (XOR 간단 난독화)"""
    try:
        data = json.dumps({**result, "_cached_at": time.time()})
        key  = _cache_key(hwid)
        encoded = bytes([b ^ ord(key[i % len(key)]) for i, b in enumerate(data.encode())])
        with open(LICENSE_CACHE, 'wb') as f:
            f.write(encoded)
    except Exception:
        pass


def _load_cache(hwid: str) -> dict:
    """캐시 로드 — 24시간 이내만 유효"""
    try:
        if not os.path.exists(LICENSE_CACHE):
            return {}
        key = _cache_key(hwid)
        with open(LICENSE_CACHE, 'rb') as f:
            encoded = f.read()
        data    = bytes([b ^ ord(key[i % len(key)]) for i, b in enumerate(encoded)])
        cached  = json.loads(data.decode())
        elapsed = time.time() - cached.get("_cached_at", 0)
        if elapsed > CACHE_TTL:
            return {}
        cached.pop("_cached_at", None)
        return cached
    except Exception:
        return {}

def generate_hwid() -> str:
    """
    PC 고유 식별자 생성.
    MAC 주소 + 머신 이름 + OS 기반으로 해시.
    재설치해도 동일한 HWID 유지.
    """
    try:
        mac    = hex(uuid.getnode())[2:].upper()
        node   = platform.node()
        system = platform.system() + platform.version()
        raw    = f"{mac}-{node}-{system}"
        hashed = hashlib.sha256(raw.encode()).hexdigest().upper()
        return "-".join([hashed[i:i+4] for i in range(0, 16, 4)])
    except Exception:
        return str(uuid.uuid4()).upper()[:19]


def get_client_ip() -> str:
    """외부 IP 조회"""
    try:
        resp = requests.get("https://api.ipify.org", timeout=5)
        return resp.text.strip()
    except Exception:
        return "unknown"


def check_license(hwid: str) -> dict:
    """
    Cloudflare Worker에 라이선스 검증 요청.
    반환: { status, plan, expires, message }
    """
    try:
        ip = get_client_ip()
        resp = requests.post(
            WORKER_URL,
            json={"hwid": hwid, "ip": ip},
            timeout=10
        )
        print(f"[LICENSE] Worker 응답: {resp.status_code} {resp.text}")
        if resp.status_code == 200:
            return resp.json()
        else:
            return {
                "status":  STATUS_ERROR,
                "message": f"서버 오류 ({resp.status_code})"
            }
    except requests.exceptions.ConnectionError:
        return {
            "status":  STATUS_ERROR,
            "message": "네트워크 연결을 확인해주세요."
        }
    except requests.exceptions.Timeout:
        return {
            "status":  STATUS_ERROR,
            "message": "서버 응답 시간 초과."
        }
    except Exception as e:
        return {
            "status":  STATUS_ERROR,
            "message": str(e)[:50]
        }


def verify_and_get_status() -> dict:
    """
    앱 시작 시 호출.
    HWID 생성 → Worker 검증 (3초 타임아웃) → 실패 시 캐시 사용.
    반환: { hwid, status, plan, expires, message }
    """
    hwid = generate_hwid()

    # 온라인 검증 시도
    result = check_license(hwid)

    if result.get("status") in (STATUS_OK, STATUS_TRIAL, STATUS_EXPIRED, STATUS_BLOCKED):
        if result.get("status") in (STATUS_OK, STATUS_TRIAL):
            _save_cache(hwid, result)
        else:
            try:
                if os.path.exists(LICENSE_CACHE):
                    os.remove(LICENSE_CACHE)
            except Exception:
                pass
        result["hwid"] = hwid
        return result

    # 네트워크 오류 → 캐시 확인
    cached = _load_cache(hwid)
    if cached:
        cached_status = cached.get("status", "")
        if cached_status in (STATUS_OK, STATUS_TRIAL):
            print("   ℹ️  오프라인 → 캐시 라이선스 사용 (24시간 유효)")
            cached["hwid"]    = hwid
            cached["message"] = cached.get("message", "") + " (오프라인 캐시)"
            return cached
        else:
            cached["hwid"] = hwid
            return cached

    result["hwid"] = hwid
    return result


if __name__ == "__main__":
    print("🔑 라이선스 확인 중...")
    r = verify_and_get_status()
    print(f"HWID   : {r['hwid']}")
    print(f"상태   : {r['status']}")
    print(f"플랜   : {r.get('plan', '-')}")
    print(f"만료일 : {r.get('expires', '-')}")
    print(f"메시지 : {r.get('message', '-')}")