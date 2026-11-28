import Foundation

/// The upload page served at "/". Self-contained HTML/CSS/JS, bilingual (en / zh-Hant),
/// with drag-and-drop, multi-file selection, per-file and overall progress, speed and ETA.
enum WebPage {
    static let data = Data(html.utf8)

    static let html = #"""
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="color-scheme" content="light dark">
<title>LAN Transfer</title>
<style>
:root{--bg:#f2f2f7;--card:#ffffff;--text:#1c1c1e;--sub:#6e6e73;--accent:#007aff;--accent-soft:rgba(0,122,255,.08);--border:#d1d1d6;--ok:#34c759;--err:#ff3b30;--track:#e5e5ea;--shadow:0 1px 2px rgba(0,0,0,.05),0 8px 24px rgba(0,0,0,.06)}
@media (prefers-color-scheme:dark){:root{--bg:#000000;--card:#1c1c1e;--text:#f5f5f7;--sub:#98989f;--accent:#0a84ff;--accent-soft:rgba(10,132,255,.14);--border:#3a3a3c;--ok:#30d158;--err:#ff453a;--track:#2c2c2e;--shadow:none}}
*{box-sizing:border-box}
html,body{margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang TC","Microsoft JhengHei","Noto Sans TC",Roboto,"Helvetica Neue",Arial,sans-serif;background:var(--bg);color:var(--text);-webkit-font-smoothing:antialiased;min-height:100vh;line-height:1.45}
.wrap{max-width:860px;margin:0 auto;padding:28px 20px 48px}
header{display:flex;align-items:center;justify-content:space-between;gap:16px;margin-bottom:24px}
.brand{display:flex;align-items:center;gap:14px;min-width:0}
.logo{width:48px;height:48px;border-radius:12px;background:linear-gradient(135deg,#0a84ff,#5e5ce6);display:flex;align-items:center;justify-content:center;color:#fff;flex:none}
h1{font-size:22px;margin:0;font-weight:700;letter-spacing:-.01em}
.sub{color:var(--sub)}
.small{font-size:13px}
.lang{appearance:none;-webkit-appearance:none;border:1px solid var(--border);background:var(--card);color:var(--text);border-radius:999px;padding:8px 14px;font:inherit;font-size:14px;font-weight:600;cursor:pointer;display:flex;align-items:center;gap:6px;flex:none}
.lang:hover{border-color:var(--accent);color:var(--accent)}
.card{background:var(--card);border-radius:16px;box-shadow:var(--shadow);padding:18px 20px;margin-bottom:16px}
.drop{border:2px dashed var(--border);border-radius:20px;background:var(--card);padding:44px 24px;text-align:center;transition:border-color .2s,background .2s;cursor:pointer;margin-bottom:16px;user-select:none}
.drop:hover,.drop.active{border-color:var(--accent);background:var(--accent-soft)}
.drop-icon{width:60px;height:60px;margin:0 auto 10px;color:var(--accent);display:block}
.drop-title{font-size:20px;font-weight:600;margin:0 0 6px}
.drop p{margin:0 0 6px}
.primary{appearance:none;-webkit-appearance:none;border:0;background:var(--accent);color:#fff;font:inherit;font-weight:600;font-size:16px;padding:12px 26px;border-radius:12px;cursor:pointer;margin-top:12px}
.primary:hover{filter:brightness(1.08)}
.row{display:flex;justify-content:space-between;align-items:baseline;gap:12px}
.bar{height:8px;background:var(--track);border-radius:999px;overflow:hidden;margin:10px 0 8px}
.bar>div{height:100%;width:0;background:var(--accent);border-radius:999px;transition:width .25s linear}
.bar.ok>div{background:var(--ok)}
.bar.err>div{background:var(--err)}
.list-head{display:flex;justify-content:space-between;align-items:center;margin-bottom:4px;font-weight:600}
.link{appearance:none;-webkit-appearance:none;background:none;border:0;color:var(--accent);font:inherit;font-size:14px;cursor:pointer;padding:2px 4px;white-space:nowrap}
.link:hover{text-decoration:underline}
ul{list-style:none;margin:0;padding:0}
li{padding:12px 0;border-top:1px solid var(--border)}
li:first-child{border-top:0}
.name{font-weight:500;word-break:break-all}
.meta{font-size:13px;color:var(--sub);display:flex;gap:10px;flex-wrap:wrap;margin-top:2px}
.st-done{color:var(--ok)}
.st-failed{color:var(--err)}
.item-bar{height:4px;margin:8px 0 0}
.hidden{display:none!important}
.overlay{position:fixed;inset:0;background:rgba(0,122,255,.14);-webkit-backdrop-filter:blur(3px);backdrop-filter:blur(3px);display:flex;align-items:center;justify-content:center;z-index:10;pointer-events:none}
.overlay div{background:var(--card);color:var(--accent);font-size:22px;font-weight:700;padding:24px 36px;border-radius:20px;box-shadow:var(--shadow);border:2px dashed var(--accent)}
.toast{position:fixed;left:50%;bottom:24px;transform:translateX(-50%);background:rgba(28,28,30,.94);color:#fff;padding:12px 18px;border-radius:12px;font-size:14px;z-index:20;max-width:90vw;text-align:center}
footer{text-align:center;margin-top:24px}
</style>
</head>
<body>
<div class="wrap">
<header>
<div class="brand">
<div class="logo"><svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v12"/><path d="M7 10l5 5 5-5"/><path d="M5 21h14"/></svg></div>
<div style="min-width:0"><h1 data-i18n="title">LAN Transfer</h1><div class="sub small" id="device"></div></div>
</div>
<button class="lang" id="langBtn" type="button"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><path d="M2 12h20"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg><span id="langLabel"></span></button>
</header>
<input type="file" id="picker" multiple hidden>
<section class="drop" id="drop">
<svg class="drop-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M16 16l-4-4-4 4"/><path d="M12 12v9"/><path d="M20.39 18.39A5 5 0 0 0 18 9h-1.26A8 8 0 1 0 3 16.3"/></svg>
<p class="drop-title" data-i18n="dropTitle"></p>
<p class="sub" data-i18n="dropSub"></p>
<button class="primary" id="chooseBtn" type="button" data-i18n="choose"></button>
<p class="sub small" id="free" style="margin-top:14px"></p>
</section>
<section class="card hidden" id="summary">
<div class="row"><strong id="sumTitle"></strong><span class="sub small" id="sumSpeed"></span></div>
<div class="bar" id="sumBarWrap"><div id="sumBar"></div></div>
<div class="row sub small"><span id="sumBytes"></span><span id="sumEta"></span></div>
</section>
<section class="card hidden" id="listCard">
<div class="list-head"><span data-i18n="queue"></span><button class="link" id="clearBtn" type="button" data-i18n="clear"></button></div>
<ul id="items"></ul>
</section>
<footer class="sub small" data-i18n="foot"></footer>
</div>
<div class="overlay hidden" id="overlay"><div data-i18n="dropHere"></div></div>
<div class="toast hidden" id="toast"></div>
<script>
(function () {
  'use strict';

  var I18N = {
    'en': {
      title: 'LAN Transfer',
      dropTitle: 'Drag & drop files here',
      dropSub: 'or choose files from this computer. They are sent straight to your iPhone over the local network.',
      choose: 'Choose Files',
      dropHere: 'Drop files to upload',
      queue: 'Transfers',
      clear: 'Clear finished',
      waiting: 'Waiting',
      uploading: 'Uploading',
      done: 'Done',
      failed: 'Failed',
      retry: 'Retry',
      cancel: 'Cancel',
      canceled: 'Canceled',
      free: 'Free space on iPhone: {0}',
      summary: 'Uploading {0} of {1} files',
      allDone: 'All transfers complete',
      someFailed: '{0} file(s) failed',
      eta: '{0} left',
      savedAs: 'saved as “{0}”',
      noSpace: 'Not enough free space on the iPhone',
      connLost: 'Connection lost. Make sure the app is open and the server is running.',
      folderSkipped: 'Folders can’t be uploaded. Please select the files inside instead.',
      leaveWarning: 'Uploads are still in progress.',
      foot: 'Keep the LAN Transfer app open on your iPhone while uploading.',
      switchTo: '繁體中文',
      switchTitle: 'Switch language'
    },
    'zh-Hant': {
      title: '區網傳輸',
      dropTitle: '將檔案拖放到這裡',
      dropSub: '或從這台電腦選擇檔案。檔案會透過區域網路直接傳送到你的 iPhone。',
      choose: '選擇檔案',
      dropHere: '放開即可上傳',
      queue: '傳輸清單',
      clear: '清除已完成',
      waiting: '等待中',
      uploading: '上傳中',
      done: '完成',
      failed: '失敗',
      retry: '重試',
      cancel: '取消',
      canceled: '已取消',
      free: 'iPhone 可用空間：{0}',
      summary: '正在上傳第 {0} / {1} 個檔案',
      allDone: '全部傳輸完成',
      someFailed: '{0} 個檔案上傳失敗',
      eta: '剩餘 {0}',
      savedAs: '已儲存為「{0}」',
      noSpace: 'iPhone 可用空間不足',
      connLost: '連線中斷。請確認 App 已開啟且伺服器正在執行。',
      folderSkipped: '無法上傳資料夾，請改為選擇資料夾內的檔案。',
      leaveWarning: '仍有檔案正在上傳。',
      foot: '上傳期間請保持 iPhone 上的「區網傳輸」App 開啟。',
      switchTo: 'English',
      switchTitle: '切換語言'
    }
  };

  var STORAGE_KEY = 'lantransfer-lang';
  var items = [];
  var seq = 0;
  var active = null;
  var freeBytes = null;
  var renderQueued = false;
  var dragDepth = 0;
  var toastTimer = null;
  var lang = detectLang();

  function $(id) { return document.getElementById(id); }

  function detectLang() {
    try {
      var saved = localStorage.getItem(STORAGE_KEY);
      if (saved && I18N[saved]) { return saved; }
    } catch (e) {}
    var list = (navigator.languages && navigator.languages.length) ? navigator.languages : [navigator.language || 'en'];
    for (var i = 0; i < list.length; i++) {
      var code = String(list[i]).toLowerCase();
      if (code.indexOf('zh') === 0) { return 'zh-Hant'; }
      if (code.indexOf('en') === 0) { return 'en'; }
    }
    return 'en';
  }

  function t(key) {
    var text = (I18N[lang] && I18N[lang][key]) || I18N.en[key] || key;
    for (var i = 1; i < arguments.length; i++) {
      text = text.split('{' + (i - 1) + '}').join(String(arguments[i]));
    }
    return text;
  }

  function fmtBytes(n) {
    if (!isFinite(n) || n < 0) { return '—'; }
    var units = ['B', 'KB', 'MB', 'GB', 'TB'];
    var i = 0;
    while (n >= 1000 && i < units.length - 1) { n /= 1000; i++; }
    var digits = i === 0 ? 0 : (n < 10 ? 2 : (n < 100 ? 1 : 0));
    return n.toFixed(digits) + ' ' + units[i];
  }

  function fmtTime(seconds) {
    if (!isFinite(seconds) || seconds < 0) { return ''; }
    var s = Math.round(seconds);
    var h = Math.floor(s / 3600);
    var m = Math.floor((s % 3600) / 60);
    var sec = s % 60;
    function pad(x) { return (x < 10 ? '0' : '') + x; }
    return h > 0 ? (h + ':' + pad(m) + ':' + pad(sec)) : (m + ':' + pad(sec));
  }

  function toast(message) {
    var el = $('toast');
    el.textContent = message;
    el.classList.remove('hidden');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { el.classList.add('hidden'); }, 4000);
  }

  function applyLang() {
    document.documentElement.lang = lang;
    document.title = t('title');
    var nodes = document.querySelectorAll('[data-i18n]');
    for (var i = 0; i < nodes.length; i++) {
      nodes[i].textContent = t(nodes[i].getAttribute('data-i18n'));
    }
    $('langLabel').textContent = t('switchTo');
    $('langBtn').title = t('switchTitle');
    updateFree();
    render();
  }

  function updateFree() {
    $('free').textContent = freeBytes === null ? '' : t('free', fmtBytes(freeBytes));
  }

  function refreshInfo() {
    var xhr = new XMLHttpRequest();
    xhr.open('GET', '/api/info?t=' + Date.now());
    xhr.onload = function () {
      try {
        var info = JSON.parse(xhr.responseText);
        if (typeof info.freeBytes === 'number' && info.freeBytes >= 0) { freeBytes = info.freeBytes; }
        if (info.deviceName) { $('device').textContent = info.deviceName; }
        updateFree();
      } catch (e) {}
    };
    xhr.send();
  }

  function addFiles(fileList) {
    var count = 0;
    for (var i = 0; i < fileList.length; i++) {
      items.push({ id: ++seq, file: fileList[i], status: 'waiting', loaded: 0, speed: 0, error: '', savedAs: '' });
      count++;
    }
    if (count > 0) {
      render();
      pump();
    }
  }

  function pump() {
    if (active) { return; }
    var next = null;
    for (var i = 0; i < items.length; i++) {
      if (items[i].status === 'waiting') { next = items[i]; break; }
    }
    render();
    if (next) { upload(next); }
  }

  function upload(item) {
    if (freeBytes !== null && item.file.size > freeBytes) {
      item.status = 'failed';
      item.error = t('noSpace');
      render();
      setTimeout(pump, 0);
      return;
    }
    active = item;
    item.status = 'uploading';
    item.loaded = 0;
    item.speed = 0;
    item.error = '';
    item.savedAs = '';

    var form = new FormData();
    form.append('file', item.file, item.file.name);

    var xhr = new XMLHttpRequest();
    item.xhr = xhr;
    var samples = [{ t: performance.now(), b: 0 }];

    xhr.open('POST', '/upload?name=' + encodeURIComponent(item.file.name));
    xhr.upload.onprogress = function (e) {
      var total = (e.lengthComputable && e.total > 0) ? e.total : item.file.size;
      item.loaded = total > 0 ? Math.min(item.file.size, Math.round(e.loaded / total * item.file.size)) : 0;
      var now = performance.now();
      samples.push({ t: now, b: e.loaded });
      while (samples.length > 2 && now - samples[0].t > 3000) { samples.shift(); }
      var dt = (now - samples[0].t) / 1000;
      if (dt > 0.25) { item.speed = (e.loaded - samples[0].b) / dt; }
      scheduleRender();
    };
    xhr.onload = function () {
      if (xhr.status >= 200 && xhr.status < 300) {
        item.status = 'done';
        item.loaded = item.file.size;
        try {
          var result = JSON.parse(xhr.responseText);
          if (result.files && result.files.length) { item.savedAs = result.files[0]; }
        } catch (e) {}
      } else {
        item.status = 'failed';
        var message = 'HTTP ' + xhr.status;
        try {
          var body = JSON.parse(xhr.responseText);
          if (body.error) { message = body.error; }
        } catch (e) {}
        item.error = xhr.status === 507 ? t('noSpace') : message;
      }
      finish(item);
    };
    xhr.onerror = function () {
      item.status = 'failed';
      item.error = t('connLost');
      finish(item);
    };
    xhr.onabort = function () {
      item.status = 'canceled';
      finish(item);
    };
    xhr.send(form);
  }

  function finish(item) {
    item.xhr = null;
    item.speed = 0;
    if (active === item) { active = null; }
    refreshInfo();
    pump();
  }

  function onAction(item) {
    if (item.status === 'uploading' && item.xhr) {
      item.xhr.abort();
    } else if (item.status === 'waiting') {
      item.status = 'canceled';
      render();
    } else if (item.status === 'failed' || item.status === 'canceled') {
      item.status = 'waiting';
      item.loaded = 0;
      item.error = '';
      pump();
    }
  }

  function scheduleRender() {
    if (renderQueued) { return; }
    renderQueued = true;
    var raf = window.requestAnimationFrame || function (cb) { return setTimeout(cb, 100); };
    raf(function () {
      renderQueued = false;
      render();
    });
  }

  function createRow(item) {
    var li = document.createElement('li');
    li.innerHTML = '<div class="row"><span class="name"></span><button class="link" type="button"></button></div>' +
      '<div class="meta"><span class="size"></span><span class="status"></span></div>' +
      '<div class="bar item-bar"><div></div></div>';
    item.el = li;
    item.statusEl = li.querySelector('.status');
    item.btn = li.querySelector('button');
    item.barWrap = li.querySelector('.bar');
    item.barEl = li.querySelector('.bar > div');
    li.querySelector('.name').textContent = item.file.name;
    li.querySelector('.size').textContent = fmtBytes(item.file.size);
    item.btn.addEventListener('click', function (ev) {
      ev.stopPropagation();
      onAction(item);
    });
    $('items').appendChild(li);
  }

  function percentOf(item) {
    if (item.status === 'done') { return 100; }
    return item.file.size > 0 ? Math.min(100, item.loaded / item.file.size * 100) : 0;
  }

  function updateRow(item) {
    var pct = percentOf(item);
    var text = '';
    var cls = 'status';
    switch (item.status) {
      case 'waiting':
        text = t('waiting');
        break;
      case 'uploading':
        text = t('uploading') + ' ' + pct.toFixed(0) + '%' + (item.speed > 0 ? ' · ' + fmtBytes(item.speed) + '/s' : '');
        break;
      case 'done':
        text = t('done') + (item.savedAs && item.savedAs !== item.file.name ? ' · ' + t('savedAs', item.savedAs) : '');
        cls += ' st-done';
        break;
      case 'failed':
        text = t('failed') + (item.error ? ' · ' + item.error : '');
        cls += ' st-failed';
        break;
      default:
        text = t('canceled');
    }
    item.statusEl.textContent = text;
    item.statusEl.className = cls;

    var showButton = item.status !== 'done';
    item.btn.classList.toggle('hidden', !showButton);
    item.btn.textContent = (item.status === 'failed' || item.status === 'canceled') ? t('retry') : t('cancel');

    var showBar = item.status === 'uploading' || item.status === 'done' || item.status === 'failed';
    item.barWrap.className = 'bar item-bar' + (item.status === 'done' ? ' ok' : (item.status === 'failed' ? ' err' : '')) + (showBar ? '' : ' hidden');
    item.barEl.style.width = (item.status === 'failed' ? 100 : pct) + '%';
  }

  function render() {
    $('listCard').classList.toggle('hidden', items.length === 0);
    for (var i = 0; i < items.length; i++) {
      if (!items[i].el) { createRow(items[i]); }
      updateRow(items[i]);
    }
    renderSummary();
  }

  function renderSummary() {
    var batch = items.filter(function (i) { return i.status !== 'canceled'; });
    $('summary').classList.toggle('hidden', batch.length === 0);
    if (batch.length === 0) { return; }

    var total = 0, loaded = 0, doneCount = 0, failedCount = 0, remaining = 0, busy = false;
    batch.forEach(function (i) {
      if (i.status === 'failed') { failedCount++; return; }
      total += i.file.size;
      if (i.status === 'done') {
        loaded += i.file.size;
        doneCount++;
      } else if (i.status === 'uploading') {
        loaded += i.loaded;
        remaining += i.file.size - i.loaded;
        busy = true;
      } else if (i.status === 'waiting') {
        remaining += i.file.size;
        busy = true;
      }
    });

    var pct = total > 0 ? loaded / total * 100 : (busy ? 0 : 100);
    var speed = active ? active.speed : 0;
    var position = Math.min(doneCount + 1, batch.length - failedCount);

    $('sumTitle').textContent = busy ? t('summary', position, batch.length - failedCount)
      : (failedCount > 0 ? t('someFailed', failedCount) : t('allDone'));
    $('sumBar').style.width = pct.toFixed(1) + '%';
    $('sumBarWrap').className = 'bar' + (busy ? '' : (failedCount > 0 ? ' err' : ' ok'));
    $('sumBytes').textContent = fmtBytes(loaded) + ' / ' + fmtBytes(total);
    $('sumSpeed').textContent = busy && speed > 0 ? fmtBytes(speed) + '/s' : '';
    $('sumEta').textContent = busy && speed > 0 ? t('eta', fmtTime(remaining / speed)) : '';
  }

  function clearFinished() {
    items = items.filter(function (i) {
      var keep = i.status === 'waiting' || i.status === 'uploading' || i.status === 'failed';
      if (!keep && i.el && i.el.parentNode) { i.el.parentNode.removeChild(i.el); }
      return keep;
    });
    render();
  }

  function hasFiles(e) {
    var types = e.dataTransfer && e.dataTransfer.types;
    if (!types) { return false; }
    for (var i = 0; i < types.length; i++) {
      if (types[i] === 'Files') { return true; }
    }
    return false;
  }

  function hideOverlay() {
    $('overlay').classList.add('hidden');
    $('drop').classList.remove('active');
  }

  function handleDrop(dataTransfer) {
    var files = [];
    var skipped = 0;
    if (dataTransfer.items && dataTransfer.items.length) {
      for (var i = 0; i < dataTransfer.items.length; i++) {
        var entryItem = dataTransfer.items[i];
        if (entryItem.kind !== 'file') { continue; }
        var entry = entryItem.webkitGetAsEntry ? entryItem.webkitGetAsEntry() : null;
        if (entry && entry.isDirectory) { skipped++; continue; }
        var file = entryItem.getAsFile();
        if (file) { files.push(file); }
      }
    } else if (dataTransfer.files) {
      for (var j = 0; j < dataTransfer.files.length; j++) { files.push(dataTransfer.files[j]); }
    }
    if (skipped > 0) { toast(t('folderSkipped')); }
    addFiles(files);
  }

  window.addEventListener('dragenter', function (e) {
    if (!hasFiles(e)) { return; }
    e.preventDefault();
    dragDepth++;
    $('overlay').classList.remove('hidden');
    $('drop').classList.add('active');
  });
  window.addEventListener('dragover', function (e) {
    if (!hasFiles(e)) { return; }
    e.preventDefault();
    e.dataTransfer.dropEffect = 'copy';
  });
  window.addEventListener('dragleave', function (e) {
    if (!hasFiles(e)) { return; }
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) { hideOverlay(); }
  });
  window.addEventListener('drop', function (e) {
    if (!hasFiles(e)) { return; }
    e.preventDefault();
    dragDepth = 0;
    hideOverlay();
    handleDrop(e.dataTransfer);
  });

  $('drop').addEventListener('click', function () { $('picker').click(); });
  $('picker').addEventListener('change', function () {
    var picked = [];
    for (var i = 0; i < this.files.length; i++) { picked.push(this.files[i]); }
    this.value = '';
    addFiles(picked);
  });
  $('clearBtn').addEventListener('click', clearFinished);
  $('langBtn').addEventListener('click', function () {
    lang = lang === 'en' ? 'zh-Hant' : 'en';
    try { localStorage.setItem(STORAGE_KEY, lang); } catch (e) {}
    applyLang();
  });
  window.addEventListener('beforeunload', function (e) {
    if (active) {
      e.preventDefault();
      e.returnValue = t('leaveWarning');
      return e.returnValue;
    }
  });

  applyLang();
  refreshInfo();
  setInterval(function () { if (!active) { refreshInfo(); } }, 20000);
})();
</script>
</body>
</html>
"""#
}
