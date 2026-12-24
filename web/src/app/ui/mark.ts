import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { RevisionRow, Status, VERDICTS } from '../models';

const WORDS: Record<Status, string> = { pass: 'Pass', warn: 'Warning', fail: 'Fail', skip: 'Skipped' };

@Component({
  selector: 'app-mark',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<span class="mark {{ status() }}">{{ words() }}</span>`,
})
export class Mark {
  readonly status = input.required<Status>();
  protected readonly words = computed(() => WORDS[this.status()]);
}

/** One line that says where a revision stands. */
@Component({
  selector: 'app-revision-state',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    @let r = revision();
    @switch (r.state) {
      @case ('queued') { <span class="mark">Waiting to build</span> }
      @case ('running') { <span class="mark busy">Building</span> }
      @case ('error') { <span class="mark fail">Build crashed</span> }
      @default { <span class="mark {{ r.verdict }}">{{ r.approved_at ? 'Released' : verdicts[r.verdict!] }}</span> }
    }
  `,
  styles: `.busy::before { background: var(--accent); animation: pulse 1.2s ease-in-out infinite alternate; } @keyframes pulse { to { opacity: .25; } }`,
})
export class RevisionState {
  readonly revision = input.required<RevisionRow>();
  protected readonly verdicts = VERDICTS;
}
