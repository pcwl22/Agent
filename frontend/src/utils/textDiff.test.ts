import { describe, expect, it } from "vitest";
import { computeTextDiff, diffStats } from "./textDiff";

describe("textDiff", () => {
  it("returns single equal segment for identical text", () => {
    const segs = computeTextDiff("付款期限为六十日。", "付款期限为六十日。");
    expect(segs).toEqual([{ text: "付款期限为六十日。", type: "equal" }]);
    expect(diffStats(segs)).toEqual({ addedChars: 0, removedChars: 0, changed: false });
  });

  it("computes readable CJK and number diffs", () => {
    const segs = computeTextDiff(
      "甲方应在收到发票后120日内付款。",
      "甲方应在收到发票后60日内付款。",
    );
    expect(segs.some((s) => s.type === "removed" && s.text.includes("120"))).toBe(true);
    expect(segs.some((s) => s.type === "added" && s.text.includes("60"))).toBe(true);
    expect(segs.some((s) => s.type === "equal" && s.text.includes("甲方应在收到发票后"))).toBe(true);
    const stats = diffStats(segs);
    expect(stats.changed).toBe(true);
    expect(stats.removedChars).toBe(3);
    expect(stats.addedChars).toBe(2);
  });

  it("handles empty original or revised strings cleanly", () => {
    expect(computeTextDiff("", "新增条款")).toEqual([{ text: "新增条款", type: "added" }]);
    expect(computeTextDiff("旧条款", "")).toEqual([{ text: "旧条款", type: "removed" }]);
    expect(computeTextDiff("", "")).toEqual([]);
  });
});
