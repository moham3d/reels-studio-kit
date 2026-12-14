import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import { numProp, strProp, type OverlayController, type OverlayInitOptions } from "./types.js";

/**
 * 4. three-artifact-spin: Rotating 3D glTF artifact (or procedural gilded pyramid/obelisk
 * when no `modelUrl` is supplied) rendered with transparent RGBA alpha.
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
  container.appendChild(renderer.domElement);

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(42, width / height, 0.1, 100);
  camera.position.set(0, 1.35, 5.2);
  camera.lookAt(0, 0.2, 0);

  // Warm parchment studio lighting
  const ambient = new THREE.AmbientLight(0xfff4e0, 1.15);
  scene.add(ambient);
  const key = new THREE.DirectionalLight(0xffd28a, 2.2);
  key.position.set(4, 6, 5);
  scene.add(key);
  const rim = new THREE.DirectionalLight(0x38bdf8, 1.1);
  rim.position.set(-4, 2, -3);
  scene.add(rim);

  const pivot = new THREE.Group();
  scene.add(pivot);

  const modelUrl = strProp(props, "modelUrl", "");
  const accentHex = strProp(props, "color", "#D97706");

  if (modelUrl) {
    const loader = new GLTFLoader();
    const gltf = await loader.loadAsync(modelUrl);
    const box = new THREE.Box3().setFromObject(gltf.scene);
    const size = box.getSize(new THREE.Vector3());
    const maxDim = Math.max(size.x, size.y, size.z) || 1;
    const scale = 2.4 / maxDim;
    gltf.scene.scale.setScalar(scale);
    const center = box.getCenter(new THREE.Vector3());
    gltf.scene.position.sub(center.multiplyScalar(scale));
    pivot.add(gltf.scene);
  } else {
    // Procedural gilded Egyptian stepped pyramid + glowing capstone
    const stoneMat = new THREE.MeshStandardMaterial({
      color: new THREE.Color(accentHex),
      roughness: 0.42,
      metalness: 0.28,
    });
    const pyrGeo = new THREE.ConeGeometry(1.45, 1.9, 4);
    const pyr = new THREE.Mesh(pyrGeo, stoneMat);
    pyr.position.y = 0.05;
    pyr.rotation.y = Math.PI / 4;
    pivot.add(pyr);

    const capMat = new THREE.MeshStandardMaterial({
      color: 0xfde68a,
      emissive: 0xb45309,
      emissiveIntensity: 0.45,
      roughness: 0.2,
      metalness: 0.85,
    });
    const capGeo = new THREE.ConeGeometry(0.38, 0.5, 4);
    const cap = new THREE.Mesh(capGeo, capMat);
    cap.position.y = 0.78;
    cap.rotation.y = Math.PI / 4;
    pivot.add(cap);

    const ringGeo = new THREE.TorusGeometry(1.85, 0.03, 12, 64);
    const ringMat = new THREE.MeshStandardMaterial({
      color: 0x1e3a5f,
      metalness: 0.6,
      roughness: 0.3,
    });
    const ring = new THREE.Mesh(ringGeo, ringMat);
    ring.rotation.x = Math.PI / 2;
    ring.position.y = -0.9;
    pivot.add(ring);
  }

  const rotations = numProp(props, "rotations", 1.0);

  return {
    seekFrame(_frame, timeSec, durationSec) {
      const p = Math.min(1, timeSec / Math.max(0.1, durationSec));
      pivot.rotation.y = p * Math.PI * 2 * rotations;
      pivot.position.y = Math.sin(p * Math.PI * 2) * 0.14;
      renderer.render(scene, camera);
    },
    destroy() {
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
