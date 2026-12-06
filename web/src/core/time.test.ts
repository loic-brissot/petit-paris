import { describe, expect, it } from "vitest";
import { SimClock } from "./clock";
import {
  activeServiceDays,
  addDays,
  localDate,
  localDayBounds,
  localHour,
  localToEpoch,
  sds,
  serviceDayStart,
  slotAt,
  utcOffset,
} from "./time";

const iso = (s: string): number => Date.parse(s) / 1000;

describe("Europe/Paris calendar", () => {
  it("knows the offset on both sides of DST", () => {
    expect(utcOffset(iso("2026-12-08T12:00:00Z"))).toBe(3600);
    expect(utcOffset(iso("2026-07-01T12:00:00Z"))).toBe(7200);
    // Spring forward 2026-03-29 01:00Z, fall back 2026-10-25 01:00Z.
    expect(utcOffset(iso("2026-03-29T00:59:59Z"))).toBe(3600);
    expect(utcOffset(iso("2026-03-29T01:00:00Z"))).toBe(7200);
    expect(utcOffset(iso("2026-10-25T00:59:59Z"))).toBe(7200);
    expect(utcOffset(iso("2026-10-25T01:00:00Z"))).toBe(3600);
  });

  it("gives the local date and hour", () => {
    expect(localDate(iso("2026-12-08T22:59:59Z"))).toBe("2026-12-08");
    expect(localDate(iso("2026-12-08T23:00:00Z"))).toBe("2026-12-09");
    expect(localHour(iso("2026-12-08T23:30:00Z"))).toBe(0);
    expect(localHour(iso("2026-07-01T22:30:00Z"))).toBe(0);
  });

  it("does calendar arithmetic across months and years", () => {
    expect(addDays("2026-12-31", 1)).toBe("2027-01-01");
    expect(addDays("2026-03-01", -1)).toBe("2026-02-28");
  });

  it("converts wall-clock times, earliest instant on the repeated hour", () => {
    expect(localToEpoch("2026-12-08", 8)).toBe(iso("2026-12-08T07:00:00Z"));
    expect(localToEpoch("2026-07-01", 8)).toBe(iso("2026-07-01T06:00:00Z"));
    expect(localToEpoch("2026-10-25", 2, 30)).toBe(iso("2026-10-25T00:30:00Z"));
  });
});

describe("GTFS service day", () => {
  it("starts at local midnight on ordinary days", () => {
    expect(serviceDayStart("2026-12-08")).toBe(iso("2026-12-07T23:00:00Z"));
    expect(sds(iso("2026-12-08T07:00:00Z"), "2026-12-08")).toBe(8 * 3600);
    // 01:00 the next morning is 25:00 on the service day.
    expect(sds(iso("2026-12-09T00:00:00Z"), "2026-12-08")).toBe(25 * 3600);
  });

  it("is noon minus 12 h on the spring-forward day (23 h day)", () => {
    // Noon CEST = 10:00Z, minus 12 h = 2026-03-28T22:00Z = 23:00 local the day before.
    expect(serviceDayStart("2026-03-29")).toBe(iso("2026-03-28T22:00:00Z"));
    // Local midnight is already 1 h into the service day.
    expect(sds(localToEpoch("2026-03-29", 0), "2026-03-29")).toBe(3600);
    // Noon is always 12:00:00 in service-day seconds.
    expect(sds(localToEpoch("2026-03-29", 12), "2026-03-29")).toBe(12 * 3600);
  });

  it("is noon minus 12 h on the fall-back day (25 h day)", () => {
    // Noon CET = 11:00Z, minus 12 h = 2026-10-24T23:00Z = 01:00 CEST local.
    expect(serviceDayStart("2026-10-25")).toBe(iso("2026-10-24T23:00:00Z"));
    expect(sds(localToEpoch("2026-10-25", 0), "2026-10-25")).toBe(-3600);
    expect(sds(localToEpoch("2026-10-25", 12), "2026-10-25")).toBe(12 * 3600);
  });

  it("offers yesterday's service day after midnight", () => {
    expect(activeServiceDays(iso("2026-12-09T00:30:00Z"))).toEqual([
      "2026-12-09",
      "2026-12-08",
    ]);
  });

  it("has 23 h and 25 h local days on DST change days", () => {
    const [a, b] = localDayBounds(iso("2026-03-29T12:00:00Z"));
    expect(b - a).toBe(23 * 3600);
    const [c, d] = localDayBounds(iso("2026-10-25T12:00:00Z"));
    expect(d - c).toBe(25 * 3600);
  });

  it("keys 5-minute slots by local date and service-day index", () => {
    const s = slotAt(iso("2026-12-08T07:07:13Z"));
    expect(s).toEqual({
      start: iso("2026-12-08T07:05:00Z"),
      serviceDay: "2026-12-08",
      index: (8 * 3600 + 5 * 60) / 300,
      hour: 8,
    });
  });
});

describe("SimClock", () => {
  const fake = (start: number) => {
    let now = start;
    return { wall: () => now, tick: (ms: number) => (now += ms) };
  };

  it("follows the wall clock in live mode", () => {
    const w = fake(Date.parse("2026-12-08T10:00:00Z"));
    const c = new SimClock(w.wall);
    w.tick(5000);
    expect(c.now()).toBe(Date.parse("2026-12-08T10:00:05Z"));
    expect(c.live).toBe(true);
  });

  it("plays at ×N from a scrubbed time and snaps back to live", () => {
    const w = fake(Date.parse("2026-12-08T10:00:00Z"));
    const c = new SimClock(w.wall);
    c.scrubTo(Date.parse("2026-12-08T07:00:00Z"));
    c.setSpeed(60);
    w.tick(60_000);
    expect(c.now()).toBe(Date.parse("2026-12-08T08:00:00Z"));
    c.goLive();
    expect(c.now()).toBe(w.wall());
    expect(c.speed).toBe(1);
  });

  it("clamps scrubbing to today and stops at its end", () => {
    const w = fake(Date.parse("2026-12-08T10:00:00Z"));
    const c = new SimClock(w.wall);
    c.scrubTo(Date.parse("2026-12-01T00:00:00Z"));
    expect(c.now()).toBe(Date.parse("2026-12-07T23:00:00Z"));
    c.scrubTo(Date.parse("2026-12-08T22:59:00Z"));
    c.setSpeed(60);
    w.tick(10 * 60_000);
    expect(c.now()).toBe(Date.parse("2026-12-08T23:00:00Z") - 1);
    expect(c.speed).toBe(0);
  });

  it("uses the day of an explicit start time as the scrub range", () => {
    const w = fake(Date.parse("2026-12-06T10:00:00Z"));
    const c = new SimClock(w.wall, Date.parse("2026-12-08T07:05:00Z"));
    expect(c.now()).toBe(Date.parse("2026-12-08T07:05:00Z"));
    expect(c.bounds()[0]).toBe(Date.parse("2026-12-07T23:00:00Z"));
  });
});
