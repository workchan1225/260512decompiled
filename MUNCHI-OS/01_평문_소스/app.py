# 디컴파일된 파일: app.pyc
# 원본 파일명 (.pyc 메타): app.py
# Python 3.14 바이트코드를 dis 모듈로 디스어셈블한 결과입니다.
# - import문, 함수 시그니처, docstring, 라우트 경로 등은 100% 복원됨
# - 함수 본문은 바이트코드 주석으로 표현 (실행 불가, 분석용)

# ─── Import문 ───
import os
import sys
import json
import threading
import queue
import subprocess
from flask import Flask
from dotenv import load_dotenv
from config import BASE_DIR
import logging
import webbrowser
import socket
import psutil
from scripting import SYSTEM_PROMPTS
from license import verify_and_get_status
import urllib.request
import re
import requests
from pipeline import run_pipeline
from pipeline import set_stop
from pipeline import resume_pipeline
from flask import send_file

# ─── 모듈 레벨 상수/문자열 ───
# const[0] = '\nMUNCHI-OS Flask Web UI - app.py v4\n변경:\n  - 라이선스 검증 (시작 시 + /api/license)\n  - Cloudflare Tunnel URL 자동 감지\n  - 프롬프트 저장 → custom_prompts.json 방식\n  - /api/stop, /api/resume, /api/env, /api/downloa...
# const[7] = 'StatusFilter'
# const[9] = 'TEMPLATES_AUTO_RELOAD'
# const[10] = 'werkzeug'
# const[31] = '/api/status'
# const[33] = '/api/license'
# const[35] = '/api/env'
# const[41] = '/api/prompts'
# const[44] = '/api/run'
# const[46] = '/api/stop'
# const[48] = '/api/resume'
# const[50] = '/api/stream'
# const[52] = '/api/download/<folder>'
# const[54] = '/api/open_folder/<folder>'
# const[56] = '__main__'
# const[58] = '   ⚠️  기존 프로세스 종료: PID '
# const[59] = '🍌 MUNCHI-OS UI 시작: http://localhost:'
# const[60] = '🌐 외부 접속 URL: '

# ─── 함수 정의 ───
"""
MUNCHI-OS Flask Web UI - app.py v4
변경:
  - 라이선스 검증 (시작 시 + /api/license)
  - Cloudflare Tunnel URL 자동 감지
  - 프롬프트 저장 → custom_prompts.json 방식
  - /api/stop, /api/resume, /api/env, /api/download, /api/open_folder
  - progress_queue flush (연속 실행 버그 수정)
  - custom topic_type 허용
"""

def StatusFilter():
    """StatusFilter"""
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    #   --           MAKE_CELL                0 (__classdict__)
    # 
    #   27           RESUME                   0
    #                LOAD_NAME                0 (__name__)
    #                STORE_NAME               1 (__module__)
    #                LOAD_CONST               0 ('StatusFilter')
    #                STORE_NAME               2 (__qualname__)
    #                LOAD_SMALL_INT          27
    #                STORE_NAME               3 (__firstlineno__)
    #                LOAD_LOCALS
    #                STORE_DEREF              0 (__classdict__)
    # 
    #   28           LOAD_CONST               1 (<code object filter at 0x000002551309B430, file "app.py", line 28>)
    #                MAKE_FUNCTION
    #                STORE_NAME               4 (filter)
    #                LOAD_CONST               2 (())
    #                STORE_NAME               5 (__static_attributes__)
    #                LOAD_FAST_BORROW         0 (__classdict__)
    #                STORE_NAME               6 (__classdictcell__)
    #                LOAD_CONST               3 (None)
    #                RETURN_VALUE
    # 
    # Disassembly of <code object filter at 0x000002551309B430, file "app.py", line 28>:
    #  28           RESUME                   0
    # 
    #  29           LOAD_CONST               0 ('/api/status')
    #               LOAD_FAST_BORROW         1 (record)
    #               LOAD_ATTR                1 (getMessage + NULL|self)
    #               CALL                     0
    #               CONTAINS_OP              1 (not in)
    #               RETURN_VALUE

    def filter(self, record):
        """/api/status"""
        # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
        #  28           RESUME                   0
        # 
        #  29           LOAD_CONST               0 ('/api/status')
        #               LOAD_FAST_BORROW         1 (record)
        #               LOAD_ATTR                1 (getMessage + NULL|self)
        #               CALL                     0
        #               CONTAINS_OP              1 (not in)
        #               RETURN_VALUE

def load_custom_prompts(format):
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    #  47           RESUME                   0
    #               LOAD_FAST_BORROW         0 (format)
    #               LOAD_SMALL_INT           2
    #               COMPARE_OP             132 (>)
    #               POP_JUMP_IF_FALSE        3 (to L1)
    #               NOT_TAKEN
    #               LOAD_COMMON_CONSTANT     1 (NotImplementedError)
    #               RAISE_VARARGS            1
    #       L1:     LOAD_CONST               1 ('return')
    #               LOAD_GLOBAL              0 (dict)
    #               BUILD_MAP                1
    #               RETURN_VALUE

def load_custom_prompts():
    """r"""
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    #   47            RESUME                   0
    # 
    #   48            LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR                2 (path)
    #                 LOAD_ATTR                5 (exists + NULL|self)
    #                 LOAD_GLOBAL              6 (PROMPTS_FILE)
    #                 CALL                     1
    #                 TO_BOOL
    #                 POP_JUMP_IF_FALSE       61 (to L5)
    #                 NOT_TAKEN
    # 
    #   49            NOP
    # 
    #   50    L1:     LOAD_GLOBAL              9 (open + NULL)
    #                 LOAD_GLOBAL              6 (PROMPTS_FILE)
    #                 LOAD_CONST               0 ('r')
    #                 LOAD_CONST               1 ('utf-8')
    #                 LOAD_CONST               2 (('encoding',))
    #                 CALL_KW                  3
    #                 COPY                     1
    #                 LOAD_SPECIAL             1 (__exit__)
    #                 SWAP                     2
    #                 SWAP                     3
    #                 LOAD_SPECIAL             0 (__enter__)
    #                 CALL                     0
    #         L2:     STORE_FAST               0 (f)
    # 
    #   51            LOAD_GLOBAL             10 (json)
    #                 LOAD_ATTR               12 (load)
    #                 PUSH_NULL
    #                 LOAD_FAST_BORROW         0 (f)
    #                 CALL                     1
    # 
    #   50    L3:     SWAP                     3
    #                 SWAP                     2
    #                 LOAD_CONST               3 (None)
    #                 LOAD_CONST               3 (None)
    #                 LOAD_CONST               3 (None)
    #                 CALL                     3
    #                 POP_TOP
    #         L4:     RETURN_VALUE
    # 
    #   54    L5:     NOP
    # 
    #   55    L6:     LOAD_CONST               4 ('scripting')
    #                 LOAD_GLOBAL             16 (sys)
    #                 LOAD_ATTR               18 (modules)
    #                 CONTAINS_OP              0 (in)
    #                 POP_JUMP_IF_FALSE       18 (to L7)
    #                 NOT_TAKEN
    # 
    #   56            LOAD_GLOBAL             16 (sys)
    #                 LOAD_ATTR               18 (modules)
    #                 LOAD_CONST               4 ('scripting')
    #                 DELETE_SUBSCR
    # 
    #   57    L7:     LOAD_SMALL_INT           0
    #                 LOAD_CONST               5 (('SYSTEM_PROMPTS', 'USER_PROMPTS'))
    #                 IMPORT_NAME             10 (scripting)
    #                 IMPORT_FROM             11 (SYSTEM_PROMPTS)
    #                 STORE_FAST               1 (SYSTEM_PROMPTS)
    #                 IMPORT_FROM             12 (USER_PROMPTS)
    #                 STORE_FAST               2 (USER_PROMPTS)
    #                 POP_TOP
    # 
    #   58            LOAD_CONST               6 ('system')
    #                 LOAD_GLOBAL             27 (dict + NULL)
    #                 LOAD_FAST_BORROW         1 (SYSTEM_PROMPTS)
    #                 CALL                     1
    #                 LOAD_CONST               7 ('user')
    #                 LOAD_GLOBAL             27 (dict + NULL)
    #                 LOAD_FAST_BORROW         2 (USER_PROMPTS)
    #                 CALL                     1
    #                 BUILD_MAP                2
    #         L8:     RETURN_VALUE
    # 
    #   50    L9:     PUSH_EXC_INFO
    #                 WITH_EXCEPT_START
    #                 TO_BOOL
    #                 POP_JUMP_IF_TRUE         2 (to L10)
    #                 NOT_TAKEN
    #                 RERAISE                  2
    #        L10:     POP_TOP
    #        L11:     POP_EXCEPT
    #                 POP_TOP
    #                 POP_TOP
    #                 POP_TOP
    #        L12:     JUMP_BACKWARD_NO_INTERRUPT 87 (to L5)
    # 
    #   --   L13:     COPY                     3
    #                 POP_EXCEPT
    #                 RERAISE                  1
    #        L14:     PUSH_EXC_INFO
    # 
    #   52            LOAD_GLOBAL             14 (Exception)
    #                 CHECK_EXC_MATCH
    #                 POP_JUMP_IF_FALSE        4 (to L16)
    #                 NOT_TAKEN
    #                 POP_TOP
    # 
    #   53   L15:     POP_EXCEPT
    #                 JUMP_BACKWARD_NO_INTERRUPT 103 (to L5)
    # 
    #   52   L16:     RERAISE                  0
    # 
    #   --   L17:     COPY                     3
    #                 POP_EXCEPT
    #                 RERAISE                  1
    #        L18:     PUSH_EXC_INFO
    # 
    #   59            LOAD_GLOBAL             14 (Exception)
    #                 CHECK_EXC_MATCH
    #                 POP_JUMP_IF_FALSE       24 (to L23)
    #                 NOT_TAKEN
    #                 STORE_FAST               3 (e)
    # 
    #   60   L19:     LOAD_CONST               8 ('error')
    #                 LOAD_GLOBAL             29 (str + NULL)
    #                 LOAD_FAST                3 (e)
    #                 CALL                     1
    #                 BUILD_MAP                1
    #        L20:     SWAP                     2
    #        L21:     POP_EXCEPT
    #                 LOAD_CONST               3 (None)
    #                 STORE_FAST               3 (e)
    #                 DELETE_FAST              3 (e)
    #                 RETURN_VALUE
    # 
    #   --   L22:     LOAD_CONST               3 (None)
    #                 STORE_FAST               3 (e)
    #                 DELETE_FAST              3 (e)
    #                 RERAISE                  1
    # 
    #   59   L23:     RERAISE                  0
    # 
    #   --   L24:     COPY                     3
    #                 POP_EXCEPT
    #                 RERAISE                  1
    # ExceptionTable:
    #   L1 to L2 -> L14 [0]
    #   L2 to L3 -> L9 [2] lasti
    #   L3 to L4 -> L14 [0]
    #   L6 to L8 -> L18 [0]
    #   L9 to L11 -> L13 [4] lasti
    #   L11 to L12 -> L14 [0]
    #   L13 to L14 -> L14 [0]
    #   L14 to L15 -> L17 [1] lasti
    #   L16 to L17 -> L17 [1] lasti
    #   L18 to L19 -> L24 [1] lasti
    #   L19 to L20 -> L22 [1] lasti
    #   L20 to L21 -> L24 [1] lasti
    #   L22 to L24 -> L24 [1] lasti

def save_custom_prompts(format):
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    #  63           RESUME                   0
    #               LOAD_FAST_BORROW         0 (format)
    #               LOAD_SMALL_INT           2
    #               COMPARE_OP             132 (>)
    #               POP_JUMP_IF_FALSE        3 (to L1)
    #               NOT_TAKEN
    #               LOAD_COMMON_CONSTANT     1 (NotImplementedError)
    #               RAISE_VARARGS            1
    #       L1:     LOAD_CONST               1 ('data')
    #               LOAD_GLOBAL              0 (dict)
    #               LOAD_CONST               2 ('return')
    #               LOAD_GLOBAL              2 (bool)
    #               BUILD_MAP                2
    #               RETURN_VALUE

def save_custom_prompts(data):
    """error"""
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    #   63            RESUME                   0
    # 
    #   64            NOP
    # 
    #   65    L1:     LOAD_GLOBAL              1 (load_custom_prompts + NULL)
    #                 CALL                     0
    #                 STORE_FAST               1 (existing)
    # 
    #   66            LOAD_CONST               0 ('error')
    #                 LOAD_FAST_BORROW         1 (existing)
    #                 CONTAINS_OP              0 (in)
    #                 POP_JUMP_IF_FALSE        7 (to L2)
    #                 NOT_TAKEN
    # 
    #   67            LOAD_CONST               1 ('system')
    #                 BUILD_MAP                0
    #                 LOAD_CONST               2 ('user')
    #                 BUILD_MAP                0
    #                 BUILD_MAP                2
    #                 STORE_FAST               1 (existing)
    # 
    #   68    L2:     LOAD_FAST_BORROW         0 (data)
    #                 LOAD_ATTR                3 (get + NULL|self)
    #                 LOAD_CONST               1 ('system')
    #                 BUILD_MAP                0
    #                 CALL                     2
    #                 LOAD_ATTR                5 (items + NULL|self)
    #                 CALL                     0
    #                 GET_ITER
    #         L3:     FOR_ITER                25 (to L4)
    #                 UNPACK_SEQUENCE          2
    #                 STORE_FAST_STORE_FAST   35 (topic_type, prompt)
    # 
    #   69            LOAD_FAST_BORROW_LOAD_FAST_BORROW 49 (prompt, existing)
    #                 LOAD_ATTR                7 (setdefault + NULL|self)
    #                 LOAD_CONST               1 ('system')
    #                 BUILD_MAP                0
    #                 CALL                     2
    #                 LOAD_FAST_BORROW         2 (topic_type)
    #                 STORE_SUBSCR
    #                 JUMP_BACKWARD           27 (to L3)
    # 
    #   68    L4:     END_FOR
    #                 POP_ITER
    # 
    #   70            LOAD_FAST_BORROW         0 (data)
    #                 LOAD_ATTR                3 (get + NULL|self)
    #                 LOAD_CONST               2 ('user')
    #                 BUILD_MAP                0
    #                 CALL                     2
    #                 LOAD_ATTR                5 (items + NULL|self)
    #                 CALL                     0
    #                 GET_ITER
    #         L5:     FOR_ITER                25 (to L6)
    #                 UNPACK_SEQUENCE          2
    #                 STORE_FAST_STORE_FAST   35 (topic_type, prompt)
    # 
    #   71            LOAD_FAST_BORROW_LOAD_FAST_BORROW 49 (prompt, existing)
    #                 LOAD_ATTR                7 (setdefault + NULL|self)
    #                 LOAD_CONST               2 ('user')
    #                 BUILD_MAP                0
    #                 CALL                     2
    #                 LOAD_FAST_BORROW         2 (topic_type)
    #                 STORE_SUBSCR
    #                 JUMP_BACKWARD           27 (to L5)
    # 
    #   70    L6:     END_FOR
    #                 POP_ITER
    # 
    #   72            LOAD_GLOBAL              9 (open + NULL)
    #                 LOAD_GLOBAL             10 (PROMPTS_FILE)
    #                 LOAD_CONST               3 ('w')
    #                 LOAD_CONST               4 ('utf-8')
    #                 LOAD_CONST               5 (('encoding',))
    #                 CALL_KW                  3
    #                 COPY                     1
    #                 LOAD_SPECIAL             1 (__exit__)
    #                 SWAP                     2
    #                 SWAP                     3
    #                 LOAD_SPECIAL             0 (__enter__)
    #                 CALL                     0
    #         L7:     STORE_FAST               4 (f)
    # 
    #   73            LOAD_GLOBAL             12 (json)
    #                 LOAD_ATTR               14 (dump)
    #                 PUSH_NULL
    #                 LOAD_FAST_BORROW_LOAD_FAST_BORROW 20 (existing, f)
    #                 LOAD_CONST               6 (False)
    #                 LOAD_SMALL_INT           2
    #                 LOAD_CONST               7 (('ensure_ascii', 'indent'))
    #                 CALL_KW                  4
    #                 POP_TOP
    # 
    #   72    L8:     LOAD_CONST               8 (None)
    #                 LOAD_CONST               8 (None)
    #                 LOAD_CONST               8 (None)
    #                 CALL                     3
    #                 POP_TOP
    # 
    #   74    L9:     LOAD_CONST               9 (True)
    #                 RETURN_VALUE
    # 
    #   72   L10:     PUSH_EXC_INFO
    #                 WITH_EXCEPT_START
    #                 TO_BOOL
    #                 POP_JUMP_IF_TRUE         2 (to L11)
    #                 NOT_TAKEN
    #                 RERAISE                  2
    #        L11:     POP_TOP
    #        L12:     POP_EXCEPT
    #                 POP_TOP
    #                 POP_TOP
    #                 POP_TOP
    # 
    #   74   L13:     LOAD_CONST               9 (True)
    #                 RETURN_VALUE
    # 
    #   --   L14:     COPY                     3
    #                 POP_EXCEPT
    #                 RERAISE                  1
    #        L15:     PUSH_EXC_INFO
    # 
    #   75            LOAD_GLOBAL             16 (Exception)
    #                 CHECK_EXC_MATCH
    #                 POP_JUMP_IF_FALSE       26 (to L19)
    #                 NOT_TAKEN
    #                 STORE_FAST               5 (e)
    # 
    #   76   L16:     LOAD_GLOBAL             19 (print + NULL)
    #                 LOAD_CONST              10 ('프롬프트 저장 오류: ')
    #                 LOAD_FAST                5 (e)
    #                 FORMAT_SIMPLE
    #                 BUILD_STRING             2
    #                 CALL                     1
    #                 POP_TOP
    # 
    #   77   L17:     POP_EXCEPT
    #                 LOAD_CONST               8 (None)
    #                 STORE_FAST               5 (e)
    #                 DELETE_FAST              5 (e)
    #                 LOAD_CONST               6 (False)
    #                 RETURN_VALUE
    # 
    #   --   L18:     LOAD_CONST               8 (None)
    #                 STORE_FAST               5 (e)
    #                 DELETE_FAST              5 (e)
    #                 RERAISE                  1
    # 
    #   75   L19:     RERAISE                  0
    # 
    #   --   L20:     COPY                     3
    #                 POP_EXCEPT
    #                 RERAISE                  1
    # ExceptionTable:
    #   L1 to L7 -> L15 [0]
    #   L7 to L8 -> L10 [2] lasti
    #   L8 to L9 -> L15 [0]
    #   L10 to L12 -> L14 [4] lasti
    #   L12 to L13 -> L15 [0]
    #   L14 to L15 -> L15 [0]
    #   L15 to L16 -> L20 [1] lasti
    #   L16 to L17 -> L18 [1] lasti
    #   L18 to L20 -> L20 [1] lasti

def read_env_file(format):
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    #  91           RESUME                   0
    #               LOAD_FAST_BORROW         0 (format)
    #               LOAD_SMALL_INT           2
    #               COMPARE_OP             132 (>)
    #               POP_JUMP_IF_FALSE        3 (to L1)
    #               NOT_TAKEN
    #               LOAD_COMMON_CONSTANT     1 (NotImplementedError)
    #               RAISE_VARARGS            1
    #       L1:     LOAD_CONST               1 ('return')
    #               LOAD_GLOBAL              0 (dict)
    #               BUILD_MAP                1
    #               RETURN_VALUE

def read_env_file():
    """.env"""
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    #   91            RESUME                   0
    # 
    #   92            LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR                2 (path)
    #                 LOAD_ATTR                5 (join + NULL|self)
    #                 LOAD_GLOBAL              6 (BASE_DIR)
    #                 LOAD_CONST               0 ('.env')
    #                 CALL                     2
    #                 STORE_FAST               0 (env_path)
    # 
    #   93            BUILD_MAP                0
    #                 STORE_FAST               1 (result)
    # 
    #   94            NOP
    # 
    #   95    L1:     LOAD_GLOBAL              9 (open + NULL)
    #                 LOAD_FAST_BORROW         0 (env_path)
    #                 LOAD_CONST               1 ('r')
    #                 LOAD_CONST               2 ('utf-8')
    #                 LOAD_CONST               3 (('encoding',))
    #                 CALL_KW                  3
    #                 COPY                     1
    #                 LOAD_SPECIAL             1 (__exit__)
    #                 SWAP                     2
    #                 SWAP                     3
    #                 LOAD_SPECIAL             0 (__enter__)
    #                 CALL                     0
    #         L2:     STORE_FAST               2 (f)
    # 
    #   96            LOAD_FAST_BORROW         2 (f)
    #                 GET_ITER
    #         L3:     FOR_ITER               105 (to L8)
    #                 STORE_FAST               3 (line)
    # 
    #   97            LOAD_FAST_BORROW         3 (line)
    #                 LOAD_ATTR               11 (strip + NULL|self)
    #                 CALL                     0
    #                 STORE_FAST               3 (line)
    # 
    #   98            LOAD_CONST               4 ('=')
    #                 LOAD_FAST_BORROW         3 (line)
    #                 CONTAINS_OP              0 (in)
    #         L4:     POP_JUMP_IF_TRUE         3 (to L5)
    #                 NOT_TAKEN
    #                 JUMP_BACKWARD           28 (to L3)
    #         L5:     LOAD_FAST_BORROW         3 (line)
    #                 LOAD_ATTR               13 (startswith + NULL|self)
    #                 LOAD_CONST               5 ('#')
    #                 CALL                     1
    #                 TO_BOOL
    #         L6:     POP_JUMP_IF_FALSE        3 (to L7)
    #                 NOT_TAKEN
    #                 JUMP_BACKWARD           53 (to L3)
    # 
    #   99    L7:     LOAD_FAST_BORROW         3 (line)
    #                 LOAD_ATTR               15 (split + NULL|self)
    #                 LOAD_CONST               4 ('=')
    #                 LOAD_SMALL_INT           1
    #                 CALL                     2
    #                 UNPACK_SEQUENCE          2
    #                 STORE_FAST_STORE_FAST   69 (key, val)
    # 
    #  100            LOAD_FAST_BORROW         5 (val)
    #                 LOAD_ATTR               11 (strip + NULL|self)
    #                 CALL                     0
    #                 LOAD_FAST_BORROW_LOAD_FAST_BORROW 20 (result, key)
    #                 LOAD_ATTR               11 (strip + NULL|self)
    #                 CALL                     0
    #                 STORE_SUBSCR
    #                 JUMP_BACKWARD          107 (to L3)
    # 
    #   96    L8:     END_FOR
    #                 POP_ITER
    # 
    #   95    L9:     LOAD_CONST               6 (None)
    #                 LOAD_CONST               6 (None)
    #                 LOAD_CONST               6 (None)
    #                 CALL                     3
    #                 POP_TOP
    # 
    #  103   L10:     LOAD_FAST_BORROW         1 (result)
    #                 RETURN_VALUE
    # 
    #   95   L11:     PUSH_EXC_INFO
    #                 WITH_EXCEPT_START
    #                 TO_BOOL
    #                 POP_JUMP_IF_TRUE         2 (to L12)
    #                 NOT_TAKEN
    #                 RERAISE                  2
    #        L12:     POP_TOP
    #        L13:     POP_EXCEPT
    #                 POP_TOP
    #                 POP_TOP
    #                 POP_TOP
    # 
    #  103   L14:     LOAD_FAST                1 (result)
    #                 RETURN_VALUE
    # 
    #   --   L15:     COPY                     3
    #                 POP_EXCEPT
    #                 RERAISE                  1
    #        L16:     PUSH_EXC_INFO
    # 
    #  101            LOAD_GLOBAL             16 (Exception)
    #                 CHECK_EXC_MATCH
    #                 POP_JUMP_IF_FALSE        5 (to L18)
    #                 NOT_TAKEN
    #                 POP_TOP
    # 
    #  102   L17:     POP_EXCEPT
    # 
    #  103            LOAD_FAST                1 (result)
    #                 RETURN_VALUE
    # 
    #  101   L18:     RERAISE                  0
    # 
    #   --   L19:     COPY                     3
    #                 POP_EXCEPT
    #                 RERAISE                  1
    # ExceptionTable:
    #   L1 to L2 -> L16 [0]
    #   L2 to L4 -> L11 [2] lasti
    #   L5 to L6 -> L11 [2] lasti
    #   L7 to L9 -> L11 [2] lasti
    #   L9 to L10 -> L16 [0]
    #   L11 to L13 -> L15 [4] lasti
    #   L13 to L14 -> L16 [0]
    #   L15 to L16 -> L16 [0]
    #   L16 to L17 -> L19 [1] lasti
    #   L18 to L19 -> L19 [1] lasti

def write_env_file(format):
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    # 106           RESUME                   0
    #               LOAD_FAST_BORROW         0 (format)
    #               LOAD_SMALL_INT           2
    #               COMPARE_OP             132 (>)
    #               POP_JUMP_IF_FALSE        3 (to L1)
    #               NOT_TAKEN
    #               LOAD_COMMON_CONSTANT     1 (NotImplementedError)
    #               RAISE_VARARGS            1
    #       L1:     LOAD_CONST               1 ('updates')
    #               LOAD_GLOBAL              0 (dict)
    #               BUILD_MAP                1
    #               RETURN_VALUE

