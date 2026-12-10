export type Part = { text: string; kind: "same" | "added" | "removed" };

const words = (s: string) => s.match(/\s+|[^\s]+/g) ?? [];

/** Word-level diff (LCS). Returns the original side and the suggested side, each marked up. */
export function wordDiff(before: string, after: string): { original: Part[]; suggested: Part[] } {
  const a = words(before), b = words(after);
  const n = a.length, m = b.length;
  const t: number[][] = Array.from({ length: n + 1 }, () => new Array<number>(m + 1).fill(0));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) t[i]![j] = a[i] === b[j] ? t[i + 1]![j + 1]! + 1 : Math.max(t[i + 1]![j]!, t[i]![j + 1]!);
  const original: Part[] = [], suggested: Part[] = [];
  const push = (list: Part[], text: string, kind: Part["kind"]) => {
    const last = list[list.length - 1];
    if (last && last.kind === kind) last.text += text; else list.push({ text, kind });
  };
  let i = 0, j = 0;
  while (i < n || j < m) {
    if (i < n && j < m && a[i] === b[j]) { push(original, a[i]!, "same"); push(suggested, b[j]!, "same"); i++; j++; }
    else if (j < m && (i === n || t[i]![j + 1]! >= t[i + 1]![j]!)) { push(suggested, b[j]!, "added"); j++; }
    else { push(original, a[i]!, "removed"); i++; }
  }
  return { original, suggested };
}

export type ChangeKind = "unchanged" | "added" | "removed" | "rewritten";
export function changeKind(before: string, after: string): ChangeKind {
  const b = before.trim(), a = after.trim();
  if (b === a) return "unchanged";
  if (!b) return "added";
  if (!a) return "removed";
  return "rewritten";
}
