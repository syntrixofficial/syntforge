import { LocationStrategy } from '@angular/common';
import { ApplicationConfig, provideBrowserGlobalErrorListeners } from '@angular/core';
import { provideRouter, withComponentInputBinding } from '@angular/router';
import { Api } from './api';
import { DemoApi, MemoryLocation } from './demo-api';
import { routes } from './app.routes';

const demo = document.getElementById('sf-demo') !== null;

export const appConfig: ApplicationConfig = {
  providers: [
    provideBrowserGlobalErrorListeners(),
    provideRouter(routes, withComponentInputBinding()),
    ...(demo ? [{ provide: Api, useClass: DemoApi }, { provide: LocationStrategy, useFactory: () => new MemoryLocation() }] : []),
  ],
};