def write_env_file(updates):
    """.env"""
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    #  106            RESUME                   0
    # 
    #  107            LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR                2 (path)
    #                 LOAD_ATTR                5 (join + NULL|self)
    #                 LOAD_GLOBAL              6 (BASE_DIR)
    #                 LOAD_CONST               0 ('.env')
    #                 CALL                     2
    #                 STORE_FAST               1 (env_path)
    # 
    #  108            NOP
    # 
    #  109    L1:     LOAD_GLOBAL              9 (open + NULL)
    #                 LOAD_FAST_BORROW         1 (env_path)
    #                 LOAD_CONST               1 ('r')
    #                 LOAD_CONST               2 ('utf-8')
    #                 LOAD_CONST               3 (('encoding',))
    #                 CALL_KW                  3
    #                 COPY                     1
    #                 LOAD_SPECIAL             1 (__exit__)
    #                 SWAP                     2
    #                 SWAP                     3
    #                 LOAD_SPECIAL             0 (__enter__)
    #                 CALL                     0
    #         L2:     STORE_FAST               2 (f)
    # 
    #  110            LOAD_FAST_BORROW         2 (f)
    #                 LOAD_ATTR               11 (readlines + NULL|self)
    #                 CALL                     0
    #                 STORE_FAST               3 (lines)
    # 
    #  109    L3:     LOAD_CONST               4 (None)
    #                 LOAD_CONST               4 (None)
    #                 LOAD_CONST               4 (None)
    #                 CALL                     3
    #                 POP_TOP
    # 
    #  113    L4:     LOAD_GLOBAL             15 (set + NULL)
    #                 CALL                     0
    #                 STORE_FAST               4 (updated_keys)
    # 
    #  114            BUILD_LIST               0
    #                 STORE_FAST               5 (new_lines)
    # 
    #  115            LOAD_FAST_CHECK          3 (lines)
    #                 GET_ITER
    #         L5:     FOR_ITER               173 (to L7)
    #                 STORE_FAST               6 (line)
    # 
    #  116            LOAD_FAST                6 (line)
    #                 LOAD_ATTR               17 (strip + NULL|self)
    #                 CALL                     0
    #                 STORE_FAST               7 (stripped)
    # 
    #  117            LOAD_CONST               5 ('=')
    #                 LOAD_FAST                7 (stripped)
    #                 CONTAINS_OP              0 (in)
    #                 POP_JUMP_IF_FALSE      131 (to L6)
    #                 NOT_TAKEN
    #                 LOAD_FAST                7 (stripped)
    #                 LOAD_ATTR               19 (startswith + NULL|self)
    #                 LOAD_CONST               6 ('#')
    #                 CALL                     1
    #                 TO_BOOL
    #                 POP_JUMP_IF_TRUE       108 (to L6)
    #                 NOT_TAKEN
    # 
    #  118            LOAD_FAST                7 (stripped)
    #                 LOAD_ATTR               21 (split + NULL|self)
    #                 LOAD_CONST               5 ('=')
    #                 LOAD_SMALL_INT           1
    #                 CALL                     2
    #                 LOAD_SMALL_INT           0
    #                 BINARY_OP               26 ([])
    #                 LOAD_ATTR               17 (strip + NULL|self)
    #                 CALL                     0
    #                 STORE_FAST               8 (key)
    # 
    #  119            LOAD_FAST_LOAD_FAST    128 (key, updates)
    #                 CONTAINS_OP              0 (in)
    #                 POP_JUMP_IF_FALSE       63 (to L6)
    #                 NOT_TAKEN
    #                 LOAD_FAST_LOAD_FAST      8 (updates, key)
    #                 BINARY_OP               26 ([])
    #                 TO_BOOL
    #                 POP_JUMP_IF_FALSE       49 (to L6)
    #                 NOT_TAKEN
    # 
    #  120            LOAD_FAST                5 (new_lines)
    #                 LOAD_ATTR               23 (append + NULL|self)
    #                 LOAD_FAST                8 (key)
    #                 FORMAT_SIMPLE
    #                 LOAD_CONST               5 ('=')
    #                 LOAD_FAST_LOAD_FAST      8 (updates, key)
    #                 BINARY_OP               26 ([])
    #                 FORMAT_SIMPLE
    #                 LOAD_CONST               7 ('\n')
    #                 BUILD_STRING             4
    #                 CALL                     1
    #                 POP_TOP
    # 
    #  121            LOAD_FAST                4 (updated_keys)
    #                 LOAD_ATTR               25 (add + NULL|self)
    #                 LOAD_FAST                8 (key)
    #                 CALL                     1
    #                 POP_TOP
    # 
    #  122            JUMP_BACKWARD          156 (to L5)
    # 
    #  123    L6:     LOAD_FAST                5 (new_lines)
    #                 LOAD_ATTR               23 (append + NULL|self)
    #                 LOAD_FAST                6 (line)
    #                 CALL                     1
    #                 POP_TOP
    #                 JUMP_BACKWARD          175 (to L5)
    # 
    #  115    L7:     END_FOR
    #                 POP_ITER
    # 
    #  124            LOAD_FAST                0 (updates)
    #                 LOAD_ATTR               27 (items + NULL|self)
    #                 CALL                     0
    #                 GET_ITER
    #         L8:     FOR_ITER                46 (to L11)
    #                 UNPACK_SEQUENCE          2
    #                 STORE_FAST_STORE_FAST  137 (key, val)
    # 
    #  125            LOAD_FAST_LOAD_FAST    132 (key, updated_keys)
    #                 CONTAINS_OP              1 (not in)
    #                 POP_JUMP_IF_TRUE         3 (to L9)
    #                 NOT_TAKEN
    #                 JUMP_BACKWARD           13 (to L8)
    #         L9:     LOAD_FAST                9 (val)
    #                 TO_BOOL
    #                 POP_JUMP_IF_TRUE         3 (to L10)
    #                 NOT_TAKEN
    #                 JUMP_BACKWARD           23 (to L8)
    # 
    #  126   L10:     LOAD_FAST                5 (new_lines)
    #                 LOAD_ATTR               23 (append + NULL|self)
    #                 LOAD_FAST                8 (key)
    #                 FORMAT_SIMPLE
    #                 LOAD_CONST               5 ('=')
    #                 LOAD_FAST                9 (val)
    #                 FORMAT_SIMPLE
    #                 LOAD_CONST               7 ('\n')
    #                 BUILD_STRING             4
    #                 CALL                     1
    #                 POP_TOP
    #                 JUMP_BACKWARD           48 (to L8)
    # 
    #  124   L11:     END_FOR
    #                 POP_ITER
    # 
    #  127            LOAD_GLOBAL              9 (open + NULL)
    #                 LOAD_FAST                1 (env_path)
    #                 LOAD_CONST               8 ('w')
    #                 LOAD_CONST               2 ('utf-8')
    #                 LOAD_CONST               3 (('encoding',))
    #                 CALL_KW                  3
    #                 COPY                     1
    #                 LOAD_SPECIAL             1 (__exit__)
    #                 SWAP                     2
    #                 SWAP                     3
    #                 LOAD_SPECIAL             0 (__enter__)
    #                 CALL                     0
    #        L12:     STORE_FAST               2 (f)
    # 
    #  128            LOAD_FAST                2 (f)
    #                 LOAD_ATTR               29 (writelines + NULL|self)
    #                 LOAD_FAST                5 (new_lines)
    #                 CALL                     1
    #                 POP_TOP
    # 
    #  127   L13:     LOAD_CONST               4 (None)
    #                 LOAD_CONST               4 (None)
    #                 LOAD_CONST               4 (None)
    #                 CALL                     3
    #                 POP_TOP
    # 
    #  129   L14:     LOAD_FAST                0 (updates)
    #                 LOAD_ATTR               27 (items + NULL|self)
    #                 CALL                     0
    #                 GET_ITER
    #        L15:     FOR_ITER                34 (to L17)
    #                 UNPACK_SEQUENCE          2
    #                 STORE_FAST_STORE_FAST  137 (key, val)
    # 
    #  130            LOAD_FAST                9 (val)
    #                 TO_BOOL
    #                 POP_JUMP_IF_TRUE         3 (to L16)
    #                 NOT_TAKEN
    #                 JUMP_BACKWARD           15 (to L15)
    # 
    #  131   L16:     LOAD_FAST                9 (val)
    #                 LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR               30 (environ)
    #                 LOAD_FAST                8 (key)
    #                 STORE_SUBSCR
    #                 JUMP_BACKWARD           36 (to L15)
    # 
    #  129   L17:     END_FOR
    #                 POP_ITER
    #                 LOAD_CONST               4 (None)
    #                 RETURN_VALUE
    # 
    #  109   L18:     PUSH_EXC_INFO
    #                 WITH_EXCEPT_START
    #                 TO_BOOL
    #                 POP_JUMP_IF_TRUE         2 (to L19)
    #                 NOT_TAKEN
    #                 RERAISE                  2
    #        L19:     POP_TOP
    #        L20:     POP_EXCEPT
    #                 POP_TOP
    #                 POP_TOP
    #                 POP_TOP
    #        L21:     EXTENDED_ARG             1
    #                 JUMP_BACKWARD_NO_INTERRUPT 378 (to L4)
    # 
    #   --   L22:     COPY                     3
    #                 POP_EXCEPT
    #                 RERAISE                  1
    #        L23:     PUSH_EXC_INFO
    # 
    #  111            LOAD_GLOBAL             12 (FileNotFoundError)
    #                 CHECK_EXC_MATCH
    #                 POP_JUMP_IF_FALSE        7 (to L25)
    #                 NOT_TAKEN
    #                 POP_TOP
    # 
    #  112            BUILD_LIST               0
    #                 STORE_FAST               3 (lines)
    #        L24:     POP_EXCEPT
    #                 EXTENDED_ARG             1
    #                 JUMP_BACKWARD_NO_INTERRUPT 397 (to L4)
    # 
    #  111   L25:     RERAISE                  0
    # 
    #   --   L26:     COPY                     3
    #                 POP_EXCEPT
    #                 RERAISE                  1
    # 
    #  127   L27:     PUSH_EXC_INFO
    #                 WITH_EXCEPT_START
    #                 TO_BOOL
    #                 POP_JUMP_IF_TRUE         2 (to L28)
    #                 NOT_TAKEN
    #                 RERAISE                  2
    #        L28:     POP_TOP
    #        L29:     POP_EXCEPT
    #                 POP_TOP
    #                 POP_TOP
    #                 POP_TOP
    #                 JUMP_BACKWARD_NO_INTERRUPT 112 (to L14)
    # 
    #   --   L30:     COPY                     3
    #                 POP_EXCEPT
    #                 RERAISE                  1
    # ExceptionTable:
    #   L1 to L2 -> L23 [0]
    #   L2 to L3 -> L18 [2] lasti
    #   L3 to L4 -> L23 [0]
    #   L12 to L13 -> L27 [2] lasti
    #   L18 to L20 -> L22 [4] lasti
    #   L20 to L21 -> L23 [0]
    #   L22 to L23 -> L23 [0]
    #   L23 to L24 -> L26 [1] lasti
    #   L25 to L26 -> L26 [1] lasti
    #   L27 to L29 -> L30 [4] lasti

def get_license_status(format):
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    # 136           RESUME                   0
    #               LOAD_FAST_BORROW         0 (format)
    #               LOAD_SMALL_INT           2
    #               COMPARE_OP             132 (>)
    #               POP_JUMP_IF_FALSE        3 (to L1)
    #               NOT_TAKEN
    #               LOAD_COMMON_CONSTANT     1 (NotImplementedError)
    #               RAISE_VARARGS            1
    #       L1:     LOAD_CONST               1 ('force_refresh')
    #               LOAD_GLOBAL              0 (bool)
    #               LOAD_CONST               2 ('return')
    #               LOAD_GLOBAL              2 (dict)
    #               BUILD_MAP                2
    #               RETURN_VALUE

def get_license_status(force_refresh):
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    #  136            RESUME                   0
    # 
    #  138            NOP
    # 
    #  139    L1:     LOAD_SMALL_INT           0
    #                 LOAD_CONST               1 (('verify_and_get_status',))
    #                 IMPORT_NAME              0 (license)
    #                 IMPORT_FROM              1 (verify_and_get_status)
    #                 STORE_FAST               1 (verify_and_get_status)
    #                 POP_TOP
    # 
    #  140            LOAD_FAST_BORROW         1 (verify_and_get_status)
    #                 PUSH_NULL
    #                 CALL                     0
    #                 STORE_FAST               2 (result)
    # 
    #  141            LOAD_FAST_BORROW         2 (result)
    #                 STORE_GLOBAL             2 (_license_cache)
    # 
    #  142            LOAD_FAST_BORROW         2 (result)
    #         L2:     RETURN_VALUE
    # 
    #   --    L3:     PUSH_EXC_INFO
    # 
    #  143            LOAD_GLOBAL              6 (Exception)
    #                 CHECK_EXC_MATCH
    #                 POP_JUMP_IF_FALSE       51 (to L11)
    #                 NOT_TAKEN
    #                 STORE_FAST               3 (e)
    # 
    #  144    L4:     LOAD_GLOBAL              4 (_license_cache)
    #                 TO_BOOL
    #                 POP_JUMP_IF_FALSE       12 (to L7)
    #                 NOT_TAKEN
    # 
    #  145            LOAD_GLOBAL              4 (_license_cache)
    #         L5:     SWAP                     2
    #         L6:     POP_EXCEPT
    #                 LOAD_CONST               2 (None)
    #                 STORE_FAST               3 (e)
    #                 DELETE_FAST              3 (e)
    #                 RETURN_VALUE
    # 
    #  146    L7:     LOAD_CONST               3 ('status')
    #                 LOAD_CONST               4 ('error')
    #                 LOAD_CONST               5 ('hwid')
    #                 LOAD_CONST               6 ('알 수 없음')
    #                 LOAD_CONST               7 ('message')
    #                 LOAD_GLOBAL              9 (str + NULL)
    #                 LOAD_FAST                3 (e)
    #                 CALL                     1
    #                 BUILD_MAP                3
    #         L8:     SWAP                     2
    #         L9:     POP_EXCEPT
    #                 LOAD_CONST               2 (None)
    #                 STORE_FAST               3 (e)
    #                 DELETE_FAST              3 (e)
    #                 RETURN_VALUE
    # 
    #   --   L10:     LOAD_CONST               2 (None)
    #                 STORE_FAST               3 (e)
    #                 DELETE_FAST              3 (e)
    #                 RERAISE                  1
    # 
    #  143   L11:     RERAISE                  0
    # 
    #   --   L12:     COPY                     3
    #                 POP_EXCEPT
    #                 RERAISE                  1
    # ExceptionTable:
    #   L1 to L2 -> L3 [0]
    #   L3 to L4 -> L12 [1] lasti
    #   L4 to L5 -> L10 [1] lasti
    #   L5 to L6 -> L12 [1] lasti
    #   L7 to L8 -> L10 [1] lasti
    #   L8 to L9 -> L12 [1] lasti
    #   L10 to L12 -> L12 [1] lasti

def get_tunnel_url(format):
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    # 151           RESUME                   0
    #               LOAD_FAST_BORROW         0 (format)
    #               LOAD_SMALL_INT           2
    #               COMPARE_OP             132 (>)
    #               POP_JUMP_IF_FALSE        3 (to L1)
    #               NOT_TAKEN
    #               LOAD_COMMON_CONSTANT     1 (NotImplementedError)
    #               RAISE_VARARGS            1
    #       L1:     LOAD_CONST               1 ('return')
    #               LOAD_GLOBAL              0 (str)
    #               BUILD_MAP                1
    #               RETURN_VALUE

def get_tunnel_url():
    """tunnel_url.txt"""
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    #  151            RESUME                   0
    # 
    #  152            LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR                2 (path)
    #                 LOAD_ATTR                5 (join + NULL|self)
    #                 LOAD_GLOBAL              6 (BASE_DIR)
    #                 LOAD_CONST               0 ('tunnel_url.txt')
    #                 CALL                     2
    #                 STORE_FAST               0 (url_file)
    # 
    #  153            NOP
    # 
    #  154    L1:     LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR                2 (path)
    #                 LOAD_ATTR                9 (exists + NULL|self)
    #                 LOAD_FAST_BORROW         0 (url_file)
    #                 CALL                     1
    #                 TO_BOOL
    #                 POP_JUMP_IF_FALSE       99 (to L10)
    #         L2:     NOT_TAKEN
    # 
    #  155    L3:     LOAD_GLOBAL             11 (open + NULL)
    #                 LOAD_FAST_BORROW         0 (url_file)
    #                 LOAD_CONST               1 ('r')
    #                 LOAD_CONST               2 ('utf-8')
    #                 LOAD_CONST               3 (('encoding',))
    #                 CALL_KW                  3
    #                 COPY                     1
    #                 LOAD_SPECIAL             1 (__exit__)
    #                 SWAP                     2
    #                 SWAP                     3
    #                 LOAD_SPECIAL             0 (__enter__)
    #                 CALL                     0
    #         L4:     STORE_FAST               1 (f)
    # 
    #  156            LOAD_FAST_BORROW         1 (f)
    #                 LOAD_ATTR               13 (read + NULL|self)
    #                 CALL                     0
    #                 LOAD_ATTR               15 (strip + NULL|self)
    #                 CALL                     0
    #                 STORE_FAST               2 (url)
    # 
    #  157            LOAD_FAST_BORROW         2 (url)
    #                 LOAD_ATTR               17 (startswith + NULL|self)
    #                 LOAD_CONST               4 ('https://')
    #                 CALL                     1
    #                 TO_BOOL
    #                 POP_JUMP_IF_FALSE       13 (to L7)
    #                 NOT_TAKEN
    # 
    #  158            LOAD_FAST_BORROW         2 (url)
    # 
    #  155    L5:     SWAP                     3
    #                 SWAP                     2
    #                 LOAD_CONST               5 (None)
    #                 LOAD_CONST               5 (None)
    #                 LOAD_CONST               5 (None)
    #                 CALL                     3
    #                 POP_TOP
    #         L6:     RETURN_VALUE
    # 
    #  157    L7:     NOP
    # 
    #  155    L8:     LOAD_CONST               5 (None)
    #                 LOAD_CONST               5 (None)
    #                 LOAD_CONST               5 (None)
    #                 CALL                     3
    #                 POP_TOP
    #         L9:     JUMP_FORWARD             1 (to L11)
    # 
    #  154   L10:     NOP
    # 
    #  161   L11:     NOP
    # 
    #  162   L12:     LOAD_SMALL_INT           0
    #                 LOAD_CONST               5 (None)
    #                 IMPORT_NAME             10 (urllib.request)
    #                 STORE_FAST               3 (urllib)
    #                 LOAD_SMALL_INT           0
    #                 LOAD_CONST               5 (None)
    #                 IMPORT_NAME             11 (re)
    #                 STORE_FAST               4 (re)
    # 
    #  163            LOAD_FAST_BORROW         3 (urllib)
    #                 LOAD_ATTR               24 (request)
    #                 LOAD_ATTR               27 (urlopen + NULL|self)
    #                 LOAD_CONST               6 ('http://localhost:20241/metrics')
    #                 LOAD_SMALL_INT           2
    #                 LOAD_CONST               7 (('timeout',))
    #                 CALL_KW                  2
    #                 STORE_FAST               5 (resp)
    # 
    #  164            LOAD_FAST_BORROW         5 (resp)
    #                 LOAD_ATTR               13 (read + NULL|self)
    #                 CALL                     0
    #                 LOAD_ATTR               29 (decode + NULL|self)
    #                 CALL                     0
    #                 STORE_FAST               6 (text)
    # 
    #  165            LOAD_FAST_BORROW         4 (re)
    #                 LOAD_ATTR               31 (search + NULL|self)
    #                 LOAD_CONST               8 ('https://[a-z0-9\\-]+\\.trycloudflare\\.com')
    #                 LOAD_FAST_BORROW         6 (text)
    #                 CALL                     2
    #                 STORE_FAST               7 (m)
    # 
    #  166            LOAD_FAST_BORROW         7 (m)
    #                 TO_BOOL
    #                 POP_JUMP_IF_FALSE       18 (to L16)
    #        L13:     NOT_TAKEN
    # 
    #  167   L14:     LOAD_FAST_BORROW         7 (m)
    #                 LOAD_ATTR               33 (group + NULL|self)
    #                 LOAD_SMALL_INT           0
    #                 CALL                     1
    #        L15:     RETURN_VALUE
    # 
    #  166   L16:     NOP
    # 
    #  170            LOAD_CONST               9 ('')
    #                 RETURN_VALUE
    # 
    #  155   L17:     PUSH_EXC_INFO
    #                 WITH_EXCEPT_START
    #                 TO_BOOL
    #                 POP_JUMP_IF_TRUE         2 (to L18)
    #                 NOT_TAKEN
    #                 RERAISE                  2
    #        L18:     POP_TOP
    #        L19:     POP_EXCEPT
    #                 POP_TOP
    #                 POP_TOP
    #                 POP_TOP
    #        L20:     JUMP_BACKWARD_NO_INTERRUPT 130 (to L11)
    # 
    #   --   L21:     COPY                     3
    #                 POP_EXCEPT
    #                 RERAISE                  1
    #        L22:     PUSH_EXC_INFO
    # 
    #  159            LOAD_GLOBAL             18 (Exception)
    #                 CHECK_EXC_MATCH
    #                 POP_JUMP_IF_FALSE        4 (to L24)
    #                 NOT_TAKEN
    #                 POP_TOP
    # 
    #  160   L23:     POP_EXCEPT
    #                 JUMP_BACKWARD_NO_INTERRUPT 146 (to L11)
    # 
    #  159   L24:     RERAISE                  0
    # 
    #   --   L25:     COPY                     3
    #                 POP_EXCEPT
    #                 RERAISE                  1
    #        L26:     PUSH_EXC_INFO
    # 
    #  168            LOAD_GLOBAL             18 (Exception)
    #                 CHECK_EXC_MATCH
    #                 POP_JUMP_IF_FALSE        5 (to L28)
    #                 NOT_TAKEN
    #                 POP_TOP
    # 
    #  169   L27:     POP_EXCEPT
    # 
    #  170            LOAD_CONST               9 ('')
    #                 RETURN_VALUE
    # 
    #  168   L28:     RERAISE                  0
    # 
    #   --   L29:     COPY                     3
    #                 POP_EXCEPT
    #                 RERAISE                  1
    # ExceptionTable:
    #   L1 to L2 -> L22 [0]
    #   L3 to L4 -> L22 [0]
    #   L4 to L5 -> L17 [2] lasti
    #   L5 to L6 -> L22 [0]
    #   L8 to L9 -> L22 [0]
    #   L12 to L13 -> L26 [0]
    #   L14 to L15 -> L26 [0]
    #   L17 to L19 -> L21 [4] lasti
    #   L19 to L20 -> L22 [0]
    #   L21 to L22 -> L22 [0]
    #   L22 to L23 -> L25 [1] lasti
    #   L24 to L25 -> L25 [1] lasti
    #   L26 to L27 -> L29 [1] lasti
    #   L28 to L29 -> L29 [1] lasti

def get_credits(format):
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    # 175           RESUME                   0
    #               LOAD_FAST_BORROW         0 (format)
    #               LOAD_SMALL_INT           2
    #               COMPARE_OP             132 (>)
    #               POP_JUMP_IF_FALSE        3 (to L1)
    #               NOT_TAKEN
    #               LOAD_COMMON_CONSTANT     1 (NotImplementedError)
    #               RAISE_VARARGS            1
    #       L1:     LOAD_CONST               1 ('return')
    #               LOAD_GLOBAL              0 (dict)
    #               BUILD_MAP                1
    #               RETURN_VALUE

