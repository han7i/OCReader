/* OCReader —— 前端逻辑 */
(function () {
  'use strict';

  var DEFAULTS = {
    mode: 'yin',          // yin | domain | none
    font: '',             // 正文字体家族名（空 = 用 Fonts/ 清单里的默认正文）
    fontSize: 22,         // 正文字号（px）
    fontWeight: 400,      // 正文字重：400 | 700
    lineHeight: 2.7,      // 正文行距倍数
    annFont: '',          // 标注字体家族名（空 = 用 Fonts/ 清单里的默认标注）
    annSize: 11,          // 标注字号（px）
    annWeight: 400,       // 标注字重：400 | 700
    theme: 'light',       // light | sepia | dark
    markMissing: true,
    sidebar: true,
    convert: true
  };

  var BODY_FS_MIN = 14, BODY_FS_MAX = 46;
  var ANN_FS_MIN = 8, ANN_FS_MAX = 28;
  var LH_MIN = 1.6, LH_MAX = 4.0, LH_STEP = 0.1;
  var WEIGHTS = [400, 700];
  var RENDER_MARGIN = 1000;      // 视口上下各预渲染多少像素
  var KIND_SCALE = { h1: 1.3, h2: 1.18, h3: 1.08 };
  // 旧版本设置里的字体代号 → 现在的家族名
  var LEGACY_FONTS = {
    zh: '', serif: 'SimSun', sans: 'Microsoft YaHei',
    ipa: '', zh2: ''
  };

  var state = {
    init: null,
    fonts: { builtin: [], system: [], defaults: {}, pending: false },
    index: null,            // {字: [[音, 諧聲域], ...]}
    charHtml: null,         // {yin: Map, domain: Map, none: Map} 逐字 HTML 缓存
    rtLen: new Map(),       // 当前模式下每个字的标注长度（用于高度估算）
    plain: new Map(),       // 非汉字的转义缓存
    miss: new Map(),        // 未收录字的 HTML 缓存
    book: null,
    chapter: -1,
    chapterTitle: '',
    blocks: [],
    tops: [],               // 每个块在 #reader 滚动坐标系里的顶部位置
    settings: loadSettings(),
    entryCache: new Map(),
    domainCache: new Map(),
    pendingFlash: -1,
    stick: null,
    anchor: null,
    popupChar: null
  };

  // ------------------------------------------------------------ 工具

  function $(sel, root) { return (root || document).querySelector(sel); }
  function $$(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }

  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function loadSettings() {
    var s;
    try {
      s = Object.assign({}, DEFAULTS, JSON.parse(localStorage.getItem('ocreader.settings') || '{}'));
    } catch (e) {
      s = Object.assign({}, DEFAULTS);
    }
    // 兼容旧版本：字体从「代号」改成「家族名」，字重从五档改成两档
    if (s.font in LEGACY_FONTS) s.font = LEGACY_FONTS[s.font];
    if (s.annFont in LEGACY_FONTS) s.annFont = LEGACY_FONTS[s.annFont];
    s.fontWeight = normWeight(s.fontWeight, 400);
    s.annWeight = normWeight(s.annWeight, 400);
    return s;
  }

  function saveSettings() {
    try { localStorage.setItem('ocreader.settings', JSON.stringify(state.settings)); } catch (e) {}
  }

  function loadProgress() {
    try { return JSON.parse(localStorage.getItem('ocreader.progress') || '{}'); } catch (e) { return {}; }
  }

  function saveProgress(blockIdx) {
    if (!state.book) return;
    var key = bookKey();
    var all = loadProgress();
    all[key] = { chapter: state.chapter, block: blockIdx || 0, t: Date.now() };
    try { localStorage.setItem('ocreader.progress', JSON.stringify(all)); } catch (e) {}
  }

  function bookKey() {
    return state.book ? state.book.source + '|' + state.book.total_chars : '';
  }

  function toast(msg, ms) {
    var t = $('#toast');
    t.textContent = msg;
    t.hidden = false;
    clearTimeout(toast._timer);
    toast._timer = setTimeout(function () { t.hidden = true; }, ms || 3200);
  }

  function api(url, opts) {
    return fetch(url, opts).then(function (r) {
      return r.text().then(function (txt) {
        var data = null;
        try { data = txt ? JSON.parse(txt) : null; } catch (e) {}
        if (!r.ok) throw new Error((data && data.error) || ('请求失败 ' + r.status));
        return data;
      });
    });
  }

  function fmtInt(n) { return String(n).replace(/\B(?=(\d{3})+(?!\d))/g, ','); }

  function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }

  /** 把字重收敛到可选档位（兼容旧设置里的字符串/非法值）。 */
  function normWeight(v, fallback) {
    var n = parseInt(v, 10);
    if (isNaN(n)) return fallback;
    var best = WEIGHTS[0];
    WEIGHTS.forEach(function (w) { if (Math.abs(w - n) < Math.abs(best - n)) best = w; });
    return best;
  }

  // 汉字判定：直接比码点，比正则快一个数量级
  function isHan(cp) {
    return cp === 0x3007 ||
      (cp >= 0x3400 && cp <= 0x4dbf) ||
      (cp >= 0x4e00 && cp <= 0x9fff) ||
      (cp >= 0xf900 && cp <= 0xfaff) ||
      (cp >= 0x20000 && cp <= 0x3ffff);
  }

  // ------------------------------------------------------------ 设置

  // ------------------------------------------------------------ 字体清单

  /** 某个角色（body / ann）当前可用的字体：内置（Fonts/）+ 系统。 */
  function fontOptions(kind) {
    var out = [], seen = {};
    state.fonts.builtin.forEach(function (f) {
      if (f.role !== kind && f.role !== 'both') return;
      if (seen[f.family]) return;
      seen[f.family] = 1;
      out.push({ value: f.family, label: f.label || f.family, group: '项目内置（Fonts/）', names: [f.family] });
    });
    state.fonts.system.forEach(function (f) {
      if (kind === 'body' ? !f.cjk : !(f.ipa || f.cjk)) return;
      if (seen[f.family]) return;
      seen[f.family] = 1;
      out.push({ value: f.family, label: f.family, group: '系统字体', names: f.names || [f.family] });
    });
    return out;
  }

  /** 当前选中的字体；没选或已不可用时用 Fonts/ 清单里的默认值。 */
  function chosenFont(kind) {
    var s = state.settings;
    var cur = kind === 'body' ? s.font : s.annFont;
    var opts = fontOptions(kind);
    var hit = opts.filter(function (o) { return o.value === cur; })[0];
    if (hit) return hit;
    var def = state.fonts.defaults[kind] || '';
    return opts.filter(function (o) { return o.value === def; })[0] || opts[0] || null;
  }

  /** 生成 CSS font-family 回退链：选中的字体 → 其余内置字体（缺字逐字兜底）→ 通用族。

      不把全部系统字体都串进来：浏览器对缺字本来就会走系统兜底，
      链太长反而让每个缺字都要逐个家族比对，拖慢排版。 */
  function fontStack(kind) {
    var names = [];
    var cur = chosenFont(kind);
    if (cur) (cur.names || [cur.value]).forEach(function (n) { if (names.indexOf(n) < 0) names.push(n); });
    state.fonts.builtin.forEach(function (f) {
      if (f.role !== kind && f.role !== 'both') return;
      if (names.indexOf(f.family) < 0) names.push(f.family);
    });
    if (kind === 'ann') names.push('DoulosSIL', 'Segoe UI');
    names.push(kind === 'body' ? 'SimSun' : 'Segoe UI');
    var uniq = [];
    names.forEach(function (n) { if (uniq.indexOf(n) < 0) uniq.push(n); });
    return uniq.map(function (n) { return '"' + n.replace(/"/g, '') + '"'; }).join(', ') +
      (kind === 'body' ? ', serif' : ', sans-serif');
  }

  function fillFontSelect(sel, kind) {
    if (!sel) return;
    var opts = fontOptions(kind);
    var cur = chosenFont(kind);
    sel.textContent = '';
    if (!opts.length) {
      var none = document.createElement('option');
      none.textContent = state.fonts.pending ? '正在扫描字体…' : '（没有可用字体）';
      none.value = '';
      sel.appendChild(none);
      return;
    }
    var groups = {};
    opts.forEach(function (o) {
      var g = groups[o.group] || (groups[o.group] = document.createElement('optgroup'));
      g.label = o.group;
      var op = document.createElement('option');
      op.value = o.value;
      op.textContent = o.label;
      g.appendChild(op);
    });
    Object.keys(groups).forEach(function (k) { sel.appendChild(groups[k]); });
    sel.value = cur ? cur.value : '';
  }

  function fillFontSelects() {
    fillFontSelect($('#sel-font'), 'body');
    fillFontSelect($('#sel-ann-font'), 'ann');
  }

  function applySettings() {
    var s = state.settings;
    var b = document.body;
    b.dataset.theme = s.theme;
    b.dataset.markMissing = s.markMissing ? '1' : '0';
    b.dataset.sidebar = s.sidebar ? '1' : '0';
    var root = document.documentElement.style;
    var fw = normWeight(s.fontWeight, 400), afw = normWeight(s.annWeight, 400);
    root.setProperty('--fs', s.fontSize + 'px');
    root.setProperty('--lh', String(s.lineHeight));
    root.setProperty('--fw', String(fw));
    root.setProperty('--fw-h', String(Math.max(700, fw)));   // 标题不小于正文
    root.setProperty('--ann-fs', s.annSize + 'px');
    root.setProperty('--ann-fw', String(afw));
    root.setProperty('--body-font', fontStack('body'));
    root.setProperty('--ann-font', fontStack('ann'));

    $$('#seg-mode button').forEach(function (btn) {
      btn.classList.toggle('on', btn.dataset.mode === s.mode);
    });
    $$('#seg-fw button').forEach(function (btn) {
      btn.classList.toggle('on', +btn.dataset.fw === fw);
    });
    $$('#seg-ann-fw button').forEach(function (btn) {
      btn.classList.toggle('on', +btn.dataset.annfw === afw);
    });
    var sf = $('#sel-font'), saf = $('#sel-ann-font');
    if (sf && sf.options.length) sf.value = (chosenFont('body') || {}).value || '';
    if (saf && saf.options.length) saf.value = (chosenFont('ann') || {}).value || '';
    $('#font-size-label').textContent = s.fontSize;
    $('#lh-label').textContent = s.lineHeight.toFixed(1);
    $('#ann-size-label').textContent = s.annSize;
    $('#chk-convert').checked = s.convert;
    $('#chk-convert2').checked = s.convert;
    $('#chk-missing').checked = s.markMissing;
  }

  /**
   * 改设置。opts.reannotate：重新标注已渲染的块（换标注内容时用）；
   * opts.relayout：字号/字体变化后重排（只需更新占位高度，不必重建 DOM）。
   */
  function setSetting(key, value, opts) {
    opts = opts || {};
    if (state.settings[key] === value) return;
    state.settings[key] = value;
    saveSettings();
    applySettings();
    if (key === 'mode') buildRtLen();
    if (opts.reannotate || opts.relayout) {
      if (state.book && state.blocks.length) relayout({ reannotate: !!opts.reannotate });
    }
    if (key === 'mode' || key === 'annFont' || key === 'annSize' || key === 'fontSize' ||
        key === 'font' || key === 'fontWeight' || key === 'annWeight') {
      renderPreview();
    }
  }

  // ------------------------------------------------------------ 标注渲染

  function makeCharHtml(ch, rec, mode) {
    var e = esc(ch);
    if (mode === 'none') return '<span class="c hit" data-c="' + e + '">' + e + '</span>';
    var key = mode === 'yin' ? 0 : 1;
    var vals = [], seen = {};
    for (var i = 0; i < rec.length; i++) {
      var v = rec[i][key] || '?';
      if (!seen[v]) { seen[v] = 1; vals.push(v); }
    }
    return '<ruby class="c hit' + (rec.length > 1 ? ' multi' : '') + '" data-c="' + e + '">' +
      e + '<rt>' + esc(vals.join(' / ')) + '</rt></ruby>';
  }

  /** 索引到手后一次性把每个字在三种模式下的 HTML 都算好，标注时只做查表 + 拼接。 */
  function buildCharCache() {
    var idx = state.index || {};
    var maps = { yin: new Map(), domain: new Map(), none: new Map() };
    ['yin', 'domain', 'none'].forEach(function (mode) {
      var m = maps[mode];
      for (var ch in idx) m.set(ch, makeCharHtml(ch, idx[ch], mode));
    });
    state.charHtml = maps;
    state.plain = new Map();
    state.miss = new Map();
    buildRtLen();
  }

  function buildRtLen() {
    var m = new Map();
    var mode = state.settings.mode;
    if (mode !== 'none' && state.index) {
      var key = mode === 'yin' ? 0 : 1;
      for (var ch in state.index) {
        var rec = state.index[ch], vals = [], seen = {};
        for (var i = 0; i < rec.length; i++) {
          var v = rec[i][key] || '?';
          if (!seen[v]) { seen[v] = 1; vals.push(v); }
        }
        m.set(ch, vals.join(' / ').length);
      }
    }
    state.rtLen = m;
  }

  function plainHtml(ch) {
    var h = state.plain.get(ch);
    if (h === undefined) {
      h = esc(ch);
      if (state.plain.size > 4000) state.plain.clear();
      state.plain.set(ch, h);
    }
    return h;
  }

  function missHtml(ch) {
    var h = state.miss.get(ch);
    if (h === undefined) {
      var e = esc(ch);
      h = '<span class="c miss" data-c="' + e + '">' + e + '</span>';
      if (state.miss.size > 4000) state.miss.clear();
      state.miss.set(ch, h);
    }
    return h;
  }

  function annotate(text) {
    if (!state.charHtml) return esc(text);
    var m = state.charHtml[state.settings.mode] || state.charHtml.none;
    var out = [];
    for (var i = 0, n = text.length; i < n;) {
      var cp = text.codePointAt(i);
      var len = cp > 0xFFFF ? 2 : 1;
      if (isHan(cp)) {
        var ch = text.substr(i, len);
        var h = m.get(ch);
        out.push(h === undefined ? missHtml(ch) : h);
      } else {
        out.push(plainHtml(text.substr(i, len)));
      }
      i += len;
    }
    return out.join('');
  }

  function lineHeightPx(kind) {
    var s = state.settings;
    var lh = Math.max(s.fontSize * s.lineHeight, (s.fontSize + s.annSize) * 1.34);
    return kind && kind !== 'p' ? lh * 0.82 : lh;
  }

  function contentWidth() {
    var w = $('#content').clientWidth;
    if (!w) w = ($('#reader').clientWidth || 900) - 88;
    return Math.max(320, w);
  }

  /** 估算一个块占的高度（含下边距）。标注比字宽时 ruby 会撑开字距，这里一并计入。 */
  function estimateHeight(text, width, kind) {
    var s = state.settings;
    var fs = s.fontSize * (KIND_SCALE[kind] || 1);
    var lh = lineHeightPx(kind);
    var annW = s.annSize * 0.52 * (normWeight(s.annWeight, 400) >= 600 ? 1.07 : 1);  // 粗标注略宽
    var rl = state.rtLen;
    var w = 0;
    for (var i = 0, n = text.length; i < n;) {
      var cp = text.codePointAt(i);
      var len = cp > 0xFFFF ? 2 : 1;
      if (isHan(cp)) {
        var L = rl.get(text.substr(i, len)) || 0;
        w += fs + (L ? Math.max(0, L * annW - fs) : 0);
      } else {
        w += cp > 0x2e80 ? fs : fs * 0.55;
      }
      i += len;
    }
    var lines = Math.max(1, Math.ceil(w / width));
    return Math.round(lines * lh + fs * 0.85);
  }

  // ------------------------------------------------------------ 虚拟滚动

  function blockEls() { return $('#blocks').children; }

  /** 一次性读出所有块的顶部位置（无写入穿插，只触发一次重排）。 */
  function refreshTops() {
    var els = blockEls();
    var n = els.length;
    var r = $('#reader');
    var base = r.getBoundingClientRect().top - r.scrollTop;
    var tops = state.tops;
    tops.length = n;
    var prev = 0;
    for (var i = 0; i < n; i++) {
      var el = els[i];
      if (el.style.display === 'none') { tops[i] = prev; continue; }
      prev = tops[i] = el.getBoundingClientRect().top - base;
    }
  }

  function firstIndexAt(y) {
    var tops = state.tops, n = tops.length, lo = 0, hi = n - 1, ans = n;
    while (lo <= hi) {
      var mid = (lo + hi) >> 1;
      if (tops[mid] >= y) { ans = mid; hi = mid - 1; } else lo = mid + 1;
    }
    return ans;
  }

  function currentBlockIndex() {
    var n = state.tops.length;
    if (!n) return 0;
    var y = $('#reader').scrollTop + 90;
    return clamp(firstIndexAt(y) - 1, 0, n - 1);
  }

  function scrollToIndex(i, offset) {
    var els = blockEls();
    var target = els[i];
    while (target && target.style.display === 'none') target = target.nextElementSibling;
    if (!target) return;
    var r = $('#reader');
    var delta = target.getBoundingClientRect().top - r.getBoundingClientRect().top - (offset == null ? 28 : offset);
    r.scrollTop += delta;
  }

  function renderBlock(el) {
    if (!el.classList.contains('ph')) return false;
    var i = +el.dataset.i;
    var b = state.blocks[i];
    if (!b) return false;
    el.innerHTML = annotate(b.t);
    el.classList.remove('ph');
    el.style.minHeight = '';
    if (el.dataset.keep) delete el.dataset.keep;
    if (state.pendingFlash === i) {
      el.classList.add('flash');
      state.pendingFlash = -1;
      setTimeout(function () { el.classList.remove('flash'); }, 2400);
    }
    return true;
  }

  /** 渲染视口附近（上下各 RENDER_MARGIN 像素）尚未渲染的块，返回渲染数量。 */
  function renderWindow() {
    var els = blockEls();
    var n = els.length;
    if (!n || !state.tops.length) return 0;
    var r = $('#reader');
    var top = r.scrollTop, vh = r.clientHeight || 800;
    var i = Math.max(0, firstIndexAt(top - RENDER_MARGIN) - 1);
    var done = 0;
    for (; i < n; i++) {
      if (state.tops[i] > top + vh + RENDER_MARGIN) break;
      if (els[i].classList.contains('ph') && renderBlock(els[i])) done++;
    }
    return done;
  }

  function captureAnchor() {
    var els = blockEls();
    if (!els.length) return null;
    var i = currentBlockIndex();
    var el = els[i];
    if (!el || el.style.display === 'none') return null;
    return { i: i, top: el.getBoundingClientRect().top };
  }

  /** 上方块渲染后高度会变，把当前块顶回原来的屏幕位置，避免画面跳动。 */
  function restoreAnchor(a) {
    if (!a) return;
    var el = blockEls()[a.i];
    if (!el) return;
    var d = el.getBoundingClientRect().top - a.top;
    if (Math.abs(d) > 0.5) $('#reader').scrollTop += d;
  }

  function applyStick() {
    var st = state.stick;
    if (!st) return;
    var el = blockEls()[st.i];
    if (!el) { state.stick = null; return; }
    if (el.classList.contains('ph')) renderBlock(el);
    refreshTops();
    if (st.i === 0) $('#reader').scrollTop = 0;
    else scrollToIndex(st.i, st.offset);
    st.tries++;
    if (st.tries >= 3 || !el.classList.contains('ph')) state.stick = null;
  }

  var pumpScheduled = false;
  function schedulePump() {
    if (pumpScheduled) return;
    pumpScheduled = true;
    requestAnimationFrame(function () {
      pumpScheduled = false;
      pump();
    });
  }

  function pump() {
    var a = captureAnchor();
    var n = renderWindow();
    if (n) { refreshTops(); restoreAnchor(a); }
    if (state.stick) applyStick();
    if (n) {
      // 新渲染的块可能露出更多待渲染块，再补一轮
      if (renderWindow()) { refreshTops(); restoreAnchor(a); }
    }
  }

  function buildBlocks() {
    var wrap = $('#blocks');
    wrap.textContent = '';
    var width = contentWidth();
    var frag = document.createDocumentFragment();
    var tops = [];
    var acc = 0;
    for (var i = 0; i < state.blocks.length; i++) {
      var b = state.blocks[i];
      var d = document.createElement('div');
      var dup = i === 0 && b.k !== 'p' && b.t === state.chapterTitle;
      d.className = 'blk ph ' + (b.k || 'p') + (dup ? ' dup' : '');
      d.dataset.i = i;
      if (dup) d.style.display = 'none';
      var h = estimateHeight(b.t, width, b.k);
      d.style.minHeight = h + 'px';
      tops.push(acc);
      acc += h;
      frag.appendChild(d);
    }
    wrap.appendChild(frag);
    state.tops = tops;      // 先用估算值，渲染后再换成实测值
    renderWindow();
    refreshTops();
    if (renderWindow()) refreshTops();
  }

  /**
   * 切换标注内容时重算已渲染的块。
   * 只重算视口附近的块；远处的块先退回占位（保留实测高度，版面不会跳），
   * 等滚动到附近时再由 renderWindow 重新标注 —— 切换耗时因此与视口大小成正比。
   */
  function reannotateRendered() {
    var els = blockEls();
    var n = els.length;
    var r = $('#reader');
    var top = r.scrollTop, vh = r.clientHeight || 800;
    var lo = top - RENDER_MARGIN, hi = top + vh + RENDER_MARGIN;
    var hs = new Array(n);
    for (var i = 0; i < n; i++) {           // 先一次性量高度，避免读写穿插反复重排
      hs[i] = els[i].classList.contains('ph') ? 0 : els[i].offsetHeight;
    }
    for (i = 0; i < n; i++) {
      var el = els[i];
      if (el.classList.contains('ph')) continue;
      var b = state.blocks[i];
      if (!b) continue;
      var t = state.tops[i];
      if (t >= lo && t <= hi) {
        el.innerHTML = annotate(b.t);
      } else {
        el.classList.add('ph');
        el.dataset.keep = '1';
        el.style.minHeight = hs[i] + 'px';
        el.textContent = '';
      }
    }
  }

  /** 只更新占位块的高度（字号/字体/标注模式变化后用，不重建 DOM）。 */
  function updatePlaceholders() {
    var els = blockEls();
    var width = contentWidth();
    for (var i = 0; i < els.length; i++) {
      var el = els[i];
      if (!el.classList.contains('ph')) continue;
      if (el.dataset.keep === '1') continue;   // 刚退回的块保留实测高度
      var b = state.blocks[i];
      if (!b) continue;
      el.style.minHeight = estimateHeight(b.t, width, b.k) + 'px';
    }
  }

  /** 排版变化后的统一处理：重标注 → 更新占位 → 实测位置 → 保持当前视口不动 → 补渲染。 */
  function relayout(opts) {
    opts = opts || {};
    var a = captureAnchor();
    if (opts.reannotate) reannotateRendered();
    updatePlaceholders();
    refreshTops();
    restoreAnchor(a);
    if (renderWindow()) { refreshTops(); restoreAnchor(a); }
    if (state.stick) applyStick();
  }

  function jumpToBlock(i, offset) {
    var els = blockEls();
    var el = els[i];
    if (!el) return;
    state.stick = { i: i, offset: offset == null ? 40 : offset, tries: 0 };
    if (i === 0) $('#reader').scrollTop = 0;
    else scrollToIndex(i, offset == null ? 40 : offset);
    renderBlock(el);
    applyStick();
    if (!el.classList.contains('ph')) {
      el.classList.add('flash');
      setTimeout(function () { el.classList.remove('flash'); }, 2400);
    } else {
      state.pendingFlash = i;
    }
  }

  // ------------------------------------------------------------ 书籍

  function loadBook(meta) {
    state.book = meta;
    document.title = meta.title + ' · OCReader';
    $('#welcome').hidden = true;
    $('#content').hidden = false;
    $('#book-title').textContent = meta.title;
    $('#search-panel').hidden = false;
    $('#toc-panel').hidden = false;
    $('#search-input').value = '';
    $('#search-results').textContent = '';
    $('#search-count').textContent = '';

    var conv = meta.converted ? '已转繁体' : (meta.convert_error ? '未转换（' + meta.convert_error + '）' : '未转换');
    var pct = (meta.coverage * 100).toFixed(1) + '%';
    $('#book-meta').innerHTML =
      '来源：' + esc(meta.source) + '（' + meta.kind + '）· ' + esc(conv) + '<br>' +
      '汉字 <b>' + fmtInt(meta.total_chars) + '</b> · 已标注 <b>' + fmtInt(meta.annotated_chars) +
      '</b>（<b>' + pct + '</b>）';

    var toc = $('#toc');
    var frag = document.createDocumentFragment();
    meta.toc.forEach(function (ent, i) {
      var a = document.createElement('a');
      a.textContent = ent.title;
      a.dataset.level = Math.min(3, ent.level || 0);
      a.dataset.chapter = ent.chapter;
      a.dataset.block = ent.block;
      a.dataset.ti = i;
      a.title = ent.title;
      frag.appendChild(a);
    });
    toc.textContent = '';
    toc.appendChild(frag);
    $('#toc-count').textContent = meta.toc.length + ' 条';

    var mp = $('#missing-panel');
    if (meta.missing_total > 0) {
      mp.hidden = false;
      $('#missing-count').textContent = meta.missing_total + ' 字';
      var chips = $('#missing-chips');
      chips.textContent = '';
      meta.missing.slice(0, 80).forEach(function (m) {
        var c = document.createElement('span');
        c.className = 'chip';
        c.dataset.c = m.c;
        c.innerHTML = esc(m.c) + '<small>' + m.n + '</small>';
        chips.appendChild(c);
      });
    } else {
      mp.hidden = true;
    }

    var prog = loadProgress()[bookKey()];
    var startChapter = prog && prog.chapter < meta.chapters.length ? prog.chapter : 0;
    var startBlock = prog ? prog.block : 0;
    loadChapter(startChapter, { block: startBlock > 0 ? startBlock : null });
  }

  function loadChapter(idx, opts) {
    opts = opts || {};
    if (!state.book) return Promise.resolve();
    var total = state.book.chapters.length;
    idx = clamp(idx, 0, total - 1);
    return api('/api/book/' + state.book.id + '/chapter/' + idx).then(function (data) {
      state.chapter = idx;
      state.blocks = data.blocks;
      state.chapterTitle = data.title || '';
      state.stick = null;
      state.pendingFlash = -1;
      $('#chapter-title').textContent = data.title || ('第 ' + (idx + 1) + ' 章');
      $('#chapter-pos').textContent = (idx + 1) + ' / ' + total;
      $('#btn-prev').disabled = idx === 0;
      $('#btn-next').disabled = idx === total - 1;
      $('#reader').scrollTop = 0;
      buildBlocks();
      highlightToc();
      if (opts.block != null) jumpToBlock(opts.block, 40);
      saveProgress(opts.block || 0);
    }).catch(function (e) {
      toast('加载章节失败：' + e.message);
    });
  }

  var lastToc = null;
  function highlightToc() {
    if (!state.book) return;
    var cur = state.blocks.length ? currentBlockIndex() : 0;
    var best = null;
    $$('#toc a').forEach(function (a) {
      var c = +a.dataset.chapter, b = +a.dataset.block;
      if (c < state.chapter) { best = a; return; }
      if (c === state.chapter && b <= cur) best = a;
    });
    if (!best) best = $('#toc a[data-chapter="' + state.chapter + '"]');
    if (best === lastToc) return;
    if (lastToc) lastToc.classList.remove('on');
    if (best) best.classList.add('on');
    lastToc = best;
    if (best) {
      var box = $('#toc').parentElement;
      var r = best.getBoundingClientRect(), pr = box.getBoundingClientRect();
      if (r.top < pr.top || r.bottom > pr.bottom) best.scrollIntoView({ block: 'nearest' });
    }
  }

  function uploadFile(file, convert) {
    var url = '/api/open?name=' + encodeURIComponent(file.name) + '&convert=' + (convert ? 1 : 0);
    return api(url, { method: 'POST', body: file });
  }

  function openSample(name, convert) {
    return api('/api/open?sample=' + encodeURIComponent(name) + '&convert=' + (convert ? 1 : 0), {
      method: 'POST'
    });
  }

  function handleOpen(promise) {
    toast('正在解析文件…', 60000);
    return promise.then(function (meta) {
      $('#toast').hidden = true;
      loadBook(meta);
      if (meta.convert_error) toast('简繁转换未执行：' + meta.convert_error, 5000);
    }).catch(function (e) {
      $('#toast').hidden = true;
      toast('打开失败：' + e.message, 5000);
    });
  }

  function openFiles(files) {
    if (!files || !files.length) return;
    handleOpen(uploadFile(files[0], state.settings.convert));
  }

  /** 独立窗口（pywebview）下用系统原生对话框选文件；普通浏览器下回落到 input[type=file]。 */
  function pickFile() {
    var bridge = window.pywebview && window.pywebview.api;
    if (!bridge || !bridge.pick_file) {
      $('#file-input').click();
      return;
    }
    Promise.resolve(bridge.pick_file()).then(function (path) {
      if (!path) return;
      handleOpen(api('/api/open?path=' + encodeURIComponent(path) +
        '&convert=' + (state.settings.convert ? 1 : 0), { method: 'POST' }));
    }).catch(function (e) {
      toast('无法打开文件选择框：' + e.message);
    });
  }

  // ------------------------------------------------------------ 浮动窗口

  function getEntry(ch) {
    if (state.entryCache.has(ch)) return Promise.resolve(state.entryCache.get(ch));
    return api('/api/pboc/entry?c=' + encodeURIComponent(ch)).then(function (d) {
      state.entryCache.set(ch, d.entries || []);
      return d.entries || [];
    });
  }

  function getDomain(name) {
    if (state.domainCache.has(name)) return Promise.resolve(state.domainCache.get(name));
    return api('/api/pboc/domain?name=' + encodeURIComponent(name)).then(function (d) {
      state.domainCache.set(name, d.chars || []);
      return d.chars || [];
    });
  }

  var KV_FIELDS = [
    ['拼音', '拼音'],
    ['推導音韻地位', '推导音韵地位'],
    ['推導中古音', '推导中古音'],
    ['推導普通話', '推导普通话']
  ];
  var STAT_FIELDS = [
    ['總出現次數', '总出现次数'],
    ['見西周', '见西周'],
    ['見詩經韻', '见诗经韵'],
    ['見戰國韻', '见战国韵'],
    ['少見詞出處', '少见词出处']
  ];

  function entryHtml(e, i, n) {
    var h = '<section class="entry">';
    h += '<div class="entry-head">';
    if (n > 1) h += '<span class="entry-idx">读音 ' + (i + 1) + ' / ' + n + '</span>';
    h += '<span class="badge yin" title="音">' + esc(e['音'] || '—') + '</span>';
    if (e['諧聲域']) {
      h += '<span class="badge dom" data-domain="' + esc(e['諧聲域']) + '" title="点击查看同谐声域的字">' +
        esc(e['諧聲域']) + '</span>';
    }
    h += '</div>';

    var rows = '';
    KV_FIELDS.forEach(function (f) {
      if (e[f[0]]) rows += '<dt>' + f[1] + '</dt><dd>' + esc(e[f[0]]) + '</dd>';
    });
    if (e['聲首']) {
      rows += '<dt>声首</dt><dd><span class="link-char" data-c="' + esc(e['聲首']) + '">' +
        esc(e['聲首']) + '</span></dd>';
    }
    if (e['注釋']) rows += '<dt>注释</dt><dd>' + esc(e['注釋']) + '</dd>';
    STAT_FIELDS.forEach(function (f) {
      var v = e[f[0]];
      if (v !== undefined && v !== null && v !== '') {
        rows += '<dt>' + f[1] + '</dt><dd>' + esc(v) + '</dd>';
      }
    });
    if (rows) h += '<dl class="kv">' + rows + '</dl>';

    var mean = e['釋義'];
    if (Array.isArray(mean)) {
      var note = mean[0], items = mean[1];
      h += '<div class="sec"><h4>释义</h4>';
      if (note) h += '<p class="note">' + esc(note) + '</p>';
      if (Array.isArray(items) && items.length) {
        h += '<ol>' + items.map(function (t) { return '<li>' + esc(t) + '</li>'; }).join('') + '</ol>';
      }
      h += '</div>';
    }
    var ety = e['en.wiktionary/Chinese/Etymology'];
    if (ety) h += '<div class="sec"><h4>Wiktionary · 词源</h4><pre>' + esc(ety) + '</pre></div>';
    var desc = e['en.wiktionary/Chinese/Descendants'];
    if (desc) h += '<div class="sec"><h4>Wiktionary · 后代语言</h4><pre>' + esc(desc) + '</pre></div>';

    h += '</section>';
    return h;
  }

  function showPopup(ch, anchor) {
    state.anchor = anchor || null;
    state.popupChar = ch;
    var p = $('#popup');
    $('#popup-char').textContent = ch;
    $('#popup-sub').textContent = '查询中…';
    $('#popup-body').innerHTML = '<div class="popup-empty">加载中…</div>';
    p.hidden = false;
    positionPopup(anchor);
    getEntry(ch).then(function (entries) {
      if (state.popupChar !== ch) return;
      if (!entries.length) {
        $('#popup-sub').textContent = '拟音表未收录';
        $('#popup-body').innerHTML = '<div class="popup-empty">「' + esc(ch) +
          '」不在拟音表中，未能标注上古音。</div>';
      } else {
        var n = entries.length;
        $('#popup-sub').textContent = n > 1 ? ('多音字 · 共 ' + n + ' 条读音') : '单音字 · 1 条读音';
        $('#popup-body').innerHTML = entries.map(function (e, i) { return entryHtml(e, i, n); }).join('');
        $('#popup-body').scrollTop = 0;
      }
      positionPopup(state.anchor);
    }).catch(function (err) {
      $('#popup-body').innerHTML = '<div class="popup-empty">查询失败：' + esc(err.message) + '</div>';
    });
  }

  function positionPopup(anchor) {
    var p = $('#popup');
    if (p.hidden) return;
    if (!anchor || !document.body.contains(anchor)) {
      var r = $('#reader').getBoundingClientRect();
      p.style.left = Math.max(8, r.left + 40) + 'px';
      p.style.top = Math.max(8, r.top + 40) + 'px';
      return;
    }
    var rect = anchor.getBoundingClientRect();
    if (rect.bottom < 0 || rect.top > window.innerHeight) { hidePopup(); return; }
    var pw = p.offsetWidth, ph = p.offsetHeight;
    var x = rect.left + rect.width / 2 - pw / 2;
    x = Math.max(8, Math.min(x, window.innerWidth - pw - 8));
    var y = rect.top - ph - 10;
    if (y < 8) y = rect.bottom + 10;
    if (y + ph > window.innerHeight - 8) y = Math.max(8, window.innerHeight - ph - 8);
    p.style.left = Math.round(x) + 'px';
    p.style.top = Math.round(y) + 'px';
  }

  function hidePopup() {
    $('#popup').hidden = true;
    state.anchor = null;
    state.popupChar = null;
  }

  function showDomain(name) {
    var body = $('#popup-body');
    getDomain(name).then(function (chars) {
      var old = $('.domain-sec', body);
      if (old) old.remove();
      var sec = document.createElement('div');
      sec.className = 'sec domain-sec';
      sec.innerHTML = '<h4>谐声域 ' + esc(name) + '（' + chars.length + ' 字）</h4>' +
        '<div class="chips">' + chars.map(function (c) {
          return '<span class="chip" data-c="' + esc(c) + '">' + esc(c) + '</span>';
        }).join('') + '</div>';
      body.appendChild(sec);
      sec.scrollIntoView({ block: 'nearest' });
      positionPopup(state.anchor);
    });
  }

  // ------------------------------------------------------------ 检索

  function runSearch(q) {
    var box = $('#search-results');
    box.textContent = '';
    if (!q || !state.book) { $('#search-count').textContent = ''; return; }
    api('/api/book/' + state.book.id + '/search?q=' + encodeURIComponent(q)).then(function (d) {
      $('#search-count').textContent = d.total ? (d.total + ' 处') : '无结果';
      box.textContent = '';
      var frag = document.createDocumentFragment();
      d.hits.forEach(function (h) {
        var div = document.createElement('div');
        div.className = 'hit';
        var chTitle = state.book.chapters[h.chapter] ? state.book.chapters[h.chapter].title : '';
        div.innerHTML = '<span class="loc">' + esc(chTitle) + '</span>' +
          esc(h.before) + '<em>' + esc(h.match) + '</em>' + esc(h.after);
        div.addEventListener('click', function () {
          if (h.chapter === state.chapter) jumpToBlock(h.block, 60);
          else loadChapter(h.chapter, { block: h.block });
        });
        frag.appendChild(div);
      });
      box.appendChild(frag);
    }).catch(function (e) { toast('检索失败：' + e.message); });
  }

  // ------------------------------------------------------------ 排版设置浮层

  function renderPreview() {
    var box = $('#ann-preview');
    if (!box) return;
    box.innerHTML = annotate('夫名可古');
  }

  function toggleSettings(force) {
    var pop = $('#settings');
    var show = force == null ? pop.hidden : force;
    pop.hidden = !show;
    if (show) renderPreview();
  }

  function stepBody(delta) {
    setSetting('fontSize', clamp(state.settings.fontSize + delta, BODY_FS_MIN, BODY_FS_MAX), { relayout: true });
  }

  function stepAnn(delta) {
    setSetting('annSize', clamp(state.settings.annSize + delta, ANN_FS_MIN, ANN_FS_MAX), { relayout: true });
  }

  function stepLh(delta) {
    var v = Math.round((state.settings.lineHeight + delta) * 10) / 10;
    setSetting('lineHeight', clamp(v, LH_MIN, LH_MAX), { relayout: true });
  }

  // ------------------------------------------------------------ 事件绑定

  function bindEvents() {
    var fileInput = $('#file-input');
    ['#btn-open', '#btn-open2', '#dropzone'].forEach(function (sel) {
      $(sel).addEventListener('click', function (e) {
        e.stopPropagation();
        pickFile();
      });
    });
    fileInput.addEventListener('change', function () {
      openFiles(fileInput.files);
      fileInput.value = '';
    });

    // 拖放
    var overlay = $('#drop-overlay'), depth = 0;
    window.addEventListener('dragenter', function (e) {
      if (e.dataTransfer && Array.prototype.indexOf.call(e.dataTransfer.types, 'Files') >= 0) {
        depth++; overlay.hidden = false;
      }
    });
    window.addEventListener('dragover', function (e) { e.preventDefault(); });
    window.addEventListener('dragleave', function () {
      depth = Math.max(0, depth - 1);
      if (!depth) overlay.hidden = true;
    });
    window.addEventListener('drop', function (e) {
      e.preventDefault();
      depth = 0; overlay.hidden = true;
      if (e.dataTransfer && e.dataTransfer.files.length) openFiles(e.dataTransfer.files);
    });

    // 转换开关（两处同步）
    ['#chk-convert', '#chk-convert2'].forEach(function (sel) {
      $(sel).addEventListener('change', function (e) {
        setSetting('convert', e.target.checked);
      });
    });

    // 标注模式
    $('#seg-mode').addEventListener('click', function (e) {
      var btn = e.target.closest('button');
      if (btn) setSetting('mode', btn.dataset.mode, { reannotate: true });
    });

    // 排版设置
    $('#btn-settings').addEventListener('click', function (e) {
      e.stopPropagation();
      toggleSettings();
    });
    $('#settings').addEventListener('click', function (e) { e.stopPropagation(); });
    document.addEventListener('mousedown', function (e) {
      if (!$('#settings').hidden && !e.target.closest('#settings') && !e.target.closest('#btn-settings')) {
        toggleSettings(false);
      }
    });

    $('#sel-font').addEventListener('change', function (e) {
      setSetting('font', e.target.value, { relayout: true });
    });
    $('#sel-ann-font').addEventListener('change', function (e) {
      setSetting('annFont', e.target.value, { relayout: true });
    });
    $('#seg-fw').addEventListener('click', function (e) {
      var btn = e.target.closest('button');
      if (btn) setSetting('fontWeight', normWeight(btn.dataset.fw, 400), { relayout: true });
    });
    $('#seg-ann-fw').addEventListener('click', function (e) {
      var btn = e.target.closest('button');
      if (btn) setSetting('annWeight', normWeight(btn.dataset.annfw, 400), { relayout: true });
    });
    $('#st-body').addEventListener('click', function (e) {
      var btn = e.target.closest('button');
      if (btn) stepBody(btn.dataset.act === 'inc' ? 1 : -1);
    });
    $('#st-ann').addEventListener('click', function (e) {
      var btn = e.target.closest('button');
      if (btn) stepAnn(btn.dataset.act === 'inc' ? 1 : -1);
    });
    $('#st-lh').addEventListener('click', function (e) {
      var btn = e.target.closest('button');
      if (btn) stepLh(btn.dataset.act === 'inc' ? LH_STEP : -LH_STEP);
    });
    $('#btn-ann-auto').addEventListener('click', function () {
      setSetting('annSize', clamp(Math.round(state.settings.fontSize / 2), ANN_FS_MIN, ANN_FS_MAX),
        { relayout: true });
    });
    $('#chk-missing').addEventListener('change', function (e) {
      setSetting('markMissing', e.target.checked);
    });

    var themes = ['light', 'sepia', 'dark'];
    $('#btn-theme').addEventListener('click', function () {
      var i = themes.indexOf(state.settings.theme);
      setSetting('theme', themes[(i + 1) % themes.length]);
      toast('主题：' + { light: '浅色', sepia: '护眼', dark: '深色' }[state.settings.theme], 1200);
    });

    $('#btn-sidebar').addEventListener('click', function () {
      setSetting('sidebar', !state.settings.sidebar);
      if (state.book && state.blocks.length) {
        setTimeout(function () { relayout(); }, 60);
      }
    });

    // 目录 / 侧栏点击
    $('#sidebar').addEventListener('click', function (e) {
      var a = e.target.closest('#toc a');
      if (a) {
        var c = +a.dataset.chapter, b = +a.dataset.block;
        if (c === state.chapter) jumpToBlock(b, 40);
        else loadChapter(c, { block: b });
        return;
      }
      var chip = e.target.closest('.chip[data-c]');
      if (chip) { showPopup(chip.dataset.c, chip); return; }
      var sample = e.target.closest('.sample');
      if (sample) { handleOpen(openSample(sample.dataset.name, state.settings.convert)); }
    });

    // 阅读区点击 -> 浮动窗口
    $('#reader').addEventListener('click', function (e) {
      var c = e.target.closest('.c');
      if (c && c.dataset.c) {
        showPopup(c.dataset.c, c);
        return;
      }
      var sample = e.target.closest('.sample');
      if (sample) handleOpen(openSample(sample.dataset.name, state.settings.convert));
    });

    $('#btn-prev').addEventListener('click', function () { loadChapter(state.chapter - 1); });
    $('#btn-next').addEventListener('click', function () { loadChapter(state.chapter + 1); });

    // 浮动窗口内部交互
    $('#popup-body').addEventListener('click', function (e) {
      var dom = e.target.closest('[data-domain]');
      if (dom) { showDomain(dom.dataset.domain); return; }
      var link = e.target.closest('[data-c]');
      if (link) { showPopup(link.dataset.c, state.anchor); }
    });
    $('#popup-close').addEventListener('click', hidePopup);
    document.addEventListener('mousedown', function (e) {
      if ($('#popup').hidden) return;
      if (e.target.closest('#popup')) return;
      if (e.target.closest('.c') || e.target.closest('.chip')) return;
      hidePopup();
    });

    // 浮动窗口拖动
    var drag = null;
    $('#popup-head').addEventListener('mousedown', function (e) {
      if (e.target.closest('.popup-close')) return;
      var p = $('#popup');
      drag = { x: e.clientX - p.offsetLeft, y: e.clientY - p.offsetTop };
      e.preventDefault();
    });
    window.addEventListener('mousemove', function (e) {
      if (!drag) return;
      var p = $('#popup');
      p.style.left = Math.max(0, Math.min(window.innerWidth - p.offsetWidth, e.clientX - drag.x)) + 'px';
      p.style.top = Math.max(0, Math.min(window.innerHeight - 40, e.clientY - drag.y)) + 'px';
    });
    window.addEventListener('mouseup', function () { drag = null; });

    // 滚动：按帧补渲染 + 浮动窗口跟随；停止后记录进度与目录高亮
    var scrollTimer = null;
    $('#reader').addEventListener('scroll', function () {
      if (!$('#popup').hidden && state.anchor) positionPopup(state.anchor);
      schedulePump();
      clearTimeout(scrollTimer);
      scrollTimer = setTimeout(function () {
        if (state.book && state.blocks.length) {
          saveProgress(currentBlockIndex());
          highlightToc();
        }
      }, 400);
    }, { passive: true });

    // 检索
    var searchTimer = null;
    $('#search-input').addEventListener('input', function (e) {
      clearTimeout(searchTimer);
      var v = e.target.value.trim();
      searchTimer = setTimeout(function () { runSearch(v); }, 300);
    });

    // 键盘
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') { hidePopup(); toggleSettings(false); }
    });

    // 窗口尺寸变化：只需重算占位高度，不必重建
    var resizeTimer = null;
    window.addEventListener('resize', function () {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(function () {
        if (state.book && state.blocks.length) relayout();
      }, 250);
    });
  }

  // ------------------------------------------------------------ 启动

  function renderWelcome(info) {
    var p = info.pboc, c = info.converter;
    var html = '拟音表：<b>' + esc(p.file) + '</b> · 收字 <b>' + fmtInt(p.chars) + '</b> · 读音 <b>' +
      fmtInt(p.entries) + '</b> · 多音字 <b>' + fmtInt(p.multi_reading_chars) + '</b> · 谐声域 <b>' +
      fmtInt(p.domains) + '</b>';
    if (!c.available) {
      html += '<br><span class="warn">简繁转换不可用：' + esc(c.error || '未知原因') + '</span>';
    }
    $('#welcome-info').innerHTML = html;

    var box = $('#welcome-samples');
    box.textContent = '';
    var side = $('#samples');
    side.textContent = '';
    (info.samples || []).forEach(function (s) {
      var b = document.createElement('button');
      b.className = 'btn sample';
      b.dataset.name = s.name;
      b.innerHTML = esc(s.name) + ' <small>(' + Math.max(1, Math.round(s.size / 1024)) + ' KB)</small>';
      box.appendChild(b);
      side.appendChild(b.cloneNode(true));
    });
    side.hidden = !(info.samples && info.samples.length);
    $('#btn-samples').hidden = !(info.samples && info.samples.length);
    $('#btn-samples').addEventListener('click', function () {
      side.hidden = !side.hidden;
    });
  }

  function loadFonts(again) {
    return api('/api/fonts').then(function (info) {
      state.fonts.builtin = info.builtin || [];
      state.fonts.system = info.system || [];
      state.fonts.defaults = info.defaults || {};
      state.fonts.pending = !!info.system_pending;
      fillFontSelects();
      applySettings();
      if (state.fonts.pending && !again) {
        // 系统字体首次扫描要几秒，稍后自动补一次
        setTimeout(function () { loadFonts(true); }, 1500);
      } else if (state.book && state.blocks.length) {
        relayout({ reannotate: false });
      }
    }).catch(function (e) {
      console.warn('字体清单加载失败', e);
    });
  }

  function init() {
    applySettings();
    bindEvents();
    api('/api/init').then(function (info) {
      state.init = info;
      renderWelcome(info);
      return api('/api/pboc/index');
    }).then(function (index) {
      state.index = index;
      buildCharCache();
      renderPreview();
      if (state.init.initial_book) loadBook(state.init.initial_book);
      return loadFonts(false);
    }).catch(function (e) {
      toast('初始化失败：' + e.message, 8000);
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }

  // 独立窗口（pywebview）下通知外壳「页面已就绪」，并标记可用的原生能力
  window.addEventListener('pywebviewready', function () {
    var bridge = window.pywebview && window.pywebview.api;
    if (bridge && bridge.ready) {
      try { bridge.ready(); } catch (e) {}
    }
  });

  // 以「应用窗口」方式启动时（URL 带 app=1），窗口关闭要通知服务端退出。
  // 注意：Edge/Chrome 的启动器进程会立刻退出，不能靠它判断窗口是否关闭。
  if (/[?&]app=1(&|$)/.test(location.search)) {
    var bye = function () {
      try {
        if (navigator.sendBeacon) navigator.sendBeacon('/api/bye');
        else fetch('/api/bye', { method: 'POST', keepalive: true });
      } catch (e) {}
    };
    window.addEventListener('pagehide', bye);
    window.addEventListener('beforeunload', bye);

    // 心跳：服务端据此判断窗口是否还活着（并区分「刷新」和「真关闭」）
    var ping = function () {
      try { fetch('/api/ping', { cache: 'no-store' }); } catch (e) {}
    };
    ping();
    setInterval(ping, 2000);
    document.addEventListener('visibilitychange', ping);
  }
})();
