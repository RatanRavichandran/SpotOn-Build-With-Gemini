import { describe, expect, it } from "vitest";
import { pickNoteTurn } from "./turns";

describe("pickNoteTurn", () => {
  const rows = new Set(["rep-t-001", "rep-t-002", "rep-t-003"]);

  it("uses the statement's turn, which is the merged turn after a held join", () => {
    expect(pickNoteTurn("rep-t-002", rows, "rep-t-003", "rep-t-003")).toBe("rep-t-002");
  });

  it("falls back to the latest closed rep turn, then the latest rep turn", () => {
    expect(pickNoteTurn(undefined, rows, "rep-t-001", "rep-t-003")).toBe("rep-t-001");
    expect(pickNoteTurn(null, rows, null, "rep-t-003")).toBe("rep-t-003");
    expect(pickNoteTurn("rep-t-099", rows, "rep-t-001", "rep-t-003")).toBe("rep-t-001");
  });
});