def get_credits():
    """ANTHROPIC_API_KEY"""
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    #  175            RESUME                   0
    # 
    #  176            BUILD_MAP                0
    #                 STORE_FAST               0 (result)
    # 
    #  177            LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR                2 (getenv)
    #                 PUSH_NULL
    #                 LOAD_CONST               0 ('ANTHROPIC_API_KEY')
    #                 LOAD_CONST               1 ('')
    #                 CALL                     2
    #                 STORE_FAST               1 (key)
    # 
    #  180            LOAD_FAST_BORROW         1 (key)
    #                 TO_BOOL
    #                 POP_JUMP_IF_FALSE       14 (to L1)
    #                 NOT_TAKEN
    # 
    #  179            LOAD_CONST               2 ('status')
    #                 LOAD_CONST               3 ('connected')
    #                 LOAD_CONST               4 ('label')
    #                 LOAD_CONST               5 ('키 등록됨 (...')
    #                 LOAD_FAST_BORROW         1 (key)
    #                 LOAD_CONST              21 (-6)
    #                 LOAD_CONST               6 (None)
    #                 BINARY_SLICE
    #                 FORMAT_SIMPLE
    #                 LOAD_CONST               7 (')')
    #                 BUILD_STRING             3
    #                 BUILD_MAP                2
    #                 JUMP_FORWARD             5 (to L2)
    # 
    #  180    L1:     LOAD_CONST               2 ('status')
    #                 LOAD_CONST               8 ('error')
    #                 LOAD_CONST               4 ('label')
    #                 LOAD_CONST               9 ('API 키 없음')
    #                 BUILD_MAP                2
    # 
    #  178    L2:     LOAD_FAST_BORROW         0 (result)
    #                 LOAD_CONST              10 ('claude')
    #                 STORE_SUBSCR
    # 
    #  182            LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR                2 (getenv)
    #                 PUSH_NULL
    #                 LOAD_CONST              11 ('GEMINI_API_KEY')
    #                 LOAD_CONST               1 ('')
    #                 CALL                     2
    #                 STORE_FAST               1 (key)
    # 
    #  185            LOAD_FAST_BORROW         1 (key)
    #                 TO_BOOL
    #                 POP_JUMP_IF_FALSE       14 (to L3)
    #                 NOT_TAKEN
    # 
    #  184            LOAD_CONST               2 ('status')
    #                 LOAD_CONST               3 ('connected')
    #                 LOAD_CONST               4 ('label')
    #                 LOAD_CONST               5 ('키 등록됨 (...')
    #                 LOAD_FAST_BORROW         1 (key)
    #                 LOAD_CONST              21 (-6)
    #                 LOAD_CONST               6 (None)
    #                 BINARY_SLICE
    #                 FORMAT_SIMPLE
    #                 LOAD_CONST               7 (')')
    #                 BUILD_STRING             3
    #                 BUILD_MAP                2
    #                 JUMP_FORWARD             5 (to L4)
    # 
    #  185    L3:     LOAD_CONST               2 ('status')
    #                 LOAD_CONST               8 ('error')
    #                 LOAD_CONST               4 ('label')
    #                 LOAD_CONST               9 ('API 키 없음')
    #                 BUILD_MAP                2
    # 
    #  183    L4:     LOAD_FAST_BORROW         0 (result)
    #                 LOAD_CONST              12 ('gemini')
    #                 STORE_SUBSCR
    # 
    #  187            NOP
    # 
    #  188    L5:     LOAD_SMALL_INT           0
    #                 LOAD_CONST               6 (None)
    #                 IMPORT_NAME              2 (requests)
    #                 STORE_FAST               2 (req)
    # 
    #  189            LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR                2 (getenv)
    #                 PUSH_NULL
    #                 LOAD_CONST              13 ('ELEVENLABS_API_KEY')
    #                 LOAD_CONST               1 ('')
    #                 CALL                     2
    #                 STORE_FAST               3 (api_key)
    # 
    #  190            LOAD_FAST_BORROW         3 (api_key)
    #                 TO_BOOL
    #                 POP_JUMP_IF_TRUE        12 (to L9)
    #         L6:     NOT_TAKEN
    # 
    #  191    L7:     LOAD_CONST               2 ('status')
    #                 LOAD_CONST               8 ('error')
    #                 LOAD_CONST               4 ('label')
    #                 LOAD_CONST               9 ('API 키 없음')
    #                 BUILD_MAP                2
    #                 LOAD_FAST_BORROW         0 (result)
    #                 LOAD_CONST              14 ('elevenlabs')
    #                 STORE_SUBSCR
    # 
    #  204    L8:     LOAD_FAST_BORROW         0 (result)
    #                 RETURN_VALUE
    # 
    #  193    L9:     LOAD_FAST_BORROW         2 (req)
    #                 LOAD_ATTR                7 (get + NULL|self)
    #                 LOAD_CONST              15 ('https://api.elevenlabs.io/v1/voices')
    # 
    #  194            LOAD_CONST              16 ('xi-api-key')
    #                 LOAD_FAST_BORROW         3 (api_key)
    #                 BUILD_MAP                1
    #                 LOAD_SMALL_INT           5
    # 
    #  193            LOAD_CONST              17 (('headers', 'timeout'))
    #                 CALL_KW                  3
    #                 STORE_FAST               4 (resp)
    # 
    #  195            LOAD_FAST_BORROW         4 (resp)
    #                 LOAD_ATTR                8 (status_code)
    #                 LOAD_SMALL_INT         200
    #                 COMPARE_OP              88 (bool(==))
    #                 POP_JUMP_IF_FALSE       12 (to L11)
    #                 NOT_TAKEN
    # 
    #  197            LOAD_CONST               2 ('status')
    #                 LOAD_CONST               3 ('connected')
    # 
    #  198            LOAD_CONST               4 ('label')
    #                 LOAD_CONST              18 ('API 키 연결됨')
    # 
    #  196            BUILD_MAP                2
    #                 LOAD_FAST_BORROW         0 (result)
    #                 LOAD_CONST              14 ('elevenlabs')
    #                 STORE_SUBSCR
    # 
    #  204   L10:     LOAD_FAST_BORROW         0 (result)
    #                 RETURN_VALUE
    # 
    #  201   L11:     LOAD_CONST               2 ('status')
    #                 LOAD_CONST               8 ('error')
    #                 LOAD_CONST               4 ('label')
    #                 LOAD_CONST              19 ('API 오류 (')
    #                 LOAD_FAST_BORROW         4 (resp)
    #                 LOAD_ATTR                8 (status_code)
    #                 FORMAT_SIMPLE
    #                 LOAD_CONST               7 (')')
    #                 BUILD_STRING             3
    #                 BUILD_MAP                2
    #                 LOAD_FAST_BORROW         0 (result)
    #                 LOAD_CONST              14 ('elevenlabs')
    #                 STORE_SUBSCR
    #        L12:     NOP
    # 
    #  204            LOAD_FAST_BORROW         0 (result)
    #                 RETURN_VALUE
    # 
    #   --   L13:     PUSH_EXC_INFO
    # 
    #  202            LOAD_GLOBAL             10 (Exception)
    #                 CHECK_EXC_MATCH
    #                 POP_JUMP_IF_FALSE       37 (to L17)
    #                 NOT_TAKEN
    #                 STORE_FAST               5 (e)
    # 
    #  203   L14:     LOAD_CONST               2 ('status')
    #                 LOAD_CONST               8 ('error')
    #                 LOAD_CONST               4 ('label')
    #                 LOAD_GLOBAL             13 (str + NULL)
    #                 LOAD_FAST                5 (e)
    #                 CALL                     1
    #                 LOAD_CONST              20 (slice(None, 50, None))
    #                 BINARY_OP               26 ([])
    #                 BUILD_MAP                2
    #                 LOAD_FAST                0 (result)
    #                 LOAD_CONST              14 ('elevenlabs')
    #                 STORE_SUBSCR
    #        L15:     POP_EXCEPT
    #                 LOAD_CONST               6 (None)
    #                 STORE_FAST               5 (e)
    #                 DELETE_FAST              5 (e)
    # 
    #  204            LOAD_FAST                0 (result)
    #                 RETURN_VALUE
    # 
    #   --   L16:     LOAD_CONST               6 (None)
    #                 STORE_FAST               5 (e)
    #                 DELETE_FAST              5 (e)
    #                 RERAISE                  1
    # 
    #  202   L17:     RERAISE                  0
    # 
    #   --   L18:     COPY                     3
    #                 POP_EXCEPT
    #                 RERAISE                  1
    # ExceptionTable:
    #   L5 to L6 -> L13 [0]
    #   L7 to L8 -> L13 [0]
    #   L9 to L10 -> L13 [0]
    #   L11 to L12 -> L13 [0]
    #   L13 to L14 -> L18 [1] lasti
    #   L14 to L15 -> L16 [1] lasti
    #   L16 to L18 -> L18 [1] lasti

def get_recent_outputs(format):
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    # 207           RESUME                   0
    #               LOAD_FAST_BORROW         0 (format)
    #               LOAD_SMALL_INT           2
    #               COMPARE_OP             132 (>)
    #               POP_JUMP_IF_FALSE        3 (to L1)
    #               NOT_TAKEN
    #               LOAD_COMMON_CONSTANT     1 (NotImplementedError)
    #               RAISE_VARARGS            1
    #       L1:     LOAD_CONST               1 ('return')
    #               LOAD_GLOBAL              0 (list)
    #               BUILD_MAP                1
    #               RETURN_VALUE

def get_recent_outputs():
    """output"""
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    #  207            RESUME                   0
    # 
    #  208            LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR                2 (path)
    #                 LOAD_ATTR                5 (join + NULL|self)
    #                 LOAD_GLOBAL              6 (BASE_DIR)
    #                 LOAD_CONST               0 ('output')
    #                 CALL                     2
    #                 STORE_FAST               0 (out_dir)
    # 
    #  209            LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR                2 (path)
    #                 LOAD_ATTR                9 (exists + NULL|self)
    #                 LOAD_FAST_BORROW         0 (out_dir)
    #                 CALL                     1
    #                 TO_BOOL
    #                 POP_JUMP_IF_TRUE         3 (to L1)
    #                 NOT_TAKEN
    # 
    #  210            BUILD_LIST               0
    #                 RETURN_VALUE
    # 
    #  211    L1:     BUILD_LIST               0
    #                 STORE_FAST               1 (folders)
    # 
    #  212            LOAD_GLOBAL             11 (sorted + NULL)
    #                 LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR               12 (listdir)
    #                 PUSH_NULL
    #                 LOAD_FAST_BORROW         0 (out_dir)
    #                 CALL                     1
    #                 LOAD_CONST               1 (True)
    #                 LOAD_CONST               2 (('reverse',))
    #                 CALL_KW                  2
    #                 LOAD_CONST               3 (slice(None, 10, None))
    #                 BINARY_OP               26 ([])
    #                 GET_ITER
    #         L2:     EXTENDED_ARG             2
    #                 FOR_ITER               758 (to L40)
    #                 STORE_FAST               2 (d)
    # 
    #  213            LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR                2 (path)
    #                 LOAD_ATTR                5 (join + NULL|self)
    #                 LOAD_FAST_BORROW_LOAD_FAST_BORROW 2 (out_dir, d)
    #                 CALL                     2
    #                 STORE_FAST               3 (full)
    # 
    #  214            LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR                2 (path)
    #                 LOAD_ATTR                5 (join + NULL|self)
    #                 LOAD_FAST_BORROW         3 (full)
    #                 LOAD_CONST               4 ('script.json')
    #                 CALL                     2
    #                 STORE_FAST               4 (script_path)
    # 
    #  215            LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR                2 (path)
    #                 LOAD_ATTR               15 (isdir + NULL|self)
    #                 LOAD_FAST_BORROW         3 (full)
    #                 CALL                     1
    #                 TO_BOOL
    #                 POP_JUMP_IF_TRUE         3 (to L3)
    #                 NOT_TAKEN
    #                 JUMP_BACKWARD          106 (to L2)
    #         L3:     LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR                2 (path)
    #                 LOAD_ATTR                9 (exists + NULL|self)
    #                 LOAD_FAST_BORROW         4 (script_path)
    #                 CALL                     1
    #                 TO_BOOL
    #                 POP_JUMP_IF_TRUE         3 (to L4)
    #                 NOT_TAKEN
    #                 JUMP_BACKWARD          145 (to L2)
    # 
    #  216    L4:     NOP
    # 
    #  217    L5:     LOAD_GLOBAL             17 (open + NULL)
    #                 LOAD_FAST_BORROW         4 (script_path)
    #                 LOAD_CONST               5 ('utf-8')
    #                 LOAD_CONST               6 (('encoding',))
    #                 CALL_KW                  2
    #                 COPY                     1
    #                 LOAD_SPECIAL             1 (__exit__)
    #                 SWAP                     2
    #                 SWAP                     3
    #                 LOAD_SPECIAL             0 (__enter__)
    #                 CALL                     0
    #         L6:     STORE_FAST               5 (f)
    # 
    #  218            LOAD_GLOBAL             18 (json)
    #                 LOAD_ATTR               20 (load)
    #                 PUSH_NULL
    #                 LOAD_FAST_BORROW         5 (f)
    #                 CALL                     1
    #                 STORE_FAST               6 (sd)
    # 
    #  217    L7:     LOAD_CONST               7 (None)
    #                 LOAD_CONST               7 (None)
    #                 LOAD_CONST               7 (None)
    #                 CALL                     3
    #                 POP_TOP
    # 
    #  219    L8:     LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR                2 (path)
    #                 LOAD_ATTR                5 (join + NULL|self)
    #                 LOAD_FAST_BORROW         3 (full)
    #                 LOAD_CONST               8 ('images')
    #                 CALL                     2
    #                 STORE_FAST               7 (images_dir)
    # 
    #  220            LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR                2 (path)
    #                 LOAD_ATTR                5 (join + NULL|self)
    #                 LOAD_FAST_BORROW         3 (full)
    #                 LOAD_CONST               9 ('tts')
    #                 CALL                     2
    #                 STORE_FAST               8 (tts_dir)
    # 
    #  221            LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR                2 (path)
    #                 LOAD_ATTR                5 (join + NULL|self)
    #                 LOAD_FAST_BORROW         3 (full)
    #                 LOAD_CONST              10 ('videos')
    #                 CALL                     2
    #                 STORE_FAST               9 (videos_dir)
    # 
    #  222            LOAD_FAST                1 (folders)
    #                 LOAD_ATTR               23 (append + NULL|self)
    # 
    #  223            LOAD_CONST              11 ('folder')
    #                 LOAD_FAST                2 (d)
    # 
    #  224            LOAD_CONST              12 ('title')
    #                 LOAD_FAST_CHECK          6 (sd)
    #                 LOAD_ATTR               25 (get + NULL|self)
    #                 LOAD_CONST              12 ('title')
    #                 LOAD_CONST              13 ('')
    #                 CALL                     2
    # 
    #  225            LOAD_CONST              14 ('topic_type')
    #                 LOAD_FAST_BORROW         6 (sd)
    #                 LOAD_ATTR               25 (get + NULL|self)
    #                 LOAD_CONST              14 ('topic_type')
    #                 LOAD_CONST              13 ('')
    #                 CALL                     2
    # 
    #  226            LOAD_CONST              15 ('generated_at')
    #                 LOAD_FAST_BORROW         6 (sd)
    #                 LOAD_ATTR               25 (get + NULL|self)
    #                 LOAD_CONST              15 ('generated_at')
    #                 LOAD_CONST              13 ('')
    #                 CALL                     2
    # 
    #  227            LOAD_CONST              16 ('complete')
    #                 LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR                2 (path)
    #                 LOAD_ATTR                9 (exists + NULL|self)
    #                 LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR                2 (path)
    #                 LOAD_ATTR                5 (join + NULL|self)
    #                 LOAD_FAST_BORROW         3 (full)
    #                 LOAD_CONST              17 ('final.mp4')
    #                 CALL                     2
    #                 CALL                     1
    # 
    #  228            LOAD_CONST               8 ('images')
    #                 LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR                2 (path)
    #                 LOAD_ATTR                9 (exists + NULL|self)
    #                 LOAD_FAST_BORROW         7 (images_dir)
    #                 CALL                     1
    #                 TO_BOOL
    #                 POP_JUMP_IF_FALSE       72 (to L17)
    #         L9:     NOT_TAKEN
    #        L10:     LOAD_GLOBAL             27 (len + NULL)
    #                 LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR               12 (listdir)
    #                 PUSH_NULL
    #                 LOAD_FAST_BORROW         7 (images_dir)
    #                 CALL                     1
    #                 GET_ITER
    #                 LOAD_FAST_AND_CLEAR      5 (f)
    #                 SWAP                     2
    #        L11:     BUILD_LIST               0
    #                 SWAP                     2
    #        L12:     FOR_ITER                29 (to L15)
    #                 STORE_FAST_LOAD_FAST    85 (f, f)
    #                 LOAD_ATTR               29 (endswith + NULL|self)
    #                 LOAD_CONST              18 ('.png')
    #                 CALL                     1
    #                 TO_BOOL
    #        L13:     POP_JUMP_IF_TRUE         3 (to L14)
    #                 NOT_TAKEN
    #                 JUMP_BACKWARD           27 (to L12)
    #        L14:     LOAD_FAST_BORROW         5 (f)
    #                 LIST_APPEND              2
    #                 JUMP_BACKWARD           31 (to L12)
    #        L15:     END_FOR
    #                 POP_ITER
    #        L16:     SWAP                     2
    #                 STORE_FAST               5 (f)
    #                 CALL                     1
    #                 JUMP_FORWARD             1 (to L18)
    #        L17:     LOAD_SMALL_INT           0
    # 
    #  229   L18:     LOAD_CONST               9 ('tts')
    #                 LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR                2 (path)
    #                 LOAD_ATTR                9 (exists + NULL|self)
    #                 LOAD_FAST_BORROW         8 (tts_dir)
    #                 CALL                     1
    #                 TO_BOOL
    #                 POP_JUMP_IF_FALSE       72 (to L27)
    #        L19:     NOT_TAKEN
    #        L20:     LOAD_GLOBAL             27 (len + NULL)
    #                 LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR               12 (listdir)
    #                 PUSH_NULL
    #                 LOAD_FAST_BORROW         8 (tts_dir)
    #                 CALL                     1
    #                 GET_ITER
    #                 LOAD_FAST_AND_CLEAR      5 (f)
    #                 SWAP                     2
    #        L21:     BUILD_LIST               0
    #                 SWAP                     2
    #        L22:     FOR_ITER                29 (to L25)
    #                 STORE_FAST_LOAD_FAST    85 (f, f)
    #                 LOAD_ATTR               29 (endswith + NULL|self)
    #                 LOAD_CONST              19 ('.mp3')
    #                 CALL                     1
    #                 TO_BOOL
    #        L23:     POP_JUMP_IF_TRUE         3 (to L24)
    #                 NOT_TAKEN
    #                 JUMP_BACKWARD           27 (to L22)
    #        L24:     LOAD_FAST_BORROW         5 (f)
    #                 LIST_APPEND              2
    #                 JUMP_BACKWARD           31 (to L22)
    #        L25:     END_FOR
    #                 POP_ITER
    #        L26:     SWAP                     2
    #                 STORE_FAST               5 (f)
    #                 CALL                     1
    #                 JUMP_FORWARD             1 (to L28)
    #        L27:     LOAD_SMALL_INT           0
    # 
    #  230   L28:     LOAD_CONST              10 ('videos')
    #                 LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR                2 (path)
    #                 LOAD_ATTR                9 (exists + NULL|self)
    #                 LOAD_FAST_BORROW         9 (videos_dir)
    #                 CALL                     1
    #                 TO_BOOL
    #                 POP_JUMP_IF_FALSE       72 (to L37)
    #        L29:     NOT_TAKEN
    #        L30:     LOAD_GLOBAL             27 (len + NULL)
    #                 LOAD_GLOBAL              0 (os)
    #                 LOAD_ATTR               12 (listdir)
    #                 PUSH_NULL
    #                 LOAD_FAST_BORROW         9 (videos_dir)
    #                 CALL                     1
    #                 GET_ITER
    #                 LOAD_FAST_AND_CLEAR      5 (f)
    #                 SWAP                     2
    #        L31:     BUILD_LIST               0
    #                 SWAP                     2
    #        L32:     FOR_ITER                29 (to L35)
    #                 STORE_FAST_LOAD_FAST    85 (f, f)
    #                 LOAD_ATTR               29 (endswith + NULL|self)
    #                 LOAD_CONST              20 ('.mp4')
    #                 CALL                     1
    #                 TO_BOOL
    #        L33:     POP_JUMP_IF_TRUE         3 (to L34)
    #                 NOT_TAKEN
    #                 JUMP_BACKWARD           27 (to L32)
    #        L34:     LOAD_FAST_BORROW         5 (f)
    #                 LIST_APPEND              2
    #                 JUMP_BACKWARD           31 (to L32)
    #        L35:     END_FOR
    #                 POP_ITER
    #        L36:     SWAP                     2
    #                 STORE_FAST               5 (f)
    #                 CALL                     1
    #                 JUMP_FORWARD             1 (to L38)
    #        L37:     LOAD_SMALL_INT           0
    # 
    #  222   L38:     BUILD_MAP                8
    #                 CALL                     1
    #                 POP_TOP
    #        L39:     EXTENDED_ARG             2
    #                 JUMP_BACKWARD          761 (to L2)
    # 
    #  212   L40:     END_FOR
    #                 POP_ITER
    # 
    #  234            LOAD_FAST_BORROW         1 (folders)
    #                 RETURN_VALUE
    # 
    #  217   L41:     PUSH_EXC_INFO
    #                 WITH_EXCEPT_START
    #                 TO_BOOL
    #                 POP_JUMP_IF_TRUE         2 (to L42)
    #                 NOT_TAKEN
    #                 RERAISE                  2
    #        L42:     POP_TOP
    #        L43:     POP_EXCEPT
    #                 POP_TOP
    #                 POP_TOP
    #                 POP_TOP
    #                 EXTENDED_ARG             2
    #                 JUMP_BACKWARD_NO_INTERRUPT 584 (to L8)
    # 
    #   --   L44:     COPY                     3
    #                 POP_EXCEPT
    #                 RERAISE                  1
    #        L45:     SWAP                     2
    #                 POP_TOP
    # 
    #  228            SWAP                     2
    #                 STORE_FAST               5 (f)
    #                 RERAISE                  0
    # 
    #   --   L46:     SWAP                     2
    #                 POP_TOP
    # 
    #  229            SWAP                     2
    #                 STORE_FAST               5 (f)
    #                 RERAISE                  0
    # 
    #   --   L47:     SWAP                     2
    #                 POP_TOP
    # 
    #  230            SWAP                     2
    #                 STORE_FAST               5 (f)
    #                 RERAISE                  0
    # 
    #   --   L48:     PUSH_EXC_INFO
    # 
    #  232            LOAD_GLOBAL             30 (Exception)
    #                 CHECK_EXC_MATCH
    #                 POP_JUMP_IF_FALSE        6 (to L50)
    #                 NOT_TAKEN
    #                 POP_TOP
    # 
    #  233   L49:     POP_EXCEPT
    #                 EXTENDED_ARG             3
    #                 JUMP_BACKWARD          815 (to L2)
    # 
    #  232   L50:     RERAISE                  0
    # 
    #   --   L51:     COPY                     3
    #                 POP_EXCEPT
    #                 RERAISE                  1
    # ExceptionTable:
    #   L5 to L6 -> L48 [1]
    #   L6 to L7 -> L41 [3] lasti
    #   L7 to L9 -> L48 [1]
    #   L10 to L11 -> L48 [1]
    #   L11 to L13 -> L45 [18]
    #   L14 to L16 -> L45 [18]
    #   L16 to L19 -> L48 [1]
    #   L20 to L21 -> L48 [1]
    #   L21 to L23 -> L46 [20]
    #   L24 to L26 -> L46 [20]
    #   L26 to L29 -> L48 [1]
    #   L30 to L31 -> L48 [1]
    #   L31 to L33 -> L47 [22]
    #   L34 to L36 -> L47 [22]
    #   L36 to L39 -> L48 [1]
    #   L41 to L43 -> L44 [5] lasti
    #   L43 to L48 -> L48 [1]
    #   L48 to L49 -> L51 [2] lasti
    #   L50 to L51 -> L51 [2] lasti

def flush_progress_queue():
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    #  237           RESUME                   0
    # 
    #  238   L1:     LOAD_GLOBAL              0 (progress_queue)
    #                LOAD_ATTR                3 (empty + NULL|self)
    #                CALL                     0
    #                TO_BOOL
    #                POP_JUMP_IF_TRUE        24 (to L4)
    #                NOT_TAKEN
    # 
    #  239           NOP
    # 
    #  240   L2:     LOAD_GLOBAL              0 (progress_queue)
    #                LOAD_ATTR                5 (get_nowait + NULL|self)
    #                CALL                     0
    #                POP_TOP
    #        L3:     JUMP_BACKWARD           49 (to L1)
    # 
    #  238   L4:     LOAD_CONST               0 (None)
    #                RETURN_VALUE
    # 
    #   --   L5:     PUSH_EXC_INFO
    # 
    #  241           LOAD_GLOBAL              6 (Exception)
    #                CHECK_EXC_MATCH
    #                POP_JUMP_IF_FALSE        5 (to L7)
    #                NOT_TAKEN
    #                POP_TOP
    # 
    #  242   L6:     POP_EXCEPT
    #                LOAD_CONST               0 (None)
    #                RETURN_VALUE
    # 
    #  241   L7:     RERAISE                  0
    # 
    #   --   L8:     COPY                     3
    #                POP_EXCEPT
    #                RERAISE                  1
    # ExceptionTable:
    #   L2 to L3 -> L5 [0]
    #   L5 to L6 -> L8 [1] lasti
    #   L7 to L8 -> L8 [1] lasti

