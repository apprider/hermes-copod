try:
    from .hermes_copod_plugin.plugin import compute_backoff, register
except ImportError:
    from hermes_copod_plugin.plugin import compute_backoff, register

__all__ = ["register", "compute_backoff"]
