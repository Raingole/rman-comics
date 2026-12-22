// Read the server's periodically refreshed homepage snapshot.
const homeSnapshotStates = new Map();
async function homeSnapshot(mode) {
  const cached = homeSnapshotStates.get(mode);
  if (cached && Date.now() - cached.time < 30000) return cached.promise;
  const promise = api('/api/home-snapshot' + (mode ? '?r18=1' : ''));
  homeSnapshotStates.set(mode, { time: Date.now(), promise });
  try {
    return await promise;
  } catch (e) {
    homeSnapshotStates.delete(mode);
    throw e;
  }
}
homeSectionData = async (section) => {
  const key = section.path + '?' + new URLSearchParams(section.params || {}).toString();
  for (let attempt = 0; attempt < 120; attempt++) {
    const snapshot = await homeSnapshot(r18Mode);
    if (Object.prototype.hasOwnProperty.call(snapshot.entries, key)) return snapshot.entries[key];
    if (!snapshot.refreshing && attempt > 3) throw Error('该来源暂时没有缓存，请稍后重试');
    await new Promise((resolve) => setTimeout(resolve, 1500));
    homeSnapshotStates.delete(r18Mode);
  }
  throw Error('首页缓存正在更新，请稍后重试');
};
for (const adapter of Object.values(homeAdapters)) {
  const original = adapter.cover;
  if (original) adapter.cover = (x) => x.homeThumb || original(x);
}
