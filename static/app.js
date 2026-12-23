const mobile = matchMedia('(max-width: 760px)');
const menus = document.querySelectorAll('[data-menu]');
const sidebar = document.querySelector('#sidebar');
const scrim = document.querySelector('#nav-scrim');
let menuTrigger;
function toggleMenu(open) {
  if (open) menuTrigger = document.activeElement;
  document.body.classList.toggle('nav-open', open);
  menus.forEach(button => button.setAttribute('aria-expanded', String(open)));
  if (scrim) scrim.hidden = !open;
  if (sidebar) sidebar.toggleAttribute('inert', mobile.matches && !open);
  const workspace = document.querySelector('.workspace');
  if (workspace) workspace.toggleAttribute('inert', open);
  if (open) sidebar?.querySelector('.nav-list a')?.focus();
  else menuTrigger?.focus();
}
menus.forEach(button => button.addEventListener('click', () => toggleMenu(!document.body.classList.contains('nav-open'))));
scrim?.addEventListener('click', () => toggleMenu(false));
function setLayout() {
  toggleMenu(false);
  document.querySelectorAll('[data-mobile-collapse]').forEach(details => { details.open = !mobile.matches; });
}
mobile.addEventListener('change', setLayout);
setLayout();
document.addEventListener('keydown', event => {
  if (event.key === 'Escape') toggleMenu(false);
  if (event.key === '/' && !event.ctrlKey && !event.metaKey && !event.target.matches('input,textarea,select')) {
    const search = document.querySelector('input[type="search"]');
    if (search) { event.preventDefault(); search.focus(); }
  }
});
document.querySelectorAll('form[data-confirm]').forEach(form => {
  form.addEventListener('submit', event => { if (!confirm(form.dataset.confirm)) event.preventDefault(); });
});
const type = document.querySelector('#question-type');
function updateType() {
  if (!type) return;
  document.querySelector('#editor-options').hidden = ['判断题', '填空题'].includes(type.value);
  document.querySelector('#answer-hint').textContent = {
    '单选题': '填写一个选项字母，例如 B。', '多选题': '填写全部正确选项，例如 ACD，顺序不限。',
    '判断题': '填写“正确”或“错误”。', '填空题': '填写完整答案，文字顺序需要一致。'
  }[type.value];
}
type?.addEventListener('change', updateType);
updateType();
const examMode = document.querySelector('#exam-mode');
function updateDuration() {
  if (examMode) document.querySelector('#exam-duration').hidden = examMode.value !== 'timed';
}
examMode?.addEventListener('change', updateDuration);
updateDuration();
const draftForm = document.querySelector('form[data-draft]');
const clear = document.querySelector('[data-clear-draft]');
try { if (clear) localStorage.removeItem(clear.dataset.clearDraft); } catch { /* Storage may be unavailable. */ }
if (draftForm) {
  const key = draftForm.dataset.draft;
  let draft = {};
  try { draft = JSON.parse(localStorage.getItem(key) || '{}'); } catch { /* Start with an empty draft. */ }
  for (const input of draftForm.querySelectorAll('[name^="answer"]')) {
    if (!draft?.[input.name]) continue;
    if (['checkbox', 'radio'].includes(input.type)) input.checked = draft[input.name].includes(input.value);
    else input.value = draft[input.name][0];
  }
  draftForm.addEventListener('input', () => {
    const answers = {};
    for (const [name, value] of new FormData(draftForm)) (answers[name] ??= []).push(value);
    try { localStorage.setItem(key, JSON.stringify(answers)); } catch { /* Answer submission still works. */ }
  });
}
const exam = document.querySelector('form[data-exam]');
if (exam) {
  const cards = [...exam.querySelectorAll('.question-card')];
  const sheet = document.querySelector('#exam-sheet');
  const previous = document.querySelector('[data-exam-step="-1"]');
  const next = document.querySelector('[data-exam-step="1"]');
  const hashIndex = () => Math.max(0, cards.findIndex(card => '#' + card.id === location.hash));
  let current = hashIndex();
  function showQuestion(index, navigate = false) {
    current = Math.max(0, Math.min(index, cards.length - 1));
    exam.classList.toggle('paged-exam', mobile.matches);
    cards.forEach((card, i) => { card.hidden = mobile.matches && i !== current; });
    previous.disabled = current === 0;
    next.textContent = current === cards.length - 1 ? '检查交卷' : '下一题';
    document.querySelector('#exam-position').textContent = `${current + 1} / ${cards.length}`;
    if (navigate) {
      history.replaceState(null, '', '#' + cards[current].id);
      if (mobile.matches) window.scrollTo(0, 0);
    }
  }
  function openSheet() {
    let answered = 0;
    cards.forEach((card, i) => {
      const done = [...card.querySelectorAll('input:checked,textarea')].some(input => input.value.trim());
      answered += Number(done);
      const link = sheet.querySelectorAll('.question-nav a')[i];
      link.classList.toggle('answered', done);
      link.setAttribute('aria-label', `第 ${i + 1} 题，${done ? '已答' : '未答'}`);
      if (i === current) link.setAttribute('aria-current', 'true');
      else link.removeAttribute('aria-current');
    });
    document.querySelector('#exam-status').textContent = `已答 ${answered} / ${cards.length} 题 · 还有 ${cards.length - answered} 题未答`;
    sheet.showModal();
  }
  document.querySelector('[data-open-exam]').addEventListener('click', openSheet);
  document.querySelector('[data-close-exam]').addEventListener('click', () => sheet.close());
  document.querySelectorAll('[data-exam-step]').forEach(button => button.addEventListener('click', () => {
    if (button === next && current === cards.length - 1) openSheet();
    else showQuestion(current + Number(button.dataset.examStep), true);
  }));
  sheet.querySelectorAll('.question-nav a').forEach((link, i) => link.addEventListener('click', event => {
    event.preventDefault(); sheet.close(); showQuestion(i, true);
  }));
  window.addEventListener('hashchange', () => showQuestion(hashIndex(), mobile.matches));
  mobile.addEventListener('change', () => { sheet.close(); showQuestion(hashIndex(), mobile.matches); });
  showQuestion(current);
  const deadline = Number(exam.dataset.deadline);
  if (deadline) {
    let submitted = false;
    const tick = () => {
      const seconds = Math.max(0, Math.ceil((deadline - Date.now()) / 1000));
      document.querySelector('#countdown').textContent = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
      if (!seconds && !submitted) { submitted = true; exam.requestSubmit(); }
    };
    exam.addEventListener('submit', () => { submitted = true; });
    tick();
    setInterval(tick, 1000);
  }
}

