"""Tests for the TokenBucketRateLimiter."""

import time

from marketdata.providers.rate_limiter import TokenBucketRateLimiter


class TestTokenBucketRateLimiter:
    def test_initial_burst(self):
        """Should be able to acquire 'burst' tokens immediately."""
        rl = TokenBucketRateLimiter(rate=1.0, burst=5)
        for _ in range(5):
            assert rl.acquire(timeout=0.01) is True

    def test_blocks_after_burst(self):
        """After burst tokens used, acquire should block or timeout."""
        rl = TokenBucketRateLimiter(rate=1.0, burst=2)
        assert rl.acquire(timeout=0.01) is True
        assert rl.acquire(timeout=0.01) is True
        # Third should timeout quickly since tokens are exhausted
        assert rl.acquire(timeout=0.05) is False

    def test_refill(self):
        """After waiting, tokens should be refilled."""
        rl = TokenBucketRateLimiter(rate=10.0, burst=1)
        assert rl.acquire(timeout=0.01) is True
        # Wait for refill at 10 tokens/sec -> ~0.1s for 1 token
        time.sleep(0.15)
        assert rl.acquire(timeout=0.01) is True

    def test_burst_cap(self):
        """Tokens never exceed burst limit even after long wait."""
        rl = TokenBucketRateLimiter(rate=0.1, burst=3)
        # Drain initial burst
        for _ in range(3):
            rl.acquire(timeout=0.01)
        # At rate=0.1, even after 0.1s wait only 0.01 tokens added (< 1)
        time.sleep(0.1)
        # Should not be able to acquire since not enough time for refill
        result = rl.acquire(timeout=0.05)
        assert result is False

    def test_high_rate(self):
        """High rate allows rapid acquisition."""
        rl = TokenBucketRateLimiter(rate=100.0, burst=10)
        start = time.monotonic()
        for _ in range(10):
            rl.acquire(timeout=1.0)
        elapsed = time.monotonic() - start
        # Should complete very quickly
        assert elapsed < 1.0

    def test_timeout_returns_false(self):
        """Timeout on empty bucket returns False."""
        rl = TokenBucketRateLimiter(rate=0.1, burst=1)
        rl.acquire(timeout=0.01)  # drain
        result = rl.acquire(timeout=0.05)
        assert result is False
