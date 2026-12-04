# LinkedIn post (draft, for Ratan to post)

Attach the demo video. Replace [VIDEO] and check the tags resolve to the right pages before posting.

---

A phone-store rep tells a customer the Nova X 5G costs 39,999. It costs 42,999.

That is a 3,000 rupee gap. Nobody notices until the bill, and then the store either eats the difference or loses an angry customer.

For #BuildwithGemini I built Spot On: a silent second pair of ears for retail phone calls.

It listens to both sides of the call, finds the factual claims (price, offers, stock, exchange value, warranty, returns), and checks each one against the store's own data while the customer is still talking. It stays quiet when the rep is right. If a serious mistake isn't fixed within 20 seconds, a manager gets an alert. After the call it writes a summary and three drafts (CRM note, review case, follow-up message) that a human approves with one click.

What's under the hood:
- Gemini Live for the two live transcripts, in English and Hinglish
- Gemini Flash models for spotting and checking claims, with the records looked up in code, so the check itself takes about 1 to 3 seconds
- Agent Engine for the after-call agent and a read-only call analyst
- Both agents (after-call and call analyst) are registered in Gemini Enterprise, so a manager can ask "Which calls promised no-cost EMI on any card?" and get answers with the SQL shown
- Cloud Run, Firestore, BigQuery and Vertex AI Search underneath

I tested it on 12 scripted calls, including Hinglish and talk-over, at three noise levels. The numbers:
- Clean audio: 18 of 18 planted mistakes found, typically 3 seconds from the end of the sentence to the note (about 4 at the slow end)
- Busy shop: 11 of 18
- Very busy shop: 8 of 18

The noisy results are worse because the speech recognition starts transcribing the background chatter as if it were the rep. I'd rather show that than hide it. It is the next thing to fix. All the store data and calls are invented, and the calls are scripted, so the numbers say little about real phone audio.

Try it, or be the rep yourself: https://spot-on-build-with-gemini.vercel.app
Code: https://github.com/RatanRavichandran/SpotOn-Build-With-Gemini
Video: [VIDEO]

Thanks to Google Cloud, YourStory and Hack2skill for the challenge.

@Google Cloud @YourStory @Hack2skill #BuildwithGemini #GeminiEnterprise #GenerativeAI #VoiceAI

---

## Notes before posting

- Tag people and pages from the LinkedIn composer so the mentions resolve. Typing `@` in this file does nothing.
- The GitHub link is the public repo. The repo is public, so check it once for anything you do not want shared before posting.
- Keep the honesty paragraph. It is accurate, and it is the part judges will trust.
- Do not add claims about telephony, real customers or production use. None of those are true.
