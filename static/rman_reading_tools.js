(() => {
  'use strict';
  const MAX_CHAPTER = 48 * 1024 ** 2;
  const MAX_TOTAL = 150 * 1024 ** 2;
  const MAX_ENTRIES = 12;
  const MAX_PAGE = 12 * 1024 ** 2;
  const API = '/api/rman-reading/';
  const OFFLINE = '/rman-offline/';
  const DB = 'rman-offline-reading-v1';
  const channel = typeof BroadcastChannel === 'function' ? new BroadcastChannel(DB) : null;
  const node = (tag, text, cls) => {
    const e = document.createElement(tag);
    if (text) e.textContent = text;
    if (cls) e.className = cls;
    return e;
  };
  const button = (text) => {
    const e = node('button', text, 'quiet');
    e.type = 'button';
    return e;
  };
  function connect() {
    return new Promise((resolve, reject) => {
      if (!window.indexedDB) return reject(new Error('浏览器不支持离线存储'));
      const req = indexedDB.open(DB, 1);
      req.onupgradeneeded = () => {
        req.result.createObjectStore('meta');
        req.result.createObjectStore('chapters', { keyPath: 'key' });
      };
      req.onerror = () => reject(req.error);
      req.onsuccess = () => {
        req.result.onversionchange = () => req.result.close();
        resolve(req.result);
      };
    });
  }
  function req(r) {
    return new Promise((ok, bad) => {
      r.onsuccess = () => ok(r.result);
      r.onerror = () => bad(r.error);
    });
  }
  async function transaction(mode, task) {
    const db = await connect();
    try {
      const tx = db.transaction(['meta', 'chapters'], mode);
      const completed = new Promise((res, rej) => {
        tx.oncomplete = res;
        tx.onabort = () => rej(tx.error || new Error('离线保存已取消'));
      });
      completed.catch(() => {});
      let result;
      try {
        result = await task(tx.objectStore('meta'), tx.objectStore('chapters'));
      } catch (err) {
        try {
          tx.abort();
        } catch {}
        throw err;
      }
      await completed;
      return result;
    } finally {
      db.close();
    }
  }
  // A different account (or logout) always drops all old private blobs.
  async function activate(scope) {
    let changed = false;
    const account = await transaction('readwrite', async (meta, chapters) => {
      const active = await req(meta.get('account'));
      if (active?.scope === scope) return active;
      changed = Boolean(active);
      chapters.clear();
      const next = { scope, epoch: crypto.randomUUID() };
      meta.put(next, 'account');
      return next;
    });
    if (changed) channel?.postMessage('purge');
    return account;
  }
  let generation = 0;
  let job;
  function cancelTransfers() {
    generation++;
    job?.abort();
  }
  async function purge() {
    cancelTransfers();
    channel?.postMessage('purge');
    await transaction('readwrite', (meta, chapters) => {
      meta.clear();
      chapters.clear();
    });
  }
  async function scopeResponse() {
    return fetch(API + 'scope', { credentials: 'same-origin', cache: 'no-store', redirect: 'error' });
  }
  async function parseScope(response) {
    if (!response.ok) throw new Error('无法验证当前账号');
    const { scope } = await response.json();
    if (!/^[a-f0-9]{64}$/.test(scope)) throw new Error('账号标识无效');
    return scope;
  }
  async function sync() {
    if (!window.indexedDB || !window.isSecureContext) return;
    const serial = generation;
    try {
      const r = await scopeResponse();
      if (serial !== generation) return;
      if (r.status === 401) {
        await purge();
        return;
      }
      const scope = await parseScope(r);
      if (serial === generation) await activate(scope);
    } catch {
      /* Don't erase an offline account because the network has failed. */
    }
  }
  function networkKind() {
    const c = navigator.connection || navigator.mozConnection || navigator.webkitConnection;
    if (navigator.onLine === false || c?.type === 'none') return 'offline';
    if (c?.type === 'wifi') return 'wifi';
    if (c?.type && c.type !== 'unknown' && c.type !== 'other') return 'blocked';
    return 'unknown';
  }
  function requireWifi(manual) {
    const kind = networkKind();
    if (kind === 'wifi' || (kind === 'unknown' && manual)) return;
    if (kind === 'unknown') throw new Error('浏览器无法识别 Wi‑Fi，请确认当前已连接 Wi‑Fi');
    throw new Error('离线保存只在 Wi‑Fi 网络下进行');
  }
  async function ensureWorker() {
    if (!navigator.serviceWorker || !window.indexedDB || !window.isSecureContext) {
      throw new Error('此浏览器或访问方式不支持离线阅读，请使用 HTTPS');
    }
    const reg = await navigator.serviceWorker.register(OFFLINE + 'sw.js', { scope: OFFLINE });
    const worker = reg.installing || reg.waiting;
    if (!worker && reg.active) return;
    if (!worker) throw new Error('无法准备离线页面');
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => finish(new Error('离线页面准备超时，请重试')), 12000);
      function finish(err) {
        clearTimeout(timer);
        worker.removeEventListener('statechange', check);
        if (err) reject(err);
        else resolve();
      }
      function check() {
        if (worker.state === 'activated') finish();
        if (worker.state === 'redundant') finish(new Error('离线页面安装失败'));
      }
      worker.addEventListener('statechange', check);
      check();
    });
  }
  async function readImage(url, scope, signal, max) {
    if (!/^\/api\/image\/[a-z0-9-]{1,71}\/\d+$/.test(url)) throw new Error('离线页地址无效');
    const r = await fetch(url, {
      signal,
      cache: 'no-store',
      credentials: 'same-origin',
      redirect: 'error',
      headers: { 'X-RMan-Offline-Scope': scope },
    });
    const mime = (r.headers.get('Content-Type') || '').split(';')[0];
    if (!r.ok || !/^image\/(jpeg|png|webp|avif|gif)$/.test(mime) || !r.body) {
      await r.body?.cancel();
      throw new Error('有页面无法保存，请确认作品仍可访问');
    }
    if (Number(r.headers.get('Content-Length')) > max) {
      await r.body.cancel();
      throw new Error('图片或章节超出离线容量上限');
    }
    const reader = r.body.getReader();
    const chunks = [];
    let size = 0;
    try {
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        size += value.byteLength;
        if (size > max) {
          await reader.cancel();
          throw new Error('图片或章节超出离线容量上限');
        }
        chunks.push(value);
      }
    } finally {
      reader.releaseLock();
    }
    if (!size) throw new Error('有页面没有返回图片');
    return new Blob(chunks, { type: mime });
  }
  async function storeChapter(account, manifest, images, size) {
    await transaction('readwrite', async (meta, chapters) => {
      const active = await req(meta.get('account'));
      if (active?.epoch !== account.epoch || active.scope !== account.scope)
        throw new Error('账号已经切换');
      const keys = await req(chapters.getAllKeys());
      const descriptors = (await Promise.all(keys.map((key) => req(meta.get('chapter:' + key)))))
        .filter(Boolean)
        .filter((x) => x.key !== manifest.key)
        .sort((a, b) => a.at - b.at);
      let total = descriptors.reduce((sum, row) => sum + row.size, size);
      while (descriptors.length >= MAX_ENTRIES || total > MAX_TOTAL) {
        const old = descriptors.shift();
        if (!old) throw new Error('本设备离线空间不足');
        total -= old.size;
        chapters.delete(old.key);
        meta.delete('chapter:' + old.key);
      }
      const info = { key: manifest.key, title: manifest.title, count: images.length, size, at: Date.now() };
      meta.put(info, 'chapter:' + info.key);
      chapters.put({ key: info.key, images });
    });
  }
  async function saveChapter(work, page, manual, status) {
    if (job) throw new Error('另一个章节正在保存');
    requireWifi(manual);
    const controller = new AbortController();
    job = controller;
    const serial = generation;
    const disconnect = () => {
      try {
        requireWifi(manual);
      } catch {
        controller.abort();
      }
    };
    const con = navigator.connection || navigator.mozConnection || navigator.webkitConnection;
    con?.addEventListener?.('change', disconnect);
    window.addEventListener('offline', disconnect);
    const overall = setTimeout(() => controller.abort(), 5 * 60 * 1000);
    try {
      const { signal } = controller;
      const manifest = await api(API + 'offline-manifest', {
        method: 'POST',
        signal,
        body: JSON.stringify({ work, page }),
      });
      if (signal.aborted || serial !== generation) throw new DOMException('Interrupted', 'AbortError');
      if (
        !/^[a-f0-9]{64}$/.test(manifest.scope) ||
        !Array.isArray(manifest.urls) ||
        !manifest.urls.length ||
        manifest.urls.length > 300
      ) {
        throw new Error('离线章节清单无效');
      }
      const account = await activate(manifest.scope);
      await ensureWorker();
      const images = [];
      let size = 0;
      for (const url of manifest.urls) {
        requireWifi(manual);
        status.textContent = '正在保存 ' + (images.length + 1) + ' / ' + manifest.urls.length + ' 页';
        const blob = await readImage(url, manifest.scope, signal, Math.min(MAX_PAGE, MAX_CHAPTER - size));
        size += blob.size;
        images.push(blob);
      }
      const confirmed = await parseScope(await scopeResponse());
      if (confirmed !== manifest.scope || serial !== generation || signal.aborted)
        throw new Error('账号或网络已变更');
      requireWifi(manual);
      await storeChapter(account, manifest, images, size);
      status.textContent = '已保存本章，可从「离线阅读」打开';
    } catch (err) {
      if (controller.signal.aborted) throw new Error('保存已中止，没有保留本次的部分下载');
      throw err;
    } finally {
      clearTimeout(overall);
      job = null;
      con?.removeEventListener?.('change', disconnect);
      window.removeEventListener('offline', disconnect);
    }
  }
  function manager(shell) {
    const status = document.getElementById('rman-offline-status');
    const content = document.getElementById('rman-offline-content');
    let shownAccount;
    let renderGeneration = 0;
    const objectUrls = new Set();
    const revoke = () => {
      for (const url of objectUrls) URL.revokeObjectURL(url);
      objectUrls.clear();
    };
    const clear = () => {
      revoke();
      content.replaceChildren();
    };
    async function validAccount() {
      let r;
      if (navigator.onLine !== false) {
        try {
          r = await scopeResponse();
        } catch (err) {
          if (navigator.onLine !== false) throw new Error('无法连接服务器。请开启飞行模式或断开网络后重试');
        }
      }
      if (r?.status === 401) {
        await purge();
        return null;
      }
      if (r) return activate(await parseScope(r));
      // The last verified local browser account is the only offline identity available.
      return transaction('readonly', (meta) => req(meta.get('account')));
    }
    async function list() {
      const serial = ++renderGeneration;
      clear();
      status.textContent = '正在校验离线章节…';
      try {
        const account = await validAccount();
        if (serial !== renderGeneration) return;
        shownAccount = account;
        if (!account) {
          status.textContent = '请先联网登录，再保存需要离线阅读的章节';
          return;
        }
        const entries = await transaction('readonly', async (meta, chapters) => {
          const active = await req(meta.get('account'));
          if (active?.epoch !== account.epoch) return [];
          const keys = await req(chapters.getAllKeys());
          return (await Promise.all(keys.map((key) => req(meta.get('chapter:' + key))))).filter(Boolean);
        });
        if (serial !== renderGeneration) return;
        status.textContent = entries.length
          ? '这些章节只保存在此浏览器。退出登录或切换账号会清空。'
          : '还没有保存任何章节';
        for (const entry of entries.sort((a, b) => b.at - a.at)) {
          const line = node('div', null, 'rman-reading-row');
          const open = button(entry.title + ' · ' + entry.count + ' 页');
          const remove = button('删除');
          remove.setAttribute('aria-label', '删除 ' + entry.title);
          line.append(open, remove);
          content.append(line);
          open.onclick = () =>
            chapter(entry, account).catch((err) => {
              status.textContent = err.message;
            });
          remove.onclick = async () => {
            try {
              await transaction('readwrite', async (meta, chapters) => {
                const active = await req(meta.get('account'));
                if (active?.epoch !== account.epoch) return;
                chapters.delete(entry.key);
                meta.delete('chapter:' + entry.key);
              });
              await list();
            } catch {
              status.textContent = '删除失败，请重试';
            }
          };
        }
      } catch (err) {
        if (serial === renderGeneration) status.textContent = err.message;
      }
    }
    async function chapter(entry, account) {
      const serial = ++renderGeneration;
      const confirmed = await validAccount();
      if (confirmed?.epoch !== account.epoch) return list();
      const data = await transaction('readonly', async (meta, chapters) => {
        const active = await req(meta.get('account'));
        if (active?.epoch !== account.epoch) return null;
        return req(chapters.get(entry.key));
      });
      if (!data || serial !== renderGeneration) return;
      clear();
      const back = button('返回离线列表');
      back.onclick = list;
      content.append(back, node('h2', entry.title));
      status.textContent = '离线阅读 · ' + entry.count + ' 页';
      data.images.forEach((blob, i) => {
        const image = node('img');
        const url = URL.createObjectURL(blob);
        objectUrls.add(url);
        image.src = url;
        image.loading = 'lazy';
        image.alt = '第 ' + (i + 1) + ' 页';
        content.append(image);
      });
      back.focus();
      shell.scrollIntoView();
    }
    async function refreshIdentity() {
      try {
        const now = await validAccount();
        if (now?.epoch !== shownAccount?.epoch) await list();
      } catch {
        await list();
      }
    }
    channel?.addEventListener('message', () => {
      renderGeneration++;
      shownAccount = null;
      clear();
      status.textContent = '离线数据已清除，请重新打开离线列表';
    });
    window.addEventListener('online', refreshIdentity);
    window.addEventListener('pagehide', () => {
      renderGeneration++;
      clear();
    });
    window.addEventListener('pageshow', list);
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden) refreshIdentity();
    });
    list();
  }
  const offlineShell = document.getElementById('rman-offline');
  if (offlineShell) {
    manager(offlineShell);
    return;
  }
  const reader = document.getElementById('reader');
  const toolbar = reader?.querySelector('.reader-actions');
  const nav = document.querySelector('#libraryView .heading');
  if (!toolbar || !nav) return;

  const dialog = node('dialog', null, 'rman-reading-dialog');
  dialog.setAttribute('aria-label', '接力阅读');
  const close = button('关闭');
  close.onclick = () => dialog.close();
  const pinForm = node('form');
  const pinLabel = node('label', '输入八位接力 PIN');
  const pin = node('input');
  pin.inputMode = 'numeric';
  pin.autocomplete = 'off';
  pin.maxLength = 8;
  pin.minLength = 8;
  pin.pattern = '[0-9]{8}';
  pin.required = true;
  pinLabel.append(pin);
  const proceed = node('button', '继续阅读');
  proceed.type = 'submit';
  const status = node('p');
  status.setAttribute('role', 'status');
  const output = node('output', null, 'rman-reading-code');
  output.hidden = true;
  pinForm.append(pinLabel, proceed);
  dialog.append(node('h2', '接力阅读'), pinForm, output, status, close);
  document.body.append(dialog);
  let pinTimer;
  dialog.addEventListener('close', () => {
    clearTimeout(pinTimer);
    pin.value = '';
    output.textContent = '';
  });
  function showPin(mode) {
    const issue = mode === 'issue';
    clearTimeout(pinTimer);
    pinForm.hidden = issue;
    output.hidden = true;
    output.textContent = '';
    dialog.showModal();
    status.textContent = issue ? '正在生成接力 PIN…' : '在同一账号的另一台设备生成 PIN，五分钟内输入。';
  }
  const issue = button('接力 PIN');
  issue.onclick = async () => {
    if (!readerWork || !localReader(readerWork)) {
      notice('请在图库中打开作品后再生成 PIN');
      return;
    }
    const work = readerWork.id,
      page = readerPage;
    showPin('issue');
    try {
      const d = await api(API + 'pin', { method: 'POST', body: JSON.stringify({ work, page }) });
      if (!dialog.open) return;
      output.hidden = false;
      output.textContent = d.pin;
      status.textContent = '五分钟内，在另一台设备登录同一账号并输入。PIN 只能使用一次。';
      pinTimer = setTimeout(() => {
        output.textContent = '';
        output.hidden = true;
        status.textContent = 'PIN 已过期，请重新生成。';
      }, d.expiresIn * 1000);
    } catch (err) {
      status.textContent = err.message;
    }
  };
  const redeem = button('接力阅读');
  redeem.onclick = () => showPin('redeem');
  pinForm.onsubmit = async (event) => {
    event.preventDefault();
    proceed.disabled = true;
    try {
      const input = pin.value;
      pin.value = '';
      const d = await api(API + 'redeem', { method: 'POST', body: JSON.stringify({ pin: input }) });
      const list = await api('/api/library');
      const work = filterR18(list.items).find((item) => item.id === d.work);
      if (!work) throw new Error('此作品当前不可见，或已从图库删除');
      if (!dialog.open) return;
      dialog.close();
      read({ ...work, progress: { page: d.page, updated: Date.now() / 1000 } });
    } catch (err) {
      status.textContent = err.message;
    } finally {
      proceed.disabled = false;
    }
  };
  const download = button('离线保存');
  const offline = node('a', '离线阅读', 'quiet rman-reading-link');
  offline.href = OFFLINE;
  toolbar.insertBefore(issue, toolbar.lastElementChild);
  toolbar.insertBefore(download, toolbar.lastElementChild);
  const entry = node('div', null, 'rman-reading-entry');
  entry.append(redeem, offline);
  nav.insertBefore(entry, nav.lastElementChild);
  const offlineDialog = node('dialog', null, 'rman-reading-dialog');
  offlineDialog.setAttribute('aria-label', '离线保存');
  const hint = node(
    'p',
    '保存后的图片留在此浏览器中，共用设备请勿保存。退出登录或切换账号会清空；空间不足时优先删除旧章节。',
  );
  const manualLabel = node('label', '我确认此设备现在连接 Wi‑Fi，本次保存期间不会切换网络');
  const manual = node('input');
  manual.type = 'checkbox';
  manualLabel.prepend(manual);
  const saveStatus = node('p');
  saveStatus.setAttribute('role', 'status');
  const save = button('保存本章');
  const cancel = button('关闭');
  cancel.onclick = () => offlineDialog.close();
  offlineDialog.addEventListener('close', () => job?.abort());
  offlineDialog.append(
    node('h2', '离线保存'),
    hint,
    manualLabel,
    saveStatus,
    save,
    cancel,
    offline.cloneNode(true),
  );
  document.body.append(offlineDialog);
  let candidate;
  function showNetwork() {
    const kind = networkKind();
    manualLabel.hidden = kind !== 'unknown';
    save.disabled = !!job || (kind !== 'wifi' && !(kind === 'unknown' && manual.checked));
    saveStatus.textContent =
      kind === 'unknown'
        ? '浏览器无法识别 Wi‑Fi。请手动确认，本次确认不会用于下次保存。'
        : kind === 'wifi'
          ? '已检测到 Wi‑Fi。'
          : '请先连接 Wi‑Fi。';
  }
  manual.onchange = showNetwork;
  download.onclick = () => {
    if (!readerWork || !localReader(readerWork)) {
      notice('请先将章节下载至图库，再离线保存');
      return;
    }
    if (!window.isSecureContext || !navigator.serviceWorker || !window.indexedDB) {
      notice('此浏览器或访问方式不支持离线保存');
      return;
    }
    candidate = { work: readerWork.id, page: readerPage };
    manual.checked = false;
    offlineDialog.showModal();
    showNetwork();
  };
  save.onclick = async () => {
    if (!candidate || job) return;
    save.disabled = true;
    try {
      await saveChapter(candidate.work, candidate.page, manual.checked, saveStatus);
    } catch (err) {
      saveStatus.textContent = err.message;
    } finally {
      save.disabled = false;
    }
  };
  // Called before the existing logout POST so pending work cannot re-populate the cache.
  window.rmanReadingTools = {
    beforeLogout: async () => {
      if (window.indexedDB && window.isSecureContext) await purge();
    },
  };
  channel?.addEventListener('message', cancelTransfers);
  window.addEventListener('online', sync);
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) sync();
  });
  sync();
})();
