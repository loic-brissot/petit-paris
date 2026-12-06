// M0 placeholder scene: a toy island of pastel blocks by a river, to prove the stack end to end.
import * as THREE from "three";
import { pickLang, t } from "./i18n";
import { hashSeed, mulberry32 } from "./rng";

const lang = pickLang(navigator.languages);
document.documentElement.lang = lang;
document.getElementById("tagline")!.textContent = t(lang, "tagline");

const canvas = document.getElementById("scene") as HTMLCanvasElement;
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true });
renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
renderer.shadowMap.enabled = true;

const scene = new THREE.Scene();
scene.background = new THREE.Color("#f6efe4");
scene.fog = new THREE.Fog("#f6efe4", 900, 1600);

const camera = new THREE.PerspectiveCamera(30, 1, 10, 4000);

scene.add(new THREE.HemisphereLight("#fff6e8", "#b8a99a", 1.4));
const sun = new THREE.DirectionalLight("#ffe2b8", 2.2);
sun.position.set(-300, 500, 200);
sun.castShadow = true;
sun.shadow.mapSize.set(2048, 2048);
Object.assign(sun.shadow.camera, {
  left: -500,
  right: 500,
  top: 500,
  bottom: -500,
});
scene.add(sun);

const ground = new THREE.Mesh(
  new THREE.CircleGeometry(520, 64),
  new THREE.MeshStandardMaterial({ color: "#e9dcc7", roughness: 1 }),
);
ground.rotation.x = -Math.PI / 2;
ground.receiveShadow = true;
scene.add(ground);

// A lazy Seine-like ribbon.
const river = new THREE.Mesh(
  new THREE.TubeGeometry(
    new THREE.CatmullRomCurve3(
      [-560, -120, -260, 40, 0, 60, 260, -40, 560].map(
        (z, i, a) =>
          new THREE.Vector3(-520 + (1040 * i) / (a.length - 1), 0, z / 3),
      ),
    ),
    128,
    26,
    8,
  ),
  new THREE.MeshStandardMaterial({ color: "#8fc1cf", roughness: 0.4 }),
);
river.scale.y = 0.02;
scene.add(river);

// Deterministic blocks: everyone gets the same toy city.
const rng = mulberry32(hashSeed("petit-paris:m0"));
const palette = [
  "#f2c6b4",
  "#f7e1b5",
  "#cfe3c8",
  "#c9d6ef",
  "#e8c9e4",
  "#fbf3e4",
].map((c) => new THREE.Color(c));
const box = new THREE.BoxGeometry(1, 1, 1).translate(0, 0.5, 0);
const blocks = new THREE.InstancedMesh(
  box,
  new THREE.MeshStandardMaterial({ roughness: 0.85 }),
  900,
);
blocks.castShadow = blocks.receiveShadow = true;
const m = new THREE.Matrix4();
let n = 0;
for (let gx = -12; gx <= 12; gx++) {
  for (let gz = -12; gz <= 12; gz++) {
    const x = gx * 36 + (rng() - 0.5) * 6;
    const z = gz * 36 + (rng() - 0.5) * 6;
    if (Math.hypot(x, z) > 470 || Math.abs(z - Math.sin(x / 140) * 30) < 45)
      continue;
    const h = 14 + rng() * 22;
    m.compose(
      new THREE.Vector3(x, 0, z),
      new THREE.Quaternion(),
      new THREE.Vector3(24 + rng() * 6, h, 24 + rng() * 6),
    );
    blocks.setMatrixAt(n, m);
    blocks.setColorAt(n, palette[Math.floor(rng() * palette.length)]!);
    n++;
  }
}
blocks.count = n;
scene.add(blocks);

function resize(): void {
  const { clientWidth: w, clientHeight: h } = canvas;
  renderer.setSize(w, h, false);
  camera.aspect = w / h;
  camera.updateProjectionMatrix();
}
window.addEventListener("resize", resize);
resize();

renderer.setAnimationLoop((ms) => {
  const a = ms * 0.00005;
  camera.position.set(Math.cos(a) * 1100, 650, Math.sin(a) * 1100);
  camera.lookAt(0, 0, 0);
  renderer.render(scene, camera);
});
