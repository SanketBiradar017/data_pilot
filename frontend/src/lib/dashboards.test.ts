import { describe, expect, it } from "vitest";
import { activeFilters, drillBackTo, drillInto, toggleFilter, type DashFilter } from "./dashboards";

const eq = (column: string, value: unknown, source?: number): DashFilter => ({ column, op: "eq", value, source });

describe("dashboard filter helpers", () => {
  it("toggles a cross-filter on and off, replacing other values of the same column", () => {
    let f = toggleFilter([], eq("region", "North", 1));
    expect(f).toHaveLength(1);
    f = toggleFilter(f, eq("region", "South", 1));
    expect(f.map((x) => x.value)).toEqual(["South"]);
    f = toggleFilter(f, eq("category", "A", 2));
    expect(f).toHaveLength(2);
    expect(toggleFilter(f, eq("region", "South"))).toEqual([eq("category", "A", 2)]);
  });
  it("drops empty control values", () => {
    expect(activeFilters([eq("a", ""), eq("b", null), { column: "c", op: "between", value: ["", ""] }, eq("d", 0), { column: "e", op: "between", value: ["1", ""] }]).map((f) => f.column)).toEqual(["d", "e"]);
  });
  it("tracks drill levels", () => {
    expect(drillInto(["N"], "a")).toEqual(["N", "a"]);
    expect(drillBackTo(["N", "a"], 1)).toEqual(["N"]);
    expect(drillBackTo(["N"], 0)).toEqual([]);
  });
});

import { parseEmails, viewerFilters } from "./dashboards";
describe("sharing helpers", () => {
  it("parses invite lists", () => {
    expect(parseEmails("A@x.io, b@y.org;\n a@x.io nope")).toEqual({ ok: ["a@x.io", "b@y.org"], bad: ["nope"] });
    expect(parseEmails("")).toEqual({ ok: [], bad: [] });
  });
  it("drops filters when the link does not allow filtering", () => {
    const f: DashFilter[] = [{ column: "a", op: "eq", value: 1 }];
    expect(viewerFilters({ can_filter: false, can_drill: true, can_export_pdf: false }, f)).toEqual([]);
    expect(viewerFilters({ can_filter: true, can_drill: true, can_export_pdf: false }, f)).toEqual(f);
  });
});
