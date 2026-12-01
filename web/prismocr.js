const base = document.documentElement.dataset.base;
const byId = (id) => document.getElementById(id);
const path = (relative) => `${base}/api/${relative}`;
let csrf = '';
let active = null;
let timer;

function setSession(session) {
  csrf = session?.csrf || '';
  for (const id of ['work', 'logout']) byId(id).hidden = !csrf;
  byId('login').hidden = Boolean(csrf);
  if (!csrf) {
    clearTimeout(timer);
    active = null;
    for (const id of ['jobs', 'outputs', 'preview']) byId(id).replaceChildren();
    byId('selected').hidden = true;
  }
}

async function api(relative, options = {}) {
  const headers = new Headers(options.headers);
  if (csrf) headers.set('X-CSRF-Token', csrf);
  const response = await fetch(path(relative), {...options, headers});
  if (response.status === 401) setSession(null);
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(typeof error.detail === 'string' ? error.detail : 'Request failed');
  }
  return response;
}

function showError(error) { byId('message').textContent = error.message; }

async function refresh() {
  clearTimeout(timer);
  try {
    const jobs = await (await api('jobs')).json();
    if (!csrf) return;
    byId('jobs').replaceChildren(...jobs.map((job) => {
      const item = document.createElement('li');
      const button = document.createElement('button');
      button.className = 'btn';
      button.textContent = `${new Date(job.created * 1000).toLocaleString()} · ${job.state}`;
      button.addEventListener('click', () => select(job.id).catch(showError));
      item.append(button);
      return item;
    }));
    if (active) await select(active, false);
  } catch (error) { if (csrf) showError(error); }
  if (csrf) timer = setTimeout(refresh, 3000);
}

async function select(id, reset = true) {
  active = id;
  if (reset) byId('preview').textContent = '';
  const job = await (await api(`jobs/${id}`)).json();
  if (!csrf || active !== id) return;
  byId('selected').hidden = false;
  byId('state').textContent = job.error ? `${job.state} · ${job.error}` : job.state;
  byId('zip').hidden = job.state !== 'succeeded';
  byId('zip').href = path(`jobs/${id}/download`);
  byId('outputs').replaceChildren(...job.files.map(({name, slot}) => {
    const row = document.createElement('li');
    row.textContent = name;
    if (job.state === 'succeeded') {
      const button = document.createElement('button');
      button.className = 'btn';
      button.textContent = 'Preview';
      button.addEventListener('click', async () => {
        try {
          const text = await (await api(`jobs/${id}/text/${slot}`)).text();
          if (csrf && active === id) byId('preview').textContent = text;
        } catch (error) { showError(error); }
      });
      const download = document.createElement('a');
      download.href = path(`jobs/${id}/text/${slot}?download=true`);
      download.textContent = 'Download TXT';
      row.append(' ', button, ' ', download);
    }
    return row;
  }));
}

byId('login').addEventListener('submit', async (event) => {
  event.preventDefault();
  byId('message').textContent = '';
  const form = event.currentTarget;
  try {
    setSession(await (await api('session', {method: 'POST', headers: {
      'Content-Type': 'application/json', 'X-PrismOCR-Login': '1',
    }, body: JSON.stringify(Object.fromEntries(new FormData(form)))})).json());
    form.reset();
    await refresh();
  } catch (error) { showError(error); }
});
byId('upload').addEventListener('submit', async (event) => {
  event.preventDefault();
  const form = event.currentTarget;
  try {
    const {id} = await (await api('jobs', {method: 'POST', body: new FormData(form)})).json();
    form.reset();
    await select(id);
    await refresh();
  } catch (error) { showError(error); }
});
byId('logout').addEventListener('click', async () => {
  try { await api('session', {method: 'DELETE'}); setSession(null); } catch (error) { showError(error); }
});
byId('remove').addEventListener('click', async () => {
  const id = active;
  if (!id || !window.confirm('Delete this job and its files?')) return;
  try {
    await api(`jobs/${id}`, {method: 'DELETE'});
    active = null;
    byId('selected').hidden = true;
    byId('preview').replaceChildren();
    await refresh();
  } catch (error) { showError(error); }
});
api('session').then((result) => result.json()).then((session) => {
  setSession(session);
  return refresh();
}).catch(() => setSession(null));
