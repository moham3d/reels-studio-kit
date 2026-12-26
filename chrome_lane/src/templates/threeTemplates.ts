import * as THREE from "three";
import { RoomEnvironment } from "three/examples/jsm/environments/RoomEnvironment.js";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { numProp, strProp, type OverlayController, type OverlayInitOptions } from "./types.js";

function boolProp(props: Record<string, unknown>, key: string, fallback: boolean): boolean {
  const v = props[key];
  if (typeof v === "boolean") return v;
  if (typeof v === "string") {
    const s = v.trim().toLowerCase();
    if (s === "true" || s === "1" || s === "yes") return true;
    if (s === "false" || s === "0" || s === "no") return false;
  }
  return fallback;
}

function objProp(props: Record<string, unknown>, key: string): Record<string, unknown> {
  const v = props[key];
  return v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : {};
}

function makeNewsprintTexture(colorHex: string, grain: number, vignette: number, w: number, h: number): THREE.CanvasTexture {
  const canvas = document.createElement("canvas");
  canvas.width = Math.min(512, Math.max(128, Math.round(w / 2)));
  canvas.height = Math.min(512, Math.max(128, Math.round(h / 2)));
  const ctx = canvas.getContext("2d")!;
  ctx.fillStyle = colorHex;
  ctx.fillRect(0, 0, canvas.width, canvas.height);

  if (grain > 0.005) {
    const img = ctx.getImageData(0, 0, canvas.width, canvas.height);
    const data = img.data;
    const amp = Math.round(22 * grain);
    let seed = 1337;
    const rand = () => {
      seed = (seed * 1664525 + 1013904223) >>> 0;
      return seed / 4294967296 - 0.5;
    };
    for (let i = 0; i < data.length; i += 4) {
      const n = Math.round(rand() * amp);
      data[i] = Math.max(0, Math.min(255, data[i] + n));
      data[i + 1] = Math.max(0, Math.min(255, data[i + 1] + n));
      data[i + 2] = Math.max(0, Math.min(255, data[i + 2] + n));
    }
    ctx.putImageData(img, 0, 0);
  }

  if (vignette > 0.005) {
    const cx = canvas.width / 2;
    const cy = canvas.height / 2;
    const r = Math.max(cx, cy);
    const grad = ctx.createRadialGradient(cx, cy, r * 0.35, cx, cy, r * 1.15);
    grad.addColorStop(0, "rgba(0,0,0,0)");
    grad.addColorStop(1, `rgba(26,24,22,${(0.45 * vignette).toFixed(3)})`);
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, canvas.width, canvas.height);
  }

  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

function makeGradientTexture(
  colorStart: string,
  colorEnd: string,
  direction: string,
  grain: number,
  vignette: number,
  w: number,
  h: number
): THREE.CanvasTexture {
  const canvas = document.createElement("canvas");
  canvas.width = Math.min(512, Math.max(128, Math.round(w / 2)));
  canvas.height = Math.min(512, Math.max(128, Math.round(h / 2)));
  const ctx = canvas.getContext("2d")!;
  let grad: CanvasGradient;
  if (direction === "horizontal") {
    grad = ctx.createLinearGradient(0, 0, canvas.width, 0);
  } else if (direction === "radial") {
    const cx = canvas.width / 2;
    const cy = canvas.height / 2;
    grad = ctx.createRadialGradient(cx, cy, 0, cx, cy, Math.max(cx, cy));
  } else {
    grad = ctx.createLinearGradient(0, 0, 0, canvas.height);
  }
  grad.addColorStop(0, colorStart);
  grad.addColorStop(1, colorEnd);
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, canvas.width, canvas.height);
  if (grain > 0.005) {
    const img = ctx.getImageData(0, 0, canvas.width, canvas.height);
    const data = img.data;
    const amp = Math.round(22 * grain);
    let seed = 1337;
    const rand = () => {
      seed = (seed * 1664525 + 1013904223) >>> 0;
      return seed / 4294967296 - 0.5;
    };
    for (let i = 0; i < data.length; i += 4) {
      const n = Math.round(rand() * amp);
      data[i] = Math.max(0, Math.min(255, data[i] + n));
      data[i + 1] = Math.max(0, Math.min(255, data[i + 1] + n));
      data[i + 2] = Math.max(0, Math.min(255, data[i + 2] + n));
    }
    ctx.putImageData(img, 0, 0);
  }
  if (vignette > 0.005) {
    const cx = canvas.width / 2;
    const cy = canvas.height / 2;
    const r = Math.max(cx, cy);
    const vg = ctx.createRadialGradient(cx, cy, r * 0.35, cx, cy, r * 1.15);
    vg.addColorStop(0, "rgba(0,0,0,0)");
    vg.addColorStop(1, `rgba(0,0,0,${(0.45 * vignette).toFixed(3)})`);
    ctx.fillStyle = vg;
    ctx.fillRect(0, 0, canvas.width, canvas.height);
  }
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}

