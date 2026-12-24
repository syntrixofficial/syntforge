import { Routes } from '@angular/router';
import { AccountPage } from './pages/account';
import { ApprovePage } from './pages/approve';
import { DesignsPage } from './pages/designs';
import { NewDesignPage } from './pages/new-design';
import { SignInPage } from './pages/sign-in';
import { mayWrite, signedIn } from './session';

export const routes: Routes = [
  { path: '', pathMatch: 'full', component: NewDesignPage, canActivate: [mayWrite], title: 'SyntForge' },
  { path: 'sign-in', component: SignInPage, data: { mode: 'sign-in' }, title: 'Sign in, SyntForge' },
  { path: 'sign-up', component: SignInPage, data: { mode: 'sign-up' }, title: 'Get an account, SyntForge' },
  { path: 'join', component: SignInPage, data: { mode: 'join' }, title: 'Join a team, SyntForge' },
  { path: 'approve', component: ApprovePage, title: 'Account request, SyntForge' },
  { path: 'designs', component: DesignsPage, canActivate: [signedIn], title: 'Designs, SyntForge' },
  // brings the 3D viewer with it, so it is only fetched when a design is opened
  { path: 'designs/:id', loadComponent: () => import('./pages/design').then((m) => m.DesignPage), canActivate: [signedIn], title: 'Design, SyntForge' },
  { path: 'designs/:id/new-revision', component: NewDesignPage, canActivate: [signedIn], title: 'New revision, SyntForge' },
  { path: 'examples/:id', loadComponent: () => import('./pages/design').then((m) => m.DesignPage), title: 'Example design, SyntForge' },
  { path: 'start/:from', component: NewDesignPage, canActivate: [mayWrite], title: 'New design, SyntForge' },
  { path: 'account', component: AccountPage, canActivate: [signedIn], title: 'Account, SyntForge' },
  { path: '**', redirectTo: '' },
];
