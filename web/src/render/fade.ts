// Dithered fade of one level of detail (a tile's LOD, a supertile, the landmarks): while it fades,
// each mesh gets a private copy of its group's material with its own dither window; once settled it
// goes back to the shared material, so a level costs nothing extra on screen.

import type { Mesh, MeshLambertMaterial, Object3D } from "three";
import type { TileGroup } from "../data/formats";
import { fadeMaterial, releaseFade, setFade, tileMaterial } from "./materials";

/** Seconds for a level to dissolve in or out. */
export const FADE_S = 0.6;

export interface FadeMesh {
  mesh: Mesh;
  group: TileGroup;
}

export class Fader {
  /** Opacity on screen, 0…1, and where it is heading. */
  alpha = 0;
  target = 0;
  private fading: MeshLambertMaterial[] | null = null;

  constructor(
    readonly root: Object3D,
    readonly meshes: FadeMesh[],
  ) {
    root.visible = false;
  }

  /** Fully on screen or fully off, and not moving. */
  get settled(): boolean {
    return this.alpha === this.target;
  }

  /** Jump to the target with no fade (e.g. a level that is fogged out anyway). */
  snap(): void {
    this.alpha = this.target;
    this.apply();
  }

  /** Advance the fade by `dt` seconds. `inView`: false hides it without changing its state. */
  step(dt: number, inView = true): void {
    if (this.alpha !== this.target) {
      const d = dt / FADE_S;
      this.alpha =
        this.target > this.alpha
          ? Math.min(this.target, this.alpha + d)
          : Math.max(this.target, this.alpha - d);
      this.apply();
    }
    this.root.visible = inView && this.alpha > 0;
  }

  private apply(): void {
    const a = this.alpha;
    if (a > 0 && a < 1) {
      this.fading ??= this.meshes.map((m) => {
        const mat = fadeMaterial(m.group);
        m.mesh.material = mat;
        return mat;
      });
      const rising = this.target > a;
      for (const m of this.fading) setFade(m, a, rising);
    } else this.release();
    this.root.visible = a > 0;
  }

  private release(): void {
    if (!this.fading) return;
    for (const m of this.meshes) m.mesh.material = tileMaterial(m.group);
    for (const m of this.fading) releaseFade(m);
    this.fading = null;
  }

  /** Give the fade materials back (before the meshes are disposed). */
  dispose(): void {
    this.release();
  }
}
