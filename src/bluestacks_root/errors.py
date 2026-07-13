class BlueStacksRootError(RuntimeError):
    """A checked failure that is safe to present to the user."""


class DiscoveryError(BlueStacksRootError):
    """BlueStacks paths or instances could not be resolved safely."""


class ValidationError(BlueStacksRootError):
    """An input or on-disk structure failed validation."""


class CommandError(BlueStacksRootError):
    """An external command failed."""
