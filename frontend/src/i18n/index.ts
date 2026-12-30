/**
 * The app's languages (Settings > General for everyone, the profile page for each person).
 *
 * The UI is written in English. A language's dictionary (`<code>.json`, English -> translation, loaded only when
 * that language is on) is applied to what React renders: text, placeholders, titles and aria-labels whose English
 * matches an entry, including entries with {0}, {1}... standing for a number or a name. React keeps rendering English
 * and the translation is put back over each change. `tools/extract-strings.mjs` lists the English (strings.json);
 * text that isn't listed (titles, names, server messages) stays as it is, and the User Guide stays in English.
 */

export type LanguageCode = "en" | "zh" | "hi" | "es" | "ar" | "fr" | "bn" | "pt" | "ru" | "ur" | "fa";

export interface Language {
  code: LanguageCode;
  name: string; // in English
  native: string;
  rtl?: boolean;
}

// The ten most spoken languages, and Persian
export const LANGUAGES: Language[] = [
  { code: "en", name: "English", native: "English" },
  { code: "zh", name: "Chinese", native: "中文" },
  { code: "hi", name: "Hindi", native: "हिन्दी" },
  { code: "es", name: "Spanish", native: "Español" },
  { code: "ar", name: "Arabic", native: "العربية", rtl: true },
  { code: "fr", name: "French", native: "Français" },
  { code: "bn", name: "Bengali", native: "বাংলা" },
  { code: "pt", name: "Portuguese", native: "Português" },
  { code: "ru", name: "Russian", native: "Русский" },
  { code: "ur", name: "Urdu", native: "اردو", rtl: true },
  { code: "fa", name: "Persian", native: "فارسی", rtl: true },
];

export const isLanguage = (value: unknown): value is LanguageCode => typeof value === "string" && LANGUAGES.some((l) => l.code === value);

const STORED = "mastarr.language";
const ATTRIBUTES = ["placeholder", "title", "aria-label"];
const SKIP = new Set(["SCRIPT", "STYLE", "TEXTAREA", "CODE", "PRE", "NOSCRIPT"]);

interface Pattern {
  re: RegExp;
  out: string;
  hint: string; // the longest bit of fixed text: patterns are only tried on text containing it
  fixed: number; // letters of fixed text: more specific patterns are tried first
}

// A pattern with this little fixed text ("{0} and {1}") only matches when every hole is a short value, so it can't
// swallow a sentence that merely contains the word.
const WEAK_PATTERN = 8;
const SHORT_VALUE_WORDS = 3;

interface Dictionary {
  exact: Map<string, string>;
  patterns: Pattern[];
}

const loaders = import.meta.glob<{ default: Record<string, string> }>(["./*.json", "!./strings.json"]);

let active: LanguageCode = "en";
let dictionary: Dictionary | null = null;
let observer: MutationObserver | null = null;
// What a text node or attribute was last set to by us, so our own change isn't translated again
const doneText = new WeakMap<Node, string>();
const doneAttr = new WeakMap<Element, Map<string, string>>();

