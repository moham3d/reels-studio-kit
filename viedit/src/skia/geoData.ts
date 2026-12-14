import fs from "node:fs";
import path from "node:path";
import { createRequire } from "node:module";
import { geoMercator, geoNaturalEarth1, geoPath, type GeoPermissibleObjects, type GeoProjection } from "d3-geo";
import { feature } from "topojson-client";
import type { Topology, GeometryCollection } from "topojson-specification";

const require = createRequire(import.meta.url);

export type GeoRegionPreset = "egypt" | "nile" | "mena" | "mediterranean" | "world";

export interface GeoLandmark {
  name: string;
  ar: string;
  lon: number;
  lat: number;
}

export const EGYPT_LANDMARKS: Record<string, GeoLandmark> = {
  cairo: { name: "Cairo", ar: "القاهرة", lon: 31.2357, lat: 30.0444 },
  giza: { name: "Giza Pyramids", ar: "أهرامات الجيزة", lon: 31.1342, lat: 29.9792 },
  alexandria: { name: "Alexandria", ar: "الإسكندرية", lon: 29.9187, lat: 31.2001 },
  luxor: { name: "Luxor", ar: "الأقصر", lon: 32.6396, lat: 25.6872 },
  aswan: { name: "Aswan", ar: "أسوان", lon: 32.8998, lat: 24.0889 },
  "wadi-al-hitan": { name: "Wadi Al-Hitan", ar: "وادي الحيتان", lon: 30.045, lat: 29.275 },
  "white-desert": { name: "White Desert", ar: "الصحراء البيضاء", lon: 28.0, lat: 27.3 },
  siwa: { name: "Siwa Oasis", ar: "واحة سيوة", lon: 25.5197, lat: 29.2032 },
  "abu-simbel": { name: "Abu Simbel", ar: "أبو سمبل", lon: 31.6258, lat: 22.3372 },
  sinai: { name: "Sinai", ar: "سيناء", lon: 33.8, lat: 29.5 },
};

/** Simplified Natural-Earth-aligned Nile River course from Lake Victoria / Sudan through Egypt to the Delta. */
export const NILE_RIVER_GEOJSON: GeoPermissibleObjects = {
  type: "Feature",
  properties: { name: "Nile River" },
  geometry: {
    type: "MultiLineString",
    coordinates: [
      // Main Nile from Khartoum -> Aswan -> Luxor -> Cairo -> Rosetta/Damietta Delta
      [
        [32.55, 15.6],
        [33.95, 17.7],
        [33.3, 19.5],
        [30.5, 19.2],
        [31.35, 21.8],
        [32.88, 24.09],
        [32.72, 25.69],
        [32.15, 26.15],
        [31.18, 27.18],
        [30.76, 28.1],
        [31.23, 30.05],
        [30.42, 31.4],
      ],
      // Damietta branch
      [
        [31.23, 30.05],
        [31.35, 30.8],
        [31.82, 31.52],
      ],
    ],
  },
} as unknown as GeoPermissibleObjects;

interface RegionBounds {
  west: number;
  south: number;
  east: number;
  north: number;
  useNaturalEarth?: boolean;
}

const REGION_BOUNDS: Record<GeoRegionPreset, RegionBounds> = {
  egypt: { west: 24.2, south: 21.3, east: 37.2, north: 32.2 },
  nile: { west: 23.0, south: 14.5, east: 38.5, north: 32.6 },
  mena: { west: 5.0, south: 12.0, east: 56.0, north: 40.0 },
  mediterranean: { west: -6.0, south: 28.0, east: 38.0, north: 46.0 },
  world: { west: -170, south: -58, east: 178, north: 78, useNaturalEarth: true },
};

let countries50mCache: any = null;
let countries110mCache: any = null;

function loadWorldAtlas(res: "50m" | "110m"): any {
  if (res === "50m" && countries50mCache) return countries50mCache;
  if (res === "110m" && countries110mCache) return countries110mCache;

  const pkgPath = require.resolve(`world-atlas/countries-${res}.json`);
  const topo = JSON.parse(fs.readFileSync(pkgPath, "utf8")) as Topology<{
    countries: GeometryCollection;
  }>;
  const fc = feature(topo, topo.objects.countries);
  if (res === "50m") countries50mCache = fc;
  else countries110mCache = fc;
  return fc;
}

export interface ProjectedRegion {
  region: GeoRegionPreset;
  projection: GeoProjection;
  pathGenerator: ReturnType<typeof geoPath>;
  countries: any[];
  egyptFeature: any | null;
  nilePathSvg: string | null;
}

/**
 * Builds a `d3-geo` projection fitted to `(x, y, w, h)` for the requested region
 * using bundled Natural Earth TopoJSON (`world-atlas` 50m for regional detail, 110m for world).
 */
export function buildProjectedRegion(
  region: GeoRegionPreset,
  box: { x: number; y: number; w: number; h: number }
): ProjectedRegion {
  const bounds = REGION_BOUNDS[region] ?? REGION_BOUNDS.egypt;
  const fc = loadWorldAtlas(region === "world" ? "110m" : "50m");

  const bboxFeature: any = {
    type: "Feature",
    properties: {},
    geometry: {
      type: "MultiPoint",
      coordinates: [
        [bounds.west, bounds.south],
        [bounds.east, bounds.south],
        [bounds.east, bounds.north],
        [bounds.west, bounds.north],
      ],
    },
  };

  const proj = (bounds.useNaturalEarth ? geoNaturalEarth1() : geoMercator()).fitExtent(
    [
      [box.x + 18, box.y + 18],
      [box.x + box.w - 18, box.y + box.h - 18],
    ],
    bboxFeature
  );
  const pathGen = geoPath(proj);

  const features: any[] = Array.isArray(fc?.features) ? fc.features : [];
  // ISO numeric code for Egypt is "818"
  const egyptFeature = features.find((f) => String(f?.id) === "818") ?? null;
  const nilePathSvg =
    region === "egypt" || region === "nile" || region === "mena"
      ? pathGen(NILE_RIVER_GEOJSON) || null
      : null;

  return {
    region,
    projection: proj,
    pathGenerator: pathGen,
    countries: features,
    egyptFeature,
    nilePathSvg,
  };
}
