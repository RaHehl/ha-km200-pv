"""Errors raised by the library."""


class Km200Error(Exception):
    """Base class for all errors of this library."""


class Km200ConnectionError(Km200Error):
    """The gateway did not answer or reported a temporary failure."""


class Km200ResponseError(Km200Error):
    """The gateway answered with something unexpected."""


class Km200DecryptionError(Km200ResponseError):
    """The answer cannot be decrypted."""


class Km200AuthenticationError(Km200Error):
    """The gateway does not accept the key."""


class Km200PairingRefusedError(Km200Error):
    """The gateway refused to pair: slot taken or wrong device password."""


class UnsupportedHeatPumpError(Km200Error):
    """The heat pump may expect a release in another form."""
