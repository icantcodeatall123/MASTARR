import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";

export type ThemePreference = "dark" | "light" | "system";

/** The accent colors (index.css data-palette): blue is Mastarr's own. */
export const PALETTES = [
  { id: "blue", label: "Blue", swatch: "#0071e3" },
  { id: "indigo", label: "Indigo", swatch: "#5b50f0" },
  { id: "teal", label: "Teal", swatch: "#008577" },
  { id: "rose", label: "Rose", swatch: "#d81b60" },
  { id: "ember", label: "Ember", swatch: "#d9480f" },
  { id: "graphite", label: "Graphite", swatch: "#48484a" },
] as const;

export type Palette = (typeof PALETTES)[number]["id"];

const STORAGE_KEY = "mastarr.theme";
const PALETTE_KEY = "mastarr.palette";

interface ThemeContextValue {
  preference: ThemePreference;
  resolved: "dark" | "light";
  setPreference: (pref: ThemePreference) => void;
  palette: Palette;
  setPalette: (palette: Palette) => void;
}

const ThemeContext = createContext<ThemeContextValue | null>(null);

function readPreference(): ThemePreference {
  try {
    const value = localStorage.getItem(STORAGE_KEY);
    if (value === "light" || value === "dark" || value === "system") return value;
  } catch {
    /* storage unavailable */
  }
  return "dark";
}

function readPalette(): Palette {
  try {
    const value = localStorage.getItem(PALETTE_KEY);
    if (PALETTES.some((p) => p.id === value)) return value as Palette;
  } catch {
    /* storage unavailable */
  }
  return "blue";
}

function systemDark(): boolean {
  return window.matchMedia("(prefers-color-scheme: dark)").matches;
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [preference, setPref] = useState<ThemePreference>(readPreference);
  const [systemIsDark, setSystemIsDark] = useState(systemDark);
  const [palette, setPaletteState] = useState<Palette>(readPalette);

  useEffect(() => {
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => setSystemIsDark(mq.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  const resolved = preference === "system" ? (systemIsDark ? "dark" : "light") : preference;

  useEffect(() => {
    document.documentElement.classList.toggle("dark", resolved === "dark");
    document.querySelector('meta[name="theme-color"]')?.setAttribute("content", resolved === "dark" ? "#161617" : "#f5f5f7");
  }, [resolved]);

  useEffect(() => {
    if (palette === "blue") delete document.documentElement.dataset.palette;
    else document.documentElement.dataset.palette = palette;
  }, [palette]);

  const setPalette = useCallback((next: Palette) => {
    setPaletteState(next);
    try {
      localStorage.setItem(PALETTE_KEY, next);
    } catch {
      /* storage unavailable */
    }
  }, []);

  const setPreference = useCallback((pref: ThemePreference) => {
    setPref(pref);
    try {
      localStorage.setItem(STORAGE_KEY, pref);
    } catch {
      /* storage unavailable */
    }
  }, []);

  return <ThemeContext.Provider value={{ preference, resolved, setPreference, palette, setPalette }}>{children}</ThemeContext.Provider>;
}

export function useTheme() {
  const ctx = useContext(ThemeContext);
  if (!ctx) throw new Error("useTheme must be used inside ThemeProvider");
  return ctx;
}
