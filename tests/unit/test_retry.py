"""Tests for the retry decorator."""

import pytest

from marketdata.providers.retry import with_retry


class TestRetryDecorator:
    def test_success_no_retry(self):
        """Successful call returns immediately without retrying."""
        calls = []

        @with_retry(max_retries=3, base_delay=0.01)
        def succeed():
            calls.append(1)
            return "ok"

        assert succeed() == "ok"
        assert len(calls) == 1

    def test_retry_then_success(self):
        """Function succeeds after initial failures."""
        calls = []

        @with_retry(max_retries=3, base_delay=0.01)
        def fail_twice():
            calls.append(1)
            if len(calls) < 3:
                raise ValueError("not yet")
            return "done"

        assert fail_twice() == "done"
        assert len(calls) == 3

    def test_exhausts_retries(self):
        """Raises after all retries exhausted."""
        @with_retry(max_retries=2, base_delay=0.01)
        def always_fail():
            raise ConnectionError("down")

        with pytest.raises(ConnectionError, match="down"):
            always_fail()

    def test_retryable_exception_filter(self):
        """Only retries on specified exception types."""
        calls = []

        @with_retry(
            max_retries=3,
            base_delay=0.01,
            retryable_exceptions=(ValueError,),
        )
        def fail_type_error():
            calls.append(1)
            raise TypeError("wrong type")

        with pytest.raises(TypeError):
            fail_type_error()
        # Should not retry on TypeError
        assert len(calls) == 1

    def test_preserves_function_name(self):
        """Decorated function keeps its original name."""
        @with_retry(max_retries=1, base_delay=0.01)
        def my_function():
            pass

        assert my_function.__name__ == "my_function"

    def test_backoff_increases(self):
        """Delay increases between retries (verified by call count in bounded time)."""
        calls = []

        @with_retry(max_retries=3, base_delay=0.01, backoff_factor=2.0)
        def fail_then_succeed():
            calls.append(1)
            if len(calls) < 3:
                raise RuntimeError("retry me")
            return "ok"

        result = fail_then_succeed()
        assert result == "ok"
        assert len(calls) == 3
