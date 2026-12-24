import { CurrencyPipe, DatePipe, DecimalPipe } from '@angular/common';
import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { Api } from '../api';
import { AuditEntry, Role, Team, Usage } from '../models';
import { Session } from '../session';

const KINDS: Record<string, string> = { 'ai.extract_spec': 'Reading briefs', 'ai.review': 'Design reviews', 'ai.custom_feature': 'Custom case features' };
const ACTIONS: Record<string, string> = {
  'project.created': 'created a design', 'revision.requested': 'started a build', 'revision.released': 'released a revision', 'revision.reviewed': 'asked for a review',
  'package.downloaded': 'downloaded a package', 'member.invited': 'invited', 'member.joined': 'joined', 'member.removed': 'removed a member',
};

@Component({
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [CurrencyPipe, DatePipe, DecimalPipe],
  template: `
    <div class="page">
      <h1>{{ session.approved() ? session.me()?.organization : 'Usage' }}</h1>
      @if (error()) { <p class="notice bad" role="alert">{{ error() }}</p> }
      @if (usage(); as u) {
        <section class="sheet">
          <h2>Limits</h2>
          <div class="meters">
            <div><p><strong>{{ u.builds }}</strong> {{ u.builds_limit ? 'of ' + u.builds_limit + ' builds ' + when(u.builds_period) : (u.builds === 1 ? 'build' : 'builds') + ' this month, no limit' }}</p>@if (u.builds_limit; as max) { <progress [value]="u.builds" [max]="max" aria-label="Builds used"></progress> }</div>
            <div><p><strong>{{ u.ai_cost_usd | currency }}</strong> @if (u.ai_limit_usd; as max) { of {{ max | currency }} for Claude {{ when(u.ai_period) }} } @else { for Claude, no limit }</p>@if (u.ai_limit_usd; as max) { <progress [value]="u.ai_cost_usd" [max]="max" aria-label="Claude spending"></progress> }</div>
          </div>
          <p class="hint">@if (u.ai_period === 'day') { The Claude limit starts again at {{ u.ai_reset_at | date: 'HH:mm, d MMMM' }} your time. } @else { The limits start again on {{ u.ai_reset_at | date: 'd MMMM' }}. } @if (!session.approved() && !api.demo) { Everyone on your network shares these guest limits. } Crashed builds are not counted.</p>
          @if (u.ai.length) {
            <h3>Claude this month</h3>
            <table><thead><tr><th>Claude used for</th><th>Effort</th><th class="num">Calls</th><th class="num">Tokens in</th><th class="num">Tokens out</th><th class="num">Cost</th></tr></thead>
              <tbody>@for (a of u.ai; track a.kind + a.effort) { <tr><td>{{ kinds[a.kind] ?? a.kind }}</td><td>{{ a.effort }}</td><td class="num">{{ a.calls }}</td><td class="num">{{ a.input_tokens | number }}</td><td class="num">{{ a.output_tokens | number }}</td><td class="num">{{ a.cost_usd | currency: 'USD' : 'symbol' : '1.2-3' }}</td></tr> }</tbody></table>
          }
        </section>
      }
      @if (session.approved() || api.demo ? team() : null; as t) {
        <section class="sheet">
          <h2>Team</h2>
          <p>{{ t.members.length === 1 ? 'One person' : t.members.length + ' people' }}. Everyone you invite shares this account's limits.</p>
          <table><thead><tr><th>Name</th><th>Email</th><th>Role</th><th></th></tr></thead><tbody>
            @for (m of t.members; track m.id) { <tr><td>{{ m.name }}</td><td>{{ m.email }}</td><td>{{ roles[m.role] }}</td><td class="num">@if (session.isOwner() && m.email !== session.me()?.email) { <button type="button" (click)="remove(m.id)">Remove</button> }</td></tr> }
            @for (i of t.invitations; track i.id) { <tr><td class="hint">Invited</td><td>{{ i.email }}</td><td>{{ roles[i.role] }}</td><td class="num hint">until {{ i.expires_at | date: 'd MMM' }}</td></tr> }
          </tbody></table>
          @if (session.isOwner() && !api.demo) {
            <form (submit)="invite($event)">
              <label>Email <input name="email" type="email" required /></label>
              <label>Role <select name="role"><option value="engineer">Engineer</option><option value="viewer">Viewer</option><option value="owner">Owner</option></select></label>
              <button>Create invitation</button>
            </form>
            @if (link()) { <p class="notice good">Send this link to the person you invited. It works once, for 7 days.<br /><code>{{ link() }}</code></p> }
          }
        </section>
      }
      @if ((session.approved() || api.demo) && audit().length) {
        <section class="sheet"><h2>Activity</h2>
          <table><tbody>@for (a of audit(); track a.at + a.action) { <tr><td class="when">{{ a.at | date: 'd MMM, HH:mm' }}</td><td>{{ a.who }} {{ actions[a.action] ?? a.action }}{{ describe(a) }}</td></tr> }</tbody></table></section>
      }
    </div>
  `,
  styles: `
    h1 { margin-bottom: 20px; } section { padding: 20px 24px; margin-bottom: 18px; overflow-x: auto; } h2 { margin-bottom: 12px; } h3 { margin: 18px 0 4px; }
    .meters { display: grid; grid-template-columns: repeat(auto-fit, minmax(260px, 1fr)); gap: 20px 40px; margin-bottom: 12px; } .meters p { margin: 0 0 6px; }
    .when { width: 140px; color: var(--muted); } tr td:first-child, tr th:first-child { padding-left: 8px; }
    form { display: flex; flex-wrap: wrap; gap: 14px; align-items: end; margin-top: 18px; } form input { min-width: 260px; } code { overflow-wrap: anywhere; } .notice { margin-top: 14px; }
  `,
})
export class AccountPage {
  protected readonly session = inject(Session);
  protected readonly api = inject(Api);
  protected readonly usage = signal<Usage | null>(null);
  protected readonly team = signal<Team | null>(null);
  protected readonly audit = signal<AuditEntry[]>([]);
  protected readonly link = signal('');
  protected readonly error = signal('');
  protected readonly kinds = KINDS;
  protected readonly actions = ACTIONS;
  protected readonly roles: Record<Role, string> = { owner: 'Owner', engineer: 'Engineer', viewer: 'Viewer' };

  constructor() { void this.load(); }

  private async load(): Promise<void> {
    try {
      const [u, t] = await Promise.all([this.api.usage(), this.api.team()]);
      this.usage.set(u);
      this.team.set(t);
      if (this.session.isOwner()) this.audit.set(await this.api.audit());
    } catch (e) { this.error.set((e as Error).message); }
  }
  protected when = (period: 'day' | 'month') => (period === 'day' ? 'today' : 'this month');
  protected describe(a: AuditEntry): string {
    const d = a.detail as Record<string, string | number>;
    if (a.action === 'member.invited') return ` ${a.target}`;
    const what = d['project'] ?? d['name'] ?? '';
    return (what ? `: ${what}` : '') + (d['number'] ? `, revision ${d['number']}` : '');
  }
  protected async invite(e: SubmitEvent): Promise<void> {
    e.preventDefault();
    const f = new FormData(e.target as HTMLFormElement);
    this.error.set('');
    try {
      this.link.set((await this.api.invite(String(f.get('email')), f.get('role') as Role)).link);
      this.team.set(await this.api.team());
    } catch (err) { this.error.set((err as Error).message); }
  }
  protected async remove(id: string): Promise<void> {
    this.error.set('');
    try { await this.api.removeMember(id); this.team.set(await this.api.team()); } catch (err) { this.error.set((err as Error).message); }
  }
}
