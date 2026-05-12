# CV_MTG_Portfolio

A full-stack Magic: The Gathering inventory tracker with computer vision card recognition and AI-assisted deck building.

## What this is

Three parts, built incrementally:

1. **Inventory tracker.** Ingests Scryfall's full card database and exposes a web UI to browse sets, count copies, and track per-printing inventory (including collector vs. play booster provenance).
2. **Computer vision intake.** A FastAPI service that recognizes a card from a photo using perceptual hashing against the Scryfall image corpus, with optional OCR refinement on the collector number.
3. **AI deck builder.** Uses the Vercel AI Gateway with tool calling to generate format-legal decks from user criteria, optionally constrained to cards already in inventory.

## Stack

| Layer | Choice |
|---|---|
| Frontend & API | Next.js 16 (App Router), TypeScript, Tailwind v4, shadcn/ui |
| Database | Neon Postgres (via Vercel Marketplace) |
| ORM | Drizzle ORM + drizzle-kit |
| CV service | FastAPI (Python 3.13), OpenCV, imagehash |
| AI | Vercel AI SDK v6 + AI Gateway |
| Hosting | Vercel (web), TBD for CV service |
| Monorepo | Turborepo + pnpm workspaces |
| Toolchain pinning | Volta (Node/pnpm), uv (Python) |

## Repository layout

```
.
├── apps/
│   ├── web/            # Next.js app: UI, API routes, Drizzle schema, Scryfall sync
│   └── cv/             # FastAPI: card recognition service
├── packages/
│   └── shared/         # Shared TypeScript types (e.g. RecognizeResult)
├── package.json        # Workspace root
├── pnpm-workspace.yaml
├── turbo.json
└── README.md
```

## Local development

### Prerequisites

- Node 22.16.0 (pinned via Volta)
- pnpm 10.7.0 (pinned via Volta)
- Python 3.13 (pinned via uv)
- A Neon Postgres database (free tier)

If you have Volta installed, the Node and pnpm versions auto-pin. Otherwise install Node 22 and pnpm 10 manually.

### Setup

```bash
# Install JavaScript dependencies (root)
pnpm install

# Install Python dependencies for the CV service
cd apps/cv && uv sync && cd ../..

# Copy and fill the env example
cp apps/web/.env.example apps/web/.env.local
# Edit apps/web/.env.local with your DATABASE_URL from Neon

# Push the Drizzle schema to your database
pnpm db:push

# Sync Scryfall data into Postgres (takes 1-3 minutes)
pnpm sync:scryfall
```

### Running

```bash
# Web app (http://localhost:3000)
pnpm dev

# CV service (http://localhost:8000)
cd apps/cv && uv run uvicorn src.main:app --reload
```

## Deployment

- **Web app**: deployed to Vercel. Push to `main` triggers a production deploy.
- **CV service**: deploy target TBD (Fly.io, Render, or a small VM).
- **Scheduled sync**: configured via Vercel Cron in `apps/web/vercel.ts`. Daily delta sync against Scryfall, followed by hashing of new printings.

## License

MIT. See [LICENSE](LICENSE).

## Acknowledgments

Card data and images from [Scryfall](https://scryfall.com/). This project is unofficial and is not endorsed by Wizards of the Coast.
