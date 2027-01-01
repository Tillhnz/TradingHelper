import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "../api.js";
import CompareChart from "../components/CompareChart.jsx";
import Icon from "../components/Icon.jsx";
import SymbolSearch from "../components/SymbolSearch.jsx";
import { ErrorText, Loading } from "../components/ui.jsx";
import { money, num, pct, tone } from "../fmt.js";
import { SERIES } from "../theme.js";

/* Aktien und ETFs vergleichen – als Entscheidungshilfe, z. B. welcher ETF ins Altersvorsorgedepot (AVD) soll.
   Rendite mit/ohne wiederangelegte Ausschüttungen und vor/nach laufenden Kosten, Risiko, Sparplan mit Zulage,
   Warnungen (Klumpen, Länder-/Branchenfokus, Kosten, Fondsgröße) und eine Einschätzung der AVD-Eignung. */

const PERIODS = [["1y", "1 J"], ["2y", "2 J"], ["3y", "3 J"], ["5y", "5 J"], ["10y", "10 J"]];
const VIEWS = [
  ["total", "Mit Ausschüttungen", "Ausschüttungen am Ex-Tag wieder angelegt (Gesamtrendite) – nach laufenden Kosten, so wie du sie bekommst"],
  ["price", "Nur Kurs", "Ausschüttungen werden nicht wieder angelegt – so sieht ein ausschüttender ETF im Kurschart aus"],
  ["gross", "Vor Kosten", "Gesamtrendite, als gäbe es keine laufenden Kosten (TER zurückgerechnet) – der Abstand zu „Mit Ausschüttungen“ ist, was die TER gekostet hat"],
];
const POPULAR = [
  ["IE00B4L5Y983.GTX", "MSCI World"], ["IE00BK5BQT80.GTX", "FTSE All-World"], ["IE00B6R52259.GTX", "MSCI ACWI"],
  ["IE00B5BMR087.GTX", "S&P 500"], ["IE00BKM4GZ66.GTX", "Emerging Markets IMI"], ["LU0908500753.GTX", "Stoxx Europe 600"],
];
const KEY = "tradehelper_compare";
const LVL = { bad: "alert", warn: "alert", info: "info", good: "check" };
const color = (i) => SERIES[i % SERIES.length];
const eur0 = (v) => (v == null ? "–" : `${num(v, 0)} €`);
/* „iShares Core MSCI World UCITS ETF USD (Acc)“ → „iShares Core MSCI World“ */
export function shortName(n) {
  if (!n) return n;
  const s = n.replace(/\b(UCITS|ETF|Fund|Inc\.?|SE|AG|plc|N\.?V\.?)\b/gi, " ").replace(/\((acc|dist|d|c)\)/gi, " ")
    .replace(/\b(USD|EUR|GBP)\b/g, " ").replace(/\b(Acc|Dist|Accumulating|Distributing|Accumulation)\b/gi, " ")
    .replace(/\b[0-9][CD]\b/g, " ").replace(/\(\s*\)/g, " ").replace(/\s+[.,]/g, "").replace(/\s*[-–,]\s*$/, "").replace(/\s+/g, " ").trim().replace(/[\s,–-]+$/, "");
  return s.length >= 3 ? s : n;
}

function load() {
  try { return JSON.parse(localStorage.getItem(KEY) || "{}"); } catch { return {}; }
}

function Row({ label, hint, items, get, fmt = (v) => v ?? "–", best, cls }) {
  const vals = items.map(get);
  const nums = vals.filter((v) => typeof v === "number");
  const top = best && nums.length > 1 ? (best === "max" ? Math.max(...nums) : Math.min(...nums)) : null;
  return (
    <tr>
      <th scope="row" title={hint}>{label}{hint && <Icon name="info" />}</th>
      {vals.map((v, i) => (
        <td key={items[i].symbol} className={`num ${cls ? cls(v) : ""} ${top != null && v === top ? "best" : ""}`}>{fmt(v, items[i])}</td>
      ))}
    </tr>
  );
}

