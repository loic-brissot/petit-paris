// Post-FX for medium/high tiers: thin ink outlines from depth edges, then a two-pass tilt-shift blur
// (sharp band around the view target, blurred towards the top and bottom of the screen).
//
// Scene → RT (colour + depth, optional MSAA) → pass A: outlines + horizontal blur → RT A
// → pass B: vertical blur → screen (sRGB output).

import {
  Color,
  DepthTexture,
  HalfFloatType,
  Mesh,
  OrthographicCamera,
  PlaneGeometry,
  type PerspectiveCamera,
  type Scene,
  ShaderMaterial,
  Vector2,
  type WebGLRenderer,
  WebGLRenderTarget,
} from "three";
import { INK } from "./palette";

const VERT = /* glsl */ `
varying vec2 vUv;
void main() { vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }`;

// 9-tap gaussian along `dir`, radius scaled by the tilt-shift mask.
const BLUR = /* glsl */ `
uniform vec2 uTexel;
uniform float uFocus, uBand, uAmount;
float tiltMask(vec2 uv) {
  float d = abs(uv.y - uFocus);
  return smoothstep(uBand, uBand + 0.35, d);
}
vec4 blur(sampler2D tex, vec2 uv, vec2 dir) {
  float r = tiltMask(uv) * uAmount;
  if (r < 0.05) return texture2D(tex, uv);
  vec2 s = dir * uTexel * r;
  vec4 c = texture2D(tex, uv) * 0.2270;
  c += (texture2D(tex, uv + s * 1.3846) + texture2D(tex, uv - s * 1.3846)) * 0.3162;
  c += (texture2D(tex, uv + s * 3.2308) + texture2D(tex, uv - s * 3.2308)) * 0.0703;
  return c;
}`;

const PASS_A = /* glsl */ `
varying vec2 vUv;
uniform sampler2D tColor, tDepth;
uniform float uNear, uFar, uInk, uFogNear, uFogFar;
uniform vec3 uInkColor;
${BLUR}
float lin(float z) {
  float n = z * 2.0 - 1.0;
  return 2.0 * uNear * uFar / (uFar + uNear - n * (uFar - uNear));
}
float depthAt(vec2 uv) { return lin(texture2D(tDepth, uv).x); }
void main() {
  vec4 c = blur(tColor, vUv, vec2(1.0, 0.0));
  float d = depthAt(vUv);
  // Relative depth discontinuity with the 4 neighbours → ink line.
  float dx = max(abs(depthAt(vUv + vec2(uTexel.x, 0.0)) - d), abs(depthAt(vUv - vec2(uTexel.x, 0.0)) - d));
  float dy = max(abs(depthAt(vUv + vec2(0.0, uTexel.y)) - d), abs(depthAt(vUv - vec2(0.0, uTexel.y)) - d));
  float edge = smoothstep(0.012, 0.035, max(dx, dy) / d);
  float fade = 1.0 - smoothstep(uFogNear, uFogFar, d);
  c.rgb = mix(c.rgb, uInkColor, edge * uInk * fade);
  gl_FragColor = c;
}`;

const PASS_B = /* glsl */ `
varying vec2 vUv;
uniform sampler2D tColor;
${BLUR}
void main() {
  gl_FragColor = blur(tColor, vUv, vec2(0.0, 1.0));
  #include <colorspace_fragment>
}`;

export class PostFX {
  enabled = true;
  private rt: WebGLRenderTarget;
  private rtA: WebGLRenderTarget;
  private quad: Mesh;
  private ortho = new OrthographicCamera(-1, 1, 1, -1, 0, 1);
  private a: ShaderMaterial;
  private b: ShaderMaterial;
  private size = new Vector2();
  /** Tilt-shift strength in texels (0 = off) and sharp band half-height (fraction of screen). */
  amount = 3.2;
  band = 0.2;
  ink = 0.55;

  constructor(
    private readonly renderer: WebGLRenderer,
    samples: number,
  ) {
    this.rt = new WebGLRenderTarget(1, 1, {
      type: HalfFloatType,
      samples,
      depthTexture: new DepthTexture(1, 1),
    });
    this.rtA = new WebGLRenderTarget(1, 1, {
      type: HalfFloatType,
      depthBuffer: false,
    });
    const common = {
      uTexel: { value: new Vector2() },
      uFocus: { value: 0.5 },
      uBand: { value: this.band },
      uAmount: { value: this.amount },
    };
    this.a = new ShaderMaterial({
      vertexShader: VERT,
      fragmentShader: PASS_A,
      depthTest: false,
      depthWrite: false,
      uniforms: {
        ...common,
        tColor: { value: this.rt.texture },
        tDepth: { value: this.rt.depthTexture },
        uNear: { value: 1 },
        uFar: { value: 1000 },
        uInk: { value: this.ink },
        uInkColor: { value: new Color(INK) },
        uFogNear: { value: 1000 },
        uFogFar: { value: 4000 },
      },
    });
    this.b = new ShaderMaterial({
      vertexShader: VERT,
      fragmentShader: PASS_B,
      depthTest: false,
      depthWrite: false,
      uniforms: { ...common, tColor: { value: this.rtA.texture } },
    });
    // Share the same uniform objects between both passes.
    this.b.uniforms.uTexel = this.a.uniforms.uTexel!;
    this.b.uniforms.uFocus = this.a.uniforms.uFocus!;
    this.b.uniforms.uBand = this.a.uniforms.uBand!;
    this.b.uniforms.uAmount = this.a.uniforms.uAmount!;
    this.quad = new Mesh(new PlaneGeometry(2, 2), this.a);
    this.quad.frustumCulled = false;
  }

  setSamples(samples: number): void {
    this.rt.samples = samples;
    this.rt.dispose();
  }

  setSize(w: number, h: number): void {
    this.rt.setSize(w, h);
    this.rtA.setSize(w, h);
    (this.a.uniforms.uTexel!.value as Vector2).set(1 / w, 1 / h);
  }

  /** Render the scene with outlines and tilt-shift. `focusY` is the target's screen y (0 bottom). */
  render(
    scene: Scene,
    camera: PerspectiveCamera,
    fog: { near: number; far: number },
    focusY = 0.5,
  ): void {
    const r = this.renderer;
    r.getDrawingBufferSize(this.size);
    if (this.size.x !== this.rt.width || this.size.y !== this.rt.height)
      this.setSize(this.size.x, this.size.y);
    const u = this.a.uniforms;
    u.uNear!.value = camera.near;
    u.uFar!.value = camera.far;
    u.uFogNear!.value = fog.near;
    u.uFogFar!.value = fog.far;
    u.uFocus!.value = focusY;
    u.uBand!.value = this.band;
    u.uInk!.value = this.ink;
    // Blur scales with DPR so it looks the same on every screen.
    const aspect = this.size.x / Math.max(1, this.size.y);
    // Portrait screens see more depth top to bottom: blur less.
    u.uAmount!.value =
      this.amount * r.getPixelRatio() * Math.min(1, 0.4 + aspect * 0.6);
    r.setRenderTarget(this.rt);
    r.render(scene, camera);
    this.quad.material = this.a;
    r.setRenderTarget(this.rtA);
    r.render(this.quad, this.ortho);
    this.quad.material = this.b;
    r.setRenderTarget(null);
    r.render(this.quad, this.ortho);
  }

  dispose(): void {
    this.rt.dispose();
    this.rtA.dispose();
  }
}
