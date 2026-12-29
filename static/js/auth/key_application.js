document.querySelectorAll(".copy-key").forEach((button) => {
    button.addEventListener("click", async () => {
      const response = await fetch(button.dataset.copyUrl);
      const data = await response.json();
      if (!response.ok) {
        Swal.fire({ icon: 'error', title: '複製失敗', text: data.error, confirmButtonColor: '#2563eb' });
        return;
      }
      await navigator.clipboard.writeText(data.key);
      button.innerHTML = '<i class="bi bi-check-lg"></i>';
      button.setAttribute("aria-label", "已複製 Key");
    });
  });

// 至少要勾選一種資料，用瀏覽器內建的必填提示。
const scopeInputs = [...document.querySelectorAll('input[name="scopes"]')];
const checkScopes = () => scopeInputs[0]?.setCustomValidity(scopeInputs.some(input => input.checked) ? '' : '請至少勾選一種要修改的資料。');
scopeInputs.forEach(input => input.addEventListener('change', checkScopes));
checkScopes();

// 開始、結束時間：即時顯示借用多久，並用瀏覽器內建提示擋下不合理的時間。
const period = document.querySelector('.key-period');
if (period) {
  const [start, end] = [document.getElementById('startTime'), document.getElementById('endTime')];
  const summary = document.getElementById('periodSummary');
  const maxDays = Number(period.dataset.maxDays);
  const minute = 60000;
  const two = number => String(number).padStart(2, '0');
  const toInput = date => `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}T${two(date.getHours())}:${two(date.getMinutes())}`;
  const showPeriod = () => {
    end.setCustomValidity('');
    let message = `最長可借用 ${maxDays} 天。`;
    let style = '';
    if (start.value && end.value) {
      const minutes = Math.round((new Date(end.value) - new Date(start.value)) / minute);
      const error = minutes <= 0 ? '結束時間必須晚於開始時間。'
        : new Date(end.value) <= new Date() ? '結束時間必須晚於現在。'
        : minutes > maxDays * 1440 ? `借用時間最長 ${maxDays} 天。` : '';
      end.setCustomValidity(error);
      const parts = [[Math.floor(minutes / 1440), '天'], [Math.floor(minutes % 1440 / 60), '小時'], [minutes % 60, '分鐘']];
      message = error || `共借用 ${parts.filter(([number]) => number).map(([number, unit]) => `${number} ${unit}`).join(' ')}`;
      style = error ? 'is-error' : 'is-set';
    }
    summary.textContent = message;
    summary.className = `key-period-summary ${style}`;
  };
  period.querySelector('[data-start-now]').addEventListener('click', () => { start.value = toInput(new Date()); showPeriod(); });
  period.querySelectorAll('[data-add-days]').forEach(button => button.addEventListener('click', () => {
    if (!start.value) start.value = toInput(new Date());
    const date = new Date(start.value);
    date.setDate(date.getDate() + Number(button.dataset.addDays));
    end.value = toInput(date);
    showPeriod();
  }));
  [start, end].forEach(input => input.addEventListener('input', showPeriod));
  start.form.addEventListener('submit', showPeriod, true);
  showPeriod();
}
