import { ChangeDetectionStrategy, Component, inject, input, signal } from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { Api, ApiError } from '../api';
import { Session } from '../session';

@Component({
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [RouterLink],
  template: `
    <div class="wrap">
      <section class="pitch">
        <p class="name">SyntForge</p>
        <h1>Describe a device. Get hardware files that have been checked.</h1>
        <p>From one written brief: a KiCad schematic and routed board, a printable case that fits it, and firmware that has already run in simulation. Free and open source.</p>
      </section>
      <form class="sheet" (submit)="submit($event)">
        <h2>{{ mode() === 'sign-up' ? 'Create an account' : mode() === 'join' ? 'Join your team' : 'Sign in' }}</h2>
        @if (error()) { <p class="notice bad" role="alert">{{ error() }}</p> }
        @if (mode() !== 'sign-in') { <label>Your name <input name="name" autocomplete="name" required maxlength="120" /></label> }
        @if (mode() === 'sign-up') { <label>Company or team <input name="organization" autocomplete="organization" required maxlength="120" /></label> }
        @if (mode() !== 'join') { <label>Email <input name="email" type="email" autocomplete="username" required /></label> }
        <label>Password
          <input name="password" type="password" [autocomplete]="mode() === 'sign-in' ? 'current-password' : 'new-password'" required [minLength]="mode() === 'sign-in' ? 1 : 12" />
          @if (mode() !== 'sign-in') { <small>At least 12 characters.</small> }
        </label>
        <button class="primary" [disabled]="busy()">{{ mode() === 'sign-up' ? 'Create account' : mode() === 'join' ? 'Join team' : 'Sign in' }}</button>
        @if (mode() === 'sign-in') { <p>New here? <a routerLink="/sign-up">Create an account</a></p> } @else { <p>Have an account? <a routerLink="/sign-in">Sign in</a></p> }
      </form>
    </div>
  `,
  styles: `
    .wrap { min-height: 100vh; display: grid; grid-template-columns: 1.15fr 1fr; }
    .pitch { background: var(--mask); color: #d9e9e4; padding: 12vh 8% 40px; background-image: radial-gradient(#ffffff17 1.6px, transparent 1.8px); background-size: 22px 22px; }
    .pitch h1 { color: #fff; font-size: clamp(32px, 4.2vw, 54px); max-width: 15ch; margin-bottom: 20px; } .pitch p { max-width: 46ch; }
    .name { font: 600 22px/1 var(--display); color: #fff; margin-bottom: 9vh; }
    form { display: grid; gap: 16px; align-content: center; padding: 40px 12%; border: 0; } form p { margin: 0; }
    @media (max-width: 800px) { .wrap { grid-template-columns: 1fr; } .pitch { padding: 28px 20px; } .name { margin-bottom: 18px; } form { padding: 28px 20px; align-content: start; } }
  `,
})
export class SignInPage {
  readonly mode = input<'sign-in' | 'sign-up' | 'join'>('sign-in');
  protected readonly error = signal('');
  protected readonly busy = signal(false);
  private readonly api = inject(Api);
  private readonly session = inject(Session);
  private readonly router = inject(Router);

  protected async submit(e: SubmitEvent): Promise<void> {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target as HTMLFormElement)) as Record<string, string>;
    this.busy.set(true);
    this.error.set('');
    try {
      const mode = this.mode() ?? 'sign-in';
      if (mode === 'sign-up') await this.api.signup({ name: f['name'], email: f['email'], password: f['password'], organization: f['organization'] });
      else if (mode === 'join') await this.api.join({ token: location.hash.slice(1), name: f['name'], password: f['password'] });
      else await this.api.login(f['email'], f['password']);
      this.session.me.set(null);
      await this.router.navigateByUrl('/');
    } catch (err) {
      const x = err as ApiError;
      this.error.set(x.fields?.map((q) => `${q.field}: ${q.message}`).join('. ') || x.message);
    } finally {
      this.busy.set(false);
    }
  }
}
