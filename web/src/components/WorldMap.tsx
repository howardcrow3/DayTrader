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
const COLORS: Record<string, string> = { quake: "#f5b041", fire: "#ff6b6b", storm: "#8fb8ff", volcano: "#d9937f", flood: "#7fd1dc", alert: "#e6e9ef", weather: "#8fd8a8" };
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
  sources: { land: { type: "geojson", data: LAND }, borders: { type: "geojson", data: BORDERS }, events: { type: "geojson", data: { type: "FeatureCollection", features: [] } } },
  layers: [
    { id: "sea", type: "background", paint: { "background-color": "#050608" } },
    { id: "land", type: "fill", source: "land", paint: { "fill-color": "#11141a" } },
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
  const [off, setOff] = useState<Set<string>>(new Set());
  const [picked, setPicked] = useState<string | null>(null);
  const { data } = useQuery({ queryKey: ["world", hours], queryFn: () => api.world(hours), refetchInterval: 120_000 });
  const box = useRef<HTMLDivElement>(null), map = useRef<maplibregl.Map | null>(null), popup = useRef<maplibregl.Popup | null>(null);
  const [ready, setReady] = useState(false), [broken, setBroken] = useState(false);

  const shown = useMemo(() => (data?.events ?? []).filter((e) => !off.has(e.layer)), [data, off]);
  const counts = useMemo(() => {
    const c: Record<string, number> = {};
    for (const e of data?.events ?? []) c[e.layer] = (c[e.layer] ?? 0) + 1;
    return c;
  }, [data]);
  const top = useMemo(() => [...shown].sort((a, b) => b.severity - a.severity || b.time - a.time).slice(0, 40), [shown]);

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
    m.on("click", "events", (ev) => { const f = ev.features?.[0]; if (f) setPicked(String(f.properties?.id)); });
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

  useEffect(() => {
    popup.current?.remove();
    const e = shown.find((x) => x.id === picked), m = map.current;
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
      </div>
      <div className="world-body">
        <div className="world-map" ref={box} role="img" aria-label={`World map with ${shown.length} events`}>
          {broken && <p className="empty">This browser cannot draw the map. The list shows the same events.</p>}
        </div>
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
        </ol>
      </div>
      <p className={`age ${failed.length ? "warn" : ""}`}>
        {shown.length} events from USGS, NASA, GDACS and the US weather service{data?.age != null ? ` · updated ${ago(data.now - data.age, data.now)}` : ""}
        {failed.length ? ` · not answering: ${failed.join(", ")}` : ""}
      </p>
    </Panel>
  );
}
