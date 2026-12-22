(() => {
  'use strict';
  const sidebar = document.querySelector('.sidebar-bottom');
  const app = document.getElementById('app');
  if (!sidebar || !app || typeof api !== 'function') return;
  const base = '/api/rman/notifications';
  const languages = {'zh':'简体中文', 'zh-hk':'繁体中文', 'en':'英语', 'ja':'日语', 'ko':'韩语', 'all':'所有语言'};
  const names = {webhook:'Webhook', email:'邮件'};
  const deliveryStates = {pending:'待确认', claimed:'发送已提交', sent:'渠道已接收', unknown:'送达未确认'};
  const node = (tag, text, cls) => {
    const n = document.createElement(tag);
    if (text !== undefined) n.textContent = text;
    if (cls) n.className = cls;
    return n;
  };
  const control = (text, click) => {
    const b = node('button', text, 'quiet');
    b.type = 'button';
    if (click) b.addEventListener('click', () => act(b, click));
    return b;
  };
  const field = (text, input) => {
    const l = node('label', undefined, 'rn-field');
    l.append(node('span', text), input);
    return l;
  };
  const pick = (choices) => {
    const e = node('select');
    for (const [id, label] of Object.entries(choices)) {
      const option = node('option', label);
      option.value = id;
      e.append(option);
    }
    return e;
  };
  const fillPick = (e, choices) => {
    const previous = e.value;
    e.replaceChildren(...pick(choices).children);
    if (Object.hasOwn(choices, previous)) e.value = previous;
  };
  const post = (route, data, method = 'POST') =>
    api(base + route, {method, body: JSON.stringify(data)});
  const readableDate = epoch => new Date(epoch * 1000).toLocaleString('zh-CN');
  const main = node('dialog', undefined, 'rn-tools');
  main.id = 'rmanNotifications';
  main.setAttribute('aria-labelledby','rn-title');
  const head = node('header', undefined, 'rn-header');
  const title = node('h2', '报告与章节通知');
  title.id = 'rn-title';
  const close = control('关闭');
  close.addEventListener('click', () => main.close());
  head.append(title, close);
  const status = node('p', '', 'muted rn-status');
  status.setAttribute('role','status');
  const content = node('div', undefined, 'rn-content');
  content.hidden = true;
  main.append(head, status, content);
  app.append(main);
  const open = control('');
  open.id = 'rmanNotificationsOpen';
  open.setAttribute('aria-label', '报告与章节通知');
  open.setAttribute('aria-haspopup', 'dialog');
  open.title = '报告与章节通知';
  const icon = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  icon.setAttribute('class', 'icon');
  icon.setAttribute('viewBox', '0 0 24 24');
  icon.setAttribute('aria-hidden', 'true');
  const iconPath = document.createElementNS('http://www.w3.org/2000/svg','path');
  iconPath.setAttribute('d','M5 17h14l-2-4V9a5 5 0 0 0-10 0v4zm5 3h4');
  icon.append(iconPath);
  open.append(icon, node('span', '报告与通知'));
  open.addEventListener('click', () => {
    if (!main.open) main.showModal();
    void refresh();
  });
  sidebar.insertBefore(open, sidebar.querySelector('#logout'));
  let generation = 0;

  function announce(text) {
    status.textContent = text;
  }
  async function act(button, fn) {
    if (button.disabled) return;
    button.disabled = true;
    try {
      await fn();
    } catch (e) {
      if (main.open) announce(e.message || '操作失败，请稍后重试。');
    } finally {
      if (button.isConnected) button.disabled = false;
    }
  }
  function card(title, description) {
    const section = node('section', undefined, 'rn-card');
    section.append(node('h3', title), node('p', description, 'muted'));
    content.append(section);
    return section;
  }
  const reports = card('问题报告', '报告只在站内保存。AI 仅接收你选的分类，不接收说明、日志或账号资料。');
  const reportForm = node('form', undefined, 'rn-form');
  const area = pick({}), kind = pick({}), note = node('textarea');
  note.maxLength = 600;
  note.rows = 3;
  note.placeholder = '描述看到的现象，请勿填写密码、Cookie 或密钥。';
  const saveReport = node('button', '保存问题报告');
  const reportList = node('div', undefined, 'rn-list');
  reportForm.append(field('问题位置', area), field('问题类型', kind), field('补充说明（可选）', note), saveReport);
  reports.append(reportForm, reportList);

  const subscriptions = card('章节订阅', '目前支持 MangaDex。保存订阅后，打开同语言的完整章节列表建立基线；以后再次查看章节列表时发现新章节，才会生成通知。');
  const subForm = node('form', undefined, 'rn-form');
  const work = node('input'), lang = pick(languages);
  work.required = true;
  work.maxLength = 36;
  work.pattern = '[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}';
  work.autocomplete = 'off';
  work.placeholder = 'MangaDex 作品链接中 /title/ 后的 UUID';
  const subscribe = node('button', '订阅章节更新');
  const subList = node('div', undefined, 'rn-list');
  subForm.append(field('MangaDex 作品 UUID', work), field('章节语言', lang), subscribe);
  subscriptions.append(subForm, subList);

  const channels = card('发送渠道', '站内通知始终可用。Webhook 和邮件默认关闭，只允许管理员使用服务器预设的目的地。开启只会加入待发送队列，不会自动外发。');
  const channelList = node('div', undefined, 'rn-list');
  channels.append(channelList);
  const outbox = card('通知记录', '先预览有效负载，再决定是否外发。外发内容不会包含作品标题、报告或阅读历史。');
  const eventList = node('div', undefined, 'rn-list');
  outbox.append(eventList);
  const refreshButton = control('刷新报告与通知', () => refresh('已刷新。'));
  content.append(refreshButton);

  reportForm.addEventListener('submit', event => {
    event.preventDefault();
    void act(saveReport, async () => {
      await post('/reports', {area: area.value, kind: kind.value, note: note.value});
      note.value = '';
      await refresh('问题报告已保存。');
    });
  });
  subForm.addEventListener('submit', event => {
    event.preventDefault();
    void act(subscribe, async () => {
      await post('/subscriptions', {work: work.value.trim(), lang: lang.value});
      work.value = '';
      await refresh('已订阅。首次看到的章节不会生成更新通知。');
    });
  });
  main.addEventListener('close', () => {
    ++generation;
    content.hidden = true;
    note.value = '';
    work.value = '';
    for (const list of [reportList, subList, channelList, eventList]) list.replaceChildren();
    announce('');
  });
  document.getElementById('logout')?.addEventListener('click', () => {
    if (main.open) main.close();
  }, true);

  function render(d) {
    fillPick(area, d.areas);
    fillPick(kind, d.kinds);
    reportList.replaceChildren();
    if (!d.reports.length) reportList.append(node('p', '暂无问题报告。', 'muted'));
    for (const r of d.reports) {
      const entry = node('article', undefined, 'rn-item');
      entry.append(node('strong', d.areas[r.area] + ' · ' + d.kinds[r.kind]),
                   node('time', readableDate(r.created), 'muted'));
      if (r.note) entry.append(node('p', r.note, 'rn-copy'));
      if (r.analysis) entry.append(node('p', 'AI 排查建议', 'muted'), node('p', r.analysis, 'rn-copy'));
      else if (d.aiEnabled) {
        entry.append(control('仅用分类获取 AI 建议', async () => {
          announce('正在获取 AI 排查建议…');
          await post('/reports/' + r.id + '/analyze', {confirm:true});
          await refresh('AI 排查建议已保存。');
        }));
      } else entry.append(node('p', '报告分析未启用。', 'muted'));
      reportList.append(entry);
    }
    subList.replaceChildren();
    if (!d.subscriptions.length) subList.append(node('p', '暂无章节订阅。', 'muted'));
    for (const s of d.subscriptions) {
      const entry = node('article', undefined, 'rn-item');
      const a = node('a', '打开 MangaDex 作品 ' + s.work);
      a.href = 'https://mangadex.org/title/' + encodeURIComponent(s.work);
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      entry.append(a, node('p', languages[s.lang] + ' · ' + (s.observed ? '已建立基线' : '等待首次观察'), 'muted'),
                   control('取消此订阅', async () => {
                     await post('/subscriptions', {work:s.work, lang:s.lang}, 'DELETE');
                     await refresh('已取消订阅，未发送的队列项已移除。');
                   }));
      subList.append(entry);
    }
    channelList.replaceChildren();
    for (const [id, name] of Object.entries(names)) {
      const channel = d.channels[id];
      const entry = node('article', undefined, 'rn-item');
      entry.append(node('strong', name),
                   node('p', channel.configured ? (channel.enabled ? '已开启入队' : '未开启入队') : '服务器未配置', 'muted'));
      if (channel.destination) entry.append(node('p', '预设目的地：' + channel.destination, 'rn-copy'));
      if (channel.configured && d.admin) {
        entry.append(control(channel.enabled ? '关闭此渠道' : '开启入队', async () => {
          await post('/channels/' + id, {enabled: !channel.enabled}, 'PUT');
          await refresh(channel.enabled ? '渠道已关闭。' : '仅从今后的更新开始入队。');
        }));
      }
      channelList.append(entry);
    }
    eventList.replaceChildren();
    if (!d.events.length) eventList.append(node('p', '暂无章节更新通知。', 'muted'));
    for (const e of d.events) {
      const entry = node('article', undefined, 'rn-item');
      entry.append(node('strong', 'MangaDex 章节更新 · ' + languages[e.language]),
                   node('time', readableDate(e.created), 'muted'));
      const link = node('a', '打开更新章节');
      link.href = 'https://mangadex.org/chapter/' + encodeURIComponent(e.chapterId);
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      entry.append(link);
      const states = Object.entries(e.channels).map(([id, state]) => names[id] + '：' + deliveryStates[state]);
      entry.append(node('p', states.join('，') || '仅站内显示', 'muted'));
      const preview = node('div', undefined, 'rn-preview');
      const opener = control('预览通知内容', async () => {
        const g = generation;
        const result = await api(base + '/events/' + e.id + '/preview');
        if (g !== generation || !preview.isConnected) return;
        const payloadTitle = Object.hasOwn(e.channels, 'webhook') ? 'Webhook 请求正文' : '更新信息';
        preview.replaceChildren(node('strong', payloadTitle), node('pre', JSON.stringify(result.payload, null, 2)));
        if (result.emailPreview) {
          preview.append(node('strong', '邮件预览'), node('p', result.emailPreview.subject),
                         node('pre', result.emailPreview.text));
        }
        if (!d.admin) return;
        for (const [id, state] of Object.entries(e.channels)) {
          const channel = d.channels[id];
          if (state !== 'pending' || !channel.enabled) continue;
          if (!d.deliveryEnabled) {
            preview.append(node('p', '服务器仅允许预览，外部发送已关闭。', 'muted'));
            break;
          }
          const b = control('确认通过' + names[id] + '发送', async () => {
            announce('正在发送通知…');
            try {
              await post('/events/' + e.id + '/deliver/' + id, {confirm:true});
              await refresh('通知已送达渠道。');
            } catch (error) {
              await refresh(error.message);
            }
          });
          if (channel.destination) b.title = '目的地：' + channel.destination;
          preview.append(b);
        }
      });
      entry.append(opener, preview);
      eventList.append(entry);
    }
  }

  async function refresh(message) {
    if (!main.open || app.hidden) return;
    const current = ++generation;
    announce('正在读取报告与通知…');
    try {
      const data = await api(base);
      if (current !== generation) return;
      render(data);
      content.hidden = false;
      announce(message || '');
    } catch (e) {
      if (current !== generation) return;
      announce(e.message || '读取失败。');
      status.append(' ', control('重试', () => refresh()));
    }
  }
})();