// Multi-bank switcher auto-submit
document.querySelectorAll('[data-auto-submit]').forEach(el => {
  el.addEventListener('change', () => el.form?.requestSubmit());
});

// Import page target bank mode toggle
const importMode = document.querySelector('#import-target-mode');
function updateImportMode() {
  if (!importMode) return;
  const isNew = importMode.value === 'new';
  const existingEl = document.querySelector('#import-existing-bank');
  const newNameEl = document.querySelector('#import-new-bank-name');
  const newDescEl = document.querySelector('#import-new-bank-desc');
  if (existingEl) existingEl.hidden = isNew;
  if (newNameEl) newNameEl.hidden = !isNew;
  if (newDescEl) newDescEl.hidden = !isNew;
}
importMode?.addEventListener('change', updateImportMode);
updateImportMode();

// Bilingual translation toggle (persisted in localStorage, shortcut: T)
const translateButtons = document.querySelectorAll('[data-toggle-translate]');
const translateNodes = document.querySelectorAll('[data-translate]');
if (translateButtons.length && translateNodes.length) {
  const STORAGE_KEY = 'exam_master_show_translate';
  let showTranslate = false;
  try { showTranslate = localStorage.getItem(STORAGE_KEY) === '1'; } catch { /* ignore */ }
  function applyTranslate(visible) {
    showTranslate = visible;
    translateNodes.forEach(node => { node.hidden = !visible; });
    translateButtons.forEach(btn => {
      btn.setAttribute('aria-pressed', String(visible));
      btn.classList.toggle('active', visible);
      btn.textContent = visible ? '隐藏翻译' : '显示翻译';
    });
    try { localStorage.setItem(STORAGE_KEY, visible ? '1' : '0'); } catch { /* ignore */ }
  }
  applyTranslate(showTranslate);
  translateButtons.forEach(btn => btn.addEventListener('click', () => applyTranslate(!showTranslate)));
  document.addEventListener('keydown', event => {
    if ((event.key === 't' || event.key === 'T') && !event.ctrlKey && !event.metaKey && !event.altKey && !event.target.matches('input,textarea,select')) {
      event.preventDefault();
      applyTranslate(!showTranslate);
    }
  });
}

