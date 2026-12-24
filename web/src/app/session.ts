import { Injectable, computed, inject, signal } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { Api } from './api';
import { Me, Site } from './models';

@Injectable({ providedIn: 'root' })
export class Session {
  private readonly api = inject(Api);
  readonly me = signal<Me | null>(null);
  readonly site = signal<Site | null>(null);
  /** True once a brief has been read, so the page around the app can step back. */
  readonly editing = signal(false);
  readonly canEdit = computed(() => (this.me()?.role ?? 'owner') !== 'viewer');
  readonly isOwner = computed(() => this.me()?.role === 'owner');
  readonly approved = computed(() => this.me()?.status === 'active');
  private loading: Promise<void> | null = null;

  load(): Promise<void> { return (this.loading ??= this.refresh()); }
  async refresh(): Promise<void> {
    try {
      const { me, site } = await this.api.session();
      this.me.set(me);
      this.site.set(site);
    } catch (e) {
      this.loading = null;
      throw e;
    }
  }
  /** Guests get a session with their first design, not by looking at the page. */
  async start(): Promise<void> {
    await this.load();
    if (this.me() || !this.site()?.guests) return;
    await this.api.guest();
    await this.refresh();
  }
  async end(): Promise<void> {
    await this.api.logout().catch(() => undefined);
    await this.refresh();
  }
}

/** The brief form, which guests may open too. A server that cannot be reached still shows the form and its error. */
export const mayWrite: CanActivateFn = async () => {
  const session = inject(Session), router = inject(Router), api = inject(Api);
  if (api.demo) return router.parseUrl('/designs');
  await session.load().catch(() => undefined);
  return session.me() || !session.site() || session.site()!.guests ? true : router.parseUrl('/sign-in');
};

export const signedIn: CanActivateFn = async () => {
  const session = inject(Session), router = inject(Router);
  await session.load().catch(() => undefined);
  return session.me() ? true : router.parseUrl(session.site()?.guests ? '/' : '/sign-in');
};