export default function Vergleich() {
  const [params, setParams] = useSearchParams();
  const saved = useMemo(load, []);
  const [symbols, setSymbols] = useState(() => (params.get("w") ? params.get("w").split(",") : saved.symbols || ["IE00B4L5Y983.GTX", "IE00BK5BQT80.GTX"]));
  const [names, setNames] = useState(saved.names || {});
  const [period, setPeriod] = useState(params.get("z") || saved.period || "5y");
  const [view, setView] = useState(saved.view || "total");
  const [monthly, setMonthly] = useState(saved.monthly ?? 150);
  const [subsidy, setSubsidy] = useState(saved.subsidy ?? true);
  const [terOv, setTerOv] = useState(saved.terOv || {});
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [adding, setAdding] = useState(false);

  useEffect(() => {
    try { localStorage.setItem(KEY, JSON.stringify({ symbols, names, period, view, monthly, subsidy, terOv })); } catch { /* egal */ }
    setParams({ w: symbols.join(","), z: period }, { replace: true });
  }, [symbols, names, period, view, monthly, subsidy, terOv, setParams]);

  const terParam = Object.entries(terOv).filter(([k, v]) => symbols.includes(k) && v !== "" && v != null).map(([k, v]) => `${k}:${v}`).join(",");

  useEffect(() => {
    if (!symbols.length) { setData(null); return undefined; }
    let live = true;
    const id = setTimeout(async () => {
      setLoading(true);
      setError("");
      try {
        const r = await api.get(`/compare?symbols=${encodeURIComponent(symbols.join(","))}&period=${period}&monthly=${Number(monthly) || 0}&subsidy=${subsidy}&ter=${encodeURIComponent(terParam)}`);
        if (live) setData(r);
      } catch (e) {
        if (live) setError(e.message);
      } finally {
        if (live) setLoading(false);
      }
    }, 400);
    return () => { live = false; clearTimeout(id); };
  }, [symbols, period, monthly, subsidy, terParam]);

  const items = useMemo(() => (data?.items || []).slice().sort((a, b) => symbols.indexOf(a.symbol) - symbols.indexOf(b.symbol)), [data, symbols]);
  const colorOf = (sym) => color(symbols.indexOf(sym));
  const series = useMemo(() => items.map((i) => ({ id: i.symbol, label: shortName(i.name), color: colorOf(i.symbol), values: data.curves[view][i.symbol] || [] })),
    [items, data, view]);

  function add(r) {
    if (symbols.includes(r.symbol) || symbols.length >= 6) return;
    setSymbols([...symbols, r.symbol]);
    if (r.name) setNames({ ...names, [r.symbol]: r.name });
    setAdding(false);
  }
  const remove = (s) => setSymbols(symbols.filter((x) => x !== s));
  const label = (s) => shortName(items.find((i) => i.symbol === s)?.name || names[s] || POPULAR.find(([p]) => p === s)?.[1] || s);
  const m = (i) => i.metrics[view] || {};
  const plan = (i) => i.plan[view === "price" ? "price" : "total"] || {};
  const yearsAll = useMemo(() => [...new Set(items.flatMap((i) => Object.keys(i.yearly[view === "price" ? "price" : "total"] || {})))].sort(), [items, view]);

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Vergleich</h1>
          <p className="muted">Aktien und ETFs nebeneinander: Rendite mit Ausschüttungen und nach Kosten, Risiko, Sparplan mit Zulage – und
            was fürs Altersvorsorgedepot dagegen spricht.</p>
        </div>
      </div>

      <section className="panel cmp-pick">
        <div className="chip-row">
          {symbols.map((s) => (
            <span key={s} className="chip on cmp-chip">
              <i style={{ background: colorOf(s) }} />{label(s)}
              <button className="icon-btn" onClick={() => remove(s)} aria-label={`${label(s)} entfernen`}><Icon name="x" /></button>
            </span>
          ))}
          {symbols.length < 6 && <button className="chip" onClick={() => setAdding(!adding)}><Icon name="plus" /> Wert hinzufügen</button>}
        </div>
        {adding && (
          <div className="cmp-add">
            <SymbolSearch onPick={add} actionLabel="Vergleichen" exclude={symbols} />
            <p className="muted small">Beliebte Welt- und Regionen-ETFs (thesaurierend):</p>
            <div className="chip-row">
              {POPULAR.filter(([s]) => !symbols.includes(s)).map(([s, n]) => (
                <button key={s} className="chip" onClick={() => add({ symbol: s, name: n })}><Icon name="plus" /> {n}</button>
              ))}
            </div>
          </div>
        )}
        <div className="cmp-controls">
          <div className="seg" role="group" aria-label="Zeitraum">
            {PERIODS.map(([p, l]) => <button key={p} className={period === p ? "on" : ""} onClick={() => setPeriod(p)}>{l}</button>)}
          </div>
          <div className="seg" role="group" aria-label="Rechenweise">
            {VIEWS.map(([v, l, t]) => <button key={v} className={view === v ? "on" : ""} onClick={() => setView(v)} title={t}>{l}</button>)}
          </div>
        </div>
        <p className="muted small" style={{ marginBottom: 0 }}>{VIEWS.find(([v]) => v === view)[2]}.</p>
      </section>

      <ErrorText error={error} />
      {!symbols.length && <p className="muted">Füge oben Werte hinzu, um sie zu vergleichen.</p>}
      {loading && !data && <Loading text="Lade Kurse, Ausschüttungen und Fondsdaten … (beim ersten Mal einige Sekunden)" />}
      {data?.errors?.length > 0 && <p className="error small">Nicht geladen: {data.errors.map((e) => `${label(e.symbol)} (${e.error})`).join(" · ")}</p>}

      {items.length > 0 && (
        <>
          <section className="panel">
            <div className="section-row">
              <h2 className="section-title" style={{ marginTop: 0 }}>Wertentwicklung</h2>
              {loading && <span className="refresh-state"><span className="spinner" aria-hidden="true" /> rechnet …</span>}
            </div>
            <p className="muted small" style={{ marginTop: 0 }}>
              {new Date(data.start).toLocaleDateString("de-DE")} – {new Date(data.end).toLocaleDateString("de-DE")} · alle Werte in Euro, Start = 0 %
              {data.note && <><br /><Icon name="info" /> {data.note}</>}
            </p>
            <CompareChart dates={data.dates} series={series} mode="index" height={340} />
          </section>

          <section className="panel">
            <h2 className="section-title" style={{ marginTop: 0 }}>Kennzahlen</h2>
            <div className="table-wrap">
              <table className="table cmp-table">
                <thead>
                  <tr><th />{items.map((i) => <th key={i.symbol} className="num" title={i.name}><i className="sw" style={{ background: colorOf(i.symbol) }} /><Link to={`/chart/${encodeURIComponent(i.symbol)}`}>{shortName(i.name)}</Link></th>)}</tr>
                </thead>
                <tbody>
                  <tr className="grp"><th colSpan={items.length + 1}>Rendite</th></tr>
                  <Row label="Gesamt" items={items} get={(i) => m(i).total_pct} fmt={(v) => pct(v, 1)} cls={tone} best="max" />
                  <Row label="Pro Jahr" hint="Durchschnittliche jährliche Rendite (CAGR)" items={items} get={(i) => m(i).cagr_pct} fmt={(v) => pct(v, 1)} cls={tone} best="max" />
                  <Row label="Davon Ausschüttungen" hint="Wie viel die wieder angelegten Ausschüttungen zur Gesamtrendite beigetragen haben (Prozentpunkte)"
                    items={items} get={(i) => (i.dividends.count ? i.dividends.total_effect_pct : null)} fmt={(v) => (v == null ? "–" : `${num(v, 1)} Pp.`)} />
                  <Row label="Kosten durch TER" hint="Wie viel Rendite die laufenden Kosten im Zeitraum gekostet haben (Prozentpunkte). Steckt bereits im Kurs."
                    items={items} get={(i) => (i.ter ? -i.ter_effect_pct : null)} fmt={(v) => (v == null ? "–" : `${num(v, 1)} Pp.`)} cls={() => "neg"} best="max" />
                  <tr className="grp"><th colSpan={items.length + 1}>Risiko</th></tr>
                  <Row label="Schwankung" hint="Volatilität pro Jahr – breite Welt-ETFs meist 12–18 %" items={items} get={(i) => m(i).vol_pct} fmt={(v) => (v == null ? "–" : `${num(v, 1)} %`)} best="min" />
                  <Row label="Größter Verlust" hint="Vom Hoch bis zum Tief im Zeitraum" items={items} get={(i) => m(i).max_dd_pct} fmt={(v) => pct(v, 1)} cls={(v) => (v < -20 ? "neg" : "")} best="max" />
                  <Row label="Erholt nach" hint="Tage vom Tief zurück auf das alte Hoch" items={items} get={(i) => m(i).recovery_days}
                    fmt={(v, i) => (v != null ? `${num(v, 0)} Tagen` : m(i).recovered ? "–" : "noch nicht")} />
                  <Row label="Rendite je Risiko" hint="Rendite pro Jahr ÷ Schwankung. Höher = mehr Rendite für dasselbe Auf und Ab" items={items} get={(i) => m(i).ret_per_risk} fmt={(v) => num(v, 2)} best="max" />
                  <Row label="Positive Monate" items={items} get={(i) => m(i).pos_months_pct} fmt={(v) => (v == null ? "–" : `${num(v, 0)} %`)} best="max" />
                  <Row label="Schlechtester Monat" items={items} get={(i) => m(i).worst_month_pct} fmt={(v) => pct(v, 1)} cls={tone} best="max" />
                  <tr className="grp"><th colSpan={items.length + 1}>Produkt</th></tr>
                  <Row label="Laufende Kosten (TER)" hint="Kosten pro Jahr laut Anbieter. Fehlt sie, kannst du sie hier eintragen (steht im Factsheet)." items={items} get={(i) => (i.kind === "stock" ? null : i.ter)} best="min"
                    fmt={(v, i) => (i.kind === "stock" ? "keine (Aktie)" : (v == null || i.ter_source === "eigene Angabe") ? (
                      <span className="cmp-ter"><input type="number" min="0" max="5" step="0.01" placeholder="?" aria-label={`TER von ${i.name} in Prozent`}
                        value={terOv[i.symbol] ?? ""} onChange={(e) => setTerOv({ ...terOv, [i.symbol]: e.target.value })} /> %</span>
                    ) : <span title={i.ter_source ? `Quelle: ${i.ter_source}` : ""}>{num(v, 2)} %</span>)} />
                  <Row label="Ausschüttung" items={items} get={(i) => i.fund?.figures?.distribution || (i.kind === "stock" ? (i.dividends.count ? "Dividende" : "keine") : null)} />
                  <Row label="Ausschüttungsrendite" hint="Summe der Ausschüttungen der letzten 12 Monate im Verhältnis zum Kurs" items={items} get={(i) => (i.dividends.count ? i.dividends.yield_12m_pct : null)} fmt={(v) => (v == null ? "–" : `${num(v, 2)} %`)} />
                  <Row label="Fondsvolumen" items={items} get={(i) => i.fund?.figures?.volume} fmt={(v) => (v == null ? "–" : v >= 1e9 ? `${num(v / 1e9, 1)} Mrd. €` : `${num(v / 1e6, 0)} Mio. €`)} best="max" />
                  <Row label="Aufgelegt" items={items} get={(i) => i.fund?.figures?.inception} fmt={(v) => (v ? new Date(v).getFullYear() : "–")} />
                  <Row label="Nachbildung" items={items} get={(i) => i.fund?.figures?.replication} />
                  <tr className="grp"><th colSpan={items.length + 1}>Sparplan: {money(Number(monthly) || 0, "EUR")} im Monat{subsidy ? " + AVD-Zulage" : ""}</th></tr>
                  <Row label="Endwert" items={items} get={(i) => plan(i).end} fmt={eur0} best="max" />
                  <Row label="Selbst eingezahlt" items={items} get={(i) => plan(i).own} fmt={eur0} />
                  {subsidy && <Row label="Zulage vom Staat" items={items} get={(i) => plan(i).subsidy} fmt={eur0} />}
                  <Row label="Gewinn auf Eigenanteil" items={items} get={(i) => plan(i).gain} fmt={eur0} cls={tone} best="max" />
                  <Row label="Rendite p. a." hint="Interner Zinsfuß des Sparplans – was der Wert selbst erwirtschaftet hat (Zulage zählt wie eine Einzahlung)" items={items} get={(i) => plan(i).irr_market_pct} fmt={(v) => pct(v, 1)} cls={tone} best="max" />
                  {subsidy && <Row label="… auf dein eigenes Geld" hint="Interner Zinsfuß nur auf deine eigenen Einzahlungen – die Zulage wirkt wie ein Sofort-Gewinn, deshalb deutlich höher, vor allem bei kurzen Zeiträumen" items={items} get={(i) => plan(i).irr_pct} fmt={(v) => pct(v, 1)} cls={tone} best="max" />}
                  <Row label="Davon TER bezahlt" hint="Grob: laufende Kosten in Euro, die der Fonds im Zeitraum aus deinem Sparplan entnommen hat" items={items} get={(i) => (i.ter ? plan(i).ter_cost : null)} fmt={eur0} best="min" />
                </tbody>
              </table>
            </div>
            <div className="cmp-plan">
              <label>Sparrate pro Monat
                <input type="number" min="0" step="10" value={monthly} onChange={(e) => setMonthly(e.target.value)} />
              </label>
              <label className="check">
                <input type="checkbox" checked={subsidy} onChange={(e) => setSubsidy(e.target.checked)} />
                Mit AVD-Grundzulage ({money(data.avd_subsidy_year, "EUR")} im Jahr)
              </label>
              <p className="muted small">Grundzulage: 50 % auf die ersten 360 € Eigenbeitrag im Jahr, 25 % auf weitere bis 1.800 € (max. 540 €). Kinderzulage
                und Berufseinsteiger-Bonus sind nicht eingerechnet. Kauf am ersten Handelstag jedes Monats, ohne Ordergebühren und Steuern.</p>
            </div>
          </section>

          <section className="panel">
            <h2 className="section-title" style={{ marginTop: 0 }}>Fürs Altersvorsorgedepot</h2>
            <p className="muted small" style={{ marginTop: 0 }}>Eine Einschätzung nach Streuung, Kosten, Fondsgröße, Historie und Risiko – keine Anlageberatung.
              Welche Fonds ein Anbieter im AVD tatsächlich anbietet, steht in seiner Produktliste.</p>
            <div className="cmp-avd">
              {data.ranking.map((r) => {
                const it = items.find((i) => i.symbol === r.symbol);
                if (!it) return null;
                const lvl = r.score >= 85 ? "good" : r.score >= 65 ? "ok" : r.score >= 40 ? "warn" : "bad";
                return (
                  <article key={r.symbol} className={`cmp-card ${lvl}`}>
                    <header>
                      <i className="sw" style={{ background: colorOf(r.symbol) }} />
                      <strong title={it.name}>{shortName(it.name)}</strong>
                      <span className={`cmp-score ${lvl}`} title="Eignung fürs Altersvorsorgedepot (0–100)">{r.score}</span>
                    </header>
                    <div className="cmp-bar"><span className={lvl} style={{ width: `${r.score}%` }} /></div>
                    <p className="cmp-verdict">{r.verdict}</p>
                    <ul className="an-insights">
                      {it.warnings.map((w) => (
                        <li key={w.title} className={`lvl-${w.level}`}><Icon name={LVL[w.level] || "info"} /><div><strong>{w.title}</strong><p>{w.text}</p></div></li>
                      ))}
                      {!it.warnings.length && <li className="lvl-good"><Icon name="check" /><div><strong>Nichts Auffälliges</strong></div></li>}
                    </ul>
                    {(it.fund?.holdings?.length > 0 || it.fund?.branches?.length > 0) && (
                      <details className="cmp-details">
                        <summary>Zusammensetzung</summary>
                        {it.fund.branches?.length > 0 && <p className="small"><strong>Branchen:</strong> {it.fund.branches.map((b) => `${b.name} ${num(b.pct, 0)} %`).join(" · ")}</p>}
                        {it.fund.holdings?.length > 0 && <p className="small"><strong>Größte Positionen:</strong> {it.fund.holdings.slice(0, 8).map((h) => `${h.name} ${num(h.pct, 1)} %`).join(" · ")}</p>}
                      </details>
                    )}
                  </article>
                );
              })}
            </div>
            {data.pair_warnings?.length > 0 && (
              <ul className="an-insights" style={{ marginTop: "1rem" }}>
                {data.pair_warnings.map((w) => <li key={w.title} className="lvl-info"><Icon name="info" /><div><strong>{w.title}</strong><p>{w.text}</p></div></li>)}
              </ul>
            )}
          </section>

          <section className="panel">
            <h2 className="section-title" style={{ marginTop: 0 }}>Jahr für Jahr</h2>
            <div className="table-wrap">
              <table className="table cmp-table">
                <thead><tr><th>Jahr</th>{items.map((i) => <th key={i.symbol} className="num" title={i.name}><i className="sw" style={{ background: colorOf(i.symbol) }} />{shortName(i.name)}</th>)}</tr></thead>
                <tbody>
                  {yearsAll.map((y, k) => (
                    <Row key={y} label={`${y}${k === 0 || k === yearsAll.length - 1 ? " (anteilig)" : ""}`} items={items}
                      get={(i) => (i.yearly[view === "price" ? "price" : "total"] || {})[y]} fmt={(v) => pct(v, 1)} cls={tone} best="max" />
                  ))}
                </tbody>
              </table>
            </div>
            {items.length > 1 && (
              <>
                <h3 className="section-title">Wie ähnlich verlaufen sie?</h3>
                <p className="muted small" style={{ marginTop: 0 }}>Korrelation der Tagesrenditen: 1 = laufen völlig gleich, 0 = unabhängig. Unter 0,8 ergänzen sich zwei Werte spürbar.</p>
                <div className="table-wrap">
                  <table className="table cmp-table cmp-corr">
                    <thead><tr><th />{items.map((i) => <th key={i.symbol} className="num" title={i.name}><i className="sw" style={{ background: colorOf(i.symbol) }} />{shortName(i.name)}</th>)}</tr></thead>
                    <tbody>
                      {items.map((a) => (
                        <tr key={a.symbol}>
                          <th scope="row" title={a.name}><i className="sw" style={{ background: colorOf(a.symbol) }} />{shortName(a.name)}</th>
                          {items.map((b) => {
                            const c = data.correlation?.[a.symbol]?.[b.symbol];
                            return <td key={b.symbol} className="num" style={{ background: c != null && a !== b ? `rgba(var(--sky-rgb), ${Math.max(0, c) * 0.35})` : undefined }}>{a === b ? "–" : num(c, 2)}</td>;
                          })}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </section>

          <section className="panel muted small">
            <h2 className="section-title" style={{ marginTop: 0 }}>So wird gerechnet</h2>
            <ul>
              <li><strong>Laufende Kosten (TER)</strong> stecken bei ETFs schon im Kurs – sie werden täglich aus dem Fondsvermögen entnommen. Sie werden deshalb
                nie doppelt abgezogen. „Vor Kosten“ rechnet sie zurück, damit sichtbar wird, was sie gekostet haben.</li>
              <li><strong>Ausschüttungen</strong> (Dividenden) kommen von Yahoo Finance und werden am Ex-Tag zum Schlusskurs wieder angelegt.
                Bei thesaurierenden Fonds passiert das im Fonds – dort sind „Nur Kurs“ und „Mit Ausschüttungen“ gleich.</li>
              <li><strong>Im Altersvorsorgedepot</strong> fällt während der Ansparphase keine Abgeltungsteuer an, besteuert wird erst die Auszahlung. Ob
                ein Fonds thesauriert oder ausschüttet, ist dort steuerlich deshalb weniger wichtig als bei einem normalen Depot – entscheidend sind Kosten und Streuung.
                Der Kostendeckel im Standarddepot liegt bei 1 % Effektivkosten im Jahr.</li>
              <li>Vergangene Renditen sind keine Prognose. Warnungen zu Ländern beruhen bei fehlenden Fondsdaten auf dem Indexnamen (gerundete Richtwerte).</li>
            </ul>
          </section>
        </>
      )}
    </>
  );
}
