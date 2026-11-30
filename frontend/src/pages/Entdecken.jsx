import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api.js";
import { useCachedGet } from "../cache.js";
import Icon from "../components/Icon.jsx";
import { ErrorText, Loading, RefreshState } from "../components/ui.jsx";
import { num, pct, tone } from "../fmt.js";
import { ACTION_UI } from "../texts.js";

/* Entdecken: worüber gerade alle reden und was im Kurs auffällt – mit Gründen, unserer Einschätzung und
   einem ehrlichen Hype-Hinweis. Ein Tipp: Beobachten, nicht blind kaufen. */

const pending = (d) => !!(d && (d.pending || d.refreshing));

export function DiscoverItem({ it, onWatch, busy }) {
  const v = it.verdict && ACTION_UI[it.verdict.action];
  return (
    <li className="disc-item">
      <div className="disc-head">
        <Link to={`/chart/${encodeURIComponent(it.symbol)}`} className="disc-name">
          <strong>{it.name}</strong><span className="muted small">{it.symbol}</span>
        </Link>
        <div className="disc-px">
          <span>{num(it.price, it.price > 1000 ? 0 : 2)}{it.currency ? ` ${it.currency}` : ""}</span>
          {it.ret20 != null && <span className={`small ${tone(it.ret20)}`}>{pct(it.ret20 * 100, 0)} in 20 T.</span>}
        </div>
      </div>
      <ul className="disc-reasons">
        {it.reasons.map((r) => <li key={r}><Icon name="zap" /> {r}</li>)}
      </ul>
      {it.news && (
        <p className="disc-news small">
          {it.news.url ? <a href={it.news.url} target="_blank" rel="noreferrer noopener">{it.news.headline}</a> : it.news.headline}
          {it.news.source && <span className="muted"> · {it.news.source}</span>}
        </p>
      )}
      {it.risks.length > 0 && (
        <p className="disc-risk small"><Icon name="alert" /> {it.risks.join(" · ")}</p>
      )}
      <div className="disc-foot">
        {v ? <span className={`chip-verdict tone-${v.tone}`} title={v.explain}>{v.icon} Unsere Einschätzung: {v.label}</span>
          : <span className="muted small">Einschätzung folgt</span>}
        {it.watched
          ? <span className="muted small"><Icon name="check" /> in deiner Liste</span>
          : <button className="btn small" onClick={() => onWatch(it)} disabled={busy}><Icon name="star" /> Beobachten</button>}
      </div>
    </li>
  );
}

export default function Entdecken() {
  const q = useCachedGet("/discover", { pollWhile: pending, every: 3000, maxPolls: 40 });
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const d = q.data;
  const items = d?.items || [];

  async function watch(it) {
    setBusy(it.symbol); setError("");
    try {
      await api.post("/watchlist", { symbol: it.symbol });
      q.set({ ...d, items: items.map((x) => (x.symbol === it.symbol ? { ...x, watched: true } : x)) });
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy("");
    }
  }

  const off = Object.entries(d?.sources || {}).filter(([, ok]) => !ok).map(([k]) => k);
  return (
    <>
      <div className="page-head">
        <div>
          <h1>Entdecken</h1>
          <p className="muted">Worüber gerade alle reden und was im Kurs auffällt – Kandidaten für deine Beobachtungsliste. <RefreshState q={q} /></p>
          {d?.generated_at && <p className="muted small" style={{ margin: 0 }}>Stand {new Date(d.generated_at * 1000).toLocaleString("de-DE", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })} Uhr · stündlich neu</p>}
        </div>
      </div>
      <ErrorText error={error || q.error || d?.error} />
      {(!d || (d.pending && !items.length)) && <Loading text="Sammle Reddit, StockTwits, Yahoo-Trends und scanne die Kurse … (beim ersten Mal bis zu einer Minute)" />}
      {d && !d.pending && !items.length && !d.error && <p className="muted">Gerade nichts Auffälliges gefunden.</p>}
      {items.length > 0 && (
        <ul className="disc-list">
          {items.map((it) => <DiscoverItem key={it.symbol} it={it} onWatch={watch} busy={busy === it.symbol} />)}
        </ul>
      )}
      <section className="panel" style={{ marginTop: "1rem" }}>
        <h2 className="section-title" style={{ marginTop: 0 }}>Woher das kommt</h2>
        <ul className="small muted" style={{ margin: 0, paddingLeft: "1.1rem", display: "grid", gap: "0.3rem" }}>
          <li><strong>Gerede:</strong> Erwähnungen auf Reddit (über ApeWisdom), die angesagten Werte bei StockTwits und die meistgesuchten Werte bei Yahoo Finance (USA, Deutschland).</li>
          <li><strong>Kurs:</strong> Scan von gut 120 großen Werten aus Deutschland, Europa und den USA – neues 52-Wochen-Hoch, starke Bewegung in 20 Tagen, Handelsvolumen weit über dem Üblichen.</li>
          <li><strong>Einschätzung:</strong> dieselbe wie überall in TradeHelper (Chart, Nachrichten, lernendes Modell).</li>
          <li>Heiß heißt nicht gut: Viel Gerede läuft dem Kurs oft hinterher. Die Hinweise mit <Icon name="alert" /> zeigen, wo es spekulativ wird. Keine Anlageberatung.</li>
          {off.length > 0 && <li>Gerade nicht erreichbar: {off.join(", ")}.</li>}
        </ul>
      </section>
    </>
  );
}
