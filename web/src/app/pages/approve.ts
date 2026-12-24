import { DatePipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, effect, inject, input, signal } from '@angular/core';
import { Api } from '../api';
import { SignupRequest } from '../models';

/** Opened from the email to the administrator. Reading it decides nothing, so a mail scanner cannot approve anyone. */
@Component({
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [DatePipe],
  template: `
    <div class="page">
      <h1>Account request</h1>
      @if (error()) { <p class="notice bad" role="alert">{{ error() }}</p> }
      @if (request(); as r) {
        @if (r.decision === 'approved') { <p class="notice good" role="status">Approved. @if (now()) { {{ r.name }} has been sent a link to confirm the email address and start. }</p> }
        @if (r.decision === 'declined') { <p class="notice" role="status">Declined. {{ r.name }} keeps guest access and gets no email.</p> }
        <dl class="sheet">
          <div><dt>Name</dt><dd>{{ r.name }}</dd></div>
          @if (r.decision !== 'declined') { <div><dt>Email</dt><dd>{{ r.email }}</dd></div> }
          <div><dt>Company or team</dt><dd>{{ r.organization }}</dd></div>
          <div><dt>Asked on</dt><dd>{{ r.asked_at | date: 'd MMMM y, HH:mm' }}</dd></div>
        </dl>
        @if (!r.decision) {
          <p>The email address has not been checked yet. After you approve, the account only starts once this person opens a link sent to it.</p>
          <div class="act"><button class="primary" type="button" [disabled]="busy()" (click)="decide('approved')">Approve account</button>
            <button type="button" [disabled]="busy()" (click)="decide('declined')">Decline</button></div>
        }
      }
    </div>
  `,
  styles: `
    .page > * { max-width: 760px; } h1 { margin-bottom: 20px; } dl { margin: 0 0 20px; } dl div { display: grid; grid-template-columns: 180px 1fr; padding: 13px 20px; } dl div + div { border-top: 1px solid var(--line); }
    dt { color: var(--muted); } dd { margin: 0; font-weight: 600; overflow-wrap: anywhere; } .act { display: flex; flex-wrap: wrap; gap: 12px; margin-top: 20px; }
    @media (max-width: 520px) { dl div { grid-template-columns: 1fr; } }
  `,
})
export class ApprovePage {
  readonly token = input('');
  protected readonly request = signal<SignupRequest | null>(null);
  protected readonly error = signal('');
  protected readonly busy = signal(false);
  protected readonly now = signal(false);
  private readonly api = inject(Api);

  constructor() {
    effect(() => { const t = this.token() ?? ''; this.api.signupRequest(t).then((r) => this.request.set(r), (e: Error) => this.error.set(e.message)); });
  }
  protected async decide(decision: 'approved' | 'declined'): Promise<void> {
    this.busy.set(true);
    this.error.set('');
    try {
      await this.api.decide(this.token(), decision);
      this.now.set(true);
      this.request.update((r) => ({ ...r!, decision }));
    } catch (e) {
      this.error.set((e as Error).message);
    } finally {
      this.busy.set(false);
    }
  }
}
