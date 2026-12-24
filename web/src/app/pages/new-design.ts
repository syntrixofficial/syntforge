import { ChangeDetectionStrategy, Component, DestroyRef, computed, effect, inject, input, signal } from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { Api, ApiError } from '../api';
import { DeviceSpec, Interpretation, SENSORS, Sensor, emptySpec } from '../models';
import { Session } from '../session';
import { Examples } from '../ui/examples';

type Item = 'analog_inputs' | 'outputs';

@Component({
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, Examples],
  template: `
    <div class="page">
      @if (!spec()) {
        <h2>What should the device do?</h2>
        <p class="lead">Mention what it senses, what it switches, how it is powered and where it lives. Numbers help: voltages, currents, how often it reports, how long the battery must last.</p>
        <form (submit)="read($event)">
          <label for="brief" class="hide">Brief</label>
          <textarea id="brief" name="brief" rows="6" minlength="10" maxlength="8000" required
            placeholder="A battery powered monitor for a greenhouse. It reads air temperature, humidity, light and soil moisture every 5 minutes, reports over Wi-Fi, and opens a 12 V irrigation valve that draws 0.5 A. The battery should last a month. It mounts on a wall."></textarea>
          @if (error()) { <p class="notice bad" role="alert">{{ error() }}</p> }
          <div class="actions">
            <button class="primary" [disabled]="busy()">{{ busy() ? 'Reading the brief' : 'Read the brief' }}</button>
            <button type="button" class="quiet" (click)="spec.set(blank())">Fill in the spec by hand</button>
          </div>
          <p class="fine">Your brief is sent to Claude, Anthropic's AI, to be read. Leave out personal data and secrets.</p>
        </form>
      } @else {
        @let s = spec()!;
        <h1>{{ id() ? 'New revision of ' + s.name : from() ? 'Start from an example' : 'Confirm the spec' }}</h1>
        @if (reading(); as r) {
          @if (r.unsupported.length) {
            <section class="notice bad">
              <h3>Not included in this design</h3>
              <ul>@for (u of r.unsupported; track u.request) { <li><strong>{{ u.request }}.</strong> {{ u.reason }}</li> }</ul>
            </section>
          }
          @if (r.assumptions.length) {
            <section class="notice">
              <h3>Assumed, because the brief did not say</h3>
              <ul>@for (a of r.assumptions; track a) { <li>{{ a }}</li> }</ul>
            </section>
          }
        }
        <form class="sheet spec" (submit)="build($event)">
          <fieldset>
            <legend>Device</legend>
            <label>Name <input [value]="s.name" (input)="set({ name: text($event) })" required minlength="2" maxlength="60" /></label>
            <label>Controller
              <select [value]="s.mcu ?? ''" (change)="set({ mcu: $any(text($event)) || null })">
                <option value="" [selected]="!s.mcu">Choose for me</option><option value="esp32-c3" [selected]="s.mcu === 'esp32-c3'">ESP32-C3, Wi-Fi</option><option value="atmega328p" [selected]="s.mcu === 'atmega328p'">ATmega328P, no radio</option>
              </select></label>
            <label>Reports over
              <select (change)="set({ connectivity: $any(text($event)) })">
                <option value="wifi-mqtt" [selected]="s.connectivity === 'wifi-mqtt'">Wi-Fi, MQTT</option><option value="none" [selected]="s.connectivity === 'none'">Serial only</option>
              </select></label>
            <label>One reading every <span class="unit"><input type="number" min="1" max="86400" [value]="s.sample_interval_s" (input)="set({ sample_interval_s: num($event) })" /> seconds</span></label>
          </fieldset>
          <fieldset>
            <legend>Power</legend>
            <label>Source
              <select (change)="setPower($any(text($event)))">
                <option value="usb-c" [selected]="s.power === 'usb-c'">USB-C</option><option value="lipo-usb-c" [selected]="s.power === 'lipo-usb-c'">Battery, charged by USB-C</option><option value="dc-12v" [selected]="s.power === 'dc-12v'">9 to 16 V DC supply</option>
              </select></label>
            @if (s.power === 'lipo-usb-c') {
              <label>Battery
                <select (change)="set({ battery_mah: $any(num($event)) })">@for (c of cells; track c) { <option [value]="c" [selected]="s.battery_mah === c">{{ c }} mAh</option> }</select></label>
              <label>Must last at least <span class="unit"><input type="number" min="1" max="3650" [value]="s.min_battery_days ?? ''" (input)="set({ min_battery_days: num($event) || null })" placeholder="no target" /> days</span></label>
            }
            <label>Warmest surroundings <span class="unit"><input type="number" min="0" max="70" [value]="s.ambient_max_c" (input)="set({ ambient_max_c: num($event) })" /> °C</span></label>
          </fieldset>
          <fieldset class="full">
            <legend>Senses</legend>
            <div class="checks">@for (x of sensors; track x.id) {
              <label class="check"><input type="checkbox" [checked]="s.sensors.includes(x.id)" (change)="toggle(x.id)" /> <span>{{ x.label }} <small>{{ x.part }}</small></span></label>
            }</div>
            @for (a of s.analog_inputs; track $index) {
              <div class="row">
                <label>Analog input <input [value]="a.name" pattern="[a-z][a-z0-9_]{0,23}" title="Lower case letters, digits and underscores" required (input)="edit('analog_inputs', $index, { name: text($event) })" /></label>
                <label>Highest voltage <span class="unit"><input type="number" min="0.1" max="30" step="0.1" [value]="a.max_volts" (input)="edit('analog_inputs', $index, { max_volts: num($event) })" /> V</span></label>
                <button type="button" (click)="remove('analog_inputs', $index)">Remove</button>
              </div>
            }
            @if (s.analog_inputs.length < 2) { <button type="button" (click)="add('analog_inputs')">Add analog input</button> }
          </fieldset>
          <fieldset class="full">
            <legend>Switches</legend>
            @for (o of s.outputs; track $index) {
              <div class="row">
                <label>Load <input [value]="o.name" pattern="[a-z][a-z0-9_]{0,23}" title="Lower case letters, digits and underscores" required (input)="edit('outputs', $index, { name: text($event) })" /></label>
                <label>Supply <span class="unit"><input type="number" min="1" max="24" step="0.1" [value]="o.volts" (input)="edit('outputs', $index, { volts: num($event) })" /> V DC</span></label>
                <label>Current <span class="unit"><input type="number" min="0.01" max="2" step="0.01" [value]="o.amps" (input)="edit('outputs', $index, { amps: num($event) })" /> A</span></label>
                <button type="button" (click)="remove('outputs', $index)">Remove</button>
              </div>
            } @empty { <p class="hint">Nothing. Add a pump, valve, fan or lamp that runs on low-voltage DC.</p> }
            @if (s.outputs.length < 2) { <button type="button" (click)="add('outputs')">Add load</button> }
          </fieldset>
          <fieldset class="full">
            <legend>Case</legend>
            <div class="row">
              <label>Made by
                <select (change)="setCase({ process: $any(text($event)) })">
                  <option value="fdm" [selected]="s.enclosure.process === 'fdm'">Filament printing, PETG</option><option value="sla" [selected]="s.enclosure.process === 'sla'">Resin printing</option><option value="mjf" [selected]="s.enclosure.process === 'mjf'">MJF nylon</option>
                </select></label>
              <label>Mounting
                <select (change)="setCase({ mount: $any(text($event)) })"><option value="desk" [selected]="s.enclosure.mount === 'desk'">Stands on a surface</option><option value="wall" [selected]="s.enclosure.mount === 'wall'">Screwed to a wall</option></select></label>
              <label>Wall thickness <span class="unit"><input type="number" min="1.2" max="5" step="0.1" [value]="s.enclosure.wall_mm" (input)="setCase({ wall_mm: num($event) })" /> mm</span></label>
            </div>
            <div class="row">
              @for (side of ['Longest side', 'Shorter side', 'Height']; track side) {
                <label>{{ side }}, at most <span class="unit"><input type="number" min="1" max="1000" [value]="s.enclosure.max_size_mm?.[$index] ?? ''" (input)="limit($index, num($event))" placeholder="no limit" /> mm</span></label>
              }
            </div>
            <div class="checks">
              <label class="check"><input type="checkbox" [checked]="s.status_led" (change)="set({ status_led: !s.status_led })" /> Status light</label>
              <label class="check"><input type="checkbox" [checked]="s.user_button" (change)="set({ user_button: !s.user_button })" /> Push button in the lid</label>
            </div>
            <label>Custom case feature
              <textarea rows="2" maxlength="1000" [disabled]="!canCustomize()" (input)="feature.set(text($event))" placeholder="For example: a loop on the left side for a zip tie"></textarea>
              <small>{{ customHint() }}</small></label>
          </fieldset>
          <footer class="full">
            @if (error()) { <p class="notice bad" role="alert">{{ error() }}</p> }
            <button class="primary" [disabled]="busy()">{{ busy() ? 'Sending' : 'Build and check' }}</button>
            @if (id()) { <a class="button quiet" [routerLink]="['/designs', id()]">Cancel</a> } @else { @if (from()) { <a class="button quiet" [routerLink]="['/examples', from()]">Back to the example</a> } @else { <button type="button" class="quiet" (click)="spec.set(null)">Back to the brief</button> } }
          </footer>
        </form>
      }
    </div>
    @if (!spec() && !api.demo) { <app-examples /> }
  `,
  styles: `
    .page > form, .page > section, .page > .fine { max-width: 940px; } h1, .page > h2 { margin-bottom: 12px; } .lead { color: var(--muted); } .hide { position: absolute; left: -9999px; }
    textarea#brief { font-size: 1.1rem; padding: 16px 18px; } .fine { margin: 18px 0 0; font-size: .92rem; color: var(--muted); } .actions { display: flex; gap: 10px; margin-top: 14px; }
    .notice h3 { margin-bottom: 6px; } .notice ul { margin: 0; padding-left: 18px; }
    .spec { display: grid; grid-template-columns: 1fr 1fr; }
    fieldset { border: 0; margin: 0; padding: 22px 24px; display: grid; gap: 14px; align-content: start; border-bottom: 1px solid var(--line); min-width: 0; }
    fieldset:first-child { border-right: 1px solid var(--line); } legend { float: left; font-size: 1.25rem; font-weight: 740; font-stretch: 106%; line-height: 1.2; color: var(--ink); padding: 0; }
    legend + * { clear: both; } .full { grid-column: 1 / -1; justify-items: start; } .full > label { width: 100%; }
    .unit { display: flex; align-items: center; gap: 8px; font-weight: 400; white-space: nowrap; } .unit input { width: 110px; }
    .checks { display: flex; flex-wrap: wrap; gap: 10px 26px; } .check small { display: inline; margin-left: 4px; }
    .row { display: flex; flex-wrap: wrap; gap: 16px; align-items: end; }
    footer { padding: 20px 24px; display: flex; flex-wrap: wrap; gap: 10px; } footer .notice { flex-basis: 100%; }
    @media (max-width: 720px) { .spec { grid-template-columns: 1fr; } fieldset:first-child { border-right: 0; } }
  `,
})
export class NewDesignPage {
  readonly id = input<string>();
  /** An example whose spec becomes the start of a new design. */
  readonly from = input<string>();
  protected readonly spec = signal<DeviceSpec | null>(null);
  protected readonly reading = signal<Interpretation | null>(null);
  protected readonly feature = signal('');
  protected readonly error = signal('');
  protected readonly busy = signal(false);
  protected readonly sensors = SENSORS;
  protected readonly cells = [500, 1000, 2000];
  protected readonly blank = emptySpec;
  private brief = '';
  protected readonly api = inject(Api);
  protected readonly session = inject(Session);
  private readonly router = inject(Router);

