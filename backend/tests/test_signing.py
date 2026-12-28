import hashlib
import hmac

from backend.delta_client import (
    build_auth_headers,
    build_query_string,
    serialize_body,
    sign_request,
)
from backend.security import decrypt_secret, encrypt_secret, mask_api_key


def test_hmac_sha256_get_with_query_string():
    secret = "test_secret_123"
    method = "GET"
    ts = "1700000000"
    path = "/v2/orders"
    qs = build_query_string({"states": "open,pending", "product_id": 27})
    assert qs == "?product_id=27&states=open%2Cpending"

    expected = hmac.new(
        secret.encode("utf-8"),
        f"GET{ts}{path}{qs}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()

    actual = sign_request(secret, method, ts, path, query_string=qs, body="")
    assert actual == expected


def test_hmac_sha256_post_with_json_body():
    secret = "my_secret_key"
    body = serialize_body({"product_id": 27, "size": 1, "side": "buy"})
    assert body == '{"product_id":27,"size":1,"side":"buy"}'

    headers = build_auth_headers(
        api_key="my_key",
        api_secret=secret,
        method="POST",
        path="/v2/orders",
        query_string="",
        body=body,
        timestamp="1700000123",
    )

    assert headers["api-key"] == "my_key"
    assert headers["timestamp"] == "1700000123"
    assert "User-Agent" in headers and headers["User-Agent"]
    expected = hmac.new(
        secret.encode("utf-8"),
        f"POST1700000123/v2/orders{body}".encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    assert headers["signature"] == expected


def test_sign_adds_leading_slash_and_uppercases_method():
    a = sign_request("s", "get", "100", "v2/wallet/balances")
    b = sign_request("s", "GET", "100", "/v2/wallet/balances")
    assert a == b


def test_secret_encryption_roundtrip_and_masking():
    raw = "super_sensitive_delta_secret_987654"
    enc = encrypt_secret(raw)
    assert enc != raw
    assert raw not in enc
    assert decrypt_secret(enc) == raw

    masked = mask_api_key("abcd1234567890wxyz")
    assert masked.startswith("abcd")
    assert masked.endswith("wxyz")
    assert "1234567890" not in masked
