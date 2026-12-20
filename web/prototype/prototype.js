(() => {
  const toastEl = document.getElementById('toast');
  let toastTimer = null;
  function toast(text) {
    if (!toastEl || !text) return;
    toastEl.textContent = text;
    toastEl.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove('show'), 2600);
  }
  window.cmToast = toast;

  document.addEventListener('click', (e) => {
    const trigger = e.target.closest('[data-toast]');
    if (trigger) {
      if (trigger.tagName === 'A' && trigger.getAttribute('href')?.startsWith('#')) e.preventDefault();
      toast(trigger.dataset.toast);
    }
  });

  // ---- Command palette ----
  const palette = document.getElementById('palette');
  const paletteInput = document.getElementById('paletteInput');
  const openPalette = document.getElementById('openPalette');
  let items = [];
  let activeIdx = 0;

  function renderPalette(filter = '') {
    items = [...document.querySelectorAll('.palette-item')];
    const q = filter.trim().toLowerCase();
    let visible = 0;
    items.forEach((el) => {
      const match = !q || el.textContent.toLowerCase().includes(q);
      el.style.display = match ? '' : 'none';
      el.classList.remove('hl');
      if (match && visible === 0) { el.classList.add('hl'); activeIdx = items.indexOf(el); }
      if (match) visible++;
    });
  }
  function showPalette() {
    if (!palette) return;
    palette.classList.add('open');
    renderPalette('');
    if (paletteInput) { paletteInput.value = ''; paletteInput.focus(); }
  }
  function hidePalette() { palette?.classList.remove('open'); }

  openPalette?.addEventListener('click', showPalette);
  palette?.addEventListener('click', (e) => { if (e.target === palette) hidePalette(); });
  paletteInput?.addEventListener('input', () => renderPalette(paletteInput.value));
  document.querySelectorAll('.palette-item').forEach((el) => {
    const activate = () => {
      const go = el.dataset.go || '';
      if (go.endsWith('.html')) location.href = go;
      else toast('静态样张：' + el.querySelector('span').textContent);
      hidePalette();
    };
    el.addEventListener('click', activate);
    el.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); activate(); }
    });
  });
  document.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      if (palette?.classList.contains('open')) hidePalette(); else showPalette();
      return;
    }
    if (!palette?.classList.contains('open')) return;
    if (e.key === 'Escape') { hidePalette(); return; }
    const visible = [...document.querySelectorAll('.palette-item')].filter((el) => el.style.display !== 'none');
    if (!visible.length) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      let idx = visible.findIndex((el) => el.classList.contains('hl'));
      if (idx < 0) idx = 0;
      idx = (idx + (e.key === 'ArrowDown' ? 1 : -1) + visible.length) % visible.length;
      visible.forEach((el) => el.classList.remove('hl'));
      visible[idx].classList.add('hl');
      activeIdx = idx;
    }
    if (e.key === 'Enter') {
      e.preventDefault();
      const selected = visible[Math.max(0, Math.min(activeIdx, visible.length - 1))];
      selected?.click();
    }
  });

  // ---- Classroom interactions ----
  const page = document.getElementById('classroomPage');
  if (!page) return;

  const shell = document.getElementById('classroomShell');
  const focusBtn = document.getElementById('focusToggle');
  focusBtn?.addEventListener('click', () => {
    const on = shell.classList.toggle('focus-mode');
    page.classList.toggle('is-focus', on);
    focusBtn.setAttribute('aria-pressed', String(on));
    focusBtn.innerHTML = on
      ? '退出专注'
      : '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M8 3H5a2 2 0 0 0-2 2v3"/><path d="M21 8V5a2 2 0 0 0-2-2h-3"/><path d="M3 16v3a2 2 0 0 0 2 2h3"/><path d="M16 21h3a2 2 0 0 0 2-2v-3"/></svg>专注模式';
    toast(on ? '已进入专注模式：只保留视频和笔记读区' : '已退出专注模式');
  });

  const companionBtn = document.getElementById('companionToggle');
  const collapseBtn = document.getElementById('collapseCompanion');
  function setCompanion(show, silent = false) {
    shell.classList.toggle('no-companion', !show);
    companionBtn?.setAttribute('aria-pressed', String(show));
    if (!silent) toast(show ? '小页陪学已展开' : '已收起陪学栏，按“小页陪学”可再打开');
  }
  companionBtn?.addEventListener('click', () => setCompanion(shell.classList.contains('no-companion')));
  collapseBtn?.addEventListener('click', () => setCompanion(false));

  // video play demo
  const playBtn = document.getElementById('playBtn');
  const playIcon = document.getElementById('playIcon');
  const videoBar = document.getElementById('videoBar');
  let playing = false;
  let pct = 57;
  playBtn?.addEventListener('click', () => {
    playing = !playing;
    playIcon.innerHTML = playing
      ? '<rect x="7" y="5" width="3.5" height="14" rx="1"/><rect x="13.5" y="5" width="3.5" height="14" rx="1"/>'
      : '<path d="M8 5.5v13l11-6.5-11-6.5Z"/>';
    toast(playing ? '播放中（静态样张演示）' : '已暂停');
  });
  setInterval(() => {
    if (!playing || !videoBar) return;
    pct = Math.min(100, pct + 0.18);
    videoBar.style.width = pct.toFixed(1) + '%';
  }, 500);

  // chapter list active state
  const tocItems = [...document.querySelectorAll('.toc-item')];
  tocItems.forEach((btn) => {
    btn.addEventListener('click', () => {
      tocItems.forEach((b) => { b.classList.remove('current'); b.removeAttribute('aria-current'); });
      btn.classList.add('current');
      btn.setAttribute('aria-current', 'true');
      const name = btn.querySelector('.name')?.textContent || '';
      const num = btn.querySelector('.num')?.textContent || '';
      toast(`切换到第 ${num} 节：${name}`);
    });
  });

  // quiz interaction
  const options = [...document.querySelectorAll('.option')];
  const quizHint = document.getElementById('quizHint');
  const submitQuiz = document.getElementById('submitQuiz');
  let selected = null;
  options.forEach((opt) => {
    opt.addEventListener('click', () => {
      options.forEach((o) => o.classList.remove('selected', 'correct'));
      opt.classList.add('selected');
      selected = opt;
      if (quizHint) quizHint.textContent = '已选择 ' + opt.querySelector('.letter').textContent + '，可以提交了。';
      if (submitQuiz) submitQuiz.disabled = false;
    });
  });
  submitQuiz?.addEventListener('click', () => {
    if (!selected) { toast('先选一个答案再提交'); return; }
    const correct = selected.dataset.correct === 'true';
    options.forEach((o) => {
      o.classList.remove('selected');
      if (o.dataset.correct === 'true') o.classList.add('correct');
    });
    if (quizHint) {
      quizHint.textContent = correct
        ? '答对了：普遍联系不能夸大为任意两个事物都有直接联系。'
        : '再想想：这句话否认的是“联系的普遍性”吗？看笔记里的易错点。';
      quizHint.style.color = correct ? 'var(--green)' : 'var(--accent-deep)';
    }
    if (correct) {
      appendMessage('pet', '小页', '答对啦！这个易错点你已经抓住了。要不要顺手做下一题？');
      toast('答对了，小页给你记了一次掌握');
    } else {
      appendMessage('pet', '小页', '别急，回看上面的“易错点”：普遍联系 ≠ 任意两个事物直接联系。再看一眼就懂了。');
    }
  });

  // companion chat demo
  const chatLog = document.getElementById('chatLog');
  const askForm = document.getElementById('askForm');
  const askInput = document.getElementById('askInput');
  const canned = [
    '用一句话说：联系是事物内部和事物之间相互影响、相互制约的关系；考试最爱考“客观性、普遍性、条件性”三个词。',
    '这里的“条件性”是说：具体联系只有在一定条件下才能成立。比如“努力”和“上岸”有联系，但不是直接画等号，中间还有方法、时间、信息这些条件。',
    '这一节最该记住：① 联系有客观性、普遍性、条件性；② 发展的实质是新事物产生、旧事物灭亡；③ 对立统一规律是辩证法的实质和核心。',
  ];
  let cannedIdx = 0;

  function appendMessage(kind, who, text) {
    if (!chatLog) return;
    const div = document.createElement('div');
    div.className = 'msg ' + kind;
    div.innerHTML = `<small>${who} · 刚刚</small>${text}`;
    chatLog.appendChild(div);
    chatLog.scrollTop = chatLog.scrollHeight;
  }
  function ask(text) {
    const q = (text || '').trim();
    if (!q) return;
    appendMessage('user', '你', escapeHtml(q));
    if (askInput) askInput.value = '';
    const reply = canned[cannedIdx++ % canned.length];
    setTimeout(() => appendMessage('pet', '小页', reply), 380);
  }
  function escapeHtml(s) {
    return s.replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }
  askForm?.addEventListener('submit', (e) => { e.preventDefault(); ask(askInput.value); });
  document.querySelectorAll('.quick-btn[data-ask]').forEach((btn) => {
    btn.addEventListener('click', () => ask(btn.dataset.ask));
  });
})();