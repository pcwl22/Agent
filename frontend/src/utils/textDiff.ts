export interface DiffSegment {
  text: string;
  type: "equal" | "added" | "removed";
}

function tokenizeForDiff(input: string): string[] {
  if (!input) return [];
  const matches = input.match(/\s+|[，。；：、（）《》“”"'.,;:()\-]+|[A-Za-z0-9_]+|[\u4e00-\u9fff]|./gu);
  return matches ?? [];
}

function mergeAdjacentSegments(segments: DiffSegment[]): DiffSegment[] {
  const merged: DiffSegment[] = [];
  for (const segment of segments) {
    if (!segment.text) continue;
    const prev = merged[merged.length - 1];
    if (prev && prev.type === segment.type) {
      prev.text += segment.text;
    } else {
      merged.push({ ...segment });
    }
  }
  return merged;
}

/**
 * Computes a readable token-level diff between original and revised clause text.
 * Falls back to line-level diff when texts are extremely long to bound memory/CPU.
 */
export function computeTextDiff(original: string, revised: string): DiffSegment[] {
  if (original === revised) {
    return original ? [{ text: original, type: "equal" }] : [];
  }
  if (!original) return [{ text: revised, type: "added" }];
  if (!revised) return [{ text: original, type: "removed" }];

  let leftTokens = tokenizeForDiff(original);
  let rightTokens = tokenizeForDiff(revised);

  if (leftTokens.length * rightTokens.length > 250_000) {
    leftTokens = original.split(/(\r?\n)/);
    rightTokens = revised.split(/(\r?\n)/);
  }

  const m = leftTokens.length;
  const n = rightTokens.length;
  const dp = new Uint32Array((m + 1) * (n + 1));
  const width = n + 1;

  for (let i = m - 1; i >= 0; i -= 1) {
    for (let j = n - 1; j >= 0; j -= 1) {
      if (leftTokens[i] === rightTokens[j]) {
        dp[i * width + j] = dp[(i + 1) * width + (j + 1)] + 1;
      } else {
        const down = dp[(i + 1) * width + j];
        const right = dp[i * width + (j + 1)];
        dp[i * width + j] = down >= right ? down : right;
      }
    }
  }

  const raw: DiffSegment[] = [];
  let i = 0;
  let j = 0;
  while (i < m && j < n) {
    if (leftTokens[i] === rightTokens[j]) {
      raw.push({ text: leftTokens[i], type: "equal" });
      i += 1;
      j += 1;
    } else if (dp[(i + 1) * width + j] >= dp[i * width + (j + 1)]) {
      raw.push({ text: leftTokens[i], type: "removed" });
      i += 1;
    } else {
      raw.push({ text: rightTokens[j], type: "added" });
      j += 1;
    }
  }
  while (i < m) {
    raw.push({ text: leftTokens[i], type: "removed" });
    i += 1;
  }
  while (j < n) {
    raw.push({ text: rightTokens[j], type: "added" });
    j += 1;
  }

  return mergeAdjacentSegments(raw);
}

export function diffStats(segments: DiffSegment[]): { addedChars: number; removedChars: number; changed: boolean } {
  let addedChars = 0;
  let removedChars = 0;
  for (const seg of segments) {
    if (seg.type === "added") addedChars += seg.text.length;
    if (seg.type === "removed") removedChars += seg.text.length;
  }
  return { addedChars, removedChars, changed: addedChars > 0 || removedChars > 0 };
}
