(function () {
  "use strict";
  const $ = (s, r) => (r || document).querySelector(s);
  const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));

  const idleMeta = $('meta[name="idle-timeout-seconds"]');
  if (idleMeta && $("#profile-toggle")) {
    const idleLimit = Number(idleMeta.content) * 1000;
    const csrf = $('meta[name="csrf-token"]')?.content || "";
    let idleTimer;
    let lastInput = Date.now();
    let lastActivityPing = 0;
    const pingActivity = () => {
      const now = Date.now();
      if (now - lastActivityPing < 60000) return;
      lastActivityPing = now;
      fetch("/auth/activity", {
        method: "POST",
        credentials: "same-origin",
        keepalive: true,
        headers: { "X-CSRFToken": csrf }
      }).catch(() => {});
    };
    const signOutForInactivity = () => {
      const form = document.createElement("form");
      form.method = "post";
      form.action = "/auth/logout";
      const fields = { csrf_token: csrf, reason: "idle" };
      Object.entries(fields).forEach(([name, value]) => {
        const input = document.createElement("input");
        input.type = "hidden";
        input.name = name;
        input.value = value;
        form.append(input);
      });
      document.body.append(form);
      form.submit();
    };
    const scheduleIdleSignOut = () => {
      clearTimeout(idleTimer);
      const remaining = idleLimit - (Date.now() - lastInput);
      if (remaining <= 0) signOutForInactivity();
      else idleTimer = window.setTimeout(signOutForInactivity, remaining);
    };
    const noteUserActivity = () => {
      lastInput = Date.now();
      scheduleIdleSignOut();
      pingActivity();
    };
    ["pointerdown", "keydown", "touchstart", "wheel", "mousemove"].forEach(eventName => {
      document.addEventListener(eventName, noteUserActivity, { passive: true });
    });
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) scheduleIdleSignOut();
    });
    scheduleIdleSignOut();
  }

  if (window.DataTable) {
    const dtIcons = {
      share: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><path d="M8.59 13.51l6.83 3.98M15.41 6.51l-6.82 3.98"/></svg>',
      refresh: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21 12a9 9 0 1 1-2.64-6.36"/><path d="M21 3v6h-6"/></svg>',
      columns: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/></svg>',
      search: '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>'
    };
    $$('table[data-datatable]').forEach(table => {
      const emptyRow = table.tBodies[0] && table.tBodies[0].querySelector('tr td[colspan]');
      if (emptyRow) return;
      const title = table.dataset.exportTitle || document.title.replace(/\s*[|·].*$/, '').trim();
      const exportOptions = {
        columns: ':not(.no-export)',
        modifier: { search: 'applied', order: 'applied' },
        escapeExcelFormula: true
      };
      const exportButtons = [
        { extend: 'csvHtml5', title, exportOptions },
        { extend: 'excelHtml5', title, exportOptions },
        {
          extend: 'pdfHtml5', title, exportOptions,
          orientation: 'landscape', pageSize: 'A4',
          customize: doc => {
            doc.pageMargins = [24, 28, 24, 28];
            doc.styles.tableHeader.fontSize = 8;
            doc.defaultStyle.fontSize = 7;
          }
        }
      ];
      const dataTable = new window.DataTable(table, {
        pageLength: 10,
        lengthMenu: [[10, 25, 50, 100, -1], [10, 25, 50, 100, 'All']],
        pagingType: 'simple_numbers',
        order: [],
        ordering: table.dataset.datatableOrdering !== 'false',
        autoWidth: false,
        scrollX: true,
        columnDefs: [{ targets: '.no-export', searchable: false, orderable: false }],
        layout: {
          topStart: [
            'pageLength',
            { buttons: [
              { extend: 'collection', text: 'Export', className: 'dt-btn-export', titleAttr: 'Export table', buttons: exportButtons },
              {
                text: `${dtIcons.share}<span>Share</span>`, className: 'dt-btn-share', titleAttr: 'Share or copy this page',
                action: (_e, _dt, node) => {
                  const shareData = { title, url: window.location.href };
                  const markCopied = () => {
                    const label = node && node[0] && node[0].querySelector('span > span');
                    if (!label) return;
                    clearTimeout(node[0]._copyTimer);
                    label.textContent = 'Copied';
                    node[0]._copyTimer = setTimeout(() => { label.textContent = 'Share'; }, 1800);
                  };
                  if (navigator.share) {
                    navigator.share(shareData).catch(error => {
                      if (error.name !== 'AbortError') console.info('Page sharing was unavailable.');
                    });
                  } else if (navigator.clipboard && window.isSecureContext) {
                    navigator.clipboard.writeText(shareData.url).then(() => {
                      markCopied();
                      if (window.showToast) window.showToast('Page link copied to clipboard', 'success', 2600);
                    }).catch(() => {});
                  }
                }
              },
              {
                text: dtIcons.refresh, className: 'dt-btn-icon', attr: { 'aria-label': 'Refresh table' }, titleAttr: 'Refresh table',
                action: () => window.location.reload()
              },
              { extend: 'colvis', text: dtIcons.columns, className: 'dt-btn-icon dt-btn-colvis', attr: { 'aria-label': 'Toggle columns' }, titleAttr: 'Columns' }
            ] }
          ],
          topEnd: 'search',
          bottomStart: 'info',
          bottomEnd: 'paging'
        },
        language: {
          lengthMenu: '_MENU_',
          search: '',
          searchPlaceholder: 'Search...',
          paginate: { previous: 'Previous', next: 'Next' },
          emptyTable: 'No records to display',
          zeroRecords: 'No matching records found'
        }
      });
      const dtContainer = table.closest('.dt-container');
      const searchWrap = dtContainer && dtContainer.querySelector('.dt-search');
      if (searchWrap && !searchWrap.querySelector('.dt-search-group')) {
        const searchInput = searchWrap.querySelector('input');
        if (searchInput) {
          searchInput.setAttribute('aria-label', 'Search table');
          if (!searchInput.getAttribute('placeholder')) searchInput.setAttribute('placeholder', 'Search...');
          const group = document.createElement('div');
          group.className = 'dt-search-group';
          const iconBox = document.createElement('span');
          iconBox.className = 'dt-search-icon';
          iconBox.setAttribute('aria-hidden', 'true');
          iconBox.innerHTML = dtIcons.search;
          group.append(iconBox, searchInput);
          searchWrap.replaceChildren(group);
        }
      }
      const updatePageJump = () => {
        const info = dataTable.page.info();
        const footer = table.closest('.dt-container')
          ?.querySelector('.dt-layout-row:last-child .dt-layout-cell.dt-layout-end');
        const paging = footer && footer.querySelector('.dt-paging');
        if (!footer || !paging) return;
        let label = footer.querySelector('.dt-page-jump');
        if (info.pages <= 1) {
          if (label) label.remove();
          return;
        }
        if (!label) {
          label = document.createElement('label');
          label.className = 'dt-page-jump';
          label.append(document.createTextNode('Page '));
          const select = document.createElement('select');
          select.className = 'dt-page-jump-select';
          select.setAttribute('aria-label', 'Jump to page');
          select.addEventListener('change', () => {
            dataTable.page(Number(select.value) - 1).draw('page');
          });
          label.append(select);
          paging.after(label);
        }
        const select = label.querySelector('select');
        const currentPage = info.page + 1;
        if (select.options.length !== info.pages) {
          select.replaceChildren(...Array.from({ length: info.pages }, (_, index) => {
            const option = document.createElement('option');
            option.value = String(index + 1);
            option.textContent = String(index + 1);
            return option;
          }));
        }
        select.value = String(currentPage);
      };
      dataTable.on('draw', updatePageJump);
      updatePageJump();
    });
  }

  const uploadType = $("#document-type"), uploadLpo = $("#lpo"), uploadFiles = $("#files");
  if (uploadType && uploadLpo && uploadFiles) {
    const updateUploadFields = () => {
      const estimate = uploadType.value === "Estimate";
      const structured = estimate || uploadType.value === "Invoice" || uploadType.value === "Delivery note";
      uploadLpo.required = !estimate;
      const marker = $("#lpo-required"), lpoHint = $("#lpo-hint"), fileHint = $("#file-hint");
      if (marker) marker.hidden = estimate;
      if (lpoHint) lpoHint.textContent = estimate
        ? "Link an LPO if this estimate relates to one."
        : "Invoices and delivery notes must be linked to an LPO.";
      uploadFiles.accept = structured ? ".pdf,application/pdf" : uploadFiles.dataset.allowedAccept;
      if (fileHint) fileHint.textContent = structured
        ? "PDF required and the original is kept. Text PDFs can be extracted; scanned PDFs need OCR before extraction."
        : "Allowed file types: " + uploadFiles.dataset.allowedAccept.replaceAll(".", "").replaceAll(",", ", ") + ". Up to " + uploadFiles.dataset.maxFiles + " files per upload.";
    };
    uploadType.addEventListener("change", updateUploadFields);
    updateUploadFields();
  }

  const printButton = $("#print-report");
  if (printButton) printButton.addEventListener("click", () => window.print());

  const themePreferenceKey = "vendor-portal-theme";
  const themeButtons = $$("[data-theme-choice]");
  const getThemePreference = () => {
    try {
      const preference = window.localStorage.getItem(themePreferenceKey);
      return preference === "light" || preference === "dark" ? preference : null;
    } catch (e) {
      return null;
    }
  };
  const applyTheme = (theme, savePreference) => {
    document.documentElement.dataset.theme = theme;
    themeButtons.forEach(button => {
      const selected = button.dataset.themeChoice === theme;
      button.setAttribute("aria-pressed", String(selected));
    });
    if (savePreference) {
      try { window.localStorage.setItem(themePreferenceKey, theme); }
      catch (e) { /* the current page still follows the selected theme */ }
    }
  };
  applyTheme(document.documentElement.dataset.theme || "light", false);
  themeButtons.forEach(button => button.addEventListener("click", () => applyTheme(button.dataset.themeChoice, true)));
  if (window.matchMedia) {
    const systemTheme = window.matchMedia("(prefers-color-scheme: dark)");
    const followSystemTheme = event => {
      if (!getThemePreference()) applyTheme(event.matches ? "dark" : "light", false);
    };
    if (systemTheme.addEventListener) systemTheme.addEventListener("change", followSystemTheme);
    else systemTheme.addListener(followSystemTheme);
  }
  window.addEventListener("storage", event => {
    if (event.key !== themePreferenceKey) return;
    const preference = event.newValue === "dark" || event.newValue === "light" ? event.newValue : null;
    applyTheme(preference || (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"), false);
  });

  const passwordToggle = $("#toggle-password");
  if (passwordToggle) passwordToggle.addEventListener("click", () => {
    const password = $("#password");
    const show = password.type === "password";
    password.type = show ? "text" : "password";
    passwordToggle.dataset.visible = String(show);
    passwordToggle.setAttribute("aria-label", show ? "Hide password" : "Show password");
    passwordToggle.setAttribute("aria-pressed", String(show));
  });

  const appShell = $(".app-shell"), sidebarToggle = $("#sidebar-toggle"), sidebarScrim = $("#sidebar-scrim");
  const mobileNavQuery = window.matchMedia("(max-width: 800px)");
  const sidebarPreferenceKey = "vendor-portal-sidebar-collapsed";
  const getSidebarPreference = () => {
    try { return window.localStorage.getItem(sidebarPreferenceKey) === "true"; }
    catch (e) { return false; }
  };
  const saveSidebarPreference = collapsed => {
    try { window.localStorage.setItem(sidebarPreferenceKey, String(collapsed)); }
    catch (e) { /* storage may be unavailable */ }
  };
  const syncSidebarControl = () => {
    if (!appShell || !sidebarToggle) return;
    const mobile = mobileNavQuery.matches;
    const expanded = mobile
      ? appShell.classList.contains("sidebar-open")
      : !appShell.classList.contains("sidebar-collapsed");
    sidebarToggle.setAttribute("aria-expanded", String(expanded));
    sidebarToggle.setAttribute("aria-label", mobile
      ? (expanded ? "Close navigation menu" : "Open navigation menu")
      : (expanded ? "Collapse navigation sidebar" : "Expand navigation sidebar"));
  };
  const setMobileSidebarOpen = open => {
    if (!appShell) return;
    appShell.classList.toggle("sidebar-open", open);
    syncSidebarControl();
  };
  if (sidebarToggle) sidebarToggle.addEventListener("click", () => {
    if (mobileNavQuery.matches) {
      setMobileSidebarOpen(!appShell.classList.contains("sidebar-open"));
    } else {
      appShell.classList.toggle("sidebar-collapsed");
      saveSidebarPreference(appShell.classList.contains("sidebar-collapsed"));
      syncSidebarControl();
    }
  });
  if (sidebarScrim) sidebarScrim.addEventListener("click", () => setMobileSidebarOpen(false));
  if (appShell) {
    $("#app-sidebar").querySelectorAll("a").forEach(link => link.addEventListener("click", () => setMobileSidebarOpen(false)));
    document.addEventListener("keydown", event => {
      if (event.key === "Escape") setMobileSidebarOpen(false);
    });
    const onNavLayoutChange = () => {
      appShell.classList.remove("sidebar-open");
      appShell.classList.remove("sidebar-collapsed");
      if (!mobileNavQuery.matches && getSidebarPreference()) appShell.classList.add("sidebar-collapsed");
      syncSidebarControl();
    };
    if (mobileNavQuery.addEventListener) mobileNavQuery.addEventListener("change", onNavLayoutChange);
    else mobileNavQuery.addListener(onNavLayoutChange);
    if (!mobileNavQuery.matches && getSidebarPreference()) appShell.classList.add("sidebar-collapsed");
    syncSidebarControl();
  }

  const profileToggle = $("#profile-toggle"), profileDropdown = $("#profile-dropdown");
  if (profileToggle && profileDropdown) {
    const setProfileMenuOpen = open => {
      profileDropdown.hidden = !open;
      profileToggle.setAttribute("aria-expanded", String(open));
      profileToggle.setAttribute("aria-label", open ? "Close profile menu" : "Open profile menu");
      profileToggle.closest(".profile-menu").classList.toggle("open", open);
    };
    profileToggle.addEventListener("click", event => {
      event.stopPropagation();
      setProfileMenuOpen(profileDropdown.hidden);
    });
    document.addEventListener("click", event => {
      if (!event.target.closest(".profile-menu")) setProfileMenuOpen(false);
    });
    document.addEventListener("keydown", event => {
      if (event.key === "Escape") setProfileMenuOpen(false);
    });
  }

  const notificationToggle = $("#notification-toggle");
  const notificationDropdown = $("#notification-dropdown");
  const notificationList = $("#notification-list");
  const notificationCount = $("#notification-count");
  const notificationMarkAll = $("#notification-mark-all");
  if (notificationToggle && notificationDropdown && notificationList && notificationCount) {
    const csrfToken = $("meta[name='csrf-token']")?.content || "";
    const setNotificationsOpen = open => {
      notificationDropdown.hidden = !open;
      notificationToggle.setAttribute("aria-expanded", String(open));
      if (open) refreshNotifications();
    };
    const renderNotifications = data => {
      const unread = Number(data.unread_count) || 0;
      notificationCount.hidden = unread < 1;
      notificationCount.textContent = unread > 99 ? "99+" : String(unread);
      notificationToggle.setAttribute("aria-label", unread ? `Notifications, ${unread} unread` : "Notifications");
      notificationList.replaceChildren();
      if (!data.items || !data.items.length) {
        const empty = document.createElement("p");
        empty.className = "notification-empty";
        empty.textContent = "You’re all caught up.";
        notificationList.append(empty);
        return;
      }
      data.items.forEach(item => {
        const link = document.createElement("a");
        link.className = "notification-item" + (item.unread ? " is-unread" : "");
        link.href = item.url || "#";
        link.dataset.notificationId = String(item.id);
        const title = document.createElement("strong");
        title.className = "notification-item-title";
        title.textContent = item.title || "Portal update";
        const message = document.createElement("span");
        message.className = "notification-item-message";
        message.textContent = item.message || "There is an update in your vendor portal.";
        const time = document.createElement("time");
        time.className = "notification-item-time";
        time.dateTime = item.created_at || "";
        const date = item.created_at ? new Date(item.created_at) : null;
        time.textContent = date && !Number.isNaN(date.getTime())
          ? new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(date)
          : "";
        link.append(title, message, time);
        notificationList.append(link);
      });
    };
    const refreshNotifications = async () => {
      try {
        const response = await fetch(notificationToggle.dataset.listUrl, {
          headers: { Accept: "application/json" },
          credentials: "same-origin"
        });
        if (!response.ok) throw new Error("Notification request failed");
        renderNotifications(await response.json());
      } catch (e) {
        notificationList.replaceChildren();
        const error = document.createElement("p");
        error.className = "notification-empty";
        error.textContent = "Notifications are temporarily unavailable.";
        notificationList.append(error);
      }
    };
    const markNotificationRead = async id => {
      const readUrl = notificationToggle.dataset.readTemplate.replace(/\/0\/read$/, `/${id}/read`);
      await fetch(readUrl, {
        method: "POST",
        credentials: "same-origin",
        headers: { "X-CSRFToken": csrfToken, Accept: "application/json" }
      });
    };
    notificationToggle.addEventListener("click", event => {
      event.stopPropagation();
      setNotificationsOpen(notificationDropdown.hidden);
    });
    notificationList.addEventListener("click", async event => {
      const link = event.target.closest("a[data-notification-id]");
      if (!link) return;
      event.preventDefault();
      const target = link.href;
      try { await markNotificationRead(link.dataset.notificationId); }
      catch (e) { /* Continue to the requested page if marking read fails. */ }
      window.location.assign(target);
    });
    if (notificationMarkAll) notificationMarkAll.addEventListener("click", async () => {
      await fetch(notificationToggle.dataset.readAllUrl, {
        method: "POST",
        credentials: "same-origin",
        headers: { "X-CSRFToken": csrfToken, Accept: "application/json" }
      });
      refreshNotifications();
    });
    document.addEventListener("click", event => {
      if (!event.target.closest(".notification-menu")) setNotificationsOpen(false);
    });
    document.addEventListener("keydown", event => {
      if (event.key === "Escape") setNotificationsOpen(false);
    });
    refreshNotifications();
    window.setInterval(refreshNotifications, 30000);
    window.addEventListener("focus", refreshNotifications);
  }

  const fullscreenToggle = $("#fullscreen-toggle");
  if (fullscreenToggle) {
    const syncFullscreenControl = () => {
      const active = Boolean(document.fullscreenElement);
      fullscreenToggle.dataset.active = String(active);
      fullscreenToggle.setAttribute("aria-label", active ? "Exit full screen" : "Enter full screen");
      fullscreenToggle.title = active ? "Exit full screen" : "Enter full screen";
    };
    if (document.fullscreenEnabled !== false && document.documentElement.requestFullscreen && document.exitFullscreen) {
      fullscreenToggle.addEventListener("click", async () => {
        try {
          if (document.fullscreenElement) await document.exitFullscreen();
          else await document.documentElement.requestFullscreen();
        } catch (e) {
          syncFullscreenControl();
        }
      });
      document.addEventListener("fullscreenchange", syncFullscreenControl);
      syncFullscreenControl();
    } else {
      fullscreenToggle.disabled = true;
      fullscreenToggle.setAttribute("aria-label", "Full screen is unavailable in this browser");
      fullscreenToggle.title = "Full screen is unavailable in this browser";
    }
  }

  // confirm dialogs: <form data-confirm="..."> or <button data-confirm="...">
  document.addEventListener("submit", e => {
    const msg = e.target.dataset.confirm || (e.submitter && e.submitter.dataset.confirm);
    if (msg && !window.confirm(msg)) e.preventDefault();
  });
  $$("[data-autosubmit]").forEach(el => el.addEventListener("change", () => el.form ? el.form.submit() : $("#" + el.getAttribute("form")).submit()));

  // upload: file list, drag & drop, double-submit guard
  const files = $("#files");
  if (files) {
    const list = $("#file-list"), drop = $("#drop");
    const show = () => (list.innerHTML = Array.from(files.files).map(f => "<li>" + f.name.replace(/[<>&]/g, "") + "</li>").join(""));
    files.addEventListener("change", show);
    ["dragover", "dragenter"].forEach(t => drop.addEventListener(t, e => { e.preventDefault(); drop.classList.add("over"); }));
    ["dragleave", "drop"].forEach(t => drop.addEventListener(t, e => { e.preventDefault(); drop.classList.remove("over"); }));
    drop.addEventListener("drop", e => { files.files = e.dataTransfer.files; show(); });
    $("#upload-form").addEventListener("submit", () => { const b = $("#upload-btn"); b.disabled = true; b.textContent = "Uploading…"; });
  }

  // Inline extraction editor (toggle, add row, remove row)
  const toggleEditor = $("#toggle-extraction-editor"), editorForm = $("#extraction-editor");
  if (toggleEditor && editorForm) {
    toggleEditor.addEventListener("click", () => {
      const opening = editorForm.hidden;
      editorForm.hidden = !opening;
      toggleEditor.setAttribute("aria-expanded", String(opening));
    });
    const rowsBody = $("#extraction-edit-rows"), rowTpl = $("#extraction-row-template"), addBtn = $("#add-extraction-row");
    if (addBtn && rowsBody && rowTpl) {
      addBtn.addEventListener("click", () => {
        rowsBody.append(rowTpl.content.cloneNode(true));
      });
    }
    if (rowsBody) {
      rowsBody.addEventListener("click", event => {
        const removeBtn = event.target.closest("[data-remove-row]");
        if (removeBtn) removeBtn.closest("tr").remove();
      });
    }
  }

  // Table row Actions dropdown (fixed positioning so DataTables scroll containers never clip it)
  const closeActionMenus = (except) => {
    $$(".table-action-dropdown").forEach(menu => {
      if (menu === except) return;
      menu.hidden = true;
      const btn = menu.previousElementSibling;
      if (btn) btn.setAttribute("aria-expanded", "false");
    });
  };
  document.addEventListener("click", event => {
    const toggle = event.target.closest(".table-action-toggle");
    if (toggle) {
      event.stopPropagation();
      const menu = toggle.nextElementSibling;
      if (!menu) return;
      const opening = menu.hidden;
      closeActionMenus(opening ? menu : null);
      if (opening) {
        menu.hidden = false;
        toggle.setAttribute("aria-expanded", "true");
        const rect = toggle.getBoundingClientRect();
        const menuW = menu.offsetWidth || 236;
        const menuH = menu.offsetHeight || 220;
        const left = Math.max(8, Math.min(rect.right - menuW, window.innerWidth - menuW - 8));
        const top = (rect.bottom + 6 + menuH <= window.innerHeight)
          ? rect.bottom + 6
          : Math.max(8, rect.top - menuH - 6);
        menu.style.left = `${left}px`;
        menu.style.top = `${top}px`;
      } else {
        menu.hidden = true;
        toggle.setAttribute("aria-expanded", "false");
      }
      return;
    }
    if (!event.target.closest(".table-action-dropdown")) closeActionMenus();
  });

  const toastIcons = {
    success: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12 4.5 4.5L19 7"/></svg>',
    error: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12"/></svg>',
    warning: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 8v5M12 16.5h.01"/></svg>',
    info: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 16v-4M12 8h.01"/></svg>'
  };
  const getToastContainer = () => {
    let container = $(".swal-toast-container");
    if (!container) {
      container = document.createElement("div");
      container.className = "swal-toast-container";
      container.setAttribute("aria-live", "polite");
      document.body.appendChild(container);
    }
    return container;
  };
  window.showToast = (message, type = "info", duration = 4200) => {
    const kind = toastIcons[type] ? type : "info";
    const container = getToastContainer();
    const toast = document.createElement("div");
    toast.className = `swal-toast is-${kind}`;
    toast.setAttribute("role", kind === "error" ? "alert" : "status");
    toast.style.setProperty("--toast-duration", `${duration}ms`);

    const icon = document.createElement("span");
    icon.className = "swal-toast-icon";
    icon.innerHTML = toastIcons[kind];

    const body = document.createElement("div");
    body.className = "swal-toast-body";
    body.textContent = message;

    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "swal-toast-close";
    closeBtn.setAttribute("aria-label", "Dismiss notification");
    closeBtn.textContent = "×";

    const progress = document.createElement("div");
    progress.className = "swal-toast-progress";

    toast.append(icon, body, closeBtn, progress);
    container.appendChild(toast);

    let remaining = duration;
    let startedAt = Date.now();
    let timerId = null;

    const dismiss = () => {
      clearTimeout(timerId);
      if (toast.classList.contains("is-leaving")) return;
      toast.classList.add("is-leaving");
      setTimeout(() => {
        toast.remove();
        if (!container.children.length) container.remove();
      }, 200);
    };
    const startTimer = () => {
      startedAt = Date.now();
      timerId = setTimeout(dismiss, remaining);
    };
    const pauseTimer = () => {
      clearTimeout(timerId);
      remaining = Math.max(0, remaining - (Date.now() - startedAt));
    };

    closeBtn.addEventListener("click", dismiss);
    toast.addEventListener("mouseenter", pauseTimer);
    toast.addEventListener("mouseleave", startTimer);
    toast.addEventListener("focusin", pauseTimer);
    toast.addEventListener("focusout", startTimer);
    startTimer();
    return toast;
  };

  $$("main .flash").forEach((flash, index) => {
    const type = ["success", "error", "warning", "info"].find(c => flash.classList.contains(c)) || "info";
    const text = flash.textContent.trim();
    flash.remove();
    if (text) {
      setTimeout(() => window.showToast(text, type, type === "error" ? 5500 : 4200), index * 120);
    }
  });

  $$(".supplier-form").forEach(form => {
    form.addEventListener("submit", () => {
      const submitBtn = form.querySelector(".supplier-submit");
      if (!submitBtn || submitBtn.disabled) return;
      submitBtn.disabled = true;
      submitBtn.setAttribute("aria-busy", "true");
      const label = submitBtn.querySelector("span");
      if (label && submitBtn.dataset.loadingText) {
        label.textContent = submitBtn.dataset.loadingText;
      }
    });
  });

  const passwordInput = $("#password"), capsHint = $("#password-capslock");
  if (passwordInput && capsHint) {
    const syncCaps = event => {
      if (typeof event.getModifierState === "function") {
        capsHint.hidden = !event.getModifierState("CapsLock");
      }
    };
    passwordInput.addEventListener("keydown", syncCaps);
    passwordInput.addEventListener("keyup", syncCaps);
    passwordInput.addEventListener("blur", () => { capsHint.hidden = true; });
  }
  document.addEventListener("keydown", event => {
    if (event.key === "Escape") closeActionMenus();
  });
  window.addEventListener("resize", () => closeActionMenus());

})();
