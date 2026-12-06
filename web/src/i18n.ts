const strings = {
  fr: { tagline: "Paris en miniature — bientôt en (presque) temps réel." },
  en: { tagline: "Paris in miniature — (almost) live, coming soon." },
} as const;

export type Lang = keyof typeof strings;
export type Key = keyof (typeof strings)["fr"];

export function pickLang(languages: readonly string[]): Lang {
  for (const l of languages) {
    const base = l.toLowerCase().split("-")[0];
    if (base === "fr" || base === "en") return base;
  }
  return "en";
}

export const t = (lang: Lang, key: Key): string => strings[lang][key];
