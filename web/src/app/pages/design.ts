import { DatePipe, DecimalPipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, DestroyRef, computed, effect, inject, input, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Api } from '../api';
import { Check, EXAMPLE, PackageFile, Project, Revision, STAGES, Status, VERDICTS } from '../models';
import { Session } from '../session';

import { Viewer } from '../ui/viewer';

type Tab = 'model' | 'schematic' | 'board' | 'firmware' | 'parts' | 'files';
const TABS: { id: Tab; label: string }[] = [
  { id: 'model', label: 'Case and board' }, { id: 'schematic', label: 'Schematic' }, { id: 'board', label: 'Board layout' },
  { id: 'firmware', label: 'Firmware' }, { id: 'parts', label: 'Parts list' }, { id: 'files', label: 'Files' },
];
const DOMAINS: Record<string, string> = {
  requirements: 'Your requirements', electrical: 'Circuit', board: 'Board', enclosure: 'Case', firmware: 'Firmware',
};
const RANK: Record<Status, number> = { fail: 0, skip: 1, warn: 2, pass: 3 };

@Component({
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, DatePipe, DecimalPipe, Viewer],
  template: `
    @if (error()) { <div class="page"><p class="notice bad" role="alert">{{ error() }}</p><a [routerLink]="example() ? '/' : '/designs'">{{ example() ? 'Back to SyntForge' : 'Back to designs' }}</a></div> }
    @if (project(); as p) {
      <div class="frame">
        <div class="heading">
          <h1>{{ p.name }}</h1>
          @if (p.revisions.length > 1) {
            <label class="pick">Revision
              <select (change)="select($any($event.target).value)">@for (r of p.revisions; track r.id) { <option [value]="r.id" [selected]="r.id === revision()?.id">{{ r.number }}, {{ r.created_at | date: 'd MMM' }}</option> }</select>
            </label>
          }
          <div class="act">
            @if (example()) { <a class="button" [routerLink]="['/start', p.id]">Start from this design</a> }
            @else if (session.canEdit() && !api.demo) { <a class="button" [routerLink]="['/designs', p.id, 'new-revision']">Change and rebuild</a> }
            @if (download(); as url) { <a class="button primary" [href]="url" download>Download package</a> }
          </div>
        </div>

        @if (example()) { <p class="brief"><strong>Example.</strong> {{ p.brief }}</p> }
        @if (revision(); as r) {
          @if (r.state === 'queued' || r.state === 'running') {
            <section class="sheet progress" aria-live="polite">
              <h2>{{ r.state === 'queued' ? 'Waiting for a free builder' : 'Building and checking' }}</h2>
              <ol>@for (s of stages; track s.id) { <li [class]="r.stages[s.id] || 'waiting'"><span></span>{{ s.label }}</li> }</ol>
              <p class="hint">An ESP32 design takes about three minutes, most of it compiling and starting the firmware. You can leave this page.</p>
            </section>
          } @else if (r.state === 'error') {
            <p class="notice bad">{{ r.error }}</p>
          } @else if (r.report; as report) {
            <div class="work sheet">
              <section class="left">
                <div class="tabs" role="tablist" aria-label="Design files">
                  @for (t of tabs; track t.id) { <button type="button" role="tab" [id]="'tab-' + t.id" [attr.aria-selected]="tab() === t.id" (click)="tab.set(t.id)">{{ t.label }}</button> }
                </div>
                <div class="panel" role="tabpanel" [attr.aria-labelledby]="'tab-' + tab()">
                  @switch (tab()) {
                    @case ('model') { @for (x of [r]; track x.id) { <app-viewer [revision]="x" /> } }
                    @case ('schematic') {
                      @if (image(); as src) { <div class="zoom">@if (api.demo) { <img [src]="src" alt="Schematic drawing" /> } @else { <a [href]="src" target="_blank" rel="noopener"><img [src]="src" alt="Schematic drawing, opens full size" /></a> }</div> }
                    }
                    @case ('board') {
                      <div class="boards">@if (image(); as src) { <figure><img [src]="src" alt="Top of the board" /><figcaption>Top</figcaption></figure> } @if (image2(); as src) { <figure><img [src]="src" alt="Bottom of the board" /><figcaption>Bottom</figcaption></figure> }</div>
                    }
                    @case ('firmware') {
                      <div class="code">
                        <nav aria-label="Source files">@for (f of sources(); track f.path) { <button type="button" class="quiet" [attr.aria-current]="source() === f.path" (click)="source.set(f.path)">{{ f.path.slice(9) }}</button> }</nav>
                        <pre tabindex="0">{{ content() }}</pre>
                      </div>
                    }
                    @case ('parts') {
                      <div class="scroll"><table><thead><tr>@for (h of parts()[0]; track $index) { <th>{{ h }}</th> }</tr></thead>
                        <tbody>@for (row of parts().slice(1); track $index) { <tr>@for (c of row; track $index) { <td>{{ c }}</td> }</tr> }</tbody></table></div>
                    }
                    @case ('files') {
                      <div class="scroll"><table><thead><tr><th>File</th><th class="num">Size</th></tr></thead>
                        <tbody>@for (f of files(); track f.path) { <tr><td>@if (api.demo) { {{ f.path }} } @else { <button type="button" class="link" (click)="save(f)">{{ f.path }}</button> }</td><td class="num">{{ f.size / 1024 | number: '1.0-0' }} KB</td></tr> }</tbody></table></div>
                    }
                  }
                  @if (note()) { <p class="hint pad">{{ note() }}</p> }
                </div>
              </section>

              <section class="right" aria-label="Checks">
                <div class="sum">
                  <h2>{{ verdicts[r.verdict!] }}</h2>
                  <p>{{ summaryLine() }}</p>
                </div>
                @for (d of groups(); track d.id) {
                  <details [open]="d.open">
                    <summary><h3>{{ d.label }}</h3><span class="mark {{ d.worst }}">{{ d.line }}</span></summary>
                    <ul>@for (c of d.checks; track c.id) {
                      <li>
                        <details [open]="c.status !== 'pass'">
                          <summary><span class="mark {{ c.status }}"><span class="hide">{{ c.status }}: </span></span><span>{{ c.title }}</span><span class="value">{{ c.measured }}</span></summary>
                          <p>{{ c.detail }}</p>
                          <p class="hint">@if (c.limit) { Limit: {{ c.limit }}. } Checked with {{ c.tool }}.</p>
                        </details>
                      </li>
                    }</ul>
                  </details>
                }
                @if (r.review; as v) {
                  <div class="review"><h3>Claude's design review</h3><p>{{ v.summary }}</p>
                    <ul>@for (f of v.findings; track $index) { <li><strong>{{ f.title }}.</strong> {{ f.detail }}</li> }</ul>
                    <p class="hint">Advice only. It does not change any check result. Effort: {{ v.effort }}, because {{ v.effort_reason }}.</p></div>
                } @else if (!example() && session.canEdit() && session.me()?.ai) {
                  <div class="review"><button type="button" (click)="ask()" [disabled]="busy()">{{ busy() ? 'Reviewing' : 'Ask Claude for a design review' }}</button></div>
                }
              </section>

              <dl class="block">
                <div><dt>Device</dt><dd>{{ r.spec.name }}</dd></div>
                <div><dt>Revision</dt><dd>{{ r.number }}</dd></div>
                <div><dt>Date</dt><dd>{{ r.finished_at | date: 'd MMM y' }}</dd></div>
                <div><dt>Controller</dt><dd>{{ report.summary.controller }}</dd></div>
                <div><dt>Board</dt><dd>{{ report.summary.board_mm?.join(' × ') }} mm, 2 layers</dd></div>
                <div><dt>Case</dt><dd>{{ report.summary.case_mm?.join(' × ') }} mm, {{ report.summary.case_mass_g }} g</dd></div>
                <div class="state"><dt>Release</dt><dd>
                  @if (r.approved_at) { <span class="mark pass">Released by {{ r.approved_by }}, {{ r.approved_at | date: 'd MMM y' }}</span> }
                  @else if (r.verdict === 'fail') { <span class="mark fail">Blocked by failed checks</span> }
                  @else if (!example() && session.canEdit() && session.approved() && !api.demo) { <button type="button" (click)="releasing.set(true)">Release revision</button> }
                  @else { <span class="mark">{{ example() ? 'Example, not reviewed by an engineer' : 'Draft, not released' }}</span> }
                </dd></div>
              </dl>
            </div>
            @if (releasing()) {
              <form class="sheet release" (submit)="release($event)">
                <h2>Release revision {{ r.number }}</h2>
                <p>You confirm that a qualified person has reviewed this design. Your name, the date and the note become part of the record and the download.</p>
                @if (r.verdict === 'warn') { <p class="notice">This revision has warnings. Say in the note how they are dealt with.</p> }
                <label>Review note <textarea name="note" rows="3" minlength="3" maxlength="1000" required></textarea></label>
                <div><button class="primary" [disabled]="busy()">Release revision</button> <button type="button" class="quiet" (click)="releasing.set(false)">Cancel</button></div>
              </form>
            }
            <p class="limits">Checks cover design rules, calculated behaviour and simulation. Before building, have an engineer review the design, and bench-test the first unit. Products for sale also need safety, EMC and radio approval.</p>
          }
        } @else if (!p.revisions.length) { <p class="notice">This design has no revision yet. <a [routerLink]="['/designs', p.id, 'new-revision']">Write its spec</a></p> }
      </div>
    }
  `,
  styles: `
    .frame { width: min(100% - 2 * var(--gutter), 1640px); padding: 24px 0 48px; margin: 0 auto; }
    .heading { display: flex; flex-wrap: wrap; align-items: center; gap: 12px 24px; margin-bottom: 16px; } .act { margin-left: auto; display: flex; flex-wrap: wrap; gap: 10px; }
    .brief { max-width: 90ch; margin: -4px 0 18px; color: var(--muted); } .brief strong { color: var(--ink); }
    .pick { display: flex; align-items: center; gap: 8px; font-weight: 400; } .pick select { width: auto; } @media (max-width: 640px) { .act { margin-left: 0; } }
    .progress { padding: 28px; } .progress ol { list-style: none; display: flex; flex-wrap: wrap; gap: 0; padding: 0; margin: 22px 0; }
    .progress li { flex: 1 1 110px; padding-top: 14px; border-top: 4px solid var(--line); color: var(--muted); }
    .progress li.done { border-color: var(--good); color: var(--ink); } .progress li.running { border-color: var(--accent); color: var(--ink); font-weight: 700; }
    .progress li.failed, .progress li.skipped { border-color: var(--bad); }
    .work { display: grid; grid-template-columns: minmax(0, 1fr) 430px; grid-template-rows: minmax(560px, calc(100vh - 250px)) auto; border-width: 1.5px; border-color: var(--ink); }
    .left { display: grid; grid-template-rows: auto minmax(0, 1fr); min-width: 0; min-height: 0; }
    .tabs { display: flex; overflow-x: auto; border-bottom: 1px solid var(--line); }
    .tabs button { background: none; color: var(--ink); font-weight: 500; padding: 12px 16px; border-bottom: 3px solid transparent; border-top: 3px solid transparent; outline-offset: -4px; }
    .tabs button[aria-selected='true'] { font-weight: 700; border-bottom-color: var(--accent); }
    .panel { min-height: 0; overflow: auto; } .zoom { padding: 14px; background: #fff; } .zoom img { width: 100%; min-width: 900px; display: block; }
    .boards { display: grid; gap: 8px; padding: 20px; justify-items: center; } figure { margin: 0; text-align: center; max-width: 900px; } figure img { max-width: 100%; } figcaption { color: var(--muted); }
    .code { display: grid; grid-template-columns: 210px minmax(0, 1fr); height: 100%; } .code nav { border-right: 1px solid var(--line); padding: 8px; overflow: auto; }
    .code nav button { width: 100%; justify-content: start; color: var(--ink); font-size: .92rem; font-weight: 450; padding: 6px 10px; min-height: 32px; } .code nav button[aria-current='true'] { background: var(--btn); font-weight: 650; }
    pre { margin: 0; padding: 14px 18px; overflow: auto; background: #fff; line-height: 1.5; }
    .scroll { padding: 6px 20px 20px; } .pad { padding: 16px 20px; } .link { border: 0; padding: 0; min-height: 0; background: none; color: var(--accent); font-weight: 400; text-decoration: underline; white-space: normal; text-align: left; }
    .right { border-left: 1px solid var(--line); overflow: auto; min-height: 0; } .sum { padding: 18px 20px 6px; } .sum p { margin: 6px 0 10px; }
    .right > details { border-top: 1px solid var(--line); } .right > details > summary { display: flex; justify-content: space-between; align-items: center; padding: 11px 20px; }
    summary { cursor: pointer; list-style: none; outline-offset: -3px; } summary::-webkit-details-marker { display: none; }
    .right ul { list-style: none; padding: 0 20px 10px; margin: 0; } .right li { border-top: 1px solid var(--line); }
    .right li summary { display: grid; grid-template-columns: 14px 1fr auto; gap: 9px; align-items: baseline; padding: 7px 0; } .right li summary:hover { color: var(--accent); }
    .value { text-align: right; max-width: 170px; font-size: .9rem; color: var(--muted); font-variant-numeric: tabular-nums; }
    .right li p { margin: 0 0 7px 23px; font-size: .9rem; overflow-wrap: anywhere; } .hide { position: absolute; left: -9999px; }
    .review { padding: 16px 20px; border-top: 1px solid var(--line); } .review ul { list-style: disc; padding-left: 18px; } .review li { border: 0; padding: 4px 0; }
    .block { grid-column: 1 / -1; margin: 0; display: grid; grid-template-columns: 1.3fr .55fr .8fr 1.2fr 1.2fr 1.3fr 1.6fr; border-top: 1.5px solid var(--ink); }
    .block > div { padding: 8px 14px 10px; border-right: 1px solid var(--ink); } .block > div:last-child { border: 0; } dt { font-size: .85rem; color: var(--muted); } dd { margin: 0; color: var(--ink); }
    .release { padding: 22px 24px; margin-top: 18px; max-width: 720px; display: grid; gap: 12px; } .release p { margin: 0; } .work { font-size: .95rem; } .limits { color: var(--muted); margin: 18px 0 0; max-width: 100ch; }
    @media (max-width: 1080px) {
      .work { grid-template-columns: minmax(0, 1fr); grid-template-rows: none; } .left { height: 74vh; } .right { border-left: 0; border-top: 1px solid var(--line); }
      .block { grid-template-columns: 1fr 1fr; } .block > div { border-bottom: 1px solid var(--line); border-right-color: var(--line); } .block .state { grid-column: 1 / -1; }
    }
    @media (max-width: 640px) { .frame { padding: 16px 0 32px; } .code { grid-template-columns: 1fr; grid-template-rows: 130px 1fr; } .code nav { border-right: 0; border-bottom: 1px solid var(--line); } }
  `,
})
export class DesignPage {
  readonly id = input.required<string>();
  protected readonly example = computed(() => this.id().startsWith(EXAMPLE));
  protected readonly project = signal<Project | null>(null);
  protected readonly revision = signal<Revision | null>(null);
  protected readonly files = signal<PackageFile[]>([]);
  protected readonly tab = signal<Tab>('model');
  protected readonly source = signal('');
  protected readonly content = signal('');
  protected readonly parts = signal<string[][]>([]);
  protected readonly image = signal('');
  protected readonly image2 = signal('');
  protected readonly note = signal('');
  protected readonly error = signal('');
  protected readonly busy = signal(false);
  protected readonly releasing = signal(false);
  protected readonly tabs = TABS;
  protected readonly stages = STAGES;
  protected readonly verdicts = VERDICTS;
  protected readonly api = inject(Api);
  protected readonly session = inject(Session);
  private timer = 0;
  private urls: string[] = [];

