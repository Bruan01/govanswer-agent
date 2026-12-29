'use strict';
const $ = selector => document.querySelector(selector);
const state = { initialized: false, authenticated: false, page: 1, total: 0, view: 'conversations', config: null };
let toastTimer, searchTimer;
function el(tag, cls, text) {
  const item = document.createElement(tag);
  if (cls) item.className = cls;
  if (text !== undefined) item.textContent = text;
  return item;
}
function toast(text) {
  $('#admin-toast').textContent = text; $('#admin-toast').hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { $('#admin-toast').hidden = true; }, 3000);
}
async function api(path, data, method) {
  const response = await fetch('/api/admin/' + path, { method: method || (data === undefined ? 'GET' : 'POST'),
    headers: data === undefined ? {} : { 'Content-Type': 'application/json' },
    body: data === undefined ? undefined : JSON.stringify(data) });
  const result = await response.json();
  if (response.status === 401) {
    state.authenticated = false; showAuth(); throw new Error('请先登录管理后台。');
  }
  if (!response.ok) throw new Error(result.error || '请求未完成，请重试。');
  return result;
}
function showAuth() {
  knowledge.clear();
  $('#auth-view').hidden = false; $('#admin-view').hidden = true;
  $('#confirm-wrap').hidden = state.initialized;
  $('#confirm-password').required = !state.initialized;
  $('#admin-password').autocomplete = state.initialized ? 'current-password' : 'new-password';
  $('#auth-title').textContent = state.initialized ? '进入管理后台' : '设置管理密码';
  $('#auth-description').textContent = state.initialized ? '查看咨询记录，管理模型与工具配置。' : '首次使用，请设置一个 10 字符以上的管理员密码。';
  $('#auth-submit').textContent = state.initialized ? '登录后台' : '设置密码并进入';
}
async function start() {
  try {
    const status = await api('auth'); Object.assign(state, status);
    if (state.authenticated) await showAdmin(); else showAuth();
  } catch (error) { showAuth(); $('#auth-error').textContent = error.message; }
}
async function showAdmin() {
  $('#auth-view').hidden = true; $('#admin-view').hidden = false;
  state.initialized = true; state.authenticated = true;
  await switchView(['#kg', '#rag'].includes(location.hash) ? 'knowledge' : state.view);
}
async function switchView(view) {
  state.view = view;
  const names = { conversations: '会话记录', knowledge: '知识库', settings: '模型与 API' };
  for (const name of Object.keys(names)) {
    $('#' + name + '-view').hidden = view !== name;
    $('#nav-' + name).classList.toggle('active', view === name);
  }
  $('#breadcrumb').textContent = names[view];
  if (view !== 'knowledge') {
    knowledge.clear();
    if (location.hash) history.replaceState(null, '', location.pathname);
  }
  try {
    if (view === 'conversations') await refreshList();
    else if (view === 'knowledge') knowledge.open(location.hash === '#rag' ? 'rag' : 'kg');
    else {
      $('#settings-form').hidden = true;
      try { await loadSettings(); } finally { $('#settings-form').hidden = false; }
    }
  }
  catch (error) { toast(error.message); }
}
function date(text) {
  const value = new Date(text);
  return Number.isNaN(value.getTime()) ? '—' : value.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' });
}
function modeName(mode) { return ({ react: 'ReAct 模型', local: '本地流程', fallback: 'API 回退', imported: '历史导入' })[mode] || '本地流程'; }
function actionName(action) { return ({ answer: '已答复', clarify: '待补充', partial: '待核实', clarify_matter: '事项待确认', unsupported: '未覆盖', imported: '历史记录' })[action] || '已保存'; }
function formatNumber(value) { return Number(value || 0).toLocaleString('zh-CN'); }
async function refreshList() {
  const query = new URLSearchParams({ q: $('#search').value, status: $('#status-filter').value, page: String(state.page) });
  const result = await api('conversations?' + query);
  state.total = result.total;
  $('#metric-conversations').textContent = formatNumber(result.stats.conversations);
  $('#metric-turns').textContent = formatNumber(result.stats.turns);
  $('#metric-calls').textContent = formatNumber(result.stats.api_calls);
  $('#metric-tokens').textContent = formatNumber(result.stats.total_tokens);
  $('#record-count').textContent = `共 ${result.total} 个会话`;
  $('#page-label').textContent = `第 ${state.page} 页 / 共 ${Math.max(1, Math.ceil(result.total / result.limit))} 页`;
  $('#previous-page').disabled = state.page === 1;
  $('#next-page').disabled = state.page * result.limit >= result.total;
  const rows = $('#conversation-rows'); rows.replaceChildren();
  $('#list-empty').hidden = Boolean(result.items.length);
  for (const item of result.items) {
    const row = el('tr'); row.dataset.id = item.id; row.tabIndex = 0;
    row.setAttribute('aria-label', '查看会话：' + item.title);
    const title = el('td'); title.append(el('div', 'conversation-title', item.title), el('div', 'client-id', '访客 ' + item.client));
    const matter = ({ 'FS-001': '失业保险金', 'FS-002': '出生医学证明' })[item.matter] || '尚未确认';
    const status = el('td'); status.append(el('span', 'pill' + (item.deleted ? ' deleted' : ''), item.deleted ? '用户已删除' : actionName(item.action)));
    row.append(title, el('td', '', matter), el('td', '', String(item.turn_count)), el('td', '', modeName(item.mode)), el('td', '', date(item.updated_at)), status, el('td', '', '↗'));
    row.onclick = () => showConversation(item.id);
    row.onkeydown = event => { if (event.key === 'Enter') showConversation(item.id); };
    rows.append(row);
  }
}
function details(label, data) {
  const wrap = el('details', 'detail-section');
  wrap.append(el('summary', '', label), el('pre', '', typeof data === 'string' ? data : JSON.stringify(data, null, 2)));
  return wrap;
}
async function showConversation(id) {
  try {
    const conversation = await api('conversations/' + encodeURIComponent(id));
    $('#detail-title').textContent = conversation.title;
    $('#detail-meta').textContent = `访客 ${conversation.client} · 创建 ${date(conversation.created_at)} · ${conversation.turns.length} 轮\n会话编号 ${conversation.id}${conversation.deleted ? ' · 用户已删除，后台保留记录' : ''}`;
    const content = $('#detail-content'); content.replaceChildren();
    for (const turn of conversation.turns) {
      const result = turn.result;
      const box = el('article', 'admin-turn');
      const heading = el('div', 'turn-heading');
      heading.append(el('span', '', `第 ${turn.number} 轮 · ${modeName(result.generation?.mode)}`), el('span', '', `${date(turn.created_at)} · ${turn.latency_ms} ms`));
      box.append(heading, el('div', 'admin-user', turn.user_text), el('div', 'admin-answer', result.reply));
      if (result.case) box.append(details('本轮事实快照', result.case));
      if (result.decision) box.append(details('本轮判断', result.decision));
      if (result.trace?.length) {
        box.append(details(`工具调用轨迹 · ${result.trace.length} 次`, result.trace));
      }
      if (result.sources?.length) box.append(details(`原文证据 · ${result.sources.length} 条`, result.sources));
      if (result.generation) box.append(details('API 与 Token 使用', result.generation));
      content.append(box);
    }
    $('#conversation-dialog').showModal();
  } catch (error) { toast(error.message); }
}
function collectSettings() {
  return { base_url: $('#base-url').value, model: $('#model-id').value.trim(), api_key: $('#api-key').value.trim(),
    temperature: Number($('#temperature').value),
    max_tokens: Number($('#max-tokens').value), timeout: Number($('#timeout').value), max_steps: Number($('#max-steps').value) };
}
function connectionStatus(config, test) {
  const badge = $('#connection-status'); badge.classList.remove('connected');
  if (!config.key_configured) badge.textContent = '等待 API Key';
  else if (!config.model) badge.textContent = '等待选择模型';
  else if (test?.ok && test.saved_config) { badge.textContent = '已测试 · ReAct 可用'; badge.classList.add('connected'); }
  else badge.textContent = '已保存 · ReAct 已配置';
}
function showTest(test) {
  const box = $('#test-result'); box.hidden = !test;
  if (!test) return;
  box.classList.toggle('failed', !test.ok);
  box.textContent = test.ok ? `连接测试通过 · ${test.model}\n耗时 ${test.latency_ms} ms · ${test.usage?.total_tokens || 0} Tokens\n模型回复：${test.reply}` : `连接测试未通过\n${test.error}`;
}
async function loadSettings() {
  const data = await api('settings'); state.config = data.config;
  const config = data.config;
  $('#base-url').value = config.base_url; $('#model-id').value = config.model;
  $('#api-key').value = ''; $('#api-key').placeholder = config.key_configured ? '密钥已保存，留空保持不变' : '稍后填写 API Key';
  $('#key-state').textContent = config.key_configured ? '已保存 · 后端保管' : '尚未填写';
  $('#clear-key').disabled = !config.key_configured;
  for (const [id, field] of [['temperature', 'temperature'], ['max-tokens', 'max_tokens'], ['timeout', 'timeout'], ['max-steps', 'max_steps']]) $('#' + id).value = config[field];
  connectionStatus(config, data.last_test); showTest(data.last_test);
}
async function saveSettings() {
  const result = await api('settings', collectSettings());
  state.config = result.config;
  $('#api-key').value = ''; $('#api-key').placeholder = result.config.key_configured ? '密钥已保存，留空保持不变' : '稍后填写 API Key';
  $('#key-state').textContent = result.config.key_configured ? '已保存 · 后端保管' : '尚未填写';
  $('#clear-key').disabled = !result.config.key_configured;
  connectionStatus(result.config, null); $('#test-result').hidden = true;
  $('#settings-message').textContent = '配置已保存。';
  return result;
}
async function busy(button, action) {
  if (button.disabled) return;
  const text = button.textContent; button.disabled = true; button.textContent = '处理中…';
  try { await action(); } catch (error) { toast(error.message); $('#settings-message').textContent = error.message; }
  finally { button.disabled = false; button.textContent = text; }
}
$('#auth-form').onsubmit = async event => {
  event.preventDefault(); $('#auth-error').textContent = '';
  const password = $('#admin-password').value;
  if (!state.initialized && password !== $('#confirm-password').value) { $('#auth-error').textContent = '两次输入的密码不一致。'; return; }
  $('#auth-submit').disabled = true;
  try {
    await api(state.initialized ? 'login' : 'setup', { password });
    $('#admin-password').value = ''; $('#confirm-password').value = '';
    await showAdmin();
  } catch (error) { $('#auth-error').textContent = error.message; }
  finally { $('#auth-submit').disabled = false; }
};
$('#nav-conversations').onclick = () => switchView('conversations');
$('#nav-knowledge').onclick = () => switchView('knowledge');
$('#nav-settings').onclick = () => switchView('settings');
$('#refresh-list').onclick = () => busy($('#refresh-list'), refreshList);
$('#search').oninput = () => { clearTimeout(searchTimer); searchTimer = setTimeout(() => { state.page = 1; refreshList().catch(error => toast(error.message)); }, 300); };
$('#status-filter').onchange = () => { state.page = 1; refreshList().catch(error => toast(error.message)); };
$('#previous-page').onclick = () => { state.page--; refreshList().catch(error => toast(error.message)); };
$('#next-page').onclick = () => { state.page++; refreshList().catch(error => toast(error.message)); };
$('#close-detail').onclick = () => $('#conversation-dialog').close();
$('#conversation-dialog').onclick = event => { if (event.target === $('#conversation-dialog')) $('#conversation-dialog').close(); };
$('#settings-form').onsubmit = event => { event.preventDefault(); busy($('#save-settings'), async () => { await saveSettings(); toast('配置已保存'); }); };
$('#load-models').onclick = () => busy($('#load-models'), async () => {
  const data = await api('models', collectSettings());
  const list = $('#model-options'); list.replaceChildren();
  data.models.forEach(model => { const option = el('option'); option.value = model; list.append(option); });
  $('#model-id').focus(); toast(`已获取 ${data.models.length} 个可用聊天模型`);
});
$('#test-api').onclick = () => busy($('#test-api'), async () => {
  await saveSettings(); const result = await api('test', {}); showTest(result);
  connectionStatus(state.config, { ...result, saved_config: true });
  $('#settings-message').textContent = result.ok ? '连接测试通过。工具调用仍以实际问答轨迹为准。' : '请检查配置后重试。';
});
$('#clear-key').onclick = async () => {
  if (!confirm('清除已保存的 API Key？')) return;
  try { await api('settings', { clear_key: true }); await loadSettings(); toast('密钥已清除'); }
  catch (error) { toast(error.message); }
};
$('#logout').onclick = async () => { try { await api('logout', {}); state.authenticated = false; showAuth(); } catch (error) { toast(error.message); } };
setInterval(() => { if (state.authenticated && state.view === 'conversations' && !document.hidden && !$('#conversation-dialog').open) refreshList().catch(() => {}); }, 15000);
start();
