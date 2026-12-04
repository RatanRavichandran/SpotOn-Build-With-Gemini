import raw from "../vercel.json?raw";
import { describe, expect, it } from "vitest";

describe("vercel.json", () => {
  const config = JSON.parse(raw);
  const rule = config.rewrites[0];
  const rewrites = (path: string) => new RegExp(`^${rule.source}$`).test(path);

  it("rewrites everything to the SPA entry", () => {
    expect(rule.destination).toBe("/index.html");
  });

  it("rewrites app routes", () => {
    for (const p of ["/", "/call", "/ask", "/results", "/summary/abc-123", "/manager/abc-123"]) {
      expect(rewrites(p), p).toBe(true);
    }
  });

  it("leaves static files alone", () => {
    for (const p of ["/assets/index-abc.js", "/calls/demo-en/rep.wav", "/calls/index.json", "/noise/busy.wav", "/results.json", "/favicon.ico"]) {
      expect(rewrites(p), p).toBe(false);
    }
  });
});
