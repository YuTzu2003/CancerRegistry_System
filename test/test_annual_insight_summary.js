const assert = require('node:assert/strict');
const fs = require('node:fs');

// Exercise the same summary builder used by both annual report and regeneration.
const source = fs.readFileSync('static/js/dashboard/dashboard_control.js', 'utf8');
const start = source.indexOf('const annualNumber =');
const end = source.indexOf('// 單張圖表的「重新產生敘述」', start);
assert.ok(start >= 0 && end > start, 'annual summary builder must be present');
const build = new Function(`${source.slice(start, end)}; return buildAnnualInsightPayload;`)();

const stage = build('AJCC Stage Distribution', {
  stage_labels: ['II', 'IVC', 'III'], stage_totals: [4, 3, 3],
  analyzable_count: 12, included_count: 10, unknown_count: 2, not_applicable_count: 0
}).verified_summary;
assert.equal(stage.excluded_unknown, 2);
assert.equal(stage.excluded_not_applicable, 0);
assert.equal(stage.percentage_denominator, 10);
assert.deepEqual(stage.minimum_nonzero_stages.map(item => item.label), ['IVC', 'III']);

const median = build('年齡中位數', {
  male_count: 0, female_count: 1, total_age_count: 1, male: 0, female: 86, total: 86
}).verified_summary;
assert.equal(median.male_median_age, null);
assert.equal(median.female_median_age, 86);
assert.equal('total_median_age' in median, false);
console.log('annual summary checks passed');
