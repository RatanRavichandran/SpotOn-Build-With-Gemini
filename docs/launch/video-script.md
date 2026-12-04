# Spot On: demo video script (target 1:55)

Live app: https://spot-on-build-with-gemini.vercel.app
Record in desktop Chrome, 1080p, with the app at 100% zoom. Open the manager link in a second window before you start (a manager tab opened late misses earlier alerts).

Before recording, check the three items marked CHECK. They are the parts I could not verify without your hardware.

| Time | On screen | Voiceover |
|---|---|---|
| 0:00 | Landing page | "A customer rings a phone store. The rep says the Nova X 5G is 39,999 rupees. It is 42,999. That is a 3,000 rupee gap: the store either eats it or loses the customer." |
| 0:10 | Pick **Replay a scripted call (English)**. The call starts. | "Spot On listens to both sides of the call and checks every factual claim against the store's own data. It stays quiet when the rep is right." |
| 0:20 | The price note turns red on the rep screen. Point at the correction and the source. | "Wrong price. The note appears while the customer is still on the line, with the right number and where it came from." |
| 0:32 | The extended-warranty note (yellow), then the "no-cost EMI works on any card" note (red). | "Customer facts get a softer yellow. The no-cost EMI claim is against the rules: that offer is for HDFC, ICICI and Axis credit cards only." |
| 0:45 | Switch to the manager window. The alert appears about 20 seconds after the EMI note. | "If a serious mistake is not fixed within 20 seconds, the manager is alerted. One click marks it seen." |
| 1:00 | **Talk as the rep** (CHECK: real mic and headphones). Say a wrong price. Hold Space and ask a private question. | "Judges can be the rep. Hold a key to ask Spot On a question. The answer goes to the rep's headphones only, never into the call." |
| 1:15 | End the call. The summary screen shows the three drafts. Edit the follow-up and click approve. | "After the call: a summary and three drafts, a CRM note, a review case and a follow-up message. A human approves with one click." |
| 1:25 | Open **Gemini Enterprise**: show the agent list with both agents (after-call agent and call analyst), then ask the analyst: "Which calls promised no-cost EMI on any card?" (or show `docs/media/gemini-enterprise.png`). | "Both agents run on Agent Engine and are registered in Gemini Enterprise. The analyst can only read two tables, and it never returns raw transcripts from live or talk calls." |
| 1:38 | **Results** page: clean vs busy vs very busy, the stage bars, the architecture diagram. | "We measured it: 18 of 18 planted mistakes found on clean audio, typically 3 seconds, about 4 at the slow end. In a loud shop, 11 of 18 and then 8 of 18. We publish the weak numbers too." |
| 1:50 | Landing page and URL. | "Spot On. Try it at spot-on-build-with-gemini dot vercel dot app." |

## Notes

- **CHECK 1, Talk-as-rep with real hardware.** Not yet tested on a real mic. Do one dry run in an incognito window first. If the mic is blocked, the page shows a retry message.
- **CHECK 2, Ask mode with earphones.** The plan wants real earphones on camera. Wear them, keep the customer clip on a second device or speaker away from the mic, and mute any separate meeting mic.
- **CHECK 3, rate limit.** You get 20 calls per hour per IP (the limit is per server instance, so it is approximate), which a dry run plus a few takes will not reach. Record the talk-as-rep part and the replay part in the order above. If you do hit it, the page tells you how many minutes to wait.
- Do not say "real-time translation" or "telephony". It does neither. Do not say "under 3 seconds": typical is 3 seconds, the slow 10% is about 4.4.
- If you shorten it, cut in this order: live-call tab capture (already not in this script), then the busy and very-busy columns (keep one line saying the noisy numbers are lower).
- Say once, on screen or spoken, that all store data and calls are invented.
