"""쿠팡 파트너스 Open API 클라이언트 (HMAC SHA256 서명).

상품명 키워드로 검색 → affiliate-tracked productUrl 포함된 상품 리스트 반환.
사용처: long_to_shorts 의 상품 소개 하이라이트 모드에서 Pass 1 이 추출한 product_name 으로 자동 검색.
"""
import hmac
import hashlib
from datetime import datetime, timezone
from urllib.parse import quote

DOMAIN = "https://api-gateway.coupang.com"
SEARCH_PATH = "/v2/providers/affiliate_open_api/apis/openapi/v1/products/search"


def _signed_headers(method: str, path: str, query: str, access_key: str, secret_key: str) -> dict:
    """쿠팡 파트너스 HMAC SHA256 서명 헤더 생성.
    signed-date 형식: 'YYMMDD'T'HHMMSS'Z'' (UTC)
    message: signed-date + method + path + query (구분자 없이 concat)
    signature: HMAC-SHA256(secret_key, message) hex
    """
    signed_date = datetime.now(timezone.utc).strftime('%y%m%dT%H%M%SZ')
    message = signed_date + method.upper() + path + query
    signature = hmac.new(
        secret_key.encode('utf-8'),
        message.encode('utf-8'),
        hashlib.sha256,
    ).hexdigest()
    authorization = (
        f"CEA algorithm=HmacSHA256, access-key={access_key}, "
        f"signed-date={signed_date}, signature={signature}"
    )
    return {
        'Authorization': authorization,
        'Content-Type': 'application/json;charset=UTF-8',
    }


def search_products(access_key: str, secret_key: str, keyword: str, limit: int = 5, timeout: int = 10) -> dict:
    """상품 키워드 검색.

    Returns:
        {
            'success': True/False,
            'products': [
                {
                    'productName': str,
                    'productPrice': int,
                    'productImage': str,
                    'productUrl': str,        # affiliate-tracked
                    'productId': int,
                    'isRocket': bool,
                    'isFreeShipping': bool,
                    ...
                },
                ...
            ],
            'error': str (실패 시)
        }
    """
    import requests

    if not access_key or not secret_key:
        return {'success': False, 'error': '쿠팡 파트너스 API 키가 설정되지 않았습니다.', 'products': []}
    if not keyword or not keyword.strip():
        return {'success': False, 'error': '검색 키워드가 비어있습니다.', 'products': []}

    keyword = keyword.strip()
    # [v7.10.0] 쿠팡 API limit 값 안전 클램프 (1~10).
    # 공식 문서엔 max 50 이라 적혀있지만 실제론 20 보내면 'limit is out of range' 거부 사례 발생 (2026-05-10 재현).
    # search_with_brand_filter / search_with_fallback 가 limit*2 로 호출하다 사고 → 안전하게 10 까지만.
    # 사용자에게는 어차피 상위 5개만 노출 → 10 이면 brand_filter 후에도 충분히 후보 남음.
    limit = max(1, min(int(limit), 10))
    # 쿠팡 파트너스 keyword 는 영숫자/한글만 허용. 특수문자 제거.
    # 또한 파라미터 인코딩은 quote_via=quote 로 (urlencode 기본 quote_plus 는 +공백 처리라 서명 불일치 위험).
    # 단, 쿠팡 공식 예제는 raw keyword 로 서명 후 URL 에 그대로 붙임 → 동일하게 처리.
    query = f"keyword={quote(keyword)}&limit={int(limit)}"
    url = DOMAIN + SEARCH_PATH + '?' + query

    try:
        headers = _signed_headers('GET', SEARCH_PATH, query, access_key, secret_key)
        resp = requests.get(url, headers=headers, timeout=timeout)
    except requests.exceptions.Timeout:
        return {'success': False, 'error': '쿠팡 API 응답 시간 초과', 'products': []}
    except Exception as e:
        return {'success': False, 'error': f'쿠팡 API 호출 실패: {e}', 'products': []}

    if resp.status_code != 200:
        return {
            'success': False,
            'error': f'쿠팡 API 오류 (HTTP {resp.status_code}): {resp.text[:200]}',
            'products': [],
        }

    try:
        body = resp.json()
    except Exception:
        return {'success': False, 'error': '쿠팡 API 응답 JSON 파싱 실패', 'products': []}

    # rCode == '0' 이 성공. 실패 시 rMessage 에 사유.
    rcode = str(body.get('rCode', ''))
    rmsg = body.get('rMessage', '')
    if rcode != '0':
        return {'success': False, 'error': f'쿠팡 API 거부: {rmsg}', 'products': []}

    data = body.get('data') or {}
    raw_products = data.get('productData') or []
    products = []
    for p in raw_products:
        products.append({
            'productName': p.get('productName', ''),
            'productPrice': int(p.get('productPrice', 0) or 0),
            'productImage': p.get('productImage', ''),
            'productUrl': p.get('productUrl', ''),
            'productId': p.get('productId', 0),
            'isRocket': bool(p.get('isRocket', False)),
            'isFreeShipping': bool(p.get('isFreeShipping', False)),
            'categoryName': p.get('categoryName', ''),
        })

    return {'success': True, 'products': products}


