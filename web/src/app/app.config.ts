import { LocationStrategy } from '@angular/common';
import { ApplicationConfig, provideBrowserGlobalErrorListeners } from '@angular/core';
import { provideRouter, withComponentInputBinding, withHashLocation, withInMemoryScrolling } from '@angular/router';
import { Api } from './api';
import { DemoApi, MemoryLocation } from './demo-api';
import { routes } from './app.routes';

const demo = document.getElementById('sf-demo') !== null;

export const appConfig: ApplicationConfig = {
  providers: [
    provideBrowserGlobalErrorListeners(),
    // Routes live behind the #, so any static page can host the app without rewriting its addresses.
    provideRouter(routes, withComponentInputBinding(), withHashLocation(), withInMemoryScrolling({ scrollPositionRestoration: 'enabled' })),
    ...(demo ? [{ provide: Api, useClass: DemoApi }, { provide: LocationStrategy, useFactory: () => new MemoryLocation() }] : []),
  ],
};