  protected readonly download = computed(() => (this.revision()?.state === 'done' ? this.api.packageUrl(this.revision()!.id) : null));
  protected readonly sources = computed(() => this.files().filter((f) => f.path.startsWith('firmware/') && !f.path.startsWith('firmware/build/')));
  protected readonly summaryLine = computed(() => {
    const c = this.revision()?.counts ?? {};
    const say = (n: number | undefined, one: string, many: string) => (n ? `${n} ${n === 1 ? one : many}` : '');
    return [say(c.fail, 'check failed', 'checks failed'), say(c.skip, 'was skipped', 'were skipped'), say(c.warn, 'warning', 'warnings'), say(c.pass, 'check passed', 'checks passed')].filter(Boolean).join(', ') + '.';
  });
  protected readonly groups = computed(() => {
    const checks: Check[] = this.revision()?.report?.checks ?? [];
    return Object.entries(DOMAINS).map(([id, label]) => {
      const own = checks.filter((c) => c.domain === id).sort((a, b) => RANK[a.status] - RANK[b.status]);
      const bad = own.filter((c) => c.status !== 'pass').length;
      return { id, label, checks: own, worst: own[0]?.status ?? 'pass', open: bad > 0 || id === 'requirements', line: bad ? `${bad} to look at` : `${own.length} passed` };
    }).filter((g) => g.checks.length);
  });

