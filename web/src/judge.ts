// A judge link (`/?judge=<token>`) lifts the per-visitor call limit. The token is kept for this
// tab only (sessionStorage), removed from the address bar, sent in the start message, and never shown.
const KEY = "spoton.judge";

/** Read `?judge=` from the address, remember it for this tab, and strip it from the visible URL. */
export function captureJudgeToken(win: Window = window): void {
  const url = new URL(win.location.href);
  const token = url.searchParams.get("judge");
  if (token === null) return;
  url.searchParams.delete("judge");
  win.history.replaceState(win.history.state, "", url.pathname + url.search + url.hash);
  if (token.trim()) win.sessionStorage.setItem(KEY, token.trim());
}

export function judgeToken(win: Window = window): string | null {
  try {
    return win.sessionStorage.getItem(KEY);
  } catch {
    return null; // storage can be blocked
  }
}
