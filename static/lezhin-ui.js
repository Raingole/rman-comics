// Lezhin uses the shared reader after the server checks episode permission.
homeAdapters.lezhin = { cover: (x) => x.thumb, preview: (x) => openLezhin(x), searchMode: 'title' };
globalSearchAdapters.lezhin = (q) => ({ path: '/api/lezhin/search', params: { q }, pending: true });
const previousLezhinDongApi = dongApi;
dongApi = (work) => (work.source === 'lezhin' ? '/api/lezhin' : previousLezhinDongApi(work));
const previousLezhinOriginal = dongOriginal;
dongOriginal = (work) =>
  work.source === 'lezhin'
    ? 'https://www.lezhinus.com/en/comic/' + encodeURIComponent(work.alias || '')
    : previousLezhinOriginal(work);
let lezhinGeneration = 0;
async function openLezhin(x) {
  const generation = ++lezhinGeneration;
  $('dongTitle').textContent = x.title;
  $('dongSource').textContent = 'Lezhin 原站';
  $('dongSource').href = 'https://www.lezhinus.com/en';
  $('dongList').replaceChildren(el('p', 'muted', '正在加载章节…'));
  if (!$('dongChapters').open) $('dongChapters').showModal();
  try {
    const w = await api('/api/lezhin/work/' + x.id);
    if (generation !== lezhinGeneration || !$('dongChapters').open) return;
    $('dongSource').href = dongOriginal(w);
    $('dongTitle').textContent = w.title;
    const list = $('dongList');
    list.replaceChildren();
    for (const c of w.chapters) {
      const row = el('div', 'md-row'),
        actions = el('div', 'md-actions');
      const readButton = el('button', '', c.free ? '阅读' : '检查权限并阅读');
      readButton.onclick = () => {
        $('dongChapters').close();
        previewDong(w, c.id, w);
      };
      const saveButton = el('button', 'quiet', '下载');
      saveButton.onclick = () => saveDong(w, c.id);
      actions.append(saveButton, readButton);
      row.append(el('div', '', c.title), actions);
      list.append(row);
    }
    if (!w.chapters.length) list.append(el('p', 'muted', '暂无章节'));
  } catch (e) {
    if (generation === lezhinGeneration) $('dongList').replaceChildren(el('p', 'muted', e.message));
  }
}