def _brand_match(product_name: str, brand_tokens: list) -> bool:
    """productName 안에 brand 토큰이 한 개라도 들어있으면 매칭으로 간주.
    한국어 브랜드는 보통 1~2 어절 — 한 토큰만 매칭돼도 OK 처리.
    "글로니 더 로데오" → ["글로니", "더", "로데오"] → "더" 같은 흔한 단어는 제외.
    """
    if not brand_tokens or not product_name:
        return False
    name_lower = product_name.lower()
    # 너무 흔한 한 글자/접속사는 매칭 무력화 — 핵심 토큰만으로 검사
    skip = {'더', '앤', '와', '이', '의', 'the', 'a', 'an', '+', '&'}
    significant = [t for t in brand_tokens if len(t) >= 2 and t.lower() not in skip]
    if not significant:
        # 브랜드 자체가 매우 짧거나 모호 → 필터 안 함 (모든 결과 매칭)
        return True
    for tok in significant:
        if tok.lower() in name_lower:
            return True
    return False


def search_with_brand_filter(access_key: str, secret_key: str, keyword: str, brand: str = '',
                              limit: int = 5, min_results: int = 3, timeout: int = 10) -> dict:
    """[v4.7.2] 브랜드 우선 검색 + 결과 필터링.

    1차: 전체 키워드로 검색 → 결과 중 브랜드 토큰 포함된 것만 필터
    2차: 필터 통과 < min_results 면 브랜드만으로 재검색 + 필터
    3차: 그래도 부족하면 핵심 키워드(브랜드 제거) 만으로 검색 + brand_matched=False 라벨

    Returns:
        {
            'success': bool,
            'products': [...],
            'tried_keyword': str,
            'brand_matched': bool,  # 결과가 브랜드와 매칭됐는지
            'note': str (사용자 안내, 예: "쿠팡에서 이 브랜드 직접 입점 X")
        }
    """
    keyword = (keyword or '').strip()
    brand = (brand or '').strip()
    brand_tokens = brand.split() if brand else []

    if not keyword:
        return {'success': False, 'error': '키워드가 비어있습니다.', 'products': [],
                'tried_keyword': '', 'brand_matched': False, 'note': ''}

    # 1차: 전체 키워드 검색
    result1 = search_products(access_key, secret_key, keyword, limit=limit * 2, timeout=timeout)
    if not result1.get('success'):
        return {**result1, 'tried_keyword': keyword, 'brand_matched': False, 'note': ''}

    raw_products1 = result1.get('products') or []
    if brand_tokens:
        filtered1 = [p for p in raw_products1 if _brand_match(p.get('productName', ''), brand_tokens)]
    else:
        # 브랜드 정보 없음 → 필터 안 함 (그대로 사용)
        filtered1 = raw_products1

    if len(filtered1) >= min_results:
        return {
            'success': True,
            'products': filtered1[:limit],
            'tried_keyword': keyword,
            'brand_matched': bool(brand_tokens),
            'note': '',
        }

    # 2차: 브랜드만으로 재검색 (브랜드가 있을 때만)
    if brand:
        result2 = search_products(access_key, secret_key, brand, limit=limit * 2, timeout=timeout)
        if result2.get('success'):
            raw_products2 = result2.get('products') or []
            filtered2 = [p for p in raw_products2 if _brand_match(p.get('productName', ''), brand_tokens)]
            if len(filtered2) >= min_results:
                return {
                    'success': True,
                    'products': filtered2[:limit],
                    'tried_keyword': brand,
                    'brand_matched': True,
                    'note': '',
                }
            # 브랜드만 검색해도 매칭 0~소수 → 쿠팡에 이 브랜드 거의 없음
            # 1차 결과(필터 무관) 그대로 사용 + 라벨로 안내
            if filtered1:
                # 일부라도 브랜드 매칭 있으면 그거 우선
                return {
                    'success': True,
                    'products': filtered1[:limit],
                    'tried_keyword': keyword,
                    'brand_matched': True,
                    'note': '',
                }

    # 3차: 브랜드 매칭 실패 → 1차 결과 그대로 (유사 상품), 라벨 표시
    return {
        'success': True,
        'products': raw_products1[:limit],
        'tried_keyword': keyword,
        'brand_matched': False,
        'note': f'쿠팡에서 "{brand or keyword}" 직접 매칭 실패 — 유사 상품으로 표시' if brand else '',
    }


