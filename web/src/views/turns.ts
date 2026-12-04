/** Which transcript row a note's outline goes on: the statement's own turn when the server says
 * which (it is the merged turn id after a held join), else the rep's latest closed/latest turn. */
export function pickNoteTurn(
  noteTurnId: string | null | undefined,
  rows: { has(id: string): boolean },
  lastClosedRep: string | null,
  lastRep: string | null,
): string | null {
  if (noteTurnId && rows.has(noteTurnId)) return noteTurnId;
  return lastClosedRep ?? lastRep;
}
