const assert = require('node:assert/strict');
const fs = require('node:fs');

// 直接取用監測指標頁的判斷程式，確認哪些癌別可以產生敘述。
const page = fs.readFileSync('modules/blueprint/indicators/templates/indicators.html', 'utf8');
new Function(page.slice(page.lastIndexOf('<script>') + 8, page.lastIndexOf('</script>')));
const start = page.indexOf('  const indicatorThresholdState =');
const end = page.indexOf('  const missingThresholdButtons =', start);
assert.ok(start >= 0 && end > start, 'threshold helpers must be present');
const page_ = new Function(`
  const narrativeStyle = { value: 'balanced' }, startSelect = { value: '2020' }, endSelect = { value: '2021' };
  const definitionVersionSelect = { value: 'default' };
  const thresholdDrafts = new Set(), indicatorNarrativePending = new Set(), indicatorNarrativeCache = new Map();
  ${page.slice(start, end)}
  return { thresholdDrafts, indicatorNarrativePending, indicatorNarrativeCache, indicatorNarrativeContext,
    indicatorNarrativeKey, indicatorsMissingThreshold, indicatorThresholdsComplete, groupNarrativeReports, missingThresholdMessage };
`)();

const indicator = (id, target, extra = {}) => ({
  id, name: `指標${id}`, direction: 'positive', numerator: 8, denominator: 10, percentage: 80,
  target_value: target, target_operator: target == null ? null : '>=', ...extra
});
const pancreas = { cancer_key: 'Pancreas', indicators: [indicator(1, 70), indicator(7, null, { not_applicable: true })] };
const breast = { cancer_key: 'Breast', indicators: [indicator(1, 0), indicator(3, null), indicator(7, null)] };
const labels = { Pancreas: '胰臟癌', Breast: '乳癌' };
const keys = (groups) => Object.fromEntries(Object.entries(groups).map(([name, reports]) => [name, reports.map((r) => r.cancer_key)]));
const groups = () => keys(page_.groupNarrativeReports([pancreas, breast], labels));

// 不適用的指標不需要閾值，且送出的內容不能是「尚未設定」（後端會拒絕）。
assert.equal(page_.indicatorThresholdsComplete(pancreas), true);
assert.equal(page_.indicatorNarrativeContext(pancreas, '胰臟癌').indicators[1].threshold, '不適用');

// 閾值 0 是有效設定；缺少的指標要逐一列出。
assert.deepEqual(page_.indicatorsMissingThreshold(breast).map((item) => item.id), [3, 7]);
assert.deepEqual(groups(), { ready: ['Pancreas'], pending: [], done: [], missing: ['Breast'] });

// 匯出提示：癌別不多時列出指標編號，太多時只列癌別名稱。
assert.equal(page_.missingThresholdMessage([], labels), '');
assert.equal(page_.missingThresholdMessage([breast], labels), '還有 1 個癌別的閾值未完成：乳癌（指標 3、7）。請先填完再匯出報告。');
assert.equal(page_.missingThresholdMessage([breast, breast, breast, breast], labels).includes('指標 3'), false);

// 已有敘述的癌別要跳過；閾值變動後才需要重跑。
page_.indicatorNarrativeCache.set(page_.indicatorNarrativeKey(pancreas, '胰臟癌'), '敘述');
assert.deepEqual(groups().done, ['Pancreas']);
pancreas.indicators[0].target_value = 75;
assert.deepEqual(groups().ready, ['Pancreas']);
page_.indicatorNarrativePending.add(page_.indicatorNarrativeKey(pancreas, '胰臟癌'));
assert.deepEqual(groups().pending, ['Pancreas']);

// 畫面上改過但尚未存成功的閾值，不能拿舊值去產生敘述。
page_.thresholdDrafts.add('Pancreas:1');
assert.deepEqual(groups().missing, ['Pancreas', 'Breast']);

console.log('indicator threshold tests passed');
