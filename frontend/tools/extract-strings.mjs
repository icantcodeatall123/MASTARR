// Collects the UI's English text for translation (src/i18n): JSX text, string literals that read as words, template
// literals (their ${...} parts become {0}, {1}, ...), and the settings titles the API sends. Run with
//   node frontend/tools/extract-strings.mjs
// It rewrites src/i18n/strings.json (sorted); translations live in src/i18n/<language>.json, keyed by the same text.
import { readFileSync, readdirSync, statSync, writeFileSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("..", import.meta.url));
const src = join(root, "src");
const backend = join(root, "..", "backend", "mastarr");

function files(dir, ext) {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return name === "i18n" || name === "guide" ? [] : files(path, ext);
    return ext.some((e) => name.endsWith(e)) ? [path] : [];
  });
}

// Tailwind classes, paths, keys and code don't need translating
const CODE = /(^|\s)(flex|grid|text-|bg-|p[xytblr]?-\d|m[xytblr]?-|w-|h-|size-|rounded|border|gap-|items-|justify-|font-|truncate|hidden|block|inline|absolute|relative|shadow|opacity|transition|hover:|focus|sm:|md:|lg:|xl:|dark:|group|peer|data-|aria-|tabular|tracking|leading|overflow|min-|max-|col-|row-|space-|divide|ring|outline|cursor|select-|shrink|grow|animate|fill-|stroke-|z-|top-|left-|right-|bottom-|inset|order-|self-|place-|object-|aspect|line-clamp|sr-only|whitespace|break-)/;
const WORDS = /[A-Za-z]{2,}/;

function keep(text) {
  const t = text.replace(/\s+/g, " ").trim();
  if (t.length < 2 || t.length > 400 || !WORDS.test(t)) return null;
  if (CODE.test(t) || /^(https?:|\/|#|\.|@|--|\w+\.\w+\(|[a-z]+[A-Z]\w*$|[a-z0-9_]+$|[A-Z0-9_]+$)/.test(t)) return null;
  if (/[{}<>=;]|=>|\b(const|return|import|function)\b/.test(t)) return null;
  if (/^[a-z][\w-]*(\/[\w-]+)+$/.test(t) || /^[\w.-]+\.(tsx?|jsx?|py|json|svg|png|jpg|css|md)$/.test(t)) return null;
  if (/[`$\\]|\?\.|&&|\|\||\(["'`]|\b(interface|type) [A-Z]|gradient\(|rgba?\(|^#|^[A-Z][a-z]+\/[A-Za-z_]+$/.test(t)) return null;
  if (/^[a-z]+(\.[a-zA-Z]+)+$/.test(t) || /^[\w]+[-_][\w-]*$/.test(t) || /^\(?prefers-/.test(t)) return null;
  if (/^[)(:,.;\s]|[(:]$/.test(t) && !/^\(/.test(t)) return null;
  if (/\$\{|\?\s|\s\?|[[\]]|^\(\w+[:.,)]|\)\)|\w\(|^[A-Z][a-z]+(?:[A-Z][a-z0-9]+)+$|^(Arrow|Alt\+)/.test(t)) return null; // code, component names, keys
  return t;
}

const found = new Set();
const add = (s) => {
  const t = keep(s);
  if (t) found.add(t);
};

for (const path of files(src, [".tsx", ".ts"])) {
  const code = readFileSync(path, "utf8")
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/^\s*\/\/.*$/gm, "")
    .replace(/keywords:\s*\[[^\]]*\]/g, ""); // the command palette's search words aren't shown
  // JSX text between tags
  for (const m of code.matchAll(/>([^<>{}]+)</g)) add(m[1]);
  // JSX text before or after an expression: >Text {x}< and >{x} text<
  for (const m of code.matchAll(/>([^<>{}]*[A-Za-z][^<>{}]*)\{/g)) add(m[1]);
  for (const m of code.matchAll(/\}([^<>{}]*[A-Za-z][^<>{}]*)</g)) add(m[1]);
  // "string" and 'string' literals outside className
  for (const m of code.matchAll(/(className=|cn\(|clsx\()?(["'])((?:(?!\2)[^\\\n]|\\.)*)\2/g)) {
    if (!m[1]) add(m[3]);
  }
  // `template ${literals}` -> "template {0} literals"
  for (const m of code.matchAll(/`((?:[^`\\]|\\.)*)`/g)) {
    let i = 0;
    const text = m[1].replace(/\$\{(?:[^{}]|\{[^{}]*\})*\}/g, () => `{${i++}}`);
    if (i > 0 && /[A-Za-z]{3,}/.test(text.replace(/\{\d+\}/g, ""))) {
      const t = text.replace(/\s+/g, " ").trim();
      if (!CODE.test(t) && !/^[/?#.&]|[<>=;]|^\{\d+\}$/.test(t) && !/^[\w./{}:-]+$/.test(t)) found.add(t);
    }
  }
}

// What the API sends for the settings forms: field titles, option labels, schedule names
for (const path of [join(backend, "settings", "sections.py"), join(backend, "indexers", "settings.py"), join(backend, "downloadclients", "settings.py"), join(backend, "schedules.py")]) {
  const code = readFileSync(path, "utf8");
  for (const m of code.matchAll(/title="([^"]+)"/g)) add(m[1]);
  for (const m of code.matchAll(/"enum_labels":\s*\{([^}]*)\}/g)) for (const v of m[1].matchAll(/:\s*"([^"]+)"/g)) add(v[1]);
}
for (const m of readFileSync(join(backend, "schedules.py"), "utf8").matchAll(/Schedule\(\s*"[^"]+",\s*"([^"]+)",\s*"([^"]+)"/g)) {
  add(m[1]);
  add(m[2]);
}

const list = [...found].sort((a, b) => a.localeCompare(b));
writeFileSync(join(src, "i18n", "strings.json"), JSON.stringify(list, null, 1) + "\n");
console.log(`${list.length} strings from ${relative(root, src)}`);