  constructor() {
    effect(() => void this.load(this.id()));
    effect(() => {
      const r = this.revision(), files = this.files(), tab = this.tab(), source = this.source();
      if (r?.state === 'done' && files.length) void this.show(r, files, tab, source);
    });
    inject(DestroyRef).onDestroy(() => {
      clearTimeout(this.timer);
      this.releaseUrls();
    });
  }

  private async load(id: string): Promise<void> {
    try {
      void this.session.load().catch(() => undefined);
      const p = await this.api.project(id);
      this.project.set(p);
      if (p.revisions.length) await this.select(p.revisions[0].id);
    } catch (e) {
      this.error.set((e as Error).message);
    }
  }
  protected async select(id: string): Promise<void> {
    clearTimeout(this.timer);
    try {
      const r = await this.api.revision(id);
      if (id !== this.revision()?.id) {
        this.files.set([]);
        this.parts.set([]);
        this.source.set('');
        this.content.set('');
        this.releasing.set(false);
      }
      if (r.state === 'done') this.files.set(await this.api.files(id));
      this.revision.set(r);
      if (r.state === 'queued' || r.state === 'running') this.timer = window.setTimeout(() => void this.select(id), 2500);
    } catch (e) {
      this.error.set((e as Error).message);
    }
  }

  private async show(r: Revision, files: PackageFile[], tab: Tab, source: string): Promise<void> {
    this.note.set('');
    const find = (end: string) => files.find((f) => f.path.startsWith('hardware/') && f.path.endsWith(end))?.path ?? '';
    try {
      if (tab === 'schematic' || tab === 'board') {
        const url = async (p: string) => {
          const u = URL.createObjectURL(await this.api.file(r.id, p));
          this.urls.push(u);
          return u;
        };
        this.image.set('');
        this.image.set(await url(find(tab === 'schematic' ? '.svg' : '-top.png')));
        this.image2.set(tab === 'board' ? await url(find('-bottom.png')) : '');
      } else if (tab === 'firmware') {
        const path = source || files.find((f) => f.path.endsWith('common/board.h'))?.path || '';
        if (!source) this.source.set(path);
        else this.content.set(await (await this.api.file(r.id, path)).text());
      } else if (tab === 'parts' && !this.parts().length) {
        this.parts.set(csv(await (await this.api.file(r.id, 'bill-of-materials.csv')).text()));
      }
    } catch (e) {
      this.content.set('');
      this.note.set((e as Error).message);
    }
  }
  private releaseUrls(): void { this.urls.forEach((u) => URL.revokeObjectURL(u)); }

