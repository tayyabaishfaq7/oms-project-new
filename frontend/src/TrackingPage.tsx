import { ChangeEvent, FormEvent, useCallback, useEffect, useState } from "react";
import { MapPin, Upload } from "lucide-react";
import { api } from "./api";

type Row = Record<string, unknown>;
type Notify = (message: string) => void;

/** Chart-ready data sent by the backend and by the AI agent (the model picks the type, the numbers come from the database). */
export interface ChartSeries { name: string; values: number[] }
export interface ChartData {
  type?: string;                 // bar | line | histogram | pie
  title?: string;
  x: string[];
  series?: ChartSeries[];
  y_hours?: number[];            // older shape: a single series of hours
  x_status?: string[];           // optional letters under the x labels: P present, L late, A absent, V leave
  x_label?: string;
  y_label?: string;
}

// Response of GET /tracking/dwell (time per location + timeline).
interface Dwell {
  employee: string; from: string; to: string; events: number; tracked_minutes: number; gap_minutes: number;
  locations: { location: string; minutes: number; hours: number; visits: number }[];
  timeline: { location: string; start: string; end: string; minutes: number }[];
  chart: ChartData;
}
// Response of GET /tracking/current.
interface Current { location: string; last_detected: string; minutes_ago: number; state: "current" | "last_seen" }
// One row of the CSV/API ingestion log.
interface Ingestion { id: number; source: string; rows_read: number; inserted: number; duplicates_skipped: number; rejected: number; watermark: string | null; created_at: string }

// Today's date as YYYY-MM-DD (default for the date pickers).
const today = () => new Date().toISOString().slice(0, 10);
// Empty values show '—'.
const text = (value: unknown) => (value === null || value === undefined || value === "" ? "—" : String(value));

// Colours for chart series, and (below) for attendance letters / names.
const PALETTE = ["#5c51c8", "#d9822b", "#0f9d8a", "#c2476b", "#2563eb", "#8a63d2"];
const STATUS_COLOR: Record<string, string> = { P: "#16a34a", L: "#d9822b", A: "#dc2626", V: "#2563eb" };
const LABEL_COLOR: Record<string, string> = { Present: "#16a34a", Late: "#d9822b", Absent: "#dc2626", "On leave": "#2563eb" };

// Round the highest value up to a 'nice' axis maximum (1, 2, 5, 10 x power of ten).
function niceMax(value: number): number {
  if (value <= 0) return 1;
  const power = Math.pow(10, Math.floor(Math.log10(value)));
  const n = value / power;
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * power;
}

// SVG path of a donut slice (used by the pie chart).
function arcPath(cx: number, cy: number, r: number, r0: number, a0: number, a1: number): string {
  const p = (radius: number, angle: number) => `${cx + radius * Math.cos(angle)} ${cy + radius * Math.sin(angle)}`;
  const large = a1 - a0 > Math.PI ? 1 : 0;
  return `M ${p(r, a0)} A ${r} ${r} 0 ${large} 1 ${p(r, a1)} L ${p(r0, a1)} A ${r0} ${r0} 0 ${large} 0 ${p(r0, a0)} Z`;
}

