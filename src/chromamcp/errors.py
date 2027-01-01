"""Error hierarchy for ChromaMCP.

Every expected failure is a named exception, so a caller can tell *why* a request
failed and act on it.  A refused format, a malformed file and an unresolvable
channel are distinct, actionable conditions — never a silently degraded number
(see [format refusals](../../AGENTS.md#4-formats)).

The names describe what was observed, not a conclusion: a refused file is
*refused* — the reader states no verdict on it.
"""

from __future__ import annotations

__all__ = [
    "ChannelResolutionError",
    "ChromamcpError",
    "CriteriaError",
    "DependencyUnavailableError",
    "InaccessiblePathError",
    "MalformedFileError",
    "MetricInputError",
    "PathEscapeError",
    "PeakGeometryError",
    "ReferenceError",
    "ResourceLimitError",
    "SequenceError",
    "SourceChangedError",
    "TrendError",
    "UnsupportedFormatError",
]


class ChromamcpError(Exception):
    """Base class for all expected ChromaMCP errors."""


class InaccessiblePathError(ChromamcpError):
    """Raised when a path cannot be read: missing, not a regular file, or no access."""


class UnsupportedFormatError(ChromamcpError):
    """Raised when a file's format is recognised but not supported (mzML only)."""


class MalformedFileError(ChromamcpError):
    """Raised when a file is opened but does not parse as valid mzML."""


class SourceChangedError(ChromamcpError):
    """Raised when a file changes between being opened and being measured.

    No evidence is issued for an input whose identity cannot be tied to the bytes
    that were parsed.
    """


class MetricInputError(ChromamcpError):
    """Raised when a metric's inputs are undefined: negative width, zero t0, etc."""


class PeakGeometryError(ChromamcpError):
    """Raised when peak geometry is undefined: bad trace, or a width not bracketed."""


class ChannelResolutionError(ChromamcpError):
    """Raised when a requested chromatogram channel cannot be resolved unambiguously."""


class CriteriaError(ChromamcpError):
    """Raised when a criteria file cannot be parsed or violates the §6 contract."""


class DependencyUnavailableError(ChromamcpError):
    """Raised when an optional compatibility backend or decoder is unavailable."""


class ResourceLimitError(ChromamcpError):
    """Raised when a source or extraction exceeds a configured resource limit."""


class SequenceError(ChromamcpError):
    """Raised when a sequence definition or sequence evaluation is invalid."""


class TrendError(ChromamcpError):
    """Raised when a trend definition or longitudinal evaluation is invalid."""


class ReferenceError(ChromamcpError):
    """Raised when a server-side handle is unknown, or the store is full (W8)."""


class PathEscapeError(ChromamcpError):
    """Raised when a path resolves outside the allowed root (W8.2)."""
