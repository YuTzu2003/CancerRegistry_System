document.addEventListener("DOMContentLoaded", () => {
  const tabs = Array.from(document.querySelectorAll("[data-case-request-tab]"));
  const panels = Array.from(document.querySelectorAll("[data-case-request-panel]"));
  const managerPanels = Array.from(document.querySelectorAll("[data-case-request-manager-panel]"));
  const caseRequestForm = document.getElementById("caseRequestForm");
  const applicantEmail = document.getElementById("applicantEmail");
  const applicationDate = document.getElementById("applicationDate");
  const meetingDate = document.getElementById("meetingDate");
  const primarySite = document.getElementById("primarySite");
  const diagnosisStartYear = document.getElementById("diagnosisYearStart") || document.getElementById("diagnosisStartYear");
  const diagnosisEndYear = document.getElementById("diagnosisYearEnd") || document.getElementById("diagnosisEndYear");
  const specificCause = document.getElementById("specificCause");
  const submitButton = document.getElementById("caseRequestSubmitButton");
  const resetButton = document.getElementById("caseRequestResetButton");
  const caseRequestValidationMessage = document.getElementById("caseRequestValidationMessage");
  const requestNumber = document.getElementById("requestNumber");
  const secondarySiteDropdown = document.getElementById("secondarySiteDropdown");
  const secondarySiteOptions = document.querySelector("[data-secondary-site-options]");
  const secondarySiteSummary = document.getElementById("secondarySiteSummary");
  const siteOptionsElement = document.getElementById("caseRequestSiteOptionsData");
  const stageDropdown = document.getElementById("stageDropdown");
  const stageOptionsContainer = document.querySelector("[data-stage-options]");
  const stageSummary = document.getElementById("stageSummary");
  const stageValuesTitle = document.getElementById("stageValuesTitle");
  const otherStageUnavailableHint = document.getElementById("otherStageUnavailableHint");
  const stageSystemInputs = Array.from(document.querySelectorAll('input[name="stage_type"]'));
  const datasetSource = document.getElementById("caseDatasetSource");
  const datasetFile = document.getElementById("caseDatasetFile");
  const datasetCandidateId = document.getElementById("caseDatasetCandidateId");
  const datasetCandidateSummary = document.getElementById("caseDatasetCandidateSummary");
  const datasetStatus = document.getElementById("caseDatasetStatus");
  const datasetSaveButton = document.getElementById("caseDatasetSaveButton");
  const historyBody = document.getElementById("caseRequestHistoryBody");
  const historyRefresh = document.getElementById("caseRequestHistoryRefresh");
  const historyPanel = document.getElementById("caseRequestHistoryPanel");
  const canGenerateCases = historyPanel?.dataset.canGenerate === "1";
  const generateUrlTemplate = historyPanel?.dataset.generateUrlTemplate || "";
  const feedbackUrlTemplate = historyPanel?.dataset.feedbackUrlTemplate || "";
  const downloadUrlTemplate = historyPanel?.dataset.downloadUrlTemplate || "";
  let datasetValidationSequence = 0;
  let ignoreNextResetEvent = false;
  const siteOptions = siteOptionsElement ? JSON.parse(siteOptionsElement.textContent || "[]") : [];
  const EMAIL_PATTERN = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

  // Per-site diagnosis years and stage values from the active dataset.
  const siteDataUrl = caseRequestForm?.dataset.siteDataUrl || "";
  const siteDataCache = {};
  let siteDataSequence = 0;
  const captureYearOptions = (select) => (select ? Array.from(select.options).map((option) => ({ value: option.value, label: option.textContent })) : []);
  const initialStartYearOptions = captureYearOptions(diagnosisStartYear);
  const initialEndYearOptions = captureYearOptions(diagnosisEndYear);
  const OTHER_STAGE_SYSTEMS = { Liver: "BCLC", Cervix: "FIGO", Corpus: "FIGO", Ovary: "FIGO" };
  const formatAjccStageLabel = (value) => (String(value) === "999" ? "不分期別（含不詳）" : `第${value}期`);
  const formatOtherStageLabel = (value, site) => {
    const text = String(value);
    const system = OTHER_STAGE_SYSTEMS[site];
    if (text === "999") return system ? `${system} 不詳` : "不詳";
    if (system === "BCLC") return `BCLC ${text}`;
    if (system === "FIGO") return `FIGO 第${text}期`;
    return text;
  };
  const currentSiteData = () => (primarySite?.value ? siteDataCache[primarySite.value] : null);
  const otherStageSupported = () => {
    const info = currentSiteData();
    if (info) return (info.fnostage_values || []).some((value) => String(value) !== "999");
    return Boolean(OTHER_STAGE_OPTIONS[primarySite?.value]);
  };
  const rebuildYearOptions = (select, options, selectedValue) => {
    if (!select) return;
    select.replaceChildren();
    options.forEach(({ value, label }) => {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = label;
      select.append(option);
    });
    if (selectedValue !== null && selectedValue !== undefined) select.value = String(selectedValue);
  };
  const restoreInitialYearOptions = () => {
    rebuildYearOptions(diagnosisStartYear, initialStartYearOptions, "");
    rebuildYearOptions(diagnosisEndYear, initialEndYearOptions, "");
  };
  const applySiteYearOptions = (data) => {
    if (!data?.years?.length) return;
    const build = (selected) => [
      { value: "", label: "請選擇年度" },
      ...data.years.map((year) => ({ value: String(year), label: `民國 ${year} 年` })),
    ];
    rebuildYearOptions(diagnosisStartYear, build(data.start_year), data.start_year);
    rebuildYearOptions(diagnosisEndYear, build(data.end_year), data.end_year);
    if (diagnosisStartYear) diagnosisStartYear.disabled = false;
    if (diagnosisEndYear) diagnosisEndYear.disabled = false;
  };
  const loadSiteData = async (site) => {
    if (siteDataCache[site]) return siteDataCache[site];
    if (!siteDataUrl) return null;
    const sequence = ++siteDataSequence;
    const response = await fetch(`${siteDataUrl}?pri_site=${encodeURIComponent(site)}`, { headers: { Accept: "application/json" } });
    const data = await readDatasetJsonResponse(response);
    if (!response.ok) throw new Error(data.error || "無法取得此原發部位的年度與分期資料。");
    if (sequence !== siteDataSequence) return null;
    siteDataCache[site] = data;
    return data;
  };

  const setDatasetStatus = (message, type = "") => {
    if (!datasetStatus) return;
    datasetStatus.textContent = message;
    datasetStatus.className = type ? `is-${type}` : "";
  };

  const readDatasetJsonResponse = async (response) => {
    const contentType = response.headers.get("content-type") || "";
    if (!contentType.includes("application/json")) {
      if (response.status === 404) throw new Error("資料來源功能尚未載入，請重新整理系統後再試。");
      throw new Error("伺服器未回傳預期資料，請重新整理頁面後再試。");
    }
    try { return await response.json(); }
    catch (_error) { throw new Error("伺服器回應資料格式有誤，請稍後再試。"); }
  };

  // SweetAlert2 dialogs (same style as the system-wide utils popups) in
  // place of native window.confirm / window.alert.
  const showSwalConfirm = async (text, title = "確認操作") => {
    if (!window.Swal) return window.confirm(text);
    const result = await window.Swal.fire({
      title,
      text,
      icon: "question",
      showCancelButton: true,
      confirmButtonText: "確定",
      cancelButtonText: "取消",
      confirmButtonColor: "#2563eb",
      cancelButtonColor: "#6c757d",
    });
    return result.isConfirmed;
  };
  const showSwalSuccess = async (title, text) => {
    if (!window.Swal) { window.alert(text); return; }
    await window.Swal.fire({
      icon: "success",
      title,
      text,
      confirmButtonText: "OK",
      confirmButtonColor: "#2563eb",
    });
  };
  const showSwalError = async (text, title = "發生錯誤") => {
    if (!window.Swal) { window.alert(text); return; }
    await window.Swal.fire({
      icon: "error",
      title,
      text,
      confirmButtonText: "OK",
      confirmButtonColor: "#2563eb",
    });
  };

  datasetFile?.addEventListener("change", async () => {
    const validationSequence = ++datasetValidationSequence;
    const file = datasetFile.files[0];
    if (datasetCandidateId) datasetCandidateId.value = "";
    if (datasetSaveButton) datasetSaveButton.disabled = true;
    if (datasetCandidateSummary) datasetCandidateSummary.hidden = true;
    setDatasetStatus(file ? "正在驗證資料來源…" : "");
    if (!file || !datasetSource) return;

    const body = new FormData();
    body.append("case_file", file);
    try {
      const response = await fetch(datasetSource.dataset.candidateUrl, {
        method: "POST",
        headers: { Accept: "application/json" },
        body,
      });
      const data = await readDatasetJsonResponse(response);
      if (validationSequence !== datasetValidationSequence) return;
      if (!response.ok) throw new Error(data.error || "資料來源驗證失敗。");

      const summary = data.summary;
      datasetCandidateId.value = data.candidate_id;
      datasetCandidateSummary.querySelector("[data-candidate-hospital]").textContent = summary.hospital_name || "（未提供）";
      datasetCandidateSummary.querySelector("[data-candidate-years]").textContent = `民國 ${summary.diagnosis_start_year}–${summary.diagnosis_end_year} 年`;
      datasetCandidateSummary.querySelector("[data-candidate-count]").textContent = `${summary.included_row_count} 筆`;
      datasetCandidateSummary.querySelector("[data-candidate-css]").textContent = summary.has_status_css ? "可使用" : "未提供";
      datasetCandidateSummary.hidden = false;
      datasetSaveButton.disabled = false;
      setDatasetStatus("檔案驗證完成，確認後可設為申請使用來源。", "success");
    } catch (error) {
      if (validationSequence !== datasetValidationSequence) return;
      setDatasetStatus(error.message, "error");
    }
  });

  datasetSaveButton?.addEventListener("click", async () => {
    if (!datasetCandidateId?.value || !datasetSource) return;
    datasetSaveButton.disabled = true;
    setDatasetStatus("正在儲存資料來源…");
    const body = new FormData();
    body.append("dataset_candidate_id", datasetCandidateId.value);
    try {
      const response = await fetch(datasetSource.dataset.saveUrl, {
        method: "POST",
        headers: { Accept: "application/json" },
        body,
      });
      const data = await readDatasetJsonResponse(response);
      if (!response.ok) throw new Error(data.error || "資料來源儲存失敗。");
      datasetCandidateId.value = "";
      setDatasetStatus(`已上傳並切換為「${data.dataset.original_file_name || "新資料來源"}」，正在重新整理頁面…`, "success");
      window.setTimeout(() => window.location.reload(), 600);
    } catch (error) {
      datasetSaveButton.disabled = false;
      setDatasetStatus(error.message, "error");
    }
  });

  document.querySelectorAll(".case-dataset-activate-btn").forEach((button) => {
    button.addEventListener("click", async () => {
      if (!datasetSource) return;
      const datasetId = button.dataset.datasetId;
      const fileName = button.dataset.fileName || "此資料來源";
      if (!datasetId) return;
      if (!(await showSwalConfirm(`確定要切換為「${fileName}」作為使用中資料來源嗎？`, "切換資料來源"))) return;

      const urlTemplate = datasetSource.dataset.activateUrlTemplate || "";
      const url = urlTemplate.replace("__DATASET_ID__", encodeURIComponent(datasetId));
      button.disabled = true;
      setDatasetStatus(`正在切換為「${fileName}」…`);
      try {
        const response = await fetch(url, { method: "POST", headers: { Accept: "application/json" } });
        const data = await readDatasetJsonResponse(response);
        if (!response.ok) throw new Error(data.error || "切換資料來源失敗。");
        setDatasetStatus(`已切換為「${data.dataset.original_file_name || fileName}」，正在重新整理頁面…`, "success");
        window.setTimeout(() => window.location.reload(), 500);
      } catch (error) {
        button.disabled = false;
        setDatasetStatus(error.message, "error");
      }
    });
  });

  document.querySelectorAll(".case-dataset-delete-btn").forEach((button) => {
    button.addEventListener("click", async () => {
      if (!datasetSource) return;
      const datasetId = button.dataset.datasetId;
      const fileName = button.dataset.fileName || "此資料來源";
      if (!datasetId) return;
      if (!(await showSwalConfirm(`確定要刪除「${fileName}」資料來源嗎？此動作無法復原。`, "刪除資料來源"))) return;

      const urlTemplate = datasetSource.dataset.deleteUrlTemplate || "";
      const url = urlTemplate.replace("__DATASET_ID__", encodeURIComponent(datasetId));
      button.disabled = true;
      try {
        const response = await fetch(url, { method: "DELETE", headers: { Accept: "application/json" } });
        const data = await readDatasetJsonResponse(response);
        if (!response.ok) throw new Error(data.error || "刪除資料來源失敗。");
        await showSwalSuccess("已刪除", `已刪除「${data.dataset?.original_file_name || fileName}」。`);
        window.location.reload();
      } catch (error) {
        button.disabled = false;
        await showSwalError(error.message);
      }
    });
  });

  const AJCC_STAGE_OPTIONS = [
    ["0", "第 0 期"], ["1", "第 1 期"], ["2", "第 2 期"], ["3", "第 3 期"], ["4", "第 4 期"], ["999", "不分期別（含不詳）"],
  ];
  const OTHER_STAGE_OPTIONS = {
    Liver: [["BCLC-0", "BCLC 0"], ["BCLC-A", "BCLC A"], ["BCLC-B", "BCLC B"], ["BCLC-C", "BCLC C"], ["BCLC-D", "BCLC D"], ["BCLC-999", "BCLC 不詳"]],
    Cervix: [["FIGO-1", "FIGO 第 1 期"], ["FIGO-2", "FIGO 第 2 期"], ["FIGO-3", "FIGO 第 3 期"], ["FIGO-4", "FIGO 第 4 期"], ["FIGO-999", "FIGO 不詳"]],
    Corpus: [["FIGO-1", "FIGO 第 1 期"], ["FIGO-2", "FIGO 第 2 期"], ["FIGO-3", "FIGO 第 3 期"], ["FIGO-4", "FIGO 第 4 期"], ["FIGO-999", "FIGO 不詳"]],
    Ovary: [["FIGO-1", "FIGO 第 1 期"], ["FIGO-2", "FIGO 第 2 期"], ["FIGO-3", "FIGO 第 3 期"], ["FIGO-4", "FIGO 第 4 期"], ["FIGO-999", "FIGO 不詳"]],
  };

  const summarizeSelected = (inputs, emptyText) => {
    const checked = Array.from(inputs);
    if (!checked.length) return emptyText;
    const labels = checked.map((input) => input.dataset.label || input.value);
    if (labels.length <= 2) return labels.join("、");
    return `${labels.slice(0, 2).join("、")} +${labels.length - 2}`;
  };

  const updateSecondarySiteSummary = () => {
    if (!secondarySiteOptions || !secondarySiteSummary) return;
    const checked = secondarySiteOptions.querySelectorAll("input:checked");
    secondarySiteSummary.textContent = summarizeSelected(checked, "請選擇次分類");
  };

  const populateSecondarySites = () => {
    if (!primarySite || !secondarySiteDropdown || !secondarySiteOptions || !secondarySiteSummary) return;
    const selectedSite = siteOptions.find((site) => site.value === primarySite.value);
    const staticSubtypes = selectedSite?.subtypes || [];
    // Prefer the active dataset's actual pri_site2 values for this site
    // (loaded via the site-data API); fall back to the static list
    // until that data arrives or if the lookup fails.
    const siteInfo = currentSiteData();
    const subtypes = siteInfo
      ? (siteInfo.pri_site2_values || []).map((value) => ({
          value: String(value),
          label: staticSubtypes.find((subtype) => subtype.value === String(value))?.label || String(value),
        }))
      : staticSubtypes;
    secondarySiteOptions.replaceChildren();
    secondarySiteDropdown.open = false;
    if (!primarySite.value) {
      secondarySiteSummary.textContent = "請先選擇原發部位";
      secondarySiteDropdown.classList.add("is-disabled");
      return;
    }
    if (!subtypes.length) {
      secondarySiteSummary.textContent = "此原發部位無次分類";
      secondarySiteDropdown.classList.add("is-disabled");
      return;
    }
    subtypes.forEach((subtype) => {
      const option = document.createElement("label");
      option.className = "case-request-multiselect__option";
      const input = document.createElement("input");
      input.type = "checkbox";
      input.name = "secondarySites";
      input.value = subtype.value;
      input.dataset.label = subtype.label;
      input.addEventListener("change", updateSecondarySiteSummary);
      option.append(input, document.createTextNode(subtype.label));
      secondarySiteOptions.append(option);
    });
    secondarySiteDropdown.classList.remove("is-disabled");
    updateSecondarySiteSummary();
  };

  const selectedStageSystem = () => (document.querySelector('input[name="stage_type"]:checked')?.value || "ajcc");

  const updateStageSummary = () => {
    if (!stageSummary || !stageOptionsContainer) return;
    const checked = stageOptionsContainer.querySelectorAll("input:checked");
    const system = selectedStageSystem();
    const emptyText = system === "ajcc" ? "請選擇 AJCC 分期" : "請選擇其他分期";
    stageSummary.textContent = summarizeSelected(checked, emptyText);
  };

  const renderStageOptions = () => {
    if (!stageOptionsContainer || !stageDropdown) return;
    const system = selectedStageSystem();
    if (stageValuesTitle) {
      stageValuesTitle.textContent = system === "ajcc" ? "AJCC 分期" : "其他分期(BCLC、FIGO)";
    }
    const siteInfo = currentSiteData();
    let options;
    if (system === "ajcc") {
      options = siteInfo?.fnstage_values?.length
        ? siteInfo.fnstage_values.map((value) => [String(value), formatAjccStageLabel(value)])
        : AJCC_STAGE_OPTIONS;
    } else if (siteInfo) {
      options = (siteInfo.fnostage_values || []).map((value) => [String(value), formatOtherStageLabel(value, primarySite?.value)]);
    } else {
      options = OTHER_STAGE_OPTIONS[primarySite?.value] || [];
    }
    stageOptionsContainer.replaceChildren();
    if (!options.length) {
      const empty = document.createElement("p");
      empty.className = "case-request-multiselect__empty";
      empty.textContent = primarySite?.value ? "此原發部位無可用的其他分期" : "請先選擇原發部位";
      stageOptionsContainer.append(empty);
      stageDropdown.classList.add("is-disabled");
      stageDropdown.open = false;
      updateStageSummary();
      return;
    }
    stageDropdown.classList.remove("is-disabled");
    options.forEach(([value, label]) => {
      const option = document.createElement("label");
      option.className = "case-request-multiselect__option";
      const input = document.createElement("input");
      input.type = "checkbox";
      input.name = "stageValues";
      input.value = value;
      input.dataset.label = label;
      input.addEventListener("change", updateStageSummary);
      option.append(input, document.createTextNode(label));
      stageOptionsContainer.append(option);
    });
    updateStageSummary();
  };

  const updateStageSystemAvailability = () => {
    const otherOption = document.querySelector('input[name="stage_type"][value="other"]');
    const ajccOption = document.querySelector('input[name="stage_type"][value="ajcc"]');
    const supportsOtherStage = otherStageSupported();
    if (otherOption) otherOption.disabled = !supportsOtherStage;
    if (otherStageUnavailableHint) otherStageUnavailableHint.hidden = true;
    if (!supportsOtherStage && otherOption?.checked && ajccOption) ajccOption.checked = true;
  };

  const resetPrimarySiteDependentSelections = () => {
    secondarySiteOptions?.querySelectorAll("input:checked").forEach((input) => { input.checked = false; });
    stageOptionsContainer?.querySelectorAll("input:checked").forEach((input) => { input.checked = false; });
    if (secondarySiteDropdown) secondarySiteDropdown.open = false;
    if (stageDropdown) stageDropdown.open = false;
  };

  const validationControls = {
    applicantEmail,
    applicationDate,
    primarySite,
    diagnosisYears: diagnosisStartYear,
    stageValues: stageDropdown,
    deathDefinitions: document.querySelector(".case-request-check-list"),
  };

  const clearFieldErrors = () => {
    caseRequestForm?.querySelectorAll(".case-request-field-error").forEach((error) => error.remove());
    caseRequestForm?.querySelectorAll(".has-error").forEach((field) => field.classList.remove("has-error"));
  };

  const showFieldError = (key, message) => {
    const control = validationControls[key];
    if (!control) return;
    const field = control.classList.contains("case-request-check-list") ? control : control.closest(".case-request-field");
    if (!field) return;
    field.classList.add("has-error");
    const error = document.createElement("span");
    error.className = "case-request-field-error";
    error.textContent = message;
    field.append(error);
  };

  const showValidationMessage = (message, type) => {
    if (!caseRequestValidationMessage) return;
    caseRequestValidationMessage.textContent = message;
    caseRequestValidationMessage.className = `case-request-validation-message is-${type}`;
    caseRequestValidationMessage.hidden = false;
  };

  const hideValidationMessage = () => {
    if (!caseRequestValidationMessage) return;
    caseRequestValidationMessage.textContent = "";
    caseRequestValidationMessage.hidden = true;
  };

  const collectPayload = () => {
    const stageType = selectedStageSystem();
    const stageValues = Array.from(stageOptionsContainer?.querySelectorAll("input:checked") || []).map((i) => i.value);
    return {
      applicant_email: applicantEmail?.value.trim() || "",
      application_date: applicationDate?.value || "",
      meeting_date: meetingDate?.value || "",
      primary_site: primarySite?.value || "",
      primary_subtypes: Array.from(secondarySiteOptions?.querySelectorAll("input:checked") || []).map((i) => i.value),
      diagnosis_start_year: diagnosisStartYear?.value || "",
      diagnosis_end_year: diagnosisEndYear?.value || "",
      stage_type: stageType,
      ajcc_stages: stageType === "ajcc" ? stageValues : [],
      other_stages: stageType === "other" ? stageValues : [],
      include_all_cause: Boolean(document.querySelector('input[name="death_definitions"][value="all_cause"]')?.checked),
      include_specific_cause: Boolean(specificCause?.checked),
      include_censored: Boolean(document.querySelector('input[name="death_definitions"][value="censored"]')?.checked),
    };
  };

  const validateCaseRequestForm = () => {
    const errors = {};
    const payload = collectPayload();
    if (!EMAIL_PATTERN.test(payload.applicant_email)) errors.applicantEmail = "請輸入正確的申請人電子信箱。";
    if (!payload.application_date) errors.applicationDate = "請選擇填單日期。";
    if (!payload.primary_site) errors.primarySite = "請選擇原發部位。";
    if (diagnosisStartYear?.disabled || diagnosisEndYear?.disabled) errors.diagnosisYears = "尚未取得可用診斷年度，請先設定資料來源。";
    else if (!payload.diagnosis_start_year || !payload.diagnosis_end_year) errors.diagnosisYears = "請選擇診斷起訖年度。";
    else if (Number(payload.diagnosis_start_year) > Number(payload.diagnosis_end_year)) errors.diagnosisYears = "起始年度不可大於結束年度。";
    if (!((payload.stage_type === "ajcc" && payload.ajcc_stages.length) || (payload.stage_type === "other" && payload.other_stages.length))) {
      errors.stageValues = "請至少選擇一個分期。";
    }
    if (!(payload.include_all_cause || payload.include_specific_cause)) errors.deathDefinitions = "請至少選擇一種死亡原因定義。";
    return { valid: Object.keys(errors).length === 0, errors, payload };
  };

  const renderHistoryRows = (items) => {
    if (!historyBody) return;
    historyBody.replaceChildren();
    if (!items || !items.length) {
      const tr = document.createElement("tr");
      tr.innerHTML = `<td class="case-request-empty" colspan="15"><strong>尚無申請紀錄</strong><span>送出申請後會顯示在這裡。</span></td>`;
      historyBody.append(tr);
      return;
    }
    // Show the stored stage values as-is (e.g. 1A、2B); the column
    // headers already name the staging system. Legacy encoded values
    // (FIGO-1 / BCLC-A) have their prefix stripped to the bare value.
    const formatAjccHistory = (value) => String(value);
    const formatOtherStage = (value) => {
      const text = String(value || "");
      if (text.startsWith("BCLC-")) return text.slice(5);
      if (text.startsWith("FIGO-")) return text.slice(5);
      return text;
    };
    const formatHistoryRequestNumber = (value) => {
      const text = String(value || "");
      const dailyMatch = /^(\d{3})(?:\d{4})?-(\d+)$/.exec(text);
      return dailyMatch ? `${dailyMatch[1]}-${Number(dailyMatch[2])}` : text;
    };
    const formatRequestSequence = (value) => {
      const text = String(value || "");
      const dailyMatch = /^\d{3}(?:\d{4})?-(\d+)$/.exec(text);
      return dailyMatch ? String(Number(dailyMatch[1])) : text;
    };
    const checkMark = (flag) => (flag ? "✓" : "—");

    items.forEach((item) => {
      const tr = document.createElement("tr");
      const years = (item.diagnosis_start_year && item.diagnosis_end_year) ? `民國 ${item.diagnosis_start_year}–${item.diagnosis_end_year} 年` : "—";
      const siteOption = siteOptions.find((site) => site.value === item.primary_site);
      const primarySiteLabel = siteOption?.label || item.primary_site || "—";
      const subtypeLabels = (item.primary_subtypes || []).map((value) => (
        siteOption?.subtypes?.find((subtype) => subtype.value === value)?.label || value
      ));
      const cells = [
        formatHistoryRequestNumber(item.request_no) || "—",
        item.applicant_name || "—",
        item.application_date || "—",
        item.meeting_date || "—",
        primarySiteLabel,
        subtypeLabels.length ? subtypeLabels.join("、") : "—",
        years,
        (item.ajcc_stages || []).length ? item.ajcc_stages.map(formatAjccHistory).join("、") : "—",
        (item.other_stages || []).length ? item.other_stages.map((value) => formatOtherStage(value, item.primary_site)).join("、") : "—",
        checkMark(item.include_all_cause),
        checkMark(item.include_specific_cause),
        checkMark(item.include_censored),
        item.feedback_at ? item.feedback_at.slice(0, 10) : "—",
      ];
      cells.forEach((text) => {
        const td = document.createElement("td");
        td.textContent = text;
        tr.append(td);
      });
      const statusTd = document.createElement("td");
      const statusText = item.status_label || item.status || "—";
      if (item.status === "COMPLETED" || statusText === "已回饋") {
        const statusBadge = document.createElement("span");
        statusBadge.className = "case-request-history-status is-completed";
        statusBadge.textContent = statusText;
        statusTd.append(statusBadge);
      } else if (item.status === "SUBMITTED" || statusText === "已送出") {
        const statusBadge = document.createElement("span");
        statusBadge.className = "case-request-history-status is-submitted";
        statusBadge.textContent = statusText;
        statusTd.append(statusBadge);
      } else if (item.status === "READY" || statusText === "待回饋") {
        const statusBadge = document.createElement("span");
        statusBadge.className = "case-request-history-status is-pending";
        statusBadge.textContent = statusText;
        statusTd.append(statusBadge);
      } else {
        statusTd.textContent = statusText;
      }
      tr.append(statusTd);
      const actionTd = document.createElement("td");
      if (canGenerateCases && item.request_id) {
        if (item.latest_file_id && downloadUrlTemplate) {
          const link = document.createElement("a");
          link.className = "btn btn-outline-secondary btn-sm";
          link.href = downloadUrlTemplate
            .replace("__REQUEST_ID__", encodeURIComponent(item.request_id))
            .replace("__FILE_ID__", encodeURIComponent(item.latest_file_id));
          link.textContent = item.status === "COMPLETED" ? "下載" : "下載檢查";
          actionTd.append(link);
        }
        if (item.status !== "COMPLETED" && generateUrlTemplate) {
          const button = document.createElement("button");
          button.type = "button";
          button.className = item.latest_file_id ? "btn btn-primary btn-sm ms-2 case-request-generate-btn" : "btn btn-primary btn-sm case-request-generate-btn";
          button.dataset.requestId = item.request_id;
          button.textContent = item.latest_file_id ? "重新產製" : "產製個案清單";
          actionTd.append(button);
        }
        if (item.status === "READY" && feedbackUrlTemplate) {
          const feedbackButton = document.createElement("button");
          feedbackButton.type = "button";
          feedbackButton.className = "btn btn-success btn-sm ms-2 case-request-feedback-btn";
          feedbackButton.dataset.requestId = item.request_id;
          feedbackButton.textContent = "資料回饋";
          actionTd.append(feedbackButton);
        }
      } else if (item.status === "COMPLETED" && item.feedback_file_id && downloadUrlTemplate) {
        const link = document.createElement("a");
        link.className = "btn btn-outline-secondary btn-sm";
        link.href = downloadUrlTemplate
          .replace("__REQUEST_ID__", encodeURIComponent(item.request_id))
          .replace("__FILE_ID__", encodeURIComponent(item.feedback_file_id));
        link.textContent = "下載回饋檔";
        actionTd.append(link);
      }
      if (!actionTd.childNodes.length) actionTd.textContent = "—";
      tr.append(actionTd);
      historyBody.append(tr);
    });
  };

  const loadHistory = async () => {
    const url = caseRequestForm?.dataset.historyUrl || historyPanel?.dataset.historyUrl;
    if (!url) return;
    if (historyRefresh) historyRefresh.disabled = true;
    try {
      const response = await fetch(url, { headers: { Accept: "application/json" } });
      const data = await readDatasetJsonResponse(response);
      if (!response.ok) throw new Error(data.error || "無法讀取歷史申請資料。");
      renderHistoryRows(data.requests || []);
    } catch (error) {
      if (historyBody) {
        historyBody.replaceChildren();
        const tr = document.createElement("tr");
        tr.innerHTML = `<td class="case-request-empty" colspan="15"><strong>讀取失敗</strong><span></span></td>`;
        tr.querySelector("span").textContent = error.message;
        historyBody.append(tr);
      }
    } finally {
      if (historyRefresh) historyRefresh.disabled = false;
    }
  };

  const activateTab = (selectedTab) => {
    const target = selectedTab.dataset.caseRequestTab;
    tabs.forEach((tab) => {
      const isActive = tab === selectedTab;
      tab.classList.toggle("is-active", isActive);
      tab.setAttribute("aria-selected", String(isActive));
    });
    panels.forEach((panel) => { panel.hidden = panel.dataset.caseRequestPanel !== target; });
    managerPanels.forEach((panel) => { panel.hidden = target !== "history"; });
    if (target === "history") loadHistory();
  };

  tabs.forEach((tab) => { tab.addEventListener("click", () => activateTab(tab)); });

  const multiselects = Array.from(document.querySelectorAll(".case-request-multiselect"));
  document.addEventListener("click", (event) => {
    multiselects.forEach((multiselect) => {
      if (multiselect.open && !multiselect.contains(event.target)) multiselect.open = false;
    });
  });
  multiselects.forEach((multiselect) => {
    multiselect.addEventListener("toggle", () => {
      if (!multiselect.open) return;
      multiselects.forEach((other) => { if (other !== multiselect) other.open = false; });
    });
  });

  if (primarySite) {
    primarySite.addEventListener("change", async () => {
      resetPrimarySiteDependentSelections();
      populateSecondarySites();
      restoreInitialYearOptions();
      updateStageSystemAvailability();
      renderStageOptions();
      const site = primarySite.value;
      if (!site) return;
      try {
        const data = await loadSiteData(site);
        if (!data || primarySite.value !== site) return;
        applySiteYearOptions(data);
        populateSecondarySites();
        updateStageSystemAvailability();
        renderStageOptions();
      } catch (_error) {
        // Keep the server-rendered year options and legacy stage lists as fallback.
      }
    });
    populateSecondarySites();
  }

  stageSystemInputs.forEach((input) => {
    input.addEventListener("change", () => { if (stageDropdown) stageDropdown.open = false; renderStageOptions(); });
  });

  caseRequestForm?.addEventListener("submit", async (event) => {
    event.preventDefault();
    clearFieldErrors();
    hideValidationMessage();
    const result = validateCaseRequestForm();
    if (!result.valid) {
      Object.entries(result.errors).forEach(([key, message]) => showFieldError(key, message));
      showValidationMessage("請完成必填欄位後再送出。", "error");
      const firstControl = validationControls[Object.keys(result.errors)[0]];
      if (firstControl && !firstControl.disabled) firstControl.focus();
      return;
    }
    const submitUrl = caseRequestForm.dataset.submitUrl;
    if (!submitUrl) {
      showValidationMessage("送出連結尚未設定。", "error");
      return;
    }
    if (submitButton) submitButton.disabled = true;
    showValidationMessage("正在送出申請…", "success");
    try {
      const response = await fetch(submitUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify(result.payload),
      });
      const data = await readDatasetJsonResponse(response);
      if (!response.ok) throw new Error(data.error || "送出申請失敗。");
      // Clear the form for the next application (defaults such as the
      // applicant e-mail and today's date are restored from the markup).
      // Suppress the reset listener so it does not hide the success
      // message below; run its cleanup steps manually instead.
      ignoreNextResetEvent = true;
      caseRequestForm.reset();
      clearFieldErrors();
      resetPrimarySiteDependentSelections();
      populateSecondarySites();
      restoreInitialYearOptions();
      updateStageSystemAvailability();
      renderStageOptions();
      if (requestNumber) requestNumber.value = "送出後自動產生";
      showValidationMessage(`申請已送出（申請序號：${data.request?.request_no_display || formatRequestSequence(data.request?.request_no) || "—"}）。${data.notification?.message ? ` ${data.notification.message}` : ""}`, "success");
      loadHistory();
    } catch (error) {
      showValidationMessage(error.message, "error");
    } finally {
      if (submitButton) submitButton.disabled = false;
    }
  });

  caseRequestForm?.addEventListener("reset", () => {
    if (ignoreNextResetEvent) {
      ignoreNextResetEvent = false;
      return;
    }
    window.setTimeout(() => {
      clearFieldErrors();
      hideValidationMessage();
      resetPrimarySiteDependentSelections();
      populateSecondarySites();
      restoreInitialYearOptions();
      updateStageSystemAvailability();
      renderStageOptions();
      if (requestNumber) requestNumber.value = "送出後自動產生";
    }, 0);
  });

  historyRefresh?.addEventListener("click", loadHistory);

  historyBody?.addEventListener("click", async (event) => {
    const feedbackButton = event.target.closest(".case-request-feedback-btn");
    if (feedbackButton) {
      if (feedbackButton.disabled || !feedbackUrlTemplate) return;
      const feedbackRequestId = feedbackButton.dataset.requestId;
      if (!feedbackRequestId) return;
      if (!(await showSwalConfirm("確定要將產製的個案清單回饋寄送給申請者嗎？寄出後狀態將改為「已回饋」。", "資料回饋"))) return;
      const feedbackUrl = feedbackUrlTemplate.replace("__REQUEST_ID__", encodeURIComponent(feedbackRequestId));
      const originalFeedbackText = feedbackButton.textContent;
      feedbackButton.disabled = true;
      feedbackButton.textContent = "寄送中…";
      try {
        const response = await fetch(feedbackUrl, { method: "POST", headers: { Accept: "application/json" } });
        const data = await readDatasetJsonResponse(response);
        if (!response.ok) throw new Error(data.error || "資料回饋寄送失敗。");
        await showSwalSuccess("已回饋", data.notification?.message || "資料已回寄給申請者。");
        loadHistory();
      } catch (error) {
        await showSwalError(error.message);
        feedbackButton.disabled = false;
        feedbackButton.textContent = originalFeedbackText;
      }
      return;
    }

    const button = event.target.closest(".case-request-generate-btn");
    if (!button || button.disabled || !generateUrlTemplate) return;
    const requestId = button.dataset.requestId;
    if (!requestId) return;
    if (!(await showSwalConfirm("確定要依此申請條件產製個案清單嗎？", "產製個案清單"))) return;
    const url = generateUrlTemplate.replace("__REQUEST_ID__", encodeURIComponent(requestId));
    const originalText = button.textContent;
    button.disabled = true;
    button.textContent = "產製中…";
    try {
      const response = await fetch(url, { method: "POST", headers: { Accept: "application/json" } });
      const data = await readDatasetJsonResponse(response);
      if (!response.ok) throw new Error(data.error || "產製個案清單失敗。");
      const count = data.file?.total_row_count;
      await showSwalSuccess("已產製", `${data.file?.display_name || ""}${count != null ? `（共 ${count} 筆）` : ""}`);
      loadHistory();
    } catch (error) {
      await showSwalError(error.message);
      button.disabled = false;
      button.textContent = originalText;
    }
  });

  updateStageSystemAvailability();
  renderStageOptions();

  // Registrars land directly on the history queue (no submission form).
  if (historyPanel && !historyPanel.hidden) loadHistory();
});