/** One component draws every chart the AI can ask for (bar, line, histogram, pie) as SVG, no chart library needed. */
export function Chart({ chart }: { chart: ChartData }) {
  const series: ChartSeries[] = chart.series?.length ? chart.series : [{ name: "Hours", values: chart.y_hours ?? [] }];
  const kind = chart.type === "pie" || chart.type === "line" || chart.type === "histogram" ? chart.type : "bar";
  if (!chart.x.length) return null;
  const title = chart.title ? <strong>{chart.title}</strong> : null;

  if (kind === "pie") {
    const values = series[0].values, total = values.reduce((a, b) => a + b, 0) || 1;
    let angle = -Math.PI / 2;
    const slices = values.map((v, i) => {
      const a0 = angle;
      angle += (v / total) * 2 * Math.PI;
      const full = v / total > 0.9999;
      return { d: full ? `${arcPath(150, 150, 120, 62, a0, a0 + Math.PI)} ${arcPath(150, 150, 120, 62, a0 + Math.PI, a0 + 2 * Math.PI - 0.0001)}` : arcPath(150, 150, 120, 62, a0, angle), color: LABEL_COLOR[chart.x[i]] ?? PALETTE[i % PALETTE.length], label: chart.x[i], v };
    });
    return (
      <div className="chart-box">{title}
        <svg viewBox="0 0 560 300" role="img" aria-label={chart.title ?? "Pie chart"} style={{ width: "100%", maxWidth: 560, height: "auto" }}>
          {slices.map((sl, i) => <path key={i} d={sl.d} fill={sl.color}><title>{`${sl.label}: ${sl.v}`}</title></path>)}
          <text x="150" y="156" textAnchor="middle" fontSize="20" fontWeight="700" fill="currentColor">{Math.round(total * 10) / 10}</text>
          {slices.map((sl, i) => (
            <g key={i} transform={`translate(300 ${60 + i * 28})`}>
              <rect width="14" height="14" rx="3" fill={sl.color} />
              <text x="22" y="12" fontSize="13" fill="currentColor">{sl.label}: {sl.v} ({Math.round((sl.v / total) * 100)}%)</text>
            </g>
          ))}
        </svg>
      </div>
    );
  }

  const W = 680, H = 340, ml = 50, mr = 14, mt = series.length > 1 ? 36 : 16, mb = (chart.x_label ? 78 : 62) + (chart.x_status ? 14 : 0);
  const n = chart.x.length, band = (W - ml - mr) / n, plotH = H - mt - mb;
  const ymax = niceMax(Math.max(0, ...series.flatMap((s) => s.values)));
  const y = (v: number) => mt + plotH - (v / ymax) * plotH;
  const step = Math.ceil(n / 16), rotate = n > 8;
  const ticks = [0, 1, 2, 3, 4].map((i) => (ymax / 4) * i);
  const gap = kind === "histogram" ? 0 : 0.2, barW = (band * (1 - gap)) / series.length;
  return (
    <div className="chart-box">{title}
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={chart.title ?? "Chart"} style={{ width: "100%", height: "auto" }}>
        {series.length > 1 && series.map((s, k) => (
          <g key={k} transform={`translate(${ml + k * 250} 8)`}><rect width="12" height="12" rx="2" fill={PALETTE[k % PALETTE.length]} /><text x="18" y="11" fontSize="11" fill="currentColor">{s.name.length > 38 ? `${s.name.slice(0, 36)}…` : s.name}</text></g>
        ))}
        {ticks.map((t, i) => (
          <g key={i}><line x1={ml} x2={W - mr} y1={y(t)} y2={y(t)} stroke="currentColor" strokeOpacity={0.12} /><text x={ml - 6} y={y(t) + 4} textAnchor="end" fontSize="10" fill="currentColor">{Math.round(t * 10) / 10}</text></g>
        ))}
        {chart.y_label && <text transform={`translate(12 ${mt + plotH / 2}) rotate(-90)`} textAnchor="middle" fontSize="11" fill="currentColor">{chart.y_label}</text>}
        {kind === "line"
          ? series.map((s, k) => (
              <g key={k}>
                <polyline fill="none" stroke={PALETTE[k % PALETTE.length]} strokeWidth={2.5} points={s.values.map((v, i) => `${ml + band * (i + 0.5)},${y(v)}`).join(" ")} />
                {s.values.map((v, i) => <circle key={i} cx={ml + band * (i + 0.5)} cy={y(v)} r={3.5} fill={PALETTE[k % PALETTE.length]}><title>{`${chart.x[i]}: ${v}`}</title></circle>)}
              </g>
            ))
          : series.map((s, k) => s.values.map((v, i) => {
              const bx = ml + band * i + (band * gap) / 2 + barW * k;
              return (
                <g key={`${k}-${i}`}>
                  <rect x={bx} y={y(v)} width={Math.max(1, barW - (kind === "histogram" ? 1 : 0))} height={Math.max(0, mt + plotH - y(v))} fill={PALETTE[k % PALETTE.length]} fillOpacity={k === 0 ? 0.95 : 0.55}><title>{`${chart.x[i]} · ${s.name}: ${v}`}</title></rect>
                  {n <= 12 && v > 0 && <text x={bx + barW / 2} y={y(v) - 4} textAnchor="middle" fontSize="9" fill="currentColor">{v}</text>}
                </g>
              );
            }))}
        {chart.x.map((label, i) => i % step === 0 && (
          <g key={i} transform={`translate(${ml + band * (i + 0.5)} ${mt + plotH + (chart.x_status ? 28 : 14)})`}>
            <text textAnchor={rotate ? "end" : "middle"} fontSize="10" fill="currentColor" transform={rotate ? "rotate(-35)" : undefined}>{label.length > 18 ? `${label.slice(0, 17)}…` : label}</text>
            {chart.x_status?.[i] && <text y={-14} textAnchor="middle" fontSize="11" fontWeight="700" fill={STATUS_COLOR[chart.x_status[i]] ?? "currentColor"}>{chart.x_status[i]}</text>}
          </g>
        ))}
        {chart.x_label && <text x={ml + (W - ml - mr) / 2} y={H - 6} textAnchor="middle" fontSize="11" fill="currentColor">{chart.x_label}</text>}
      </svg>
    </div>
  );
}

