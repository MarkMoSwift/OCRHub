const base = document.documentElement.dataset.base;
const byId = (id) => document.getElementById(id);
const path = (relative) => base + '/api/' + relative;
const tabs = [...document.querySelectorAll('.tab')];
let csrf = '';
let activeJob = null;
let activeOutput = null;
let renderedResult = '';
let files = [];
let timer;
let sessionVersion = 0;
let viewVersion = 0;
let previewVersion = 0;
let uploading = false;

function message(text = '') {
  byId('message').textContent = text;
  byId('message').hidden = !text;
}

function showError(error) { message(error.message); }

function setActiveTab(name) {
  for (const tab of tabs) {
    const selected = tab.dataset.tab === name;
    tab.classList.toggle('active', selected);
    tab.setAttribute('aria-pressed', String(selected));
    byId('tab-' + tab.dataset.tab).classList.toggle('hidden', !selected);
  }
  byId('logsPanel').classList.toggle('hidden', name !== 'results' || !activeJob);
}

function clearPreview() {
  previewVersion++;
  activeOutput = null;
  byId('previewTitle').textContent = 'No file selected';
  byId('previewArea').textContent = '';
}

function selectJob(id) {
  viewVersion++;
  activeJob = id;
  renderedResult = '';
  clearPreview();
  for (const key of ['outputsList', 'logArea']) byId(key).replaceChildren();
  byId('downloadZipBtn').disabled = true;
  byId('remove').disabled = !id;
  setActiveTab(id ? 'results' : 'upload');
}

function renderFiles() {
  const list = byId('fileList');
  list.replaceChildren();
  files.forEach((file, index) => {
    const card = document.createElement('div');
    card.className = 'file-card';
    const name = document.createElement('div');
    name.className = 'file-name';
    name.textContent = file.name;
    const actions = document.createElement('div');
    actions.className = 'file-actions';
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'btn icon';
    remove.textContent = 'Remove';
    remove.setAttribute('aria-label', 'Remove ' + file.name);
    remove.addEventListener('click', () => {
      files.splice(index, 1);
      renderFiles();
    });
    actions.append(remove);
    card.append(name, actions);
    list.append(card);
  });
  byId('startBtn').disabled = uploading || !files.length;
}

function setSession(session) {
  sessionVersion++;
  csrf = session?.csrf || '';
  byId('work').hidden = !csrf;
  byId('logout').hidden = !csrf;
  byId('login').hidden = Boolean(csrf);
  if (!csrf) {
    clearTimeout(timer);
    selectJob(null);
    files = [];
    byId('upload').reset();
    renderFiles();
    byId('jobsList').replaceChildren();
  }
}

async function api(relative, options = {}) {
  const version = sessionVersion;
  const headers = new Headers(options.headers);
  if (csrf) headers.set('X-CSRF-Token', csrf);
  const response = await fetch(path(relative), {...options, headers});
  if (response.status === 401 && version === sessionVersion) setSession(null);
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(typeof error.detail === 'string' ? error.detail : 'Request failed');
  }
  return response;
}

function renderJobs(jobs) {
  const list = byId('jobsList');
  const buttons = new Map([...list.children].map((button) => [button.dataset.job, button]));
  jobs.forEach((job, index) => {
    const button = buttons.get(job.id) || document.createElement('button');
    if (!buttons.has(job.id)) {
      button.type = 'button';
      button.className = 'item';
      button.dataset.job = job.id;
      button.addEventListener('click', () => {
        selectJob(job.id);
        updateJobSelection();
        refreshJob().catch(showError);
      });
    }
    buttons.delete(job.id);
    const label = new Date(job.created * 1000).toLocaleString() + ' · ' + job.state;
    if (button.textContent !== label) button.textContent = label;
    if (list.children[index] !== button) list.insertBefore(button, list.children[index] || null);
  });
  for (const button of buttons.values()) button.remove();
  updateJobSelection();
}

function updateJobSelection() {
  for (const button of byId('jobsList').children) {
    const selected = button.dataset.job === activeJob;
    button.classList.toggle('active', selected);
    button.setAttribute('aria-pressed', String(selected));
  }
}

async function previewOutput(jobId, slot, name) {
  const version = viewVersion;
  const preview = ++previewVersion;
  activeOutput = slot;
  byId('previewTitle').textContent = name;
  byId('previewArea').textContent = 'Loading…';
  try {
    const text = await (await api('jobs/' + jobId + '/text/' + slot)).text();
    if (version === viewVersion && preview === previewVersion) byId('previewArea').textContent = text;
  } catch (error) {
    if (version === viewVersion && preview === previewVersion) {
      clearPreview();
      showError(error);
    }
  }
}

