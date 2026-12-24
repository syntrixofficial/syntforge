import { CurrencyPipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, effect, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { NavigationEnd, Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { Api } from './api';
import { Session } from './session';

@Component({
  selector: 'app-root',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [CurrencyPipe, RouterOutlet, RouterLink, RouterLinkActive],
  template: `
    <div class="bar">
      @if (standalone) { <a class="brand" routerLink="/">SyntForge</a> }
      <nav aria-label="SyntForge">
        @if (!api.demo && (session.me() || session.site()?.guests)) { <a routerLink="/" routerLinkActive="on" ariaCurrentWhenActive="page" [routerLinkActiveOptions]="{ exact: true }">New design</a> }
        @if (session.me()) {
          <a routerLink="/designs" routerLinkActive="on" ariaCurrentWhenActive="page">{{ guest() ? 'Your designs' : 'Designs' }}</a>
          <a routerLink="/account" routerLinkActive="on" ariaCurrentWhenActive="page">{{ guest() ? 'Usage' : 'Account' }}</a>
        }
      </nav>
      @if (api.demo) {
        <p>Demo with recorded builds</p>
      } @else if (session.site(); as site) {
        @if (guest()) {
          <p class="who">Guest, {{ site.guest_daily_ai_usd | currency: 'USD' : 'symbol' : '1.0-2' }} of Claude a day</p>
          <a class="button quiet" routerLink="/sign-in">Sign in</a>
          @if (site.sign_up) { <a class="button" routerLink="/sign-up">{{ site.approval ? 'Request an account' : 'Create an account' }}</a> }
        } @else if (session.me()) {
          <p class="who">{{ session.me()!.name }}, {{ session.me()!.organization }}</p>
          <button class="quiet" type="button" (click)="signOut()">Sign out</button>
        }
      }
    </div>
    @switch (session.me()?.status) {
      @case ('pending') {
        <p class="notice state" role="status">Your account request is waiting for approval. You will get an email at {{ session.me()!.email }}. Until then you can keep designing with the guest limits.</p>
      }
      @case ('approved') {
        <div class="notice good state" role="status"><p>Your account is approved. Open the link we emailed to {{ session.me()!.email }} to switch it on.
          @if (resent()) { <strong>{{ resent() }}</strong> } @else { <button class="link" type="button" (click)="resend()">Send the email again</button> }</p></div>
      }
      @case ('declined') { <p class="notice state" role="status">Your account request was not approved. You can keep using SyntForge as a guest.</p> }
    }
    <div id="sf-main" tabindex="-1"><router-outlet /></div>
  `,
  styles: `
    .bar { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 20px; width: min(100% - 2 * var(--gutter), 1200px); margin: 0 auto; padding: 8px 0; border-bottom: 1px solid var(--line); }
    .brand { color: var(--ink); font-size: 1.35rem; font-weight: 800; font-stretch: 112%; letter-spacing: -.02em; text-decoration: none; }
    nav { display: flex; gap: 22px; margin-right: auto; }
    nav a { position: relative; display: flex; align-items: center; min-height: 44px; color: var(--ink); font-weight: 600; text-decoration: none; }
    nav a::after { content: ''; position: absolute; left: 0; bottom: 5px; width: 100%; height: 4px; background: var(--accent); clip-path: polygon(0 0, 100% 0, calc(100% - 4px) 100%, 0 100%); transform: scaleX(0); transform-origin: left; transition: transform .18s ease-out; }
    nav a:hover::after, nav a.on::after { transform: scaleX(1); } nav a.on { color: var(--accent); }
    .bar p { margin: 0; color: var(--muted); font-size: .95rem; } .bar .quiet { padding-inline: 6px; }
    .state { width: min(100% - 2 * var(--gutter), 1200px); margin: 20px auto 0; } .link { min-height: 0; padding: 0; background: none; color: inherit; font-weight: 650; text-decoration: underline; }
    #sf-main { outline: none; }
    @media (max-width: 720px) { .bar { gap: 0 14px; } nav { flex-basis: 100%; } .who { margin-right: auto !important; } }
  `,
})
export class App {
  protected readonly session = inject(Session);
  protected readonly api = inject(Api);
  protected readonly standalone = 'standalone' in host().dataset;
  protected readonly guest = computed(() => ['guest', 'declined', undefined].includes(this.session.me()?.status));
  protected readonly resent = signal('');
  private readonly away = signal(false);
  private readonly router = inject(Router);

  constructor() {
    void this.session.load().catch(() => undefined);
    this.router.events.pipe(takeUntilDestroyed()).subscribe((e) => {
      if (e instanceof NavigationEnd) this.away.set(!/^\/?($|[?#])/.test(e.urlAfterRedirects));
    });
    // The page around the app shows its introduction only next to the empty brief form.
    effect(() => document.documentElement.classList.toggle('sf-working', this.away() || this.session.editing()));
  }

  protected async signOut(): Promise<void> {
    await this.session.end().catch(() => undefined);
    await this.router.navigateByUrl(this.session.site()?.guests ? '/' : '/sign-in');
  }
  protected async resend(): Promise<void> {
    this.resent.set(await this.api.resend().then(() => 'Sent.', (e: Error) => e.message));
  }
}

export function host(): HTMLElement { return document.querySelector<HTMLElement>('app-root')!; }
