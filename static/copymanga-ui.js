(() => {
  if (typeof homeAdapters !== 'undefined') {
    homeAdapters.copymanga = {
      cover: (work) => work.thumb,
      preview: (work) => previewDong(work),
      searchMode: 'title',
    };
  }
  if (typeof globalSearchAdapters !== 'undefined') {
    globalSearchAdapters.copymanga = (q) => ({ path: '/api/copy/search', params: { q } });
  }
  if (typeof dongApi === 'function') {
    const prevDongApi = dongApi;
    dongApi = (work) => (work && work.source === 'copymanga' ? '/api/copy' : prevDongApi(work));
  }
  if (typeof dongOriginal === 'function') {
    const prevDongOrig = dongOriginal;
    dongOriginal = (work) =>
      work && work.source === 'copymanga'
        ? 'https://www.copy4000.com/comic/' + work.id
        : prevDongOrig(work);
  }
})();
