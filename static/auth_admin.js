(() => {
  let authMode = 'login';
  let currentUser = null;
  let allowRegister = true;
  let inviteRequired = false;

  function fmtTime(ts) {
    if (!ts) return '从未';
    const d = new Date(ts * 1000);
    return d.toLocaleString('zh-CN', { hour12: false });
  }

  function notify(msg) {
    try {
      if (typeof notice === 'function') {
        notice(msg);
        return;
      }
    } catch {}
    alert(msg);
  }

  function enhanceLoginForm() {
    const form = document.getElementById('loginForm');
    const pw = document.getElementById('password');
    if (!form || !pw || form.dataset.authEnhanced) return;
    form.dataset.authEnhanced = '1';

    const tabs = document.createElement('div');
    tabs.className = 'auth-tabs';
    tabs.innerHTML =
      '<button type="button" data-m="login" aria-pressed="true">登录</button><button type="button" data-m="register" aria-pressed="false">注册账号</button>';

    const userInput = document.createElement('input');
    userInput.id = 'authUsername';
    userInput.type = 'text';
    userInput.autocomplete = 'username';
    userInput.placeholder = '用户名';

    const inviteInput = document.createElement('input');
    inviteInput.id = 'authInvite';
    inviteInput.type = 'text';
    inviteInput.autocomplete = 'off';
    inviteInput.placeholder = '注册邀请码';
    inviteInput.hidden = true;

    pw.before(tabs, userInput);
    pw.after(inviteInput);

    const submitBtn = form.querySelector('button:not([type="button"])');
    const errEl = document.getElementById('loginError');

    function setMode(m) {
      authMode = m;
      form.querySelector('p').textContent =
        m === 'register' ? '创建你的私人漫画库' : '登录你的私人漫画与图片库';
      pw.autocomplete = m === 'register' ? 'new-password' : 'current-password';
      tabs
        .querySelectorAll('button')
        .forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.m === m)));
      if (m === 'register') {
        userInput.placeholder = '设置用户名（2-24位）';
        pw.placeholder = '设置密码（至少6位）';
        inviteInput.hidden = !inviteRequired;
        if (submitBtn) submitBtn.textContent = '注册并进入';
      } else {
        userInput.placeholder = '用户名';
        pw.placeholder = '密码';
        inviteInput.hidden = true;
        if (submitBtn) submitBtn.textContent = '登录图库';
      }
      if (errEl) errEl.textContent = '';
    }

    tabs.addEventListener('click', (e) => {
      const b = e.target.closest('button[data-m]');
      if (!b) return;
      if (b.dataset.m === 'register' && !allowRegister) {
        if (errEl) errEl.textContent = '管理员已关闭新用户注册';
        return;
      }
      setMode(b.dataset.m);
    });

    form.addEventListener(
      'submit',
      async (e) => {
        e.preventDefault();
        e.stopImmediatePropagation();
        if (errEl) errEl.textContent = '';
        const username = userInput.value.trim();
        const password = pw.value;
        const invite_code = inviteInput.value.trim();
        const url = authMode === 'register' ? '/auth/register' : '/auth/login';
        try {
          const r = await fetch(url, {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ username, password, invite_code }),
          });
          const d = await r.json().catch(() => ({}));
          if (!r.ok) throw new Error(d.error || '操作失败');
          location.reload();
        } catch (err) {
          if (errEl) errEl.textContent = err.message || '登录失败';
        }
      },
      true,
    );

    window.__syncAuthTabs = () => {
      const regBtn = tabs.querySelector('[data-m="register"]');
      if (regBtn) regBtn.hidden = !allowRegister;
      if (authMode === 'register') inviteInput.hidden = !inviteRequired;
    };
  }

  function ensureAdminView() {
    const main = document.getElementById('mainContent');
    if (!main) return null;
    let view = document.getElementById('adminView');
    if (view) return view;
    view = document.createElement('section');
    view.id = 'adminView';
    view.hidden = true;
    view.innerHTML = `
   <h1>管理后台</h1>
   <div class="adm-stats" id="admStats"></div>
   <div class="adm-card">
    <h2>注册与访问控制</h2>
    <div class="adm-row">
     <label style="display:flex;align-items:center;gap:6px;cursor:pointer"><input type="checkbox" id="admAllowReg"> 允许新用户注册</label>
     <input type="text" id="admInviteCode" placeholder="可选：注册邀请码（留空则不限制）" style="min-width:240px">
     <button type="button" id="admSaveSettings">保存设置</button>
    </div>
   </div>
   <div class="adm-card">
    <h2>新建用户</h2>
    <div class="adm-row">
     <input type="text" id="admNewUser" placeholder="用户名（2-24位）">
     <input type="password" id="admNewPass" placeholder="初始密码（至少6位）">
     <select id="admNewRole"><option value="user">普通用户</option><option value="admin">管理员</option></select>
     <button type="button" id="admCreateUser">创建用户</button>
    </div>
   </div>
   <div class="adm-card">
    <h2>用户列表</h2>
    <div class="adm-table-wrap">
     <table class="adm-table">
      <thead><tr><th>ID</th><th>用户名</th><th>角色</th><th>状态</th><th>注册时间</th><th>最近登录</th><th>操作</th></tr></thead>
      <tbody id="admUserRows"></tbody>
     </table>
    </div>
   </div>`;
    main.append(view);

    view.querySelector('#admSaveSettings').addEventListener('click', async () => {
      try {
        await api('/api/admin/settings', {
          method: 'POST',
          body: JSON.stringify({
            allow_register: view.querySelector('#admAllowReg').checked,
            invite_code: view.querySelector('#admInviteCode').value.trim(),
          }),
        });
        notify('后台设置已保存');
        loadAdminOverview();
      } catch (e) {
        notify(e.message);
      }
    });

    view.querySelector('#admCreateUser').addEventListener('click', async () => {
      const username = view.querySelector('#admNewUser').value.trim();
      const password = view.querySelector('#admNewPass').value;
      const role = view.querySelector('#admNewRole').value;
      try {
        await api('/api/admin/users', {
          method: 'POST',
          body: JSON.stringify({ username, password, role }),
        });
        view.querySelector('#admNewUser').value = '';
        view.querySelector('#admNewPass').value = '';
        notify('用户创建成功');
        loadAdminOverview();
      } catch (e) {
        notify(e.message);
      }
    });

    return view;
  }

  const ui = (tag, text = '', cls = '') => {
    const e = document.createElement(tag);
    e.className = cls;
    e.textContent = text;
    return e;
  };
  let activitySeq = 0;
  function accountPanel(view, users) {
    let box = view.querySelector('#admActivity');
    if (!box) {
      box = ui('section', '', 'adm-card');
      box.id = 'admActivity';
      box.innerHTML =
        '<h2>账号活动与用量</h2><div class="adm-row"><select aria-label="选择账号" id="actUser"></select><select aria-label="用量统计周期" id="actPeriod"><option value="today">今天</option><option value="week">近 7 天</option><option value="month">近 30 天</option><option value="all">统计以来</option></select><button class="quiet" type="button">刷新</button></div><div class="act-body" aria-live="polite"></div>';
      view.querySelector('#admStats').after(box);
      box.onchange = () => loadActivity(box);
      box.querySelector('button').onclick = () => loadActivity(box);
    }
    const sel = box.querySelector('#actUser'),
      last = sel.value;
    sel.replaceChildren(
      ...[...users, { username: '内置管理员', id: 0 }].map(
        (u) => new Option(u.username + ' · #' + u.id, u.id),
      ),
    );
    if ([...sel.options].some((o) => o.value === last)) sel.value = last;
    loadActivity(box);
  }
  async function loadActivity(box, offset = 0) {
    const uid = box.querySelector('#actUser').value,
      period = box.querySelector('#actPeriod').value;
    const body = box.querySelector('.act-body'),
      seq = ++activitySeq;
    body.textContent = '正在加载…';
    try {
      const activity = await api('/api/admin/activity/' + uid + '?period=' + period + '&offset=' + offset);
      if (seq !== activitySeq) return;
      renderActivityReport(box, body, activity, offset);
    } catch (e) {
      if (seq === activitySeq) body.textContent = e.message;
    }
  }
  function renderActivityReport(box, body, activity, offset) {
    const stats = ui('div', '', 'adm-stats'),
      amounts = Object.fromEntries(activity.metrics.map((x) => [x.metric, x.amount]));
    const count = (k) => (amounts[k] || 0).toLocaleString('zh-CN');
    for (const [title, value] of [
      ['模型响应', ((amounts.gemini || 0) + (amounts.fallback || 0)).toLocaleString()],
      ['已报告 Token', count('tokens')],
      ['Komiic 图片票据', count('ticket')],
      ['新生成彩页', count('color')],
    ]) {
      const tile = ui('div', '', 'adm-stat');
      tile.append(ui('small', title), ui('strong', value));
      stats.append(tile);
    }
    body.replaceChildren(stats);
    body.append(
      ui(
        'p',
        (activity.since
          ? '统计始于 ' + activity.since + '（北京时间）。'
          : '按北京时间统计上线后的用量。') +
          '票据数与模型返回的 Token 仅作使用记录，实际扣费、剩余额度以服务商为准。缓存复用单列。',
        'muted',
      ),
    );
    if (amounts.unknown)
      body.append(ui('p', count('unknown') + ' 次模型响应没有返回 Token 数，未计入总量。', 'muted'));
    appendActivityTable(
      body,
      '功能使用明细',
      ['功能', '用量', '最近使用'],
      activity.metrics.map((r) => [
        activity.labels[r.metric] || r.metric,
        count(r.metric),
        fmtTime(r.updated),
      ]),
      '该时段暂无使用记录',
    );
    const states = {
      queued: '等待',
      running: '处理中',
      done: '完成',
      paused: '暂停',
      partial: '部分完成',
      error: '失败',
    };
    appendActivityTable(
      body,
      '上色任务 · 当前',
      ['作品', '进度', '状态', '更新时间'],
      activity.jobs.map((j) => [
        j.title,
        [
          j.done_chapters + '/' + j.total_chapters + ' 章',
          j.cur_chapter_title,
          j.cur_page_total ? j.cur_page_done + '/' + j.cur_page_total + ' 页' : '',
        ]
          .filter(Boolean)
          .join(' · '),
        states[j.status] || j.status,
        fmtTime(j.updated_at),
      ]),
      '暂无上色任务',
    );
    const anchor = ui('div');
    body.append(anchor);
    appendActivityTable(
      body,
      '阅读历史 · 每部作品最后进度',
      ['作品', '来源', '章节', '页码', '最近阅读'],
      (activity.history || []).map((r) => [
        r.title,
        r.source || '—',
        r.chapter_title || '—',
        r.page + ' / ' + r.total_pages,
        fmtTime(r.updated_at),
      ]),
      activity.history === null ? '阅读记录暂时不可用，请重试' : '暂无阅读记录',
    );
    const row = ui('div', '', 'adm-row');
    for (const [name, to, show] of [
      ['上一页', offset - 25, offset > 0],
      ['下一页', offset + 25, activity.more],
    ]) {
      if (!show) continue;
      const b = ui('button', name, 'quiet');
      b.type = 'button';
      b.onclick = () => loadActivity(box, to);
      row.append(b);
    }
    body.append(row);
    if (offset) anchor.scrollIntoView({ block: 'start' });
  }
  function appendActivityTable(body, title, headers, rows, empty) {
    body.append(ui('h3', title));
    if (!rows.length) {
      body.append(ui('p', empty, 'muted'));
      return;
    }
    const wrap = ui('div', '', 'adm-table-wrap'),
      t = ui('table', '', 'adm-table');
    for (const [i, row] of [headers, ...rows].entries()) {
      const r = t.insertRow();
      for (const value of row) r.append(ui(i ? 'td' : 'th', value));
    }
    wrap.append(t);
    body.append(wrap);
  }

  async function loadAdminOverview() {
    const view = ensureAdminView();
    if (!view) return;
    try {
      const d = await api('/api/admin/overview');
      const st = d.stats || {};
      accountPanel(view, d.users || []);
      view.querySelector('#admStats').innerHTML = `
    <div class="adm-stat"><small>注册用户</small><strong>${st.total_users || 0}</strong></div>
    <div class="adm-stat"><small>活跃账号</small><strong>${st.active_users || 0}</strong></div>
    <div class="adm-stat"><small>AI 翻译缓存页</small><strong>${st.translated_pages || 0}</strong></div>
    <div class="adm-stat"><small>AI 总结缓存</small><strong>${st.summaries || 0}</strong></div>`;
      view.querySelector('#admAllowReg').checked = !!d.settings?.allow_register;
      view.querySelector('#admInviteCode').value = d.settings?.invite_code || '';

      const tbody = view.querySelector('#admUserRows');
      tbody.replaceChildren();
      for (const u of d.users || []) {
        const tr = document.createElement('tr');
        tr.innerHTML = `<td>${u.id}</td><td><strong>${u.username}</strong></td>
     <td><span class="adm-badge ${u.role}">${u.role === 'admin' ? '管理员' : '普通用户'}</span></td>
     <td><span class="adm-badge ${u.status}">${u.status === 'active' ? '正常' : '已禁用'}</span></td>
     <td>${fmtTime(u.created_at)}</td><td>${fmtTime(u.last_login)}</td>
     <td class="adm-actions"></td>`;
        const acts = tr.querySelector('.adm-actions');
        const bRole = document.createElement('button');
        bRole.className = 'quiet';
        bRole.textContent = u.role === 'admin' ? '降为普通' : '设为管理';
        bRole.onclick = async () => {
          try {
            await api('/api/admin/users/' + u.id, {
              method: 'PATCH',
              body: JSON.stringify({ role: u.role === 'admin' ? 'user' : 'admin' }),
            });
            loadAdminOverview();
          } catch (e) {
            notify(e.message);
          }
        };

        const bStat = document.createElement('button');
        bStat.className = 'quiet';
        bStat.textContent = u.status === 'active' ? '禁用' : '启用';
        bStat.onclick = async () => {
          try {
            await api('/api/admin/users/' + u.id, {
              method: 'PATCH',
              body: JSON.stringify({ status: u.status === 'active' ? 'disabled' : 'active' }),
            });
            loadAdminOverview();
          } catch (e) {
            notify(e.message);
          }
        };

        const bPw = document.createElement('button');
        bPw.className = 'quiet';
        bPw.textContent = '改密';
        bPw.onclick = async () => {
          const np = prompt('输入 ' + u.username + ' 的新密码（至少6位）：');
          if (!np) return;
          try {
            await api('/api/admin/users/' + u.id, {
              method: 'PATCH',
              body: JSON.stringify({ password: np }),
            });
            notify('密码已重置');
          } catch (e) {
            notify(e.message);
          }
        };

        const bDel = document.createElement('button');
        bDel.className = 'quiet';
        bDel.textContent = '删除';
        bDel.onclick = async () => {
          if (!confirm('高风险操作：确定要永久删除账号「' + u.username + '」吗？此操作不可撤销。')) return;
          if (!confirm('确定删除用户 ' + u.username + '？')) return;
          try {
            await api('/api/admin/users/' + u.id, { method: 'DELETE' });
            loadAdminOverview();
          } catch (e) {
            notify(e.message);
          }
        };

        const info = ui('button', '查看活动', 'quiet');
        info.onclick = () => {
          const box = view.querySelector('#admActivity');
          box.querySelector('#actUser').value = u.id;
          loadActivity(box);
          box.scrollIntoView({ block: 'start' });
        };
        acts.append(info, bRole, bStat, bPw, bDel);
        tbody.append(tr);
      }
      if (!(d.users || []).length) {
        const tr = document.createElement('tr');
        tr.innerHTML =
          '<td colspan="7" style="text-align:center;opacity:.6">暂无注册用户（当前仅内置主管理员）</td>';
        tbody.append(tr);
      }
    } catch (e) {
      notify(e.message || '加载后台失败');
    }
  }

  function mountSidebarControls() {
    const bottom = document.querySelector('.sidebar-bottom');
    if (!bottom || !currentUser) return;

    if (!document.getElementById('authUserPill')) {
      const pill = document.createElement('div');
      pill.id = 'authUserPill';
      pill.className = 'auth-user-pill';
      pill.innerHTML =
        '<strong>' +
        currentUser.username +
        '</strong> · ' +
        (currentUser.role === 'admin' ? '管理员' : '用户');
      bottom.prepend(pill);
    }

    if (currentUser.role === 'admin' && !document.getElementById('adminTab')) {
      const btn = document.createElement('button');
      btn.id = 'adminTab';
      btn.className = 'quiet';
      btn.type = 'button';
      btn.innerHTML = '<span>管理后台</span>';
      btn.addEventListener('click', () => {
        const main = document.getElementById('mainContent');
        if (main) main.querySelectorAll(':scope > section').forEach((s) => (s.hidden = true));
        const v = ensureAdminView();
        if (v) {
          v.hidden = false;
          loadAdminOverview();
        }
      });
      bottom.prepend(btn);

      document.querySelectorAll('.sidebar-nav button, #settingsTab').forEach((nb) => {
        nb.addEventListener('click', () => {
          const v = document.getElementById('adminView');
          if (v) v.hidden = true;
        });
      });
    }
  }

  async function init() {
    enhanceLoginForm();
    try {
      const r = await fetch('/auth/me', { credentials: 'same-origin' });
      const d = await r.json();
      allowRegister = d.allow_register !== false;
      inviteRequired = !!d.invite_required;
      if (window.__syncAuthTabs) window.__syncAuthTabs();
      if (d.logged && d.user) {
        currentUser = d.user;
        window.__canR18 = d.user.role === 'admin';
        if (!window.__canR18) {
          localStorage.setItem('rman_r18', '0');
          try {
            if (typeof r18Mode !== 'undefined' && r18Mode) {
              r18Mode = false;
              if (typeof syncR18UI === 'function') syncR18UI();
            }
          } catch {}
        }
        mountSidebarControls();
      }
    } catch {}
  }

  init();
})();
