# Spot On web app

Vite + TypeScript, no framework.

    cp .env.example .env     # set VITE_BACKEND_URL (ws://localhost:8080 for a local backend)
    npm install
    npm run dev              # http://localhost:5173
    npm test                 # resample + websocket framing unit tests
    npm run build

Deploy on Vercel with root directory `web/` and env `VITE_BACKEND_URL=wss://<cloud-run-host>`.
`vercel.json` rewrites non-file paths to `index.html` for the client-side router.

**Placeholder audio:** `public/calls/demo-en/{rep,customer}.wav` are 3 s synthetic tone clips made by
`npm run wavs` (`scripts/make-placeholder-wavs.mjs`). They stand in until Task 15 renders the real
scripted calls, so the demo call produces no transcript yet.
