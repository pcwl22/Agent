import { describe, expect, it } from "vitest";
import type { Finding, ReviewReport } from "@/types";
import { clauseRiskMap, filterFindings, isClauseAnchoredFinding, rewriteSuggestionOf } from "./findings";
import { modifiedContractFilename, pdfFilename } from "./filenames";
import { splitHighlightParts } from "./textHighlight";

const sampleFindings: Finding[] = [
  {
    id: "f-low",
    finding_type: "ambiguous",
    risk_level: "low",
    title: "验收标准表述略宽泛",
    detail: "建议细化验收节点",
    suggestion: "补充验收周期",
    clause_id: "c-2",
    evidence: { source_type: "rule", quote: "尽快验收" },
    review_status: "confirmed",
  },
  {
    id: "f-high-manual",
    finding_type: "missing_clause",
    risk_level: "high",
    title: "人工补充违约上限缺失",
    detail: "缺少违约赔偿封顶条款",
    suggestion: "约定赔偿上限为合同总额",
    clause_id: "c-1",
    evidence: { source_type: "manual", quote: "" },
    metadata: { rewrite_suggestion: "违约赔偿上限不超过合同总额。" },
    review_status: "pending",
  },
  {
    id: "f-high-rule",
    finding_type: "risky_clause",
    risk_level: "high",
    title: "违约金比例过高",
    detail: "35% 违约金显著偏高",
    suggestion: "调整为 10%",
    clause_id: "c-1",
    evidence: { source_type: "rule", rule_id: "R-PENALTY", quote: "35%" },
    review_status: "pending",
  },
];

describe("findings utilities", () => {
  it("filters by risk, status, and keyword and sorts by risk weight", () => {
    const highOnly = filterFindings(sampleFindings, new Set(["high"]), null);
    expect(highOnly.map((f) => f.id)).toEqual(["f-high-manual", "f-high-rule"]);

    const kw = filterFindings(sampleFindings, null, null, "R-PENALTY");
    expect(kw.map((f) => f.id)).toEqual(["f-high-rule"]);

    const confirmedOnly = filterFindings(sampleFindings, null, new Set(["confirmed"]));
    expect(confirmedOnly.map((f) => f.id)).toEqual(["f-low"]);
  });

  it("identifies clause-anchored findings and maps highest risk per clause", () => {
    expect(isClauseAnchoredFinding(sampleFindings[1])).toBe(false);
    expect(isClauseAnchoredFinding(sampleFindings[2])).toBe(true);

    const fakeReport = { findings: sampleFindings } as unknown as ReviewReport;
    expect(clauseRiskMap(fakeReport)).toEqual({ "c-1": "high", "c-2": "low" });
  });

  it("extracts rewrite suggestion safely", () => {
    expect(rewriteSuggestionOf(sampleFindings[1])).toBe("违约赔偿上限不超过合同总额。");
    expect(rewriteSuggestionOf(sampleFindings[0])).toBe("");
  });

  it("sanitizes PDF and modified DOCX filenames", () => {
    expect(pdfFilename({ contract_name: 'a/b:c*"test' })).toBe("a_b_c__test.pdf");
    expect(pdfFilename({ contract_name: "report.PDF" })).toBe("report.PDF");
    expect(modifiedContractFilename({ contract_name: "payment.txt" })).toBe("payment-修改稿.docx");
  });

  it("splits text into highlighted segments", () => {
    expect(splitHighlightParts("支付35%违约金，最高35%", "35%")).toEqual([
      { text: "支付", hit: false },
      { text: "35%", hit: true },
      { text: "违约金，最高", hit: false },
      { text: "35%", hit: true },
    ]);
  });
});
