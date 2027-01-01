"""ChromaMCP — an MCP server for analytical chromatography, including LC-MS, GC-MS
and non-MS detector channels stored in mzML.

The package holds the mzML reader (``io``), the peak geometry (``geometry``), the
system-suitability panel (``metrics``), the criteria-file contract (``criteria``), the
provenance record (``provenance``), the sequence evaluation layer
(``sequence``), longitudinal QC (``trend``), the filesystem boundary
(``security``) and the stdio MCP surface (``server``).  The compute path is all of those except ``server``,
which is the one module that imports the ``mcp`` SDK.

The rules that bind this repository live in ``AGENTS.md`` at the repository root, and
behind it ``SOURCES.md`` and ``TOLERANCES.md``; the maintainer's private coordination
record (not distributed with this repository) holds the milestone briefs for the
implementer rules, and ``PLAN.md`` §3 for the claims this project must never make. An
uncited metric does not ship.
"""

__version__ = "0.0.1"

#: Version of the structured MCP evidence payload contract.
EVIDENCE_SCHEMA_VERSION = "1.0"

#: Largest integer exactly representable in float64 (JSON/IEEE-754 safe range).
MAX_EXACT_ACQUISITION_ORDER = 2**53 - 1

__all__ = ["EVIDENCE_SCHEMA_VERSION", "MAX_EXACT_ACQUISITION_ORDER", "__version__"]
