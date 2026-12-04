# Spot On web app

Vite + TypeScript, no framework.

    cp .env.example .env     # set VITE_BACKEND_URL (ws://localhost:8080 for a local backend)
    npm install
    npm run dev              # http://localhost:5173
    npm test                 # resample + websocket framing unit tests
    npm run build

Deploy on Vercel with root directory `web/` and env `VITE_BACKEND_URL=wss://<cloud-run-host>`.
`vercel.json` rewrites non-file paths to `index.html` for the client-side router.

**Audio:** the call clips under `public/calls/` and the noise beds under `public/noise/` are rendered by
`scripts/tts_calls.py` and `scripts/make_noise.py` (Gemini TTS). Replay with the store-floor noise toggle mixes
`noise/store_floor.wav` into both streams in the browser (`src/audio/noise.ts`).

**Talk and live modes:** `/call?mode=talk&script=talk-en|talk-hi` reads `public/calls/<script>/script.json`
(`customer_clip`, `customer_text`, `rep_prompt`, `planted` per step). The customer clips
`public/calls/talk-{en,hi}/c01..c07.wav` are Gemini TTS renders (`scripts/tts_calls.py talk`); the UI also shows `customer_text` as a caption.
`/call?mode=live` needs desktop Chrome (mic on channel 0, shared-tab audio on channel 1). Use headphones for
both modes so the mic does not pick up the customer's voice.
