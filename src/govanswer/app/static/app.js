'use strict';

const $ = (selector) => document.querySelector(selector);
const storeKey = 'govanswer.chats.v1';
const fieldNames = {
  insurance_months: '累计缴费月数', insurance_year_met: '缴费满一年',
  involuntary_job_loss: '非本人意愿失业', unemployment_registered: '已办失业登记',
  seeking_work: '有求职打算', has_remaining_benefit_period: '还有领取期限',
  application_actor: '办理人', last_insured_region: '最后参保地',
  insurance_type: '参保身份', has_termination_document: '有解除或终止证明',
  card_usable: '社保卡可正常使用', birth_setting: '出生场所',
  birth_in_guangdong: '在广东省出生', qualified_birth_facility: '机构有助产资质',
  planned_registration_in_guangdong: '拟在广东省落户', mother_info_verifiable: '母亲信息可核实',
  missing_parent_info: '父母信息缺项', has_authorization: '有母亲委托书',
};
const values = { self: '本人', mother: '母亲', father: '父亲', delegate: '他人代办',
  facility: '助产机构内', outside: '助产机构外', none: '无缺项', flexible: '灵活就业', employee: '单位职工' };
const reasons = { evidence_conflict: '原文存在冲突', evidence_insufficient: '依据不足', ready: '本轮信息已足够', missing_facts: '还需了解你的情况',
  missing_evidence: '部分依据待核实', knowledge_gap: '部分要求待核实',
  user_unknown: '等待你核实后补充', matter_unclear: '先确认办理事项', unsupported: '当前事项待接入',
  conversation: '对话回应', social: '问候与致谢', identity: '助手身份', capabilities: '服务范围', region_unclear: '先确认办理地区', guide_reference: '已找到当地办事资料' };
const titles = { 'FS-001': '失业保险金申领', 'FS-002': '出生医学证明首次签发' };
const state = { chats: [], activeId: null, pending: null, loading: true };
let toastTimer;
let storageNotice = false;

