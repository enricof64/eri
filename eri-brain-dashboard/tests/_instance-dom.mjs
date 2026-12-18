// SPDX-License-Identifier: MPL-2.0
// Just enough of a browser for the settings modules to be imported in node and for their pure string builders to run.
export function installDomStub() {
  if (globalThis.document) return;
  const el = () => ({ style: {}, classList: { add() {}, remove() {}, toggle() {} }, addEventListener() {}, appendChild() {}, setAttribute() {}, remove() {}, querySelector: () => null, querySelectorAll: () => [] });
  globalThis.document = { createElement: el, getElementById: () => null, querySelector: () => null, querySelectorAll: () => [], addEventListener() {}, body: el(), documentElement: el(), readyState: 'complete', cookie: '' };
  globalThis.window = globalThis.window || globalThis;
  globalThis.localStorage = globalThis.localStorage || { getItem: () => null, setItem() {}, removeItem() {} };
  globalThis.location = globalThis.location || { search: '', hash: '', href: 'http://localhost/', origin: 'http://localhost', reload() {} };
}
