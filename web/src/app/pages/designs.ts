import { DatePipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Api } from '../api';
import { ProjectRow } from '../models';
import { Session } from '../session';
import { Examples } from '../ui/examples';
import { RevisionState } from '../ui/mark';

@Component({
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink, DatePipe, RevisionState, Examples],
  template: `
    <div class="page">
      <div class="top"><h1>{{ session.approved() || api.demo ? 'Designs' : 'Your designs' }}</h1>@if (session.canEdit()) { <a class="button primary" routerLink="/">New design</a> }</div>
      @if (!session.approved() && !api.demo) { <p class="lead">Guest designs belong to this browser and are deleted after 14 days. Download what you want to keep.</p> }
      @if (error()) { <p class="notice bad" role="alert">{{ error() }}</p> }
      @if (projects(); as list) {
        <ul>
          @for (p of list; track p.id) {
            <li class="sheet">
              <div class="body">
                <h2><a [routerLink]="['/designs', p.id]">{{ p.name }}</a></h2>
                <p>{{ p.brief }}</p>
              </div>
              @if (p.latest; as r) {
                <dl class="block">
                  <div><dt>Revision</dt><dd>{{ r.number }}</dd></div>
                  <div><dt>Date</dt><dd>{{ r.created_at | date: 'd MMM y' }}</dd></div>
                  <div class="wide"><dt>State</dt><dd><app-revision-state [revision]="r" /></dd></div>
                </dl>
              }
            </li>
          } @empty {
            <li class="sheet empty"><h2>No designs yet</h2><p>Write down what the device should do, in your own words. You will see the resulting spec and can correct it before anything is built.</p><a class="button primary" routerLink="/">Write the first brief</a></li>
          }
        </ul>
      }
    </div>
    <app-examples />
  `,
  styles: `
    .top { display: flex; align-items: center; justify-content: space-between; margin-bottom: 14px; } .lead { margin-bottom: 22px; color: var(--muted); }
    ul { list-style: none; margin: 0; padding: 0; display: grid; gap: 18px; }
    li { display: grid; grid-template-columns: 1fr 300px; }
    .body { padding: 20px 24px; } .body p { margin: 8px 0 0; } h2 a { color: inherit; text-decoration-color: var(--line); } h2 a:hover { text-decoration-color: currentColor; }
    .block { margin: 0; display: grid; grid-template-columns: 1fr 1.6fr; border-left: 1px solid var(--line); align-self: end; height: 100%; }
    .block > div { padding: 9px 14px; border-bottom: 1px solid var(--line); } .block > div:first-child { border-right: 1px solid var(--line); }
    .block .wide { grid-column: 1 / -1; border-bottom: 0; } dt { font-size: .85rem; color: var(--muted); } dd { margin: 0; }
    .empty { display: block; padding: 32px; } .empty h2 { margin-bottom: 8px; }
    @media (max-width: 760px) { li { grid-template-columns: 1fr; } .block { border-left: 0; border-top: 1px solid var(--line); } }
  `,
})
export class DesignsPage {
  protected readonly session = inject(Session);
  protected readonly api = inject(Api);
  protected readonly projects = signal<ProjectRow[] | null>(null);
  protected readonly error = signal('');

  constructor() {
    this.api.projects().then((p) => this.projects.set(p), (e) => this.error.set(e.message));
  }
}
