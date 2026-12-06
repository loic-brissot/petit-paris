// UI strings, FR + EN. The browser language picks the default; `?lang=` or the FR/EN switch override.
const strings = {
  fr: {
    tagline: "Paris en miniature, en (presque) temps réel.",
    loading: "Chargement de la ville…",
    loadError: "Impossible de charger la ville. Réessayez plus tard.",
    demoData: "Données de démonstration : la ville réelle arrive bientôt.",
    xray: "Vue souterraine (métro, RER)",
    live: "En direct",
    goLive: "Revenir au direct",
    pause: "Pause",
    speed: "Vitesse ×{n}",
    timeSlider: "Heure de la simulation",
    follow: "Suivre",
    following: "Suivi",
    close: "Fermer",
    credits: "Sources et licences",
    quality: "Qualité graphique",
    qualityAuto: "Auto",
    low: "Basse",
    medium: "Moyenne",
    high: "Haute",
    otherLang: "English",
    otherLangLabel: "Switch to English",
    dataAge: "Données Vélib' d'il y a {n} min",
    noVelib: "Vélib' indisponible : horaires et trafic simulé seulement.",
    metro: "Métro",
    rer: "RER",
    car: "Voiture",
    taxi: "Taxi",
    van: "Utilitaire",
    bike: "Vélo",
    velib: "Vélib'",
    station: "Station Vélib'",
    mech: "Vélib' mécanique",
    ebike: "Vélib' électrique",
    f_line: "Ligne",
    f_headsign: "Direction",
    f_nextStop: "Prochain arrêt",
    f_eta: "Dans",
    f_atStop: "À quai",
    f_delay: "Horaires",
    v_schedule: "théoriques",
    f_from: "Départ",
    f_to: "Arrivée",
    f_guess: "Destination",
    v_guess: "estimée",
    f_speed: "Vitesse",
    f_remaining: "Reste",
    f_mech: "Mécaniques",
    f_ebike: "Électriques",
    f_docks: "Places libres",
    unknown: "inconnu",
    yes: "oui",
    min: "{n} min",
    lessMin: "< 1 min",
    kmh: "{n} km/h",
    m: "{n} m",
    km: "{n} km",
    aboutTitle: "Petit Paris",
    about:
      "Une maquette de Paris animée par les données ouvertes : métros et RER selon les horaires, Vélib' d'après les stations en direct, et un trafic ambiant simulé. Personne n'est suivi : chaque voiture, vélo et piéton est tiré au hasard, le même pour tout le monde.",
    sourcesTitle: "Données",
    codeLicence: "Code sous licence MIT.",
    kbTitle: "Clavier",
    kbLayout: "Disposition du clavier",
    kbForward: "Avancer",
    kbBack: "Reculer",
    kbLeft: "Gauche",
    kbRight: "Droite",
    kbRotL: "Tourner à gauche",
    kbRotR: "Tourner à droite",
    kbTiltUp: "Incliner",
    kbTiltDown: "Redresser",
    kbZoom: "Zoom : + / −",
  },
  en: {
    tagline: "Paris in miniature, (almost) live.",
    loading: "Loading the city…",
    loadError: "Couldn't load the city. Please try again later.",
    demoData: "Demo data: the real city is coming soon.",
    xray: "Underground view (metro, RER)",
    live: "Live",
    goLive: "Back to live",
    pause: "Pause",
    speed: "Speed ×{n}",
    timeSlider: "Simulation time",
    follow: "Follow",
    following: "Following",
    close: "Close",
    credits: "Sources and licences",
    quality: "Graphics quality",
    qualityAuto: "Auto",
    low: "Low",
    medium: "Medium",
    high: "High",
    otherLang: "Français",
    otherLangLabel: "Passer en français",
    dataAge: "Vélib' data from {n} min ago",
    noVelib: "Vélib' unavailable: timetables and simulated traffic only.",
    metro: "Metro",
    rer: "RER",
    car: "Car",
    taxi: "Taxi",
    van: "Van",
    bike: "Bike",
    velib: "Vélib'",
    station: "Vélib' station",
    mech: "Mechanical Vélib'",
    ebike: "Electric Vélib'",
    f_line: "Line",
    f_headsign: "To",
    f_nextStop: "Next stop",
    f_eta: "In",
    f_atStop: "At the platform",
    f_delay: "Times",
    v_schedule: "scheduled",
    f_from: "From",
    f_to: "To",
    f_guess: "Destination",
    v_guess: "estimated",
    f_speed: "Speed",
    f_remaining: "Left",
    f_mech: "Mechanical",
    f_ebike: "Electric",
    f_docks: "Free docks",
    unknown: "unknown",
    yes: "yes",
    min: "{n} min",
    lessMin: "< 1 min",
    kmh: "{n} km/h",
    m: "{n} m",
    km: "{n} km",
    aboutTitle: "Petit Paris",
    about:
      "A model of Paris animated by open data: metro and RER trains from the timetables, Vélib' bikes from the live stations, and simulated ambient traffic. Nobody is tracked: every car, bike and pedestrian is drawn at random, the same for everyone.",
    sourcesTitle: "Data",
    codeLicence: "Code under the MIT licence.",
    kbTitle: "Keyboard",
    kbLayout: "Keyboard layout",
    kbForward: "Forward",
    kbBack: "Back",
    kbLeft: "Left",
    kbRight: "Right",
    kbRotL: "Rotate left",
    kbRotR: "Rotate right",
    kbTiltUp: "Tilt up",
    kbTiltDown: "Tilt down",
    kbZoom: "Zoom: + / −",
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

export const t = (
  lang: Lang,
  key: Key,
  vars?: Record<string, string | number>,
): string => {
  let s: string = strings[lang][key];
  if (vars)
    for (const [k, v] of Object.entries(vars))
      s = s.replace(`{${k}}`, String(v));
  return s;
};

export const hasKey = (k: string): k is Key => k in strings.fr;

/** Data sources shown in the credits panel (DATA_LICENSE.md). */
export const SOURCES: {
  name: string;
  data: Record<Lang, string>;
  licence: string;
  url: string;
}[] = [
  {
    name: "© OpenStreetMap contributors",
    data: { fr: "Rues, eau, parcs, rail", en: "Streets, water, parks, rail" },
    licence: "ODbL 1.0",
    url: "https://www.openstreetmap.org/copyright",
  },
  {
    name: "© Apur",
    data: {
      fr: "Emprises, époques et toitures des bâtiments",
      en: "Building footprints, era, roof type",
    },
    licence: "ODbL 1.0",
    url: "https://opendata.apur.org/",
  },
  {
    name: "© IGN BD TOPO",
    data: { fr: "Hauteurs des bâtiments", en: "Building heights" },
    licence: "Licence Ouverte 2.0",
    url: "https://geoservices.ign.fr/bdtopo",
  },
  {
    name: "© Île-de-France Mobilités",
    data: {
      fr: "Horaires (GTFS), profils de validation, référentiel arrêts et lignes",
      en: "Timetables (GTFS), validation profiles, stops and lines reference",
    },
    licence: "ODbL 1.0 / Licence Ouverte 2.0",
    url: "https://data.iledefrance-mobilites.fr/",
  },
  {
    name: "© Ville de Paris",
    data: {
      fr: "Disponibilité Vélib' (GBFS), comptages routiers et vélo",
      en: "Vélib' availability (GBFS), road and bike counters",
    },
    licence: "ODbL 1.0",
    url: "https://opendata.paris.fr/",
  },
  {
    name: "Weather data by Open-Meteo.com",
    data: { fr: "Météo", en: "Weather" },
    licence: "CC BY 4.0",
    url: "https://open-meteo.com/",
  },
];
