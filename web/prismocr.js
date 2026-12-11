const base = document.documentElement.dataset.base;
const byId = (id) => document.getElementById(id);
const path = (relative) => base + '/api/' + relative;
const tabs = [...document.querySelectorAll('.tab')];
let csrf = '';
let isAdmin = false;
let activeJob = null;
let activeOutput = null;
let previewText = null;
let renderedResult = '';
let files = [];
let timer;
let sessionVersion = 0;
let viewVersion = 0;
let previewVersion = 0;
let uploading = false;
const clipboardImageExtensions = new Map([['image/png', 'png'], ['image/jpeg', 'jpg']]);

const themePicker = byId('themePicker');
const themeButton = themePicker.querySelector('summary');
const themeChoices = [...themePicker.querySelectorAll('input[name="theme"]')];
const systemDark = matchMedia('(prefers-color-scheme: dark)');
const themeStorageKey = 'ocrhub:theme:' + base;
let theme = 'auto';
try {
  const saved = localStorage.getItem(themeStorageKey);
  if (themeChoices.some((choice) => choice.value === saved)) theme = saved;
} catch {
  // Browsers that block storage can still change the theme for this page.
}

function applyTheme() {
  const appearance = theme === 'auto' ? (systemDark.matches ? 'night' : 'day') : theme;
  document.documentElement.dataset.appearance = appearance;
  for (const choice of themeChoices) choice.checked = choice.value === theme;
}

themePicker.addEventListener('change', ({target}) => {
  theme = target.value;
  applyTheme();
  try {
    localStorage.setItem(themeStorageKey, theme);
  } catch {
    // The active choice still applies until the page is reopened.
  }
  themePicker.open = false;
  themeButton.focus();
});
themePicker.addEventListener('keydown', (event) => {
  if (event.key !== 'Escape' || !themePicker.open) return;
  event.preventDefault();
  themePicker.open = false;
  themeButton.focus();
});
document.addEventListener('click', (event) => {
  if (!themePicker.contains(event.target)) themePicker.open = false;
});
systemDark.addEventListener('change', applyTheme);
applyTheme();

function message(text = '') {
  byId('message').textContent = text;
  byId('message').hidden = !text;
}

function showError(error) { message(error.message); }

function hideInviteCode() {
  byId('inviteCode').value = '';
  byId('inviteSecret').hidden = true;
}

function hideApiKey() {
  byId('newApiKey').value = '';
  byId('apiKeySecret').hidden = true;
}

function setActiveTab(name) {
  if (name !== 'admin') hideInviteCode();
  if (name !== 'keys') hideApiKey();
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
  previewText = null;
  byId('previewTitle').textContent = 'No file selected';
  renderPreviewText();
}

function renderPreviewText() {
  let nextPage = 1;
  const text = previewText ?? '';
  byId('previewArea').textContent = byId('includePageNumbers').checked ? text :
    text.replace(/(^|\r?\n\r?\n)--- Page ([1-9]\d*) ---\r?\n/g, (line, separator, page) => {
      if (Number(page) !== nextPage) return line;
      nextPage++;
      return separator;
    });
  byId('copyPreview').disabled = !byId('previewArea').textContent.trim();
  byId('copyStatus').hidden = true;
}

