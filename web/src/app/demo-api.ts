import { LocationChangeEvent, LocationChangeListener, LocationStrategy } from '@angular/common';
import { Api, ApiError } from './api';
import { AuditEntry, Me, PackageFile, Project, ProjectRow, Review, Revision, Team, Usage } from './models';

interface DemoDesign { project: ProjectRow; revision: Revision; files: PackageFile[] }
interface DemoData { me: Me; usage: Usage; team: Team; audit: AuditEntry[]; designs: DemoDesign[] }

const READ_ONLY = 'This demo shows finished designs. Building new ones needs the SyntForge server.';

/** Serves recorded results of real builds, stored next to the page. */
export class DemoApi extends Api {
  override readonly demo = true;
  private readonly data: DemoData = JSON.parse(document.getElementById('sf-demo')!.textContent!);

  private design(id: string): DemoDesign {
    const d = this.data.designs.find((x) => x.project.id === id || x.revision.id === id);
    if (!d) throw new ApiError(404, 'This design is not part of the demo.');
    return d;
  }
  private refuse = async (): Promise<never> => { throw new ApiError(403, READ_ONLY); };

  override session = async () => ({
    me: this.data.me,
    site: { operator: '', guests: false, sign_up: false, approval: false, guest_daily_ai_usd: 0, guest_daily_builds: 0, daily_ai_usd: 0 },
  });
  override examples = async () => [];
  override projects = async () => this.data.designs.map((d) => d.project);
  override project = async (id: string): Promise<Project> => {
    const d = this.design(id);
    return { id: d.project.id, name: d.project.name, brief: d.project.brief, revisions: [d.revision] };
  };
  override revision = async (id: string) => this.design(id).revision;
  override files = async (id: string) => this.design(id).files;
  private readonly bundles = new Map<string, Promise<Record<string, { type: string; text?: string; base64?: string }>>>();
  override async file(id: string, path: string): Promise<Blob> {
    const project = this.design(id).project.id;
    if (!this.bundles.has(project)) this.bundles.set(project, fetch(`data/${project}.json`).then((r) => r.json()));
    const f = (await this.bundles.get(project)!)[path];
    if (!f) throw new ApiError(404, 'This file is left out of the demo to keep it small.');
    return new Blob([f.text ?? Uint8Array.from(atob(f.base64!), (c) => c.charCodeAt(0))], { type: f.type });
  }
  override packageUrl = () => null;
  override usage = async () => this.data.usage;
  override team = async () => this.data.team;
  override audit = async () => this.data.audit;
  override login = this.refuse;
  override signup = this.refuse;
  override join = this.refuse;
  override guest = this.refuse;
  override resend = this.refuse;
  override decide = this.refuse;
  override logout = this.refuse;
  override createProject = this.refuse;
  override createRevision = this.refuse;
  override interpret = this.refuse;
  override approve = this.refuse;
  override review = this.refuse as () => Promise<Review>;
  override invite = this.refuse;
  override removeMember = this.refuse;
}

/** Keeps the route in memory, for pages embedded where the address bar is not ours. */
export class MemoryLocation extends LocationStrategy {
  private stack: { state: unknown; url: string }[] = [{ state: null, url: '/' }];
  private listeners: LocationChangeListener[] = [];
  private get top() { return this.stack[this.stack.length - 1]; }
  override path(): string { return this.top.url; }
  override prepareExternalUrl(): string { return '#'; }
  override pushState(state: unknown, _: string, url: string): void { this.stack.push({ state, url }); }
  override replaceState(state: unknown, _: string, url: string): void { this.stack[this.stack.length - 1] = { state, url }; }
  override back(): void {
    if (this.stack.length > 1) this.stack.pop();
    this.listeners.forEach((l) => l({ type: 'popstate', state: this.top.state } as LocationChangeEvent));
  }
  override forward(): void {}
  override onPopState(l: LocationChangeListener): void { this.listeners.push(l); }
  override getBaseHref(): string { return ''; }
  override getState(): unknown { return this.top.state; }
}