def index():
    """index.html"""
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    # 247           RESUME                   0
    # 
    # 249           LOAD_GLOBAL              1 (get_license_status + NULL)
    #               CALL                     0
    #               STORE_FAST               0 (lic)
    # 
    # 250           LOAD_GLOBAL              3 (render_template + NULL)
    #               LOAD_CONST               0 ('index.html')
    # 
    # 251           LOAD_FAST_BORROW         0 (lic)
    #               LOAD_ATTR                5 (get + NULL|self)
    #               LOAD_CONST               1 ('hwid')
    #               LOAD_CONST               2 ('알 수 없음')
    #               CALL                     2
    # 
    # 252           LOAD_FAST_BORROW         0 (lic)
    #               LOAD_ATTR                5 (get + NULL|self)
    #               LOAD_CONST               3 ('status')
    #               LOAD_CONST               4 ('error')
    #               CALL                     2
    # 
    # 253           LOAD_FAST_BORROW         0 (lic)
    #               LOAD_ATTR                5 (get + NULL|self)
    #               LOAD_CONST               5 ('message')
    #               LOAD_CONST               6 ('')
    #               CALL                     2
    # 
    # 254           LOAD_FAST_BORROW         0 (lic)
    #               LOAD_ATTR                5 (get + NULL|self)
    #               LOAD_CONST               7 ('plan')
    #               LOAD_CONST               6 ('')
    #               CALL                     2
    # 
    # 255           LOAD_FAST_BORROW         0 (lic)
    #               LOAD_ATTR                5 (get + NULL|self)
    #               LOAD_CONST               8 ('expires')
    #               LOAD_CONST               6 ('')
    #               CALL                     2
    # 
    # 250           LOAD_CONST               9 (('hwid', 'license_status', 'license_msg', 'license_plan', 'license_exp'))
    #               CALL_KW                  6
    #               RETURN_VALUE

def api_status():
    """running"""
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    # 259           RESUME                   0
    # 
    # 261           LOAD_GLOBAL              1 (jsonify + NULL)
    # 
    # 262           LOAD_CONST               0 ('running')
    #               LOAD_GLOBAL              2 (is_running)
    # 
    # 263           LOAD_CONST               1 ('credits')
    #               LOAD_GLOBAL              5 (get_credits + NULL)
    #               CALL                     0
    # 
    # 264           LOAD_CONST               2 ('recent')
    #               LOAD_GLOBAL              7 (get_recent_outputs + NULL)
    #               CALL                     0
    # 
    # 265           LOAD_CONST               3 ('tunnel_url')
    #               LOAD_GLOBAL              9 (get_tunnel_url + NULL)
    #               CALL                     0
    # 
    # 261           BUILD_MAP                4
    #               CALL                     1
    #               RETURN_VALUE

def api_license():
    """refresh"""
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    # 269           RESUME                   0
    # 
    # 271           LOAD_GLOBAL              0 (request)
    #               LOAD_ATTR                2 (args)
    #               LOAD_ATTR                5 (get + NULL|self)
    #               LOAD_CONST               0 ('refresh')
    #               CALL                     1
    #               LOAD_CONST               1 ('1')
    #               COMPARE_OP              72 (==)
    #               STORE_FAST               0 (force)
    # 
    # 272           LOAD_GLOBAL              7 (jsonify + NULL)
    #               LOAD_GLOBAL              9 (get_license_status + NULL)
    #               LOAD_FAST_BORROW         0 (force)
    #               LOAD_CONST               2 (('force_refresh',))
    #               CALL_KW                  1
    #               CALL                     1
    #               RETURN_VALUE

def api_env_get():
    """ANTHROPIC_API_KEY"""
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    #  275            RESUME                   0
    # 
    #  277            LOAD_GLOBAL              1 (read_env_file + NULL)
    #                 CALL                     0
    #                 STORE_FAST               0 (current)
    # 
    #  278            BUILD_LIST               0
    #                 LOAD_CONST               5 (('ANTHROPIC_API_KEY', 'GEMINI_API_KEY', 'ELEVENLABS_API_KEY'))
    #                 LIST_EXTEND              1
    #                 STORE_FAST               1 (api_keys)
    # 
    #  279            LOAD_GLOBAL              2 (ENV_KEYS)
    #                 GET_ITER
    #                 LOAD_FAST_AND_CLEAR      2 (k)
    #                 SWAP                     2
    #         L1:     BUILD_LIST               0
    #                 SWAP                     2
    #         L2:     FOR_ITER                29 (to L5)
    #                 STORE_FAST_LOAD_FAST    34 (k, k)
    #                 LOAD_ATTR                5 (startswith + NULL|self)
    #                 LOAD_CONST               1 ('VOICE_')
    #                 CALL                     1
    #                 TO_BOOL
    #         L3:     POP_JUMP_IF_TRUE         3 (to L4)
    #                 NOT_TAKEN
    #                 JUMP_BACKWARD           27 (to L2)
    #         L4:     LOAD_FAST_BORROW         2 (k)
    #                 LIST_APPEND              2
    #                 JUMP_BACKWARD           31 (to L2)
    #         L5:     END_FOR
    #                 POP_ITER
    #         L6:     STORE_FAST               3 (voice_keys)
    #                 STORE_FAST               2 (k)
    # 
    #  280            LOAD_GLOBAL              7 (jsonify + NULL)
    # 
    #  281            LOAD_CONST               2 ('has_key')
    #                 LOAD_FAST_BORROW         1 (api_keys)
    #                 GET_ITER
    #                 LOAD_FAST_AND_CLEAR      2 (k)
    #                 SWAP                     2
    #         L7:     BUILD_MAP                0
    #                 SWAP                     2
    #         L8:     FOR_ITER                30 (to L9)
    #                 STORE_FAST_LOAD_FAST    34 (k, k)
    #                 LOAD_GLOBAL              9 (bool + NULL)
    #                 LOAD_FAST_BORROW         0 (current)
    #                 LOAD_ATTR               11 (get + NULL|self)
    #                 LOAD_FAST_BORROW         2 (k)
    #                 LOAD_CONST               3 ('')
    #                 CALL                     2
    #                 CALL                     1
    #                 MAP_ADD                  2
    #                 JUMP_BACKWARD           32 (to L8)
    #         L9:     END_FOR
    #                 POP_ITER
    #        L10:     SWAP                     2
    #                 STORE_FAST               2 (k)
    # 
    #  282            LOAD_CONST               4 ('masked')
    #                 LOAD_FAST_BORROW         3 (voice_keys)
    #                 GET_ITER
    #                 LOAD_FAST_AND_CLEAR      2 (k)
    #                 SWAP                     2
    #        L11:     BUILD_MAP                0
    #                 SWAP                     2
    #        L12:     FOR_ITER                21 (to L13)
    #                 STORE_FAST_LOAD_FAST    34 (k, k)
    #                 LOAD_FAST_BORROW         0 (current)
    #                 LOAD_ATTR               11 (get + NULL|self)
    #                 LOAD_FAST_BORROW         2 (k)
    #                 LOAD_CONST               3 ('')
    #                 CALL                     2
    #                 MAP_ADD                  2
    #                 JUMP_BACKWARD           23 (to L12)
    #        L13:     END_FOR
    #                 POP_ITER
    #        L14:     SWAP                     2
    #                 STORE_FAST               2 (k)
    # 
    #  280            BUILD_MAP                2
    #                 CALL                     1
    #                 RETURN_VALUE
    # 
    #   --   L15:     SWAP                     2
    #                 POP_TOP
    # 
    #  279            SWAP                     2
    #                 STORE_FAST               2 (k)
    #                 RERAISE                  0
    # 
    #   --   L16:     SWAP                     2
    #                 POP_TOP
    # 
    #  281            SWAP                     2
    #                 STORE_FAST               2 (k)
    #                 RERAISE                  0
    # 
    #   --   L17:     SWAP                     2
    #                 POP_TOP
    # 
    #  282            SWAP                     2
    #                 STORE_FAST               2 (k)
    #                 RERAISE                  0
    # ExceptionTable:
    #   L1 to L3 -> L15 [2]
    #   L4 to L6 -> L15 [2]
    #   L7 to L10 -> L16 [5]
    #   L11 to L14 -> L17 [7]

def api_env_post():
    """ok"""
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    #  286            RESUME                   0
    # 
    #  288            LOAD_GLOBAL              0 (request)
    #                 LOAD_ATTR                2 (json)
    #                 COPY                     1
    #                 TO_BOOL
    #                 POP_JUMP_IF_TRUE         3 (to L1)
    #                 NOT_TAKEN
    #                 POP_TOP
    #                 BUILD_MAP                0
    #         L1:     STORE_FAST               0 (data)
    # 
    #  289            NOP
    # 
    #  290    L2:     LOAD_GLOBAL              5 (write_env_file + NULL)
    #                 LOAD_FAST_BORROW         0 (data)
    #                 CALL                     1
    #                 POP_TOP
    # 
    #  291            LOAD_GLOBAL              7 (jsonify + NULL)
    #                 LOAD_CONST               0 ('ok')
    #                 LOAD_CONST               1 (True)
    #                 BUILD_MAP                1
    #                 CALL                     1
    #         L3:     RETURN_VALUE
    # 
    #   --    L4:     PUSH_EXC_INFO
    # 
    #  292            LOAD_GLOBAL              8 (Exception)
    #                 CHECK_EXC_MATCH
    #                 POP_JUMP_IF_FALSE       37 (to L9)
    #                 NOT_TAKEN
    #                 STORE_FAST               1 (e)
    # 
    #  293    L5:     LOAD_GLOBAL              7 (jsonify + NULL)
    #                 LOAD_CONST               0 ('ok')
    #                 LOAD_CONST               2 (False)
    #                 LOAD_CONST               3 ('error')
    #                 LOAD_GLOBAL             11 (str + NULL)
    #                 LOAD_FAST                1 (e)
    #                 CALL                     1
    #                 BUILD_MAP                2
    #                 CALL                     1
    #                 LOAD_CONST               4 (500)
    #                 BUILD_TUPLE              2
    #         L6:     SWAP                     2
    #         L7:     POP_EXCEPT
    #                 LOAD_CONST               5 (None)
    #                 STORE_FAST               1 (e)
    #                 DELETE_FAST              1 (e)
    #                 RETURN_VALUE
    # 
    #   --    L8:     LOAD_CONST               5 (None)
    #                 STORE_FAST               1 (e)
    #                 DELETE_FAST              1 (e)
    #                 RERAISE                  1
    # 
    #  292    L9:     RERAISE                  0
    # 
    #   --   L10:     COPY                     3
    #                 POP_EXCEPT
    #                 RERAISE                  1
    # ExceptionTable:
    #   L2 to L3 -> L4 [0]
    #   L4 to L5 -> L10 [1] lasti
    #   L5 to L6 -> L8 [1] lasti
    #   L6 to L7 -> L10 [1] lasti
    #   L8 to L10 -> L10 [1] lasti

def api_prompts_get():
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    # 296           RESUME                   0
    # 
    # 298           LOAD_GLOBAL              1 (jsonify + NULL)
    #               LOAD_GLOBAL              3 (load_custom_prompts + NULL)
    #               CALL                     0
    #               CALL                     1
    #               RETURN_VALUE

def api_prompts_post():
    """scripting"""
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    # 301           RESUME                   0
    # 
    # 303           LOAD_GLOBAL              0 (request)
    #               LOAD_ATTR                2 (json)
    #               COPY                     1
    #               TO_BOOL
    #               POP_JUMP_IF_TRUE         3 (to L1)
    #               NOT_TAKEN
    #               POP_TOP
    #               BUILD_MAP                0
    #       L1:     STORE_FAST               0 (data)
    # 
    # 304           LOAD_GLOBAL              5 (save_custom_prompts + NULL)
    #               LOAD_FAST_BORROW         0 (data)
    #               CALL                     1
    #               TO_BOOL
    #               POP_JUMP_IF_FALSE       52 (to L3)
    #               NOT_TAKEN
    # 
    # 305           LOAD_CONST               0 ('scripting')
    #               LOAD_GLOBAL              6 (sys)
    #               LOAD_ATTR                8 (modules)
    #               CONTAINS_OP              0 (in)
    #               POP_JUMP_IF_FALSE       18 (to L2)
    #               NOT_TAKEN
    # 
    # 306           LOAD_GLOBAL              6 (sys)
    #               LOAD_ATTR                8 (modules)
    #               LOAD_CONST               0 ('scripting')
    #               DELETE_SUBSCR
    # 
    # 307   L2:     LOAD_GLOBAL             11 (jsonify + NULL)
    #               LOAD_CONST               1 ('ok')
    #               LOAD_CONST               2 (True)
    #               BUILD_MAP                1
    #               CALL                     1
    #               RETURN_VALUE
    # 
    # 308   L3:     LOAD_GLOBAL             11 (jsonify + NULL)
    #               LOAD_CONST               1 ('ok')
    #               LOAD_CONST               3 (False)
    #               LOAD_CONST               4 ('error')
    #               LOAD_CONST               5 ('저장 실패')
    #               BUILD_MAP                2
    #               CALL                     1
    #               LOAD_CONST               6 (500)
    #               BUILD_TUPLE              2
    #               RETURN_VALUE

