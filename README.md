# Spot On

Stub. Design: `docs/superpowers/specs/2026-12-04-spot-on-design.md`.

Setup: `cp .env.example .env`, then `bash deploy/bootstrap.sh <PROJECT_ID>`.
Smoke test: `python scripts/smoke_live.py --location asia-south1 --wav sample.wav`.

The scripts do not load `.env`; export its variables manually (e.g. `set -a; . ./.env; set +a`).