function renderOutputs(job) {
  if (activeOutput !== null && job.state !== 'succeeded') clearPreview();
  const rows = job.files.map(({name, slot}) => {
    const row = document.createElement('div');
    row.className = 'item';
    const label = document.createElement('span');
    label.className = 'name';
    label.textContent = name;
    row.append(label);
    if (job.state === 'succeeded') {
      const actions = document.createElement('div');
      actions.className = 'actions';
      const preview = document.createElement('button');
      preview.type = 'button';
      preview.className = 'btn';
      preview.textContent = 'Preview';
      preview.addEventListener('click', () => previewOutput(job.id, slot, name));
      const download = document.createElement('a');
      download.className = 'btn';
      download.href = path('jobs/' + job.id + '/text/' + slot + '?download=true');
      download.textContent = 'TXT';
      download.setAttribute('aria-label', 'Download TXT for ' + name);
      actions.append(preview, download);
      row.append(actions);
    }
    return row;
  });
  byId('outputsList').replaceChildren(...rows);
  byId('downloadZipBtn').disabled = job.state !== 'succeeded';
}

async function refreshJob() {
  const id = activeJob;
  if (!id) return;
  const version = viewVersion;
  try {
    const [job, logs] = await Promise.all([
      api('jobs/' + id).then((response) => response.json()),
      api('jobs/' + id + '/logs').then((response) => response.json()),
    ]);
    if (version !== viewVersion) return;
    const result = job.state + ':' + job.attempt;
    if (renderedResult !== result) {
      renderOutputs(job);
      renderedResult = result;
    }
    const lines = [logs.status, logs.error, ...logs.events].filter(Boolean).join('\n');
    if (byId('logArea').textContent !== lines) byId('logArea').textContent = lines;
  } catch (error) {
    if (version === viewVersion) throw error;
  }
}

async function refresh() {
  clearTimeout(timer);
  const version = sessionVersion;
  const selection = viewVersion;
  try {
    const jobs = await (await api('jobs')).json();
    if (version !== sessionVersion) return;
    if (selection === viewVersion && activeJob && !jobs.some((job) => job.id === activeJob)) selectJob(null);
    renderJobs(jobs);
    await refreshJob();
  } catch (error) {
    if (version === sessionVersion) showError(error);
  } finally {
    if (version === sessionVersion && csrf) {
      clearTimeout(timer);
      timer = setTimeout(refresh, 3000);
    }
  }
}

for (const tab of tabs) tab.addEventListener('click', () => setActiveTab(tab.dataset.tab));
byId('toggleSidebar').addEventListener('click', (event) => {
  const collapsed = byId('work').classList.toggle('collapsed');
  event.currentTarget.setAttribute('aria-expanded', String(!collapsed));
  event.currentTarget.textContent = collapsed ? '⟩' : '⟨';
});
byId('fileInput').addEventListener('change', (event) => {
  files = [...event.currentTarget.files];
  event.currentTarget.value = '';
  renderFiles();
});
for (const type of ['dragover', 'dragleave', 'drop']) {
  byId('dropzone').addEventListener(type, (event) => {
    event.preventDefault();
    byId('dropzone').classList.toggle('drag-over', type === 'dragover');
    if (type === 'drop') {
      files = [...event.dataTransfer.files];
      renderFiles();
    }
  });
}

byId('login').addEventListener('submit', async (event) => {
  event.preventDefault();
  message();
  const form = event.currentTarget;
  const button = form.querySelector('button');
  button.disabled = true;
  try {
    setSession(await (await api('session', {method: 'POST', headers: {
      'Content-Type': 'application/json', 'X-PrismOCR-Login': '1',
    }, body: JSON.stringify(Object.fromEntries(new FormData(form)))})).json());
    form.reset();
    await refresh();
  } catch (error) {
    showError(error);
  } finally {
    button.disabled = false;
  }
});
byId('upload').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (uploading || !files.length) return;
  message();
  const version = sessionVersion;
  const pending = files;
  const body = new FormData();
  for (const file of pending) body.append('files', file);
  uploading = true;
  renderFiles();
  try {
    const {id} = await (await api('jobs', {method: 'POST', body})).json();
    if (version !== sessionVersion) return;
    if (files === pending) files = [];
    selectJob(id);
    await refresh();
  } catch (error) {
    if (version === sessionVersion) showError(error);
  } finally {
    uploading = false;
    renderFiles();
  }
});
byId('logout').addEventListener('click', async () => {
  try {
    await api('session', {method: 'DELETE'});
    setSession(null);
    message();
  } catch (error) { showError(error); }
});
byId('remove').addEventListener('click', async () => {
  const id = activeJob;
  if (!id || !window.confirm('Delete this job and its files?')) return;
  try {
    await api('jobs/' + id, {method: 'DELETE'});
    if (activeJob === id) selectJob(null);
    if (csrf) await refresh();
  } catch (error) { showError(error); }
});
byId('downloadZipBtn').addEventListener('click', () => {
  if (activeJob) window.location.assign(path('jobs/' + activeJob + '/download'));
});

setActiveTab('upload');
api('session').then((response) => response.json()).then((session) => {
  setSession(session);
  return refresh();
}).catch(() => setSession(null));