def api_run():
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    #   --           MAKE_CELL                2 (direction)
    #                MAKE_CELL                3 (narrator_gender)
    #                MAKE_CELL                4 (topic)
    #                MAKE_CELL                5 (topic_type)
    # 
    #  311           RESUME                   0
    # 
    #  314           LOAD_GLOBAL              0 (is_running)
    #                TO_BOOL
    #                POP_JUMP_IF_FALSE       29 (to L1)
    #                NOT_TAKEN
    #                LOAD_GLOBAL              2 (_stop_event)
    #                LOAD_ATTR                5 (is_set + NULL|self)
    #                CALL                     0
    #                TO_BOOL
    #                POP_JUMP_IF_FALSE        3 (to L1)
    #                NOT_TAKEN
    # 
    #  315           LOAD_CONST               0 (False)
    #                STORE_GLOBAL             0 (is_running)
    # 
    #  316   L1:     LOAD_GLOBAL              0 (is_running)
    #                TO_BOOL
    #                POP_JUMP_IF_FALSE       18 (to L2)
    #                NOT_TAKEN
    # 
    #  317           LOAD_GLOBAL              7 (jsonify + NULL)
    #                LOAD_CONST               1 ('ok')
    #                LOAD_CONST               0 (False)
    #                LOAD_CONST               2 ('error')
    #                LOAD_CONST               3 ('이미 실행 중입니다')
    #                BUILD_MAP                2
    #                CALL                     1
    #                LOAD_CONST               4 (400)
    #                BUILD_TUPLE              2
    #                RETURN_VALUE
    # 
    #  319   L2:     LOAD_GLOBAL              8 (request)
    #                LOAD_ATTR               10 (json)
    #                COPY                     1
    #                TO_BOOL
    #                POP_JUMP_IF_TRUE         3 (to L3)
    #                NOT_TAKEN
    #                POP_TOP
    #                BUILD_MAP                0
    #        L3:     STORE_FAST               0 (data)
    # 
    #  320           LOAD_FAST_BORROW         0 (data)
    #                LOAD_ATTR               13 (get + NULL|self)
    #                LOAD_CONST               5 ('topic_type')
    #                LOAD_CONST               6 ('역사')
    #                CALL                     2
    #                STORE_DEREF              5 (topic_type)
    # 
    #  321           LOAD_FAST_BORROW         0 (data)
    #                LOAD_ATTR               13 (get + NULL|self)
    #                LOAD_CONST               7 ('topic')
    #                LOAD_CONST               8 ('')
    #                CALL                     2
    #                STORE_DEREF              4 (topic)
    # 
    #  322           LOAD_FAST_BORROW         0 (data)
    #                LOAD_ATTR               13 (get + NULL|self)
    #                LOAD_CONST               9 ('direction')
    #                LOAD_CONST               8 ('')
    #                CALL                     2
    #                STORE_DEREF              2 (direction)
    # 
    #  323           LOAD_FAST_BORROW         0 (data)
    #                LOAD_ATTR               13 (get + NULL|self)
    #                LOAD_CONST              10 ('narrator_gender')
    #                LOAD_CONST              11 ('남')
    #                CALL                     2
    #                STORE_DEREF              3 (narrator_gender)
    # 
    #  325           LOAD_DEREF               4 (topic)
    #                TO_BOOL
    #                POP_JUMP_IF_TRUE        18 (to L4)
    #                NOT_TAKEN
    # 
    #  326           LOAD_GLOBAL              7 (jsonify + NULL)
    #                LOAD_CONST               1 ('ok')
    #                LOAD_CONST               0 (False)
    #                LOAD_CONST               2 ('error')
    #                LOAD_CONST              12 ('주제를 입력하세요')
    #                BUILD_MAP                2
    #                CALL                     1
    #                LOAD_CONST               4 (400)
    #                BUILD_TUPLE              2
    #                RETURN_VALUE
    # 
    #  327   L4:     LOAD_DEREF               5 (topic_type)
    #                LOAD_GLOBAL             14 (VALID_TOPIC_TYPES)
    #                CONTAINS_OP              1 (not in)
    #                POP_JUMP_IF_FALSE       21 (to L5)
    #                NOT_TAKEN
    # 
    #  328           LOAD_GLOBAL              7 (jsonify + NULL)
    #                LOAD_CONST               1 ('ok')
    #                LOAD_CONST               0 (False)
    #                LOAD_CONST               2 ('error')
    #                LOAD_CONST              13 ('지원하지 않는 채널: ')
    #                LOAD_DEREF               5 (topic_type)
    #                FORMAT_SIMPLE
    #                BUILD_STRING             2
    #                BUILD_MAP                2
    #                CALL                     1
    #                LOAD_CONST               4 (400)
    #                BUILD_TUPLE              2
    #                RETURN_VALUE
    # 
    #  330   L5:     LOAD_GLOBAL             17 (flush_progress_queue + NULL)
    #                CALL                     0
    #                POP_TOP
    # 
    #  331           LOAD_GLOBAL              2 (_stop_event)
    #                LOAD_ATTR               19 (clear + NULL|self)
    #                CALL                     0
    #                POP_TOP
    # 
    #  333           LOAD_FAST_BORROW         2 (direction)
    #                LOAD_FAST_BORROW         3 (narrator_gender)
    #                LOAD_FAST_BORROW         4 (topic)
    #                LOAD_FAST_BORROW         5 (topic_type)
    #                BUILD_TUPLE              4
    #                LOAD_CONST              14 (<code object run_pipeline at 0x0000025513330FC0, file "app.py", line 333>)
    #                MAKE_FUNCTION
    #                SET_FUNCTION_ATTRIBUTE   8 (closure)
    #                STORE_FAST               1 (run_pipeline)
    # 
    #  386           LOAD_GLOBAL             20 (threading)
    #                LOAD_ATTR               22 (Thread)
    #                PUSH_NULL
    #                LOAD_FAST_BORROW         1 (run_pipeline)
    #                LOAD_CONST              15 (True)
    #                LOAD_CONST              16 (('target', 'daemon'))
    #                CALL_KW                  2
    #                LOAD_ATTR               25 (start + NULL|self)
    #                CALL                     0
    #                POP_TOP
    # 
    #  387           LOAD_GLOBAL              7 (jsonify + NULL)
    #                LOAD_CONST               1 ('ok')
    #                LOAD_CONST              15 (True)
    #                BUILD_MAP                1
    #                CALL                     1
    #                RETURN_VALUE
    # 
    # Disassembly of <code object run_pipeline at 0x0000025513330FC0, file "app.py", line 333>:
    #   --            COPY_FREE_VARS           4
    # 
    #  333            RESUME                   0
    # 
    #  335            LOAD_CONST               0 (True)
    #                 STORE_GLOBAL             0 (is_running)
    # 
    #  336            NOP
    # 
    #  337    L1:     LOAD_CONST              23 (('pipeline', 'scripting', 'image_gen', 'tts_gen', 'video_gen'))
    #                 GET_ITER
    #         L2:     FOR_ITER                43 (to L5)
    #                 STORE_FAST               0 (mod)
    # 
    #  338            LOAD_FAST_BORROW         0 (mod)
    #                 LOAD_GLOBAL              2 (sys)
    #                 LOAD_ATTR                4 (modules)
    #                 CONTAINS_OP              0 (in)
    #         L3:     POP_JUMP_IF_TRUE         3 (to L4)
    #                 NOT_TAKEN
    #                 JUMP_BACKWARD           26 (to L2)
    # 
    #  339    L4:     LOAD_GLOBAL              2 (sys)
    #                 LOAD_ATTR                4 (modules)
    #                 LOAD_FAST_BORROW         0 (mod)
    #                 DELETE_SUBSCR
    #                 JUMP_BACKWARD           45 (to L2)
    # 
    #  337    L5:     END_FOR
    #                 POP_ITER
    # 
    #  340            LOAD_SMALL_INT           0
    #                 LOAD_CONST               1 (('run_pipeline',))
    #                 IMPORT_NAME              3 (pipeline)
    #                 IMPORT_FROM              4 (run_pipeline)
    #                 STORE_FAST               1 (_run)
    #                 POP_TOP
    # 
    #  342            LOAD_BUILD_CLASS
    #                 PUSH_NULL
    #                 LOAD_CONST               2 (<code object StreamCapture at 0x0000025513535AC0, file "app.py", line 342>)
    #                 MAKE_FUNCTION
    #                 LOAD_CONST               3 ('StreamCapture')
    #                 CALL                     2
    #                 STORE_FAST               2 (StreamCapture)
    # 
    #  361            LOAD_GLOBAL              2 (sys)
    #                 LOAD_ATTR               10 (stdout)
    #                 STORE_FAST               3 (old_stdout)
    # 
    #  362            LOAD_FAST_BORROW         2 (StreamCapture)
    #                 PUSH_NULL
    #                 LOAD_FAST_BORROW         3 (old_stdout)
    #                 CALL                     1
    #                 LOAD_GLOBAL              2 (sys)
    #                 STORE_ATTR               5 (stdout)
    # 
    #  363    L6:     NOP
    # 
    #  364    L7:     LOAD_FAST_BORROW         1 (_run)
    #                 PUSH_NULL
    #                 LOAD_DEREF              10 (topic_type)
    #                 LOAD_DEREF               9 (topic)
    #                 LOAD_DEREF               7 (direction)
    #                 LOAD_DEREF               8 (narrator_gender)
    #                 LOAD_CONST               4 (('direction', 'narrator_gender'))
    #                 CALL_KW                  4
    #                 POP_TOP
    # 
    #  366    L8:     LOAD_FAST_BORROW         3 (old_stdout)
    #                 LOAD_GLOBAL              2 (sys)
    #                 STORE_ATTR               5 (stdout)
    # 
    #  368            LOAD_GLOBAL             12 (_stop_event)
    #                 LOAD_ATTR               15 (is_set + NULL|self)
    #                 CALL                     0
    #                 TO_BOOL
    #                 POP_JUMP_IF_TRUE        26 (to L11)
    #         L9:     NOT_TAKEN
    # 
    #  369   L10:     LOAD_GLOBAL             16 (progress_queue)
    #                 LOAD_ATTR               19 (put + NULL|self)
    #                 LOAD_CONST               5 ('type')
    #                 LOAD_CONST               6 ('done')
    #                 LOAD_CONST               7 ('message')
    #                 LOAD_CONST               8 ('✅ 완성!')
    #                 BUILD_MAP                2
    #                 CALL                     1
    #                 POP_TOP
    # 
    #  384   L11:     LOAD_CONST              22 (False)
    #                 STORE_GLOBAL             0 (is_running)
    #                 LOAD_CONST              21 (None)
    #                 RETURN_VALUE
    # 
    #   --   L12:     PUSH_EXC_INFO
    # 
    #  366            LOAD_FAST                3 (old_stdout)
    #                 LOAD_GLOBAL              2 (sys)
    #                 STORE_ATTR               5 (stdout)
    #                 RERAISE                  0
    # 
    #   --   L13:     COPY                     3
    #                 POP_EXCEPT
    #                 RERAISE                  1
    #        L14:     PUSH_EXC_INFO
    # 
    #  370            LOAD_GLOBAL             20 (InterruptedError)
    #                 CHECK_EXC_MATCH
    #                 POP_JUMP_IF_FALSE       29 (to L16)
    #                 NOT_TAKEN
    #                 POP_TOP
    # 
    #  371            LOAD_GLOBAL             16 (progress_queue)
    #                 LOAD_ATTR               19 (put + NULL|self)
    #                 LOAD_CONST               5 ('type')
    #                 LOAD_CONST               9 ('error')
    #                 LOAD_CONST               7 ('message')
    #                 LOAD_CONST              10 ('⛔ 생성이 중단됐습니다.')
    #                 BUILD_MAP                2
    #                 CALL                     1
    #                 POP_TOP
    #        L15:     POP_EXCEPT
    #                 JUMP_BACKWARD_NO_INTERRUPT 58 (to L11)
    # 
    #  372   L16:     LOAD_GLOBAL             22 (Exception)
    #                 CHECK_EXC_MATCH
    #                 POP_JUMP_IF_FALSE      131 (to L29)
    #        L17:     NOT_TAKEN
    #        L18:     STORE_FAST               4 (e)
    # 
    #  373   L19:     LOAD_GLOBAL             25 (str + NULL)
    #                 LOAD_FAST                4 (e)
    #                 CALL                     1
    #                 STORE_FAST               5 (msg)
    # 
    #  374            LOAD_CONST              11 ('credit_balance_too_low')
    #                 LOAD_FAST                5 (msg)
    #                 CONTAINS_OP              0 (in)
    #                 POP_JUMP_IF_TRUE         8 (to L20)
    #                 NOT_TAKEN
    #                 LOAD_CONST              12 ('529')
    #                 LOAD_FAST                5 (msg)
    #                 CONTAINS_OP              0 (in)
    #                 POP_JUMP_IF_FALSE        4 (to L21)
    #                 NOT_TAKEN
    # 
    #  375   L20:     LOAD_CONST              13 ('💳 Anthropic 크레딧 부족 — console.anthropic.com에서 충전해주세요.')
    #                 STORE_FAST               6 (user_msg)
    #                 JUMP_FORWARD            67 (to L26)
    # 
    #  376   L21:     LOAD_CONST              14 ('RESOURCE_EXHAUSTED')
    #                 LOAD_FAST                5 (msg)
    #                 CONTAINS_OP              0 (in)
    #                 POP_JUMP_IF_TRUE        22 (to L22)
    #                 NOT_TAKEN
    #                 LOAD_CONST              15 ('quota')
    #                 LOAD_FAST                5 (msg)
    #                 LOAD_ATTR               27 (lower + NULL|self)
    #                 CALL                     0
    #                 CONTAINS_OP              0 (in)
    #                 POP_JUMP_IF_FALSE        4 (to L23)
    #                 NOT_TAKEN
    # 
    #  377   L22:     LOAD_CONST              16 ('💳 Gemini API 한도 초과 — Google Cloud 콘솔에서 확인해주세요.')
    #                 STORE_FAST               6 (user_msg)
    #                 JUMP_FORWARD            36 (to L26)
    # 
    #  378   L23:     LOAD_CONST              17 ('elevenlabs')
    #                 LOAD_FAST                5 (msg)
    #                 LOAD_ATTR               27 (lower + NULL|self)
    #                 CALL                     0
    #                 CONTAINS_OP              0 (in)
    #                 POP_JUMP_IF_TRUE         8 (to L24)
    #                 NOT_TAKEN
    #                 LOAD_CONST              18 ('quota_exceeded')
    #                 LOAD_FAST                5 (msg)
    #                 CONTAINS_OP              0 (in)
    #                 POP_JUMP_IF_FALSE        4 (to L25)
    #                 NOT_TAKEN
    # 
    #  379   L24:     LOAD_CONST              19 ('💳 ElevenLabs 한도 초과 또는 API 키 오류 — elevenlabs.io에서 확인해주세요.')
    #                 STORE_FAST               6 (user_msg)
    #                 JUMP_FORWARD             5 (to L26)
    # 
    #  381   L25:     LOAD_CONST              20 ('❌ 오류: ')
    #                 LOAD_FAST                5 (msg)
    #                 FORMAT_SIMPLE
    #                 BUILD_STRING             2
    #                 STORE_FAST               6 (user_msg)
    # 
    #  382   L26:     LOAD_GLOBAL             16 (progress_queue)
    #                 LOAD_ATTR               19 (put + NULL|self)
    #                 LOAD_CONST               5 ('type')
    #                 LOAD_CONST               9 ('error')
    #                 LOAD_CONST               7 ('message')
    #                 LOAD_FAST                6 (user_msg)
    #                 BUILD_MAP                2
    #                 CALL                     1
    #                 POP_TOP
    #        L27:     POP_EXCEPT
    #                 LOAD_CONST              21 (None)
    #                 STORE_FAST               4 (e)
    #                 DELETE_FAST              4 (e)
    #                 JUMP_BACKWARD_NO_INTERRUPT 193 (to L11)
    # 
    #   --   L28:     LOAD_CONST              21 (None)
    #                 STORE_FAST               4 (e)
    #                 DELETE_FAST              4 (e)
    #                 RERAISE                  1
    # 
    #  372   L29:     RERAISE                  0
    # 
    #   --   L30:     COPY                     3
    #                 POP_EXCEPT
    #                 RERAISE                  1
    #        L31:     PUSH_EXC_INFO
    # 
    #  384            LOAD_CONST              22 (False)
    #                 STORE_GLOBAL             0 (is_running)
    #                 RERAISE                  0
    # 
    #   --   L32:     COPY                     3
    #                 POP_EXCEPT
    #                 RERAISE                  1
    # ExceptionTable:
    #   L1 to L3 -> L14 [0]
    #   L4 to L6 -> L14 [0]
    #   L7 to L8 -> L12 [0]
    #   L8 to L9 -> L14 [0]
    #   L10 to L11 -> L14 [0]
    #   L12 to L13 -> L13 [1] lasti
    #   L13 to L14 -> L14 [0]
    #   L14 to L15 -> L30 [1] lasti
    #   L15 to L16 -> L31 [0]
    #   L16 to L17 -> L30 [1] lasti
    #   L18 to L19 -> L30 [1] lasti
    #   L19 to L27 -> L28 [1] lasti
    #   L27 to L28 -> L31 [0]
    #   L28 to L30 -> L30 [1] lasti
    #   L30 to L31 -> L31 [0]
    #   L31 to L32 -> L32 [1] lasti
    # 
    # Disassembly of <code object StreamCapture at 0x0000025513535AC0, file "app.py", line 342>:
    #   --           MAKE_CELL                0 (__classdict__)
    # 
    #  342           RESUME                   0
    #                LOAD_NAME                0 (__name__)
    #                STORE_NAME               1 (__module__)
    #                LOAD_CONST               0 ('api_run.<locals>.run_pipeline.<locals>.StreamCapture')
    #                STORE_NAME               2 (__qualname__)
    #                LOAD_CONST               1 (342)
    #                STORE_NAME               3 (__firstlineno__)
    #                LOAD_LOCALS
    #                STORE_DEREF              0 (__classdict__)
    # 
    #  343           LOAD_CONST               2 (<code object __init__ at 0x000002551348AA60, file "app.py", line 343>)
    #                MAKE_FUNCTION
    #                STORE_NAME               4 (__init__)
    # 
    #  345           LOAD_CONST               3 (<code object write at 0x00000255134B6630, file "app.py", line 345>)
    #                MAKE_FUNCTION
    #                STORE_NAME               5 (write)
    # 
    #  354           LOAD_CONST               4 (<code object flush at 0x00000255134C02D0, file "app.py", line 354>)
    #                MAKE_FUNCTION
    #                STORE_NAME               6 (flush)
    #                LOAD_CONST               5 (('original',))
    #                STORE_NAME               7 (__static_attributes__)
    #                LOAD_FAST_BORROW         0 (__classdict__)
    #                STORE_NAME               8 (__classdictcell__)
    #                LOAD_CONST               6 (None)
    #                RETURN_VALUE
    # 
    # Disassembly of <code object __init__ at 0x000002551348AA60, file "app.py", line 343>:
    # 343           RESUME                   0
    # 
    # 344           LOAD_FAST_BORROW_LOAD_FAST_BORROW 16 (original, self)
    #               STORE_ATTR               0 (original)
    #               LOAD_CONST               0 (None)
    #               RETURN_VALUE
    # 
    # Disassembly of <code object write at 0x00000255134B6630, file "app.py", line 345>:
    #  345           RESUME                   0
    # 
    #  346           LOAD_FAST_BORROW         0 (self)
    #                LOAD_ATTR                0 (original)
    #                POP_JUMP_IF_NONE        55 (to L2)
    #                NOT_TAKEN
    # 
    #  347           NOP
    # 
    #  348   L1:     LOAD_FAST_BORROW         0 (self)
    #                LOAD_ATTR                0 (original)
    #                LOAD_ATTR                3 (write + NULL|self)
    #                LOAD_FAST_BORROW         1 (text)
    #                CALL                     1
    #                POP_TOP
    # 
    #  349           LOAD_FAST_BORROW         0 (self)
    #                LOAD_ATTR                0 (original)
    #                LOAD_ATTR                5 (flush + NULL|self)
    #                CALL                     0
    #                POP_TOP
    # 
    #  352   L2:     LOAD_FAST_BORROW         1 (text)
    #                LOAD_ATTR                9 (strip + NULL|self)
    #                CALL                     0
    #                TO_BOOL
    #                POP_JUMP_IF_FALSE       42 (to L3)
    #                NOT_TAKEN
    # 
    #  353           LOAD_GLOBAL             10 (progress_queue)
    #                LOAD_ATTR               13 (put + NULL|self)
    #                LOAD_CONST               1 ('type')
    #                LOAD_CONST               2 ('log')
    #                LOAD_CONST               3 ('message')
    #                LOAD_FAST_BORROW         1 (text)
    #                LOAD_ATTR                9 (strip + NULL|self)
    #                CALL                     0
    #                BUILD_MAP                2
    #                CALL                     1
    #                POP_TOP
    #                LOAD_CONST               0 (None)
    #                RETURN_VALUE
    # 
    #  352   L3:     LOAD_CONST               0 (None)
    #                RETURN_VALUE
    # 
    #   --   L4:     PUSH_EXC_INFO
    # 
    #  350           LOAD_GLOBAL              6 (Exception)
    #                CHECK_EXC_MATCH
    #                POP_JUMP_IF_FALSE        4 (to L6)
    #                NOT_TAKEN
    #                POP_TOP
    # 
    #  351   L5:     POP_EXCEPT
    #                JUMP_BACKWARD_NO_INTERRUPT 78 (to L2)
    # 
    #  350   L6:     RERAISE                  0
    # 
    #   --   L7:     COPY                     3
    #                POP_EXCEPT
    #                RERAISE                  1
    # ExceptionTable:
    #   L1 to L2 -> L4 [0]
    #   L4 to L5 -> L7 [1] lasti
    #   L6 to L7 -> L7 [1] lasti
    # 
    # Disassembly of <code object flush at 0x00000255134C02D0, file "app.py", line 354>:
    #  354           RESUME                   0
    # 
    #  355           LOAD_FAST_BORROW         0 (self)
    #                LOAD_ATTR                0 (original)
    #                POP_JUMP_IF_NONE        30 (to L3)
    #                NOT_TAKEN
    # 
    #  356           NOP
    # 
    #  357   L1:     LOAD_FAST_BORROW         0 (self)
    #                LOAD_ATTR                0 (original)
    #                LOAD_ATTR                3 (flush + NULL|self)
    #                CALL                     0
    #                POP_TOP
    #        L2:     LOAD_CONST               0 (None)
    #                RETURN_VALUE
    # 
    #  355   L3:     LOAD_CONST               0 (None)
    #                RETURN_VALUE
    # 
    #   --   L4:     PUSH_EXC_INFO
    # 
    #  358           LOAD_GLOBAL              4 (Exception)
    #                CHECK_EXC_MATCH
    #                POP_JUMP_IF_FALSE        5 (to L6)
    #                NOT_TAKEN
    #                POP_TOP
    # 
    #  359   L5:     POP_EXCEPT
    #                LOAD_CONST               0 (None)
    #                RETURN_VALUE
    # 
    #  358   L6:     RERAISE                  0
    # 
    #   --   L7:     COPY                     3
    #                POP_EXCEPT
    #                RERAISE                  1
    # ExceptionTable:
    #   L1 to L2 -> L4 [0]
    #   L4 to L5 -> L7 [1] lasti
    #   L6 to L7 -> L7 [1] lasti

    def run_pipeline():
        # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
        #   --            COPY_FREE_VARS           4
        # 
        #  333            RESUME                   0
        # 
        #  335            LOAD_CONST               0 (True)
        #                 STORE_GLOBAL             0 (is_running)
        # 
        #  336            NOP
        # 
        #  337    L1:     LOAD_CONST              23 (('pipeline', 'scripting', 'image_gen', 'tts_gen', 'video_gen'))
        #                 GET_ITER
        #         L2:     FOR_ITER                43 (to L5)
        #                 STORE_FAST               0 (mod)
        # 
        #  338            LOAD_FAST_BORROW         0 (mod)
        #                 LOAD_GLOBAL              2 (sys)
        #                 LOAD_ATTR                4 (modules)
        #                 CONTAINS_OP              0 (in)
        #         L3:     POP_JUMP_IF_TRUE         3 (to L4)
        #                 NOT_TAKEN
        #                 JUMP_BACKWARD           26 (to L2)
        # 
        #  339    L4:     LOAD_GLOBAL              2 (sys)
        #                 LOAD_ATTR                4 (modules)
        #                 LOAD_FAST_BORROW         0 (mod)
        #                 DELETE_SUBSCR
        #                 JUMP_BACKWARD           45 (to L2)
        # 
        #  337    L5:     END_FOR
        #                 POP_ITER
        # 
        #  340            LOAD_SMALL_INT           0
        #                 LOAD_CONST               1 (('run_pipeline',))
        #                 IMPORT_NAME              3 (pipeline)
        #                 IMPORT_FROM              4 (run_pipeline)
        #                 STORE_FAST               1 (_run)
        #                 POP_TOP
        # 
        #  342            LOAD_BUILD_CLASS
        #                 PUSH_NULL
        #                 LOAD_CONST               2 (<code object StreamCapture at 0x0000025513535AC0, file "app.py", line 342>)
        #                 MAKE_FUNCTION
        #                 LOAD_CONST               3 ('StreamCapture')
        #                 CALL                     2
        #                 STORE_FAST               2 (StreamCapture)
        # 
        #  361            LOAD_GLOBAL              2 (sys)
        #                 LOAD_ATTR               10 (stdout)
        #                 STORE_FAST               3 (old_stdout)
        # 
        #  362            LOAD_FAST_BORROW         2 (StreamCapture)
        #                 PUSH_NULL
        #                 LOAD_FAST_BORROW         3 (old_stdout)
        #                 CALL                     1
        #                 LOAD_GLOBAL              2 (sys)
        #                 STORE_ATTR               5 (stdout)
        # 
        #  363    L6:     NOP
        # 
        #  364    L7:     LOAD_FAST_BORROW         1 (_run)
        #                 PUSH_NULL
        #                 LOAD_DEREF              10 (topic_type)
        #                 LOAD_DEREF               9 (topic)
        #                 LOAD_DEREF               7 (direction)
        #                 LOAD_DEREF               8 (narrator_gender)
        #                 LOAD_CONST               4 (('direction', 'narrator_gender'))
        #                 CALL_KW                  4
        #                 POP_TOP
        # 
        #  366    L8:     LOAD_FAST_BORROW         3 (old_stdout)
        #                 LOAD_GLOBAL              2 (sys)
        #                 STORE_ATTR               5 (stdout)
        # 
        #  368            LOAD_GLOBAL             12 (_stop_event)
        #                 LOAD_ATTR               15 (is_set + NULL|self)
        #                 CALL                     0
        #                 TO_BOOL
        #                 POP_JUMP_IF_TRUE        26 (to L11)
        #         L9:     NOT_TAKEN
        # 
        #  369   L10:     LOAD_GLOBAL             16 (progress_queue)
        #                 LOAD_ATTR               19 (put + NULL|self)
        #                 LOAD_CONST               5 ('type')
        #                 LOAD_CONST               6 ('done')
        #                 LOAD_CONST               7 ('message')
        #                 LOAD_CONST               8 ('✅ 완성!')
        #                 BUILD_MAP                2
        #                 CALL                     1
        #                 POP_TOP
        # 
        #  384   L11:     LOAD_CONST              22 (False)
        #                 STORE_GLOBAL             0 (is_running)
        #                 LOAD_CONST              21 (None)
        #                 RETURN_VALUE
        # 
        #   --   L12:     PUSH_EXC_INFO
        # 
        #  366            LOAD_FAST                3 (old_stdout)
        #                 LOAD_GLOBAL              2 (sys)
        #                 STORE_ATTR               5 (stdout)
        #                 RERAISE                  0
        # 
        #   --   L13:     COPY                     3
        #                 POP_EXCEPT
        #                 RERAISE                  1
        #        L14:     PUSH_EXC_INFO
        # 
        #  370            LOAD_GLOBAL             20 (InterruptedError)
        #                 CHECK_EXC_MATCH
        #                 POP_JUMP_IF_FALSE       29 (to L16)
        #                 NOT_TAKEN
        #                 POP_TOP
        # 
        #  371            LOAD_GLOBAL             16 (progress_queue)
        #                 LOAD_ATTR               19 (put + NULL|self)
        #                 LOAD_CONST               5 ('type')
        #                 LOAD_CONST               9 ('error')
        #                 LOAD_CONST               7 ('message')
        #                 LOAD_CONST              10 ('⛔ 생성이 중단됐습니다.')
        #                 BUILD_MAP                2
        #                 CALL                     1
        #                 POP_TOP
        #        L15:     POP_EXCEPT
        #                 JUMP_BACKWARD_NO_INTERRUPT 58 (to L11)
        # 
        #  372   L16:     LOAD_GLOBAL             22 (Exception)
        #                 CHECK_EXC_MATCH
        #                 POP_JUMP_IF_FALSE      131 (to L29)
        #        L17:     NOT_TAKEN
        #        L18:     STORE_FAST               4 (e)
        # 
        #  373   L19:     LOAD_GLOBAL             25 (str + NULL)
        #                 LOAD_FAST                4 (e)
        #                 CALL                     1
        #                 STORE_FAST               5 (msg)
        # 
        #  374            LOAD_CONST              11 ('credit_balance_too_low')
        #                 LOAD_FAST                5 (msg)
        #                 CONTAINS_OP              0 (in)
        #                 POP_JUMP_IF_TRUE         8 (to L20)
        #                 NOT_TAKEN
        #                 LOAD_CONST              12 ('529')
        #                 LOAD_FAST                5 (msg)
        #                 CONTAINS_OP              0 (in)
        #                 POP_JUMP_IF_FALSE        4 (to L21)
        #                 NOT_TAKEN
        # 
        #  375   L20:     LOAD_CONST              13 ('💳 Anthropic 크레딧 부족 — console.anthropic.com에서 충전해주세요.')
        #                 STORE_FAST               6 (user_msg)
        #                 JUMP_FORWARD            67 (to L26)
        # 
        #  376   L21:     LOAD_CONST              14 ('RESOURCE_EXHAUSTED')
        #                 LOAD_FAST                5 (msg)
        #                 CONTAINS_OP              0 (in)
        #                 POP_JUMP_IF_TRUE        22 (to L22)
        #                 NOT_TAKEN
        #                 LOAD_CONST              15 ('quota')
        #                 LOAD_FAST                5 (msg)
        #                 LOAD_ATTR               27 (lower + NULL|self)
        #                 CALL                     0
        #                 CONTAINS_OP              0 (in)
        #                 POP_JUMP_IF_FALSE        4 (to L23)
        #                 NOT_TAKEN
        # 
        #  377   L22:     LOAD_CONST              16 ('💳 Gemini API 한도 초과 — Google Cloud 콘솔에서 확인해주세요.')
        #                 STORE_FAST               6 (user_msg)
        #                 JUMP_FORWARD            36 (to L26)
        # 
        #  378   L23:     LOAD_CONST              17 ('elevenlabs')
        #                 LOAD_FAST                5 (msg)
        #                 LOAD_ATTR               27 (lower + NULL|self)
        #                 CALL                     0
        #                 CONTAINS_OP              0 (in)
        #                 POP_JUMP_IF_TRUE         8 (to L24)
        #                 NOT_TAKEN
        #                 LOAD_CONST              18 ('quota_exceeded')
        #                 LOAD_FAST                5 (msg)
        #                 CONTAINS_OP              0 (in)
        #                 POP_JUMP_IF_FALSE        4 (to L25)
        #                 NOT_TAKEN
        # 
        #  379   L24:     LOAD_CONST              19 ('💳 ElevenLabs 한도 초과 또는 API 키 오류 — elevenlabs.io에서 확인해주세요.')
        #                 STORE_FAST               6 (user_msg)
        #                 JUMP_FORWARD             5 (to L26)
        # 
        #  381   L25:     LOAD_CONST              20 ('❌ 오류: ')
        #                 LOAD_FAST                5 (msg)
        #                 FORMAT_SIMPLE
        #                 BUILD_STRING             2
        #                 STORE_FAST               6 (user_msg)
        # 
        #  382   L26:     LOAD_GLOBAL             16 (progress_queue)
        #                 LOAD_ATTR               19 (put + NULL|self)
        #                 LOAD_CONST               5 ('type')
        #                 LOAD_CONST               9 ('error')
        #                 LOAD_CONST               7 ('message')
        #                 LOAD_FAST                6 (user_msg)
        #                 BUILD_MAP                2
        #                 CALL                     1
        #                 POP_TOP
        #        L27:     POP_EXCEPT
        #                 LOAD_CONST              21 (None)
        #                 STORE_FAST               4 (e)
        #                 DELETE_FAST              4 (e)
        #                 JUMP_BACKWARD_NO_INTERRUPT 193 (to L11)
        # 
        #   --   L28:     LOAD_CONST              21 (None)
        #                 STORE_FAST               4 (e)
        #                 DELETE_FAST              4 (e)
        #                 RERAISE                  1
        # 
        #  372   L29:     RERAISE                  0
        # 
        #   --   L30:     COPY                     3
        #                 POP_EXCEPT
        #                 RERAISE                  1
        #        L31:     PUSH_EXC_INFO
        # 
        #  384            LOAD_CONST              22 (False)
        #                 STORE_GLOBAL             0 (is_running)
        #                 RERAISE                  0
        # 
        #   --   L32:     COPY                     3
        #                 POP_EXCEPT
        #                 RERAISE                  1
        # ExceptionTable:
        #   L1 to L3 -> L14 [0]
        #   L4 to L6 -> L14 [0]
        #   L7 to L8 -> L12 [0]
        #   L8 to L9 -> L14 [0]
        #   L10 to L11 -> L14 [0]
        #   L12 to L13 -> L13 [1] lasti
        #   L13 to L14 -> L14 [0]
        #   L14 to L15 -> L30 [1] lasti
        #   L15 to L16 -> L31 [0]
        #   L16 to L17 -> L30 [1] lasti
        #   L18 to L19 -> L30 [1] lasti
        #   L19 to L27 -> L28 [1] lasti
        #   L27 to L28 -> L31 [0]
        #   L28 to L30 -> L30 [1] lasti
        #   L30 to L31 -> L31 [0]
        #   L31 to L32 -> L32 [1] lasti
        # 
        # Disassembly of <code object StreamCapture at 0x0000025513535AC0, file "app.py", line 342>:
        #   --           MAKE_CELL                0 (__classdict__)
        # 
        #  342           RESUME                   0
        #                LOAD_NAME                0 (__name__)
        #                STORE_NAME               1 (__module__)
        #                LOAD_CONST               0 ('api_run.<locals>.run_pipeline.<locals>.StreamCapture')
        #                STORE_NAME               2 (__qualname__)
        #                LOAD_CONST               1 (342)
        #                STORE_NAME               3 (__firstlineno__)
        #                LOAD_LOCALS
        #                STORE_DEREF              0 (__classdict__)
        # 
        #  343           LOAD_CONST               2 (<code object __init__ at 0x000002551348AA60, file "app.py", line 343>)
        #                MAKE_FUNCTION
        #                STORE_NAME               4 (__init__)
        # 
        #  345           LOAD_CONST               3 (<code object write at 0x00000255134B6630, file "app.py", line 345>)
        #                MAKE_FUNCTION
        #                STORE_NAME               5 (write)
        # 
        #  354           LOAD_CONST               4 (<code object flush at 0x00000255134C02D0, file "app.py", line 354>)
        #                MAKE_FUNCTION
        #                STORE_NAME               6 (flush)
        #                LOAD_CONST               5 (('original',))
        #                STORE_NAME               7 (__static_attributes__)
        #                LOAD_FAST_BORROW         0 (__classdict__)
        #                STORE_NAME               8 (__classdictcell__)
        #                LOAD_CONST               6 (None)
        #                RETURN_VALUE
        # 
        # Disassembly of <code object __init__ at 0x000002551348AA60, file "app.py", line 343>:
        # 343           RESUME                   0
        # 
        # 344           LOAD_FAST_BORROW_LOAD_FAST_BORROW 16 (original, self)
        #               STORE_ATTR               0 (original)
        #               LOAD_CONST               0 (None)
        #               RETURN_VALUE
        # 
        # Disassembly of <code object write at 0x00000255134B6630, file "app.py", line 345>:
        #  345           RESUME                   0
        # 
        #  346           LOAD_FAST_BORROW         0 (self)
        #                LOAD_ATTR                0 (original)
        #                POP_JUMP_IF_NONE        55 (to L2)
        #                NOT_TAKEN
        # 
        #  347           NOP
        # 
        #  348   L1:     LOAD_FAST_BORROW         0 (self)
        #                LOAD_ATTR                0 (original)
        #                LOAD_ATTR                3 (write + NULL|self)
        #                LOAD_FAST_BORROW         1 (text)
        #                CALL                     1
        #                POP_TOP
        # 
        #  349           LOAD_FAST_BORROW         0 (self)
        #                LOAD_ATTR                0 (original)
        #                LOAD_ATTR                5 (flush + NULL|self)
        #                CALL                     0
        #                POP_TOP
        # 
        #  352   L2:     LOAD_FAST_BORROW         1 (text)
        #                LOAD_ATTR                9 (strip + NULL|self)
        #                CALL                     0
        #                TO_BOOL
        #                POP_JUMP_IF_FALSE       42 (to L3)
        #                NOT_TAKEN
        # 
        #  353           LOAD_GLOBAL             10 (progress_queue)
        #                LOAD_ATTR               13 (put + NULL|self)
        #                LOAD_CONST               1 ('type')
        #                LOAD_CONST               2 ('log')
        #                LOAD_CONST               3 ('message')
        #                LOAD_FAST_BORROW         1 (text)
        #                LOAD_ATTR                9 (strip + NULL|self)
        #                CALL                     0
        #                BUILD_MAP                2
        #                CALL                     1
        #                POP_TOP
        #                LOAD_CONST               0 (None)
        #                RETURN_VALUE
        # 
        #  352   L3:     LOAD_CONST               0 (None)
        #                RETURN_VALUE
        # 
        #   --   L4:     PUSH_EXC_INFO
        # 
        #  350           LOAD_GLOBAL              6 (Exception)
        #                CHECK_EXC_MATCH
        #                POP_JUMP_IF_FALSE        4 (to L6)
        #                NOT_TAKEN
        #                POP_TOP
        # 
        #  351   L5:     POP_EXCEPT
        #                JUMP_BACKWARD_NO_INTERRUPT 78 (to L2)
        # 
        #  350   L6:     RERAISE                  0
        # 
        #   --   L7:     COPY                     3
        #                POP_EXCEPT
        #                RERAISE                  1
        # ExceptionTable:
        #   L1 to L2 -> L4 [0]
        #   L4 to L5 -> L7 [1] lasti
        #   L6 to L7 -> L7 [1] lasti
        # 
        # Disassembly of <code object flush at 0x00000255134C02D0, file "app.py", line 354>:
        #  354           RESUME                   0
        # 
        #  355           LOAD_FAST_BORROW         0 (self)
        #                LOAD_ATTR                0 (original)
        #                POP_JUMP_IF_NONE        30 (to L3)
        #                NOT_TAKEN
        # 
        #  356           NOP
        # 
        #  357   L1:     LOAD_FAST_BORROW         0 (self)
        #                LOAD_ATTR                0 (original)
        #                LOAD_ATTR                3 (flush + NULL|self)
        #                CALL                     0
        #                POP_TOP
        #        L2:     LOAD_CONST               0 (None)
        #                RETURN_VALUE
        # 
        #  355   L3:     LOAD_CONST               0 (None)
        #                RETURN_VALUE
        # 
        #   --   L4:     PUSH_EXC_INFO
        # 
        #  358           LOAD_GLOBAL              4 (Exception)
        #                CHECK_EXC_MATCH
        #                POP_JUMP_IF_FALSE        5 (to L6)
        #                NOT_TAKEN
        #                POP_TOP
        # 
        #  359   L5:     POP_EXCEPT
        #                LOAD_CONST               0 (None)
        #                RETURN_VALUE
        # 
        #  358   L6:     RERAISE                  0
        # 
        #   --   L7:     COPY                     3
        #                POP_EXCEPT
        #                RERAISE                  1
        # ExceptionTable:
        #   L1 to L2 -> L4 [0]
        #   L4 to L5 -> L7 [1] lasti
        #   L6 to L7 -> L7 [1] lasti

        def StreamCapture():
            """api_run.<locals>.run_pipeline.<locals>.StreamCapture"""
            # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
            #   --           MAKE_CELL                0 (__classdict__)
            # 
            #  342           RESUME                   0
            #                LOAD_NAME                0 (__name__)
            #                STORE_NAME               1 (__module__)
            #                LOAD_CONST               0 ('api_run.<locals>.run_pipeline.<locals>.StreamCapture')
            #                STORE_NAME               2 (__qualname__)
            #                LOAD_CONST               1 (342)
            #                STORE_NAME               3 (__firstlineno__)
            #                LOAD_LOCALS
            #                STORE_DEREF              0 (__classdict__)
            # 
            #  343           LOAD_CONST               2 (<code object __init__ at 0x000002551348AA60, file "app.py", line 343>)
            #                MAKE_FUNCTION
            #                STORE_NAME               4 (__init__)
            # 
            #  345           LOAD_CONST               3 (<code object write at 0x00000255134B6630, file "app.py", line 345>)
            #                MAKE_FUNCTION
            #                STORE_NAME               5 (write)
            # 
            #  354           LOAD_CONST               4 (<code object flush at 0x00000255134C02D0, file "app.py", line 354>)
            #                MAKE_FUNCTION
            #                STORE_NAME               6 (flush)
            #                LOAD_CONST               5 (('original',))
            #                STORE_NAME               7 (__static_attributes__)
            #                LOAD_FAST_BORROW         0 (__classdict__)
            #                STORE_NAME               8 (__classdictcell__)
            #                LOAD_CONST               6 (None)
            #                RETURN_VALUE
            # 
            # Disassembly of <code object __init__ at 0x000002551348AA60, file "app.py", line 343>:
            # 343           RESUME                   0
            # 
            # 344           LOAD_FAST_BORROW_LOAD_FAST_BORROW 16 (original, self)
            #               STORE_ATTR               0 (original)
            #               LOAD_CONST               0 (None)
            #               RETURN_VALUE
            # 
            # Disassembly of <code object write at 0x00000255134B6630, file "app.py", line 345>:
            #  345           RESUME                   0
            # 
            #  346           LOAD_FAST_BORROW         0 (self)
            #                LOAD_ATTR                0 (original)
            #                POP_JUMP_IF_NONE        55 (to L2)
            #                NOT_TAKEN
            # 
            #  347           NOP
            # 
            #  348   L1:     LOAD_FAST_BORROW         0 (self)
            #                LOAD_ATTR                0 (original)
            #                LOAD_ATTR                3 (write + NULL|self)
            #                LOAD_FAST_BORROW         1 (text)
            #                CALL                     1
            #                POP_TOP
            # 
            #  349           LOAD_FAST_BORROW         0 (self)
            #                LOAD_ATTR                0 (original)
            #                LOAD_ATTR                5 (flush + NULL|self)
            #                CALL                     0
            #                POP_TOP
            # 
            #  352   L2:     LOAD_FAST_BORROW         1 (text)
            #                LOAD_ATTR                9 (strip + NULL|self)
            #                CALL                     0
            #                TO_BOOL
            #                POP_JUMP_IF_FALSE       42 (to L3)
            #                NOT_TAKEN
            # 
            #  353           LOAD_GLOBAL             10 (progress_queue)
            #                LOAD_ATTR               13 (put + NULL|self)
            #                LOAD_CONST               1 ('type')
            #                LOAD_CONST               2 ('log')
            #                LOAD_CONST               3 ('message')
            #                LOAD_FAST_BORROW         1 (text)
            #                LOAD_ATTR                9 (strip + NULL|self)
            #                CALL                     0
            #                BUILD_MAP                2
            #                CALL                     1
            #                POP_TOP
            #                LOAD_CONST               0 (None)
            #                RETURN_VALUE
            # 
            #  352   L3:     LOAD_CONST               0 (None)
            #                RETURN_VALUE
            # 
            #   --   L4:     PUSH_EXC_INFO
            # 
            #  350           LOAD_GLOBAL              6 (Exception)
            #                CHECK_EXC_MATCH
            #                POP_JUMP_IF_FALSE        4 (to L6)
            #                NOT_TAKEN
            #                POP_TOP
            # 
            #  351   L5:     POP_EXCEPT
            #                JUMP_BACKWARD_NO_INTERRUPT 78 (to L2)
            # 
            #  350   L6:     RERAISE                  0
            # 
            #   --   L7:     COPY                     3
            #                POP_EXCEPT
            #                RERAISE                  1
            # ExceptionTable:
            #   L1 to L2 -> L4 [0]
            #   L4 to L5 -> L7 [1] lasti
            #   L6 to L7 -> L7 [1] lasti
            # 
            # Disassembly of <code object flush at 0x00000255134C02D0, file "app.py", line 354>:
            #  354           RESUME                   0
            # 
            #  355           LOAD_FAST_BORROW         0 (self)
            #                LOAD_ATTR                0 (original)
            #                POP_JUMP_IF_NONE        30 (to L3)
            #                NOT_TAKEN
            # 
            #  356           NOP
            # 
            #  357   L1:     LOAD_FAST_BORROW         0 (self)
            #                LOAD_ATTR                0 (original)
            #                LOAD_ATTR                3 (flush + NULL|self)
            #                CALL                     0
            #                POP_TOP
            #        L2:     LOAD_CONST               0 (None)
            #                RETURN_VALUE
            # 
            #  355   L3:     LOAD_CONST               0 (None)
            #                RETURN_VALUE
            # 
            #   --   L4:     PUSH_EXC_INFO
            # 
            #  358           LOAD_GLOBAL              4 (Exception)
            #                CHECK_EXC_MATCH
            #                POP_JUMP_IF_FALSE        5 (to L6)
            #                NOT_TAKEN
            #                POP_TOP
            # 
            #  359   L5:     POP_EXCEPT
            #                LOAD_CONST               0 (None)
            #                RETURN_VALUE
            # 
            #  358   L6:     RERAISE                  0
            # 
            #   --   L7:     COPY                     3
            #                POP_EXCEPT
            #                RERAISE                  1
            # ExceptionTable:
            #   L1 to L2 -> L4 [0]
            #   L4 to L5 -> L7 [1] lasti
            #   L6 to L7 -> L7 [1] lasti

            def __init__(self, original):
                # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
                # 343           RESUME                   0
                # 
                # 344           LOAD_FAST_BORROW_LOAD_FAST_BORROW 16 (original, self)
                #               STORE_ATTR               0 (original)
                #               LOAD_CONST               0 (None)
                #               RETURN_VALUE

            def write(self, text):
                # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
                #  345           RESUME                   0
                # 
                #  346           LOAD_FAST_BORROW         0 (self)
                #                LOAD_ATTR                0 (original)
                #                POP_JUMP_IF_NONE        55 (to L2)
                #                NOT_TAKEN
                # 
                #  347           NOP
                # 
                #  348   L1:     LOAD_FAST_BORROW         0 (self)
                #                LOAD_ATTR                0 (original)
                #                LOAD_ATTR                3 (write + NULL|self)
                #                LOAD_FAST_BORROW         1 (text)
                #                CALL                     1
                #                POP_TOP
                # 
                #  349           LOAD_FAST_BORROW         0 (self)
                #                LOAD_ATTR                0 (original)
                #                LOAD_ATTR                5 (flush + NULL|self)
                #                CALL                     0
                #                POP_TOP
                # 
                #  352   L2:     LOAD_FAST_BORROW         1 (text)
                #                LOAD_ATTR                9 (strip + NULL|self)
                #                CALL                     0
                #                TO_BOOL
                #                POP_JUMP_IF_FALSE       42 (to L3)
                #                NOT_TAKEN
                # 
                #  353           LOAD_GLOBAL             10 (progress_queue)
                #                LOAD_ATTR               13 (put + NULL|self)
                #                LOAD_CONST               1 ('type')
                #                LOAD_CONST               2 ('log')
                #                LOAD_CONST               3 ('message')
                #                LOAD_FAST_BORROW         1 (text)
                #                LOAD_ATTR                9 (strip + NULL|self)
                #                CALL                     0
                #                BUILD_MAP                2
                #                CALL                     1
                #                POP_TOP
                #                LOAD_CONST               0 (None)
                #                RETURN_VALUE
                # 
                #  352   L3:     LOAD_CONST               0 (None)
                #                RETURN_VALUE
                # 
                #   --   L4:     PUSH_EXC_INFO
                # 
                #  350           LOAD_GLOBAL              6 (Exception)
                #                CHECK_EXC_MATCH
                #                POP_JUMP_IF_FALSE        4 (to L6)
                #                NOT_TAKEN
                #                POP_TOP
                # 
                #  351   L5:     POP_EXCEPT
                #                JUMP_BACKWARD_NO_INTERRUPT 78 (to L2)
                # 
                #  350   L6:     RERAISE                  0
                # 
                #   --   L7:     COPY                     3
                #                POP_EXCEPT
                #                RERAISE                  1
                # ExceptionTable:
                #   L1 to L2 -> L4 [0]
                #   L4 to L5 -> L7 [1] lasti
                #   L6 to L7 -> L7 [1] lasti

            def flush(self):
                # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
                #  354           RESUME                   0
                # 
                #  355           LOAD_FAST_BORROW         0 (self)
                #                LOAD_ATTR                0 (original)
                #                POP_JUMP_IF_NONE        30 (to L3)
                #                NOT_TAKEN
                # 
                #  356           NOP
                # 
                #  357   L1:     LOAD_FAST_BORROW         0 (self)
                #                LOAD_ATTR                0 (original)
                #                LOAD_ATTR                3 (flush + NULL|self)
                #                CALL                     0
                #                POP_TOP
                #        L2:     LOAD_CONST               0 (None)
                #                RETURN_VALUE
                # 
                #  355   L3:     LOAD_CONST               0 (None)
                #                RETURN_VALUE
                # 
                #   --   L4:     PUSH_EXC_INFO
                # 
                #  358           LOAD_GLOBAL              4 (Exception)
                #                CHECK_EXC_MATCH
                #                POP_JUMP_IF_FALSE        5 (to L6)
                #                NOT_TAKEN
                #                POP_TOP
                # 
                #  359   L5:     POP_EXCEPT
                #                LOAD_CONST               0 (None)
                #                RETURN_VALUE
                # 
                #  358   L6:     RERAISE                  0
                # 
                #   --   L7:     COPY                     3
                #                POP_EXCEPT
                #                RERAISE                  1
                # ExceptionTable:
                #   L1 to L2 -> L4 [0]
                #   L4 to L5 -> L7 [1] lasti
                #   L6 to L7 -> L7 [1] lasti

