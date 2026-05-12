# Source Generated with Decompyle++
# File: launcher.pyc (Python 3.11)

'''
TubeUp 로컬 영상 생성기 - 런처
────────────────────────────────
실행 순서:
1. config.json 존재 확인
2. tubeup.kr 에서 라이선스 유효성 온라인 체크
3. Flask 로컬 서버 시작 (port 7070)
4. 브라우저 자동 오픈
'''
from __future__ import annotations
import sys
import os
import json
import time
import hashlib
import uuid
import platform
import threading
import subprocess
import requests
import ctypes
if getattr(sys, 'frozen', False):
    BASE_DIR = sys._MEIPASS
    APP_DIR = os.path.dirname(sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    APP_DIR = BASE_DIR
_IS_DEV_INSTALL = False

try:
    _IS_DEV_INSTALL = os.path.isdir(os.path.join(os.path.dirname(APP_DIR), '.git'))
except Exception:
    _IS_DEV_INSTALL = False


def _resolve_config_dir():
    """[appdata-migration] config.json + .machine_id 보관 폴더 결정.

    이전: APP_DIR (= exe 옆) 고정 → exe 위치 변경/바로가기/다운로드 폴더 방치 시 깨짐
    이유: 사용자가 받은 그대로 다운로드에 두거나 exe만 따로 옮기는 사례 다수
    동작: OS 표준 사용자 데이터 폴더 우선 (Win: %APPDATA%\\TubeUp,
          Mac: ~/Library/Application Support/TubeUp). 권한 문제로 실패하면
          APP_DIR 로 fallback (= 기존 동작 그대로 보존).
    dev 분리: _IS_DEV_INSTALL=True 면 폴더명에 '-dev' 접미사 붙여 배포본과 격리.
    """
    
    try:
        if sys.platform == 'win32':
            base = os.environ.get('APPDATA', '')
        elif sys.platform == 'darwin':
            base = os.path.expanduser('~/Library/Application Support')
        else:
            base = os.path.expanduser('~/.config')
        if base and os.path.isdir(base):
            _suffix = 'TubeUp-dev' if _IS_DEV_INSTALL else 'TubeUp'
            d = os.path.join(base, _suffix)
            os.makedirs(d, exist_ok = True)
            _t = os.path.join(d, '.write_test')
            _f = open(_t, 'w', encoding = 'utf-8')
            _f.write('1')
            
            try:
                None(None, None)
            with None:
                if not None:
                    
                    try:
                        
                        try:
                            os.remove(_t)
                            return d
                        except Exception:
                            pass

                        return APP_DIR




CONFIG_DIR = _resolve_config_dir()
CONFIG_PATH = os.path.join(CONFIG_DIR, 'config.json')
MID_FILE = os.path.join(CONFIG_DIR, '.machine_id')

def _is_tubeup_data_folder(path = None):
