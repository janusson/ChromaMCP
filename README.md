# ChromaMCP

> **Default-branch status: specification only.** The default branch contains no
> implementation. An initial M1 implementation candidate is under
> [draft review in PR #1](https://github.com/janusson/ChromaMCP/pull/1); it has not
> been released.

An MCP server intended to give AI clients chromatographic domain tools — so that a
question about a method, a system, or a procedure resolves against a named clause rather
than a plausible-sounding paragraph.

## Intended scope

| Area | Governing documents |
| --- | --- |
| System suitability | USP `<621>` |
| Analytical instrument qualification | USP `<1058>` |
| Analytical procedure validation | ICH Q2(R2) |
| Analytical procedure development and lifecycle | ICH Q14 |

## What it is not

- Not an instrument control layer.
- Not a validated system, and no claim of fitness for a regulated decision.
- Not a substitute for a qualified person's judgement, the laboratory's own SOPs, or
  the current text of the standards it references.

Regulatory interpretation depends on the controlled copy of the text and on a qualified
reviewer. Tooling can make the reasoning traceable; it cannot make the decision.

## Status

The draft M1 candidate describes mzML chromatogram ingestion, system-suitability
metrics with recorded formula sources, result provenance, and a stdio MCP interface.
These are proposed capabilities under review, not released or independently
validated software. Follow the draft pull request for the implementation scope and
qualification evidence. Nothing on the default branch should be depended on as an
executable tool.

## Licence

MIT — see [LICENSE](LICENSE).
