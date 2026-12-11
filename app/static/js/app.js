/* ApexStock IMS client utilities: CSRF fetch, modals, dropdowns, theme, sidebar, command palette, pagination */

(function () {
  function getCsrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute("content") || "" : "";
  }

  window.imsEscape = function (value) {
    const div = document.createElement("div");
    div.textContent = value == null ? "" : String(value);
    return div.innerHTML;
  };

  window.showToast = function (message, type = "success") {
    const container = document.getElementById("toast-container");
    if (!container) return;

    const palette =
      type === "error"
        ? "bg-rose-600 text-white border-rose-700"
        : type === "warning"
        ? "bg-amber-500 text-white border-amber-600"
        : "bg-emerald-600 text-white border-emerald-700";

    const toast = document.createElement("div");
    toast.className = `pointer-events-auto flex items-center gap-3 px-4 py-3 rounded-lg shadow-lg border text-sm font-medium transition-all duration-200 ${palette}`;
    const span = document.createElement("span");
    span.textContent = message;
    const closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.className = "ml-2 opacity-80 hover:opacity-100 font-bold";
    closeBtn.textContent = "×";
    closeBtn.onclick = () => toast.remove();

    toast.appendChild(span);
    toast.appendChild(closeBtn);
    container.appendChild(toast);

    setTimeout(() => {
      toast.classList.add("opacity-0");
      setTimeout(() => toast.remove(), 250);
    }, 4500);
  };

  window.apiRequest = async function (url, options = {}) {
    const method = (options.method || "GET").toUpperCase();
    const isFormData = typeof FormData !== "undefined" && options.body instanceof FormData;
    const headers = Object.assign(
      isFormData ? {} : { "Content-Type": "application/json" },
      options.headers || {}
    );
    if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
      headers["X-CSRF-Token"] = getCsrfToken();
    }

    const res = await fetch(url, {
      method,
      headers,
      body: options.body === undefined ? undefined : (isFormData ? options.body : JSON.stringify(options.body)),
      credentials: "same-origin",
    });

    const contentType = res.headers.get("content-type") || "";
    const data = contentType.includes("application/json")
      ? await res.json()
      : { detail: await res.text() };

    if (!res.ok) {
      throw new Error(data.detail || `Request failed (${res.status})`);
    }
    return data;
  };

  window.openModal = function (id) {
    document.querySelectorAll("[data-dropdown-menu]").forEach((m) => m.classList.add("hidden"));
    const el = document.getElementById(id);
    if (el) {
      el.classList.remove("hidden");
      el.classList.add("flex");
      if (window.lucide) window.lucide.createIcons();
    }
  };

  window.closeModal = function (id) {
    const el = document.getElementById(id);
    if (el) {
      el.classList.add("hidden");
      el.classList.remove("flex");
    }
  };

  window.imsConfirm = function ({
    title = "Confirm Action",
    message = "Are you sure you want to proceed?",
    confirmText = "Delete",
    confirmTone = "danger",
  } = {}) {
    return new Promise((resolve) => {
      const existing = document.getElementById("ims-confirm-modal");
      if (existing) existing.remove();

      const overlay = document.createElement("div");
      overlay.id = "ims-confirm-modal";
      overlay.className = "fixed inset-0 z-[70] flex items-center justify-center bg-slate-950/60 p-4";

      const btnClass =
        confirmTone === "danger"
          ? "bg-rose-600 hover:bg-rose-700 text-white"
          : "bg-indigo-600 hover:bg-indigo-700 text-white";

      overlay.innerHTML = `
        <div class="bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-800 rounded-2xl shadow-xl max-w-md w-full p-6 space-y-4">
          <div class="flex items-start justify-between gap-3">
            <h3 class="text-base font-bold text-slate-900 dark:text-white">${imsEscape(title)}</h3>
            <button type="button" data-confirm-cancel class="text-slate-400 hover:text-slate-600 text-xl leading-none">&times;</button>
          </div>
          <p class="text-sm text-slate-600 dark:text-slate-300 leading-relaxed">${imsEscape(message)}</p>
          <div class="flex justify-end gap-2 pt-2 border-t border-slate-200 dark:border-slate-800">
            <button type="button" data-confirm-cancel class="px-4 py-2 rounded-lg border border-slate-300 dark:border-slate-700 text-sm font-medium text-slate-700 dark:text-slate-200 hover:bg-slate-50 dark:hover:bg-slate-800">Cancel</button>
            <button type="button" data-confirm-ok class="px-4 py-2 rounded-lg text-sm font-semibold ${btnClass}">${imsEscape(confirmText)}</button>
          </div>
        </div>
      `;

      const cleanup = (result) => {
        overlay.remove();
        resolve(result);
      };

      overlay.querySelectorAll("[data-confirm-cancel]").forEach((btn) => {
        btn.addEventListener("click", () => cleanup(false));
      });
      overlay.querySelector("[data-confirm-ok]").addEventListener("click", () => cleanup(true));
      overlay.addEventListener("click", (e) => {
        if (e.target === overlay) cleanup(false);
      });
      document.body.appendChild(overlay);
    });
  };

  window.signOut = async function () {
    try {
      await window.apiRequest("/api/v1/auth/logout", { method: "POST" });
    } catch (_) {
      // Redirect regardless
    }
    window.location.href = "/login";
  };

  /* Theme Management (Light / Dark) */
  window.toggleTheme = function () {
    const root = document.documentElement;
    const isDark = root.classList.toggle("dark");
    localStorage.setItem("ims_theme", isDark ? "dark" : "light");
    updateThemeIcon();
    window.dispatchEvent(new CustomEvent("ims:themechange", { detail: { dark: isDark } }));
  };

  function updateThemeIcon(renderIcons = true) {
    const icon = document.getElementById("theme-toggle-icon");
    if (!icon) return;
    const isDark = document.documentElement.classList.contains("dark");
    icon.setAttribute("data-lucide", isDark ? "sun" : "moon");
    if (renderIcons && window.lucide) window.lucide.createIcons();
  }

  /* Sidebar Collapse + Mobile Drawer */
  window.toggleMobileSidebar = function () {
    const sidebar = document.getElementById("sidebar");
    const backdrop = document.getElementById("sidebar-backdrop");
    if (!sidebar || !backdrop) return;
    sidebar.classList.toggle("-translate-x-full");
    backdrop.classList.toggle("hidden");
  };

  function applySidebarCollapsedState(collapsed) {
    const sidebar = document.getElementById("sidebar");
    if (!sidebar) return;
    sidebar.dataset.collapsed = collapsed ? "true" : "false";
    if (collapsed) {
      sidebar.classList.remove("md:w-64");
      sidebar.classList.add("md:w-[72px]");
    } else {
      sidebar.classList.remove("md:w-[72px]");
      sidebar.classList.add("md:w-64");
    }
    sidebar.querySelectorAll(".sidebar-label").forEach((el) => {
      el.classList.toggle("md:hidden", collapsed);
    });
    const brandLink = document.getElementById("sidebar-brand-link");
    const hdrRow = document.getElementById("sidebar-header-row");
    if (brandLink) brandLink.classList.toggle("md:hidden", collapsed);
    if (hdrRow) {
      hdrRow.classList.toggle("md:justify-center", collapsed);
      hdrRow.classList.toggle("justify-between", !collapsed);
    }
    const collapseIcon = document.getElementById("sidebar-collapse-icon");
    if (collapseIcon) {
      collapseIcon.setAttribute("data-lucide", collapsed ? "panel-left-open" : "panel-left-close");
      if (window.lucide) window.lucide.createIcons();
    }
  }

  window.toggleSidebarCollapse = function () {
    const sidebar = document.getElementById("sidebar");
    if (!sidebar) return;
    const next = sidebar.dataset.collapsed !== "true";
    localStorage.setItem("ims_sidebar_collapsed", next ? "true" : "false");
    applySidebarCollapsedState(next);
  };

  /* Dropdown Menus & Popovers (viewport + sidebar-aware positioning so nothing hides behind the black sidebar) */
  window.toggleDropdown = function (menuId, event) {
    if (event) event.stopPropagation();
    const target = document.getElementById(menuId);
    if (!target) return;
    const wasHidden = target.classList.contains("hidden");
    document.querySelectorAll("[data-dropdown-menu]").forEach((m) => m.classList.add("hidden"));
    if (wasHidden) {
      target.classList.remove("hidden");
      const trigger = event ? event.currentTarget : target.previousElementSibling;
      if (trigger && trigger.getBoundingClientRect) {
        const rect = trigger.getBoundingClientRect();
        const sidebar = document.getElementById("sidebar");
        const sbRect = sidebar && window.innerWidth >= 768 ? sidebar.getBoundingClientRect() : null;
        const minLeft = sbRect && sbRect.right > 0 ? sbRect.right + 8 : 8;
        const menuWidth = target.offsetWidth || 192;
        const menuHeight = target.offsetHeight || 180;

        target.style.position = "fixed";
        target.style.zIndex = "80";

        if (target.dataset.align === "left") {
          const leftPos = Math.min(Math.max(minLeft, rect.left), window.innerWidth - menuWidth - 8);
          target.style.left = leftPos + "px";
          target.style.right = "auto";
        } else {
          const idealLeft = rect.right - menuWidth;
          if (idealLeft < minLeft) {
            target.style.left = minLeft + "px";
            target.style.right = "auto";
          } else {
            target.style.right = Math.max(8, window.innerWidth - rect.right) + "px";
            target.style.left = "auto";
          }
        }

        if (rect.bottom + menuHeight + 12 > window.innerHeight && rect.top > menuHeight + 12) {
          target.style.top = (rect.top - menuHeight - 6) + "px";
        } else {
          target.style.top = (rect.bottom + 6) + "px";
        }
      }
    }
  };

  document.addEventListener("click", function (e) {
    if (!e.target.closest("[data-dropdown-root]")) {
      document.querySelectorAll("[data-dropdown-menu]").forEach((m) => m.classList.add("hidden"));
    }
  });

  /* Command Palette (Ctrl+K / Cmd+K) */
  let cmdSearchTimer = null;
  window.openCommandPalette = function () {
    openModal("command-palette-modal");
    const inp = document.getElementById("cmd-palette-input");
    if (inp) {
      inp.value = "";
      setTimeout(() => inp.focus(), 40);
      renderCommandResults("");
    }
  };

  async function renderCommandResults(query) {
    const listEl = document.getElementById("cmd-palette-results");
    if (!listEl) return;

    const navLinks = [
      { label: "Dashboard Overview", hint: "KPIs & Alert Center", href: "/dashboard", icon: "layout-dashboard" },
      { label: "Product Catalog", hint: "SKUs, Weights & Storage", href: "/inventory", icon: "boxes" },
      { label: "Low Stock Alerts", hint: "Filtered Catalog", href: "/inventory?low_stock=true", icon: "alert-triangle" },
      { label: "Stock Transactions", hint: "Receiving, Dispatch & Transfers", href: "/movements", icon: "arrow-left-right" },
      { label: "Purchasing & Vendors", hint: "Vendor Profiles & POs", href: "/suppliers", icon: "truck" },
      { label: "Orders & GST Bills", hint: "POs & Sales Fulfillment", href: "/orders", icon: "clipboard-list" },
      { label: "Locations & Zones", hint: "Warehouses & Capacity", href: "/warehouses", icon: "warehouse" },
      { label: "Reporting & Analytics", hint: "Excel .xlsx & PDF", href: "/reports", icon: "bar-chart-3" },
      { label: "Product Brochure", hint: "Printable Catalog", href: "/brochure", icon: "book-open" },
      { label: "Help & Support", hint: "Docs & Tickets", href: "/support", icon: "life-buoy" },
    ];
    if (document.body.dataset.isAdmin === "true") {
      navLinks.push({ label: "System Administration", hint: "Users, Settings, Backup", href: "/admin", icon: "shield" });
    }

    const q = query.trim().toLowerCase();
    const matchedNav = navLinks.filter(
      (n) => !q || n.label.toLowerCase().includes(q) || n.hint.toLowerCase().includes(q)
    );

    let productItems = [];
    if (q.length >= 2) {
      try {
        productItems = await apiRequest(`/api/v1/products?search=${encodeURIComponent(q)}`);
      } catch (_) {
        productItems = [];
      }
    }

    listEl.innerHTML = "";

    if (matchedNav.length > 0) {
      const hdr = document.createElement("div");
      hdr.className = "px-3 py-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400";
      hdr.textContent = "Navigation";
      listEl.appendChild(hdr);

      matchedNav.forEach((item) => {
        const a = document.createElement("a");
        a.href = item.href;
        a.className = "flex items-center justify-between px-3 py-2 rounded-lg text-sm text-slate-700 dark:text-slate-200 hover:bg-indigo-50 dark:hover:bg-slate-800 transition";
        a.innerHTML = `<span class="flex items-center gap-2.5"><i data-lucide="${item.icon}" class="w-4 h-4 text-slate-400"></i><span class="font-medium">${imsEscape(item.label)}</span></span><span class="text-xs text-slate-400">${imsEscape(item.hint)}</span>`;
        listEl.appendChild(a);
      });
    }

    if (productItems.length > 0) {
      const hdr = document.createElement("div");
      hdr.className = "px-3 pt-3 pb-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400 border-t border-slate-100 dark:border-slate-800 mt-1";
      hdr.textContent = "Matching Products";
      listEl.appendChild(hdr);

      productItems.slice(0, 6).forEach((p) => {
        const a = document.createElement("a");
        a.href = `/inventory?search=${encodeURIComponent(p.sku)}`;
        a.className = "flex items-center justify-between px-3 py-2 rounded-lg text-sm text-slate-700 dark:text-slate-200 hover:bg-indigo-50 dark:hover:bg-slate-800 transition";
        a.innerHTML = `<span class="flex items-center gap-2.5"><span class="font-mono text-xs px-1.5 py-0.5 rounded bg-slate-100 dark:bg-slate-800">${imsEscape(p.sku)}</span><span class="font-medium truncate">${imsEscape(p.name)}</span></span><span class="font-mono text-xs ${p.is_low_stock ? "text-rose-600 font-semibold" : "text-slate-500"}">Stock: ${p.current_stock}</span>`;
        listEl.appendChild(a);
      });
    }

    if (matchedNav.length === 0 && productItems.length === 0) {
      const empty = document.createElement("div");
      empty.className = "px-4 py-8 text-center text-sm text-slate-400";
      empty.textContent = "No matching pages or SKUs found.";
      listEl.appendChild(empty);
    }

    if (window.lucide) window.lucide.createIcons();
  }

  document.addEventListener("keydown", function (e) {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      openCommandPalette();
    } else if (e.key === "Escape") {
      closeModal("command-palette-modal");
    }
  });

  /* CSV Download Helper */
  window.downloadCsvFile = function (filename, headers, rows) {
    const escapeCell = (v) => {
      const str = v == null ? "" : String(v);
      return `"${str.replace(/"/g, '""')}"`;
    };
    const lines = [headers.map(escapeCell).join(",")];
    rows.forEach((r) => lines.push(r.map(escapeCell).join(",")));
    const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  };

  /* Fast Menu Prefetching + Instant Active Highlight */
  const prefetchedUrls = new Set();
  function prefetchUrl(href) {
    if (!href || !href.startsWith("/") || prefetchedUrls.has(href)) return;
    prefetchedUrls.add(href);
    const link = document.createElement("link");
    link.rel = "prefetch";
    link.href = href;
    document.head.appendChild(link);
  }

  /* Init on DOM Ready */
  document.addEventListener("DOMContentLoaded", function () {
    updateThemeIcon(false);
    const collapsed = localStorage.getItem("ims_sidebar_collapsed") === "true";
    applySidebarCollapsedState(collapsed);

    const sidebarNav = document.querySelector("#sidebar nav");
    if (sidebarNav) {
      const navLinks = sidebarNav.querySelectorAll("a[href^='/']");
      navLinks.forEach((a) => {
        a.addEventListener("pointerenter", () => prefetchUrl(a.getAttribute("href")), { passive: true });
        a.addEventListener("touchstart", () => prefetchUrl(a.getAttribute("href")), { passive: true });
        a.addEventListener("click", () => {
          navLinks.forEach((n) => {
            n.className = "flex items-center gap-3 px-3 py-2 rounded-lg transition relative text-zinc-400 hover:bg-zinc-800/80 hover:text-white";
          });
          a.className = "flex items-center gap-3 px-3 py-2 rounded-lg transition relative bg-[#EF4444] text-white font-semibold shadow-sm";
          const bar = document.getElementById("nav-progress");
          if (bar) {
            bar.style.opacity = "1";
            bar.style.width = "72%";
          }
        });
      });
    }

    const cmdInput = document.getElementById("cmd-palette-input");
    if (cmdInput) {
      cmdInput.addEventListener("input", function () {
        clearTimeout(cmdSearchTimer);
        cmdSearchTimer = setTimeout(() => renderCommandResults(cmdInput.value), 160);
      });
    }

    const acctForm = document.getElementById("account-profile-form");
    if (acctForm) {
      acctForm.addEventListener("submit", async function (e) {
        e.preventDefault();
        try {
          await apiRequest("/api/v1/auth/profile", {
            method: "PATCH",
            body: {
              full_name: document.getElementById("acct-fullname").value.trim(),
              email: document.getElementById("acct-email").value.trim(),
              avatar_url: document.getElementById("acct-avatar-url").value.trim(),
            },
          });
          showToast("Account details saved");
          setTimeout(() => window.location.reload(), 450);
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    }

    if (window.lucide) {
      window.lucide.createIcons();
    }
  });

  window.openAccountModal = function () {
    openModal("account-modal");
  };

  window.setAvatarValue = function (val) {
    const inp = document.getElementById("acct-avatar-url");
    const img = document.getElementById("acct-avatar-preview");
    const fallback = document.getElementById("acct-avatar-fallback");
    if (inp) inp.value = val;
    if (val && img && fallback) {
      img.src = val;
      img.classList.remove("hidden");
      fallback.classList.add("hidden");
    } else if (img && fallback) {
      img.classList.add("hidden");
      fallback.classList.remove("hidden");
    }
  };

  window.pickPresetAvatar = function (bgHex, initial) {
    const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128"><rect width="128" height="128" rx="64" fill="${bgHex}"/><text x="50%" y="54%" dominant-baseline="middle" text-anchor="middle" fill="#FFFFFF" font-family="Inter, sans-serif" font-weight="700" font-size="54">${initial || "Z"}</text></svg>`;
    setAvatarValue(`data:image/svg+xml;utf8,${encodeURIComponent(svg)}`);
  };

  window.handleAvatarUpload = function (input) {
    if (!input.files || !input.files[0]) return;
    const reader = new FileReader();
    reader.onload = function (ev) {
      const img = new Image();
      img.onload = function () {
        const size = 160;
        const canvas = document.createElement("canvas");
        canvas.width = size;
        canvas.height = size;
        const ctx = canvas.getContext("2d");
        const minSide = Math.min(img.width, img.height);
        const sx = (img.width - minSide) / 2;
        const sy = (img.height - minSide) / 2;
        ctx.drawImage(img, sx, sy, minSide, minSide, 0, 0, size, size);
        setAvatarValue(canvas.toDataURL("image/jpeg", 0.85));
      };
      img.src = ev.target.result;
    };
    reader.readAsDataURL(input.files[0]);
  };
})();
