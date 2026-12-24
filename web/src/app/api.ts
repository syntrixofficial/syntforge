import { Injectable } from '@angular/core';
import {
  AuditEntry, EXAMPLE, ExampleRow, DeviceSpec, Interpretation, PackageFile, Project, ProjectRow, Review, Revision, Role, SessionInfo, SignupRequest, Team, Usage,
} from './models';

export class ApiError extends Error {
  constructor(readonly status: number, message: string, readonly fields: { field: string; message: string }[] = []) {
    super(message);
  }
}

/** Where the server answers, when the page hosting the app is not at its root. */
const BASE = document.querySelector<HTMLElement>('app-root')?.dataset['base'] ?? '';

/** Examples are public files of the app; everything else belongs to someone. */
const place = (id: string) => (id.startsWith(EXAMPLE) ? `/examples/${id.slice(EXAMPLE.length)}` : `/revisions/${id}`);

/** The whole server surface the app uses. The demo build swaps in recorded data. */
@Injectable({ providedIn: 'root' })
export class Api {
  readonly demo: boolean = false;

  protected async request(method: string, path: string, body?: unknown): Promise<Response> {
    let r: Response;
    try {
      r = await fetch(`${BASE}/api${path}`, {
        method,
        credentials: 'same-origin',
        headers: { 'x-requested-with': 'syntforge', ...(body === undefined ? {} : { 'content-type': 'application/json' }) },
        body: body === undefined ? undefined : JSON.stringify(body),
      });
    } catch {
      throw new ApiError(0, 'The server cannot be reached. Check your connection and try again.');
    }
    if (!r.ok) {
      const e = await r.json().catch(() => ({}));
      const detail = typeof e.detail === 'string' ? e.detail : `The server answered with an error (${r.status}).`;
      throw new ApiError(r.status, detail, e.fields ?? []);
    }
    return r;
  }
  protected async json<T>(method: string, path: string, body?: unknown): Promise<T> {
    return (await this.request(method, path, body)).json();
  }

  session = () => this.json<SessionInfo>('GET', '/session');
  guest = () => this.json('POST', '/auth/guest', {});
  login = (email: string, password: string, confirm = '') => this.json('POST', '/auth/login', { email, password, confirm });
  signup = (b: { name: string; email: string; password: string; organization: string }) => this.json('POST', '/auth/signup', b);
  join = (b: { token: string; name: string; password: string }) => this.json('POST', '/auth/join', b);
  resend = () => this.json('POST', '/auth/confirm/resend', {});
  signupRequest = (token: string) => this.json<SignupRequest>('POST', '/signups/lookup', { token });
  decide = (token: string, decision: 'approved' | 'declined') => this.json('POST', '/signups/decide', { token, decision });
  logout = () => this.json('POST', '/auth/logout', {});

  projects = () => this.json<ProjectRow[]>('GET', '/projects');
  examples = () => this.json<ExampleRow[]>('GET', '/examples');
  picture = (id: string): string => `${BASE}/api${place(id)}/picture.jpg`;
  project = async (id: string): Promise<Project> => {
    if (!id.startsWith(EXAMPLE)) return this.json<Project>('GET', `/projects/${id}`);
    const e = await this.json<Revision & { brief: string }>('GET', place(id));
    return { id, name: e.spec.name, brief: e.brief, revisions: [e] };
  };
  createProject = (name: string, brief: string) => this.json<{ id: string }>('POST', '/projects', { name, brief });
  interpret = (brief: string) => this.json<Interpretation>('POST', '/interpret', { brief });
  createRevision = (project: string, spec: DeviceSpec, feature_request: string) =>
    this.json<{ id: string; number: number }>('POST', `/projects/${project}/revisions`, { spec, feature_request });
  revision = (id: string) => this.json<Revision>('GET', place(id));
  approve = (id: string, note: string) => this.json('POST', `/revisions/${id}/approve`, { note });
  review = (id: string) => this.json<Review>('POST', `/revisions/${id}/review`, {});
  files = (id: string) => this.json<PackageFile[]>('GET', `${place(id)}/files`);
  async file(id: string, path: string): Promise<Blob> {
    return (await this.request('GET', `${place(id)}/files/${path.split('/').map(encodeURIComponent).join('/')}`)).blob();
  }
  packageUrl = (id: string): string | null => `${BASE}/api${place(id)}/package.zip`;

  usage = () => this.json<Usage>('GET', '/usage');
  team = () => this.json<Team>('GET', '/team');
  invite = (email: string, role: Role) => this.json<{ link: string }>('POST', '/team/invitations', { email, role });
  removeMember = (id: string) => this.json('DELETE', `/team/members/${id}`);
  audit = () => this.json<AuditEntry[]>('GET', '/audit');
}
