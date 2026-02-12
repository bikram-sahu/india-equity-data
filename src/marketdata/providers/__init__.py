"""Data providers for market data fetching.

Usage:
    from marketdata.providers import provider_factory
    provider = provider_factory("yahoo")
"""

from marketdata.providers.base import AbstractDataProvider

_PROVIDER_REGISTRY: dict[str, type[AbstractDataProvider]] = {}


def _register_defaults():
    """Lazily register built-in providers to avoid import-time side effects."""
    if _PROVIDER_REGISTRY:
        return
    from marketdata.providers.composite import CompositeProvider
    from marketdata.providers.jugaad import JugaadDataProvider
    from marketdata.providers.nse import NSEDirectProvider
    from marketdata.providers.yahoo import YahooFinanceProvider

    _PROVIDER_REGISTRY["yahoo"] = YahooFinanceProvider
    _PROVIDER_REGISTRY["nse"] = NSEDirectProvider
    _PROVIDER_REGISTRY["jugaad"] = JugaadDataProvider
    _PROVIDER_REGISTRY["composite"] = CompositeProvider


def provider_factory(name: str, **kwargs) -> AbstractDataProvider:
    """Create a data provider by name.

    Args:
        name: One of 'yahoo', 'nse', 'jugaad', 'composite'.
        **kwargs: Forwarded to the provider constructor.
    """
    _register_defaults()
    cls = _PROVIDER_REGISTRY.get(name)
    if cls is None:
        raise ValueError(
            f"Unknown provider '{name}'. "
            f"Available: {list(_PROVIDER_REGISTRY.keys())}"
        )
    return cls(**kwargs)


__all__ = ["AbstractDataProvider", "provider_factory"]
