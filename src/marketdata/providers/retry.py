"""Retry decorator with exponential backoff for provider calls."""

import functools
import time
from typing import Tuple, Type

from marketdata.core.logging import get_logger

logger = get_logger("providers.retry")


def with_retry(
    max_retries: int = 3,
    base_delay: float = 1.0,
    max_delay: float = 60.0,
    backoff_factor: float = 2.0,
    retryable_exceptions: Tuple[Type[Exception], ...] = (Exception,),
):
    """Decorator: retry a function with exponential backoff.

    Args:
        max_retries: Total attempts (including the first).
        base_delay: Initial delay in seconds.
        max_delay: Cap for the delay.
        backoff_factor: Multiply delay by this after each failure.
        retryable_exceptions: Exception types that trigger a retry.
    """

    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            delay = base_delay
            last_exc = None
            for attempt in range(1, max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except retryable_exceptions as exc:
                    last_exc = exc
                    if attempt == max_retries:
                        logger.error(
                            "%s failed after %d attempts: %s",
                            func.__name__, max_retries, exc,
                        )
                        raise
                    logger.warning(
                        "%s attempt %d/%d failed: %s — retrying in %.1fs",
                        func.__name__, attempt, max_retries, exc, delay,
                    )
                    time.sleep(delay)
                    delay = min(delay * backoff_factor, max_delay)
            raise last_exc  # type: ignore[misc]

        return wrapper

    return decorator