byId('includePageNumbers').addEventListener('change', () => {
  if (previewText !== null) renderPreviewText();
});
byId('copyPreview').addEventListener('click', async () => {
  const area = byId('previewArea');
  const version = previewVersion;
  if (byId('copyPreview').disabled) return;
  const status = byId('copyStatus');
  try {
    await navigator.clipboard.writeText(area.textContent);
    if (version !== previewVersion) return;
    status.textContent = 'Copied.';
  } catch {
    if (version !== previewVersion) return;
    const selection = window.getSelection();
    const range = document.createRange();
    range.selectNodeContents(area);
    selection.removeAllRanges();
    selection.addRange(range);
    status.textContent = 'Text selected. Press Ctrl+C or ⌘C to copy.';
  }
  status.hidden = false;
});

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
  isAdmin = session?.role === 'admin';
  byId('adminTab').hidden = !isAdmin;
  byId('redeemInvite').hidden = true;
  byId('redeemInvite').reset();
  hideInviteCode();
  hideApiKey();
  byId('createApiKey').reset();
  for (const id of ['invitations', 'accounts', 'apiKeys']) byId(id).replaceChildren();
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
  previewText = null;
  renderPreviewText();
  byId('previewTitle').textContent = name;
  byId('previewArea').textContent = 'Loading…';
  try {
    const text = await (await api('jobs/' + jobId + '/text/' + slot)).text();
    if (version === viewVersion && preview === previewVersion) {
      previewText = text;
      renderPreviewText();
    }
  } catch (error) {
    if (version === viewVersion && preview === previewVersion) {
      clearPreview();
      showError(error);
    }
  }
}

