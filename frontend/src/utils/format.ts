export function formatDate(value: string, style: "full" | "short" = "full"): string {
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  if (style === "short") return date.toLocaleDateString("zh-CN", { month: "2-digit", day: "2-digit" });
  return date.toLocaleString("zh-CN", { hour12: false });
}

export function formatPercent(value: number): string {
  return `${Math.round(value * 100)}%`;
}

export function formatMetric(value: number, percent = false): string {
  return percent ? `${(value * 100).toFixed(2)}%` : String(value);
}

export function downloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  globalThis.setTimeout(() => URL.revokeObjectURL(url), 1_000);
}