  protected readonly canCustomize = computed(() => this.session.me()?.ai ?? true);
  protected readonly customHint = computed(() => {
    return this.canCustomize() ? 'Claude writes the shape. It is only used if the case still passes every check.' : 'Needs a Claude API key on the server.';
  });

  constructor() {
    effect(() => this.session.editing.set(!!this.spec()));
    inject(DestroyRef).onDestroy(() => this.session.editing.set(false));
    queueMicrotask(async () => {
      const id = this.id(), from = this.from();
      if (!id && !from) return;
      try {
        if (from) {
          const example = await this.api.project(from);
          this.brief = example.brief;
          this.spec.set((await this.api.revision(from)).spec);
          return;
        }
        const p = await this.api.project(id!);
        this.spec.set(p.revisions.length ? (await this.api.revision(p.revisions[0].id)).spec : emptySpec());
      } catch (e) {
        this.error.set((e as Error).message);
      }
    });
  }

  protected text = (e: Event): string => (e.target as HTMLInputElement).value;
  protected num = (e: Event): number => Number((e.target as HTMLInputElement).value);
  protected set(change: Partial<DeviceSpec>): void { this.spec.update((s) => ({ ...s!, ...change })); }
  protected limit(side: number, mm: number): void {
    const size = [...(this.spec()!.enclosure.max_size_mm ?? [null, null, null])];
    size[side] = mm || null;
    this.setCase({ max_size_mm: size.some(Boolean) ? (size as DeviceSpec['enclosure']['max_size_mm']) : null });
  }
  protected setCase(change: Partial<DeviceSpec['enclosure']>): void { this.set({ enclosure: { ...this.spec()!.enclosure, ...change } }); }
  protected setPower(power: DeviceSpec['power']): void {
    const battery = power === 'lipo-usb-c';
    this.set({ power, battery_mah: battery ? (this.spec()!.battery_mah ?? 1000) : null, min_battery_days: battery ? this.spec()!.min_battery_days : null });
  }
  protected toggle(id: Sensor): void {
    const s = this.spec()!.sensors;
    this.set({ sensors: s.includes(id) ? s.filter((x) => x !== id) : [...s, id] });
  }
  protected add(kind: Item): void {
    if (kind === 'outputs') this.set({ outputs: [...this.spec()!.outputs, { name: `load${this.spec()!.outputs.length + 1}`, volts: 12, amps: 0.5 }] });
    else this.set({ analog_inputs: [...this.spec()!.analog_inputs, { name: `input${this.spec()!.analog_inputs.length + 1}`, max_volts: 5 }] });
  }
  protected edit(kind: Item, i: number, change: object): void {
    this.set({ [kind]: this.spec()![kind].map((x, k) => (k === i ? { ...x, ...change } : x)) });
  }
  protected remove(kind: Item, i: number): void { this.set({ [kind]: this.spec()![kind].filter((_, k) => k !== i) }); }

  protected async read(e: SubmitEvent): Promise<void> {
    e.preventDefault();
    this.brief = String(new FormData(e.target as HTMLFormElement).get('brief'));
    await this.attempt(async () => {
      await this.session.start();
      const r = await this.api.interpret(this.brief);
      this.reading.set(r);
      this.spec.set(r.spec);
      scrollTo(0, 0);
    });
  }
  protected async build(e: SubmitEvent): Promise<void> {
    e.preventDefault();
    await this.attempt(async () => {
      const s = this.spec()!;
      await this.session.start();
      const project = this.id() ?? (await this.api.createProject(s.name, this.brief || s.summary)).id;
      await this.api.createRevision(project, s, this.feature());
      await this.router.navigate(['/designs', project]);
    });
  }
  private async attempt(work: () => Promise<void>): Promise<void> {
    this.busy.set(true);
    this.error.set('');
    try {
      await work();
    } catch (err) {
      const x = err as ApiError;
      this.error.set(x.fields?.length ? x.fields.map((f) => f.message).join('. ') : x.message);
    } finally {
      this.busy.set(false);
    }
  }
}
