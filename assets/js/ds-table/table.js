const $ = (id) => document.getElementById(id);

let currentUserFilter = "all"; // all | active | alerted
let currentOverviewView = "grid"; // grid | table
let latestOverviewData = null;

function showMsg(text, type) {
  const el = $("action-msg");
  if (!el) return;
  el.textContent = text;
  el.className = `dash-msg dash-msg-${type}`;
  clearTimeout(el._t);
  el._t = setTimeout(() => {
    el.className = "hidden";
  }, 4500);
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatTime(isoStr) {
  if (!isoStr) return "—";
  const date = new Date(isoStr);
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString("zh-TW", {
    hour12: false,
  });
}

function formatShortTime(isoStr) {
  if (!isoStr) return "—";
  const date = new Date(isoStr);
  if (Number.isNaN(date.getTime())) return "—";
  const pad = (n) => String(n).padStart(2, "0");
  return `${pad(date.getMonth() + 1)}/${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

function formatRelativeTime(unixSec) {
  if (!unixSec) return "尚無連線";
  const diff = Math.max(0, Math.floor(Date.now() / 1000 - unixSec));
  if (diff < 10) return "剛剛";
  if (diff < 60) return `${diff} 秒前`;
  if (diff < 3600) return `${Math.floor(diff / 60)} 分鐘前`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小時前`;
  return `${Math.floor(diff / 86400)} 天前`;
}

function getRoleTag(role) {
  const map = {
    developer: "開發者",
    admin: "管理員",
    driver: "駕駛",
    employee: "員工",
  };
  return map[role] || role || "使用者";
}

function formatFatigueText(live) {
  if (!live || !live.is_in_use) return "—";
  if (live.is_calibrating) return "校準中";
  if (!live.is_detecting) return "待命中";

  const levelMap = {
    Normal: { text: "正常", cls: "is-ok" },
    Mild: { text: "輕度疲勞", cls: "is-warning" },
    Severe: { text: "重度疲勞", cls: "is-danger" },
  };
  const info = levelMap[live.fatigue_level] || levelMap.Normal;
  const scoreText =
    live.fatigue_score != null ? ` ${Number(live.fatigue_score).toFixed(0)}%` : "";
  return `<span class="${info.cls}">${info.text}${scoreText}</span>`;
}

function renderUserMonitorGrid(userCards) {
  const grid = $("user-monitor-grid");
  if (!grid) return;

  const filtered = (userCards || []).filter((c) => {
    if (currentUserFilter === "active") return !!c.live?.is_in_use;
    if (currentUserFilter === "alerted") {
      return (
        !!c.alert_summary?.is_escalated ||
        (c.alert_summary?.window_count || 0) > 0 ||
        (c.alert_summary?.total_recent_alerts || 0) > 0
      );
    }
    return true;
  });

  if (!filtered.length) {
    const emptyMsg =
      currentUserFilter === "active"
        ? "目前沒有使用中的用戶"
        : currentUserFilter === "alerted"
          ? "目前沒有任何警告紀錄的用戶"
          : "目前沒有可顯示的用戶";
    grid.innerHTML = `<div class="user-monitor-empty">${emptyMsg}</div>`;
    return;
  }

  grid.innerHTML = filtered
    .map((card) => {
      const live = card.live || {};
      const summary = card.alert_summary || {};
      const alerts = card.recent_alerts || [];

      const statusClass = `status-${live.status || "offline"}`;
      const cardClasses = [
        "user-monitor-card",
        live.is_in_use ? "is-in-use" : "",
        summary.is_escalated ? "is-escalated" : "",
      ]
        .filter(Boolean)
        .join(" ");

      const winCount = summary.window_count ?? 0;
      const trigCount = summary.trigger_count ?? 3;
      const isEsc = !!summary.is_escalated;

      const alertsHtml = alerts.length
        ? alerts
            .slice(0, 4)
            .map(
              (a) => `
              <div class="umc-alert-row ${a.is_new_escalation ? "is-escalated-row" : ""}">
                <span class="umc-alert-time">${formatShortTime(a.created_at)}</span>
                <span class="umc-alert-reason" title="${escapeHtml(a.reason || "")}">${escapeHtml(a.reason || "疲勞警告")}</span>
                <span class="umc-alert-score">${a.score != null ? `${Number(a.score).toFixed(0)}%` : "—"}</span>
              </div>
            `,
            )
            .join("")
        : '<div class="umc-alerts-empty">近期無警告紀錄</div>';

      const footTimeText = live.is_in_use
        ? `使用中 · 更新於 ${formatRelativeTime(live.last_seen)}`
        : live.last_seen
          ? `最後在線：${formatRelativeTime(live.last_seen)}`
          : summary.latest_alert_at
            ? `上次警告：${formatShortTime(summary.latest_alert_at)}`
            : "尚無活動紀錄";

      const resetBtnHtml =
        winCount > 0 || isEsc
          ? `<button type="button" class="umc-reset-btn" data-reset-uid="${escapeHtml(card.user_id)}">重置此用戶</button>`
          : "";

      return `
        <article class="${cardClasses}">
          <div class="umc-head">
            <div class="umc-identity">
              <div class="umc-name-row">
                <span class="umc-name">${escapeHtml(card.display_name || card.username)}</span>
              </div>
              <span class="umc-username">${escapeHtml(card.username)} · ${escapeHtml(getRoleTag(card.role))}</span>
            </div>
            <span class="umc-live-pill ${statusClass}">
              <span class="umc-live-dot" aria-hidden="true"></span>
              <span>${escapeHtml(live.status_label || "未使用")}</span>
            </span>
          </div>

          <div class="umc-metrics">
            <div class="umc-metric">
              <span class="umc-metric-label">即時狀態</span>
              <span class="umc-metric-value">${formatFatigueText(live)}</span>
            </div>
            <div class="umc-metric">
              <span class="umc-metric-label">視窗警告</span>
              <span class="umc-metric-value ${winCount >= trigCount ? "is-danger" : winCount > 0 ? "is-warning" : ""}">${winCount} / ${trigCount}</span>
            </div>
            <div class="umc-metric">
              <span class="umc-metric-label">通報狀態</span>
              <span class="umc-metric-value ${isEsc ? "is-danger" : "is-ok"}">${isEsc ? "已升級" : "正常"}</span>
            </div>
          </div>

          <div class="umc-alerts-box">
            <div class="umc-alerts-title">
              <span>近期警告時間</span>
              <span>共 ${summary.total_recent_alerts ?? alerts.length} 筆</span>
            </div>
            <div class="umc-alerts-list">
              ${alertsHtml}
            </div>
          </div>

          <div class="umc-foot">
            <span class="umc-foot-time">${footTimeText}</span>
            ${resetBtnHtml}
          </div>
        </article>
      `;
    })
    .join("");

  grid.querySelectorAll(".umc-reset-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const uid = btn.getAttribute("data-reset-uid");
      if (!uid) return;
      btn.disabled = true;
      try {
        const res = await fetch("/api/admin/alerts/reset", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ user_id: uid }),
        });
        if (res.status === 401) {
          window.location.href = "/login";
          return;
        }
        const d = await res.json();
        showMsg(d.message || "已重置該用戶警告狀態", "info");
        await loadData();
      } catch (err) {
        showMsg("重置失敗：" + err.message, "error");
      } finally {
        btn.disabled = false;
      }
    });
  });
}

