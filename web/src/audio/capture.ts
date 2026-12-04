// Pure helpers for microphone and tab-audio capture: capability checks and user-facing messages.
// Kept free of Vite-specific imports so they can be unit-tested in plain Node.

export type Support = { ok: true } | { ok: false; message: string };

interface NavLike {
  mediaDevices?: { getUserMedia?: unknown; getDisplayMedia?: unknown };
}

export function micSupport(nav: NavLike): Support {
  if (typeof nav.mediaDevices?.getUserMedia !== "function") {
    return {
      ok: false,
      message:
        "This browser cannot use the microphone on this page (it needs a current browser and a secure https:// address). Open the site in Chrome.",
    };
  }
  return { ok: true };
}

/** Live mode supports browser-tab audio capture in desktop Chrome. */
export function liveCaptureSupport(userAgent: string, nav: NavLike): Support {
  const chrome = /\bChrome\//.test(userAgent) && !/\b(Chromium|Edg|OPR)\//.test(userAgent);
  const mobile = /Mobile|Android|iPhone|iPad|CriOS/.test(userAgent);
  if (!chrome || mobile) {
    return {
      ok: false,
      message:
        "Live call mode supports tab audio in desktop Chrome. Open this page in desktop Chrome, or use Replay or Talk as the rep here.",
    };
  }
  if (typeof nav.mediaDevices?.getDisplayMedia !== "function") {
    return {
      ok: false,
      message: "This page cannot capture tab audio (it needs a secure https:// address). Use desktop Chrome on the deployed site.",
    };
  }
  return { ok: true };
}

export function micErrorMessage(err: unknown): string {
  const name = err instanceof Error ? err.name : "";
  switch (name) {
    case "NotAllowedError":
    case "SecurityError":
    case "PermissionDeniedError":
      return "The microphone is blocked. Click the camera or lock icon in the address bar, set Microphone to Allow, then press Try again.";
    case "NotFoundError":
    case "DevicesNotFoundError":
    case "OverconstrainedError":
      return "No microphone was found. Plug in or enable a microphone, then press Try again.";
    case "NotReadableError":
    case "AbortError":
      return "The microphone is in use by another app or program. Close it there, then press Try again.";
    default:
      return "Could not start the microphone. Check your browser's microphone settings, then press Try again.";
  }
}

export function tabAudioMissingMessage(): string {
  return "No audio was shared. Pick the browser tab that plays the call, and tick 'Share tab audio' in Chrome's picker, then press Try again.";
}

export function tabErrorMessage(err: unknown): string {
  const name = err instanceof Error ? err.name : "";
  if (name === "NotAllowedError" || name === "AbortError") {
    return "Tab sharing was cancelled or blocked. Press Try again and choose a tab to share.";
  }
  return "Could not start tab audio capture. Press Try again and choose a tab to share.";
}
