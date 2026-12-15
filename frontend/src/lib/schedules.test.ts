import { describe, expect, it } from "vitest";
import { describeSchedule, statusTone, timeZones } from "./schedules";

describe("schedule helpers", () => {
  it("describes frequencies", () => {
    expect(describeSchedule({ frequency: "daily", time_of_day: "08:00", weekday: 0, day_of_month: 1, timezone: "UTC" })).toBe("Every day at 08:00 (UTC)");
    expect(describeSchedule({ frequency: "weekly", time_of_day: "09:30", weekday: 4, day_of_month: 1, timezone: "Asia/Kolkata" })).toBe("Every Friday at 09:30 (Asia/Kolkata)");
    expect(describeSchedule({ frequency: "monthly", time_of_day: "07:00", weekday: 0, day_of_month: 1, timezone: "UTC" })).toContain("1st of every month");
    expect(describeSchedule({ frequency: "monthly", time_of_day: "07:00", weekday: 0, day_of_month: 22, timezone: "UTC" })).toContain("22nd");
    expect(describeSchedule({ frequency: "monthly", time_of_day: "07:00", weekday: 0, day_of_month: 11, timezone: "UTC" })).toContain("11th");
  });
  it("maps statuses and lists zones", () => {
    expect(statusTone("partial")).toBe("amber");
    expect(statusTone("failed")).toBe("red");
    expect(timeZones()).toContain("UTC");
  });
});