def api_stop():
    """ok"""
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    #  390           RESUME                   0
    # 
    #  393           LOAD_GLOBAL              0 (is_running)
    #                TO_BOOL
    #                POP_JUMP_IF_TRUE        18 (to L1)
    #                NOT_TAKEN
    # 
    #  394           LOAD_GLOBAL              3 (jsonify + NULL)
    #                LOAD_CONST               0 ('ok')
    #                LOAD_CONST               1 (False)
    #                LOAD_CONST               2 ('error')
    #                LOAD_CONST               3 ('실행 중인 작업이 없습니다')
    #                BUILD_MAP                2
    #                CALL                     1
    #                LOAD_CONST               4 (400)
    #                BUILD_TUPLE              2
    #                RETURN_VALUE
    # 
    #  395   L1:     LOAD_GLOBAL              4 (_stop_event)
    #                LOAD_ATTR                7 (set + NULL|self)
    #                CALL                     0
    #                POP_TOP
    # 
    #  396           NOP
    # 
    #  397   L2:     LOAD_SMALL_INT           0
    #                LOAD_CONST               5 (('set_stop',))
    #                IMPORT_NAME              4 (pipeline)
    #                IMPORT_FROM              5 (set_stop)
    #                STORE_FAST               0 (set_stop)
    #                POP_TOP
    # 
    #  398           LOAD_FAST_BORROW         0 (set_stop)
    #                PUSH_NULL
    #                LOAD_CONST               6 (True)
    #                CALL                     1
    #                POP_TOP
    # 
    #  401   L3:     LOAD_GLOBAL             14 (progress_queue)
    #                LOAD_ATTR               17 (put + NULL|self)
    #                LOAD_CONST               7 ('type')
    #                LOAD_CONST               2 ('error')
    #                LOAD_CONST               8 ('message')
    #                LOAD_CONST               9 ('⛔ 생성이 중단됐습니다.')
    #                BUILD_MAP                2
    #                CALL                     1
    #                POP_TOP
    # 
    #  402           LOAD_GLOBAL              3 (jsonify + NULL)
    #                LOAD_CONST               0 ('ok')
    #                LOAD_CONST               6 (True)
    #                BUILD_MAP                1
    #                CALL                     1
    #                RETURN_VALUE
    # 
    #   --   L4:     PUSH_EXC_INFO
    # 
    #  399           LOAD_GLOBAL             12 (Exception)
    #                CHECK_EXC_MATCH
    #                POP_JUMP_IF_FALSE        4 (to L6)
    #                NOT_TAKEN
    #                POP_TOP
    # 
    #  400   L5:     POP_EXCEPT
    #                JUMP_BACKWARD_NO_INTERRUPT 51 (to L3)
    # 
    #  399   L6:     RERAISE                  0
    # 
    #   --   L7:     COPY                     3
    #                POP_EXCEPT
    #                RERAISE                  1
    # ExceptionTable:
    #   L2 to L3 -> L4 [0]
    #   L4 to L5 -> L7 [1] lasti
    #   L6 to L7 -> L7 [1] lasti

