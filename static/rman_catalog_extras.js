(() => {
  'use strict';
  const tabs = {
    book: [
      '实体书对照',
      '仅录入 ISBN、版权页书目信息和自己的核对结果。不扫描页面或上传整本书。可以手工录入，或在已配置查询来源时发送 ISBN 到 Open Library 查书目。',
    ],
    news: [
      '官方动态',
      '把发行商或出版社的具体公告连同自己的摘要保存下来。可以导入已获准使用的公告信息并匹配作品。自动同步来源未配置；没有记录不代表没有新消息。',
    ],
    music: [
      '阅读音乐',
      '可保存 Spotify、Apple Music、YouTube Music、Bandcamp 或 SoundCloud 的收听页面。只在你点击后打开来源，不抓取音频。',
    ],
    merch: [
      '线下周边',
      '记录门店、展会及商品线索。仅接受支持的官方商品链接；开放时间、库存和价格都需要另行核实。',
    ],
  };
  const lists = {
    book: '还没有对照记录。可以从书封底的 ISBN，也可以从书名和出版社开始。',
    news: '暂无已录入的官方公告，无法判断是否有新动态。',
    music: '还没有收听链接。可以添加一个，或在本次打开时使用本地音频。',
    merch: '暂无已录入的周边线索，无法确认商品或门店信息。',
  };
  const checklist = {
    edition: '已核对语言和版本',
    publisher: '已核对版权页和出版社',
    contents: '已比对卷次及目录',
    condition: '已检查品相与附件',
  };
  const matches = {
    title_author: '书名与作者一致；版本需单独核对',
    title: '书名一致；作者信息不足',
    author_conflict: '书名一致但作者不同；请重新核对',
    manual: '手动关联；书名未完全匹配',
  };
  const make = (tag, cls, words) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (words !== undefined) node.textContent = words;
    return node;
  };
  const button = (label, act, cls = 'quiet') => {
    const btn = make('button', cls, label);
    btn.type = 'button';
    btn.addEventListener('click', act);
    return btn;
  };

  function open(work) {
    const dlg = make('dialog', 'rce');
    dlg.setAttribute('aria-labelledby', 'rce-title');
    const header = make('header', 'rce-head');
    header.append(
      make('h2', 'rce-heading-6', '个人资料夹'),
      button('关闭', () => dlg.close()),
    );
    header.firstChild.id = 'rce-title';
    const nav = make('nav', 'rce-nav');
    nav.setAttribute('aria-label', '资料类型');
    const title = make('p', 'rce-body-2', work.title);
    const panel = make('section', 'rce-panel');
    dlg.append(header, title, nav, panel);
    document.body.append(dlg);
    let current = 'book',
      generation = 0,
      audioUrl = '',
      audio = null;

    function revokeAudio() {
      if (audio) {
        audio.pause();
        audio.removeAttribute('src');
        audio.load();
        audio = null;
      }
      if (audioUrl) {
        URL.revokeObjectURL(audioUrl);
        audioUrl = '';
      }
    }
    dlg.addEventListener('close', () => {
      ++generation;
      revokeAudio();
      dlg.remove();
    });
    const apiCall = (kind, method = 'GET', extra = {}) => {
      const identity = { source: String(work.source), work_id: String(work.work_id) };
      const endpoint = '/api/catalog-extras/' + kind;
      if (method === 'GET') return api(endpoint + '?' + new URLSearchParams(identity));
      return api(endpoint, { method, body: JSON.stringify({ ...extra, ...identity }) });
    };

    function render() {
      const token = ++generation;
      const isCurrent = () => generation === token;
      const kind = current;
      revokeAudio();
      for (const tab of nav.children) {
        if (tab.dataset.kind === kind) tab.setAttribute('aria-current', 'page');
        else tab.removeAttribute('aria-current');
      }
      const explain = make('p', 'rce-caption-2', tabs[kind][1]);
      const status = make('p', 'rce-caption-2 rce-status');
      status.setAttribute('role', 'status');
      const show = (message, error = false) => {
        status.textContent = message;
        status.classList.toggle('rce-error', error);
      };
      const list = make('div', 'rce-list');
      const form = make('form', 'rce-form');
      const editTitle = make('p', 'rce-title-3', '添加记录');
      const fields = make('div', 'rce-fields');
      const controls = make('div', 'rce-controls');
      const save = make('button', 'rce-button-sm', '保存记录');
      const cancelEdit = button('退出编辑', () => fill());
      controls.append(save, cancelEdit);
      form.append(editTitle, fields, controls);
      const inputs = {};
      let editing = null,
        imported = null,
        isbnSource = '',
        panelGeneration = 0;
      const isbnFinder = make('div', 'rce-caption-2 rce-wide');

      function field(key, label, { type = 'text', required = false, maxLength = 150 } = {}) {
        const wrapper = make('label', type === 'textarea' ? 'rce-wide' : '');
        const input = make(type === 'textarea' ? 'textarea' : 'input');
        if (type !== 'textarea') input.type = type;
        if (type !== 'date') input.maxLength = maxLength;
        input.required = required;
        inputs[key] = input;
        wrapper.append(make('span', 'rce-caption-2', label), input);
        fields.append(wrapper);
        return input;
      }
      field('name', { book: '书名', news: '公告标题', music: '音乐名称', merch: '商品名称' }[kind], {
        required: true,
      });
      if (kind === 'book') {
        const isbn = field('isbn', 'ISBN（可不填）', { maxLength: 30 });
        isbn.addEventListener('input', () => {
          isbnSource = '';
          isbnFinder.replaceChildren();
        });
        const lookup = button('用 Open Library 查 ISBN', async () => {
          const submitted = isbn.value.trim();
          if (!submitted) {
            show('请先输入 ISBN。', true);
            isbn.focus();
            return;
          }
          const queryGeneration = panelGeneration;
          lookup.disabled = true;
          isbnFinder.replaceChildren();
          show('正在用 ISBN 查询书目…');
          try {
            const data = await apiCall('isbn', 'POST', { isbn: submitted });
            if (!isCurrent() || queryGeneration !== panelGeneration || isbn.value.trim() !== submitted)
              return;
            if (!data.book) {
              show('Open Library 未找到这个 ISBN，请核对号码或手工录入。', true);
              return;
            }
            const book = data.book;
            show('已查到书目，请核对后再套用。');
            isbnFinder.append(
              make(
                'p',
                '',
                [book.name, book.author, book.publisher, book.publication].filter(Boolean).join(' · '),
              ),
            );
            const source = make('a', 'rce-link', '查看 Open Library 书目出处');
            source.href = book.url;
            source.target = '_blank';
            source.rel = 'noopener noreferrer';
            const apply = button('套用这条书目', () => {
              inputs.isbn.value = book.isbn;
              inputs.name.value = book.name;
              if (book.author) inputs.author.value = book.author;
              if (book.publisher) inputs.publisher.value = book.publisher;
              isbnSource = book.isbn;
              show('已填入书目，请核对语言及版本后保存。');
            });
            const actions = make('div', 'rce-controls');
            actions.append(source, apply);
            isbnFinder.append(actions);
          } catch (err) {
            if (isCurrent() && queryGeneration === panelGeneration && isbn.value.trim() === submitted)
              show(err.message, true);
          } finally {
            lookup.disabled = false;
          }
        });
        const lookupWrap = make('div', 'rce-wide');
        lookupWrap.append(lookup, isbnFinder);
        fields.append(lookupWrap);
        field('author', '作者', { maxLength: 100 });
        field('publisher', '出版社', { maxLength: 100 });
        field('edition', '语言、版本或卷次', { maxLength: 100 });
        const checks = make('fieldset', 'rce-wide');
        checks.append(make('legend', 'rce-caption-2', '实体书核对清单'));
        for (const [id, caption] of Object.entries(checklist)) {
          const label = make('label', 'rce-check');
          const check = make('input');
          check.type = 'checkbox';
          inputs[id] = check;
          label.append(check, make('span', '', caption));
          checks.append(label);
        }
        fields.append(checks);
        const confirmation = make('label', 'rce-wide rce-check');
        const check = make('input');
        check.type = 'checkbox';
        check.required = true;
        confirmation.append(check, make('span', '', '我确认把这份书目关联到当前作品'));
        inputs.confirmed = check;
        fields.append(confirmation);
      } else {
        field(
          'url',
          kind === 'music' ? '收听页面链接' : kind === 'news' ? '官方原文链接' : '官方商品页面（可不填）',
          { type: 'url', maxLength: 600, required: kind !== 'merch' },
        );
        if (kind === 'news') field('published', '原文发布日（未知可留空）', { type: 'date' });
        if (kind === 'merch') {
          field('place', '门店或展会');
          field('availability', '到访或库存备注');
        }
      }
      const notesLabel = kind === 'news' ? '根据来源填写的摘要' : '个人备注';
      field('notes', notesLabel, { type: 'textarea', maxLength: 600, required: kind === 'news' });

      function fill(item = null) {
        ++panelGeneration;
        form.reset();
        isbnFinder.replaceChildren();
        editing = item?.id || null;
        isbnSource = item?.isbn_source === 'openlibrary' ? item.isbn : '';
        imported = item?.source_title ? item : null;
        if (item) {
          for (const [key, input] of Object.entries(inputs)) {
            if (input.type === 'checkbox')
              input.checked = item.checked?.includes(key) || key === 'confirmed';
            else input.value = item[key] || '';
          }
        }
        editTitle.textContent = editing ? '编辑记录' : '添加记录';
        cancelEdit.hidden = !editing;
        if (item) inputs.name.focus();
      }
      fill();

      function cards(items) {
        list.replaceChildren();
        if (!items.length) {
          list.append(make('p', 'rce-empty rce-caption-2', lists[kind]));
          return;
        }
        const ordered =
          kind === 'news'
            ? [...items].sort(
                (a, b) =>
                  (b.published || '').localeCompare(a.published || '') || b.saved.localeCompare(a.saved),
              )
            : items;
        for (const item of ordered) {
          const article = make('article', 'rce-card');
          article.append(make('h3', 'rce-title-3', item.name));
          const parts = {
            book: [
              item.isbn && 'ISBN ' + item.isbn,
              item.author,
              item.publisher,
              item.edition,
              matches[item.match],
            ],
            news: [
              item.published ? '原文发布日期 ' + item.published : '原文发布日期未录入',
              item.source_title &&
                '导入作品名：' + [item.source_title, item.source_author].filter(Boolean).join(' / '),
              '用户确认关联，原文未由系统核实',
            ],
            music: ['在来源网站手动播放'],
            merch: [
              item.place,
              item.availability,
              item.url ? '库存与营业信息未经核实' : '缺少官方出处，暂无法核实',
            ],
          }[kind].filter(Boolean);
          if (item.url) {
            try {
              const link = new URL(item.url);
              if (link.protocol === 'https:') {
                const a = make(
                  'a',
                  'rce-link',
                  (kind === 'music' ? '打开收听页' : '打开来源') + ' · ' + link.hostname,
                );
                a.href = link.href;
                a.target = '_blank';
                a.rel = 'noopener noreferrer';
                article.append(a);
              }
            } catch {
              /* A damaged URL is not rendered as an anchor. */
            }
          }
          article.append(make('p', 'rce-caption-2', parts.join(' · ')));
          if (kind === 'book') {
            if (item.isbn_source === 'openlibrary' && /^[0-9]{13}$/.test(item.isbn)) {
              const source = make('a', 'rce-link', '书目出处 · Open Library');
              source.href = 'https://openlibrary.org/isbn/' + item.isbn;
              source.target = '_blank';
              source.rel = 'noopener noreferrer';
              article.append(source);
            }
            const done = item.checked?.map((key) => checklist[key]).filter(Boolean) || [];
            article.append(
              make('p', 'rce-caption-2', done.length ? done.join(' · ') : '尚未勾选任何核对项目'),
            );
          }
          if (item.notes) article.append(make('p', 'rce-note', item.notes));
          const actions = make('div', 'rce-controls');
          const edit = button('编辑', () => fill(item));
          const remove = button('删除', () => {
            if (remove.textContent !== '确认删除') {
              remove.textContent = '确认删除';
              return;
            }
            remove.disabled = true;
            apiCall(kind, 'DELETE', { id: item.id })
              .then(() => {
                if (!isCurrent()) return;
                if (editing === item.id) fill();
                show('记录已删除');
                load();
              })
              .catch((err) => {
                if (!isCurrent()) return;
                show(err.message, true);
                remove.disabled = false;
              });
          });
          actions.append(edit, remove);
          article.append(actions);
          list.append(article);
        }
      }
      async function load(initial = false) {
        list.setAttribute('aria-busy', 'true');
        if (initial) list.replaceChildren(make('p', 'rce-empty rce-caption-2', '正在读取个人资料…'));
        try {
          const data = await apiCall(kind);
          if (isCurrent()) cards(data.items || []);
        } catch (err) {
          if (!isCurrent()) return;
          list.replaceChildren(
            button('重新读取', () => {
              show('');
              load(true);
            }),
          );
          show(err.message, true);
        } finally {
          if (isCurrent()) list.setAttribute('aria-busy', 'false');
        }
      }
      form.addEventListener('submit', async (event) => {
        event.preventDefault();
        const extra = Object.fromEntries(
          Object.entries(inputs)
            .filter(([, input]) => input.type !== 'checkbox')
            .map(([key, input]) => [key, input.value]),
        );
        if (editing) extra.id = editing;
        if (kind === 'book') {
          extra.work_title = work.title;
          extra.work_author = work.author || '';
          extra.aliases = [work.orig_title, work.cn_title].filter(Boolean);
          extra.checked = Object.keys(checklist).filter((key) => inputs[key].checked);
          extra.confirmed = inputs.confirmed.checked;
          if (isbnSource && extra.isbn === isbnSource) extra.isbn_source = 'openlibrary';
        }
        if (kind === 'news' && imported) {
          extra.source_title = imported.source_title;
          extra.source_author = imported.source_author;
        }
        save.disabled = true;
        show('正在保存…');
        try {
          const data = await apiCall(kind, 'POST', extra);
          if (!isCurrent()) return;
          fill();
          show(
            data.item.match === 'author_conflict'
              ? '已保存。书名相同但作者不一致，请核对版本。'
              : '已保存记录',
          );
          load();
        } catch (err) {
          if (isCurrent()) show(err.message, true);
        } finally {
          save.disabled = false;
        }
      });
      panel.replaceChildren(explain, status, list);
      if (kind === 'news') {
        const importer = make('details', 'rce-local');
        importer.append(make('summary', 'rce-title-3', '导入公告并匹配作品'));
        const label = make('label', 'rce-file');
        label.append(
          make(
            'span',
            'rce-caption-2',
            '粘贴已获准导入的 JSON 数组，每次最多 25 条。字段：name（公告标题）、url（官方原文）、notes（摘要）、work_title（原文作品名），可选 work_author、published（YYYY-MM-DD）。同名候选不会自动保存。',
          ),
        );
        const input = make('textarea');
        input.rows = 4;
        input.maxLength = 50000;
        label.append(input);
        const results = make('div', 'rce-list');
        const preview = button('按作品名预览候选', async () => {
          let entries;
          try {
            entries = JSON.parse(input.value);
          } catch {
            show('无法解析 JSON，请检查格式。', true);
            input.focus();
            return;
          }
          preview.disabled = true;
          results.replaceChildren();
          try {
            const data = await apiCall('news-preview', 'POST', {
              entries,
              work_title: work.title,
              work_author: work.author || '',
              aliases: [work.orig_title, work.cn_title].filter(Boolean),
            });
            if (!isCurrent()) return;
            show('匹配完成。请核对原文后选择候选；尚未写入任何记录。');
            for (const item of data.items) {
              const row = make('div', 'rce-card');
              if (item.error) {
                row.append(make('p', 'rce-caption-2 rce-error', '第 ' + item.index + ' 条：' + item.error));
              } else {
                row.append(make('p', 'rce-title-3', item.name));
                const candidate = item.match === 'title_author' || item.match === 'title';
                row.append(
                  make(
                    'p',
                    'rce-caption-2',
                    item.source_title +
                      ' · ' +
                      (candidate
                        ? matches[item.match] + '，请核对是否同名作品'
                        : item.match === 'author_conflict'
                          ? '作者不同，不能作为匹配候选'
                          : '原文作品名未匹配，不建议关联'),
                  ),
                );
                const source = make('a', 'rce-link', '核对公告原文');
                source.href = item.url;
                source.target = '_blank';
                source.rel = 'noopener noreferrer';
                row.append(source);
                if (candidate)
                  row.append(
                    button('使用这个候选', () => {
                      fill();
                      for (const key of ['name', 'url', 'published', 'notes'])
                        inputs[key].value = item[key] || '';
                      imported = item;
                      inputs.name.focus();
                      show('已填入候选；核对作者和原文链接后，点「保存记录」才会关联。');
                    }),
                  );
              }
              results.append(row);
            }
          } catch (err) {
            if (isCurrent()) show(err.message, true);
          } finally {
            preview.disabled = false;
          }
        });
        importer.append(label, preview, results);
        panel.append(importer);
      }
      if (kind === 'music') {
        const picker = make('label', 'rce-file');
        const pick = make('input');
        pick.type = 'file';
        pick.accept = 'audio/*';
        const local = make('div', 'rce-local');
        picker.append(
          make('span', 'rce-caption-2', '选择你有权使用的本地音频（不上传、不保存、不自动播放）'),
          pick,
        );
        local.append(picker);
        pick.addEventListener('change', () => {
          revokeAudio();
          local.querySelector('audio')?.remove();
          const file = pick.files[0];
          if (!file) return;
          if (!file.type.startsWith('audio/')) {
            show('未识别为音频文件，请选择 MP3、M4A 或 Ogg 等格式。', true);
            return;
          }
          audio = make('audio');
          audio.controls = true;
          audio.preload = 'none';
          audio.setAttribute('aria-label', '本地阅读音乐');
          audioUrl = URL.createObjectURL(file);
          audio.src = audioUrl;
          audio.addEventListener('error', () =>
            show('无法播放本地音频，请检查文件格式或浏览器的播放权限。', true),
          );
          local.append(audio);
          show('音频已就绪，请手动播放。');
        });
        panel.append(local);
      }
      panel.append(form);
      load(true);
    }

    for (const [kind, values] of Object.entries(tabs)) {
      const tab = button(
        values[0],
        () => {
          if (kind === current) return;
          current = kind;
          render();
        },
        'quiet rce-button-sm',
      );
      tab.dataset.kind = kind;
      nav.append(tab);
    }
    dlg.showModal();
    render();
  }

  window.RmanCatalogExtras = {
    attach(container, work) {
      if (!container || !work?.source || !work?.work_id || !work?.title) return;
      if (container.querySelector('.rce-launch')) return;
      container.append(button('个人资料夹', () => open(work), 'quiet rce-launch'));
    },
  };
})();
