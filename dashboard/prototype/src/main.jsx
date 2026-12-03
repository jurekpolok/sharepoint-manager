import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { loadConfig } from './lib/config.js';
import { loadData } from './data/index.js';
import { applyTheme } from './lib/store.js';
import './styles/app.css';

applyTheme();
// The config picks the theme, the locale and the data source; the data loads before the app's modules, which read
// it at import (lib/derived.js).
const root = createRoot(document.getElementById('app'));
root.render(<main className="load-problem" aria-busy="true"><p>Loading SharePoint Manager…</p></main>);

function Problem({ status, message }) {
  const signIn = status === 401;
  return (
    <main className="load-problem" role="alert">
      <h1>{signIn ? 'Sign in to SharePoint Manager' : status === 403 ? 'No access' : 'The data couldn’t be loaded'}</h1>
      <p>{message}</p>
      {signIn ? <p><a href="/.auth/login/aad?post_login_redirect_uri=/">Sign in</a></p> : <p><a href="">Try again</a></p>}
    </main>
  );
}

loadConfig()
  .then(() => loadData())
  .then(() => import('./App.jsx'))
  .then(({ default: App }) => root.render(<StrictMode><App /></StrictMode>))
  .catch((err) => {
    console.error(err);
    root.render(<Problem status={err.status} message={err.status ? err.message : 'Check your connection and try again.'} />);
  });
