from app.services.cache_service import RedisCacheService


def test_rag_cache_key_is_stable_sha256_and_versioned_namespace():
    svc = RedisCacheService(redis_url="redis://localhost:6379/0")

    key1 = svc.generate_rag_cache_key(
        prompt="What is BTC trend?",
        context='{"b":2,"a":1}',
        intent="market_analysis",
    )
    key2 = svc.generate_rag_cache_key(
        prompt="What is BTC trend?",
        context='{"b":2,"a":1}',
        intent="market_analysis",
    )

    assert key1.startswith("cache:v2:rag:")
    assert key2.startswith("cache:v2:rag:")
    # sha256 hex digest length
    assert len(key1.split(":")[-1]) == 64
    assert key1 == key2


def test_stable_serialize_sorts_keys():
    left = RedisCacheService._stable_serialize({"b": 2, "a": 1})
    right = RedisCacheService._stable_serialize({"a": 1, "b": 2})

    assert left == right


def test_market_cache_key_is_versioned_namespace():
    svc = RedisCacheService(redis_url="redis://localhost:6379/0")

    key = svc.generate_market_cache_key("btc/usdt", "1h")

    assert key == "cache:v2:market:BTC/USDT:1h"
