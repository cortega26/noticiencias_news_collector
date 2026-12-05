/**
 * Tracks which collect-poll run may update the triage UI and prevents
 * overlapping status requests for that run.
 */
export function createCollectPollGuard() {
  let activeToken = 0;
  let inFlightToken: number | null = null;

  return {
    start(): number {
      activeToken += 1;
      inFlightToken = null;
      return activeToken;
    },
    isCurrent(token: number): boolean {
      return token === activeToken;
    },
    tryStart(token: number): boolean {
      if (token !== activeToken || inFlightToken === token) return false;
      inFlightToken = token;
      return true;
    },
    finish(token: number): void {
      if (inFlightToken === token) inFlightToken = null;
    },
    invalidate(token: number): void {
      if (token !== activeToken) return;
      activeToken += 1;
      inFlightToken = null;
    },
  };
}
