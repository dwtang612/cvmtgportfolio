# cvmtgportfolio: MTG AI Deckbuilder

An AI-assisted Magic: The Gathering deckbuilder grounded in Scryfall data. Gemini handles
embeddings and fast deck audits; Claude runs the tool-calling upgrade agent; a deterministic
validator checks every suggestion before it reaches you.

Status: Phase 1 (Scryfall ingestion) done. See [CLAUDE.md](CLAUDE.md) for architecture and roadmap.

## Quick start

```bash
cp .env.example .env
docker compose up -d
```

Postgres 17 + pgvector comes up on `localhost:5433` with `db/schema.sql` applied.

## License

MIT. See [LICENSE](LICENSE).

Card data and images from [Scryfall](https://scryfall.com/). Unofficial; not endorsed by Wizards of the Coast.
