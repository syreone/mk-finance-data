/* <mk-rates kind="loan|deposit|leasing" segment="housing" currency="MKD" term="12" limit="5"> */
const API = new URL("../v1/", import.meta.url);
const HOME = new URL("../", import.meta.url).href;
const FILES = { loan: "loans", deposit: "deposits", leasing: "leasing" };
const TITLES = {
  loan: { housing: "Станбени кредити", consumer: "Потрошувачки кредити", firm: "Кредити за фирми", "": "Кредити" },
  deposit: { term: "Орочени депозити", savings: "Детско штедење", demand: "Депозити по видување", "": "Депозити" },
  leasing: { vehicle: "Лизинг на возила", equipment: "Лизинг на опрема", real_estate: "Лизинг на недвижности", "": "Лизинг" },
};
const STYLE = `
:host { display: block; font: inherit; color: inherit; }
table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
caption { text-align: start; font-weight: 600; padding-block-end: .5em; }
th, td { text-align: start; font-weight: 400; padding: .4em .75em .4em 0; border-block-end: 1px solid color-mix(in srgb, currentColor 20%, transparent); }
thead th { font-size: .875em; opacity: .75; }
a { color: inherit; }
p { margin: .6em 0 0; font-size: .8125em; opacity: .8; }`;

const cache = new Map();
const load = (path) => {
  const url = new URL(path, API).href;
  if (!cache.has(url)) {
    const request = fetch(url).then((r) => {
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return r.json();
    });
    request.catch(() => cache.delete(url));
    cache.set(url, request);
  }
  return cache.get(url);
};

const make = (tag, text, attributes = {}) => {
  const node = document.createElement(tag);
  if (text != null) node.textContent = text;
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  return node;
};
const link = (text, url) =>
  /^https?:\/\//.test(url) ? make("a", text, { href: url, target: "_blank", rel: "noopener" }) : make("span", text);
const percent = (n) => n.toLocaleString("de-DE", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + "%";
const rate = (o) =>
  o.rate_qualifier === "range" ? `${percent(o.rate)} – ${percent(o.rate_max)}` : (o.rate_qualifier === "up_to" ? "до " : "") + percent(o.rate);
// A published ЕКС that is too low for the loan's own two rates would otherwise lead the list.
const ours = (o) => o.apr_published == null || o.apr_published_too_low === true;
const apr = (o) => (ours(o) ? o.apr_estimate?.value : o.apr_published) ?? null;
const aprText = (o) => (ours(o) ? (o.apr_estimate.basis === "minimum_later_rate" ? "≥\u00a0" : "≈\u00a0") : "") + percent(apr(o));

class MkRates extends HTMLElement {
  static observedAttributes = ["kind", "segment", "currency", "term", "limit"];

  connectedCallback() {
    if (!this.shadowRoot) this.attachShadow({ mode: "open" });
    this.update();
  }

  attributeChangedCallback() {
    if (this.shadowRoot) this.update();
  }

  async update() {
    const run = (this.run = Symbol());
    const kind = FILES[this.getAttribute("kind")] ? this.getAttribute("kind") : "loan";
    const segment = this.getAttribute("segment") || "";
    try {
      const file = kind === "loan" && TITLES.loan[segment] && segment ? `loans/${segment}.json` : `${FILES[kind]}.json`;
      const [offers, institutions] = await Promise.all([load(file), load("institutions.json")]);
      if (run !== this.run) return;
      const names = new Map(institutions.items.map((i) => [i.id, i.short_name]));
      this.show(this.table(kind, segment, this.pick(offers.items, kind, segment), names));
    } catch {
      if (run === this.run) this.show(make("p", "Податоците моментално не се достапни.", { role: "status" }));
    }
  }

  pick(items, kind, segment) {
    const currency = this.getAttribute("currency");
    const term = Number(this.getAttribute("term")) || 0;
    const limit = Math.max(1, Number(this.getAttribute("limit")) || 5);
    const score = kind === "deposit" ? (o) => -o.rate : (o) => apr(o) ?? o.rate_max ?? o.rate;
    // Rates that need a very large deposit would otherwise always lead the list.
    const large = (o) => kind === "deposit" && o.amount_min > (o.currency === "EUR" ? 5000 : 300000);
    const best = new Map();
    items
      .filter((o) => !large(o) && (!segment || o.segment === segment) && (!currency || o.currency === currency) && (!term || o.term_max_months === term))
      .sort((a, b) => score(a) - score(b))
      .forEach((o) => best.has(o.institution_id) || best.set(o.institution_id, o));
    return [...best.values()].slice(0, limit);
  }

  table(kind, segment, offers, names) {
    if (!offers.length) return make("p", "Засега нема објавени понуди.");
    const withApr = offers.some((o) => apr(o) != null);
    const table = make("table");
    table.append(make("caption", TITLES[kind][segment] || TITLES[kind][""]));
    const head = table.createTHead().insertRow();
    for (const title of ["Институција", "Камата", ...(withApr ? ["ЕКС"] : []), "Рок"]) head.append(make("th", title, { scope: "col" }));
    const body = table.createTBody();
    for (const o of offers) {
      const row = body.insertRow();
      const name = make("th", null, { scope: "row" });
      name.append(link(names.get(o.institution_id) || o.institution_id, o.source_url));
      row.append(name, make("td", rate(o)));
      if (withApr) {
        const note = o.apr_published_too_low ? { title: `Наша пресметка. Објавена ЕКС: ${percent(o.apr_published)}` } : {};
        row.append(make("td", apr(o) == null ? "–" : aprText(o), note));
      }
      row.append(make("td", o.term_max_months ? `${o.term_max_months} мес.` : "–"));
    }
    return table;
  }

  show(content) {
    const credit = make("p", "Податоци: ");
    credit.append(link("mk-finance-data", HOME), " · ", link("врска", "https://vrska.mk"));
    this.shadowRoot.replaceChildren(make("style", STYLE), content, credit);
  }
}

customElements.get("mk-rates") || customElements.define("mk-rates", MkRates);
