import { describe, expect, it } from "vitest";

import { createNavigationScope, planMenuNavigation } from "./navigationPolicy";

describe("planMenuNavigation", () => {
  it("refreshes reports when entering the archive from another menu", () => {
    expect(planMenuNavigation("workbench", "reports")).toEqual({
      changed: true,
      clearError: true,
      refreshReports: true,
    });
  });

  it("does not issue another automatic refresh for the active archive menu", () => {
    expect(planMenuNavigation("reports", "reports")).toEqual({
      changed: false,
      clearError: false,
      refreshReports: false,
    });
  });

  it("clears errors without refreshing reports for ordinary page changes", () => {
    expect(planMenuNavigation("workbench", "rules-real-samples")).toEqual({
      changed: true,
      clearError: true,
      refreshReports: false,
    });
  });
});

describe("navigation scope", () => {
  it("rejects an async error from the page that was left", () => {
    const scope = createNavigationScope();
    const downloadScope = scope.current();

    scope.advance();

    expect(scope.accepts(downloadScope)).toBe(false);
    expect(scope.accepts(scope.current())).toBe(true);
  });
});