function node(tag, className, text) {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined) el.textContent = text;
  return el;
}
function icon(name, className) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('aria-hidden', 'true');
  if (className) svg.setAttribute('class', className);
  const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
  use.setAttribute('href', '#i-' + name);
  svg.append(use);
  return svg;
}
function toast(message) {
  $('#toast').textContent = message;
  $('#toast').hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { $('#toast').hidden = true; }, 2600);
}
function current() { return state.chats.find(chat => chat.id === state.activeId); }
function save() {
  try { sessionStorage.setItem(storeKey, JSON.stringify({ chats: state.chats, activeId: state.activeId })); }
  catch (_) {
    if (!storageNotice) { toast('本次对话仍可继续，刷新后的记录可能不保留。'); storageNotice = true; }
  }
}
function load() {
  try {
    const saved = JSON.parse(sessionStorage.getItem(storeKey));
    if (!saved || !Array.isArray(saved.chats)) return;
    state.chats = saved.chats.filter(chat => chat && typeof chat.id === 'string' &&
      Array.isArray(chat.messages) && chat.messages.every(msg => msg &&
      ['user', 'assistant'].includes(msg.role) && typeof msg.text === 'string')).slice(0, 30);
    for (const chat of state.chats) {
      if (!chat.synced && chat.messages.some(message => message.role === 'assistant')) {
        chat.migrationPending = true;
      }
      if (chat.messages.at(-1)?.role === 'user') {
        chat.error ||= '上轮消息尚未完成，可以重新查询。';
      }
    }
    state.activeId = state.chats.some(chat => chat.id === saved.activeId) ? saved.activeId : state.chats[0]?.id;
  } catch (_) { /* An invalid stored draft starts as a fresh conversation. */ }
}
function newChat() {
  const empty = state.chats.find(chat => !chat.messages.length);
  if (empty) { state.activeId = empty.id; }
  else {
    if (state.chats.length >= 30) { toast('当前已有 30 个对话，请先删除一个。'); return; }
    const id = crypto.randomUUID();
    state.chats.unshift({ id, title: '新对话', messages: [], draft: '' });
    state.activeId = id;
  }
  render(); save(); closeMobile(); $('#message-input').focus();
}
function setSidebar(open) {
  if (matchMedia('(max-width: 720px)').matches) {
    document.body.classList.toggle('mobile-sidebar', open);
    $('#backdrop').hidden = !open;
    $('#open-sidebar').hidden = false;
  } else {
    document.body.classList.toggle('sidebar-hidden', !open);
    $('#open-sidebar').hidden = open;
    $('#backdrop').hidden = true;
  }
}
function closeMobile() {
  if (matchMedia('(max-width: 720px)').matches) setSidebar(false);
}
function renderSidebar() {
  const list = $('#chat-list');
  list.replaceChildren();
  const history = state.chats.filter(chat => chat.messages.length);
  if (!history.length) list.append(node('div', 'history-empty', '从一个问题开始，\n对话会出现在这里。'));
  for (const chat of history) {
    const row = node('div', 'chat-row' + (chat.id === state.activeId ? ' active' : ''));
    const link = node('button', 'chat-link', chat.title);
    link.title = chat.title;
    link.setAttribute('aria-current', chat.id === state.activeId ? 'true' : 'false');
    link.onclick = () => { state.activeId = chat.id; render(); save(); closeMobile(); };
    const remove = node('button', 'delete-chat');
    remove.setAttribute('aria-label', '删除对话：' + chat.title);
    remove.title = '删除对话'; remove.append(icon('trash'));
    remove.onclick = async () => {
      if (!confirm('从你的会话列表移除这个对话？管理后台仍会保留咨询记录。')) return;
      try {
        const response = await fetch('/api/conversations/' + encodeURIComponent(chat.id), { method: 'DELETE' });
        if (!response.ok && response.status !== 404) throw new Error('delete failed');
      } catch (_) { toast('删除未完成，请稍后重试。'); return; }
      if (state.pending?.chatId === chat.id) {
        state.pending.controller.abort(); state.pending = null;
      }
      state.chats = state.chats.filter(item => item.id !== chat.id);
      if (state.activeId === chat.id) state.activeId = state.chats[0]?.id;
      if (!state.activeId) newChat(); else { render(); save(); }
    };
    row.append(link, remove); list.append(row);
  }
}
function sourceDialog(source) {
  const dialog = node('dialog');
  const header = node('div', 'dialog-header');
  const close = node('button', 'icon-button');
  close.setAttribute('aria-label', '关闭来源'); close.append(icon('close'));
  header.append(node('h2', '', source.source_id && !source.source_id.includes('@') ? '资料来源' : '指南原文'), close);
  const location = source.lines ? `第 ${source.lines.start}–${source.lines.end} 行` : '';
  const description = [source.title || titles[source.matter] || source.matter, source.region,
    source.version && `版本 ${source.version}`, source.section, location].filter(Boolean).join(' · ');
  dialog.append(header, node('p', 'source-meta', description),
    node('div', 'source-text', source.text));
  if (source.kg_nodes?.length) {
    const links = node('details', 'source-meta');
    links.append(node('summary', '', source.chunk_id ? '查看图谱与检索片段关联' : '查看图谱节点与字段'),
      node('p', '', '来源编号 ' + source.source_id),
      ...(source.chunk_id ? [node('p', '', '检索片段 ' + source.chunk_id)] : []),
      node('p', '', '关联节点 ' + source.kg_nodes.join('、')));
    dialog.append(links);
  }
  try {
    const url = new URL(source.url);
    if (url.protocol === 'https:') {
      const link = node('a', 'source-link', '查看官方办事指南');
      link.href = url.href; link.target = '_blank'; link.rel = 'noopener noreferrer'; link.append(icon('link'));
      dialog.append(link);
    }
  } catch (_) { /* A missing source URL does not become a link. */ }
  close.onclick = () => dialog.close();
  dialog.addEventListener('close', () => dialog.remove());
  dialog.addEventListener('click', event => { if (event.target === dialog) dialog.close(); });
  document.body.append(dialog); dialog.showModal();
}
function evidencePanel(data) {
  const box = node('section', 'answer-evidence');
  const evaluation = data.comparison;
  const selected = data.sources || [];
  const labels = { kg:'知识图谱', rag:'检索资料', both:'两路合用', conflict:'原文冲突', insufficient:'依据不足', none:'待核实' };
  const modes = { model:'模型选答', single:'单路依据', fallback:'本地核验', verified:'保留待核实项' };
  const header = node('div', 'evidence-heading');
  header.append(icon('book'), node('strong', '', selected.length ? '答复依据' : '依据对照'));
  if (evaluation) {
    header.append(node('span', 'evidence-badge', modes[evaluation.by] + ' · ' + labels[evaluation.choice]));
  }
  box.append(header);
  if (evaluation) {
    const counts = evaluation.counts;
    box.append(node('p', 'evidence-reason', 'KG ' + counts.kg + ' 条 · RAG ' + counts.rag + ' 条　' + evaluation.reason));
  }
  function quote(source, key, number) {
    const card = node('div', 'evidence-quote');
    const chip = node('button', number ? 'source-chip' : 'candidate-chip');
    const lane = key ? (key.startsWith('K') ? 'KG' : 'RAG') : '';
    const ref = number ? 'E' + number : key;
    const heading = [ref, lane, source.section, source.title || titles[source.matter]].filter(Boolean).join(' · ');
    chip.append(document.createTextNode(heading), icon('link'));
    chip.title = '查看完整原文及官方来源';
    chip.onclick = () => sourceDialog(source);
    const meta = [source.region, source.version && '版本 ' + source.version,
      source.lines && ('第 ' + source.lines.start + '–' + source.lines.end + ' 行')].filter(Boolean);
    card.append(chip, node('small', '', meta.join(' · ')));
    const block = node('blockquote', '', source.text);
    card.append(block);
    if (typeof source.text === "string" && (source.text.length > 180 || source.text.split('\n').length > 5)) {
      block.classList.add('short');
      const toggle = node('button', 'expand-quote', '展开原文');
      toggle.setAttribute('aria-expanded', 'false');
      toggle.onclick = () => {
        const short = block.classList.toggle('short');
        toggle.textContent = short ? '展开原文' : '收起原文';
        toggle.setAttribute('aria-expanded', String(!short));
      };
      card.append(toggle);
    }
    return card;
  }
  selected.forEach((source, i) => box.append(quote(source, evaluation?.selected[i], i+1)));
  const others = Object.entries(evaluation?.alternatives || {});
  if (others.length) {
    const detail = node('details', 'evidence-other');
    detail.open = evaluation.choice === 'conflict';
    detail.append(node('summary', '', '查看未采用的候选原文 · ' + others.length + ' 条'));
    others.forEach(([key, source]) => detail.append(quote(source, key)));
    box.append(detail);
  }
  return box;
}
function answerText(message) {
  const text = node('div', 'message-text');
  for (const part of message.text.split(/(\[E\d+\])/)) {
    const match = /^\[E(\d+)\]$/.exec(part);
    const source = match && message.data?.sources?.[Number(match[1])-1];
    if (!source) text.append(document.createTextNode(part));
    else {
      const button = node('button', 'inline-cite', part);
      button.title = '核对原文 · ' + source.section;
      button.onclick = () => sourceDialog(source);
      text.append(button);
    }
  }
  return text;
}
function renderAssistant(message) {
  const wrap = node('article', 'message assistant-message');
  const header = node('div', 'assistant-header');
  const mark = node('span', 'brand-mark'); mark.append(icon('spark'));
  header.append(mark, node('span', '', 'GovAnswer'));
  wrap.append(header, answerText(message));
  const data = message.data;
  if (data?.generation) {
    const names = { react: 'ReAct · ' + data.generation.model, local: '本地流程', fallback: '本地答复 · API 未完成', imported: '历史记录' };
    const label = names[data.generation.mode] || '';
    header.append(node('span', 'generation-label', data.generation.rendering === 'verified' ? label + ' · 核验原文或规则' : label));
  }
  if (data?.sources?.length || data?.comparison) wrap.append(evidencePanel(data));
  if (data?.decision && !['conversation', 'identity', 'social'].includes(data.decision.reason)) {
    const detail = node('details', 'decision');
    const summary = node('summary');
    summary.append(icon('check'), document.createTextNode(reasons[data.decision.reason] || '查看本轮判断'), icon('chevron', 'chevron'));
    const body = node('div', 'decision-body');
    body.append(node('p', '', data.decision.explanation));
    const facts = Object.entries(data.case?.facts || {});
    if (facts.length) {
      const list = node('div', 'fact-list');
      facts.forEach(([key, value]) => {
        const label = fieldNames[key] || '其他已知信息';
        const v = typeof value === 'boolean' ? (value ? '是' : '否') : (values[value] || String(value));
        list.append(node('span', 'fact', `${label}：${v}`));
      });
      body.append(node('p', '', '这轮已记住的情况'), list);
    }
    const missing = data.decision.missing_fields || [];
    if (missing.length) body.append(node('p', '', '待确认：' + missing.map(key => fieldNames[key] || '相关办理情况').join('、')));
    if (data.decision.knowledge_gap) body.append(node('p', '', data.decision.knowledge_gap));
    detail.append(summary, body); wrap.append(detail);
  }
  if (data?.trace?.length) {
    const detail = node('details', 'trace-detail');
    detail.append(node('summary', '', `查看工具轨迹 · ${data.trace.length} 次调用`));
    data.trace.forEach(item => {
      const line = node('div', 'execution-row');
      line.append(icon(item.status === 'completed' ? 'check' : 'close'),
        node('span', '', item.label), node('span', 'execution-tag', item.placeholder ? '占位工具' : '工具'),
        node('span', '', `${item.latency_ms || 0} ms`));
      detail.append(line, node('pre', '', JSON.stringify(item.observation || {}, null, 2)));
    });
    wrap.append(detail);
  }
  const tools = node('div', 'message-tools');
  const copy = node('button', 'icon-button');
  copy.setAttribute('aria-label', '复制回答'); copy.title = '复制回答'; copy.append(icon('copy'));
  copy.onclick = async () => {
    try { await navigator.clipboard.writeText(message.text); toast('回答已复制'); }
    catch (_) { toast('复制未完成，请选择回答文字后复制。'); }
  };
  tools.append(copy); wrap.append(tools); return wrap;
}
function renderMessages() {
  const chat = current();
  const list = $('#messages'); list.replaceChildren();
  $('#main').classList.toggle('empty', !chat?.messages.length);
  for (const message of chat?.messages || []) {
    if (message.role === 'user') {
      const wrap = node('article', 'message user-message');
      wrap.append(node('div', 'user-bubble', message.text)); list.append(wrap);
    } else list.append(renderAssistant(message));
  }
  if (state.pending?.chatId === chat?.id) {
    const wrap = node('div', 'message assistant-message loading');
    wrap.setAttribute('role', 'status'); wrap.setAttribute('aria-label', '正在核对办事指南');
    const dots = node('div', 'pending-dots');
    for (let i = 0; i < 3; i++) dots.append(node('span'));
    const execution = node('div', 'execution');
    const label = node('div', 'execution-label');
    label.append(node('span', 'running-dot'), node('span', '', state.pending.label || '正在读取会话与工具配置'));
    execution.append(label);
    (state.pending.trace || []).forEach(item => {
      const row = node('div', 'execution-row');
      row.append(icon(item.status === 'completed' ? 'check' : 'chevron'), node('span', '', item.label),
        node('span', 'execution-tag', item.placeholder ? '占位' : ''));
      execution.append(row);
    });
    wrap.append(execution, dots); list.append(wrap);
  }
  if (chat?.migrationPending) {
    const box = node('div', 'error-box', '这段旧会话尚未同步，原记录仍保存在当前标签页。');
    const retry = node('button', 'retry-button', '重试同步');
    retry.disabled = state.loading || Boolean(state.pending); retry.onclick = syncHistory;
    box.append(retry); list.append(box);
  } else if (chat?.error) {
    const box = node('div', 'error-box', chat.error);
    const retry = node('button', 'retry-button', '重新查询');
    retry.disabled = Boolean(state.pending); retry.onclick = () => requestAnswer(chat);
    box.append(retry); list.append(box);
  }
  requestAnimationFrame(() => {
    const scroll = $('#scroll-area');
    const last = list.lastElementChild;
    scroll.scrollTop = scroll.scrollHeight;
    if (last?.classList.contains('assistant-message') && last.querySelector('.answer-evidence')) {
      const offset = last.getBoundingClientRect().top - scroll.getBoundingClientRect().top;
      if (offset < 12) scroll.scrollTop += offset - 12;
    }
  });
}
function resizeInput() {
  const input = $('#message-input');
  input.style.height = 'auto'; input.style.height = Math.min(input.scrollHeight, 180) + 'px';
  const count = input.value.length;
  $('#char-count').textContent = count > 800 ? `${count}/1000` : '';
  $('#send-button').disabled = !input.value.trim() || Boolean(state.pending) || state.loading ||
    Boolean(current()?.migrationPending);
}
function render() {
  renderSidebar(); renderMessages();
  const input = $('#message-input');
  input.value = current()?.draft || '';
  $('#messages').setAttribute('aria-busy', String(state.pending?.chatId === state.activeId));
  resizeInput();
}
async function requestAnswer(chat) {
  const message = chat.messages.at(-1);
  if (state.pending || chat.migrationPending || message?.role !== 'user') return;
  const turn = chat.messages.filter(item => item.role === 'user').length;
  if (turn > 100) {
    toast('此会话已满 100 轮，请新建对话继续。');
    return;
  }
  chat.error = null;
  const controller = new AbortController();
  const pending = { chatId: chat.id, controller, trace: [] };
  state.pending = pending; render();
  const timeout = setTimeout(() => controller.abort(), 780000);
  let failureStatus;
  try {
    const response = await fetch('/api/chat', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ conversation_id: chat.id, stream: true, turn, message: message.text }),
      signal: controller.signal,
    });
    if (!response.ok) {
      failureStatus = response.status;
      throw new Error('request failed');
    }
    let data;
    if (response.headers.get('Content-Type')?.includes('text/event-stream')) {
      const reader = response.body.getReader();
      const decoder = new TextDecoder(); let buffer = '';
      while (true) {
        const chunk = await reader.read();
        buffer += decoder.decode(chunk.value || new Uint8Array(), { stream: !chunk.done });
        let boundary;
        while ((boundary = buffer.indexOf('\n\n')) !== -1) {
          const block = buffer.slice(0, boundary); buffer = buffer.slice(boundary + 2);
          const eventName = block.split('\n').find(line => line.startsWith('event: '))?.slice(7);
          const value = JSON.parse(block.split('\n').filter(line => line.startsWith('data: ')).map(line => line.slice(6)).join('\n'));
          if (eventName === 'result') data = value;
          else if (eventName === 'error') {
            failureStatus = value.status;
            throw new Error(value.error);
          }
          else if (eventName === 'model_start') pending.label = value.label || '正在理解您的问题';
          else if (eventName === 'tool_start' || eventName === 'tool_end') {
            const index = pending.trace.findIndex(item => item.step === value.step);
            if (index === -1) pending.trace.push(value); else pending.trace[index] = value;
            pending.label = eventName === 'tool_start' ? '正在调用：' + value.label : '工具已返回，模型继续处理';
          } else if (eventName === 'fallback') pending.label = value.label;
          if (state.activeId === chat.id && state.pending === pending) renderMessages();
        }
        if (chunk.done) break;
      }
    } else data = await response.json();
    if (typeof data?.reply !== 'string') throw new Error('invalid response');
    chat.messages.push({ role: 'assistant', text: data.reply, data });
    chat.synced = true;
  } catch (_) {
    if (state.chats.includes(chat)) {
      chat.error = '这次查询没有完成。你的问题和已知情况已保留，可以重新查询。';
      if (failureStatus === 409) {
        try {
          await refreshConversation(chat, message, turn, controller.signal);
        } catch (_) {
          chat.error = '会话已在另一个标签页更新，暂未同步成功。你的问题已保留，可以重试。';
        }
      }
    }
  } finally {
    clearTimeout(timeout);
    if (state.pending === pending) state.pending = null;
    save(); render();
  }
}
async function refreshConversation(chat, pendingMessage, turn, signal) {
  const response = await fetch('/api/conversations/' + encodeURIComponent(chat.id), { signal });
  if (!response.ok) throw new Error('history unavailable');
  const remote = await response.json();
  chat.messages = remote.messages;
  chat.synced = true;
  chat.error = null;
  restorePending(chat, pendingMessage, (turn - 1) * 2, '已同步另一个标签页的消息。请确认上下文后重新查询。');
}

