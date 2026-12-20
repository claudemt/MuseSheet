(function (global) {
  'use strict';

  var VERSION = '1.0.0';
  var STATUS_LABELS = {
    proposed: '待确认', applying: '写回中', applied: '已应用',
    discarded: '已丢弃', failed: '待确认', undone: '已撤销'
  };
  var MENTION_SVG = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/></svg>';
  var ICONS = {
    sparkles: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12 2.6l1.9 5.3 5.3 1.9-5.3 1.9L12 17l-1.9-5.3-5.3-1.9 5.3-1.9L12 2.6z"/><path d="M18.7 14.2l.8 2.3 2.3.8-2.3.8-.8 2.3-.8-2.3-2.3-.8 2.3-.8.8-2.3z" opacity=".7"/></svg>',
    plus: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>',
    history: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v5l3.2 2"/></svg>',
    settings: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12.2 2h-.4a2 2 0 0 0-2 2v.2a2 2 0 0 1-1 1.7l-.4.3a2 2 0 0 1-2 0l-.2-.1a2 2 0 0 0-2.7.7l-.2.4a2 2 0 0 0 .7 2.7l.2.1a2 2 0 0 1 1 1.7v.6a2 2 0 0 1-1 1.7l-.2.1a2 2 0 0 0-.7 2.7l.2.4a2 2 0 0 0 2.7.7l.2-.1a2 2 0 0 1 2 0l.4.3a2 2 0 0 1 1 1.7v.2a2 2 0 0 0 2 2h.4a2 2 0 0 0 2-2v-.2a2 2 0 0 1 1-1.7l.4-.3a2 2 0 0 1 2 0l.2.1a2 2 0 0 0 2.7-.7l.2-.4a2 2 0 0 0-.7-2.7l-.2-.1a2 2 0 0 1-1-1.7v-.6a2 2 0 0 1 1-1.7l.2-.1a2 2 0 0 0 .7-2.7l-.2-.4a2 2 0 0 0-2.7-.7l-.2.1a2 2 0 0 1-2 0l-.4-.3a2 2 0 0 1-1-1.7V4a2 2 0 0 0-2-2Z"/><circle cx="12" cy="12" r="3"/></svg>',
    minus: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M5 12h14"/></svg>',
    send: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 19V5"/><path d="m5 12 7-7 7 7"/></svg>',
    stop: '<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="7" y="7" width="10" height="10" rx="2" fill="currentColor"/></svg>',
    pencil: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>',
    trash: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h18"/><path d="M8 6V4h8v2"/><path d="M19 6l-1 14H6L5 6"/></svg>',
    close: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>',
    message: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H8l-4 4V5a2 2 0 0 1 2-2h13a2 2 0 0 1 2 2Z"/></svg>',
    arrow: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12h14"/><path d="m13 6 6 6-6 6"/></svg>',
    undo: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 14 4 9l5-5"/><path d="M4 9h10a6 6 0 0 1 0 12h-4"/></svg>'
  };

  function iconNode(name, cls) {
    return h('span', { class: 'sa-icon' + (cls ? ' ' + cls : ''), 'aria-hidden': 'true', html: ICONS[name] || '' });
  }

  function compactMentions(src) {
    return String(src == null ? '' : src).replace(/(^|\s)@([^\s<>"']+)(\s+@\2(?=\s|$))+/g, '$1@$2');
  }

  function escapeHtml(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }

  function sleep(ms) { return new Promise(function (resolve) { setTimeout(resolve, ms); }); }

  function h(tag, attrs) {
    var node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (key) {
        var value = attrs[key];
        if (value == null || value === false) return;
        if (key === 'class') node.className = value;
        else if (key === 'text') node.textContent = value;
        else if (key === 'html') node.innerHTML = value;
        else if (key === 'style' && typeof value === 'object') Object.assign(node.style, value);
        else if (key.slice(0, 2) === 'on' && typeof value === 'function') node.addEventListener(key.slice(2).toLowerCase(), value);
        else if (key === 'dataset' && typeof value === 'object') Object.assign(node.dataset, value);
        else if (value === true) node.setAttribute(key, '');
        else node.setAttribute(key, value);
      });
    }
    for (var i = 2; i < arguments.length; i++) {
      var child = arguments[i];
      if (child == null || child === false) continue;
      if (Array.isArray(child)) child.forEach(function (c) { if (c != null && c !== false) node.appendChild(typeof c === 'string' ? document.createTextNode(c) : c); });
      else node.appendChild(typeof child === 'string' ? document.createTextNode(child) : child);
    }
    return node;
  }

  function inlineMathHtml(tex, display) {
    var trimmed = String(tex == null ? '' : tex).replace(/^\s+|\s+$/g, '');
    if (!trimmed) return '';
    var open = display ? '\\[' : '\\(';
    var close = display ? '\\]' : '\\)';
    return '<span class="sa-math' + (display ? ' sa-math-display' : '') + '">' + open + escapeHtml(trimmed) + close + '</span>';
  }

  function displayMathHtml(tex) {
    var trimmed = String(tex == null ? '' : tex).replace(/^\s+|\s+$/g, '');
    if (!trimmed) return '';
    return '<div class="sa-math sa-math-block">\\[' + escapeHtml(trimmed) + '\\]</div>';
  }

  function protectInline(raw) {
    var parts = [];
    function stash(html) {
      parts.push(html);
      return '\u0001' + (parts.length - 1) + '\u0001';
    }
    var out = '';
    var i = 0;
    var n = raw.length;
    while (i < n) {
      var ch = raw.charAt(i);
      if (ch === '`') {
        var tickStart = i;
        while (i < n && raw.charAt(i) === '`') i++;
        var ticks = i - tickStart;
        var fence = new Array(ticks + 1).join('`');
        var close = raw.indexOf(fence, i);
        if (close >= 0) {
          var code = raw.slice(i, close);
          if (code.length > 1 && code.charAt(0) === ' ' && code.charAt(code.length - 1) === ' ') {
            code = code.slice(1, -1);
          }
          out += stash('<code>' + escapeHtml(code) + '</code>');
          i = close + ticks;
        } else {
          out += raw.slice(tickStart, i);
        }
        continue;
      }
      if (ch === '\\' && raw.charAt(i + 1) === '(') {
        var endInline = raw.indexOf('\\)', i + 2);
        if (endInline >= 0) {
          var inlineTex = raw.slice(i + 2, endInline);
          if (inlineTex.trim()) {
            out += stash(inlineMathHtml(inlineTex, false));
            i = endInline + 2;
            continue;
          }
        }
      }
      if (ch === '\\' && raw.charAt(i + 1) === '[') {
        var endDisplay = raw.indexOf('\\]', i + 2);
        if (endDisplay >= 0) {
          var displayTex = raw.slice(i + 2, endDisplay);
          if (displayTex.trim()) {
            out += stash(inlineMathHtml(displayTex, true));
            i = endDisplay + 2;
            continue;
          }
        }
      }
      if (ch === '$' && raw.charAt(i + 1) === '$') {
        var endDollar = raw.indexOf('$$', i + 2);
        if (endDollar >= 0) {
          var dollarTex = raw.slice(i + 2, endDollar);
          if (dollarTex.trim()) {
            out += stash(inlineMathHtml(dollarTex, true));
            i = endDollar + 2;
            continue;
          }
        }
      }
      out += ch;
      i++;
    }
    return { text: out, parts: parts };
  }

  function mdToHtml(src, opts) {
    var text = String(src == null ? '' : src).replace(/\r\n/g, '\n');
    var blocks = [];
    function stashBlock(html) {
      blocks.push(html);
      return '\u0000BLOCK' + (blocks.length - 1) + '\u0000';
    }
    text = text.replace(/```([^\n`]*)\n([\s\S]*?)```/g, function (_m, _lang, code) {
      return stashBlock('<pre><code>' + escapeHtml(code.replace(/\n$/, '')) + '</code></pre>');
    });
    text = text.replace(/(^|\n)[ \t]*\$\$([\s\S]*?)\$\$[ \t]*(?=\n|$)/g, function (_m, lead, tex) {
      return lead + stashBlock(displayMathHtml(tex));
    });
    text = text.replace(/(^|\n)[ \t]*\\\[([\s\S]*?)\\\][ \t]*(?=\n|$)/g, function (_m, lead, tex) {
      return lead + stashBlock(displayMathHtml(tex));
    });
    var lines = text.split('\n');
    var out = [];
    var listType = null;
    var para = [];
    function flushPara() {
      if (para.length) {
        out.push('<p>' + para.map(inline).join('<br>') + '</p>');
        para = [];
      }
    }
    function flushList() {
      if (listType) { out.push('</' + listType + '>'); listType = null; }
    }
    function inline(s) {
      var protectedValue = protectInline(String(s == null ? '' : s));
      var value = escapeHtml(protectedValue.text);
      var parts = protectedValue.parts;
      if (opts && opts.mentions) {
        value = value.replace(/(^|\s)@([^\s<>"']+)/g, function (match, lead, raw) {
          var token = raw;
          var trail = '';
          var trailMatch = token.match(/[.,;:!?，。；：！？)）\]】}]+$/);
          if (trailMatch) { trail = trailMatch[0]; token = token.slice(0, -trail.length); }
          if (!token) return match;
          var clean = token.replace(/\\/g, '/').replace(/\/+$/, '');
          var base = clean.split('/').filter(Boolean).pop() || clean;
          return lead + '<span class="sa-mention-chip" title="' + token + '">' + MENTION_SVG + '<span>' + base + '</span></span>' + trail;
        });
      }
      value = value.replace(/\*\*([^*\n]+)\*\*/g, '<strong>$1</strong>');
      value = value.replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, function (_m, label, href) {
        return '<a href="' + href + '" target="_blank" rel="noopener noreferrer">' + label + '</a>';
      });
      value = value.replace(/\u0001(\d+)\u0001/g, function (_m, index) {
        return parts[Number(index)] || '';
      });
      return value;
    }
    function splitTableRow(line) {
      var trimmed = String(line || '').trim();
      if (trimmed.charAt(0) === '|') trimmed = trimmed.slice(1);
      if (trimmed.charAt(trimmed.length - 1) === '|') trimmed = trimmed.slice(0, -1);
      return trimmed.split('|').map(function (cell) { return cell.trim(); });
    }
    function isTableSeparator(line) {
      var trimmed = String(line || '').trim();
      if (trimmed.indexOf('|') < 0) return false;
      var cells = splitTableRow(trimmed);
      return cells.length > 0 && cells.every(function (cell) { return /^:?-{2,}:?$/.test(cell); });
    }
    for (var li = 0; li < lines.length; li++) {
      var line = lines[li];
      var blockMatch = line.match(/^\u0000BLOCK(\d+)\u0000$/);
      if (blockMatch) {
        flushPara(); flushList();
        out.push(blocks[Number(blockMatch[1])]);
        continue;
      }
      if (!line.trim()) { flushPara(); flushList(); continue; }
      if (line.indexOf('|') >= 0 && li + 1 < lines.length && isTableSeparator(lines[li + 1])) {
        flushPara(); flushList();
        var headCells = splitTableRow(line);
        li += 2;
        var rows = [];
        while (li < lines.length && lines[li].trim() && lines[li].indexOf('|') >= 0) {
          rows.push(splitTableRow(lines[li]));
          li++;
        }
        li--;
        var table = '<div class="sa-table-wrap"><table><thead><tr>' +
          headCells.map(function (cell) { return '<th>' + inline(cell) + '</th>'; }).join('') +
          '</tr></thead><tbody>' +
          rows.map(function (row) {
            return '<tr>' + headCells.map(function (_h, ci) { return '<td>' + inline(row[ci] || '') + '</td>'; }).join('') + '</tr>';
          }).join('') +
          '</tbody></table></div>';
        out.push(table);
        continue;
      }
      var heading = line.match(/^(#{1,6})\s+(.*)$/);
      if (heading) {
        flushPara(); flushList();
        var level = Math.min(6, heading[1].length);
        out.push('<h' + level + '>' + inline(heading[2]) + '</h' + level + '>');
        continue;
      }
      if (/^\s*(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line)) {
        flushPara(); flushList();
        out.push('<hr>');
        continue;
      }
      var quote = line.match(/^\s*>\s?(.*)$/);
      if (quote) {
        flushPara(); flushList();
        var quoteLines = [quote[1]];
        while (li + 1 < lines.length) {
          var nextQuote = lines[li + 1].match(/^\s*>\s?(.*)$/);
          if (!nextQuote) break;
          quoteLines.push(nextQuote[1]);
          li++;
        }
        out.push('<blockquote>' + quoteLines.map(inline).join('<br>') + '</blockquote>');
        continue;
      }
      var ul = line.match(/^\s*[-*]\s+(.*)$/);
      var ol = line.match(/^\s*\d+[.)]\s+(.*)$/);
      if (ul || ol) {
        flushPara();
        var want = ul ? 'ul' : 'ol';
        if (listType !== want) { flushList(); out.push('<' + want + '>'); listType = want; }
        out.push('<li>' + inline((ul || ol)[1]) + '</li>');
        continue;
      }
      flushList();
      para.push(line);
    }
    flushPara(); flushList();
    return out.join('');
  }

  var mathTypesetTimer = null;
  var mathTypesetRoot = null;
  var mathTypesetQueue = Promise.resolve();

  function typesetMathNow(root) {
    if (!root || !root.isConnected || !root.querySelector || !root.querySelector('.sa-math')) return;
    var mj = global.MathJax;
    if (mj && typeof mj.typesetPromise === 'function') {
      mathTypesetQueue = mathTypesetQueue.then(function () {
        if (!root.isConnected || !root.querySelector || !root.querySelector('.sa-math')) return null;
        return Promise.resolve(mj.typesetPromise([root]));
      }).catch(function () {});
      return;
    }
    var katex = global.katex;
    if (!katex || typeof katex.render !== 'function') return;
    var nodes = root.querySelectorAll('.sa-math');
    for (var i = 0; i < nodes.length; i++) {
      var node = nodes[i];
      if (!node || node.getAttribute('data-sa-math-rendered') === '1') continue;
      var display = node.className.indexOf('sa-math-block') >= 0 || node.className.indexOf('sa-math-display') >= 0;
      var raw = node.textContent || '';
      var tex = raw.replace(/^(?:\\\(|\\\[|\$\$)/, '').replace(/(?:\\\)|\\\]|\$\$)$/, '');
      try {
        katex.render(tex, node, { displayMode: display, throwOnError: false, strict: 'ignore' });
      } catch (_e) { /* keep source text when rendering fails */ }
      node.setAttribute('data-sa-math-rendered', '1');
    }
  }

  function scheduleMathTypeset(root) {
    if (!root || !root.querySelector || !root.querySelector('.sa-math')) return;
    mathTypesetRoot = root;
    if (mathTypesetTimer) clearTimeout(mathTypesetTimer);
    mathTypesetTimer = setTimeout(function () {
      mathTypesetTimer = null;
      var target = mathTypesetRoot;
      mathTypesetRoot = null;
      typesetMathNow(target);
    }, 60);
  }

  function statusLabel(status) { return STATUS_LABELS[status] || status || ''; }

  function actionSummary(input) {
    if (!input || typeof input !== 'object') return '';
    if (input.path) return String(input.path);
    if (input.id) return String(input.id);
    if (input.name) return String(input.name);
    if (input.query) return String(input.query);
    if (input.message) return String(input.message).slice(0, 60);
    if (input.title) return String(input.title);
    try {
      var s = JSON.stringify(input);
      return s.length > 80 ? s.slice(0, 77) + '…' : s;
    } catch (_e) { return ''; }
  }

  function renderDiff(diff) {
    var lines = String(diff || '').split('\n');
    if (lines.length && lines[lines.length - 1] === '') lines.pop();
    return lines.map(function (line) {
      var cls = 'ctx';
      if (line.indexOf('+++') === 0 || line.indexOf('---') === 0) cls = 'ctx';
      else if (line.indexOf('+') === 0) cls = 'add';
      else if (line.indexOf('-') === 0) cls = 'del';
      else if (line.indexOf('@@') === 0) cls = 'hunk';
      return '<span class="' + cls + '">' + escapeHtml(line) + '</span>';
    }).join('');
  }

  function diffNode(diff) {
    var box = h('div', { class: 'sa-diff' });
    var lines = String(diff || '').split('\n');
    if (lines.length && lines[lines.length - 1] === '') lines.pop();
    if (!lines.length) {
      box.appendChild(h('span', { class: 'ctx', text: '（无文本差异）' }));
      return box;
    }
    lines.forEach(function (line) {
      var cls = 'ctx';
      if (line.indexOf('+++') === 0 || line.indexOf('---') === 0) cls = 'ctx';
      else if (line.indexOf('+') === 0) cls = 'add';
      else if (line.indexOf('-') === 0) cls = 'del';
      else if (line.indexOf('@@') === 0) cls = 'hunk';
      box.appendChild(h('span', { class: cls, text: line }));
    });
    return box;
  }

  function proposalPreviewNode(change) {
    var wrap = h('div');
    if (change && change.summary) wrap.appendChild(h('div', { class: 'sa-change-summary', text: String(change.summary) }));
    if (change && change.error) wrap.appendChild(h('div', { class: 'sa-change-error', text: String(change.error) }));
    var files = change && Array.isArray(change.files) ? change.files : [];
    if (!files.length) {
      wrap.appendChild(h('div', { class: 'sa-change-kind', text: '该提议没有可预览的文本文件改动。' }));
      return wrap;
    }
    files.forEach(function (file) {
      if (!file) return;
      var card = h('div', { class: 'sa-change proposed' });
      card.appendChild(h('div', { class: 'sa-change-head' },
        h('div', {
          class: 'sa-change-title',
          text: (file.action === 'delete' ? '删除' : '写入') + ' · ' + String(file.path || '')
        })
      ));
      if (file.reason) card.appendChild(h('div', { class: 'sa-file-reason', text: String(file.reason) }));
      var diffBox = diffNode(file.diff || '');
      diffBox.style.maxHeight = '280px';
      card.appendChild(diffBox);
      wrap.appendChild(card);
    });
    return wrap;
  }

  function mount(container, options) {
    options = options || {};
    var floatingCfg = options.floating ? (typeof options.floating === 'object' ? options.floating : {}) : null;
    if (!container) {
      if (!floatingCfg) throw new Error('ShareAgent.mount 需要一个容器元素');
      container = document.body || document.documentElement;
    }
    var apiBase = String(options.apiBase || '/api/ai').replace(/\/$/, '');
    var hooks = options.hooks || {};
    var extraClass = options.className ? ' ' + String(options.className).trim().replace(/\s+/g, ' ') : '';
    var root = h('div', { class: 'sa-root' + (options.compact ? ' sa-compact' : '') + (floatingCfg ? ' sa-floating' : '') + extraClass });

    var state = {
      sessions: [],
      currentSessionId: '',
      messages: [],
      selectedSkills: new Set(),
      pendingChanges: new Map(),
      seenProposalIds: new Set(),
      workflows: [],
      skills: [],
      files: [],
      project: {},
      backend: null,
      running: false,
      activeRunId: '',
      streaming: null,
      next: 0,
      pollToken: 0,
      workflowRun: null,
      workflowToken: 0,
      undoState: null,
      busyChange: '',
      sending: false,
      flash: null,
      flashError: false,
      modal: null,
      mention: { open: false, start: 0, end: 0, items: [], index: 0 },
      destroyed: false,
      connected: false
    };

    function activeHook(name) {
      return typeof hooks[name] === 'function' ? hooks[name] : null;
    }

    async function request(method, path, body) {
      var init = { method: method, headers: { 'Accept': 'application/json' } };
      if (body !== undefined) {
        init.headers['Content-Type'] = 'application/json';
        init.body = JSON.stringify(body || {});
      }
      var response;
      try {
        response = await fetch(apiBase + path, init);
      } catch (err) {
        throw new Error('连接失败：' + (err && err.message ? err.message : err));
      }
      var text = await response.text();
      var data = null;
      if (text) {
        try { data = JSON.parse(text); } catch (_e) { data = null; }
      }
      if (!response.ok) {
        var message = (data && (data.message || data.error || data.detail)) || ('HTTP ' + response.status);
        if (typeof message !== 'string') message = JSON.stringify(message);
        var error = new Error(message);
        error.status = response.status;
        error.code = data && data.code ? String(data.code) : '';
        error.data = data;
        throw error;
      }
      return data || {};
    }

    // ---------- DOM skeleton ----------
    var brandOrb = h('span', { class: 'sa-brand-orb', 'aria-hidden': 'true' }, iconNode('sparkles'));
    var dotEl = h('span', { class: 'sa-dot' });
    var statusEl = h('span', { class: 'sa-status-text', text: '连接中…' });
    var statusWrap = h('span', { class: 'sa-status' }, dotEl, statusEl);
    var newBtn = h('button', { class: 'sa-icon-btn sa-header-btn', type: 'button', title: '新对话', 'aria-label': '新对话', onclick: function () { closeHistory(); newChat(); } }, iconNode('plus'));
    var historyBtn = h('button', { class: 'sa-icon-btn sa-header-btn', type: 'button', title: '历史对话', 'aria-label': '历史对话' }, iconNode('history'));
    var renameBtn = h('button', { class: 'sa-icon-btn sa-history-action', type: 'button', title: '重命名当前对话', 'aria-label': '重命名当前对话', onclick: renameCurrent }, iconNode('pencil'));
    var deleteBtn = h('button', { class: 'sa-icon-btn sa-history-action', type: 'button', title: '删除当前对话', 'aria-label': '删除当前对话', onclick: deleteCurrent }, iconNode('trash'));
    var historyList = h('div', { class: 'sa-history-list' });
    var historyPanel = h('div', { class: 'sa-history-panel' },
      h('div', { class: 'sa-history-head' },
        h('span', { class: 'sa-history-title', text: '历史对话' }),
        h('span', { class: 'sa-spacer' }),
        renameBtn, deleteBtn
      ),
      historyList
    );
    var historyWrap = h('div', { class: 'sa-history-wrap' }, historyBtn, historyPanel);
    historyBtn.addEventListener('click', function (ev) { ev.stopPropagation(); toggleHistory(); });
    var settingsBtn = h('button', { class: 'sa-icon-btn', type: 'button', title: '设置', 'aria-label': '设置', onclick: openSettings }, iconNode('settings'));
    var collapseBtn = floatingCfg && floatingCfg.collapse !== false ? h('button', { class: 'sa-icon-btn sa-float-collapse', type: 'button', title: '收起', 'aria-label': '收起', onclick: function () { floatUi.close(); } }, iconNode('minus')) : null;
    var header = h('div', { class: 'sa-header' + (floatingCfg ? ' sa-float-drag' : '') },
      brandOrb, statusWrap, h('span', { class: 'sa-spacer' }),
      newBtn, historyWrap, settingsBtn, collapseBtn
    );

    var workflowsWrap = h('span', { class: 'sa-workflows' });
    var toolbar = h('div', { class: 'sa-toolbar sa-hidden' }, workflowsWrap);

    var messagesEl = h('div', { class: 'sa-messages' });
    var pendingEl = h('div', { class: 'sa-pending' });
    var undoText = h('span', { class: 'sa-undo-text' });
    var undoBtn = h('button', { class: 'sa-btn small sa-undo-btn', type: 'button', onclick: doUndo }, iconNode('undo'), h('span', { text: '撤销上次写回' }));
    var undoBar = h('div', { class: 'sa-undo-bar' }, undoText, undoBtn);
    var workflowRunEl = h('div', { class: 'sa-workflow-run-wrap' });

    var mentionsEl = h('div', { class: 'sa-mentions' });
    var textarea = h('textarea', { class: 'sa-input', rows: 1, placeholder: '输入问题' });
    var sendBtn = h('button', { class: 'sa-send-btn', type: 'button', title: '发送', 'aria-label': '发送', onclick: onSendButton }, iconNode('send'));
    var stopBtn = h('button', { class: 'sa-stop-btn sa-hidden', type: 'button', title: '停止', 'aria-label': '停止', onclick: stopRun }, iconNode('stop'));
    var composer = h('div', { class: 'sa-composer' },
      mentionsEl,
      h('div', { class: 'sa-composer-row' }, textarea, h('div', { class: 'sa-composer-actions' }, stopBtn, sendBtn))
    );
    var flashEl = h('div', { class: 'sa-flash', 'aria-live': 'polite' });
    var body = h('div', { class: 'sa-body' }, messagesEl, workflowRunEl);
    var modalHost = h('div', { class: 'sa-modal-host' });
    root.appendChild(header);
    root.appendChild(toolbar);
    root.appendChild(body);
    root.appendChild(pendingEl);
    root.appendChild(undoBar);
    root.appendChild(flashEl);
    root.appendChild(composer);
    root.appendChild(modalHost);
    var floatUi = floatingCfg ? createFloatingUi() : null;
    if (floatUi) floatUi.mount(root);
    else container.appendChild(root);

    // ---------- flash / status ----------
    function notify(message, isError) {
      state.flash = { message: String(message || ''), error: !!isError, at: Date.now() };
      renderFlash();
      setTimeout(function () {
        if (state.flash && Date.now() - state.flash.at >= 3500) { state.flash = null; renderFlash(); }
      }, 3600);
    }
    function renderFlash() {
      flashEl.textContent = state.flash ? state.flash.message : '';
      flashEl.classList.toggle('show', !!state.flash);
      flashEl.classList.toggle('is-error', !!(state.flash && state.flash.error));
    }
    function renderStatus() {
      var busy = !!(state.streaming && state.streaming.active);
      var stopping = !!(state.streaming && state.streaming.stopping);
      dotEl.className = 'sa-dot' + (busy ? ' busy' : (state.backend && state.backend.available ? ' ok' : (state.backend ? ' err' : '')));
      if (busy) statusEl.textContent = '思考中…';
      else if (!state.connected) statusEl.textContent = '连接中…';
      else if (state.backend && state.backend.available) statusEl.textContent = '在线';
      else if (state.backend) statusEl.textContent = '离线';
      else statusEl.textContent = '未连接';
      statusEl.parentElement.title = state.backend && state.backend.message ? state.backend.message : '';
      sendBtn.classList.toggle('sa-hidden', busy);
      stopBtn.classList.toggle('sa-hidden', !busy);
      stopBtn.disabled = !busy || stopping;
      stopBtn.title = stopping ? '停止中…' : '停止';
      stopBtn.setAttribute('aria-label', stopBtn.title);
      textarea.disabled = false;
    }

    // ---------- toolbar rendering ----------
    function updateToolbarVisibility() {
      toolbar.classList.toggle('sa-hidden', !workflowsWrap.childNodes.length);
    }
    function closeHistory() {
      historyPanel.classList.remove('open');
      historyBtn.classList.remove('active');
    }
    function toggleHistory() {
      var open = historyPanel.classList.toggle('open');
      historyBtn.classList.toggle('active', open);
      if (open) renderSessions();
    }
    function renderSessions() {
      var current = state.currentSessionId;
      historyList.innerHTML = '';
      var seen = false;
      state.sessions.forEach(function (s) {
        var active = s.id === current;
        if (active) seen = true;
        historyList.appendChild(h('button', {
          class: 'sa-history-item' + (active ? ' active' : ''),
          type: 'button',
          title: s.title || '新会话',
          onclick: function () { closeHistory(); loadSession(s.id); }
        }, iconNode('message'), h('span', { class: 'sa-history-item-title', text: s.title || '新会话' })));
      });
      if (current && !seen) {
        historyList.insertBefore(h('button', {
          class: 'sa-history-item active', type: 'button', title: '当前对话',
          onclick: function () { closeHistory(); }
        }, iconNode('message'), h('span', { class: 'sa-history-item-title', text: '当前对话' })), historyList.firstChild);
      }
      if (!historyList.childNodes.length) {
        historyList.appendChild(h('div', { class: 'sa-history-empty', text: '还没有对话记录' }));
      }
      renameBtn.disabled = !current;
      deleteBtn.disabled = !current || !!(state.streaming && state.streaming.active);
    }

    function renderWorkflows() {
      workflowsWrap.innerHTML = '';
      (state.workflows || []).slice(0, 4).forEach(function (wf) {
        var btn = h('button', { class: 'sa-btn small', type: 'button', title: wf.description || '', onclick: function () { openWorkflow(wf); } }, '▶ ' + (wf.label || wf.id));
        workflowsWrap.appendChild(btn);
      });
      updateToolbarVisibility();
    }

    // ---------- messages ----------
    function messageNode(msg, index) {
      var isUser = msg.role === 'user';
      var wrap = h('div', { class: 'sa-msg ' + (isUser ? 'user' : 'assistant') + (msg.streaming ? ' streaming' : '') });
      if (isUser) {
        var bubble = h('div', { class: 'sa-bubble', html: mdToHtml(compactMentions(msg.content || ''), { mentions: true }) });
        wrap.appendChild(bubble);
        if (msg.skills && msg.skills.length) {
          wrap.appendChild(h('div', { class: 'sa-msg-head sa-msg-skills', text: msg.skills.join(' · ') }));
        }
        return wrap;
      }
      var avatar = h('div', { class: 'sa-msg-avatar', 'aria-hidden': 'true' }, iconNode('sparkles'));
      var main = h('div', { class: 'sa-msg-main' });
      if (msg.workflowLabel) {
        main.appendChild(h('div', { class: 'sa-msg-head' }, h('span', { class: 'sa-badge', text: msg.workflowLabel })));
      }
      var process = h('div', { class: 'sa-process' });
      if (msg.thinking) {
        var det = h('details', { class: 'sa-thinking', open: !!msg.streaming && !msg.content });
        det.appendChild(h('summary', { text: '思考过程' }));
        det.appendChild(h('div', { class: 'sa-thinking-body', text: msg.thinking }));
        process.appendChild(det);
      }
      if ((msg.tools || []).length) {
        var toolList = h('div', { class: 'sa-tool-list' });
        msg.tools.forEach(function (tool) {
          var row = h('div', { class: 'sa-tool-row' + (tool.done ? ' done' : '') + (tool.isError ? ' error' : '') },
            h('span', { class: 'sa-tool-state', 'aria-hidden': 'true' }),
            h('span', { class: 'sa-tool-name', text: tool.name || 'tool' }),
            h('span', { class: 'sa-tool-detail', text: actionSummary(tool.input) })
          );
          toolList.appendChild(row);
          if (tool.result) {
            var res = h('details', { class: 'sa-thinking sa-tool-result-wrap' });
            res.appendChild(h('summary', { text: tool.isError ? '工具返回（错误）' : '工具返回' }));
            res.appendChild(h('div', { class: 'sa-tool-result', text: tool.result }));
            toolList.appendChild(res);
          }
        });
        process.appendChild(toolList);
      }
      if (process.childNodes.length) main.appendChild(process);
      if (msg.content) {
        main.appendChild(h('div', { class: 'sa-bubble sa-text', html: mdToHtml(msg.content) }));
      } else if (msg.streaming) {
        main.appendChild(h('div', { class: 'sa-bubble sa-typing', 'aria-label': '正在思考' }, h('i'), h('i'), h('i')));
      }
      if (msg.error) main.appendChild(h('div', { class: 'sa-error-box', text: msg.error }));
      if (msg.cancelled) main.appendChild(h('div', { class: 'sa-msg-head sa-msg-cancelled', text: '已取消本轮任务' }));
      wrap.appendChild(avatar);
      wrap.appendChild(main);
      return wrap;
    }

    function renderEmptyState() {
      var box = h('div', { class: 'sa-empty' });
      box.appendChild(h('div', { class: 'sa-empty-orb', 'aria-hidden': 'true' }, iconNode('sparkles')));
      box.appendChild(h('div', { class: 'sa-empty-title', text: '问模型、讲义或当前场景' }));
      return box;
    }

    function renderMessages() {
      messagesEl.innerHTML = '';
      if (!state.messages.length) {
        messagesEl.appendChild(renderEmptyState());
      } else {
        state.messages.forEach(function (msg, index) { messagesEl.appendChild(messageNode(msg, index)); });
      }
      messagesEl.scrollTop = messagesEl.scrollHeight;
      scheduleMathTypeset(messagesEl);
    }

    // ---------- pending changes ----------
    function renderPending() {
      pendingEl.innerHTML = '';
      var list = Array.from(state.pendingChanges.values()).filter(function (c) {
        return c && c.status !== 'discarded' && c.status !== 'undone';
      }).sort(function (a, b) { return String(b.updated_at || '').localeCompare(String(a.updated_at || '')); });
      if (!list.length) return;
      var anyProposed = list.some(function (c) { return c.status === 'proposed' || c.status === 'failed'; });
      pendingEl.appendChild(h('div', { class: 'sa-pending-title', text: anyProposed ? '待确认改动' : '本轮改动' }));
      list.slice(0, 12).forEach(function (change) { pendingEl.appendChild(changeCard(change)); });
    }

    function changeCard(change) {
      var status = change.status || 'proposed';
      var busy = state.busyChange === change.id;
      var card = h('div', { class: 'sa-change ' + status });
      var head = h('div', { class: 'sa-change-head' },
        h('div', { class: 'sa-change-title', text: change.title || '修改提议' }),
        h('span', { class: 'sa-badge ' + status, text: statusLabel(status) })
      );
      card.appendChild(head);
      if (change.summary) card.appendChild(h('div', { class: 'sa-change-summary', text: change.summary }));
      var payload = change.payload && typeof change.payload === 'object' ? change.payload : {};
      if (Array.isArray(payload.details) && payload.details.length) {
        var detailList = h('div', { class: 'sa-change-details' });
        payload.details.slice(0, 24).forEach(function (item) {
          if (item == null || item === '') return;
          var textValue = typeof item === 'string' ? item : (item.text || item.value || '');
          var labelValue = typeof item === 'object' && item.label != null ? String(item.label) : '';
          var row = h('div', { class: 'sa-change-detail-row' });
          if (labelValue) row.appendChild(h('span', { class: 'sa-change-detail-label', text: labelValue }));
          row.appendChild(h('span', { class: 'sa-change-detail-text', text: String(textValue) }));
          detailList.appendChild(row);
        });
        if (detailList.childNodes.length) card.appendChild(detailList);
      }
      var files = change.files || [];
      if (files.length) {
        var filesWrap = h('div', { class: 'sa-change-files' });
        files.forEach(function (file) {
          var det = h('details', { class: 'sa-file-row' });
          var summary = h('summary', null,
            h('span', { class: 'sa-file-action ' + (file.action || 'write'), text: file.action === 'delete' ? '删除' : '写入' }),
            h('span', { class: 'sa-file-path', text: file.path || '' })
          );
          det.appendChild(summary);
          if (file.reason) det.appendChild(h('div', { class: 'sa-file-reason', text: file.reason }));
          if (file.diff) det.appendChild(h('div', { class: 'sa-diff', html: renderDiff(file.diff) }));
          filesWrap.appendChild(det);
        });
        card.appendChild(filesWrap);
      } else if (change.kind && change.kind !== 'text_files') {
        var kindLabel = String(payload.kindLabel || change.kind || '');
        card.appendChild(h('div', { class: 'sa-change-kind', text: '领域修改 · ' + kindLabel }));
      }
      if (change.error) card.appendChild(h('div', { class: 'sa-change-error', text: change.error }));
      var result = change.result || {};
      if (status === 'applied' && result && (result.message || result.applied != null)) {
        var text = result.message || ('已应用 ' + result.applied + ' 个文件');
        card.appendChild(h('div', { class: 'sa-change-result', text: text }));
      }
      var actions = h('div', { class: 'sa-change-actions' });
      if (status === 'proposed' || status === 'failed') {
        if (activeHook('onPreview') && change.kind && change.kind !== 'text_files') {
          var previewBtn = h('button', { class: 'sa-btn small', type: 'button', disabled: busy, onclick: function () { previewChange(change, card); } }, '预览效果');
          actions.appendChild(previewBtn);
        }
        var applyBtn = h('button', { class: 'sa-btn small primary', type: 'button', disabled: busy, onclick: function () { applyChange(change); } }, busy ? '处理中…' : '应用');
        var discardBtn = h('button', { class: 'sa-btn small', type: 'button', disabled: busy, onclick: function () { discardChange(change); } }, '丢弃');
        actions.appendChild(applyBtn);
        actions.appendChild(discardBtn);
      } else if (status === 'applying') {
        actions.appendChild(h('span', { class: 'sa-msg-head' }, h('span', { class: 'sa-spin' }), ' 写回中…'));
      }
      if (actions.childNodes.length) card.appendChild(actions);
      return card;
    }

    function announceProposal(change) {
      if (!change || !change.id) return;
      if (change.status !== 'proposed' && change.status !== 'failed') return;
      if (state.seenProposalIds.has(change.id)) return;
      state.seenProposalIds.add(change.id);
      var hook = activeHook('onProposed');
      if (!hook) return;
      Promise.resolve().then(function () { return hook(change); }).catch(function () {});
    }

    function mergeChanges(list) {
      (list || []).forEach(function (change) {
        if (!change || !change.id) return;
        state.pendingChanges.set(change.id, change);
        announceProposal(change);
      });
      renderPending();
    }

    async function refreshPendingForSession() {
      if (!state.currentSessionId) return;
      try {
        var data = await request('GET', '/changes?session_id=' + encodeURIComponent(state.currentSessionId) + '&limit=40');
        var map = new Map();
        (data.changes || []).forEach(function (c) {
          if (c.status !== 'discarded' && c.status !== 'undone') map.set(c.id, c);
        });
        state.pendingChanges = map;
        map.forEach(announceProposal);
        renderPending();
      } catch (_e) { /* non-fatal */ }
    }

    async function previewChange(change, card) {
      var hook = activeHook('onPreview');
      if (!hook) return;
      try {
        await hook(change);
        notify('已载入预览：' + (change.title || change.id));
      } catch (err) {
        change.error = err && err.message ? err.message : String(err);
        state.pendingChanges.set(change.id, change);
        renderPending();
      }
    }

    async function applyChange(change) {
      if (state.busyChange) return;
      state.busyChange = change.id;
      change.error = '';
      renderPending();
      try {
        var data = await request('POST', '/changes/' + encodeURIComponent(change.id) + '/apply', {});
        var updated = data.change || Object.assign({}, change, { status: 'applied' });
        updated.result = data.result || updated.result || {};
        state.pendingChanges.set(updated.id, updated);
        notify(data.message || '已应用修改');
        var hook = activeHook('onApplied');
        if (hook) { try { await hook(updated, data.result || {}); } catch (_e) { /* ignore hook errors */ } }
        await refreshUndoState();
        await refreshSessions();
      } catch (err) {
        change.error = err && err.message ? err.message : String(err);
        try {
          var latest = await request('GET', '/changes/' + encodeURIComponent(change.id));
          if (latest.change) state.pendingChanges.set(latest.change.id, Object.assign({}, latest.change, { error: change.error }));
        } catch (_e2) { state.pendingChanges.set(change.id, change); }
        notify(change.error, true);
        var errHook = activeHook('onApplyError');
        if (errHook) { try { await errHook(change, err); } catch (_e3) { /* ignore */ } }
      } finally {
        state.busyChange = '';
        renderPending();
      }
    }

    async function discardChange(change) {
      if (state.busyChange) return;
      state.busyChange = change.id;
      renderPending();
      try {
        var data = await request('POST', '/changes/' + encodeURIComponent(change.id) + '/discard', {});
        var updated = data.change || Object.assign({}, change, { status: 'discarded' });
        state.pendingChanges.delete(change.id);
        var hook = activeHook('onDiscarded');
        if (hook) { try { await hook(updated); } catch (_e) { /* ignore */ } }
        notify('已丢弃该修改');
      } catch (err) {
        notify(err && err.message ? err.message : String(err), true);
      } finally {
        state.busyChange = '';
        renderPending();
      }
    }

    // ---------- undo ----------
    async function refreshUndoState() {
      try {
        var data = await request('GET', '/undo-state');
        state.undoState = data;
        if (data.available) {
          undoText.textContent = '最近一次文件写回可撤销' + (data.title ? '：' + data.title : '');
          undoBar.style.display = '';
        } else {
          undoBar.style.display = 'none';
        }
      } catch (_e) {
        state.undoState = null;
        undoBar.style.display = 'none';
      }
    }
    async function doUndo() {
      if (!state.undoState || !state.undoState.available) return;
      undoBtn.disabled = true;
      try {
        var data = await request('POST', '/undo', {});
        notify(data.message || '已撤销上次写回');
        var hook = activeHook('onUndo');
        if (hook) { try { await hook(data); } catch (_e) { /* ignore */ } }
        await refreshUndoState();
        await refreshChangesAfterWrite();
      } catch (err) {
        notify(err && err.message ? err.message : String(err), true);
      } finally {
        undoBtn.disabled = false;
      }
    }
    async function refreshChangesAfterWrite() {
      if (state.currentSessionId) await refreshPendingForSession();
    }

    // ---------- sessions ----------
    async function refreshSessions() {
      try {
        var data = await request('GET', '/sessions');
        state.sessions = data.sessions || [];
        if (data.backend) state.backend = data.backend;
        state.running = !!data.running;
        state.activeRunId = data.active_run || '';
        state.connected = true;
        state.sessionsLoaded = true;
        renderSessions();
        renderStatus();
      } catch (err) {
        state.sessionsLoaded = true;
        renderStatus();
        statusEl.textContent = '未连接';
        statusEl.parentElement.title = err && err.message ? err.message : '';
      }
    }

    function resetConversation() {
      state.messages = [];
      state.pendingChanges = new Map();
      state.seenProposalIds = new Set();
      state.workflowRun = null;
      state.workflowToken++;
      renderMessages();
      renderPending();
      renderWorkflowRun();
      var hook = activeHook('onNewSession');
      if (hook) { try { hook(); } catch (_e) { /* ignore */ } }
    }

    function newChat() {
      if (state.streaming && state.streaming.active) { notify('任务进行中', true); return; }
      closeHistory();
      state.currentSessionId = '';
      renderSessions();
      resetConversation();
      textarea.focus();
    }

    async function loadSession(sessionId) {
      if (state.streaming && state.streaming.active && sessionId !== state.currentSessionId) {
        notify('任务进行中', true);
        renderSessions();
        return;
      }
      closeHistory();
      try {
        var data = await request('GET', '/session/' + encodeURIComponent(sessionId));
        state.currentSessionId = sessionId;
        state.messages = (data.messages || []).map(function (m) {
          return { role: m.role, content: m.content, skills: m.skills || [], error: '', cancelled: false };
        });
        state.pendingChanges = new Map();
        state.seenProposalIds = new Set();
        renderSessions();
        renderMessages();
        renderPending();
        await refreshPendingForSession();
        var hook = activeHook('onSessionLoaded');
        if (hook) { try { hook(data); } catch (_e) { /* ignore */ } }
      } catch (err) {
        notify(err && err.message ? err.message : String(err), true);
        await refreshSessions();
      }
    }

    async function renameCurrent() {
      if (!state.currentSessionId) return;
      var current = state.sessions.filter(function (s) { return s.id === state.currentSessionId; })[0] || {};
      var title = global.prompt('重命名对话', current.title || '新会话');
      if (title == null) return;
      title = String(title).trim();
      if (!title) return;
      try {
        await request('POST', '/session/rename', { session_id: state.currentSessionId, title: title });
        await refreshSessions();
        notify('已重命名');
      } catch (err) { notify(err && err.message ? err.message : String(err), true); }
    }

    async function deleteCurrent() {
      if (!state.currentSessionId) return;
      if (!global.confirm('删除当前对话及其记录？此操作不可恢复。')) return;
      try {
        await request('POST', '/session/delete', { session_id: state.currentSessionId });
        state.currentSessionId = '';
        resetConversation();
        await refreshSessions();
        notify('已删除对话');
      } catch (err) { notify(err && err.message ? err.message : String(err), true); }
    }

    // ---------- streaming ----------
    function currentAssistant() {
      for (var i = state.messages.length - 1; i >= 0; i--) {
        if (state.messages[i].role === 'assistant' && state.messages[i].streaming) return state.messages[i];
      }
      return null;
    }

    function scheduleRender() {
      if (state.renderQueued || state.destroyed) return;
      state.renderQueued = true;
      (global.requestAnimationFrame || function (fn) { setTimeout(fn, 30); })(function () {
        state.renderQueued = false;
        if (state.destroyed) return;
        renderMessages();
        renderStatus();
      });
    }

    function handleEvent(ev) {
      if (!ev || typeof ev !== 'object') return;
      var assistant = currentAssistant();
      var type = ev.type;
      if (type === 'thinking_delta') {
        if (assistant) assistant.thinking = (assistant.thinking || '') + String(ev.text || '');
        scheduleRender();
      } else if (type === 'text_delta') {
        if (assistant) assistant.content = (assistant.content || '') + String(ev.text || '');
        scheduleRender();
      } else if (type === 'text') {
        if (assistant) {
          var chunk = String(ev.text || '');
          if (chunk && !(assistant.content || '').endsWith(chunk)) assistant.content = (assistant.content || '') + chunk;
        }
        scheduleRender();
      } else if (type === 'tool_start') {
        if (assistant) {
          assistant.tools = assistant.tools || [];
          assistant.tools.push({ id: ev.id || '', name: ev.name || 'tool', input: ev.input || {}, done: false, result: '', isError: false });
        }
        scheduleRender();
      } else if (type === 'tool_result') {
        if (assistant) {
          var tools = assistant.tools || [];
          var target = null;
          for (var i = 0; i < tools.length; i++) {
            if (ev.id && tools[i].id === ev.id && !tools[i].done) { target = tools[i]; break; }
          }
          if (!target) {
            for (var j = tools.length - 1; j >= 0; j--) { if (!tools[j].done) { target = tools[j]; break; } }
          }
          if (!target) { target = { id: ev.id || '', name: ev.name || 'tool', input: {}, done: false }; tools.push(target); }
          target.done = true;
          target.isError = !!ev.is_error;
          target.result = String(ev.content != null ? ev.content : (ev.result != null ? ev.result : '')).slice(0, 4000);
        }
        scheduleRender();
      } else if (type === 'error') {
        if (assistant) assistant.error = String(ev.message || '任务失败');
        scheduleRender();
      } else if (type === 'cancelled') {
        if (assistant) assistant.cancelled = true;
        scheduleRender();
      } else if (type === 'done') {
        if (assistant) {
          if (!assistant.content && ev.output) assistant.content = String(ev.output);
          assistant.streaming = false;
        }
        mergeChanges(ev.changes || []);
        scheduleRender();
      } else if (type === 'system') {
        scheduleRender();
      }
    }

    async function pollRun(runId, token) {
      while (!state.destroyed && state.pollToken === token && state.streaming && state.streaming.runId === runId && state.streaming.active) {
        var data;
        try {
          data = await request('GET', '/run/' + encodeURIComponent(runId) + '?after=' + state.streaming.next);
        } catch (err) {
          if (state.pollToken !== token) return;
          finishRun({ ok: false, status: 'error', error: err && err.message ? err.message : String(err), changes: [] });
          return;
        }
        if (state.pollToken !== token) return;
        state.streaming.next = typeof data.next === 'number' ? data.next : state.streaming.next + (data.events || []).length;
        (data.events || []).forEach(handleEvent);
        if (data.changes && data.changes.length) mergeChanges(data.changes);
        if (data.status !== 'running') {
          finishRun(data);
          return;
        }
        renderStatus();
        await sleep(280);
      }
    }

    async function finishRun(data) {
      if (!state.streaming) return;
      var runId = state.streaming.runId;
      state.pollToken++;
      var assistant = currentAssistant();
      if (assistant) {
        assistant.streaming = false;
        if (data.status === 'error' && data.error) assistant.error = assistant.error || data.error;
        if (data.status === 'cancelled') assistant.cancelled = true;
        if (!assistant.content && data.output) assistant.content = data.output;
      }
      if (data.changes && data.changes.length) mergeChanges(data.changes);
      var runError = data.status === 'error' ? (data.error || '任务失败') : '';
      var finished = { runId: runId, status: data.status || 'done', sessionId: data.session_id || state.currentSessionId, error: runError };
      state.streaming = null;
      renderMessages();
      renderStatus();
      renderSessions();
      await Promise.all([refreshSessions(), refreshUndoState()]);
      if (state.currentSessionId) await refreshPendingForSession();
      if (runError) notify(runError, true);
      var hook = activeHook('onRunFinished');
      if (hook) { try { hook(finished); } catch (_e) { /* ignore */ } }
    }

    async function resumeActiveRun(runId) {
      try {
        var data = await request('GET', '/run/' + encodeURIComponent(runId) + '?after=0');
        if (data.status !== 'running') {
          mergeChanges(data.changes || []);
          await refreshUndoState();
          return;
        }
        var sid = data.session_id || '';
        if (sid) {
          state.currentSessionId = sid;
          try {
            var sess = await request('GET', '/session/' + encodeURIComponent(sid));
            state.messages = (sess.messages || []).map(function (m) { return { role: m.role, content: m.content, skills: m.skills || [] }; });
          } catch (_e) { state.messages = []; }
        }
        state.messages.push({ role: 'assistant', content: '', thinking: '', tools: [], streaming: true });
        state.streaming = { runId: runId, sessionId: sid, active: true, stopping: false };
        state.pollToken++;
        renderSessions();
        renderMessages();
        renderPending();
        renderStatus();
        pollRun(runId, state.pollToken);
      } catch (_e) { /* run may have been cleaned up */ }
    }

    async function beginRun(runId, sessionId, userText, meta) {
      if (sessionId) state.currentSessionId = sessionId;
      if (userText) state.messages.push({ role: 'user', content: userText, skills: [] });
      state.messages.push({ role: 'assistant', content: '', thinking: '', tools: [], streaming: true, workflowLabel: meta && meta.workflowLabel });
      state.streaming = { runId: runId, sessionId: sessionId, active: true, stopping: false, workflowLabel: meta && meta.workflowLabel };
      state.pollToken++;
      renderMessages();
      renderStatus();
      renderPending();
      await refreshSessions();
      await refreshPendingForSession();
      pollRun(runId, state.pollToken);
    }

    async function send() {
      if (state.streaming && state.streaming.active) { notify('任务进行中', true); return; }
      if (state.sending) return;
      var text = textarea.value.trim();
      if (!text) { textarea.focus(); return; }
      state.sending = true;
      sendBtn.disabled = true;
      var context = {};
      try {
        var getContext = activeHook('getContext');
        if (getContext) {
          var ctx = await getContext();
          if (ctx && typeof ctx === 'object') context = ctx;
          else if (typeof ctx === 'string' && ctx.trim()) context = { text: ctx };
        }
      } catch (err) {
        notify('上下文获取失败：' + (err && err.message ? err.message : err), true);
        state.sending = false; sendBtn.disabled = false; return;
      }
      textarea.value = '';
      autoResize();
      closeMentions();
      try {
        var data = await request('POST', '/run', {
          message: text,
          session_id: state.currentSessionId || undefined,
          skills: Array.from(state.selectedSkills),
          context: context
        });
        var run = data.run || {};
        state.sending = false; sendBtn.disabled = false;
        if (!run.id) throw new Error('服务器未返回任务 ID');
        if (run.session_id) state.currentSessionId = run.session_id;
        await refreshSessions();
        beginRun(run.id, run.session_id || state.currentSessionId, text, null);
      } catch (err) {
        state.sending = false; sendBtn.disabled = false;
        textarea.value = text;
        autoResize();
        notify(err && err.message ? err.message : String(err), true);
        renderStatus();
      }
    }

    function onSendButton() { send(); }

    async function stopRun() {
      if (!state.streaming || !state.streaming.active || state.streaming.stopping) return;
      state.streaming.stopping = true;
      renderStatus();
      try {
        await request('POST', '/run/' + encodeURIComponent(state.streaming.runId) + '/cancel', {});
      } catch (err) {
        state.streaming.stopping = false;
        renderStatus();
        notify(err && err.message ? err.message : String(err), true);
      }
    }

    // ---------- workflows ----------
    function renderWorkflowRun() {
      workflowRunEl.innerHTML = '';
      var run = state.workflowRun;
      if (!run) return;
      var wrap = h('div', { class: 'sa-workflow-run' });
      var statusText = run.status === 'running' ? '运行中…' : (run.status === 'done' ? '已完成' : (run.status === 'cancelled' ? '已取消' : '失败'));
      var head = h('div', { class: 'sa-change-head' },
        h('div', { class: 'sa-change-title', text: '工作流：' + (run.workflowLabel || run.workflow_id || '') }),
        h('span', { class: 'sa-badge ' + (run.status === 'done' ? 'applied' : (run.status === 'running' ? 'proposed' : 'failed')), text: statusText })
      );
      wrap.appendChild(head);
      if (run.error) wrap.appendChild(h('div', { class: 'sa-change-error', text: run.error }));
      var lines = (run.events || []).map(function (ev) {
        if (typeof ev === 'string') return ev;
        if (ev && typeof ev === 'object') return ev.message || ev.text || ev.type || JSON.stringify(ev);
        return String(ev);
      });
      if (lines.length) wrap.appendChild(h('div', { class: 'sa-workflow-events', text: lines.slice(-40).join('\n') }));
      if (run.status === 'done' && run.result && Object.keys(run.result).length) {
        var resultText = run.result.message || JSON.stringify(run.result, null, 2);
        wrap.appendChild(h('div', { class: 'sa-workflow-events', text: String(resultText).slice(0, 2000) }));
      }
      var actions = h('div', { class: 'sa-change-actions' });
      if (run.status === 'running') {
        actions.appendChild(h('button', { class: 'sa-btn small danger', type: 'button', onclick: function () { cancelWorkflowRun(run); } }, '取消工作流'));
      } else {
        actions.appendChild(h('button', { class: 'sa-btn small ghost', type: 'button', onclick: function () { state.workflowRun = null; renderWorkflowRun(); } }, '关闭'));
      }
      wrap.appendChild(actions);
      workflowRunEl.appendChild(wrap);
    }

    async function pollWorkflowRun(runId, token) {
      while (!state.destroyed && state.workflowToken === token && state.workflowRun && state.workflowRun.id === runId) {
        var run = state.workflowRun;
        try {
          var data = await request('GET', '/workflows/runs/' + encodeURIComponent(runId));
          if (state.workflowToken !== token) return;
          var latest = data.run || {};
          state.workflowRun = Object.assign({}, run, latest, { workflowLabel: run.workflowLabel, events: latest.events || run.events || [] });
          renderWorkflowRun();
          if (latest.status && latest.status !== 'running') break;
        } catch (err) {
          if (state.workflowToken !== token) return;
          state.workflowRun.error = err && err.message ? err.message : String(err);
          state.workflowRun.status = 'error';
          renderWorkflowRun();
          break;
        }
        await sleep(400);
      }
      if (state.workflowToken === token) {
        await Promise.all([refreshUndoState(), refreshSessions()]);
        if (state.currentSessionId) await refreshPendingForSession();
        var hook = activeHook('onWorkflowFinished');
        if (hook) { try { hook(state.workflowRun); } catch (_e) { /* ignore */ } }
      }
    }

    async function cancelWorkflowRun(run) {
      try {
        await request('POST', '/workflows/runs/' + encodeURIComponent(run.id) + '/cancel', {});
      } catch (err) { notify(err && err.message ? err.message : String(err), true); }
    }

    function launchWorkflowById(workflowId, args) {
      var wf = (state.workflows || []).filter(function (item) { return item.id === workflowId; })[0] || { id: workflowId, label: workflowId, kind: 'ai' };
      return launchWorkflow(wf, args || {});
    }

    async function launchWorkflow(wf, args) {
      try {
        var context = {};
        var contextHook = activeHook('getContext');
        if (contextHook) {
          try {
            var current = await contextHook();
            if (current && typeof current === 'object' && !Array.isArray(current)) context = current;
          } catch (_e) { /* 上下文收集失败不阻断工作流启动 */ }
        }
        var data = await request('POST', '/workflows/' + encodeURIComponent(wf.id) + '/run', { args: args || {}, session_id: state.currentSessionId || '', context: context });
        var hook = activeHook('onWorkflowStarted');
        if (hook) { try { hook(wf, args, data); } catch (_e) { /* ignore */ } }
        if (data.kind === 'ai' && data.run && data.run.id) {
          var display = (args && (args.message || args.prompt)) || ('执行工作流：' + (wf.label || wf.id));
          await beginRun(data.run.id, data.run.session_id || state.currentSessionId, display, { workflowLabel: wf.label || wf.id });
          await refreshUndoState();
        } else if (data.run && data.run.id) {
          state.workflowToken++;
          state.workflowRun = {
            id: data.run.id, workflow_id: wf.id, workflowLabel: wf.label || wf.id,
            status: 'running', events: [], result: {}, error: ''
          };
          renderWorkflowRun();
          pollWorkflowRun(data.run.id, state.workflowToken);
        }
      } catch (err) {
        notify(err && err.message ? err.message : String(err), true);
      }
    }

    function openWorkflow(wf) {
      var schema = wf.inputSchema || {};
      var props = schema.properties || {};
      var keys = Object.keys(props);
      if (!keys.length && wf.kind !== 'ai') { launchWorkflow(wf, {}); return; }
      openWorkflowForm(wf, schema);
    }

    function openWorkflowForm(wf, schema) {
      var props = (schema && schema.properties) || {};
      var required = (schema && schema.required) || [];
      var fields = {};
      var form = h('div', { class: 'sa-field-list', style: { display: 'flex', 'flex-direction': 'column', gap: '9px' } });
      Object.keys(props).forEach(function (key) {
        var prop = props[key] || {};
        var label = (prop.title || key) + (required.indexOf(key) >= 0 ? ' *' : '');
        var input;
        if (prop.type === 'boolean') {
          input = h('input', { type: 'checkbox', checked: !!prop.default });
        } else if (Array.isArray(prop.enum) && prop.enum.length) {
          input = h('select', null);
          prop.enum.forEach(function (value) {
            var opt = h('option', { value: String(value), text: String(value) });
            if (value === prop.default) opt.selected = true;
            input.appendChild(opt);
          });
        } else if (prop.type === 'number' || prop.type === 'integer') {
          input = h('input', { type: 'number', value: prop.default != null ? String(prop.default) : '' });
        } else if (prop.type === 'object' || prop.type === 'array') {
          input = h('textarea', { placeholder: prop.description || ('JSON 格式') });
        } else {
          input = h('input', { type: 'text', value: prop.default != null ? String(prop.default) : '', placeholder: prop.description || '' });
        }
        fields[key] = { input: input, prop: prop };
        var field = h('div', { class: 'sa-field' + (prop.type === 'boolean' ? ' sa-field-inline' : '') }, h('label', { text: label }), input);
        if (prop.description && prop.type !== 'boolean' && prop.type !== 'string') field.appendChild(h('div', { class: 'sa-change-summary', text: prop.description }));
        form.appendChild(field);
      });
      var messageInput = null;
      if (wf.kind === 'ai') {
        messageInput = h('textarea', { placeholder: '补充说明（可选）' });
        form.appendChild(h('div', { class: 'sa-field' }, h('label', { text: '补充说明' }), messageInput));
      }
      var errorEl = h('div', { class: 'sa-change-error' });
      var cancelBtn = h('button', { class: 'sa-btn', type: 'button', onclick: closeModal }, '取消');
      var okBtn = h('button', { class: 'sa-btn primary', type: 'button' }, '开始');
      var modal = h('div', { class: 'sa-modal' },
        h('h3', { text: wf.label || wf.id }),
        wf.description ? h('div', { class: 'sa-change-summary', text: wf.description }) : null,
        form, errorEl,
        h('div', { class: 'sa-modal-actions' }, cancelBtn, okBtn)
      );
      okBtn.addEventListener('click', function () {
        var args = {};
        try {
          Object.keys(fields).forEach(function (key) {
            var item = fields[key];
            var input = item.input;
            var value;
            if (item.prop.type === 'boolean') value = !!input.checked;
            else if (item.prop.type === 'number' || item.prop.type === 'integer') {
              value = input.value === '' ? undefined : Number(input.value);
              if (value !== undefined && Number.isNaN(value)) throw new Error('「' + key + '」必须是数字');
            } else if (item.prop.type === 'object' || item.prop.type === 'array') {
              value = input.value.trim() ? JSON.parse(input.value) : (item.prop.type === 'array' ? [] : {});
            } else value = input.value.trim();
            if (required.indexOf(key) >= 0 && (value === '' || value === undefined || value === null)) {
              throw new Error('缺少必填项「' + (item.prop.title || key) + '」');
            }
            if (value !== '' && value !== undefined) args[key] = value;
          });
          if (messageInput && messageInput.value.trim()) args.message = messageInput.value.trim();
        } catch (err) {
          errorEl.textContent = err && err.message ? err.message : String(err);
          return;
        }
        closeModal();
        launchWorkflow(wf, args);
      });
      openModal(modal);
    }

    // ---------- modal / settings ----------
    function openModal(modalNode) {
      modalHost.innerHTML = '';
      var backdrop = h('div', { class: 'sa-modal-backdrop', onmousedown: function (ev) { if (ev.target === backdrop) closeModal(); } }, modalNode);
      modalHost.appendChild(backdrop);
      state.modal = backdrop;
    }
    function closeModal() {
      modalHost.innerHTML = '';
      state.modal = null;
    }

    async function openSettings() {
      try {
        var data = await request('GET', '/config');
        var current = data.config || {};
        var backendSel = h('select', null,
          h('option', { value: 'qoder', text: 'Qoder' }),
          h('option', { value: 'claude', text: 'Claude' })
        );
        backendSel.value = current.backend || 'qoder';
        var modelInput = h('input', { type: 'text', value: current.model || '', placeholder: 'deepseek-flash' });
        var effortSel = h('select', null);
        var effortLabels = { low: '低', medium: '中', high: '高', xhigh: '很高', max: '最高', ultracode: '极致', auto: '自动' };
        ['low', 'medium', 'high', 'xhigh', 'max', 'ultracode', 'auto'].forEach(function (v) {
          var opt = h('option', { value: v, text: effortLabels[v] || v });
          if ((current.reasoning_effort || 'high') === v) opt.selected = true;
          effortSel.appendChild(opt);
        });
        var turnsInput = h('input', { type: 'number', min: '0', max: '10000', value: String(current.max_turns != null ? current.max_turns : 100) });
        var errorEl = h('div', { class: 'sa-change-error' });
        var saveBtn = h('button', { class: 'sa-btn primary', type: 'button' }, '保存');
        saveBtn.addEventListener('click', async function () {
          errorEl.textContent = '';
          saveBtn.disabled = true;
          try {
            var payload = {
              backend: backendSel.value, model: modelInput.value.trim(),
              reasoning_effort: effortSel.value, max_turns: Number(turnsInput.value)
            };
            var saved = await request('POST', '/config', payload);
            state.backend = saved.backend || state.backend;
            if (saved.config) state.backend.model = saved.config.model || '';
            closeModal();
            renderStatus();
            notify('设置已保存');
            await refreshAll();
          } catch (err) {
            errorEl.textContent = err && err.message ? err.message : String(err);
          } finally { saveBtn.disabled = false; }
        });
        var modal = h('div', { class: 'sa-modal' },
          h('h3', { text: '设置' }),
          h('div', { class: 'sa-field' }, h('label', { text: '引擎' }), backendSel),
          h('div', { class: 'sa-field' }, h('label', { text: '模型' }), modelInput),
          h('div', { class: 'sa-field' }, h('label', { text: '推理强度' }), effortSel),
          h('div', { class: 'sa-field' }, h('label', { text: '最大轮数' }), turnsInput),
          errorEl,
          h('div', { class: 'sa-modal-actions' }, h('button', { class: 'sa-btn', type: 'button', onclick: closeModal }, '取消'), saveBtn)
        );
        openModal(modal);
      } catch (err) {
        notify(err && err.message ? err.message : String(err), true);
      }
    }

    // ---------- mentions ----------
    function closeMentions() {
      state.mention.open = false;
      mentionsEl.classList.remove('open');
      mentionsEl.innerHTML = '';
    }
    function renderMentions() {
      var m = state.mention;
      mentionsEl.innerHTML = '';
      if (!m.open || !m.items.length) { mentionsEl.classList.remove('open'); return; }
      m.items.slice(0, 20).forEach(function (path, index) {
        var item = h('div', { class: 'sa-mention-item' + (index === m.index ? ' active' : ''), text: path });
        item.addEventListener('mousedown', function (ev) { ev.preventDefault(); pickMention(path); });
        mentionsEl.appendChild(item);
      });
      mentionsEl.classList.add('open');
    }
    function updateMentions() {
      var cursor = textarea.selectionStart || 0;
      var before = textarea.value.slice(0, cursor);
      var match = before.match(/(^|\s)@([^\s@]*)$/);
      if (!match) { closeMentions(); return; }
      var query = match[2].toLowerCase();
      var start = cursor - match[2].length - 1;
      var files = (state.files || []).filter(function (path) { return !query || path.toLowerCase().indexOf(query) >= 0; });
      state.mention = { open: files.length > 0, start: start, end: cursor, items: files.slice(0, 40), index: 0 };
      renderMentions();
    }
    function pickMention(path) {
      var m = state.mention;
      var value = textarea.value;
      var insert = '@' + path + ' ';
      textarea.value = value.slice(0, m.start) + insert + value.slice(m.end);
      var pos = m.start + insert.length;
      textarea.selectionStart = textarea.selectionEnd = pos;
      closeMentions();
      autoResize();
      textarea.focus();
    }

    function autoResize() {
      textarea.style.height = 'auto';
      var next = Math.min(Math.max(textarea.scrollHeight || 24, 24), 168);
      textarea.style.height = next + 'px';
    }

    // ---------- events ----------
    textarea.addEventListener('input', function (ev) {
      updateMentions();
      autoResize();
      if (ev.isComposing) return;
    });
    root.addEventListener('click', function (ev) {
      if (historyPanel.classList.contains('open') && !historyWrap.contains(ev.target)) closeHistory();
    });
    textarea.addEventListener('keydown', function (ev) {
      if (ev.isComposing || ev.keyCode === 229) return;
      var m = state.mention;
      if (m.open && m.items.length) {
        if (ev.key === 'ArrowDown') { ev.preventDefault(); m.index = (m.index + 1) % Math.min(20, m.items.length); renderMentions(); return; }
        if (ev.key === 'ArrowUp') { ev.preventDefault(); m.index = (m.index - 1 + Math.min(20, m.items.length)) % Math.min(20, m.items.length); renderMentions(); return; }
        if (ev.key === 'Enter' || ev.key === 'Tab') { ev.preventDefault(); pickMention(m.items[m.index]); return; }
        if (ev.key === 'Escape') { ev.preventDefault(); closeMentions(); return; }
      }
      if (ev.key === 'Enter' && !ev.shiftKey) {
        ev.preventDefault();
        send();
      }
    });
    textarea.addEventListener('blur', function () { setTimeout(closeMentions, 150); });
    root.addEventListener('keydown', function (ev) {
      if (ev.key === 'Escape' && state.modal) { ev.preventDefault(); closeModal(); }
    });

    // ---------- data loading ----------
    async function refreshAll() {
      try {
        var results = await Promise.all([
          request('GET', '/status'),
          request('GET', '/completion'),
          request('GET', '/sessions'),
          request('GET', '/undo-state')
        ]);
        var status = results[0] || {};
        var completion = results[1] || {};
        var sessions = results[2] || {};
        var undo = results[3] || {};
        state.project = status.project || {};
        state.backend = status.backend || sessions.backend || state.backend;
        state.skills = status.skills || completion.skill_details || [];
        state.workflows = status.workflows || [];
        state.files = completion.files || [];
        state.sessions = sessions.sessions || [];
        state.running = !!status.running;
        state.activeRunId = status.active_run || sessions.active_run || '';
        state.connected = true;
        state.undoState = undo;
        renderWorkflows();
        renderSessions();
        renderStatus();
        renderPending();
        await refreshUndoState();
        if (state.activeRunId) {
          if (!state.streaming || state.streaming.runId !== state.activeRunId) await resumeActiveRun(state.activeRunId);
        }
      } catch (err) {
        state.connected = false;
        state.sessionsLoaded = true;
        renderStatus();
        statusEl.textContent = '未连接';
        statusEl.parentElement.title = err && err.message ? err.message : '';
      }
    }

    function refresh() {
      return Promise.all([refreshAll(), refreshUndoState()]);
    }

    renderMessages();
    renderStatus();
    renderSessions();
    renderWorkflows();
    renderWorkflowRun();
    refresh();

    function createFloatingUi() {
      var cfg = floatingCfg;
      var storageKey = String(cfg.storageKey || ('shareagent:floating:' + (options.title || 'default')));
      var minW = Math.max(280, Number(cfg.minWidth) || 320);
      var minH = Math.max(320, Number(cfg.minHeight) || 400);
      var defaultW = Math.max(minW, Number(cfg.width) || 400);
      var defaultH = Math.max(minH, Number(cfg.height) || 640);
      var panel = h('div', { class: 'sa-float-panel' + extraClass, role: 'dialog', 'aria-label': 'AI助手', style: { display: 'none' } });
      var launcher = null;
      if (cfg.launcher !== false) {
        launcher = h('button', {
          class: 'sa-float-launcher' + extraClass, type: 'button',
          title: 'AI助手',
          'aria-label': 'AI助手'
        }, iconNode('sparkles'));
        launcher.addEventListener('click', function () { open(); });
        (document.body || document.documentElement).appendChild(launcher);
      }
      var resizeHandle = cfg.resizable !== false ? h('div', { class: 'sa-float-resize', title: '拖动调整窗口大小', 'aria-hidden': 'true' }) : null;
      var openState = false;
      var resizing = false;
      var current = null;

      function isMobile() {
        return !!(global.matchMedia && global.matchMedia('(max-width: 720px)').matches);
      }
      function viewport() {
        return {
          w: global.innerWidth || document.documentElement.clientWidth || 1280,
          h: global.innerHeight || document.documentElement.clientHeight || 800
        };
      }
      function area() {
        var vp = viewport();
        var raw = { left: 0, top: 0, right: vp.w, bottom: vp.h };
        var pad = 8;
        var spec = cfg.bounds;
        if (spec) {
          try {
            var node = typeof spec === 'function' ? spec() : (typeof spec === 'string' ? document.querySelector(spec) : spec);
            var box = node && typeof node.getBoundingClientRect === 'function' ? node.getBoundingClientRect() : null;
            if (box && box.width >= minW + 24 && box.height >= minH + 24) {
              raw = { left: box.left, top: box.top, right: box.right, bottom: box.bottom };
              pad = 12;
            }
          } catch (_e) { /* ignore invalid bounds */ }
        }
        return {
          left: raw.left + pad, top: raw.top + pad,
          right: raw.right - pad, bottom: raw.bottom - pad,
          width: Math.max(0, raw.right - raw.left - pad * 2),
          height: Math.max(0, raw.bottom - raw.top - pad * 2)
        };
      }
      function clampRect(raw) {
        var region = area();
        var maxW = Math.max(minW, region.width);
        var maxH = Math.max(minH, region.height);
        var width = Math.min(Math.max(Number(raw && raw.width) || defaultW, minW), maxW);
        var height = Math.min(Math.max(Number(raw && raw.height) || defaultH, minH), maxH);
        var x = raw && raw.x != null ? Number(raw.x) : NaN;
        var y = raw && raw.y != null ? Number(raw.y) : NaN;
        if (!isFinite(x)) x = region.right - width;
        if (!isFinite(y)) y = region.top + 16;
        x = Math.min(Math.max(x, region.left), Math.max(region.left, region.right - width));
        y = Math.min(Math.max(y, region.top), Math.max(region.top, region.bottom - height));
        return { x: Math.round(x), y: Math.round(y), width: Math.round(width), height: Math.round(height) };
      }
      function loadRect() {
        try {
          var raw = JSON.parse(global.localStorage.getItem(storageKey) || 'null');
          if (raw && typeof raw === 'object') return raw;
        } catch (_e) { /* ignore */ }
        return null;
      }
      function saveRect() {
        try { if (current) global.localStorage.setItem(storageKey, JSON.stringify(current)); } catch (_e) { /* ignore */ }
      }
      function readRect() {
        if (!current) current = clampRect(loadRect());
        return current;
      }
      function applyRect() {
        if (!current) return;
        if (isMobile()) {
          panel.classList.add('sa-float-mobile');
          panel.style.left = ''; panel.style.top = ''; panel.style.width = ''; panel.style.height = '';
          return;
        }
        panel.classList.remove('sa-float-mobile');
        panel.style.left = current.x + 'px';
        panel.style.top = current.y + 'px';
        panel.style.width = current.width + 'px';
        panel.style.height = current.height + 'px';
      }
      function open() {
        current = clampRect(current || loadRect());
        applyRect();
        openState = true;
        panel.style.display = 'flex';
        if (launcher) launcher.style.display = 'none';
        document.addEventListener('keydown', onFloatKeyDown);
        var hook = activeHook('onFloatOpen');
        if (hook) { try { hook(); } catch (_e) { /* ignore */ } }
      }
      function close() {
        openState = false;
        panel.style.display = 'none';
        if (launcher) launcher.style.display = 'inline-flex';
        document.removeEventListener('keydown', onFloatKeyDown);
        var hook = activeHook('onFloatClose');
        if (hook) { try { hook(); } catch (_e) { /* ignore */ } }
      }
      function onFloatKeyDown(ev) {
        if (ev.key !== 'Escape' || !openState || ev.defaultPrevented || state.modal) return;
        if (document.querySelector('dialog[open], .sa-dialog-backdrop')) return;
        close();
      }
      function toggle() { if (openState) close(); else open(); }
      function onResize() {
        if (!current) return;
        if (isMobile()) { applyRect(); return; }
        var region = area();
        current.width = Math.min(current.width, Math.max(minW, region.width));
        current.height = Math.min(current.height, Math.max(minH, region.height));
        current = clampRect(current);
        applyRect();
      }
      function onHeaderPointerDown(ev) {
        if (!openState || isMobile()) return;
        if (ev.button != null && ev.button !== 0) return;
        var target = ev.target;
        if (target && target.closest && target.closest('button,select,input,textarea,a,summary,[data-sa-no-drag]')) return;
        var rect = readRect();
        var startX = ev.clientX;
        var startY = ev.clientY;
        var originX = rect.x;
        var originY = rect.y;
        var moved = false;
        function move(e) {
          var region = area();
          var nx = originX + (e.clientX - startX);
          var ny = originY + (e.clientY - startY);
          nx = Math.min(Math.max(nx, region.left), Math.max(region.left, region.right - rect.width));
          ny = Math.min(Math.max(ny, region.top), Math.max(region.top, region.bottom - rect.height));
          rect.x = Math.round(nx);
          rect.y = Math.round(ny);
          if (Math.abs(e.clientX - startX) > 2 || Math.abs(e.clientY - startY) > 2) moved = true;
          panel.style.left = rect.x + 'px';
          panel.style.top = rect.y + 'px';
        }
        function up() {
          document.removeEventListener('pointermove', move);
          document.removeEventListener('pointerup', up);
          document.removeEventListener('pointercancel', up);
          if (moved) saveRect();
          panel.classList.remove('sa-dragging');
        }
        panel.classList.add('sa-dragging');
        document.addEventListener('pointermove', move);
        document.addEventListener('pointerup', up);
        document.addEventListener('pointercancel', up);
        ev.preventDefault();
      }
      function onResizePointerDown(ev) {
        if (isMobile() || resizing) return;
        if (ev.button != null && ev.button !== 0) return;
        resizing = true;
        var rect = readRect();
        var startX = ev.clientX;
        var startY = ev.clientY;
        var originW = rect.width;
        var originH = rect.height;
        function move(e) {
          var region = area();
          var maxW = Math.max(minW, region.right - rect.x);
          var maxH = Math.max(minH, region.bottom - rect.y);
          rect.width = Math.round(Math.min(Math.max(originW + (e.clientX - startX), minW), maxW));
          rect.height = Math.round(Math.min(Math.max(originH + (e.clientY - startY), minH), maxH));
          panel.style.width = rect.width + 'px';
          panel.style.height = rect.height + 'px';
        }
        function up() {
          resizing = false;
          document.removeEventListener('pointermove', move);
          document.removeEventListener('pointerup', up);
          document.removeEventListener('pointercancel', up);
          saveRect();
          panel.classList.remove('sa-resizing');
        }
        panel.classList.add('sa-resizing');
        document.addEventListener('pointermove', move);
        document.addEventListener('pointerup', up);
        document.addEventListener('pointercancel', up);
        ev.preventDefault();
        ev.stopPropagation();
      }
      header.addEventListener('pointerdown', onHeaderPointerDown);
      if (resizeHandle) resizeHandle.addEventListener('pointerdown', onResizePointerDown);
      global.addEventListener('resize', onResize);
      function mount(node) {
        panel.appendChild(node);
        if (resizeHandle) panel.appendChild(resizeHandle);
        (document.body || document.documentElement).appendChild(panel);
        var stored = loadRect();
        var shouldOpen = cfg.defaultOpen === true || (cfg.defaultOpen !== false && stored === null);
        if (shouldOpen) open();
        else {
          readRect();
          if (launcher) launcher.style.display = 'inline-flex';
        }
      }
      function destroy() {
        global.removeEventListener('resize', onResize);
        if (panel.parentNode) panel.parentNode.removeChild(panel);
        if (launcher && launcher.parentNode) launcher.parentNode.removeChild(launcher);
      }
      return {
        mount: mount, open: open, close: close, toggle: toggle,
        isOpen: function () { return openState; },
        destroy: destroy,
        getRect: function () { return current ? Object.assign({}, current) : null; }
      };
    }

    var activeDialog = null;
    var dialogKeyHandler = null;

    function closeDialog() {
      if (dialogKeyHandler) {
        document.removeEventListener('keydown', dialogKeyHandler);
        dialogKeyHandler = null;
      }
      if (activeDialog && activeDialog.parentNode) activeDialog.parentNode.removeChild(activeDialog);
      activeDialog = null;
    }

    function openDialog(dialogOptions) {
      dialogOptions = dialogOptions || {};
      closeDialog();
      var backdrop = h('div', { class: 'sa-dialog-backdrop' + extraClass });
      var titleText = String(dialogOptions.title || '');
      var closeBtn = h('button', {
        class: 'sa-icon-btn', type: 'button', title: '关闭', 'aria-label': '关闭',
        onclick: closeDialog
      }, iconNode('close'));
      var head = h('div', { class: 'sa-dialog-head' },
        h('div', { class: 'sa-dialog-title', text: titleText }),
        closeBtn
      );
      var body = h('div', { class: 'sa-dialog-body' });
      if (dialogOptions.content != null) {
        if (typeof dialogOptions.content === 'string') body.appendChild(document.createTextNode(dialogOptions.content));
        else body.appendChild(dialogOptions.content);
      }
      var dialog = h('div', {
        class: 'sa-dialog' + (dialogOptions.className ? ' ' + String(dialogOptions.className) : ''),
        role: 'dialog', 'aria-modal': 'true', 'aria-label': titleText || '对话框'
      }, head, body);
      if (Array.isArray(dialogOptions.actions) && dialogOptions.actions.length) {
        var actions = h('div', { class: 'sa-dialog-actions' });
        dialogOptions.actions.forEach(function (action) {
          if (!action || !action.label) return;
          actions.appendChild(h('button', {
            class: 'sa-btn' + (action.primary ? ' primary' : '') + (action.danger ? ' danger' : ''),
            type: 'button',
            onclick: function () {
              if (typeof action.onClick === 'function') return action.onClick({ close: closeDialog, dialog: dialog });
              closeDialog();
            }
          }, action.label));
        });
        if (actions.childNodes.length) dialog.appendChild(actions);
      }
      backdrop.appendChild(dialog);
      backdrop.addEventListener('mousedown', function (ev) { if (ev.target === backdrop) closeDialog(); });
      document.body.appendChild(backdrop);
      activeDialog = backdrop;
      dialogKeyHandler = function (ev) { if (ev.key === 'Escape') { ev.preventDefault(); closeDialog(); } };
      document.addEventListener('keydown', dialogKeyHandler);
      return { close: closeDialog, dialog: dialog, body: body };
    }

    function focusInput() {
      try { textarea.focus(); } catch (_e) { /* ignore */ }
    }

    function setInput(text, opts) {
      textarea.value = String(text == null ? '' : text);
      autoResize();
      closeMentions();
      if (!opts || opts.focus !== false) focusInput();
      if (opts && opts.send) return send();
      return textarea.value;
    }

    function selectSkill(name, selected) {
      var key = String(name || '').trim();
      if (!key) return false;
      var active = selected !== false;
      if (active) state.selectedSkills.add(key); else state.selectedSkills.delete(key);
      return state.selectedSkills.has(key);
    }

    function getPendingCount() {
      var count = 0;
      state.pendingChanges.forEach(function (change) {
        if (change && (change.status === 'proposed' || change.status === 'failed')) count++;
      });
      return count;
    }

    function getStatus() {
      return {
        connected: !!state.connected,
        running: !!(state.streaming && state.streaming.active),
        streaming: !!(state.streaming && state.streaming.active),
        sessionId: state.currentSessionId || '',
        pendingCount: getPendingCount(),
        workflowRunning: !!(state.workflowRun && state.workflowRun.status === 'running'),
        workflowId: state.workflowRun ? (state.workflowRun.workflow_id || '') : '',
        skills: Array.from(state.selectedSkills),
        backend: state.backend
      };
    }

    var api = {
      version: VERSION,
      root: root,
      state: state,
      refresh: refresh,
      newChat: newChat,
      loadSession: loadSession,
      sendMessage: send,
      runWorkflow: launchWorkflowById,
      refreshPending: refreshPendingForSession,
      getSessionId: function () { return state.currentSessionId; },
      getStatus: getStatus,
      getPendingCount: getPendingCount,
      focusInput: focusInput,
      setInput: setInput,
      selectSkill: selectSkill,
      openDialog: openDialog,
      closeDialog: closeDialog,
      setContext: function (ctx) {
        return request('POST', '/context', ctx || {});
      },
      notify: notify,
      isFloating: !!floatUi,
      open: function () { if (floatUi) floatUi.open(); },
      close: function () { if (floatUi) floatUi.close(); },
      toggle: function () { if (floatUi) floatUi.toggle(); },
      isOpen: function () { return !!(floatUi && floatUi.isOpen()); },
      getFloatingRect: function () { return floatUi ? floatUi.getRect() : null; },
      destroy: function () {
        state.destroyed = true;
        state.pollToken++;
        state.workflowToken++;
        closeDialog();
        if (floatUi) floatUi.destroy();
        else if (root.parentNode) root.parentNode.removeChild(root);
      }
    };
    return api;
  }

  global.ShareAgent = { version: VERSION, mount: mount, escapeHtml: escapeHtml, mdToHtml: mdToHtml, diffNode: diffNode, proposalPreviewNode: proposalPreviewNode };
})(typeof window !== 'undefined' ? window : this);
