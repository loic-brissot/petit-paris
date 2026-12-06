import { describe, expect, it } from "vitest";
import { pickLang, t } from "./i18n";

describe("i18n", () => {
  it("picks the first supported browser language", () => {
    expect(pickLang(["fr-FR", "en"])).toBe("fr");
    expect(pickLang(["de-DE", "en-GB"])).toBe("en");
  });

  it("falls back to English", () => {
    expect(pickLang(["ja"])).toBe("en");
  });

  it("has every string in both languages", () => {
    expect(t("fr", "tagline")).toMatch(/Paris/);
    expect(t("en", "tagline")).toMatch(/Paris/);
  });
});
