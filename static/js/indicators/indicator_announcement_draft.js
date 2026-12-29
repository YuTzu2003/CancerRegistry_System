// 公告比對後的逐項確認：建議規則、試算、送審。
(() => {
  const section = document.getElementById('announceDraft');
  if (!section) return;

  const body = document.getElementById('announceDraftBody');
  const draftSummary = document.getElementById('announceDraftSummary');
  const notesSection = document.getElementById('announceNotes');
  const notesBody = document.getElementById('announceNotesBody');
  const trialSection = document.getElementById('announceTrial');
  const trialBody = document.getElementById('announceTrialBody');
  const submitBar = document.getElementById('announceSubmitBar');
  const submitSpacer = document.getElementById('announceSubmitSpacer');
  const syncSubmitBarPosition = () => {
    const sidebar = document.querySelector('.sidebar')?.getBoundingClientRect();
    const footer = document.querySelector('.site-footer');
    const left = sidebar && sidebar.right > 0 ? Math.min(window.innerWidth, sidebar.right) : 0;
    submitBar.style.left = `${left}px`;
    submitBar.style.bottom = `${footer?.offsetHeight || 0}px`;
    if (!submitSpacer.hidden) submitSpacer.style.height = `${submitBar.offsetHeight + (footer?.offsetHeight || 0) + 16}px`;
  };
  window.addEventListener('scroll', syncSubmitBarPosition, { passive: true });
  window.addEventListener('resize', syncSubmitBarPosition);
  new ResizeObserver(syncSubmitBarPosition).observe(submitBar);
  syncSubmitBarPosition();
  const api = '/api/indicators/announcements/results';
  const sides = { denominator: '分母', numerator: '分子' };
  const versionStatus = { DRAFT: '退回修改', PENDING: '待審核', PUBLISHED: '已啟用', INACTIVE: '已停用' };
  let resultId = null;
  let draft = null;
  let decisions = {};
  let sources = [];
  let added = [];
  let busy = false;

  const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, char => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[char]));
  const fetchJson = async (url, options = {}) => {
    const response = await fetch(url, { credentials: 'same-origin', ...options });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.ok) throw new Error(data.error || '無法完成要求，請稍後再試。');
    return data;
  };
  const post = (path, payload) => fetchJson(`${api}/${encodeURIComponent(resultId)}/${path}`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload),
  });

  // 還沒送審的決定留在這台電腦的瀏覽器，重新整理後不會不見。
  const storageKey = () => `indicator-announcement-draft:${resultId}`;
  const remember = () => {
    try { localStorage.setItem(storageKey(), JSON.stringify({ version: draft.version.id, decisions })); } catch { /* 無法儲存時照常使用 */ }
  };
  const recall = () => {
    try {
      const saved = JSON.parse(localStorage.getItem(storageKey()) || '{}');
      if (saved.version !== draft.version.id) return {};
      return Object.fromEntries(draft.items.filter(item => saved.decisions?.[item.key]
        && (saved.decisions[item.key].action !== 'adopt' || item.can_adopt)).map(item => [item.key, saved.decisions[item.key]]));
    } catch { return {}; }
  };

  // 上方步驟：做完的打勾，標出現在這一步；step 超過 4 代表全部完成。
  const showStep = step => document.querySelectorAll('#announceSteps li').forEach((element, index) => {
    const done = index + 1 < step;
    element.classList.toggle('is-done', done);
    element.toggleAttribute('aria-current', false);
    if (index + 1 === step) element.setAttribute('aria-current', 'step');
    element.querySelector('b').textContent = done ? '✓' : index + 1;
  });

  // -------------------------------------------------------------------------
  // 規則內容：巢狀清單，和另一份不同的條件加底色
  // -------------------------------------------------------------------------
  const leafText = node => {
    // 「C18.1」和「C181」是同一個代碼的兩種寫法，畫面上只寫一次。
    const shown = Array.isArray(node.values) ? {
      ...node, values: node.values.filter(value =>
        !node.values.some(other => other !== value && String(other).replace('.', '') === String(value)))
    } : node;
    const text = window.describeIndicatorRule(shown, draft.field_labels).replace(/\s*\n\s*/g, ' ');
    const unusable = ['0000', '8888', '9999'];
    return node.op === 'text_in' && node.field === '3.21' && node.values.every(value => unusable.includes(value))
      ? `${text}（沒有可用的期別）` : text;
  };
  const leaves = node => {
    if (node.op === 'all' || node.op === 'any') return node.rules.flatMap(leaves);
    return node.op === 'not' ? leaves(node.rule).map(text => `排除：${text}`) : [leafText(node)];
  };
  const ruleHtml = (node, other, prefix = '') => {
    if (node.op === 'all' || node.op === 'any') {
      return `${prefix}${node.op === 'all' ? '以下都要符合：' : '以下符合任一項：'}<ul>${node.rules.map(child => `<li>${ruleHtml(child, other)}</li>`).join('')}</ul>`;
    }
    if (node.op === 'not') return ruleHtml(node.rule, other, `${prefix}排除：`);
    const text = `${prefix}${leafText(node)}`;
    return other.has(text) ? escapeHtml(text) : `<mark>${escapeHtml(text)}</mark>`;
  };
  // 只列出多的和少的條件；條件相同、只有組合方式不同時，直接看完整規則。
  const changesHtml = (current, next, label) => {
    const before = leaves(current), after = leaves(next);
    const lines = [...new Set(before)].filter(text => !after.includes(text)).map(text => `<li class="is-remove">－ 拿掉：${escapeHtml(text)}</li>`)
      .concat([...new Set(after)].filter(text => !before.includes(text)).map(text => `<li class="is-add">＋ 加上：${escapeHtml(text)}</li>`));
    return `<p class="mt-3 mb-0"><strong>系統的${label}規則會這樣改</strong></p>
      ${lines.length ? `<ul class="announce-diff">${lines.join('')}</ul>` : '<p class="text-secondary mb-0">條件相同，組合方式不同，請看下面改之前和改之後的規則。</p>'}
      <details class="announce-source mt-2"${lines.length ? '' : ' open'}><summary>系統的${label}規則：改之前和改之後</summary><div class="mt-2">${compareHtml(current, next, label)}</div></details>`;
  };
  const compareHtml = (current, next, label) => `<div class="announce-texts">
      <div class="announce-text announce-rule"><b>系統目前的${label}規則</b>${ruleHtml(current, new Set(leaves(next)))}</div>
      <div class="announce-text announce-rule is-new"><b>改完後的${label}規則</b>${ruleHtml(next, new Set(leaves(current)))}</div>
    </div>`;

  // -------------------------------------------------------------------------
  // 每一項指標
  // -------------------------------------------------------------------------
  // 公告截圖：預設只截有更動的地方，點圖片看整張表。
  const shotsHtml = entry => {
    const base = `${api}/${encodeURIComponent(resultId)}`;
    const shot = (side, label, page, has) => `<figure class="announce-shot-card"><figcaption><strong>${label}${page ? `第 ${page} 頁` : ''}</strong>
        ${has ? `<a class="btn btn-sm announce-page-link" href="${base}/pdf/${side}#page=${page}" target="_blank" rel="noopener"><i class="bi bi-box-arrow-up-right me-1" aria-hidden="true"></i>前往該頁查看</a>` : ''}</figcaption>
      ${has ? `<a href="${base}/images/${entry.unit}/${side}?full=1" target="_blank" rel="noopener" title="點一下看整張表"><img loading="lazy" src="${base}/images/${entry.unit}/${side}" alt="${label}第 ${page} 頁的截圖"></a>`
        : `<div class="announce-none">${label}沒有這一項</div>`}</figure>`;
    return `<div class="announce-shots">${shot('old', '舊公告', entry.old_page, entry.has_old ?? Boolean(entry.old_page))}${shot('new', '新公告', entry.page, entry.has_new ?? Boolean(entry.page))}</div>`;
  };
  // 圖片讀不到時要講清楚，不能讓人以為沒有更動。
  document.addEventListener('error', event => {
    if (!event.target.matches?.('.announce-shots img')) return;
    const note = document.createElement('div');
    note.className = 'announce-none';
    note.textContent = '截圖無法顯示，請開啟 PDF 查看。';
    event.target.closest('a').replaceWith(note);
  }, true);
  const tableOf = (item, source) => draft.check.tables.find(table => table.cancer_key === item.cancer_key
    && table.number === item.number && (table.has_new ? table.page : table.old_page) === source.page);
  const listHtml = items => `<ol class="announce-findings">${items.map(text => `<li>${escapeHtml(text)}</li>`).join('')}</ol>`;
  const chosenTrees = item => {
    const decision = decisions[item.key];
    if (decision?.action === 'custom') return decision.trees || {};
    return decision?.action === 'skip' ? {} : item.suggestion;
  };
  const itemHtml = item => {
    const decision = decisions[item.key] || {};
    const trees = chosenTrees(item);
    const option = (action, text, note, disabled = false) => `<label class="announce-option"><input type="radio" class="form-check-input" name="draft-${escapeHtml(item.key)}" value="${action}"${decision.action === action ? ' checked' : ''}${disabled ? ' disabled' : ''}><span><strong>${text}</strong><small>${note}</small></span></label>`;
    const rules = Object.keys(sides).filter(side => trees[side]).map(side => changesHtml(item.current[side], trees[side], sides[side])).join('');
    const editor = decision.action === 'custom' ? `<div class="announce-actions">${Object.entries(sides).map(([side, label]) =>
      `<button type="button" class="btn btn-outline-dark btn-sm" data-edit="${side}">修改${label}條件</button>`).join('')}
      ${Object.keys(trees).length ? '' : '<span class="text-secondary">還沒有修改條件。</span>'}</div>` : '';
    const cautions = draft.check.notes.some(note => note.cancer_key === item.cancer_key)
      ? ['公告在表格外也有提到這個癌別，可能影響這一項的條件，請看下面的「參考：公告其他更動」。', ...item.cautions] : item.cautions;
    const texts = item.texts.length ? `<div class="mt-3"><label class="announce-choice"><input type="checkbox" class="form-check-input" data-texts${decision.update_texts ? ' checked' : ''}> 同時把系統的${item.texts.map(text => `「${escapeHtml(text.label)}」`).join('、')}換成新公告的文字（不影響計算）</label>
      ${item.texts.map(text => `<div class="announce-texts mt-2"><div class="announce-text"><b>目前的${escapeHtml(text.label)}</b>${escapeHtml(text.old)}</div><div class="announce-text"><b>新公告的${escapeHtml(text.label)}</b>${escapeHtml(text.new)}</div></div>`).join('')}</div>` : '';
    return `<article class="announce-item announce-draft-item" data-key="${escapeHtml(item.key)}">
      <div class="announce-draft-head"><h3>${escapeHtml(item.cancer)} ${item.number}<span>${escapeHtml(item.name)}</span></h3><span class="announce-draft-status ${item.can_adopt ? 'bg-danger text-white' : 'bg-warning text-dark'}">${item.can_adopt ? '條件有改' : '需要你判斷'}</span></div>
      ${item.edits.length ? `<p class="mb-1"><strong><span class="announce-section-dot text-primary" aria-hidden="true">●</span>建議修改</strong></p>${listHtml(item.edits)}` : ''}
      ${item.problems.length ? `<p class="mb-1"><strong>系統沒有擬出建議，請人工判斷</strong></p>${listHtml(item.problems)}` : ''}
      ${cautions.length ? `<p class="mb-1"><strong><span class="announce-section-dot text-warning" aria-hidden="true">●</span>請留意</strong></p>${listHtml(cautions)}` : ''}
      ${item.sources.map(source => {
      const table = tableOf(item, source);
      return table ? `${source.applies_to ? `<p class="mt-3 mb-0"><strong>適用於${escapeHtml(source.applies_to)}</strong></p>` : ''}${shotsHtml(table)}` : '';
    }).join('')}
      <p class="text-secondary small mt-2 mb-0">紅框是新舊公告不一樣的字。點圖片可以看整張表。</p>
      <details class="announce-source"><summary>公告原文：舊公告和新公告</summary>${item.sources.map(source => `
        ${source.applies_to ? `<p class="mt-3 mb-0"><strong>適用於${escapeHtml(source.applies_to)}</strong></p>` : ''}${window.announcementFieldsHtml(source.fields)}
        <p class="text-secondary small mt-3 mb-0">公告第 ${source.page} 頁</p>`).join('')}</details>
      <div class="announce-options" role="radiogroup" aria-label="${escapeHtml(`${item.cancer} ${item.number}`)}的決定">
        ${option('adopt', '採用建議', item.can_adopt ? '換成系統建議的新規則' : '這一項沒有建議可以採用', !item.can_adopt)}${option('custom', '自己改', '自己調整分子或分母的條件')}${option('skip', '不用改', '維持系統目前的規則')}
      </div>
      ${rules}
      ${editor}
      <label class="d-block mt-3">原因(選填)<input type="text" class="form-control mt-1" maxlength="200" data-reason value="${escapeHtml(decision.reason || '')}"></label>
      ${texts}</article>`;
  };

  // -------------------------------------------------------------------------
  // 試算
  // -------------------------------------------------------------------------
  const trialFormHtml = () => {
    if (!sources.length) {
      return '<p class="text-secondary mb-0">要試算的話，請先到<a href="/indicators">監測指標</a>上傳癌登資料，再回到這一頁。</p>';
    }
    return `<div class="announce-trial">
      <label>癌登資料<select id="trialSource" class="form-select">${sources.map(item => `<option value="${escapeHtml(item.file_id)}">${escapeHtml(item.filename)}（${item.record_count} 筆）</option>`).join('')}</select></label>
      <label>起始診斷年<input id="trialStart" type="number" class="form-control" min="1" max="9999"></label>
      <label>結束診斷年<input id="trialEnd" type="number" class="form-control" min="1" max="9999"></label>
      <button type="button" class="btn btn-outline-dark" data-trial>試算</button></div>
      <p id="trialStatus" class="mt-2 mb-0" role="status" aria-live="polite"></p><div id="trialResult"></div>`;
  };
  const fillYears = () => {
    const source = sources.find(item => item.file_id === document.getElementById('trialSource')?.value);
    const years = (source?.years || []).map(Number).filter(Number.isFinite);
    if (!years.length) return;
    document.getElementById('trialStart').value = Math.min(...years);
    document.getElementById('trialEnd').value = Math.max(...years);
  };
  const countText = item => `${item.numerator} / ${item.denominator}${item.percentage == null ? '' : `（${item.percentage}%）`}${item.calculation_error ? `<br><span class="text-danger">${escapeHtml(item.calculation_error)}</span>` : ''}`;
  const moveText = moves => {
    const part = (item, text) => item.count ? `${text} ${item.count} 筆（第 ${item.rows.join('、')} 筆${item.count > item.rows.length ? '…' : ''}）` : '';
    const lines = Object.entries(sides).flatMap(([side, label]) => [
      part(moves[side].added, `${label}多了`), part(moves[side].removed, `${label}少了`)]).filter(Boolean);
    return lines.length ? lines.map(escapeHtml).join('<br>') : '沒有差異';
  };
  const trialHtml = data => `<div class="announce-table-wrap"><table class="announce-history mt-2"><thead><tr><th>指標</th><th>目前規則<br>分子 / 分母</th><th>新規則<br>分子 / 分母</th><th>哪些資料不同</th></tr></thead>
    <tbody>${data.rows.map(row => `<tr><td>${escapeHtml(row.title)}</td><td>${countText(row.old)}</td><td>${countText(row.new)}</td><td>${row.old.denominator || row.new.denominator ? moveText(row.moves) : '這份資料沒有符合的個案，看不出差異'}</td></tr>`).join('')}</tbody></table></div>
    <p class="text-secondary small mt-2 mb-0">「第幾筆」是指資料檔中的順序，不含標題列。只列出選了「採用建議」或「自己改」的指標。</p>`;
  // 決定改變後，先前的試算結果就不適用了。
  const clearTrial = () => {
    const result = document.getElementById('trialResult');
    if (!result?.innerHTML) return;
    result.innerHTML = '';
    document.getElementById('trialStatus').textContent = '決定已改變，請重新試算。';
  };

  // -------------------------------------------------------------------------
  // 整個區塊
  // -------------------------------------------------------------------------
  const pending = () => draft.items.filter(item => !decisions[item.key]?.action
    || (decisions[item.key].action === 'custom' && !Object.keys(decisions[item.key].trees || {}).length));
  const updateProgress = () => {
    const left = pending().length;
    const ready = Boolean(draft.items.length) && !left && !busy;
    const incompleteNote = document.getElementById('draftIncompleteNote');
    incompleteNote.textContent = left ? `尚有 ${left} 項未完成` : '';
    document.getElementById('draftYear').disabled = !ready;
    document.getElementById('draftDescription').disabled = !ready;
    document.getElementById('draftSubmit').disabled = !ready;
    const status = draft.submission?.status;
    showStep(status === 'PUBLISHED' ? 5 : status === 'PENDING' ? 4 : left ? 2 : 3);
  };
  const submissionHtml = item => item ? `<div class="alert alert-info">這份比對已在 ${escapeHtml(item.at)} 由 ${escapeHtml(item.by)} 做成「${escapeHtml(item.name)}」，目前狀態：${versionStatus[item.status] || escapeHtml(item.status)}。<a href="/indicators/definition-review">前往審核頁</a></div>` : '';
  const addedHtml = () => added.length ? `<div class="alert alert-warning">
      <p class="mb-1"><strong>公告新增了 ${added.length} 項系統沒有的指標，這裡不會自動加入：</strong></p>
      <ul>${added.map(item => `<li>${escapeHtml(`${item.cancer} ${item.number}：${item.name}`)}${item.self_reported ? '（醫院自行申報，癌登資料算不出來，不用加）' : ''}（公告第 ${item.page} 頁）</li>`).join('')}</ul>
      <p class="mb-0">${draft.items.length ? '先完成下面的決定並送審，再' : '請'}到<a href="/indicators/definitions">指標定義維護</a>${draft.items.length ? '選那個待審核的版本，按「編輯待審版本」' : '建立新版本'}，切換到該癌別，在最下面按「新增指標」。</p></div>` : '';
  // 寫在指標表格以外的更動，資料庫沒有對應的欄位，只供參考，不用決定。
  const notesHtml = () => {
    const { notes, image_pages: images } = draft.check;
    if (!notes.length && !images.length) return '';
    return `${notes.length ? `<div class="announce-notes-intro"><i class="bi bi-info-circle-fill text-primary" aria-hidden="true"></i><p>這些寫在指標表格以外，不用選，也會列在下載的 Excel 裡。如果內容會影響某一項指標的條件，請在那一項選「自己改」；上面沒有那一項時，到<a href="/indicators/definitions">指標定義維護</a>修改。</p></div>
      ${notes.map(note => `<details class="announce-item"><summary>${escapeHtml(note.title)}</summary><div class="announce-body">${shotsHtml(note)}</div></details>`).join('')}` : ''}
      ${images.length ? `<div class="alert alert-warning mt-3 mb-0"><i class="bi bi-exclamation-triangle-fill me-2" aria-hidden="true"></i>新公告第 ${images.join('、')} 頁的圖片和舊公告不同，圖片裡的字無法比對，請開啟 PDF 自己看。</div>` : ''}`;
  };

  // 其餘的指標全部列出來，點開才載入截圖。
  const allSection = document.getElementById('announceAll');
  const allBody = document.getElementById('announceAllBody');
  const groups = [
    ['slight', '有小差異，系統判斷不是更動', '逐字比對時發現不一樣，但系統沒有列為更動，建議看一下。'],
    ['text', '只改文字', '系統判斷不影響計算。'],
    ['match', '系統已符合', '公告有改，但系統的規則已經一致。'],
    ['other', '沒有對應的系統指標', '公告有更動，但系統沒有這項指標。'],
    ['same', '完全相同', '逐字比對後沒有不一樣的字（標點和空白不算）。'],
  ];
  const renderAll = () => {
    const decided = new Set(draft.items.flatMap(item => item.sources.map(source => tableOf(item, source)?.unit)));
    const rest = draft.check.tables.filter(table => !decided.has(table.unit) && table.state !== 'same')
      .map(table => ({ ...table, group: ['rule', 'judge'].includes(table.state) ? 'other' : table.state }));
    allBody.innerHTML = `<p class="text-secondary">上面沒有要你決定的 ${rest.length} 張表都在這裡。點開任何一項，就能對照新舊公告的截圖。</p>
      ${groups.map(([key, label, note]) => {
      const items = rest.filter(table => table.group === key);
      return items.length ? `<h3 class="announce-step">${label}（${items.length}）</h3><p class="text-secondary mb-0">${note}</p>
          ${items.map(table => `<details class="announce-item" data-unit="${table.unit}"><summary>${escapeHtml(`${table.cancer} ${table.number ?? '?'}　${table.name}`)}</summary><div class="announce-body"></div></details>`).join('')}` : '';
    }).join('')}`;
    allSection.hidden = false;
  };
  allBody.addEventListener('toggle', event => {
    const holder = event.target.open && event.target.querySelector?.(':scope > .announce-body');
    if (!holder || holder.innerHTML) return;
    holder.innerHTML = shotsHtml(draft.check.tables.find(table => table.unit === Number(event.target.dataset.unit)));
  }, true);

  const render = () => {
    renderAll();
    const notes = notesHtml();
    notesBody.innerHTML = notes;
    notesSection.hidden = !notes;
    trialSection.hidden = !draft.items.length;
    trialBody.innerHTML = draft.items.length ? trialFormHtml() : '';
    submitBar.hidden = !draft.items.length;
    submitSpacer.hidden = !draft.items.length;
    draftSummary.textContent = draft.items.length
      ? `共 ${draft.items.length} 項需要處理，每項選一種做法；送審建立「${draft.version.name}」待審版，核准後套用（原版不變）。`
      : '';
    draftSummary.hidden = !draft.items.length;
    if (!draft.items.length) {
      showStep(2);
      if (added.length || draft.check.notes.length || draft.check.image_pages.length) {
        body.innerHTML = `${submissionHtml(draft.submission)}${addedHtml()}<p class="mb-0">沒有需要決定的指標。</p>`;
        return;
      }
      body.innerHTML = `${submissionHtml(draft.submission)}<p class="mb-0">這次的更動不影響系統的計算規則，沒有需要決定的指標。</p>`;
      return;
    }
    document.getElementById('announceSubmitFields').innerHTML = `<label>適用年度<input id="draftYear" type="number" class="form-control" min="1" max="9999" value="${escapeHtml(draft.definition_year ?? '')}"></label>
      <label>版本說明（選填）<input id="draftDescription" type="text" class="form-control" maxlength="1000"></label>`;
    body.innerHTML = `<div id="draftSubmission">${submissionHtml(draft.submission)}</div>
      ${addedHtml()}
      <div id="draftItems">${draft.items.map(itemHtml).join('')}</div>`;
    fillYears();
    syncSubmitBarPosition();
    updateProgress();
  };
  const redrawItem = item => {
    const old = [...body.querySelectorAll('.announce-draft-item')].find(element => element.dataset.key === item.key);
    const holder = document.createElement('div');
    holder.innerHTML = itemHtml(item);
    old.replaceWith(holder.firstElementChild);
  };
  const itemOf = element => draft?.items.find(item => item.key === element.closest('.announce-draft-item')?.dataset.key);
  const decide = (item, values) => {
    decisions[item.key] = { ...decisions[item.key], ...values };
    remember();
    clearTrial();
    updateProgress();
  };

  body.addEventListener('change', event => {
    const item = itemOf(event.target);
    if (!item) return;
    if (event.target.type === 'radio') {
      const action = event.target.value;
      // 自己改時，從建議規則開始改；沒有建議就從目前的規則開始。
      const trees = action === 'custom' ? (decisions[item.key]?.trees || { ...item.suggestion }) : decisions[item.key]?.trees;
      decide(item, { action, trees });
      redrawItem(item);
      [...body.querySelectorAll('input[type="radio"]')].find(input => input.name === event.target.name && input.checked)?.focus();
    } else if (event.target.matches('[data-texts]')) decide(item, { update_texts: event.target.checked });
  });
  body.addEventListener('input', event => {
    if (!event.target.matches('[data-reason]')) return;
    const item = itemOf(event.target);
    decisions[item.key] = { ...decisions[item.key], reason: event.target.value };
    remember();
  });

  const editSide = async (item, side) => {
    const trees = decisions[item.key].trees || {};
    const tree = await window.openIndicatorRuleEditor(trees[side] || item.suggestion[side] || item.current[side], draft.field_labels);
    if (!tree) return;
    const next = { ...trees, [side]: tree };
    // 改回和目前相同，就不算有修改。
    if (JSON.stringify(tree) === JSON.stringify(item.current[side])) delete next[side];
    decide(item, { trees: next });
    redrawItem(item);
  };
  const runTrial = async button => {
    const status = document.getElementById('trialStatus');
    const id = resultId;
    button.disabled = true;
    status.className = 'mt-2 mb-0 text-secondary';
    status.textContent = '正在試算…';
    document.getElementById('trialResult').innerHTML = '';
    const asked = JSON.stringify(decisions);
    try {
      const data = await post('trial', {
        decisions: Object.fromEntries(Object.entries(decisions).filter(([, value]) => value.action)),
        file_id: document.getElementById('trialSource').value,
        year_start: document.getElementById('trialStart').value, year_end: document.getElementById('trialEnd').value,
      });
      if (id !== resultId) return;
      if (asked !== JSON.stringify(decisions)) { status.textContent = '決定已改變，請重新試算。'; return; }
      status.textContent = `試算完成：${data.filename}`;
      document.getElementById('trialResult').innerHTML = trialHtml(data);
    } catch (error) {
      if (id !== resultId) return;
      status.className = 'mt-2 mb-0 text-danger';
      status.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  };
  const submitDraft = async () => {
    const count = action => draft.items.filter(item => decisions[item.key].action === action).length;
    const again = draft.submission ? `這份比對先前已做成「${draft.submission.name}」，這次會再建立一個新的版本。` : '';
    const answer = await Swal.fire({
      title: '建立待審核版本？',
      text: `${again}採用建議 ${count('adopt')} 項、自己改 ${count('custom')} 項、不用改 ${count('skip')} 項。管理員核准後才會用在分析。`,
      showCancelButton: true, confirmButtonText: '建立', cancelButtonText: '取消', confirmButtonColor: '#262a31',
    });
    if (!answer.isConfirmed || busy) return;
    const status = document.getElementById('draftStatus');
    const id = resultId;
    busy = true;
    updateProgress();
    status.className = 'text-secondary';
    status.textContent = '正在建立版本…';
    try {
      const data = await post('submit', {
        decisions, definition_year: document.getElementById('draftYear').value,
        description: document.getElementById('draftDescription').value,
      });
      if (id !== resultId) return;
      draft.submission = data.submission;
      document.getElementById('draftSubmission').innerHTML = submissionHtml(data.submission);
      status.innerHTML = `已建立「${escapeHtml(data.submission.name)}」，等待管理員審核。<a href="/indicators/definition-review">前往審核頁</a>`;
    } catch (error) {
      if (id !== resultId) return;
      status.className = 'text-danger';
      status.textContent = error.message;
    } finally {
      busy = false;
      if (id === resultId) updateProgress();
    }
  };
  body.addEventListener('click', event => {
    const edit = event.target.closest('[data-edit]');
    if (edit) void editSide(itemOf(edit), edit.dataset.edit);
  });
  submitBar.addEventListener('click', event => {
    if (event.target.closest('[data-submit]')) void submitDraft();
  });
  trialSection.addEventListener('change', event => {
    if (event.target.id === 'trialSource') fillYears();
  });
  trialSection.addEventListener('click', event => {
    const trial = event.target.closest('[data-trial]');
    if (trial) void runTrial(trial);
  });

  document.addEventListener('announcement:result', async event => {
    const id = event.detail.id;
    resultId = id;
    added = event.detail.added || [];
    section.hidden = false;
    allSection.hidden = true;
    notesSection.hidden = true;
    trialSection.hidden = true;
    submitBar.hidden = true;
    submitSpacer.hidden = true;
    document.getElementById('draftSubmit').disabled = true;
    document.getElementById('draftStatus').textContent = '';
    body.innerHTML = '<p class="text-secondary mb-0">正在擬出建議規則，第一次約需二十幾秒…</p>';
    try {
      const [data, stored] = await Promise.all([
        fetchJson(`${api}/${encodeURIComponent(id)}/draft`),
        // 讀不到資料檔時只是不能試算，不影響確認和送審。
        fetchJson('/api/indicators/sources').catch(() => ({ sources: [] }))]);
      if (id !== resultId) return;
      draft = data;
      sources = stored.sources;
      decisions = recall();
      render();
    } catch (error) {
      if (id === resultId) body.innerHTML = `<p class="text-danger mb-0">${escapeHtml(error.message)}</p>`;
    }
  });
})();
