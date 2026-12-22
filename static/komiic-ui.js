// Komiic uses the shared chapter reader.
homeAdapters.komiic = {
  cover: (work) => work.thumb,
  preview: (work) => previewDong(work),
  searchMode: 'title',
};
globalSearchAdapters.komiic = (q) => ({ path: '/api/komiic/search', params: { q } });
const previousDongApi = dongApi;
dongApi = (work) => (work.source === 'komiic' ? '/api/komiic' : previousDongApi(work));
const previousDongOriginal = dongOriginal;
dongOriginal = (work) =>
  work.source === 'komiic' ? 'https://komiic.com/comic/' + work.id : previousDongOriginal(work);

const previousHomeCard = homeCard;
homeCard = (source, work, opts) => {
  const card = previousHomeCard(source, work, opts);
  if (source === 'komiic') {
    const chapters = el('button', 'home-favorite quiet', '章节');
    chapters.onclick = () => openDong({ ...work, source });
    card.append(chapters);
  }
  return card;
};
