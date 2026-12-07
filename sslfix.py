# -*- coding: utf-8 -*-
"""
OS 인증서 저장소로 SSL 검증 (import만 하면 적용).

이 PC는 AVG 안티바이러스가 모든 HTTPS를 자체 루트 인증서로 가로채므로
certifi 번들만 신뢰하는 requests/urllib은 전 도메인에서
CERTIFICATE_VERIFY_FAILED가 난다 (2026-08-14 실측).
truststore는 Windows 인증서 저장소를 쓰므로 AVG 루트를 신뢰한다.
GitHub Actions(ubuntu)에서도 무해하게 동작한다.
"""
import os
import re
import urllib.parse

try:
    import truststore
    truststore.inject_into_ssl()
except ImportError:
    pass


def redact_secrets(msg, *extra_keys) -> str:
    """요청 예외·로그 문자열에서 원문 및 URL 인코딩된 인증키를 마스킹한다."""
    text = str(msg)
    text = re.sub(r"(?i)\b(authKey|serviceKey)=[^\s&'\"<>)]*", r"\1=***", text)
    text = re.sub(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]+", r"\1***", text)
    candidates = []
    for raw in (*extra_keys, os.environ.get("KMA_AUTH_KEY"), os.environ.get("KMA_INSTITUTION_AUTH_KEY")):
        if not raw:
            continue
        for val in (str(raw), str(raw).strip().strip("\"'").strip()):
            if val and val not in candidates:
                candidates.append(val)
    for key in sorted(candidates, key=len, reverse=True):
        for encoded in {urllib.parse.quote(key, safe=""), urllib.parse.quote_plus(key)}:
            if encoded and encoded != key:
                text = re.sub(re.escape(encoded), "***", text, flags=re.IGNORECASE)
        text = text.replace(key, "***")
    return text
