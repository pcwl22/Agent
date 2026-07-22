export interface HighlightPart {
  text: string;
  hit: boolean;
}

export function splitHighlightParts(text: string, quote: string): HighlightPart[] {
  const needle = quote.trim();
  if (!needle) return [{ text, hit: false }];

  const parts: HighlightPart[] = [];
  let cursor = 0;
  while (cursor < text.length) {
    const index = text.indexOf(needle, cursor);
    if (index < 0) break;
    if (index > cursor) parts.push({ text: text.slice(cursor, index), hit: false });
    parts.push({ text: text.slice(index, index + needle.length), hit: true });
    cursor = index + needle.length;
  }
  if (!parts.length) return [{ text, hit: false }];
  if (cursor < text.length) parts.push({ text: text.slice(cursor), hit: false });
  return parts;
}
