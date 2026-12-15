# Instructions for Claude Code sessions

Architecture, schema, conventions, and status live in `docs/architecture.md`, imported here so
every session starts with it:

@docs/architecture.md

## Working rules

- Work one phase at a time and stop for review between phases.
- Keep `docs/architecture.md` current: when a change alters architecture, schema, conventions,
  or phase status, update the doc in the same change.
- When Dennis claims a piece to build himself, review his code; do not write it for him unless
  he asks. (He wrote the Phase 2 decklist parser, `backend/app/core/decklist_parser.py`; it is
  done and can be maintained like any other module.)
- Phase 5 (frontend) kickoff: Dennis brings 3 to 5 UI references and a one-line direction. Build to that
  brief, not a generic template.
- Git: Claude does not commit or push; it prints the commands for Dennis to run.