// Image zoom lightbox
const lightbox = document.querySelector('#image-lightbox');
const lightboxImg = document.querySelector('#lightbox-img');
if (lightbox && lightboxImg) {
  document.querySelectorAll('[data-zoom-src]').forEach(btn => {
    btn.addEventListener('click', () => {
      lightboxImg.src = btn.dataset.zoomSrc;
      lightbox.showModal();
    });
  });
  lightbox.querySelector('[data-close-lightbox]')?.addEventListener('click', () => lightbox.close());
  lightbox.addEventListener('click', event => {
    if (event.target === lightbox) lightbox.close();
  });
}

// Instant single-choice submit toggle + keyboard shortcuts on practice screen
const answerForm = document.querySelector('#answer-form');
const instantBtn = document.querySelector('[data-toggle-instant]');
let instantSubmit = false;
if (instantBtn) {
  const INSTANT_KEY = 'exam_master_instant_submit';
  try { instantSubmit = localStorage.getItem(INSTANT_KEY) === '1'; } catch { /* ignore */ }
  function applyInstant(enabled) {
    instantSubmit = enabled;
    instantBtn.setAttribute('aria-pressed', String(enabled));
    instantBtn.classList.toggle('active', enabled);
    instantBtn.textContent = enabled ? '点选即交 · 开' : '点选即交';
    try { localStorage.setItem(INSTANT_KEY, enabled ? '1' : '0'); } catch { /* ignore */ }
  }
  applyInstant(instantSubmit);
  instantBtn.addEventListener('click', () => applyInstant(!instantSubmit));
  if (answerForm) {
    answerForm.querySelectorAll('input[type="radio"][name="answer"]').forEach(radio => {
      radio.addEventListener('change', () => {
        if (instantSubmit && !radio.disabled) answerForm.requestSubmit();
      });
    });
  }
}

