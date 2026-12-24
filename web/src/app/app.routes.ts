import { Routes } from '@angular/router';
import { AccountPage } from './pages/account';
import { DesignPage } from './pages/design';
import { DesignsPage } from './pages/designs';
import { NewDesignPage } from './pages/new-design';
import { SignInPage } from './pages/sign-in';
import { signedIn } from './session';

export const routes: Routes = [
  { path: 'sign-in', component: SignInPage, data: { mode: 'sign-in' }, title: 'Sign in, SyntForge' },
  { path: 'sign-up', component: SignInPage, data: { mode: 'sign-up' }, title: 'Create an account, SyntForge' },
  { path: 'join', component: SignInPage, data: { mode: 'join' }, title: 'Join a team, SyntForge' },
  { path: '', component: DesignsPage, canActivate: [signedIn], title: 'Designs, SyntForge' },
  { path: 'new', component: NewDesignPage, canActivate: [signedIn], title: 'New design, SyntForge' },
  { path: 'designs/:id', component: DesignPage, canActivate: [signedIn], title: 'Design, SyntForge' },
  { path: 'designs/:id/new-revision', component: NewDesignPage, canActivate: [signedIn], title: 'New revision, SyntForge' },
  { path: 'account', component: AccountPage, canActivate: [signedIn], title: 'Account, SyntForge' },
  { path: '**', redirectTo: '' },
];