def gemini_rerank(gemini_api_key: str, product_name: str, brand: str,
                   context: str, products: list, model: str = 'gemini-2.5-flash',
                   *, reference_image_path: str = '') -> dict:
    """[v4.7.2] Gemini 가 쿠팡 검색 결과 중 영상 맥락에 맞는 상품을 골라줌.
    [v7.10.0] reference_image_path (영상 키프레임 또는 사용자 업로드 이미지) 옵션 추가.
              주어지면 텍스트뿐 아니라 시각 비교로도 판단 (이미지 + 후보 productImage URL 들 첨부).
              Why: 텍스트만 비교하면 "다이슨 V15 호환 필터" 같은 짝퉁 / 액세서리 매칭 사고가 발생.
                   영상의 실제 상품 외형과 쿠팡 상품 썸네일을 직접 비교해 false positive 차단.

    Args:
        gemini_api_key: Gemini API 키
        product_name: Pass 1 이 추출한 상품명 (사용자 업로드 케이스에선 빈 문자열 가능)
        brand: Pass 1 이 추출한 브랜드명
        context: 영상 맥락 (reason + script_preview 합친 텍스트)
        products: 쿠팡 검색 결과 리스트
        reference_image_path: (옵션) 영상 키프레임 / 사용자 업로드 이미지 로컬 경로
    Returns:
        {
            'best_index': int (0-based, products 안의 인덱스) | None,
            'reasoning': str,
            'no_match': bool (True 면 진짜 일치하는 상품 없다고 판단),
            'used_vision': bool (vision 모드로 판단했는지)
        }
    """
    if not gemini_api_key or not products or len(products) < 2:
        return {'best_index': None, 'reasoning': '', 'no_match': False, 'used_vision': False}

    try:
        from google import genai
        from google.genai import types
        import json as _json
    except ImportError:
        return {'best_index': None, 'reasoning': 'google-genai SDK 없음', 'no_match': False, 'used_vision': False}

    # [v7.10.0] reference image 가 있고 실제로 읽히면 vision 모드. 아니면 텍스트 모드.
    use_vision = False
    ref_bytes = None
    ref_mime = 'image/jpeg'
    if reference_image_path:
        try:
            import os as _os
            if _os.path.exists(reference_image_path) and _os.path.getsize(reference_image_path) > 0:
                with open(reference_image_path, 'rb') as _rf:
                    ref_bytes = _rf.read()
                # 확장자 → mime
                _ext = _os.path.splitext(reference_image_path)[1].lower()
                if _ext in ('.png',):
                    ref_mime = 'image/png'
                elif _ext in ('.webp',):
                    ref_mime = 'image/webp'
                else:
                    ref_mime = 'image/jpeg'
                use_vision = True
        except Exception:
            ref_bytes = None
            use_vision = False

    # [v7.10.0] vision 모드: 후보 productImage 들도 같이 다운받아 첨부.
    # 너무 많이 받으면 토큰 폭발 → 상위 6개까지만. 다운로드 실패하면 그 후보는 텍스트로만 표시.
    candidate_images = []  # [(idx, image_bytes, mime), ...]
    if use_vision:
        try:
            import requests as _req
            for i, p in enumerate(products[:6]):
                _url = (p.get('productImage') or '').strip()
                if not _url:
                    continue
                try:
                    _r = _req.get(_url, timeout=4)
                    if _r.status_code == 200 and _r.content:
                        # mime 추정
                        _ct = (_r.headers.get('Content-Type') or '').lower()
                        if 'png' in _ct:
                            _m = 'image/png'
                        elif 'webp' in _ct:
                            _m = 'image/webp'
                        else:
                            _m = 'image/jpeg'
                        candidate_images.append((i, _r.content, _m))
                except Exception:
                    continue
        except Exception:
            candidate_images = []
        # 후보 이미지가 하나도 못 받아지면 vision 효과 없음 → 텍스트 모드로 폴백
        if not candidate_images:
            use_vision = False

    # 상품 리스트 텍스트 - 1-based 번호로 (사용자 친화 + Gemini 1-base 선호)
    # vision 모드면 "이미지 첨부됨" 라벨도 표시
    _img_idx_set = {ci[0] for ci in candidate_images}
    products_text = '\n'.join(
        f"{i+1}. {p.get('productName', '')[:80]} - {p.get('productPrice', 0):,}원"
        + (' [로켓]' if p.get('isRocket') else '')
        + (' [이미지첨부]' if i in _img_idx_set else '')
        for i, p in enumerate(products[:10])
    )

    if use_vision:
        # [v7.10.0] vision 프롬프트 - 첨부 이미지 순서를 명시하고 시각 비교 강조
        vision_intro = f"""당신은 영상 내용 + 시각 비교로 쿠팡 상품과 매칭하는 어시스턴트입니다.

[첨부 이미지 순서]
- 첫 번째 이미지: **영상에서 출연자가 추천한 실제 상품의 모습** (또는 사용자가 직접 올린 상품 사진)
- 그 다음 이미지들: **쿠팡 후보 N번 상품 썸네일** (텍스트 리스트의 [이미지첨부] 표시된 후보들, 번호 순서 그대로)

⚠️ **시각 비교가 가장 중요한 판단 기준** — 첫 번째 이미지의 상품과 후보 썸네일을 직접 대조하세요.
- 같은 모델·디자인·색상이면 정답 후보
- 비슷한 카테고리지만 명백히 다른 모델/형태/브랜드 로고면 매칭 X
- 호환 액세서리·필터·교체부품·짝퉁이 결과에 섞여있을 수 있음 — 시각으로 걸러내세요

"""
    else:
        vision_intro = "당신은 영상 내용을 분석해 쿠팡 상품과 매칭하는 어시스턴트입니다.\n\n"

    prompt = f"""{vision_intro}[영상에서 추천된 상품]
- 상품명: {product_name or '(텍스트 정보 없음 — 이미지 기준 판단)'}
- 브랜드: {brand or '(미상)'}
- 영상 맥락: {context[:400]}

[쿠팡 검색 결과 (1~{min(len(products), 10)}번 후보)]
{products_text}

[질문]
영상에서 출연자가 보여주고 추천한 상품 (또는 첫 번째 이미지의 상품) 과 **가장 일치하는 후보 번호**를 고르세요.

판단 기준 (우선순위):
1. **시각 일치** (이미지 첨부된 경우) — 첫 이미지 ↔ 후보 썸네일 외형 대조
2. **브랜드 일치** — 브랜드가 다르면 절대 매칭 X (호환부품/짝퉁만 잡힌 경우 제외)
3. 상품 카테고리 일치 (청바지/청소기/조끼 등)
4. 핵심 변형(모델명, 사이즈, 색상, 핏)이 일치하면 우선
5. 가격대가 영상 맥락(고가 브랜드/저가 등)과 어긋나지 않음

[v7.10.0] 응답 정책 — 침묵 금지, 단 확신도(confidence)는 솔직하게:
- 확실히 같은 상품: best_index 채우고 confidence="high"
- 같은 브랜드/카테고리 안에서 가장 비슷한 게 있지만 모델 100% 일치는 아님:
    best_index 채우고 confidence="medium" (예: 영상=로데오 진스, 후보=같은 브랜드의 다른 진스만 있을 때 가장 가까운 진스 픽)
- 같은 브랜드 / 비슷한 카테고리 후보가 아예 없음 (다른 브랜드/짝퉁/호환부품만):
    best_index=null, confidence="low", no_match=true

⚠️ confidence="medium" 은 "정확히 같은 상품은 못 찾았지만 후보들 중 영상 상품과 같은 브랜드·카테고리 면에서 가장 가까운 거" 의미입니다.
완전히 다른 브랜드/카테고리만 있을 때까지 medium 으로 픽하면 안 됨 (그건 low + no_match=true).
호환 부품·교체 필터·교체 부속·짝퉁만 있는 경우는 항상 low + no_match=true.

[출력 — 마크다운/코드펜스 없이 순수 JSON]
{{
    "best_index": 5,
    "confidence": "medium",
    "reasoning": "정확히 동일 모델은 없지만 같은 글로니 브랜드의 데님 카테고리 중 영상 핏(부츠컷/로우라이즈)과 가장 가까운 후보. 다만 상품명에 'RODEO JEANS' 라 영상 모델과 약간 차이 가능.",
    "no_match": false
}}
또는 같은 브랜드/카테고리 후보가 전혀 없으면:
{{
    "best_index": null,
    "confidence": "low",
    "reasoning": "글로니 브랜드 진스가 아예 없고 다른 브랜드만 잡힘",
    "no_match": true
}}
"""

    try:
        client = genai.Client(api_key=gemini_api_key)
        # [v7.10.0] vision 모드면 contents 에 이미지 Parts 첨부.
        # 순서: [첫 이미지=레퍼런스, 후보 이미지들..., 프롬프트 텍스트]
        if use_vision:
            _parts = [types.Part.from_bytes(data=ref_bytes, mime_type=ref_mime)]
            for _idx, _bytes, _mime in candidate_images:
                _parts.append(types.Part.from_bytes(data=_bytes, mime_type=_mime))
            _parts.append(prompt)
            contents = _parts
        else:
            contents = [prompt]
        response = client.models.generate_content(
            model=model,
            contents=contents,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.1,
                max_output_tokens=512,
            ),
        )
        text = getattr(response, 'text', None)
        if not text:
            return {'best_index': None, 'reasoning': 'Gemini 빈 응답', 'no_match': False,
                    'used_vision': use_vision, 'confidence': 'low'}
        parsed = _json.loads(text)
        no_match = bool(parsed.get('no_match', False))
        idx_1based = parsed.get('best_index')
        # [v7.10.0] confidence 정규화 (high/medium/low 만 허용, 그 외는 medium 으로)
        _conf_raw = str(parsed.get('confidence', '') or '').strip().lower()
        if _conf_raw in ('high', 'medium', 'low'):
            confidence = _conf_raw
        else:
            # 명시 없으면 best_index 유무로 추정
            confidence = 'medium' if (idx_1based is not None and not no_match) else 'low'

        if no_match or idx_1based is None:
            return {
                'best_index': None,
                'reasoning': str(parsed.get('reasoning', ''))[:200],
                'no_match': True,
                'used_vision': use_vision,
                'confidence': 'low',
            }
        try:
            idx_0based = int(idx_1based) - 1
        except (TypeError, ValueError):
            return {'best_index': None, 'reasoning': '인덱스 파싱 실패', 'no_match': False,
                    'used_vision': use_vision, 'confidence': 'low'}
        if not (0 <= idx_0based < len(products)):
            return {'best_index': None, 'reasoning': '인덱스 범위 밖', 'no_match': False,
                    'used_vision': use_vision, 'confidence': 'low'}
        return {
            'best_index': idx_0based,
            'reasoning': str(parsed.get('reasoning', ''))[:200],
            'no_match': False,
            'used_vision': use_vision,
            'confidence': confidence,
        }
    except Exception as e:
        return {'best_index': None, 'reasoning': f'Gemini rerank 오류: {str(e)[:100]}',
                'no_match': False, 'used_vision': use_vision, 'confidence': 'low'}


