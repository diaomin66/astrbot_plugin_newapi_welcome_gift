"""Domain errors with explicit retry and ambiguity semantics."""


class GiftError(Exception):
    """Base plugin error."""


class ConfigError(GiftError):
    """Configuration is invalid."""


class SiteMismatchError(GiftError):
    """The configured site does not match the active initialized site."""


class NewApiError(GiftError):
    """Base New API client error."""


class NewApiRejectedError(NewApiError):
    """New API explicitly rejected a request."""


class NewApiAmbiguousError(NewApiError):
    """A mutating request may have reached New API but no result is known."""


class ClaimConflictError(GiftError):
    """A QQ account or New API user is already reserved."""


class GroupBaselineError(GiftError):
    """A configured QQ group member baseline could not be proven complete."""


class BackupError(GiftError):
    """A database backup could not be completed or verified."""


class SafetyLedgerError(GiftError):
    """The independent permanent claim-lock ledger is unavailable or inconsistent."""
