"""테스트용 config.json 생성 스크립트"""
import sys, os
sys.path.insert(0, r'c:\Users\user\Desktop\Tube-up')
from dotenv import load_dotenv
load_dotenv(r'c:\Users\user\Desktop\Tube-up\.env')
import hmac, hashlib, base64, json, time

LICENSE_SECRET = os.getenv('LICENSE_SECRET_KEY', 'tubeup-local-license-secret-2024')
email = 'Kgb8905@gmail.com'
expires_at = int(time.time()) + 30 * 24 * 3600
payload = json.dumps({'email': email, 'expires': expires_at}, separators=(',', ':'))
sig = hmac.new(LICENSE_SECRET.encode(), payload.encode(), hashlib.sha256).hexdigest()
token = base64.urlsafe_b64encode(f'{payload}|{sig}'.encode()).decode()

config = {
    'gemini_api_key': os.getenv('GEMINI_API_KEY', ''),
    'license_token': token,
    'user_email': email,
    'issued_at': int(time.time()),
    'note': 'TubeUp 로컬 영상 생성기 설정 파일.'
}
config_path = r'c:\Users\user\Desktop\Tube-up\local_app\config.json'
with open(config_path, 'w', encoding='utf-8') as f:
    json.dump(config, f, ensure_ascii=False, indent=2)

print('config.json 생성 완료')
print(f'token 앞 50자: {token[:50]}...')

# 검증 테스트
decoded = base64.urlsafe_b64decode(token.encode()).decode()
p_str, s = decoded.rsplit('|', 1)
expected = hmac.new(LICENSE_SECRET.encode(), p_str.encode(), hashlib.sha256).hexdigest()
print(f'서명 일치: {hmac.compare_digest(s, expected)}')
p = json.loads(p_str)
hrs = (p['expires'] - int(time.time())) // 3600
print(f'email: {p["email"]}, 만료까지 {hrs}시간')