def canonicalize_product_name(gemini_api_key: str, product_name: str, brand: str = '',
                                reference_image_path: str = '',
                                model: str = 'gemini-2.5-flash') -> dict:
    """[v7.10.0] Pass 1 의 product_name 을 Gemini + google_search grounding 으로 정식 모델명/검색어로 보정.

    Why: Pass 1 이 영상에서 "다이슨 V15" 라고만 들었어도 쿠팡 셀러는 "Dyson V15 Detect Absolute SV22 무선청소기"
         식으로 등록함. 텍스트 매칭에서 1번 후보가 호환부품/액세서리로 잡히는 사고 방지.
         Gemini 가 google_search tool 로 직접 인터넷에서 정식 모델명을 찾아 canonical 검색어 후보를 만들어줌.
         reference_image_path (영상 키프레임 또는 사용자 업로드 이미지) 가 있으면 시각 정보까지 활용.

    Args:
        gemini_api_key: Gemini API 키 (사용자 BYOK)
        product_name: Pass 1 이 추출한 상품명
        brand: Pass 1 이 추출한 브랜드명 (옵션)
        reference_image_path: 영상 키프레임 또는 사용자 업로드 이미지 (옵션)
        model: gemini 모델명. 기본 flash (grounding 지원 + 빠름).
    Returns:
        {
            'success': bool,
            'canonical_name': str (정식 상품명, 가장 specific),
            'queries': [str, ...] (쿠팡 검색어 후보 2~4개, specific → general 순서),
            'brand_canonical': str (브랜드 정식 표기, 영/한),
            'reasoning': str (디버그용),
            'error': str (실패 시),
        }
    """
    if not gemini_api_key:
        return {'success': False, 'error': 'Gemini API 키 없음', 'canonical_name': '',
                'queries': [], 'brand_canonical': brand, 'reasoning': ''}
    if not product_name and not reference_image_path:
        return {'success': False, 'error': '상품명/이미지 둘 다 비어있음', 'canonical_name': '',
                'queries': [], 'brand_canonical': brand, 'reasoning': ''}

    try:
        from google import genai
        from google.genai import types
        import json as _json
        import os as _os
        import re as _re
    except ImportError:
        return {'success': False, 'error': 'google-genai SDK 없음', 'canonical_name': '',
                'queries': [], 'brand_canonical': brand, 'reasoning': ''}

    # 레퍼런스 이미지 로딩 (옵션)
    ref_bytes = None
    ref_mime = 'image/jpeg'
    if reference_image_path:
        try:
            if _os.path.exists(reference_image_path) and _os.path.getsize(reference_image_path) > 0:
                with open(reference_image_path, 'rb') as _rf:
                    ref_bytes = _rf.read()
                _ext = _os.path.splitext(reference_image_path)[1].lower()
                if _ext == '.png':
                    ref_mime = 'image/png'
                elif _ext == '.webp':
                    ref_mime = 'image/webp'
        except Exception:
            ref_bytes = None

    prompt = f"""당신은 한국 쇼핑 검색 전문가입니다. 아래 정보로 쿠팡(Coupang)에서 가장 잘 잡힐 정식 상품명·검색어를 찾아주세요.

[입력 정보]
- 상품명 (영상에서 들린 표현): {product_name or '(텍스트 없음 — 첨부 이미지로 식별)'}
- 브랜드: {brand or '(미상)'}
{'- 첨부 이미지: 위 정보의 실제 상품 사진 (외형 / 모델명 시각 식별 가능)' if ref_bytes else ''}

[당신이 할 일]
1. **google_search 도구를 사용해** 이 상품의 정식 모델명/풀네임을 인터넷에서 직접 검색해 확인하세요.
   - 예: "다이슨 V15" → 검색해서 "Dyson V15 Detect Absolute / SV22" 같은 정식 모델명 확인
   - 예: "글로니 청바지" → 검색해서 "GLONNIE 글로니 더 로데오 와이드 데님" 확인
2. 그 정보로 **쿠팡에서 가장 잘 잡힐 검색어 후보 2~4개**를 만드세요.
   - 1순위: 가장 specific (브랜드 + 정식 모델명/시리즈)
   - 2순위: 중간 (브랜드 + 핵심 키워드)
   - 3~4순위: 일반 (브랜드 + 카테고리 / 한국어/영어 표기 변형)
3. 모델 번호(V15, S24 Ultra, SV22 등) 가 있으면 1순위에 반드시 포함.
4. 각 query 길이는 4~7어절. 너무 길면 쿠팡 매칭 떨어짐.

[출력 — 마크다운/코드펜스 없이 순수 JSON, 다른 키 추가 금지]
{{
    "canonical_name": "Dyson V15 Detect Absolute 무선청소기",
    "brand_canonical": "Dyson 다이슨",
    "queries": [
        "다이슨 V15 디텍트 앱솔루트 SV22",
        "다이슨 V15 디텍트 무선청소기",
        "Dyson V15 정품",
        "다이슨 무선청소기"
    ],
    "reasoning": "구글 검색 결과 정식 모델명은 V15 Detect Absolute / SV22. 쿠팡 셀러는 보통 '다이슨 V15 디텍트' 표기."
}}

⚠️ 만약 검색해도 정확한 상품을 특정 못하면 입력 그대로 사용:
{{
    "canonical_name": "{product_name}",
    "brand_canonical": "{brand}",
    "queries": ["{product_name}"],
    "reasoning": "정식 모델명 특정 불가 — 입력 그대로 사용"
}}
"""

    try:
        client = genai.Client(api_key=gemini_api_key)

        # [v7.10.0] google_search tool 활성화. SDK 버전에 따라 GoogleSearch / GoogleSearchRetrieval 둘 다 시도.
        tools_obj = None
        try:
            tools_obj = [types.Tool(google_search=types.GoogleSearch())]
        except Exception:
            try:
                tools_obj = [types.Tool(google_search_retrieval=types.GoogleSearchRetrieval())]
            except Exception:
                tools_obj = None  # grounding 없이 진행 (정확도 떨어지지만 동작은 함)

        # 이미지 첨부 시 contents 에 Part 같이 넣기
        if ref_bytes:
            contents = [types.Part.from_bytes(data=ref_bytes, mime_type=ref_mime), prompt]
        else:
            contents = [prompt]

        # ⚠️ google_search tool 사용 시 response_mime_type=application/json 동시 사용 불가 (Gemini API 제약).
        # → JSON 강제 안 하고 텍스트 응답에서 JSON 블록 추출.
        config_kwargs = dict(temperature=0.1, max_output_tokens=1024)
        if tools_obj:
            config_kwargs['tools'] = tools_obj
        else:
            # grounding 없으면 mime_type JSON 강제 가능
            config_kwargs['response_mime_type'] = 'application/json'

        response = client.models.generate_content(
            model=model,
            contents=contents,
            config=types.GenerateContentConfig(**config_kwargs),
        )
        text = (getattr(response, 'text', None) or '').strip()
        if not text:
            return {'success': False, 'error': 'Gemini 빈 응답', 'canonical_name': product_name,
                    'queries': [product_name] if product_name else [], 'brand_canonical': brand, 'reasoning': ''}

        # 텍스트에서 JSON 블록 추출 (grounding 응답은 마크다운 펜스 자주 있음)
        _t = text
        _m = _re.search(r'\{[\s\S]*\}', _t)
        if _m:
            _t = _m.group(0)
        try:
            parsed = _json.loads(_t)
        except Exception as _je:
            return {'success': False, 'error': f'JSON 파싱 실패: {_je}', 'canonical_name': product_name,
                    'queries': [product_name] if product_name else [], 'brand_canonical': brand,
                    'reasoning': text[:200]}

        canonical = str(parsed.get('canonical_name', '') or '').strip() or product_name
        brand_can = str(parsed.get('brand_canonical', '') or '').strip() or brand
        raw_queries = parsed.get('queries') or []
        if not isinstance(raw_queries, list):
            raw_queries = []
        queries = []
        seen = set()
        for q in raw_queries[:6]:
            q = str(q or '').strip()
            if q and q.lower() not in seen:
                queries.append(q)
                seen.add(q.lower())
        if not queries and canonical:
            queries = [canonical]
        return {
            'success': True,
            'canonical_name': canonical,
            'brand_canonical': brand_can,
            'queries': queries,
            'reasoning': str(parsed.get('reasoning', ''))[:300],
        }
    except Exception as e:
        return {'success': False, 'error': f'canonicalize 오류: {str(e)[:150]}',
                'canonical_name': product_name,
                'queries': [product_name] if product_name else [],
                'brand_canonical': brand, 'reasoning': ''}


