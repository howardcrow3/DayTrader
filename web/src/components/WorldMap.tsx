import { useQuery } from "@tanstack/react-query";
import maplibregl from "maplibre-gl";
import type { GeoJSONSource, StyleSpecification } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { useEffect, useMemo, useRef, useState } from "react";
import { feature, mesh } from "topojson-client";
import type { GeometryCollection, Topology } from "topojson-specification";
import atlas from "world-atlas/countries-110m.json";
import { api } from "../api";
import { ago } from "../format";
import { Panel } from "./Panel";

// One colour per layer, chosen to stay apart on a dark map and for colour-blind readers.
// Redacted palette: ember for quakes, the system red for fire, soft steps of blue, clay, cyan and green for the rest.
const COLORS: Record<string, string> = { quake: "#f5b041", fire: "#ff6b6b", storm: "#8fb8ff", volcano: "#d9937f", flood: "#7fd1dc", alert: "#e6e9ef", weather: "#8fd8a8", military: "#b79cff" };
const ROUTINE = new Set(["military"]);   // always present: drawn when switched on, never listed as an event
const WINDOWS: [number, string][] = [[24, "24 hours"], [72, "3 days"], [168, "7 days"]];
const SEVERITY = ["", "Minor", "Serious", "Severe"];

// The base map is drawn from country outlines bundled with the page (Natural Earth, public domain),
// so it needs no map service and loads even when one is blocked.
const topo = atlas as unknown as Topology<{ countries: GeometryCollection }>;
type Ring = number[][];
/** A shape that crosses the date line (Russia, Fiji) would otherwise be drawn as a band across the whole map:
 *  moving its western-hemisphere points past 180 degrees keeps it in one piece. */
const unwrap = (ring: Ring): Ring =>
  ring.some((p) => p[0] > 150) && ring.some((p) => p[0] < -150) ? ring.map((p) => (p[0] < 0 ? [p[0] + 360, p[1]] : p)) : ring;
const LAND = feature(topo, topo.objects.countries);
// Antarctica wraps the whole projection and smears across the bottom; nothing we track happens there.
LAND.features = LAND.features.filter((f) => String(f.id) !== "010");
for (const f of LAND.features) {
  const g = f.geometry;
  if (g.type === "Polygon") g.coordinates = g.coordinates.map(unwrap);
  else if (g.type === "MultiPolygon") g.coordinates = g.coordinates.map((poly) => poly.map(unwrap));
}
const BORDERS = mesh(topo, topo.objects.countries, (a, b) => a !== b);
BORDERS.coordinates = BORDERS.coordinates.map(unwrap);
const STYLE: StyleSpecification = {
  version: 8,
  sources: { land: { type: "geojson", data: LAND }, borders: { type: "geojson", data: BORDERS }, heat: { type: "geojson", data: { type: "FeatureCollection", features: [] } }, events: { type: "geojson", data: { type: "FeatureCollection", features: [] } } },
  layers: [
    { id: "sea", type: "background", paint: { "background-color": "#050608" } },
    { id: "land", type: "fill", source: "land", paint: { "fill-color": "#11141a" } },
    // Countries in the headlines glow in the site's one accent colour, stronger with more coverage.
    { id: "heat", type: "fill", source: "heat", paint: { "fill-color": "#f5b041", "fill-opacity": ["interpolate", ["linear"], ["get", "heat"], 0, 0.06, 1, 0.4] } },
    { id: "borders", type: "line", source: "borders", paint: { "line-color": "#232832", "line-width": 0.6 } },
    { id: "halo", type: "circle", source: "events", filter: ["==", ["get", "severity"], 3],
      paint: { "circle-radius": 13, "circle-color": ["get", "color"], "circle-opacity": 0.18 } },
    { id: "events", type: "circle", source: "events",
      paint: { "circle-radius": ["match", ["get", "severity"], 3, 6.5, 2, 5, 3.5], "circle-color": ["get", "color"],
               "circle-opacity": 0.9, "circle-stroke-color": "#050608", "circle-stroke-width": 1 } },
  ],
};

const esc = (s: string) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c] as string);

