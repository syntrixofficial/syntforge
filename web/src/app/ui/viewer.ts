import { ChangeDetectionStrategy, Component, DestroyRef, ElementRef, afterNextRender, effect, inject, input, signal, viewChild } from '@angular/core';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { STLLoader } from 'three/examples/jsm/loaders/STLLoader.js';
import { Api } from '../api';
import { EXAMPLE, Revision } from '../models';

const CASE_COLOR = { fdm: 0x47606f, sla: 0x8c979d, mjf: 0x3b3f42 } as const;

/** The assembled device: printed base and lid around the real board, with an exploded view. */
@Component({
  selector: 'app-viewer',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="stage" #stage>
      @if (picture(); as src) { <img class="still" [src]="src" alt="The case with its lid lifted and the board inside" /> }
      @if (message(); as m) { <p class="message" [class.low]="picture()" role="status">{{ m }}</p> }
    </div>
    @if (!picture()) {
    <div class="bar">
      <label class="slide">Open the case
        <input type="range" min="0" max="100" [value]="open() * 100" (input)="open.set(+$any($event.target).value / 100)" />
      </label>
      <label class="check"><input type="checkbox" [checked]="showLid()" (change)="showLid.set($any($event.target).checked)" /> Lid</label>
      <label class="check"><input type="checkbox" [checked]="showBoard()" (change)="showBoard.set($any($event.target).checked)" /> Board</label>
      <label class="check"><input type="checkbox" [checked]="showBase()" (change)="showBase.set($any($event.target).checked)" /> Base</label>
      <button type="button" class="quiet" (click)="frame()">Reset view</button>
    </div>
    }
  `,
  styles: `
    :host { display: grid; grid-template-rows: minmax(0, 1fr) auto; min-height: 480px; height: 100%; }
    .stage { position: relative; min-height: 0; overflow: hidden; touch-action: none; background: linear-gradient(#fbfaff, #e0dbf7); }
    .message { position: absolute; inset: 0; display: grid; place-content: center; margin: 0; color: var(--muted); max-width: none; text-align: center; padding: 20px; }
    .still { display: block; width: 100%; height: 100%; object-fit: contain; } .message.low { inset: auto 0 0; padding: 12px; }
    .bar { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 20px; padding: 9px 16px; border-top: 1px solid var(--line); }
    .slide { display: flex; align-items: center; gap: 12px; flex: 1 1 260px; white-space: nowrap; }
    .slide input { accent-color: var(--accent); padding: 0; border: 0; min-height: 24px; }
  `,
})
export class Viewer {
  readonly revision = input.required<Revision>();
  protected readonly message = signal('Loading the model');
  protected readonly picture = signal('');
  protected readonly open = signal(0.45);
  protected readonly showLid = signal(true);
  protected readonly showBoard = signal(true);
  protected readonly showBase = signal(true);
  private readonly stage = viewChild.required<ElementRef<HTMLDivElement>>('stage');
  private readonly api = inject(Api);
  private readonly destroy = inject(DestroyRef);

  private renderer?: THREE.WebGLRenderer;
  private readonly scene = new THREE.Scene();
  private readonly camera = new THREE.PerspectiveCamera(32, 1, 1, 3000);
  private controls?: OrbitControls;
  private readonly lid = new THREE.Group();
  private readonly base = new THREE.Group();
  private readonly board = new THREE.Group();
  private height = 20;
  private radius = 100;

  constructor() {
    afterNextRender(() => void this.start());
    effect(() => {
      const open = this.open();
      this.lid.position.y = open * this.height * 2.6;
      this.board.position.y = open * this.height * 1.15;
      this.lid.visible = this.showLid();
      this.board.visible = this.showBoard();
      this.base.visible = this.showBase();
      this.draw();
    });
  }

  private readonly draw = (): void => this.renderer?.render(this.scene, this.camera);

  private async start(): Promise<void> {
    const host = this.stage().nativeElement;
    try {
      this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    } catch {
      const id = this.revision().id;
      if (id.startsWith(EXAMPLE)) this.picture.set(this.api.picture(id));
      this.message.set(this.picture() ? 'This browser cannot turn the model in 3D, so this is a picture of it.' : 'This browser cannot show 3D. The STL and STEP files are in the Files tab.');
      return;
    }
    const r = this.renderer;
    r.setPixelRatio(Math.min(devicePixelRatio, 2));
    r.toneMapping = THREE.ACESFilmicToneMapping;
    host.append(r.domElement);
    r.domElement.setAttribute('role', 'img');
    r.domElement.setAttribute('aria-label', '3D model of the case and board. Drag to turn it, scroll to zoom.');
    const pmrem = new THREE.PMREMGenerator(r);
    this.scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
    this.scene.environmentIntensity = 0.75;
    const sun = new THREE.DirectionalLight(0xffffff, 1.6);
    sun.position.set(-120, 220, 160);
    this.scene.add(sun, this.base, this.board, this.lid);
    this.controls = new OrbitControls(this.camera, r.domElement);
    this.controls.addEventListener('change', this.draw);
    const resize = new ResizeObserver(() => {
      const { clientWidth: w, clientHeight: h } = host;
      if (!w || !h) return;
      r.setSize(w, h);
      this.camera.aspect = w / h;
      this.camera.updateProjectionMatrix();
      this.draw();
    });
    resize.observe(host);
    this.destroy.onDestroy(() => {
      resize.disconnect();
      this.controls?.dispose();
      pmrem.dispose();
      this.scene.traverse((o) => {
        if (o instanceof THREE.Mesh) o.geometry.dispose();
      });
      r.dispose();
    });
    try {
      await this.load();
      this.message.set('');
      this.frame();
    } catch {
      this.message.set('The model could not be loaded. The files are still available in the Files tab.');
    }
  }

  private async load(): Promise<void> {
    const rev = this.revision();
    const buffer = async (path: string) => (await this.api.file(rev.id, path)).arrayBuffer();
    const material = new THREE.MeshStandardMaterial({ color: CASE_COLOR[rev.spec.enclosure.process], roughness: 0.72, metalness: 0, side: THREE.DoubleSide });
    const printed = (data: ArrayBuffer): THREE.Mesh => {
      const g = new STLLoader().parse(data);
      g.rotateX(-Math.PI / 2); // printed parts are Z up, the scene is Y up
      return new THREE.Mesh(g, material);
    };
    const [base, lid] = await Promise.all([buffer('enclosure/base.stl'), buffer('enclosure/lid.stl')]);
    this.base.add(printed(base));
    this.lid.add(printed(lid));
    const box = new THREE.Box3().setFromObject(this.base).union(new THREE.Box3().setFromObject(this.lid));
    const centre = box.getCenter(new THREE.Vector3());
    this.height = box.max.y - box.min.y;
    this.radius = box.getSize(new THREE.Vector3()).length() / 2;
    const at = rev.report?.summary.board_in_case;
    const slug = (await this.api.files(rev.id)).find((f) => f.path.endsWith('.glb'));
    if (at && slug) {
      const gltf = await new GLTFLoader().parseAsync(await buffer(slug.path), '');
      gltf.scene.scale.setScalar(1000);
      gltf.scene.position.set(at.x, at.z, -at.y);
      this.board.add(gltf.scene);
    }
    for (const g of [this.base, this.lid, this.board]) for (const c of g.children) c.position.sub(new THREE.Vector3(centre.x, 0, centre.z));
    this.open.set(this.open());
    this.lid.position.y = this.open() * this.height * 2.6;
    this.board.position.y = this.open() * this.height * 1.15;
  }

  protected frame(): void {
    if (!this.controls) return;
    const reach = Math.max(this.height * 2.15, (this.radius * 1.12) / this.camera.aspect);
    const distance = reach / Math.tan((this.camera.fov * Math.PI) / 360) + this.radius * 0.5;
    this.controls.target.set(0, this.height * 1.1, 0);
    this.camera.position.set(-0.52, 0.72, 0.86).normalize().multiplyScalar(distance).add(this.controls.target);
    this.controls.update();
    this.draw();
  }
}