def identify_product_from_image(gemini_api_key: str, image_path: str,
                                  hint_text: str = '',
                                  model: str = 'gemini-2.5-flash') -> dict:
    """[v7.10.0] 사용자 업로드 이미지 → Gemini Vision + google_search grounding 으로 상품 식별.

    Why: 영상 오디오에 상품 언급이 없는 경우 (배경 음악만, 무성 영상, 상품 잠깐 노출 등)
         현재 시스템은 product_name 추출 0개 → 쿠팡 검색 자체가 안 됨.
         사용자가 영상 안의 상품 이미지를 직접 업로드하면 그걸로 상품을 식별 + canonical 검색어까지 만들어 쿠팡 검색까지 연결.

    Args:
        gemini_api_key: Gemini API 키
        image_path: 사용자 업로드 이미지 로컬 path
        hint_text: 추가 힌트 (옵션, 영상 카테고리/제목 등)
        model: gemini 모델
    Returns:
        {
            'success': bool,
            'product_name': str (정식 상품명),
            'brand': str,
            'queries': [str, ...] (쿠팡 검색어 후보),
            'reasoning': str,
            'error': str (실패 시),
        }
    """
    if not gemini_api_key:
        return {'success': False, 'error': 'Gemini API 키 없음', 'product_name': '',
                'brand': '', 'queries': [], 'reasoning': ''}
    if not image_path:
        return {'success': False, 'error': '이미지 path 없음', 'product_name': '',
                'brand': '', 'queries': [], 'reasoning': ''}

    try:
        from google import genai
        from google.genai import types
        import json as _json
        import os as _os
        import re as _re
    except ImportError:
        return {'success': False, 'error': 'google-genai SDK 없음', 'product_name': '',
                'brand': '', 'queries': [], 'reasoning': ''}

    try:
        if not _os.path.exists(image_path) or _os.path.getsize(image_path) <= 0:
            return {'success': False, 'error': '이미지 파일 없음/비어있음', 'product_name': '',
                    'brand': '', 'queries': [], 'reasoning': ''}
        with open(image_path, 'rb') as _rf:
            img_bytes = _rf.read()
        _ext = _os.path.splitext(image_path)[1].lower()
        if _ext == '.png':
            img_mime = 'image/png'
        elif _ext == '.webp':
            img_mime = 'image/webp'
        else:
            img_mime = 'image/jpeg'
    except Exception as e:
        return {'success': False, 'error': f'이미지 로딩 실패: {e}', 'product_name': '',
                'brand': '', 'queries': [], 'reasoning': ''}

    prompt = f"""당신은 한국 쇼핑 검색 전문가입니다. 첨부된 이미지의 상품을 식별하고, 쿠팡(Coupang)에서 잘 잡힐 검색어를 만들어주세요.

[추가 힌트]
{hint_text or '(없음)'}

[당신이 할 일]
1. 이미지에서 상품의 **브랜드 / 모델명 / 카테고리**를 식별하세요.
   - 로고, 라벨, 제품 디자인, 패키지 텍스트 등 시각 단서 모두 활용
2. **google_search 도구로 인터넷 검색**해 정식 모델명/풀네임을 확인하세요.
   - 예: "다이슨 무선청소기 보라색" 식별 → 검색 → "Dyson V15 Detect Absolute / SV22"
3. 그 정보로 **쿠팡 검색어 후보 2~4개**를 만드세요.
   - 1순위: 가장 specific (브랜드 + 정식 모델명)
   - 2순위: 중간 (브랜드 + 핵심 키워드)
   - 3~4순위: 일반 (브랜드 + 카테고리, 한국어/영어 표기 변형)
4. 모델 번호(V15, S24 Ultra 등) 가 보이면 1순위에 반드시 포함.
5. 각 query 4~7어절.

[출력 — 마크다운/코드펜스 없이 순수 JSON, 다른 키 추가 금지]
{{
    "product_name": "Dyson V15 Detect Absolute 무선청소기",
    "brand": "Dyson 다이슨",
    "queries": [
        "다이슨 V15 디텍트 앱솔루트 SV22",
        "다이슨 V15 디텍트 무선청소기",
        "Dyson V15 정품",
        "다이슨 무선청소기"
    ],
    "reasoning": "이미지 = 다이슨 V15 시리즈 무선청소기 (보라색 트리거 + 앱솔루트 모델 형태). 검색 결과 정식명 Dyson V15 Detect Absolute SV22."
}}

⚠️ 이미지가 상품이 아니거나 식별 불가하면:
{{
    "product_name": "",
    "brand": "",
    "queries": [],
    "reasoning": "이미지에서 식별 가능한 상품 없음 (인물/풍경/모호 등)"
}}
"""

    try:
        client = genai.Client(api_key=gemini_api_key)

        tools_obj = None
        try:
            tools_obj = [types.Tool(google_search=types.GoogleSearch())]
        except Exception:
            try:
                tools_obj = [types.Tool(google_search_retrieval=types.GoogleSearchRetrieval())]
            except Exception:
                tools_obj = None

        contents = [types.Part.from_bytes(data=img_bytes, mime_type=img_mime), prompt]

        config_kwargs = dict(temperature=0.1, max_output_tokens=1024)
        if tools_obj:
            config_kwargs['tools'] = tools_obj
        else:
            config_kwargs['response_mime_type'] = 'application/json'

        response = client.models.generate_content(
            model=model,
            contents=contents,
            config=types.GenerateContentConfig(**config_kwargs),
        )
        text = (getattr(response, 'text', None) or '').strip()
        if not text:
            return {'success': False, 'error': 'Gemini 빈 응답', 'product_name': '',
                    'brand': '', 'queries': [], 'reasoning': ''}

        _t = text
        _m = _re.search(r'\{[\s\S]*\}', _t)
        if _m:
            _t = _m.group(0)
        try:
            parsed = _json.loads(_t)
        except Exception as _je:
            return {'success': False, 'error': f'JSON 파싱 실패: {_je}', 'product_name': '',
                    'brand': '', 'queries': [], 'reasoning': text[:200]}

        product_name = str(parsed.get('product_name', '') or '').strip()
        brand = str(parsed.get('brand', '') or '').strip()
        raw_queries = parsed.get('queries') or []
        if not isinstance(raw_queries, list):
            raw_queries = []
        queries = []
        seen = set()
        for q in raw_queries[:6]:
            q = str(q or '').strip()
            if q and q.lower() not in seen:
                queries.append(q)
                seen.add(q.lower())
        if not (product_name or queries):
            return {'success': False, 'error': '이미지에서 상품 식별 실패',
                    'product_name': '', 'brand': '', 'queries': [],
                    'reasoning': str(parsed.get('reasoning', ''))[:300]}
        return {
            'success': True,
            'product_name': product_name,
            'brand': brand,
            'queries': queries,
            'reasoning': str(parsed.get('reasoning', ''))[:300],
        }
    except Exception as e:
        return {'success': False, 'error': f'identify 오류: {str(e)[:150]}',
                'product_name': '', 'brand': '', 'queries': [], 'reasoning': ''}


