"""Domain errors raised by the store layer."""


class StoreError(Exception):
    """Base class for store errors."""


class OrderNotFound(StoreError):  # noqa: N818 - name fixed by the public API
    pass


class ProductNotFound(StoreError):  # noqa: N818
    pass


class ActionNotAllowed(StoreError):  # noqa: N818
    """The order's current state or the request forbids this action."""
