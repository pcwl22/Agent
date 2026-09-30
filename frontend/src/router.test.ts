import { describe, expect, it } from "vitest";
import { createMemoryHistory } from "vue-router";

import { createAppRouter, menuForRoute, routeForMenu } from "./router";
import type { SidebarMenuKey } from "./types";

const MENU_KEYS: SidebarMenuKey[] = [
  "workbench",
  "contracts",
  "reports",
  "rules-library",
  "rules-test",
  "rules-candidates",
  "rules-real-samples",
  "rules-feedback",
  "rules-coverage",
  "rules-evaluation",
  "iterations",
  "settings",
];

describe("routeForMenu", () => {
  it("maps every sidebar menu to a unique path", () => {
    const paths = MENU_KEYS.map(routeForMenu);
    expect(paths).toEqual([
      "/",
      "/contracts",
      "/reports",
      "/rules/library",
      "/rules/test",
      "/rules/candidates",
      "/rules/real-samples",
      "/rules/feedback",
      "/rules/coverage",
      "/rules/evaluation",
      "/iterations",
      "/settings",
    ]);
    expect(new Set(paths).size).toBe(MENU_KEYS.length);
  });
});

describe("menuForRoute", () => {
  it("round-trips every menu key through the real route table", () => {
    const router = createAppRouter(createMemoryHistory());
    for (const menu of MENU_KEYS) {
      expect(menuForRoute(router.resolve(routeForMenu(menu)))).toBe(menu);
    }
  });

  it("falls back to the workbench for unknown route shapes", () => {
    expect(menuForRoute({ name: undefined, params: {} })).toBe("workbench");
    expect(menuForRoute({ name: "not-a-page", params: {} })).toBe("workbench");
    expect(menuForRoute({ name: "rules", params: { section: "bogus" } })).toBe("workbench");
    expect(menuForRoute({ name: "rules", params: {} })).toBe("workbench");
  });

  it("redirects unknown paths back to the workbench route", async () => {
    const router = createAppRouter(createMemoryHistory());

    await router.push("/does/not/exist");
    expect(router.currentRoute.value.path).toBe("/");
    expect(menuForRoute(router.currentRoute.value)).toBe("workbench");

    // An unsupported rules section is not matched by /rules/:section either.
    await router.push("/rules/bogus");
    expect(router.currentRoute.value.path).toBe("/");
    expect(menuForRoute(router.currentRoute.value)).toBe("workbench");
  });

  it("resolves rules deep links to the matching section menu", async () => {
    const router = createAppRouter(createMemoryHistory());
    await router.push("/rules/library");
    expect(menuForRoute(router.currentRoute.value)).toBe("rules-library");
  });

  it("resumes a task from a contract deep link", () => {
    const route = createAppRouter(createMemoryHistory()).resolve("/contracts/task-123");
    expect(menuForRoute(route)).toBe("contracts");
    expect(route.params.taskId).toBe("task-123");
  });
});
