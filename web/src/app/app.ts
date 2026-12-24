import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { Api } from './api';
import { Session } from './session';

@Component({
  selector: 'app-root',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterOutlet, RouterLink, RouterLinkActive],
  template: `
    <a class="skip" href="#main" (click)="focusMain($event)">Skip to content</a>
    @if (session.me(); as me) {
      <header>
        <a class="brand" routerLink="/">
          <svg viewBox="0 0 32 32" width="26" height="26" aria-hidden="true">
            <path d="M8 22h7l4-12h5" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" />
            <circle cx="7" cy="22" r="3" fill="var(--copper)" /><circle cx="25" cy="10" r="3" fill="var(--copper)" />
          </svg>
          SyntForge
        </a>
        <nav aria-label="Main">
          <a routerLink="/" routerLinkActive="on" [routerLinkActiveOptions]="{ exact: true }">Designs</a>
          <a routerLink="/account" routerLinkActive="on">Account</a>
        </nav>
        @if (api.demo) {
          <p class="demo">Demo with recorded builds</p>
        } @else {
          <p class="who">{{ me.name }}, {{ me.organization }}</p>
          <button class="quiet" type="button" (click)="signOut()">Sign out</button>
        }
      </header>
    }
    <main id="main" tabindex="-1"><router-outlet /></main>
  `,
  styles: `
    header { display: flex; align-items: center; gap: 28px; padding: 0 28px; height: 56px; background: var(--ink); color: #dfe7ea; }
    .brand { display: flex; align-items: center; gap: 10px; color: #fff; text-decoration: none; font: 600 21px/1 var(--display); }
    nav { display: flex; gap: 4px; margin-right: auto; height: 100%; }
    nav a { display: flex; align-items: center; padding: 0 14px; color: inherit; text-decoration: none; border-bottom: 3px solid transparent; border-top: 3px solid transparent; }
    nav a:hover { color: #fff; } nav a.on { color: #fff; border-bottom-color: var(--copper); }
    header p { margin: 0; font-size: 13px; } .demo { color: #f0c9a6; }
    .quiet { color: inherit; } .quiet:hover { background: #ffffff1a; }
    .skip { position: absolute; left: -999px; } .skip:focus { left: 12px; top: 12px; background: #fff; padding: 8px 12px; z-index: 9; }
    main { outline: none; }
    @media (max-width: 640px) { header { gap: 6px; padding: 0 10px; } header .quiet { padding: 7px 8px; } .who, .demo { display: none; } nav a { padding: 0 9px; } }
  `,
})
export class App {
  protected readonly session = inject(Session);
  protected readonly api = inject(Api);
  private readonly router = inject(Router);

  protected async signOut(): Promise<void> {
    await this.session.end();
    await this.router.navigateByUrl('/sign-in');
  }
  protected focusMain(e: Event): void {
    e.preventDefault();
    document.getElementById('main')?.focus();
  }
}
