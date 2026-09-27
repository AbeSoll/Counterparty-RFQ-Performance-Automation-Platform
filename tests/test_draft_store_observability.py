"""Test ParseDraftStore eviction, expiration, and observability metrics (BCK-13)."""
import logging
from rfq_platform.application.drafts import ParseDraftStore


def test_draft_store_stats_and_eviction(caplog):
    simulated_time = 1000.0

    def clock():
        return simulated_time

    store = ParseDraftStore(ttl_seconds=60, max_entries=2, clock=clock)

    assert store.stats() == {
        "active_entries": 0,
        "max_entries": 2,
        "ttl_seconds": 60,
        "total_expired": 0,
        "total_evicted": 0,
    }

    # Add 2 items
    k1 = store.put({"data": "item1"})
    k2 = store.put({"data": "item2"})

    assert store.stats()["active_entries"] == 2

    # Adding a 3rd item forces LRU eviction of k1 (since max_entries=2)
    with caplog.at_level(logging.INFO):
        k3 = store.put({"data": "item3"})

    stats = store.stats()
    assert stats["active_entries"] == 2
    assert stats["total_evicted"] == 1
    assert store.get(k1) is None
    assert store.get(k2)["data"] == "item2"
    assert store.get(k3)["data"] == "item3"
    assert "Evicted LRU draft" in caplog.text

    # Fast forward past TTL (60s)
    simulated_time += 120.0
    with caplog.at_level(logging.DEBUG):
        expired_get = store.get(k2)

    assert expired_get is None
    stats_after_expiry = store.stats()
    assert stats_after_expiry["active_entries"] == 0
    assert stats_after_expiry["total_expired"] >= 1
