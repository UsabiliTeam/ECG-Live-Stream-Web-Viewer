// Page language and texts (German / English). The texts live in i18n.json, one object per language with the same keys.
//   lang                 'de' | 'en': ?lang=de|en in the address if given, else the first of the browser's preferred languages
//                        that we have, else English
//   browserLang          the language the browser's preferences give (what lang is without ?lang)
//   t(key, params)       the text; {name} placeholders are filled from params (numbers formatted for the language).
//                        An unknown key throws: tests/test_i18n.py checks that every key used exists in every language.
//   problemText(p)       text of a server problem {code, params} (problems.py)
//   applyI18n(root)      fills elements marked data-i18n="key" (text), data-i18n-html="key" (our own markup from i18n.json),
//                        data-i18n-<attr>="key" (aria-label, title, placeholder)
export const LANGS = ["de", "en"];
export const LANG_NAMES = { de: "Deutsch", en: "English" };

const TEXTS = await (await fetch("/static/i18n.json", { cache: "no-cache" })).json();

function fromBrowser() {
  for (const l of navigator.languages?.length ? navigator.languages : [navigator.language || ""]) {
    const primary = l.toLowerCase().split("-")[0];
    if (LANGS.includes(primary)) return primary;
  }
  return "en";
}

export const browserLang = fromBrowser();
const requested = new URLSearchParams(location.search).get("lang");     // an unknown value: the view reports it
export const lang = LANGS.includes(requested) ? requested : browserLang;
document.documentElement.lang = lang;
const numbers = new Intl.NumberFormat(lang, { maximumFractionDigits: 1, useGrouping: false });

export function fmt(n) {
  return numbers.format(n);
}

export function t(key, params = {}) {
  const text = TEXTS[lang][key];
  if (text === undefined) throw new Error(`no ${lang} text for '${key}'`);
  return text.replace(/\{(\w+)\}/g, (m, name) => {
    if (!(name in params)) throw new Error(`text '${key}' needs {${name}}`);
    const v = params[name];
    return typeof v === "number" ? fmt(v) : String(v);
  });
}

export function problemText(p) {
  return t(`problem.${p.code}`, p.params || {});
}

export function applyI18n(root = document) {
  for (const e of root.querySelectorAll("[data-i18n]")) e.textContent = t(e.dataset.i18n);
  for (const e of root.querySelectorAll("[data-i18n-html]")) e.innerHTML = t(e.dataset.i18nHtml);
  for (const attr of ["aria-label", "title", "placeholder"]) {
    for (const e of root.querySelectorAll(`[data-i18n-${attr}]`)) e.setAttribute(attr, t(e.getAttribute(`data-i18n-${attr}`)));
  }
}
