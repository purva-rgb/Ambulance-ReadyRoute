import maplibregl, { Map as MLMap } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { useEffect, useRef } from "react";

export const OSM_STYLE: any = {
  version: 8,
  glyphs: "https://demotiles.maplibre.org/font/{fontstack}/{range}.pbf",
  sources: {
    osm: {
      type: "raster",
      tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"],
      tileSize: 256,
      attribution: "© OpenStreetMap contributors",
      maxzoom: 19,
    },
  },
  layers: [{ id: "osm", type: "raster", source: "osm", paint: { "raster-saturation": 0.15, "raster-contrast": 0.05 } }],
};

const EMPTY = { type: "FeatureCollection", features: [] } as any;

/** Map with named GeoJSON sources; parent pushes data via setData(name, fc). */
export function MapView({ center, zoom, onReady, className }: {
  center: [number, number]; zoom: number; className?: string;
  onReady: (map: MLMap, setData: (name: string, fc: any) => void) => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!ref.current) return;
    const map = new maplibregl.Map({ container: ref.current, style: OSM_STYLE, center: [center[1], center[0]], zoom });
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), "bottom-right");
    const setData = (name: string, fc: any) => {
      const src = map.getSource(name) as maplibregl.GeoJSONSource | undefined;
      if (src) src.setData(fc ?? EMPTY);
    };
    // add our layers as soon as the style is ready; "load" would also wait for every base tile to download
    map.once("style.load", () => onReady(map, setData));
    return () => map.remove();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return <div ref={ref} className={className ?? "map"} />;
}

export const emptyFc = () => ({ type: "FeatureCollection", features: [] as any[] });
export const pointFc = (items: any[], props: (x: any) => any) => ({
  type: "FeatureCollection",
  features: items.map((x) => ({ type: "Feature", geometry: { type: "Point", coordinates: [x.lon, x.lat] }, properties: props(x) })),
});
