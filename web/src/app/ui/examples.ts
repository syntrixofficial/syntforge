import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Api } from '../api';
import { ExampleRow } from '../models';
import { RevisionState } from './mark';

/** Finished designs anyone may open. Leaves the page alone if they cannot be loaded. */
@Component({
  selector: 'app-examples',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, RevisionState],
  template: `
    @if (rows().length) {
      <section aria-labelledby="examples-title">
        <h2 id="examples-title">Example designs</h2>
        <p class="lead">Finished SyntForge builds. Look inside, download the files, or use one as the start of your own.</p>
        <ul>
          @for (e of rows(); track e.id) {
            <li>
              <a [routerLink]="['/examples', e.id]">
                <img [src]="api.picture(e.id)" alt="" width="960" height="600" loading="lazy" />
                <h3>{{ e.name }}</h3>
              </a>
              <p>{{ e.brief }}</p>
              <p class="facts"><app-revision-state [revision]="e.latest" /> <span>{{ e.board_mm.join(' × ') }} mm board</span></p>
            </li>
          }
        </ul>
      </section>
    }
  `,
  styles: `
    section { width: min(100% - 2 * var(--gutter), 1200px); margin: 0 auto; padding: 8px 0 48px; } h2 { margin-bottom: 8px; } .lead { color: var(--muted); }
    ul { list-style: none; display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: 36px 28px; margin: 22px 0 0; padding: 0; }
    li { grid-column: span 2; display: flex; flex-direction: column; } li:nth-child(-n + 2) { grid-column: span 3; }
    a { display: block; color: var(--ink); text-decoration: none; } a:hover h3 { color: var(--accent); text-decoration: underline; text-underline-offset: 4px; }
    img { display: block; width: 100%; height: auto; aspect-ratio: 8 / 5; object-fit: cover; background: var(--mist); clip-path: polygon(0 0, calc(100% - 22px) 0, 100% 22px, 100% 100%, 0 100%); }
    h3 { margin: 14px 0 6px; font-size: 1.2rem; } p { margin: 0; color: var(--muted); font-size: .97rem; }
    .facts { display: flex; flex-wrap: wrap; gap: 2px 16px; margin-top: auto; padding-top: 10px; font-size: .92rem; }
    @media (max-width: 860px) { li, li:nth-child(-n + 2) { grid-column: span 3; } }
    @media (max-width: 560px) { li, li:nth-child(-n + 2) { grid-column: 1 / -1; } }
  `,
})
export class Examples {
  protected readonly api = inject(Api);
  protected readonly rows = signal<ExampleRow[]>([]);

  constructor() { this.api.examples().then((r) => this.rows.set(r), () => undefined); }
}
