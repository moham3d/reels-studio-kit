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

  const renderer = new THREE.WebGLRenderer({
    alpha: true,
    antialias: true,
    preserveDrawingBuffer: true,
  });
  renderer.setSize(width, height, false);
  renderer.setPixelRatio(1);
  renderer.setClearColor(0x000000, 0);
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = numProp(props, "exposure", 1.15);
  container.appendChild(renderer.domElement);

  const scene = new THREE.Scene();
  const pmrem = new THREE.PMREMGenerator(renderer);
  const envTarget = pmrem.fromScene(new RoomEnvironment(), 0.04);
  scene.environment = envTarget.texture;
  scene.environmentIntensity = numProp(props, "envIntensity", 0.9);
  pmrem.dispose();

  const camera = new THREE.PerspectiveCamera(42, width / height, 0.1, 100);
  camera.position.set(0, 0.55, 5.1);
  camera.lookAt(0, 0, 0);

  const styleMode = strProp(props, "style", "").trim().toLowerCase();
  const isPaperCollage = styleMode === "paper-collage-3d";
  const cameraPreset = strProp(props, "cameraPreset", "turntable").trim().toLowerCase();

  // Lighting: flat matte documentary lighting for paper-collage-3d, warm studio IBL otherwise
  if (isPaperCollage) {
    scene.environmentIntensity = 0.25;
    const amb = new THREE.AmbientLight(0xe8dec8, 1.45);
    scene.add(amb);
    const key = new THREE.DirectionalLight(0xfff5e4, 1.15);
    key.position.set(3.5, 5.5, 4.5);
    scene.add(key);
    const fill = new THREE.DirectionalLight(0xd9d2c5, 0.65);
    fill.position.set(-4.0, 2.0, -2.5);
    scene.add(fill);
  } else {
    const ambient = new THREE.AmbientLight(0xfff4e0, 0.55);
    scene.add(ambient);
    const key = new THREE.DirectionalLight(0xffd28a, 2.1);
    key.position.set(4, 6, 5);
    scene.add(key);
    const rim = new THREE.DirectionalLight(0x60a5fa, 0.95);
    rim.position.set(-4, 2, -3);
    scene.add(rim);
  }

  const pivot = new THREE.Group();
  scene.add(pivot);

  const modelUrl = strProp(props, "modelUrl", "");
  const accentHex = strProp(props, "color", isPaperCollage ? "#D93829" : "#D97706");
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
    if (isPaperCollage) {
      gltf.scene.traverse((obj) => {
        if (obj instanceof THREE.Mesh && obj.material) {
          const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
          for (const m of mats) {
            if (m instanceof THREE.MeshStandardMaterial) {
              m.roughness = Math.max(m.roughness, 0.88);
              m.metalness = Math.min(m.metalness, 0.12);
            }
          }
        }
      });
    }
    pivot.add(gltf.scene);
  } else {
    // Procedural gilded Egyptian stepped pyramid + glowing capstone
    const stoneMat = new THREE.MeshStandardMaterial({
      color: new THREE.Color(isPaperCollage ? "#E8DEC8" : accentHex),
      roughness: isPaperCollage ? 0.94 : 0.42,
      metalness: isPaperCollage ? 0.02 : 0.28,
    });
    const pyrGeo = new THREE.ConeGeometry(1.45, 1.9, 4);
    const pyr = new THREE.Mesh(pyrGeo, stoneMat);
    pyr.position.y = 0.05;
    pyr.rotation.y = Math.PI / 4;
    pivot.add(pyr);

    const capMat = new THREE.MeshStandardMaterial({
      color: isPaperCollage ? 0xd93829 : 0xfde68a,
      emissive: isPaperCollage ? 0x000000 : 0xb45309,
      emissiveIntensity: isPaperCollage ? 0.0 : 0.45,
      roughness: isPaperCollage ? 0.9 : 0.2,
      metalness: isPaperCollage ? 0.05 : 0.85,
    });
    const capGeo = new THREE.ConeGeometry(0.38, 0.5, 4);
    const cap = new THREE.Mesh(capGeo, capMat);
    cap.position.y = 0.78;
    cap.rotation.y = Math.PI / 4;
    pivot.add(cap);

    const ringGeo = new THREE.TorusGeometry(1.85, 0.03, 12, 64);
    const ringMat = new THREE.MeshStandardMaterial({
      color: isPaperCollage ? 0xd49e2a : 0x1e3a5f,
      metalness: isPaperCollage ? 0.08 : 0.6,
      roughness: isPaperCollage ? 0.9 : 0.3,
    });
    const ring = new THREE.Mesh(ringGeo, ringMat);
    ring.rotation.x = Math.PI / 2;
    ring.position.y = -0.9;
    pivot.add(ring);
  }

  const inkOutline = boolProp(props, "inkOutline", isPaperCollage);
  if (inkOutline) {
    const outlineColor = strProp(props, "outlineColor", isPaperCollage ? "#1A1816" : "#2B1810");
    const outlineThreshold = numProp(props, "outlineThreshold", isPaperCollage ? 24 : 28);
    const outlineOpacity = Math.max(0.05, Math.min(1, numProp(props, "outlineOpacity", isPaperCollage ? 0.92 : 0.72)));
    addInkOutlines(pivot, outlineColor, outlineThreshold, outlineOpacity);
  }

  const rotations = numProp(props, "rotations", 1.0);
  const tiltXRad = (numProp(props, "tiltX", 0) * Math.PI) / 180;
  const floatAmp = numProp(props, "floatAmp", isPaperCollage ? 0.06 : 0.14);

  return {
    seekFrame(_frame, timeSec, durationSec) {
      const p = Math.min(1, timeSec / Math.max(0.1, durationSec));
      if (cameraPreset === "push-in") {
        pivot.rotation.y = (p - 0.5) * 0.45 + tiltXRad * 0.1;
        pivot.rotation.x = tiltXRad;
        camera.position.set(0.35 * (1 - p), 0.55 - 0.2 * p, 5.4 - 1.55 * p);
        camera.lookAt(0, 0, 0);
      } else if (cameraPreset === "cutaway-reveal") {
        pivot.rotation.y = (p - 0.35) * Math.PI * 0.65;
        pivot.rotation.x = tiltXRad + 0.18 * (1 - p * 2);
        camera.position.set(Math.sin(p * 1.1 - 0.4) * 0.9, 0.95 - p * 1.15, 4.9);
        camera.lookAt(0, 0, 0);
      } else if (cameraPreset === "orbit") {
        const ang = p * Math.PI * 1.25 - Math.PI * 0.45;
        pivot.rotation.y = ang;
        pivot.rotation.x = tiltXRad + Math.sin(p * Math.PI) * 0.14;
        camera.position.set(0, 0.55 + Math.sin(p * Math.PI) * 0.35, 5.05);
        camera.lookAt(0, 0, 0);
      } else {
        // turntable
        pivot.rotation.y = p * Math.PI * 2 * rotations;
        pivot.rotation.x = tiltXRad;
        camera.position.set(0, 0.55, 5.1);
        camera.lookAt(0, 0, 0);
      }
      pivot.position.y = Math.sin(p * Math.PI * 2) * floatAmp;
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