def search_with_fallback(access_key: str, secret_key: str, keyword: str,
                         limit: int = 5, min_results: int = 3, timeout: int = 10) -> dict:
    """[v4.7.2] 자동 키워드 일반화 fallback.

    Gemini 가 너무 구체적인 상품명을 주면 (예: "다이슨 V15 디텍트 앱솔루트 익스트라 LCD 디스플레이")
    한 번에 검색 결과 0개일 수 있음. 마지막 단어부터 하나씩 떼면서 재시도.

    Args:
        keyword: 초기 검색어 (공백 구분)
        min_results: 이 개수 이상 나오면 거기서 멈추고 결과 반환
    Returns:
        {'success': bool, 'products': [...], 'error': str, 'tried_keyword': str}
    """
    keyword = (keyword or '').strip()
    if not keyword:
        return {'success': False, 'error': '키워드가 비어있습니다.', 'products': [], 'tried_keyword': ''}

    parts = keyword.split()
    last_result = None
    while parts:
        current = ' '.join(parts)
        result = search_products(access_key, secret_key, current, limit=limit, timeout=timeout)
        last_result = dict(result)
        last_result['tried_keyword'] = current
        if result.get('success') and len(result.get('products') or []) >= min_results:
            return last_result  # 충분한 결과 → 거기서 멈춤
        # API 자체 오류(키 무효 등)면 fallback 의미 없음 — 즉시 반환
        if not result.get('success'):
            err = (result.get('error') or '').lower()
            if any(s in err for s in ['키', '시간 초과', '거부', '오류', '비어']):
                return last_result
        # 결과 부족 → 마지막 단어 하나 떼고 재시도
        parts.pop()

    if last_result is None:
        return {'success': False, 'error': '검색 실패', 'products': [], 'tried_keyword': keyword}
    return last_result
