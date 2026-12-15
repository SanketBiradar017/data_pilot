import { describe, expect, it } from "vitest";
import { DEFAULTS, LIMITS, actualOf, factors, monthly, pctChange, project, sensitivity, validate, withSuggestion } from "./whatif";

const A = (p: Partial<typeof DEFAULTS> = {}) => ({ ...DEFAULTS, ...p });

describe("projection (same golden vectors as the backend tests)", () => {
  it("no change reproduces actuals", () => {
    const p = project(1000, 600, 50, A());
    expect(p.revenue).toBeCloseTo(1000); expect(p.cost).toBeCloseTo(600); expect(p.profit).toBeCloseTo(400); expect(p.margin).toBeCloseTo(40); expect(p.quantity).toBeCloseTo(50);
  });
  it("price increase with no demand reaction", () => {
    const p = project(1000, 600, 50, A({ price_pct: 10 }));
    expect(p.revenue).toBeCloseTo(1100); expect(p.cost).toBeCloseTo(600); expect(p.profit).toBeCloseTo(500);
  });
  it("elasticity lowers volume and variable cost", () => {
    const p = project(1000, 600, 50, A({ price_pct: 10, elasticity: -1 }));
    expect(p.volume_factor).toBeCloseTo(0.9); expect(p.quantity).toBeCloseTo(45); expect(p.revenue).toBeCloseTo(990); expect(p.cost).toBeCloseTo(540);
  });
  it("fixed-cost share does not scale with volume", () => {
    expect(project(1000, 600, undefined, A({ volume_pct: -50, fixed_cost_pct: 50 })).cost).toBeCloseTo(450);
  });
  it("operating cost change hits all costs", () => expect(project(1000, 600, undefined, A({ cost_pct: 10 })).cost).toBeCloseTo(660));
  it("discount reach and volume response", () => {
    const a = A({ discount_pct: 20, discount_reach_pct: 50, elasticity: -2 });
    const [pf, vf] = factors(a);
    expect(pf).toBeCloseTo(0.9); expect(vf).toBeCloseTo(1.2); expect(project(1000, 600, undefined, a).revenue).toBeCloseTo(1080);
  });
  it("volume floors at zero and margin is null with no revenue", () => {
    const p = project(1000, 600, 10, A({ volume_pct: -100 }));
    expect(p.revenue).toBe(0); expect(p.quantity).toBe(0); expect(p.margin).toBeNull();
    expect(factors(A({ price_pct: 100, elasticity: -10 }))[1]).toBe(0);
  });
  it("without a cost there is no profit", () => {
    const p = project(1000, undefined, undefined, A({ price_pct: 5 }));
    expect(p.profit).toBeUndefined(); expect(p.margin).toBeUndefined(); expect(p.revenue).toBeCloseTo(1050);
  });
});

describe("validation", () => {
  it("accepts defaults and each limit edge", () => {
    expect(validate(A())).toBeNull();
    for (const [k, [lo, hi]] of Object.entries(LIMITS)) { expect(validate(A({ [k]: lo }))).toBeNull(); expect(validate(A({ [k]: hi }))).toBeNull(); }
  });
  it("rejects values outside the limits and non-finite numbers", () => {
    for (const [k, [lo, hi]] of Object.entries(LIMITS)) { expect(validate(A({ [k]: lo - 1 }))).toMatch(/between/); expect(validate(A({ [k]: hi + 1 }))).toMatch(/between/); }
    expect(validate(A({ price_pct: NaN }))).toMatch(/number/); expect(validate(A({ volume_pct: Infinity }))).toMatch(/number/);
  });
});

describe("helpers", () => {
  it("actualOf derives profit and margin", () => expect(actualOf({ revenue: 200, cost: 150 })).toMatchObject({ profit: 50, margin: 25 }));
  it("sensitivity is sorted by swing and omits cost without a cost column", () => {
    const s = sensitivity(1000, 600, undefined, A());
    expect(s.map((x) => x.swing)).toEqual([...s.map((x) => x.swing)].sort((a, b) => b - a));
    expect(sensitivity(1000, undefined, undefined, A()).some((x) => x.driver === "cost_pct")).toBe(false);
  });
  it("monthly projection sums to the total", () => {
    const series = [{ period: "2024-01", revenue: 100, cost: 60 }, { period: "2024-02", revenue: 300, cost: 180 }];
    const a = A({ price_pct: 5, volume_pct: -10 });
    expect(monthly(series, a).reduce((s, m) => s + m.revenue, 0)).toBeCloseTo(project(400, 240, undefined, a).revenue);
  });
  it("pctChange handles missing and zero bases", () => {
    expect(pctChange(110, 100)).toBeCloseTo(10); expect(pctChange(5, 0)).toBeNull(); expect(pctChange(null, 5)).toBeNull(); expect(pctChange(-50, -100)).toBeCloseTo(50);
  });
  it("withSuggestion layers suggested values over defaults and the elasticity", () => {
    expect(withSuggestion("best", { price_pct: 3 }, -1)).toMatchObject({ price_pct: 3, elasticity: -1, discount_reach_pct: 100 });
    expect(withSuggestion("expected", undefined, -0.5)).toMatchObject({ price_pct: 0, elasticity: -0.5 });
  });
});
