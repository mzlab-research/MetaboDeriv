export type CandidateSortMode = "final" | "ms1" | "matcher" | "combined";

type Candidate = Record<string, any>;

const numberOrNull = (value: unknown): number | null => {
  if (value === null || value === undefined || value === "") return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
};

const candidateKey = (candidate: Candidate, index: number): string =>
  String(candidate.candidate_uid ?? candidate.deriv_id ?? candidate.accession ?? index);

export function getDisplayedFinalRank(candidate: Candidate, ms2Method: string): number | null {
  if (ms2Method !== "ms2agent" || candidate.rerank_status === "fallback") return null;
  const rank = numberOrNull(candidate.final_rank);
  return rank !== null && rank > 0 ? rank : null;
}

export function sortCandidates(candidates: Candidate[], mode: CandidateSortMode, ms2Method: string): Candidate[] {
  const hasLlmFallback = candidates.some(candidate => candidate.rerank_status === "fallback");
  const effectiveMode = mode === "final" && ms2Method !== "ms2agent"
    ? ms2Method === "ms1" ? "ms1" : ms2Method === "matcher" ? "matcher" : "combined"
    : mode === "final" && hasLlmFallback ? "matcher" : mode;

  return candidates.map((candidate, index) => ({ candidate, index })).sort((a, b) => {
    const left = a.candidate;
    const right = b.candidate;
    let difference = 0;

    if (effectiveMode === "final") {
      const leftRank = getDisplayedFinalRank(left, ms2Method) ?? Number.POSITIVE_INFINITY;
      const rightRank = getDisplayedFinalRank(right, ms2Method) ?? Number.POSITIVE_INFINITY;
      difference = leftRank === rightRank ? 0 : leftRank - rightRank;
      if (difference === 0 && (!Number.isFinite(leftRank) || !Number.isFinite(rightRank))) {
        difference = (numberOrNull(right.ms2_score) ?? -1) - (numberOrNull(left.ms2_score) ?? -1);
      }
    } else if (effectiveMode === "ms1") {
      const leftScore = numberOrNull(left.ms1_score) ?? numberOrNull(left.total_score) ?? -1;
      const rightScore = numberOrNull(right.ms1_score) ?? numberOrNull(right.total_score) ?? -1;
      difference = rightScore - leftScore;
    } else if (effectiveMode === "matcher") {
      difference = (numberOrNull(right.ms2_score) ?? -1) - (numberOrNull(left.ms2_score) ?? -1);
    } else {
      difference = (numberOrNull(right.total_score) ?? -1) - (numberOrNull(left.total_score) ?? -1);
    }

    if (difference !== 0) return difference;
    const uidOrder = candidateKey(left, a.index).localeCompare(candidateKey(right, b.index));
    return uidOrder || a.index - b.index;
  }).map(entry => entry.candidate);
}