function renderAlertTable(alerts) {
  const tbody = $("alert-tbody");
  if (!tbody) return;

  if (!alerts.length) {
    tbody.innerHTML =
      '<tr><td colspan="6" class="table-empty">目前沒有警告事件紀錄</td></tr>';
    return;
  }

  tbody.innerHTML = alerts
    .map(
      (a) => `
      <tr class="${a.is_new_escalation ? "row-escalated" : ""}">
        <td class="alert-time">${formatTime(a.created_at)}</td>
        <td class="alert-user-id">${escapeHtml(a.user_id || a.userName || a.userID || "—")}</td>
        <td class="alert-reason">${escapeHtml(a.reason || "—")}</td>
        <td class="alert-score">${a.score != null ? Number(a.score).toFixed(1) : "—"}</td>
        <td class="alert-window-count">${a.window_count ?? "—"}</td>
        <td class="alert-escalated ${a.is_escalated ? "cell-danger" : "cell-ok"}">
          ${a.is_escalated ? "是" : "正常"}
        </td>
      </tr>
    `,
    )
    .join("");
}

function applyOverviewView() {
  const grid = $("user-monitor-grid");
  const tableWrap = $("alert-table-wrapper");
  if (!grid || !tableWrap) return;

  if (currentOverviewView === "table") {
    grid.classList.add("hidden");
    tableWrap.classList.remove("hidden");
  } else {
    grid.classList.remove("hidden");
    tableWrap.classList.add("hidden");
  }
}

