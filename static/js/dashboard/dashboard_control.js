(function() {
  window.AnnualReportRenderer?.applyConditionCatalog(document, 'analysis');

  /* ── 狀態管理與介面更新邏輯 ── */
  window.selectedCancers = new Set();
  
  function updateStatus() {
    const status = document.getElementById('cancerPickerStatus');
    const leafNodes = document.querySelectorAll('.cancer-cb-leaf:not([value="All_Cancers"])');
    const allCancersNode = document.querySelector('.cancer-cb-leaf[value="All_Cancers"]');
    
    let specificSelectedCount = 0;
    const selectedValues = [];
    const selectedNames = [];
    
    const isAllSelected = allCancersNode && allCancersNode.checked;
    window.dashboardCancerKeyLabels = {};

    if (isAllSelected) {
        leafNodes.forEach(node => {
            selectedValues.push(node.value);
            specificSelectedCount++;
        });
        selectedValues.push('All_Cancers');
        window.dashboardSelectedCancerTitle = '全癌別';
    } else {
        leafNodes.forEach(node => {
            if (node.checked) {
                selectedValues.push(node.value);
                specificSelectedCount++;
            }
        });
        if (document.getElementById('chk_group_Lung_and_Bronchus')?.checked) {
            selectedValues.push('Lung_and_Bronchus');
        }

        // Keep checked aggregate groups in the filter payload as well as their
        // leaf values.  Some records (for example C051 with AJCC ED=99999)
        // classify to a generic subgroup such as Oropharynx rather than a
        // P16+/- leaf, so the parent group key is needed to include them.
        document.querySelectorAll('.cancer-cb-group:not([data-group="All_Cancers"]), .cancer-cb-subgroup').forEach(group => {
            if (group.checked && !hasCheckedAncestor(group) && group.dataset.group) {
                selectedValues.push(group.dataset.group);
            }
        });
        
        if (specificSelectedCount === leafNodes.length && leafNodes.length > 0) {
            window.dashboardSelectedCancerTitle = '全癌別';
            selectedValues.push('All_Cancers');
        } else if (specificSelectedCount > 0) {
            const groupNodes = document.querySelectorAll('.cancer-cb-group:not([data-group="All_Cancers"]), .cancer-cb-subgroup');
            const cleanLabel = text => text.replace(/\s*\([^)]*\)/g, '').replace(/\s+[A-Za-z][A-Za-z0-9\s,./&+-]*$/g, '').trim();
            const keyLabels = {};
            const groupedNames = [];
            groupNodes.forEach(group => {
               if(group.checked && !hasCheckedAncestor(group)) {
                   const label = cleanLabel(group.nextElementSibling.textContent.replace('(全選)', '').trim());
                   groupedNames.push(label);
                   if (group.dataset.group) keyLabels[group.dataset.group] = label;
               }
            });

            const independentLeaves = [];
            leafNodes.forEach(node => {
               if(node.checked) {
                   const parentGrp = document.getElementById('chk_group_' + node.getAttribute('data-parent')) ||
                                     document.getElementById('chk_group_' + node.getAttribute('data-grandparent'));
                   if(!parentGrp || !parentGrp.checked) {
                       const label = cleanLabel(node.nextElementSibling.textContent.trim());
                       independentLeaves.push(label);
                       if (node.value) keyLabels[node.value] = label;
                   }
               }
            });
            window.dashboardSelectedCancerTitle = [...groupedNames, ...independentLeaves].join('、');
            window.dashboardCancerKeyLabels = keyLabels;
        } else {
            window.dashboardSelectedCancerTitle = 'XX';
        }
    }
    
    window.selectedCancers = new Set(selectedValues);
    window.dashboardSelectedCancerIds = selectedValues;
    const displayCancerKeys = [];
    if (isAllSelected || (specificSelectedCount === leafNodes.length && leafNodes.length > 0)) {
        displayCancerKeys.push('All_Cancers');
    } else {
        document.querySelectorAll('.cancer-cb-group:not([data-group="All_Cancers"]), .cancer-cb-subgroup').forEach(group => {
            if (group.checked && !hasCheckedAncestor(group)) {
                displayCancerKeys.push(group.dataset.group);
            }
        });
        leafNodes.forEach(node => {
            if (!node.checked) return;
            if (!hasCheckedAncestor(node)) {
                displayCancerKeys.push(node.value);
            }
        });
    }
    window.dashboardSelectedCancerDisplayKeys = [...new Set(displayCancerKeys)];

    if (typeof updateStageSummaryOptions === 'function') {
      updateStageSummaryOptions();
    }
    
    const totalSpecificCount = leafNodes.length;
    
    if (status) {
      status.innerHTML = `<i class="bi bi-info-circle me-1"></i>已選取：<span class="fw-bold text-primary">${specificSelectedCount}</span> / ${totalSpecificCount} 項癌別`;
    }
    
    const btnText = document.getElementById('btnCancerPickerText');
    if (btnText) {
      if (isAllSelected || (specificSelectedCount === totalSpecificCount && totalSpecificCount > 0)) {
        btnText.textContent = '不分癌別 全癌別';
      } else if (specificSelectedCount === 0) {
        btnText.textContent = '— 尚未選擇癌別 —';
      } else {
        btnText.innerHTML = `<span class="text-primary fw-bold">已選取 ${specificSelectedCount} 項</span>`;
      }
    }
    
    if (typeof updateSummary === 'function') {
      updateSummary();
    }
  }

  /* ── 癌別選擇事件綁定 ── */
  function descendantLeaves(groupId) {
      const leaves = [];
      const pending = [groupId];
      const seen = new Set();

      while (pending.length) {
          const currentId = pending.shift();
          if (seen.has(currentId)) continue;
          seen.add(currentId);

          document.querySelectorAll(`.cancer-cb-leaf[data-parent="${currentId}"]`).forEach(leaf => leaves.push(leaf));
          document.querySelectorAll(`.cancer-cb-subgroup[data-parent="${currentId}"]`).forEach(subgroup => {
              pending.push(subgroup.dataset.group);
          });
      }

      return leaves;
  }

  function descendantSubgroups(groupId) {
      const subgroups = [];
      const pending = [groupId];
      const seen = new Set();

      while (pending.length) {
          const currentId = pending.shift();
          if (seen.has(currentId)) continue;
          seen.add(currentId);

          document.querySelectorAll(`.cancer-cb-subgroup[data-parent="${currentId}"]`).forEach(subgroup => {
              subgroups.push(subgroup);
              pending.push(subgroup.dataset.group);
          });
      }

      return subgroups;
  }

  function hasCheckedAncestor(node) {
      let parentId = node.dataset.parent;
      const seen = new Set();

      while (parentId && !seen.has(parentId)) {
          seen.add(parentId);
          const parent = document.getElementById(`chk_group_${parentId}`);
          if (!parent) return false;
          if (parent.checked) return true;
          parentId = parent.dataset.parent;
      }

      return false;
  }

  function updateParentCheckboxes() {
      document.querySelectorAll('.cancer-cb-subgroup').forEach(subgroup => {
          const groupId = subgroup.getAttribute('data-group');
          const leaves = descendantLeaves(groupId);
          const checkedLeaves = leaves.filter(l => l.checked);
          subgroup.checked = leaves.length > 0 && checkedLeaves.length === leaves.length;
          subgroup.indeterminate = checkedLeaves.length > 0 && checkedLeaves.length < leaves.length;
      });
      
      document.querySelectorAll('.cancer-cb-group').forEach(group => {
          const groupId = group.getAttribute('data-group');
          if (groupId === 'All_Cancers') return;
          
          const leaves = descendantLeaves(groupId);
          const checkedLeaves = leaves.filter(l => l.checked);
          group.checked = leaves.length > 0 && checkedLeaves.length === leaves.length;
          group.indeterminate = checkedLeaves.length > 0 && checkedLeaves.length < leaves.length;
      });
      
      const allCancersGroup = document.querySelector('.cancer-cb-group[data-group="All_Cancers"]');
      const allCancersLeaf = document.querySelector('.cancer-cb-leaf[value="All_Cancers"]');
      const allLeaves = document.querySelectorAll('.cancer-cb-leaf:not([value="All_Cancers"])');
      const allCheckedLeaves = Array.from(allLeaves).filter(l => l.checked);
      
      if (allCancersGroup && allCancersLeaf) {
          if (allCheckedLeaves.length === allLeaves.length && allLeaves.length > 0) {
              allCancersGroup.checked = true;
              allCancersLeaf.checked = true;
              allCancersGroup.indeterminate = false;
          } else {
              allCancersGroup.checked = false;
              allCancersLeaf.checked = false;
              allCancersGroup.indeterminate = allCheckedLeaves.length > 0;
          }
      }

      document.querySelectorAll('.cat-nav-btn').forEach(navBtn => {
          const targetHref = navBtn.getAttribute('href');
          if (!targetHref) return;
          const targetId = targetHref.substring(6); // e.g. '#list-oral_group' -> 'oral_group'
          const badgeSpan = navBtn.querySelector('.cat-badge');
          if (!badgeSpan) return;
          
          if (targetId === 'All_Cancers') {
              const allLeaf = document.querySelector('.cancer-cb-leaf[value="All_Cancers"]');
              if (allLeaf && allLeaf.checked) {
                  badgeSpan.innerHTML = '<i class="bi bi-check-circle-fill text-success ms-2"></i>';
              } else {
                  badgeSpan.innerHTML = '';
              }
          } else {
              const leaves = descendantLeaves(targetId);
              const checkedCount = leaves.filter(l => l.checked).length;
              if (checkedCount === 0) {
                  badgeSpan.innerHTML = '';
              } else if (checkedCount === leaves.length && leaves.length > 0) {
                  badgeSpan.innerHTML = '<i class="bi bi-check-circle-fill text-success ms-2"></i>';
              } else {
                  badgeSpan.innerHTML = `<span class="badge bg-warning text-dark ms-2 rounded-pill">${checkedCount}</span>`;
              }
          }
      });
  }

  document.getElementById('cancerDetailList')?.addEventListener('change', (e) => {
    const target = e.target;
    
    if (target.classList.contains('cancer-cb-group')) {
        const groupId = target.getAttribute('data-group');
        const isChecked = target.checked;
        
        if (groupId === 'All_Cancers') {
            document.querySelectorAll('.cancer-cb-leaf, .cancer-cb-subgroup, .cancer-cb-group').forEach(cb => {
                cb.checked = isChecked;
                cb.indeterminate = false;
            });
        } else {
            [...descendantLeaves(groupId), ...descendantSubgroups(groupId)].forEach(cb => {
                cb.checked = isChecked;
                cb.indeterminate = false;
            });
        }
    } else if (target.classList.contains('cancer-cb-subgroup')) {
        const groupId = target.getAttribute('data-group');
        const isChecked = target.checked;
        [...descendantLeaves(groupId), ...descendantSubgroups(groupId)].forEach(cb => {
            cb.checked = isChecked;
            cb.indeterminate = false;
        });
    }
    
    updateParentCheckboxes();
    updateStatus();
  });

  document.getElementById('btnConfirmCancer')?.addEventListener('click', () => {
    const modalEl = document.getElementById('cancerPickerModal');
    if (modalEl) {
      const modalInstance = bootstrap.Modal.getInstance(modalEl) || new bootstrap.Modal(modalEl);
      modalInstance.hide();
    }
  });

  /* ── 我的最愛預設範本邏輯 ── */
  let userPresets = [];

  function loadPresets() {
    const select = document.getElementById('favPresetSelect');
    if (!select) return;

    fetch('/api/favorites')
      .then(r => r.json())
      .then(data => {
        if (data.ok) {
          userPresets = data.favorites || [];
          populatePresetSelect();
        } else {
          select.innerHTML = '<option value="">— 載入失敗 —</option>';
        }
      })
      .catch(err => {
        select.innerHTML = '<option value="">— 載入失敗 —</option>';
      });
  }

  function populatePresetSelect() {
    const select = document.getElementById('favPresetSelect');
    if (!select) return;

    if (userPresets.length === 0) {
      select.innerHTML = '<option value="">— 尚無已儲存的範本 —</option>';
      togglePresetActionButtons(false);
      return;
    }

    let html = '<option value="">— 選擇最愛範本套用 —</option>';
    userPresets.forEach(preset => {
      html += `<option value="${preset.id}">${preset.name}</option>`;
    });
    select.innerHTML = html;
    togglePresetActionButtons(false);
  }

  function togglePresetActionButtons(show) {
    const btnRename = document.getElementById('btnRenamePreset');
    const btnDelete = document.getElementById('btnDeletePreset');
    if (btnRename && btnDelete) {
      const displayStyle = show ? 'inline-block' : 'none';
      btnRename.style.display = displayStyle;
      btnDelete.style.display = displayStyle;
    }
  }

  document.getElementById('favPresetSelect')?.addEventListener('change', function(e) {
    const presetId = parseInt(e.target.value, 10);
    if (!presetId) {
      togglePresetActionButtons(false);
      return;
    }

    const preset = userPresets.find(p => p.id === presetId);
    if (!preset) return;

    const behaviorSelect = document.getElementById('filterBehavior');
    if (behaviorSelect) {
      behaviorSelect.value = preset.behavior;
    }

    document.querySelectorAll('.cancer-cb-leaf, .cancer-cb-group, .cancer-cb-subgroup').forEach(cb => {
      cb.checked = false;
      cb.indeterminate = false;
    });
    
    if (preset.cancers && preset.cancers.length > 0) {
      preset.cancers.forEach(id => {
        let cb = document.querySelector(`.cancer-cb-leaf[value="${id}"]`);
        if (!cb) {
          cb = Array.from(document.querySelectorAll('.cancer-cb-leaf')).find(el => el.value.toLowerCase() === id.toLowerCase());
        }
        if (cb) cb.checked = true;
      });
    }

    document.querySelectorAll('input[name="mainCategoryTab"]:checked').forEach(el => {
      el.checked = false;
      el.dispatchEvent(new Event('change'));
    });
    document.querySelectorAll('.item-checkbox:checked, .stage-summary-option:checked').forEach(el => {
      el.checked = false;
      el.dispatchEvent(new Event('change'));
    });

    if (preset.main_category) {
      const mainCatIds = preset.main_category.split(',');
      mainCatIds.forEach(id => {
        const mainCat = document.getElementById(id);
        if (mainCat && mainCat.dataset.group !== 'cross_year') {
          mainCat.checked = true;
          mainCat.dispatchEvent(new Event('change'));
        }
      });
    }
    const deferredTreatmentIds = [];
    if (preset.sub_category) {
      const subCatIds = preset.sub_category.split(',');
      subCatIds.forEach(id => {
        if (id === 'chkTreatmentStats') {
          deferredTreatmentIds.push('chkTreatmentFirstCourse', 'chkTreatmentSurgery');
          return;
        }
        if (id === 'chkTreatmentFirstCourse' || id === 'chkTreatmentSurgery') {
          deferredTreatmentIds.push(id);
          return;
        }
        const subCat = document.getElementById(id);
        if (subCat && subCat.dataset.parent !== 'cross_year') {
          subCat.checked = true;
          subCat.dispatchEvent(new Event('change'));
        }
      });
    }
    updateParentCheckboxes();
    updateStatus();
    togglePresetActionButtons(true);
    checkFiltersState();
    if (Array.isArray(preset.stage_options)) {
      preset.stage_options.forEach(value => {
        const stageOption = Array.from(document.querySelectorAll('.stage-summary-option'))
          .find(input => input.value === value && !input.disabled);
        if (stageOption) {
          stageOption.checked = true;
          stageOption.dispatchEvent(new Event('change'));
        }
      });
      updateSummary();
    }
    const treatmentIds = Array.isArray(preset.treatment_options) && preset.treatment_options.length
      ? preset.treatment_options
      : deferredTreatmentIds;
    treatmentIds.forEach(id => {
      const treatmentItem = document.getElementById(id);
      if (treatmentItem && !treatmentItem.disabled) {
        treatmentItem.checked = true;
        treatmentItem.dispatchEvent(new Event('change'));
      }
    });
  });

  document.getElementById('btnSavePreset')?.addEventListener('click', function() {
    const behaviorSelect = document.getElementById('filterBehavior');
    const behavior = behaviorSelect ? behaviorSelect.value : 'all';
    const cancers = Array.from(selectedCancers);

    let main_category = '';
    let sub_category = '';
    
    const activeMainCats = new Set();
    document.querySelectorAll('.item-checkbox:checked').forEach(el => {
      if (el.dataset.parent) {
        let chkId = '';
        if (el.dataset.parent === 'incidence') chkId = 'chkGroupIncidence';
        else if (el.dataset.parent === 'diagnosis') chkId = 'chkGroupDiagnosis';
        else if (el.dataset.parent === 'stage') chkId = 'chkGroupStage';
        else if (el.dataset.parent === 'treatment') chkId = 'chkGroupTreatment';
        else if (el.dataset.parent === 'cross_year') chkId = 'chkGroupCrossYear';
        if (chkId) activeMainCats.add(chkId);
      }
    });
    
    const currentTab = document.querySelector('input[name="mainCategoryTab"]:checked');
    if (currentTab) activeMainCats.add(currentTab.id);
    
    if (activeMainCats.size > 0) {
      main_category = Array.from(activeMainCats).join(',');
    }
    
    const subCatEls = document.querySelectorAll('.item-checkbox:checked');
    if (subCatEls.length > 0) {
      sub_category = Array.from(subCatEls).map(el => el.id).join(',');
    }
    const stage_options = Array.from(document.querySelectorAll('.stage-summary-option:checked'))
      .map(input => input.value);
    const stage_mode = Array.from(document.querySelectorAll('.annual-stage-system-checkbox:checked'))
      .map(input => input.id);
    const treatment_options = Array.from(document.querySelectorAll('#subItems-treatment .item-checkbox:checked'))
      .map(input => input.id);

    if (cancers.length === 0) {
      Swal.fire({ icon: 'warning', title: '請先選擇癌別', text: '最愛範本必須包含至少一項癌別設定。', confirmButtonColor: '#2563eb' });
      return;
    }

    Swal.fire({
      title: '將目前條件加入最愛',
      input: 'text',
      inputPlaceholder: '請輸入範本名稱（例如：口鼻、大腸分析等）',
      showCancelButton: true,
      confirmButtonText: '儲存',
      cancelButtonText: '取消',
      confirmButtonColor: '#2563eb',
      inputValidator: (value) => {
        if (!value || !value.trim()) {
          return '範本名稱不能為空！';
        }
        if (userPresets.some(p => p.name === value.trim())) {
          return '已存在相同名稱的範本！';
        }
      }
    }).then(result => {
      if (result.isConfirmed) {
        const name = result.value.trim();
        fetch('/api/favorites', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name, behavior, cancers, main_category, sub_category, stage_options, stage_mode, treatment_options })
        })
        .then(r => r.json())
        .then(data => {
          if (data.ok) {
            Swal.fire({ icon: 'success', title: '儲存成功', text: `範本「${name}」已加入我的最愛。`, confirmButtonColor: '#2563eb' });
            loadPresets();
          } else {
            Swal.fire({ icon: 'error', title: '儲存失敗', text: data.error || '未知錯誤', confirmButtonColor: '#2563eb' });
          }
        })
      }
    });
  });

  document.getElementById('btnRenamePreset')?.addEventListener('click', function() {
    const select = document.getElementById('favPresetSelect');
    const presetId = parseInt(select ? select.value : '', 10);
    if (!presetId) return;

    const preset = userPresets.find(p => p.id === presetId);
    if (!preset) return;

    Swal.fire({
      title: '重新命名最愛範本',
      input: 'text',
      inputValue: preset.name,
      inputPlaceholder: '請輸入新的範本名稱',
      showCancelButton: true,
      confirmButtonText: '修改',
      cancelButtonText: '取消',
      confirmButtonColor: '#2563eb',
      inputValidator: (value) => {
        if (!value || !value.trim()) {
          return '範本名稱不能為空！';
        }
        if (userPresets.some(p => p.name === value.trim() && p.id !== presetId)) {
          return '已存在相同名稱的範本！';
        }
      }
    }).then(result => {
      if (result.isConfirmed) {
        const name = result.value.trim();
        fetch(`/api/favorites/${presetId}`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name })
        })
        .then(r => r.json())
        .then(data => {
          if (data.ok) {
            Swal.fire({ icon: 'success', title: '修改成功', text: `已重新命名為「${name}」。`, confirmButtonColor: '#2563eb' });
            fetch('/api/favorites')
              .then(r => r.json())
              .then(data => {
                if (data.ok) {
                  userPresets = data.favorites || [];
                  populatePresetSelect();
                  const newSelect = document.getElementById('favPresetSelect');
                  if (newSelect) {
                    newSelect.value = presetId;
                    togglePresetActionButtons(true);
                  }
                }
              });
          } else {
            Swal.fire({ icon: 'error', title: '修改失敗', text: data.error || '未知錯誤', confirmButtonColor: '#2563eb' });
          }
        })
      }
    });
  });

  document.getElementById('btnDeletePreset')?.addEventListener('click', function() {
    const select = document.getElementById('favPresetSelect');
    const presetId = parseInt(select ? select.value : '', 10);
    if (!presetId) return;

    const preset = userPresets.find(p => p.id === presetId);
    if (!preset) return;

    Swal.fire({
      title: '確定刪除此最愛範本？',
      text: `將刪除「${preset.name}」範本`,
      icon: 'warning',
      showCancelButton: true,
      confirmButtonText: '刪除',
      cancelButtonText: '取消',
      confirmButtonColor: '#dc2626',
      cancelButtonColor: '#6c757d'
    }).then(result => {
      if (result.isConfirmed) {
        fetch(`/api/favorites/${presetId}`, {
          method: 'DELETE'
        })
        .then(r => r.json())
        .then(data => {
          if (data.ok) {
            Swal.fire({ icon: 'success', title: '已刪除', text: `範本「${preset.name}」已被刪除。`, confirmButtonColor: '#2563eb' });
            loadPresets();
          } else {
            Swal.fire({ icon: 'error', title: '刪除失敗', text: data.error || '未知錯誤', confirmButtonColor: '#2563eb' });
          }
        })
      }
    });
  });
  loadPresets();

  /* ── 篩選欄位邏輯 ── */
  const yearStartInput = document.getElementById('filterYearStart');
  const yearEndInput = document.getElementById('filterYearEnd');
  const behaviorSelect = document.getElementById('filterBehavior');

  window.dashboardFileYearRange = null;
  window.dashboardYearRangeAlertKey = '';

  const yearSelectUis = new Map();

  function closeYearSelectMenus(exceptUi = null) {
    yearSelectUis.forEach((ui) => {
      if (ui !== exceptUi) {
        ui.classList.remove('is-open');
        ui.querySelector('.year-select-trigger')?.setAttribute('aria-expanded', 'false');
      }
    });
  }

  function syncYearSelectUi(selectEl) {
    if (!selectEl) return;

    let ui = yearSelectUis.get(selectEl);
    if (!ui) {
      selectEl.classList.add('year-select-native');

      ui = document.createElement('div');
      ui.className = 'year-select-ui';
      ui.innerHTML = `
        <button type="button" class="year-select-trigger" aria-haspopup="listbox" aria-expanded="false">
          <span class="year-select-label"></span>
        </button>
        <div class="year-select-menu" role="listbox"></div>
      `;
      selectEl.insertAdjacentElement('afterend', ui);
      yearSelectUis.set(selectEl, ui);

      const trigger = ui.querySelector('.year-select-trigger');
      trigger.addEventListener('click', () => {
        if (selectEl.disabled) return;
        const shouldOpen = !ui.classList.contains('is-open');
        closeYearSelectMenus(ui);
        ui.classList.toggle('is-open', shouldOpen);
        trigger.setAttribute('aria-expanded', String(shouldOpen));
      });
    }

    const trigger = ui.querySelector('.year-select-trigger');
    const label = ui.querySelector('.year-select-label');
    const menu = ui.querySelector('.year-select-menu');
    const selectedOption = selectEl.options[selectEl.selectedIndex] || selectEl.options[0];

    label.textContent = selectedOption ? selectedOption.textContent : '';
    trigger.disabled = selectEl.disabled;
    ui.classList.toggle('is-start', selectEl.id === 'filterYearStart');
    ui.classList.toggle('is-end', selectEl.id === 'filterYearEnd');
    ui.classList.toggle('is-placeholder', !selectedOption || !selectedOption.value);
    ui.classList.toggle('is-disabled', selectEl.disabled);
    if (selectEl.disabled) {
      ui.classList.remove('is-open');
      trigger.setAttribute('aria-expanded', 'false');
    }

    menu.replaceChildren();
    Array.from(selectEl.options).forEach((option) => {
      const item = document.createElement('button');
      item.type = 'button';
      item.className = 'year-select-option';
      item.innerHTML = '<span class="year-select-option-label"></span>';
      item.querySelector('.year-select-option-label').textContent = option.textContent;
      item.setAttribute('role', 'option');
      item.setAttribute('aria-selected', String(option.selected));

      if (!option.value) item.classList.add('is-placeholder');
      if (option.selected) item.classList.add('is-selected');

      item.addEventListener('click', () => {
        if (!option.value) return;
        selectEl.value = option.value;
        ui.classList.remove('is-open');
        trigger.setAttribute('aria-expanded', 'false');
        selectEl.dispatchEvent(new Event('change', { bubbles: true }));
        syncYearSelectUi(selectEl);
      });

      menu.appendChild(item);
    });
  }

  document.addEventListener('click', (e) => {
    if (!e.target.closest('.year-select-ui')) {
      closeYearSelectMenus();
    }
  });

  function setYearSelectPlaceholder(selectEl, text) {
    if (!selectEl) return;
    selectEl.replaceChildren();
    const option = document.createElement('option');
    option.value = '';
    option.textContent = text;
    option.disabled = true;
    option.selected = true;
    selectEl.appendChild(option);
    selectEl.disabled = true;
    syncYearSelectUi(selectEl);
  }

  function fillYearOptions(selectEl, start, end) {
    if (!selectEl) return;
    for (let year = start; year <= end; year += 1) {
      const option = document.createElement('option');
      option.value = String(year);
      option.textContent = String(year);
      selectEl.appendChild(option);
    }
    syncYearSelectUi(selectEl);
  }

  function refreshYearEndOptions() {
    const range = window.dashboardFileYearRange;
    if (!yearEndInput || !range) return;

    const rangeStart = Number(range.year_start);
    const rangeEnd = Number(range.year_end);
    if (!Number.isInteger(rangeStart) || !Number.isInteger(rangeEnd) || rangeStart > rangeEnd) return;

    const selectedEnd = yearEndInput.value;
    const selectedStartValue = yearStartInput?.value || '';
    const selectedStart = Number(selectedStartValue);
    const endStart = selectedStartValue.length === 4 && Number.isInteger(selectedStart) ? selectedStart : rangeStart;

    setYearSelectPlaceholder(yearEndInput, '結束');
    fillYearOptions(yearEndInput, endStart, rangeEnd);
    yearEndInput.disabled = false;

    if (selectedEnd && Number(selectedEnd) >= endStart && Number(selectedEnd) <= rangeEnd) {
      yearEndInput.value = selectedEnd;
    } else {
      yearEndInput.value = '';
    }
    syncYearSelectUi(yearEndInput);
  }

  function populateYearSelects(range) {
    if (!yearStartInput || !yearEndInput) return;
    setYearSelectPlaceholder(yearStartInput, '起始');
    setYearSelectPlaceholder(yearEndInput, '結束');

    const start = Number(range?.year_start);
    const end = Number(range?.year_end);
    if (!Number.isInteger(start) || !Number.isInteger(end) || start > end) return;

    fillYearOptions(yearStartInput, start, end);
    fillYearOptions(yearEndInput, start, end);

    yearStartInput.disabled = false;
    yearEndInput.disabled = false;
    yearStartInput.value = '';
    yearEndInput.value = '';
    syncYearSelectUi(yearStartInput);
    syncYearSelectUi(yearEndInput);
  }

  setYearSelectPlaceholder(yearStartInput, '起始');
  setYearSelectPlaceholder(yearEndInput, '結束');

  window.validateDashboardYearRange = function(showAlert = false) {
    const ys = yearStartInput ? yearStartInput.value.trim() : '';
    const ye = yearEndInput ? yearEndInput.value.trim() : '';
    const range = window.dashboardFileYearRange;
    if (!range || ys.length !== 4 || ye.length !== 4) return true;

    const start = Number(ys);
    const end = Number(ye);
    if (!Number.isFinite(start) || !Number.isFinite(end)) return false;

    const isInvalidOrder = start > end;
    const isOutside = start < Number(range.year_start) || end > Number(range.year_end);
    if (isInvalidOrder || isOutside) {
      return false;
    }

    window.dashboardYearRangeAlertKey = '';
    return true;
  };

  window.loadDashboardFileYearRange = function(fileId) {
    window.dashboardFileYearRange = null;
    window.dashboardYearRangeAlertKey = '';
    setYearSelectPlaceholder(yearStartInput, '起始');
    setYearSelectPlaceholder(yearEndInput, '結束');
    if (!fileId) return Promise.resolve(null);

    return fetch('/api/dashboard/year_range', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ file_id: fileId })
    })
      .then(res => res.json())
      .then(data => {
        if (data.ok) {
          window.dashboardFileYearRange = {
            year_start: Number(data.year_start),
            year_end: Number(data.year_end)
          };
          populateYearSelects(window.dashboardFileYearRange);
          window.validateDashboardYearRange(false);
        }
        checkFiltersState();
        return window.dashboardFileYearRange;
      })
      .catch(() => {
        window.dashboardFileYearRange = null;
        checkFiltersState();
        return null;
      });
  };

  function resetDashboardFilters() {
    window.DashboardRenderer?.clearInsightCache?.();
    if (window.dashboardFileYearRange) {
      populateYearSelects(window.dashboardFileYearRange);
    } else {
      setYearSelectPlaceholder(yearStartInput, '起始');
      setYearSelectPlaceholder(yearEndInput, '結束');
    }
    if (behaviorSelect) behaviorSelect.value = '';

    document.querySelectorAll('.cancer-cb-leaf, .cancer-cb-subgroup, .cancer-cb-group').forEach(cb => {
      cb.checked = false;
      cb.indeterminate = false;
    });
    document.querySelectorAll('.item-checkbox, input[name="mainCategoryTab"]').forEach(cb => {
      cb.checked = false;
    });
    document.querySelectorAll('[id^="subItems-"]').forEach(div => {
      div.classList.add('d-none');
    });

    const favPresetSelect = document.getElementById('favPresetSelect');
    if (favPresetSelect) favPresetSelect.value = '';
    togglePresetActionButtons(false);

    window.selectedCancers = new Set();
    window.dashboardSelectedCancerIds = [];
    window.dashboardSelectedCancerDisplayKeys = [];
    window.dashboardSelectedCancerTitle = 'XX';

    document.querySelectorAll('.chart-pane').forEach(pane => {
      pane.classList.add('d-none');
    });
    document.getElementById('chartTabsArea')?.classList.add('d-none');
    document.getElementById('chartTabsContainer')?.replaceChildren();

    updateParentCheckboxes();
    updateStatus();
    checkFiltersState();
  }

  document.getElementById('btnResetFilters')?.addEventListener('click', resetDashboardFilters);

  window.addEventListener('pageshow', function() {
    if (sessionStorage.getItem('dashboard_reset_filters_on_return') === '1') {
      sessionStorage.removeItem('dashboard_reset_filters_on_return');
      resetDashboardFilters();
    }
  });

  function checkFiltersState() {
    const ys = yearStartInput ? yearStartInput.value.trim() : '';
    const ye = yearEndInput ? yearEndInput.value.trim() : '';
    const isYearValid = ys.length === 4 && ye.length === 4 && window.validateDashboardYearRange(false);

    const isBehaviorValid = isYearValid && behaviorSelect && behaviorSelect.value !== '';

    if (behaviorSelect) {
      behaviorSelect.disabled = !isYearValid;
    }

    const presetElements = [
      document.getElementById('favPresetSelect'),
      document.getElementById('btnSavePreset')
    ];
    presetElements.forEach(el => {
      if (el) {
        el.disabled = !isYearValid;
      }
    });

    const cancerPickerEl = document.getElementById('btnCancerPicker');
    if (cancerPickerEl) {
      cancerPickerEl.disabled = !isBehaviorValid;
    }

    const categoryRadios = document.querySelectorAll('input[name="mainCategoryTab"]');
    categoryRadios.forEach(radio => {
      radio.disabled = !isBehaviorValid || radio.dataset.group === 'cross_year';
      if (radio.dataset.group === 'cross_year') radio.checked = false;
    });

    const itemRadios = document.querySelectorAll('.item-checkbox');
    itemRadios.forEach(radio => {
      radio.disabled = !isBehaviorValid || radio.dataset.parent === 'cross_year';
      if (radio.dataset.parent === 'cross_year') radio.checked = false;
    });
    updateStageModeSelection(isBehaviorValid);
    updateStageSummaryOptions();
    updateTreatmentSelection(isBehaviorValid);
    updateSummary();
  }

  function updateStageModeSelection(isAvailable) {
    const detailed = document.getElementById('chkStageDetailed');
    const summary = document.getElementById('chkStageSummary');
    if (!detailed || !summary) return;

    if (!isAvailable) {
      detailed.disabled = true;
      summary.disabled = true;
      return;
    }

    if (summary.checked) {
      detailed.checked = false;
      detailed.disabled = true;
      summary.disabled = false;
      return;
    }

    if (detailed.checked) {
      summary.checked = false;
      summary.disabled = true;
      detailed.disabled = false;
      return;
    }

    detailed.disabled = false;
    summary.disabled = false;
  }

  function updateStageSummaryOptions() {
    const stageDetailed = document.getElementById('chkStageDetailed');
    const stageSummary = document.getElementById('chkStageSummary');
    const options = document.getElementById('stageSummaryOptions');
    if (!stageDetailed || !stageSummary || !options) return;
    const enabled = (stageDetailed.checked && !stageDetailed.disabled)
      || (stageSummary.checked && !stageSummary.disabled);
    const selectedCancers = new Set(window.selectedCancers || []);
    const appliesToSelectedCancer = {
      AJCC: () => selectedCancers.size > 0,
      FIGO: () => ['Cervix_Uteri', 'Cervix_cin3_in_situ', 'Cervix_invasive', 'Corpus_Uteri', 'Ovary'].some(value => selectedCancers.has(value)),
      BCLC: () => ['Liver_and_Intrahepatic_bile_duct', 'Liver'].some(value => selectedCancers.has(value)),
      MAC: () => ['Colon_and_Rectum_Anus', 'Colon', 'Rectum'].some(value => selectedCancers.has(value)),
      SCLC: () => [
        'Lung_and_Bronchus_Trachea', 'Trachea', 'Lung_and_Bronchus',
        'Small_cell_carcinoma',
        'Adenocarcinoma',
        'Squamous_cell_carcinoma'
      ].some(value => selectedCancers.has(value)),
      DSS: () => ['Lymphoma', 'Plasma_cell_neoplasms'].some(value => selectedCancers.has(value)),
      DRE: () => selectedCancers.has('Prostate'),
      'Breast Cancer Prognostic Stage': () => [
        'Breast', 'Breast_Female', 'Breast_Male', 'Breast_in_situ', 'Breast_invasive'
      ].some(value => selectedCancers.has(value)),
      Binet: () => ['Leukemia_and_myeloid_neoplasm', 'CLL'].some(value => selectedCancers.has(value))
    };
    const allCancersSelected = selectedCancers.has('All_Cancers');

    options.classList.toggle('is-open', enabled);
    options.querySelectorAll('.stage-summary-option').forEach(input => {
      const system = input.dataset.stageSystem;
      const isApplicable = allCancersSelected || appliesToSelectedCancer[system]?.() === true;
      input.disabled = !enabled || !isApplicable;
      if (input.disabled) input.checked = false;
    });
  }

  function updateTreatmentSelection(isAvailable) {
    const hasStageAnalysis = Boolean(document.querySelector('.stage-summary-option:checked'));
    const enabled = Boolean(isAvailable && hasStageAnalysis);
    document.querySelectorAll('#subItems-treatment .item-checkbox').forEach(input => {
      input.disabled = !enabled;
      if (!enabled) input.checked = false;
    });
    document.getElementById('treatmentStageRequired')?.classList.toggle('d-none', enabled);
  }

  function selectedAnnualStageOptions() {
    return {
      systems: Array.from(document.querySelectorAll('.annual-stage-system-checkbox:checked')).map(input => input.nextElementSibling?.textContent?.trim() || input.value)
    };
  }

  function selectedStageSummaryOptions() {
    const selections = {};
    document.querySelectorAll('.stage-summary-option:checked').forEach(input => {
      const system = input.dataset.stageSystem;
      const label = input.parentElement.textContent.trim();
      if (!selections[system]) selections[system] = [];
      selections[system].push(label);
    });
    return Object.entries(selections).map(([system, options]) => `${system}：${options.join('、')}`);
  }

  function updateSummary() {
    const ys = yearStartInput ? yearStartInput.value.trim() : '';
    const ye = yearEndInput ? yearEndInput.value.trim() : '';
    const summaryYear = document.getElementById('summaryYear');
    if (summaryYear) {
      if (ys && ye) summaryYear.textContent = ys === ye ? ys : `${ys} - ${ye}`;
      else if (ys) summaryYear.textContent = `${ys} 起`;
      else if (ye) summaryYear.textContent = `至 ${ye}`;
      else summaryYear.innerHTML = '<span class="text-muted">尚未選擇</span>';
    }

    const summaryBehavior = document.getElementById('summaryBehavior');
    if (summaryBehavior && behaviorSelect) {
      const selectedOpt = behaviorSelect.options[behaviorSelect.selectedIndex];
      if (behaviorSelect.value) summaryBehavior.textContent = selectedOpt.text;
      else summaryBehavior.innerHTML = '<span class="text-muted">尚未選擇</span>';
    }

    const summaryCancer = document.getElementById('summaryCancer');
    if (summaryCancer) {
      const btnText = document.getElementById('btnCancerPickerText')?.textContent.trim();
      if (!btnText || btnText.includes('尚未選擇')) {
        summaryCancer.innerHTML = '<span class="text-muted">尚未選擇</span>';
      } else {
        summaryCancer.textContent = window.dashboardSelectedCancerTitle || btnText.replace(/已選取 \d+ 項/g, '').trim();
      }
    }

    const summaryAnalysis = document.getElementById('summaryAnalysis');
    if (summaryAnalysis) {
      const checkedItems = document.querySelectorAll('.item-checkbox:checked');
      if (checkedItems.length > 0) {
        const selectedItemNames = groups => Array.from(checkedItems)
          .filter(el => groups.includes(el.dataset.parent) && !el.classList.contains('annual-stage-system-checkbox'))
          .map(el => el.nextElementSibling.textContent.trim());
        const itemNames = selectedItemNames(['incidence', 'diagnosis']);
        const stageOptions = selectedAnnualStageOptions();
        if (stageOptions.systems.length) {
          const summaryOptions = selectedStageSummaryOptions();
          const stageMode = stageOptions.systems.join('、');
          const stageSummary = summaryOptions.length
            ? `${stageMode}（${summaryOptions.join('；')}）`
            : stageMode;
          itemNames.push(`期別（${stageSummary}）`);
        }
        itemNames.push(...selectedItemNames(['treatment', 'cross_year']));
        summaryAnalysis.textContent = itemNames.join('、');
      } else {
        summaryAnalysis.innerHTML = '<span class="text-muted">尚未選擇</span>';
      }
      
      document.querySelectorAll('.cat-count-badge').forEach(badge => {
        const group = badge.getAttribute('data-parent-group');
        if (group) {
          const count = group === 'stage'
            ? document.querySelectorAll('.stage-summary-option:checked:not(:disabled)').length
            : document.querySelectorAll(`.item-checkbox:checked[data-parent="${group}"]`).length;
          if (count > 0) {
            badge.textContent = count;
            badge.classList.remove('d-none');
          } else {
            badge.classList.add('d-none');
          }
        }
      });

      const summaryAiStyle = document.getElementById('summaryAiStyle');
      const modeAiSelect = document.getElementById('mode_ai');
      if (summaryAiStyle && modeAiSelect) {
        const selectedOpt = modeAiSelect.options[modeAiSelect.selectedIndex];
        if (modeAiSelect.value) summaryAiStyle.textContent = selectedOpt.text;
        else summaryAiStyle.innerHTML = '<span class="text-muted">尚未選擇</span>';
      }
    }
  }

  if (yearStartInput && yearEndInput) {
    yearStartInput.addEventListener('change', function() {
      refreshYearEndOptions();
      checkFiltersState();
      window.validateDashboardYearRange(false);
    });
    yearEndInput.addEventListener('change', function() {
      checkFiltersState();
      window.validateDashboardYearRange(false);
    });
  }
  
  if (behaviorSelect) {
    behaviorSelect.addEventListener('change', checkFiltersState);
  }

  const modeAiSelect = document.getElementById('mode_ai');
  if (modeAiSelect) {
    modeAiSelect.addEventListener('change', updateSummary);
  }

  document.querySelectorAll('.item-checkbox').forEach(cb => {
    cb.addEventListener('change', updateSummary);
  });

  document.querySelectorAll('.annual-stage-system-checkbox').forEach(checkbox => {
    checkbox.addEventListener('change', function() {
      updateStageModeSelection(!checkbox.disabled);
      updateStageSummaryOptions();
      updateTreatmentSelection(!checkbox.disabled);
      updateSummary();
    });
  });

  document.querySelectorAll('.stage-summary-option').forEach(checkbox => {
    checkbox.addEventListener('change', function() {
      updateTreatmentSelection(!checkbox.disabled);
      updateSummary();
    });
  });

  document.querySelectorAll('input[name="mainCategoryTab"]').forEach(radio => {
    radio.addEventListener('change', function() {
      // Hide all subItems
      document.querySelectorAll('[id^="subItems-"]').forEach(div => {
        div.classList.add('d-none');
      });
      // Show the selected subItems group
      if (this.checked) {
        const group = this.getAttribute('data-group');
        const targetDiv = document.getElementById('subItems-' + group);
        if (targetDiv) {
          targetDiv.classList.remove('d-none');
        }
      }
      updateSummary();
    });
  });

  document.querySelectorAll('.cat-nav-btn').forEach(btn => {
    btn.addEventListener('show.bs.tab', function(e) {
      const oldTab = e.relatedTarget;
      if (oldTab) {
        oldTab.classList.remove('text-primary', 'fw-bold');
        oldTab.classList.add('text-secondary');
        oldTab.style.borderLeft = '4px solid transparent';
      }
      const newTab = e.target;
      if (newTab) {
        newTab.classList.remove('text-secondary');
        newTab.classList.add('text-primary', 'fw-bold');
        newTab.style.borderLeft = '4px solid #0d6efd';
      }
    });
  });

  updateParentCheckboxes();
  updateStatus();
  checkFiltersState();
})();