function addInkOutlines(root: THREE.Object3D, colorHex: string, thresholdAngle: number, opacity: number): void {
  const lineMat = new THREE.LineBasicMaterial({
    color: new THREE.Color(colorHex),
    transparent: opacity < 1,
    opacity,
  });
  const meshes: THREE.Mesh[] = [];
  root.traverse((obj) => {
    if (obj instanceof THREE.Mesh && obj.geometry) {
      meshes.push(obj);
    }
  });
  for (const mesh of meshes) {
    const edges = new THREE.EdgesGeometry(mesh.geometry, thresholdAngle);
    const lines = new THREE.LineSegments(edges, lineMat);
    lines.name = "__ink_outline__";
    mesh.add(lines);
  }
}

function disposeSceneResources(scene: THREE.Scene): void {
  const geometries = new Set<THREE.BufferGeometry>();
  const materials = new Set<THREE.Material>();
  scene.traverse((obj) => {
    const geo = (obj as { geometry?: THREE.BufferGeometry }).geometry;
    if (geo) geometries.add(geo);
    const mat = (obj as { material?: THREE.Material | THREE.Material[] }).material;
    if (Array.isArray(mat)) {
      mat.forEach((m) => m && materials.add(m));
    } else if (mat) {
      materials.add(mat);
    }
  });
  geometries.forEach((g) => g.dispose());
  materials.forEach((m) => m.dispose());
}

/**
 * 4. three-artifact-spin: Rotating 3D glTF artifact (or procedural gilded pyramid/obelisk
 * when no `modelUrl` is supplied) rendered with transparent RGBA alpha, studio IBL for
 * realistic metallic materials, and optional pen-and-ink edge outlines.
 */