function escape(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function compile(entries: Record<string, string>): Dictionary {
  const exact = new Map<string, string>();
  const patterns: Pattern[] = [];
  for (const [english, translated] of Object.entries(entries)) {
    if (!translated || translated === english) continue;
    if (/\{\d+\}/.test(english)) {
      const source = escape(english).replace(/\\\{(\d+)\\\}/g, "(?<g$1>.*?)"); // empty too: "1 movie{1}"
      const parts = english.split(/\{\d+\}/);
      const hint = [...parts].sort((a, b) => b.length - a.length)[0].trim();
      const fixed = parts.join("").replace(/[^\p{L}]/gu, "").length;
      patterns.push({ re: new RegExp(`^${source}$`, "s"), out: translated, hint, fixed });
    } else {
      exact.set(english, translated);
    }
  }
  patterns.sort((a, b) => b.fixed - a.fixed);
  return { exact, patterns };
}

function plausible(p: Pattern, groups: Record<string, string>): boolean {
  if (p.fixed >= WEAK_PATTERN) return true;
  return Object.values(groups).every((value) => value.trim().split(/\s+/).length <= SHORT_VALUE_WORDS);
}

function translate(text: string): string | null {
  if (!dictionary) return null;
  const trimmed = text.trim();
  if (!trimmed || trimmed.length > 600) return null;
  let found = dictionary.exact.get(trimmed) ?? null;
  if (found === null) {
    for (const p of dictionary.patterns) {
      if (p.hint && !trimmed.includes(p.hint)) continue;
      const m = p.re.exec(trimmed);
      if (m?.groups && plausible(p, m.groups)) {
        const groups = m.groups;
        found = p.out.replace(/\{(\d+)\}/g, (_, n: string) => {
          const value = groups[`g${n}`] ?? "";
          return dictionary?.exact.get(value.trim()) ?? value;
        });
        break;
      }
    }
  }
  if (found === null) return null;
  const start = text.indexOf(trimmed);
  return text.slice(0, start) + found + text.slice(start + trimmed.length);
}

function skipped(node: Node): boolean {
  for (let el: Node | null = node.parentNode; el && el.nodeType === 1; el = el.parentNode) {
    const element = el as Element;
    if (SKIP.has(element.tagName) || element.hasAttribute("data-no-translate") || (element as HTMLElement).isContentEditable) return true;
  }
  return false;
}

function doText(node: Node): void {
  const value = node.nodeValue ?? "";
  if (doneText.get(node) === value || skipped(node)) return;
  const translated = translate(value);
  if (translated !== null && translated !== value) {
    doneText.set(node, translated);
    node.nodeValue = translated;
  }
}

function doAttributes(element: Element): void {
  if (element.hasAttribute("data-no-translate")) return;
  for (const name of ATTRIBUTES) {
    const value = element.getAttribute(name);
    if (!value) continue;
    const done = doneAttr.get(element);
    if (done?.get(name) === value) continue;
    const translated = translate(value);
    if (translated !== null && translated !== value) {
      const map = done ?? new Map<string, string>();
      map.set(name, translated);
      doneAttr.set(element, map);
      element.setAttribute(name, translated);
    }
  }
}

function walk(root: Node): void {
  if (root.nodeType === 3) {
    doText(root);
    return;
  }
  if (root.nodeType !== 1 && root.nodeType !== 11) return;
  if (root.nodeType === 1) {
    if (SKIP.has((root as Element).tagName)) return;
    doAttributes(root as Element);
  }
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (node.nodeType === 3) doText(node);
    else doAttributes(node as Element);
  }
}

function start(): void {
  observer?.disconnect();
  walk(document.body);
  observer = new MutationObserver((records) => {
    for (const r of records) {
      if (r.type === "characterData") doText(r.target);
      else if (r.type === "attributes") doAttributes(r.target as Element);
      else r.addedNodes.forEach(walk);
    }
  });
  observer.observe(document.body, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ATTRIBUTES });
}

function storedLanguage(): LanguageCode | null {
  try {
    const value = localStorage.getItem(STORED);
    return isLanguage(value) ? value : null;
  } catch {
    return null;
  }
}

/** The language in use now. */
export function currentLanguage(): LanguageCode {
  return active;
}

/** Switch the app to `code`: its dictionary is loaded and applied to the page (English: nothing to apply). Going back
 * from another language to English reloads the page, since the English isn't kept. */
export async function setLanguage(code: LanguageCode): Promise<void> {
  try {
    localStorage.setItem(STORED, code);
  } catch {
    // private window: it just isn't remembered
  }
  if (code === active) return;
  const language = LANGUAGES.find((l) => l.code === code) ?? LANGUAGES[0];
  document.documentElement.lang = language.code;
  document.documentElement.dataset.script = language.rtl ? "rtl" : "ltr";
  if (code === "en") {
    if (dictionary) window.location.reload();
    active = "en";
    return;
  }
  const loader = loaders[`./${code}.json`];
  if (!loader) return;
  const entries = (await loader()).default;
  const wasTranslated = dictionary !== null;
  active = code;
  dictionary = compile(entries);
  if (wasTranslated) {
    window.location.reload(); // from one translation to another: start from English
    return;
  }
  start();
}

/** Before the first render: the language last used in this browser, so the page doesn't start in English. */
export function startStoredLanguage(): void {
  const code = storedLanguage();
  if (code && code !== "en") void setLanguage(code);
}

/** For text made outside the DOM (document.title, alerts): its translation, or the English. */
export function t(english: string): string {
  return translate(english) ?? english;
}
