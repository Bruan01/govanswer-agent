'use strict';
const knowledge = (() => {
  const statuses = { reference: '参与检索', event_specific: '特定事件', hold: '待核验', metadata: '仅元数据' };
  let timer, observer;
  // A late response must never overwrite a newer query, selection or login.
  const active = new Map();
  function clear() {
    for (const target of active.keys()) target.removeAttribute('aria-busy');
    active.clear();
    clearTimeout(timer);
    observer?.disconnect();
    $('#kb-source').close();
    $('#kb-source').onclose = null;
    for (const id of ['kb-content', 'kb-metrics', 'kb-title', 'kb-detail']) $('#' + id).replaceChildren();
  }
  function button(text, click, cls = 'secondary-button') {
    const b = el('button', cls, text);
    b.onclick = click;
    return b;
  }
  function select(title, choices, change, value = '') {
    const control = el('select');
    control.setAttribute('aria-label', title);
    if (title.startsWith('全部')) control.add(new Option(title, ''));
    for (const [key, label] of Object.entries(choices)) control.add(new Option(label, key));
    control.value = value;
    control.onchange = () => change(control.value);
    return control;
  }
  function search(placeholder, run) {
    const input = el('input');
    input.type = 'search';
    input.maxLength = 100;
    input.placeholder = placeholder;
    input.setAttribute('aria-label', placeholder);
    input.oninput = () => {
      clearTimeout(timer);
      timer = setTimeout(run, 300);
    };
    return input;
  }
  function pager(label, page, more, move) {
    const nav = el('div', 'kb-pager');
    const prev = button('上一页', () => move(page - 1));
    const next = button('下一页', () => move(page + 1));
    prev.disabled = page <= 1;
    next.disabled = !more;
    nav.append(el('span', '', label), prev, next);
    return nav;
  }
  async function load(target, path, params, render) {
    const token = Symbol();
    active.set(target, token);
    target.setAttribute('aria-busy', 'true');
    try {
      const result = await api('knowledge/' + path + '?' + new URLSearchParams(params));
      if (active.get(target) === token) render(result);
    } catch (error) {
      if (active.get(target) !== token) return;
      const msg = el('div', 'kb-message', error.message);
      msg.append(button('重试', () => load(target, path, params, render)));
      target.replaceChildren(msg);
    } finally {
      if (active.get(target) === token) {
        target.removeAttribute('aria-busy');
        active.delete(target);
      }
    }
  }
  function metrics(entries) {
    $('#kb-metrics').replaceChildren(...entries.map(([name, count, hint]) => {
      const box = el('div', 'metric');
      box.append(el('span', '', name), el('strong', '', formatNumber(count)), el('small', '', hint));
      return box;
    }));
  }
  function fields(data) {
    const dl = el('dl', 'kb-fields');
    for (const [name, value] of Object.entries(data)) {
      if (value == null || value === '' || !String(value).trim()) continue;
      const dd = el('dd');
      if (typeof value === 'string' && /^https:\/\//i.test(value)) {
        const link = el('a', '', '查看来源 ↗');
        link.href = value;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        dd.append(link);
      } else if (typeof value === 'object' && !Array.isArray(value)) {
        dd.append(details('查看结构', value));
      } else dd.textContent = Array.isArray(value) ? value.join('、') : value;
      dl.append(el('dt', '', name), dd);
    }
    return dl;
  }
  function open(tab, target) {
    clear();
    history.replaceState(null, '', '#' + tab);
    for (const name of ['kg', 'rag']) {
      const b = $('#tab-' + name);
      b.setAttribute('aria-pressed', String(name === tab));
      b.onclick = () => open(name);
    }
    const content = $('#kb-content');
    if (tab === 'kg') graphPanel(content, target);
    else load(content, 'rag/stats', {}, stats => ragPanel(content, stats, target));
  }

  function graphPanel(content, target) {
    const grid = el('div', 'kb-grid');
    const list = el('div', 'records-panel kb-nodes');
    const side = el('div'), graph = el('div', 'records-panel kb-graph');
    const filters = el('div', 'kb-filters');
    const q = search('搜索节点名称或 ID', () => fetchNodes(1));
    if (target) q.value = target.node_id;
    let kind = '', stats;
    const stack = [];
    filters.append(q);
    list.append(filters, side);
    grid.append(list, graph);
    content.append(grid);
    function fetchNodes(page) {
      clearTimeout(timer);
      active.delete(graph);
      graph.removeAttribute('aria-busy');
      load(side, 'kg', { page, kind, q: q.value, limit: 10 }, data => {
        if (!stats) {
          stats = data.stats;
          metrics([['图谱节点', stats.nodes, '实体与规则'], ['有向关系', stats.edges, '节点之间的连接'],
            ['办事事项', stats.counts.Matter, '三水区指南'], ['节点类型', Object.keys(stats.types).length, '可按类型筛选']]);
          const choices = {};
          for (const [id, text] of Object.entries(stats.types)) choices[id] = text + ' · ' + stats.counts[id];
          filters.append(select('全部类型', choices, v => { kind = v; fetchNodes(1); }));
        }
        stack.length = 0;
        side.replaceChildren();
        for (const item of data.items) {
          const b = button('', () => { stack.length = 0; focusNode(item.id); }, 'kb-node');
          b.dataset.id = item.id;
          b.title = item.label;
          b.append(el('small', '', stats.types[item.type]), el('span', '', item.label), el('small', '', item.degree));
          side.append(b);
        }
        side.append(pager(data.total + ' 项 · 第 ' + page + ' 页', page, page * 10 < data.total, fetchNodes));
        if (target && data.items.some(row => row.id === target.node_id)) {
          focusNode(target.node_id, '', 1, target.evidence_no);
          target = null;
        } else if (data.items.length) focusNode(data.items[0].id);
        else graph.replaceChildren(el('div', 'kb-message', '没有匹配节点，请调整名称或类型。'));
      });
    }
    function focusNode(id, relation = '', page = 1, evidence = 1) {
      load(graph, 'kg/node', { id, relation, page, evidence, limit: 6 }, data => {
        const { node, total, counts, evidenceCount } = data;
        for (const b of side.querySelectorAll('button[data-id]')) b.classList.toggle('selected', b.dataset.id === id);
        const toolbar = el('div', 'kb-bar');
        if (stack.length) toolbar.append(button('← 返回', () => focusNode(...stack.pop())));
        const choices = {};
        for (const [key, n] of Object.entries(counts)) choices[key] = stats.relations[key] + ' · ' + n;
        toolbar.append(el('strong', '', node.label), select('全部关系', choices, r => focusNode(id, r), relation));
        const canvas = el('div', 'kb-canvas');
        const nav = pager(total + ' 条关系 · 第 ' + page + ' 页', page, page * 6 < total,
          n => focusNode(id, relation, n, evidence));
        const info = el('div', 'kb-info');
        info.append(el('strong', '', stats.types[node.type] + ' · ' + node.id));
        if (evidenceCount) {
          const ref = data.evidence[0];
          info.append(pager('原文依据 ' + evidence + ' / ' + evidenceCount, evidence, evidence < evidenceCount,
            n => focusNode(id, relation, page, n)), el('blockquote', '', ref.quote),
            el('small', '', ref.guide + ' · 版本 ' + ref.version + ' · ' + ref.field));
        }
        if (data.links) {
          const block = el('div', 'kb-links');
          if (!data.links.length) block.append(el('small', '', '这条依据暂无核验一致的 RAG 片段。'));
          for (const link of data.links) {
            block.append(el('strong', '', '关联检索片段'),
              button(link.title + ' · 片段 ' + link.page + ' ↗', () => open('rag', link)),
              el('small', '', link.locator || link.passage));
          }
          info.append(block);
        }
        const labels = { guide: '指南', name: '名称', version: '版本', task_code: '事项编码', dept_name: '办理部门',
          area: '区域', handle_types: '办理方式', promise_days: '承诺天数', url: '原文', eligibility: '资格条件',
          question: '追问', expr: '条件表达式', facts: '相关事实', need_level: '必要性', material_type: '材料类型',
          source_type: '获取方式', fill_explian: '填写说明', number: '文号', content_excerpt: '内容摘要', effective_date: '生效日期' };
        info.append(fields(Object.fromEntries(Object.entries(data.properties).map(([k,v]) => [labels[k] || k, v]))));
        graph.replaceChildren(toolbar, canvas, nav, info);
        observer?.disconnect();
        observer = new ResizeObserver(() => draw(canvas, data, stats, other => {
          stack.push([id, relation, page, evidence]);
          focusNode(other);
        }));
        observer.observe(canvas);
      });
    }
    fetchNodes(1);
  }
  function svg(tag, attrs, text) {
    const element = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [key, value] of Object.entries(attrs)) element.setAttribute(key, value);
    if (text) element.textContent = text;
    return element;
  }
  function draw(canvas, data, stats, visit) {
    const narrow = canvas.clientWidth < 570;
    const width = narrow ? 346 : 760, center = width / 2;
    const height = narrow ? 92 + 104 * Math.ceil(data.items.length / 2) : 350;
    const root = svg('svg', { viewBox: '0 0 ' + width + ' ' + height, 'aria-label': '节点关系图' });
    const marker = svg('marker', { id: 'kg-tip', markerWidth: 8, markerHeight: 8, refX: 7, refY: 4, orient: 'auto-start-reverse' });
    marker.append(svg('path', { d: 'M0 0L8 4L0 8Z', fill: '#849b80' }));
    root.append(marker);
    const cy = narrow ? 42 : height / 2;
    function node(item, x, y, main) {
      const w = narrow ? 146 : 182;
      const g = svg('g', { transform: 'translate(' + x + ',' + y + ')', class: main ? 'hub' : 'leaf ' + item.type });
      if (!main) {
        g.setAttribute('role', 'button');
        g.setAttribute('tabindex', '0');
        g.setAttribute('aria-label', '查看' + item.label);
        g.onclick = () => visit(item.id);
        g.onkeydown = e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); visit(item.id); } };
      }
      const max = narrow ? 10 : 12;
      const label = item.label.length > max ? item.label.slice(0, max - 1) + '…' : item.label;
      g.append(svg('title', {}, item.label + ' · ' + item.id),
        svg('rect', { x: -w/2, y: -31, width: w, height: 62, rx: 11 }),
        svg('text', { y: -6, class: 'kg-type' }, stats.types[item.type] + '  ·  ' + item.degree),
        svg('text', { y: 15 }, label));
      root.append(g);
    }
    data.items.forEach((link, i) => {
      const sign = i % 2 ? 1 : -1;
      const row = Math.floor(i/2);
      const x = center + sign * (narrow ? 90 : 267);
      const y = narrow ? 146 + row * 104 : 175 + (row - (Math.ceil(data.items.length/2)-1)/2) * 108;
      const line = narrow ? `M${center} 73 V${y-43} H${x} V${y-32}`
        : `M${center+sign*91} ${cy} C${center+sign*131} ${cy},${center+sign*135} ${y},${x-sign*92} ${y}`;
      const edge = svg('path', { d: line, class: 'kg-edge', [link.outgoing ? 'marker-end' : 'marker-start']: 'url(#kg-tip)' });
      edge.append(svg('title', {}, link.relation + ' ' + Object.values(link.properties).join(' ')));
      root.append(edge, svg('text', { class: 'kg-label', x: narrow ? x : center+sign*134,
        y: narrow ? y-49 : (y+cy)/2-8 }, stats.relations[link.relation]));
      node(link.node, x, y, false);
    });
    node(data.node, center, cy, true);
    canvas.replaceChildren(root);
  }

  function ragPanel(content, stats, target) {
    metrics([['来源总数', stats.total, 'PostgreSQL'], ['参与检索', stats.indexed, (stats.total - stats.indexed) + ' 条未参与检索'],
      ['检索片段', stats.chunks, stats.linked_chunks == null ? '按来源分段' :
        stats.linked_chunks + ' 个片段关联 ' + stats.linked_nodes + ' 个图谱节点'], ['已建向量', stats.vectors || 0,
        stats.model ? stats.model + ' · ' + stats.dimensions + ' 维' : '仅 BM25']]);
    const panel = el('div', 'records-panel'), filters = el('div', 'kb-filters');
    const list = el('div', 'kb-docs');
    const q = search('搜索资料标题或完整 ID', reset);
    const cursors = [''];
    const params = { limit: 20 };
    filters.append(q);
    for (const [param, name, labels, counts] of [
      ['kind', '全部类别', stats.labels, stats.kinds], ['region', '全部地区', stats.regions],
      ['topic', '全部事项', stats.topics], ['status', '全部状态', statuses, stats.statuses],
      ['limit', '每页条数', {10: '10 条 / 页', 20: '20 条 / 页', 50: '50 条 / 页'}]
    ]) {
      const choices = {};
      for (const [k, v] of Object.entries(labels)) choices[k] = counts ? v + ' · ' + (counts[k] || 0) : v;
      filters.append(select(name, choices, v => { params[param] = v; reset(); }, params[param]));
    }
    panel.append(filters, list);
    const probe = el('details', 'kb-probe records-panel');
    const mode = stats.hybrid ? 'BM25 + 向量 · RRF 融合' : 'BM25' + (stats.vectors ? ' · 本地模型未启用' : '');
    probe.append(el('summary', '', '检索测试　' + mode));
    const form = el('form', 'kb-filters'), results = el('div', 'kb-results');
    const query = el('input');
    query.type = 'search';
    query.maxLength = 100;
    query.required = true;
    query.placeholder = '输入测试问题，请勿填写个人信息';
    query.setAttribute('aria-label', '检索测试问题');
    const area = select('测试地区', stats.regions, updateTopics, '440607');
    const topic = el('select');
    topic.setAttribute('aria-label', '测试事项');
    function updateTopics() {
      topic.replaceChildren();
      for (const id of (stats.scope[area.value] || []).slice().sort()) topic.add(new Option(stats.topics[id] || id, id));
    }
    updateTopics();
    const modes = stats.hybrid ? {hybrid:'混合检索', bm25:'仅 BM25', vector:'仅向量'} : {bm25:'仅 BM25'};
    const method = select('检索模式', modes, () => {}, stats.hybrid ? 'hybrid' : 'bm25');
    form.append(area, topic, method, query, el('button', 'secondary-button', '测试检索'));
    form.oninput = () => { active.delete(results); results.removeAttribute('aria-busy'); results.replaceChildren(); };
    form.onsubmit = event => {
      event.preventDefault();
      load(results, 'rag/search', {region:area.value, topic:topic.value, mode:method.value, q:query.value}, data => {
        results.replaceChildren();
        if (!data.items.length) results.append(el('p', 'kb-message', '该范围内没有匹配的片段。'));
        for (const hit of data.items) {
          const row = button('', () => showSource(hit, hit.page), 'kb-result');
          const badges = Object.entries(hit.ranks).map(([key, r]) =>
            (key === 'bm25' ? 'BM25' : '余弦相似度') + ' #' + r.rank + ' · ' + r.score);
          row.append(el('strong', '', hit.title + '　' + hit.section + ' ↗'),
            el('small', '', badges.join('　')), el('span', '', hit.preview));
          results.append(row);
        }
      });
    };
    probe.append(form, results);
    content.replaceChildren(probe, panel);
    const dialog = $('#kb-source');
    $('#kb-close').onclick = () => dialog.close();
    dialog.onclose = () => {
      if (!dialog.open) active.delete($('#kb-detail'));
    };
    function reset() {
      clearTimeout(timer);
      cursors.length = 1;
      fetchPage(1);
    }
    function showSource(item, page = 1) {
      $('#kb-title').textContent = item.title;
      $('#kb-detail').replaceChildren();
      dialog.showModal();
      dialog.scrollTop = 0;
      source(item.id, page);
    }
    function fetchPage(page) {
      load(list, 'rag', { ...params, q: q.value, after: cursors[page-1] }, data => {
        const rows = el('div');
        const head = el('div', 'kb-row kb-head');
        for (const h of ['资料标题 / 编号', '类别', '地区', '检索状态', '片段', '']) head.append(el('span', '', h));
        rows.append(head);
        for (const item of data.items) {
          const b = button('', () => showSource(item), 'kb-row');
          const title = el('div');
          title.append(el('strong', '', item.title), el('small', '', item.id));
          b.append(title, el('span', '', stats.labels[item.kind]), el('span', '', item.region),
            el('span', 'pill ' + item.status, statuses[item.status]), el('span', 'kb-num', item.chunks), el('span', '', '↗'));
          rows.append(b);
        }
        if (!data.items.length) rows.append(el('div', 'kb-message', '没有符合筛选条件的资料。'));
        const nav = pager('第 ' + page + ' 页 · 本页 ' + data.items.length + ' 条', page, data.next, n => {
          if (n > page) cursors[page] = data.next;
          fetchPage(n);
          panel.scrollIntoView({ block: 'start' });
        });
        list.replaceChildren(rows, nav);
      });
    }
    function source(id, page = 1, body = 1) {
      const detail = $('#kb-detail');
      load(detail, 'rag/source', { id, page, body }, item => {
        const m = item.metadata, hit = item.evidence;
        const meta = fields({ 类别: stats.labels[item.kind], 检索状态: statuses[item.status], 地区: item.region,
          关联事项: item.topics.map(t => stats.topics[t] || t), 版本: m.version, 事项编码: m.service_code,
          材料数量: m.material_count, 必要性: m.necessity_raw, 原件: m.originals, 复印件: m.copies,
          所属条目: m.parent_title, 关联问答数: m.faq_count, 核验时间: item.verified?.slice(0,10), 官方链接: m.url });
        detail.replaceChildren(meta);
        if (hit) {
          const lines = hit.lines ? ' · 第 ' + hit.lines.start + '–' + hit.lines.end + ' 行' : '';
          detail.append(pager('检索片段 ' + page + ' / ' + item.chunks, page, page < item.chunks,
            n => source(id, n, body)), el('small', '', hit.section + lines), el('blockquote', '', hit.text));
        } else detail.append(el('p', 'kb-note', '这条资料未进入问答检索索引。'));
        if (item.links?.length) {
          const block = el('div', 'kb-links');
          block.append(el('strong', '', '当前片段关联的图谱依据'), el('small', '', item.passage));
          for (const link of item.links) {
            const label = link.node.label + ' · 依据 ' + link.evidence_no + ' ↗';
            const b = button(label, () => open('kg', link));
            b.title = link.node_id + ' · ' + link.field;
            block.append(b);
          }
          detail.append(block);
        } else if (hit) detail.append(el('p', 'kb-note', '当前片段暂无已核验的图谱关联。'));
        if (!item.size) detail.append(el('p', 'kb-note', '当前快照未收录正文。'));
        else if (item.preview !== hit?.text || item.pages > 1) {
          detail.append(pager('原文 ' + body + ' / ' + item.pages + ' · ' + formatNumber(item.size) + ' 字',
            body, body < item.pages, n => source(id, page, n)), el('div', 'kb-text', item.preview));
        }
        detail.append(fields({ 记录编号: item.id, 上级编号: m.parent_id, 质量标记: m.quality_flags }));
      });
    }
    if (target) q.value = target.source_id;
    reset();
    if (target) showSource({ id: target.source_id, title: target.title }, target.page);
  }
  return { open, clear };
})();
