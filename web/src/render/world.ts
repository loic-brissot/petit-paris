// Renderer, scene, lights and the frame loop shared by every layer.

import {
  Color,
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
import { CameraRig } from "./camera";
import { GROUND, SKY } from "./palette";
import { SETTINGS, type Tier, type TierSettings } from "./quality";

export class World {
  readonly renderer: WebGLRenderer;
  readonly scene = new Scene();
  readonly rig: CameraRig;
  readonly hemi = new HemisphereLight("#fff6e8", "#b8a99a", 1.5);
  readonly sun = new DirectionalLight("#ffe6c4", 2.2);
  readonly underlay: Mesh;
  tier: Tier = "medium";
  settings: TierSettings = SETTINGS.medium;
  /** Called with (dt seconds, now ms) before rendering. */
  readonly onFrame = new Set<(dt: number, now: number) => void>();
  /** Replaces the default `renderer.render` (post-FX). */
  renderFn: (() => void) | null = null;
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
      new PlaneGeometry(40000, 40000)
        .rotateX(-Math.PI / 2)
        .translate(0, -2.5, 0),
      new MeshLambertMaterial({ color: GROUND.street }),
    );
    this.underlay.name = "underlay";
    this.underlay.receiveShadow = true;
    this.scene.add(this.underlay);
    window.addEventListener("resize", () => this.resize());
    this.resize();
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
      for (const fn of this.onFrame) fn(dt, now);
      this.renderer.info.reset();
      if (this.renderFn) this.renderFn();
      else this.renderer.render(this.scene, this.rig.camera);
    });
  }
}
