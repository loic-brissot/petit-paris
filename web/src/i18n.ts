// UI strings, FR + EN. The browser language picks the default; `?lang=` overrides.
const strings = {
  fr: {
    tagline: "Paris en miniature, en (presque) temps réel.",
    loading: "Chargement de la ville…",
    loadError: "Impossible de charger la ville. Réessayez plus tard.",
    demoData: "Données de démonstration : la ville réelle arrive bientôt.",
    xray: "Vue souterraine (métro, RER)",
  },
  en: {
    tagline: "Paris in miniature, (almost) live.",
    loading: "Loading the city…",
    loadError: "Couldn't load the city. Please try again later.",
    demoData: "Demo data: the real city is coming soon.",
    xray: "Underground view (metro, RER)",
  },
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
