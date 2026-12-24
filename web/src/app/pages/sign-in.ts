import { CurrencyPipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, computed, inject, input, signal } from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { Api, ApiError } from '../api';
import { Session } from '../session';

@Component({
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [CurrencyPipe, RouterLink],
  template: `
    <div class="page">
      <section>
        <h1>{{ title() }}</h1>
        @switch (mode()) {
          @case ('sign-up') {
            @if (site()?.approval) {
              <p>{{ site()!.operator ? site()!.operator + ' approves' : 'The people who run this server approve' }} each account by hand. You will get an email with a link once yours is ready.</p>
              <h2>What an account adds</h2>
              <ul>
                @if (site()!.daily_ai_usd) { <li>{{ site()!.daily_ai_usd | currency: 'USD' : 'symbol' : '1.0-2' }} of Claude a day@if (site()!.guests) {, instead of {{ site()!.guest_daily_ai_usd | currency: 'USD' : 'symbol' : '1.0-2' }} as a guest}</li> }
                @if (site()!.guests && site()!.guest_daily_builds) { <li>No daily limit on builds, instead of {{ site()!.guest_daily_builds }}</li> }
                <li>Your designs on any device, for as long as you want them</li>
                <li>Colleagues in the same workspace, and releases with a name on them</li>
              </ul>
              @if (site()!.guests) { <p>Designs you made as a guest in this browser move into the account.</p> }
            } @else { <p>An account keeps your designs and lets you invite your team.</p> }
          }
          @case ('join') { <p>Someone invited you to their team. Choose how your name appears, and a password.</p> }
          @default {
            @if (token()) { <p>Your account is approved. Sign in with the password you chose to confirm that this email address is yours.</p> }
            @else if (site()?.guests) { <p>No account? You can <a routerLink="/">design as a guest</a> first.</p> }
          }
        }
      </section>
      <form (submit)="submit($event)">
        @if (error()) { <p class="notice bad" role="alert">{{ error() }}</p> }
        @if (mode() !== 'sign-in') { <label>Your name <input name="name" autocomplete="name" required maxlength="120" /></label> }
        @if (mode() === 'sign-up') { <label>Company or team <input name="organization" autocomplete="organization" required maxlength="120" /></label> }
        @if (mode() !== 'join') { <label>Email <input name="email" type="email" autocomplete="username" required /></label> }
        <label>Password
          <input name="password" type="password" [autocomplete]="mode() === 'sign-in' ? 'current-password' : 'new-password'" required [minLength]="mode() === 'sign-in' ? 1 : 12" />
          @if (mode() !== 'sign-in') { <small>At least 12 characters.</small> }
        </label>
        <button class="primary" [disabled]="busy()">{{ action() }}</button>
        @if (mode() !== 'sign-in') { <p>Have an account? <a routerLink="/sign-in">Sign in</a></p> }
        @else if (site()?.sign_up && !token()) { <p>New here? <a routerLink="/sign-up">{{ site()!.approval ? 'Request an account' : 'Create an account' }}</a></p> }
      </form>
    </div>
  `,
  styles: `
    .page { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 32px 64px; align-items: start; padding-top: 48px; }
    h1 { margin-bottom: 16px; } h2 { margin: 24px 0 8px; font-size: 1.15rem; } section { color: var(--muted); } ul { margin: 0 0 16px; padding-left: 20px; } li { margin-bottom: 6px; } li::marker { color: var(--accent); }
    form { display: grid; gap: 18px; justify-items: start; padding: 32px; background: linear-gradient(225deg, transparent 1.75rem, var(--mist) calc(1.75rem + .5px)); }
    form label, form .notice { width: 100%; } form p { margin: 0; }
    @media (max-width: 800px) { .page { grid-template-columns: minmax(0, 1fr); padding-top: 24px; } form { padding: 28px 20px; } }
  `,
})
export class SignInPage {
  readonly mode = input<'sign-in' | 'sign-up' | 'join'>('sign-in');
  readonly token = input<string>();
  protected readonly error = signal('');
  protected readonly busy = signal(false);
  private readonly api = inject(Api);
  private readonly session = inject(Session);
  private readonly router = inject(Router);
  protected readonly site = this.session.site;
  protected readonly title = computed(() => {
    if (this.mode() === 'sign-up') return this.site()?.approval ? 'Request an account' : 'Create an account';
    return this.mode() === 'join' ? 'Join your team' : this.token() ? 'Confirm and sign in' : 'Sign in';
  });
  protected readonly action = computed(() => {
    if (this.mode() === 'sign-up') return this.site()?.approval ? 'Send request' : 'Create account';
    return this.mode() === 'join' ? 'Join team' : this.token() ? 'Confirm and sign in' : 'Sign in';
  });

  constructor() { void this.session.load().catch((e: Error) => this.error.set(e.message)); }

  protected async submit(e: SubmitEvent): Promise<void> {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target as HTMLFormElement)) as Record<string, string>;
    this.busy.set(true);
    this.error.set('');
    try {
      const mode = this.mode() ?? 'sign-in';
      if (mode === 'sign-up') await this.api.signup({ name: f['name'], email: f['email'], password: f['password'], organization: f['organization'] });
      else if (mode === 'join') await this.api.join({ token: this.token() ?? '', name: f['name'], password: f['password'] });
      else await this.api.login(f['email'], f['password'], this.token());
      await this.session.refresh();
      await this.router.navigateByUrl(mode === 'sign-up' && !this.session.approved() ? '/' : '/designs');
    } catch (err) {
      const x = err as ApiError;
      this.error.set(x.fields?.map((q) => `${q.field}: ${q.message}`).join('. ') || x.message);
    } finally {
      this.busy.set(false);
    }
  }
}
