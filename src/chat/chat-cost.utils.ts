/**
 * PCTT pricing aligned with standalone flows (security-audit.controller, smart-contract UI).
 */

export function computeAuditToolPct(code: string): number {
  const lines = code.split('\n').filter((l) => l.trim()).length;
  return Math.max(10, Math.ceil(lines * 0.1));
}

/** Pre-quoted generation cost (Omni-Chain chat); same order of magnitude as smart-contract UI (20–55). */
export function computeGenerationToolPctEstimate(prompt: string): number {
  return Math.max(20, Math.min(55, 20 + Math.ceil(prompt.length / 100)));
}