async function loadData() {
  const limit = $("limit-select").value;
  try {
    const res = await fetch(`/api/admin/alerts?limit=${limit}`);
    if (res.status === 401) {
      window.location.href = "/login";
      return;
    }
    if (!res.ok) {
      throw new Error("警告事件查詢失敗");
    }
    const data = await res.json();
    latestOverviewData = data;

    const st = data.status || {};
    const cfg = data.config || {};

    if ($("stat-active-users")) {
      $("stat-active-users").textContent = `${st.active_users_count ?? 0} / ${st.total_users_count ?? 0}`;
    }
    if ($("stat-active-sub")) {
      $("stat-active-sub").textContent =
        `檢測中 ${st.detecting_users_count ?? 0} · 總人數 ${st.total_users_count ?? 0}`;
    }

    $("stat-window-count").textContent = st.window_count ?? "—";
    $("stat-window-threshold").textContent =
      `門檻：${st.trigger_count ?? "—"} 次 / ${Math.round((st.window_sec ?? 300) / 60)} 分鐘`;

    const escUsers = st.escalated_users_count ?? 0;
    const isEsc = !!st.is_escalated;
    $("stat-escalated").textContent = isEsc ? `${escUsers} 位升級` : "正常";
    $("escalation-card").classList.toggle("stat-card-escalated", isEsc);
    $("stat-escalated-sub").textContent = isEsc
      ? "已超過門檻，請確認駕駛狀態"
      : "目前無異常升級";

    const alerts = data.recent_alerts || [];
    $("stat-total-db").textContent = alerts.length;
    if (cfg.retention_days != null) {
      $("stat-retention").textContent = `${cfg.retention_days} 天`;
    }
    if (cfg.max_records != null) {
      $("stat-max-records").textContent = cfg.max_records;
    }

    renderUserMonitorGrid(data.user_cards || []);
    renderAlertTable(alerts);
    applyOverviewView();
  } catch (err) {
    showMsg("載入失敗：" + err.message, "error");
  }
}

document.querySelectorAll("[data-user-filter]").forEach((btn) => {
  btn.addEventListener("click", () => {
    currentUserFilter = btn.getAttribute("data-user-filter") || "all";
    document.querySelectorAll("[data-user-filter]").forEach((el) => {
      el.classList.toggle("active", el === btn);
    });
    if (latestOverviewData) {
      renderUserMonitorGrid(latestOverviewData.user_cards || []);
    }
  });
});

document.querySelectorAll("[data-overview-view]").forEach((btn) => {
  btn.addEventListener("click", () => {
    currentOverviewView = btn.getAttribute("data-overview-view") || "grid";
    document.querySelectorAll("[data-overview-view]").forEach((el) => {
      el.classList.toggle("active", el === btn);
    });
    applyOverviewView();
  });
});

$("limit-select").addEventListener("change", loadData);

$("btn-reset").addEventListener("click", async () => {
  if (!confirm("確定要重置全部用戶的警告計數與通報狀態？\n資料庫歷史紀錄不會刪除")) return;
  const res = await fetch("/api/admin/alerts/reset", { method: "POST" });
  if (res.status === 401) {
    window.location.href = "/login";
    return;
  }
  const d = await res.json();
  showMsg(d.message || "已重置", "info");
  loadData();
});

$("btn-logout").addEventListener("click", async (event) => {
  event.preventDefault();
  await fetch("/api/auth/logout", { method: "POST" });
  window.faceDetectionAuth.clearToken();
  window.location.href = "/login";
});

(async () => {
  try {
    const res = await fetch("/api/auth/me");
    const me = await res.json();

    if (!res.ok || !me.logged_in || !["admin", "developer"].includes(me.role)) {
      window.location.href = "/login";
      return;
    }

    const roleLabels = {
      developer: "開發者",
      admin: "管理員",
      driver: "駕駛",
      employee: "員工",
    };
    $("access-identity").textContent = roleLabels[me.role] || me.role || "";
    await loadData();
    document.body.classList.remove("dashboard-loading");
    setInterval(loadData, 5000);
  } catch (err) {
    showMsg("載入失敗：" + err.message, "error");
    document.body.classList.remove("dashboard-loading");
  }
})();
