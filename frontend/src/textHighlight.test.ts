import { describe, expect, it } from "vitest";

import { splitHighlightParts } from "./textHighlight";

describe("splitHighlightParts", () => {
  it("highlights every occurrence without dropping surrounding text", () => {
    expect(splitHighlightParts("付款后付款完成", "付款")).toEqual([
      { text: "付款", hit: true },
      { text: "后", hit: false },
      { text: "付款", hit: true },
      { text: "完成", hit: false },
    ]);
  });

  it("returns one plain part when quote is absent", () => {
    expect(splitHighlightParts("合同正文", "违约")).toEqual([{ text: "合同正文", hit: false }]);
  });
});
