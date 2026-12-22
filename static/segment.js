(() => {
  function mount(track) {
    if (!track) return;
    let frame = 0;
    function measure() {
      frame = 0;
      const target = track.querySelector('button[aria-pressed=true]');
      if (!target?.offsetWidth) {
        track.removeAttribute('data-slide');
        return;
      }
      const buttons = Array.from(track.querySelectorAll('button'));
      const width = track.clientWidth - 8;
      const unit =
        track.id === 'homeSources' ? (innerWidth <= 620 ? 80 : 105) : innerWidth <= 620 ? 98 : 128;
      const rows = Math.ceil(buttons.length / Math.max(1, Math.floor(width / unit)));
      const cols = Math.ceil(buttons.length / rows);
      const basis = rows === 1 ? 'auto' : Math.floor(width / cols) - 1 + 'px';
      if (track.style.getPropertyValue('--seg-basis') !== basis)
        track.style.setProperty('--seg-basis', basis);
      const r = target.getBoundingClientRect(),
        parent = track.getBoundingClientRect();
      // Ignore page entry translation. Press feedback must not shrink the marker.
      const pressed = target.matches(':active');
      const x = pressed ? target.offsetLeft : r.left - parent.left - track.clientLeft;
      const y = pressed ? target.offsetTop : r.top - parent.top - track.clientTop;
      const values = {
        sx: x,
        sy: y,
        sw: pressed ? target.offsetWidth : r.width,
        sh: pressed ? target.offsetHeight : r.height,
      };
      for (const [k, v] of Object.entries(values)) track.style.setProperty('--' + k, v + 'px');
      track.setAttribute('data-slide', '');
    }
    function schedule() {
      if (!frame) frame = requestAnimationFrame(measure);
    }
    new MutationObserver(schedule).observe(track, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ['aria-pressed', 'hidden'],
    });
    if (window.ResizeObserver) new ResizeObserver(schedule).observe(track);
    else window.addEventListener('resize', schedule);
    document.fonts?.ready.then(schedule);
    schedule();
  }
  function setup() {
    mount(document.getElementById('homeSources'));
    const view = document.getElementById('searchView');
    if (!view) return;
    const wait = new MutationObserver(connect);
    function connect() {
      const bar = view.querySelector('#gsFilterBar .gs-pills');
      if (bar) {
        wait.disconnect();
        mount(bar);
      }
    }
    wait.observe(view, { childList: true });
    connect();
  }
  if (document.readyState === 'loading')
    document.addEventListener('DOMContentLoaded', setup, { once: true });
  else setup();
})();
