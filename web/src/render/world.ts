// Renderer, scene, lights and the frame loop shared by every layer.

import {
  Color,
  Vector3,
  DirectionalLight,
  Fog,
  HemisphereLight,
  Mesh,
  MeshLambertMaterial,
  PCFShadowMap,
  PlaneGeometry,
  Scene,
  SRGBColorSpace,
  WebGLRenderer,
} from "three";
import { DEFAULT_WATER_Z } from "../data/formats";
import { CameraRig } from "./camera";
import { shared } from "./materials";
import { PostFX } from "./postfx";
import { GROUND, SKY } from "./palette";
import { SETTINGS, type Tier, type TierSettings } from "./quality";

/** Metres between the water surface and the underlay plane. */
const UNDERLAY_DEPTH = 4;

export class World {
  readonly renderer: WebGLRenderer;
  readonly scene = new Scene();
  readonly rig: CameraRig;
  readonly hemi = new HemisphereLight("#fff4e2", "#b9b3c4", 1.6);
  readonly sun = new DirectionalLight("#ffe4bd", 2.1);
  readonly underlay: Mesh;
  tier: Tier = "medium";
  settings: TierSettings = SETTINGS.medium;
  /** Called with (dt seconds, now ms) before rendering. */
  readonly onFrame = new Set<(dt: number, now: number) => void>();
  /** Replaces the default `renderer.render` (post-FX). */
  renderFn: (() => void) | null = null;
  postfx: PostFX | null = null;
  /** Sun direction (towards the sun), unit; C7 drives it from the real sun. */
  readonly sunDir = new Vector3(-0.45, 0.75, 0.35).normalize();
  private tmp = new Vector3();
  private onResize = new Set<(w: number, h: number) => void>();

  constructor(readonly canvas: HTMLCanvasElement) {
    this.renderer = new WebGLRenderer({
      canvas,
      antialias: true,
      powerPreference: "high-performance",
      stencil: false,
    });
    this.renderer.outputColorSpace = SRGBColorSpace;
    this.renderer.shadowMap.type = PCFShadowMap;
    this.renderer.info.autoReset = false;
    this.rig = new CameraRig(canvas);
    this.scene.background = new Color(SKY.day);
    this.scene.fog = new Fog(SKY.day, 3000, 9000);
    this.scene.add(this.hemi, this.sun, this.sun.target);
    this.sun.position.set(-600, 1000, 400);
    // Paper under and around the tiles, so the map never ends in a void.
    this.underlay = new Mesh(
      new PlaneGeometry(400000, 400000).rotateX(-Math.PI / 2),
      new MeshLambertMaterial({ color: GROUND.street }),
    );
    this.underlay.name = "underlay";
    this.setWaterZ(DEFAULT_WATER_Z);
    this.underlay.receiveShadow = true;
    this.scene.add(this.underlay);
    window.addEventListener("resize", () => this.resize());
    this.resize();
  }

  /** Keep the paper well below the river bed, or it hides the water. */
  setWaterZ(waterZ: number): void {
    this.underlay.position.y = waterZ - UNDERLAY_DEPTH;
  }

  setTier(tier: Tier): void {
    this.tier = tier;
    this.settings = SETTINGS[tier];
    this.renderer.shadowMap.enabled = this.settings.shadows;
    this.sun.castShadow = this.settings.shadows;
    if (this.settings.shadows)
      this.sun.shadow.mapSize.set(
        this.settings.shadowSize,
        this.settings.shadowSize,
      );
    this.sun.shadow.map?.dispose();
    this.sun.shadow.map = null;
    this.sun.shadow.bias = -0.0008;
    this.sun.shadow.normalBias = 0.6;
    if (this.settings.postfx) {
      this.postfx ??= new PostFX(this.renderer, this.settings.msaa);
      this.postfx.setSamples(this.settings.msaa);
    } else {
      this.postfx?.dispose();
      this.postfx = null;
    }
    this.resize();
  }

  addResize(fn: (w: number, h: number) => void): void {
    this.onResize.add(fn);
  }

  resize(): void {
    const w = this.canvas.clientWidth;
    const h = this.canvas.clientHeight;
    this.renderer.setPixelRatio(
      Math.min(window.devicePixelRatio || 1, this.settings.dprMax),
    );
    this.renderer.setSize(w, h, false);
    this.rig.setAspect(w / Math.max(h, 1));
    for (const fn of this.onResize) fn(w, h);
  }

  start(): void {
    let last = performance.now();
    this.renderer.setAnimationLoop((now) => {
      const dt = Math.min(0.25, (now - last) / 1000);
      last = now;
      this.rig.update(dt);
      const fog = this.scene.fog as Fog;
      const d = this.rig.distance();
      fog.near = d * 1.6;
      fog.far = d * 4.5;
      shared.uTime.value = now / 1000;
      this.placeSun();
      for (const fn of this.onFrame) fn(dt, now);
      this.renderer.info.reset();
      if (this.renderFn) this.renderFn();
      else if (this.postfx)
        this.postfx.render(this.scene, this.rig.camera, fog, this.focusY());
      else this.renderer.render(this.scene, this.rig.camera);
    });
  }

  /** Keep the sun (and its shadow frustum) centred on the view target. */
  private placeSun(): void {
    const t = this.rig.target;
    const r = Math.max(400, this.rig.width * 0.8);
    this.sun.target.position.copy(t);
    this.sun.position.copy(t).addScaledVector(this.sunDir, 2500);
    this.sun.target.updateMatrixWorld();
    if (this.sun.castShadow) {
      const c = this.sun.shadow.camera;
      c.left = -r;
      c.right = r;
      c.top = r;
      c.bottom = -r;
      c.near = 100;
      c.far = 5000;
      c.updateProjectionMatrix();
    }
  }

  /** Screen-space y (0 bottom, 1 top) of the view target, for the tilt-shift focus band. */
  private focusY(): number {
    this.tmp.copy(this.rig.target).project(this.rig.camera);
    return Math.min(0.8, Math.max(0.2, this.tmp.y * 0.5 + 0.5));
  }
}