def api_resume():
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    #   --           MAKE_CELL                2 (folder)
    # 
    #  405           RESUME                   0
    # 
    #  409           LOAD_GLOBAL              0 (is_running)
    #                TO_BOOL
    #                POP_JUMP_IF_FALSE       29 (to L1)
    #                NOT_TAKEN
    #                LOAD_GLOBAL              2 (_stop_event)
    #                LOAD_ATTR                5 (is_set + NULL|self)
    #                CALL                     0
    #                TO_BOOL
    #                POP_JUMP_IF_FALSE        3 (to L1)
    #                NOT_TAKEN
    # 
    #  410           LOAD_CONST               0 (False)
    #                STORE_GLOBAL             0 (is_running)
    # 
    #  411   L1:     LOAD_GLOBAL              0 (is_running)
    #                TO_BOOL
    #                POP_JUMP_IF_FALSE       18 (to L2)
    #                NOT_TAKEN
    # 
    #  412           LOAD_GLOBAL              7 (jsonify + NULL)
    #                LOAD_CONST               1 ('ok')
    #                LOAD_CONST               0 (False)
    #                LOAD_CONST               2 ('error')
    #                LOAD_CONST               3 ('이미 실행 중입니다')
    #                BUILD_MAP                2
    #                CALL                     1
    #                LOAD_CONST               4 (400)
    #                BUILD_TUPLE              2
    #                RETURN_VALUE
    # 
    #  414   L2:     LOAD_GLOBAL              8 (request)
    #                LOAD_ATTR               10 (json)
    #                COPY                     1
    #                TO_BOOL
    #                POP_JUMP_IF_TRUE         3 (to L3)
    #                NOT_TAKEN
    #                POP_TOP
    #                BUILD_MAP                0
    #        L3:     STORE_FAST               0 (data)
    # 
    #  415           LOAD_FAST_BORROW         0 (data)
    #                LOAD_ATTR               13 (get + NULL|self)
    #                LOAD_CONST               5 ('folder')
    #                LOAD_CONST               6 ('')
    #                CALL                     2
    #                STORE_DEREF              2 (folder)
    # 
    #  416           LOAD_DEREF               2 (folder)
    #                TO_BOOL
    #                POP_JUMP_IF_TRUE        18 (to L4)
    #                NOT_TAKEN
    # 
    #  417           LOAD_GLOBAL              7 (jsonify + NULL)
    #                LOAD_CONST               1 ('ok')
    #                LOAD_CONST               0 (False)
    #                LOAD_CONST               2 ('error')
    #                LOAD_CONST               7 ('folder 없음')
    #                BUILD_MAP                2
    #                CALL                     1
    #                LOAD_CONST               4 (400)
    #                BUILD_TUPLE              2
    #                RETURN_VALUE
    # 
    #  419   L4:     LOAD_GLOBAL             15 (flush_progress_queue + NULL)
    #                CALL                     0
    #                POP_TOP
    # 
    #  420           LOAD_GLOBAL              2 (_stop_event)
    #                LOAD_ATTR               17 (clear + NULL|self)
    #                CALL                     0
    #                POP_TOP
    # 
    #  422           LOAD_FAST_BORROW         2 (folder)
    #                BUILD_TUPLE              1
    #                LOAD_CONST               8 (<code object do_resume at 0x000002551338B100, file "app.py", line 422>)
    #                MAKE_FUNCTION
    #                SET_FUNCTION_ATTRIBUTE   8 (closure)
    #                STORE_FAST               1 (do_resume)
    # 
    #  475           LOAD_GLOBAL             18 (threading)
    #                LOAD_ATTR               20 (Thread)
    #                PUSH_NULL
    #                LOAD_FAST_BORROW         1 (do_resume)
    #                LOAD_CONST               9 (True)
    #                LOAD_CONST              10 (('target', 'daemon'))
    #                CALL_KW                  2
    #                LOAD_ATTR               23 (start + NULL|self)
    #                CALL                     0
    #                POP_TOP
    # 
    #  476           LOAD_GLOBAL              7 (jsonify + NULL)
    #                LOAD_CONST               1 ('ok')
    #                LOAD_CONST               9 (True)
    #                BUILD_MAP                1
    #                CALL                     1
    #                RETURN_VALUE
    # 
    # Disassembly of <code object do_resume at 0x000002551338B100, file "app.py", line 422>:
    #   --            COPY_FREE_VARS           1
    # 
    #  422            RESUME                   0
    # 
    #  424            LOAD_CONST               0 (True)
    #                 STORE_GLOBAL             0 (is_running)
    # 
    #  425            NOP
    # 
    #  426    L1:     LOAD_CONST              22 (('pipeline', 'scripting', 'image_gen', 'tts_gen', 'video_gen'))
    #                 GET_ITER
    #         L2:     FOR_ITER                43 (to L5)
    #                 STORE_FAST               0 (mod)
    # 
    #  427            LOAD_FAST_BORROW         0 (mod)
    #                 LOAD_GLOBAL              2 (sys)
    #                 LOAD_ATTR                4 (modules)
    #                 CONTAINS_OP              0 (in)
    #         L3:     POP_JUMP_IF_TRUE         3 (to L4)
    #                 NOT_TAKEN
    #                 JUMP_BACKWARD           26 (to L2)
    # 
    #  428    L4:     LOAD_GLOBAL              2 (sys)
    #                 LOAD_ATTR                4 (modules)
    #                 LOAD_FAST_BORROW         0 (mod)
    #                 DELETE_SUBSCR
    #                 JUMP_BACKWARD           45 (to L2)
    # 
    #  426    L5:     END_FOR
    #                 POP_ITER
    # 
    #  429            LOAD_SMALL_INT           0
    #                 LOAD_CONST               1 (('resume_pipeline',))
    #                 IMPORT_NAME              3 (pipeline)
    #                 IMPORT_FROM              4 (resume_pipeline)
    #                 STORE_FAST               1 (resume_pipeline)
    #                 POP_TOP
    # 
    #  431            LOAD_BUILD_CLASS
    #                 PUSH_NULL
    #                 LOAD_CONST               2 (<code object StreamCapture at 0x0000025513535F00, file "app.py", line 431>)
    #                 MAKE_FUNCTION
    #                 LOAD_CONST               3 ('StreamCapture')
    #                 CALL                     2
    #                 STORE_FAST               2 (StreamCapture)
    # 
    #  450            LOAD_GLOBAL              2 (sys)
    #                 LOAD_ATTR               10 (stdout)
    #                 STORE_FAST               3 (old_stdout)
    # 
    #  451            LOAD_FAST_BORROW         2 (StreamCapture)
    #                 PUSH_NULL
    #                 LOAD_FAST_BORROW         3 (old_stdout)
    #                 CALL                     1
    #                 LOAD_GLOBAL              2 (sys)
    #                 STORE_ATTR               5 (stdout)
    # 
    #  452    L6:     NOP
    # 
    #  453    L7:     LOAD_FAST_BORROW         1 (resume_pipeline)
    #                 PUSH_NULL
    #                 LOAD_DEREF               7 (folder)
    #                 CALL                     1
    #                 POP_TOP
    # 
    #  455    L8:     LOAD_FAST_BORROW         3 (old_stdout)
    #                 LOAD_GLOBAL              2 (sys)
    #                 STORE_ATTR               5 (stdout)
    # 
    #  457            LOAD_GLOBAL             12 (_stop_event)
    #                 LOAD_ATTR               15 (is_set + NULL|self)
    #                 CALL                     0
    #                 TO_BOOL
    #                 POP_JUMP_IF_TRUE        26 (to L11)
    #         L9:     NOT_TAKEN
    # 
    #  458   L10:     LOAD_GLOBAL             16 (progress_queue)
    #                 LOAD_ATTR               19 (put + NULL|self)
    #                 LOAD_CONST               4 ('type')
    #                 LOAD_CONST               5 ('done')
    #                 LOAD_CONST               6 ('message')
    #                 LOAD_CONST               7 ('✅ 완성!')
    #                 BUILD_MAP                2
    #                 CALL                     1
    #                 POP_TOP
    # 
    #  473   L11:     LOAD_CONST              21 (False)
    #                 STORE_GLOBAL             0 (is_running)
    #                 LOAD_CONST              20 (None)
    #                 RETURN_VALUE
    # 
    #   --   L12:     PUSH_EXC_INFO
    # 
    #  455            LOAD_FAST                3 (old_stdout)
    #                 LOAD_GLOBAL              2 (sys)
    #                 STORE_ATTR               5 (stdout)
    #                 RERAISE                  0
    # 
    #   --   L13:     COPY                     3
    #                 POP_EXCEPT
    #                 RERAISE                  1
    #        L14:     PUSH_EXC_INFO
    # 
    #  459            LOAD_GLOBAL             20 (InterruptedError)
    #                 CHECK_EXC_MATCH
    #                 POP_JUMP_IF_FALSE       29 (to L16)
    #                 NOT_TAKEN
    #                 POP_TOP
    # 
    #  460            LOAD_GLOBAL             16 (progress_queue)
    #                 LOAD_ATTR               19 (put + NULL|self)
    #                 LOAD_CONST               4 ('type')
    #                 LOAD_CONST               8 ('error')
    #                 LOAD_CONST               6 ('message')
    #                 LOAD_CONST               9 ('⛔ 생성이 중단됐습니다.')
    #                 BUILD_MAP                2
    #                 CALL                     1
    #                 POP_TOP
    #        L15:     POP_EXCEPT
    #                 JUMP_BACKWARD_NO_INTERRUPT 58 (to L11)
    # 
    #  461   L16:     LOAD_GLOBAL             22 (Exception)
    #                 CHECK_EXC_MATCH
    #                 POP_JUMP_IF_FALSE      131 (to L29)
    #        L17:     NOT_TAKEN
    #        L18:     STORE_FAST               4 (e)
    # 
    #  462   L19:     LOAD_GLOBAL             25 (str + NULL)
    #                 LOAD_FAST                4 (e)
    #                 CALL                     1
    #                 STORE_FAST               5 (msg)
    # 
    #  463            LOAD_CONST              10 ('credit_balance_too_low')
    #                 LOAD_FAST                5 (msg)
    #                 CONTAINS_OP              0 (in)
    #                 POP_JUMP_IF_TRUE         8 (to L20)
    #                 NOT_TAKEN
    #                 LOAD_CONST              11 ('529')
    #                 LOAD_FAST                5 (msg)
    #                 CONTAINS_OP              0 (in)
    #                 POP_JUMP_IF_FALSE        4 (to L21)
    #                 NOT_TAKEN
    # 
    #  464   L20:     LOAD_CONST              12 ('💳 Anthropic 크레딧 부족 — console.anthropic.com에서 충전해주세요.')
    #                 STORE_FAST               6 (user_msg)
    #                 JUMP_FORWARD            67 (to L26)
    # 
    #  465   L21:     LOAD_CONST              13 ('RESOURCE_EXHAUSTED')
    #                 LOAD_FAST                5 (msg)
    #                 CONTAINS_OP              0 (in)
    #                 POP_JUMP_IF_TRUE        22 (to L22)
    #                 NOT_TAKEN
    #                 LOAD_CONST              14 ('quota')
    #                 LOAD_FAST                5 (msg)
    #                 LOAD_ATTR               27 (lower + NULL|self)
    #                 CALL                     0
    #                 CONTAINS_OP              0 (in)
    #                 POP_JUMP_IF_FALSE        4 (to L23)
    #                 NOT_TAKEN
    # 
    #  466   L22:     LOAD_CONST              15 ('💳 Gemini API 한도 초과 — Google Cloud 콘솔에서 확인해주세요.')
    #                 STORE_FAST               6 (user_msg)
    #                 JUMP_FORWARD            36 (to L26)
    # 
    #  467   L23:     LOAD_CONST              16 ('elevenlabs')
    #                 LOAD_FAST                5 (msg)
    #                 LOAD_ATTR               27 (lower + NULL|self)
    #                 CALL                     0
    #                 CONTAINS_OP              0 (in)
    #                 POP_JUMP_IF_TRUE         8 (to L24)
    #                 NOT_TAKEN
    #                 LOAD_CONST              17 ('quota_exceeded')
    #                 LOAD_FAST                5 (msg)
    #                 CONTAINS_OP              0 (in)
    #                 POP_JUMP_IF_FALSE        4 (to L25)
    #                 NOT_TAKEN
    # 
    #  468   L24:     LOAD_CONST              18 ('💳 ElevenLabs 한도 초과 또는 API 키 오류 — elevenlabs.io에서 확인해주세요.')
    #                 STORE_FAST               6 (user_msg)
    #                 JUMP_FORWARD             5 (to L26)
    # 
    #  470   L25:     LOAD_CONST              19 ('❌ 오류: ')
    #                 LOAD_FAST                5 (msg)
    #                 FORMAT_SIMPLE
    #                 BUILD_STRING             2
    #                 STORE_FAST               6 (user_msg)
    # 
    #  471   L26:     LOAD_GLOBAL             16 (progress_queue)
    #                 LOAD_ATTR               19 (put + NULL|self)
    #                 LOAD_CONST               4 ('type')
    #                 LOAD_CONST               8 ('error')
    #                 LOAD_CONST               6 ('message')
    #                 LOAD_FAST                6 (user_msg)
    #                 BUILD_MAP                2
    #                 CALL                     1
    #                 POP_TOP
    #        L27:     POP_EXCEPT
    #                 LOAD_CONST              20 (None)
    #                 STORE_FAST               4 (e)
    #                 DELETE_FAST              4 (e)
    #                 JUMP_BACKWARD_NO_INTERRUPT 193 (to L11)
    # 
    #   --   L28:     LOAD_CONST              20 (None)
    #                 STORE_FAST               4 (e)
    #                 DELETE_FAST              4 (e)
    #                 RERAISE                  1
    # 
    #  461   L29:     RERAISE                  0
    # 
    #   --   L30:     COPY                     3
    #                 POP_EXCEPT
    #                 RERAISE                  1
    #        L31:     PUSH_EXC_INFO
    # 
    #  473            LOAD_CONST              21 (False)
    #                 STORE_GLOBAL             0 (is_running)
    #                 RERAISE                  0
    # 
    #   --   L32:     COPY                     3
    #                 POP_EXCEPT
    #                 RERAISE                  1
    # ExceptionTable:
    #   L1 to L3 -> L14 [0]
    #   L4 to L6 -> L14 [0]
    #   L7 to L8 -> L12 [0]
    #   L8 to L9 -> L14 [0]
    #   L10 to L11 -> L14 [0]
    #   L12 to L13 -> L13 [1] lasti
    #   L13 to L14 -> L14 [0]
    #   L14 to L15 -> L30 [1] lasti
    #   L15 to L16 -> L31 [0]
    #   L16 to L17 -> L30 [1] lasti
    #   L18 to L19 -> L30 [1] lasti
    #   L19 to L27 -> L28 [1] lasti
    #   L27 to L28 -> L31 [0]
    #   L28 to L30 -> L30 [1] lasti
    #   L30 to L31 -> L31 [0]
    #   L31 to L32 -> L32 [1] lasti
    # 
    # Disassembly of <code object StreamCapture at 0x0000025513535F00, file "app.py", line 431>:
    #   --           MAKE_CELL                0 (__classdict__)
    # 
    #  431           RESUME                   0
    #                LOAD_NAME                0 (__name__)
    #                STORE_NAME               1 (__module__)
    #                LOAD_CONST               0 ('api_resume.<locals>.do_resume.<locals>.StreamCapture')
    #                STORE_NAME               2 (__qualname__)
    #                LOAD_CONST               1 (431)
    #                STORE_NAME               3 (__firstlineno__)
    #                LOAD_LOCALS
    #                STORE_DEREF              0 (__classdict__)
    # 
    #  432           LOAD_CONST               2 (<code object __init__ at 0x000002551348AC40, file "app.py", line 432>)
    #                MAKE_FUNCTION
    #                STORE_NAME               4 (__init__)
    # 
    #  434           LOAD_CONST               3 (<code object write at 0x00000255134B6830, file "app.py", line 434>)
    #                MAKE_FUNCTION
    #                STORE_NAME               5 (write)
    # 
    #  443           LOAD_CONST               4 (<code object flush at 0x00000255134C28E0, file "app.py", line 443>)
    #                MAKE_FUNCTION
    #                STORE_NAME               6 (flush)
    #                LOAD_CONST               5 (('original',))
    #                STORE_NAME               7 (__static_attributes__)
    #                LOAD_FAST_BORROW         0 (__classdict__)
    #                STORE_NAME               8 (__classdictcell__)
    #                LOAD_CONST               6 (None)
    #                RETURN_VALUE
    # 
    # Disassembly of <code object __init__ at 0x000002551348AC40, file "app.py", line 432>:
    # 432           RESUME                   0
    # 
    # 433           LOAD_FAST_BORROW_LOAD_FAST_BORROW 16 (original, self)
    #               STORE_ATTR               0 (original)
    #               LOAD_CONST               0 (None)
    #               RETURN_VALUE
    # 
    # Disassembly of <code object write at 0x00000255134B6830, file "app.py", line 434>:
    #  434           RESUME                   0
    # 
    #  435           LOAD_FAST_BORROW         0 (self)
    #                LOAD_ATTR                0 (original)
    #                POP_JUMP_IF_NONE        55 (to L2)
    #                NOT_TAKEN
    # 
    #  436           NOP
    # 
    #  437   L1:     LOAD_FAST_BORROW         0 (self)
    #                LOAD_ATTR                0 (original)
    #                LOAD_ATTR                3 (write + NULL|self)
    #                LOAD_FAST_BORROW         1 (text)
    #                CALL                     1
    #                POP_TOP
    # 
    #  438           LOAD_FAST_BORROW         0 (self)
    #                LOAD_ATTR                0 (original)
    #                LOAD_ATTR                5 (flush + NULL|self)
    #                CALL                     0
    #                POP_TOP
    # 
    #  441   L2:     LOAD_FAST_BORROW         1 (text)
    #                LOAD_ATTR                9 (strip + NULL|self)
    #                CALL                     0
    #                TO_BOOL
    #                POP_JUMP_IF_FALSE       42 (to L3)
    #                NOT_TAKEN
    # 
    #  442           LOAD_GLOBAL             10 (progress_queue)
    #                LOAD_ATTR               13 (put + NULL|self)
    #                LOAD_CONST               1 ('type')
    #                LOAD_CONST               2 ('log')
    #                LOAD_CONST               3 ('message')
    #                LOAD_FAST_BORROW         1 (text)
    #                LOAD_ATTR                9 (strip + NULL|self)
    #                CALL                     0
    #                BUILD_MAP                2
    #                CALL                     1
    #                POP_TOP
    #                LOAD_CONST               0 (None)
    #                RETURN_VALUE
    # 
    #  441   L3:     LOAD_CONST               0 (None)
    #                RETURN_VALUE
    # 
    #   --   L4:     PUSH_EXC_INFO
    # 
    #  439           LOAD_GLOBAL              6 (Exception)
    #                CHECK_EXC_MATCH
    #                POP_JUMP_IF_FALSE        4 (to L6)
    #                NOT_TAKEN
    #                POP_TOP
    # 
    #  440   L5:     POP_EXCEPT
    #                JUMP_BACKWARD_NO_INTERRUPT 78 (to L2)
    # 
    #  439   L6:     RERAISE                  0
    # 
    #   --   L7:     COPY                     3
    #                POP_EXCEPT
    #                RERAISE                  1
    # ExceptionTable:
    #   L1 to L2 -> L4 [0]
    #   L4 to L5 -> L7 [1] lasti
    #   L6 to L7 -> L7 [1] lasti
    # 
    # Disassembly of <code object flush at 0x00000255134C28E0, file "app.py", line 443>:
    #  443           RESUME                   0
    # 
    #  444           LOAD_FAST_BORROW         0 (self)
    #                LOAD_ATTR                0 (original)
    #                POP_JUMP_IF_NONE        30 (to L3)
    #                NOT_TAKEN
    # 
    #  445           NOP
    # 
    #  446   L1:     LOAD_FAST_BORROW         0 (self)
    #                LOAD_ATTR                0 (original)
    #                LOAD_ATTR                3 (flush + NULL|self)
    #                CALL                     0
    #                POP_TOP
    #        L2:     LOAD_CONST               0 (None)
    #                RETURN_VALUE
    # 
    #  444   L3:     LOAD_CONST               0 (None)
    #                RETURN_VALUE
    # 
    #   --   L4:     PUSH_EXC_INFO
    # 
    #  447           LOAD_GLOBAL              4 (Exception)
    #                CHECK_EXC_MATCH
    #                POP_JUMP_IF_FALSE        5 (to L6)
    #                NOT_TAKEN
    #                POP_TOP
    # 
    #  448   L5:     POP_EXCEPT
    #                LOAD_CONST               0 (None)
    #                RETURN_VALUE
    # 
    #  447   L6:     RERAISE                  0
    # 
    #   --   L7:     COPY                     3
    #                POP_EXCEPT
    #                RERAISE                  1
    # ExceptionTable:
    #   L1 to L2 -> L4 [0]
    #   L4 to L5 -> L7 [1] lasti
    #   L6 to L7 -> L7 [1] lasti

    def do_resume():
        # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
        #   --            COPY_FREE_VARS           1
        # 
        #  422            RESUME                   0
        # 
        #  424            LOAD_CONST               0 (True)
        #                 STORE_GLOBAL             0 (is_running)
        # 
        #  425            NOP
        # 
        #  426    L1:     LOAD_CONST              22 (('pipeline', 'scripting', 'image_gen', 'tts_gen', 'video_gen'))
        #                 GET_ITER
        #         L2:     FOR_ITER                43 (to L5)
        #                 STORE_FAST               0 (mod)
        # 
        #  427            LOAD_FAST_BORROW         0 (mod)
        #                 LOAD_GLOBAL              2 (sys)
        #                 LOAD_ATTR                4 (modules)
        #                 CONTAINS_OP              0 (in)
        #         L3:     POP_JUMP_IF_TRUE         3 (to L4)
        #                 NOT_TAKEN
        #                 JUMP_BACKWARD           26 (to L2)
        # 
        #  428    L4:     LOAD_GLOBAL              2 (sys)
        #                 LOAD_ATTR                4 (modules)
        #                 LOAD_FAST_BORROW         0 (mod)
        #                 DELETE_SUBSCR
        #                 JUMP_BACKWARD           45 (to L2)
        # 
        #  426    L5:     END_FOR
        #                 POP_ITER
        # 
        #  429            LOAD_SMALL_INT           0
        #                 LOAD_CONST               1 (('resume_pipeline',))
        #                 IMPORT_NAME              3 (pipeline)
        #                 IMPORT_FROM              4 (resume_pipeline)
        #                 STORE_FAST               1 (resume_pipeline)
        #                 POP_TOP
        # 
        #  431            LOAD_BUILD_CLASS
        #                 PUSH_NULL
        #                 LOAD_CONST               2 (<code object StreamCapture at 0x0000025513535F00, file "app.py", line 431>)
        #                 MAKE_FUNCTION
        #                 LOAD_CONST               3 ('StreamCapture')
        #                 CALL                     2
        #                 STORE_FAST               2 (StreamCapture)
        # 
        #  450            LOAD_GLOBAL              2 (sys)
        #                 LOAD_ATTR               10 (stdout)
        #                 STORE_FAST               3 (old_stdout)
        # 
        #  451            LOAD_FAST_BORROW         2 (StreamCapture)
        #                 PUSH_NULL
        #                 LOAD_FAST_BORROW         3 (old_stdout)
        #                 CALL                     1
        #                 LOAD_GLOBAL              2 (sys)
        #                 STORE_ATTR               5 (stdout)
        # 
        #  452    L6:     NOP
        # 
        #  453    L7:     LOAD_FAST_BORROW         1 (resume_pipeline)
        #                 PUSH_NULL
        #                 LOAD_DEREF               7 (folder)
        #                 CALL                     1
        #                 POP_TOP
        # 
        #  455    L8:     LOAD_FAST_BORROW         3 (old_stdout)
        #                 LOAD_GLOBAL              2 (sys)
        #                 STORE_ATTR               5 (stdout)
        # 
        #  457            LOAD_GLOBAL             12 (_stop_event)
        #                 LOAD_ATTR               15 (is_set + NULL|self)
        #                 CALL                     0
        #                 TO_BOOL
        #                 POP_JUMP_IF_TRUE        26 (to L11)
        #         L9:     NOT_TAKEN
        # 
        #  458   L10:     LOAD_GLOBAL             16 (progress_queue)
        #                 LOAD_ATTR               19 (put + NULL|self)
        #                 LOAD_CONST               4 ('type')
        #                 LOAD_CONST               5 ('done')
        #                 LOAD_CONST               6 ('message')
        #                 LOAD_CONST               7 ('✅ 완성!')
        #                 BUILD_MAP                2
        #                 CALL                     1
        #                 POP_TOP
        # 
        #  473   L11:     LOAD_CONST              21 (False)
        #                 STORE_GLOBAL             0 (is_running)
        #                 LOAD_CONST              20 (None)
        #                 RETURN_VALUE
        # 
        #   --   L12:     PUSH_EXC_INFO
        # 
        #  455            LOAD_FAST                3 (old_stdout)
        #                 LOAD_GLOBAL              2 (sys)
        #                 STORE_ATTR               5 (stdout)
        #                 RERAISE                  0
        # 
        #   --   L13:     COPY                     3
        #                 POP_EXCEPT
        #                 RERAISE                  1
        #        L14:     PUSH_EXC_INFO
        # 
        #  459            LOAD_GLOBAL             20 (InterruptedError)
        #                 CHECK_EXC_MATCH
        #                 POP_JUMP_IF_FALSE       29 (to L16)
        #                 NOT_TAKEN
        #                 POP_TOP
        # 
        #  460            LOAD_GLOBAL             16 (progress_queue)
        #                 LOAD_ATTR               19 (put + NULL|self)
        #                 LOAD_CONST               4 ('type')
        #                 LOAD_CONST               8 ('error')
        #                 LOAD_CONST               6 ('message')
        #                 LOAD_CONST               9 ('⛔ 생성이 중단됐습니다.')
        #                 BUILD_MAP                2
        #                 CALL                     1
        #                 POP_TOP
        #        L15:     POP_EXCEPT
        #                 JUMP_BACKWARD_NO_INTERRUPT 58 (to L11)
        # 
        #  461   L16:     LOAD_GLOBAL             22 (Exception)
        #                 CHECK_EXC_MATCH
        #                 POP_JUMP_IF_FALSE      131 (to L29)
        #        L17:     NOT_TAKEN
        #        L18:     STORE_FAST               4 (e)
        # 
        #  462   L19:     LOAD_GLOBAL             25 (str + NULL)
        #                 LOAD_FAST                4 (e)
        #                 CALL                     1
        #                 STORE_FAST               5 (msg)
        # 
        #  463            LOAD_CONST              10 ('credit_balance_too_low')
        #                 LOAD_FAST                5 (msg)
        #                 CONTAINS_OP              0 (in)
        #                 POP_JUMP_IF_TRUE         8 (to L20)
        #                 NOT_TAKEN
        #                 LOAD_CONST              11 ('529')
        #                 LOAD_FAST                5 (msg)
        #                 CONTAINS_OP              0 (in)
        #                 POP_JUMP_IF_FALSE        4 (to L21)
        #                 NOT_TAKEN
        # 
        #  464   L20:     LOAD_CONST              12 ('💳 Anthropic 크레딧 부족 — console.anthropic.com에서 충전해주세요.')
        #                 STORE_FAST               6 (user_msg)
        #                 JUMP_FORWARD            67 (to L26)
        # 
        #  465   L21:     LOAD_CONST              13 ('RESOURCE_EXHAUSTED')
        #                 LOAD_FAST                5 (msg)
        #                 CONTAINS_OP              0 (in)
        #                 POP_JUMP_IF_TRUE        22 (to L22)
        #                 NOT_TAKEN
        #                 LOAD_CONST              14 ('quota')
        #                 LOAD_FAST                5 (msg)
        #                 LOAD_ATTR               27 (lower + NULL|self)
        #                 CALL                     0
        #                 CONTAINS_OP              0 (in)
        #                 POP_JUMP_IF_FALSE        4 (to L23)
        #                 NOT_TAKEN
        # 
        #  466   L22:     LOAD_CONST              15 ('💳 Gemini API 한도 초과 — Google Cloud 콘솔에서 확인해주세요.')
        #                 STORE_FAST               6 (user_msg)
        #                 JUMP_FORWARD            36 (to L26)
        # 
        #  467   L23:     LOAD_CONST              16 ('elevenlabs')
        #                 LOAD_FAST                5 (msg)
        #                 LOAD_ATTR               27 (lower + NULL|self)
        #                 CALL                     0
        #                 CONTAINS_OP              0 (in)
        #                 POP_JUMP_IF_TRUE         8 (to L24)
        #                 NOT_TAKEN
        #                 LOAD_CONST              17 ('quota_exceeded')
        #                 LOAD_FAST                5 (msg)
        #                 CONTAINS_OP              0 (in)
        #                 POP_JUMP_IF_FALSE        4 (to L25)
        #                 NOT_TAKEN
        # 
        #  468   L24:     LOAD_CONST              18 ('💳 ElevenLabs 한도 초과 또는 API 키 오류 — elevenlabs.io에서 확인해주세요.')
        #                 STORE_FAST               6 (user_msg)
        #                 JUMP_FORWARD             5 (to L26)
        # 
        #  470   L25:     LOAD_CONST              19 ('❌ 오류: ')
        #                 LOAD_FAST                5 (msg)
        #                 FORMAT_SIMPLE
        #                 BUILD_STRING             2
        #                 STORE_FAST               6 (user_msg)
        # 
        #  471   L26:     LOAD_GLOBAL             16 (progress_queue)
        #                 LOAD_ATTR               19 (put + NULL|self)
        #                 LOAD_CONST               4 ('type')
        #                 LOAD_CONST               8 ('error')
        #                 LOAD_CONST               6 ('message')
        #                 LOAD_FAST                6 (user_msg)
        #                 BUILD_MAP                2
        #                 CALL                     1
        #                 POP_TOP
        #        L27:     POP_EXCEPT
        #                 LOAD_CONST              20 (None)
        #                 STORE_FAST               4 (e)
        #                 DELETE_FAST              4 (e)
        #                 JUMP_BACKWARD_NO_INTERRUPT 193 (to L11)
        # 
        #   --   L28:     LOAD_CONST              20 (None)
        #                 STORE_FAST               4 (e)
        #                 DELETE_FAST              4 (e)
        #                 RERAISE                  1
        # 
        #  461   L29:     RERAISE                  0
        # 
        #   --   L30:     COPY                     3
        #                 POP_EXCEPT
        #                 RERAISE                  1
        #        L31:     PUSH_EXC_INFO
        # 
        #  473            LOAD_CONST              21 (False)
        #                 STORE_GLOBAL             0 (is_running)
        #                 RERAISE                  0
        # 
        #   --   L32:     COPY                     3
        #                 POP_EXCEPT
        #                 RERAISE                  1
        # ExceptionTable:
        #   L1 to L3 -> L14 [0]
        #   L4 to L6 -> L14 [0]
        #   L7 to L8 -> L12 [0]
        #   L8 to L9 -> L14 [0]
        #   L10 to L11 -> L14 [0]
        #   L12 to L13 -> L13 [1] lasti
        #   L13 to L14 -> L14 [0]
        #   L14 to L15 -> L30 [1] lasti
        #   L15 to L16 -> L31 [0]
        #   L16 to L17 -> L30 [1] lasti
        #   L18 to L19 -> L30 [1] lasti
        #   L19 to L27 -> L28 [1] lasti
        #   L27 to L28 -> L31 [0]
        #   L28 to L30 -> L30 [1] lasti
        #   L30 to L31 -> L31 [0]
        #   L31 to L32 -> L32 [1] lasti
        # 
        # Disassembly of <code object StreamCapture at 0x0000025513535F00, file "app.py", line 431>:
        #   --           MAKE_CELL                0 (__classdict__)
        # 
        #  431           RESUME                   0
        #                LOAD_NAME                0 (__name__)
        #                STORE_NAME               1 (__module__)
        #                LOAD_CONST               0 ('api_resume.<locals>.do_resume.<locals>.StreamCapture')
        #                STORE_NAME               2 (__qualname__)
        #                LOAD_CONST               1 (431)
        #                STORE_NAME               3 (__firstlineno__)
        #                LOAD_LOCALS
        #                STORE_DEREF              0 (__classdict__)
        # 
        #  432           LOAD_CONST               2 (<code object __init__ at 0x000002551348AC40, file "app.py", line 432>)
        #                MAKE_FUNCTION
        #                STORE_NAME               4 (__init__)
        # 
        #  434           LOAD_CONST               3 (<code object write at 0x00000255134B6830, file "app.py", line 434>)
        #                MAKE_FUNCTION
        #                STORE_NAME               5 (write)
        # 
        #  443           LOAD_CONST               4 (<code object flush at 0x00000255134C28E0, file "app.py", line 443>)
        #                MAKE_FUNCTION
        #                STORE_NAME               6 (flush)
        #                LOAD_CONST               5 (('original',))
        #                STORE_NAME               7 (__static_attributes__)
        #                LOAD_FAST_BORROW         0 (__classdict__)
        #                STORE_NAME               8 (__classdictcell__)
        #                LOAD_CONST               6 (None)
        #                RETURN_VALUE
        # 
        # Disassembly of <code object __init__ at 0x000002551348AC40, file "app.py", line 432>:
        # 432           RESUME                   0
        # 
        # 433           LOAD_FAST_BORROW_LOAD_FAST_BORROW 16 (original, self)
        #               STORE_ATTR               0 (original)
        #               LOAD_CONST               0 (None)
        #               RETURN_VALUE
        # 
        # Disassembly of <code object write at 0x00000255134B6830, file "app.py", line 434>:
        #  434           RESUME                   0
        # 
        #  435           LOAD_FAST_BORROW         0 (self)
        #                LOAD_ATTR                0 (original)
        #                POP_JUMP_IF_NONE        55 (to L2)
        #                NOT_TAKEN
        # 
        #  436           NOP
        # 
        #  437   L1:     LOAD_FAST_BORROW         0 (self)
        #                LOAD_ATTR                0 (original)
        #                LOAD_ATTR                3 (write + NULL|self)
        #                LOAD_FAST_BORROW         1 (text)
        #                CALL                     1
        #                POP_TOP
        # 
        #  438           LOAD_FAST_BORROW         0 (self)
        #                LOAD_ATTR                0 (original)
        #                LOAD_ATTR                5 (flush + NULL|self)
        #                CALL                     0
        #                POP_TOP
        # 
        #  441   L2:     LOAD_FAST_BORROW         1 (text)
        #                LOAD_ATTR                9 (strip + NULL|self)
        #                CALL                     0
        #                TO_BOOL
        #                POP_JUMP_IF_FALSE       42 (to L3)
        #                NOT_TAKEN
        # 
        #  442           LOAD_GLOBAL             10 (progress_queue)
        #                LOAD_ATTR               13 (put + NULL|self)
        #                LOAD_CONST               1 ('type')
        #                LOAD_CONST               2 ('log')
        #                LOAD_CONST               3 ('message')
        #                LOAD_FAST_BORROW         1 (text)
        #                LOAD_ATTR                9 (strip + NULL|self)
        #                CALL                     0
        #                BUILD_MAP                2
        #                CALL                     1
        #                POP_TOP
        #                LOAD_CONST               0 (None)
        #                RETURN_VALUE
        # 
        #  441   L3:     LOAD_CONST               0 (None)
        #                RETURN_VALUE
        # 
        #   --   L4:     PUSH_EXC_INFO
        # 
        #  439           LOAD_GLOBAL              6 (Exception)
        #                CHECK_EXC_MATCH
        #                POP_JUMP_IF_FALSE        4 (to L6)
        #                NOT_TAKEN
        #                POP_TOP
        # 
        #  440   L5:     POP_EXCEPT
        #                JUMP_BACKWARD_NO_INTERRUPT 78 (to L2)
        # 
        #  439   L6:     RERAISE                  0
        # 
        #   --   L7:     COPY                     3
        #                POP_EXCEPT
        #                RERAISE                  1
        # ExceptionTable:
        #   L1 to L2 -> L4 [0]
        #   L4 to L5 -> L7 [1] lasti
        #   L6 to L7 -> L7 [1] lasti
        # 
        # Disassembly of <code object flush at 0x00000255134C28E0, file "app.py", line 443>:
        #  443           RESUME                   0
        # 
        #  444           LOAD_FAST_BORROW         0 (self)
        #                LOAD_ATTR                0 (original)
        #                POP_JUMP_IF_NONE        30 (to L3)
        #                NOT_TAKEN
        # 
        #  445           NOP
        # 
        #  446   L1:     LOAD_FAST_BORROW         0 (self)
        #                LOAD_ATTR                0 (original)
        #                LOAD_ATTR                3 (flush + NULL|self)
        #                CALL                     0
        #                POP_TOP
        #        L2:     LOAD_CONST               0 (None)
        #                RETURN_VALUE
        # 
        #  444   L3:     LOAD_CONST               0 (None)
        #                RETURN_VALUE
        # 
        #   --   L4:     PUSH_EXC_INFO
        # 
        #  447           LOAD_GLOBAL              4 (Exception)
        #                CHECK_EXC_MATCH
        #                POP_JUMP_IF_FALSE        5 (to L6)
        #                NOT_TAKEN
        #                POP_TOP
        # 
        #  448   L5:     POP_EXCEPT
        #                LOAD_CONST               0 (None)
        #                RETURN_VALUE
        # 
        #  447   L6:     RERAISE                  0
        # 
        #   --   L7:     COPY                     3
        #                POP_EXCEPT
        #                RERAISE                  1
        # ExceptionTable:
        #   L1 to L2 -> L4 [0]
        #   L4 to L5 -> L7 [1] lasti
        #   L6 to L7 -> L7 [1] lasti

        def StreamCapture():
            """api_resume.<locals>.do_resume.<locals>.StreamCapture"""
            # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
            #   --           MAKE_CELL                0 (__classdict__)
            # 
            #  431           RESUME                   0
            #                LOAD_NAME                0 (__name__)
            #                STORE_NAME               1 (__module__)
            #                LOAD_CONST               0 ('api_resume.<locals>.do_resume.<locals>.StreamCapture')
            #                STORE_NAME               2 (__qualname__)
            #                LOAD_CONST               1 (431)
            #                STORE_NAME               3 (__firstlineno__)
            #                LOAD_LOCALS
            #                STORE_DEREF              0 (__classdict__)
            # 
            #  432           LOAD_CONST               2 (<code object __init__ at 0x000002551348AC40, file "app.py", line 432>)
            #                MAKE_FUNCTION
            #                STORE_NAME               4 (__init__)
            # 
            #  434           LOAD_CONST               3 (<code object write at 0x00000255134B6830, file "app.py", line 434>)
            #                MAKE_FUNCTION
            #                STORE_NAME               5 (write)
            # 
            #  443           LOAD_CONST               4 (<code object flush at 0x00000255134C28E0, file "app.py", line 443>)
            #                MAKE_FUNCTION
            #                STORE_NAME               6 (flush)
            #                LOAD_CONST               5 (('original',))
            #                STORE_NAME               7 (__static_attributes__)
            #                LOAD_FAST_BORROW         0 (__classdict__)
            #                STORE_NAME               8 (__classdictcell__)
            #                LOAD_CONST               6 (None)
            #                RETURN_VALUE
            # 
            # Disassembly of <code object __init__ at 0x000002551348AC40, file "app.py", line 432>:
            # 432           RESUME                   0
            # 
            # 433           LOAD_FAST_BORROW_LOAD_FAST_BORROW 16 (original, self)
            #               STORE_ATTR               0 (original)
            #               LOAD_CONST               0 (None)
            #               RETURN_VALUE
            # 
            # Disassembly of <code object write at 0x00000255134B6830, file "app.py", line 434>:
            #  434           RESUME                   0
            # 
            #  435           LOAD_FAST_BORROW         0 (self)
            #                LOAD_ATTR                0 (original)
            #                POP_JUMP_IF_NONE        55 (to L2)
            #                NOT_TAKEN
            # 
            #  436           NOP
            # 
            #  437   L1:     LOAD_FAST_BORROW         0 (self)
            #                LOAD_ATTR                0 (original)
            #                LOAD_ATTR                3 (write + NULL|self)
            #                LOAD_FAST_BORROW         1 (text)
            #                CALL                     1
            #                POP_TOP
            # 
            #  438           LOAD_FAST_BORROW         0 (self)
            #                LOAD_ATTR                0 (original)
            #                LOAD_ATTR                5 (flush + NULL|self)
            #                CALL                     0
            #                POP_TOP
            # 
            #  441   L2:     LOAD_FAST_BORROW         1 (text)
            #                LOAD_ATTR                9 (strip + NULL|self)
            #                CALL                     0
            #                TO_BOOL
            #                POP_JUMP_IF_FALSE       42 (to L3)
            #                NOT_TAKEN
            # 
            #  442           LOAD_GLOBAL             10 (progress_queue)
            #                LOAD_ATTR               13 (put + NULL|self)
            #                LOAD_CONST               1 ('type')
            #                LOAD_CONST               2 ('log')
            #                LOAD_CONST               3 ('message')
            #                LOAD_FAST_BORROW         1 (text)
            #                LOAD_ATTR                9 (strip + NULL|self)
            #                CALL                     0
            #                BUILD_MAP                2
            #                CALL                     1
            #                POP_TOP
            #                LOAD_CONST               0 (None)
            #                RETURN_VALUE
            # 
            #  441   L3:     LOAD_CONST               0 (None)
            #                RETURN_VALUE
            # 
            #   --   L4:     PUSH_EXC_INFO
            # 
            #  439           LOAD_GLOBAL              6 (Exception)
            #                CHECK_EXC_MATCH
            #                POP_JUMP_IF_FALSE        4 (to L6)
            #                NOT_TAKEN
            #                POP_TOP
            # 
            #  440   L5:     POP_EXCEPT
            #                JUMP_BACKWARD_NO_INTERRUPT 78 (to L2)
            # 
            #  439   L6:     RERAISE                  0
            # 
            #   --   L7:     COPY                     3
            #                POP_EXCEPT
            #                RERAISE                  1
            # ExceptionTable:
            #   L1 to L2 -> L4 [0]
            #   L4 to L5 -> L7 [1] lasti
            #   L6 to L7 -> L7 [1] lasti
            # 
            # Disassembly of <code object flush at 0x00000255134C28E0, file "app.py", line 443>:
            #  443           RESUME                   0
            # 
            #  444           LOAD_FAST_BORROW         0 (self)
            #                LOAD_ATTR                0 (original)
            #                POP_JUMP_IF_NONE        30 (to L3)
            #                NOT_TAKEN
            # 
            #  445           NOP
            # 
            #  446   L1:     LOAD_FAST_BORROW         0 (self)
            #                LOAD_ATTR                0 (original)
            #                LOAD_ATTR                3 (flush + NULL|self)
            #                CALL                     0
            #                POP_TOP
            #        L2:     LOAD_CONST               0 (None)
            #                RETURN_VALUE
            # 
            #  444   L3:     LOAD_CONST               0 (None)
            #                RETURN_VALUE
            # 
            #   --   L4:     PUSH_EXC_INFO
            # 
            #  447           LOAD_GLOBAL              4 (Exception)
            #                CHECK_EXC_MATCH
            #                POP_JUMP_IF_FALSE        5 (to L6)
            #                NOT_TAKEN
            #                POP_TOP
            # 
            #  448   L5:     POP_EXCEPT
            #                LOAD_CONST               0 (None)
            #                RETURN_VALUE
            # 
            #  447   L6:     RERAISE                  0
            # 
            #   --   L7:     COPY                     3
            #                POP_EXCEPT
            #                RERAISE                  1
            # ExceptionTable:
            #   L1 to L2 -> L4 [0]
            #   L4 to L5 -> L7 [1] lasti
            #   L6 to L7 -> L7 [1] lasti

            def __init__(self, original):
                # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
                # 432           RESUME                   0
                # 
                # 433           LOAD_FAST_BORROW_LOAD_FAST_BORROW 16 (original, self)
                #               STORE_ATTR               0 (original)
                #               LOAD_CONST               0 (None)
                #               RETURN_VALUE

            def write(self, text):
                # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
                #  434           RESUME                   0
                # 
                #  435           LOAD_FAST_BORROW         0 (self)
                #                LOAD_ATTR                0 (original)
                #                POP_JUMP_IF_NONE        55 (to L2)
                #                NOT_TAKEN
                # 
                #  436           NOP
                # 
                #  437   L1:     LOAD_FAST_BORROW         0 (self)
                #                LOAD_ATTR                0 (original)
                #                LOAD_ATTR                3 (write + NULL|self)
                #                LOAD_FAST_BORROW         1 (text)
                #                CALL                     1
                #                POP_TOP
                # 
                #  438           LOAD_FAST_BORROW         0 (self)
                #                LOAD_ATTR                0 (original)
                #                LOAD_ATTR                5 (flush + NULL|self)
                #                CALL                     0
                #                POP_TOP
                # 
                #  441   L2:     LOAD_FAST_BORROW         1 (text)
                #                LOAD_ATTR                9 (strip + NULL|self)
                #                CALL                     0
                #                TO_BOOL
                #                POP_JUMP_IF_FALSE       42 (to L3)
                #                NOT_TAKEN
                # 
                #  442           LOAD_GLOBAL             10 (progress_queue)
                #                LOAD_ATTR               13 (put + NULL|self)
                #                LOAD_CONST               1 ('type')
                #                LOAD_CONST               2 ('log')
                #                LOAD_CONST               3 ('message')
                #                LOAD_FAST_BORROW         1 (text)
                #                LOAD_ATTR                9 (strip + NULL|self)
                #                CALL                     0
                #                BUILD_MAP                2
                #                CALL                     1
                #                POP_TOP
                #                LOAD_CONST               0 (None)
                #                RETURN_VALUE
                # 
                #  441   L3:     LOAD_CONST               0 (None)
                #                RETURN_VALUE
                # 
                #   --   L4:     PUSH_EXC_INFO
                # 
                #  439           LOAD_GLOBAL              6 (Exception)
                #                CHECK_EXC_MATCH
                #                POP_JUMP_IF_FALSE        4 (to L6)
                #                NOT_TAKEN
                #                POP_TOP
                # 
                #  440   L5:     POP_EXCEPT
                #                JUMP_BACKWARD_NO_INTERRUPT 78 (to L2)
                # 
                #  439   L6:     RERAISE                  0
                # 
                #   --   L7:     COPY                     3
                #                POP_EXCEPT
                #                RERAISE                  1
                # ExceptionTable:
                #   L1 to L2 -> L4 [0]
                #   L4 to L5 -> L7 [1] lasti
                #   L6 to L7 -> L7 [1] lasti

            def flush(self):
                # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
                #  443           RESUME                   0
                # 
                #  444           LOAD_FAST_BORROW         0 (self)
                #                LOAD_ATTR                0 (original)
                #                POP_JUMP_IF_NONE        30 (to L3)
                #                NOT_TAKEN
                # 
                #  445           NOP
                # 
                #  446   L1:     LOAD_FAST_BORROW         0 (self)
                #                LOAD_ATTR                0 (original)
                #                LOAD_ATTR                3 (flush + NULL|self)
                #                CALL                     0
                #                POP_TOP
                #        L2:     LOAD_CONST               0 (None)
                #                RETURN_VALUE
                # 
                #  444   L3:     LOAD_CONST               0 (None)
                #                RETURN_VALUE
                # 
                #   --   L4:     PUSH_EXC_INFO
                # 
                #  447           LOAD_GLOBAL              4 (Exception)
                #                CHECK_EXC_MATCH
                #                POP_JUMP_IF_FALSE        5 (to L6)
                #                NOT_TAKEN
                #                POP_TOP
                # 
                #  448   L5:     POP_EXCEPT
                #                LOAD_CONST               0 (None)
                #                RETURN_VALUE
                # 
                #  447   L6:     RERAISE                  0
                # 
                #   --   L7:     COPY                     3
                #                POP_EXCEPT
                #                RERAISE                  1
                # ExceptionTable:
                #   L1 to L2 -> L4 [0]
                #   L4 to L5 -> L7 [1] lasti
                #   L6 to L7 -> L7 [1] lasti