export interface MapPlace { id: number; name: string; kind: string; latitude: number; longitude: number; radius_m: number | null; people: number }
export interface MapPerson {
  employee_id: number; employee: string; department: string | null; location: string; latitude: number | null; longitude: number | null;
  last_detected: string; minutes_ago: number; state: string; highlight: boolean;
}
export interface MapData { locations: MapPlace[]; people: MapPerson[]; window_minutes: number }
// One search result of GET /tracking/search.
interface Hit { employee_id: number; employee: string; department: string | null; location: string | null; last_detected: string | null; minutes_ago: number | null; state: string }

// Colour of each location type on the map.
const KIND_COLOR: Record<string, string> = { office: "#5c51c8", room: "#0f9d8a", lab: "#d9822b", cafeteria: "#c2476b", site: "#6b7280", other: "#8a63d2" };
// Two-letter initials shown inside a highlighted person's dot on the map.
const initialsOf = (name: string) => name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]?.toUpperCase()).join("");

/** Office map drawn as SVG from latitude/longitude: geofence circles for every location, a dot for every person.
 *  Highlighted people (a searched employee) get a big dot and a name label. Reused by the AI assistant. */
export function OfficeMap({ data }: { data: MapData }) {
  const W = 680, H = 440, pad = 56;
  const drawn = data.people.filter((p) => p.latitude !== null && p.longitude !== null);
  const points = [...data.locations.map((l) => [l.latitude, l.longitude]), ...drawn.map((p) => [p.latitude as number, p.longitude as number])];
  if (!points.length) return <p>No locations with coordinates have been added yet.</p>;
  const lats = points.map((p) => p[0]), lons = points.map((p) => p[1]);
  const minLat = Math.min(...lats), maxLat = Math.max(...lats), minLon = Math.min(...lons), maxLon = Math.max(...lons);
  const midLat = (minLat + maxLat) / 2, midLon = (minLon + maxLon) / 2, kx = Math.cos((midLat * Math.PI) / 180);
  const scale = Math.min((W - 2 * pad) / Math.max((maxLon - minLon) * kx, 1e-5), (H - 2 * pad) / Math.max(maxLat - minLat, 1e-5));
  const px = (lon: number) => W / 2 + (lon - midLon) * kx * scale;
  const py = (lat: number) => H / 2 - (lat - midLat) * scale;
  const radius = (metres: number | null) => Math.min(64, Math.max(16, ((metres ?? 20) / 111320) * scale));
  const undrawn = data.people.filter((p) => p.highlight && (p.latitude === null || p.longitude === null));
  return (
    <div>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Office map" style={{ width: "100%", height: "auto", border: "1px solid #e6e4f2", borderRadius: 10, background: "rgba(92,81,200,0.03)" }}>
        {data.locations.map((l) => (
          <g key={l.id}>
            <circle cx={px(l.longitude)} cy={py(l.latitude)} r={radius(l.radius_m)} fill={KIND_COLOR[l.kind] ?? "#6b7280"} fillOpacity={0.12} stroke={KIND_COLOR[l.kind] ?? "#6b7280"} strokeWidth={1.5} strokeDasharray="4 3" />
            <text x={px(l.longitude)} y={py(l.latitude) + radius(l.radius_m) + 13} textAnchor="middle" fontSize="11" fill="currentColor">{l.name}{l.people ? ` (${l.people})` : ""}</text>
          </g>
        ))}
        {drawn.filter((p) => !p.highlight).map((p) => (
          <circle key={p.employee_id} cx={px(p.longitude as number)} cy={py(p.latitude as number)} r={4.5} fill="#2563eb" fillOpacity={0.75}><title>{`${p.employee} · ${p.location} · ${p.last_detected}`}</title></circle>
        ))}
        {drawn.filter((p) => p.highlight).map((p) => {
          const cx = px(p.longitude as number), cy = py(p.latitude as number), stale = p.state !== "current";
          return (
            <g key={p.employee_id}>
              <circle cx={cx} cy={cy} r={15} fill="#e11d48" fillOpacity={stale ? 0.35 : 0.9} stroke="#fff" strokeWidth={2} />
              <text x={cx} y={cy + 4} textAnchor="middle" fontSize="10" fontWeight="700" fill="#fff">{initialsOf(p.employee)}</text>
              <text x={cx} y={cy - 21} textAnchor="middle" fontSize="12" fontWeight="700" fill="currentColor">{p.employee}</text>
              <title>{`${p.employee} · ${stale ? "last seen" : "now"} at ${p.location} · ${p.last_detected}`}</title>
            </g>
          );
        })}
      </svg>
      <p><small>
        Dashed circles = locations (geofence). Blue dots = people seen in the last {data.window_minutes} min. Red = the employee you searched for.
        {data.people.length ? "" : " Nobody was detected recently."}
      </small></p>
      {data.people.filter((p) => p.highlight).map((p) => (
        <p key={p.employee_id}><strong>{p.employee}</strong>: {p.state === "current" ? "currently at" : "last seen at"} <strong>{p.location}</strong>{p.last_detected ? ` (${p.last_detected}, ${p.minutes_ago} min ago)` : ""}</p>
      ))}
      {undrawn.length > 0 && <p><small>Some searched employees have no coordinates, so they cannot be drawn.</small></p>}
    </div>
  );
}

