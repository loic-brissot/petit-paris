// Minimal writers for the docs/formats.md containers, for the synthetic dev build only.
// The reference writers are the Python ones (pipeline/src/petit_paris/formats/); the TS readers
// check whatever we produce here, so a mistake fails loudly in the browser.

type Typed =
  | Float32Array
  | Int16Array
  | Uint32Array
  | Int32Array
  | Uint16Array
  | Uint8Array;

const pad4 = (n: number): number => (n + 3) & ~3;

export function writeBin(
  magic: string,
  header: { u32?: number; i32?: number }[],
  sections: (Typed | string[])[],
  flags = 0,
): Uint8Array {
  const parts: Uint8Array[] = [];
  const head = new DataView(new ArrayBuffer(8 + 4 * header.length));
  for (let k = 0; k < 4; k++) head.setUint8(k, magic.charCodeAt(k));
  head.setUint16(4, 1, true);
  head.setUint16(6, flags, true);
  header.forEach((h, k) => {
    if (h.i32 !== undefined) head.setInt32(8 + 4 * k, h.i32, true);
    else head.setUint32(8 + 4 * k, h.u32 ?? 0, true);
  });
  parts.push(new Uint8Array(head.buffer));
  for (const s of sections) {
    if (Array.isArray(s)) {
      const enc = new TextEncoder();
      const bytes = s.map((x) => enc.encode(x.normalize("NFC")));
      const off = new Uint32Array(s.length + 1);
      bytes.forEach((b, k) => (off[k + 1] = off[k]! + b.length));
      parts.push(new Uint8Array(new Uint32Array([s.length]).buffer));
      parts.push(new Uint8Array(off.buffer));
      const all = new Uint8Array(pad4(off[s.length]!));
      let p = 0;
      for (const b of bytes) {
        all.set(b, p);
        p += b.length;
      }
      parts.push(all);
    } else {
      const b = new Uint8Array(s.buffer, s.byteOffset, s.byteLength);
      const padded = new Uint8Array(pad4(b.length));
      padded.set(b);
      parts.push(padded);
    }
  }
  const total = parts.reduce((n, p) => n + p.length, 0);
  const out = new Uint8Array(total);
  let o = 0;
  for (const p of parts) {
    out.set(p, o);
    o += p.length;
  }
  return out;
}

export function ragged(lengths: number[]): Uint32Array {
  const off = new Uint32Array(lengths.length + 1);
  lengths.forEach((n, k) => (off[k + 1] = off[k]! + n));
  return off;
}

export interface MeshData {
  name: "buildings" | "ground" | "water" | "trees";
  position: number[];
  normal: number[];
  /** RGBA8, rgb linear. */
  color: number[];
  index: number[];
}

/** Plain (unpacked) GLB per docs/formats.md §3. */
export function writeGlb(
  meshes: MeshData[],
  tile: string,
  kind: string,
): Uint8Array {
  const chunks: Uint8Array[] = [];
  let len = 0;
  const views: object[] = [];
  const accessors: object[] = [];
  const add = (b: Uint8Array, target: number): number => {
    const padded = new Uint8Array(pad4(b.length));
    padded.set(b);
    views.push({
      buffer: 0,
      byteOffset: len,
      byteLength: b.length,
      target,
    });
    chunks.push(padded);
    len += padded.length;
    return views.length - 1;
  };
  const gltfMeshes: object[] = [];
  const nodes: object[] = [];
  const materials: object[] = [];
  for (const m of meshes) {
    if (m.index.length === 0) continue;
    const n = m.position.length / 3;
    const pos = new Float32Array(m.position);
    const min = [Infinity, Infinity, Infinity];
    const max = [-Infinity, -Infinity, -Infinity];
    for (let k = 0; k < n; k++)
      for (let c = 0; c < 3; c++) {
        min[c] = Math.min(min[c]!, pos[3 * k + c]!);
        max[c] = Math.max(max[c]!, pos[3 * k + c]!);
      }
    const big = n > 65535;
    const idx = big ? new Uint32Array(m.index) : new Uint16Array(m.index);
    const base = accessors.length;
    accessors.push(
      {
        bufferView: add(new Uint8Array(pos.buffer), 34962),
        componentType: 5126,
        count: n,
        type: "VEC3",
        min,
        max,
      },
      {
        bufferView: add(
          new Uint8Array(new Float32Array(m.normal).buffer),
          34962,
        ),
        componentType: 5126,
        count: n,
        type: "VEC3",
      },
      {
        bufferView: add(new Uint8Array(m.color), 34962),
        componentType: 5121,
        normalized: true,
        count: n,
        type: "VEC4",
      },
      {
        bufferView: add(new Uint8Array(idx.buffer), 34963),
        componentType: big ? 5125 : 5123,
        count: m.index.length,
        type: "SCALAR",
      },
    );
    materials.push({
      name: m.name,
      pbrMetallicRoughness: {
        baseColorFactor: [1, 1, 1, 1],
        metallicFactor: 0,
        roughnessFactor: 1,
      },
    });
    gltfMeshes.push({
      name: m.name,
      primitives: [
        {
          attributes: { POSITION: base, NORMAL: base + 1, COLOR_0: base + 2 },
          indices: base + 3,
          material: materials.length - 1,
          mode: 4,
        },
      ],
    });
    nodes.push({ name: m.name, mesh: gltfMeshes.length - 1 });
  }
  const json = {
    asset: {
      version: "2.0",
      generator: "petit-paris synth (dev)",
      extras: { petitParis: { schema: 1, tile, kind } },
    },
    scene: 0,
    scenes: [{ nodes: nodes.map((_, k) => k) }],
    nodes,
    meshes: gltfMeshes,
    materials,
    accessors,
    bufferViews: views,
    buffers: [{ byteLength: len }],
  };
  const jsonBytes = new TextEncoder().encode(JSON.stringify(json));
  const jsonLen = pad4(jsonBytes.length);
  const total = 12 + 8 + jsonLen + 8 + len;
  const out = new Uint8Array(total);
  const dv = new DataView(out.buffer);
  dv.setUint32(0, 0x46546c67, true);
  dv.setUint32(4, 2, true);
  dv.setUint32(8, total, true);
  dv.setUint32(12, jsonLen, true);
  dv.setUint32(16, 0x4e4f534a, true);
  out.fill(0x20, 20, 20 + jsonLen);
  out.set(jsonBytes, 20);
  dv.setUint32(20 + jsonLen, len, true);
  dv.setUint32(24 + jsonLen, 0x004e4942, true);
  let o = 28 + jsonLen;
  for (const c of chunks) {
    out.set(c, o);
    o += c.length;
  }
  return out;
}
