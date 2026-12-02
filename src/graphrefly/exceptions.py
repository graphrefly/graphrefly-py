"""Public exception classes for the Python facade."""


class GraphReflyError(Exception):
    """Base class for public Python facade errors."""


class GraphReflyRuntimeError(GraphReflyError, RuntimeError):
    """Runtime boundary failure from the graph kernel or the host facade."""


class GraphReflyValueError(GraphReflyError, ValueError):
    """Invalid public API value for this facade slice."""


class GraphReflyNoDataError(GraphReflyError, LookupError):
    """A node has no cached DATA value at the public Python boundary."""


class GraphReflyCheckpointError(GraphReflyValueError):
    """Checkpoint material is not restorable strict JSON."""


class GraphReflyRestoreError(GraphReflyRuntimeError):
    """A checkpoint restore failed honestly at the graph boundary."""


class CallbackError(GraphReflyError):
    """A Python callback failed outside a node function: the base of SubscriberCallbackError."""


class SubscriberCallbackError(CallbackError):
    """A subscribe/observe callback failed at the Python observer boundary."""

    def __init__(self, original: Exception) -> None:
        self.original = original
        super().__init__(str(original))