export default function WorldMap() {
  const [hours, setHours] = useState(72);
  const [off, setOff] = useState<Set<string>>(new Set(ROUTINE));   // aircraft start switched off
  const [picked, setPicked] = useState<string | null>(null);
  const [news, setNews] = useState(true), [tab, setTab] = useState<"events" | "news" | "risk">("events");
  const { data } = useQuery({ queryKey: ["world", hours], queryFn: () => api.world(hours), refetchInterval: 120_000 });
  const box = useRef<HTMLDivElement>(null), map = useRef<maplibregl.Map | null>(null), popup = useRef<maplibregl.Popup | null>(null);
  const [ready, setReady] = useState(false), [broken, setBroken] = useState(false);

  const shown = useMemo(() => (data?.events ?? []).filter((e) => !off.has(e.layer)), [data, off]);
  const counts = useMemo(() => {
    const c: Record<string, number> = {};
    for (const e of data?.events ?? []) c[e.layer] = (c[e.layer] ?? 0) + 1;
    return c;
  }, [data]);
  const top = useMemo(() => shown.filter((e) => !ROUTINE.has(e.layer)).sort((a, b) => b.severity - a.severity || b.time - a.time).slice(0, 40), [shown]);

  useEffect(() => {
    if (!box.current) return;
    let m: maplibregl.Map;
    try {
      // Start with the whole world across the panel, whatever its width (a phone or a wide desk).
      const fit = Math.log2(Math.max(box.current.clientWidth, 280) / 512) - 0.05;
      m = new maplibregl.Map({ container: box.current, style: STYLE, center: [10, 22], zoom: fit, minZoom: fit - 0.4, maxZoom: 7,
                                attributionControl: false, dragRotate: false, pitchWithRotate: false, renderWorldCopies: true });
    } catch { setBroken(true); return; }  // no WebGL: the list beside the map still works
    map.current = m;
    m.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-left");
    m.on("load", () => setReady(true));
    m.on("click", (ev) => {  // an event marker wins over the country under it
      const hit = m.queryRenderedFeatures(ev.point, { layers: ["events"] })[0] ?? m.queryRenderedFeatures(ev.point, { layers: ["heat"] })[0];
      if (hit) setPicked(String(hit.properties?.id));
    });
    m.on("mouseenter", "heat", () => { m.getCanvas().style.cursor = "pointer"; });
    m.on("mouseleave", "heat", () => { m.getCanvas().style.cursor = ""; });
    m.on("mouseenter", "events", () => { m.getCanvas().style.cursor = "pointer"; });
    m.on("mouseleave", "events", () => { m.getCanvas().style.cursor = ""; });
    const size = new ResizeObserver(() => m.resize());
    size.observe(box.current);
    return () => { size.disconnect(); m.remove(); map.current = null; };
  }, []);

  useEffect(() => {
    if (!ready || !map.current) return;
    (map.current.getSource("events") as GeoJSONSource | undefined)?.setData({
      type: "FeatureCollection",
      features: shown.map((e) => ({ type: "Feature", geometry: { type: "Point", coordinates: [e.lon, e.lat] },
                                    properties: { id: e.id, severity: e.severity, color: COLORS[e.layer] ?? "#8a93a3" } })),
    });
  }, [shown, ready]);

  const countries = useMemo(() => (news ? data?.countries ?? [] : []), [data, news]);
  useEffect(() => {
    if (!ready || !map.current) return;
    const most = Math.max(1, ...countries.map((c) => c.count));
    const heat = new Map(countries.map((c) => [c.id, Math.sqrt(c.count / most)]));  // square root, so one busy country does not hide the rest
    (map.current.getSource("heat") as GeoJSONSource | undefined)?.setData({
      type: "FeatureCollection",
      features: LAND.features.filter((f) => heat.has(String(f.id))).map((f) => ({ ...f, properties: { id: `country:${f.id}`, heat: heat.get(String(f.id)) } })),
    });
  }, [countries, ready]);

  useEffect(() => {
    popup.current?.remove();
    const m = map.current;
    const c = picked?.startsWith("country:") ? countries.find((x) => `country:${x.id}` === picked) : undefined;
    if (c && m && data) {
      const p = new maplibregl.Popup({ closeButton: true, maxWidth: "300px", offset: 8 }).setLngLat([c.lon, c.lat]).setHTML(
        `<strong>${esc(c.name)}</strong><div>${c.count} headline${c.count === 1 ? "" : "s"} in 24 hours${c.ratio ? ` · ${c.ratio}× the usual` : c.usual === 0 ? " · new this week" : " · rarely in the news"}</div>` +
        `<ul>${c.headlines.map((h) => `<li>${h.link ? `<a href="${esc(h.link)}" target="_blank" rel="noopener">${esc(h.title)}</a>` : esc(h.title)}<span> ${esc(h.source ?? "")} · ${ago(h.published, data.now)}</span></li>`).join("")}</ul>`).addTo(m);
      p.on("close", () => setPicked((cur) => (cur === picked ? null : cur)));
      popup.current = p;
      m.easeTo({ center: [c.lon, c.lat], zoom: Math.max(m.getZoom(), 1.8), duration: 600 });
      return;
    }
    const e = shown.find((x) => x.id === picked);
    if (!e || !m || !data) return;
    const p = new maplibregl.Popup({ closeButton: true, maxWidth: "260px", offset: 8 }).setLngLat([e.lon, e.lat]).setHTML(
      `<strong>${esc(e.title)}</strong><div>${esc(data.layers[e.layer] ?? e.layer)} · ${SEVERITY[e.severity]} · ${ago(e.time, data.now)}</div>` +
      (e.detail ? `<div>${esc(e.detail)}</div>` : "") +
      (e.url ? `<a href="${esc(e.url)}" target="_blank" rel="noopener">Open at ${esc(e.source)}</a>` : `<div>${esc(e.source)}</div>`)).addTo(m);
    p.on("close", () => setPicked((cur) => (cur === e.id ? null : cur)));
    popup.current = p;
    m.easeTo({ center: [e.lon, e.lat], zoom: Math.max(m.getZoom(), 2.2), duration: 600 });
  }, [picked]);  // eslint-disable-line react-hooks/exhaustive-deps

  const toggle = (layer: string) => setOff((cur) => { const next = new Set(cur); if (!next.delete(layer)) next.add(layer); return next; });
  const failed = Object.keys(data?.errors ?? {});

  return (
    <Panel title="World events" className="world" right={
      <div className="seg" role="tablist">
        {WINDOWS.map(([h, label]) => <button key={h} role="tab" aria-selected={hours === h} className={hours === h ? "on" : ""} onClick={() => setHours(h)}>{label}</button>)}
      </div>}>
      <div className="chips">
        {Object.entries(data?.layers ?? {}).map(([k, label]) => (
          <button key={k} className={`chip layer ${off.has(k) ? "" : "on"}`} style={{ "--dot": COLORS[k] } as React.CSSProperties}
            onClick={() => toggle(k)} aria-pressed={!off.has(k)} disabled={!counts[k]}>
            <span className="dot" />{label} <span className="num">{counts[k] ?? 0}</span>
          </button>))}
        <button className={`chip layer ${news ? "on" : ""}`} style={{ "--dot": "#f5b041" } as React.CSSProperties} onClick={() => setNews(!news)} aria-pressed={news}
          title="Countries named in the last 24 hours of headlines. The United States is left out, since most market news is about it.">
          <span className="dot sq" />In the news <span className="num">{data?.countries.length ?? 0}</span>
        </button>
      </div>
      <div className="world-body">
        <div className="world-map" ref={box} role="img" aria-label={`World map with ${shown.length} events`}>
          {broken && <p className="empty">This browser cannot draw the map. The list shows the same events.</p>}
        </div>
        <div className="world-side">
        <div className="seg" role="tablist">
          <button role="tab" aria-selected={tab === "events"} className={tab === "events" ? "on" : ""} onClick={() => setTab("events")}>Events</button>
          <button role="tab" aria-selected={tab === "news"} className={tab === "news" ? "on" : ""} onClick={() => setTab("news")}>In the news</button>
          <button role="tab" aria-selected={tab === "risk"} className={tab === "risk" ? "on" : ""} onClick={() => setTab("risk")}>Risk</button>
        </div>
        {tab === "risk" ? (
          <ol className="world-list risk-list">
            {(data?.risk ?? []).length === 0 && <li className="empty"><span className="voice">No country is under visible strain in the last day.</span></li>}
            {(data?.risk ?? []).map((r) => (
              <li key={r.id}>
                <button className={picked === `country:${r.id}` ? "on" : ""} onClick={() => setPicked(`country:${r.id}`)} title="Ranked from the last day of headlines, events on the map and prediction markets. A way to rank, not a forecast.">
                  <span className={`risk-score num ${r.level.toLowerCase()}`}>{r.score}</span>
                  <span className="what">{r.name}<span className="small muted"> {r.drivers.join(" · ")}</span></span>
                  <span className={`small nowrap ${r.level === "High" ? "down" : r.level === "Elevated" ? "warn" : "muted"}`}>{r.level}</span>
                </button>
              </li>))}
          </ol>
        ) : tab === "news" ? (
          <ol className="world-list">
            {countries.length === 0 && <li className="empty"><span className="voice">{news ? "No country stands out in the last 24 hours of headlines." : "The news layer is switched off."}</span></li>}
            {countries.map((c) => (
              <li key={c.id}>
                <button className={picked === `country:${c.id}` ? "on" : ""} onClick={() => setPicked(`country:${c.id}`)}>
                  <span className="dot sq" style={{ background: "#f5b041" }} />
                  <span className="what">{c.name}<span className="small muted"> {c.headlines[0]?.title}</span></span>
                  <span className="small nowrap num muted" title={c.ratio ? `${c.ratio} times its usual daily count` : c.usual === 0 ? "Not mentioned earlier this week" : "Rarely mentioned this week"}>{c.count}{c.ratio && c.ratio >= 2 ? ` · ${c.ratio}×` : ""}</span>
                </button>
              </li>))}
          </ol>
        ) : (
        <ol className="world-list">
          {top.length === 0 && <li className="empty">{data ? <span className="voice">Nothing in this window. The world is <b>quiet.</b></span> : <span className="redact w12 loading" />}</li>}
          {top.map((e) => (
            <li key={e.id}>
              <button className={picked === e.id ? "on" : ""} onClick={() => setPicked(e.id)}>
                <span className="dot" style={{ background: COLORS[e.layer] }} />
                <span className="what">{e.title}<span className="small muted"> {e.detail}</span></span>
                <span className={`small nowrap ${e.severity === 3 ? "down" : "muted"}`}>{data ? ago(e.time, data.now) : ""}</span>
              </button>
            </li>))}
        </ol>)}
        </div>
      </div>
      <p className={`age ${failed.length ? "warn" : ""}`}>
        {shown.length} events from USGS, NASA, GDACS and the US weather service{data?.age != null ? ` · updated ${ago(data.now - data.age, data.now)}` : ""}
        {failed.length ? ` · not answering: ${failed.join(", ")}` : ""}
      </p>
    </Panel>
  );
}
