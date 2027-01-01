/* 表格授权下载系统 — 前端单页应用（原生 JS，无构建步骤） */
(function () {
  'use strict';

  // Luckysheet 在移动端会执行 document.addEventListener('touchmove', e => e.preventDefault(), {passive:false})，
  // 这会连带禁掉整个应用（统计面板、弹窗、列表页）的原生触摸滚动。加载它之前屏蔽这一条全局监听，
  // 只放行正常的、非 passive:false 的监听；网格内部的滑动由 Luckysheet 自己的触摸处理或下方兜底逻辑负责。
  (function shieldGlobalTouchMove() {
    const nativeAdd = Document.prototype.addEventListener;
    Document.prototype.addEventListener = function (type, listener, options) {
      if (type === 'touchmove' && options && typeof options === 'object' && options.passive === false) return;
      return nativeAdd.call(this, type, listener, options);
    };
  })();

  const root = document.getElementById('app');
  const modalRoot = document.getElementById('modal-root');
  const toastRoot = document.getElementById('toast-root');

  const S = {
    user: null,
    adminSection: 'datasets',
    datasetId: null,
    datasets: [],
    users: [],
    // 在线表格编辑器状态
    snapshot: null,
    editorReady: false,
    editorDirty: false,
    editorCreated: false,
    editorDatasetId: null,
    saveStateEl: null,
    saveBtn: null,
    onWorkbookSaved: null,
    dirtyIgnoreUntil: 0,
  };

  // ============================================================
  // 基础工具
  // ============================================================
  function appendKids(el, kids) {
    for (const kid of kids) {
      if (kid === null || kid === undefined || kid === false) continue;
      if (Array.isArray(kid)) appendKids(el, kid);
      else if (kid instanceof Node) el.appendChild(kid);
      else el.appendChild(document.createTextNode(String(kid)));
    }
  }

  function h(tag, props, ...kids) {
    const el = document.createElement(tag);
    if (props) {
      for (const [k, v] of Object.entries(props)) {
        if (v === null || v === undefined || v === false) continue;
        if (k === 'class') el.className = v;
        else if (k === 'text') el.textContent = v;
        else if (k === 'html') el.innerHTML = v;
        else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
        else if (k === 'dataset') Object.assign(el.dataset, v);
        else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2).toLowerCase(), v);
        else if (k === 'value') el.value = v;
        else if (k in el && typeof v !== 'string') el[k] = v;
        else el.setAttribute(k, v === true ? '' : v);
      }
    }
    appendKids(el, kids);
    return el;
  }

  const ICON_PATHS = {
    table: '<rect x="3" y="4" width="18" height="16" rx="2.5"/><path d="M3 9.5h18M3 15h18M9.5 4v16"/>',
    users: '<circle cx="9" cy="8" r="3.2"/><path d="M2.6 20c.6-3.3 3.2-5 6.4-5s5.8 1.7 6.4 5"/><circle cx="17.2" cy="9" r="2.5"/><path d="M17 14.7c2.2.3 4 1.7 4.6 4.3"/>',
    download: '<path d="M12 3v12"/><path d="m7 10 5 5 5-5"/><path d="M4 21h16"/>',
    upload: '<path d="M12 17V5"/><path d="m7 9 5-5 5 5"/><path d="M4 21h16"/>',
    lock: '<rect x="5" y="11" width="14" height="10" rx="2.5"/><path d="M8 11V7.5a4 4 0 0 1 8 0V11"/>',
    file: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/>',
    fileText: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M8 13h8M8 17h6"/>',
    search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.6-3.6"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    x: '<path d="M6 6l12 12M18 6 6 18"/>',
    left: '<path d="m15 6-6 6 6 6"/>',
    right: '<path d="m9 6 6 6-6 6"/>',
    logout: '<path d="M15 4h3a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2h-3"/><path d="m10 8-4 4 4 4"/><path d="M6 12h9"/>',
    shield: '<path d="M12 3l7 3v6c0 4.4-3 7.7-7 9-4-1.3-7-4.6-7-9V6z"/><path d="m9 12 2 2 4-4"/>',
    check: '<path d="m5 12 5 5 9-10"/>',
    trash: '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v6M14 11v6"/>',
    edit: '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="m13.5 6.5 4 4"/>',
    eye: '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
    eyeOff: '<path d="M3 3l18 18"/><path d="M10.6 5.2A10.9 10.9 0 0 1 12 5c6.4 0 10 7 10 7a17.4 17.4 0 0 1-3.3 4.2"/><path d="M6.4 6.7A17.2 17.2 0 0 0 2 12s3.6 7 10 7c1.5 0 2.9-.4 4.2-1"/><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2"/>',
    log: '<path d="M9 6h12M9 12h12M9 18h12"/><circle cx="4" cy="6" r="1.1"/><circle cx="4" cy="12" r="1.1"/><circle cx="4" cy="18" r="1.1"/>',
    key: '<circle cx="8" cy="15" r="4"/><path d="m11 12 8.5-8.5"/><path d="m16.5 6.5 3 3"/><path d="m13.5 9.5 2 2"/>',
    alert: '<path d="M12 3.5 21.5 20h-19z"/><path d="M12 10v4.5"/><path d="M12 17.5h.01"/>',
    info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5"/><path d="M12 8h.01"/>',
    refresh: '<path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 5v6h-6"/>',
  };

  function icon(name, size = 18) {
    return h('span', { class: 'ico', 'aria-hidden': 'true', html: `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${ICON_PATHS[name] || ''}</svg>` });
  }

  function spinner() {
    return h('span', { class: 'spinner', 'aria-hidden': 'true' });
  }

  // 带「显示 / 隐藏」切换的密码输入框：返回包装元素，真实 input 在 wrap.inputEl
  function passwordField(opts = {}) {
    const input = h('input', Object.assign({ class: 'input', type: 'password' }, opts));
    const toggle = h('button', {
      class: 'pw-toggle', type: 'button', 'aria-label': '显示密码', 'aria-pressed': 'false', title: '显示密码',
    }, icon('eye', 18));
    toggle.addEventListener('click', () => {
      const show = input.type === 'password';
      input.type = show ? 'text' : 'password';
      toggle.replaceChildren(icon(show ? 'eyeOff' : 'eye', 18));
      toggle.setAttribute('aria-label', show ? '隐藏密码' : '显示密码');
      toggle.setAttribute('aria-pressed', show ? 'true' : 'false');
      toggle.title = show ? '隐藏密码' : '显示密码';
      input.focus({ preventScroll: true });
      if (show) {
        const end = input.value.length;
        try { input.setSelectionRange(end, end); } catch (e) { /* 部分输入类型不支持选区 */ }
      }
    });
    const wrap = h('div', { class: 'input-affix' }, input, toggle);
    wrap.inputEl = input;
    return wrap;
  }

  function fmtNum(n) {
    return Number(n || 0).toLocaleString('zh-CN');
  }

  function fmtTime(ts) {
    if (!ts) return '—';
    const d = new Date(ts * 1000);
    const p = (x) => String(x).padStart(2, '0');
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
  }

  function fmtSize(bytes) {
    if (bytes < 1024) return bytes + ' B';
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + ' KB';
    return (bytes / 1024 / 1024).toFixed(1) + ' MB';
  }

  function initialOf(name) {
    const s = (name || '?').trim();
    return s ? Array.from(s)[0].toUpperCase() : '?';
  }

  function truncate(s, n) {
    const arr = Array.from(String(s || ''));
    return arr.length > n ? arr.slice(0, n).join('') + '…' : arr.join('');
  }

  function toast(msg, type = 'info') {
    const node = h('div', { class: `toast ${type}` }, type === 'success' ? icon('check', 16) : type === 'error' ? icon('alert', 16) : icon('info', 16), h('span', { text: msg }));
    toastRoot.appendChild(node);
    setTimeout(() => {
      node.style.transition = 'opacity .25s, transform .25s';
      node.style.opacity = '0';
      node.style.transform = 'translateY(6px)';
      setTimeout(() => node.remove(), 260);
    }, 3200);
  }

  function triggerDownload(url) {
    const a = document.createElement('a');
    a.href = url;
    a.style.display = 'none';
    document.body.appendChild(a);
    a.click();
    setTimeout(() => a.remove(), 1000);
  }

  function handleUnauthorized() {
    if (S.user) {
      S.user = null;
      toast('登录已失效，请重新登录', 'error');
      renderLogin();
    }
  }

  async function api(path, opts = {}) {
    const method = (opts.method || 'GET').toUpperCase();
    const init = { method, headers: {}, credentials: 'same-origin' };
    if (method !== 'GET') init.headers['X-Requested-With'] = 'XMLHttpRequest';
    if (opts.json !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(opts.json);
    }
    if (opts.form) init.body = opts.form;
    let res;
    try {
      res = await fetch(path, init);
    } catch (e) {
      const err = new Error('网络连接失败，请检查网络后重试');
      err.network = true;
      throw err;
    }
    let data = null;
    const ct = res.headers.get('content-type') || '';
    if (ct.includes('application/json')) {
      try { data = await res.json(); } catch (e) { /* ignore */ }
    }
    if (!res.ok) {
      const err = new Error((data && data.error) || `请求失败（${res.status}）`);
      err.status = res.status;
      if (res.status === 401 && !opts.skipAuthRedirect) handleUnauthorized();
      throw err;
    }
    return data;
  }

  function busy(btn, on, text) {
    if (on) {
      btn.dataset.html = btn.innerHTML;
      btn.disabled = true;
      btn.replaceChildren(spinner(), document.createTextNode(text || '处理中…'));
    } else {
      btn.disabled = false;
      if (btn.dataset.html !== undefined) btn.innerHTML = btn.dataset.html;
      btn.dataset.html = '';
    }
  }

  // ============================================================
  // 在线表格（Luckysheet / LuckyExcel）支持
  // ============================================================
  const HEAVY_SHEET_KEYS = ['data', 'visibledatarow', 'visibledatacolumn', 'ch_width', 'rh_height'];
  let luckyLoader = null;

  // 按需加载 Luckysheet + LuckyExcel 的样式与脚本（登录页、门户不加载，保持轻量）
  function ensureLuckyLoaded() {
    if (window.luckysheet && window.LuckyExcel) return Promise.resolve();
    if (luckyLoader) return luckyLoader;
    luckyLoader = new Promise((resolve, reject) => {
      const links = [
        '/static/vendor/luckysheet/plugins/css/pluginsCss.css',
        '/static/vendor/luckysheet/plugins/plugins.css',
        '/static/vendor/luckysheet/css/luckysheet.css',
        '/static/vendor/luckysheet/assets/iconfont/iconfont.css',
      ];
      for (const href of links) {
        if (document.querySelector(`link[href="${href}"]`)) continue;
        const l = document.createElement('link');
        l.rel = 'stylesheet';
        l.href = href;
        document.head.appendChild(l);
      }
      const scripts = [
        '/static/vendor/luckysheet/plugins/js/plugin.js',
        '/static/vendor/luckysheet/luckysheet.umd.js',
        '/static/vendor/luckyexcel/luckyexcel.umd.js',
      ];
      let i = 0;
      const fail = () => { luckyLoader = null; reject(new Error('在线表格组件加载失败，请检查网络后重试')); };
      const next = () => {
        if (i >= scripts.length) {
          if (window.luckysheet && window.LuckyExcel) resolve();
          else fail();
          return;
        }
        const sc = document.createElement('script');
        sc.src = scripts[i++];
        sc.onload = next;
        sc.onerror = fail;
        document.head.appendChild(sc);
      };
      next();
    });
    return luckyLoader;
  }

  function matrixToCelldata(matrix) {
    const cells = [];
    if (!Array.isArray(matrix)) return cells;
    for (let r = 0; r < matrix.length; r++) {
      const row = matrix[r];
      if (!Array.isArray(row)) continue;
      for (let c = 0; c < row.length; c++) {
        const v = row[c];
        if (v && typeof v === 'object' && Object.keys(v).length) cells.push({ r, c, v });
      }
    }
    return cells;
  }

  // 把 Luckysheet 运行时工作表对象裁成可持久化的快照（剔除可视区域缓存等重型键）
  function trimSheets(sheets) {
    return (sheets || []).map((s) => {
      const out = {};
      for (const [k, v] of Object.entries(s)) {
        if (HEAVY_SHEET_KEYS.includes(k) || v === undefined) continue;
        out[k] = v;
      }
      if (!Array.isArray(out.celldata) || !out.celldata.length) {
        const fromData = matrixToCelldata(s.data);
        if (fromData.length || !Array.isArray(out.celldata)) out.celldata = fromData;
      }
      if (!Array.isArray(out.celldata)) out.celldata = [];
      return out;
    });
  }

  function excelSerialToText(serial) {
    const ms = Math.round((serial - 25569) * 86400 * 1000);
    const d = new Date(ms);
    if (isNaN(d.getTime())) return String(serial);
    const p = (x) => String(x).padStart(2, '0');
    const date = `${d.getUTCFullYear()}-${p(d.getUTCMonth() + 1)}-${p(d.getUTCDate())}`;
    if (d.getUTCHours() || d.getUTCMinutes() || d.getUTCSeconds()) {
      return `${date} ${p(d.getUTCHours())}:${p(d.getUTCMinutes())}:${p(d.getUTCSeconds())}`;
    }
    return date;
  }

  // 与服务端 sheet_model.display_text 保持一致：优先取显示文本 m，其次按类型格式化 v
  function cellDisplayText(cell) {
    if (!cell || typeof cell !== 'object') return '';
    if (cell.m !== undefined && cell.m !== null && String(cell.m) !== '') return String(cell.m);
    const val = cell.v;
    if (val === undefined || val === null) return '';
    if (typeof val === 'boolean') return val ? '是' : '否';
    const ct = cell.ct || {};
    if (ct.t === 'd' && typeof val === 'number') return excelSerialToText(val);
    if (typeof val === 'number' && Number.isInteger(val)) return String(val);
    return String(val);
  }

  function canonText(text) {
    return String(text === undefined || text === null ? '' : text).replace(/\s+/g, ' ').trim();
  }

  // 浏览器端分析快照（与服务端 sheet_model.derive_table / column_stats 同逻辑），用于上传第 2 步的列选择与预览
  function analyzeSnapshot(snapshot, sheetId) {
    const sheets = (snapshot && snapshot.sheets) || [];
    const sheet = sheets.find((s) => String(s.index) === String(sheetId)) || sheets[0];
    if (!sheet) throw new Error('没有可分析的工作表');
    const cmap = new Map();
    let maxR = -1;
    let maxC = -1;
    for (const it of sheet.celldata || []) {
      if (!it || typeof it.r !== 'number' || typeof it.c !== 'number' || !it.v) continue;
      cmap.set(it.r + '_' + it.c, it.v);
      if (it.r > maxR) maxR = it.r;
      if (it.c > maxC) maxC = it.c;
    }
    if (maxC < 0) throw new Error('该工作表中没有任何数据');
    const disp = (r, c) => cellDisplayText(cmap.get(r + '_' + c)).trim();
    let headerRow = 0;
    let found = false;
    const scan = Math.min(10, maxR + 1);
    for (let r = 0; r < scan && !found; r++) {
      let n = 0;
      for (let c = 0; c <= maxC; c++) if (disp(r, c) !== '') n++;
      if (n >= 2) { headerRow = r; found = true; }
    }
    if (!found) {
      for (let r = 0; r < scan && !found; r++) {
        for (let c = 0; c <= maxC; c++) {
          if (disp(r, c) !== '') { headerRow = r; found = true; break; }
        }
      }
    }
    const rawNames = [];
    for (let c = 0; c <= maxC; c++) rawNames.push(disp(headerRow, c).replace(/\s+/g, ' '));
    const seen = new Map();
    const columns = rawNames.map((name, i) => {
      const base = name || ('列' + (i + 1));
      if (seen.has(base)) {
        const n = seen.get(base) + 1;
        seen.set(base, n);
        return base + '（' + n + '）';
      }
      seen.set(base, 1);
      return base;
    });
    const rows = [];
    for (let r = headerRow + 1; r <= maxR; r++) {
      const cells = [];
      let any = false;
      for (let c = 0; c <= maxC; c++) {
        const t = disp(r, c);
        cells.push(t);
        if (t !== '') any = true;
      }
      if (any) rows.push(cells);
    }
    const columnStats = columns.map((name, ci) => {
      const counter = new Map();
      for (const row of rows) {
        const v = canonText(row[ci]);
        counter.set(v, (counter.get(v) || 0) + 1);
      }
      const items = Array.from(counter.entries()).sort((a, b) => (b[1] - a[1]) || (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0));
      return {
        index: ci,
        name,
        distinct_total: counter.size,
        distinct: items.slice(0, 40).map(([value, count]) => ({ value, label: value === '' ? '（空值）' : value, count })),
      };
    });
    return {
      sheet_id: String(sheet.index),
      sheet_name: sheet.name || '',
      header_row: headerRow,
      columns,
      row_count: rows.length,
      column_stats: columnStats,
      preview: rows.slice(0, 8),
    };
  }

  // ---------- 触屏适配：工具栏横向滑动 + 触摸滚动兜底 ----------
  let toolbarObserver = null;
  let toolbarExpandRaf = 0;
  let touchPanEl = null;
  let touchPanState = null;

  function isTouchDevice() {
    try {
      if (window.matchMedia) return window.matchMedia('(pointer: coarse)').matches;
    } catch (e) { /* ignore */ }
    return (navigator.maxTouchPoints || 0) > 0;
  }

  // Luckysheet 在窄屏会把放不下的工具按钮收进“更多”浮层；触屏上改为放回工具栏，由 CSS 让工具栏左右滑动
  function expandLuckyToolbarOnTouch() {
    if (!isTouchDevice()) return;
    const bar = document.querySelector('#luckysheet .toolbar');
    const more = document.getElementById('luckysheet-icon-morebtn-div');
    if (!bar || !more || !more.firstChild) return;
    const moreBtn = document.getElementById('luckysheet-icon-morebtn');
    if (moreBtn) moreBtn.style.display = 'none';
    while (more.firstChild) bar.appendChild(more.firstChild);
  }

  function unbindToolbarAutoExpand() {
    if (toolbarObserver) {
      try { toolbarObserver.disconnect(); } catch (e) { /* ignore */ }
      toolbarObserver = null;
    }
    if (toolbarExpandRaf) { cancelAnimationFrame(toolbarExpandRaf); toolbarExpandRaf = 0; }
  }

  function bindToolbarAutoExpand() {
    unbindToolbarAutoExpand();
    if (!isTouchDevice()) return;
    const more = document.getElementById('luckysheet-icon-morebtn-div');
    if (!more) return;
    // Luckysheet 每次窗口尺寸变化都会重排工具栏并把按钮搬进“更多”，搬进去后我们再搬回工具栏
    toolbarObserver = new MutationObserver(() => {
      if (toolbarExpandRaf) return;
      toolbarExpandRaf = requestAnimationFrame(() => {
        toolbarExpandRaf = 0;
        expandLuckyToolbarOnTouch();
      });
    });
    toolbarObserver.observe(more, { childList: true });
    expandLuckyToolbarOnTouch();
  }

  function onPanStart(e) {
    const t = e.target;
    if (e.touches.length !== 1 || !t || !t.closest || !t.closest('#luckysheet-grid-window-1, #luckysheet-cell-main')) {
      touchPanState = null;
      return;
    }
    const p = e.touches[0];
    touchPanState = { x: p.clientX, y: p.clientY, moved: false };
  }

  function onPanMove(e) {
    if (!touchPanState || e.touches.length !== 1) return;
    const sx = document.getElementById('luckysheet-scrollbar-x');
    const sy = document.getElementById('luckysheet-scrollbar-y');
    if (!sx || !sy) return;
    const p = e.touches[0];
    const dx = touchPanState.x - p.clientX;
    const dy = touchPanState.y - p.clientY;
    touchPanState.x = p.clientX;
    touchPanState.y = p.clientY;
    if (!touchPanState.moved && Math.abs(dx) + Math.abs(dy) < 4) return;
    touchPanState.moved = true;
    if (e.cancelable) e.preventDefault();
    sx.scrollLeft += dx;
    sy.scrollTop += dy;
  }

  function onPanEnd() { touchPanState = null; }

  function removeTouchPanFallback() {
    if (!touchPanEl) return;
    touchPanEl.removeEventListener('touchstart', onPanStart);
    touchPanEl.removeEventListener('touchmove', onPanMove);
    touchPanEl.removeEventListener('touchend', onPanEnd);
    touchPanEl.removeEventListener('touchcancel', onPanEnd);
    touchPanEl = null;
    touchPanState = null;
  }

  // Luckysheet 只在识别为移动端 UA 时启用内置触摸滚动（滚动条宽度被设为 0）；
  // 其它触屏环境（平板桌面模式、触屏笔记本等）由这里接管网格的滑动
  function installTouchPanFallback() {
    removeTouchPanFallback();
    if (!isTouchDevice()) return;
    const sx = document.getElementById('luckysheet-scrollbar-x');
    const sy = document.getElementById('luckysheet-scrollbar-y');
    const host = document.getElementById('luckysheet');
    if (!sx || !sy || !host) return;
    if (sx.clientHeight === 0 && sy.clientWidth === 0) return;
    touchPanEl = host;
    host.addEventListener('touchstart', onPanStart, { passive: true });
    host.addEventListener('touchmove', onPanMove, { passive: false });
    host.addEventListener('touchend', onPanEnd, { passive: true });
    host.addEventListener('touchcancel', onPanEnd, { passive: true });
  }

  function setupEditorTouch() {
    bindToolbarAutoExpand();
    installTouchPanFallback();
    unbindPanX();
    if (isTouchDevice()) {
      // 工具栏与标签栏的横向滑动由脚本处理（原生横向滚动到边缘会触发浏览器“侧滑返回”）
      panXCleanups = ['#luckysheet .toolbar', '.editor-shell .editor-tabs']
        .map((sel) => bindTouchPanX(document.querySelector(sel)))
        .filter(Boolean);
    }
  }

  function teardownEditorTouch() {
    unbindToolbarAutoExpand();
    removeTouchPanFallback();
    unbindPanX();
  }

  // 横向拖动滚动（用于工具栏/标签栏），返回解绑函数
  let panXCleanups = [];

  function bindTouchPanX(el) {
    if (!el) return null;
    let st = null;
    const onStart = (e) => {
      if (e.touches.length !== 1) { st = null; return; }
      st = { x: e.touches[0].clientX, y: e.touches[0].clientY, left: el.scrollLeft, on: false };
    };
    const onMove = (e) => {
      if (!st || e.touches.length !== 1) return;
      const dx = st.x - e.touches[0].clientX;
      const dy = st.y - e.touches[0].clientY;
      if (!st.on) {
        if (Math.abs(dx) < 6 && Math.abs(dy) < 6) return;
        if (Math.abs(dx) < Math.abs(dy)) { st = null; return; }
        st.on = true;
      }
      if (e.cancelable) e.preventDefault();
      el.scrollLeft = st.left + dx;
    };
    const onEnd = () => { st = null; };
    el.addEventListener('touchstart', onStart, { passive: true });
    el.addEventListener('touchmove', onMove, { passive: false });
    el.addEventListener('touchend', onEnd, { passive: true });
    el.addEventListener('touchcancel', onEnd, { passive: true });
    return () => {
      el.removeEventListener('touchstart', onStart);
      el.removeEventListener('touchmove', onMove);
      el.removeEventListener('touchend', onEnd);
      el.removeEventListener('touchcancel', onEnd);
    };
  }

  function unbindPanX() {
    for (const off of panXCleanups) {
      try { off(); } catch (e) { /* ignore */ }
    }
    panXCleanups = [];
  }

  function destroyLuckyEditor() {
    teardownEditorTouch();
    if (S.editorCreated && window.luckysheet) {
      try { luckysheet.destroy(); } catch (e) { /* ignore */ }
    }
    S.editorCreated = false;
    S.editorReady = false;
    S.editorDirty = false;
    S.editorDatasetId = null;
    S.snapshot = null;
    S.saveStateEl = null;
    S.saveBtn = null;
    S.onWorkbookSaved = null;
    S.dirtyIgnoreUntil = 0;
  }

  function updateSaveStateUI() {
    if (!S.saveStateEl) return;
    if (!S.editorReady) {
      S.saveStateEl.replaceChildren(h('span', { class: 'chip gray' }, '正在加载表格…'));
    } else if (S.editorDirty) {
      S.saveStateEl.replaceChildren(h('span', { class: 'chip amber' }, icon('edit', 12), '有未保存的修改'));
    } else {
      S.saveStateEl.replaceChildren(h('span', { class: 'chip teal' }, icon('check', 12), '所有修改已保存'));
    }
  }

  function markEditorDirty() {
    if (!S.editorReady || S.editorDirty) return;
    if (Date.now() < S.dirtyIgnoreUntil) return;
    S.editorDirty = true;
    updateSaveStateUI();
  }

  function confirmLeave() {
    if (!S.editorDirty) return Promise.resolve(true);
    return confirmDialog({
      title: '有未保存的修改',
      message: '当前表格有尚未保存的修改，离开后这些修改将会丢失。确定要离开吗？',
      confirmText: '放弃修改并离开',
      danger: true,
    });
  }

  function guardedLeave(fn) {
    confirmLeave().then((ok) => {
      if (!ok) return;
      destroyLuckyEditor();
      fn();
    });
  }

  async function saveWorkbook(btn) {
    if (!S.editorReady || !S.snapshot || !S.datasetId) return;
    if (btn && btn.disabled) return;
    const id = S.datasetId;
    if (btn) busy(btn, true, '保存中…');
    try {
      const raw = luckysheet.getAllSheets();
      const snapshot = { version: 1, sheets: trimSheets(raw) };
      const res = await api(`/api/admin/datasets/${id}/workbook`, { method: 'PUT', json: { snapshot } });
      if (S.datasetId !== id) return;
      S.snapshot = snapshot;
      S.editorDirty = false;
      S.dirtyIgnoreUntil = Date.now() + 500;
      const d = res.dataset;
      toast('已保存，修改已生效', 'success');
      if (!res.key_resolved_by_name) {
        toast(`权限列「${res.previous_key_column || '原列'}」已改名或不存在，现按同位置的「${d.key_column}」作为权限列，请检查授权`, 'error');
      }
      if (res.stale_permissions > 0) {
        toast(`有 ${res.stale_permissions} 个已授权值在最新数据中已不存在，请到「用户与授权」检查`, 'error');
      }
      if (S.onWorkbookSaved) await S.onWorkbookSaved(d);
    } catch (err) {
      toast(err.message || '保存失败，请重试', 'error');
    } finally {
      if (btn) busy(btn, false);
      updateSaveStateUI();
    }
  }

  // ============================================================
  // 弹窗 / 确认框
  // ============================================================
  function openModal(opts) {
    const overlay = h('div', { class: 'modal-overlay' });
    const titleEl = h('h3', { text: opts.title || '' });
    const subEl = h('div', { class: 'm-sub', text: opts.sub || '' });
    if (!opts.sub) subEl.style.display = 'none';
    const bodyEl = h('div', { class: 'modal-body' });
    const footEl = h('div', { class: 'modal-foot' });
    let closed = false;

    function onKey(e) {
      if (e.key === 'Escape') close();
    }
    function close() {
      if (closed) return;
      closed = true;
      document.removeEventListener('keydown', onKey);
      overlay.remove();
      if (opts.onClose) opts.onClose();
    }

    const dialog = h('div', { class: `modal ${opts.size || ''}`, role: 'dialog', 'aria-modal': 'true' },
      h('div', { class: 'modal-head' },
        h('div', { class: 'grow' }, titleEl, subEl),
        h('button', { class: 'modal-x', type: 'button', 'aria-label': '关闭', onClick: close }, icon('x'))
      ),
      bodyEl, footEl
    );
    overlay.appendChild(dialog);
    overlay.addEventListener('mousedown', (e) => { if (e.target === overlay) close(); });
    document.addEventListener('keydown', onKey);
    modalRoot.appendChild(overlay);
    if (opts.body) bodyEl.appendChild(opts.body);
    if (opts.foot) appendKids(footEl, [opts.foot]);
    if (!footEl.childNodes.length) footEl.style.display = 'none';

    return {
      close,
      bodyEl,
      footEl,
      setTitle(t, sub) { titleEl.textContent = t || ''; subEl.textContent = sub || ''; subEl.style.display = sub ? '' : 'none'; },
      setBody(nodes) { bodyEl.replaceChildren(); appendKids(bodyEl, nodes); },
      setFoot(nodes) { footEl.replaceChildren(); footEl.style.display = 'none'; if (nodes) { appendKids(footEl, [nodes]); footEl.style.display = ''; } },
    };
  }

  function confirmDialog(opts) {
    return new Promise((resolve) => {
      let answered = false;
      const m = openModal({
        title: opts.title || '请确认',
        size: 'sm',
        onClose: () => { if (!answered) resolve(false); },
        body: h('div', { class: 'hint', style: { fontSize: '14px', color: 'var(--ink-2)', lineHeight: '1.7' }, text: opts.message || '' }),
        foot: [
          h('button', { class: 'btn btn-ghost', type: 'button', onClick: () => m.close() }, '取消'),
          h('button', { class: `btn ${opts.danger ? 'btn-danger' : 'btn-primary'}`, type: 'button', onClick: () => { answered = true; m.close(); resolve(true); } }, opts.confirmText || '确定'),
        ],
      });
    });
  }

  // ============================================================
  // 登录 / 初始化
  // ============================================================
  function authHero() {
    const feature = (ico, title, desc) => h('div', { class: 'auth-feature' }, h('div', { class: 'fi' }, ico), h('div', null, h('h3', { text: title }), h('p', { text: desc })));
    return h('section', { class: 'auth-hero' },
      h('div', { class: 'auth-brand' },
        h('div', { class: 'brand-mark', text: '权' }),
        h('div', null, h('div', { class: 'brand-text', text: '表格授权下载' }), h('div', { class: 'brand-sub', text: '按列授权 · 登录下载' }))
      ),
      h('div', null,
        h('h1', null, '一份表格，', h('br'), '只让', h('em', null, '该看的人'), '看到'),
        h('p', { class: 'lead', text: '上传 Excel，指定一列作为权限主键；为每个账号分配该列中的具体值。成员登录后，只能预览和下载与自己授权值匹配的数据行。' }),
        h('div', { class: 'auth-features' },
          feature(icon('upload', 19), '上传即用', '支持任意结构的 .xlsx 表格，自动识别表头、日期与数值格式。'),
          feature(icon('key', 19), '按列授权', '使用部门、管理部门、存放地点……任选一列，作为权限主键。'),
          feature(icon('shield', 19), '只给该给的', '服务端按权限过滤，每人只能拿到属于自己的数据，下载全程留痕。')
        )
      ),
      h('div', { class: 'auth-foot', text: '表格授权下载系统' })
    );
  }

  function authPage(card) {
    return h('div', { class: 'auth-page' }, authHero(),
      h('section', { class: 'auth-panel' },
        h('div', { class: 'auth-card' },
          h('div', { class: 'mobile-brand' }, h('div', { class: 'brand-mark', text: '权' }), h('span', { class: 'brand-name', text: '表格授权下载' })),
          card
        )
      )
    );
  }

  function renderLogin() {
    destroyLuckyEditor();
    document.title = '登录 · 表格授权下载';
    const errEl = h('div', { class: 'form-error', style: { display: 'none' } });
    const username = h('input', { class: 'input', type: 'text', placeholder: '请输入用户名', autocomplete: 'username', autofocus: true });
    const passwordWrap = passwordField({ placeholder: '请输入密码', autocomplete: 'current-password' });
    const password = passwordWrap.inputEl;
    const submitBtn = h('button', { class: 'btn btn-primary btn-lg btn-block', type: 'submit' }, '登 录');

    const form = h('form', {
      novalidate: true,
      onSubmit: async (e) => {
        e.preventDefault();
        errEl.style.display = 'none';
        const u = username.value.trim();
        const p = password.value;
        if (!u || !p) { errEl.textContent = '请输入用户名和密码'; errEl.style.display = ''; return; }
        busy(submitBtn, true, '登录中…');
        try {
          const data = await api('/api/login', { method: 'POST', json: { username: u, password: p }, skipAuthRedirect: true });
          S.user = data.user;
          S.datasetId = null;
          S.adminSection = 'datasets';
          toast(`欢迎回来，${data.user.display_name}`, 'success');
          route();
        } catch (err) {
          busy(submitBtn, false);
          submitBtn.textContent = '登 录';
          errEl.textContent = err.message;
          errEl.style.display = '';
        }
      },
    },
      errEl,
      h('div', { class: 'field' }, h('label', { text: '用户名' }), username),
      h('div', { class: 'field' }, h('label', { text: '密码' }), passwordWrap),
      submitBtn
    );

    root.replaceChildren(authPage(h('div', null,
      h('h2', { text: '欢迎回来' }),
      h('p', { class: 'sub', text: '请使用管理员分配给你的账号登录' }),
      form,
      h('div', { class: 'auth-switch', text: '登录后仅能查看与下载你被授权的数据' })
    )));
  }

  function renderSetup() {
    document.title = '初始化 · 表格授权下载';
    const errEl = h('div', { class: 'form-error', style: { display: 'none' } });
    const username = h('input', { class: 'input', type: 'text', value: 'admin', autocomplete: 'username' });
    const displayName = h('input', { class: 'input', type: 'text', value: '系统管理员', autocomplete: 'name' });
    const passwordWrap = passwordField({ placeholder: '至少 6 位', autocomplete: 'new-password' });
    const confirmWrap = passwordField({ placeholder: '再次输入密码', autocomplete: 'new-password' });
    const password = passwordWrap.inputEl;
    const confirm = confirmWrap.inputEl;
    const submitBtn = h('button', { class: 'btn btn-primary btn-lg btn-block', type: 'submit' }, '创建管理员并进入系统');

    const form = h('form', {
      novalidate: true,
      onSubmit: async (e) => {
        e.preventDefault();
        errEl.style.display = 'none';
        const u = username.value.trim();
        const p = password.value;
        if (u.length < 2) { errEl.textContent = '用户名至少 2 个字符'; errEl.style.display = ''; return; }
        if (p.length < 6) { errEl.textContent = '密码至少需要 6 位'; errEl.style.display = ''; return; }
        if (p !== confirm.value) { errEl.textContent = '两次输入的密码不一致'; errEl.style.display = ''; return; }
        busy(submitBtn, true, '创建中…');
        try {
          const data = await api('/api/setup', { method: 'POST', json: { username: u, display_name: displayName.value.trim(), password: p }, skipAuthRedirect: true });
          S.user = data.user;
          toast('管理员账号已创建', 'success');
          route();
        } catch (err) {
          busy(submitBtn, false);
          errEl.textContent = err.message;
          errEl.style.display = '';
        }
      },
    },
      errEl,
      h('div', { class: 'field' }, h('label', { text: '管理员用户名' }), username),
      h('div', { class: 'field' }, h('label', { text: '显示名称' }), displayName),
      h('div', { class: 'field' }, h('label', { text: '登录密码' }), passwordWrap, h('div', { class: 'hint', text: '建议使用字母、数字组合，至少 6 位。' })),
      h('div', { class: 'field' }, h('label', { text: '确认密码' }), confirmWrap),
      submitBtn
    );

    root.replaceChildren(authPage(h('div', null,
      h('h2', { text: '初始化系统' }),
      h('p', { class: 'sub', text: '首次使用，请先创建管理员账号。创建后即可上传表格并给成员授权。' }),
      form
    )));
  }

  // ============================================================
  // 修改密码（通用）
  // ============================================================
  function openChangePasswordModal() {
    const errEl = h('div', { class: 'form-error', style: { display: 'none' } });
    const oldPwWrap = passwordField({ autocomplete: 'current-password' });
    const newPwWrap = passwordField({ placeholder: '至少 6 位', autocomplete: 'new-password' });
    const confirmPwWrap = passwordField({ autocomplete: 'new-password' });
    const oldPw = oldPwWrap.inputEl;
    const newPw = newPwWrap.inputEl;
    const confirmPw = confirmPwWrap.inputEl;
    const saveBtn = h('button', { class: 'btn btn-primary', type: 'button' }, '保存新密码');

    const m = openModal({
      title: '修改密码',
      sub: `当前账号：${S.user ? S.user.username : ''}`,
      size: 'sm',
      body: h('div', null,
        errEl,
        h('div', { class: 'field' }, h('label', { text: '原密码' }), oldPwWrap),
        h('div', { class: 'field' }, h('label', { text: '新密码' }), newPwWrap, h('div', { class: 'hint', text: '修改后，其他设备上的登录会话将失效。' })),
        h('div', { class: 'field' }, h('label', { text: '确认新密码' }), confirmPwWrap)
      ),
      foot: [
        h('button', { class: 'btn btn-ghost', type: 'button', onClick: () => m.close() }, '取消'),
        saveBtn,
      ],
    });
    saveBtn.addEventListener('click', async () => {
      errEl.style.display = 'none';
      if (!oldPw.value) { errEl.textContent = '请输入原密码'; errEl.style.display = ''; return; }
      if (newPw.value.length < 6) { errEl.textContent = '新密码至少需要 6 位'; errEl.style.display = ''; return; }
      if (newPw.value !== confirmPw.value) { errEl.textContent = '两次输入的新密码不一致'; errEl.style.display = ''; return; }
      busy(saveBtn, true, '保存中…');
      try {
        await api('/api/me/password', { method: 'POST', json: { old_password: oldPw.value, new_password: newPw.value } });
        toast('密码已修改', 'success');
        m.close();
      } catch (err) {
        busy(saveBtn, false);
        errEl.textContent = err.message;
        errEl.style.display = '';
      }
    });
  }

  async function logout() {
    if (S.editorDirty) {
      const ok = await confirmDialog({ title: '有未保存的修改', message: '当前表格有尚未保存的修改，退出登录后这些修改将会丢失。确定退出吗？', confirmText: '放弃修改并退出', danger: true });
      if (!ok) return;
    }
    try { await api('/api/logout', { method: 'POST', skipAuthRedirect: true }); } catch (e) { /* ignore */ }
    destroyLuckyEditor();
    S.user = null;
    S.datasetId = null;
    S.adminSection = 'datasets';
    renderLogin();
  }

  // ============================================================
  // 应用入口
  // ============================================================
  function route() {
    if (!S.user) return renderLogin();
    if (S.user.role === 'admin') return showDatasets();
    return showPortal();
  }

  async function boot() {
    try {
      const st = await api('/api/status', { skipAuthRedirect: true });
      if (st.needs_setup) return renderSetup();
      if (st.user) {
        S.user = st.user;
        return route();
      }
      renderLogin();
    } catch (err) {
      root.replaceChildren(h('div', { class: 'loading' }, h('span', { text: err.message })));
    }
  }

  // ============================================================
  // 管理端外壳
  // ============================================================
  const NAV_ITEMS = [
    ['datasets', '数据表', 'table'],
    ['users', '用户与授权', 'users'],
    ['downloads', '下载记录', 'download'],
    ['audit', '操作日志', 'log'],
  ];

  function adminFrame(opts) {
    const user = S.user;
    const navItems = NAV_ITEMS.filter(([key]) => key !== 'audit' || (user && user.role === 'admin'));
    const nav = h('nav', { class: 'nav' },
      h('div', { class: 'nav-label', text: '管理后台' }),
      navItems.map(([key, label, ico]) => h('button', {
        class: `nav-item ${opts.section === key ? 'active' : ''}`, type: 'button',
        onClick: () => {
          const go = () => {
            if (key === 'datasets') showDatasets();
            else if (key === 'users') showUsers();
            else if (key === 'downloads') showDownloads();
            else if (key === 'audit') showAuditLogs();
          };
          if (opts.section === key && key !== 'datasets') return;
          if (S.editorDirty) { guardedLeave(go); return; }
          destroyLuckyEditor();
          go();
        },
      }, icon(ico, 18), h('span', { text: label })))
    );
    const sidebar = h('aside', { class: 'sidebar' },
      h('div', { class: 'brand' },
        h('div', { class: 'brand-mark', text: '权' }),
        h('div', null, h('div', { class: 'brand-name', text: '表格授权下载' }), h('div', { class: 'brand-sub', text: '管理后台' }))
      ),
      nav,
      h('div', { class: 'sidebar-foot' },
        h('div', { class: 'side-me' },
          h('div', { class: 'avatar', text: initialOf(user.display_name) }),
          h('div', { style: { minWidth: '0' } },
            h('div', { class: 'nm', text: user.display_name }),
            h('div', { class: 'rl', text: user.username + ' · 管理员' })
          )
        ),
        h('div', { class: 'side-actions' },
          h('button', { class: 'side-btn', type: 'button', onClick: openChangePasswordModal }, icon('lock', 13), '改密码'),
          h('button', { class: 'side-btn', type: 'button', onClick: logout }, icon('logout', 13), '退出')
        )
      )
    );
    const topbar = h('header', { class: 'topbar' },
      h('div', null, h('h1', { text: opts.title }), opts.desc ? h('p', { class: 'desc', text: opts.desc }) : null),
      h('div', { class: 'topbar-actions' }, opts.actions || null)
    );
    const main = h('main', { class: 'main' }, topbar, h('div', { class: 'content' }, opts.body));
    root.replaceChildren(h('div', { class: 'shell' + (opts.shellClass ? ' ' + opts.shellClass : '') }, sidebar, main));
  }

  function loadingPanel(text) {
    return h('div', { class: 'loading', style: { minHeight: '300px' } }, spinner(), h('span', { text: text || '加载中…' }));
  }

  // ============================================================
  // 管理端：数据表列表
  // ============================================================
  async function showDatasets() {
    destroyLuckyEditor();
    S.adminSection = 'datasets';
    S.datasetId = null;
    document.title = '数据表 · 表格授权下载';
    adminFrame({
      section: 'datasets', title: '数据表', desc: '上传 Excel 表格并指定一列作为权限主键，再按该列的值给成员授权',
      actions: h('button', { class: 'btn btn-primary', type: 'button', onClick: () => openUploadModal((id) => showDatasetDetail(id)) }, icon('upload', 17), '上传表格'),
      body: loadingPanel(),
    });
    let datasets;
    try {
      const res = await api('/api/admin/datasets');
      datasets = res.datasets;
      S.datasets = datasets;
    } catch (err) {
      adminFrame({ section: 'datasets', title: '数据表', desc: '上传 Excel 表格并指定一列作为权限主键，再按该列的值给成员授权', body: emptyState('alert', '加载失败', err.message) });
      return;
    }
    const body = datasets.length ? h('div', { class: 'dataset-grid' }, datasets.map(renderDatasetItem)) :
      emptyState('table', '还没有上传任何表格', '上传一份 .xlsx 表格后，选择其中一列作为权限主键（例如「使用部门」），就可以按值给成员授权了。',
        h('button', { class: 'btn btn-primary', type: 'button', onClick: () => openUploadModal((id) => showDatasetDetail(id)) }, icon('upload', 17), '上传第一张表格'));

    adminFrame({
      section: 'datasets', title: '数据表', desc: `共 ${datasets.length} 张数据表 · 成员登录后只能看到自己被授权的数据行`,
      actions: h('button', { class: 'btn btn-primary', type: 'button', onClick: () => openUploadModal((id) => showDatasetDetail(id)) }, icon('upload', 17), '上传表格'),
      body,
    });
  }

  function renderDatasetItem(d) {
    return h('div', { class: 'ds-item' },
      h('div', { class: 'ds-item-top' },
        h('div', { class: 'ds-icon' }, icon('table', 20)),
        h('div', { style: { minWidth: '0', flex: '1' } },
          h('div', { class: 'ds-item-name', text: d.name, title: '查看数据表详情', onClick: () => showDatasetDetail(d.id) }),
          h('div', { class: 'ds-item-file', text: d.filename || '—' })
        )
      ),
      h('div', { class: 'ds-item-meta' },
        h('span', { class: 'chip' }, icon('key', 13), `权限列：${d.key_column}`),
        h('span', { class: 'chip gray' }, fmtNum(d.row_count), ' 行'),
        h('span', { class: 'chip gray' }, fmtNum(d.column_count), ' 列'),
        h('span', { class: `chip ${d.authorized_users > 0 ? 'teal' : 'gray'}` }, `已授权 ${d.authorized_users} 个账号`)
      ),
      h('div', { class: 'ds-item-foot' },
        h('button', { class: 'btn btn-sm btn-outline', type: 'button', onClick: () => showDatasetDetail(d.id) }, icon('eye', 14), '查看详情'),
        h('button', { class: 'btn btn-sm btn-ghost', type: 'button', onClick: () => triggerDownload(`/api/admin/datasets/${d.id}/download?format=xlsx`), title: '导出全表' }, icon('download', 14), '导出全表'),
        h('span', { class: 'grow' }),
        h('button', { class: 'btn btn-sm btn-danger', type: 'button', onClick: () => deleteDataset(d) }, icon('trash', 14), '删除')
      )
    );
  }

  function emptyState(ico, title, desc, action) {
    return h('div', { class: 'empty' },
      h('div', { class: 'e-ico' }, icon(ico, 26)),
      h('h3', { text: title }),
      h('p', { text: desc }),
      action || null
    );
  }

  async function deleteDataset(d) {
    const ok = await confirmDialog({
      title: '删除数据表',
      message: `确定删除「${d.name}」吗？\n该表的 ${fmtNum(d.row_count)} 行数据与已有授权关系会一并删除，且不可恢复。`,
      confirmText: '确认删除', danger: true,
    });
    if (!ok) return;
    try {
      await api(`/api/admin/datasets/${d.id}`, { method: 'DELETE' });
      toast('数据表已删除', 'success');
      destroyLuckyEditor();
      showDatasets();
    } catch (err) { toast(err.message, 'error'); }
  }

  // ============================================================
  // 管理端：上传表格弹窗（浏览器端 LuckyExcel → Luckysheet 快照）
  // ============================================================
  function convertExcelFile(file) {
    return new Promise((resolve, reject) => {
      try {
        LuckyExcel.transformExcelToLucky(
          file,
          (exportJson) => {
            if (!exportJson || !Array.isArray(exportJson.sheets) || !exportJson.sheets.length) {
              reject(new Error('没有从文件中解析出工作表，请确认文件内容是否正常'));
              return;
            }
            resolve(exportJson);
          },
          () => reject(new Error('表格解析失败：文件可能已损坏、加密或格式不受支持'))
        );
      } catch (e) {
        reject(new Error('表格解析失败：' + (e && e.message ? e.message : '未知错误')));
      }
    });
  }

  // 借助一个离屏的 Luckysheet 实例把 LuckyExcel 的导出结果规整成标准快照（含样式、合并、行高列宽等）
  function snapshotFromExport(exportJson, activeName, title) {
    return new Promise((resolve, reject) => {
      const wrap = document.createElement('div');
      wrap.className = 'ls-offscreen';
      const host = document.createElement('div');
      host.id = 'ls-offscreen-host';
      host.style.cssText = 'position:absolute;left:0;top:0;right:0;bottom:0;';
      wrap.appendChild(host);
      document.body.appendChild(wrap);
      let done = false;
      let timer = null;
      const finish = () => {
        if (done) return;
        done = true;
        if (timer) clearTimeout(timer);
        try {
          const raw = luckysheet.getAllSheets();
          if (!raw || !raw.length) throw new Error('表格转换失败');
          resolve(trimSheets(raw));
        } catch (e) {
          reject(new Error('表格转换失败：' + (e && e.message ? e.message : '未知错误')));
        } finally {
          try { luckysheet.destroy(); } catch (e) { /* ignore */ }
          wrap.remove();
        }
      };
      const sheets = (exportJson.sheets || []).map((s) => {
        const copy = Object.assign({}, s);
        copy.status = copy.name === activeName ? '1' : '0';
        return copy;
      });
      try {
        luckysheet.create({
          container: 'ls-offscreen-host',
          data: sheets,
          lang: 'zh',
          title: title || '',
          showinfobar: false,
          showtoolbar: false,
          showsheetbar: false,
          showstatisticBar: false,
          showConfigWindow: false,
          allowEdit: true,
          userInfo: false,
          myFolderUrl: '',
          hook: { workbookCreateAfter: () => setTimeout(finish, 20) },
        });
        timer = setTimeout(finish, 20000);
      } catch (e) {
        done = true;
        if (timer) clearTimeout(timer);
        try { luckysheet.destroy(); } catch (e2) { /* ignore */ }
        wrap.remove();
        reject(new Error('表格转换失败：' + (e && e.message ? e.message : '未知错误')));
      }
    });
  }

  function openUploadModal(onCreated) {
    const st = {
      step: 'pick', file: null, name: '', exportJson: null, sheetList: [],
      chosenName: '', snapshot: null, sheetId: '', sheetName: '', analysis: null,
      keyIdx: null, error: '', closed: false,
    };
    const m = openModal({
      title: '上传表格',
      sub: '选择 .xlsx 文件，解析后指定一列作为权限主键',
      size: 'lg',
      body: h('div'),
      foot: h('div'),
      onClose: () => { st.closed = true; st.snapshot = null; st.exportJson = null; },
    });

    let picker = null;

    function fileField() {
      const input = h('input', { type: 'file', accept: '.xlsx,.xlsm', style: { display: 'none' } });
      const dz = h('div', {
        class: 'dropzone', tabindex: '0',
        onClick: () => input.click(),
        onKeydown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); input.click(); } },
        onDragover: (e) => { e.preventDefault(); dz.classList.add('drag'); },
        onDragleave: () => dz.classList.remove('drag'),
        onDrop: (e) => {
          e.preventDefault();
          dz.classList.remove('drag');
          const f = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
          if (f) pickFile(f);
        },
      }, h('div', { class: 'dz-ico' }, icon('upload', 22)), h('div', { class: 'dz-title', text: '点击选择文件，或将 Excel 拖到这里' }), h('div', { class: 'dz-sub', text: '支持 .xlsx / .xlsm，单个文件不超过 20MB' }));
      dz.appendChild(input);
      input.addEventListener('change', () => { if (input.files[0]) pickFile(input.files[0]); });

      function pickFile(f) {
        if (!/\.(xlsx|xlsm)$/i.test(f.name)) {
          if (/\.xls$/i.test(f.name)) return toast('不支持旧版 .xls，请先另存为 .xlsx', 'error');
          return toast('请选择 .xlsx 或 .xlsm 格式的 Excel 文件', 'error');
        }
        if (f.size > 20 * 1024 * 1024) return toast('文件超过 20MB 上限', 'error');
        st.file = f;
        if (!st.name) st.name = f.name.replace(/\.(xlsx|xlsm)$/i, '');
        st.error = '';
        drawPick();
      }
      return { input, dz, pickFile, getFile: () => st.file };
    }

    function errBox() {
      return h('div', { class: 'form-error', style: { display: st.error ? '' : 'none' } }, st.error || '');
    }

    function drawPick() {
      if (!picker) picker = fileField();
      const f = st.file;
      const nameInput = h('input', { class: 'input', type: 'text', value: st.name, placeholder: '例如：固定资产信息表', maxlength: '80' });
      nameInput.addEventListener('input', () => { st.name = nameInput.value; });
      const errEl = errBox();

      m.setTitle('上传表格', '第 1 步 / 共 2 步 · 选择文件并填写名称');
      m.setBody([
        f ? null : picker.dz,
        f ? h('div', { class: 'file-chip' }, icon('file', 18), h('span', { text: f.name, style: { overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' } }), h('span', { class: 'fsize', text: fmtSize(f.size) }),
          h('button', { class: 'btn-link muted', type: 'button', onClick: () => { st.file = null; picker.input.value = ''; st.error = ''; drawPick(); } }, '重新选择')) : null,
        f ? h('div', { class: 'step-title' }, h('span', { class: 'step-num', text: '2' }), '给这张数据表起个名字') : null,
        f ? h('div', { class: 'field', style: { marginBottom: '4px' } }, nameInput) : null,
        h('div', { class: 'hint mt-8', text: '表格将在浏览器中转换为在线可编辑格式（保留样式、合并单元格、公式等）；默认以表头前几行中第一个“满两列”的行作为表头，首行是合并标题的表格也能自动识别。' }),
        errEl,
      ]);
      const nextBtn = h('button', { class: 'btn btn-primary', type: 'button' }, icon('right', 16), '解析表格');
      m.setFoot([
        h('button', { class: 'btn btn-ghost', type: 'button', onClick: () => m.close() }, '取消'),
        nextBtn,
      ]);
      nextBtn.addEventListener('click', async () => {
        errEl.style.display = 'none';
        if (!st.file) { errEl.textContent = '请先选择要上传的 Excel 文件'; errEl.style.display = ''; return; }
        if (!st.name.trim()) { errEl.textContent = '请填写数据表名称'; errEl.style.display = ''; return; }
        st.error = '';
        busy(nextBtn, true, '解析中…');
        let exportJson;
        try {
          await ensureLuckyLoaded();
          exportJson = await convertExcelFile(st.file);
        } catch (err) {
          if (st.closed) return;
          busy(nextBtn, false);
          errEl.textContent = err.message;
          errEl.style.display = '';
          return;
        }
        if (st.closed) return;
        st.exportJson = exportJson;
        st.sheetList = exportJson.sheets.map((s) => ({ name: s.name || 'Sheet', index: s.index }));
        if (st.sheetList.length > 1) {
          drawSheetPicker();
          return;
        }
        prepareSheet(st.sheetList[0].name);
      });
    }

    function drawSheetPicker() {
      let chosen = st.chosenName || (st.sheetList[0] && st.sheetList[0].name) || '';
      const errEl = errBox();
      const list = h('div', { class: 'col-pick-list' });
      const rebuild = () => {
        list.replaceChildren(...st.sheetList.map((s) => {
          const sel = chosen === s.name;
          return h('div', { class: `col-pick ${sel ? 'sel' : ''}`, onClick: () => { chosen = s.name; rebuild(); } },
            h('div', { class: 'cp-top' }, h('input', { type: 'radio', name: 'sheetpick', checked: sel }), h('span', { text: s.name })));
        }));
      };
      rebuild();
      m.setTitle('上传表格', '第 1 步 / 共 2 步 · 该文件包含多个工作表，请选择权限数据所在的工作表');
      m.setBody([
        errEl,
        h('div', { class: 'step-title' }, '选择工作表'),
        list,
        h('div', { class: 'hint mt-8', text: '选中的工作表用于提取权限数据与按权限导出；其余工作表会一并保留，可在在线编辑中切换查看和修改。' }),
      ]);
      const nextBtn = h('button', { class: 'btn btn-primary', type: 'button' }, icon('right', 16), '解析所选工作表');
      m.setFoot([
        h('button', { class: 'btn btn-ghost', type: 'button', onClick: () => { st.chosenName = chosen; st.error = ''; drawPick(); } }, icon('left', 16), '上一步'),
        nextBtn,
      ]);
      nextBtn.addEventListener('click', () => {
        if (!chosen) { errEl.textContent = '请选择一个工作表'; errEl.style.display = ''; return; }
        st.error = '';
        st.chosenName = chosen;
        prepareSheet(chosen);
      });
    }

    function drawConverting(text) {
      m.setTitle('上传表格', '正在处理表格，请稍候…');
      m.setBody([h('div', { class: 'converting' }, spinner(), h('div', { text: text || '正在解析表格…' }), h('div', { class: 'hint', text: '大表格首次转换可能需要几秒钟，请不要关闭窗口' }))]);
      m.setFoot([h('button', { class: 'btn btn-ghost', type: 'button', onClick: () => m.close() }, '取消')]);
    }

    async function prepareSheet(name) {
      drawConverting('正在解析并转换表格数据…');
      await new Promise((r) => setTimeout(r, 40));
      try {
        const sheets = await snapshotFromExport(st.exportJson, name, st.name);
        if (st.closed) return;
        const active = sheets.find((s) => s.name === name) || sheets[0];
        const analysis = analyzeSnapshot({ sheets }, active.index);
        st.snapshot = { version: 1, sheets };
        st.sheetId = analysis.sheet_id;
        st.sheetName = analysis.sheet_name;
        st.analysis = analysis;
        st.keyIdx = null;
        st.error = '';
        drawChoose();
      } catch (err) {
        if (st.closed) return;
        st.error = (err && err.message) || '解析失败，请重试';
        if (st.sheetList.length > 1) drawSheetPicker();
        else drawPick();
      }
    }

    function drawChoose() {
      const res = st.analysis;
      const errEl = errBox();
      const nameInput = h('input', { class: 'input', type: 'text', value: st.name, maxlength: '80' });
      nameInput.addEventListener('input', () => { st.name = nameInput.value; });

      const previewBox = h('div', { class: 'key-preview', style: { display: 'none' } });
      const colList = h('div', { class: 'col-pick-list', style: { maxHeight: '250px' } });
      const createBtn = h('button', { class: 'btn btn-primary', type: 'button', disabled: true }, icon('check', 16), '创建数据表并开始编辑');

      function refreshState() {
        for (const node of colList.children) {
          const on = Number(node.dataset.idx) === st.keyIdx;
          node.classList.toggle('sel', on);
          const radio = node.querySelector('input[type="radio"]');
          if (radio) radio.checked = on;
        }
        createBtn.disabled = st.keyIdx === null || !st.name.trim();
        if (st.keyIdx === null) { previewBox.style.display = 'none'; return; }
        const cs = res.column_stats.find((c) => c.index === st.keyIdx);
        if (!cs) { previewBox.style.display = 'none'; return; }
        previewBox.style.display = '';
        previewBox.replaceChildren(
          h('div', null, '将以 ', h('b', { text: `「${cs.name}」` }), ' 作为权限主键：拥有该列某一值的账号，只能看到该值对应的数据行。'),
          h('div', { text: `该列共有 ${fmtNum(cs.distinct_total)} 个不同的值，出现最多的有：` }),
          h('div', { class: 'kp-chips' }, cs.distinct.slice(0, 10).map((v) => h('span', { class: 'chip' }, h('span', { text: truncate(v.label, 14) }), h('b', { text: fmtNum(v.count) }))), cs.distinct_total > 10 ? h('span', { class: 'hint', text: `等 ${fmtNum(cs.distinct_total)} 个值` }) : null)
        );
      }

      for (const cs of res.column_stats) {
        const top = cs.distinct.slice(0, 3).map((v) => v.label).join('、');
        const node = h('div', { class: 'col-pick', dataset: { idx: String(cs.index) }, onClick: () => { st.keyIdx = cs.index; refreshState(); } },
          h('div', { class: 'cp-top' }, h('input', { type: 'radio', name: 'keycol', checked: st.keyIdx === cs.index }), h('span', { text: cs.name })),
          h('div', { class: 'cp-meta', text: `${fmtNum(cs.distinct_total)} 个不同值` }),
          h('div', { class: 'cp-vals', text: top ? '如：' + top : '—', title: top })
        );
        colList.appendChild(node);
      }

      const previewTable = h('div', { class: 'table-wrap', style: { maxHeight: '210px' } },
        h('table', { class: 'tbl' },
          h('thead', null, h('tr', null, res.columns.map((c) => h('th', { text: c })))),
          h('tbody', null, res.preview.map((r) => h('tr', null, r.map((cell) => h('td', { class: 'nowrap', text: cell === '' ? '—' : truncate(cell, 26), title: cell })))))
        )
      );
      refreshState();

      m.setTitle('上传表格', '第 2 步 / 共 2 步 · 选择权限列（主键），确认后创建数据表');
      m.setBody([
        errEl,
        h('div', { class: 'row', style: { marginBottom: '12px' } },
          h('span', { class: 'chip gray' }, icon('file', 13), truncate(st.file ? st.file.name : st.name, 32)),
          st.sheetList.length > 1 ? h('span', { class: 'chip gray' }, '工作表：', res.sheet_name) : null,
          h('span', { class: 'chip' }, fmtNum(res.row_count), ' 行'),
          h('span', { class: 'chip' }, fmtNum(res.columns.length), ' 列')
        ),
        h('div', { class: 'field', style: { marginBottom: '8px' } }, h('label', { text: '数据表名称' }), nameInput),
        h('div', { class: 'step-title' }, h('span', { class: 'step-num', text: '1' }), '选择权限列（主键列）'),
        h('div', { class: 'hint', style: { marginBottom: '8px' }, text: '这张表的每一行都按该列的值归属到某个权限值；普通账号只能看到被授权值对应的行。例如选择「使用部门」。' }),
        colList,
        previewBox,
        h('div', { class: 'step-title' }, h('span', { class: 'step-num', text: '2' }), '数据预览（前 8 行）'),
        previewTable,
      ]);
      m.setFoot([
        h('button', { class: 'btn btn-ghost', type: 'button', onClick: () => { st.error = ''; if (st.sheetList.length > 1) drawSheetPicker(); else drawPick(); } }, icon('left', 16), '上一步'),
        createBtn,
      ]);
      createBtn.addEventListener('click', async () => {
        errEl.style.display = 'none';
        if (st.keyIdx === null) { errEl.textContent = '请选择一列作为权限列'; errEl.style.display = ''; return; }
        if (!st.name.trim()) { errEl.textContent = '请填写数据表名称'; errEl.style.display = ''; return; }
        busy(createBtn, true, '创建中…');
        try {
          const out = await api('/api/admin/datasets', {
            method: 'POST',
            json: {
              name: st.name.trim(),
              filename: st.file ? st.file.name : '',
              sheet_id: st.sheetId,
              header_row: st.analysis.header_row,
              key_column_name: st.analysis.columns[st.keyIdx],
              snapshot: st.snapshot,
            },
          });
          toast('数据表已创建，已进入在线编辑', 'success');
          m.close();
          onCreated(out.dataset.id);
        } catch (err) {
          busy(createBtn, false);
          createBtn.disabled = false;
          errEl.textContent = err.message;
          errEl.style.display = '';
        }
      });
    }

    drawPick();
  }

  // ============================================================
  // 管理端：数据表详情（Luckysheet 在线编辑 + 权限与统计）
  // ============================================================
  function editorTopbarDesc(d) {
    return `来源文件：${d.filename || '—'} · 工作表：${d.sheet_name || '—'} · 创建于 ${fmtTime(d.created_at)}`;
  }

  function buildDatasetStats(d, actions) {
    const keyValues = d.key_values || [];
    const shownVals = keyValues.slice(0, 300);
    return h('div', null,
      d.stale_permissions > 0 ? h('div', { class: 'stale-banner' }, icon('alert', 16), h('span', { text: `有 ${fmtNum(d.stale_permissions)} 个已授权值在当前权限列中不存在（通常是编辑了单元格或修改了列名导致），这些授权目前匹配不到数据，请到「用户与授权」中检查并重新分配。` })) : null,
      h('div', { class: 'stats-toolbar' },
        h('button', { class: 'btn btn-sm btn-ghost', type: 'button', onClick: () => actions.changeKey() }, icon('key', 15), '更换权限列'),
        h('button', { class: 'btn btn-sm btn-ghost', type: 'button', onClick: () => actions.refresh() }, icon('refresh', 15), '刷新统计')
      ),
      h('div', { class: 'stat-grid' },
        statTile('数据行数', fmtNum(d.row_count), '权限工作表中的数据行'),
        statTile('字段数', fmtNum(d.column_count), '表格的列数'),
        statTile('权限列（主键）', d.key_column, `共 ${fmtNum(keyValues.length)} 个权限值`, true),
        statTile('已授权账号', fmtNum(d.authorized_users), '被分配了该表权限的账号数')
      ),
      h('div', { class: 'panel' },
        h('div', { class: 'panel-head' },
          h('div', null,
            h('h2', { class: 'panel-title' }, icon('key', 17), '权限值分布'),
            h('div', { class: 'panel-sub', text: `按「${d.key_column}」列汇总，共 ${fmtNum(keyValues.length)} 个值。账号被授权某个值后，只能预览和下载该值对应的数据行。` })
          )
        ),
        h('div', { class: 'panel-body' },
          keyValues.length
            ? h('div', { class: 'value-cloud' }, shownVals.map((v) => h('span', { class: 'value-pill' }, h('span', { text: truncate(v.label, 20), title: v.label }), h('b', { text: fmtNum(v.count) }))))
            : h('div', { class: 'hint', text: '当前权限列没有任何值' }),
          keyValues.length > shownVals.length ? h('div', { class: 'hint', style: { marginTop: '10px' }, text: `共 ${fmtNum(keyValues.length)} 个值，仅展示出现次数最多的 ${shownVals.length} 个。` }) : null
        )
      ),
      h('div', { class: 'panel' },
        h('div', { class: 'panel-head' },
          h('div', null, h('h2', { class: 'panel-title' }, icon('table', 17), `字段列表（${d.columns.length} 列）`), h('div', { class: 'panel-sub', text: '带「权限列」标记的列即为权限主键；列顺序与在线表格一致' }))
        ),
        h('div', { class: 'panel-body' },
          h('div', { class: 'table-wrap', style: { maxHeight: '300px' } },
            h('table', { class: 'tbl' },
              h('thead', null, h('tr', null, h('th', { style: { width: '64px' } }, '序号'), h('th', null, '列名'), h('th', { style: { width: '120px' } }, '说明'))),
              h('tbody', null, d.columns.map((c, i) => h('tr', null,
                h('td', { class: 'muted mono', text: String(i + 1) }),
                h('td', { text: c }),
                h('td', null, i === d.key_col ? h('span', { class: 'badge user', text: '权限列' }) : h('span', { class: 'muted', text: '—' }))
              )))
            )
          )
        )
      ),
      h('div', { class: 'panel' },
        h('div', { class: 'panel-head' },
          h('div', null, h('h2', { class: 'panel-title' }, icon('eye', 17), '数据预览'), h('div', { class: 'panel-sub', text: `仅展示前 ${d.preview_rows.length} 行（共 ${fmtNum(d.row_count)} 行）；成员登录后看到的内容会按权限过滤` }))
        ),
        h('div', { class: 'panel-body' },
          h('div', { class: 'table-wrap tall' },
            h('table', { class: 'tbl' },
              h('thead', null, h('tr', null, d.columns.map((c) => h('th', { text: c })))),
              h('tbody', null, d.preview_rows.map((r) => h('tr', null, r.map((cell) => h('td', { class: 'nowrap', text: cell === '' ? '—' : truncate(cell, 30), title: cell })))))
            )
          )
        )
      )
    );
  }

  function renderDatasetDetail(initial) {
    const id = initial.id;
    let detail = initial;
    const saveBtn = h('button', { class: 'btn btn-primary btn-sm', type: 'button' }, icon('check', 15), '保存');
    saveBtn.addEventListener('click', () => saveWorkbook(saveBtn));
    S.saveBtn = saveBtn;
    S.onWorkbookSaved = async () => { await refreshDetail(); };

    const keyText = h('span');
    const sheetText = h('span');
    const keyChip = h('span', { class: 'chip' }, icon('key', 13), keyText);
    const sheetChip = h('span', { class: 'chip gray' }, icon('table', 13), sheetText);
    const saveState = h('span', { class: 'editor-save-state' });
    S.saveStateEl = saveState;

    const tabEdit = h('button', { class: 'editor-tab active', type: 'button' }, icon('table', 15), '在线编辑');
    const tabStats = h('button', { class: 'editor-tab', type: 'button' }, icon('key', 15), '权限与统计');
    const tabbar = h('div', { class: 'editor-tabs' }, tabEdit, tabStats, keyChip, sheetChip, h('span', { class: 'grow' }), saveState);

    const host = h('div', { class: 'ls-host', id: 'luckysheet' });
    const mask = h('div', { class: 'ls-mask' }, spinner(), h('span', { text: '正在加载在线表格…' }));
    const panel = h('div', { class: 'ls-panel' }, host, mask);
    const editorPane = h('div', { class: 'editor-pane' }, panel);
    const statsPane = h('div', { class: 'editor-stats', style: { display: 'none' } });
    const statsActions = {
      refresh: () => { refreshDetail().catch((err) => toast(err.message, 'error')); },
      changeKey: () => openChangeKeyModal(detail, () => { refreshDetail().catch((err) => toast(err.message, 'error')); }),
    };

    function refreshChips() {
      keyText.textContent = `权限列：${detail.key_column}`;
      sheetText.textContent = `工作表：${detail.sheet_name}`;
    }
    async function refreshDetail() {
      const res = await api(`/api/admin/datasets/${id}`);
      detail = res.dataset;
      refreshChips();
      statsPane.replaceChildren(buildDatasetStats(detail, statsActions));
      const h1 = document.querySelector('.editor-shell .topbar h1');
      if (h1) h1.textContent = detail.name;
      const descEl = document.querySelector('.editor-shell .topbar .desc');
      if (descEl) descEl.textContent = editorTopbarDesc(detail);
    }
    refreshChips();
    statsPane.appendChild(buildDatasetStats(detail, statsActions));

    function setTab(tab) {
      tabEdit.classList.toggle('active', tab === 'edit');
      tabStats.classList.toggle('active', tab === 'stats');
      if (tab === 'edit') {
        editorPane.style.display = '';
        statsPane.style.display = 'none';
        requestAnimationFrame(() => {
          try { window.dispatchEvent(new Event('resize')); } catch (e) { /* ignore */ }
        });
      } else {
        editorPane.style.display = 'none';
        statsPane.style.display = '';
      }
    }
    tabEdit.addEventListener('click', () => setTab('edit'));
    tabStats.addEventListener('click', () => setTab('stats'));

    adminFrame({
      section: 'datasets',
      shellClass: 'editor-shell',
      title: detail.name,
      desc: editorTopbarDesc(detail),
      actions: [
        h('button', { class: 'btn btn-sm btn-ghost', type: 'button', onClick: () => guardedLeave(() => showDatasets()) }, icon('left', 15), '返回列表'),
        h('button', { class: 'btn btn-sm btn-ghost', type: 'button', onClick: () => adminExport(detail) }, icon('download', 15), '导出全表'),
        h('button', { class: 'btn btn-sm btn-ghost', type: 'button', onClick: () => openRenameDatasetModal(detail, () => refreshDetail().catch((err) => toast(err.message, 'error'))) }, icon('edit', 15), '重命名'),
        h('button', { class: 'btn btn-sm btn-danger', type: 'button', onClick: () => deleteDataset(detail) }, icon('trash', 15), '删除'),
        saveBtn,
      ],
      body: h('div', { class: 'editor-pane' }, tabbar, editorPane, statsPane),
    });

    updateSaveStateUI();

    async function initEditor() {
      try {
        await ensureLuckyLoaded();
        if (S.datasetId !== id) return;
        const res = await api(`/api/admin/datasets/${id}/workbook`);
        if (S.datasetId !== id) return;
        S.editorDatasetId = id;
        S.snapshot = res.snapshot;
        let finished = false;
        const finishReady = () => {
          if (finished) return;
          finished = true;
          if (S.datasetId !== id) return;
          S.editorReady = true;
          S.editorDirty = false;
          mask.remove();
          setupEditorTouch();
          updateSaveStateUI();
        };
        S.editorCreated = true;
        luckysheet.create({
          container: 'luckysheet',
          data: res.snapshot.sheets || [],
          lang: 'zh',
          title: detail.name,
          showinfobar: false,
          showtoolbar: true,
          showsheetbar: true,
          showstatisticBar: true,
          userInfo: false,
          myFolderUrl: '',
          allowEdit: true,
          enableAddRow: true,
          hook: {
            workbookCreateAfter: () => setTimeout(finishReady, 30),
            updated: () => { if (S.editorReady) markEditorDirty(); },
            cellUpdated: () => { if (S.editorReady) markEditorDirty(); },
          },
        });
        setTimeout(finishReady, 5000);
      } catch (err) {
        if (S.datasetId !== id) return;
        mask.replaceChildren(
          icon('alert', 26),
          h('div', { text: (err && err.message) || '在线表格加载失败' }),
          h('button', { class: 'btn btn-sm btn-outline', type: 'button', onClick: () => { mask.replaceChildren(spinner(), h('span', { text: '正在加载在线表格…' })); initEditor(); } }, '重试')
        );
      }
    }
    initEditor();
  }

  function adminExport(d) {
    toast('正在生成 Excel，请稍候…');
    triggerDownload(`/api/admin/datasets/${d.id}/download?format=xlsx`);
  }

  async function showDatasetDetail(id) {
    S.adminSection = 'datasets';
    S.datasetId = id;
    destroyLuckyEditor();
    document.title = '数据表详情 · 表格授权下载';
    adminFrame({
      section: 'datasets', title: '数据表详情', desc: '加载中…',
      actions: h('button', { class: 'btn btn-sm btn-ghost', type: 'button', onClick: () => showDatasets() }, icon('left', 15), '返回列表'),
      body: loadingPanel(),
    });
    let d;
    try {
      d = (await api(`/api/admin/datasets/${id}`)).dataset;
    } catch (err) {
      toast(err.message, 'error');
      if (S.datasetId === id) { S.datasetId = null; showDatasets(); }
      return;
    }
    if (S.datasetId !== id) return;
    renderDatasetDetail(d);
  }

  function statTile(k, v, sub, small) {
    return h('div', { class: 'stat' },
      h('div', { class: 'k', text: k }),
      h('div', { class: `v ${small ? 'small' : 'accent'}`, text: v }),
      sub ? h('div', { class: 'sub', text: sub }) : null
    );
  }

  function openRenameDatasetModal(d, onDone) {
    const errEl = h('div', { class: 'form-error', style: { display: 'none' } });
    const input = h('input', { class: 'input', type: 'text', value: d.name, maxlength: '80' });
    const saveBtn = h('button', { class: 'btn btn-primary', type: 'button' }, '保存');
    const m = openModal({
      title: '重命名数据表', size: 'sm', body: h('div', null, errEl, h('div', { class: 'field' }, h('label', { text: '数据表名称' }), input)),
      foot: [h('button', { class: 'btn btn-ghost', type: 'button', onClick: () => m.close() }, '取消'), saveBtn],
    });
    const submit = async () => {
      errEl.style.display = 'none';
      const name = input.value.trim();
      if (!name) { errEl.textContent = '请填写数据表名称'; errEl.style.display = ''; return; }
      busy(saveBtn, true, '保存中…');
      try {
        await api(`/api/admin/datasets/${d.id}`, { method: 'PATCH', json: { name } });
        toast('已重命名', 'success');
        m.close();
        if (onDone) onDone(); else showDatasetDetail(d.id);
      } catch (err) { busy(saveBtn, false); errEl.textContent = err.message; errEl.style.display = ''; }
    };
    saveBtn.addEventListener('click', submit);
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') submit(); });
  }

  function openChangeKeyModal(d, onDone) {
    const errEl = h('div', { class: 'form-error', style: { display: 'none' } });
    let chosen = d.key_col;
    const list = h('div', { class: 'col-pick-list', style: { maxHeight: '230px' } });
    const rebuild = () => {
      list.replaceChildren(...d.columns.map((c, i) => h('div', {
        class: `col-pick ${chosen === i ? 'sel' : ''}`, onClick: () => { chosen = i; rebuild(); },
      }, h('div', { class: 'cp-top' }, h('input', { type: 'radio', name: 'newkey', checked: chosen === i }), h('span', { text: c })),
      i === d.key_col ? h('div', { class: 'cp-meta', text: '当前权限列' }) : null)));
    };
    rebuild();
    const saveBtn = h('button', { class: 'btn btn-danger', type: 'button' }, '确认更换并清空授权');
    const m = openModal({
      title: '更换权限列', size: 'md',
      sub: '选择新的权限主键列',
      body: h('div', null,
        errEl,
        h('div', { class: 'hint', style: { background: 'var(--amber-soft)', color: '#8a5208', border: '1px solid #f3ddb6', borderRadius: '10px', padding: '10px 12px', marginBottom: '12px' } },
          '更换权限列后，该表现有的全部授权关系会被清空，每一位成员都需要按新列的值重新授权。'),
        list
      ),
      foot: [h('button', { class: 'btn btn-ghost', type: 'button', onClick: () => m.close() }, '取消'), saveBtn],
    });
    saveBtn.addEventListener('click', async () => {
      errEl.style.display = 'none';
      if (chosen === d.key_col) { m.close(); return; }
      busy(saveBtn, true, '更新中…');
      try {
        const res = await api(`/api/admin/datasets/${d.id}`, { method: 'PATCH', json: { key_col: chosen } });
        toast(res.perms_cleared > 0 ? `权限列已更换，已清空 ${res.perms_cleared} 条旧授权` : '权限列已更换', 'success');
        m.close();
        if (onDone) onDone(); else showDatasetDetail(d.id);
      } catch (err) { busy(saveBtn, false); errEl.textContent = err.message; errEl.style.display = ''; }
    });
  }

  // ============================================================
  // 管理端：用户与授权
  // ============================================================
  async function showUsers() {
    destroyLuckyEditor();
    S.adminSection = 'users';
    S.datasetId = null;
    document.title = '用户与授权 · 表格授权下载';
    adminFrame({
      section: 'users', title: '用户与授权', desc: '为每个账号分配数据表中权限列的具体值；成员只能看到并下载被授权的数据行',
      actions: h('button', { class: 'btn btn-primary', type: 'button', onClick: () => openUserModal(null) }, icon('plus', 17), '新建用户'),
      body: loadingPanel(),
    });
    let users, datasets;
    try {
      const [uRes, dRes] = await Promise.all([api('/api/admin/users'), api('/api/admin/datasets')]);
      users = uRes.users; datasets = dRes.datasets;
      S.users = users; S.datasets = datasets;
    } catch (err) {
      adminFrame({ section: 'users', title: '用户与授权', body: emptyState('alert', '加载失败', err.message) });
      return;
    }

    const createBtn = h('button', { class: 'btn btn-primary', type: 'button', onClick: () => openUserModal(null) }, icon('plus', 17), '新建用户');
    let body;
    if (!users.length) {
      body = emptyState('users', '还没有任何账号', '点击右上角「新建用户」创建账号，并为其分配数据表的授权值。');
    } else {
      body = h('div', { class: 'panel' },
        h('div', { class: 'panel-head' }, h('div', null, h('h2', { class: 'panel-title' }, icon('users', 17), `账号列表（${users.length}）`), h('div', { class: 'panel-sub', text: '管理员默认可查看与下载全部数据表；普通用户按所授权的值过滤' }))),
        h('div', { class: 'panel-body' },
          h('div', { class: 'table-wrap' },
            h('table', { class: 'tbl' },
              h('thead', null, h('tr', null, h('th', null, '用户'), h('th', null, '角色'), h('th', null, '授权范围'), h('th', null, '状态'), h('th', null, '创建时间'), h('th', { class: 'text-right' }, '操作'))),
              h('tbody', null, users.map((u) => renderUserRow(u)))
            )
          )
        )
      );
    }
    adminFrame({
      section: 'users', title: '用户与授权', desc: `共 ${users.length} 个账号 · 普通用户登录后只能看到自己被授权的数据行`,
      actions: createBtn, body,
    });
  }

  function renderUserRow(u) {
    const isSelf = S.user && S.user.id === u.id;
    let permsCell;
    if (u.role === 'admin') {
      permsCell = h('span', { class: 'chip gray' }, '全部数据（管理员）');
    } else if (!u.perms || !u.perms.length) {
      permsCell = h('span', { class: 'muted', text: '未授权' });
    } else {
      permsCell = h('div', { class: 'perm-summary' }, u.perms.map((p) => {
        const text = p.all ? `${p.dataset_name} · 全部数据` : `${p.dataset_name} · ${p.values.length} 个值`;
        const title = p.all ? '该表全部数据' : p.values.slice(0, 20).join('、') + (p.values.length > 20 ? ' 等' : '');
        return h('span', { class: 'chip', title }, truncate(text, 26));
      }));
    }
    return h('tr', null,
      h('td', null, h('div', { class: 'cell-user' }, h('div', { class: 'avatar', text: initialOf(u.display_name) }), h('div', null, h('div', { class: 'dn', text: u.display_name }), h('div', { class: 'un', text: '@' + u.username })))),
      h('td', null, h('span', { class: `badge ${u.role}`, text: u.role === 'admin' ? '管理员' : '普通用户' })),
      h('td', null, permsCell),
      h('td', null, h('span', { class: `badge ${u.disabled ? 'off' : 'on'}`, text: u.disabled ? '已停用' : '正常' })),
      h('td', { class: 'nowrap muted', text: fmtTime(u.created_at) }),
      h('td', null, h('div', { class: 'actions', style: { justifyContent: 'flex-end' } },
        h('button', { class: 'btn-link', type: 'button', onClick: () => openUserModal(u) }, '编辑'),
        h('button', { class: 'btn-link muted', type: 'button', onClick: () => openResetPasswordModal(u) }, '重置密码'),
        isSelf ? null : h('button', { class: 'btn-link muted', type: 'button', onClick: () => toggleUserDisabled(u) }, u.disabled ? '启用' : '停用'),
        isSelf ? null : h('button', { class: 'btn-link danger', type: 'button', onClick: () => deleteUser(u) }, '删除')
      ))
    );
  }

  async function toggleUserDisabled(u) {
    try {
      await api(`/api/admin/users/${u.id}`, { method: 'PATCH', json: { disabled: !u.disabled } });
      toast(u.disabled ? '账号已启用' : '账号已停用', 'success');
      showUsers();
    } catch (err) { toast(err.message, 'error'); }
  }

  async function deleteUser(u) {
    const ok = await confirmDialog({
      title: '删除账号', message: `确定删除账号「${u.display_name}（${u.username}）」吗？\n删除后该账号将无法登录，其授权关系一并移除，操作不可恢复。`, confirmText: '确认删除', danger: true,
    });
    if (!ok) return;
    try {
      await api(`/api/admin/users/${u.id}`, { method: 'DELETE' });
      toast('账号已删除', 'success');
      showUsers();
    } catch (err) { toast(err.message, 'error'); }
  }

  function openResetPasswordModal(u) {
    const errEl = h('div', { class: 'form-error', style: { display: 'none' } });
    const pw = h('input', { class: 'input', type: 'text', placeholder: '至少 6 位，可直接复制给成员', autocomplete: 'off' });
    const saveBtn = h('button', { class: 'btn btn-primary', type: 'button' }, '重置密码');
    const m = openModal({
      title: '重置密码', sub: `账号：${u.display_name}（${u.username}）`, size: 'sm',
      body: h('div', null, errEl, h('div', { class: 'field' }, h('label', { text: '新密码' }), pw, h('div', { class: 'hint', text: '重置后该账号所有已登录设备会被强制退出。' }))),
      foot: [h('button', { class: 'btn btn-ghost', type: 'button', onClick: () => m.close() }, '取消'), saveBtn],
    });
    saveBtn.addEventListener('click', async () => {
      errEl.style.display = 'none';
      if (pw.value.length < 6) { errEl.textContent = '密码至少需要 6 位'; errEl.style.display = ''; return; }
      busy(saveBtn, true, '保存中…');
      try {
        await api(`/api/admin/users/${u.id}`, { method: 'PATCH', json: { password: pw.value } });
        toast('密码已重置', 'success');
        m.close();
        showUsers();
      } catch (err) { busy(saveBtn, false); errEl.textContent = err.message; errEl.style.display = ''; }
    });
  }

  async function openUserModal(user) {
    const isEdit = !!user;
    document.title = '用户与授权 · 表格授权下载';
    // 数据表列表可能未加载
    let datasets = S.datasets;
    try {
      const dRes = await api('/api/admin/datasets');
      datasets = dRes.datasets;
      S.datasets = datasets;
    } catch (err) { toast(err.message, 'error'); return; }

    const errEl = h('div', { class: 'form-error', style: { display: 'none' } });
    const usernameInput = h('input', { class: 'input', type: 'text', value: isEdit ? user.username : '', placeholder: '2–32 位，登录用', autocomplete: 'off', disabled: isEdit });
    const displayInput = h('input', { class: 'input', type: 'text', value: isEdit ? user.display_name : '', placeholder: '例如：信息科 张工', autocomplete: 'off' });
    const passwordInput = h('input', { class: 'input', type: 'text', value: '', placeholder: '至少 6 位（建议用初始密码，登录后可自行修改）', autocomplete: 'new-password' });
    const roleSelect = h('select', { class: 'select' }, h('option', { value: 'user', text: '普通用户（按授权值查看数据）' }), h('option', { value: 'admin', text: '管理员（可管理数据表与账号）' }));
    roleSelect.value = isEdit ? user.role : 'user';

    // 权限状态：每个数据表一个 { all, selected:Set, values:[], total }
    const permState = new Map();
    for (const d of datasets) {
      const existing = isEdit ? (user.perms || []).find((p) => p.dataset_id === d.id) : null;
      permState.set(d.id, { all: !!(existing && existing.all), selected: new Set(existing ? existing.values : []), values: [], total: 0, keyCol: d.key_column, datasetName: d.name, loaded: false });
    }
    const permSection = h('div', null);
    const permTitle = h('div', { class: 'step-title' }, h('span', { class: 'step-num', text: '2' }), '数据授权');

    const saveBtn = h('button', { class: 'btn btn-primary', type: 'button' }, isEdit ? '保存修改' : '创建用户');
    const m = openModal({
      title: isEdit ? '编辑用户' : '新建用户',
      sub: isEdit ? `账号：${user.username}` : '填写登录信息，并为普通用户勾选可见的数据行范围',
      size: 'md',
      body: h('div', null,
        errEl,
        h('div', { class: 'row', style: { alignItems: 'flex-start', gap: '0 14px' } },
          h('div', { class: 'field', style: { flex: '1 1 190px' } }, h('label', { text: '用户名' }), usernameInput),
          h('div', { class: 'field', style: { flex: '1 1 190px' } }, h('label', { text: '显示名称' }), displayInput)
        ),
        h('div', { class: 'row', style: { alignItems: 'flex-start', gap: '0 14px' } },
          h('div', { class: 'field', style: { flex: '1 1 190px' } }, h('label', { text: '角色' }), roleSelect),
          isEdit ? null : h('div', { class: 'field', style: { flex: '1 1 190px' } }, h('label', { text: '初始密码' }), passwordInput)
        ),
        isEdit ? h('div', { class: 'hint', style: { marginTop: '-6px', marginBottom: '10px' }, text: '如需修改密码，请使用列表中的「重置密码」。' }) : null,
        permTitle,
        h('div', { class: 'hint', style: { marginBottom: '10px' }, text: '勾选「全部数据」表示不受该列限制；否则只能看到并下载勾选值对应的数据行。' }),
        permSection
      ),
      foot: [
        h('button', { class: 'btn btn-ghost', type: 'button', onClick: () => m.close() }, '取消'),
        saveBtn,
      ],
    });

    function refreshRoleUI() {
      const isUser = roleSelect.value === 'user';
      permTitle.style.display = isUser ? '' : 'none';
      permSection.style.display = isUser ? '' : 'none';
    }
    roleSelect.addEventListener('change', refreshRoleUI);
    refreshRoleUI();

    if (!datasets.length) {
      permSection.appendChild(h('div', { class: 'hint', style: { padding: '12px', background: '#f7f9fc', borderRadius: '10px' }, text: '还没有数据表。管理员可以在「数据表」中上传表格；管理员角色默认可查看全部数据，普通用户需要先有数据表才能授权。' }));
    }

    for (const d of datasets) {
      const pst = permState.get(d.id);
      const block = h('div', { class: 'perm-ds' });
      const allCheckbox = h('input', { type: 'checkbox' });
      allCheckbox.checked = pst.all;
      const bodyEl = h('div', { class: 'perm-ds-body' });
      const listEl = h('div', { class: 'perm-values' });
      const searchInput = h('input', { class: 'input', type: 'text', placeholder: `搜索「${d.key_column}」的值…` });
      const totalEl = h('span', { class: 'perm-total' });
      const metaEl = h('span', { class: 'hint' });

      function updateSummary() {
        totalEl.textContent = pst.all ? '全部数据' : `${pst.selected.size} 个值`;
        bodyEl.classList.toggle('off', pst.all);
        metaEl.textContent = pst.loaded ? `共 ${fmtNum(pst.total)} 个可选值` : '';
      }
      function renderList() {
        const q = searchInput.value.trim().toLowerCase();
        const vals = (pst.values || []).filter((v) => !q || v.label.toLowerCase().includes(q) || v.value.toLowerCase().includes(q));
        listEl.replaceChildren();
        if (!pst.loaded) { listEl.appendChild(h('div', { class: 'hint', text: '加载权限值…' })); return; }
        if (!vals.length) { listEl.appendChild(h('div', { class: 'hint', text: '没有匹配的值' })); return; }
        for (const v of vals) {
          const cb = h('input', { type: 'checkbox' });
          cb.checked = pst.selected.has(v.value);
          cb.addEventListener('change', () => {
            if (cb.checked) pst.selected.add(v.value); else pst.selected.delete(v.value);
            updateSummary();
          });
          listEl.appendChild(h('label', { class: 'val-item' }, cb, h('span', { class: 'vl-label', text: v.label, title: v.label }), h('span', { class: 'vl-count', text: fmtNum(v.count) })));
        }
      }
      allCheckbox.addEventListener('change', () => { pst.all = allCheckbox.checked; updateSummary(); });
      searchInput.addEventListener('input', renderList);
      bodyEl.appendChild(h('div', { class: 'perm-search' }, h('div', { class: 'search-box' }, icon('search', 15), searchInput)));
      bodyEl.appendChild(listEl);
      bodyEl.appendChild(h('div', { class: 'perm-foot' }, h('span', null, '已选：', totalEl), metaEl));
      block.append(
        h('div', { class: 'perm-ds-head' },
          h('span', { class: 'perm-ds-name', text: d.name }),
          h('span', { class: 'perm-ds-key', text: `权限列：${d.key_column}` }),
          h('label', { class: 'checkbox perm-ds-all' }, allCheckbox, h('span', { text: '全部数据' }))
        ),
        bodyEl
      );
      permSection.appendChild(block);
      renderList();
      updateSummary();

      // 加载该表的全部权限值
      api(`/api/admin/datasets/${d.id}/values?limit=2000`).then((res) => {
        pst.values = res.values || [];
        pst.total = res.total || 0;
        pst.loaded = true;
        renderList();
        updateSummary();
      }).catch((err) => {
        pst.loaded = true;
        listEl.replaceChildren(h('div', { class: 'hint', text: '加载失败：' + err.message }));
      });
    }

    saveBtn.addEventListener('click', async () => {
      errEl.style.display = 'none';
      const username = usernameInput.value.trim();
      const display_name = displayInput.value.trim();
      const role = roleSelect.value;
      const password = passwordInput.value;
      if (!isEdit) {
        if (username.length < 2) { errEl.textContent = '用户名至少 2 个字符'; errEl.style.display = ''; return; }
        if (password.length < 6) { errEl.textContent = '初始密码至少需要 6 位'; errEl.style.display = ''; return; }
      }
      const perms = [];
      if (role === 'user') {
        for (const d of datasets) {
          const pst = permState.get(d.id);
          if (pst.all) perms.push({ dataset_id: d.id, all: true });
          else if (pst.selected.size) perms.push({ dataset_id: d.id, values: Array.from(pst.selected) });
        }
      }
      busy(saveBtn, true, '保存中…');
      try {
        if (isEdit) {
          await api(`/api/admin/users/${user.id}`, { method: 'PATCH', json: { display_name, role, perms } });
          toast('用户信息已更新', 'success');
        } else {
          await api('/api/admin/users', { method: 'POST', json: { username, display_name, password, role, perms } });
          toast('用户已创建', 'success');
        }
        m.close();
        showUsers();
      } catch (err) {
        busy(saveBtn, false);
        errEl.textContent = err.message;
        errEl.style.display = '';
        errEl.scrollIntoView({ block: 'nearest' });
      }
    });
  }

  // ============================================================
  // 管理端：下载记录
  // ============================================================
  async function showDownloads() {
    destroyLuckyEditor();
    S.adminSection = 'downloads';
    S.datasetId = null;
    document.title = '下载记录 · 表格授权下载';
    adminFrame({
      section: 'downloads', title: '下载记录', desc: '记录每一次数据导出：谁、在什么时候、下载了哪张表的哪些数据',
      actions: h('button', { class: 'btn btn-ghost', type: 'button', onClick: () => showDownloads() }, icon('refresh', 16), '刷新'),
      body: loadingPanel(),
    });
    let list;
    try {
      const res = await api('/api/admin/downloads?limit=200');
      list = res.downloads;
    } catch (err) {
      adminFrame({ section: 'downloads', title: '下载记录', body: emptyState('alert', '加载失败', err.message) });
      return;
    }
    const makeBtn = () => h('button', { class: 'btn btn-ghost', type: 'button', onClick: () => showDownloads() }, icon('refresh', 16), '刷新');
    const body = list.length ? h('div', { class: 'panel' },
      h('div', { class: 'panel-head' }, h('div', null, h('h2', { class: 'panel-title' }, icon('download', 17), `最近 ${list.length} 条下载记录`), h('div', { class: 'panel-sub', text: '仅展示最近 200 条' }))),
      h('div', { class: 'panel-body' },
        h('div', { class: 'table-wrap tall' },
          h('table', { class: 'tbl' },
            h('thead', null, h('tr', null, h('th', null, '时间'), h('th', null, '账号'), h('th', null, '数据表'), h('th', null, '授权范围'), h('th', { class: 'num' }, '行数'), h('th', null, '格式'))),
            h('tbody', null, list.map((r) => h('tr', null,
              h('td', { class: 'nowrap muted', text: fmtTime(r.created_at) }),
              h('td', { class: 'nowrap', text: r.username }),
              h('td', { text: r.dataset_name }),
              h('td', { class: 'ellipsis', title: r.scope, text: r.scope }),
              h('td', { class: 'num', text: fmtNum(r.row_count) }),
              h('td', null, h('span', { class: 'chip gray', text: (r.format || '').toUpperCase() }))
            )))
          )
        )
      )
    ) : emptyState('download', '还没有下载记录', '当成员在门户中下载自己权限范围内的数据时，这里会记录下每一次导出。');
    adminFrame({ section: 'downloads', title: '下载记录', desc: `${list.length} 条记录 · 用于核对数据发放情况`, actions: makeBtn(), body });
  }

  // ============================================================
  // 管理端：操作日志（仅 admin 管理员可查看）
  // ============================================================
  function auditTone(action) {
    if (action === 'login_failed' || /_delete$/.test(action || '')) return 'danger';
    if (action === 'login' || action === 'setup' || action === 'dataset_create' || action === 'user_create') return 'teal';
    if (action === 'dataset_update' || action === 'dataset_save' || action === 'user_update' || action === 'password_change') return 'amber';
    return 'gray';
  }

  function auditRoleBadge(role) {
    if (role === 'admin') return h('span', { class: 'badge admin', text: '管理员' });
    if (role === 'user') return h('span', { class: 'badge user', text: '成员' });
    return h('span', { class: 'muted', text: '—' });
  }

  async function showAuditLogs() {
    destroyLuckyEditor();
    if (!S.user || S.user.role !== 'admin') {
      toast('只有管理员可以查看操作日志', 'error');
      return;
    }
    S.adminSection = 'audit';
    S.datasetId = null;
    document.title = '操作日志 · 表格授权下载';

    const state = { page: 1, pageSize: 50, action: '', q: '', seq: 0 };
    let actionSig = '';
    let composing = false;
    const searchInput = h('input', { class: 'input', type: 'text', maxlength: '80', placeholder: '搜索操作人、对象、详情或 IP…' });
    const actionSelect = h('select', { class: 'select audit-filter', 'aria-label': '按操作类型筛选' }, h('option', { value: '', text: '全部操作' }));
    const tableBox = h('div', { class: 'table-wrap tall audit-table-wrap', style: { minHeight: '220px' } });
    const pagerInfo = h('span', { class: 'p-info' });
    const prevBtn = h('button', { class: 'btn btn-sm btn-ghost', type: 'button', disabled: true }, icon('left', 15), '上一页');
    const nextBtn = h('button', { class: 'btn btn-sm btn-ghost', type: 'button', disabled: true }, '下一页', icon('right', 15));
    const refreshBtn = h('button', { class: 'btn btn-ghost', type: 'button' }, icon('refresh', 16), '刷新');
    const countEl = h('div', { class: 'panel-sub', text: '加载中…' });

    const panel = h('div', { class: 'panel' },
      h('div', { class: 'panel-head' },
        h('div', null, h('h2', { class: 'panel-title' }, icon('log', 17), '操作日志'), countEl)
      ),
      h('div', { class: 'panel-body' },
        h('div', { class: 'audit-toolbar' },
          h('div', { class: 'search-box' }, icon('search', 16), searchInput),
          actionSelect
        ),
        tableBox,
        h('div', { class: 'pager' }, pagerInfo, h('div', { class: 'p-btns' }, prevBtn, nextBtn))
      )
    );

    adminFrame({
      section: 'audit', title: '操作日志',
      desc: '记录登录、上传、编辑、授权、下载等关键操作 · 仅管理员可查看',
      actions: refreshBtn,
      body: panel,
    });

    function renderRows(data) {
      const rows = data.logs;
      if (!rows.length) {
        const msg = state.q || state.action ? '没有符合条件的操作日志' : '还没有操作日志';
        tableBox.replaceChildren(h('div', { class: 'loading', style: { minHeight: '220px' } }, h('span', { text: msg })));
        return;
      }
      const cols = ['时间', '操作人', '角色', '操作', '对象', '详情', 'IP'];
      tableBox.replaceChildren(h('table', { class: 'tbl audit-tbl' },
        h('thead', null, h('tr', null, cols.map((c) => h('th', { text: c })))),
        h('tbody', null, rows.map((r) => h('tr', null,
          h('td', { class: 'nowrap muted', text: fmtTime(r.created_at) }),
          h('td', { class: 'nowrap' },
            h('div', { class: 'audit-user' },
              h('div', { class: 'dn', text: r.display_name || r.username || '—' }),
              (r.display_name && r.username && r.display_name !== r.username) ? h('div', { class: 'un', text: r.username }) : null
            )
          ),
          h('td', { class: 'nowrap' }, auditRoleBadge(r.role)),
          h('td', { class: 'nowrap' }, h('span', { class: `chip ${auditTone(r.action)}`, text: r.action_label || r.action })),
          h('td', { class: 'ellipsis', title: r.target || '', text: r.target || '—' }),
          h('td', { class: 'audit-detail', text: r.detail || '—' }),
          h('td', { class: 'nowrap muted mono', text: r.ip || '—' })
        )))
      ));
    }

    function syncActionSelect(actions, totalAll) {
      const sig = totalAll + '|' + actions.map((a) => `${a.action}:${a.label}:${a.count}`).join(',');
      if (sig === actionSig) return;
      actionSig = sig;
      actionSelect.replaceChildren(
        h('option', { value: '', text: `全部操作（${fmtNum(totalAll)}）` }),
        ...actions.map((a) => h('option', { value: a.action, text: `${a.label}（${fmtNum(a.count)}）` }))
      );
      if (state.action && !actions.some((a) => a.action === state.action)) state.action = '';
      actionSelect.value = state.action;
    }

    async function load() {
      if (!tableBox.isConnected) return;
      const mySeq = ++state.seq;
      prevBtn.disabled = true;
      nextBtn.disabled = true;
      tableBox.replaceChildren(h('div', { class: 'loading', style: { minHeight: '220px' } }, spinner(), h('span', { text: '加载中…' })));
      try {
        const qs = new URLSearchParams({ page: String(state.page), page_size: String(state.pageSize) });
        if (state.action) qs.set('action', state.action);
        if (state.q) qs.set('q', state.q);
        const data = await api(`/api/admin/audit-logs?${qs.toString()}`);
        if (mySeq !== state.seq || !tableBox.isConnected) return;
        const pages = Math.max(1, Math.ceil(data.total / state.pageSize));
        if (state.page > pages) { state.page = pages; return load(); }
        state.page = data.page;
        renderRows(data);
        pagerInfo.textContent = `第 ${data.page} / ${pages} 页 · 共 ${fmtNum(data.total)} 条${state.q || state.action ? '（筛选结果）' : ''}`;
        prevBtn.disabled = data.page <= 1;
        nextBtn.disabled = data.page >= pages;
        const totalAll = data.actions.reduce((s, a) => s + a.count, 0);
        countEl.textContent = `共 ${fmtNum(totalAll)} 条操作记录 · 仅管理员可见`;
        syncActionSelect(data.actions, totalAll);
      } catch (err) {
        if (mySeq !== state.seq || !tableBox.isConnected) return;
        if (err.status === 401) return;
        prevBtn.disabled = state.page <= 1;
        nextBtn.disabled = true;
        tableBox.replaceChildren(h('div', { class: 'loading', style: { minHeight: '220px' } }, h('span', { text: err.message })));
      }
    }

    let timer = null;
    const applySearch = () => {
      if (!tableBox.isConnected) return;
      state.q = searchInput.value.trim().slice(0, 80);
      state.page = 1;
      load();
    };
    searchInput.addEventListener('compositionstart', () => { composing = true; });
    searchInput.addEventListener('compositionend', () => {
      composing = false;
      clearTimeout(timer);
      timer = setTimeout(applySearch, 320);
    });
    searchInput.addEventListener('input', () => {
      if (composing) return; // 中文输入法拼音阶段不触发查询
      clearTimeout(timer);
      timer = setTimeout(applySearch, 320);
    });
    actionSelect.addEventListener('change', () => { state.action = actionSelect.value; state.page = 1; load(); });
    prevBtn.addEventListener('click', () => { if (state.page > 1) { state.page--; load(); } });
    nextBtn.addEventListener('click', () => { if (!nextBtn.disabled) { state.page++; load(); } });
    refreshBtn.addEventListener('click', () => load());
    load();
  }

  // ============================================================
  // 普通用户门户
  // ============================================================
  async function showPortal() {
    destroyLuckyEditor();
    document.title = '我的数据 · 表格授权下载';
    root.replaceChildren(h('div', { class: 'loading' }, spinner(), h('span', { text: '加载中…' })));
    let data;
    try {
      data = await api('/api/portal/summary');
    } catch (err) {
      if (err.status === 401) return;
      root.replaceChildren(h('div', { class: 'loading' }, h('span', { text: err.message })));
      return;
    }
    S.user = data.user;
    const user = data.user;

    const top = h('header', { class: 'portal-top' },
      h('div', { class: 'brand' },
        h('div', { class: 'brand-mark', text: '权' }),
        h('div', null, h('div', { class: 'brand-name', text: '表格授权下载' }), h('div', { class: 'brand-sub', text: '数据下载门户' }))
      ),
      h('div', { class: 'portal-user' },
        h('div', { class: 'avatar', text: initialOf(user.display_name) }),
        h('div', null, h('div', { class: 'nm', text: user.display_name }), h('div', { class: 'rl', text: user.username })),
        h('button', { class: 'btn btn-sm btn-ghost', type: 'button', onClick: openChangePasswordModal }, icon('lock', 14), '修改密码'),
        h('button', { class: 'btn btn-sm btn-ghost', type: 'button', onClick: logout }, icon('logout', 14), '退出')
      )
    );

    const hero = h('div', { class: 'portal-hero' },
      h('h1', { text: `你好，${user.display_name}` }),
      h('p', { text: data.datasets.length ? '以下是你被授权下载的数据。每一份下载只包含与你授权值匹配的数据行。' : '你的账号暂未分配任何数据权限。' })
    );

    let content;
    if (!data.datasets.length) {
      content = emptyState('lock', '暂无可下载的数据', '请联系管理员，为你的账号分配数据表中权限列的具体值（例如你所在的部门）。', null);
    } else {
      content = h('div', { class: 'ds-grid' }, data.datasets.map((d) => renderPortalCard(d)));
    }

    root.replaceChildren(h('div', { style: { minHeight: '100vh', background: 'var(--bg)' } }, top, h('div', { class: 'portal-wrap' }, hero, content)));
  }

  function renderPortalCard(d) {
    const chips = [];
    if (d.all_data) {
      chips.push(h('span', { class: 'chip teal' }, icon('shield', 13), '全部数据'));
    } else {
      const shown = d.values.slice(0, 8);
      for (const v of shown) chips.push(h('span', { class: 'chip' }, h('span', { text: truncate(v.label, 16), title: v.label }), h('b', { text: fmtNum(v.count) })));
      if (d.values.length > shown.length) chips.push(h('span', { class: 'chip gray', title: d.values.slice(8).map((v) => v.label).join('、'), text: `+${d.values.length - shown.length}` }));
    }
    return h('div', { class: 'ds-card' },
      h('div', { class: 'ds-card-head' },
        h('div', { class: 'ds-icon' }, icon('table', 21)),
        h('div', { style: { minWidth: '0' } },
          h('div', { class: 'ds-card-title', text: d.name }),
          h('div', { class: 'ds-card-file', text: d.filename || `共 ${fmtNum(d.total_rows)} 行` })
        )
      ),
      h('div', { class: 'ds-meta' },
        h('div', { class: 'ds-meta-row' }, h('span', { class: 'k', text: '权限列' }), h('span', { class: 'v' }, h('span', { class: 'chip gray' }, icon('key', 13), d.key_column))),
        h('div', { class: 'ds-meta-row' }, h('span', { class: 'k', text: d.all_data ? '我的范围' : '授权值' }), h('span', { class: 'v' }, chips.length ? chips : h('span', { class: 'muted', text: '—' })))
      ),
      h('div', { class: 'ds-stat' },
        h('span', { class: 'num', text: fmtNum(d.matched_rows) }),
        h('span', { class: 'lbl', text: '条可下载' }),
        h('span', { class: 'of', text: `全表共 ${fmtNum(d.total_rows)} 条` })
      ),
      h('div', { class: 'ds-actions' },
        h('button', { class: 'btn btn-ghost btn-sm', type: 'button', onClick: () => openPreview(d) }, icon('eye', 15), '预览数据'),
        h('button', { class: 'btn btn-primary btn-sm', type: 'button', onClick: () => { toast('正在生成 Excel，请稍候…'); triggerDownload(`/api/portal/datasets/${d.id}/download?format=xlsx`); } }, icon('download', 15), '下载 Excel'),
        h('button', { class: 'btn btn-ghost btn-sm', type: 'button', onClick: () => { triggerDownload(`/api/portal/datasets/${d.id}/download?format=csv`); } }, icon('fileText', 15), '下载 CSV')
      )
    );
  }

  function openPreview(d) {
    const state = { page: 1, pageSize: 20, search: '', total: 0, allowed: d.matched_rows, loading: false, seq: 0 };
    const searchInput = h('input', { class: 'input', type: 'text', placeholder: '在你有权限的数据中搜索…' });
    const tableBox = h('div', { class: 'table-wrap tall', style: { minHeight: '180px' } });
    const pagerInfo = h('span', { class: 'p-info' });
    const prevBtn = h('button', { class: 'btn btn-sm btn-ghost', type: 'button' }, icon('left', 15), '上一页');
    const nextBtn = h('button', { class: 'btn btn-sm btn-ghost', type: 'button' }, '下一页', icon('right', 15));
    const scopeText = d.all_data ? '全部数据' : `授权值：${d.values.map((v) => truncate(v.label, 16)).join('、')}${d.values.length > 6 ? ' 等' : ''}`;

    const m = openModal({
      title: d.name, sub: `${scopeText} · 可下载 ${fmtNum(d.matched_rows)} 条 / 全表 ${fmtNum(d.total_rows)} 条`, size: 'xl',
      body: h('div', null,
        h('div', { class: 'preview-toolbar' },
          h('div', { class: 'search-box' }, icon('search', 16), searchInput),
          h('button', { class: 'btn btn-primary btn-sm', type: 'button', onClick: () => { toast('正在生成 Excel，请稍候…'); triggerDownload(`/api/portal/datasets/${d.id}/download?format=xlsx`); } }, icon('download', 15), '下载 Excel')
        ),
        tableBox,
        h('div', { class: 'pager' }, pagerInfo, h('div', { class: 'p-btns' }, prevBtn, nextBtn))
      ),
    });

    function renderLoading() {
      tableBox.replaceChildren(h('div', { class: 'loading', style: { minHeight: '180px' } }, spinner(), h('span', { text: '加载中…' })));
    }

    function renderTable(data) {
      const cols = data.columns;
      const rows = data.rows;
      const colsEl = h('tr', null, h('th', { style: { width: '56px' } }, '#'), cols.map((c) => h('th', { text: c })));
      const bodyEls = rows.length ? rows.map((r, i) => h('tr', null,
        h('td', { class: 'muted mono', text: String((state.page - 1) * state.pageSize + i + 1) }),
        r.map((cell) => h('td', { class: 'nowrap', text: cell === '' ? '—' : cell, title: cell }))
      )) : [h('tr', null, h('td', { colspan: String(cols.length + 1), style: { textAlign: 'center', padding: '30px', color: 'var(--muted)' }, text: state.search ? '没有找到匹配的数据' : '没有可显示的数据' }))];
      tableBox.replaceChildren(h('table', { class: 'tbl' }, h('thead', null, colsEl), h('tbody', null, bodyEls)));
      const pages = Math.max(1, Math.ceil(data.total / state.pageSize));
      pagerInfo.textContent = `第 ${state.page} / ${pages} 页 · 共 ${fmtNum(data.total)} 条${state.search ? '（搜索结果）' : ''} · 权限范围内共 ${fmtNum(data.allowed_total)} 条`;
      prevBtn.disabled = state.page <= 1;
      nextBtn.disabled = state.page >= pages;
    }

    async function load() {
      const mySeq = ++state.seq;
      renderLoading();
      try {
        const qs = new URLSearchParams({ page: String(state.page), page_size: String(state.pageSize) });
        if (state.search) qs.set('search', state.search);
        const data = await api(`/api/portal/datasets/${d.id}/rows?${qs.toString()}`);
        if (mySeq !== state.seq) return;
        state.total = data.total;
        renderTable(data);
      } catch (err) {
        if (mySeq !== state.seq) return;
        if (err.status === 401) { m.close(); return; }
        tableBox.replaceChildren(h('div', { class: 'loading', style: { minHeight: '180px' } }, h('span', { text: err.message })));
      }
    }

    let timer = null;
    searchInput.addEventListener('input', () => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        state.search = searchInput.value.trim();
        state.page = 1;
        load();
      }, 320);
    });
    prevBtn.addEventListener('click', () => { if (state.page > 1) { state.page--; load(); } });
    nextBtn.addEventListener('click', () => { state.page++; load(); });
    load();
  }

  // 全局：编辑器内 Ctrl/Cmd+S 保存；有未保存修改时关闭页面前提醒
  document.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && (e.key === 's' || e.key === 'S') && S.editorReady && S.datasetId) {
      e.preventDefault();
      e.stopPropagation();
      if (S.saveBtn) saveWorkbook(S.saveBtn);
    }
  }, true);
  window.addEventListener('beforeunload', (e) => {
    if (S.editorDirty) {
      e.preventDefault();
      e.returnValue = '';
    }
  });

  // 启动
  boot();
})();
