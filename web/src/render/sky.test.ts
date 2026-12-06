import { describe, expect, it } from "vitest";
import { parseWeather } from "../data/formats";
import { litShare, weatherLook } from "./sky";

const w = (current: Record<string, number | null>) =>
  parseWeather({
    schema: 1,
    fetched: 1796735400,
    current: {
      time: 1796735100,
      interval: 900,
      temperature_2m: 8,
      precipitation: 0,
      cloud_cover: 50,
      visibility: 20000,
      weather_code: 3,
      is_day: 1,
      ...current,
    },
  });

describe("weatherLook", () => {
  it("maps cloud cover and visibility", () => {
    expect(weatherLook(w({}))).toEqual({
      cloud: 0.5,
      rain: 0,
      snow: false,
      visibility: 20000,
    });
  });
  it("shows rain for rain codes even with 0 mm, snow for snow codes", () => {
    expect(weatherLook(w({ weather_code: 61 })).rain).toBeGreaterThan(0);
    expect(weatherLook(w({ weather_code: 73 }))).toMatchObject({ snow: true });
    expect(weatherLook(w({ precipitation: 3.2 })).rain).toBe(3.2);
  });
  it("tolerates nulls", () => {
    const l = weatherLook(
      w({ cloud_cover: null, visibility: null, weather_code: null }),
    );
    expect(l.visibility).toBe(30000);
    expect(l.cloud).toBeCloseTo(0.1);
  });
});

describe("litShare", () => {
  it("peaks in the evening and is continuous", () => {
    expect(litShare(19.5)).toBeGreaterThan(litShare(3));
    for (let h = 0; h < 24; h += 0.25)
      expect(Math.abs(litShare(h + 0.25) - litShare(h))).toBeLessThan(0.1);
  });
});
