// Tile pictures: the equipment's own 3D model (the same meshes the viewer draws), seen from a
// corner and fitted to the frame. Drawn once per revision in a hidden canvas, one at a time, and
// kept in the browser so the grid opens at once the next time.
import * as THREE from "three";
import { toCreasedNormals } from "three/addons/utils/BufferGeometryUtils.js";

const STORE_KEY = "ga2model.thumb."; // + TAG -> { stamp, url }
const SIZE_PX = 440;
const VIEW_FROM = new THREE.Vector3(1, -1.5, 0.55).normalize(); // front-right corner, a little above
const MARGIN = 1.06;
const CREASE_ANGLE = Math.PI / 6; // smooth a cylinder's side, keep the edge of its caps
// By kind of part (the IFC object type), in the TR palette: blue steel body, lime connections.
const COLOURS = { SHELL: 0x6fa0cf, HEAD: 0x8fd3de, MACHINE: 0x2fb3c2, NOZZLE: 0x9ec60d, SUPPORT: 0x47607c };
const PICTURE_VERSION = 3; // raise it when the look changes, so kept pictures are drawn again

let renderer = null; // one for every picture: browsers allow only a few 3D canvases
let turn = Promise.resolve();
const asked = new Map(); // stamp -> promise of its picture

const stampOf = (card) => `${PICTURE_VERSION}|${card.tag}|${card.revisions.at(-1)}|${card.updated}`;

function draw(meshes) {
  renderer ??= new THREE.WebGLRenderer({ antialias: true, alpha: true, preserveDrawingBuffer: true });
  renderer.setSize(SIZE_PX, SIZE_PX, false);
  const scene = new THREE.Scene();
  scene.add(new THREE.HemisphereLight(0xffffff, 0x8899aa, 2.6));
  const sun = new THREE.DirectionalLight(0xffffff, 2.2);
  sun.position.set(8000, -12000, 20000);
  scene.add(sun);
  const box = new THREE.Box3();
  for (const mesh of meshes) {
    const geometry = new THREE.BufferGeometry();
    geometry.setAttribute("position", new THREE.Float32BufferAttribute(mesh.verts, 3));
    geometry.setIndex(mesh.faces);
    const material = new THREE.MeshStandardMaterial({ color: COLOURS[mesh.object_type] ?? COLOURS.SHELL, metalness: 0.1, roughness: 0.6, side: THREE.DoubleSide });
    const part = new THREE.Mesh(toCreasedNormals(geometry, CREASE_ANGLE), material);
    scene.add(part);
    box.expandByObject(part);
  }
  const centre = box.getCenter(new THREE.Vector3());
  const radius = box.getSize(new THREE.Vector3()).length() / 2;
  const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, radius / 100, radius * 4);
  camera.up.set(0, 0, 1);
  camera.position.copy(centre).addScaledVector(VIEW_FROM, radius * 2);
  camera.lookAt(centre);
  camera.updateMatrixWorld();
  // Fit the frame to the model as seen from here: the widest of its box's corners on screen.
  let half = 0;
  for (const x of [box.min.x, box.max.x]) {
    for (const y of [box.min.y, box.max.y]) {
      for (const z of [box.min.z, box.max.z]) {
        const seen = new THREE.Vector3(x, y, z).applyMatrix4(camera.matrixWorldInverse);
        half = Math.max(half, Math.abs(seen.x), Math.abs(seen.y));
      }
    }
  }
  camera.left = camera.bottom = -half * MARGIN;
  camera.right = camera.top = half * MARGIN;
  camera.updateProjectionMatrix();
  renderer.render(scene, camera);
  const url = renderer.domElement.toDataURL("image/webp", 0.9);
  scene.traverse((part) => {
    part.geometry?.dispose();
    part.material?.dispose();
  });
  return url;
}

// The picture already kept for this revision of the equipment, if any.
export function keptPicture(card) {
  try {
    const kept = JSON.parse(localStorage.getItem(STORE_KEY + card.tag));
    return kept?.stamp === stampOf(card) ? kept.url : null;
  } catch {
    return null;
  }
}

// Draw the picture of an equipment's latest revision. Null when it has no 3D yet or cannot be drawn.
export function picture(card) {
  const stamp = stampOf(card);
  if (!asked.has(stamp)) {
    const mine = turn.then(async () => {
      const response = await fetch(`/api/${encodeURIComponent(card.tag)}/${encodeURIComponent(card.revisions.at(-1))}/meshes`);
      const meshes = response.ok ? await response.json() : [];
      if (!meshes.length) return null;
      const url = draw(meshes);
      try {
        localStorage.setItem(STORE_KEY + card.tag, JSON.stringify({ stamp, url }));
      } catch {
        // The browser's store is full: the picture is drawn again on the next visit.
      }
      return url;
    }).catch(() => null);
    asked.set(stamp, mine);
    turn = mine;
  }
  return asked.get(stamp);
}