  protected async save(f: PackageFile): Promise<void> {
    this.note.set('');
    try {
      const url = URL.createObjectURL(await this.api.file(this.revision()!.id, f.path));
      const a = document.createElement('a');
      a.href = url;
      a.download = f.path.split('/').pop()!;
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 10_000);
    } catch (e) {
      this.note.set((e as Error).message);
    }
  }
  protected async release(e: SubmitEvent): Promise<void> {
    e.preventDefault();
    const note = String(new FormData(e.target as HTMLFormElement).get('note'));
    await this.attempt(async () => {
      await this.api.approve(this.revision()!.id, note);
      this.releasing.set(false);
      await this.select(this.revision()!.id);
    });
  }
  protected ask = () => this.attempt(async () => {
    const review = await this.api.review(this.revision()!.id);
    this.revision.update((r) => ({ ...r!, review }));
  });
  private async attempt(work: () => Promise<void>): Promise<void> {
    this.busy.set(true);
    this.note.set('');
    try { await work(); } catch (e) { this.note.set((e as Error).message); } finally { this.busy.set(false); }
  }
}

function csv(text: string): string[][] {
  return text.trim().split(/\r?\n/).map((line) => [...line.matchAll(/(?:^|,)(?:"((?:[^"]|"")*)"|([^,]*))/g)].map((m) => (m[1] ?? m[2] ?? '').replaceAll('""', '"')));
}
