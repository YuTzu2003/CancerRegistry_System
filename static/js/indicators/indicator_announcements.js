(() => {
  const root = document.getElementById('announcementCompare');
  if (!root) return;

  const labels = JSON.parse(root.dataset.statusLabels);
  const fieldGroups = JSON.parse(root.dataset.fieldGroups);
  const order = ['rule', 'judge', 'match', 'text'];
  const form = document.getElementById('announceForm');
  const submit = document.getElementById('announceSubmit');
  const statusEl = document.getElementById('announceStatus');
  const resultSection = document.getElementById('announceResult');
  const resultBody = document.getElementById('announceResultBody');
  const resultTotal = document.getElementById('announceResultTotal');
  const downloadButton = document.getElementById('announceDownload');
  const detailsSection = document.getElementById('announceDetails');
  const detailsBody = document.getElementById('announceDetailsBody');
  const historySection = document.getElementById('announceHistory');
  const historyBody = document.getElementById('announceHistoryBody');
  const api = '/api/indicators/announcements';
  let current = null;
  let filter = 'important';

  const escapeHtml = value => String(value ?? '').replace(/[&<>"']/g, char => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[char]));
  const showStatus = (message, isError = false) => {
    statusEl.textContent = message;
    statusEl.className = isError ? 'text-danger' : 'text-secondary';
  };
  const fetchJson = async (url, options = {}) => {
    const response = await fetch(url, { credentials: 'same-origin', ...options });
    const data = await response.json().catch(() => ({}));
    if (!response.ok || !data.ok) throw new Error(data.error || '無法完成要求，請稍後再試。');
    return data;
  };
  const badge = status => `<span class="announce-status announce-status-${status}">${labels[status]}</span>`;
  const segments = parts => parts.map(part => part.changed
    ? `<mark>${escapeHtml(part.text)}</mark>` : escapeHtml(part.text)).join('') || '（空白）';
  const appliesTo = item => item.applies_to && !item.name.includes('適用於') ? `（適用於${item.applies_to}）` : '';
  const title = item => `${item.number ?? '?'}. ${item.name}${appliesTo(item)}`;

  const fieldHtml = field => `<div class="announce-field">
    <h4>${badge(field.status)}${escapeHtml(field.label)}</h4>
    <ul class="announce-findings">${field.findings.map(item => `<li>${escapeHtml(item.text)}</li>`).join('')}</ul>
    <div class="announce-texts">
      <div class="announce-text"><b>舊公告</b>${segments(field.old)}</div>
      <div class="announce-text is-new"><b>新公告</b>${segments(field.new)}</div>
    </div></div>`;

  // 計算規則排在最前面，說明文字其次；系統用不到的欄位只提一行。
  const fieldsHtml = fields => {
    const rules = fields.filter(field => fieldGroups.rule.includes(field.field));
    const others = fields.filter(field => fieldGroups.other.includes(field.field));
    const texts = fields.filter(field => !rules.includes(field) && !others.includes(field));
    const group = (heading, items) => items.length ? `<p class="announce-group">${heading}</p>${items.map(fieldHtml).join('')}` : '';
    return group('計算規則', rules) + group('說明文字', texts)
      + (others.length ? `<p class="text-secondary small mt-3 mb-0">${others.map(field => escapeHtml(field.label)).join('、')}也有更動，系統沒有使用，不影響計算。</p>` : '');
  };
  // 「需要你決定的指標」裡的公告原文也用同一種畫法。
  window.announcementFieldsHtml = fieldsHtml;

  const itemHtml = item => `<details class="announce-item">
    <summary>${badge(item.status)}${item.in_system ? '' : '<span class="announce-status announce-status-none">系統沒有這項指標</span>'}${escapeHtml(title(item))}</summary>
    <div class="announce-body">
      ${item.notes.map(note => `<p class="mt-3 mb-0">${escapeHtml(note)}</p>`).join('')}
      ${fieldsHtml(item.fields)}
      <p class="text-secondary small mt-3 mb-0">公告第 ${item.page} 頁</p>
    </div></details>`;

  const groupHtml = (items, render) => {
    const groups = new Map();
    items.forEach(item => groups.set(item.cancer, [...(groups.get(item.cancer) || []), item]));
    return [...groups].map(([cancer, list]) =>
      `<div class="announce-cancer"><h3>${escapeHtml(cancer)}</h3>${render(list)}</div>`).join('');
  };
  const listHtml = render => list => `<ul class="announce-list">${list.map(item => `<li>${render(item)}</li>`).join('')}</ul>`;

  const renderChanges = () => {
    const items = current.result.changes.filter(item => filter === 'important' ? item.status !== 'text' : item.status === filter);
    document.getElementById('announceChanges').innerHTML = items.length
      ? groupHtml(items, list => list.map(itemHtml).join(''))
      : '<p class="text-secondary mb-0">沒有這一類的更動。</p>';
    detailsBody.querySelectorAll('.announce-filter').forEach(button =>
      button.setAttribute('aria-pressed', String(button.dataset.status === filter)));
  };

  const renderResult = record => {
    current = record;
    filter = 'important';
    const { result } = record;
    const button = (status, text, count) => `<button type="button" class="announce-filter" data-status="${status}">${text}<strong>${count}</strong></button>`;
    const section = (heading, note, html) => `<details class="announce-item mt-3"><summary><strong>${heading}</strong></summary><div class="announce-body"><p class="text-secondary mt-3 mb-0">${note}</p>${html}</div></details>`;
    resultTotal.textContent = `新公告共 ${result.total} 項指標`;
    downloadButton.href = `${api}/results/${record.id}/excel`;
    downloadButton.hidden = false;
    resultBody.innerHTML = `
      <div class="announce-meta">
        <div class="announce-revisions">
          <article class="announce-revision"><p class="announce-revision-label">舊公告</p><strong>${escapeHtml(record.old.period_text)}</strong><p>${escapeHtml(record.old.filename)}</p></article>
          <article class="announce-revision is-new"><p class="announce-revision-label">新公告</p><strong>${escapeHtml(record.new.period_text)}</strong><p>${escapeHtml(record.new.filename)}</p></article>
        </div>
        <div class="announce-meta-summary">
          <p class="text-secondary">對照的系統版本：${escapeHtml(record.version.name)}</p>
        </div>
      </div>
      ${result.warnings.length ? `<div class="alert alert-warning"><ul class="mb-0">${result.warnings.map(text => `<li>${escapeHtml(text)}</li>`).join('')}</ul></div>` : ''}`;
    detailsBody.innerHTML = `
      <div class="announce-filters" role="group" aria-label="篩選判斷結果">
        ${button('important', '重要更動', result.changes.length - result.counts.text)}${order.map(status => button(status, labels[status], result.counts[status])).join('')}
      </div>
      <div id="announceChanges"></div>
      ${result.system_gaps.length ? section(`公告沒有更動，但系統規則和公告不同（${result.system_gaps.length} 項）`,
      '這些不是這次公告造成的差異，請對照公告確認系統規則是否要修正。',
      groupHtml(result.system_gaps, listHtml(item => `${escapeHtml(title(item))}${item.texts.map(text => `<br><span class="text-secondary">${escapeHtml(text)}</span>`).join('')}`))) : ''}
      ${result.missing_in_system.length ? section(`系統沒有的指標（${result.missing_in_system.length} 項）`,
        '公告有列、但系統目前沒有設定的指標。',
        groupHtml(result.missing_in_system, listHtml(item => `${escapeHtml(title(item))}${item.self_reported ? '<span class="text-secondary">（醫院自行申報）</span>' : ''}`))) : ''}
      ${result.not_announced.length ? section(`公告沒有列出、但系統有的指標（${result.not_announced.length} 項）`,
          '新公告裡找不到這些指標，請確認是否仍要保留。',
          groupHtml(result.not_announced, listHtml(item => escapeHtml(`${item.number}. ${item.name}`)))) : ''}`;
    resultSection.hidden = false;
    detailsSection.hidden = false;
    renderChanges();
    document.dispatchEvent(new CustomEvent('announcement:result', {
      detail: {
        id: record.id,
        // 公告新增、系統還沒有的指標，沒有現有規則可以改，要另外提醒。
        added: result.changes.filter(item => item.kind === 'added' && !item.in_system),
      }
    }));
  };

  detailsBody.addEventListener('click', event => {
    const button = event.target.closest('.announce-filter');
    if (!button) return;
    filter = button.dataset.status;
    renderChanges();
  });

  const openResult = async id => {
    const data = await fetchJson(`${api}/results/${encodeURIComponent(id)}`);
    renderResult(data.result);
  };
  const rememberResult = id => {
    const url = new URL(window.location.href);
    url.searchParams.set('result', id);
    window.history.replaceState(null, '', url);
  };

  const toggleUpload = side => {
    const select = document.getElementById(`${side}Announcement`);
    document.getElementById(`${side}FileWrap`).hidden = Boolean(select.value);
  };

  const refresh = async (useLatestAsOld = false) => {
    const data = await fetchJson(api);
    ['old', 'new'].forEach(side => {
      const select = document.getElementById(`${side}Announcement`);
      const previous = select.value;
      select.innerHTML = '<option value="">上傳新的 PDF</option>' + data.announcements.map(item =>
        `<option value="${item.id}">${escapeHtml(`${item.period_text}（${item.filename}）`)}</option>`).join('');
      select.value = previous;
      // 舊公告預設帶入上一次的最新公告，之後只需要上傳新的一份。
      if (useLatestAsOld && side === 'old' && data.announcements.length) select.value = data.announcements[0].id;
      toggleUpload(side);
    });
    historySection.hidden = !data.results.length;
    historyBody.innerHTML = data.results.map(item => `<tr>
      <td>${escapeHtml(item.created_at)}<br><span class="text-secondary small">${escapeHtml(item.created_by)}</span></td>
      <td>${escapeHtml(item.old.period_text)} → ${escapeHtml(item.new.period_text)}</td>
      <td>${escapeHtml(item.version.name)}</td>
      <td>${order.map(status => `${labels[status]} ${item.counts[status]}`).join('、')}</td>
      <td><button type="button" class="btn btn-outline-secondary btn-sm text-nowrap" data-result="${item.id}">查看</button></td></tr>`).join('');
  };

  historyBody.addEventListener('click', async event => {
    const button = event.target.closest('[data-result]');
    if (!button) return;
    try {
      await openResult(button.dataset.result);
      rememberResult(button.dataset.result);
      resultSection.scrollIntoView({ behavior: 'smooth' });
    } catch (error) {
      showStatus(error.message, true);
    }
  });
  ['old', 'new'].forEach(side =>
    document.getElementById(`${side}Announcement`).addEventListener('change', () => toggleUpload(side)));

  form.addEventListener('submit', async event => {
    event.preventDefault();
    const body = new FormData();
    for (const [side, label] of [['old', '舊公告'], ['new', '新公告']]) {
      const stored = document.getElementById(`${side}Announcement`).value;
      const file = document.getElementById(`${side}File`).files[0];
      if (stored) body.append(`${side}_id`, stored);
      else if (file) body.append(`${side}_file`, file);
      else { showStatus(`請選擇${label}。`, true); return; }
    }
    submit.disabled = true;
    showStatus('正在讀取公告並比對，第一次讀取的檔案約需十幾秒…');
    try {
      const data = await fetchJson(`${api}/compare`, { method: 'POST', body });
      renderResult(data.result);
      rememberResult(data.result.id);
      showStatus('比對完成。');
      await refresh();
      resultSection.scrollIntoView({ behavior: 'smooth' });
    } catch (error) {
      showStatus(error.message, true);
    } finally {
      submit.disabled = false;
    }
  });

  (async () => {
    try {
      await refresh(true);
      const id = new URLSearchParams(window.location.search).get('result');
      if (id) await openResult(id);
    } catch (error) {
      showStatus(error.message, true);
    }
  })();
})();