if (document.body.classList.contains('focus-screen')) {
  document.addEventListener('keydown', event => {
    if (event.ctrlKey || event.metaKey || event.altKey || event.target.matches('input[type="text"],input[type="search"],input[type="number"],textarea,select')) return;
    const key = event.key;
    const isAnswered = document.querySelector('.question-card')?.dataset.answered === '1';
    const nextLink = document.querySelector('[data-next-link]');
    const prevLink = document.querySelector('[data-prev-link]');
    if (key === 'ArrowRight' && nextLink) { event.preventDefault(); nextLink.click(); return; }
    if (key === 'ArrowLeft' && prevLink) { event.preventDefault(); prevLink.click(); return; }
    if (key === 's' || key === 'S') {
      const favBtn = document.querySelector('#favorite-form button');
      if (favBtn) { event.preventDefault(); favBtn.click(); }
      return;
    }
    if ((key === 'Enter' || key === ' ') && !event.target.matches('button,a')) {
      if (isAnswered && nextLink) { event.preventDefault(); nextLink.click(); return; }
      if (!isAnswered && answerForm && answerForm.querySelector('input:checked')) { event.preventDefault(); answerForm.requestSubmit(); return; }
    }
    if (answerForm && !isAnswered) {
      const map = { '1': 'A', '2': 'B', '3': 'C', '4': 'D', '5': 'E', 'a': 'A', 'b': 'B', 'c': 'C', 'd': 'D', 'e': 'E' };
      const letter = map[key.toLowerCase()];
      if (letter) {
        const input = answerForm.querySelector(`input[name="answer"][value="${letter}"]:not(:disabled)`);
        if (input) {
          event.preventDefault();
          if (input.type === 'checkbox') input.checked = !input.checked;
          else input.checked = true;
          input.dispatchEvent(new Event('change', { bubbles: true }));
          input.dispatchEvent(new Event('input', { bubbles: true }));
        }
      }
    }
  });

  // Interactive Answer Sheet (答题卡) for desktop sidebar & mobile bottom sheet
  const sheetDataEl = document.querySelector('#answer-sheet-data');
  if (sheetDataEl) {
    let sheetData = { items: [], currentId: '', query: '' };
    try { sheetData = JSON.parse(sheetDataEl.textContent || '{}'); } catch { /* ignore */ }
    const allItems = (sheetData.items || []).map((pair, idx) => ({ num: idx + 1, id: String(pair[0]), status: pair[1] }));
    const currentId = String(sheetData.currentId || '');
    const queryStr = sheetData.query ? `?${sheetData.query}` : '';
    const PAGE_SIZE = 60;
    const itemUrl = id => `/question/${encodeURIComponent(id).replace(/%2F/g, '/')}${queryStr}`;

    document.querySelectorAll('[data-answer-sheet]').forEach(widget => {
      const grid = widget.querySelector('[data-sheet-grid]');
      const pager = widget.querySelector('[data-sheet-pager]');
      const pageSelect = widget.querySelector('[data-sheet-page]');
      const prevBtn = widget.querySelector('[data-sheet-prev]');
      const nextBtn = widget.querySelector('[data-sheet-next]');
      const jumpForm = widget.querySelector('[data-sheet-jump]');
      const filterBtns = [...widget.querySelectorAll('[data-sheet-filter]')];
      let activeFilter = 'all';
      let currentPage = 0;

      function getFiltered() {
        if (activeFilter === 'all') return allItems;
        const target = Number(activeFilter);
        return allItems.filter(item => item.status === target);
      }

      function render(snapToCurrent = false) {
        const list = getFiltered();
        const totalPages = Math.max(1, Math.ceil(list.length / PAGE_SIZE));
        if (snapToCurrent) {
          const curPos = list.findIndex(item => item.id === currentId);
          currentPage = curPos >= 0 ? Math.floor(curPos / PAGE_SIZE) : 0;
        }
        currentPage = Math.max(0, Math.min(currentPage, totalPages - 1));

        if (pager && pageSelect) {
          pager.hidden = totalPages <= 1;
          pageSelect.innerHTML = '';
          for (let p = 0; p < totalPages; p++) {
            const start = p * PAGE_SIZE;
            const end = Math.min(list.length, start + PAGE_SIZE) - 1;
            const opt = document.createElement('option');
            opt.value = String(p);
            opt.textContent = `${list[start].num} - ${list[end].num}`;
            if (p === currentPage) opt.selected = true;
            pageSelect.appendChild(opt);
          }
          if (prevBtn) prevBtn.disabled = currentPage === 0;
          if (nextBtn) nextBtn.disabled = currentPage >= totalPages - 1;
        }

        if (!grid) return;
        grid.innerHTML = '';
        if (!list.length) {
          const empty = document.createElement('p');
          empty.className = 'muted small sheet-empty';
          empty.textContent = '当前筛选下暂无题目';
          grid.appendChild(empty);
          return;
        }
        const frag = document.createDocumentFragment();
        const slice = list.slice(currentPage * PAGE_SIZE, (currentPage + 1) * PAGE_SIZE);
        for (const item of slice) {
          const a = document.createElement('a');
          a.href = itemUrl(item.id);
          a.textContent = String(item.num);
          a.className = 'sheet-cell'
            + (item.status === 1 ? ' is-correct' : item.status === 0 ? ' is-wrong' : '')
            + (item.id === currentId ? ' is-current' : '');
          a.title = `第 ${item.num} 题（${item.status === 1 ? '已对' : item.status === 0 ? '曾错' : '未做'}）`;
          if (item.id === currentId) a.setAttribute('aria-current', 'true');
          frag.appendChild(a);
        }
        grid.appendChild(frag);
      }

      filterBtns.forEach(btn => btn.addEventListener('click', () => {
        activeFilter = btn.dataset.sheetFilter || 'all';
        filterBtns.forEach(b => b.classList.toggle('active', b === btn));
        render(true);
      }));
      pageSelect?.addEventListener('change', () => { currentPage = Number(pageSelect.value) || 0; render(false); });
      prevBtn?.addEventListener('click', () => { if (currentPage > 0) { currentPage--; render(false); } });
      nextBtn?.addEventListener('click', () => { currentPage++; render(false); });
      jumpForm?.addEventListener('submit', event => {
        event.preventDefault();
        const input = jumpForm.querySelector('input[type="number"]');
        const num = Number(input?.value);
        if (num >= 1 && num <= allItems.length) {
          location.href = itemUrl(allItems[num - 1].id);
        } else if (input) {
          input.focus();
        }
      });

      render(true);
    });

    const practiceSheet = document.querySelector('#practice-sheet');
    if (practiceSheet) {
      document.querySelector('[data-open-practice-sheet]')?.addEventListener('click', () => practiceSheet.showModal());
      practiceSheet.querySelector('[data-close-practice-sheet]')?.addEventListener('click', () => practiceSheet.close());
      practiceSheet.addEventListener('click', event => { if (event.target === practiceSheet) practiceSheet.close(); });
    }
  }
}
