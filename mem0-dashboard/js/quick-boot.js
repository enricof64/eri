// SPDX-License-Identifier: AGPL-3.0-only
/* SPEC §560: the quick bar of the ERI Chat desktop app. The shell opens `/chat.html?quick=bar`; this classic, blocking
 * script (CSP `script-src 'self'` forbids inline ones, same reason as theme-boot.js) marks the page before the first
 * paint so chat-quick.css hides the chat's furniture without a flash. Any other URL is left alone. */
(function () {
  try {
    if (/[?&]quick=bar(&|$)/.test(location.search)) {
      var el = document.documentElement;
      el.setAttribute('data-quick', 'bar');
      // macOS draws a blurred layer behind the window (the app), so the page can be more see-through there
      if (/Mac/.test(navigator.platform || '')) el.setAttribute('data-quick-fx', 'blur');
    }
  } catch (e) { /* a page without the bar is still a working chat */ }
})();