function restorePending(chat, message, index, error) {
  if (message?.role !== 'user' || chat.messages[index]?.text === message.text) return;
  if (chat.messages.length >= 200) {
    chat.draft = [message.text, chat.draft].filter(Boolean).join('\n\n');
    toast('会话已满，你的问题已放回输入框。');
  } else {
    chat.messages.push(message);
    chat.error = error;
  }
}

async function send(text) {
  text = text.trim();
  if (!text || state.pending || state.loading) return;
  if (text.length > 1000) { toast('请将本轮问题控制在 1000 字以内。'); return; }
  const chat = current();
  if (chat.migrationPending) { toast('请先重试同步这段旧会话。'); return; }
  if (chat.messages.at(-1)?.role === 'user') { toast('请先重新查询上一个问题。'); return; }
  if (chat.messages.filter(m => m.role === 'user').length >= 100) { toast('本次对话已满 100 轮，请新建对话继续。'); return; }
  if (!chat.messages.length) chat.title = text.length > 18 ? text.slice(0, 18) + '…' : text;
  chat.messages.push({ role: 'user', text }); chat.draft = ''; save();
  await requestAnswer(chat);
  if (state.activeId === chat.id && matchMedia('(min-width: 721px)').matches) $('#message-input').focus();
}

$('#chat-form').addEventListener('submit', event => { event.preventDefault(); send($('#message-input').value); });
$('#message-input').addEventListener('input', () => { current().draft = $('#message-input').value; resizeInput(); save(); });
$('#message-input').addEventListener('keydown', event => {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); send(event.target.value); }
});
$('#new-chat').onclick = newChat;
$('#close-sidebar').onclick = () => setSidebar(false);
$('#open-sidebar').onclick = () => setSidebar(true);
$('#backdrop').onclick = closeMobile;
$('#info-button').onclick = () => $('#info-dialog').showModal();
$('#close-info').onclick = () => $('#info-dialog').close();
$('#info-dialog').addEventListener('click', event => { if (event.target === $('#info-dialog')) $('#info-dialog').close(); });
document.querySelectorAll('[data-prompt]').forEach(button => { button.onclick = () => send(button.dataset.prompt); });
document.addEventListener('keydown', event => {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') { event.preventDefault(); newChat(); }
  if (event.key === 'Escape') closeMobile();
});
matchMedia('(max-width: 720px)').addEventListener('change', () => {
  document.body.classList.remove('mobile-sidebar', 'sidebar-hidden');
  setSidebar(!matchMedia('(max-width: 720px)').matches);
});
load();
if (!state.chats.length) newChat(); else render();
setSidebar(!matchMedia('(max-width: 720px)').matches);