/* ==========================================
   檔案管理與查詢執行邏輯
   ========================================== */
function initDashboardControl() {
  /* ── 檔案列表選擇邏輯 ── */
  document.addEventListener('click', function(e) {
      const row = e.target.closest('#dashFileListBody tr');
      if (!row) return;
      if (!row.querySelector('a')) return;
      if (e.target.closest('.dashboard-delete-cell')) return;
      if (row.closest('.file-list-card.is-delete-mode')) {
          e.preventDefault();
          return;
      }
      
      e.preventDefault();
      const fileRows = document.querySelectorAll('#dashFileListBody tr');
      fileRows.forEach(r => {
          r.classList.remove('table-active');
          const link = r.querySelector('a');
          if(link) link.classList.replace('text-primary', 'text-dark');
          const badge = r.querySelector('.status-badge-selected');
          if(badge) badge.style.display = 'none';
      });
      
      row.classList.add('table-active');
      const activeLink = row.querySelector('a');
      if(activeLink) activeLink.classList.replace('text-dark', 'text-primary');
      const activeBadge = row.querySelector('.status-badge-selected');
      if(activeBadge) activeBadge.style.display = 'inline-block';
      const selectedFileId = row.dataset.fileId || '';
      if (window.loadDashboardFileYearRange) {
          window.loadDashboardFileYearRange(selectedFileId);
      }
  });
  document.addEventListener('keydown', function(e) {
      const row = e.target.closest('#dashFileListBody tr');
      if (!row || e.target !== row || !['Enter', ' '].includes(e.key)) return;
      e.preventDefault();
      row.click();
  });

  /* ── 查詢按鈕執行邏輯 ── */
  const btnConfigurePbi = document.getElementById('btnConfigurePbi');
  if (btnConfigurePbi) {
      btnConfigurePbi.addEventListener('click', async function() {
          let currentPath = '';
          try {
              const response = await fetch('/api/dashboard/pbi_settings');
              const result = await response.json();
              if (!result.ok) throw new Error(result.error || '讀取設定失敗');
              currentPath = result.settings?.publish_path || '';
          } catch (error) {
              utils.alert(`無法讀取 Power BI 發布設定：${error.message}`, 'error');
              return;
          }

          const entered = await Swal.fire({
              title: 'Power BI 發布設定',
              text: '請輸入唯一的 Power BI 發布檔案 UNC 路徑。儲存時會測試是否可寫入。',
              input: 'text',
              inputValue: currentPath,
              inputPlaceholder: '\\\\伺服器\\共享資料夾\\powerbi_dataset.xlsx',
              showCancelButton: true,
              confirmButtonText: '測試並儲存',
              cancelButtonText: '取消',
              confirmButtonColor: '#dc3545',
              cancelButtonColor: '#6c757d',
              inputValidator: (value) => value?.trim() ? undefined : '請輸入 Power BI 發布檔案路徑。'
          });
          if (!entered.isConfirmed) return;

          try {
              const response = await fetch('/api/dashboard/pbi_settings', {
                  method: 'PUT',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ publish_path: entered.value.trim() })
              });
              const result = await response.json();
              if (!result.ok) throw new Error(result.error || '儲存設定失敗');
              utils.alert('Power BI 發布路徑已儲存。之後將固定發布到此位置。', 'success');
          } catch (error) {
              utils.alert(`無法儲存 Power BI 發布路徑：${error.message}`, 'error');
          }
      });
  }

  const btnPublishPbi = document.getElementById('btnPublishPbi');
  if (btnPublishPbi) {
      btnPublishPbi.addEventListener('click', async function() {
          const activeRow = document.querySelector('#dashFileListBody tr.table-active');
          const fileId = activeRow?.dataset.fileId || '';
          const yearStart = document.getElementById('filterYearStart')?.value.trim() || '';
          const yearEnd = document.getElementById('filterYearEnd')?.value.trim() || '';
          const behavior = document.getElementById('filterBehavior')?.value || '';
          const cancers = Array.from(window.selectedCancers || []);

          if (!fileId || !yearStart || !yearEnd || cancers.length === 0) {
              utils.alert('請先完成檔案、年度、性態碼與癌別選擇。', 'warning');
              return;
          }
          const confirmed = await utils.confirm(
              '確定要發布目前篩選資料至共用 Power BI 報表嗎？這會覆蓋目前的 Power BI 發布資料。',
              '確認發布'
          );
          if (!confirmed.isConfirmed) {
              return;
          }

          btnPublishPbi.disabled = true;
          try {
              const response = await fetch('/api/dashboard/publish_pbi', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ file_id: fileId, cancers, year_start: yearStart, year_end: yearEnd, behavior })
              });
              const result = await response.json();
              if (!result.ok) throw new Error(result.error || '發布失敗');
              utils.alert(`已發布 ${result.rows} 筆資料至 Power BI；報表將於下一次刷新後更新。`, 'success');
          } catch (error) {
              utils.alert(`Power BI 發布失敗：${error.message}`, 'error');
          } finally {
              btnPublishPbi.disabled = false;
          }
      });
  }

  const btnDownloadPbiDataset = document.getElementById('btnDownloadPbiDataset');
  if (btnDownloadPbiDataset) {
      btnDownloadPbiDataset.addEventListener('click', async function() {
          const activeRow = document.querySelector('#dashFileListBody tr.table-active');
          const fileId = activeRow?.dataset.fileId || '';
          const yearStart = document.getElementById('filterYearStart')?.value.trim() || '';
          const yearEnd = document.getElementById('filterYearEnd')?.value.trim() || '';
          const behavior = document.getElementById('filterBehavior')?.value || '';
          const cancers = Array.from(window.selectedCancers || []);
          const cancerTitle = String(window.dashboardSelectedCancerTitle || '').trim();
          if (!fileId || !yearStart || !yearEnd || !behavior || cancers.length === 0) {
              utils.alert('請先完成檔案、年度、性態碼與癌別選擇。', 'warning');
              return;
          }
          btnDownloadPbiDataset.disabled = true;
          window.utils?.showLoading?.('正在產生Excel資料，請稍候…');
          try {
              const response = await fetch('/api/dashboard/download_pbi_dataset', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ file_id: fileId, cancers, cancer_title: cancerTitle, year_start: yearStart, year_end: yearEnd, behavior })
              });
              const contentType = response.headers.get('content-type') || '';
              if (!response.ok) {
                  const result = contentType.includes('application/json') ? await response.json() : {};
                  throw new Error(result.error || 'Excel 資料檔產生失敗');
              }
              const blob = await response.blob();
              const url = URL.createObjectURL(blob);
              const link = document.createElement('a');
              link.href = url;
              link.download = `${cancerTitle && cancerTitle !== 'XX' ? cancerTitle : 'dataset'}_dataset.xlsx`;
              document.body.appendChild(link);
              link.click();
              link.remove();
              URL.revokeObjectURL(url);
              utils.alert('Excel資料已下載完成。', 'success');
          } catch (error) {
              const message = error instanceof TypeError && error.message === 'Failed to fetch'
                  ? '無法連線至伺服器，請確認伺服器仍在執行後再試一次。'
                  : error.message;
              utils.alert(`無法下載 Excel 資料：${message}`, 'error');
          } finally {
              window.utils?.hideLoading?.();
              btnDownloadPbiDataset.disabled = false;
          }
      });
  }

  const btnExportPbip = document.getElementById('btnExportPbip');
  if (btnExportPbip) {
      btnExportPbip.addEventListener('click', async function() {
          const fileId = document.querySelector('#dashFileListBody tr.table-active')?.dataset.fileId || '';
          const yearStart = document.getElementById('filterYearStart')?.value.trim() || '';
          const yearEnd = document.getElementById('filterYearEnd')?.value.trim() || '';
          const behavior = document.getElementById('filterBehavior')?.value || '';
          const cancers = Array.from(window.selectedCancers || []);
          const analysisItems = Array.from(document.querySelectorAll('.item-checkbox:checked')).map(item => item.value);
          const supported = new Set(['性別年齡分佈', '年齡中位數', '可分析個案與確診個案']);
          if (!fileId || !yearStart || !yearEnd || !behavior || cancers.length === 0 || analysisItems.length === 0) {
              utils.alert('請先完成檔案、年度、性態碼、癌別及分析主題選擇。', 'warning');
              return;
          }
          if (analysisItems.some(item => !supported.has(item))) {
              utils.alert('目前 Power BI 公版只支援：性別年齡分佈、年齡中位數、可分析個案與確診個案。', 'warning');
              return;
          }
          btnExportPbip.disabled = true;
          window.utils?.showLoading?.('正在篩選資料並產生 Power BI 專案，請稍候…');
          try {
              const response = await fetch('/api/dashboard/export_pbip', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({file_id: fileId, cancers, year_start: yearStart, year_end: yearEnd,
                                        behavior, analysis_items: analysisItems})
              });
              const result = await response.json();
              if (!response.ok || !result.ok) throw new Error(result.error || 'Power BI 專案產生失敗');
              window.location.assign(result.download_url);
              utils.alert(`已產生 ${result.pages} 頁圖表、${result.rows} 筆資料的 Power BI 專案。解壓後開啟 PBIP，重新整理並另存為 PBIX。`, 'success');
          } catch (error) {
              utils.alert(`無法產生 Power BI 專案：${error.message}`, 'error');
          } finally {
              window.utils?.hideLoading?.();
              btnExportPbip.disabled = false;
          }
      });
  }

  const btnRunQuery = document.getElementById('btnRunQuery');
  if (btnRunQuery) {
      btnRunQuery.addEventListener('click', async function() {
          await window.DashboardI18n?.setLanguage('zh-TW');

          let selectedFileId = '';
          const activeRow = document.querySelector('#dashFileListBody tr.table-active');
          if (activeRow) {
              const link = activeRow.querySelector('a');
              selectedFileId = activeRow.dataset.fileId || '';
          }

          const yearStartVal = document.getElementById('filterYearStart')?.value.trim();
          const yearEndVal = document.getElementById('filterYearEnd')?.value.trim();
          if (!yearStartVal || !yearEndVal || yearStartVal.length !== 4 || yearEndVal.length !== 4) {
              utils.alert('請先輸入四位數的年度！', 'warning');
              return;
          }

          const yearStartNum = Number(yearStartVal);
          const yearEndNum = Number(yearEndVal);
          window.dashboardYearRangeAlertKey = '';
          if (yearStartNum > yearEndNum || !window.validateDashboardYearRange(true)) {
              return;
          }
          
          const behaviorVal = document.getElementById('filterBehavior')?.value;
          if (!behaviorVal) {
              utils.alert('請先選擇性態碼！', 'warning');
              return;
          }

          if (!selectedFileId) {
              utils.alert('請先從上方檔案列表點選要分析的檔案！', 'warning');
              return;
          }
          window.dashboardAnalysisFileId = selectedFileId;

          if (!(window.selectedCancers instanceof Set) || window.selectedCancers.size === 0) {
              utils.alert('請先選擇癌別！', 'warning');
              return;
          }

          if (document.querySelectorAll('.item-checkbox:checked').length === 0) {
              utils.alert('請至少選擇一個分析項目！', 'warning');
              return;
          }

          const isStageAnalysis = document.getElementById('chkGroupStage')?.checked === true;
          if (isStageAnalysis) {
              const stageModes = [
                  document.getElementById('chkStageDetailed'),
                  document.getElementById('chkStageSummary')
              ].filter(input => input?.checked);
              if (stageModes.length !== 1) {
                  utils.alert('期別分析請先選擇「分期呈現最細碼」或「分期不呈現最細碼」！', 'warning');
                  return;
              }

              const selectedStageOptions = document.querySelectorAll('.stage-summary-option:checked:not(:disabled)');
              if (selectedStageOptions.length === 0) {
                  utils.alert('期別分析請至少選擇一個分期系統的表圖項目！', 'warning');
                  return;
              }
          }

           window.DashboardRenderer?.clearInsightCache?.();
           btnRunQuery.dataset.defaultLabel = btnRunQuery.textContent;
           btnRunQuery.textContent = '正在建立任務…';
           document.querySelectorAll('.chart-pane').forEach(pane => {pane.classList.add('d-none');});
           document.getElementById('chartTabsArea')?.classList.add('d-none');

          const dashboardAnalyzePayload = {
              file_id: selectedFileId,
              cancers: Array.from(window.selectedCancers || []),
              // Keep the result and annual-report sections separate for every
              // top-level cancer selection. `cancers` remains the full filter
              // set so parent groups can include their generic subgroups.
              report_cancers: Array.from(window.dashboardSelectedCancerDisplayKeys || []),
              year_start: yearStartVal,
              year_end: yearEndVal,
              behavior: behaviorVal,
              analysis_items: Array.from(document.querySelectorAll('.item-checkbox:checked'))
                  .map(item => item.value),
              stage_options: Array.from(document.querySelectorAll('.stage-summary-option:checked'))
                  .map(item => ({
                      system: item.dataset.stageSystem,
                      option: item.value,
                      detailed: document.getElementById('chkStageDetailed')?.checked === true
                  }))
          };
          fetch('/api/dashboard/analyze_file', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify(dashboardAnalyzePayload)
          })
          .then(res => res.json())
          .then(data => {
              if (data.ok) {
                  const reportEntries = Array.isArray(data.data?.reports)
                      ? data.data.reports
                      : [{
                          key: (window.dashboardSelectedCancerDisplayKeys || [])[0] || '',
                          title: window.DashboardRenderer?.getSelectedCancerTitle?.() || '癌症',
                          data: data.data
                      }];
                  const usableReports = reportEntries.filter(entry => !entry?.data?.noDataWarning);
                  const chartData = usableReports[0]?.data;
                  window.dashboardReportEntries = usableReports;
                  if (usableReports.length !== reportEntries.length) {
                      const unavailableTitles = reportEntries
                          .filter(entry => entry?.data?.noDataWarning)
                          .map(entry => entry.title)
                          .filter(Boolean);
                      if (unavailableTitles.length) {
                          console.warn('No matching cases for selected cancer reports:', unavailableTitles.join('、'));
                      }
                  }
                  if (chartData && chartData.noDataWarning) {
                      // Do not leave a previous query's report visible when this query has no cases.
                      window.lastChartData = null;
                      document.querySelectorAll('.chart-pane').forEach(pane => pane.classList.add('d-none'));
                      document.getElementById('chartTabsArea')?.classList.add('d-none');
                      document.getElementById('chartTabsContainer')?.replaceChildren();
                      if (window.utils && window.utils.hideLoading) {
                          window.utils.hideLoading();
                      } else if (window.dashboardChartInstance) {
                          window.dashboardChartInstance.hideLoading();
                      }
                      utils.alert(chartData.noDataWarning, 'warning');
                      return;
                  }
                  if (!chartData) {
                      if (window.utils && window.utils.hideLoading) window.utils.hideLoading();
                      utils.alert('依目前選擇的年度、癌別與性態碼查無符合個案，無法產生分析結果。', 'warning');
                      return;
                  }
                  window.lastChartData = chartData;

                  const histologyWarnings = Array.isArray(chartData.histologyWarnings) ? chartData.histologyWarnings : [];
                  const histologyChecked = Boolean(document.getElementById('chkDiagnosisHistology')?.checked);

                  const chartTabsArea = document.getElementById('chartTabsArea');
                  const chartTabsContainer = document.getElementById('chartTabsContainer');
                  if (chartTabsContainer) chartTabsContainer.innerHTML = '';
                  
                  let anyChecked = false;
                  let firstBtn = null;
                  const addedChartTargets = new Set();

                  document.querySelectorAll('.item-checkbox').forEach(itemChk => {
                      const targetSelector = itemChk.getAttribute('data-target');
                      if (targetSelector && itemChk.checked) {
                          anyChecked = true;
                          if (addedChartTargets.has(targetSelector)) return;
                          addedChartTargets.add(targetSelector);
                          if (chartTabsContainer) {
                              const btn = document.createElement('button');
                              btn.className = 'btn btn-outline-primary chart-tab-btn';
                              btn.type = 'button';
                              btn.dataset.labelZh = itemChk.value;
                              btn.innerText = window.AnnualReportRenderer?.resultTabLabel(itemChk.value, window.DashboardI18n?.getLanguage()) || itemChk.value;
                              btn.dataset.target = targetSelector;
                              
                              btn.addEventListener('click', function() {
                                  chartTabsContainer.querySelectorAll('.chart-tab-btn').forEach(b => b.classList.remove('active'));
                                  this.classList.add('active');
                                  document.querySelectorAll('.chart-pane').forEach(pane => pane.classList.add('d-none'));
                                  const targetPane = document.querySelector(this.dataset.target);
                                  if (targetPane) {
                                      targetPane.classList.remove('d-none');
                                      if (typeof echarts !== 'undefined') {
                                          setTimeout(() => {
                                              const chartDoms = targetPane.querySelectorAll('div[_echarts_instance_], #main');
                                              chartDoms.forEach(c => {
                                                  const inst = echarts.getInstanceByDom(c);
                                                  if (inst) inst.resize();
                                              });
                                              if (targetPane.id === 'chartPane-CrossYearSurvival') {
                                                  window.DashboardRenderer?.updateSurvivalChartLayout?.();
                                              }
                                              
                                          }, 50);
                                      }
                                  }
                              });
                              
                              chartTabsContainer.appendChild(btn);
                              if (!firstBtn) firstBtn = btn;
                          }
                      }
                  });
                  


                  const llmConfigs = [
                      { btnId: 'btnAiMain', title: '性別與年齡分佈', dataKey: 'genderAgeData', fields: ['性別', '年齡'], respId: 'llmResponseMain' },
                      { btnId: 'btnAiMedian', title: '年齡中位數', dataKey: 'ageMedianData', fields: ['年齡', '性別'], respId: 'llmResponseMedian' },
                      { btnId: 'btnAiAnalyzable', title: '癌症登記可分析個案與確診個案', dataKey: 'analyzableConfirmedData', fields: ['可分析個案', '確診個案'], respId: 'llmResponseAnalyzable' },
                      { btnId: 'btnAiHistology', title: '組織型態分佈', dataKey: 'histologyData', fields: ['組織型態', '個案數'], respId: 'llmResponseHistology' },
                      { btnId: 'btnAiDiagnosisClassification', title: '個案分類', dataKey: 'diagnosisClassificationData', fields: ['個案分類'], respId: 'llmResponseDiagnosisClassification' },
                      {
                          btnId: 'btnAiTreatmentFirstCourse',
                          title: '期別與首次療程',
                          dataKey: 'stageFirstCourseData',
                          fields: [],
                          respId: 'llmResponseTreatmentFirstCourse',
                          getData: (data) => {
                              const tables = Array.isArray(data.stageFirstCourseData) ? data.stageFirstCourseData : [];
                              const activeSystem = window.stageFirstCourseActiveSystem;
                              const item = tables.find(table => table.system === activeSystem) || tables[0] || {};
                              return {
                                  stage_system: item.system || '',
                                  stage_mode: item.stage_mode || '',
                                  stage_columns: item.stage_columns || [],
                                  treatment_rows: item.rows || [],
                                  totals: item.totals || [],
                                  total_count: item.total_count || 0,
                                  analyzable_count: item.analyzable_count || 0,
                                  excluded_unknown: item.excluded_unknown || 0,
                                  excluded_not_applicable: item.excluded_not_applicable || 0,
                                  excluded_unclassified_treatment: item.excluded_unclassified_treatment || 0
                              };
                          },
                          getFieldKey: (data) => {
                              const tables = Array.isArray(data.stageFirstCourseData) ? data.stageFirstCourseData : [];
                              const item = tables.find(table => table.system === window.stageFirstCourseActiveSystem) || tables[0];
                              return item?.system ? `期別與首次療程（${item.system}期別）` : '期別與首次療程';
                          }
                      }
,
                      {
                          btnId: 'btnAiTreatmentSurgery',
                          title: '期別與手術術式',
                          dataKey: 'stageSurgeryData',
                          fields: [],
                          respId: 'llmResponseTreatmentSurgery',
                          getData: (data) => {
                              const tables = Array.isArray(data.stageSurgeryData) ? data.stageSurgeryData : [];
                              const activeKey = window.stageSurgeryActiveTableKey;
                              const item = tables.find((table, index) => `${table.manual_key || 'unknown'}::${table.system || 'stage'}::${index}` === activeKey) || tables[0] || {};
                              return {
                                  cancer: item.cancer_name || item.manual_key || '',
                                  cancer_en: item.cancer_name_en || '',
                                  stage_system: item.system || '',
                                  stage_mode: item.stage_mode || '',
                                  stage_columns: item.stage_columns || [],
                                  surgery_rows: item.rows || [],
                                  totals: item.totals || [],
                                  total_count: item.total_count || 0,
                                  analyzable_count: item.analyzable_count || 0,
                                  excluded_unknown: item.excluded_unknown || 0,
                                  excluded_not_applicable: item.excluded_not_applicable || 0,
                                  excluded_unmapped_surgery: item.excluded_unmapped_surgery || 0
                              };
                          },
                          getFieldKey: (data) => {
                              const tables = Array.isArray(data.stageSurgeryData) ? data.stageSurgeryData : [];
                              const activeKey = window.stageSurgeryActiveTableKey;
                              const item = tables.find((table, index) => `${table.manual_key || 'unknown'}::${table.system || 'stage'}::${index}` === activeKey) || tables[0];
                              const index = tables.indexOf(item);
                              return index >= 0 ? window.AnnualReportRenderer.surgeryInsightKey(item, index) : '期別與手術術式';
                          }
                      }                  ];

                  // 年報送交 LLM 前，先把畫面表格使用的數值固定整理成摘要。
                  // LLM 只負責把已驗證的數字改寫成敘述，不再自行重算小計或百分比。
                  const annualNumber = (value) => {
                      const number = Number(value);
                      return Number.isFinite(number) ? number : 0;
                  };

                  const annualSum = (values) => Array.isArray(values)
                      ? values.reduce((sum, value) => sum + annualNumber(value), 0)
                      : 0;

                  const annualPercent = (value, total) => total
                      ? `${((annualNumber(value) / annualNumber(total)) * 100).toFixed(1)}%`
                      : '0.0%';

                  const annualLabels = (values, length) => Array.from(
                      { length: Math.max(Array.isArray(values) ? values.length : 0, length || 0) },
                      (_, index) => String((Array.isArray(values) ? values[index] : '') ?? '')
                  );

                  const annualRowsByColumns = (rows, columns) => (Array.isArray(rows) ? rows : []).map((row) => {
                      const values = Array.isArray(row?.values) ? row.values.map(annualNumber) : [];
                      const byColumn = {};
                      columns.forEach((column, index) => {
                          byColumn[String(column)] = values[index] || 0;
                      });
                      return {
                          label: row?.treatment || row?.surgery || row?.procedure || row?.sex || row?.age || row?.name || row?.label || '',
                          by_column: byColumn,
                          row_total: annualSum(values),
                          row_percentage: null
                      };
                  });

                  const buildAnnualInsightPayload = (fieldKey, sourceData) => {
                      const source = sourceData && typeof sourceData === 'object' ? sourceData : {};
                      let verifiedSummary = { summary_version: 1, field_key: fieldKey };

                      if (fieldKey === '性別與年齡分佈') {
                          const male = Array.isArray(source.male) ? source.male.map(annualNumber) : [];
                          const female = Array.isArray(source.female) ? source.female.map(annualNumber) : [];
                          const total = Array.isArray(source.total) ? source.total.map(annualNumber) : [];
                          const categories = annualLabels(source.categories, Math.max(male.length, female.length, total.length));
                          const ageGroups = categories.map((label, index) => ({
                              label,
                              male_count: male[index] || 0,
                              female_count: female[index] || 0,
                              total_count: total[index] || 0
                          }));
                          const maleCount = annualSum(male);
                          const femaleCount = annualSum(female);
                          const totalCount = annualSum(total);
                          ageGroups.forEach((group) => {
                              group.percentage = annualPercent(group.total_count, totalCount);
                          });
                          const nonzeroAgeGroups = ageGroups.filter(group => group.total_count > 0);
                          const rankedAgeGroups = [...nonzeroAgeGroups]
                              .sort((left, right) => right.total_count - left.total_count);
                          const thirdRankCount = rankedAgeGroups[Math.min(2, rankedAgeGroups.length - 1)]?.total_count;
                          const topAgeGroups = rankedAgeGroups.filter(group => group.total_count >= thirdRankCount);
                          const ageTotalsMatch = ageGroups.every(group => (
                              group.male_count + group.female_count === group.total_count
                          ));
                          verifiedSummary = {
                              ...verifiedSummary,
                              summary_type: 'gender_age_distribution',
                              denominator: 'genderAgeData.total 的總和',
                              total_count: totalCount,
                              male_count: maleCount,
                              female_count: femaleCount,
                              male_percentage: annualPercent(maleCount, totalCount),
                              female_percentage: annualPercent(femaleCount, totalCount),
                              age_groups: ageGroups,
                              top_age_groups: topAgeGroups,
                              consistency_check: {
                                  male_plus_female_equals_total: maleCount + femaleCount === totalCount,
                                  each_age_total_equals_male_plus_female: ageTotalsMatch
                              }
                          };
                      } else if (fieldKey === '年齡中位數') {
                          const maleCount = annualNumber(source.male_count);
                          const femaleCount = annualNumber(source.female_count);
                          const totalCount = annualNumber(source.total_count) || maleCount + femaleCount;
                          verifiedSummary = {
                              ...verifiedSummary,
                              summary_type: 'median_age',
                              total_count: totalCount,
                              male_count: maleCount,
                              female_count: femaleCount,
                              male_median_age: maleCount > 0 ? (source.male ?? null) : null,
                              female_median_age: femaleCount > 0 ? (source.female ?? null) : null,
                              // 性別比固定以女性為 1；女性為 0 時無法計算。
                              sex_ratio_male_to_female_1: femaleCount > 0 ? (source.male_ratio ?? null) : null
                          };
                      } else if (fieldKey === '組織型態分佈' && Array.isArray(source)) {
                          const rows = source.map((row) => ({
                              label: row?.name || row?.code || '',
                              label_en: row?.name_en || row?.name || row?.code || '',
                              code: row?.code || '',
                              count: annualNumber(row?.count)
                          }));
                          const totalCount = annualSum(rows.map(row => row.count));
                          rows.forEach(row => { row.percentage = annualPercent(row.count, totalCount); });
                          verifiedSummary = {
                              ...verifiedSummary,
                              summary_type: 'histology_distribution',
                              total_count: totalCount,
                              rows,
                              top_rows: [...rows].sort((left, right) => right.count - left.count).slice(0, 5)
                          };
                      } else if (source && (Array.isArray(source.stage_labels) || Array.isArray(source.stage_columns))) {
                          const columns = Array.isArray(source.stage_labels)
                              ? source.stage_labels
                              : source.stage_columns;
                          const totals = Array.isArray(source.stage_totals)
                              ? source.stage_totals.map(annualNumber)
                              : Array.isArray(source.totals)
                                  ? source.totals.map(annualNumber)
                                  : [];
                          const rowKey = Array.isArray(source.sex_rows)
                              ? 'sex_rows'
                              : Array.isArray(source.age_rows)
                                  ? 'age_rows'
                                  : Array.isArray(source.treatment_rows)
                                      ? 'treatment_rows'
                                      : 'surgery_rows';
                          const rows = annualRowsByColumns(source[rowKey], columns);
                          const totalCount = annualNumber(source.total_count) || annualSum(totals);
                          rows.forEach(row => { row.row_percentage = annualPercent(row.row_total, totalCount); });
                          const columnTotals = {};
                          columns.forEach((column, index) => {
                              columnTotals[String(column)] = totals[index] || 0;
                          });
                          const stageEntries = columns.map((label, index) => ({ label: String(label), count: totals[index] || 0 }));
                          const positiveStages = stageEntries.filter(item => item.count > 0);
                          const minimumPositive = positiveStages.length ? Math.min(...positiveStages.map(item => item.count)) : null;
                          const maximum = stageEntries.length ? Math.max(...stageEntries.map(item => item.count)) : null;
                          verifiedSummary = {
                              ...verifiedSummary,
                              summary_type: rowKey === 'treatment_rows' || rowKey === 'surgery_rows'
                                  ? 'stage_treatment_distribution'
                                  : 'stage_distribution',
                              stage_columns: columns,
                              column_totals: columnTotals,
                              minimum_nonzero_stages: positiveStages.filter(item => item.count === minimumPositive),
                              maximum_stages: stageEntries.filter(item => item.count === maximum),
                              percentage_denominator: totalCount,
                              column_percentages: columns.reduce((result, column, index) => {
                                  result[String(column)] = annualPercent(totals[index] || 0, totalCount);
                                  return result;
                              }, {}),
                              total_count: totalCount,
                              analyzable_count: annualNumber(source.analyzable_count),
                              included_count: source.included_count == null ? totalCount : annualNumber(source.included_count),
                              rows,
                              excluded_unknown: annualNumber(source.excluded_unknown ?? source.unknown_count),
                              excluded_not_applicable: annualNumber(source.excluded_not_applicable ?? source.not_applicable_count),
                              excluded_unmapped_surgery: annualNumber(source.excluded_unmapped_surgery),
                              excluded_unclassified_treatment: annualNumber(source.excluded_unclassified_treatment)
                          };
                      } else if (source && typeof source === 'object') {
                          const numericFields = Object.entries(source)
                              .filter(([, value]) => Number.isFinite(Number(value)))
                              .reduce((result, [key, value]) => {
                                  result[key] = annualNumber(value);
                                  return result;
                              }, {});
                          verifiedSummary = {
                              ...verifiedSummary,
                              summary_type: 'display_data_summary',
                              numeric_fields: numericFields
                          };
                      }

                      return {
                          verified_summary: verifiedSummary,
                          display_data: source
                      };
                  };

                  // 單張圖表的「重新產生敘述」也共用年報批次使用的驗證摘要。
                  // 暴露成 Renderer 方法，讓 dashboard.js 的期別分頁也能使用同一套規則。
                  window.DashboardRenderer = window.DashboardRenderer || {};
                  window.DashboardRenderer.buildVerifiedInsightPayload = buildAnnualInsightPayload;

                  const collectAnnualReportItems = (reports) => {
                      const items = [];
                      const modeAi = document.getElementById('mode_ai')?.value || 'balanced';
                      const addItem = (reportEntry, fieldKey, insightData, fields) => {
                          const llmData = buildAnnualInsightPayload(fieldKey, insightData);
                          items.push({
                              item_id: `${reportEntry.key || 'cancer'}::${fieldKey}::${items.length + 1}`,
                              report_key: reportEntry.key || '',
                              report_title: reportEntry.title || '癌症',
                              field_key: fieldKey,
                              data: llmData,
                              fields,
                              mode_ai: modeAi,
                              year_start: yearStartVal,
                              year_end: yearEndVal,
                              language: 'zh-TW'
                          });
                      };
                      const checked = (id) => document.getElementById(id)?.checked === true;

                      reports.forEach((reportEntry) => {
                          const reportData = reportEntry.data || {};
                          if (reportData.noDataWarning) return;

                          if (checked('chkIncidenceAge')) {
                              addItem(reportEntry, '性別與年齡分佈', reportData.genderAgeData || {}, ['性別', '年齡']);
                          }
                          if (checked('chkIncidenceMedian')) {
                              addItem(reportEntry, '年齡中位數', reportData.ageMedianData || {}, ['年齡', '性別']);
                          }
                          if (checked('chkDiagnosisAnalyzable')) {
                              addItem(reportEntry, '癌症登記可分析個案與確診個案', reportData.analyzableConfirmedData || {}, ['可分析個案', '確診個案']);
                          }
                          if (checked('chkDiagnosisHistology')) {
                              const validHistology = (reportData.histologyData || [])
                                  .filter(item => item.name !== 'Unknown / 未對應組織型態');
                              const total = validHistology.reduce((sum, item) => sum + Number(item.count || 0), 0);
                              addItem(reportEntry, '組織型態分佈', validHistology.map(item => ({
                                  code: item.code,
                                  name: item.name,
                                  name_en: item.name_en,
                                  count: item.count,
                                  percentage: total > 0 ? `${(Number(item.count || 0) / total * 100).toFixed(1)}%` : '0.0%'
                              })), ['組織型態', '個案數']);
                          }
                          if (checked('chkDiagnosisClassification')) {
                              addItem(reportEntry, '個案分類', reportData.diagnosisClassificationData || {}, ['個案分類']);
                          }
                          if (checked('chkStageDetailed') || checked('chkStageSummary')) {
                              (reportData.stageReports || []).forEach((stageReport) => {
                                  const normalized = window.DashboardRenderer.normalizeStageDistributionData(stageReport);
                                  const view = stageReport.view || 'stage';
                                  const fieldKey = `${normalized.staging_system || ''} Stage Distribution${view === 'sex' ? ' by Sex' : view === 'age' ? ' by Age Group' : ''}`;
                                  addItem(reportEntry, fieldKey, {
                                      staging_system: normalized.staging_system,
                                      stage_labels: normalized.stage_labels,
                                      stage_totals: normalized.stage_totals,
                                      sex_rows: view === 'sex' ? normalized.sex_rows : undefined,
                                      age_rows: view === 'age' ? normalized.age_rows : undefined,
                                      analyzable_count: normalized.analyzable_count,
                                      unknown_count: normalized.unknown_count,
                                      not_applicable_count: normalized.not_applicable_count,
                                      included_count: normalized.included_count
                                  }, view === 'sex'
                                      ? ['期別', '性別', '個案數', '百分比']
                                      : view === 'age'
                                          ? ['期別', '年齡層', '個案數', '百分比']
                                          : ['期別', '個案數', '百分比']);
                              });
                          }
                          if (checked('chkTreatmentFirstCourse')) {
                              (reportData.stageFirstCourseData || []).forEach((table) => {
                                  if (!table.system) return;
                                  addItem(reportEntry, `期別與首次療程（${table.system}期別）`, {
                                      stage_system: table.system,
                                      stage_mode: table.stage_mode || '',
                                      stage_columns: table.stage_columns || [],
                                      treatment_rows: table.rows || [],
                                      totals: table.totals || [],
                                      total_count: table.total_count || 0,
                                      analyzable_count: table.analyzable_count || 0,
                                      excluded_unknown: table.excluded_unknown || 0,
                                      excluded_not_applicable: table.excluded_not_applicable || 0,
                                      excluded_unclassified_treatment: table.excluded_unclassified_treatment || 0
                                  }, []);
                              });
                          }
                          if (checked('chkTreatmentSurgery')) {
                              (reportData.stageSurgeryData || []).forEach((table, index) => {
                                  addItem(reportEntry, window.AnnualReportRenderer.surgeryInsightKey(table, index), {
                                      cancer: table.cancer_name || table.manual_key || '',
                                      cancer_en: table.cancer_name_en || '',
                                      stage_system: table.system || '',
                                      stage_mode: table.stage_mode || '',
                                      stage_columns: table.stage_columns || [],
                                      surgery_rows: table.rows || [],
                                      totals: table.totals || [],
                                      total_count: table.total_count || 0,
                                      analyzable_count: table.analyzable_count || 0,
                                      excluded_unknown: table.excluded_unknown || 0,
                                      excluded_not_applicable: table.excluded_not_applicable || 0,
                                      excluded_unmapped_surgery: table.excluded_unmapped_surgery || 0
                                  }, []);
                              });
                          }
                      });
                      return items;
                  };

                  llmConfigs.forEach(cfg => {
                      const btn = document.getElementById(cfg.btnId);
                      if (btn) {
                          btn.style.display = 'block';
                          btn.innerHTML = window.DashboardRenderer.t('regenerateInsight');
                          const getFieldKey = () => cfg.getFieldKey ? cfg.getFieldKey(window.lastChartData || {}) : cfg.title;
                          btn.dataset.insightFieldKey = getFieldKey();
                          btn.onclick = (event) => {
                              const fieldKey = getFieldKey();
                              btn.dataset.insightFieldKey = fieldKey;
                              let dataToSend = cfg.getData
                                  ? cfg.getData(window.lastChartData || {})
                                  : window.lastChartData[cfg.dataKey];
                              if (cfg.btnId === 'btnAiHistology' && dataToSend) {
                                  // 過濾掉 Unknown / 未對應組織型態，並重新計算百分比以與表格配平
                                  const validHist = dataToSend.filter(item => item.name !== 'Unknown / 未對應組織型態');
                                  const totalValid = validHist.reduce((sum, item) => sum + item.count, 0);
                                  dataToSend = validHist.map(item => {
                                      const pct = totalValid > 0 ? ((item.count / totalValid) * 100).toFixed(1) + '%' : '0.0%';
                                      return {
                                          code: item.code,
                                          name: item.name,
                                          name_en: item.name_en,
                                          count: item.count,
                                          percentage: pct
                                      };
                                  });
                              }
                              const llmData = buildAnnualInsightPayload(fieldKey, dataToSend);
                              const currentRequest = window.DashboardRenderer.fetchLlmInsightWithRetry(
                                  fieldKey, llmData, cfg.fields, cfg.respId, cfg.btnId,
                                  {
                                      forceRefresh: event?.isTrusted === true,
                                      reportKey: window.dashboardActiveCancerKey || '',
                                      reportTitle: window.DashboardRenderer.getSelectedCancerTitle?.() || ''
                                  }
                              );
                              return currentRequest;
                          };
                      }
                  });

                  document.querySelectorAll('[id^="llmResponse"]').forEach(el => {
                      el.innerText = window.DashboardRenderer.t('autoInsight');
                  });

                  const variantInsightTasks = [];
                  let initialTreatmentSystem = '';

                  if (window.DashboardRenderer) {
                      const yearTitle = window.DashboardRenderer.getSelectedYearTitle();
                      const cancerTitle = window.DashboardRenderer.getSelectedCancerTitle();
                      window.DashboardRenderer.renderSexAgeTable(chartData.genderAgeData, yearTitle, cancerTitle);
                      window.DashboardRenderer.renderAgeMedianTable(chartData.ageMedianData, yearTitle, cancerTitle);
                      window.DashboardRenderer.renderAnalyzableConfirmedTable(chartData.analyzableConfirmedData, yearTitle, cancerTitle);
                      window.DashboardRenderer.renderHistologyTable(chartData.histologyData, yearTitle, cancerTitle, chartData.histologyNoDataReason);
                      window.DashboardRenderer.renderColonHistologyTableNote(chartData.histologyWarnings);
                      window.DashboardRenderer.renderHistologyWarningButton(histologyChecked ? histologyWarnings : []);
                      window.DashboardRenderer.renderDiagnosisClassificationTable(chartData.diagnosisClassificationData, yearTitle, cancerTitle);
                      window.DashboardRenderer.renderDiagnosisClassificationChart(chartData.diagnosisClassificationData, yearTitle, cancerTitle);
                      const stageChecked = Boolean(
                          document.getElementById('chkStageDetailed')?.checked
                          || document.getElementById('chkStageSummary')?.checked
                      );
                      if (stageChecked) {
                          let stageReports = Array.isArray(chartData.stageReports) ? chartData.stageReports : [];
                          if (!stageReports.length) {
                              stageReports = Array.from(document.querySelectorAll('.stage-summary-option:checked')).map(input => ({
                                  ...window.DashboardRenderer.getStageDistributionPreviewData(),
                                  option: input.value,
                                  staging_system: input.dataset.stageSystem || 'AJCC',
                                  view: input.value.includes('年齡層期別') ? 'age' : input.value.includes('性別期別') ? 'sex' : 'stage'
                              }));
                           }
                           chartData.stageReports = stageReports;
                           window.DashboardRenderer.renderStageReportTabs(stageReports, yearTitle, cancerTitle);
                           if (stageReports.length) {
                               [...stageReports.slice(1), stageReports[0]].forEach(report => variantInsightTasks.push(
                                   () => window.DashboardRenderer.configureStageInsight(report)
                               ));
                           }
                       }
                       window.DashboardRenderer.renderStageFirstCourseTables(chartData.stageFirstCourseData, yearTitle, cancerTitle);
                       window.DashboardRenderer.renderStageSurgeryTables(chartData.stageSurgeryData, yearTitle, cancerTitle);
                       const treatmentTables = Array.isArray(chartData.stageFirstCourseData)
                           ? chartData.stageFirstCourseData
                           : [];
                       const treatmentSystems = treatmentTables.map(table => table.system);
                       initialTreatmentSystem = treatmentSystems.includes(window.stageFirstCourseActiveSystem)
                           ? window.stageFirstCourseActiveSystem
                           : treatmentSystems[0] || '';
                       const treatmentInsightButton = document.getElementById('btnAiTreatmentFirstCourse');
                       if (document.getElementById('chkTreatmentFirstCourse')?.checked && initialTreatmentSystem) {
                           [...new Set(treatmentSystems.filter(Boolean))].forEach(system => variantInsightTasks.push(async () => {
                               window.stageFirstCourseActiveSystem = system;
                               try { return await treatmentInsightButton?.onclick?.(); }
                               finally { window.stageFirstCourseActiveSystem = initialTreatmentSystem; }
                           }));
                       }
                       window.stageFirstCourseActiveSystem = initialTreatmentSystem;
                       window.DashboardRenderer.renderStageFirstCourseTables(chartData.stageFirstCourseData, yearTitle, cancerTitle);                       const surgeryTables = Array.isArray(chartData.stageSurgeryData)
                           ? chartData.stageSurgeryData
                           : [];
                       const surgeryKeys = surgeryTables.map((table, index) => window.AnnualReportRenderer.surgeryTableKey(table, index));
                       const initialSurgeryKey = surgeryKeys.includes(window.stageSurgeryActiveTableKey)
                           ? window.stageSurgeryActiveTableKey
                           : surgeryKeys[0] || '';
                       const surgeryInsightButton = document.getElementById('btnAiTreatmentSurgery');
                       if (document.getElementById('chkTreatmentSurgery')?.checked && initialSurgeryKey) {
                           surgeryKeys.forEach(key => variantInsightTasks.push(async () => {
                               window.stageSurgeryActiveTableKey = key;
                               try { return await surgeryInsightButton?.onclick?.(); }
                               finally { window.stageSurgeryActiveTableKey = initialSurgeryKey; }
                           }));
                       }
                       window.stageSurgeryActiveTableKey = initialSurgeryKey;
                       window.DashboardRenderer.renderStageSurgeryTables(chartData.stageSurgeryData, yearTitle, cancerTitle);
                      window.DashboardRenderer.renderSurvivalTable(chartData.survivalData, yearTitle, cancerTitle);
                      window.DashboardRenderer.updateChartCaptions(yearTitle, cancerTitle);
                  }

                  if (window.dashboardChartInstance) {
                      const genderAgeOption = window.DashboardRenderer && window.DashboardRenderer.getGenderAgeChartOption
                          ? window.DashboardRenderer.getGenderAgeChartOption(chartData.genderAgeData)
                          : {
                              xAxis: [{ data: chartData.genderAgeData.categories }],
                              series: [
                                  { name: '男性', data: chartData.genderAgeData.male },
                                  { name: '女性', data: chartData.genderAgeData.female },
                                  { name: '總計', data: chartData.genderAgeData.total }
                              ]
                          };
                      window.dashboardChartInstance.setOption(genderAgeOption, true);
                  }

                  if (window.DashboardRenderer) window.DashboardRenderer.updateHistologyChart(chartData.histologyData, chartData.histologyNoDataReason);

                  (async () => {
                      // Each selected cancer has its own data and narrative items.
                      // They are still queued together so the preview and Word export
                      // remain one annual-report task and one document.
                      const annualItems = collectAnnualReportItems(usableReports);
                      const queued = await fetch('/api/dashboard/annual-report-job', {
                          method: 'POST', headers: { 'Content-Type': 'application/json' },
                          body: JSON.stringify({
                              items: annualItems,
                              file_id: selectedFileId,
                              _document_label: '年報分析',
                              chart_data: { reports: usableReports },
                              year_title: window.DashboardRenderer?.getSelectedYearTitle() || '',
                              cancer_title: window.DashboardRenderer?.getSelectedCancerTitle() || '',
                              cancer_display_keys: window.dashboardSelectedCancerDisplayKeys || []
                          })
                      }).then(response => response.json());
                      if (!queued.success) throw new Error(queued.error || '無法建立年報工作任務');
                      window.dispatchEvent(new CustomEvent('llm-task-created'));
                      const queryLabel = btnRunQuery.dataset.defaultLabel || btnRunQuery.textContent; delete btnRunQuery.dataset.defaultLabel; btnRunQuery.textContent = '已建立任務'; setTimeout(() => { btnRunQuery.textContent = queryLabel; }, 2500);
                      document.querySelectorAll('.chart-pane').forEach(pane => pane.classList.add('d-none'));
                      chartTabsArea?.classList.add('d-none');
                      return;
                  })();
              } else {
                  if (window.utils && window.utils.hideLoading) window.utils.hideLoading();
                  btnRunQuery.textContent = btnRunQuery.dataset.defaultLabel || btnRunQuery.textContent; delete btnRunQuery.dataset.defaultLabel; utils.alert('資料分析失敗: ' + data.error, 'error');
              }
          })
          .catch(err => {
              if (window.utils && window.utils.hideLoading) {
                  window.utils.hideLoading();
              } else if (window.dashboardChartInstance) {
                  window.dashboardChartInstance.hideLoading();
              }
              btnRunQuery.textContent = btnRunQuery.dataset.defaultLabel || btnRunQuery.textContent; delete btnRunQuery.dataset.defaultLabel; utils.alert('發生系統錯誤，請稍後再試。', 'error');
          });
      });
  }

  /* ── 檔案上傳邏輯 ── */
  const form = document.getElementById('dashUploadForm');
  const fileInput = document.getElementById('dashFileInput');
  const inputFormatChips = document.querySelectorAll('#dashboardInputScheme .naming-chip');
  const inputFieldList = document.getElementById('dashboardInputFieldList');
  const selectAllExtraFieldsBtn = document.getElementById('btnSelectAllDashboardExtras');
  const clearAllExtraFieldsBtn = document.getElementById('btnClearAllDashboardExtras');
  const previewInputBtn = document.getElementById('btnPreviewDashboardInput');
  const inputSettings = document.getElementById('dashboardInputSettings');
  const uploadButton = document.getElementById('btnDashUpload');
  const dashboardFormatOptions = document.getElementById('dashboardFormatOptions');
  const dashboardTxtOptions = document.getElementById('dashboardTxtOptions');
  const dashboardFormatSelect = document.getElementById('dashboardFormatSelect');
  const dashboardTxtHasHeader = document.getElementById('dashboardTxtHasHeader');
  let dashboardInputPreview = null;
  let dashboardInputPreviewLoading = false;
  let dashboardInputPreviewRequestId = 0;
  const escapeDashboardInputHtml = value => String(value ?? '').replace(/[&<>"']/g, char => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#039;'
  })[char]);

  const dashboardExtraFieldCheckboxes = () => Array.from(
      inputFieldList?.querySelectorAll('.dashboard-extra-field-checkbox') || []
  );

  const isDashboardTxtUpload = () => {
      const selectedFile = fileInput?.files?.[0];
      return Boolean(selectedFile && selectedFile.name.toLowerCase().endsWith('.txt'));
  };

  const dashboardFormatReady = () => Boolean(dashboardFormatSelect?.value);

  const setDashboardExtraFieldsChecked = checked => {
      dashboardExtraFieldCheckboxes().forEach(checkbox => {
          checkbox.checked = checked;
          checkbox.closest('.field-chip')?.classList.toggle('selected', checked);
      });
      syncDashboardExtraFieldControls();
  };

  const syncDashboardExtraFieldControls = () => {
      const checkboxes = dashboardExtraFieldCheckboxes();
      const selectedCount = checkboxes.filter(checkbox => checkbox.checked).length;
      const hasUnmatchedFields = checkboxes.length > 0;
      if (selectAllExtraFieldsBtn) selectAllExtraFieldsBtn.disabled = !hasUnmatchedFields || selectedCount === checkboxes.length;
      if (clearAllExtraFieldsBtn) clearAllExtraFieldsBtn.disabled = !hasUnmatchedFields || selectedCount === 0;
  };

  const syncDashboardInputFormat = () => {
      const hasSelectedFile = Boolean(fileInput?.files?.length);
      const isTxtUpload = isDashboardTxtUpload();
      const settingsReady = hasSelectedFile && dashboardFormatReady();
      dashboardFormatOptions?.classList.toggle('d-none', !hasSelectedFile);
      dashboardTxtOptions?.classList.toggle('d-none', !isTxtUpload);
      if (dashboardFormatSelect) dashboardFormatSelect.disabled = !hasSelectedFile;
      if (dashboardTxtHasHeader) dashboardTxtHasHeader.disabled = !isTxtUpload;
      inputFormatChips.forEach(chip => {
          const input = chip.querySelector('input[type="radio"]');
          if (input) input.disabled = !settingsReady;
          chip.classList.toggle('selected', Boolean(input?.checked));
      });
      const hasSelectedScheme = Boolean(document.querySelector('input[name="dashboardInputScheme"]:checked'));
      const previewReady = Boolean(dashboardInputPreview) && !dashboardInputPreviewLoading;
      if (previewInputBtn) previewInputBtn.disabled = !(hasSelectedFile && hasSelectedScheme && dashboardFormatReady() && previewReady);
      if (uploadButton) uploadButton.disabled = !(hasSelectedFile && hasSelectedScheme && dashboardFormatReady() && previewReady);
      syncDashboardExtraFieldControls();
      inputSettings?.classList.toggle('is-disabled', !settingsReady);
      inputSettings?.classList.toggle('d-none', !settingsReady);
      inputSettings?.setAttribute('aria-disabled', String(!settingsReady));
  };

  const loadDashboardInputPreview = async () => {
      const selectedFile = fileInput?.files?.[0];
      const inputScheme = document.querySelector('input[name="dashboardInputScheme"]:checked')?.value;
      if (!selectedFile || !inputScheme) return;

      if (!dashboardFormatReady()) {
          if (inputFieldList) {
              inputFieldList.innerHTML = '<span class="field-chip disabled"><i class="bi bi-info-circle"></i> 請先選擇申報欄位格式</span>';
          }
          syncDashboardInputFormat();
          return;
      }

      dashboardInputPreview = null;
      dashboardInputPreviewLoading = true;
      const requestId = ++dashboardInputPreviewRequestId;
      if (inputFieldList) {
          inputFieldList.innerHTML = '<span class="field-chip disabled"><span class="spinner-border spinner-border-sm me-1"></span> 正在辨識欄位…</span>';
      }
      syncDashboardInputFormat();

      const previewData = new FormData();
      previewData.set('file', selectedFile);
      previewData.set('input_scheme', inputScheme);
      previewData.set('format_id', dashboardFormatSelect?.value || '');
      previewData.set('txt_has_header', dashboardTxtHasHeader?.checked ? 'true' : 'false');
      try {
          const response = await fetch('/dashboard/input-preview', { method: 'POST', body: previewData });
          const data = await response.json();
          if (requestId !== dashboardInputPreviewRequestId) return;
          if (!response.ok || !data.ok) throw new Error(data.error || '欄位辨識失敗');
          dashboardInputPreview = data;
          if (inputFieldList) {
              const unmatched = data.columns.filter(column => !column.matched);
              const summary = `<span class="field-chip disabled"><i class="bi bi-check-circle text-success"></i> 已匹配 ${data.matched_count}／${data.total_count} 個欄位</span>`;
              const unmatchedChips = unmatched.length
                ? unmatched.map(column => `<label class="field-chip selected"><input type="checkbox" class="dashboard-extra-field-checkbox" value="${escapeDashboardInputHtml(column.original)}" checked><span>${escapeDashboardInputHtml(column.original)}</span></label>`).join('')
                : '<span class="field-chip disabled"><i class="bi bi-check2 text-success"></i> 無未匹配欄位</span>';
              inputFieldList.innerHTML = summary + unmatchedChips;
              inputFieldList.querySelectorAll('.dashboard-extra-field-checkbox').forEach(checkbox => {
                  checkbox.addEventListener('change', () => {
                      checkbox.closest('.field-chip')?.classList.toggle('selected', checkbox.checked);
                      syncDashboardExtraFieldControls();
                  });
              });
          }
      } catch (error) {
          if (requestId !== dashboardInputPreviewRequestId) return;
          if (inputFieldList) {
              inputFieldList.innerHTML = `<span class="field-chip disabled text-danger"><i class="bi bi-x-circle"></i> ${escapeDashboardInputHtml(error.message || '欄位辨識失敗')}</span>`;
          }
      } finally {
          if (requestId !== dashboardInputPreviewRequestId) return;
          dashboardInputPreviewLoading = false;
          syncDashboardInputFormat();
      }
  };

  inputFormatChips.forEach(chip => {
      chip.querySelector('input[type="radio"]')?.addEventListener('change', () => {
          dashboardInputPreview = null;
          syncDashboardInputFormat();
          loadDashboardInputPreview();
      });
  });
  dashboardFormatSelect?.addEventListener('change', () => {
      dashboardInputPreview = null;
      syncDashboardInputFormat();
      if (dashboardFormatReady()) {
          inputSettings?.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
      loadDashboardInputPreview();
  });
  dashboardTxtHasHeader?.addEventListener('change', () => {
      dashboardInputPreview = null;
      syncDashboardInputFormat();
      loadDashboardInputPreview();
  });
  selectAllExtraFieldsBtn?.addEventListener('click', () => setDashboardExtraFieldsChecked(true));
  clearAllExtraFieldsBtn?.addEventListener('click', () => setDashboardExtraFieldsChecked(false));
  syncDashboardInputFormat();

  fileInput?.addEventListener('change', () => {
      const selectedFile = fileInput.files?.[0];
      dashboardInputPreviewRequestId += 1;
      dashboardInputPreview = null;
      dashboardInputPreviewLoading = false;
      inputFormatChips.forEach(chip => {
          const input = chip.querySelector('input[type="radio"]');
          if (input) input.checked = false;
      });
      if (selectedFile) {
          const defaultChineseScheme = document.querySelector('input[name="dashboardInputScheme"][value="field_name_zh"]');
          if (defaultChineseScheme) defaultChineseScheme.checked = true;
      }
      if (inputFieldList) {
        inputFieldList.innerHTML = selectedFile
            ? `<span class="field-chip disabled"><i class="bi bi-file-earmark-excel"></i> 已選擇 ${escapeDashboardInputHtml(selectedFile.name)}，請選擇欄位命名來源</span>`
            : '<span class="field-chip disabled"><i class="bi bi-asterisk"></i> 請先選擇檔案</span>';
      }
      syncDashboardInputFormat();
      if (selectedFile && dashboardFormatReady()) {
          inputSettings?.scrollIntoView({ behavior: 'smooth', block: 'start' });
          loadDashboardInputPreview();
      }
  });

  previewInputBtn?.addEventListener('click', () => {
      const selectedScheme = document.querySelector('input[name="dashboardInputScheme"]:checked');
      if (!selectedScheme) {
          Swal.fire({ icon: 'warning', title: '請先選擇欄位命名格式', confirmButtonColor: '#2563eb' });
          return;
      }
      const selectedFile = fileInput?.files?.[0];
      if (!selectedFile) {
          Swal.fire({ icon: 'warning', title: '請先選擇檔案', confirmButtonColor: '#2563eb' })
            .then(() => fileInput?.click());
          return;
      }
      if (!dashboardFormatReady()) {
          Swal.fire({ icon: 'warning', title: '請先選擇申報欄位格式', confirmButtonColor: '#2563eb' });
          return;
      }
      const selectedLabel = document.querySelector('input[name="dashboardInputScheme"]:checked')
        ?.closest('.naming-chip')?.querySelector('.nc-title')?.textContent?.trim() || '';
      const selectedFormatLabel = dashboardFormatSelect?.selectedOptions?.[0]?.textContent?.trim() || '';
      if (!dashboardInputPreview) {
          Swal.fire({ icon: 'warning', title: '欄位尚未完成辨識', confirmButtonColor: '#2563eb' });
          return;
      }
      const selectedExtraFields = new Set(Array.from(document.querySelectorAll('.dashboard-extra-field-checkbox:checked')).map(input => input.value));
      const previewRows = dashboardInputPreview.columns.map(column => `
          <tr>
            <td class="text-start">${escapeDashboardInputHtml(column.original)}</td>
            <td class="text-center">→</td>
            <td class="text-start">${escapeDashboardInputHtml(column.normalized)}</td>
            <td class="text-center">${column.matched ? '<span class="text-success">已匹配</span>' : selectedExtraFields.has(column.original) ? '<span class="text-warning">保留原名</span>' : '<span class="text-secondary">不匯入</span>'}</td>
          </tr>`).join('');
      Swal.fire({
          title: '輸入檔案預覽',
          width: 900,
          html: `<div class="text-start mb-3"><strong>檔案：</strong>${escapeDashboardInputHtml(selectedFile.name)}<span class="mx-2">｜</span><strong>申報格式：</strong>${escapeDashboardInputHtml(selectedFormatLabel)}<span class="mx-2">｜</span><strong>欄位體系：</strong>${escapeDashboardInputHtml(selectedLabel)}</div><div class="table-responsive" style="max-height:420px"><table class="table table-sm table-bordered align-middle mb-0"><thead class="table-light sticky-top"><tr><th>原始欄位</th><th style="width:45px"></th><th>轉換後欄位</th><th style="width:90px">狀態</th></tr></thead><tbody>${previewRows}</tbody></table></div>`,
          confirmButtonColor: '#2563eb'
      });
  });

  if (form && fileInput) {
      form.addEventListener('submit', function(e) {
          e.preventDefault();
          const inputScheme = document.querySelector('input[name="dashboardInputScheme"]:checked')?.value;
          if (!inputScheme) {
            Swal.fire({ icon: 'warning', title: '請先選擇欄位命名格式', allowOutsideClick: false, confirmButtonColor: '#2563eb' });
            return;
          }
          if (!fileInput.files.length) {
            Swal.fire({ icon: 'warning', title: '請先選擇檔案', allowOutsideClick: false, confirmButtonColor: '#2563eb' });
            return;
          }
          
          const ext = fileInput.files[0].name.split('.').pop().toLowerCase();
          if (!['txt', 'csv', 'xls', 'xlsx'].includes(ext)) {
            Swal.fire({ icon: 'error', title: '格式錯誤', text: '僅接受 .txt、.csv、.xls 或 .xlsx 檔案', allowOutsideClick: false, confirmButtonColor: '#2563eb' });
            return;
          }
          if (!dashboardFormatSelect?.value) {
            Swal.fire({ icon: 'warning', title: '請先選擇申報欄位格式', allowOutsideClick: false, confirmButtonColor: '#2563eb' });
            return;
          }
          if (!dashboardInputPreview) {
            Swal.fire({ icon: 'warning', title: '請等待欄位辨識完成', allowOutsideClick: false, confirmButtonColor: '#2563eb' });
            return;
          }

          const btn = document.getElementById('btnDashUpload');
          btn.disabled = true;
          btn.innerHTML = '<span class="spinner-border spinner-border-sm me-1"></span> 匯入中…';
          
          const uploadData = new FormData(form);
          uploadData.set('input_scheme', inputScheme);
          uploadData.set('format_id', dashboardFormatSelect?.value || '');
          uploadData.set('txt_has_header', dashboardTxtHasHeader?.checked ? 'true' : 'false');
          uploadData.set('extra_fields', JSON.stringify(Array.from(document.querySelectorAll('.dashboard-extra-field-checkbox:checked')).map(input => input.value)));
          fetch('/dashboard/upload', { method: 'POST', body: uploadData })
            .then(async response => {
              const contentType = response.headers.get('content-type') || '';
              const body = contentType.includes('application/json') ? await response.json() : null;
              if (!response.ok || !body) {
                const error = new Error(`HTTP ${response.status}`);
                error.status = response.status;
                throw error;
              }
              return body;
            })
            .then(data => {
              if (data.ok) {
                Swal.fire({ icon: 'success', title: '匯入成功', text: `${data.filename} 已匯入`, allowOutsideClick: false, confirmButtonColor: '#2563eb' })
                  .then(() => location.reload());
              } else {
                Swal.fire({ icon: 'error', title: '匯入失敗', text: data.error || '未知錯誤', allowOutsideClick: false, confirmButtonColor: '#2563eb' });
              }
            })
            .catch(error => {
              const uncertain = error.status === 502 || error.status === 504 || error instanceof TypeError;
              Swal.fire({
                icon: 'error',
                title: uncertain ? '匯入結果未確認' : '匯入失敗',
                text: uncertain
                  ? '伺服器未能回傳結果。請先重新整理檔案清單確認，不要立即重複匯入；重新送出相同檔案時系統會保留同一筆紀錄。'
                  : `匯入失敗：${error.message || '未知錯誤'}`,
                allowOutsideClick: false,
                confirmButtonColor: '#2563eb'
              });
            })
            .finally(() => {
              btn.disabled = false;
              btn.innerHTML = '<i class="bi bi-upload"></i> 確認匯入';
              syncDashboardInputFormat();
            });
      });
  }

  /* ── 檔案勾選與刪除邏輯 ── */
  const dashboardFileListCard = document.querySelector('.file-list-card');
  const batchDeleteButton = document.getElementById('btnBatchDeleteDashboardFiles');
  const dashboardFileCheckboxes = () => Array.from(document.querySelectorAll('.dashboard-file-select'));
  const syncDashboardFileBulkActions = () => {
      const checkboxes = dashboardFileCheckboxes();
      const checkedCount = checkboxes.filter((checkbox) => checkbox.checked).length;
      const selectAll = document.getElementById('dashboardSelectAllFiles');
      if (selectAll) {
          selectAll.checked = checkboxes.length > 0 && checkedCount === checkboxes.length;
          selectAll.indeterminate = checkedCount > 0 && checkedCount < checkboxes.length;
      }
      if (batchDeleteButton) {
          const isDeleteMode = dashboardFileListCard?.classList.contains('is-delete-mode');
          batchDeleteButton.disabled = isDeleteMode ? checkedCount === 0 : checkboxes.length === 0;
          batchDeleteButton.textContent = isDeleteMode
              ? (checkedCount ? `刪除 ${checkedCount} 個` : '刪除已勾選')
              : '刪除';
      }
  };
  const setDashboardFileDeleteMode = (enabled) => {
      dashboardFileListCard?.classList.toggle('is-delete-mode', enabled);
      if (!enabled) dashboardFileCheckboxes().forEach((checkbox) => { checkbox.checked = false; });
      const hint = document.getElementById('dashboardFileListHint');
      if (hint) hint.textContent = enabled ? '勾選檔案後，再按右上角刪除' : '點選檔案列，設為分析來源';
      syncDashboardFileBulkActions();
  };

  document.getElementById('btnCancelDashboardFileDelete')?.addEventListener('click', () => setDashboardFileDeleteMode(false));
  document.getElementById('dashboardSelectAllFiles')?.addEventListener('change', (event) => {
      dashboardFileCheckboxes().forEach((checkbox) => { checkbox.checked = event.target.checked; });
      syncDashboardFileBulkActions();
  });
  document.addEventListener('change', (event) => {
      if (event.target.matches('.dashboard-file-select')) syncDashboardFileBulkActions();
  });
  batchDeleteButton?.addEventListener('click', async () => {
      if (!dashboardFileListCard?.classList.contains('is-delete-mode')) {
          setDashboardFileDeleteMode(true);
          return;
      }
      const fileIds = dashboardFileCheckboxes().filter((checkbox) => checkbox.checked).map((checkbox) => checkbox.value);
      if (!fileIds.length) return;
      batchDeleteButton.disabled = true;
      try {
          const response = await fetch('/dashboard/delete-batch', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ file_ids: fileIds })
          });
          const data = await response.json();
          if (data.deleted) {
              const title = data.ok ? '已刪除' : '部分檔案未刪除';
              const text = data.ok ? `已刪除 ${data.deleted} 個檔案。` : data.error || '部分檔案無法刪除。';
              await Swal.fire({ icon: data.ok ? 'success' : 'warning', title, text, confirmButtonColor: '#2563eb' });
              location.reload();
          } else {
              await Swal.fire({ icon: 'error', title: '刪除失敗', text: data.error || '未知錯誤', confirmButtonColor: '#2563eb' });
              syncDashboardFileBulkActions();
          }
      } catch {
          await Swal.fire({ icon: 'error', title: '刪除失敗', text: '無法連線至伺服器，請稍後再試。', confirmButtonColor: '#2563eb' });
          syncDashboardFileBulkActions();
      }
  });
  syncDashboardFileBulkActions();

}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', initDashboardControl);
} else {
  initDashboardControl();
}
