(() => {
  'use strict';
  const trigger = document.getElementById('rmanLinkOpen');
  if (!trigger || document.getElementById('rmanLinkDialog')) return;
  const dlg = document.createElement('dialog');
  dlg.id = 'rmanLinkDialog';
  dlg.setAttribute('aria-labelledby', 'rmanLinkHeading');
  dlg.innerHTML = [
    '<header><h2 id="rmanLinkHeading">链接收件箱</h2><button type="button" class="quiet" data-close>关闭</button></header>',
    '<p class="muted">收藏公开链接，整理视频或文章摘录，再生成站内博客草稿。内容仅自己可见。</p>',
    '<form data-intake>',
    '<label>公开链接<input name="url" type="url" maxlength="2048" placeholder="https://" required></label>',
    '<label>标题（可选）<input name="title" maxlength="240"></label>',
    '<details><summary>添加备注或授权文字</summary>',
    '<label>收藏备注（可选）<textarea name="note" maxlength="4000" rows="2"></textarea></label>',
    '<label>用于摘要的简介、字幕或正文（可选）<textarea name="sourceText" maxlength="20000" rows="3"></textarea></label>',
    '<label class="rman-link-check"><input type="checkbox" name="permitted">我有权使用上述文字</label></details>',
    '<label class="rman-link-check"><input type="checkbox" name="aiConsent">允许发送授权文字给已配置的 AI 服务来生成摘要（请勿提供敏感资料）</label>',
    '<div class="rman-link-actions"><button type="submit" name="action" value="bookmark">加入阅读列表</button>',
    '<button type="submit" name="action" class="quiet" value="analyze">生成摘要</button></div></form>',
    '<p role="status" aria-live="polite" data-status></p>',
    '<section aria-labelledby="rmanLinkRecords"><h3 id="rmanLinkRecords">我的记录</h3>',
    '<div data-records></div><button type="button" class="quiet" data-more hidden>加载更多</button></section>',
  ].join('');
  document.body.append(dlg);
  const form = dlg.querySelector('[data-intake]');
  const status = dlg.querySelector('[data-status]');
  const records = dlg.querySelector('[data-records]');
  const more = dlg.querySelector('[data-more]');
  let offset = 0;
  let busy = false;
  let justCreated = null;

  async function api(suffix = '', method = 'GET', data) {
    const opts = { method, cache: 'no-store', credentials: 'same-origin', headers: {} };
    if (method !== 'GET') {
      const state = await fetch('/session', { credentials: 'same-origin', cache: 'no-store' });
      if (!state.ok) throw new Error('登录状态检查失败');
      const session = await state.json();
      if (!session.logged || !session.csrf) throw new Error('请先登录');
      opts.headers['X-CSRF-Token'] = session.csrf;
      if (data !== undefined) {
        opts.headers['Content-Type'] = 'application/json';
        opts.body = JSON.stringify(data);
      }
    }
    const res = await fetch('/api/link-intake' + suffix, opts);
    let json;
    try {
      json = await res.json();
    } catch {
      throw new Error('服务暂不可用');
    }
    if (!res.ok) throw new Error(json.error || '操作未完成');
    return json;
  }

  const node = (tag, words) => {
    const elt = document.createElement(tag);
    if (words !== undefined) elt.textContent = words;
    return elt;
  };
  const button = (text, onClick) => {
    const el = node('button', text);
    el.type = 'button';
    el.className = 'quiet';
    el.addEventListener('click', onClick);
    return el;
  };

  async function work(message, task) {
    if (busy) return;
    busy = true;
    status.textContent = '处理中…';
    [...dlg.querySelectorAll('button:not([data-close])')].forEach((el) => (el.disabled = true));
    try {
      await task();
      status.textContent = message;
    } catch (error) {
      status.textContent = error.message || '操作失败，请重试';
    } finally {
      busy = false;
      [...dlg.querySelectorAll('button:not([data-close])')].forEach((el) => (el.disabled = false));
    }
  }
  const mutation = (id, data, message, method = 'PATCH') =>
    work(message, async () => {
      const result = await api('/' + encodeURIComponent(id), method, data);
      justCreated = data?.action === 'draft' ? result.item.id : null;
      await refresh();
    });

  function render(item) {
    const row = node('article');
    row.className = 'rman-link-record';
    const state =
      item.kind === 'post'
        ? item.status === 'draft'
          ? '博客草稿'
          : '已站内发布 · 仅自己可见'
        : item.kind === 'bookmark'
          ? item.read
            ? '已读'
            : '待读'
          : item.archived
            ? '已归档'
            : '已摘要';
    const headline = node('h4', item.title);
    const method = item.kind === 'bookmark' ? '' : item.summaryMode === 'ai' ? 'AI 摘要' : '原文摘录';
    row.append(headline, node('small', [state, item.basis, method].filter(Boolean).join(' · ')));
    if (item.aiFallback) row.append(node('small', 'AI 暂不可用，已改用本地摘录。'));
    try {
      const parsed = new URL(item.url);
      if (['https:', 'http:'].includes(parsed.protocol)) {
        const source = node('a', '打开原链接');
        source.href = parsed.href;
        source.target = '_blank';
        source.rel = 'noopener noreferrer';
        row.append(source);
      }
    } catch {
      /* invalid old record */
    }
    const content = item.summary || item.body || item.note;
    if (content) {
      const body = node('p', content);
      body.className = 'rman-link-text';
      row.append(body);
    }
    const actions = node('div');
    actions.className = 'rman-link-actions';
    if (item.kind === 'bookmark') {
      actions.append(
        button(item.read ? '标为待读' : '标为已读', () =>
          mutation(item.id, { action: 'read', read: !item.read }, item.read ? '已标为待读' : '已标为已读'),
        ),
      );
    } else if (item.kind === 'analysis') {
      if (!item.archived)
        actions.append(button('归档摘要', () => mutation(item.id, { action: 'archive' }, '摘要已归档')));
      actions.append(
        button('生成博客草稿', () => mutation(item.id, { action: 'draft' }, '已生成博客草稿')),
      );
    } else if (item.kind === 'post' && item.status === 'draft') {
      const edit = node('details');
      edit.append(node('summary', '编辑草稿'));
      edit.open = justCreated === item.id;
      const editForm = node('form');
      const title = node('input');
      title.value = item.title;
      title.maxLength = 240;
      title.required = true;
      const titleLabel = node('label', '标题');
      titleLabel.append(title);
      const body = node('textarea');
      body.value = item.body;
      body.maxLength = 24000;
      body.rows = 5;
      body.required = true;
      const bodyLabel = node('label', '正文');
      bodyLabel.append(body);
      const save = node('button', '保存草稿');
      save.type = 'submit';
      editForm.append(titleLabel, bodyLabel, save);
      editForm.addEventListener('submit', (event) => {
        event.preventDefault();
        mutation(item.id, { action: 'edit', title: title.value, body: body.value }, '草稿已保存');
      });
      edit.append(editForm);
      row.append(edit);
      actions.append(
        button('发布到站内', () => {
          if (window.confirm('发布已保存的草稿？仍只有你自己可见，不会发布到其他网站。'))
            mutation(item.id, { action: 'publish', confirmed: true }, '已发布到站内');
        }),
      );
    }
    actions.append(
      button('删除记录', () => {
        if (window.confirm('确定删除这条记录？此操作无法撤销。'))
          mutation(item.id, undefined, '已删除', 'DELETE');
      }),
    );
    row.append(actions);
    return row;
  }
  async function refresh(append = false) {
    const page = await api('?offset=' + (append ? offset : 0));
    if (!append) {
      records.replaceChildren();
      offset = 0;
      records.scrollTop = 0;
    }
    if (!page.items.length && !offset) records.append(node('p', '还没有收藏、摘要或博客草稿。'));
    page.items.forEach((item) => records.append(render(item)));
    offset += page.items.length;
    more.hidden = !page.more;
    justCreated = null;
  }
  trigger.addEventListener('click', () => {
    if (dlg.open) return;
    dlg.showModal();
    work('', () => refresh());
  });
  dlg.querySelector('[data-close]').addEventListener('click', () => dlg.close());
  dlg.addEventListener('close', () => {
    form.reset();
    records.replaceChildren();
    more.hidden = true;
  });
  more.addEventListener('click', () => work('', () => refresh(true)));
  form.addEventListener('submit', (event) => {
    event.preventDefault();
    const formData = new FormData(form);
    const action = event.submitter?.value || 'bookmark';
    formData.set('action', action);
    const data = Object.fromEntries(formData);
    data.permitted = formData.has('permitted');
    data.aiConsent = formData.has('aiConsent');
    work(action === 'bookmark' ? '已加入阅读列表' : '已生成记录，请核对原文', async () => {
      await api('', 'POST', data);
      form.reset();
      await refresh();
    });
  });
})();
