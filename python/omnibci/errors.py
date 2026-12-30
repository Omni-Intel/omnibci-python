"""Public exceptions shared by the core and all native extensions."""


class OmniBCIError(Exception):
    """Base class for device and backend errors."""


class BackendNotInstalledError(OmniBCIError):
    """The requested device driver is missing."""


class DeviceTimeoutError(OmniBCIError):
    """The device did not complete the operation within its time budget."""


class InvalidStateError(OmniBCIError):
    """The current device state disallows the operation."""


class ConfigurationError(OmniBCIError):
    """The device cannot apply the requested configuration."""


class ChannelLookupError(ConfigurationError):
    """A montage channel lookup failed."""


class ChannelNotFoundError(ChannelLookupError):
    """No channel matched the requested name or physical channel number."""


class AmbiguousChannelError(ChannelLookupError):
    """Multiple channels matched the requested name."""


class DisconnectedError(OmniBCIError):
    """The connection is closed or was lost."""


class BufferOverflowError(OmniBCIError):
    """A device or host queue overflowed."""


class TransportError(OmniBCIError):
    """The transport or acquisition worker failed."""
