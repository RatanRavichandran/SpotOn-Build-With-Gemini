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

**Talk and live modes:** `/call?mode=talk&script=talk-en|talk-hi` reads `public/calls/<script>/script.json`
(`customer_clip`, `customer_text`, `rep_prompt`, `planted` per step). The customer clips
`public/calls/talk-{en,hi}/c01..c07.wav` are **placeholder tone clips** from `npm run wavs` until Task 15's TTS
script renders real speech over the same file names; the UI shows `customer_text` as a caption meanwhile.
`/call?mode=live` needs desktop Chrome (mic on channel 0, shared-tab audio on channel 1). Use headphones for
both modes so the mic does not pick up the customer's voice.