export async function createThreeArtifactSpin(opts: OverlayInitOptions): Promise<OverlayController> {
  const { container, width, height, props } = opts;

  const styleMode = strProp(props, "style", "").trim().toLowerCase();
  const isPaperCollage = styleMode === "paper-collage-3d";
  const bgCfg = objProp(props, "background");
  const matCfg = objProp(props, "materials");
  const litCfg = objProp(props, "lighting");
  const camCfg = objProp(props, "camera");

  const bgMode = String(bgCfg.mode ?? "transparent").trim().toLowerCase();
  const bgColorHex = String(bgCfg.color ?? (isPaperCollage ? "#E8DEC8" : "#121418"));
  const bgColorEndHex = String(bgCfg.color_end ?? "#1A1816");
  const bgGradDir = String(bgCfg.gradient_direction ?? "vertical").trim().toLowerCase();
  const bgGrain = typeof bgCfg.grain === "number" ? bgCfg.grain : 0.0;
  const bgVignette = typeof bgCfg.vignette === "number" ? bgCfg.vignette : 0.0;
  const distScale = typeof camCfg.distance_scale === "number" ? Math.max(0.15, Math.min(5, camCfg.distance_scale)) : 1.0;
  const focalMm = typeof camCfg.focal_length_mm === "number" ? Math.max(12, Math.min(200, camCfg.focal_length_mm)) : 50;
  const explicitFov = typeof camCfg.fov_deg === "number" ? Math.max(5, Math.min(120, camCfg.fov_deg)) : null;
  const cameraFov = explicitFov ?? (2 * Math.atan(24 / (2 * focalMm)) * 180) / Math.PI;
  const fitMargin = typeof camCfg.fit_margin === "number" ? Math.max(0, Math.min(1.5, camCfg.fit_margin)) : null;
  const cameraPreset = String(camCfg.preset ?? strProp(props, "cameraPreset", "turntable")).trim().toLowerCase();
  const startAngleDeg = typeof camCfg.start_angle_deg === "number" ? camCfg.start_angle_deg : null;
  const endAngleDeg = typeof camCfg.end_angle_deg === "number" ? camCfg.end_angle_deg : null;
  const explicitRadius = typeof camCfg.radius === "number" ? Math.max(0.1, camCfg.radius) : null;
  const explicitHeight = typeof camCfg.height === "number" ? camCfg.height : null;

  const renderer = new THREE.WebGLRenderer({
    alpha: bgMode === "transparent",
    antialias: true,
    preserveDrawingBuffer: true,
  });
  renderer.setSize(width, height, false);
  renderer.setPixelRatio(1);
  if (bgMode === "transparent") {
    renderer.setClearColor(0x000000, 0);
  } else {
    renderer.setClearColor(new THREE.Color(bgColorHex), 1);
  }
  renderer.toneMapping = bgMode === "transparent" || isPaperCollage ? THREE.NoToneMapping : THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = numProp(props, "exposure", 1.0);
  container.appendChild(renderer.domElement);

  const scene = new THREE.Scene();
  if (bgMode === "gradient") {
    scene.background = makeGradientTexture(bgColorHex, bgColorEndHex, bgGradDir, bgGrain, bgVignette, width, height);
  } else if (bgMode === "newsprint") {
    scene.background = makeNewsprintTexture(bgColorHex, bgGrain, bgVignette, width, height);
  } else if (bgMode === "solid") {
    scene.background = bgGrain > 0.005 || bgVignette > 0.005
      ? makeNewsprintTexture(bgColorHex, bgGrain, bgVignette, width, height)
      : new THREE.Color(bgColorHex);
  }

  const pmrem = new THREE.PMREMGenerator(renderer);
  const envTarget = pmrem.fromScene(new RoomEnvironment(), 0.04);
  scene.environment = envTarget.texture;
  const envIntensity = typeof litCfg.environment_intensity === "number" ? litCfg.environment_intensity : (typeof bgCfg.environment_strength === "number" ? bgCfg.environment_strength : (isPaperCollage ? 0.18 : 0.35));
  scene.environmentIntensity = numProp(props, "envIntensity", envIntensity);
  pmrem.dispose();

  const camera = new THREE.PerspectiveCamera(cameraFov, width / height, 0.1, 100);
  const baseZ = explicitRadius ?? (fitMargin !== null ? ((2.35 * 0.5 * (1 + fitMargin)) / Math.max(0.05, Math.tan((cameraFov * Math.PI) / 360))) * distScale : 5.1 * distScale);
  const camY = explicitHeight !== null ? explicitHeight : 0.55 * distScale;
  camera.position.set(0, camY, baseZ);
  camera.lookAt(0, 0, 0);

  const keyCfg = objProp(litCfg, "key");
  const fillCfg = objProp(litCfg, "fill");
  const rimCfg = objProp(litCfg, "rim");
  const ambCfg = objProp(litCfg, "ambient");
  const keyStrength = typeof keyCfg.intensity === "number" ? keyCfg.intensity : (typeof litCfg.key_strength === "number" ? litCfg.key_strength : 1.0);
  const fillStrength = typeof fillCfg.intensity === "number" ? fillCfg.intensity : (typeof litCfg.fill_strength === "number" ? litCfg.fill_strength : 0.35);
  const ambientStrength = typeof ambCfg.intensity === "number" ? ambCfg.intensity : (typeof litCfg.ambient_strength === "number" ? litCfg.ambient_strength : 0.25);
  const keyColor = new THREE.Color(String(keyCfg.color ?? (isPaperCollage ? "#FFF5E4" : "#FFFFFF")));
  const fillColor = new THREE.Color(String(fillCfg.color ?? "#D8E0F0"));
  const ambColor = new THREE.Color(String(ambCfg.color ?? "#FFFFFF"));
  const keyAngleRad = ((typeof litCfg.key_angle_deg === "number" ? litCfg.key_angle_deg : 35) * Math.PI) / 180;

  if (ambientStrength > 0) {
    scene.add(new THREE.AmbientLight(ambColor, Math.max(0, 0.4 + ambientStrength * 1.4)));
  }
  if (keyCfg.enabled !== false && keyStrength > 0) {
    const key = new THREE.DirectionalLight(keyColor, (isPaperCollage ? 1.15 : 1.6) * keyStrength);
    if (Array.isArray(keyCfg.position) && keyCfg.position.length === 3) {
      key.position.set(Number(keyCfg.position[0]), Number(keyCfg.position[1]), Number(keyCfg.position[2]));
    } else {
      key.position.set(Math.sin(keyAngleRad) * 6.0, 5.5, Math.cos(keyAngleRad) * 6.0);
    }
    scene.add(key);
  }
  if (fillCfg.enabled !== false && fillStrength > 0) {
    const fill = new THREE.DirectionalLight(fillColor, 0.9 * fillStrength);
    fill.position.set(-Math.sin(keyAngleRad) * 4.5, 2.0, -2.5);
    scene.add(fill);
  }
  if (rimCfg.enabled === true) {
    const rim = new THREE.DirectionalLight(new THREE.Color(String(rimCfg.color ?? "#FFFFFF")), Number(rimCfg.intensity ?? 0.6));
    rim.position.set(0, 3.0, -5.0);
    scene.add(rim);
  }

  const pivot = new THREE.Group();
  scene.add(pivot);

  const modelUrl = strProp(props, "modelUrl", "");
  const newsprintHex = String(matCfg.newsprint ?? "#E8DEC8");
  const hotRedHex = String(matCfg.hot_red ?? "#D93829");
  const mustardHex = String(matCfg.mustard ?? "#D49E2A");
  const halftoneHex = String(matCfg.halftone_gray ?? "#8E8A82");
  const keepOriginal = typeof matCfg.keep_original === "boolean" ? matCfg.keep_original : true;
  const overridePalette = typeof matCfg.override_palette === "boolean" ? matCfg.override_palette : false;
  const targetRoughness = typeof matCfg.roughness === "number" ? Math.max(0, Math.min(1, matCfg.roughness)) : null;
  const overrides = Array.isArray(matCfg.overrides) ? (matCfg.overrides as Array<Record<string, unknown>>) : [];
  const accentHex = strProp(props, "color", isPaperCollage ? hotRedHex : "#D97706");
  const targetSize = numProp(props, "targetSize", 2.35);

  if (modelUrl) {
    const loader = new GLTFLoader();
    const gltf = await loader.loadAsync(modelUrl);
    const box = new THREE.Box3().setFromObject(gltf.scene);
    const size = box.getSize(new THREE.Vector3());
    const maxDim = Math.max(size.x, size.y, size.z) || 1;
    const scale = targetSize / maxDim;
    gltf.scene.scale.setScalar(scale);
    const center = box.getCenter(new THREE.Vector3());
    gltf.scene.position.sub(center.multiplyScalar(scale));

    // Only modify GLB materials if explicitly requested (never silently recolor!)
    gltf.scene.traverse((obj) => {
      if (obj instanceof THREE.Mesh && obj.material) {
        const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
        for (const m of mats) {
          if (!(m instanceof THREE.MeshStandardMaterial)) continue;
          if (targetRoughness !== null) m.roughness = targetRoughness;
          if (overridePalette && !keepOriginal && !m.map) {
            const hsl = { h: 0, s: 0, l: 0 };
            m.color.getHSL(hsl);
            if (hsl.s > 0.25 && (hsl.h < 0.08 || hsl.h > 0.92)) {
              m.color.set(hotRedHex);
            } else if (hsl.s > 0.25 && hsl.h >= 0.08 && hsl.h < 0.18) {
              m.color.set(mustardHex);
            } else if (hsl.l > 0.45) {
              m.color.set(newsprintHex);
            } else {
              m.color.set(halftoneHex);
            }
          }
          for (const ov of overrides) {
            const tgt = String(ov.target ?? "").trim().toLowerCase();
            if (!tgt) continue;
            if (obj.name.toLowerCase().includes(tgt) || m.name.toLowerCase().includes(tgt)) {
              if (typeof ov.base_color === "string") m.color.set(ov.base_color);
              if (typeof ov.roughness === "number") m.roughness = ov.roughness;
              if (typeof ov.metallic === "number") m.metalness = ov.metallic;
              if (typeof ov.emission_color === "string") m.emissive.set(ov.emission_color);
              if (typeof ov.emission_strength === "number") m.emissiveIntensity = ov.emission_strength;
              if (typeof ov.opacity === "number") {
                m.opacity = ov.opacity;
                m.transparent = ov.opacity < 1.0;
              }
            }
          }
        }
      }
    });
    pivot.add(gltf.scene);
  } else {
    // Procedural fallback when no modelUrl is supplied
    const stoneMat = new THREE.MeshStandardMaterial({
      color: new THREE.Color(isPaperCollage ? newsprintHex : accentHex),
      roughness: targetRoughness ?? (isPaperCollage ? 0.92 : 0.42),
      metalness: isPaperCollage ? 0.02 : 0.28,
    });
    const pyrGeo = new THREE.ConeGeometry(1.45, 1.9, 4);
    const pyr = new THREE.Mesh(pyrGeo, stoneMat);
    pyr.position.y = 0.05;
    pyr.rotation.y = Math.PI / 4;
    pivot.add(pyr);

    const capMat = new THREE.MeshStandardMaterial({
      color: isPaperCollage ? new THREE.Color(hotRedHex) : 0xfde68a,
      emissive: isPaperCollage ? 0x000000 : 0xb45309,
      emissiveIntensity: isPaperCollage ? 0.0 : 0.45,
      roughness: targetRoughness ?? (isPaperCollage ? 0.9 : 0.2),
      metalness: isPaperCollage ? 0.05 : 0.85,
    });
    const capGeo = new THREE.ConeGeometry(0.38, 0.5, 4);
    const cap = new THREE.Mesh(capGeo, capMat);
    cap.position.y = 0.78;
    cap.rotation.y = Math.PI / 4;
    pivot.add(cap);

    const ringGeo = new THREE.TorusGeometry(1.85, 0.03, 12, 64);
    const ringMat = new THREE.MeshStandardMaterial({
      color: isPaperCollage ? new THREE.Color(mustardHex) : 0x1e3a5f,
      metalness: isPaperCollage ? 0.08 : 0.6,
      roughness: targetRoughness ?? (isPaperCollage ? 0.9 : 0.3),
    });
    const ring = new THREE.Mesh(ringGeo, ringMat);
    ring.rotation.x = Math.PI / 2;
    ring.position.y = -0.9;
    pivot.add(ring);
  }

  const inkOutline = boolProp(props, "inkOutline", isPaperCollage);
  if (inkOutline) {
    const outlineColor = strProp(props, "outlineColor", isPaperCollage ? String(matCfg.ink ?? "#1A1816") : "#2B1810");
    const outlineThreshold = numProp(props, "outlineThreshold", isPaperCollage ? 24 : 28);
    const outlineOpacity = Math.max(0.05, Math.min(1, numProp(props, "outlineOpacity", isPaperCollage ? 0.92 : 0.72)));
    addInkOutlines(pivot, outlineColor, outlineThreshold, outlineOpacity);
  }

  const rotations = numProp(props, "rotations", 1.0);
  const tiltXRad = (numProp(props, "tiltX", 0) * Math.PI) / 180;
  const floatAmp = numProp(props, "floatAmp", isPaperCollage ? 0.06 : 0.0);

  return {
    seekFrame(_frame, timeSec, durationSec) {
      const p = Math.min(1, timeSec / Math.max(0.1, durationSec));
      if (cameraPreset === "push-in") {
        pivot.rotation.y = (p - 0.5) * 0.45 + tiltXRad * 0.1;
        pivot.rotation.x = tiltXRad;
        camera.position.set(0.35 * (1 - p) * distScale, camY - 0.2 * p, baseZ * (1.06 - 0.28 * p));
        camera.lookAt(0, 0, 0);
      } else if (cameraPreset === "cutaway-reveal") {
        pivot.rotation.y = (p - 0.35) * Math.PI * 0.65;
        pivot.rotation.x = tiltXRad + 0.18 * (1 - p * 2);
        camera.position.set(Math.sin(p * 1.1 - 0.4) * 0.9 * distScale, camY + 0.4 - p * 1.15, baseZ * 0.96);
        camera.lookAt(0, 0, 0);
      } else if (cameraPreset === "orbit") {
        const a0 = startAngleDeg !== null ? (startAngleDeg * Math.PI) / 180 : -Math.PI * 0.45;
        const a1 = endAngleDeg !== null ? (endAngleDeg * Math.PI) / 180 : a0 + Math.PI * 1.25;
        pivot.rotation.y = a0 + p * (a1 - a0);
        pivot.rotation.x = tiltXRad + Math.sin(p * Math.PI) * 0.14;
        camera.position.set(0, camY + Math.sin(p * Math.PI) * 0.35, baseZ);
        camera.lookAt(0, 0, 0);
      } else {
        const a0 = startAngleDeg !== null ? (startAngleDeg * Math.PI) / 180 : 0;
        const a1 = endAngleDeg !== null ? (endAngleDeg * Math.PI) / 180 : a0 + Math.PI * 2 * rotations;
        pivot.rotation.y = a0 + p * (a1 - a0);
        pivot.rotation.x = tiltXRad;
        camera.position.set(0, camY, baseZ);
        camera.lookAt(0, 0, 0);
      }
      if (floatAmp > 0) pivot.position.y = Math.sin(p * Math.PI * 2) * floatAmp;
      renderer.render(scene, camera);
    },
    destroy() {
      scene.environment = null;
      envTarget.dispose();
      disposeSceneResources(scene);
      renderer.dispose();
    },
  };
}