function renderOutputs(job) {
  if (activeOutput !== null && job.state !== 'succeeded') clearPreview();
  const rows = job.files.map(({name, slot, searchable_pdf: searchablePdf}) => {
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
      if (searchablePdf) {
        const pdf = document.createElement('a');
        pdf.className = 'btn';
        pdf.href = path('jobs/' + job.id + '/searchable-pdf/' + slot);
        pdf.textContent = 'Searchable PDF';
        pdf.setAttribute('aria-label', 'Download searchable PDF for ' + name);
        actions.append(pdf);
      }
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
      const firstFile = job.files[0];
      if (job.state === 'succeeded' && activeOutput === null && firstFile) {
        void previewOutput(job.id, firstFile.slot, firstFile.name);
      }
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
    if (selection === viewVersion && activeJob && !jobs.some((job) => job.id === activeJob)) {
      const openTab = tabs.find((tab) => tab.getAttribute('aria-pressed') === 'true')?.dataset.tab;
      selectJob(null);
      if (openTab === 'admin' || openTab === 'keys') setActiveTab(openTab);
    }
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

for (const tab of tabs) {
  tab.addEventListener('click', () => {
    setActiveTab(tab.dataset.tab);
    if (tab.dataset.tab === 'admin') refreshAdmin().catch(showError);
    if (tab.dataset.tab === 'keys') refreshApiKeys().catch(showError);
  });
}
byId('toggleSidebar').addEventListener('click', (event) => {
  const collapsed = byId('work').classList.toggle('collapsed');
  event.currentTarget.setAttribute('aria-expanded', String(!collapsed));
  event.currentTarget.textContent = collapsed ? '⟩' : '⟨';
});
function uploadIsOpen() {
  return Boolean(csrf) && !byId('tab-upload').classList.contains('hidden');
}

function addClipboardImages(images) {
  const pasted = images.map((image, index) => new File(
    [image], `clipboard-${Date.now()}-${index + 1}.${clipboardImageExtensions.get(image.type)}`,
    {type: image.type}
  ));
  files = [...files, ...pasted];
  renderFiles();
  message();
}

byId('pasteImage').addEventListener('click', async (event) => {
  if (!uploadIsOpen()) return;
  const button = event.currentTarget;
  const version = sessionVersion;
  const fallback = 'Use Ctrl+V or ⌘V on the Upload page to paste an image.';
  if (!navigator.clipboard?.read) {
    message(fallback);
    return;
  }
  button.disabled = true;
  try {
    const items = await navigator.clipboard.read();
    const images = [];
    for (const item of items) {
      const type = item.types.find((type) => clipboardImageExtensions.has(type));
      if (type) images.push(await item.getType(type));
    }
    if (version !== sessionVersion || !uploadIsOpen()) return;
    if (images.length) addClipboardImages(images);
    else message('Copy a PNG or JPEG image and try again.');
  } catch {
    if (version === sessionVersion && uploadIsOpen()) message(fallback);
  } finally {
    button.disabled = false;
  }
});

document.addEventListener('paste', (event) => {
  if (!uploadIsOpen() || event.target.closest?.('input, textarea, [contenteditable]:not([contenteditable="false"])')) return;
  const images = [...(event.clipboardData?.files ?? [])].filter(
    (file) => clipboardImageExtensions.has(file.type)
  );
  if (!images.length) return;
  event.preventDefault();
  addClipboardImages(images);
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

function jsonRequest(method, fields, verification = {}) {
  return {method, headers: {'Content-Type': 'application/json', ...verification}, body: JSON.stringify(fields)};
}

function loginMode(enroll) {
  message();
  byId('login').hidden = enroll;
  byId('redeemInvite').hidden = !enroll;
  byId(enroll ? 'login' : 'redeemInvite').reset();
}

byId('showInvite').addEventListener('click', () => loginMode(true));
byId('showLogin').addEventListener('click', () => loginMode(false));
byId('redeemInvite').addEventListener('submit', async (event) => {
  event.preventDefault();
  message();
  const form = event.currentTarget;
  const button = form.querySelector('button[type=submit]');
  button.disabled = true;
  try {
    const fields = Object.fromEntries(new FormData(form));
    fields.code = fields.code.trim();
    await api('invitations/redeem', jsonRequest('POST', fields, {'X-PrismOCR-Login': '1'}));
    loginMode(false);
    byId('login').elements.login.value = fields.login;
    byId('login').elements.password.focus();
    message('Account created. Sign in with your new password.');
  } catch (error) {
    showError(error);
  } finally {
    button.disabled = false;
  }
});

function adminRow(text, action, method, endpoint, fields = {}) {
  const row = document.createElement('li');
  const description = document.createElement('span');
  description.textContent = text;
  row.append(description);
  if (action) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn';
    button.textContent = action;
    button.addEventListener('click', async () => {
      button.disabled = true;
      message();
      try {
        await api(endpoint, jsonRequest(method, fields));
        await refreshAdmin();
      } catch (error) {
        showError(error);
      } finally {
        button.disabled = false;
      }
    });
    row.append(button);
  }
  return row;
}

function counts(values) {
  return Object.entries(values).map(([key, count]) => count + ' ' + key.replaceAll('_', ' ')).join(', ');
}

async function refreshApiKeys() {
  const version = sessionVersion;
  const keys = await (await api('keys')).json();
  if (version !== sessionVersion) return;
  byId('apiKeysEmpty').hidden = keys.length !== 0;
  byId('apiKeys').replaceChildren(...keys.map((key) => {
    const row = document.createElement('li');
    const form = document.createElement('form');
    form.className = 'admin-form';
    const name = document.createElement('input');
    name.value = key.name;
    name.maxLength = 80;
    name.required = true;
    name.setAttribute('aria-label', 'API key name');
    const rename = document.createElement('button');
    rename.className = 'btn';
    rename.textContent = 'Rename';
    const revoke = document.createElement('button');
    revoke.type = 'button';
    revoke.className = 'btn';
    revoke.textContent = 'Revoke';
    revoke.disabled = key.status !== 'active';
    const endpoint = 'keys/' + encodeURIComponent(key.id);
    async function change(method, fields) {
      rename.disabled = true;
      revoke.disabled = true;
      try {
        await api(endpoint, jsonRequest(method, fields));
        if (version === sessionVersion) await refreshApiKeys();
      } catch (error) {
        if (version === sessionVersion) showError(error);
      } finally {
        rename.disabled = false;
        revoke.disabled = key.status !== 'active';
      }
    }
    form.addEventListener('submit', (event) => {
      event.preventDefault();
      change('PATCH', {name: name.value});
    });
    revoke.addEventListener('click', () => {
      if (window.confirm('Revoke this API key?')) change('DELETE', {});
    });
    const details = document.createElement('span');
    const date = (time) => new Date(time * 1000).toLocaleString();
    details.textContent = `${key.prefix}… · ${key.scopes.join(', ')} · ${key.status} · expires ${date(key.expires)}` +
      ` · ${key.last_used ? 'last used ' + date(key.last_used) : 'never used'}`;
    form.append(name, rename, revoke);
    row.append(form, details);
    return row;
  }));
}

byId('hideApiKey').addEventListener('click', hideApiKey);
byId('createApiKey').addEventListener('submit', async (event) => {
  event.preventDefault();
  hideApiKey();
  message();
  const version = sessionVersion;
  const form = event.currentTarget;
  const button = form.querySelector('button');
  const fields = new FormData(form);
  button.disabled = true;
  try {
    const key = await (await api('keys', jsonRequest('POST', {
      name: fields.get('name'), expires_in_days: Number(fields.get('expires_in_days')), scopes: fields.getAll('scope'),
    }))).json();
    if (version !== sessionVersion) return;
    form.reset();
    if (byId('keysTab').getAttribute('aria-pressed') === 'true') {
      const input = byId('newApiKey');
      input.value = key.key;
      byId('apiKeySecret').hidden = false;
      input.focus();
      input.select();
    }
    await refreshApiKeys();
  } catch (error) {
    if (version === sessionVersion) showError(error);
  } finally {
    button.disabled = false;
  }
});

async function refreshAdmin() {
  if (!isAdmin) return;
  const version = sessionVersion;
  const [accounts, invitations] = await Promise.all(['accounts', 'invitations'].map(async (resource) =>
    (await api('admin/' + resource)).json()));
  if (!isAdmin || version !== sessionVersion) return;
  byId('accounts').replaceChildren(...accounts.map((account) => {
    const endpoint = 'admin/accounts/' + encodeURIComponent(account.id);
    const state = account.enabled ? 'active' : 'disabled';
    const jobCounts = counts(account.jobs) || 'no jobs';
    const errors = counts(account.errors);
    const label = account.login + ' · ' + account.role + ' · ' + state + ' · ' +
      jobCounts + ' · ' + account.files + ' files' + (errors ? ' · ' + errors : '');
    return adminRow(label, account.role === 'user' && (account.enabled ? 'Disable' : 'Enable'),
      'PATCH', endpoint, {enabled: !account.enabled});
  }));
  byId('invitations').replaceChildren(...invitations.map((invite) => {
    const expires = new Date(invite.expires * 1000).toLocaleString();
    return adminRow(invite.login + ' · ' + invite.status + ' · expires ' + expires,
      invite.status === 'pending' && 'Revoke', 'DELETE', 'admin/invitations/' + encodeURIComponent(invite.id));
  }));
}

byId('refreshAdmin').addEventListener('click', () => refreshAdmin().catch(showError));
byId('issueInvite').addEventListener('submit', async (event) => {
  event.preventDefault();
  message();
  hideInviteCode();
  const version = sessionVersion;
  const form = event.currentTarget;
  const button = form.querySelector('button');
  button.disabled = true;
  try {
    const fields = Object.fromEntries(new FormData(form));
    const invite = await (await api('admin/invitations', jsonRequest('POST', fields))).json();
    if (version !== sessionVersion || !isAdmin) return;
    byId('inviteCode').value = invite.code;
    byId('inviteSecret').hidden = false;
    if (byId('adminTab').getAttribute('aria-pressed') === 'true') {
      byId('inviteCode').focus();
      byId('inviteCode').select();
    }
    form.reset();
    await refreshAdmin();
  } catch (error) {
    showError(error);
  } finally {
    button.disabled = false;
  }
});

byId('login').addEventListener('submit', async (event) => {
  event.preventDefault();
  message();
  const form = event.currentTarget;
  const button = form.querySelector('button');
  button.disabled = true;
  try {
    const fields = Object.fromEntries(new FormData(form));
    const session = await api('session', jsonRequest('POST', fields, {'X-PrismOCR-Login': '1'}));
    setSession(await session.json());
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
