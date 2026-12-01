// SPDX-License-Identifier: AGPL-3.0-only
// Starts the first-run flow after the page has loaded. A separate module on purpose: it never delays or breaks
// the app (every failure is swallowed) and index.html is the only page that loads it.
import { maybeOpenOnboarding } from './onboarding.js';

const start = () => { maybeOpenOnboarding().catch(() => {}); };
if (document.readyState === 'complete') start(); else window.addEventListener('load', start, { once: true });