def api_stream():
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    # 479           RESUME                   0
    # 
    # 481           LOAD_CONST               0 (<code object generate at 0x000002551352CE30, file "app.py", line 481>)
    #               MAKE_FUNCTION
    #               STORE_FAST               0 (generate)
    # 
    # 491           LOAD_GLOBAL              1 (Response + NULL)
    # 
    # 492           LOAD_GLOBAL              3 (stream_with_context + NULL)
    #               LOAD_FAST_BORROW         0 (generate)
    #               PUSH_NULL
    #               CALL                     0
    #               CALL                     1
    # 
    # 493           LOAD_CONST               1 ('text/event-stream')
    # 
    # 494           LOAD_CONST               2 ('Cache-Control')
    #               LOAD_CONST               3 ('no-cache')
    #               LOAD_CONST               4 ('X-Accel-Buffering')
    #               LOAD_CONST               5 ('no')
    #               BUILD_MAP                2
    # 
    # 491           LOAD_CONST               6 (('mimetype', 'headers'))
    #               CALL_KW                  3
    #               RETURN_VALUE
    # 
    # Disassembly of <code object generate at 0x000002551352CE30, file "app.py", line 481>:
    #  481            RETURN_GENERATOR
    #                 POP_TOP
    #         L1:     RESUME                   0
    # 
    #  482    L2:     NOP
    # 
    #  483    L3:     NOP
    # 
    #  484    L4:     LOAD_GLOBAL              0 (progress_queue)
    #                 LOAD_ATTR                3 (get + NULL|self)
    #                 LOAD_SMALL_INT          30
    #                 LOAD_CONST               1 (('timeout',))
    #                 CALL_KW                  1
    #                 STORE_FAST               0 (msg)
    # 
    #  485            LOAD_CONST               2 ('data: ')
    #                 LOAD_GLOBAL              4 (json)
    #                 LOAD_ATTR                6 (dumps)
    #                 PUSH_NULL
    #                 LOAD_FAST_BORROW         0 (msg)
    #                 LOAD_CONST               3 (False)
    #                 LOAD_CONST               4 (('ensure_ascii',))
    #                 CALL_KW                  2
    #                 FORMAT_SIMPLE
    #                 LOAD_CONST               5 ('\n\n')
    #                 BUILD_STRING             3
    #                 YIELD_VALUE              0
    #                 RESUME                   1
    #                 POP_TOP
    # 
    #  486            LOAD_FAST_BORROW         0 (msg)
    #                 LOAD_ATTR                3 (get + NULL|self)
    #                 LOAD_CONST               6 ('type')
    #                 CALL                     1
    #                 LOAD_CONST               9 (('done', 'error'))
    #                 CONTAINS_OP              0 (in)
    #                 POP_JUMP_IF_FALSE        3 (to L6)
    #                 NOT_TAKEN
    # 
    #  487    L5:     LOAD_CONST               8 (None)
    #                 RETURN_VALUE
    # 
    #  486    L6:     JUMP_BACKWARD           80 (to L2)
    # 
    #   --    L7:     PUSH_EXC_INFO
    # 
    #  488            LOAD_GLOBAL              8 (queue)
    #                 LOAD_ATTR               10 (Empty)
    #                 CHECK_EXC_MATCH
    #                 POP_JUMP_IF_FALSE        9 (to L9)
    #                 NOT_TAKEN
    #                 POP_TOP
    # 
    #  489            LOAD_CONST               7 ('data: {"type": "ping"}\n\n')
    #                 YIELD_VALUE              0
    #                 RESUME                   1
    #                 POP_TOP
    #         L8:     POP_EXCEPT
    #                 JUMP_BACKWARD          108 (to L2)
    # 
    #  488    L9:     RERAISE                  0
    # 
    #   --   L10:     COPY                     3
    #                 POP_EXCEPT
    #                 RERAISE                  1
    #        L11:     CALL_INTRINSIC_1         3 (INTRINSIC_STOPITERATION_ERROR)
    #                 RERAISE                  1
    # ExceptionTable:
    #   L1 to L3 -> L11 [0] lasti
    #   L4 to L5 -> L7 [0]
    #   L5 to L7 -> L11 [0] lasti
    #   L7 to L8 -> L10 [1] lasti
    #   L8 to L9 -> L11 [0] lasti
    #   L9 to L10 -> L10 [1] lasti
    #   L10 to L11 -> L11 [0] lasti

    def generate():
        # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
        #  481            RETURN_GENERATOR
        #                 POP_TOP
        #         L1:     RESUME                   0
        # 
        #  482    L2:     NOP
        # 
        #  483    L3:     NOP
        # 
        #  484    L4:     LOAD_GLOBAL              0 (progress_queue)
        #                 LOAD_ATTR                3 (get + NULL|self)
        #                 LOAD_SMALL_INT          30
        #                 LOAD_CONST               1 (('timeout',))
        #                 CALL_KW                  1
        #                 STORE_FAST               0 (msg)
        # 
        #  485            LOAD_CONST               2 ('data: ')
        #                 LOAD_GLOBAL              4 (json)
        #                 LOAD_ATTR                6 (dumps)
        #                 PUSH_NULL
        #                 LOAD_FAST_BORROW         0 (msg)
        #                 LOAD_CONST               3 (False)
        #                 LOAD_CONST               4 (('ensure_ascii',))
        #                 CALL_KW                  2
        #                 FORMAT_SIMPLE
        #                 LOAD_CONST               5 ('\n\n')
        #                 BUILD_STRING             3
        #                 YIELD_VALUE              0
        #                 RESUME                   1
        #                 POP_TOP
        # 
        #  486            LOAD_FAST_BORROW         0 (msg)
        #                 LOAD_ATTR                3 (get + NULL|self)
        #                 LOAD_CONST               6 ('type')
        #                 CALL                     1
        #                 LOAD_CONST               9 (('done', 'error'))
        #                 CONTAINS_OP              0 (in)
        #                 POP_JUMP_IF_FALSE        3 (to L6)
        #                 NOT_TAKEN
        # 
        #  487    L5:     LOAD_CONST               8 (None)
        #                 RETURN_VALUE
        # 
        #  486    L6:     JUMP_BACKWARD           80 (to L2)
        # 
        #   --    L7:     PUSH_EXC_INFO
        # 
        #  488            LOAD_GLOBAL              8 (queue)
        #                 LOAD_ATTR               10 (Empty)
        #                 CHECK_EXC_MATCH
        #                 POP_JUMP_IF_FALSE        9 (to L9)
        #                 NOT_TAKEN
        #                 POP_TOP
        # 
        #  489            LOAD_CONST               7 ('data: {"type": "ping"}\n\n')
        #                 YIELD_VALUE              0
        #                 RESUME                   1
        #                 POP_TOP
        #         L8:     POP_EXCEPT
        #                 JUMP_BACKWARD          108 (to L2)
        # 
        #  488    L9:     RERAISE                  0
        # 
        #   --   L10:     COPY                     3
        #                 POP_EXCEPT
        #                 RERAISE                  1
        #        L11:     CALL_INTRINSIC_1         3 (INTRINSIC_STOPITERATION_ERROR)
        #                 RERAISE                  1
        # ExceptionTable:
        #   L1 to L3 -> L11 [0] lasti
        #   L4 to L5 -> L7 [0]
        #   L5 to L7 -> L11 [0] lasti
        #   L7 to L8 -> L10 [1] lasti
        #   L8 to L9 -> L11 [0] lasti
        #   L9 to L10 -> L10 [1] lasti
        #   L10 to L11 -> L11 [0] lasti

def api_download(folder):
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    # 498           RESUME                   0
    # 
    # 500           LOAD_SMALL_INT           0
    #               LOAD_CONST               1 (('send_file',))
    #               IMPORT_NAME              0 (flask)
    #               IMPORT_FROM              1 (send_file)
    #               STORE_FAST               1 (send_file)
    #               POP_TOP
    # 
    # 501           LOAD_GLOBAL              4 (os)
    #               LOAD_ATTR                6 (path)
    #               LOAD_ATTR                9 (join + NULL|self)
    #               LOAD_GLOBAL             10 (BASE_DIR)
    #               LOAD_CONST               2 ('output')
    #               LOAD_FAST_BORROW         0 (folder)
    #               LOAD_CONST               3 ('final.mp4')
    #               CALL                     4
    #               STORE_FAST               2 (path)
    # 
    # 502           LOAD_GLOBAL              4 (os)
    #               LOAD_ATTR                6 (path)
    #               LOAD_ATTR               13 (exists + NULL|self)
    #               LOAD_FAST_BORROW         2 (path)
    #               CALL                     1
    #               TO_BOOL
    #               POP_JUMP_IF_TRUE        16 (to L1)
    #               NOT_TAKEN
    # 
    # 503           LOAD_GLOBAL             15 (jsonify + NULL)
    #               LOAD_CONST               4 ('error')
    #               LOAD_CONST               5 ('파일 없음')
    #               BUILD_MAP                1
    #               CALL                     1
    #               LOAD_CONST               6 (404)
    #               BUILD_TUPLE              2
    #               RETURN_VALUE
    # 
    # 504   L1:     LOAD_FAST_BORROW         1 (send_file)
    #               PUSH_NULL
    #               LOAD_FAST_BORROW         2 (path)
    #               LOAD_CONST               7 (True)
    #               LOAD_FAST_BORROW         0 (folder)
    #               FORMAT_SIMPLE
    #               LOAD_CONST               8 ('_final.mp4')
    #               BUILD_STRING             2
    #               LOAD_CONST               9 (('as_attachment', 'download_name'))
    #               CALL_KW                  3
    #               RETURN_VALUE

def api_open_folder(folder):
    """output"""
    # ─── 바이트코드 디스어셈블리 (Python 3.14) ───
    # 507           RESUME                   0
    # 
    # 509           LOAD_GLOBAL              0 (os)
    #               LOAD_ATTR                2 (path)
    #               LOAD_ATTR                5 (join + NULL|self)
    #               LOAD_GLOBAL              6 (BASE_DIR)
    #               LOAD_CONST               0 ('output')
    #               LOAD_FAST_BORROW         0 (folder)
    #               CALL                     3
    #               STORE_FAST               1 (path)
    # 
    # 510           LOAD_GLOBAL              0 (os)
    #               LOAD_ATTR                2 (path)
    #               LOAD_ATTR                9 (exists + NULL|self)
    #               LOAD_FAST_BORROW         1 (path)
    #               CALL                     1
    #               TO_BOOL
    #               POP_JUMP_IF_FALSE       25 (to L1)
    #               NOT_TAKEN
    # 
    # 511           LOAD_GLOBAL             10 (subprocess)
    #               LOAD_ATTR               12 (Popen)
    #               PUSH_NULL
    #               LOAD_CONST               1 ('explorer')
    #               LOAD_FAST_BORROW         1 (path)
    #               BUILD_LIST               2
    #               CALL                     1
    #               POP_TOP
    # 
    # 512   L1:     LOAD_GLOBAL             15 (jsonify + NULL)
    #               LOAD_CONST               2 ('ok')
    #               LOAD_CONST               3 (True)
    #               BUILD_MAP                1
    #               CALL                     1
    #               RETURN_VALUE