/**
 * 10. three-compass-rose: Rotating 3D gilded brass cartography compass / astrolabe
 * with articulated armillary rings and directional star needle (transparent RGBA alpha).
 */
export async function createThreeCompassRose(opts: OverlayInitOptions): Promise<OverlayController> {
  const { container, width, height, props } = opts;

  const renderer = new THREE.WebGLRenderer({
    alpha: true,
    antialias: true,
    preserveDrawingBuffer: true,
  });
  renderer.setSize(width, height, false);
  renderer.setPixelRatio(1);
  renderer.setClearColor(0x000000, 0);
  container.appendChild(renderer.domElement);

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(40, width / height, 0.1, 100);
  camera.position.set(0, 0.9, 5.4);
  camera.lookAt(0, 0, 0);

  scene.add(new THREE.AmbientLight(0xfff4e0, 1.2));
  const key = new THREE.DirectionalLight(0xffd28a, 2.4);
  key.position.set(4, 6, 5);
  scene.add(key);
  const rim = new THREE.DirectionalLight(0xea580c, 1.15);
  rim.position.set(-4, -2, -3);
  scene.add(rim);

  const accentHex = strProp(props, "color", "#D97706");
  const brassMat = new THREE.MeshStandardMaterial({
    color: new THREE.Color(accentHex),
    metalness: 0.78,
    roughness: 0.24,
  });
  const darkMat = new THREE.MeshStandardMaterial({
    color: 0x1e3a5f,
    metalness: 0.65,
    roughness: 0.35,
  });
  const needleMat = new THREE.MeshStandardMaterial({
    color: 0xea580c,
    emissive: 0x9a3412,
    emissiveIntensity: 0.4,
    metalness: 0.5,
    roughness: 0.28,
  });

  const root = new THREE.Group();
  scene.add(root);

  const outerRing = new THREE.Mesh(new THREE.TorusGeometry(1.55, 0.055, 16, 72), brassMat);
  root.add(outerRing);

  const innerRing = new THREE.Mesh(new THREE.TorusGeometry(1.18, 0.038, 14, 64), darkMat);
  root.add(innerRing);

  const meridianRing = new THREE.Mesh(new THREE.TorusGeometry(1.36, 0.03, 12, 64), brassMat);
  meridianRing.rotation.x = Math.PI / 3;
  root.add(meridianRing);

  // 4 cardinal points + rotating needle
  const starGroup = new THREE.Group();
  for (let i = 0; i < 4; i++) {
    const spike = new THREE.Mesh(new THREE.ConeGeometry(0.16, 1.05, 4), i === 0 ? needleMat : brassMat);
    spike.position.set(0, 0.52, 0);
    const arm = new THREE.Group();
    arm.add(spike);
    arm.rotation.z = (i * Math.PI) / 2;
    starGroup.add(arm);
  }
  const hub = new THREE.Mesh(new THREE.SphereGeometry(0.2, 20, 20), brassMat);
  starGroup.add(hub);
  root.add(starGroup);

  const rotations = numProp(props, "rotations", 1.0);

  return {
    seekFrame(_frame, timeSec, durationSec) {
      const p = Math.min(1, timeSec / Math.max(0.1, durationSec));
      root.rotation.y = p * Math.PI * 2 * rotations;
      root.rotation.x = Math.sin(p * Math.PI * 2) * 0.22;
      innerRing.rotation.y = -p * Math.PI * 3;
      meridianRing.rotation.z = p * Math.PI * 2;
      starGroup.rotation.z = Math.sin(p * Math.PI * 4) * 0.45;
      renderer.render(scene, camera);
    },
    destroy() {
      renderer.dispose();
    },
  };
}