async function syncHistory() {
  state.loading = true;
  render();
  try {
    const fetchHistory = async () => {
      const response = await fetch('/api/conversations');
      if (!response.ok) throw new Error('history unavailable');
      return (await response.json()).conversations;
    };
    let remote = await fetchHistory();
    const known = new Set(remote.map(chat => chat.id));
    let imported = false;
    for (const chat of state.chats.filter(item => item.messages.length && !item.synced && !known.has(item.id))) {
      const completed = chat.messages.at(-1).role === 'user' ? chat.messages.slice(0, -1) : chat.messages;
      if (!completed.length) continue;
      const messages = completed.map(({ role, text, data }) => ({
        role, text, data: data && { case: data.case, sources: data.sources, decision: data.decision },
      }));
      chat.migrationPending = true;
      try {
        const result = await fetch('/api/conversations/import', { method: 'POST',
          headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id: chat.id, messages }) });
        if (result.ok) imported = true;
      } catch (_) { /* Keep the local record and offer a retry. */ }
    }
    if (imported) remote = await fetchHistory();
    const cached = new Map(state.chats.map(chat => [chat.id, chat]));
    remote.forEach(chat => {
      chat.synced = true; chat.draft = cached.get(chat.id)?.draft || '';
      const old = cached.get(chat.id);
      if (old) restorePending(chat, old.messages.at(-1), old.messages.length - 1,
        old.error || '上轮消息尚未完成，可以重新查询。');
    });
    const synced = new Set(remote.map(chat => chat.id));
    state.chats = [...state.chats.filter(chat => !synced.has(chat.id) && !chat.synced), ...remote];
    if (!state.chats.some(chat => chat.id === state.activeId)) state.activeId = state.chats[0]?.id;
    if (!state.activeId) newChat();
  } catch (_) { toast('历史记录暂未同步，仍可继续咨询。'); }
  finally { state.loading = false; save(); render(); }
}
syncHistory();
