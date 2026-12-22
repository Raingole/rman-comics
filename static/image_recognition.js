(() => {
  let currentImgData = '';
  let currentMode = 'work';
  let imageRevision = 0;

  function notify(msg) {
    try {
      if (typeof notice === 'function') {
        notice(msg);
        return;
      }
    } catch {}
    console.log('[ir]', msg);
  }

  function ensureDialog() {
    let dlg = document.getElementById('irDialog');
    if (dlg) return dlg;
    dlg = document.createElement('dialog');
    dlg.id = 'irDialog';
    dlg.setAttribute('aria-label', 'AI 截屏识漫');
    dlg.innerHTML = `
   <div class="ir-head"><h2>AI 截屏识别漫画</h2><button type="button" class="quiet" id="irClose">关闭</button></div>
   <div class="ir-body">
    <div class="ir-drop" id="irDrop">
     <input type="file" id="irFile" accept="image/*" hidden>
     <div id="irDropText">点击选择图片、拖拽到这里，或直接按 <strong>Ctrl + V</strong> 粘贴截图</div>
     <img id="irPreview" class="ir-preview" hidden alt="">
    </div>
    <div class="ir-controls">
     <div class="ir-modes">
      <button type="button" class="quiet" data-m="work" aria-pressed="true">寻找原作</button>
      <button type="button" class="quiet" data-m="character" aria-pressed="false">识别角色</button>
      <button type="button" class="quiet" data-m="similar" aria-pressed="false">相似作品</button>
     </div>
     <label class="ir-privacy"><input type="checkbox" id="irExternal"> 允许本次联网识别</label>
    </div>
    <p class="ir-note">默认只匹配服务器本地指纹。勾选联网后，图片会发送给外部视觉 AI 和 SauceNAO（如已配置）；Bangumi 和 MangaDex 只接收候选作品标题，不接收图片或 OCR 全文。</p>
    <button type="button" id="irGo" disabled>开始识别</button>
    <div id="irResults" class="ir-results"></div>
   </div>`;
    document.body.append(dlg);

    const drop = dlg.querySelector('#irDrop');
    const fileIn = dlg.querySelector('#irFile');
    const preview = dlg.querySelector('#irPreview');
    const dropText = dlg.querySelector('#irDropText');
    const goBtn = dlg.querySelector('#irGo');

    const setFile = (file) => {
      if (!file || !file.type.startsWith('image/')) return;
      const rd = new FileReader();
      rd.onload = () => {
        imageRevision++;
        currentImgData = String(rd.result || '');
        dlg.querySelector('#irExternal').checked = false;
        dlg.querySelector('#irResults').replaceChildren();
        preview.src = currentImgData;
        preview.hidden = false;
        dropText.hidden = true;
        goBtn.disabled = false;
      };
      rd.readAsDataURL(file);
    };

    drop.addEventListener('click', () => fileIn.click());
    fileIn.addEventListener('change', () => setFile(fileIn.files?.[0]));
    drop.addEventListener('dragover', (e) => {
      e.preventDefault();
      drop.classList.add('drag');
    });
    drop.addEventListener('dragleave', () => drop.classList.remove('drag'));
    drop.addEventListener('drop', (e) => {
      e.preventDefault();
      drop.classList.remove('drag');
      setFile(e.dataTransfer?.files?.[0]);
    });

    dlg.addEventListener('paste', (e) => {
      const items = e.clipboardData?.items || [];
      for (const it of items) {
        if (it.type.startsWith('image/')) {
          setFile(it.getAsFile());
          break;
        }
      }
    });

    dlg.querySelectorAll('.ir-modes button').forEach((b) => {
      b.addEventListener('click', () => {
        currentMode = b.dataset.m;
        dlg
          .querySelectorAll('.ir-modes button')
          .forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
      });
    });

    dlg.querySelector('#irClose').addEventListener('click', () => dlg.close());
    dlg.addEventListener('click', (e) => {
      if (e.target === dlg) dlg.close();
    });

    goBtn.addEventListener('click', async () => {
      if (!currentImgData) return;
      const resBox = dlg.querySelector('#irResults');
      const allow_external = dlg.querySelector('#irExternal').checked;
      dlg.querySelector('#irExternal').checked = false;
      const revision = imageRevision;
      goBtn.disabled = true;
      goBtn.textContent = '识别中…';
      resBox.innerHTML = '<p class="ir-note">正在进行多层特征匹配与分析…</p>';
      try {
        const d = await api('/api/recognize-image', {
          method: 'POST',
          body: JSON.stringify({ image: currentImgData, mode: currentMode, allow_external }),
        });
        if (revision !== imageRevision) return;
        resBox.replaceChildren();
        if (d.visual_notes || d.ocr_text) {
          const note = document.createElement('p');
          note.className = 'ir-note';
          note.textContent = [
            d.ocr_text ? '识别文字：' + d.ocr_text.slice(0, 120) : '',
            d.visual_notes ? '画面特征：' + d.visual_notes : '',
          ]
            .filter(Boolean)
            .join(' ｜ ');
          resBox.append(note);
        }
        const showNote = (message) => {
          const note = document.createElement('p');
          note.className = 'ir-note';
          note.textContent = message;
          resBox.append(note);
        };
        if (d.vision_unavailable) showNote('外部视觉 AI 暂不可用，未能分析文字和画面。');
        const unavailable = (d.catalog_status || [])
          .filter((s) => s.status !== 'ok')
          .map((s) => s.provider);
        if (unavailable.length) showNote(unavailable.join('、') + ' 暂未完成查询，未查到不等于没有收录。');
        const cands = d.candidates || [];
        if (!cands.length) {
          showNote(
            d.local_only
              ? '本地指纹未匹配到作品。允许联网后可分析截图线索并查目录。'
              : '暂未找到候选作品。可裁剪到包含标题、水印或辨识度较高的画面后重试。',
          );
          return;
        }
        for (const c of cands) {
          const row = document.createElement('div');
          row.className = 'ir-cand';
          if (
            typeof c.cover === 'string' &&
            c.cover.startsWith('/') &&
            !c.cover.startsWith('//') &&
            !d.local_only
          ) {
            const im = document.createElement('img');
            im.src = c.cover;
            im.alt = '';
            row.append(im);
          }
          const info = document.createElement('div');
          info.className = 'ir-cand-info';
          const t = document.createElement('div');
          t.className = 'ir-cand-title';
          const label = c.local_exact
            ? '本地文件完全匹配'
            : c.catalog_match
              ? '目录有同名或别名条目'
              : c.origin === 'ai'
                ? 'AI 猜测，未核验'
                : c.origin === 'saucenao'
                  ? '反向搜图线索'
                  : '本地指纹相似';
          t.textContent = c.title + '（' + label + '）';
          const ev = document.createElement('div');
          ev.className = 'ir-cand-ev';
          ev.textContent = (c.evidence || []).join(' · ');
          const acts = document.createElement('div');
          acts.className = 'ir-cand-acts';

          const sBtn = document.createElement('button');
          sBtn.type = 'button';
          sBtn.textContent = '全站搜索';
          sBtn.onclick = () => {
            dlg.close();
            const q = document.getElementById('globalQuery');
            const form = document.getElementById('globalSearchForm');
            const scope = document.getElementById('globalSearchScope');
            if (scope) scope.value = 'all';
            document.getElementById('homeTab')?.click();
            if (q) q.value = c.title;
            form?.requestSubmit();
          };

          const okBtn = document.createElement('button');
          okBtn.type = 'button';
          okBtn.className = 'quiet';
          okBtn.textContent = '正确（记住）';
          okBtn.onclick = async () => {
            try {
              await api('/api/recognize-image/confirm', {
                method: 'POST',
                body: JSON.stringify({
                  sha256: d.sha256,
                  dhash: d.dhash,
                  title: c.title,
                  author: c.author,
                  source: c.source,
                  work_id: c.work_id,
                  cover: c.cover,
                }),
              });
              okBtn.textContent = '已记住';
              okBtn.disabled = true;
              notify('已存入本地识图库，下次秒识别');
            } catch (err) {
              notify(err.message);
            }
          };

          acts.append(sBtn, okBtn);
          for (const entry of c.catalog_sources || []) {
            const link = document.createElement('a');
            link.className = 'quiet';
            link.href = entry.url;
            link.target = '_blank';
            link.rel = 'noopener noreferrer';
            link.textContent = entry.provider + '：' + entry.title;
            acts.append(link);
          }
          if (c.catalog_match) {
            const hint = document.createElement('div');
            hint.className = 'ir-cand-ev';
            hint.textContent = '目录仅证实条目存在，不证明截图一定出自该作品。';
            info.append(t, ev, hint, acts);
          } else {
            info.append(t, ev, acts);
          }
          row.append(info);
          resBox.append(row);
        }
      } catch (e) {
        if (revision !== imageRevision) return;
        resBox.replaceChildren();
        const error = document.createElement('p');
        error.className = 'ir-note';
        error.textContent = '识别失败：' + (e.message || '未知错误');
        resBox.append(error);
      } finally {
        goBtn.disabled = false;
        goBtn.textContent = '开始识别';
      }
    });

    return dlg;
  }

  function mountButton() {
    const form = document.getElementById('globalSearchForm') || document.getElementById('searchForm');
    if (!form || document.getElementById('irOpenBtn')) return;
    const btn = document.createElement('button');
    btn.id = 'irOpenBtn';
    btn.type = 'button';
    btn.className = 'quiet';
    btn.textContent = '截图识别';
    btn.title = 'AI 截屏识别漫画（支持 Ctrl+V 粘贴）';
    btn.addEventListener('click', () => {
      const dlg = ensureDialog();
      if (!dlg.open) dlg.showModal();
    });
    form.append(btn);
  }

  mountButton();
})();
