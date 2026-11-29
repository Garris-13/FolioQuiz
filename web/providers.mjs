function make(tag, text, className) {
  const el = document.createElement(tag);
  if (text) el.textContent = text;
  if (className) el.className = className;
  return el;
}

function field(form, title, type, name, attrs) {
  const label = make('label', title);
  const input = make('input');
  Object.assign(input, {type, name}, attrs);
  label.append(input);
  form.append(label);
  return input;
}

function button(title, cls) {
  const el = make('button', title, cls);
  el.type = 'button';
  return el;
}

function createCard(provider, api) {
  const card = make('section', '', 'panel provider-card');
  card.dataset.provider = provider.id;
  const head = make('div', '', 'panel-heading');
  const status = make('span', '', 'badge');
  const title = make('h3', provider.name);
  title.id = 'provider-name-' + provider.id;
  card.setAttribute('aria-labelledby', title.id);
  head.append(title, status);
  const usage = make('p', '', 'small muted');
  const details = make('details');
  details.append(make('summary', '管理密钥与额度'));
  const fields = make('div', '', 'provider-fields');
  const secret = field(fields, 'API Key', 'password', 'api_key', {autoComplete:'new-password', maxLength:512});
  const model = field(fields, '默认模型 ID', 'text', 'model', {maxLength:120, required:true});
  const tokens = field(fields, '单次输出上限（token）', 'number', 'max_tokens', {min:256, max:4096, required:true});
  const limit = field(fields, '每日调用上限', 'number', 'daily_limit', {min:1, max:100, required:true});
  const actions = make('div', '', 'export-actions');
  const save = button('保存设置', 'primary'), remove = button('移除密钥');
  const toggle = button(''), verify = button('验证连接');
  const info = make('p', '', 'small muted');
  info.setAttribute('role','status');
  actions.append(save, remove);
  details.append(fields, actions);
  const tools = make('div', '', 'export-actions');
  tools.append(toggle, verify);
  card.append(head, usage, tools, info, details);
  let current = provider;
  let dirty = false;
  fields.addEventListener('input',()=>{dirty=true;});

  save.onclick = ()=>api.action(async()=>{
    for (const input of [model,tokens,limit]) if(!input.reportValidity())return;
    const payload = {provider:current.id,model:model.value.trim(),api_key:secret.value.trim(),
      max_tokens:Number(tokens.value),daily_limit:Number(limit.value)};
    const data = await (await api.request('/api/models/settings',api.options(payload))).json();
    secret.value='';
    await api.refreshModels(data.providers,current.id);
    info.textContent='设置已保存。';
  });
  remove.onclick = ()=>api.action(async()=>{
    if(!window.confirm('移除 '+current.name+' 已保存的密钥和设置？'))return;
    const data = await (await api.request('/api/models/settings',api.options({provider:current.id,model:'',remove:true}))).json();
    await api.refreshModels(data.providers,current.id);
    info.textContent='密钥已移除。';
  });
  toggle.onclick = ()=>api.action(async()=>{
    const url='/api/models/settings/'+current.id+'/enabled?enabled='+!current.enabled;
    const data=await (await api.request(url,{method:'POST'})).json();
    await api.refreshModels(data.providers);
    info.textContent=current.enabled?'已启用。':'已停用，密钥仍保存在本机。';
  });
  verify.onclick = ()=>api.action(async()=>{
    info.textContent='正在用已保存的密钥读取模型列表…';
    const data=await (await api.request('/api/models/catalog/'+current.id)).json();
    info.textContent=data.warning?'验证未通过，未能读取可用模型。请检查已保存的密钥和网络。':'连接成功，已读取 '+data.models.length+' 个候选模型。';
  });
  return {card, update(p,reset) {
    current=p;
    if(reset || !dirty){
      secret.value=''; model.value=p.model; tokens.value=p.max_tokens; limit.value=p.daily_limit; dirty=false;
    }
    status.textContent=!p.configured?'未配置':p.enabled?'已启用':'已停用';
    usage.textContent='今日调用 '+p.used_today+' / '+p.daily_limit+' 次（UTC）';
    secret.placeholder=p.configured?'输入新密钥以替换，留空保留原密钥':'输入该公司的 API Key';
    toggle.hidden=verify.hidden=remove.hidden=!p.configured;
    toggle.textContent=p.enabled?'停用':'启用';
    verify.disabled=!p.enabled;
    if(reset)info.textContent='';
  }};
}

const cards = new Map();
export function renderProviders(container, providers, api, resetId) {
  for (const provider of providers) {
    if(!cards.has(provider.id)){
      const entry=createCard(provider, api);
      cards.set(provider.id,entry);
      container.append(entry.card);
    }
    cards.get(provider.id).update(provider,resetId===provider.id);
  }
}
