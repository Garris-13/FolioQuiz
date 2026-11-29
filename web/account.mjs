const $ = id => document.getElementById(id);
const roles = {admin: '管理员', user: '普通用户'};
let api, user = null, authBusy = false, reloading = false;

function make(tag, text, className) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (className) el.className = className;
  return el;
}

function when(iso) {
  return iso ? new Date(iso).toLocaleString('zh-CN', {timeZone: 'Asia/Shanghai'}) : '—';
}

function browser(agent) {
  for (const [pattern, name] of [[/Edg\//, 'Edge'], [/Chrome\//, 'Chrome'], [/Firefox\//, 'Firefox'], [/Safari\//, 'Safari']])
    if (pattern.test(agent)) return name;
  return agent ? '其他客户端' : '未知客户端';
}

async function post(url, payload) {
  return (await api.request(url, api.options(payload || {}))).json();
}

function values(form) {
  return Object.fromEntries(new FormData(form));
}

function confirmed(data, field = 'password') {
  if (data[field] !== data.confirm) throw Error('两次输入的密码不一致。');
  return data;
}

function authNotice(text, error = false) {
  const box = $('auth-notice');
  box.hidden = !text;
  box.textContent = text;
  box.className = 'notice' + (error ? ' error' : '');
}

async function authAction(work) {
  if (authBusy) return;
  authBusy = true;
  const buttons = [...document.querySelectorAll('#auth-screen button')];
  buttons.forEach(b => { b.disabled = true; });
  try { await work(); }
  catch (e) { authNotice(e instanceof TypeError ? '无法连接本机服务，请检查启动窗口是否仍在运行。' : e.message, true); }
  finally {
    authBusy = false;
    buttons.forEach(b => { b.disabled = false; });
    if (!$('register-form').hidden) refreshStatus().catch(() => {});
  }
}

function showPanel(name) {
  const titles = {login: '登录课件研习', register: '创建账号', recover: '找回密码'};
  $('auth-title').textContent = titles[name] || '账号安全';
  document.querySelector('.auth-tabs').hidden = !name;
  for (const tab of document.querySelectorAll('[data-auth]')) tab.setAttribute('aria-selected', String(tab.dataset.auth === name));
  for (const form of document.querySelectorAll('[data-panel]')) form.hidden = form.dataset.panel !== name;
  $('force-password-form').hidden = true;
  $('recovery-reveal').hidden = true;
  authNotice('');
  if (name === 'register') refreshStatus().catch(() => authNotice('无法读取注册名额，请检查本机服务。', true));
}

async function refreshStatus() {
  const s = await (await api.request('/api/auth/status')).json();
  const full = !s.remaining;
  $('register-capacity').textContent = !s.registration_open ? '管理员已暂停新用户注册。'
    : `已注册 ${s.users} / ${s.limit} 人，剩余 ${s.remaining} 个名额。` + (full ? '请联系管理员提高上限。' : '');
  $('register-capacity').className = 'small' + (full ? ' error-text' : ' muted');
  $('register-form').querySelector('[type=submit]').disabled = full;
}

function reveal(code, next) {
  showPanel(null);
  $('recovery-code').textContent = code;
  $('recovery-reveal').hidden = false;
  $('recovery-done').onclick = () => { $('recovery-code').textContent = ''; next(); };
}

function avatarUrl(next = user) {
  return next?.has_avatar ? `/api/account/avatar?v=${next.avatar_version || Date.now()}` : '';
}

function paintAvatar(next = user) {
  const initial = (next?.username || '?').trim().slice(0, 1).toUpperCase() || '?';
  const url = avatarUrl(next);
  for (const [imgId, textId] of [['identity-avatar', 'identity-initial'], ['account-avatar', 'account-initial']]) {
    const img = $(imgId), text = $(textId);
    if (!img || !text) continue;
    text.textContent = initial;
    if (url) {
      img.hidden = false;
      text.hidden = true;
      if (img.getAttribute('src') !== url) img.src = url;
    } else {
      img.removeAttribute('src');
      img.hidden = true;
      text.hidden = false;
    }
  }
  const remove = $('avatar-remove');
  if (remove) remove.disabled = !next?.has_avatar;
  const hint = $('avatar-hint');
  if (hint) hint.textContent = next?.has_avatar ? '已保存处理后的圆形头像，可在左侧导航栏查看。' : '尚未设置头像，将显示用户名首字。';
}

function enter(next) {
  user = next;
  for (const form of document.querySelectorAll('#auth-screen form')) form.reset();
  if (user.must_change) {
    document.body.classList.add('signed-out');
    showPanel(null);
    $('force-password-form').hidden = false;
    return;
  }
  document.body.classList.remove('signed-out');
  $('identity-name').textContent = user.username;
  $('identity-role').textContent = roles[user.role] || user.role;
  $('nav-admin').hidden = user.role !== 'admin';
  paintAvatar(user);
  api.onSignedIn(user);
}

async function logout() {
  try { await api.request('/api/auth/logout', {method: 'POST'}); } catch { /* already signed out */ }
  location.replace('/');
}

export function expired() {
  if (reloading) return;
  reloading = true;
  location.reload();
}

export function currentUser() {
  return user;
}

export async function boot() {
  try {
    const response = await fetch('/api/auth/me');
    if (response.ok) { enter((await response.json()).user); return; }
  } catch { /* fall through to the sign-in form */ }
  showPanel('login');
}

export async function loadAccount() {
  const data = await (await api.request('/api/account')).json();
  user = data.user;
  paintAvatar(user);
  const info = $('account-info');
  info.replaceChildren();
  for (const [label, value] of [['用户名', data.user.username], ['角色', roles[data.user.role]], ['注册时间', when(data.user.created)],
    ['本次登录', when(data.user.last_login)], ['上次登录', when(data.user.previous_login)], ['密码修改时间', when(data.user.password_changed)],
    ['头像', data.user.has_avatar ? '已设置' : '未设置']]) {
    info.append(make('dt', label), make('dd', value));
  }
  $('recovery-status').textContent = data.user.has_recovery ? '已设置恢复码。忘记密码时可凭恢复码自助重设。' : '尚未设置恢复码，建议立即生成并妥善保存。';
  $('recovery-status').className = 'small' + (data.user.has_recovery ? '' : ' error-text');
  $('session-list').replaceChildren(...data.sessions.map(s => make('div',
    `${s.current ? '当前浏览器 · ' : ''}${browser(s.agent)} · 登录于 ${when(s.started)} · 最近活动 ${when(s.last_seen)}`, 'list-row')));
  $('revoke-sessions').disabled = data.sessions.length < 2;
  $('event-list').replaceChildren(...(data.events.length ? data.events.map(e => make('div',
    `${when(e.time)} · ${e.label}${e.detail ? '（' + e.detail + '）' : ''}`, 'list-row')) : [make('p', '暂无记录。', 'muted')]));
}

function renderAdmin(data) {
  const r = data.registration;
  $('registration-usage').textContent = `已注册 ${r.users} / ${r.limit} 人，${r.registration_open ? '注册开放中' : '注册已暂停'}；系统允许的最大上限为 ${r.hard_limit} 人。`;
  const form = $('registration-form');
  form.elements.limit.value = r.limit;
  form.elements.limit.min = Math.max(1, r.users);
  form.elements.limit.max = r.hard_limit;
  form.elements.open.checked = r.registration_open;
  const list = $('user-list');
  list.replaceChildren();
  for (const u of data.users) {
    const row = make('div', undefined, 'user-row');
    const title = make('div');
    title.append(make('strong', u.username));
    const badges = make('span', undefined, 'badges');
    if (u.role === 'admin') badges.append(make('span', '管理员', 'badge'));
    if (u.status !== 'active') badges.append(make('span', '已停用', 'badge warn'));
    if (u.locked) badges.append(make('span', '临时锁定', 'badge warn'));
    if (u.must_change) badges.append(make('span', '待修改密码', 'badge warn'));
    if (u.id === user?.id) badges.append(make('span', '当前账号', 'badge'));
    title.append(badges);
    row.append(title, make('p', `注册 ${when(u.created)} · 最近登录 ${when(u.last_login)} · 课件版本 ${u.versions} · 练习历史 ${u.history}`, 'small muted'));
    if (u.id !== user?.id) row.append(manager(u));
    list.append(row);
  }
}

function manager(u) {
  const box = make('details');
  box.append(make('summary', '管理此账号'));
  const tools = make('div', undefined, 'user-admin');
  const toggle = make('button', u.status === 'active' ? '停用账号' : '启用账号');
  toggle.type = 'button';
  toggle.onclick = () => api.action(async () => {
    renderAdmin(await post(`/api/admin/users/${u.id}/status`, {enabled: u.status !== 'active'}));
    api.notice(`${u.username} 已${u.status === 'active' ? '停用，其登录已失效' : '启用'}。`);
  });
  const label = make('label', '你的管理员密码');
  const password = make('input');
  Object.assign(password, {type: 'password', autocomplete: 'current-password', maxLength: 128});
  label.append(password);
  const reset = make('button', '重置密码');
  reset.type = 'button';
  reset.onclick = () => api.action(async () => {
    if (!password.value) throw Error('请先输入你的管理员密码。');
    if (!window.confirm(`重置 ${u.username} 的密码？该账号保存的 API Key 将被清除，需要本人重新填写。`)) return;
    const data = await post(`/api/admin/users/${u.id}/reset`, {password: password.value});
    renderAdmin(data);
    const output = $('admin-result');
    output.hidden = false;
    output.replaceChildren(make('span', `${u.username} 的临时密码（只显示这一次，请当面告知本人，登录后需立即修改）：`), make('code', data.temporary_password, 'recovery-code'));
  });
  const remove = make('button', '删除账号', 'danger');
  remove.type = 'button';
  remove.onclick = () => api.action(async () => {
    if (!password.value) throw Error('请先输入你的管理员密码。');
    if (!window.confirm(`永久删除 ${u.username} 及其课件库、练习历史、调用记录和 API Key？此操作无法恢复。`)) return;
    renderAdmin(await post(`/api/admin/users/${u.id}/delete`, {password: password.value}));
    api.notice(`已删除 ${u.username}，释放 1 个注册名额。`);
  });
  tools.append(toggle, label, reset, remove);
  box.append(tools);
  return box;
}

export async function loadAdmin() {
  $('admin-result').hidden = true;
  renderAdmin(await (await api.request('/api/admin/overview')).json());
}

export function setupAccounts(hooks) {
  api = hooks;
  for (const tab of document.querySelectorAll('[data-auth]')) tab.onclick = () => showPanel(tab.dataset.auth);
  for (const button of [$('logout'), ...document.querySelectorAll('[data-auth-logout]')]) button.addEventListener('click', logout);

  const submit = (id, work) => $(id).addEventListener('submit', event => { event.preventDefault(); work(event.target); });
  submit('login-form', form => authAction(async () => {
    const data = values(form);
    form.elements.password.value = '';
    enter((await post('/api/auth/login', {username: data.username, password: data.password})).user);
  }));
  submit('register-form', form => authAction(async () => {
    const data = confirmed(values(form));
    const result = await post('/api/auth/register', {username: data.username, password: data.password});
    reveal(result.recovery_code, () => enter(result.user));
  }));
  submit('recover-form', form => authAction(async () => {
    const data = confirmed(values(form));
    const result = await post('/api/auth/recover', {username: data.username, recovery_code: data.code, new_password: data.password});
    reveal(result.recovery_code, () => enter(result.user));
  }));
  submit('force-password-form', form => authAction(async () => {
    const data = confirmed(values(form));
    const result = await post('/api/account/password', {current_password: data.current, new_password: data.password});
    if (result.recovery_code) reveal(result.recovery_code, () => enter(result.user));
    else enter(result.user);
  }));
  $('copy-recovery').onclick = async () => {
    try { await navigator.clipboard.writeText($('recovery-code').textContent); authNotice('恢复码已复制，请保存到安全的位置。'); }
    catch { authNotice('无法访问剪贴板，请手动抄写恢复码。', true); }
  };

  submit('password-form', form => api.action(async () => {
    const data = confirmed(values(form));
    await post('/api/account/password', {current_password: data.current, new_password: data.password});
    form.reset();
    await loadAccount();
    api.notice('密码已修改，其他浏览器中的登录已退出。');
  }));
  submit('recovery-form', form => api.action(async () => {
    const {recovery_code} = await post('/api/account/recovery', {password: values(form).password});
    form.reset();
    await loadAccount();
    $('recovery-output').hidden = false;
    $('recovery-output').textContent = recovery_code;
    api.notice('新恢复码已生成，只显示这一次，旧恢复码已失效。');
  }));
  $('revoke-sessions').onclick = () => api.action(async () => {
    await post('/api/account/sessions/revoke');
    await loadAccount();
    api.notice('其他会话已退出。');
  });
  $('avatar-file').onchange = () => {
    const file = $('avatar-file').files[0];
    $('avatar-hint').textContent = file ? `已选择 ${file.name}（${Math.ceil(file.size / 1024)} KB），点击“上传并处理”。` : (user?.has_avatar ? '已保存处理后的圆形头像，可在左侧导航栏查看。' : '尚未设置头像，将显示用户名首字。');
  };
  $('avatar-upload').onclick = () => api.action(async () => {
    const file = $('avatar-file').files[0];
    if (!file) throw Error('请先选择 JPG、PNG、WebP 或 GIF 图片。');
    if (file.size > 2 * 1024 * 1024) throw Error('头像文件过大，请使用不超过 2 MB 的图片。');
    const data = await (await api.request('/api/account/avatar', {method: 'POST', headers: {'Content-Type': 'application/octet-stream'}, body: file})).json();
    user = data.user;
    $('avatar-file').value = '';
    paintAvatar(user);
    await loadAccount();
    api.notice('头像已上传并处理为 256×256 PNG。');
  });
  $('avatar-remove').onclick = () => api.action(async () => {
    if (!user?.has_avatar) throw Error('当前没有已保存的头像。');
    if (!window.confirm('移除当前头像？侧栏将改回显示用户名首字。')) return;
    const data = await (await api.request('/api/account/avatar', {method: 'DELETE'})).json();
    user = data.user;
    $('avatar-file').value = '';
    paintAvatar(user);
    await loadAccount();
    api.notice('头像已移除。');
  });
  submit('delete-account-form', form => api.action(async () => {
    const data = values(form);
    if (!window.confirm('永久注销账号并删除全部数据？此操作无法恢复。')) return;
    await post('/api/account/delete', {username: data.username, password: data.password});
    location.replace('/');
  }));
  submit('registration-form', form => api.action(async () => {
    renderAdmin(await post('/api/admin/registration', {limit: Number(form.elements.limit.value), open: form.elements.open.checked}));
    api.notice('注册设置已保存。');
  }));
}
