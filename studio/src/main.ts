/**
 * QWAN Studio entry point.
 * Boots the application shell into #app and renders a styled recovery card if
 * the shell cannot start.
 */

import { h } from './design/dom.js';
import { icon } from './design/icons.js';
import { Button } from './design/primitives.js';
import { applyThemeAttribute, systemTheme } from './design/tokens.js';
import { mountShell } from './shell/index.js';

function readThemeBeforeBoot(): 'dark' | 'light' {
  const current = document.documentElement.dataset.theme;
  if (current === 'light' || current === 'dark') return current;
  return systemTheme();
}

function showBootFailure(root: HTMLElement, error: unknown): void {
  applyThemeAttribute(readThemeBeforeBoot());
  const detail = error instanceof Error ? `${error.name}: ${error.message}` : String(error);
  root.replaceChildren(
    h(
      'div',
      { class: 'app-boot-failure', role: 'alert' },
      h(
        'div',
        { class: 'app-boot-failure__card' },
        h('span', { class: 'app-boot-failure__icon', 'aria-hidden': 'true' }, icon('warning', { size: 22 })),
        h('h1', { class: 'app-boot-failure__title' }, 'Studio failed to start'),
        h(
          'p',
          { class: 'app-boot-failure__copy' },
          'The application shell could not be mounted. Reload the page; if the problem persists, check that all Studio modules are being served.',
        ),
        h('code', { class: 'app-boot-failure__detail' }, detail),
        Button({
          label: 'Reload Studio',
          icon: 'refresh',
          variant: 'primary',
          onClick: () => window.location.reload(),
        }),
      ),
    ),
  );
}

function boot(): void {
  const root = document.getElementById('app');
  if (!(root instanceof HTMLElement)) {
    throw new Error('Missing #app root element in studio/index.html');
  }
  try {
    mountShell(root);
  } catch (error) {
    console.error('[QWAN Studio] failed to mount shell', error);
    showBootFailure(root, error);
  }
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', boot, { once: true });
} else {
  boot();
}
