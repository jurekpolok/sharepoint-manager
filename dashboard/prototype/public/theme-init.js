// Apply the saved light or dark mode before first paint. HeroUI and a theme stylesheet switch on .dark and [data-theme].
// A file, not an inline script: the backend's Content-Security-Policy allows scripts from the app's own origin only.
(function () {
  var pref = 'system';
  try { pref = localStorage.getItem('spm-theme') || 'system'; } catch (e) {}
  var dark = pref === 'dark' || (pref === 'system' && window.matchMedia('(prefers-color-scheme: dark)').matches);
  document.documentElement.classList.toggle('dark', dark);
  document.documentElement.setAttribute('data-theme', dark ? 'dark' : 'light');
})();