// ADMIN page 'Location tracking': search an employee, see the office map, analyse time per location and upload CSV files.
export default function TrackingPage({ notify }: { notify: Notify }) {
  const [employees, setEmployees] = useState<Row[]>([]);
  const [employeeId, setEmployeeId] = useState("");
  const [from, setFrom] = useState(today());
  const [to, setTo] = useState(today());
  const [dwell, setDwell] = useState<Dwell | null>(null);
  const [current, setCurrent] = useState<Current | null>(null);
  const [occupancy, setOccupancy] = useState<Row[]>([]);
  const [runs, setRuns] = useState<Ingestion[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<Hit[] | null>(null);
  const [mapData, setMapData] = useState<MapData | null>(null);

  // Load employees, who-is-where right now, and the latest ingestion runs.
  const loadOverview = useCallback(async () => {
    try {
      const [people, now, log] = await Promise.all([api<Row[]>("/employees"), api<Row[]>("/tracking/occupancy"), api<Ingestion[]>("/tracking/ingestions?limit=10")]);
      setEmployees(people);
      setOccupancy(now);
      setRuns(log);
      setEmployeeId((current) => current || String(people[0]?.id ?? ""));
      setError("");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Location data could not be loaded.");
    }
  }, []);
  useEffect(() => { void loadOverview(); }, [loadOverview]);

  // GET /tracking/map (optionally highlighting one employee).
  async function loadMap(id?: number) {
    try {
      setMapData(await api<MapData>(`/tracking/map${id ? `?employee_id=${id}` : ""}`));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The map could not be loaded.");
    }
  }
  useEffect(() => { void loadMap(); }, []);

  // GET /tracking/search?q= : find employees by name/email and show where each is.
  async function search(event: FormEvent) {
    event.preventDefault();
    if (!query.trim()) return;
    setError("");
    try {
      const found = await api<Hit[]>(`/tracking/search?q=${encodeURIComponent(query.trim())}`);
      setHits(found);
      if (found.length === 1) await loadMap(found[0].employee_id);        // one match: show it on the map straight away
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Search failed.");
    }
  }

  // Time spent per location for the chosen employee and dates, plus where they are now.
  async function analyse() {
    if (!employeeId) return;
    setBusy(true);
    setError("");
    setCurrent(null);
    try {
      setDwell(await api<Dwell>(`/tracking/dwell?employee_id=${employeeId}&date_from=${from}&date_to=${to}`));
      try { setCurrent(await api<Current>(`/tracking/current?employee_id=${employeeId}`)); } catch { setCurrent(null); }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Analysis failed.");
    } finally {
      setBusy(false);
    }
  }

  // POST /tracking/ingest/csv with the chosen file (re-uploading is safe: duplicates are skipped by the server).
  async function upload(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    setBusy(true);
    setError("");
    try {
      const form = new FormData();
      form.append("file", file);
      const res = await api<{ inserted: number; duplicates_skipped: number; rejected: number }>("/tracking/ingest/csv", { method: "POST", body: form });
      notify(`${res.inserted} new events loaded, ${res.duplicates_skipped} duplicates skipped, ${res.rejected} rejected.`);
      await loadOverview();
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The file could not be loaded.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="page-stack">
      <div className="page-title-row"><div><div className="eyebrow dark-eyebrow">LOCATION INTELLIGENCE</div><h1>Location tracking</h1><p>Where employees are now, and how long they spend at each location.</p></div></div>
      {error && <div className="inline-error">{error}</div>}

      <section className="panel table-panel">
        <div className="table-toolbar"><div><h2>Find an employee</h2><p>Search by name or email. The result shows where the person is, and the map highlights the place.</p></div></div>
        <form onSubmit={(e) => void search(e)} className="form-grid" style={{ padding: "0 18px 14px" }}>
          <label>Name or email<input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="e.g. Ali" /></label>
          <label>&nbsp;<button className="primary-button" type="submit"><MapPin size={15} />Search</button></label>
          <label>&nbsp;<button className="secondary-button" type="button" onClick={() => { setHits(null); void loadMap(); }}>Whole office</button></label>
        </form>
        {hits && (
          <div className="table-scroll"><table><thead><tr><th>EMPLOYEE</th><th>DEPARTMENT</th><th>LOCATION</th><th>LAST UPDATE</th><th /></tr></thead><tbody>
            {hits.map((h) => (
              <tr key={h.employee_id}><td>{h.employee}</td><td>{text(h.department)}</td>
                <td>{h.location ? `${h.state === "current" ? "" : "last seen: "}${h.location}` : "No location data"}</td><td>{text(h.last_detected)}</td>
                <td><button className="secondary-button" type="button" onClick={() => void loadMap(h.employee_id)}>Show on map</button></td></tr>
            ))}
            {!hits.length && <tr><td colSpan={5}>No employee matches “{query}”.</td></tr>}
          </tbody></table></div>
        )}
        <div style={{ padding: "14px 18px 18px" }}>{mapData ? <OfficeMap data={mapData} /> : <p>Loading the map…</p>}</div>
      </section>

      <section className="panel table-panel">
        <div className="table-toolbar"><div><h2>Employee time per location</h2><p>Pick an employee and a date range. Tracking gaps are not counted as time at a location.</p></div></div>
        <div className="form-grid" style={{ padding: "0 18px 14px" }}>
          <label>Employee<select value={employeeId} onChange={(e) => setEmployeeId(e.target.value)}>{employees.map((p) => <option key={String(p.id)} value={String(p.id)}>{text(p.full_name)}</option>)}</select></label>
          <label>From<input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></label>
          <label>To<input type="date" value={to} onChange={(e) => setTo(e.target.value)} /></label>
          <label>&nbsp;<button className="primary-button" disabled={busy || !employeeId} onClick={() => void analyse()}><MapPin size={15} />Analyse</button></label>
        </div>
        {current && <p style={{ padding: "0 18px" }}><strong>{current.state === "current" ? "Currently at" : "Last seen at"} {current.location}</strong> — detected {current.last_detected} ({current.minutes_ago} min ago)</p>}
        {dwell && (
          <div style={{ padding: "0 18px 18px" }}>
            {dwell.chart.x.length ? <Chart chart={{ ...dwell.chart, title: `${dwell.employee}: hours per location` }} /> : <p>No tracked events in this period.</p>}
            <p><small>{dwell.events} events · {Math.round(dwell.tracked_minutes)} min tracked · {Math.round(dwell.gap_minutes)} min without updates</small></p>
            <div className="table-scroll"><table><thead><tr><th>LOCATION</th><th>FROM</th><th>TO</th><th>MINUTES</th></tr></thead><tbody>
              {dwell.timeline.map((t, i) => <tr key={i}><td>{t.location}</td><td>{t.start}</td><td>{t.end}</td><td>{t.minutes}</td></tr>)}
            </tbody></table></div>
          </div>
        )}
      </section>

      <section className="panel table-panel">
        <div className="table-toolbar"><div><h2>Who is where now <span className="count-pill">{occupancy.length}</span></h2><p>Latest update within the last hour.</p></div></div>
        <div className="table-scroll"><table><thead><tr><th>EMPLOYEE</th><th>DEPARTMENT</th><th>LOCATION</th><th>LAST UPDATE</th></tr></thead><tbody>
          {occupancy.map((r) => <tr key={String(r.employee_id)}><td>{text(r.employee)}</td><td>{text(r.department)}</td><td>{text(r.location)}</td><td>{text(r.last_detected)}</td></tr>)}
          {!occupancy.length && <tr><td colSpan={4}>Nobody has been detected in the last hour.</td></tr>}
        </tbody></table></div>
      </section>

      <section className="panel table-panel">
        <div className="table-toolbar"><div><h2>Data loading</h2><p>Upload the initial history, then each daily file. Events already stored are skipped.</p></div>
          <label className="primary-button" style={{ cursor: "pointer" }}><Upload size={15} />Upload CSV<input type="file" accept=".csv,text/csv" hidden disabled={busy} onChange={(e) => void upload(e)} /></label></div>
        <div className="table-scroll"><table><thead><tr><th>FILE</th><th>READ</th><th>NEW</th><th>DUPLICATES</th><th>REJECTED</th><th>LATEST EVENT</th></tr></thead><tbody>
          {runs.map((r) => <tr key={r.id}><td>{r.source}</td><td>{r.rows_read}</td><td>{r.inserted}</td><td>{r.duplicates_skipped}</td><td>{r.rejected}</td><td>{text(r.watermark)}</td></tr>)}
        </tbody></table></div>
      </section>
    </div>
  );
}
