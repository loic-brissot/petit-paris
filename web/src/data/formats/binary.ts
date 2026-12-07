// Shared `.bin` container (docs/formats.md §1.5). Mirrors pipeline/src/petit_paris/formats/_binary.py.
// Arrays are zero-copy typed-array views on the input buffer.

export class FormatError extends Error {
  override name = "FormatError";
}

export const NONE_U8 = 0xff;
export const NONE_U16 = 0xffff;
export const NONE_U32 = 0xffffffff;
export const BIN_VERSION = 1;

export type BinInput = ArrayBuffer | Uint8Array;

const LITTLE_ENDIAN = new Uint8Array(new Uint32Array([1]).buffer)[0] === 1;
const pad4 = (n: number): number => (n + 3) & ~3;
const utf8 = new TextDecoder("utf-8", { fatal: true });

export class BinReader {
  private readonly buffer: ArrayBufferLike;
  private readonly base: number;
  private readonly length: number;
  private readonly view: DataView;
  private pos: number;
  /** Header flag bits; only `knownFlags` may be set. */
  readonly flags: number;

  constructor(input: BinInput, magic: string, nFields: number, knownFlags = 0) {
    if (!LITTLE_ENDIAN)
      throw new FormatError("big-endian hosts are not supported");
    let bytes = input instanceof Uint8Array ? input : new Uint8Array(input);
    if (bytes.byteOffset % 4 !== 0) bytes = bytes.slice(); // realign once
    this.buffer = bytes.buffer;
    this.base = bytes.byteOffset;
    this.length = bytes.byteLength;
    this.view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
    const headerLength = 8 + 4 * nFields;
    if (this.length < headerLength) throw new FormatError("truncated header");
    const got = String.fromCharCode(...bytes.subarray(0, 4));
    if (got !== magic)
      throw new FormatError(`bad magic ${got}, expected ${magic}`);
    const version = this.view.getUint16(4, true);
    if (version !== BIN_VERSION)
      throw new FormatError(`unsupported version ${version}`);
    const flags = this.view.getUint16(6, true);
    if (flags & ~knownFlags)
      throw new FormatError(`unsupported flags ${flags}`);
    this.flags = flags;
    this.pos = headerLength;
  }

  /** Header field `index` (0 = offset 8). */
  u32(index: number): number {
    return this.view.getUint32(8 + 4 * index, true);
  }

  i32(index: number): number {
    return this.view.getInt32(8 + 4 * index, true);
  }

  u8Array(n: number): Uint8Array {
    return new Uint8Array(this.buffer, this.take(n), n);
  }

  i16Array(n: number): Int16Array {
    return new Int16Array(this.buffer, this.take(2 * n), n);
  }

  u16Array(n: number): Uint16Array {
    return new Uint16Array(this.buffer, this.take(2 * n), n);
  }

  u32Array(n: number): Uint32Array {
    return new Uint32Array(this.buffer, this.take(4 * n), n);
  }

  i32Array(n: number): Int32Array {
    return new Int32Array(this.buffer, this.take(4 * n), n);
  }

  f32Array(n: number): Float32Array {
    return new Float32Array(this.buffer, this.take(4 * n), n);
  }

  /** Ragged offsets `u32[n + 1]`, checked against the flat length. */
  offsets(n: number, total: number): Uint32Array {
    const off = this.u32Array(n + 1);
    if (off[0] !== 0 || off[n] !== total)
      throw new FormatError("bad ragged offsets");
    for (let k = 0; k < n; k++) {
      if (off[k]! > off[k + 1]!) throw new FormatError("bad ragged offsets");
    }
    return off;
  }

  strings(): string[] {
    this.need(4);
    const n = this.view.getUint32(this.pos, true);
    this.pos += 4;
    const off = this.u32Array(n + 1);
    if (off[0] !== 0) throw new FormatError("bad string offsets");
    const size = off[n]!;
    const start = this.take(size);
    const bytes = new Uint8Array(this.buffer, start, size);
    const out: string[] = [];
    for (let k = 0; k < n; k++) {
      if (off[k]! > off[k + 1]!) throw new FormatError("bad string offsets");
      out.push(utf8.decode(bytes.subarray(off[k], off[k + 1])));
    }
    return out;
  }

  /** The file must end exactly after the last section. */
  end(): void {
    if (this.pos !== this.length) {
      throw new FormatError(`file length ${this.length}, expected ${this.pos}`);
    }
  }

  /** Reserve `nbytes` at the cursor; returns the absolute byte offset in the buffer. */
  private take(nbytes: number): number {
    this.need(nbytes);
    const at = this.base + this.pos;
    this.pos += pad4(nbytes);
    return at;
  }

  private need(nbytes: number): void {
    if (this.pos + nbytes > this.length)
      throw new FormatError("truncated section");
  }
}
