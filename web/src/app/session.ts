import { Injectable, computed, inject, signal } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { Api } from './api';
import { Me } from './models';

@Injectable({ providedIn: 'root' })
export class Session {
  private readonly api = inject(Api);
  readonly me = signal<Me | null>(null);
  readonly canEdit = computed(() => (this.me()?.role ?? 'viewer') !== 'viewer');
  readonly isOwner = computed(() => this.me()?.role === 'owner');

  async load(): Promise<Me | null> {
    if (!this.me()) this.me.set(await this.api.me().catch(() => null));
    return this.me();
  }
  async end(): Promise<void> {
    await this.api.logout().catch(() => undefined);
    this.me.set(null);
  }
}

export const signedIn: CanActivateFn = async () => {
  const session = inject(Session), router = inject(Router);
  return (await session.load()) ? true : router.parseUrl('/sign-in');
};
