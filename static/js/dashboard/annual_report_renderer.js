(function(global) {
  const DEFAULT_AGE_GROUPS = [
    '≤19', '20-24', '25-29', '30-34', '35-39',
    '40-44', '45-49', '50-54', '55-59', '60-64',
    '65-69', '70-74', '75-79', '80-84', '≥85'
  ];
  const GENDER_AGE_COLORS = Object.freeze({
    male: '#5470C6',
    female: '#EE6666',
    total: '#91CC75'
  });
  const STAGE_COLORS = Object.freeze([
    '#F3AE9F', '#E9CB92', '#C3E4C3', '#A7B9DF',
    '#C8B0DC', '#79BBB5', '#F3B68C', '#D2BD89',
    '#F2E89D', '#B3C27C', '#DAA9B4', '#8DCCDB'
  ]);
  function stageSegmentStyle(index) {
    return { color: STAGE_COLORS[index % STAGE_COLORS.length] };
  }
  function stageSeparatorData(rows) {
    const separators = [];
    (rows || []).forEach(row => {
      const values = (row.values || []).map(value => Number(value || 0));
      let remaining = values.filter(value => value > 0).length;
      let cumulative = 0;
      values.forEach(value => {
        if (value <= 0) return;
        cumulative += value;
        remaining -= 1;
        if (remaining > 0) {
          separators.push([Number(cumulative.toFixed(4)), String(row.age || '')]);
        }
      });
    });
    return separators;
  }
  // ECharts calculates one uniform width for every age group in a chart.
  // The maximum keeps the bars from becoming oversized on wide displays.
  const GENDER_AGE_BAR_MAX_WIDTH = 14;
  const RESULT_TAB_ENGLISH = Object.freeze({
    '性別年齡分佈': 'Sex and age distribution',
    '性別年齡分布': 'Sex and age distribution',
    '年齡中位數': 'Median age',
    '可分析個案與確診個案': 'Analyzable and confirmed cases',
    '組織型態': 'Histology',
    '個案分類': 'Case classification',
    '期別': 'Stage',
    '分期呈現最細碼': 'Detailed stage',
    '分期不呈現最細碼': 'Stage summary',
    '期別與首次療程': 'Stage and first course treatment',
    '期別與手術術式': 'Stage and surgical procedure',
    '存活率': 'Survival',
    '歷年年齡中位數': 'Median age over time',
    '歷年期別分佈': 'Stage distribution over time',
    '歷年新診斷件數': 'New diagnoses over time',
    '本院常見癌症': 'Common cancers at our hospital'
  });
  function resultTabLabel(label, language) {
    return language === 'en' ? (RESULT_TAB_ENGLISH[label] || label) : label;
  }
  function surgeryTableKey(table, index) {
    return `${table?.manual_key || 'unknown'}::${table?.system || 'stage'}::${index}`;
  }
  function surgeryInsightKey(table, index) {
    return `期別與手術術式|${surgeryTableKey(table, index)}`;
  }
  const SURGERY_STAGE_MANUALS = Object.freeze({
    FIGO: ['Cervix_Uteri', 'Corpus_Uteri', 'Ovary'],
    MAC: ['Colon', 'Rectum'], BCLC: ['Liver'], SCLC: ['Lung'],
    DSS: ['Plasma_cell_neoplasms'], DRE: ['Prostate'],
    'Breast Cancer Prognostic Stage': ['Breast'], Binet: ['CLL']
  });
  function surgeryStageApplicable(table) {
    return table?.system === 'AJCC' || (SURGERY_STAGE_MANUALS[table?.system] || []).includes(table?.manual_key);
  }
  const ANALYSIS_CONDITIONS = Object.freeze([
    { label: '性別年齡分佈', analysisId: 'chkIncidenceAge', comparisonId: 'compareItemGenderAge' },
    { label: '年齡中位數', analysisId: 'chkIncidenceMedian', comparisonId: 'compareItemAgeMedian' },
    { label: '可分析個案與確診個案', analysisId: 'chkDiagnosisAnalyzable', comparisonId: 'compareItemAnalyzable' },
    { label: '組織型態', analysisId: 'chkDiagnosisHistology', comparisonId: 'compareItemHistology' },
    { label: '個案分類', analysisId: 'chkDiagnosisClassification', comparisonId: 'compareItemClassification' },
    { label: 'AJCC期別分佈', analysisId: 'chkStageAjcc', comparisonId: 'compareItemStageAjcc' },
    { label: 'FIGO/MAC/BCLC/SCLC期別分佈', analysisId: 'chkStageOtherSystems', comparisonId: 'compareItemStageOtherSystems' },
    { label: '期別與首次療程', analysisId: 'chkTreatmentFirstCourse', comparisonId: 'compareItemTreatmentFirstCourse' },
    { label: '期別與手術術式', analysisId: 'chkTreatmentSurgery', comparisonId: 'compareItemTreatmentSurgery' },
    { label: '存活率', analysisId: 'chkCrossYearSurvival', comparisonId: 'compareItemSurvival' },
    { label: '歷年年齡中位數', analysisId: 'chkCrossYearMedianAge', comparisonId: 'compareItemCrossMedianAge' },
    { label: '歷年期別分佈', analysisId: 'chkCrossYearStage', comparisonId: 'compareItemCrossStage' },
    { label: '歷年新診斷件數', analysisId: 'chkCrossYearNewCases', comparisonId: 'compareItemCrossNewCases' },
    { label: '本院常見癌症', analysisId: 'chkCrossYearCommonCancers', comparisonId: 'compareItemCommonCancers' }
  ]);

  function sum(values) {
    return (values || []).reduce((total, value) => total + Number(value || 0), 0);
  }

  function normalizeAgeGroupLabel(label) {
    const value = String(label ?? '');
    if (['<=19', '≤19', '≦19'].includes(value)) return '≤19';
    if (['>=85', '≥85', '≧85'].includes(value)) return '≥85';
    return value;
  }

  function normalizeGenderAgeData(genderAgeData) {
    const sourceCategories = Array.isArray(genderAgeData?.categories) && genderAgeData.categories.length
      ? genderAgeData.categories
      : DEFAULT_AGE_GROUPS;
    const categories = sourceCategories.map(normalizeAgeGroupLabel);
    const fillValues = values => {
      const source = Array.isArray(values) ? values : [];
      return categories.map((_, index) => Number(source[index] || 0));
    };

    return {
      categories,
      male: fillValues(genderAgeData?.male),
      female: fillValues(genderAgeData?.female),
      total: fillValues(genderAgeData?.total)
    };
  }

  function calculateGenderAgeMax(genderAgeData, sharedMax = null) {
    if (Number(sharedMax) > 0) return Number(sharedMax);
    const data = normalizeGenderAgeData(genderAgeData);
    const maxValue = Math.max(0, ...data.male, ...data.female, ...data.total);
    return Math.max(10, Math.ceil((maxValue * 1.15) / 5) * 5);
  }

  function axisLabelLines(value, maxLength = 68) {
    const lines = [];
    const segments = String(value ?? '')
      .trim()
      // 中文原位癌後綴視為名稱的一部分，不強制拆成下一行。
      .replace(/\s*(?=[[(])/g, '\n')
      .split('\n')
      .filter(Boolean);
    segments.forEach(segment => {
      let line = '';
      const segmentMaxLength = /^[[(]/.test(segment) ? 88 : 82;
      segment.split(/\s+/).filter(Boolean).forEach(word => {
        const candidate = line ? `${line} ${word}` : word;
        if (line && candidate.length > segmentMaxLength) {
          lines.push(line);
          line = word;
        } else {
          line = candidate;
        }
      });
      if (line) lines.push(line);
    });
    return lines.length ? lines : [''];
  }

  function rightAlignedAxisLabel(value, maxLength = 68) {
    return axisLabelLines(value, maxLength)
      .map(text => `{${/^[[(]/.test(text) ? 'bracket' : 'right'}|${text}}`)
      .join('\n');
  }

  function histologyRowHeight(names) {
    const maxLines = Math.max(1, ...(names || []).map(name => axisLabelLines(name).length));
    return Math.max(40, maxLines * 18 + 8);
  }

  function escapeHtml(value) {
    return String(value ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#039;');
  }

  function applyConditionCatalog(root = document, mode = 'analysis') {
    const idKey = mode === 'comparison' ? 'comparisonId' : 'analysisId';
    ANALYSIS_CONDITIONS.forEach(item => {
      const input = root.getElementById(item[idKey]);
      if (!input) return;
      input.value = item.label;
      const label = root.querySelector(`label[for="${item[idKey]}"]`);
      if (label) label.textContent = item.label;
    });
  }

  function getGenderAgeChartOption(genderAgeData, options = {}) {
    const data = normalizeGenderAgeData(genderAgeData);
    const labels = {
      male: options.labels?.male || '男性',
      female: options.labels?.female || '女性',
      total: options.labels?.total || '總計',
      age: options.labels?.age || '年齡',
      dataView: options.labels?.dataView || '資料檢視',
      close: options.labels?.close || '關閉',
      refresh: options.labels?.refresh || '重新整理',
      downloadImage: options.labels?.downloadImage || '下載圖片'
    };
    const legendLabels = [labels.male, labels.female, labels.total];

    return {
      title: {
        text: options.title || '',
        subtext: options.source || '',
        left: 'center',
        top: 0,
        textStyle: { fontSize: 18, fontWeight: 'bold' },
        subtextStyle: { fontSize: 12 }
      },
      tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
      grid: { left: 72, right: 72, top: 98, bottom: 74, containLabel: false },
      legend: { data: legendLabels, top: 52, left: 'center', itemGap: 12 },
      toolbox: {
        right: 16,
        top: 0,
        feature: {
          dataView: {
            show: true,
            readOnly: true,
            title: labels.dataView,
            lang: [labels.dataView, labels.close, labels.refresh],
            ...global.EChartsDataView.viewOnly
          },
          saveAsImage: { show: true, title: labels.downloadImage }
        }
      },
      xAxis: [{
        type: 'category',
        data: data.categories,
        name: labels.age,
        nameLocation: 'middle',
        nameGap: 30,
        axisPointer: { type: 'shadow' },
        axisTick: { alignWithLabel: true },
        axisLabel: { interval: 0 }
      }],
      yAxis: [{
        type: 'value',
        min: 0,
        max: calculateGenderAgeMax(data, options.sharedMax),
        minInterval: 1,
        splitNumber: 5,
        axisLabel: { formatter: '{value}' },
        splitLine: { lineStyle: { color: '#e5eaf3' } }
      }],
      series: [
        {
          name: labels.male,
          type: 'bar',
          data: data.male,
          barMaxWidth: GENDER_AGE_BAR_MAX_WIDTH,
          // Keep the three series visually grouped, while leaving a clear
          // separation both within and between age groups.
          barGap: '25%',
          barCategoryGap: '28%',
          itemStyle: { color: GENDER_AGE_COLORS.male }
        },
        {
          name: labels.female,
          type: 'bar',
          data: data.female,
          barMaxWidth: GENDER_AGE_BAR_MAX_WIDTH,
          itemStyle: { color: GENDER_AGE_COLORS.female }
        },
        {
          name: labels.total,
          type: 'bar',
          data: data.total,
          barMaxWidth: GENDER_AGE_BAR_MAX_WIDTH,
          z: 5,
          itemStyle: { color: GENDER_AGE_COLORS.total }
        }
      ]
    };
  }

  const CLASSIFICATION_LABELS = {
    '0_1_0': ['治療前死亡或病危', 'Died or critically ill before treatment'],
    '0_1_2': ['他院首次療程/本院僅提供諮詢', 'First course treatment elsewhere / Consultation only'],
    '0_1_5': ['另類治療', 'Alternative Therapy'],
    '0_1_6': ['拒絕治療', 'Treatment Refused'],
    '0_1_9': ['個案失聯', 'Lost to Follow-up'],
    '1_1_1': ['首次療程僅於本院完成', 'First Course Completed at Our Hospital'],
    '1_1_3': ['首次療程由本院與他院共同完成', 'Shared First Course Treatment with another hospital'],
    '1_1_4': ['首次療程為觀察、支持性或緩和治療', 'Observation / Supportive / Palliative Care'],
    '2_2_1': ['首次療程僅於本院完成', 'First Course Completed at Our Hospital'],
    '2_2_3': ['首次療程由本院與他院共同完成', 'Shared First Course Treatment with another hospital'],
    '2_2_4': ['首次療程為觀察、支持性或緩和治療', 'Observation / Supportive / Palliative Care'],
    '3_2_0': ['轉診至本院後死亡或病危出院', 'Died or Critically ill Before Treatment'],
    '3_2_2': ['本院後續追蹤治療/部分放療或維持治療', 'Follow-up or Subsequent Treatment / Partial Radiotherapy or Maintenance Therapy'],
    '3_2_5': ['他院另類治療，至本院追蹤治療', 'Alternative Therapy Elsewhere / Follow-up or Treatment'],
    '3_2_6': ['他院拒絕治療，至本院追蹤治療', 'Treatment Refused Elsewhere / Follow-up or Treatment'],
    '3_2_7': ['因癌症或治療併發症至本院就診', 'Cancer or Treatment-Related Complications'],
    '3_2_9': ['首次療程或既往治療狀況不明', 'Unknown First Course or Prior Treatment Status'],
    '3_3_0': ['他院首次療程，復發或惡化後轉診至本院死亡或病危出院', 'First Course Treatment Elsewhere /Died or Critically ill Before Treatment'],
    '3_3_2': ['他院首次療程，復發或惡化後至本院追蹤或治療', 'First Course Treatment Elsewhere / Follow-up or Treatment'],
    '3_3_4': ['他院未治療/密切觀察/僅緩和治療，復發或惡化後至本院追蹤或治療', 'No Treatment / Close Observation / Palliative Treatment Only Elsewhere; Follow-up or Treatment'],
    '3_3_5': ['他院另類治療，復發或惡化後至本院追蹤或治療', 'Alternative Therapy Elsewhere / Follow-up or Treatment'],
    '3_3_6': ['他院拒絕治療，復發或惡化後至本院追蹤或治療', 'Treatment Refused Elsewhere / Follow-up or Treatment'],
    '3_3_7': ['復發或惡化後，因癌症或治療併發症至本院就診', 'Cancer or Treatment-Related Complications'],
    '3_3_9': ['首次療程不詳，復發或惡化後至本院追蹤或治療', 'Unknown First Course Treatment / Follow-up or Treatment']
  };
  const CLASSIFICATION_TITLES = {
    '0': ['Class0 本院診斷，未於本院接受首次治療', 'Class0  Diagnosed at Our Hospital, No First Course Treatment'],
    '1': ['Class1 本院診斷，並於本院接受全部或部分首次治療。', 'Class1  Diagnosed & First Course Treatment at Our Hospital'],
    '2': ['Class2 他院診斷，於本院接受全部或部分首次治療。', 'Class2  Diagnosed Elsewhere, First Course Treatment at Our Hospital'],
    '3': ['Class3 他院診斷，未於本院接受首次治療，或因復發/持續癌症問題至本院就診。', 'Class3  Diagnosed Elsewhere, No First Course Treatment at Our Hospital']
  };
  // 畫面上個案分類表可能出現的所有資料鍵（群組總數、各細項、Class5）。
  const CLASSIFICATION_KEYS = [
    'class0_total', 'class1_total', 'class2_total', 'class3_total',
    '0_1_0', '0_1_2', '0_1_5', '0_1_6', '0_1_9',
    '1_1_1', '1_1_3', '1_1_4',
    '2_2_1', '2_2_3', '2_2_4',
    '3_2_0', '3_2_2', '3_2_5', '3_2_6', '3_2_7', '3_2_9',
    '3_3_0', '3_3_2', '3_3_4', '3_3_5', '3_3_6', '3_3_7', '3_3_9',
    '5_5_0'
  ];

  // 產生「個案分類分佈表」的 <tbody> 內容，年報與年度比較共用同一份清單與結構。
  // opts.isVisible(key) 決定某列是否顯示（年報：數值 >0；比較：兩期至少一期 >0）。
  function buildClassificationTableBody(data, opts = {}) {
    data = data || {};
    const en = !!opts.en;
    const totalLabel = opts.totalLabel || (en ? 'Total' : '合計');
    const isVisible = typeof opts.isVisible === 'function'
      ? opts.isVisible
      : key => Number(data[key] || 0) > 0;
    const total = Number(data.total_count || 0);
    const pct = count => `${(Number(count || 0) / (total || 1) * 100).toFixed(1)}%`;
    const groups = [
      { cls: '0', sections: [{ codes: ['0_1_0', '0_1_2', '0_1_5', '0_1_6', '0_1_9'] }] },
      { cls: '1', sections: [{ codes: ['1_1_1', '1_1_3', '1_1_4'] }] },
      { cls: '2', sections: [{ codes: ['2_2_1', '2_2_3', '2_2_4'] }] },
      { cls: '3', sections: [
        { title: en ? '(Class 3.2 – During First Course Treatment / No Recurrence / Unknown Recurrence Status)' : '(Class 3.2首次療程中/未復發/復發狀況不明)', codes: ['3_2_0', '3_2_2', '3_2_5', '3_2_6', '3_2_7', '3_2_9'] },
        { title: en ? '(Class 3.3 – Presentation After Recurrence or Progression)' : '(Class 3.3復發或惡化後至本院就診)', codes: ['3_3_0', '3_3_2', '3_3_4', '3_3_5', '3_3_6', '3_3_7', '3_3_9'] }
      ] }
    ];
    const row = code => {
      const count = Number(data[code] || 0);
      if (!isVisible(code)) return '';
      const space = en && (code.startsWith('3_2_') && code !== '3_2_0' || code.startsWith('3_3_') && code !== '3_3_0') ? ' ' : '';
      const label = `${CLASSIFICATION_LABELS[code][en ? 1 : 0]}${space}(${code.replaceAll('_', '.')})`;
      return `<tr><td class="ps-4">${label}</td><td class="text-end">${count || ''}</td><td class="text-end">${count ? pct(count) : ''}</td></tr>`;
    };
    let html = '';
    groups.forEach(group => {
      const totalKey = `class${group.cls}_total`;
      const count = Number(data[totalKey] || 0);
      if (!isVisible(totalKey)) return;
      html += `<tr class="table-light" style="border-top: 2px solid #6c757d;"><td style="font-size: 1.1em; font-weight: 900;">${CLASSIFICATION_TITLES[group.cls][en ? 1 : 0]}</td><td class="text-center fw-bold" style="font-weight: bold;">${count || ''}</td><td class="text-center fw-bold" style="font-weight: bold;">${count ? pct(count) : ''}</td></tr>`;
      group.sections.forEach(section => {
        if (section.title && !section.codes.some(code => isVisible(code))) return;
        const rows = section.codes.map(row).join('');
        if (rows) html += (section.title ? `<tr><td>${section.title}</td><td></td><td></td></tr>` : '') + rows;
      });
    });
    const class5 = Number(data['5_5_0'] || 0);
    if (isVisible('5_5_0')) html += `<tr class="table-light" style="border-top: 2px solid #6c757d;"><td style="font-size: 1.1em; font-weight: 900;">${en ? 'Class5  Cancer Diagnosed at Autopsy Only' : 'Class5 屍體解剖時才診斷為癌症'}(5.5.0)</td><td class="text-center fw-bold">${class5 || ''}</td><td class="text-center fw-bold">${class5 ? pct(class5) : ''}</td></tr>`;
    html += `<tr class="table-secondary fw-bold" style="font-weight: bold; border-top: 2px solid #6c757d;"><td class="text-center">${totalLabel}</td><td class="text-center">${Number(data.total_count || 0)}</td><td class="text-center">${total > 0 ? '100.0%' : '0.0%'}</td></tr>`;
    return html;
  }

  global.AnnualReportRenderer = Object.freeze({
    DEFAULT_AGE_GROUPS,
    GENDER_AGE_COLORS,
    STAGE_COLORS,
    stageSegmentStyle,
    stageSeparatorData,
    ANALYSIS_CONDITIONS,
    resultTabLabel,
    surgeryTableKey,
    surgeryInsightKey,
    surgeryStageApplicable,
    sum,
    normalizeAgeGroupLabel,
    normalizeGenderAgeData,
    calculateGenderAgeMax,
    axisLabelLines,
    rightAlignedAxisLabel,
    histologyRowHeight,
    escapeHtml,
    applyConditionCatalog,
    getGenderAgeChartOption,
    CLASSIFICATION_KEYS,
    buildClassificationTableBody
  });
})(window);
