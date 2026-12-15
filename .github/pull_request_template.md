## What

<!-- One paragraph: what this PR changes and which phase it belongs to. -->

## How to verify

```bash
docker compose up -d
cd backend && uv run pytest -q && uv run ruff check . ../scripts
```

## Reviewer checklist

- [ ] I ran the tests locally and they pass
- [ ] Every LLM output path is validated before it reaches the user or the DB
- [ ] No secrets, bulk data, or `.env` files in the diff
- [ ] SQL is parameterized (no f-strings with user input)
- [ ] docs/architecture.md updated if architecture, schema, or conventions changed
- [ ] No em dashes; new files use underscores
- [ ] I can explain every design decision in this PR in an interview

## Open questions for the reviewer

<!-- Things the author is unsure about. Reviewer answers each one. -->
